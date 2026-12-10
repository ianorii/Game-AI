"""
src/core/movement.py - Dota-style Click-to-Move (MoveOrder + MoveController + Waypoint Smoothing).

Fitur:
  - Klik kanan pada tile peta menghasilkan MoveOrder menggunakan A* (best-effort
    bila tile terhalang, + fallback BFS cincin ke tile walkable terdekat).
  - String-pulling (LOS grid supercover) agar rute mulus tanpa memotong sudut dinding.
  - Eksekusi gerak memakai Hero.move_with_map() / move_and_slide() agar selaras
    dengan collision mask Sunnyside, lengkap dengan deteksi anti-stuck & repath.
  - Marker visual dunia: cincin animasi klik 0.4 detik, penanda target hijau/amber,
    dan garis titik-titik jalur tersisa.
"""

from collections import deque
from dataclasses import dataclass, field
import math
from typing import Callable, Dict, List, Optional, Tuple

import pygame

import config
from ai.pathfinding import DIRS4, SearchResult, astar


def _supercover_cells(c0: Tuple[int, int], c1: Tuple[int, int]) -> List[Tuple[int, int]]:
    """Kembalikan seluruh sel grid yang disentuh segmen garis c0 -> c1 (termasuk tepi sudut)."""
    x0, y0 = c0
    x1, y1 = c1
    cells = [(x0, y0)]
    dx = x1 - x0
    dy = y1 - y0
    nx = abs(dx)
    ny = abs(dy)
    sign_x = 1 if dx > 0 else (-1 if dx < 0 else 0)
    sign_y = 1 if dy > 0 else (-1 if dy < 0 else 0)

    ix, iy = 0, 0
    cx, cy = x0, y0
    while ix < nx or iy < ny:
        lhs = (1 + 2 * ix) * ny
        rhs = (1 + 2 * iy) * nx
        if lhs == rhs:
            # Melintasi sudut diagonal: cek kedua sel tetangga ortogonal agar tidak nyangkut sudut
            cells.append((cx + sign_x, cy))
            cells.append((cx, cy + sign_y))
            cx += sign_x
            cy += sign_y
            ix += 1
            iy += 1
        elif lhs < rhs:
            cx += sign_x
            ix += 1
        else:
            cy += sign_y
            iy += 1
        cells.append((cx, cy))
    return cells


def line_of_sight_walkable(
    c0: Tuple[int, int],
    c1: Tuple[int, int],
    is_blocked: Callable[[int, int], bool],
) -> bool:
    """True bila segmen garis dari c0 ke c1 bebas dari sel terblokir."""
    for cx, cy in _supercover_cells(c0, c1):
        if is_blocked(cx, cy):
            return False
    return True


def smooth_grid_path(
    start_cell: Tuple[int, int],
    path_cells: List[Tuple[int, int]],
    is_blocked: Callable[[int, int], bool],
) -> List[Tuple[int, int]]:
    """
    String-pulling berbasis supercover LOS untuk menyederhanakan jalur A*
    tanpa pernah memotong sudut dinding.
    """
    if not path_cells:
        return []
    full = [start_cell] + list(path_cells)
    smoothed: List[Tuple[int, int]] = []
    anchor_idx = 0
    n = len(full)
    while anchor_idx < n - 1:
        anchor = full[anchor_idx]
        furthest = anchor_idx + 1
        # Cari titik terjauh yang memiliki line-of-sight bersih dari anchor
        for cand_idx in range(n - 1, anchor_idx + 1, -1):
            if line_of_sight_walkable(anchor, full[cand_idx], is_blocked):
                furthest = cand_idx
                break
        smoothed.append(full[furthest])
        anchor_idx = furthest
    return smoothed


def find_nearest_walkable_tile(
    width: int,
    height: int,
    target_tile: Tuple[int, int],
    is_blocked: Callable[[int, int], bool],
    max_radius: int = 8,
) -> Optional[Tuple[int, int]]:
    """BFS cincin untuk mencari sel walkable terdekat bila target A* tidak terjangkau."""
    tx, ty = target_tile
    if 0 <= tx < width and 0 <= ty < height and not is_blocked(tx, ty):
        return (tx, ty)
    visited = {(tx, ty)}
    q = deque([(tx, ty, 0)])
    while q:
        cx, cy, dist = q.popleft()
        if dist >= max_radius:
            continue
        for dx, dy in DIRS4:
            nx, ny = cx + dx, cy + dy
            if (nx, ny) in visited:
                continue
            visited.add((nx, ny))
            if not (0 <= nx < width and 0 <= ny < height):
                continue
            if not is_blocked(nx, ny):
                return (nx, ny)
            q.append((nx, ny, dist + 1))
    return None


