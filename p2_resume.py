"""Read-only identity checks for reattaching a fresh, bounded lease to a paused probe."""
from __future__ import annotations

import hashlib
import json
import math
import ntpath
import os
import re
from pathlib import Path
import subprocess
import tempfile
import time

import desktop_lease as DL
import win32gui
import win32_window_helper as W


from desktop_lease import process_image, same_absolute_path


def active_mdi(frame: int, pid: int) -> tuple[int, int, str]:
    try:
        client = win32gui.FindWindowEx(frame, 0, "MDIClient", None)
        if not client or win32gui.FindWindowEx(frame, client, "MDIClient", None):
            raise DL.LeaseDenied("mdi_client_unverified")
        ok, child = win32gui.SendMessageTimeout(client, 0x0229, 0, 0, 2, 5000)  # WM_MDIGETACTIVE
        if (not ok or not child or win32gui.GetParent(client) != frame or win32gui.GetParent(child) != client
                or not all(DL.is_window_owned_by(h, pid) for h in (client, child))):
            raise DL.LeaseDenied("mdi_document_unverified")
        return client, child, win32gui.GetWindowText(child)
    except (OSError, win32gui.error) as exc:
        raise DL.LeaseDenied("mdi_document_unavailable") from exc


def consume_confirmation(receipt: dict) -> None:
    # Stable across copied/prettified receipts for the same prepared process.
    key = [receipt["process"]["pid"], receipt["process"]["create_time"], receipt["process"]["exe"].casefold()]
    name = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    guard = Path(tempfile.gettempdir()) / "multisim-confirmed-document-bindings"
    guard.mkdir(exist_ok=True)
    try:
        with (guard / name).open("x") as used:
            used.write("consumed")
    except FileExistsError as exc:
        raise DL.LeaseDenied("manual_confirmation_already_used") from exc


def matches_manual_caption(caption: str, stem: str) -> bool:
    # Multisim 14.3 appends exactly space + asterisk to the MDI title on modification.
    return caption in (stem, stem + " *")


class ResumeTarget(DL.TargetIdentity):
    """Every lease check also verifies the active document, including after an earlier pause."""
    manual_mdi = None
    document_modified = None
    binding_source = None
    binding_parent_receipt_sha256 = None

    def verify_document(self) -> None:
        if not self.matches_identity():
            raise DL.LeaseDenied("process_or_window_changed")
        if not same_absolute_path(process_image(self.pid), self.exe):
            raise DL.LeaseDenied("executable_mismatch")
        try:
            if win32gui.GetClassName(self.hwnd) != "Multisim14.3":
                raise DL.LeaseDenied("main_window_mismatch")
            title = win32gui.GetWindowText(self.hwnd)
        except OSError as exc:
            raise DL.LeaseDenied("main_window_unavailable") from exc
        # The frozen kit identifies design frames by " - Multisim - ". A basename-only
        # caption cannot distinguish different projects with the same name.
        name, separator, _ = title.rpartition(" - Multisim - ")
        if self.manual_mdi is not None:
            current = active_mdi(self.hwnd, self.pid)
            client, child, stem = self.manual_mdi
            if current[:2] != (client, child) or not separator:
                raise DL.LeaseDenied("manual_document_changed")
            if not matches_manual_caption(current[2], stem):
                raise DL.LeaseDenied("manual_document_caption_changed")
            if ntpath.isabs(name):
                if not same_absolute_path(name, self.project):
                    raise DL.LeaseDenied("active_project_mismatch")
            elif not matches_manual_caption(name, stem):
                raise DL.LeaseDenied("manual_document_caption_changed")
            self.document_modified = current[2] != stem
            return
        if not separator or not ntpath.isabs(name) or not ntpath.splitdrive(name)[0]:
            raise DL.LeaseDenied("active_project_path_unverified")
        if not same_absolute_path(name, self.project):
            raise DL.LeaseDenied("active_project_mismatch")

    project: str

    def matches_identity(self) -> bool:
        return super().matches()

    def matches(self, *, pid=None, hwnd=None) -> bool:
        if (pid is not None and pid != self.pid) or (hwnd is not None and hwnd != self.hwnd):
            return False
        try:
            self.verify_document()
        except DL.LeaseDenied:
            return False
        return True


