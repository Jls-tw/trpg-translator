# -*- coding: utf-8 -*-
"""系統提示詞：內建預設、讀取自訂檔（依修改時間快取）、變數替換與檢查。"""
from __future__ import annotations
import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .util import log


# ============================================================
# 系統提示詞（存放在獨立檔案，可由使用者修改）
# ============================================================
TRIAGE_PROMPT = """請判斷這一頁是否含有「需要翻譯的文字」。
需要翻譯：成段的文字、標題、表格、圖說、對白、數值欄位、說明標示等任何可閱讀的內文（包含圖片裡的文字）。
不需要翻譯：純插圖、照片、花紋或背景裝飾、Logo、只有頁碼或頁首頁尾、空白頁。
只回傳 JSON：{"translatable": true 或 false, "reason": "10 字以內的理由"}"""


PROMPT_FILE_NAME = "system_prompt.txt"


PROMPT_PLACEHOLDERS = {
    "page": "目前頁碼",
    "prev_note": "「附上上一頁 PDF」模式的說明（未啟用時為空）",
    "continuity": "跨頁接續資訊（自動產生）",
    "glossary": "本頁相關的術語庫（JSON，自動產生）",
}


PROMPT_REQUIRED = ("page", "glossary")


PROMPT_FILE_HEADER = """;; TRPG 翻譯工具：系統提示詞（可自由修改）
;; 以「;;」開頭的行是註解，翻譯時會被忽略。
;; 可用的變數（每一頁翻譯時自動替換）：
;;   {{page}}        目前頁碼
;;   {{prev_note}}   「附上上一頁 PDF」模式的說明（未啟用時為空）
;;   {{continuity}}  跨頁接續資訊（自動產生）
;;   {{glossary}}    本頁相關的術語庫（JSON，自動產生）
;; 修改後存檔，下一頁翻譯就會套用，不需要重新啟動程式。
;; 刪除本檔案即可回到內建預設。
"""


DEFAULT_PROMPT_TEMPLATE = r"""你是一位頂級的 TRPG 規則書譯者。請翻譯本頁 PDF 內容（第 {{page}} 頁）。{{prev_note}}

## 文件性質（請先閱讀）
這是一本已出版的桌上角色扮演遊戲（TRPG）規則書，屬於虛構作品。成人向的規則書常會描寫恐怖、暴力、死亡、黑暗或成人主題，也常附有 NPC、怪物與角色的背景資料。
你的工作只有「忠實翻譯」書中既有的文字：照原意翻成中文，不新增、不擴寫、不評論，也不要為了避開敏感用詞而刪減或改寫原文；以中性、客觀的語氣呈現即可。
角色資料中的年齡、外貌、身分等欄位，請照原文如實翻譯，不要自行補充原文沒有的細節。

【跨頁接續資訊】(最優先規則)
{{continuity}}

## 翻譯規範
1. 使用繁體中文與台灣 TRPG 慣用語（例：Saving Throw -> 豁免、Proficiency -> 熟練），不使用中國大陸用語。
2. 稍後會提供一份術語庫，譯文中請直接使用對應的中文譯名；不要輸出 <glossary>、term= 等任何標籤代碼，譯文必須是純淨、可直接閱讀的中文。
3. 以段落為單位翻譯，避免破碎句子。
4. 忽略裝飾性圖片、頁首、頁尾、頁碼。若本頁沒有任何需要翻譯的文字（只有插圖、照片、花紋、Logo、頁碼或空白），translatable 請填 false、translation 留空；只要有可閱讀的內文就填 true。
5. new_terms 欄位只收錄具有長期參考價值的專有名詞：NPC/角色姓名、地名、重要場景物件、核心遊戲機制、角色屬性、關鍵物品、狀態效果。不收錄片語、諺語、句子，或已出現在術語庫中的詞彙；沒有符合條件的新術語就留空。

## Markdown 排版規範（套用在 translation 欄位的內容上）
1. 標題：只有原文本身是獨立標題的文字才能用 `#`，層級依原書版面，不必為了遞進而更動；`#` 與文字間留一個半形空格。不要自行新增原文沒有的標題（角色卡、地圖頁、表格、流程圖也一樣）；段首放大或粗體的詞、編號步驟框、表頭、口號都不算標題。
2. 間距：不同區塊之間只留一個空白行，不連續出現兩個以上空白行。
3. 列表：無序列表統一用 `-`；有序列表用遞增數字；巢狀列表縮排 4 個半形空格。
4. 強調：重點用 **粗體**；專有名詞/檔名/指令用 `反引號`；中英文字之間留一個半形空格。
5. 程式碼區塊：三個反引號並標註語言（```python、```bash、```text）。
6. 不使用 HTML 標籤（如 `<br>`），一律用原生 Markdown。
7. 表格：每列前後都要有 `|`；`|` 與內容間留空格；表頭下方要有含對齊設定的分隔線；儲存格內不換行、不放列表。

## 術語庫
<glossary>
{{glossary}}
</glossary>

請根據以上規則與術語庫，翻譯第 {{page}} 頁，並以結構化 JSON 格式回傳（translation / last_english_anchor / new_terms）。
"""


