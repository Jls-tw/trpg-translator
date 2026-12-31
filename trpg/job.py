# -*- coding: utf-8 -*-
"""單本書的翻譯流程（BookJob）：逐頁取文字、判斷純插圖、組提示詞、呼叫模型、重試與存檔。"""
from __future__ import annotations
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from google.genai import errors, types
from pypdf import PdfReader, PdfWriter

from . import glossary, headings, ocr, review, terms, util
from .keys import KeyManager, ModelRouter, classify_rate_limit, next_daily_reset_ts
from .models import BlockedResponse, Config, EmptyResponse, FatalError, PageTranslation, PageTriage, TermEntry
from .ocr import _OCR, _get_ocr_engine
from .pdfio import merge_pages, open_pdf
from .prompt import TRIAGE_PROMPT, load_prompt_template, render_prompt
from .response import SAFETY_CATEGORIES, parse_response
from .util import RUN_GEN, STOP, load_json, log, safe_name, save_json, tail_text, write_text_atomic


INLINE_LIMIT = 15 * 1024 * 1024  # 單頁 PDF 超過此大小才改走 Files API


# ============================================================
# 單本書的翻譯流程
# ============================================================
class BookJob:
    def alive(self) -> bool:
        """False 代表這個工作已被「強制停止」作廢，不應再寫入任何東西。"""
        return self.gen == RUN_GEN[0]

    def __init__(self, pdf_path: Path, cfg: Config, km: KeyManager):
        self.gen = RUN_GEN[0]
        self.pdf_path = pdf_path
        self.cfg = cfg
        self.km = km
        self.name = safe_name(pdf_path.stem)  # 結尾有空白的檔名在 Windows 會對不到資料夾
        self.folder = Path(cfg.output_root) / self.name
        self.pages_dir = self.folder / "pages"
        self.glossary_path = self.folder / "glossary.json"
        self.failed_path = self.folder / "failed_pages.json"
        self.output_md = self.folder / f"{self.name}_翻譯.md"
        self.reader: Optional[PdfReader] = None
        self.total = 0
        self.glossary: Dict[str, str] = {}
        self._glossary_lower: Set[str] = set()
        self._text_cache: Dict[int, str] = {}
        self._ocr_cache: Dict[int, str] = {}
        self._ocr_ok: Optional[bool] = None   # None = 尚未檢查
        self._ocr_why = ""
        self._ocr_fail = 0
        self._pdfium = None
        self._warned_full_glossary = False
        self.tokens_in = 0
        self.tokens_out = 0
        self.last_upload_s = 0.0
        self.last_gen_s = 0.0
        if getattr(km, "router", None) is None:
            km.router = ModelRouter.from_config(cfg)  # 同一輪的多本書共用同一個 router（塞車狀態可延續）
        self.router: ModelRouter = km.router
        self.active_model: Optional[str] = None
        self.no_thinking: Set[str] = set()  # 不支援 thinking 設定的模型
        self.no_safety: Set[str] = set()    # 不接受 safety_settings 的模型
        self.prompt_sig = ""                # 目前使用的提示詞指紋（記錄在每頁結果中）
        self.scanned_book = False           # 抽樣判斷：是否為掃描型 PDF（大多數頁面抽不出文字）
        self.skipped: List[int] = []        # 本輪判定為純插圖而略過的頁碼
        self._body_size: Optional[float] = None   # 全書內文字級（標題判斷用）
        self._head_cache: Dict[int, Optional[list]] = {}
        self._outline: Optional[list] = None      # PDF 書籤 [(頁碼, 層級, 標題)]

    # ---------- 路徑 / 狀態 ----------
    def page_path(self, n: int) -> Path:
        return self.pages_dir / f"{n:04d}.json"

    def _prepare(self) -> None:
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        # 舊版（單一 MD、無 pages/）輸出不覆蓋，先備份
        if self.output_md.exists() and not any(self.pages_dir.glob("*.json")):
            legacy = self.output_md.with_name(self.output_md.stem + ".legacy.md")
            if not legacy.exists():
                os.replace(self.output_md, legacy)
                log.warning("偵測到舊版輸出，已備份為 %s（新版從頭以每頁快取重建）", legacy.name)
        self.glossary = {str(k): str(v) for k, v in load_json(self.glossary_path, {}).items()}
        self._glossary_lower = {k.lower() for k in self.glossary}

    def _record_failed(self, n: int, err: Optional[str]) -> None:
        data = load_json(self.failed_path, {"pages": {}})
        pages = data.setdefault("pages", {})
        if err is None:
            pages.pop(str(n), None)
        else:
            pages[str(n)] = err
        save_json(self.failed_path, data)

    # ---------- PDF 內容 ----------
    def native_text(self, n: int) -> str:
        """PDF 本身的文字層（不含 OCR）。"""
        if not 1 <= n <= self.total:
            return ""
        if n not in self._text_cache:
            try:
                text = self.reader.pages[n - 1].extract_text() or ""
            except Exception:
                text = ""
            self._text_cache[n] = text
            while len(self._text_cache) > 6:
                self._text_cache.pop(next(iter(self._text_cache)))
        return self._text_cache[n]

    def page_text(self, n: int) -> str:
        """本頁文字：優先用 PDF 文字層；抽不出來時，用本機 OCR 辨識圖中文字（若有啟用且可用）。"""
        t = self.native_text(n)
        if len(t.strip()) >= 20 or not self._ocr_enabled():
            return t
        return self._ocr_text(n) or t

    # ---------- 原文標題 ----------
    def outline(self) -> List[Tuple[int, int, str]]:
        if self._outline is None:
            self._outline = headings.outline_entries(self.reader)
        return self._outline

    def page_toc(self, n: int) -> List[Tuple[int, str]]:
        return [(lv, title) for page, lv, title in self.outline() if page == n]

    def page_headings(self, n: int) -> Optional[List[Tuple[int, str]]]:
        """本頁原文標題 [(層級, 文字)]；沒有文字層或讀不出字級時回傳 None。"""
        if n not in self._head_cache:
            try:
                if self._body_size is None:  # 全書抽樣最多 30 頁
                    step = max(1, self.total // 30)
                    chunks = []
                    for p in self.reader.pages[::step]:
                        chunks += headings.page_chunks(p)
                    self._body_size = headings.body_size(chunks)
                chunks = headings.page_chunks(self.reader.pages[n - 1])
                usable = self._body_size > 0 and len(self.native_text(n).strip()) >= 20
                self._head_cache[n] = (headings.find_headings(
                    chunks, self._body_size, float(self.reader.pages[n - 1].mediabox.width)) if usable else None)
            except Exception as e:  # 標題判斷失敗不影響翻譯
                log.debug("第 %d 頁標題判斷失敗：%s", n, e)
                self._head_cache[n] = None
        return self._head_cache[n]

    # ---------- 本機 OCR ----------
    def _ocr_enabled(self) -> bool:
        if not self.cfg.use_ocr or _OCR["disabled"]:
            return False
        if self._ocr_ok is None:
            self._ocr_ok, self._ocr_why = ocr.ocr_status(verify=True)  # 外部 Python 要實際啟動一次來確認
            if not self._ocr_ok:
                log.info("🔎 本機 OCR 未啟用：%s（沿用原本的判斷流程）", self._ocr_why)
        return bool(self._ocr_ok)

    def _render_path(self) -> Path:
        unlocked = self.folder / "_unlocked.pdf"
        return unlocked if unlocked.exists() else self.pdf_path

    def _run_ocr(self, n: int) -> str:
        if _OCR.get("backend") == "external":  # 打包版：交給電腦上的 Python 子行程辨識
            return _OCR["ext"].ocr(self._render_path(), n, self.cfg.ocr_scale)
        import importlib  # 動態載入，避免打包 exe 時被靜態分析拖進 numpy / pypdfium2
        np = importlib.import_module("numpy")
        pdfium = importlib.import_module("pypdfium2")
        if self._pdfium is None:
            self._pdfium = pdfium.PdfDocument(str(self._render_path()))
        img = np.array(self._pdfium[n - 1].render(scale=self.cfg.ocr_scale).to_pil().convert("RGB"))
        res = _get_ocr_engine()(img)
        lines = []
        for t, sc in zip(res.txts or [], res.scores or []):
            if t and t.strip() and (sc is None or float(sc) >= 0.5):  # 丟掉信心太低的雜訊
                lines.append(t.strip())
        return "\n".join(lines)

    def _ocr_text(self, n: int) -> str:
        if n in self._ocr_cache:
            return self._ocr_cache[n]
        f = self.folder / "ocr" / f"{n:04d}.txt"
        try:
            if f.exists():
                text = f.read_text(encoding="utf-8")
            else:
                t0 = time.time()
                text = self._run_ocr(n)
                f.parent.mkdir(parents=True, exist_ok=True)
                write_text_atomic(f, text)
                log.info("🔎 第 %d 頁無文字層，OCR 辨識出 %d 字元（%.1fs）", n, len(text), time.time() - t0)
            self._ocr_fail = 0
        except Exception as e:
            self._ocr_fail += 1
            log.warning("⚠️ 第 %d 頁 OCR 失敗（%s: %s）", n, type(e).__name__, str(e)[:100])
            if self._ocr_fail >= 3:
                _OCR["disabled"] = True
                log.warning("⚠️ OCR 連續失敗 3 次，本次執行改為停用 OCR，沿用原本的流程")
            text = ""
        self._ocr_cache[n] = text
        return text

    def _ocr_conclusive_empty(self, n: int) -> bool:
        """OCR 沒辨識到任何文字，或只有頁碼 / 符號（沒有任何字母或文字）。"""
        return len(re.sub(r"[\W\d_]+", "", self._ocr_text(n))) == 0

    def _close_ocr(self) -> None:
        ext = _OCR.get("ext")
        if ext is not None and _OCR.get("backend") == "external":
            ext.close_pdf(self._render_path())
        if self._pdfium is not None:
            try:
                self._pdfium.close()  # Windows 上不關閉的話，之後搬移 PDF 會被檔案鎖住
            except Exception:
                pass
            self._pdfium = None

    def page_bytes(self, n: int) -> bytes:
        writer = PdfWriter()
        writer.add_page(self.reader.pages[n - 1])
        buf = io.BytesIO()
        writer.write(buf)
        return buf.getvalue()

    def _upload_pdf(self, data: bytes):
        client = self.km.client
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(data)
            path = tmp.name
        try:
            f = client.files.upload(file=path, config=types.UploadFileConfig(mime_type="application/pdf"))
            while f.state is not None and f.state.name == "PROCESSING":
                if util.interruptible_sleep(1):
                    break
                f = client.files.get(name=f.name)
            if f.state is not None and f.state.name == "FAILED":
                raise RuntimeError("Files API 處理 PDF 失敗")
            return client, f
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    # ---------- 術語庫 ----------
    def relevant_glossary(self, n: int) -> Dict[str, str]:
        """只帶入「用得到」的術語，避免把整份術語庫塞進每一頁（浪費 token）。
        有文字的頁面：本頁原文中實際出現的術語。
        純圖片頁（抽不出文字）：改看鄰近頁原文與近期譯文，並限制在 glossary_textless_cap 條以內。"""
        text = self.page_text(n)
        if len(text.strip()) >= 20:
            return {k: self.glossary[k] for k in terms.found_terms(text, self.glossary)}  # 不轉小寫：短詞要分大小寫
        return self._glossary_textless(n)

    def _glossary_textless(self, n: int) -> Dict[str, str]:
        total = len(self.glossary)
        cap = max(0, int(self.cfg.glossary_textless_cap))
        if total == 0:
            return {}
        if cap == 0:
            log.info("📎 第 %d 頁無可抽取文字（純圖片頁）：不帶入術語庫（上限設為 0）", n)
            return {}
        picked: Dict[str, str] = {}
        # 1) 前後各 2 頁的原文中出現過的術語
        near = re.sub(r"\s+", " ", " ".join(self.page_text(i) for i in range(n - 2, n + 3) if i != n).lower())
        if near.strip():
            for k, v in self.glossary.items():
                if k.lower() in near:
                    picked[k] = v
        n_near = len(picked)
        # 2) 前 3 頁譯文已經用到的中文譯名（整本都是掃描檔時，靠這個一路延續）
        recent = "".join(load_json(self.page_path(i), {}).get("translation", "") for i in range(max(1, n - 3), n))
        if recent:
            for k, v in self.glossary.items():
                if k not in picked and len(v) >= 2 and v in recent:
                    picked[k] = v
        n_recent = len(picked) - n_near
        # 3) 太少時，補上最近新增的術語（通常是正在出場的人名、地名）
        before = len(picked)
        fill_to = min(cap, 40)
        if len(picked) < fill_to:
            for k, v in reversed(list(self.glossary.items())):
                if len(picked) >= fill_to:
                    break
                picked.setdefault(k, v)
        n_fill = len(picked) - before
        result = dict(list(picked.items())[:cap])
        log.info("📎 第 %d 頁無可抽取文字（純圖片頁）：術語庫改為帶入 %d / %d 條"
                 "（鄰近頁原文 %d、近期譯文 %d、最近新增 %d；上限 %d）",
                 n, len(result), total, n_near, n_recent, n_fill, cap)
        return result

    def _glossary_keys(self) -> set:
        return {glossary.base_key(k) for k in self.glossary}

    def add_terms(self, terms: List[TermEntry]) -> int:
        added = 0
        for t in terms:
            eng, zh = t.english.strip(), t.chinese.strip()
            if not eng or not zh or len(eng.split()) > 4 or len(eng) > 40:
                continue
            if any(ord(c) > 0x2E7F for c in eng):  # 英文欄位不應含中日韓字元
                continue
            # 保留最早的譯名；大小寫、單複數不同視為同一詞；停用的詞不加回
            info = load_json(self.folder / "glossary_review.json", {})
            before = len(info.get("conflicts", []))
            if glossary.register_term(self.glossary, self._glossary_keys(), info, eng, zh) is None:
                continue
            if len(info.get("conflicts", [])) > before:
                save_json(self.folder / "glossary_review.json", info)
                log.info("📘 術語 %s 與既有詞條相近，請到「術語庫」分頁確認", eng)
            self._glossary_lower.add(eng.lower())
            added += 1
        return added

    # ---------- Prompt ----------
    def _continuity(self, n: int) -> str:
        if n <= 1:
            return "（本頁是全書第一頁，請直接從頭翻譯。）"
        en = tail_text(self.page_text(n - 1), 300)
        zh = ""
        prev_file = self.page_path(n - 1)
        if prev_file.exists():
            d = load_json(prev_file, {})
            zh = tail_text(d.get("translation", ""), 300)
            if not en:
                en = d.get("last_english_anchor", "")
        if not en and not zh:
            return "（沒有可用的上一頁資訊，請直接從本頁開頭翻譯。）"
        return (
            f"上一頁（第 {n - 1} 頁）原文結尾（可能夾雜頁尾或頁碼，請忽略這些）：\n「{en or '（無法取得）'}」\n"
            f"上一頁已輸出的譯文結尾：\n「{zh or '（無法取得）'}」\n"
            "若本頁開頭是在承接上一頁尚未結束的句子或段落，請只翻譯尚未被上一頁譯文涵蓋的部分，語氣順接、不要重複；"
            "若本頁從新段落或新標題開始，請忽略以上資訊。"
        )

    def build_prompt(self, n: int, source_text: Optional[str] = None) -> str:
        template, _src = load_prompt_template(self.cfg.prompt_file)
        self.prompt_sig = hashlib.sha1(template.encode("utf-8")).hexdigest()[:8]
        prev_note = ""
        if source_text is None and self.cfg.with_prev_page and n > 1:
            prev_note = f"\n注意：附上的第一份 PDF 是上一頁（第 {n - 1} 頁），僅供理解上下文，請勿翻譯；只翻譯第二份 PDF（第 {n} 頁）。\n"
        values = {
            "page": str(n),
            "prev_note": prev_note,
            "continuity": self._continuity(n),
            "glossary": json.dumps(self.relevant_glossary(n), ensure_ascii=False),
        }
        prompt = render_prompt(template, values) + (headings.toc_prompt_block(self.page_toc(n)) if self.outline()
                                                   else headings.prompt_block(self.page_headings(n)))
        if source_text is not None:  # 純文字模式：沒有附 PDF
            prompt += (f"\n\n【本頁來源改為純文字】這次沒有附 PDF。以下是從 PDF 抽取的第 {n} 頁原文"
                       f"（版面可能散亂，表格與欄位順序可能錯亂，請依內容合理整理）：\n"
                       f"<page_text>\n{source_text}\n</page_text>\n")
        return prompt

    # ---------- 呼叫模型 ----------
    def _build_parts(self, pages: List[int], parts: list, cleanup: list) -> None:
        """把指定頁面做成要送給模型的 PDF 內容（inline 或先上傳 Files API）。"""
        for p in pages:
            data = self.page_bytes(p)
            if self.cfg.transport == "inline" and len(data) <= INLINE_LIMIT:
                parts.append(types.Part.from_bytes(data=data, mime_type="application/pdf"))
            else:
                t_up = time.time()
                client, f = self._upload_pdf(data)
                self.last_upload_s += time.time() - t_up
                parts.append(f)
                cleanup.append((client, f.name))

    def call_model(self, n: int, model: str, mode: str = "pdf"):
        self.last_upload_s = 0.0
        self.last_gen_s = 0.0
        parts, cleanup = [], []
        try:
            if mode == "text":  # 被安全機制攔截時的備援：只送抽取出的文字，不送頁面圖片
                contents = [self.build_prompt(n, source_text=self.page_text(n)[:30000])]
            else:
                pages = [n - 1, n] if (self.cfg.with_prev_page and n > 1) else [n]
                self._build_parts(pages, parts, cleanup)
                contents = [*parts, self.build_prompt(n)]

            kwargs = dict(response_mime_type="application/json", response_schema=PageTranslation)
            if (self.cfg.thinking and self.cfg.thinking.lower() not in ("none", "default")
                    and model not in self.no_thinking):
                kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=self.cfg.thinking)
            if self.cfg.relax_safety and model not in self.no_safety:
                kwargs["safety_settings"] = [types.SafetySetting(category=c, threshold="BLOCK_NONE")
                                             for c in SAFETY_CATEGORIES]

            t_gen = time.time()
            resp = self.km.client.models.generate_content(
                model=model,
                contents=contents,
                config=types.GenerateContentConfig(**kwargs),
            )
            self.last_gen_s = time.time() - t_gen
            return parse_response(resp), getattr(resp, "usage_metadata", None)
        finally:
            for client, name in cleanup:
                try:
                    client.files.delete(name=name)
                except Exception:
                    pass

    def commit_page(self, n: int, result: PageTranslation, usage, model: str, mode: str = "pdf") -> None:
        # 先存術語庫再存頁面：中途當機時，重做該頁是安全的（術語不會重複覆蓋）
        added = self.add_terms(result.new_terms)
        if added:
            save_json(self.glossary_path, self.glossary)
            if len(self.glossary) > self.cfg.glossary_warn:
                log.info("💡 術語庫已有 %d 條；有文字的頁面只帶入本頁相關術語，純圖片頁最多帶入 %d 條", len(self.glossary), self.cfg.glossary_textless_cap)
        extra: dict = {}
        if self.outline():
            names = {p.english.strip().lower(): p.chinese.strip() for p in result.heading_map}
            toc = [{"level": lv, "english": t, "chinese": names.get(t.lower(), "")} for lv, t in self.page_toc(n)]
            before = [lv for page, lv, _t in self.outline() if page < n]
            extra = {"toc": toc, "toc_parent": before[-1] if before else 0}
            missing = headings.apply_toc(result.translation.strip(), toc, extra["toc_parent"])[1]
            if missing:
                log.info("🔠 第 %d 頁找不到這些目錄標題，請對照原文檢查：%s", n, "、".join(missing))
        else:
            heads = self.page_headings(n)
            extra = {"heading_levels": [lv for lv, _t in heads] if heads else []}
            if not headings.apply_levels(result.translation.strip(), extra["heading_levels"])[1]:
                log.info("🔠 第 %d 頁標題數量與原文不同，層級保留模型的結果（可對照原文檢查）", n)
        save_json(self.page_path(n), {
            "page": n,
            "translation": result.translation.strip(),
            **extra,
            "last_english_anchor": result.last_english_anchor.strip(),
            "new_terms": [t.model_dump() for t in result.new_terms],
            "model": model,
            "source": mode,
            "text_source": "ocr" if (len(self.native_text(n).strip()) < 20 and len(self._ocr_cache.get(n, "").strip()) >= 20) else "native",
            "prompt": self.prompt_sig,
            "key_id": self.km.ids[self.km.index],
            "saved_at": datetime.datetime.now().isoformat(timespec="seconds"),
        })
        self._record_failed(n, None)
        if usage is not None:
            self.tokens_in += getattr(usage, "prompt_token_count", 0) or 0
            self.tokens_out += getattr(usage, "candidates_token_count", 0) or 0

    # ---------- 單頁：重試 / 輪替 / 失敗記錄 ----------
    def handle_rate_limit(self, e: Exception, model: str) -> None:
        kind, retry = classify_rate_limit(e)
        km = self.km
        if kind == "daily":
            until = next_daily_reset_ts()
            when = datetime.datetime.fromtimestamp(until).strftime("%m/%d %H:%M")
            log.warning("❄️ %s 在「%s」觸發每日額度上限，冷卻至 %s（其他模型不受影響）", km.label, model, when)
        else:
            wait = min(max(retry or 60.0, 5.0), 300.0) + 1
            until = time.time() + wait
            log.warning("⚠️ %s 在「%s」觸發短期頻率限制，冷卻 %d 秒", km.label, model, int(wait))
        km.cooldown(until, model)
        # 先換成「對這個模型仍可用」的其他 Key；都沒有的話，下一輪 choose_model 會改用備援模型或等待
        old = km.index
        if km.use_ready(model) and km.index != old:
            log.info("🔄 已切換至 %s", km.label)

    def choose_model(self) -> Optional[str]:
        """挑出這次請求要用的模型（依優先順序，且要有可用的 Key）。全部都在冷卻時等待。"""
        r, km = self.router, self.km
        while not STOP.is_set() and self.alive():
            for pool in (r.candidates(), r.chain):  # 先排除「塞車中」的模型；都不行再不管塞車
                for m in pool:
                    if km.use_ready(m):
                        if m != self.active_model:
                            if self.active_model:
                                log.info("🔀 切換模型：%s → %s", self.active_model, m)
                            self.active_model = m
                        return m
            if not km.wait_any_ready(r.chain):
                return None
        return None

    def _next_block_attempt(self, n: int, tried) -> Optional[Tuple[str, str]]:
        """被安全機制攔截後，挑下一個要嘗試的（模型, 模式）。順序：主模型 PDF → 主模型純文字 →
        （若啟用自動切換）備援模型 PDF → 備援模型純文字。最多嘗試 block_max_attempts 種。"""
        if len(tried) >= self.cfg.block_max_attempts:
            return None
        text_ok = self.cfg.text_fallback and len(self.page_text(n).strip()) >= 40
        r = self.router
        for m in (r.chain if r.enabled else [r.primary]):
            for mode in (["pdf", "text"] if text_ok else ["pdf"]):
                if (m, mode) not in tried:
                    return (m, mode)
        return None

    # ---------- 純圖片頁判斷 ----------
    def _estimate_scanned(self) -> None:
        """抽樣最多 20 頁看有多少頁抽得出文字：多數抽不出來 = 掃描型 PDF。"""
        k = min(20, self.total)
        idxs = sorted({1 + int(i * (self.total - 1) / max(k - 1, 1)) for i in range(k)})
        texty = sum(1 for n in idxs if len(self.native_text(n).strip()) >= 20)
        ratio = texty / len(idxs)
        self.scanned_book = ratio < 0.5
        log.info("🧾 抽樣 %d 頁：%d 頁抽得出文字 → 判定為「%s」", len(idxs), texty,
                 "掃描型 PDF（圖片頁直接翻譯，由模型順便判斷是否純插圖）" if self.scanned_book
                 else "文字型 PDF（抽不出文字的頁面先用輕量模型判斷是否純插圖）")

    def _triage_model(self) -> str:
        if self.cfg.triage_model:
            return self.cfg.triage_model
        for m in [self.cfg.model, *self.cfg.fallback_models]:
            if "lite" in m.lower():
                return m
        return self.cfg.model

    def _write_skipped(self, n: int, reason: str, via: str, model: str = "") -> None:
        save_json(self.page_path(n), {
            "page": n, "translation": "", "skipped": "illustration", "reason": reason, "via": via,
            "model": model, "saved_at": datetime.datetime.now().isoformat(timespec="seconds"),
        })
        self._record_failed(n, None)
        self.skipped.append(n)

    def _probe_page(self, n: int) -> Optional[bool]:
        """用輕量模型快速判斷：這一頁是否含有需要翻譯的文字。
        回傳 True = 要翻譯、False = 純插圖（可略過）、None = 無法判斷（照常翻譯）。"""
        model = self._triage_model()
        km = self.km
        if not km.use_ready(model):
            return None
        parts, cleanup = [], []
        try:
            self._build_parts([n], parts, cleanup)
            kwargs = dict(response_mime_type="application/json", response_schema=PageTriage,
                          max_output_tokens=120)
            if self.cfg.relax_safety and model not in self.no_safety:
                kwargs["safety_settings"] = [types.SafetySetting(category=c, threshold="BLOCK_NONE")
                                             for c in SAFETY_CATEGORIES]
            km.wait_turn(self.cfg.min_interval)
            t0 = time.time()
            resp = km.client.models.generate_content(
                model=model, contents=[*parts, TRIAGE_PROMPT], config=types.GenerateContentConfig(**kwargs))
            result = parse_response(resp, PageTriage)
            usage = getattr(resp, "usage_metadata", None)
            self.tokens_in += getattr(usage, "prompt_token_count", 0) or 0
            self.tokens_out += getattr(usage, "candidates_token_count", 0) or 0
            if model in self.router.chain:
                self.router.record_ok(model)
            if not self.alive():
                return None
            if result.translatable:
                log.info("📄 第 %d 頁無可抽取文字，但判定含有文字（%s｜%s｜%.1fs）→ 照常翻譯",
                         n, result.reason or "-", model, time.time() - t0)
                return True
            log.info("🖼 第 %d 頁判定為純插圖（%s｜%s｜%.1fs）→ 略過，不翻譯、不帶術語庫",
                     n, result.reason or "-", model, time.time() - t0)
            self._write_skipped(n, result.reason or "純插圖", "probe", model)
            return False
        except errors.ClientError as e:
            if getattr(e, "code", None) == 429:
                self.handle_rate_limit(e, model)
            log.info("第 %d 頁的圖片判斷失敗（%s），照常翻譯", n, str(e)[:80])
            return None
        except Exception as e:
            log.info("第 %d 頁的圖片判斷失敗（%s: %s），照常翻譯", n, type(e).__name__, str(e)[:80])
            return None
        finally:
            for client, name in cleanup:
                try:
                    client.files.delete(name=name)
                except Exception:
                    pass

    def _maybe_skip_textless(self, n: int) -> bool:
        """抽不出文字的頁面：依「純圖片頁處理」設定決定是否略過。回傳 True = 已略過（不需翻譯）。"""
        mode = self.cfg.image_page_mode
        if mode == "translate" or len(self.page_text(n).strip()) >= 20:
            return False
        if mode == "skip":
            log.info("🖼 第 %d 頁無可抽取文字 → 依設定略過（不呼叫 API）", n)
            self._write_skipped(n, "設定：全部略過純圖片頁", "setting")
            return True
        if self._ocr_enabled() and self.cfg.ocr_trust_empty and self._ocr_conclusive_empty(n):
            seen = self._ocr_text(n).strip()
            log.info("🖼 第 %d 頁 OCR %s → 判定為純插圖，略過（不呼叫 API、不帶術語庫）", n,
                     f"只辨識到「{seen}」（頁碼或符號）" if seen else "沒有辨識到任何文字")
            self._write_skipped(n, "OCR 沒有辨識到文字" + (f"（只有「{seen}」）" if seen else ""), "ocr")
            return True
        if self.scanned_book:  # 掃描型 PDF：直接翻譯，由主請求的 translatable 欄位判斷（省一次請求）
            return False
        return self._probe_page(n) is False

    def _on_congestion(self, model: str) -> bool:
        """記一次伺服器端錯誤；若因此判定塞車且有其他模型可用，回傳 True（呼叫端應立刻換模型重試）。"""
        r = self.router
        if r.record_congestion(model) and r.has_other(model):
            log.warning("🚦 模型 %s 連續伺服器錯誤，判定塞車，%d 分鐘內改用備援模型", model, r.recover // 60)
            return True
        return False

    def mark_failed(self, n: int, err: str) -> str:
        log.error("❌ 第 %d 頁失敗，已記錄並跳過：%s", n, err)
        self._record_failed(n, err)
        return "failed"

    def translate_page(self, n: int) -> str:
        """回傳 'ok' | 'failed' | 'stopped'"""
        cfg, km, r = self.cfg, self.km, self.router
        if self._maybe_skip_textless(n):  # 純插圖：不翻譯、不帶術語庫
            return "ok" if self.alive() else "stopped"
        fails = rate_hits = switches = 0
        last_err = ""
        forced: Optional[Tuple[str, str]] = None   # 被攔截後指定的（模型, 模式）
        tried: Set[Tuple[str, str]] = set()
        while True:
            if STOP.is_set() or not self.alive():
                return "stopped"
            model = mode = None
            if forced is not None:
                if km.use_ready(forced[0]):
                    model, mode = forced
                else:  # 這個組合的 Key 暫時都在冷卻：視為已嘗試，換下一個
                    tried.add(forced)
                    forced = self._next_block_attempt(n, tried)
                    if forced is None:
                        return self.mark_failed(n, f"{last_err}（已嘗試各種備援方式）")
                    continue
            if model is None:
                model, mode = self.choose_model(), "pdf"
                if model is None or not self.alive():
                    return "stopped"
            km.wait_turn(cfg.min_interval)
            if STOP.is_set() or not self.alive():
                return "stopped"
            t0 = time.time()
            try:
                result, usage = self.call_model(n, model, mode)
            except FatalError:
                raise
            except errors.ClientError as e:
                code = getattr(e, "code", None)
                last_err = f"{code}: {str(e)[:200]}"
                if code == 429:
                    rate_hits += 1
                    if rate_hits > cfg.max_rate_limit_retries:
                        return self.mark_failed(n, f"429 處理超過 {cfg.max_rate_limit_retries} 次")
                    self.handle_rate_limit(e, model)
                    continue
                if code in (401, 403) or (code == 400 and "api key" in str(e).lower()):
                    km.bad_key(last_err)
                    continue
                if code == 400 and "thinking" in str(e).lower() and model not in self.no_thinking:
                    self.no_thinking.add(model)
                    log.warning("⚠️ 模型 %s 不支援目前的思考強度設定，改為不指定思考強度後重試", model)
                    continue
                if code == 400 and "safety" in str(e).lower() and model not in self.no_safety:
                    self.no_safety.add(model)
                    log.warning("⚠️ 模型 %s 不接受安全過濾設定，改為不指定後重試", model)
                    continue
                if code == 404:
                    if r.enabled and r.has_other(model):
                        log.warning("⚠️ 找不到模型 %s（404），1 小時內改用其他模型", model)
                        r.congested_until[model] = time.time() + 3600
                        continue
                    raise FatalError(f"找不到模型或資源 (404)，請檢查模型名稱（目前：{model}）：{e}")
                fails += 1
                log.warning("⚠️ 第 %d 頁用戶端錯誤 (%s)，第 %d/%d 次", n, last_err, fails, cfg.max_fails)
            except errors.ServerError as e:
                fails += 1
                last_err = f"{getattr(e, 'code', '5xx')}: {str(e)[:200]}"
                log.warning("⚠️ 伺服器錯誤 (%s)，模型 %s，耗時 %.0fs，第 %d/%d 次",
                            last_err, model, time.time() - t0, fails, cfg.max_fails)
                if self._on_congestion(model):
                    switches += 1
                    if switches >= max(len(r.chain), 2) * 2:
                        return self.mark_failed(n, f"各模型都持續塞車：{last_err}")
                    fails = 0  # 換了模型，重新計算這一頁的重試次數
                    continue
            except BlockedResponse as e:
                last_err = f"被安全機制攔截：{e.reason}"
                log.warning("🛡️ 第 %d 頁被 Google 安全機制攔截（%s｜模型 %s｜%s）", n, e.reason, model,
                            "純文字模式" if mode == "text" else "PDF 模式")
                tried.add((model, mode))
                forced = self._next_block_attempt(n, tried)
                if forced is None:
                    return self.mark_failed(n, f"{last_err}（已嘗試 {len(tried)} 種方式）")
                log.info("🔁 第 %d 頁改用：%s｜%s", n, forced[0], "純文字模式" if forced[1] == "text" else "PDF 模式")
                continue
            except (EmptyResponse, ValueError) as e:  # ValueError 涵蓋 pydantic ValidationError
                fails += 1
                last_err = f"{type(e).__name__}: {str(e)[:200]}"
                log.warning("⚠️ 第 %d 頁輸出無效 (%s)，第 %d/%d 次", n, last_err, fails, cfg.max_fails)
            except Exception as e:  # 網路中斷、逾時等
                fails += 1
                last_err = f"{type(e).__name__}: {str(e)[:200]}"
                log.warning("⚠️ 第 %d 頁發生錯誤 (%s)，第 %d/%d 次", n, last_err, fails, cfg.max_fails)
                log.debug("traceback", exc_info=True)
                if "timeout" in type(e).__name__.lower() and self._on_congestion(model):  # 逾時也視為塞車徵兆
                    fails = 0
                    continue
            else:
                if not self.alive():  # 強制停止後才回來的結果：直接丟棄
                    return "stopped"
                r.record_ok(model)
                if (cfg.image_page_mode == "auto" and not getattr(result, "translatable", True) and not result.translation.strip()
                        and len(self.page_text(n).strip()) < 20):  # 沒有文字層、模型也說沒東西可翻 → 純插圖
                    self.tokens_in += getattr(usage, "prompt_token_count", 0) or 0
                    self.tokens_out += getattr(usage, "candidates_token_count", 0) or 0
                    log.info("🖼 第 %d 頁判定為純插圖（%s）→ 略過（耗時 %.1fs，in=%s）", n, model,
                             time.time() - t0, getattr(usage, "prompt_token_count", "?"))
                    self._write_skipped(n, "模型判定沒有需要翻譯的文字", "main", model)
                    return "ok"
                self.commit_page(n, result, usage, model, mode)
                log.info("✅ 第 %d 頁完成（%s%s｜總 %.1fs｜上傳 %.1fs｜生成 %.1fs｜in=%s out=%s think=%s）", n, model,
                         "｜純文字模式" if mode == "text" else "", time.time() - t0, self.last_upload_s, self.last_gen_s,
                         getattr(usage, "prompt_token_count", "?"), getattr(usage, "candidates_token_count", "?"),
                         getattr(usage, "thoughts_token_count", "?"))
                return "ok"

            if fails >= cfg.max_fails:
                return self.mark_failed(n, last_err)
            if util.interruptible_sleep(min(10 * 2 ** (fails - 1), 120)):
                return "stopped"

    # ---------- 整本流程 ----------
    def merge(self) -> int:
        return merge_pages(self.pages_dir, self.failed_path, self.output_md,
                           join=self.cfg.join_pages, markers=self.cfg.page_markers)

    def run(self) -> str:
        """回傳 'complete' | 'partial' | 'stopped' | 'error'"""
        cfg = self.cfg
        self.folder.mkdir(parents=True, exist_ok=True)
        self._prepare()
        self.reader = open_pdf(self.pdf_path, self.folder)
        if self.reader is None:
            return "error"
        self.total = len(self.reader.pages)
        if self.total == 0:
            log.error("[%s] PDF 沒有任何頁面", self.name)
            return "error"

        for n in sorted(cfg.redo):
            if self.page_path(n).exists():
                if review.backup_edits(self.folder, self.page_path(n)):
                    log.info("第 %d 頁有人工修訂，已備份到 review_backup 資料夾", n)
                self.page_path(n).unlink()
                log.info("已清除第 %d 頁快取，將重新翻譯", n)

        start = max(1, cfg.start)
        end = cfg.end if 0 < cfg.end <= self.total else self.total
        log.info("📖 [%s] 共 %d 頁，本次範圍 %d~%d", self.name, self.total, start, end)
        if self.router.enabled:
            log.info("🔀 自動切換模型已啟用：%s", " → ".join(self.router.chain))
        _tpl, _src = load_prompt_template(cfg.prompt_file)
        log.info("📝 系統提示詞：%s（指紋 %s）", _src, hashlib.sha1(_tpl.encode("utf-8")).hexdigest()[:8])
        if cfg.use_ocr:
            if self._ocr_enabled():
                log.info("🔎 本機 OCR：可用（%s）", self._ocr_why)
        if cfg.image_page_mode == "auto":
            self._estimate_scanned()
        elif cfg.image_page_mode == "skip":
            log.info("🖼 純圖片頁處理：全部略過（抽不出文字的頁面不會呼叫 API）")

        consecutive = 0
        aborted = False
        try:
            for n in range(start, end + 1):
                if STOP.is_set() or not self.alive():
                    break
                if self.page_path(n).exists():
                    continue
                done = sum(1 for i in range(1, self.total + 1) if self.page_path(i).exists())
                log.info("⏳ [%s] 第 %d/%d 頁（已完成 %d）", self.name, n, self.total, done)
                status = self.translate_page(n)
                if status == "ok":
                    consecutive = 0
                elif status == "failed":
                    consecutive += 1
                    if consecutive >= cfg.max_consecutive_fails:
                        log.error("連續 %d 頁失敗，疑似系統性問題，中止本書。", consecutive)
                        aborted = True
                        break
                else:
                    break
        finally:
            self._close_ocr()
            if self.alive():
                count = self.merge()
                log.info("📝 已合併 %d 頁 → %s", count, self.output_md)
                if self.skipped:
                    log.info("🖼 本輪判定為純插圖而略過 %d 頁：%s。若有誤判，把「純圖片頁處理」改成「全部翻譯」後對該頁強制重翻即可。",
                             len(self.skipped), ", ".join(str(i) for i in sorted(self.skipped)))

        all_done = all(self.page_path(i).exists() for i in range(1, self.total + 1))
        if STOP.is_set() or not self.alive():
            return "stopped"
        if all_done:
            log.info("🎉 [%s] 全文翻譯完成！", self.name)
            try:
                if cfg.move_pdf and self.pdf_path.resolve().parent != self.folder.resolve():
                    shutil.move(str(self.pdf_path), str(self.folder / self.pdf_path.name))
                    log.info("原始 PDF 已移入 %s/", self.folder)
                (self.folder / "_unlocked.pdf").unlink(missing_ok=True)
            except Exception as e:
                log.warning("整理檔案時發生問題：%s", e)
            return "complete"
        if aborted:
            return "error"
        log.info("[%s] 尚有頁面未完成（指定範圍或有失敗頁），PDF 原檔保留在原位置。", self.name)
        return "partial"
