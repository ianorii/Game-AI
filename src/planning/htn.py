"""
htn.py - Hierarchical Task Network (HTN) Planner untuk NPC Desa Sunnyside (Sub-fase 2C)

Implementasi SHOP-style Total-Order Forward Decomposition dengan Backtracking:
  1. Parsing domain tugas majemuk (compound tasks), metode alternatif, dan operator primitif.
  2. Dekomposisi tugas tingkat tinggi dengan >= 2 metode alternatif per task.
  3. Pohon dekomposisi hierarkis (HTNDecompositionNode) untuk visualisasi panel F8.
  4. Monitoring kondisi dunia dinamis & replanning otonom (misal: hero memanen petak yang dituju).
  5. Pengendali rutinitas NPC (Petani & Penggiling) dengan perencana HTN
     dan status expression icon (working, confused, chat, rest).
"""

from collections import OrderedDict
from dataclasses import dataclass, field
from typing import List, Dict, Set, Tuple, Optional, Any, Callable
import logging
import time
import math
import re
import pygame


logger = logging.getLogger(__name__)

import config
from world_state import WorldState
from planning.distance_matrix import DistanceMatrix


# ==============================================================================
# DATA STRUKTUR SIMBOLIK HTN
# ==============================================================================

@dataclass(frozen=True)
class HTNTask:
    """Tugas dalam jaringan HTN: bisa primitif (diawali '!') atau majemuk."""
    name: str
    args: Tuple[str, ...] = ()

    @property
    def is_primitive(self) -> bool:
        return self.name.startswith("!")

    def __str__(self) -> str:
        if self.args:
            return f"({self.name} {' '.join(self.args)})"
        return f"({self.name})"


@dataclass
class HTNOperator:
    """Operator primitif yang langsung mengubah fakta dunia."""
    name: str
    params: Tuple[str, ...]
    preconditions: List[Tuple[str, ...]]
    add_effects: List[Tuple[str, ...]]
    del_effects: List[Tuple[str, ...]]
    duration: float = 1.0


@dataclass
class HTNMethod:
    """Metode pemecahan tugas majemuk menjadi rangkaian subtask."""
    task_name: str
    method_name: str
    params: Tuple[str, ...]
    preconditions: List[Tuple[str, ...]]
    subtasks: List[HTNTask]


@dataclass
class HTNDecompositionNode:
    """Simpul pohon dekomposisi hierarki tugas aktif (untuk panel UI F8)."""
    task: HTNTask
    chosen_method: Optional[str] = None
    precondition_reason: str = ""
    status: str = "PENDING"  # "PENDING", "EXECUTING", "COMPLETED", "FAILED"
    children: List["HTNDecompositionNode"] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task": str(self.task),
            "method": self.chosen_method,
            "reason": self.precondition_reason,
            "status": self.status,
            "children": [c.to_dict() for c in self.children]
        }


# ==============================================================================
# SHOP-STYLE HTN FORWARD DECOMPOSITION ENGINE
# ==============================================================================

class HTNDomain:
    """Domain HTN yang menampung operator dan metode."""
    def __init__(self, name: str = "sunnyside_npc"):
        self.name = name
        self.operators: Dict[str, HTNOperator] = {}
        self.methods: Dict[str, List[HTNMethod]] = {}

    def add_operator(self, op: HTNOperator):
        self.operators[op.name] = op

    def add_method(self, method: HTNMethod):
        self.methods.setdefault(method.task_name, []).append(method)


def match_facts(pattern: Tuple[str, ...], facts: Set[Tuple[str, ...]],
                binding: Dict[str, str]) -> List[Dict[str, str]]:
    """Mencari seluruh unifikasi yang memenuhi fakta pattern dengan binding saat ini."""
    pred_name = pattern[0]
    arg_patterns = pattern[1:]

    results: List[Dict[str, str]] = []
    for f in facts:
        if f[0] != pred_name or len(f) - 1 != len(arg_patterns):
            continue
        new_bind = dict(binding)
        match = True
        for p_arg, f_val in zip(arg_patterns, f[1:]):
            if p_arg.startswith("?"):
                if p_arg in new_bind:
                    if new_bind[p_arg] != f_val:
                        match = False
                        break
                else:
                    new_bind[p_arg] = f_val
            else:
                if p_arg != f_val:
                    match = False
                    break
        if match:
            results.append(new_bind)
    return results


def satisfy_preconditions(preconditions: List[Tuple[str, ...]], facts: Set[Tuple[str, ...]],
                          binding: Dict[str, str]) -> List[Dict[str, str]]:
    """Memeriksa konjungsi prasyarat dan mengembalikan seluruh binding yang sah."""
    if not preconditions:
        return [binding]

    current_bindings = [binding]
    for pre in preconditions:
        next_bindings = []
        for b in current_bindings:
            matches = match_facts(pre, facts, b)
            next_bindings.extend(matches)
        current_bindings = next_bindings
        if not current_bindings:
            return []

    return current_bindings


def ground_task(task: HTNTask, binding: Dict[str, str]) -> HTNTask:
    """Mengganti variabel parameter tugas dengan nilai konkret dari binding."""
    ground_args = tuple(binding.get(a, a) for a in task.args)
    return HTNTask(name=task.name, args=ground_args)


