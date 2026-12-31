# -*- coding: utf-8 -*-
"""術語庫整理：問題偵測、排序、出現位置、套用回譯文。glossary.json 格式不變，審核狀態另存。"""
from __future__ import annotations
import difflib
import re
from pathlib import Path
from typing import Dict, List, Optional

from .mdtext import fold_images, unfold_images
from .review import Book, page_text
from .terms import term_pattern
from .util import load_json, save_json

FLAGS = {"mismatch": "譯名不一致", "plural": "單複數重複", "similar": "拼字相近", "rude": "不雅詞",
         "common": "易誤套的一般單字", "untranslated": "未翻"}
RUDE = ("小日本", "日本鬼子", "鬼子", "支那", "黑鬼", "阿三", "棒子", "韃子", "弱智", "智障")
COMMON = set("""art aim bowl deck flat bank spine turn beat style body mind soul health energy speed craft
grit balance stun trouble manual stat feedback rat skater runner biker boarder initiative""".split())


def base_key(term: str) -> str:
    """忽略大小寫、標點、連字號與單複數後的比對鍵。"""
    words = re.sub(r"[^a-z0-9 ]", "", term.lower().replace("-", " ")).split()

    def single(w):
        if len(w) > 4 and w.endswith("ies"):
            return w[:-3] + "y"
        if len(w) > 4 and re.search(r"(ss|x|ch|sh)es$", w):
            return w[:-2]
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            return w[:-1]
        return w

    return " ".join(single(w) for w in words)


def similar_kind(a: str, b: str) -> str:
    """"spelling" = 同一個詞的不同拼法；"extra" = 只差一個插入的詞（3 詞以上）；"" = 無關。"""
    x, y = base_key(a).split(), base_key(b).split()
    if x == y:
        return ""
    if len(x) == len(y):
        diff = [(i, j) for i, j in zip(x, y) if i != j]
        if len(diff) == 1:
            i, j = diff[0]
            if min(len(i), len(j)) >= 6 and difflib.SequenceMatcher(None, i, j).ratio() >= 0.8:
                return "spelling"
        return ""
    short, long_ = sorted((x, y), key=len)
    if len(short) >= 3 and len(long_) == len(short) + 1:
        if any(long_[:i] + long_[i + 1:] == short for i in range(len(long_))):
            return "extra"
    return ""


def analyze(glossary: Dict[str, str]) -> Dict[str, List[tuple]]:
    """{詞條: [(問題代碼, 說明)]}。都是「待確認」，由使用者判斷。"""
    out: Dict[str, List[tuple]] = {k: [] for k in glossary}
    groups: dict = {}
    for k in glossary:
        groups.setdefault(base_key(k), []).append(k)
    for same in groups.values():
        for k in same if len(same) > 1 else []:
            out[k].append(("plural", "與 " + "、".join(x for x in same if x != k) + " 是同一個詞"))
    keys = list(glossary)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            kind = similar_kind(a, b)
            if not kind:
                continue
            for me, other in ((a, b), (b, a)):
                note = f"{other}＝{glossary[other]}"
                out[me].append(("similar", "拼法相近：" + note))
                if glossary[a] != glossary[b]:
                    out[me].append(("mismatch", "相近詞譯名不同：" + note))
    for part, zh in glossary.items():  # 單一詞（如 Velo）出現在較長的詞條裡，譯名要對得上
        if " " in part or len(part) < 3 or part.lower() in COMMON:  # 一般單字（beat、mind）不做組成詞比對
            continue
        for whole, zh2 in glossary.items():
            if " " in whole and term_pattern(part).search(whole) and zh and zh not in zh2 and part not in zh2:
                out[part].append(("mismatch", f"{whole}＝{zh2} 沒有用「{zh}」"))
                out[whole].append(("mismatch", f"{part}＝{zh}，這裡沒有沿用"))
    for k, v in glossary.items():
        bad = next((w for w in RUDE if w in v), "")
        if bad:
            out[k].append(("rude", f"譯名含「{bad}」"))
        if " " not in k and base_key(k) in {base_key(w) for w in COMMON}:
            out[k].append(("common", "一般用法可能被硬套成術語"))
        if k == v:
            out[k].append(("untranslated", "保留原文"))
    return out


def sort_terms(terms: list, glossary: dict, mode: str, found: dict, reverse=False, skip_the=True) -> list:
    """mode：order 出現順序／alpha 原文字母／count 次數／zh 譯名。found = occurrences() 的結果。"""
    index = {k: i for i, k in enumerate(glossary)}

    def alpha(k):
        low = k.lower().lstrip("\"'“‘")
        return low[4:] if skip_the and low.startswith("the ") else low

    keys = {"alpha": alpha, "zh": lambda k: (glossary[k], alpha(k)),
            "count": lambda k: (found.get(k, {}).get("count", 0), alpha(k))}
    if mode == "order":
        if not found:  # 沒有原文：用加入術語庫的順序
            return sorted(terms, key=index.get, reverse=reverse)
        hit = sorted((k for k in terms if k in found), key=lambda k: found[k]["first"], reverse=reverse)
        return hit + sorted((k for k in terms if k not in found), key=index.get)  # 找不到的固定排最後
    return sorted(terms, key=keys[mode], reverse=reverse)


def source_pages(pdf: Path) -> List[str]:
    import pypdf
    out = []
    for page in pypdf.PdfReader(str(pdf)).pages:
        try:
            out.append(re.sub(r"-\n", "", page.extract_text() or ""))
        except Exception:
            out.append("")
    return out


