# -*- coding: utf-8 -*-
"""本機 OCR（選用）：內建 RapidOCR，或透過電腦上的 Python 子行程執行。"""
from __future__ import annotations
import hashlib
import json
import logging
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# ============================================================
# 本機 OCR（選用）：辨識圖片頁中的文字
# ============================================================
_OCR: Dict[str, object] = {"engine": None, "disabled": False, "backend": None, "ext": None}


# 外部 OCR 子行程用的小程式（內嵌在這裡，執行時寫到暫存資料夾）。
# 打包成 exe 後，exe 看不到電腦上 Python 裝的套件，所以改成「呼叫電腦上的 Python 來跑 OCR」：
# 這個子行程常駐，模型只載入一次；溝通用單行 JSON（純 ASCII，避免編碼問題）。
OCR_WORKER_SOURCE = r"""
import sys, json
def main():
    proto = sys.stdout
    sys.stdout = sys.stderr            # 套件偷偷印的東西不能混進通訊用的 stdout
    def send(obj):
        proto.write(json.dumps(obj) + "\n"); proto.flush()
    try:
        import numpy as np, pypdfium2 as pdfium, logging
        from rapidocr import RapidOCR
        eng = RapidOCR()
        logging.getLogger("RapidOCR").setLevel(logging.WARNING)
    except Exception as e:
        send({"ready": False, "error": type(e).__name__ + ": " + str(e)}); return
    send({"ready": True})
    docs = {}
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            cmd = req.get("cmd", "ocr")
            if cmd == "quit":
                break
            if cmd == "close":
                d = docs.pop(req["pdf"], None)
                if d is not None:
                    d.close()
                send({"ok": True}); continue
            path = req["pdf"]
            if path not in docs:
                docs[path] = pdfium.PdfDocument(path)
            img = np.array(docs[path][req["page"] - 1].render(scale=req.get("scale", 1.5)).to_pil().convert("RGB"))
            res = eng(img)
            lines = [t.strip() for t, sc in zip(res.txts or [], res.scores or [])
                     if t and t.strip() and (sc is None or float(sc) >= 0.5)]
            send({"ok": True, "text": "\n".join(lines)})
        except Exception as e:
            send({"ok": False, "error": type(e).__name__ + ": " + str(e)})
main()
"""


