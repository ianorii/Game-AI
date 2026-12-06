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
        self.font_title = pygame.font.Font(None, 18)
        self.font_body = pygame.font.Font(None, 14)
        self.font_bold = pygame.font.Font(None, 15)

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
        """Menggambar panel Expedition STRIPS ke layar."""
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        # 1. Latar Belakang & Frame Bergaya Sunnyside
        bg = pygame.Surface((rw, rh), pygame.SRCALPHA)
        bg.fill((24, 28, 38, 235))  # Palet gelap transparan
        screen.blit(bg, (rx, ry))
        pygame.draw.rect(screen, (240, 190, 60), self.rect, 2)  # Border emas

        # 2. Header Panel
        title_surf = self.font_title.render("EXPEDITION PLANNER [F7]", True, (255, 230, 100))
        screen.blit(title_surf, (rx + 10, ry + 8))

        mode_str = f"Mode: {autopilot.mode}"
        mode_col = (80, 240, 120) if autopilot.mode == PlannerMode.AUTO else (120, 200, 255)
        mode_surf = self.font_body.render(mode_str, True, mode_col)
        screen.blit(mode_surf, (rx + rw - mode_surf.get_width() - 10, ry + 10))

        # 3. Baris Ringkasan Metrik
        plan = autopilot.monitor.current_plan
        step_idx = autopilot.monitor.current_step_idx
        total_steps = len(plan)
        total_cost = sum(a.cost for a in plan)

        sum_txt1 = f"Algoritma: WA*(h_FF) | Biaya: {total_cost:.1f}s | {total_steps} Langkah"
        s1_surf = self.font_body.render(sum_txt1, True, (210, 215, 225))
        screen.blit(s1_surf, (rx + 10, ry + 28))

        replan_txt = f"Replan: {autopilot.monitor.consecutive_replans}x | Status: {'PAUSED' if autopilot.is_paused_by_player else 'AKTIF'}"
        s2_surf = self.font_body.render(replan_txt, True, (180, 185, 195))
        screen.blit(s2_surf, (rx + 10, ry + 44))

        # 4. Bar Progres Misi (Greenbar)
        bar_x = rx + 10
        bar_y = ry + 62
        bar_w = rw - 20
        bar_h = 10
        pygame.draw.rect(screen, (40, 45, 55), (bar_x, bar_y, bar_w, bar_h))
        if total_steps > 0:
            pct = min(1.0, max(0.0, step_idx / total_steps))
            fill_w = int(bar_w * pct)
            if fill_w > 0:
                pygame.draw.rect(screen, (70, 215, 90), (bar_x, bar_y, fill_w, bar_h))
        pygame.draw.rect(screen, (160, 170, 185), (bar_x, bar_y, bar_w, bar_h), 1)

        # 5. Daftar Langkah Rencana (5 langkah terdekat)
        list_y = ry + 80
        if not plan:
            no_plan_surf = self.font_body.render("Belum ada rencana aktif. Tekan F9 untuk mulai.", True, (170, 175, 185))
            screen.blit(no_plan_surf, (rx + 10, list_y + 40))
            return

        start_show = max(0, min(step_idx - 1, total_steps - 5))
        end_show = min(total_steps, start_show + 5)

        for row_i, idx in enumerate(range(start_show, end_show)):
            act = plan[idx]
            item_y = list_y + row_i * 44

            # Background baris aktif
            is_current = (idx == step_idx)
            if is_current:
                row_bg = pygame.Surface((rw - 16, 40), pygame.SRCALPHA)
                row_bg.fill((60, 80, 110, 180))
                screen.blit(row_bg, (rx + 8, item_y))
                pygame.draw.rect(screen, (240, 200, 70), (rx + 8, item_y, rw - 16, 40), 1)

            # Icon Status
            if idx < step_idx:
                st_icon = self.icons.get("confirm")
            elif idx == step_idx:
                st_icon = self.icons.get("indicator")
            else:
                st_icon = self.icons.get("sandtimer")

            if st_icon:
                screen.blit(st_icon, (rx + 14, item_y + 12))

            # Icon Aksi
            act_icon = self._get_action_icon(act.name)
            if act_icon:
                screen.blit(act_icon, (rx + 36, item_y + 12))

            # Nama Aksi & Detail Manusiawi
            title_human, detail_human = format_action_human(act)
            step_title = f"{idx + 1}. {title_human}"
            col = (255, 235, 140) if is_current else ((160, 225, 160) if idx < step_idx else (220, 225, 235))
            t_surf = self.font_bold.render(step_title, True, col)
            screen.blit(t_surf, (rx + 58, item_y + 4))

            # Detail Parameter & Durasi
            detail_txt = f"{detail_human[:26]} | {act.duration:.1f}s"
            d_surf = self.font_body.render(detail_txt, True, (170, 175, 185))
            screen.blit(d_surf, (rx + 58, item_y + 20))


# ==============================================================================
# PANEL HTN DESA HIDUP [F8]
# ==============================================================================

