#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TRPG 規則書翻譯工具：圖形介面 (Tkinter，Python 內建，不需額外安裝 GUI 套件)

使用方式：
    1. 把本檔與 trpg_translate_v2.py 放在同一個資料夾
    2. 執行：python trpg_translate_gui.py
    3. 「新增 PDF」→在「API 金鑰」頁貼上並儲存 → 「開始翻譯」

翻譯引擎沿用 trpg_translate_v2.py，因此命令列版與圖形版共用同一份進度
（每頁一個快取檔），兩邊可以交替使用、隨時中斷續傳。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Dict, List, Optional, Tuple

# 打包成 exe 後，設定檔與 .env 放在 exe 旁邊（而不是暫存解壓目錄）
if getattr(sys, "frozen", False):
    if sys.platform == "darwin":
        # .app 套件內不可寫入（寫入會破壞簽章），設定與 .env 改放使用者資料夾
        APP_DIR = Path.home() / "Library" / "Application Support" / "TRPG_Translator"
        APP_DIR.mkdir(parents=True, exist_ok=True)
    else:
        APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))

try:
    import trpg as engine
    from trpg import settings as schema
except Exception as _e:  # 缺檔或缺套件時給出看得懂的訊息
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror(
        "無法載入翻譯引擎",
        f"{type(_e).__name__}: {_e}\n\n"
        "請確認 trpg 資料夾與本檔在同一個資料夾，並已安裝：\n"
        "pip install google-genai pypdf pydantic python-dotenv",
    )
    sys.exit(1)

try:  # 系統匣功能（選用）：pip install pystray pillow；macOS 不支援
    import pystray
    from PIL import Image, ImageDraw
    TRAY_AVAILABLE = sys.platform != "darwin"
except Exception:
    pystray = None
    TRAY_AVAILABLE = False

SETTINGS_FILE = APP_DIR / "gui_settings.json"
THINKING_CHOICES = schema.THINKING_CHOICES          # 這些固定清單的來源已搬到 trpg_settings.py（保留舊名稱方便引用）
IMAGE_MODE_CHOICES = schema.IMAGE_MODE_CHOICES
MODEL_CHOICES = schema.MODEL_CHOICES
DEFAULT_FALLBACKS = schema.DEFAULT_FALLBACKS
PROMPT_FILE = APP_DIR / engine.PROMPT_FILE_NAME   # 系統提示詞（獨立檔案，可在介面中檢視 / 編輯）
APP_VERSION = getattr(engine, "__version__", "2.6.0")
DARK = {  # 深色模式配色
    "bg": "#1f1f23", "fg": "#e8e8ea", "field": "#2b2b31", "btn": "#38383f", "hover": "#45454d",
    "border": "#4a4a52", "sel": "#2f5d8a", "dis": "#7a7a82", "hint": "#a0a0a8", "accent": "#3b82f6",
    "warn": "#fbbf24", "err": "#f87171",
}
LIGHT = {  # 淺色模式配色（與深色共用同一個 ttk 主題，元件尺寸一致，切換時版面不會跳動）
    "bg": "#f0f0f0", "fg": "#1a1a1a", "field": "#ffffff", "btn": "#e4e4e4", "hover": "#d6d6d6",
    "border": "#b5b5b5", "sel": "#0078d7", "dis": "#8c8c8c", "hint": "#666666", "accent": "#0078d7",
    "warn": "#b45309", "err": "#b91c1c",
}
LIST_H0 = 150    # PDF 清單的初始高度（像素）
LIST_MIN = 90    # 可縮到的最小高度
PAGE_TITLES = {"work": "翻譯作業", "prompt": "提示詞", "keys": "API 金鑰"}  # 「翻譯」頁的左側分類
ENV_FILE = APP_DIR / ".env"
try:
    from dotenv import load_dotenv

    load_dotenv(ENV_FILE)  # 明確讀取 APP_DIR 內的 .env
except ImportError:
    pass
STATUS_TEXT = {"complete": "完成", "partial": "部分完成", "stopped": "已停止", "error": "錯誤"}


# ============================================================
# 小工具
# ============================================================
def parse_keys(text: str) -> List[str]:
    seen, keys = set(), []
    for k in re.split(r"[,\s;]+", (text or "").strip()):
        if k and k not in seen:
            seen.add(k)
            keys.append(k)
    return keys


def save_keys_to_env(keys: List[str]) -> None:
    """把 GEMINI_API_KEYS 寫進 .env（保留其他設定行）。"""
    line = f'GEMINI_API_KEYS="{",".join(keys)}"'
    lines: List[str] = []
    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    for i, ln in enumerate(lines):
        if ln.strip().startswith("GEMINI_API_KEYS"):
            lines[i] = line
            break
    else:
        lines.append(line)
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def open_path(path: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception as e:
        messagebox.showerror("無法開啟", f"{path}\n\n{e}")


def fmt_dur(sec: float) -> str:
    sec = int(max(sec, 0))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h} 小時 {m} 分" if h else (f"{m} 分 {s} 秒" if m else f"{s} 秒")


def pdf_page_count(path: Path) -> Optional[int]:
    try:
        r = engine.PdfReader(str(path))
        if r.is_encrypted:
            try:
                r.decrypt("")
            except Exception:
                return None
        return len(r.pages)
    except Exception:
        return None


def count_pages(pages_dir: Path) -> int:
    try:
        return sum(1 for p in pages_dir.glob("*.json") if p.stem.isdigit())
    except OSError:
        return 0


def count_failed(failed_path: Path) -> int:
    try:
        return len(engine.load_json(failed_path, {}).get("pages", {}))
    except Exception:
        return 0


class Tooltip:
    """滑鼠停留一下才顯示的提示。使用獨立的小視窗，完全不佔用版面。
    text 可以是字串，或「回傳字串的函式」（內容會隨狀態變化）；colors 為回傳 {'bg','fg'} 的函式。"""

    def __init__(self, widget, text, colors=None, delay: int = 450):
        self.widget, self.text, self.colors, self.delay = widget, text, colors, delay
        self._after = None
        self._tip = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, event=None) -> None:
        self._cancel()
        self._after = self.widget.after(self.delay, self._show)

    def _cancel(self) -> None:
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except Exception:
                pass
            self._after = None

    def _show(self) -> None:
        self._after = None
        if self._tip is not None:
            return
        text = self.text() if callable(self.text) else self.text
        if not text:
            return
        c = (self.colors() if callable(self.colors) else None) or {"bg": "#ffffe1", "fg": "#000000"}
        x, y = self.widget.winfo_pointerx() + 14, self.widget.winfo_pointery() + 18
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        try:
            tip.attributes("-topmost", True)
        except Exception:
            pass
        tk.Label(tip, text=text, justify="left", background=c["bg"], foreground=c["fg"], relief="solid",
                 borderwidth=1, wraplength=400, padx=8, pady=5).pack()
        self._tip = tip

    def _hide(self, event=None) -> None:
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


class QueueLogHandler(logging.Handler):
    """把引擎的 log 轉送到 GUI 的佇列（執行緒安全）。"""

    def __init__(self, q: "queue.Queue"):
        super().__init__(logging.INFO)
        self.q = q
        self.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.q.put(("log", record.levelno, self.format(record)))
        except Exception:
            pass


