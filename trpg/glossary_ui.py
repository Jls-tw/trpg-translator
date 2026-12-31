# -*- coding: utf-8 -*-
"""「術語庫」分頁：檢查、篩選、排序、修正，並套用回譯文。"""
from __future__ import annotations
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import glossary as G
from .mdtext import fold_images
from .pdfio import merge_pages
from .proofread import Proofreader
from .review import Book, page_text
from .terms import term_pattern
from .util import load_json, safe_name, save_json

FILTERS = ["全部", "有問題", "未確認", "已確認", "待套用改名", "翻譯時的衝突", "已停用", *G.FLAGS.values()]
COLUMNS = (("term", "原文", 190, "alpha"), ("zh", "譯名", 150, "zh"), ("count", "次數", 56, "count"),
           ("page", "首次頁", 60, "order"), ("flags", "問題", 190, ""), ("state", "狀態", 66, ""))


class GlossaryPanel(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.data = None                 # GlossaryBook
        self.folders: dict = {}
        self.terms: dict = {}
        self.flags: dict = {}
        self.found: dict = {}
        self.pages: list = []            # 原文各頁文字
        self.rows: list = []             # 目前清單的詞條
        self._scan_round = 0
        self.prefs_path = Path(app.app_dir) / "review_prefs.json"
        prefs = self._prefs()
        self.sort_mode = prefs.get("term_sort", "order")
        self.reverse = bool(prefs.get("term_reverse", False))
        self.skip_the = tk.BooleanVar(value=bool(prefs.get("term_skip_the", True)))
        self._build()
        self.apply_theme()

    def _prefs(self) -> dict:
        data = load_json(self.prefs_path, {})
        return data if isinstance(data, dict) else {}

    def _save_prefs(self) -> None:
        try:
            save_json(self.prefs_path, {**self._prefs(), "term_sort": self.sort_mode, "term_reverse": self.reverse,
                                        "term_skip_the": self.skip_the.get()})
        except Exception:
            pass

    # ---------- 版面 ----------
    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=3)
        self.rowconfigure(3, weight=2)
        top = ttk.Frame(self, padding=(8, 8, 8, 4))
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="書籍").pack(side="left")
        self.book_var = tk.StringVar()
        self.book_box = ttk.Combobox(top, textvariable=self.book_var, state="readonly", width=30)
        self.book_box.pack(side="left", padx=4)
        self.book_box.bind("<<ComboboxSelected>>", lambda e: self.select_book(self.folders[self.book_var.get()]))
        ttk.Button(top, text="開啟資料夾…", command=self.on_open).pack(side="left")
        ttk.Button(top, text="重新整理", command=self.reload).pack(side="left", padx=6)
        self.info_var = tk.StringVar()
        ttk.Label(top, textvariable=self.info_var).pack(side="left", padx=6)

        row = ttk.Frame(self, padding=(8, 0, 8, 4))
        row.grid(row=1, column=0, sticky="ew")
        ttk.Label(row, text="篩選").pack(side="left")
        self.filter_var = tk.StringVar(value="全部")
        cb = ttk.Combobox(row, textvariable=self.filter_var, values=FILTERS, state="readonly", width=16)
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.fill())
        ttk.Label(row, text="搜尋").pack(side="left", padx=(8, 0))
        self.query_var = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.query_var, width=18)
        entry.pack(side="left", padx=4)
        entry.bind("<KeyRelease>", lambda e: self.fill())
        ttk.Checkbutton(row, text="字母排序忽略 The", variable=self.skip_the,
                        command=lambda: (self._save_prefs(), self.fill())).pack(side="left", padx=8)
        self.count_var = tk.StringVar()
        ttk.Label(row, textvariable=self.count_var).pack(side="right")

        box = ttk.Frame(self, padding=(8, 0))
        box.grid(row=2, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(box, columns=[c[0] for c in COLUMNS], show="headings", selectmode="browse", height=8)
        for col, title, width, mode in COLUMNS:
            self.tree.column(col, width=width, stretch=col in ("term", "zh", "flags"),
                             anchor="center" if col in ("count", "page", "state") else "w")
            self.tree.heading(col, text=title, command=(lambda m=mode: self.sort_by(m)) if mode else "")
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(box, command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_term())

        low = ttk.Frame(self, padding=8)
        low.grid(row=3, column=0, sticky="nsew")
        low.columnconfigure(1, weight=1)
        low.rowconfigure(0, weight=1)
        edit = ttk.Frame(low)
        edit.grid(row=0, column=0, sticky="nw", padx=(0, 10))
        self.name_var, self.zh_var, self.ban_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
        ttk.Label(edit, textvariable=self.name_var, font=("TkDefaultFont", 11, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(edit, text="譯名").grid(row=1, column=0, sticky="e")
        self.zh_entry = ttk.Entry(edit, textvariable=self.zh_var, width=24)
        self.zh_entry.grid(row=1, column=1, columnspan=2, sticky="w", padx=4, pady=2)
        self.zh_entry.bind("<Return>", lambda e: self.save_term())
        ttk.Label(edit, text="禁用譯名").grid(row=2, column=0, sticky="e")
        ttk.Entry(edit, textvariable=self.ban_var, width=24).grid(row=2, column=1, columnspan=2, sticky="w", padx=4)
        self.note_var = tk.StringVar()
        ttk.Label(edit, textvariable=self.note_var, wraplength=330, justify="left").grid(
            row=3, column=0, columnspan=3, sticky="w", pady=4)
        buttons = ttk.Frame(edit)
        buttons.grid(row=4, column=0, columnspan=3, sticky="w")
        self.buttons = {}
        for i, (key, text, cmd) in enumerate((
                ("save", "儲存", self.save_term), ("confirm", "確認", self.toggle_confirm),
                ("apply", "套用到譯文…", self.open_apply), ("goto", "前往頁面", self.goto),
                ("merge", "合併到…", self.merge), ("disable", "停用", self.toggle_disable),
                ("delete", "刪除", self.delete))):
            self.buttons[key] = b = ttk.Button(buttons, text=text, command=cmd)
            b.grid(row=i // 4, column=i % 4, sticky="ew", padx=(0, 4), pady=(0, 4))

        right = ttk.Frame(low)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        ttk.Label(right, text="出現位置（點兩下前往該頁）").grid(row=0, column=0, sticky="w")
        self.context = tk.Text(right, width=20, height=8, wrap="word", state="disabled", font=self.app.log_font)
        self.context.grid(row=1, column=0, sticky="nsew")
        cs = ttk.Scrollbar(right, command=self.context.yview)
        cs.grid(row=1, column=1, sticky="ns")
        self.context.configure(yscrollcommand=cs.set)
        self.context.bind("<Double-Button-1>", self._context_goto)

    def apply_theme(self) -> None:
        dark = bool(self.app.dark_var.get())
        bg, fg = ("#1f1f23", "#e4e4e7") if dark else ("#ffffff", "#18181b")
        self.context.configure(bg=bg, fg=fg)
        self.context.tag_configure("page", foreground="#60a5fa" if dark else "#1d4ed8")

    # ---------- 書籍 ----------
    def on_show(self) -> None:
        roots = [Path(self.app.out_var.get().strip())] if self.app.out_var.get().strip() else []
        prefs = self._prefs()
        roots += [Path(p) for p in [*prefs.get("folders", []), *prefs.get("recent", [])]]
        found: dict = {}
        for root in roots:
            try:
                if root.is_dir():
                    for d in [root] if Book.is_book(root) else root.iterdir():
                        if d.is_dir() and Book.is_book(d):
                            found[d] = None
            except OSError:
                continue
        if self.data:
            found[self.data.book.folder] = None
        self.folders = {(f.name if sum(x.name == f.name for x in found) == 1 else f"{f.name}（{f.parent}）"): f
                        for f in sorted(found, key=lambda f: f.name.lower())}
        self.book_box.configure(values=list(self.folders))
        if self.data:
            self.load_terms()  # 翻譯可能新增了詞條
        elif self.folders:
            self.select_book(next(iter(self.folders.values())))

    def on_open(self) -> None:
        path = filedialog.askdirectory(title="選擇書籍的輸出資料夾（裡面有 pages 子資料夾）")
        if path and Book.is_book(Path(path)):
            self.select_book(Path(path))
            self.on_show()
        elif path:
            messagebox.showwarning("不是書籍資料夾", "這個資料夾裡沒有 pages 子資料夾。")

    def select_book(self, folder: Path) -> None:
        self.data = G.GlossaryBook(folder)
        self.book_var.set(next((k for k, v in self.folders.items() if v == folder), folder.name))
        self.pages, self.found = [], {}
        self.load_terms()

    def reload(self) -> None:
        if self.data:
            self.pages = []
            self.load_terms()

    def load_terms(self) -> None:
        try:
            self.terms = self.data.terms()
        except ValueError as e:
            self.terms = {}
            messagebox.showerror("術語庫", str(e))
        self.review = self.data.review()
        self.flags = G.analyze(self.terms)
        self.fill()
        self.scan()

    def scan(self) -> None:
        """在背景讀原文，算出現次數與位置。"""
        self._scan_round += 1
        round_, pdf, pages, terms = self._scan_round, self.data.book.find_pdf(), self.pages, list(self.terms)
        if not pdf and not pages:
            self.info_var.set("找不到原文 PDF：出現順序改用加入術語庫的順序")
            self.found = {}
            self.fill()
            return
        self.info_var.set("讀取原文中…")
        result: dict = {}

        def work():
            try:
                result["pages"] = pages or G.source_pages(pdf)
                result["found"] = G.occurrences(result["pages"], terms)
            except Exception as e:
                result["error"] = str(e)

        def poll():
            if round_ != self._scan_round:
                return
            if "found" not in result and "error" not in result:
                self.after(120, poll)
                return
            self.pages, self.found = result.get("pages", []), result.get("found", {})
            self.info_var.set(f"原文讀取失敗：{result['error']}" if "error" in result else "")
            self.fill()

        threading.Thread(target=work, daemon=True).start()
        poll()

    # ---------- 清單 ----------
    def sort_by(self, mode: str) -> None:
        self.reverse = not self.reverse if mode == self.sort_mode else mode == "count"
        self.sort_mode = mode
        self._save_prefs()
        self.fill()

    def _state(self, term: str) -> str:
        if term in self.review["disabled"]:
            return "停用"
        return "已確認" if term in self.review["confirmed"] else "未確認"

    def _match(self, term: str, want: str) -> bool:
        if want == "已停用":
            return term in self.review["disabled"]
        if term in self.review["disabled"]:
            return False
        if want == "全部":
            return True
        codes = {c for c, _n in self.flags.get(term, [])}
        if want == "有問題":
            return bool(codes - {"untranslated"})
        if want in ("未確認", "已確認"):
            return self._state(term) == want
        if want == "待套用改名":
            return bool(self.review["renames"].get(term))
        if want == "翻譯時的衝突":
            return any(c["term"] == term or c["existing"] == term for c in self.review["conflicts"])
        return want in {G.FLAGS[c] for c in codes}

    def fill(self) -> None:
        if not self.data:
            return
        selected = self.current()
        want, query = self.filter_var.get(), self.query_var.get().strip().lower()
        every = {**self.terms, **self.review["disabled"]}
        rows = [k for k in every if self._match(k, want) and (query in k.lower() or query in every[k].lower())]
        self.rows = G.sort_terms(rows, every, self.sort_mode, self.found, self.reverse, self.skip_the.get())
        self.tree.delete(*self.tree.get_children())
        for i, term in enumerate(self.rows):
            info = self.found.get(term, {})
            flags = "、".join(dict.fromkeys(G.FLAGS[c] for c, _n in self.flags.get(term, [])))
            self.tree.insert("", "end", iid=str(i), values=(
                term, every[term], info.get("count", "—"), info.get("first", ("—",))[0], flags, self._state(term)))
        for col, title, _w, mode in COLUMNS:
            arrow = (" ▼" if self.reverse else " ▲") if mode and mode == self.sort_mode else ""
            self.tree.heading(col, text=title + arrow)
        self.count_var.set(f"{len(self.rows)}／{len(every)} 條")
        if selected in self.rows:
            self.tree.selection_set(str(self.rows.index(selected)))
        else:
            self.show_term()

    def current(self):
        sel = self.tree.selection()
        return self.rows[int(sel[0])] if sel and int(sel[0]) < len(self.rows) else None

    # ---------- 詞條 ----------
    def show_term(self) -> None:
        term = self.current()
        disabled = bool(term) and term in self.review["disabled"]
        zh = (self.terms.get(term) or self.review["disabled"].get(term, "")) if term else ""
        self.name_var.set(term or "請選擇詞條")
        self.zh_var.set(zh)
        bans = Proofreader(self.data.book.folder).settings()["forbidden"] if self.data else {}
        self.ban_var.set(", ".join(bans.get(zh, [])) if term else "")
        notes = [n for _c, n in self.flags.get(term, [])] if term else []
        if term:
            olds = self.review["renames"].get(term)
            if olds:
                notes.insert(0, f"舊譯名「{'、'.join(olds)}」尚可套用到譯文")
            notes += [f"翻譯時的衝突：{c['term']} 原譯「{c['proposed']}」，與 {c['existing']}＝{c['existing_zh']} 相近"
                      for c in self.review["conflicts"] if term in (c["term"], c["existing"])]
        self.note_var.set("\n".join(notes[:5]))
        for key, button in self.buttons.items():
            button.state(["!disabled"] if term and (not disabled or key in ("disable", "delete", "goto")) else ["disabled"])
        self.buttons["confirm"].configure(text="取消確認" if term in self.review.get("confirmed", []) else "確認") if self.data else None
        self.buttons["disable"].configure(text="恢復使用" if disabled else "停用")
        self._show_context(term, zh)

    def _show_context(self, term, zh) -> None:
        box = self.context
        box.configure(state="normal")
        box.delete("1.0", "end")
        for n in (self.found.get(term, {}).get("pages", []) if term else [])[:25]:
            source = " ".join(self.pages[n - 1].split())
            m = term_pattern(term).search(source)
            snippet = source[max(0, m.start() - 50): m.end() + 60] if m else ""
            data = load_json(self.data.book.page_file(n), {})
            text = " ".join(fold_images(page_text(data), []).split()) if data else ""
            i = text.find(zh) if zh else -1
            target = text[max(0, i - 30): i + len(zh) + 40] if i >= 0 else "（本頁譯文沒有這個譯名）"
            box.insert("end", f"p.{n}\n", ("page", f"goto{n}"))
            box.insert("end", f"原：{snippet}\n譯：{target}\n\n", (f"goto{n}",))
        box.configure(state="disabled")

    def _context_goto(self, event) -> str:
        for tag in self.context.tag_names(f"@{event.x},{event.y}"):
            if tag.startswith("goto"):
                self.app.open_in_review(self.data.book.folder, int(tag[4:]))
        return "break"

    def goto(self) -> None:
        pages = self.found.get(self.current(), {}).get("pages")
        if pages:
            self.app.open_in_review(self.data.book.folder, pages[0])
        else:
            self.info_var.set("原文裡找不到這個詞")

    def locked(self) -> bool:
        """翻譯中的書不可改術語庫（翻譯會覆寫）。"""
        if not (self.data and (self.app.running or self.app.waiting)):
            return False
        busy = {safe_name(b["path"].stem) for b in self.app.books.values()}
        if self.data.book.folder.name in busy:
            messagebox.showwarning("唯讀", "這本書正在翻譯或排程中，請先停止。")
            return True
        return False

    def _done(self, message: str = "") -> None:
        self.load_terms()
        self.info_var.set(message)

    def save_term(self) -> None:
        term, zh = self.current(), self.zh_var.get().strip()
        if not term or term not in self.terms or not zh or self.locked():
            return
        self.data.rename(term, zh)
        proof = Proofreader(self.data.book.folder)
        bans = proof.settings()["forbidden"]
        names = [x.strip() for x in self.ban_var.get().replace("，", ",").replace("、", ",").split(",")]
        bans.pop(self.terms[term], None)
        names = [x for x in names if x and x != zh]
        if names:
            bans[zh] = names
        proof.save_settings(forbidden=bans)
        self._done("已儲存。要改既有譯文請按「套用到譯文」")

    def toggle_confirm(self) -> None:
        term = self.current()
        if term and not self.locked():
            self.data.confirm(term, term not in self.review["confirmed"])
            row = self.rows.index(term)
            self._done()
            if term not in self.rows and self.rows:  # 被篩掉就停在原位置的下一條
                self.tree.selection_set(str(min(row, len(self.rows) - 1)))

    def toggle_disable(self) -> None:
        term = self.current()
        if term and not self.locked():
            (self.data.enable if term in self.review["disabled"] else self.data.disable)(term)
            self._done()

    def delete(self) -> None:
        term = self.current()
        if term and not self.locked() and messagebox.askyesno("刪除詞條", f"刪除「{term}」？之後翻譯可能會重新加入。"):
            self.data.delete(term)
            self._done()

    def merge(self) -> None:
        term = self.current()
        if not term or self.locked():
            return
        target = simpledialog.askstring("合併詞條", f"把「{term}」併入哪一條？（輸入原文）", parent=self)
        if not target:
            return
        match = next((k for k in self.terms if k.lower() == target.strip().lower()), None)
        if not match or match == term:
            messagebox.showwarning("合併詞條", "找不到要併入的詞條。")
            return
        self.data.merge(term, match)
        self._done(f"已併入 {match}，舊譯名可套用到譯文")

    # ---------- 套用回譯文 ----------
    def open_apply(self) -> None:
        term = self.current()
        if not term or self.locked():
            return
        new = self.terms[term]
        olds = self.review["renames"].get(term, [])
        bans = Proofreader(self.data.book.folder).settings()["forbidden"].get(new, [])
        choices = list(dict.fromkeys([*olds, *bans]))
        win = tk.Toplevel(self)
        win.title(f"套用到譯文：{term}＝{new}")
        win.geometry("640x420")
        win.transient(self.winfo_toplevel())
        frame = ttk.Frame(win, padding=8)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        row = ttk.Frame(frame)
        row.grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(row, text="要取代的舊譯名").pack(side="left")
        old_var = tk.StringVar(value=choices[0] if choices else "")
        entry = ttk.Combobox(row, textvariable=old_var, values=choices, width=18)
        entry.pack(side="left", padx=4)
        info = tk.StringVar()
        lb = tk.Listbox(frame, selectmode="multiple", activestyle="none", exportselection=False)
        lb.grid(row=1, column=0, sticky="nsew", pady=6)
        sb = ttk.Scrollbar(frame, command=lb.yview)
        sb.grid(row=1, column=1, sticky="ns", pady=6)
        lb.configure(yscrollcommand=sb.set)
        hits: list = []

        def find(_e=None):
            review = self.app.review
            if review is not None and not review.flush():
                return
            old = old_var.get().strip()
            hits[:] = self.data.find_in_translation(old, new) if old and old != new else []
            lb.delete(0, "end")
            for h in hits:
                lb.insert("end", f"p.{h['page']}  …{h['context']}…")
            careful = len(old) <= 2 or " " not in term and G.base_key(term) in {G.base_key(w) for w in G.COMMON}
            if hits and not careful:
                lb.selection_set(0, "end")
            info.set((f"共 {len(hits)} 處。" + ("這個詞常有一般用法，請逐一勾選。" if careful else "取消勾選不想改的地方。"))
                     if hits else "譯文裡找不到舊譯名")

        def apply():
            chosen = [hits[i] for i in lb.curselection()]
            old = old_var.get().strip()
            if not chosen or self.locked():
                return
            count = self.data.apply(old, new, chosen)
            self._remerge()
            find()
            info.set(f"已取代 {count} 處（可按「復原上次套用」）")

        def undo():
            if not self.locked() and self.data.book.undo_path.exists() and messagebox.askyesno(
                    "復原", "受影響頁面會回到套用前（之後的修改也會一併復原）。要繼續嗎？", parent=win):
                pages = self.data.undo()
                self._remerge()
                find()
                info.set(f"已復原 {pages} 頁")

        ttk.Button(row, text="尋找", command=find).pack(side="left")
        entry.bind("<Return>", find)
        entry.bind("<<ComboboxSelected>>", find)
        ttk.Label(frame, textvariable=info).grid(row=2, column=0, sticky="w")
        bar = ttk.Frame(frame)
        bar.grid(row=3, column=0, columnspan=2, sticky="e", pady=(6, 0))
        for text, cmd in (("全選", lambda: lb.selection_set(0, "end")), ("全不選", lambda: lb.selection_clear(0, "end")),
                          ("復原上次套用", undo), ("套用勾選的位置", apply)):
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=(6, 0))
        self.apply_window = (win, lb, old_var, find, apply, info)
        if choices:
            find()

    def _remerge(self) -> None:
        book = self.data.book
        merge_pages(book.pages_dir, book.failed_path, book.output_md,
                    join=bool(self.app.join_var.get()), markers=bool(self.app.markers_var.get()))
