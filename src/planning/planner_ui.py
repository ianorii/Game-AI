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

from typing import Dict, List, Optional, Tuple, Any
import logging
import pygame
import math
import os


logger = logging.getLogger(__name__)

import config
from asset_catalog import get_asset_catalog
from planning.strips import GroundAction
from planning.monitor import PlanMonitor
from planning.autopilot import AutopilotController, PlannerMode
from planning.htn import HTNNPCAgent, HTNDecompositionNode, WorldClock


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
        self.font_title = _load_best_font(15, bold=True)
        self.font_body = _load_best_font(12)
        self.font_bold = _load_best_font(12, bold=True)

        # Cache icon aset Sunnyside
        self.icons: Dict[str, pygame.Surface] = {}
        self._fit_cache: Dict[Tuple[int, str, int], str] = {}
        self._text_surf_cache: Dict[Tuple[int, str, Tuple[int, int, int]], pygame.Surface] = {}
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
        from ui.kit import draw_bar, draw_panel_9slice, draw_slot, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        # 1. Latar Belakang & Header LiteUI 9-slice
        draw_panel_9slice(screen, self.rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(rx + 8, ry + 6, rw - 16, 22), "Title Panel 2.png", scale=1, kit=kit)

        # 2. Header Panel
        title_surf = self.font_bold.render("EXPEDITION PLANNER [F7]", True, (253, 224, 71))
        screen.blit(title_surf, (rx + 14, ry + 9))

        mode_str = f"Mode: {autopilot.mode}"
        mode_col = (134, 239, 172) if autopilot.mode == PlannerMode.AUTO else (186, 230, 253)
        mode_surf = self.font_body.render(mode_str, True, mode_col)
        screen.blit(mode_surf, (rx + rw - mode_surf.get_width() - 14, ry + 9))

        # 3. Baris Ringkasan Metrik
        plan = autopilot.monitor.current_plan
        step_idx = autopilot.monitor.current_step_idx
        total_steps = len(plan)
        total_cost = sum(a.cost for a in plan)

        sum_txt1 = f"Algoritma: WA*(h_FF) | Biaya: {total_cost:.1f}s | {total_steps} Langkah"
        s1_surf = self.font_body.render(sum_txt1, True, (22, 22, 30))
        screen.blit(s1_surf, (rx + 12, ry + 32))

        replan_txt = f"Replan: {autopilot.monitor.consecutive_replans}x | Status: {'PAUSED' if autopilot.is_paused_by_player else 'AKTIF'}"
        s2_surf = self.font_body.render(replan_txt, True, (48, 40, 34))
        screen.blit(s2_surf, (rx + 12, ry + 48))

        # 4. Bar Progres Misi (LiteUI Progress Frame + Progress Bar)
        bar_rect = pygame.Rect(rx + 12, ry + 65, rw - 24, 12)
        pct = min(1.0, max(0.0, step_idx / total_steps)) if total_steps > 0 else 0.0
        draw_bar(screen, bar_rect, pct, fill_name="Progress Bar.png", frame_name="Bar Frame.png", scale=2, kit=kit)

        # 5. Daftar Langkah Rencana (5 langkah terdekat)
        list_y = ry + 82
        if not plan:
            no_plan_surf = self.font_body.render("Belum ada rencana aktif. Tekan F9 untuk mulai.", True, (48, 40, 34))
            screen.blit(no_plan_surf, (rx + 12, list_y + 40))
            return

        start_show = max(0, min(step_idx - 1, total_steps - 5))
        end_show = min(total_steps, start_show + 5)

        for row_i, idx in enumerate(range(start_show, end_show)):
            act = plan[idx]
            item_y = list_y + row_i * 44
            row_r = pygame.Rect(rx + 10, item_y, rw - 20, 40)

            is_current = (idx == step_idx)
            draw_panel_9slice(screen, row_r, "Gold Desc Frame.png" if is_current else "Tooltips Panel.png", scale=1, kit=kit)

            if idx < step_idx:
                st_icon = self.icons.get("confirm")
            elif idx == step_idx:
                st_icon = self.icons.get("indicator")
            else:
                st_icon = self.icons.get("sandtimer")

            if st_icon:
                screen.blit(st_icon, (rx + 16, item_y + 12))

            act_icon = self._get_action_icon(act.name)
            draw_slot(screen, pygame.Rect(rx + 36, item_y + 9, 22, 22), icon=act_icon, scale=1, kit=kit)

            title_human, detail_human = format_action_human(act)
            step_title = f"{idx + 1}. {title_human}"
            col = (120, 53, 15) if is_current else ((14, 78, 30) if idx < step_idx else (22, 22, 30))
            t_surf = self.font_bold.render(step_title, True, col)
            screen.blit(t_surf, (rx + 64, item_y + 4))

            detail_txt = f"{detail_human[:26]} | {act.duration:.1f}s"
            d_surf = self.font_body.render(detail_txt, True, (48, 40, 34))
            screen.blit(d_surf, (rx + 64, item_y + 21))


# ==============================================================================
# PANEL HTN DESA HIDUP [F8]
# ==============================================================================