def occurrences(pages: List[str], terms) -> Dict[str, dict]:
    """{詞條: {count, first: (頁, 位置), pages: [頁碼]}}。"""
    out: Dict[str, dict] = {}
    for term in terms:
        if not term.strip():
            continue
        pattern = term_pattern(term)
        for n, text in enumerate(pages, 1):
            for m in pattern.finditer(text):
                info = out.setdefault(term, {"count": 0, "first": (n, m.start()), "pages": []})
                info["count"] += 1
                if not info["pages"] or info["pages"][-1] != n:
                    info["pages"].append(n)
    return out


class GlossaryBook:
    def __init__(self, folder: Path):
        self.book = Book(folder)
        self.path = self.book.folder / "glossary.json"
        self.review_path = self.book.folder / "glossary_review.json"

    def terms(self) -> Dict[str, str]:
        data = load_json(self.path, {})
        if self.path.exists() and not data and self.path.stat().st_size > 4:
            raise ValueError("glossary.json 讀取失敗，為避免覆蓋不做任何修改")
        return {str(k): str(v) for k, v in data.items()}

    def review(self) -> dict:
        data = load_json(self.review_path, {})
        data = data if isinstance(data, dict) else {}
        return {"confirmed": data.get("confirmed", []), "disabled": data.get("disabled", {}),
                "conflicts": data.get("conflicts", []), "renames": data.get("renames", {})}

    def _save(self, terms=None, **review) -> None:
        if terms is not None:
            save_json(self.path, terms)
        if review:
            save_json(self.review_path, {**self.review(), **review})

    def rename(self, term: str, chinese: str) -> None:
        """改譯名；舊譯名記下來，之後可以套用回譯文。"""
        terms, info = self.terms(), self.review()
        old = terms.get(term)
        if not chinese or old == chinese:
            return
        terms[term] = chinese
        renames = info["renames"]
        olds = [x for x in renames.get(term, []) if x != chinese]
        if old and old not in olds:
            olds.append(old)
        renames[term] = olds
        self._save(terms, renames=renames)

    def confirm(self, term: str, on: bool = True) -> None:
        ids = set(self.review()["confirmed"])
        ids.add(term) if on else ids.discard(term)
        self._save(confirmed=sorted(ids))

    def disable(self, term: str) -> None:
        """從術語庫移到停用清單：翻譯不再使用，也不會被自動加回。"""
        terms, info = self.terms(), self.review()
        if term in terms:
            info["disabled"][term] = terms.pop(term)
            self._save(terms, disabled=info["disabled"])

    def enable(self, term: str) -> None:
        terms, info = self.terms(), self.review()
        if term in info["disabled"]:
            terms[term] = info["disabled"].pop(term)
            self._save(terms, disabled=info["disabled"])

    def delete(self, term: str) -> None:
        terms, info = self.terms(), self.review()
        terms.pop(term, None)
        info["disabled"].pop(term, None)
        self._save(terms, disabled=info["disabled"])

    def merge(self, source: str, target: str) -> None:
        """source 併入 target：source 的譯名記為 target 的舊譯名。"""
        terms, info = self.terms(), self.review()
        if source == target or source not in terms or target not in terms:
            return
        old = terms.pop(source)
        renames = info["renames"]
        if old != terms[target]:
            renames[target] = [*[x for x in renames.get(target, []) if x != old], old]
        info["disabled"][source] = terms[target]
        self._save(terms, renames=renames, disabled=info["disabled"])

    # ---------- 套用回譯文 ----------
    def find_in_translation(self, old: str, new: str) -> List[dict]:
        """譯文中 old 的每一處。已經是 new 的一部分（如 法術 於 法術位）不列。"""
        hits = []
        for n in self.book.numbers() if old else []:
            text = fold_images(page_text(load_json(self.book.page_file(n), {})), [])
            covered = [m.span() for m in re.finditer(re.escape(new), text)] if old in new else []
            for m in re.finditer(re.escape(old), text):
                if any(a <= m.start() and m.end() <= b for a, b in covered):
                    continue
                line = text[max(0, m.start() - 22): m.end() + 22].replace("\n", " ")
                hits.append({"page": n, "pos": m.start(), "context": line})
        return hits

    def apply(self, old: str, new: str, hits: List[dict]) -> int:
        """只取代選取的位置；寫進修訂欄，整批可用 undo() 復原。"""
        by_page: dict = {}
        for h in hits:
            by_page.setdefault(h["page"], []).append(h["pos"])
        if not by_page or old == new:
            return 0
        save_json(self.book.undo_path, {str(n): self.book.load(n) for n in by_page})
        done = 0
        for n, positions in by_page.items():
            store: list = []
            text = fold_images(page_text(self.book.load(n)), store)
            for pos in sorted(positions, reverse=True):
                if text[pos:pos + len(old)] == old:  # 內容若已變動就略過，不猜位置
                    text = text[:pos] + new + text[pos + len(old):]
                    done += 1
            self.book.save(n, unfold_images(text, store))
        return done

    def undo(self) -> int:
        return self.book.undo_replace()


def register_term(glossary: Dict[str, str], known: set, review: dict, english: str, chinese: str) -> Optional[str]:
    """翻譯時新增術語的規則。回傳實際寫入的譯名；重複或停用回傳 None。
    known 是現有詞條的 base_key 集合。拼法相近的沿用舊譯名，並記進 review["conflicts"]。"""
    key = base_key(english)
    if not key or key in known or english in review.get("disabled", {}):
        return None
    for old, zh in list(glossary.items()):
        kind = similar_kind(english, old)
        if kind:
            used = zh if kind == "spelling" else chinese
            if zh != chinese:
                review.setdefault("conflicts", []).append(
                    {"term": english, "proposed": chinese, "existing": old, "existing_zh": zh, "used": used})
            chinese = used
            break
    glossary[english] = chinese
    known.add(key)
    return chinese
