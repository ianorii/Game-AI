"""
tests/test_smoke_llm.py - Uji unit M0b untuk agents/smoke_llm.py terhadap server OpenAI palsu lokal.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from agents import smoke_llm


class _MockOpenAIServer:
    """HTTP server lokal sementara yang menyimulasikan respons 2 langkah OpenAI/Gemini."""

    def __init__(self, scenario: str = "ok_with_extra"):
        self.scenario = scenario
        self.received_payloads: List[Dict[str, Any]] = []
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length).decode("utf-8")
                payload = json.loads(raw_body)
                outer.received_payloads.append(payload)
                step = len(outer.received_payloads)

                if outer.scenario == "auth_401":
                    self._send(401, {"error": {"message": "bad key secret-key-xyz"}})
                    return
                if outer.scenario == "rate_limit_429":
                    self._send(429, {"error": {"message": "too many requests"}})
                    return
                if outer.scenario == "truncated":
                    self._send(200, {
                        "choices": [{"finish_reason": "length", "message": {"role": "assistant", "content": None}}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                    })
                    return
                if outer.scenario == "no_tool_call":
                    self._send(200, {
                        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok saja"}}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
                    })
                    return
                if outer.scenario == "invalid_args":
                    self._send(200, {
                        "choices": [{
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "run_skill", "arguments": "{\"name\":\"unknown\"}"}}],
                            },
                        }],
                    })
                    return

                # Normal 2-step scenario preserving extra fields / thought_signature
                if step == 1:
                    self._send(200, {
                        "choices": [{
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "thought_signature": "sig_top_level_123",
                                "tool_calls": [{
                                    "id": "call_abc_1",
                                    "type": "function",
                                    "extra_content": {"google": {"thought_signature": "sig_tc_456"}},
                                    "function": {
                                        "name": "run_skill",
                                        "arguments": json.dumps({"reason": "Panen batch 1", "name": "manage_farm"}),
                                    },
                                }],
                            },
                        }],
                        "usage": {"prompt_tokens": 50, "completion_tokens": 15, "total_tokens": 65},
                    })
                else:
                    self._send(200, {
                        "choices": [{
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": "Skill manage_farm diterima dan berjalan.",
                            },
                        }],
                        "usage": {"prompt_tokens": 80, "completion_tokens": 12, "total_tokens": 92},
                    })

            def _send(self, code: int, body: Dict[str, Any]):
                raw = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestSmokeLLMM0b(unittest.TestCase):
    def _run_with_env(self, url: str, key: str = "secret-key-xyz", model: str = "dummy-model"):
        old = {k: os.environ.get(k) for k in ("LLM_OPENAI_URL", "LLM_API_KEY", "LLM_MODEL")}
        try:
            os.environ["LLM_OPENAI_URL"] = url
            os.environ["LLM_API_KEY"] = key
            os.environ["LLM_MODEL"] = model
            return smoke_llm.run_smoke_probe(timeout_sec=5.0)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_missing_env_returns_exit2(self):
        proc = subprocess.run(
            [sys.executable, "agents/smoke_llm.py"],
            cwd=os.path.abspath(os.path.join(os.path.dirname(__file__), "..")),
            env={"PATH": os.environ.get("PATH", "")},
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error_class=config", proc.stdout)

    def test_two_step_preserves_assistant_message_and_extra_fields_verbatim(self):
        with _MockOpenAIServer("ok_with_extra") as srv:
            code, rep = self._run_with_env(f"http://127.0.0.1:{srv.port}/v1")
            self.assertEqual(code, 0)
            self.assertEqual(rep["error_class"], "none")
            self.assertEqual(len(rep["steps"]), 2)
            s1, s2 = rep["steps"]
            self.assertIn("thought_signature", s1["message_keys"])
            self.assertIn("extra_content", s1["tool_call_keys"])
            self.assertEqual(s1["tool_calls"][0]["name"], "run_skill")
            self.assertGreater(s2["text_len"], 0)

            # Pastikan Langkah 2 mengirim objek message Langkah 1 APA ADANYA + tool role id sama
            self.assertEqual(len(srv.received_payloads), 2)
            msgs_2 = srv.received_payloads[1]["messages"]
            asst_msg = msgs_2[-2]
            tool_msg = msgs_2[-1]
            self.assertEqual(asst_msg.get("thought_signature"), "sig_top_level_123")
            self.assertEqual(
                asst_msg["tool_calls"][0].get("extra_content"),
                {"google": {"thought_signature": "sig_tc_456"}},
            )
            self.assertEqual(tool_msg["role"], "tool")
            self.assertEqual(tool_msg["tool_call_id"], "call_abc_1")
            self.assertEqual(json.loads(tool_msg["content"]), {"ok": True, "result": "accepted"})

    def test_error_classes_and_key_redaction(self):
        for scen, expected in (
            ("auth_401", "auth"),
            ("rate_limit_429", "rate_limit"),
            ("truncated", "truncated"),
            ("no_tool_call", "no_tool_call"),
            ("invalid_args", "invalid_args"),
        ):
            with _MockOpenAIServer(scen) as srv:
                code, rep = self._run_with_env(f"http://127.0.0.1:{srv.port}/v1", key="secret-key-xyz")
                self.assertEqual(code, 1, scen)
                self.assertEqual(rep["error_class"], expected, scen)
                self.assertNotIn("secret-key-xyz", json.dumps(rep))


if __name__ == "__main__":
    unittest.main()
