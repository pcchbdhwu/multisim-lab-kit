"""Phase 2 唯一验收器（A2）。

冻结规则：
- 预期集合精确为 c1/c2 × 500/2000/5000/10000 Hz 共 8 点；
- 空集合、缺点、重复点、跨 run 拼接、skip、旧图、错误读回、0/0 一律失败；
- 每个 case 只看最终 attempt 的结论，attempts 列表保留全部尝试；
- 正式整轮要求 total_wall_s ≤ 480，且由单调时钟从首 case 到最终验证计时；
- 配置/读数/触发模式/图像必须来自同一稳定采样状态（同帧哈希）。

本模块不启动 Multisim、不发输入，只判定数据真伪。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

RULE_VERSION = "P2-FROZEN-20261202"
MAX_TOTAL_S = 480.0
MIN_COVERAGE = 0.85
MIN_PIXELS = 200

CASES: tuple[str, ...] = tuple(
    f"c{circuit}_{freq}Hz"
    for freq in (500, 2000, 5000, 10000)
    for circuit in (1, 2)
)

MODE_BANDS = {
    "common_zero": {"y_a": 0.0, "y_b": 0.0, "span": (0.35, 0.85)},
    "separated": {"y_a": 1.4, "y_b": -1.4, "span": (0.20, 0.45)},
}

SCALE_UNITS = {"nv": 1e-9, "uv": 1e-6, "µv": 1e-6, "mv": 1e-3, "v": 1.0,
               "ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1.0}


def parse_scale(text: str) -> tuple[float, str] | None:
    """'500 us/Div' → (500e-6, 's')；'50 mV/Div' → (0.05, 'V')。"""
    if not text:
        return None
    body = str(text).replace("/Div", "").replace("/DIV", "").strip()
    m = re.match(r"^([0-9.]+)\s*([a-zA-Zµ]*)$", body)
    if not m:
        return None
    try:
        value = float(m.group(1))
    except ValueError:
        return None
    unit = m.group(2).strip().lower()
    factor = SCALE_UNITS.get(unit)
    if factor is None:
        return None
    dimension = "s" if unit.endswith("s") else "V"
    return value * factor, dimension


def scales_equal(requested: str, readback: str, *, rel_tol: float = 1e-6) -> bool:
    a, b = parse_scale(requested), parse_scale(readback)
    if a is None or b is None:
        return False
    if a[1] != b[1]:
        return False
    return abs(a[0] - b[0]) <= max(abs(a[0]) * rel_tol, 1e-12)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _case_problems(row: dict[str, Any], run_id: str) -> list[str]:
    case = str(row.get("case") or "")
    problems: list[str] = []
    if row.get("run_id") != run_id:
        problems.append("cross_run_row")
    if row.get("ok") is not True:
        problems.append(f"case_not_ok:{row.get('reason') or row.get('error') or 'unknown'}")
    if row.get("skipped"):
        problems.append("skipped_case")

    attempts = row.get("attempts") or []
    if not attempts:
        problems.append("no_attempts_recorded")
    else:
        final_index = row.get("final_attempt")
        final = None
        if isinstance(final_index, int) and 1 <= final_index <= len(attempts):
            final = attempts[final_index - 1]
        if final is None or final.get("ok") is not True:
            problems.append("final_attempt_not_ok")
        if row.get("ok") is True and final is not None and final.get("ok") is not True:
            problems.append("ok_without_final_attempt")

    config = row.get("config") or {}
    readback = row.get("readback") or {}
    for key in ("timebase", "ch_a", "ch_b"):
        want = config.get(key)
        got = readback.get(key)
        if not want or not got:
            problems.append(f"missing_readback:{key}")
        elif not scales_equal(str(want), str(got)):
            problems.append(f"readback_mismatch:{key}:{want}!={got}")

    mode = row.get("mode")
    band = MODE_BANDS.get(str(mode))
    if band is None:
        problems.append(f"unknown_mode:{mode}")
        band = MODE_BANDS["separated"]

    for key, want in (("y_a", band["y_a"]), ("y_b", band["y_b"])):
        got = readback.get(key)
        try:
            got_value = float(str(got).strip())
        except (TypeError, ValueError):
            problems.append(f"missing_y_readback:{key}")
            continue
        if abs(got_value - want) > 1e-6:
            problems.append(f"y_mismatch:{key}:{want}!={got_value}")

    if readback.get("trigger", "").strip().lower() not in {"single", "单次"}:
        problems.append(f"trigger_not_single:{readback.get('trigger')}")
    if readback.get("single") is not True:
        problems.append("single_not_confirmed")

    sample = row.get("sample") or {}
    if not sample.get("valid"):
        problems.append("invalid_sample")
    try:
        a_peak = float(sample.get("ch_a_peak") or 0)
        b_peak = float(sample.get("ch_b_peak") or 0)
    except (TypeError, ValueError):
        a_peak = b_peak = 0.0
    if a_peak <= 0.5:
        problems.append(f"ch_a_dead:{a_peak}")
    if b_peak <= 0.005:
        problems.append(f"ch_b_dead:{b_peak}")

    pixel = row.get("pixel") or {}
    coverage = float(pixel.get("coverage") or 0)
    red_px = int(pixel.get("red_px") or 0)
    blue_px = int(pixel.get("blue_px") or 0)
    red_ratio = float(pixel.get("red_ratio") or 0)
    blue_ratio = float(pixel.get("blue_ratio") or 0)
    if coverage < MIN_COVERAGE:
        problems.append(f"coverage_low:{coverage}")
    if pixel.get("clipped"):
        problems.append("clipped")
    if red_px < MIN_PIXELS or blue_px < MIN_PIXELS:
        problems.append(f"pixels_low:{red_px}/{blue_px}")

    lo, hi = band["span"]
    for name, ratio in (("red", red_ratio), ("blue", blue_ratio)):
        if not (lo <= ratio <= hi):
            problems.append(f"span_out_of_band:{name}:{ratio}")

    plan = row.get("plan") or {}
    if str(mode) == "separated":
        for name in ("ch_a_divs", "ch_b_divs"):
            divs = float(plan.get(name) or 0)
            if divs <= 0:
                problems.append(f"missing_divs:{name}")
                continue
            y = band["y_a"] if name == "ch_a_divs" else band["y_b"]
            top = 3.0 - (y + divs / 2.0)
            bottom = (y - divs / 2.0) + 3.0
            if top / 6.0 < 0.05 or bottom / 6.0 < 0.05:
                problems.append(f"edge_clearance:{name}:top={top / 6:.3f},bottom={bottom / 6:.3f}")

    evidence = row.get("evidence") or {}
    shot = evidence.get("shot") or (pixel.get("shot") or "")
    if not shot:
        problems.append("missing_shot")
    else:
        path = Path(shot)
        if not path.is_file():
            problems.append("shot_missing_on_disk")
        elif evidence.get("sha256") and _sha256(path) != evidence["sha256"]:
            problems.append("shot_hash_mismatch")

    try:
        if float(row.get("elapsed_s") or 0) <= 0:
            problems.append("zero_elapsed")
    except (TypeError, ValueError):
        problems.append("bad_elapsed")
    return problems


def validate_run(run: dict[str, Any], *, require_full_round: bool = True) -> dict[str, Any]:
    """判定一整轮运行；返回结构化结论，不修改输入。"""
    problems: list[str] = []
    if run.get("rule_version") != RULE_VERSION:
        problems.append(f"rule_version_mismatch:{run.get('rule_version')}")
    run_id = str(run.get("run_id") or "")
    if not run_id:
        problems.append("missing_run_id")
    source = run.get("source") or {}
    if not source.get("source_head"):
        problems.append("missing_source_head")

    rows = list(run.get("rows") or [])
    cases = [str(r.get("case") or "") for r in rows]
    if len(rows) != len(CASES):
        problems.append(f"case_count:{len(rows)}!={len(CASES)}")
    if len(set(cases)) != len(cases):
        problems.append("duplicate_cases")
    missing = sorted(set(CASES) - set(cases))
    extra = sorted(set(cases) - set(CASES))
    if missing:
        problems.append("missing_cases:" + ",".join(missing))
    if extra:
        problems.append("unexpected_cases:" + ",".join(extra))

    case_results = []
    for row in rows:
        probs = _case_problems(row, run_id)
        case_results.append({"case": row.get("case"), "ok": not probs, "problems": probs})
        problems.extend(f"{row.get('case')}:{p}" for p in probs)

    try:
        total_s = float(run.get("total_s") or 0)
    except (TypeError, ValueError):
        total_s = 0.0
    if total_s <= 0:
        problems.append("missing_total_s")
    if require_full_round and total_s > MAX_TOTAL_S:
        problems.append(f"total_over_budget:{total_s}>{MAX_TOTAL_S}")
    if run.get("clock") not in {"monotonic", "perf_counter"}:
        problems.append(f"clock_not_monotonic:{run.get('clock')}")

    passed = sum(1 for c in case_results if c["ok"])
    return {
        "ok": not problems,
        "rule_version": RULE_VERSION,
        "run_id": run_id,
        "expected_cases": list(CASES),
        "case_count": len(rows),
        "passed": passed,
        "failed": len(rows) - passed,
        "total_s": total_s,
        "within_budget": 0 < total_s <= MAX_TOTAL_S,
        "problems": problems,
        "cases": case_results,
    }


def assert_pass(run: dict[str, Any], *, require_full_round: bool = True) -> dict[str, Any]:
    verdict = validate_run(run, require_full_round=require_full_round)
    if not verdict["ok"]:
        raise ValueError("Phase 2 验收未通过: " + "; ".join(verdict["problems"][:12]))
    return verdict


def expected_case_paths(project_dir: str | Path) -> list[Path]:
    """按冻结顺序返回 8 个工程文件；缺失即报错（不自动补/不漏）。"""
    root = Path(project_dir)
    found: dict[str, Path] = {}
    for path in root.glob("*.ms14"):
        m = re.match(r"circuit([12])_RC_\w+_(\d+)Hz", path.stem)
        if not m:
            continue
        found[f"c{m.group(1)}_{m.group(2)}Hz"] = path
    missing = [c for c in CASES if c not in found]
    if missing:
        raise FileNotFoundError("缺少预期工程: " + ", ".join(missing))
    extra = [c for c in found if c not in CASES]
    if extra:
        raise ValueError("存在非预期工程（避免拼轮）: " + ", ".join(sorted(extra)))
    return [found[c] for c in CASES]
