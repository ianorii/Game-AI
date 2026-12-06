"""tests/test_ui_kit.py - Uji ringan Kit UI 9-slice berbasis LiteUI-Fantasy."""

import os
import sys
import unittest
import pygame

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

from ui.kit import UIKit, draw_bar, draw_panel_9slice, draw_slot, draw_toggle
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


if __name__ == "__main__":
    unittest.main()