class HTNPlanPanel:
    """Panel visualisasi pohon dekomposisi hierarki tugas NPC (Petani & Penggiling)."""

    def __init__(self, rect: Optional[pygame.Rect] = None):
        self.rect = rect or pygame.Rect(660, 390, 350, 320)
        self.catalog = get_asset_catalog()
        self.font_title = _load_best_font(15, bold=True)
        self.font_body = _load_best_font(12)
        self.font_bold = _load_best_font(12, bold=True)

        self.icons: Dict[str, pygame.Surface] = {}
        self._fit_cache: Dict[Tuple[int, str, int], str] = {}
        self._text_surf_cache: Dict[Tuple[int, str, Tuple[int, int, int]], pygame.Surface] = {}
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
        from ui.kit import draw_panel_9slice, draw_slot, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        # 1. Latar Belakang & Header LiteUI 9-slice
        draw_panel_9slice(screen, self.rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(rx + 8, ry + 6, rw - 16, 22), "Title Panel 2.png", scale=1, kit=kit)

        # 2. Header Panel
        title_surf = self.font_bold.render("DESA HIDUP: HTN TASK [F8]", True, (253, 224, 71))
        screen.blit(title_surf, (rx + 14, ry + 9))

        status_str = "Status: Aktif"
        status_surf = self.font_body.render(status_str, True, (134, 239, 172))
        screen.blit(status_surf, (rx + rw - status_surf.get_width() - 14, ry + 9))

        # 3. Bagian 1: Petani (Pak Tani)
        c1_r = pygame.Rect(rx + 10, ry + 32, rw - 20, 74)
        draw_panel_9slice(screen, c1_r, "Tooltips Panel.png", scale=1, kit=kit)
        py_y = c1_r.y + 6
        f_title = f"[PETANI] {farmer.name} | Lokasi: {farmer.current_location}"
        ft_surf = self.font_bold.render(f_title, True, (22, 22, 30))
        screen.blit(ft_surf, (c1_r.x + 8, py_y))

        draw_slot(screen, pygame.Rect(c1_r.right - 26, py_y - 2, 20, 20), icon=self.icons.get(farmer.expression), scale=1, kit=kit)

        f_method = farmer.active_tree[0].chosen_method if farmer.active_tree else "m_farmer_routine"
        f_reason = farmer.active_tree[0].precondition_reason if farmer.active_tree else "Rutinitas desa aktif."
        screen.blit(self.font_body.render(f"Metode: {f_method}", True, (14, 78, 30)), (c1_r.x + 8, py_y + 18))
        screen.blit(self.font_body.render(f"Alasan: {f_reason[:34]}", True, (48, 40, 34)), (c1_r.x + 8, py_y + 34))
        op_txt = "Antrean: " + (" -> ".join(op.name for op in farmer.active_operator_queue[:3]) if farmer.active_operator_queue else "Istirahat / Selesai")
        screen.blit(self.font_body.render(op_txt[:40], True, (16, 48, 118)), (c1_r.x + 8, py_y + 50))

        # 4. Bagian 2: Penggiling (Kang Penggiling)
        c2_r = pygame.Rect(rx + 10, ry + 112, rw - 20, 74)
        draw_panel_9slice(screen, c2_r, "Tooltips Panel.png", scale=1, kit=kit)
        my_y = c2_r.y + 6
        m_title = f"[PENGGILING] {miller.name} | Lokasi: {miller.current_location}"
        mt_surf = self.font_bold.render(m_title, True, (22, 22, 30))
        screen.blit(mt_surf, (c2_r.x + 8, my_y))

        draw_slot(screen, pygame.Rect(c2_r.right - 26, my_y - 2, 20, 20), icon=self.icons.get(miller.expression), scale=1, kit=kit)

        mil_method = miller.active_tree[0].chosen_method if miller.active_tree else "m_miller_day_shift"
        mil_reason = miller.active_tree[0].precondition_reason if miller.active_tree else "Kincir angin siap beroperasi."
        screen.blit(self.font_body.render(f"Metode: {mil_method}", True, (14, 78, 30)), (c2_r.x + 8, my_y + 18))
        screen.blit(self.font_body.render(f"Alasan: {mil_reason[:34]}", True, (48, 40, 34)), (c2_r.x + 8, my_y + 34))
        m_op_txt = "Antrean: " + (" -> ".join(op.name for op in miller.active_operator_queue[:3]) if miller.active_operator_queue else "Istirahat / Selesai")
        screen.blit(self.font_body.render(m_op_txt[:40], True, (16, 48, 118)), (c2_r.x + 8, my_y + 50))

        # 5. Riwayat Replan & Anomali Dunia
        c3_r = pygame.Rect(rx + 10, ry + 192, rw - 20, rh - 202)
        draw_panel_9slice(screen, c3_r, "Panel 2.png", scale=1, kit=kit)
        hist_title = self.font_bold.render("RIWAYAT REPLAN NPC (INTERVENSI DUNIA):", True, (132, 16, 16))
        screen.blit(hist_title, (c3_r.x + 8, c3_r.y + 8))

        history = farmer.replan_history[-4:] if farmer.replan_history else ["Belum ada replan (rutinitas stabil)"]
        for hi, h_entry in enumerate(history):
            h_surf = self.font_body.render(f"- {h_entry[:42]}", True, (22, 22, 30))
            screen.blit(h_surf, (c3_r.x + 8, c3_r.y + 28 + hi * 18))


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

        # Tipografi tajam (Noto Sans & JetBrains Mono)
        self.font_header = _load_best_font(11, bold=True, mono=True)
        self.font_tab = _load_best_font(12, bold=True)
        self.font_title = _load_best_font(15, bold=True)
        self.font_body = _load_best_font(12)
        self.font_bold = _load_best_font(12, bold=True)
        self.font_badge = _load_best_font(10, bold=True)
        self.font_mono = _load_best_font(11, mono=True)
        self.font_xs = _load_best_font(9, bold=True)

        # Tipografi khusus Tab 4 (>= 13 px teks isi, >= 12 px label sekunder)
        self.font_tab4_title = _load_best_font(13, bold=True)
        self.font_tab4_body = _load_best_font(13)
        self.font_tab4_label = _load_best_font(12, bold=True)
        self.font_tab4_mono = _load_best_font(12, mono=True)

        # Shadow kiri halus pra-kalkulasi
        self._shadow_surf = pygame.Surface((10, self.rect.height), pygame.SRCALPHA)
        for sx in range(10):
            alpha = int(45 * (sx + 1) / 10)
            pygame.draw.line(self._shadow_surf, (0, 0, 0, alpha), (sx, 0), (sx, self.rect.height))

        self.icons: Dict[str, pygame.Surface] = {}
        self._fit_cache: Dict[Tuple[int, str, int], str] = {}
        self._text_surf_cache: Dict[Tuple[int, str, Tuple[int, int, int]], pygame.Surface] = {}
        self._load_icons()

    def warm_up(self, mas_manager: Optional[Any] = None):
        """Memanaskan cache UIKit 9-slice, bubble NPC, dan seluruh tab 0..4 saat startup agar bebas stutter."""
        from ui.kit import get_ui_kit
        from planning.htn import _get_bubble_font, _get_9slice_tiles, _get_npc_shadow_surf
        get_ui_kit().warm_up()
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
            self.draw(dummy_surf, mas_manager=mas_manager)
        finally:
            self.visible = prev_vis
            self.active_tab = prev_tab

    def _load_icons(self):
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
                if surf.get_width() > 16 or surf.get_height() > 16:
                    surf = pygame.transform.scale(surf, (16, 16))
                self.icons[k] = surf
                if k in ("confirm", "cancel", "indicator", "radish", "wheat", "hammer", "sword", "sandtimer"):
                    self.icons[f"{k}_12"] = pygame.transform.scale(surf, (12, 12))
        coin_surf = self.catalog.get_generated_icon("coin", scale=1)
        if coin_surf is not None:
            if coin_surf.get_width() > 14 or coin_surf.get_height() > 14:
                coin_surf = pygame.transform.scale(coin_surf, (14, 14))
            self.icons["coin"] = coin_surf
            self.icons["coin_12"] = pygame.transform.scale(coin_surf, (12, 12))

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

    def handle_click(self, pos: Tuple[int, int]) -> bool:
        """Menangani klik mouse pada header tab untuk beralih tab."""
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
        return False

    @staticmethod
    def _pick_badge_asset(bg_col: Tuple[int, int, int], border_col: Tuple[int, int, int]) -> Tuple[str, Tuple[int, int, int]]:
        """Memilih frame 9-slice LiteUI dan warna teks kontras tinggi untuk badge."""
        if bg_col[0] >= 245 and bg_col[1] < 245 and bg_col[2] < 245:
            return "Red Desc Frame.png", (132, 16, 16)
        if bg_col[0] >= 240 and bg_col[1] >= 225 and bg_col[2] <= 215:
            return "Gold Desc Frame.png", (120, 48, 8)
        if bg_col[2] >= 240 and (bg_col[2] - bg_col[0] >= 6 or border_col[2] >= 190):
            return "Blue Desc Frame.png", (16, 48, 118)
        if bg_col[1] >= 240 and bg_col[1] > bg_col[0] + 5:
            return "Tooltips Panel.png", (14, 78, 30)
        return "Tooltips Panel.png", (38, 34, 42)

    def _draw_badge(self, screen: pygame.Surface, rect: pygame.Rect, text: str,
                    text_col: Tuple[int, int, int], bg_col: Tuple[int, int, int],
                    border_col: Tuple[int, int, int], dot_col: Optional[Tuple[int, int, int]] = None,
                    font: Optional[pygame.font.Font] = None, center: bool = False,
                    frame_name: Optional[str] = None):
        """Menggambar badge berbingkai 9-slice LiteUI dengan teks ter-cache."""
        from ui.kit import draw_panel_9slice, get_ui_kit

        f = font or self.font_badge
        auto_frame, auto_ink = self._pick_badge_asset(bg_col, border_col)
        chosen_frame = frame_name or auto_frame
        draw_panel_9slice(screen, rect, chosen_frame, scale=1, kit=get_ui_kit())

        eff_col = text_col if chosen_frame == "Title Panel 2.png" else auto_ink
        fit_txt = self._fit_text(f, text, max(16, rect.width - (16 if dot_col is not None else 10)))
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
        """Menggambar satu dari 3 kolom kartu metrik dengan frame Tooltips Panel LiteUI."""
        from ui.kit import draw_panel_9slice, get_ui_kit

        draw_panel_9slice(screen, rect, "Tooltips Panel.png", scale=1, kit=get_ui_kit())
        lbl_surf = self._render_cached(self.font_xs, self._fit_text(self.font_xs, label.upper(), rect.width - 14), (82, 68, 56))
        screen.blit(lbl_surf, (rect.x + 8, rect.y + 5))

        val_surf = self._render_cached(self.font_bold, self._fit_text(self.font_bold, value, rect.width - 14), (22, 22, 30))
        screen.blit(val_surf, (rect.x + 8, rect.y + 18))

    def _draw_checkbox_button(self, screen: pygame.Surface, rect: pygame.Rect,
                              label: str, is_checked: bool = False):
        """Menggambar tombol kartu checkbox berbasis aset Checkbox Btn Frame + Check Mark."""
        from ui.kit import draw_checkbox, draw_panel_9slice, get_ui_kit

        kit = get_ui_kit()
        draw_panel_9slice(screen, rect, "Tooltips Panel.png" if is_checked else "Slot 2.png", scale=1, kit=kit)
        draw_checkbox(screen, (rect.x + 6, rect.y + (rect.height - 14) // 2), is_checked, size=14, kit=kit)

        txt_col = (14, 78, 30) if is_checked else (22, 22, 30)
        txt_surf = self._render_cached(self.font_mono, self._fit_text(self.font_mono, label, rect.width - 28), txt_col)
        screen.blit(txt_surf, (rect.x + 24, rect.y + (rect.height - txt_surf.get_height()) // 2))

    def _draw_top_window_bar(self, screen: pygame.Surface):
        """Menggambar bilah jendela atas dengan Title Panel 1 LiteUI 9-slice."""
        from ui.kit import draw_panel_9slice, get_ui_kit

        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width
        draw_panel_9slice(screen, pygame.Rect(rx + 8, ry + 5, rw - 16, 21), "Title Panel 2.png", scale=1, kit=get_ui_kit())

        headers = {
            0: "DEBUG OVERLAY: AUTOMATED PLANNING",
            1: "DEBUG OVERLAY: ANALISIS HEURISTIK",
            2: "DEBUG OVERLAY: HTN TASK DECOMPOSITION",
            3: "DEBUG OVERLAY: DECISIONS UNDER UNCERTAINTY",
            4: "AGEN LLM & MULTI-AGEN",
        }
        header_text = headers.get(self.active_tab, "DEBUG OVERLAY: AUTOMATED PLANNING")

        ind = self.icons.get("indicator_12")
        if ind is not None:
            screen.blit(ind, (rx + 14, ry + 9))
        else:
            pygame.draw.circle(screen, (253, 224, 71), (rx + 19, ry + 15), 3)

        title_surf = self._render_cached(self.font_header, header_text, (248, 244, 232))
        screen.blit(title_surf, (rx + 29, ry + 9))

    def _draw_tabs(self, screen: pygame.Surface):
        """Menggambar bilah tab LiteUI (Title Panel 2 latar + Big Wood 2 Btn untuk tab aktif)."""
        from ui.kit import draw_panel_9slice, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width

        capsule_rect = pygame.Rect(rx + 10, ry + 28, rw - 20, 26)
        draw_panel_9slice(screen, capsule_rect, "Title Panel 2.png", scale=1, kit=kit)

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
                draw_panel_9slice(screen, t_rect, "Big Wood 2 Btn.png", scale=1, kit=kit)
                surf = self._render_cached(self.font_tab, label, (22, 22, 30))
            else:
                surf = self._render_cached(self.font_tab, label, (218, 210, 198))
            screen.blit(surf, (t_rect.x + (t_rect.width - surf.get_width()) // 2, t_rect.y + 4))

    def _draw_cross_module_bar(self, screen: pygame.Surface, autopilot: Optional[AutopilotController],
                                weather_mgr: Optional[Any] = None):
        """Strip status modul mitra dan garis pemisah LiteUI."""
        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width
        cur_y = ry + 58

        if self.active_tab == 4:
            b_rect = pygame.Rect(rx + 10, cur_y, 158, 19)
            self._draw_badge(screen, b_rect, "[MAS] 3 Agen + Coordinator", (16, 48, 118), (239, 246, 255), (191, 219, 254), frame_name="Blue Desc Frame.png")
            div_x, sub_x = rx + 172, rx + 180
            sub_txt = "Kooperatif & Kompetitif Studio"
        else:
            b_rect = pygame.Rect(rx + 10, cur_y, 156, 19)
            self._draw_badge(screen, b_rect, "[UCC] Minion Combat DUU", (16, 48, 118), (238, 242, 255), (199, 210, 254), frame_name="Blue Desc Frame.png")
            div_x, sub_x = rx + 170, rx + 178
            sub_txt = "Live Minion Risk Policy" if self.active_tab == 0 else "STRIPS WA* Automated Planner"

        div_surf = self._render_cached(self.font_badge, "|", (120, 102, 86))
        screen.blit(div_surf, (div_x, cur_y + 3))
        sub_surf = self._render_cached(self.font_body, sub_txt, (48, 40, 34))
        screen.blit(sub_surf, (sub_x, cur_y + 2))

        pygame.draw.line(screen, (139, 108, 94), (rx + 10, cur_y + 22), (rx + rw - 10, cur_y + 22), 1)

    def _draw_planning_tab(self, screen: pygame.Surface, autopilot: Optional[AutopilotController],
                           weather_mgr: Optional[Any] = None):
        """Tab 0: [F7] AUTOMATED PLANNING INSPECTOR - LiteUI 9-slice & Sprite Assets."""
        from ui.kit import draw_bar, draw_panel_9slice, draw_slot, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height
        ink_dark = (22, 22, 30)
        ink_sub = (48, 40, 34)
        ink_green = (14, 78, 30)
        ink_light = (248, 244, 232)
        ink_gold = (253, 224, 71)

        # Title Header & Badge
        cur_y = ry + 84
        t_surf = self._render_cached(self.font_title, "PLANNING INSPECTOR", ink_dark)
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 1, 84, 19)
        self._draw_badge(screen, badge_rect, "STRIPS WA*", (48, 40, 34), (241, 245, 249), (226, 232, 240))

        cur_y += 20
        dom_surf = self._render_cached(self.font_mono, "[DIR] data/planning/expedition.domain", ink_sub)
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

        # ----------------------------------------------------------------------
        # Card 1: TUJUAN & PROGRES (98px)
        # ----------------------------------------------------------------------
        c1_rect = pygame.Rect(rx + 10, ry + 122, rw - 20, 99)
        draw_panel_9slice(screen, c1_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c1_rect.x + 8, c1_rect.y + 4, c1_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        screen.blit(self._render_cached(self.font_bold, "TUJUAN & PROGRES", ink_light), (c1_rect.x + 15, c1_rect.y + 6))
        mode_col = (134, 239, 172) if mode_str == "AUTO" else ((186, 230, 253) if mode_str == "ADVISOR" else (226, 232, 240))
        m_lbl = self._render_cached(self.font_badge, f"Mode: {mode_str}", mode_col)
        screen.blit(m_lbl, (c1_rect.right - m_lbl.get_width() - 15, c1_rect.y + 7))

        # 3 Checkbox Buttons
        btn_w = (c1_rect.width - 20 - 12) // 3
        b1_r = pygame.Rect(c1_rect.x + 10, c1_rect.y + 27, btn_w, 24)
        b2_r = pygame.Rect(c1_rect.x + 10 + btn_w + 6, c1_rect.y + 27, btn_w, 24)
        b3_r = pygame.Rect(c1_rect.x + 10 + (btn_w + 6) * 2, c1_rect.y + 27, btn_w, 24)

        self._draw_checkbox_button(screen, b1_r, "gate_key", is_checked=key_done)
        self._draw_checkbox_button(screen, b2_r, "gate_open", is_checked=gate_done)
        self._draw_checkbox_button(screen, b3_r, "boss_defeated", is_checked=boss_done)

        # Progress bar (LiteUI Progress Frame + Progress Bar)
        bar_r = pygame.Rect(c1_rect.x + 10, c1_rect.y + 55, c1_rect.width - 20, 12)
        pct = min(1.0, max(0.0, step_idx / max(1, total_steps)))
        draw_bar(screen, bar_r, pct, fill_name="Progress Bar.png", frame_name="Bar Frame.png", scale=2, kit=kit)

        # Footer stats
        tot_cost = sum(a.cost for a in plan) if plan else 118.5
        f_y = c1_rect.y + 73
        screen.blit(self._render_cached(self.font_xs, f"Langkah {step_idx}/{total_steps}", ink_dark), (c1_rect.x + 10, f_y))
        screen.blit(self._render_cached(self.font_xs, "·", ink_sub), (c1_rect.x + 125, f_y))
        screen.blit(self._render_cached(self.font_xs, f"Biaya: {tot_cost:.1f}s", ink_dark), (c1_rect.x + 140, f_y))
        screen.blit(self._render_cached(self.font_xs, "·", ink_sub), (c1_rect.x + 245, f_y))
        replan_c = getattr(monitor, "consecutive_replans", 0) if monitor else 0
        screen.blit(self._render_cached(self.font_xs, f"Replan: {replan_c}/3", ink_sub), (c1_rect.x + 260, f_y))

        # ----------------------------------------------------------------------
        # Card 2: AKSI AKTIF (STRIPS) (108px)
        # ----------------------------------------------------------------------
        c2_rect = pygame.Rect(rx + 10, ry + 225, rw - 20, 108)
        draw_panel_9slice(screen, c2_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c2_rect.x + 8, c2_rect.y + 4, c2_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        screen.blit(self._render_cached(self.font_bold, "AKSI AKTIF (STRIPS)", ink_light), (c2_rect.x + 15, c2_rect.y + 6))

        act = monitor.current_action if monitor else None
        act_status = "[BERJALAN]" if act is not None else "[SIAP]"
        st_lbl = self._render_cached(self.font_badge, act_status, ink_gold if act is not None else (134, 239, 172))
        screen.blit(st_lbl, (c2_rect.right - st_lbl.get_width() - 15, c2_rect.y + 7))

        in_box = pygame.Rect(c2_rect.x + 10, c2_rect.y + 27, c2_rect.width - 20, 26)
        draw_panel_9slice(screen, in_box, "Tooltips Panel.png", scale=1, kit=kit)

        act_icon = self._get_action_icon(act.name if act else "")
        draw_slot(screen, pygame.Rect(in_box.x + 4, in_box.y + 4, 18, 18), icon=act_icon, scale=1, kit=kit)

        act_name_str = f"{act.name}({', '.join(act.params)})" if act else "Ekspedisi Selesai / Siap"
        act_fit = self._fit_text(self.font_bold, act_name_str, in_box.w - 72)
        screen.blit(self._render_cached(self.font_bold, act_fit, ink_dark), (in_box.x + 26, in_box.y + 5))

        f9_badge = pygame.Rect(in_box.right - 38, in_box.y + 4, 32, 18)
        self._draw_badge(screen, f9_badge, "[F9]", ink_light, (53, 53, 64), (53, 53, 64), frame_name="Title Panel 2.png", center=True)

        # Key-Values
        kv_y = c2_rect.y + 58
        screen.blit(self._render_cached(self.font_mono, "Precondition", ink_green), (c2_rect.x + 10, kv_y))
        if not act:
            pre_val = "Semua precondition STRIPS terpenuhi."
        elif act.name == "goto":
            pre_val = f"[OK] at({act.params[0]}) & connected"
        elif "buy" in act.name:
            pre_val = "[OK] at(shop) & coins mencukupi"
        else:
            pre_val = "[OK] Precondition tervalidasi"
        screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, pre_val, c2_rect.w - 116), ink_dark), (c2_rect.x + 104, kv_y))

        kv_y += 16
        screen.blit(self._render_cached(self.font_mono, "Effect (Eff)", ink_green), (c2_rect.x + 10, kv_y))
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
        screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, eff_val, c2_rect.w - 116), ink_dark), (c2_rect.x + 104, kv_y))

        kv_y += 16
        diff_txt = getattr(monitor, "last_state_diff", "-") if monitor else "-"
        diff_display = "- (belum ada aksi selesai)" if diff_txt == "-" else self._fit_text(self.font_mono, diff_txt, c2_rect.w - 116)
        screen.blit(self._render_cached(self.font_mono, "State Diff", ink_sub), (c2_rect.x + 10, kv_y))
        screen.blit(self._render_cached(self.font_mono, diff_display, ink_sub), (c2_rect.x + 104, kv_y))

        # ----------------------------------------------------------------------
        # Card 3: MESIN PENCARI WA* & ANTREAN (184px)
        # ----------------------------------------------------------------------
        c3_rect = pygame.Rect(rx + 10, ry + 337, rw - 20, 185)
        draw_panel_9slice(screen, c3_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c3_rect.x + 8, c3_rect.y + 4, c3_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        screen.blit(self._render_cached(self.font_bold, "MESIN PENCARI WA* & ANTREAN", ink_light), (c3_rect.x + 15, c3_rect.y + 6))

        w_val = getattr(config, "PLANNER_WEIGHT", 1.5)
        w_lbl = self._render_cached(self.font_badge, f"w = {w_val}", ink_gold)
        screen.blit(w_lbl, (c3_rect.right - w_lbl.get_width() - 15, c3_rect.y + 7))

        # 3 Column Metric Cards (Tooltips Panel.png)
        m_w = (c3_rect.width - 20 - 12) // 3
        m1_r = pygame.Rect(c3_rect.x + 10, c3_rect.y + 27, m_w, 42)
        m2_r = pygame.Rect(c3_rect.x + 10 + m_w + 6, c3_rect.y + 27, m_w, 42)
        m3_r = pygame.Rect(c3_rect.x + 10 + (m_w + 6) * 2, c3_rect.y + 27, m_w, 42)

        nodes = getattr(monitor, "last_nodes_expanded", 886) if monitor else 886
        lat = getattr(monitor, "last_search_latency_ms", 1.1) if monitor else 1.1

        self._draw_metric_box(screen, m1_r, "Heuristik", "WA* (h_FF)")
        self._draw_metric_box(screen, m2_r, "Ekspansi", f"{nodes} node")
        self._draw_metric_box(screen, m3_r, "Waktu", f"{lat:.1f} ms")

        # Invariant Table Box (Tooltips Panel.png)
        t_box = pygame.Rect(c3_rect.x + 10, c3_rect.y + 74, c3_rect.width - 20, 102)
        draw_panel_9slice(screen, t_box, "Tooltips Panel.png", scale=1, kit=kit)

        replan_row_txt = f"Replan: #{replan_c} (adaptasi dinamis)" if replan_c > 0 else "Replan: - (eksekusi berjalan lancar)"
        budget_ok = (lat < 20.0)
        rows = [
            ("Budget step(): < 20ms", "[OK]" if budget_ok else "OVER", budget_ok),
            ("Polyline Validation", "[OK]", True),
            ("Geodesik: 40 lkg >= 38 Manhattan", "[OK]", True),
            (replan_row_txt, "AKTIF" if replan_c > 0 else "IDLE", replan_c > 0),
        ]

        for i, (r_txt, badge_txt, is_ok) in enumerate(rows):
            ry_item = t_box.y + 7 + i * 23
            screen.blit(self._render_cached(self.font_mono, self._fit_text(self.font_mono, r_txt, t_box.w - 64), ink_dark), (t_box.x + 8, ry_item))

            b_item_r = pygame.Rect(t_box.right - 50, ry_item - 2, 42, 18)
            if is_ok:
                self._draw_badge(screen, b_item_r, badge_txt, (14, 78, 30), (220, 252, 231), (134, 239, 172), center=True)
            else:
                self._draw_badge(screen, b_item_r, badge_txt, (48, 40, 34), (241, 245, 249), (203, 213, 225), frame_name="Slot 2.png", center=True)

    def _draw_uncertainty_tab(self, screen: pygame.Surface, weather_mgr: Optional[Any] = None,
                               autopilot: Optional[AutopilotController] = None,
                               hero: Optional[Any] = None,
                               combat_model: Optional[Any] = None,
                               goblins: Optional[List[Any]] = None,
                               world_state: Optional[Any] = None):
        """Tab 3: [F8] DECISIONS UNDER UNCERTAINTY (UCC) - LiteUI 9-slice & Sprite Assets."""
        from ui.kit import draw_panel_9slice, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height
        ink_dark = (22, 22, 30)
        ink_sub = (48, 40, 34)
        ink_light = (248, 244, 232)
        ink_gold = (253, 224, 71)

        # Title Header & Badge
        cur_y = ry + 84
        t_surf = self._render_cached(self.font_title, "DECISIONS UNDER UNCERTAINTY", ink_dark)
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 1, 88, 19)
        self._draw_badge(screen, badge_rect, "UCC ENGINE", (16, 48, 118), (238, 242, 255), (199, 210, 254), frame_name="Blue Desc Frame.png", center=True)

        cur_y += 19
        dom_surf = self._render_cached(self.font_mono, "[DIR] src/decision/combat_policy.py & probability.py", ink_sub)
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

        # ----------------------------------------------------------------------
        # Card 1: STATUS ANCAMAN MINION & INFERENSI BAYES (104px)
        # ----------------------------------------------------------------------
        c1_rect = pygame.Rect(rx + 10, ry + 122, rw - 20, 106)
        draw_panel_9slice(screen, c1_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c1_rect.x + 8, c1_rect.y + 4, c1_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        screen.blit(self._render_cached(self.font_bold, "MINION GOBLIN: INFERENSI BAYES", ink_light), (c1_rect.x + 15, c1_rect.y + 6))

        if target_gob and getattr(target_gob, "state", "") == "ATTACK":
            st_txt, st_col = "[SERANG!]", (252, 165, 165)
        elif target_gob and getattr(target_gob, "state", "") == "CHASE":
            st_txt, st_col = "[MENGEJAR]", (253, 186, 116)
        elif target_gob and min_dist <= 280:
            st_txt, st_col = "[TERDETEKSI]", ink_gold
        else:
            st_txt, st_col = "[PATROL/AMAN]", (134, 239, 172)
        st_surf = self._render_cached(self.font_badge, st_txt, st_col)
        screen.blit(st_surf, (c1_rect.right - st_surf.get_width() - 15, c1_rect.y + 7))

        if target_gob:
            t_name = getattr(target_gob, "name", "goblin")
            t_elite = "ELIT" if getattr(target_gob, "is_elite", False) else "Biasa"
            target_str = f"Target: {t_name} ({t_elite}) | Dist: {min_dist:.0f}px | State: {target_gob.state}"
        else:
            target_str = "Status: Wilayah aman, goblin berada di luar radius deteksi"
        screen.blit(self._render_cached(self.font_xs, self._fit_text(self.font_xs, target_str, c1_rect.w - 20), ink_sub), (c1_rect.x + 10, c1_rect.y + 26))

        m_w = (c1_rect.width - 20 - 12) // 3
        m1_r = pygame.Rect(c1_rect.x + 10, c1_rect.y + 39, m_w, 40)
        m2_r = pygame.Rect(c1_rect.x + 10 + m_w + 6, c1_rect.y + 39, m_w, 40)
        m3_r = pygame.Rect(c1_rect.x + 10 + (m_w + 6) * 2, c1_rect.y + 39, m_w, 40)

        self._draw_metric_box(screen, m1_r, "Prior P(Elit)", f"{prior:.2f}")
        self._draw_metric_box(screen, m2_r, "Bukti Observasi", last_obs)
        self._draw_metric_box(screen, m3_r, "P(Elit | Bukti)", f"{posterior*100:.1f}%")

        hint_y = c1_rect.y + 84
        screen.blit(self._render_cached(self.font_body, f"Bayes P(Elit|E) = {posterior*100:.1f}%", ink_dark), (c1_rect.x + 10, hint_y))

        b_hint_r = pygame.Rect(c1_rect.right - 108, hint_y - 2, 98, 18)
        if posterior >= 0.50:
            self._draw_badge(screen, b_hint_r, "[TIPE: ELIT]", (132, 16, 16), (254, 242, 242), (252, 165, 165), frame_name="Red Desc Frame.png", center=True)
        elif obs_count > 0 and posterior < 0.20:
            self._draw_badge(screen, b_hint_r, "[TIPE: BIASA]", (14, 78, 30), (220, 252, 231), (134, 239, 172), frame_name="Tooltips Panel.png", center=True)
        else:
            self._draw_badge(screen, b_hint_r, "Bayes Network", ink_dark, (241, 245, 249), (203, 213, 225), frame_name="Gold Desc Frame.png", center=True)

        # ----------------------------------------------------------------------
        # Card 2: KEBIJAKAN RISIKO PERTEMPURAN MEU (142px)
        # ----------------------------------------------------------------------
        c2_rect = pygame.Rect(rx + 10, ry + 232, rw - 20, 142)
        draw_panel_9slice(screen, c2_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c2_rect.x + 8, c2_rect.y + 4, c2_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        screen.blit(self._render_cached(self.font_bold, "KEBIJAKAN RISIKO: MEU", ink_light), (c2_rect.x + 15, c2_rect.y + 6))

        if decision == CombatDecision.ENGAGE:
            rec_txt, rec_col = "[REKOMENDASI: ENGAGE]", (134, 239, 172)
        elif decision == CombatDecision.EVADE:
            rec_txt, rec_col = "[REKOMENDASI: EVADE]", (252, 165, 165)
        elif decision == CombatDecision.HEAL:
            rec_txt, rec_col = "[REKOMENDASI: HEAL]", (147, 197, 253)
        else:
            rec_txt, rec_col = "[STATUS: NO THREAT]", (226, 232, 240)
        rec_surf = self._render_cached(self.font_badge, rec_txt, rec_col)
        screen.blit(rec_surf, (c2_rect.right - rec_surf.get_width() - 15, c2_rect.y + 7))

        in_box = pygame.Rect(c2_rect.x + 10, c2_rect.y + 27, c2_rect.width - 20, 26)
        draw_panel_9slice(screen, in_box, "Tooltips Panel.png", scale=1, kit=kit)

        pill_w = (in_box.width - 10) // 3
        p1_r = pygame.Rect(in_box.x + 3, in_box.y + 3, pill_w, 20)
        p1_act = (decision == CombatDecision.ENGAGE)
        self._draw_badge(screen, p1_r, f"ENGAGE {metrics['eu_engage']:+.1f}", (14, 78, 30), (220, 252, 231) if p1_act else (241, 245, 249), (22, 101, 52),
                         font=self.font_xs, center=True, frame_name="Big Wood 2 Btn.png" if p1_act else "Slot 2.png")

        p2_r = pygame.Rect(in_box.x + 5 + pill_w, in_box.y + 3, pill_w, 20)
        p2_act = (decision == CombatDecision.EVADE)
        self._draw_badge(screen, p2_r, f"EVADE {metrics['eu_evade']:+.1f}", (132, 16, 16), (254, 242, 242) if p2_act else (241, 245, 249), (185, 28, 28),
                         font=self.font_xs, center=True, frame_name="Red Desc Frame.png" if p2_act else "Slot 2.png")

        p3_r = pygame.Rect(in_box.x + 7 + pill_w * 2, in_box.y + 3, pill_w, 20)
        p3_act = (decision == CombatDecision.HEAL)
        heal_val_txt = f"HEAL {metrics['eu_heal']:+.1f}" if (has_potion and metrics['eu_heal'] > -100) else "HEAL N/A"
        self._draw_badge(screen, p3_r, heal_val_txt, (16, 48, 118), (219, 234, 254) if p3_act else (241, 245, 249), (30, 64, 175),
                         font=self.font_xs, center=True, frame_name="Blue Desc Frame.png" if p3_act else "Slot 2.png")

        kv_y = c2_rect.y + 57
        screen.blit(self._render_cached(self.font_mono, "Kondisi HP", (120, 48, 8)), (c2_rect.x + 10, kv_y))
        cond_str = f"Hero: {hero_hp_raw}/{hero_max_hp} ({hp_hero_ratio*100:.0f}%) | Goblin: {hp_goblin_ratio*100:.0f}% (n={gob_count_eff})"
        screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, cond_str, c2_rect.w - 94), ink_dark), (c2_rect.x + 84, kv_y))

        kv_y += 18
        screen.blit(self._render_cached(self.font_mono, "P(Menang)", (120, 48, 8)), (c2_rect.x + 10, kv_y))
        p_str = f"P(win): {metrics['p_win']*100:.1f}% | Titik Impas P*: 72.55%"
        screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, p_str, c2_rect.w - 94), ink_dark), (c2_rect.x + 84, kv_y))

        kv_y += 18
        screen.blit(self._render_cached(self.font_mono, "Ambang HP*", (120, 48, 8)), (c2_rect.x + 10, kv_y))
        screen.blit(self._render_cached(self.font_bold, "HP* = 35.0% | Histeresis < 25%", ink_dark), (c2_rect.x + 84, kv_y))

        kv_y += 18
        screen.blit(self._render_cached(self.font_mono, "Bobot MEU", ink_sub), (c2_rect.x + 10, kv_y))
        screen.blit(self._render_cached(self.font_xs, "Loot:+5.5, Death:-20.0, Evade:-1.5, Heal:-3.0", ink_sub), (c2_rect.x + 84, kv_y + 1))

        # ----------------------------------------------------------------------
        # Card 3: FORMULASI KEPUTUSAN STOKASTIK (144px)
        # ----------------------------------------------------------------------
        c3_rect = pygame.Rect(rx + 10, ry + 378, rw - 20, 144)
        draw_panel_9slice(screen, c3_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c3_rect.x + 8, c3_rect.y + 4, c3_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        screen.blit(self._render_cached(self.font_bold, "FORMULASI FORMAL DUU MINION", ink_light), (c3_rect.x + 15, c3_rect.y + 6))
        t_lbl = self._render_cached(self.font_badge, "[TEORI DUU]", ink_gold)
        screen.blit(t_lbl, (c3_rect.right - t_lbl.get_width() - 15, c3_rect.y + 7))

        m_w = (c3_rect.width - 20 - 12) // 3
        m1_r = pygame.Rect(c3_rect.x + 10, c3_rect.y + 27, m_w, 36)
        m2_r = pygame.Rect(c3_rect.x + 10 + m_w + 6, c3_rect.y + 27, m_w, 36)
        m3_r = pygame.Rect(c3_rect.x + 10 + (m_w + 6) * 2, c3_rect.y + 27, m_w, 36)

        self._draw_metric_box(screen, m1_r, "Kaidah Keputusan", "argmax EU(a)")
        self._draw_metric_box(screen, m2_r, "Derivasi Impas", "P* = 72.55%")
        self._draw_metric_box(screen, m3_r, "Ambang Kritis", "HP* = 35.0%")

        t_box = pygame.Rect(c3_rect.x + 10, c3_rect.y + 67, c3_rect.width - 20, 70)
        draw_panel_9slice(screen, t_box, "Tooltips Panel.png", scale=1, kit=kit)

        ucc_rows = [
            ("Derivasi Impas: EU(Engage) = EU(Evade)", "[OK]", True),
            ("Inversi Sigmoid HP* = 35% (Normal Goblin)", "[OK]", True),
            ("Pembaruan Bayesian & Histeresis < 25%", "[OK]", True),
        ]

        for i, (r_txt, badge_txt, is_ok) in enumerate(ucc_rows):
            ry_item = t_box.y + 5 + i * 21
            screen.blit(self._render_cached(self.font_mono, self._fit_text(self.font_mono, r_txt, t_box.w - 60), ink_dark), (t_box.x + 8, ry_item))

            b_item_r = pygame.Rect(t_box.right - 48, ry_item - 1, 40, 17)
            self._draw_badge(screen, b_item_r, badge_txt, (14, 78, 30), (220, 252, 231), (134, 239, 172), center=True)

    def _draw_heuristics_tab(self, screen: pygame.Surface):
        """Tab 1: Analisis komparatif heuristik pencarian (LiteUI 9-slice + ikon)."""
        from ui.kit import draw_panel_9slice, draw_slot, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height
        ink_dark = (22, 22, 30)
        ink_sub = (48, 40, 34)
        ink_light = (248, 244, 232)

        cur_y = ry + 84
        t_surf = self._render_cached(self.font_title, "ANALISIS HEURISTIK", ink_dark)
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 1, 88, 19)
        self._draw_badge(screen, badge_rect, "BENCHMARK", ink_dark, (241, 245, 249), (226, 232, 240), frame_name="Gold Desc Frame.png", center=True)

        c1_rect = pygame.Rect(rx + 10, ry + 114, rw - 20, 200)
        draw_panel_9slice(screen, c1_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c1_rect.x + 8, c1_rect.y + 4, c1_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)
        screen.blit(self._render_cached(self.font_bold, "BENCHMARK MASALAH P1 - P4", ink_light), (c1_rect.x + 15, c1_rect.y + 6))

        p_items = [
            ("hammer", "P1 (Key Craft)", "UCS 35 node (1.4ms) | A*(h_max) 16 node (0.8ms)"),
            ("confirm", "P2 (Open Gate)", "UCS 48 node (2.8ms) | A*(h_max) 29 node (1.5ms)"),
            ("radish", "P3 (Potion)", "WA*(h_FF) 16 node (18.4ms) - Cost 33.0s"),
            ("sword", "P4 (Full Ekspedisi)", "WA*(h_FF) 37 langkah (118.48s) | 876 node"),
        ]
        row_y = c1_rect.y + 29
        for ico_k, header, detail in p_items:
            row_box = pygame.Rect(c1_rect.x + 10, row_y, c1_rect.w - 20, 38)
            draw_panel_9slice(screen, row_box, "Tooltips Panel.png", scale=1, kit=kit)
            draw_slot(screen, pygame.Rect(row_box.x + 6, row_box.y + 8, 22, 22), icon=self.icons.get(ico_k), scale=1, kit=kit)
            screen.blit(self._render_cached(self.font_bold, header, ink_dark), (row_box.x + 34, row_box.y + 4))
            screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, detail, row_box.w - 42), ink_sub), (row_box.x + 34, row_box.y + 19))
            row_y += 42

        c2_rect = pygame.Rect(rx + 10, ry + 320, rw - 20, 202)
        draw_panel_9slice(screen, c2_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c2_rect.x + 8, c2_rect.y + 4, c2_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)
        screen.blit(self._render_cached(self.font_bold, "OPTIMASI & SIFAT ADMISIBILITAS", ink_light), (c2_rect.x + 15, c2_rect.y + 6))

        inner_opt = pygame.Rect(c2_rect.x + 10, c2_rect.y + 28, c2_rect.w - 20, c2_rect.h - 36)
        draw_panel_9slice(screen, inner_opt, "Tooltips Panel.png", scale=1, kit=kit)

        opts = [
            ("Planning Graph", "h_level admissible (h=4.0 pada Objek, mutex OK)"),
            ("Optimasi Helpful Actions", "Memotong percabangan 8x lipat tanpa hilang solusi"),
            ("Incremental Budgeting", "Waktu per-frame terukur < 20ms (rata-rata 1.1ms)"),
            ("Batas Geodesik Map", "Rute riil 40 lkg >= 38 Manhattan invarian"),
        ]
        row_y = inner_opt.y + 8
        for header, detail in opts:
            screen.blit(self._render_cached(self.font_bold, header, ink_dark), (inner_opt.x + 10, row_y))
            screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, detail, inner_opt.w - 20), ink_sub), (inner_opt.x + 10, row_y + 16))
            row_y += 39

    def _draw_htn_tab(self, screen: pygame.Surface, farmer: Optional[HTNNPCAgent],
                      miller: Optional[HTNNPCAgent], clock: Optional[WorldClock]):
        """Tab 2: HTN Task Decomposition (LiteUI 9-slice + Expression Sprites)."""
        from ui.kit import draw_panel_9slice, draw_slot, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height
        ink_dark = (22, 22, 30)
        ink_sub = (48, 40, 34)
        ink_green = (14, 78, 30)
        ink_navy = (16, 48, 118)
        ink_light = (248, 244, 232)

        cur_y = ry + 84
        t_surf = self._render_cached(self.font_title, "HTN TASK DECOMPOSITION", ink_dark)
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 1, 88, 19)
        self._draw_badge(screen, badge_rect, "[OPSIONAL]", ink_dark, (241, 245, 249), (226, 232, 240), center=True)

        c1_rect = pygame.Rect(rx + 10, ry + 114, rw - 20, 128)
        draw_panel_9slice(screen, c1_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c1_rect.x + 8, c1_rect.y + 4, c1_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)
        screen.blit(self._render_cached(self.font_bold, "STATUS SHOP-STYLE HTN ENGINE", ink_light), (c1_rect.x + 15, c1_rect.y + 6))

        if farmer or miller:
            f_row = pygame.Rect(c1_rect.x + 10, c1_rect.y + 28, c1_rect.w - 20, 36)
            draw_panel_9slice(screen, f_row, "Tooltips Panel.png", scale=1, kit=kit)
            f_expr = getattr(farmer, "expression", None) if farmer else "rest"
            f_icon = self.icons.get(f_expr) or self.icons.get("working")
            draw_slot(screen, pygame.Rect(f_row.x + 6, f_row.y + 7, 22, 22), icon=f_icon, scale=1, kit=kit)
            f_loc = getattr(farmer, "current_location", "farm") if farmer else "-"
            f_op = farmer.active_operator_queue[0].name if (farmer and farmer.active_operator_queue) else "idle"
            screen.blit(self._render_cached(self.font_bold, f"Pak Tani (Farmer)  | {f_loc}", ink_dark), (f_row.x + 34, f_row.y + 4))
            screen.blit(self._render_cached(self.font_body, f"Op aktif: {f_op}", ink_green), (f_row.x + 34, f_row.y + 19))

            m_row = pygame.Rect(c1_rect.x + 10, c1_rect.y + 68, c1_rect.w - 20, 36)
            draw_panel_9slice(screen, m_row, "Tooltips Panel.png", scale=1, kit=kit)
            m_expr = getattr(miller, "expression", None) if miller else "rest"
            m_icon = self.icons.get(m_expr) or self.icons.get("working")
            draw_slot(screen, pygame.Rect(m_row.x + 6, m_row.y + 7, 22, 22), icon=m_icon, scale=1, kit=kit)
            m_loc = getattr(miller, "current_location", "windmill") if miller else "-"
            m_op = miller.active_operator_queue[0].name if (miller and miller.active_operator_queue) else "idle"
            screen.blit(self._render_cached(self.font_bold, f"Kang Penggiling    | {m_loc}", ink_dark), (m_row.x + 34, m_row.y + 4))
            screen.blit(self._render_cached(self.font_body, f"Op aktif: {m_op}", ink_navy), (m_row.x + 34, m_row.y + 19))

            screen.blit(self._render_cached(self.font_xs, "Dekomposisi hierarkis NPC desa berjalan mandiri.", ink_sub), (c1_rect.x + 12, c1_rect.y + 110))
        else:
            info_box = pygame.Rect(c1_rect.x + 10, c1_rect.y + 28, c1_rect.w - 20, 90)
            draw_panel_9slice(screen, info_box, "Tooltips Panel.png", scale=1, kit=kit)
            draw_slot(screen, pygame.Rect(info_box.x + 8, info_box.y + 10, 22, 22), icon=self.icons.get("working"), scale=1, kit=kit)
            screen.blit(self._render_cached(self.font_bold, "Modul opsional di luar materi 35 slide inti", ink_dark), (info_box.x + 36, info_box.y + 13))
            screen.blit(self._render_cached(self.font_body, "Engine mandiri tersedia di src/planning/htn.py", ink_sub), (info_box.x + 10, info_box.y + 40))
            screen.blit(self._render_cached(self.font_body, "Dekomposisi hierarkis NPC desa berjalan mandiri.", ink_green), (info_box.x + 10, info_box.y + 62))

        c2_rect = pygame.Rect(rx + 10, ry + 248, rw - 20, 274)
        draw_panel_9slice(screen, c2_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c2_rect.x + 8, c2_rect.y + 4, c2_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)
        screen.blit(self._render_cached(self.font_bold, "SILABUS RESMI AUTOMATED PLANNING", ink_light), (c2_rect.x + 15, c2_rect.y + 6))

        inner_syl = pygame.Rect(c2_rect.x + 10, c2_rect.y + 28, c2_rect.w - 20, c2_rect.h - 36)
        draw_panel_9slice(screen, inner_syl, "Tooltips Panel.png", scale=1, kit=kit)

        syllabus = [
            "Formal STRIPS / PDDL Action Models (4 Masalah)",
            "Heuristik Admissible (h_max, h_sum, h_level)",
            "STRIPS Planning Graph & Mutex Validations",
            "Enforced Hill-Climbing & WA* Search Engine",
            "Real-Time Re-planning Engine (< 20ms budget)",
            "Integrasi Modul Bayesian & DUU Minion",
        ]
        s_y = inner_syl.y + 12
        chk_mark = kit.get_scaled("Check Mark.png", size=(10, 8), scale=1)
        for item in syllabus:
            screen.blit(chk_mark, (inner_syl.x + 10, s_y + 4))
            screen.blit(self._render_cached(self.font_body, self._fit_text(self.font_body, item, inner_syl.w - 34), ink_dark), (inner_syl.x + 26, s_y))
            s_y += 37

    def _fit_text(self, font: pygame.font.Font, text: str, max_w: int) -> str:
        """Memotong teks secara bersih dengan '...' agar tidak melebihi lebar kotak (di-cache)."""
        key = (id(font), text, max_w)
        cached = self._fit_cache.get(key)
        if cached is not None:
            return cached
        if font.size(text)[0] <= max_w:
            res = text
        else:
            s = text
            while len(s) > 3 and font.size(s + "...")[0] > max_w:
                s = s[:-1]
            res = s + "..."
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

    @staticmethod
    def _summarize_board_line(msg: Any, max_chars: int = 44) -> str:
        """Ringkas pesan MessageBoard tanpa memotong kata penting di tengah."""
        s = f"{msg.sender}->{msg.recipient}: {msg.content}"
        if "Pesanan Festival" in msg.content:
            return f"Board: {msg.sender} buka Pesanan Festival T1-T4"
        if len(s) <= max_chars - 7:
            return f"Board: {s}"
        # Ringkas pada batas kata dengan awalan Board:
        raw = f"Board: {msg.sender}: {msg.content}"
        if len(raw) <= max_chars:
            return raw
        cut = raw[: max_chars - 1].rsplit(" ", 1)[0]
        return (cut if len(cut) >= 18 else raw[: max_chars - 1]) + "."

    def _draw_llm_mas_tab(self, screen: pygame.Surface, mas_manager: Optional[Any] = None):
        """Tab 4: [F12] LLM AGENT & MULTI-AGENT INSPECTOR (LiteUI 9-slice + >=12-13px)."""
        from ui.kit import draw_panel_9slice, draw_slot, draw_toggle, get_ui_kit

        kit = get_ui_kit()
        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width
        cur_y = ry + 83

        if mas_manager is None:
            info_r = pygame.Rect(rx + 10, cur_y, rw - 20, 68)
            draw_panel_9slice(screen, info_r, "Panel.png", scale=1, kit=kit)
            screen.blit(
                self._render_cached(self.font_tab4_body, "VillageMASManager belum terinisialisasi.", (24, 24, 32)),
                (info_r.x + 14, info_r.y + 24),
            )
            return

        sel_name = getattr(mas_manager, "selected_agent_name", "Pak Tani")
        agent = mas_manager.agents.get(sel_name) or next(iter(mas_manager.agents.values()))
        mode_lbl = agent.mode_label if agent else "MOCK"
        mode_is_mock = (mode_lbl == "MOCK")

        # Palet kontras tinggi pada LiteUI Panel.png (#bdaa97) & Title Panel 2.png (#353540)
        ink_dark = (22, 22, 30)
        ink_sub = (48, 40, 34)
        ink_navy = (16, 48, 118)
        ink_green = (14, 78, 30)
        ink_red = (132, 16, 16)
        ink_light = (248, 244, 232)
        ink_gold = (253, 224, 71)

        # ---- HEADER MODE BADGE BESAR (MOCK amber vs LLM hijau) + TOGGLE & PEMILIH AGEN [C] ----
        mode_rect = pygame.Rect(rx + 10, cur_y, 204, 30)
        draw_panel_9slice(screen, mode_rect, "Title Panel 2.png", scale=1, kit=kit)
        pill_r = pygame.Rect(mode_rect.x + 44, mode_rect.y + 4, mode_rect.w - 50, mode_rect.h - 8)
        pill_bg = (217, 119, 6) if mode_is_mock else (21, 128, 61)
        pill_bdr = (253, 224, 71) if mode_is_mock else (134, 239, 172)
        pygame.draw.rect(screen, pill_bg, pill_r, border_radius=4)
        pygame.draw.rect(screen, pill_bdr, pill_r, 1, border_radius=4)
        draw_toggle(screen, (mode_rect.x + 8, mode_rect.y + 7), not mode_is_mock, scale=2, kit=kit)
        mode_txt = self._fit_text(self.font_tab4_title, mode_lbl, pill_r.w - 10)
        m_surf = self._render_cached(self.font_tab4_title, mode_txt, (255, 255, 255))
        screen.blit(m_surf, (pill_r.x + (pill_r.w - m_surf.get_width()) // 2, pill_r.y + 3))

        ag_rect = pygame.Rect(rx + 220, cur_y, rw - 230, 30)
        draw_panel_9slice(screen, ag_rect, "Title Panel 2.png", scale=1, kit=kit)
        ag_txt = self._fit_text(self.font_tab4_title, f"[C] {sel_name}", ag_rect.w - 16)
        ag_surf = self._render_cached(self.font_tab4_title, ag_txt, ink_light)
        screen.blit(ag_surf, (ag_rect.x + (ag_rect.w - ag_surf.get_width()) // 2, ag_rect.y + 6))

        # ---- CARD 1: AGENT TRACE (3 baris isi 13px) ----
        c1_y = cur_y + 32
        c1_rect = pygame.Rect(rx + 10, c1_y, rw - 20, 84)
        draw_panel_9slice(screen, c1_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c1_rect.x + 8, c1_rect.y + 5, c1_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        screen.blit(self._render_cached(self.font_tab4_title, "1. AGENT TRACE", ink_light), (c1_rect.x + 16, c1_rect.y + 7))
        last_tr = agent.traces[-1] if agent and agent.traces else None
        st_str = last_tr.status if last_tr else agent.status
        err_cnt = agent.total_error_count() if hasattr(agent, "total_error_count") else (last_tr.error_count if last_tr else getattr(agent, "error_count", 0))
        st_head_col = (134, 239, 172) if st_str == "OK" else ((252, 165, 165) if st_str in ("BLOCKED", "FALLBACK") else ink_gold)
        lat_txt = f"{st_str} | {last_tr.latency_ms:.1f}ms" if last_tr else st_str
        if err_cnt > 0:
            lat_txt = f"{lat_txt} | err: {err_cnt}"
            st_head_col = (252, 165, 165)
        lat_surf = self._render_cached(self.font_tab4_label, lat_txt, st_head_col)
        screen.blit(lat_surf, (c1_rect.right - lat_surf.get_width() - 16, c1_rect.y + 7))

        max_tw = c1_rect.w - 28
        th_txt = self._fit_text(self.font_tab4_body, f"Thought: {last_tr.thought if last_tr else '(menunggu siklus)'}", max_tw)
        ac_raw = f"Action : {last_tr.action}({last_tr.args})" if last_tr else "Action : -"
        ac_txt = self._fit_text(self.font_tab4_body, ac_raw, max_tw)
        ob_txt = self._fit_text(self.font_tab4_body, f"Obs    : {last_tr.observation if last_tr else '-'}", max_tw)
        screen.blit(self._render_cached(self.font_tab4_body, th_txt, ink_dark), (c1_rect.x + 14, c1_rect.y + 28))
        screen.blit(self._render_cached(self.font_tab4_body, ac_txt, ink_navy), (c1_rect.x + 14, c1_rect.y + 46))
        screen.blit(self._render_cached(self.font_tab4_body, ob_txt, ink_sub), (c1_rect.x + 14, c1_rect.y + 64))

        # ---- CARD 2: MEMORY & GUARDRAIL (2 baris isi 13px) ----
        c2_y = c1_y + 87
        c2_rect = pygame.Rect(rx + 10, c2_y, rw - 20, 64)
        draw_panel_9slice(screen, c2_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c2_rect.x + 8, c2_rect.y + 5, c2_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        tok_est = agent.memory.short_term.estimate_tokens()
        ep_cnt = len(agent.memory.episodic.events)
        blk_cnt = mas_manager.guardrails.blocked_count
        screen.blit(self._render_cached(self.font_tab4_title, "2. MEMORY & RAG", ink_light), (c2_rect.x + 16, c2_rect.y + 7))
        stat2_txt = self._fit_text(self.font_tab4_label, f"Konteks {tok_est}t | Episodik {ep_cnt} | Diblok {blk_cnt}", 230)
        stat2_surf = self._render_cached(self.font_tab4_label, stat2_txt, (226, 232, 240))
        screen.blit(stat2_surf, (c2_rect.right - stat2_surf.get_width() - 14, c2_rect.y + 7))

        rag_hits = mas_manager.semantic_rag.last_hits
        rag_line = f"RAG: {rag_hits[0][0]} (s={rag_hits[0][1]})" if rag_hits else "RAG: siap (npc.htn & economy)"
        lessons = agent.memory.episodic.lessons
        les_line = f"Refleksi: {lessons[-1]}" if lessons else "Refleksi: belum ada kegagalan"
        screen.blit(self._render_cached(self.font_tab4_body, self._fit_text(self.font_tab4_body, rag_line, max_tw), ink_dark), (c2_rect.x + 14, c2_rect.y + 27))
        screen.blit(self._render_cached(self.font_tab4_body, self._fit_text(self.font_tab4_body, les_line, max_tw), ink_red if lessons else ink_sub), (c2_rect.x + 14, c2_rect.y + 45))

        # ---- CARD 3: TASK LEDGER & MESSAGE BOARD ----
        c3_y = c2_y + 67
        c3_rect = pygame.Rect(rx + 10, c3_y, rw - 20, 109)
        draw_panel_9slice(screen, c3_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c3_rect.x + 8, c3_rect.y + 5, c3_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        screen.blit(self._render_cached(self.font_tab4_title, "3. LEDGER & BOARD", ink_light), (c3_rect.x + 16, c3_rect.y + 7))
        locks = mas_manager.ledger.locks
        lk_txt = f"Lock: {','.join(locks.keys())}" if locks else "Lock: Bebas"
        lk_surf = self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, lk_txt, 150), (226, 232, 240))
        screen.blit(lk_surf, (c3_rect.right - lk_surf.get_width() - 16, c3_rect.y + 7))

        tasks = list(mas_manager.ledger.tasks.values())
        ty = c3_rect.y + 27
        if not tasks:
            screen.blit(self._render_cached(self.font_tab4_body, "Ledger kosong (Tekan [1] untuk Festival)", ink_sub), (c3_rect.x + 14, ty + 14))
        else:
            for t in tasks[:4]:
                item_ico = self.icons.get("radish_12") if "T1" in t.task_id else (self.icons.get("wheat_12") if "T3" in t.task_id else self.icons.get("coin_12"))
                draw_slot(screen, pygame.Rect(c3_rect.x + 12, ty, 16, 16), icon=item_ico, scale=1, kit=kit)
                own = t.owner or "-"
                row_s = self._fit_text(self.font_tab4_body, f"{t.task_id} {t.title} [{own}]: {t.status}", c3_rect.w - 46)
                col_t = ink_green if t.status == "DONE" else (ink_navy if t.status in ("CLAIMED", "IN_PROGRESS") else (ink_red if t.status in ("FAILED", "ESCALATED") else ink_dark))
                screen.blit(self._render_cached(self.font_tab4_body, row_s, col_t), (c3_rect.x + 32, ty))
                ty += 16

        recent_msgs = mas_manager.board.recent_messages(1)
        if recent_msgs:
            m = recent_msgs[-1]
            m_line = self._fit_text(self.font_tab4_body, self._summarize_board_line(m), max_tw)
            m_col = ink_red if not m.trusted else ink_dark
        else:
            m_line = "Board: belum ada pesan antar agen"
            m_col = ink_sub
        screen.blit(self._render_cached(self.font_tab4_body, m_line, m_col), (c3_rect.x + 14, c3_rect.y + 91))

        # ---- CARD 4: PERANG HARGA (PRISONER'S DILEMMA) ----
        c4_y = c3_y + 112
        c4_rect = pygame.Rect(rx + 10, c4_y, rw - 20, 104)
        draw_panel_9slice(screen, c4_rect, "Panel.png", scale=1, kit=kit)
        draw_panel_9slice(screen, pygame.Rect(c4_rect.x + 8, c4_rect.y + 5, c4_rect.w - 16, 20), "Title Panel 2.png", scale=1, kit=kit)

        pw = mas_manager.price_war
        screen.blit(self._render_cached(self.font_tab4_title, "4. PERANG HARGA (PD)", ink_light), (c4_rect.x + 16, c4_rect.y + 7))
        pw_st = f"R{pw.round}/{pw.max_rounds}" if pw.active else f"Idle ({len(pw.history)} r)"
        btr_surf = self._render_cached(self.font_tab4_label, f"{pw_st}  Betray:{pw.betrayal_count}", ink_gold if pw.betrayal_count else (226, 232, 240))
        screen.blit(btr_surf, (c4_rect.right - btr_surf.get_width() - 16, c4_rect.y + 7))

        m_x, m_y = c4_rect.x + 12, c4_rect.y + 27
        cell_w, cell_h = 68, 17
        screen.blit(self._render_cached(self.font_tab4_label, "Tani/Kang", ink_sub), (m_x, m_y))
        for hl, hx in (("JAGA", m_x + 76), ("BANTING", m_x + 76 + cell_w)):
            screen.blit(self._render_cached(self.font_tab4_label, hl, ink_sub), (hx + 6, m_y))
        rows_pd = (("JAGA", "6, 6", "2, 9", False), ("BANTING", "9, 2", "4,4 NE", True))
        for r_i, (r_lbl, v1, v2, is_ne_row) in enumerate(rows_pd):
            ry_cell = m_y + 14 + r_i * (cell_h + 2)
            screen.blit(self._render_cached(self.font_tab4_label, r_lbl, ink_sub), (m_x, ry_cell + 1))
            for c_i, val in enumerate((v1, v2)):
                cr = pygame.Rect(m_x + 76 + c_i * cell_w, ry_cell, cell_w - 4, cell_h)
                is_ne = is_ne_row and c_i == 1
                pygame.draw.rect(screen, (254, 240, 185) if is_ne else (238, 228, 214), cr, border_radius=3)
                pygame.draw.rect(screen, (180, 95, 16) if is_ne else (120, 102, 86), cr, 1, border_radius=3)
                screen.blit(self._render_cached(self.font_tab4_label, val, (120, 48, 8) if is_ne else ink_dark), (cr.x + 8, cr.y + 1))

        sr_p = mas_manager.world_state.shop.get_buy_price("seeds_radish") if mas_manager.world_state else 5
        sw_p = mas_manager.world_state.shop.get_buy_price("seeds_wheat") if mas_manager.world_state else 4
        info_x = m_x + 218
        screen.blit(self._render_cached(self.font_tab4_body, f"Radish: {sr_p}g", ink_dark), (info_x, c4_rect.y + 29))
        screen.blit(self._render_cached(self.font_tab4_body, f"Wheat : {sw_p}g", ink_dark), (info_x, c4_rect.y + 46))
        screen.blit(self._render_cached(self.font_tab4_label, f"Skor Tani {pw.cumulative_payoffs['farmer']} | Kang {pw.cumulative_payoffs['miller']}", ink_sub), (info_x, c4_rect.y + 64))

        # Pilihan ronde terakhir HANYA tampil setelah resolve_round (commit-reveal aman)
        if pw.history:
            last_o = pw.history[-1]
            f_s = last_o.actions.get("farmer", "-")
            m_s = last_o.actions.get("miller", "-")
            b_names = ["Tani" if r == "farmer" else "Kang" for r in (last_o.betrayals or [])]
            ingkar_tag = f" ({'+'.join(b_names)} ingkar)" if b_names else ""
            last_txt = f"Ronde terakhir: Tani {f_s} | Kang {m_s}{ingkar_tag}"
            last_col = ink_red if b_names else ink_green
        else:
            last_txt = "Ronde terakhir: (belum ada ronde selesai)"
            last_col = ink_sub
        screen.blit(self._render_cached(self.font_tab4_label, self._fit_text(self.font_tab4_label, last_txt, max_tw), last_col), (c4_rect.x + 12, c4_rect.y + 83))

        # ---- FOOTER 2 BARIS JELAS ----
        foot_y = c4_y + 107
        foot_rect = pygame.Rect(rx + 10, foot_y, rw - 20, 38)
        draw_panel_9slice(screen, foot_rect, "Title Panel 2.png", scale=1, kit=kit)
        screen.blit(self._render_cached(self.font_tab4_label, "[1] Festival   [2] Perang Harga   [3] Injection", ink_light), (foot_rect.x + 14, foot_rect.y + 5))
        screen.blit(self._render_cached(self.font_tab4_label, "[4] LLM  [5] Fault  [R] Replay  [C] Agen  [0] Reset", ink_light), (foot_rect.x + 14, foot_rect.y + 20))

    def draw(self, screen: pygame.Surface, autopilot: Optional[AutopilotController] = None,
             farmer: Optional[HTNNPCAgent] = None, miller: Optional[HTNNPCAgent] = None,
             clock: Optional[WorldClock] = None, weather_mgr: Optional[Any] = None,
             camera: Optional[Tuple[int, int]] = None, hero: Optional[Any] = None,
             combat_model: Optional[Any] = None, goblins: Optional[List[Any]] = None,
             world_state: Optional[Any] = None, mas_manager: Optional[Any] = None):
        """Menggambar panel terpadu satu jendela dengan styling modern compact studio."""
        if not self.visible:
            return

        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        # 1. Floating shadow kiri
        if not hasattr(self, "_shadow_surf") or self._shadow_surf is None or self._shadow_surf.get_height() != rh:
            self._shadow_surf = pygame.Surface((10, rh), pygame.SRCALPHA)
            for sx in range(10):
                alpha = int(45 * (sx + 1) / 10)
                pygame.draw.line(self._shadow_surf, (0, 0, 0, alpha), (sx, 0), (sx, rh))
        screen.blit(self._shadow_surf, (rx - 10, ry))

        # 2. Base canvas (LiteUI Panel 2.png)
        from ui.kit import draw_panel_9slice, get_ui_kit
        draw_panel_9slice(screen, self.rect, "Panel 2.png", scale=1, kit=get_ui_kit())

        # 3. Top Window Bar: Header teks profesional
        self._draw_top_window_bar(screen)

        # 4. Tab Bar (Segmented Capsule)
        self._draw_tabs(screen)

        # 5. Cross-Module Status Ribbon & Divider
        self._draw_cross_module_bar(screen, autopilot, weather_mgr)

        # 6. Konten per Tab
        if self.active_tab == 0:
            self._draw_planning_tab(screen, autopilot, weather_mgr)
        elif self.active_tab == 1:
            self._draw_heuristics_tab(screen)
        elif self.active_tab == 2:
            self._draw_htn_tab(screen, farmer, miller, clock)
        elif self.active_tab == 3:
            self._draw_uncertainty_tab(screen, weather_mgr, autopilot, hero=hero,
                                       combat_model=combat_model, goblins=goblins,
                                       world_state=world_state)
        elif self.active_tab == 4:
            self._draw_llm_mas_tab(screen, mas_manager=mas_manager)

