"""Phase 2 全量回归（A2/A3 版）：单实例顺序复用 + 真实读回 + 唯一验收器。

相对旧脚本的硬性变化：
- 只接受精确 8 个预期工程；缺点/多点/旧 run 直接失败；
- 无 DesktopLease 不启动、不 show、不点击、不按键；
- 每点显式 mode（common_zero / separated），Single 进入运行路径；
- 时基/A/B 档位/Y/触发模式全部精确读回，字符串包含不再算通过；
- 像素覆盖率与色彩跨度必须来自同一最终帧；
- 失败/部分成功/跳过一律非零退出；总墙钟用单调时钟。

用法:
    python p2_regression.py --projects <dir> --out <json> --shots <dir> --job-id <id>
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import desktop_lease as DL  # noqa: E402
import instrument_probe as P  # noqa: E402
import instrument_set as S  # noqa: E402
import p2_accept as A  # noqa: E402
import scope_plan as SP  # noqa: E402
import win32_window_helper as W  # noqa: E402

def _default_multisim_exe() -> str:
    env_exe = os.environ.get("MULTISIM_EXE")
    if env_exe:
        return env_exe
    pf86 = os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    for ver in ("14.3", "14.2", "14.1", "14.0"):
        cand = Path(pf86) / "National Instruments" / f"Circuit Design Suite {ver}" / "multisim.exe"
        if cand.is_file():
            return str(cand)
    return str(Path(pf86) / "National Instruments" / "Circuit Design Suite 14.3" / "multisim.exe")


MULTISIM = _default_multisim_exe()
MEAS = Path(os.environ.get("MULTISIM_MEAS_JSON") or "./measurements.json")
KIT = Path(__file__).resolve().parent


def case_id(ms14: Path) -> str:
    import re

    m = re.match(r"circuit([12])_RC_\w+_(\d+)Hz", Path(ms14).stem)
    return f"c{m.group(1)}_{m.group(2)}Hz" if m else Path(ms14).stem


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _b_vpp_table(strict: bool = True) -> dict[str, float]:
    """从真实测量表读取各点检测电压（Vpp）；缺项直接报错，不回落固定值。"""
    try:
        rows = json.loads(MEAS.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        if strict:
            raise RuntimeError(f"测量表不可读: {MEAS}: {exc}") from exc
        return {}
    table: dict[str, float] = {}
    for r in rows:
        cid = str(r.get("circuit") or "")
        freq = int(float(r.get("freq_Hz", 0) or 0))
        vpp_b = r.get("vpp_sense_mV")
        if cid and freq and vpp_b:
            table[f"{cid}_{freq}Hz"] = float(vpp_b) / 1000.0
    missing = [c for c in A.CASES if c not in table]
    if strict and missing:
        raise RuntimeError("测量表缺少 B 通道幅度（禁止回落默认值）: " + ", ".join(missing))
    return table


def _vpp_a(case: str) -> float:
    """A 通道源幅度：课程母版 V1 为 10 Vpp（在报告冻结字段中记录）。"""
    _ = case
    return 10.0


def _readback(panel: int, plan: dict) -> dict:
    raw = S.read_scales(panel)
    trig = S.read_trigger(panel)
    y = S.read_y_positions(panel)
    return {
        "timebase": raw.get("timebase") or "",
        "ch_a": raw.get("ch_a") or "",
        "ch_b": raw.get("ch_b") or "",
        "y_a": y.get("ch_a") or "",
        "y_b": y.get("ch_b") or "",
        "trigger": trig.get("trigger") or "",
        "single": bool(trig.get("single")),
        "trigger_source": trig.get("source") or "",
    }


def _one_attempt(ms14: Path, shots: Path, plan: dict, *, seconds: float, max_wait: float,
                 panel: int, frame: int, lease) -> dict:
    from PIL import Image

    attempt: dict = {"ok": False, "reason": "", "steps": []}

    # 0) X-Y 残留 → 回 Y/T
    if "时间" not in S.read_readout(panel):
        if not S.click_button(panel, 10024, lease=lease):
            attempt["reason"] = "yt_restore_failed"
            return attempt
        time.sleep(0.5)
        attempt["steps"].append("yt_restored")

    cfg = S.configure_scales(panel, {
        "timebase": plan["timebase_text"].replace("/Div", "").strip(),
        "ch_a": plan["ch_a_text"].replace("/Div", "").strip(),
        "ch_b": plan["ch_b_text"].replace("/Div", "").strip(),
    }, lease=lease)
    attempt["steps"].append({"configure": cfg.get("ok")})
    ypos = S.set_y_positions(panel, plan["ch_a_y_pos"], plan["ch_b_y_pos"], lease=lease)
    attempt["steps"].append({"y": ypos.get("ok")})
    single = S.set_single_trigger(panel, lease=lease)
    attempt["steps"].append({"single": single.get("ok")})
    if not (cfg.get("ok") and ypos.get("ok") and single.get("ok")):
        attempt["reason"] = "configure_failed"
        attempt["configure"] = cfg
        attempt["y"] = ypos
        attempt["single"] = single
        return attempt

    # 1) 运行并等待满屏（有界轮询 + 最多一次重新采集）
    W.post_key(frame, 0x74, lease=lease)  # F5
    shot = shots / f"p2_{ms14.stem}.png"
    coverage = {"coverage": 0.0, "clipped": False}
    wait_start = time.monotonic()
    retried = False
    while True:
        if time.monotonic() - wait_start > max_wait:
            if not retried:
                retried = True
                time.sleep(1.0)
                W.post_key(frame, 0x74, lease=lease)
                wait_start = time.monotonic()
                continue
            attempt["reason"] = "coverage_timeout"
            return attempt
        time.sleep(0.5)
        lease.require()
        W.capture_window(panel, shot)
        coverage = P.horizontal_coverage(Image.open(shot))
        if coverage["coverage"] >= A.MIN_COVERAGE:
            break

    time.sleep(0.4)
    lease.require()
    W.capture_window(panel, shot)  # 最终帧与后续所有指标同源
    final_cover = P.horizontal_coverage(Image.open(shot))
    metrics = P.measure_spans(Image.open(shot))
    readback = _readback(panel, plan)

    red = (metrics.get("ch_a_red") or {}).get("ratio", 0.0)
    blue = (metrics.get("ch_b_blue") or {}).get("ratio", 0.0)
    attempt.update({
        "readback": readback,
        "pixel": {
            "coverage": final_cover["coverage"],
            "clipped": bool(final_cover.get("clipped")),
            "red_ratio": red, "blue_ratio": blue,
            "red_px": metrics.get("red_pixels", 0),
            "blue_px": metrics.get("blue_pixels", 0),
        },
        "shot": str(shot),
        "sha256": _sha256(shot),
        "elapsed_s": round(time.monotonic() - wait_start, 2),
    })
    attempt["ok"] = True
    return attempt


def run_point(ms14: Path, shots: Path, *, plan: dict, panel: int, frame: int, lease,
              seconds: float = 4.0, max_wait: float = 12.0) -> dict:
    """单点：在已授权、已绑定的实例内设置→运行→同帧判定。"""
    attempts = []
    final = None
    for index in range(1, 3):
        attempt = _one_attempt(ms14, shots, plan, seconds=seconds, max_wait=max_wait,
                               panel=panel, frame=frame, lease=lease)
        if lease.state.phase == "PAUSED":
            raise DL.LeaseDenied(lease.state.reason, lease.state.detail)
        attempt["attempt"] = index
        attempts.append(attempt)
        final = attempt
        if attempt.get("ok"):
            break
        if lease.user_input_detected():
            lease.pause("user_input")
            break
    row = {
        "case": case_id(ms14),
        "run_id": None,  # 由 run_round 统一回填
        "ok": bool(final and final.get("ok")),
        "mode": plan.get("mode"),
        "plan": {k: plan.get(k) for k in ("mode", "timebase_text", "ch_a_text", "ch_b_text",
                                          "ch_a_divs", "ch_b_divs", "ch_a_y_pos", "ch_b_y_pos")},
        "config": {
            "timebase": plan.get("timebase_text"),
            "ch_a": plan.get("ch_a_text"),
            "ch_b": plan.get("ch_b_text"),
            "y_a": plan.get("ch_a_y_pos"),
            "y_b": plan.get("ch_b_y_pos"),
        },
        "readback": (final or {}).get("readback") or {},
        "pixel": (final or {}).get("pixel") or {},
        "sample": {},
        "evidence": {"shot": (final or {}).get("shot", ""), "sha256": (final or {}).get("sha256", "")},
        "attempts": attempts,
        "final_attempt": len(attempts),
        "elapsed_s": round(sum(float(a.get("elapsed_s") or 0) for a in attempts), 1),
        "reason": "" if (final and final.get("ok")) else (final or {}).get("reason", "failed"),
    }
    if final and final.get("ok"):
        acc = S.acceptance_v2(panel, {
            "timebase": plan["timebase_text"].replace("/Div", "").strip(),
            "ch_a": plan["ch_a_text"].replace("/Div", "").strip(),
            "ch_b": plan["ch_b_text"].replace("/Div", "").strip(),
        }, shot=Path(final["shot"]), polls=6, lease=lease)
        lease.require()
        row["sample"] = {
            "valid": bool(acc.get("pass")),
            "ch_a_peak": acc.get("ch_a_peak"),
            "ch_b_peak": acc.get("ch_b_peak"),
            "samples": acc.get("samples"),
        }
    return row


def _discover(project_dir: Path) -> list[Path]:
    return A.expected_case_paths(project_dir)


def _launch_and_bind(ms14: Path, job_id: str, session_id: str, *, timeout: float = 150.0,
                     wait_focus_s: float = 0.0):
    """启动本任务自有实例 → 绑定租约 → 清已知数据库弹窗 → 等设计载入。"""
    authority = DL.OrbAuthority()
    if os.environ.get("MULTISIM_DESKTOP_AUTHORIZED") != "1" or authority.game_locked() is not False:
        raise DL.LeaseDenied("authorization_required")
    existing = [w for w in W.list_windows(visible_only=True) if w["cls"] == "Multisim14.3"]
    if existing:
        raise RuntimeError(f"已有 Multisim 实例在运行（pid={existing[0]['pid']}），拒绝并行启动")
    pid = W.launch_detached(MULTISIM, [str(ms14)])
    create_time = DL.process_create_time(pid)
    # 先等主框架出现（只读，不点击），再请求租约
    frame = None
    deadline = time.time() + 30.0
    while time.time() < deadline:
        for w in W.list_windows(pid, visible_only=True):
            if w["cls"] == "Multisim14.3":
                frame = w["hwnd"]
                break
        if frame:
            break
        time.sleep(0.5)
    if not frame:
        W.terminate_owned(pid, create_time)
        raise RuntimeError("主框架未出现（30s）")
    target = DL.TargetIdentity(pid=pid, create_time=create_time, exe=MULTISIM, hwnd=frame)
    lease = DL.DesktopLease(job_id=job_id, session_id=session_id, target=target,
                            authorized=os.environ.get("MULTISIM_DESKTOP_AUTHORIZED") == "1",
                            authority=authority)
    try:
        if not DL.same_absolute_path(DL.process_image(pid), MULTISIM):
            raise DL.LeaseDenied("executable_mismatch")
        if wait_focus_s > 0:
            focus_deadline = time.monotonic() + wait_focus_s
            focused = False
            while time.monotonic() < focus_deadline:
                if authority.game_locked() is not False:
                    raise DL.LeaseDenied("game_locked")
                if (DL.is_window_owned_by(DL.foreground_window(), pid)
                        and ((DL.kernel32.GetTickCount() - DL.last_input_tick()) & 0xFFFFFFFF) >= 1500):
                    focused = True
                    break
                time.sleep(0.25)
            if not focused:
                raise DL.LeaseDenied("human_focus_required", f"fg:{DL.foreground_window()}")
        if not lease.request({"show", "focus", "click", "key", "move", "run_simulation"}):
            raise DL.LeaseDenied(lease.state.reason or "authorization_required")
        W.dismiss_database_modal(pid, timeout=12.0, lease=lease)
        frame = W.wait_for_design(pid, timeout=timeout, lease=lease)
    except DL.LeaseDenied as exc:
        reason = lease.state.reason if lease.state.phase == "PAUSED" else exc.reason
        lease.pause(reason)
        if lease.granted_actions and target.matches():
            exc.paused_instance = {
                "process": {"pid": pid, "create_time": create_time, "hwnd": target.hwnd, "exe": MULTISIM},
                "lease": lease.summary(),
                "binding_evidence": {"pid_creation_and_window_owner": "VERIFIED",
                                     "executable_and_active_project_path": "RECHECK_ON_RESUME"},
            }
        raise
    except Exception:
        lease.release("launch_failed")
        W.terminate_owned(pid, create_time)
        raise
    return lease, frame, pid, create_time


def wait_for_document(pid: int, title: str, lease, *, timeout: float = 90.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        lease.require()
        if lease.user_input_detected():
            lease.pause("user_input")
            raise DL.LeaseDenied("user_input")
        if W.find_window(pid, title):
            return True
        time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
    return False


def _stop_simulation(frame: int, lease) -> bool:
    """Click the Stop icon on Multisim's Simulation toolbar while active tab owns simulation."""
    import win32gui
    import instrument_configure as C

    found: list[int] = []

    def _cb(h, _):
        if (win32gui.IsWindowVisible(h)
                and win32gui.GetWindowText(h) == "Simulation"
                and win32gui.GetClassName(h).startswith("BCGToolBar")):
            found.append(h)
        return True

    win32gui.EnumChildWindows(frame, _cb, None)
    if not found:
        return False
    toolbar = found[0]
    lease.begin_step("click")
    try:
        with W.per_monitor_dpi():
            l, t, r, b = win32gui.GetWindowRect(toolbar)
            cx = l + int(round(60 * W.window_scale(frame)))
            cy = (t + b) // 2
            if C.point_belongs_to(toolbar, cx, cy) and C.user32.SetCursorPos(int(cx), int(cy)):
                point = lease.check_user_input(cursor_target=(cx, cy))
                if C.point_belongs_to(toolbar, *point):
                    C.send_keys([C.mouse_input(2), C.mouse_input(4)], lease=lease)
                    lease.injected_events += 1
                    return True
        return False
    finally:
        lease.end_step()


