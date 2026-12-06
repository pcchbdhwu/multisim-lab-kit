"""EE circuit lab guidance & 1-2-5 oscilloscope scale planner for the Multisim Discovery Shell."""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

SYLLABUS_JSON_ENV = "MULTISIM_LAB_SYLLABUS_JSON"

DEFAULT_LESSONS = (
    ("2.1", "Electromagnetic Relay / 电磁继电器", [1, 4], ("继电器", "relay", "吸合", "释放"),
     "分别记录线圈电阻、吸合/释放电压和时间。用实测线圈参数校准模型，区分理想开关与可表征吸合过程的模型。"),
    ("2.2", "LM324 Op-Amp & Comparator / 运放与比较器", [5, 17], ("lm324", "运放", "反相", "比较器", "opamp"),
     "先核对器件段、引脚与双电源（如 ±5 V）；反相放大先做直流工作点再测线性增益。开环比较器用瞬态测切换与饱和，虚短仅适用于合适的线性负反馈区。"),
    ("2.3", "First-Order RC Time-Domain / 一阶 RC 时域响应", [18, 26], ("时间常数", "阶跃", "零输入", "零状态", "transient", "τ"),
     "典型 RC 电路用方波做瞬态仿真，以 63.2% 上升或 36.8% 衰减判据量取时间常数 τ = RC；瞬态最大步长应明显小于 τ（建议 <= T/200）。"),
    ("2.4", "RC Frequency Response & Cutoff / RC 电压传输比与截止频率", [27, 34], ("截止", "传输比", "低通", "高通", "波特", "bode", "rc"),
     "分别取电容端（低通）或电阻端（高通），先跑对数 AC 扫频测幅频 Vout/Vin 与相移，再用正弦激励在 -3 dB 截止频率 f_c = 1/(2πRC) 处核对示波器双通道波形。"),
    ("2.5", "Driving-Point Impedance / 策动点阻抗（双迹法与李萨如椭圆法）", [35, 40], ("阻抗", "策动点", "椭圆", "李萨育", "lissajous", "取样", "impedance"),
     "以实际被测端口电压为准，外串已知取样电阻压降除以阻值求带方向电流，|Z| = Vport / I；双迹法（Y/T）给出带符号相位差，李萨如椭圆法（A/B）给出相位绝对值。"),
    ("2.6", "First-Order RC/RL Blackbox / 一阶二端网络黑箱辨识", [41, 48], ("黑箱", "blackbox", "rl", "换位"),
     "先对候选拓扑推导等效模型与时间常数，再用阶跃终值与高/低频响应交叉辨别；原测量方案判据退化时可交换黑箱与外接取样电阻位置复核。"),
)

PUBLIC_SOURCES = (
    {
        "title": "Multisim MCP Upstream Documentation",
        "url": "https://github.com/yxy050208/multisim-mcp/blob/main/mcp_server/README.md",
        "use": "Verify native netlists, component pack carriers, and simulation status",
    },
    {
        "title": "PySpice Reference",
        "url": "https://github.com/PySpice-org/PySpice",
        "use": "Cross-check reproducible SPICE examples while keeping solver differences explicit",
    },
)


def _scale(value: float) -> float:
    """Round up to the next standard 1 / 2 / 5 oscilloscope knob setting."""
    power = 10 ** math.floor(math.log10(value))
    return next(
        float(f"{power * base:.12g}")
        for base in (1, 2, 5, 10)
        if power * base >= value
    )


def _load_lessons() -> tuple:
    custom = os.environ.get(SYLLABUS_JSON_ENV)
    if custom and Path(custom).is_file():
        rows = json.loads(Path(custom).read_text(encoding="utf-8"))
        return tuple(
            (r["id"], r["title"], r.get("pages", []), tuple(r.get("keywords", ())), r["guidance"])
            for r in rows
        )
    return DEFAULT_LESSONS


def circuit_lab_guidance(
    query: str,
    frequency_hz: float | None = None,
    channel_a_vpp: float | None = None,
    channel_b_vpp: float | None = None,
    layout_summary: dict | None = None,
) -> dict:
    """EE lab & simulation advisor: query RC, op-amp, impedance, layout, and oscilloscope settings."""
    query = query.strip().casefold()
    if not query or len(query) > 500:
        raise ValueError("query must contain 1–500 characters")
    for name, value in (
        ("frequency_hz", frequency_hz),
        ("channel_a_vpp", channel_a_vpp),
        ("channel_b_vpp", channel_b_vpp),
    ):
        if value is not None and (not math.isfinite(value) or not 1e-9 <= value <= 1e12):
            raise ValueError(f"{name} must be finite and between 1e-9 and 1e12")

    lessons = []
    for number, title, pages, terms, guidance in _load_lessons():
        exact = re.search(r"(?<![\d.])" + re.escape(number) + r"(?![\d.])", query)
        score = (20 if exact else 0) + sum(term in query for term in terms)
        if score:
            lessons.append((score, {
                "experiment": number,
                "title": title,
                "reference_pages": pages,
                "guidance": guidance,
            }))

    scope: dict = {
        "status": "initial_settings_only",
        "coupling": "DC for steady and offset measurements unless the experiment requires AC",
        "trigger": "Use the measured reference channel, rising edge near mid-level; leave EXT disconnected unless required",
        "voltage_reference": "Record the two terminals and polarity for each trace; use a differential probe or channel subtraction across a floating shunt",
        "data": "Keep actual Vpp/RMS, time units, phase sign and the raw CSV; take readings from settled cycles and capture the Multisim instrument with units and cursors",
    }
    if frequency_hz is not None:
        period = 1 / frequency_hz
        scope.update(
            period_s=period,
            time_s_per_div=_scale(period / 5),
            transient_max_step_s=period / 200,
            window_target_cycles=2,
        )
    for ch, value in (("a", channel_a_vpp), ("b", channel_b_vpp)):
        if value is not None:
            scope[f"channel_{ch}_v_per_div"] = _scale(value / 6)

    layout: dict = {
        "reference": "Keep the signal path left to right, ground rail below and the scope beside the measurement nodes",
        "checks": [
            "Use short orthogonal wires or named nets. Keep supply and measurement wiring off component labels.",
            "Make junctions and any intentionally unused scope terminals unambiguous. Review dangling ends and unrelated-net crossings at presentation scale.",
            "Compare the reopened native netlist and instrument terminals with the intended circuit. Run validate_layout_positions and inspect the native screenshot before accepting the layout.",
        ],
    }
    if layout_summary is not None:
        required = ("different_net_crossings", "component_count")
        if any(type(layout_summary.get(key)) is not int or layout_summary[key] < 0 for key in required):
            raise ValueError("layout_summary requires nonnegative integer different_net_crossings and component_count")
        crossings, components = (layout_summary[key] for key in required)
        layout["review_status"] = (
            "review_routing" if crossings > 0 and components <= 12 else "inspect_native_screenshot"
        )
        layout["observed_crossings"] = crossings
        layout["component_count"] = components

    return {
        "course_status": "custom_json" if os.environ.get(SYLLABUS_JSON_ENV) else "builtin_templates",
        "course_matches": [entry for _, entry in sorted(lessons, key=lambda hit: -hit[0])[:3]],
        "scope": scope,
        "layout": layout,
        "references": PUBLIC_SOURCES,
    }