class ResumeLease(DL.DesktopLease):
    panel = None

    def bind_panel(self, panel: int) -> None:
        matches = [w["hwnd"] for w in W.list_windows(self.target.pid, visible_only=False)
                   if w["cls"] == "#32770"
                   and re.search(r"(?<![A-Z0-9_])XSC1(?![A-Z0-9_])", w["title"], re.I)]
        if matches != [panel]:
            raise DL.LeaseDenied("scope_not_unique")
        if not DL.is_window_owned_by(panel, self.target.pid) or win32gui.GetAncestor(panel, 3) != self.target.hwnd:
            raise DL.LeaseDenied("scope_owner_mismatch")
        if win32gui.GetClassName(panel) != "#32770" or not re.search(r"(?<![A-Z0-9_])XSC1(?![A-Z0-9_])", win32gui.GetWindowText(panel), re.I):
            raise DL.LeaseDenied("scope_identity_unverified")
        self.panel = panel

    def require(self, *, allow_foreground_change: bool = False) -> None:
        # Resuming never grants permission to take foreground from another application.
        super().require(allow_foreground_change=False)
        if self.panel is not None:
            try:
                self.bind_panel(self.panel)
            except DL.LeaseDenied as exc:
                self.pause(exc.reason)
                raise
        fg = DL.foreground_window()
        if fg not in {self.target.hwnd, self.panel}:
            try:
                fg_cls = win32gui.GetClassName(fg) if fg else ""
                fg_title = win32gui.GetWindowText(fg)[:40] if fg else ""
                detail = f"fg:{fg} cls:{fg_cls} title:{fg_title!r}"
            except Exception:
                detail = f"fg:{fg}"
            self.pause("foreground_lost", detail)
            raise DL.LeaseDenied("foreground_lost", detail)


def binding_metadata(lease: ResumeLease) -> dict:
    """Preserve verified manual identity as evidence, without renewing input authority."""
    target = lease.target
    if target.manual_mdi is None:
        return {}
    client, child, stem = target.manual_mdi
    modified = target.document_modified
    result = {"binding_source": target.binding_source, "runtime_fullpath_readback": "UNAVAILABLE",
              "binding_parent_receipt_sha256": target.binding_parent_receipt_sha256,
              "document": {"frame": target.hwnd, "mdi_client": client, "mdi_child": child,
                           "title": stem + " *" if modified else stem, "document_modified": modified,
                           "status": "MODIFIED" if modified else "CLEAN", "observation": "LAST_VERIFIED"}}
    if lease.panel is not None:
        result["scope"] = {"hwnd": lease.panel, "owner_frame": target.hwnd, "pid": target.pid, "refdes": "XSC1"}
    return result


def _multisim_pids() -> set[int]:
    # CIM includes instances without a visible main window. The command has no user-supplied text.
    command = ('Get-CimInstance Win32_Process -Filter "Name=\'multisim.exe\'" '
               '-ErrorAction Stop | ForEach-Object { $_.ProcessId }')
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                            capture_output=True, text=True, check=True, timeout=5,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return {int(line) for line in result.stdout.splitlines() if line.strip()}


