"""源幅值阻尼迭代校准（P2-C）：把端口电压锁定到目标 Vpp。

为什么需要：Multisim 里源幅值 ≠ 端口电压（源内阻 50Ω + 电路分压），
且幅值与端口电压的关系非线性（不同频点分压比不同），
所以必须实测-回代，而不是按理论比例一次算。

算法：amp_{n+1} = amp_n * (target / measured_n) ** damping，damping<1 防振荡；
      收敛判据 |measured-target|/target <= tol。

用法:
    from calibrate import calibrate
    r = calibrate(target_vpp=10.0, measure=lambda amp: run_sim(amp)["vpp"], amp0=5.0)
"""
from __future__ import annotations

from typing import Callable


def calibrate(target_vpp: float, measure: Callable[[float], float], amp0: float,
              tol: float = 5e-4, max_iter: int = 8,
              damping: float = 0.8, min_amp: float = 1e-6) -> dict:
    """阻尼迭代求源幅值，使 measure(amp) ≈ target_vpp。"""
    if target_vpp <= 0:
        raise ValueError("target_vpp must be positive")
    history: list[dict] = []
    amp = float(amp0)
    best = None
    for i in range(max_iter):
        measured = float(measure(amp))
        err = (measured - target_vpp) / target_vpp if target_vpp else 0.0
        history.append({"iter": i, "amp": amp, "measured": measured, "rel_err": err})
        if best is None or abs(err) < abs(best["rel_err"]):
            best = history[-1]
        if abs(err) <= tol:
            return {"ok": True, "amp": amp, "measured": measured, "rel_err": err,
                    "iterations": i + 1, "history": history}
        # 连续同向偏差时逐步放开阻尼（近牛顿步），应对饱和/强非线性
        if len(history) >= 3 and all((h["rel_err"] < 0) == (err < 0) for h in history[-3:]):
            damping = min(1.0, damping + 0.1)
        if measured <= 0:
            amp *= 1.5                       # 完全没信号：加大激励重试
        elif len(history) >= 2:
            # 割线步（Newton 近似）：用最近两点估计 d(vpp)/d(amp)
            a1, m1 = history[-2]["amp"], history[-2]["measured"]
            a2, m2 = history[-1]["amp"], history[-1]["measured"]
            slope = (m2 - m1) / (a2 - a1) if abs(a2 - a1) > 1e-12 else 0.0
            if slope > 1e-12:
                secant = a2 + (target_vpp - m2) / slope
                if secant > 0:
                    amp = 0.5 * secant + 0.5 * (a2 * (target_vpp / m2) ** damping)
                else:
                    amp = a2 * (target_vpp / m2) ** damping
            else:
                amp = a2 * (target_vpp / m2) ** damping
        else:
            amp = amp * (target_vpp / measured) ** damping
        amp = max(amp, min_amp)
    return {"ok": False, "amp": best["amp"], "measured": best["measured"],
            "rel_err": best["rel_err"], "iterations": max_iter, "history": history,
            "reason": "max_iter_reached"}


if __name__ == "__main__":
    # 自测：线性模型 vpp = amp * k（k=0.96，模拟 4% 分压损耗）
    k = 0.96
    r = calibrate(10.0, lambda a: a * k, amp0=5.0)
    print("linear model:", {kk: r[kk] for kk in ("ok", "amp", "measured", "rel_err", "iterations")})
    # 自测：非线性模型（幅值压缩）
    import math
    def nl(a):
        return 10.0 * math.tanh(a / 8.0)
    r2 = calibrate(9.95, nl, amp0=6.0, max_iter=12)
    print("nonlinear model:", {kk: r2[kk] for kk in ("ok", "amp", "measured", "rel_err", "iterations")})
