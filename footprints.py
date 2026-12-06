"""从 component-pack 的符号模板生成 symbol_footprints.json（P2-B 地基）。

数据来源：`*.xml` 里的 `CIITSymbolComp` 图形（`CODLineComp` 的 pt0X/pt0Y/pt1X/pt1Y），
以及 `CIITPinConnectorComp` 的引脚锚点。产出的包围盒用于替换
`layout_validation.py` 默认的 126.0 x 108.0 统一假框。

用法:
    python footprints.py --pack ./component-pack-14.3 \\
                         --out  symbol_footprints.json
"""
from __future__ import annotations

import argparse
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path


def local(tag: str) -> str:
    return tag.split("}")[-1]


def walk(node):
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(list(cur))


def _num(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def symbol_geometry(path: Path) -> dict | None:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return None
    xs: list[float] = []
    ys: list[float] = []
    pins: list[dict] = []
    for el in walk(root):
        tag = local(el.tag)
        attrs = el.attrib
        if tag in ("CODLineComp", "CODMultiLineComp", "CIITSymbolComp"):
            for key, axis in (("pt0X", xs), ("pt1X", xs), ("pt0Y", ys), ("pt1Y", ys),
                              ("CenterX", xs), ("CenterY", ys)):
                v = _num(attrs.get(key))
                if v is not None:
                    axis.append(v)
        if tag == "CIITPinConnectorComp":
            px = _num(attrs.get("CenterX"))
            py = _num(attrs.get("CenterY"))
            if px is not None and py is not None:
                pins.append({"x": px, "y": py})
    if not xs or not ys:
        return None
    width = max(xs) - min(xs)
    height = max(ys) - min(ys)
    return {
        "bbox": {"x0": round(min(xs), 3), "y0": round(min(ys), 3),
                 "x1": round(max(xs), 3), "y1": round(max(ys), 3),
                 "width": round(width, 3), "height": round(height, 3)},
        "pin_count": len(pins),
        "pins": pins[:24],
        "has_symbol": True,
    }


def build(pack: Path) -> dict:
    out: dict = {"schema_version": 1, "generated_from": str(pack), "symbols": {}}
    files = sorted(pack.glob("*.xml"))
    for f in files:
        stem = f.stem
        m = re.match(r"^(sym_)?([a-z0-9_]+?)(_element|_port\d+|_instrument)?$", stem)
        key = (m.group(2) if m else stem).lower()
        geo = symbol_geometry(f)
        if not geo:
            continue
        slot = out["symbols"].setdefault(key, {"files": [], "bbox": None, "pin_count": 0})
        slot["files"].append(f.name)
        if geo["has_symbol"]:
            if slot["bbox"] is None or (geo["bbox"]["width"] * geo["bbox"]["height"] >
                                        slot["bbox"]["width"] * slot["bbox"]["height"]):
                slot["bbox"] = geo["bbox"]
                slot["pin_count"] = geo["pin_count"]
                slot["pins"] = geo["pins"]
    # 统计
    sized = [v for v in out["symbols"].values() if v["bbox"]]
    out["summary"] = {"files_scanned": len(files), "symbols": len(out["symbols"]),
                      "symbols_with_bbox": len(sized)}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    data = build(Path(a.pack))
    Path(a.out).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(data["summary"], ensure_ascii=False))
    sample = [k for k, v in data["symbols"].items() if v["bbox"]][:8]
    for k in sample:
        b = data["symbols"][k]["bbox"]
        print(f"  {k}: {b['width']}x{b['height']} pins={data['symbols'][k]['pin_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
