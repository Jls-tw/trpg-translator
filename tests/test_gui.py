import inspect
from types import SimpleNamespace as NS3
from harness import *

# ================= 基本煙霧測試（確認這次修改沒破壞既有功能）=================
ok(g.APP_VERSION == engine.__version__, "版號：" + g.APP_VERSION)
ok(root.title.call_args == ((f"TRPG_Translator [{engine.__version__}]",), {}), "視窗標題含版號")
cfg = app.build_config(1)
ok(cfg is not None and cfg.model and cfg.timeout >= 300, "build_config 正常（預設逾時 ≥ 300 秒）")
app.save_settings(); sv = json.loads(g.SETTINGS_FILE.read_text())
ok(sv.get("model") and "dark" in sv and "ocr" in sv, "設定可儲存")
app.model_var.set("gemini-x"); g.SETTINGS_FILE.write_text(json.dumps({"model": "gemini-9"})); app.load_settings()
ok(app.model_var.get() == "gemini-9", "設定可載入")
app.sched_start_on.set(True); app.sched_end_on.set(True)
sc = app._read_schedule(); ok(sc["daily"] is True and sc["start"] and sc["end"], "排程：同時設開始與結束 → 自動每日重複")
app.sched_start_on.set(False); app.sched_end_on.set(False)
app.dark_var.set(True); app._apply_theme()
ok(app.style.theme_use.call_args == (("clam",), {}) and app.theme_btn.configure.call_args == ((), {"text": "☀"}), "深色模式可切換（太陽圖示）")
app.dark_var.set(False); app._apply_theme()
ok(app.theme_btn.configure.call_args == ((), {"text": "☾"}), "淺色模式（月亮圖示）")

from types import SimpleNamespace as NS

# 開始 / 強制停止流程
class FakeThread:
    def __init__(self, target, args, daemon): pass
    def start(self): pass
pdf0 = tmp / "smoke.pdf"; pdf0.write_bytes(b"%PDF-1.4")
app.books = {"s1": {"path": pdf0, "name": "smoke", "total": 3, "done": 0, "failed": 0, "status": "待處理"}}
with patch.object(g.threading, "Thread", FakeThread):
    app.on_start(); ok(app.running and app.run_token is not None, "按開始 → 進入執行中")
    app.on_force_stop(); ok(not app.running and app.run_token is None, "強制停止 → 回到閒置")
engine.STOP.clear()

# ================= 這次的新功能 =================
class FakeTree:
    HEAD, RH, W, H = 24, 26, 600, 160
    def __init__(self, ids): self.ids = list(ids); self.sel = ()
    def get_children(self, p=""): return tuple(self.ids)
    def selection(self): return tuple(self.sel)
    def selection_set(self, items):
        self.sel = (items,) if isinstance(items, str) else tuple(items)
    def identify_row(self, y):
        i = (y - self.HEAD) // self.RH
        return self.ids[i] if y >= self.HEAD and 0 <= i < len(self.ids) else ""
    def identify_region(self, x, y): return "heading" if y < self.HEAD else ("cell" if self.identify_row(y) else "nothing")
    def bbox(self, iid): i = self.ids.index(iid); return (0, self.HEAD + i * self.RH, self.W, self.RH)
    def winfo_width(self): return self.W
    def winfo_height(self): return self.H
    def __getattr__(self, n): return MagicMock()
out15 = tmp / "out15"; out15.mkdir(exist_ok=True); app.out_var.set(str(out15)); app.running = app.waiting = False
app.books = {}
for k in "abcd":
    pdf = tmp / f"book_{k}.pdf"; pdf.write_bytes(b"%PDF-1.4")
    app.books[k] = {"path": pdf, "name": f"book_{k}", "total": 3, "done": 0, "failed": 0, "status": "待處理"}
app.tree = FakeTree("abcd")
ev = lambda x, y, state=0: NS3(x=x, y=y, state=state, x_root=x + 100, y_root=y + 200, widget=object())

# A. 點空白處取消選取
app.tree.selection_set(("a", "b")); app._tree_press(ev(300, 140))
ok(app.tree.selection() == (), "A 點在空白處 → 取消全部選取")
app.tree.selection_set(("a", "b")); app._tree_press(ev(300, 140, state=4))
ok(app.tree.selection() == ("a", "b"), "A 按住 Ctrl 點空白處 → 不取消（避免誤觸）")
app.tree.selection_set(("a",)); app._tree_press(ev(300, 10))
ok(app.tree.selection() == ("a",) and app._rb is None, "A 點標題列 → 不動選取、也不會開始框選")
app.tree.selection_set(("a",)); app._tree_press(ev(300, 30))
ok(app.tree.selection() == ("a",), "A 點在某一列上 → 保留預設選取行為（不由我們清除）")
app.list_frame = object(); app._box_click(NS3(widget=app.list_frame))
ok(app.tree.selection() == (), "A 點到清單外框的空白邊緣 → 取消選取")

