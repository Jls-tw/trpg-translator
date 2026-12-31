# -*- coding: utf-8 -*-
"""PDF 開啟（含解鎖）與譯文合併。"""
from __future__ import annotations
import re
from pathlib import Path
from typing import Dict, Optional

from pypdf import PdfReader

try:
    import pikepdf
except ImportError:
    pikepdf = None

from .headings import apply_levels, apply_toc
from .util import load_json, log, write_text_atomic


# ============================================================
# PDF 讀取
# ============================================================
def open_pdf(path: Path, work_dir: Path) -> Optional[PdfReader]:
    """開啟 PDF；若加密則先嘗試空白密碼，再退回 pikepdf。不會動到原檔。"""
    try:
        reader = PdfReader(str(path))
    except Exception as e:
        log.error("無法開啟 PDF [%s]：%s", path.name, e)
        return None
    if not reader.is_encrypted:
        return reader

    log.info("🔒 [%s] 已加密，嘗試以空白密碼解鎖…", path.name)
    try:
        if reader.decrypt("") != 0:
            return reader
    except Exception as e:
        log.debug("pypdf 解密失敗：%s", e)

    if pikepdf is None:
        log.error("此 PDF 已上鎖且未安裝 pikepdf，請執行：pip install pikepdf")
        return None
    unlocked = work_dir / "_unlocked.pdf"
    try:
        with pikepdf.open(str(path)) as pdf:
            pdf.save(str(unlocked))
        log.info("🔓 已解鎖為副本：%s（原檔未修改）", unlocked)
        return PdfReader(str(unlocked))
    except Exception as e:
        log.error("解鎖失敗（可能需要使用者密碼）：%s", e)
        return None


# ============================================================
# 合併 Markdown
# ============================================================
_END_PUNCT = tuple("。！？!?」』）)”.:：;；…—》")


_STRUCT_START = re.compile(r"^(#|-|\*|>|\||`|<|\d+[.)]\s)")


def _looks_split(prev: str, nxt: str) -> bool:
    """判斷 prev 結尾與 nxt 開頭是否是被分頁切開的同一段落（保守判斷）。"""
    p_lines = prev.rstrip().splitlines()
    n_lines = nxt.lstrip().splitlines()
    if not p_lines or not n_lines:
        return False
    last, first = p_lines[-1].strip(), n_lines[0].strip()
    if len(last) < 12 or not first:
        return False
    if last.endswith(_END_PUNCT):
        return False
    if _STRUCT_START.match(last) or _STRUCT_START.match(first):
        return False
    if p_lines[-1].startswith("    "):
        return False
    return True


def merge_pages(pages_dir: Path, failed_path: Path, out_path: Path,
                join: bool = True, markers: bool = False) -> int:
    items: Dict[int, str] = {}
    for p in pages_dir.glob("*.json"):
        if p.stem.isdigit():
            data = load_json(p, {})
            text = (data.get("translation") or "").strip()
            if "edited" in data:  # 人工修訂優先，層級不再自動校正
                items[int(p.stem)] = data["edited"].strip()
            elif "toc" in data:  # 有書籤的書
                items[int(p.stem)] = apply_toc(text, data["toc"], data.get("toc_parent", 0))[0]
            else:
                items[int(p.stem)] = apply_levels(text, data.get("heading_levels"))[0]
    failed = load_json(failed_path, {}).get("pages", {})
    for k in failed:
        if str(k).isdigit() and int(k) not in items:
            items[int(k)] = f"<!-- ⚠️ 第 {int(k)} 頁翻譯失敗，請重新執行以重試 -->"

    buf, prev = "", ""
    for n in sorted(items):
        text = items[n]
        if not text:
            continue
        chunk = f"<!-- p.{n} -->\n\n{text}" if markers else text
        if not buf:
            buf = chunk
        elif join and not markers and _looks_split(prev, text):
            a, b = buf[-1], text[0]
            buf += (" " if (a.isascii() and a.isalnum() and b.isascii() and b.isalnum()) else "") + text
        else:
            buf += "\n\n" + chunk
        prev = text
    if buf:
        write_text_atomic(out_path, buf.rstrip() + "\n")
    return len(items)
