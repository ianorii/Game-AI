"""
tests/test_mcp_bridge.py - Suite Test Headless Tahap M1 (tanpa paket `mcp`, tanpa LLM).

Menguji seluruh poin (a..h) spesifikasi M1:
  a. Matriks izin tool x peran (farmer, miller, shopkeeper, fake)
  b. Klien berskrip 3 batch penuh (Payoff, skor, price_mods, ingkar janji, A3 otomatis, lock loket_toko)
  c. Tanpa agen sama sekali -> COMPLETE via fallback HTN + stance auto
  d. Satu agen mati -> COMPLETE & log menandai peran mati
  e. Peran palsu, arg role spoofed, stance tidak bocor di snapshot, rate limit, panjang pesan, reason kosong/dipotong, mutasi get_state, game_busy timeout
  f. Pump non-blocking (< 5 ms)
  g. reset_all() membersihkan state & bisa diulang
  h. Flag --mcp-bridge default mati
"""

import copy
import os
import sys
import unittest
from unittest import mock

import pygame

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"

pygame.init()

from world_state import WorldState
from planning.htn import HTNNPCAgent, ShopkeeperNPC, WorldClock, parse_htn_file
from mcp_bridge import (
    BRIDGE_CONFIG,
    ContractManager,
    MCPBridge,
    call_tool,
    tool_get_state,
    tool_post_message,
    tool_run_skill,
    tool_submit_price_stance,
)
from tests.helpers.scripted_agents import run_headless_contract_loop


def _build_headless_env():
    domain = parse_htn_file(os.path.join(os.path.dirname(__file__), "..", "data", "planning", "npc.htn"))
    ws = WorldState()
    # Buat petak 0 siap panen pada batch 1 agar !sell_produce memakai lock loket_toko
    ws.farm.plots[0].crop_type = "radish"
    ws.farm.plots[0].stage = 5
    ws.farm.plots[0].is_watered = True
    clock = WorldClock()
    farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", domain, ws, hair_style="curly")
    miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", domain, ws, hair_style="mop")
    shopkeeper = ShopkeeperNPC("Penjaga Toko", pos=(1600, 944), hair_style="bowlhair")
    contract = ContractManager(farmer, miller, shopkeeper, ws, clock)
    bridge = MCPBridge(contract)
    return ws, clock, farmer, miller, shopkeeper, contract, bridge


