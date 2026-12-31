# -*- coding: utf-8 -*-
"""共用工具：記錄器、停止旗標、可中斷的等待、JSON／文字檔的原子寫入、檔名整理。"""
from __future__ import annotations
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Set


log = logging.getLogger("trpg")


STOP = threading.Event()


RUN_GEN = [0]  # 每次「強制停止」加 1；舊世代的背景執行緒偵測到不一致就會自行退出，且不再寫入任何結果


def abort_all() -> None:
    """強制停止：作廢所有進行中的工作（背景正在等待回應的請求結果會被丟棄）。"""
    RUN_GEN[0] += 1
    STOP.set()


# ============================================================
# 小工具
# ============================================================
def interruptible_sleep(sec: float) -> bool:
    """可被 Ctrl+C 中斷的 sleep。回傳 True 代表被中止。"""
    end = time.monotonic() + sec
    while not STOP.is_set():
        remaining = end - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.5, remaining))
    return True


def load_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception as e:
        log.warning("讀取 %s 失敗（%s），改用預設值", path, e)
        return default


def save_json(path: Path, data) -> None:
    """原子寫入：先寫暫存檔再 os.replace。"""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def parse_page_spec(spec: str) -> Set[int]:
    """'5,8-10' -> {5,8,9,10}"""
    pages: Set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            pages.update(range(int(a), int(b) + 1))
        else:
            pages.add(int(part))
    return pages


def tail_text(text: str, limit: int) -> str:
    """取文字結尾約 limit 字元（壓縮空白，盡量從詞界開始）。"""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[-limit:]
    sp = cut.find(" ")
    return cut[sp + 1:] if 0 <= sp < 60 else cut


_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(stem: str) -> str:
    """把 PDF 檔名（不含副檔名）轉成可當資料夾名稱的字串。

    Windows 不允許資料夾名稱以空白或句點結尾，而且只有「整條路徑最後」的空白會被系統自動去掉，
    路徑中間的資料夾名稱若結尾有空白就會對不到（例如檔名「MASKS - Unbound .pdf」）。
    所以統一在這裡去掉結尾的空白與句點，並把各系統都不能用的字元換成底線。
    """
    s = _INVALID_NAME_CHARS.sub("_", stem).rstrip(" .")
    return s or "book"
