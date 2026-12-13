"""
companion.py - Karakter Asisten Pemain (CompanionNPC) Berbasis Aset Sunnyside & A*.

Menyediakan rekan petualang eksternal yang dapat diperintah pemain via MCP/chat:
  - `follow_player`: berjalan menemani dan mengawal posisi Hero via A*.
  - `buy_item`: berjalan ke Toko Desa dan membeli item nyata ke inventori pemain.
  - `hunt_goblin`: mengejar goblin aktif terdekat dan bertarung dengan animasi pedang.
  - `harvest_farm`: memanen (atau menyiram) petak ladang yang siap di kebun desa.

Menggunakan komposisi sprite modular Sunnyside World (`HeroSpriteManager`: shorthair +
animasi `idle`, `walk`, `attack` beserta `tools_attack_strip10.png`) dan balon ucapan
anti-tumpang-tindih bersama NPC HTN lain.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Tuple

import pygame

import combat_config as ccfg
import config
from ai.pathfinding import astar
from entities import SlashArcEffect
from planning.htn import (
    ExpressionIcon,
    _get_npc_name_surf,
    _get_npc_shadow_surf,
    _npc_advance_speech,
    _npc_clear_speech,
    _npc_say,
    draw_speech_bubble,
)
import world_actions


COMPANION_HAIR_COLOR: Tuple[int, int, int] = (56, 189, 248)  # Biru cyan khas asisten
COMPANION_NAME_COLOR: Tuple[int, int, int] = (125, 211, 252)

_ITEM_ALIASES: Dict[str, str] = {
    "radish": "seeds_radish",
    "benih radish": "seeds_radish",
    "benih lobak": "seeds_radish",
    "lobak": "seeds_radish",
    "wheat": "seeds_wheat",
    "benih wheat": "seeds_wheat",
    "benih gandum": "seeds_wheat",
    "gandum": "seeds_wheat",
    "botol": "bottle_empty",
    "botol kosong": "bottle_empty",
    "kapak": "Kapak Berat",
    "kapak berat": "Kapak Berat",
    "belati": "Belati Cepat",
    "belati cepat": "Belati Cepat",
    "pedang": "Belati Cepat",
    "tongkat": "Tongkat Api",
    "tongkat api": "Tongkat Api",
    "kulit": "Kulit",
    "zirah kulit": "Kulit",
    "armor kulit": "Kulit",
    "besi": "Besi",
    "zirah besi": "Besi",
    "armor besi": "Besi",
    "potion": "Potion Ekstra",
    "obat": "Potion Ekstra",
    "potion ekstra": "Potion Ekstra",
    "perisai": "Perisai Kertas",
    "perisai kertas": "Perisai Kertas",
    "bom": "Bom Asap",
    "bom asap": "Bom Asap",
    "jimat vitalitas": "Jimat Vitalitas",
    "jimat ketahanan": "Jimat Ketahanan",
    "jimat keberuntungan": "Jimat Keberuntungan",
    "jimat kritikal": "Jimat Kritikal",
    "jimat penawar": "Jimat Penawar",
}


_RESOURCE_TARGETS: Dict[str, Tuple[str, str]] = {
    "wood": ("forest_wood", "tree_wood"),
    "rock": ("quarry_rock", "rock_mining"),
    "fish": ("river_fishing", "fishing"),
    "egg": ("chicken_coop", "chicken_egg"),
    "milk": ("cow_pasture", "cow_milk"),
}


_SELL_ALIASES: Dict[str, str] = {
    "lobak": "radish", "radish": "radish",
    "gandum": "wheat", "wheat": "wheat",
    "ikan": "fish", "fish": "fish",
    "kayu": "wood", "wood": "wood",
    "batu": "rock", "rock": "rock",
    "telur": "egg", "egg": "egg",
    "susu": "milk", "milk": "milk",
}

_LOCATION_ALIASES: Dict[str, str] = {
    "workshop": "workshop", "bengkel": "workshop", "bengkel_desa": "workshop",
    "shop": "shop", "toko": "shop", "warung": "shop",
    "farm": "farm", "ladang": "farm", "kebun": "farm",
    "windmill": "windmill", "kincir": "windmill", "kincir_angin": "windmill", "mill": "windmill",
    "gate": "gate", "gerbang": "gate", "gerbang_bos": "gate", "boss_gate": "gate",
    "boss": "boss", "bos": "boss",
    "bed": "bed", "rumah": "bed", "kasur": "bed", "home": "bed",
    "spawn": "spawn", "desa": "spawn", "village": "spawn",
    "forest": "forest_wood", "forest_wood": "forest_wood", "hutan": "forest_wood", "pohon": "forest_wood",
    "quarry": "quarry_rock", "quarry_rock": "quarry_rock", "tambang": "quarry_rock", "batu": "quarry_rock",
    "river": "river_fishing", "river_fishing": "river_fishing", "sungai": "river_fishing", "mancing": "river_fishing",
    "chicken": "chicken_coop", "chicken_coop": "chicken_coop", "kandang": "chicken_coop", "ayam": "chicken_coop",
    "cow": "cow_pasture", "cow_pasture": "cow_pasture", "sapi": "cow_pasture",
}


def resolve_location_name(raw_loc: Optional[str]) -> Optional[str]:
    """Cocokkan nama atau alias lokasi peta ke kunci kanonik NPC_LOCATIONS."""
    if not raw_loc:
        return None
    key = str(raw_loc).strip().lower().replace(" ", "_")
    locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
    if key in locs:
        return key
    canon = _LOCATION_ALIASES.get(key)
    if canon and canon in locs:
        return canon
    for alias, target in _LOCATION_ALIASES.items():
        if alias in key and target in locs:
            return target
    return None


def resolve_sell_item_id(raw_item: Optional[str], sell_prices: Dict[str, Any]) -> Optional[str]:
    """Cocokkan nama/alias item dengan ID kanonik daftar jual toko."""
    if not raw_item:
        return None
    text = str(raw_item).strip()
    if text in sell_prices:
        return text
    lower_map = {k.lower(): k for k in sell_prices.keys()}
    if text.lower() in lower_map:
        return lower_map[text.lower()]
    alias = _SELL_ALIASES.get(text.lower())
    if alias and alias in sell_prices:
        return alias
    return None


def resolve_shop_item_id(raw_item: Optional[str], catalog: Dict[str, Any]) -> Optional[str]:
    """Cocokkan nama atau alias item dengan ID kanonik katalog toko."""
    if not raw_item:
        return None
    text = str(raw_item).strip()
    if text in catalog:
        return text
    lower_map = {k.lower(): k for k in catalog.keys()}
    if text.lower() in lower_map:
        return lower_map[text.lower()]
    alias = _ITEM_ALIASES.get(text.lower())
    if alias and alias in catalog:
        return alias
    return None


def get_goblin_id(gob: Any, goblins: Optional[List[Any]]) -> str:
    """Kembalikan ID stabil goblin berbasis indeks daftar goblins (mis. 'g0')."""
    if gob is None:
        return ""
    explicit = getattr(gob, "goblin_id", None)
    if explicit:
        return str(explicit)
    for idx, cand in enumerate(goblins or ()):
        if cand is gob:
            return f"g{idx}"
    return f"g_{id(gob)}"


class CompanionNPC:
    """NPC Asisten Pemain dengan navigasi A* dan aksi dunia nyata."""

    def __init__(
        self,
        name: str = "Asisten",
        hero: Any = None,
        world_state: Any = None,
        hair_style: str = "shorthair",
        pos: Optional[Tuple[float, float]] = None,
        on_log: Optional[Callable[[str, tuple], None]] = None,
        goblins: Optional[List[Any]] = None,
        game_map: Any = None,
        *,
        role: str = "assistant",
        hair_color: Tuple[int, int, int] = COMPANION_HAIR_COLOR,
        name_color: Tuple[int, int, int] = COMPANION_NAME_COLOR,
        follow_offset: Tuple[float, float] = (32.0, 0.0),
        on_task_complete: Optional[Callable[[Any, str, bool, str], None]] = None,
        on_claim_next_resource: Optional[Callable[[Any, str], Tuple[bool, Any, Optional[str]]]] = None,
    ):
        self.name = name
        self.role = role
        self.hero = hero
        self.world_state = world_state
        self.hair_style = hair_style
        self.hair_color = tuple(hair_color)
        self.name_color = tuple(name_color)
        self.follow_offset = (float(follow_offset[0]), float(follow_offset[1]))
        self.on_task_complete = on_task_complete
        self.on_claim_next_resource = on_claim_next_resource
        self.on_log = on_log
        self._last_goblins: Optional[List[Any]] = goblins
        self._last_game_map: Any = game_map

        if pos is not None:
            sx, sy = float(pos[0]), float(pos[1])
        elif hero is not None and hasattr(hero, "px") and hasattr(hero, "py"):
            sx = float(hero.px) + self.follow_offset[0]
            sy = float(hero.py) + self.follow_offset[1]
        else:
            shop_pos = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {})).get("shop", (1600, 944))
            sx, sy = float(shop_pos[0]) - 32.0, float(shop_pos[1]) + 32.0

        self.px = sx
        self.py = sy
        self.sort_y = self.py + config.TILE_SIZE
        self.last_valid_pos: Tuple[float, float] = (self.px, self.py)

        # Status eksekusi & integrasi MCPBridge
        self.status: str = "IDLE"  # IDLE | EXECUTING
        self.current_skill: Optional[str] = None
        self.current_params: Dict[str, Any] = {}
        self.active_operator_queue: List[Any] = []
        self.forced_goal: Optional[str] = None
        self.current_location: str = "village"
        self.follow_mode: bool = True

        # Statistik & hasil aksi terbaru untuk snapshot get_state
        self.tasks_completed: int = 0
        self.items_bought: int = 0
        self.goblins_defeated: int = 0
        self.last_task_result: Optional[Dict[str, Any]] = None

        # Animasi & ekspresi
        self.facing: str = "right"
        self.anim_state: str = "idle"  # idle | walk | attack
        self.anim_timer: float = 0.0
        self.attack_swing_timer: float = 0.0
        self.attack_cooldown: float = 0.0
        self.expression: str = ExpressionIcon.IDLE
        self.expression_timer: float = 0.0
        self.speech_text: Optional[str] = None
        self.speech_timer: float = 0.0
        self.speech_queue: List[Tuple[str, float]] = []
        self._speech_clock: Optional[Any] = None
        self._speech_expires_sim: Optional[float] = None

        # Navigasi A*
        self.current_path: List[Tuple[float, float]] = []
        self._repath_timer: float = 0.0
        self._task_elapsed: float = 0.0
        self._target_goblin: Any = None
        self._target_plot_id: Optional[int] = None
        self._batch_done_count: int = 0
        self._stuck_timer: float = 0.0
        self._stuck_anchor: Tuple[float, float] = (self.px, self.py)

    def feet_hitbox(self) -> pygame.Rect:
        w, h = 14, 8
        hx = int(self.px + (config.TILE_SIZE - w) / 2)
        hy = int(self.py + config.TILE_SIZE - h - 1)
        return pygame.Rect(hx, hy, w, h)

    def _sync_from_hitbox(self, hb: pygame.Rect):
        w, h = 14, 8
        self.px = float(hb.x - (config.TILE_SIZE - w) / 2)
        self.py = float(hb.y - config.TILE_SIZE + h + 1)
        self.sort_y = self.py + config.TILE_SIZE

    def clear_speech(self):
        _npc_clear_speech(self)

    def say(self, text: str, duration: float = 4.0):
        _npc_say(self, text, duration=duration)

    def get_symbolic_location(self) -> str:
        locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
        for loc_name, pos in locs.items():
            if math.hypot(self.px - pos[0], self.py - pos[1]) <= 48.0:
                self.current_location = loc_name
                return loc_name
        return self.current_location

    def ensure_walkable(self, game_map: Any):
        """Pastikan posisi awal asisten valid pada walkable mask."""
        if game_map is None or not hasattr(game_map, "can_stand"):
            return
        if game_map.can_stand(self.feet_hitbox()):
            self.last_valid_pos = (self.px, self.py)
            return
        cx, cy = int(self.px // config.TILE_SIZE), int(self.py // config.TILE_SIZE)
        for radius in range(1, 6):
            for dy in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    tx = (cx + dx) * config.TILE_SIZE
                    ty = (cy + dy) * config.TILE_SIZE
                    hb = pygame.Rect(int(tx + 9), int(ty + 23), 14, 8)
                    if game_map.can_stand(hb):
                        self.px, self.py = float(tx), float(ty)
                        self.sort_y = self.py + config.TILE_SIZE
                        self.last_valid_pos = (self.px, self.py)
                        return

    def _finish_task(self, ok: bool, message: str, clock: Optional[Any] = None):
        skill = self.current_skill or ""
        t_sim = round(float(clock.elapsed), 2) if clock is not None else 0.0
        self.last_task_result = {
            "skill": skill,
            "ok": bool(ok),
            "message": str(message),
            "t_sim": t_sim,
        }
        if ok:
            self.tasks_completed += 1
            self.expression = ExpressionIcon.LOVE
        else:
            self.expression = ExpressionIcon.CONFUSED
        self.expression_timer = 2.5
        self.status = "IDLE"
        self.current_skill = None
        self.current_params = {}
        self.active_operator_queue = []
        self.current_path = []
        self._target_goblin = None
        self._target_plot_id = None
        self._task_elapsed = 0.0
        self.anim_state = "idle"
        if message:
            self.say(message[:60], duration=3.5)
        if self.on_log:
            col = config.GREEN if ok else config.YELLOW
            tag = self.name.upper() if self.name else "ASISTEN"
            self.on_log(f"[{tag}] {message}", col)
        if self.on_task_complete is not None:
            try:
                self.on_task_complete(self, skill, bool(ok), str(message))
            except Exception:
                pass

    def set_goal(
        self,
        skill_name: str,
        clock: Optional[Any] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str]:
        """Mulai menjalankan perintah skill asisten pada main thread."""
        if self.status != "IDLE":
            return False, f"Asisten masih menjalankan '{self.current_skill}'."

        self._batch_done_count = 0
        payload = dict(params or {})
        if skill_name == "stay_put":
            self.status = "EXECUTING"
            self.current_skill = "stay_put"
            self.current_params = payload
            self.follow_mode = False
            self.active_operator_queue = ["stay_put"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.IDLE
            self.expression_timer = 1.5
            return True, f"{self.name} berhenti di tempat (tidak mengikuti Hero)."

        if skill_name == "go_to":
            loc = resolve_location_name(payload.get("location"))
            if not loc:
                return False, "Lokasi tidak dikenal. Pilihan: workshop, shop, farm, windmill, gate, boss, bed, spawn."
            self.status = "EXECUTING"
            self.current_skill = "go_to"
            self.current_params = {"location": loc}
            self.follow_mode = False
            self.active_operator_queue = ["go_to"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} menuju lokasi '{loc}'."

        if skill_name == "heal_player":
            inv = getattr(self.world_state, "inventory", None)
            if inv is None or inv.get_item_count("potion_red") <= 0:
                return False, "Tidak ada Health Potion (potion_red) di tas."
            if self.hero is not None:
                hp = float(getattr(self.hero, "hp", 100))
                max_hp = float(getattr(self.hero, "max_hp", 100))
                if hp >= max_hp:
                    return False, "HP Hero sudah penuh."
            self.status = "EXECUTING"
            self.current_skill = "heal_player"
            self.current_params = {}
            self.active_operator_queue = ["heal_player"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} menuju Hero untuk memberikan Health Potion."

        if skill_name == "follow_player":
            self.status = "EXECUTING"
            self.current_skill = "follow_player"
            self.current_params = payload
            self.follow_mode = True
            self.active_operator_queue = ["follow_player"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} menuju posisi Hero."

        if skill_name == "buy_item":
            shop = getattr(self.world_state, "shop", None)
            if shop is None:
                return False, "Toko tidak tersedia."
            raw_item = payload.get("item_id") or payload.get("item")
            resolved = resolve_shop_item_id(raw_item, shop.catalog)
            if not resolved:
                sample = ", ".join(list(shop.catalog.keys())[:6])
                return False, f"Item '{raw_item}' tidak ada di toko (contoh: {sample})."
            raw_count = payload.get("count") if payload.get("count") is not None else payload.get("qty")
            count = max(1, min(5, int(raw_count or 1)))
            can_ok, reason = shop.can_buy(
                resolved,
                count,
                getattr(self.world_state, "coins", 0),
                self.world_state.inventory,
            )
            if not can_ok:
                return False, reason
            self.status = "EXECUTING"
            self.current_skill = "buy_item"
            self.current_params = {"item_id": resolved, "count": count}
            self.follow_mode = False
            self.active_operator_queue = ["goto_shop", "buy_item"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} berangkat membeli {count}x {resolved}."

        if skill_name == "hunt_goblin":
            gob = self._pick_goblin(
                getattr(self, "_last_goblins", None),
                payload.get("target"),
                game_map=getattr(self, "_last_game_map", None),
                target_id=payload.get("target_id"),
                exclude_ids=payload.get("exclude_goblin_ids"),
            )
            if gob is None:
                return False, "Tidak ada goblin hidup yang bebas di peta."
            chosen_id = get_goblin_id(gob, getattr(self, "_last_goblins", None))
            self.status = "EXECUTING"
            self.current_skill = "hunt_goblin"
            self.current_params = {"target": payload.get("target") or "nearest", "target_id": chosen_id}
            self.follow_mode = False
            self._target_goblin = gob
            self.active_operator_queue = ["hunt_goblin"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.ATTACK
            self.expression_timer = 2.0
            return True, f"{self.name} mengejar {gob.name} ({chosen_id})."

        if skill_name == "harvest_farm":
            plots = getattr(getattr(self.world_state, "farm", None), "plots", [])
            raw_pid = payload.get("plot_id")
            explicit_pid: Optional[int] = None
            if raw_pid is not None:
                pid_str = str(raw_pid).strip().lower().replace("plot", "")
                if pid_str.isdigit():
                    explicit_pid = int(pid_str)
            excluded_plots = set(int(x) for x in (payload.get("exclude_plot_ids") or ()) if x is not None)
            mature = [p for p in plots if p.is_mature and p.plot_id not in excluded_plots]
            dry = [p for p in plots if p.crop_type is not None and not p.is_watered and not p.is_mature and p.plot_id not in excluded_plots]
            target_plot = None
            mode = "harvest"
            if explicit_pid is not None:
                for p in plots:
                    if p.plot_id == explicit_pid:
                        if p.is_mature:
                            target_plot, mode = p, "harvest"
                        elif p.crop_type is not None and not p.is_watered:
                            target_plot, mode = p, "water"
                        break
            if target_plot is None:
                if mature:
                    target_plot, mode = mature[0], "harvest"
                elif dry:
                    target_plot, mode = dry[0], "water"
            if target_plot is None:
                return False, "Belum ada tanaman matang atau petak kering yang bebas."
            self.status = "EXECUTING"
            self.current_skill = "harvest_farm"
            self.current_params = {"mode": mode, "plot_id": target_plot.plot_id}
            self.follow_mode = False
            self._target_plot_id = target_plot.plot_id
            self.active_operator_queue = ["goto_farm", "harvest_farm"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} menuju ladang (petak #{target_plot.plot_id})."

        if skill_name == "gather_resource":
            req_res = str(payload.get("resource") or payload.get("target") or "auto").strip().lower()
            alias_map = {
                "kayu": "wood", "pohon": "wood", "tebang": "wood", "wood": "wood",
                "batu": "rock", "tambang": "rock", "stone": "rock", "rock": "rock",
                "ikan": "fish", "pancing": "fish", "mancing": "fish", "fish": "fish",
                "telur": "egg", "ayam": "egg", "egg": "egg",
                "susu": "milk", "sapi": "milk", "milk": "milk",
            }
            chosen = alias_map.get(req_res)
            cds = getattr(self.world_state, "cooldowns", {}) or {}
            excluded = set(str(x).lower() for x in (payload.get("exclude_resources") or ()))
            if chosen is None:
                for cand in ("wood", "rock", "fish", "egg", "milk"):
                    if cand in excluded:
                        continue
                    cd_key = _RESOURCE_TARGETS[cand][1]
                    if float(cds.get(cd_key, 0.0) or 0.0) <= 0.0:
                        chosen = cand
                        break
                if chosen is None:
                    avail = [c for c in ("wood", "rock", "fish", "egg", "milk") if c not in excluded]
                    chosen = avail[0] if avail else "fish"
            self.status = "EXECUTING"
            self.current_skill = "gather_resource"
            self.current_params = {"resource": chosen}
            self.follow_mode = False
            self.active_operator_queue = [f"gather_{chosen}"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} berangkat mengumpulkan {chosen}."

        if skill_name == "craft_key":
            inv = getattr(self.world_state, "inventory", None)
            if inv is None:
                return False, "Inventori tidak tersedia."
            if inv.has_item("gate_key", 1) or inv.has_item("key", 1):
                return False, "Kunci Bos sudah ada di inventori."
            if not inv.has_item("wood", 1) or not inv.has_item("rock", 1):
                return False, "Bahan kurang! Butuh minimal 1x wood dan 1x rock."
            self.status = "EXECUTING"
            self.current_skill = "craft_key"
            self.current_params = {}
            self.follow_mode = False
            self.active_operator_queue = ["goto_workshop", "craft_key"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} berangkat ke Bengkel menempa Kunci Bos."

        if skill_name == "sell_item":
            shop = getattr(self.world_state, "shop", None)
            if shop is None:
                return False, "Toko tidak tersedia."
            raw_item = payload.get("item_id") or payload.get("item")
            resolved = resolve_sell_item_id(raw_item, getattr(shop, "sell_prices", {}))
            if not resolved:
                sample = ", ".join(list(getattr(shop, "sell_prices", {}).keys())[:6])
                return False, f"Item '{raw_item}' tidak bisa dijual (contoh: {sample})."
            raw_count = payload.get("count") if payload.get("count") is not None else payload.get("qty")
            count = max(1, min(5, int(raw_count or 1)))
            can_ok, reason = shop.can_sell(resolved, count, self.world_state.inventory)
            if not can_ok:
                return False, reason
            self.status = "EXECUTING"
            self.current_skill = "sell_item"
            self.current_params = {"item_id": resolved, "count": count}
            self.follow_mode = False
            self.active_operator_queue = ["goto_shop", "sell_item"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} berangkat menjual {count}x {resolved}."

        if skill_name == "plant_crop":
            inv = getattr(self.world_state, "inventory", None)
            if inv is None:
                return False, "Inventori tidak tersedia."
            req_crop = str(payload.get("crop") or payload.get("target") or "auto").strip().lower()
            if req_crop in ("lobak", "radish", "seeds_radish"):
                crop_type = "radish"
            elif req_crop in ("gandum", "wheat", "seeds_wheat"):
                crop_type = "wheat"
            else:
                crop_type = "radish" if inv.has_item("seeds_radish", 1) else ("wheat" if inv.has_item("seeds_wheat", 1) else "radish")
            if not inv.has_item(f"seeds_{crop_type}", 1):
                return False, f"Tidak memiliki seeds_{crop_type} di inventori."
            plots = getattr(getattr(self.world_state, "farm", None), "plots", [])
            excluded_plots = set(int(x) for x in (payload.get("exclude_plot_ids") or ()) if x is not None)
            empty_plots = [p for p in plots if p.crop_type is None and p.plot_id not in excluded_plots]
            if not empty_plots:
                return False, "Tidak ada petak ladang kosong."
            raw_pid = payload.get("plot_id")
            target_plot = None
            if raw_pid is not None and str(raw_pid).strip().isdigit():
                want_pid = int(str(raw_pid).strip())
                target_plot = next((p for p in empty_plots if p.plot_id == want_pid), None)
            if target_plot is None:
                target_plot = empty_plots[0]
            self.status = "EXECUTING"
            self.current_skill = "plant_crop"
            self.current_params = {"crop": crop_type, "plot_id": target_plot.plot_id}
            self.follow_mode = False
            self._target_plot_id = target_plot.plot_id
            self.active_operator_queue = ["goto_farm", "plant_crop"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} menuju ladang menanam {crop_type} (petak #{target_plot.plot_id})."

        if skill_name == "craft_potion":
            inv = getattr(self.world_state, "inventory", None)
            if inv is None:
                return False, "Inventori tidak tersedia."
            if not inv.has_item("radish", 1) or not inv.has_item("bottle_empty", 1):
                return False, "Bahan kurang! Butuh minimal 1x radish dan 1x bottle_empty."
            self.status = "EXECUTING"
            self.current_skill = "craft_potion"
            self.current_params = {}
            self.follow_mode = False
            self.active_operator_queue = ["goto_workshop", "craft_potion"]
            self.current_path = []
            self._task_elapsed = 0.0
            self.expression = ExpressionIcon.WORKING
            self.expression_timer = 2.0
            return True, f"{self.name} berangkat ke Bengkel meracik Potion."

        return False, f"Skill {self.name} '{skill_name}' tidak dikenal."

    def _pick_goblin(
        self,
        goblins: Optional[List[Any]],
        target_pref: Optional[str] = None,
        game_map: Any = None,
        target_id: Optional[str] = None,
        exclude_ids: Optional[Any] = None,
    ) -> Any:
        all_gobs = list(goblins or ())
        alive_gobs = [g for g in all_gobs if getattr(g, "alive", False) and getattr(g, "state", "") != getattr(g, "STATE_DEAD", "DEAD")]
        if not alive_gobs:
            return None
        excluded = set(str(x) for x in (exclude_ids or ()))
        if target_id:
            want = str(target_id).strip()
            for g in alive_gobs:
                if get_goblin_id(g, all_gobs) == want:
                    return g if want not in excluded else None
            return None
        free_gobs = [g for g in alive_gobs if get_goblin_id(g, all_gobs) not in excluded]
        if not free_gobs:
            return None
        if str(target_pref or "").lower() == "elite":
            elites = [g for g in free_gobs if getattr(g, "is_elite", False)]
            if elites:
                free_gobs = elites
        ordered = sorted(free_gobs, key=lambda g: math.hypot(g.x - self.px, g.y - self.py))
        if game_map is not None and hasattr(game_map, "can_stand"):
            for cand in ordered:
                if self._has_astar_route((float(cand.x), float(cand.y)), game_map):
                    return cand
        return ordered[0]

    def _has_astar_route(self, goal_px: Tuple[float, float], game_map: Any) -> bool:
        """Periksa apakah goal benar-benar terjangkau oleh A* di walkable mask."""
        ts = config.TILE_SIZE
        start_tile = (int((self.px + ts / 2) // ts), int((self.py + ts - 4) // ts))
        goal_tile = (int((goal_px[0] + ts / 2) // ts), int((goal_px[1] + ts - 4) // ts))
        if start_tile == goal_tile:
            return True
        map_w = (game_map.width // ts) if hasattr(game_map, "width") else getattr(config, "MAP_W_TILES", 86)
        map_h = (game_map.height // ts) if hasattr(game_map, "height") else getattr(config, "MAP_H_TILES", 48)

        def is_blocked(cx: int, cy: int) -> bool:
            if (cx, cy) == start_tile or (cx, cy) == goal_tile:
                return False
            tx = cx * ts + 9
            return any(not game_map.can_stand(pygame.Rect(tx, cy * ts + oy, 14, 8)) for oy in (8, 15, 23))

        res = astar(map_w, map_h, start_tile, goal_tile, is_blocked, track=False)
        return bool(res and res.found)

    def _compute_astar_path(self, goal_px: Tuple[float, float], game_map: Any) -> List[Tuple[float, float]]:
        ts = config.TILE_SIZE
        start_tile = (int((self.px + ts / 2) // ts), int((self.py + ts - 4) // ts))
        goal_tile = (int((goal_px[0] + ts / 2) // ts), int((goal_px[1] + ts - 4) // ts))
        if start_tile == goal_tile:
            return [goal_px]
        if game_map is None:
            return [goal_px]

        map_w = (game_map.width // ts) if hasattr(game_map, "width") else getattr(config, "MAP_W_TILES", 86)
        map_h = (game_map.height // ts) if hasattr(game_map, "height") else getattr(config, "MAP_H_TILES", 48)

        def is_blocked(cx: int, cy: int) -> bool:
            if (cx, cy) == start_tile or (cx, cy) == goal_tile:
                return False
            tx = cx * ts + 9
            if hasattr(game_map, "can_stand"):
                return any(not game_map.can_stand(pygame.Rect(tx, cy * ts + oy, 14, 8)) for oy in (8, 15, 23))
            if hasattr(game_map, "is_solid"):
                return any(game_map.is_solid(pygame.Rect(tx, cy * ts + oy, 14, 8)) for oy in (8, 15, 23))
            return False

        res = astar(map_w, map_h, start_tile, goal_tile, is_blocked, track=False)
        pts = res.path if (res and res.path) else ([res.best_effort] if (res and res.best_effort) else [])
        if pts and pts[0] == start_tile:
            pts = pts[1:]
        return [(cx * ts, cy * ts) for (cx, cy) in pts]

    def _move_toward(
        self,
        target_px: Tuple[float, float],
        dt: float,
        game_map: Any,
        speed: float = 140.0,
        repath_interval: float = 0.55,
    ) -> float:
        dist_goal = math.hypot(target_px[0] - self.px, target_px[1] - self.py)
        if dist_goal <= 2.0:
            self.anim_state = "idle"
            return dist_goal

        if self._repath_timer <= 0.0 or not self.current_path:
            self.current_path = self._compute_astar_path(target_px, game_map)
            self._repath_timer = repath_interval

        steer = self.current_path[0] if self.current_path else target_px
        dx = steer[0] - self.px
        dy = steer[1] - self.py
        d = math.hypot(dx, dy)
        if d < 8.0 and self.current_path:
            self.current_path.pop(0)
            steer = self.current_path[0] if self.current_path else target_px
            dx = steer[0] - self.px
            dy = steer[1] - self.py
            d = math.hypot(dx, dy)

        if d > 1.0:
            step = min(d, speed * dt)
            vx = (dx / d) * step
            vy = (dy / d) * step
            if abs(dx) > 0.5:
                self.facing = "right" if dx > 0 else "left"
            self.anim_state = "walk"
            if game_map is not None and hasattr(game_map, "move_and_slide"):
                old_px, old_py = self.px, self.py
                hb = self.feet_hitbox()
                mx, my = game_map.move_and_slide(hb, vx, vy)
                if abs(mx) + abs(my) < 0.05:
                    # Pilih arah geser tegak lurus yang punya ruang terbuka paling lega
                    slides = (
                        ((0.0, -step), (0.0, step))
                        if abs(vx) >= abs(vy)
                        else ((-step, 0.0), (step, 0.0))
                    )
                    best_hb = None
                    best_move = 0.0
                    for sx, sy in slides:
                        probe_hb = self.feet_hitbox()
                        pmx, pmy = game_map.move_and_slide(probe_hb, sx * 3.0, sy * 3.0)
                        pm = abs(pmx) + abs(pmy)
                        if pm > best_move:
                            best_move = pm
                            test_hb = self.feet_hitbox()
                            smx, smy = game_map.move_and_slide(test_hb, sx, sy)
                            best_hb = (test_hb, smx, smy)
                    if best_hb is not None and best_move >= 0.05:
                        hb, mx, my = best_hb
                self._sync_from_hitbox(hb)

                # Deteksi macet atau osilasi di tempat
                if math.hypot(self.px - self._stuck_anchor[0], self.py - self._stuck_anchor[1]) >= 8.0:
                    self._stuck_anchor = (self.px, self.py)
                    self._stuck_timer = 0.0
                    if game_map.can_stand(self.feet_hitbox()):
                        self.last_valid_pos = (self.px, self.py)
                else:
                    self._stuck_timer += dt
                    if self._stuck_timer >= 0.6:
                        if self.current_path:
                            wp = self.current_path[0]
                            cand_hb = pygame.Rect(
                                int(wp[0] + (config.TILE_SIZE - 14) / 2),
                                int(wp[1] + config.TILE_SIZE - 8 - 1),
                                14,
                                8,
                            )
                            if game_map.can_stand(cand_hb) and math.hypot(wp[0] - self.px, wp[1] - self.py) <= config.TILE_SIZE * 2.0:
                                self.px, self.py = float(wp[0]), float(wp[1])
                                self.sort_y = self.py + config.TILE_SIZE
                                self.current_path.pop(0)
                            else:
                                self.current_path.pop(0)
                                self._repath_timer = 0.05
                        else:
                            self._repath_timer = 0.05
                        self._stuck_anchor = (self.px, self.py)
                        self._stuck_timer = 0.0
                del old_px, old_py
            else:
                self.px += vx
                self.py += vy
                self.sort_y = self.py + config.TILE_SIZE
        return math.hypot(target_px[0] - self.px, target_px[1] - self.py)

    def _step_buy_item(self, dt: float, clock: Optional[Any], game_map: Any):
        shop_pos = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {})).get("shop", (1600.0, 944.0))
        target = (float(shop_pos[0]) - 24.0, float(shop_pos[1]) + 28.0)
        dist = self._move_toward(target, dt, game_map, speed=150.0, repath_interval=2.5)
        if dist <= 36.0 or self._task_elapsed >= 20.0:
            item_id = str(self.current_params.get("item_id", ""))
            count = int(self.current_params.get("count", 1))
            shop = getattr(self.world_state, "shop", None)
            if shop is None:
                self._finish_task(False, "Toko tidak tersedia.", clock)
                return
            ok, new_coins, msg = shop.buy_item(item_id, count, self.world_state.coins, self.world_state.inventory)
            if ok:
                self.world_state.coins = new_coins
                self.items_bought += count
                self._finish_task(True, f"Beli {count}x {item_id} berhasil!", clock)
            else:
                self._finish_task(False, msg, clock)

    def _step_hunt_goblin(
        self,
        dt: float,
        clock: Optional[Any],
        game_map: Any,
        goblins: Optional[List[Any]],
        vfx_effects: Optional[List[Any]],
    ):
        gob = self._target_goblin
        if gob is None or not getattr(gob, "alive", False) or getattr(gob, "state", "") == getattr(gob, "STATE_DEAD", "DEAD"):
            if self.on_claim_next_resource is not None:
                has_next, next_info, _ = self.on_claim_next_resource(self, "hunt_goblin")
                if has_next and next_info is not None:
                    next_gob, next_tid = next_info
                    self._target_goblin = next_gob
                    self.current_params["target_id"] = next_tid
                    self.current_path = []
                    gob = next_gob
                else:
                    gob = None
            else:
                gob = self._pick_goblin(goblins, self.current_params.get("target"), game_map=game_map)
                self._target_goblin = gob
        if gob is None:
            self._finish_task(True, "Target goblin dikalahkan!", clock)
            return

        if self._task_elapsed >= 45.0:
            self._finish_task(False, "Goblin terlalu jauh / waktu habis.", clock)
            return

        g_pos = (float(gob.x), float(gob.y))
        dist = math.hypot(g_pos[0] - self.px, g_pos[1] - self.py)
        if dist > 42.0:
            self._move_toward(g_pos, dt, game_map, speed=155.0, repath_interval=0.8)
            return

        # Dalam jangkauan serang -> ayun pedang
        self.facing = "right" if gob.x >= self.px else "left"
        if self.attack_cooldown <= 0.0:
            self.attack_swing_timer = 0.42
            self.attack_cooldown = 0.55
            self.anim_state = "attack"
            dmg = max(1, int(getattr(ccfg, "PLAYER_ATTACK_DAMAGE", 2)))
            gob.take_damage(dmg, (gob.x - self.px, gob.y - self.py))
            if vfx_effects is not None:
                vfx_effects.append(
                    SlashArcEffect(
                        gob.x + config.TILE_SIZE // 2,
                        gob.y + config.TILE_SIZE // 2,
                        direction=self.facing,
                        duration=0.16,
                        radius=24,
                    )
                )
            if not gob.alive or gob.state == getattr(gob, "STATE_DEAD", "DEAD"):
                self.goblins_defeated += 1
                if self.world_state is not None:
                    self.world_state.coins += 5
                self._batch_done_count += 1
                if self.on_claim_next_resource is not None:
                    has_next, next_info, _ = self.on_claim_next_resource(self, "hunt_goblin")
                    if has_next and next_info is not None:
                        next_gob, next_tid = next_info
                        self._target_goblin = next_gob
                        self.current_params["target_id"] = next_tid
                        self.current_path = []
                        self._task_elapsed = 0.0
                        return
                msg = (
                    f"{self._batch_done_count} goblin dikalahkan (+{self._batch_done_count * 5} koin)!"
                    if self._batch_done_count > 1
                    else f"{gob.name} dikalahkan (+5 koin)!"
                )
                self._finish_task(True, msg, clock)

    def _step_harvest_farm(self, dt: float, clock: Optional[Any], game_map: Any):
        farm_pos = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {})).get("farm", (1056.0, 768.0))
        target = (float(farm_pos[0]), float(farm_pos[1]))
        plots = getattr(getattr(self.world_state, "farm", None), "plots", [])
        if self._target_plot_id is not None and plots:
            plot_obj = next((p for p in plots if getattr(p, "plot_id", None) == self._target_plot_id), None)
            if plot_obj is not None and hasattr(plot_obj, "x") and hasattr(plot_obj, "y"):
                cand = (float(plot_obj.x), float(plot_obj.y))
                if game_map is None or not hasattr(game_map, "can_stand") or self._has_astar_route(cand, game_map):
                    target = cand
        dist = self._move_toward(target, dt, game_map, speed=150.0, repath_interval=2.5)
        if dist <= 40.0 or self._task_elapsed >= 20.0:
            mode = self.current_params.get("mode", "harvest")
            if mode == "harvest":
                res = world_actions.harvest(self.world_state, plot_id=self._target_plot_id)
                if not res.success:
                    res = world_actions.harvest(self.world_state)
            else:
                res = world_actions.water(self.world_state, plot_id=self._target_plot_id)
                if not res.success:
                    res = world_actions.water(self.world_state)
            if res.success:
                self._batch_done_count += 1
                if self.on_claim_next_resource is not None:
                    has_next, next_info, _ = self.on_claim_next_resource(self, "harvest_farm")
                    if has_next and next_info is not None:
                        next_pid, next_mode = next_info
                        self._target_plot_id = next_pid
                        self.current_params["mode"] = next_mode
                        self.current_params["plot_id"] = next_pid
                        self._task_elapsed = 0.0
                        return
            msg = (
                f"Panen/siram selesai ({self._batch_done_count} petak)!"
                if res.success and self._batch_done_count > 1
                else res.message
            )
            self._finish_task(res.success, msg, clock)

    def _step_gather_resource(self, dt: float, clock: Optional[Any], game_map: Any):
        res_kind = str(self.current_params.get("resource") or "wood").lower()
        loc_key, _ = _RESOURCE_TARGETS.get(res_kind, ("forest_wood", "tree_wood"))
        locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
        dest = locs.get(loc_key, (1488.0, 592.0))
        target = (float(dest[0]), float(dest[1]))
        dist = self._move_toward(target, dt, game_map, speed=150.0, repath_interval=2.5)
        if dist <= 40.0 or self._task_elapsed >= 20.0:
            if res_kind == "wood":
                res = world_actions.chop_wood(self.world_state)
            elif res_kind == "rock":
                res = world_actions.mine_rock(self.world_state)
            elif res_kind == "fish":
                res = world_actions.fish(self.world_state, spot_id=0)
            elif res_kind == "egg":
                res = world_actions.collect_egg(self.world_state)
            elif res_kind == "milk":
                res = world_actions.collect_milk(self.world_state)
            else:
                res = world_actions.chop_wood(self.world_state)
            self._finish_task(res.success, res.message, clock)

    def _step_craft_key(self, dt: float, clock: Optional[Any], game_map: Any):
        locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
        dest = locs.get("workshop", (1504.0, 944.0))
        target = (float(dest[0]), float(dest[1]))
        dist = self._move_toward(target, dt, game_map, speed=150.0, repath_interval=2.5)
        if dist <= 40.0 or self._task_elapsed >= 20.0:
            res = world_actions.craft_key(self.world_state)
            self._finish_task(res.success, res.message, clock)

    def _step_sell_item(self, dt: float, clock: Optional[Any], game_map: Any):
        shop_pos = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {})).get("shop", (1600.0, 944.0))
        target = (float(shop_pos[0]) - 24.0, float(shop_pos[1]) + 28.0)
        dist = self._move_toward(target, dt, game_map, speed=150.0, repath_interval=2.5)
        if dist <= 36.0 or self._task_elapsed >= 20.0:
            item_id = str(self.current_params.get("item_id", ""))
            count = int(self.current_params.get("count", 1))
            res = world_actions.sell(self.world_state, item_id, count)
            self._finish_task(res.success, res.message, clock)

    def _step_plant_crop(self, dt: float, clock: Optional[Any], game_map: Any):
        farm_pos = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {})).get("farm", (1056.0, 768.0))
        target = (float(farm_pos[0]), float(farm_pos[1]))
        plots = getattr(getattr(self.world_state, "farm", None), "plots", [])
        if self._target_plot_id is not None and plots:
            plot_obj = next((p for p in plots if getattr(p, "plot_id", None) == self._target_plot_id), None)
            if plot_obj is not None and hasattr(plot_obj, "x") and hasattr(plot_obj, "y"):
                cand = (float(plot_obj.x), float(plot_obj.y))
                if game_map is None or not hasattr(game_map, "can_stand") or self._has_astar_route(cand, game_map):
                    target = cand
        dist = self._move_toward(target, dt, game_map, speed=150.0, repath_interval=2.5)
        if dist <= 40.0 or self._task_elapsed >= 20.0:
            crop_type = str(self.current_params.get("crop", "radish"))
            res = world_actions.plant(self.world_state, crop_type=crop_type, plot_id=self._target_plot_id)
            if not res.success:
                res = world_actions.plant(self.world_state, crop_type=crop_type)
            self._finish_task(res.success, res.message, clock)

    def _step_go_to(self, dt: float, clock: Optional[Any], game_map: Any):
        loc = str(self.current_params.get("location", "workshop"))
        locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
        dest = locs.get(loc, (1504.0, 944.0))
        target = (float(dest[0]), float(dest[1]))
        dist = self._move_toward(target, dt, game_map, speed=150.0, repath_interval=2.5)
        if dist <= 40.0 or self._task_elapsed >= 20.0:
            self.follow_mode = False
            self._finish_task(True, f"Tiba di lokasi '{loc}'.", clock)

    def _step_heal_player(self, dt: float, clock: Optional[Any], game_map: Any):
        if self.hero is None:
            self._finish_task(False, "Hero tidak ditemukan.", clock)
            return
        target = (float(self.hero.px) + self.follow_offset[0], float(self.hero.py) + self.follow_offset[1])
        dist = self._move_toward(target, dt, game_map, speed=155.0, repath_interval=1.5)
        if dist <= 48.0 or self._task_elapsed >= 12.0:
            inv = getattr(self.world_state, "inventory", None)
            if inv is None or inv.get_item_count("potion_red") <= 0:
                self._finish_task(False, "Health Potion habis di tas.", clock)
                return
            hp = float(getattr(self.hero, "hp", 100))
            max_hp = float(getattr(self.hero, "max_hp", 100))
            if hp >= max_hp:
                self._finish_task(False, "HP Hero sudah penuh.", clock)
                return
            inv.remove_item("potion_red", 1)
            new_hp = min(max_hp, hp + 30.0)
            self.hero.hp = new_hp
            self._finish_task(True, f"Memberikan Health Potion (+30 HP -> {int(new_hp)}/{int(max_hp)}).", clock)

    def _step_craft_potion(self, dt: float, clock: Optional[Any], game_map: Any):
        locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
        dest = locs.get("workshop", (1504.0, 944.0))
        target = (float(dest[0]), float(dest[1]))
        dist = self._move_toward(target, dt, game_map, speed=150.0, repath_interval=2.5)
        if dist <= 40.0 or self._task_elapsed >= 20.0:
            res = world_actions.craft_potion(self.world_state)
            self._finish_task(res.success, res.message, clock)

    def update(
        self,
        dt: float,
        clock: Optional[Any] = None,
        hero: Any = None,
        game_map: Any = None,
        goblins: Optional[List[Any]] = None,
        vfx_effects: Optional[List[Any]] = None,
    ):
        dt = min(float(dt), 0.1)
        if hero is not None:
            self.hero = hero
        if goblins is not None:
            self._last_goblins = goblins
        if game_map is not None:
            self._last_game_map = game_map

        self.anim_timer += dt
        if self._repath_timer > 0.0:
            self._repath_timer = max(0.0, self._repath_timer - dt)
        if self.attack_cooldown > 0.0:
            self.attack_cooldown = max(0.0, self.attack_cooldown - dt)
        if self.attack_swing_timer > 0.0:
            self.attack_swing_timer = max(0.0, self.attack_swing_timer - dt)
            self.anim_state = "attack"
        if self.expression_timer > 0.0:
            self.expression_timer -= dt
            if self.expression_timer <= 0.0:
                self.expression = ExpressionIcon.IDLE
        _npc_advance_speech(self, dt, clock=clock)

        if self.status == "EXECUTING":
            self._task_elapsed += dt
            sk = self.current_skill
            if sk == "buy_item":
                self._step_buy_item(dt, clock, game_map)
            elif sk == "hunt_goblin":
                self._step_hunt_goblin(dt, clock, game_map, goblins, vfx_effects)
            elif sk == "harvest_farm":
                self._step_harvest_farm(dt, clock, game_map)
            elif sk == "gather_resource":
                self._step_gather_resource(dt, clock, game_map)
            elif sk == "craft_key":
                self._step_craft_key(dt, clock, game_map)
            elif sk == "sell_item":
                self._step_sell_item(dt, clock, game_map)
            elif sk == "plant_crop":
                self._step_plant_crop(dt, clock, game_map)
            elif sk == "craft_potion":
                self._step_craft_potion(dt, clock, game_map)
            elif sk == "stay_put":
                self.follow_mode = False
                self.current_path = []
                self._finish_task(True, "Berhenti di tempat (tidak mengikuti pemain).", clock)
            elif sk == "go_to":
                self._step_go_to(dt, clock, game_map)
            elif sk == "heal_player":
                self._step_heal_player(dt, clock, game_map)
            elif sk == "follow_player":
                if self.hero is None:
                    self._finish_task(True, "Siap mendampingi!", clock)
                else:
                    target = (float(self.hero.px) + self.follow_offset[0], float(self.hero.py) + self.follow_offset[1])
                    dist = self._move_toward(target, dt, game_map, speed=130.0)
                    if dist <= 40.0 or self._task_elapsed >= 8.0:
                        self._finish_task(True, "Siap di samping pemain!", clock)
            else:
                self._finish_task(False, f"Skill '{sk}' tidak dikenal.", clock)
            return

        # Idle: ikuti hero pelan bila mode kawal aktif & hero menjauh cukup jauh di dunia game
        if self.attack_swing_timer <= 0.0:
            self.anim_state = "idle"
        if self.follow_mode and self.hero is not None and game_map is not None:
            tx = float(self.hero.px) + self.follow_offset[0]
            ty = float(self.hero.py) + self.follow_offset[1]
            dist_h = math.hypot(tx - self.px, ty - self.py)
            if dist_h > 100.0:
                self._move_toward((tx, ty), dt, game_map, speed=110.0)

    def draw(
        self,
        screen: Any,
        render_cam: Tuple[int, int],
        time: float = 0.0,
        max_right: Optional[int] = None,
        defer_speech: bool = False,
        occupied_rects: Optional[List[Any]] = None,
    ):
        from hero_sprite import HeroSpriteManager

        hsm = HeroSpriteManager.get_instance()
        act = self.anim_state if self.anim_state in ("idle", "walk", "attack") else "idle"
        frames = hsm.get_npc_world_frames(act, hair_style=self.hair_style, hair_color=self.hair_color)
        if not frames:
            frames = hsm.get_npc_world_frames("idle", hair_style=self.hair_style, hair_color=self.hair_color)
        if not frames:
            return

        cam_x, cam_y = render_cam
        if act == "attack":
            prog = 1.0 - (self.attack_swing_timer / 0.42) if self.attack_swing_timer > 0 else 0.0
            f_idx = min(len(frames) - 1, max(0, int(prog * len(frames))))
        else:
            f_idx = int((self.anim_timer or time) * 7.0) % len(frames)

        frame_surf = frames[f_idx]
        if self.facing == "left":
            frame_surf = pygame.transform.flip(frame_surf, True, False)

        px = int(self.px - cam_x)
        py = int(self.py - cam_y)
        ts = config.TILE_SIZE
        screen.blit(_get_npc_shadow_surf(), (px + 2, py + ts - 12))
        rect = frame_surf.get_rect(midbottom=(px + ts // 2, py + ts - 4))
        screen.blit(frame_surf, rect)

        draw_x = px - 24
        draw_y = py - 42
        name_surf = _get_npc_name_surf(self.name, self.name_color)
        name_rect = pygame.Rect(
            draw_x + 24 - name_surf.get_width() // 2,
            draw_y - 12,
            name_surf.get_width(),
            name_surf.get_height(),
        )
        if not (occupied_rects and any(name_rect.colliderect(r) for r in occupied_rects)):
            screen.blit(name_surf, name_rect.topleft)

        if getattr(self, "speech_text", None):
            if not defer_speech:
                draw_speech_bubble(screen, self.speech_text, draw_x + 24, draw_y - 24, max_right=max_right)
        elif getattr(self, "expression", None) and self.expression != "idle":
            from asset_catalog import get_asset_catalog

            cat = get_asset_catalog()
            expr_surf = cat.get_image(f"UI/expression_{self.expression}.png")
            if expr_surf is not None:
                ex_rect = pygame.Rect(
                    draw_x + 24 - expr_surf.get_width() // 2,
                    draw_y - 28,
                    expr_surf.get_width(),
                    expr_surf.get_height(),
                )
                if not (occupied_rects and any(ex_rect.colliderect(r) for r in occupied_rects)):
                    screen.blit(expr_surf, ex_rect.topleft)

