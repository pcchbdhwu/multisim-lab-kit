"""课程母版加载与坐标生成（P2-B）。

形态：`masters/<master_id>.json` 声明 roles/zones/expectations，
本模块把它转成 builder 需要的 `component_positions` 与 `sheet_size`，
并提供 `check_master()` 用 format/构图规则做自检。

用法：
    from masters import load_master, positions_for, sheet_for
    m = load_master("rc_rlc_impedance")
    positions_for(m, ["V1", "R50", "C1", "R1", "C2", "R10", "XSC1"])
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

_PKG_MASTER_DIR = Path(__file__).parent / "multisim_lab_kit_data" / "masters"
MASTER_DIR = _PKG_MASTER_DIR if _PKG_MASTER_DIR.is_dir() else (Path(__file__).parent / "masters")


def list_masters() -> list[str]:
    return sorted(
        p.stem for p in MASTER_DIR.glob("*.json")
        if not p.name.endswith(".gate.json")
    )


def load_master(master_id: str) -> dict:
    path = MASTER_DIR / f"{master_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"母版不存在: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("master_id", "roles", "zones", "sheet"):
        if key not in data:
            raise ValueError(f"母版缺少字段 {key}: {path.name}")
    return data


def positions_for(master: dict, refdes: Iterable[str] | None = None) -> dict[str, list[float]]:
    """按母版 roles 生成 component_positions（未知器件沿用 zone 中心兜底）。"""
    roles = master["roles"]
    want = list(refdes) if refdes is not None else list(roles)
    out: dict[str, list[float]] = {}
    for ref in want:
        spec = roles.get(ref)
        if spec:
            out[ref] = list(spec["pos"])
            continue
        role = _guess_role(ref)
        zone = master["zones"].get(role) or master["zones"]["series"]
        out[ref] = [(zone["x"][0] + zone["x"][1]) / 2, (zone["y"][0] + zone["y"][1]) / 2]
    return out


def _guess_role(ref: str) -> str:
    up = ref.upper()
    if up.startswith("V") or up.startswith("I"):
        return "source"
    if up.startswith("X"):
        return "instrument"
    return "series"


def sheet_for(master: dict) -> list[float]:
    return list(master["sheet"])


def check_master(master: dict, positions: dict[str, list[float]] | None = None) -> dict:
    """用 expectations 检查母版自身或给定坐标是否满足构图约束。"""
    pos = positions or {ref: list(spec["pos"]) for ref, spec in master["roles"].items()}
    exp = master.get("expectations", {})
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
    width = max(1.0, xmax - xmin)
    height = max(1.0, ymax - ymin)

    def rel(name: str) -> tuple[float, float]:
        p = pos.get(name)
        if not p:
            return (float("nan"), float("nan"))
        return ((p[0] - xmin) / width, (p[1] - ymin) / height)

    findings: list[dict] = []
    src = next((r for r in pos if _guess_role(r) == "source"), None)
    if src and "source_relx_max" in exp:
        rx, _ = rel(src)
        if rx > exp["source_relx_max"]:
            findings.append({"rule": "source_not_left", "severity": "error",
                             "detail": f"{src} relx={rx:.2f}"})
    inst = next((r for r in pos if _guess_role(r) == "instrument"), None)
    if inst:
        rx, ry = rel(inst)
        if "instrument_relx_min" in exp and rx < exp["instrument_relx_min"]:
            findings.append({"rule": "instrument_not_topright", "severity": "error",
                             "detail": f"{inst} relx={rx:.2f}"})
        if "instrument_rely_max" in exp and ry > exp["instrument_rely_max"]:
            findings.append({"rule": "instrument_not_topright", "severity": "error",
                             "detail": f"{inst} rely={ry:.2f}"})
    errors = [f for f in findings if f["severity"] == "error"]
    return {"master_id": master["master_id"], "status": "pass" if not errors else "fail",
            "roles": len(pos), "findings": findings}


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", default="rc_rlc_impedance")
    ap.add_argument("--json")
    a = ap.parse_args()
    m = load_master(a.master)
    res = check_master(m)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if a.json:
        Path(a.json).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
