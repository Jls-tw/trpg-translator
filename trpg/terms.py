# -*- coding: utf-8 -*-
"""英文術語比對：看單字邊界與複數，翻譯挑術語與校對共用。"""
from __future__ import annotations
import re
from typing import Iterable, List


def term_pattern(term: str) -> re.Pattern:
    """「Can」不會命中「Canes」；字尾可接複數；3 個字母以內區分大小寫；詞中空格可跨行。"""
    words = term.split()
    last = words[-1]
    if len(term.strip()) <= 3:
        tail = re.escape(last) + "s?"
    elif re.search(r"ies$", last, re.I):               # 詞條是複數，也要認得單數
        tail = re.escape(last[:-3]) + "(?:y|ie|ies)"
    elif len(last) > 2 and last[-1] in "yY" and last[-2].lower() not in "aeiou":
        tail = re.escape(last[:-1]) + "(?:y|ies)"
    elif re.search(r"(ss|x|ch|sh)es$", last, re.I):
        tail = re.escape(last[:-2]) + "(?:es)?"
    elif re.search(r"(ss|x|z|ch|sh)$", last, re.I):
        tail = re.escape(last) + "(?:es)?"
    elif len(last) > 3 and last[-1] in "sS":
        tail = re.escape(last[:-1]) + "s?"
    else:
        tail = re.escape(last) + "s?"
    body = r"[\s\-]+".join([*map(re.escape, words[:-1]), tail])
    body = body.replace("'", "['’]")
    flags = 0 if len(term.strip()) <= 3 else re.IGNORECASE
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", flags)


def found_terms(text: str, terms: Iterable[str]) -> List[str]:
    """text 裡出現的術語。長詞優先：已被長詞涵蓋的位置不再算給短詞。"""
    text = re.sub(r"-\s*\n\s*", "", text)  # 接回行末斷字
    taken: list = []
    hits = []
    for term in sorted((t for t in terms if t.strip()), key=len, reverse=True):
        spans = [m.span() for m in term_pattern(term).finditer(text)]
        free = [s for s in spans if not any(a <= s[0] and s[1] <= b for a, b in taken)]
        if free:
            hits.append(term)
            taken += free
    return hits
