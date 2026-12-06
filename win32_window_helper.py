"""公共 Win32 桌面治理模块（Multisim / EasyEDA / SolidWorks 复用）。

设计要点（对应 MCP 升级方案 Phase 1-A）：
  * WMI 脱离 Job 启动：脚本结束不会连带杀 GUI 进程；
  * 线程级高 DPI：所有窗口矩形/截图统一换算到物理像素，禁止硬编码倍率；
  * 屏内归位：窗口若越界/最小化，强制回到工作区；
  * 白名单弹窗清理：只关标题严格等于 "Multisim" 且正文含数据库字样的 #32770，
    示波器/万用表/波特图等仪器面板（同为 #32770）一律保护；
  * 无焦点抓图：PrintWindow 优先，黑图检测失败后回退前台 BitBlt，再失败抛 CaptureError。

仅依赖 pywin32 + Pillow（本机已具备）。所有函数只做事、不打印，调用方决定日志。
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

try:
    import win32api
    import win32con
    import win32gui
    import win32process
except ImportError as exc:  # pragma: no cover
    raise RuntimeError("需要 pywin32：python -m pip install pywin32") from exc

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

# --------------------------------------------------------------------------- 常量

DB_MODAL_TITLE = "Multisim"
DB_KEYWORDS = ("主数据库", "Master Database", "访问数据库时发生错误", "企业数据库", "用户数据库")
PROTECTED_TITLE_TOKENS = ("示波器", "Oscilloscope", "XSC", "XMM", "XBP", "万用表", "波特图")

DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)


class CaptureError(RuntimeError):
    """截图失败（含黑图/零尺寸）。"""


class WindowNotFound(RuntimeError):
    """等待窗口超时。"""


# --------------------------------------------------------------------------- DPI

class per_monitor_dpi:
    """线程级 DPI感知上下文：进入后 GetWindowRect/截图坐标统一为物理像素。"""

    def __init__(self) -> None:
        self._prev = None
        self._fn = getattr(user32, "SetThreadDpiAwarenessContext", None)

    def __enter__(self):
        if self._fn:
            self._fn.argtypes = [ctypes.c_void_p]
            self._fn.restype = ctypes.c_void_p
            self._prev = self._fn(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
        return self

    def __exit__(self, *exc):
        if self._fn and self._prev:
            self._fn(self._prev)
        return False


def window_scale(hwnd: int) -> float:
    """返回 物理/逻辑 像素倍率（同一次调用内保持 DPI 上下文一致）。"""
    try:
        dpi = user32.GetDpiForWindow(ctypes.c_void_p(hwnd))
        if dpi:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


# --------------------------------------------------------------------------- 启动

def launch_detached(exe: str | Path, args: Sequence[str] = (), cwd: str | Path | None = None) -> int:
    """通过 WMI 拉起进程，脱离调用者 Job Object；返回 PID。"""
    exe = str(exe)
    workdir = str(cwd or Path(exe).parent)
    # Pass input as ASCII JSON on stdin. No path is interpreted as PowerShell code.
    payload = json.dumps({"CommandLine": subprocess.list2cmdline([exe, *map(str, args)]),
                          "CurrentDirectory": workdir}, ensure_ascii=True)
    ps = ("$ErrorActionPreference='Stop'; $p=[Console]::In.ReadToEnd() | ConvertFrom-Json; "
          "$r=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
          "@{CommandLine=$p.CommandLine;CurrentDirectory=$p.CurrentDirectory}; "
          "$r | Select-Object ReturnValue,ProcessId | ConvertTo-Json -Compress")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                            input=payload, capture_output=True, text=True, timeout=60, check=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    response = json.loads(result.stdout)
    pid, status = response.get("ProcessId"), response.get("ReturnValue")
    if type(status) is not int or status != 0 or type(pid) is not int or pid <= 0:
        raise RuntimeError(f"WMI process creation failed (ReturnValue={status}, PID={pid})")
    return pid



# --------------------------------------------------------------------------- 查找/等待

def list_windows(pid: int | None = None, visible_only: bool = True) -> list[dict]:
    out: list[dict] = []

    def cb(hwnd, _):
        if visible_only and not win32gui.IsWindowVisible(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return True
        try:
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return True
        if pid is not None and wpid != pid:
            return True
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        out.append({"hwnd": hwnd, "pid": wpid, "title": title,
                    "cls": win32gui.GetClassName(hwnd), "rect": (l, t, r - l, b - t)})
        return True

    win32gui.EnumWindows(cb, None)
    return out


def find_window(pid: int, token: str, visible_only: bool = True) -> int | None:
    for w in list_windows(pid, visible_only=visible_only):
        if token in w["title"]:
            return w["hwnd"]
    return None


def show_window(hwnd: int, x: int = 700, y: int = 40,
                size: tuple[int, int] | None = None, *, lease=None) -> tuple[int, int, int, int]:
    """Show or reposition a bound panel only when needed."""
    from desktop_lease import LeaseDenied, is_window_owned_by

    if lease is None:
        raise LeaseDenied("no_lease", "show_window 需要显式 DesktopLease")
    lease.begin_step("show")
    try:
        panel = getattr(lease, "panel", None)
        if not is_window_owned_by(hwnd, lease.target.pid) or (panel is not None and hwnd != panel):
            lease.pause("target_changed")
            raise LeaseDenied("target_changed")
        if win32gui.IsWindowVisible(hwnd):
            rect = win32gui.GetWindowRect(hwnd)
            monitor = win32api.MonitorFromRect(rect, win32con.MONITOR_DEFAULTTONULL)
            if monitor:
                left, top, right, bottom = win32api.GetMonitorInfo(monitor)["Monitor"]
                l, t, r, b = rect
                if left <= l < r <= right and top <= t < b <= bottom:
                    return rect
        win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
        lease.require()
        flags = win32con.SWP_SHOWWINDOW | win32con.SWP_NOACTIVATE
        w, h = size if size else (0, 0)
        if not size:
            flags |= win32con.SWP_NOSIZE
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, x, y, w, h, flags)
        time.sleep(0.5)
        return win32gui.GetWindowRect(hwnd)
    finally:
        lease.end_step()


def terminate_image(image: str = "multisim.exe", wait: float = 3.0) -> int:
    """已禁用：禁止按进程名结束全部 Multisim（可能摧毁用户未保存文档）。"""
    raise RuntimeError(
        "terminate_image 已禁用；只允许 terminate_owned(pid, create_time) 清理本任务自有进程"
    )


def terminate_owned(pid: int, create_time: float) -> bool:
    """只结束 pid + 创建时间都匹配的本任务进程。"""
    from desktop_lease import process_create_time

    actual = process_create_time(int(pid))
    if not actual or abs(actual - float(create_time)) > 0.01:
        return False
    try:
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"], capture_output=True, timeout=20)
        return True
    except Exception:
        return False


def wait_for_window(pid: int, token: str, timeout: float = 60.0, poll: float = 1.0) -> int:
    end = time.time() + timeout
    while time.time() < end:
        hwnd = find_window(pid, token)
        if hwnd:
            return hwnd
        time.sleep(poll)
    raise WindowNotFound(f"等待窗口超时（pid={pid}, token={token!r}, {timeout}s）")


def wait_for_design(pid: int, timeout: float = 150.0, poll: float = 1.5, *, lease) -> int:
    """等待设计真正载入：期间持续清理数据库弹窗（弹窗会阻塞载入）。"""
    end = time.time() + timeout
    while time.time() < end:
        hwnd = find_window(pid, " - Multisim - ")
        if hwnd:
            return hwnd
        dismiss_database_modal(pid, timeout=0.6, poll=0.2, lease=lease)
        time.sleep(poll)
    raise WindowNotFound(f"等待设计载入超时（pid={pid}, {timeout}s）")


def prepare_session(pid: int, x: int = 40, y: int = 40, w: int = 1440, h: int = 900,
                    timeout: float = 150.0, *, lease) -> dict:
    """启动后标准流程：关数据库弹窗 → 等设计载入 → 主窗归位。"""
    hwnd = wait_for_design(pid, timeout=timeout, lease=lease)
    closed = dismiss_database_modal(pid, timeout=6.0, lease=lease)
    hwnd = find_window(pid, " - Multisim - ") or hwnd
    moved, rect = ensure_on_screen(hwnd, x=x, y=y, w=w, h=h, lease=lease)
    return {"pid": pid, "frame": hwnd, "closed_modals": closed, "moved": moved, "rect": rect}


# --------------------------------------------------------------------------- 归位

def ensure_on_screen(hwnd: int, x: int = 40, y: int = 40, w: int = 1440, h: int = 900,
                     *, lease=None) -> tuple[bool, tuple]:
    """窗口若最小化或任一边越出主屏工作区，则归位；移动前必须持有租约。"""
    moved = False
    if win32gui.IsIconic(hwnd) or _out_of_screen(hwnd):
        if lease is None:
            from desktop_lease import LeaseDenied

            raise LeaseDenied("no_lease", "ensure_on_screen 需要显式 DesktopLease")
        lease.begin_step("move")
        try:
            try:
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                    moved = True
            except Exception:
                pass
            with per_monitor_dpi():
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                sw = user32.GetSystemMetrics(0)
                sh = user32.GetSystemMetrics(1)
                if left < 0 or top < 0 or right > sw or bottom > sh or (right - left) < 200:
                    win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, x, y, w, h,
                                          win32con.SWP_SHOWWINDOW | win32con.SWP_NOACTIVATE)
                    moved = True
            time.sleep(0.4)
        finally:
            lease.end_step()
    with per_monitor_dpi():
        rect = win32gui.GetWindowRect(hwnd)
    return moved, rect


def _out_of_screen(hwnd: int) -> bool:
    try:
        with per_monitor_dpi():
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            sw = user32.GetSystemMetrics(0)
            sh = user32.GetSystemMetrics(1)
            return left < 0 or top < 0 or right > sw or bottom > sh or (right - left) < 200
    except Exception:
        return True


# --------------------------------------------------------------------------- 弹窗

def _dlg_text_contains(hwnd: int, keywords: Iterable[str]) -> bool:
    found = {"hit": False}

    def child_cb(child, _):
        try:
            text = win32gui.GetWindowText(child)
        except Exception:
            return True
        for kw in keywords:
            if kw in (text or ""):
                found["hit"] = True
                return False
        return True

    try:
        win32gui.EnumChildWindows(hwnd, child_cb, None)
    except Exception:
        pass
    if not found["hit"]:
        try:
            title = win32gui.GetWindowText(hwnd)
            found["hit"] = any(kw in title for kw in keywords)
        except Exception:
            pass
    return found["hit"]


def dismiss_database_modal(pid: int, timeout: float = 12.0, poll: float = 0.5, *, lease) -> list[str]:
    """关闭数据库/初始化告警弹窗；仪器面板等 #32770 一律保护。

    只点击标题严格等于 Multisim 的已知弹窗，每次点击都需有效租约。
    """
    from desktop_lease import LeaseDenied
    if lease is None:
        raise LeaseDenied("no_lease", "dismiss_database_modal 需要显式 DesktopLease")
    closed: list[str] = []
    end = time.time() + timeout
    while time.time() < end:
        target = None
        for w in list_windows(pid):
            if w["cls"] != "#32770":
                continue
            if w["title"].strip() != DB_MODAL_TITLE:
                continue
            if any(tok in w["title"] for tok in PROTECTED_TITLE_TOKENS):
                continue
            target = w
            break
        if target is None:
            if closed:
                return closed
            time.sleep(poll)
            continue
        # 优先点确认按钮；找不到就发 IDOK
        clicked = False
        found = {"hwnd": None}

        def find_ok(child, _):
            text = (win32gui.GetWindowText(child) or "").strip()
            if any(k in text for k in ("确认", "确定", "OK", "Ok")):
                found["hwnd"] = child
                return False
            return True

        try:
            win32gui.EnumChildWindows(target["hwnd"], find_ok, None)
        except Exception:
            pass
        if found["hwnd"]:
            try:
                lease.begin_step("click")
                try:
                    win32gui.SendMessage(target["hwnd"], win32con.WM_COMMAND, 1 | (0 << 16),
                                         found["hwnd"])
                finally:
                    lease.end_step()
                clicked = True
            except LeaseDenied:
                raise
            except Exception:
                pass
        if not clicked:
            try:
                lease.begin_step("click")
                try:
                    win32gui.PostMessage(target["hwnd"], win32con.WM_COMMAND, 1, 0)
                finally:
                    lease.end_step()
            except LeaseDenied:
                raise
            except Exception:
                pass
        closed.append(target["title"])
        time.sleep(0.8)
    return closed


# --------------------------------------------------------------------------- 抓图

class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16),
                ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", ctypes.c_uint32 * 3)]


def _grab(hwnd: int, method: str):
    from PIL import Image
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    if w <= 0 or h <= 0:
        raise CaptureError("窗口尺寸为零")
    user32.GetWindowDC.restype = ctypes.c_void_p
    user32.GetWindowDC.argtypes = [ctypes.c_void_p]
    user32.GetDC.restype = ctypes.c_void_p
    user32.GetDC.argtypes = [ctypes.c_void_p]
    gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
    gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.restype = ctypes.c_void_p
    gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.BitBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    user32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]

    if method == "screen":
        src = user32.GetDC(None)
        off = (l, t)
    else:
        src = user32.GetWindowDC(ctypes.c_void_p(hwnd))
        off = (0, 0)
    mdc = gdi32.CreateCompatibleDC(src)
    bmp = gdi32.CreateCompatibleBitmap(src, w, h)
    gdi32.SelectObject(mdc, bmp)
    if method == "screen":
        gdi32.BitBlt(mdc, 0, 0, w, h, src, off[0], off[1], 0x00CC0020)
    else:
        user32.PrintWindow(ctypes.c_void_p(hwnd), mdc, 2)
        gdi32.BitBlt(mdc, 0, 0, w, h, src, 0, 0, 0x00CC0020)
    bi = _BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
    try:
        gdi32.DeleteObject(ctypes.c_void_p(bmp))
        gdi32.DeleteDC(ctypes.c_void_p(mdc))
        user32.ReleaseDC(ctypes.c_void_p(hwnd if method != "screen" else 0), ctypes.c_void_p(src))
    except Exception:
        pass
    return img


def _effective_ratio(img) -> float:
    """非纯黑/纯白有效像素占比（0~1）。"""
    import numpy as np
    arr = np.asarray(img).astype(int)
    lum = arr.mean(axis=2)
    valid = ((lum > 8) & (lum < 247)).mean()
    return float(valid)


def capture_window(hwnd: int, path: str | Path, min_valid_ratio: float = 0.02) -> dict:
    """PrintWindow 抓图；有效像素不足则回退前台 BitBlt；仍失败抛 CaptureError。

    抓图只读，不移动/还原窗口（A-P0-05）。窗口最小化或尺寸异常时直接失败。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    attempts = []
    with per_monitor_dpi():
        if win32gui.IsIconic(hwnd):
            raise CaptureError("目标窗口最小化；拒绝为截图还原/移动窗口")
        for method in ("printwindow", "screen"):
            try:
                img = _grab(hwnd, method)
            except Exception as exc:
                attempts.append((method, f"error: {exc}"))
                continue
            ratio = _effective_ratio(img)
            if ratio >= min_valid_ratio:
                img.save(path)
                digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
                return {"ok": True, "method": method, "path": str(path),
                        "size": img.size, "valid_ratio": round(ratio, 4), "sha256_16": digest}
            attempts.append((method, f"valid_ratio={ratio:.4f}"))
    raise CaptureError(f"截图失败，两种方法均无效：{attempts}")