@dataclass
class MoveOrder:
    """State kepemilikan tunggal perintah gerak Click-to-Move ala Dota."""
    target_tile: Tuple[int, int]
    actual_tile: Tuple[int, int]
    waypoints: List[Tuple[int, int]] = field(default_factory=list)
    wp_index: int = 0
    state: str = "MOVING"      # MOVING | ARRIVED | BLOCKED | CANCELLED
    best_effort: bool = False
    result: Optional[SearchResult] = None
    click_anim_t: float = 0.40
    stuck_timer: float = 0.0
    anchor_pos: Optional[Tuple[float, float]] = None
    repaths: int = 0
    map_version: int = 0
    source: str = "CLICK"

    @property
    def active(self) -> bool:
        return self.state == "MOVING"

    def remaining_waypoints(self) -> List[Tuple[int, int]]:
        if self.wp_index >= len(self.waypoints):
            return []
        return self.waypoints[self.wp_index:]

    def remaining_tiles_approx(self, hero_cell: Tuple[int, int]) -> float:
        rem = self.remaining_waypoints()
        if not rem:
            return 0.0
        total = 0.0
        prev = hero_cell
        for wp in rem:
            total += math.hypot(wp[0] - prev[0], wp[1] - prev[1])
            prev = wp
        return total


class MoveController:
    """Pengelola perintah gerak click-to-move Hero di eksplorasi."""

    def __init__(self):
        self.order: Optional[MoveOrder] = None

    def has_active(self) -> bool:
        return self.order is not None and self.order.state == "MOVING"

    def cancel(self, reason: str = "CANCELLED"):
        if self.order is not None and self.order.state == "MOVING":
            self.order.state = reason

    def clear(self):
        self.order = None

    def issue_order(
        self,
        hero_cell: Tuple[int, int],
        target_tile: Tuple[int, int],
        width: int,
        height: int,
        is_blocked: Callable[[int, int], bool],
        map_version: int = 0,
        hero_pos: Optional[Tuple[float, float]] = None,
    ) -> MoveOrder:
        """Buat MoveOrder baru menuju `target_tile` (atau best-effort bila terblokir)."""
        tx = max(0, min(width - 1, int(target_tile[0])))
        ty = max(0, min(height - 1, int(target_tile[1])))
        clamped_target = (tx, ty)

        target_is_blocked = is_blocked(*clamped_target)
        if target_is_blocked:
            nearest = find_nearest_walkable_tile(width, height, clamped_target, is_blocked, max_radius=8)
            search_goal = nearest if nearest is not None else clamped_target
            res = astar(width, height, hero_cell, search_goal, is_blocked, track=True)
            if res.path and is_blocked(*res.path[-1]):
                res.path = res.path[:-1]
            res.goal = clamped_target
            res.found = False
            res.best_effort = res.path[-1] if res.path else (nearest if nearest is not None else hero_cell)
            best_effort = True
        else:
            res = astar(width, height, hero_cell, clamped_target, is_blocked, track=True)
            best_effort = not res.found
            if not res.found and not res.path and hero_cell != clamped_target:
                nearest = find_nearest_walkable_tile(width, height, clamped_target, is_blocked, max_radius=8)
                if nearest is not None and nearest != hero_cell:
                    res2 = astar(width, height, hero_cell, nearest, is_blocked, track=True)
                    if res2.path or res2.found:
                        res = res2
                        res.goal = clamped_target
                        res.found = False
                        best_effort = True

        actual_tile = (
            res.path[-1]
            if res.path
            else (res.best_effort if res.best_effort is not None else hero_cell)
        )
        # Untuk smoothing, pastikan tujuan akhir non-blocking bila best_effort
        waypoints = smooth_grid_path(hero_cell, res.path, is_blocked)
        if not waypoints and hero_cell == actual_tile and not best_effort:
            order = MoveOrder(
                target_tile=clamped_target,
                actual_tile=actual_tile,
                waypoints=[],
                wp_index=0,
                state="ARRIVED",
                best_effort=False,
                result=res,
                click_anim_t=0.40,
                anchor_pos=hero_pos,
                map_version=map_version,
            )
            self.order = order
            return order

        if not waypoints:
            order = MoveOrder(
                target_tile=clamped_target,
                actual_tile=actual_tile,
                waypoints=[],
                wp_index=0,
                state="BLOCKED",
                best_effort=True,
                result=res,
                click_anim_t=0.40,
                anchor_pos=hero_pos,
                map_version=map_version,
            )
            self.order = order
            return order

        order = MoveOrder(
            target_tile=clamped_target,
            actual_tile=actual_tile,
            waypoints=waypoints,
            wp_index=0,
            state="MOVING",
            best_effort=best_effort,
            result=res,
            click_anim_t=0.40,
            anchor_pos=hero_pos,
            map_version=map_version,
        )
        self.order = order
        return order

    def _repath(
        self,
        order: MoveOrder,
        hero_cell: Tuple[int, int],
        width: int,
        height: int,
        is_blocked: Callable[[int, int], bool],
        map_version: int,
        smooth: bool = True,
    ) -> bool:
        """Coba ulangi pencarian jalur A* dari posisi hero saat ini."""
        res = astar(width, height, hero_cell, order.target_tile, is_blocked, track=True)
        if not res.path and hero_cell != order.target_tile:
            nearest = find_nearest_walkable_tile(width, height, order.target_tile, is_blocked, max_radius=8)
            if nearest is not None and nearest != hero_cell:
                res2 = astar(width, height, hero_cell, nearest, is_blocked, track=True)
                if res2.path:
                    res = res2
                    res.goal = order.target_tile
        waypoints = smooth_grid_path(hero_cell, res.path, is_blocked) if smooth else list(res.path)
        order.result = res
        order.map_version = map_version
        order.best_effort = not res.found
        order.actual_tile = res.path[-1] if res.path else (res.best_effort or hero_cell)
        if not waypoints:
            return False
        order.waypoints = waypoints
        order.wp_index = 0
        order.stuck_timer = 0.0
        return True

    def step(
        self,
        hero,
        game_map,
        dt: float,
        is_blocked: Callable[[int, int], bool],
        width: int,
        height: int,
        map_version: int = 0,
    ) -> Optional[str]:
        """
        Gerakkan Hero mengikuti MoveOrder aktif.
        Mengembalikan event: 'arrived' | 'blocked' | None.
        """
        order = self.order
        if order is None:
            return None

        if order.click_anim_t > 0.0:
            order.click_anim_t = max(0.0, order.click_anim_t - dt)

        if order.state != "MOVING":
            return None

        if order.map_version != map_version:
            order.repaths += 1
            if not self._repath(order, hero.cell, width, height, is_blocked, map_version):
                order.state = "BLOCKED"
                hero.moving = False
                return "blocked"

        if order.wp_index >= len(order.waypoints):
            order.state = "ARRIVED"
            hero.moving = False
            return "arrived"

        t = config.TILE_SIZE
        wx, wy = order.waypoints[order.wp_index]
        target_px = float(wx * t)
        target_py = float(wy * t)
        dx = target_px - hero.px
        dy = target_py - hero.py
        dist = math.hypot(dx, dy)
        step_dist = max(1e-6, hero.speed_px * max(0.0, dt))
        arrive_eps = max(2.0, step_dist)

        if dist <= arrive_eps:
            if game_map is not None and hasattr(hero, "move_with_map"):
                if abs(dx) >= 0.5 or abs(dy) >= 0.5:
                    hero.move_with_map(game_map, dx, dy)
            else:
                hero.px, hero.py = target_px, target_py
                hero.gx, hero.gy = wx, wy

            order.wp_index += 1
            order.stuck_timer = 0.0
            order.anchor_pos = (hero.px, hero.py)
            if order.wp_index >= len(order.waypoints):
                order.state = "ARRIVED"
                hero.moving = False
                return "arrived"
            # Lanjutkan menuju waypoint berikutnya dengan sisa langkah halus
            wx, wy = order.waypoints[order.wp_index]
            target_px = float(wx * t)
            target_py = float(wy * t)
            dx = target_px - hero.px
            dy = target_py - hero.py
            dist = math.hypot(dx, dy)

        if dist > 1e-6:
            move_len = min(step_dist, dist)
            vx = (dx / dist) * move_len
            vy = (dy / dist) * move_len
            # Pastika koreksi sumbu minor >= 1 px bila lệch >= 1 px agar int pygame.Rect move_and_slide ikut meluruskan koridor
            if game_map is not None:
                if abs(dx) >= 1.0 and abs(vx) < 1.0:
                    vx = math.copysign(1.0, dx)
                if abs(dy) >= 1.0 and abs(vy) < 1.0:
                    vy = math.copysign(1.0, dy)
        else:
            vx, vy = 0.0, 0.0

        prev_px, prev_py = hero.px, hero.py
        if game_map is not None and hasattr(hero, "move_with_map"):
            hero.move_with_map(game_map, vx, vy)
            hero.moving = True
        else:
            hero.px += vx
            hero.py += vy
            hero.gx = int(round(hero.px / t))
            hero.gy = int(round(hero.py / t))
            hero.moving = True
            if abs(vx) > abs(vy):
                hero.direction = "right" if vx > 0 else "left"
            elif abs(vy) > 0:
                hero.direction = "down" if vy > 0 else "up"

        # Anti-stuck check over 0.40s windows
        if order.anchor_pos is None:
            order.anchor_pos = (prev_px, prev_py)
        order.stuck_timer += max(0.0, dt)
        if order.stuck_timer >= 0.40:
            disp = math.hypot(hero.px - order.anchor_pos[0], hero.py - order.anchor_pos[1])
            expected = hero.speed_px * order.stuck_timer
            order.stuck_timer = 0.0
            order.anchor_pos = (hero.px, hero.py)
            if expected > 4.0 and disp < 0.25 * expected:
                if order.repaths < 2:
                    order.repaths += 1
                    if not self._repath(order, hero.cell, width, height, is_blocked, map_version, smooth=False):
                        order.state = "BLOCKED"
                        hero.moving = False
                        return "blocked"
                else:
                    order.state = "BLOCKED"
                    hero.moving = False
                    return "blocked"

        return None


