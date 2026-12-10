"""
src/core/debug/layout.py - Slot allocator deterministik & VStack untuk Debug Overlay.

Menjamin di resolusi 1024x768:
  - Semua kartu debug berada di dalam SAFE_AREA (y <= 632, di atas HUD y >= 640).
  - Zero overlap antar kartu maupun dengan zona terlarang (CONTROL_BAR_RECT,
    log pesan dinamis, dan UnifiedPlannerPanel saat terbuka).
  - Mode full / compact / hidden (+N hidden badge) deterministik.
"""

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

import pygame

import config


SAFE_AREA = pygame.Rect(8, 8, config.WINDOW_SIZE[0] - 16, config.MAP_PIXEL_H - 16)  # (8, 8, 1008, 624)
PLANNER_PANEL_RECT = pygame.Rect(596, 8, 418, 532)
CONTROL_BAR_RECT = pygame.Rect(*config.OVERLAY_CONTROL_RECT)


@dataclass(frozen=True)
class CardRequest:
    """Permintaan ruang alokasi untuk satu panel kartu debug."""
    card_id: str
    full_h: int
    compact_h: int = 62
    width: int = 310
    priority: int = 0
    prefer_side: str = "auto"  # "auto" | "left" | "right"


@dataclass
class LayoutAllocation:
    """Hasil alokasi deterministik slot kartu debug."""
    slots: Dict[str, Tuple[pygame.Rect, str]] = field(default_factory=dict)  # id -> (Rect, "full"|"compact")
    hidden_ids: List[str] = field(default_factory=list)
    badge_rect: Optional[pygame.Rect] = None


class VStack:
    """Kursor vertikal deterministik di dalam sebuah kartu agar anak tidak pernah tumpang tindih."""

    def __init__(self, rect: pygame.Rect, pad_x: int = 10, top_offset: int = 26, bottom_pad: int = 6, gap: int = 4):
        self.card_rect = rect
        self.pad_x = pad_x
        self.gap = gap
        self.bottom_limit = rect.bottom - bottom_pad
        self.x = rect.x + pad_x
        self.w = max(20, rect.w - 2 * pad_x)
        self.y = rect.y + top_offset
        self.children: List[pygame.Rect] = []

    def remaining_h(self) -> int:
        return max(0, self.bottom_limit - self.y)

    def take(self, h: int, gap: Optional[int] = None) -> pygame.Rect:
        """Alokasikan sub-rect vertikal setinggi `h` (ter-clamp ke batas kartu)."""
        g = self.gap if gap is None else gap
        avail = self.remaining_h()
        used_h = min(max(0, h), avail)
        r = pygame.Rect(self.x, self.y, self.w, used_h)
        self.children.append(r)
        self.y += used_h + g
        return r

    def space(self, h: int):
        self.y = min(self.bottom_limit, self.y + max(0, h))


def _collides_any(rect: pygame.Rect, others: Iterable[pygame.Rect]) -> bool:
    for o in others:
        if o is not None and o.w > 0 and o.h > 0 and rect.colliderect(o):
            return True
    return False


def _next_clear_y(x: int, w: int, h: int, start_y: int, end_y: int, obstacles: List[pygame.Rect], step_pad: int = 6) -> Optional[int]:
    """Cari koordinat y terkecil >= start_y dalam [start_y, end_y - h] yang bebas dari semua `obstacles`."""
    y = start_y
    while y + h <= end_y:
        cand = pygame.Rect(x, y, w, h)
        hit = None
        for obs in obstacles:
            if obs is not None and obs.w > 0 and obs.h > 0 and cand.colliderect(obs):
                hit = obs
                break
        if hit is None:
            return y
        y = max(y + 1, hit.bottom + step_pad)
    return None


