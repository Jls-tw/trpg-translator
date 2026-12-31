# -*- coding: utf-8 -*-
"""原文頁面顯示：pypdfium2 不打包進程式，需要時下載固定版本並核對雜湊。只用 Tk 就能顯示（PPM），不需 Pillow。"""
from __future__ import annotations
import hashlib
import importlib
import io
import platform
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import List, Tuple

VERSION = "5.9.0"
_BASE = "https://files.pythonhosted.org/packages/"
_WHEELS = {  # 平台: (網址路徑, 檔名後段, sha256)
    "win_amd64": ("da/0c/22e5fc035ad1594b44f265bc0a59ae34d377bc2ea74a92793e7a674bf96d", "win_amd64",
                  "06508c33b9772cf3878e48364c6e14c70cefc18a3abd6983ac9f338da9305275"),
    "win_arm64": ("11/e3/cf1711add7add22a17f7c7633cd795edc92f17ab7bdf1930493ae0f56680", "win_arm64",
                  "565ddfc98795fd2f6054b544ee9791d7b9032f9cf77a57891b6e501fafd0ef3f"),
    "mac_arm64": ("01/47/e843fb895a891438b3f8c6d834fdc9c19183cd60980fc9325429d5c01505", "macosx_11_0_arm64",
                  "6c4fbe3a7190b329c526358fb2855d797f7b74b5ecfc61d19657ef20bcebc108"),
    "mac_x86_64": ("35/bd/f5e6afd556f97fcaa2bec4cb04669664c166028fc2a059bd65447c852b43", "macosx_11_0_x86_64",
                   "e93f0cf440169a3e445e6fbd06c803877e7418f3e13254287875cb67f208bb5a"),
    "linux_x86_64": ("1d/f6/2dde4656750c4a6da99e1f070ca09d2b5a9d68186b42e711a1a3e5b1cb32",
                     "manylinux_2_17_x86_64.manylinux2014_x86_64",
                     "7ce3a3dd23ec0adaa079d8be54565ba2aa2f6060e76a4989cd42dabc163d74ee"),
}


def platform_key() -> str:
    arm = platform.machine().lower() in ("arm64", "aarch64")
    if sys.platform == "win32":
        return "win_arm64" if arm else "win_amd64"
    if sys.platform == "darwin":
        return "mac_arm64" if arm else "mac_x86_64"
    return "linux_x86_64"


def lib_dir(app_dir: Path) -> Path:
    return Path(app_dir) / "libs" / f"pypdfium2-{VERSION}-{platform_key()}"


def load(app_dir: Path):
    """回傳 pypdfium2 模組；沒有就回傳 None。"""
    d = lib_dir(app_dir)
    if d.is_dir() and str(d) not in sys.path:
        sys.path.append(str(d))
    try:
        importlib.invalidate_caches()
        return importlib.import_module("pypdfium2")  # 動態載入，避免被打包進 exe
    except Exception:
        return None


def download(app_dir: Path) -> None:
    """下載並解壓到 app_dir/libs；雜湊不符或失敗時丟出例外。"""
    path, tag, digest = _WHEELS[platform_key()]
    url = f"{_BASE}{path}/pypdfium2-{VERSION}-py3-none-{tag}.whl"
    try:
        import httpx  # google-genai 的相依套件，自帶憑證（打包的 Mac App 用系統憑證常失敗）
        r = httpx.get(url, follow_redirects=True, timeout=120)
        r.raise_for_status()
        blob = r.content
    except ImportError:
        with urllib.request.urlopen(url, timeout=120) as r:
            blob = r.read()
    if hashlib.sha256(blob).hexdigest() != digest:
        raise RuntimeError("下載的檔案雜湊不符，已放棄安裝")
    final = lib_dir(app_dir)
    tmp = final.with_name(final.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    zipfile.ZipFile(io.BytesIO(blob)).extractall(tmp)
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)


