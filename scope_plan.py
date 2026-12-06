"""示波器档位与位移规划 v2（6 格屏高版）。

Multisim 双通道示波器纵向只有 6 大格（±3 格），v1 的"占 5 格"极易顶出屏幕。
本版提供两种工作模式：

  separated（默认，防重叠）：单通道幅度 1.8–2.4 格；CH A Y_pos=+1.4 格、CH B Y_pos=-1.4 格
  phase（测相位）：两通道同零线，幅度 3.0–4.2 格，Y_pos=0

并给出削顶判定：幅度格数超出安全上限 → 自动升一档（scale 变大）。

用法:
    plan = plan_for(freq_hz=500, vpp_a=10.0, vpp_b=0.0684, mode="separated")
"""
from __future__ import annotations

import math

DIVS = 6                 # 纵向总格数
HALF = DIVS / 2.0        # ±3 格
LADDER = (1, 2, 5)

# 目标占用格数
SEP_TARGET = (1.2, 2.5)
PHASE_TARGET = (3.0, 4.2)


def _ladder_ceil(value: float) -> float:
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    base = 10 ** exp
    cands = sorted(s * base for s in LADDER) + sorted(s * base * 10 for s in LADDER)
    for c in cands:
        if c >= value * 0.999999:
            return c
    return cands[-1]


def _ladder_floor(value: float) -> float:
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    base = 10 ** exp
    cands = sorted(s * base for s in LADDER)
    for c in reversed(cands):
        if c <= value * 1.000001:
            return c
    return cands[0]


def _nice(value: float) -> float:
    """取 3 位有效数字的"好看"刻度值（示波器刻度框可输入任意值）。"""
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    mant = value / (10 ** exp)
    for m in (1.0, 1.2, 1.4, 1.5, 1.6, 1.8, 2.0, 2.2, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 7.0, 8.0):
        if mant <= m + 1e-9:
            return m * (10 ** exp)
    return 10 * (10 ** exp)


def pick_scale_exact(vpp: float, target_div: float) -> tuple[float, float]:
    """按目标格数直接算刻度（不局限于 1-2-5 阶梯），保证落在目标区间中央。"""
    if vpp <= 0:
        return 1.0, 0.0
    raw = vpp / target_div
    scale = _nice(raw)
    return scale, vpp / scale


def pick_scale(vpp: float, target_div: float, lo: float, hi: float) -> tuple[float, float]:
    """Multisim 刻度只接受 1-2-5 阶梯值 → 在相邻档位里挑最接近目标格数的一档。"""
    if vpp <= 0:
        return 1.0, 0.0
    raw = vpp / target_div
    cands = {_ladder_floor(raw), _ladder_ceil(raw)}
    for f in (0.5, 2.0):
        cands.add(_ladder_floor(raw * f))
        cands.add(_ladder_ceil(raw * f))
    best = None
    for scale in sorted(c for c in cands if c > 0):
        divs = vpp / scale
        # 允许到 hi+0.2 格（像素门禁上限 45% = 2.7 格）
        score = (0 if lo <= divs <= hi + 0.2 else 1, abs(divs - target_div))
        if best is None or score < best[0]:
            best = (score, scale, divs)
    return best[1], best[2]


def pick_timebase(freq_hz: float, periods: float = 3.0, divs: int = 10) -> float:
    if freq_hz <= 0:
        return 1e-3
    T = 1.0 / freq_hz
    raw = T * periods / divs
    lo, hi = _ladder_floor(raw), _ladder_ceil(raw)
    options = [tb for tb in {lo, hi} if tb > 0]
    best = None
    for tb in options:
        n = divs * tb / T
        score = (0 if 2.0 <= n <= 4.0 else 1, abs(n - periods))
        if best is None or score < best[0]:
            best = (score, tb)
    return best[1] if best else raw


def fmt_time(seconds: float) -> str:
    for unit, factor in (("s", 1), ("ms", 1e-3), ("us", 1e-6), ("ns", 1e-9)):
        if seconds >= factor * 0.999:
            return f"{seconds/factor:g} {unit}"
    return f"{seconds*1e9:g} ns"


def fmt_volt(volts: float) -> str:
    for unit, factor in (("V", 1), ("mV", 1e-3), ("uV", 1e-6)):
        if abs(volts) >= factor * 0.999:
            return f"{volts/factor:g} {unit}"
    return f"{volts*1e6:g} uV"


def _ladder_candidates(vpp: float) -> list[float]:
    """列出可能的 1-2-5 刻度（Multisim 只接受这些值）。"""
    if vpp <= 0:
        return [1.0]
    raw = vpp / 2.4
    exp = math.floor(math.log10(raw))
    out = []
    for e in (exp - 1, exp, exp + 1):
        for m in LADDER:
            out.append(m * (10 ** e))
    return sorted({round(v, 12) for v in out if v > 0})


