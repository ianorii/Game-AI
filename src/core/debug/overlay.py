"""
src/core/debug/overlay.py - Orkestrator Debug Overlay (F1..F4, Shift+F5, Shift+F12, [V]).
"""

import time
from typing import Dict, List, Optional, Tuple

import pygame

import config
from core.debug.cards import (
    ACCENT_AMBER,
    CHIP_AMBER_BG,
    draw_chip,
    draw_tooltip,
    get_debug_fonts,
    render_cached_text,
    set_active_text_fn,
)
from core.debug.layout import (
    CONTROL_BAR_RECT,
    PLANNER_PANEL_RECT,
    SAFE_AREA,
    LayoutAllocation,
    allocate_debug_layout,
)
from core.debug.panels import csp as csp_panel
from core.debug.panels import local_search as ls_panel
from core.debug.panels import minimax as mm_panel
from core.debug.panels import pathfinding as pf_panel
from core.debug.panels import planning as plan_panel
from ui.theme import BORDER_SLATE, TEXT_PRIMARY


class DebugOverlay:
    """Manager toggle overlay debug + orkestrator slot allocator & panel cards."""

    KEYS = {
        pygame.K_F1: "path",
        pygame.K_F2: "csp",
        pygame.K_F3: "local",
        pygame.K_F4: "minimax",
    }

    def __init__(self):
        self.flags = {name: False for name in config.OVERLAY_LABELS}
        self.path_level: str = "L1"
        self.last_toggled: Optional[str] = None
        self.all_mode: bool = False

        self._path_state = pf_panel.PathfindingPanelState()
        self._csp_state = csp_panel.CSPPanelState()
        self._local_state = ls_panel.LocalSearchPanelState()
        self._mm_state = mm_panel.MinimaxPanelState()

        # Histeresis tinggi log pesan agar dock kiri tidak melompat saat pesan memudar
        self._msg_hold_bottom: int = 0
        self._msg_hold_until: float = 0.0
        self.last_allocation: Optional[LayoutAllocation] = None
        self._active_rects: List[pygame.Rect] = []
        self._font = None
        self._font_small = None
        self._font_mono = None
        self._font_big = None

    def _ensure_fonts(self):
        if self._font is None:
            fmap = get_debug_fonts()
            self._font = fmap["title"]
            self._font_small = fmap["label"]
            self._font_mono = fmap["mono"]
            self._font_big = fmap["header"]

    def text(self, surface, msg, pos, color=TEXT_PRIMARY, font=None, max_w=None):
        self._ensure_fonts()
        f = font or self._font
        surf = render_cached_text(str(msg), color, f, max_w=max_w)
        surface.blit(surf, pos)
        return surf.get_rect(topleft=pos)

    def cycle_path_level(self) -> str:
        levels = pf_panel.PATH_LEVELS
        idx = levels.index(self.path_level) if self.path_level in levels else 0
        self.path_level = levels[(idx + 1) % len(levels)]
        self._path_state.invalidate()
        return self.path_level

    def handle_key(self, key: int, mod: int = 0) -> bool:
        """Proses F1..F4 / Shift+F5 / Shift+F12. True bila tombol terkonsumsi."""
        shift = bool(mod & pygame.KMOD_SHIFT)
        if not shift and key in self.KEYS:
            name = self.KEYS[key]
            self.flags[name] = not self.flags[name]
            self.all_mode = False
            if self.flags[name]:
                self.last_toggled = name
            return True
        if shift and key == pygame.K_F5:
            self.flags["plan"] = not self.flags["plan"]
            self.all_mode = False
            if self.flags["plan"]:
                self.last_toggled = "plan"
            return True
        if shift and key == pygame.K_F12:
            self.toggle_all()
            return True
        return False

    def toggle_all(self):
        if all(self.flags.values()):
            for k in self.flags:
                self.flags[k] = False
            self.all_mode = False
        else:
            for k in self.flags:
                self.flags[k] = True
            self.all_mode = True

    def any_active(self) -> bool:
        return any(self.flags.values())

    def handle_click(self, pos: Tuple[int, int], game, button: int = 1) -> bool:
        """Tangani klik hanya pada chip kontrol ([V]/[T]); klik area peta tetap tembus agar bisa berjalan."""
        if not self.any_active() or button != 1:
            return False
        if self.flags.get("path") and self._path_state.level_chip_rect and self._path_state.level_chip_rect.collidepoint(pos):
            lvl = self.cycle_path_level()
            if hasattr(game, "log"):
                game.log(f"[V] Pathfinding Detail Level: {lvl}", config.CYAN)
            return True
        if self.flags.get("csp") and self._csp_state.build_chip_rect and self._csp_state.build_chip_rect.collidepoint(pos):
            if hasattr(game, "toggle_build_mode"):
                game.toggle_build_mode()
            else:
                game.build_mode = not bool(getattr(game, "build_mode", False))
            return True
        return False

    def _compute_message_rect(self, game) -> Optional[pygame.Rect]:
        """Hitung zona log pesan kiri-atas secara deterministik + histeresis 0.5 detik."""
        editor = getattr(game, "collision_editor", None)
        editor_active = editor is not None and getattr(editor, "mode", None) != config.EDITOR_MODE_OFF
        f1_active = bool(getattr(game, "debug_map_collision", False) or self.flags.get("path", False))
        if editor_active or f1_active:
            return None

        recent = []
        for item in list(getattr(game, "messages", ()))[-3:]:
            age = item[2] if (isinstance(item, (list, tuple)) and len(item) >= 3 and isinstance(item[2], (int, float))) else 0.0
            if age < 5.0:
                recent.append(item)

        now_t = time.monotonic()
        if recent:
            y0 = config.OVERLAY_CONTROL_RECT[1] + config.OVERLAY_CONTROL_RECT[3] + 4
            h = len(recent) * 19 + 8
            bottom = y0 + h
            self._msg_hold_bottom = max(bottom, self._msg_hold_bottom if now_t < self._msg_hold_until else bottom)
            self._msg_hold_until = now_t + 0.50
            return pygame.Rect(4, y0, 316, max(h, self._msg_hold_bottom - y0))

        if now_t < self._msg_hold_until and self._msg_hold_bottom > config.OVERLAY_CONTROL_RECT[1] + config.OVERLAY_CONTROL_RECT[3] + 4:
            y0 = config.OVERLAY_CONTROL_RECT[1] + config.OVERLAY_CONTROL_RECT[3] + 4
            return pygame.Rect(4, y0, 316, self._msg_hold_bottom - y0)

        self._msg_hold_bottom = 0
        return None

    def _build_requests(self, game):
        reqs = []
        if self.flags.get("path"):
            mc = getattr(game, "move_controller", None)
            has_order = bool(mc and getattr(mc, "order", None) and mc.order.active)
            reqs.append(pf_panel.build_request(len(getattr(game, "monsters", ())), has_order))
        if self.flags.get("csp"):
            rep = getattr(game, "csp_report", None)
            reqs.append(csp_panel.build_request(len(getattr(rep, "violations", ()))))
        if self.flags.get("local"):
            reqs.append(ls_panel.build_request())
        if self.flags.get("minimax"):
            reqs.append(mm_panel.build_request())
        if self.flags.get("plan"):
            mon = getattr(game, "plan_monitor", None)
            steps = mon.step_states() if mon is not None else []
            has_fail = (mon.last_failure != "-") if mon is not None else False
            reqs.append(plan_panel.build_request(len(steps), has_fail))
        return reqs

    def draw(self, surface: pygame.Surface, game):
        self._ensure_fonts()
        self._active_rects = []
        if not self.any_active():
            self.last_allocation = None
            return

        fmap = get_debug_fonts()
        mouse_pos = pygame.mouse.get_pos()
        set_active_text_fn(self.text)
        try:
            self._draw_impl(surface, game, mouse_pos, fmap)
        finally:
            set_active_text_fn(None)

    def _draw_impl(self, surface: pygame.Surface, game, mouse_pos: Tuple[int, int], fmap):
        if getattr(game, "state", "") == config.STATE_BATTLE:
            self._draw_battle_stack(surface, game, mouse_pos, fmap)
            return

        # ---- 1. World Layers (gambar di bawah kartu) ----
        world_tooltips = []
        if self.flags.get("path"):
            tip = pf_panel.draw_world(surface, game, self._path_state, path_level=self.path_level, mouse_pos=mouse_pos)
            if tip is not None:
                world_tooltips.append(tip)
        if self.flags.get("csp"):
            tip = csp_panel.draw_world(surface, game, mouse_pos=mouse_pos)
            if tip is not None:
                world_tooltips.append(tip)
        if self.flags.get("minimax"):
            mm_panel.draw_world(surface, game, self._mm_state)

        # ---- 2. Alokasi Slot Deterministik ----
        panel = getattr(game, "unified_panel", None)
        planner_open = bool(panel and getattr(panel, "visible", False))
        forbidden: List[pygame.Rect] = [CONTROL_BAR_RECT]
        msg_rect = self._compute_message_rect(game)
        if msg_rect is not None:
            forbidden.append(msg_rect)
        if planner_open and panel is not None and getattr(panel, "rect", None) is not None:
            forbidden.append(panel.rect)

        reqs = self._build_requests(game)
        alloc = allocate_debug_layout(
            reqs,
            safe_area=SAFE_AREA,
            forbidden_rects=forbidden,
            planner_open=planner_open,
            all_mode=self.all_mode,
            last_toggled=self.last_toggled,
        )
        self.last_allocation = alloc

        card_rects: List[pygame.Rect] = [r for r, _ in alloc.slots.values()]
        if planner_open:
            card_rects.append(PLANNER_PANEL_RECT)
        self._active_rects = [r for r, _ in alloc.slots.values()]

        # ---- 3. Render Kartu Ter-alokasi ----
        card_tooltips = []
        if "path" in alloc.slots:
            r, mode = alloc.slots["path"]
            pf_panel.draw_card_panel(surface, r, mode, game, self._path_state, path_level=self.path_level, fonts=fmap)
        else:
            self._path_state.level_chip_rect = None

        if "csp" in alloc.slots:
            r, mode = alloc.slots["csp"]
            csp_panel.draw_card_panel(surface, r, mode, game, self._csp_state, fonts=fmap)
        else:
            self._csp_state.build_chip_rect = None

        if "local" in alloc.slots:
            r, mode = alloc.slots["local"]
            ls_panel.draw_card_panel(surface, r, mode, game, self._local_state, fonts=fmap)

        if "minimax" in alloc.slots:
            r, mode = alloc.slots["minimax"]
            tip = mm_panel.draw_card_panel(surface, r, mode, game, self._mm_state, mouse_pos=mouse_pos, fonts=fmap)
            if tip is not None:
                card_tooltips.append(tip)

        if "plan" in alloc.slots:
            r, mode = alloc.slots["plan"]
            plan_panel.draw_card_panel(surface, r, mode, game, fonts=fmap)

        # ---- 4. Badge +N hidden bila ada kartu tak muat ----
        if alloc.hidden_ids and alloc.badge_rect is not None:
            br = alloc.badge_rect
            draw_chip(
                surface,
                (br.x, br.y),
                f"+{len(alloc.hidden_ids)} hidden",
                fg=ACCENT_AMBER,
                bg=CHIP_AMBER_BG,
                border=ACCENT_AMBER,
                font=fmap["badge"],
                pad_x=7,
                height=20,
            )

        # ---- 5. Tooltip Layer Terakhir (hindari tabrakan & supres world-tip di atas kartu/HUD) ----
        active_tips = list(card_tooltips)
        if not any(r is not None and r.collidepoint(mouse_pos) for r in card_rects + forbidden):
            active_tips = world_tooltips + active_tips
        if active_tips:
            t_pos, t_title, t_lines = active_tips[-1]
            draw_tooltip(surface, t_pos, t_lines, title=t_title, avoid_rects=card_rects + forbidden, fonts=fmap)

    def _draw_battle_stack(
        self,
        surface: pygame.Surface,
        game,
        mouse_pos: Tuple[int, int],
        fmap: Dict[str, pygame.font.Font],
    ):
        """
        Render kartu debug di Battle Mode pada zona aman tengah arena (x=344..644, y=74..432)
        sehingga 100% bebas tumpang tindih dengan Bar HP Hero/Boss & ikon, Sprite, Turn Pill, & Menu/Log.
        """
        active_order = [cid for cid in ("minimax", "local", "plan") if self.flags.get(cid)]
        if not active_order:
            return
        safe_x, safe_y, safe_w = 344, 74, 300
        safe_bottom = 432
        y = safe_y
        gap = 6
        card_rects: List[pygame.Rect] = []
        tip = None

        reserved_bottom = 0
        if "local" in active_order and "minimax" in active_order:
            reserved_bottom += 70
        if "plan" in active_order and "minimax" in active_order:
            reserved_bottom += 70

        for cid in active_order:
            avail = safe_bottom - y
            if avail < 64:
                break
            if cid == "minimax":
                h = max(170, min(312, avail - reserved_bottom))
                r = pygame.Rect(safe_x, y, safe_w, h)
                mode = "compact" if h < 120 else "full"
                tip = mm_panel.draw_card_panel(surface, r, mode, game, self._mm_state, mouse_pos=mouse_pos, fonts=fmap)
            elif cid == "local":
                h = min(228 if avail >= 228 else 64, avail)
                r = pygame.Rect(safe_x, y, safe_w, h)
                mode = "compact" if h < 130 else "full"
                ls_panel.draw_card_panel(surface, r, mode, game, self._local_state, fonts=fmap)
            else:
                h = min(140 if avail >= 140 else 62, avail)
                r = pygame.Rect(safe_x, y, safe_w, h)
                mode = "compact" if h < 95 else "full"
                plan_panel.draw_card_panel(surface, r, mode, game, fonts=fmap)
            card_rects.append(r)
            y = r.bottom + gap

        self._active_rects = card_rects
        if tip is not None:
            draw_tooltip(surface, tip[0], tip[2], title=tip[1], avoid_rects=card_rects, fonts=fmap)

    # ---- Helper kompatibilitas bila dipanggil langsung ----
    def draw_pathfinding(self, surface, game):
        pf_panel.draw_world(surface, game, self._path_state, path_level=self.path_level)
        pf_panel.draw_card_panel(surface, pygame.Rect(*config.OVERLAY_PATH_RECT), "compact", game, self._path_state, path_level=self.path_level)

    def draw_csp(self, surface, game):
        csp_panel.draw_world(surface, game)
        csp_panel.draw_card_panel(surface, pygame.Rect(config.OVERLAY_CSP_X, config.OVERLAY_CSP_Y, 312, 232), "full", game, self._csp_state)

    def draw_local_search(self, surface, game):
        ls_panel.draw_card_panel(surface, pygame.Rect(config.OVERLAY_PLAN_X, 42, 312, 248), "full", game, self._local_state)

    def draw_minimax(self, surface, game):
        mm_panel.draw_world(surface, game, self._mm_state)
        mm_panel.draw_card_panel(surface, pygame.Rect(*config.OVERLAY_MINIMAX_RECT), "full", game, self._mm_state)

    def draw_planning(self, surface, game):
        plan_panel.draw_card_panel(surface, pygame.Rect(config.OVERLAY_PLAN_X, 300, 312, 160), "full", game)

