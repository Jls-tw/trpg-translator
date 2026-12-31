"""術語比對、第一期校對檢查、模型清單。"""
import json, sys, tempfile
from pathlib import Path
from types import SimpleNamespace as NS
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests" / "stubs"), str(ROOT)]
from trpg.terms import found_terms
from trpg import proofread as P, modellist as M

def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)

ok(found_terms("Canes and abilities. The Spell Slot.", ["Can", "Ability", "Spell", "Spell Slot"]) == ["Spell Slot", "Ability"], "單字邊界、複數、長詞優先")
ok(P.compare_numbers("Deal 3 damage at range 2. Two dice, 1,000 gp.\n15", "在距離 2 造成 3 點傷害。2 顆骰子，一千金幣。", 15) == ([], []), "次序、中文數字、頁碼不誤報")
ok(P.compare_numbers("DC 15, 2d6", "難度 16，2d6", 3) == (["15"], ["16"]), "抓出數字抄錯")
src = "The Perk grants 2 boons to every delver in the party."
r = P.check_page(1, src, "這個专長給 2 個恩惠。", {"Perk": "特長"}, {"特長": ["专長"]}, list(P.CHECKS))
ok({x["type"] for x in r} >= {"term", "forbidden", "simplified"}, "術語、禁用譯名、簡體字")
d = Path(tempfile.mkdtemp()) / "b"; (d / "pages").mkdir(parents=True)
(d / "pages" / "0001.json").write_text(json.dumps({"page": 1, "translation": "这是專長\n\n| a | b |\n|---|---|\n| 1 |"}), encoding="utf-8")
pr = P.Proofreader(d); pr.save_settings(forbidden={"特長": ["專長"]})
found = pr.run(None)
kinds = [x["type"] for x in found]
ok("forbidden" in kinds and "format" in kinds and "skipped" in kinds, "整本檢查")
fix = next(x for x in found if x["type"] == "forbidden")
ok(pr.apply(fix) and "特長" in pr.book.load(1)["edited"] and "專長" in pr.book.load(1)["translation"], "套用建議只寫修訂欄")
pr.set_ignored(fix["id"], True)
ok(fix["id"] in pr.settings()["ignored"] and pr.settings()["forbidden"], "忽略清單保留")
models = [NS(name=f"models/{n}", supported_actions=a) for n, a in (("gemini-9-flash", ["generateContent"]), ("gemini-9-tts", ["generateContent"]), ("gemini-embedding-1", ["embedContent"]), ("veo-3", ["predict"]))]
ok(M.usable(models) == ["gemini-9-flash"], "只留能翻譯的模型")
app = Path(tempfile.mkdtemp())
ok(M.update_cache(app, ["gemini-9-flash", "gemini-a"], ["gemini-a"]) == ["gemini-9-flash"] and M.update_cache(app, ["gemini-9-flash"], []) == [] and M.merged(["x"], M.cached(app), "y") == ["gemini-9-flash", "y"], "新模型只標一次、保留目前選擇")
