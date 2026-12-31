# -*- coding: utf-8 -*-
"""API Key 管理（依模型分開計時的冷卻）、額度錯誤判斷、模型切換（塞車／額度用完）。"""
from __future__ import annotations
import datetime
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from google import genai
from google.genai import types

from . import util
from .util import RUN_GEN, STOP, load_json, log, save_json


BAD_KEY_COOLDOWN = 3600          # 401/403/無效金鑰：冷卻 1 小時


KEY_STATUS_FILE = "api_key_status.json"


# ============================================================
# 429 分類與每日額度重置時間
# ============================================================
def classify_rate_limit(e: Exception) -> Tuple[str, Optional[float]]:
    """回傳 ('daily' | 'rpm', 建議等待秒數或 None)。

    不再只比對 'quota'（RPM 與 RPD 的錯誤都含此字），
    而是檢查 quotaId（例如含 PerDay）與 retryDelay。
    """
    blob = str(e)
    details = getattr(e, "details", None)
    if details:
        try:
            blob += " " + json.dumps(details, ensure_ascii=False, default=str)
        except Exception:
            blob += " " + str(details)
    low = blob.lower()
    daily = "perday" in low or "per day" in low or "daily" in low
    retry = None
    m = re.search(r"retrydelay\W+(\d+(?:\.\d+)?)s", low) or re.search(
        r"retry in (\d+(?:\.\d+)?)s", low
    )
    if m:
        retry = float(m.group(1))
    return ("daily" if daily else "rpm"), retry


def next_daily_reset_ts() -> float:
    """Gemini 每日額度於太平洋時間午夜重置；無法取得時區資料則退回 24 小時。"""
    try:
        from zoneinfo import ZoneInfo

        now = datetime.datetime.now(ZoneInfo("America/Los_Angeles"))
        nxt = (now + datetime.timedelta(days=1)).replace(
            hour=0, minute=1, second=0, microsecond=0
        )
        return nxt.timestamp()
    except Exception:
        return time.time() + 86400


# ============================================================
# API Key 管理
# ============================================================
class ModelRouter:
    """決定每一次請求要用哪個模型。

    - 關閉自動切換：永遠只用主要模型。
    - 開啟：依「主要模型 → 備援模型…」的順序使用。某模型連續出現伺服器錯誤（503 / 504 / 逾時）
      就判定為塞車，暫時跳過；經過一段時間後，會回頭試優先順序較前的模型。
    """

    def __init__(self, primary: str, fallbacks=(), enabled: bool = False,
                 threshold: int = 2, recover_minutes: int = 15):
        chain = [primary]
        for m in fallbacks or ():
            m = (m or "").strip()
            if m and m not in chain:
                chain.append(m)
        self.primary = primary
        self.enabled = bool(enabled) and len(chain) > 1
        self.chain: List[str] = chain if self.enabled else [primary]
        self.threshold = max(1, int(threshold))
        self.recover = max(1, int(recover_minutes)) * 60
        self.congested_until: Dict[str, float] = {}
        self.streak: Dict[str, int] = {}

    @classmethod
    def from_config(cls, cfg: "Config") -> "ModelRouter":
        return cls(cfg.model, cfg.fallback_models, cfg.auto_switch, cfg.congest_threshold, cfg.recover_minutes)

    def candidates(self) -> List[str]:
        """依優先順序、排除「塞車冷卻中」的模型；全部都在冷卻就照原順序全部列出。"""
        now = time.time()
        ok = [m for m in self.chain if self.congested_until.get(m, 0.0) <= now]
        return ok or list(self.chain)

    def record_ok(self, model: str) -> None:
        self.streak[model] = 0

    def record_congestion(self, model: str) -> bool:
        """記一次伺服器端錯誤；同一模型連續達門檻就標為塞車並回傳 True。"""
        if not self.enabled:
            return False
        self.streak[model] = self.streak.get(model, 0) + 1
        if self.streak[model] >= self.threshold:
            self.streak[model] = 0
            self.congested_until[model] = time.time() + self.recover
            return True
        return False

    def has_other(self, model: str) -> bool:
        now = time.time()
        return any(m != model and self.congested_until.get(m, 0.0) <= now for m in self.chain)