# B. 拖曳框選
app.tree.selection_set(()); app._tree_press(ev(300, 140))
ok(app._tree_drag(ev(300, 139)) is None and app.tree.selection() == (), "B 移動不到 4 像素 → 不算框選")
r = app._tree_drag(ev(300, 60))
ok(app.tree.selection() == ("b", "c", "d") and r == "break", "B 由下往上拖 → 框到 b、c、d")
ok(len(app._rb_frames) == 4 and all(f.place.called for f in app._rb_frames), "B 畫出框選矩形（4 條線）")
app._tree_drag(ev(300, 90)); ok(app.tree.selection() == ("c", "d"), "B 縮小範圍 → 選取跟著縮小")
app._tree_release(ev(300, 90)); ok(all(f.place_forget.called for f in app._rb_frames) and app._rb is None, "B 放開滑鼠 → 矩形消失")
app.tree.selection_set(("a",)); app._tree_press(ev(300, 140, state=4)); app._tree_drag(ev(300, 90))
ok(app.tree.selection() == ("a", "c", "d"), "B 按住 Ctrl 框選 → 追加到原本的選取（a + c、d）")
app._tree_release(ev(0, 0))
app.tree.selection_set(("a",)); app._tree_press(ev(300, 30)); app._tree_drag(ev(300, 100))
ok(app.tree.selection() == ("a", "b", "c"), "B 從某一列開始拖曳也能框選（a、b、c）")
app._tree_release(ev(0, 0))
app._tree_press(ev(10, 10)); ok(app._tree_drag(ev(10, 80)) is None, "B 從標題列開始拖曳 → 不框選（保留欄寬調整）")

# C. 右鍵選單
with patch.object(g.tk, "Menu", create=True) as M:
    app.tree.selection_set(("a",)); mnu = M.return_value
    app._tree_context(ev(300, 66))
    ok(app.tree.selection() == ("b",) and mnu.tk_popup.called, "C 在未選取的列按右鍵 → 先選取該列再顯示選單")
    ok(mnu.tk_popup.call_args == ((400, 266), {}), "C 選單出現在滑鼠位置")
    labels = [c.kwargs["label"] for c in mnu.add_command.call_args_list]
    ok(labels == ["開啟原文", "開啟譯文", "開啟資料夾", "從列表移除"], f"C 選單項目與順序：{labels}")
    st = {c.kwargs["label"]: c.kwargs.get("state", "normal") for c in mnu.add_command.call_args_list}
    ok(st["開啟譯文"] == "disabled" and st["從列表移除"] == "normal", "C 尚無譯文 → 『開啟譯文』灰掉")
    (out15 / "book_b").mkdir(exist_ok=True); (out15 / "book_b" / "book_b_翻譯.md").write_text("x", encoding="utf-8")
    M.reset_mock(); app._tree_context(ev(300, 66))
    st = {c.kwargs["label"]: c.kwargs.get("state", "normal") for c in M.return_value.add_command.call_args_list}
    ok(st["開啟譯文"] == "normal", "C 有譯文後 → 『開啟譯文』可用")
    M.reset_mock(); app.tree.selection_set(("a", "b", "c")); app._tree_context(ev(300, 66))
    labels = [c.kwargs["label"] for c in M.return_value.add_command.call_args_list]
    ok(app.tree.selection() == ("a", "b", "c") and labels[0] == "開啟原文（3 個）" and labels[3] == "從列表移除（3 個）", "C 在已選取的列按右鍵 → 保留多選，標籤顯示（3 個）")
    app.running = True; M.reset_mock(); app._tree_context(ev(300, 66))
    st = {c.kwargs["label"]: c.kwargs.get("state", "normal") for c in M.return_value.add_command.call_args_list}
    ok(st["從列表移除（3 個）"] == "disabled", "C 翻譯進行中 → 『從列表移除』灰掉"); app.running = False
    M.reset_mock(); app._tree_context(ev(300, 140))
    ok(not M.return_value.tk_popup.called, "C 在空白處按右鍵 → 不顯示選單")

