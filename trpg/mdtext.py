# -*- coding: utf-8 -*-
"""Markdown 文字處理：整理文字、表格操作、預覽用解析。不依賴介面。"""
from __future__ import annotations
import re
from typing import List, Tuple

_CJK = r"[\u3400-\u9fff\u3000-\u303f\uff00-\uffef]"
_BLOCK = re.compile(r"^\s*(#{1,6}\s|[-*+]\s|\d+\.\s|>|\||```|---+\s*$|<!--)")


def join_lines(text: str) -> str:
    """接回被硬斷行的段落；空行、標題、清單、表格、引言、程式碼區塊不動。中文之間不加空格。"""
    out: List[str] = []
    fenced = False
    for line in text.split("\n"):
        fence = line.strip().startswith("```")
        prev = out[-1] if out else ""
        if (not fenced and not fence and line.strip() and prev.strip() and not _BLOCK.match(line)
                and not re.match(r"^\s*(#{1,6}\s|\||```|---+\s*$)", prev)):
            a, b = prev.rstrip(), line.strip()
            gap = "" if re.match(_CJK, a[-1]) or re.match(_CJK, b[0]) else " "
            if a.endswith("-") and b[:1].islower():  # 英文斷字
                a, gap = a[:-1], ""
            out[-1] = a + gap + b
        else:
            out.append(line)
        fenced ^= fence
    return "\n".join(out)


def squeeze_spaces(text: str) -> str:
    """連續空格併成一個、去掉行尾與中文之間的空格；保留行首縮排。"""
    lines = []
    for line in text.split("\n"):
        indent = line[:len(line) - len(line.lstrip(" "))]
        body = re.sub(r" {2,}", " ", line.strip())
        lines.append(indent + re.sub(rf"(?<={_CJK}) (?={_CJK})", "", body))
    return "\n".join(lines)


def fullwidth_punct(text: str) -> str:
    """中文後面的半形標點轉全形（數字、英文、網址不受影響）。"""
    for half, full in zip(",!?:;", "，！？：；"):
        text = re.sub(rf"(?<={_CJK}){re.escape(half)} ?", full, text)
    text = re.sub(rf"(?<={_CJK})\.(?![\w.]) ?", "。", text)
    return re.sub(rf"(?<!\])\(([^()\n]*{_CJK}[^()\n]*)\)", r"（\1）", text)


# ---------- 內嵌圖片摺疊 ----------
_DATA_URI = re.compile(r"data:image/[\w.+-]+;base64,[A-Za-z0-9+/=]{200,}")
_MARK = re.compile(r"內嵌圖片#(\d+)（\d+ KB，已摺疊）")


def fold_images(text: str, store: List[str]) -> str:
    """把超長的 base64 圖片資料換成短標記（原資料存進 store），避免文字元件排版超長行而卡死。"""
    def mark(m):
        uri = m.group()
        if uri not in store:
            store.append(uri)
        return f"內嵌圖片#{store.index(uri) + 1}（{max(1, len(uri) * 3 // 4096)} KB，已摺疊）"
    return _DATA_URI.sub(mark, text)


def unfold_images(text: str, store: List[str]) -> str:
    def original(m):
        i = int(m.group(1)) - 1
        return store[i] if 0 <= i < len(store) else m.group()
    return _MARK.sub(original, text)


# ---------- 表格 ----------
def split_row(line: str) -> List[str]:
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return [c.strip() for c in re.split(r"(?<!\\)\|", body)]


def is_separator(line: str) -> bool:
    cells = split_row(line)
    return "|" in line and all(re.fullmatch(r":?-+:?", c) for c in cells)


def edit_table(lines: List[str], row: int, col: int, op: str) -> List[str]:
    """對整個表格做操作。row/col 是游標所在列、欄（0 起算，列含分隔線）。"""
    rows = [split_row(x) for x in lines]
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    sep = next((i for i, x in enumerate(lines) if is_separator(x)), None)
    if sep is None:
        sep = 1
        rows.insert(1, ["---"] * width)
    col = min(col, width - 1)
    if op in ("row_above", "row_below"):
        at = max(row + (op == "row_below"), sep + 1)
        rows.insert(at, [""] * width)
    elif op == "row_delete" and row > sep:
        del rows[row]
    elif op in ("col_left", "col_right"):
        at = col + (op == "col_right")
        for i, r in enumerate(rows):
            r.insert(at, "---" if i == sep else "")
    elif op == "col_delete" and width > 1:
        for r in rows:
            del r[col]
    elif op.startswith("align_"):
        rows[sep][col] = {"align_left": ":---", "align_center": ":---:", "align_right": "---:"}[op]
    return ["| " + " | ".join(r) + " |" for r in rows]