def allocate_debug_layout(
    requests: List[CardRequest],
    safe_area: pygame.Rect = SAFE_AREA,
    forbidden_rects: Iterable[pygame.Rect] = (),
    planner_open: bool = False,
    all_mode: bool = False,
    last_toggled: Optional[str] = None,
) -> LayoutAllocation:
    """
    Alokasikan rect deterministik untuk daftar CardRequest.

    Aturan:
      1. Urutkan deterministik berdasarkan (priority, card_id).
      2. Zone kanan (dock kanan) hanya tersedia bila planner tertutup;
         saat planner terbuka, kartu diprioritaskan ke dock kiri, lalu strip bawah jika muat.
      3. Saat `all_mode=True` (Shift+F12), kartu non-fokus memakai `compact_h` agar lebih muat;
         kartu yang paling akhir di-toggle boleh mencoba `full_h` dulu.
      4. Bila suatu kartu tidak muat full di kolom mana pun, fallback ke `compact_h`;
         bila tetap tidak muat, masuk ke `hidden_ids`.
    """
    alloc = LayoutAllocation()
    if not requests:
        return alloc

    obstacles: List[pygame.Rect] = [
        r.copy() for r in forbidden_rects if r is not None and r.w > 0 and r.h > 0
    ]
    if planner_open and not _collides_any(PLANNER_PANEL_RECT, obstacles):
        obstacles.append(PLANNER_PANEL_RECT.copy())

    col_w = 310
    left_x = safe_area.x
    right_x = safe_area.right - col_w
    gap = 6

    ordered = sorted(requests, key=lambda r: (r.priority, r.card_id))

    # Jika beberapa kartu aktif sekaligus dan butuh ruang, kita coba full dulu lalu downgrade ke compact
    # Pada all_mode, hanya kartu terakhir di-toggle yang meminta full terlebih dahulu.
    placed_rects: List[pygame.Rect] = []

    def try_place_card(req: CardRequest, h: int, prefer: str) -> Optional[pygame.Rect]:
        w = min(req.width, col_w)
        # Daftar kolom kandidat: (x, y_min, y_max)
        if prefer == "right" and not planner_open:
            cols = [
                (safe_area.right - w, safe_area.y, safe_area.bottom),
                (left_x, safe_area.y, safe_area.bottom),
            ]
        elif planner_open:
            cols = [
                (left_x, safe_area.y, safe_area.bottom),
                (left_x + col_w + gap, max(safe_area.y, 546), safe_area.bottom),
                (safe_area.right - w, max(safe_area.y, 546), safe_area.bottom),
            ]
        else:
            cols = [
                (left_x, safe_area.y, safe_area.bottom),
                (safe_area.right - w, safe_area.y, safe_area.bottom),
            ]

        all_obs = obstacles + placed_rects
        for cx, cy_min, cy_max in cols:
            if cx < safe_area.x or cx + w > safe_area.right:
                continue
            y = _next_clear_y(cx, w, h, cy_min, cy_max, all_obs, step_pad=gap)
            if y is not None:
                cand = pygame.Rect(cx, y, w, h)
                if safe_area.contains(cand):
                    return cand
        return None

    for req in ordered:
        want_compact_first = all_mode and (req.card_id != last_toggled)
        rect = None
        mode = "full"
        if not want_compact_first:
            rect = try_place_card(req, req.full_h, req.prefer_side)
        if rect is None:
            rect = try_place_card(req, req.compact_h, req.prefer_side)
            mode = "compact"
        if rect is not None:
            alloc.slots[req.card_id] = (rect, mode)
            placed_rects.append(rect)
        else:
            alloc.hidden_ids.append(req.card_id)

    if alloc.hidden_ids:
        bw, bh = 98, 22
        bx = safe_area.x if planner_open else (safe_area.right - bw)
        by = safe_area.bottom - bh
        cand = pygame.Rect(bx, by, bw, bh)
        if _collides_any(cand, obstacles + placed_rects):
            # Cari di strip bawah tengah
            alt_y = _next_clear_y(left_x + col_w + gap, bw, bh, safe_area.bottom - bh - 40, safe_area.bottom, obstacles + placed_rects, step_pad=4)
            if alt_y is not None:
                cand = pygame.Rect(left_x + col_w + gap, alt_y, bw, bh)
        alloc.badge_rect = cand

    return alloc

