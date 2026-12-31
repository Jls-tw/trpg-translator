import importlib.util, json, os, random, sys, dataclasses
from harness import *          # g, engine, mb, tmp, ok, MagicMock, patch, Path
from trpg import settings as schema

OLD = ROOT / "versions" / "v2.12.1"   # 重構前的版本（逐項對照用；專案裡沒有這個資料夾時會自動略過這一大段）
HAVE_OLD = (OLD / "trpg_translate_gui.py").exists() and (OLD / "trpg_translate_v2.py").exists()
if not HAVE_OLD:
    print("SKIP 1-5 找不到重構前的版本（versions/v2.12.1），略過與舊版的逐項對照；以下的擴充示範仍會執行")
if HAVE_OLD:
    # ---------- 載入「重構前」的舊版 GUI 與引擎，做逐項對照 ----------
    def load(path, name):
        spec = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(spec)
        sys.modules[name] = m; spec.loader.exec_module(m); return m
    old_gui = load(str(ROOT / "versions" / "v2.12.1" / "trpg_translate_gui.py"), "old_gui")
    old_gui.SETTINGS_FILE = tmp / "old_settings.json"; old_gui.PROMPT_FILE = g.PROMPT_FILE
    g.SETTINGS_FILE = tmp / "new_settings.json"
    app_new = g.App(MagicMock()); app_old = old_gui.App(MagicMock())
    for a in (app_new, app_old):
        a.keys = ["k"]; a.out_var.set(str(tmp / "out"))
    rnd = random.Random(20260101)
    GUI_SETTINGS = schema.gui_settings()

    # ---- 1. 初始值完全相同 ----
    bad = [(st.var_name, getattr(app_new, st.var_name).get(), getattr(app_old, st.var_name).get()) for st in GUI_SETTINGS
           if getattr(app_new, st.var_name).get() != getattr(app_old, st.var_name).get()]
    ok(not bad, f"1 全部 {len(GUI_SETTINGS)} 個翻譯設定的介面預設值與舊版相同" + (f"（差異：{bad}）" if bad else ""))
    ok(set(app_new.sv) == {st.key for st in GUI_SETTINGS} and all(getattr(app_new, st.var_name) is app_new.sv[st.key] for st in GUI_SETTINGS), "1 舊的變數名稱（如 timeout_var）仍可使用，且與新的 sv 是同一個物件")
    ok(len(app_new.sw) == len([st for st in GUI_SETTINGS if st.ui]) and all(w in app_new.settings_widgets for w in app_new.sw.values()), f"1 設定區欄位由宣告自動產生（{len(app_new.sw)} 個），執行中都會被鎖住")

    # ---- 2. 隨機設定 → build_config 結果與舊版逐欄相同 ----
    def rand_value(st):
        if st.type == "bool": return rnd.choice([True, False])
        if st.type == "choice": return rnd.choice([l for l, _ in st.choices])
        if st.type in ("int", "float"):
            lo, hi = int(st.lo), int(min(st.hi, st.lo + 1000))
            return rnd.choice([str(rnd.randint(lo, hi)), str(lo), str(int(st.hi)), f" {rnd.randint(lo, hi)} "] + ([f"{rnd.randint(lo, hi)}.5"] if st.type == "float" else []))
        if st.key == "model": return rnd.choice(["gemini-a", "  gemini-b  ", "", "gemini-3.8-flash"])
        return rnd.choice(["a, b", "x;y z", "", " one ,two,  three "])
    mismatch = 0
    for i in range(300):
        vals = {st.key: rand_value(st) for st in GUI_SETTINGS}
        for st in GUI_SETTINGS:
            app_new.sv[st.key].set(vals[st.key]); getattr(app_old, st.var_name).set(vals[st.key])
        app_new.start_var.set("1"); app_old.start_var.set("1")
        c_new, c_old = app_new.build_config(1), app_old.build_config(1)
        if (vars(c_new) if c_new else None) != (vars(c_old) if c_old else None):
            mismatch += 1
            if mismatch <= 3: print("  差異範例：", {k: (vars(c_new)[k], vars(c_old)[k]) for k in vars(c_new) if vars(c_new)[k] != vars(c_old)[k]} if c_new and c_old else (c_new, c_old))
    ok(mismatch == 0, "2 隨機 300 組設定：build_config 的結果與舊版逐欄相同（型別、去空白、清單切分、下拉選單轉換）")

    # ---- 3. 不合法的輸入：錯誤訊息與舊版逐字相同 ----
    def reset_defaults():
        for st in GUI_SETTINGS:
            init = schema.initial_var_value(st, engine.Config)
            app_new.sv[st.key].set(init); getattr(app_old, st.var_name).set(init)
    reset_defaults(); diffs = []; tried = 0
    for st in [x for x in GUI_SETTINGS if x.type in ("int", "float")]:
        for bad in ("abc", "", "-5", str(int(st.hi) + 1), str(int(st.lo) - 1), "1e999x"):
            reset_defaults()
            app_new.sv[st.key].set(bad); getattr(app_old, st.var_name).set(bad)
            mb.showerror.reset_mock(); app_new.build_config(1); m_new = mb.showerror.call_args
            mb.showerror.reset_mock(); app_old.build_config(1); m_old = mb.showerror.call_args
            tried += 1
            if m_new != m_old: diffs.append((st.key, bad, m_new, m_old))
    ok(not diffs, f"3 {tried} 種不合法輸入：錯誤訊息與舊版逐字相同" + (f"（差異：{diffs[:2]}）" if diffs else ""))
    reset_defaults()

    # ---- 4. 設定檔：儲存的內容、載入的行為與舊版相同 ----
    for i in range(50):
        vals = {st.key: rand_value(st) for st in GUI_SETTINGS}
        for st in GUI_SETTINGS:
            app_new.sv[st.key].set(vals[st.key]); getattr(app_old, st.var_name).set(vals[st.key])
        app_new.save_settings(); app_old.save_settings()
        sn, so = json.loads(g.SETTINGS_FILE.read_text()), json.loads(old_gui.SETTINGS_FILE.read_text())
        if sn != so:
            ok(False, f"4 儲存內容有差異：{ {k: (sn.get(k), so.get(k)) for k in set(sn) | set(so) if sn.get(k) != so.get(k)} }")
    ok(True, "4 隨機 50 組設定：存進 gui_settings.json 的內容與舊版完全相同（舊版存的檔，新版可直接讀）")
    for i in range(50):
        vals = {st.key: rand_value(st) for st in GUI_SETTINGS}
        for st in GUI_SETTINGS: getattr(app_old, st.var_name).set(vals[st.key])
        app_old.save_settings(); data = json.loads(old_gui.SETTINGS_FILE.read_text())
        reset_defaults(); g.SETTINGS_FILE.write_text(json.dumps(data), encoding="utf-8"); old_gui.SETTINGS_FILE.write_text(json.dumps(data), encoding="utf-8")
        app_new.load_settings(); app_old.load_settings()
        d = [(st.key, app_new.sv[st.key].get(), getattr(app_old, st.var_name).get()) for st in GUI_SETTINGS if app_new.sv[st.key].get() != getattr(app_old, st.var_name).get()]
        if d: ok(False, f"4 載入結果有差異：{d}")
    ok(True, "4 載入舊版存的設定檔：50 組結果與舊版相同")
    legacy = {"timeout": "90", "imgmode": "bogus", "gcap": "75", "relax": False, "model": "gemini-9"}
    reset_defaults(); g.SETTINGS_FILE.write_text(json.dumps(legacy)); app_new.load_settings()
    ok(app_new.timeout_var.get() == "600" and app_new.imgmode_var.get() == "自動判斷" and app_new.gcap_var.get() == "75" and app_new.relax_var.get() is False and app_new.model_var.get() == "gemini-9",
       "4 舊設定的過濾規則保留：timeout 90 被忽略、不認得的選項被忽略、其餘正常載入")

    # ---- 5. 命令列 → Config：與舊版逐項相同 ----
    old_engine = load(str(ROOT / "versions" / "v2.12.1" / "trpg_translate_v2.py"), "old_engine")
    def captured_cfg(mod, argv):
        caught = []
        class Spy(mod.Config):
            def __init__(self, **kw): caught.append(kw); super().__init__(**kw)
        real = mod.Config; mod.Config = Spy
        cwd = os.getcwd(); os.chdir(tmp)
        try: rc = mod.main(argv + ["--merge-only"])
        finally: mod.Config = real; os.chdir(cwd)
        return caught[0] if caught else None
    ARGV = [[], ["--model", "x"], ["--timeout", "123"], ["--thinking", "high"], ["--auto-switch", "--fallback-models", "a,b"],
            ["--no-join", "--page-markers"], ["--no-ocr", "--ocr-scale", "2", "--ocr-always-probe"], ["--image-pages", "skip"],
            ["--glossary-textless-cap", "7"], ["--no-relax-safety", "--no-text-fallback"], ["--start-key", "3", "--min-interval", "1.5"],
            ["--congest-threshold", "4", "--recover-minutes", "9"], ["--triage-model", "z"], ["--with-prev-page", "--transport", "inline"],
            ["--start", "5", "--end", "9", "--redo", "2,4-5", "--prompt-file", "p.txt"], ["--max-fails", "9", "--max-consecutive-fails", "8"]]
    bad = []
    for argv in ARGV:
        kn, ko = captured_cfg(engine.cli, argv), captured_cfg(old_engine, argv)
        if kn != ko: bad.append((argv, {k: (kn.get(k), ko.get(k)) for k in set(kn) | set(ko) if kn.get(k) != ko.get(k)}))
    ok(not bad, f"5 {len(ARGV)} 組命令列參數：建立出的 Config 與舊版逐欄相同" + (f"（差異：{bad[:2]}）" if bad else ""))
    os.environ["GEMINI_MODEL_ID"] = "env-model"
    ok(captured_cfg(engine.cli, [])["model"] == captured_cfg(old_engine, [])["model"] == "env-model", "5 環境變數 GEMINI_MODEL_ID 仍可設定預設模型")
    del os.environ["GEMINI_MODEL_ID"]


