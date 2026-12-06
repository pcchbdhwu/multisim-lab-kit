"""A-P0 最小真实单点探针：一个工程、一个频点、精确读回 + Single + 同帧截图。

需用户显式授权（本会话已授权）：
    set MULTISIM_DESKTOP_AUTHORIZED=1
    set MULTISIM_STANDALONE_UNLOCKED=1
运行：
    python p2_probe.py --project <ms14> --out <json> --shots <dir> [--mode separated]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import instrument_configure as C  # noqa: E402
import instrument_probe as P  # noqa: E402
import p2_accept as A  # noqa: E402
import p2_regression as R  # noqa: E402
import scope_plan as SP  # noqa: E402
import win32_window_helper as W  # noqa: E402
import desktop_lease as DL  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--shots")
    ap.add_argument("--prepare-only", action="store_true", help="open only the given project and save identity; no desktop input or simulation")
    ap.add_argument("--mode", default="separated", choices=["separated", "common_zero"])
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--resume", type=Path, help="previous PAUSED single-point receipt")
    ap.add_argument("--authorize-resume-seconds", type=int, help="fresh explicit resume grant, 1–120 seconds")
    ap.add_argument("--confirm-project-binding", metavar="RECEIPT_SHA256:FRAME:CLIENT:DOC",
                    help="one-time user confirmation of the prepared project's active MDI document")
    args = ap.parse_args()
    if args.confirm_project_binding is not None and not args.resume:
        ap.error("--confirm-project-binding requires --resume")
    if args.prepare_only and (args.resume or args.authorize_resume_seconds is not None):
        ap.error("--prepare-only is a separate operation from --resume")
    if not args.prepare_only and not args.shots:
        ap.error("--shots is required for measurement")
    if bool(args.resume) != (args.authorize_resume_seconds is not None):
        ap.error("supply --resume and --authorize-resume-seconds together")
    if args.resume and args.resume.resolve() == Path(args.out).resolve():
        ap.error("use a separate output file to preserve the paused receipt")

    project = Path(args.project)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    case = R.case_id(project)
    if args.prepare_only:
        import p2_resume
        # Reserve the receipt before opening anything. Never replace an existing receipt.
        try:
            with out.open("x", encoding="utf-8") as dest:
                try:
                    if case not in A.CASES:
                        raise DL.LeaseDenied("invalid_case")
                    payload = p2_resume.prepare(project, case=case, mode=args.mode, expected_exe=R.MULTISIM)
                except Exception as exc:
                    payload = {"status": "HANDOFF_NEEDED", "reason": getattr(exc, "reason", type(exc).__name__),
                               "detail": str(exc)[:300], "lease": {"phase": "NOT_REQUESTED"}}
                json.dump(payload, dest, ensure_ascii=False, indent=2)
        except FileExistsError:
            print("prepare_receipt_already_exists", file=sys.stderr)
            return 3
        print(json.dumps(payload, ensure_ascii=False))
        return 0 if payload["status"] == "PREPARED_NO_INPUT" else 3
    shots = Path(args.shots)
    shots.mkdir(parents=True, exist_ok=True)
    if case not in A.CASES:
        payload = {"ok": False, "status": "INVALID_CASE", "case": case}
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False))
        return 2

    run_id = f"p2-single-{time.strftime('%Y%m%d-%H%M%S')}"

    started = time.perf_counter()
    try:
        if args.resume:
            import p2_resume
            receipt_bytes = args.resume.read_bytes()
            prior = json.loads(receipt_bytes.decode("utf-8-sig"))
            lease, frame, pid, create_time = p2_resume.rebind(
                prior, project=project, case=case, mode=args.mode, expected_exe=R.MULTISIM,
                seconds=args.authorize_resume_seconds, job_id=run_id, confirmation=args.confirm_project_binding,
                receipt_digest=hashlib.sha256(receipt_bytes).hexdigest())
        vpp_b = R._b_vpp_table(strict=True)
        freq = int(case.split("_")[1][:-2])
        plan = SP.plan_for(freq, R._vpp_a(case), vpp_b[case], mode=args.mode)
        if not args.resume:
            lease, frame, pid, create_time = R._launch_and_bind(project, run_id, "dsh")
    except Exception as exc:  # noqa: BLE001
        payload = {"ok": False, "status": "HANDOFF_NEEDED", "run_id": run_id,
                   "reason": getattr(exc, "reason", type(exc).__name__), "detail": str(exc)[:300],
                   "action": "human_required"}
        if isinstance(exc, DL.LeaseDenied) and exc.paused_instance is not None:
            paused = exc.paused_instance
            reason = paused["lease"]["reason"]
            payload.update(paused, schema="P2_SINGLE_POINT.v1", project_path=str(project.resolve()),
                           mode=args.mode, reason=reason, row=None,
                           verdict={"ok": False, "case": case, "status": "HANDOFF_NEEDED",
                                    "reason": reason, "detail": exc.detail, "action": "human_required"})
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False))
        return 3

    try:
        panel = P.find_instrument(pid, "XSC1" if args.resume else "XSC")
        if not panel:
            raise RuntimeError("no_scope_panel")
        if args.resume:
            lease.bind_panel(panel)
            lease.require()
        elif not C.activate_window(frame, lease=lease):
            raise DL.LeaseDenied("human_focus_required", "请点击已打开的 Multisim 窗口")
        W.show_window(panel, lease=lease)
        if not C.focus_window(panel, lease=lease):
            raise DL.LeaseDenied("human_focus_required", "请点击已打开的示波器面板")
        row = R.run_point(project, shots, plan=plan, panel=panel, frame=frame,
                          lease=lease, seconds=args.seconds)
        row["run_id"] = run_id
        problems = A._case_problems(row, run_id)
        verdict = {
            "ok": not problems,
            "case": case,
            "problems": problems,
            "readback": row.get("readback"),
            "pixel": row.get("pixel"),
            "sample": row.get("sample"),
            "evidence": row.get("evidence"),
            "plan": row.get("plan"),
            "elapsed_s": row.get("elapsed_s"),
        }
    except DL.LeaseDenied as exc:
        lease.pause(exc.reason, exc.detail)
        verdict = {"ok": False, "case": case, "status": "HANDOFF_NEEDED", "reason": lease.state.reason,
                   "detail": lease.state.detail, "action": "human_required"}
        row = None
    except Exception as exc:  # noqa: BLE001
        verdict = {"ok": False, "case": case, "error": f"{type(exc).__name__}: {exc}"[:400]}
        row = None
    finally:
        if lease.state.phase != "PAUSED":
            lease.release("single_done")
        if not args.resume and lease.state.phase != "PAUSED" and not (locals().get("verdict") or {}).get("ok"):
            try:
                W.terminate_owned(pid, create_time)
            except Exception:
                pass

    payload = {
        "schema": "P2_SINGLE_POINT.v1",
        "run_id": run_id,
        "clock": "monotonic",
        "total_s": round(time.perf_counter() - started, 1),
        "process": {"pid": pid, "create_time": create_time, "hwnd": frame, "exe": R.MULTISIM},
        "project_path": str(project.resolve()),
        "mode": args.mode,
        "resumed_from": str(args.resume.resolve()) if args.resume else None,
        "lease": lease.summary(),
        "row": row,
        "verdict": verdict,
        "source": {
            "source_head": R._git_head(R.KIT),
            "p2_head": R._git_head(R.KIT),
            "installed_module": R._installed_path(),
        },
    }
    if args.resume:
        payload.update(p2_resume.binding_metadata(lease))
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": verdict.get("ok"), "case": case, "problems": verdict.get("problems"),
                      "total_s": payload["total_s"], "verdict": verdict.get("readback")},
                     ensure_ascii=False)[:1200])
    return 3 if verdict.get("status") == "HANDOFF_NEEDED" else (0 if verdict.get("ok") else 1)


if __name__ == "__main__":
    raise SystemExit(main())
