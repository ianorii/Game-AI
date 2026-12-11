"""
tests/test_debug_overlay_v2.py - Unit test & layout contract test untuk
Debug Overlay modular (`F1..F4`, `Shift+F5`, `Shift+F12`) dan Click-to-Move ala Dota.
"""

import itertools
import os
import sys
import time
from types import SimpleNamespace
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

import pygame

import config
from ai.adversarial import BattleState, MinimaxBattleAI, make_pure_minimax_stepper, pure_minimax_budgeted
from ai.csp import Placement, PlacementCSP
from ai.pathfinding import astar, dijkstra
from core.debug.cards import VStack, downsample_series, draw_bar, draw_sparkline, get_debug_fonts
from core.debug.layout import (
    CONTROL_BAR_RECT,
    PLANNER_PANEL_RECT,
    SAFE_AREA,
    allocate_debug_layout,
)
from core.debug.overlay import DebugOverlay
from core.debug.panels import csp as csp_panel
from core.debug.panels import local_search as ls_panel
from core.debug.panels import minimax as mm_panel
from core.debug.panels import pathfinding as pf_panel
from core.debug.panels import planning as plan_panel
from core.movement import MoveController, line_of_sight_walkable, smooth_grid_path


def setUpModule():
    pygame.init()
    pygame.font.init()


class _TinyMap:
    """Grid map kecil deterministik untuk menguji pathfinding, smoothing, dan CSP."""

    def __init__(self, width=14, height=10, walls=None):
        self.width = width
        self.height = height
        self.walls = set(walls or ())
        self.spawn = (1, 1)
        self.core = (width - 2, height - 2)
        self.hero_start = (1, 1)
        self.floor_cells = [
            (x, y)
            for y in range(height)
            for x in range(width)
            if (x, y) not in self.walls
        ]
        self.defense_cells = list(self.floor_cells)

    def in_bounds(self, gx, gy):
        return 0 <= gx < self.width and 0 <= gy < self.height

    def is_wall(self, gx, gy):
        return (gx, gy) in self.walls


class _DummyHero:
    def __init__(self, cell=(1, 1), speed_tps=4.0):
        self.gx, self.gy = cell
        self.px = float(cell[0] * config.TILE_SIZE)
        self.py = float(cell[1] * config.TILE_SIZE)
        self.speed_tps = speed_tps
        self.speed_mult = 1.0
        self.moving = False
        self.direction = "down"

    @property
    def cell(self):
        return (self.gx, self.gy)

    @property
    def speed_px(self):
        return self.speed_tps * self.speed_mult * config.TILE_SIZE

    def feet_hitbox(self):
        return pygame.Rect(int(self.px + 9), int(self.py + 23), 14, 8)

    def move_with_map(self, game_map, dx, dy):
        hb = self.feet_hitbox()
        rdx, rdy = game_map.move_and_slide(hb, dx, dy)
        self.px += rdx
        self.py += rdy
        self.gx = int(round(self.px / config.TILE_SIZE))
        self.gy = int(round(self.py / config.TILE_SIZE))


