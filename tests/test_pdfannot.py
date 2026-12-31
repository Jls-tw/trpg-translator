"""PDF 標記讀寫：原檔不動、新增／修改／刪除。環境沒有 pypdf 時略過。"""
import sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import importlib.util as u
try:
    import pypdf
except ImportError:
    print("PASS 略過（沒有 pypdf）"); sys.exit(0)
spec = u.spec_from_file_location("pdfannot", ROOT / "trpg" / "pdfannot.py"); A = u.module_from_spec(spec); spec.loader.exec_module(A)

def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)

d = Path(tempfile.mkdtemp()); src = d / "a.pdf"
w = pypdf.PdfWriter(); w.add_blank_page(200, 200); w.write(src); before = src.read_bytes()
out = A.annotated_path(d, src)
A.add_highlight(src, out, 1, [(10, 100, 90, 112)], "#ffeb3b", "附註")
a = A.read(out)[1][0]
ok(src.read_bytes() == before and a["kind"] == "/Highlight" and a["text"] == "附註" and a["ours"] and a["quads"] == [(10.0, 100.0, 90.0, 112.0)], "新增螢光，原檔不動")
A.add_note(out, out, 1, 50, 50, "#ffeb3b", "便利貼")
A.update(out, out, 1, 0, text="改過", color="#a5d6a7")
r = A.read(out)[1]
ok([x["text"] for x in r] == ["改過", "便利貼"] and r[0]["color"] == "#a5d6a7", "修改附註與顏色")
A.delete(out, out, 1, 0)
ok([x["text"] for x in A.read(out)[1]] == ["便利貼"] and A.annotated_path(d, out) == out, "刪除")
