# -*- coding: utf-8 -*-
"""解析模型回應：判斷是否被安全機制攔截、驗證輸出格式。"""
from __future__ import annotations
from .models import BlockedResponse, EmptyResponse, PageTranslation


BLOCK_REASONS = {"PROHIBITED_CONTENT", "SAFETY", "BLOCKLIST", "IMAGE_SAFETY", "SPII"}


# 官方文件列為「可調整」的安全類別；PROHIBITED_CONTENT 等核心保護不受這些設定影響
SAFETY_CATEGORIES = ["HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                     "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT"]


def _enum_name(x) -> str:
    if x is None:
        return ""
    name = getattr(x, "name", None)
    return str(name if name else x).split(".")[-1].strip()


def parse_response(resp, schema=None):
    text = ""
    try:
        text = (getattr(resp, "text", None) or "").strip()
    except Exception:
        pass
    finish = block = None
    try:
        finish = resp.candidates[0].finish_reason
    except Exception:
        pass
    try:
        block = resp.prompt_feedback.block_reason
    except Exception:
        pass
    fin, blk = _enum_name(finish), _enum_name(block)
    for reason in (blk, fin):
        if reason in BLOCK_REASONS:  # 即使有部分文字，被攔截時輸出通常是截斷的，不可採用
            raise BlockedResponse(reason, f"被安全機制攔截 (finish_reason={fin or '-'}, block_reason={blk or '-'})")
    if not text:
        raise EmptyResponse(f"空回應 (finish_reason={fin or '-'}, block_reason={blk or '-'})")
    return (schema or PageTranslation).model_validate_json(text)
