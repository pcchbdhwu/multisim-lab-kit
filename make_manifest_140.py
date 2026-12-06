"""Generate components-14.0.json from an installed multisim-mcp 14.3 manifest.

Usage:
    python make_manifest_140.py [--src path/to/components-14.3.json] [--dst dir/for/output]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_manifest_140(src_data: dict) -> dict:
    out = dict(src_data)
    out["multisim_version"] = "14.0"
    out["evidence_note"] = (
        "Locally derived 14.0 compatibility mapping from the user's licensed "
        "Multisim 14.0 installation; validate with a local AC/TRAN smoke run."
    )
    comps = []
    for item in src_data.get("components", []):
        item = dict(item)
        versions = list(item.get("supported_versions") or [])
        if "14.3" in versions and "14.0" not in versions:
            versions.append("14.0")
        item["supported_versions"] = versions
        comps.append(item)
    out["components"] = comps
    return out


def _default_compatibility_dir() -> Path | None:
    try:
        import multisim_mcp  # type: ignore[import-not-found]
        cand = Path(multisim_mcp.__file__).resolve().parent / "compatibility"
        if cand.is_dir():
            return cand
    except Exception:
        pass
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Create components-14.0.json from components-14.3.json")
    ap.add_argument("--src", type=Path, help="Path to components-14.3.json (auto-detected from multisim_mcp if omitted)")
    ap.add_argument("--dst", type=Path, action="append", help="Destination directory (repeatable; defaults to --src parent)")
    args = ap.parse_args()

    src_path = args.src
    if src_path is None:
        compat = _default_compatibility_dir()
        if compat is None:
            raise SystemExit("Cannot auto-locate multisim_mcp/compatibility; pass --src explicitly.")
        src_path = compat / "components-14.3.json"

    src_data = json.loads(src_path.read_text(encoding="utf-8"))
    out = build_manifest_140(src_data)
    targets = args.dst or [src_path.parent]
    for target in targets:
        target.mkdir(parents=True, exist_ok=True)
        out_file = target / "components-14.0.json"
        out_file.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print("wrote:", out_file)
    print("multisim_version:", out["multisim_version"], "families:", len(out["components"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