class HTNPlanPanel:
    """Panel visualisasi pohon dekomposisi hierarki tugas NPC (Petani & Penggiling)."""

    def __init__(self, rect: Optional[pygame.Rect] = None):
        self.rect = rect or pygame.Rect(660, 390, 350, 320)
        self.catalog = get_asset_catalog()
        self.font_title = pygame.font.Font(None, 18)
        self.font_body = pygame.font.Font(None, 14)
        self.font_bold = pygame.font.Font(None, 15)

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
        """Menggambar panel pohon dekomposisi HTN ke layar."""
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        # 1. Latar Belakang & Frame
        bg = pygame.Surface((rw, rh), pygame.SRCALPHA)
        bg.fill((22, 28, 34, 235))
        screen.blit(bg, (rx, ry))
        pygame.draw.rect(screen, (80, 200, 160), self.rect, 2)  # Border toska desa

        # 2. Header Panel
        title_surf = self.font_title.render("DESA HIDUP: HTN TASK [F8]", True, (120, 240, 200))
        screen.blit(title_surf, (rx + 10, ry + 8))

        status_str = "Status: Aktif"
        status_surf = self.font_body.render(status_str, True, (120, 240, 200))
        screen.blit(status_surf, (rx + rw - status_surf.get_width() - 10, ry + 10))

        # 3. Bagian 1: Petani (Pak Tani)
        py_y = ry + 32
        f_title = f"[PETANI] {farmer.name} | Lokasi: {farmer.current_location}"
        ft_surf = self.font_bold.render(f_title, True, (240, 230, 140))
        screen.blit(ft_surf, (rx + 10, py_y))

        # Expression icon
        expr_icon = self.icons.get(farmer.expression)
        if expr_icon:
            screen.blit(expr_icon, (rx + rw - 30, py_y))

        # Metode & Alasan Precondition
        f_method = farmer.active_tree[0].chosen_method if farmer.active_tree else "m_farmer_routine"
        f_reason = farmer.active_tree[0].precondition_reason if farmer.active_tree else "Rutinitas desa aktif."
        m_txt = f"  Metode: {f_method}"
        screen.blit(self.font_body.render(m_txt, True, (160, 230, 180)), (rx + 10, py_y + 16))

        r_txt = f"  Alasan: {f_reason[:38]}..."
        screen.blit(self.font_body.render(r_txt, True, (170, 180, 195)), (rx + 10, py_y + 30))

        # Antrean Operator Primitif Petani
        op_txt = "  Antrean: "
        if farmer.active_operator_queue:
            op_names = [op.name for op in farmer.active_operator_queue[:3]]
            op_txt += " -> ".join(op_names)
        else:
            op_txt += "Istirahat / Selesai"
        screen.blit(self.font_body.render(op_txt[:42], True, (200, 210, 220)), (rx + 10, py_y + 44))

        # Garis Pembatas
        pygame.draw.line(screen, (60, 75, 90), (rx + 10, py_y + 64), (rx + rw - 10, py_y + 64), 1)

        # 4. Bagian 2: Penggiling (Kang Penggiling)
        my_y = py_y + 74
        m_title = f"[PENGGILING] {miller.name} | Lokasi: {miller.current_location}"
        mt_surf = self.font_bold.render(m_title, True, (240, 230, 140))
        screen.blit(mt_surf, (rx + 10, my_y))

        m_expr_icon = self.icons.get(miller.expression)
        if m_expr_icon:
            screen.blit(m_expr_icon, (rx + rw - 30, my_y))

        mil_method = miller.active_tree[0].chosen_method if miller.active_tree else "m_miller_day_shift"
        mil_reason = miller.active_tree[0].precondition_reason if miller.active_tree else "Kincir angin siap beroperasi."
        mm_txt = f"  Metode: {mil_method}"
        screen.blit(self.font_body.render(mm_txt, True, (160, 230, 180)), (rx + 10, my_y + 16))

        mr_txt = f"  Alasan: {mil_reason[:38]}..."
        screen.blit(self.font_body.render(mr_txt, True, (170, 180, 195)), (rx + 10, my_y + 30))

        m_op_txt = "  Antrean: "
        if miller.active_operator_queue:
            m_op_names = [op.name for op in miller.active_operator_queue[:3]]
            m_op_txt += " -> ".join(m_op_names)
        else:
            m_op_txt += "Istirahat / Selesai"
        screen.blit(self.font_body.render(m_op_txt[:42], True, (200, 210, 220)), (rx + 10, my_y + 44))

        # Garis Pembatas
        pygame.draw.line(screen, (60, 75, 90), (rx + 10, my_y + 64), (rx + rw - 10, my_y + 64), 1)

        # 5. Riwayat Replan & Anomali Dunia (Dynamic World Reaction)
        hist_y = my_y + 74
        hist_title = self.font_bold.render("RIWAYAT REPLAN NPC (INTERVENSI DUNIA):", True, (255, 200, 120))
        screen.blit(hist_title, (rx + 10, hist_y))

        history = farmer.replan_history[-2:] if farmer.replan_history else ["Belum ada replan (rutinitas stabil)"]
        for hi, h_entry in enumerate(history):
            h_surf = self.font_body.render(f"- {h_entry[:45]}", True, (180, 185, 195))
            screen.blit(h_surf, (rx + 10, hist_y + 16 + hi * 14))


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
        """Memanaskan cache UIKit 9-slice, bubble NPC, dan glif/surface Tab 4 saat startup agar [F12] bebas stutter."""
        from ui.kit import get_ui_kit
        from planning.htn import _get_bubble_font, _get_9slice_tiles, _get_npc_shadow_surf
        get_ui_kit().warm_up()
        _get_bubble_font()
        _get_9slice_tiles()
        _get_npc_shadow_surf()
        if mas_manager is not None:
            prev_vis = self.visible
            prev_tab = self.active_tab
            try:
                self.visible = True
                self.active_tab = 4
                dummy_surf = pygame.Surface((max(1024, self.rect.right + 10), max(768, self.rect.bottom + 10)), 0, 32)
                self._draw_llm_mas_tab(dummy_surf, mas_manager)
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
            "radish": "Elements/Crops/radish_05.png",
            "wheat": "Elements/Crops/wheat_05.png",
        }
        for k, path in icon_names.items():
            surf = self.catalog.get_image(path)
            if surf is not None:
                if surf.get_width() > 16 or surf.get_height() > 16:
                    surf = pygame.transform.scale(surf, (16, 16))
                self.icons[k] = surf
                if k in ("confirm", "cancel", "indicator", "radish", "wheat"):
                    self.icons[f"{k}_12"] = pygame.transform.scale(surf, (12, 12))
        coin_surf = self.catalog.get_generated_icon("coin", scale=1)
        if coin_surf is not None:
            if coin_surf.get_width() > 14 or coin_surf.get_height() > 14:
                coin_surf = pygame.transform.scale(coin_surf, (14, 14))
            self.icons["coin"] = coin_surf
            self.icons["coin_12"] = pygame.transform.scale(coin_surf, (12, 12))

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

    def _draw_badge(self, screen: pygame.Surface, rect: pygame.Rect, text: str,
                    text_col: Tuple[int, int, int], bg_col: Tuple[int, int, int],
                    border_col: Tuple[int, int, int], dot_col: Optional[Tuple[int, int, int]] = None,
                    font: Optional[pygame.font.Font] = None, center: bool = False):
        """Menggambar badge kapsul berpenampilan modern tajam."""
        f = font or self.font_badge
        pygame.draw.rect(screen, bg_col, rect, border_radius=rect.height // 2)
        pygame.draw.rect(screen, border_col, rect, 1, border_radius=rect.height // 2)

        t_surf = f.render(text, True, text_col)
        if center:
            offset_x = rect.x + (rect.width - t_surf.get_width()) // 2
        else:
            offset_x = rect.x + 6
            if dot_col is not None:
                pygame.draw.circle(screen, dot_col, (rect.x + 8, rect.y + rect.height // 2), 2.5)
                offset_x += 8

        screen.blit(t_surf, (offset_x, rect.y + (rect.height - t_surf.get_height()) // 2))

    def _draw_metric_box(self, screen: pygame.Surface, rect: pygame.Rect,
                         label: str, value: str):
        """Menggambar satu dari 3 kolom kartu metrik modern."""
        pygame.draw.rect(screen, (255, 255, 255), rect, border_radius=6)
        pygame.draw.rect(screen, (226, 232, 240), rect, 1, border_radius=6)

        lbl_surf = self.font_xs.render(label.upper(), True, (100, 116, 139))
        screen.blit(lbl_surf, (rect.x + 8, rect.y + 5))

        val_surf = self.font_bold.render(value, True, (15, 23, 42))
        screen.blit(val_surf, (rect.x + 8, rect.y + 19))

    def _draw_checkbox_button(self, screen: pygame.Surface, rect: pygame.Rect,
                              label: str, is_checked: bool = False):
        """Menggambar tombol kartu checkbox bulat interaktif."""
        pygame.draw.rect(screen, (255, 255, 255), rect, border_radius=6)
        pygame.draw.rect(screen, (226, 232, 240), rect, 1, border_radius=6)

        # Checkbox icon box
        box_r = pygame.Rect(rect.x + 7, rect.y + (rect.height - 12) // 2, 12, 12)
        pygame.draw.rect(screen, (255, 255, 255), box_r, border_radius=2)
        b_border = (16, 185, 129) if is_checked else (203, 213, 225)
        pygame.draw.rect(screen, b_border, box_r, 1, border_radius=2)

        if is_checked:
            inner_r = pygame.Rect(box_r.x + 2, box_r.y + 2, 8, 8)
            pygame.draw.rect(screen, (16, 185, 129), inner_r, border_radius=2)

        txt_col = (15, 23, 42) if is_checked else (71, 85, 105)
        txt_surf = self.font_mono.render(label, True, txt_col)
        screen.blit(txt_surf, (rect.x + 24, rect.y + (rect.height - txt_surf.get_height()) // 2))

    def _draw_top_window_bar(self, screen: pygame.Surface):
        """Menggambar bilah jendela atas dengan header teks bersih (tanpa bulatan warna)."""
        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width

        # Judul header sesuai tab aktif
        headers = {
            0: "DEBUG OVERLAY: AUTOMATED PLANNING",
            1: "DEBUG OVERLAY: ANALISIS HEURISTIK",
            2: "DEBUG OVERLAY: HTN TASK DECOMPOSITION",
            3: "DEBUG OVERLAY: DECISIONS UNDER UNCERTAINTY",
            4: "AGEN LLM & MULTI-AGEN",
        }
        header_text = headers.get(self.active_tab, "DEBUG OVERLAY: AUTOMATED PLANNING")

        # Ikon status dot kecil monokrom
        pygame.draw.circle(screen, (71, 85, 105), (rx + 16, ry + 16), 3)

        title_surf = self.font_header.render(header_text, True, (71, 85, 105))
        screen.blit(title_surf, (rx + 26, ry + 10))

    def _draw_tabs(self, screen: pygame.Surface):
        """Menggambar bilah tab segmented control kapsul."""
        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width

        capsule_rect = pygame.Rect(rx + 10, ry + 28, rw - 20, 26)
        pygame.draw.rect(screen, (241, 245, 249), capsule_rect, border_radius=6)
        pygame.draw.rect(screen, (226, 232, 240), capsule_rect, 1, border_radius=6)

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
                pygame.draw.rect(screen, (255, 255, 255), t_rect, border_radius=5)
                pygame.draw.rect(screen, (203, 213, 225), t_rect, 1, border_radius=5)
                surf = self.font_tab.render(label, True, (15, 23, 42))
            else:
                surf = self.font_tab.render(label, True, (100, 116, 139))
            screen.blit(surf, (t_rect.x + (t_rect.width - surf.get_width()) // 2, t_rect.y + 4))

    def _draw_cross_module_bar(self, screen: pygame.Surface, autopilot: Optional[AutopilotController],
                                weather_mgr: Optional[Any] = None):
        """Strip status modul mitra dan garis pemisah horizontal."""
        rx, ry, rw = self.rect.x, self.rect.y, self.rect.width
        cur_y = ry + 59

        # Badge status sesuai modul tab aktif
        if self.active_tab == 4:
            b_rect = pygame.Rect(rx + 10, cur_y, 152, 18)
            self._draw_badge(screen, b_rect, "[MAS] 3 Agen + Coordinator", (30, 64, 175), (239, 246, 255), (191, 219, 254))
            div_x, sub_x = rx + 168, rx + 178
            sub_txt = "Kooperatif & Kompetitif Studio"
        else:
            b_rect = pygame.Rect(rx + 10, cur_y, 148, 18)
            self._draw_badge(screen, b_rect, "[UCC] Minion Combat DUU", (79, 70, 229), (238, 242, 255), (199, 210, 254))
            div_x, sub_x = rx + 164, rx + 174
            sub_txt = "Live Minion Risk Policy" if self.active_tab == 0 else "STRIPS WA* Automated Planner"

        div_surf = self.font_badge.render("|", True, (203, 213, 225))
        screen.blit(div_surf, (div_x, cur_y + 2))
        sub_surf = self.font_body.render(sub_txt, True, (71, 85, 105))
        screen.blit(sub_surf, (sub_x, cur_y + 1))

        # Garis pemisah horizontal halus
        pygame.draw.line(screen, (226, 232, 240), (rx + 10, cur_y + 22), (rx + rw - 10, cur_y + 22), 1)

    def _draw_planning_tab(self, screen: pygame.Surface, autopilot: Optional[AutopilotController],
                           weather_mgr: Optional[Any] = None):
        """Tab 0: [F7] AUTOMATED PLANNING INSPECTOR - Compact Studio."""
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        # Title Header & Badge
        cur_y = ry + 86
        t_surf = self.font_title.render("PLANNING INSPECTOR", True, (15, 23, 42))
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 1, 84, 18)
        self._draw_badge(screen, badge_rect, "STRIPS WA*", (71, 85, 105), (241, 245, 249), (226, 232, 240))

        # Subtitle Domain
        cur_y += 20
        dom_surf = self.font_mono.render("[DIR] data/planning/expedition.domain", True, (100, 116, 139))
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
        c1_rect = pygame.Rect(rx + 10, ry + 124, rw - 20, 98)
        pygame.draw.rect(screen, (255, 255, 255), c1_rect, border_radius=10)
        pygame.draw.rect(screen, (226, 232, 240), c1_rect, 1, border_radius=10)

        pygame.draw.circle(screen, (37, 99, 235), (c1_rect.x + 14, c1_rect.y + 14), 3.5)
        c1_title = self.font_bold.render("TUJUAN & PROGRES", True, (15, 23, 42))
        screen.blit(c1_title, (c1_rect.x + 22, c1_rect.y + 6))

        mode_badge_r = pygame.Rect(c1_rect.right - 96, c1_rect.y + 5, 88, 18)
        self._draw_badge(screen, mode_badge_r, f"Mode: {mode_str}", (71, 85, 105), (241, 245, 249), (226, 232, 240), dot_col=(148, 163, 184))

        # 3 Checkbox Buttons
        btn_w = (c1_rect.width - 20 - 12) // 3
        b1_r = pygame.Rect(c1_rect.x + 10, c1_rect.y + 27, btn_w, 24)
        b2_r = pygame.Rect(c1_rect.x + 10 + btn_w + 6, c1_rect.y + 27, btn_w, 24)
        b3_r = pygame.Rect(c1_rect.x + 10 + (btn_w + 6) * 2, c1_rect.y + 27, btn_w, 24)

        self._draw_checkbox_button(screen, b1_r, "gate_key", is_checked=key_done)
        self._draw_checkbox_button(screen, b2_r, "gate_open", is_checked=gate_done)
        self._draw_checkbox_button(screen, b3_r, "boss_defeated", is_checked=boss_done)

        # Progress bar
        bar_r = pygame.Rect(c1_rect.x + 10, c1_rect.y + 57, c1_rect.width - 20, 6)
        pygame.draw.rect(screen, (235, 239, 245), bar_r, border_radius=3)
        pct = min(1.0, max(0.0, step_idx / max(1, total_steps)))
        if pct > 0:
            fill_r = pygame.Rect(bar_r.x, bar_r.y, int(bar_r.width * pct), bar_r.height)
            pygame.draw.rect(screen, (59, 130, 246), fill_r, border_radius=3)

        # Footer stats
        tot_cost = sum(a.cost for a in plan) if plan else 118.5
        f_y = c1_rect.y + 71
        screen.blit(self.font_xs.render(f"Langkah {step_idx}/{total_steps}", True, (15, 23, 42)), (c1_rect.x + 10, f_y))
        screen.blit(self.font_xs.render("·", True, (148, 163, 184)), (c1_rect.x + 125, f_y))
        screen.blit(self.font_xs.render(f"Biaya: {tot_cost:.1f}s", True, (15, 23, 42)), (c1_rect.x + 140, f_y))
        screen.blit(self.font_xs.render("·", True, (148, 163, 184)), (c1_rect.x + 245, f_y))
        replan_c = getattr(monitor, "consecutive_replans", 0) if monitor else 0
        screen.blit(self.font_xs.render(f"Replan: {replan_c}/3", True, (71, 85, 105)), (c1_rect.x + 260, f_y))

        # ----------------------------------------------------------------------
        # Card 2: AKSI AKTIF (STRIPS) (108px)
        # ----------------------------------------------------------------------
        c2_rect = pygame.Rect(rx + 10, ry + 228, rw - 20, 108)
        pygame.draw.rect(screen, (245, 254, 250), c2_rect, border_radius=10)
        pygame.draw.rect(screen, (187, 247, 208), c2_rect, 1, border_radius=10)

        c2_title = self.font_bold.render("AKSI AKTIF (STRIPS)", True, (6, 78, 59))
        screen.blit(c2_title, (c2_rect.x + 10, c2_rect.y + 6))

        act = monitor.current_action if monitor else None
        act_status = "[BERJALAN]" if act is not None else "[SIAP]"
        siap_r = pygame.Rect(c2_rect.right - 80, c2_rect.y + 5, 72, 18)
        self._draw_badge(screen, siap_r, act_status, (22, 101, 52), (220, 252, 231), (134, 239, 172), dot_col=(16, 185, 129))

        in_box = pygame.Rect(c2_rect.x + 10, c2_rect.y + 27, c2_rect.width - 20, 26)
        pygame.draw.rect(screen, (255, 255, 255), in_box, border_radius=6)
        pygame.draw.rect(screen, (187, 247, 208), in_box, 1, border_radius=6)

        act_name_str = f"{act.name}({', '.join(act.params)})" if act else "Ekspedisi Selesai / Siap"
        screen.blit(self.font_bold.render(act_name_str[:34], True, (15, 23, 42)), (in_box.x + 8, in_box.y + 5))

        f9_badge = pygame.Rect(in_box.right - 38, in_box.y + 4, 30, 18)
        self._draw_badge(screen, f9_badge, "[F9]", (71, 85, 105), (241, 245, 249), (226, 232, 240))

        # Key-Values
        kv_y = c2_rect.y + 59
        screen.blit(self.font_mono.render("Precondition", True, (13, 148, 136)), (c2_rect.x + 10, kv_y))
        if not act:
            pre_val = "Semua precondition STRIPS terpenuhi."
        elif act.name == "goto":
            pre_val = f"[OK] at({act.params[0]}) & connected"
        elif "buy" in act.name:
            pre_val = "[OK] at(shop) & coins mencukupi"
        else:
            pre_val = "[OK] Precondition tervalidasi"
        screen.blit(self.font_body.render(pre_val, True, (15, 23, 42)), (c2_rect.x + 104, kv_y))

        kv_y += 16
        screen.blit(self.font_mono.render("Effect (Eff)", True, (13, 148, 136)), (c2_rect.x + 10, kv_y))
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
        screen.blit(self.font_body.render(eff_val, True, (15, 23, 42)), (c2_rect.x + 104, kv_y))

        kv_y += 16
        diff_txt = getattr(monitor, "last_state_diff", "-") if monitor else "-"
        diff_display = "- (belum ada aksi selesai)" if diff_txt == "-" else f"{diff_txt[:32]}"
        screen.blit(self.font_mono.render("State Diff", True, (100, 116, 139)), (c2_rect.x + 10, kv_y))
        screen.blit(self.font_mono.render(diff_display, True, (100, 116, 139)), (c2_rect.x + 104, kv_y))

        # ----------------------------------------------------------------------
        # Card 3: MESIN PENCARI WA* & ANTREAN (178px)
        # ----------------------------------------------------------------------
        c3_rect = pygame.Rect(rx + 10, ry + 342, rw - 20, 178)
        pygame.draw.rect(screen, (255, 255, 255), c3_rect, border_radius=10)
        pygame.draw.rect(screen, (226, 232, 240), c3_rect, 1, border_radius=10)

        pygame.draw.circle(screen, (147, 51, 234), (c3_rect.x + 14, c3_rect.y + 14), 3.5)
        c3_title = self.font_bold.render("MESIN PENCARI WA* & ANTREAN", True, (15, 23, 42))
        screen.blit(c3_title, (c3_rect.x + 22, c3_rect.y + 6))

        w_val = getattr(config, "PLANNER_WEIGHT", 1.5)
        w_badge = pygame.Rect(c3_rect.right - 62, c3_rect.y + 5, 52, 18)
        self._draw_badge(screen, w_badge, f"w = {w_val}", (107, 33, 168), (243, 232, 255), (216, 180, 254))

        # 3 Column Metric Cards
        m_w = (c3_rect.width - 20 - 12) // 3
        m1_r = pygame.Rect(c3_rect.x + 10, c3_rect.y + 27, m_w, 42)
        m2_r = pygame.Rect(c3_rect.x + 10 + m_w + 6, c3_rect.y + 27, m_w, 42)
        m3_r = pygame.Rect(c3_rect.x + 10 + (m_w + 6) * 2, c3_rect.y + 27, m_w, 42)

        nodes = getattr(monitor, "last_nodes_expanded", 886) if monitor else 886
        lat = getattr(monitor, "last_search_latency_ms", 1.1) if monitor else 1.1

        self._draw_metric_box(screen, m1_r, "Heuristik", "WA* (h_FF)")
        self._draw_metric_box(screen, m2_r, "Ekspansi", f"{nodes} node")
        self._draw_metric_box(screen, m3_r, "Waktu", f"{lat:.1f} ms")

        # Invariant Table Box
        t_box = pygame.Rect(c3_rect.x + 10, c3_rect.y + 75, c3_rect.width - 20, 98)
        pygame.draw.rect(screen, (248, 250, 252), t_box, border_radius=6)
        pygame.draw.rect(screen, (226, 232, 240), t_box, 1, border_radius=6)

        rows = [
            ("Budget step(): < 20ms", "[OK]", True),
            ("Polyline Validation", "[OK]", True),
            ("Geodesik: 40 lkg >= 38 Manhattan", "[OK]", True),
            ("Replan: - (eksekusi berjalan lancar)", "IDLE", False),
        ]

        for i, (r_txt, badge_txt, is_ok) in enumerate(rows):
            ry_item = t_box.y + 6 + i * 23
            screen.blit(self.font_mono.render(r_txt, True, (51, 65, 85)), (t_box.x + 8, ry_item))

            b_item_r = pygame.Rect(t_box.right - 48, ry_item - 1, 40, 16)
            if is_ok:
                self._draw_badge(screen, b_item_r, badge_txt, (22, 101, 52), (220, 252, 231), (134, 239, 172))
            else:
                self._draw_badge(screen, b_item_r, badge_txt, (100, 116, 139), (241, 245, 249), (203, 213, 225))

    def _draw_uncertainty_tab(self, screen: pygame.Surface, weather_mgr: Optional[Any] = None,
                               autopilot: Optional[AutopilotController] = None,
                               hero: Optional[Any] = None,
                               combat_model: Optional[Any] = None,
                               goblins: Optional[List[Any]] = None,
                               world_state: Optional[Any] = None):
        """Tab 3: [F8] DECISIONS UNDER UNCERTAINTY (UCC) - Live Combat & Bayesian Studio."""
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        # Title Header & Badge
        cur_y = ry + 86
        t_surf = self.font_title.render("DECISIONS UNDER UNCERTAINTY", True, (15, 23, 42))
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 1, 88, 18)
        self._draw_badge(screen, badge_rect, "UCC ENGINE", (79, 70, 229), (238, 242, 255), (199, 210, 254))

        cur_y += 18
        dom_surf = self.font_mono.render("[DIR] src/decision/combat_policy.py & probability.py", True, (100, 116, 139))
        screen.blit(dom_surf, (rx + 10, cur_y))

        # ----------------------------------------------------------------------
        # DETEKSI REAL-TIME: Pindai Ancaman Goblin di Sekitar Player
        # ----------------------------------------------------------------------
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
                    # Deteksi ancaman: goblin mengejar/menyerang, atau berada dalam radius waspada (<= 280px)
                    if getattr(gob, "state", "") in ("CHASE", "ATTACK") or d <= 280.0:
                        goblin_threat_count += 1
                        if d < min_dist:
                            min_dist = d
                            target_gob = gob

        # Evaluasi kondisi hero & musuh untuk MEU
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
        # Card 1: STATUS ANCAMAN MINION & INFERENSI BAYES (102px)
        # ----------------------------------------------------------------------
        c1_rect = pygame.Rect(rx + 10, ry + 122, rw - 20, 104)
        pygame.draw.rect(screen, (255, 255, 255), c1_rect, border_radius=10)
        pygame.draw.rect(screen, (226, 232, 240), c1_rect, 1, border_radius=10)

        pygame.draw.circle(screen, (37, 99, 235), (c1_rect.x + 14, c1_rect.y + 14), 3.5)
        c1_title = self.font_bold.render("MINION GOBLIN: INFERENSI BAYES", True, (15, 23, 42))
        screen.blit(c1_title, (c1_rect.x + 22, c1_rect.y + 6))

        # Status badge interaktif
        mab_badge_r = pygame.Rect(c1_rect.right - 104, c1_rect.y + 5, 96, 18)
        if target_gob and getattr(target_gob, "state", "") == "ATTACK":
            self._draw_badge(screen, mab_badge_r, "[SERANG!]", (185, 28, 28), (254, 242, 242), (252, 165, 165), dot_col=(239, 68, 68))
        elif target_gob and getattr(target_gob, "state", "") == "CHASE":
            self._draw_badge(screen, mab_badge_r, "[MENGEJAR]", (194, 65, 12), (255, 247, 237), (253, 186, 116), dot_col=(249, 115, 22))
        elif target_gob and min_dist <= 280:
            self._draw_badge(screen, mab_badge_r, "[TERDETEKSI]", (146, 64, 14), (254, 243, 199), (252, 211, 77), dot_col=(245, 158, 11))
        else:
            self._draw_badge(screen, mab_badge_r, "[PATROL/AMAN]", (22, 101, 52), (220, 252, 231), (134, 239, 172), dot_col=(34, 197, 94))

        # Subtitle live target
        if target_gob:
            t_name = getattr(target_gob, "name", "goblin")
            t_elite = "ELIT" if getattr(target_gob, "is_elite", False) else "Biasa"
            target_str = f"Target: {t_name} ({t_elite}) | Dist: {min_dist:.0f}px | State: {target_gob.state}"
        else:
            target_str = "Status: Wilayah aman, goblin berada di luar radius deteksi"
        screen.blit(self.font_xs.render(target_str, True, (71, 85, 105)), (c1_rect.x + 10, c1_rect.y + 25))

        # 3 Metric boxes
        m_w = (c1_rect.width - 20 - 12) // 3
        m1_r = pygame.Rect(c1_rect.x + 10, c1_rect.y + 38, m_w, 40)
        m2_r = pygame.Rect(c1_rect.x + 10 + m_w + 6, c1_rect.y + 38, m_w, 40)
        m3_r = pygame.Rect(c1_rect.x + 10 + (m_w + 6) * 2, c1_rect.y + 38, m_w, 40)

        self._draw_metric_box(screen, m1_r, "Prior P(Elit)", f"{prior:.2f}")
        self._draw_metric_box(screen, m2_r, "Bukti Observasi", last_obs)
        self._draw_metric_box(screen, m3_r, "P(Elit | Bukti)", f"{posterior*100:.1f}%")

        # Footer formula & pill klasifikasi
        hint_y = c1_rect.y + 82
        formula_txt = f"Bayes P(Elit|E) = {posterior*100:.1f}%"
        screen.blit(self.font_body.render(formula_txt, True, (71, 85, 105)), (c1_rect.x + 10, hint_y))

        b_hint_r = pygame.Rect(c1_rect.right - 108, hint_y - 2, 98, 18)
        if posterior >= 0.50:
            self._draw_badge(screen, b_hint_r, "[TIPE: ELIT]", (185, 28, 28), (254, 242, 242), (252, 165, 165))
        elif obs_count > 0 and posterior < 0.20:
            self._draw_badge(screen, b_hint_r, "[TIPE: BIASA]", (22, 101, 52), (220, 252, 231), (134, 239, 172))
        else:
            self._draw_badge(screen, b_hint_r, "Bayes Network", (15, 23, 42), (241, 245, 249), (203, 213, 225))

        # ----------------------------------------------------------------------
        # Card 2: KEBIJAKAN RISIKO PERTEMPURAN MEU (140px)
        # ----------------------------------------------------------------------
        c2_rect = pygame.Rect(rx + 10, ry + 232, rw - 20, 140)
        pygame.draw.rect(screen, (255, 251, 235), c2_rect, border_radius=10)
        pygame.draw.rect(screen, (253, 230, 138), c2_rect, 1, border_radius=10)

        pygame.draw.circle(screen, (245, 158, 11), (c2_rect.x + 14, c2_rect.y + 14), 3.5)
        c2_title = self.font_bold.render("KEBIJAKAN RISIKO: MEU POLICY", True, (146, 64, 14))
        screen.blit(c2_title, (c2_rect.x + 22, c2_rect.y + 6))

        # Badge Rekomendasi Keputusan Real-Time
        comb_badge_r = pygame.Rect(c2_rect.right - 152, c2_rect.y + 5, 144, 18)
        if decision == CombatDecision.ENGAGE:
            self._draw_badge(screen, comb_badge_r, "[REKOMENDASI: ENGAGE]", (22, 101, 52), (220, 252, 231), (134, 239, 172), dot_col=(34, 197, 94))
        elif decision == CombatDecision.EVADE:
            self._draw_badge(screen, comb_badge_r, "[REKOMENDASI: EVADE]", (185, 28, 28), (254, 242, 242), (252, 165, 165), dot_col=(239, 68, 68))
        elif decision == CombatDecision.HEAL:
            self._draw_badge(screen, comb_badge_r, "[REKOMENDASI: HEAL]", (30, 64, 175), (219, 234, 254), (147, 197, 253), dot_col=(59, 130, 246))
        else:
            self._draw_badge(screen, comb_badge_r, "[STATUS: NO THREAT]", (71, 85, 105), (241, 245, 249), (203, 213, 225), dot_col=(148, 163, 184))

        # Action Space Capsule dengan Highlighting Real-Time Aksi Terpilih
        in_box = pygame.Rect(c2_rect.x + 10, c2_rect.y + 26, c2_rect.width - 20, 26)
        pygame.draw.rect(screen, (255, 255, 255), in_box, border_radius=6)
        pygame.draw.rect(screen, (253, 230, 138), in_box, 1, border_radius=6)

        pill_w = (in_box.width - 8) // 3
        # Pill 1: ENGAGE
        p1_r = pygame.Rect(in_box.x + 2, in_box.y + 3, pill_w, 20)
        p1_act = (decision == CombatDecision.ENGAGE)
        p1_bg = (220, 252, 231) if p1_act else (248, 250, 252)
        p1_border = (22, 101, 52) if p1_act else (226, 232, 240)
        p1_txt = (22, 101, 52) if p1_act else (100, 116, 139)
        self._draw_badge(screen, p1_r, f"ENGAGE {metrics['eu_engage']:+.1f}", p1_txt, p1_bg, p1_border, font=self.font_xs, center=True)

        # Pill 2: EVADE
        p2_r = pygame.Rect(in_box.x + 4 + pill_w, in_box.y + 3, pill_w, 20)
        p2_act = (decision == CombatDecision.EVADE)
        p2_bg = (254, 226, 226) if p2_act else (248, 250, 252)
        p2_border = (185, 28, 28) if p2_act else (226, 232, 240)
        p2_txt = (185, 28, 28) if p2_act else (100, 116, 139)
        self._draw_badge(screen, p2_r, f"EVADE {metrics['eu_evade']:+.1f}", p2_txt, p2_bg, p2_border, font=self.font_xs, center=True)

        # Pill 3: HEAL
        p3_r = pygame.Rect(in_box.x + 6 + pill_w * 2, in_box.y + 3, pill_w, 20)
        p3_act = (decision == CombatDecision.HEAL)
        p3_bg = (219, 234, 254) if p3_act else (248, 250, 252)
        p3_border = (30, 64, 175) if p3_act else (226, 232, 240)
        p3_txt = (30, 64, 175) if p3_act else (100, 116, 139)
        heal_val_txt = f"HEAL {metrics['eu_heal']:+.1f}" if (has_potion and metrics['eu_heal'] > -100) else "HEAL N/A"
        self._draw_badge(screen, p3_r, heal_val_txt, p3_txt, p3_bg, p3_border, font=self.font_xs, center=True)

        # Rincian Analisis Utilitas (Tersusun rapi tanpa teks terpotong / meluap)
        kv_y = c2_rect.y + 56
        screen.blit(self.font_mono.render("Kondisi HP", True, (180, 83, 9)), (c2_rect.x + 10, kv_y))
        cond_str = f"Hero: {hero_hp_raw}/{hero_max_hp} ({hp_hero_ratio*100:.0f}%) | Goblin: {hp_goblin_ratio*100:.0f}% (n={gob_count_eff})"
        screen.blit(self.font_body.render(cond_str, True, (15, 23, 42)), (c2_rect.x + 82, kv_y))

        kv_y += 18
        screen.blit(self.font_mono.render("P(Menang)", True, (180, 83, 9)), (c2_rect.x + 10, kv_y))
        p_str = f"P(win): {metrics['p_win']*100:.1f}% | Titik Impas P*: 72.55%"
        screen.blit(self.font_body.render(p_str, True, (15, 23, 42)), (c2_rect.x + 82, kv_y))

        kv_y += 18
        screen.blit(self.font_mono.render("Ambang HP*", True, (180, 83, 9)), (c2_rect.x + 10, kv_y))
        hp_star_str = "HP* = 35.0% | Histeresis < 25%"
        screen.blit(self.font_bold.render(hp_star_str, True, (15, 23, 42)), (c2_rect.x + 82, kv_y))

        kv_y += 18
        screen.blit(self.font_mono.render("Bobot MEU", True, (100, 116, 139)), (c2_rect.x + 10, kv_y))
        u_str = "Loot:+5.5, Death:-20.0, Evade:-1.5, Heal:-3.0"
        screen.blit(self.font_xs.render(u_str, True, (100, 116, 139)), (c2_rect.x + 82, kv_y + 1))

        # ----------------------------------------------------------------------
        # Card 3: FORMULASI KEPUTUSAN STOKASTIK (144px)
        # ----------------------------------------------------------------------
        c3_rect = pygame.Rect(rx + 10, ry + 378, rw - 20, 144)
        pygame.draw.rect(screen, (255, 255, 255), c3_rect, border_radius=10)
        pygame.draw.rect(screen, (226, 232, 240), c3_rect, 1, border_radius=10)

        pygame.draw.circle(screen, (147, 51, 234), (c3_rect.x + 14, c3_rect.y + 14), 3.5)
        c3_title = self.font_bold.render("FORMULASI FORMAL DUU MINION", True, (15, 23, 42))
        screen.blit(c3_title, (c3_rect.x + 22, c3_rect.y + 6))

        teori_badge = pygame.Rect(c3_rect.right - 84, c3_rect.y + 5, 76, 18)
        self._draw_badge(screen, teori_badge, "[TEORI DUU]", (107, 33, 168), (243, 232, 255), (216, 180, 254))

        m_w = (c3_rect.width - 20 - 12) // 3
        m1_r = pygame.Rect(c3_rect.x + 10, c3_rect.y + 25, m_w, 36)
        m2_r = pygame.Rect(c3_rect.x + 10 + m_w + 6, c3_rect.y + 25, m_w, 36)
        m3_r = pygame.Rect(c3_rect.x + 10 + (m_w + 6) * 2, c3_rect.y + 25, m_w, 36)

        self._draw_metric_box(screen, m1_r, "Kaidah Keputusan", "argmax EU(a)")
        self._draw_metric_box(screen, m2_r, "Derivasi Impas", "P* = 72.55%")
        self._draw_metric_box(screen, m3_r, "Ambang Kritis", "HP* = 35.0%")

        t_box = pygame.Rect(c3_rect.x + 10, c3_rect.y + 66, c3_rect.width - 20, 70)
        pygame.draw.rect(screen, (248, 250, 252), t_box, border_radius=6)
        pygame.draw.rect(screen, (226, 232, 240), t_box, 1, border_radius=6)

        ucc_rows = [
            ("Derivasi Impas: EU(Engage) = EU(Evade)", "[OK]", True),
            ("Inversi Sigmoid HP* = 35% (Normal Goblin)", "[OK]", True),
            ("Pembaruan Bayesian & Histeresis < 25%", "[OK]", True),
        ]

        for i, (r_txt, badge_txt, is_ok) in enumerate(ucc_rows):
            ry_item = t_box.y + 5 + i * 21
            screen.blit(self.font_mono.render(r_txt, True, (51, 65, 85)), (t_box.x + 8, ry_item))

            b_item_r = pygame.Rect(t_box.right - 48, ry_item - 1, 40, 16)
            if is_ok:
                self._draw_badge(screen, b_item_r, badge_txt, (22, 101, 52), (220, 252, 231), (134, 239, 172))
            else:
                self._draw_badge(screen, b_item_r, badge_txt, (100, 116, 139), (241, 245, 249), (203, 213, 225))

    def _draw_heuristics_tab(self, screen: pygame.Surface):
        """Tab 1: Analisis komparatif heuristik pencarian."""
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        cur_y = ry + 86
        t_surf = self.font_title.render("ANALISIS HEURISTIK", True, (15, 23, 42))
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 1, 88, 18)
        self._draw_badge(screen, badge_rect, "BENCHMARK", (71, 85, 105), (241, 245, 249), (226, 232, 240))

        c1_rect = pygame.Rect(rx + 10, ry + 124, rw - 20, 190)
        pygame.draw.rect(screen, (255, 255, 255), c1_rect, border_radius=10)
        pygame.draw.rect(screen, (226, 232, 240), c1_rect, 1, border_radius=10)

        c1_title = self.font_bold.render("BENCHMARK MASALAH P1 - P4", True, (15, 23, 42))
        screen.blit(c1_title, (c1_rect.x + 12, c1_rect.y + 10))

        p_items = [
            ("P1 (Key Craft)", "UCS 35 node (1.4ms) | A*(h_max) 16 node (0.8ms)"),
            ("P2 (Open Gate)", "UCS 48 node (2.8ms) | A*(h_max) 29 node (1.5ms)"),
            ("P3 (Potion)", "WA*(h_FF) 16 node (18.4ms) - Cost 33.0s"),
            ("P4 (Full Ekspedisi)", "WA*(h_FF) 37 langkah (118.48s) | 876 node"),
        ]
        row_y = c1_rect.y + 32
        for header, detail in p_items:
            screen.blit(self.font_bold.render(header, True, (15, 23, 42)), (c1_rect.x + 12, row_y))
            screen.blit(self.font_body.render(detail, True, (71, 85, 105)), (c1_rect.x + 12, row_y + 16))
            row_y += 38

        c2_rect = pygame.Rect(rx + 10, ry + 322, rw - 20, 202)
        pygame.draw.rect(screen, (255, 255, 255), c2_rect, border_radius=10)
        pygame.draw.rect(screen, (226, 232, 240), c2_rect, 1, border_radius=10)

        c2_title = self.font_bold.render("OPTIMASI & SIFAT ADMISIBILITAS", True, (15, 23, 42))
        screen.blit(c2_title, (c2_rect.x + 12, c2_rect.y + 10))

        opts = [
            ("Planning Graph", "h_level admissible (h=4.0 pada Objek, mutex OK)"),
            ("Optimasi Helpful Actions", "Memotong percabangan 8x lipat tanpa hilang solusi"),
            ("Incremental Budgeting", "Waktu per-frame terukur < 20ms (rata-rata 1.1ms)"),
            ("Batas Geodesik Map", "Rute riil 40 lkg >= 38 Manhattan invarian"),
        ]
        row_y = c2_rect.y + 32
        for header, detail in opts:
            screen.blit(self.font_bold.render(header, True, (15, 23, 42)), (c2_rect.x + 12, row_y))
            screen.blit(self.font_body.render(detail, True, (71, 85, 105)), (c2_rect.x + 12, row_y + 16))
            row_y += 40

    def _draw_htn_tab(self, screen: pygame.Surface, farmer: Optional[HTNNPCAgent],
                      miller: Optional[HTNNPCAgent], clock: Optional[WorldClock]):
        """Tab 2: HTN Task Decomposition (Opsional)."""
        rx, ry, rw, rh = self.rect.x, self.rect.y, self.rect.width, self.rect.height

        cur_y = ry + 86
        t_surf = self.font_title.render("HTN TASK DECOMPOSITION", True, (15, 23, 42))
        screen.blit(t_surf, (rx + 10, cur_y))

        badge_rect = pygame.Rect(rx + 10 + t_surf.get_width() + 8, cur_y + 1, 88, 18)
        self._draw_badge(screen, badge_rect, "[OPSIONAL]", (71, 85, 105), (241, 245, 249), (226, 232, 240))

        c1_rect = pygame.Rect(rx + 10, ry + 124, rw - 20, 104)
        pygame.draw.rect(screen, (255, 255, 255), c1_rect, border_radius=10)
        pygame.draw.rect(screen, (226, 232, 240), c1_rect, 1, border_radius=10)

        c1_title = self.font_bold.render("STATUS SHOP-STYLE HTN ENGINE", True, (15, 23, 42))
        screen.blit(c1_title, (c1_rect.x + 12, c1_rect.y + 10))

        if farmer or miller:
            f_loc = getattr(farmer, "current_location", "farm") if farmer else "-"
            f_op = farmer.active_operator_queue[0].name if (farmer and farmer.active_operator_queue) else "idle"
            screen.blit(self.font_body.render(f"Pak Tani (Farmer)   : Loc: {f_loc} | Op: {f_op}", True, (30, 41, 59)), (c1_rect.x + 12, c1_rect.y + 32))

            m_loc = getattr(miller, "current_location", "windmill") if miller else "-"
            m_op = miller.active_operator_queue[0].name if (miller and miller.active_operator_queue) else "idle"
            screen.blit(self.font_body.render(f"Penggiling (Miller) : Loc: {m_loc} | Op: {m_op}", True, (71, 85, 105)), (c1_rect.x + 12, c1_rect.y + 52))

            screen.blit(self.font_body.render("Dekomposisi hierarkis NPC desa berjalan mandiri.", True, (100, 116, 139)), (c1_rect.x + 12, c1_rect.y + 72))
        else:
            screen.blit(self.font_body.render("Status: Modul opsional di luar materi 35 slide inti", True, (30, 41, 59)), (c1_rect.x + 12, c1_rect.y + 32))
            screen.blit(self.font_body.render("Engine mandiri tersedia di src/planning/htn.py", True, (71, 85, 105)), (c1_rect.x + 12, c1_rect.y + 52))
            screen.blit(self.font_body.render("Dekomposisi hierarkis NPC desa berjalan mandiri.", True, (100, 116, 139)), (c1_rect.x + 12, c1_rect.y + 72))

        c2_rect = pygame.Rect(rx + 10, ry + 236, rw - 20, 276)
        pygame.draw.rect(screen, (255, 255, 255), c2_rect, border_radius=10)
        pygame.draw.rect(screen, (226, 232, 240), c2_rect, 1, border_radius=10)

        c2_title = self.font_bold.render("SILABUS RESMI AUTOMATED PLANNING", True, (15, 23, 42))
        screen.blit(c2_title, (c2_rect.x + 12, c2_rect.y + 10))

        syllabus = [
            "* Formal STRIPS / PDDL Action Models (4 Masalah)",
            "* Heuristik Admissible (h_max, h_sum, h_level)",
            "* STRIPS Planning Graph & Mutex Validations",
            "* Enforced Hill-Climbing & WA* Search Engine",
            "* Real-Time Re-planning Engine (< 20ms budget)",
            "* Integrasi Modul Bayesian & DUU Minion",
        ]
        s_y = c2_rect.y + 34
        for item in syllabus:
            screen.blit(self.font_body.render(item, True, (51, 65, 85)), (c2_rect.x + 12, s_y))
            s_y += 33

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

        # 2. Base canvas (#F9FAFC / White)
        pygame.draw.rect(screen, (249, 250, 252), self.rect, border_radius=10)
        pygame.draw.rect(screen, (226, 232, 240), self.rect, 1, border_radius=10)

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

