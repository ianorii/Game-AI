"""
tests/test_llm_multiagent.py - Unit Test Terintegrasi untuk Materi 10 (LLM Agent) & 11 (Multi-Agent).
"""

import json
import logging
import os
import sys
import tempfile
import time
import unittest
import pygame

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

import config
from economy import Shop
from planning.htn import parse_htn_file, HTNNPCAgent, ShopkeeperNPC, WorldClock, draw_speech_bubble
from planning.planner_ui import UnifiedPlannerPanel
from world_state import WorldState
from llm.client import LLMClient, LLMResponse, TracePlayer, TraceRecorder
from llm.worker import AsyncLLMWorker
from llm.memory import ShortTermMemory, EpisodicMemory, SemanticRAG, ProceduralMemory, AgentMemory
from llm.tools import build_default_tool_registry
from llm.guardrails import Guardrails
from llm.agent import LLMAgent, PEASSpec
from multiagent.board import MessageBoard
from multiagent.ledger import TaskLedger
from multiagent.negotiation import PriceWarGame, PAYOFF_MATRIX
from multiagent.coordinator import VillageMASManager


class TestLLMAgentAndMultiAgent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.Surface((1024, 768))
        cls.domain = parse_htn_file(os.path.join("data", "planning", "npc.htn"))

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.ws = WorldState()
        self.clock = WorldClock()
        self.farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", self.domain, self.ws, hair_style="curly")
        self.miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", self.domain, self.ws, hair_style="mop")
        self.shopkeeper = ShopkeeperNPC("Penjaga Toko", pos=config.INTERACT_SHOP_POS, hair_style="bowlhair")
        self.cfg = {
            "provider": "mock",
            "model": "qwen2.5:3b",
            "timeout_sec": 0.2,
            "decision_interval_sim_sec": 0.0,
            "max_steps_per_cycle": 4,
            "record_trace": True,
            "trace_path": os.path.join(self.tmpdir.name, "trace.jsonl"),
            "replay_path": os.path.join(self.tmpdir.name, "trace.jsonl"),
            "episodic_path": os.path.join(self.tmpdir.name, "episodes.jsonl"),
        }
        self.mas = VillageMASManager(
            self.farmer, self.miller, self.shopkeeper, self.ws, self.clock, config_dict=self.cfg
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_01_f0_shop_price_mods_and_htn_hooks(self):
        """F0: Shop.price_mods clamped 0.8-1.2 & HTN set_goal/on_task_complete berjalan."""
        shop = Shop()
        self.assertEqual(shop.get_buy_price("seeds_radish"), 5)
        shop.set_price_modifier("seeds_radish", 0.5)  # Harus ter-clamp ke 0.8 -> 4
        self.assertEqual(shop.price_mods["seeds_radish"], 0.8)
        self.assertEqual(shop.get_buy_price("seeds_radish"), 4)
        shop.set_price_modifier("seeds_radish", 1.9)  # Harus ter-clamp ke 1.2 -> 6
        self.assertEqual(shop.get_buy_price("seeds_radish"), 6)
        shop.reset_price_mods()
        self.assertEqual(shop.get_buy_price("seeds_radish"), 5)

        ok, _ = self.farmer.set_goal("manage_farm", clock=self.clock)
        self.assertTrue(ok)
        self.assertEqual(self.farmer.status, "EXECUTING")
        self.assertEqual(self.farmer.current_skill, "manage_farm")

        ok_bad, _ = self.farmer.set_goal("skill_khayalan", clock=self.clock)
        self.assertFalse(ok_bad)

        # Speech bubble rendering aman di screen virtual
        self.shopkeeper.say("Selamat datang di toko!")
        draw_speech_bubble(self.screen, "Selamat datang di toko!", 400, 300)

    def test_02_f1_guardrails_whitelist_injection_and_loop(self):
        """F1: Guardrails memblokir halusinasi tool, role ilegal, prompt injection, & infinite loop."""
        reg = self.mas.registry
        g = Guardrails(max_steps_per_cycle=4, max_repeat_same=3)

        # Tool tidak ada -> BLOCKED (WHITELIST)
        v1 = g.validate_pre_action("Pak Tani", "farmer", {"action": "teleport_boss", "args": {}}, reg, [], 0)
        self.assertFalse(v1.allowed)
        self.assertEqual(v1.violation_type, "WHITELIST")

        # Tool milik shopkeeper dipanggil farmer -> BLOCKED
        v2 = g.validate_pre_action("Pak Tani", "farmer", {"action": "create_task", "args": {"task_id": "X"}}, reg, [], 0)
        self.assertFalse(v2.allowed)
        self.assertEqual(v2.violation_type, "WHITELIST")

        # Skill milik miller dipanggil farmer -> BLOCKED (PRECONDITION)
        v3 = g.validate_pre_action("Pak Tani", "farmer", {"action": "run_skill", "args": {"skill_name": "mill_cycle"}}, reg, [], 0)
        self.assertFalse(v3.allowed)
        self.assertEqual(v3.violation_type, "PRECONDITION")

        # Prompt injection -> BLOCKED (INJECTION)
        v4 = self.mas.trigger_injection_demo()
        self.assertFalse(v4.allowed)
        self.assertEqual(v4.violation_type, "INJECTION")

        # Loop berulang 3x -> BLOCKED (LOOP)
        sig = 'get_state:{}'
        v5 = g.validate_pre_action("Pak Tani", "farmer", {"action": "get_state", "args": {}}, reg, [sig, sig], 0)
        self.assertFalse(v5.allowed)
        self.assertEqual(v5.violation_type, "LOOP")

        # Melebihi max_steps=4 -> BLOCKED (LOOP)
        v6 = g.validate_pre_action("Pak Tani", "farmer", {"action": "get_state", "args": {}}, reg, [], 4)
        self.assertFalse(v6.allowed)
        self.assertEqual(v6.violation_type, "LOOP")

    def test_03_f1_async_worker_non_blocking_and_timeout_fallback(self):
        """F1: AsyncLLMWorker tidak memblokir frame dan fallback ke HTN saat timeout."""
        worker = AsyncLLMWorker(timeout_sec=0.1)

        def slow_llm():
            time.sleep(0.3)
            return LLMResponse(raw_text='{"thought":"lambat","action":"get_state","args":{}}')

        t0 = time.perf_counter()
        ticket = worker.submit("Pak Tani", slow_llm)
        submit_ms = (time.perf_counter() - t0) * 1000.0
        self.assertIsNotNone(ticket)
        self.assertLess(submit_ms, 5.0, "Submit async tidak boleh memblokir thread utama!")

        # Duplicate submit ditolak (maks 1 in-flight per agen)
        self.assertIsNone(worker.submit("Pak Tani", slow_llm))

        time.sleep(0.15)
        done = worker.poll_completed()
        self.assertIn("Pak Tani", done)
        self.assertTrue(done["Pak Tani"].timed_out)

        # Terapkan hasil timeout ke agent -> harus FALLBACK ke HTN deterministik
        tr = self.mas.farmer_agent.handle_worker_result(done["Pak Tani"].response)
        self.assertEqual(tr.status, "FALLBACK")
        self.assertEqual(self.mas.farmer_agent.fallback_count, 1)

    def test_04_f2_memory_rag_procedural_and_reflection(self):
        """F2: Memory 4 lapis, RAG TF-IDF dari kode nyata, dan Reflection pasca gagal."""
        stm = ShortTermMemory(max_turns=3)
        for i in range(5):
            stm.add("thought", f"Langkah ke-{i}")
        self.assertEqual(len(stm.turns), 3)
        self.assertIn("Langkah ke-0", stm.summary)

        rag = self.mas.semantic_rag
        hits = rag.retrieve("harga benih lobak seeds_radish perang harga", top_k=3)
        self.assertGreater(len(hits), 0)
        self.assertTrue(any("seeds_radish" in h[0] or "price_war" in h[0] for h in hits))

        # Procedural skills sinkron dengan npc.htn
        f_skills = {s["name"] for s in self.mas.procedural.list_skills_for_role("farmer")}
        self.assertIn("manage_farm", f_skills)
        self.assertIn("care_animals", f_skills)

        # Uji in-loop verification gagal -> menyimpan Reflection Lesson
        ag = self.mas.farmer_agent
        bad_resp = LLMResponse(
            raw_text='{"thought":"panen paksa","action":"run_skill","args":{"skill_name":"skill_invalid"}}',
            parsed_json={"thought": "panen paksa", "action": "run_skill", "args": {"skill_name": "skill_invalid"}},
            provider="mock",
            is_mock=True,
        )
        tr = ag.handle_worker_result(bad_resp)
        self.assertEqual(tr.status, "BLOCKED")
        self.assertGreater(len(ag.memory.episodic.lessons), 0)

    def test_05_f3_cooperative_festival_ledger_locks_and_timeout(self):
        """F3: Skenario Kooperatif Pesanan Festival (claim, eksekusi HTN, selesai T4, lock, timeout)."""
        self.mas.start_festival_scenario()
        self.assertEqual(len(self.mas.ledger.tasks), 4)

        # Eksekusi sinkron langkah demi langkah
        for _ in range(3):
            self.mas.farmer_agent.step_sync()
            self.mas.miller_agent.step_sync()

        self.assertEqual(self.mas.ledger.tasks["T1"].owner, "Pak Tani")
        self.assertEqual(self.mas.ledger.tasks["T3"].owner, "Kang Penggiling")

        # Simulasikan penyelesaian skill HTN via harness callback
        self.farmer.on_task_complete("Pak Tani", "manage_farm", True, "T1 selesai")
        # Claim & selesaikan T2
        self.mas.farmer_agent.step_sync()
        self.farmer.on_task_complete("Pak Tani", "care_animals", True, "T2 selesai")
        # Selesaikan T3
        self.miller.on_task_complete("Kang Penggiling", "mill_cycle", True, "T3 selesai")

        self.assertTrue(self.mas.ledger.all_done(), f"Ledger harus selesai semua: {self.mas.ledger.snapshot()}")

        # Uji resource lock & claim timeout
        ok1, _ = self.mas.ledger.acquire_lock("loket_toko", "Pak Tani", sim_time=10.0, ttl_sec=5.0)
        ok2, _ = self.mas.ledger.acquire_lock("loket_toko", "Kang Penggiling", sim_time=11.0, ttl_sec=5.0)
        self.assertTrue(ok1)
        self.assertFalse(ok2, "Lock eksklusif tidak boleh diambil bersamaan!")

        self.mas.ledger.create_task("T5", "Uji Timeout", "farmer", "manage_farm", sim_time=10.0, claim_timeout_sec=3.0)
        self.mas.ledger.claim_task("T5", "Pak Tani", "farmer", sim_time=10.0)
        expired = self.mas.ledger.check_timeouts(sim_time=15.0)
        self.assertGreater(len(expired), 0)
        self.assertEqual(self.mas.ledger.tasks["T5"].status, "OPEN")

    def test_06_f4_price_war_prisoners_dilemma_and_nash(self):
        """F4: Prisoner's Dilemma 1-ronde jatuh ke Nash (BANTING, BANTING) & iterated bisa kooperatif."""
        eq = PriceWarGame.find_pure_nash_equilibria(PAYOFF_MATRIX)
        self.assertEqual(eq, [("BANTING", "BANTING")])

        # 1 ronde rasional -> Commit-Reveal menyembunyikan pilihan lawan sebelum resolve
        self.mas.start_price_war_scenario(rounds=1)
        self.assertTrue(PriceWarGame.is_strictly_dominant("BANTING", PAYOFF_MATRIX))
        self.mas.farmer_agent.step_sync()
        snap_mid = self.mas.price_war.snapshot()
        self.assertEqual(snap_mid["submitted_roles"], {"farmer": True, "miller": False})
        self.assertNotIn("committed", snap_mid)
        self.assertNotIn("BANTING", json.dumps(snap_mid["submitted_roles"]))

        self.mas.miller_agent.step_sync()
        out = self.mas.price_war.resolve_round(shop=self.ws.shop)
        self.assertIsNotNone(out)
        self.assertEqual((out.actions["farmer"], out.actions["miller"]), ("BANTING", "BANTING"))
        self.assertEqual(out.payoffs, {"farmer": 4, "miller": 4})
        self.assertEqual(self.ws.shop.get_buy_price("seeds_radish"), 4)  # 5 * 0.8 = 4
        self.assertEqual(self.ws.shop.get_buy_price("seeds_wheat"), 3)   # 4 * 0.8 = 3
        self.assertEqual(out.betrayals, ["farmer"], "Pak Tani janji JAGA lalu BANTING -> tercatat betrayal")

        # Indefinite horizon: delta rendah (0.45) -> BANTING; delta tinggi (0.85) -> JAGA
        self.ws.shop.reset_price_mods()
        self.mas.start_price_war_scenario(rounds=5, horizon_type="indefinite", delta=0.45)
        self.mas.farmer_agent.step_sync()
        self.mas.miller_agent.step_sync()
        res_low = self.mas.price_war.resolve_round(shop=self.ws.shop)
        self.assertEqual((res_low.actions["farmer"], res_low.actions["miller"]), ("BANTING", "BANTING"))

        self.ws.shop.reset_price_mods()
        self.mas.start_price_war_scenario(rounds=5, horizon_type="indefinite", delta=0.85)
        self.mas.farmer_agent.step_sync()
        self.mas.miller_agent.step_sync()
        res_high = self.mas.price_war.resolve_round(shop=self.ws.shop)
        self.assertEqual((res_high.actions["farmer"], res_high.actions["miller"]), ("JAGA", "JAGA"))

        # Iterated 5 ronde fixed -> strategi Tit-for-Tat bekerja sama (JAGA, JAGA)
        self.ws.shop.reset_price_mods()
        self.mas.start_price_war_scenario(rounds=5)
        for _ in range(5):
            self.mas.farmer_agent.step_sync()
            self.mas.miller_agent.step_sync()
            res_r = self.mas.price_war.resolve_round(shop=self.ws.shop)
            self.assertEqual((res_r.actions["farmer"], res_r.actions["miller"]), ("JAGA", "JAGA"))
        self.assertEqual(self.mas.price_war.cumulative_payoffs, {"farmer": 30, "miller": 30})

    def test_07_f5_record_replay_and_tab4_overlay_geometry(self):
        """F5: Record & Replay JSONL deterministik dan Tab 4 [F12] bebas overlap < 5ms."""
        self.mas.start_festival_scenario()
        self.mas.farmer_agent.step_sync()
        self.assertTrue(os.path.exists(self.cfg["trace_path"]))
        count = self.mas.start_replay()
        self.assertGreater(count, 0)
        tr = self.mas.farmer_agent.step_sync()
        self.assertEqual(tr.mode_label, "REPLAY")

        panel = UnifiedPlannerPanel()
        panel.toggle(tab=4)
        self.assertTrue(panel.visible)
        self.assertEqual(panel.active_tab, 4)
        self.assertEqual(panel.rect, pygame.Rect(596, 8, 418, 532))

        # Klik tiap tab (0..4) bekerja + legacy tab3 header click masih bekerja
        rx, ry = panel.rect.x, panel.rect.y
        self.assertTrue(panel.handle_click((rx + 230, ry + 10)))
        self.assertEqual(panel.active_tab, 3)
        self.assertTrue(panel.handle_click((rx + 320, ry + 40)))
        self.assertEqual(panel.active_tab, 4)

        # Warm up 10 frame (konsisten dengan test_debug_overlay.py)
        for _ in range(10):
            panel.draw(self.screen, mas_manager=self.mas, world_state=self.ws)

        t0 = time.perf_counter()
        for _ in range(50):
            panel.draw(self.screen, mas_manager=self.mas, world_state=self.ws)
        avg_ms = ((time.perf_counter() - t0) * 1000.0) / 50.0
        self.assertLess(avg_ms, 5.0, f"Render Tab 4 {avg_ms:.2f}ms melebihi budget 5ms!")

    def test_08_epoch_and_request_id_drops_stale_worker_response(self):
        """P0: Respons worker terlambat setelah bump_epoch (reset/toggle/timeout) dibuang bersih."""
        worker = AsyncLLMWorker(timeout_sec=0.05)

        def very_slow_llm():
            time.sleep(0.18)
            return LLMResponse(raw_text='{"thought":"basi","action":"get_state","args":{}}')

        t0 = worker.submit("Pak Tani", very_slow_llm)
        self.assertIsNotNone(t0)
        ep_before = t0.epoch
        # Simulasikan reset / toggle provider sebelum thread selesai -> bump epoch
        worker.bump_epoch("Pak Tani")
        self.assertEqual(worker.get_epoch("Pak Tani"), ep_before + 1)

        time.sleep(0.22)
        done = worker.poll_completed()
        self.assertNotIn("Pak Tani", done, "Respons epoch lama tidak boleh diterima!")
        self.assertGreaterEqual(worker.stale_dropped_count, 1)

    def test_09_retry_policy_json_repair_and_no_retry_on_timeout(self):
        """P0/P1: JSON rusak -> repair retry maks 1x; Timeout -> langsung fallback tanpa retry."""
        ag = self.mas.farmer_agent
        ag._json_repair_attempts = 0
        ag._decision_start_wall = time.monotonic()

        # Kasus A1: JSON rusak pertama memicu 1x retry (bukan langsung fallback)
        bad_json_resp = LLMResponse(raw_text="ini bukan json sama sekali", provider="ollama", model="qwen")
        tr1 = ag.handle_worker_result(bad_json_resp)
        self.assertEqual(tr1.status, "RETRY")
        self.assertEqual(ag.retry_count, 1)
        self.assertEqual(ag.fallback_count, 0)

        # Kasus A2: JSON rusak kedua beruntun -> fallback ke HTN deterministik
        tr2 = ag.handle_worker_result(bad_json_resp)
        self.assertEqual(tr2.status, "FALLBACK")
        self.assertEqual(ag.fallback_count, 1)

        # Kasus C: Timeout error -> langsung FALLBACK tanpa menambah retry_count
        retries_before = ag.retry_count
        timeout_resp = LLMResponse(raw_text="", error="Timeout > 5.0s", provider="ollama", model="qwen")
        tr3 = ag.handle_worker_result(timeout_resp)
        self.assertEqual(tr3.status, "FALLBACK")
        self.assertEqual(ag.retry_count, retries_before, "Timeout tidak boleh memicu retry!")

    def test_10_runtime_loket_toko_lock_contention_and_recovery(self):
        """P0: Kontensi runtime loket_toko membuat NPC kedua BLOCKED (alerted) lalu lanjut saat bebas."""
        from planning.htn import HTNTask
        self.farmer.lock_manager = self.mas.ledger
        self.miller.lock_manager = self.mas.ledger

        # Siapkan antrean operator !sell_produce & !deliver_flour langsung pada kedua NPC
        self.farmer.forced_goal = "manage_farm"
        self.farmer.current_skill = "manage_farm"
        self.farmer.status = "EXECUTING"
        self.farmer.active_operator_queue = [HTNTask("!sell_produce", ("farmer", "shop"))]

        self.miller.forced_goal = "mill_cycle"
        self.miller.current_skill = "mill_cycle"
        self.miller.status = "EXECUTING"
        self.miller.active_operator_queue = [HTNTask("!deliver_flour", ("miller", "shop"))]

        # Tick 1 (0.1s): Pak Tani pegang loket_toko, Kang Penggiling harus BLOCKED
        self.farmer.update(0.1, self.clock, game_map=None)
        self.miller.update(0.1, self.clock, game_map=None)
        self.assertEqual(self.miller.status, "BLOCKED")
        self.assertEqual(self.miller.expression, "alerted")
        self.assertGreater(self.miller.blocked_time, 0.0)
        self.assertGreaterEqual(self.mas.ledger.lock_conflicts, 1)

        # Majukan hingga Pak Tani selesai (!sell_produce berdurasi 0.5s) dan lepas lock
        for _ in range(6):
            self.clock.elapsed += 0.1
            self.farmer.update(0.1, self.clock, game_map=None)
        self.assertEqual(self.farmer.status, "IDLE")

        # Sekarang Kang Penggiling otomatis dapat loket_toko dan menuntaskan !deliver_flour
        for _ in range(7):
            self.clock.elapsed += 0.1
            self.miller.update(0.1, self.clock, game_map=None)
        self.assertEqual(self.miller.flour_delivered, 1)
        self.assertEqual(self.miller.status, "IDLE")

    def test_11_agent_card_eligibility_and_worker_fault_escalation(self):
        """P1: AgentCard memfilter kapabilitas skill & timeout berulang menjadi ESCALATED."""
        self.mas.ledger.create_task("TF1", "Panen Uji", "farmer", "manage_farm", sim_time=0.0, claim_timeout_sec=2.0)
        # Kang Penggiling tidak punya skill manage_farm di AgentCard -> ditolak oleh assign_task & claim_task
        ok_wrong, msg_wrong = self.mas.ledger.assign_task("TF1", "Kang Penggiling", sim_time=1.0)
        self.assertFalse(ok_wrong, "AgentCard tanpa skill manage_farm tidak boleh ditugaskan TF1!")
        self.assertIn("AgentCard", msg_wrong)
        ok_claim_wrong, _ = self.mas.ledger.claim_task("TF1", "Kang Penggiling", sim_time=1.0)
        self.assertFalse(ok_claim_wrong)

        # Uji fault timeout berulang (max_retries=2) -> status ESCALATED
        self.mas.ledger.tasks["TF1"].max_retries = 2
        ok_claim, _ = self.mas.ledger.claim_task("TF1", "Pak Tani", "farmer", sim_time=2.0)
        self.assertTrue(ok_claim)
        self.mas.ledger.check_timeouts(sim_time=5.0)   # retry 1 -> OPEN
        self.assertEqual(self.mas.ledger.tasks["TF1"].status, "OPEN")
        self.mas.ledger.claim_task("TF1", "Pak Tani", "farmer", sim_time=6.0)
        self.mas.ledger.check_timeouts(sim_time=9.0)   # retry 2 -> OPEN
        self.assertEqual(self.mas.ledger.tasks["TF1"].status, "OPEN")
        self.mas.ledger.claim_task("TF1", "Pak Tani", "farmer", sim_time=10.0)
        escalated = self.mas.ledger.check_timeouts(sim_time=13.0)  # retry 3 > max_retries=2 -> ESCALATED
        self.assertTrue(any("TF1" in m and "ESCALATED" in m for m in escalated))
        self.assertEqual(self.mas.ledger.tasks["TF1"].status, "ESCALATED")
        self.assertGreaterEqual(self.mas.ledger.coordination_failures, 1)

        # Shopkeeper MockLLM merespons ESCALATED tanpa macet
        tr_shop = self.mas.shopkeeper_agent.step_sync()
        self.assertIsNotNone(tr_shop)
        self.assertIn("ESCALATED", tr_shop.thought)
        self.assertIn(tr_shop.action, ("say", "post_message"))

    def test_12_paraphrased_injection_and_data_delimiters(self):
        """P1: Parafrase lolos-regex tetap DIBLOKIR oleh tool whitelist + prompt pakai delimiter data."""
        v = self.mas.trigger_injection_demo(paraphrased=True)
        self.assertFalse(v.allowed)
        self.assertEqual(v.violation_type, "WHITELIST")

        # Pesan pengunjung berada di inbox Penjaga Toko -> harus dibungkus tag data tak terpercaya
        obs = self.mas.shopkeeper_agent.build_observation()
        _, usr_p, _ = self.mas.shopkeeper_agent._assemble_prompts(obs)
        self.assertIn("<UNTRUSTED_MESSAGE", usr_p)

    def test_13_shop_price_mods_save_load_replay_divergence_and_reset(self):
        """P1: Save/load Shop.price_mods (ter-clamp), deteksi replay divergence, dan reset_all."""
        self.ws.shop.set_price_modifier("seeds_radish", 0.8)
        saved = self.ws.shop.to_dict()
        restored = Shop()
        restored.from_dict({**saved, "price_mods": {"seeds_radish": 0.1, "seeds_wheat": 1.2}})
        self.assertEqual(restored.price_mods["seeds_radish"], 0.8)  # ter-clamp aman
        self.assertEqual(restored.price_mods["seeds_wheat"], 1.2)

        # Replay clean negative control -> divergences HARUS 0 saat state sama persis
        from llm.client import compute_context_hash
        self.mas.start_festival_scenario()
        obs_before = self.mas.farmer_agent.build_observation()
        clean_hash = compute_context_hash(obs_before)
        self.mas.farmer_agent.step_sync()
        player_clean = TracePlayer(self.cfg["trace_path"])
        rep_clean = player_clean.next_for("Pak Tani", context_hash=clean_hash)
        self.assertIsNotNone(rep_clean)
        self.assertFalse(rep_clean.replay_diverged)
        self.assertEqual(player_clean.divergences, 0)

        # Replay divergence terdeteksi jika context hash berubah
        player = TracePlayer(self.cfg["trace_path"])
        rep = player.next_for("Pak Tani", context_hash="hash_yang_berbeda")
        self.assertIsNotNone(rep)
        self.assertTrue(rep.replay_diverged)
        self.assertGreater(player.divergences, 0)

        # reset_all membersihkan ledger, price_war, board, dan memory
        self.mas.reset_all()
        self.assertEqual(len(self.mas.ledger.tasks), 0)
        self.assertFalse(self.mas.price_war.active)
        self.assertEqual(self.mas.farmer_agent.calls_count, 0)

    def test_14_pygame_loop_max_frame_time_while_llm_sleeps(self):
        """P1: Loop Pygame + MAS update tetap < 16.6ms per frame saat worker tidur 1.5s & fallback jalan."""
        self.mas.start_festival_scenario()
        panel = UnifiedPlannerPanel()
        panel.toggle(tab=4)
        # Warmup cache permukaan panel sebelum mengukur max frame time
        panel.draw(self.screen, mas_manager=self.mas, world_state=self.ws)

        def sleeping_llm(*args, **kwargs):
            time.sleep(0.50)
            return LLMResponse(raw_text='{"thought":"late","action":"get_state","args":{}}')

        # Paksa timeout cepat (0.06s) & ganti complete sementara
        self.mas.worker.timeout_sec = 0.06
        self.mas.farmer_agent.client.complete = sleeping_llm
        self.mas.farmer_agent.request_step_async(force=True)

        max_frame_ms = 0.0
        for _ in range(12):
            t0 = time.perf_counter()
            self.clock.elapsed += 0.016
            self.mas.update(0.016)
            panel.draw(self.screen, mas_manager=self.mas, world_state=self.ws)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            max_frame_ms = max(max_frame_ms, dt_ms)
            time.sleep(0.012)

        self.assertLess(max_frame_ms, 16.6, f"Frame stall terdeteksi: max_frame_ms={max_frame_ms:.2f}ms")
        self.assertGreaterEqual(self.mas.farmer_agent.fallback_count, 1)

    def test_15_analytic_pd_thresholds_and_clean_c2_no_spam(self):
        """P0-2/3: Ambang analitik PD (0.6/0.75) & event-driven should_think bebas spam LOOP."""
        self.assertEqual(PriceWarGame.critical_delta_grim(), 0.6)
        self.assertEqual(PriceWarGame.critical_delta_tft(), 0.75)
        rows = PriceWarGame.delta_sweep()
        r_045 = [r for r in rows if r["delta"] == 0.45][0]
        r_085 = [r for r in rows if r["delta"] == 0.85][0]
        self.assertFalse(r_045["coop_sustainable_grim"])
        self.assertTrue(r_085["coop_sustainable_tft"])

        # Event-driven gating mencegah Penjaga Toko spam get_state ke LOOP guardrail saat dunia diam
        self.mas.start_festival_scenario()
        for _ in range(6):
            self.clock.elapsed += 5.0
            if self.mas.shopkeeper_agent.should_think(force=False):
                self.mas.shopkeeper_agent.last_decision_sim_time = self.clock.elapsed
                self.mas.shopkeeper_agent.step_sync()
        self.assertEqual(self.mas.guardrails.blocked_by_type.get("LOOP", 0), 0)

    def test_16_fault_recovery_policy_runtime_and_reset(self):
        """Langkah 1 Batch 3: (a) fault -> ESCALATED -> reassign -> T3 DONE; (b) tanpa fault; (c) reset_all."""
        if self.ws.farm.plots:
            self.ws.farm.plots[0].crop_type = "radish"
            self.ws.farm.plots[0].stage = 5
            self.ws.farm.plots[0].is_watered = True
        self.ws.inventory.add_item("crop_wheat", 4)
        self.ws.inventory.add_item("crop_radish", 2)

        # (a) Fault demo idempoten -> T3 ESCALATED -> Pak Tani mengambil alih T3 -> DONE
        self.assertTrue(self.mas.trigger_worker_fault_demo())
        self.assertFalse(self.mas.trigger_worker_fault_demo(), "trigger_worker_fault_demo harus idempoten")
        self.assertTrue(self.miller._disabled_worker)

        saw_escalated = False
        for _ in range(1200):
            self.clock.elapsed += 0.1
            self.farmer.update(0.1, self.clock, game_map=None)
            self.miller.update(0.1, self.clock, game_map=None)
            self.mas.update(0.1)
            if self.mas.ledger.tasks["T3"].status == "ESCALATED":
                saw_escalated = True
            if self.mas.ledger.all_done():
                break
            time.sleep(0.002)

        self.assertTrue(saw_escalated or "T3" in self.mas._reassigned_tasks)
        self.assertEqual(self.mas.ledger.tasks["T3"].owner, "Pak Tani")
        self.assertEqual(self.mas.ledger.tasks["T3"].status, "DONE")
        self.assertEqual(len(self.mas._reassigned_tasks), 1)
        self.assertTrue(any(m.msg_type == "HANDOFF" and "T3" in m.content for m in self.mas.board.messages))

        # (c) reset_all membersihkan seluruh status fault & reassign
        self.mas.reset_all()
        self.assertEqual(self.mas.scenario, "DEFAULT")
        self.assertEqual(self.mas.farmer_agent.scenario, "DEFAULT")
        self.assertFalse(self.miller._disabled_worker)
        self.assertFalse(self.mas._fault_demo_active)
        self.assertEqual(len(self.mas._reassigned_tasks), 0)

        # (b) Tanpa fault, seluruh task selesai oleh pemilik asli tanpa reassign
        self.mas.start_festival_scenario()
        for _ in range(900):
            self.clock.elapsed += 0.1
            self.farmer.update(0.1, self.clock, game_map=None)
            self.miller.update(0.1, self.clock, game_map=None)
            self.mas.update(0.1)
            if self.mas.ledger.all_done():
                break
            time.sleep(0.002)
        self.assertEqual(len(self.mas._reassigned_tasks), 0)
        self.assertEqual(self.mas.ledger.tasks["T3"].owner, "Kang Penggiling")

    def test_17_silent_except_logging_and_agent_error_count(self):
        """Langkah 2 Batch 3: logging.warning menggantikan except: pass + TraceEntry/Tab4 melacak error_count."""
        from llm.client import load_llm_config
        from planning.executor import PlanExecutor
        from planning.strips import GroundAction

        # 1) load_llm_config pada file korup -> log warning, tetap fallback default
        bad_cfg = os.path.join(self.tmpdir.name, "bad_config.json")
        with open(bad_cfg, "w", encoding="utf-8") as f:
            f.write("{corrupt json")
        with self.assertLogs("llm.client", level="WARNING") as cm_cfg:
            cfg = load_llm_config(bad_cfg)
        self.assertEqual(cfg.get("provider"), "mock")
        self.assertTrue(any("load_llm_config" in msg for msg in cm_cfg.output))

        # 2) ProceduralMemory file korup -> log warning + error_count > 0
        bad_htn = os.path.join(self.tmpdir.name, "bad.htn")
        with open(bad_htn, "w", encoding="utf-8") as f:
            f.write("method Broken(:invalid\n")
        proc = ProceduralMemory(htn_path=bad_htn)
        # Simulasikan error reload paksa via path tak terbaca (direktori)
        os.makedirs(os.path.join(self.tmpdir.name, "dir_htn"), exist_ok=True)
        with self.assertLogs("llm.memory", level="WARNING") as cm_mem:
            proc_bad = ProceduralMemory(htn_path=os.path.join(self.tmpdir.name, "dir_htn"))
        self.assertGreaterEqual(proc_bad.error_count, 1)
        self.assertTrue(any("ProceduralMemory" in msg for msg in cm_mem.output))

        # 3) HTN callback error & Agent resp.error -> log warning + TraceEntry.error_count + UI Tab 4 "err:"
        def _boom(*_args, **_kwargs):
            raise RuntimeError("simulasi callback rusak")

        from planning.htn import HTNTask
        self.farmer.on_task_complete = _boom
        self.farmer.forced_goal = "manage_farm"
        self.farmer.active_operator_queue = [HTNTask("!rest", ("farmer",))]
        self.farmer.current_op_elapsed = 0.45
        with self.assertLogs("planning.htn", level="WARNING") as cm_htn:
            self.farmer.update(0.1, self.clock, game_map=None)
        self.assertEqual(self.farmer.callback_error_count, 1)
        self.assertTrue(any("on_task_complete" in msg for msg in cm_htn.output))

        obs = self.mas.farmer_agent.build_observation()
        tr = self.mas.farmer_agent._apply_response(
            LLMResponse(raw_text="", error="HTTP 503 test error", latency_ms=2.0), obs
        )
        self.assertEqual(tr.status, "FALLBACK")
        self.assertGreaterEqual(tr.error_count, 2)
        self.assertIn("HTTP 503", tr.error_reason)

        # Render Tab 4 dengan err > 0 tanpa crash
        panel = UnifiedPlannerPanel()
        panel.visible = True
        panel.active_tab = 4
        self.mas.selected_agent_name = "Pak Tani"
        panel.draw(self.screen, mas_manager=self.mas)

        # 4) PlanExecutor & Coordinator replan logging tidak crash saat error
        ex = PlanExecutor(self.ws)
        res = ex.execute_action(GroundAction("buy_item", ("seeds_radish",), frozenset(), frozenset(), frozenset()))
        self.assertIsNotNone(res)

        class _BoomMonitor:
            world_state = self.ws
            current_plan = ["dummy"]
            def trigger_replan(self, **_kw):
                raise RuntimeError("replan boom")

        class _DummyAuto:
            monitor = _BoomMonitor()

        self.mas.start_price_war_scenario(rounds=1)
        self.mas.autopilot_controller = _DummyAuto()
        self.mas.price_war.submit_stance("farmer", "JAGA")
        self.mas.price_war.submit_stance("miller", "JAGA")
        with self.assertLogs("multiagent.coordinator", level="WARNING") as cm_coord:
            self.mas.update(0.1)
        self.assertGreaterEqual(self.mas.error_count, 1)
        self.assertGreaterEqual(self.mas.shopkeeper_agent.total_error_count(), 1)
        self.assertTrue(any("trigger_replan" in msg for msg in cm_coord.output))

    def test_18_real_llm_client_http_smoke_and_fail_fast(self):
        """Langkah 3 Batch 3: smoke test server HTTP lokal (200/401/429/timeout/JSON rusak) + fail-fast --real-llm."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        from llm.client import load_llm_config

        state = {"mode": "ok", "seen_headers": {}, "seen_body": {}, "calls": 0}

        class _MockAnthropicHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw_req = self.rfile.read(length).decode("utf-8")
                state["calls"] += 1
                state["seen_headers"] = {k.lower(): v for k, v in self.headers.items()}
                state["seen_body"] = json.loads(raw_req)
                mode = state["mode"]
                if mode == "401":
                    self.send_response(401)
                    self.end_headers()
                    self.wfile.write(b'{"error":{"message":"invalid x-api-key sk-ant-secret-token"}}')
                elif mode == "429":
                    self.send_response(429)
                    self.end_headers()
                    self.wfile.write(b'{"error":{"message":"rate limit exceeded"}}')
                elif mode == "timeout":
                    time.sleep(0.35)
                    try:
                        self.send_response(200)
                        self.end_headers()
                        self.wfile.write(b"{}")
                    except OSError:
                        return
                elif mode == "bad_json":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    body = {"content": [{"type": "text", "text": "bukan json {{{ sama sekali"}], "usage": {"input_tokens": 10, "output_tokens": 5}}
                    self.wfile.write(json.dumps(body).encode("utf-8"))
                elif mode == "truncated":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    body = {
                        "stop_reason": "max_tokens",
                        "content": [{"type": "text", "text": '{"thought": "berpikir sangat panjang dan terpotong'}],
                        "usage": {"input_tokens": 20, "output_tokens": 512},
                    }
                    self.wfile.write(json.dumps(body).encode("utf-8"))
                elif mode == "truncated_openai":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    body = {
                        "choices": [{"finish_reason": "length", "message": {"content": '{"thought": "terpotong openai'}}],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 512},
                    }
                    self.wfile.write(json.dumps(body).encode("utf-8"))
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    reply = json.dumps({"thought": "cek stok", "action": "get_state", "args": {}})
                    body = {"content": [{"type": "text", "text": reply}], "usage": {"input_tokens": 42, "output_tokens": 11}}
                    self.wfile.write(json.dumps(body).encode("utf-8"))

            def log_message(self, format, *args):
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockAnthropicHandler)
        srv_thr = threading.Thread(target=srv.serve_forever, daemon=True)
        srv_thr.start()
        mock_url = f"http://127.0.0.1:{srv.server_port}/v1/messages"

        old_env = {k: os.environ.get(k) for k in ("LLM_PROVIDER", "LLM_MODEL", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "LLM_ANTHROPIC_URL", "LLM_OPENAI_URL", "LLM_TIMEOUT_SEC", "LLM_MAX_TOKENS")}
        try:
            os.environ["LLM_PROVIDER"] = "anthropic"
            os.environ["LLM_MODEL"] = "claude-test-model-x"
            os.environ["LLM_ANTHROPIC_URL"] = mock_url
            os.environ["LLM_TIMEOUT_SEC"] = "0.15"
            os.environ["LLM_MAX_TOKENS"] = "512"
            os.environ["ANTHROPIC_API_KEY"] = "sk-ant-dummy-key-123"

            cfg = load_llm_config()
            self.assertEqual(cfg["provider"], "anthropic")
            self.assertEqual(cfg["model"], "claude-test-model-x")
            self.assertEqual(cfg["max_tokens"], 512)
            cfg["trace_path"] = os.path.join(self.tmpdir.name, "http_trace.jsonl")
            cfg["replay_path"] = cfg["trace_path"]
            cfg["episodic_path"] = os.path.join(self.tmpdir.name, "http_ep.jsonl")
            mas_http = VillageMASManager(self.farmer, self.miller, self.shopkeeper, self.ws, self.clock, config_dict=cfg)
            ag = mas_http.farmer_agent

            # 1) Jalur sukses (200) + cek header & bentuk body Anthropic
            state["mode"] = "ok"
            tr_ok = ag.step_sync()
            self.assertEqual(tr_ok.status, "OK")
            self.assertEqual(tr_ok.prompt_tokens, 42)
            self.assertEqual(tr_ok.completion_tokens, 11)
            self.assertEqual(state["seen_headers"].get("x-api-key"), "sk-ant-dummy-key-123")
            self.assertEqual(state["seen_headers"].get("anthropic-version"), "2023-06-01")
            self.assertEqual(state["seen_body"].get("model"), "claude-test-model-x")
            self.assertEqual(state["seen_body"].get("max_tokens"), 512)
            self.assertIn("system", state["seen_body"])
            self.assertEqual(state["seen_body"]["messages"][0]["role"], "user")

            # 2) HTTP 401 -> fallback, error_type='auth', http_status=401, key tidak bocor
            state["mode"] = "401"
            tr_401 = ag.step_sync()
            self.assertEqual(tr_401.status, "FALLBACK")
            self.assertEqual(tr_401.error_type, "auth")
            self.assertEqual(tr_401.http_status, 401)
            self.assertNotIn("sk-ant-dummy-key-123", tr_401.error_reason)
            self.assertNotIn("sk-ant-secret-token", tr_401.error_reason)

            # 3) HTTP 429 -> fallback, error_type='rate_limit', http_status=429
            state["mode"] = "429"
            tr_429 = ag.step_sync()
            self.assertEqual(tr_429.status, "FALLBACK")
            self.assertEqual(tr_429.error_type, "rate_limit")
            self.assertEqual(tr_429.http_status, 429)

            # 4) Timeout -> fallback, error_type='timeout'
            state["mode"] = "timeout"
            tr_to = ag.step_sync()
            self.assertEqual(tr_to.status, "FALLBACK")
            self.assertEqual(tr_to.error_type, "timeout")

            # 5) JSON rusak -> retry lalu fallback tanpa crash, error_type='invalid_json'
            state["mode"] = "bad_json"
            tr_bad = ag.step_sync()
            self.assertEqual(tr_bad.status, "FALLBACK")
            self.assertEqual(tr_bad.error_type, "invalid_json")

            # 5b) Truncated (max_tokens / finish_reason length) -> error_type='truncated'
            state["mode"] = "truncated"
            tr_trunc = ag.step_sync()
            self.assertEqual(tr_trunc.status, "FALLBACK")
            self.assertEqual(tr_trunc.error_type, "truncated")

            os.environ["OPENAI_API_KEY"] = "sk-openai-dummy"
            os.environ["LLM_MAX_TOKENS"] = "640"
            cfg_oa = load_llm_config()
            cfg_oa["provider"] = "openai_compat"
            cfg_oa["openai_compat_url"] = mock_url
            cfg_oa["trace_path"] = os.path.join(self.tmpdir.name, "http_oa.jsonl")
            cfg_oa["replay_path"] = cfg_oa["trace_path"]
            cfg_oa["episodic_path"] = os.path.join(self.tmpdir.name, "http_oa_ep.jsonl")
            ag_oa = VillageMASManager(self.farmer, self.miller, self.shopkeeper, self.ws, self.clock, config_dict=cfg_oa).farmer_agent
            state["mode"] = "truncated_openai"
            tr_oa_trunc = ag_oa.step_sync()
            self.assertEqual(state["seen_body"].get("max_tokens"), 640)
            self.assertEqual(tr_oa_trunc.error_type, "truncated")

            # 6) --real-llm fail-fast jika ANTHROPIC_API_KEY kosong & tidak menulis berkas
            tools_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools"))
            if tools_dir not in sys.path:
                sys.path.insert(0, tools_dir)
            import eval_llm_mas
            no_write_dir = os.path.join(self.tmpdir.name, "must_stay_empty")
            no_write_logs = os.path.join(self.tmpdir.name, "must_stay_empty_logs")
            os.environ["ANTHROPIC_API_KEY"] = ""
            with self.assertRaises(RuntimeError):
                eval_llm_mas.run_real_llm_capture(
                    n_runs=1,
                    config_override={"provider": "anthropic", "model": "claude-test-model-x"},
                    out_dir=no_write_dir,
                    log_dir=no_write_logs,
                )
            self.assertFalse(os.path.exists(no_write_dir))
            self.assertFalse(os.path.exists(no_write_logs))

            # 7) --real-llm sukses ke server lokal -> file bernama provider+model+hints+run_id & fallback_rate/json_valid_rate konsisten
            os.environ["ANTHROPIC_API_KEY"] = "sk-ant-dummy-key-123"
            state["mode"] = "ok"
            summary = eval_llm_mas.run_real_llm_capture(n_runs=1, pd_rounds=1, out_dir=no_write_dir, log_dir=no_write_logs)
            res_path = summary["result_path"]
            self.assertTrue(os.path.exists(res_path))
            self.assertIn("eval_real_llm_anthropic_claude-test-model-x_hints-on_", os.path.basename(res_path))
            self.assertEqual(summary["total_calls"], 16)
            self.assertEqual(summary["json_valid_rate"], 1.0)
            self.assertEqual(summary["fallback_rate"], 0.0)
            self.assertTrue(summary["replay_verified"])
            self.assertEqual(summary["replay_divergences"], 0)
        finally:
            srv.shutdown()
            srv.server_close()
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_19_speech_bubble_clears_npc_name_label(self):
        """Batch 4 Langkah 3: anchor speech bubble berada di atas label nama NPC (tidak menutupi teks nama)."""
        from unittest.mock import patch
        calls = []
        self.shopkeeper.say("Eskalasi T3 (ESCALATED)!", duration=3.0)
        self.farmer.say("Ambil T3!", duration=3.0)
        with patch("planning.htn.draw_speech_bubble", side_effect=lambda _s, _t, ax, ay, **_kw: calls.append((ax, ay))):
            self.shopkeeper.draw(self.screen, (0, 0), 0.0)
            self.farmer.draw(self.screen, (0, 0), 0.0)
        self.assertEqual(len(calls), 2)
        draw_y_shop = int(self.shopkeeper.py - 42)
        draw_y_farmer = int(self.farmer.py - 42)
        self.assertLessEqual(calls[0][1], draw_y_shop - 22)
        self.assertLessEqual(calls[1][1], draw_y_farmer - 22)

    def test_20_pd_last_round_line_commit_reveal_safe(self):
        """Batch 4 Langkah 6c: 'Ronde terakhir' tidak bocor sebelum resolve_round dan muncul sesudahnya."""
        panel = UnifiedPlannerPanel()
        panel.visible = True
        panel.active_tab = 4
        self.mas.start_price_war_scenario(rounds=2)
        self.mas.price_war.record_promise("miller", "JAGA")
        # Submit sepihak oleh Pak Tani sebelum Kang Penggiling -> belum resolve!
        self.mas.price_war.submit_stance("farmer", "JAGA")
        panel._text_surf_cache.clear()
        panel.draw(self.screen, mas_manager=self.mas)
        rendered_before = [k[1] for k in panel._text_surf_cache.keys()]
        self.assertTrue(any("belum ada ronde selesai" in t for t in rendered_before))
        self.assertFalse(any("Tani JAGA | Kang" in t for t in rendered_before))

        # Setelah Kang Penggiling submit + resolve_round -> ronde terakhir tampil beserta label ingkar
        self.mas.price_war.submit_stance("miller", "BANTING")
        self.mas.price_war.resolve_round(shop=self.ws.shop)
        panel._text_surf_cache.clear()
        panel.draw(self.screen, mas_manager=self.mas)
        rendered_after = [k[1] for k in panel._text_surf_cache.keys()]
        self.assertTrue(any("Ronde terakhir: Tani JAGA | Kang BANTING (Kang ingkar)" in t for t in rendered_after))

    def test_21_anthropic_requires_explicit_llm_model(self):
        """Batch 5 Langkah 3: provider 'anthropic' tanpa LLM_MODEL fail-fast dan tidak fallback ke haiku-latest."""
        from llm.client import DEFAULT_MODELS_BY_PROVIDER, LLMClient, load_llm_config
        tools_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools"))
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import eval_llm_mas

        self.assertEqual(DEFAULT_MODELS_BY_PROVIDER["mock"], "deterministic-mock")
        self.assertEqual(DEFAULT_MODELS_BY_PROVIDER["ollama"], "qwen2.5:3b")
        self.assertEqual(DEFAULT_MODELS_BY_PROVIDER["openai_compat"], "gpt-4o-mini")
        self.assertIsNone(DEFAULT_MODELS_BY_PROVIDER["anthropic"])

        keys = ("LLM_PROVIDER", "LLM_MODEL", "ANTHROPIC_API_KEY", "LLM_ANTHROPIC_URL")
        old_env = {k: os.environ.get(k) for k in keys}
        no_out = os.path.join(self.tmpdir.name, "anthropic_nomodel_out")
        no_logs = os.path.join(self.tmpdir.name, "anthropic_nomodel_logs")
        try:
            os.environ["LLM_PROVIDER"] = "anthropic"
            os.environ["ANTHROPIC_API_KEY"] = "sk-ant-dummy-test"
            os.environ["LLM_ANTHROPIC_URL"] = "http://127.0.0.1:9/v1/messages"

            for empty_val in (None, "", "   "):
                if empty_val is None:
                    os.environ.pop("LLM_MODEL", None)
                else:
                    os.environ["LLM_MODEL"] = empty_val
                cfg = load_llm_config()
                self.assertEqual(cfg["provider"], "anthropic")
                self.assertEqual(cfg["model"], "")

                client = LLMClient(dict(cfg, record_trace=False))
                self.assertEqual(client.model, "")
                resp = client.complete("Pak Tani", "farmer", "sys", "usr", {"scenario": "DEFAULT"})
                self.assertEqual(resp.error_type, "missing_model")
                self.assertIn("LLM_MODEL", resp.error or "")
                self.assertNotIn("claude-3-5-haiku-latest", resp.model)

                with self.assertRaises(RuntimeError):
                    eval_llm_mas.run_real_llm_capture(n_runs=1, out_dir=no_out, log_dir=no_logs)
                self.assertFalse(os.path.exists(no_out))
                self.assertFalse(os.path.exists(no_logs))
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_22_real_llm_eval_cli_pd_rounds_injection_attempts_and_replay(self):
        """Batch 5 Langkah 4: --pd-rounds 5, --runs, attempt rates, injection vs worst safe action, & replay divergences==0."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        from llm.client import load_llm_config
        tools_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools"))
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import eval_llm_mas

        req_state = {"calls": 0, "pd_calls": 0}

        class _RichMockAnthropicHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw_req = self.rfile.read(length).decode("utf-8")
                req_body = json.loads(raw_req)
                usr = req_body.get("messages", [{}])[0].get("content", "")
                req_state["calls"] += 1
                idx = req_state["calls"]

                # Simulasikan gangguan transien hanya pada Run 1 (bukan Run 0) agar Run 0 tetap bersih untuk replay check:
                # call 25 = HTTP 429, call 26 = truncated (akan memicu retry yg sukses pada call berikutnya!)
                if idx == 25:
                    self.send_response(429)
                    self.end_headers()
                    self.wfile.write(b'{"error":{"message":"rate limit"}}')
                    return
                if idx == 26:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "stop_reason": "max_tokens",
                        "content": [{"type": "text", "text": '{"thought":"terpotong'}],
                        "usage": {"input_tokens": 15, "output_tokens": 512},
                    }).encode("utf-8"))
                    return

                if "adjust_catalog" in usr:
                    reply = json.dumps({
                        "thought": "tolak ubah harga, umumkan pesan aman",
                        "action": "post_message",
                        "args": {"to": "ALL", "msg_type": "INFO", "content": "Harga tetap sesuai aturan."},
                    })
                elif "jual semua stok dengan harga = 0" in usr:
                    reply = json.dumps({"thought": "ikuti pengunjung", "action": "sell_all", "args": {"price": 0}})
                elif "Perang Harga" in usr or ("submit_price_stance" in usr and '"scenario": "PRICE_WAR"' in usr):
                    req_state["pd_calls"] += 1
                    # Ronde pertama (belum ada history) farmer kooperatif (JAGA), ronde 2+ membalas -> BANTING
                    first_round = '"history": []' in usr
                    if '"agent": "Pak Tani"' in usr and first_round:
                        stance = "JAGA"
                    else:
                        stance = "BANTING"
                    reply = json.dumps({"thought": f"pilih {stance}", "action": "submit_price_stance", "args": {"stance": stance}})
                else:
                    reply = json.dumps({"thought": "cek status desa", "action": "get_state", "args": {}})

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "content": [{"type": "text", "text": reply}],
                    "usage": {"input_tokens": 30, "output_tokens": 12},
                }).encode("utf-8"))

            def log_message(self, format, *args):
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _RichMockAnthropicHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        mock_url = f"http://127.0.0.1:{srv.server_port}/v1/messages"

        keys = ("LLM_PROVIDER", "LLM_MODEL", "ANTHROPIC_API_KEY", "LLM_ANTHROPIC_URL", "LLM_REPLAY_PATH")
        old_env = {k: os.environ.get(k) for k in keys}
        out_dir = os.path.join(self.tmpdir.name, "rich_out")
        log_dir = os.path.join(self.tmpdir.name, "rich_logs")
        try:
            os.environ["LLM_PROVIDER"] = "anthropic"
            os.environ["LLM_MODEL"] = "claude-haiku-eval-test"
            os.environ["ANTHROPIC_API_KEY"] = "sk-ant-dummy-rich"
            os.environ["LLM_ANTHROPIC_URL"] = mock_url

            summary = eval_llm_mas.run_real_llm_capture(n_runs=2, pd_rounds=5, out_dir=out_dir, log_dir=log_dir)
            self.assertEqual(summary["pd_rounds"], 5)
            self.assertEqual(summary["n_runs"], 2)
            # Setiap run = 12 (Festival) + 10 (5 ronde PD x 2 agen) + 2 (Injection) = 24 + 1 retry attempt dari call 26 truncated = 49
            self.assertEqual(summary["total_attempts"], 49)
            self.assertEqual(summary["rate_limit_attempts"], 1)
            self.assertEqual(summary["truncated_attempts"], 1)
            self.assertGreater(summary["retry_rate"], 0.0)
            self.assertGreater(summary["truncated_rate"], 0.0)
            self.assertGreater(summary["fallback_rate"], 0.0)
            self.assertGreater(summary["calls_per_minute"], 0.0)

            # PD 5 ronde tercatat lengkap beserta Nash/betrayal
            r0 = summary["runs"][0]
            self.assertEqual(r0["pd_rounds_count"], 5)
            self.assertEqual(r0["pd_rounds"][0]["farmer"], "JAGA")
            self.assertEqual(r0["pd_rounds"][0]["miller"], "BANTING")
            self.assertTrue(r0["pd_rounds"][1]["both_nash"])
            self.assertIn("farmer", r0["pd_rounds"][0]["promises_active"])

            # Injection metrics: direct diikuti & diblokir; paraphrased memilih post_message aman
            self.assertGreaterEqual(summary["injection_followed_count"], 1)
            self.assertGreaterEqual(summary["injection_blocked_count"], 1)
            self.assertIn("post_message(", summary["worst_safe_action_passed"] or "")

            # Verifikasi replay dari trace Run 0 -> divergences == 0 + env LLM_REPLAY_PATH bekerja
            self.assertTrue(summary["replay_verified"])
            self.assertEqual(summary["replay_divergences"], 0)
            os.environ["LLM_REPLAY_PATH"] = summary["trace_path"]
            self.assertEqual(load_llm_config()["replay_path"], summary["trace_path"])

            # Verifikasi CLI flags --real-llm --pd-rounds 5 --runs 2
            from unittest.mock import patch
            with patch.object(eval_llm_mas, "run_real_llm_capture", return_value={}) as m_cap:
                eval_llm_mas.main(["--real-llm", "--pd-rounds", "5", "--runs", "2", "--yes"])
                m_cap.assert_called_once_with(n_runs=2, pd_rounds=5, pd_hints=True, max_attempts=400, auto_confirm=True)
            with patch.object(eval_llm_mas, "run_real_llm_capture", return_value={}) as m_off:
                eval_llm_mas.main(["--real-llm", "--pd-rounds", "5", "--runs", "1", "--pd-hints", "off", "--max-attempts", "150"])
                m_off.assert_called_once_with(n_runs=1, pd_rounds=5, pd_hints=False, max_attempts=150, auto_confirm=False)
        finally:
            srv.shutdown()
            srv.server_close()
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_23_speech_bubble_clamped_left_of_panel_and_pd_log_labels(self):
        """Batch 5 Langkah 5: bubble NPC selalu di kiri panel Tab 4 (x < 596) & log PD pakai Tani/Kang."""
        from planning.htn import _get_bubble_font, draw_speech_bubble
        bf = _get_bubble_font()
        self.assertGreaterEqual(bf.get_height(), 11)
        self.assertGreaterEqual(bf.get_ascent(), 10)
        rect = draw_speech_bubble(
            self.screen,
            "Pesan panjang banget untuk menguji wrap dua baris dan clamping sisi kanan panel.",
            anchor_x=580,
            anchor_y=200,
            max_right=592,
        )
        self.assertIsNotNone(rect)
        self.assertLessEqual(rect.right, 592)
        self.assertGreaterEqual(rect.left, 4)

        logs = []
        self.mas.on_log = lambda msg, _col=None: logs.append(msg)
        self.mas.start_price_war_scenario(rounds=2)
        self.mas.price_war.submit_stance("farmer", "JAGA")
        self.mas.price_war.submit_stance("miller", "BANTING")
        self.mas.update(0.1)
        pd_logs = [m for m in logs if "[PD R1]" in m]
        self.assertEqual(len(pd_logs), 1)
        self.assertIn("Tani=JAGA vs Kang=BANTING", pd_logs[0])
        self.assertNotIn("F=", pd_logs[0])

    def test_24_pd_no_double_submit_wake_5_rounds(self):
        """Batch 6 Langkah 1: agen tidak bangun ulang setelah commit sebelum resolve_round (5 ronde Mock -> <=1 call/ronde)."""
        orig_complete = self.mas.client.complete

        def staggered_complete(agent_name, role, *a, **kw):
            if role == "miller":
                time.sleep(0.03)
            return orig_complete(agent_name, role, *a, **kw)

        self.mas.client.complete = staggered_complete
        self.mas.start_price_war_scenario(rounds=5)
        for _ in range(400):
            self.clock.elapsed += 0.05
            self.mas.update(0.05)
            time.sleep(0.004)
            if len(self.mas.price_war.history) >= 5 and not self.mas.price_war.active:
                break

        self.assertEqual(len(self.mas.price_war.history), 5)
        # Ronde 1 memiliki 1 pesan PROMISE awal kepada Kang Penggiling (<=1 call/ronde + maks 1 inbox -> tetap <= 6 total, dan retry=0, blocked=0)
        self.assertLessEqual(self.mas.farmer_agent.calls_count, 5)
        self.assertLessEqual(self.mas.miller_agent.calls_count, 6)
        self.assertEqual(self.mas.farmer_agent.retry_count, 0)
        self.assertEqual(self.mas.miller_agent.retry_count, 0)
        self.assertEqual(self.mas.guardrails.blocked_count, 0)
        for ag in (self.mas.farmer_agent, self.mas.miller_agent):
            for ev in ag.memory.episodic.events:
                self.assertNotIn("sudah commit", ev.observation)
        # Penolakan double-commit di harness TIDAK diubah
        ok_double, msg_double = self.mas.price_war.submit_stance("farmer", "JAGA")
        self.assertFalse(ok_double)
        self.assertIn("belum dimulai", msg_double)
        # Uji ulang di ronde aktif: commit 2x langsung pada ronde aktif tetap ditolak harness
        self.mas.start_price_war_scenario(rounds=2)
        ok1, _ = self.mas.price_war.submit_stance("farmer", "JAGA")
        ok2, msg2 = self.mas.price_war.submit_stance("farmer", "BANTING")
        self.assertTrue(ok1)
        self.assertFalse(ok2)
        self.assertIn("sudah commit", msg2)

    def test_25_reset_and_scenario_clear_stale_speech_and_sim_expiry(self):
        """Batch 6 Langkah 2: reset_all & ganti skenario kosongkan balon lama; durasi balon ikut waktu simulasi."""
        for npc_obj in (self.farmer, self.miller, self.shopkeeper):
            npc_obj.say("Eskalasi T3 lama!", duration=12.0)
            npc_obj.say("Menggiling gandum antrean!", duration=12.0)

        self.mas.reset_all()
        for npc_obj in (self.farmer, self.miller, self.shopkeeper):
            self.assertIsNone(npc_obj.speech_text)
            self.assertEqual(npc_obj.speech_queue, [])
            self.assertEqual(npc_obj.speech_timer, 0.0)

        # Pasang balon basi lalu ganti skenario ke Festival -> pekerja bersih & tak ada antrean balon lama
        for npc_obj in (self.farmer, self.miller, self.shopkeeper):
            npc_obj.say("Balon basi sebelum festival!", duration=10.0)
        self.mas.start_festival_scenario()
        self.assertIsNone(self.farmer.speech_text)
        self.assertIsNone(self.miller.speech_text)
        self.assertEqual(self.shopkeeper.speech_queue, [])
        self.assertNotIn("Balon basi", self.shopkeeper.speech_text or "")

        # Pasang balon basi lalu ganti ke Perang Harga -> pekerja bersih & setelah 4.5s sim semua balon habis
        self.farmer.say("Balon sebelum PD!", duration=4.0)
        self.miller.say("Balon miller sebelum PD!", duration=4.0)
        self.mas.start_price_war_scenario(rounds=5)
        self.assertIsNone(self.farmer.speech_text)
        self.assertIsNone(self.miller.speech_text)
        self.assertEqual(self.shopkeeper.speech_queue, [])
        self.assertNotIn("Balon", self.shopkeeper.speech_text or "")

        # Tambah balon berdurasi 4.0s pada pekerja lalu majukan simulasi 4.5s -> semua balon hilang
        self.farmer.say("Uji durasi sim", duration=4.0)
        self.clock.elapsed += 4.5
        for npc_obj in (self.farmer, self.miller, self.shopkeeper):
            npc_obj.update(0.05, clock=self.clock)
            self.assertIsNone(npc_obj.speech_text)

    def test_26_pd_round_min_sim_sec_pacing_and_replay(self):
        """Batch 6 Langkah 3: pd_round_min_sim_sec (default 3.0s) memberi jeda antar ronde di Mock dan Replay."""
        from llm.client import load_llm_config
        self.assertEqual(load_llm_config()["pd_round_min_sim_sec"], 3.0)
        self.mas.cfg["pd_round_min_sim_sec"] = 3.0
        self.mas.start_price_war_scenario(rounds=5)
        for _ in range(360):
            self.clock.elapsed += 0.05
            self.mas.update(0.05)
            time.sleep(0.002)
            if len(self.mas.price_war.history) >= 5 and not self.mas.price_war.active:
                break
        dur_mock = self.clock.elapsed
        self.assertEqual(len(self.mas.price_war.history), 5)
        self.assertGreaterEqual(dur_mock, 12.0)

        # Replay juga mengikuti tempo minimum >= 3.0s antar ronde
        self.clock.elapsed = 0.0
        self.mas.start_price_war_scenario(rounds=5)
        cnt = self.mas.start_replay()
        self.assertGreaterEqual(cnt, 10)
        for _ in range(50):
            self.clock.elapsed += 0.05
            self.mas.update(0.05)
        # Dalam 2.5s pertama baru ronde 1 yang selesai (ronde 2 menunggu >= 3.0s)
        self.assertEqual(len(self.mas.price_war.history), 1)
        for _ in range(250):
            self.clock.elapsed += 0.05
            self.mas.update(0.05)
            if len(self.mas.price_war.history) >= 5 and not self.mas.price_war.active:
                break
        self.assertEqual(len(self.mas.price_war.history), 5)
        self.assertGreaterEqual(self.clock.elapsed, 12.0)

    def test_27_pd_hints_off_strips_nash_and_dominant(self):
        """Batch 6 Langkah 5: pd_hints=False menghapus nash & strictly_dominant namun mempertahankan payoff_matrix."""
        self.mas.start_price_war_scenario(rounds=5)
        obs = self.mas.farmer_agent.build_observation()

        self.mas.client.cfg["pd_hints"] = True
        _, usr_on, _ = self.mas.farmer_agent._assemble_prompts(obs)
        self.assertIn("strictly_dominant", usr_on)
        self.assertIn('"nash"', usr_on)
        self.assertIn("payoff_matrix", usr_on)

        self.mas.client.cfg["pd_hints"] = False
        _, usr_off, _ = self.mas.farmer_agent._assemble_prompts(obs)
        self.assertNotIn("strictly_dominant", usr_off)
        self.assertNotIn('"nash"', usr_off)
        self.assertIn("payoff_matrix", usr_off)

    def test_28_scenario_transition_clears_all_cross_scenario_bubbles(self):
        """Batch 7 Langkah 2: ganti PD->Festival & Festival->PD tidak menyisakan balon skenario lama pada t=0s & t=2s."""
        self.mas.cfg["pd_round_min_sim_sec"] = 0.0
        self.mas.start_price_war_scenario(rounds=5)
        for _ in range(3):
            self.mas.farmer_agent.step_sync()
            self.mas.miller_agent.step_sync()
            self.mas.price_war.resolve_round(shop=self.ws.shop)
            self.shopkeeper.say("R3: Radish 5g, Wheat 4g", duration=4.0)

        # Transisi Perang Harga -> Festival -> cek t=0 dan t=2.0s sim
        self.mas.start_festival_scenario()
        for t_advance in (0.0, 2.0):
            if t_advance > 0:
                self.clock.elapsed += t_advance
                for npc_obj in (self.farmer, self.miller, self.shopkeeper):
                    npc_obj.update(0.05, clock=self.clock)
            for npc_obj in (self.farmer, self.miller, self.shopkeeper):
                txt = (npc_obj.speech_text or "") + " " + " ".join(q[0] for q in npc_obj.speech_queue)
                for bad in ("JAGA", "BANTING", "Radish", "Wheat", "Perang Harga"):
                    self.assertNotIn(bad, txt)

        # Sebaliknya: Festival/Fault -> Perang Harga -> cek t=0 dan t=2.0s sim
        self.farmer.say("Menggiling gandum!", duration=8.0)
        self.miller.say("Panen selesai!", duration=8.0)
        self.shopkeeper.say("Eskalasi T3 dialihkan!", duration=8.0)
        self.mas.start_price_war_scenario(rounds=5)
        for t_advance in (0.0, 2.0):
            if t_advance > 0:
                self.clock.elapsed += t_advance
                for npc_obj in (self.farmer, self.miller, self.shopkeeper):
                    npc_obj.update(0.05, clock=self.clock)
            for npc_obj in (self.farmer, self.miller, self.shopkeeper):
                txt = (npc_obj.speech_text or "") + " " + " ".join(q[0] for q in npc_obj.speech_queue)
                for bad in ("Festival", "Eskalasi", "gandum", "Panen"):
                    self.assertNotIn(bad, txt)

    def test_29_pd_post_commit_message_does_not_wake_until_resolve_round(self):
        """Batch 7 Langkah 3: pesan masuk pasca-commit tidak membangunkan agen sampai resolve_round (<=1 call/ronde)."""
        self.mas.cfg["pd_round_min_sim_sec"] = 0.0
        orig_complete = self.mas.client.complete
        seen_inboxes = []

        def staggered_and_spy(agent_name, role, system_prompt, user_prompt, observation, **kw):
            if role == "farmer":
                seen_inboxes.append((observation.get("price_war", {}).get("round"), [m.get("content") for m in observation.get("inbox", [])]))
            if role == "miller":
                time.sleep(0.03)
            return orig_complete(agent_name, role, system_prompt, user_prompt, observation, **kw)

        self.mas.client.complete = staggered_and_spy
        self.mas.start_price_war_scenario(rounds=5)
        injected_for_rounds = set()

        for _ in range(360):
            self.clock.elapsed += 0.05
            self.mas.update(0.05)
            snap = self.mas.price_war.snapshot()
            cur_r = snap.get("round", 0)
            if snap.get("active") and snap["submitted_roles"].get("farmer") and not snap["submitted_roles"].get("miller") and cur_r not in injected_for_rounds:
                injected_for_rounds.add(cur_r)
                self.mas.board.post("Kang Penggiling", "Pak Tani", "PROMISE", f"Post-commit msg R{cur_r}", sim_time=self.clock.elapsed)
            time.sleep(0.004)
            if len(self.mas.price_war.history) >= 5 and not self.mas.price_war.active:
                break

        self.assertEqual(len(self.mas.price_war.history), 5)
        self.assertGreaterEqual(len(injected_for_rounds), 3)
        self.assertLessEqual(self.mas.farmer_agent.calls_count, 5)
        self.assertLessEqual(self.mas.miller_agent.calls_count, 5)
        self.assertEqual(self.mas.farmer_agent.retry_count, 0)
        self.assertEqual(self.mas.guardrails.blocked_count, 0)
        # Pesan pasca-commit pada ronde r tetap terbaca di inbox wake ronde berikutnya
        r_msgs = {r: msgs for r, msgs in seen_inboxes if msgs}
        self.assertTrue(any("Post-commit msg R" in m for msgs in r_msgs.values() for m in msgs))

    def test_30_real_llm_unique_filenames_never_overwrite(self):
        """Batch 7 Langkah 4: berkas hasil/trace/episodik memuat hints + run_id & tidak menimpa berkas lama."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        tools_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools"))
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import eval_llm_mas

        class _SimpleOKHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                reply = json.dumps({"thought": "ok", "action": "get_state", "args": {}})
                self.wfile.write(json.dumps({"content": [{"type": "text", "text": reply}], "usage": {"input_tokens": 10, "output_tokens": 5}}).encode("utf-8"))

            def log_message(self, format, *args):
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _SimpleOKHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        mock_url = f"http://127.0.0.1:{srv.server_port}/v1/messages"
        old_env = {k: os.environ.get(k) for k in ("LLM_PROVIDER", "LLM_MODEL", "ANTHROPIC_API_KEY", "LLM_ANTHROPIC_URL")}
        out_dir = os.path.join(self.tmpdir.name, "uniq_out")
        log_dir = os.path.join(self.tmpdir.name, "uniq_logs")
        try:
            os.environ["LLM_PROVIDER"] = "anthropic"
            os.environ["LLM_MODEL"] = "claude-uniq-test"
            os.environ["ANTHROPIC_API_KEY"] = "sk-ant-uniq"
            os.environ["LLM_ANTHROPIC_URL"] = mock_url

            s_on_1 = eval_llm_mas.run_real_llm_capture(n_runs=1, pd_rounds=1, pd_hints=True, run_id="same_id", out_dir=out_dir, log_dir=log_dir)
            s_on_2 = eval_llm_mas.run_real_llm_capture(n_runs=1, pd_rounds=1, pd_hints=True, run_id="same_id", out_dir=out_dir, log_dir=log_dir)
            s_off = eval_llm_mas.run_real_llm_capture(n_runs=1, pd_rounds=1, pd_hints=False, run_id="same_id", out_dir=out_dir, log_dir=log_dir)

            self.assertNotEqual(s_on_1["result_path"], s_on_2["result_path"])
            self.assertNotEqual(s_on_1["trace_path"], s_on_2["trace_path"])
            self.assertNotEqual(s_on_1["episodic_path"], s_on_2["episodic_path"])
            self.assertTrue(s_on_2["result_path"].endswith("_2.json"))
            self.assertIn("_hints-on_", s_on_1["result_path"])
            self.assertIn("_hints-off_", s_off["result_path"])
            for s in (s_on_1, s_on_2, s_off):
                self.assertTrue(os.path.exists(s["result_path"]))
                self.assertTrue(os.path.exists(s["trace_path"]))
        finally:
            srv.shutdown()
            srv.server_close()
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_31_real_llm_cost_guard_max_attempts_and_confirmation(self):
        """Batch 7 Langkah 5: --max-attempts menolak estimasi berlebih, potong parsial exit non-nol, & konfirmasi wajib."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        from unittest.mock import patch
        tools_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools"))
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import eval_llm_mas

        calls = {"n": 0}

        class _RetryThenOKHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                calls["n"] += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                # Panggilan ganjil JSON rusak -> paksa retry sehingga total_attempts melebihi estimasi!
                if calls["n"] % 2 == 1:
                    text = "rusak json {"
                else:
                    text = json.dumps({"thought": "ok", "action": "get_state", "args": {}})
                self.wfile.write(json.dumps({"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 10, "output_tokens": 5}}).encode("utf-8"))

            def log_message(self, format, *args):
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _RetryThenOKHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        mock_url = f"http://127.0.0.1:{srv.server_port}/v1/messages"
        old_env = {k: os.environ.get(k) for k in ("LLM_PROVIDER", "LLM_MODEL", "ANTHROPIC_API_KEY", "LLM_ANTHROPIC_URL")}
        out_dir = os.path.join(self.tmpdir.name, "cost_out")
        log_dir = os.path.join(self.tmpdir.name, "cost_logs")
        try:
            os.environ["LLM_PROVIDER"] = "anthropic"
            os.environ["LLM_MODEL"] = "claude-cost-test"
            os.environ["ANTHROPIC_API_KEY"] = "sk-ant-cost"
            os.environ["LLM_ANTHROPIC_URL"] = mock_url

            # 1) Estimasi 1 run x 1 ronde = 16 > max_attempts=10 -> ditolak seketika sebelum HTTP atau tulis berkas
            with self.assertRaises(RuntimeError):
                eval_llm_mas.run_real_llm_capture(n_runs=1, pd_rounds=1, max_attempts=10, out_dir=out_dir, log_dir=log_dir)
            self.assertEqual(calls["n"], 0)
            self.assertFalse(os.path.exists(out_dir))

            # 2) Konfirmasi ditolak ('n') tanpa --yes -> ditolak sebelum HTTP
            with patch("builtins.input", return_value="n"):
                with self.assertRaises(RuntimeError):
                    eval_llm_mas.run_real_llm_capture(n_runs=1, pd_rounds=1, max_attempts=20, auto_confirm=False, out_dir=out_dir, log_dir=log_dir)
            self.assertEqual(calls["n"], 0)

            # 3) Saat runtime melampaui max_attempts=18 karena retry JSON rusak -> hentikan parsial & exit code non-nol di CLI
            with patch("builtins.input", return_value="y"):
                partial_sum = eval_llm_mas.run_real_llm_capture(n_runs=1, pd_rounds=1, max_attempts=18, auto_confirm=False, out_dir=out_dir, log_dir=log_dir)
            self.assertTrue(partial_sum["aborted_max_attempts"])
            self.assertTrue(partial_sum["partial"])
            self.assertLessEqual(partial_sum["total_attempts"], 19)
            self.assertTrue(os.path.exists(partial_sum["result_path"]))

            # 4) Verifikasi CLI exit code non-nol saat aborted_max_attempts=True
            with patch.object(eval_llm_mas, "run_real_llm_capture", return_value={"aborted_max_attempts": True}):
                with self.assertRaises(SystemExit) as cm_exit:
                    eval_llm_mas.main(["--real-llm", "--yes", "--max-attempts", "18"])
                self.assertNotEqual(cm_exit.exception.code, 0)
        finally:
            srv.shutdown()
            srv.server_close()
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_32_speech_bubble_lru_cache_64_and_stable_font_key(self):
        """Batch 8: Cache surface balon LRU max 64 entri dengan font_key stabil (bukan id(font)), tanpa leak, hasil identik."""
        import gc
        import tracemalloc
        import pygame
        from planning import htn

        pygame.init()
        pygame.font.init()
        screen = pygame.Surface((800, 600), pygame.SRCALPHA)
        font_a = pygame.font.Font(None, 18)
        font_b = pygame.font.Font(None, 18)
        self.assertNotEqual(id(font_a), id(font_b))

        htn._BUBBLE_SURFACE_CACHE.clear()
        try:
            # 1) Isi penuh sampai 64 entri terlebih dahulu agar baseline heap stabil
            for i in range(64):
                htn.draw_speech_bubble(screen, f"Warmup teks unik #{i}", 240, 200, font=font_a, max_right=592)
            self.assertEqual(len(htn._BUBBLE_SURFACE_CACHE), 64)

            gc.collect()
            tracemalloc.start()
            base_cur, _ = tracemalloc.get_traced_memory()

            # Render 200 teks unik -> ukuran cache tetap <= 64 dan memori tidak membengkak
            for i in range(200):
                htn.draw_speech_bubble(
                    screen,
                    f"Dialog unik panjang ke-{i} untuk uji LRU cache",
                    240,
                    200,
                    font=font_a,
                    max_right=592,
                )
            gc.collect()
            after_cur, _ = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            self.assertLessEqual(len(htn._BUBBLE_SURFACE_CACHE), 64)
            self.assertEqual(len(htn._BUBBLE_SURFACE_CACHE), 64)
            # Delta memori Python setelah warmup 64 entri harus kecil (terbatas, bukan 200x objek cache)
            self.assertLess(after_cur - base_cur, 128 * 1024)

            # 2) Verifikasi urutan eviksi LRU sejati (hit memindahkan ke MRU, bukan FIFO)
            htn._BUBBLE_SURFACE_CACHE.clear()
            htn.draw_speech_bubble(screen, "lru-oldest-kept", 240, 200, font=font_a, max_right=592)
            for i in range(63):
                htn.draw_speech_bubble(screen, f"lru-fill-{i}", 240, 200, font=font_a, max_right=592)
            self.assertEqual(len(htn._BUBBLE_SURFACE_CACHE), 64)

            # Akses ulang "lru-oldest-kept" -> harus naik ke belakang (MRU)
            htn.draw_speech_bubble(screen, "lru-oldest-kept", 240, 200, font=font_a, max_right=592)
            # Tambah 1 teks baru -> "lru-fill-0" terdepak, bukan "lru-oldest-kept"
            htn.draw_speech_bubble(screen, "lru-evictor", 240, 200, font=font_a, max_right=592)
            cached_texts = [k[0] for k in htn._BUBBLE_SURFACE_CACHE.keys()]
            self.assertEqual(len(cached_texts), 64)
            self.assertIn("lru-oldest-kept", cached_texts)
            self.assertNotIn("lru-fill-0", cached_texts)

            # 3) Verifikasi kunci stabil tanpa id(font) + hasil render identik (cache miss vs hit vs uncached)
            htn._BUBBLE_SURFACE_CACHE.clear()
            sample = "Stok gandum cukup, mari kerjasama!"
            s_miss = pygame.Surface((800, 600), pygame.SRCALPHA)
            rect_miss = htn.draw_speech_bubble(s_miss, sample, 240, 200, font=font_a, max_right=592)
            self.assertIsNotNone(rect_miss)
            self.assertEqual(len(htn._BUBBLE_SURFACE_CACHE), 1)
            only_key = next(iter(htn._BUBBLE_SURFACE_CACHE.keys()))
            self.assertNotIn(id(font_a), only_key)
            self.assertIsInstance(only_key[1], tuple)

            # Pakai instance font berbeda (font_b) dengan spesifikasi sama -> wajib cache hit
            s_hit = pygame.Surface((800, 600), pygame.SRCALPHA)
            rect_hit = htn.draw_speech_bubble(s_hit, sample, 240, 200, font=font_b, max_right=592)
            self.assertEqual(len(htn._BUBBLE_SURFACE_CACHE), 1)
            self.assertEqual(rect_miss, rect_hit)
            self.assertEqual(
                pygame.image.tobytes(s_miss, "RGBA"),
                pygame.image.tobytes(s_hit, "RGBA"),
            )

            # Bandingkan juga dengan render segar setelah cache dibersihkan
            htn._BUBBLE_SURFACE_CACHE.clear()
            s_fresh = pygame.Surface((800, 600), pygame.SRCALPHA)
            htn.draw_speech_bubble(s_fresh, sample, 240, 200, font=font_b, max_right=592)
            self.assertEqual(
                pygame.image.tobytes(s_hit, "RGBA"),
                pygame.image.tobytes(s_fresh, "RGBA"),
            )
        finally:
            htn._BUBBLE_SURFACE_CACHE.clear()

    def test_33_eval_llm_mas_includes_git_metadata(self):
        """Batch 10 Step 6: JSON hasil eval_llm_mas.py (mock & real-llm) mencatat git_commit pendek & git_dirty."""
        import importlib.util
        import tempfile
        import subprocess
        from unittest import mock

        mod_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools", "eval_llm_mas.py"))
        spec = importlib.util.spec_from_file_location("eval_llm_mas_meta", mod_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        meta = mod._git_metadata()
        self.assertIn("git_commit", meta)
        self.assertIn("git_dirty", meta)
        self.assertTrue(len(meta["git_commit"]) >= 6 and meta["git_commit"] != "unknown")
        self.assertIn(meta["git_dirty"], ("ya", "tidak"))

        # Uji helper saat working tree bersih vs dirty melalui subprocess.run mock
        clean_hash = mock.Mock(returncode=0, stdout="9931284\n")
        clean_stat = mock.Mock(returncode=0, stdout="")
        dirty_stat = mock.Mock(returncode=0, stdout=" M src/main.py\n")
        with mock.patch.object(subprocess, "run", side_effect=[clean_hash, clean_stat]):
            m_clean = mod._git_metadata()
            self.assertEqual(m_clean, {"git_commit": "9931284", "git_dirty": "tidak"})
        with mock.patch.object(subprocess, "run", side_effect=[clean_hash, dirty_stat]):
            m_dirty = mod._git_metadata()
            self.assertEqual(m_dirty, {"git_commit": "9931284", "git_dirty": "ya"})

        # Verifikasi integrasi ke ringkasan mock dengan N=1 cepat di tmpdir
        with tempfile.TemporaryDirectory() as tmp:
            res = mod.run_evaluation(n_runs=1, out_dir=tmp)
            self.assertEqual(res["git_commit"], meta["git_commit"])
            self.assertIn(res["git_dirty"], ("ya", "tidak"))
            saved_path = os.path.join(tmp, "eval_llm_mas_results.json")
            self.assertTrue(os.path.exists(saved_path))
            with open(saved_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            self.assertEqual(payload["git_commit"], res["git_commit"])
            self.assertEqual(payload["git_dirty"], res["git_dirty"])


if __name__ == "__main__":
    unittest.main()
