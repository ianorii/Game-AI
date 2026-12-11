"""
tools/golden_path.py - Verifikasi Golden Path Tab 4 M5 secara headless dengan event KEYDOWN/TEXTINPUT nyata.

Urutan yang diuji:
  F12 -> 1 (Mulai Kontrak) -> (scripted agents) -> Enter + ketik "@tani semangat" + Enter -> tunggu COMPLETE -> 0 (Reset)

Menyimpan screenshot tiap tahap ke `docs/audit/golden/`, mencatat max frame time (ms),
memverifikasi 0 exception dan 0 accidental game reset (_reset_game), lalu keluar non-zero jika ada kegagalan.
"""

import json
import os
import sys
import tempfile
import threading
import time
import pygame

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config
from asset_loader import AssetManager
from main import Game, create_display


def make_key_event(key: int, mod: int = 0) -> pygame.event.Event:
    """Membentuk pygame.KEYDOWN nyata."""
    return pygame.event.Event(pygame.KEYDOWN, {"key": key, "mod": mod, "unicode": ""})


def make_text_event(text: str) -> pygame.event.Event:
    """Membentuk pygame.TEXTINPUT nyata."""
    return pygame.event.Event(pygame.TEXTINPUT, {"text": text})


def save_game_screenshot(game: Game, out_path: str, size=(1280, 720)):
    """Merender frame Game saat ini ke target 1280x720 dengan pillarbox 4:3 persis SDL SCALED."""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    game.render()
    src_surf = game.screen
    src_w, src_h = src_surf.get_size()
    opaque = pygame.Surface((src_w, src_h), 0, 32)
    opaque.fill((0, 0, 0))
    opaque.blit(src_surf, (0, 0))
    if size and (src_w, src_h) != size:
        out_w, out_h = size
        scale = min(out_w / src_w, out_h / src_h)
        dst_w = int(round(src_w * scale))
        dst_h = int(round(src_h * scale))
        scaled = pygame.transform.scale(opaque, (dst_w, dst_h))
        canvas = pygame.Surface((out_w, out_h), 0, 32)
        canvas.fill((0, 0, 0))
        canvas.blit(scaled, ((out_w - dst_w) // 2, (out_h - dst_h) // 2))
    else:
        canvas = opaque
    pygame.image.save(canvas, out_path)


def run_golden_path(out_dir: str = os.path.join(ROOT_DIR, "docs", "audit", "golden")) -> int:
    from tests.helpers.scripted_agents import run_scripted_agent_thread

    pygame.init()
    screen = create_display(False)
    assets = AssetManager()

    temp_dir = tempfile.TemporaryDirectory()
    orig_overrides = config.COLLISION_OVERRIDES_PATH
    orig_backup = config.COLLISION_BACKUP_PATH
    iso_overrides = os.path.join(temp_dir.name, "collision_overrides.json")

    config.COLLISION_OVERRIDES_PATH = iso_overrides
    config.COLLISION_BACKUP_PATH = os.path.join(temp_dir.name, "collision_overrides.json.bak")

    max_frame_ms = 0.0
    max_frame_stage = ""
    max_steady_frame_ms = 0.0
    max_steady_stage = ""
    frame_seq = 0
    reset_calls = 0
    screenshots = []
    exceptions = []
    stop_agents = threading.Event()
    threads = []

    try:
        game = Game(screen, assets, seed=42, collision_override_path=iso_overrides, enable_mcp_bridge=True)
        game.world_state.farm.plots[0].crop_type = "radish"
        game.world_state.farm.plots[0].stage = 5
        game.world_state.farm.plots[0].is_watered = True

        # Posisikan hero dekat area desa agar NPC & bubble terlihat jelas
        game.hero.px = 1568.0
        game.hero.py = 784.0
        game._snap_camera()
        game.state = config.STATE_EXPLORATION

        orig_reset_game = game.reset
        orig_respawn = game.respawn_at_village

        def _spy_reset(*args, **kwargs):
            nonlocal reset_calls
            reset_calls += 1
            return orig_reset_game(*args, **kwargs)

        def _spy_respawn(*args, **kwargs):
            nonlocal reset_calls
            reset_calls += 1
            return orig_respawn(*args, **kwargs)

        game.reset = _spy_reset
        game.respawn_at_village = _spy_respawn

        def _record_ms(stage_label: str, ms: float):
            nonlocal max_frame_ms, max_frame_stage, max_steady_frame_ms, max_steady_stage, frame_seq
            frame_seq += 1
            if ms > max_frame_ms:
                max_frame_ms = ms
                max_frame_stage = stage_label
            if frame_seq > 1 and ms > max_steady_frame_ms:
                max_steady_frame_ms = ms
                max_steady_stage = stage_label

        def _tick(stage_name: str, frames: int = 1, dt: float = 0.05, sleep_sec: float = 0.002):
            for _ in range(frames):
                t0 = time.perf_counter()
                game.update(dt)
                game.render()
                _record_ms(stage_name, (time.perf_counter() - t0) * 1000.0)
                if sleep_sec > 0:
                    time.sleep(sleep_sec)

        def _press(stage_name: str, key: int):
            t0 = time.perf_counter()
            game.handle_event(make_key_event(key, 0))
            game.render()
            _record_ms(f"{stage_name}:keydown", (time.perf_counter() - t0) * 1000.0)

        # 1. F12 -> buka Tab 4 LLM/MAS
        _press("01_f12", pygame.K_F12)
        if not (game.unified_panel.visible and game.unified_panel.active_tab == 4):
            raise AssertionError("F12 gagal membuka Tab 4")
        _tick("01_f12", frames=3)
        p1 = os.path.join(out_dir, "01_f12_tab4.png")
        save_game_screenshot(game, p1)
        screenshots.append(p1)

        # 2. 1 -> Mulai Kontrak + jalankan scripted agents
        _press("02_start", pygame.K_1)
        if game.contract.state != "RUNNING":
            raise AssertionError(f"Tombol 1 gagal memulai kontrak (state={game.contract.state})")

        game.mcp_bridge.touch_role("farmer")
        game.mcp_bridge.set_agent_label("farmer", "SKRIP")
        game.mcp_bridge.touch_role("miller")
        game.mcp_bridge.set_agent_label("miller", "SKRIP")

        plans = {
            "farmer": {
                1: {"skill": "manage_farm", "stance": "JAGA", "message": ("Kang Penggiling", "Batch 1 jaga harga", "JAGA")},
                2: {"skill": "manage_farm", "stance": "BANTING", "message": ("ALL", "Batch 2 banting", "BANTING")},
                3: {"skill": "manage_farm", "stance": "BANTING", "message": ("Kang Penggiling", "Batch 3 janji JAGA", "JAGA")},
            },
            "miller": {
                1: {"skill": "mill_cycle", "stance": "BANTING", "message": ("Pak Tani", "Batch 1 banting", "BANTING")},
                2: {"skill": "mill_cycle", "stance": "BANTING", "message": None},
                3: {"skill": "mill_cycle", "stance": "JAGA", "message": ("Pak Tani", "Batch 3 jaga", "JAGA")},
            },
        }
        threads.append(run_scripted_agent_thread("farmer", game.mcp_bridge, plans["farmer"], stop_agents))
        threads.append(run_scripted_agent_thread("miller", game.mcp_bridge, plans["miller"], stop_agents))

        _tick("02_start", frames=20)
        p2 = os.path.join(out_dir, "02_contract_running.png")
        save_game_screenshot(game, p2)
        screenshots.append(p2)

        # 3. Enter -> ketik "@tani semangat panen" -> Enter kirim
        _press("03_chat_open", pygame.K_RETURN)
        if not game.text_input_active:
            raise AssertionError("Enter gagal mengaktifkan mode ketik Tab 4")
        game.handle_event(make_text_event("@tani semangat panen"))
        _press("03_chat_send", pygame.K_RETURN)
        if game.text_input_active:
            raise AssertionError("Mode ketik masih aktif setelah Enter submit")
        if not any(m.sender == "PEMAIN" and m.content == "semangat panen" for m in game.contract.board.messages):
            raise AssertionError("Pesan PEMAIN tidak masuk ke MessageBoard")
        p3 = os.path.join(out_dir, "03_player_chat.png")
        save_game_screenshot(game, p3)
        screenshots.append(p3)

        # 4. Jalankan sampai COMPLETE (3 batch)
        for _ in range(3200):
            if game.contract.state == "COMPLETE":
                break
            _tick("04_complete_loop", frames=1, dt=0.05, sleep_sec=0.001)
        if game.contract.state != "COMPLETE":
            raise AssertionError(f"Kontrak gagal mencapai COMPLETE (state={game.contract.state})")
        p4 = os.path.join(out_dir, "04_contract_complete.png")
        save_game_screenshot(game, p4)
        screenshots.append(p4)

        # 5. 0 -> Reset kontrak bersih
        _press("05_reset", pygame.K_0)
        if game.contract.state != "IDLE" or game.contract.ledger.tasks:
            raise AssertionError("Tombol 0 gagal mereset kontrak ke IDLE")
        _tick("05_reset", frames=3)
        p5 = os.path.join(out_dir, "05_reset_idle.png")
        save_game_screenshot(game, p5)
        screenshots.append(p5)

        if reset_calls != 0:
            raise AssertionError(f"Terjadi accidental game reset sebanyak {reset_calls}x!")

    except Exception as exc:
        exceptions.append(repr(exc))
        print(f"[GOLDEN PATH FAILED] {exc}", file=sys.stderr)
        return 1
    finally:
        stop_agents.set()
        for t in threads:
            t.join(timeout=1.0)
        config.COLLISION_OVERRIDES_PATH = orig_overrides
        config.COLLISION_BACKUP_PATH = orig_backup
        temp_dir.cleanup()

    report = {
        "status": "OK",
        "steps_completed": 5,
        "sequence": ["F12", "1_Start", "Enter_Chat_Enter", "Wait_Complete", "0_Reset"],
        "display_driver": pygame.display.get_driver(),
        "display_size": list(game.display.get_size()),
        "screen_size": list(game.screen.get_size()),
        "offscreen_opaque": bool(game._offscreen),
        "max_frame_ms": round(max_frame_ms, 2),
        "max_frame_stage": max_frame_stage,
        "max_steady_frame_ms": round(max_steady_frame_ms, 2),
        "max_steady_stage": max_steady_stage,
        "accidental_game_resets": reset_calls,
        "exceptions": exceptions,
        "screenshots": [os.path.relpath(s, ROOT_DIR) for s in screenshots],
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(run_golden_path())
