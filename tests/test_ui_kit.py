"""tests/test_ui_kit.py - Uji ringan Kit UI 9-slice berbasis LiteUI-Fantasy."""

import os
import sys
import unittest
import pygame

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from ui.kit import UIKit, draw_bar, draw_checkbox, draw_panel_9slice, draw_slot, draw_toggle
from planning.planner_ui import UnifiedPlannerPanel


class TestUIKit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.display.set_mode((1024, 768))

    def test_01_nine_slice_three_sizes_and_cache(self):
        kit = UIKit()
        sizes = [(140, 60), (390, 108), (420, 240)]
        canvas = pygame.Surface((600, 400), pygame.SRCALPHA)

        for sz in sizes:
            s1 = kit.get_nine_slice("Panel.png", sz, scale=2)
            s2 = kit.get_nine_slice("Panel.png", sz, scale=2)
            self.assertEqual(s1.get_size(), sz)
            self.assertIs(s1, s2, "Surface 9-slice harus ter-cache")
            r = draw_panel_9slice(canvas, pygame.Rect(10, 10, sz[0], sz[1]), "Panel.png", scale=2, kit=kit)
            self.assertEqual(r.size, sz)

            ts = kit.get_nine_slice("Title Panel 2.png", (sz[0], 28), scale=2)
            self.assertEqual(ts.get_size(), (sz[0], 28))

    def test_02_bar_toggle_and_slot_bounds(self):
        kit = UIKit()
        canvas = pygame.Surface((400, 200), pygame.SRCALPHA)

        for ratio in (0.0, 0.5, 1.0):
            br = draw_bar(canvas, pygame.Rect(10, 10, 160, 16), ratio, kit=kit)
            self.assertEqual(br.size, (160, 16))

        t_on = draw_toggle(canvas, (10, 40), True, scale=2, kit=kit)
        t_off = draw_toggle(canvas, (60, 40), False, scale=2, kit=kit)
        self.assertEqual(t_on.size, (32, 16))
        self.assertEqual(t_off.size, (32, 16))

        sr = draw_slot(canvas, pygame.Rect(10, 80, 36, 36), kit=kit)
        self.assertEqual(sr.size, (36, 36))

    def test_03_missing_asset_graceful_fallback(self):
        kit = UIKit()
        surf = kit.get_nine_slice("DoesNotExist.png", (120, 50), scale=2)
        self.assertEqual(surf.get_size(), (120, 50))

    def test_04_tab4_fonts_min_12px_and_fast_cached_draw(self):
        import time
        panel = UnifiedPlannerPanel()
        panel.visible = True
        panel.active_tab = 4
        canvas = pygame.Surface((1024, 768), 0, 32)
        # Uji render fallback (mas_manager=None) dengan warm-up + ukur frame time
        panel.draw(canvas, mas_manager=None)
        t0 = time.perf_counter()
        for _ in range(20):
            panel.draw(canvas, mas_manager=None)
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 20.0
        self.assertLess(avg_ms, 5.0, f"Draw Tab 4 terlalu lambat: {avg_ms:.2f} ms")
        self.assertGreaterEqual(panel.font_tab4_body.get_height(), 13)
        self.assertGreaterEqual(panel.font_tab4_label.get_height(), 12)

    def test_05_warm_up_populates_cache(self):
        kit = UIKit()
        self.assertEqual(len(kit._scaled_cache), 0)
        kit.warm_up()
        self.assertGreater(len(kit._scaled_cache), 10)
        panel = UnifiedPlannerPanel()
        panel.warm_up(mas_manager=None)
        self.assertFalse(panel.visible)

    def test_06_all_tabs_liteui_render_fast_and_checkbox_helper(self):
        """Semua tab 0..4 UnifiedPlannerPanel & widget checkbox LiteUI render bersih (<5ms/frame)."""
        import time

        kit = UIKit()
        canvas = pygame.Surface((1024, 768), 0, 32)
        cb_off = draw_checkbox(canvas, (10, 10), False, size=14, kit=kit)
        cb_on = draw_checkbox(canvas, (30, 10), True, size=14, kit=kit)
        self.assertEqual(cb_off.size, (14, 14))
        self.assertEqual(cb_on.size, (14, 14))

        panel = UnifiedPlannerPanel()
        panel.warm_up(mas_manager=None)
        panel.visible = True
        for tab_idx in (0, 1, 2, 3, 4):
            panel.active_tab = tab_idx
            panel.draw(canvas, mas_manager=None)
            t0 = time.perf_counter()
            for _ in range(15):
                panel.draw(canvas, mas_manager=None)
            avg_ms = (time.perf_counter() - t0) * 1000.0 / 15.0
            self.assertLess(avg_ms, 5.0, f"Tab {tab_idx} terlalu lambat: {avg_ms:.2f} ms")

    def test_07_modals_liteui_and_monitor_gate_key_remove(self):
        """InventoryUI/ShopUI/WorkshopUI render dgn LiteUI & PlanMonitor.trigger_demo_replan aman untuk gate_key."""
        from inventory import Inventory, InventoryUI, ITEM_DEFINITIONS
        from economy import Shop, ShopUI
        from workshop import WorkshopUI
        from world_state import WorldState
        from planning.monitor import PlanMonitor

        self.assertIn("gate_key", ITEM_DEFINITIONS)
        canvas = pygame.Surface((1024, 768), 0, 32)

        inv = Inventory()
        inv.add_item("gate_key", 1)
        inv_ui = InventoryUI()
        inv_ui.is_open = True
        inv_ui.hover_slot = 0
        inv_ui.draw(canvas, inv, coins=25)

        shop_ui = ShopUI()
        shop_ui.is_open = True
        shop_ui.draw(canvas, Shop(), inv, coins=25)

        ws = WorldState()
        ws.inventory.add_item("gate_key", 1)
        ws_ui = WorkshopUI()
        ws_ui.is_open = True
        ws_ui.draw(canvas, ws)

        mon = PlanMonitor(ws)
        ok, _, _ = mon.trigger_demo_replan(reason="test gate_key remove")
        self.assertTrue(ok)
        self.assertFalse(ws.inventory.has_item("gate_key", 1))

    def test_08_theme_fonts_min_12px_and_contrast_wcag(self):
        """Semua font UI terpadu >= 12px (get_height >= 17) & seluruh pasangan teks WCAG >= 4.5:1."""
        from ui.theme import get_theme_fonts, build_contrast_table
        from core.debug_overlay import DebugOverlay
        from inventory import InventoryUI
        from economy import ShopUI
        from workshop import WorkshopUI

        fonts = get_theme_fonts()
        for role, f in fonts.items():
            self.assertGreaterEqual(f.get_height(), 17, f"Font role '{role}' terlalu kecil: {f.get_height()}")

        panel = UnifiedPlannerPanel()
        for attr in ("font_header", "font_tab", "font_title", "font_body", "font_bold", "font_badge", "font_mono",
                     "font_tab4_title", "font_tab4_body", "font_tab4_label", "font_tab4_mono"):
            f = getattr(panel, attr)
            self.assertGreaterEqual(f.get_height(), 17, f"UnifiedPlannerPanel.{attr} < 12px")

        overlay = DebugOverlay()
        overlay._ensure_fonts()
        for attr in ("_font", "_font_small", "_font_mono", "_font_big"):
            self.assertGreaterEqual(getattr(overlay, attr).get_height(), 17, f"DebugOverlay.{attr} < 12px")

        for ui_obj, attrs in (
            (InventoryUI(), ("font_title", "font_body", "font_num", "font_label")),
            (ShopUI(), ("font_title", "font_tab", "font_body", "font_xs", "font_btn")),
            (WorkshopUI(), ("font_title", "font_card_title", "font_body", "font_xs", "font_btn")),
        ):
            for attr in attrs:
                self.assertGreaterEqual(getattr(ui_obj, attr).get_height(), 17, f"{type(ui_obj).__name__}.{attr} < 12px")

        for row in build_contrast_table():
            if row["kind"] == "decorative":
                continue
            if row["kind"] == "header":
                min_req = 7.0
            elif row["kind"] == "text":
                min_req = 6.8 if "TEXT_SECONDARY" in row["pair"] and "TOOLTIP_CREAM" in row["pair"] else 7.0
            else:
                min_req = 4.5
            self.assertGreaterEqual(
                row["ratio"], min_req,
                f"Kontras kurang pada {row['pair']}: {row['ratio']:.2f}:1 < {min_req}:1"
            )

    def test_09_static_labels_unclipped_and_debug_overlay_light_render(self):
        """Label statis Tab 0..4 muat dalam kontainer & DebugOverlay tema terang render bersih."""
        from types import SimpleNamespace
        from core.debug_overlay import DebugOverlay

        panel = UnifiedPlannerPanel()
        w_inner = panel.rect.w - 32
        static_labels = [
            (panel.font_header, "DEBUG OVERLAY: AUTOMATED PLANNING", w_inner - 10),
            (panel.font_header, "DEBUG OVERLAY: DECISIONS UNDER UNCERTAINTY", w_inner - 10),
            (panel.font_tab, "[F7] Plan", 76),
            (panel.font_tab, "[F8] DUU", 76),
            (panel.font_tab, "[F12] LLM/MAS", 120),
            (panel.font_bold, "MINION GOBLIN: INFERENSI BAYES", w_inner - 110),
            (panel.font_bold, "TIM DESA OTONOM (LLM MULTI-AGEN)", w_inner - 110),
            (panel.font_bold, "KEBIJAKAN RISIKO: MEU", w_inner - 110),
        ]
        for font_obj, text, limit_px in static_labels:
            self.assertLessEqual(
                font_obj.size(text)[0], limit_px,
                f"Teks statis '{text}' melebihi lebar {limit_px}px ({font_obj.size(text)[0]}px)"
            )

        overlay = DebugOverlay()
        for k in overlay.flags:
            overlay.flags[k] = True
        canvas = pygame.Surface((1024, 768), 0, 32)
        mon = SimpleNamespace(
            status="OK",
            replan_count=0,
            last_failure="-",
            step_states=lambda: [
                ("DONE", SimpleNamespace(name="EQUIP_GEAR", description="Pasang loadout")),
                ("ACTIVE", SimpleNamespace(name="GET_KEY", description="Ambil kunci segel")),
                ("PENDING", SimpleNamespace(name="KILL_BOSS", description="Kalahkan boss")),
            ],
        )
        fake_game = SimpleNamespace(
            state="EXPLORATION",
            camera=(0, 0),
            hero=SimpleNamespace(cell=(2, 2)),
            monsters=[],
            boss=SimpleNamespace(alive=False, px=0, py=0),
            battle=None,
            unified_panel=panel,
            path_result=SimpleNamespace(
                algorithm="A*", nodes_expanded=12, path=[(2, 2), (3, 2)],
                found=True, open_set={(4, 2)}, closed_set={(1, 2)},
            ),
            csp_report=SimpleNamespace(
                ok_cells=[(2, 2)], bad_cells=[], constraints=[("C1", True, "Semua valid")],
                energy_used=2, capacity=8, violations=[],
            ),
            placements=[],
            hover=None,
            hover_report_ok=True,
            sa=SimpleNamespace(snapshot=SimpleNamespace(
                running=False, finished=True, temp=12.5, current_score=10.0,
                best_score=14.0, start_score=4.0, iteration=25, accepted=12,
                rejected=13, history=[(0, 4.0), (1, 10.0), (2, 14.0)],
            )),
            battle_ai=SimpleNamespace(
                last_stats=SimpleNamespace(depth=3, nodes=18, pruned=4, best_value=5, alpha=-100000, beta=100000),
                last_root_children=[("SERANG", 5, -100000, 100000), ("BERTAHAN", -2, -100000, 100000)],
                last_tree=None,
            ),
            plan_monitor=mon,
        )
        overlay.draw(canvas, fake_game)

    def test_10_repo_fonts_bundled_and_loaded_first(self):
        """Font UI dimuat dari assets/fonts/ repo (+ OFL.txt), dan fallback default memicu warning."""
        import os
        from unittest import mock
        import ui.theme as theme
        from planning import htn

        repo_fonts_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "assets", "fonts")
        )
        for fname in ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf", "NotoSansMono-Regular.ttf", "OFL.txt"):
            self.assertTrue(os.path.exists(os.path.join(repo_fonts_dir, fname)), f"Hilang: {fname}")

        # Reset cache agar menguji pemuatan fresh dari repo
        theme._FONT_CACHE = None
        theme._LOADED_FONT_PATHS.clear()
        fonts = theme.get_theme_fonts()
        paths = theme.get_loaded_font_paths()
        self.assertEqual(set(paths.keys()), set(theme.FONT_SPECS.keys()))
        for role, loaded_path in paths.items():
            self.assertTrue(
                loaded_path.startswith(repo_fonts_dir),
                f"Font '{role}' bukan dari repo assets/fonts/: {loaded_path}"
            )
            self.assertTrue(os.path.exists(loaded_path))

        # Speech bubble memakai font tema repo
        htn._BUBBLE_FONT_CACHE = None
        self.assertIs(htn._get_bubble_font(), fonts["label_bold"])

        # Fallback ke font bawaan pygame harus memicu log warning
        with mock.patch("ui.theme.os.path.exists", return_value=False), \
             mock.patch("ui.theme.pygame.font.match_font", return_value=None):
            with self.assertLogs("ui.theme", level="WARNING"):
                f_fb, src_fb = theme._load_ttf(("nonexistent.ttf",), 12)
            self.assertEqual(src_fb, "pygame:default")
            self.assertGreaterEqual(f_fb.get_height(), 12)


if __name__ == "__main__":
    unittest.main()

