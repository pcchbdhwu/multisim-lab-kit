"""P0 闭环 configure：点击 + VK 按键 + **读回校验**，把示波器档位设到目标值。

关键实测结论（2026-12-01）：
  * 只用 scan code（vk=0）的按键事件会被 Multisim 刻度框丢弃 —— 必须给有效 VK；
  * 本进程 DPI-unaware，GetWindowRect / SetCursorPos / WindowFromPoint 共用虚拟坐标，
    不要切 per-monitor 上下文（会把坐标放大 1.5 倍，点到别的窗口）；
  * 提交后 WM_GETTEXT 能读到真实文本（'500 us/Div'），因此可以闭环校验。

用法:
    from instrument_configure import goto_value, read_scales, run_point
"""
from __future__ import annotations

import ctypes
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import win32con  # noqa: E402
import win32gui  # noqa: E402

import instrument_configure as C  # noqa: E402
import instrument_probe as P  # noqa: E402
import win32_window_helper as W  # noqa: E402

SCALE_CTRL = {"timebase": 10021, "ch_a": 10030, "ch_b": 10039}
POS_CTRL = {"timebase_pos": 10023, "ch_a_pos": 10032, "ch_b_pos": 10041}


def get_text(hwnd: int) -> str:
    n = win32gui.SendMessage(hwnd, win32con.WM_GETTEXTLENGTH, 0, 0)
    buf = ctypes.create_unicode_buffer(n + 2)
    win32gui.SendMessage(hwnd, win32con.WM_GETTEXT, n + 1, buf)
    return buf.value


def read_scales(panel: int) -> dict:
    out = {}
    for key, cid in SCALE_CTRL.items():
        child = C.find_child(panel, cid)
        out[key] = get_text(child) if child else None
    return out


def read_readout(panel: int) -> str:
    """光标读数表（时间 / 通道_A / 通道_B）。"""
    hit = {"h": None}

    def cb(child, _):
        if win32gui.GetDlgCtrlID(child) == 10015:
            hit["h"] = child
            return False
        return True

    win32gui.EnumChildWindows(panel, cb, None)
    return get_text(hit["h"]) if hit["h"] else ""


def _num_at(text: str) -> float | None:
    """解析读数表里的 '5.027 V' / '27.160 mV' / '-53.241 mV'。"""
    if not text:
        return None
    m = re.match(r"([-\d.]+)\s*([a-zA-Zµ]*)", text.strip())
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    u = m.group(2)
    mult = {"": 1.0, "m": 1e-3, "u": 1e-6, "µ": 1e-6, "n": 1e-9, "k": 1e3}.get(
        u[:-1] if len(u) > 1 else "", 1.0)
    return v * mult


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _norm(text: str) -> str:
    return " ".join((text or "").replace("/Div", "").lower().split())


def goto_value(panel: int, key: str, wanted: str, max_steps: int = 20, *, lease=None) -> dict:
    """用方向键双向逐档逼近，每步读回校验。

    契约（P0.5-B）：
      * 支持 VK_UP / VK_DOWN 双向（依据数值比较，不是固定向下）；
      * 当前值已匹配 → 0 步返回；
      * 连续 2 次读回无变化 → 立即中止，返回 reason="no_progress"（防死循环）；
      * 无租约不点击、不按键；点击失败直接失败，不再用坐标兜底。
    """
    if lease is None:
        return {"ok": False, "reason": "no_lease", "key": key}
    cid = SCALE_CTRL[key]
    target = _norm(wanted)
    history: list[str] = []
    tgt = C.click_target(panel, cid)
    if not tgt.get("ok"):
        return {"ok": False, "reason": "control_not_found", "key": key}

    # 先读一次：已匹配就 0 步返回，连点击都省掉
    cur0 = _norm(read_scales(panel).get(key) or "")
    if cur0.startswith(target) or cur0 == target:
        return {"ok": True, "key": key, "value": cur0, "steps": 0, "history": [cur0]}

    editor = C.find_child(panel, cid)
    click_info = None
    try:
        import focus_input as FI
        click_info = FI.click_control(panel, editor, lease=lease)      # 焦点归属断言
    except Exception as exc:
        return {"ok": False, "reason": "click_rejected", "key": key,
                "error": str(exc)[:160]}
    time.sleep(0.2)

    prev = cur0
    stuck = 0
    for i in range(max_steps):
        cur = _norm(read_scales(panel).get(key) or "")
        history.append(cur)
        if cur.startswith(target) or cur == target:
            return {"ok": True, "key": key, "value": cur, "steps": i,
                    "history": history, "click": click_info}
        if cur == prev:
            stuck += 1
            if stuck >= 3:
                return {"ok": False, "reason": "no_progress", "key": key,
                        "value": cur, "history": history}
        else:
            stuck = 0
        prev = cur
        cur_val, want_val = _parse(cur), _parse(target)
        vk = C.VK_DOWN if (cur_val is None or want_val is None or cur_val > want_val) else C.VK_UP
        with C.control_input(lease, "key", panel, editor):
            C.key_press(vk, lease=lease)
        time.sleep(0.3)          # 面板刷新有延迟，0.18s 会误判 no_progress
    return {"ok": False, "reason": "not_reached", "key": key,
            "value": read_scales(panel).get(key), "history": history}


