"""
src/ui/kit.py - Kit UI ringan berbasis aset pixel-art assets/LiteUI-Fantasy/Exported.

Fitur utama:
  * Aset dimuat sekali secara lazy dengan convert_alpha().
  * 9-slice scaling memakai nearest-neighbor (pygame.transform.scale) dan
    skala tepi kelipatan bulat.
  * Hasil render di-cache berdasarkan (nama, ukuran, skala) sehingga draw()
    per frame berbiaya rendah (< 1 ms).
"""

import os
from typing import Dict, Optional, Tuple
import pygame

import config


# Margin 9-slice (left, top, right, bottom) hasil inspeksi piksel aktual aset.
DEFAULT_NINE_SLICE_MARGINS: Dict[str, Tuple[int, int, int, int]] = {
    "Panel.png": (10, 10, 10, 10),
    "Panel 2.png": (10, 10, 10, 10),
    "Title Panel 2.png": (6, 4, 6, 4),
    "Title Panel 1.png": (6, 5, 6, 4),
    "Tooltips Panel.png": (6, 6, 6, 6),
    "Dialog Panel.png": (8, 8, 8, 8),
    "Blue Desc Frame.png": (3, 3, 3, 3),
    "Gold Desc Frame.png": (3, 3, 3, 3),
    "Red Desc Frame.png": (3, 3, 3, 3),
    "Slot.png": (3, 3, 3, 3),
    "Slot 2.png": (3, 3, 3, 3),
    "Btn Frame.png": (3, 3, 3, 3),
    "Big Dark Btn.png": (4, 4, 4, 4),
    "Big Wood 1 Btn.png": (4, 4, 4, 4),
    "Big Wood 2 Btn.png": (4, 4, 4, 4),
    "Input Field 1.png": (5, 4, 5, 4),
    "Checkbox Btn Frame.png": (2, 2, 2, 2),
    "Progress Frame.png": (4, 2, 4, 2),
    "Bar Frame.png": (2, 1, 2, 1),
    "Tab Btn 1.png": (4, 4, 4, 4),
    "Tab Btn 2.png": (4, 4, 4, 4),
}


def _to_alpha_surface(surf: pygame.Surface) -> pygame.Surface:
    """Konversi ke permukaan alpha-aware bila display pygame sudah siap."""
    if pygame.display.get_surface() is not None:
        return surf.convert_alpha()
    return surf


