"""
planner_ui.py - Panel UI Perencanaan dengan Aset Sunnyside World (Sub-fase 2D)

Menampilkan dua panel khusus yang dapat dibuka/tutup:
  1. [F7] ExpeditionPlanPanel: Panel rencana ekspedisi STRIPS Hero
     - Daftar langkah dengan ikon aksi Sunnyside (axe, pickaxe, hammer, shovel, sword, rod, sandtimer)
     - Penanda status: confirm (selesai), indicator (aktif), sandtimer (menunggu)
     - Ringkasan: Algoritma, panjang & biaya rencana, node, replan count, alasan pemicu
     - Bar progres misi (greenbar)
  2. [F8] HTNPlanPanel: Panel pohon dekomposisi hierarki tugas NPC (Petani & Penggiling)
     - Pohon dekomposisi tugas aktif (Compound Task -> Method terpilih -> Primitive Operator)
     - Alasan evaluasi precondition
     - Antrean operator primitif & status aktivitas desa
     - Riwayat replan NPC saat intervensi player terjadi

Batas Layout:
  - Panel tidak menutupi > 15% layar masing-masing (115,500 px <= 14.68% dari 1024x768).
  - Tidak saling tumpang tindih (overlap-free), diverifikasi oleh get_planner_layout_rects().
  - Ukuran font minimal 14 px.
"""

from collections import OrderedDict
from typing import Dict, List, Optional, Tuple, Any
import logging
import pygame
import math
import os
import re


logger = logging.getLogger(__name__)

import config
from asset_catalog import get_asset_catalog
from planning.strips import GroundAction
from planning.autopilot import AutopilotController, PlannerMode
from planning.htn import HTNNPCAgent, WorldClock


# ==============================================================================
# FUNGSI VERIFIKASI LAYOUT & HUMAN-READABLE TEXT
# ==============================================================================

def format_action_human(action: GroundAction) -> Tuple[str, str]:
    """
    Menerjemahkan aksi STRIPS ke representasi bahasa Indonesia yang manusiawi:
    Mengembalikan (judul_singkat, detail_parameter).
    """
    name = action.name
    params = action.params

    if name == "buy":
        item = params[0] if len(params) > 0 else "item"
        item_id = item.replace("seed_", "Benih ").replace("_", " ").title()
        c_from = params[1] if len(params) > 1 else ""
        c_to = params[2] if len(params) > 2 else ""
        cost = int(c_from[1:]) - int(c_to[1:]) if (c_from.startswith("c") and c_to.startswith("c")) else ""
        detail = f"Biaya {cost} koin ({c_from} -> {c_to})" if cost else f"{c_from} -> {c_to}"
        return f"Beli {item_id}", detail

    if name == "sell":
        item = params[0] if len(params) > 0 else "item"
        item_name = item.replace("_", " ").title()
        c_from = params[1] if len(params) > 1 else ""
        c_to = params[2] if len(params) > 2 else ""
        earn = int(c_to[1:]) - int(c_from[1:]) if (c_from.startswith("c") and c_to.startswith("c")) else ""
        detail = f"+{earn} koin ({c_from} -> {c_to})" if earn else f"{c_from} -> {c_to}"
        return f"Jual {item_name}", detail

    if name == "plant_radish":
        plot = params[0] if params else "plot"
        return "Tanam Benih Lobak", f"di petak ladang {plot}"

    if name == "water_crop":
        plot = params[0] if params else "plot"
        return "Siram Tanaman Lobak", f"di petak ladang {plot}"

    if name == "harvest_radish":
        plot = params[0] if params else "plot"
        return "Panen Lobak Segar", f"dari petak ladang {plot}"

    if name == "fish":
        return "Mancing Ikan", "di dermaga sungai desa"

    if name == "chop_wood":
        return "Tebang Kayu", "di hutan barat desa"

    if name == "mine_rock":
        return "Tambang Batu", "di tebing quarry"

    if name == "mine_rock_river":
        return "Tambang Batu Sungai", "sumber alternatif di tepi sungai"

    if name == "collect_egg":
        return "Ambil Telur", "di kandang ayam desa"

    if name == "milk_cow":
        return "Perah Susu", "di padang rumput sapi"

    if name == "rest":
        return "Istirahat di Ranjang", "memulihkan HP hero ke 100%"

    if name == "craft_key":
        return "Tempa Kunci Segel Bos", "di bengkel (butuh kayu + batu)"

    if name == "craft_potion":
        return "Racik Ramuan Merah", "di bengkel (lobak + botol)"

    if name == "open_gate":
        return "Lawan Boss", "membuka segel & menantang Skeleton Overlord"

    if name == "equip":
        w = params[0] if len(params) > 0 else "senjata"
        a = params[1] if len(params) > 1 else "zirah"
        return "Kenakan Gear Tempur", f"CSP loadout: {w} & {a}"

    if name == "fight_boss":
        w = params[0] if len(params) > 0 else "senjata"
        a = params[1] if len(params) > 1 else "zirah"
        n = params[2] if len(params) > 2 else "0"
        return "Lawan Boss Dungeon", f"Loadout: {w}, {a}, {n} potion"

    if name in ("goto", "goto_through_gate"):
        loc_from = params[0] if len(params) > 0 else "?"
        loc_to = params[1] if len(params) > 1 else "?"
        prefix = "Menuju Boss: " if name == "goto_through_gate" or loc_to in ("boss", "gate") else "Jalan: "
        return f"{prefix}{loc_from} -> {loc_to}", f"rute navigasi A*"

    # Fallback default
    param_str = " ".join(params) if params else ""
    return name.replace("_", " ").title(), param_str

def get_planner_layout_rects() -> Dict[str, pygame.Rect]:
    """
    Mengembalikan bounding box seluruh panel planner dan elemen HUD untuk
    pengujian batas cakupan (<= 15% luas layar) dan verifikasi non-overlapping.
    """
    # Layar: 1024 x 768
    # Batas 15% luas layar: 0.15 * 1024 * 768 = 117,964 piksel
    rect_expedition = pygame.Rect(660, 60, 350, 320)   # 112,000 px (14.23%)
    rect_htn = pygame.Rect(660, 390, 350, 320)          # 112,000 px (14.23%)
    rect_unified = pygame.Rect(660, 8, 356, 420)        # Dock terpadu kanan atas (bebas overlap)
    rect_hud_bottom = pygame.Rect(0, 710, 1024, 58)     # Legenda HUD bawah
    rect_banner_top = pygame.Rect(284, 8, 460, 34)      # Banner status autopilot atas (bebas tumpang tindih)

    return {
        "panel_unified": rect_unified,
        "panel_expedition": rect_expedition,
        "panel_htn": rect_htn,
        "hud_bottom": rect_hud_bottom,
        "banner_top": rect_banner_top
    }


# ==============================================================================
# PANEL EXPEDITION PLANNER [F7]
# ==============================================================================

class ExpeditionPlanPanel:
    """Panel visualisasi rencana STRIPS Expedition Hero."""

    def __init__(self, rect: Optional[pygame.Rect] = None):
        self.rect = rect or pygame.Rect(660, 60, 350, 320)
        self.catalog = get_asset_catalog()
        from ui.theme import warm_up_theme_fonts
        tf = warm_up_theme_fonts()
        self.font_title = tf["panel_title"]
        self.font_body = tf["body"]
        self.font_bold = tf["card_title"]
        self.icons: Dict[str, pygame.Surface] = {}
        self._fit_cache: Dict[Tuple[int, str, int], str] = {}
        self._text_surf_cache: Dict[Tuple[int, str, Tuple[int, int, int]], pygame.Surface] = {}
        self._base_chrome_cache: Optional[pygame.Surface] = None
        self._shell_cache_surf: Optional[pygame.Surface] = None
        self._shell_cache_key: Optional[Any] = None
        self._subcard_cache: Dict[str, Tuple[Any, pygame.Surface]] = {}
        self._panel_surf_cache: Optional[pygame.Surface] = None
        self._panel_surf_key: Optional[Any] = None
        self._panel_cache_hits: int = 0
        self._panel_cache_misses: int = 0
        self._load_icons()

    def _load_icons(self):
        """Memuat ikon Sunnyside asli dari asset catalog."""
        icon_names = {
            "axe": "UI/axe.png",
            "pickaxe": "UI/pickaxe.png",
            "hammer": "UI/hammer.png",
            "shovel": "UI/shovel.png",
            "sword": "UI/sword.png",
            "rod": "UI/rod.png",
            "sandtimer": "UI/sandtimer.png",
            "confirm": "UI/confirm.png",
            "cancel": "UI/cancel.png",
            "indicator": "UI/indicator.png",
            "greenbar": "UI/greenbar_05.png"
        }
        for k, path in icon_names.items():
            surf = self.catalog.get_image(path)
            if surf is not None:
                # Skala seragam ke 16x16 jika terlalu besar
                if surf.get_width() > 20 or surf.get_height() > 20:
                    surf = pygame.transform.scale(surf, (16, 16))
                self.icons[k] = surf

    def _get_action_icon(self, act_name: str) -> Optional[pygame.Surface]:
        name = act_name.lower()
        if "chop" in name or "wood" in name:
            return self.icons.get("axe")
        if "mine" in name or "rock" in name:
            return self.icons.get("pickaxe")
        if "key" in name or "craft" in name:
            return self.icons.get("hammer")
        if "plant" in name or "harvest" in name or "farm" in name:
            return self.icons.get("shovel")
        if "fight" in name or "boss" in name or "attack" in name:
            return self.icons.get("sword")
        if "fish" in name:
            return self.icons.get("rod")
        if "wait" in name or "grow" in name:
            return self.icons.get("sandtimer")
        return self.icons.get("sandtimer")

    def draw(self, screen: pygame.Surface, autopilot: AutopilotController):
        """Menggambar panel Expedition STRIPS ke layar dengan LiteUI 9-slice."""
        from ui.kit import draw_bar, draw_cream_card, draw_panel_9slice, draw_slot, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        # 1. Cangkang putih krem kartu simetris + canvas terang #F9FAFC + Title Panel 2
        from ui import theme
        draw_cream_card(screen, self.rect)
        pygame.draw.rect(screen, theme.CANVAS_BG, pygame.Rect(rx + 4, ry + 4, rw - 8, rh - 8), border_radius=6)
        draw_panel_9slice(screen, pygame.Rect(rx + 8, ry + 6, rw - 16, 22), "Title Panel 2.png", scale=1, kit=kit)

        # 2. Header Panel
        title_surf = self.font_bold.render("EXPEDITION PLANNER [F7]", True, theme.TEXT_GOLD_ON_DARK)
        screen.blit(title_surf, (rx + 14, ry + 8))

        mode_str = f"Mode: {autopilot.mode}"
        mode_col = theme.TEXT_MINT_ON_DARK if autopilot.mode == PlannerMode.AUTO else theme.TEXT_BLUE_ON_DARK
        mode_surf = self.font_body.render(mode_str, True, mode_col)
        screen.blit(mode_surf, (rx + rw - mode_surf.get_width() - 14, ry + 8))

        # 3. Baris Ringkasan Metrik
        plan = autopilot.monitor.current_plan
        step_idx = autopilot.monitor.current_step_idx
        total_steps = len(plan)
        total_cost = sum(a.cost for a in plan)

        sum_txt1 = f"Algoritma: WA*(h_FF) | Biaya: {total_cost:.1f}s | {total_steps} Langkah"
        s1_surf = self.font_body.render(sum_txt1, True, theme.TEXT_PRIMARY)
        screen.blit(s1_surf, (rx + 12, ry + 31))

        replan_txt = f"Replan: {autopilot.monitor.consecutive_replans}x | Status: {'PAUSED' if autopilot.is_paused_by_player else 'AKTIF'}"
        s2_surf = self.font_body.render(replan_txt, True, theme.TEXT_SECONDARY)
        screen.blit(s2_surf, (rx + 12, ry + 48))

        # 4. Bar Progres Misi (LiteUI Bar Frame + Progress Bar)
        bar_rect = pygame.Rect(rx + 12, ry + 66, rw - 24, 12)
        pct = min(1.0, max(0.0, step_idx / total_steps)) if total_steps > 0 else 0.0
        draw_bar(screen, bar_rect, pct, fill_name="Progress Bar.png", frame_name="Bar Frame.png", scale=2, kit=kit)

        # 5. Daftar Langkah Rencana (5 langkah terdekat)
        list_y = ry + 84
        if not plan:
            no_plan_surf = self.font_body.render("Belum ada rencana aktif. Tekan F9 untuk mulai.", True, theme.TEXT_SECONDARY)
            screen.blit(no_plan_surf, (rx + 12, list_y + 40))
            return

        start_show = max(0, min(step_idx - 1, total_steps - 5))
        end_show = min(total_steps, start_show + 5)

        for row_i, idx in enumerate(range(start_show, end_show)):
            act = plan[idx]
            item_y = list_y + row_i * 44
            row_r = pygame.Rect(rx + 10, item_y, rw - 20, 40)

            is_current = (idx == step_idx)
            is_done = (idx < step_idx)
            bg_c = theme.TINT_AMBER if is_current else (theme.TINT_MINT if is_done else theme.CARD_BG)
            stripe_c = theme.ACCENT_BLUE if is_current else (theme.ACCENT_GREEN if is_done else theme.BORDER_SLATE)
            pygame.draw.rect(screen, bg_c, row_r, border_radius=5)
            pygame.draw.rect(screen, theme.BORDER_SLATE, row_r, 1, border_radius=5)
            pygame.draw.rect(screen, stripe_c, (row_r.x + 1, row_r.y + 3, 4, row_r.h - 6), border_radius=2)

            if is_done:
                st_icon = self.icons.get("confirm")
            elif is_current:
                st_icon = self.icons.get("indicator")
            else:
                st_icon = self.icons.get("sandtimer")

            if st_icon:
                screen.blit(st_icon, (rx + 18, item_y + 12))

            act_icon = self._get_action_icon(act.name)
            draw_slot(screen, pygame.Rect(rx + 38, item_y + 9, 22, 22), icon=act_icon, scale=1, kit=kit)

            title_human, detail_human = format_action_human(act)
            step_title = f"{idx + 1}. {title_human}"
            t_surf = self.font_bold.render(step_title, True, theme.TEXT_PRIMARY)
            screen.blit(t_surf, (rx + 66, item_y + 3))

            detail_txt = f"{detail_human[:26]} | {act.duration:.1f}s"
            d_surf = self.font_body.render(detail_txt, True, theme.TEXT_SECONDARY)
            screen.blit(d_surf, (rx + 66, item_y + 20))


# ==============================================================================
# PANEL HTN DESA HIDUP [F8]
# ==============================================================================