# ---- 6. 擴充示範：新增一個設定，只需要「Config 加欄位」＋「宣告一筆」----
@dataclasses.dataclass
class Config2(engine.Config):
    foo_bar: int = 7                                              # 修改 1：在 Config 加欄位
NEW = schema.SETTINGS + (schema.Setting("foo", "foo_bar", "int", "新設定", lo=1, hi=9, ui=(15, 0), ui_lo=1, ui_hi=9,
                                         cli=("--foo-bar", None), help="示範用的新設定", tooltip="示範提示"),)   # 修改 2：宣告一筆
with patch.object(schema, "SETTINGS", NEW), patch.object(engine, "Config", Config2):
    app3 = g.App(MagicMock()); app3.keys = ["k"]
    ok("foo" in app3.sv and app3.foo_var.get() == "7" and "foo" in app3.sw, "6 新設定自動出現：有變數（預設 7）、有欄位")
    app3.foo_var.set("5"); ok(app3.build_config(1).foo_bar == 5, "6 自動進入引擎設定（build_config）")
    app3.save_settings(); ok(json.loads(g.SETTINGS_FILE.read_text())["foo"] == "5", "6 自動存進設定檔")
    app3.foo_var.set("1"); g.SETTINGS_FILE.write_text(json.dumps({"foo": "8"})); app3.load_settings()
    ok(app3.foo_var.get() == "8", "6 自動從設定檔載入")
    app3.foo_var.set("99"); mb.showerror.reset_mock(); app3.build_config(1)
    ok("「新設定」需介於 1 到 9" in str(mb.showerror.call_args), "6 自動有範圍檢查與錯誤訊息")
    import argparse
    p = argparse.ArgumentParser(); schema.add_cli_arguments(p, Config2)
    a = p.parse_args(["--foo-bar", "3"])
    ok(schema.config_kwargs_from_args(a, Config2)["foo_bar"] == 3 and schema.config_kwargs_from_args(p.parse_args([]), Config2)["foo_bar"] == 7, "6 自動有命令列參數 --foo-bar（含預設值）")
print("\nSCHEMA TESTS PASSED")