class SHOPPlanner:
    """
    SHOP-Style Total-Order Forward Decomposition Planner.
    Mendekomposisi agenda tugas secara maju dengan pelacakan pohon dan rekursi sederhana.
    """

    def __init__(self, domain: HTNDomain, distance_matrix: Optional[DistanceMatrix] = None):
        self.domain = domain
        self.distance_matrix = distance_matrix or DistanceMatrix()

    def plan(self, initial_facts: Set[Tuple[str, ...]], tasks: List[HTNTask],
             initial_binding: Optional[Dict[str, str]] = None) -> Tuple[bool, List[HTNTask], List[HTNDecompositionNode]]:
        """
        Menghasilkan rangkaian operator primitif dan pohon dekomposisi dari agenda tugas.
        """
        facts = set(initial_facts)
        binding = dict(initial_binding or {})
        plan_ops: List[HTNTask] = []
        root_nodes: List[HTNDecompositionNode] = []

        success, final_plan, tree = self._seek_plan(facts, tasks, binding, depth=0)
        if success:
            return True, final_plan, tree
        return False, [], []

    def _seek_plan(self, facts: Set[Tuple[str, ...]], task_agenda: List[HTNTask],
                   binding: Dict[str, str], depth: int) -> Tuple[bool, List[HTNTask], List[HTNDecompositionNode]]:
        if depth > 50:
            return False, [], []  # Pencegahan rekursi tak hingga

        if not task_agenda:
            return True, [], []

        task = task_agenda[0]
        ground_t = ground_task(task, binding)
        remaining_tasks = task_agenda[1:]

        # 1. Kasus Tugas Primitif (Operator)
        if ground_t.is_primitive:
            op_def = self.domain.operators.get(ground_t.name)
            if op_def is None:
                return False, [], []

            # Periksa prasyarat operator
            bound_preconds = []
            param_map = dict(zip(op_def.params, ground_t.args))
            for pre in op_def.preconditions:
                bound_p = tuple(param_map.get(a, a) for a in pre)
                bound_preconds.append(bound_p)

            valid_binds = satisfy_preconditions(bound_preconds, facts, {})
            if not valid_binds:
                return False, [], []  # Prasyarat primitif gagal, backtrack!

            # Terapkan add & del effects pada state simulasi maju
            next_facts = set(facts)
            for d in op_def.del_effects:
                del_fact = tuple(param_map.get(a, a) for a in d)
                next_facts.discard(del_fact)
            for a in op_def.add_effects:
                add_fact = tuple(param_map.get(a, a) for a in a)
                next_facts.add(add_fact)

            node = HTNDecompositionNode(task=ground_t, chosen_method="primitive_operator",
                                       precondition_reason="Prasyarat primitif terpenuhi", status="COMPLETED")

            ok, downstream_plan, downstream_nodes = self._seek_plan(next_facts, remaining_tasks, binding, depth + 1)
            if ok:
                return True, [ground_t] + downstream_plan, [node] + downstream_nodes
            return False, [], []

        # 2. Kasus Tugas Majemuk (Compound Task)
        methods = self.domain.methods.get(ground_t.name, [])
        for m in methods:
            # Petakan argumen tugas ke parameter metode
            m_bind = dict(binding)
            for p_name, t_val in zip(m.params, ground_t.args):
                m_bind[p_name] = t_val

            # Dapatkan binding yang memenuhi prasyarat metode
            valid_binds = satisfy_preconditions(m.preconditions, facts, m_bind)
            for bind_candidate in valid_binds:
                # Siapkan subtasks dengan grounding
                subtasks_to_add = [ground_task(st, bind_candidate) for st in m.subtasks]
                new_agenda = subtasks_to_add + remaining_tasks

                reason_desc = f"Memilih '{m.method_name}' karena prasyarat {m.preconditions} terpenuhi di state."
                node = HTNDecompositionNode(task=ground_t, chosen_method=m.method_name,
                                           precondition_reason=reason_desc, status="COMPLETED")

                ok, sub_plan, sub_nodes = self._seek_plan(facts, new_agenda, bind_candidate, depth + 1)
                if ok:
                    # Ambil sub_nodes yang dihasilkan oleh subtasks_to_add sebagai anak
                    num_children = len(subtasks_to_add)
                    node.children = sub_nodes[:num_children]
                    remaining_nodes = sub_nodes[num_children:]
                    return True, sub_plan, [node] + remaining_nodes

        return False, [], []


# ==============================================================================
# WORLD CLOCK & NPC AGENT RUNTIME
# ==============================================================================

class WorldClock:
    """Pelacak waktu simulasi (tanpa siklus waktu)."""
    def __init__(self, *args, **kwargs):
        self.time_seconds: float = 0.0

    @property
    def elapsed(self) -> float:
        return self.time_seconds

    @elapsed.setter
    def elapsed(self, val: float):
        self.time_seconds = float(val)

    def update(self, dt: float):
        self.time_seconds += dt

    @property
    def is_daytime(self) -> bool:
        return True

    @property
    def phase(self) -> str:
        return "AKTIF"

    @property
    def time_string(self) -> str:
        return f"{self.time_seconds:.1f}s"


class ExpressionIcon:
    IDLE = "idle"
    WORKING = "working"
    CONFUSED = "confused"
    CHAT = "chat"
    REST = "rest"
    ALERTED = "alerted"
    STRESS = "stress"
    LOVE = "love"
    ATTACK = "attack"


_SPEECH_9SLICE_CACHE: Optional[Dict[str, Any]] = None


def _get_9slice_tiles():
    """Memuat 9-slice tile kotak putih Sunnyside sekali (di-cache untuk 60 FPS)."""
    global _SPEECH_9SLICE_CACHE
    if _SPEECH_9SLICE_CACHE is not None:
        return _SPEECH_9SLICE_CACHE
    try:
        from asset_catalog import get_asset_catalog
        cat = get_asset_catalog()
        keys = ["tl", "tc", "tr", "lc", "c", "rc", "bl", "bc", "br"]
        tiles = {}
        for k in keys:
            surf = cat.get_image(f"UI/9slice_box_white/w_box_9slice_{k}.png")
            if surf is None:
                _SPEECH_9SLICE_CACHE = {}
                return _SPEECH_9SLICE_CACHE
            tiles[k] = surf
        _SPEECH_9SLICE_CACHE = tiles
    except Exception:
        _SPEECH_9SLICE_CACHE = {}
    return _SPEECH_9SLICE_CACHE


_BUBBLE_FONT_CACHE: Optional[Any] = None
_BUBBLE_SURFACE_CACHE_MAX: int = 64
_BUBBLE_SURFACE_CACHE: "OrderedDict[Tuple[str, Tuple[Any, ...], int], Any]" = OrderedDict()
_NPC_NAME_FONT_CACHE: Optional[Any] = None
_NPC_NAME_SURF_CACHE: Dict[Tuple[str, Tuple[int, int, int]], Any] = {}
_NPC_SHADOW_SURF_CACHE: Optional[Any] = None


def _bubble_font_key(font_obj: Any) -> Tuple[Any, ...]:
    """Kunci font stabil untuk cache balon (tanpa id(font) yang rawan alamat ulang)."""
    return (
        getattr(font_obj, "name", None),
        font_obj.get_height() if hasattr(font_obj, "get_height") else 0,
        font_obj.get_ascent() if hasattr(font_obj, "get_ascent") else 0,
        font_obj.get_linesize() if hasattr(font_obj, "get_linesize") else 0,
        bool(font_obj.get_bold()) if hasattr(font_obj, "get_bold") else False,
        bool(font_obj.get_italic()) if hasattr(font_obj, "get_italic") else False,
        font_obj.size("Mg")[0] if hasattr(font_obj, "size") else 0,
    )


def _get_npc_name_surf(name: str, color: Tuple[int, int, int]) -> Any:
    """Mengambil surface label nama & shadow NPC yang sudah di-cache."""
    global _NPC_NAME_FONT_CACHE
    import pygame
    if _NPC_NAME_FONT_CACHE is None:
        _NPC_NAME_FONT_CACHE = pygame.font.Font(None, 14)
    key = (str(name), color)
    surf = _NPC_NAME_SURF_CACHE.get(key)
    if surf is None:
        surf = _NPC_NAME_FONT_CACHE.render(str(name), True, color)
        _NPC_NAME_SURF_CACHE[key] = surf
    return surf