def _draw_dashed_line(
    surface: pygame.Surface,
    color: Tuple[int, int, int],
    p0: Tuple[float, float],
    p1: Tuple[float, float],
    dash_len: int = 6,
    gap_len: int = 4,
    width: int = 2,
):
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    total = math.hypot(dx, dy)
    if total < 1.0:
        return
    ux, uy = dx / total, dy / total
    pos = 0.0
    while pos < total:
        end_pos = min(total, pos + dash_len)
        pygame.draw.line(
            surface,
            color,
            (int(p0[0] + ux * pos), int(p0[1] + uy * pos)),
            (int(p0[0] + ux * end_pos), int(p0[1] + uy * end_pos)),
            width,
        )
        pos += dash_len + gap_len


_TILE_BLOCK_CACHE: Dict[Tuple[int, Tuple[int, int, int, int], Tuple[int, int, int, int]], pygame.Surface] = {}


def _get_tile_highlight_surf(
    tile_size: int,
    fill_rgba: Tuple[int, int, int, int],
    border_rgba: Tuple[int, int, int, int],
) -> pygame.Surface:
    key = (tile_size, fill_rgba, border_rgba)
    surf = _TILE_BLOCK_CACHE.get(key)
    if surf is None:
        surf = pygame.Surface((tile_size, tile_size), pygame.SRCALPHA)
        inner = pygame.Rect(2, 2, max(4, tile_size - 4), max(4, tile_size - 4))
        pygame.draw.rect(surf, fill_rgba, inner, border_radius=5)
        pygame.draw.rect(surf, border_rgba, inner, 2, border_radius=5)
        if len(_TILE_BLOCK_CACHE) > 24:
            _TILE_BLOCK_CACHE.clear()
        _TILE_BLOCK_CACHE[key] = surf
    return surf


