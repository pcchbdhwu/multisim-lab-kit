"""COM 桥：用 32 位解释器打开指定 .ms14（Multisim COM 只注册在 32 位）。

用法（必须用 32 位 Python）:
    <venv32>/Scripts/python.exe com_open.py <path-to-ms14>
"""
from __future__ import annotations

import sys


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: com_open.py <ms14>")
        return 2
    path = sys.argv[1]
    try:
        import win32com.client as w
        app = w.Dispatch("MultisimInterface.MultisimApp")
        app.Connect()
        app.OpenFile(path)
        print("opened", path)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL {type(exc).__name__}: {exc}"[:200])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
