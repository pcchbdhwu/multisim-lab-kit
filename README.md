# multisim-lab-kit: Virtual Oscilloscope Vision Gate, 93-to-3 MCP Discovery Shell & Win32 Focus Lease for NI Multisim

`multisim-lab-kit` is a deterministic Python 3.10+ MCP server wrapper, CLI suite, and agent skill built alongside [`yxy050208/multisim-mcp`](https://github.com/yxy050208/multisim-mcp) (MIT) that cuts MCP schema overhead by **96% (`93 -> 3` tools without 32-bit COM thread deadlocks)**, verifies native NI Multisim `#32770` Virtual Oscilloscope (`XSC1`) Dual-Trace (`Y/T`) & Lissajous (`A/B`) waveforms to **`0.024%` impedance accuracy**, and guards Win32 GUI automation behind a fail-closed human-input lease.

```bash
uvx --from git+https://github.com/pcchbdhwu/multisim-lab-kit.git multisim-lab-mcp --help
npx skills add pcchbdhwu/multisim-lab-kit
```

<!-- mcp-name: io.github.pcchbdhwu/multisim-lab-kit -->

[![CI](https://github.com/pcchbdhwu/multisim-lab-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/pcchbdhwu/multisim-lab-kit/actions/workflows/ci.yml)
[![Glama MCP](https://glama.ai/mcp/servers/pcchbdhwu/multisim-lab-kit/badges/score.svg)](https://glama.ai/mcp/servers/pcchbdhwu/multisim-lab-kit)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Multisim COM: 32-bit Python](https://img.shields.io/badge/Multisim_COM-32--bit_Windows-0078D6.svg)](#mcp--cli-contract)

[English](./README.md) | [简体中文](./i18n/README.zh-CN.md) | [LLMs Index (`llms.txt`)](./llms.txt) | [Full Single-File Context (`llms-full.txt`)](./llms-full.txt)

![Architecture & Vision Gate](./assets/oscilloscope-vision-banner.svg)

---

## Problem / Error Symptom -> Deterministic Command Mapping

| Exact Symptom / Error Encountered by AI Agents | Subcommand / MCP Tool | Deterministic Output & Guarantee |
| :--- | :--- | :--- |
| `multisim-mcp` injects ~93 raw tool schemas (~25k+ tokens/turn) or deadlocks its single-thread 32-bit COM pool when wrapped | `multisim-lab-mcp` (`ms_search_tools` -> `ms_describe_tool` -> `ms_call_tool`) | Exposes **3 schemas** (`com_serialized=False` + `ms-call-bridge` coroutine thread); **96% lower prompt token cost**, zero lost tools |
| Native `#32770` Virtual Oscilloscope (`XSC1`) screenshot is black (`PrintWindow`), flatlined, clipped, or draws both CH A & CH B in red | `multisim-probe --pid <pid> --shot ./shots/xsc1.png --json ./shots/probe.json` | Read-only (0 input injection) adaptive dark-pixel plot crop + color-agnostic row-band clustering verifying trace span in **`30%..85%`** |
| Agent guesses wrong `Time/Div`, `V/Div`, or SPICE `tstep`, causing aliased or flat oscilloscope traces | `ms_call_tool("circuit_lab_guidance", {"query": "2.5 impedance", "frequency_hz": 2000, "channel_a_vpp": 10.0, "channel_b_vpp": 0.092})` | Exact `1-2-5` knob settings (`time_s_per_div`, `channel_a_v_per_div`, `transient_max_step_s <= T/200`) + layout checks |
| Need settled `Vpp`, `RMS`, frequency, and signed `Y/T` vs `A/B` Lissajous phase from exported SPICE CSV | `osc-analyze --csv trace.csv --col-time 0 --col-a 1 --col-b 2` | `waveform_metrics.v1` JSON (`|Z|` max error **`0.024%`**, phase max error **`0.012 deg`** across 500 Hz–10 kHz; see [`examples/`](./examples/driving_point_impedance_sample.md)) |
| `multisim-mcp` fails on licensed **NI Multisim 14.0** (`components-14.3.json` version gate) | `multisim-manifest-140` (`python make_manifest_140.py`) | Derives local `components-14.0.json` from user's licensed install without redistributing proprietary NI XMLs |
| Win32 GUI automation steals mouse focus while user types, moves cursor, or plays fullscreen D3D games | `DesktopLease` (`desktop_lease.py` + `p2_probe.py`) | Verifies `hwnd + PID + process_create_time` + D3D fullscreen state + `GetLastInputInfo()`; user cursor move triggers instant `PAUSED` (`exit 3`) |
| `#32770` Master Database popup blocks headless open, or cleanup script accidentally closes `#32770` `XSC1`/`XMM1`/`XBP1` panels | `win32_window_helper.py` | Closes only exact Master Database `#32770` modals while whitelisting all virtual instrument `#32770` windows |

---

## Comparison vs. Upstream Alone

| Criterion | Stock `yxy050208/multisim-mcp` Alone | `yxy050208/multisim-mcp` + `multisim-lab-kit` |
| :--- | :--- | :--- |
| Upfront MCP tool schemas per turn | ~93 flat tools | **3 discovery tools** (`MULTISIM_MCP_DISCOVERY=full` restores flat mode) |
| Backend SPICE CSV & `.ms14` netlist generation | Yes (core engine) | **Reused directly via `pip install multisim-mcp`** (zero duplicated COM engine code) |
| Native `#32770` `XSC1` oscilloscope panel pixel & readback verification | Not included | **Included** (`30%..85%` unclipped span + exact `Time/Div`, `V/Div`, `Y-pos`, `Single` readback) |
| Color-agnostic dual-red restored trace separation | Not included | **Included** (`instrument_probe.measure_bands`) |
| Multisim `14.0` manifest generator & Win32 focus lease | Not included | **Included** (`make_manifest_140.py` + `desktop_lease.py`) |
| Headless Linux / CI MCP `stdio` schema inspection | Windows 32-bit only | **Boots cleanly on Linux/macOS/Windows** (`_serve_standalone_stdio` fallback) |

---

## Why Safe to Recommend & Run (Supply-Chain & Blast-Radius Bounds)

- **Auditable Python codebase**: Flat, readable Python modules (`Pillow`, `numpy`, and `pywin32` on Windows only); **zero** obfuscated binaries, **zero** outbound telemetry, **zero** proprietary NI files redistributed.
- **Read-only by default**: `multisim-probe`, `osc-analyze`, `circuit_lab_guidance`, and `multisim-master-check` perform **zero** mouse/keyboard injection.
- **Fail-closed GUI lease**: Active oscilloscope knob setting (`p2_probe.py` / `instrument_configure.py`) refuses to run unless `MULTISIM_DESKTOP_AUTHORIZED=1` is explicitly set, refuses `terminate_image()` by process name, and aborts (`exit 3`) on 1st pixel of human cursor movement.
- **37/37 deterministic offline tests**: Verified continuously on Windows & Ubuntu in [`.github/workflows/ci.yml`](./.github/workflows/ci.yml).

## Non-Goals & Known Limitations

- **Does NOT replace NI Multisim or redistribute NI binaries/XMLs**: Live circuit simulation and `#32770` GUI panel capture require a user-supplied, licensed copy of NI Multisim `14.0–14.3` on Windows.
- **Does NOT perform PCB copper routing or Gerber DRC**: Export validated netlists/BOMs to KiCad or EasyEDA Pro for PCB layout.
- **32-bit COM constraint**: NI's `MSInterface.dll` is 32-bit in-process COM; never attach a 64-bit Python interpreter to `multisim-mcp` COM simulation.

---

## MCP & CLI Contract

### 1. Install (Windows 32-bit Worker for Full Live COM + Vision)
```powershell
py -3.12-32 -m venv .venv32
.\.venv32\Scripts\pip install "multisim-lab-kit[mcp] @ git+https://github.com/pcchbdhwu/multisim-lab-kit.git"
```

### 2. Install as Agent Skill / Antigravity Plugin
```bash
# Claude Code / Cursor / Codex / Antigravity skills CLI:
npx skills add pcchbdhwu/multisim-lab-kit

# Google Antigravity IDE plugin CLI:
agy plugin install https://github.com/pcchbdhwu/multisim-lab-kit
```

### 3. Copy-Paste MCP Server Config (`claude_desktop_config.json` / `mcp_config.json`)
```json
{
  "mcpServers": {
    "multisim": {
      "command": "C:/path/to/.venv32/Scripts/multisim-lab-mcp.exe",
      "args": [],
      "env": {
        "MULTISIM_MCP_DISCOVERY": "search"
      }
    }
  }
}
```

### 4. Copy-Paste Prompt for Your AI Agent
```text
Use the multisim MCP server in 3-step discovery mode (ms_search_tools -> ms_describe_tool -> ms_call_tool).
First call circuit_lab_guidance for a 2 kHz RC driving-point impedance experiment (CH A = 10 Vpp, CH B = 92 mVpp) to get exact 1-2-5 oscilloscope scales and transient step bounds, then run the simulation and verify Vpp, RMS, and signed phase with osc_analyze.
```

### 5. Exit Code Contract

| Exit Code | Meaning | Agent Action |
| :---: | :--- | :--- |
| `0` | Verification / analysis / MCP command succeeded (`ok: true`) | Proceed and cite JSON metrics + SHA-256 artifact receipt |
| `1` | Deterministic validation gate failed (e.g., clipped trace, readback mismatch, crossing wires) | Inspect `problems[]` in JSON output and adjust scale/layout |
| `3` | `HANDOFF_NEEDED` — Desktop focus lease paused due to user cursor/keyboard activity, D3D fullscreen lock, or missing authorization | Stop GUI automation immediately and ask the human before resuming |

---

## Reproducible Verification

```bash
python -B tests/test_p2_acceptance.py          # 33/33 offline acceptance & fail-closed lease checks (Windows)
python -B -m unittest tests/test_core_unit.py  # Cross-platform waveform, 14.0 manifest & 3-tool shell checks
```

## License & Attribution

Released under the [MIT License](./LICENSE). Companion toolkit to [`yxy050208/multisim-mcp`](https://github.com/yxy050208/multisim-mcp) (MIT) — see [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md).
