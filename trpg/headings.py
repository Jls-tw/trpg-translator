# -*- coding: utf-8 -*-
"""原文標題：優先用 PDF 書籤決定層級；沒有書籤的書依文字層字級判斷。供提示詞使用，並在合併時校正譯文的 # 數量。"""
from __future__ import annotations
import re
from collections import Counter
from typing import List, Optional, Tuple

# (字級 ÷ 內文字級) 的下限 → Markdown 層級。用比例而非固定字級，換一本書也適用。
_TIERS = ((2.5, 1), (2.0, 2), (1.3, 3))
_CHAPTER = re.compile(r"^(CHAPTER|PART|APPENDIX)\s+\S+$", re.I)
_HEAD_LINE = re.compile(r"^((?:>\s*)*)(#{1,6})(?=\s)")


def _undouble(s: str) -> str:
    """描邊特效字會抽出成「MMIIRRTTHH」：逐字兩兩相同時還原。"""
    c = s.replace(" ", "")
    if len(c) >= 6 and len(c) % 2 == 0 and c[::2] == c[1::2]:
        return " ".join(w[::2] if w[::2] == w[1::2] else w for w in s.split())
    return s


def page_chunks(page) -> List[Tuple[float, float, float, str]]:
    """回傳 [(字級, x, y, 文字)]，順序同 PDF 內容串流。"""
    out: List[Tuple[float, float, float, str]] = []

    def visit(text, cm, tm, font, size):
        if not text.strip():
            return
        a, b, c, d, e, f = tm
        real = size * abs(c * cm[1] + d * cm[3])
        if real >= 4:  # 更小的是隱藏的輔助文字
            out.append((round(real, 1), e * cm[0] + f * cm[2] + cm[4], e * cm[1] + f * cm[3] + cm[5], text))

    page.extract_text(visitor_text=visit)
    seen: dict = {}  # 描邊特效字會在同一位置畫兩次以上
    for s, x, y, t in out:
        seen.setdefault((t.strip(), round(x), round(y)), (s, x, y, t))
    return list(seen.values())


def body_size(chunks) -> float:
    """字元數最多的字級（= 內文）。"""
    count: Counter = Counter()
    for size, _x, _y, text in chunks:
        count[round(size * 2) / 2] += len(text.strip())
    return count.most_common(1)[0][0] if count else 0.0


def find_headings(chunks, book_body: float, width: float = 612.0) -> List[Tuple[int, str]]:
    """回傳本頁 [(層級, 原文標題)]。"""
    if not chunks or book_body <= 0:
        return []
    body = book_body
    if sum(len(c[3]) for c in chunks) >= 300:  # 整頁放大的版面（角色卡、封底等）改用本頁內文字級
        body = max(body, body_size(chunks))

    lines: list = []  # 同一基線的片段併成一行
    for c in chunks:
        if lines and abs(lines[-1][-1][2] - c[2]) < 3:
            lines[-1].append(c)
        else:
            lines.append([c])

    # 流程步驟框旁的超大號數字：旁邊的框名不算標題
    steps = [(x, y) for s, x, y, t in chunks if t.strip().isdigit() and s >= body * 3]

    found = []  # [層級, 文字, x, y, 字級]
    for ln in lines:
        total = sum(len(c[3].strip()) for c in ln)
        big = [c for c in ln if c[0] >= body * _TIERS[-1][0]]
        if not big or sum(len(c[3].strip()) for c in big) < total * 0.7:  # 段首放大字不算
            continue
        text = _undouble(re.sub(r"\s+", " ", "".join(c[3] for c in ln)).strip())
        if len(re.findall(r"[^\W\d_]", text)) < 2 or len(text) > 80 or len(re.findall(r"\d+", text)) >= 3:  # 數值列
            continue
        size, x, y = max(c[0] for c in big), big[0][1], big[0][2]
        if any(sx < x and abs(sy - y) < size * 2 for sx, sy in steps):
            continue
        level = next(lv for ratio, lv in _TIERS if size >= body * ratio)
        prev = found[-1] if found else None
        if prev and prev[0] == level and 0 < prev[3] - y <= size * 1.6 and abs(prev[2] - x) < size * 6:
            prev[1], prev[3] = f"{prev[1]} {text}", y  # 折成兩行的標題
        else:
            found.append([level, text, x, y, size])

    repeated = {t for t, k in Counter(f[1] for f in found).items() if k >= 3}  # 例如空欄位的「EMPTY」
    items: list = []  # [層級, 文字, x, y]
    for level, text, x, y, _size in found:
        if text in repeated or len(text) > 80:  # 併行後過長 = 大字段落
            continue
        if items and _CHAPTER.match(items[-1][1]):  # 「CHAPTER ONE」＋章名 → 一個一級標題
            items[-1][:2] = 1, f"{items[-1][1]}: {text}"
        else:
            items.append([level, text, x, y])
    # 排成閱讀順序：頁面大標在前，其餘先左欄後右欄、由上而下
    items.sort(key=lambda h: (h[0] != 1, h[2] >= width * 0.45, -h[3]))
    return [(h[0], h[1]) for h in items]