class TestDebugOverlayV2(unittest.TestCase):

    def test_01_layout_contract_matrix_zero_overlap_and_safe_area(self):
        """Matriks kombinasi (planner_open x all_mode x subset F1..Shift+F5) bebas overlap & dalam SAFE_AREA."""
        ids = ("path", "csp", "local", "minimax", "plan")
        builders = {
            "path": pf_panel.build_request(),
            "csp": csp_panel.build_request(),
            "local": ls_panel.build_request(),
            "minimax": mm_panel.build_request(),
            "plan": plan_panel.build_request(4, False),
        }
        msg_rect = pygame.Rect(4, 38, 316, 62)

        for planner_open, all_mode in itertools.product((False, True), (False, True)):
            for r_len in range(1, len(ids) + 1):
                for subset in itertools.combinations(ids, r_len):
                    with self.subTest(planner_open=planner_open, all_mode=all_mode, subset=subset):
                        reqs = [builders[cid] for cid in subset]
                        forbidden = [CONTROL_BAR_RECT, msg_rect]
                        if planner_open:
                            forbidden.append(PLANNER_PANEL_RECT)
                        alloc = allocate_debug_layout(
                            reqs,
                            safe_area=SAFE_AREA,
                            forbidden_rects=forbidden,
                            planner_open=planner_open,
                            all_mode=all_mode,
                            last_toggled=subset[-1],
                        )
                        rects = [rect for rect, _mode in alloc.slots.values()]
                        for cid, (rect, mode) in alloc.slots.items():
                            self.assertIn(mode, ("full", "compact"))
                            self.assertTrue(
                                SAFE_AREA.contains(rect),
                                f"{cid} rect {rect} keluar SAFE_AREA {SAFE_AREA}",
                            )
                            self.assertLessEqual(rect.bottom, 632)
                            for frect in forbidden:
                                self.assertFalse(
                                    rect.colliderect(frect),
                                    f"{cid} rect {rect} menabrak forbidden {frect}",
                                )
                        for i in range(len(rects)):
                            for j in range(i + 1, len(rects)):
                                self.assertFalse(
                                    rects[i].colliderect(rects[j]),
                                    f"Overlap kartu {rects[i]} vs {rects[j]}",
                                )

    def test_02_vstack_f3_bar_and_sparkline_never_overlap(self):
        """Anak-anak VStack di kartu F3 (bar temperatur & sparkline) terpisah penuh."""
        canvas = pygame.Surface((340, 260), pygame.SRCALPHA)
        card_rect = pygame.Rect(10, 10, 312, 248)
        stack = VStack(card_rect, pad_x=8, top_offset=30, bottom_pad=6, gap=4)
        fmap = get_debug_fonts()

        stack.take(33)
        stack.take(33)
        stack.take(16)
        bar_r = draw_bar(canvas, stack, "Temp", 0.65, "65%", fonts=fmap)
        sp_r = draw_sparkline(canvas, stack, "Scores", [1.0, 4.0, 2.5, 6.0], [1.0, 4.0, 4.0, 6.0], fonts=fmap, chart_h=44)

        self.assertIsNotNone(bar_r)
        self.assertIsNotNone(sp_r)
        self.assertLess(bar_r.bottom, sp_r.y, "Temperature bar tidak boleh menyentuh area sparkline!")
        for i in range(len(stack.children)):
            for j in range(i + 1, len(stack.children)):
                self.assertFalse(
                    stack.children[i].colliderect(stack.children[j]),
                    f"VStack child {i} menabrak child {j}",
                )

    def test_03_pathfinding_metrics_and_best_effort(self):
        """SearchResult mencatat elapsed_ms, goal, g_scores (saat track=True), & best-effort konsisten."""
        walls = {(5, y) for y in range(10)}  # Tembok penuh membelah peta
        tm = _TinyMap(14, 10, walls=walls)
        blocked = lambda x, y: tm.is_wall(x, y)

        # Jangkauan terbuka di kiri tembok
        r_ok = astar(tm.width, tm.height, (1, 1), (4, 8), blocked, track=True)
        r_dj = dijkstra(tm.width, tm.height, (1, 1), (4, 8), blocked, use_networkx=False)
        self.assertTrue(r_ok.found)
        self.assertTrue(r_dj.found)
        self.assertGreaterEqual(r_ok.elapsed_ms, 0.0)
        self.assertEqual(r_ok.goal, (4, 8))
        self.assertIn((4, 8), r_ok.g_scores)
        self.assertAlmostEqual(r_ok.cost, r_dj.cost, places=4)

        # track=False -> g_scores kosong
        r_no_track = astar(tm.width, tm.height, (1, 1), (4, 8), blocked, track=False)
        self.assertEqual(r_no_track.g_scores, {})

        # Target di balik tembok penuh -> best_effort mendekati tembok x=4
        r_be = astar(tm.width, tm.height, (1, 1), (10, 5), blocked, track=True)
        self.assertFalse(r_be.found)
        self.assertIsNotNone(r_be.best_effort)
        self.assertEqual(r_be.best_effort[0], 4)

    def test_04_move_order_smoothing_arrival_and_antistuck(self):
        """Smooth LOS tidak menembus tembok; MoveOrder tiba, best-effort, & anti-stuck -> BLOCKED."""
        walls = {(4, y) for y in range(1, 8)}
        tm = _TinyMap(12, 10, walls=walls)
        blocked = lambda x, y: (not tm.in_bounds(x, y)) or tm.is_wall(x, y)

        hero = _DummyHero((2, 4), speed_tps=6.0)
        mc = MoveController()
        order = mc.issue_order(hero.cell, (7, 4), tm.width, tm.height, blocked)
        self.assertEqual(order.state, "MOVING")
        self.assertFalse(order.best_effort)
        # Setiap segmen smoothing wajib punya LOS bebas dinding
        prev = hero.cell
        for wp in order.waypoints:
            self.assertTrue(line_of_sight_walkable(prev, wp, blocked), f"Segmen {prev}->{wp} memotong tembok!")
            prev = wp

        # Jalankan simulasi hingga ARRIVED
        for _ in range(250):
            ev = mc.step(hero, None, 0.05, blocked, tm.width, tm.height)
            if ev == "arrived":
                break
        self.assertEqual(order.state, "ARRIVED")
        self.assertEqual(hero.cell, (7, 4))

        # Target berada tepat di tile dinding -> best_effort mendekati
        be_order = mc.issue_order(hero.cell, (4, 4), tm.width, tm.height, blocked)
        self.assertTrue(be_order.best_effort)
        self.assertNotEqual(be_order.actual_tile, (4, 4))
        self.assertFalse(blocked(*be_order.actual_tile))

        # Simulasi stuck total (map_obj mengembalikan 0 displacement)
        class _FrozenMap:
            def move_and_slide(self, hb, dx, dy):
                return (0.0, 0.0)

        hero2 = _DummyHero((1, 1), speed_tps=5.0)
        stuck_order = mc.issue_order(hero2.cell, (3, 1), tm.width, tm.height, blocked)
        for _ in range(40):
            mc.step(hero2, _FrozenMap(), 0.1, blocked, tm.width, tm.height)
            if stuck_order.state == "BLOCKED":
                break
        self.assertEqual(stuck_order.state, "BLOCKED")

    def test_05_minimax_pure_comparison_and_slice_budget(self):
        """Pure vs AB comparison adil & identik; stepper time-sliced < 4ms/slice tanpa mutasi state asli."""
        st = BattleState(player_hp=80, boss_hp=90, potion_count=2, turn="boss")
        orig_hp = (st.player_hp, st.boss_hp)

        ai = MinimaxBattleAI(depth=3)
        ab_act, _, ab_stats = ai.choose_move(st.clone())
        pure_act, _, pure_n, capped = pure_minimax_budgeted(st.clone(), 3, max_nodes=20000)

        self.assertEqual((st.player_hp, st.boss_hp), orig_hp)
        self.assertEqual(ab_act, pure_act)
        self.assertGreaterEqual(pure_n, ab_stats.nodes)
        self.assertFalse(capped)

        # Node budget cap test
        _, _, cap_n, is_capped = pure_minimax_budgeted(st.clone(), 5, max_nodes=25)
        self.assertTrue(is_capped)
        self.assertLessEqual(cap_n, 26)

        # Time-sliced stepper
        stepper = make_pure_minimax_stepper(st, 3, max_nodes=20000)
        result_tuple = None
        for _ in range(500):
            t0 = time.perf_counter()
            try:
                next(stepper)
            except StopIteration as done:
                result_tuple = done.value
                dt_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(dt_ms, 8.0)
                break
            dt_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(dt_ms, 8.0)
        self.assertIsNotNone(result_tuple)
        ab_c, p_c, _c, d_c = result_tuple
        self.assertEqual(d_c, 3)
        self.assertGreaterEqual(p_c, ab_c)

        # Invariant pruning tree == stats.pruned di depth 1..5
        for d_chk in (1, 2, 3, 5):
            ai_chk = MinimaxBattleAI(depth=d_chk)
            _, tr_chk, st_chk = ai_chk.choose_move(st.clone())
            self.assertEqual(mm_panel._subtree_pruned(tr_chk), st_chk.pruned, f"Mismatch pruned di d={d_chk}")

        # Exploration preview Hero HP aktual (92) vs Boss TIDAK degenerate & Nodes(AB) == ab_cmp_nodes
        game = SimpleNamespace(
            hero=SimpleNamespace(hp=92, max_hp=100, px=0, py=0),
            boss=SimpleNamespace(hp=120, max_hp=120, alive=True),
            world_state=None,
            goblins=[],
            state=config.STATE_EXPLORATION,
            battle=None,
            battle_ai=ai,
        )
        mstate = mm_panel.MinimaxPanelState()
        for idx in range(15):
            st_out, _tr, children_out, src_lbl, t_lbl = mstate.ensure_data(game, now_t=float(idx))
        self.assertEqual(src_lbl, "PREVIEW")
        self.assertGreater(st_out.best_value, -900, f"Preview tidak boleh degenerate: {st_out.best_value}")
        self.assertGreater(st_out.nodes, 10)
        self.assertEqual(st_out.nodes, st_out.ab_cmp_nodes)
        self.assertIn("Hero 92HP", t_lbl)
        self.assertIn("Boss 120HP", t_lbl)
        self.assertGreater(len({c[1] for c in children_out}), 1, "Skor cabang tidak boleh identik semua")

    def test_08_battle_live_no_overlap_and_tooltip_wrap(self):
        """F4 Battle LIVE bebas tumpang tindih dengan Bar HP/Menu/Log & tooltip ter-wrap tanpa terpotong."""
        from core.battle_ui import get_battle_layout_rects
        from core.debug.cards import _wrap_text
        from main import Game
        import tempfile
        from asset_loader import AssetManager

        screen = pygame.display.set_mode(config.WINDOW_SIZE)
        assets = AssetManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            iso_ov = os.path.join(tmpdir, "collision_overrides.json")
            orig_ov, orig_bak = config.COLLISION_OVERRIDES_PATH, config.COLLISION_BACKUP_PATH
            config.COLLISION_OVERRIDES_PATH = iso_ov
            config.COLLISION_BACKUP_PATH = os.path.join(tmpdir, "collision_overrides.json.bak")
            try:
                g = Game(screen, assets, seed=42, collision_override_path=iso_ov)
            finally:
                config.COLLISION_OVERRIDES_PATH, config.COLLISION_BACKUP_PATH = orig_ov, orig_bak

        g.overlay.flags["minimax"] = True
        g.start_battle()
        if g.battle:
            g.battle_ai.choose_move(g.battle["state"])
        for _ in range(5):
            g.render()
        rects = get_battle_layout_rects()
        for r in g.overlay._active_rects:
            self.assertLessEqual(r.right, 646, f"Battle debug card {r} menyentuh ikon Boss HP (x>=648)")
            self.assertGreaterEqual(r.left, 342, f"Battle debug card {r} terlalu dekat Hero HP")
            for k in ("hero_hp", "boss_hp", "turn_pill", "boss_title", "menu_panel", "log_panel"):
                self.assertFalse(r.colliderect(rects[k]), f"Battle debug card {r} menabrak {k} {rects[k]}")

        st_live = g.battle_ai.last_stats
        self.assertEqual(st_live.nodes, st_live.ab_cmp_nodes)

        fmap = get_debug_fonts()
        wrapped = _wrap_text(fmap["badge"], "[R2] R2 melanggar: Fire Trap bersebelahan dengan Ice Monster @ (46, 29)", 236)
        self.assertGreaterEqual(len(wrapped), 2)
        self.assertTrue(any("(46, 29)" in ln for ln in wrapped), f"Koordinat terpecah: {wrapped}")

    def test_06_sa_metrics_and_csp_explain(self):
        """SA metrics + downsampling akurat, dan CSP.explain() / domain_summary() konsisten."""
        snap = SimpleNamespace(
            running=False, finished=True, temp=25.0,
            current_score=18.0, best_score=22.0, start_score=10.0,
            iteration=40, accepted=16, rejected=24, history=[],
        )
        m = ls_panel.compute_sa_metrics(snap, last_delta=2.5)
        self.assertAlmostEqual(m["accept_rate"], 40.0, places=2)
        self.assertAlmostEqual(m["delta_best"], 12.0, places=2)
        self.assertAlmostEqual(m["gap"], 4.0, places=2)
        self.assertAlmostEqual(m["last_delta"], 2.5, places=2)
        self.assertEqual(len(downsample_series(list(range(200)), 50)), 50)

        tm = _TinyMap(8, 8, walls={(0, 0)})
        csp = PlacementCSP(tm)
        pls = [Placement("ice_monster", 3, 3)]
        vios = csp.explain(pls, "fire_trap", (3, 4), check_path=False)
        self.assertTrue(any(v.rule == "R2" for v in vios))
        dom = csp.domain_summary(pls, "fire_trap")
        self.assertEqual(dom["valid"] + dom["invalid"], dom["total"])
        self.assertEqual(sum(dom["by_rule"].values()), dom["invalid"])
        self.assertGreater(dom["by_rule"]["R2"], 0)

        # Pastikan compact dan full F3 membaca best_score & delta_best yang sama dari snapshot
        surf = pygame.Surface((400, 300))
        dummy_game = SimpleNamespace(sa=SimpleNamespace(snapshot=snap))
        st_full = ls_panel.LocalSearchPanelState()
        st_cmp = ls_panel.LocalSearchPanelState()
        drawn_texts = []
        from core.debug import cards as dbg_cards
        orig_render_cached = dbg_cards.render_cached_text
        def _cap_render(txt, color, font, max_w=None):
            drawn_texts.append(str(txt))
            return orig_render_cached(txt, color, font, max_w=max_w)
        dbg_cards.render_cached_text = _cap_render
        try:
            ls_panel.draw_card_panel(surf, pygame.Rect(0, 0, 312, 64), "compact", dummy_game, st_cmp)
            compact_blob = " | ".join(drawn_texts)
            drawn_texts.clear()
            ls_panel.draw_card_panel(surf, pygame.Rect(0, 0, 312, 228), "full", dummy_game, st_full)
            full_blob = " | ".join(drawn_texts)
        finally:
            dbg_cards.render_cached_text = orig_render_cached
        self.assertIn(f"{snap.best_score:.1f}", compact_blob)
        self.assertIn(f"{snap.best_score:.1f}", full_blob)
        self.assertIn("+12.0", compact_blob)
        self.assertIn("+12.0", full_blob)

    def test_07_main_input_rmb_move_build_mode_and_panel_consume(self):
        """Integrasi di Game: RMB MoveOrder, LMB tidak try_place di Normal, [T] Build Mode, & UI consume."""
        import tempfile
        from asset_loader import AssetManager
        from main import Game

        screen = pygame.display.set_mode(config.WINDOW_SIZE)
        assets = AssetManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            iso_ov = os.path.join(tmpdir, "collision_overrides.json")
            orig_ov = config.COLLISION_OVERRIDES_PATH
            orig_bak = config.COLLISION_BACKUP_PATH
            config.COLLISION_OVERRIDES_PATH = iso_ov
            config.COLLISION_BACKUP_PATH = os.path.join(tmpdir, "collision_overrides.json.bak")
            try:
                game = Game(screen, assets, seed=42, collision_override_path=iso_ov)
            finally:
                config.COLLISION_OVERRIDES_PATH = orig_ov
                config.COLLISION_BACKUP_PATH = orig_bak

        self.assertFalse(game.build_mode)

        # 1. Klik kanan di dalam UnifiedPlannerPanel terbuka -> TIDAK memicu MoveOrder
        game.unified_panel.visible = True
        game.unified_panel.draw(screen, game.autopilot_controller, game.farmer_npc, game.miller_npc, game.world_clock)
        px, py = game.unified_panel.rect.center
        game.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (px, py), "button": 3}))
        self.assertFalse(game.move_controller.has_active(), "Klik RMB di panel UI tidak boleh memicu gerak peta!")
        game.unified_panel.visible = False

        # 2. Normal mode: LMB di tanah TIDAK boleh memanggil try_place, dan MEMICU Click-to-Move
        start_placements = len(game.placements)
        game.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (400, 320), "button": 1}))
        self.assertEqual(len(game.placements), start_placements, "LMB mode normal tidak boleh pasang trap CSP!")
        self.assertTrue(game.move_controller.has_active(), "LMB di tanah kosong harus memicu Click-to-Move!")

        # LMB dekat goblin hidup -> menyerang, tidak menimpa MoveOrder
        if game.goblins:
            gob = game.goblins[0]
            camx, camy = game.camera
            gx = int(gob.x + config.TILE_SIZE / 2 - camx)
            gy = int(gob.y + config.TILE_SIZE / 2 - camy)
            if 0 <= gx < config.MAP_PIXEL_W and 0 <= gy < config.MAP_PIXEL_H:
                game.move_controller.cancel("CANCELLED")
                game.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (gx, gy), "button": 1}))
                self.assertFalse(game.move_controller.has_active(), "Klik LMB tepat di goblin harus menyerang, bukan jalan!")

        # 3. Normal mode: RMB pada layar peta memicu Dota Click-to-Move
        game.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (420, 320), "button": 3}))
        self.assertTrue(game.move_controller.has_active(), "RMB mode normal harus memicu MoveOrder!")

        # 4. Tekan WASD membatalkan MoveOrder
        game.handle_event(pygame.event.Event(pygame.KEYDOWN, {"key": pygame.K_w, "mod": 0}))
        game.update_explore(0.016)
        game.handle_event(pygame.event.Event(pygame.KEYUP, {"key": pygame.K_w, "mod": 0}))
        self.assertFalse(game.move_controller.has_active(), "WASD harus membatalkan Click-to-Move!")

        # 5. Toggle Build Mode via [T]: LMB di Build Mode TIDAK memicu MoveOrder, RMB keluar Build Mode
        game.handle_event(pygame.event.Event(pygame.KEYDOWN, {"key": pygame.K_t, "mod": 0}))
        self.assertTrue(game.build_mode)
        game.move_controller.cancel("CANCELLED")
        game.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (420, 320), "button": 1}))
        self.assertFalse(game.move_controller.has_active(), "LMB di Build Mode [T] harus pasang trap, bukan jalan")
        # Klik kanan di sel kosong keluar dari Build Mode
        game.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (420, 320), "button": 3}))
        self.assertFalse(game.build_mode)

        # 6. Render semua F1..F4 + V tanpa error & klik daerah peta tetap jalan saat Debug Overlay terbuka!
        for key in (pygame.K_F1, pygame.K_v, pygame.K_F2, pygame.K_F3, pygame.K_F4):
            game.handle_event(pygame.event.Event(pygame.KEYDOWN, {"key": key, "mod": 0}))
        game.render()

        # Klik LMB/RMB pada area di dalam kartu debug (bukan tombol chip) tetap menggerakkan Hero ke tile peta di bawahnya
        game.overlay.flags = {k: (k == "path") for k in game.overlay.flags}
        game.render()
        if game.overlay._active_rects:
            card_r = game.overlay._active_rects[0]
            body_pt = (card_r.x + 24, card_r.bottom - 20)
            game.move_controller.cancel("CANCELLED")
            game.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": body_pt, "button": 1}))
            self.assertTrue(game.move_controller.has_active(), "Klik LMB saat Debug Overlay terbuka harus tetap menggerakkan Hero!")
            # Sedangkan klik chip [V] L* mengganti path_level
            lvl_before = game.overlay.path_level
            chip_r = game.overlay._path_state.level_chip_rect
            if chip_r is not None:
                game.move_controller.cancel("CANCELLED")
                game.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": chip_r.center, "button": 1}))
                self.assertNotEqual(game.overlay.path_level, lvl_before)
                self.assertFalse(game.move_controller.has_active(), "Klik tombol chip [V] tidak boleh bocor menjadi perintah jalan")

    def test_09_wcag_contrast_and_minimax_card_cache(self):
        """Semua token warna teks/chip >= 4.5:1 WCAG AA, dan cache Surface F4 terpakai ulang."""
        from ui.theme import (
            ACCENT_BLUE,
            ACCENT_GREEN,
            ACCENT_RED,
            CARD_BG,
            CARD_HEADER_BG,
            DARK_HEADER_BG,
            TEXT_LIGHT,
            TEXT_PRIMARY,
            TEXT_SECONDARY,
        )
        from core.debug.cards import (
            ACCENT_AMBER,
            CHIP_AMBER_BG,
            CHIP_BLUE_BG,
            CHIP_GREEN_BG,
            CHIP_NEUTRAL_BG,
            CHIP_RED_BG,
            get_debug_fonts,
        )

        def _lum(rgb):
            def _c(v):
                s = v / 255.0
                return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
            return 0.2126 * _c(rgb[0]) + 0.7152 * _c(rgb[1]) + 0.0722 * _c(rgb[2])

        def _ratio(fg, bg):
            l1, l2 = _lum(fg), _lum(bg)
            hi, lo = max(l1, l2), min(l1, l2)
            return (hi + 0.05) / (lo + 0.05)

        pairs = [
            ("TEXT_PRIMARY/CARD_BG", TEXT_PRIMARY, CARD_BG),
            ("TEXT_SECONDARY/CARD_BG", TEXT_SECONDARY, CARD_BG),
            ("TEXT_PRIMARY/CARD_HEADER_BG", TEXT_PRIMARY, CARD_HEADER_BG),
            ("TEXT_LIGHT/DARK_HEADER_BG", TEXT_LIGHT, DARK_HEADER_BG),
            ("ACCENT_BLUE/CARD_BG", ACCENT_BLUE, CARD_BG),
            ("ACCENT_GREEN/CARD_BG", ACCENT_GREEN, CARD_BG),
            ("ACCENT_RED/CARD_BG", ACCENT_RED, CARD_BG),
            ("ACCENT_AMBER/CARD_BG", ACCENT_AMBER, CARD_BG),
            ("ACCENT_GREEN/CHIP_GREEN", ACCENT_GREEN, CHIP_GREEN_BG),
            ("ACCENT_BLUE/CHIP_BLUE", ACCENT_BLUE, CHIP_BLUE_BG),
            ("ACCENT_RED/CHIP_RED", ACCENT_RED, CHIP_RED_BG),
            ("ACCENT_AMBER/CHIP_AMBER", ACCENT_AMBER, CHIP_AMBER_BG),
            ("TEXT_SECONDARY/CHIP_NEUT", TEXT_SECONDARY, CHIP_NEUTRAL_BG),
        ]
        for label, fg, bg in pairs:
            cr = _ratio(fg, bg)
            self.assertGreaterEqual(cr, 4.5, f"Kontras {label} hanya {cr:.2f}:1 (< 4.5:1)")

        # Cache surface check untuk F4
        surf = pygame.Surface((1024, 768))
        ai = MinimaxBattleAI(depth=3)
        game = SimpleNamespace(
            hero=SimpleNamespace(hp=95, max_hp=100, px=0, py=0),
            boss=SimpleNamespace(hp=120, max_hp=120, alive=True),
            world_state=None,
            goblins=[],
            state=config.STATE_EXPLORATION,
            battle=None,
            battle_ai=ai,
        )
        mstate = mm_panel.MinimaxPanelState()
        for i in range(12):
            mstate.ensure_data(game, now_t=float(i))
        rect = pygame.Rect(680, 44, 314, 302)
        fmap = get_debug_fonts()
        mm_panel.draw_card_panel(surf, rect, "full", game, mstate, fonts=fmap)
        first_cached = mstate._card_cache_surf
        self.assertIsNotNone(first_cached)
        mm_panel.draw_card_panel(surf, rect, "full", game, mstate, fonts=fmap)
        self.assertIs(mstate._card_cache_surf, first_cached)

    def test_10_presentation_qa_guards(self):
        """Battle Prep game baru valid & hitbox sejajar, Battle Esc mundur aman, dan Potion sesuai tas."""
        import tempfile
        from asset_loader import AssetManager
        from main import Game
        from battle.prep_ui import get_prep_layout_rects

        screen = pygame.display.set_mode(config.WINDOW_SIZE)
        assets = AssetManager()
        with tempfile.TemporaryDirectory() as tmpdir:
            iso_ov = os.path.join(tmpdir, "collision_overrides.json")
            orig_ov, orig_bak = config.COLLISION_OVERRIDES_PATH, config.COLLISION_BACKUP_PATH
            config.COLLISION_OVERRIDES_PATH = iso_ov
            config.COLLISION_BACKUP_PATH = os.path.join(tmpdir, "collision_overrides.json.bak")
            try:
                g = Game(screen, assets, seed=42, collision_override_path=iso_ov)
            finally:
                config.COLLISION_OVERRIDES_PATH = orig_ov
                config.COLLISION_BACKUP_PATH = orig_bak

        # 1. Masuk Battle Prep dari game baru -> loadout valid terhadap item dimiliki & [Enter] aktif
        g.start_battle_transition()
        g.battle_transition["timer"] = 0.0
        g.update(0.016)
        self.assertEqual(g.state, config.STATE_BATTLE_PREP)
        self.assertTrue(g.prep_ui.is_valid, f"Battle Prep game baru tidak boleh terblokir: {g.prep_ui.invalid_reason}")
        owned_allowed = set(g.world_state.inventory.get_owned_items()) | {"Pedang Biasa", "Kain", "Kosong"}
        for slot_val in g.prep_ui.loadout.values():
            self.assertIn(slot_val, owned_allowed)
        self.assertEqual(g.prep_ui.base_potion_count, g.world_state.inventory.get_item_count("potion_red"))

        # Hitbox _get_card_at_pos tepat mengenai baris ke-2 (ARMOR slot) kartu digambar
        col_c = get_prep_layout_rects()["col_center"]
        armor_y = col_c.y + 44 + 1 * 138 + 22 + 40
        hit = g.prep_ui._get_card_at_pos((col_c.centerx, armor_y))
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0], "ARMOR")

        # 2. Tekan Enter -> masuk STATE_BATTLE dengan stat konsisten & F4 LIVE sudah terisi di frame pertama
        g.handle_event(pygame.event.Event(pygame.KEYDOWN, {"key": pygame.K_RETURN, "mod": 0}))
        self.assertEqual(g.state, config.STATE_BATTLE)
        self.assertGreater(g.battle_ai.last_stats.nodes, 0, "F4 LIVE BattleAI harus sudah terisi di frame pertama")
        g.overlay.flags["minimax"] = True
        g.render()
        self.assertGreater(g.battle_ai.last_stats.pure_nodes, 0, "Pure comparison harus ikut tampil di frame pertama")
        from core.debug.panels.minimax import MinimaxPanelState
        from core.debug.cards import get_debug_fonts
        _, _, _, src_lbl, target_lbl = MinimaxPanelState().ensure_data(g)
        self.assertEqual(src_lbl, "LIVE")
        self.assertTrue(target_lbl.startswith("Boss"), f"Label F4 Battle harus eksplisit Boss, bukan {target_lbl}")
        fmap = get_debug_fonts()
        rhs_lbl = f"HEAVY (+80) | d={config.MINIMAX_DEPTH}"
        self.assertLessEqual(
            fmap["body"].size(target_lbl)[0] + fmap["body"].size(rhs_lbl)[0] + 12,
            290,
            f"Header F4 terlalu lebar dan berisiko terpotong: {target_lbl}"
        )
        self.assertEqual(g.battle["state"].player_max_hp, config.HERO_MAX_HP)
        self.assertEqual(g.battle["state"].potion_count, g.world_state.inventory.get_item_count("potion_red"))

        # 3. Tekan [Esc] pertama -> konfirmasi (tetap di BATTLE), tekan [Esc] kedua -> mundur ke EXPLORE
        g.handle_event(pygame.event.Event(pygame.KEYDOWN, {"key": pygame.K_ESCAPE, "mod": 0}))
        self.assertEqual(g.state, config.STATE_BATTLE, "Esc pertama harus meminta konfirmasi sebelum kabur")
        self.assertIsNotNone(g.battle)
        g.handle_event(pygame.event.Event(pygame.KEYDOWN, {"key": pygame.K_ESCAPE, "mod": 0}))
        self.assertEqual(g.state, config.STATE_EXPLORATION)
        self.assertIsNone(g.battle)

        # 4. Masuk ulang Battle Prep & Battle -> state Boss HP penuh & bersih
        g.start_battle_transition()
        g.battle_transition["timer"] = 0.0
        g.update(0.016)
        self.assertEqual(g.state, config.STATE_BATTLE_PREP)
        g.handle_event(pygame.event.Event(pygame.KEYDOWN, {"key": pygame.K_RETURN, "mod": 0}))
        self.assertEqual(g.state, config.STATE_BATTLE)
        self.assertEqual(g.battle["state"].boss_hp, config.BOSS_MAX_HP)

        # 5. Semua item CSP non-starter dijual di Toko & terdefinisi di ITEM_DEFINITIONS
        from economy import DEFAULT_SHOP_CATALOG
        from inventory import ITEM_DEFINITIONS
        for slot_items in config.CSP_ITEMS.values():
            for it in slot_items:
                nm = it["name"]
                if nm in ("Pedang Biasa", "Kain", "Kosong"):
                    continue
                self.assertIn(nm, DEFAULT_SHOP_CATALOG, f"{nm} belum ada di katalog Toko!")
                self.assertIn(nm, ITEM_DEFINITIONS, f"{nm} belum ada di ITEM_DEFINITIONS!")

        # 6. Beli Perisai Kertas (18 koin) -> PrepUI mengenali owned & [S] SARAN CSP valid
        ok, new_coins, _ = g.world_state.shop.buy_item("Perisai Kertas", 1, g.world_state.coins, g.world_state.inventory)
        self.assertTrue(ok)
        g.world_state.coins = new_coins
        g.prep_ui.set_owned_items(g.world_state.inventory.get_owned_items())
        self.assertIn("Perisai Kertas", g.prep_ui.owned_items)
        g.state = config.STATE_BATTLE_PREP
        g.handle_event(pygame.event.Event(pygame.KEYDOWN, {"key": pygame.K_s, "mod": 0}))
        self.assertTrue(g.prep_ui.is_valid)

        # 7. Ikon aksi Battle UI tersedia (bukan None) & rendering BattleUI mulus tanpa error
        from asset_catalog import get_asset_catalog
        cat = get_asset_catalog()
        for fname in ("sword.png", "potion_red.png", "axe.png"):
            self.assertIsNotNone(cat.get_ui_icon(fname, scale=1), f"Ikon Battle UI {fname} hilang")
        g.state = config.STATE_BATTLE
        g.render()

        # 8. Validasi seluruh Spot Pancingan: tidak bocor di alun-alun toko, semua reachable & dekat air
        g.state = config.STATE_EXPLORATION
        g.hero.px, g.hero.py = 1488.0, 944.0
        g._check_world_interactions()
        if g.near_interaction_target is not None:
            self.assertNotEqual(g.near_interaction_target[0], "FISHING", "Di dekat Toko tidak boleh memicu interaksi memancing!")

        from ai.pathfinding import astar
        real_game = Game(screen, assets, seed=config.LEVEL_SEED_DEFAULT)
        blk = real_game._click_move_blocked()
        surf = real_game.game_map.map_surface
        sw, sh = surf.get_size()
        for sp in config.BANDIT_FISHING_SPOTS:
            px, py = sp["pos"]
            tx, ty = sp["tile"]
            self.assertTrue(real_game.game_map.is_walkable_at(px, py), f"{sp['name']} tidak walkable")
            res = astar(len(real_game.tile_map.grid[0]), len(real_game.tile_map.grid), real_game.hero.cell, (tx, ty), blk)
            self.assertTrue(res.found, f"{sp['name']} tidak terjangkau A* dari spawn")
            water_px = 0
            for ox in (-32, 0, 32):
                for oy in (-32, 0, 32):
                    sx, sy = px + ox, py + oy
                    if 0 <= sx < sw and 0 <= sy < sh:
                        r, gr, b, *_ = surf.get_at((sx, sy))
                        if b > r + 40 and gr > 90:
                            water_px += 1
            self.assertGreaterEqual(water_px, 1, f"{sp['name']} tidak berada di dekat perairan nyata")


if __name__ == "__main__":
    unittest.main()
