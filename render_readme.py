"""README 单一真相源渲染器（P2-C）：所有交付说明由 manifest/measurements 自动生成。

原则（定稿开工指令 §一.3）：README 必须 100% 由 manifest.json 渲染，禁止手写状态文案，
避免"待补 7 个频点"与"已有 12 张图"这类自相矛盾。

用法:
    python render_readme.py --data <measurements.json> --out README.md \
        --artifacts <dir> [--title "..."] [--extra <manifest.json>]
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

COLUMNS = [
    ("circuit", "电路"), ("freq_Hz", "f/Hz"), ("vpp_port_V", "端口 Vpp/V"),
    ("vpp_sense_mV", "检测 mV"), ("irms_mA", "电流 rms/mA"),
    ("phi_dual_deg", "双迹法 φ/°"), ("phi_ellipse_abs_deg", "椭圆法 |φ|/°"),
    ("Zmag_ohm", "|Z|/Ω"), ("Zangle_deg", "θ/°"),
    ("Ztheory_mag", "|Z|理论"), ("Ztheory_ang", "θ理论"),
]


def _fmt(value, digits: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, (int, float)):
        if abs(value) >= 1000:
            return f"{value:.1f}"
        return f"{value:.{digits}f}"
    return str(value)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def collect_artifacts(root: Path) -> list[dict]:
    rows = []
    if not root.exists():
        return rows
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rows.append({"path": str(path.relative_to(root)).replace("\\", "/"),
                         "bytes": path.stat().st_size, "sha256_16": _sha256(path)})
    return rows


def render(rows: list[dict], artifacts: list[dict], title: str = "交付说明",
           notes: list[str] | None = None) -> str:
    lines = [f"# {title}", ""]
    lines.append(f"> 本文件由 `render_readme.py` 从数据自动渲染，"
                 f"共 {len(rows)} 条测量记录、{len(artifacts)} 个产物文件。")
    lines.append("")

    # 1. 测量表
    lines += ["## 1. 测量结果", "",
              "| " + " | ".join(label for _, label in COLUMNS) + " |",
              "|" + "---|" * len(COLUMNS)]
    for row in rows:
        cells = []
        for key, _ in COLUMNS:
            value = row.get(key)
            cells.append(f"{value:.3f}" if isinstance(value, float) and abs(value) < 100 else _fmt(value))
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")

    # 2. 误差汇总
    errs = []
    for row in rows:
        zt, za = row.get("Ztheory_mag"), row.get("Zmag_ohm")
        at, aa = row.get("Ztheory_ang"), row.get("Zangle_deg")
        if zt and za:
            errs.append(("|Z|", abs(za - zt) / abs(zt) * 100))
        if at is not None and aa is not None:
            errs.append(("θ", abs(aa - at)))
    if errs:
        mag = [e for k, e in errs if k == "|Z|"]
        ang = [e for k, e in errs if k == "θ"]
        lines += ["## 2. 与理论值偏差", ""]
        if mag:
            lines.append(f"- 阻抗模最大相对误差：**{max(mag):.3f}%**")
        if ang:
            lines.append(f"- 阻抗角最大绝对误差：**{max(ang):.3f}°**")
        lines.append("")

    # 3. 产物清单
    lines += ["## 3. 产物清单", "", "| 文件 | 字节 | SHA-256(前16) |", "|---|---|---|"]
    for a in artifacts:
        lines.append(f"| {a['path']} | {a['bytes']} | `{a['sha256_16']}` |")
    lines.append("")

    if notes:
        lines += ["## 4. 说明", ""] + [f"- {n}" for n in notes] + [""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="measurements.json（list of rows）")
    ap.add_argument("--artifacts", action="append", default=[], help="产物目录（可多次）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="交付说明")
    ap.add_argument("--notes", action="append", default=[])
    a = ap.parse_args()

    rows = json.loads(Path(a.data).read_text(encoding="utf-8"))
    artifacts: list[dict] = []
    for d in a.artifacts:
        artifacts += collect_artifacts(Path(d))
    text = render(rows, artifacts, title=a.title, notes=a.notes)
    Path(a.out).write_text(text, encoding="utf-8")
    print(f"wrote {a.out}: {len(rows)} rows, {len(artifacts)} artifacts, {len(text)} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
