"""
tests/test_companions.py - Uji unit & integrasi mode `--companions` (Diki & Dipi, Desa HTN 0 LLM).
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import threading
import time
import unittest

import pygame

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"

pygame.init()

from agents import host as host_mod
from entities.goblin import Goblin
from mcp_bridge import CompanionContractManager, MCPBridge, call_tool
from planning.companion import CompanionNPC
from planning.htn import WorldClock
from planning.planner_ui import UnifiedPlannerPanel
from tools import run_demo
from world_state import WorldState

HAS_MCP = importlib.util.find_spec("mcp") is not None
if HAS_MCP:
    from mcp import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
    from mcp_server import MCPGameServer
    from agents.scripted_host import run_scripted_mcp_session


class _DummyMap:
    width = 86 * 32
    height = 48 * 32

    def can_stand(self, hb):
        return True

    def move_and_slide(self, hb, dx, dy):
        hb.x += int(round(dx))
        hb.y += int(round(dy))
        return dx, dy


class _DummyHero:
    def __init__(self, px: float = 1568.0, py: float = 960.0):
        self.px = px
        self.py = py
        self.alive = True


class _DummyVillageNPC:
    def __init__(self, name: str, op_name: str):
        self.name = name
        self.llm_controlled = True
        self.lock_manager = None
        self.active_operator_queue = [type("Op", (), {"name": op_name})()]


def _call_pumped(role: str, tool: str, args: dict, bridge: MCPBridge) -> dict:
    out = {}

    def _run():
        out["res"] = call_tool(role, tool, args, bridge=bridge)

    th = threading.Thread(target=_run, daemon=True)
    th.start()
    while th.is_alive():
        bridge.executor.pump()
        time.sleep(0.005)
    th.join(timeout=1.0)
    return out["res"]


def _make_harness(coins: int = 80, goblins=None, with_mature_plot: bool = False):
    ws = WorldState(seed=42, starting_coins=coins)
    if with_mature_plot and getattr(ws, "farm", None) and ws.farm.plots:
        p0 = ws.farm.plots[0]
        p0.crop_type = "radish"
        p0.stage = 5
    hero = _DummyHero()
    gmap = _DummyMap()
    clock = WorldClock()
    gobs = list(goblins) if goblins is not None else [Goblin(1650, 960, "GobA"), Goblin(1710, 960, "GobB")]
    diki = CompanionNPC(
        "Diki", hero=hero, world_state=ws, hair_style="shorthair",
        goblins=gobs, game_map=gmap, role="diki", follow_offset=(34.0, 0.0),
    )
    dipi = CompanionNPC(
        "Dipi", hero=hero, world_state=ws, hair_style="longhair",
        goblins=gobs, game_map=gmap, role="dipi", follow_offset=(-34.0, 0.0),
    )
    farmer = _DummyVillageNPC("Pak Tani", "!harvest_crop")
    miller = _DummyVillageNPC("Kang Penggiling", "!mill_wheat")
    cm = CompanionContractManager(
        diki, dipi, ws, clock, farmer_npc=farmer, miller_npc=miller,
    )
    bridge = MCPBridge(cm)
    return ws, hero, gmap, clock, gobs, diki, dipi, farmer, miller, cm, bridge


class TestCompanionsMode(unittest.TestCase):
    def test_01_pair_setup_parser_aliases_and_village_non_llm(self):
        _, _, _, _, _, diki, dipi, farmer, miller, cm, _ = _make_harness()
        self.assertFalse(farmer.llm_controlled)
        self.assertFalse(miller.llm_controlled)
        self.assertEqual((diki.hair_style, dipi.hair_style), ("shorthair", "longhair"))
        self.assertNotEqual(diki.follow_offset, dipi.follow_offset)

        for msg, exp_tgt in (
            ("@diki ikut aku", ["diki"]),
            ("@A1 ikut aku", ["diki"]),
            ("@asisten1 ikut aku", ["diki"]),
            ("@dipi panen", ["dipi"]),
            ("@A2 panen", ["dipi"]),
            ("@asisten2 panen", ["dipi"]),
            ("@semua beli bibit lobak", ["diki", "dipi"]),
            ("tolong jaga hero", ["diki", "dipi"]),
        ):
            cm._last_player_say_wall = -999.0
            res = cm.player_say(msg)
            self.assertTrue(res["ok"], f"{msg}: {res}")
            self.assertEqual(res["targets"], exp_tgt)

    def test_02_tool_guardrails_permissions_and_reason_required(self):
        _, _, _, _, _, _, _, _, _, _, bridge = _make_harness()
        # submit_price_stance dilarang bagi asisten
        r1 = call_tool("diki", "submit_price_stance", {"reason": "tes", "stance": "JAGA"}, bridge=bridge)
        self.assertFalse(r1["ok"])
        self.assertEqual(r1["error_type"], "tool_not_allowed")

        # reason kosong ditolak
        r2 = call_tool("dipi", "run_skill", {"reason": "   ", "name": "follow_player"}, bridge=bridge)
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["error_type"], "invalid_reason")

        # peran palsu ditolak
        r3 = call_tool("tukang_sihir", "get_state", {}, bridge=bridge)
        self.assertFalse(r3["ok"])
        self.assertEqual(r3["error_type"], "unknown_role")

    def test_03_buy_item_dedupe_and_insufficient_coins_release_lock(self):
        ws, _, _, clock, _, diki, dipi, _, _, cm, bridge = _make_harness(coins=10)
        cm.player_say("@semua beli bibit lobak")

        # Diki klaim buy:seeds_radish (harga 5g) -> sukses
        res1 = _call_pumped("diki", "run_skill", {"reason": "Diki beli bibit dulu", "name": "buy_item", "item": "seeds_radish", "qty": 1, "order_id": 1}, bridge)
        self.assertTrue(res1["ok"], res1)

        # Dipi mencoba beli item yang sama untuk order #1 -> already_claimed
        res2 = _call_pumped("dipi", "run_skill", {"reason": "Dipi cek beli bibit", "name": "buy_item", "item": "seeds_radish", "qty": 1, "order_id": 1}, bridge)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["error_type"], "already_claimed")

        # Selesaikan jalan Diki ke toko -> beli hanya 1x (coins: 10 -> 5)
        for _ in range(260):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map)
            dipi.update(0.05, clock=clock, game_map=dipi._last_game_map)
            bridge.step(0.05)
            if diki.status == "IDLE":
                break
        self.assertEqual(ws.coins, 5)
        self.assertNotIn("koin", cm.ledger.locks)

        # Koin kurang (5g untuk Kapak Berat 35g) -> insufficient_coins & lock dilepas
        cm._last_player_say_wall = -999.0
        cm.player_say("@diki beli kapak berat")
        res3 = _call_pumped("diki", "run_skill", {"reason": "Coba beli kapak", "name": "buy_item", "item": "Kapak Berat", "qty": 1}, bridge)
        self.assertFalse(res3["ok"])
        self.assertEqual(res3["error_type"], "insufficient_coins")
        self.assertNotIn("koin", cm.ledger.locks)

    def test_04_hunt_goblin_different_targets_and_no_free_target_plus_harvest_dedupe(self):
        _, _, _, clock, _, diki, dipi, _, _, cm, bridge = _make_harness(with_mature_plot=True)
        cm.player_say("@semua buru goblin")
        r1 = _call_pumped("diki", "run_skill", {"reason": "Buru goblin terdekat", "name": "hunt_goblin"}, bridge)
        self.assertTrue(r1["ok"], r1)
        r2 = _call_pumped("dipi", "run_skill", {"reason": "Ambil goblin bebas lain", "name": "hunt_goblin"}, bridge)
        self.assertTrue(r2["ok"], r2)
        self.assertNotEqual(diki.current_params["target_id"], dipi.current_params["target_id"])
        self.assertIsNot(diki._target_goblin, dipi._target_goblin)

        # Reset & tes 1 goblin saja -> kedua ditolak no_free_target
        cm.reset_all()
        _, _, _, _, _, d2, p2, _, _, cm2, br2 = _make_harness(goblins=[Goblin(1650, 960, "Solo")], with_mature_plot=True)
        cm2.player_say("@semua buru goblin")
        self.assertTrue(_call_pumped("diki", "run_skill", {"reason": "Klaim goblin satu-satunya", "name": "hunt_goblin"}, br2)["ok"])
        res_none = _call_pumped("dipi", "run_skill", {"reason": "Coba cari goblin lain", "name": "hunt_goblin"}, br2)
        self.assertFalse(res_none["ok"])
        self.assertEqual(res_none["error_type"], "no_free_target")

        # Harvest dedupe saat hanya 1 petak matang
        cm2.reset_all()
        cm2.player_say("@semua panen ladang")
        self.assertTrue(_call_pumped("diki", "run_skill", {"reason": "Panen petak siap", "name": "harvest_farm"}, br2)["ok"])
        res_h = _call_pumped("dipi", "run_skill", {"reason": "Coba ikut panen", "name": "harvest_farm"}, br2)
        self.assertFalse(res_h["ok"])
        self.assertEqual(res_h["error_type"], "already_claimed")

    def test_05_busy_pending_request_wakes_info_does_not_and_offline_fault(self):
        _, _, _, clock, _, diki, _, _, _, cm, bridge = _make_harness()
        cm.player_say("@diki ikut aku")
        self.assertTrue(_call_pumped("diki", "run_skill", {"reason": "Kawal hero", "name": "follow_player"}, bridge)["ok"])

        # Order baru masuk saat Diki masih EXECUTING -> ditolak 'busy' dan status order #2 menjadi BLOCKED
        cm._last_player_say_wall = -999.0
        cm.player_say("@diki beli bibit lobak")
        res_busy = _call_pumped("diki", "run_skill", {"reason": "Coba beli sambil kawal", "name": "buy_item", "item": "seeds_radish", "order_id": 2}, bridge)
        self.assertFalse(res_busy["ok"])
        self.assertEqual(res_busy["error_type"], "busy")
        snap_blocked = cm.build_role_snapshot("diki")
        self.assertEqual(snap_blocked["orders"][-1]["my_status"], "BLOCKED")

        # Skill #1 selesai -> order #2 kembali OPEN agar host bangun & balasan templat keluar
        diki._finish_task(True, "Siap di samping pemain!", clock)
        snap_after = cm.build_role_snapshot("diki")
        self.assertEqual(snap_after["orders"][-1]["my_status"], "OPEN")
        self.assertTrue(any("Siap di samping pemain!" in m.content for m in cm.board.messages))

        # INFO tidak menaikkan wake_request_id Dipi; REQUEST menaikkan wake_request_id Dipi
        w0 = cm.build_role_snapshot("dipi")["wake_request_id"]
        self.assertTrue(_call_pumped("diki", "post_message", {"reason": "Info saja", "to": "rekan", "content": "Saya ambil kiri", "intent": "INFO"}, bridge)["ok"])
        self.assertEqual(cm.build_role_snapshot("dipi")["wake_request_id"], w0)
        self.assertTrue(_call_pumped("diki", "post_message", {"reason": "Minta rekan bantu", "to": "rekan", "content": "Tolong beli potion", "intent": "REQUEST"}, bridge)["ok"])
        self.assertEqual(cm.build_role_snapshot("dipi")["wake_request_id"], w0 + 1)

        # Offline fault tolerance: Dipi tidak terhubung >3s -> order @dipi dibalas templat offline
        cm._conn_probe = lambda: {"diki": True, "dipi": False}
        cm._last_player_say_wall = -999.0
        res_off = cm.player_say("@dipi beli potion")
        oid_off = res_off["order_id"]
        cm._orders[-1]["created_wall"] -= 5.0
        cm.update(0.1)
        self.assertTrue(any("Dipi sedang offline, coba @diki" in m.content for m in cm.board.messages))
        self.assertEqual(cm._orders[-1]["status_by_role"]["dipi"], "FAILED")
        self.assertGreaterEqual(oid_off, 1)

    def test_06_host_prompt_skip_logic_and_run_demo_commands(self):
        p_diki = host_mod.load_role_prompt("diki")
        p_dipi = host_mod.load_role_prompt("dipi")
        self.assertIn("Diki", p_diki)
        self.assertIn("Dipi", p_dipi)
        self.assertIn("DILARANG keras menyebut istilah", p_diki)

        skip_idle, _ = host_mod.should_skip_llm_call(
            {"self": {"role": "diki", "status": "IDLE"}},
            seq_changed=True,
            has_new_msg_or_order=False,
        )
        self.assertTrue(skip_idle)

        cmds_comp = run_demo.build_host_commands(sys.executable, "llm", 8765, env={"LLM_MODEL": "gemini-test"}, companions=True)
        self.assertEqual(len(cmds_comp), 2)
        self.assertIn("http://127.0.0.1:8765/diki", cmds_comp[0])
        self.assertIn("http://127.0.0.1:8765/dipi", cmds_comp[1])

    def test_07_tab4_ui_companions_pills_cards_and_perf(self):
        ws, _, _, clock, _, _, _, farmer, miller, cm, bridge = _make_harness()
        panel = UnifiedPlannerPanel()
        panel.visible = True
        panel.active_tab = 4
        surf = pygame.Surface((1280, 720))

        bridge.touch_role("diki")
        bridge.set_agent_label("diki", "gemini-3.5-flash-lite")
        bridge.touch_role("dipi")
        bridge.set_agent_label("dipi", "SKRIP")

        cm.player_say("@semua " + ("x" * 130))
        panel.warm_up(mcp_bridge=bridge)

        t_samples = []
        for _ in range(30):
            t0 = time.perf_counter()
            panel.draw(
                surf, None, farmer, miller, clock,
                world_state=ws, mcp_bridge=bridge,
                text_input_active=False, chat_text="", chat_feedback="Preset #1", chat_feedback_ok=True,
            )
            t_samples.append((time.perf_counter() - t0) * 1000.0)
        p95 = sorted(t_samples)[int(0.95 * (len(t_samples) - 1))]
        self.assertLess(p95, 5.0, f"Tab 4 draw p95 terlalu tinggi: {p95:.2f}ms")

    @unittest.skipUnless(HAS_MCP, "paket `mcp` tidak terpasang; uji MCP server dilewati")
    def test_08_mcp_server_endpoints_and_scripted_pair_no_duplicate(self):
        ws, _, _, clock, gobs, diki, dipi, farmer, miller, cm, bridge = _make_harness(coins=50, with_mature_plot=True)
        # Dekatkan goblin agar cepat dikalahkan oleh diki & dipi
        gobs[0].x, gobs[0].y = diki.px + 20.0, diki.py
        gobs[1].x, gobs[1].y = dipi.px - 20.0, dipi.py
        srv = MCPGameServer(bridge, host="127.0.0.1", port=0).start()
        try:
            self.assertIn("diki", srv._role_servers)
            self.assertIn("dipi", srv._role_servers)
            self.assertNotIn("farmer", srv._role_servers)
            self.assertNotIn("miller", srv._role_servers)

            stop_flag = threading.Event()

            def _pump():
                while not stop_flag.is_set():
                    diki.update(0.05, clock=clock, game_map=diki._last_game_map, goblins=gobs)
                    dipi.update(0.05, clock=clock, game_map=dipi._last_game_map, goblins=gobs)
                    bridge.step(0.05)
                    time.sleep(0.015)

            pump_th = threading.Thread(target=_pump, daemon=True)
            pump_th.start()
            try:
                async def _scenario():
                    stop_ev = asyncio.Event()
                    t_d = asyncio.create_task(run_scripted_mcp_session("diki", srv.endpoint_url("diki"), poll_interval=0.04, max_wall_sec=20.0, stop_event=stop_ev))
                    t_p = asyncio.create_task(run_scripted_mcp_session("dipi", srv.endpoint_url("dipi"), poll_interval=0.04, max_wall_sec=20.0, stop_event=stop_ev))

                    # Cek list_tools hanya 3 tool via ClientSession langsung
                    async with create_mcp_http_client(headers={"X-Agent-Label": "SKRIP"}) as hc:
                        async with streamable_http_client(srv.endpoint_url("diki"), http_client=hc) as (rs, w_s):
                            async with ClientSession(rs, w_s) as sess:
                                await sess.initialize()
                                tools = await sess.list_tools()
                                self.assertEqual({t.name for t in tools.tools}, {"get_state", "run_skill", "post_message"})

                    # Preset 1: @semua beli bibit lobak -> hanya terbeli 1x (coins: 50 -> 45)
                    cm.player_say("@semua beli bibit lobak")
                    deadline = time.monotonic() + 8.0
                    while time.monotonic() < deadline:
                        if ws.inventory.has_item("seeds_radish", 1) and diki.status == "IDLE" and dipi.status == "IDLE":
                            break
                        await asyncio.sleep(0.05)

                    # Preset 2: @semua buru goblin -> 2 target berbeda ditumpas
                    cm._last_player_say_wall = -999.0
                    cm.player_say("@semua buru goblin")
                    deadline2 = time.monotonic() + 10.0
                    while time.monotonic() < deadline2:
                        if (diki.goblins_defeated + dipi.goblins_defeated) >= 2 and diki.status == "IDLE" and dipi.status == "IDLE":
                            break
                        await asyncio.sleep(0.05)

                    stop_ev.set()
                    await asyncio.gather(t_d, t_p)

                asyncio.run(_scenario())
                self.assertEqual(ws.coins, 55, f"50 - 5(bibit 1x) + 10(2 goblin) = 55, dapat {ws.coins}")
                self.assertEqual(ws.inventory.get_item_count("seeds_radish"), 1)
                self.assertEqual(diki.goblins_defeated + dipi.goblins_defeated, 2)
            finally:
                stop_flag.set()
                pump_th.join(timeout=2.0)
        finally:
            srv.stop()

    def test_09_game_reset_keeps_mcp_bridge_and_agents_online(self):
        from asset_loader import AssetManager
        from main import Game, create_display

        screen = create_display()
        assets = AssetManager()
        g = Game(screen, assets, seed=42, enable_mcp_bridge=True, companions_mode=True)
        orig_bridge = g.mcp_bridge
        orig_contract = g.contract
        g.mcp_bridge.touch_role("diki")
        g.mcp_bridge.set_agent_label("diki", "SKRIP")
        g.mcp_bridge.touch_role("dipi")
        g.mcp_bridge.set_agent_label("dipi", "LLM")

        g.reset(42)
        self.assertIs(g.mcp_bridge, orig_bridge)
        self.assertIs(g.contract, orig_contract)
        conn = g.mcp_bridge.connection_status()
        self.assertTrue(conn.get("diki"))
        self.assertTrue(conn.get("dipi"))
        self.assertIs(g.contract.diki_npc, g.diki_npc)
        self.assertIs(g.contract.dipi_npc, g.dipi_npc)

    def test_10_parallel_resource_sweep_and_liveness_grace(self):
        ws, _, _, clock, _, diki, dipi, _, _, cm, bridge = _make_harness(with_mature_plot=True)
        # 1. Liveness grace 10s: ping 5 detik lalu tidak langsung dianggap offline meski >3s
        bridge.touch_role("diki")
        bridge._last_seen_wall["dipi"] = time.monotonic() - 5.0
        res_p = cm.player_say("@dipi ikut aku")
        cm._orders[-1]["created_wall"] -= 4.0
        cm.update(0.1)
        self.assertEqual(cm._orders[-1]["status_by_role"]["dipi"], "OPEN")
        self.assertFalse(any("Dipi sedang offline" in m.content for m in cm.board.messages))
        self.assertGreaterEqual(res_p["order_id"], 1)

        # 2. Parallel resource sweep: 4 petak matang dipanen bergantian oleh Diki & Dipi sampai habis
        cm.reset_all()
        for p in ws.farm.plots[:4]:
            p.crop_type = "radish"
            p.stage = 5
            p.is_watered = True
        import config as _cfg
        farm_pos = getattr(_cfg, "NPC_LOCATIONS", getattr(_cfg, "LOCATIONS", {})).get("farm", (1056.0, 768.0))
        diki.px, diki.py = float(farm_pos[0]), float(farm_pos[1])
        dipi.px, dipi.py = float(farm_pos[0]), float(farm_pos[1])
        cm.player_say("@semua panen ladang")
        r1 = _call_pumped("diki", "run_skill", {"reason": "Panen ladang paralel", "name": "harvest_farm"}, bridge)
        r2 = _call_pumped("dipi", "run_skill", {"reason": "Bantu panen petak lain", "name": "harvest_farm"}, bridge)
        self.assertTrue(r1["ok"], r1)
        self.assertTrue(r2["ok"], r2)
        self.assertNotEqual(diki._target_plot_id, dipi._target_plot_id)

        for _ in range(10):
            if diki.status == "IDLE" and dipi.status == "IDLE":
                break
            diki.update(0.1, clock=clock)
            dipi.update(0.1, clock=clock)

        self.assertEqual(diki.status, "IDLE")
        self.assertEqual(dipi.status, "IDLE")
        self.assertEqual(sum(1 for p in ws.farm.plots if p.is_mature), 0)
        self.assertGreaterEqual(diki._batch_done_count + dipi._batch_done_count, 4)

    def test_11_multi_step_orders_mode_and_toggle(self):
        _, _, _, clock, _, diki, _, _, _, cm, bridge = _make_harness()
        self.assertFalse(cm.multi_step_orders)
        self.assertTrue(cm.toggle_multi_step_orders())
        self.assertTrue(cm.multi_step_orders)

        cm.player_say("@diki kumpulkan resource untuk bos")
        self.assertTrue(_call_pumped("diki", "run_skill", {"reason": "Langkah 1 beli potion", "name": "buy_item", "item": "potion"}, bridge)["ok"])
        diki._finish_task(True, "Beli 1x Potion Ekstra berhasil!", clock)

        # Di mode MULTI-STEP, order tetap OPEN dengan steps_done=1 setelah skill 1 selesai
        snap = cm.build_role_snapshot("diki")
        self.assertTrue(snap["multi_step_orders"])
        self.assertEqual(snap["orders"][-1]["my_status"], "OPEN")
        self.assertEqual(snap["orders"][-1]["steps_done"], 1)

        # Diki bisa lanjut skill ke-2 di order yang sama, lalu menutupnya dengan post_message ke PEMAIN
        self.assertTrue(_call_pumped("diki", "run_skill", {"reason": "Langkah 2 buru goblin", "name": "hunt_goblin"}, bridge)["ok"])
        diki._finish_task(True, "GobA dikalahkan (+5 koin)!", clock)
        snap2 = cm.build_role_snapshot("diki")
        self.assertEqual(snap2["orders"][-1]["my_status"], "OPEN")
        self.assertEqual(snap2["orders"][-1]["steps_done"], 2)

        res_msg = _call_pumped("diki", "post_message", {"reason": "Lapor selesai semua", "to": "PEMAIN", "content": "Semua resource sudah terkumpul.", "intent": "INFO"}, bridge)
        self.assertTrue(res_msg["ok"], res_msg)
        snap3 = cm.build_role_snapshot("diki")
        self.assertEqual(snap3["orders"][-1]["my_status"], "DONE")

    def test_12_parallel_goblin_retarget_respects_peer_lock_and_scripted_split(self):
        _, _, _, clock, gobs, diki, dipi, _, _, cm, bridge = _make_harness(with_mature_plot=True)
        cm.player_say("@semua buru goblin")
        self.assertTrue(_call_pumped("diki", "run_skill", {"reason": "Diki ke g0", "name": "hunt_goblin", "target_id": "g0"}, bridge)["ok"])
        self.assertTrue(_call_pumped("dipi", "run_skill", {"reason": "Dipi ke g1", "name": "hunt_goblin", "target_id": "g1"}, bridge)["ok"])

        # Goblin milik Diki mati oleh sumber luar -> Diki TIDAK boleh merebut g1 yang dikunci Dipi
        gobs[0].alive = False
        gobs[0].state = getattr(gobs[0], "STATE_DEAD", "DEAD")
        diki.update(0.05, clock=clock, game_map=diki._last_game_map, goblins=gobs)
        self.assertEqual(diki.status, "IDLE")
        self.assertIs(dipi._target_goblin, gobs[1])

        if HAS_MCP:
            from agents.scripted_host import _parse_companion_order_text
            snap_sample = {
                "goblins": [
                    {"id": "g0", "claimed_by": None},
                    {"id": "g1", "claimed_by": None},
                ],
                "farm": {"ready_plot_ids": [0, 1]},
                "world": {"coins": 40, "ready_resources": ["wood", "rock"]},
            }
            p_diki = _parse_companion_order_text("buru goblin", [], role="diki", snap=snap_sample)
            p_dipi = _parse_companion_order_text("buru goblin", [], role="dipi", snap=snap_sample)
            self.assertEqual(p_diki["skill"], "hunt_goblin")
            self.assertEqual(p_dipi["skill"], "hunt_goblin")
            self.assertEqual(p_dipi.get("target_id"), "g1")

            r_diki = _parse_companion_order_text("kumpulkan resource bos", [], role="diki", snap=snap_sample)
            r_dipi = _parse_companion_order_text("kumpulkan resource bos", [], role="dipi", snap=snap_sample)
            self.assertEqual(r_diki["skill"], "gather_resource")
            self.assertEqual(r_diki["resource"], "wood")
            self.assertEqual(r_dipi["skill"], "gather_resource")
            self.assertEqual(r_dipi["resource"], "rock")

    def test_13_gather_resource_when_coins_empty_and_parallel_locks(self):
        ws, _, _, clock, _, diki, dipi, _, _, cm, bridge = _make_harness(coins=0, with_mature_plot=False)
        snap = cm.build_role_snapshot("dipi")
        self.assertIn("gather_resource", snap["allowed_skills"])
        self.assertIn("wood", snap["world"]["ready_resources"])
        self.assertIn("fish", snap["world"]["ready_resources"])

        cm.player_say("@semua kumpulkan resource")
        r_diki = _call_pumped("diki", "run_skill", {"reason": "Diki tebang kayu", "name": "gather_resource", "resource": "wood"}, bridge)
        self.assertTrue(r_diki["ok"], r_diki)
        # Dipi mencoba ambil wood yang sedang dikunci Diki -> already_claimed
        r_dup = _call_pumped("dipi", "run_skill", {"reason": "Coba wood juga", "name": "gather_resource", "resource": "wood"}, bridge)
        self.assertFalse(r_dup["ok"])
        self.assertEqual(r_dup["error_type"], "already_claimed")
        # Dipi ambil fish secara paralel -> sukses & selesaikan
        r_dipi = _call_pumped("dipi", "run_skill", {"reason": "Dipi memancing ikan", "name": "gather_resource", "resource": "fish"}, bridge)
        self.assertTrue(r_dipi["ok"], r_dipi)

        wood_before = ws.inventory.get_item_count("wood")
        fish_before = ws.inventory.get_item_count("fish")
        for _ in range(300):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map)
            dipi.update(0.05, clock=clock, game_map=dipi._last_game_map)
            bridge.step(0.05)
            if diki.status == "IDLE" and dipi.status == "IDLE":
                break
        self.assertEqual(diki.status, "IDLE")
        self.assertEqual(dipi.status, "IDLE")
        self.assertGreater(ws.inventory.get_item_count("wood"), wood_before)
        self.assertGreater(ws.inventory.get_item_count("fish"), fish_before)
        snap_after = cm.build_role_snapshot("dipi")
        self.assertGreater(snap_after["world"]["inventory"].get("wood", 0), 0)
        self.assertGreater(snap_after["world"]["inventory"].get("fish", 0), 0)
        self.assertNotIn("wood", snap_after["world"]["ready_resources"])
        self.assertNotIn("fish", snap_after["world"]["ready_resources"])

        if HAS_MCP:
            from agents.scripted_host import _parse_companion_order_text
            snap_no_coins = {"goblins": [], "farm": {"ready_plot_ids": []}, "world": {"coins": 0, "ready_resources": ["fish", "wood"]}}
            parsed = _parse_companion_order_text("kumpulkan resource", [], role="dipi", snap=snap_no_coins)
            self.assertEqual(parsed["skill"], "gather_resource")
            self.assertEqual(parsed["resource"], "wood")

    def test_14_craft_key_at_workshop_and_dedupe(self):
        ws, _, _, clock, _, diki, dipi, _, _, cm, bridge = _make_harness(coins=0)
        cm.player_say("@semua buatkan kunci bos")
        # Tanpa wood/rock -> gagal bersih
        r_fail = _call_pumped("diki", "run_skill", {"reason": "Coba tempa kunci", "name": "craft_key", "order_id": 1}, bridge)
        self.assertFalse(r_fail["ok"])
        self.assertEqual(r_fail["error_type"], "skill_failed")

        # Tambah 1 wood + 1 rock -> Diki berhasil klaim, Dipi ditolak already_claimed
        ws.inventory.add_item("wood", 1)
        ws.inventory.add_item("rock", 1)
        cm._last_player_say_wall = -999.0
        cm.player_say("@semua tempa kunci bos")
        r1 = _call_pumped("diki", "run_skill", {"reason": "Diki tempa kunci bos", "name": "craft_key", "order_id": 2}, bridge)
        self.assertTrue(r1["ok"], r1)
        r2 = _call_pumped("dipi", "run_skill", {"reason": "Dipi cek tempa kunci", "name": "craft_key", "order_id": 2}, bridge)
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["error_type"], "already_claimed")

        for _ in range(300):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map)
            bridge.step(0.05)
            if diki.status == "IDLE":
                break
        self.assertEqual(diki.status, "IDLE")
        self.assertTrue(ws.inventory.has_item("gate_key", 1))
        self.assertEqual(ws.inventory.get_item_count("wood"), 0)
        self.assertEqual(ws.inventory.get_item_count("rock"), 0)

    def test_15_sell_item_plant_crop_and_craft_potion(self):
        ws, _, _, clock, _, diki, dipi, _, _, cm, bridge = _make_harness(coins=0)
        ws.inventory.add_item("fish", 2)
        ws.inventory.add_item("seeds_radish", 2)
        ws.inventory.add_item("radish", 1)
        ws.inventory.add_item("bottle_empty", 1)

        cm.player_say("@semua bantu jual ikan dan tanam bibit")
        r_sell = _call_pumped("diki", "run_skill", {"reason": "Jual ikan ke toko", "name": "sell_item", "item": "fish", "qty": 2, "order_id": 1}, bridge)
        self.assertTrue(r_sell["ok"], r_sell)
        r_plant = _call_pumped("dipi", "run_skill", {"reason": "Tanam bibit lobak", "name": "plant_crop", "crop": "radish", "order_id": 1}, bridge)
        self.assertTrue(r_plant["ok"], r_plant)

        for _ in range(300):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map)
            dipi.update(0.05, clock=clock, game_map=dipi._last_game_map)
            bridge.step(0.05)
            if diki.status == "IDLE" and dipi.status == "IDLE":
                break
        self.assertGreater(ws.coins, 0)
        self.assertEqual(ws.inventory.get_item_count("fish"), 0)
        self.assertEqual(ws.inventory.get_item_count("seeds_radish"), 1)
        self.assertTrue(any(p.crop_type == "radish" for p in ws.farm.plots))

        cm._last_player_say_wall = -999.0
        cm.player_say("@diki racik potion di bengkel")
        r_pot = _call_pumped("diki", "run_skill", {"reason": "Racik health potion", "name": "craft_potion", "order_id": 2}, bridge)
        self.assertTrue(r_pot["ok"], r_pot)
        for _ in range(300):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map)
            bridge.step(0.05)
            if diki.status == "IDLE":
                break
        self.assertEqual(ws.inventory.get_item_count("potion_red"), 1)

    def test_16_hunt_goblin_does_not_chain_to_distant_goblin(self):
        # g0 dekat Hero/Diki, g1 sangat jauh (800px) -> setelah g0 kalah, Diki berhenti (IDLE), tidak mengejar g1
        g_near = Goblin(1610, 960, "GobNear")
        g_near.hp = 2
        g_far = Goblin(2400, 960, "GobFar")
        _, _, _, clock, gobs, diki, _, _, _, cm, bridge = _make_harness(goblins=[g_near, g_far])
        snap = cm.build_role_snapshot("diki")
        near_flags = {g["id"]: g["near_hero"] for g in snap["goblins"]}
        self.assertTrue(near_flags["g0"])
        self.assertFalse(near_flags["g1"])

        cm.player_say("@diki buru goblin terdekat")
        self.assertTrue(_call_pumped("diki", "run_skill", {"reason": "Lawan goblin dekat", "name": "hunt_goblin", "target_id": "g0"}, bridge)["ok"])
        for _ in range(120):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map, goblins=gobs)
            bridge.step(0.05)
            if diki.status == "IDLE":
                break
        self.assertEqual(diki.status, "IDLE")
        self.assertTrue(not g_near.alive or g_near.state == g_near.STATE_DEAD)
        self.assertTrue(g_far.alive and g_far.state != g_far.STATE_DEAD)

    def test_17_stay_put_stops_following_hero(self):
        _, _, _, clock, _, diki, dipi, _, _, cm, bridge = _make_harness()
        cm.player_say("@semua diam jangan ikuti saya")
        r1 = _call_pumped("diki", "run_skill", {"reason": "Diam sesuai perintah pemain", "name": "stay_put"}, bridge)
        r2 = _call_pumped("dipi", "run_skill", {"reason": "Diam sesuai perintah pemain", "name": "stay_put"}, bridge)
        self.assertTrue(r1["ok"], r1)
        self.assertTrue(r2["ok"], r2)
        for _ in range(10):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map)
            dipi.update(0.05, clock=clock, game_map=dipi._last_game_map)
            bridge.step(0.05)
        self.assertFalse(diki.follow_mode)
        self.assertFalse(dipi.follow_mode)

        # Geser Hero jauh -> Diki & Dipi tetap diam di tempat
        diki_pos = (diki.px, diki.py)
        diki.hero.px += 400.0
        for _ in range(20):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map)
        self.assertEqual((diki.px, diki.py), diki_pos)

    def test_18_go_to_location_and_heal_player(self):
        ws, _, _, clock, _, diki, dipi, _, _, cm, bridge = _make_harness()
        cm.player_say("@diki pergi ke workshop")
        r_go = _call_pumped("diki", "run_skill", {"reason": "Pergi ke bengkel sesuai perintah", "name": "go_to", "location": "bengkel"}, bridge)
        self.assertTrue(r_go["ok"], r_go)
        for _ in range(300):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map)
            bridge.step(0.05)
            if diki.status == "IDLE":
                break
        self.assertEqual(diki.status, "IDLE")
        self.assertFalse(diki.follow_mode)

        # Heal player dengan potion_red + lock anti-dobel
        diki.hero.hp = 50.0
        diki.hero.max_hp = 100.0
        ws.inventory.add_item("potion_red", 2)
        cm._last_player_say_wall = -999.0
        cm.player_say("@semua sembuhkan saya")
        r_h1 = _call_pumped("diki", "run_skill", {"reason": "Diki obati Hero", "name": "heal_player", "order_id": 2}, bridge)
        self.assertTrue(r_h1["ok"], r_h1)
        r_h2 = _call_pumped("dipi", "run_skill", {"reason": "Dipi cek heal", "name": "heal_player", "order_id": 2}, bridge)
        self.assertFalse(r_h2["ok"])
        self.assertEqual(r_h2["error_type"], "already_claimed")
        for _ in range(300):
            diki.update(0.05, clock=clock, game_map=diki._last_game_map)
            bridge.step(0.05)
            if diki.status == "IDLE":
                break
        self.assertEqual(diki.hero.hp, 80.0)
        self.assertEqual(ws.inventory.get_item_count("potion_red"), 1)

    def test_19_unsupported_command_post_message_closes_order(self):
        _, _, _, _, _, diki, _, _, _, cm, bridge = _make_harness()
        cm.player_say("@diki berenang ke pulau seberang")
        r_msg = _call_pumped(
            "diki",
            "post_message",
            {
                "reason": "Kemampuan berenang tidak tersedia",
                "to": "PEMAIN",
                "intent": "INFO",
                "content": "Maaf, saya tidak bisa berenang.",
            },
            bridge,
        )
        self.assertTrue(r_msg["ok"], r_msg)
        snap = cm.build_role_snapshot("diki")
        self.assertEqual(snap["orders"][-1]["my_status"], "DONE")
        self.assertEqual(diki.status, "IDLE")


if __name__ == "__main__":
    unittest.main()
