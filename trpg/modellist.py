# -*- coding: utf-8 -*-
"""向 Gemini API 查詢可用模型，供選單使用。查不到時沿用上次結果。"""
from __future__ import annotations
import re
from pathlib import Path
from typing import List

from .util import load_json, save_json

_NOT_TEXT = re.compile(r"tts|image|audio|live|embedding|aqa|robotics|computer-use|transcribe|vision|learnlm|"
                       r"deep-research|customtools|omni|banana")


def usable(models) -> List[str]:
    """models 是 SDK 的模型物件；只留能產生文字的 gemini。"""
    out = set()
    for m in models:
        name = str(getattr(m, "name", "")).split("/")[-1]
        actions = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or []
        if name.startswith("gemini") and "generateContent" in actions and not _NOT_TEXT.search(name):
            out.add(name)
    return sorted(out, reverse=True)


def fetch(client) -> List[str]:
    return usable(client.models.list())


def cache_path(app_dir: Path) -> Path:
    return Path(app_dir) / "models_cache.json"


def merged(builtin: List[str], fetched: List[str], current: str = "") -> List[str]:
    """選單內容：查到的清單（沒有就用內建），再補上目前選的模型。"""
    values = list(fetched or builtin)
    if current and current not in values:
        values.append(current)
    return values


def update_cache(app_dir: Path, fetched: List[str], builtin: List[str]) -> List[str]:
    """存下這次清單，回傳以前沒看過的新模型。"""
    path = cache_path(app_dir)
    old = load_json(path, {})
    old = old if isinstance(old, dict) else {}
    known = set(old.get("known", [])) | set(builtin)
    new = [m for m in fetched if m not in known]
    save_json(path, {"models": fetched, "known": sorted(known | set(fetched))})
    return new


def cached(app_dir: Path) -> List[str]:
    data = load_json(cache_path(app_dir), {})
    return [str(m) for m in data.get("models", [])] if isinstance(data, dict) else []
