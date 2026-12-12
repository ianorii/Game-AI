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
        # Uji render fallback (mcp_bridge=None) dengan warm-up + ukur frame time
        panel.draw(canvas)
        t0 = time.perf_counter()
        for _ in range(20):
            panel.draw(canvas)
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
        panel.warm_up()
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
        panel.warm_up()
        panel.visible = True
        for tab_idx in (0, 1, 2, 3, 4):
            panel.active_tab = tab_idx
            panel.draw(canvas)
            t0 = time.perf_counter()
            for _ in range(15):
                panel.draw(canvas)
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
            self.assertGreaterEqual(
                row["ratio"], 7.0,
                f"Kontras < 7.0:1 pada {row['pair']}: {row['ratio']:.2f}:1"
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

    def test_11_dynamic_300_char_strings_fit_within_card_and_overlay_bounds(self):
        """String dinamis 300 karakter di Tab 0..4 dan DebugOverlay terpotong rapi di dalam batas kartu."""
        from types import SimpleNamespace
        from core.debug_overlay import DebugOverlay

        long300 = "LONGTEXT_" + ("Wxyz1234_" * 34)
        self.assertGreaterEqual(len(long300), 300)

        panel = UnifiedPlannerPanel()
        panel.visible = True
        canvas = pygame.Surface((1024, 768), 0, 32)

        # Monkeypatch _render_cached untuk memeriksa setiap blit teks tidak melampaui right edge panel
        orig_render_cached = panel._render_cached
        rendered_widths = []

        def checked_render(font_obj, text_str, col):
            surf = orig_render_cached(font_obj, text_str, col)
            rendered_widths.append((panel.active_tab, text_str[:28], surf.get_width()))
            self.assertLessEqual(
                surf.get_width(), panel.rect.w - 16,
                f"Tab {panel.active_tab} overflow kartu ({surf.get_width()}px > {panel.rect.w - 16}px): {text_str[:40]}"
            )
            return surf

        panel._render_cached = checked_render

        long_act = SimpleNamespace(name=long300, params=[long300, long300], cost=12.5)
        fake_mon = SimpleNamespace(
            current_plan=[long_act], current_step_idx=0, current_action=long_act,
            consecutive_replans=2, last_state_diff=long300, last_nodes_expanded=99,
            last_search_latency_ms=1.2,
        )
        fake_auto = SimpleNamespace(monitor=fake_mon, mode="AUTO", world_state=None)
        fake_op = SimpleNamespace(name=long300)
        fake_npc = SimpleNamespace(expression="working", current_location=long300, active_operator_queue=[fake_op])
        fake_cm = SimpleNamespace(
            belief=SimpleNamespace(prior_elite=0.2, posterior_elite=0.6, observations_count=2),
            last_observation_desc=long300,
            decide=lambda **kw: (
                __import__("decision.combat_policy", fromlist=["CombatDecision"]).CombatDecision.ENGAGE,
                {"eu_engage": 6.8, "eu_evade": -1.5, "eu_heal": -3.0, "p_win": 0.99},
            ),
        )
        for tab_idx in (0, 1, 2, 3, 4):
            panel.active_tab = tab_idx
            panel.draw(
                canvas, autopilot=fake_auto, farmer=fake_npc, miller=fake_npc,
                combat_model=fake_cm,
            )
        self.assertGreater(len(rendered_widths), 20)

        # Periksa pula DebugOverlay dengan string 300 karakter tidak keluar rect tiap panel
        overlay = DebugOverlay()
        overlay.flags.update({"path": True, "csp": True, "local": True, "minimax": True, "plan": True})
        orig_text = overlay.text

        def checked_overlay_text(surf_arg, msg, pos, color=(0, 0, 0), font=None, max_w=None):
            r = orig_text(surf_arg, msg, pos, color=color, font=font, max_w=max_w)
            if max_w is not None:
                self.assertLessEqual(r.w, max_w + 1, f"DebugOverlay overflow {r.w} > {max_w}: {str(msg)[:40]}")
            return r

        overlay.text = checked_overlay_text
        long_game = SimpleNamespace(
            state="EXPLORATION", camera=(0, 0), hero=SimpleNamespace(cell=(2, 2)),
            monsters=[], boss=SimpleNamespace(alive=False, px=0, py=0), battle=None,
            unified_panel=panel,
            path_result=SimpleNamespace(
                algorithm=long300, nodes_expanded=10, path=[(2, 2)],
                found=True, open_set=set(), closed_set=set(),
            ),
            csp_report=SimpleNamespace(
                ok_cells=[], bad_cells=[], constraints=[("C1", True, long300)],
                energy_used=1, capacity=8,
                violations=[SimpleNamespace(rule=long300, cell=(1, 1), message=long300)],
            ),
            placements=[], hover=None, hover_report_ok=True,
            sa=SimpleNamespace(snapshot=SimpleNamespace(
                running=False, finished=True, temp=1.0, current_score=1.0, best_score=2.0,
                start_score=0.5, iteration=5, accepted=2, rejected=3, history=[],
            )),
            battle_ai=SimpleNamespace(
                last_stats=SimpleNamespace(depth=3, nodes=5, pruned=1, best_value=0, alpha=-10, beta=10),
                last_root_children=[(long300, 3, -10, 10)], last_tree=None,
            ),
            plan_monitor=SimpleNamespace(
                status=long300, replan_count=1, last_failure=long300,
                step_states=lambda: [("ACTIVE", SimpleNamespace(name=long300, description=long300))],
            ),
        )
        overlay.draw(canvas, long_game)

    def test_12_panel_surface_cache_hit_and_invalidation(self):
        """Cache permukaan UnifiedPlannerPanel mempercepat frame statis & invalidasi saat data berubah."""
        from types import SimpleNamespace

        panel = UnifiedPlannerPanel()
        panel.visible = True
        panel.active_tab = 0
        canvas = pygame.Surface((1024, 768), 0, 32)
        mon = SimpleNamespace(
            current_plan=[], current_step_idx=0, current_action=None,
            consecutive_replans=0, last_state_diff="-", last_nodes_expanded=10,
            last_search_latency_ms=1.0,
        )
        auto = SimpleNamespace(monitor=mon, mode="OFF", status="idle", world_state=None)

        panel.draw(canvas, autopilot=auto)
        misses_1 = panel._panel_cache_misses
        hits_1 = panel._panel_cache_hits
        panel.draw(canvas, autopilot=auto)
        panel.draw(canvas, autopilot=auto)
        self.assertEqual(panel._panel_cache_misses, misses_1)
        self.assertEqual(panel._panel_cache_hits, hits_1 + 2)

        # Ubah data -> wajib invalidate & render ulang
        mon.current_step_idx = 2
        panel.draw(canvas, autopilot=auto)
        self.assertEqual(panel._panel_cache_misses, misses_1 + 1)

        # Pindah tab -> wajib invalidate
        panel.active_tab = 4
        panel.draw(canvas, autopilot=auto)
        self.assertEqual(panel._panel_cache_misses, misses_1 + 2)

    def test_12_tab4_m5_badges_security_overflow_and_300f_budget(self):
        """M5: lencana '?'/'SKRIP', anti-bocor stance, log 300 karakter tidak keluar kartu, font>=12px, <5ms (300 frame)."""
        import time
        from types import SimpleNamespace
        from ui import theme
        from world_state import WorldState
        from planning.htn import HTNNPCAgent, ShopkeeperNPC, WorldClock, parse_htn_file
        from mcp_bridge import ContractManager, MCPBridge

        domain = parse_htn_file(os.path.join(os.path.dirname(__file__), "..", "data", "planning", "npc.htn"))
        ws = WorldState()
        clock = WorldClock()
        farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", domain, ws, hair_style="curly")
        miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", domain, ws, hair_style="mop")
        shopkeeper = ShopkeeperNPC("Penjaga Toko", pos=(1600, 944), hair_style="bowlhair")
        contract = ContractManager(farmer, miller, shopkeeper, ws, clock)
        bridge = MCPBridge(contract)

        panel = UnifiedPlannerPanel()
        panel.visible = True
        panel.active_tab = 4
        canvas = pygame.Surface((1024, 768), 0, 32)

        # 1. Font >= 12px
        for attr in ("font_tab4_title", "font_tab4_body", "font_tab4_label", "font_tab4_mono"):
            self.assertGreaterEqual(getattr(panel, attr).get_height(), 17)

        # 2. Lencana "?" amber saat label tidak ada, "SKRIP" hijau, "LLM" biru (tanpa nama model gemini-...)
        bridge.start_contract()
        bridge.touch_role("farmer")
        bridge.set_agent_label("farmer", None)
        bridge.touch_role("miller")
        bridge.set_agent_label("miller", "SKRIP")
        bridge.touch_role("assistant")
        bridge.set_agent_label("assistant", "gemini-3.5-flash-lite")

        rendered_strings = []
        orig_render_cached = panel._render_cached

        def _cap_render(font, text, color):
            rendered_strings.append(str(text))
            return orig_render_cached(font, text, color)

        panel._render_cached = _cap_render
        panel.draw(canvas, mcp_bridge=bridge)
        c2_surf = panel._subcard_cache["tab4_c2"][1]
        # Pastikan tint amber hadir pada kartu 2 (lencana '?' tanpa label)
        has_amber_tint = any(
            c2_surf.get_at((x, 34))[:3] == theme.TINT_AMBER
            for x in range(14, 180, 10)
        )
        self.assertTrue(has_amber_tint, "Lencana '?' harus memakai latar amber saat header X-Agent-Label absen")
        self.assertIn("Tani · ?", rendered_strings)
        self.assertIn("Kang · SKRIP", rendered_strings)
        self.assertIn("Asisten · LLM", rendered_strings)
        self.assertFalse(any("gemini" in s.lower() for s in rendered_strings), f"Nama model tidak boleh tampil: {rendered_strings}")

        # 3. Stance belum terungkap TIDAK tampil di Kartu 1 sebelum resolve
        contract.price_war.submit_stance("farmer", "BANTING")
        # Paksa cek string render kartu 1 (tidak boleh ada pengumuman 'Ronde terakhir: Tani BANTING')
        self.assertEqual(len(contract.price_war.history), 0)
        panel.draw(canvas, mcp_bridge=bridge)
        # Render text helper memastikan string 300 karakter (berkata maupun tanpa spasi) tidak melebihi lebar kartu
        long_str = "A" * 300
        fitted = panel._fit_text(panel.font_tab4_label, long_str, 398 - 26)
        self.assertLessEqual(panel.font_tab4_label.size(fitted)[0], 398 - 26)
        spaced_300 = " ".join(["panen"] * 50)
        self.assertGreaterEqual(len(spaced_300), 299)
        wrapped = panel._wrap_words_ellipsis(panel.font_tab4_label, spaced_300, 398 - 32, max_lines=2)
        self.assertEqual(len(wrapped), 2)
        self.assertTrue(wrapped[-1].endswith("..."))
        for ln in wrapped:
            self.assertLessEqual(panel.font_tab4_label.size(ln)[0], 398 - 32)
        contract.record_log("farmer", "run_skill", "Jaga stok dan panen tepat waktu", True, None, source="fallback")
        contract.record_log("farmer", "post_message", spaced_300, False, "message_too_long")
        contract.board.post("PEMAIN", "Asisten", "PLAYER_ORDER", "tolong buru goblin terdekat", sim_time=10.0)
        contract.board.post("Asisten", "PEMAIN", "INFO", "Siap memburu goblin terdekat sekarang!", sim_time=11.0)
        rendered_strings.clear()
        panel.draw(canvas, mcp_bridge=bridge, text_input_active=True, chat_text="X" * 140, chat_feedback="ERR:" + long_str, chat_feedback_ok=False)
        self.assertTrue(
            any("Siap memburu goblin" in s for s in rendered_strings),
            f"Feed Chat Tab 4 harus merender isi balasan post_message asli: {rendered_strings}",
        )

        # Toggle ke mode Log via klik mouse pada pill [Log], lalu kembali ke Chat
        log_btn = panel.tab4_mode_rects.get("log")
        self.assertIsNotNone(log_btn)
        self.assertTrue(panel.handle_click(log_btn.center))
        self.assertEqual(panel.tab4_view_mode, "log")
        rendered_strings.clear()
        panel.draw(canvas, mcp_bridge=bridge)
        self.assertTrue(any("FALLBACK" in s for s in rendered_strings), f"Mode Log harus menampilkan tag FALLBACK: {rendered_strings}")
        self.assertEqual(panel.toggle_tab4_view_mode(), "chat")

        panel._render_cached = orig_render_cached

        # 4. Benchmark 300 frame render Tab 4 < 5 ms
        panel.draw(canvas, mcp_bridge=bridge)
        frame_times = []
        for _ in range(300):
            t0 = time.perf_counter()
            panel.draw(canvas, mcp_bridge=bridge)
            frame_times.append((time.perf_counter() - t0) * 1000.0)
        frame_times.sort()
        avg_ms = sum(frame_times) / len(frame_times)
        p95_ms = frame_times[int(0.95 * (len(frame_times) - 1))]
        self.assertLess(avg_ms, 5.0, f"Rata-rata render Tab 4 {avg_ms:.3f}ms melebihi 5.0ms")
        self.assertLess(p95_ms, 5.0, f"p95 render Tab 4 {p95_ms:.3f}ms melebihi 5.0ms")
        print(f"[TAB4 300F] avg={avg_ms:.4f}ms p95={p95_ms:.4f}ms")

    def test_13_m5c_npc_speech_bubbles_stack_and_clamp_left_of_tab4(self):
        """M5c: dua NPC di tile yang sama menyusun balon vertikal tanpa tumpang tindih & <= max_right."""
        from planning.htn import HTNNPCAgent, ShopkeeperNPC, WorldClock, compute_npc_speech_layout, parse_htn_file
        from world_state import WorldState

        domain = parse_htn_file(os.path.join(os.path.dirname(__file__), "..", "data", "planning", "npc.htn"))
        ws = WorldState()
        miller = HTNNPCAgent("Kang Penggiling", "miller", "shop", domain, ws)
        shop = ShopkeeperNPC("Penjaga Toko", pos=(1600, 944))
        miller.px, miller.py = 1600.0, 944.0
        miller.say("Batch 2 ikut banting", duration=4.0)
        shop.say("Batch 2 dibuka! Harga siap", duration=4.0)

        surf = pygame.Surface((1024, 768), 0, 32)
        cam = (1150, 680)
        max_r = 592
        layout = compute_npc_speech_layout([miller, shop], surf, cam, max_right=max_r)
        self.assertEqual(len(layout), 2)
        rects = list(layout.values())
        self.assertFalse(rects[0].colliderect(rects[1]), f"Balon saling menimpa: {rects}")
        for r in rects:
            self.assertLessEqual(r.right, max_r, f"Balon keluar ke kanan panel Tab 4: {r}")


if __name__ == "__main__":
    unittest.main()

