"""
src/core/debug/cards.py - Primitif kartu UI terang/slate yang rapih dan readable.

Menggunakan token warna dan font resmi dari `src/ui/theme.py` agar 100% konsisten
dengan studio UI utama dan memenuhi kontras WCAG >= 4.5:1.
"""

import re
from typing import Dict, List, Optional, Sequence, Tuple

import pygame

from core.debug.layout import VStack
from ui.theme import (
    ACCENT_BLUE,
    ACCENT_GREEN,
    ACCENT_RED,
    BORDER_SLATE,
    CANVAS_BG,
    CARD_BG,
    CARD_HEADER_BG,
    DARK_HEADER_BG,
    TEXT_LIGHT,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    get_theme_fonts,
)


ACCENT_AMBER = (146, 64, 14)   # #92400E (>= 7:1 di atas putih)
CHIP_NEUTRAL_BG = (241, 245, 249)
CHIP_GREEN_BG = (220, 252, 231)
CHIP_AMBER_BG = (254, 243, 199)
CHIP_RED_BG = (254, 226, 226)
CHIP_BLUE_BG = (219, 234, 254)


_FIT_CACHE: Dict[Tuple[int, str, int], str] = {}
_TEXT_CACHE: Dict[Tuple[str, Tuple[int, int, int], int], pygame.Surface] = {}
_PANEL_BG_CACHE: Dict[Tuple[int, int, bool], pygame.Surface] = {}


def get_debug_fonts() -> Dict[str, pygame.font.Font]:
    """Kembalikan font standar dari tema utama (NotoSans + NotoSansMono)."""
    fonts = get_theme_fonts()
    return {
        "header": fonts["panel_title"],
        "title": fonts["card_title"],
        "body": fonts["body"],
        "label": fonts["label"],
        "badge": fonts["label"],
        "label_bold": fonts["label_bold"],
        "mono": fonts["mono"],
    }


_ACTIVE_TEXT_FN = None


def set_active_text_fn(fn):
    global _ACTIVE_TEXT_FN
    _ACTIVE_TEXT_FN = fn


def fit_text(font: pygame.font.Font, text: str, max_w: Optional[int]) -> str:
    """Potong teks panjang dengan '...' agar tidak pernah melebihi `max_w` piksel."""
    s = str(text)
    if max_w is None or max_w <= 10 or font.size(s)[0] <= max_w:
        return s
    key = (id(font), s, int(max_w))
    cached = _FIT_CACHE.get(key)
    if cached is not None:
        return cached
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.size(s[:mid] + "...")[0] <= max_w:
            lo = mid
        else:
            hi = mid - 1
    res = (s[:lo] + "...") if lo > 0 else "..."
    if len(_FIT_CACHE) > 800:
        _FIT_CACHE.clear()
    _FIT_CACHE[key] = res
    return res


def render_cached_text(
    text: str,
    color: Tuple[int, int, int],
    font: pygame.font.Font,
    max_w: Optional[int] = None,
) -> pygame.Surface:
    s = fit_text(font, text, max_w)
    key = (s, color, id(font))
    surf = _TEXT_CACHE.get(key)
    if surf is None:
        surf = font.render(s, True, color)
        if len(_TEXT_CACHE) > 1400:
            _TEXT_CACHE.clear()
        _TEXT_CACHE[key] = surf
    return surf


def draw_text(
    surface: pygame.Surface,
    text: str,
    pos: Tuple[int, int],
    color: Tuple[int, int, int] = TEXT_PRIMARY,
    font: Optional[pygame.font.Font] = None,
    max_w: Optional[int] = None,
) -> pygame.Rect:
    f = font or get_debug_fonts()["label"]
    if _ACTIVE_TEXT_FN is not None:
        return _ACTIVE_TEXT_FN(surface, text, pos, color=color, font=f, max_w=max_w)
    surf = render_cached_text(text, color, f, max_w=max_w)
    surface.blit(surf, pos)
    return surf.get_rect(topleft=pos)


