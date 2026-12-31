"""原文標題表：偵測、提示詞區塊、合併時的層級校正。"""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests" / "stubs"), str(ROOT)]
from trpg import headings as H

def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)

body = [(10.0, 50, 600 - i * 12, "body text body text body text") for i in range(10)]
page = [(24.0, 200, 760, "CHAPTER ONE"), (53.0, 180, 720, "INTRODUCTION"), (13.0, 50, 650, "he age:"),
        (10.0, 90, 650, " Humanity churns forward through an era"), (22.0, 50, 640, "TRAVEL")] + body
ok(H.body_size(page) == 10.0, "內文字級")
ok(H.find_headings(page, 10.0) == [(1, "CHAPTER ONE: INTRODUCTION"), (2, "TRAVEL")], "偵測標題、合併章名、排除段首放大字")
box = [(50.0, 60, 500, "1"), (16.0, 110, 515, "DEFINE THE TEST")] + body
ok(H.find_headings(box, 10.0) == [], "編號步驟框不算標題")
ok(H.prompt_block(None) == "" and "不要使用" in H.prompt_block([]) and "## A" in H.prompt_block([(2, "A")]), "提示詞區塊")
ok(H.apply_levels("### 甲\n\n內文\n\n> ## 乙", [1, 3]) == ("# 甲\n\n內文\n\n> ### 乙", True), "數量相同時校正層級")
ok(H.apply_levels("## 甲\n## 乙", [1]) == ("## 甲\n## 乙", False), "數量不同時保留原樣")
ok(H.apply_levels("## 甲\n# 乙", [1, 2])[0] == "## 甲\n# 乙", "只有順序不同時不動")
ok(H.apply_levels("```\n# x\n```\n## 甲", [3])[0] == "```\n# x\n```\n### 甲", "不動程式碼區塊")

toc = [{"level": 2, "english": "Sample NPCs", "chinese": "NPC 範例"}]
ok(H.apply_toc("## NPC 範例（Sample NPCs）\n# 黑玫瑰之刺\n## 僧侶", toc, 1)
   == ("## NPC 範例（Sample NPCs）\n### 黑玫瑰之刺\n### 僧侶", []), "目錄標題用書籤層級，小標排在下一級")
ok(H.apply_toc("# 黑玫瑰之刺", [], 2)[0] == "### 黑玫瑰之刺", "跨頁小標沿用前面章節")
ok(H.apply_toc("## Ver. 1.42", [], 0)[0] == "**Ver. 1.42**", "第一個書籤之前改成粗體")
ok(H.apply_toc("內文", toc, 1)[1] == ["Sample NPCs"], "回報找不到的目錄標題")
ok("必須譯成繁體中文" in H.prompt_block([(1, "A")]) and "- B" in H.toc_prompt_block([(1, "B")]), "提示詞要求翻譯")