def run_round(project_dir: Path, out: Path, shots: Path, *, mode: str, seconds: float,
              job_id: str, session_id: str, wait_focus_s: float = 0.0) -> dict:
    files = _discover(project_dir)
    vpp_b = _b_vpp_table(strict=True)
    shots.mkdir(parents=True, exist_ok=True)
    run_id = f"p2-{time.strftime('%Y%m%d-%H%M%S')}-{job_id}"
    started = time.perf_counter()

    lease, frame, pid, create_time = _launch_and_bind(files[0], job_id, session_id,
                                                      wait_focus_s=wait_focus_s)
    rows: list[dict] = []
    handoff = None
    known_panels: set[int] = set()
    prev_panel: int | None = None

    def _scope_hwnds(target_pid: int) -> list[int]:
        return [
            w["hwnd"] for w in W.list_windows(target_pid, visible_only=False)
            if w["cls"] == "#32770" and "示波器" in w["title"] and "XSC" in w["title"].upper()
        ]

    try:
        for index, ms14 in enumerate(files):
            if lease.state.phase in {"PAUSED", "REVOKED"}:
                handoff = {"reason": lease.state.reason, "at_case": ms14.stem}
                break
            if index > 0 and (lease._grant_deadline - time.monotonic()) < 60.0:
                if not lease.request(lease.granted_actions):
                    raise DL.LeaseDenied(lease.state.reason or "lease_expired")
            panel = None
            if index > 0:
                known_panels.update(_scope_hwnds(pid))
                if prev_panel:
                    try:
                        import win32con
                        import win32gui
                        win32gui.ShowWindow(prev_panel, win32con.SW_HIDE)
                    except Exception:
                        pass
                # 单实例转发打开下一文档；只等待标题变化，不按进程名杀
                W.launch_detached(MULTISIM, [str(ms14)])
                if not wait_for_document(pid, ms14.stem, lease):
                    rows.append({"case": case_id(ms14), "ok": False, "run_id": run_id,
                                 "reason": "document_open_timeout", "attempts": [], "mode": mode})
                    continue
                time.sleep(1.0)
                lease.require()
                panel_deadline = time.monotonic() + 5.0
                while time.monotonic() < panel_deadline:
                    lease.require()
                    new_panels = [h for h in _scope_hwnds(pid) if h not in known_panels]
                    if new_panels:
                        panel = new_panels[0]
                        break
                    time.sleep(min(0.25, max(0.0, panel_deadline - time.monotonic())))
            else:
                panel = P.find_instrument(pid, "XSC")
            plan = SP.plan_for(int(A.CASES[index].split("_")[1][:-2]), _vpp_a(A.CASES[index]),
                               vpp_b[A.CASES[index]], mode=mode)
            if not panel:
                rows.append({"case": case_id(ms14), "ok": False, "run_id": run_id,
                             "reason": "no_scope_panel", "attempts": [], "mode": mode})
                continue
            known_panels.add(panel)
            prev_panel = panel
            W.show_window(panel, lease=lease)
            import instrument_configure as C
            if not C.focus_window(panel, lease=lease):
                raise DL.LeaseDenied("human_focus_required", "请点击已打开的示波器面板")
            row = run_point(ms14, shots, plan=plan, panel=panel, frame=frame, lease=lease,
                            seconds=seconds)
            row["run_id"] = run_id
            rows.append(row)
            if lease.state.phase == "GRANTED":
                _stop_simulation(frame, lease)
                time.sleep(0.8)
            if lease.user_input_detected():
                lease.pause("user_input")
                handoff = {"reason": "user_input", "at_case": ms14.stem}
                break
    except DL.LeaseDenied as exc:
        lease.pause(exc.reason)
        handoff = {"reason": exc.reason, "detail": exc.detail, "at_case": ms14.stem}
    finally:
        if lease.state.phase != "PAUSED":
            lease.release("run_finished")

    total_s = round(time.perf_counter() - started, 1)
    run = {
        "rule_version": A.RULE_VERSION,
        "run_id": run_id,
        "clock": "monotonic",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "total_s": total_s,
        "source": {
            "source_head": _git_head(KIT),
            "p2_head": _git_head(KIT),
            "installed_module": _installed_path(),
            "measurements": {"path": str(MEAS), "sha256": _sha256(MEAS) if MEAS.is_file() else ""},
        },
        "mode": mode,
        "rows": rows,
        "handoff": handoff,
        "lease": lease.summary(),
        "process": {"pid": pid, "create_time": create_time},
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    return run


def _git_head(cwd: Path) -> str:
    import subprocess
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True,
                              text=True, encoding="utf-8", timeout=20).stdout.strip()
    except Exception:
        return ""


