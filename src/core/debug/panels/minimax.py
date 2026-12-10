"""
src/core/debug/panels/minimax.py - Panel Debug Adversarial Search (Minimax + Alpha-Beta) [F4].

Fitur:
  - Saat Battle Mode (`LIVE`): menampilkan stats & tree nyata `game.battle_ai.last_stats`.
  - Saat Eksplorasi (`PREVIEW`): menjalankan pratinjau pada klon state hipotetis
    (throttled ~2 Hz + di-cache hash state) agar angka tidak 0.
  - Perbandingan efisiensi terhadap Pure Minimax (`cmp@min(depth,3)`) dijalankan
    time-sliced (budget ~1.3 ms per frame) agar framerate tidak turun.
  - Pohon keputusan grid (root -> d1 <= 5 -> d2 summary) dengan highlight Chosen & Pruned.
"""

import time
from typing import Any, Dict, List, Optional, Tuple

import pygame

import config
from ai.adversarial import BattleState, make_pure_minimax_stepper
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
    fit_text,
    get_debug_fonts,
    render_cached_text,
)
from core.debug.layout import CardRequest
from core.movement import _draw_dashed_line
from ui.theme import ACCENT_BLUE, ACCENT_GREEN, ACCENT_RED, BORDER_SLATE, CANVAS_BG, CARD_HEADER_BG, TEXT_PRIMARY, TEXT_SECONDARY


CARD_ID = "minimax"
_SHORT_ACT = {
    "ATTACK": "ATK",
    "HEAVY_ATTACK": "HEAVY",
    "DEFEND": "DEF",
    "HEAL": "HEAL",
    "POTION": "POT",
}


def _short_act(name: str) -> str:
    return _SHORT_ACT.get(str(name), str(name)[:6])


def _subtree_pruned(node) -> int:
    """Total cutoff alpha-beta pada seluruh subtree yang berakar di `node`."""
    if node is None:
        return 0
    total = int(getattr(node, "pruned", 0))
    for c in getattr(node, "children", ()):
        total += _subtree_pruned(c)
    return total