# D. 選單動作
with patch.object(g, "open_path") as op:
    mb.reset_mock(); mb.askyesno.return_value = True
    app.tree.selection_set(("a", "b")); app.open_selected_original()
    ok([c.args[0] for c in op.call_args_list] == [app.books["a"]["path"], app.books["b"]["path"]], "D 開啟原文：開啟選取的 PDF")
    op.reset_mock(); moved = out15 / "book_c"; moved.mkdir(exist_ok=True)
    pdf_c = app.books["c"]["path"]; (moved / pdf_c.name).write_bytes(b"%PDF"); pdf_c.unlink()
    app.tree.selection_set(("c",)); app.open_selected_original()
    ok(op.call_args == ((moved / pdf_c.name,), {}), "D 原檔已被搬進輸出資料夾 → 自動開啟搬過去的那份")
    op.reset_mock(); mb.showinfo.reset_mock(); (moved / pdf_c.name).unlink()
    app.tree.selection_set(("c",)); app.open_selected_original()
    ok(not op.called and mb.showinfo.called, "D 兩處都找不到 → 提示『找不到原文』")
    op.reset_mock(); mb.showinfo.reset_mock(); app.tree.selection_set(("a", "b")); app.open_selected_translation()
    ok([c.args[0] for c in op.call_args_list] == [out15 / "book_b" / "book_b_翻譯.md"] and mb.showinfo.called, "D 開啟譯文：只開有譯文的，沒有的另外提示（book_a）")
    op.reset_mock(); app.tree.selection_set(("a", "b", "d")); app.open_selected_folder()
    opened = [c.args[0] for c in op.call_args_list]
    ok(out15 / "book_b" in opened and len(opened) == len(set(opened)), "D 開啟資料夾：有書專屬資料夾就開它，且不重複")
    ok(out15 in opened, "D 書還沒有專屬資料夾 → 退而開啟輸出資料夾")
    op.reset_mock(); mb.askyesno.reset_mock(); mb.askyesno.return_value = False
    for k in "efghij":
        p = tmp / f"book_{k}.pdf"; p.write_bytes(b"%PDF")
        app.books[k] = {"path": p, "name": f"book_{k}", "total": 1, "done": 0, "failed": 0, "status": "待處理"}
    app.tree = FakeTree("abdefghij"); app.tree.selection_set(tuple("abdefghij")); app.open_selected_original()
    ok(mb.askyesno.called and not op.called, "D 一次開超過 5 個 → 先詢問；選『否』就不開")
mb.askyesno.return_value = True

# E. 移除與雙擊
app.tree = FakeTree("abcd"); app.tree.delete = MagicMock(); app.running = True; mb.showinfo.reset_mock()
app.tree.selection_set(("a",)); app.on_remove()
ok(not app.tree.delete.called and "a" in app.books and mb.showinfo.called, "E 進行中不能移除（選單灰掉之外，函式本身也有保護）")
app.running = False; app.on_remove()
ok(app.tree.delete.called and "a" not in app.books, "E 閒置時『從列表移除』正常運作")
with patch.object(app, "on_open_result") as por:
    app._on_tree_double(ev(300, 140)); ok(not por.called, "E 雙擊空白處 → 什麼都不做（不再誤開資料夾）")
    app._on_tree_double(ev(300, 66)); ok(por.called, "E 雙擊某一列 → 開啟譯文")

# F. 按鈕與版面
src_build = inspect.getsource(g.App._build_ui)
ok("開啟譯文 / 資料夾" not in src_build, "F 『開啟譯文 / 資料夾』按鈕已移除")
ok(len(app.list_buttons) == 3, "F 清單右側剩下 3 個按鈕（新增 PDF、新增資料夾、移除選取）")
app.list_btns_frame = MagicMock(); app.list_btns_frame.winfo_reqheight.return_value = 100
app.list_frame = MagicMock()
root.winfo_reqheight.return_value = 700
app._init_layout()
ok(app.list_min == 144 and app.list_frame.configure.call_args == ((), {"height": 150}), "F 清單最小高度依剩下的按鈕重算（100 + 44 = 144），初始高度維持 150")
ok(any(c == ((0,), {"minsize": 154}) for c in app.pages["work"].rowconfigure.call_args_list), "F 視窗縮放時，清單所在列也不會低於最小高度（144 + 10）")
ok("tab_log" in src_build and "log_popout_btn" in src_build, "F 執行記錄獨立成一個標籤，保留『彈出視窗』按鈕")
ok(list(app.page_btns) == ["work", "prompt", "keys"], "F 翻譯頁左側有三個分類")