def _installed_path() -> str:
    try:
        import multisim_mcp
        return str(getattr(multisim_mcp, "__file__", ""))
    except Exception:
        return ""


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--projects", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--shots", required=True)
    ap.add_argument("--mode", default="separated", choices=["separated", "common_zero"])
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--job-id", default=f"p2job-{int(time.time())}")
    ap.add_argument("--session-id", default="dsh")
    ap.add_argument("--wait-focus-s", type=float, default=0.0)
    args = ap.parse_args()

    try:
        run = run_round(Path(args.projects), Path(args.out), Path(args.shots), mode=args.mode,
                        seconds=args.seconds, job_id=args.job_id, session_id=args.session_id,
                        wait_focus_s=args.wait_focus_s)
    except DL.LeaseDenied as exc:
        payload = {"ok": False, "status": "HANDOFF_NEEDED", "schema": "P2_RUN.v1",
                   "reason": exc.reason, "detail": exc.detail,
                   "action": "human_required",
                   "message": "未获得用户桌面授权，未执行任何 GUI 注入"}
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False))
        return 3
    except Exception as exc:  # noqa: BLE001
        payload = {"ok": False, "status": "FAILED", "schema": "P2_RUN.v1",
                   "error": f"{type(exc).__name__}: {exc}"[:300]}
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False))
        return 1

    verdict = A.validate_run(run)
    run["verdict"] = verdict
    Path(args.out).write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": verdict["ok"], "passed": verdict["passed"],
                      "problems": verdict["problems"][:8], "total_s": run["total_s"]},
                     ensure_ascii=False))
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