class MinimaxPanelState:
    """State cache, throttled preview, & time-sliced pure minimax comparator untuk [F4]."""

    def __init__(self):
        self._last_preview_t: float = -10.0
        self._preview_hash: Optional[tuple] = None
        self._pure_cache: Dict[tuple, Tuple[int, int, bool, int]] = {}  # (state_key, depth) -> (ab_n, pure_n, capped, cmp_d)
        self._stepper = None
        self._stepper_key: Optional[tuple] = None
        self.node_hover_rects: List[Tuple[pygame.Rect, str, List[Tuple[str, Tuple[int, int, int]]]]] = []
        self._card_cache_key: Optional[tuple] = None
        self._card_cache_surf: Optional[pygame.Surface] = None
        self._card_cache_hover: List[Tuple[pygame.Rect, str, List[Tuple[str, Tuple[int, int, int]]]]] = []

    @staticmethod
    def _ab_fmt(v: int) -> str:
        if v <= -100000:
            return "-inf"
        if v >= 100000:
            return "+inf"
        return str(v)

    @staticmethod
    def _build_explore_clone(game) -> Tuple[BattleState, str]:
        """Bangun klon state battle hipotetis Hero vs Boss (bukan goblin lemah yang langsung 1-shot)."""
        hero = getattr(game, "hero", None)
        hero_hp = int(getattr(hero, "hp", config.HERO_MAX_HP))
        hero_max = int(getattr(hero, "max_hp", config.HERO_MAX_HP))
        potions = 2
        ws = getattr(game, "world_state", None)
        if ws is not None and hasattr(ws, "inventory"):
            potions = int(ws.inventory.get_item_count("potion_red"))

        boss = getattr(game, "boss", None)
        boss_hp = int(getattr(boss, "hp", config.BOSS_MAX_HP) or config.BOSS_MAX_HP)
        boss_max = int(getattr(boss, "max_hp", config.BOSS_MAX_HP) or config.BOSS_MAX_HP)
        if boss_hp <= 0:
            boss_hp = config.BOSS_MAX_HP
        target_label = f"What-if Boss H{hero_hp}/{potions}P vs B{boss_hp}"

        st = BattleState(
            player_hp=max(1, hero_hp),
            player_max_hp=max(1, hero_max),
            boss_hp=max(1, boss_hp),
            boss_max_hp=max(1, boss_max),
            potion_count=max(0, potions),
            turn="boss",
            turn_number=1,
        )
        return st, target_label

    def ensure_data(self, game, now_t: Optional[float] = None):
        """Pastikan stats preview & perbandingan pure minimax tersedia tanpa lonjakan frame."""
        ai = getattr(game, "battle_ai", None)
        if ai is None:
            return None, None, [], "IDLE", "-"

        if now_t is None:
            now_t = time.perf_counter()

        is_battle = getattr(game, "state", "") == config.STATE_BATTLE
        if is_battle and getattr(game, "battle", None) is not None:
            bstate = game.battle.get("state")
            st = ai.last_stats
            tree = ai.last_tree
            children = ai.last_root_children
            if bstate is not None and st.nodes > 0 and hasattr(ai, "_state_key"):
                cmp_depth = max(1, min(int(st.depth or getattr(ai, "depth", 3)), 3))
                ckey = ("LIVE", ai._state_key(bstate, cmp_depth), cmp_depth)
                base_ab = st.nodes if int(st.depth or 3) <= 3 else None
                self._step_pure(ckey, bstate, cmp_depth, ai, fixed_ab_nodes=base_ab)
                if ckey in self._pure_cache:
                    ab_n, pure_n, capped, cd = self._pure_cache[ckey]
                    st.cmp_depth = cd
                    st.ab_cmp_nodes = ab_n
                    st.pure_nodes = pure_n
                    st.pure_capped = capped
                    st.efficiency_pct = (max(0.0, 1.0 - (ab_n / max(1, pure_n))) * 100.0)
            battle_lbl = f"Battle H{int(bstate.player_hp)}/{int(bstate.potion_count)}P vs B{int(bstate.boss_hp)}" if bstate else "Boss Battle"
            return st, tree, children, "LIVE", battle_lbl

        if not hasattr(ai, "_state_key") or not hasattr(ai, "weights"):
            return ai.last_stats, getattr(ai, "last_tree", None), getattr(ai, "last_root_children", []), "PREVIEW", "Simulasi"

        # Mode Eksplorasi: preview state hipotetis (throttled ~2Hz + cached hash)
        clone_st, target_lbl = self._build_explore_clone(game)
        cmp_depth = max(1, min(int(ai.depth), 3))
        hkey = (ai._state_key(clone_st, cmp_depth), target_lbl, cmp_depth)

        if self._preview_hash != hkey and (now_t - self._last_preview_t) >= 0.50:
            self._last_preview_t = now_t
            self._preview_hash = hkey
            from ai.adversarial import MinimaxBattleAI
            helper = MinimaxBattleAI(
                depth=cmp_depth,
                weights=list(ai.weights),
                move_prior_provider=getattr(ai, "move_prior_provider", None),
                use_tt=ai.use_tt,
                use_ordering=ai.use_ordering,
            )
            _, ptree, pstats = helper.choose_move(clone_st)
            pstats.source = "PREVIEW"
            pstats.cmp_depth = cmp_depth
            ai.preview_stats = pstats
            ai.preview_tree = ptree
            ai.preview_root_children = list(helper.last_root_children)
            ai.preview_target_label = target_lbl

        ckey = ("PREV", ai._state_key(clone_st, cmp_depth), cmp_depth)
        pstats = ai.preview_stats
        self._step_pure(ckey, clone_st, cmp_depth, ai, fixed_ab_nodes=pstats.nodes if pstats.nodes > 0 else None)
        if ckey in self._pure_cache:
            ab_n, pure_n, capped, cd = self._pure_cache[ckey]
            pstats.cmp_depth = cd
            pstats.ab_cmp_nodes = ab_n
            pstats.pure_nodes = pure_n
            pstats.pure_capped = capped
            pstats.efficiency_pct = max(0.0, 1.0 - (ab_n / max(1, pure_n))) * 100.0

        return pstats, ai.preview_tree, ai.preview_root_children, "PREVIEW", getattr(ai, "preview_target_label", target_lbl)

    def _step_pure(self, ckey: tuple, state: BattleState, cmp_depth: int, ai, fixed_ab_nodes: Optional[int] = None) -> None:
        if ckey in self._pure_cache:
            return
        if self._stepper is None or self._stepper_key != ckey:
            self._stepper_key = ckey
            self._stepper = make_pure_minimax_stepper(
                state,
                cmp_depth,
                max_nodes=20000,
                weights=list(ai.weights),
                use_ordering=ai.use_ordering,
            )
        try:
            next(self._stepper)
        except StopIteration as done:
            res = done.value
            if res is not None:
                ab_n, pure_n, capped, cd = res
                if fixed_ab_nodes is not None and fixed_ab_nodes > 0:
                    ab_n = int(fixed_ab_nodes)
                self._pure_cache[ckey] = (ab_n, pure_n, capped, cd)
            if len(self._pure_cache) > 64:
                self._pure_cache.clear()
            self._stepper = None