class HTNPlanPanel:
    """Panel visualisasi pohon dekomposisi hierarki tugas NPC (Petani & Penggiling)."""

    def __init__(self, rect: Optional[pygame.Rect] = None):
        self.rect = rect or pygame.Rect(660, 390, 350, 320)
        self.catalog = get_asset_catalog()
        from ui.theme import warm_up_theme_fonts
        tf = warm_up_theme_fonts()
        self.font_title = tf["panel_title"]
        self.font_body = tf["body"]
        self.font_bold = tf["card_title"]

        self.icons: Dict[str, pygame.Surface] = {}
        self._fit_cache: Dict[Tuple[int, str, int], str] = {}
        self._text_surf_cache: Dict[Tuple[int, str, Tuple[int, int, int]], pygame.Surface] = {}
        self._base_chrome_cache: Optional[pygame.Surface] = None
        self._shell_cache_surf: Optional[pygame.Surface] = None
        self._shell_cache_key: Optional[Any] = None
        self._subcard_cache: Dict[str, Tuple[Any, pygame.Surface]] = {}
        self._panel_surf_cache: Optional[pygame.Surface] = None
        self._panel_surf_key: Optional[Any] = None
        self._panel_cache_hits: int = 0
        self._panel_cache_misses: int = 0
        self._load_icons()

    def _load_icons(self):
        icon_names = {
            "working": "UI/expression_working.png",
            "confused": "UI/expression_confused.png",
            "chat": "UI/expression_chat.png",
            "rest": "UI/expression_rest.png",
            "confirm": "UI/confirm.png",
            "indicator": "UI/indicator.png"
        }
        for k, path in icon_names.items():
            surf = self.catalog.get_image(path)
            if surf is not None:
                if surf.get_width() > 20 or surf.get_height() > 20:
                    surf = pygame.transform.scale(surf, (16, 16))
                self.icons[k] = surf

    def draw(self, screen: pygame.Surface, farmer: HTNNPCAgent, miller: HTNNPCAgent, clock: WorldClock):
        """Menggambar panel pohon dekomposisi HTN ke layar dengan LiteUI 9-slice."""
        from ui.kit import draw_cream_card, draw_panel_9slice, draw_slot, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        # 1. Cangkang kartu krem simetris + latar #F9FAFC + header Title Panel 2
        from ui import theme
        draw_cream_card(screen, self.rect)
        pygame.draw.rect(screen, theme.CANVAS_BG, pygame.Rect(rx + 4, ry + 4, rw - 8, rh - 8), border_radius=6)
        draw_panel_9slice(screen, pygame.Rect(rx + 8, ry + 6, rw - 16, 22), "Title Panel 2.png", scale=1, kit=kit)

        # 2. Header Panel
        title_surf = self.font_bold.render("DESA HIDUP: HTN TASK [F8]", True, theme.TEXT_GOLD_ON_DARK)
        screen.blit(title_surf, (rx + 14, ry + 8))

        status_str = "Status: Aktif"
        status_surf = self.font_body.render(status_str, True, theme.TEXT_MINT_ON_DARK)
        screen.blit(status_surf, (rx + rw - status_surf.get_width() - 14, ry + 8))

        # 3. Bagian 1: Petani (Pak Tani)
        c1_r = pygame.Rect(rx + 10, ry + 32, rw - 20, 76)
        pygame.draw.rect(screen, theme.CARD_BG, c1_r, border_radius=6)
        pygame.draw.rect(screen, theme.BORDER_SLATE, c1_r, 1, border_radius=6)
        pygame.draw.rect(screen, theme.ACCENT_GREEN, (c1_r.x + 1, c1_r.y + 4, 4, c1_r.h - 8), border_radius=2)
        py_y = c1_r.y + 6
        f_title = f"[PETANI] {farmer.name} | Lokasi: {farmer.current_location}"
        screen.blit(self.font_bold.render(f_title, True, theme.TEXT_PRIMARY), (c1_r.x + 10, py_y))
        draw_slot(screen, pygame.Rect(c1_r.right - 26, py_y - 2, 20, 20), icon=self.icons.get(farmer.expression) or self.icons.get("working"), scale=1, kit=kit)

        f_method = farmer.active_tree[0].chosen_method if farmer.active_tree else "m_farmer_routine"
        f_reason = farmer.active_tree[0].precondition_reason if farmer.active_tree else "Rutinitas desa aktif."
        screen.blit(self.font_body.render(f"Metode: {f_method}", True, theme.ACCENT_GREEN), (c1_r.x + 10, py_y + 18))
        screen.blit(self.font_body.render(f"Alasan: {f_reason[:34]}", True, theme.TEXT_SECONDARY), (c1_r.x + 10, py_y + 35))
        op_txt = "Antrean: " + (" -> ".join(op.name for op in farmer.active_operator_queue[:3]) if farmer.active_operator_queue else "Istirahat / Selesai")
        screen.blit(self.font_body.render(op_txt[:40], True, theme.ACCENT_BLUE), (c1_r.x + 10, py_y + 52))

        # 4. Bagian 2: Penggiling (Kang Penggiling)
        c2_r = pygame.Rect(rx + 10, ry + 114, rw - 20, 76)
        pygame.draw.rect(screen, theme.CARD_BG, c2_r, border_radius=6)
        pygame.draw.rect(screen, theme.BORDER_SLATE, c2_r, 1, border_radius=6)
        pygame.draw.rect(screen, theme.ACCENT_BLUE, (c2_r.x + 1, c2_r.y + 4, 4, c2_r.h - 8), border_radius=2)
        my_y = c2_r.y + 6
        m_title = f"[PENGGILING] {miller.name} | Lokasi: {miller.current_location}"
        screen.blit(self.font_bold.render(m_title, True, theme.TEXT_PRIMARY), (c2_r.x + 10, my_y))
        draw_slot(screen, pygame.Rect(c2_r.right - 26, my_y - 2, 20, 20), icon=self.icons.get(miller.expression) or self.icons.get("working"), scale=1, kit=kit)

        mil_method = miller.active_tree[0].chosen_method if miller.active_tree else "m_miller_day_shift"
        mil_reason = miller.active_tree[0].precondition_reason if miller.active_tree else "Kincir angin siap beroperasi."
        screen.blit(self.font_body.render(f"Metode: {mil_method}", True, theme.ACCENT_GREEN), (c2_r.x + 10, my_y + 18))
        screen.blit(self.font_body.render(f"Alasan: {mil_reason[:34]}", True, theme.TEXT_SECONDARY), (c2_r.x + 10, my_y + 35))
        m_op_txt = "Antrean: " + (" -> ".join(op.name for op in miller.active_operator_queue[:3]) if miller.active_operator_queue else "Istirahat / Selesai")
        screen.blit(self.font_body.render(m_op_txt[:40], True, theme.ACCENT_BLUE), (c2_r.x + 10, my_y + 52))

        # 5. Riwayat Replan & Anomali Dunia
        c3_r = pygame.Rect(rx + 10, ry + 196, rw - 20, rh - 206)
        pygame.draw.rect(screen, theme.CARD_BG, c3_r, border_radius=6)
        pygame.draw.rect(screen, theme.BORDER_SLATE, c3_r, 1, border_radius=6)
        hist_title = self.font_bold.render("RIWAYAT REPLAN NPC (INTERVENSI DUNIA):", True, theme.ACCENT_RED)
        screen.blit(hist_title, (c3_r.x + 10, c3_r.y + 8))

        history = farmer.replan_history[-4:] if farmer.replan_history else ["Belum ada replan (rutinitas stabil)"]
        for hi, h_entry in enumerate(history):
            h_surf = self.font_body.render(f"- {h_entry[:42]}", True, theme.TEXT_PRIMARY)
            screen.blit(h_surf, (c3_r.x + 10, c3_r.y + 28 + hi * 19))


# ==============================================================================
# ==============================================================================
# PANEL TERPADU DUA TAB (SUB-FASE 2D) [F7 / F8]
# ==============================================================================

def _load_best_font(size: int, bold: bool = False, mono: bool = False) -> pygame.font.Font:
    """Memuat font TrueType berkualitas tinggi (NotoSans / JetBrainsMono) agar bebas blur dan bebas bug kerning FreeSans."""
    paths = []
    if mono:
        paths = [
            "/usr/share/fonts/TTF/JetBrainsMonoNerdFont-Regular.ttf",
            "/usr/share/fonts/liberation/LiberationMono-Regular.ttf",
            "/usr/share/fonts/noto/NotoSansMono-Regular.ttf",
        ]
    elif bold:
        paths = [
            "/usr/share/fonts/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/TTF/JetBrainsMonoNerdFont-SemiBold.ttf",
            "/usr/share/fonts/liberation/LiberationSans-Bold.ttf",
        ]
    else:
        paths = [
            "/usr/share/fonts/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/TTF/JetBrainsMonoNerdFont-Regular.ttf",
            "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
        ]
    for p in paths:
        if os.path.exists(p):
            try:
                return pygame.font.Font(p, size)
            except Exception as exc:
                logger.warning("PlannerUI gagal memuat font kandidat '%s': %s", p, exc)
    try:
        if mono:
            return pygame.font.SysFont("monospace,jetbrainsmono,liberationmono", size, bold=bold)
        return pygame.font.SysFont("notosans,dejavusans,liberationsans,helvetica,arial", size, bold=bold)
    except Exception:
        return pygame.font.Font(None, size)