def _get_npc_shadow_surf() -> Any:
    global _NPC_SHADOW_SURF_CACHE
    import pygame
    if _NPC_SHADOW_SURF_CACHE is None:
        s = pygame.Surface((28, 12), pygame.SRCALPHA)
        pygame.draw.ellipse(s, (0, 0, 0, 90), (0, 0, 28, 12))
        _NPC_SHADOW_SURF_CACHE = s
    return _NPC_SHADOW_SURF_CACHE


def _get_bubble_font() -> Any:
    """Memuat font balon ucapan 12 px logis (cached) dari aset font tema repo agar portabel."""
    global _BUBBLE_FONT_CACHE
    if _BUBBLE_FONT_CACHE is None:
        try:
            from ui.theme import get_theme_fonts
            _BUBBLE_FONT_CACHE = get_theme_fonts()["label_bold"]
        except Exception:
            import logging
            import os
            import pygame
            repo_font = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..", "..", "assets", "fonts", "NotoSans-Bold.ttf")
            )
            for p in (
                repo_font,
                "/usr/share/fonts/noto/NotoSans-Bold.ttf",
                "/usr/share/fonts/TTF/JetBrainsMonoNerdFont-SemiBold.ttf",
                "/usr/share/fonts/liberation/LiberationSans-Bold.ttf",
            ):
                if os.path.exists(p):
                    _BUBBLE_FONT_CACHE = pygame.font.Font(p, 12)
                    break
            if _BUBBLE_FONT_CACHE is None:
                logging.getLogger(__name__).warning("Bubble font fallback ke pygame default (size=18).")
                _BUBBLE_FONT_CACHE = pygame.font.Font(None, 18)
    return _BUBBLE_FONT_CACHE