# --------------------------------------------------------------------------- 键盘

def post_key(hwnd: int, vk: int, *, lease=None) -> None:
    """向目标窗口投递按键；需要显式租约（控件消息不等于后台安全）。"""
    if lease is None:
        from desktop_lease import LeaseDenied

        raise LeaseDenied("no_lease", "post_key 需要显式 DesktopLease")
    lease.begin_step("key")
    try:
        win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, vk, 0x00000001)
        win32gui.PostMessage(hwnd, win32con.WM_KEYUP, vk, 0xC0000001)
    finally:
        lease.end_step()


if __name__ == "__main__":  # 自检
    print("win32_window_helper ready; windows:", len(list_windows()))


def force_repaint(hwnd: int, delta: int = 8, settle: float = 0.8,
                  target: tuple[int, int] | None = None, *, lease=None) -> dict:
    """强制重排重绘（Multisim 首次打开常只画一部分，resize 一下即完整）。

    会改变窗口尺寸，必须持有租约；无租约返回失败而不是偷偷移动。
    """
    if lease is None:
        return {"ok": False, "error": "no_lease"}
    lease.begin_step("move")
    try:
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        w, h = (target if target else (max(400, r - l), max(300, b - t)))
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, l, t, w - delta, h - delta,
                              win32con.SWP_SHOWWINDOW)
        time.sleep(settle)
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, l, t, w, h,
                              win32con.SWP_SHOWWINDOW)
        time.sleep(settle)
        return {"ok": True, "size": (w, h)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}
    finally:
        lease.end_step()


