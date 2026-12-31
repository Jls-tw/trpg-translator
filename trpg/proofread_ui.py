# -*- coding: utf-8 -*-
"""「自動校對」分頁：校對結果與校對設定。"""
from __future__ import annotations
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .proofread import CHECKS, KINDS, Proofreader
from .review import Book
from .util import load_json, safe_name


class ProofPanel(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.reader = None          # Proofreader
        self.issues: list = []
        self.folders: dict = {}     # 選單文字 → 書籍資料夾
        self.busy = False
        self._build()
        self.apply_theme()

    # ---------- 版面 ----------
    def _build(self) -> None:
        self.columnconfigure(2, weight=1)
        self.rowconfigure(1, weight=1)
        top = ttk.Frame(self, padding=(8, 8, 8, 4))
        top.grid(row=0, column=0, columnspan=3, sticky="ew")
        ttk.Label(top, text="書籍").pack(side="left")
        self.book_var = tk.StringVar()
        self.book_box = ttk.Combobox(top, textvariable=self.book_var, state="readonly", width=36)
        self.book_box.pack(side="left", padx=4)
        self.book_box.bind("<<ComboboxSelected>>", lambda e: self.select_book(self.folders[self.book_var.get()]))
        ttk.Button(top, text="開啟資料夾…", command=self.on_open).pack(side="left")
        self.run_btn = ttk.Button(top, text="開始檢查", command=self.start)
        self.run_btn.pack(side="left", padx=8)
        self.info_var = tk.StringVar(value="只用程式比對，不花 API 額度")
        ttk.Label(top, textvariable=self.info_var).pack(side="left")

        side = ttk.Frame(self, padding=(4, 6))
        side.grid(row=1, column=0, sticky="ns")
        ttk.Separator(self, orient="vertical").grid(row=1, column=1, sticky="ns")
        self.pages, self.page_btns = {}, {}
        for key, title in (("results", "校對結果"), ("settings", "校對設定")):
            b = ttk.Button(side, text=title, width=10, style="Side.TButton", command=lambda k=key: self.show(k))
            b.pack(fill="x", pady=2)
            frame = ttk.Frame(self, padding=8)
            frame.grid(row=1, column=2, sticky="nsew")
            frame.columnconfigure(0, weight=1)
            self.pages[key], self.page_btns[key] = frame, b

        page = self.pages["results"]
        page.rowconfigure(1, weight=3)
        page.rowconfigure(2, weight=2)
        row = ttk.Frame(page)
        row.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.kind_var, self.state_var = tk.StringVar(value="全部類型"), tk.StringVar(value="待確認")
        for var, values in ((self.kind_var, ["全部類型", *KINDS.values()]), (self.state_var, ["待確認", "已忽略", "全部"])):
            cb = ttk.Combobox(row, textvariable=var, values=values, state="readonly", width=10)
            cb.pack(side="left", padx=(0, 6))
            cb.bind("<<ComboboxSelected>>", lambda e: self.fill())
        self.count_var = tk.StringVar()
        ttk.Label(row, textvariable=self.count_var).pack(side="left")
        self.tree = ttk.Treeview(page, columns=("p", "k", "m"), show="headings", selectmode="browse", height=8)
        for col, title, width, stretch in (("p", "頁", 50, False), ("k", "類型", 80, False), ("m", "問題說明", 420, True)):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, stretch=stretch, anchor="w" if col == "m" else "center")
        self.tree.grid(row=1, column=0, sticky="nsew")
        sb = ttk.Scrollbar(page, command=self.tree.yview)
        sb.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        self.tree.bind("<Double-Button-1>", lambda e: self.goto())
        detail = ttk.Frame(page)
        detail.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(6, 0))
        detail.rowconfigure(1, weight=1)
        self.snippets = []
        for col, title in enumerate(("原文片段", "譯文片段")):
            detail.columnconfigure(col, weight=1, uniform="snippet")
            ttk.Label(detail, text=title).grid(row=0, column=col, sticky="w")
            text = tk.Text(detail, width=10, height=6, wrap="word", state="disabled", font=self.app.log_font)
            text.grid(row=1, column=col, sticky="nsew", padx=(0, 4))
            self.snippets.append(text)
        actions = ttk.Frame(page)
        actions.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.goto_btn = ttk.Button(actions, text="前往修訂", command=self.goto)
        self.apply_btn = ttk.Button(actions, text="套用建議", command=self.apply)
        self.ignore_btn = ttk.Button(actions, text="忽略", command=self.toggle_ignore)
        for b in (self.goto_btn, self.apply_btn, self.ignore_btn):
            b.pack(side="left", padx=(0, 6))
            b.state(["disabled"])

        page = self.pages["settings"]
        page.rowconfigure(3, weight=1)
        ttk.Label(page, text="檢查項目（每本書各自記住）").grid(row=0, column=0, sticky="w")
        boxes = ttk.Frame(page)
        boxes.grid(row=1, column=0, sticky="w", pady=(2, 10))
        self.check_vars = {}
        for key, title in CHECKS.items():
            self.check_vars[key] = var = tk.BooleanVar(value=True)
            ttk.Checkbutton(boxes, text=title, variable=var).pack(anchor="w")
        ttk.Label(page, text="禁用譯名：每行一條「指定譯名 = 禁用1, 禁用2」，例如：特長 = 專長").grid(row=2, column=0, sticky="w")
        self.forbidden_text = tk.Text(page, width=50, height=8, font=self.app.log_font)
        self.forbidden_text.grid(row=3, column=0, sticky="nsew", pady=4)
        ttk.Button(page, text="儲存設定", command=self.save_settings).grid(row=4, column=0, sticky="e")
        self.show("results")

    def apply_theme(self) -> None:
        dark = bool(self.app.dark_var.get())
        bg, fg = ("#1f1f23", "#e4e4e7") if dark else ("#ffffff", "#18181b")
        for t in (*self.snippets, self.forbidden_text):
            t.configure(bg=bg, fg=fg, insertbackground=fg)

    def show(self, key: str) -> None:
        self.pages[key].tkraise()
        for k, b in self.page_btns.items():
            b.configure(style="SideOn.TButton" if k == key else "Side.TButton")

    # ---------- 書籍與設定 ----------
    def on_show(self) -> None:
        """切到本分頁時更新書籍清單。"""
        roots = [Path(self.app.out_var.get().strip())] if self.app.out_var.get().strip() else []
        prefs = load_json(Path(self.app.app_dir) / "review_prefs.json", {})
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
        if self.reader:
            found[self.reader.book.folder] = None
        self.folders = {(f.name if sum(x.name == f.name for x in found) == 1 else f"{f.name}（{f.parent}）"): f
                        for f in sorted(found, key=lambda f: f.name.lower())}
        self.book_box.configure(values=list(self.folders))
        if not self.reader and self.folders:
            self.select_book(next(iter(self.folders.values())))

    def on_open(self) -> None:
        path = filedialog.askdirectory(title="選擇書籍的輸出資料夾（裡面有 pages 子資料夾）")
        if not path:
            return
        if not Book.is_book(Path(path)):
            messagebox.showwarning("不是書籍資料夾", "這個資料夾裡沒有 pages 子資料夾。")
            return
        self.select_book(Path(path))
        self.on_show()

    def select_book(self, folder: Path) -> None:
        if self.busy:
            return
        self.reader = Proofreader(folder)
        self.book_var.set(next((k for k, v in self.folders.items() if v == folder), folder.name))
        cfg = self.reader.settings()
        for key, var in self.check_vars.items():
            var.set(key in cfg["checks"])
        self.forbidden_text.delete("1.0", "end")
        self.forbidden_text.insert("1.0", "\n".join(f"{k} = {', '.join(v)}" for k, v in cfg["forbidden"].items()))
        self.issues = []
        self.fill()

    def save_settings(self) -> bool:
        if not self.reader:
            return False
        forbidden = {}
        for line in self.forbidden_text.get("1.0", "end").split("\n"):
            good, sep, bads = line.replace("＝", "=").partition("=")
            names = [x.strip() for x in bads.replace("，", ",").replace("、", ",").split(",") if x.strip()]
            if sep and good.strip() and names:
                forbidden[good.strip()] = [x for x in names if x != good.strip()]
            elif line.strip():
                messagebox.showwarning("格式不對", f"這一行看不懂：{line}")
                return False
        self.reader.save_settings(checks=[k for k, v in self.check_vars.items() if v.get()], forbidden=forbidden)
        self.info_var.set("設定已儲存，重新檢查後生效")
        return True

    # ---------- 檢查 ----------
    def start(self) -> None:
        if self.busy:
            return
        if not self.reader:
            self.info_var.set("請先選擇書籍")
            return
        if self.app.review is not None and not self.app.review.flush():
            return
        if not self.save_settings():
            return
        pdf = self.reader.book.find_pdf()
        if not pdf and not messagebox.askyesno(
                "找不到原文 PDF", "沒有原文就無法比對數字、術語和缺頁，只做簡體字、格式和禁用譯名。要繼續嗎？"):
            return
        self.busy = True
        self.run_btn.state(["disabled"])
        state: dict = {"progress": "準備中…"}
        reader = self.reader

        def work():
            try:
                state["result"] = reader.run(pdf, lambda n, t: state.update(progress=f"檢查中 {n}／{t} 頁"))
            except Exception as e:
                state["error"] = e

        def poll():
            self.info_var.set(state["progress"])
            if "result" not in state and "error" not in state:
                self.after(150, poll)
                return
            self.busy = False
            self.run_btn.state(["!disabled"])
            if "error" in state:
                self.info_var.set("")
                messagebox.showerror("檢查失敗", str(state["error"]))
                return
            self.issues = state["result"]
            self.info_var.set("檢查完成" + ("" if pdf else "（沒有原文 PDF）"))
            self.fill()

        threading.Thread(target=work, daemon=True).start()
        poll()

    def fill(self) -> None:
        ignored = set(self.reader.settings()["ignored"]) if self.reader else set()
        want_kind, want_state = self.kind_var.get(), self.state_var.get()
        self.tree.delete(*self.tree.get_children())
        shown = 0
        for i, x in enumerate(self.issues):
            state = "已忽略" if x["id"] in ignored else "待確認"
            if want_state not in ("全部", state) or want_kind not in ("全部類型", KINDS[x["type"]]):
                continue
            self.tree.insert("", "end", iid=str(i), values=(x["page"], KINDS[x["type"]], x["message"]))
            shown += 1
        self.count_var.set(f"{shown} 項（全部 {len(self.issues)} 項）" if self.issues else "")
        self.show_detail()

    def _selected(self):
        sel = self.tree.selection()
        return self.issues[int(sel[0])] if sel and self.tree.exists(sel[0]) else None

    def locked(self) -> bool:
        if not (self.reader and (self.app.running or self.app.waiting)):
            return False
        return self.reader.book.folder.name in {safe_name(b["path"].stem) for b in self.app.books.values()}

    def show_detail(self) -> None:
        x = self._selected()
        for widget, key in zip(self.snippets, ("source", "target")):
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.insert("1.0", x[key] if x else "")
            widget.configure(state="disabled")
        ignored = bool(x) and x["id"] in self.reader.settings()["ignored"]
        self.goto_btn.state(["!disabled"] if x else ["disabled"])
        self.ignore_btn.state(["!disabled"] if x else ["disabled"])
        self.ignore_btn.configure(text="取消忽略" if ignored else "忽略")
        self.apply_btn.state(["!disabled"] if x and x.get("fix") and not self.locked() else ["disabled"])
        self.apply_btn.configure(text=f"套用建議（{x['fix'][0]} → {x['fix'][1]}）" if x and x.get("fix") else "套用建議")

    def goto(self) -> None:
        x = self._selected()
        if x:
            self.app.open_in_review(self.reader.book.folder, x["page"])

    def apply(self) -> None:
        x = self._selected()
        if not x or not x.get("fix") or self.locked():
            return
        review = self.app.review
        if review is not None and not review.flush():
            return
        old, new = x["fix"]
        if not messagebox.askyesno("套用建議", f"第 {x['page']} 頁的「{old}」全部改成「{new}」？\n（可在預覽與修訂復原）"):
            return
        try:
            if self.reader.apply(x):
                from .pdfio import merge_pages
                book = self.reader.book
                merge_pages(book.pages_dir, book.failed_path, book.output_md,
                            join=bool(self.app.join_var.get()), markers=bool(self.app.markers_var.get()))
        except Exception as e:
            messagebox.showerror("套用失敗", str(e))
            return
        self.issues.remove(x)
        self.fill()

    def toggle_ignore(self) -> None:
        x = self._selected()
        if x:
            self.reader.set_ignored(x["id"], x["id"] not in self.reader.settings()["ignored"])
            self.fill()
