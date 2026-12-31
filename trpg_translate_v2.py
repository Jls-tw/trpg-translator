# -*- coding: utf-8 -*-
"""相容入口：引擎已拆成 trpg/ 套件（各模組分工見 docs/MAP.md）。

- `import trpg_translate_v2 as engine` 取得的就是 trpg 套件，舊程式的寫法不用改。
- `python trpg_translate_v2.py ...` 等同 `python -m trpg ...`（命令列用法不變）。
"""
import sys

import trpg

if __name__ == "__main__":
    sys.exit(trpg.cli.main())
else:
    sys.modules[__name__] = trpg
