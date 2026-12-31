"""引擎的基本煙霧測試：設定宣告的一致性、端對端翻譯（假的 API）、續傳、失敗頁記錄。"""
import json, re, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests" / "stubs"), str(ROOT)]
from pypdf import PdfWriter
import trpg as e
from trpg import settings as schema

def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)

# ---- 設定宣告的一致性（新增設定時最容易寫錯的地方）----
fields = {f.name for f in __import__("dataclasses").fields(e.Config)}
ok(all(s.cfg_field in fields for s in schema.SETTINGS), "每個設定都對應到 Config 裡真的存在的欄位（防止打錯字）")
keys = [s.key for s in schema.SETTINGS]; flags = [s.cli[0] for s in schema.SETTINGS if s.cli]
ok(len(keys) == len(set(keys)) and len(flags) == len(set(flags)), "設定的 key 與命令列旗標沒有重複")
defaults = schema.config_defaults(e.Config)
ok(all(schema.default_value(s, e.Config) is not None or s.type == "str" for s in schema.SETTINGS if not s.env), "每個設定都取得到預設值")
ok(e.parse_args([]).cfg_timeout == defaults["timeout"], "命令列的預設值來自 Config（預設值只定義一次）")

# ---- 端對端：假的 API ----
e.util.interruptible_sleep = lambda s: e.STOP.is_set()      # 重試時不要真的等待
tmp = Path(tempfile.mkdtemp()); (tmp / "in").mkdir()
w = PdfWriter(); [w.add_blank_page(100, 100) for _ in range(3)]; w.write(tmp / "in" / "book.pdf")
class Resp:
    def __init__(s, text): s.text = text; s.usage_metadata = None; s.candidates = [type("C", (), {"finish_reason": None})()]; s.prompt_feedback = type("P", (), {"block_reason": None})()
calls = []; mode = {"fail": False}
class Models:
    def generate_content(self, model, contents, config):
        calls.append(model)
        if mode["fail"]: raise e.errors.ServerError("503")
        pg = int(re.search(r"第 (\d+) 頁", contents[-1]).group(1))
        return Resp(json.dumps({"translation": f"第{pg}頁的譯文", "last_english_anchor": "", "new_terms": [], "translatable": True}))
class Client: models = Models()
def run(out, **kw):
    cfg = e.Config(output_root=str(out), move_pdf=False, min_interval=0, transport="inline", use_ocr=False, **kw)
    km = e.KeyManager(["k"], 0, 600, str(out / "st.json")); km._clients[0] = Client()
    return e.BookJob(tmp / "in" / "book.pdf", cfg, km).run()
out = tmp / "out"; out.mkdir()
ok(run(out) == "complete", "翻完 3 頁")
pages = sorted((out / "book" / "pages").glob("*.json")); ok(len(pages) == 3, "每頁一個進度檔")
md = (out / "book" / "book_翻譯.md").read_text(encoding="utf-8"); ok("第1頁的譯文" in md and "第3頁的譯文" in md, "合併出完整的 Markdown")
n = len(calls); ok(run(out) == "complete" and len(calls) == n, "重新執行 → 已完成的頁面不會再呼叫 API（續傳）")
out2 = tmp / "out2"; out2.mkdir(); mode["fail"] = True; calls.clear()
run(out2, max_fails=2, max_consecutive_fails=99)
failed = json.loads((out2 / "book" / "failed_pages.json").read_text())["pages"]
ok(sorted(failed) == ["1", "2", "3"] and len(calls) == 6, "伺服器一直失敗 → 每頁重試 2 次後記為失敗頁，並繼續處理下一頁")
mode["fail"] = False
ok(run(out2) == "complete" and not json.loads((out2 / "book" / "failed_pages.json").read_text())["pages"], "恢復後再執行 → 自動重試失敗頁並清除記錄")
print("\nENGINE SMOKE TESTS PASSED")

# ---- 檔名結尾有空白（Windows 回報：「MASKS - Unbound .pdf」）----
ok(e.safe_name("MASKS - Unbound ") == "MASKS - Unbound" and e.safe_name("a. ") == "a" and e.safe_name("正常 名稱") == "正常 名稱", "safe_name：去掉結尾的空白與句點，中間的空白保留")
ok(e.safe_name('a<b>:c"/d\\e|f?g*') == "a_b__c__d_e_f_g_" and e.safe_name("  ") == "book", "safe_name：各系統不能用的字元換成底線；全空白給預設名稱")
def win_mkdir(fs, path):  # 依 Microsoft 文件的規則模擬 Windows：只有「整條路徑結尾」的空白與句點會被自動去掉
    parent = path.rsplit("/", 1)[0]
    if parent and parent not in fs: raise FileNotFoundError(f"[WinError 3] 系統找不到指定的路徑。: {path!r}")
    fs.add(path.rstrip(" ."))
def win_run(folder_name):
    fs = {"D:", "D:/out"}; folder = f"D:/out/{folder_name}"
    win_mkdir(fs, folder); win_mkdir(fs, folder + "/pages"); return True
try: win_run("MASKS - Unbound "); ok(False, "舊做法應該重現錯誤")
except FileNotFoundError as ex: ok("pages" in str(ex), "重現：資料夾名稱結尾有空白時，建立 pages 會出現 WinError 3（與回報的訊息一致）")
ok(win_run(e.safe_name("MASKS - Unbound ")), "修正後：同樣的檔名可以正常建立資料夾與 pages")
sp = tmp / "in" / "Space Name .pdf"; w = PdfWriter(); w.add_blank_page(100, 100); w.write(sp)
cfg = e.Config(output_root=str(tmp / "out3"), move_pdf=False, min_interval=0, transport="inline", use_ocr=False)
km = e.KeyManager(["k"], 0, 600, str(tmp / "st3.json")); km._clients[0] = Client()
job = e.BookJob(sp, cfg, km)
ok(job.name == "Space Name" and job.folder.name == "Space Name" and job.run() == "complete" and (job.folder / "Space Name_翻譯.md").exists(), "引擎：結尾有空白的 PDF 檔名 → 資料夾與譯文檔名都使用整理後的名稱，翻譯正常完成")

# ---- 命令列入口：新舊兩種用法都能用 ----
import os, subprocess
env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / "tests" / "stubs"), str(ROOT)]), PYTHONIOENCODING="utf-8")
for args, label in ((["trpg_translate_v2.py", "--version"], "舊用法 python trpg_translate_v2.py"), (["-m", "trpg", "--version"], "新用法 python -m trpg")):
    r = subprocess.run([sys.executable, *args], capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(ROOT))
    ok(r.returncode == 0 and e.__version__ in r.stdout, f"{label} --version → {r.stdout.strip()}")
r = subprocess.run([sys.executable, "-c", "import trpg_translate_v2 as m, trpg; print(m is trpg)"], capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(ROOT))
ok(r.stdout.strip() == "True", "舊的 import trpg_translate_v2 取得的就是 trpg 套件")
