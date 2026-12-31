# -*- coding: utf-8 -*-
"""TRPG 規則書 PDF 逐頁翻譯引擎（套件）。

各模組分工見 docs/MAP.md。這裡把常用名稱重新匯出，所以 `import trpg as engine` 後，
`engine.Config`、`engine.BookJob`、`engine.STOP` 等寫法都和單檔時代相同。
"""
from __future__ import annotations

__version__ = "2.23.0"

try:  # 讀取專案根目錄的 .env（若有安裝 python-dotenv）
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from google.genai import errors, types  # noqa: E402,F401  （舊程式與測試以 engine.errors / engine.types 取用）
from pypdf import PdfReader, PdfWriter  # noqa: E402,F401
from . import settings, util, models, keys, response, ocr, prompt, headings, review, mdtext, review_extra, pdfannot, pdfview, terms, glossary, proofread, modellist, pdfio, job, cli  # noqa: E402,F401
from .util import (
    RUN_GEN,
    STOP,
    _INVALID_NAME_CHARS,
    abort_all,
    interruptible_sleep,
    load_json,
    log,
    parse_page_spec,
    safe_name,
    save_json,
    tail_text,
    write_text_atomic,
)
from .models import (
    BlockedResponse,
    Config,
    EmptyResponse,
    FatalError,
    PageTranslation,
    PageTriage,
    TermEntry,
)
from .keys import (
    BAD_KEY_COOLDOWN,
    KEY_STATUS_FILE,
    KeyManager,
    ModelRouter,
    classify_rate_limit,
    next_daily_reset_ts,
)
from .pdfio import (
    _END_PUNCT,
    _STRUCT_START,
    _looks_split,
    merge_pages,
    open_pdf,
)
from .response import (
    BLOCK_REASONS,
    SAFETY_CATEGORIES,
    _enum_name,
    parse_response,
)
from .ocr import (
    ExternalOcr,
    OCR_WORKER_SOURCE,
    _OCR,
    _clean_env,
    _get_ocr_engine,
    _inproc_ok,
    _ocr_python_candidates,
    ocr_status,
    shutdown_ocr,
)
from .prompt import (
    DEFAULT_PROMPT_TEMPLATE,
    PROMPT_FILE_HEADER,
    PROMPT_FILE_NAME,
    PROMPT_PLACEHOLDERS,
    PROMPT_REQUIRED,
    TRIAGE_PROMPT,
    _PLACEHOLDER_RE,
    _PROMPT_CACHE,
    _PROMPT_WARNED,
    default_prompt_file_text,
    default_prompt_path,
    load_prompt_template,
    render_prompt,
    strip_prompt_comments,
    validate_prompt,
)
from .job import (
    BookJob,
    INLINE_LIMIT,
)
from .cli import (
    _sigint,
    load_api_keys,
    main,
    parse_args,
    resolve_pdfs,
    setup_logging,
)
