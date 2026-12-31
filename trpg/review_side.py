# -*- coding: utf-8 -*-
"""圖示側欄（書籍、目錄、縮圖）與底部審校進度列。"""
from __future__ import annotations
import tkinter as tk
from tkinter import ttk

from .headings import outline_entries
from .review import STATUS

COLORS = {"未檢查": "#a1a1aa", "已修改": "#f59e0b", "已確認": "#22c55e", "缺譯": "#e4e4e7", "略過": "#93c5fd"}
VIEWS = (("books", "書籍"), ("toc", "目錄"), ("thumbs", "縮圖"))
THUMB_W = 110


class PageList:
    """目前篩選出的頁面清單（不顯示）；內容有變就重畫進度列。"""

    def __init__(self, on_change):
        self.rows: dict = {}
        self.status: dict = {}  # 全部頁面的狀態，進度列用
        self._selected = ()
        self.on_change = on_change

    def get_children(self):
        return tuple(self.rows)

    def exists(self, iid):
        return iid in self.rows

    def insert(self, _parent, _where, iid, values):
        self.rows[iid] = values[1]
        self.on_change()

    def delete(self, *iids):
        for i in iids:
            self.rows.pop(i, None)
        self.on_change()

    def set(self, iid, _col, value=None):
        if value is None:
            return self.rows.get(iid)
        self.rows[iid] = self.status[int(iid)] = value
        self.on_change()

    def selection(self):
        return self._selected

    def selection_set(self, iid):
        self._selected = (iid,)
        self.on_change()

    def see(self, _iid):
        pass


