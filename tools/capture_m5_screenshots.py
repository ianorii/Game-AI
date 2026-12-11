"""
tools/capture_m5_screenshots.py - Mengambil 6 tangkapan layar 1280x720 Tab 4 M5 ke docs/audit/m5/.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import pygame

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

import config
from asset_loader import AssetManager
from main import Game, create_display
from tools.golden_path import make_key_event, make_text_event, save_game_screenshot
from tests.helpers.scripted_agents import run_scripted_agent_thread


def capture_all(out_dir: str = os.path.join(ROOT, "docs", "audit", "m5")) -> list[str]:
    pygame.init()
    screen = create_display(False)
    assets = AssetManager()
    temp_dir = tempfile.TemporaryDirectory()
    orig_ov, orig_bk = config.COLLISION_OVERRIDES_PATH, config.COLLISION_BACKUP_PATH
    iso_ov = os.path.join(temp_dir.name, "collision_overrides.json")
    config.COLLISION_OVERRIDES_PATH = iso_ov
    config.COLLISION_BACKUP_PATH = iso_ov + ".bak"
    paths = []

    try:
        # 1. Idle (dengan --mcp-bridge)
        g = Game(screen, assets, seed=42, collision_override_path=iso_ov, enable_mcp_bridge=True)
        g.world_state.farm.plots[0].crop_type = "radish"
        g.world_state.farm.plots[0].stage = 5
        g.world_state.farm.plots[0].is_watered = True
        g.hero.px, g.hero.py = 1568.0, 784.0
        g._snap_camera()
        g.unified_panel.visible = True
        g.unified_panel.active_tab = 4
        g.update(0.05)
        p1 = os.path.join(out_dir, "01_idle.png")
        save_game_screenshot(g, p1)
        paths.append(p1)

        # 2. Kontrak berjalan di tengah Batch 2 (dengan scripted agents + label SKRIP + chat PEMAIN)
        g.mcp_bridge.touch_role("farmer")
        g.mcp_bridge.set_agent_label("farmer", "SKRIP")
        g.mcp_bridge.touch_role("miller")
        g.mcp_bridge.set_agent_label("miller", "SKRIP")
        g.handle_event(make_key_event(pygame.K_1, 0))
        plans = {
            "farmer": {
                1: {"skill": "manage_farm", "stance": "JAGA", "message": ("Kang Penggiling", "B1 ayo jaga harga", "JAGA")},
                2: {"skill": "manage_farm", "stance": "BANTING", "message": ("ALL", "B2 ikut banting", "BANTING")},
                3: {"skill": "manage_farm", "stance": "BANTING", "message": ("Kang Penggiling", "B3 janji JAGA", "JAGA")},
            },
            "miller": {
                1: {"skill": "mill_cycle", "stance": "BANTING", "message": ("Pak Tani", "B1 aku banting", "BANTING")},
                2: {"skill": "mill_cycle", "stance": "BANTING", "message": None},
                3: {"skill": "mill_cycle", "stance": "JAGA", "message": ("Pak Tani", "B3 aku jaga", "JAGA")},
            },
        }
        stop_ev = threading.Event()
        threads = [
            run_scripted_agent_thread("farmer", g.mcp_bridge, plans["farmer"], stop_ev),
            run_scripted_agent_thread("miller", g.mcp_bridge, plans["miller"], stop_ev),
        ]
        import time
        try:
            for _ in range(1500):
                g.update(0.05)
                if g.contract.current_batch == 2 and g.contract._phase == "BATCH_ACTIVE" and (g.contract.ledger.locks or g.farmer_npc.status != "IDLE"):
                    # Jalankan beberapa frame agar log batch 2 terisi lalu kirim chat PEMAIN
                    for _ in range(12):
                        g.update(0.05)
                        time.sleep(0.002)
                    break
                time.sleep(0.001)
            g.handle_event(make_key_event(pygame.K_RETURN, 0))
            g.handle_event(make_text_event("@tani fokus panen!"))
            g.handle_event(make_key_event(pygame.K_RETURN, 0))
            g.update(0.05)
            p2 = os.path.join(out_dir, "02_batch2_running.png")
            save_game_screenshot(g, p2)
            paths.append(p2)

            # 3. COMPLETE
            for _ in range(2500):
                if g.contract.state == "COMPLETE":
                    break
                g.update(0.05)
                time.sleep(0.001)
            g.update(0.05)
            p3 = os.path.join(out_dir, "03_complete.png")
            save_game_screenshot(g, p3)
            paths.append(p3)
        finally:
            stop_ev.set()
            for t in threads:
                t.join(timeout=1.0)

        # 4. Mode ketik dengan satu galat
        g.handle_event(make_key_event(pygame.K_0, 0))
        g.handle_event(make_key_event(pygame.K_1, 0))
        g.handle_event(make_key_event(pygame.K_RETURN, 0))
        # Kirim teks kosong untuk memicu galat empty_message lalu buka lagi mode ketik dengan draf baru
        g.handle_event(make_key_event(pygame.K_RETURN, 0))
        g.handle_event(make_key_event(pygame.K_RETURN, 0))
        g.handle_event(make_text_event("@tani lanjut panen batch "))
        p4 = os.path.join(out_dir, "04_typing_error.png")
        save_game_screenshot(g, p4)
        paths.append(p4)
        g.handle_event(make_key_event(pygame.K_ESCAPE, 0))

        # 5. Salah satu agen tidak terhubung & satu lagi lencana '?' amber
        g._tab4_chat_text = ""
        g._tab4_chat_status = ("", False)
        g.mcp_bridge._last_seen_wall.clear()
        g.mcp_bridge.touch_role("farmer")
        g.mcp_bridge.set_agent_label("farmer", None)
        p5 = os.path.join(out_dir, "05_disconnected_amber.png")
        save_game_screenshot(g, p5)
        paths.append(p5)

        # 6. Tanpa --mcp-bridge
        g_off = Game(screen, assets, seed=42, collision_override_path=iso_ov, enable_mcp_bridge=False)
        g_off.hero.px, g_off.hero.py = 1568.0, 784.0
        g_off._snap_camera()
        g_off.unified_panel.visible = True
        g_off.unified_panel.active_tab = 4
        g_off.update(0.05)
        p6 = os.path.join(out_dir, "06_no_bridge.png")
        save_game_screenshot(g_off, p6)
        paths.append(p6)
    finally:
        config.COLLISION_OVERRIDES_PATH, config.COLLISION_BACKUP_PATH = orig_ov, orig_bk
        temp_dir.cleanup()

    return paths


if __name__ == "__main__":
    for p in capture_all():
        print(p)

