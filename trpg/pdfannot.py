# -*- coding: utf-8 -*-
"""PDF 標準註解（螢光筆、便利貼）的讀寫，用 pypdf。寫入一律輸出到指定檔案，原檔由呼叫端決定是否保留。"""
from __future__ import annotations
import datetime
import os
import uuid
from pathlib import Path
from typing import Callable, Dict, List

import pypdf
from pypdf.generic import (ArrayObject, DictionaryObject, FloatObject, NameObject, NumberObject,
                           StreamObject, TextStringObject)

MARKUP = ("/Highlight", "/Underline", "/StrikeOut", "/Squiggly", "/Text", "/FreeText")
KINDS = {"/Highlight": "螢光", "/Underline": "底線", "/StrikeOut": "刪除線", "/Squiggly": "波浪線",
         "/Text": "便利貼", "/FreeText": "文字框"}
AUTHOR = "TRPG Translator"
SUFFIX = "_標註"


def annotated_path(folder: Path, pdf: Path) -> Path:
    """標記另存的位置；已經是標記檔就沿用。"""
    pdf = Path(pdf)
    return pdf if pdf.stem.endswith(SUFFIX) else Path(folder) / f"{pdf.stem}{SUFFIX}.pdf"


def is_signed(path: Path) -> bool:
    try:
        form = pypdf.PdfReader(str(path)).trailer["/Root"].get("/AcroForm")
        return bool(form and int(form.get_object().get("/SigFlags", 0)))
    except Exception:
        return False


def _floats(values) -> ArrayObject:
    return ArrayObject([FloatObject(round(float(v), 3)) for v in values])


def read(path: Path) -> Dict[int, List[dict]]:
    """{頁碼: [標記]}。index 是該頁 /Annots 內的位置。"""
    out: Dict[int, List[dict]] = {}
    for n, page in enumerate(pypdf.PdfReader(str(path)).pages, 1):
        for index, ref in enumerate(page.get("/Annots") or []):
            try:
                a = ref.get_object()
                kind = str(a.get("/Subtype"))
                if kind not in MARKUP:
                    continue
                x0, y0, x1, y1 = (float(v) for v in a["/Rect"])
                q = [float(v) for v in a.get("/QuadPoints", [])]
                quads = [(min(q[i:i + 8:2]), min(q[i + 1:i + 8:2]), max(q[i:i + 8:2]), max(q[i + 1:i + 8:2]))
                         for i in range(0, len(q) - 7, 8)]
                color = [float(v) for v in a.get("/C", [])]
                out.setdefault(n, []).append({
                    "index": index, "kind": kind, "rect": (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)),
                    "quads": quads, "text": str(a.get("/Contents", "")), "author": str(a.get("/T", "")),
                    "color": "#%02x%02x%02x" % tuple(round(c * 255) for c in color) if len(color) == 3 else "#ffeb3b",
                    "ours": str(a.get("/NM", "")).startswith("trpg-")})
            except Exception:
                continue  # 單一損壞的註解不影響其他
    return out


def _rgb(color: str):
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _appearance(writer, annot, color: str) -> None:
    """螢光筆的外觀資料：有些閱讀器不會自己畫，沒有這個就看不到。"""
    q = [float(v) for v in annot["/QuadPoints"]]
    ops = ["/G gs", "%.4f %.4f %.4f rg" % _rgb(color)]
    for i in range(0, len(q) - 7, 8):
        xs, ys = q[i:i + 8:2], q[i + 1:i + 8:2]
        ops.append("%.3f %.3f %.3f %.3f re" % (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)))
    ops.append("f")
    stream = StreamObject()
    stream.set_data("\n".join(ops).encode("ascii"))
    stream.update({
        NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
        NameObject("/BBox"): ArrayObject(annot["/Rect"]),
        NameObject("/Resources"): DictionaryObject({NameObject("/ExtGState"): DictionaryObject({
            NameObject("/G"): DictionaryObject({NameObject("/BM"): NameObject("/Multiply")})})}),
    })
    annot[NameObject("/AP")] = DictionaryObject({NameObject("/N"): writer._add_object(stream)})


def _write(source: Path, target: Path, change: Callable) -> None:
    writer = pypdf.PdfWriter(clone_from=str(source))
    change(writer)
    tmp = Path(str(target) + ".tmp")
    try:
        with open(tmp, "wb") as fh:
            writer.write(fh)
        os.replace(tmp, target)  # 目標被其他軟體鎖住時會丟例外，原檔不受影響
    finally:
        if tmp.exists():
            tmp.unlink()


def _base(subtype: str, rect, color: str, text: str) -> DictionaryObject:
    stamp = datetime.datetime.now().strftime("D:%Y%m%d%H%M%S")
    return DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject(subtype),
        NameObject("/Rect"): _floats(rect), NameObject("/C"): _floats(_rgb(color)),
        NameObject("/Contents"): TextStringObject(text), NameObject("/T"): TextStringObject(AUTHOR),
        NameObject("/M"): TextStringObject(stamp), NameObject("/F"): NumberObject(4),
        NameObject("/NM"): TextStringObject(f"trpg-{uuid.uuid4().hex}"),
    })


def _append(writer, n: int, annot) -> None:
    page = writer.pages[n - 1]
    if "/Annots" not in page:
        page[NameObject("/Annots")] = ArrayObject()
    page["/Annots"].get_object().append(writer._add_object(annot))


def add_highlight(source: Path, target: Path, n: int, rects, color: str, text: str = "") -> None:
    def change(writer):
        box = (min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects))
        annot = _base("/Highlight", box, color, text)
        annot[NameObject("/QuadPoints")] = _floats(
            v for l, b, r, t in rects for v in (l, t, r, t, l, b, r, b))
        _appearance(writer, annot, color)
        _append(writer, n, annot)
    _write(source, target, change)


def add_note(source: Path, target: Path, n: int, x: float, y: float, color: str, text: str) -> None:
    def change(writer):
        annot = _base("/Text", (x, y - 20, x + 20, y), color, text)
        annot[NameObject("/Name")] = NameObject("/Comment")
        _append(writer, n, annot)
    _write(source, target, change)


def update(source: Path, target: Path, n: int, index: int, text: str = None, color: str = None) -> None:
    def change(writer):
        annot = writer.pages[n - 1]["/Annots"][index].get_object()
        if text is not None:
            annot[NameObject("/Contents")] = TextStringObject(text)
            annot.pop("/RC", None)  # 別的軟體的格式化附註會蓋過 /Contents
        if color is not None:
            annot[NameObject("/C")] = _floats(_rgb(color))
            if annot.get("/Subtype") == "/Highlight" and "/QuadPoints" in annot:
                _appearance(writer, annot, color)
            else:
                annot.pop("/AP", None)
    _write(source, target, change)


def delete(source: Path, target: Path, n: int, index: int) -> None:
    def change(writer):
        annots = writer.pages[n - 1]["/Annots"].get_object()
        gone = annots[index].get_object()
        keep = [ref for i, ref in enumerate(annots) if i != index and not (
            ref.get_object().get("/Subtype") == "/Popup" and ref.get_object().raw_get("/Parent").get_object() is gone)]
        writer.pages[n - 1][NameObject("/Annots")] = ArrayObject(keep)
    _write(source, target, change)
