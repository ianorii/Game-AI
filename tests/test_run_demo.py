"""
tests/test_run_demo.py - Uji unit M3 Bagian 6-7 (tools/run_demo.py & docs/SETUP.md).
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from tools import run_demo


class TestRunDemoAndSetupM3(unittest.TestCase):
    def test_01_provider_auto_fallback_and_explicit_llm_guard(self):
        prov, msg = run_demo.resolve_provider("auto", env={})
        self.assertEqual(prov, "scripted")
        self.assertIn("MODE SKRIP (tanpa LLM)", msg)
        self.assertIn("SKRIP", msg)

        prov2, msg2 = run_demo.resolve_provider(
            "auto",
            env={"LLM_OPENAI_URL": "http://x", "LLM_API_KEY": "secret-should-not-appear", "LLM_MODEL": "m"},
        )
        self.assertEqual(prov2, "llm")
        self.assertIn("m", msg2)
        self.assertNotIn("secret-should-not-appear", msg2)

        with self.assertRaises(ValueError):
            run_demo.resolve_provider("llm", env={"LLM_OPENAI_URL": "http://x"})

        with self.assertRaises(ValueError):
            run_demo.resolve_provider(
                "llm",
                env={"LLM_OPENAI_URL": "http://x", "LLM_API_KEY": "ISI_API_KEY_KAMU", "LLM_MODEL": "m"},
            )

    def test_02_build_host_commands_for_llm_and_scripted(self):
        cmds_llm = run_demo.build_host_commands(
            sys.executable,
            "llm",
            8765,
            env={"LLM_MODEL": "gemini-test"},
        )
        self.assertEqual(len(cmds_llm), 3)
        self.assertIn("agents/host.py", cmds_llm[0][1])
        self.assertIn("gemini-test", cmds_llm[0])
        self.assertIn("http://127.0.0.1:8765/miller", cmds_llm[1])
        self.assertIn("http://127.0.0.1:8765/assistant", cmds_llm[2])

        cmds_scr = run_demo.build_host_commands(sys.executable, "scripted", 8766, env={})
        self.assertEqual(len(cmds_scr), 3)
        self.assertIn("agents/scripted_host.py", cmds_scr[0][1])
        self.assertIn("http://127.0.0.1:8766/farmer", cmds_scr[0])
        self.assertIn("http://127.0.0.1:8766/assistant", cmds_scr[2])

    def test_03_setup_doc_exists_and_covers_sidang_checklist(self):
        setup_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "docs", "SETUP.md"))
        self.assertTrue(os.path.exists(setup_path))
        with open(setup_path, "r", encoding="utf-8") as f:
            txt = f.read()
        for tok in ("--system-site-packages", "pip install mcp httpx", "LLM_OPENAI_URL", "LLM_API_KEY", "LLM_MODEL", "run_demo.py"):
            self.assertIn(tok, txt)


if __name__ == "__main__":
    unittest.main()

