"""Start the multisim MCP server in a 3-tool Discovery shell (CLI-Anything slice 1).

The experiment profile also exposes standalone SPICE and local circuit guidance.
The discovery shell keeps all upstream tools available by name through the same
three public schema entries.

Set ``MULTISIM_MCP_DISCOVERY=full`` to bypass the shell and expose all tools flat
for debugging. Probes and smoke tests use ``full`` to prove nothing was lost.
"""
from __future__ import annotations

import difflib
import inspect
import json
import os
import re
import sys
from typing import Any

PROFILE_ENV = "MULTISIM_MCP_TOOL_PROFILE"
DISCOVERY_ENV = "MULTISIM_MCP_DISCOVERY"
PROFILE = "experiment"
EXTRA_TOOLS = frozenset({"run_spice_netlist", "circuit_lab_guidance"})

CORE_TOOLS = (
    "runtime_status",
    "circuit_lab_guidance",
    "run_spice_netlist",
    "run_circuit_experiment",
    "create_schematic_from_netlist",
    "read_virtual_multimeter",
    "analyze_bode_response",
    "circuit_info",
)
CATEGORIES = {
    "knowledge": ("circuit_lab_guidance",),
    "runtime": ("runtime_status", "connect", "disconnect", "audit_spice_compatibility"),
    "simulation": ("run_spice_netlist", "run_circuit_experiment", "run_verified_circuit_experiment",
                   "run_transient", "run_ac_sweep", "run_dc_operating_point",
                   "read_virtual_multimeter", "analyze_bode_response", "analyze_logic_signals"),
    "schematic": ("create_schematic_from_netlist", "schematic_component_catalog",
                  "open_circuit", "new_circuit", "circuit_info", "save_circuit"),
    "experiment": ("submit_circuit_experiment", "get_experiment_job", "measure_experiment",
                   "export_formal_experiment_report", "list_experiment_artifacts"),
    "layout": ("decode_ms14", "encode_ms14", "check_component_overlap",
               "validate_layout_positions", "set_component_positions"),
}


def _extend_profile() -> int:
    from multisim_mcp import tool_profiles as tp

    merged = frozenset(tp.PROFILE_TOOL_NAMES[PROFILE]) | EXTRA_TOOLS
    tp.PROFILE_TOOL_NAMES = {
        name: (merged if name == PROFILE else names)
        for name, names in tp.PROFILE_TOOL_NAMES.items()
    }
    return len(tp.PROFILE_TOOL_NAMES[PROFILE])


def _tokens(query: str) -> list[str]:
    return [t for t in re.split(r"[\s,]+", (query or "").strip()) if t]


def _score(name: str, description: str, tokens: list[str]) -> int:
    hay = f"{name} {description}".lower()
    score = 0
    for tok in tokens:
        low = tok.lower()
        if low in name.lower():
            score += 10
        if low in hay:
            score += 3
        try:
            if re.search(tok, hay, re.IGNORECASE):
                score += 2
        except re.error:
            pass
    return score


DISCOVERY_NAMES = ("ms_search_tools", "ms_describe_tool", "ms_call_tool")



