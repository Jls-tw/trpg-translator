"""測試共用環境：假的 tkinter（不需要有畫面）、假的 Gemini 套件，並建立一個 App。

執行：python tests/run_all.py
"""
import sys, types, time, tempfile, json
from pathlib import Path
from unittest.mock import MagicMock, patch

class Var:
    def __init__(self, master=None, value=None): self.v = value
    def get(self): return self.v
    def set(self, v): self.v = v
tk = types.ModuleType("tkinter")
tk.StringVar = tk.BooleanVar = tk.DoubleVar = Var
tk.TclError = type("TclError", (Exception,), {})
tk.Tk = MagicMock; tk.Widget = object
tk.__getattr__ = lambda name: MagicMock()
mb = MagicMock(); mb.askyesno.return_value = True
tk.filedialog = MagicMock(); tk.messagebox = mb; tk.ttk = MagicMock(); tk.font = MagicMock()
st = types.ModuleType("tkinter.scrolledtext"); st.ScrolledText = lambda *a, **k: MagicMock()
sys.modules.update({"tkinter": tk, "tkinter.font": tk.font, "tkinter.ttk": tk.ttk,
                    "tkinter.filedialog": tk.filedialog, "tkinter.messagebox": mb, "tkinter.scrolledtext": st})
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests" / "stubs"), str(ROOT)]
import trpg_translate_gui as g
engine = g.engine
tmp = Path(tempfile.mkdtemp())
g.SETTINGS_FILE = tmp / "gui_settings.json"
root = MagicMock()
app = g.App(root)
app.keys = ["k1", "k2"]
app.out_var.set(str(tmp / "out"))
app.log_text.yview.return_value = (0.0, 1.0)
app.log_text.index.return_value = "10.0"
def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)