def _parse(text: str) -> float | None:
    """解析 '10 ms/Div' / '500 us/Div' / '2 V/Div' / '20 mV/Div' → 数值（秒或伏）。"""
    import re
    if not text:
        return None
    body = text.replace("/Div", "").strip()
    m = re.match(r"([\d.]+)\s*([a-zA-Zµ]*)$", body)
    if not m:
        return None
    try:
        val = float(m.group(1))
    except ValueError:
        return None
    unit = m.group(2)
    if not unit:
        return val
    prefix, base = unit[:-1], unit[-1]
    mult = {"": 1.0, "m": 1e-3, "u": 1e-6, "µ": 1e-6, "n": 1e-9, "k": 1e3}.get(prefix, 1.0)
    return val * mult


def configure_scales(panel: int, plan: dict, attempts: int = 3, *, lease=None) -> dict:
    """逐字段方向键步进 + 回读校验，失败重试（实测 goto_value 最稳）。"""
    if lease is None:
        return {"ok": False, "reason": "no_lease", "results": []}
    results = []
    for key, want in plan.items():
        res = {}
        for i in range(attempts):
            res = goto_value(panel, key, want, lease=lease)
            rb = read_scales(panel).get(key, "") or ""
            if res.get("ok") and rb.replace(" ", "").upper().startswith(
                    str(want).replace(" ", "").upper()[:4]):
                res["attempts"] = i + 1
                res["readback_value"] = rb
                break
            res["attempts"] = i + 1
            res["readback_value"] = rb
        results.append({"field": key, **res})
        time.sleep(0.15)
    ok = all(r.get("ok") for r in results)
    return {"ok": ok, "results": results, "readback": read_scales(panel)}


def parse_readout(text: str) -> list[dict]:
    """把读数表解析成 [{time, ch_a, ch_b}, ...]（T1/T2/差值 三行）。"""
    rows = []
    for line in (text or "").splitlines()[1:]:
        parts = [p for p in line.strip().split("\t") if p.strip()]
        if len(parts) >= 3:
            rows.append({"time": parts[0].strip(), "ch_a": parts[1].strip(), "ch_b": parts[2].strip()})
    return rows


def acceptance(pid: int, panel: int, plan: dict, shot: Path | None = None) -> dict:
    """P0 单点验收：读回档位 + 读数表 + 可选像素。"""
    readback = read_scales(panel)
    want = {"timebase": "500 us/Div", "ch_a": "2 V/Div", "ch_b": "20 mV/Div"}
    scales_ok = all(
        _norm(readback.get(k) or "").startswith(_norm(want[k]))
        for k in ("timebase", "ch_a", "ch_b")
    )

    # 读数表是"某一时刻瞬时值"，单次采样可能正好落在过零点；
    # 轮询 6 次取各通道绝对值最大者作为"信号是否活着"的判据。
    best = {"ch_a": None, "ch_b": None}
    live = {}
    for _ in range(6):
        rows = parse_readout_named(read_readout(panel))
        cur = rows[0] if rows else {}
        if cur:
            live = cur
        for ch in ("ch_a", "ch_b"):
            v = _num_at(cur.get(ch)) if cur else None
            if v is not None and (best[ch] is None or abs(v) > abs(best[ch])):
                best[ch] = v
        time.sleep(0.25)
    va, vb = best["ch_a"], best["ch_b"]
    signals_ok = (va is not None) and (vb is not None) and (abs(va) > 0.5) and (0.005 < abs(vb) < 0.2)
    result = {"scales": readback, "scales_ok": scales_ok,
              "readout_rows": rows, "live": live,
              "ch_a_value": va, "ch_b_value": vb, "signals_ok": signals_ok,
              "pass": bool(scales_ok and signals_ok)}
    if shot is not None:
        from PIL import Image
        metrics = P.measure_spans(Image.open(shot))
        result["pixel"] = P.verdict(metrics)
        result["pixel_metrics"] = {k: v for k, v in metrics.items() if k != "bands"}
    return result


