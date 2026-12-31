"""修訂資料層：儲存、復原、全書取代、合併優先序、重翻備份。"""
import json, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests" / "stubs"), str(ROOT)]
from trpg.review import Book, backup_edits
from trpg.pdfio import merge_pages

def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)

d = Path(tempfile.mkdtemp()) / "書"; (d / "pages").mkdir(parents=True)
b = Book(d)
b.page_file(1).write_text(json.dumps({"page": 1, "translation": "## 專長\n\n內文", "heading_levels": [1]}), encoding="utf-8")
read = lambda: b.load(1)
ok(b.status(1) == "todo" and b.status(2) == "missing", "頁面狀態")
ok(not b.save(1, "# 專長\n\n內文"), "內容沒變不寫入")
ok(b.save(1, "## 特長\n\n內文") and read()["translation"] == "## 專長\n\n內文" and b.status(1) == "edited", "修訂另存，機器原譯不動")
merge_pages(b.pages_dir, b.failed_path, b.output_md)
ok(b.output_md.read_text(encoding="utf-8").startswith("## 特長"), "合併用修訂版且不改層級")
ok(b.undo(1) and "edited" not in read(), "復原上次儲存")
ok(b.replace_all("專長", "特長") == 1 and "特長" in read()["edited"], "全書取代")
ok(b.undo_replace() == 1 and "edited" not in read(), "復原取代")
ok(b.save(2, "手動填入") and b.load(2)["translation"] == "", "缺譯頁可手動填入")
ok(backup_edits(d, b.page_file(2)) and list((d / "review_backup").glob("0002_*.json")), "重翻前備份修訂")
b.page_file(3).write_text("{壞掉", encoding="utf-8")
try:
    b.save(3, "x"); ok(False, "損壞的檔案不覆寫")
except ValueError:
    ok(True, "損壞的檔案不覆寫")
