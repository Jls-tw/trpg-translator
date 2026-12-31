"""術語庫整理：問題偵測、排序、套用回譯文、翻譯時新增規則。"""
import json, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests" / "stubs"), str(ROOT)]
from trpg import glossary as G
from trpg.terms import term_pattern

def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)

ok(all(term_pattern(k).search(s) for k, s in (("complications", "a complication"), ("Set Pieces", "one set piece"), ("Black Roses", "Black Rose"), ("Valkyries", "a Valkyrie"), ("Classes", "one class"))) and not term_pattern("Can").search("Canes"), "複數詞條認得單數")
g = {"Velo": "韋洛", "Velo City": "威洛城", "Bodhisattvas": "菩薩眾", "Boddhisatvas": "菩薩幫", "Chibi Japan": "小日本", "East Velo": "東韋洛", "West Velo": "西韋洛", "Perk": "特長", "Perks": "特長", "Flat": "平地"}
r = G.analyze(g)
codes = lambda k: {c for c, _ in r[k]}
ok("mismatch" in codes("Velo City") and "mismatch" in codes("Boddhisatvas") and "rude" in codes("Chibi Japan") and "plural" in codes("Perks") and "common" in codes("Flat"), "偵測各類問題")
ok("similar" not in codes("East Velo"), "East／West 不當成相近詞")
found = G.occurrences(["The Wards near Velo.", "Velo City and Flat"], g)
ok(G.sort_terms(["Flat", "Velo City", "Velo", "Perk"], g, "order", found)[:3] == ["Velo", "Velo City", "Flat"], "出現順序")
ok(G.sort_terms(["Velo", "The Wards", "Art"], {"Velo": "a", "The Wards": "b", "Art": "c"}, "alpha", {}) == ["Art", "Velo", "The Wards"], "字母排序忽略 The")
known = {G.base_key(k) for k in g}; info = {}
ok(G.register_term(g, known, info, "Velo Citys", "x") is None and G.register_term(g, known, info, "perks", "y") is None, "大小寫與單複數不重複新增")
g2 = {"Bodhisattvas": "菩薩眾"}
ok(G.register_term(g2, {G.base_key("Bodhisattvas")}, info, "Boddhisatvas", "菩薩幫") == "菩薩眾" and info["conflicts"][0]["proposed"] == "菩薩幫", "拼法相近沿用舊譯名並記錄")
d = Path(tempfile.mkdtemp()) / "b"; (d / "pages").mkdir(parents=True)
(d / "glossary.json").write_text(json.dumps({"Velo": "韋洛", "Bank": "斜坡"}), encoding="utf-8")
(d / "pages" / "0001.json").write_text(json.dumps({"page": 1, "translation": "韋洛很大，韋洛很美"}), encoding="utf-8")
b = G.GlossaryBook(d); b.rename("Velo", "威洛")
hits = b.find_in_translation("韋洛", "威洛")
ok(len(hits) == 2 and b.apply("韋洛", "威洛", hits[1:]) == 1 and b.book.load(1)["edited"] == "韋洛很大，威洛很美", "只取代勾選的位置")
ok(b.undo() == 1 and "edited" not in b.book.load(1) and b.review()["renames"]["Velo"] == ["韋洛"], "整批復原、保留舊譯名")
b.disable("Bank")
ok("Bank" not in b.terms() and G.register_term(b.terms(), set(), b.review(), "Bank", "銀行") is None, "停用的詞不會加回")
