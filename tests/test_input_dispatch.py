"""
tests/test_input_dispatch.py - Verifikasi dispatch event KEYDOWN nyata melalui Game.handle_event.

Menguji prioritas input, isolasi modal/Tab 4, varian Shift untuk alat dev & overlay lanjutan,
serta jalur battle dan GAME_OVER tanpa menyentuh berkas map/data asli.
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch
import pygame

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

import config
from asset_loader import AssetManager
from main import Game


def key_event(key, mod=0):
    """Bentuk event KEYDOWN pygame nyata dengan modifier eksplisit."""
    return pygame.event.Event(pygame.KEYDOWN, {"key": key, "mod": mod, "unicode": ""})


def text_event(txt: str) -> pygame.event.Event:
    """Bentuk event TEXTINPUT pygame nyata."""
    return pygame.event.Event(pygame.TEXTINPUT, {"text": txt})


class TestInputDispatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.screen = pygame.display.set_mode(config.WINDOW_SIZE)
        cls.assets = AssetManager()
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.orig_overrides = config.COLLISION_OVERRIDES_PATH
        cls.orig_backup = config.COLLISION_BACKUP_PATH
        cls.iso_overrides = os.path.join(cls.temp_dir.name, "collision_overrides.json")
        config.COLLISION_OVERRIDES_PATH = cls.iso_overrides
        config.COLLISION_BACKUP_PATH = os.path.join(cls.temp_dir.name, "collision_overrides.json.bak")
        cls.game = Game(cls.screen, cls.assets, seed=42, collision_override_path=cls.iso_overrides)

    @classmethod
    def tearDownClass(cls):
        config.COLLISION_OVERRIDES_PATH = cls.orig_overrides
        config.COLLISION_BACKUP_PATH = cls.orig_backup
        cls.temp_dir.cleanup()

    def setUp(self):
        g = self.game
        g.state = config.STATE_EXPLORATION
        g.game_over = None
        g.paused = False
        g.running = True
        g.selected_kind = "fire_trap"
        g.debug_map_collision = False
        g.debug_show_spawns = False
        for k in g.overlay.flags:
            g.overlay.flags[k] = False
        g._set_text_input_active(False)
        g._tab4_chat_text = ""
        g.collision_editor.mode = config.EDITOR_MODE_OFF
        g.collision_editor.dirty = False
        g.prep_ui.show_f4_modal = False
        g.inventory_ui.is_open = False
        g.shop_ui.is_open = False
        g.workshop_ui.is_open = False
        g.unified_panel.visible = False
        g.unified_panel.active_tab = 0
        g.battle_ui.show_ai_panel = False

    def test_01_f1_explore_toggles_path_and_combat_debug_not_editor(self):
        g = self.game
        g.handle_event(key_event(pygame.K_F1, 0))
        self.assertTrue(g.overlay.flags["path"], "F1 polos harus menyalakan overlay A* path")
        self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_OFF, "F1 polos tidak boleh membuka Collision Editor")
        self.assertTrue(g.debug_map_collision, "F1 polos harus mengizinkan combat/map debug overlay")

    def test_02_shift_f1_toggles_collision_editor_and_exits_edit_mode(self):
        g = self.game
        g.handle_event(key_event(pygame.K_F1, pygame.KMOD_SHIFT))
        self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_VIEW)
        self.assertFalse(g.overlay.flags["path"], "Shift+F1 tidak boleh menyalakan overlay path")

        g.handle_event(key_event(pygame.K_F1, pygame.KMOD_SHIFT))
        self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_EDIT)

        # Di mode EDIT, F1 polos ditelan & tidak keluar dari EDIT maupun menyalakan overlay path
        g.handle_event(key_event(pygame.K_F1, 0))
        self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_EDIT)
        self.assertFalse(g.overlay.flags["path"])

        # Keluar dari EDIT mode harus memakai Shift+F1
        g.handle_event(key_event(pygame.K_F1, pygame.KMOD_SHIFT))
        self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_OFF)

    def test_03_f2_and_shift_f2_separation(self):
        g = self.game
        g.handle_event(key_event(pygame.K_F2, 0))
        self.assertTrue(g.overlay.flags["csp"], "F2 polos harus toggle overlay CSP")
        self.assertFalse(g.debug_show_spawns, "F2 polos tidak boleh toggle spawns debug")

        g.handle_event(key_event(pygame.K_F2, pygame.KMOD_SHIFT))
        self.assertTrue(g.debug_show_spawns, "Shift+F2 harus toggle spawns debug")
        self.assertTrue(g.overlay.flags["csp"], "Shift+F2 tidak boleh mengubah overlay CSP")

    def test_04_f3_f4_explore_vs_battle(self):
        g = self.game
        g.handle_event(key_event(pygame.K_F3, 0))
        g.handle_event(key_event(pygame.K_F4, 0))
        self.assertTrue(g.overlay.flags["local"])
        self.assertTrue(g.overlay.flags["minimax"])
        self.assertFalse(g.battle_ui.show_ai_panel)
        self.assertFalse(g.prep_ui.show_f4_modal)

        g.overlay.flags["local"] = False
        g.overlay.flags["minimax"] = False
        g.start_battle()
        try:
            g.handle_event(key_event(pygame.K_F3, 0))
            self.assertTrue(g.battle_ui.show_ai_panel, "F3 di Battle harus toggle AI panel")
            self.assertFalse(g.overlay.flags["local"])

            g.handle_event(key_event(pygame.K_F4, 0))
            self.assertTrue(g.prep_ui.show_f4_modal, "F4 di Battle harus membuka modal F4")
            self.assertFalse(g.overlay.flags["minimax"])
        finally:
            g.battle = None
            g.state = config.STATE_EXPLORATION
            g.prep_ui.show_f4_modal = False

    def test_05_f5_save_f6_load_and_shift_variants(self):
        g = self.game
        with patch.object(g.world_state, "save_game", return_value=True) as mock_save, \
             patch.object(g.world_state, "load_game", return_value=False) as mock_load:
            g.handle_event(key_event(pygame.K_F5, 0))
            self.assertEqual(mock_save.call_count, 1, "F5 polos harus memanggil save_game")
            self.assertFalse(g.overlay.flags["plan"], "F5 polos tidak boleh ditelan DebugOverlay")

            g.handle_event(key_event(pygame.K_F6, 0))
            self.assertEqual(mock_load.call_count, 1, "F6 polos harus memanggil load_game")

            g.handle_event(key_event(pygame.K_F5, pygame.KMOD_SHIFT))
            self.assertTrue(g.overlay.flags["plan"], "Shift+F5 harus toggle overlay plan")
            self.assertEqual(mock_save.call_count, 1, "Shift+F5 tidak boleh memanggil save_game")

    def test_06_f7_f8_f12_and_shift_f12(self):
        g = self.game
        g.handle_event(key_event(pygame.K_F7, 0))
        self.assertTrue(g.unified_panel.visible)
        self.assertEqual(g.unified_panel.active_tab, 0)

        g.handle_event(key_event(pygame.K_F8, 0))
        self.assertTrue(g.unified_panel.visible)
        self.assertEqual(g.unified_panel.active_tab, 3)

        g.handle_event(key_event(pygame.K_F12, 0))
        self.assertTrue(g.unified_panel.visible, "F12 polos harus membuka Tab 4, bukan DebugOverlay")
        self.assertEqual(g.unified_panel.active_tab, 4)
        self.assertFalse(g.overlay.any_active(), "F12 polos tidak boleh menyalakan DebugOverlay.toggle_all")

        g.handle_event(key_event(pygame.K_F12, pygame.KMOD_SHIFT))
        self.assertTrue(all(g.overlay.flags.values()), "Shift+F12 harus memicu DebugOverlay.toggle_all")

    def test_07_tab4_keys_consume_and_r_does_not_reset_game(self):
        # 1. Tanpa --mcp-bridge: tombol 1 tidak melakukan apa pun, 2..5/R/C dikonsumsi & R tidak reset game
        g = self.game
        g.unified_panel.visible = True
        g.unified_panel.active_tab = 4
        with patch.object(g, "reset") as mock_reset:
            for k in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4, pygame.K_5, pygame.K_r, pygame.K_c, pygame.K_0):
                g.handle_event(key_event(k, 0))
            self.assertEqual(mock_reset.call_count, 0, "R di Tab 4 TIDAK boleh me-reset game")
            self.assertEqual(g.selected_kind, "fire_trap", "Tombol 1/2/3 Tab 4 tidak boleh bocor ke TOOL_KEYS")

        # 2. Dengan --mcp-bridge: 1 mulai kontrak (diabaikan jika RUNNING), 0 reset_all, 2..5/R/C dikonsumsi
        g_mcp = Game(self.screen, self.assets, seed=42, collision_override_path=self.iso_overrides, enable_mcp_bridge=True)
        g_mcp.unified_panel.visible = True
        g_mcp.unified_panel.active_tab = 4
        with patch.object(g_mcp, "reset") as mock_reset_2:
            g_mcp.handle_event(key_event(pygame.K_1, 0))
            self.assertEqual(g_mcp.contract.state, "RUNNING")
            # Tekan 1 saat RUNNING -> diabaikan + pesan "tekan 0 untuk reset"
            g_mcp.handle_event(key_event(pygame.K_1, 0))
            self.assertEqual(g_mcp._tab4_chat_feedback, "tekan 0 untuk reset")
            for k in (pygame.K_2, pygame.K_3, pygame.K_4, pygame.K_5, pygame.K_r, pygame.K_c):
                g_mcp.handle_event(key_event(k, 0))
            self.assertEqual(mock_reset_2.call_count, 0)
            self.assertEqual(g_mcp.selected_kind, "fire_trap")
            g_mcp.handle_event(key_event(pygame.K_0, 0))
            self.assertEqual(g_mcp.contract.state, "IDLE")

    def test_08_r_in_explore_resets_when_tab4_closed(self):
        g = self.game
        g.unified_panel.visible = False
        with patch.object(g, "reset") as mock_reset:
            g.handle_event(key_event(pygame.K_r, 0))
            self.assertEqual(mock_reset.call_count, 1, "R di Explore (Tab 4 tertutup) harus me-reset game")

    def test_09_fullscreen_works_over_all_modals(self):
        g = self.game
        with patch.object(g, "toggle_fullscreen") as mock_fs:
            # ShopUI terbuka
            g.shop_ui.is_open = True
            g.handle_event(key_event(pygame.K_F11, 0))
            g.handle_event(key_event(pygame.K_RETURN, pygame.KMOD_ALT))
            g.shop_ui.is_open = False

            # WorkshopUI terbuka
            g.workshop_ui.is_open = True
            g.handle_event(key_event(pygame.K_F11, 0))
            g.handle_event(key_event(pygame.K_RETURN, pygame.KMOD_ALT))
            g.workshop_ui.is_open = False

            # InventoryUI terbuka
            g.inventory_ui.is_open = True
            g.handle_event(key_event(pygame.K_F11, 0))
            g.handle_event(key_event(pygame.K_RETURN, pygame.KMOD_ALT))
            g.inventory_ui.is_open = False

            # PrepUI terbuka
            g.state = config.STATE_BATTLE_PREP
            g.handle_event(key_event(pygame.K_F11, 0))
            g.handle_event(key_event(pygame.K_RETURN, pygame.KMOD_ALT))
            g.state = config.STATE_EXPLORATION

            self.assertEqual(mock_fs.call_count, 8, "F11 dan Alt+Enter harus bekerja walau modal terbuka")

    def test_10_game_over_space_return_r_respawn_and_restart(self):
        g = self.game
        for k in (pygame.K_SPACE, pygame.K_RETURN, pygame.K_r):
            g.state = config.STATE_GAME_OVER
            g.game_over = "OVERSEER"
            with patch.object(g, "respawn_at_village") as mock_respawn:
                g.handle_event(key_event(k, 0))
                self.assertEqual(mock_respawn.call_count, 1, f"Tombol {pygame.key.name(k)} pada GAME_OVER OVERSEER harus respawn")

            g.state = config.STATE_GAME_OVER
            g.game_over = "PLAYER"
            with patch.object(g, "reset") as mock_reset:
                g.handle_event(key_event(k, 0))
                self.assertEqual(mock_reset.call_count, 1, f"Tombol {pygame.key.name(k)} pada GAME_OVER lain harus restart")

    def test_11_modals_block_f_keys_and_r_from_leaking(self):
        g = self.game
        modals = ("shop", "workshop", "inventory", "prep")
        for m in modals:
            self.setUp()
            if m == "shop":
                g.shop_ui.is_open = True
            elif m == "workshop":
                g.workshop_ui.is_open = True
            elif m == "inventory":
                g.inventory_ui.is_open = True
            elif m == "prep":
                g.state = config.STATE_BATTLE_PREP

            with patch.object(g, "reset") as mock_reset, \
                 patch.object(g.world_state, "save_game", return_value=True) as mock_save:
                for k in (pygame.K_F1, pygame.K_F2, pygame.K_F5, pygame.K_F7, pygame.K_F8, pygame.K_F12, pygame.K_r):
                    g.handle_event(key_event(k, 0))
                self.assertFalse(g.overlay.any_active(), f"Modal {m} membocorkan F-key ke DebugOverlay")
                self.assertFalse(g.unified_panel.visible, f"Modal {m} membocorkan F7/F8/F12 ke UnifiedPlannerPanel")
                self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_OFF, f"Modal {m} membocorkan F1 ke editor")
                self.assertEqual(mock_save.call_count, 0, f"Modal {m} membocorkan F5 ke save_game")
                self.assertEqual(mock_reset.call_count, 0, f"Modal {m} membocorkan R ke reset")

    def test_12_logical_mouse_clicks_on_tabs_and_shop(self):
        g = self.game
        g.unified_panel.toggle(tab=0)
        rx, ry = g.unified_panel.rect.x, g.unified_panel.rect.y
        g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (rx + 230, ry + 40), "button": 1}))
        self.assertEqual(g.unified_panel.active_tab, 3)
        g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": (rx + 330, ry + 40), "button": 1}))
        self.assertEqual(g.unified_panel.active_tab, 4)

        g.shop_ui.is_open = True
        g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": g.shop_ui.tab_sell_rect.center, "button": 1}))
        self.assertEqual(g.shop_ui.active_tab, "SELL")
        g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, {"pos": g.shop_ui.tab_buy_rect.center, "button": 1}))
        self.assertEqual(g.shop_ui.active_tab, "BUY")

    def test_13_panel_and_right_debug_overlays_mutually_exclusive(self):
        g = self.game
        # Nyalakan CSP & Minimax dulu -> buka Tab 4 (F12) -> keduanya harus mati agar tidak menumpuk
        g.handle_event(key_event(pygame.K_F2, 0))
        g.handle_event(key_event(pygame.K_F4, 0))
        self.assertTrue(g.overlay.flags["csp"])
        self.assertTrue(g.overlay.flags["minimax"])

        g.handle_event(key_event(pygame.K_F12, 0))
        self.assertTrue(g.unified_panel.visible)
        self.assertFalse(g.overlay.flags["csp"])
        self.assertFalse(g.overlay.flags["minimax"])

        # Sebaliknya, menyalakan F2/F4 atau Shift+F12 harus menutup unified_panel
        g.handle_event(key_event(pygame.K_F2, 0))
        self.assertFalse(g.unified_panel.visible)
        self.assertTrue(g.overlay.flags["csp"])

    def test_14_tab4_key1_never_triggers_cast_buff(self):
        g = Game(self.screen, self.assets, seed=42, collision_override_path=self.iso_overrides, enable_mcp_bridge=True)
        g.unified_panel.visible = True
        g.unified_panel.active_tab = 4
        mana_before = g.hero.mana
        buff_before = g.hero.buff_turns
        g.handle_event(key_event(pygame.K_1, 0))
        self.assertEqual(g.hero.mana, mana_before)
        self.assertEqual(g.hero.buff_turns, buff_before)
        self.assertEqual(g.contract.state, "RUNNING")

    def test_15_tab4_unused_keys_consumed_and_do_not_leak(self):
        g = self.game
        g.reset(42)
        g.unified_panel.visible = True
        g.unified_panel.active_tab = 4
        with patch.object(g, "reset") as mock_reset:
            for k in (pygame.K_2, pygame.K_3, pygame.K_4, pygame.K_5, pygame.K_r, pygame.K_c):
                g.handle_event(key_event(k, 0))
            self.assertEqual(mock_reset.call_count, 0)
            self.assertEqual(g.selected_kind, "fire_trap")

    def test_16_manual_mode_120_frames_never_casts_buff(self):
        g = self.game
        g.reset(42)
        self.assertEqual(g.control_mode, config.CONTROL_MANUAL)
        self.assertEqual(g.planner_mode, "OFF")
        mana0 = g.hero.mana
        buff0 = g.hero.buff_turns
        for _ in range(120):
            g.update(0.1)
        self.assertEqual(g.hero.mana, mana0, "Mode MANUAL 120 frame tidak boleh memicu auto CAST_BUFF")
        self.assertEqual(g.hero.buff_turns, buff0)

        # Even ADVISOR mode must NOT auto-consume mana
        g.handle_event(key_event(pygame.K_F9, 0))
        self.assertEqual(g.planner_mode, "ADVISOR")
        for _ in range(30):
            g.update(0.1)
        self.assertEqual(g.hero.mana, mana0)
        self.assertEqual(g.hero.buff_turns, buff0)

        # Toggle F9 lagi -> mode AUTO dengan active_action == CAST_BUFF TETAP meng-cast buff!
        g.handle_event(key_event(pygame.K_F9, 0))
        self.assertEqual(g.planner_mode, "AUTO")
        active = g.plan_monitor.active_action()
        self.assertIsNotNone(active)
        if active.name == "CAST_BUFF":
            for _ in range(15):
                g.update(0.1)
            self.assertEqual(g.hero.mana, mana0 - 1, "Mode AUTO harus tetap meng-cast CAST_BUFF")
            self.assertGreater(g.hero.buff_turns, 0)

    def test_17_m5_tab4_chat_typing_mode_and_guards(self):
        g = Game(self.screen, self.assets, seed=42, collision_override_path=self.iso_overrides, enable_mcp_bridge=True)
        g.state = config.STATE_EXPLORATION
        g.unified_panel.visible = True
        g.unified_panel.active_tab = 4

        # 1. Enter dengan modal terbuka tidak masuk mode ketik
        g.shop_ui.is_open = True
        g.handle_event(key_event(pygame.K_RETURN, 0))
        self.assertFalse(g.text_input_active)
        g.shop_ui.is_open = False

        # 2. Enter pada GAME_OVER tetap respawn, tidak masuk mode ketik
        g.state = config.STATE_GAME_OVER
        g.game_over = "OVERSEER"
        with patch.object(g, "respawn_at_village") as mock_respawn:
            g.handle_event(key_event(pygame.K_RETURN, 0))
            self.assertEqual(mock_respawn.call_count, 1)
            self.assertFalse(g.text_input_active)
        g.state = config.STATE_EXPLORATION
        g.game_over = None

        # 3. Enter masuk mode ketik -> ketik "wasd 1 0" tidak menggerakkan Hero & tidak start contract
        start_px, start_py = g.hero.px, g.hero.py
        g.handle_event(key_event(pygame.K_RETURN, 0))
        self.assertTrue(g.text_input_active)
        for ch, k in (("w", pygame.K_w), ("a", pygame.K_a), ("s", pygame.K_s), ("d", pygame.K_d), (" ", pygame.K_SPACE), ("1", pygame.K_1), (" ", pygame.K_SPACE), ("0", pygame.K_0)):
            g.handle_event(key_event(k, 0))
            g.handle_event(text_event(ch))
        g.update(0.1)
        self.assertEqual((g.hero.px, g.hero.py), (start_px, start_py))
        self.assertEqual(g.contract.state, "IDLE")

        # 4. F11 tetap bekerja saat mengetik
        with patch.object(g, "toggle_fullscreen") as mock_fs:
            g.handle_event(key_event(pygame.K_F11, 0))
            self.assertEqual(mock_fs.call_count, 1)
            self.assertTrue(g.text_input_active)

        # 5. Esc membatalkan mode ketik dan text_input_active tidak bocor
        g.handle_event(key_event(pygame.K_ESCAPE, 0))
        self.assertFalse(g.text_input_active)
        self.assertEqual(len(g.keys_held), 0)

        # 6. F12 menutup panel dan membatalkan mode ketik
        g.handle_event(key_event(pygame.K_RETURN, 0))
        self.assertTrue(g.text_input_active)
        g.handle_event(key_event(pygame.K_F12, 0))
        self.assertFalse(g.text_input_active)
        self.assertFalse(g.unified_panel.visible)

        # 7. Buka Tab 4 -> 1 mulai kontrak -> Enter ketik "@tani panen lobak" -> Enter kirim ke board PEMAIN
        g.handle_event(key_event(pygame.K_F12, 0))
        g.handle_event(key_event(pygame.K_1, 0))
        self.assertEqual(g.contract.state, "RUNNING")
        g.handle_event(key_event(pygame.K_RETURN, 0))
        g._tab4_chat_text = ""  # bersihkan sisa draf tes sebelumnya
        g.handle_event(text_event("@tani panen lobak"))
        g.handle_event(key_event(pygame.K_RETURN, 0))
        self.assertFalse(g.text_input_active)
        pemain_msgs = [m for m in g.contract.board.messages if m.sender == "PEMAIN"]
        self.assertTrue(any(m.content == "panen lobak" and m.recipient == "Pak Tani" for m in pemain_msgs))

    def test_18_m6_pixel_scale_defaults_linear_and_respects_override(self):
        from main import create_display
        old = os.environ.get("SDL_RENDER_SCALE_QUALITY")
        try:
            os.environ.pop("SDL_RENDER_SCALE_QUALITY", None)
            with patch("pygame.display.set_mode", return_value=self.screen):
                create_display()
                self.assertEqual(os.environ.get("SDL_RENDER_SCALE_QUALITY"), "linear")

                # Explicit CLI override --pixel-scale nearest mengalahkan default/env
                create_display(pixel_scale="nearest")
                self.assertEqual(os.environ.get("SDL_RENDER_SCALE_QUALITY"), "nearest")

                # Env override dipertahankan jika --pixel-scale tidak diberikan
                os.environ["SDL_RENDER_SCALE_QUALITY"] = "best"
                create_display(pixel_scale=None)
                self.assertEqual(os.environ.get("SDL_RENDER_SCALE_QUALITY"), "best")
        finally:
            if old is None:
                os.environ.pop("SDL_RENDER_SCALE_QUALITY", None)
            else:
                os.environ["SDL_RENDER_SCALE_QUALITY"] = old

    def test_19_m_key_toggles_map_collision_editor(self):
        g = self.game
        self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_OFF)
        g.handle_event(key_event(pygame.K_m, 0))
        self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_VIEW)
        g.handle_event(key_event(pygame.K_m, 0))
        self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_EDIT)
        g.handle_event(key_event(pygame.K_m, 0))
        self.assertEqual(g.collision_editor.mode, config.EDITOR_MODE_OFF)


if __name__ == "__main__":
    unittest.main()