def prepare(project: Path, *, case: str, mode: str, expected_exe: str) -> dict:
    project = project.resolve(strict=True)
    if not project.is_file() or project.suffix.lower() != ".ms14":
        raise DL.LeaseDenied("invalid_project")
    if DL.OrbAuthority().game_locked() is not False:
        raise DL.LeaseDenied("game_locked_or_unknown")
    if _multisim_pids():
        raise DL.LeaseDenied("existing_multisim_instance", "已有实例；本次准备不会接管或结束它")
    started = time.time() + 11644473600  # same FILETIME epoch as process_create_time
    pid = W.launch_detached(expected_exe, [str(project)])
    if type(pid) is not int or pid <= 0:
        raise DL.LeaseDenied("launched_instance_unverified")
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        created = DL.process_create_time(pid)
        image = process_image(pid)
        if created >= started and same_absolute_path(image, expected_exe):
            if _multisim_pids() != {pid} or DL.process_create_time(pid) != created:
                raise DL.LeaseDenied("launched_instance_not_unique")
            return {"schema": "P2_PREPARED.v1", "status": "PREPARED_NO_INPUT", "case": case,
                    "mode": mode, "project_path": str(project), "lease": {"phase": "NOT_REQUESTED"},
                    "process": {"pid": pid, "create_time": created, "exe": image},
                    "launch_method": "existing_wmi_helper", "active_project_path": "VERIFY_AT_RESUME"}
        time.sleep(0.1)
    raise DL.LeaseDenied("launched_instance_unverified", "原进程未能绑定；已停止准备，不重开或结束实例")


