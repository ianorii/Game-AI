"""
src/core/debug/panels/csp.py - Panel & world layer Debug CSP [F2].
"""

from typing import Dict, List, Optional, Tuple

import pygame

import config
from core.debug.cards import (
    ACCENT_AMBER,
    CHIP_AMBER_BG,
    CHIP_BLUE_BG,
    CHIP_GREEN_BG,
    CHIP_NEUTRAL_BG,
    CHIP_RED_BG,
    draw_bar,
    draw_card,
    draw_chip,
    draw_metric_grid,
    draw_metric_row,
    draw_text,
    get_debug_fonts,
)
from core.debug.layout import CardRequest
from ui.theme import ACCENT_BLUE, ACCENT_GREEN, ACCENT_RED, BORDER_SLATE, TEXT_PRIMARY, TEXT_SECONDARY


CARD_ID = "csp"


class CSPPanelState:
    """Cache ringkasan domain agar tidak mengiterasi ribuan sel tiap frame."""

    def __init__(self):
        self._summary_key = None
        self._summary: Dict = {"valid": 0, "invalid": 0, "total": 0, "by_rule": {"R1": 0, "R2": 0, "R3": 0, "DOM": 0}}
        self.build_chip_rect: Optional[pygame.Rect] = None

    def get_summary(self, csp, placements, selected_kind) -> Dict:
        key = (
            tuple((p.kind, p.gx, p.gy) for p in placements),
            selected_kind,
            len(getattr(csp.map, "floor_cells", ())),
        )
        if key != self._summary_key:
            self._summary = csp.domain_summary(placements, selected_kind)
            self._summary_key = key
        return self._summary


def build_request(violation_count: int = 0) -> CardRequest:
    extra_v = 16 * min(2, violation_count) if violation_count > 0 else 16
    return CardRequest(
        card_id=CARD_ID,
        full_h=190 + extra_v,
        compact_h=64,
        width=312,
        priority=1,
        prefer_side="right",
    )


