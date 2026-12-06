# `multisim-lab-kit`

**Virtual Oscilloscope Vision Verification, 93→3 Non-Deadlocking MCP Discovery Shell & Fail-Closed Win32 Focus Lease Toolkit for NI Multisim**  
*面向 NI Multisim 的虚拟示波器像素级闭环核验、93→3 零死锁 MCP 检索壳与防抢焦桌面租约实验套件*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Platform: Windows 32-bit Worker](https://img.shields.io/badge/Multisim_COM-32--bit_Python-0078D6.svg)](#architecture--bitness-rule)
[![Impedance Accuracy](https://img.shields.io/badge/%7CZ%7C_Max_Error-0.024%25-16a34a.svg)](./examples/driving_point_impedance_sample.md)

> Built as a battle-tested companion toolkit on top of [`yxy050208/multisim-mcp`](https://github.com/yxy050208/multisim-mcp) (MIT). Solves the concrete real-world gaps encountered when AI agents run university EE labs and analog circuit verification against live NI Multisim 14.0–14.3 instances.

---

## 5 Real-World Problems This Kit Solves / 解决的五大真实痛点

1. **93-Tool Context Bloat & Single-Thread COM Self-Deadlock (`multisim_serve_experiment.py`)**
   - Exposing ~93 raw MCP tool schemas burns tens of thousands of prompt tokens per turn, while naively wrapping async tools inside a single-threaded 32-bit COM worker deadlocks the worker against itself.
   - **Fix**: Exposes **only 3 discovery entrypoints** (`ms_search_tools` → `ms_describe_tool` → `ms_call_tool`, cutting schema overhead by **96%**) using `com_serialized=False` + a dedicated `ms-call-bridge` coroutine thread so inner COM-serialized tools never self-block. Set `MULTISIM_MCP_DISCOVERY=full` anytime to flatten all tools for debugging.

2. **"CSV Exists, But the Native Virtual Oscilloscope Is Blank, Flatlined, or Clipped" (`instrument_probe.py`, `instrument_configure.py`, `instrument_set.py`)**
   - Standard COM simulation exports backend SPICE CSVs, but university EE lab reports require **authentic `#32770` Virtual Oscilloscope (`XSC1`) Dual-Trace (`Y/T`) and Lissajous (`A/B`) screenshots** with readable divisions, cursors, and unclipped waveforms.
   - **Fix**:
     - Adaptive dark-pixel plot-region detector (`_plot_region`) invariant to window resize and DPI scaling;
     - **Color-agnostic row-band clustering (`measure_bands`)** — fixes Multisim's notorious restored-panel quirk where both Channel A and Channel B render in red;
     - Automated `1-2-5` knob planner (`scope_plan.py`) + exact control readback (`Time/Div`, `V/Div`, `Y-pos`, `Single` trigger) verifying trace span lands cleanly within **30%–85%** of screen height.

3. **Dual-Trace vs. Lissajous Cross-Verification to `0.024%` (`osc_analyze.py`, `render_readme.py`)**
   - Sub-sample linear zero-crossing interpolation computes settled `Vpp`, `RMS`, frequency, signed `Y/T` phase, and `A/B` Lissajous phase magnitude (`waveform_metrics.v1`).
   - Verified across 8 RC driving-point impedance operating points (`500 Hz` – `10 kHz`): **max `|Z|` relative error `0.024%`, max phase absolute error `0.012°`** (see [`examples/driving_point_impedance_sample.md`](./examples/driving_point_impedance_sample.md)).

4. **Fail-Closed Win32 Focus Lease — Zero Mouse Fighting (`desktop_lease.py`, `win32_window_helper.py`)**
   - GUI automation is unusable if it steals focus while you type, move the mouse, or run a fullscreen D3D game.
   - **Fix**: Every Win32 step verifies `hwnd + PID + process creation timestamp`, checks fullscreen D3D / external lock state, and monitors physical cursor coordinates + `GetLastInputInfo()`. Any human mouse/keyboard movement immediately transitions the lease to `PAUSED` without ever fighting to reclaim focus. Also cleans Multisim `#32770` Master Database popups while strictly protecting `#32770` virtual instrument panels (`XSC`, `XMM`, `XBP`).

5. **Multisim 14.0 Backward Compatibility & Schematic Layout Gate (`make_manifest_140.py`, `layout_gate.py`, `extract_instrument.py`)**
   - Many university computer labs still run **Multisim 14.0** rather than 14.3. `make_manifest_140.py` derives local `14.0` compatibility manifests from your licensed install without redistributing proprietary NI XMLs, while `layout_gate.py` & `masters/*.json` enforce net-crossing and label-overlap gates.

---

## Architecture & Bitness Rule / 架构与 32 位铁律

NI Multisim's COM Automation server (`MSInterface.dll`) is **32-bit in-process**. Always run the MCP server worker under **32-bit Python on Windows** (`python-32bit`), while offline analysis (`osc_analyze.py`, `scope_plan.py`, unit tests) works on both 32-bit and 64-bit Python.

```text
MCP Client (Claude Code / Codex / Antigravity)
   │  stdio (only 3 schemas: ms_search_tools / ms_describe_tool / ms_call_tool)
   ▼
multisim_serve_experiment.py  (ms-call-bridge thread + circuit_lab_guidance)
   ├──► multisim-mcp (32-bit COM SPICE netlist & schematic engine)
   └──► multisim-lab-kit
         ├── desktop_lease.py + win32_window_helper.py (DPI-aware, fail-closed lease)
         ├── scope_plan.py + instrument_set.py         (1-2-5 scale & exact readback)
         ├── instrument_probe.py                       (dark-region & trace-band vision gate)
         └── osc_analyze.py + p2_accept.py             (0.024% metrics & 8-point validator)
```

---

## Quick Start / 快速上手

### 1. Install in a 32-bit Python Virtual Environment
```powershell
# Using a 32-bit Python 3.10–3.12 interpreter on Windows:
py -3.12-32 -m venv .venv32
.\.venv32\Scripts\pip install -r requirements.txt multisim-mcp
```

### 2. Register the 3-Tool Discovery MCP Server
```json
{
  "mcpServers": {
    "multisim": {
      "command": "C:/path/to/.venv32/Scripts/python.exe",
      "args": ["C:/path/to/multisim-lab-kit/multisim_serve_experiment.py"],
      "env": {
        "MULTISIM_MCP_DISCOVERY": "search"
      }
    }
  }
}
```
- Workflow inside any agent: `ms_search_tools(query="spice")` → `ms_describe_tool(tool_name="run_spice_netlist")` → `ms_call_tool(...)`.
- Built-in EE lab advisor tool: `circuit_lab_guidance(query="2.5 策动点阻抗", frequency_hz=2000, channel_a_vpp=10.0, channel_b_vpp=0.092)` returns `1-2-5` `Time/Div`, `V/Div`, transient max step, and layout checks.

### 3. Standalone CLI Examples

**Analyze a Dual-Channel CSV Trace (Vpp, RMS, Freq, Signed Phase):**
```powershell
python osc_analyze.py --csv trace.csv --col-time 0 --col-a 1 --col-b 2
```

**Read-Only Oscilloscope Panel Vision Check (No Input Injection):**
```powershell
python instrument_probe.py --pid <multisim_pid> --shot ./shots/xsc1.png --json ./shots/probe.json
```

**Enable Multisim 14.0 Compatibility Manifest (Local Licensed Install):**
```powershell
.\.venv32\Scripts\python make_manifest_140.py
```

**Authorized Single-Point Oscilloscope Auto-Scale & Capture (Fail-Closed Lease):**
```powershell
$env:MULTISIM_DESKTOP_AUTHORIZED = "1"
$env:MULTISIM_STANDALONE_UNLOCKED = "1"   # Checks native Windows D3D fullscreen state; pauses on user input
python p2_probe.py --project circuit1_RC_500Hz.ms14 --out out.json --shots ./shots --mode separated
```

---

## Run Offline Tests / 离线回归测试

Runs without launching NI Multisim or injecting any real mouse/keyboard events:

```powershell
python tests/test_p2_acceptance.py
python -m unittest tests/test_core_unit.py -v
```

---

## Acknowledgements & License

- Released under the [MIT License](./LICENSE).
- Gratefully builds upon the [MIT-licensed `yxy050208/multisim-mcp`](https://github.com/yxy050208/multisim-mcp) project—see [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md) for full attribution details.
