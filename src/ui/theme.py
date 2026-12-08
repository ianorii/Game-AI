"""src/ui/theme.py - Tema tunggal warna terang (high-contrast) dan hierarki font terpusat."""

import logging
import os
from typing import Any, Dict, List, Optional, Tuple
import pygame

logger = logging.getLogger(__name__)

# ==============================================================================
# PALET TEMA INSPECTOR & MODAL (BATCH 9 - SIAP PROYEKTOR)
# ==============================================================================
CANVAS_BG: Tuple[int, int, int] = (248, 250, 252)        # #F8FAFC
CARD_BG: Tuple[int, int, int] = (255, 255, 255)          # #FFFFFF
CARD_HEADER_BG: Tuple[int, int, int] = (241, 245, 249)   # #F1F5F9 (header kartu terang tenang)
TINT_MINT: Tuple[int, int, int] = (236, 253, 245)        # #ECFDF5 (pastel mint lembut)
TINT_AMBER: Tuple[int, int, int] = (254, 249, 231)       # #FEF9E7 (pastel krem lembut)
TINT_RED: Tuple[int, int, int] = (254, 242, 242)         # #FEF2F2 (pastel mawar lembut)
TINT_BLUE: Tuple[int, int, int] = (239, 246, 255)        # #EFF6FF (pastel biru lembut)
TOOLTIP_CREAM: Tuple[int, int, int] = (251, 242, 235)    # #FBF2EB (Tooltips Panel.png)
DARK_HEADER_BG: Tuple[int, int, int] = (30, 41, 59)      # #1E293B (Slate gelap tenang)
BORDER_SLATE: Tuple[int, int, int] = (203, 213, 225)     # #CBD5E1
BORDER_SUBTLE: Tuple[int, int, int] = (226, 232, 240)    # #E2E8F0

TEXT_PRIMARY: Tuple[int, int, int] = (30, 41, 59)        # #1E293B (~14.6:1 di putih)
TEXT_SECONDARY: Tuple[int, int, int] = (62, 76, 97)     # #3E4C61 (>= 7.8:1 di putih/krem)
TEXT_LIGHT: Tuple[int, int, int] = (248, 244, 232)       # #F8F4E8 (teks terang di Title Panel 2)
TEXT_MUTED_DARK: Tuple[int, int, int] = (226, 232, 240)  # #E2E8F0 (sub-label di Title Panel 2)
TEXT_GOLD_ON_DARK: Tuple[int, int, int] = (253, 224, 71) # #FDE047
TEXT_MINT_ON_DARK: Tuple[int, int, int] = (134, 239, 172)# #86EFAC
TEXT_RED_ON_DARK: Tuple[int, int, int] = (254, 202, 202) # #FECACA (>= 8:1 di #353540)
TEXT_BLUE_ON_DARK: Tuple[int, int, int] = (147, 197, 253)# #93C5FD

ACCENT_BLUE: Tuple[int, int, int] = (30, 64, 175)        # #1E40AF (>= 7.6:1 di putih & tint biru)
ACCENT_RED: Tuple[int, int, int] = (143, 29, 29)         # #8F1D1D (>= 7.3:1 di putih & tint merah)
ACCENT_GREEN: Tuple[int, int, int] = (20, 83, 45)        # #14532D (>= 7.9:1 di putih & tint mint)

# ==============================================================================
# HIERARKI FONT TUNGGAL (>= 12 px LOGIS; TANPA FONT < 12)
# ==============================================================================
FONT_SPECS: Dict[str, Tuple[str, int, bool]] = {
    "panel_title": ("sans", 15, True),
    "card_title": ("sans", 13, True),
    "body": ("sans", 13, False),
    "label": ("sans", 12, False),
    "label_bold": ("sans", 12, True),
    "mono": ("mono", 12, False),
}

_FONT_CACHE: Optional[Dict[str, pygame.font.Font]] = None
_LOADED_FONT_PATHS: Dict[str, str] = {}
_THEME_WARMED_UP: bool = False

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_REPO_FONTS_DIR = os.path.join(_REPO_ROOT, "assets", "fonts")