def _clean_env() -> Dict[str, str]:
    """給子行程用的乾淨環境：拿掉 PyInstaller 打包後留下的變數，避免干擾電腦上的 Python。"""
    env = dict(os.environ)
    for k in list(env):
        if k in ("PYTHONHOME", "PYTHONPATH") or k.startswith(("_PYI_", "_MEIPASS")):
            env.pop(k, None)
    for lib in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        if lib + "_ORIG" in env:
            env[lib] = env.pop(lib + "_ORIG")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class ExternalOcr:
    """透過「電腦上另外安裝的 Python」執行 OCR 的常駐子行程。"""

    def __init__(self, cmd: List[str]):
        self.cmd = cmd
        self.proc: Optional["subprocess.Popen"] = None
        self.q: "queue.Queue" = queue.Queue()
        self._log = None

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def label(self) -> str:
        return " ".join(self.cmd)

    @staticmethod
    def _reader(proc, q) -> None:
        for raw in iter(proc.stdout.readline, b""):
            q.put(raw.decode("utf-8", "replace"))
        q.put(None)  # 行程結束

    def _recv(self, timeout: float) -> dict:
        try:
            line = self.q.get(timeout=timeout)
        except queue.Empty:
            self.shutdown()
            raise RuntimeError(f"OCR 子行程 {timeout:.0f} 秒沒有回應，已終止")
        if line is None:
            raise RuntimeError("OCR 子行程已結束（請確認那個 Python 已安裝 rapidocr、onnxruntime、pypdfium2）")
        return json.loads(line)

    def _send(self, obj: dict) -> None:
        self.proc.stdin.write((json.dumps(obj) + "\n").encode("ascii"))
        self.proc.stdin.flush()

    def ensure(self, timeout: float = 240) -> None:
        """啟動子行程並等它載入完模型。"""
        if self.alive():
            return
        script = Path(tempfile.gettempdir()) / f"trpg_ocr_worker_{hashlib.sha1(OCR_WORKER_SOURCE.encode()).hexdigest()[:8]}.py"
        if not script.exists():
            script.write_text(OCR_WORKER_SOURCE, encoding="utf-8")
        self._log = open(Path(tempfile.gettempdir()) / "trpg_ocr_worker.log", "wb")
        kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # 不要跳出黑色視窗
        self.q = queue.Queue()
        self.proc = subprocess.Popen(self.cmd + ["-u", str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self._log, env=_clean_env(), **kw)
        threading.Thread(target=self._reader, args=(self.proc, self.q), daemon=True).start()
        try:
            msg = self._recv(timeout)
        except Exception:
            self.shutdown()
            raise
        if not msg.get("ready"):
            self.shutdown()
            raise RuntimeError(msg.get("error", "OCR 子行程啟動失敗"))

    def ocr(self, pdf, page: int, scale: float, timeout: float = 180) -> str:
        self.ensure()
        self._send({"pdf": str(pdf), "page": int(page), "scale": float(scale)})
        resp = self._recv(timeout)
        if not resp.get("ok"):
            raise RuntimeError(resp.get("error", "OCR 失敗"))
        return resp.get("text", "")

    def close_pdf(self, pdf) -> None:
        """請子行程放開這個 PDF（Windows 上不放開的話，之後搬移檔案會被鎖住）。"""
        if self.alive():
            try:
                self._send({"cmd": "close", "pdf": str(pdf)})
                self._recv(10)
            except Exception:
                pass

    def shutdown(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.stdin.write(b'{"cmd": "quit"}\n')
                proc.stdin.flush()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._log is not None:
            try:
                self._log.close()
            except Exception:
                pass
            self._log = None


def _inproc_ok() -> bool:
    """本程式自己的 Python 環境裡，是否裝好 OCR 套件。"""
    import importlib.util as iu
    return all(iu.find_spec(m) is not None for m in ("rapidocr", "pypdfium2", "onnxruntime", "numpy"))


def _ocr_python_candidates() -> List[List[str]]:
    """電腦上可能裝了 OCR 套件的 Python（依序嘗試）。"""
    cands: List[List[str]] = []
    env = os.environ.get("TRPG_OCR_PYTHON")
    if env:
        cands.append([env])
    venv = Path.home() / "Library" / "Application Support" / "TRPG_Translator" / "venv" / "bin" / "python"
    if venv.exists():  # macOS：啟動工具用的專用環境
        cands.append([str(venv)])
    names = [["py", "-3"], ["python"], ["python3"]] if sys.platform == "win32" else [["python3"], ["python"]]
    for c in names:
        if shutil.which(c[0]):
            cands.append(c)
    return cands


def ocr_status(verify: bool = False) -> Tuple[bool, str]:
    """檢查本機 OCR 能不能用。回傳 (可用, 說明)。
    verify=False：只做便宜的檢查（不啟動任何行程）；verify=True：實際啟動並確認外部 Python 的 OCR 能載入。"""
    if _inproc_ok():
        _OCR["backend"] = "inproc"
        return True, "RapidOCR"
    ext = _OCR.get("ext")
    if ext is not None and ext.alive():
        _OCR["backend"] = "external"
        return True, f"RapidOCR（透過電腦上的 Python：{ext.label()}）"
    cands = _ocr_python_candidates()
    hint = "（pip install rapidocr onnxruntime pypdfium2）"
    if not cands:
        return False, "缺少套件：rapidocr, pypdfium2, onnxruntime, numpy" + hint
    if not verify:
        return True, f"找到電腦上的 Python（{' '.join(cands[0])}），開始翻譯時會確認它是否已安裝 OCR 套件"
    last = ""
    for cmd in cands:
        cand = ExternalOcr(cmd)
        try:
            cand.ensure()
        except Exception as e:
            last = f"{' '.join(cmd)}：{str(e)[:120]}"
            continue
        _OCR["ext"], _OCR["backend"] = cand, "external"
        return True, f"RapidOCR（透過電腦上的 Python：{cand.label()}）"
    return False, f"電腦上的 Python 沒有可用的 OCR 套件（{last}）" + hint


def shutdown_ocr() -> None:
    """結束外部 OCR 子行程（翻譯全部結束、關閉程式時呼叫）。"""
    ext = _OCR.get("ext")
    if ext is not None:
        ext.shutdown()
    _OCR["ext"] = None
    _OCR["backend"] = None


def _get_ocr_engine():
    if _OCR["engine"] is None:
        # 用 importlib 動態載入：PyInstaller 的靜態分析看不到，打包 exe 時不會把 OCR 套件整串拖進去
        import importlib
        _OCR["engine"] = importlib.import_module("rapidocr").RapidOCR()
    logging.getLogger("RapidOCR").setLevel(logging.WARNING)  # 預設每次都印好幾行 INFO，太吵
    return _OCR["engine"]
