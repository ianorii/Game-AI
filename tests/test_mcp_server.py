"""
tests/test_mcp_server.py - Suite Test End-to-End Server MCP (M2, mcp==2.3.0).

Di-skip otomatis bila paket `mcp` belum terpasang (menjamin game & suite lama tetap lulus
di Python sistem tanpa dependensi `mcp`). Di `.venv` dengan `mcp==2.3.0`, seluruh test a..f
dijalankan melawan server StreamableHTTP nyata pada port acak (ephemeral port=0).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

import pygame

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"

pygame.init()

HAS_MCP = importlib.util.find_spec("mcp") is not None

if HAS_MCP:
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from agents.scripted_host import DEFAULT_SCRIPT_PLANS, run_scripted_mcp_session
    from mcp_bridge import BRIDGE_CONFIG
    from mcp_server import MCPGameServer
    from tests.test_mcp_bridge import _build_headless_env


@unittest.skipUnless(HAS_MCP, "paket `mcp` tidak terpasang; test M2 dilewati")
class TestMCPServerM2(unittest.TestCase):
    def test_a_and_b_list_tools_schema_isolation_and_bad_endpoint(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        try:
            async def _check():
                async with streamable_http_client(srv.endpoint_url("farmer")) as (rs, ws_s):
                    async with ClientSession(rs, ws_s) as sess:
                        await sess.initialize()
                        f_listed = await sess.list_tools()

                async with streamable_http_client(srv.endpoint_url("miller")) as (rs, ws_s):
                    async with ClientSession(rs, ws_s) as sess:
                        await sess.initialize()
                        m_listed = await sess.list_tools()

                async with httpx.AsyncClient() as client:
                    bad_shop = await client.post(f"http://127.0.0.1:{srv.port}/shopkeeper", json={})
                    bad_unk = await client.post(f"http://127.0.0.1:{srv.port}/unknown", json={})
                return f_listed.tools, m_listed.tools, bad_shop.status_code, bad_unk.status_code

            f_tools, m_tools, code_shop, code_unk = asyncio.run(_check())
            self.assertEqual([t.name for t in f_tools], ["get_state", "run_skill", "post_message", "submit_price_stance"])
            self.assertEqual([t.name for t in m_tools], ["get_state", "run_skill", "post_message", "submit_price_stance"])

            # Field `reason` harus PERTAMA pada semua tool tulis
            for t_list in (f_tools, m_tools):
                for t in t_list:
                    if t.name != "get_state":
                        prop_keys = list((t.input_schema.get("properties") or {}).keys())
                        self.assertGreater(len(prop_keys), 0)
                        self.assertEqual(prop_keys[0], "reason", f"{t.name}: {prop_keys}")
                        self.assertIn("reason", t.input_schema.get("required", []))

            # Enum isolasi skill per peran
            f_skill_enum = f_tools[1].input_schema["properties"]["name"]["enum"]
            m_skill_enum = m_tools[1].input_schema["properties"]["name"]["enum"]
            self.assertEqual(f_skill_enum, ["manage_farm", "care_animals"])
            self.assertEqual(m_skill_enum, ["mill_cycle"])

            # Endpoint /shopkeeper & /unknown ditolak 404
            self.assertEqual(code_shop, 404)
            self.assertEqual(code_unk, 404)
        finally:
            srv.stop()

    def test_c_get_state_valid_run_skill_and_session_survives_error(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        bridge.start_contract()
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        try:
            res_holder = {}
            err_holder = []

            def _client_thread():
                try:
                    async def _run():
                        async with streamable_http_client(srv.endpoint_url("farmer")) as (rs, ws_s):
                            async with ClientSession(rs, ws_s) as sess:
                                await sess.initialize()
                                st1 = await sess.call_tool("get_state", {})
                                bad = await sess.call_tool(
                                    "run_skill",
                                    {"reason": "coba giling gandum", "name": "mill_cycle"},
                                )
                                ok_sk = await sess.call_tool(
                                    "run_skill",
                                    {"reason": "panen lobak batch 1", "name": "manage_farm"},
                                )
                                st2 = await sess.call_tool("get_state", {})
                                return st1, bad, ok_sk, st2

                    res_holder["out"] = asyncio.run(_run())
                except BaseException as exc:
                    err_holder.append(exc)

            th = threading.Thread(target=_client_thread, daemon=True)
            th.start()
            dt = 0.05
            for _ in range(120):
                clock.update(dt)
                world_step = getattr(ws, "update", None)
                if callable(world_step):
                    world_step(dt)
                for n in (farmer, miller, shopkeeper):
                    n.update(dt, clock=clock, hero=None, game_map=None)
                bridge.step(dt)
                if not th.is_alive():
                    break
                time.sleep(0.005)
            th.join(timeout=2.0)

            self.assertFalse(err_holder, f"Client error: {err_holder}")
            st1, bad, ok_sk, st2 = res_holder["out"]

            p_st1 = json.loads(st1.content[0].text)
            self.assertFalse(st1.is_error)
            self.assertTrue(p_st1["ok"])
            self.assertIn("seq", p_st1["result"])
            self.assertIn("player_orders", p_st1["result"])
            self.assertNotIn("BANTING", str({k: v for k, v in p_st1["result"]["price_game"].items() if k != "payoff_matrix"}))

            p_bad = json.loads(bad.content[0].text)
            self.assertTrue(bad.is_error)
            self.assertFalse(p_bad["ok"])
            self.assertEqual(p_bad["error_type"], "skill_not_allowed")
            self.assertIn("hint", p_bad)

            # Sesi tetap hidup pasca error tool!
            p_ok = json.loads(ok_sk.content[0].text)
            self.assertFalse(ok_sk.is_error)
            self.assertTrue(p_ok["ok"])
            self.assertEqual(p_ok["result"]["status"], "accepted")

            p_st2 = json.loads(st2.content[0].text)
            self.assertTrue(p_st2["ok"])
            self.assertGreater(farmer.crops_harvested + (1 if farmer.status != "IDLE" else 0), 0)
            self.assertEqual(bridge.connection_status()["farmer"], True)
        finally:
            srv.stop()

    def test_d_and_f_full_three_batches_via_two_scripted_hosts_and_latency(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        try:
            bridge.start_contract()
            results = {}
            errors = []

            def _run_host(role: str):
                try:
                    results[role] = asyncio.run(
                        run_scripted_mcp_session(role, srv.endpoint_url(role), poll_interval=0.01, max_wall_sec=90.0)
                    )
                except BaseException as exc:
                    errors.append((role, exc))

            tf = threading.Thread(target=_run_host, args=("farmer",), daemon=True)
            tm = threading.Thread(target=_run_host, args=("miller",), daemon=True)
            tf.start()
            tm.start()

            dt = 0.05
            pump_times_ms = []
            while contract.state != "COMPLETE" and clock.elapsed < 220.0:
                t0 = time.perf_counter()
                bridge.executor.pump()
                pump_times_ms.append((time.perf_counter() - t0) * 1000.0)
                clock.update(dt)
                ws.update(dt)
                for n in (farmer, miller, shopkeeper):
                    n.update(dt, clock=clock, hero=None, game_map=None)
                bridge.step(dt)
                time.sleep(0.001)

            tf.join(timeout=5.0)
            tm.join(timeout=5.0)

            self.assertFalse(errors, f"MCP host error: {errors}")
            self.assertEqual(contract.state, "COMPLETE")
            self.assertEqual(contract.price_war.cumulative_payoffs, {"farmer": 15, "miller": 15})
            self.assertEqual(contract.betrayals_by_role, {"farmer": 1, "miller": 0})
            self.assertEqual(contract.ledger.tasks["A3"].status, "DONE")

            # Tidak ada fallback/auto karena kedua host aktif penuh
            logs = contract.get_logs()
            self.assertFalse(any(e["source"] in ("fallback", "auto") for e in logs))

            sorted_pump = sorted(pump_times_ms)
            pump_p95 = sorted_pump[int(0.95 * (len(sorted_pump) - 1))]
            self.assertLess(pump_p95, 5.0)

            all_rtts = results["farmer"]["rtts_ms"] + results["miller"]["rtts_ms"]
            all_rtts.sort()
            rtt_p50 = all_rtts[len(all_rtts) // 2]
            rtt_p95 = all_rtts[int(0.95 * (len(all_rtts) - 1))]
            print(
                f"[M2 BENCH] sim_elapsed={clock.elapsed:.2f}s pump_p95={pump_p95:.4f}ms "
                f"rtt_p50={rtt_p50:.2f}ms rtt_p95={rtt_p95:.2f}ms calls={len(all_rtts)}"
            )
        finally:
            srv.stop()

    def test_e_rate_limit_game_busy_disconnect_and_clean_stop(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        bridge.start_contract()
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        try:
            # 1. too_many_calls (>10 write calls dalam 10s)
            box = {}

            def _spam():
                async def _run():
                    async with streamable_http_client(srv.endpoint_url("farmer")) as (rs, ws_s):
                        async with ClientSession(rs, ws_s) as sess:
                            await sess.initialize()
                            outs = []
                            for i in range(11):
                                res = await sess.call_tool(
                                    "post_message",
                                    {"reason": f"spam {i}", "to": "ALL", "content": f"msg {i}"},
                                )
                                outs.append((res.is_error, json.loads(res.content[0].text)))
                            return outs

                box["spam"] = asyncio.run(_run())

            th = threading.Thread(target=_spam, daemon=True)
            th.start()
            for _ in range(120):
                bridge.executor.pump()
                if not th.is_alive():
                    break
                time.sleep(0.005)
            th.join(timeout=2.0)

            self.assertEqual(len(box["spam"]), 11)
            is_err_11, payload_11 = box["spam"][10]
            self.assertTrue(is_err_11)
            self.assertEqual(payload_11["error_type"], "too_many_calls")

            # 2. game_busy via MCP ketika main loop tidak memompa executor
            with mock.patch.dict(BRIDGE_CONFIG, {"CMD_TIMEOUT": 0.05}):
                async def _busy_call():
                    async with streamable_http_client(srv.endpoint_url("miller")) as (rs, ws_s):
                        async with ClientSession(rs, ws_s) as sess:
                            await sess.initialize()
                            return await sess.call_tool(
                                "submit_price_stance",
                                {"reason": "tes macet", "stance": "JAGA"},
                            )

                r_busy = asyncio.run(_busy_call())
                p_busy = json.loads(r_busy.content[0].text)
                self.assertTrue(r_busy.is_error)
                self.assertEqual(p_busy["error_type"], "game_busy")
        finally:
            srv.stop()

    def test_e2_client_disconnect_triggers_fallback_without_breaking_peer(self):
        """Putus klien miller di tengah kontrak -> fallback & auto selesaikan miller, farmer tetap normal."""
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        try:
            bridge.start_contract()
            box = {}

            def _farmer_runner():
                box["f_res"] = asyncio.run(
                    run_scripted_mcp_session("farmer", srv.endpoint_url("farmer"), poll_interval=0.01, max_wall_sec=90.0)
                )

            def _miller_drop():
                async def _drop():
                    async with streamable_http_client(srv.endpoint_url("miller")) as (rs, ws_s):
                        async with ClientSession(rs, ws_s) as sess:
                            await sess.initialize()
                            await sess.call_tool("get_state", {})
                            # Langsung putus sebelum mengerjakan batch 1..3
                asyncio.run(_drop())

            tf = threading.Thread(target=_farmer_runner, daemon=True)
            tm = threading.Thread(target=_miller_drop, daemon=True)
            tf.start()
            tm.start()
            tm.join(timeout=2.0)

            dt = 0.05
            while contract.state != "COMPLETE" and clock.elapsed < 300.0:
                clock.update(dt)
                ws.update(dt)
                for n in (farmer, miller, shopkeeper):
                    n.update(dt, clock=clock, hero=None, game_map=None)
                bridge.step(dt)
                time.sleep(0.001)
            tf.join(timeout=3.0)

            self.assertEqual(contract.state, "COMPLETE")
            logs = contract.get_logs()
            self.assertTrue(any(e["role"] == "miller" and e["source"] == "fallback" for e in logs))
            self.assertFalse(any(e["role"] == "farmer" and e["source"] in ("fallback", "auto") for e in logs))
        finally:
            srv.stop()

    def test_clean_stop_with_open_client_session(self):
        """Menutup server saat klien masih memegang sesi aktif tidak boleh menggantung."""
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        connected = threading.Event()
        release = threading.Event()

        def _holding_client():
            async def _hold():
                try:
                    async with streamable_http_client(srv.endpoint_url("farmer")) as (rs, ws_s):
                        async with ClientSession(rs, ws_s) as sess:
                            await sess.initialize()
                            await sess.call_tool("get_state", {})
                            connected.set()
                            while not release.is_set():
                                await asyncio.sleep(0.05)
                except Exception:
                    pass

            asyncio.run(_hold())

        th = threading.Thread(target=_holding_client, daemon=True)
        th.start()
        self.assertTrue(connected.wait(timeout=3.0))

        t0 = time.perf_counter()
        srv.stop(timeout=1.0)
        elapsed_stop = time.perf_counter() - t0
        release.set()
        th.join(timeout=2.0)
        self.assertLess(elapsed_stop, 4.0)


if __name__ == "__main__":
    unittest.main()