# ============================================================
# 主視窗
# ============================================================
class DarkPopupMenu:
    """深色模式用的自繪右鍵選單。

    Windows 的原生選單會在外圍畫一圈淺色（白色）邊框，Tk 沒有任何選項可以改掉，
    所以深色模式改成自己畫：整個選單的每一個像素都用深色配色，只留 1 像素的深灰細框。
    介面和 tk.Menu 相同（add_command / add_separator / tk_popup / grab_release），可直接替換。
    """

    def __init__(self, root, colors, font=None):
        self.root, self.c, self.font = root, colors, font
        self.items: list = []   # (label, command, enabled)；None = 分隔線
        self.win = None
        self._bind_id = None

    def add_command(self, label: str, command=None, state: str = "normal", **_ignored) -> None:
        self.items.append((label, command, state != "disabled"))

    def add_separator(self) -> None:
        self.items.append(None)

    def grab_release(self) -> None:  # 與 tk.Menu 相容（自繪選單不需要）
        pass

    def tk_popup(self, x: int, y: int) -> None:
        self.close()
        c = self.c
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)  # 沒有標題列與系統邊框
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        outer = tk.Frame(win, bg=c["border"], padx=1, pady=1)  # 1 像素深灰細框（不再是白色）
        outer.pack()
        body = tk.Frame(outer, bg=c["field"])
        body.pack()
        for it in self.items:
            if it is None:
                tk.Frame(body, height=1, bg=c["border"]).pack(fill="x", padx=8, pady=4)
                continue
            label, command, enabled = it
            kw = {"font": self.font} if self.font else {}
            lb = tk.Label(body, text=label, anchor="w", padx=20, pady=6, bg=c["field"],
                          fg=c["fg"] if enabled else c["dis"], **kw)
            lb.pack(fill="x")
            if enabled:
                lb.bind("<Enter>", lambda e, w=lb: w.configure(bg=c["sel"], fg="#ffffff"))
                lb.bind("<Leave>", lambda e, w=lb: w.configure(bg=c["field"], fg=c["fg"]))
                lb.bind("<ButtonRelease-1>", lambda e, f=command: self._choose(f))
        win.update_idletasks()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        win.geometry(f"+{max(0, min(int(x), sw - w - 4))}+{max(0, min(int(y), sh - h - 4))}")  # 不超出螢幕
        win.deiconify()
        win.lift()
        win.bind("<Escape>", lambda e: self.close())
        win.bind("<FocusOut>", lambda e: win.after(80, self._close_if_unfocused))
        try:
            win.focus_force()
        except tk.TclError:
            pass
        self.win = win
        self._bind_id = self.root.bind("<Button-1>", lambda e: self.close(), add="+")  # 點視窗其他地方 → 關閉

    def _close_if_unfocused(self) -> None:
        try:
            if self.win is not None and self.win.focus_displayof() is None:
                self.close()
        except tk.TclError:
            self.win = None

    def _choose(self, command) -> None:
        self.close()
        if command:
            self.root.after(10, command)

    def close(self) -> None:
        win, self.win = self.win, None
        if self._bind_id is not None:
            try:
                self.root.unbind("<Button-1>", self._bind_id)
            except tk.TclError:
                pass
            self._bind_id = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title(f"TRPG_Translator [{APP_VERSION}]")
        root.geometry("1140x860")
        root.minsize(1040, 560)
        self._drag = None

        self.q: "queue.Queue" = queue.Queue()
        self.books: Dict[str, dict] = {}
        self.running = False          # 背景工作執行緒正在翻譯
        self.waiting = False          # 排程：等待開始時間中
        self.run_token = None         # 這一輪工作的識別物件（強制停止後，舊工作的事件會被忽略）
        self.km = None                # 目前工作使用的 KeyManager
        self.sched: Optional[dict] = None
        self.pending: Optional[dict] = None
        self.end_ts: Optional[float] = None
        self._end_signaled = False
        self.cur: Optional[dict] = None
        self.file_handler: Optional[logging.Handler] = None
        self.tray_icon = None
        self.page = "work"
        self.list_min = LIST_MIN      # PDF 清單的最小高度（版面建好後依右側按鈕高度重算）
        self._rb = None               # 清單框選狀態
        self._rb_frames: List[tk.Widget] = []
        self.log_buffer: List[Tuple[int, str]] = []   # 執行記錄的歷史（彈出視窗開啟時回放）
        self._log_win = None
        self._log_win_text = None
        self._idle_windows = 0       # 連續幾個排程時段沒有任何進展
        self._window_done0 = 0       # 本時段開始時的已完成頁數
        self._had_fatal = False
        self.keys: List[str] = parse_keys(os.environ.get("GEMINI_API_KEYS", ""))

        self._setup_style()
        self._init_vars()
        self._build_ui()
        self._add_tooltips()
        self._setup_logging()
        self.load_settings()
        self._apply_theme()
        self._update_key_label()

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<Unmap>", self._on_unmap)
        self.poll()
        self.refresh_stats()
        self._sched_tick()
        root.after(250, self._init_layout)

    # ---------- 樣式 ----------
        try:
            self._set_model_choices(engine.modellist.cached(APP_DIR))  # 上次查到的清單
            root.after(1500, lambda: self.refresh_models(silent=True))
        except Exception as e:  # 模型清單只影響選單內容
            engine.log.debug("模型清單初始化失敗：%s", e)

    def _setup_style(self) -> None:
        family = "Microsoft JhengHei UI" if sys.platform == "win32" else None
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont"):
            try:
                f = tkfont.nametofont(name)
                if family:
                    f.configure(family=family)
                f.configure(size=10)
            except tk.TclError:
                pass
        ui_family = family or ("PingFang TC" if sys.platform == "darwin" else "TkDefaultFont")
        self._ui_family = ui_family
        self.log_font = (ui_family, 9)
        self.style = ttk.Style()  # 實際外觀由 _apply_theme 設定（淺色與深色共用同一個主題）

    # ---------- 變數 ----------
    def _init_vars(self) -> None:
        # 翻譯設定的變數由 trpg_settings.SETTINGS 產生：self.sv[key]；舊名稱（如 self.timeout_var）也保留
        self.sv: Dict[str, tk.Variable] = {}
        for st in schema.gui_settings():
            init = schema.initial_var_value(st, engine.Config)
            var = tk.BooleanVar(value=init) if st.type == "bool" else tk.StringVar(value=init)
            self.sv[st.key] = var
            setattr(self, st.var_name, var)
        self.start_var = tk.StringVar(value="1")
        self.end_var = tk.StringVar(value="0")
        self.redo_var = tk.StringVar(value="")
        self.out_var = tk.StringVar(value="")
        self.key_var = tk.StringVar(value="")
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_text = tk.StringVar(value="尚未開始")
        self.status_var = tk.StringVar(value="就緒")
        # 排程
        self.sched_start_on = tk.BooleanVar(value=False)
        self.sched_start_h = tk.StringVar(value="23")
        self.sched_start_m = tk.StringVar(value="00")
        self.sched_end_on = tk.BooleanVar(value=False)
        self.sched_end_h = tk.StringVar(value="06")
        self.sched_end_m = tk.StringVar(value="00")
        self.sched_text = tk.StringVar(value="")
        # 自動切換模型
        # 視窗選項
        self.dark_var = tk.BooleanVar(value=False)
        self.tray_var = tk.BooleanVar(value=False)
        # 內容攔截

    # ---------- 介面 ----------
    def _build_setting_widgets(self, sf) -> None:
        """依 trpg_settings.SETTINGS 產生「翻譯設定」區的所有欄位。新增設定時不需要改這裡。"""
        self.sw: Dict[str, tk.Widget] = {}
        defaults = schema.config_defaults(engine.Config)
        for st in schema.gui_settings():
            if not st.ui:
                continue
            row, col = st.ui
            var = self.sv[st.key]
            if st.type == "bool":
                w = ttk.Checkbutton(sf, text=st.label, variable=var)
                w.grid(row=row, column=col, columnspan=st.ui_span or 4, sticky="w", pady=1)
            else:
                ttk.Label(sf, text=st.label).grid(row=row, column=col, sticky="e", padx=(0, 6), pady=3)
                if st.type in ("int", "float"):
                    kw = {"increment": st.ui_step} if st.ui_step else {}
                    w = ttk.Spinbox(sf, from_=st.ui_lo if st.ui_lo is not None else st.lo,
                                    to=st.ui_hi if st.ui_hi is not None else st.hi,
                                    textvariable=var, width=st.ui_width, **kw)
                elif st.type == "choice":
                    w = ttk.Combobox(sf, textvariable=var, width=st.ui_width,
                                     values=[label for label, _ in st.choices], state="readonly")
                elif st.suggestions:  # 可自由輸入，但提供下拉建議（例如模型名稱）；預設值排在最前面
                    first = defaults[st.cfg_field]
                    w = ttk.Combobox(sf, textvariable=var, width=st.ui_width,
                                     values=[first] + [m for m in st.suggestions if m != first])
                else:
                    w = ttk.Entry(sf, textvariable=var)
                w.grid(row=row, column=col + 1, columnspan=st.ui_span or 1, sticky="ew", padx=(0, 12), pady=3)
            self.sw[st.key] = w
            self.settings_widgets.append(w)

    def _build_ui(self) -> None:
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        # 版面：0 上方標籤頁｜1 進度（每頁都看得到）｜2 狀態列
        self.nb = ttk.Notebook(root)
        self.nb.grid(row=0, column=0, sticky="nsew", padx=6, pady=(6, 0))
        self.tab_translate, self.tab_terms, self.tab_proof, self.tab_review, self.tab_log = (
            ttk.Frame(self.nb) for _ in range(5))
        for tab, title in ((self.tab_translate, "翻譯"), (self.tab_terms, "術語庫"), (self.tab_proof, "自動校對"),
                           (self.tab_review, "預覽與修訂"), (self.tab_log, "執行記錄")):
            self.nb.add(tab, text=title)
        self.review = None  # 第一次切到「預覽與修訂」才建立
        self.proof = None  # 第一次切到「自動校對」才建立
        self.terms_panel = None
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab)

        # 「翻譯」頁：左側分類 + 右側內容
        self.tab_translate.columnconfigure(2, weight=1)
        self.tab_translate.rowconfigure(0, weight=1)
        side = ttk.Frame(self.tab_translate, padding=(4, 10))
        side.grid(row=0, column=0, sticky="ns")
        ttk.Separator(self.tab_translate, orient="vertical").grid(row=0, column=1, sticky="ns")
        self.pages: Dict[str, tk.Widget] = {}
        self.page_btns: Dict[str, tk.Widget] = {}
        for key, title in PAGE_TITLES.items():
            b = ttk.Button(side, text=title, width=13, style="Side.TButton",
                           command=lambda k=key: self.show_page(k))
            b.pack(fill="x", pady=2)
            page = ttk.Frame(self.tab_translate)
            page.grid(row=0, column=2, sticky="nsew")
            page.columnconfigure(0, weight=1)
            self.pages[key], self.page_btns[key] = page, b
        work = self.pages["work"]
        work.rowconfigure(0, weight=1)

        # --- ① PDF 清單 ---
        box = ttk.LabelFrame(work, text=" ① 要翻譯的 PDF ", padding=8)
        box.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10, 0))
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        box.grid_propagate(False)       # 高度跟著視窗伸縮，不被內容撐大
        box.configure(height=LIST_H0)
        self.list_frame = box
        cols = ("name", "total", "done", "failed", "status")
        self.tree = ttk.Treeview(box, columns=cols, show="headings", selectmode="extended", height=5)
        for c, text, w, anchor in (
            ("name", "檔名", 260, "w"), ("total", "總頁數", 80, "center"),
            ("done", "已完成", 100, "center"), ("failed", "失敗頁", 80, "center"),
            ("status", "狀態", 110, "center"),
        ):
            self.tree.heading(c, text=text)
            self.tree.column(c, width=w, anchor=anchor, stretch=(c == "name"))
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Double-1>", self._on_tree_double)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._update_progress())
        self.tree.bind("<ButtonPress-1>", self._tree_press, add="+")      # 點空白處取消選取 / 框選起點
        self.tree.bind("<B1-Motion>", self._tree_drag, add="+")           # 拖曳框選
        self.tree.bind("<ButtonRelease-1>", self._tree_release, add="+")
        for seq in (("<Button-2>", "<Button-3>", "<Control-Button-1>") if sys.platform == "darwin" else ("<Button-3>",)):
            self.tree.bind(seq, self._tree_context)                       # 右鍵選單
        box.bind("<Button-1>", self._box_click)                            # 點清單框的空白邊緣也取消選取

        btns = ttk.Frame(box)
        btns.grid(row=0, column=2, sticky="ns", padx=(10, 0))
        self.list_btns_frame = btns
        self.list_buttons = [
            ttk.Button(btns, text="新增 PDF…", command=self.on_add_files),
            ttk.Button(btns, text="新增資料夾…", command=self.on_add_folder),
            ttk.Button(btns, text="移除選取", command=self.on_remove),
        ]
        for b in self.list_buttons:
            b.pack(fill="x", pady=2)

        # --- ②③④⑤ 設定 ---
        mid = ttk.Frame(work)
        mid.grid(row=1, column=0, sticky="ew", padx=10, pady=4)
        mid.columnconfigure(0, weight=3)
        mid.columnconfigure(1, weight=2)

        sf = ttk.LabelFrame(mid, text=" ② 翻譯參數 ", padding=8)
        sf.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        sf.columnconfigure(1, weight=1)
        sf.columnconfigure(3, weight=1)
        self.settings_widgets: List[tk.Widget] = []

        self._build_setting_widgets(sf)  # 欄位由 trpg_settings.SETTINGS 自動產生（標籤、輸入框、位置、數值範圍）

        right = ttk.Frame(mid)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)

        rf = ttk.LabelFrame(right, text=" ③ 頁面範圍（僅限單一 PDF）", padding=8)
        rf.grid(row=0, column=0, sticky="ew")
        rf.columnconfigure(1, weight=1)
        self.range_widgets: List[tk.Widget] = []
        for r, (label, var) in enumerate((("起始頁", self.start_var),
                                          ("結束頁（0 = 到最後）", self.end_var),
                                          ("強制重翻（例：5,8-10）", self.redo_var))):
            ttk.Label(rf, text=label).grid(row=r, column=0, sticky="w", pady=3)
            e = ttk.Entry(rf, textvariable=var, width=14)
            e.grid(row=r, column=1, sticky="ew", padx=(8, 0), pady=3)
            self.range_widgets.append(e)

        of = ttk.LabelFrame(right, text=" ④ 輸出資料夾 ", padding=8)
        of.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        of.columnconfigure(0, weight=1)
        self.out_entry = ttk.Entry(of, textvariable=self.out_var, width=10)
        self.out_entry.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.out_browse = ttk.Button(of, text="瀏覽…", width=7, command=self.on_browse_out)
        self.out_browse.grid(row=1, column=0, sticky="e", pady=(6, 0))
        ttk.Button(of, text="開啟資料夾", width=10, command=self.on_open_out).grid(row=1, column=1, padx=(6, 0), pady=(6, 0))

        sc = ttk.LabelFrame(right, text=" ⑤ 排程（選用） ", padding=8)
        sc.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.sched_widgets: List[tk.Widget] = []
        for r, (on_var, text, hv, mv) in enumerate((
            (self.sched_start_on, "開始時間", self.sched_start_h, self.sched_start_m),
            (self.sched_end_on, "結束時間", self.sched_end_h, self.sched_end_m),
        )):
            cb = ttk.Checkbutton(sc, text=text, variable=on_var)
            cb.grid(row=r, column=0, sticky="w", pady=2)
            hs = ttk.Spinbox(sc, from_=0, to=23, wrap=True, width=3, format="%02.0f", textvariable=hv)
            ms = ttk.Spinbox(sc, from_=0, to=59, wrap=True, width=3, format="%02.0f", textvariable=mv)
            hs.grid(row=r, column=1, padx=(10, 0))
            ttk.Label(sc, text=":").grid(row=r, column=2, padx=2)
            ms.grid(row=r, column=3)
            self.settings_widgets += [cb, hs, ms]
            self.sched_widgets += [cb, hs, ms]

        # --- 操作列 ---
        bar = ttk.Frame(work)
        bar.grid(row=2, column=0, sticky="ew", padx=10, pady=6)
        self.start_btn = ttk.Button(bar, text="▶ 開始翻譯", style="Start.TButton", command=self.on_start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(bar, text="■ 停止", command=self.on_stop, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        self.force_btn = ttk.Button(bar, text="強制停止", style="Danger.TButton",
                                    command=self.on_force_stop, state="disabled")
        self.force_btn.pack(side="left")
        self.merge_btn = ttk.Button(bar, text="重組 Markdown", command=self.on_merge)
        self.merge_btn.pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="更新模型清單", command=self.refresh_models).pack(side="left", padx=(8, 0))
        ttk.Label(bar, textvariable=self.key_var).pack(side="right", padx=10)

        # --- 進度 ---
        pf = ttk.Frame(root)
        pf.grid(row=1, column=0, sticky="ew", padx=10, pady=(6, 6))
        pf.columnconfigure(0, weight=1)
        ttk.Progressbar(pf, variable=self.progress_var, maximum=100).grid(row=0, column=0, sticky="ew")
        ttk.Label(pf, textvariable=self.progress_text).grid(row=1, column=0, sticky="w", pady=(4, 0))

        self._build_prompt_page(self.pages["prompt"])
        self._build_keys_page(self.pages["keys"])

        # --- 執行記錄頁 ---
        lf = ttk.Frame(self.tab_log, padding=8)
        lf.pack(fill="both", expand=True)
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(1, weight=1)
        self.log_popout_btn = ttk.Button(lf, text="彈出視窗", width=9, command=self.on_popout_log)
        self.log_popout_btn.grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.log_text = ScrolledText(lf, height=8, state="disabled", wrap="word", font=self.log_font)
        self.log_text.grid(row=1, column=0, sticky="nsew")
        self.log_text.tag_configure("warn", foreground="#b45309")
        self.log_text.tag_configure("error", foreground="#b91c1c")
        self.show_page("work")

        foot = ttk.Frame(root)
        foot.grid(row=2, column=0, sticky="ew")
        foot.columnconfigure(0, weight=1)
        ttk.Label(foot, textvariable=self.status_var, relief="sunken", anchor="w", padding=(6, 2)).grid(
            row=0, column=0, sticky="ew")
        self.tray_cb = ttk.Checkbutton(foot, text="最小化時縮到系統匣", variable=self.tray_var,
                                       command=self._on_tray_toggle)
        self.tray_cb.grid(row=0, column=1, padx=(10, 6))
        if sys.platform == "darwin":  # macOS 不支援縮到系統匣，請用 Dock 縮小視窗
            self.tray_cb.grid_remove()
        self.theme_btn = ttk.Button(foot, text="☾", width=3, style="Icon.TButton", command=self.on_toggle_theme)
        self.theme_btn.grid(row=0, column=2, padx=(0, 6), pady=2)

    def _init_layout(self) -> None:
        """依實際內容決定視窗大小與最小尺寸；PDF 清單的最小高度必須能完整顯示右側按鈕。"""
        try:
            self.root.update_idletasks()
            btn_h = int(self.list_btns_frame.winfo_reqheight())
            self.list_min = max(LIST_MIN, btn_h + 44)  # 44 = 框線、標題與內距
            self.list_frame.configure(height=max(LIST_H0, self.list_min))
            self.pages["work"].rowconfigure(0, minsize=self.list_min + 10)  # +10 = 清單上方的留白
            self.root.update_idletasks()
            req_w, req_h = int(self.root.winfo_reqwidth()), int(self.root.winfo_reqheight())
            screen_h = int(self.root.winfo_screenheight()) - 90
            min_h = req_h - max(LIST_H0, self.list_min) + self.list_min
            screen_w = int(self.root.winfo_screenwidth()) - 20
            self.root.minsize(min(1040, screen_w), min(min_h, screen_h))
            self.root.geometry(f"{min(max(1140, req_w), screen_w)}x{min(req_h + 80, screen_h)}")
        except tk.TclError:
            pass

    def _on_tab(self, _event=None) -> None:
        self._hide_keys()
        current = str(self.nb.select())
        if current == str(self.tab_terms):
            if self.review is not None:
                self.review.flush()
            if self.terms_panel is None:
                from trpg import glossary_ui
                self.app_dir = APP_DIR
                self.terms_panel = glossary_ui.GlossaryPanel(self.tab_terms, self)
                self.terms_panel.pack(fill="both", expand=True)
            self.terms_panel.on_show()
            return
        if current == str(self.tab_proof):
            if self.proof is None:
                from trpg import proofread_ui
                self.app_dir = APP_DIR
                self.proof = proofread_ui.ProofPanel(self.tab_proof, self)
                self.proof.pack(fill="both", expand=True)
            if self.review is not None:
                self.review.flush()
            self.proof.on_show()
            return
        on_review = current == str(self.tab_review)
        if self.review is None and on_review:
            self._make_review()
            self.review.hint_var.set("載入中…")
            self.review.after(30, self.review.on_show)  # 先讓畫面出現，再讀資料
        elif self.review is not None:
            if on_review:
                self.review.on_show()
            else:
                self.review.flush()

    # ---------- 模型清單 ----------
    def refresh_models(self, silent: bool = False) -> None:
        """在背景向 Gemini 查詢可用模型並更新選單；不會自動換掉目前選的模型。"""
        keys = list(self.keys)
        if not keys:
            if not silent:
                messagebox.showinfo("更新模型清單", "請先在「API 金鑰」頁設定金鑰。")
            return
        result: dict = {}

        def work():
            from google import genai
            for key in keys:
                try:
                    result["models"] = engine.modellist.fetch(genai.Client(api_key=key))
                    return
                except Exception as e:
                    result["error"] = str(e)[:200]
            result.setdefault("models", [])

        thread = threading.Thread(target=work, daemon=True)
        thread.start()

        def poll():
            if thread.is_alive():
                self.root.after(200, poll)
                return
            models = result.get("models") or []
            if not models:
                if not silent:
                    messagebox.showwarning("更新模型清單", "查不到模型清單，沿用原本的選單。\n" + result.get("error", ""))
                return
            new = engine.modellist.update_cache(APP_DIR, models, MODEL_CHOICES)
            self._set_model_choices(models)
            note = f"新模型：{', '.join(new[:3])}" if new else f"模型清單已更新（{len(models)} 個）"
            if new or not silent:
                self.status_var.set(note)
                engine.log.info("🆕 %s", note)

        self.root.after(200, poll)

    def _set_model_choices(self, fetched) -> None:
        values = engine.modellist.merged(MODEL_CHOICES, fetched, self.model_var.get().strip())
        first = engine.Config.model
        if first in values:
            values = [first] + [m for m in values if m != first]
        self.sw["model"].configure(values=values)

    def _make_review(self) -> None:
        from trpg import review_ui
        self.app_dir = APP_DIR
        self.review = review_ui.ReviewPanel(self.tab_review, self)
        self.review.pack(fill="both", expand=True)

    def open_in_review(self, folder: Path, page: int) -> None:
        """從校對結果跳到「預覽與修訂」的某一頁。"""
        if self.review is None:
            self._make_review()
        review = self.review
        if not review.flush():
            return
        if not (review.kind() == "book" and review.book.folder == folder):
            if review.pdfium is None:
                from trpg import pdfview
                review.pdfium = pdfview.load(self.app_dir)
                review._show_download()
            review.open_book(folder)
        self.nb.select(self.tab_review)
        review.load_page(page)

    # ---------- 左側分類 ----------
    def show_page(self, key: str) -> None:
        if key != "keys":
            self._hide_keys()
        if key == "prompt" and not self._prompt_dirty():
            self._prompt_load()  # 沒有未儲存的修改時，重新讀檔（可能在外部改過）
        self.page = key
        self.pages[key].tkraise()
        for k, b in self.page_btns.items():
            b.configure(style="SideOn.TButton" if k == key else "Side.TButton")

    def _mark_page(self, key: str, dirty: bool) -> None:
        self.page_btns[key].configure(text=PAGE_TITLES[key] + ("（未儲存）" if dirty else ""))

    def _setup_logging(self) -> None:
        engine.log.setLevel(logging.DEBUG)
        engine.log.addHandler(QueueLogHandler(self.q))

    # ---------- 設定存取 ----------
    def load_settings(self) -> None:
        data = engine.load_json(SETTINGS_FILE, {})
        for key, val in schema.load_persist(data).items():  # 翻譯設定：由設定宣告處理（含舊值過濾、下拉選單代碼轉換）
            self.sv[key].set(val)
        for k, var in (("out", self.out_var),
                       ("sched_start_h", self.sched_start_h), ("sched_start_m", self.sched_start_m),
                       ("sched_end_h", self.sched_end_h), ("sched_end_m", self.sched_end_m)):
            if k in data:
                var.set(str(data[k]))
        for k, var in (("sched_start_on", self.sched_start_on), ("sched_end_on", self.sched_end_on),
                       ("dark", self.dark_var), ("tray", self.tray_var)):
            if k in data:
                var.set(bool(data[k]))
        for p in data.get("pdfs", []):
            if Path(p).is_file():
                self.add_pdf(Path(p), quiet=True)

    def save_settings(self) -> None:
        data = schema.dump_persist({k: v.get() for k, v in self.sv.items()})  # 翻譯設定：由設定宣告處理
        data.update({
            "out": self.out_var.get(),
            "sched_start_on": self.sched_start_on.get(), "sched_start_h": self.sched_start_h.get(),
            "sched_start_m": self.sched_start_m.get(), "sched_end_on": self.sched_end_on.get(),
            "sched_end_h": self.sched_end_h.get(), "sched_end_m": self.sched_end_m.get(),
            "dark": self.dark_var.get(), "tray": self.tray_var.get(),
            "pdfs": [str(b["path"]) for b in self.books.values()],
        })
        try:
            engine.save_json(SETTINGS_FILE, data)
        except Exception:
            pass

    # ---------- PDF 清單 ----------
    def out_root(self, pdf: Path) -> Path:
        v = self.out_var.get().strip()
        return Path(v) if v else pdf.parent

    def add_pdf(self, path: Path, quiet: bool = False) -> None:
        path = path.resolve()
        if any(b["path"] == path for b in self.books.values()):
            return
        total = pdf_page_count(path)
        if total is None and not quiet:
            messagebox.showwarning("讀取失敗", f"無法讀取頁數（可能已加密或損毀）：\n{path.name}\n仍會加入清單，翻譯時再嘗試解鎖。")
        if not self.out_var.get().strip():
            self.out_var.set(str(path.parent))
        iid = self.tree.insert("", "end", values=(path.name, total or "?", "-", "-", "待處理"))
        self.books[iid] = {"path": path, "name": engine.safe_name(path.stem), "total": total, "done": 0, "failed": 0, "status": "待處理"}

    def on_add_files(self) -> None:
        files = filedialog.askopenfilenames(title="選擇 PDF", filetypes=[("PDF 檔案", "*.pdf"), ("所有檔案", "*.*")])
        for f in files:
            self.add_pdf(Path(f))
        self.refresh_stats(once=True)

    def on_add_folder(self) -> None:
        d = filedialog.askdirectory(title="選擇含有 PDF 的資料夾")
        if not d:
            return
        pdfs = sorted(Path(d).glob("*.pdf"))
        if not pdfs:
            messagebox.showinfo("沒有找到 PDF", "這個資料夾裡沒有 .pdf 檔案。")
            return
        for p in pdfs:
            self.add_pdf(p)
        self.refresh_stats(once=True)

    def on_remove(self) -> None:
        if self.running or self.waiting:
            messagebox.showinfo("進行中", "翻譯進行中（或排程等待中），請先停止再移除。")
            return
        for iid in self.tree.selection():
            self.tree.delete(iid)
            self.books.pop(iid, None)

    def on_browse_out(self) -> None:
        d = filedialog.askdirectory(title="選擇輸出資料夾")
        if d:
            self.out_var.set(d)

    def selected_or_all(self) -> List[str]:
        sel = [i for i in self.tree.selection() if i in self.books]
        return sel or list(self.books.keys())

    def _on_tree_double(self, event) -> None:
        """雙擊某一列 → 開啟譯文（沒有譯文就開啟資料夾）；雙擊空白處不做事。"""
        if self.tree.identify_row(event.y):
            self.on_open_result()

    def on_open_result(self) -> None:
        sel = self._selected_ids()
        if not sel:
            return
        b = self.books[sel[0]]
        md = self._translation_path(b)
        folder = self._book_folder(b)
        open_path(md if md.exists() else folder if folder.exists() else folder.parent)

    # ---------- PDF 清單：取消選取、框選、右鍵選單 ----------
    RB_THRESHOLD = 4  # 滑鼠移動超過幾像素才算開始框選

    def _selected_ids(self) -> List[str]:
        return [i for i in self.tree.selection() if i in self.books]

    def _book_folder(self, b: dict) -> Path:
        return self.out_root(b["path"]) / b["name"]

    def _translation_path(self, b: dict) -> Path:
        return self._book_folder(b) / f"{b['name']}_翻譯.md"

    def _original_path(self, b: dict) -> Optional[Path]:
        """原始 PDF：優先用清單中的路徑；若已被搬進輸出資料夾，就找搬過去的那份。"""
        if b["path"].exists():
            return b["path"]
        moved = self._book_folder(b) / b["path"].name
        return moved if moved.exists() else None

    def _tree_press(self, event) -> None:
        tree = self.tree
        region = tree.identify_region(event.x, event.y)
        if region in ("heading", "separator"):
            self._rb = None
            return
        row = tree.identify_row(event.y)
        additive = bool(event.state & 0x5)  # Shift 或 Control
        self._rb = {"x0": event.x, "y0": event.y, "active": False,
                    "additive": additive, "base": set(tree.selection()) if additive else set()}
        if not row and not additive:  # 點在空白處 → 取消選取（之後按「開始翻譯」會處理清單內全部 PDF）
            tree.selection_set(())

    def _tree_drag(self, event):
        rb = self._rb
        if not rb:
            return None
        if not rb["active"]:
            if abs(event.x - rb["x0"]) < self.RB_THRESHOLD and abs(event.y - rb["y0"]) < self.RB_THRESHOLD:
                return None
            rb["active"] = True
        tree = self.tree
        w, h = int(tree.winfo_width()), int(tree.winfo_height())
        x1, y1 = min(max(event.x, 0), w), min(max(event.y, 0), h)
        left, right = sorted((rb["x0"], x1))
        top, bottom = sorted((rb["y0"], y1))
        hit = set()
        for iid in tree.get_children(""):
            bb = tree.bbox(iid)
            if not bb:
                continue
            bx, by, bw, bh = bb
            if by < bottom and by + bh > top and bx < right and bx + bw > left:
                hit.add(iid)
        chosen = (hit | rb["base"]) if rb["additive"] else hit
        tree.selection_set(tuple(i for i in tree.get_children("") if i in chosen))
        self._rb_draw(left, top, right, bottom)
        return "break"  # 擋掉預設的拖曳行為

    def _rb_draw(self, left: int, top: int, right: int, bottom: int) -> None:
        """用四條細線畫出框選的矩形（Treeview 本身不支援畫框）。"""
        if not self._rb_frames:
            color = (DARK if self.dark_var.get() else LIGHT)["accent"]
            self._rb_frames = [tk.Frame(self.tree, bg=color) for _ in range(4)]
        w, h = max(right - left, 1), max(bottom - top, 1)
        geo = [(left, top, w, 1), (left, max(bottom - 1, top), w, 1),
               (left, top, 1, h), (max(right - 1, left), top, 1, h)]
        for fr, (x, y, ww, hh) in zip(self._rb_frames, geo):
            fr.place(x=x, y=y, width=ww, height=hh)
            fr.lift()

    def _tree_release(self, event) -> None:
        for fr in self._rb_frames:
            fr.place_forget()
        self._rb = None

    def _box_click(self, event) -> None:
        if event.widget is self.list_frame:  # 點到清單外框的空白邊緣
            self.tree.selection_set(())

    def _tree_context(self, event) -> None:
        tree = self.tree
        row = tree.identify_row(event.y)
        if not row or row not in self.books:
            return
        if row not in tree.selection():
            tree.selection_set((row,))
        menu = self._build_context_menu()
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _build_context_menu(self):
        sel = self._selected_ids()
        n = len(sel)
        suffix = f"（{n} 個）" if n > 1 else ""
        busy = self.running or self.waiting
        has_md = any(self._translation_path(self.books[i]).exists() for i in sel)
        dark = bool(self.dark_var.get())
        # 深色模式（Windows / Linux）用自繪選單，才能去掉原生選單的白色外框；macOS 的原生選單本來就會跟著系統深色
        m = DarkPopupMenu(self.root, DARK, self.log_font) if (dark and sys.platform != "darwin") \
            else tk.Menu(self.root, tearoff=0)
        m.add_command(label="開啟原文" + suffix, command=self.open_selected_original)
        m.add_command(label="開啟譯文" + suffix, command=self.open_selected_translation,
                      state="normal" if has_md else "disabled")
        m.add_command(label="開啟資料夾" + suffix, command=self.open_selected_folder)
        m.add_separator()
        m.add_command(label="從列表移除" + suffix, command=self.on_remove, state="disabled" if busy else "normal")
        if dark and not isinstance(m, DarkPopupMenu):
            try:
                m.configure(bg=DARK["field"], fg=DARK["fg"], activebackground=DARK["sel"], activeforeground="#ffffff")
            except tk.TclError:
                pass
        return m

    def _confirm_many(self, n: int, what: str) -> bool:
        return n <= 5 or messagebox.askyesno("一次開啟多個", f"要同時開啟 {n} 個{what}嗎？")

    def open_selected_original(self) -> None:
        sel = self._selected_ids()
        paths, missing = [], []
        for i in sel:
            b = self.books[i]
            pth = self._original_path(b)
            (paths if pth else missing).append(pth or b["path"])
        if missing:
            messagebox.showinfo("找不到原文", "找不到下列 PDF（可能已被移動或刪除）：\n" + "\n".join(str(m) for m in missing))
        if paths and self._confirm_many(len(paths), "原文 PDF"):
            for pth in paths:
                open_path(pth)

    def open_selected_translation(self) -> None:
        sel = self._selected_ids()
        found, missing = [], []
        for i in sel:
            b = self.books[i]
            md = self._translation_path(b)
            (found if md.exists() else missing).append(md if md.exists() else b["name"])
        if missing:
            messagebox.showinfo("尚未產生譯文", "下列項目還沒有譯文（翻譯後才會產生）：\n" + "\n".join(str(m) for m in missing))
        if found and self._confirm_many(len(found), "譯文"):
            for md in found:
                open_path(md)

    def open_selected_folder(self) -> None:
        folders: List[Path] = []
        for i in self._selected_ids():
            b = self.books[i]
            f = self._book_folder(b)
            target = f if f.exists() else f.parent if f.parent.exists() else b["path"].parent
            if target not in folders:
                folders.append(target)
        if folders and self._confirm_many(len(folders), "資料夾"):
            for f in folders:
                open_path(f)

    # ---------- Key 管理 ----------
    def _build_keys_page(self, page) -> None:
        page.configure(padding=12)
        page.rowconfigure(1, weight=1)
        self._key_draft: Optional[str] = None   # 尚未儲存的內容
        self._key_shown = False
        ttk.Label(page, text="每行一把 Gemini API Key（也可用逗號分隔）。多把 Key 會在額度用完時自動輪替。").grid(
            row=0, column=0, sticky="w", pady=(0, 6))
        self.key_text = tk.Text(page, width=64, height=12, font=self.log_font)
        self.key_text.grid(row=1, column=0, sticky="nsew")
        self.key_text.bind("<<Modified>>", self._keys_modified)
        self.save_env_var = tk.BooleanVar(value=True)
        env_cb = ttk.Checkbutton(page, text=f"同時儲存到 {ENV_FILE.name}（下次啟動自動載入；金鑰只存在本機）",
                                 variable=self.save_env_var)
        env_cb.grid(row=2, column=0, sticky="w", pady=6)
        row = ttk.Frame(page)
        row.grid(row=3, column=0, sticky="ew")
        self.key_show_btn = ttk.Button(row, text="顯示並編輯", command=self.on_toggle_keys)
        self.key_show_btn.pack(side="left")
        self.key_save_btn = ttk.Button(row, text="儲存", command=self.save_keys)
        self.key_save_btn.pack(side="right")
        self.key_revert_btn = ttk.Button(row, text="放棄修改", command=self.revert_keys)
        self.key_revert_btn.pack(side="right", padx=6)
        self.key_widgets = [env_cb, self.key_show_btn, self.key_save_btn, self.key_revert_btn]
        self._render_keys()

    @staticmethod
    def _mask_key(k: str) -> str:
        return k[:4] + "•" * 12 + k[-4:] if len(k) > 8 else "•" * len(k)

    def _render_keys(self) -> None:
        draft = self._key_draft
        keys = self.keys if draft is None else parse_keys(draft)
        body = ("\n".join(self.keys) if draft is None else draft) if self._key_shown \
            else "\n".join(self._mask_key(k) for k in keys)
        self.key_text.configure(state="normal")
        self.key_text.delete("1.0", "end")
        self.key_text.insert("1.0", body)
        self.key_text.edit_modified(False)
        self.key_text.configure(state="normal" if self._key_shown else "disabled")
        self.key_show_btn.configure(text="隱藏" if self._key_shown else "顯示並編輯")
        self._mark_page("keys", draft is not None)

    def _keys_modified(self, _event=None) -> None:
        if not self.key_text.edit_modified():
            return
        self.key_text.edit_modified(False)
        if self._key_shown:
            body = self.key_text.get("1.0", "end-1c")
            self._key_draft = None if body == "\n".join(self.keys) else body
            self._mark_page("keys", self._key_draft is not None)

    def _hide_keys(self) -> None:
        if getattr(self, "_key_shown", False):
            self._key_shown = False
            self._render_keys()

    def on_toggle_keys(self) -> None:
        if self.running or self.waiting:
            return
        self._key_shown = not self._key_shown
        self._render_keys()

    def revert_keys(self) -> None:
        self._key_draft = None
        self._render_keys()

    def save_keys(self) -> bool:
        if self.running or self.waiting:
            messagebox.showinfo("進行中", "翻譯進行中（或排程等待中），請先停止再修改 Key。")
            return False
        if self._key_draft is not None:
            self.keys = parse_keys(self._key_draft)
        os.environ["GEMINI_API_KEYS"] = ",".join(self.keys)
        if self.save_env_var.get():
            try:
                save_keys_to_env(self.keys)
            except Exception as e:
                messagebox.showerror("儲存失敗", str(e))
                return False
        self._key_draft = None
        self._render_keys()
        self._update_key_label()
        return True

    def _update_key_label(self) -> None:
        n = len(self.keys)
        if n == 0:
            self.key_var.set("API Key：尚未設定")
            return
        model = self.model_var.get().strip() or engine.Config.model
        raw = engine.load_json(self._status_path(), {})
        now = time.time()

        def until_of(kid: str, m: str) -> float:
            vals = []
            for key in (f"{kid}|*", f"{kid}|{m}"):
                try:
                    vals.append(float(raw.get(key, 0) or 0))
                except (TypeError, ValueError):
                    vals.append(0.0)
            return max(vals)

        kids = [hashlib.sha256(k.encode()).hexdigest()[:8] for k in self.keys]
        untils = [until_of(kid, model) for kid in kids]
        ready = sum(1 for u in untils if u <= now)
        text = f"API Key：{model} 可用 {ready} / 共 {n} 把"
        if ready == 0:
            soon = min(untils)
            text += f"（最快 {time.strftime('%H:%M', time.localtime(soon))} 恢復）"
            if self.auto_var.get():  # 開了自動切換：看看備援模型是否還有可用的 Key
                for m in [x for x in re.split(r"[,;\s]+", self.fallback_var.get()) if x]:
                    if any(until_of(kid, m) <= now for kid in kids):
                        text += f"，可改用 {m}"
                        break
        self.key_var.set(text)

    # ---------- 深色模式 ----------
    def _configure_custom_styles(self, dark: bool) -> None:
        c = DARK if dark else LIGHT
        style = self.style
        style.configure("Treeview", rowheight=26)
        style.configure("Start.TButton", font=(self._ui_family, 11, "bold"), padding=(14, 6))
        style.configure("Icon.TButton", font=(self._ui_family, 12), padding=(2, 0))
        style.configure("Hint.TLabel", foreground=c["hint"])
        style.configure("Danger.TButton", foreground=c["err"])

    def _apply_theme(self) -> None:
        dark = bool(self.dark_var.get())
        c = DARK if dark else LIGHT
        style, root = self.style, self.root
        # 淺色與深色使用「同一個」主題（clam）：所有元件的尺寸、邊距完全相同，只換顏色，
        # 所以切換時版面不會位移。
        style.theme_use("clam")
        style.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["field"],
                        bordercolor=c["border"], lightcolor=c["bg"], darkcolor=c["bg"],
                        troughcolor=c["field"], insertcolor=c["fg"],
                        selectbackground=c["sel"], selectforeground="#ffffff")
        style.map(".", foreground=[("disabled", c["dis"])])
        style.configure("TButton", background=c["btn"], foreground=c["fg"], bordercolor=c["border"],
                        focuscolor=c["btn"], padding=(8, 3))
        style.map("TButton", background=[("active", c["hover"]), ("disabled", c["bg"])],
                  foreground=[("disabled", c["dis"])])
        style.configure("TEntry", fieldbackground=c["field"], foreground=c["fg"], insertcolor=c["fg"])
        style.map("TEntry", fieldbackground=[("disabled", c["bg"])], foreground=[("disabled", c["dis"])])
        for w in ("TCombobox", "TSpinbox"):
            style.configure(w, fieldbackground=c["field"], background=c["btn"], foreground=c["fg"],
                            arrowcolor=c["fg"], insertcolor=c["fg"],
                            selectbackground=c["sel"], selectforeground="#ffffff")
            style.map(w, fieldbackground=[("readonly", c["field"]), ("disabled", c["bg"])],
                      foreground=[("disabled", c["dis"])], arrowcolor=[("disabled", c["dis"])])
        style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"],
                        indicatorbackground=c["field"], indicatorforeground=c["fg"],
                        upperbordercolor=c["border"], lowerbordercolor=c["border"])
        style.map("TCheckbutton", background=[("active", c["bg"])],
                  indicatorbackground=[("selected", c["accent"]), ("disabled", c["bg"])])
        style.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
        style.configure("TLabelframe.Label", background=c["bg"], foreground=c["fg"])
        style.configure("Treeview", background=c["field"], fieldbackground=c["field"],
                        foreground=c["fg"], bordercolor=c["border"])
        style.map("Treeview", background=[("selected", c["sel"])], foreground=[("selected", "#ffffff")])
        style.configure("Treeview.Heading", background=c["btn"], foreground=c["fg"], bordercolor=c["border"])
        style.map("Treeview.Heading", background=[("active", c["hover"])])
        style.configure("TProgressbar", background=c["accent"], troughcolor=c["field"], bordercolor=c["border"])
        style.configure("Vertical.TScrollbar", background=c["btn"], troughcolor=c["field"],
                        arrowcolor=c["fg"], bordercolor=c["border"])
        style.map("Vertical.TScrollbar", background=[("active", c["hover"])])
        root.option_add("*TCombobox*Listbox.background", c["field"])
        root.option_add("*TCombobox*Listbox.foreground", c["fg"])
        root.option_add("*TCombobox*Listbox.selectBackground", c["sel"])
        root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        self._configure_custom_styles(dark)
        root.configure(bg=c["bg"])
        self.log_text.configure(bg=c["field"], fg=c["fg"], insertbackground=c["fg"])
        self.log_text.tag_configure("warn", foreground=c["warn"])
        self.log_text.tag_configure("error", foreground=c["err"])
        if self._log_win_text is not None:  # 彈出的記錄視窗也跟著換色
            try:
                self._log_win.configure(bg=c["bg"])
                self._style_log_widget(self._log_win_text)
            except tk.TclError:
                self._log_win = self._log_win_text = None
        if getattr(self, "review", None) is not None:
            self.review.apply_theme()
        if getattr(self, "terms_panel", None) is not None:
            self.terms_panel.apply_theme()
        if getattr(self, "proof", None) is not None:
            self.proof.apply_theme()
        for t in (self.prompt_text, self.key_text):
            t.configure(bg=c["field"], fg=c["fg"], insertbackground=c["fg"])
        style.configure("TNotebook", background=c["bg"], bordercolor=c["border"])
        style.configure("TNotebook.Tab", background=c["btn"], foreground=c["fg"], padding=(14, 5),
                        bordercolor=c["border"])
        style.map("TNotebook.Tab", background=[("selected", c["bg"]), ("active", c["hover"])])
        style.map("TNotebook.Tab", padding=[("selected", (14, 5))])  # clam 主題選取時會改內距，固定成同一尺寸
        style.configure("Side.TButton", anchor="w", background=c["bg"], bordercolor=c["bg"],
                        lightcolor=c["bg"], darkcolor=c["bg"])
        style.configure("SideOn.TButton", anchor="w", background=c["sel"], foreground="#ffffff",
                        bordercolor=c["sel"], lightcolor=c["sel"], darkcolor=c["sel"])
        style.map("SideOn.TButton", background=[("active", c["sel"])])
        self.theme_btn.configure(text="☀" if dark else "☾")  # 深色模式顯示太陽（點了切回淺色），淺色顯示月亮
        self._set_titlebar_dark(dark)

    def _set_titlebar_dark(self, dark: bool) -> None:
        """Windows 10/11：讓視窗標題列也跟著變深色（失敗就略過）。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes

            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            val = ctypes.c_int(1 if dark else 0)
            for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE（新舊版 Windows 的代碼不同）
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def on_toggle_theme(self) -> None:
        self.dark_var.set(not self.dark_var.get())
        self._apply_theme()
        self.save_settings()

    def _style_dialog(self, win, txt) -> None:
        c = DARK if self.dark_var.get() else LIGHT
        win.configure(bg=c["bg"])
        if txt is not None:
            txt.configure(bg=c["field"], fg=c["fg"], insertbackground=c["fg"])

    # ---------- 縮到系統匣 ----------
    def _on_tray_toggle(self) -> None:
        if self.tray_var.get() and not TRAY_AVAILABLE:
            msg = ("macOS 不支援縮到系統匣，請直接用 Dock 縮小視窗。" if sys.platform == "darwin"
                   else "需要先安裝 pystray 與 pillow：\n    pip install pystray pillow\n安裝後重新開啟程式。")
            messagebox.showinfo("無法使用系統匣", msg)
            self.tray_var.set(False)
            return
        self.save_settings()

    def _on_unmap(self, event) -> None:
        if event.widget is self.root and self.tray_var.get() and TRAY_AVAILABLE:
            self.root.after(150, self._maybe_hide_to_tray)

    def _maybe_hide_to_tray(self) -> None:
        try:
            if self.root.state() == "iconic":  # 使用者按了「縮小」才收進系統匣
                self._hide_to_tray()
        except tk.TclError:
            pass

    @staticmethod
    def _tray_image():
        img = Image.new("RGB", (64, 64), "#2563eb")
        d = ImageDraw.Draw(img)
        d.rectangle((14, 14, 50, 25), fill="white")  # 「T」字
        d.rectangle((26, 25, 38, 52), fill="white")
        return img

    def _hide_to_tray(self) -> None:
        self.root.withdraw()
        if self.tray_icon is None:
            menu = pystray.Menu(
                pystray.MenuItem("顯示視窗", lambda icon, item: self.q.put(("tray", "show")), default=True),
                pystray.MenuItem("結束程式", lambda icon, item: self.q.put(("tray", "quit"))),
            )
            self.tray_icon = pystray.Icon("trpg_translator", self._tray_image(), "TRPG 規則書翻譯工具", menu)
            self.tray_icon.run_detached()
            try:
                self.tray_icon.notify("仍在背景執行。點兩下系統匣圖示可還原視窗。", "TRPG 翻譯工具")
            except Exception:
                pass

    def _on_tray_event(self, action: str) -> None:
        if action == "show":
            self._restore_from_tray()
        elif action == "quit":
            self._restore_from_tray()
            self.on_close()

    def _restore_from_tray(self) -> None:
        self._stop_tray_icon()
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            pass

    def _stop_tray_icon(self) -> None:
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None

    def _update_tray_title(self) -> None:
        if self.tray_icon is None:
            return
        t = self.progress_text.get() if self.running else (self.sched_text.get() or "閒置")
        try:
            self.tray_icon.title = ("TRPG 翻譯：" + t)[:120]
        except Exception:
            pass

    # ---------- 系統提示詞編輯器 ----------
    def _build_prompt_page(self, page) -> None:
        page.configure(padding=12)
        page.rowconfigure(2, weight=1)
        self._prompt_saved: Optional[str] = None
        ttk.Label(page, text=f"檔案：{PROMPT_FILE}", wraplength=820, justify="left").grid(
            row=0, column=0, sticky="w", pady=(0, 2))
        helptext = ("可用變數（每一頁翻譯時自動替換）：\n" +
                    "\n".join(f"  {{{{{k}}}}}  {v}" for k, v in engine.PROMPT_PLACEHOLDERS.items()) +
                    "\n以「;;」開頭的行是註解。儲存後，下一頁翻譯就會套用，不需要重新啟動。")
        ttk.Label(page, text=helptext, justify="left").grid(row=1, column=0, sticky="w", pady=(0, 6))
        self.prompt_text = txt = ScrolledText(page, height=10, wrap="word", undo=True, font=self.log_font)
        txt.grid(row=2, column=0, sticky="nsew")
        txt.bind("<<Modified>>", self._prompt_modified)
        self.prompt_status = tk.StringVar(value="")
        ttk.Label(page, textvariable=self.prompt_status).grid(row=3, column=0, sticky="w", pady=(6, 0))
        bar = ttk.Frame(page)
        bar.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        for text, cmd in (("儲存", self.save_prompt), ("用外部編輯器開啟", self.open_prompt_external),
                          ("還原預設值", self.restore_prompt)):
            ttk.Button(bar, text=text, command=cmd).pack(side="right", padx=(6, 0))
        self._prompt_load()

    def _prompt_current(self) -> str:
        return self.prompt_text.get("1.0", "end-1c")

    def _prompt_dirty(self) -> bool:
        return self._prompt_saved is not None and self._prompt_current() != self._prompt_saved

    def _prompt_load(self) -> None:
        exists = PROMPT_FILE.exists()
        try:
            body = PROMPT_FILE.read_text(encoding="utf-8") if exists else engine.default_prompt_file_text()
        except Exception as e:  # 讀不到時不載入任何內容，避免之後存檔蓋掉原檔
            self._prompt_saved = None
            self.prompt_status.set(f"無法讀取提示詞檔：{e}")
            return
        self.prompt_text.delete("1.0", "end")
        self.prompt_text.insert("1.0", body)
        self.prompt_text.edit_reset()
        self._prompt_saved = self._prompt_current()
        self.prompt_status.set("" if exists else "尚未建立檔案；目前顯示內建預設，按「儲存」才會建立。")
        self._mark_page("prompt", False)

    def _prompt_modified(self, _event=None) -> None:
        if self.prompt_text.edit_modified():
            self.prompt_text.edit_modified(False)
            self._mark_page("prompt", self._prompt_dirty())

    def save_prompt(self) -> bool:
        if self._prompt_saved is None:
            messagebox.showerror("無法儲存", "提示詞檔讀取失敗，請先確認檔案。")
            return False
        body = self._prompt_current()
        warns = engine.validate_prompt(engine.strip_prompt_comments(body))
        if warns and not messagebox.askyesno(
                "提示詞可能有問題", "\n".join("• " + w for w in warns) + "\n\n仍要儲存嗎？"):
            return False
        try:
            engine.write_text_atomic(PROMPT_FILE, body if body.endswith("\n") else body + "\n")
        except Exception as e:
            messagebox.showerror("儲存失敗", str(e))
            return False
        self._prompt_saved = body
        self._mark_page("prompt", False)
        self.prompt_status.set("已儲存。下一頁翻譯起套用" + ("（進行中的這一頁不受影響）。" if self.running else "。"))
        return True

    def restore_prompt(self) -> None:
        if not messagebox.askyesno("還原預設值", "要把內容換回內建預設提示詞嗎？\n（按「儲存」之前不會改動檔案）"):
            return
        self.prompt_text.delete("1.0", "end")
        self.prompt_text.insert("1.0", engine.default_prompt_file_text())
        self._mark_page("prompt", self._prompt_dirty())
        self.prompt_status.set("已載入內建預設（尚未儲存）。")

    def open_prompt_external(self) -> None:
        if not PROMPT_FILE.exists() or self._prompt_dirty():
            if not self.save_prompt():
                return
        open_path(PROMPT_FILE)

    def _confirm_unsaved(self) -> bool:
        """關閉程式前處理未儲存的提示詞與 Key；回傳 False 表示取消關閉。"""
        for dirty, name, save in ((self._prompt_dirty(), "提示詞", self.save_prompt),
                                  (self._key_draft is not None, "API 金鑰", self.save_keys)):
            if dirty:
                ans = messagebox.askyesnocancel("尚未儲存", f"{name}已修改，要儲存嗎？")
                if ans is None or (ans and not save()):
                    return False
        return True

    # ---------- 失敗頁碼摘要 ----------
    @staticmethod
    def _fmt_pages(pages) -> str:
        """[3,4,5,9] -> '3–5, 9'"""
        pages = sorted(set(int(x) for x in pages))
        out, i = [], 0
        while i < len(pages):
            j = i
            while j + 1 < len(pages) and pages[j + 1] == pages[j] + 1:
                j += 1
            out.append(str(pages[i]) if i == j else f"{pages[i]}–{pages[j]}")
            i = j + 1
        return ", ".join(out)

    def _log_failed_summary(self, iids) -> None:
        for iid in iids:
            b = self.books.get(iid)
            if not b:
                continue
            folder = self.out_root(b["path"]) / b["name"]
            data = engine.load_json(folder / "failed_pages.json", {})
            reasons = data.get("pages", {})
            pages = [int(k) for k in reasons if str(k).isdigit()]
            if pages:
                engine.log.warning("[%s] 失敗的頁碼：%s（共 %d 頁）。再按一次「開始翻譯」會自動重試這些頁。",
                                   b["name"], self._fmt_pages(pages), len(pages))
                blocked = [int(k) for k, v in reasons.items() if str(k).isdigit() and "被安全機制攔截" in str(v)]
                if blocked:
                    engine.log.warning(
                        "[%s] 其中第 %s 頁是被 Google 安全機制攔截（如 PROHIBITED_CONTENT）。"
                        "可確認「被攔截時改用純文字重試」已勾選、設定備援模型，或改為手動翻譯這幾頁。",
                        b["name"], self._fmt_pages(blocked))
            else:
                engine.log.info("[%s] 沒有失敗的頁面。", b["name"])

    def _sum_done(self, iids) -> int:
        return sum(self.books[i]["done"] for i in iids if i in self.books)

    def _target_done(self, iid: str, cfg) -> bool:
        """這次要翻的範圍（起訖頁）是否已全部完成。"""
        b = self.books.get(iid)
        if not b or not b.get("total"):
            return False
        total = b["total"]
        lo = max(1, cfg.start)
        hi = cfg.end if 0 < cfg.end <= total else total
        pages = Path(cfg.output_root) / b["name"] / "pages"
        return all((pages / f"{i:04d}.json").exists() for i in range(lo, hi + 1))

    # ---------- 滑鼠懸停提示 ----------
    def _tip_colors(self) -> dict:
        return {"bg": DARK["field"], "fg": DARK["fg"]} if self.dark_var.get() else {"bg": "#ffffe1", "fg": "#000000"}

    def _sched_tip_text(self) -> str:
        base = ("設定「開始」與「結束」時間後，會每天在這個時段自動重複，直到全部翻完；按「停止」可取消排程。\n"
                "只設開始時間：到時開始，做完為止。\n只設結束時間：現在開始，到時停止。\n"
                "電腦需保持開機且不要睡眠。")
        cur = self.sched_text.get()
        return base + (("\n\n" + cur) if cur else "")

    def _add_tooltips(self) -> None:
        tip = lambda w, text: Tooltip(w, text, self._tip_colors)
        tip(self.tree, "• 未選取任何項目時，會處理清單中的全部 PDF；點空白處可取消選取。\n"
                       "• 可拖曳滑鼠框選多個 PDF（按住 Ctrl 可追加選取）。\n"
                       "• 雙擊開啟譯文；按右鍵有「開啟原文 / 譯文 / 資料夾、從列表移除」。")
        tip(self.log_popout_btn, "把執行記錄放到獨立視窗檢視，可自由調整大小、移到其他螢幕。")
        # 翻譯設定的提示：文字寫在 trpg_settings.SETTINGS 的 tooltip 欄位；需要動態內容的在這裡補上結尾
        dynamic_suffix = {"ocr": lambda: "目前狀態：" + ("可用（" + engine.ocr_status()[1] + "）" if engine.ocr_status()[0]
                                                      else "未安裝 — " + engine.ocr_status()[1])}
        for st in schema.gui_settings():
            if st.tooltip and st.key in self.sw:
                if st.key in dynamic_suffix:
                    tip(self.sw[st.key], lambda st=st: st.tooltip + dynamic_suffix[st.key]())
                else:
                    tip(self.sw[st.key], st.tooltip)
        tip(self.out_entry, "譯文與進度會存在此資料夾下的「書名」子資料夾。")
        for w in self.sched_widgets:
            Tooltip(w, self._sched_tip_text, self._tip_colors)
        tip(self.tray_cb, "按「縮小」時收進右下角通知區域，翻譯與排程仍會繼續；點兩下圖示可還原。")
        Tooltip(self.theme_btn, lambda: "切換為淺色模式" if self.dark_var.get() else "切換為深色模式",
                self._tip_colors)

    # ---------- 設定驗證 ----------
    @staticmethod
    def _num(var: tk.StringVar, label: str, lo: float, hi: float, cast=int):
        try:
            val = cast(float(var.get().strip()))
        except ValueError:
            raise ValueError(f"「{label}」需要填入數字")
        if not lo <= val <= hi:
            raise ValueError(f"「{label}」需介於 {lo} 到 {hi}")
        return val

    def build_config(self, n_targets: int) -> Optional["engine.Config"]:
        try:
            # 翻譯設定：由 trpg_settings.SETTINGS 統一轉換與驗證（型別、範圍、錯誤訊息）
            kwargs = schema.collect_config({k: v.get() for k, v in self.sv.items()}, engine.Config)
            cfg = engine.Config(
                start=self._num(self.start_var, "起始頁", 1, 100000),
                end=self._num(self.end_var, "結束頁", 0, 100000),
                prompt_file=str(PROMPT_FILE),
                **kwargs,
            )
            if cfg.auto_switch and not cfg.fallback_models:
                raise ValueError("已啟用自動切換模型，但「備援模型」是空的。請至少填一個，例如：gemini-3.5-flash-lite")
            redo_text = self.redo_var.get().strip()
            if redo_text:
                try:
                    cfg.redo = engine.parse_page_spec(redo_text)
                except ValueError:
                    raise ValueError("「強制重翻」格式不正確，範例：5,8-10")
        except ValueError as e:
            messagebox.showerror("設定有誤", str(e))
            return None
        if (cfg.start > 1 or cfg.end > 0 or cfg.redo) and n_targets != 1:
            messagebox.showerror("頁面範圍只能用於單一 PDF",
                                 f"目前會處理 {n_targets} 個 PDF。請在清單中只選取一個，或把頁面範圍改回預設值。")
            return None
        return cfg

    # ---------- 開始 / 停止 ----------
    def _set_busy_ui(self, busy: bool) -> None:
        """busy = 執行中或排程等待中：鎖住設定、啟用停止按鈕。"""
        self.start_btn.configure(state="disabled" if busy else "normal")
        self.stop_btn.configure(state="normal" if busy else "disabled")
        self.force_btn.configure(state="normal" if busy else "disabled")
        self.merge_btn.configure(state="disabled" if busy else "normal")
        for w in self.list_buttons + [self.out_browse, self.out_entry] + self.settings_widgets + self.range_widgets:
            try:
                w.state(["disabled"] if busy else ["!disabled"])
            except Exception:
                pass
        if busy:
            self._hide_keys()
        if getattr(self, "review", None) is not None:
            self.review._update_lock()
        for w in self.key_widgets:
            try:
                w.state(["disabled"] if busy else ["!disabled"])
            except Exception:
                pass

    def on_start(self) -> None:
        if self.running or self.waiting:
            return
        if not self.keys:
            self.nb.select(self.tab_translate)
            self.show_page("keys")
            messagebox.showwarning("尚未設定 API Key", "請在「API 金鑰」頁貼上至少一把 Gemini API Key，再按「儲存」。")
            return
        targets = self.selected_or_all()
        if not targets:
            messagebox.showinfo("沒有 PDF", "請先按「新增 PDF…」選擇要翻譯的檔案。")
            return
        cfg = self.build_config(len(targets))
        if cfg is None:
            return
        try:
            sched = self._read_schedule()
        except ValueError as e:
            messagebox.showerror("排程設定有誤", str(e))
            return
        out = Path(self.out_var.get().strip() or self.books[targets[0]]["path"].parent)
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            messagebox.showerror("無法建立輸出資料夾", str(e))
            return
        self.out_var.set(str(out))
        cfg.output_root = str(out)
        if self.review is not None and not self.review.flush():
            return
        if cfg.redo:
            edited = [n for b in targets for n in sorted(cfg.redo)
                      if "edited" in engine.load_json(out / engine.safe_name(b["path"].stem) / "pages" / f"{n:04d}.json", {})]
            if edited and not messagebox.askyesno(
                    "重翻會覆蓋修訂", f"強制重翻的頁面中有人工修訂（第 {'、'.join(map(str, edited))} 頁）。\n"
                    "修訂會備份到 review_backup 資料夾，畫面改用新譯文。要繼續嗎？"):
                return
        self.save_settings()

        self.pending = {"targets": targets, "jobs": [(iid, self.books[iid]["path"]) for iid in targets],
                        "cfg": cfg, "keys": list(self.keys), "out": out}
        if sched["start"]:
            start_ts = self._next_occurrence(sched["start"][0], sched["start"][1], time.time())
            self.sched = dict(sched, start_ts=start_ts)
            self.waiting = True
            self._set_busy_ui(True)
            self._update_sched_text(time.time())
            engine.log.info("已設定排程，將於 %s 開始。電腦需保持開機且不要睡眠。", self._fmt_ts(start_ts))
        else:
            self.sched = dict(sched, start_ts=None) if sched["end"] else None
            self._launch()

    def _launch(self) -> None:
        """實際開始翻譯（立即開始，或排程時間到）。"""
        p = self.pending
        if not p:
            return
        sched = self.sched
        self.end_ts = None
        if sched and sched.get("end"):
            self.end_ts = self._next_occurrence(sched["end"][0], sched["end"][1], time.time())
        self._end_signaled = False
        self._had_fatal = False
        self.refresh_stats(once=True)
        self._window_done0 = self._sum_done(p["targets"])

        self._detach_file_handler()
        self.file_handler = logging.FileHandler(Path(p["out"]) / "translator.log", encoding="utf-8")
        self.file_handler.setLevel(logging.DEBUG)
        self.file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        engine.log.addHandler(self.file_handler)

        engine.STOP.clear()
        self.run_token = object()
        self.running = True
        self.waiting = False
        for iid in p["targets"]:
            if iid in self.books:
                self.books[iid]["status"] = "排隊中"
        self._set_busy_ui(True)
        self.status_var.set("翻譯中…")
        if self.end_ts:
            engine.log.info("本輪將於 %s 自動停止。", self._fmt_ts(self.end_ts))
        threading.Thread(target=self._worker, args=(self.run_token, p["jobs"], p["cfg"], p["keys"]),
                         daemon=True).start()

    def on_stop(self) -> None:
        """安全停止：等目前這次請求結束後才停（也會取消排程的每日重複）。"""
        if self.waiting and not self.running:
            self._cancel_waiting("已取消排程")
            return
        if not self.running:
            return
        self.sched = None
        engine.STOP.set()
        self.stop_btn.configure(state="disabled")
        self.status_var.set("正在停止…將在目前這次請求結束後安全停止（最久約等於「單次逾時」秒數）。"
                            "不想等可按「強制停止」。")

    def on_force_stop(self) -> None:
        """強制停止：立刻放棄目前進行中的請求，不等回應。"""
        if not (self.running or self.waiting):
            return
        if self.waiting and not self.running:
            self._cancel_waiting("已取消排程")
            return
        if not messagebox.askyesno(
                "強制停止",
                "強制停止會立刻放棄目前正在等待回應的請求（它的結果會被丟棄，仍可能消耗一次額度）。\n"
                "已完成的頁面都已存檔，不受影響，下次可續傳。\n\n確定要強制停止嗎？"):
            return
        engine.abort_all()
        engine.shutdown_ocr()
        targets = list(self.pending["targets"]) if self.pending else []
        self.run_token = None
        self.running = False
        self.waiting = False
        self.sched = None
        self.pending = None
        self._idle_windows = 0
        self.end_ts = None
        self._end_signaled = False
        self.cur = None
        self.km = None
        self._detach_file_handler()
        for b in self.books.values():
            if b["status"] in ("排隊中", "翻譯中"):
                b["status"] = "已強制停止"
        self._set_busy_ui(False)
        self.refresh_stats(once=True)
        engine.log.warning("已強制停止。背景中尚未回應的請求會被丟棄。")
        self._log_failed_summary(targets)
        self.status_var.set("已強制停止")

    def _cancel_waiting(self, msg: str) -> None:
        self.waiting = False
        self.sched = None
        self.pending = None
        self._set_busy_ui(False)
        self._update_sched_text(time.time())
        engine.log.info(msg)
        self.status_var.set(msg)

    def _detach_file_handler(self) -> None:
        if self.file_handler is not None:
            engine.log.removeHandler(self.file_handler)
            self.file_handler.close()
            self.file_handler = None

    # ---------- 排程 ----------
    @staticmethod
    def _next_occurrence(h: int, m: int, after_ts: float) -> float:
        """after_ts 之後第一個「時:分」的時間點（已過就算明天）。"""
        dt = datetime.datetime.fromtimestamp(after_ts).replace(hour=h, minute=m, second=0, microsecond=0)
        if dt.timestamp() <= after_ts:
            dt += datetime.timedelta(days=1)
        return dt.timestamp()

    @staticmethod
    def _fmt_ts(ts: float) -> str:
        return datetime.datetime.fromtimestamp(ts).strftime("%m/%d %H:%M")

    def _read_schedule(self) -> dict:
        """讀取排程設定；格式錯誤時拋出 ValueError。"""
        def hm(on, hv, mv, label):
            if not on.get():
                return None
            return (self._num(hv, f"{label}（時）", 0, 23), self._num(mv, f"{label}（分）", 0, 59))
        start = hm(self.sched_start_on, self.sched_start_h, self.sched_start_m, "開始時間")
        end = hm(self.sched_end_on, self.sched_end_h, self.sched_end_m, "結束時間")
        # 同時設定開始與結束時間 = 每天固定時段自動重複，直到全部翻完（按「停止」可取消）
        return {"start": start, "end": end, "daily": bool(start and end)}

    def _sched_tick(self) -> None:
        """每秒檢查：到開始時間就啟動；到結束時間就安全停止。"""
        try:
            now = time.time()
            if self.waiting and self.sched and self.sched.get("start_ts") and now >= self.sched["start_ts"]:
                engine.log.info("已到排程開始時間，開始翻譯。")
                self._launch()
            elif self.running and self.end_ts and not self._end_signaled and now >= self.end_ts:
                self._end_signaled = True
                engine.log.info("已到排程結束時間，將在目前這次請求結束後停止。")
                engine.STOP.set()
                self.stop_btn.configure(state="disabled")
            self._update_sched_text(now)
            self._update_tray_title()
        except Exception:
            pass
        self.root.after(1000, self._sched_tick)

    def _update_sched_text(self, now: float) -> None:
        if self.waiting and self.sched and self.sched.get("start_ts"):
            st = self.sched["start_ts"]
            t = f"排程等待中：{self._fmt_ts(st)} 開始（還有 {fmt_dur(st - now)}）"
            if self.sched.get("end"):
                t += f"，{self._fmt_ts(self._next_occurrence(self.sched['end'][0], self.sched['end'][1], st))} 停止"
            self.sched_text.set(t)
            self.status_var.set(t)
        elif self.running and self.end_ts:
            self.sched_text.set(f"執行中：將於 {self._fmt_ts(self.end_ts)} 自動停止（還有 {fmt_dur(self.end_ts - now)}）")
        elif self.running or self.waiting:
            self.sched_text.set("")
        else:
            try:
                sc = self._read_schedule()
            except ValueError as e:
                self.sched_text.set(str(e))
                return
            if not sc["start"] and not sc["end"]:
                self.sched_text.set("未設定排程：按「開始翻譯」會立即開始，做完為止。")
                return
            base, parts = now, []
            if sc["start"]:
                base = self._next_occurrence(sc["start"][0], sc["start"][1], now)
                parts.append(f"{self._fmt_ts(base)} 開始")
            else:
                parts.append("立即開始")
            if sc["end"]:
                parts.append(f"{self._fmt_ts(self._next_occurrence(sc['end'][0], sc['end'][1], base))} 停止")
            self.sched_text.set("預計：" + "，".join(parts) + ("（每天自動重複）" if sc["daily"] else ""))

    # ---------- 開啟輸出資料夾 ----------
    def on_open_out(self) -> None:
        v = self.out_var.get().strip()
        if not v:
            messagebox.showinfo("尚未設定", "請先新增 PDF，或在「輸出資料夾」欄位選擇資料夾。")
            return
        p = Path(v).expanduser()
        if not p.is_dir():
            messagebox.showinfo("資料夾不存在", f"{p}\n\n開始翻譯後才會建立。")
            return
        open_path(p)

    def _status_path(self) -> Path:
        return Path(self.out_var.get().strip() or ".") / engine.KEY_STATUS_FILE


    def _worker(self, token, jobs, cfg, keys) -> None:
        log = engine.log
        put = lambda *a: self.q.put(a)
        try:
            km = engine.KeyManager(keys, cfg.start_key - 1, cfg.timeout,
                                   str(Path(cfg.output_root) / engine.KEY_STATUS_FILE))
            if token is self.run_token:
                self.km = km
            log.info("模型 %s 啟動，共 %d 把 Key（從 %s 開始），%d 個 PDF", cfg.model, len(km.keys), km.label, len(jobs))
            for iid, path in jobs:
                if engine.STOP.is_set() or token is not self.run_token:
                    break
                put("book_start", token, iid)
                job = engine.BookJob(path, cfg, km)
                try:
                    status = job.run()
                except engine.FatalError as e:
                    log.error("致命錯誤，中止：%s", e)
                    put("book_done", token, iid, "error")
                    put("fatal", token, str(e))
                    break
                if job.tokens_in or job.tokens_out:
                    log.info("[%s] 本次 token 用量：in=%d out=%d", job.name, job.tokens_in, job.tokens_out)
                put("book_done", token, iid, status)
        except Exception as e:
            log.error("未預期的錯誤：%s: %s", type(e).__name__, e)
            log.debug("traceback", exc_info=True)
            put("fatal", token, f"{type(e).__name__}: {e}")
        finally:
            put("finished", token)

    # ---------- 重組 Markdown ----------
    def on_merge(self) -> None:
        targets = self.selected_or_all()
        if not targets:
            messagebox.showinfo("沒有 PDF", "請先新增 PDF。")
            return
        n_done = 0
        for iid in targets:
            b = self.books[iid]
            folder = self.out_root(b["path"]) / b["name"]
            if not (folder / "pages").is_dir():
                engine.log.warning("[%s] 還沒有任何翻譯快取，略過", b["name"])
                continue
            n = engine.merge_pages(folder / "pages", folder / "failed_pages.json",
                                   folder / f"{b['name']}_翻譯.md",
                                   join=self.join_var.get(), markers=self.markers_var.get())
            engine.log.info("[%s] 已合併 %d 頁 → %s", b["name"], n, folder / f"{b['name']}_翻譯.md")
            n_done += 1
        self.status_var.set(f"已重組 {n_done} 本的 Markdown")

    # ---------- 事件迴圈 ----------
    def poll(self) -> None:
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "log":
                    self.append_log(item[1], item[2])
                    continue
                if kind == "tray":
                    self._on_tray_event(item[1])
                    continue
                if item[1] is not self.run_token:
                    continue  # 已被「強制停止」作廢的舊工作事件，直接忽略
                if kind == "book_start":
                    self._on_book_start(item[2])
                elif kind == "book_done":
                    if item[2] in self.books:
                        self.books[item[2]]["status"] = STATUS_TEXT.get(item[3], item[3])
                    self.refresh_stats(once=True)
                elif kind == "fatal":
                    self._had_fatal = True
                    if self.sched is None:  # 排程執行時不跳視窗，避免半夜卡在對話框
                        messagebox.showerror("翻譯中止", item[2])
                elif kind == "finished":
                    self._on_finished()
        except queue.Empty:
            pass
        self.root.after(120, self.poll)

    def _on_book_start(self, iid: str) -> None:
        b = self.books.get(iid)
        if not b:
            return
        b["status"] = "翻譯中"
        folder = self.out_root(b["path"]) / b["name"]
        self.cur = {"iid": iid, "t0": time.time(), "done0": count_pages(folder / "pages")}
        self.refresh_stats(once=True)

    def _on_finished(self) -> None:
        engine.shutdown_ocr()  # 結束外部 OCR 子行程（下次開始時會自動重啟）
        stopped = engine.STOP.is_set()
        by_schedule = self._end_signaled
        sched = self.sched
        pending = self.pending
        had_fatal = self._had_fatal
        now = time.time()
        self.running = False
        self.run_token = None
        self.cur = None
        self.km = None
        self.end_ts = None
        self._end_signaled = False
        self._detach_file_handler()
        for b in self.books.values():
            if b["status"] in ("排隊中", "翻譯中"):
                b["status"] = "已停止"
        self.refresh_stats(once=True)
        targets = pending["targets"] if pending else []
        self._log_failed_summary(targets)  # 每次停止都列出失敗的頁碼

        # 排程（同時設定開始與結束）：每天自動重複，直到全部翻完；使用者按「停止」會清掉 self.sched
        if sched and sched.get("daily") and sched.get("start_ts") and pending and not had_fatal:
            cfg = pending["cfg"]
            if all(self._target_done(iid, cfg) for iid in targets):
                pass  # 全部翻完了，往下走一般的結束流程
            else:
                if self._sum_done(targets) <= self._window_done0:
                    self._idle_windows += 1
                else:
                    self._idle_windows = 0
                if self._idle_windows >= 3:
                    engine.log.warning("連續 3 個排程時段都沒有任何進展，已取消每日自動重複（避免白白消耗額度）。")
                else:
                    nxt = sched["start_ts"] + 86400
                    while nxt <= now:
                        nxt += 86400
                    sched["start_ts"] = nxt
                    self.waiting = True
                    engine.log.info("本輪排程時段結束（尚有頁面未完成），下次將於 %s 自動開始。", self._fmt_ts(nxt))
                    return

        self._idle_windows = 0
        self.waiting = False
        self.sched = None
        self.pending = None
        self._set_busy_ui(False)
        if by_schedule:
            self.status_var.set("已到排程結束時間，已停止")
        else:
            self.status_var.set("已停止" if stopped else "全部處理完畢")
        if not stopped and sched is None:
            lines = [f"{b['name']}：{b['status']}（{b['done']}/{b['total'] or '?'} 頁，失敗 {b['failed']}）"
                     for b in self.books.values()]
            messagebox.showinfo("翻譯結束", "\n".join(lines) +
                                "\n\n有失敗頁時，再按一次「開始翻譯」即會自動重試。")

    def _tag_for(self, level: int) -> str:
        return "error" if level >= logging.ERROR else "warn" if level >= logging.WARNING else ""

    def _write_log(self, widget, msg: str, tag: str) -> None:
        at_bottom = widget.yview()[1] >= 0.999
        widget.configure(state="normal")
        widget.insert("end", msg + "\n", tag)
        total = int(widget.index("end-1c").split(".")[0])
        if total > 3000:
            widget.delete("1.0", f"{total - 3000}.0")
        if at_bottom:
            widget.see("end")
        widget.configure(state="disabled")

    def append_log(self, level: int, msg: str) -> None:
        msg = "".join(c for c in msg if ord(c) <= 0xFFFF)  # Tk 在部分系統無法顯示 emoji 等字元
        tag = self._tag_for(level)
        self.log_buffer.append((level, msg))
        if len(self.log_buffer) > 5000:
            del self.log_buffer[:len(self.log_buffer) - 5000]
        self._write_log(self.log_text, msg, tag)
        win_text = self._log_win_text
        if win_text is not None:
            try:
                self._write_log(win_text, msg, tag)
            except tk.TclError:
                self._log_win = self._log_win_text = None
        self.status_var.set(msg[:160])

    def _style_log_widget(self, widget) -> None:
        c = DARK if self.dark_var.get() else LIGHT
        widget.configure(bg=c["field"], fg=c["fg"], insertbackground=c["fg"])
        widget.tag_configure("warn", foreground=c["warn"])
        widget.tag_configure("error", foreground=c["err"])

    def on_popout_log(self) -> None:
        """把執行記錄放到獨立視窗檢視（可自由調整大小、移到其他螢幕）。"""
        win = self._log_win
        try:
            if win is not None and win.winfo_exists():
                win.deiconify()
                win.lift()
                win.focus_force()
                return
        except tk.TclError:
            pass
        win = tk.Toplevel(self.root)
        win.title(f"執行記錄 — TRPG_Translator [{APP_VERSION}]")
        win.geometry("880x540")
        win.minsize(480, 240)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        txt = ScrolledText(win, wrap="word", state="disabled", font=self.log_font)
        txt.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self._style_dialog(win, None)
        self._style_log_widget(txt)
        txt.configure(state="normal")  # 回放既有記錄
        for level, msg in self.log_buffer:
            txt.insert("end", msg + "\n", self._tag_for(level))
        txt.configure(state="disabled")
        txt.see("end")
        self._log_win, self._log_win_text = win, txt

        def close() -> None:
            self._log_win = self._log_win_text = None
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", close)

    # ---------- 進度與統計 ----------
    def refresh_stats(self, once: bool = False) -> None:
        try:
            for iid, b in self.books.items():
                folder = self.out_root(b["path"]) / b["name"]
                b["done"] = count_pages(folder / "pages")
                b["failed"] = count_failed(folder / "failed_pages.json")
                total = b["total"]
                if b["status"] == "待處理" and b["done"]:
                    b["status"] = "有進度" if not (total and b["done"] >= total) else "完成"
                vals = (b["path"].name, total or "?", f"{b['done']}/{total or '?'}",
                        b["failed"] or "-", b["status"])
                if tuple(str(v) for v in self.tree.item(iid, "values")) != tuple(str(v) for v in vals):
                    self.tree.item(iid, values=vals)
            self._update_progress()
            self._update_key_label()
        except Exception:
            pass
        if not once:
            self.root.after(1500, self.refresh_stats)

    def _update_progress(self) -> None:
        b = None
        if self.running and self.cur:
            b = self.books.get(self.cur["iid"])
        else:
            sel = [i for i in self.tree.selection() if i in self.books]
            if sel:
                b = self.books[sel[0]]
            elif len(self.books) == 1:
                b = next(iter(self.books.values()))
        if not b:
            self.progress_var.set(0)
            self.progress_text.set("尚未開始" if not self.books else "請選取一個 PDF 查看進度")
            return
        total, done = b["total"] or 0, b["done"]
        self.progress_var.set(done / total * 100 if total else 0)
        text = f"《{b['name']}》  完成 {done} / {total or '?'} 頁  ·  失敗 {b['failed']} 頁"
        if self.running and self.cur and self.books.get(self.cur["iid"]) is b:
            gained = done - self.cur["done0"]
            if gained > 0 and total:
                per = (time.time() - self.cur["t0"]) / gained
                text += f"  ·  平均 {per:.0f} 秒/頁  ·  預估剩餘 {fmt_dur(per * (total - done))}"
        self.progress_text.set(text)

    # ---------- 關閉 ----------
    def on_close(self) -> None:
        if not self._confirm_unsaved():
            return
        if self.review is not None and not self.review.flush() and not messagebox.askyesno(
                "尚未儲存", "有無法儲存的修訂，仍要關閉嗎？"):
            return
        if self.running or self.waiting:
            msg = ("目前仍在翻譯。確定要結束嗎？\n（已完成的頁面都已存檔，下次可續傳）" if self.running
                   else "目前有排程等待中，結束程式會取消排程。確定要結束嗎？")
            if not messagebox.askyesno("確定要結束？", msg):
                return
            engine.abort_all()
        engine.shutdown_ocr()
        self._stop_tray_icon()
        self.save_settings()
        self.root.destroy()



def main() -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 高 DPI 螢幕文字更清晰
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
