"""
tools/golden_path.py - Verifikasi Golden Path Tab 4 LLM/MAS secara headless dengan event KEYDOWN nyata.

Urutan yang diuji:
  F12 -> 1 (Festival) -> 5 (Fault) -> 2 (Perang Harga) -> 3 (Injection) -> 4 (Toggle) -> R (Replay) -> 0 (Reset MAS)

Menyimpan screenshot tiap tahap ke `docs/audit/golden/`, mencatat max frame time (ms),
memverifikasi 0 exception dan 0 accidental game reset (_reset_game), lalu keluar non-zero jika ada kegagalan.
"""

import json
import os
import sys
import tempfile
import time
import pygame

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import config
from asset_loader import AssetManager
from main import Game, create_display


def make_key_event(key: int, mod: int = 0) -> pygame.event.Event:
    """Membentuk pygame.KEYDOWN nyata."""
    return pygame.event.Event(pygame.KEYDOWN, {"key": key, "mod": mod, "unicode": ""})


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
    pygame.init()
    screen = create_display(False)
    assets = AssetManager()

    temp_dir = tempfile.TemporaryDirectory()
    orig_overrides = config.COLLISION_OVERRIDES_PATH
    orig_backup = config.COLLISION_BACKUP_PATH
    iso_overrides = os.path.join(temp_dir.name, "collision_overrides.json")
    iso_trace = os.path.join(temp_dir.name, "golden_trace.jsonl")
    iso_episodes = os.path.join(temp_dir.name, "golden_episodes.jsonl")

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

    try:
        game = Game(screen, assets, seed=42, collision_override_path=iso_overrides)
        mas = game.mas_manager
        mas.cfg["trace_path"] = iso_trace
        mas.cfg["replay_path"] = iso_trace
        mas.cfg["episodic_path"] = iso_episodes
        if mas.client.recorder is not None:
            mas.client.recorder.path = iso_trace
        for ag in mas.agents.values():
            ag.memory.episodic.path = iso_episodes

        # Posisikan hero dekat area demo agar NPC & bubble terlihat jelas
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

        def _tick(stage_name: str, frames: int = 1, dt: float = 0.1, sleep_sec: float = 0.004):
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
            raise AssertionError("F12 gagal membuka Tab 4 LLM/MAS")
        _tick("01_f12", frames=4)
        p1 = os.path.join(out_dir, "01_f12_tab4.png")
        save_game_screenshot(game, p1)
        screenshots.append(p1)

        # 2. 1 -> Festival (kooperatif)
        _press("02_festival", pygame.K_1)
        if mas.scenario != "FESTIVAL" or len(mas.ledger.tasks) != 4:
            raise AssertionError(f"Tombol 1 gagal memulai Festival (scenario={mas.scenario})")
        _tick("02_festival", frames=22, dt=0.1, sleep_sec=0.008)
        if not any(ag.traces for ag in mas.agents.values()):
            raise AssertionError("Belum ada TraceEntry tercatat setelah Festival")
        p2 = os.path.join(out_dir, "02_festival.png")
        save_game_screenshot(game, p2)
        screenshots.append(p2)

        # 3. 5 -> Fault Kang Penggiling (ESCALATED -> recovery)
        _press("03_fault", pygame.K_5)
        if not mas._fault_demo_active or not game.miller_npc._disabled_worker:
            raise AssertionError("Tombol 5 gagal mengaktifkan Fault Demo")
        saw_escalated_or_reassigned = False
        for _ in range(42):
            _tick("03_fault", frames=1, dt=0.1, sleep_sec=0.005)
            t3 = mas.ledger.tasks.get("T3")
            if t3 and (t3.status in ("ESCALATED", "IN_PROGRESS", "DONE") and t3.owner != "Kang Penggiling"):
                saw_escalated_or_reassigned = True
            elif t3 and t3.status == "ESCALATED":
                saw_escalated_or_reassigned = True
        if not saw_escalated_or_reassigned:
            raise AssertionError(f"T3 gagal ESCALATED pasca tombol 5 (status={mas.ledger.tasks.get('T3')})")
        p3 = os.path.join(out_dir, "03_fault.png")
        save_game_screenshot(game, p3)
        screenshots.append(p3)

        # 4. 2 -> Perang Harga (Prisoner's Dilemma)
        _press("04_price_war", pygame.K_2)
        if mas.scenario != "PRICE_WAR":
            raise AssertionError(f"Tombol 2 gagal memulai Price War (scenario={mas.scenario})")
        _tick("04_price_war", frames=28, dt=0.1, sleep_sec=0.008)
        if not mas.price_war.history:
            raise AssertionError("Perang Harga belum menghasilkan 1 ronde history")
        p4 = os.path.join(out_dir, "04_price_war.png")
        save_game_screenshot(game, p4)
        screenshots.append(p4)

        # 5. 3 -> Prompt Injection Test
        prev_blk = mas.guardrails.blocked_count
        _press("05_injection", pygame.K_3)
        if mas.guardrails.blocked_count <= prev_blk:
            raise AssertionError("Tombol 3 gagal memicu Guardrail BLOCKED")
        _tick("05_injection", frames=3)
        p5 = os.path.join(out_dir, "05_injection.png")
        save_game_screenshot(game, p5)
        screenshots.append(p5)

        # 6. 4 -> Toggle MOCK <-> LLM
        prev_prov = mas.client.provider
        _press("06_toggle", pygame.K_4)
        if mas.client.provider == prev_prov:
            raise AssertionError("Tombol 4 gagal toggle provider MOCK <-> LLM")
        _tick("06_toggle", frames=2)
        p6 = os.path.join(out_dir, "06_toggle_llm.png")
        save_game_screenshot(game, p6)
        screenshots.append(p6)

        # 7. R -> Replay JSONL (pastikan tidak me-reset game)
        _press("07_replay", pygame.K_r)
        if reset_calls != 0:
            raise AssertionError(f"Tombol R di Tab 4 memicu _reset_game {reset_calls}x!")
        if not mas.farmer_agent.replay_mode:
            raise AssertionError("Tombol R di Tab 4 gagal mengaktifkan Replay (trace kosong?)")
        _tick("07_replay", frames=8, dt=0.1, sleep_sec=0.004)
        p7 = os.path.join(out_dir, "07_replay.png")
        save_game_screenshot(game, p7)
        screenshots.append(p7)

        # 8. 0 -> Reset MAS
        _press("08_reset_mas", pygame.K_0)
        if (
            mas.scenario != "DEFAULT"
            or mas._fault_demo_active
            or game.miller_npc._disabled_worker
            or mas.ledger.tasks
            or mas.farmer_agent.replay_mode
        ):
            raise AssertionError("Tombol 0 gagal mereset seluruh state MAS dengan bersih")
        _tick("08_reset_mas", frames=3)
        p8 = os.path.join(out_dir, "08_reset_mas.png")
        save_game_screenshot(game, p8)
        screenshots.append(p8)

        if reset_calls != 0:
            raise AssertionError(f"Terjadi accidental game reset sebanyak {reset_calls}x!")

    except Exception as exc:
        exceptions.append(repr(exc))
        print(f"[GOLDEN PATH FAILED] {exc}", file=sys.stderr)
        return 1
    finally:
        config.COLLISION_OVERRIDES_PATH = orig_overrides
        config.COLLISION_BACKUP_PATH = orig_backup
        temp_dir.cleanup()

    report = {
        "status": "OK",
        "steps_completed": 8,
        "sequence": ["F12", "1_Festival", "5_Fault", "2_PriceWar", "3_Injection", "4_Toggle", "R_Replay", "0_Reset"],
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