def build_request() -> CardRequest:
    return CardRequest(
        card_id=CARD_ID,
        full_h=316,
        compact_h=64,
        width=314,
        priority=3,
        prefer_side="right",
    )


def draw_world(surface: pygame.Surface, game, state: MinimaxPanelState) -> None:
    """Gambar label skor root aksi di atas kepala Boss saat eksplorasi (jika Boss hidup & terlihat)."""
    if getattr(game, "state", "") == config.STATE_BATTLE:
        return
    boss = getattr(game, "boss", None)
    ai = getattr(game, "battle_ai", None)
    if boss is None or not getattr(boss, "alive", False) or ai is None:
        return
    children = ai.last_root_children or getattr(ai, "preview_root_children", [])
    if not children:
        return
    camx, camy = getattr(game, "camera", (0, 0))
    bx = int(boss.px) - int(camx) + config.TILE_SIZE // 2
    by = int(boss.py) - int(camy) - 10
    if not (0 <= bx <= config.MAP_PIXEL_W and 0 <= by <= config.MAP_PIXEL_H):
        return
    fmap = get_debug_fonts()
    for i, item in enumerate(children[:3]):
        action, score = item[0], item[1]
        fg = ACCENT_GREEN if score >= 0 else ACCENT_RED
        bg = CHIP_GREEN_BG if score >= 0 else CHIP_RED_BG
        draw_chip(surface, (bx, by - 20 * (i + 1)), f"{action} {score:+d}", fg=fg, bg=bg, border=fg, font=fmap["badge"], right_align=False)