def plan_pair(vpp_a: float, vpp_b: float, *, force_common_zero: bool = False) -> dict:
    """在 6 格屏 + 1-2-5 刻度 + 位移约束下，搜索两通道都能落在 35%-85% 且不削顶的组合。"""
    best = None
    for sa in _ladder_candidates(vpp_a):
        da = vpp_a / sa
        if not (0.30 <= da / DIVS <= 0.85):
            continue
        for sb in _ladder_candidates(vpp_b):
            db = vpp_b / sb
            if not (0.30 <= db / DIVS <= 0.85):
                continue
            for ya in ((0.0,) if force_common_zero else (0.0, 1.4)):
                for yb in ((0.0,) if force_common_zero else (-1.4, 0.0)):
                    top = ya + da / 2.0
                    bot = yb - db / 2.0
                    if top > HALF - 0.1 or abs(bot) > HALF - 0.1:
                        continue
                    # 两通道不重叠（分离模式）或允许共零线
                    overlap = (ya == yb)
                    span_min = min(da, db) / DIVS
                    score = (
                        0 if (0.35 <= da / DIVS <= 0.85 and 0.35 <= db / DIVS <= 0.85) else 1,
                        1 if overlap else 0,
                        -span_min,
                        abs(da / DIVS - 0.5) + abs(db / DIVS - 0.5),
                    )
                    if best is None or score < best[0]:
                        best = (score, sa, da, sb, db, ya, yb)
    if best is None:
        return {}
    _, sa, da, sb, db, ya, yb = best
    return {"ch_a_scale_v": sa, "ch_a_divs": round(da, 2), "ch_a_y_pos": ya,
            "ch_b_scale_v": sb, "ch_b_divs": round(db, 2), "ch_b_y_pos": yb,
            "ch_a_text": f"{fmt_volt(sa)}/Div", "ch_b_text": f"{fmt_volt(sb)}/Div",
            "ch_a_ok": 0.35 <= da / DIVS <= 0.85, "ch_b_ok": 0.35 <= db / DIVS <= 0.85,
            "headroom": {"ch_a_top_div": round(ya + da / 2, 2),
                         "ch_b_bottom_div": round(yb - db / 2, 2), "clipped": False}}


def plan_for(freq_hz: float, vpp_a: float, vpp_b: float | None = None,
             mode: str = "separated") -> dict:
    """返回时基/两通道档位/位移/削顶判定。

    mode: ``separated``（Y=±1.4，跨度 20%-45%）或 ``common_zero``（同零线，跨度 35%-85%）。
    兼容旧别名 ``phase``。
    """
    common_zero = mode in {"phase", "common_zero"}
    lo, hi = PHASE_TARGET if common_zero else SEP_TARGET
    target = (lo + hi) / 2.0
    tb = pick_timebase(freq_hz)
    if vpp_b is not None and vpp_b > 0 and common_zero:
        pair = plan_pair(vpp_a, vpp_b, force_common_zero=(mode == "common_zero"))
        if pair:
            pair.update({"mode": mode, "divs_total": DIVS, "freq_hz": freq_hz,
                         "timebase_s": tb, "timebase_text": f"{fmt_time(tb)}/Div",
                         "periods_on_screen": round(10 * tb * freq_hz, 2) if freq_hz else None})
            pair["all_ok"] = bool(pair["ch_a_ok"] and pair["ch_b_ok"])
            return pair
    sa, da = pick_scale(vpp_a, target, lo, hi)
    plan = {
        "mode": mode, "divs_total": DIVS,
        "freq_hz": freq_hz,
        "timebase_s": tb, "timebase_text": f"{fmt_time(tb)}/Div",
        "periods_on_screen": round(10 * tb * freq_hz, 2) if freq_hz else None,
        "ch_a_scale_v": sa, "ch_a_text": f"{fmt_volt(sa)}/Div",
        "ch_a_divs": round(da, 2),
        "ch_a_y_pos": 0.0 if common_zero else 1.4,
        "ch_a_ok": lo - 0.45 <= da <= hi + 0.45,
    }
    if vpp_b is not None and vpp_b > 0:
        sb, db = pick_scale(vpp_b, target, lo, hi)
        plan.update({
            "ch_b_scale_v": sb, "ch_b_text": f"{fmt_volt(sb)}/Div",
            "ch_b_divs": round(db, 2),
            "ch_b_y_pos": 0.0 if common_zero else -1.4,
            "ch_b_ok": lo - 0.45 <= db <= hi + 0.45,
        })
        # 占用 + 位移是否越界（±3 格）
        sep = mode != "phase"
        a_top = (1.4 if sep else 0.0) + da / 2.0
        b_bot = (-1.4 if sep else 0.0) - db / 2.0
        plan["headroom"] = {"ch_a_top_div": round(a_top, 2),
                            "ch_b_bottom_div": round(b_bot, 2),
                            "clipped": bool(a_top > HALF - 0.1 or abs(b_bot) > HALF - 0.1)}
        if sep and plan["ch_b_divs"] and (da / 2 + db / 2) > 2.9:
            plan["overlap_risk"] = True
    plan["all_ok"] = plan["ch_a_ok"] and plan.get("ch_b_ok", True) \
        and not plan.get("headroom", {}).get("clipped", False)
    return plan


if __name__ == "__main__":
    import json
    for f, va, vb in [(500, 10.0, 0.0272), (2000, 10.0, 0.0459), (5000, 10.0, 0.0744),
                      (10000, 10.0, 0.1292), (500, 10.0, 0.7917), (10000, 10.0, 4.746)]:
        p = plan_for(f, va, vb)
        print(f"{f:>6}Hz sep: {p['timebase_text']:>10} A={p['ch_a_text']:>9}({p['ch_a_divs']}) "
              f"B={p['ch_b_text']:>10}({p['ch_b_divs']}) clip={p['headroom']['clipped']} ok={p['all_ok']}")
