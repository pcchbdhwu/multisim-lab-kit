"""从含仪器的参考工程提取仪器模板资产（P2-C：XMM）。

做法（与 component-pack 的 osc6_* 同构）：
  参考 .ms14 解码 XML → 找到 CiComponent(LocalName=XMM1) → 抽取
    xmm_element.xml   （CiComponent 本体）
    sym_xmm.xml       （SymCompID 指向的 CIITSymbolComp）
    xmm_port1..N.xml  （Component 指向它的 CiPort）
    xmm_instrument.xml（CompLongName 含 XMM 的仪器状态块）

用法:
    python extract_instrument.py --xml Lab2.2.xml --refdes XMM1 --out ./component-pack-14.3
"""
from __future__ import annotations

import argparse
import re
import xml.etree.ElementTree as ET
from pathlib import Path

NS_STRIP = re.compile(r"^\{.*\}")


def tag_of(el: ET.Element) -> str:
    return NS_STRIP.sub("", el.tag)


def parse(path: Path) -> ET.Element:
    raw = path.read_bytes().decode("utf-8", errors="replace")
    raw = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw)
    return ET.fromstring(raw)


def find_component(root: ET.Element, refdes: str) -> ET.Element | None:
    for el in root.iter():
        if tag_of(el) != "Item" or el.attrib.get("Class") != "CiComponent":
            continue
        for inner in el.iter():
            if tag_of(inner) == "CiComponent":
                name = (inner.attrib.get("LocalName") or "").replace("&ASC", "")
                if name == refdes:
                    return el
    return None


def find_symbol(root: ET.Element, sym_id: str) -> ET.Element | None:
    for el in root.iter():
        if tag_of(el) == "Item" and el.attrib.get("ID") == sym_id:
            return el
    return None


def find_ports(root: ET.Element, comp_id: str) -> list[ET.Element]:
    out = []
    for el in root.iter():
        if tag_of(el) != "Item" or el.attrib.get("Class") != "CiPort":
            continue
        for inner in el.iter():
            if tag_of(inner) == "CiPort" and inner.attrib.get("Component") == comp_id:
                out.append(el)
                break
    return out


def find_instrument_state(root: ET.Element, prefix: str) -> ET.Element | None:
    for el in root.iter():
        if tag_of(el) == "CSourceSymbolCollectNode":
            name = (el.attrib.get("CompLongName") or "").replace("&ASC", "")
            if name.startswith(prefix):
                return el
    return None


def write_item(el: ET.Element | None, path: Path) -> bool:
    if el is None:
        return False
    xml = ET.tostring(el, encoding="utf-8", xml_declaration=True)
    path.write_bytes(xml)
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xml", required=True)
    ap.add_argument("--refdes", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    root = parse(Path(a.xml))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    prefix = a.refdes.lower()

    comp = find_component(root, a.refdes)
    if comp is None:
        print(f"FAIL 未找到组件 {a.refdes}")
        return 2
    inner = next(e for e in comp.iter() if tag_of(e) == "CiComponent")
    comp_id = comp.attrib.get("CiID") or inner.attrib.get("CiID") or ""
    sym_id = inner.attrib.get("SymCompID") or ""

    written = []
    if write_item(comp, out / f"{prefix}_element.xml"):
        written.append(f"{prefix}_element.xml")
    if write_item(find_symbol(root, sym_id), out / f"sym_{prefix}.xml"):
        written.append(f"sym_{prefix}.xml")
    for i, port in enumerate(find_ports(root, comp_id), start=1):
        if write_item(port, out / f"{prefix}_port{i}.xml"):
            written.append(f"{prefix}_port{i}.xml")
    if write_item(find_instrument_state(root, a.refdes.upper()), out / f"{prefix}_instrument.xml"):
        written.append(f"{prefix}_instrument.xml")

    print(f"component CiID={comp_id} SymCompID={sym_id}")
    for name in written:
        p = out / name
        ok = p.exists() and p.stat().st_size > 0
        try:
            ET.parse(p)
            parsed = "ok"
        except Exception as exc:
            parsed = f"BAD: {exc}"
        print(f"  {name:24s} {p.stat().st_size if p.exists() else 0:>8} B  parse={parsed}")
    return 0 if written else 1


if __name__ == "__main__":
    raise SystemExit(main())
