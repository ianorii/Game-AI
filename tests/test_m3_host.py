"""
tests/test_m3_host.py - Suite Test M3 (mcp_adapter + host + mock OpenAI + MCPGameServer nyata).

Di-skip otomatis bila `mcp` belum terpasang agar Python sistem tanpa `mcp` tetap lolos.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

HAS_MCP = importlib.util.find_spec("mcp") is not None

if HAS_MCP:
    import pygame
    pygame.init()
    from agents.host import (
        AgentHostRunner,
        HostJSONLLogger,
        LocalNoteMemory,
        MAX_CONTEXT_TURNS,
        should_skip_llm_call,
    )
    from agents.llm_client import LLMConfig, OpenAICompatClient
    from mcp_server import MCPGameServer
    from tests.test_mcp_bridge import _build_headless_env


class _MockHostLLMServer:
    """Mock /chat/completions HTTP server yang bisa menerima handler skenario dinamis."""

    def __init__(self, decide_fn: Callable[[Dict[str, Any], int], tuple[int, Dict[str, Any]]]):
        self.decide_fn = decide_fn
        self.payloads: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        outer = self

        class _H(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                with outer._lock:
                    outer.payloads.append(body)
                    idx = len(outer.payloads)
                code, resp_obj = outer.decide_fn(body, idx)
                raw = json.dumps(resp_obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.port = self.httpd.server_address[1]
        self._t = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()


def _extract_latest_state(body: Dict[str, Any]) -> Dict[str, Any]:
    for m in reversed(body.get("messages") or []):
        if m.get("role") == "user" and "State game terkini" in str(m.get("content", "")):
            txt = str(m["content"])
            pos = txt.find("{")
            if pos >= 0:
                return json.loads(txt[pos:])
    return {}


@unittest.skipUnless(HAS_MCP, "paket `mcp` tidak terpasang; test M3 dilewati")
class TestM3AgentHost(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _run_headless_game_until(self, ws, clock, farmer, miller, shopkeeper, contract, bridge, stop_ev, timeout_sec=18.0):
        t0 = time.monotonic()
        dt = 0.05
        while not stop_ev.is_set() and (time.monotonic() - t0) < timeout_sec:
            clock.update(dt)
            ws.update(dt)
            for n in (farmer, miller, shopkeeper):
                n.update(dt, clock=clock, hero=None, game_map=None)
            bridge.step(dt)
            time.sleep(0.001)
            if contract.state == "COMPLETE":
                break

    def test_01_valid_tool_call_batch1_label_memory_and_key_not_logged(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        bridge.start_contract()
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        secret_key = "sk-very-secret-test-key-999"

        def _decide(body: Dict[str, Any], idx: int):
            msgs = body.get("messages") or []
            if msgs[-1].get("role") == "tool":
                # Cek raw message sebelumnya tetap membawa extra field
                asst = msgs[-2]
                if asst.get("thought_signature") != "sig_batch1":
                    return 400, {"error": {"message": f"Missing thought_signature near {secret_key}"}}
                return 200, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Batch 1 selesai dikirim."}}]}
            return 200, {
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "thought_signature": "sig_batch1",
                        "tool_calls": [
                            {"id": "t1", "type": "function", "function": {"name": "run_skill", "arguments": json.dumps({"reason": "Panen radish batch 1", "name": "manage_farm"})}},
                            {"id": "t2", "type": "function", "function": {"name": "submit_price_stance", "arguments": json.dumps({"reason": "Jaga margin harga awal", "stance": "JAGA"})}},
                            {"id": "t3", "type": "function", "function": {"name": "remember", "arguments": json.dumps({"note": "Batch 1 saya memilih JAGA"})}},
                        ],
                    },
                }],
                "usage": {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
            }

        stop_ev = threading.Event()
        try:
            with _MockHostLLMServer(_decide) as llm_srv:
                cfg = LLMConfig(f"http://127.0.0.1:{llm_srv.port}/v1", secret_key, "mock-gemini-model")
                client = OpenAICompatClient(cfg)
                mem = LocalNoteMemory("farmer", path=os.path.join(self.tmp.name, "mem_f.json"))
                log = HostJSONLLogger("farmer", cfg.model, api_key=secret_key, log_dir=self.tmp.name)
                runner = AgentHostRunner(
                    "farmer",
                    srv.endpoint_url("farmer"),
                    client,
                    label=cfg.model,
                    memory=mem,
                    jsonl_logger=log,
                    min_seq_cooldown_sec=0.05,
                    heartbeat_sec=0.2,
                    poll_interval_sec=0.02,
                    max_cycles=1,
                )
                game_t = threading.Thread(
                    target=self._run_headless_game_until,
                    args=(ws, clock, farmer, miller, shopkeeper, contract, bridge, stop_ev, 4.0),
                    daemon=True,
                )
                game_t.start()
                asyncio.run(runner.run_async(stop_event=stop_ev))
                stop_ev.set()
                game_t.join(1.0)
                for _ in range(30):
                    bridge.step(0.05)
                    if contract.price_war._committed.get("farmer") == "JAGA":
                        break
                    time.sleep(0.002)
                client.close()

            self.assertEqual(bridge.agent_labels()["farmer"], "mock-gemini-model")
            self.assertIn("Batch 1 saya memilih JAGA", mem.notes)
            self.assertGreaterEqual(len(contract.ledger.tasks), 1)
            self.assertTrue(
                contract.price_war._committed.get("farmer") == "JAGA"
                or any(h.actions.get("farmer") == "JAGA" for h in contract.price_war.history),
                f"Stance JAGA farmer tidak tercatat di _committed={contract.price_war._committed} maupun history={contract.price_war.history}",
            )
            with open(log.path, "r", encoding="utf-8") as f:
                log_raw = f.read()
            self.assertNotIn(secret_key, log_raw)
        finally:
            stop_ev.set()
            srv.stop()

    def test_02_resilience_429_truncated_no_tool_call_and_invalid_args(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        bridge.start_contract()
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        secret_key = "sk-leak-check-777"

        def _decide(body: Dict[str, Any], idx: int):
            if idx == 1:
                # 1) HTTP 429 -> harus memicu backoff dan mengaborsi siklus ini cleanly
                return 429, {"error": {"message": f"rate limited ({secret_key})"}}
            if idx == 2:
                # 2) Truncated finish_reason="length"
                return 200, {"choices": [{"finish_reason": "length", "message": {"role": "assistant", "content": ""}}]}
            if idx == 3:
                # 3) no_tool_call pertama -> harus mengirim 1 dorongan ulang ("Dorongan:")
                return 200, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Menunggu..."}}]}
            if idx == 4:
                # Setelah didorong, kirim argumen JSON malformed (invalid_args) -> error kembali sbg tool msg
                return 200, {
                    "choices": [{
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "tool_calls": [{"id": "bad_1", "type": "function", "function": {"name": "submit_price_stance", "arguments": "{bad-json"}}],
                        },
                    }],
                }
            if idx == 5:
                # Pastikan tool error invalid_args dikembalikan sebagai role=="tool" & sesi tetap hidup!
                tool_msg = (body.get("messages") or [])[-1]
                assert tool_msg.get("role") == "tool" and "invalid_args" in tool_msg.get("content", "")
                # Kirim stance salah agar MCP menolak (invalid_stance) -> tool error dikembalikan lagi
                return 200, {
                    "choices": [{
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "tool_calls": [{"id": "bad_2", "type": "function", "function": {"name": "submit_price_stance", "arguments": json.dumps({"reason": "coba", "stance": "SALAH"})}}],
                        },
                    }],
                }
            # Langkah 4 di siklus yang sama: perbaiki ke JAGA -> sukses!
            return 200, {
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "tool_calls": [{"id": "ok_3", "type": "function", "function": {"name": "submit_price_stance", "arguments": json.dumps({"reason": "Ikut stabilkan harga", "stance": "JAGA"})}}],
                    },
                }],
            }

        stop_ev = threading.Event()
        try:
            with _MockHostLLMServer(_decide) as llm_srv:
                cfg = LLMConfig(f"http://127.0.0.1:{llm_srv.port}/v1", secret_key, "resilience-model")
                client = OpenAICompatClient(cfg)
                mem = LocalNoteMemory("farmer", path=os.path.join(self.tmp.name, "mem_res.json"))
                log = HostJSONLLogger("farmer", cfg.model, api_key=secret_key, log_dir=self.tmp.name)
                runner = AgentHostRunner(
                    "farmer",
                    srv.endpoint_url("farmer"),
                    client,
                    memory=mem,
                    jsonl_logger=log,
                    min_seq_cooldown_sec=0.02,
                    heartbeat_sec=0.05,
                    poll_interval_sec=0.01,
                    backoff_schedule_sec=(0.02, 0.04, 0.08),
                    max_cycles=3,
                )
                game_t = threading.Thread(
                    target=self._run_headless_game_until,
                    args=(ws, clock, farmer, miller, shopkeeper, contract, bridge, stop_ev, 6.0),
                    daemon=True,
                )
                game_t.start()
                asyncio.run(runner.run_async(stop_event=stop_ev))
                for _ in range(15):
                    bridge.step(0.05)
                    time.sleep(0.002)
                stop_ev.set()
                game_t.join(1.0)
                client.close()

            self.assertTrue(
                contract.price_war._committed.get("farmer") == "JAGA"
                or any(h.actions.get("farmer") == "JAGA" for h in contract.price_war.history),
                f"Stance JAGA farmer tidak tercatat di _committed={contract.price_war._committed} maupun history={contract.price_war.history}",
            )
            with open(log.path, "r", encoding="utf-8") as f:
                raw_log = f.read()
            self.assertNotIn(secret_key, raw_log)
            self.assertIn("llm_backoff", raw_log)
            self.assertIn("truncated", raw_log)
            self.assertIn("tidak ada aksi", raw_log)
            self.assertIn("invalid_args", raw_log)
        finally:
            stop_ev.set()
            srv.stop()

    def test_03_two_parallel_hosts_complete_three_batches_against_headless_game(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        bridge.start_contract()
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()

        def _decide_role(role_tag: str, skill_name: str, stance_map: Dict[int, str]):
            def _decide(body: Dict[str, Any], idx: int):
                msgs = body.get("messages") or []
                if msgs[-1].get("role") == "tool":
                    return 200, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}]}
                snap = _extract_latest_state(body)
                kontrak = snap.get("kontrak") or {}
                b = int(kontrak.get("batch") or 1)
                my_task = kontrak.get("my_task") or {}
                self_st = (snap.get("self") or {}).get("status", "IDLE")
                committed = bool((snap.get("price_game") or {}).get("my_committed"))
                tcs = []
                if my_task.get("status") == "OPEN" and self_st == "IDLE":
                    tcs.append({
                        "id": f"sk_{role_tag}_{b}_{idx}",
                        "type": "function",
                        "function": {"name": "run_skill", "arguments": json.dumps({"reason": f"Kerjakan tugas batch {b}", "name": skill_name})},
                    })
                if not committed:
                    tcs.append({
                        "id": f"st_{role_tag}_{b}_{idx}",
                        "type": "function",
                        "function": {"name": "submit_price_stance", "arguments": json.dumps({"reason": f"Strategi batch {b}", "stance": stance_map.get(b, "JAGA")})},
                    })
                if not tcs:
                    return 200, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "TIDAK ADA AKSI"}}]}
                return 200, {
                    "choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None, "tool_calls": tcs}}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
                }
            return _decide

        stop_ev = threading.Event()
        try:
            with _MockHostLLMServer(_decide_role("f", "manage_farm", {1: "JAGA", 2: "BANTING", 3: "BANTING"})) as f_llm, \
                 _MockHostLLMServer(_decide_role("m", "mill_cycle", {1: "BANTING", 2: "BANTING", 3: "JAGA"})) as m_llm:

                f_cli = OpenAICompatClient(LLMConfig(f"http://127.0.0.1:{f_llm.port}/v1", "k-f", "mock-farmer"))
                m_cli = OpenAICompatClient(LLMConfig(f"http://127.0.0.1:{m_llm.port}/v1", "k-m", "mock-miller"))

                r_f = AgentHostRunner(
                    "farmer", srv.endpoint_url("farmer"), f_cli,
                    memory=LocalNoteMemory("farmer", path=os.path.join(self.tmp.name, "mf.json")),
                    jsonl_logger=HostJSONLLogger("farmer", "mock-farmer", api_key="k-f", log_dir=self.tmp.name),
                    min_seq_cooldown_sec=0.02, heartbeat_sec=0.1, poll_interval_sec=0.01,
                )
                r_m = AgentHostRunner(
                    "miller", srv.endpoint_url("miller"), m_cli,
                    memory=LocalNoteMemory("miller", path=os.path.join(self.tmp.name, "mm.json")),
                    jsonl_logger=HostJSONLLogger("miller", "mock-miller", api_key="k-m", log_dir=self.tmp.name),
                    min_seq_cooldown_sec=0.02, heartbeat_sec=0.1, poll_interval_sec=0.01,
                )

                t_f = threading.Thread(target=lambda: asyncio.run(r_f.run_async(stop_event=stop_ev)), daemon=True)
                t_m = threading.Thread(target=lambda: asyncio.run(r_m.run_async(stop_event=stop_ev)), daemon=True)
                t_f.start()
                t_m.start()

                self._run_headless_game_until(ws, clock, farmer, miller, shopkeeper, contract, bridge, stop_ev, timeout_sec=25.0)
                stop_ev.set()
                t_f.join(timeout=2.0)
                t_m.join(timeout=2.0)
                f_cli.close()
                m_cli.close()

            self.assertEqual(
                contract.state,
                "COMPLETE",
                f"batch={contract.current_batch} phase={contract._phase} tasks={[(k,v.status) for k,v in contract.ledger.tasks.items()]} committed={contract.price_war._committed} f={farmer.status} m={miller.status}",
            )
            self.assertEqual(len(contract.price_war.history), 3)
            self.assertEqual(bridge.agent_labels()["farmer"], "mock-farmer")
            self.assertEqual(bridge.agent_labels()["miller"], "mock-miller")
            self.assertLessEqual(len(r_f.recent_turns), MAX_CONTEXT_TURNS)
            self.assertLessEqual(len(r_m.recent_turns), MAX_CONTEXT_TURNS)
        finally:
            stop_ev.set()
            srv.stop()

    def test_04_skip_predicate_rules(self):
        snap_exec = {"self": {"status": "EXECUTING"}, "kontrak": {"my_task": {"status": "IN_PROGRESS"}}, "price_game": {"my_committed": False}}
        self.assertTrue(should_skip_llm_call(snap_exec, seq_changed=False, has_new_msg_or_order=False)[0])
        self.assertFalse(should_skip_llm_call(snap_exec, seq_changed=True, has_new_msg_or_order=False)[0])

        snap_done = {"self": {"status": "IDLE"}, "kontrak": {"my_task": {"status": "DONE"}}, "price_game": {"my_committed": True}}
        self.assertTrue(should_skip_llm_call(snap_done, seq_changed=True, has_new_msg_or_order=False)[0])
        self.assertFalse(should_skip_llm_call(snap_done, seq_changed=True, has_new_msg_or_order=True)[0])

    def test_05_assistant_ignores_village_chatter_bypasses_cooldown_and_retries_429(self):
        from planning.companion import CompanionNPC

        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        asisten = CompanionNPC("Asisten", hero=None, world_state=ws)
        contract.assistant_npc = asisten
        # Simulasikan broadcast percakapan NPC desa tanpa player_orders (kontrak tetap IDLE)
        contract.board.post("Pak Tani", "ALL", "PROMISE", "Halo Kang Penggiling, mari jaga harga.", sim_time=1.0)
        contract._bump_seq()

        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        order_sent_ev = threading.Event()
        done_ev = threading.Event()

        def _decide(body: Dict[str, Any], idx: int):
            msgs = body.get("messages") or []
            if msgs[-1].get("role") == "tool":
                done_ev.set()
                return 200, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Siap."}}]}
            if idx == 1:
                # 429 pada percobaan pertama tepat saat kontrak IDLE (tanpa event NPC lain)
                return 429, {"error": {"message": "Quota exceeded"}}
            return 200, {
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "a1", "type": "function", "function": {"name": "run_skill", "arguments": json.dumps({"reason": "Ikut hero sesuai perintah pemain", "name": "follow_player"})}},
                            {"id": "a2", "type": "function", "function": {"name": "post_message", "arguments": json.dumps({"reason": "Konfirmasi perintah ke pemain", "to": "PEMAIN", "content": "Siap mengawal Anda!", "reply_to": 1})}},
                        ],
                    },
                }],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
            }

        stop_ev = threading.Event()
        try:
            with _MockHostLLMServer(_decide) as llm_srv:
                cfg = LLMConfig(f"http://127.0.0.1:{llm_srv.port}/v1", "k-asst", "mock-assistant")
                client = OpenAICompatClient(cfg)
                mem = LocalNoteMemory("assistant", path=os.path.join(self.tmp.name, "mem_a.json"))
                log = HostJSONLLogger("assistant", cfg.model, api_key="k-asst", log_dir=self.tmp.name)
                runner = AgentHostRunner(
                    "assistant",
                    srv.endpoint_url("assistant"),
                    client,
                    memory=mem,
                    jsonl_logger=log,
                    min_seq_cooldown_sec=5.0,
                    heartbeat_sec=10.0,
                    poll_interval_sec=0.02,
                    backoff_schedule_sec=(0.02, 0.04, 0.08),
                )

                def _driver():
                    t0 = time.monotonic()
                    while not stop_ev.is_set() and (time.monotonic() - t0) < 4.0:
                        clock.update(0.05)
                        ws.update(0.05)
                        asisten.update(0.05, clock=clock, hero=None, game_map=None)
                        bridge.step(0.05)
                        if not order_sent_ev.is_set() and (time.monotonic() - t0) >= 0.15:
                            # Pastikan sepanjang 150ms awal saat hanya ada chat desa, 0 call LLM dibuat
                            if len(llm_srv.payloads) == 0:
                                contract.player_say("@asisten ikut saya")
                                order_sent_ev.set()
                        if done_ev.is_set() and asisten.current_skill == "follow_player":
                            break
                        time.sleep(0.01)
                    stop_ev.set()

                host_t = threading.Thread(target=lambda: asyncio.run(runner.run_async(stop_event=stop_ev)), daemon=True)
                drv_t = threading.Thread(target=_driver, daemon=True)
                host_t.start()
                drv_t.start()
                drv_t.join(timeout=4.5)
                stop_ev.set()
                host_t.join(timeout=2.0)
                client.close()

            self.assertTrue(order_sent_ev.is_set(), "Assistant terpanggil padahal belum ada player_orders!")
            self.assertTrue(done_ev.is_set(), "Assistant gagal retry otomatis setelah 429 saat kontrak IDLE!")
            self.assertEqual(asisten.current_skill, "follow_player")
            self.assertTrue(any(m.sender == "Asisten" and m.recipient == "PEMAIN" for m in contract.board.messages))
        finally:
            stop_ev.set()
            srv.stop()


if __name__ == "__main__":
    unittest.main()

