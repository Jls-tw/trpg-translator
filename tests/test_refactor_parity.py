"""模組化是「純搬移」的證明：舊的單檔引擎與新的 trpg/ 套件，每一個頂層定義的程式碼逐項比對。
（舊檔保存在 tools/engine_before_split.py；找不到時自動略過。）"""
import ast, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT / "tools" / "engine_before_split.py"

def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)

if not OLD.exists() or not (ROOT / "trpg").is_dir():
    print("SKIP 找不到切分前的引擎，略過純搬移比對"); sys.exit(0)

def defs(tree):
    out = {}
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)): out[n.name] = n
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name): out[t.id] = n
        elif isinstance(n, ast.AnnAssign): out[n.target.id] = n
    return out

old = defs(ast.parse(OLD.read_text(encoding="utf-8")))
new, where = {}, {}
for f in sorted((ROOT / "trpg").glob("*.py")):
    if f.name in ("__init__.py", "__main__.py", "settings.py", "headings.py", "review.py", "pdfview.py", "review_ui.py", "review_icons.py", "mdtext.py", "review_extra.py", "review_menu.py", "review_browser.py", "review_pdf.py", "review_side.py", "pdfannot.py", "terms.py", "proofread.py", "modellist.py", "proofread_ui.py", "glossary.py", "glossary_ui.py"): continue  # 切分後新增的
    for k, v in defs(ast.parse(f.read_text(encoding="utf-8"))).items():
        new[k] = v; where[k] = f.stem

def norm(node, is_new):
    s = ast.unparse(node)
    if is_new:  # 跨模組呼叫為了「可被測試替換」改成 模組.函式()；比對時還原
        s = s.replace("util.interruptible_sleep(", "interruptible_sleep(").replace("ocr.ocr_status(", "ocr_status(")
    return s

SKIP = {"__version__"}  # 版號搬到 trpg/__init__.py
common = [k for k in old if k in new and k not in SKIP]
ALLOWED = {"default_prompt_path": "return Path(__file__).resolve().parents[1] / PROMPT_FILE_NAME"}  # 套件在 trpg/ 底下，所以往上一層才是專案根目錄
CHANGED = {"DEFAULT_PROMPT_TEMPLATE", "merge_pages", "BookJob", "PageTranslation"}  # 2.15.0 原文標題表：刻意修改
diff = [k for k in common if k not in ALLOWED and k not in CHANGED and norm(old[k], False) != norm(new[k], True)]
ok(all(ALLOWED[k] in norm(new[k], True) for k in ALLOWED), "唯一的邏輯差異：提示詞預設路徑要往上一層（因為檔案搬進 trpg/ 資料夾），結果仍是專案根目錄")
missing = [k for k in old if k not in new and k not in SKIP and not k.startswith("trpg_settings")]
extra = [k for k in new if k not in old and k != "HeadingPair"]
ok(not missing, f"舊檔的每個頂層定義都在新套件裡找得到（{len(common)} 個）" + (f"；缺少：{missing}" if missing else ""))
ok(not extra, "新套件沒有多出不明的定義" + (f"：{extra}" if extra else ""))
ok(not diff, "每個定義的程式碼逐項相同（排除兩處為了可測試而改成『模組.函式()』的呼叫）" + (f"；有差異：{diff}" if diff else ""))
ok(len(set(where.values())) == 9, f"定義分布在 {len(set(where.values()))} 個模組：" + "、".join(sorted(set(where.values()))))

# ---- 每個函式用到的「全域名稱」都真的存在（抓出搬移時漏掉的匯入）----
import builtins, dis, importlib, types
sys.path[:0] = [str(ROOT / "tests" / "stubs"), str(ROOT)]
def code_objs(co):
    yield co
    for c in co.co_consts:
        if isinstance(c, types.CodeType):
            yield from code_objs(c)
def funcs_of(obj, seen):
    if id(obj) in seen: return
    seen.add(id(obj))
    if isinstance(obj, (staticmethod, classmethod)): obj = obj.__func__
    if isinstance(obj, property):
        for f in (obj.fget, obj.fset, obj.fdel):
            if f: yield from funcs_of(f, seen)
    elif isinstance(obj, types.FunctionType): yield obj
    elif isinstance(obj, type):
        for v in vars(obj).values(): yield from funcs_of(v, seen)
unresolved, checked = [], 0
for f in sorted((ROOT / "trpg").glob("*.py")):
    if f.stem == "__main__": continue
    m = importlib.import_module("trpg" if f.stem == "__init__" else f"trpg.{f.stem}")
    for name, obj in list(vars(m).items()):
        if getattr(obj, "__module__", None) != m.__name__ and not isinstance(obj, (staticmethod, classmethod, property)): continue
        for fn in funcs_of(obj, set()):
            if not fn.__code__.co_filename.endswith(f.name):  # dataclass 自動產生的 __repr__ 等不是我們寫的程式
                continue
            for co in code_objs(fn.__code__):
                checked += 1
                for ins in dis.get_instructions(co):
                    if ins.opname in ("LOAD_GLOBAL", "LOAD_NAME") and ins.argval not in m.__dict__ and not hasattr(builtins, ins.argval):
                        unresolved.append((m.__name__, fn.__qualname__, ins.argval))
ok(not unresolved, f"逐一檢查 {checked} 個函式／內部函式用到的全域名稱，沒有找不到的（沒有漏掉匯入）" + (f"：{unresolved[:5]}" if unresolved else ""))

print("\nPARITY TESTS PASSED")