class SideMixin:
    # ---------- 圖示側欄 ----------
    def build_side(self, rail, content) -> None:
        content.columnconfigure(0, weight=1)
        content.rowconfigure(0, weight=1)
        self.views, self.rail_buttons, self.view_name = {}, {}, "books"
        for name, title in VIEWS:
            self.rail_buttons[name] = self._tool(rail, name, title, lambda v=name: self.show_view(v))
            self.rail_buttons[name].pack_configure(side="top", pady=2)
            self.views[name] = frame = ttk.Frame(content)
            frame.grid(row=0, column=0, sticky="nsew")
            frame.columnconfigure(0, weight=1)
        self.build_browser(self.views["books"])

        self.views["toc"].rowconfigure(0, weight=1)
        self.toc_tree = ttk.Treeview(self.views["toc"], show="tree", selectmode="browse")
        self.toc_tree.column("#0", width=190)
        self.toc_tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(self.views["toc"], command=self.toc_tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.toc_tree.configure(yscrollcommand=sb.set)
        self.toc_tree.bind("<<TreeviewSelect>>", self._pick_toc)

        self.views["thumbs"].rowconfigure(0, weight=1)
        self.thumbs = tk.Canvas(self.views["thumbs"], width=190, highlightthickness=0)
        self.thumbs.grid(row=0, column=0, sticky="nsew")
        ts = ttk.Scrollbar(self.views["thumbs"], command=self.thumbs.yview)
        ts.grid(row=0, column=1, sticky="ns")
        self.thumbs.configure(yscrollcommand=lambda a, b: (ts.set(a, b), self._queue_thumbs()))
        self.thumbs.bind("<Configure>", lambda e: self._queue_thumbs())
        self.thumbs.bind("<Button-1>", self._pick_thumb)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.thumbs.bind(seq, lambda e: (self.thumbs.yview_scroll(
                -3 if e.num == 4 or getattr(e, "delta", 0) > 0 else 3, "units"), "break")[1])
        self._toc_for = self._thumbs_for = None
        self._thumb_images: dict = {}
        self._thumb_job = None
        self.views["books"].tkraise()  # 後建立的框會蓋在上面

    def show_view(self, name: str) -> None:
        """再點一次目前的圖示就收起側欄。"""
        shown = str(self.side) in self.panes.panes()
        if shown and name == self.view_name:
            self.panes.forget(self.side)
        else:
            if not shown:
                self.panes.insert(0, self.side, weight=0)
            self.view_name = name
            self.views[name].tkraise()
            self.refresh_view()
        for n, b in self.rail_buttons.items():
            on = n == self.view_name and str(self.side) in self.panes.panes()
            b.configure(style="ToolOn.TButton" if on else "Tool.TButton")

    def refresh_view(self) -> None:
        if str(self.side) not in self.panes.panes():
            return
        if self.view_name == "toc":
            self.fill_toc()
        elif self.view_name == "thumbs":
            self.fill_thumbs()

    # ---------- 目錄 ----------
    def fill_toc(self) -> None:
        source = self.source_pdf
        if self._toc_for == source:
            return
        self._toc_for = source
        tree = self.toc_tree
        tree.delete(*tree.get_children())
        self._toc_pages: dict = {}
        entries = []
        if source:
            try:
                import pypdf
                entries = outline_entries(pypdf.PdfReader(str(source)), min_entries=1)
            except Exception:
                pass
        if not entries:
            tree.insert("", "end", text="這份 PDF 沒有書籤" if source else "尚未開啟 PDF")
            return
        parents = {0: ""}
        for i, (page, depth, title) in enumerate(entries):
            parent = next((parents[d] for d in range(depth - 1, -1, -1) if d in parents), "")
            iid = f"t{i}"
            tree.insert(parent, "end", iid=iid, text=f"{title}  · {page}", open=depth < 2)
            parents[depth] = iid
            self._toc_pages[iid] = page

    def _pick_toc(self, _e=None) -> None:
        sel = self.toc_tree.selection()
        page = getattr(self, "_toc_pages", {}).get(sel[0]) if sel else None
        if page and page != self.page and self.flush():
            self.load_page(page)

    # ---------- 縮圖 ----------
    def fill_thumbs(self) -> None:
        key = (self.view_pdf, len(self.doc) if self.doc else 0)
        c = self.thumbs
        if self._thumbs_for != key:
            self._thumbs_for = key
            c.delete("all")
            self._thumb_images = {}
            if not self.doc:
                c.create_text(95, 40, text="需要原文 PDF")
                return
            x0, y0, x1, y1 = self.doc.view_box(1, self.doc.doc[0].get_bbox(), 1.0)
            self._thumb_h = max(60, int(THUMB_W * (y1 - y0) / max(1, x1 - x0))) + 22
            for n in range(1, len(self.doc) + 1):
                top = (n - 1) * self._thumb_h
                c.create_rectangle(40, top + 4, 40 + THUMB_W, top + self._thumb_h - 18, fill="#ffffff",
                                   outline="#a1a1aa", tags=(f"box{n}",))
                c.create_text(40 + THUMB_W // 2, top + self._thumb_h - 9, text=str(n), tags=("label",))
                c.create_oval(24, top + 8, 34, top + 18, outline="", tags=(f"dot{n}", "dot"))
            c.configure(scrollregion=(0, 0, 190, len(self.doc) * self._thumb_h))
        dark = bool(self.app.dark_var.get())
        c.configure(bg="#27272a" if dark else "#f4f4f5")
        c.itemconfigure("label", fill="#e4e4e7" if dark else "#27272a")
        self.paint_thumbs()

    def paint_thumbs(self) -> None:
        if not self.doc or not self._thumbs_for or not self.doc:
            return
        for n in range(1, len(self.doc) + 1):
            label = self.tree.status.get(n)
            self.thumbs.itemconfigure(f"dot{n}", fill=COLORS.get(label, ""))
            self.thumbs.itemconfigure(f"box{n}", outline="#3b82f6" if n == self.page else "#a1a1aa",
                                      width=3 if n == self.page else 1)
        self.thumbs.tag_raise("dot")
        self._queue_thumbs()

    def see_thumb(self) -> None:
        if self.view_name == "thumbs" and self.doc and self.page and self._thumbs_for:
            total = len(self.doc) * self._thumb_h
            top, bottom = (v * total for v in self.thumbs.yview())
            y = (self.page - 1) * self._thumb_h
            if y < top or y + self._thumb_h > bottom:
                self.thumbs.yview_moveto(max(0, y - self._thumb_h) / total)

    def _queue_thumbs(self) -> None:
        if not self._thumb_job:
            self._thumb_job = self.after(30, self._draw_thumbs)

    def _draw_thumbs(self) -> None:
        """只畫看得到的縮圖，一次一張，不卡介面。"""
        self._thumb_job = None
        if self.view_name != "thumbs" or not self.doc or not self._thumbs_for:
            return
        top = int(self.thumbs.canvasy(0))
        first = max(1, top // self._thumb_h + 1)
        last = min(len(self.doc), (top + max(200, self.thumbs.winfo_height())) // self._thumb_h + 1)
        for n in range(first, last + 1):
            if n in self._thumb_images:
                continue
            try:
                data, _s = self.doc.render(n, THUMB_W)
                self._thumb_images[n] = image = tk.PhotoImage(data=data, format="PPM")
                self.thumbs.create_image(40, (n - 1) * self._thumb_h + 4, image=image, anchor="nw")
                self.thumbs.tag_raise(f"box{n}") if n == self.page else None
                self.thumbs.itemconfigure(f"box{n}", fill="")
            except Exception:
                self._thumb_images[n] = None
            self._queue_thumbs()
            return

    def _pick_thumb(self, event) -> None:
        if self.doc and self._thumbs_for:
            n = int(self.thumbs.canvasy(event.y)) // self._thumb_h + 1
            if 1 <= n <= len(self.doc) and self.flush():
                self.load_page(n)

    # ---------- 審校進度列 ----------
    def build_progress(self, parent) -> None:
        self.strip = tk.Canvas(parent, height=14, highlightthickness=0)
        self.strip.pack(fill="x")
        self.strip.bind("<Button-1>", self._click_strip)
        self.strip.bind("<Motion>", self._hover_strip)
        self.strip.bind("<Configure>", lambda e: self.schedule_strip())
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(3, 0))
        self.count_var = tk.StringVar(value="")
        ttk.Label(row, textvariable=self.count_var).pack(side="left")
        ttk.Label(row, text="篩選").pack(side="left", padx=(10, 2))
        self.filter_var = tk.StringVar(value="全部")
        cb = ttk.Combobox(row, textvariable=self.filter_var, state="readonly", width=7,
                          values=["全部", *STATUS.values()])
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self.fill_list())
        self._tool(row, "prev", "上一個未確認", lambda: self.next_unconfirmed(-1))
        ttk.Label(row, text="未確認").pack(side="left")
        self._tool(row, "next", "下一個未確認", lambda: self.next_unconfirmed(1))
        self.confirm_btn = ttk.Button(row, text="確認並下一頁", command=self.confirm_next)
        self.confirm_btn.pack(side="left", padx=(8, 0))
        self.write_buttons.append(self.confirm_btn)
        self._strip_job = None

    def schedule_strip(self) -> None:
        if not self._strip_job:
            self._strip_job = self.after(20, self.draw_strip)

    def draw_strip(self) -> None:
        self._strip_job = None
        s = self.strip
        s.delete("all")
        total = max(self.tree.status, default=0)
        width = max(1, s.winfo_width())
        want = self.filter_var.get()
        for n in range(1, total + 1):
            label = self.tree.status.get(n, "缺譯")
            x0, x1 = (n - 1) * width / total, n * width / total
            dim = want != "全部" and label != want
            s.create_rectangle(x0, 2 if not dim else 6, max(x0 + 1, x1 - (1 if x1 - x0 > 3 else 0)), 12,
                               fill=COLORS.get(label, "#e4e4e7"), outline="")
        if self.page and total:
            x = (self.page - 0.5) * width / total
            s.create_polygon(x - 4, 0, x + 4, 0, x, 6, fill="#3b82f6", outline="")
        done = sum(v == "已確認" for v in self.tree.status.values())
        self.count_var.set(f"已確認 {done}／{total}" if total else "")
        if self.view_name == "thumbs":
            self.paint_thumbs()

    def _strip_page(self, event) -> int:
        total = max(self.tree.status, default=0)
        return min(total, int(event.x / max(1, self.strip.winfo_width()) * total) + 1) if total else 0

    def _click_strip(self, event) -> None:
        n = self._strip_page(event)
        if n and self.flush():
            self.load_page(n)

    def _hover_strip(self, event) -> None:
        n = self._strip_page(event)
        if n:
            self.hint_var.set(f"第 {n} 頁：{self.tree.status.get(n, '缺譯')}")

    def next_unconfirmed(self, way: int) -> bool:
        """跳到下一個（或上一個）尚未確認且可修訂的頁，繞一圈。"""
        total = max(self.tree.status, default=0)
        for k in range(1, total):
            n = ((self.page or 1) - 1 + way * k) % total + 1
            if self.tree.status.get(n) in ("未檢查", "已修改"):
                if self.flush():
                    self.load_page(n)
                return True
        self.hint_var.set("沒有其他未確認的頁面")
        return False

    def confirm_next(self) -> None:
        if not self.page or self.locked() or self.kind() == "pdf" or not self.flush():
            return
        if self.book.load(self.page):
            self.confirm()
        self.next_unconfirmed(1)