_SANS_REGULAR_CANDIDATES = (
    os.path.join(_REPO_FONTS_DIR, "NotoSans-Regular.ttf"),
    "/usr/share/fonts/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
)
_SANS_BOLD_CANDIDATES = (
    os.path.join(_REPO_FONTS_DIR, "NotoSans-Bold.ttf"),
    "/usr/share/fonts/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/liberation/LiberationSans-Bold.ttf",
)
_MONO_REGULAR_CANDIDATES = (
    os.path.join(_REPO_FONTS_DIR, "NotoSansMono-Regular.ttf"),
    "/usr/share/fonts/noto/NotoSansMono-Regular.ttf",
    "/usr/share/fonts/TTF/JetBrainsMonoNerdFont-Regular.ttf",
    "/usr/share/fonts/liberation/LiberationMono-Regular.ttf",
)


def _load_ttf(candidates: Tuple[str, ...], size: int, bold: bool = False, mono: bool = False) -> Tuple[pygame.font.Font, str]:
    """Memuat TTF dari assets/fonts/ repo lebih dulu, lalu font sistem, lalu default pygame."""
    for path in candidates:
        if os.path.exists(path):
            try:
                return pygame.font.Font(path, size), path
            except Exception as exc:
                logger.warning("Gagal memuat font kandidat '%s': %s", path, exc)

    sys_spec = "notosansmono,jetbrainsmono,liberationmono,monospace" if mono else "notosans,liberationsans,dejavusans"
    try:
        matched = pygame.font.match_font(sys_spec, bold=bold)
        if matched and os.path.exists(matched):
            return pygame.font.Font(matched, size), matched
    except Exception as exc:
        logger.warning("SysFont lookup (%s) gagal: %s", sys_spec, exc)

    fallback_pt = max(18, int(round(size * 1.45)))
    logger.warning(
        "Font repo (assets/fonts/) dan font sistem (%s) tidak ditemukan; memakai font bawaan pygame (size=%d).",
        sys_spec, fallback_pt,
    )
    return pygame.font.Font(None, fallback_pt), "pygame:default"


def get_theme_fonts() -> Dict[str, pygame.font.Font]:
    """Mengambil kamus font tema tunggal yang di-cache sekali per proses."""
    global _FONT_CACHE
    if _FONT_CACHE is not None:
        return _FONT_CACHE
    if not pygame.font.get_init():
        pygame.font.init()

    fonts: Dict[str, pygame.font.Font] = {}
    for role, (family, size, bold) in FONT_SPECS.items():
        if family == "mono":
            candidates = _MONO_REGULAR_CANDIDATES
            is_mono = True
        elif bold:
            candidates = _SANS_BOLD_CANDIDATES
            is_mono = False
        else:
            candidates = _SANS_REGULAR_CANDIDATES
            is_mono = False
        f_obj, f_src = _load_ttf(candidates, size, bold=bold, mono=is_mono)
        fonts[role] = f_obj
        _LOADED_FONT_PATHS[role] = f_src

    _FONT_CACHE = fonts
    return _FONT_CACHE


def warm_up_theme_fonts() -> Dict[str, pygame.font.Font]:
    """Memanaskan cache font tema beserta glif ASCII umum satu kali per proses."""
    global _THEME_WARMED_UP
    fonts = get_theme_fonts()
    if _THEME_WARMED_UP:
        return fonts
    sample = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.,:;[]()|+-*/=<>%!"
    for f_obj in fonts.values():
        try:
            f_obj.render(sample, True, TEXT_PRIMARY)
        except Exception as exc:
            logger.warning("Gagal memanaskan glif font tema: %s", exc)
    _THEME_WARMED_UP = True
    return fonts


def get_loaded_font_paths() -> Dict[str, str]:
    """Mengembalikan path font aktual yang dimuat untuk setiap peran."""
    get_theme_fonts()
    return dict(_LOADED_FONT_PATHS)


def _srgb_channel(c: int) -> float:
    x = max(0.0, min(1.0, float(c) / 255.0))
    return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: Tuple[int, int, int]) -> float:
    r, g, b = rgb[:3]
    return 0.2126 * _srgb_channel(r) + 0.7152 * _srgb_channel(g) + 0.0722 * _srgb_channel(b)


