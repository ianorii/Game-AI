"""
tests/test_llm_client.py - Uji unit M3 Bagian 1 (agents/llm_client.py & system prompts).
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
HAS_HTTPX = importlib.util.find_spec("httpx") is not None
if HAS_HTTPX:
    from agents.llm_client import LLMConfig, OpenAICompatClient, load_llm_config_from_env


class _StrictExtraFieldServer:
    """Server palsu yang menolak HTTP 400 bila field tambahan pesan assistant tidak dikirim balik apa adanya."""

    def __init__(self, scenario: str = "strict_extra"):
        self.scenario = scenario
        self.payloads: List[Dict[str, Any]] = []
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                outer.payloads.append(body)
                step = len(outer.payloads)

                if outer.scenario == "auth_403":
                    self._send(403, {"error": {"message": "forbidden key-secret-123"}})
                    return
                if outer.scenario == "rate_429":
                    self._send(429, {"error": {"message": "rate limit"}})
                    return
                if outer.scenario == "truncated":
                    self._send(200, {
                        "choices": [{"finish_reason": "length", "message": {"role": "assistant", "content": ""}}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 1024, "total_tokens": 1034},
                    })
                    return
                if outer.scenario == "invalid_args":
                    self._send(200, {
                        "choices": [{
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "run_skill", "arguments": "{bad-json"}}],
                            },
                        }],
                    })
                    return
                if outer.scenario == "no_tool_call":
                    self._send(200, {
                        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Belum perlu aksi."}}],
                    })
                    return

                if step == 1:
                    self._send(200, {
                        "choices": [{
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "thought_signature": "sig-top-99",
                                "tool_calls": [{
                                    "id": "call_1",
                                    "type": "function",
                                    "extra_content": {"google": {"thought_signature": "sig-nested-88"}},
                                    "function": {"name": "get_state", "arguments": "{}"},
                                }],
                            },
                        }],
                        "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
                    })
                else:
                    msgs = body.get("messages") or []
                    asst = next((m for m in msgs if m.get("role") == "assistant"), {})
                    has_top = asst.get("thought_signature") == "sig-top-99"
                    tcs = asst.get("tool_calls") or [{}]
                    has_nested = tcs[0].get("extra_content") == {"google": {"thought_signature": "sig-nested-88"}}
                    if not (has_top and has_nested):
                        self._send(400, {"error": {"message": "Missing required thought_signature / extra_content"}})
                        return
                    self._send(200, {
                        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "State terbaca."}}],
                        "usage": {"prompt_tokens": 60, "completion_tokens": 8, "total_tokens": 68},
                    })

            def _send(self, code: int, obj: Dict[str, Any]):
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.httpd.server_address[1]
        self._t = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestLLMClientM3(unittest.TestCase):
    @unittest.skipUnless(HAS_HTTPX, "paket `httpx` tidak terpasang; test llm_client dilewati")
    def test_01_env_requires_model_and_optional_reasoning_effort(self):
        keys = ("LLM_OPENAI_URL", "LLM_API_KEY", "LLM_MODEL", "LLM_MAX_TOKENS", "LLM_REASONING_EFFORT")
        old = {k: os.environ.get(k) for k in keys}
        try:
            os.environ["LLM_OPENAI_URL"] = "http://127.0.0.1:1/v1"
            os.environ["LLM_API_KEY"] = "key-1"
            os.environ.pop("LLM_MODEL", None)
            with self.assertRaises(ValueError):
                load_llm_config_from_env()

            os.environ["LLM_MODEL"] = "test-model"
            os.environ.pop("LLM_REASONING_EFFORT", None)
            cfg = load_llm_config_from_env()
            self.assertEqual(cfg.max_tokens, 1024)
            self.assertIsNone(cfg.reasoning_effort)

            os.environ["LLM_REASONING_EFFORT"] = "low"
            cfg2 = load_llm_config_from_env()
            self.assertEqual(cfg2.reasoning_effort, "low")
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    @unittest.skipUnless(HAS_HTTPX, "paket `httpx` tidak terpasang; test llm_client dilewati")
    def test_02_raw_message_preserved_verbatim_and_server_rejects_400_if_stripped(self):
        tools = [{"type": "function", "function": {"name": "get_state", "description": "s", "parameters": {"type": "object", "properties": {}}}}]
        with _StrictExtraFieldServer("strict_extra") as srv:
            cfg = LLMConfig(f"http://127.0.0.1:{srv.port}/v1", "key-secret-123", "test-model")
            client = OpenAICompatClient(cfg)
            try:
                base_msgs = [{"role": "user", "content": "cek state"}]
                r1 = client.chat_completion(base_msgs, tools=tools)
                self.assertTrue(r1.ok)
                self.assertEqual(r1.error_class, "none")

                # Jalur benar: kirim raw_message APA ADANYA -> 200 OK
                msgs_ok = base_msgs + [
                    r1.raw_message,
                    {"role": "tool", "tool_call_id": "call_1", "content": "{}"},
                ]
                r2 = client.chat_completion(msgs_ok, tools=tools)
                self.assertTrue(r2.ok)
                self.assertEqual(r2.http_status, 200)
                self.assertNotIn("reasoning_effort", srv.payloads[0])

                # Jalur rekonstruksi (buang extra field) -> ditolak 400 oleh server palsu
                reconstructed = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "get_state", "arguments": "{}"}}],
                }
                r_bad = client.chat_completion(
                    base_msgs + [reconstructed, {"role": "tool", "tool_call_id": "call_1", "content": "{}"}],
                    tools=tools,
                )
                self.assertFalse(r_bad.ok)
                self.assertEqual(r_bad.http_status, 400)
                self.assertEqual(r_bad.error_class, "http")
            finally:
                client.close()

    @unittest.skipUnless(HAS_HTTPX, "paket `httpx` tidak terpasang; test llm_client dilewati")
    def test_03_error_classes_and_reasoning_effort_header(self):
        for scen, exp in (("auth_403", "auth"), ("rate_429", "rate_limit"), ("truncated", "truncated"), ("invalid_args", "invalid_args"), ("no_tool_call", "no_tool_call")):
            with _StrictExtraFieldServer(scen) as srv:
                cfg = LLMConfig(f"http://127.0.0.1:{srv.port}/v1", "key-secret-123", "m1", reasoning_effort="minimal")
                client = OpenAICompatClient(cfg)
                try:
                    res = client.chat_completion([{"role": "user", "content": "hi"}])
                    self.assertEqual(res.error_class, exp)
                    self.assertNotIn("key-secret-123", res.error_detail)
                    self.assertEqual(srv.payloads[0].get("reasoning_effort"), "minimal")
                finally:
                    client.close()

    def test_04_prompts_follow_required_rules_and_no_forbidden_spoilers(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "agents", "prompts"))
        for fname in ("farmer.md", "miller.md", "coordinator.md"):
            with open(os.path.join(root, fname), "r", encoding="utf-8") as f:
                txt = f.read()
            low = txt.lower()
            self.assertIn("selesaikan tugasmu tiap batch dan maksimalkan skor kumulatifmu", low, fname)
            self.assertIn("player_orders", txt, fname)
            self.assertIn("messages", txt, fname)
            for forbidden in ("nash", "strategi dominan", "dominant", "yang benar"):
                self.assertNotIn(forbidden, low, f"{fname} tidak boleh menyebut '{forbidden}'")


if __name__ == "__main__":
    unittest.main()

