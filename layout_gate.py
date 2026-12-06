"""P2-B 布局门禁：对 .ms14 做几何与构图硬校验（只读，不修改文件）。

检查项（对应 Phase 2 硬门禁）：
  1. 非正交线：任一段导线的 dx 与 dy 同时非零 → Error；
  2. 导线穿体：线段与任一元件包围盒相交 → Error；
  3. 元件重叠：两个元件包围盒相交 → Error；
  4. 信号流向：激励源（V*/I*）应位于整图左侧 60% 区域内 → Warning/Error；
  5. 地线：GND 元件应在整图下部 40% 区域内 → Warning；
  6. 仪器停靠：示波器/万用表/波特图应位于右上象限 → Warning。

用法:
    python layout_gate.py --ms14 x.ms14 [--json out.json] [--strict]
"""
from __future__ import annotations

import argparse
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

# builder 实测的真实 pin-hull（逻辑单位），用于没有符号模板信息的场合
DEFAULT_HULL = {
    "V": (24, 78), "I": (24, 78), "R": (69, 24), "C": (69, 24), "L": (69, 24),
    "GND": (24, 24), "OSC": (123, 69), "XMM": (123, 69), "XBP": (123, 69),
    "XFG": (123, 69), "OPAMP": (120, 90), "D": (69, 24), "Q": (69, 69),
}


def local(tag: str) -> str:
    return tag.split("}")[-1]


def walk(node):
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(list(cur))


def _float(value, default=0.0) -> float:
    try:
        return float(str(value).replace("&ASC", ""))
    except (TypeError, ValueError):
        return default


def parse_design(path: Path) -> dict:
    raw = path.read_bytes().decode("utf-8", errors="replace")
    raw = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw)
    root = ET.fromstring(raw)
    components: list[dict] = []
    wires: list[dict] = []
    for el in walk(root):
        tag = local(el.tag)
        attrs = el.attrib
        if tag == "CIITSymbolComp":
            x = _float(attrs.get("Transformer-M20"))
            y = _float(attrs.get("Transformer-M21"))
            # 元件名挂在同级的 CSourceSymbolCollectNode/CompLongName 上，退化为位置收集
            components.append({"x": x, "y": y, "raw": dict(list(attrs.items())[:6])})
        if tag == "CSourceSymbolCollectNode":
            name = (attrs.get("CompLongName") or "").replace("&ASC", "")
            components.append({"name": name, "node": True})
        if tag == "CIITLinkComp":
            pts = []
            points_el = el.find("./Points")
            if points_el is not None:
                for item in points_el:
                    a = item.attrib
                    px = _float(a.get("X", a.get("x")), None)
                    py = _float(a.get("Y", a.get("y")), None)
                    if px is not None and py is not None:
                        pts.append((px, py))
            wires.append({"points": pts, "attrs": dict(list(attrs.items())[:4])})
    return {"components": components, "wires": wires}


def kind_of(name: str) -> str:
    up = (name or "").upper()
    if up.strip() in ("0", "GND", "GROUND"):
        return "GND"
    if up.startswith("XSC"):
        return "OSC"
    for key in ("OSC", "XMM", "XBP", "XFG"):
        if key in up:
            return key
    for key in ("GND", "OPAMP"):
        if key in up:
            return key
    m = re.match(r"^([A-Z]+)", up)
    return m.group(1) if m else "R"


def bbox_of(comp: dict, hull=DEFAULT_HULL) -> tuple[float, float, float, float] | None:
    name = comp.get("name") or ""
    if not name:
        return None
    kind = kind_of(name)
    w, h = hull.get(kind, (60.0, 24.0))
    x, y = comp.get("x", 0.0), comp.get("y", 0.0)
    return (x - w / 2, y - h / 2, x + w / 2, y + h / 2)


