"""A2/A3 离线验收：8 点验收器 + 桌面租约/输入账本。

运行：python tests/test_p2_acceptance.py
不启动 Multisim、不注入真实输入。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import p2_accept as A  # noqa: E402
import desktop_lease as DL  # noqa: E402
import instrument_configure as C  # noqa: E402
import win32_window_helper as W  # noqa: E402

RESULTS: list[dict] = []
TMP = Path(tempfile.mkdtemp(prefix="p2-acc-"))
SHOTS = TMP / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)


def check(case: str, name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append({"case": case, "name": name, "ok": bool(cond), "detail": str(detail)[:300]})
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond else f" [{detail}]"))


def case(name):
    def deco(fn):
        def wrapped():
            print(f"\n[{name}]")
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                RESULTS.append({"case": name, "name": "exception", "ok": False,
                                "detail": f"{type(exc).__name__}: {exc}"})
                traceback.print_exc()

        return wrapped

    return deco


def make_png(name: str, color=(255, 0, 0)) -> Path:
    from PIL import Image

    path = SHOTS / name
    Image.new("RGB", (598, 441), color).save(path)
    return path


def good_run() -> dict:
    run_id = "p2-test-run"
    rows = []
    for idx, case_id in enumerate(A.CASES):
        shot = make_png(f"{case_id}.png")
        freq = int(case_id.split("_")[1][:-2])
        rows.append({
            "case": case_id,
            "run_id": run_id,
            "ok": True,
            "mode": "separated",
            "plan": {
                "mode": "separated",
                "timebase_text": f"{A.parse_scale('500 us/Div')[0]:g}/Div",
                "ch_a_text": "2 V/Div", "ch_b_text": "50 mV/Div",
                "ch_a_divs": 2.0, "ch_b_divs": 2.0,
                "ch_a_y_pos": 1.4, "ch_b_y_pos": -1.4,
            },
            "config": {"timebase": "500 us/Div", "ch_a": "2 V/Div", "ch_b": "50 mV/Div",
                       "y_a": 1.4, "y_b": -1.4},
            "readback": {"timebase": "500 us/Div", "ch_a": "2 V/Div", "ch_b": "50 mV/Div",
                         "y_a": "1.4", "y_b": "-1.4", "trigger": "Single", "single": True},
            "pixel": {"coverage": 0.95, "clipped": False, "red_ratio": 0.30,
                      "blue_ratio": 0.30, "red_px": 520, "blue_px": 410},
            "sample": {"valid": True, "ch_a_peak": 5.0, "ch_b_peak": 0.07, "samples": 6},
            "evidence": {"shot": str(shot), "sha256": hashlib.sha256(shot.read_bytes()).hexdigest()},
            "attempts": [{"attempt": 1, "ok": True}],
            "final_attempt": 1,
            "elapsed_s": 30.0 + idx,
        })
    return {
        "rule_version": A.RULE_VERSION,
        "run_id": run_id,
        "clock": "monotonic",
        "started_at": "2026-12-02T04:00:00",
        "total_s": 320.0,
        "source": {"source_head": "deadbeef", "p2_head": "cafebabe"},
        "mode": "separated",
        "rows": rows,
    }


@case("验收器正向")
def test_good():
    verdict = A.validate_run(good_run())
    check("A2", "完整 8 点整轮通过", verdict["ok"], verdict["problems"])
    check("A2", "8/8 且 <=480s", verdict["passed"] == 8 and verdict["within_budget"], verdict)


@case("验收器负例")
def test_negative():
    base = good_run()

    r = copy.deepcopy(base); r["rows"].pop()
    v = A.validate_run(r)
    check("A2", "缺点被拦截", not v["ok"] and any("case_count" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][1] = copy.deepcopy(r["rows"][0])
    v = A.validate_run(r)
    check("A2", "重复点被拦截", not v["ok"] and "duplicate_cases" in v["problems"], v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["run_id"] = "other-run"
    v = A.validate_run(r)
    check("A2", "跨 run 拼接被拦截", not v["ok"] and any("cross_run" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["skipped"] = True; r["rows"][0]["ok"] = False
    v = A.validate_run(r)
    check("A2", "skip 被拦截", not v["ok"] and any("skipped" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["readback"]["ch_a"] = "1.4 V/Div"
    v = A.validate_run(r)
    check("A2", "'.4' != '1.4' 被拦截", not v["ok"] and any("readback_mismatch" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["readback"]["y_a"] = "0"
    v = A.validate_run(r)
    check("A2", "Y 位移错读被拦截", not v["ok"] and any("y_mismatch" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["pixel"]["coverage"] = 0.60
    v = A.validate_run(r)
    check("A2", "覆盖率不足被拦截", not v["ok"] and any("coverage_low" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["pixel"]["red_ratio"] = 0.50
    v = A.validate_run(r)
    check("A2", "跨度越界被拦截", not v["ok"] and any("span_out_of_band" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["pixel"]["clipped"] = True
    v = A.validate_run(r)
    check("A2", "削顶被拦截", not v["ok"] and any("clipped" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["attempts"][0]["ok"] = False
    v = A.validate_run(r)
    check("A2", "最终 attempt 失败被拦截", not v["ok"] and any("final_attempt" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["evidence"]["sha256"] = "0" * 64
    v = A.validate_run(r)
    check("A2", "截图哈希不符被拦截", not v["ok"] and any("shot_hash" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rows"][0]["sample"]["valid"] = False
    v = A.validate_run(r)
    check("A2", "无效采样被拦截", not v["ok"] and any("invalid_sample" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["total_s"] = 500.0
    v = A.validate_run(r)
    check("A2", "超 480s 被拦截", not v["ok"] and any("total_over_budget" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["rule_version"] = "OLD"
    v = A.validate_run(r)
    check("A2", "规则版本不符被拦截", not v["ok"] and any("rule_version" in p for p in v["problems"]), v["problems"])

    r = copy.deepcopy(base); r["source"].pop("source_head")
    v = A.validate_run(r)
    check("A2", "缺源码版本被拦截", not v["ok"] and any("source_head" in p for p in v["problems"]), v["problems"])


@case("预期工程集合")
def test_expected_paths():
    projects = TMP / "projects"
    projects.mkdir(exist_ok=True)
    for case_id in A.CASES:
        (projects / f"circuit{case_id[1]}_RC_x_{case_id.split('_')[1]}.ms14").write_bytes(b"x")
    paths = A.expected_case_paths(projects)
    check("A2", "按冻结顺序返回 8 个", len(paths) == 8 and paths[0].name.startswith("circuit1"), paths)

    (projects / "circuit1_RC_extra_123Hz.ms14").write_bytes(b"x")
    try:
        A.expected_case_paths(projects)
        check("A2", "非预期工程被拒绝", False)
    except ValueError:
        check("A2", "非预期工程被拒绝", True)

    (projects / "circuit1_RC_extra_123Hz.ms14").unlink()
    (projects / "circuit2_RC_x_500Hz.ms14").unlink()
    try:
        A.expected_case_paths(projects)
        check("A2", "缺少工程被拒绝", False)
    except FileNotFoundError:
        check("A2", "缺少工程被拒绝", True)


@case("桌面门控（轻量）")
def test_lease():
    class FakeAuth:
        def __init__(self, locked=False):
            self.locked = locked

        def game_locked(self):
            return self.locked

    target = DL.TargetIdentity(pid=os.getpid(), create_time=DL.process_create_time(os.getpid()),
                               exe="", hwnd=0)
    target.matches = lambda **kw: True  # type: ignore[method-assign]
    orig_fg = DL.foreground_window
    orig_cursor = DL.cursor_position
    DL.foreground_window = lambda: target.hwnd
    DL.cursor_position = lambda: (0, 0)
    try:
        lease = DL.DesktopLease(job_id="job1", session_id="s1", target=target,
                                authorized=True, authority=FakeAuth())
        check("A3", "显式授权后 GRANTED", lease.request({"focus", "click"}) and lease.state.phase == "GRANTED",
              lease.summary())
        lease.begin_step("focus")
        check("A3", "短段执行中", lease.state.phase == "EXECUTING_SHORT_STEP", lease.state.phase)
        lease.end_step()
        check("A3", "短段结束回到 GRANTED", lease.state.phase == "GRANTED", lease.state.phase)
        try:
            lease.begin_step("run_simulation")
            check("A3", "未声明动作被拒", False)
        except DL.LeaseDenied as exc:
            check("A3", "未声明动作被拒", exc.reason == "action_not_granted", exc.reason)

        # Verify click_at checks foreground before calling SetCursorPos
        import win32gui as _w32
        orig_w32_fg = _w32.GetForegroundWindow
        orig_set_cursor = C.user32.SetCursorPos
        cursor_called = []
        target.hwnd = 111
        _w32.GetForegroundWindow = lambda: 999999
        C.user32.SetCursorPos = lambda x, y: cursor_called.append((x, y)) or True
        try:
            try:
                C.click_at(10, 10, expect_foreground=111, expect_window=111, lease=lease)
                check("A3", "click_at 前景丢失不移动光标", False)
            except DL.LeaseDenied as exc:
                check("A3", "click_at 前景丢失不移动光标",
                      exc.reason == "scope_foreground_lost" and not cursor_called,
                      (exc.reason, cursor_called))
        finally:
            target.hwnd = 0
            _w32.GetForegroundWindow = orig_w32_fg
            C.user32.SetCursorPos = orig_set_cursor
            lease.state.phase = "GRANTED"
            lease.state.reason = ""

        unauthorized = DL.DesktopLease(job_id="j", session_id="s", target=target,
                                       authorized=False, authority=FakeAuth())
        check("A3", "无用户授权零放行", unauthorized.request({"focus"}) is False, unauthorized.state.phase)
        locked = DL.DesktopLease(job_id="j", session_id="s", target=target,
                                 authorized=True, authority=FakeAuth(locked=True))
        check("A3", "GAME 锁零放行", locked.request({"focus"}) is False, locked.state.phase)

        target.matches = lambda **kw: False  # type: ignore[method-assign]
        try:
            lease.begin_step("focus")
            check("A3", "目标变化即暂停", False)
        except DL.LeaseDenied as exc:
            check("A3", "目标变化即暂停", lease.state.phase == "PAUSED", lease.summary())
    finally:
        DL.foreground_window = orig_fg
        DL.cursor_position = orig_cursor


@case("无租约零注入")
def test_no_lease():
    import instrument_probe as P

    original = P.find_instrument
    P.find_instrument = lambda pid, name: 12345
    try:
        out = C.configure(999, {"timebase": "500 us"}, allow_input=True)
        check("A3", "allow_input 不能制造授权", out.get("reason") == "input_not_allowed", out)
    finally:
        P.find_instrument = original

    try:
        W.show_window(1)
        check("A3", "show_window 无租约被拒", False)
    except DL.LeaseDenied:
        check("A3", "show_window 无租约被拒", True)
    try:
        W.post_key(1, 0x74)
        check("A3", "post_key 无租约被拒", False)
    except DL.LeaseDenied:
        check("A3", "post_key 无租约被拒", True)
    try:
        W.terminate_image()
        check("A3", "按进程名全杀被禁用", False)
    except RuntimeError:
        check("A3", "按进程名全杀被禁用", True)
    try:
        W.capture_window(0, TMP / "x.png")
        check("A3", "无效窗口截图失败", False)
    except Exception as exc:  # noqa: BLE001
        check("A3", "无效窗口截图失败", True, type(exc).__name__)


def main() -> int:
    for fn in (test_good, test_negative, test_expected_paths, test_lease, test_no_lease):
        fn()
    failed = [r for r in RESULTS if not r["ok"]]
    print(f"\n=== A2/A3 汇总: {len(RESULTS)} 项, PASS {len(RESULTS) - len(failed)}, FAIL {len(failed)} ===")
    report = Path(os.environ.get("P2_TEST_REPORT") or (TMP / "p2_acceptance_report.json"))
    report.write_text(json.dumps({"total": len(RESULTS), "failed": len(failed), "results": RESULTS},
                                 ensure_ascii=False, indent=2), encoding="utf-8")
    print("report:", report)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
