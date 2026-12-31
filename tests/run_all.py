"""執行測試：python tests/run_all.py [--only 關鍵字]（只印摘要；失敗時才印細節）"""
import subprocess, sys
from pathlib import Path
here = Path(__file__).resolve().parent
only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
names = [n for n in ("test_refactor_parity.py", "test_engine_smoke.py", "test_headings.py", "test_review.py", "test_mdtext.py", "test_pdfannot.py", "test_proofread.py", "test_glossary.py", "test_gui.py", "test_settings_schema.py", "test_packaging.py", "test_tools.py") if only in n and (here / n).exists()]
total, failed = 0, []
for name in names:
    r = subprocess.run([sys.executable, str(here / name)], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(here))
    lines = r.stdout.splitlines()
    passed = sum(1 for l in lines if l.startswith("PASS")); total += passed
    bad = [l for l in lines if l.startswith("FAIL")]
    status = "通過" if r.returncode == 0 and not bad else "失敗"
    print(f"{name:28s} {status}（{passed} 項）")
    if status == "失敗":
        failed.append(name); print("\n".join(bad or lines[-6:] + r.stderr.splitlines()[-6:]))
print(f"TOTAL passed={total} failed={len(failed)}")
sys.exit(1 if failed else 0)