def parse_readout_named(raw: str) -> list[dict]:
    """按表头名解析读数表（兼容 时间/通道_A/通道_B 与 通道_B/通道_A 两种列序）。"""
    lines = [ln for ln in (raw or "").splitlines() if ln.strip()]
    if not lines:
        return []
    header = re.split(r"\s{2,}|\t", lines[0].strip())
    keys = {}
    for i, name in enumerate(header):
        if "通道_A" in name or "通道A" in name:
            keys["ch_a"] = i
        elif "通道_B" in name or "通道B" in name:
            keys["ch_b"] = i
        elif "时间" in name:
            keys["time"] = i
    out = []
    for ln in lines[1:]:
        parts = re.split(r"\s{2,}|\t", ln.strip())
        rec = {}
        for key, idx in keys.items():
            if idx < len(parts):
                rec[key] = parts[idx]
        if rec:
            out.append(rec)
    return out


def acceptance_v2(panel: int, expected: dict | None = None, shot: Path | None = None,
                  polls: int = 6, *, lease=None) -> dict:
    """G2/G5 的权威判据：档位读回 + 光标读数表（颜色无关，不依赖窗口几何）。

    expected: {"timebase": "500 us/Div", "ch_a": "2 V/Div", "ch_b": "20 mV/Div"}
    """
    readback = read_scales(panel)
    expected = expected or {}
    scales_ok = True
    for key, want in expected.items():
        if key in readback and want:
            scales_ok &= _norm_ws(_norm(readback[key] or "")).startswith(_norm_ws(_norm(want)))

    best = {"ch_a": 0.0, "ch_b": 0.0}
    samples = []
    for _ in range(polls):
        rows = parse_readout_named(read_readout(panel))
        cur = rows[0] if rows else {}
        if cur:
            samples.append(cur)
            for ch in ("ch_a", "ch_b"):
                v = _num_at(cur.get(ch))
                if v is not None:
                    best[ch] = max(best[ch], abs(v))
        time.sleep(0.25)

    # Single 触发定格在 0 V 上升沿（T1=0.000 s）；若首轮均落在过零点，则点几下 T1 ->（cid 10012）读取非零波峰。
    if best["ch_a"] < 2.5 and lease is not None:
        btn = _ctl(panel, 10012)
        if btn:
            lease.begin_step("click")
            try:
                started = time.monotonic()
                for _ in range(40):
                    if time.monotonic() - started > 3.0:
                        break
                    win32gui.SendMessage(btn, win32con.BM_CLICK, 0, 0)
                    time.sleep(0.02)
                    rows = parse_readout_named(read_readout(panel))
                    cur = rows[0] if rows else {}
                    if cur:
                        samples.append(cur)
                        for ch in ("ch_a", "ch_b"):
                            v = _num_at(cur.get(ch))
                            if v is not None:
                                best[ch] = max(best[ch], abs(v))
                    if best["ch_a"] >= 3.5 and best["ch_b"] > 0.008:
                        break
            finally:
                lease.end_step()

    a_live = 2.5 <= best["ch_a"] <= 7.5        # 10 Vpp → 峰值 ±5 V（轮询可能取到非峰值）
    b_live = best["ch_b"] > 0.008              # 只要不是死信号（覆盖 15mV~5V 量程）
    result = {
        "method": "readout",
        "scales": readback, "scales_ok": bool(scales_ok),
        "ch_a_peak": round(best["ch_a"], 4), "ch_b_peak": round(best["ch_b"], 4),
        "ch_a_live": a_live, "ch_b_live": b_live,
        "samples": len(samples),
        "pass": bool(scales_ok and a_live and b_live),
    }
    if shot is not None and Path(shot).exists():
        from PIL import Image
        metrics = P.measure_spans(Image.open(shot))
        tracks = (metrics.get("tracks") or {}).get("tracks") or []
        result["pixel"] = {
            "colored_px": metrics["red_pixels"] + metrics["blue_pixels"],
            "trace_present": (metrics["red_pixels"] + metrics["blue_pixels"]) > 200,
            "track_count": (metrics.get("tracks") or {}).get("track_count"),
            "track_ratios": [t["ratio"] for t in tracks[:2]],
        }
    return result


