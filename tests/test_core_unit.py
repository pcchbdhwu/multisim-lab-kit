"""Unit tests for waveform analysis, lab scope planner, 14.0 manifest generator, and 3-tool discovery shell."""
from __future__ import annotations

import json
import math
import sys
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT))

import circuit_lab_knowledge as K  # noqa: E402
import make_manifest_140 as M140  # noqa: E402
import multisim_serve_experiment as MSE  # noqa: E402
import osc_analyze as OA  # noqa: E402


class CoreUnitTests(unittest.TestCase):
    def test_osc_analyze_sine_vpp_rms_and_phase(self):
        freq = 2000.0
        phase_deg = -42.6
        phase_rad = math.radians(phase_deg)
        dt = 1.0 / (freq * 200)
        times = [i * dt for i in range(1200)]
        va = [5.0 * math.sin(2 * math.pi * freq * t) for t in times]
        vb = [1.0 * math.sin(2 * math.pi * freq * t + phase_rad) for t in times]
        res = OA.analyze(times[600:], va[600:], vb[600:])
        self.assertAlmostEqual(res["vpp"], 10.0, places=2)
        self.assertAlmostEqual(res["freq_hz"], freq, delta=1.0)
        self.assertAlmostEqual(res["phase_deg"], phase_deg, delta=0.5)

    def test_circuit_lab_guidance_scales_and_layout(self):
        out = K.circuit_lab_guidance(
            "2.5 策动点阻抗 李萨育",
            frequency_hz=2000.0,
            channel_a_vpp=10.0,
            channel_b_vpp=0.092,
            layout_summary={"different_net_crossings": 2, "component_count": 6},
        )
        self.assertEqual(out["course_status"], "builtin_templates")
        self.assertGreaterEqual(len(out["course_matches"]), 1)
        self.assertEqual(out["course_matches"][0]["experiment"], "2.5")
        self.assertEqual(out["scope"]["time_s_per_div"], 0.0001)  # 100 us/Div
        self.assertEqual(out["scope"]["channel_a_v_per_div"], 2.0)  # 2 V/Div
        self.assertEqual(out["scope"]["channel_b_v_per_div"], 0.02)  # 20 mV/Div
        self.assertEqual(out["layout"]["review_status"], "review_routing")

    def test_manifest_140_builder(self):
        src = {
            "multisim_version": "14.3",
            "components": [
                {"family": "resistor", "supported_versions": ["14.3"]},
                {"family": "custom", "supported_versions": ["14.2"]},
            ],
        }
        out = M140.build_manifest_140(src)
        self.assertEqual(out["multisim_version"], "14.0")
        self.assertIn("14.0", out["components"][0]["supported_versions"])
        self.assertNotIn("14.0", out["components"][1]["supported_versions"])

    def test_discovery_shell_with_mock_mcp(self):
        class DummyTool:
            def __init__(self, name, fn, description="", parameters=None, is_async=False):
                self.name = name
                self.fn = fn
                self.description = description
                self.parameters = parameters or {"type": "object", "properties": {}}
                self.is_async = is_async

        class DummyManager:
            def __init__(self, tools):
                self._tools = dict(tools)

        class DummyMCP:
            def __init__(self, tools):
                self._tool_manager = DummyManager(tools)

            def tool(self, com_serialized=True):
                def deco(fn):
                    self._tool_manager._tools[fn.__name__] = DummyTool(
                        fn.__name__, fn, fn.__doc__ or ""
                    )
                    return fn
                return deco

        # Provide stub multisim_mcp.tool_profiles module so offline CI needs no Multisim install
        import types
        stub_pkg = types.ModuleType("multisim_mcp")
        stub_tp = types.ModuleType("multisim_mcp.tool_profiles")
        stub_tp.PROFILE_TOOL_NAMES = {"experiment": frozenset({"runtime_status", "async_echo"})}
        stub_pkg.tool_profiles = stub_tp
        sys.modules["multisim_mcp"] = stub_pkg
        sys.modules["multisim_mcp.tool_profiles"] = stub_tp
        try:
            async def async_echo(msg: str = "hi") -> dict:
                return {"echo": msg}

            mcp = DummyMCP({
                "runtime_status": DummyTool("runtime_status", lambda: {"ok": True}, "Check 32-bit worker status"),
                "async_echo": DummyTool("async_echo", async_echo, "Async coroutine bridge test", is_async=True),
            })
            info = MSE.build_discovery_shell(mcp)
            self.assertEqual(info["hidden"], 2)
            self.assertEqual(info["exposed"], 3)

            tools = mcp._tool_manager._tools
            overview = json.loads(tools["ms_search_tools"].fn(""))
            self.assertEqual(overview["exposed_tool_count"], 3)
            self.assertEqual(overview["internal_tool_count"], 2)

            bad = json.loads(tools["ms_call_tool"].fn("runtime_status", {"bogus": 1}))
            self.assertEqual(bad["status"], "INVALID_ARGUMENTS")

            ok_async = json.loads(tools["ms_call_tool"].fn("async_echo", {"msg": "non-deadlocking"}))
            self.assertEqual(ok_async["echo"], "non-deadlocking")
        finally:
            sys.modules.pop("multisim_mcp.tool_profiles", None)
            sys.modules.pop("multisim_mcp", None)

    def test_bundled_masters_and_standalone_stdio_rpc(self):
        import subprocess
        import masters as M

        ids = M.list_masters()
        self.assertIn("rc_rlc_impedance", ids)
        chk = M.check_master(M.load_master("rc_rlc_impedance"))
        self.assertEqual(chk["status"], "pass")

        # Verify standalone MCP stdio handshake works even without multisim_mcp
        reqs = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ms_call_tool", "arguments": {"tool_name": "circuit_lab_guidance", "arguments": {"query": "2.5 impedance", "frequency_hz": 2000}}}}),
        ]) + "\n"
        proc = subprocess.run(
            [sys.executable, str(KIT / "multisim_serve_experiment.py")],
            input=reqs,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=True,
        )
        lines = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "multisim-lab-kit")
        self.assertEqual(len(lines[1]["result"]["tools"]), 3)
        body = json.loads(lines[2]["result"]["content"][0]["text"])
        self.assertEqual(body["scope"]["time_s_per_div"], 0.0001)


if __name__ == "__main__":
    unittest.main()