# G. 執行記錄彈出視窗
class FakeLog:
    def __init__(self, *a, **k): self.lines = []; self.cfg = {}; self.tags = {}
    def insert(self, idx, text, tag=""): self.lines.append((text.rstrip("\n"), tag))
    def configure(self, **k): self.cfg.update(k)
    def yview(self): return (0.0, 1.0)
    def index(self, i): return f"{len(self.lines) + 1}.0"
    def tag_configure(self, name, **k): self.tags[name] = k
    def __getattr__(self, n): return MagicMock()
g.ScrolledText = FakeLog
app.log_buffer.clear(); app.log_text = FakeLog(); app._log_win = app._log_win_text = None
for lv, m in ((20, "一般"), (30, "警告"), (40, "錯誤")): app.append_log(lv, m)
ok(app.log_text.lines == [("一般", ""), ("警告", "warn"), ("錯誤", "error")], "G 主視窗的記錄照常顯示（含顏色標籤）")
with patch.object(g.tk, "Toplevel", create=True) as TL:
    app.on_popout_log()
    pop = app._log_win_text
    ok(TL.call_count == 1 and pop.lines == app.log_text.lines, "G 開啟彈出視窗 → 回放既有的全部記錄")
    app.append_log(30, "新的一行")
    ok(pop.lines[-1] == ("新的一行", "warn") and app.log_text.lines[-1] == ("新的一行", "warn"), "G 之後的新記錄同時出現在兩個視窗")
    app.on_popout_log(); ok(TL.call_count == 1 and TL.return_value.lift.called, "G 已開啟時再按 → 不重複開窗，只把它移到最前面")
    app.dark_var.set(True); app._apply_theme()
    ok(pop.cfg.get("bg") == g.DARK["field"] and pop.tags["warn"]["foreground"] == g.DARK["warn"], "G 切換深色模式 → 彈出視窗同步換色")
    app.dark_var.set(False); app._apply_theme()
    TL.return_value.protocol.call_args[0][1]()
    ok(app._log_win is None and app._log_win_text is None and TL.return_value.destroy.called, "G 關閉彈出視窗 → 狀態清除，主視窗不受影響")
    app.append_log(20, "關閉後"); ok(app.log_text.lines[-1] == ("關閉後", ""), "G 關閉後主視窗仍繼續記錄")
    app.on_popout_log(); ok(TL.call_count == 2 and app._log_win_text.lines[-1] == ("關閉後", ""), "G 可以再次開啟，並回放包含關閉期間的記錄")
for i in range(5100): app.log_buffer.append((20, f"x{i}"))
app.append_log(20, "最後"); ok(len(app.log_buffer) == 5000, "G 記錄歷史上限 5000 行，不會無限增長")

# H. 深色模式的右鍵選單：自繪、沒有白色外框 -------------------------------
app.tree = FakeTree("abcd"); app.running = False; app.tree.selection_set(("a",))
app.dark_var.set(True)
m = app._build_context_menu()
ok(isinstance(m, g.DarkPopupMenu), "H 深色模式（Windows / Linux）→ 使用自繪選單")
ok([i[0] for i in m.items if i] == ["開啟原文", "開啟譯文", "開啟資料夾", "從列表移除"] and m.items[3] is None, "H 項目與分隔線和原生選單相同")
ok([i[2] for i in m.items if i] == [True, False, True, True], "H 沒有譯文 → 『開啟譯文』為停用狀態")
made = {"Toplevel": [], "Frame": [], "Label": []}
def maker(kind):
    def f(*a, **k):
        x = MagicMock(); x.kw = k; x.args = a; made[kind].append(x)
        x.winfo_screenwidth.return_value = 1920; x.winfo_screenheight.return_value = 1080
        x.winfo_reqwidth.return_value = 180; x.winfo_reqheight.return_value = 140
        return x
    return f
root2 = MagicMock(); m.root = root2
with patch.object(g.tk, "Toplevel", create=True, side_effect=maker("Toplevel")), patch.object(g.tk, "Frame", create=True, side_effect=maker("Frame")), patch.object(g.tk, "Label", create=True, side_effect=maker("Label")):
    root2.bind.return_value = "bindid"
    m.tk_popup(500, 400)