_PLACEHOLDER_RE = re.compile(r"\{\{\s*(\w+)\s*\}\}")


_PROMPT_CACHE: Dict[str, Tuple[float, str]] = {}


_PROMPT_WARNED: Set[str] = set()


def default_prompt_path() -> Path:
    return Path(__file__).resolve().parents[1] / PROMPT_FILE_NAME  # 專案根目錄（trpg/ 的上一層），與單檔時代相同位置


def default_prompt_file_text() -> str:
    """內建預設提示詞（含檔頭說明），用來建立或還原提示詞檔。"""
    return PROMPT_FILE_HEADER + "\n" + DEFAULT_PROMPT_TEMPLATE


def strip_prompt_comments(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith(";;")).strip("\n") + "\n"


def validate_prompt(template: str) -> List[str]:
    """檢查提示詞，回傳警告訊息（空清單代表沒問題）。"""
    warns = []
    found = {m.group(1) for m in _PLACEHOLDER_RE.finditer(template)}
    for key in PROMPT_REQUIRED:
        if key not in found:
            warns.append("缺少必要的變數 {{%s}}（%s）" % (key, PROMPT_PLACEHOLDERS[key]))
    for key in sorted(found - set(PROMPT_PLACEHOLDERS)):
        warns.append("不認得的變數 {{%s}}，翻譯時不會被替換" % key)
    if not template.strip():
        warns.append("提示詞是空的")
    return warns


def load_prompt_template(path: Optional[str] = None) -> Tuple[str, str]:
    """讀取提示詞範本，回傳 (範本文字, 來源說明)。檔案不存在或讀取失敗就用內建預設。
    以檔案修改時間快取；編輯後存檔，下一頁就會套用。"""
    p = Path(path) if path else default_prompt_path()
    try:
        mtime = p.stat().st_mtime
        cached = _PROMPT_CACHE.get(str(p))
        if cached and cached[0] == mtime:
            return cached[1], str(p)
        text = strip_prompt_comments(p.read_text(encoding="utf-8"))
        if not text.strip():
            raise ValueError("檔案是空的")
        _PROMPT_CACHE[str(p)] = (mtime, text)
        return text, str(p)
    except FileNotFoundError:
        return DEFAULT_PROMPT_TEMPLATE, "內建預設"
    except Exception as e:
        if str(p) not in _PROMPT_WARNED:
            _PROMPT_WARNED.add(str(p))
            log.warning("讀取提示詞檔失敗（%s），改用內建預設：%s", e, p)
        return DEFAULT_PROMPT_TEMPLATE, "內建預設"


def render_prompt(template: str, values: Dict[str, str]) -> str:
    return _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), template)
