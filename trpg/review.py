# -*- coding: utf-8 -*-
"""修訂資料層：讀寫每頁 JSON 裡的人工修訂（edited），機器原譯（translation）保持不動。不依賴介面。"""
from __future__ import annotations
import datetime
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .headings import apply_levels, apply_toc
from .mdtext import fold_images, unfold_images
from .util import load_json, safe_name, save_json

STATUS = {"todo": "未檢查", "edited": "已修改", "done": "已確認", "missing": "缺譯", "skipped": "略過"}
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def machine_text(data: dict) -> str:
    """機器原譯（套用與合併檔相同的標題校正）。"""
    text = (data.get("translation") or "").strip()
    if "toc" in data:
        return apply_toc(text, data["toc"], data.get("toc_parent", 0))[0]
    return apply_levels(text, data.get("heading_levels"))[0]


def page_text(data: dict) -> str:
    """實際採用的譯文：有人工修訂就用修訂。"""
    return data["edited"] if "edited" in data else machine_text(data)


def count_text(text: str, needle: str) -> int:
    """只算看得到的文字，不含內嵌圖片資料。"""
    return fold_images(text, []).count(needle)


def replace_text(text: str, needle: str, repl: str) -> str:
    store: list = []
    return unfold_images(fold_images(text, store).replace(needle, repl), store)


def backup_edits(folder: Path, page_file: Path) -> bool:
    """重翻會刪掉頁面 JSON：有人工修訂的先複製到 review_backup/。"""
    data = load_json(page_file, {})
    if "edited" not in data:
        return False
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    (folder / "review_backup").mkdir(exist_ok=True)
    save_json(folder / "review_backup" / f"{page_file.stem}_{stamp}.json", data)
    return True


class Book:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.pages_dir = self.folder / "pages"
        self.state_path = self.folder / "review_state.json"
        self.undo_path = self.folder / "review_replace_undo.json"
        self.output_md = self.folder / f"{self.folder.name}_翻譯.md"
        self.failed_path = self.folder / "failed_pages.json"

    @staticmethod
    def is_book(folder: Path) -> bool:
        return (Path(folder) / "pages").is_dir()

    def glossary(self) -> Dict[str, str]:
        return {str(k): str(v) for k, v in load_json(self.folder / "glossary.json", {}).items() if k and v}

    def find_pdf(self) -> Optional[Path]:
        saved = load_json(self.state_path, {}).get("pdf")
        cands = [Path(saved)] if saved else []
        for d in (self.folder, self.folder.parent, self.folder.parent.parent):
            if d.is_dir():
                cands += [p for p in d.glob("*.pdf") if safe_name(p.stem) == self.folder.name]
        return next((p for p in cands if p.is_file()), None)

    def set_pdf(self, path: Path) -> None:
        save_json(self.state_path, {**load_json(self.state_path, {}), "pdf": str(path)})  # 保留上次看到的頁碼

    def page_file(self, n: int) -> Path:
        return self.pages_dir / f"{n:04d}.json"

    def numbers(self) -> List[int]:
        return sorted(int(p.stem) for p in self.pages_dir.glob("*.json") if p.stem.isdigit())

    def load(self, n: int) -> dict:
        f = self.page_file(n)
        data = load_json(f, {})
        if f.exists() and not data:  # 讀不懂的檔案不可當成空頁覆寫
            raise ValueError(f"第 {n} 頁的資料檔損壞：{f}")
        return data

    def status(self, n: int) -> str:
        try:
            data = self.load(n)
        except ValueError:
            return "missing"
        if "review_status" in data:
            return data["review_status"]
        if not data:
            return "missing"
        return "skipped" if data.get("skipped") else "todo"

    def set_status(self, n: int, status: str) -> None:
        data = self.load(n)
        if data:
            data["review_status"] = status
            save_json(self.page_file(n), data)

    def save(self, n: int, text: str) -> bool:
        """儲存修訂；內容沒變回傳 False。上一版留在 prev 供復原。"""
        data = self.load(n)
        old = page_text(data) if data else ""
        if text.strip() == old.strip():
            return False
        data = data or {"page": n, "translation": ""}
        data["prev"] = old
        if text.strip() == machine_text(data):
            data.pop("edited", None)
        else:
            data["edited"] = text.strip()
        data["review_status"] = "edited"
        save_json(self.page_file(n), data)
        return True

    def undo(self, n: int) -> bool:
        data = self.load(n)
        return "prev" in data and self.save(n, data["prev"])

    def restore_machine(self, n: int) -> bool:
        data = self.load(n)
        return bool(data) and self.save(n, machine_text(data))

    def search(self, needle: str) -> List[Tuple[int, int]]:
        out = []
        for n in self.numbers() if needle else []:
            count = count_text(page_text(load_json(self.page_file(n), {})), needle)
            if count:
                out.append((n, count))
        return out

    def replace_all(self, needle: str, repl: str) -> int:
        """全書取代；先備份受影響頁面，回傳取代處數。"""
        hits = self.search(needle)
        if not hits or needle == repl:
            return 0
        save_json(self.undo_path, {str(n): self.load(n) for n, _c in hits})
        for n, _c in hits:
            self.save(n, replace_text(page_text(self.load(n)), needle, repl))
        return sum(c for _n, c in hits)

    def undo_replace(self) -> int:
        backup = load_json(self.undo_path, {})
        for n, data in backup.items():
            save_json(self.page_file(int(n)), data)
        if backup:
            self.undo_path.unlink()
        return len(backup)
