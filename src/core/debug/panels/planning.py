"""
src/core/debug/panels/planning.py - Panel Debug STRIPS Automated Planning [Shift+F5].
"""

from typing import Dict, Optional

import pygame

from core.debug.cards import (
    ACCENT_AMBER,
    CHIP_AMBER_BG,
    CHIP_GREEN_BG,
    CHIP_RED_BG,
    draw_card,
    draw_metric_row,
    draw_text,
    get_debug_fonts,
)
from core.debug.layout import CardRequest
from ui.theme import ACCENT_GREEN, ACCENT_RED, TEXT_PRIMARY, TEXT_SECONDARY


CARD_ID = "plan"


def build_request(step_count: int = 4, has_fail: bool = False) -> CardRequest:
    h = 64 + 17 * max(1, min(6, step_count)) + (18 if has_fail else 0)
    return CardRequest(
        card_id=CARD_ID,
        full_h=min(220, h),
        compact_h=62,
        width=312,
        priority=4,
        prefer_side="left",
    )


def draw_card_panel(
    surface: pygame.Surface,
    rect: pygame.Rect,
    mode: str,
    game,
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
):
    fmap = fonts or get_debug_fonts()
    monitor = getattr(game, "plan_monitor", None)
    if monitor is None:
        return
    steps = monitor.step_states()
    if monitor.status == "OK":
        chip = ("OK", ACCENT_GREEN, CHIP_GREEN_BG, ACCENT_GREEN)
    elif monitor.status in ("PLAN FAILURE", "NO PLAN"):
        chip = (monitor.status, ACCENT_RED, CHIP_RED_BG, ACCENT_RED)
    else:
        chip = (monitor.status, ACCENT_AMBER, CHIP_AMBER_BG, ACCENT_AMBER)

    stack = draw_card(surface, rect, "Boss Plan Monitor", hotkey="Shift+F5", status_chip=chip, fonts=fmap, accent_color=(15, 118, 110))

    if mode == "compact":
        done_n = sum(1 for st, _ in steps if st == "DONE")
        draw_metric_row(
            surface,
            stack,
            f"Boss Goals {done_n}/{len(steps)}",
            f"Re-plan: {monitor.replan_count}",
            TEXT_PRIMARY,
            TEXT_SECONDARY,
            fonts=fmap,
        )
        return

    draw_metric_row(
        surface,
        stack,
        "STRIPS + h_FF (Relaxed)",
        f"{monitor.status} | Re-plan: {monitor.replan_count}",
        ACCENT_GREEN if monitor.status == "OK" else ACCENT_AMBER,
        TEXT_SECONDARY,
        fonts=fmap,
        h=16,
    )

    for i, (st, action) in enumerate(steps):
        if stack.remaining_h() < 16:
            break
        col = {"DONE": ACCENT_GREEN, "ACTIVE": ACCENT_AMBER, "PENDING": TEXT_SECONDARY}.get(st, TEXT_SECONDARY)
        mark = {"DONE": "[x]", "ACTIVE": "[>]", "PENDING": "[ ]"}.get(st, "[ ]")
        draw_text(
            surface,
            f"{i + 1}. {mark} {action.name:<12} - {action.description}",
            (stack.x, stack.y),
            col,
            fmap["mono"],
            max_w=stack.w,
        )
        stack.space(16)

    if monitor.last_failure != "-" and stack.remaining_h() >= 16:
        draw_text(surface, f"! {monitor.last_failure}", (stack.x, stack.y), ACCENT_AMBER, fmap["badge"], max_w=stack.w)