class KeyManager:
    """管理多把 API Key。冷卻計時以「Key × 模型」分開記錄（Google 的額度本來就是每個模型各自計算），
    所以某模型的每日額度用完時，同一把 Key 仍可用於其他模型。"""

    def __init__(self, keys: List[str], start_index: int, timeout_sec: int,
                 status_path: str = KEY_STATUS_FILE):
        self.gen = RUN_GEN[0]
        seen, uniq = set(), []
        for k in keys:
            if k not in seen:
                seen.add(k)
                uniq.append(k)
        self.keys = uniq
        # 以 key 的 hash 當 ID，調整順序或增刪 key 時冷卻紀錄不會錯位
        self.ids = [hashlib.sha256(k.encode()).hexdigest()[:8] for k in self.keys]
        self.status_path = Path(status_path)
        raw = load_json(self.status_path, {})
        valid_ids = set(self.ids)
        self.until: Dict[str, float] = {}
        for k, v in (raw.items() if isinstance(raw, dict) else []):
            kid, sep, _model = str(k).partition("|")
            if not sep or kid not in valid_ids:
                continue  # 舊版（只記 Key、不分模型）的紀錄不沿用
            try:
                self.until[str(k)] = float(v)
            except (TypeError, ValueError):
                pass
        self.timeout_ms = timeout_sec * 1000
        self._clients: Dict[int, genai.Client] = {}
        self._last_req = 0.0
        self.index = start_index if 0 <= start_index < len(self.keys) else 0
        self.router: Optional[ModelRouter] = None

    # ---- 基本屬性 ----
    @property
    def label(self) -> str:
        return f"Key #{self.index + 1}"

    @property
    def client(self):
        if self.index not in self._clients:
            self._clients[self.index] = genai.Client(
                api_key=self.keys[self.index],
                http_options=types.HttpOptions(timeout=self.timeout_ms),
            )
        return self._clients[self.index]

    def _until(self, idx: int, model: Optional[str] = None) -> float:
        kid = self.ids[idx]
        u = self.until.get(f"{kid}|*", 0.0)  # 整把 Key 的冷卻（無效或無權限）
        if model:
            u = max(u, self.until.get(f"{kid}|{model}", 0.0))
        return u

    def _save(self) -> None:
        now = time.time()
        self.until = {k: v for k, v in self.until.items() if v > now}  # 順便清掉已過期的紀錄
        try:
            save_json(self.status_path, self.until)
        except Exception as e:
            log.warning("無法儲存 Key 狀態：%s", e)

    # ---- 冷卻與切換 ----
    def cooldown(self, until_ts: float, model: str) -> None:
        """目前這把 Key 在「指定模型」上冷卻到 until_ts（不影響其他模型）。"""
        self.until[f"{self.ids[self.index]}|{model}"] = until_ts
        self._save()

    def bad_key(self, reason: str) -> None:
        log.warning("🚫 %s 疑似無效或無權限（%s），所有模型冷卻 %d 分鐘", self.label, reason, BAD_KEY_COOLDOWN // 60)
        self.until[f"{self.ids[self.index]}|*"] = time.time() + BAD_KEY_COOLDOWN
        self._save()

    def has_ready(self, model: str) -> bool:
        now = time.time()
        return any(self._until(i, model) <= now for i in range(len(self.keys)))

    def use_ready(self, model: str) -> bool:
        """讓目前使用的 Key 指向「對這個模型可用」的 Key（優先沿用目前這把）。都不可用回傳 False。"""
        now = time.time()
        n = len(self.keys)
        if self._until(self.index, model) <= now:
            return True
        for i in range(1, n):
            cand = (self.index + i) % n
            if self._until(cand, model) <= now:
                self.index = cand
                return True
        return False

    def earliest_ready(self, models: List[str]) -> Tuple[float, int, str]:
        best = (float("inf"), 0, models[0] if models else "")
        for m in models:
            for i in range(len(self.keys)):
                u = self._until(i, m)
                if u < best[0]:
                    best = (u, i, m)
        return best

    def wait_any_ready(self, models: List[str]) -> bool:
        """所有 Key × 候選模型都在冷卻：顯示倒數並等待，直到任何一組恢復。被中止回傳 False。"""
        t, i, m = self.earliest_ready(models)
        resume = datetime.datetime.fromtimestamp(t).strftime("%m/%d %H:%M:%S")
        log.warning("⏳ 所有 Key 在「%s」都冷卻中，最快 %s 恢復（Key #%d，%s）",
                    " / ".join(models), resume, i + 1, m)
        while not STOP.is_set() and self.gen == RUN_GEN[0]:
            t, i, m = self.earliest_ready(models)  # 每秒重算（外部清除冷卻時能立刻解除等待）
            if time.time() >= t:
                print("\r" + " " * 50 + "\r", end="", flush=True)
                return True
            remaining = int(t - time.time()) + 1
            h, r = divmod(max(remaining, 0), 3600)
            mi, sec = divmod(r, 60)
            print(f"\r💤 倒數 [{h:02d}:{mi:02d}:{sec:02d}]（Ctrl+C 可中止）", end="", flush=True)
            util.interruptible_sleep(1)
        print("\r" + " " * 50 + "\r", end="", flush=True)
        return False

    def reset_all(self) -> None:
        """清除所有冷卻計時（手動重設；一般不需要，因為冷卻已依模型分開計時）。"""
        self.until = {}
        self._save()

    def wait_turn(self, min_interval: float) -> None:
        wait = self._last_req + min_interval - time.monotonic()
        if wait > 0:
            util.interruptible_sleep(wait)
        self._last_req = time.monotonic()