def draw_speech_bubble(screen: Any, text: str, anchor_x: int, anchor_y: int,
                       font: Optional[Any] = None, max_width: int = 208,
                       max_right: Optional[int] = None,
                       avoid_rects: Optional[List[Any]] = None,
                       rect_only: bool = False) -> Optional[Any]:
    """Menggambar balon percakapan ringkas (maks. 2 baris) di atas kepala NPC memakai 9-slice Sunnyside (surface cached)."""
    import pygame
    if not text or screen is None:
        return None
    f = font or _get_bubble_font()

    sw, sh = screen.get_size()
    right_edge = (sw - 4) if max_right is None else min(sw - 4, int(max_right))
    eff_max_width = max(60, min(max_width, max(60, right_edge - 4)))

    cache_key = (str(text), _bubble_font_key(f), eff_max_width)
    surf = _BUBBLE_SURFACE_CACHE.get(cache_key)
    if surf is not None:
        _BUBBLE_SURFACE_CACHE.move_to_end(cache_key)
    else:
        # Bungkus teks maksimal 2 baris agar muat dalam eff_max_width
        words = str(text).strip().split()
        lines: List[str] = []
        curr: List[str] = []
        for w in words:
            cand = " ".join(curr + [w])
            if f.size(cand)[0] <= eff_max_width - 16 or not curr:
                curr.append(w)
            else:
                lines.append(" ".join(curr))
                curr = [w]
                if len(lines) >= 2:
                    break
        if curr and len(lines) < 2:
            lines.append(" ".join(curr))
        elif curr and len(lines) == 2:
            second = lines[1]
            while second and f.size(second + "...")[0] > eff_max_width - 16:
                second = second[:-1]
            lines[1] = second + "..."

        for idx_ln, ln in enumerate(lines):
            if f.size(ln)[0] > eff_max_width - 16:
                trimmed = ln
                while trimmed and f.size(trimmed + "...")[0] > eff_max_width - 16:
                    trimmed = trimmed[:-1]
                lines[idx_ln] = (trimmed + "...") if trimmed else ln[:4]

        if not lines:
            return None

        text_w = max(f.size(ln)[0] for ln in lines)
        line_h = f.get_height()
        box_w = max(44, min(eff_max_width, text_w + 18))
        box_h = max(24, len(lines) * (line_h + 1) + 12)

        surf = pygame.Surface((box_w, box_h), pygame.SRCALPHA)
        tiles = _get_9slice_tiles()
        if tiles:
            corner_w = tiles["tl"].get_width()
            corner_h = tiles["tl"].get_height()
            inner_w = max(1, box_w - corner_w * 2)
            inner_h = max(1, box_h - corner_h * 2)
            surf.blit(tiles["tl"], (0, 0))
            surf.blit(pygame.transform.scale(tiles["tc"], (inner_w, corner_h)), (corner_w, 0))
            surf.blit(tiles["tr"], (corner_w + inner_w, 0))
            surf.blit(pygame.transform.scale(tiles["lc"], (corner_w, inner_h)), (0, corner_h))
            surf.blit(pygame.transform.scale(tiles["c"], (inner_w, inner_h)), (corner_w, corner_h))
            surf.blit(pygame.transform.scale(tiles["rc"], (corner_w, inner_h)), (corner_w + inner_w, corner_h))
            surf.blit(tiles["bl"], (0, corner_h + inner_h))
            surf.blit(pygame.transform.scale(tiles["bc"], (inner_w, corner_h)), (corner_w, corner_h + inner_h))
            surf.blit(tiles["br"], (corner_w + inner_w, corner_h + inner_h))
        else:
            bg_rect = pygame.Rect(0, 0, box_w, box_h)
            pygame.draw.rect(surf, (250, 250, 245), bg_rect, border_radius=6)
            pygame.draw.rect(surf, (55, 65, 81), bg_rect, 1, border_radius=6)

        ty = 6
        for ln in lines:
            ts = f.render(ln, True, (24, 32, 48))
            surf.blit(ts, ((box_w - ts.get_width()) // 2, ty))
            ty += line_h + 1

        while len(_BUBBLE_SURFACE_CACHE) >= _BUBBLE_SURFACE_CACHE_MAX:
            _BUBBLE_SURFACE_CACHE.popitem(last=False)
        _BUBBLE_SURFACE_CACHE[cache_key] = surf

    box_w, box_h = surf.get_size()
    bx = int(anchor_x - box_w // 2)
    by = int(anchor_y - box_h)
    bx = max(4, min(right_edge - box_w, bx))
    by = max(4, min(sh - box_h - 4, by))
    cand = pygame.Rect(bx, by, box_w, box_h)
    if avoid_rects:
        for _ in range(8):
            hits = [r for r in avoid_rects if cand.colliderect(r)]
            if not hits:
                break
            next_y = min(r.y - box_h - 4 for r in hits)
            if next_y < 4:
                shifted_left = max(4, min(r.x - box_w - 4 for r in hits))
                if shifted_left != cand.x and shifted_left + box_w <= right_edge:
                    cand.x = shifted_left
                cand.y = 4
                break
            cand.y = next_y
    if not rect_only:
        screen.blit(surf, cand.topleft)
    return cand


def compute_npc_speech_layout(
    npcs: List[Any],
    screen: Any,
    render_cam: Tuple[int, int],
    max_right: Optional[int] = None,
) -> Dict[int, Any]:
    """Hitung rect balon NPC tersusun (tanpa tumpang tindih, ter-clamp kiri `max_right`)."""
    cam_x, cam_y = render_cam
    placed: List[Any] = []
    layout: Dict[int, Any] = {}
    ordered = sorted(npcs or (), key=lambda o: getattr(o, "py", 0), reverse=True)
    for npc in ordered:
        text = getattr(npc, "speech_text", None)
        if not text:
            continue
        draw_x = int(npc.px - cam_x - 24)
        draw_y = int(npc.py - cam_y - 42)
        rect = draw_speech_bubble(
            screen,
            text,
            draw_x + 24,
            draw_y - 24,
            max_right=max_right,
            avoid_rects=placed,
            rect_only=True,
        )
        if rect is not None:
            layout[id(npc)] = rect
            placed.append(rect)
    return layout


def draw_npc_speech_layout(
    npcs: List[Any],
    screen: Any,
    render_cam: Tuple[int, int],
    max_right: Optional[int] = None,
) -> Dict[int, Any]:
    """Gambar seluruh balon ucapan NPC dengan tumpukan vertikal anti-tumpang-tindih."""
    cam_x, cam_y = render_cam
    placed: List[Any] = []
    layout: Dict[int, Any] = {}
    ordered = sorted(npcs or (), key=lambda o: getattr(o, "py", 0), reverse=True)
    for npc in ordered:
        text = getattr(npc, "speech_text", None)
        if not text:
            continue
        draw_x = int(npc.px - cam_x - 24)
        draw_y = int(npc.py - cam_y - 42)
        rect = draw_speech_bubble(
            screen,
            text,
            draw_x + 24,
            draw_y - 24,
            max_right=max_right,
            avoid_rects=placed,
            rect_only=False,
        )
        if rect is not None:
            layout[id(npc)] = rect
            placed.append(rect)
    return layout


def _draw_npc_sprite_and_overlays(
    npc: Any,
    screen: Any,
    render_cam: Tuple[int, int],
    time: float,
    name_color: Tuple[int, int, int],
    hair_color: Optional[Tuple[int, int, int]] = None,
    max_right: Optional[int] = None,
    defer_speech: bool = False,
    occupied_rects: Optional[List[Any]] = None,
) -> None:
    """Gambar sprite NPC, nama (tersembunyi bila tertutup balon), dan ekspresi/balon."""
    import pygame
    from hero_sprite import HeroSpriteManager
    hsm = HeroSpriteManager.get_instance()
    if hair_color is not None:
        frames = hsm.get_npc_world_frames("idle", hair_style=npc.hair_style, hair_color=hair_color)
    else:
        frames = hsm.get_npc_world_frames("idle", hair_style=npc.hair_style)
    if not frames:
        return

    cam_x, cam_y = render_cam
    f_idx = int(time * 6.0) % len(frames)
    frame_surf = frames[f_idx]
    draw_x = int(npc.px - cam_x - 24)
    draw_y = int(npc.py - cam_y - 42)

    screen.blit(_get_npc_shadow_surf(), (draw_x + 10, draw_y + 36))
    screen.blit(frame_surf, (draw_x, draw_y))

    name_surf = _get_npc_name_surf(npc.name, name_color)
    name_rect = pygame.Rect(
        draw_x + 24 - name_surf.get_width() // 2,
        draw_y - 12,
        name_surf.get_width(),
        name_surf.get_height(),
    )
    if not (occupied_rects and any(name_rect.colliderect(r) for r in occupied_rects)):
        screen.blit(name_surf, name_rect.topleft)

    if getattr(npc, "speech_text", None):
        if not defer_speech:
            draw_speech_bubble(screen, npc.speech_text, draw_x + 24, draw_y - 24, max_right=max_right)
    elif getattr(npc, "expression", None) and npc.expression != "idle":
        from asset_catalog import get_asset_catalog
        cat = get_asset_catalog()
        expr_surf = cat.get_image(f"UI/expression_{npc.expression}.png")
        if expr_surf is not None:
            ex_rect = pygame.Rect(
                draw_x + 24 - expr_surf.get_width() // 2,
                draw_y - 28,
                expr_surf.get_width(),
                expr_surf.get_height(),
            )
            if not (occupied_rects and any(ex_rect.colliderect(r) for r in occupied_rects)):
                screen.blit(expr_surf, ex_rect.topleft)


def _npc_clear_speech(npc: Any):
    """Mengosongkan balon ucapan aktif dan antrean NPC."""
    npc.speech_text = None
    npc.speech_timer = 0.0
    npc.speech_queue.clear()
    npc._speech_expires_sim = None


def _npc_say(npc: Any, text: str, duration: float = 4.0):
    """Menampilkan speech bubble baru atau memasukkannya ke antrean NPC dengan patokan sim_time."""
    clean = str(text or "").strip()[:60]
    if not clean:
        return
    dur = max(0.2, float(duration))
    if not npc.speech_text:
        npc.speech_text = clean
        npc.speech_timer = dur
        clk = getattr(npc, "_speech_clock", None)
        npc._speech_expires_sim = (float(clk.elapsed) + dur) if clk is not None else None
    else:
        npc.speech_queue.append((clean, dur))


def _npc_advance_speech(npc: Any, dt: float, clock: Optional[Any] = None):
    """Memajukan timer balon ucapan berdasarkan waktu simulasi (fallback dt bila tanpa clock)."""
    if clock is not None:
        npc._speech_clock = clock
    clk = getattr(npc, "_speech_clock", None)
    if not npc.speech_text:
        npc._speech_expires_sim = None
        return
    expired = False
    if clk is not None:
        cur_t = float(clk.elapsed)
        if getattr(npc, "_speech_expires_sim", None) is None:
            npc._speech_expires_sim = cur_t + max(0.0, float(npc.speech_timer))
        if cur_t >= npc._speech_expires_sim:
            expired = True
        else:
            npc.speech_timer = max(0.0, npc._speech_expires_sim - cur_t)
    elif npc.speech_timer > 0:
        npc.speech_timer -= min(dt, 0.1)
        if npc.speech_timer <= 0:
            expired = True
    if expired:
        if npc.speech_queue:
            nxt_txt, nxt_dur = npc.speech_queue.pop(0)
            npc.speech_text = nxt_txt
            npc.speech_timer = nxt_dur
            npc._speech_expires_sim = (float(clk.elapsed) + nxt_dur) if clk is not None else None
        else:
            npc.speech_text = None
            npc.speech_timer = 0.0
            npc._speech_expires_sim = None


class ShopkeeperNPC:
    """NPC Penjaga Toko statis/ringan di depan kios toko desa (non-solid, memakai hair_style bowlhair)."""

    def __init__(self, name: str = "Penjaga Toko", pos: Optional[Tuple[float, float]] = None,
                 hair_style: str = "bowlhair"):
        self.name = name
        self.role = "shopkeeper"
        shop_pos = pos or getattr(config, "INTERACT_SHOP_POS", (1600, 944))
        self.px = float(shop_pos[0])
        self.py = float(shop_pos[1])
        self.sort_y = self.py + config.TILE_SIZE
        self.hair_style = hair_style
        self.expression: str = ExpressionIcon.REST
        self.expression_timer: float = 0.0
        self.speech_text: Optional[str] = None
        self.speech_timer: float = 0.0
        self.speech_queue: List[Tuple[str, float]] = []
        self._speech_clock: Optional[Any] = None
        self._speech_expires_sim: Optional[float] = None
        self.status: str = "IDLE"

    def feet_hitbox(self) -> pygame.Rect:
        """Hitbox kaki Penjaga Toko agar kompatibel dengan audit can_stand."""
        w, h = 14, 8
        hx = int(self.px + (config.TILE_SIZE - w) / 2)
        hy = int(self.py + config.TILE_SIZE - h - 1)
        return pygame.Rect(hx, hy, w, h)

    def clear_speech(self):
        """Mengosongkan balon ucapan aktif dan antrean NPC."""
        _npc_clear_speech(self)

    def say(self, text: str, duration: float = 4.0):
        _npc_say(self, text, duration=duration)

    def update(self, dt: float, clock: Optional[Any] = None, **kwargs):
        dt = min(dt, 0.1)
        if self.expression_timer > 0:
            self.expression_timer -= dt
            if self.expression_timer <= 0:
                self.expression = ExpressionIcon.REST
        _npc_advance_speech(self, dt, clock=clock)

    def draw(self, screen: Any, render_cam: Tuple[int, int], time: float = 0.0,
             max_right: Optional[int] = None,
             defer_speech: bool = False,
             occupied_rects: Optional[List[Any]] = None):
        _draw_npc_sprite_and_overlays(
            self,
            screen,
            render_cam,
            time,
            name_color=(185, 235, 255),
            hair_color=(90, 65, 50),
            max_right=max_right,
            defer_speech=defer_speech,
            occupied_rects=occupied_rects,
        )


class HTNNPCAgent:
    """
    Agen NPC otonom (Petani / Penggiling) yang digerakkan oleh perencana HTN.
    """

    def __init__(self, name: str, role: str, starting_loc: str, domain: HTNDomain,
                 world_state: WorldState, hair_style: str = "curly", distance_matrix: Optional[DistanceMatrix] = None):
        self.name = name
        self.role = role  # "farmer" atau "miller"
        self.current_location = starting_loc
        self.hair_style = hair_style
        self.domain = domain
        self.world_state = world_state
        self.distance_matrix = distance_matrix or DistanceMatrix()
        self.planner = SHOPPlanner(domain, distance_matrix=self.distance_matrix)

        locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
        pos = locs.get(starting_loc, (1440, 960))
        self.px = float(pos[0])
        self.py = float(pos[1])
        self.sort_y = self.py

        self.expression: str = ExpressionIcon.IDLE
        self.expression_timer: float = 0.0
        self.active_operator_queue: List[HTNTask] = []
        self.active_tree: List[HTNDecompositionNode] = []
        self.replan_history: List[str] = []
        self.current_op_duration: float = 0.0
        self.current_op_elapsed: float = 0.0
        self.replan_count: int = 0
        self.replan_cooldown: float = 0.0

        # Navigasi & Collision Guard
        self.last_valid_pos = (self.px, self.py)
        self.stuck_timer = 0.0
        self.current_path: List[Tuple[float, float]] = []
        self.path_target_loc = None

        # Hook Integrasi LLM & Multi-Agent (Fase 0)
        self.llm_controlled: bool = False
        self.forced_goal: Optional[str] = None
        self.current_skill: Optional[str] = None
        self.status: str = "IDLE"  # IDLE, THINKING, EXECUTING, BLOCKED
        self.on_task_complete: Optional[Any] = None
        self.speech_text: Optional[str] = None
        self.speech_timer: float = 0.0
        self.speech_queue: List[Tuple[str, float]] = []
        self._speech_clock: Optional[Any] = None
        self._speech_expires_sim: Optional[float] = None
        self.flour_delivered: int = 0
        self.crops_harvested: int = 0
        self.animals_fed_count: int = 0
        self.lock_manager: Optional[Any] = None
        self.blocked_time: float = 0.0
        self._disabled_worker: bool = False
        self.callback_error_count: int = 0

    def clear_speech(self):
        """Mengosongkan balon ucapan aktif dan antrean NPC."""
        _npc_clear_speech(self)

    def say(self, text: str, duration: float = 4.0):
        """Menampilkan speech bubble singkat di atas kepala NPC (maks. 60 karakter)."""
        _npc_say(self, text, duration=duration)

    def set_goal(self, skill_name: str, clock: Optional[WorldClock] = None) -> Tuple[bool, str]:
        """Mengunci goal HTN spesifik dari luar (mis. LLMAgent). Mengabaikan bila sedang EXECUTING."""
        if skill_name not in self.domain.methods:
            self.status = "BLOCKED"
            return False, f"Skill '{skill_name}' tidak ditemukan di domain HTN."
        if self.status == "EXECUTING" and self.active_operator_queue:
            return False, f"NPC '{self.name}' masih mengeksekusi '{self.current_skill}'."
        self.forced_goal = skill_name
        self.current_skill = skill_name
        self.active_operator_queue = []
        self._reset_navigation()
        ok = self.request_htn_plan(clock)
        if ok:
            self.status = "EXECUTING"
            return True, f"Skill '{skill_name}' dijalankan ({len(self.active_operator_queue)} langkah)."
        self.forced_goal = None
        self.current_skill = None
        self.status = "BLOCKED"
        return False, f"Precondition skill '{skill_name}' saat ini tidak terpenuhi."

    def _reset_navigation(self):
        """Mereset state navigasi A* dan timer saat replanning atau aksi selesai."""
        self.current_path = []
        self.path_target_loc = None
        self.stuck_timer = 0.0

    def _install_plan(self, plan_ops: List[HTNTask], tree: List[HTNDecompositionNode]):
        """Memasang rencana baru dan membersihkan state eksekusi sebelumnya."""
        self.active_operator_queue = list(plan_ops)
        self.active_tree = tree
        self.current_op_elapsed = 0.0
        self._reset_navigation()
        self.replan_cooldown = 0.0

    def get_symbolic_location(self) -> str:
        """
        Mengembalikan lokasi simbolik untuk fakta HTN.
        Jika NPC berada di dekat landmark (<= 32px), update lokasi tersebut.
        Jika sedang di tengah perjalanan (in-transit), gunakan lokasi terakhir yang sah.
        """
        locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
        for loc_name, pos in locs.items():
            if math.hypot(self.px - pos[0], self.py - pos[1]) <= 32.0:
                self.current_location = loc_name
                return loc_name
        return self.current_location

    def feet_hitbox(self) -> pygame.Rect:
        """Hitbox kaki NPC untuk pengecekan can_stand dan move_and_slide."""
        w, h = 14, 8
        hx = int(self.px + (config.TILE_SIZE - w) / 2)
        hy = int(self.py + config.TILE_SIZE - h - 1)
        return pygame.Rect(hx, hy, w, h)

    def get_world_facts(self, clock: Optional[WorldClock] = None) -> Set[Tuple[str, ...]]:
        """Mengekstraksi fakta-fakta simbolik dunia saat ini untuk input perencana HTN."""
        facts: Set[Tuple[str, ...]] = set()

        # Lokasi simbolik NPC
        facts.add(("at", self.role, self.get_symbolic_location()))

        # Status petak ladang
        plots = self.world_state.farm.plots if hasattr(self.world_state, "farm") else []
        has_mature = False
        has_dry = False
        has_empty = False

        for idx, p in enumerate(plots):
            p_name = f"plot{idx}"
            if p.crop_type is None:
                facts.add(("plot_empty", p_name))
                has_empty = True
            elif p.is_mature:
                facts.add(("plot_mature", p_name))
                facts.add(("has_mature_crop", p_name))
                has_mature = True
            else:
                facts.add(("plot_planted", p_name))
                if not p.is_watered:
                    facts.add(("plot_dry", p_name))
                    facts.add(("has_dry_plot", p_name))
                    has_dry = True
                else:
                    facts.add(("plot_watered", p_name))

        if has_mature:
            facts.add(("has_mature_crop", "plot0"))
        if has_dry:
            facts.add(("has_dry_plot", "plot0"))
        if has_empty:
            facts.add(("has_empty_plot", "plot0"))

        # Status gandum di toko untuk penggiling
        # Toko selalu memiliki suplai gandum untuk penggiling
        facts.add(("wheat_available",))

        # Hewan ternak
        facts.add(("chickens_hungry",))

        return facts

    def request_htn_plan(self, clock: Optional[WorldClock] = None) -> bool:
        """Menghasilkan rencana HTN baru berdasarkan peran dan kondisi dunia saat ini."""
        facts = self.get_world_facts(clock)
        sym_loc = self.get_symbolic_location()

        if self.forced_goal:
            root_task = HTNTask(self.forced_goal, (self.role,))
        elif self.role == "farmer":
            root_task = HTNTask("village_routine_farmer", (self.role,))
        elif self.role == "miller":
            root_task = HTNTask("village_routine_miller", (self.role,))
        else:
            root_task = HTNTask("village_routine_farmer", (self.role,))

        ok, plan_ops, tree = self.planner.plan(facts, [root_task], initial_binding={"?npc": self.role, "?from": sym_loc})
        if ok and plan_ops:
            self._install_plan(plan_ops, tree)
            chosen = tree[0].chosen_method if tree else "None"
            log_entry = f"[{time.strftime('%H:%M:%S')}] Replan #{self.replan_count + 1}: Metode '{chosen}' ({len(plan_ops)} operator)"
            self.replan_history.append(log_entry)
            self.replan_count += 1
            return True
        else:
            # Cegah replan thrashing jika planner tidak menemukan solusi
            self.replan_cooldown = 1.0
            return False

    def check_and_replan_if_needed(self, clock: Optional[WorldClock] = None) -> bool:
        """
        Memeriksa apakah aksi primitif berikutnya masih sah di dunia.
        Jika tidak sah (misal petak ladang diambil hero), seketika picu replan otonom!
        """
        if not self.active_operator_queue:
            return self.request_htn_plan(clock)

        # Pengecekan prasyarat panen: jika hero memanen tanaman matang duluan
        has_harvest_op = any(op.name == "!harvest_crop" for op in self.active_operator_queue)
        if has_harvest_op:
            plots = self.world_state.farm.plots if hasattr(self.world_state, "farm") else []
            has_mature = any(p.is_mature for p in plots)
            if not has_mature:
                # Precondition gagal! Hero mengambil tanaman matang duluan!
                self.expression = ExpressionIcon.CONFUSED
                self.expression_timer = 2.0
                self.replan_history.append(f"[{time.strftime('%H:%M:%S')}] ANOMALI: Tanaman matang dipanen pemain! Memicu replanning...")
                ok = self.request_htn_plan(clock)
                if not ok:
                    # Rencana baru tidak ditemukan: batalkan rencana usang agar tidak mengeksekusi aksi invalid
                    self.active_operator_queue = []
                    self._reset_navigation()
                    self.replan_cooldown = 1.5
                    if self.lock_manager is not None:
                        self.lock_manager.release_all_for(self.name)
                    return False
                return True

        return True

    def update(self, dt: float, clock: Optional[WorldClock] = None, hero: Any = None, game_map: Any = None):
        """Update langkah NPC tiap frame."""
        if getattr(self, "_disabled_worker", False):
            self.status = "BLOCKED"
            self.expression = ExpressionIcon.STRESS
            if self.lock_manager is not None:
                self.lock_manager.release_all_for(self.name)
            return
        # Clamp dt untuk mencegah tunneling atau lonjakan pasca lag spike
        dt = min(dt, 0.1)

        # Collision & Water Safety Guard: pastikan NPC tidak pernah berdiri di atas air / rintangan
        if game_map is not None:
            cur_foot = self.feet_hitbox()
            if not game_map.can_stand(cur_foot):
                last_hb = pygame.Rect(
                    int(self.last_valid_pos[0] + (config.TILE_SIZE - 14) / 2),
                    int(self.last_valid_pos[1] + config.TILE_SIZE - 8 - 1),
                    14, 8
                )
                if game_map.can_stand(last_hb):
                    self.px, self.py = self.last_valid_pos
                else:
                    # Fallback darurat ke daratan aman desa
                    self.px, self.py = 1440.0, 960.0
                    self.last_valid_pos = (self.px, self.py)
                self._reset_navigation()
            else:
                self.last_valid_pos = (self.px, self.py)

        if self.replan_cooldown > 0:
            self.replan_cooldown = max(0.0, self.replan_cooldown - dt)

        if self.expression_timer > 0:
            self.expression_timer -= dt
            if self.expression_timer <= 0:
                self.expression = ExpressionIcon.IDLE

        _npc_advance_speech(self, dt, clock=clock)

        # Cek interaksi hero (chat jika hero dekat < 45px)
        if hero is not None and hasattr(hero, "px") and hasattr(hero, "py"):
            dist_to_hero = math.hypot(self.px - hero.px, self.py - hero.py)
            if dist_to_hero < 45.0:
                self.expression = ExpressionIcon.CHAT

        if not self.active_operator_queue:
            if self.llm_controlled and not self.forced_goal:
                self.status = "THINKING" if self.status == "THINKING" else "IDLE"
                return
            if self.replan_cooldown <= 0:
                self.request_htn_plan(clock)
            return

        # Validasi prasyarat
        replan_ok = self.check_and_replan_if_needed(clock)
        if not replan_ok or not self.active_operator_queue:
            return

        current_op = self.active_operator_queue[0]
        self.current_op_elapsed += dt

        # Jalankan aksi
        if current_op.name == "!goto":
            dest_loc = current_op.args[2] if len(current_op.args) > 2 else current_op.args[-1]
            locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
            target_pos = locs.get(dest_loc, (self.px, self.py))
            tx_pixel, ty_pixel = float(target_pos[0]), float(target_pos[1])

            # Pathfinding A* jika path belum ada atau target berbeda
            if self.path_target_loc != dest_loc or not self.current_path:
                self.path_target_loc = dest_loc
                start_cell = (int(round(self.px / config.TILE_SIZE)), int(round(self.py / config.TILE_SIZE)))
                goal_cell = (int(round(tx_pixel / config.TILE_SIZE)), int(round(ty_pixel / config.TILE_SIZE)))

                if start_cell != goal_cell:
                    from ai.pathfinding import astar
                    w_tiles = (game_map.width // config.TILE_SIZE) if game_map is not None else getattr(config, "MAP_W_TILES", 86)
                    h_tiles = (game_map.height // config.TILE_SIZE) if game_map is not None else getattr(config, "MAP_H_TILES", 48)

                    def is_blocked(cx: int, cy: int) -> bool:
                        if game_map is not None:
                            if (cx, cy) == start_cell or (cx, cy) == goal_cell:
                                return False
                            ts = config.TILE_SIZE
                            for off in (8, 15, 23):
                                if not game_map.can_stand(pygame.Rect(cx * ts + 9, cy * ts + off, 14, 8)):
                                    return True
                        return False

                    res = astar(w_tiles, h_tiles, start_cell, goal_cell, is_blocked)
                    if res.found and res.path:
                        self.current_path = [(float(c[0] * config.TILE_SIZE), float(c[1] * config.TILE_SIZE)) for c in res.path]
                        if not self.current_path or self.current_path[-1] != (tx_pixel, ty_pixel):
                            self.current_path.append((tx_pixel, ty_pixel))
                    else:
                        self.stuck_timer += dt
                        if self.stuck_timer > 3.0:
                            self.px, self.py = self.last_valid_pos
                            self.stuck_timer = 0.0
                            self.current_path = []
                        return
                else:
                    self.current_path = [(tx_pixel, ty_pixel)]

            # Ikuti waypoint di self.current_path
            if self.current_path:
                next_wp = self.current_path[0]
                dx = next_wp[0] - self.px
                dy = next_wp[1] - self.py
                dist = math.hypot(dx, dy)
                speed = 80.0  # piksel per detik

                if dist <= speed * dt or dist < 2.0:
                    cand_hb = pygame.Rect(
                        int(next_wp[0] + (config.TILE_SIZE - 14) / 2),
                        int(next_wp[1] + config.TILE_SIZE - 8 - 1),
                        14, 8
                    )
                    if game_map is None or game_map.can_stand(cand_hb):
                        self.px, self.py = next_wp
                        self.last_valid_pos = (self.px, self.py)
                    self.current_path.pop(0)
                    self.stuck_timer = 0.0
                else:
                    step = speed * dt
                    step_dx = (dx / dist) * step
                    step_dy = (dy / dist) * step

                    old_x, old_y = self.px, self.py
                    if game_map is not None:
                        hb = self.feet_hitbox()
                        rdx, rdy = game_map.move_and_slide(hb, step_dx, step_dy)
                        self.px = hb.x - (config.TILE_SIZE - 14) / 2
                        self.py = hb.y - config.TILE_SIZE + 8 + 1
                    else:
                        self.px += step_dx
                        self.py += step_dy

                    self.sort_y = self.py + config.TILE_SIZE

                    moved_dist = math.hypot(self.px - old_x, self.py - old_y)
                    if moved_dist < 0.2:
                        self.stuck_timer += dt
                        if self.stuck_timer >= 2.5:
                            # Macet: pulihkan ke titik valid terakhir
                            self.px, self.py = self.last_valid_pos
                            self.stuck_timer = 0.0
                            self.current_path = []
                    else:
                        self.stuck_timer = 0.0
                        if game_map is None or game_map.can_stand(self.feet_hitbox()):
                            self.last_valid_pos = (self.px, self.py)

            # Jika path selesai dan dekat tujuan akhir
            dist_to_final = math.hypot(tx_pixel - self.px, ty_pixel - self.py)
            if not self.current_path and dist_to_final <= 4.0:
                final_hb = pygame.Rect(
                    int(tx_pixel + (config.TILE_SIZE - 14) / 2),
                    int(ty_pixel + config.TILE_SIZE - 8 - 1),
                    14, 8
                )
                if game_map is None or game_map.can_stand(final_hb):
                    self.px, self.py = tx_pixel, ty_pixel
                    self.last_valid_pos = (self.px, self.py)
                self.sort_y = self.py + config.TILE_SIZE
                self.current_location = dest_loc
                self.active_operator_queue.pop(0)
                self.current_op_elapsed = 0.0
                self._reset_navigation()

        elif current_op.name in ("!harvest_crop", "!water_crop", "!plant_crop", "!mill_wheat", "!feed_animals"):
            self.expression = ExpressionIcon.WORKING
            if self.current_op_elapsed >= 1.0:
                if current_op.name == "!harvest_crop":
                    plot_idx = 0
                    if hasattr(self.world_state, "farm"):
                        self.world_state.farm.harvest(self.world_state.inventory, plot_idx=plot_idx)
                    self.crops_harvested += 1
                elif current_op.name == "!water_crop":
                    if hasattr(self.world_state, "farm"):
                        self.world_state.farm.water(plot_idx=0)
                elif current_op.name == "!feed_animals":
                    self.animals_fed_count += 1
                elif current_op.name == "!mill_wheat":
                    pass
                self.active_operator_queue.pop(0)
                self.current_op_elapsed = 0.0
                self.expression = ExpressionIcon.IDLE

        elif current_op.name in ("!sell_produce", "!buy_seed", "!take_wheat", "!deliver_flour", "!inspect_mill", "!rest"):
            # Kontensi Resource Lock nyata hanya pada operator setoran loket toko
            if current_op.name in ("!sell_produce", "!deliver_flour") and self.lock_manager is not None:
                sim_t = float(clock.elapsed) if clock is not None else 0.0
                ok_lock, _ = self.lock_manager.acquire_lock("loket_toko", self.name, sim_time=sim_t, ttl_sec=5.0)
                if not ok_lock:
                    self.status = "BLOCKED"
                    self.expression = ExpressionIcon.ALERTED
                    self.blocked_time += dt
                    # Jangan majukan timer operator saat antre di loket
                    self.current_op_elapsed = max(0.0, self.current_op_elapsed - dt)
                    return
                if self.status == "BLOCKED":
                    self.status = "EXECUTING"

            if self.current_op_elapsed >= 0.5:
                if current_op.name == "!rest":
                    self.expression = ExpressionIcon.REST
                elif current_op.name == "!deliver_flour":
                    self.flour_delivered += 1
                if current_op.name in ("!sell_produce", "!deliver_flour") and self.lock_manager is not None:
                    self.lock_manager.release_lock("loket_toko", self.name)
                self.active_operator_queue.pop(0)
                self.current_op_elapsed = 0.0

        # Deteksi penyelesaian seluruh queue operator untuk callback LLM/MAS
        if not self.active_operator_queue:
            finished_skill = self.forced_goal or self.current_skill
            self.forced_goal = None
            self.current_skill = None
            self.status = "IDLE"
            if finished_skill and callable(self.on_task_complete):
                try:
                    self.on_task_complete(self.name, finished_skill, True, f"Skill '{finished_skill}' selesai")
                except Exception as exc:
                    self.callback_error_count += 1
                    logger.warning("HTN callback on_task_complete untuk '%s' gagal: %s", self.name, exc)

    def draw(self, screen: Any, render_cam: Tuple[int, int], time: float = 0.0,
             max_right: Optional[int] = None,
             defer_speech: bool = False,
             occupied_rects: Optional[List[Any]] = None):
        """Menggambar sprite NPC desa dengan layer Sunnyside, bayangan, nama, dan ikon ekspresi."""
        _draw_npc_sprite_and_overlays(
            self,
            screen,
            render_cam,
            time,
            name_color=(240, 235, 180),
            hair_color=None,
            max_right=max_right,
            defer_speech=defer_speech,
            occupied_rects=occupied_rects,
        )


# ==============================================================================
# PARSER & FACTORY DOMAIN HTN DARI FILE npc.htn (S-Expression Recursive Descent)
# ==============================================================================

def _tokenize(text: str) -> List[str]:
    """Membersihkan komentar dan memecah teks ke dalam token tanda kurung dan kata."""
    clean = []
    for line in text.splitlines():
        if ";" in line:
            line = line[:line.index(";")]
        clean.append(line)
    text_clean = "\n".join(clean)
    return text_clean.replace("(", " ( ").replace(")", " ) ").split()


def _parse_tokens(tokens: List[str]) -> Any:
    """Menguraikan token menjadi struktur nested list S-expression."""
    if not tokens:
        return []
    tok = tokens.pop(0)
    if tok == "(":
        lst = []
        while tokens and tokens[0] != ")":
            lst.append(_parse_tokens(tokens))
        if tokens and tokens[0] == ")":
            tokens.pop(0)
        return lst
    else:
        return tok


def parse_htn_file(file_path: str = "data/planning/npc.htn") -> HTNDomain:
    """Membaca file domain npc.htn dan membangun objek HTNDomain lengkap."""
    with open(file_path, "r", encoding="utf-8") as f:
        tokens = _tokenize(f.read())

    sexpr = _parse_tokens(tokens)
    if not sexpr or not isinstance(sexpr, list) or len(sexpr) < 2:
        return HTNDomain("sunnyside_npc")

    domain_name = sexpr[1] if len(sexpr) > 1 else "sunnyside_npc"
    domain = HTNDomain(domain_name)

    for item in sexpr[2:]:
        if not isinstance(item, list) or not item:
            continue
        tag = item[0]

        if tag == ":operator":
            # (:operator (!name ?p1 ?p2) :precondition (...) :del (...) :add (...) :duration D)
            task_decl = item[1]
            op_name = task_decl[0]
            params = tuple(task_decl[1:]) if len(task_decl) > 1 else ()

            preconditions: List[Tuple[str, ...]] = []
            add_effects: List[Tuple[str, ...]] = []
            del_effects: List[Tuple[str, ...]] = []
            dur = 1.0

            idx = 2
            while idx < len(item):
                key = item[idx]
                if key == ":precondition" and idx + 1 < len(item):
                    pre_list = item[idx + 1]
                    if isinstance(pre_list, list):
                        preconditions = [tuple(p) for p in pre_list if isinstance(p, list) and p]
                    idx += 2
                elif key == ":del" and idx + 1 < len(item):
                    del_list = item[idx + 1]
                    if isinstance(del_list, list):
                        del_effects = [tuple(p) for p in del_list if isinstance(p, list) and p]
                    idx += 2
                elif key == ":add" and idx + 1 < len(item):
                    add_list = item[idx + 1]
                    if isinstance(add_list, list):
                        add_effects = [tuple(p) for p in add_list if isinstance(p, list) and p]
                    idx += 2
                elif key == ":duration" and idx + 1 < len(item):
                    val = item[idx + 1]
                    try:
                        dur = float(val) if not isinstance(val, list) else 1.0
                    except (ValueError, TypeError):
                        dur = 1.0
                    idx += 2
                else:
                    idx += 1

            domain.add_operator(HTNOperator(
                name=op_name, params=params, preconditions=preconditions,
                add_effects=add_effects, del_effects=del_effects, duration=dur
            ))

        elif tag == ":method":
            # (:method (task_name ?p1) :name method_name :precondition (...) :subtasks (...))
            task_decl = item[1]
            task_name = task_decl[0]
            params = tuple(task_decl[1:]) if len(task_decl) > 1 else ()

            method_name = ""
            preconditions = []
            subtasks: List[HTNTask] = []

            idx = 2
            while idx < len(item):
                key = item[idx]
                if key == ":name" and idx + 1 < len(item):
                    method_name = item[idx + 1]
                    idx += 2
                elif key == ":precondition" and idx + 1 < len(item):
                    pre_list = item[idx + 1]
                    if isinstance(pre_list, list):
                        preconditions = [tuple(p) for p in pre_list if isinstance(p, list) and p]
                    idx += 2
                elif key == ":subtasks" and idx + 1 < len(item):
                    st_list = item[idx + 1]
                    if isinstance(st_list, list):
                        for st in st_list:
                            if isinstance(st, list) and st:
                                subtasks.append(HTNTask(name=st[0], args=tuple(st[1:])))
                    idx += 2
                else:
                    idx += 1

            domain.add_method(HTNMethod(
                task_name=task_name, method_name=method_name,
                params=params, preconditions=preconditions, subtasks=subtasks
            ))

    return domain
