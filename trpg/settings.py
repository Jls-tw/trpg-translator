# -*- coding: utf-8 -*-
"""
設定的「單一宣告」

每個設定只在下面的 SETTINGS 裡寫一次；以下這些都由它自動產生，不用再各改一遍：
  • 命令列參數（--timeout 之類）與「命令列 → 引擎 Config」的轉換
  • 介面的變數、設定區的欄位（標籤、輸入框、核取方塊）、滑鼠懸停的提示
  • 設定檔（gui_settings.json）的儲存與載入
  • 數值範圍檢查與錯誤訊息

要新增一個設定，只需要做兩件事：
  1. 在引擎的 Config 加一個欄位（附預設值）
  2. 在這裡加一筆 Setting(...)

本模組只用標準函式庫，不依賴 tkinter 或 Gemini 套件，所以可以單獨測試。
"""
from __future__ import annotations

import dataclasses
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

# ---- 介面下拉選單用的固定清單（原本散在介面檔裡）----
THINKING_CHOICES = ["none", "minimal", "low", "medium", "high"]
IMAGE_MODE_CHOICES = (("自動判斷", "auto"), ("全部翻譯", "translate"), ("全部略過", "skip"))
# 現行 Gemini 3 系列中，可用於「讀 PDF 並輸出文字」的型號（Live / TTS / 圖片 / 轉錄 / Omni 等型號不適用）
MODEL_CHOICES = (
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3-flash-preview",
    "gemini-3.1-pro-preview",
)
DEFAULT_FALLBACKS = "gemini-3.6-flash, gemini-3.5-flash-lite, gemini-3.1-flash-lite"

_LIST_SPLIT = re.compile(r"[,;\s]+")


@dataclass(frozen=True)
class Setting:
    """一個設定的完整描述。"""
    key: str                                   # gui_settings.json 裡的名稱，也是程式內的識別
    cfg_field: str                             # 對應引擎 Config 的欄位名稱
    type: str                                  # int / float / bool / str / choice / list
    label: str = ""                            # 介面標籤（bool 則是核取方塊的文字）
    tooltip: str = ""                          # 滑鼠懸停的說明
    help: str = ""                             # 命令列 --help 的說明
    var: str = ""                              # 介面變數的屬性名稱（相容舊名，例如 maxfails_var）；空 = f"{key}_var"
    err_label: str = ""                        # 驗證錯誤訊息裡用的名稱；空 = label
    lo: Optional[float] = None                 # 驗證下限（含）
    hi: Optional[float] = None                 # 驗證上限（含）
    choices: Tuple[Tuple[str, str], ...] = ()  # (顯示文字, 實際值)
    suggestions: Tuple[str, ...] = ()          # 可自由輸入、但提供下拉建議（例如模型名稱）
    blank_value: Optional[str] = None          # choice 沒選或不認得時使用的值
    gui_default: Any = None                    # 介面預設值與引擎預設不同時才填
    env: str = ""                              # 預設值可被這個環境變數覆蓋
    load_min: Optional[float] = None           # 載入設定檔時，小於此值的舊設定會被忽略
    persist: bool = True                       # 是否存進設定檔
    gui: bool = True                           # 是否出現在介面（False = 只有命令列）
    # --- 介面位置與樣式 ---
    ui: Optional[Tuple[int, int]] = None       # (列, 欄)；None = 不在「翻譯設定」區自動產生
    ui_span: int = 0                           # 輸入框橫跨幾欄（0 = 預設）
    ui_lo: Optional[float] = None              # 微調鈕的範圍（與驗證範圍可以不同）
    ui_hi: Optional[float] = None
    ui_step: Optional[float] = None
    ui_width: int = 8
    # --- 命令列 ---
    cli: Optional[Tuple[str, Any]] = None      # (旗標, 旗標出現時的值)；非 bool 的設定第二項填 None
    cli_strict: bool = True                    # choice 是否限制只能填清單內的值

    @property
    def var_name(self) -> str:
        return self.var or f"{self.key}_var"

    @property
    def name_for_error(self) -> str:
        return self.err_label or self.label or self.key

    @property
    def dest(self) -> str:
        return "cfg_" + self.key

    def label_of(self, value: Any) -> str:
        for label, v in self.choices:
            if v == value:
                return label
        return str(value)

    def value_of(self, label: str) -> Optional[str]:
        for lb, v in self.choices:
            if lb == label:
                return v
        return None


S = Setting

