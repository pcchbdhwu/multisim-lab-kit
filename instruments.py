"""仪器状态与模板能力表（P2-C）。

依据 Phase 0 实测（`ms14_color_and_instrument_spec.json`）：
  * XSC1 示波器：26 键，面板可 GUI 驱动（已打通设档/读数）
  * XMM1 万用表：8 键，已知状态键，符号模板待从参考工程提取
  * XFG1 函数发生器：9 键
  * XBP 波特图仪：无参考工程，模板缺失（按指令只做"建图→保存→重开→引脚校验"，不做面板自动化）

本模块只做"能力声明 + 状态键注入"，不做 GUI 操作。
"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

INSTRUMENT_SPECS = {
    "XSC": {
        "label": "示波器",
        "state_keys": [
            "NI_EWB_A_CHANNEL_SCALE_VALUE", "NI_EWB_B_CHANNEL_SCALE_VALUE",
            "NI_EWB_A_CHANNEL_POSITION_VALUE", "NI_EWB_B_CHANNEL_POSITION_VALUE",
            "NI_EWB_TIMEBASE_SCALE_VALUE", "NI_EWB_TIMEBASE_POSITION_VALUE",
            "NI_EWB_TRIGGERBASE_TRIGGER_MODE", "NI_EWB_TRIGGERBASE_SOURCE_MODE",
            "NI_EWB_TRIGGERBASE_TRIGGERLEVEL", "NI_EWB_CIRCUIT_NAME",
            "NI_EWB_SHOW_WINDOW_STATUS", "NI_EWB_SAMPLECURRENTTIME",
            "NI_EWB_CURRENTDISPLAYDATA_CURSORPOS_0", "NI_EWB_CURRENTDISPLAYDATA_CURSORPOS_1",
        ],
        "gui_driven": True,
        "notes": "面板档位可由 GUI 驱动；文件里的刻度键不驱动渲染（Phase 1 结论）",
    },
    "XMM": {
        "label": "万用表",
        "state_keys": [
            "NI_EWB_MEASUREMENT_MODE", "NI_EWB_SIGNAL_MODE",
            "NI_EWB_CURRENTDISPLAYDATA_VALUE", "NI_EWB_SHOW_WINDOW_STATUS",
            "NI_EWB_INTERNAL_SETTINGS", "NI_EWB_MEASUREMENTMODELOCKED",
            "NI_EWB_SIMULATION_ALLOW", "NI_EWB_DIALOG_STATUS",
        ],
        "gui_driven": False,
        "notes": "状态键已知；符号/端口模板需从含 XMM 的参考工程（Lab2.2_Inverting.ms14）提取",
        "template_status": "pending_reference_extraction",
    },
    "XFG": {
        "label": "函数发生器",
        "state_keys": [
            "NI_EWB_WAVE_MODE", "NI_EWB_FREQUENCY_VALUE", "NI_EWB_AMPLITUDE_VALUE",
            "NI_EWB_OFFSET_VALUE", "NI_EWB_DEPUTY_CYCLE_VALUE", "NI_EWB_RISETIMESETTING",
            "NI_EWB_SHOW_WINDOW_STATUS", "NI_EWB_SIMULATION_ALLOW", "NI_EWB_DIALOG_STATUS",
        ],
        "gui_driven": False,
    },
    "XBP": {
        "label": "波特图仪",
        "state_keys": [],
        "gui_driven": False,
        "notes": "无参考工程 → 模板缺失；按指令只做建图/保存/重开/引脚校验，UI 自动化不做",
        "template_status": "missing_reference",
    },
}

DEFAULT_VALUES = {
    "XSC": {"NI_EWB_SHOW_WINDOW_STATUS": "0", "NI_EWB_CIRCUIT_NAME": None,
            "NI_EWB_CURRENTDISPLAYDATA_CURSORPOS_0": "-1e+301",
            "NI_EWB_CURRENTDISPLAYDATA_CURSORPOS_1": "-1e+301",
            "NI_EWB_SAMPLECURRENTTIME": "0"},
    "XMM": {"NI_EWB_SHOW_WINDOW_STATUS": "1", "NI_EWB_MEASUREMENT_MODE": "1",
            "NI_EWB_SIGNAL_MODE": "1"},
}


def spec_for(refdes: str) -> dict:
    key = "X" + "".join(ch for ch in refdes.upper() if ch.isalpha())[1:4]
    for prefix, spec in INSTRUMENT_SPECS.items():
        if refdes.upper().startswith(prefix):
            return {"refdes": refdes, **spec}
    return {"refdes": refdes, "label": "unknown", "state_keys": [], "gui_driven": False}


def instrument_state_report(xml_path: str | Path) -> dict:
    """读出 .ms14 XML 里每台仪器实际存在的状态键（用于核对模板完备性）。"""
    raw = Path(xml_path).read_bytes().decode("utf-8", errors="replace")
    root = ET.fromstring(raw)
    out: dict[str, dict] = {}

    def walk(node):
        stack = [node]
        while stack:
            cur = stack.pop()
            yield cur
            stack.extend(list(cur))

    for el in walk(root):
        name = (el.attrib.get("CompLongName") or "").replace("&ASC", "")
        if not name or "#" not in name:
            continue
        refdes = name.split("#", 1)[0]
        keys = {}
        for child in el.iter():
            if child.tag.rsplit("}", 1)[-1] != "Element":
                continue
            key = (child.attrib.get("Key") or "").replace("&ASC", "")
            if not key:
                continue
            data = None
            for c in child:
                if c.tag.rsplit("}", 1)[-1] == "CDataElement":
                    data = c.attrib.get("Data")
                    break
            keys[key] = data
        out[refdes] = {"long_name": name, "key_count": len(keys), "keys": keys}
    return out


def completeness(xml_path: str | Path) -> dict:
    actual = instrument_state_report(xml_path)
    rows = []
    for refdes, info in actual.items():
        spec = spec_for(refdes)
        expected = set(spec["state_keys"])
        have = set(info["keys"])
        rows.append({"refdes": refdes, "label": spec["label"],
                     "key_count": info["key_count"],
                     "missing": sorted(expected - have),
                     "extra": sorted(have - expected)[:6]})
    return {"instruments": rows, "all_complete": all(not r["missing"] for r in rows if r["label"] != "unknown")}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--xml")
    a = ap.parse_args()
    if a.xml:
        print(json.dumps(completeness(a.xml), ensure_ascii=False, indent=2)[:1500])
    else:
        print(json.dumps({k: {"label": v["label"], "gui_driven": v["gui_driven"],
                              "template_status": v.get("template_status", "present")}
                          for k, v in INSTRUMENT_SPECS.items()}, ensure_ascii=False, indent=2))
