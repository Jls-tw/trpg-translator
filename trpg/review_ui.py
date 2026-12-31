# -*- coding: utf-8 -*-
"""「預覽與修訂」分頁：左原文、右譯文（Markdown），頁面對齊、同步捲動、術語與數字標示。"""
from __future__ import annotations
import re
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk
from typing import Dict, List, Optional

from . import mdtext, pdfview, review_icons
from .pdfio import merge_pages
from .review import NUMBER, STATUS, Book, page_text
from .review_browser import BrowserMixin
from .review_menu import MenuMixin
from .review_pdf import HILITE, PdfMixin
from .review_side import PageList, SideMixin
from .util import load_json, safe_name, save_json

MOD = "Command" if sys.platform == "darwin" else "Control"
KEY = "⌘" if sys.platform == "darwin" else "Ctrl+"
FONT_DEFAULT, FONT_MIN, FONT_MAX = 12, 8, 32          # 譯文字級（像素）
STYLES = ["一般文字", "標題 1", "標題 2", "標題 3", "標題 4"]
_LIST_MARK = r"^(\s*)([-*+] |\d+\. )?"


class _Tip:
    def __init__(self, widget, text: str):
        self.widget, self.text, self.win = widget, text, None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def show(self, _e=None):
        if not self.win:
            self.win = tk.Toplevel(self.widget)
            self.win.wm_overrideredirect(True)
            self.win.wm_geometry(f"+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 4}")
            tk.Label(self.win, text=self.text, bg="#18181b", fg="#ffffff", padx=6, pady=3).pack()

    def hide(self, _e=None):
        if self.win:
            self.win.destroy()
            self.win = None


_MD = (("h", r"^(?:>\s*)*#{1,6} .*$"), ("bold", r"\*\*[^*\n]+\*\*"),
       ("table", r"^\s*\|.*\|\s*$"), ("note", r"<!--.*?-->"))


class FlowBar(ttk.Frame):
    """依欄寬自動換行的工具列；按鈕分組放入，同一組不拆開。"""

    def __init__(self, parent, on_layout=None):
        super().__init__(parent, width=1, height=28)
        self.groups: list = []
        self.natural = 28
        self.on_layout = on_layout
        self.bind("<Configure>", lambda e: self.reflow())

    def group(self) -> ttk.Frame:
        g = ttk.Frame(self)
        self.groups.append(g)
        return g

    def reflow(self) -> None:
        width = self.winfo_width()
        if width <= 1:
            return
        x = y = row = 0
        for g in self.groups:
            w, h = g.winfo_reqwidth(), g.winfo_reqheight()
            if x and x + w > width:
                x, y, row = 0, y + row + 2, 0
            g.place(x=x, y=y)
            x, row = x + w + 8, max(row, h)
        self.natural = y + row
        if self.on_layout:
            self.on_layout()


