---
trigger: model_decision
description: Mandatory 32-bit COM bitness, 3-step MCP discovery, and fail-closed Win32 focus lease guardrails when automating NI Multisim circuits or virtual oscilloscopes.
---

# Multisim Agent Operating Rules

## Entrypoints & Bitness Invariant
- MCP stdio server: `multisim_serve_experiment.py` (installed CLI: `multisim-lab-mcp`).
- Offline CLIs: `osc_analyze.py` (`osc-analyze`), `instrument_probe.py` (`multisim-probe`), `make_manifest_140.py` (`multisim-manifest-140`), `masters.py` (`multisim-master-check`).
- **32-Bit Windows COM Rule**: Live NI Multisim `MSInterface.dll` simulation via `multisim-mcp` MUST run in a 32-bit Windows Python venv. Never invoke COM tools from 64-bit Python.

## Mandatory MCP Call Sequence
1. Call `ms_search_tools(query="...")` first.
2. Call `ms_describe_tool(tool_name="...")` to read `inputSchema`.
3. Call `ms_call_tool(tool_name="...", arguments={...})` with exact schema keys only.

## Verification Commands
- Cross-platform unit & packaging tests: `python -B -m unittest discover -s tests -p "test_core_*.py" -v`
- Windows acceptance & fail-closed Win32 lease suite (33 checks, no Multisim required): `python -B tests/test_p2_acceptance.py`

## Safety & Focus Lease Guardrails
- Keep `stdout` strictly JSON-RPC when running `multisim_serve_experiment.py` (all diagnostics go to `stderr`).
- Never bypass `DesktopLease` (`desktop_lease.py`), never call process-wide kill by image name, and stop immediately (`exit 3` / `HANDOFF_NEEDED`) if the user moves the mouse or holds focus.