def draw_world(
    surface: pygame.Surface,
    game,
    mouse_pos: Optional[Tuple[int, int]] = None,
) -> Optional[Tuple[Tuple[int, int], str, List[Tuple[str, Tuple[int, int, int]]]]]:
    """
    Gambar tint valid/invalid lembut di radius sekitar kursor (atau di sel terpasang),
    dan kembalikan tooltip alasan penolakan sel saat hover.
    """
    report = getattr(game, "csp_report", None)
    csp = getattr(game, "csp", None)
    if report is None or csp is None:
        return None

    t = config.TILE_SIZE
    camx, camy = getattr(game, "camera", (0, 0))
    view = pygame.Rect(0, 0, config.MAP_PIXEL_W, config.MAP_PIXEL_H)
    overlay = pygame.Surface((config.MAP_PIXEL_W, config.MAP_PIXEL_H), pygame.SRCALPHA)

    hover_cell = getattr(game, "hover", None)
    if mouse_pos is not None and view.collidepoint(mouse_pos) and getattr(game, "tile_map", None):
        c = game.tile_map.cell_at_screen(mouse_pos, (camx, camy))
        if c is not None:
            hover_cell = c

    # Sel yang terpasang item selalu diberi highlight jelas
    placed_cells = {p.cell for p in getattr(game, "placements", ())}
    for cell in placed_cells:
        cx, cy = cell
        rx, ry = cx * t - int(camx), cy * t - int(camy)
        if -t <= rx <= config.MAP_PIXEL_W and -t <= ry <= config.MAP_PIXEL_H:
            is_bad = cell in report.bad_cells
            col = (220, 38, 38, 70) if is_bad else (22, 163, 74, 52)
            bd = (220, 38, 38) if is_bad else (22, 163, 74)
            overlay.fill(col, (rx, ry, t, t))
            pygame.draw.rect(overlay, bd, (rx, ry, t, t), 2)

    # Tampilkan radius pratinjau di sekitar kursor (atau saat Build Mode aktif) agar peta tetap rapi
    radius = 6 if getattr(game, "build_mode", False) else 4
    if hover_cell is not None:
        hx, hy = hover_cell
        for gx in range(hx - radius, hx + radius + 1):
            for gy in range(hy - radius, hy + radius + 1):
                if abs(gx - hx) + abs(gy - hy) > radius + 1:
                    continue
                cell = (gx, gy)
                rx, ry = gx * t - int(camx), gy * t - int(camy)
                if not (-t <= rx <= config.MAP_PIXEL_W and -t <= ry <= config.MAP_PIXEL_H):
                    continue
                if cell in report.ok_cells:
                    overlay.fill((34, 197, 94, 42), (rx, ry, t, t))
                elif cell in report.bad_cells:
                    overlay.fill((239, 68, 68, 52), (rx, ry, t, t))
        # Bingkai kursor aktif
        hrx, hry = hx * t - int(camx), hy * t - int(camy)
        if view.collidepoint((hrx + t // 2, hry + t // 2)):
            bd_col = (22, 163, 74) if hover_cell in report.ok_cells else (220, 38, 38)
            pygame.draw.rect(overlay, bd_col, (hrx, hry, t, t), 2)

    surface.blit(overlay, (0, 0))

    # Tooltip inspeksi kursor
    if mouse_pos is not None and hover_cell is not None and view.collidepoint(mouse_pos):
        kind = getattr(game, "selected_kind", "fire_trap")
        kind_lbl = config.ITEM_LABEL.get(kind, kind)
        vios = csp.explain(getattr(game, "placements", []), kind, hover_cell, check_path=False)
        if not vios:
            lines = [(f"VALID untuk {kind_lbl}", ACCENT_GREEN)]
        else:
            lines = [(f"DITOLAK ({kind_lbl}):", ACCENT_RED)]
            for v in vios[:3]:
                lines.append((f"[{v.rule}] {v.message}", ACCENT_AMBER if v.rule != "R3" else ACCENT_RED))
        return (mouse_pos, f"CSP Cell {hover_cell}", lines)

    return None


def draw_card_panel(
    surface: pygame.Surface,
    rect: pygame.Rect,
    mode: str,
    game,
    state: CSPPanelState,
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
):
    """Render kartu metrik CSP [F2] dengan R1/R2/R3 chips & ringkasan domain."""
    fmap = fonts or get_debug_fonts()
    report = getattr(game, "csp_report", None)
    csp = getattr(game, "csp", None)
    if report is None:
        chip = ("IDLE", TEXT_SECONDARY, CHIP_NEUTRAL_BG, BORDER_SLATE)
        draw_card(surface, rect, "CSP Constraints", hotkey="F2", status_chip=chip, fonts=fmap, accent_color=ACCENT_GREEN)
        state.build_chip_rect = None
        return

    all_ok = getattr(report, "satisfied", not bool(getattr(report, "violations", ()))) and all(ok for _, ok, _ in report.constraints)
    chip = (
        ("LAYOUT OK", ACCENT_GREEN, CHIP_GREEN_BG, ACCENT_GREEN)
        if all_ok
        else ("VIOLATED", ACCENT_RED, CHIP_RED_BG, ACCENT_RED)
    )
    stack = draw_card(surface, rect, "CSP Placement Check", hotkey="F2", status_chip=chip, fonts=fmap, accent_color=ACCENT_GREEN)

    placements = getattr(game, "placements", [])
    selected_kind = getattr(game, "selected_kind", "fire_trap")
    if csp is not None and hasattr(csp, "domain_summary"):
        summary = state.get_summary(csp, placements, selected_kind)
    else:
        ok_n = len(getattr(report, "ok_cells", ()))
        bad_n = len(getattr(report, "bad_cells", ()))
        summary = {"valid": ok_n, "invalid": bad_n, "total": ok_n + bad_n, "by_rule": {"R1": 0, "R2": 0, "R3": 0, "DOM": 0}}

    if mode == "compact":
        draw_metric_row(
            surface,
            stack,
            f"Valid {summary['valid']}/{summary['total']}",
            f"E:{report.energy_used}/{report.capacity} | Item:{len(placements)}",
            TEXT_PRIMARY,
            TEXT_SECONDARY,
            fonts=fmap,
        )
        state.build_chip_rect = None
        return

    # Baris 1: Chip status R1, R2, R3 + tombol [T] Build Mode
    band = stack.take(20, gap=4)
    cx = band.x
    rule_short = {"R1": "R1:Path", "R2": "R2:Adj", "R3": "R3:Egy"}
    for code, ok, _detail in report.constraints:
        fg = ACCENT_GREEN if ok else ACCENT_RED
        bg = CHIP_GREEN_BG if ok else CHIP_RED_BG
        cr = draw_chip(surface, (cx, band.y + 1), rule_short.get(code, code), fg=fg, bg=bg, border=fg, font=fmap["badge"], pad_x=5, height=18)
        cx = cr.right + 4

    build_on = bool(getattr(game, "build_mode", False))
    b_fg = ACCENT_BLUE if build_on else TEXT_SECONDARY
    b_bg = CHIP_BLUE_BG if build_on else CHIP_NEUTRAL_BG
    b_bd = ACCENT_BLUE if build_on else BORDER_SLATE
    state.build_chip_rect = draw_chip(
        surface,
        (band.right, band.y + 1),
        f"[T] Build: {'ON' if build_on else 'OFF'}",
        fg=b_fg,
        bg=b_bg,
        border=b_bd,
        font=fmap["badge"],
        pad_x=5,
        height=18,
        right_align=True,
    )

    # Baris 2: Ringkasan Domain (Grid 3 kolom)
    dom_items = [
        ("Sel Valid", str(summary["valid"]), ACCENT_GREEN),
        ("Ditolak", str(summary["invalid"]), ACCENT_RED),
        ("Terpasang", str(len(placements)), ACCENT_BLUE),
    ]
    draw_metric_grid(surface, stack, dom_items, cols=3, row_h=33, fonts=fmap)

    by_r = summary.get("by_rule", {})
    draw_metric_row(
        surface,
        stack,
        "Tolak (R1/R2/R3/NonFloor)",
        f"{by_r.get('R1', 0)} / {by_r.get('R2', 0)} / {by_r.get('R3', 0)} / {by_r.get('DOM', 0)}",
        TEXT_PRIMARY,
        TEXT_SECONDARY,
        fonts=fmap,
        h=16,
    )

    # Bar Energi
    cap = max(1, int(report.capacity))
    frac = report.energy_used / float(cap)
    draw_bar(
        surface,
        stack,
        "Energi Core",
        frac,
        value_text=f"{report.energy_used} / {report.capacity} ({frac * 100:.0f}%)",
        fill_color=ACCENT_BLUE,
        warn_frac=0.90,
        fonts=fmap,
    )

    # Pelanggaran aktif / aturan ringkas
    kind_lbl = config.ITEM_LABEL.get(selected_kind, selected_kind)
    draw_metric_row(
        surface,
        stack,
        "Item Aktif [1/2/3]",
        kind_lbl,
        ACCENT_BLUE,
        TEXT_SECONDARY,
        fonts=fmap,
        h=16,
        mono_value=False,
    )
    if report.violations:
        for v in report.violations[:2]:
            if stack.remaining_h() < 16:
                break
            draw_text(surface, f"! [{v.rule}] {v.cell}: {v.message}", (stack.x, stack.y), ACCENT_AMBER, fmap["badge"], max_w=stack.w)
            stack.space(16)
    elif stack.remaining_h() >= 16:
        draw_text(surface, "Cek: A* (R1) + 4-Tetangga (R2) + Kap (R3)", (stack.x, stack.y), TEXT_SECONDARY, fmap["badge"], max_w=stack.w)
        stack.space(16)