# ---------- 預覽解析 ----------
_REF_DEF = re.compile(r"^ {0,3}\[([^\]]+)\]:\s*(?:<([^>]*)>|(\S+)).*$")
_IMAGE = re.compile(r"!\[([^\]]*)\](?:\(\s*<?([^)>]*?)>?(?:\s+\"[^\"]*\")?\s*\)|\[([^\]]*)\])")
_INLINE = re.compile(r"`([^`]+)`|\*\*(.+?)\*\*|~~(.+?)~~|\*(?!\s)([^*]+?)\*|\[([^\]]+)\]\(([^)]*)\)")


def cell_images(cell: str) -> Tuple[str, list]:
    """儲存格 →（去掉圖片後的文字, [(說明, 來源)]）。"""
    found = [(m.group(1), m.group(2) or "") for m in _IMAGE.finditer(cell)]
    return "".join(c for c, _t in inline(_IMAGE.sub("", cell))).strip(), found


def inline(text: str, tags: Tuple[str, ...] = ()) -> List[Tuple[str, Tuple[str, ...]]]:
    out, pos = [], 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            out.append((text[pos:m.start()], tags))
        code, bold, strike, italic, label, _url = m.groups()
        if code is not None:
            out.append((code, tags + ("code",)))
        elif label is not None:
            out += inline(label, tags + ("link",))
        else:
            name = "bold" if bold is not None else "strike" if strike is not None else "italic"
            out += inline(bold or strike or italic, tags + (name,))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], tags))
    if not tags or "code" not in tags:  # Google 文件匯出的跳脫符號（1\. 之類）不顯示反斜線
        out = [(c if "code" in t else re.sub(r"\\([\\`*_{}\[\]()#+\-.!>~|=])", r"\1", c), t) for c, t in out]
    return out


def blocks(markdown: str) -> List[tuple]:
    """回傳 [("line", [(文字, 標籤)])、("table", [[儲存格]]) 或 ("image", 說明, 來源)]。註解不顯示。"""
    lines = re.sub(r"<!--.*?-->", "", markdown, flags=re.S).split("\n")
    refs, kept, fenced = {}, [], False
    for line in lines:  # 先收集 [名稱]: 網址，定義行本身不顯示
        fenced ^= line.strip().startswith("```")
        d = None if fenced else _REF_DEF.match(line)
        if d:
            refs[d.group(1).lower()] = d.group(2) if d.group(2) is not None else d.group(3)
        else:
            kept.append(line)
    lines = kept
    out: List[tuple] = []
    i, fenced = 0, False
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            fenced = not fenced
        elif fenced:
            out.append(("line", [(line, ("codeblock",))]))
        elif line.lstrip().startswith("|") and i + 1 < len(lines) and is_separator(lines[i + 1]):
            rows = [split_row(line)]
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            def resolve(img):  # 儲存格裡的參照式圖片改成直接寫法
                alt, url, ref = img.groups()
                return f"![{alt}]({url if url is not None else refs.get((ref or alt).lower(), '')})"
            out.append(("table", [[_IMAGE.sub(resolve, c) for c in row] for row in rows]))
            continue
        elif _IMAGE.search(line):
            pos = 0
            for img in _IMAGE.finditer(line):
                before = line[pos:img.start()]
                if before.strip():
                    out.append(("line", inline(before)))
                alt, url, ref = img.groups()
                src = url if url is not None else refs.get((ref or alt).lower(), "")
                out.append(("image", alt, src))
                pos = img.end()
            if line[pos:].strip():
                out.append(("line", inline(line[pos:])))
        else:
            quote = re.match(r"^\s*(?:>\s?)+", line)
            base = ("quote",) if quote else ()
            body = line[quote.end():] if quote else line
            head = re.match(r"^(#{1,6})\s+(.*)$", body)
            item = re.match(r"^(\s*)([-*+]|\d+\.)\s+(\[[ xX]\]\s+)?(.*)$", body)
            if head:
                out.append(("line", inline(head.group(2), base + (f"h{min(len(head.group(1)), 4)}",))))
            elif re.fullmatch(r"\s*(-{3,}|\*{3,}|_{3,})\s*", body):
                out.append(("line", [("─" * 30, base + ("rule",))]))
            elif item:
                indent, mark, box, rest = item.groups()
                mark = ("☑ " if "x" in box.lower() else "☐ ") if box else "• " if mark in "-*+" else mark + " "
                tags = base + ("item",)
                out.append(("line", [("    " * (len(indent) // 2) + mark, tags)] + inline(rest, tags)))
            else:
                out.append(("line", inline(body, base)))
        i += 1
    return out
