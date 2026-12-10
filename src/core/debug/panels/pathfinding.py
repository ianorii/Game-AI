"""
src/core/debug/panels/pathfinding.py - Panel & world layer Debug Pathfinding [F1] + [V] level.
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
    draw_card,
    draw_chip,
    draw_metric_grid,
    draw_metric_row,
    draw_text,
    get_debug_fonts,
)
from core.debug.layout import CardRequest
from core.movement import _draw_dashed_line, _get_tile_highlight_surf
from ui.theme import ACCENT_BLUE, ACCENT_GREEN, ACCENT_RED, BORDER_SLATE, TEXT_PRIMARY, TEXT_SECONDARY


CARD_ID = "path"
PATH_LEVELS = ("L1", "L2", "L3", "L4")


class PathfindingPanelState:
    """Cache layer gambar open/closed agar tidak dibangun ulang setiap frame."""

    def __init__(self):
        self._cache_key = None
        self._cached_surf: Optional[pygame.Surface] = None
        self.level_chip_rect: Optional[pygame.Rect] = None

    def invalidate(self):
        self._cache_key = None
        self._cached_surf = None


def build_request(monster_count: int = 0, has_order: bool = False) -> CardRequest:
    extra_m = (18 + 15 * min(4, monster_count)) if monster_count > 0 else 0
    extra_o = 18 if has_order else 0
    return CardRequest(
        card_id=CARD_ID,
        full_h=min(282, 184 + extra_o + extra_m),
        compact_h=64,
        width=312,
        priority=0,
        prefer_side="left",
    )


def _get_active_result_and_source(game):
    mc = getattr(game, "move_controller", None)
    order = getattr(mc, "order", None) if mc is not None else None
    if order is not None and order.active and order.result is not None:
        return order.result, "CLICK", order
    res = getattr(game, "path_result", None)
    return res, "DEF CORE", order


def draw_world(
    surface: pygame.Surface,
    game,
    state: PathfindingPanelState,
    path_level: str = "L1",
    mouse_pos: Optional[Tuple[int, int]] = None,
) -> Optional[Tuple[Tuple[int, int], str, List[Tuple[str, Tuple[int, int, int]]]]]:
    """
    Gambar layer visualisasi pathfinding pada peta sesuai level:
      - L1: path A* bersih + waypoint
      - L2: L1 + closed_set heatmap (chunk 4x4 jika >600) + open_set titik kecil
      - L3: L2 + path Dijkstra monster (oranye putus) + hover tooltip f/g/h
    """
    result, _src, order = _get_active_result_and_source(game)
    if result is None:
        return None

    t = config.TILE_SIZE
    camx, camy = getattr(game, "camera", (0, 0))
    view_w, view_h = config.MAP_PIXEL_W, config.MAP_PIXEL_H
    view = pygame.Rect(0, 0, view_w, view_h)

    # ---- L2 / L3 / L4: closed_set & open_set (Surface cache per camera & result) ----
    if path_level in ("L2", "L3", "L4"):
        key = (
            id(result),
            len(result.closed_set),
            len(result.open_set),
            int(camx),
            int(camy),
            path_level,
        )
        if state._cache_key != key or state._cached_surf is None:
            surf = pygame.Surface((view_w, view_h), pygame.SRCALPHA)
            closed_n = len(result.closed_set)
            if closed_n > 600:
                # Agregasi chunk 4x4 tile agar ringan di open-world besar
                chunks = {}
                for (cx, cy) in result.closed_set:
                    ck = (cx // 4, cy // 4)
                    chunks[ck] = chunks.get(ck, 0) + 1
                for (kx, ky), cnt in chunks.items():
                    rx = kx * 4 * t - int(camx)
                    ry = ky * 4 * t - int(camy)
                    cw = 4 * t
                    if rx + cw < 0 or ry + cw < 0 or rx > view_w or ry > view_h:
                        continue
                    alpha = min(84, 38 + cnt * 3)
                    surf.fill((59, 130, 246, alpha), (rx, ry, cw, cw))
                    pygame.draw.rect(surf, (30, 64, 175, min(140, alpha + 30)), (rx, ry, cw, cw), 1)
            else:
                for (cx, cy) in result.closed_set:
                    rx = cx * t - int(camx)
                    ry = cy * t - int(camy)
                    if -t <= rx <= view_w and -t <= ry <= view_h:
                        surf.fill((59, 130, 246, 56), (rx, ry, t, t))
                        pygame.draw.rect(surf, (30, 64, 175, 95), (rx, ry, t, t), 1)

            for (ox, oy) in result.open_set:
                px = ox * t + t // 2 - int(camx)
                py = oy * t + t // 2 - int(camy)
                if 0 <= px <= view_w and 0 <= py <= view_h:
                    pygame.draw.circle(surf, (49, 16, 86, 235), (px, py), 5)
                    pygame.draw.circle(surf, (147, 51, 234, 245), (px, py), 4)
                    pygame.draw.circle(surf, (255, 255, 255, 245), (px, py), 2)

            state._cached_surf = surf
            state._cache_key = key
        surface.blit(state._cached_surf, (0, 0))

    # ---- L1+: Highlight blok tile jalur A* Hero (bila belum digambar MoveOrder) ----
    if (order is None or not order.active) and result.path:
        fill = (245, 158, 11, 50) if not result.found else (59, 130, 246, 46)
        bd = (217, 119, 6, 170) if not result.found else (37, 99, 235, 170)
        step_surf = _get_tile_highlight_surf(t, fill, bd)
        end_surf = _get_tile_highlight_surf(t, (22, 163, 74, 72), (22, 163, 74, 220))
        last_cell = result.path[-1]
        for (px, py) in result.path:
            rx = px * t - int(camx)
            ry = py * t - int(camy)
            if -t <= rx <= view_w and -t <= ry <= view_h:
                surface.blit(end_surf if (px, py) == last_cell else step_surf, (rx, ry))

    # ---- L3 / L4: Jalur Dijkstra monster & hover tooltip f/g/h ----
    if path_level in ("L3", "L4"):
        for m in getattr(game, "monsters", ()):
            if len(m.path) >= 2:
                pts = [(m.gx * t + t // 2 - int(camx), m.gy * t + t // 2 - int(camy))] + [
                    (x * t + t // 2 - int(camx), y * t + t // 2 - int(camy))
                    for (x, y) in m.path
                ]
                for i in range(len(pts) - 1):
                    _draw_dashed_line(surface, (234, 88, 12), pts[i], pts[i + 1], dash_len=5, gap_len=4, width=2)

        if mouse_pos is not None and view.collidepoint(mouse_pos):
            tile_map = getattr(game, "tile_map", None)
            cell = tile_map.cell_at_screen(mouse_pos, getattr(game, "camera", (0, 0))) if tile_map else None
            if cell is not None and (cell in result.open_set or cell in result.closed_set or cell in result.path):
                goal = getattr(result, "goal", None)
                g_val = result.g_scores.get(cell) if hasattr(result, "g_scores") else None
                h_val = (abs(cell[0] - goal[0]) + abs(cell[1] - goal[1])) if goal else None
                state_lbl = "OPEN" if cell in result.open_set else ("PATH" if cell in result.path else "CLOSED")
                lines: List[Tuple[str, Tuple[int, int, int]]] = [
                    (f"Status: {state_lbl}", ACCENT_BLUE if state_lbl == "PATH" else TEXT_PRIMARY),
                ]
                if g_val is not None and h_val is not None:
                    f_val = g_val + h_val
                    lines.append((f"g={g_val:.1f}  h={h_val}  f={f_val:.1f}", TEXT_PRIMARY))
                elif h_val is not None:
                    lines.append((f"h(manhattan) = {h_val}", TEXT_SECONDARY))
                return (mouse_pos, f"Tile {cell}", lines)

    return None


def _format_heuristic(raw: str) -> str:
    h = str(raw or "manhattan").strip().lower()
    if h == "manhattan":
        return "Manhattan (|dx|+|dy|)"
    if h == "euclidean":
        return "Euclidean"
    if h in ("none", "zero", "0"):
        return "Uniform-Cost (h=0)"
    return str(raw)


def draw_card_panel(
    surface: pygame.Surface,
    rect: pygame.Rect,
    mode: str,
    game,
    state: PathfindingPanelState,
    path_level: str = "L1",
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
):
    """Render kartu metrik Pathfinding [F1] dengan info heuristik eksplisit & VStack anti-overlap."""
    fmap = fonts or get_debug_fonts()
    result, src, order = _get_active_result_and_source(game)

    if result is None:
        chip = ("IDLE", TEXT_SECONDARY, CHIP_NEUTRAL_BG, BORDER_SLATE)
        stack = draw_card(surface, rect, "Pathfinding", hotkey="F1", status_chip=chip, fonts=fmap, accent_color=ACCENT_BLUE)
        draw_metric_row(surface, stack, "Status", "Belum ada hasil pencarian", TEXT_SECONDARY, fonts=fmap)
        state.level_chip_rect = None
        return

    if result.found:
        chip = ("FOUND", ACCENT_GREEN, CHIP_GREEN_BG, ACCENT_GREEN)
    elif result.path:
        chip = ("BEST-EFFORT", ACCENT_AMBER, CHIP_AMBER_BG, ACCENT_AMBER)
    else:
        chip = ("NO PATH", ACCENT_RED, CHIP_RED_BG, ACCENT_RED)

    stack = draw_card(surface, rect, "Pathfinding (A* / Dijkstra)", hotkey="F1", status_chip=chip, fonts=fmap, accent_color=ACCENT_BLUE)

    res_goal = getattr(result, "goal", None)
    res_elapsed = float(getattr(result, "elapsed_ms", 0.0))
    res_cost = float(getattr(result, "cost", len(result.path)))
    res_alg = getattr(result, "algorithm", "A*")
    heur_raw = getattr(result, "heuristic", "manhattan")
    heur_lbl = _format_heuristic(heur_raw)

    if mode == "compact":
        goal_txt = str(res_goal) if res_goal else "-"
        draw_metric_row(
            surface,
            stack,
            f"[{src}] {goal_txt}",
            f"exp={result.nodes_expanded} | h={str(heur_raw).capitalize()} | {res_elapsed:.2f}ms",
            TEXT_PRIMARY,
            TEXT_SECONDARY,
            fonts=fmap,
        )
        state.level_chip_rect = None
        return

    # Baris goal + chip level [V] L1/L2/L3 (dapat diklik)
    band = stack.take(20, gap=4)
    lvl_chip = draw_chip(
        surface,
        (band.right, band.y + 1),
        f"[V] {path_level}",
        fg=ACCENT_BLUE,
        bg=CHIP_BLUE_BG,
        border=ACCENT_BLUE,
        font=fmap["badge"],
        pad_x=6,
        height=18,
        right_align=True,
    )
    state.level_chip_rect = lvl_chip
    goal_str = str(res_goal) if res_goal else "-"
    src_col = ACCENT_BLUE if src == "CLICK" else TEXT_SECONDARY
    draw_text(
        surface,
        f"Goal: {goal_str} [{src}]",
        (band.x, band.y + 2),
        src_col,
        fmap["label"],
        max_w=max(40, lvl_chip.x - band.x - 6),
    )

    # Baris eksplisit Algoritma & Heuristik yang dipakai
    draw_metric_row(
        surface,
        stack,
        f"Heuristik ({res_alg})",
        heur_lbl,
        ACCENT_BLUE,
        TEXT_SECONDARY,
        fonts=fmap,
        h=16,
    )

    # Grid 2x3 metrik inti
    plen = len(result.path)
    exp = max(0, int(result.nodes_expanded))
    eff_pct = (plen / exp * 100.0) if exp > 0 else 0.0
    items = [
        ("Expanded", str(exp), TEXT_PRIMARY),
        ("OPEN", str(len(result.open_set)), (107, 33, 168)),
        ("CLOSED", str(len(result.closed_set)), ACCENT_BLUE),
        ("Path Len", f"{plen} tile", ACCENT_BLUE),
        ("Cost (g)", f"{res_cost:.1f}", TEXT_PRIMARY),
        ("Time", f"{res_elapsed:.2f} ms", ACCENT_GREEN if res_elapsed < 5.0 else ACCENT_AMBER),
    ]
    draw_metric_grid(surface, stack, items, cols=3, row_h=33, fonts=fmap)

    draw_metric_row(
        surface,
        stack,
        "Efisiensi (len/exp)",
        f"{eff_pct:.1f}% | f=g+h",
        TEXT_PRIMARY,
        TEXT_SECONDARY,
        fonts=fmap,
        h=16,
    )

    if order is not None and order.active:
        rem = order.remaining_tiles_approx(game.hero.cell)
        draw_metric_row(
            surface,
            stack,
            "Click-to-Move [Klik]",
            f"WP {min(order.wp_index + 1, len(order.waypoints))}/{len(order.waypoints)} | {rem:.1f} tile",
            ACCENT_BLUE,
            TEXT_SECONDARY,
            fonts=fmap,
            h=16,
        )

    # Ringkasan Dijkstra monster (atau info bila tidak ada monster patrol aktif)
    monsters = getattr(game, "monsters", ())
    if monsters and stack.remaining_h() >= 34:
        draw_text(surface, "Patrol Monster: Dijkstra (h=0, Uniform-Cost)", (stack.x, stack.y), TEXT_SECONDARY, fmap["badge"], max_w=stack.w)
        stack.space(15)
        shown = 0
        max_show = 3 if (order is not None and order.active) else 4
        for m in monsters:
            if shown >= max_show or stack.remaining_h() < 15:
                break
            mres = getattr(m, "last_search_result", None)
            if mres is not None:
                val = f"exp={mres.nodes_expanded} c={mres.cost:.0f} {mres.elapsed_ms:.2f}ms"
            else:
                val = f"path={len(getattr(m, 'path', ()))}"
            draw_metric_row(surface, stack, f"  {m.kind} ({m.state})", val, TEXT_PRIMARY, TEXT_SECONDARY, fonts=fmap, h=15)
            shown += 1
        rem_m = len(monsters) - shown
        if rem_m > 0 and stack.remaining_h() >= 14:
            draw_text(surface, f"  +{rem_m} monster lainnya", (stack.x, stack.y), TEXT_SECONDARY, fmap["badge"], max_w=stack.w)
            stack.space(14)
    elif not monsters and stack.remaining_h() >= 18:
        draw_metric_row(surface, stack, "Dijkstra Patrol", "0 monster patrol (Goblin DUU)", TEXT_SECONDARY, TEXT_SECONDARY, fonts=fmap, h=15)

