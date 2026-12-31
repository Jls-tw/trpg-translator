# -*- coding: utf-8 -*-
"""修訂頁左側的「書籍」與「檔案」瀏覽器。"""
from __future__ import annotations
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .review import Book
from .review_extra import MdFile, PdfOnly
from .util import load_json, safe_name, save_json


class BrowserMixin:
    def prefs(self) -> dict:
        data = load_json(self.prefs_path, {})
        return data if isinstance(data, dict) else {}

    def set_pref(self, **values) -> None:
        try:
            save_json(self.prefs_path, {**self.prefs(), **values})
        except Exception:
            pass  # 只影響下次啟動的偏好

    def build_browser(self, frame: ttk.Frame) -> None:
        frame.rowconfigure(2, weight=1)
        row = ttk.Frame(frame)
        row.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self._tool(row, "open", "開啟書籍資料夾", self.on_open)
        self._tool(row, "comment", "加入要瀏覽的資料夾", self.add_folder)
        self._tool(row, "redo", "重新整理", self.refresh_browser)
        self._tool(row, "clear", "移除加入的資料夾", self.remove_folder)
        self.list_var = tk.StringVar(value="書籍")
        cb = ttk.Combobox(frame, textvariable=self.list_var, values=["書籍", "PDF", "MD"], state="readonly")
        cb.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_browser())
        self.book_tree = tree = ttk.Treeview(frame, show="tree", selectmode="browse")
        tree.column("#0", width=190, stretch=True)
        tree.grid(row=2, column=0, sticky="nsew")
        sb = ttk.Scrollbar(frame, command=tree.yview)
        sb.grid(row=2, column=1, sticky="ns")
        tree.configure(yscrollcommand=sb.set)
        tree.bind("<<TreeviewSelect>>", self._pick_item)
        self._paths: dict = {}

    def roots(self) -> list:
        out = self.app.out_var.get().strip()
        found = []
        for text in [out, *self.prefs().get("folders", [])]:
            p = Path(text) if text else None
            if p and p.is_dir() and p not in found:
                found.append(p)
        return found

    def find_books(self, roots: list = None) -> list:
        """不碰任何介面元件（roots 由呼叫端傳入時），可在背景執行緒呼叫。"""
        books = [Path(text) for text in self.prefs().get("recent", [])]
        for root in self.roots() if roots is None else roots:
            try:
                books += [root] if Book.is_book(root) else [d for d in root.iterdir() if d.is_dir()]
            except OSError:
                continue
        return sorted({b for b in books if Book.is_book(b)}, key=lambda b: b.name.lower())

    def scan_books(self, roots: list, busy: set) -> list:
        """讀每本書的進度，回傳 [(資料夾, 清單文字)]。檔案多時較慢，在背景執行緒跑。"""
        rows = []
        for folder in self.find_books(roots):
            try:
                book = Book(folder)
                numbers = book.numbers()
                done = sum(book.status(n) == "done" for n in numbers)
                note = "（翻譯中）" if folder.name in busy else "" if book.find_pdf() else "（缺 PDF）"
                rows.append((folder, f"{folder.name}  {done}/{len(numbers)}{note}"))
            except Exception:
                rows.append((folder, f"{folder.name}（讀取失敗）"))
        return rows

    def add_folder(self) -> None:
        path = filedialog.askdirectory(title="加入要瀏覽的資料夾")
        if path:
            self.set_pref(folders=list(dict.fromkeys([*self.prefs().get("folders", []), path])))
            self.refresh_browser()

    def remove_folder(self) -> None:
        folders = self.prefs().get("folders", [])
        if not folders:
            self.hint_var.set("沒有自行加入的資料夾（輸出資料夾固定會列出）")
            return
        menu = tk.Menu(self, tearoff=0)
        for f in folders:
            menu.add_command(label=f"移除 {f}", command=lambda f=f: (
                self.set_pref(folders=[x for x in folders if x != f]), self.refresh_browser()))
        menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())

    def scan_files(self, roots: list, suffix: str, depth: int = 3) -> list:
        """列出指定副檔名的檔案 [(路徑, 清單文字)]，最多往下三層。"""
        found: dict = {}

        def walk(folder: Path, level: int):
            try:
                for p in folder.iterdir():
                    if p.name.startswith(".") or p.name in ("pages", "review_backup"):
                        continue
                    if p.is_dir():
                        if level < depth and len(found) < 500:
                            walk(p, level + 1)
                    elif p.suffix.lower() == suffix:
                        found[p] = f"{p.name}  （{p.parent.name}）"
            except OSError:
                pass

        for root in roots:
            walk(root, 1)
        return sorted(found.items(), key=lambda kv: kv[1].lower())

    def refresh_browser(self) -> None:
        roots = self.roots()
        kind = self.list_var.get()
        busy = {safe_name(b["path"].stem) for b in self.app.books.values()} if self.app.running else set()
        self._scan_round = round_ = getattr(self, "_scan_round", 0) + 1
        result: list = []

        def work():
            result.append(self.scan_books(roots, busy) if kind == "書籍" else self.scan_files(roots, "." + kind.lower()))

        threading.Thread(target=work, daemon=True).start()
        self.book_tree.delete(*self.book_tree.get_children())
        self.book_tree.insert("", "end", iid="wait", text="掃描中…")

        def poll():  # 介面元件只在主執行緒更新
            if round_ != self._scan_round:
                return
            if not result:
                self.after(50, poll)
                return
            self.book_tree.delete(*self.book_tree.get_children())
            self._paths = {}
            for i, (path, text) in enumerate(result[0]):
                iid = f"b{i}"
                self._paths[iid] = path
                self.book_tree.insert("", "end", iid=iid, text=text)
                if getattr(self.book, "path", getattr(self.book, "folder", None)) == path:
                    self.book_tree.selection_set(iid)

        self.after(10, poll)

    def _pick_item(self, _e=None) -> None:
        sel = self.book_tree.selection()
        path = self._paths.get(sel[0]) if sel else None
        if not path:
            return
        if path.is_dir():
            if not (self.book and self.book.folder == path and self.kind() == "book") and self.flush():
                self.open_book(path)
        elif getattr(self.book, "path", None) != path and self.source_pdf != path and self.flush():
            self.open_path(path)

    def open_path(self, path: Path) -> None:
        if path.suffix.lower() == ".pdf":
            stem = safe_name(path.stem)
            match = next((b for b in self.find_books() if b.name == stem), None)
            if match:
                Book(match).set_pdf(path)
                self.open_book(match)
            else:
                self.open_target(PdfOnly(path))
            return
        if Book.is_book(path.parent) and path.name == Book(path.parent).output_md.name:
            if messagebox.askyesno("合併檔", "這是合併產生的譯文檔，直接改它會在下次重組時被蓋掉。\n"
                                          "要改開這本書逐頁修訂嗎？"):
                self.open_book(path.parent)
            return
        try:
            target = MdFile(path)
        except (OSError, UnicodeDecodeError) as e:
            messagebox.showerror("無法開啟", f"只能編輯 UTF-8 的 Markdown 檔：{e}")
            return
        self.open_target(target)
