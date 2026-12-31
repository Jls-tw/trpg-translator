# -*- coding: utf-8 -*-
"""資料模型：設定 Config、模型輸出格式（Pydantic）、例外。"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Set

from pydantic import BaseModel, Field


# ============================================================
# 結構化輸出 Schema
# ============================================================
class TermEntry(BaseModel):
    english: str = Field(description="英文術語")
    chinese: str = Field(description="台灣譯名")


class HeadingPair(BaseModel):
    english: str = Field(description="目錄標題原文")
    chinese: str = Field(description="譯文中使用的中文標題")


class PageTranslation(BaseModel):
    translation: str = Field(
        description="本頁完整譯文，純淨繁體中文 Markdown，不含任何分隔符號或標籤代碼"
    )
    last_english_anchor: str = Field(
        default="",
        description="本頁最後一段完整英文原文（不含頁尾、頁碼；過長時只取最後一句）；無法判斷則留空字串",
    )
    new_terms: List[TermEntry] = Field(
        default_factory=list,
        description="符合收錄準則的新術語列表；若無新術語請回傳空陣列",
    )
    heading_map: List[HeadingPair] = Field(
        default_factory=list,
        description="提示詞列出目錄標題時，逐一填入原文與譯名；沒有列出就回傳空陣列",
    )
    translatable: bool = Field(
        default=True,
        description="本頁是否有需要翻譯的文字。若本頁只有插圖、照片、花紋、Logo、頁碼或空白，沒有任何需要翻譯的文字，"
                    "請填 false 並讓 translation 留空；只要有任何可閱讀的內文（包含圖片中的文字）就填 true",
    )


class PageTriage(BaseModel):
    translatable: bool = Field(description="這一頁是否含有需要翻譯的文字")
    reason: str = Field(default="", description="10 字以內的理由")


class FatalError(Exception):
    """不可恢復的錯誤（例如模型不存在），應中止整個程式。"""


class EmptyResponse(Exception):
    """模型回傳空內容（可能輸出被截斷）。"""


class BlockedResponse(EmptyResponse):
    """請求或回應被 Google 的安全機制攔截（例如 PROHIBITED_CONTENT、SAFETY、IMAGE_SAFETY）。"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason


# ============================================================
# 設定
# ============================================================
@dataclass
class Config:
    model: str = "gemini-3.8-flash"
    thinking: str = "low"
    start: int = 1
    end: int = 0
    start_key: int = 1
    max_fails: int = 5               # 單頁一般錯誤的重試上限
    max_rate_limit_retries: int = 20  # 單頁遇到 429 的處理次數上限
    max_consecutive_fails: int = 3   # 連續幾頁失敗就中止（通常代表系統性問題）
    min_interval: float = 6.0        # 兩次請求最小間隔（秒）
    timeout: int = 600               # 單次請求逾時（秒）。第一版為 600；設太短會把「慢但會成功」的請求砍成 504
    transport: str = "files"         # files = 先上傳 Files API（同第一版）；inline = PDF 直接內嵌在請求中
    with_prev_page: bool = False     # 額外附上上一頁 PDF 當上下文（成本約 2 倍）
    page_markers: bool = False       # 合併檔每頁前加 <!-- p.N --> 註解
    join_pages: bool = True          # 合併時嘗試接回被分頁切斷的段落
    glossary_warn: int = 500
    use_ocr: bool = True             # 抽不出文字的頁面，用本機 OCR 辨識圖中文字（需另裝 rapidocr；沒裝就自動略過這功能）
    ocr_scale: float = 1.5           # OCR 渲染倍率（1.5 約 108 DPI；實測與 2.0 準確度相同但更快）
    ocr_trust_empty: bool = True     # OCR 沒辨識到文字（或只有頁碼）→ 直接判定純插圖略過，不再問模型
    image_page_mode: str = "auto"    # 抽不出文字的頁面：auto = 自動判斷是否純插圖（純插圖略過）/ translate = 全部翻譯 / skip = 全部略過
    triage_model: str = ""           # 判斷「是否純插圖」用的模型；空 = 優先用備援清單中的 Flash-Lite，沒有就用主要模型
    glossary_textless_cap: int = 120  # 純圖片頁（抽不出文字、無法過濾術語庫）最多帶入幾條術語；0 = 不帶
    output_root: str = "."           # 輸出資料夾的上層目錄（GUI 使用；CLI 預設為目前資料夾）
    move_pdf: bool = True            # 全部完成後是否把原始 PDF 移進輸出資料夾
    # --- 自動切換模型 ---
    auto_switch: bool = False        # 伺服器塞車 / 額度用完時，自動改用備援模型
    fallback_models: List[str] = field(default_factory=list)  # 備援模型（依優先順序）
    congest_threshold: int = 2       # 同一模型連續幾次伺服器錯誤（503/504/逾時）就判定塞車
    recover_minutes: int = 15        # 判定塞車後，隔幾分鐘再回頭試優先順序較前的模型
    # --- 提示詞與內容攔截 ---
    prompt_file: str = ""            # 系統提示詞檔；空字串 = 引擎同資料夾的 system_prompt.txt（不存在就用內建預設）
    relax_safety: bool = True        # 放寬「可調整」的安全過濾（成人向 / 恐怖 / 暴力等虛構內容）
    text_fallback: bool = True       # 被安全機制攔截時，改用純文字（不附 PDF 圖片）重試
    block_max_attempts: int = 4      # 同一頁被攔截時，最多嘗試幾種「模型 × 模式」組合
    redo: Set[int] = field(default_factory=set)