def draw_chip(
    surface: pygame.Surface,
    pos: Tuple[int, int],
    text: str,
    fg: Tuple[int, int, int] = TEXT_PRIMARY,
    bg: Tuple[int, int, int] = CHIP_NEUTRAL_BG,
    border: Tuple[int, int, int] = BORDER_SLATE,
    font: Optional[pygame.font.Font] = None,
    pad_x: int = 6,
    height: int = 18,
    max_w: Optional[int] = None,
    right_align: bool = False,
) -> pygame.Rect:
    """Gambar chip status berbentuk pil dengan padding yang rapi."""
    f = font or get_debug_fonts()["badge"]
    txt_max = None if max_w is None else max(12, max_w - 2 * pad_x)
    surf = render_cached_text(text, fg, f, max_w=txt_max)
    w = surf.get_width() + 2 * pad_x
    if max_w is not None:
        w = min(w, max_w)
    x = (pos[0] - w) if right_align else pos[0]
    rect = pygame.Rect(x, pos[1], w, height)
    pygame.draw.rect(surface, bg, rect, border_radius=5)
    pygame.draw.rect(surface, border, rect, 1, border_radius=5)
    surface.blit(surf, (rect.x + (rect.w - surf.get_width()) // 2, rect.y + (rect.h - surf.get_height()) // 2))
    return rect


def draw_card(
    surface: pygame.Surface,
    rect: pygame.Rect,
    title: str,
    hotkey: str = "",
    status_chip: Optional[Tuple[str, Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int]]] = None,
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
    accent_color: Tuple[int, int, int] = ACCENT_BLUE,
) -> VStack:
    """
    Gambar kontainer kartu frosted-light dengan strip aksen kiri, header terang beresolusi tinggi,
    dan badge status/hotkey yang jelas tanpa blok header gelap berat.
    """
    fmap = fonts or get_debug_fonts()
    hdr_h = min(26, rect.h)
    key = (rect.w, rect.h, accent_color)
    bg = _PANEL_BG_CACHE.get(key)
    if bg is None:
        bg = pygame.Surface((rect.w, rect.h), pygame.SRCALPHA)
        bg.fill((252, 253, 255, 240))
        pygame.draw.rect(
            bg,
            (236, 241, 248, 250),
            (0, 0, rect.w, hdr_h),
            border_top_left_radius=8,
            border_top_right_radius=8,
        )
        pygame.draw.line(bg, (214, 222, 234), (1, hdr_h), (rect.w - 2, hdr_h), 1)
        # Strip aksen vertikal kiri sesuai identitas algoritma
        pygame.draw.rect(
            bg,
            (*accent_color, 255),
            (0, 2, 4, max(4, rect.h - 4)),
            border_top_left_radius=6,
            border_bottom_left_radius=6,
        )
        pygame.draw.rect(bg, (186, 198, 214), bg.get_rect(), 1, border_radius=8)
        if len(_PANEL_BG_CACHE) > 48:
            _PANEL_BG_CACHE.clear()
        _PANEL_BG_CACHE[key] = bg
    surface.blit(bg, rect.topleft)

    right_cursor = rect.right - 8
    if status_chip is not None:
        st_txt, st_fg, st_bg, st_bd = status_chip
        cr = draw_chip(
            surface,
            (right_cursor, rect.y + 4),
            st_txt,
            fg=st_fg,
            bg=st_bg,
            border=st_bd,
            font=fmap["badge"],
            pad_x=6,
            height=18,
            max_w=108,
            right_align=True,
        )
        right_cursor = cr.x - 5

    title_x = rect.x + 10
    if hotkey:
        hr = draw_chip(
            surface,
            (title_x, rect.y + 4),
            hotkey,
            fg=(255, 255, 255),
            bg=accent_color,
            border=accent_color,
            font=fmap["badge"],
            pad_x=6,
            height=18,
        )
        title_x = hr.right + 6

    max_title_w = max(20, right_cursor - title_x - 2)
    t_surf = render_cached_text(title, TEXT_PRIMARY, fmap["title"], max_w=max_title_w)
    surface.blit(t_surf, (title_x, rect.y + (hdr_h - t_surf.get_height()) // 2))

    return VStack(rect, pad_x=11, top_offset=hdr_h + 6, bottom_pad=6, gap=4)


def draw_metric_grid(
    surface: pygame.Surface,
    stack: VStack,
    items: Sequence[Tuple[str, str, Tuple[int, int, int]]],
    cols: int = 3,
    row_h: int = 34,
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
) -> List[pygame.Rect]:
    """Gambar grid metrik terstruktur (kotak terang berbingkai tipis dengan angka monospace)."""
    fmap = fonts or get_debug_fonts()
    rects: List[pygame.Rect] = []
    if not items or stack.remaining_h() < 20:
        return rects

    gap_x = 5
    rows = (len(items) + cols - 1) // cols
    for r_idx in range(rows):
        if stack.remaining_h() < row_h:
            break
        band = stack.take(row_h, gap=4)
        cell_w = (band.w - gap_x * (cols - 1)) // cols
        for c_idx in range(cols):
            idx = r_idx * cols + c_idx
            if idx >= len(items):
                break
            lbl, val, col = items[idx]
            cx = band.x + c_idx * (cell_w + gap_x)
            box = pygame.Rect(cx, band.y, cell_w, band.h)
            pygame.draw.rect(surface, (244, 247, 252), box, border_radius=5)
            pygame.draw.rect(surface, (226, 232, 240), box, 1, border_radius=5)
            draw_text(surface, lbl, (box.x + 6, box.y + 2), TEXT_SECONDARY, fmap["badge"], max_w=box.w - 12)
            draw_text(surface, val, (box.x + 6, box.y + 15), col, fmap["mono"], max_w=box.w - 12)
            rects.append(box)
    return rects


def draw_metric_row(
    surface: pygame.Surface,
    stack: VStack,
    label: str,
    value: str,
    value_color: Tuple[int, int, int] = TEXT_PRIMARY,
    label_color: Tuple[int, int, int] = TEXT_SECONDARY,
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
    h: int = 17,
    mono_value: bool = True,
) -> Optional[pygame.Rect]:
    if stack.remaining_h() < h:
        return None
    fmap = fonts or get_debug_fonts()
    row = stack.take(h, gap=2)
    val_font = fmap["mono"] if mono_value else fmap["label"]
    # Hitung lebar nilai dulu (maks 58% baris) agar label & nilai tidak pernah berbenturan
    max_val_w = int(row.w * 0.58)
    v_surf = render_cached_text(value, value_color, val_font, max_w=max_val_w)
    lbl_max_w = max(24, row.w - v_surf.get_width() - 8)
    l_surf = render_cached_text(label, label_color, fmap["label"], max_w=lbl_max_w)
    surface.blit(l_surf, (row.x, row.y + (row.h - l_surf.get_height()) // 2))
    surface.blit(v_surf, (row.right - v_surf.get_width(), row.y + (row.h - v_surf.get_height()) // 2))
    return row


def draw_bar(
    surface: pygame.Surface,
    stack: VStack,
    label: str,
    frac: float,
    value_text: str = "",
    fill_color: Tuple[int, int, int] = ACCENT_BLUE,
    warn_frac: Optional[float] = None,
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
) -> Optional[pygame.Rect]:
    """Gambar label + bar progres terpisah secara vertikal lewat VStack."""
    if stack.remaining_h() < 28:
        return None
    fmap = fonts or get_debug_fonts()
    draw_metric_row(surface, stack, label, value_text, TEXT_PRIMARY, TEXT_SECONDARY, fonts=fmap, h=15)
    bar = stack.take(9, gap=5)
    clamped = max(0.0, min(1.0, float(frac)))
    col = ACCENT_AMBER if (warn_frac is not None and clamped >= warn_frac) else fill_color
    if warn_frac is not None and clamped > 1.0:
        col = ACCENT_RED
    pygame.draw.rect(surface, (226, 232, 240), bar, border_radius=4)
    if clamped > 0.0:
        fill_w = max(2, int(bar.w * clamped))
        pygame.draw.rect(surface, col, (bar.x, bar.y, fill_w, bar.h), border_radius=4)
    pygame.draw.rect(surface, BORDER_SLATE, bar, 1, border_radius=4)
    return bar


def downsample_series(vals: Sequence[float], max_points: int) -> List[float]:
    """Downsample deret skor ke jumlah piksel horizontal area sparkline."""
    if not vals:
        return []
    n = len(vals)
    if max_points <= 1 or n <= max_points:
        return list(vals)
    step = (n - 1) / float(max_points - 1)
    return [vals[min(n - 1, int(round(i * step)))] for i in range(max_points)]


def draw_sparkline(
    surface: pygame.Surface,
    stack: VStack,
    title: str,
    current_vals: Sequence[float],
    best_vals: Optional[Sequence[float]] = None,
    color_curr: Tuple[int, int, int] = ACCENT_BLUE,
    color_best: Tuple[int, int, int] = ACCENT_GREEN,
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
    chart_h: int = 44,
) -> Optional[pygame.Rect]:
    """Gambar area grafik riwayat skor terpisah penuh dari komponen lain."""
    needed = 16 + chart_h
    if stack.remaining_h() < needed:
        return None
    fmap = fonts or get_debug_fonts()
    all_vals = list(current_vals) + (list(best_vals) if best_vals else [])
    if all_vals:
        lo, hi = min(all_vals), max(all_vals)
        range_lbl = f"{lo:.1f}..{hi:.1f}"
    else:
        lo, hi = 0.0, 1.0
        range_lbl = "-"
    draw_metric_row(surface, stack, title, range_lbl, TEXT_SECONDARY, TEXT_SECONDARY, fonts=fmap, h=15)

    box = stack.take(chart_h, gap=4)
    pygame.draw.rect(surface, CANVAS_BG, box, border_radius=4)
    pygame.draw.rect(surface, BORDER_SLATE, box, 1, border_radius=4)

    if len(current_vals) >= 2:
        inner = box.inflate(-8, -8)
        rng = (hi - lo) or 1.0
        max_pts = max(2, min(inner.w, 120))
        curr_ds = downsample_series(current_vals, max_pts)
        # Skala X dikunci min 20 slot saat riwayat masih pendek agar grafik tumbuh natural ke kanan
        x_slots = max(20, len(curr_ds))

        def to_pts(series: Sequence[float]) -> List[Tuple[int, int]]:
            out = []
            for i, v in enumerate(series):
                x = inner.x + int(inner.w * i / max(1, x_slots - 1))
                y = inner.bottom - int(inner.h * (v - lo) / rng)
                out.append((x, y))
            return out

        pts_curr = to_pts(curr_ds)
        if len(pts_curr) >= 2:
            pygame.draw.lines(surface, color_curr, False, pts_curr, 1)

        if best_vals and len(best_vals) >= 2:
            best_ds = downsample_series(best_vals, max_pts)
            pts_best = to_pts(best_ds)
            if len(pts_best) >= 2:
                pygame.draw.lines(surface, color_best, False, pts_best, 2)
            # Penanda titik best
            best_idx = max(range(len(best_ds)), key=lambda i: best_ds[i])
            pygame.draw.circle(surface, color_best, pts_best[best_idx], 3)

    return box


def _wrap_text(font: pygame.font.Font, text: str, max_w: int) -> List[str]:
    """Bungkus teks menjadi beberapa baris berdasarkan lebar piksel tanpa membelah tuple koordinat (x, y)."""
    s = str(text)
    if font.size(s)[0] <= max_w:
        return [s]
    words = re.findall(r"\([^)]+\)|\S+", s)
    lines: List[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip() if cur else w
        if font.size(cand)[0] <= max_w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w if font.size(w)[0] <= max_w else fit_text(font, w, max_w)
    if cur:
        lines.append(cur)
    return lines or [fit_text(font, s, max_w)]


def draw_tooltip(
    surface: pygame.Surface,
    cursor_pos: Tuple[int, int],
    lines: Sequence[Tuple[str, Tuple[int, int, int]]],
    title: Optional[str] = None,
    avoid_rects: Sequence[pygame.Rect] = (),
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
) -> Optional[pygame.Rect]:
    """Gambar tooltip dekat kursor (word-wrapped, diklem ke layar & hindari semua rect kartu)."""
    if not lines:
        return None
    fmap = fonts or get_debug_fonts()
    pad = 7
    line_h = 16
    hdr_h = 18 if title else 0
    wrap_w = 236

    rendered = []
    max_w = fmap["title"].size(title)[0] if title else 0
    for txt, col in lines:
        for wline in _wrap_text(fmap["badge"], txt, wrap_w):
            surf = render_cached_text(wline, col, fmap["badge"])
            rendered.append(surf)
            max_w = max(max_w, surf.get_width())

    w = max_w + 2 * pad
    h = hdr_h + len(rendered) * line_h + 2 * pad - (2 if title else 0)
    sw, sh = surface.get_size()

    # Coba 4 posisi kuadran di sekitar kursor: kanan-bawah, kiri-bawah, kanan-atas, kiri-atas
    cx, cy = cursor_pos
    cands = [
        pygame.Rect(cx + 14, cy + 14, w, h),
        pygame.Rect(cx - w - 12, cy + 14, w, h),
        pygame.Rect(cx + 14, cy - h - 12, w, h),
        pygame.Rect(cx - w - 12, cy - h - 12, w, h),
    ]
    chosen = None
    for cand in cands:
        cand.x = max(6, min(sw - w - 6, cand.x))
        cand.y = max(6, min(sh - h - 6, cand.y))
        if not any(r is not None and cand.colliderect(r) for r in avoid_rects):
            chosen = cand
            break
    if chosen is None:
        chosen = cands[0]
        chosen.x = max(6, min(sw - w - 6, chosen.x))
        chosen.y = max(6, min(sh - h - 6, chosen.y))

    bg = pygame.Surface((chosen.w, chosen.h), pygame.SRCALPHA)
    bg.fill((*CARD_BG, 248))
    pygame.draw.rect(bg, BORDER_SLATE, bg.get_rect(), 1, border_radius=6)
    surface.blit(bg, chosen.topleft)

    y = chosen.y + pad
    if title:
        draw_text(surface, title, (chosen.x + pad, y), TEXT_PRIMARY, fmap["title"], max_w=chosen.w - 2 * pad)
        y += hdr_h
    for surf in rendered:
        surface.blit(surf, (chosen.x + pad, y))
        y += line_h
    return chosen

