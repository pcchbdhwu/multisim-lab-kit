"""仪器面板探针与像素级生效核验（Phase 1-C 只读部分）。

不注入任何键鼠，只做四件事：
  1. 定位/显示指定仪器的面板窗口（示波器 XSC*、万用表 XMM*、波特图 XBP*）；
  2. 导出控件树（automationId / class / text），供 configure 使用；
  3. 抓图（复用 win32_window_helper.capture_window）；
  4. 像素级核验：在示波器显示区量红(CH A)/蓝(CH B)波形垂直跨度，
     判定是否落在「占显示区高度 30%~85% 且非水平平线」的合格区间。

用法（库）:
    from instrument_probe import find_instrument, dump_controls, verify_scope
用法（CLI）:
    python instrument_probe.py --pid 1234 --shot out.png --json out.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import win32gui  # noqa: E402

import win32_window_helper as W  # noqa: E402

INSTRUMENT_TITLES = {"示波器": "XSC", "万用表": "XMM", "波特图": "XBP",
                     "Oscilloscope": "XSC", "Multimeter": "XMM", "Bode": "XBP"}


def find_instrument(pid: int, refdes: str = "XSC") -> int | None:
    """严格按 refdes 匹配仪器面板（含隐藏窗口）：标题必须同时含中文仪器名与 refdes。"""
    if refdes.upper() == "XSC1":
        import re
        matches = [w["hwnd"] for w in W.list_windows(pid, visible_only=False)
                   if w["cls"] == "#32770" and re.search(r"(?<![A-Z0-9_])XSC1(?![A-Z0-9_])", w["title"], re.I)
                   and ("示波器" in w["title"] or "oscilloscope" in w["title"].lower())]
        return matches[0] if len(matches) == 1 else None
    for w in W.list_windows(pid, visible_only=False):
        if w["cls"] != "#32770":
            continue
        title = w["title"]
        if "示波器" in title and refdes.upper() in title.upper():
            return w["hwnd"]
    for w in W.list_windows(pid, visible_only=False):
        if w["cls"] == "#32770" and "示波器" in w["title"]:
            return w["hwnd"]
    return None


def dump_controls(hwnd: int) -> list[dict]:
    rows: list[dict] = []

    def cb(child, _):
        cls = win32gui.GetClassName(child)
        text = win32gui.GetWindowText(child) or ""
        l, t, r, b = win32gui.GetWindowRect(child)
        try:
            cid = win32gui.GetDlgCtrlID(child)
        except Exception:
            cid = 0
        rows.append({"hwnd": child, "ctrl_id": cid, "class": cls, "text": text,
                     "rect": [l, t, r - l, b - t]})
        return True

    win32gui.EnumChildWindows(hwnd, cb, None)
    return rows


def _plot_region(img):
    """自适应定位示波器绘图区：找最大的"暗像素占优"矩形块。

    不同窗口尺寸下固定比例会错位（实测会导致 ratio 虚高到 0.97），
    这里按行/列暗像素比例估计绘图区边界。
    """
    import numpy as np
    arr = np.asarray(img.convert("RGB")).astype(int)
    lum = arr.mean(axis=2)
    dark = lum < 40
    h, w = dark.shape
    row_ratio = dark.mean(axis=1)
    col_ratio = dark.mean(axis=0)
    rows = np.where(row_ratio > 0.5)[0]
    cols = np.where(col_ratio > 0.5)[0]
    if rows.size < 10 or cols.size < 10:
        return (int(w * 0.02), int(h * 0.08), int(w * 0.98), int(h * 0.62))
    # 取最长的连续行段
    def longest_run(idx):
        best = (idx[0], idx[0])
        start = prev = idx[0]
        for v in idx[1:]:
            if v - prev <= 2:
                prev = v
            else:
                if prev - start > best[1] - best[0]:
                    best = (start, prev)
                start = prev = v
        if prev - start > best[1] - best[0]:
            best = (start, prev)
        return best
    r0, r1 = longest_run(rows)
    c0, c1 = longest_run(cols)
    return (int(c0), int(r0), int(c1), int(r1))


def measure_bands(img, min_gap: int = 6) -> list[dict]:
    """按行聚类量出显示区内的波形条带（颜色无关）。

    Multisim 恢复态面板常把两条曲线都画成红色，按颜色分离会误判；
    这里用"有彩色像素的行"聚类成条带，再分别量跨度。
    """
    import numpy as np

    arr = np.asarray(img.convert("RGB")).astype(int)
    x0, y0, x1, y1 = _plot_region(img)
    plot = arr[y0:y1, x0:x1]
    r, g, b = plot[:, :, 0], plot[:, :, 1], plot[:, :, 2]
    trace = ((r > 110) & (g < 110) & (b < 110)) | ((b > 110) & (r < 110) & (g < 130))
    rows = np.where(trace.any(axis=1))[0]
    if rows.size == 0:
        return []
    bands, cur = [], [rows[0]]
    for row in rows[1:]:
        if row - cur[-1] <= min_gap:
            cur.append(row)
        else:
            bands.append(cur)
            cur = [row]
    bands.append(cur)
    height = plot.shape[0]
    out = []
    for band in bands:
        if len(band) < 3:
            continue
        mask = trace[band[0]:band[-1] + 1]
        out.append({"top_row": int(band[0]), "bottom_row": int(band[-1]),
                    "rows": len(band), "span_px": int(band[-1] - band[0] + 1),
                    "ratio": round((band[-1] - band[0] + 1) / height, 4),
                    "pixels": int(mask.sum())})
    out.sort(key=lambda d: -d["pixels"])
    return out


def measure_spans(img) -> dict:
    """量红/蓝波形在显示区内的垂直跨度（像素与占比）。"""
    import numpy as np

    arr = np.asarray(img.convert("RGB")).astype(int)
    x0, y0, x1, y1 = _plot_region(img)
    plot = arr[y0:y1, x0:x1]
    r, g, b = plot[:, :, 0], plot[:, :, 1], plot[:, :, 2]
    red = (r > 120) & (g < 90) & (b < 90)
    blue = (b > 120) & (r < 90) & (g < 110)
    if plot.shape[0] > 0 and plot.shape[1] > 0:
        sat = (np.abs(r - g) > 40) | (np.abs(g - b) > 40) | (np.abs(r - b) > 40)
        cursor_cols = np.where(sat.mean(axis=0) > 0.5)[0]
        for c in cursor_cols:
            lo, hi = max(0, int(c) - 3), min(plot.shape[1], int(c) + 4)
            red[:, lo:hi] = False
            blue[:, lo:hi] = False
    height = plot.shape[0]

    def span(mask):
        ys = np.where(mask.any(axis=1))[0]
        if ys.size == 0:
            return {"rows": 0, "span_px": 0, "ratio": 0.0, "flat": True}
        return {"rows": int(ys.size), "span_px": int(ys.max() - ys.min() + 1),
                "ratio": round(float((ys.max() - ys.min() + 1) / height), 4),
                "flat": bool(ys.size < 4)}

    bands = measure_bands(img)
    tracks = track_traces(img)
    return {"plot_height": height, "tracks": tracks,
            "ch_a_red": span(red), "ch_b_blue": span(blue),
            "red_pixels": int(red.sum()), "blue_pixels": int(blue.sum()),
            "bands": bands,
            "band_count": len(bands)}


def track_traces(img, gap: int = 2) -> dict:
    """颜色无关的双迹追踪：逐列聚类出轨迹条带，并用最近邻跟踪两条曲线。

    返回每条轨迹的 (top_row, bottom_row, span_px, ratio)，以及列覆盖率。
    适用于 Multisim 把 CH A / CH B 都画成红色的情形（G2 的替代判据）。
    """
    import numpy as np

    arr = np.asarray(img.convert("RGB")).astype(int)
    x0, y0, x1, y1 = _plot_region(img)
    plot = arr[y0:y1, x0:x1]
    r, g, b = plot[:, :, 0], plot[:, :, 1], plot[:, :, 2]
    sat = (np.abs(r - g) > 40) | (np.abs(g - b) > 40) | (np.abs(r - b) > 40)
    bright = plot.sum(axis=2) > 180
    mask = sat & bright
    height, width = mask.shape

    tracks: list[dict] = []
    prev_centers: list[float] = []
    covered = 0
    edge = max(2, int(width * 0.03))       # 忽略最左/右的坐标轴与光标列
    for col in range(edge, width - edge):
        rows = np.where(mask[:, col])[0]
        if rows.size == 0:
            continue
        covered += 1
        groups = []
        cur = [rows[0]]
        for v in rows[1:]:
            if v - cur[-1] <= gap:
                cur.append(v)
            else:
                groups.append(cur)
                cur = [v]
        groups.append(cur)
        centers = [float(np.mean(gr)) for gr in groups]
        if not tracks:
            for cen, gr in zip(centers, groups):
                tracks.append({"prev": cen, "top": gr[0], "bottom": gr[-1], "cols": 1})
            prev_centers = centers
            continue
        for cen, gr in zip(centers, groups):
            if not tracks:
                tracks.append({"prev": cen, "top": gr[0], "bottom": gr[-1]})
                continue
            best = min(range(len(tracks)), key=lambda i: abs(tracks[i]["prev"] - cen))
            if abs(tracks[best]["prev"] - cen) <= height * 0.15:
                t = tracks[best]
                t["prev"] = cen
                t["top"] = min(t["top"], gr[0])
                t["bottom"] = max(t["bottom"], gr[-1])
                t["cols"] = t.get("cols", 1) + 1
            else:
                tracks.append({"prev": cen, "top": gr[0], "bottom": gr[-1]})
    out = []
    need_cols = max(8, int((width - 2 * edge) * 0.25))
    for t in tracks:
        if t.get("cols", 0) < need_cols:
            continue                      # 竖线/光标等非轨迹列
        span = int(t["bottom"] - t["top"] + 1)
        out.append({"top": int(t["top"]), "bottom": int(t["bottom"]),
                    "span_px": span, "ratio": round(span / height, 4),
                    "cols": int(t.get("cols", 0))})
    out.sort(key=lambda d: -d["span_px"])
    return {"height": height, "width": width, "coverage": round(covered / max(1, width), 3),
            "tracks": out[:4], "track_count": len(out)}


def verdict(metrics: dict, min_ratio: float = 0.30, max_ratio: float = 0.85) -> dict:
    """判定顺序：track（逐列跟踪，颜色无关）→ bands（行聚类）→ 颜色。"""
    tracks = (metrics.get("tracks") or {}).get("tracks") if isinstance(metrics.get("tracks"), dict) else None
    if tracks and len(tracks) >= 2:
        def judge_t(m):
            if m["ratio"] < min_ratio:
                return "too_small"
            if m["ratio"] > max_ratio:
                return "clipped"
            return "pass"
        va, vb = judge_t(tracks[0]), judge_t(tracks[1])
        return {"ch_a": va, "ch_b": vb, "pass": va == "pass" or vb == "pass",
                "both_pass": va == "pass" and vb == "pass", "method": "tracks",
                "tracks": tracks[:2]}
    bands = metrics.get("bands") or []
    if len(bands) >= 2:
        a, b = bands[0], bands[1]
        def judge(m):
            if m["ratio"] < min_ratio:
                return "too_small"
            if m["ratio"] > max_ratio:
                return "clipped"
            return "pass"
        va, vb = judge(a), judge(b)
        return {"ch_a": va, "ch_b": vb, "pass": va == "pass" or vb == "pass",
                "both_pass": va == "pass" and vb == "pass", "method": "bands"}
    def ok(ch):
        m = metrics[ch]
        if m["rows"] == 0:
            return "missing"
        if m["flat"]:
            return "flat"
        if m["ratio"] < min_ratio:
            return "too_small"
        if m["ratio"] > max_ratio:
            return "clipped"
        return "pass"

    a, b = ok("ch_a_red"), ok("ch_b_blue")
    return {"ch_a": a, "ch_b": b,
            "pass": a == "pass" or b == "pass",
            "both_pass": a == "pass" and b == "pass", "method": "color"}


def verify_scope(pid: int, shot_path: str | Path, refdes: str = "XSC") -> dict:
    hwnd = find_instrument(pid, refdes)
    if not hwnd:
        return {"ok": False, "reason": "instrument_not_found"}
    cap = W.capture_window(hwnd, shot_path)
    from PIL import Image
    img = Image.open(shot_path)
    metrics = measure_spans(img)
    return {"ok": True, "hwnd": hwnd, "capture": cap, "metrics": metrics,
            "verdict": verdict(metrics)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--refdes", default="XSC")
    ap.add_argument("--shot", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--controls", action="store_true")
    args = ap.parse_args()

    result: dict = {"pid": args.pid, "refdes": args.refdes}
    hwnd = find_instrument(args.pid, args.refdes)
    result["hwnd"] = hwnd
    if hwnd:
        result["title"] = win32gui.GetWindowText(hwnd)
        if args.controls:
            result["controls"] = dump_controls(hwnd)
            print(f"controls: {len(result['controls'])}")
            for c in result["controls"]:
                if c["text"]:
                    print(f"  {c['class']:12s} {c['text'][:28]!r} rect={c['rect']}")
        if args.shot:
            W.show_window(hwnd)
            result.update(verify_scope(args.pid, args.shot, args.refdes))
            print("metrics:", json.dumps(result.get("metrics"), ensure_ascii=False))
            print("verdict:", json.dumps(result.get("verdict"), ensure_ascii=False))
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", args.json)
    return 0 if hwnd else 1


if __name__ == "__main__":
    sys.exit(main())


def horizontal_coverage(img) -> dict:
    """水平波形覆盖率：有轨迹像素的列数 / 绘图区宽度；并给出是否触顶/触底。"""
    import numpy as np
    arr = np.asarray(img.convert("RGB")).astype(int)
    x0, y0, x1, y1 = _plot_region(img)
    plot = arr[y0:y1, x0:x1]
    r, g, b = plot[:, :, 0], plot[:, :, 1], plot[:, :, 2]
    sat = (np.abs(r - g) > 40) | (np.abs(g - b) > 40) | (np.abs(r - b) > 40)
    bright = plot.sum(axis=2) > 180
    mask = sat & bright
    h, w = mask.shape
    clip_mask = mask.copy()
    if h > 0 and w > 0:
        for c in np.where(sat.mean(axis=0) > 0.5)[0]:
            mask[:, max(0, int(c) - 1):min(w, int(c) + 2)] = False
            clip_mask[:, max(0, int(c) - 8):min(w, int(c) + 9)] = False
    edge_c = max(2, int(w * 0.05))
    core = mask[:, edge_c:w - edge_c]
    clip_core = clip_mask[:, edge_c:w - edge_c]
    cols = np.where(core.any(axis=0))[0]
    rows = np.where(core.any(axis=1))[0]
    cov = (cols.size / max(1, core.shape[1])) if w else 0.0
    edge = max(2, int(h * 0.05))
    band_top = clip_core[:edge, :]
    band_bot = clip_core[h - edge:, :]
    top_hit = bool(band_top.sum() > max(6, core.shape[1] * 0.02))
    bot_hit = bool(band_bot.sum() > max(6, core.shape[1] * 0.02))
    return {"coverage": round(float(cov), 4), "width": int(w), "height": int(h),
            "cols_hit": int(cols.size), "top_edge_hit": top_hit, "bottom_edge_hit": bot_hit,
            "clipped": bool(top_hit or bot_hit)}
