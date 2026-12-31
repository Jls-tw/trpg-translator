# -*- coding: utf-8 -*-
"""原文側：劃詞、右鍵選單、螢光筆與便利貼、文件內搜尋、註解清單。"""
from __future__ import annotations
import tkinter as tk
from tkinter import messagebox, ttk

from . import mdtext, pdfannot

HILITE = (("黃", "#ffeb3b"), ("綠", "#a5d6a7"), ("藍", "#90caf9"), ("粉", "#f48fb1"))


class PdfMixin:
    def init_pdf_state(self) -> None:
        self.source_pdf = self.view_pdf = None
        self.annots: dict = {}
        self.sel = None            # ("chars", 起, 迄) 或 ("area", PDF矩形)
        self.hand_mode = False
        self.note_mode = False
        self.color_var = tk.StringVar(value="黃")
        self._panel = None
        self._signed_ok = set()

    # ---------- 開檔 ----------
    def open_pdf(self, path) -> None:
        self.source_pdf = path
        self.view_pdf = path
        if path and self.kind() in ("book", "pdf"):
            marked = pdfannot.annotated_path(self.book.folder, path)
            if marked.is_file():
                self.view_pdf = marked
        self.close_panel()
        self.sel = None
        self._toc_for = self._thumbs_for = None
        self.reload_pdf()

    def reload_pdf(self) -> None:
        from . import pdfview
        self.doc, self.annots = None, {}
        if not self.view_pdf:
            return
        if self.pdfium:
            try:
                self.doc = pdfview.Document(self.pdfium, self.view_pdf)
            except Exception as e:
                messagebox.showerror("無法開啟 PDF", str(e))
        try:
            self.annots = pdfannot.read(self.view_pdf)
        except Exception:
            self.hint_var.set("這份 PDF 的註解讀不出來（可能有密碼）")

    # ---------- 寫入標記 ----------
    def _save_annot(self, action, *args) -> bool:
        if not self.view_pdf or self.kind() == "md":
            return False
        target = pdfannot.annotated_path(self.book.folder, self.source_pdf)
        if self.view_pdf not in self._signed_ok and pdfannot.is_signed(self.view_pdf):
            if not messagebox.askyesno("已簽章的 PDF", "加上標記後，另存的副本簽章會失效（原檔不受影響）。要繼續嗎？"):
                return False
            self._signed_ok.update({self.view_pdf, target})
        try:
            action(self.view_pdf, target, *args)
        except PermissionError:
            messagebox.showerror("無法寫入", f"{target.name} 可能正被其他軟體開著，請關閉後再試。")
            return False
        except Exception as e:
            messagebox.showerror("無法寫入標記", str(e))
            return False
        self.view_pdf = target
        pos = self.canvas.yview()[0]
        self._thumbs_for = None
        self.reload_pdf()
        self.render()
        self.canvas.yview_moveto(pos)
        self.refresh_view()
        self.hint_var.set(f"已存到 {target.name}")
        return True

    def add_highlight(self, with_note: bool = False) -> None:
        rects = self._selection_rects()
        if not rects:
            self.hint_var.set("請先在原文上拖曳選取文字（或 Alt＋拖曳框選）")
            return
        color = dict(HILITE)[self.color_var.get()]
        page = self.page

        def done(text):
            if self._save_annot(pdfannot.add_highlight, page, rects, color, text):
                self.sel = None
                self._draw_overlay()

        if with_note:
            self.note_window("螢光附註", "", done)
        else:
            done("")

    def add_note_at(self, vx: float, vy: float) -> None:
        if not self.doc or not self.page:
            return
        x, y = self.doc.to_pdf(self.page, vx, vy, self.scale)
        page, color = self.page, dict(HILITE)[self.color_var.get()]
        self.note_window("便利貼", "", lambda text: self._save_annot(pdfannot.add_note, page, x, y, color, text))

    def note_window(self, title: str, text: str, save, delete=None) -> None:
        win = tk.Toplevel(self)
        win.title(title)
        win.transient(self.winfo_toplevel())
        box = tk.Text(win, width=40, height=7, wrap="word", font=self.text_font)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        box.insert("1.0", text)
        box.focus_set()
        row = ttk.Frame(win)
        row.pack(fill="x", padx=8, pady=(0, 8))

        def ok():
            value = box.get("1.0", "end-1c")
            win.destroy()
            save(value)

        ttk.Button(row, text="儲存", command=ok).pack(side="right")
        ttk.Button(row, text="取消", command=win.destroy).pack(side="right", padx=6)
        if delete:
            ttk.Button(row, text="刪除", command=lambda: (win.destroy(), delete())).pack(side="left")
        win.bind("<Escape>", lambda e: win.destroy())
        self._note_win = win

    def edit_annot(self, page: int, a: dict) -> None:
        self.note_window(f"{pdfannot.KINDS[a['kind']]}附註" + (f"（{a['author']}）" if a["author"] else ""), a["text"],
                         lambda text: self._save_annot(pdfannot.update, page, a["index"], text),
                         lambda: self.delete_annot(page, a))

    def delete_annot(self, page: int, a: dict) -> None:
        if not a["ours"] and not messagebox.askyesno("刪除標記", "這是其他軟體加的標記，確定刪除嗎？"):
            return
        self._save_annot(pdfannot.delete, page, a["index"])

    def _annot_at(self, vx: float, vy: float):
        for a in reversed(self.annots.get(self.page, [])):
            for rect in (a["quads"] or [a["rect"]]):
                x0, y0, x1, y1 = self.doc.view_box(self.page, rect, self.scale)
                if x0 - 2 <= vx <= x1 + 2 and y0 - 2 <= vy <= y1 + 2:
                    return a
        return None

    # ---------- 劃詞 ----------
    def _point(self, event):
        return self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)

    def _char(self, vx, vy):
        return self.doc.char_at(self.page, *self.doc.to_pdf(self.page, vx, vy, self.scale))

    def _selection_rects(self) -> list:
        if not self.sel or not self.doc:
            return []
        if self.sel[0] == "area":
            return [self.sel[1]]
        a, b = sorted(self.sel[1:])
        return self.doc.range_rects(self.page, a, b - a + 1)

    def selected_text(self) -> str:
        if not self.sel or not self.doc:
            return ""
        if self.sel[0] == "area":
            return self.doc.area_text(self.page, self.sel[1])
        a, b = sorted(self.sel[1:])
        return self.doc.text_range(self.page, a, b - a + 1)

    def _draw_overlay(self) -> None:
        """選取範圍與便利貼記號（便利貼自己畫，避免繪圖引擎沒畫出來）。"""
        c = self.canvas
        c.delete("sel", "note")
        if not self.doc or not self.page:
            return
        for rect in self._selection_rects():
            c.create_rectangle(*self.doc.view_box(self.page, rect, self.scale), fill="#3b82f6",
                               stipple="gray25", outline="", tags="sel")
        for a in self.annots.get(self.page, []):
            if a["kind"] == "/Text":
                x0, y0, x1, y1 = self.doc.view_box(self.page, a["rect"], self.scale)
                c.create_rectangle(x0, y0, x1, y1, fill=a["color"], outline="#52525b", tags="note")
                c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text="✎", fill="#18181b", tags="note")

    def _press_source(self, event) -> None:
        self.canvas.focus_set()
        vx, vy = self._point(event)
        self._press = (event.x, event.y, False, vx, vy, False)  # Alt 由 <Alt-Button-1> 另外處理
        if self.hand_mode:
            self.canvas.scan_mark(event.x, event.y)
        elif self.sel:
            self.sel = None
            self._draw_overlay()

    def _press_area(self, event) -> str:
        self._press_source(event)
        self._press = (*self._press[:5], True)
        return "break"

    def _drag_source(self, event) -> None:
        if not self._press:
            return
        x, y, dragging, vx, vy, area = self._press
        if not dragging and abs(event.x - x) + abs(event.y - y) <= 4:
            return
        self._press = (x, y, True, vx, vy, area)
        if self.hand_mode:
            self.canvas.scan_dragto(event.x, event.y, gain=1)
            return
        if not self.doc or not self.page:
            return
        nx, ny = self._point(event)
        if area:
            a = self.doc.to_pdf(self.page, vx, vy, self.scale)
            b = self.doc.to_pdf(self.page, nx, ny, self.scale)
            self.sel = ("area", (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
        else:
            end = self._char(nx, ny)
            start = self.sel[1] if self.sel and self.sel[0] == "chars" else self._char(vx, vy)
            if start is None:
                start = end  # 從空白處起拖：碰到第一個字才開始
            if start is not None:
                self.sel = ("chars", start, end if end is not None else (self.sel or (0, 0, start))[2])
        self._draw_overlay()

    def _release_source(self, event) -> None:
        press, self._press = self._press, None
        if not press or press[2] or not self.doc or not self.page:
            return
        vx, vy = self._point(event)
        if self.note_mode:
            self.set_note_mode(False)
            self.add_note_at(vx, vy)
            return
        a = self._annot_at(vx, vy)
        if a and (a["text"] or a["kind"] == "/Text"):
            self.edit_annot(self.page, a)
            return
        m = self._mark_at(event)
        if m:
            self.highlight(m[1], m[2])

    def _double_source(self, event) -> str:
        if self.doc and self.page and not self.hand_mode:
            index = self._char(*self._point(event))
            if index is not None:
                start, count = self.doc.word_at(self.page, index)
                self.sel = ("chars", start, start + count - 1)
                self._press = None
                self._draw_overlay()
        return "break"

    def select_page(self) -> None:
        if self.doc and self.page and self.doc.count_chars(self.page):
            self.sel = ("chars", 0, self.doc.count_chars(self.page) - 1)
            self._draw_overlay()

    def copy_selection(self, join: bool = False) -> None:
        text = self.selected_text()
        if text:
            self.clipboard_clear()
            self.clipboard_append(mdtext.join_lines(text) if join else text)
            self.hint_var.set(f"已複製 {len(text)} 個字元")

    def set_hand(self, hand: bool) -> None:
        self.hand_mode = hand
        self.select_btn.configure(style="Tool.TButton" if hand else "ToolOn.TButton")
        self.hand_btn.configure(style="ToolOn.TButton" if hand else "Tool.TButton")
        self.canvas.configure(cursor="fleur" if hand else "xterm")

    def set_note_mode(self, on: bool) -> None:
        self.note_mode = on
        self.note_btn.configure(style="ToolOn.TButton" if on else "Tool.TButton")
        self.hint_var.set("點一下原文放置便利貼（Esc 取消）" if on else "")

    # ---------- 右鍵選單 ----------
    def _source_menu(self, event) -> str:
        self.canvas.focus_set()
        vx, vy = self._point(event)
        self.build_source_menu(vx, vy).tk_popup(event.x_root, event.y_root)
        return "break"

    def build_source_menu(self, vx: float, vy: float) -> tk.Menu:
        old = getattr(self, "_source_context", None)
        if old is not None:
            old.destroy()
        self._source_context = menu = tk.Menu(self, tearoff=0)

        def colors(command):
            sub = tk.Menu(menu, tearoff=0)
            for name, value in HILITE:
                sub.add_command(label=name, command=lambda n=name, v=value: command(n, v))
            return sub

        text = self.selected_text().strip()
        a = self._annot_at(vx, vy) if self.doc and self.page else None
        if text:
            menu.add_command(label="複製", command=self.copy_selection, accelerator=f"{self.KEY}C")
            menu.add_command(label="合併斷行後複製", command=lambda: self.copy_selection(join=True))
            menu.add_separator()
            menu.add_command(label="螢光標示", command=self.add_highlight)
            menu.add_command(label="螢光標示並加附註…", command=lambda: self.add_highlight(True))
            menu.add_cascade(label="用其他顏色標示",
                             menu=colors(lambda n, _v: (self.color_var.set(n), self.add_highlight())))
            menu.add_separator()
            term = " ".join(text.split())
            menu.add_command(label="在文件中搜尋", command=lambda: self.open_search(term))
            zh = self.book.glossary().get(term) if self.book else None
            menu.add_command(label="在譯文中標示", state="normal" if zh else "disabled",
                             command=lambda: self.highlight(term, zh))
            menu.add_command(label="加入術語表…", command=lambda: self.add_term_english(term),
                             state="normal" if self.kind() == "book" and len(term) <= 80 else "disabled")
        if a:
            if text:
                menu.add_separator()
            page = self.page
            menu.add_command(label=f"編輯{pdfannot.KINDS[a['kind']]}附註…", command=lambda: self.edit_annot(page, a))
            menu.add_cascade(label="改顏色", menu=colors(
                lambda _n, v: self._save_annot(pdfannot.update, page, a["index"], None, v)))
            menu.add_command(label="刪除標記", command=lambda: self.delete_annot(page, a))
        if not text and not a:
            state = "normal" if self.doc else "disabled"
            menu.add_command(label="在此加便利貼…", command=lambda: self.add_note_at(vx, vy), state=state)
            menu.add_command(label="全選本頁文字", command=self.select_page, state=state)
            menu.add_separator()
            menu.add_command(label="放大", command=lambda: self.set_zoom(self.zoom * 1.2))
            menu.add_command(label="縮小", command=lambda: self.set_zoom(self.zoom / 1.2))
            menu.add_command(label="符合寬度", command=lambda: self.set_zoom(1.0))
            menu.add_separator()
            menu.add_command(label="上一頁", command=lambda: self.step(-1))
            menu.add_command(label="下一頁", command=lambda: self.step(1))
        return menu

    def add_term_english(self, english: str) -> None:
        from tkinter import simpledialog
        chinese = simpledialog.askstring("加入術語表", f"「{english}」的中文譯名：", parent=self)
        if chinese and chinese.strip():
            self.add_term(chinese.strip(), english)

    # ---------- 浮動面板：搜尋與註解 ----------
    def close_panel(self) -> None:
        self._search_round = getattr(self, "_search_round", 0) + 1
        if self._panel is not None:
            self._panel.destroy()
            self._panel = None

    def _open_panel(self, title: str):
        self.close_panel()
        self._panel = panel = ttk.Frame(self.canvas.master, relief="solid", borderwidth=1, padding=6)
        panel.place(in_=self.canvas, relx=1.0, x=-4, y=4, anchor="ne", width=300, relheight=0.7)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        ttk.Label(panel, text=title).grid(row=0, column=0, sticky="w")
        ttk.Button(panel, text="×", width=2, command=self.close_panel).grid(row=0, column=1, sticky="e")
        box = tk.Listbox(panel, activestyle="none", exportselection=False)
        box.grid(row=2, column=0, sticky="nsew", pady=(4, 0))
        sb = ttk.Scrollbar(panel, command=box.yview)
        sb.grid(row=2, column=1, sticky="ns", pady=(4, 0))
        box.configure(yscrollcommand=sb.set)
        box.bind("<Escape>", lambda e: self.close_panel())
        return panel, box

    def open_search(self, needle: str = "") -> None:
        if not self.doc:
            self.hint_var.set("需要先有原文 PDF 才能搜尋")
            return
        panel, box = self._open_panel("搜尋原文")
        var = tk.StringVar(value=needle)
        entry = ttk.Entry(panel, textvariable=var)
        entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        entry.focus_set()
        self.search_hits, self.search_box = [], box

        def run(_e=None):
            self._search_round += 1
            round_, word = self._search_round, var.get().strip().lower()
            self.search_hits.clear()
            box.delete(0, "end")
            if not word:
                return

            def scan(n):
                if round_ != self._search_round or not self.doc:
                    return
                if n > len(self.doc):
                    if not self.search_hits:
                        box.insert("end", "找不到")
                    return
                for start, count in self.doc.search_all(n, word):
                    begin = max(0, start - 15)
                    end = min(self.doc.count_chars(n), start + count + 25)
                    around = " ".join(self.doc.text_range(n, begin, end - begin).split())
                    self.search_hits.append((n, word))
                    box.insert("end", f"p.{n}  {around}")
                self.after(1, scan, n + 1)

            scan(1)

        def pick(_e=None):
            sel = box.curselection()
            if sel and sel[0] < len(self.search_hits):
                self.go_hit(*self.search_hits[sel[0]], nth=sum(p == self.search_hits[sel[0]][0]
                                                             for p, _w in self.search_hits[:sel[0]]))

        entry.bind("<Return>", run)
        entry.bind("<Escape>", lambda e: self.close_panel())
        box.bind("<<ListboxSelect>>", pick)
        if needle:
            run()

    def go_hit(self, page: int, word: str, nth: int = 0) -> None:
        if page != self.page:
            if not self.flush():
                return
            self.load_page(page)
        found = self.doc.search_all(page, word)
        if found:
            start, count = found[min(nth, len(found) - 1)]
            self.sel = ("chars", start, start + count - 1)
            self._draw_overlay()
            self._reveal(self._selection_rects())

    def _reveal(self, rects) -> None:
        if rects and self.doc:
            y = self.doc.view_box(self.page, rects[0], self.scale)[1]
            height = float(self.canvas.cget("scrollregion").split()[3])
            self.canvas.yview_moveto(max(0, y - 80) / max(1, height))

    def open_annots(self) -> None:
        if not self.view_pdf:
            self.hint_var.set("尚未開啟原文 PDF")
            return
        _panel, box = self._open_panel("註解")
        items = [(n, a) for n in sorted(self.annots) for a in self.annots[n]]
        for n, a in items:
            body = " ".join(a["text"].split()) or "（無附註）"
            box.insert("end", f"p.{n}  {pdfannot.KINDS[a['kind']]}  {body[:60]}")
        if not items:
            box.insert("end", "這份 PDF 沒有螢光或便利貼")

        def pick(_e=None):
            sel = box.curselection()
            if not sel or sel[0] >= len(items):
                return
            n, a = items[sel[0]]
            if n != self.page:
                if not self.flush():
                    return
                self.load_page(n)
            self._reveal([a["rect"]])
            if self.doc:
                self.canvas.delete("flash")
                self.canvas.create_rectangle(*self.doc.view_box(n, a["rect"], self.scale), outline="#dc2626",
                                             width=3, tags="flash")

        box.bind("<<ListboxSelect>>", pick)
        self.annot_box = box
