"""示波器波形分析（P2-C）：从瞬态数据算出 Vpp / RMS / 相位 / 频率。

输入：两列或多列 CSV（time, v1[, v2]）或 (t, v) 数组；
输出：统一 `waveform_metrics.v1` 结构（与 embedded-bench 的 VOFA 契约对齐）。

用法:
    python osc_analyze.py --csv trace.csv --col-time 0 --col-a 1 --col-b 2
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path


def _read_csv(path: Path) -> list[list[float]]:
    rows: list[list[float]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = [p.strip() for p in line.replace(";", ",").split(",")]
        if not parts or not parts[0]:
            continue
        try:
            rows.append([float(p) for p in parts if p != ""])
        except ValueError:
            continue        # 跳过表头
    return rows


def _steady(rows: list[list[float]], skip: float = 0.5) -> list[list[float]]:
    if len(rows) < 8:
        return rows
    start = int(len(rows) * skip)
    return rows[start:] or rows


def _crossings(times: list[float], values: list[float], rising: bool = True) -> list[float]:
    out = []
    for i in range(1, len(values)):
        a, b = values[i - 1], values[i]
        if rising and a < 0 <= b:
            frac = -a / (b - a) if b != a else 0.0
            out.append(times[i - 1] + frac * (times[i] - times[i - 1]))
        elif not rising and a > 0 >= b:
            frac = -a / (b - a) if b != a else 0.0
            out.append(times[i - 1] + frac * (times[i] - times[i - 1]))
    return out


def analyze(times: list[float], a: list[float], b: list[float] | None = None) -> dict:
    n = min(len(times), len(a))
    times, a = times[:n], a[:n]
    if b is not None:
        m = min(n, len(b))
        times, a, b = times[:m], a[:m], b[:m]

    vmax, vmin = max(a), min(a)
    vpp = vmax - vmin
    vdc = sum(a) / len(a)
    vrms = math.sqrt(sum((v - vdc) ** 2 for v in a) / len(a))
    ra = _crossings(times, a, rising=True)
    periods = [ra[i + 1] - ra[i] for i in range(len(ra) - 1)]
    periods = [p for p in periods if p > 0]
    freq = 1.0 / (sum(periods) / len(periods)) if periods else None

    metrics = {
        "schema_version": "waveform_metrics.v1",
        "source_type": "multisim_sim",
        "points": len(times),
        "vpp": round(vpp, 6), "vmax": round(vmax, 6), "vmin": round(vmin, 6),
        "vdc": round(vdc, 6), "rms_ac": round(vrms, 6),
        "freq_hz": round(freq, 3) if freq else None,
        "period_s": round(1.0 / freq, 9) if freq else None,
        "phase_deg": None,
    }
    if b is not None and ra:
        rb = _crossings(times, b, rising=True)
        if rb:
            # 取最接近 T/2 内的相位差
            T = metrics["period_s"] or 0
            dt = (rb[0] - ra[0])
            while T and dt > T / 2:
                dt -= T
            while T and dt < -T / 2:
                dt += T
            metrics["dt_s"] = round(dt, 9)
            metrics["phase_deg"] = round(-360.0 * dt / T, 3) if T else None
    return metrics


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--col-time", type=int, default=0)
    ap.add_argument("--col-a", type=int, default=1)
    ap.add_argument("--col-b", type=int, default=None)
    a = ap.parse_args()
    rows = _steady(_read_csv(Path(a.csv)))
    times = [r[a.col_time] for r in rows]
    va = [r[a.col_a] for r in rows]
    vb = [r[a.col_b] for r in rows] if a.col_b is not None else None
    print(json.dumps(analyze(times, va, vb), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
