# -*- coding: utf-8 -*-
"""命令列入口：參數解析、Key 載入、逐本書執行。"""
from __future__ import annotations
import argparse
import glob
import logging
import os
import signal
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from . import __version__, settings as trpg_settings
from .job import BookJob
from .keys import KeyManager
from .models import Config, FatalError
from .ocr import shutdown_ocr
from .pdfio import merge_pages
from .prompt import PROMPT_FILE_NAME, default_prompt_file_text, default_prompt_path
from .util import STOP, load_json, log, parse_page_spec, safe_name, write_text_atomic


# ============================================================
# 進入點
# ============================================================
def load_api_keys() -> List[str]:
    raw = os.environ.get("GEMINI_API_KEYS", "")
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    if not keys:
        log.error("找不到 API 金鑰。請設定環境變數 GEMINI_API_KEYS（多組以半形逗號分隔），例如：")
        log.error('    export GEMINI_API_KEYS="key1,key2,key3"')
        sys.exit(1)
    return keys


def setup_logging() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    log.setLevel(logging.DEBUG)
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    logfile = logging.FileHandler("translator.log", encoding="utf-8")
    logfile.setLevel(logging.DEBUG)
    logfile.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(console)
    log.addHandler(logfile)


def _sigint(sig, frame):
    if not STOP.is_set():
        print()
        log.warning("🛑 收到中止訊號，完成當前動作後安全存檔（再按一次 Ctrl+C 強制結束）")
        STOP.set()
    else:
        print("\n強制結束。")
        sys.exit(130)


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="TRPG 規則書 PDF 逐頁翻譯工具 v2")
    p.add_argument("--version", action="version", version=f"TRPG_Translator {__version__}")
    p.add_argument("--pdf", nargs="*", help="指定 PDF 檔（可用萬用字元）；預設為目前資料夾所有 *.pdf")
    p.add_argument("--start", type=int, default=1, help="起始頁（需搭配單一 PDF）")
    p.add_argument("--end", type=int, default=0, help="結束頁，0 = 到最後一頁（需搭配單一 PDF）")
    p.add_argument("--redo", default="", help="強制重翻的頁碼，例如 '5,8-10'（需搭配單一 PDF）")
    p.add_argument("--prompt-file", default="", help=f"系統提示詞檔（預設：引擎同資料夾的 {PROMPT_FILE_NAME}；不存在就用內建預設）")
    p.add_argument("--write-default-prompt", action="store_true", help="把內建預設提示詞寫成檔案（已存在則不覆蓋）後離開")
    p.add_argument("--merge-only", action="store_true", help="不呼叫 API，只用 pages/ 快取重新產生 Markdown")
    trpg_settings.add_cli_arguments(p, Config)  # 其餘所有設定的參數，都由 trpg_settings.SETTINGS 自動產生
    return p.parse_args(argv)


def resolve_pdfs(patterns: Optional[List[str]]) -> List[Path]:
    if not patterns:
        patterns = ["*.pdf"]
    found: List[str] = []
    for pat in patterns:
        matches = glob.glob(pat)
        found.extend(matches if matches else ([pat] if os.path.isfile(pat) else []))
    seen, result = set(), []
    for f in found:
        rp = os.path.abspath(f)
        if rp not in seen:
            seen.add(rp)
            result.append(Path(f))
    return result


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.write_default_prompt:
        target = Path(args.prompt_file) if args.prompt_file else default_prompt_path()
        if target.exists():
            print(f"已存在，未覆蓋：{target}")
        else:
            write_text_atomic(target, default_prompt_file_text())
            print(f"已建立：{target}")
        return 0
    setup_logging()
    signal.signal(signal.SIGINT, _sigint)

    cfg = Config(
        start=args.start, end=args.end, prompt_file=args.prompt_file,
        redo=parse_page_spec(args.redo) if args.redo else set(),
        **trpg_settings.config_kwargs_from_args(args, Config),  # 其餘設定由設定宣告轉換
    )

    # ---- 只重組 Markdown ----
    if args.merge_only:
        wanted = {safe_name(Path(p).stem) for p in (args.pdf or [])}
        for d in sorted(Path(".").iterdir()):
            if d.is_dir() and (d / "pages").is_dir() and (not wanted or d.name in wanted):
                n = merge_pages(d / "pages", d / "failed_pages.json", d / f"{d.name}_翻譯.md",
                                join=cfg.join_pages, markers=cfg.page_markers)
                log.info("📝 [%s] 已合併 %d 頁", d.name, n)
        return 0

    pdfs = resolve_pdfs(args.pdf)
    if not pdfs:
        log.info("📭 找不到任何 PDF 檔案。")
        return 0
    if (cfg.start > 1 or cfg.end > 0 or cfg.redo) and len(pdfs) != 1:
        log.error("--start / --end / --redo 只能搭配單一 PDF，請用 --pdf 指定檔案（目前有 %d 個）。", len(pdfs))
        return 2

    km = KeyManager(load_api_keys(), cfg.start_key - 1, cfg.timeout)
    log.info("✨ 模型 %s 啟動，共 %d 把 Key（從 %s 開始），%d 個 PDF", cfg.model, len(km.keys), km.label, len(pdfs))

    summary: List[Tuple[str, str]] = []
    exit_code = 0
    for pdf in pdfs:
        if STOP.is_set():
            break
        job = BookJob(pdf, cfg, km)
        try:
            status = job.run()
        except FatalError as e:
            log.error("💥 致命錯誤，中止：%s", e)
            exit_code = 1
            break
        summary.append((job.name, status))
        if job.tokens_in or job.tokens_out:
            log.info("📊 [%s] 本次 token 用量：in=%d out=%d", job.name, job.tokens_in, job.tokens_out)
        failed = load_json(job.failed_path, {}).get("pages", {})
        if failed:
            log.warning("⚠️ [%s] 失敗頁：%s（重新執行即會自動重試）", job.name, ", ".join(sorted(failed, key=int)))

    shutdown_ocr()
    log.info("🏁 結束。結果：%s", "；".join(f"{n}={s}" for n, s in summary) or "（無）")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
