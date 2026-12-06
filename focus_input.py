"""Click a bound control in per-monitor DPI coordinates and verify keyboard focus."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

import win32gui
import win32process

user32 = ctypes.WinDLL("user32", use_last_error=True)


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                ("rcCaret", wintypes.RECT)]


class ClickRejected(RuntimeError):
    pass


DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)


class dpi_context:
    def __init__(self) -> None:
        self._prev = None
        self._fn = getattr(user32, "SetThreadDpiAwarenessContext", None)

    def __enter__(self):
        if self._fn:
            self._fn.restype = ctypes.c_void_p
            self._fn.argtypes = [ctypes.c_void_p]
            self._prev = self._fn(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        return self

    def __exit__(self, *exc):
        if self._fn and self._prev:
            self._fn(self._prev)
        return False


def focus_of(hwnd: int) -> tuple[int, int]:
    """返回 (焦点窗口, 活动窗口)。"""
    tid, _ = win32process.GetWindowThreadProcessId(hwnd)
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(GUITHREADINFO)
    user32.GetGUIThreadInfo(tid, ctypes.byref(info))
    return int(info.hwndFocus or 0), int(info.hwndActive or 0)


def click_control(panel: int, ctrl: int, settle: float = 0.3, *, lease=None) -> dict:
    """先验证归属与前景，再点击一次并检查焦点；失败即停，不做坐标兜底。"""
    if lease is None:
        raise ClickRejected("no DesktopLease")
    import instrument_configure as C

    with dpi_context():
        if not win32gui.IsChild(panel, ctrl):
            raise ClickRejected("目标控件不属于示波器面板")
        l, t, r, b = win32gui.GetWindowRect(ctrl)
        x, y = (l + r) // 2, (t + b) // 2
        clicked = C.click_at(x, y, expect_foreground=panel, expect_window=ctrl, lease=lease)
    if not clicked["clicked"]:
        raise ClickRejected(clicked["reason"])
    time.sleep(settle)
    foc, act = focus_of(panel)
    if foc != ctrl:
        detail = f"点击未命中控件 {ctrl}: focus={foc} active={act}"
        lease.pause("control_focus_lost", detail)
        raise ClickRejected(detail)
    return {"ok": True, "point": [x, y], "focus": foc, "active": act}