def _remaining_path_cells(order: MoveOrder, hero_cell: Tuple[int, int]) -> List[Tuple[int, int]]:
    """Kembalikan daftar blok tile yang akan dilewati Hero mulai dari sel berikutnya hingga target."""
    raw_path = list(order.result.path) if (order.result is not None and order.result.path) else []
    if raw_path:
        if hero_cell in raw_path:
            # Mulai tepat setelah posisi Hero saat ini
            idx = max(i for i, c in enumerate(raw_path) if c == hero_cell)
            cells = raw_path[idx + 1:]
        else:
            best_i = min(
                range(len(raw_path)),
                key=lambda i: abs(raw_path[i][0] - hero_cell[0]) + abs(raw_path[i][1] - hero_cell[1]),
            )
            cells = raw_path[best_i:]
        if cells:
            return cells

    rem = order.remaining_waypoints()
    if not rem:
        return []
    out: List[Tuple[int, int]] = []
    prev = hero_cell
    for wp in rem:
        for c in _supercover_cells(prev, wp):
            if c != hero_cell and (not out or out[-1] != c):
                out.append(c)
        prev = wp
    return out


def draw_move_markers(
    surface: pygame.Surface,
    camera: Tuple[float, float],
    order: Optional[MoveOrder],
    hero,
    tile_size: int = config.TILE_SIZE,
):
    """Gambar indikator Dota click-to-move di peta (cincin klik, highlight blok tile, & target diamond)."""
    if order is None:
        return
    if order.state in ("CANCELLED", "BLOCKED") and order.click_anim_t <= 0.0:
        return
    if order.state == "ARRIVED" and order.click_anim_t <= 0.0:
        return

    camx, camy = camera
    tx, ty = order.target_tile
    target_cx = tx * tile_size + tile_size // 2 - int(camx)
    target_cy = ty * tile_size + tile_size // 2 - int(camy)

    ax, ay = order.actual_tile
    actual_cx = ax * tile_size + tile_size // 2 - int(camx)
    actual_cy = ay * tile_size + tile_size // 2 - int(camy)

    # 1. Cincin mengecil 0.4s saat baru diklik
    if order.click_anim_t > 0.0:
        frac = max(0.0, min(1.0, order.click_anim_t / 0.40))
        rad = int(6 + 16 * frac)
        ring_col = (217, 119, 6) if order.best_effort else (22, 163, 74)
        pygame.draw.circle(surface, ring_col, (target_cx, target_cy), rad, 2)

    # 2. Highlight blok-blok tile yang akan dilewati (hanya saat MOVING)
    if order.state == "MOVING":
        hero_cell = getattr(hero, "cell", (int(hero.px // tile_size), int(hero.py // tile_size)))
        cells = _remaining_path_cells(order, hero_cell)
        if not cells:
            cells = [order.actual_tile]

        if order.best_effort:
            step_surf = _get_tile_highlight_surf(tile_size, (245, 158, 11, 58), (217, 119, 6, 185))
            end_surf = _get_tile_highlight_surf(tile_size, (245, 158, 11, 92), (180, 83, 9, 235))
        else:
            step_surf = _get_tile_highlight_surf(tile_size, (59, 130, 246, 56), (37, 99, 235, 185))
            end_surf = _get_tile_highlight_surf(tile_size, (34, 197, 94, 82), (22, 163, 74, 235))

        sw, sh = surface.get_size()
        for cx, cy in cells:
            rx = cx * tile_size - int(camx)
            ry = cy * tile_size - int(camy)
            if -tile_size <= rx <= sw and -tile_size <= ry <= sh:
                is_end = (cx, cy) == order.actual_tile
                surface.blit(end_surf if is_end else step_surf, (rx, ry))

        # 3. Marker target persisten di tile akhir
        if order.best_effort:
            pts_d = [(actual_cx, actual_cy - 6), (actual_cx + 6, actual_cy),
                     (actual_cx, actual_cy + 6), (actual_cx - 6, actual_cy)]
            pygame.draw.polygon(surface, (245, 158, 11), pts_d)
            pygame.draw.polygon(surface, (120, 53, 15), pts_d, 1)
            if (actual_cx, actual_cy) != (target_cx, target_cy):
                # X kecil pada sel target yang terblokir
                pygame.draw.line(surface, (220, 38, 38), (target_cx - 4, target_cy - 4), (target_cx + 4, target_cy + 4), 2)
                pygame.draw.line(surface, (220, 38, 38), (target_cx - 4, target_cy + 4), (target_cx + 4, target_cy - 4), 2)
        else:
            pts_d = [(target_cx, target_cy - 6), (target_cx + 6, target_cy),
                     (target_cx, target_cy + 6), (target_cx - 6, target_cy)]
            pygame.draw.polygon(surface, (34, 197, 94), pts_d)
            pygame.draw.polygon(surface, (20, 83, 45), pts_d, 1)