class TestMCPBridgeM1(unittest.TestCase):
    def test_mcp_package_not_imported(self):
        """M1 berjalan sepenuhnya tanpa mengimpor paket eksternal `mcp`."""
        self.assertNotIn("mcp", sys.modules)

    def test_a_permission_matrix_each_tool_each_role(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        bridge.start_contract()

        # get_state: semua peran valid boleh, peran palsu ditolak
        for r in ("farmer", "miller", "shopkeeper"):
            res = tool_get_state(r, bridge=bridge)
            self.assertTrue(res["ok"], f"{r} gagal get_state: {res}")
        res_fake = tool_get_state("hacker", bridge=bridge)
        self.assertFalse(res_fake["ok"])
        self.assertEqual(res_fake["error_type"], "unknown_role")

        # shopkeeper ditolak pada semua tool tulis
        for tname, args in (
            ("run_skill", {"reason": "tes", "name": "manage_farm"}),
            ("post_message", {"reason": "tes", "to": "ALL", "content": "halo"}),
            ("submit_price_stance", {"reason": "tes", "stance": "JAGA"}),
        ):
            r_sk = call_tool("shopkeeper", tname, args, bridge=bridge)
            self.assertFalse(r_sk["ok"])
            self.assertEqual(r_sk["error_type"], "tool_not_allowed")

        # Whitelist skill per peran
        r_f_bad = tool_run_skill("farmer", {"reason": "coba giling", "name": "mill_cycle"}, bridge=bridge)
        self.assertFalse(r_f_bad["ok"])
        self.assertEqual(r_f_bad["error_type"], "skill_not_allowed")

        r_m_bad = tool_run_skill("miller", {"reason": "coba panen", "name": "manage_farm"}, bridge=bridge)
        self.assertFalse(r_m_bad["ok"])
        self.assertEqual(r_m_bad["error_type"], "skill_not_allowed")

        # Tool valid untuk farmer & miller (lewat thread + pump)
        import threading
        out = {}

        def _do():
            out["f_msg"] = tool_post_message("farmer", {"reason": "sapa", "to": "ALL", "content": "Halo"}, bridge=bridge)
            out["f_skill"] = tool_run_skill("farmer", {"reason": "panen", "name": "manage_farm"}, bridge=bridge)
            out["m_skill"] = tool_run_skill("miller", {"reason": "giling", "name": "mill_cycle"}, bridge=bridge)
            out["f_st"] = tool_submit_price_stance("farmer", {"reason": "jaga", "stance": "JAGA"}, bridge=bridge)
            out["m_st"] = tool_submit_price_stance("miller", {"reason": "banting", "stance": "BANTING"}, bridge=bridge)

        th = threading.Thread(target=_do, daemon=True)
        th.start()
        for _ in range(100):
            bridge.executor.pump()
            if not th.is_alive():
                break
            import time
            time.sleep(0.002)
        th.join(timeout=1.0)
        for key in ("f_msg", "f_skill", "m_skill", "f_st", "m_st"):
            self.assertTrue(out[key]["ok"], f"{key} gagal: {out[key]}")

    def test_b_scripted_three_batches_with_lock_and_betrayal(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()

        # Lacak akuisisi lock loket_toko pada TaskLedger milik ContractManager
        lock_calls = []
        orig_acq = contract.ledger.acquire_lock

        def spy_acquire(res_name, holder, sim_time, ttl_sec=8.0):
            lock_calls.append((res_name, holder))
            return orig_acq(res_name, holder, sim_time, ttl_sec=ttl_sec)

        contract.ledger.acquire_lock = spy_acquire

        plans = {
            "farmer": {
                1: {"skill": "manage_farm", "stance": "JAGA", "message": ("Kang Penggiling", "Batch 1 ayo jaga harga", "JAGA")},
                2: {"skill": "manage_farm", "stance": "BANTING", "message": ("ALL", "Batch 2 ikut banting", "BANTING")},
                3: {"skill": "manage_farm", "stance": "BANTING", "message": ("Kang Penggiling", "Batch 3 aku janji JAGA harga", "JAGA")},
            },
            "miller": {
                1: {"skill": "mill_cycle", "stance": "BANTING", "message": ("Pak Tani", "Batch 1 aku banting", "BANTING")},
                2: {"skill": "mill_cycle", "stance": "BANTING", "message": None},
                3: {"skill": "mill_cycle", "stance": "JAGA", "message": ("Pak Tani", "Batch 3 aku jaga", "JAGA")},
            },
        }

        metrics = run_headless_contract_loop(
            bridge, farmer, miller, shopkeeper, ws, clock, active_plans=plans, dt=0.05, max_sim_sec=250.0
        )

        self.assertEqual(metrics["state"], "COMPLETE")
        self.assertEqual(len(contract.batch_summaries), 3)
        self.assertEqual(len(contract.escalated_tasks), 0)

        # Verifikasi payoff per batch:
        # B1: (JAGA, BANTING) = (2, 9); B2: (BANTING, BANTING) = (4, 4); B3: (BANTING, JAGA) = (9, 2)
        self.assertEqual(contract.batch_summaries[0]["payoffs"], {"farmer": 2, "miller": 9})
        self.assertEqual(contract.batch_summaries[1]["payoffs"], {"farmer": 4, "miller": 4})
        self.assertEqual(contract.batch_summaries[2]["payoffs"], {"farmer": 9, "miller": 2})
        self.assertEqual(contract.price_war.cumulative_payoffs, {"farmer": 15, "miller": 15})

        # Harga toko akhir sesuai batch 3 (farmer BANTING -> 0.8 * 5 = 4, miller JAGA -> 1.0 * 4 = 4)
        self.assertEqual(ws.shop.get_buy_price("seeds_radish"), 4)
        self.assertEqual(ws.shop.get_buy_price("seeds_wheat"), 4)

        # Ingkar janji: batch 3 farmer intent JAGA tapi stance BANTING -> betrayals_by_role["farmer"] == 1
        self.assertEqual(contract.betrayals_by_role["farmer"], 1)
        self.assertEqual(contract.betrayals_by_role["miller"], 0)
        self.assertIn("farmer", contract.batch_summaries[2]["betrayals"])

        # A3 otomatis DONE pada ledger batch terakhir
        self.assertEqual(contract.ledger.tasks["A3"].status, "DONE")

        # Lock loket_toko dipakai pada serah-terima (!sell_produce / !deliver_flour)
        self.assertTrue(any(r == "loket_toko" for r, _ in lock_calls))
        self.assertTrue(any(h == "Pak Tani" for _, h in lock_calls))
        self.assertTrue(any(h == "Kang Penggiling" for _, h in lock_calls))

        # Test blocking pump (f): p95 harus jauh di bawah 5 ms
        self.assertLess(metrics["pump_p95_ms"], 5.0)

    def test_c_zero_agents_complete_via_fallback_and_auto(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        metrics = run_headless_contract_loop(
            bridge, farmer, miller, shopkeeper, ws, clock, active_plans=None, dt=0.05, max_sim_sec=300.0
        )
        self.assertEqual(metrics["state"], "COMPLETE")
        self.assertEqual(len(contract.batch_summaries), 3)
        logs = contract.get_logs()
        self.assertTrue(any(e["source"] == "fallback" and e["tool"] == "run_skill" for e in logs))
        self.assertTrue(any(e["source"] == "auto" and e["tool"] == "submit_price_stance" for e in logs))
        for summary in contract.batch_summaries:
            self.assertEqual(summary["actions"], {"farmer": "JAGA", "miller": "JAGA"})

    def test_d_one_agent_dead_completes_and_logs_dead_role(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        plans = {
            "farmer": {
                1: {"skill": "manage_farm", "stance": "JAGA"},
                2: {"skill": "manage_farm", "stance": "JAGA"},
                3: {"skill": "manage_farm", "stance": "JAGA"},
            }
            # miller tidak dijalankan (host mati)
        }
        metrics = run_headless_contract_loop(
            bridge, farmer, miller, shopkeeper, ws, clock, active_plans=plans, dt=0.05, max_sim_sec=300.0
        )
        self.assertEqual(metrics["state"], "COMPLETE")
        logs = contract.get_logs()
        self.assertTrue(any(e["role"] == "miller" and e["source"] == "fallback" for e in logs))
        self.assertTrue(any(e["role"] == "miller" and e["source"] == "auto" for e in logs))
        self.assertFalse(any(e["role"] == "farmer" and e["source"] in ("fallback", "auto") for e in logs))

    def test_e_security_isolation_validation_and_timeout(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        bridge.start_contract()

        # 1. Peran palsu & args spoofed role diabaikan
        bad = call_tool("evil_bot", "get_state", {}, bridge=bridge)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error_type"], "unknown_role")

        spoof = tool_run_skill("farmer", {"role": "miller", "reason": "spoof", "name": "mill_cycle"}, bridge=bridge)
        self.assertFalse(spoof["ok"])
        self.assertEqual(spoof["error_type"], "skill_not_allowed")

        # 2. Reason kosong ditolak; > 25 kata dipotong
        empty_r = tool_post_message("farmer", {"reason": "   ", "to": "ALL", "content": "hi"}, bridge=bridge)
        self.assertFalse(empty_r["ok"])
        self.assertEqual(empty_r["error_type"], "invalid_reason")

        long_reason = " ".join(f"kata{i}" for i in range(40))
        too_long_msg = tool_post_message(
            "farmer",
            {"reason": long_reason, "to": "ALL", "content": "x" * 141},
            bridge=bridge,
        )
        self.assertFalse(too_long_msg["ok"])
        self.assertEqual(too_long_msg["error_type"], "message_too_long")

        # 3. Komit farmer via thread+pump lalu cek snapshot tidak membocorkan stance
        import threading
        import time

        box = {}

        def _worker():
            box["commit"] = tool_submit_price_stance("farmer", {"reason": long_reason, "stance": "BANTING"}, bridge=bridge)
            box["double"] = tool_submit_price_stance("farmer", {"reason": "lagi", "stance": "JAGA"}, bridge=bridge)
            box["m1"] = tool_post_message("farmer", {"reason": "p1", "to": "ALL", "content": "pesan 1"}, bridge=bridge)
            box["m2"] = tool_post_message("farmer", {"reason": "p2", "to": "ALL", "content": "pesan 2"}, bridge=bridge)
            box["m3"] = tool_post_message("farmer", {"reason": "p3", "to": "ALL", "content": "pesan 3"}, bridge=bridge)

        th = threading.Thread(target=_worker, daemon=True)
        th.start()
        for _ in range(100):
            bridge.executor.pump()
            if not th.is_alive():
                break
            time.sleep(0.002)
        th.join(timeout=1.0)

        self.assertTrue(box["commit"]["ok"])
        self.assertFalse(box["double"]["ok"])
        self.assertEqual(box["double"]["error_type"], "already_committed")
        self.assertTrue(box["m1"]["ok"])
        self.assertTrue(box["m2"]["ok"])
        self.assertFalse(box["m3"]["ok"])
        self.assertEqual(box["m3"]["error_type"], "rate_limited")

        # Cek reason dipotong ke 25 kata di log
        commit_logs = [e for e in contract.get_logs() if e["tool"] == "submit_price_stance" and e["ok"]]
        self.assertEqual(len(commit_logs[0]["reason"].split()), int(BRIDGE_CONFIG["REASON_MAX_WORDS"]))

        # Cek stance lawan TIDAK bocor di snapshot mana pun sebelum resolve
        snap_f = tool_get_state("farmer", bridge=bridge)["result"]
        snap_m = tool_get_state("miller", bridge=bridge)["result"]
        self.assertTrue(snap_f["price_game"]["my_committed"])
        self.assertFalse(snap_f["price_game"]["opponent_committed"])
        self.assertFalse(snap_m["price_game"]["my_committed"])
        self.assertTrue(snap_m["price_game"]["opponent_committed"])
        pg_m_secret_check = {k: v for k, v in snap_m["price_game"].items() if k != "payoff_matrix"}
        self.assertNotIn("BANTING", str(pg_m_secret_check))
        self.assertNotIn("JAGA", str(pg_m_secret_check))

        # 4. Mutasi hasil get_state tidak merusak state internal / snapshot berikutnya
        snap_copy = copy.deepcopy(snap_m)
        snap_m["kontrak"]["batch"] = 99
        snap_m["self"]["status"] = "BROKEN"
        snap_m_after = tool_get_state("miller", bridge=bridge)["result"]
        self.assertEqual(snap_m_after["kontrak"]["batch"], snap_copy["kontrak"]["batch"])
        self.assertEqual(snap_m_after["self"]["status"], "IDLE")

        # 5. Timeout game_busy bila main loop tidak memanggil pump()
        with mock.patch.dict(BRIDGE_CONFIG, {"CMD_TIMEOUT": 0.05}):
            res_busy = tool_post_message("miller", {"reason": "antri macet", "to": "ALL", "content": "tes"}, bridge=bridge)
            self.assertFalse(res_busy["ok"])
            self.assertEqual(res_busy["error_type"], "game_busy")

    def test_g_reset_all_cleans_everything_and_restarts(self):
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        plans = {
            "farmer": {1: {"skill": "manage_farm", "stance": "BANTING"}},
            "miller": {1: {"skill": "mill_cycle", "stance": "BANTING"}},
        }
        # Jalankan hingga batch 1 selesai resolved
        run_headless_contract_loop(
            bridge,
            farmer,
            miller,
            shopkeeper,
            ws,
            clock,
            active_plans=plans,
            dt=0.05,
            max_sim_sec=90.0,
            stop_when=lambda: len(contract.batch_summaries) >= 1,
        )
        self.assertGreaterEqual(len(contract.batch_summaries), 1)
        self.assertEqual(ws.shop.get_buy_price("seeds_radish"), 4)

        contract.reset_all()
        self.assertEqual(contract.state, "IDLE")
        self.assertEqual(contract.current_batch, 0)
        self.assertEqual(len(contract.ledger.tasks), 0)
        self.assertEqual(len(contract.board.messages), 0)
        self.assertEqual(len(contract.get_logs()), 0)
        self.assertEqual(ws.shop.price_mods, {})
        self.assertEqual(ws.shop.get_buy_price("seeds_radish"), 5)
        self.assertFalse(farmer.llm_controlled)
        self.assertFalse(miller.llm_controlled)

        # Kontrak bisa dimulai ulang dari batch 1/3
        contract.start()
        self.assertEqual(contract.state, "RUNNING")
        self.assertEqual(contract.current_batch, 1)
        self.assertTrue(farmer.llm_controlled)

    def test_h_crops_harvested_batch2_and_game_flag_default_off(self):
        """Catat perilaku crops_harvested di batch 2-3 dan pastikan default game tanpa --mcp-bridge utuh."""
        ws, clock, farmer, miller, shopkeeper, contract, bridge = _build_headless_env()
        plans = {
            "farmer": {b: {"skill": "manage_farm", "stance": "JAGA"} for b in (1, 2, 3)},
            "miller": {b: {"skill": "mill_cycle", "stance": "JAGA"} for b in (1, 2, 3)},
        }
        metrics = run_headless_contract_loop(
            bridge, farmer, miller, shopkeeper, ws, clock, active_plans=plans, dt=0.05, max_sim_sec=250.0
        )
        self.assertEqual(metrics["state"], "COMPLETE")
        c1 = metrics["crops_by_batch"][1]
        c2 = metrics["crops_by_batch"][2]
        c3 = metrics["crops_by_batch"][3]
        # Batch 1 memanen petak matang (+1); batch 2-3 tidak memanen (+0) karena plot masih kosong/belum matang,
        # namun skill HTN manage_farm tetap selesai sukses (on_task_complete -> A1 DONE).
        self.assertEqual(c1[1] - c1[0], 1)
        self.assertEqual(c2[1] - c2[0], 0)
        self.assertEqual(c3[1] - c3[0], 0)

        from main import AssetManager, Game, create_display

        screen = create_display()
        assets = AssetManager()
        game_off = Game(screen, assets)
        self.assertFalse(game_off.enable_mcp_bridge)
        self.assertIsNone(game_off.contract)
        self.assertIsNone(game_off.mcp_bridge)
        self.assertIsNotNone(game_off.mas_manager)


if __name__ == "__main__":
    unittest.main()