# ============================================================
# 全部設定（依介面由上到下、由左到右的順序）
# ============================================================
SETTINGS: Tuple[Setting, ...] = (
    S("model", "model", "str", "模型", var="model_var", env="GEMINI_MODEL_ID", suggestions=MODEL_CHOICES,
      ui=(0, 0), ui_width=24, cli=("--model", None),
      tooltip="免費層可用：3.8 / 3.6 Flash、3.5 / 3.1 Flash-Lite；3.1 Pro 需付費。\n也可直接輸入其他型號名稱。"),
    S("thinking", "thinking", "choice", "思考強度", choices=tuple((c, c) for c in THINKING_CHOICES),
      blank_value="none", ui=(0, 2), ui_width=10, cli=("--thinking", None), cli_strict=False,
      help="thinking level；填 none 則不設定"),
    S("timeout", "timeout", "int", "單次逾時（秒）", err_label="單次逾時", lo=10, hi=3600, load_min=300,
      ui=(1, 0), ui_lo=10, ui_hi=900, ui_step=10, cli=("--timeout", None),
      help="單次請求逾時秒數（建議 ≥300；太短會把慢但成功的請求砍成 504）"),
    S("interval", "min_interval", "float", "請求間隔（秒）", err_label="請求間隔", lo=0, hi=600,
      ui=(1, 2), ui_lo=0, ui_hi=120, ui_step=1, cli=("--min-interval", None), help="兩次請求最小間隔秒數"),
    S("max_fails", "max_fails", "int", "單頁重試上限", var="maxfails_var", lo=1, hi=50,
      ui=(2, 0), ui_lo=1, ui_hi=20, cli=("--max-fails", None)),
    S("consec", "max_consecutive_fails", "int", "連續失敗中止", lo=1, hi=500,
      ui=(2, 2), ui_lo=1, ui_hi=50, cli=("--max-consecutive-fails", None)),
    S("start_key", "start_key", "int", "起始 Key 編號", var="startkey_var", lo=1, hi=999,
      ui=(3, 0), ui_lo=1, ui_hi=99, cli=("--start-key", None), help="起始 API Key 編號（從 1 起算）"),
    S("transport", "transport", "choice", "PDF 傳送方式", choices=(("files", "files"), ("inline", "inline")),
      blank_value="files", ui=(3, 2), ui_width=10, cli=("--transport", None),
      help="PDF 傳送方式：files = 先上傳 Files API（同第一版，預設）；inline = 內嵌於請求"),
    S("gcap", "glossary_textless_cap", "int", "純圖片頁術語上限", lo=0, hi=5000,
      ui=(4, 0), ui_lo=0, ui_hi=2000, ui_step=10, cli=("--glossary-textless-cap", None),
      help="純圖片頁（抽不出文字）最多帶入幾條術語；0 = 不帶（預設 %(default)s）",
      tooltip="有文字的頁面只會帶入「本頁出現的術語」。\n純圖片頁抽不出文字，無法這樣過濾，"
              "改為依鄰近頁原文與近期譯文挑選，並限制最多帶入這麼多條（0 = 不帶），避免白白浪費 token。"),
    S("imgmode", "image_page_mode", "choice", "純圖片頁處理", choices=IMAGE_MODE_CHOICES, blank_value="auto",
      ui=(4, 2), ui_width=10, cli=("--image-pages", None),
      help="抽不出文字的頁面：auto = 自動判斷是否純插圖（預設）/ translate = 全部翻譯 / skip = 全部略過",
      tooltip="抽不出文字的頁面（純插圖或掃描頁）怎麼處理：\n"
              "• 自動判斷：先判斷是不是純插圖，純插圖整頁略過（不翻譯、不帶術語庫）；掃描的文字頁照常翻譯。\n"
              "　文字型 PDF 用備援清單中的 Flash-Lite 做小額探測；掃描型 PDF 由翻譯請求順便判斷，不多花請求。\n"
              "• 全部翻譯：不判斷，全部送去翻譯。\n• 全部略過：抽不出文字的頁面一律略過，不呼叫 API。\n"
              "略過的頁面會列在執行記錄中；誤判時改成「全部翻譯」後對該頁強制重翻即可。"),
    S("auto", "auto_switch", "bool", "伺服器塞車或額度用完時，自動切換到備援模型", ui=(5, 0),
      cli=("--auto-switch", True), help="伺服器塞車或額度用完時，自動改用備援模型",
      tooltip="同一模型連續出現 503 / 504 / 逾時就判定塞車，改用備援模型；額度用完時也會切換。"),
    S("fallback", "fallback_models", "list", "備援模型（依序）", gui_default=DEFAULT_FALLBACKS, ui=(6, 0), ui_span=3,
      cli=("--fallback-models", None), help="備援模型（依優先順序，逗號分隔）"),
    S("congest", "congest_threshold", "int", "塞車判定（連續錯誤次數）", err_label="塞車判定次數", lo=1, hi=20,
      ui=(7, 0), ui_lo=1, ui_hi=20, cli=("--congest-threshold", None), help="同一模型連續幾次伺服器錯誤就判定塞車"),
    S("recover", "recover_minutes", "int", "回頭試主模型（分鐘）", lo=1, hi=1440,
      ui=(7, 2), ui_lo=1, ui_hi=1440, cli=("--recover-minutes", None),
      help="判定塞車後，隔幾分鐘再回頭試優先順序較前的模型"),
    S("prev", "with_prev_page", "bool", "附上上一頁 PDF 當上下文（品質較好，成本約 2 倍）", ui=(8, 0),
      cli=("--with-prev-page", True), help="額外附上上一頁 PDF 當上下文（約 2 倍成本）"),
    S("join", "join_pages", "bool", "合併時接回被分頁切斷的段落", ui=(9, 0),
      cli=("--no-join", False), help="合併時不嘗試接回被分頁切斷的段落"),
    S("markers", "page_markers", "bool", "合併檔加入頁碼標記 <!-- p.N -->（會停用段落接合）", ui=(10, 0),
      cli=("--page-markers", True), help="合併檔每頁前加 <!-- p.N --> 註解（會停用跨頁段落接合）"),
    S("move", "move_pdf", "bool", "全部完成後，把原始 PDF 移進輸出資料夾", gui_default=False, ui=(11, 0)),
    S("relax", "relax_safety", "bool", "放寬可調整的安全過濾（成人向 / 恐怖 / 暴力等虛構內容）", ui=(12, 0),
      cli=("--no-relax-safety", False), help="不放寬可調整的安全過濾",
      tooltip="把 Google 官方「可調整」的安全類別（騷擾、仇恨、性內容、危險內容）設為不攔截，適合成人向的虛構內容。\n"
              "注意：PROHIBITED_CONTENT 這類核心保護不受這個設定影響。"),
    S("textfb", "text_fallback", "bool", "被安全機制攔截時，改用純文字重試", ui=(13, 0),
      cli=("--no-text-fallback", False), help="被安全機制攔截時，不改用純文字重試",
      tooltip="整頁被攔截時，改成只送抽取出的文字（不附頁面圖片）再試一次。\n"
              "插圖被誤判時特別有用；若原文文字本身被攔截則無效。"),
    S("ocr", "use_ocr", "bool", "用本機 OCR 辨識圖片頁中的文字（需另裝 rapidocr）", ui=(14, 0),
      cli=("--no-ocr", False), help="不使用本機 OCR（抽不出文字的頁面不辨識圖中文字）",
      tooltip="沒有文字層的頁面（掃描頁、圖片文字），改用你電腦上的 OCR 辨識圖中文字：\n"
              "• 辨識出的文字用來精準挑選本頁用得到的術語（不用整份帶入），也用於跨頁銜接與被攔截時的純文字重試。\n"
              "• 辨識不到文字或只有頁碼 → 判定為純插圖，直接略過，不呼叫 API。\n"
              "• 完全在本機執行，不花 API 額度；辨識結果存在書的資料夾 ocr/，續傳不用重辨識。\n"
              "• 打包成 exe 的版本會自動呼叫「這台電腦上的 Python」來跑 OCR（該 Python 需已安裝 rapidocr）。\n\n"),
    # ---- 只有命令列（不出現在介面）----
    S("triage_model", "triage_model", "str", gui=False, persist=False, cli=("--triage-model", None),
      help="判斷是否純插圖用的模型（預設：備援清單中的 Flash-Lite，沒有就用主要模型）"),
    S("ocr_scale", "ocr_scale", "float", gui=False, persist=False, cli=("--ocr-scale", None),
      help="OCR 渲染倍率（預設 %(default)s）"),
    S("ocr_trust_empty", "ocr_trust_empty", "bool", gui=False, persist=False, cli=("--ocr-always-probe", False),
      help="OCR 沒辨識到文字時，仍交給模型確認（預設直接略過）"),
)