class UIKit:
    """Loader, cache, dan renderer komponen LiteUI-Fantasy."""

    def __init__(self, asset_dir: Optional[str] = None):
        if asset_dir is None:
            asset_dir = os.path.join(config.ASSETS_DIR, "LiteUI-Fantasy", "Exported")
        self.asset_dir = asset_dir
        self._raw_cache: Dict[str, Optional[pygame.Surface]] = {}
        self._scaled_cache: Dict[Tuple, pygame.Surface] = {}

    def _load_raw(self, name: str) -> Optional[pygame.Surface]:
        if name in self._raw_cache:
            return self._raw_cache[name]
        path = os.path.join(self.asset_dir, name)
        if not os.path.isfile(path):
            self._raw_cache[name] = None
            return None
        loaded = _to_alpha_surface(pygame.image.load(path))
        self._raw_cache[name] = loaded
        return loaded

    def get_nine_slice(
        self,
        name: str,
        size: Tuple[int, int],
        scale: int = 2,
        margins: Optional[Tuple[int, int, int, int]] = None,
    ) -> pygame.Surface:
        """Bangun dan cache surface 9-slice seukuran (w, h) dengan scale bulat."""
        w = max(1, int(size[0]))
        h = max(1, int(size[1]))
        int_scale = max(1, int(scale))
        if margins is None:
            margins = DEFAULT_NINE_SLICE_MARGINS.get(name, (6, 6, 6, 6))
        ml, mt, mr, mb = (max(0, int(v)) for v in margins)
        key = ("9s", name, (w, h), int_scale, (ml, mt, mr, mb))
        cached = self._scaled_cache.get(key)
        if cached is not None:
            return cached

        src = self._load_raw(name)
        out = pygame.Surface((w, h), pygame.SRCALPHA)
        if src is None:
            out.fill((220, 212, 200, 255))
            pygame.draw.rect(out, (60, 56, 70), out.get_rect(), 2)
            out = _to_alpha_surface(out)
            self._scaled_cache[key] = out
            return out

        sw, sh = src.get_size()
        # Pastikan margin tidak melebihi dimensi sumber
        ml = min(ml, max(0, (sw - 1) // 2))
        mr = min(mr, max(0, sw - ml - 1))
        mt = min(mt, max(0, (sh - 1) // 2))
        mb = min(mb, max(0, sh - mt - 1))

        dl = ml * int_scale
        dt = mt * int_scale
        dr = mr * int_scale
        db = mb * int_scale

        # Bila ukuran target lebih kecil dari 2x tepi berskala, fallback scale langsung
        if w <= dl + dr or h <= dt + db or sw - ml - mr <= 0 or sh - mt - mb <= 0:
            scaled = pygame.transform.scale(src, (w, h))
            scaled = _to_alpha_surface(scaled)
            self._scaled_cache[key] = scaled
            return scaled

        mid_sw = sw - ml - mr
        mid_sh = sh - mt - mb
        mid_dw = w - dl - dr
        mid_dh = h - dt - db

        src_x = (0, ml, sw - mr)
        src_w = (ml, mid_sw, mr)
        src_y = (0, mt, sh - mb)
        src_h = (mt, mid_sh, mb)

        dst_x = (0, dl, w - dr)
        dst_w = (dl, mid_dw, dr)
        dst_y = (0, dt, h - db)
        dst_h = (dt, mid_dh, db)

        for r in range(3):
            if src_h[r] <= 0 or dst_h[r] <= 0:
                continue
            for c in range(3):
                if src_w[c] <= 0 or dst_w[c] <= 0:
                    continue
                patch = src.subsurface((src_x[c], src_y[r], src_w[c], src_h[r]))
                if patch.get_size() != (dst_w[c], dst_h[r]):
                    patch = pygame.transform.scale(patch, (dst_w[c], dst_h[r]))
                out.blit(patch, (dst_x[c], dst_y[r]))

        out = _to_alpha_surface(out)
        self._scaled_cache[key] = out
        return out

    def get_scaled(self, name: str, size: Optional[Tuple[int, int]] = None, scale: int = 2) -> pygame.Surface:
        """Skalakan aset (non-9-slice) dengan nearest-neighbor dan cache per (nama, ukuran, skala)."""
        int_scale = max(1, int(scale))
        src = self._load_raw(name)
        if src is None:
            tw, th = size if size is not None else (16 * int_scale, 8 * int_scale)
            fallback = pygame.Surface((max(1, int(tw)), max(1, int(th))), pygame.SRCALPHA)
            fallback.fill((120, 120, 130, 255))
            return _to_alpha_surface(fallback)

        sw, sh = src.get_size()
        tw, th = size if size is not None else (sw * int_scale, sh * int_scale)
        tw = max(1, int(tw))
        th = max(1, int(th))
        key = ("raw", name, (tw, th), int_scale)
        cached = self._scaled_cache.get(key)
        if cached is not None:
            return cached

        scaled = pygame.transform.scale(src, (tw, th))
        scaled = _to_alpha_surface(scaled)
        self._scaled_cache[key] = scaled
        return scaled

    def warm_up(self):
        """Memanaskan cache sprite LiteUI & ukuran 9-slice umum saat startup sebelum loop utama."""
        for raw_name in (
            "Panel.png",
            "Panel 2.png",
            "Title Panel 1.png",
            "Title Panel 2.png",
            "Tooltips Panel.png",
            "Blue Desc Frame.png",
            "Gold Desc Frame.png",
            "Red Desc Frame.png",
            "Big Dark Btn.png",
            "Big Wood 1 Btn.png",
            "Big Wood 2 Btn.png",
            "Btn Frame.png",
            "Checkbox Btn Frame.png",
            "Check Mark.png",
            "Slot.png",
            "Slot 2.png",
            "Progress Frame.png",
            "Progress Bar.png",
            "Bar Frame.png",
            "HP Bar.png",
            "MGC Bar.png",
            "Toggle On.png",
            "Toggle Off.png",
        ):
            self._load_raw(raw_name)
        for sz in ((418, 532), (398, 98), (398, 108), (398, 178), (398, 84), (398, 64), (398, 109), (398, 104), (398, 38), (382, 20), (204, 30), (188, 30)):
            self.get_nine_slice("Panel.png", sz, scale=1)
            self.get_nine_slice("Panel 2.png", sz, scale=1)
            self.get_nine_slice("Title Panel 2.png", sz, scale=1)
        self.get_nine_slice("Title Panel 1.png", (402, 22), scale=1)
        self.get_nine_slice("Slot.png", (16, 16), scale=1)
        self.get_nine_slice("Slot 2.png", (122, 42), scale=1)
        self.get_nine_slice("Tooltips Panel.png", (378, 98), scale=1)
        self.get_scaled("Toggle On.png", scale=2)
        self.get_scaled("Toggle Off.png", scale=2)
        self.get_scaled("Check Mark.png", size=(10, 8), scale=2)


_DEFAULT_KIT: Optional[UIKit] = None


def get_ui_kit() -> UIKit:
    """Mengambil instance singleton UIKit."""
    global _DEFAULT_KIT
    if _DEFAULT_KIT is None:
        _DEFAULT_KIT = UIKit()
    return _DEFAULT_KIT


def draw_panel_9slice(
    surface: pygame.Surface,
    rect: pygame.Rect,
    name: str = "Panel.png",
    scale: int = 2,
    margins: Optional[Tuple[int, int, int, int]] = None,
    kit: Optional[UIKit] = None,
) -> pygame.Rect:
    """Gambar panel 9-slice ke surface dan kembalikan pygame.Rect target."""
    r = pygame.Rect(rect)
    ui_kit = kit or get_ui_kit()
    panel_surf = ui_kit.get_nine_slice(name, (r.w, r.h), scale=scale, margins=margins)
    surface.blit(panel_surf, r.topleft)
    return r


def draw_cream_card(
    surface: pygame.Surface,
    rect: pygame.Rect,
    fill: Tuple[int, int, int] = (251, 242, 235),
    border: Tuple[int, int, int] = (78, 66, 58),
    bevel: Tuple[int, int, int] = (224, 210, 194),
    radius: int = 4,
) -> pygame.Rect:
    """Gambar kartu krem simetris (#FBF2EB) tanpa ekor callout sudut Tooltips Panel."""
    r = pygame.Rect(rect)
    if r.w <= 0 or r.h <= 0:
        return r
    pygame.draw.rect(surface, fill, r, border_radius=radius)
    if r.w > 4 and r.h > 4:
        pygame.draw.rect(surface, bevel, r.inflate(-2, -2), 1, border_radius=max(1, radius - 1))
    pygame.draw.rect(surface, border, r, 1, border_radius=radius)
    return r


def draw_bar(
    surface: pygame.Surface,
    rect: pygame.Rect,
    ratio: float,
    fill_name: str = "Progress Bar.png",
    frame_name: str = "Progress Frame.png",
    scale: int = 2,
    kit: Optional[UIKit] = None,
) -> pygame.Rect:
    """Gambar frame bar 9-slice dengan isian bar proporsional [0.0..1.0]."""
    r = pygame.Rect(rect)
    ui_kit = kit or get_ui_kit()
    draw_panel_9slice(surface, r, name=frame_name, scale=scale, kit=ui_kit)

    clamped = max(0.0, min(1.0, float(ratio)))
    ml, mt, mr, mb = DEFAULT_NINE_SLICE_MARGINS.get(frame_name, (3, 2, 3, 2))
    pad_x = min(r.w // 3, ml * max(1, int(scale)))
    pad_y = min(r.h // 3, mt * max(1, int(scale)))
    inner_w = max(0, r.w - pad_x - min(r.w // 3, mr * max(1, int(scale))))
    inner_h = max(1, r.h - pad_y - min(r.h // 3, mb * max(1, int(scale))))

    fill_w = int(round(inner_w * clamped))
    if fill_w > 0:
        fill_surf = ui_kit.get_scaled(fill_name, size=(fill_w, inner_h), scale=scale)
        surface.blit(fill_surf, (r.x + pad_x, r.y + pad_y))
    return r


def draw_toggle(
    surface: pygame.Surface,
    pos: Tuple[int, int],
    enabled: bool,
    scale: int = 2,
    kit: Optional[UIKit] = None,
) -> pygame.Rect:
    """Gambar aset Toggle On / Toggle Off pada posisi pos dengan scale bulat."""
    ui_kit = kit or get_ui_kit()
    name = "Toggle On.png" if enabled else "Toggle Off.png"
    tog_surf = ui_kit.get_scaled(name, scale=scale)
    x, y = int(pos[0]), int(pos[1])
    surface.blit(tog_surf, (x, y))
    return pygame.Rect(x, y, tog_surf.get_width(), tog_surf.get_height())


def draw_slot(
    surface: pygame.Surface,
    rect: pygame.Rect,
    icon: Optional[pygame.Surface] = None,
    scale: int = 2,
    kit: Optional[UIKit] = None,
) -> pygame.Rect:
    """Gambar bingkai Slot.png dan optional ikon di tengah."""
    r = pygame.Rect(rect)
    draw_panel_9slice(surface, r, name="Slot.png", scale=scale, kit=kit)
    if icon is not None:
        ix = r.x + (r.w - icon.get_width()) // 2
        iy = r.y + (r.h - icon.get_height()) // 2
        surface.blit(icon, (ix, iy))
    return r


def draw_checkbox(
    surface: pygame.Surface,
    pos: Tuple[int, int],
    checked: bool,
    size: int = 14,
    kit: Optional[UIKit] = None,
) -> pygame.Rect:
    """Gambar Checkbox Btn Frame.png dan Check Mark.png saat checked=True."""
    ui_kit = kit or get_ui_kit()
    box_size = max(8, int(size))
    r = pygame.Rect(int(pos[0]), int(pos[1]), box_size, box_size)
    draw_panel_9slice(surface, r, name="Checkbox Btn Frame.png", scale=1, kit=ui_kit)
    if checked:
        mw = max(6, box_size - 4)
        mh = max(5, int(round(mw * 0.8)))
        mark = ui_kit.get_scaled("Check Mark.png", size=(mw, mh), scale=1)
        surface.blit(mark, (r.x + (r.w - mark.get_width()) // 2, r.y + (r.h - mark.get_height()) // 2))
    return r
