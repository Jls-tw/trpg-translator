# -*- coding: utf-8 -*-
"""修訂頁以外的兩種開啟對象：單一 Markdown 檔、只看原文的 PDF。介面與 review.Book 相同。"""
from __future__ import annotations
from pathlib import Path
from typing import Dict

from .review import count_text, page_text, replace_text
from .util import write_text_atomic


class MdFile:
    kind = "md"

    def __init__(self, path: Path):
        self.path = Path(path)
        raw = self.path.read_bytes().decode("utf-8-sig")  # 非 UTF-8 直接丟例外，避免存壞
        self.newline = "\r\n" if "\r\n" in raw else "\n"
        self.text = self.original = raw.replace("\r\n", "\n").rstrip("\n")
        self.prev = None
        self.folder = self.path.parent
        self.undo_path = self.path.with_name(self.path.name + ".bak")

    def numbers(self):
        return [1]

    def load(self, _n) -> dict:
        data = {"translation": self.original, "edited": self.text}
        if self.prev is not None:
            data["prev"] = self.prev
        return data

    def status(self, _n) -> str:
        return "edited" if self.text != self.original else "todo"

    def set_status(self, _n, _status) -> None:
        pass

    def save(self, _n, text: str) -> bool:
        text = text.rstrip("\n")
        if text == self.text:
            return False
        if not self.undo_path.exists():  # 第一次覆寫前留原檔
            self.undo_path.write_bytes(self.path.read_bytes())
        write_text_atomic(self.path, (text + "\n").replace("\n", self.newline))
        self.prev, self.text = self.text, text
        return True

    def undo(self, n) -> bool:
        return self.prev is not None and self.save(n, self.prev)

    def restore_machine(self, n) -> bool:
        return self.save(n, self.original)

    def search(self, needle: str):
        count = count_text(page_text(self.load(1)), needle) if needle else 0
        return [(1, count)] if count else []

    def replace_all(self, needle: str, repl: str) -> int:
        hits = self.search(needle)
        if not hits or needle == repl:
            return 0
        self._before_replace = self.text
        self.save(1, replace_text(self.text, needle, repl))
        return hits[0][1]

    def undo_replace(self) -> int:
        before = getattr(self, "_before_replace", None)
        return int(before is not None and self.save(1, before))

    def can_undo_replace(self) -> bool:
        return getattr(self, "_before_replace", None) is not None

    def glossary(self) -> Dict[str, str]:
        return {}

    def find_pdf(self):
        return None


class PdfOnly:
    kind = "pdf"

    def __init__(self, path: Path):
        self.path = Path(path)
        self.folder = self.path.parent
        self.undo_path = self.folder / ".no-undo"
        self.count = 0  # 開啟 PDF 後填入

    def numbers(self):
        return list(range(1, self.count + 1))

    def load(self, _n) -> dict:
        return {}

    def status(self, _n) -> str:
        return "missing"

    def glossary(self) -> Dict[str, str]:
        return {}

    def find_pdf(self):
        return self.path