class Document:
    def __init__(self, pdfium, path: Path):
        self.doc = pdfium.PdfDocument(Path(path).read_bytes())  # 讀進記憶體，不鎖住檔案

    def __len__(self) -> int:
        return len(self.doc)

    def render(self, n: int, width: int) -> Tuple[bytes, float]:
        """第 n 頁（1 起算）→（PPM 影像資料, 縮放倍率）。"""
        page = self.doc[n - 1]
        scale = width / page.get_size()[0]
        bm = page.render(scale=scale, rev_byteorder=True)
        w, h, stride, ch = bm.width, bm.height, bm.stride, bm.n_channels
        raw = bytes(bm.buffer)
        rgb = bytearray(w * h * 3)
        for y in range(h):
            row = raw[y * stride: y * stride + w * ch]
            for c in range(3):
                rgb[y * w * 3 + c: (y + 1) * w * 3: 3] = row[c::ch]
        return b"P6 %d %d 255\n" % (w, h) + bytes(rgb), scale

    def has_text(self, n: int) -> bool:
        return self.doc[n - 1].get_textpage().count_chars() > 0

    # ---------- 座標（影像 ↔ PDF，含裁切框與旋轉） ----------
    def to_view(self, n: int, x: float, y: float, scale: float):
        page = self.doc[n - 1]
        left, bottom, right, top = page.get_bbox()
        rot = page.get_rotation() % 360
        vx, vy = {0: (x - left, top - y), 90: (y - bottom, x - left),
                  180: (right - x, y - bottom), 270: (top - y, right - x)}[rot]
        return vx * scale, vy * scale

    def to_pdf(self, n: int, vx: float, vy: float, scale: float):
        page = self.doc[n - 1]
        left, bottom, right, top = page.get_bbox()
        rot = page.get_rotation() % 360
        x, y = vx / scale, vy / scale
        return {0: (left + x, top - y), 90: (left + y, bottom + x),
                180: (right - x, bottom + y), 270: (right - y, top - x)}[rot]

    def view_box(self, n: int, rect, scale: float):
        a, b = self.to_view(n, rect[0], rect[1], scale), self.to_view(n, rect[2], rect[3], scale)
        return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])

    # ---------- 選字 ----------
    def _textpage(self, n: int):
        if getattr(self, "_tp", (0,))[0] != n:
            self._tp = (n, self.doc[n - 1].get_textpage())
        return self._tp[1]

    def char_at(self, n: int, x: float, y: float):
        return self._textpage(n).get_index(x, y, 8, 8)

    def count_chars(self, n: int) -> int:
        return self._textpage(n).count_chars()

    def text_range(self, n: int, start: int, count: int) -> str:
        return self._textpage(n).get_text_range(start, count).replace("\r\n", "\n").replace("\ufffe", "-")

    def range_rects(self, n: int, start: int, count: int) -> list:
        tp = self._textpage(n)
        return [tp.get_rect(i) for i in range(tp.count_rects(start, count))]

    def search_all(self, n: int, word: str) -> list:
        """不分大小寫搜尋，回傳 [(字元起點, 字數)]，索引與選字用的一致。"""
        if not self.count_chars(n):
            return []
        searcher = self._textpage(n).search(word, match_case=False)
        hits = []
        while True:
            hit = searcher.get_next()
            if not hit:
                return hits
            hits.append(hit)

    def area_text(self, n: int, rect) -> str:
        return self._textpage(n).get_text_bounded(*rect).replace("\r\n", "\n")

    def word_at(self, n: int, index: int):
        """回傳包含 index 的單字範圍 (start, count)。"""
        total = self.count_chars(n)
        ch = lambda i: self.text_range(n, i, 1)
        a = b = index
        while a > 0 and (ch(a - 1).isalnum() or ch(a - 1) in "'’-"):
            a -= 1
        while b + 1 < total and (ch(b + 1).isalnum() or ch(b + 1) in "'’-"):
            b += 1
        return a, b - a + 1

    def find(self, n: int, term: str, scale: float) -> List[Tuple[float, float, float, float]]:
        """term 在第 n 頁出現的位置（影像座標）。"""
        tp = self._textpage(n)
        searcher = tp.search(term, match_case=False, match_whole_word=True)
        boxes = []
        while True:
            hit = searcher.get_next()
            if not hit:
                return boxes
            for i in range(tp.count_rects(*hit)):
                boxes.append(self.view_box(n, tp.get_rect(i), scale))
