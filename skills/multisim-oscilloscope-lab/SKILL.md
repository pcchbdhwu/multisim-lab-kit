---
name: multisim-oscilloscope-lab
description: Automate NI Multisim 14.0-14.3 analog/EE circuit experiments, capture unclipped #32770 XSC1 virtual oscilloscope Dual-Trace (Y/T) and Lissajous (A/B) waveforms, cross-verify driving-point impedance and phase to 0.024%, and run 93-to-3 non-deadlocking MCP tool discovery with fail-closed Win32 focus leases. Use whenever the user or task mentions NI Multisim, .ms14 circuits, multisim-mcp, virtual oscilloscope XSC1/XMM1/XBP1 blank or clipped screenshots, both traces rendering red, 1-2-5 Time/Div or V/Div knob planning, Lissajous phase measurement, Multisim 14.0 compatibility, or EE circuit lab reports. Do NOT use for PCB copper routing or Gerber DRC.
license: MIT
compatibility: "Offline CSV/planner & 3-tool MCP discovery work on Python 3.10+ (Windows/Linux/macOS); live NI Multisim COM & Win32 GUI panel capture require Windows with 32-bit Python and licensed NI Multisim 14.0-14.3."
---

# Multisim Oscilloscope & EE Lab Automation (`multisim-lab-kit`)

## 1. Mandatory Execution Rules

1. **32-Bit COM Worker Rule (Windows Live Simulation)**:
   - NI Multisim's `MSInterface.dll` is **32-bit in-process COM**. Live simulation (`multisim-mcp`) MUST run inside a **32-bit Python** virtual environment on Windows (`py -3.12-32 -m venv .venv32`). Offline waveform analysis (`osc_analyze.py`), `1-2-5` scale planning (`circuit_lab_knowledge.py`), and standalone MCP schema discovery work on any 32/64-bit Python.
2. **Strict 3-Step MCP Discovery Protocol (`93 -> 3` Tools)**:
   - Never guess tool names or JSON arguments. Always call in order:
     1. `ms_search_tools(query="spice")` (empty query `""` returns core tools and categories)
     2. `ms_describe_tool(tool_name="run_spice_netlist")` (inspect exact `inputSchema`)
     3. `ms_call_tool(tool_name="...", arguments={...})`
3. **Fail-Closed Win32 Focus Lease (`desktop_lease.py`)**:
   - Read-only panel inspection (`instrument_probe.py`) injects **zero** mouse/keyboard events.
   - Any active GUI knob configuration (`instrument_configure.py`, `p2_probe.py`) requires explicit user authorization (`MULTISIM_DESKTOP_AUTHORIZED=1` + `MULTISIM_STANDALONE_UNLOCKED=1` or `MULTISIM_LOCK_URL`). If the user moves the cursor, presses a key, or enters a fullscreen D3D game, the lease immediately transitions to `PAUSED` (`exit code 3` / `HANDOFF_NEEDED`)—never retry or steal focus back.

## 2. Symptom -> Deterministic Tool Mapping

| Symptom / User Need | Command / Tool | Expected Output |
|---|---|---|
| `multisim-mcp` floods context with 93 schemas or deadlocks COM thread | `multisim-lab-mcp` (`multisim_serve_experiment.py`) | Exposes only 3 discovery tools via `ms-call-bridge` thread (96% fewer schema tokens) |
| `#32770` `XSC1` oscilloscope screenshot is black, flatlined, clipped, or draws both traces red | `python instrument_probe.py --pid <pid> --shot xsc1.png --json probe.json` | Adaptive dark-pixel plot crop + color-agnostic row-band span check (`30%..85%`) |
| Need exact `1-2-5` `Time/Div`, `V/Div`, and transient max step before simulation | `circuit_lab_guidance(query, frequency_hz, channel_a_vpp, channel_b_vpp)` | Deterministic `time_s_per_div`, `channel_a_v_per_div`, `transient_max_step_s` |
| Compute settled `Vpp`, `RMS`, frequency, and signed `Y/T` phase from SPICE CSV | `python osc_analyze.py --csv trace.csv --col-time 0 --col-a 1 --col-b 2` | `waveform_metrics.v1` JSON (`<= 0.024%` impedance error, `<= 0.012 deg` phase error) |
| `multisim-mcp` rejects Multisim `14.0` (`components-14.3.json` only) | `python make_manifest_140.py` | Generates local `components-14.0.json` from user's licensed installation |
| Schematic wires cross unrelated nets or overlap component labels | `python layout_gate.py` / `python masters.py --master rc_rlc_impedance` | Deterministic pass/fail layout audit against reference circuit zones |
