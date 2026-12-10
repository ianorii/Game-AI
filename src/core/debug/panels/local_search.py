"""
src/core/debug/panels/local_search.py - Panel Debug Local Search (Simulated Annealing) [F3].
"""

from typing import Dict, List, Optional, Tuple

import pygame

import config
from core.debug.cards import (
    ACCENT_AMBER,
    CHIP_AMBER_BG,
    CHIP_GREEN_BG,
    CHIP_NEUTRAL_BG,
    draw_bar,
    draw_card,
    draw_metric_grid,
    draw_metric_row,
    draw_sparkline,
    get_debug_fonts,
)
from core.debug.layout import CardRequest
from ui.theme import ACCENT_BLUE, ACCENT_GREEN, ACCENT_RED, BORDER_SLATE, TEXT_PRIMARY, TEXT_SECONDARY


CARD_ID = "local"


class LocalSearchPanelState:
    """Melacak riwayat skor terbaik & delta langkah terakhir untuk sparkline dual-line."""

    def __init__(self):
        self._last_iter: int = -1
        self._last_curr: Optional[float] = None
        self.last_delta: float = 0.0
        self.best_history: List[float] = []

    def sync(self, snap) -> None:
        if snap is None:
            return
        if snap.iteration < self._last_iter or (snap.iteration == 0 and len(self.best_history) > 1):
            self.best_history.clear()
            self.last_delta = 0.0
            self._last_curr = None
        if snap.iteration != self._last_iter:
            if self._last_curr is not None:
                self.last_delta = snap.current_score - self._last_curr
            self._last_curr = snap.current_score
            self._last_iter = snap.iteration
            if snap.history:
                # Sinkronkan panjang best_history dengan snap.history (monotonic running max)
                running = snap.start_score
                b_vals = []
                for _it, sc in snap.history:
                    if sc > running:
                        running = sc
                    b_vals.append(max(running, snap.best_score) if len(b_vals) == len(snap.history) - 1 else running)
                self.best_history = b_vals


def build_request() -> CardRequest:
    return CardRequest(
        card_id=CARD_ID,
        full_h=228,
        compact_h=64,
        width=312,
        priority=2,
        prefer_side="left",
    )


def compute_sa_metrics(snap, last_delta: float = 0.0) -> Dict[str, float]:
    """Hitung metrik turunan SA secara deterministik (dapat diuji unit test)."""
    t0 = float(getattr(config, "SA_START_TEMP", 100.0) or 100.0)
    temp_pct = max(0.0, min(100.0, (snap.temp / t0) * 100.0))
    total_trials = max(0, int(snap.accepted) + int(snap.rejected))
    accept_rate = (snap.accepted / float(total_trials) * 100.0) if total_trials > 0 else 0.0
    delta_best = snap.best_score - snap.start_score
    gap = snap.best_score - snap.current_score
    return {
        "temp_pct": temp_pct,
        "accept_rate": accept_rate,
        "delta_best": delta_best,
        "gap": gap,
        "last_delta": last_delta,
    }


def draw_card_panel(
    surface: pygame.Surface,
    rect: pygame.Rect,
    mode: str,
    game,
    state: LocalSearchPanelState,
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
):
    """Render kartu Simulated Annealing [F3] memakai VStack murni (bar & sparkline terpisah)."""
    fmap = fonts or get_debug_fonts()
    sa = getattr(game, "sa", None)
    snap = getattr(sa, "snapshot", None) if sa is not None else None
    if snap is None:
        chip = ("IDLE", TEXT_SECONDARY, CHIP_NEUTRAL_BG, BORDER_SLATE)
        draw_card(surface, rect, "Local Search (SA)", hotkey="F3", status_chip=chip, fonts=fmap, accent_color=ACCENT_AMBER)
        return

    state.sync(snap)
    metrics = compute_sa_metrics(snap, state.last_delta)

    if snap.running:
        chip = ("RUNNING", ACCENT_AMBER, CHIP_AMBER_BG, ACCENT_AMBER)
    elif snap.finished:
        chip = ("FINISHED", ACCENT_GREEN, CHIP_GREEN_BG, ACCENT_GREEN)
    else:
        chip = ("IDLE [O]", TEXT_SECONDARY, CHIP_NEUTRAL_BG, BORDER_SLATE)

    stack = draw_card(surface, rect, "Local Search (SA)", hotkey="F3", status_chip=chip, fonts=fmap, accent_color=ACCENT_AMBER)

    if mode == "compact":
        draw_metric_row(
            surface,
            stack,
            f"Iter {snap.iteration} | T={snap.temp:.1f}",
            f"best={snap.best_score:.1f} ({metrics['delta_best']:+.1f})",
            ACCENT_GREEN if metrics["delta_best"] >= 0 else ACCENT_RED,
            TEXT_SECONDARY,
            fonts=fmap,
        )
        return

    delta_b = metrics["delta_best"]
    delta_col = ACCENT_GREEN if delta_b >= 0 else ACCENT_RED
    last_d = metrics["last_delta"]
    last_col = ACCENT_GREEN if last_d >= 0 else ACCENT_AMBER

    acc_lbl = f"{metrics['accept_rate']:.0f}% (T!)" if metrics["temp_pct"] >= 70.0 and metrics["accept_rate"] >= 95.0 else f"{metrics['accept_rate']:.1f}%"
    items = [
        ("Temp T", f"{snap.temp:.2f}", ACCENT_BLUE),
        ("Iterasi", str(snap.iteration), TEXT_PRIMARY),
        ("Accept %", acc_lbl, TEXT_PRIMARY),
        ("Current", f"{snap.current_score:.1f}", TEXT_PRIMARY),
        ("Best Score", f"{snap.best_score:.1f}", ACCENT_GREEN),
        ("Best Delta", f"{delta_b:+.1f}", delta_col),
    ]
    draw_metric_grid(surface, stack, items, cols=3, row_h=33, fonts=fmap)

    draw_metric_row(
        surface,
        stack,
        f"Start {snap.start_score:.0f} | A/R {snap.accepted}/{snap.rejected}",
        f"Gap {metrics['gap']:.1f} | Δlast {last_d:+.1f}",
        last_col,
        TEXT_SECONDARY,
        fonts=fmap,
        h=16,
    )

    # Bar Temperatur terpisah penuh di atas Sparkline
    t0 = float(getattr(config, "SA_START_TEMP", 100.0) or 100.0)
    draw_bar(
        surface,
        stack,
        "Suhu T | exp(dE/T)",
        snap.temp / t0,
        value_text=f"{metrics['temp_pct']:.1f}% ({snap.temp:.1f}/{t0:.0f})",
        fill_color=ACCENT_BLUE,
        fonts=fmap,
    )

    # Sparkline terpisah di bawah bar Temperatur
    curr_vals = [float(s) for _, s in snap.history] if snap.history else [snap.current_score]
    best_vals = state.best_history if len(state.best_history) == len(curr_vals) else None
    draw_sparkline(
        surface,
        stack,
        "Skor: Current (biru) vs Best (hijau)",
        curr_vals,
        best_vals=best_vals,
        color_curr=ACCENT_BLUE,
        color_best=ACCENT_GREEN,
        fonts=fmap,
        chart_h=44,
    )