def _draw_tree_grid(
    surface: pygame.Surface,
    tree,
    chosen_action: str,
    area: pygame.Rect,
    state: MinimaxPanelState,
    fmap: Dict[str, pygame.font.Font],
) -> None:
    """Gambar pohon Minimax terstruktur (root -> d1 <= 5 -> d2 summary) bebas tumpang tindih."""
    state.node_hover_rects.clear()
    if tree is None or area.h < 56 or area.w < 120:
        return

    pygame.draw.rect(surface, CANVAS_BG, area, border_radius=5)
    pygame.draw.rect(surface, BORDER_SLATE, area, 1, border_radius=5)

    root_cx = area.centerx
    root_y = area.y + 6
    root_w = min(104, area.w - 16)
    root_rect = pygame.Rect(root_cx - root_w // 2, root_y, root_w, 20)
    pygame.draw.rect(surface, CHIP_BLUE_BG, root_rect, border_radius=4)
    pygame.draw.rect(surface, ACCENT_BLUE, root_rect, 1, border_radius=4)
    draw_text(
        surface,
        f"MAX v={tree.value:+d}",
        (root_rect.x + 6, root_rect.y + 3),
        ACCENT_BLUE,
        fmap["badge"],
        max_w=root_rect.w - 12,
    )
    state.node_hover_rects.append((
        root_rect,
        "Root (MAX - Boss)",
        [
            (f"value={tree.value:+d}  alpha={MinimaxPanelState._ab_fmt(tree.alpha)}  beta={MinimaxPanelState._ab_fmt(tree.beta)}", TEXT_PRIMARY),
            (f"chosen={chosen_action}  pruned_sub={tree.pruned}", ACCENT_BLUE),
        ],
    ))

    children = list(getattr(tree, "children", ()))
    if not children:
        return

    show_c = children[:5]
    overflow = len(children) - len(show_c)
    cols = len(show_c)
    gap = 4
    node_w = max(44, min(68, (area.w - 12 - gap * (cols - 1)) // cols))
    total_w = cols * node_w + (cols - 1) * gap
    start_x = area.x + (area.w - total_w) // 2
    d1_y = root_rect.bottom + 6
    d2_y = d1_y + 25

    for idx, child in enumerate(show_c):
        nx = start_x + idx * (node_w + gap)
        c_rect = pygame.Rect(nx, d1_y, node_w, 22)
        is_chosen = (child.label == chosen_action)

        # Garis dari root ke anak d1
        edge_col = ACCENT_BLUE if is_chosen else BORDER_SLATE
        edge_w = 2 if is_chosen else 1
        pygame.draw.line(surface, edge_col, (root_rect.centerx, root_rect.bottom), (c_rect.centerx, c_rect.y), edge_w)

        bg = CHIP_BLUE_BG if is_chosen else CARD_HEADER_BG
        bd = ACCENT_BLUE if is_chosen else BORDER_SLATE
        fg = ACCENT_BLUE if is_chosen else TEXT_PRIMARY
        pygame.draw.rect(surface, bg, c_rect, border_radius=4)
        pygame.draw.rect(surface, bd, c_rect, 2 if is_chosen else 1, border_radius=4)

        short_act = _short_act(child.label)
        lbl = f"{short_act}:{child.value:+d}"
        draw_text(surface, lbl, (c_rect.x + 3, c_rect.y + 4), fg, fmap["badge"], max_w=c_rect.w - 6)

        state.node_hover_rects.append((
            c_rect,
            f"d1: {_short_act(child.label)}",
            [
                (f"v={child.value:+d}  a={MinimaxPanelState._ab_fmt(child.alpha)}  b={MinimaxPanelState._ab_fmt(child.beta)}", TEXT_PRIMARY),
                (f"pruned={child.pruned}  children={len(child.children)}", ACCENT_AMBER if child.pruned else TEXT_SECONDARY),
            ],
        ))

        # Ringkasan d2 di bawah chip d1 (total pruned pada subtree child == st.pruned)
        if d2_y + 18 <= area.bottom - 3:
            sub_cnt = len(getattr(child, "children", ()))
            sub_pruned = _subtree_pruned(child)
            d2_rect = pygame.Rect(nx, d2_y, node_w, 18)
            if sub_pruned > 0:
                _draw_dashed_line(surface, TEXT_SECONDARY, (c_rect.centerx, c_rect.bottom), (d2_rect.centerx, d2_rect.y), dash_len=3, gap_len=3, width=1)
                pygame.draw.rect(surface, CHIP_NEUTRAL_BG, d2_rect, border_radius=3)
                pygame.draw.rect(surface, (148, 163, 184), d2_rect, 1, border_radius=3)
                draw_text(surface, f"x{sub_pruned} prn", (d2_rect.x + 3, d2_rect.y + 2), TEXT_SECONDARY, fmap["badge"], max_w=d2_rect.w - 6)
            else:
                pygame.draw.line(surface, BORDER_SLATE, (c_rect.centerx, c_rect.bottom), (d2_rect.centerx, d2_rect.y), 1)
                pygame.draw.rect(surface, CHIP_NEUTRAL_BG, d2_rect, border_radius=3)
                pygame.draw.rect(surface, BORDER_SLATE, d2_rect, 1, border_radius=3)
                draw_text(surface, f"{sub_cnt} node", (d2_rect.x + 4, d2_rect.y + 2), TEXT_SECONDARY, fmap["badge"], max_w=d2_rect.w - 6)

    if overflow > 0 and area.w > 40:
        draw_text(surface, f"+{overflow}", (area.right - 26, d1_y + 3), TEXT_SECONDARY, fmap["badge"], max_w=24)


def draw_card_panel(
    surface: pygame.Surface,
    rect: pygame.Rect,
    mode: str,
    game,
    state: MinimaxPanelState,
    mouse_pos: Optional[Tuple[int, int]] = None,
    fonts: Optional[Dict[str, pygame.font.Font]] = None,
) -> Optional[Tuple[Tuple[int, int], str, List[Tuple[str, Tuple[int, int, int]]]]]:
    """Render kartu Minimax + Alpha-Beta [F4] baik saat LIVE Battle maupun PREVIEW Eksplorasi."""
    fmap = fonts or get_debug_fonts()
    st, tree, children, src_lbl, target_lbl = state.ensure_data(game)

    if st is None or src_lbl == "IDLE":
        chip = ("IDLE", TEXT_SECONDARY, CHIP_NEUTRAL_BG, BORDER_SLATE)
        stack = draw_card(surface, rect, "Minimax + Alpha-Beta", hotkey="F4", status_chip=chip, fonts=fmap, accent_color=(79, 70, 229))
        draw_metric_row(surface, stack, "Status", "Menunggu inisialisasi BattleAI", TEXT_SECONDARY, fonts=fmap)
        return None

    pure_nodes = int(getattr(st, "pure_nodes", 0))
    pure_capped = bool(getattr(st, "pure_capped", False))
    eff_pct = float(getattr(st, "efficiency_pct", 0.0))
    cmp_d = int(getattr(st, "cmp_depth", 0))
    elapsed_ms = float(getattr(st, "elapsed_ms", 0.0))
    best_action = str(getattr(st, "best_action", "-"))
    ab_cmp_nodes = int(getattr(st, "ab_cmp_nodes", 0))

    cache_key = (
        rect.w,
        rect.h,
        mode,
        src_lbl,
        target_lbl,
        int(st.depth),
        int(st.nodes),
        int(st.pruned),
        best_action,
        int(st.best_value),
        pure_nodes,
        pure_capped,
        ab_cmp_nodes,
        round(elapsed_ms, 2),
        len(children) if children else 0,
    )
    if state._card_cache_key != cache_key or state._card_cache_surf is None:
        card_surf = pygame.Surface((rect.w, rect.h), pygame.SRCALPHA)
        lrect = pygame.Rect(0, 0, rect.w, rect.h)
        if src_lbl == "LIVE":
            chip = ("LIVE", ACCENT_GREEN, CHIP_GREEN_BG, ACCENT_GREEN)
        else:
            chip = ("PREVIEW", ACCENT_BLUE, CHIP_BLUE_BG, ACCENT_BLUE)

        stack = draw_card(card_surf, lrect, "Minimax + Alpha-Beta", hotkey="F4", status_chip=chip, fonts=fmap, accent_color=(79, 70, 229))

        pure_computed = pure_nodes > 0
        pure_txt = (f">={pure_nodes}" if pure_capped else str(pure_nodes)) if pure_computed else "..."
        eff_txt = (f">={eff_pct:.1f}%" if pure_capped else f"{eff_pct:.1f}%") if pure_computed else "COMP..."

        short_best = _short_act(best_action)
        if mode == "compact":
            draw_metric_row(
                card_surf,
                stack,
                f"Best: {short_best} ({st.best_value:+d})",
                f"AB={st.nodes} Pure={pure_txt} ({eff_txt})",
                ACCENT_BLUE,
                TEXT_SECONDARY,
                fonts=fmap,
            )
            state._card_cache_hover = []
        else:
            cmp_note = f"cmp@{cmp_d}" if cmp_d and cmp_d < st.depth else f"d={st.depth}"
            draw_metric_row(
                card_surf,
                stack,
                target_lbl,
                f"{short_best} ({st.best_value:+d}) | {cmp_note}",
                ACCENT_BLUE,
                TEXT_SECONDARY,
                fonts=fmap,
                h=16,
            )
            draw_text(
                card_surf,
                "Heuristik: Selisih HP% + Ancaman | Prior",
                (stack.x, stack.y),
                TEXT_SECONDARY,
                fmap["badge"],
                max_w=stack.w,
            )
            stack.space(14)

            items = [
                ("Depth", str(st.depth), TEXT_PRIMARY),
                ("Nodes (AB)", str(st.nodes), ACCENT_BLUE),
                ("Pruned", str(st.pruned), ACCENT_AMBER),
                (f"Pure ({cmp_note})", pure_txt, TEXT_SECONDARY),
                ("Efisiensi", eff_txt, ACCENT_GREEN if pure_computed else TEXT_SECONDARY),
                ("Time", f"{elapsed_ms:.2f} ms", TEXT_PRIMARY),
            ]
            draw_metric_grid(card_surf, stack, items, cols=3, row_h=33, fonts=fmap)

            # Band perbandingan AB vs Pure nodes + range alpha/beta (teks kontras tinggi + bar tipis di bawah)
            ab_ref = ab_cmp_nodes if ab_cmp_nodes > 0 else st.nodes
            if pure_computed and pure_nodes > 0 and stack.remaining_h() >= 26:
                band = stack.take(24, gap=4)
                ab_frac = min(1.0, ab_ref / float(max(1, pure_nodes)))
                pygame.draw.rect(card_surf, CARD_HEADER_BG, band, border_radius=4)
                pygame.draw.rect(card_surf, BORDER_SLATE, band, 1, border_radius=4)
                draw_text(
                    card_surf,
                    f"AB {ab_ref} vs Pure {pure_txt} | a={MinimaxPanelState._ab_fmt(st.alpha)} b={MinimaxPanelState._ab_fmt(st.beta)}",
                    (band.x + 6, band.y + 1),
                    TEXT_PRIMARY,
                    fmap["badge"],
                    max_w=band.w - 12,
                )
                bar_sub = pygame.Rect(band.x + 6, band.bottom - 6, band.w - 12, 4)
                pygame.draw.rect(card_surf, (203, 213, 225), bar_sub, border_radius=2)
                pygame.draw.rect(card_surf, ACCENT_BLUE, (bar_sub.x, bar_sub.y, max(4, int(bar_sub.w * ab_frac)), bar_sub.h), border_radius=2)

            # Daftar kandidat skor root: prioritaskan aksi terpilih (> chosen) lalu sisanya tanpa window terbalik
            if children and stack.remaining_h() >= 48:
                ordered = [c for c in children if c[0] == best_action] + [c for c in children if c[0] != best_action]
                for item in ordered[:3]:
                    if stack.remaining_h() < 86:
                        break
                    act, sc = item[0], item[1]
                    a = item[2] if len(item) > 3 else st.alpha
                    is_best = (act == best_action)
                    col = ACCENT_BLUE if is_best else (ACCENT_GREEN if sc >= 0 else ACCENT_RED)
                    mark = ">" if is_best else " "
                    if is_best:
                        rhs = f"v={sc:+d} (chosen)"
                    elif a > -100000 and sc <= a:
                        rhs = f"v={sc:+d} (a_in={MinimaxPanelState._ab_fmt(a)}) fail"
                    else:
                        rhs = f"v={sc:+d} (a_in={MinimaxPanelState._ab_fmt(a)})"
                    draw_metric_row(
                        card_surf,
                        stack,
                        f"{mark} {_short_act(act)}",
                        rhs,
                        col,
                        TEXT_PRIMARY if is_best else TEXT_SECONDARY,
                        fonts=fmap,
                        h=15,
                    )

            # Area Pohon Keputusan Grid
            rem_h = stack.remaining_h()
            if tree is not None and rem_h >= 60:
                tree_rect = stack.take(rem_h, gap=0)
                _draw_tree_grid(card_surf, tree, best_action, tree_rect, state, fmap)
            state._card_cache_hover = [
                (nr.copy(), tt, tl) for nr, tt, tl in state.node_hover_rects
            ]

        state._card_cache_key = cache_key
        state._card_cache_surf = card_surf

    surface.blit(state._card_cache_surf, rect.topleft)
    state.node_hover_rects = [
        (nr.move(rect.x, rect.y), tt, tl) for nr, tt, tl in state._card_cache_hover
    ]

    # Cek hover node tree
    if mouse_pos is not None:
        for nr, t_title, t_lines in state.node_hover_rects:
            if nr.collidepoint(mouse_pos):
                return (mouse_pos, t_title, t_lines)
    return None