# ============================================================
# 預設值與轉換
# ============================================================
def config_defaults(config_cls) -> Dict[str, Any]:
    """讀出 Config 各欄位的預設值（預設值只在引擎的 Config 定義一次）。"""
    out: Dict[str, Any] = {}
    for f in dataclasses.fields(config_cls):
        if f.default is not dataclasses.MISSING:
            out[f.name] = f.default
        elif f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
            out[f.name] = f.default_factory()  # type: ignore[misc]
    return out


def default_value(s: Setting, config_cls, gui: bool = False) -> Any:
    v = config_defaults(config_cls)[s.cfg_field]
    if gui and s.gui_default is not None:
        v = s.gui_default
    if s.env:
        v = os.environ.get(s.env, v)
    return v


def to_var_text(s: Setting, value: Any):
    """把設定值轉成介面變數的內容（核取方塊用 bool，其他用文字）。"""
    if s.type == "bool":
        return bool(value)
    if s.type == "int":
        return str(int(value))
    if s.type == "float":
        f = float(value)
        return str(int(f)) if f.is_integer() else str(f)
    if s.type == "list":
        return value if isinstance(value, str) else ", ".join(value)
    if s.type == "choice":
        return s.label_of(value)
    return str(value)


def initial_var_value(s: Setting, config_cls):
    return to_var_text(s, default_value(s, config_cls, gui=True))