def outline_entries(reader, min_entries: int = 5) -> List[Tuple[int, int, str]]:
    """PDF 書籤 [(頁碼, 層級, 標題)]。沒有書籤或太少（不像目錄）時回傳空清單。"""
    found: List[Tuple[int, int, str]] = []

    def walk(items, depth):
        for item in items:
            if isinstance(item, list):
                walk(item, depth + 1)
                continue
            try:
                page = reader.get_destination_page_number(item) + 1
                title = re.sub(r"\s+", " ", str(item.title)).strip()
            except Exception:
                continue
            if page >= 1 and title:
                found.append((page, min(depth, 6), title))

    try:
        walk(reader.outline, 1)
    except Exception:
        return []
    return found if len(found) >= min_entries else []


def toc_prompt_block(entries: List[Tuple[int, str]]) -> str:
    """有書籤的書用的說明；entries 是指向本頁的 [(層級, 原文標題)]。"""
    text = "\n\n【本頁標題】（優先於上面的排版規範）"
    if entries:
        rows = "\n".join(f"- {title}" for _lv, title in entries)
        text += (f"\n以下是本頁的目錄標題：\n<toc_headings>\n{rows}\n</toc_headings>\n"
                 "請把它們譯成繁體中文並用 `#` 標成標題，並在 heading_map 逐一填入原文（照抄清單）與你在譯文中使用的中文標題。")
    return (text + "\n原文中其他獨立成行的小標題也要翻譯並用 `#` 標成標題（`#` 的數量不拘，程式會統一調整）。"
            "原文不是標題的文字不要標成標題。\n")


def _key(title: str) -> str:
    """比對標題用：忽略粗體記號、引號、空白與結尾括號附註。"""
    t = re.sub(r"[*`_]", "", title).strip()
    t = re.sub(r"(?<=.)\s*[（(][^（()）]*[）)]$", "", t)
    return re.sub(r"[\W_]+", "", t).lower()


def apply_toc(markdown: str, toc: List[dict], parent: int) -> Tuple[str, List[str]]:
    """依書籤校正一頁的標題層級。toc 是本頁的 [{level, english, chinese}]，parent 是本頁之前最後一個書籤的層級。
    目錄標題用書籤層級；其他小標排在前一個目錄標題的下一級；第一個書籤之前的改成粗體。
    回傳 (譯文, 在譯文中找不到的目錄標題)。"""
    waiting = list(toc)
    lines, fenced, current = markdown.split("\n"), False, parent
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else _HEAD_LINE.match(ln)
        if not m:
            continue
        title = ln[m.end():].strip()
        hit = next((e for e in waiting
                    if _key(title) in {_key(e.get("chinese", "")), _key(e["english"])} - {""}), None)
        if hit:
            waiting.remove(hit)
            current = level = hit["level"]
        else:
            level = min(current + 1, 6) if current else 0
        lines[i] = m.group(1) + ("#" * level + " " + title if level else f"**{title.strip('*')}**")
    return "\n".join(lines), [e["english"] for e in waiting]


def prompt_block(heads: Optional[List[Tuple[int, str]]]) -> str:
    """附在提示詞後面的說明；heads 為 None（沒有文字層）時不附。"""
    if heads is None:
        return ""
    if not heads:
        return ("\n\n【本頁原文標題】（優先於上面的排版規範）程式沒有在本頁偵測到大字標題。"
                "除非原文確實有獨立成行的小標題（有的話用 `####`），否則不要使用 `#`。\n")
    rows = "\n".join(f"{'#' * lv} {text}" for lv, text in heads)
    return ("\n\n【本頁原文標題】（程式依字型大小判斷，優先於上面的排版規範）\n"
            f"<page_headings>\n{rows}\n</page_headings>\n"
            "清單是英文原文，譯文中的標題必須譯成繁體中文，不可照抄。"
            "翻譯這些標題時，請使用清單中標示的 `#` 數量。清單以外的文字不要標成標題；"
            "若有清單未列出的獨立小標題，改用 **粗體**。清單內明顯是裝飾字或雜訊的項目可忽略。\n")


def apply_levels(markdown: str, levels: Optional[List[int]]) -> Tuple[str, bool]:
    """依原文層級校正譯文標題。回傳 (譯文, 標題數量是否對得上)。
    數量不同就原樣保留；層級組合相同只是順序不同時也不動（多欄版面的閱讀順序不一定相同）。"""
    if not levels:
        return markdown, True
    lines, hits, fenced = markdown.split("\n"), [], False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else _HEAD_LINE.match(ln)
        if m:
            hits.append((i, m))
    if len(hits) != len(levels):
        return markdown, False
    if sorted(len(m.group(2)) for _i, m in hits) != sorted(levels):
        for (i, m), lv in zip(hits, levels):
            lines[i] = m.group(1) + "#" * lv + lines[i][m.end():]
    return "\n".join(lines), True
