# -*- coding: utf-8 -*-
"""修訂頁的右鍵選單、整理文字、表格操作與 Markdown 渲染預覽。"""
from __future__ import annotations
import base64
import io
import re
import threading
import tkinter as tk
import urllib.parse
import urllib.request
from tkinter import font as tkfont, messagebox, simpledialog, ttk

from . import mdtext
from .util import load_json, save_json


MAX_IMAGE = 10 * 1024 * 1024


def fetch_image(url: str) -> bytes:
    """下載圖片（限 http/https、10 MB、逾時 15 秒）。在背景執行緒呼叫。"""
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("只支援 http/https")
    blob = bytearray()
    try:
        import httpx  # 自帶憑證，打包版較可靠
    except ImportError:
        with urllib.request.urlopen(url, timeout=15) as r:
            blob += r.read(MAX_IMAGE + 1)
    else:
        with httpx.stream("GET", url, follow_redirects=True, timeout=15) as r:
            r.raise_for_status()
            for chunk in r.iter_bytes():
                blob += chunk
                if len(blob) > MAX_IMAGE:
                    break
    if len(blob) > MAX_IMAGE:
        raise ValueError("圖片超過 10 MB")
    return bytes(blob)


class MenuMixin:
    # ---------- 右鍵選單 ----------
    def _menu(self, event) -> str:
        index = self.text.index(f"@{event.x},{event.y}")
        sel = self.text.tag_ranges("sel")
        if not (sel and self.text.compare(sel[0], "<=", index) and self.text.compare(index, "<", sel[1])):
            self.text.tag_remove("sel", "1.0", "end")
            self.text.mark_set("insert", index)
        if self._editable():
            self.text.focus_set()
        self.build_menu().tk_popup(event.x_root, event.y_root)
        return "break"

    def build_menu(self) -> tk.Menu:
        old = getattr(self, "_context_menu", None)
        if old is not None:
            old.destroy()
        self._context_menu = menu = tk.Menu(self, tearoff=0)
        key, text = self.KEY, self.text
        selected = bool(text.tag_ranges("sel"))

        def add(m, label, cmd, hint="", enabled=True):
            m.add_command(label=label, command=cmd, accelerator=hint, state="normal" if enabled else "disabled")

        def sub(label):
            child = tk.Menu(menu, tearoff=0)
            menu.add_cascade(label=label, menu=child)
            return child

        copy = lambda: text.event_generate("<<Copy>>")
        select_all = lambda: text.tag_add("sel", "1.0", "end-1c")
        if not self._editable():
            add(menu, "複製", copy, f"{key}C", selected)
            add(menu, "全選", select_all, f"{key}A")
            return menu
        add(menu, "復原", self.undo_typing, f"{key}Z")
        add(menu, "重做", self.redo_typing, f"{key}Y")
        menu.add_separator()
        add(menu, "剪下", lambda: text.event_generate("<<Cut>>"), f"{key}X", selected)
        add(menu, "複製", copy, f"{key}C", selected)
        add(menu, "貼上", lambda: text.event_generate("<<Paste>>"), f"{key}V")
        add(menu, "貼上並合併斷行", self.paste_joined, f"{key}Shift+V")
        add(menu, "刪除", lambda: self._replace("sel.first", "sel.last", ""), "Del", selected)
        add(menu, "全選", select_all, f"{key}A")
        menu.add_separator()
        m = sub("格式")
        add(m, "粗體", lambda: self.wrap("**"), f"{key}B")
        add(m, "斜體", lambda: self.wrap("*"), f"{key}I")
        add(m, "刪除線", lambda: self.wrap("~~"), f"{key}Shift+X")
        add(m, "行內程式碼", lambda: self.wrap("`"), f"{key}E")
        add(m, "清除格式", self.clear_format, f"{key}\\")
        m = sub("段落")
        for i, name in enumerate(("一般文字", "標題 1", "標題 2", "標題 3", "標題 4")):
            add(m, name, lambda i=i: self.set_style(i), f"{key}Alt+{i}")
        add(m, "引言", self.quote)
        add(m, "程式碼區塊", self.code_block)
        m = sub("清單")
        add(m, "項目符號", lambda: self.make_list(False), f"{key}Shift+8")
        add(m, "編號", lambda: self.make_list(True), f"{key}Shift+7")
        add(m, "核取清單", self.check_list)
        add(m, "增加縮排", lambda: self.indent(1), f"{key}]")
        add(m, "減少縮排", lambda: self.indent(-1), f"{key}[")
        m = sub("插入")
        add(m, "連結…", self.insert_link, f"{key}K")
        add(m, "表格", self.insert_table)
        add(m, "分隔線", self.insert_rule)
        add(m, "註解", self.insert_comment)
        m = sub("整理文字")
        for label, fn in (("合併斷行", mdtext.join_lines), ("刪除多餘空格", mdtext.squeeze_spaces),
                          ("標點轉全形", mdtext.fullwidth_punct)):
            add(m, label + ("" if selected else "（本行）"), lambda f=fn: self.tidy(f))
        if self._table_bounds():
            m = sub("表格")
            for label, op in (("上方插入列", "row_above"), ("下方插入列", "row_below"), ("刪除列", "row_delete"),
                              ("左側插入欄", "col_left"), ("右側插入欄", "col_right"), ("刪除欄", "col_delete"),
                              ("靠左對齊", "align_left"), ("置中對齊", "align_center"),
                              ("靠右對齊", "align_right"), ("整理格線", "tidy")):
                add(m, label, lambda o=op: self.table_op(o))
        if selected:
            word = text.get("sel.first", "sel.last")
            if "\n" not in word and word.strip():
                menu.add_separator()
                add(menu, "加入術語表…", lambda: self.add_term(word.strip()),
                    enabled=getattr(self.book, "kind", "book") == "book")
                add(menu, "全書取代此詞…", lambda: self.open_replace(word), f"{key}H")
                pair = self._pair_for(word.strip())
                add(menu, "在原文標示", lambda: self.highlight(*pair), enabled=bool(pair and self.marks))
        return menu

    def _pair_for(self, word: str):
        if re.fullmatch(r"\d+(\.\d+)?", word):
            return word, word
        return next(((en, zh) for en, zh in self.book.glossary().items() if zh == word), None) if self.book else None

    def paste_joined(self) -> None:
        if not self._editable():
            return
        try:
            clip = self.clipboard_get()
        except tk.TclError:
            return
        self._replace_selection(mdtext.join_lines(clip.replace("\r\n", "\n")))

    def tidy(self, fn) -> None:
        self._edit_lines(lambda lines: fn("\n".join(lines)).split("\n"))

    def code_block(self) -> None:
        self._edit_lines(lambda ls: ls[1:-1] if len(ls) > 1 and ls[0].startswith("```") and ls[-1] == "```"
                         else ["```", *ls, "```"])

    def check_list(self) -> None:
        def change(lines):
            off = all(re.match(r"\s*[-*+] \[[ xX]\] ", x) for x in lines)
            return [re.sub(r"^(\s*)(?:[-*+] (?:\[[ xX]\] )?|\d+\. )?", r"\1" if off else r"\1- [ ] ", x, count=1)
                    for x in lines]
        self._edit_lines(change)

    def _table_bounds(self):
        """游標在表格內時回傳 (起始行號, 結束行號)。"""
        row = int(self.text.index("insert").split(".")[0])
        is_row = lambda n: self.text.get(f"{n}.0", f"{n}.end").lstrip().startswith("|")
        if not is_row(row):
            return None
        first = last = row
        while first > 1 and is_row(first - 1):
            first -= 1
        while is_row(last + 1):
            last += 1
        return first, last

    def table_op(self, op: str) -> None:
        bounds = self._table_bounds()
        if not bounds or not self._editable():
            return
        first, last = bounds
        row, col = (int(v) for v in self.text.index("insert").split("."))
        line = self.text.get(f"{row}.0", f"{row}.end")
        column = max(0, len(re.findall(r"(?<!\\)\|", line[:col])) - 1)
        lines = self.text.get(f"{first}.0", f"{last}.end").split("\n")
        self._replace(f"{first}.0", f"{last}.end", "\n".join(mdtext.edit_table(lines, row - first, column, op)))
        self._highlight_md()

    def add_term(self, chinese: str, english: str = "") -> None:
        english = english or simpledialog.askstring("加入術語表", f"「{chinese}」的英文原詞：", parent=self)
        if not english or not english.strip() or self.locked():
            return
        path = self.book.folder / "glossary.json"
        terms = load_json(path, {})
        if path.exists() and not isinstance(terms, dict):
            messagebox.showerror("術語表", "術語表格式不符，未寫入。")
            return
        if path.exists() and not terms and path.stat().st_size > 2:
            messagebox.showerror("術語表", "術語表讀取失敗，為避免覆蓋未寫入。")
            return
        old = terms.get(english.strip())
        if old and old != chinese and not messagebox.askyesno("術語表", f"{english} 已指定為「{old}」，要改成「{chinese}」嗎？"):
            return
        terms[english.strip()] = chinese
        save_json(path, terms)
        self._highlight_md()
        self.render()
        self.hint_var.set(f"已加入術語：{english.strip()} → {chinese}（之後翻譯的頁面生效）")

    # ---------- 渲染預覽 ----------
    def view(self) -> tk.Text:
        return self.preview if self.previewing else self.text

    def toggle_preview(self) -> None:
        self.previewing = not self.previewing
        pos = (self.text if self.previewing else self.preview).yview()[0]
        if self.previewing:
            self.render_preview()
            self.preview.grid()
            self.text.grid_remove()
            self.text_scroll.configure(command=self.preview.yview)
            self.preview.focus_set()
        else:
            self.text.grid()
            self.preview.grid_remove()
            self.text_scroll.configure(command=self.text.yview)
            self.text.focus_set()
        self.preview_btn.configure(style="ToolOn.TButton" if self.previewing else "Tool.TButton")
        self._update_lock()
        self.update_idletasks()
        self.view().yview_moveto(pos)

    def render_preview(self) -> None:
        p, px = self.preview, self.font_px
        family = self.text_font.actual("family")
        fg = self.text.cget("fg")
        p.configure(state="normal", bg=self.text.cget("bg"), fg=fg)
        for child in p.winfo_children():
            child.destroy()
        p.delete("1.0", "end")

        def font(size=1.0, *style):
            return (family, -max(8, round(px * size)), *style)

        p.configure(font=font())
        for level, size in enumerate((1.8, 1.5, 1.25, 1.1), 1):
            p.tag_configure(f"h{level}", font=font(size, "bold"), spacing1=8, spacing3=4)
        p.tag_configure("bold", font=font(1.0, "bold"))
        p.tag_configure("italic", font=font(1.0, "italic"))
        p.tag_configure("strike", overstrike=True)
        p.tag_configure("link", underline=True, foreground="#3b82f6")
        p.tag_configure("code", font=("TkFixedFont", -px), background="#e4e4e7", foreground="#18181b")
        p.tag_configure("codeblock", font=("TkFixedFont", -px), lmargin1=16, lmargin2=16)
        p.tag_configure("quote", lmargin1=18, lmargin2=18, foreground="#6b7280")
        p.tag_configure("item", lmargin1=8, lmargin2=24)
        p.tag_configure("rule", foreground="#9ca3af")
        dark = self.app.dark_var.get()
        for kind, value, *rest in mdtext.blocks(self.text.get("1.0", "end-1c")):
            if kind == "image":
                self._preview_image(value, rest[0])
            elif kind == "line":
                for chunk, tags in value:
                    p.insert("end", chunk, tags)
                p.insert("end", "\n")
                continue
            table = tk.Frame(p, bg="#9ca3af")
            cols = max(len(r) for r in value)
            wrap = max(60, (p.winfo_width() - 40) // cols - 12)
            for i, row in enumerate(value):
                for j in range(cols):
                    cell, pictures = mdtext.cell_images(row[j] if j < len(row) else "")
                    label = tk.Label(table, text=cell, font=font(1.0, "bold") if i == 0 else font(),
                                     bg="#1f1f23" if dark else "#ffffff", fg=fg, wraplength=wrap,
                                     justify="left", anchor="w", padx=5, pady=2)
                    label.grid(row=i, column=j, sticky="nsew", padx=1, pady=1)
                    if pictures:
                        self._cell_image(label, cell, *pictures[0], wrap)
                    for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                        label.bind(seq, self._wheel_preview)
            p.window_create("end", window=table)
            p.insert("end", "\n")
        p.configure(state="disabled")

    # ---------- 預覽中的圖片 ----------
    def _preview_image(self, alt: str, src: str) -> None:
        p = self.preview
        real = mdtext.unfold_images(src, self.images)
        data = None
        if real.startswith("data:image/"):
            data = real.split(",", 1)[-1]
        elif real.lower().startswith(("http://", "https://")):
            data = self.image_cache.get(real)
            if data is None:
                self._image_button(real, alt)
                return
            if isinstance(data, str):
                p.insert("end", f"［圖片載入失敗：{data}］\n", "quote")
                return
        if data is None:
            p.insert("end", f"［圖片：{alt or src or '沒有來源'}］\n", "quote")
            return
        width = max(120, p.winfo_width() - 40)
        try:
            image = self.image_cache.get((real, width))
            if image is None:
                image = self.image_cache[(real, width)] = self._photo(data, width)
        except Exception as e:
            p.insert("end", f"［無法顯示圖片 {alt}：{e}］\n", "quote")
            return
        p.image_create("end", image=image)
        p.insert("end", "\n")

    def _photo(self, data, width: int) -> tk.PhotoImage:
        """data 是 base64 字串或 bytes。PNG／GIF 用 Tk 內建，其他格式需要 Pillow。"""
        raw = base64.b64decode(data) if isinstance(data, str) else data
        if raw[:8] != b"\x89PNG\r\n\x1a\n" and raw[:4] != b"GIF8":
            try:
                from PIL import Image
            except ImportError:
                raise RuntimeError("此格式需要 Pillow") from None
            picture = Image.open(io.BytesIO(raw))
            picture.thumbnail((width, 4000))
            out = io.BytesIO()
            picture.convert("RGBA").save(out, "PNG")
            raw = out.getvalue()
        image = tk.PhotoImage(data=base64.b64encode(raw))
        factor = -(-image.width() // width)  # 無條件進位的整數倍縮小
        return image.subsample(factor) if factor > 1 else image

    def _cell_image(self, label, text: str, alt: str, src: str, width: int) -> None:
        """表格裡的圖片（每格顯示第一張）：內嵌的直接顯示，網址的點一下才下載。"""
        real = mdtext.unfold_images(src, self.images)
        data = real.split(",", 1)[-1] if real.startswith("data:image/") else self.image_cache.get(real)
        if data is None and real.lower().startswith(("http://", "https://")):
            host = urllib.parse.urlsplit(real).netloc
            label.configure(text=f"{text}\n［點此載入圖片（{host}）］".strip(), cursor="hand2")
            label.bind("<Button-1>", lambda e: self.load_url_image(real))
            return
        try:
            if data is None or (isinstance(data, str) and real.startswith(("http://", "https://"))):
                raise RuntimeError(data or "沒有來源")
            image = self.image_cache.get((real, width))
            if image is None:
                image = self.image_cache[(real, width)] = self._photo(data, width)
            label.configure(image=image, compound="top")
        except Exception as e:
            label.configure(text=f"{text}\n［圖片 {alt}：{e}］".strip())

    def _image_button(self, url: str, alt: str) -> None:
        p = self.preview
        host = urllib.parse.urlsplit(url).netloc
        button = ttk.Button(p, text=f"載入圖片{'：' + alt[:20] if alt else ''}（{host}）")
        button.configure(command=lambda: self.load_url_image(url, button))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            button.bind(seq, self._wheel_preview)
        p.window_create("end", window=button)
        p.insert("end", "\n")

    def load_url_image(self, url: str, button=None) -> None:
        if button is not None:
            button.configure(text="下載中…", state="disabled")
        result: list = []

        def work():
            try:
                result.append(fetch_image(url))
            except Exception as e:
                result.append(str(e)[:80] or type(e).__name__)

        def poll():
            if not result:
                self.after(100, poll)
                return
            self.image_cache[url] = result[0]
            if self.previewing:
                pos = self.preview.yview()[0]
                self.render_preview()
                self.preview.yview_moveto(pos)

        threading.Thread(target=work, daemon=True).start()
        poll()

    def _wheel_preview(self, event) -> str:
        event.widget = self.preview
        return self._wheel(event)