def rebind(receipt: dict, *, project: Path, case: str, mode: str, expected_exe: str,
           seconds: int, job_id: str, authority=None, confirmation=None, receipt_digest=None):
    if type(seconds) is not int or not 1 <= seconds <= 120 or os.getenv("MULTISIM_DESKTOP_AUTHORIZED") != "1":
        raise DL.LeaseDenied("fresh_short_authorization_required")
    deadline = time.monotonic() + seconds
    if receipt.get("schema") == "P2_PREPARED.v1":
        if (receipt.get("status") != "PREPARED_NO_INPUT" or receipt.get("case") != case
                or receipt.get("lease", {}).get("phase") != "NOT_REQUESTED"
                or not receipt.get("project_path") or not receipt.get("process", {}).get("exe")
                or receipt.get("mode") != mode):
            raise DL.LeaseDenied("invalid_prepared_receipt")
    else:
        if receipt.get("schema") != "P2_SINGLE_POINT.v1" or receipt.get("lease", {}).get("phase") != "PAUSED":
            raise DL.LeaseDenied("receipt_not_paused")
        verdict = receipt.get("verdict", {})
        if verdict.get("ok") is not False or verdict.get("status") != "HANDOFF_NEEDED" or verdict.get("case") != case:
            raise DL.LeaseDenied("receipt_case_or_status_mismatch")
    if "mode" in receipt and receipt["mode"] != mode:
        raise DL.LeaseDenied("receipt_mode_mismatch")
    project = project.resolve(strict=True)
    if not project.is_file() or project.suffix.lower() != ".ms14":
        raise DL.LeaseDenied("invalid_project")
    entry = receipt.get("process", {})
    pid, created = entry.get("pid"), entry.get("create_time")
    if type(pid) is not int or pid <= 0 or type(created) not in (float, int) or not math.isfinite(created) or created <= 0:
        raise DL.LeaseDenied("invalid_receipt_process")
    if "project_path" in receipt and not same_absolute_path(receipt["project_path"], str(project)):
        raise DL.LeaseDenied("receipt_project_mismatch")
    if "exe" in entry and not same_absolute_path(entry["exe"], expected_exe):
        raise DL.LeaseDenied("receipt_executable_mismatch")
    authority = authority or DL.OrbAuthority()
    cursor_before = DL.cursor_position()
    tick_before = DL.last_input_tick()
    if authority.game_locked() is not False:
        raise DL.LeaseDenied("game_locked_or_unknown")
    if DL.process_create_time(pid) != created:
        raise DL.LeaseDenied("process_identity_changed")
    frames = [w["hwnd"] for w in W.list_windows(pid, visible_only=True) if w["cls"] == "Multisim14.3"]
    if len(frames) != 1 or ("hwnd" in entry and (type(entry["hwnd"]) is not int or frames[0] != entry["hwnd"])):
        raise DL.LeaseDenied("main_window_mismatch")
    frame = frames[0]
    target = ResumeTarget(pid, created, expected_exe, frame)
    target.project = str(project)
    if confirmation is not None:
        if receipt.get("schema") != "P2_PREPARED.v1" or not receipt_digest:
            raise DL.LeaseDenied("manual_prepared_receipt_required")
        client, child, caption = active_mdi(frame, pid)
        if (confirmation != f"{receipt_digest}:{frame}:{client}:{child}"
                or not matches_manual_caption(caption, project.stem)):
            raise DL.LeaseDenied("manual_confirmation_mismatch")
        target.manual_mdi = (client, child, project.stem)
        target.binding_source = "USER_CONFIRMED_ACTIVE_DOCUMENT"
    elif receipt.get("binding_source") in {"USER_CONFIRMED_ACTIVE_DOCUMENT", "INHERITED_USER_CONFIRMED_ACTIVE_DOCUMENT"}:
        doc = receipt.get("document", {})
        if (receipt.get("schema") != "P2_SINGLE_POINT.v1" or not receipt_digest
                or not receipt.get("project_path") or not entry.get("exe") or entry.get("hwnd") != frame
                or doc.get("frame") != frame or doc.get("observation") != "LAST_VERIFIED"
                or receipt.get("runtime_fullpath_readback") != "UNAVAILABLE"
                or not all(type(doc.get(k)) is int and doc[k] > 0 for k in ("mdi_client", "mdi_child"))
                or not matches_manual_caption(doc.get("title"), project.stem)):
            raise DL.LeaseDenied("paused_manual_binding_unverified")
        target.manual_mdi = (doc["mdi_client"], doc["mdi_child"], project.stem)
        target.binding_source = "INHERITED_USER_CONFIRMED_ACTIVE_DOCUMENT"
        target.binding_parent_receipt_sha256 = receipt_digest
    target.verify_document()
    lease = ResumeLease(job_id=job_id, session_id="resume", target=target, authorized=True, authority=authority)
    try:
        panels = [w["hwnd"] for w in W.list_windows(pid, visible_only=False)
                  if w["cls"] == "#32770" and re.search(r"(?<![A-Z0-9_])XSC1(?![A-Z0-9_])", w["title"], re.I)]
        if len(panels) != 1:
            raise DL.LeaseDenied("scope_not_unique")
        lease.bind_panel(panels[0])
        previous_scope = receipt.get("scope")
        if previous_scope is not None and previous_scope != {"hwnd": lease.panel, "owner_frame": frame, "pid": pid, "refdes": "XSC1"}:
            raise DL.LeaseDenied("scope_binding_changed")
        if DL.foreground_window() not in {frame, lease.panel}:
            raise DL.LeaseDenied("human_focus_required", "请保持已绑定的工程主窗或 XSC1 示波器前景")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise DL.LeaseDenied("lease_expired")
        if not lease.request({"show", "focus", "click", "key", "move", "run_simulation"}, seconds=remaining):
            raise DL.LeaseDenied(lease.state.reason)
        lease.require()
        after = DL.cursor_position()
        if DL.last_input_tick() != tick_before or any(abs(b-a) > DL.CURSOR_TOLERANCE_PX for a,b in zip(cursor_before,after)) or lease.user_input_detected():
            raise DL.LeaseDenied("user_input")
        if DL.foreground_window() not in {frame, lease.panel}:
            raise DL.LeaseDenied("human_focus_required")
        if confirmation is not None:
            consume_confirmation(receipt)
    except DL.LeaseDenied as exc:
        lease.pause(exc.reason)
        # A pause retains the identity evidence. A future run still needs a fresh
        # short grant and repeats PID/create/exe/frame/MDI/panel/GAME/input checks.
        if target.manual_mdi is not None and confirmation is None:
            exc.paused_instance = {"process": {"pid": pid, "create_time": created, "hwnd": frame, "exe": expected_exe},
                                   "lease": lease.summary(), **binding_metadata(lease)}
        raise
    return lease, frame, pid, created