def contrast_ratio(fg: Tuple[int, int, int], bg: Tuple[int, int, int]) -> float:
    """Menghitung rasio kontras WCAG 2.1 antara foreground dan background."""
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def build_contrast_table() -> List[Dict[str, Any]]:
    """Menyusun tabel rasio kontras untuk seluruh pasangan warna teks/latar aktif."""
    pairs = [
        ("TEXT_PRIMARY (#1E293B) on CARD_BG (#FFFFFF)", TEXT_PRIMARY, CARD_BG, "text"),
        ("TEXT_PRIMARY (#1E293B) on CANVAS_BG (#F8FAFC)", TEXT_PRIMARY, CANVAS_BG, "text"),
        ("TEXT_PRIMARY (#1E293B) on CARD_HEADER_BG (#F1F5F9)", TEXT_PRIMARY, CARD_HEADER_BG, "text"),
        ("TEXT_PRIMARY (#1E293B) on TINT_MINT (#ECFDF5)", TEXT_PRIMARY, TINT_MINT, "text"),
        ("TEXT_PRIMARY (#1E293B) on TINT_AMBER (#FEF9E7)", TEXT_PRIMARY, TINT_AMBER, "text"),
        ("TEXT_PRIMARY (#1E293B) on TINT_RED (#FEF2F2)", TEXT_PRIMARY, TINT_RED, "text"),
        ("TEXT_PRIMARY (#1E293B) on TINT_BLUE (#EFF6FF)", TEXT_PRIMARY, TINT_BLUE, "text"),
        ("TEXT_PRIMARY (#1E293B) on TOOLTIP_CREAM (#FBF2EB)", TEXT_PRIMARY, TOOLTIP_CREAM, "text"),
        ("TEXT_SECONDARY (#3E4C61) on CARD_BG (#FFFFFF)", TEXT_SECONDARY, CARD_BG, "text"),
        ("TEXT_SECONDARY (#3E4C61) on CANVAS_BG (#F8FAFC)", TEXT_SECONDARY, CANVAS_BG, "text"),
        ("TEXT_SECONDARY (#3E4C61) on CARD_HEADER_BG (#F1F5F9)", TEXT_SECONDARY, CARD_HEADER_BG, "text"),
        ("TEXT_SECONDARY (#3E4C61) on TOOLTIP_CREAM (#FBF2EB)", TEXT_SECONDARY, TOOLTIP_CREAM, "text"),
        ("ACCENT_BLUE (#1E40AF) on CARD_BG (#FFFFFF)", ACCENT_BLUE, CARD_BG, "accent"),
        ("ACCENT_BLUE (#1E40AF) on TINT_BLUE (#EFF6FF)", ACCENT_BLUE, TINT_BLUE, "accent"),
        ("ACCENT_RED (#8F1D1D) on CARD_BG (#FFFFFF)", ACCENT_RED, CARD_BG, "accent"),
        ("ACCENT_RED (#8F1D1D) on TINT_RED (#FEF2F2)", ACCENT_RED, TINT_RED, "accent"),
        ("ACCENT_GREEN (#14532D) on CARD_BG (#FFFFFF)", ACCENT_GREEN, CARD_BG, "accent"),
        ("ACCENT_GREEN (#14532D) on TINT_MINT (#ECFDF5)", ACCENT_GREEN, TINT_MINT, "accent"),
        ("TEXT_LIGHT (#F8F4E8) on DARK_HEADER_BG (#1E293B)", TEXT_LIGHT, DARK_HEADER_BG, "header"),
        ("TEXT_GOLD_ON_DARK (#FDE047) on DARK_HEADER_BG (#1E293B)", TEXT_GOLD_ON_DARK, DARK_HEADER_BG, "header"),
        ("TEXT_MINT_ON_DARK (#86EFAC) on DARK_HEADER_BG (#1E293B)", TEXT_MINT_ON_DARK, DARK_HEADER_BG, "header"),
        ("TEXT_RED_ON_DARK (#FECACA) on DARK_HEADER_BG (#1E293B)", TEXT_RED_ON_DARK, DARK_HEADER_BG, "header"),
        ("BORDER_SLATE (#CBD5E1) on CARD_BG (#FFFFFF)", BORDER_SLATE, CARD_BG, "decorative"),
    ]
    rows: List[Dict[str, Any]] = []
    for label, fg, bg, kind in pairs:
        ratio = contrast_ratio(fg, bg)
        rows.append({"pair": label, "fg": fg, "bg": bg, "kind": kind, "ratio": round(ratio, 2)})
    return rows