def parse_text(s: Setting, text, config_cls) -> Any:
    """介面變數的內容 → 設定值；不合法時拋出 ValueError（訊息可直接顯示給使用者）。"""
    if s.type == "bool":
        return bool(text)
    text = "" if text is None else str(text)
    if s.type in ("int", "float"):
        try:
            val = float(text.strip())
        except ValueError:
            raise ValueError(f"「{s.name_for_error}」需要填入數字")
        val = int(val) if s.type == "int" else val
        if s.lo is not None and s.hi is not None and not s.lo <= val <= s.hi:
            raise ValueError(f"「{s.name_for_error}」需介於 {s.lo} 到 {s.hi}")
        return val
    if s.type == "choice":
        return s.value_of(text.strip()) or s.blank_value
    if s.type == "list":
        return [m for m in _LIST_SPLIT.split(text) if m]
    return text.strip() or config_defaults(config_cls)[s.cfg_field]  # str


def gui_settings(settings: Iterable[Setting] = None) -> List[Setting]:
    return [s for s in (settings or SETTINGS) if s.gui]


def collect_config(values: Dict[str, Any], config_cls, settings: Iterable[Setting] = None) -> Dict[str, Any]:
    """把介面所有變數的內容轉成 Config 的關鍵字參數。第一個不合法的設定會拋出 ValueError。"""
    return {s.cfg_field: parse_text(s, values[s.key], config_cls) for s in gui_settings(settings)}


# ============================================================
# 設定檔（gui_settings.json）
# ============================================================
def to_persist(s: Setting, var_value):
    """介面變數 → 存進設定檔的值（數字存成畫面上的文字、bool 存 bool、下拉選單存實際值）。"""
    if s.type == "choice":
        return s.value_of(str(var_value)) or s.blank_value or var_value
    return var_value


def from_persist(s: Setting, raw):
    """設定檔的值 → 介面變數的內容；回傳 None 代表忽略這筆（不合法或已過時的舊值）。"""
    if s.type == "bool":
        return bool(raw)
    if s.type == "choice":
        return s.label_of(raw) if any(v == raw for _, v in s.choices) else None
    text = str(raw)
    if s.load_min is not None and text.isdigit() and int(text) < s.load_min:
        return None
    return text


def dump_persist(var_values: Dict[str, Any], settings: Iterable[Setting] = None) -> Dict[str, Any]:
    return {s.key: to_persist(s, var_values[s.key]) for s in gui_settings(settings) if s.persist and s.key in var_values}


def load_persist(data: Dict[str, Any], settings: Iterable[Setting] = None) -> Dict[str, Any]:
    out = {}
    for s in gui_settings(settings):
        if s.persist and s.key in data:
            v = from_persist(s, data[s.key])
            if v is not None:
                out[s.key] = v
    return out


# ============================================================
# 命令列
# ============================================================
def add_cli_arguments(parser, config_cls, settings: Iterable[Setting] = None) -> None:
    """把所有有 cli 旗標的設定加到 argparse。"""
    for s in (settings or SETTINGS):
        if not s.cli:
            continue
        flag, _when = s.cli
        kw: Dict[str, Any] = {"dest": s.dest}
        if s.help:
            kw["help"] = s.help
        if s.type == "bool":
            parser.add_argument(flag, action="store_true", **kw)
            continue
        default = default_value(s, config_cls)
        if s.type == "list" and not isinstance(default, str):
            default = ", ".join(default)
        kw["default"] = default
        if s.type == "int":
            kw["type"] = int
        elif s.type == "float":
            kw["type"] = float
        if s.type == "choice" and s.cli_strict:
            kw["choices"] = [v for _, v in s.choices]
        else:  # 說明文字裡顯示的參數名稱，沿用旗標本身（--min-interval → MIN_INTERVAL）
            kw["metavar"] = flag.lstrip("-").replace("-", "_").upper()
        parser.add_argument(flag, **kw)


def config_kwargs_from_args(args, config_cls, settings: Iterable[Setting] = None) -> Dict[str, Any]:
    """命令列解析結果 → Config 的關鍵字參數。"""
    defaults = config_defaults(config_cls)
    out: Dict[str, Any] = {}
    for s in (settings or SETTINGS):
        if not s.cli:
            continue
        raw = getattr(args, s.dest)
        if s.type == "bool":
            out[s.cfg_field] = s.cli[1] if raw else defaults[s.cfg_field]
        elif s.type == "list":
            out[s.cfg_field] = [m for m in _LIST_SPLIT.split(raw or "") if m]
        else:
            out[s.cfg_field] = raw
    return out
