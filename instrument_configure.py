"""示波器面板档位注入（Phase 1-C configure 原语）。

策略（与实测结论一致：文件级档位不生效，只能走 GUI）：
    1. 前置守卫：读系统空闲时间 + 前台窗口，用户 60s 内有过输入则拒绝注入（桌面接管护栏）；
    2. 把面板前置，按 ControlID 定位 Edit（10021 时基 / 10030 A 刻度 / 10039 B 刻度 / 10032,10041 位移）；
    3. SendInput 真实鼠标点击 + 全选 + 逐字键入 + Enter；
    4. 每轮结束后用 instrument_probe 做像素核验；最多 3 轮，仍失败则返回 needs_human 清单。

用法:
    python instrument_configure.py --pid 1234 --plan '{"timebase":"500 us","ch_a":"2 V","ch_b":"20 mV"}'
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import win32gui  # noqa: E402
import win32con  # noqa: E402
import win32process  # noqa: E402

import desktop_lease as DL
import instrument_probe as P  # noqa: E402
import win32_window_helper as W  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CTRL = {"timebase": 10021, "timebase_pos": 10023,
        "ch_a": 10030, "ch_a_pos": 10032,
        "ch_b": 10039, "ch_b_pos": 10041,
        "trigger_level": 10054}

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_CONTROL, VK_A, VK_RETURN = 0x11, 0x41, 0x0D


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)
    return item


def send_keys(items, *, lease=None) -> None:
    if lease is not None:
        tick = DL.kernel32.GetTickCount()
        for item in items:
            (item.ki if item.type == INPUT_KEYBOARD else item.mi).time = tick
        lease.note_input_batch(tick)
    arr = (INPUT * len(items))(*items)
    sent = user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
    if sent == len(items):
        if lease is not None:
            lease.note_input_batch(tick, DL.kernel32.GetTickCount())
        return
    # Windows may report a partially accepted batch. Only release inputs already
    # pressed by this call; do not send the unaccepted text, clicks or shortcuts.
    held = {}
    for event in items[:sent]:
        if event.type == INPUT_KEYBOARD:
            key = (event.ki.wVk, event.ki.wScan)
            if event.ki.dwFlags & KEYEVENTF_KEYUP:
                held.pop(key, None)
            else:
                held[key] = _key(key[0], key[1], event.ki.dwFlags | KEYEVENTF_KEYUP)
        elif event.mi.dwFlags == 2:
            held["left"] = mouse_input(4)
        elif event.mi.dwFlags == 4:
            held.pop("left", None)
    if held:
        releases = list(reversed(held.values()))
        cleanup = (INPUT * len(releases))(*releases)
        done = user32.SendInput(len(cleanup), cleanup, ctypes.sizeof(INPUT))
        if done != len(releases):
            raise DL.LeaseDenied("input_release_unconfirmed")
    raise DL.LeaseDenied("input_batch_incomplete")


def mouse_input(flags):
    event = INPUT()
    event.mi.dwFlags = flags
    return event


@contextmanager
def control_input(lease, action, panel, editor=None):
    import focus_input as FI
    lease.begin_step(action)
    try:
        if (win32gui.GetForegroundWindow() != panel or
                not DL.is_window_owned_by(panel, lease.target.pid)):
            raise DL.LeaseDenied("scope_foreground_lost")
        if editor is not None and (not win32gui.IsChild(panel, editor)
                                   or FI.focus_of(panel)[0] != editor):
            raise DL.LeaseDenied("control_focus_lost")
        yield
    except DL.LeaseDenied as exc:
        lease.pause(exc.reason, exc.detail)
        raise
    finally:
        lease.end_step()


VK_MAP = {**{str(d): 0x30 + d for d in range(10)},
          **{chr(ord("A") + i): 0x41 + i for i in range(26)},
          " ": 0x20, ".": 0xBE, "-": 0xBD, "/": 0xBF}
VK_UP, VK_DOWN, VK_LEFT, VK_RIGHT, VK_TAB = 0x26, 0x28, 0x25, 0x27, 0x09
VK_BACK, VK_DELETE, VK_ESC = 0x08, 0x2E, 0x1B


def press(vk: int, pause: float = 0.06) -> None:
    """纯 VK 键事件（不带 scan code / extended 标志）。

    实测：keybd 事件若只给 scan code（vk=0），Multisim 的刻度框收不到 WM_KEYDOWN，
    必须给出有效 VK 才会被处理；这正是此前"注入无效"的真正原因。
    """
    send_keys([_key(vk=vk), _key(vk=vk, flags=KEYEVENTF_KEYUP)])
    time.sleep(pause)


def type_ascii(text: str, pause: float = 0.05) -> None:
    for ch in text:
        vk = VK_MAP.get(ch.upper() if ch.isalpha() else ch)
        if vk is None:
            continue
        press(vk, pause)


def type_text(text: str) -> None:
    items = []
    for ch in text:
        code = ord(ch)
        items.append(_key(scan=code, flags=KEYEVENTF_UNICODE))
        items.append(_key(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    send_keys(items)


def key_press(vk: int, *, lease=None) -> None:
    send_keys([_key(vk=vk), _key(vk=vk, flags=KEYEVENTF_KEYUP)], lease=lease)


def combo(ctrl_vk: int, other_vk: int, *, lease=None) -> None:
    send_keys([_key(vk=ctrl_vk), _key(vk=other_vk), _key(vk=other_vk, flags=KEYEVENTF_KEYUP),
               _key(vk=ctrl_vk, flags=KEYEVENTF_KEYUP)], lease=lease)


def idle_seconds() -> float:
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return (kernel32.GetTickCount() - info.dwTime) / 1000.0


def find_child(hwnd: int, ctrl_id: int) -> int | None:
    hit = {"hwnd": None}

    def cb(child, _):
        try:
            if win32gui.GetDlgCtrlID(child) == ctrl_id and win32gui.GetClassName(child) == "Edit":
                hit["hwnd"] = child
                return False
        except Exception:
            pass
        return True

    win32gui.EnumChildWindows(hwnd, cb, None)
    return hit["hwnd"]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def window_at(x: int, y: int) -> int:
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.WindowFromPoint.argtypes = [POINT]
    return int(user32.WindowFromPoint(POINT(int(x), int(y))) or 0)


def point_belongs_to(hwnd: int, x: int, y: int) -> bool:
    """Check whether the point hits the target window or one of its children."""
    hit = window_at(x, y)
    if not hit:
        return False
    if hit == hwnd or win32gui.IsChild(hwnd, hit):
        return True
    # Win32 BS_GROUPBOX siblings enclose Edit controls in MFC dialogs and are
    # returned by WindowFromPoint even though real clicks pass through them.
    parent = win32gui.GetParent(hwnd)
    if (parent and win32gui.GetParent(hit) == parent
            and win32gui.GetClassName(hit) == "Button"
            and (win32gui.GetWindowLong(hit, win32con.GWL_STYLE) & 0x0F) == win32con.BS_GROUPBOX):
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        return l <= x < r and t <= y < b
    return False


def click_at(x: int, y: int, expect_foreground: int | None = None,
             expect_window: int | None = None, *, lease=None) -> dict:
    """Click a bounded point in the caller's per-monitor DPI context."""
    if lease is None or not expect_window:
        return {"clicked": False, "reason": "no_bound_target"}
    panel = expect_foreground or expect_window
    with control_input(lease, "click", panel):
        if expect_window != panel and not win32gui.IsChild(panel, expect_window):
            raise DL.LeaseDenied("target_changed")
        if win32gui.GetForegroundWindow() != panel:
            raise DL.LeaseDenied("scope_foreground_lost")
        if not point_belongs_to(expect_window, x, y):
            raise DL.LeaseDenied("point_not_on_target")
        if not user32.SetCursorPos(int(x), int(y)):
            raise DL.LeaseDenied("cursor_move_failed")
        point = lease.check_user_input(cursor_target=(x, y))
        if win32gui.GetForegroundWindow() != panel:
            raise DL.LeaseDenied("scope_foreground_lost")
        if not point_belongs_to(expect_window, *point):
            raise DL.LeaseDenied("point_not_on_target")
        send_keys([mouse_input(2), mouse_input(4)], lease=lease)
        lease.injected_events += 1
    return {"clicked": True, "x": x, "y": y}