def open_design_ready(exe: str, ms14: str | Path, timeout: float = 150.0, *, lease) -> dict:
    """标准开工程流程：启动本任务自有实例 → 关弹窗等载入 → 归位 → 重绘。

    不再按进程名杀全部 Multisim；只记录本任务 pid + 创建时间用于后续清理。
    """
    if lease is None:
        from desktop_lease import LeaseDenied

        raise LeaseDenied("no_lease", "open_design_ready 需要显式 DesktopLease")
    lease.begin_step("show")
    try:
        pid = launch_detached(exe, [str(ms14)])
    finally:
        lease.end_step()
    from desktop_lease import process_create_time

    create_time = process_create_time(pid)
    sess = prepare_session(pid, timeout=timeout, lease=lease)
    repaint = force_repaint(sess["frame"], lease=lease)
    sess.update({"pid": pid, "create_time": create_time, "repaint": repaint})
    return sess


def terminate_pid(pid: int) -> None:
    """只结束指定 pid 的 Multisim 实例（并行车道互不干扰）。"""
    import subprocess
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=20)
    except Exception:
        pass


def terminate_pid_of_file(ms14) -> None:
    """结束标题里含该工程名的实例，避免旧实例占用文件导致加载卡死。"""
    import subprocess
    stem = Path(ms14).stem
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq multisim.exe", "/NH"],
                             capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2 or "multisim" not in parts[0].lower():
            continue
        try:
            pid = int(parts[1])
        except ValueError:
            continue
        for w in list_windows(pid, visible_only=False):
            if stem in w["title"]:
                terminate_pid(pid)
                time.sleep(1.0)
                return