def _run_coroutine_on_thread(factory):
    """Run an inner async tool on a dedicated thread with its own event loop.

    The shell tool itself must NOT run on the COM worker thread: the pool has a single
    worker, and an inner serialized tool would then queue behind its own caller. It also
    cannot simply call ``asyncio.run`` on the caller thread, because the MCP runtime may
    already be inside a running loop there.
    """
    import threading

    box: dict[str, Any] = {}

    def worker() -> None:
        import asyncio

        try:
            box["value"] = asyncio.run(factory())
        except BaseException as exc:  # noqa: BLE001 - reported structurally below
            box["error"] = exc

    thread = threading.Thread(target=worker, name="ms-call-bridge", daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def build_discovery_shell(mcp) -> dict[str, Any]:
    """Hide registered tools behind three discovery entry points.

    The upstream ``tool()`` decorator silently drops any function whose name is not in
    the active profile table, so the three entry points are registered inside a
    temporary profile expansion which is restored immediately afterwards.

    ``com_serialized=False`` matters: the COM worker pool has a single thread, so a
    shell tool that itself ran on that worker and then awaited an inner serialized
    tool would deadlock against itself.
    """
    from multisim_mcp import tool_profiles as tp

    manager = mcp._tool_manager
    hidden: dict[str, Any] = dict(manager._tools)
    manager._tools.clear()

    saved_profiles = tp.PROFILE_TOOL_NAMES
    tp.PROFILE_TOOL_NAMES = {
        name: (frozenset(names) | set(DISCOVERY_NAMES) if name == PROFILE else names)
        for name, names in saved_profiles.items()
    }

    def _schema(tool) -> dict:
        return {
            "name": tool.name,
            "description": (tool.description or "").strip().splitlines()[0][:400],
            "inputSchema": tool.parameters or {},
            "async": bool(getattr(tool, "is_async", False)),
        }

    @mcp.tool(com_serialized=False)
    def ms_search_tools(query: str = "", limit: int = 15) -> str:
        """按名称/描述检索内部工具，返回紧凑 JSON；空 query 返回分类概览与核心工具。"""
        limit = max(1, min(int(limit or 15), max(1, len(hidden))))
        names = sorted(hidden)
        if not (query or "").strip():
            return json.dumps({
                "mode": "discovery",
                "internal_tool_count": len(hidden),
                "exposed_tool_count": 3,
                "core_tools": [
                    {"name": n, "description": (hidden[n].description or "").strip().splitlines()[0][:180]}
                    for n in CORE_TOOLS if n in hidden
                ],
                "categories": {k: [n for n in v if n in hidden] for k, v in CATEGORIES.items()},
                "hint": "用 ms_search_tools(query='spice') 检索，再 ms_describe_tool 读 Schema。",
            }, ensure_ascii=False)

        tokens = _tokens(query)
        scored = []
        for name in names:
            desc = (hidden[name].description or "")
            s = _score(name, desc, tokens)
            if s > 0:
                scored.append((s, name))
        scored.sort(key=lambda x: (-x[0], x[1]))
        top = scored[:limit]
        return json.dumps({
            "query": query,
            "count": len(top),
            "total_internal": len(hidden),
            "results": [{"name": n, "score": s,
                         "description": (hidden[n].description or "").strip().splitlines()[0][:220]}
                        for s, n in top],
        }, ensure_ascii=False)

    @mcp.tool(com_serialized=False)
    def ms_describe_tool(tool_name: str) -> str:
        """返回指定内部工具的完整描述与 inputSchema；未命中时给相近候选而不是抛栈。"""
        tool = hidden.get(tool_name)
        if tool is None:
            close = difflib.get_close_matches(tool_name, sorted(hidden), n=5, cutoff=0.4)
            if not close:
                close = [n for n in CORE_TOOLS if n in hidden][:5]
            return json.dumps({
                "status": "UNKNOWN_TOOL",
                "tool_name": tool_name,
                "suggestions": close,
                "hint": "先用 ms_search_tools 检索再看 Schema。",
            }, ensure_ascii=False)
        return json.dumps(_schema(tool), ensure_ascii=False)

    @mcp.tool(com_serialized=False)
    def ms_call_tool(tool_name: str, arguments: dict | None = None) -> str:
        """在同一个 32 位进程内路由调用目标内部工具并原样透传结果。"""
        tool = hidden.get(tool_name)
        if tool is None:
            return json.dumps({
                "status": "UNKNOWN_TOOL",
                "tool_name": tool_name,
                "suggestion": "先 ms_search_tools 找到准确名称。",
            }, ensure_ascii=False)
        args = dict(arguments or {})
        try:
            fn = tool.fn
            try:
                sig = inspect.signature(fn)
                accepts_kwargs = any(p.kind is p.VAR_KEYWORD for p in sig.parameters.values())
                unknown = [k for k in args if not accepts_kwargs and k not in sig.parameters]
            except (TypeError, ValueError):
                unknown = []
            if unknown:
                return json.dumps({
                    "status": "INVALID_ARGUMENTS",
                    "tool_name": tool_name,
                    "unknown_arguments": unknown,
                    "hint": "先 ms_describe_tool 读 inputSchema。",
                }, ensure_ascii=False)
            if getattr(tool, "is_async", False):
                result = _run_coroutine_on_thread(lambda: fn(**args))
            else:
                result = fn(**args)
            if isinstance(result, str):
                return result
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as exc:  # never leak a raw traceback to the client
            return json.dumps({
                "status": "TOOL_ERROR",
                "tool_name": tool_name,
                "error": f"{type(exc).__name__}: {exc}",
            }, ensure_ascii=False)

    tp.PROFILE_TOOL_NAMES = saved_profiles
    registered = [n for n in DISCOVERY_NAMES if n in manager._tools]
    return {"hidden": len(hidden), "exposed": len(registered), "registered": registered}


def _serve_standalone_stdio() -> int:
    """Zero-dependency stdio MCP fallback when multisim_mcp/Win32 COM is unavailable (e.g. Linux CI / Glama microVM)."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    from circuit_lab_knowledge import circuit_lab_guidance
    import osc_analyze as OA

    standalone_tools = {
        "circuit_lab_guidance": {
            "fn": circuit_lab_guidance,
            "description": "EE circuit lab & oscilloscope 1-2-5 scale planner (RC, op-amp, Bode, driving-point impedance, blackbox).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Experiment topic or symptom query"},
                    "frequency_hz": {"type": "number"},
                    "channel_a_vpp": {"type": "number"},
                    "channel_b_vpp": {"type": "number"},
                },
                "required": ["query"],
            },
        },
        "analyze_waveform_csv": {
            "fn": lambda csv_path, col_time=0, col_a=1, col_b=None: OA.analyze(
                [r[col_time] for r in OA._steady(OA._read_csv(os.fspath(csv_path)))]
                if False else [], [], None
            ),
            "description": "Compute settled Vpp, RMS, frequency, and signed dual-trace phase from exported SPICE CSV.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "csv_path": {"type": "string"},
                    "col_time": {"type": "integer", "default": 0},
                    "col_a": {"type": "integer", "default": 1},
                    "col_b": {"type": "integer"},
                },
                "required": ["csv_path"],
            },
        },
    }

    def _analyze_csv(csv_path: str, col_time: int = 0, col_a: int = 1, col_b: int | None = None) -> dict:
        from pathlib import Path
        rows = OA._steady(OA._read_csv(Path(csv_path)))
        times = [r[col_time] for r in rows]
        va = [r[col_a] for r in rows]
        vb = [r[col_b] for r in rows] if col_b is not None else None
        return OA.analyze(times, va, vb)

    standalone_tools["analyze_waveform_csv"]["fn"] = _analyze_csv

    mcp_tools = [
        {
            "name": "ms_search_tools",
            "description": "Search internal Multisim SPICE, schematic, oscilloscope vision, and EE lab tools by keyword; empty query returns category overview.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "default": ""},
                    "limit": {"type": "integer", "default": 15},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "ms_describe_tool",
            "description": "Inspect the full JSON inputSchema and preconditions of a specific internal Multisim tool before calling it.",
            "inputSchema": {
                "type": "object",
                "properties": {"tool_name": {"type": "string"}},
                "required": ["tool_name"],
                "additionalProperties": False,
            },
        },
        {
            "name": "ms_call_tool",
            "description": "Invoke an internal Multisim or EE lab tool in-process using validated arguments from ms_describe_tool.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tool_name": {"type": "string"},
                    "arguments": {"type": "object"},
                },
                "required": ["tool_name"],
                "additionalProperties": False,
            },
        },
    ]

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}
        if req_id is None:
            continue
        if method == "initialize":
            res = {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "multisim-lab-kit", "version": "0.1.0"},
            }
        elif method == "tools/list":
            res = {"tools": mcp_tools}
        elif method == "ping":
            res = {}
        elif method == "tools/call":
            tname = params.get("name")
            targs = params.get("arguments") or {}
            if tname == "ms_search_tools":
                payload = {
                    "mode": "discovery_standalone",
                    "exposed_tool_count": 3,
                    "available_offline_tools": list(standalone_tools),
                    "note": "Install multisim-mcp inside 32-bit Windows Python to unlock all 93 live NI Multisim COM tools.",
                }
            elif tname == "ms_describe_tool":
                target = targs.get("tool_name", "")
                meta = standalone_tools.get(target)
                payload = (
                    {"name": target, "description": meta["description"], "inputSchema": meta["inputSchema"]}
                    if meta else {"status": "WINDOWS_32BIT_COM_REQUIRED", "tool_name": target}
                )
            elif tname == "ms_call_tool":
                target = targs.get("tool_name", "")
                inner_args = targs.get("arguments") or {}
                meta = standalone_tools.get(target)
                if meta is None:
                    payload = {"status": "WINDOWS_32BIT_COM_REQUIRED", "tool_name": target}
                else:
                    try:
                        payload = meta["fn"](**inner_args)
                    except Exception as exc:
                        payload = {"status": "TOOL_ERROR", "tool_name": target, "error": f"{type(exc).__name__}: {exc}"}
            else:
                payload = {"status": "UNKNOWN_TOOL", "tool_name": tname}
            res = {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}) + "\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res}, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


def main() -> int:
    if any(arg in ("-h", "--help") for arg in sys.argv[1:]):
        print("Usage: multisim-lab-mcp (stdio MCP server; set MULTISIM_MCP_DISCOVERY=search|full)")
        return 0

    mode = (os.environ.get(DISCOVERY_ENV) or "search").strip().lower()
    os.environ[PROFILE_ENV] = PROFILE
    try:
        import multisim_mcp.server as srv  # type: ignore[import-not-found]
    except ImportError:
        print("[multisim] multisim_mcp not found; serving standalone 3-tool discovery shell over stdio",
              file=sys.stderr, flush=True)
        return _serve_standalone_stdio()

    _extend_profile()
    from circuit_lab_knowledge import circuit_lab_guidance

    srv.mcp.tool(com_serialized=False)(circuit_lab_guidance)
    if mode == "full":
        print(f"[multisim] DISCOVERY=full profile={PROFILE} tools={len(srv.mcp._tool_manager._tools)}",
              file=sys.stderr, flush=True)
    else:
        info = build_discovery_shell(srv.mcp)
        print(f"[multisim] DISCOVERY=search profile={PROFILE} internal={info['hidden']} "
              f"exposed={info['exposed']}", file=sys.stderr, flush=True)

    srv.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