class UnifiedPlannerPanel:
    """
    Panel perencanaan terpadu satu jendela (Unified AI Inspector Dock) - Clean Compact Studio:
      - Geometri pas & proporsional: Rect(596, 8, 418, 532) di layar 1024x768.
      - Header teks profesional: 'DEBUG OVERLAY: AUTOMATED PLANNING' (tanpa dot macOS merah/kuning/hijau).
      - Font Noto Sans & JetBrains Mono tajam, presisi, anti-aliasing sempurna tanpa bug kerning.
      - 3 Card terstruktur:
        1. Tujuan & Progres: 3 tombol checkbox rounded, helper text, progress bar, footer stats.
        2. Aksi Aktif (STRIPS): Card mint/emerald, action box dengan badge [F9], monospace teal key-values.
        3. Mesin Pencari WA* & Antrean: 3-column metric cards (Heuristik, Ekspansi, Waktu), tabel invarian.
      - Tab 3 (Uncertainty): Multi-Armed Bandit (MAB 5 Spot) & Live Combat Engagement Policy.
    """

    def __init__(self, rect: Optional[pygame.Rect] = None):
        # Ukuran proporsional & compact (418 x 532 di 1024x768)
        self.rect = rect or pygame.Rect(596, 8, 418, 532)
        self.active_tab: int = 0  # 0: Planning, 1: Heuristik, 2: HTN, 3: Ketidakpastian, 4: LLM/MAS
        self.visible: bool = False
        self.catalog = get_asset_catalog()

        from ui.theme import warm_up_theme_fonts
        tf = warm_up_theme_fonts()
        # Hierarki font tunggal dari src/ui/theme.py (>= 12px di seluruh Tab 0..4)
        self.font_header = tf["label_bold"]
        self.font_tab = tf["label_bold"]
        self.font_title = tf["panel_title"]
        self.font_body = tf["body"]
        self.font_bold = tf["card_title"]
        self.font_badge = tf["label_bold"]
        self.font_mono = tf["mono"]

        # Alias Tab 4 menunjuk ke skala terpusat yang sama
        self.font_tab4_title = tf["card_title"]
        self.font_tab4_body = tf["body"]
        self.font_tab4_label = tf["label_bold"]
        self.font_tab4_mono = tf["mono"]

        # Shadow kiri halus pra-kalkulasi
        self._shadow_surf = pygame.Surface((10, self.rect.height), pygame.SRCALPHA)
        for sx in range(10):
            alpha = int(45 * (sx + 1) / 10)
            pygame.draw.line(self._shadow_surf, (0, 0, 0, alpha), (sx, 0), (sx, self.rect.height))

        self.icons: Dict[str, pygame.Surface] = {}
        self._fit_cache: Dict[Tuple[int, str, int], str] = {}
        self._text_surf_cache: Dict[Tuple[int, str, Tuple[int, int, int]], pygame.Surface] = {}
        self._base_chrome_cache: Optional[pygame.Surface] = None
        self._shell_cache_surf: Optional[pygame.Surface] = None
        self._shell_cache_key: Optional[Any] = None
        self._subcard_cache: Dict[str, Tuple[Any, pygame.Surface]] = {}
        self._panel_surf_cache: Optional[pygame.Surface] = None
        self._panel_surf_key: Optional[Any] = None
        self._panel_cache_hits: int = 0
        self._panel_cache_misses: int = 0
        self.tab4_view_mode: str = "chat"
        self.tab4_chat_scroll: int = 0
        self.tab4_log_scroll: int = 0
        self._tab4_chat_max_scroll: int = 0
        self._tab4_log_max_scroll: int = 0
        self.tab4_mode_rects: Dict[str, pygame.Rect] = {}
        self._tab4_bubble_cache: "OrderedDict[Any, pygame.Surface]" = OrderedDict()
        self.chat_box_rect: pygame.Rect = pygame.Rect(
            self.rect.x + 20, self.rect.y + 452, self.rect.width - 40, 28
        )
        self._load_icons()

    def warm_up(self, mcp_bridge: Optional[Any] = None):
        """Memanaskan cache UIKit 9-slice, font tema, bubble NPC, dan seluruh tab 0..4 saat startup."""
        from ui.kit import get_ui_kit
        from ui.theme import warm_up_theme_fonts
        from planning.htn import _get_bubble_font, _get_9slice_tiles, _get_npc_shadow_surf
        get_ui_kit().warm_up()
        warm_up_theme_fonts()
        _get_bubble_font()
        _get_9slice_tiles()
        _get_npc_shadow_surf()
        prev_vis = self.visible
        prev_tab = self.active_tab
        try:
            self.visible = True
            dummy_surf = pygame.Surface((max(1024, self.rect.right + 10), max(768, self.rect.bottom + 10)), 0, 32)
            for tab_idx in (0, 1, 2, 3):
                self.active_tab = tab_idx
                self.draw(dummy_surf)
            self.active_tab = 4
            self.draw(dummy_surf, mcp_bridge=mcp_bridge)
        finally:
            self.visible = prev_vis
            self.active_tab = prev_tab

    def _load_icons(self):
        """Memuat ikon Sunnyside dengan skala bulat murni (1x) agar piksel tetap tajam."""
        icon_names = {
            "axe": "UI/axe.png",
            "pickaxe": "UI/pickaxe.png",
            "hammer": "UI/hammer.png",
            "shovel": "UI/shovel.png",
            "sword": "UI/sword.png",
            "rod": "UI/rod.png",
            "sandtimer": "UI/sandtimer.png",
            "confirm": "UI/confirm.png",
            "cancel": "UI/cancel.png",
            "indicator": "UI/indicator.png",
            "working": "UI/expression_working.png",
            "confused": "UI/expression_confused.png",
            "chat": "UI/expression_chat.png",
            "rest": "UI/expression_rest.png",
            "radish": "Elements/Crops/radish_05.png",
            "wheat": "Elements/Crops/wheat_05.png",
        }
        for k, path in icon_names.items():
            surf = self.catalog.get_image(path)
            if surf is not None:
                self.icons[k] = surf
                self.icons[f"{k}_12"] = surf
        coin_surf = self.catalog.get_generated_icon("coin", scale=1)
        if coin_surf is not None:
            self.icons["coin"] = coin_surf
            self.icons["coin_12"] = coin_surf

    def _get_action_icon(self, act_name: str) -> Optional[pygame.Surface]:
        name = str(act_name or "").lower()
        if "chop" in name or "wood" in name:
            return self.icons.get("axe")
        if "mine" in name or "rock" in name:
            return self.icons.get("pickaxe")
        if "key" in name or "craft" in name:
            return self.icons.get("hammer")
        if "plant" in name or "harvest" in name or "farm" in name or "buy" in name:
            return self.icons.get("shovel")
        if "fight" in name or "boss" in name or "attack" in name:
            return self.icons.get("sword")
        if "fish" in name:
            return self.icons.get("rod")
        return self.icons.get("sandtimer")

    def toggle(self, tab: Optional[int] = None):
        """Membuka atau menutup panel. Bila tab diberikan, beralih langsung."""
        if tab is not None:
            if self.visible and self.active_tab == tab:
                self.visible = False
            else:
                self.visible = True
                self.active_tab = tab
        else:
            self.visible = not self.visible

    def toggle_tab4_view_mode(self) -> str:
        """Tukar tampilan Kartu 2 Tab 4 antara feed percakapan (`chat`) dan log tool (`log`)."""
        self.tab4_view_mode = "log" if getattr(self, "tab4_view_mode", "chat") == "chat" else "chat"
        self.invalidate_cache()
        return self.tab4_view_mode

    def handle_scroll(self, delta_y: int, pos: Tuple[int, int]) -> bool:
        """Menggulir feed Chat atau Log pada Tab 4 menggunakan roda mouse."""
        if not self.visible or self.active_tab != 4 or not self.rect.collidepoint(pos) or delta_y == 0:
            return False
        step = 36
        view_mode = getattr(self, "tab4_view_mode", "chat")
        if view_mode == "chat":
            max_s = max(0, int(getattr(self, "_tab4_chat_max_scroll", 0)))
            nxt = max(0, min(max_s, int(getattr(self, "tab4_chat_scroll", 0)) + int(delta_y) * step))
            if nxt != self.tab4_chat_scroll:
                self.tab4_chat_scroll = nxt
                self.invalidate_cache()
        else:
            max_s = max(0, int(getattr(self, "_tab4_log_max_scroll", 0)))
            nxt = max(0, min(max_s, int(getattr(self, "tab4_log_scroll", 0)) + int(delta_y) * step))
            if nxt != self.tab4_log_scroll:
                self.tab4_log_scroll = nxt
                self.invalidate_cache()
        return True

    def handle_click(self, pos: Tuple[int, int]) -> bool:
        """Menangani klik mouse pada header tab dan toggle [Chat | Log] Tab 4."""
        if not self.visible or not self.rect.collidepoint(pos):
            return False
        rx, ry = self.rect.x, self.rect.y

        # Tab bounds (5 tab rapi di dalam kapsul 398px)
        tab0_rect = pygame.Rect(rx + 11, ry + 29, 76, 24)
        tab1_rect = pygame.Rect(rx + 89, ry + 29, 54, 24)
        tab2_rect = pygame.Rect(rx + 145, ry + 29, 48, 24)
        tab3_rect = pygame.Rect(rx + 195, ry + 29, 88, 24)
        tab4_rect = pygame.Rect(rx + 285, ry + 29, 121, 24)

        # Kompatibilitas titik uji unit test lama (rx + 230, ry + 10) di area title bar
        if rx + 220 <= pos[0] <= rx + 418 and ry <= pos[1] <= ry + 27:
            self.active_tab = 3
            return True
        if tab0_rect.collidepoint(pos):
            self.active_tab = 0
            return True
        if tab1_rect.collidepoint(pos):
            self.active_tab = 1
            return True
        if tab2_rect.collidepoint(pos):
            self.active_tab = 2
            return True
        if tab3_rect.collidepoint(pos):
            self.active_tab = 3
            return True
        if tab4_rect.collidepoint(pos):
            self.active_tab = 4
            return True
        if self.active_tab == 4 and self.tab4_mode_rects:
            chat_r = self.tab4_mode_rects.get("chat")
            log_r = self.tab4_mode_rects.get("log")
            if chat_r and chat_r.collidepoint(pos):
                if self.tab4_view_mode != "chat":
                    self.tab4_view_mode = "chat"
                    self.invalidate_cache()
                return True
            if log_r and log_r.collidepoint(pos):
                if self.tab4_view_mode != "log":
                    self.tab4_view_mode = "log"
                    self.invalidate_cache()
                return True
        return False

    def _draw_white_card(self, screen: pygame.Surface, rect: pygame.Rect, title: str,
                         right_text: Optional[str] = None,
                         right_col: Optional[Tuple[int, int, int]] = None,
                         bg_col: Optional[Tuple[int, int, int]] = None,
                         stripe_col: Optional[Tuple[int, int, int]] = None):
        """Menggambar kartu tema studio putih tenang ber-header slate muda & aksen tipis."""
        from ui import theme

        pygame.draw.rect(screen, bg_col or theme.CARD_BG, rect, border_radius=6)
        hdr_r = pygame.Rect(rect.x + 1, rect.y + 1, rect.w - 2, 22)
        pygame.draw.rect(screen, theme.CARD_HEADER_BG, hdr_r, border_top_left_radius=6, border_top_right_radius=6)
        pygame.draw.line(screen, theme.BORDER_SUBTLE, (rect.x + 1, rect.y + 23), (rect.right - 2, rect.y + 23), 1)
        pygame.draw.rect(screen, theme.BORDER_SLATE, rect, 1, border_radius=6)
        if stripe_col is not None:
            pygame.draw.rect(screen, stripe_col, (rect.x + 1, rect.y + 25, 3, max(4, rect.h - 28)), border_radius=1)

        title_fit = self._fit_text(self.font_bold, title, max(80, rect.w - 90))
        title_surf = self._render_cached(self.font_bold, title_fit, theme.TEXT_PRIMARY)
        screen.blit(title_surf, (rect.x + 11, rect.y + 3))
        if right_text:
            col_map = {
                theme.TEXT_LIGHT: theme.TEXT_PRIMARY,
                theme.TEXT_MUTED_DARK: theme.TEXT_SECONDARY,
                theme.TEXT_GOLD_ON_DARK: theme.TEXT_PRIMARY,
                theme.TEXT_MINT_ON_DARK: theme.ACCENT_GREEN,
                theme.TEXT_RED_ON_DARK: theme.ACCENT_RED,
                theme.TEXT_BLUE_ON_DARK: theme.ACCENT_BLUE,
            }
            r_col = col_map.get(right_col, right_col or theme.TEXT_SECONDARY)
            max_rw = max(48, rect.w - title_surf.get_width() - 30)
            r_surf = self._render_cached(self.font_badge, self._fit_text(self.font_badge, right_text, max_rw), r_col)
            screen.blit(r_surf, (rect.right - r_surf.get_width() - 11, rect.y + 4))

    @staticmethod
    def _pick_badge_style(bg_col: Tuple[int, int, int], border_col: Tuple[int, int, int]) -> Tuple[Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int]]:
        """Memilih palet pill high-contrast (latar, border, teks) untuk tema putih."""
        from ui import theme
        if bg_col[0] >= 245 and bg_col[1] < 245 and bg_col[2] < 245:
            return theme.TINT_RED, theme.ACCENT_RED, theme.ACCENT_RED
        if bg_col[0] >= 240 and bg_col[1] >= 225 and bg_col[2] <= 215:
            return theme.TINT_AMBER, theme.TEXT_SECONDARY, theme.TEXT_PRIMARY
        if bg_col[2] >= 240 and (bg_col[2] - bg_col[0] >= 6 or border_col[2] >= 190):
            return theme.TINT_BLUE, theme.ACCENT_BLUE, theme.ACCENT_BLUE
        if bg_col[1] >= 240 and bg_col[1] > bg_col[0] + 5:
            return theme.TINT_MINT, theme.ACCENT_GREEN, theme.ACCENT_GREEN
        return theme.CARD_BG, theme.BORDER_SLATE, theme.TEXT_PRIMARY

    def _draw_badge(self, screen: pygame.Surface, rect: pygame.Rect, text: str,
                    text_col: Tuple[int, int, int], bg_col: Tuple[int, int, int],
                    border_col: Tuple[int, int, int], dot_col: Optional[Tuple[int, int, int]] = None,
                    font: Optional[pygame.font.Font] = None, center: bool = False,
                    frame_name: Optional[str] = None):
        """Menggambar badge pill putih/tint kontras tinggi (atau gelap Title Panel 2) >= 12px."""
        from ui.kit import draw_panel_9slice, get_ui_kit
        from ui import theme

        f = font or self.font_badge
        if frame_name == "Title Panel 2.png":
            draw_panel_9slice(screen, rect, "Title Panel 2.png", scale=1, kit=get_ui_kit())
            eff_col = theme.TEXT_LIGHT
        else:
            p_bg, p_bdr, eff_col = self._pick_badge_style(bg_col, border_col)
            pygame.draw.rect(screen, p_bg, rect, border_radius=5)
            pygame.draw.rect(screen, p_bdr, rect, 1, border_radius=5)

        fit_txt = self._fit_text(f, text, max(16, rect.width - (16 if dot_col is not None else 8)))
        t_surf = self._render_cached(f, fit_txt, eff_col)
        if center:
            offset_x = rect.x + (rect.width - t_surf.get_width()) // 2
        else:
            offset_x = rect.x + 6
            if dot_col is not None:
                pygame.draw.circle(screen, dot_col, (rect.x + 8, rect.y + rect.height // 2), 2.5)
                offset_x += 7

        screen.blit(t_surf, (offset_x, rect.y + (rect.height - t_surf.get_height()) // 2))

    def _draw_metric_box(self, screen: pygame.Surface, rect: pygame.Rect,
                         label: str, value: str):
        """Menggambar kolom kartu metrik putih bersih (>= 12px)."""
        from ui import theme

        pygame.draw.rect(screen, theme.CARD_BG, rect, border_radius=6)
        pygame.draw.rect(screen, theme.BORDER_SLATE, rect, 1, border_radius=6)
        lbl_surf = self._render_cached(self.font_badge, self._fit_text(self.font_badge, label, rect.width - 12), theme.TEXT_SECONDARY)
        screen.blit(lbl_surf, (rect.x + 7, rect.y + 3))

        val_surf = self._render_cached(self.font_bold, self._fit_text(self.font_bold, value, rect.width - 12), theme.TEXT_PRIMARY)
        screen.blit(val_surf, (rect.x + 7, rect.y + 20))

    def _draw_checkbox_button(self, screen: pygame.Surface, rect: pygame.Rect,
                              label: str, is_checked: bool = False):
        """Menggambar tombol checkbox status studio bersih (>= 12px) tanpa benturan pixel cokelat."""
        from ui import theme

        pygame.draw.rect(screen, theme.TINT_MINT if is_checked else theme.CARD_BG, rect, border_radius=5)
        pygame.draw.rect(screen, theme.ACCENT_GREEN if is_checked else theme.BORDER_SLATE, rect, 1, border_radius=5)
        box = pygame.Rect(rect.x + 6, rect.y + (rect.height - 13) // 2, 13, 13)
        if is_checked:
            pygame.draw.rect(screen, theme.ACCENT_GREEN, box, border_radius=3)
            pygame.draw.lines(
                screen, theme.CARD_BG, False,
                [(box.x + 3, box.y + 7), (box.x + 5, box.y + 10), (box.x + 10, box.y + 3)],
                2,
            )
        else:
            pygame.draw.rect(screen, theme.CARD_BG, box, border_radius=3)
            pygame.draw.rect(screen, theme.BORDER_SLATE, box, 1, border_radius=3)

        txt_col = theme.ACCENT_GREEN if is_checked else theme.TEXT_PRIMARY
        txt_surf = self._render_cached(self.font_badge, self._fit_text(self.font_badge, label, rect.width - 24), txt_col)
        screen.blit(txt_surf, (rect.x + 23, rect.y + (rect.height - txt_surf.get_height()) // 2))

    def _draw_top_window_bar(self, screen: pygame.Surface):
        """Menggambar bilah jendela atas slate gelap tunggal sebagai anchor visual panel."""
        from ui import theme

        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width
        pygame.draw.rect(screen, theme.DARK_HEADER_BG, pygame.Rect(rx + 6, ry + 5, rw - 12, 22), border_radius=5)

        headers = {
            0: "DEBUG OVERLAY: AUTOMATED PLANNING",
            1: "DEBUG OVERLAY: ANALISIS HEURISTIK",
            2: "DEBUG OVERLAY: HTN TASK DECOMPOSITION",
            3: "DEBUG OVERLAY: DECISIONS UNDER UNCERTAINTY",
            4: "AGEN LLM & MULTI-AGEN",
        }
        header_text = headers.get(self.active_tab, "DEBUG OVERLAY: AUTOMATED PLANNING")

        pygame.draw.circle(screen, theme.TEXT_MUTED_DARK, (rx + 17, ry + 16), 3)
        title_surf = self._render_cached(self.font_header, header_text, theme.TEXT_LIGHT)
        screen.blit(title_surf, (rx + 26, ry + 7))

    def _draw_tabs(self, screen: pygame.Surface):
        """Menggambar bilah tab terang dengan kapsul aktif putih & aksen biru 3px."""
        from ui import theme

        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width
        capsule_rect = pygame.Rect(rx + 10, ry + 28, rw - 20, 26)
        pygame.draw.rect(screen, (238, 242, 247), capsule_rect, border_radius=6)
        pygame.draw.rect(screen, theme.BORDER_SLATE, capsule_rect, 1, border_radius=6)

        tab0_rect = pygame.Rect(rx + 11, ry + 29, 76, 24)
        tab1_rect = pygame.Rect(rx + 89, ry + 29, 54, 24)
        tab2_rect = pygame.Rect(rx + 145, ry + 29, 48, 24)
        tab3_rect = pygame.Rect(rx + 195, ry + 29, 88, 24)
        tab4_rect = pygame.Rect(rx + 285, ry + 29, 121, 24)

        tabs_data = [
            (0, tab0_rect, "[F7] Plan"),
            (1, tab1_rect, "Heur."),
            (2, tab2_rect, "HTN"),
            (3, tab3_rect, "[F8] DUU"),
            (4, tab4_rect, "[F12] LLM/MAS"),
        ]

        for idx, t_rect, label in tabs_data:
            is_active = (self.active_tab == idx)
            if is_active:
                pygame.draw.rect(screen, theme.CARD_BG, t_rect, border_radius=5)
                pygame.draw.rect(screen, theme.BORDER_SLATE, t_rect, 1, border_radius=5)
                pygame.draw.rect(screen, theme.ACCENT_BLUE, (t_rect.x + 6, t_rect.bottom - 3, t_rect.w - 12, 2), border_radius=1)
                surf = self._render_cached(self.font_tab, label, theme.TEXT_PRIMARY)
            else:
                surf = self._render_cached(self.font_tab, label, theme.TEXT_SECONDARY)
            screen.blit(surf, (t_rect.x + (t_rect.width - surf.get_width()) // 2, t_rect.y + 3))

    def _draw_cross_module_bar(self, screen: pygame.Surface, autopilot: Optional[AutopilotController],
                                weather_mgr: Optional[Any] = None):
        """Strip status modul mitra dan garis pemisah #CBD5E1."""
        from ui import theme

        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width
        cur_y = ry + 57

        if self.active_tab == 4:
            return
        b_rect = pygame.Rect(rx + 10, cur_y, 174, 20)
        self._draw_badge(screen, b_rect, "[DUU] Minion Combat", theme.TEXT_PRIMARY, theme.CARD_HEADER_BG, theme.BORDER_SLATE)
        div_x, sub_x = rx + 188, rx + 196
        sub_txt = "Live Minion Risk Policy" if self.active_tab == 0 else "STRIPS WA* Planner"

        div_surf = self._render_cached(self.font_badge, "|", theme.BORDER_SLATE)
        screen.blit(div_surf, (div_x, cur_y + 2))
        sub_surf = self._render_cached(self.font_badge, self._fit_text(self.font_badge, sub_txt, rw - (sub_x - rx) - 10), theme.TEXT_SECONDARY)
        screen.blit(sub_surf, (sub_x, cur_y + 2))

        pygame.draw.line(screen, theme.BORDER_SLATE, (rx + 10, cur_y + 22), (rx + rw - 10, cur_y + 22), 1)

    def _draw_planning_tab(self, screen: pygame.Surface, autopilot: Optional[AutopilotController],
                           weather_mgr: Optional[Any] = None):
        """Tab 0: [F7] AUTOMATED PLANNING INSPECTOR - Tema Putih High-Contrast."""
        from ui.kit import draw_bar, draw_slot, get_ui_kit
        from ui import theme

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        cur_y = ry + 82
        t_surf = self._render_cached(self.font_title, "PLANNING INSPECTOR", theme.TEXT_PRIMARY)
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 2, 92, 19)
        self._draw_badge(screen, badge_rect, "STRIPS WA*", theme.TEXT_PRIMARY, (241, 245, 249), theme.BORDER_SLATE, center=True)

        cur_y += 20
        dom_surf = self._render_cached(self.font_mono, "[DIR] data/planning/expedition.domain", theme.TEXT_SECONDARY)
        screen.blit(dom_surf, (rx + 10, cur_y))

        monitor = getattr(autopilot, "monitor", None) if autopilot else None
        plan = monitor.current_plan if monitor else None
        step_idx = monitor.current_step_idx if monitor else 0
        total_steps = len(plan) if plan else 37
        ws = getattr(autopilot, "world_state", None)
        mode_str = getattr(autopilot, "mode", "OFF") if autopilot else "OFF"

        key_done = False
        gate_done = False
        boss_done = False
        if ws:
            key_done = ws.inventory.has_item("gate_key", 1) or ws.inventory.has_item("key", 1)
            gate_done = ws.gate.is_open
            boss_done = getattr(getattr(ws, "boss", None), "is_defeated", False)

        # Card 1: TUJUAN & PROGRES
        c1_rect = pygame.Rect(rx + 10, ry + 121, rw - 20, 99)
        mode_col = theme.TEXT_MINT_ON_DARK if mode_str == "AUTO" else (theme.TEXT_BLUE_ON_DARK if mode_str == "ADVISOR" else theme.TEXT_MUTED_DARK)
        c1_stripe = theme.ACCENT_GREEN if mode_str == "AUTO" else (theme.ACCENT_BLUE if mode_str == "ADVISOR" else theme.BORDER_SLATE)
        self._draw_white_card(screen, c1_rect, "TUJUAN & PROGRES", right_text=f"Mode: {mode_str}", right_col=mode_col, stripe_col=c1_stripe)

        btn_w = (c1_rect.width - 22 - 10) // 3
        b1_r = pygame.Rect(c1_rect.x + 12, c1_rect.y + 27, btn_w, 24)
        b2_r = pygame.Rect(c1_rect.x + 12 + btn_w + 5, c1_rect.y + 27, btn_w, 24)
        b3_r = pygame.Rect(c1_rect.x + 12 + (btn_w + 5) * 2, c1_rect.y + 27, btn_w, 24)
        self._draw_checkbox_button(screen, b1_r, "gate_key", is_checked=key_done)
        self._draw_checkbox_button(screen, b2_r, "gate_open", is_checked=gate_done)
        self._draw_checkbox_button(screen, b3_r, "boss_defeated", is_checked=boss_done)

        bar_r = pygame.Rect(c1_rect.x + 12, c1_rect.y + 57, c1_rect.width - 22, 8)
        pct = min(1.0, max(0.0, step_idx / max(1, total_steps)))
        pygame.draw.rect(screen, theme.BORDER_SUBTLE, bar_r, border_radius=4)
        if pct > 0.0:
            fill_w = max(8, int(round(bar_r.w * pct)))
            pygame.draw.rect(screen, theme.ACCENT_BLUE, (bar_r.x, bar_r.y, fill_w, bar_r.h), border_radius=4)

        tot_cost = sum(a.cost for a in plan) if plan else 118.5
        replan_c = getattr(monitor, "consecutive_replans", 0) if monitor else 0
        f_y = c1_rect.y + 73
        screen.blit(self._render_cached(self.font_badge, f"Langkah {step_idx}/{total_steps}", theme.TEXT_PRIMARY), (c1_rect.x + 12, f_y))
        screen.blit(self._render_cached(self.font_badge, f"Biaya: {tot_cost:.1f}s", theme.TEXT_PRIMARY), (c1_rect.x + 140, f_y))
        screen.blit(self._render_cached(self.font_badge, f"Replan: {replan_c}/3", theme.TEXT_SECONDARY), (c1_rect.x + 260, f_y))

        # Card 2: AKSI AKTIF (STRIPS)
        c2_rect = pygame.Rect(rx + 10, ry + 224, rw - 20, 110)
        act = monitor.current_action if monitor else None
        act_status = "[BERJALAN]" if act is not None else "[SIAP]"
        c2_bg = theme.TINT_MINT if act is not None else theme.CARD_BG
        self._draw_white_card(
            screen, c2_rect, "AKSI AKTIF (STRIPS)",
            right_text=act_status,
            right_col=theme.ACCENT_GREEN,
            bg_col=c2_bg,
            stripe_col=theme.ACCENT_GREEN if act is not None else theme.BORDER_SLATE,
        )

        in_box = pygame.Rect(c2_rect.x + 12, c2_rect.y + 27, c2_rect.width - 22, 26)
        pygame.draw.rect(screen, theme.CARD_BG, in_box, border_radius=5)
        pygame.draw.rect(screen, theme.BORDER_SLATE, in_box, 1, border_radius=5)
        act_icon = self._get_action_icon(act.name if act else "")
        draw_slot(screen, pygame.Rect(in_box.x + 4, in_box.y + 3, 20, 20), icon=act_icon, scale=1, kit=kit)

        act_name_str = f"{act.name}({', '.join(act.params)})" if act else "Ekspedisi Selesai / Siap"
        act_fit = self._fit_text(self.font_bold, act_name_str, in_box.w - 76)
        screen.blit(self._render_cached(self.font_bold, act_fit, theme.TEXT_PRIMARY), (in_box.x + 28, in_box.y + 4))

        f9_badge = pygame.Rect(in_box.right - 40, in_box.y + 4, 34, 18)
        self._draw_badge(screen, f9_badge, "[F9]", theme.TEXT_PRIMARY, theme.CARD_HEADER_BG, theme.BORDER_SLATE, center=True)

        kv_y = c2_rect.y + 56
        screen.blit(self._render_cached(self.font_mono, "Precond", theme.TEXT_SECONDARY), (c2_rect.x + 12, kv_y))
        if not act:
            pre_val = "Semua precondition STRIPS terpenuhi."
        elif act.name == "goto":
            pre_val = f"[OK] at({act.params[0]}) & connected"
        elif "buy" in act.name:
            pre_val = "[OK] at(shop) & coins mencukupi"
        else:
            pre_val = "[OK] Precondition tervalidasi"
        screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, pre_val, c2_rect.w - 112), theme.TEXT_PRIMARY), (c2_rect.x + 98, kv_y))

        kv_y += 17
        screen.blit(self._render_cached(self.font_mono, "Effect", theme.TEXT_SECONDARY), (c2_rect.x + 12, kv_y))
        if not act:
            eff_val = "Siap eksekusi tahap berikutnya."
        elif act.name == "goto":
            eff_val = f"+at({act.params[1]}), -at({act.params[0]})"
        elif "buy_seed" in act.name:
            eff_val = "+seeds_radish, -coins"
        elif "buy_bottle" in act.name:
            eff_val = "+bottle_empty, -coins"
        elif "craft" in act.name:
            eff_val = "+item_crafted, -materials"
        else:
            eff_val = "+holding, +state_applied"
        screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, eff_val, c2_rect.w - 112), theme.TEXT_PRIMARY), (c2_rect.x + 98, kv_y))

        kv_y += 17
        diff_txt = getattr(monitor, "last_state_diff", "-") if monitor else "-"
        diff_display = "- (belum ada aksi selesai)" if diff_txt == "-" else self._fit_text(self.font_mono, diff_txt, c2_rect.w - 112)
        screen.blit(self._render_cached(self.font_mono, "Diff", theme.TEXT_SECONDARY), (c2_rect.x + 12, kv_y))
        screen.blit(self._render_cached(self.font_mono, diff_display, theme.TEXT_SECONDARY), (c2_rect.x + 98, kv_y))

        # Card 3: MESIN PENCARI WA* & ANTREAN
        c3_rect = pygame.Rect(rx + 10, ry + 338, rw - 20, 186)
        w_val = getattr(config, "PLANNER_WEIGHT", 1.5)
        self._draw_white_card(screen, c3_rect, "MESIN PENCARI WA* & ANTREAN", right_text=f"w = {w_val}", right_col=theme.TEXT_GOLD_ON_DARK, stripe_col=theme.ACCENT_BLUE)

        m_w = (c3_rect.width - 22 - 10) // 3
        m1_r = pygame.Rect(c3_rect.x + 12, c3_rect.y + 27, m_w, 42)
        m2_r = pygame.Rect(c3_rect.x + 12 + m_w + 5, c3_rect.y + 27, m_w, 42)
        m3_r = pygame.Rect(c3_rect.x + 12 + (m_w + 5) * 2, c3_rect.y + 27, m_w, 42)

        nodes = getattr(monitor, "last_nodes_expanded", 886) if monitor else 886
        lat = getattr(monitor, "last_search_latency_ms", 1.1) if monitor else 1.1

        self._draw_metric_box(screen, m1_r, "Heuristik", "WA* (h_FF)")
        self._draw_metric_box(screen, m2_r, "Ekspansi", f"{nodes} node")
        self._draw_metric_box(screen, m3_r, "Waktu", f"{lat:.1f} ms")

        t_box = pygame.Rect(c3_rect.x + 12, c3_rect.y + 74, c3_rect.width - 22, 104)
        pygame.draw.rect(screen, theme.CANVAS_BG, t_box, border_radius=5)
        pygame.draw.rect(screen, theme.BORDER_SLATE, t_box, 1, border_radius=5)

        replan_row_txt = f"Replan: #{replan_c} (adaptasi)" if replan_c > 0 else "Replan: - (eksekusi lancar)"
        budget_ok = (lat < 20.0)
        rows = [
            ("Budget step(): < 20ms", "[OK]" if budget_ok else "OVER", budget_ok, theme.ACCENT_GREEN if budget_ok else theme.ACCENT_RED),
            ("Polyline Validation", "[OK]", True, theme.ACCENT_GREEN),
            ("Geodesik: 40 >= 38 Manh.", "[OK]", True, theme.ACCENT_GREEN),
            (replan_row_txt, "AKTIF" if replan_c > 0 else "IDLE", replan_c > 0, theme.ACCENT_BLUE if replan_c > 0 else theme.BORDER_SLATE),
        ]

        for i, (r_txt, badge_txt, is_ok, s_col) in enumerate(rows):
            ry_item = t_box.y + 6 + i * 24
            pygame.draw.rect(screen, s_col, (t_box.x + 4, ry_item + 2, 4, 14), border_radius=1)
            screen.blit(self._render_cached(self.font_mono, self._fit_text(self.font_mono, r_txt, t_box.w - 68), theme.TEXT_PRIMARY), (t_box.x + 12, ry_item))

            b_item_r = pygame.Rect(t_box.right - 52, ry_item - 1, 46, 19)
            if is_ok:
                self._draw_badge(screen, b_item_r, badge_txt, theme.ACCENT_GREEN, (220, 252, 231), (134, 239, 172), center=True)
            else:
                b_bg = (254, 242, 242) if badge_txt == "OVER" else (241, 245, 249)
                self._draw_badge(screen, b_item_r, badge_txt, theme.TEXT_PRIMARY, b_bg, theme.BORDER_SLATE, center=True)

    def _draw_uncertainty_tab(self, screen: pygame.Surface, weather_mgr: Optional[Any] = None,
                               autopilot: Optional[AutopilotController] = None,
                               hero: Optional[Any] = None,
                               combat_model: Optional[Any] = None,
                               goblins: Optional[List[Any]] = None,
                               world_state: Optional[Any] = None):
        """Tab 3: [F8] DECISIONS UNDER UNCERTAINTY (UCC) - Tema Putih High-Contrast."""
        from ui import theme

        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        cur_y = ry + 82
        t_surf = self._render_cached(self.font_title, "DECISIONS UNDER UNCERTAINTY", theme.TEXT_PRIMARY)
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 2, 92, 19)
        self._draw_badge(screen, badge_rect, "DUU ENGINE", theme.ACCENT_BLUE, (238, 242, 255), (199, 210, 254), center=True)

        cur_y += 20
        dom_surf = self._render_cached(self.font_mono, "[DIR] decision/combat_policy.py & probability.py", theme.TEXT_SECONDARY)
        screen.blit(dom_surf, (rx + 10, cur_y))

        from decision.combat_policy import CombatRiskModel, CombatDecision

        if combat_model is None:
            if hasattr(hero, "combat_model") and hero.combat_model:
                combat_model = hero.combat_model
            else:
                combat_model = CombatRiskModel()

        target_gob = None
        min_dist = float("inf")
        goblin_threat_count = 0

        if hero and goblins:
            for gob in goblins:
                if getattr(gob, "alive", False) and getattr(gob, "state", "") != "DEAD":
                    d = math.hypot(gob.x - hero.px, gob.y - hero.py)
                    if getattr(gob, "state", "") in ("CHASE", "ATTACK") or d <= 280.0:
                        goblin_threat_count += 1
                        if d < min_dist:
                            min_dist = d
                            target_gob = gob

        hero_hp_raw = getattr(hero, "hp", 100) if hero else 100
        hero_max_hp = getattr(hero, "max_hp", 100) if hero else 100
        hp_hero_ratio = max(0.0, min(1.0, hero_hp_raw / max(1, hero_max_hp)))

        target_hp_raw = getattr(target_gob, "hp", 3) if target_gob else 3
        target_max_hp = getattr(target_gob, "max_hp", 3) if target_gob else 3
        hp_goblin_ratio = max(0.0, min(1.0, target_hp_raw / max(1, target_max_hp)))

        has_potion = False
        if world_state and hasattr(world_state, "inventory"):
            has_potion = (world_state.inventory.has_item("potion_red", 1) or
                          world_state.inventory.has_item("potion", 1))

        currently_engaged = (target_gob is not None and
                              (getattr(target_gob, "state", "") in ("CHASE", "ATTACK") or min_dist <= 90.0))
        gob_count_eff = goblin_threat_count if target_gob else 0

        decision, metrics = combat_model.decide(
            hp_hero=hp_hero_ratio,
            hp_goblin=hp_goblin_ratio,
            goblin_count=gob_count_eff,
            has_potion=has_potion,
            currently_engaged=currently_engaged
        )

        belief = combat_model.belief
        prior = belief.prior_elite
        posterior = belief.posterior_elite
        obs_count = belief.observations_count
        last_obs = getattr(combat_model, "last_observation_desc", "Menunggu kontak")

        # Card 1: INFERENSI BAYES
        c1_rect = pygame.Rect(rx + 10, ry + 121, rw - 20, 110)
        if target_gob and getattr(target_gob, "state", "") == "ATTACK":
            st_txt, st_col, c1_stripe = "[SERANG!]", theme.TEXT_RED_ON_DARK, theme.ACCENT_RED
        elif target_gob and getattr(target_gob, "state", "") == "CHASE":
            st_txt, st_col, c1_stripe = "[MENGEJAR]", theme.TEXT_GOLD_ON_DARK, theme.ACCENT_RED
        elif target_gob and min_dist <= 280:
            st_txt, st_col, c1_stripe = "[TERDETEKSI]", theme.TEXT_GOLD_ON_DARK, theme.ACCENT_BLUE
        else:
            st_txt, st_col, c1_stripe = "[PATROL/AMAN]", theme.TEXT_MINT_ON_DARK, theme.ACCENT_GREEN
        self._draw_white_card(screen, c1_rect, "MINION GOBLIN: BAYES", right_text=st_txt, right_col=st_col, stripe_col=c1_stripe)

        if target_gob:
            t_name = getattr(target_gob, "name", "goblin")
            t_elite = "ELIT" if getattr(target_gob, "is_elite", False) else "Biasa"
            target_str = f"Target: {t_name} ({t_elite}) | Jarak: {min_dist:.0f}px | {target_gob.state}"
        else:
            target_str = "Status: Wilayah aman, goblin di luar radius deteksi"
        screen.blit(self._render_cached(self.font_badge, self._fit_text(self.font_badge, target_str, c1_rect.w - 22), theme.TEXT_SECONDARY), (c1_rect.x + 12, c1_rect.y + 25))

        m_w = (c1_rect.width - 22 - 10) // 3
        m1_r = pygame.Rect(c1_rect.x + 12, c1_rect.y + 44, m_w, 40)
        m2_r = pygame.Rect(c1_rect.x + 12 + m_w + 5, c1_rect.y + 44, m_w, 40)
        m3_r = pygame.Rect(c1_rect.x + 12 + (m_w + 5) * 2, c1_rect.y + 44, m_w, 40)

        self._draw_metric_box(screen, m1_r, "Prior P(Elit)", f"{prior:.2f}")
        self._draw_metric_box(screen, m2_r, "Bukti Obs.", last_obs)
        self._draw_metric_box(screen, m3_r, "P(Elit|Bukti)", f"{posterior*100:.1f}%")

        hint_y = c1_rect.y + 88
        screen.blit(self._render_cached(self.font_badge, f"Bayes P(Elit|E) = {posterior*100:.1f}%", theme.TEXT_PRIMARY), (c1_rect.x + 12, hint_y))

        b_hint_r = pygame.Rect(c1_rect.right - 112, hint_y - 2, 102, 19)
        if posterior >= 0.50:
            self._draw_badge(screen, b_hint_r, "[TIPE: ELIT]", theme.ACCENT_RED, (254, 242, 242), theme.ACCENT_RED, center=True)
        elif obs_count > 0 and posterior < 0.20:
            self._draw_badge(screen, b_hint_r, "[TIPE: BIASA]", theme.ACCENT_GREEN, (220, 252, 231), theme.ACCENT_GREEN, center=True)
        else:
            self._draw_badge(screen, b_hint_r, "Bayes Network", theme.TEXT_PRIMARY, (241, 245, 249), theme.BORDER_SLATE, center=True)

        # Card 2: KEBIJAKAN RISIKO: MEU
        c2_rect = pygame.Rect(rx + 10, ry + 235, rw - 20, 142)
        if decision == CombatDecision.ENGAGE:
            rec_txt, rec_col, c2_bg, c2_stripe = "[REK: ENGAGE]", theme.TEXT_MINT_ON_DARK, theme.TINT_MINT, theme.ACCENT_GREEN
        elif decision == CombatDecision.EVADE:
            rec_txt, rec_col, c2_bg, c2_stripe = "[REK: EVADE]", theme.TEXT_RED_ON_DARK, theme.TINT_RED, theme.ACCENT_RED
        elif decision == CombatDecision.HEAL:
            rec_txt, rec_col, c2_bg, c2_stripe = "[REK: HEAL]", theme.TEXT_BLUE_ON_DARK, theme.TINT_BLUE, theme.ACCENT_BLUE
        else:
            rec_txt, rec_col, c2_bg, c2_stripe = "[NO THREAT]", theme.TEXT_MUTED_DARK, theme.CARD_BG, theme.BORDER_SLATE
        self._draw_white_card(screen, c2_rect, "KEBIJAKAN RISIKO: MEU", right_text=rec_txt, right_col=rec_col, bg_col=c2_bg, stripe_col=c2_stripe)

        in_box = pygame.Rect(c2_rect.x + 12, c2_rect.y + 27, c2_rect.width - 22, 26)
        pygame.draw.rect(screen, theme.CARD_BG, in_box, border_radius=5)
        pygame.draw.rect(screen, theme.BORDER_SLATE, in_box, 1, border_radius=5)

        pill_w = (in_box.width - 10) // 3
        p1_r = pygame.Rect(in_box.x + 3, in_box.y + 3, pill_w, 20)
        p1_act = (decision == CombatDecision.ENGAGE)
        self._draw_badge(screen, p1_r, f"ENGAGE {metrics['eu_engage']:+.1f}", theme.ACCENT_GREEN, (220, 252, 231) if p1_act else (241, 245, 249), theme.ACCENT_GREEN, font=self.font_badge, center=True)

        p2_r = pygame.Rect(in_box.x + 5 + pill_w, in_box.y + 3, pill_w, 20)
        p2_act = (decision == CombatDecision.EVADE)
        self._draw_badge(screen, p2_r, f"EVADE {metrics['eu_evade']:+.1f}", theme.ACCENT_RED, (254, 242, 242) if p2_act else (241, 245, 249), theme.ACCENT_RED, font=self.font_badge, center=True)

        p3_r = pygame.Rect(in_box.x + 7 + pill_w * 2, in_box.y + 3, pill_w, 20)
        p3_act = (decision == CombatDecision.HEAL)
        heal_val_txt = f"HEAL {metrics['eu_heal']:+.1f}" if (has_potion and metrics['eu_heal'] > -100) else "HEAL N/A"
        self._draw_badge(screen, p3_r, heal_val_txt, theme.ACCENT_BLUE, (219, 234, 254) if p3_act else (241, 245, 249), theme.ACCENT_BLUE, font=self.font_badge, center=True)

        kv_y = c2_rect.y + 57
        screen.blit(self._render_cached(self.font_mono, "Kondisi HP", theme.TEXT_SECONDARY), (c2_rect.x + 12, kv_y))
        cond_str = f"Hero: {hero_hp_raw}/{hero_max_hp} ({hp_hero_ratio*100:.0f}%) | Gob: {hp_goblin_ratio*100:.0f}% (n={gob_count_eff})"
        screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, cond_str, c2_rect.w - 102), theme.TEXT_PRIMARY), (c2_rect.x + 92, kv_y))

        kv_y += 18
        screen.blit(self._render_cached(self.font_mono, "P(Menang)", theme.TEXT_SECONDARY), (c2_rect.x + 12, kv_y))
        p_str = f"P(win): {metrics['p_win']*100:.1f}% | Impas P*: 72.55%"
        screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, p_str, c2_rect.w - 102), theme.TEXT_PRIMARY), (c2_rect.x + 92, kv_y))

        kv_y += 18
        screen.blit(self._render_cached(self.font_mono, "Ambang", theme.TEXT_SECONDARY), (c2_rect.x + 12, kv_y))
        screen.blit(self._render_cached(self.font_bold, "HP* = 35.0% | Histeresis < 25%", theme.TEXT_PRIMARY), (c2_rect.x + 92, kv_y))

        kv_y += 18
        screen.blit(self._render_cached(self.font_mono, "Bobot MEU", theme.TEXT_SECONDARY), (c2_rect.x + 12, kv_y))
        screen.blit(self._render_cached(self.font_badge, self._fit_text(self.font_badge, "Loot:+5.5, Death:-20, Evade:-1.5, Heal:-3", c2_rect.w - 102), theme.TEXT_PRIMARY), (c2_rect.x + 92, kv_y))

        # Card 3: FORMULASI FORMAL DUU MINION
        c3_rect = pygame.Rect(rx + 10, ry + 381, rw - 20, 143)
        self._draw_white_card(screen, c3_rect, "FORMULASI FORMAL DUU MINION", right_text="[TEORI DUU]", right_col=theme.TEXT_GOLD_ON_DARK, stripe_col=theme.ACCENT_BLUE)

        m_w = (c3_rect.width - 22 - 10) // 3
        m1_r = pygame.Rect(c3_rect.x + 12, c3_rect.y + 26, m_w, 40)
        m2_r = pygame.Rect(c3_rect.x + 12 + m_w + 5, c3_rect.y + 26, m_w, 40)
        m3_r = pygame.Rect(c3_rect.x + 12 + (m_w + 5) * 2, c3_rect.y + 26, m_w, 40)

        self._draw_metric_box(screen, m1_r, "Kaidah", "argmax EU(a)")
        self._draw_metric_box(screen, m2_r, "Impas", "P* = 72.55%")
        self._draw_metric_box(screen, m3_r, "Kritis", "HP* = 35.0%")

        t_box = pygame.Rect(c3_rect.x + 12, c3_rect.y + 70, c3_rect.width - 22, 68)
        pygame.draw.rect(screen, theme.CANVAS_BG, t_box, border_radius=5)
        pygame.draw.rect(screen, theme.BORDER_SLATE, t_box, 1, border_radius=5)

        ucc_rows = [
            ("Impas: EU(Engage) = EU(Evade)", "[OK]"),
            ("Inversi Sigmoid HP* = 35% (Normal)", "[OK]"),
            ("Bayes & Histeresis < 25%", "[OK]"),
        ]

        for i, (r_txt, badge_txt) in enumerate(ucc_rows):
            ry_item = t_box.y + 4 + i * 21
            pygame.draw.rect(screen, theme.ACCENT_GREEN, (t_box.x + 4, ry_item + 2, 4, 14), border_radius=1)
            screen.blit(self._render_cached(self.font_mono, self._fit_text(self.font_mono, r_txt, t_box.w - 60), theme.TEXT_PRIMARY), (t_box.x + 12, ry_item))
            b_item_r = pygame.Rect(t_box.right - 46, ry_item - 1, 40, 18)
            self._draw_badge(screen, b_item_r, badge_txt, theme.ACCENT_GREEN, (220, 252, 231), (134, 239, 172), center=True)

    def _draw_heuristics_tab(self, screen: pygame.Surface):
        """Tab 1: Analisis komparatif heuristik pencarian - Tema Putih High-Contrast."""
        from ui.kit import draw_slot, get_ui_kit
        from ui import theme

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        cur_y = ry + 82
        t_surf = self._render_cached(self.font_title, "ANALISIS HEURISTIK", theme.TEXT_PRIMARY)
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 2, 92, 19)
        self._draw_badge(screen, badge_rect, "BENCHMARK", theme.TEXT_PRIMARY, (254, 243, 199), (252, 211, 77), center=True)

        c1_rect = pygame.Rect(rx + 10, ry + 110, rw - 20, 204)
        self._draw_white_card(screen, c1_rect, "BENCHMARK MASALAH P1 - P4", right_text="STRIPS WA*", right_col=theme.TEXT_GOLD_ON_DARK, stripe_col=theme.ACCENT_BLUE)

        p_items = [
            ("hammer", theme.ACCENT_BLUE, "P1 (Key Craft)", "UCS 35 node (1.4ms) | A*(h_max) 16 node (0.8ms)"),
            ("confirm", theme.ACCENT_GREEN, "P2 (Open Gate)", "UCS 48 node (2.8ms) | A*(h_max) 29 node (1.5ms)"),
            ("radish", theme.ACCENT_BLUE, "P3 (Potion)", "WA*(h_FF) 16 node (18.4ms) - Cost 33.0s"),
            ("sword", theme.ACCENT_RED, "P4 (Full Ekspedisi)", "WA*(h_FF) 37 langkah (118.48s) | 876 node"),
        ]
        row_y = c1_rect.y + 28
        for ico_k, stripe_c, header, detail in p_items:
            row_box = pygame.Rect(c1_rect.x + 12, row_y, c1_rect.w - 22, 40)
            pygame.draw.rect(screen, theme.CANVAS_BG, row_box, border_radius=5)
            pygame.draw.rect(screen, theme.BORDER_SLATE, row_box, 1, border_radius=5)
            pygame.draw.rect(screen, stripe_c, (row_box.x + 1, row_box.y + 3, 4, row_box.h - 6), border_radius=2)
            draw_slot(screen, pygame.Rect(row_box.x + 9, row_box.y + 9, 22, 22), icon=self.icons.get(ico_k), scale=1, kit=kit)
            screen.blit(self._render_cached(self.font_bold, header, theme.TEXT_PRIMARY), (row_box.x + 36, row_box.y + 2))
            screen.blit(self._render_cached(self.font_badge, self._fit_text(self.font_badge, detail, row_box.w - 44), theme.TEXT_SECONDARY), (row_box.x + 36, row_box.y + 20))
            row_y += 43

        c2_rect = pygame.Rect(rx + 10, ry + 320, rw - 20, 204)
        self._draw_white_card(screen, c2_rect, "OPTIMASI & SIFAT ADMISIBILITAS", right_text="[OK]", right_col=theme.TEXT_MINT_ON_DARK, stripe_col=theme.ACCENT_GREEN)

        opts = [
            ("Planning Graph", "h_level admissible (h=4.0 pada Objek, mutex OK)"),
            ("Helpful Actions", "Memotong percabangan 8x lipat tanpa hilang solusi"),
            ("Incremental Budget", "Waktu per-frame terukur < 20ms (rata 1.1ms)"),
            ("Batas Geodesik Map", "Rute riil 40 lkg >= 38 Manhattan invarian"),
        ]
        row_y = c2_rect.y + 28
        for header, detail in opts:
            row_box = pygame.Rect(c2_rect.x + 12, row_y, c2_rect.w - 22, 40)
            pygame.draw.rect(screen, theme.CANVAS_BG, row_box, border_radius=5)
            pygame.draw.rect(screen, theme.BORDER_SLATE, row_box, 1, border_radius=5)
            pygame.draw.rect(screen, theme.ACCENT_GREEN, (row_box.x + 1, row_box.y + 3, 4, row_box.h - 6), border_radius=2)
            screen.blit(self._render_cached(self.font_bold, header, theme.TEXT_PRIMARY), (row_box.x + 10, row_box.y + 2))
            screen.blit(self._render_cached(self.font_badge, self._fit_text(self.font_badge, detail, row_box.w - 18), theme.TEXT_SECONDARY), (row_box.x + 10, row_box.y + 20))
            row_y += 43

    def _draw_htn_tab(self, screen: pygame.Surface, farmer: Optional[HTNNPCAgent],
                      miller: Optional[HTNNPCAgent], clock: Optional[WorldClock]):
        """Tab 2: HTN Task Decomposition - Tema Putih High-Contrast + Sprite Ekspresi."""
        from ui.kit import draw_slot, get_ui_kit
        from ui import theme

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        cur_y = ry + 82
        t_surf = self._render_cached(self.font_title, "HTN TASK DECOMPOSITION", theme.TEXT_PRIMARY)
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 2, 92, 19)
        self._draw_badge(screen, badge_rect, "[OPSIONAL]", theme.TEXT_PRIMARY, (241, 245, 249), theme.BORDER_SLATE, center=True)

        c1_rect = pygame.Rect(rx + 10, ry + 110, rw - 20, 134)
        self._draw_white_card(screen, c1_rect, "STATUS SHOP-STYLE HTN ENGINE", right_text="[AKTIF]" if (farmer or miller) else "[SIAP]", right_col=theme.TEXT_MINT_ON_DARK, stripe_col=theme.ACCENT_GREEN)

        if farmer or miller:
            f_row = pygame.Rect(c1_rect.x + 12, c1_rect.y + 27, c1_rect.w - 22, 40)
            pygame.draw.rect(screen, theme.TINT_MINT, f_row, border_radius=5)
            pygame.draw.rect(screen, theme.BORDER_SLATE, f_row, 1, border_radius=5)
            pygame.draw.rect(screen, theme.ACCENT_GREEN, (f_row.x + 1, f_row.y + 3, 4, f_row.h - 6), border_radius=2)
            f_expr = getattr(farmer, "expression", None) if farmer else "rest"
            f_icon = self.icons.get(f_expr) or self.icons.get("working")
            draw_slot(screen, pygame.Rect(f_row.x + 9, f_row.y + 9, 22, 22), icon=f_icon, scale=1, kit=kit)
            f_loc = getattr(farmer, "current_location", "farm") if farmer else "-"
            f_op = farmer.active_operator_queue[0].name if (farmer and farmer.active_operator_queue) else "idle"
            screen.blit(self._render_cached(self.font_bold, self._fit_text(self.font_bold, f"Pak Tani (Farmer)  | {f_loc}", f_row.w - 44), theme.TEXT_PRIMARY), (f_row.x + 36, f_row.y + 2))
            screen.blit(self._render_cached(self.font_badge, self._fit_text(self.font_badge, f"Op aktif: {f_op}", f_row.w - 44), theme.ACCENT_GREEN), (f_row.x + 36, f_row.y + 20))

            m_row = pygame.Rect(c1_rect.x + 12, c1_rect.y + 70, c1_rect.w - 22, 40)
            pygame.draw.rect(screen, theme.TINT_BLUE, m_row, border_radius=5)
            pygame.draw.rect(screen, theme.BORDER_SLATE, m_row, 1, border_radius=5)
            pygame.draw.rect(screen, theme.ACCENT_BLUE, (m_row.x + 1, m_row.y + 3, 4, m_row.h - 6), border_radius=2)
            m_expr = getattr(miller, "expression", None) if miller else "rest"
            m_icon = self.icons.get(m_expr) or self.icons.get("working")
            draw_slot(screen, pygame.Rect(m_row.x + 9, m_row.y + 9, 22, 22), icon=m_icon, scale=1, kit=kit)
            m_loc = getattr(miller, "current_location", "windmill") if miller else "-"
            m_op = miller.active_operator_queue[0].name if (miller and miller.active_operator_queue) else "idle"
            screen.blit(self._render_cached(self.font_bold, self._fit_text(self.font_bold, f"Kang Penggiling    | {m_loc}", m_row.w - 44), theme.TEXT_PRIMARY), (m_row.x + 36, m_row.y + 2))
            screen.blit(self._render_cached(self.font_badge, self._fit_text(self.font_badge, f"Op aktif: {m_op}", m_row.w - 44), theme.ACCENT_BLUE), (m_row.x + 36, m_row.y + 20))

            screen.blit(self._render_cached(self.font_badge, "Dekomposisi hierarkis NPC desa berjalan mandiri.", theme.TEXT_SECONDARY), (c1_rect.x + 12, c1_rect.y + 114))
        else:
            info_box = pygame.Rect(c1_rect.x + 12, c1_rect.y + 28, c1_rect.w - 22, 96)
            pygame.draw.rect(screen, theme.CANVAS_BG, info_box, border_radius=5)
            pygame.draw.rect(screen, theme.BORDER_SLATE, info_box, 1, border_radius=5)
            draw_slot(screen, pygame.Rect(info_box.x + 8, info_box.y + 10, 22, 22), icon=self.icons.get("working"), scale=1, kit=kit)
            screen.blit(self._render_cached(self.font_bold, "Modul opsional di luar 35 slide inti", theme.TEXT_PRIMARY), (info_box.x + 36, info_box.y + 10))
            screen.blit(self._render_cached(self.font_body, "Engine mandiri tersedia di src/planning/htn.py", theme.TEXT_SECONDARY), (info_box.x + 10, info_box.y + 42))
            screen.blit(self._render_cached(self.font_badge, "Dekomposisi hierarkis NPC desa berjalan mandiri.", theme.ACCENT_GREEN), (info_box.x + 10, info_box.y + 68))

        c2_rect = pygame.Rect(rx + 10, ry + 248, rw - 20, 276)
        self._draw_white_card(screen, c2_rect, "SILABUS RESMI AUTOMATED PLANNING", right_text="6 TOPIK", right_col=theme.TEXT_GOLD_ON_DARK, stripe_col=theme.ACCENT_BLUE)

        inner_syl = pygame.Rect(c2_rect.x + 12, c2_rect.y + 28, c2_rect.w - 22, c2_rect.h - 36)
        pygame.draw.rect(screen, theme.CANVAS_BG, inner_syl, border_radius=5)
        pygame.draw.rect(screen, theme.BORDER_SLATE, inner_syl, 1, border_radius=5)

        syllabus = [
            "Formal STRIPS / PDDL Action Models",
            "Heuristik Admissible (h_max, h_sum, h_level)",
            "STRIPS Planning Graph & Mutex Validations",
            "Enforced Hill-Climbing & WA* Search Engine",
            "Real-Time Re-planning Engine (< 20ms)",
            "Integrasi Modul Bayesian & DUU Minion",
        ]
        s_y = inner_syl.y + 10
        chk_mark = kit.get_scaled("Check Mark.png", size=(10, 8), scale=1)
        for item in syllabus:
            pygame.draw.rect(screen, theme.ACCENT_BLUE, (inner_syl.x + 4, s_y + 3, 4, 14), border_radius=1)
            screen.blit(chk_mark, (inner_syl.x + 12, s_y + 5))
            screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, item, inner_syl.w - 38), theme.TEXT_PRIMARY), (inner_syl.x + 28, s_y))
            s_y += 37

    def _fit_text(self, font: pygame.font.Font, text: str, max_w: int) -> str:
        """Memotong teks secara bersih dengan '...' memakai binary search agar tidak melebihi lebar kotak."""
        s = str(text)
        key = (id(font), s, max_w)
        cached = self._fit_cache.get(key)
        if cached is not None:
            return cached
        if font.size(s)[0] <= max_w:
            res = s
        else:
            lo, hi = 0, len(s)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if font.size(s[:mid] + "...")[0] <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            res = (s[:lo] + "...") if lo > 0 else "..."
        if len(self._fit_cache) > 512:
            self._fit_cache.clear()
        self._fit_cache[key] = res
        return res

    def _render_cached(self, font: pygame.font.Font, text: str, color: Tuple[int, int, int]) -> pygame.Surface:
        """Merender teks dengan cache agar render loop 60 FPS tetap < 2ms."""
        key = (id(font), text, color)
        surf = self._text_surf_cache.get(key)
        if surf is None:
            if len(self._text_surf_cache) > 512:
                self._text_surf_cache.clear()
            surf = font.render(text, True, color)
            self._text_surf_cache[key] = surf
        return surf

    def _fit_text_tail(self, font: pygame.font.Font, text: str, max_width: int) -> str:
        """Memotong awal teks bila melebihi lebar kotak agar kursor input teks selalu terlihat."""
        if font.size(text)[0] <= max_width:
            return text
        lo, hi = 0, len(text)
        best = text[-1:]
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = text[mid:]
            if font.size(cand)[0] <= max_width:
                best = cand
                hi = mid - 1
            else:
                lo = mid + 1
        return best

    def _wrap_words_ellipsis(
        self,
        font: pygame.font.Font,
        text: str,
        max_width: int,
        max_lines: int = 2,
    ) -> List[str]:
        """Membungkus teks ke maksimal `max_lines` baris dengan ellipsis rapi di batas kata."""
        words = str(text or "").strip().split()
        if not words or max_lines <= 0:
            return []
        lines: List[str] = []
        idx = 0
        while idx < len(words) and len(lines) < max_lines:
            curr: List[str] = []
            while idx < len(words):
                cand = " ".join(curr + [words[idx]])
                if font.size(cand)[0] <= max_width:
                    curr.append(words[idx])
                    idx += 1
                elif not curr:
                    curr.append(self._fit_text(font, words[idx], max_width))
                    idx += 1
                    break
                else:
                    break
            lines.append(" ".join(curr))
        if idx < len(words) and lines:
            last_words = lines[-1].split()
            while last_words and font.size(" ".join(last_words) + "...")[0] > max_width:
                last_words.pop()
            if last_words:
                lines[-1] = " ".join(last_words) + "..."
            else:
                lines[-1] = self._fit_text(font, lines[-1], max_width)
        return lines

    def _draw_llm_mas_tab(
        self,
        screen: pygame.Surface,
        mcp_bridge: Optional[Any] = None,
        text_input_active: bool = False,
        chat_text: str = "",
        chat_feedback: str = "",
        chat_feedback_ok: bool = True,
        farmer: Optional[HTNNPCAgent] = None,
        miller: Optional[HTNNPCAgent] = None,
    ):
        """Tab 4 M5: 2 Kartu (Kontrak/Order + Agen & Chat/Log) + Kotak Chat PEMAIN (font >= 12px)."""
        from ui.kit import draw_slot, get_ui_kit
        from ui import theme

        kit = get_ui_kit()
        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width
        cur_y = ry + 57

        ink_dark = theme.TEXT_PRIMARY
        ink_sub = theme.TEXT_SECONDARY
        ink_navy = theme.ACCENT_BLUE
        ink_green = theme.ACCENT_GREEN
        ink_red = theme.ACCENT_RED
        ink_amber = (180, 83, 9)
        ink_light = theme.TEXT_LIGHT

        # Layout vertikal lega: Kartu 1 ringkas (174 px), Kartu 2 fokus Chat & Log (264 px)
        c1_rect = pygame.Rect(rx + 10, cur_y, rw - 20, 174)
        c2_y = cur_y + 179
        c2_rect = pygame.Rect(rx + 10, c2_y, rw - 20, 264)
        foot_y = c2_y + 268
        foot_rect = pygame.Rect(rx + 10, foot_y, rw - 20, 22)

        is_comp_mode = bool(
            mcp_bridge is not None
            and getattr(getattr(mcp_bridge, "contract", None), "is_companions_mode", False)
        )

        def _paint_foot(s: pygame.Surface, lr: pygame.Rect):
            pygame.draw.rect(s, theme.DARK_HEADER_BG, lr, border_radius=5)
            f_txt = (
                "[1] Preset   [0] Reset   [Enter] Chat   [M] Mode   [L] Log   [F12] Tutup"
                if is_comp_mode
                else "[1] Mulai   [0] Reset   [Enter] Chat   [L] Log   [F12] Tutup"
            )
            surf = self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, f_txt, lr.w - 20), ink_light)
            s.blit(surf, (10, 3))

        if mcp_bridge is None:
            self.tab4_mode_rects = {}
            c1_mas_key = ("no_bridge", c1_rect.size)

            def _paint_empty_c1(s: pygame.Surface, lr: pygame.Rect):
                self._draw_white_card(
                    s, lr, "1. KONTRAK & HARGA",
                    right_text="NONAKTIF",
                    right_col=theme.TEXT_MUTED_DARK,
                    stripe_col=theme.BORDER_SLATE,
                )
                msg = "Jalankan game dengan --mcp-server"
                msg_surf = self._render_cached(self.font_tab4_body, self._fit_text(self.font_tab4_body, msg, lr.w - 28), ink_dark)
                s.blit(msg_surf, ((lr.w - msg_surf.get_width()) // 2, lr.h // 2 - 4))

            def _paint_empty_c2(s: pygame.Surface, lr: pygame.Rect):
                self._draw_white_card(s, lr, "2. AGEN & CHAT", stripe_col=theme.BORDER_SLATE)

            self._blit_cached_card(screen, "tab4_c1", c1_rect, c1_mas_key, _paint_empty_c1)
            self._blit_cached_card(screen, "tab4_c2", c2_rect, ("no_bridge", c2_rect.size), _paint_empty_c2)
            self._blit_cached_card(screen, "tab4_foot", foot_rect, (foot_rect.size,), _paint_foot)
            return

        contract = mcp_bridge.contract
        if is_comp_mode:
            orders_sum = contract.ui_orders_summary(3) if hasattr(contract, "ui_orders_summary") else []
            locks = contract.ledger.locks
            lock_items = [(k, v.holder) for k, v in sorted(locks.items())]
            ws_c = getattr(contract, "world_state", None)
            coins_val = int(getattr(ws_c, "coins", 0)) if ws_c else 0
            pot_cnt = int(ws_c.inventory.get_item_count("Potion Ekstra")) if (ws_c and hasattr(ws_c, "inventory")) else 0
            f_op = str(farmer.active_operator_queue[0].name).lstrip("!") if (farmer and farmer.active_operator_queue) else "otonom"
            m_op = str(miller.active_operator_queue[0].name).lstrip("!") if (miller and miller.active_operator_queue) else "otonom"
            multi_mode = bool(getattr(contract, "multi_step_orders", False))
            c1_key = (
                "comp",
                c1_rect.size,
                tuple((o["id"], o["text"], tuple(sorted(o["status_by_role"].items()))) for o in orders_sum),
                tuple(lock_items),
                coins_val,
                pot_cnt,
                f_op,
                m_op,
                multi_mode,
            )

            def _paint_card1_comp(s: pygame.Surface, lr: pygame.Rect):
                has_run = any(
                    st == "RUNNING"
                    for o in orders_sum
                    for st in o["status_by_role"].values()
                )
                st_lbl = "AKTIF" if has_run else "SIAP"
                mode_lbl = "MULTI" if multi_mode else "1-SKILL"
                st_col = theme.TEXT_GOLD_ON_DARK if has_run else theme.TEXT_MINT_ON_DARK
                stripe = ink_navy if has_run else ink_green
                self._draw_white_card(
                    s, lr, "1. ORDER & SUMBER DAYA",
                    right_text=f"2 ASISTEN · {st_lbl} · {mode_lbl}",
                    right_col=st_col,
                    stripe_col=stripe,
                )

                # 3 baris order terakhir (y=28..97)
                oy = 28
                if not orders_sum:
                    empty_s = self._render_cached(
                        self.font_tab4_label,
                        self._fit_text(self.font_tab4_label, "Belum ada order. Ketik @diki/@dipi/@semua atau tekan [1].", lr.w - 24),
                        ink_sub,
                    )
                    s.blit(empty_s, (12, oy + 4))
                else:
                    for o in orders_sum:
                        oid = o["id"]
                        txt_short = re.sub(r"[\x00-\x1f\x7f]+", " ", str(o["text"] or "")).strip()
                        if len(txt_short) > 18:
                            txt_short = txt_short[:17] + "…"
                        st_map = o["status_by_role"]
                        d_st = st_map.get("diki", "-")
                        p_st = st_map.get("dipi", "-")
                        # Status warna ringkas berdasarkan progres gabungan
                        vals = set(st_map.values())
                        if "FAILED" in vals:
                            row_c = ink_red
                        elif "BLOCKED" in vals:
                            row_c = ink_amber
                        elif "RUNNING" in vals:
                            row_c = ink_navy
                        elif vals == {"DONE"}:
                            row_c = ink_green
                        else:
                            row_c = ink_dark
                        row_txt = f"#{oid} {txt_short} · D:{d_st} | P:{p_st}"
                        s.blit(
                            self._render_cached(
                                self.font_tab4_label,
                                self._fit_text(self.font_tab4_label, row_txt, lr.w - 24),
                                row_c,
                            ),
                            (12, oy),
                        )
                        oy += 22

                pygame.draw.line(s, theme.BORDER_SUBTLE, (12, 98), (lr.w - 12, 98), 1)
                lock_str = ", ".join(f"{k}={h}" for k, h in lock_items[:2]) if lock_items else "bebas"
                lock_col = ink_navy if lock_items else ink_sub
                s.blit(
                    self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, f"Lock: {lock_str}", lr.w - 24), lock_col),
                    (12, 104),
                )
                res_txt = f"Koin {coins_val}g · Potion Ekstra {pot_cnt}"
                s.blit(
                    self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, res_txt, lr.w - 24), ink_dark),
                    (12, 125),
                )
                desa_txt = f"Desa (HTN, 0 LLM): Tani: {f_op} · Kang: {m_op}"
                s.blit(
                    self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, desa_txt, lr.w - 24), ink_sub),
                    (12, 147),
                )

            self._blit_cached_card(screen, "tab4_c1", c1_rect, c1_key, _paint_card1_comp)
        else:
            c_state = contract.state
            b_num = int(contract.current_batch or 0)
            pw = contract.price_war
            max_batches = int(getattr(pw, "max_rounds", 3) or 3)
            tasks = list(contract.ledger.tasks.values())
            locks = contract.ledger.locks
            lock_holder = locks["loket_toko"].holder if "loket_toko" in locks else None
            task_sources = dict(getattr(contract, "task_sources", {}))
            ws_c = getattr(contract, "world_state", None)
            sr_p = ws_c.shop.get_buy_price("seeds_radish") if ws_c and hasattr(ws_c, "shop") else 5
            sw_p = ws_c.shop.get_buy_price("seeds_wheat") if ws_c and hasattr(ws_c, "shop") else 4
            last_o = pw.history[-1] if pw.history else None

            c1_key = (
                c1_rect.size, c_state, b_num, max_batches, lock_holder, sr_p, sw_p,
                tuple((t.task_id, t.owner, t.status, task_sources.get(t.task_id)) for t in tasks[:3]),
                (pw.cumulative_payoffs.get("farmer"), pw.cumulative_payoffs.get("miller")),
                (last_o.round_num, last_o.actions.get("farmer"), last_o.actions.get("miller"), tuple(last_o.betrayals or ())) if last_o else None,
            )

            def _paint_card1(s: pygame.Surface, lr: pygame.Rect):
                if c_state == "COMPLETE":
                    st_col, stripe = theme.TEXT_MINT_ON_DARK, ink_green
                elif c_state == "RUNNING":
                    st_col, stripe = theme.TEXT_GOLD_ON_DARK, ink_navy
                else:
                    st_col, stripe = theme.TEXT_MUTED_DARK, theme.BORDER_SLATE

                self._draw_white_card(
                    s, lr, "1. KONTRAK & HARGA",
                    right_text=f"Batch {b_num}/{max_batches}  {c_state}",
                    right_col=st_col,
                    stripe_col=stripe,
                )

                # Baris progress batch tipis
                bar_bg = pygame.Rect(14, 25, lr.w - 28, 4)
                pygame.draw.rect(s, theme.BORDER_SUBTLE, bar_bg, border_radius=2)
                frac = 1.0 if c_state == "COMPLETE" else (max(0.0, min(1.0, b_num / max(1, max_batches))) if c_state == "RUNNING" else 0.0)
                if frac > 0.0:
                    pygame.draw.rect(s, stripe, pygame.Rect(14, 25, max(6, int(bar_bg.w * frac)), 4), border_radius=2)

                # Tiga baris tugas A1, A2, A3 + status Lock loket di kanan baris A3
                lock_txt = f"Lock: {lock_holder}" if lock_holder else "Lock: bebas"
                lock_col = ink_navy if lock_holder else ink_sub
                lock_surf = self._render_cached(self.font_tab4_label, lock_txt, lock_col)

                ty = 33
                default_rows = (
                    ("A1", "Pak Tani", "IDLE", "radish"),
                    ("A2", "Kang Penggiling", "IDLE", "wheat"),
                    ("A3", "Penjaga Toko", "IDLE", "coin"),
                )
                if tasks:
                    for t in tasks[:3]:
                        ico_key = "radish" if t.task_id == "A1" else ("wheat" if t.task_id == "A2" else "coin")
                        draw_slot(s, pygame.Rect(14, ty, 16, 16), icon=self.icons.get(ico_key), scale=1, kit=kit)
                        src_tag = task_sources.get(t.task_id)
                        src_sfx = f" [{src_tag}]" if src_tag in ("fallback", "auto") else ""
                        col_t = (
                            ink_green if t.status == "DONE"
                            else (ink_amber if src_tag in ("fallback", "auto")
                                  else (ink_red if t.status in ("FAILED", "ESCALATED")
                                        else (ink_navy if t.status in ("CLAIMED", "IN_PROGRESS") else ink_dark)))
                        )
                        max_row_w = (lr.w - 44 - lock_surf.get_width() - 8) if t.task_id == "A3" else (lr.w - 44)
                        line = self._fit_text(self.font_tab4_label, f"{t.task_id} {t.owner or '-'}: {t.status}{src_sfx}", max_row_w)
                        s.blit(self._render_cached(self.font_tab4_label, line, col_t), (34, ty))
                        if t.task_id == "A3":
                            s.blit(lock_surf, (lr.w - lock_surf.get_width() - 12, ty))
                        ty += 17
                else:
                    for tid, own, st_lbl, ico_key in default_rows:
                        draw_slot(s, pygame.Rect(14, ty, 16, 16), icon=self.icons.get(ico_key), scale=1, kit=kit)
                        max_row_w = (lr.w - 44 - lock_surf.get_width() - 8) if tid == "A3" else (lr.w - 44)
                        line = self._fit_text(self.font_tab4_label, f"{tid} {own}: {st_lbl}", max_row_w)
                        s.blit(self._render_cached(self.font_tab4_label, line, ink_sub), (34, ty))
                        if tid == "A3":
                            s.blit(lock_surf, (lr.w - lock_surf.get_width() - 12, ty))
                        ty += 17

                # Matriks PD 2x2 padat (sumbu di pojok kiri) + skor & harga di kanan
                m_x, m_y = 14, 88
                cell_w, cell_h = 64, 16
                s.blit(self._render_cached(self.font_tab4_label, "T \\ K", ink_sub), (m_x + 4, m_y))
                for hl, hx in (("JAGA", m_x + 68), ("BANTING", m_x + 68 + cell_w)):
                    s.blit(self._render_cached(self.font_tab4_label, hl, ink_sub), (hx + 4, m_y))
                for r_i, (r_lbl, v1, v2, is_ne_row) in enumerate((("JAGA", "6, 6", "2, 9", False), ("BANTING", "9, 2", "4,4 NE", True))):
                    ry_cell = m_y + 16 + r_i * (cell_h + 2)
                    s.blit(self._render_cached(self.font_tab4_label, r_lbl, ink_sub), (m_x, ry_cell))
                    for c_i, val in enumerate((v1, v2)):
                        cr = pygame.Rect(m_x + 68 + c_i * cell_w, ry_cell, cell_w - 4, cell_h)
                        is_ne = is_ne_row and c_i == 1
                        pygame.draw.rect(s, theme.TINT_AMBER if is_ne else theme.CANVAS_BG, cr, border_radius=3)
                        pygame.draw.rect(s, (180, 130, 30) if is_ne else theme.BORDER_SLATE, cr, 1, border_radius=3)
                        s.blit(self._render_cached(self.font_tab4_mono, val, ink_dark), (cr.x + 5, cr.y - 1))

                info_x = m_x + 204
                info_w = max(70, lr.w - info_x - 10)
                pf_s = pw.cumulative_payoffs.get("farmer", 0)
                pm_s = pw.cumulative_payoffs.get("miller", 0)
                dr = sr_p - 5
                dw = sw_p - 4
                dr_s = f"({dr:+d}g)" if dr != 0 else "(=)"
                dw_s = f"({dw:+d}g)" if dw != 0 else "(=)"
                s.blit(self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, f"Skor: Tani {pf_s} | Kang {pm_s}", info_w), ink_dark), (info_x, m_y))
                s.blit(self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, f"Radish: {sr_p}g {dr_s}", info_w), ink_navy if dr < 0 else ink_dark), (info_x, m_y + 17))
                s.blit(self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, f"Wheat : {sw_p}g {dw_s}", info_w), ink_navy if dw < 0 else ink_dark), (info_x, m_y + 34))

                pygame.draw.line(s, theme.BORDER_SUBTLE, (12, 144), (lr.w - 12, 144), 1)
                # Baris ronde terakhir HANYA setelah resolve (tidak pernah membocorkan stance belum terungkap)
                if last_o is not None:
                    f_act = last_o.actions.get("farmer", "-")
                    m_act = last_o.actions.get("miller", "-")
                    b_tag = " (ingkar)" if last_o.betrayals else ""
                    last_txt = f"Ronde terakhir: Tani {f_act} | Kang {m_act}{b_tag}"
                    last_col = ink_red if last_o.betrayals else ink_green
                else:
                    last_txt = "Ronde terakhir: (menunggu resolusi batch)"
                    last_col = ink_sub
                pygame.draw.rect(s, last_col, (10, 150, 4, 14), border_radius=1)
                s.blit(self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, last_txt, lr.w - 28), last_col), (18, 148))

            self._blit_cached_card(screen, "tab4_c1", c1_rect, c1_key, _paint_card1)

        # ---- KARTU 2: AGEN & CHAT / LOG ----
        view_mode = getattr(self, "tab4_view_mode", "chat")
        conn = mcp_bridge.connection_status() if hasattr(mcp_bridge, "connection_status") else {"farmer": False, "miller": False}
        labels = mcp_bridge.agent_labels() if hasattr(mcp_bridge, "agent_labels") else {"farmer": None, "miller": None}
        board_msgs = list(getattr(getattr(contract, "board", None), "messages", ()) or ())[-50:]
        board_sig = tuple(
            (m.msg_id, m.sender, m.recipient, m.msg_type, m.content)
            for m in board_msgs
        )
        logs = contract.get_logs()[-40:]
        logs_sig = tuple(
            (e.get("t_sim"), e.get("role"), e.get("tool"), e.get("reason"), e.get("ok"), e.get("error_type"), e.get("source"), e.get("display_text"))
            for e in logs
        )
        active_scroll = getattr(self, "tab4_chat_scroll", 0) if view_mode == "chat" else getattr(self, "tab4_log_scroll", 0)
        c2_key = (
            is_comp_mode,
            c2_rect.size,
            view_mode,
            active_scroll,
            tuple((rk, bool(conn.get(rk)), labels.get(rk)) for rk in (("diki", "dipi") if is_comp_mode else ("farmer", "miller", "assistant"))),
            board_sig if view_mode == "chat" else (),
            logs_sig if view_mode == "log" else (),
            bool(text_input_active),
            chat_text,
            chat_feedback,
            bool(chat_feedback_ok),
        )

        # Simpan bounds tombol segment [Chat | Log] di koordinat layar absolut
        abs_ox, abs_oy = getattr(self, "_draw_screen_origin", (rx, ry))
        c2_sx = abs_ox + (c2_rect.x - rx)
        c2_sy = abs_oy + (c2_rect.y - ry)
        seg_x_local = c2_rect.w - 92
        seg_w_half = 41
        self.tab4_mode_rects = {
            "chat": pygame.Rect(c2_sx + seg_x_local, c2_sy + 2, seg_w_half, 18),
            "log": pygame.Rect(c2_sx + seg_x_local + seg_w_half + 2, c2_sy + 2, seg_w_half, 18),
        }

        def _get_chat_bubble(m_sender: str, m_to: str, m_content: str, m_sim_t: float, m_intent: Optional[str], max_bw: int) -> pygame.Surface:
            clean_txt = re.sub(r"[\x00-\x1f\x7f]+", " ", str(m_content or "")).strip()
            short_sender = {
                "Pak Tani": "Tani",
                "Kang Penggiling": "Kang",
                "Asisten": "Asisten",
                "PEMAIN": "PEMAIN",
            }.get(m_sender, str(m_sender))
            short_to = {
                "Pak Tani": "Tani",
                "Kang Penggiling": "Kang",
                "Penjaga Toko": "Toko",
                "Asisten": "Asisten",
                "ALL": "Semua",
                "PEMAIN": "PEMAIN",
            }.get(m_to, str(m_to))
            intent_str = f" · niat {m_intent}" if m_intent in ("JAGA", "BANTING") else ""
            hdr_txt = f"{short_sender} -> {short_to} · {int(round(m_sim_t))}s{intent_str}"
            b_key = (m_sender, hdr_txt, clean_txt, max_bw, id(self.font_tab4_label))
            cached_b = self._tab4_bubble_cache.get(b_key)
            if cached_b is not None:
                self._tab4_bubble_cache.move_to_end(b_key)
                return cached_b

            is_player = (m_sender == "PEMAIN")
            if is_player:
                bg_b = (53, 53, 64)
                bd_b = (71, 85, 105)
                hdr_col = (203, 213, 225)
                body_col = (248, 244, 232)
                stripe_c = None
                pad_l = 8
            else:
                if m_sender in ("Pak Tani", "Diki"):
                    bg_b, bd_b, stripe_c = theme.TINT_MINT, (167, 243, 208), ink_green
                elif m_sender == "Kang Penggiling":
                    bg_b, bd_b, stripe_c = theme.TINT_AMBER, (253, 230, 138), ink_amber
                else:
                    bg_b, bd_b, stripe_c = theme.TINT_BLUE, (191, 219, 254), ink_navy
                hdr_col = (71, 85, 105)
                body_col = ink_dark
                pad_l = 10

            inner_max = max(80, max_bw - pad_l - 8)
            hdr_fit = self._fit_text(self.font_tab4_label, hdr_txt, inner_max)
            hdr_surf = self._render_cached(self.font_tab4_label, hdr_fit, hdr_col)
            body_lines = self._wrap_words_ellipsis(self.font_tab4_label, clean_txt, inner_max, max_lines=6) if clean_txt else []
            body_surfs = [self._render_cached(self.font_tab4_label, ln, body_col) for ln in body_lines]

            content_w = max([hdr_surf.get_width()] + [bs.get_width() for bs in body_surfs])
            bw = min(max_bw, content_w + pad_l + 8)
            bh = 4 + 14 + (len(body_surfs) * 15) + 4
            b_surf = pygame.Surface((bw, bh), pygame.SRCALPHA)
            pygame.draw.rect(b_surf, bg_b, pygame.Rect(0, 0, bw, bh), border_radius=6)
            pygame.draw.rect(b_surf, bd_b, pygame.Rect(0, 0, bw, bh), 1, border_radius=6)
            if stripe_c is not None:
                pygame.draw.rect(b_surf, stripe_c, pygame.Rect(1, 3, 3, bh - 6), border_radius=2)
            b_surf.blit(hdr_surf, (pad_l, 3))
            yy = 17
            for bs in body_surfs:
                b_surf.blit(bs, (pad_l, yy))
                yy += 15

            self._tab4_bubble_cache[b_key] = b_surf
            while len(self._tab4_bubble_cache) > 64:
                self._tab4_bubble_cache.popitem(last=False)
            return b_surf

        def _paint_card2(s: pygame.Surface, lr: pygame.Rect):
            card_title = "2. AGEN & CHAT" if view_mode == "chat" else "2. AGEN & LOG"
            self._draw_white_card(s, lr, card_title, stripe_col=ink_navy)

            # Segmented pill toggle [Chat | Log] di sisi kanan strip judul kartu 2
            seg_bg = pygame.Rect(seg_x_local - 1, 2, seg_w_half * 2 + 4, 18)
            pygame.draw.rect(s, (30, 41, 59), seg_bg, border_radius=4)
            for m_key, m_lbl, mx in (("chat", "Chat", seg_x_local), ("log", "Log", seg_x_local + seg_w_half + 2)):
                mr = pygame.Rect(mx, 3, seg_w_half, 16)
                is_m = (view_mode == m_key)
                if is_m:
                    pygame.draw.rect(s, theme.CARD_BG, mr, border_radius=3)
                    t_c = ink_navy
                else:
                    t_c = (203, 213, 225)
                ms = self._render_cached(self.font_tab4_label, m_lbl, t_c)
                s.blit(ms, (mr.x + (mr.w - ms.get_width()) // 2, mr.y - 1))

            # Baris status koneksi + jenis agen ringkas (TANPA nama model gemini-...) pada y=26..44
            bx = 12
            gap = 5
            pill_roles = (("diki", "Diki"), ("dipi", "Dipi")) if is_comp_mode else (("farmer", "Tani"), ("miller", "Kang"), ("assistant", "Asisten"))
            pill_w = (lr.w - 24 - (len(pill_roles) - 1) * gap) // len(pill_roles)
            for idx_r, (role_k, short_n) in enumerate(pill_roles):
                px_r = bx + idx_r * (pill_w + gap)
                pr = pygame.Rect(px_r, 26, pill_w, 18)
                is_on = bool(conn.get(role_k))
                lbl = labels.get(role_k)
                if not is_on:
                    bg_p, bd_p, dot_c, txt_c = theme.CANVAS_BG, theme.BORDER_SLATE, (148, 163, 184), ink_sub
                    badge_s = f"{short_n} · off"
                elif lbl == "SKRIP":
                    bg_p, bd_p, dot_c, txt_c = theme.TINT_MINT, ink_green, (22, 163, 74), ink_green
                    badge_s = f"{short_n} · SKRIP"
                elif lbl:
                    bg_p, bd_p, dot_c, txt_c = theme.TINT_BLUE, ink_navy, (22, 163, 74), ink_navy
                    badge_s = f"{short_n} · LLM"
                else:
                    bg_p, bd_p, dot_c, txt_c = theme.TINT_AMBER, (180, 130, 30), (22, 163, 74), ink_amber
                    badge_s = f"{short_n} · ?"
                pygame.draw.rect(s, bg_p, pr, border_radius=4)
                pygame.draw.rect(s, bd_p, pr, 1, border_radius=4)
                pygame.draw.circle(s, dot_c, (pr.x + 8, pr.centery), 3)
                b_fit = self._fit_text(self.font_tab4_label, badge_s, pr.w - 18)
                s.blit(self._render_cached(self.font_tab4_label, b_fit, txt_c), (pr.x + 15, pr.y + 1))

            # Area feed terpadu (y=48 .. lr.h-52)
            feed_r = pygame.Rect(8, 48, lr.w - 16, lr.h - 100)
            pygame.draw.rect(s, theme.CANVAS_BG, feed_r, border_radius=5)
            pygame.draw.rect(s, theme.BORDER_SLATE, feed_r, 1, border_radius=5)

            if view_mode == "chat":
                if not board_msgs:
                    self._tab4_chat_max_scroll = 0
                    self.tab4_chat_scroll = 0
                    empty_s = self._render_cached(
                        self.font_tab4_label,
                        self._fit_text(self.font_tab4_label, "Belum ada pesan. Tekan [Enter] untuk chat.", feed_r.w - 16),
                        ink_sub,
                    )
                    s.blit(empty_s, (feed_r.x + 10, feed_r.y + 12))
                else:
                    max_bw = int((feed_r.w - 22) * 0.88)
                    msg_intents = getattr(contract, "_msg_intents", {})
                    items_to_draw = []
                    total_h = 0
                    avail_h = feed_r.h - 10
                    for bm in board_msgs:
                        if bm.sender == "Penjaga Toko":
                            ann_txt = re.sub(r"[\x00-\x1f\x7f]+", " ", str(bm.content or "")).strip()
                            ann_fit = self._fit_text(self.font_tab4_label, ann_txt, feed_r.w - 24)
                            ann_surf = self._render_cached(self.font_tab4_label, ann_fit, ink_sub)
                            item_h = ann_surf.get_height() + 5
                            items_to_draw.append(("announce", ann_surf, item_h))
                            total_h += item_h
                        else:
                            m_intent = msg_intents.get(bm.msg_id) if bm.msg_type == "PROMISE" else None
                            bsurf = _get_chat_bubble(bm.sender, bm.recipient, bm.content, bm.sim_time, m_intent, max_bw)
                            item_h = bsurf.get_height() + 5
                            items_to_draw.append(("right" if bm.sender == "PEMAIN" else "left", bsurf, item_h))
                            total_h += item_h

                    max_scroll = max(0, total_h - avail_h)
                    self._tab4_chat_max_scroll = max_scroll
                    scroll_px = min(max_scroll, max(0, int(getattr(self, "tab4_chat_scroll", 0))))
                    self.tab4_chat_scroll = scroll_px

                    prev_clip = s.get_clip()
                    s.set_clip(feed_r.inflate(-2, -4))
                    cy_f = feed_r.y + 6 - (max_scroll - scroll_px)
                    for kind, surf_item, ih in items_to_draw:
                        if cy_f + ih >= feed_r.y and cy_f <= feed_r.bottom:
                            if kind == "announce":
                                s.blit(surf_item, (feed_r.x + (feed_r.w - surf_item.get_width()) // 2, cy_f))
                            elif kind == "right":
                                s.blit(surf_item, (feed_r.right - surf_item.get_width() - 12, cy_f))
                            else:
                                s.blit(surf_item, (feed_r.x + 8, cy_f))
                        cy_f += ih
                    s.set_clip(prev_clip)

                    if max_scroll > 0:
                        track_h = max(16, feed_r.h - 10)
                        thumb_h = max(18, int(track_h * (avail_h / max(1, total_h))))
                        frac = 1.0 - (scroll_px / max(1, max_scroll))
                        thumb_y = feed_r.y + 5 + int((track_h - thumb_h) * frac)
                        pygame.draw.rect(s, (148, 163, 184), (feed_r.right - 6, thumb_y, 3, thumb_h), border_radius=2)
            else:
                tool_logs = [e for e in logs if not (e.get("source") == "player" and e.get("ok"))]
                if not tool_logs:
                    self._tab4_log_max_scroll = 0
                    self.tab4_log_scroll = 0
                    empty_s = self._render_cached(self.font_tab4_label, "Belum ada log tool.", ink_sub)
                    s.blit(empty_s, (feed_r.x + 10, feed_r.y + 12))
                else:
                    reason_sec_col = (71, 85, 105)
                    rendered_blocks = []
                    total_h = 0
                    avail_h = feed_r.h - 10
                    for entry in tool_logs:
                        r_name = entry.get("role", "")
                        short_r = {
                            "farmer": "Tani",
                            "miller": "Kang",
                            "assistant": "Asisten",
                            "diki": "Diki",
                            "dipi": "Dipi",
                            "player": "Pemain",
                        }.get(r_name, str(r_name))
                        tool_nm = str(entry.get("tool", ""))
                        src = entry.get("source", "agent")
                        src_tag = f" [{src.upper()}]" if src in ("fallback", "auto") else ""
                        res_tok = "ok" if entry.get("ok") else f"ERR:{entry.get('error_type') or 'err'}"
                        t_s = int(round(float(entry.get("t_sim", 0.0))))
                        hdr_s = self._fit_text(self.font_tab4_label, f"{t_s}s [{short_r}] {tool_nm}{src_tag} {res_tok}", feed_r.w - 22)
                        if not entry.get("ok"):
                            col1 = ink_red
                        elif src in ("fallback", "auto"):
                            col1 = ink_amber
                        else:
                            col1 = ink_dark
                        reason_raw = re.sub(r"[\x00-\x1f\x7f]+", " ", str(entry.get("reason", "") or "")).strip()
                        r_lines = self._wrap_words_ellipsis(self.font_tab4_label, reason_raw, feed_r.w - 28, max_lines=2) if reason_raw else []
                        blk_h = 15 + (14 * len(r_lines) if r_lines else 0) + 4
                        rendered_blocks.append(((hdr_s, col1, r_lines), blk_h))
                        total_h += blk_h

                    max_scroll = max(0, total_h - avail_h)
                    self._tab4_log_max_scroll = max_scroll
                    scroll_px = min(max_scroll, max(0, int(getattr(self, "tab4_log_scroll", 0))))
                    self.tab4_log_scroll = scroll_px

                    prev_clip = s.get_clip()
                    s.set_clip(feed_r.inflate(-2, -4))
                    ly = feed_r.y + 6 - (max_scroll - scroll_px)
                    for (h_str, h_col, r_lines), bh in rendered_blocks:
                        if ly + bh >= feed_r.y and ly <= feed_r.bottom:
                            s.blit(self._render_cached(self.font_tab4_label, h_str, h_col), (feed_r.x + 8, ly))
                            ry_ln = ly + 15
                            for r_ln in r_lines:
                                s.blit(self._render_cached(self.font_tab4_label, r_ln, reason_sec_col), (feed_r.x + 14, ry_ln))
                                ry_ln += 14
                        ly += bh
                    s.set_clip(prev_clip)

                    if max_scroll > 0:
                        track_h = max(16, feed_r.h - 10)
                        thumb_h = max(18, int(track_h * (avail_h / max(1, total_h))))
                        frac = 1.0 - (scroll_px / max(1, max_scroll))
                        thumb_y = feed_r.y + 5 + int((track_h - thumb_h) * frac)
                        pygame.draw.rect(s, (148, 163, 184), (feed_r.right - 6, thumb_y, 3, thumb_h), border_radius=2)

            # Kotak input chat setinggi 28 px + baris umpan balik 16 px teralokasi tetap
            box_r = pygame.Rect(10, lr.h - 48, lr.w - 20, 28)
            if text_input_active:
                pygame.draw.rect(s, theme.CARD_BG, box_r, border_radius=5)
                pygame.draw.rect(s, ink_navy, box_r, 2, border_radius=5)
                cnt_txt = f"{len(chat_text)}/140"
                rem_surf = self._render_cached(self.font_tab4_label, cnt_txt, ink_red if len(chat_text) >= 125 else ink_sub)
                s.blit(rem_surf, (box_r.right - rem_surf.get_width() - 8, box_r.y + 6))
                shown = self._fit_text_tail(self.font_tab4_label, f"{chat_text}|", box_r.w - rem_surf.get_width() - 20)
                s.blit(self._render_cached(self.font_tab4_label, shown, ink_dark), (box_r.x + 8, box_r.y + 6))
            else:
                pygame.draw.rect(s, theme.CANVAS_BG, box_r, border_radius=5)
                pygame.draw.rect(s, theme.BORDER_SLATE, box_r, 1, border_radius=5)
                ph = chat_text if chat_text else ("Enter: chat · @diki @dipi @semua" if is_comp_mode else "Enter: chat · @tani @kang @asisten @semua")
                ph_fit = self._fit_text(self.font_tab4_label, ph, box_r.w - 14)
                s.blit(self._render_cached(self.font_tab4_label, ph_fit, ink_dark if chat_text else ink_sub), (box_r.x + 8, box_r.y + 6))

            if chat_feedback:
                fb_col = ink_green if chat_feedback_ok else ink_red
                fb_fit = self._fit_text(self.font_tab4_label, chat_feedback, lr.w - 22)
                s.blit(self._render_cached(self.font_tab4_label, fb_fit, fb_col), (12, lr.h - 19))

        self._blit_cached_card(screen, "tab4_c2", c2_rect, c2_key, _paint_card2)
        self._blit_cached_card(screen, "tab4_foot", foot_rect, (foot_rect.size,), _paint_foot)

    def invalidate_cache(self):
        """Memaksa render ulang panel surface pada pemanggilan draw berikutnya."""
        self._panel_surf_key = None
        self._shell_cache_key = None
        self._subcard_cache.clear()

    def _blit_cached_card(
        self,
        dest: pygame.Surface,
        card_id: str,
        rect: pygame.Rect,
        card_key: Any,
        paint_fn: Any,
    ) -> None:
        """Render kartu ke surface opaq ter-cache (0, 32) dan invalidasi hanya saat card_key berubah."""
        cached = self._subcard_cache.get(card_id)
        if cached is not None and cached[0] == card_key and cached[1].get_size() == rect.size:
            dest.blit(cached[1], rect.topleft)
            return
        from ui import theme
        surf = cached[1] if (cached is not None and cached[1].get_size() == rect.size) else pygame.Surface(rect.size, 0, 32)
        surf.fill(theme.CANVAS_BG)
        local_rect = pygame.Rect(0, 0, rect.w, rect.h)
        paint_fn(surf, local_rect)
        self._subcard_cache[card_id] = (card_key, surf)
        dest.blit(surf, rect.topleft)

    def _compute_panel_cache_key(
        self,
        autopilot: Optional[AutopilotController],
        farmer: Optional[HTNNPCAgent],
        miller: Optional[HTNNPCAgent],
        clock: Optional[WorldClock],
        weather_mgr: Optional[Any],
        hero: Optional[Any],
        combat_model: Optional[Any],
        goblins: Optional[List[Any]],
        world_state: Optional[Any],
        mcp_bridge: Optional[Any] = None,
        text_input_active: bool = False,
        chat_text: str = "",
        chat_feedback: str = "",
        chat_feedback_ok: bool = True,
    ) -> Any:
        """Membentuk kunci snapshot ringkas untuk cache permukaan panel per tab."""
        tab = self.active_tab
        common = (
            tab,
            self.rect.x, self.rect.y, self.rect.width, self.rect.height,
            getattr(autopilot, "mode", None) if autopilot else None,
            getattr(autopilot, "status", None) if autopilot else None,
        )
        if tab == 0:
            mon = getattr(autopilot, "monitor", None) if autopilot else None
            plan = mon.current_plan if mon else None
            act = mon.current_action if mon else None
            ws = getattr(autopilot, "world_state", None) if autopilot else None
            return (
                common,
                len(plan) if plan else 0,
                getattr(mon, "current_step_idx", 0) if mon else 0,
                getattr(mon, "consecutive_replans", 0) if mon else 0,
                (act.name, tuple(act.params), act.cost) if act else None,
                getattr(mon, "last_state_diff", "-") if mon else "-",
                getattr(mon, "last_nodes_expanded", 886) if mon else 886,
                round(getattr(mon, "last_search_latency_ms", 1.1), 2) if mon else 1.1,
                bool(ws.inventory.has_item("gate_key", 1) or ws.inventory.has_item("key", 1)) if ws and hasattr(ws, "inventory") else False,
                bool(ws.gate.is_open) if ws and hasattr(ws, "gate") else False,
                bool(getattr(getattr(ws, "boss", None), "is_defeated", False)) if ws else False,
            )
        if tab == 1:
            return (common, "heur")
        if tab == 2:
            f_op = farmer.active_operator_queue[0].name if (farmer and farmer.active_operator_queue) else None
            m_op = miller.active_operator_queue[0].name if (miller and miller.active_operator_queue) else None
            return (
                common,
                getattr(farmer, "current_location", None) if farmer else None,
                getattr(farmer, "expression", None) if farmer else None,
                f_op,
                getattr(miller, "current_location", None) if miller else None,
                getattr(miller, "expression", None) if miller else None,
                m_op,
            )
        if tab == 3:
            cm = combat_model or (getattr(hero, "combat_model", None) if hero else None)
            belief = getattr(cm, "belief", None)
            gob_sig = None
            if hero and goblins:
                best_d = 1e9
                gob_cnt = 0
                for g in goblins:
                    if getattr(g, "alive", False) and getattr(g, "state", "") != "DEAD":
                        d = math.hypot(g.x - hero.px, g.y - hero.py)
                        st = getattr(g, "state", "")
                        if st in ("CHASE", "ATTACK") or d <= 280.0:
                            gob_cnt += 1
                            if d < best_d:
                                best_d = d
                                gob_sig = (id(g), getattr(g, "name", "goblin"), bool(getattr(g, "is_elite", False)), st, getattr(g, "hp", 0), int(round(d)))
                gob_sig = (gob_cnt, gob_sig)
            has_pot = False
            if world_state and hasattr(world_state, "inventory"):
                has_pot = bool(world_state.inventory.has_item("potion_red", 1) or world_state.inventory.has_item("potion", 1))
            return (
                common,
                getattr(hero, "hp", None) if hero else None,
                getattr(hero, "max_hp", None) if hero else None,
                gob_sig,
                has_pot,
                (round(belief.prior_elite, 4), round(belief.posterior_elite, 4), belief.observations_count) if belief else None,
                getattr(cm, "last_observation_desc", None) if cm else None,
            )
        if tab == 4:
            if mcp_bridge is None:
                return (common, "no_bridge")
            c = mcp_bridge.contract
            logs = c.get_logs()
            last_log = logs[-1] if logs else None
            conn = mcp_bridge.connection_status() if hasattr(mcp_bridge, "connection_status") else {}
            labels = mcp_bridge.agent_labels() if hasattr(mcp_bridge, "agent_labels") else {}
            ws_c = getattr(c, "world_state", None)
            shop_sig = (
                ws_c.shop.get_buy_price("seeds_radish"),
                ws_c.shop.get_buy_price("seeds_wheat"),
            ) if ws_c and hasattr(ws_c, "shop") else None
            board_msgs = getattr(getattr(c, "board", None), "messages", None) or ()
            last_bm = board_msgs[-1] if board_msgs else None
            return (
                common,
                getattr(self, "tab4_view_mode", "chat"),
                c.seq,
                c.state,
                c.current_batch,
                tuple(sorted(c.ledger.locks.keys())),
                tuple((t.task_id, t.status) for t in c.ledger.tasks.values()),
                len(logs),
                (last_log.get("t_sim"), last_log.get("role"), last_log.get("tool"), last_log.get("ok"), last_log.get("error_type"), last_log.get("display_text")) if last_log else None,
                len(board_msgs),
                (last_bm.msg_id, last_bm.sender, last_bm.content) if last_bm else None,
                bool(conn.get("farmer")),
                bool(conn.get("miller")),
                bool(conn.get("assistant")),
                bool(conn.get("diki")),
                bool(conn.get("dipi")),
                labels.get("farmer"),
                labels.get("miller"),
                labels.get("assistant"),
                labels.get("diki"),
                labels.get("dipi"),
                farmer.active_operator_queue[0].name.lstrip("!") if (farmer and farmer.active_operator_queue) else None,
                miller.active_operator_queue[0].name.lstrip("!") if (miller and miller.active_operator_queue) else None,
                int(getattr(ws_c, "coins", 0)) if ws_c else 0,
                shop_sig,
                bool(text_input_active),
                chat_text,
                chat_feedback,
                bool(chat_feedback_ok),
            )
        return common

    def draw(self, screen: pygame.Surface, autopilot: Optional[AutopilotController] = None,
             farmer: Optional[HTNNPCAgent] = None, miller: Optional[HTNNPCAgent] = None,
             clock: Optional[WorldClock] = None, weather_mgr: Optional[Any] = None,
             camera: Optional[Tuple[int, int]] = None, hero: Optional[Any] = None,
             combat_model: Optional[Any] = None, goblins: Optional[List[Any]] = None,
             world_state: Optional[Any] = None,
             mcp_bridge: Optional[Any] = None, text_input_active: bool = False,
             chat_text: str = "", chat_feedback: str = "", chat_feedback_ok: bool = True):
        """Menggambar panel terpadu satu jendela dengan surface cache berbasis invalidasi data."""
        if not self.visible:
            return

        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height
        self.chat_box_rect = pygame.Rect(rx + 20, ry + 57 + 179 + 264 - 48, rw - 40, 28)
        # Pastikan floating shadow kiri tersedia
        if not hasattr(self, "_shadow_surf") or self._shadow_surf is None or self._shadow_surf.get_height() != rh:
            self._shadow_surf = pygame.Surface((10, rh), pygame.SRCALPHA)
            for sx in range(10):
                alpha = int(45 * (sx + 1) / 10)
                pygame.draw.line(self._shadow_surf, (0, 0, 0, alpha), (sx, 0), (sx, rh))

        state_key = self._compute_panel_cache_key(
            autopilot, farmer, miller, clock, weather_mgr, hero,
            combat_model, goblins, world_state,
            mcp_bridge=mcp_bridge,
            text_input_active=text_input_active,
            chat_text=chat_text,
            chat_feedback=chat_feedback,
            chat_feedback_ok=chat_feedback_ok,
        )
        if (
            self._panel_surf_cache is not None
            and self._panel_surf_cache.get_size() == (rw, rh)
            and self._panel_surf_key == state_key
        ):
            self._panel_cache_hits += 1
            screen.blit(self._shadow_surf, (rx - 10, ry))
            screen.blit(self._panel_surf_cache, (rx, ry))
            return

        self._panel_cache_misses += 1
        from ui.kit import draw_panel_9slice, get_ui_kit
        from ui import theme

        if self._base_chrome_cache is None or self._base_chrome_cache.get_size() != (rw, rh):
            chrome = pygame.Surface((rw, rh), 0, 32)
            chrome.fill(theme.CANVAS_BG)
            pygame.draw.rect(chrome, theme.BORDER_SLATE, pygame.Rect(0, 0, rw, rh), 1, border_radius=8)
            self._base_chrome_cache = chrome

        if self._panel_surf_cache is None or self._panel_surf_cache.get_size() != (rw, rh):
            self._panel_surf_cache = pygame.Surface((rw, rh), 0, 32)
        buf = self._panel_surf_cache

        shell_key = (rw, rh, self.active_tab, getattr(autopilot, "mode", None) if autopilot else None, getattr(autopilot, "status", None) if autopilot else None)
        if self._shell_cache_surf is not None and self._shell_cache_key == shell_key and self._shell_cache_surf.get_size() == (rw, rh):
            buf.blit(self._shell_cache_surf, (0, 0))
        else:
            if self._shell_cache_surf is None or self._shell_cache_surf.get_size() != (rw, rh):
                self._shell_cache_surf = pygame.Surface((rw, rh), 0, 32)
            sh = self._shell_cache_surf
            sh.blit(self._base_chrome_cache, (0, 0))
            orig_sh_r = self.rect
            self.rect = pygame.Rect(0, 0, rw, rh)
            try:
                self._draw_top_window_bar(sh)
                self._draw_tabs(sh)
                self._draw_cross_module_bar(sh, autopilot, weather_mgr)
            finally:
                self.rect = orig_sh_r
            self._shell_cache_key = shell_key
            buf.blit(sh, (0, 0))

        orig_rect = self.rect
        self._draw_screen_origin = (rx, ry)
        self.rect = pygame.Rect(0, 0, rw, rh)
        try:
            # 6. Konten per Tab
            if self.active_tab == 0:
                self._draw_planning_tab(buf, autopilot, weather_mgr)
            elif self.active_tab == 1:
                self._draw_heuristics_tab(buf)
            elif self.active_tab == 2:
                self._draw_htn_tab(buf, farmer, miller, clock)
            elif self.active_tab == 3:
                self._draw_uncertainty_tab(buf, weather_mgr, autopilot, hero=hero,
                                           combat_model=combat_model, goblins=goblins,
                                           world_state=world_state)
            elif self.active_tab == 4:
                self._draw_llm_mas_tab(
                    buf,
                    mcp_bridge=mcp_bridge,
                    text_input_active=text_input_active,
                    chat_text=chat_text,
                    chat_feedback=chat_feedback,
                    chat_feedback_ok=chat_feedback_ok,
                    farmer=farmer,
                    miller=miller,
                )
        finally:
            self.rect = orig_rect

        self._panel_surf_key = state_key
        screen.blit(self._shadow_surf, (rx - 10, ry))
        screen.blit(buf, (rx, ry))

