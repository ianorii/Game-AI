"""
tests/test_companion.py - Uji unit & integrasi MCP untuk CompanionNPC ("Asisten").
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import tempfile
import threading
import time
import unittest

import pygame

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"

pygame.init()

from asset_loader import AssetManager
from entities.goblin import Goblin
from main import Game, create_display
from planning.companion import CompanionNPC, resolve_shop_item_id
from planning.htn import HTNNPCAgent, ShopkeeperNPC, WorldClock, parse_htn_file
from world_state import WorldState
from mcp_bridge import ContractManager, MCPBridge
from tools.golden_path import make_key_event, make_text_event

HAS_MCP = importlib.util.find_spec("mcp") is not None
if HAS_MCP:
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


class TestCompanionNPC(unittest.TestCase):
    def test_01_sprites_and_item_alias_resolution(self):
        ws = WorldState(seed=42, starting_coins=60)
        hero = _DummyHero()
        npc = CompanionNPC("Asisten", hero=hero, world_state=ws)
        self.assertEqual(npc.role, "assistant")
        self.assertEqual(resolve_shop_item_id("potion", ws.shop.catalog), "Potion Ekstra")
        self.assertEqual(resolve_shop_item_id("belati cepat", ws.shop.catalog), "Belati Cepat")
        self.assertIsNone(resolve_shop_item_id("nuklir_xyz", ws.shop.catalog))

    def test_02_buy_item_and_hunt_goblin_real_effects(self):
        ws = WorldState(seed=42, starting_coins=80)
        clock = WorldClock()
        hero = _DummyHero(1568.0, 960.0)
        dmap = _DummyMap()
        npc = CompanionNPC("Asisten", hero=hero, world_state=ws, pos=(1576.0, 972.0))

        ok, _ = npc.set_goal("buy_item", clock, params={"item_id": "potion", "count": 1})
        self.assertTrue(ok)
        for _ in range(80):
            clock.update(0.1)
            npc.update(0.1, clock=clock, hero=hero, game_map=dmap)
            if npc.status == "IDLE":
                break
        self.assertEqual(npc.status, "IDLE")
        self.assertTrue(ws.inventory.has_item("Potion Ekstra", 1))
        self.assertEqual(ws.coins, 80 - ws.shop.get_buy_price("Potion Ekstra"))
        self.assertEqual(npc.items_bought, 1)

        # Lawan goblin nyata di dekat asisten
        gob = Goblin(npc.px + 20.0, npc.py, anims={})
        gob.hp = 2
        vfx = []
        npc._last_goblins = [gob]
        ok_g, _ = npc.set_goal("hunt_goblin", clock, params={"target": "nearest"})
        self.assertTrue(ok_g)
        for _ in range(120):
            clock.update(0.1)
            npc.update(0.1, clock=clock, hero=hero, game_map=dmap, goblins=[gob], vfx_effects=vfx)
            gob.update(0.1, hero, dmap)
            if npc.status == "IDLE":
                break
        self.assertEqual(npc.status, "IDLE")
        self.assertEqual(npc.goblins_defeated, 1)
        self.assertEqual(gob.state, gob.STATE_DEAD)
        self.assertGreater(len(vfx), 0)

        # Panen ladang
        ws.farm.plots[0].crop_type = "radish"
        ws.farm.plots[0].stage = 5
        ws.farm.plots[0].is_watered = True
        ok_h, _ = npc.set_goal("harvest_farm", clock)
        self.assertTrue(ok_h)
        for _ in range(220):
            clock.update(0.1)
            npc.update(0.1, clock=clock, hero=hero, game_map=dmap)
            if npc.status == "IDLE":
                break
        self.assertEqual(npc.status, "IDLE")
        self.assertTrue(ws.inventory.has_item("radish", 1))

    def test_05_real_map_skips_unreachable_goblin_and_hunts_reachable(self):
        with tempfile.TemporaryDirectory() as td:
            g = Game(
                create_display(False),
                AssetManager(),
                seed=42,
                collision_override_path=os.path.join(td, "col.json"),
                enable_mcp_bridge=True,
            )
            start_coins = g.world_state.coins
            ok, msg = g.assistant_npc.set_goal("hunt_goblin", g.world_clock, {"target": "nearest"})
            self.assertTrue(ok, msg)
            for _ in range(360):
                g.update(0.05)
                if g.assistant_npc.status == "IDLE":
                    break
            self.assertEqual(g.assistant_npc.status, "IDLE")
            self.assertEqual(g.assistant_npc.goblins_defeated, 1)
            self.assertGreater(g.world_state.coins, start_coins)
            self.assertTrue(g.assistant_npc.last_task_result.get("ok"))

    def test_03_player_say_asisten_works_even_when_contract_idle(self):
        ws = WorldState(seed=42, starting_coins=50)
        clock = WorldClock()
        dom = parse_htn_file("data/planning/npc.htn")
        farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", dom, ws)
        miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", dom, ws)
        shop = ShopkeeperNPC("Penjaga Toko")
        hero = _DummyHero()
        asisten = CompanionNPC("Asisten", hero=hero, world_state=ws)
        contract = ContractManager(farmer, miller, shop, ws, clock, assistant_npc=asisten)
        MCPBridge(contract)

        # Kontrak masih IDLE: @tani ditolak, @asisten diterima
        r_tani = contract.player_say("@tani fokus panen")
        self.assertFalse(r_tani["ok"])
        self.assertEqual(r_tani["error_type"], "contract_not_active")

        r_as = contract.player_say("@asisten beli Potion Ekstra")
        self.assertTrue(r_as["ok"])
        self.assertEqual(r_as["targets"], ["assistant"])

        snap = contract.build_role_snapshot("assistant")
        self.assertIn("world", snap)
        self.assertIn("Potion Ekstra", snap["world"]["shop_catalog"])
        self.assertEqual(len(snap["player_orders"]), 1)

    @unittest.skipUnless(HAS_MCP, "paket `mcp` tidak terpasang; uji MCP server /assistant dilewati")
    def test_04_mcp_assistant_scripted_buys_item_and_hunts_goblin_while_idle(self):
        with tempfile.TemporaryDirectory() as td:
            g = Game(
                create_display(False),
                AssetManager(),
                seed=42,
                collision_override_path=os.path.join(td, "col.json"),
                enable_mcp_bridge=True,
            )
            g.world_state.coins = 100
            # Dekatkan satu goblin hidup ke asisten agar pertarungan cepat & deterministik
            if g.goblins:
                gob = g.goblins[0]
                gob.x = g.assistant_npc.px + 24.0
                gob.y = g.assistant_npc.py
                gob.hp = 2
                gob.alive = True
                gob.state = gob.STATE_IDLE

            srv = MCPGameServer(g.mcp_bridge, host="127.0.0.1", port=0).start()
            stop_ev = threading.Event()
            summary_box = {}

            async def _run_host():
                ev = asyncio.Event()

                async def _watch_stop():
                    while not stop_ev.is_set():
                        await asyncio.sleep(0.05)
                    ev.set()

                watcher = asyncio.create_task(_watch_stop())
                summary_box["res"] = await run_scripted_mcp_session(
                    "assistant",
                    srv.endpoint_url("assistant"),
                    poll_interval=0.05,
                    max_wall_sec=30.0,
                    stop_event=ev,
                )
                watcher.cancel()

            th = threading.Thread(target=lambda: asyncio.run(_run_host()), daemon=True)
            th.start()

            try:
                # Buka Tab 4 [F12] tanpa menekan [1] (kontrak masih IDLE)
                g.handle_event(make_key_event(pygame.K_F12, 0))
                g.handle_event(make_key_event(pygame.K_RETURN, 0))
                g.handle_event(make_text_event("@asisten beli Belati Cepat"))
                g.handle_event(make_key_event(pygame.K_RETURN, 0))

                t0 = time.monotonic()
                while (time.monotonic() - t0) < 12.0:
                    g.update(0.05)
                    if g.world_state.inventory.has_item("Belati Cepat", 1) and g.assistant_npc.status == "IDLE":
                        break
                    time.sleep(0.01)
                self.assertTrue(g.world_state.inventory.has_item("Belati Cepat", 1))
                self.assertGreaterEqual(g.assistant_npc.items_bought, 1)

                # Suruh lawan goblin via chat (tunggu cooldown 2s)
                time.sleep(2.05)
                g.handle_event(make_key_event(pygame.K_RETURN, 0))
                g.handle_event(make_text_event("@asisten lawan goblin"))
                g.handle_event(make_key_event(pygame.K_RETURN, 0))

                t1 = time.monotonic()
                while (time.monotonic() - t1) < 12.0:
                    g.update(0.05)
                    if g.assistant_npc.goblins_defeated >= 1 and g.assistant_npc.status == "IDLE":
                        break
                    time.sleep(0.01)
                self.assertGreaterEqual(g.assistant_npc.goblins_defeated, 1)

                # Biarkan balasan post_message asisten tercatat ke log Tab 4
                for _ in range(25):
                    g.update(0.05)
                    time.sleep(0.01)
                as_logs = [e for e in g.contract.get_logs() if e.get("role") == "assistant"]
                self.assertTrue(any(e.get("tool") == "run_skill" and e.get("ok") for e in as_logs))
                self.assertTrue(any(e.get("tool") == "post_message" and e.get("ok") for e in as_logs))
            finally:
                stop_ev.set()
                th.join(timeout=3.0)
                srv.stop()


if __name__ == "__main__":
    unittest.main()

