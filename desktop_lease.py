"""轻量桌面操作门控（A3 裁剪版）。

只做四件事，不写全局 Hook、不做按键账本、不建租约服务：
1. 每步前查 GAME 锁（Orb loopback；不可读按锁定处理）；
2. 核对目标 `hwnd` 归属与 PID+创建时间，且仍在前景；
3. 检测光标是否被用户移动、焦点是否丢失；
4. 异常立即 PAUSED 交还，绝不抢回焦点或连续注入。

授权由调用方显式传入，且要求 MULTISIM_DESKTOP_AUTHORIZED=1。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import math
import ntpath
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Iterable

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
kernel32.GetProcessTimes.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetPhysicalCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetPhysicalCursorPos.restype = wintypes.BOOL
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
kernel32.GetTickCount.argtypes = []
kernel32.GetTickCount.restype = wintypes.DWORD
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL


class LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LastInputInfo)]
user32.GetLastInputInfo.restype = wintypes.BOOL


def last_input_tick() -> int:
    info = LastInputInfo()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        raise LeaseDenied("last_input_unknown")
    return info.dwTime

ALLOWED_ACTIONS = frozenset({
    "focus", "show", "move", "click", "key", "type", "toggle_trigger", "run_simulation",
})
MAX_SEGMENT_S = 5.0
CURSOR_TOLERANCE_PX = 3


class LeaseDenied(RuntimeError):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
        self.paused_instance: dict[str, Any] | None = None


@dataclass
class TargetIdentity:
    pid: int
    create_time: float
    exe: str
    hwnd: int

    def matches(self, *, pid: int | None = None, hwnd: int | None = None) -> bool:
        return (
            (pid is None or pid == self.pid)
            and (hwnd is None or hwnd == self.hwnd)
            and self.pid > 0 and math.isfinite(self.create_time) and self.create_time > 0
            and process_create_time(self.pid) == self.create_time
            and is_window_owned_by(self.hwnd, self.pid)
        )


@dataclass
class LeaseState:
    phase: str = "PLAN_READY"  # PLAN_READY|GRANTED|EXECUTING_SHORT_STEP|PAUSED|RELEASED
    reason: str = ""
    detail: str = ""
    segments: int = 0
    foreground_held_s: float = 0.0
    longest_segment_s: float = 0.0


def process_create_time(pid: int) -> float:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return 0.0
    try:
        creation, exit_time, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_time),
                                        ctypes.byref(kernel_time), ctypes.byref(user_time)):
            return 0.0
        return ((creation.dwHighDateTime << 32) | creation.dwLowDateTime) / 10_000_000.0
    finally:
        kernel32.CloseHandle(handle)


def process_image(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        length = wintypes.DWORD(32768)
        value = ctypes.create_unicode_buffer(length.value)
        return value.value if kernel32.QueryFullProcessImageNameW(
            handle, 0, value, ctypes.byref(length)) else ""
    finally:
        kernel32.CloseHandle(handle)


def same_absolute_path(observed: str, expected: str) -> bool:
    if not isinstance(observed, str) or not ntpath.isabs(observed) or not ntpath.splitdrive(observed)[0]:
        return False
    return ntpath.normcase(ntpath.normpath(observed)) == ntpath.normcase(ntpath.normpath(expected))


def is_window_owned_by(hwnd: int, pid: int) -> bool:
    if pid <= 0 or not hwnd or not user32.IsWindow(hwnd):
        return False
    owner = ctypes.c_ulong()
    return bool(user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))) and owner.value == pid


def cursor_position() -> tuple[int, int]:
    """Sample in physical pixels regardless of the caller's thread DPI context."""
    set_dpi = getattr(user32, "SetThreadDpiAwarenessContext", None)
    prev = None
    if set_dpi:
        set_dpi.restype = ctypes.c_void_p
        set_dpi.argtypes = [ctypes.c_void_p]
        prev = set_dpi(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
    try:
        pt = wintypes.POINT()
        if not user32.GetPhysicalCursorPos(ctypes.byref(pt)):
            raise LeaseDenied("cursor_unknown")
        return int(pt.x), int(pt.y)
    finally:
        if set_dpi and prev:
            set_dpi(prev)


def cursor_near(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= CURSOR_TOLERANCE_PX


def foreground_window() -> int:
    return int(user32.GetForegroundWindow() or 0)


class LockAuthority:
    """只读外部互斥锁或原生全屏游戏状态；不申请租约、不建授权表。"""

    def __init__(self, base_url: str | None = None, timeout: float = 2.0):
        raw_url = base_url or os.environ.get("MULTISIM_LOCK_URL") or ""
        self.base_url = raw_url.rstrip("/")
        self.timeout = timeout

    def game_locked(self) -> bool | None:
        if not self.base_url:
            if os.environ.get("MULTISIM_STANDALONE_UNLOCKED") == "1":
                try:
                    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
                    state = ctypes.c_int(0)
                    if shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0:
                        # 3 == QUNS_RUNNING_D3D_FULL_SCREEN
                        return state.value == 3
                except Exception:
                    return None
                return False
            return None
        try:
            with urllib.request.urlopen(self.base_url + "/api/v25/cua/", timeout=self.timeout) as resp:
                data = json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return True if exc.code == 423 else None
        except (OSError, ValueError):
            return None
        locked = data.get("locked") if isinstance(data, dict) else None
        return locked if isinstance(locked, bool) else None


OrbAuthority = LockAuthority


class DesktopLease:
    def __init__(self, *, job_id: str, session_id: str, target: TargetIdentity,
                 authorized: bool = False, authority: OrbAuthority | None = None):
        self.job_id = job_id
        self.session_id = session_id
        self.target = target
        self.authorized = bool(authorized)
        self.authority = authority or OrbAuthority()
        self.state = LeaseState()
        self.granted_actions: frozenset[str] = frozenset()
        self._segment_started: float | None = None
        self._grant_deadline = 0.0
        self._last_cursor: tuple[int, int] | None = None
        self._last_input: int | None = None
        self._own_input_tick: int | None = None
        self._own_input_end: int | None = None
        self.injected_events = 0

    # --- 授权 -----------------------------------------------------------
    def request(self, actions: Iterable[str], *, seconds: float = 120.0) -> bool:
        wanted = frozenset(actions)
        if wanted - ALLOWED_ACTIONS:
            raise LeaseDenied("unknown_actions", ",".join(sorted(wanted - ALLOWED_ACTIONS)))
        if not math.isfinite(seconds) or not 0 < seconds <= 120:
            raise LeaseDenied("invalid_duration")
        deadline = time.monotonic() + seconds
        if not self.authorized:
            self.state.phase = "PLAN_READY"
            self.state.reason = "no_user_authorization"
            return False
        input_before = last_input_tick()
        if self.authority.game_locked() is not False:
            self.state.phase = "PLAN_READY"
            self.state.reason = "game_locked_or_unknown"
            return False
        if not self.target.matches():
            self.pause("target_changed")
            return False
        self._last_cursor = cursor_position()
        self._last_input = last_input_tick()
        self._own_input_tick = None
        self._own_input_end = None
        if self._last_input != input_before:
            self.pause("user_input")
            return False
        if time.monotonic() >= deadline:
            self.pause("lease_expired")
            return False
        self._grant_deadline = deadline
        self.granted_actions = wanted
        self.state.phase = "GRANTED"
        self.state.reason = self.state.detail = ""
        return True

    def require(self, *, allow_foreground_change: bool = False) -> None:
        if self.state.phase == "PAUSED":
            raise LeaseDenied(self.state.reason, self.state.detail)
        if self.state.phase == "RELEASED":
            raise LeaseDenied("released", self.state.reason)
        if self.state.phase not in {"GRANTED", "EXECUTING_SHORT_STEP"}:
            raise LeaseDenied("no_grant", self.state.reason)
        if self.authority.game_locked() is not False:
            self.pause("game_locked")
            raise LeaseDenied("game_locked")
        self._check_deadlines()
        if not self.target.matches():
            self.pause("target_changed")
            raise LeaseDenied("target_changed")
        fg = foreground_window()
        if fg != self.target.hwnd and not is_window_owned_by(fg, self.target.pid):
            reason = "human_focus_required" if allow_foreground_change else "foreground_lost"
            detail = f"fg:{fg}"
            self.pause(reason, detail)
            raise LeaseDenied(reason, detail)
        self.check_user_input()

    # --- 短段 -----------------------------------------------------------
    def begin_step(self, action: str) -> None:
        if action not in ALLOWED_ACTIONS:
            raise LeaseDenied("unknown_action", action)
        if action not in self.granted_actions:
            raise LeaseDenied("action_not_granted", action)
        self.require(allow_foreground_change=(action == "focus"))
        if self._segment_started is not None:
            raise LeaseDenied("segment_already_open")
        self._segment_started = time.monotonic()
        self.state.phase = "EXECUTING_SHORT_STEP"

    def end_step(self) -> None:
        if self._segment_started is None:
            return
        self._check_deadlines()
        self.check_user_input()
        self._close_segment()
        self.state.phase = "GRANTED"

    def _check_deadlines(self) -> None:
        now = time.monotonic()
        reason = None
        if now >= self._grant_deadline:
            reason = "lease_expired"
        elif self._segment_started is not None and now - self._segment_started >= MAX_SEGMENT_S:
            reason = "segment_expired"
        if reason:
            self.pause(reason)
            raise LeaseDenied(reason)

    def note_input_batch(self, tick: int, tick_end: int | None = None) -> None:
        """SendInput can update LastInputInfo on the following OS timer tick."""
        self._own_input_tick = int(tick)
        self._own_input_end = int(tick if tick_end is None else tick_end)

    def user_input_detected(self, *, cursor: tuple[int, int] | None = None) -> bool:
        """Yield for human input while allowing the lease's own SendInput tick."""
        try:
            tick = last_input_tick()
            point = cursor_position() if cursor is None else cursor
        except LeaseDenied as exc:
            self.pause(exc.reason, exc.detail)
            raise
        if self._own_input_tick is not None:
            start = self._own_input_tick
            end = start if self._own_input_end is None else self._own_input_end
            span = ((end - start) & 0xFFFFFFFF) + 32
            if ((tick - start) & 0xFFFFFFFF) <= span:
                self._last_input = tick
                self._own_input_tick = self._own_input_end = None
        return ((self._last_input is not None and tick != self._last_input)
                or (self._last_cursor is not None and not cursor_near(point, self._last_cursor)))

    def check_user_input(self, *, cursor_target: tuple[int, int] | None = None) -> tuple[int, int]:
        """Re-anchor the expected cursor after an intentional move, then check for takeover."""
        try:
            point = cursor_position()
            if cursor_target is not None:
                if not cursor_near(point, cursor_target):
                    raise LeaseDenied("user_input", "cursor moved away from the click target")
                self._last_cursor = point
            prev_input, prev_own, prev_cursor = self._last_input, self._own_input_tick, self._last_cursor
            if self.user_input_detected(cursor=point):
                raise LeaseDenied(
                    "user_input",
                    f"tick:{prev_input}->{last_input_tick()} own:{prev_own} cursor:{prev_cursor}->{point}",
                )
        except LeaseDenied as exc:
            self.pause(exc.reason, exc.detail)
            raise
        return point

    def pause(self, reason: str, detail: str = "") -> None:
        self._close_segment()
        if self.state.phase != "PAUSED":
            self.state.phase = "PAUSED"
            self.state.reason, self.state.detail = reason, detail
        elif self.state.reason == reason and not self.state.detail:
            self.state.detail = detail

    def release(self, reason: str = "done") -> dict[str, Any]:
        self._close_segment()
        self.state.phase = "RELEASED"
        self.state.reason = reason
        self.state.detail = ""
        return {"phase": self.state.phase, "reason": reason}

    def _close_segment(self) -> None:
        if self._segment_started is not None:
            elapsed = time.monotonic() - self._segment_started
            self._segment_started = None
            self.state.segments += 1
            self.state.foreground_held_s += elapsed
            self.state.longest_segment_s = max(self.state.longest_segment_s, elapsed)

    def summary(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "session_id": self.session_id,
            "phase": self.state.phase,
            "reason": self.state.reason,
            "detail": self.state.detail,
            "segments": self.state.segments,
            "foreground_held_s": round(self.state.foreground_held_s, 2),
            "longest_segment_s": round(self.state.longest_segment_s, 2),
            "injected_events": self.injected_events,
        }