def _alt_unlock() -> None:
    """已停用：Alt 解锁属于抢前台，不允许出现在自动化路径。"""
    raise RuntimeError("_alt_unlock 已禁用（A-P0-04）")


def focus_window(hwnd: int, *, lease=None) -> bool:
    """Request foreground once. A denied request returns control to the user."""
    from desktop_lease import LeaseDenied, is_window_owned_by

    if lease is None:
        raise LeaseDenied("no_lease")
    lease.begin_step("focus")
    try:
        bound_panel = getattr(lease, "panel", None)
        if (not is_window_owned_by(hwnd, lease.target.pid)
                or (bound_panel is not None and hwnd not in {lease.target.hwnd, bound_panel})):
            lease.pause("target_changed")
            raise LeaseDenied("target_changed")
        foreground = win32gui.GetForegroundWindow()
        if foreground == hwnd:
            return True
        if (not is_window_owned_by(foreground, lease.target.pid)
                or (bound_panel is not None and foreground not in {lease.target.hwnd, bound_panel})):
            lease.pause("human_focus_required")
            return False
        try:
            win32gui.SetForegroundWindow(hwnd)
        except win32gui.error:
            pass
        clicked = False
        if (win32gui.GetForegroundWindow() != hwnd
                and "click" in lease.granted_actions
                and is_window_owned_by(win32gui.GetForegroundWindow(), lease.target.pid)):
            with W.per_monitor_dpi():
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                cx = l + min(120, max(20, (r - l) // 4))
                cy = t + 16
                if point_belongs_to(hwnd, cx, cy) and user32.SetCursorPos(int(cx), int(cy)):
                    point = lease.check_user_input(cursor_target=(cx, cy))
                    if (is_window_owned_by(win32gui.GetForegroundWindow(), lease.target.pid)
                            and point_belongs_to(hwnd, *point)):
                        send_keys([mouse_input(2), mouse_input(4)], lease=lease)
                        clicked = True
                        lease.injected_events += 1
                        for _ in range(50):
                            time.sleep(0.05)
                            if win32gui.GetForegroundWindow() == hwnd:
                                break
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        lease.pause("human_focus_required", f"fg={win32gui.GetForegroundWindow()} hwnd={hwnd} clicked={clicked}")
        return False
    finally:
        lease.end_step()


def guard(panel: int, min_idle: float = 60.0, require_foreground: bool = True) -> dict:
    """注入前置检查：系统必须空闲(min_idle) 且（默认）目标面板已在前台。"""
    idle = idle_seconds()
    fg = win32gui.GetForegroundWindow()
    focused = fg == panel
    ok = idle >= min_idle and (focused or not require_foreground)
    return {"idle_s": round(idle, 1), "min_idle_required": min_idle,
            "foreground": win32gui.GetWindowText(fg)[:60],
            "panel_is_foreground": focused,
            "require_foreground": require_foreground,
            "allowed": ok}


def click_target(panel: int, ctrl_id: int, arrow: str | None = None) -> dict:
    """返回控件的物理像素点击点（并可在截图上画红点核验）。"""
    child = find_child(panel, ctrl_id)
    if not child:
        return {"ok": False, "reason": "control_not_found", "ctrl_id": ctrl_id}
    # 注意：本进程是 DPI-unaware，GetWindowRect / SetCursorPos / WindowFromPoint
    # 三者共用同一套"虚拟化"坐标；不要在这里切到 per-monitor 上下文（会整体放大 1.5 倍）。
    l, t, r, b = win32gui.GetWindowRect(child)
    if arrow == "down":
        return {"ok": True, "x": (l + r) // 2, "y": b - 4, "ctrl_id": ctrl_id,
                "rect": [l, t, r, b]}
    if arrow == "up":
        return {"ok": True, "x": (l + r) // 2, "y": t + 4, "ctrl_id": ctrl_id,
                "rect": [l, t, r, b]}
    return {"ok": True, "x": (l + r) // 2, "y": (t + b) // 2, "ctrl_id": ctrl_id,
            "rect": [l, t, r, b]}


def set_field(panel: int, ctrl_id: int, text: str, *, lease=None) -> dict:
    if lease is None:
        return {"ctrl_id": ctrl_id, "ok": False, "reason": "no_lease"}
    child = find_child(panel, ctrl_id)
    if not child:
        return {"ctrl_id": ctrl_id, "ok": False, "reason": "control_not_found"}
    import focus_input as FI
    FI.click_control(panel, child, lease=lease)
    codes = [VK_MAP.get(ch.upper()) for ch in text]
    if any(vk is None for vk in codes):
        raise DL.LeaseDenied("unsupported_field_text")
    with control_input(lease, "key", panel, child):
        combo(VK_CONTROL, VK_A, lease=lease)
    time.sleep(0.1)
    for vk in [*codes, VK_RETURN]:
        with control_input(lease, "key", panel, child):
            key_press(vk, lease=lease)
        time.sleep(0.05)
    time.sleep(0.5)
    return {"ctrl_id": ctrl_id, "ok": True, "text": text}


def configure(pid: int, plan: dict, allow_input: bool = False, min_idle: float = 60.0,
              max_rounds: int = 3, shot_dir: str | Path | None = None, *, lease=None) -> dict:
    panel = P.find_instrument(pid, "XSC")
    if not panel:
        return {"ok": False, "reason": "instrument_not_found"}
    # allow_input / idle 都不能制造授权：唯一入口是 DesktopLease（A-P0-04）
    if lease is None:
        return {"ok": False, "reason": "input_not_allowed", "detail": "no DesktopLease",
                "guard": guard(panel, min_idle), "human_checklist": plan}

    W.show_window(panel, lease=lease)
    focused = focus_window(panel, lease=lease)
    g = guard(panel, min_idle)
    if not focused:
        return {"ok": False, "reason": "focus_failed", "guard": g, "human_checklist": plan}

    attempts = []
    for rnd in range(1, max_rounds + 1):
        applied = []
        for key, value in plan.items():
            ctrl_id = CTRL.get(key)
            if not ctrl_id:
                continue
            applied.append(set_field(panel, ctrl_id, str(value), lease=lease))
        time.sleep(0.6)
        shot = Path(shot_dir or ".") / f"cfg_round{rnd}.png"
        res = P.verify_scope(pid, shot)
        attempts.append({"round": rnd, "fields": applied,
                         "metrics": res.get("metrics"), "verdict": res.get("verdict")})
        if (res.get("verdict") or {}).get("both_pass"):
            return {"ok": True, "rounds": attempts, "guard": g}
    return {"ok": False, "reason": "max_rounds_reached", "rounds": attempts,
            "guard": g, "human_checklist": plan}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--plan", required=True, help='JSON, e.g. {"timebase":"500 us","ch_a":"2 V","ch_b":"20 mV"}')
    ap.add_argument("--allow-input", action="store_true")
    ap.add_argument("--min-idle", type=float, default=60.0)
    ap.add_argument("--shot-dir", default=os.environ.get("MULTISIM_SHOT_DIR", "./shots"))
    args = ap.parse_args()
    out = configure(args.pid, json.loads(args.plan), allow_input=args.allow_input,
                    min_idle=args.min_idle, shot_dir=args.shot_dir)
    print(json.dumps(out, ensure_ascii=False, indent=2)[:2000])
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())


def activate_window(hwnd: int, *, lease=None) -> bool:
    return focus_window(hwnd, lease=lease)