class ReviewPanel(PdfMixin, SideMixin, MenuMixin, BrowserMixin, ttk.Frame):
    KEY = KEY

    def __init__(self, parent, app):
        super().__init__(parent, padding=8)
        self.app = app
        self.book: Optional[Book] = None
        self.page: Optional[int] = None
        self.doc = None
        self.pdfium = None
        self.shown = ""            # 目前載入的文字，用來判斷是否改過
        self.scale = 1.0
        self.zoom = 1.0
        self.marks: List[tuple] = []  # [(框, 原文詞, 譯文詞)]
        self._syncing = False
        self._after = None
        self._wheel_moved = self._wheel_flipped = 0.0
        self._edge_hits = 0
        self._press = None
        self.prefs_path = Path(app.app_dir) / "review_prefs.json"
        try:
            size = int(load_json(self.prefs_path, {}).get("font_px", FONT_DEFAULT))
        except (TypeError, ValueError):
            size = FONT_DEFAULT
        self.font_px = min(FONT_MAX, max(FONT_MIN, size))
        self.text_font = tkfont.Font(family=tkfont.Font(font=app.log_font).actual("family"), size=-self.font_px)
        self.icon_buttons: List[tuple] = []  # [(按鈕, 圖示名)]
        self.previewing = False
        self.images: list = []        # 摺疊起來的內嵌圖片資料
        self.image_cache: dict = {}   # 來源 → PhotoImage／下載內容／錯誤訊息
        self.init_pdf_state()
        self.tree = PageList(lambda: self.schedule_strip())
        self._build()
        self.set_hand(False)
        self.rail_buttons["books"].configure(style="ToolOn.TButton")
        self.apply_theme()

    # ---------- 版面 ----------
    def _tool(self, parent, name, tip, cmd, edits=False, writes=False):
        """工具列按鈕：name 是圖示名；"B"/"I" 用文字。"""
        if name in review_icons.ICONS:
            b = ttk.Button(parent, style="Tool.TButton", command=cmd, takefocus=False)
            self.icon_buttons.append((b, name))
        else:
            b = ttk.Button(parent, text=name, width=2, style=f"Tool{name}.TButton", command=cmd, takefocus=False)
        b.pack(side="left")
        _Tip(b, tip)
        if edits:
            self.edit_buttons.append(b)
        if writes:
            self.write_buttons.append(b)
        return b

    def _level_bars(self) -> None:
        """兩欄工具列取同一高度，原文與譯文的上緣才會對齊。"""
        height = max(self.pdf_bar.natural, self.md_bar.natural)
        for bar in (self.pdf_bar, self.md_bar):
            bar.configure(height=height)

    def _build(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self.edit_buttons, self.write_buttons = [], []
        rail = ttk.Frame(self)
        rail.grid(row=0, column=0, sticky="ns", padx=(0, 4))
        self.panes = outer = ttk.PanedWindow(self, orient="horizontal")
        outer.grid(row=0, column=1, sticky="nsew")
        status = ttk.Frame(self)
        status.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.title_var = tk.StringVar(value="尚未開啟書籍")
        ttk.Label(status, textvariable=self.title_var).pack(side="left")
        self.hint_var = tk.StringVar(value="")
        ttk.Label(status, textvariable=self.hint_var).pack(side="right")

        self.side = ttk.Frame(outer)
        self.build_side(rail, self.side)
        outer.add(self.side, weight=0)
        center = ttk.Frame(outer)
        center.columnconfigure(0, weight=1)
        center.rowconfigure(0, weight=1)
        outer.add(center, weight=1)
        panes = ttk.PanedWindow(center, orient="horizontal")
        panes.grid(row=0, column=0, sticky="nsew")
        progress = ttk.Frame(center)
        progress.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.build_progress(progress)

        left = ttk.Frame(panes)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        self.pdf_bar = pdf = FlowBar(left, self._level_bars)
        pdf.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        g = pdf.group()
        self._tool(g, "pdf", "指定原文 PDF", self.on_pick_pdf)
        self.select_btn = self._tool(g, "cursor", "選取文字（Alt＋拖曳框選）", lambda: self.set_hand(False))
        self.hand_btn = self._tool(g, "hand", "手形：拖曳平移（中鍵隨時可平移）", lambda: self.set_hand(True))
        g = pdf.group()
        self._tool(g, "marker", "螢光標示選取文字", self.add_highlight)
        ttk.Combobox(g, textvariable=self.color_var, values=[n for n, _v in HILITE], state="readonly",
                     width=3).pack(side="left")
        self.note_btn = self._tool(g, "note", "便利貼：按下後點原文放置", lambda: self.set_note_mode(not self.note_mode))
        self._tool(g, "search", f"搜尋原文（{KEY}F）", self.open_search)
        self._tool(g, "annots", "註解清單", self.open_annots)
        g = pdf.group()
        self._tool(g, "prev", f"上一頁（Alt+←、{KEY}PgUp）", lambda: self.step(-1))
        self.page_var = tk.StringVar()
        self.page_entry = ttk.Entry(g, textvariable=self.page_var, width=4, justify="center")
        self.page_entry.pack(side="left", padx=2)
        self.page_entry.bind("<Return>", self._go_to)
        self.total_var = tk.StringVar(value="/ 0")
        ttk.Label(g, textvariable=self.total_var).pack(side="left", padx=(0, 2))
        self._tool(g, "next", f"下一頁（Alt+→、{KEY}PgDn）", lambda: self.step(1))
        g = pdf.group()
        self._tool(g, "zoom_out", "原文縮小（Ctrl+滾輪）", lambda: self.set_zoom(self.zoom / 1.2))
        self._tool(g, "zoom_in", "原文放大（Ctrl+滾輪）", lambda: self.set_zoom(self.zoom * 1.2))
        self._tool(g, "fit", "原文符合寬度", lambda: self.set_zoom(1.0))
        g = pdf.group()
        self.get_btn = ttk.Button(g, text="下載原文顯示元件（約 4 MB）", command=self.on_download)
        self.get_btn.pack(side="left")
        self.canvas = tk.Canvas(left, width=360, highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        vs = ttk.Scrollbar(left, command=self.canvas.yview)
        vs.grid(row=1, column=1, sticky="ns")
        hs = ttk.Scrollbar(left, orient="horizontal", command=self.canvas.xview)
        hs.grid(row=2, column=0, sticky="ew")
        self.canvas.configure(xscrollcommand=hs.set,
                              yscrollcommand=lambda a, b: (vs.set(a, b), self._sync(self.view(), a, b)))
        self.canvas.bind("<Button-1>", self._press_source)
        self.canvas.bind("<Alt-Button-1>", self._press_area)
        self.canvas.bind("<Double-Button-1>", self._double_source)
        mac = sys.platform == "darwin"
        for seq in ("<Button-2>", "<Control-Button-1>") if mac else ("<Button-3>",):
            self.canvas.bind(seq, self._source_menu)
        pan = 3 if mac else 2  # 中鍵平移（mac 的中鍵是 Button-3）
        self.canvas.bind(f"<Button-{pan}>", lambda e: self.canvas.scan_mark(e.x, e.y))
        self.canvas.bind(f"<B{pan}-Motion>", lambda e: self.canvas.scan_dragto(e.x, e.y, gain=1))
        self.canvas.bind("<B1-Motion>", self._drag_source)
        self.canvas.bind("<ButtonRelease-1>", self._release_source)
        self.canvas.bind("<Motion>", self._hover_source)
        self.canvas.bind("<Configure>", lambda e: self._later(self.render))
        panes.add(left, weight=1)

        right = ttk.Frame(panes)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        self.md_bar = md = FlowBar(right, self._level_bars)
        md.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        g = md.group()
        self.preview_btn = self._tool(g, "eye", f"切換渲染預覽／原始碼（{KEY}Shift+P）", self.toggle_preview)
        self._tool(g, "save", f"儲存（{KEY}S）", self.flush, writes=True)
        self._tool(g, "done", f"標為已確認（{KEY}Enter）", self.confirm, writes=True)
        self._tool(g, "undo", f"復原（{KEY}Z）", self.undo_typing, edits=True)
        self._tool(g, "redo", f"重做（{KEY}Y）", self.redo_typing, edits=True)
        self._tool(g, "revert", "復原上次儲存", lambda: self._revert("undo"), writes=True)
        self._tool(g, "machine", "還原機器原譯", lambda: self._revert("restore_machine"), writes=True)
        self._tool(g, "search", f"全書搜尋與取代（{KEY}H）", self.open_replace, writes=True)
        g = md.group()
        self.find_var = tk.StringVar()
        self.find_entry = ttk.Entry(g, textvariable=self.find_var, width=10)
        self.find_entry.pack(side="left", padx=(4, 0))
        self.find_entry.bind("<Return>", lambda e: self.find_next())
        self.find_entry.bind("<Shift-Return>", lambda e: self.find_next(back=True))
        self.find_entry.bind("<Escape>", lambda e: self.text.focus_set())
        _Tip(self.find_entry, f"在本頁譯文中尋找（{KEY}F），Enter 下一個、Shift+Enter 上一個")
        g = md.group()
        self.style_var = tk.StringVar(value=STYLES[0])
        self.style_box = ttk.Combobox(g, textvariable=self.style_var, values=STYLES, state="readonly", width=7)
        self.style_box.pack(side="left")
        self.style_box.bind("<<ComboboxSelected>>", lambda e: self.set_style(STYLES.index(self.style_var.get())))
        _Tip(self.style_box, f"段落樣式（{KEY}Alt+0～4）")
        g = md.group()
        self._tool(g, "zoom_out", f"縮小譯文字級（{KEY}-）", lambda: self.set_font(self.font_px - 1))
        self.font_var = tk.StringVar(value=str(self.font_px))
        size = ttk.Entry(g, textvariable=self.font_var, width=3, justify="center")
        size.pack(side="left")
        size.bind("<Return>", self._font_entry)
        size.bind("<FocusOut>", self._font_entry)
        _Tip(size, f"譯文字級，像素（{KEY}0 回到 {FONT_DEFAULT}）")
        self._tool(g, "zoom_in", f"放大譯文字級（{KEY}=）", lambda: self.set_font(self.font_px + 1))
        g = md.group()
        self._tool(g, "B", f"粗體（{KEY}B）", lambda: self.wrap("**"), edits=True)
        self._tool(g, "I", f"斜體（{KEY}I）", lambda: self.wrap("*"), edits=True)
        self._tool(g, "strike", f"刪除線（{KEY}Shift+X）", lambda: self.wrap("~~"), edits=True)
        self._tool(g, "link", f"插入連結（{KEY}K）", self.insert_link, edits=True)
        self._tool(g, "comment", "插入註解（不會顯示在排版結果）", self.insert_comment, edits=True)
        g = md.group()
        self._tool(g, "bullet", f"項目符號（{KEY}Shift+8）", lambda: self.make_list(False), edits=True)
        self._tool(g, "number", f"編號清單（{KEY}Shift+7）", lambda: self.make_list(True), edits=True)
        self._tool(g, "outdent", f"減少縮排（{KEY}[）", lambda: self.indent(-1), edits=True)
        self._tool(g, "indent", f"增加縮排（{KEY}]）", lambda: self.indent(1), edits=True)
        self._tool(g, "quote", "引言", self.quote, edits=True)
        self._tool(g, "table", "插入表格", self.insert_table, edits=True)
        self._tool(g, "rule", "插入分隔線", self.insert_rule, edits=True)
        self._tool(g, "clear", f"清除格式（{KEY}\\）", self.clear_format, edits=True)
        self.text = tk.Text(right, width=40, height=10, wrap="word", undo=True, font=self.text_font)
        self.text.grid(row=1, column=0, sticky="nsew")
        self.text_scroll = ts = ttk.Scrollbar(right, command=self.text.yview)
        ts.grid(row=1, column=1, sticky="ns")

        def scrolled(widget, a, b):
            if widget is self.view():
                ts.set(a, b)
                self._sync(self.canvas, a, b)

        self.text.configure(yscrollcommand=lambda a, b: scrolled(self.text, a, b))
        self.preview = tk.Text(right, width=40, height=10, wrap="word", state="disabled", padx=10, pady=6,
                               yscrollcommand=lambda a, b: scrolled(self.preview, a, b))
        self.preview.grid(row=1, column=0, sticky="nsew")
        self.preview.grid_remove()
        self.text.bind("<ButtonRelease-1>", self._click_target)
        self.text.bind("<Motion>", self._hover_target)
        self.text.bind("<KeyRelease>", lambda e: (self._sync_style(), self._later(self._highlight_md)))
        for seq in ("<Button-3>",) if sys.platform != "darwin" else ("<Button-2>", "<Control-Button-1>"):
            self.text.bind(seq, self._menu)
        panes.add(right, weight=1)

        self._bind_keys()

    def _bind_keys(self) -> None:
        def on(widgets, seq, fn):
            for w in widgets:
                w.bind(seq, lambda e, f=fn: (f(), "break")[1])

        t, c, everywhere = self.text, self.canvas, (self.text, self.canvas, self.page_entry, self.find_entry)
        on(everywhere, f"<{MOD}-s>", self.flush)
        on(everywhere, f"<{MOD}-Return>", self.confirm_next)
        on((t, self.find_entry, self.page_entry), f"<{MOD}-f>", self.focus_find)
        on((c,), f"<{MOD}-f>", self.open_search)
        on((c,), f"<{MOD}-c>", self.copy_selection)
        on((c,), "<Escape>", lambda: (self.close_panel(), self.set_note_mode(False), setattr(self, "sel", None),
                                      self._draw_overlay()))
        on(everywhere, f"<{MOD}-h>", self.open_replace)
        on(everywhere, f"<{MOD}-g>", lambda: (self.page_entry.focus_set(), self.page_entry.select_range(0, "end")))
        on(everywhere, "<Alt-Left>", lambda: self.step(-1))
        on(everywhere, "<Alt-Right>", lambda: self.step(1))
        on(everywhere, f"<{MOD}-Prior>", lambda: self.step(-1))
        on(everywhere, f"<{MOD}-Next>", lambda: self.step(1))
        for seq in (f"<{MOD}-equal>", f"<{MOD}-plus>"):
            on((t,), seq, lambda: self.set_font(self.font_px + 1))
            on((c,), seq, lambda: self.set_zoom(self.zoom * 1.2))
        on((t,), f"<{MOD}-minus>", lambda: self.set_font(self.font_px - 1))
        on((c,), f"<{MOD}-minus>", lambda: self.set_zoom(self.zoom / 1.2))
        on((t,), f"<{MOD}-Key-0>", lambda: self.set_font(FONT_DEFAULT))
        on((c,), f"<{MOD}-Key-0>", lambda: self.set_zoom(1.0))
        # 譯文編輯（覆蓋 Tk 內建的 Ctrl+B/I/K/H/F 行為）
        on((t,), f"<{MOD}-z>", self.undo_typing)
        on((t,), f"<{MOD}-y>", self.redo_typing)
        on((t,), f"<{MOD}-Z>", self.redo_typing)
        on((t,), f"<{MOD}-b>", lambda: self.wrap("**"))
        on((t,), f"<{MOD}-i>", lambda: self.wrap("*"))
        on((t,), f"<{MOD}-k>", self.insert_link)
        on((t,), f"<{MOD}-X>", lambda: self.wrap("~~"))
        on((t,), "<Alt-Shift-percent>", lambda: self.wrap("~~"))
        on((t,), f"<{MOD}-e>", lambda: self.wrap("`"))
        on((t,), f"<{MOD}-V>", self.paste_joined)
        on((t, self.preview, c), f"<{MOD}-P>", self.toggle_preview)
        for seq in (f"<{MOD}-s>", "<Alt-Left>", "<Alt-Right>"):
            fn = self.flush if seq.endswith("s>") else (lambda d=-1 if "Left" in seq else 1: self.step(d))
            on((self.preview,), seq, fn)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.preview.bind(seq, self._wheel)
        on((t,), f"<{MOD}-backslash>", self.clear_format)
        on((t,), f"<{MOD}-bracketleft>", lambda: self.indent(-1))
        on((t,), f"<{MOD}-bracketright>", lambda: self.indent(1))
        for i in range(len(STYLES)):
            on((t,), f"<{MOD}-Alt-Key-{i}>", lambda i=i: self.set_style(i))
        for key in ("asterisk", "Key-8"):
            on((t,), f"<{MOD}-Shift-{key}>", lambda: self.make_list(False))
        for key in ("ampersand", "Key-7"):
            on((t,), f"<{MOD}-Shift-{key}>", lambda: self.make_list(True))
        # 原文與清單的鍵盤瀏覽
        for w in (c,):
            on((w,), "<Left>", lambda: self.step(-1))
            on((w,), "<Right>", lambda: self.step(1))
            on((w,), "<Prior>", lambda: self.scroll_or_flip(c, -1, page=True))
            on((w,), "<Next>", lambda: self.scroll_or_flip(c, 1, page=True))
            on((w,), "<Home>", lambda: self.go_end(0))
            on((w,), "<End>", lambda: self.go_end(-1))
        on((c,), "<Up>", lambda: self.scroll_or_flip(c, -1))
        on((c,), "<Down>", lambda: self.scroll_or_flip(c, 1))
        on((c,), "<space>", lambda: self.scroll_or_flip(c, 1, page=True))
        on((c,), "<Shift-space>", lambda: self.scroll_or_flip(c, -1, page=True))
        # 譯文內 PgUp/PgDn：捲到頁首/頁尾後換頁，其他時候照常
        for seq, way in (("<Prior>", -1), ("<Next>", 1)):
            t.bind(seq, lambda e, d=way: (self.step(d, at_end=d < 0), "break")[1] if self._at_edge(t, d) else None)
        # 滾輪
        for seq in (f"<{MOD}-MouseWheel>", f"<{MOD}-Button-4>", f"<{MOD}-Button-5>"):
            self.preview.bind(seq, self._ctrl_wheel)
        for w in (c, t):
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                w.bind(seq, self._wheel)
            for seq in (f"<{MOD}-MouseWheel>", f"<{MOD}-Button-4>", f"<{MOD}-Button-5>"):
                w.bind(seq, self._ctrl_wheel)
        c.bind("<Shift-MouseWheel>", lambda e: (c.xview_scroll(-3 if e.delta > 0 else 3, "units"), "break")[1])

    def apply_theme(self) -> None:
        dark = bool(self.app.dark_var.get())
        bg, fg = ("#1f1f23", "#e4e4e7") if dark else ("#ffffff", "#18181b")
        self.text.configure(bg=bg, fg=fg, insertbackground=fg)
        self.canvas.configure(bg="#2b2b30" if dark else "#d4d4d8")
        style = ttk.Style()
        style.configure("Tool.TButton", padding=3, width=0, borderwidth=0)
        style.configure("ToolOn.TButton", padding=3, width=0, borderwidth=0, background="#3b82f6")
        style.configure("Side.TNotebook.Tab", padding=(10, 3))
        style.map("Side.TNotebook.Tab", padding=[("selected", (10, 3))])
        style.configure("ToolB.TButton", padding=2, borderwidth=0, font=("TkDefaultFont", 11, "bold"))
        style.configure("ToolI.TButton", padding=2, borderwidth=0, font=("TkDefaultFont", 11, "italic"))
        self.icons = {name: review_icons.make(name, fg) for name in {n for _b, n in self.icon_buttons}}
        for button, name in self.icon_buttons:
            button.configure(image=self.icons[name])
        self.text.tag_configure("h", foreground="#60a5fa" if dark else "#1d4ed8")
        self.text.tag_configure("bold", foreground="#fbbf24" if dark else "#92400e")
        self.text.tag_configure("table", foreground="#34d399" if dark else "#047857")
        self.text.tag_configure("note", foreground="#9ca3af")
        self.text.tag_configure("term", underline=True)
        self.text.tag_configure("hit", background="#facc15", foreground="#000000")
        self.text.tag_raise("sel")
        self.strip.configure(bg="#1f1f23" if dark else "#fafafa")
        if self.previewing:
            self.render_preview()

    # ---------- 開書 ----------
    def kind(self) -> str:
        return getattr(self.book, "kind", "book") if self.book else ""

    def on_show(self) -> None:
        """切到本分頁時：更新唯讀狀態與瀏覽器；還沒開任何東西就嘗試開啟清單中選取的書。"""
        if self.hint_var.get() == "載入中…":
            self.hint_var.set("")
        if self.pdfium is None:
            self.pdfium = pdfview.load(self.app.app_dir)
        self._show_download()
        if self.book is None:
            sel = [self.app.books[i] for i in self.app.tree.selection() if i in self.app.books]
            folder = self.app._book_folder(sel[0]) if sel else None
            if folder and Book.is_book(folder):
                self.open_book(folder)
        elif self.kind() == "book" and self.text.get("1.0", "end-1c") == self.shown:
            self.load_page(self.page)  # 翻譯可能已更新內容
        self.refresh_browser()
        self._update_lock()

    def on_open(self) -> None:
        folder = filedialog.askdirectory(title="選擇書籍的輸出資料夾（裡面有 pages 子資料夾）",
                                         initialdir=self.app.out_var.get() or None)
        if not folder:
            return
        if not Book.is_book(Path(folder)):
            messagebox.showwarning("不是書籍資料夾", "這個資料夾裡沒有 pages 子資料夾。")
            return
        if self.flush():
            self.open_book(Path(folder))

    def open_book(self, folder: Path) -> None:
        self.open_target(Book(folder))

    def open_target(self, target) -> None:
        """開啟一本書、一個 Markdown 檔或一份 PDF（呼叫前須先 flush）。"""
        self.book, self.page, self.shown = target, None, ""
        kind = self.kind()
        self.title_var.set(target.path.name if kind != "book" else target.folder.name)
        self.open_pdf(target.find_pdf())
        if kind == "pdf":
            target.count = len(self.doc) if self.doc else 1
        self.fill_list()
        if kind == "book":
            recent = [str(target.folder), *self.prefs().get("recent", [])]
            self.set_pref(recent=list(dict.fromkeys(recent))[:10])
        items = [int(i) for i in self.tree.get_children()]
        last = load_json(target.state_path, {}).get("last_page") if kind == "book" else None
        if items:
            self.load_page(last if last in items else items[0])
        self.refresh_view()

    def on_pick_pdf(self) -> None:
        if not self.book:
            return
        path = filedialog.askopenfilename(title="選擇這本書的原文 PDF", filetypes=[("PDF", "*.pdf")])
        if path:
            if self.kind() == "book":
                self.book.set_pdf(Path(path))
            self.open_pdf(Path(path))
            self.fill_list()
            self.render()

    def _show_download(self) -> None:
        if self.pdfium:
            self.get_btn.master.place_forget()
            if self.get_btn.master in self.pdf_bar.groups:
                self.pdf_bar.groups.remove(self.get_btn.master)
                self.pdf_bar.reflow()

    def on_download(self) -> None:
        if not messagebox.askyesno("下載元件", f"將從 pypi.org 下載 pypdfium2 {pdfview.VERSION}（約 4 MB），"
                                              "用來顯示原文頁面。要繼續嗎？"):
            return
        self.get_btn.state(["disabled"])
        self.hint_var.set("下載中…")
        result: list = []

        def work():
            try:
                pdfview.download(self.app.app_dir)
                result.append(None)
            except Exception as e:
                result.append(e)

        def poll():
            if not result:
                self.after(200, poll)
                return
            self.get_btn.state(["!disabled"])
            self.hint_var.set("")
            self.pdfium = None if result[0] else pdfview.load(self.app.app_dir)
            if not self.pdfium:
                messagebox.showerror("安裝失敗", str(result[0] or "元件下載完成但無法載入"))
                return
            self._show_download()
            if self.book:
                self.open_pdf(self.book.find_pdf())
                self.fill_list()
                self.render()

        threading.Thread(target=work, daemon=True).start()
        poll()

    # ---------- 頁面 ----------
    def fill_list(self) -> None:
        if not self.book:
            return
        have = self.book.numbers()
        last = max([len(self.doc) if self.doc else 0, *have])
        self.total_var.set(f"/ {last}")
        self.tree.delete(*self.tree.get_children())
        self.tree.status = {n: self.tree.status.get(n, "缺譯") for n in range(1, last + 1)}
        want = self.filter_var.get()
        self._fill_round = round_ = getattr(self, "_fill_round", 0) + 1
        for n in range(1, last + 1):
            if want == "全部":  # 先列出頁碼，狀態分批補上
                self.tree.insert("", "end", iid=str(n), values=(n, "…"))
            else:
                self.tree.status[n] = STATUS[self.book.status(n)]
                if self.tree.status[n] == want:
                    self.tree.insert("", "end", iid=str(n), values=(n, want))
        if want == "全部":
            self._fill_status(round_, 1, last)
        if self.page and self.tree.exists(str(self.page)):
            self.tree.selection_set(str(self.page))
            self.tree.see(str(self.page))

    def _fill_status(self, round_: int, start: int, last: int) -> None:
        if round_ != self._fill_round:  # 已換書或重列，舊的批次作廢
            return
        for n in range(start, min(last, start + 24) + 1):
            self._mark_list(n)
        if start + 25 <= last:
            self.after(5, self._fill_status, round_, start + 25, last)

    def _mark_list(self, n: int) -> None:
        if self.tree.exists(str(n)):
            self.tree.set(str(n), "s", STATUS[self.book.status(n)])

    def step(self, delta: int, at_end: bool = False) -> None:
        items = [int(i) for i in self.tree.get_children()]
        later = [i for i in items if self.page is None or (i - self.page) * delta > 0]
        if later and self.flush():
            self.load_page(min(later) if delta > 0 else max(later))
            if at_end:  # 往回翻時停在頁尾，閱讀才連續
                self.update_idletasks()
                self.text.yview_moveto(1.0)
                self.canvas.yview_moveto(1.0)

    def go_end(self, index: int) -> None:
        items = self.tree.get_children()
        if items and self.flush():
            self.load_page(int(items[index]))

    def _go_to(self, _e=None) -> str:
        value = self.page_var.get().strip()
        last = int(self.total_var.get().split()[-1])
        if value.isdigit() and 1 <= int(value) <= last and self.flush():
            self.load_page(int(value))
            self.canvas.focus_set()
        else:
            self.page_var.set(str(self.page or ""))
        return "break"

    def load_page(self, n: Optional[int]) -> None:
        if not self.book or n is None:
            return
        same = n == self.page
        if not same:
            self.sel = None
        pos = self.text.yview()[0]
        try:
            data = self.book.load(n)
        except ValueError as e:
            messagebox.showerror("讀取失敗", str(e))
            return
        self.page = n
        self.page_var.set(str(n))
        if self.kind() == "book":
            try:
                save_json(self.book.state_path, {**load_json(self.book.state_path, {}), "last_page": n})
            except Exception:
                pass
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", mdtext.fold_images(page_text(data), self.images) if data else "")
        self.text.edit_reset()
        self.shown = self.text.get("1.0", "end-1c")
        self.text.mark_set("insert", "1.0")
        self._highlight_md()
        self._sync_style()
        if self.previewing:
            self.render_preview()
        self.render()
        self.text.yview_moveto(pos if same else 0)
        if not same:
            self.canvas.yview_moveto(0)
        if self.tree.exists(str(n)) and self.tree.selection() != (str(n),):
            self.tree.selection_set(str(n))
            self.tree.see(str(n))
        self._update_lock()
        self.schedule_strip()
        self.see_thumb()

    def locked(self) -> bool:
        """翻譯中的書唯讀，避免互相覆寫。"""
        if self.kind() != "book" or not (self.app.running or self.app.waiting):
            return False
        busy = {safe_name(b["path"].stem) for b in self.app.books.values()}
        return self.book.folder.name in busy

    def _update_lock(self) -> None:
        lock = self.locked()
        readonly = lock or self.kind() == "pdf" or not self.page
        self.text.configure(state="disabled" if readonly else "normal")
        for b in self.write_buttons:
            b.state(["disabled"] if readonly else ["!disabled"])
        for b in [*self.edit_buttons, self.style_box]:
            b.state(["disabled"] if readonly or self.previewing else ["!disabled"])
        if lock:
            self.hint_var.set("這本書正在翻譯或排程中，目前唯讀。")
        elif self.hint_var.get().startswith("這本書"):
            self.hint_var.set("")

    # ---------- 儲存 ----------
    def _remerge(self) -> None:
        if self.kind() != "book":
            return
        cfg_join, markers = bool(self.app.join_var.get()), bool(self.app.markers_var.get())
        merge_pages(self.book.pages_dir, self.book.failed_path, self.book.output_md,
                    join=cfg_join, markers=markers)

    def flush(self) -> bool:
        """有修改就存檔並更新合併檔。回傳 False 表示存不進去，呼叫端不可換頁或關閉。"""
        if not self.book or self.page is None:
            return True
        text = self.text.get("1.0", "end-1c")
        if text == self.shown:
            return True
        if self.locked():
            messagebox.showwarning("尚未儲存", "這本書正在翻譯中，請先停止翻譯再儲存修訂。")
            return False
        try:
            if self.book.save(self.page, mdtext.unfold_images(text, self.images)):
                self._remerge()
        except Exception as e:
            messagebox.showerror("儲存失敗", str(e))
            return False
        self.shown = text
        self._mark_list(self.page)
        self.hint_var.set(f"第 {self.page} 頁已儲存")
        return True

    def confirm(self) -> None:
        if self.page and self.flush() and not self.locked():
            self.book.set_status(self.page, "done")
            self._mark_list(self.page)

    def _revert(self, method: str) -> None:
        if not self.page or self.locked() or not self.flush():
            return
        if method == "restore_machine" and not messagebox.askyesno("還原", "要把本頁換回機器原譯嗎？"):
            return
        if getattr(self.book, method)(self.page):
            self._remerge()
            self.load_page(self.page)
            self._mark_list(self.page)

    # ---------- Markdown 工具 ----------
    def _editable(self) -> bool:
        return str(self.text.cget("state")) == "normal" and not self.previewing

    def _replace(self, start: str, end: str, new: str) -> None:
        """取代一段文字，只算一次復原步驟（否則復原一次只撤掉一半）。"""
        self.text.configure(autoseparators=False)
        self.text.edit_separator()
        self.text.delete(start, end)
        self.text.insert(start, new)
        self.text.edit_separator()
        self.text.configure(autoseparators=True)

    def _edit_lines(self, fn) -> None:
        """把游標所在行（或選取範圍的各行）交給 fn(行清單) 改寫，算一次復原步驟。"""
        if not self._editable():
            return
        sel = self.text.tag_ranges("sel")
        start = self.text.index("sel.first linestart" if sel else "insert linestart")
        end = self.text.index("sel.last -1c lineend" if sel else "insert lineend")
        old = self.text.get(start, end).split("\n")
        new = "\n".join(fn(old))
        self._replace(start, end, new)
        if sel:
            self.text.tag_add("sel", start, f"{start}+{len(new)}c")
        self._highlight_md()

    def set_style(self, level: int) -> None:
        mark = "#" * level + " " if level else ""
        self._edit_lines(lambda ls: [mark + re.sub(r"^#{1,6} ", "", line) for line in ls])
        self.style_var.set(STYLES[level])
        self.text.focus_set()

    def _sync_style(self) -> None:
        m = re.match(r"(#{1,6}) ", self.text.get("insert linestart", "insert lineend"))
        level = len(m.group(1)) if m else 0
        self.style_var.set(STYLES[level] if level < len(STYLES) else f"標題 {level}")

    def make_list(self, numbered: bool) -> None:
        def change(lines):
            pattern = r"^\s*\d+\. " if numbered else r"^\s*[-*+] "
            off = all(re.match(pattern, x) for x in lines if x.strip()) and any(x.strip() for x in lines)
            out, k = [], 0
            for line in lines:
                if not line.strip() and len(lines) > 1:
                    out.append(line)
                    continue
                k += 1
                mark = "" if off else (f"{k}. " if numbered else "- ")
                out.append(re.sub(_LIST_MARK, lambda m: m.group(1) + mark, line, count=1))
            return out
        self._edit_lines(change)

    def indent(self, way: int) -> None:
        self._edit_lines(lambda ls: ["  " + x if way > 0 else re.sub(r"^ {1,2}", "", x) for x in ls])

    def quote(self) -> None:
        def change(lines):
            off = all(x.startswith(">") for x in lines)
            return [re.sub(r"^> ?", "", x) if off else "> " + x for x in lines]
        self._edit_lines(change)

    def clear_format(self) -> None:
        def clean(line):
            line = re.sub(r"^(\s*)(?:>\s*)*(?:#{1,6} |[-*+] |\d+\. )?", r"\1", line)
            line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
            return re.sub(r"(\*\*|\*|~~|`)(.+?)\1", r"\2", line)
        self._edit_lines(lambda ls: [clean(x) for x in ls])

    def wrap(self, mark: str) -> None:
        if not self._editable():
            return
        if self.text.tag_ranges("sel"):
            start, body = self.text.index("sel.first"), self.text.get("sel.first", "sel.last")
            stars = len(body) - len(body.lstrip("*"))
            on = body.startswith(mark) and body.endswith(mark) and len(body) >= 2 * len(mark) and (
                mark == "**" or stars in (1, 3))
            new = body[len(mark):-len(mark)] if on else f"{mark}{body}{mark}"
            self._replace(start, "sel.last", new)
            self.text.tag_add("sel", start, f"{start}+{len(new)}c")
        else:
            self.text.insert("insert", mark * 2)
            self.text.mark_set("insert", f"insert-{len(mark)}c")
        self._highlight_md()

    def _replace_selection(self, new: str) -> None:
        if self.text.tag_ranges("sel"):
            self._replace(self.text.index("sel.first"), "sel.last", new)
        else:
            self.text.insert("insert", new)
        self._highlight_md()

    def insert_link(self) -> None:
        if not self._editable():
            return
        label = self.text.get("sel.first", "sel.last") if self.text.tag_ranges("sel") else ""
        url = simpledialog.askstring("插入連結", "網址：", parent=self)
        if url:
            self._replace_selection(f"[{label or url}]({url.strip()})")

    def insert_comment(self) -> None:
        if not self._editable():
            return
        body = self.text.get("sel.first", "sel.last") if self.text.tag_ranges("sel") else "註解"
        self._replace_selection(f"<!-- {body} -->")

    def insert_table(self) -> None:
        if self._editable():
            self.text.insert("insert lineend", "\n\n| 欄位 | 欄位 |\n| --- | --- |\n|  |  |\n")
            self._highlight_md()

    def insert_rule(self) -> None:
        if self._editable():
            self.text.insert("insert lineend", "\n\n---\n")
            self._highlight_md()

    def undo_typing(self) -> None:
        if self._editable():
            try:
                self.text.edit_undo()
            except tk.TclError:
                pass
            self._highlight_md()

    def redo_typing(self) -> None:
        if self._editable():
            try:
                self.text.edit_redo()
            except tk.TclError:
                pass
            self._highlight_md()

    def set_font(self, px: int) -> None:
        self.font_px = min(FONT_MAX, max(FONT_MIN, px))
        self.text_font.configure(size=-self.font_px)
        self.font_var.set(str(self.font_px))
        self.set_pref(font_px=self.font_px)
        if self.previewing:
            self.render_preview()

    def _font_entry(self, _e=None) -> None:
        value = self.font_var.get().strip()
        self.set_font(int(value) if value.isdigit() else self.font_px)

    def focus_find(self) -> None:
        self.find_entry.focus_set()
        self.find_entry.select_range(0, "end")

    def find_next(self, back: bool = False) -> None:
        needle = self.find_var.get()
        if not needle:
            return
        ranges = self.text.tag_ranges("sel")
        start = (ranges[0] if back else ranges[1]) if ranges else "insert"
        at = self.text.search(needle, start, nocase=True, backwards=back)
        if not at:
            self.hint_var.set("本頁找不到")
            return
        self.text.tag_remove("sel", "1.0", "end")
        self.text.tag_add("sel", at, f"{at}+{len(needle)}c")
        self.text.mark_set("insert", at if back else f"{at}+{len(needle)}c")
        self.text.see(at)
        self.hint_var.set("")

    def _highlight_md(self) -> None:
        body = self.text.get("1.0", "end-1c")
        for tag, pattern in _MD:
            self.text.tag_remove(tag, "1.0", "end")
            for m in re.finditer(pattern, body, re.M):
                self.text.tag_add(tag, f"1.0+{m.start()}c", f"1.0+{m.end()}c")
        self.text.tag_remove("term", "1.0", "end")
        if self.book:
            for zh in set(self.book.glossary().values()):
                for m in re.finditer(re.escape(zh), body):
                    self.text.tag_add("term", f"1.0+{m.start()}c", f"1.0+{m.end()}c")

    # ---------- 原文與同步 ----------
    def _later(self, fn) -> None:
        if self._after:
            self.after_cancel(self._after)
        self._after = self.after(150, fn)

    def set_zoom(self, z: float) -> None:
        self.zoom = min(3.0, max(0.5, z))
        self.render()

    def render(self) -> None:
        self.canvas.delete("all")
        self.marks = []
        width = max(200, self.canvas.winfo_width())
        msg = None
        if not self.book or not self.page:
            msg = "請開啟書籍資料夾"
        elif not self.pdfium:
            msg = "按上方按鈕下載原文顯示元件\n（不下載仍可修訂譯文）"
        elif not self.doc:
            msg = "找不到原文 PDF，請按「指定原文 PDF」"
        elif self.page > len(self.doc):
            msg = "PDF 沒有這一頁，請確認指定的檔案"
        if not msg:
            try:
                data, self.scale = self.doc.render(self.page, int(width * self.zoom))
                self.image = tk.PhotoImage(data=data, format="PPM")
                self.canvas.create_image(0, 0, image=self.image, anchor="nw")
                self.canvas.configure(scrollregion=(0, 0, self.image.width(), self.image.height()))
                self._find_marks()
                self._draw_overlay()
                if not self.doc.has_text(self.page):
                    self.hint_var.set("本頁是掃描影像，原文側無法標示。")
                return
            except Exception as e:
                msg = f"原文頁面顯示失敗：{e}"
        self.canvas.create_text(width // 2, 80, text=msg, justify="center")
        self.canvas.configure(scrollregion=(0, 0, width, 200))

    def _find_marks(self) -> None:
        body = self.text.get("1.0", "end-1c")
        pairs: Dict[str, str] = {en: zh for en, zh in self.book.glossary().items() if zh in body}
        for num in set(NUMBER.findall(body)):
            pairs[num] = num
        for en, zh in sorted(pairs.items(), key=lambda p: -len(p[0])):  # 長詞優先
            for box in self.doc.find(self.page, en, self.scale):
                self.marks.append((box, en, zh))

    def _mark_at(self, event):
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        return next((m for m in self.marks if m[0][0] <= x <= m[0][2] and m[0][1] <= y <= m[0][3]), None)

    def highlight(self, en: str, zh: str) -> None:
        """兩側一起標出本頁的同一個術語或數字（字面比對，不保證是同一句）。"""
        self.canvas.delete("hit")
        for box, e, _z in self.marks:
            if e == en:
                self.canvas.create_rectangle(*box, outline="#dc2626", width=2, tags="hit")
        self.text.tag_remove("hit", "1.0", "end")
        pattern = rf"(?<![\d.]){re.escape(zh)}(?!\d|\.\d)" if NUMBER.fullmatch(zh) else re.escape(zh)
        for m in re.finditer(pattern, self.text.get("1.0", "end-1c")):
            self.text.tag_add("hit", f"1.0+{m.start()}c", f"1.0+{m.end()}c")
        self.hint_var.set(f"{en} → {zh}" if en != zh else f"數字 {en}")

    def _hover_source(self, event) -> None:
        m = self._mark_at(event)
        a = self.doc and self.page and self._annot_at(*self._point(event))
        self.canvas.configure(cursor="hand2" if m or a else "fleur" if self.hand_mode else "xterm")
        if a and a["text"]:
            self.hint_var.set(a["text"][:80])
        if m and m[1] != m[2]:
            self.hint_var.set(f"{m[1]} → {m[2]}")

    def _pair_at(self, index: str):
        line = self.text.get(f"{index} linestart", f"{index} lineend")
        col = int(self.text.index(index).split(".")[1])
        for m in NUMBER.finditer(line):
            if m.start() <= col < m.end():
                return m.group(), m.group()
        if self.book:
            for en, zh in sorted(self.book.glossary().items(), key=lambda p: -len(p[1])):
                if any(m.start() <= col < m.end() for m in re.finditer(re.escape(zh), line)):
                    return en, zh
        return None

    def _click_target(self, event) -> None:
        self._sync_style()
        if self.text.tag_ranges("sel"):
            return
        pair = self._pair_at(f"@{event.x},{event.y}")
        if pair:
            if self.text.get("1.0", "end-1c") != self.shown:
                self.canvas.delete("all")
                self.render()
            self.highlight(*pair)

    def _hover_target(self, event) -> None:
        pair = self._pair_at(f"@{event.x},{event.y}")
        if pair and pair[0] != pair[1]:
            self.hint_var.set(f"{pair[0]} → {pair[1]}")

    # ---------- 滾輪與捲動 ----------
    @staticmethod
    def _at_edge(widget, way: int) -> bool:
        first, last = widget.yview()
        return first <= 0.001 if way < 0 else last >= 0.999

    def scroll_or_flip(self, widget, way: int, page: bool = False) -> None:
        if self._at_edge(widget, way):
            self.step(way, at_end=way < 0)
        else:
            widget.yview_scroll(way, "pages" if page else "units")

    def _wheel(self, event) -> str:
        """頁內捲動；已在頁首/頁尾時，停一下再捲（或連捲兩格）就換頁，避免慣性捲動連翻。"""
        way = -1 if event.num == 4 or getattr(event, "delta", 0) > 0 else 1
        now = time.monotonic()
        if not self._at_edge(event.widget, way):
            event.widget.yview_scroll(3 * way, "units")
            self._wheel_moved, self._edge_hits = now, 0
        elif now - self._wheel_flipped > 0.45:
            self._edge_hits += 1
            if now - self._wheel_moved > 0.3 or self._edge_hits >= 3:
                self._wheel_flipped, self._edge_hits = now, 0
                self.step(way, at_end=way < 0)
        return "break"

    def _ctrl_wheel(self, event) -> str:
        up = event.num == 4 or getattr(event, "delta", 0) > 0
        if event.widget is self.canvas:
            self.set_zoom(self.zoom * 1.2 if up else self.zoom / 1.2)
        else:
            self.set_font(self.font_px + (1 if up else -1))
        return "break"

    def _sync(self, other, first, last) -> None:
        """一側捲動時，另一側跟到相同的相對位置。"""
        if self._syncing:
            return
        first, last = float(first), float(last)
        frac = first / (1 - (last - first)) if last - first < 0.999 else None
        if frac is None:
            return
        self._syncing = True
        a, b = other.yview()
        other.yview_moveto(frac * (1 - (b - a)))
        self.after_idle(lambda: setattr(self, "_syncing", False))

    # ---------- 全書搜尋與取代 ----------
    def open_replace(self, needle: str = "") -> None:
        if not self.book or self.kind() == "pdf" or self.locked() or not self.flush():
            return
        win = tk.Toplevel(self)
        win.title("全書搜尋與取代")
        win.transient(self.winfo_toplevel())
        frm = ttk.Frame(win, padding=10)
        frm.pack(fill="both", expand=True)
        find, repl, info = tk.StringVar(value=needle), tk.StringVar(), tk.StringVar()
        for row, (label, var) in enumerate((("尋找", find), ("取代為", repl))):
            ttk.Label(frm, text=label).grid(row=row, column=0, sticky="e", padx=4, pady=2)
            ttk.Entry(frm, textvariable=var, width=36).grid(row=row, column=1, sticky="ew", pady=2)
        ttk.Label(frm, textvariable=info, justify="left", wraplength=360).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=6)

        def preview():
            hits = self.book.search(find.get())
            info.set(f"共 {sum(c for _n, c in hits)} 處，{len(hits)} 頁：" +
                     "、".join(f"p.{n}×{c}" for n, c in hits) if hits else "找不到")

        def done(message):
            self._remerge()
            self.load_page(self.page)
            self.fill_list()
            info.set(message)

        def replace():
            if self.locked() or not self.flush():
                return
            count = sum(c for _n, c in self.book.search(find.get()))
            if count and messagebox.askyesno("全部取代", f"要取代 {count} 處嗎？", parent=win):
                done(f"已取代 {self.book.replace_all(find.get(), repl.get())} 處")

        def undo():
            can = self.book.can_undo_replace() if self.kind() == "md" else self.book.undo_path.exists()
            if self.locked() or not self.flush() or not can:
                return
            if messagebox.askyesno("復原取代", "受影響頁面會回到上次取代前（之後的修改也會一併復原）。要繼續嗎？",
                                   parent=win):
                done(f"已復原 {self.book.undo_replace()} 頁")

        row = ttk.Frame(frm)
        row.grid(row=3, column=0, columnspan=2, sticky="e")
        for text, cmd in (("預覽", preview), ("全部取代", replace), ("復原上次取代", undo)):
            ttk.Button(row, text=text, command=cmd).pack(side="left", padx=(6, 0))