win = made["Toplevel"][0]
ok(win.overrideredirect.call_args == ((True,), {}), "H 沒有系統標題列與邊框（overrideredirect）")
frames = [f.kw.get("bg") for f in made["Frame"]]
ok(frames[0] == g.DARK["border"] and g.DARK["border"] not in ("#ffffff", "white") and frames[1] == g.DARK["field"], f"H 外框是 1 像素深灰細框（{frames[0]}），不是白色；內容底色 {frames[1]}")
ok(all(str(c).lower() not in ("#ffffff", "white", "systembuttonface") for c in frames), "H 所有框線與底色都沒有白色")
labs = made["Label"]
ok([l.kw["fg"] for l in labs] == [g.DARK["fg"], g.DARK["dis"], g.DARK["fg"], g.DARK["fg"]] and all(l.kw["bg"] == g.DARK["field"] for l in labs), "H 項目文字顏色正確（停用項目為灰色）、底色為深色")
ok(win.geometry.call_args == (("+500+400",), {}), "H 選單出現在滑鼠位置")
with patch.object(g.tk, "Toplevel", create=True, side_effect=maker("Toplevel")), patch.object(g.tk, "Frame", create=True, side_effect=maker("Frame")), patch.object(g.tk, "Label", create=True, side_effect=maker("Label")):
    m.tk_popup(1900, 1070); w_edge = made["Toplevel"][-1]
ok(w_edge.geometry.call_args == (("+1736+936",), {}), "H 滑鼠在螢幕右下角 → 選單往內縮，不會超出螢幕")
hover = [c for c in labs[0].bind.call_args_list if c.args[0] == "<Enter>"][0].args[1]; hover(None)
ok(labs[0].configure.call_args == ((), {"bg": g.DARK["sel"], "fg": "#ffffff"}), "H 滑鼠移上去 → 該項目反白")
ok(not labs[1].bind.called, "H 停用的項目不會反白、也不能點")
clicked = []; m.items[0] = (m.items[0][0], lambda: clicked.append(1), True)
with patch.object(g.tk, "Toplevel", create=True, side_effect=maker("Toplevel")), patch.object(g.tk, "Frame", create=True, side_effect=maker("Frame")), patch.object(g.tk, "Label", create=True, side_effect=maker("Label")):
    made["Label"].clear(); m.tk_popup(10, 10)
release = [c for c in made["Label"][0].bind.call_args_list if c.args[0] == "<ButtonRelease-1>"][0].args[1]
release(None)
ok(m.win is None and root2.after.called and root2.after.call_args[0][1] is m.items[0][1], "H 點選項目 → 先關閉選單，再執行動作")
ok(root2.unbind.called, "H 關閉時會移除『點其他地方就關閉』的綁定（不留殘餘事件）")
m.tk_popup  # 其他關閉方式
with patch.object(g.tk, "Toplevel", create=True, side_effect=maker("Toplevel")), patch.object(g.tk, "Frame", create=True, side_effect=maker("Frame")), patch.object(g.tk, "Label", create=True, side_effect=maker("Label")):
    m.tk_popup(10, 10); w2 = m.win
esc = [c for c in w2.bind.call_args_list if c.args[0] == "<Escape>"][0].args[1]; esc(None)
ok(m.win is None and w2.destroy.called, "H 按 Esc → 關閉選單")
# 淺色 / macOS 仍用原生選單
app.dark_var.set(False)
with patch.object(g.tk, "Menu", create=True) as M2:
    mm = app._build_context_menu(); ok(not isinstance(mm, g.DarkPopupMenu) and M2.called, "H 淺色模式 → 仍使用原生選單")
app.dark_var.set(True)
with patch.object(g.tk, "Menu", create=True) as M3, patch.object(g.sys, "platform", "darwin"):
    mm = app._build_context_menu(); ok(not isinstance(mm, g.DarkPopupMenu) and M3.called, "H macOS → 使用原生選單（會跟隨系統深色）")
app.dark_var.set(False)

print("\nALL TESTS PASSED")

# 結尾有空白的 PDF 檔名：清單內部使用整理後的名稱（資料夾、譯文、失敗頁、進度統計都由它推算）
from pypdf import PdfWriter as _PW
_sp = tmp / "MASKS - Unbound .pdf"; _w = _PW(); _w.add_blank_page(100, 100); _w.write(_sp)
app.books = {}; app.add_pdf(_sp, quiet=True); _b = list(app.books.values())[-1]
ok(_b["name"] == "MASKS - Unbound" and _b["path"].name == "MASKS - Unbound .pdf", "GUI：檔名結尾有空白 → 內部名稱去掉結尾空白，原始檔名不變")
ok(app._book_folder(_b).name == "MASKS - Unbound" and app._translation_path(_b).name == "MASKS - Unbound_翻譯.md", "GUI：資料夾與譯文路徑都不含結尾空白")
