"""整理文字、表格操作、預覽解析、單一 Markdown 檔。"""
import sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests" / "stubs"), str(ROOT)]
from trpg import mdtext as M
from trpg.review_extra import MdFile

def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)

ok(M.join_lines("這是一\n行。\n\n- 甲\n- 乙\n# 標\n內文\nthe long\nline") == "這是一行。\n\n- 甲\n- 乙\n# 標\n內文the long line", "合併斷行")
ok(M.squeeze_spaces("  甲  乙   ab  cd ") == "  甲乙 ab cd", "刪多餘空格")
ok(M.fullwidth_punct("好, 對. 1.5 (中文) a, b [連](http://a.b)") == "好，對。1.5 （中文） a, b [連](http://a.b)", "標點轉全形")
t = ["| a | b |", "| --- | --- |", "| 1 | 2 |"]
ok(M.edit_table(t, 2, 0, "row_below")[-1] == "|  |  |", "表格插入列")
ok(M.edit_table(t, 2, 1, "col_delete") == ["| a |", "| --- |", "| 1 |"], "表格刪除欄")
ok(M.edit_table(t, 0, 1, "align_center")[1] == "| --- | :---: |", "表格對齊")
b = M.blocks("## 標**粗**\n<!-- 隱藏 -->\n~~刪~~\n|a|\n|-|\n|1|")
ok(b[0][1] == [("標", ("h2",)), ("粗", ("h2", "bold"))] and b[2][1] == [("刪", ("strike",))] and b[3] == ("table", [["a"], ["1"]]), "預覽解析")
p = Path(tempfile.mkdtemp()) / "a.md"; p.write_bytes(b"\xef\xbb\xbf  x\r\ny\r\n")
f = MdFile(p)
ok(not f.save(1, "  x\ny") and f.save(1, "  x\nz") and p.read_bytes() == b"  x\r\nz\r\n" and f.undo_path.read_bytes().endswith(b"y\r\n"), "單檔：保留換行與原檔備份")

from trpg.review import count_text, replace_text
big = "![][image1]\n\n[image1]: <data:image/png;base64," + "QUJD" * 5000 + ">"
store = []; folded = M.fold_images(big, store)
ok(len(folded) < 80 and M.unfold_images(folded, store) == big, "內嵌圖片摺疊後能原樣還原")
ok(count_text(big, "QUJD") == 0 and replace_text(big, "QUJD", "x") == big and replace_text(big, "image1", "p").count("QUJD") == 5000, "取代不動圖片資料")
ok([b for b in M.blocks(folded) if b[0] == "image"] == [("image", "", folded.split("<")[1][:-1])], "參照式圖片")
ok(M.blocks("前 ![貓](http://a/b.png) 後")[1] == ("image", "貓", "http://a/b.png"), "行內網址圖片")
ok(M.inline(r"1\. 甲\- `a\.b`") == [("1. 甲- ", ()), ("a\\.b", ("code",))], "預覽去掉跳脫反斜線")