def _ctl(panel: int, cid: int):
    hit = {"h": None}
    win32gui.EnumChildWindows(panel, lambda c, _: hit.__setitem__("h", c)
                              if win32gui.GetDlgCtrlID(c) == cid else None, None)
    return hit["h"]


def _click_child(panel: int, cid: int, *, lease=None) -> bool:
    """按子控件中心点做真实鼠标点击；需要租约。"""
    if lease is None:
        return False
    h = _ctl(panel, cid)
    if not h:
        return False
    import focus_input as FI
    return FI.click_control(panel, h, lease=lease)["ok"]


def set_field(panel: int, cid: int, text: str, *, lease=None) -> dict:
    """点击编辑框 → 全选 → 输入 → 回车，最后回读；统一走 instrument_configure。"""
    if lease is None:
        return {"ok": False, "error": "no_lease"}
    edit = C.find_child(panel, cid)
    if not edit:
        return {"ok": False, "error": f"no control {cid}"}
    cur = get_text(edit)
    if (cur or "").strip() == str(text).strip():
        return {"ok": True, "value": cur}
    try:
        result = C.set_field(panel, cid, text, lease=lease)
        if not result.get("ok"):
            return {"ok": False, "error": result.get("reason", "set_field_failed")}
        return {"ok": True, "value": get_text(edit)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:100]}


def read_text(panel: int, cid: int) -> str | None:
    h = _ctl(panel, cid)
    if not h:
        return None
    n = win32gui.SendMessage(h, win32con.WM_GETTEXTLENGTH, 0, 0)
    buf = ctypes.create_unicode_buffer(n + 1)
    win32gui.SendMessage(h, win32con.WM_GETTEXT, n + 1, buf)
    return buf.value


def set_y_positions(panel: int, a_div: float, b_div: float, *, lease=None) -> dict:
    """设置 CH A / CH B 的 Y 轴位移（格）。cid：A=10032，B=10041。"""
    if lease is None:
        return {"ok": False, "reason": "no_lease"}
    ra = set_field(panel, 10032, f"{a_div:g}", lease=lease)
    rb = set_field(panel, 10041, f"{b_div:g}", lease=lease)
    return {"ch_a": ra, "ch_b": rb,
            "ok": bool(ra.get("ok") and rb.get("ok")),
            "readback": {"ch_a": ra.get("value"), "ch_b": rb.get("value")}}


def click_button(panel: int, cid: int, *, lease=None) -> bool:
    if lease is None:
        return False
    h = _ctl(panel, cid)
    if not h:
        return False
    try:
        lease.begin_step("click")
        try:
            win32gui.SendMessage(h, win32con.BM_CLICK, 0, 0)
            time.sleep(0.25)
        finally:
            lease.end_step()
        return True
    except Exception:
        return False


def read_y_positions(panel: int) -> dict:
    """读回 CH A / CH B 的 Y 位移文本（只读）。"""
    return {"ch_a": read_text(panel, 10032), "ch_b": read_text(panel, 10041)}


def read_trigger(panel: int, single_cid: int = 10056, source_cid: int = 10050) -> dict:
    """读回触发模式：Single 按钮 BM_GETSTATE + 触发源文本（只读）。"""
    out: dict[str, object] = {"single": None, "source": None, "trigger": ""}
    h = _ctl(panel, single_cid)
    if h:
        try:
            state = win32gui.SendMessage(h, 0x00F2, 0, 0)  # BM_GETSTATE
            checked = bool(int(state) & 0x0003)            # BST_CHECKED=1 / BST_INDETERMINATE=2
            out["single"] = checked
            out["trigger"] = "Single" if checked else "Continuous"
        except Exception:
            pass
    hs = _ctl(panel, source_cid)
    if hs:
        try:
            out["source"] = read_text(panel, source_cid)
        except Exception:
            pass
    return out


def set_single_trigger(panel: int, source_cid: int = 10050, level_cid: int = 10054,
                       single_cid: int = 10056, *, lease=None) -> dict:
    """切到 Single 单次触发：先点单次解锁触发源，再设触发源 CH A、水平 0。"""
    if lease is None:
        return {"ok": False, "reason": "no_lease"}
    single = click_button(panel, single_cid, lease=lease)
    time.sleep(0.15)
    source = click_button(panel, source_cid, lease=lease)
    level = set_field(panel, level_cid, "0", lease=lease)
    time.sleep(0.3)
    return {
        "single": single,
        "source": source,
        "level": level,
        "ok": bool(single and source and level.get("ok")),
    }