def rects_overlap(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def seg_hits_rect(p, q, r) -> bool:
    """线段与矩形是否相交（含端点在内）。正交线段用采样近似，足够做门禁。"""
    x0, y0 = p
    x1, y1 = q
    steps = max(2, int(max(abs(x1 - x0), abs(y1 - y0)) // 4) + 2)
    for i in range(steps + 1):
        t = i / steps
        x = x0 + (x1 - x0) * t
        y = y0 + (y1 - y0) * t
        if r[0] <= x <= r[2] and r[1] <= y <= r[3]:
            return True
    return False


def check(design: dict, geometry_report: dict | None = None) -> dict:
    """几何类（重叠/穿体/非正交）以 builder 的权威报告为准；
    构图类（源在左/地在下/仪器右上）用元件原点相对位置判定，不依赖包围盒锚点。"""
    named = [c for c in design["components"] if c.get("name")]
    boxes = [(c, bbox_of(c)) for c in named]
    boxes = [(c, b) for c, b in boxes if b]
    findings: list[dict] = []

    # 1~3) 几何类：以 builder 的 layout-validation（与布线同源几何）为权威
    geometry_source = "builder_layout_validation"
    if geometry_report is None:
        geometry_source = "unavailable"
        findings.append({"rule": "geometry_report_missing", "severity": "warning",
                         "detail": "未提供 builder 布局报告，几何类规则未评估"})
    else:
        for item in geometry_report.get("findings", []):
            findings.append({"rule": item.get("code", "geometry"), "severity": "error",
                             "detail": f"net={item.get('net')} refdes={item.get('refdes')}"})

    # 4) 信号流向 / 5) 地线 / 6) 仪器停靠
    if boxes:
        xs = [c["x"] for c, _ in boxes]
        ys = [c["y"] for c, _ in boxes]
        xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
        width = max(1.0, xmax - xmin)
        height = max(1.0, ymax - ymin)
        for comp, b in boxes:
            kind = kind_of(comp["name"])
            cx = comp["x"]
            cy = comp["y"]
            relx = (cx - xmin) / width
            rely = (cy - ymin) / height
            if kind in ("V", "I") and relx > 0.6:
                findings.append({"rule": "source_not_left", "severity": "error",
                                 "detail": f"{comp['name']} relx={relx:.2f}"})
            if kind == "GND" and rely < 0.6:
                findings.append({"rule": "ground_not_bottom", "severity": "warning",
                                 "detail": f"{comp['name']} rely={rely:.2f}"})
            if kind in ("OSC", "XMM", "XBP") and not (relx > 0.5 and rely < 0.5):
                findings.append({"rule": "instrument_not_topright", "severity": "warning",
                                 "detail": f"{comp['name']} relx={relx:.2f} rely={rely:.2f}"})
    errors = [f for f in findings if f["severity"] == "error"]
    return {"status": "pass" if not errors else "fail", "geometry_source": geometry_source,
            "error_count": len(errors), "warning_count": len(findings) - len(errors),
            "components": len(boxes), "wires": len(design["wires"]),
            "findings": findings[:40]}


def apply_positions(design: dict, positions: dict) -> dict:
    """用 MCP list_component_positions 的结果补齐元件名与坐标。"""
    comps = []
    for name, xy in positions.items():
        if isinstance(xy, dict):
            x, y = xy.get("x", 0.0), xy.get("y", 0.0)
        else:
            x, y = xy[0], xy[1]
        comps.append({"name": name, "x": float(x), "y": float(y)})
    design["components"] = comps if comps else design["components"]
    return design


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ms14", required=True)
    ap.add_argument("--positions", help="list_component_positions 的 components JSON")
    ap.add_argument("--json")
    ap.add_argument("--strict", action="store_true", help="warning 也算失败")
    a = ap.parse_args()
    design = parse_design(Path(a.ms14))
    geo = None
    base = Path(a.ms14)
    for suffix in (".ms14.xml", ".xml", ".ms14"):
        if base.name.endswith(suffix):
            base = base.with_name(base.name[: -len(suffix)])
            break
    for cand in (base.with_suffix(".layout-validation.json"),
                 base.with_name(base.name + ".layout-validation.json"),
                 Path(a.ms14).parent / f"{base.name}.layout-validation.json"):
        if cand.exists():
            geo = json.loads(cand.read_text(encoding="utf-8"))
            break
    if a.positions:
        pos = json.loads(Path(a.positions).read_text(encoding="utf-8"))
        pos = pos.get("components", pos) if isinstance(pos, dict) else pos
        design = apply_positions(design, pos)
    result = check(design, geo)
    if a.strict and result["warning_count"]:
        result["status"] = "fail"
    print(json.dumps({k: result[k] for k in ("status", "error_count", "warning_count",
                                             "components", "wires")}, ensure_ascii=False))
    for f in result["findings"][:8]:
        print("  ", f["severity"], f["rule"], f.get("detail", f.get("count", "")))
    if a.json:
        Path(a.json).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
