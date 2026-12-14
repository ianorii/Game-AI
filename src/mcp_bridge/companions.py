"""
src/mcp_bridge/companions.py - Koordinator MAS untuk 2 Asisten Pemain (Diki & Dipi).

Aktif pada mode `--companions`. Menjaga NPC desa (Pak Tani, Kang Penggiling,
Penjaga Toko) tetap menggunakan automated planning (HTN) lokal tanpa LLM,
serta mengatur koordinasi, klaim order, lock sumber daya, komunikasi
INFO/REQUEST, balasan templat harness, dan fault tolerance antara Diki & Dipi.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from mcp_bridge.config import (
    BRIDGE_CONFIG,
    COMPANION_ROLES,
    ROLE_DISPLAY_NAMES,
    ROLE_SKILLS,
    VALID_COMPANION_INTENTS,
)
from multiagent.board import MessageBoard
from multiagent.ledger import TaskLedger
from planning.companion import get_goblin_id, resolve_location_name, resolve_sell_item_id, resolve_shop_item_id

GOBLIN_THREAT_RADIUS: float = 380.0


def _goblin_area_label(x: float, y: float) -> str:
    """Klasifikasikan koordinat goblin menjadi nama area peta yang terbaca LLM."""
    if x >= 1750 and y >= 1000:
        return "pantai (pesisir tenggara)"
    if x >= 2000 and y < 1000:
        return "selat timur"
    if x >= 1650 and y < 650:
        return "bukit domba timur laut"
    if 900 <= x < 1750 and y >= 1050:
        return "area makam selatan"
    if x < 900 and y < 620:
        return "ladang barat laut"
    if x < 900 and y >= 620:
        return "jembatan barat"
    return "sekitar desa"


class _NoopPriceWar:
    """Stub kompatibilitas ringan agar UI atau helper lama aman membaca atribut price_war."""

    def __init__(self):
        self.active = False
        self.history: List[Any] = []
        self.cumulative_payoffs: Dict[str, int] = {}
        self._committed: Dict[str, str] = {}

    def stop(self):
        self.active = False


class CompanionContractManager:
    """Koordinator MAS terpadu untuk Diki (`diki`) & Dipi (`dipi`) tanpa LLM pada NPC desa."""

    is_companions_mode: bool = True

    def __init__(
        self,
        diki_npc: Any,
        dipi_npc: Any,
        world_state: Any,
        clock: Any = None,
        *,
        farmer_npc: Any = None,
        miller_npc: Any = None,
        shopkeeper_npc: Any = None,
        on_log: Optional[Callable[[str, tuple], None]] = None,
    ):
        self.diki_npc = diki_npc
        self.dipi_npc = dipi_npc
        self.farmer_npc = farmer_npc
        self.miller_npc = miller_npc
        self.shopkeeper_npc = shopkeeper_npc
        self.world_state = world_state
        self.clock = clock
        self.on_log = on_log

        self.board = MessageBoard()
        self.ledger = TaskLedger()
        self.price_war = _NoopPriceWar()
        self.log_ring: Deque[Dict[str, Any]] = deque(maxlen=int(BRIDGE_CONFIG["LOG_RING"]))
        self._log_lock = threading.Lock()
        self._orders_lock = threading.Lock()
        self._bridge_sync: Optional[Callable[[bool], None]] = None

        self.state: str = "RUNNING"
        self._phase: str = "READY"
        self.current_batch: int = 0
        self.seq: int = 0
        self.task_sources: Dict[str, str] = {}

        self._orders: List[Dict[str, Any]] = []
        self._next_order_id: int = 1
        self._player_msg_ids: set[int] = set()
        self._last_player_say_wall: float = -999.0
        self._running_order_by_role: Dict[str, Optional[int]] = {"diki": None, "dipi": None}
        self._running_claim_by_role: Dict[str, Optional[Tuple[int, str]]] = {"diki": None, "dipi": None}
        self._msg_intents: Dict[int, Optional[str]] = {}
        self._wake_req_seq: Dict[str, int] = {"diki": 0, "dipi": 0}
        self._conn_probe: Optional[Callable[[], Dict[str, bool]]] = None
        self._started_wall: float = time.monotonic()
        self.multi_step_orders: bool = False

        self._attach_hooks()

    def toggle_multi_step_orders(self) -> bool:
        """Ganti mode eksekusi order antara 1-Skill (hemat) dan Multi-Step (tanpa batasan)."""
        self.multi_step_orders = not self.multi_step_orders
        self._bump_seq()
        if self._bridge_sync is not None:
            self._bridge_sync(False)
        return self.multi_step_orders

    def active_roles(self) -> Tuple[str, ...]:
        return COMPANION_ROLES

    def sim_time(self) -> float:
        if self.clock is None:
            return 0.0
        return float(getattr(self.clock, "elapsed", 0.0))

    def _bump_seq(self):
        self.seq += 1

    @staticmethod
    def _peer_of(role: str) -> str:
        return "dipi" if role == "diki" else "diki"

    def get_npc_for_role(self, role: str) -> Any:
        if role == "diki":
            return self.diki_npc
        if role == "dipi":
            return self.dipi_npc
        if role == "farmer":
            return self.farmer_npc
        if role == "miller":
            return self.miller_npc
        if role == "shopkeeper":
            return self.shopkeeper_npc
        return None

    def _attach_hooks(self):
        for role, npc_obj in (("diki", self.diki_npc), ("dipi", self.dipi_npc)):
            if npc_obj is None:
                continue
            npc_obj.role = role
            npc_obj._speech_clock = self.clock
            npc_obj.on_task_complete = self._on_companion_task_complete
            npc_obj.on_claim_next_resource = self._claim_next_resource

        # Pastikan NPC desa berjalan otonom penuh via HTN lokal tanpa LLM.
        for v_npc in (self.farmer_npc, self.miller_npc):
            if v_npc is not None:
                v_npc.llm_controlled = False
                v_npc.lock_manager = self.ledger
        if self.shopkeeper_npc is not None:
            self.shopkeeper_npc._speech_clock = self.clock

    def start(self):
        """Pastikan mode siap menerima order (konsisten dengan tombol Reset/Mulai)."""
        self.state = "RUNNING"
        self._phase = "READY"
        self._bump_seq()
        if self._bridge_sync is not None:
            self._bridge_sync(False)

    def reset_all(self):
        """Bersihkan order, lock, papan pesan, log, dan kembalikan asisten ke IDLE."""
        if self._bridge_sync is not None:
            self._bridge_sync(True)
        self.board.clear()
        self.ledger.clear()
        with self._log_lock:
            self.log_ring.clear()
        with self._orders_lock:
            self._orders.clear()
            self._next_order_id = 1
        self._player_msg_ids.clear()
        self._msg_intents.clear()
        self._running_order_by_role = {"diki": None, "dipi": None}
        self._running_claim_by_role = {"diki": None, "dipi": None}
        self._wake_req_seq = {"diki": 0, "dipi": 0}
        self._last_player_say_wall = -999.0
        self._started_wall = time.monotonic()

        for npc_obj in (self.diki_npc, self.dipi_npc):
            if npc_obj is None:
                continue
            npc_obj.status = "IDLE"
            npc_obj.current_skill = None
            npc_obj.current_params = {}
            npc_obj.active_operator_queue = []
            npc_obj.current_path = []
            npc_obj._target_goblin = None
            npc_obj._target_plot_id = None
            npc_obj._task_elapsed = 0.0
            npc_obj.follow_mode = True
            if hasattr(npc_obj, "clear_speech"):
                npc_obj.clear_speech()

        self.state = "RUNNING"
        self._phase = "READY"
        self._bump_seq()
        if self._bridge_sync is not None:
            self._bridge_sync(False)

    def record_log(
        self,
        role: str,
        tool: str,
        reason: str,
        ok: bool,
        error_type: Optional[str] = None,
        source: str = "agent",
        display_text: Optional[str] = None,
    ):
        entry = {
            "t_sim": round(self.sim_time(), 2),
            "role": role,
            "tool": tool,
            "reason": reason,
            "ok": bool(ok),
            "error_type": error_type,
            "source": source,
            "display_text": display_text,
        }
        with self._log_lock:
            self.log_ring.append(entry)

    def get_logs(self) -> List[Dict[str, Any]]:
        with self._log_lock:
            return list(self.log_ring)

    def _is_role_connected(self, role: str) -> Optional[bool]:
        if self._conn_probe is None:
            return None
        try:
            conn = self._conn_probe()
            return bool(conn.get(role, False))
        except Exception:
            return None

    def mark_role_offline(self, role: str):
        """Lepas seluruh lock milik peran yang offline agar rekan tidak deadlock."""
        if role not in COMPANION_ROLES:
            return
        dname = ROLE_DISPLAY_NAMES[role]
        self.ledger.release_all_for(dname)
        changed = False
        with self._orders_lock:
            for order in self._orders:
                st = order["status_by_role"].get(role)
                if st in ("OPEN", "RUNNING", "BLOCKED"):
                    order["status_by_role"][role] = "FAILED"
                    order["offline_notified"].add(role)
                    changed = True
                for ck in [k for k, v in order["claims"].items() if v.get("role") == role and v.get("status") != "DONE"]:
                    del order["claims"][ck]
                    changed = True
        if changed:
            self._bump_seq()
            if self._bridge_sync is not None:
                self._bridge_sync(False)

    def player_say(self, text: str) -> Dict[str, Any]:
        """Parse perintah PEMAIN (@diki/@dipi/@a1/@a2/@asisten1/@asisten2/@semua) dan buat order."""
        raw = "" if text is None else str(text).strip()
        max_chars = int(BRIDGE_CONFIG["MSG_MAX_CHARS"])
        if len(raw) > max_chars:
            self.record_log("player", "player_say", raw[:60], False, "message_too_long", source="player")
            return {"ok": False, "target": None, "error_type": "message_too_long", "error": f"Maksimal {max_chars} karakter."}

        match = re.match(
            r"^@(diki|dipi|a1|a2|asisten1|asisten2|semua)(?:\s+(.*)|$)",
            raw,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if match:
            tag = match.group(1).lower()
            body = (match.group(2) or "").strip()
            if tag in ("diki", "a1", "asisten1"):
                targets: Tuple[str, ...] = ("diki",)
                target_label = "Diki"
            elif tag in ("dipi", "a2", "asisten2"):
                targets = ("dipi",)
                target_label = "Dipi"
            else:
                targets = ("diki", "dipi")
                target_label = "ALL"
        else:
            targets = ("diki", "dipi")
            target_label = "ALL"
            body = raw

        if not body:
            self.record_log("player", "player_say", "", False, "empty_message", source="player")
            return {"ok": False, "target": target_label, "error_type": "empty_message", "error": "Pesan kosong ditolak."}

        now_wall = time.monotonic()
        cooldown = float(BRIDGE_CONFIG["PLAYER_CHAT_COOLDOWN"])
        if (now_wall - self._last_player_say_wall) < cooldown:
            self.record_log("player", "player_say", body[:60], False, "cooldown", source="player")
            return {"ok": False, "target": target_label, "error_type": "cooldown", "error": f"Tunggu cooldown {cooldown:.0f} detik."}

        max_unread = int(BRIDGE_CONFIG["PLAYER_CHAT_MAX_UNREAD"])
        conn_map = self._conn_probe() if self._conn_probe is not None else {}
        with self._orders_lock:
            for r in targets:
                # Hitung antrean belum terbaca hanya untuk host yang aktif agar target offline tidak memblokir @semua
                if conn_map and not conn_map.get(r, False):
                    continue
                unread_count = sum(
                    1 for o in self._player_orders_unlocked()
                    if r in o["unread_by"] and o["status_by_role"].get(r) in ("OPEN", "BLOCKED")
                )
                if unread_count >= max_unread:
                    self.record_log("player", "player_say", body[:60], False, "queue_full", source="player")
                    return {
                        "ok": False,
                        "target": target_label,
                        "error_type": "queue_full",
                        "error": f"Antrean pesan untuk {ROLE_DISPLAY_NAMES[r]} penuh (maks {max_unread}).",
                    }

            order_id = self._next_order_id
            self._next_order_id += 1
            order = {
                "id": order_id,
                "text": body,
                "targets": list(targets),
                "target_label": target_label,
                "status_by_role": {r: "OPEN" for r in targets},
                "active_skill_by_role": {},
                "steps_done_by_role": {r: 0 for r in targets},
                "claims": {},
                "unread_by": set(targets),
                "replied_by": set(),
                "peer_msg_count": 0,
                "created_sim": self.sim_time(),
                "created_wall": now_wall,
                "offline_notified": set(),
            }
            self._orders.append(order)

        posted = self.board.post(
            sender="PEMAIN",
            recipient=target_label,
            msg_type="PLAYER_ORDER",
            content=body,
            sim_time=self.sim_time(),
            trusted=True,
        )
        self._player_msg_ids.add(posted.msg_id)
        self._last_player_say_wall = now_wall
        self._bump_seq()

        for r in targets:
            npc_obj = self.get_npc_for_role(r)
            if npc_obj is not None:
                npc_obj.expression = "chat"
                npc_obj.expression_timer = 2.5

        short_tgt = "SEMUA" if target_label == "ALL" else target_label
        self.record_log(
            "player",
            "player_say",
            body,
            True,
            None,
            source="player",
            display_text=f"PEMAIN -> {short_tgt}: {body}",
        )
        if self._bridge_sync is not None:
            self._bridge_sync(False)
        return {"ok": True, "target": target_label, "targets": list(targets), "order_id": order_id, "error_type": None}

    def _player_orders_unlocked(self) -> List[Dict[str, Any]]:
        return self._orders

    def mark_player_orders_read(self, role: str, order_ids: List[int]):
        if not order_ids:
            return
        id_set = set(order_ids)
        with self._orders_lock:
            for order in self._orders:
                if order["id"] in id_set:
                    order["unread_by"].discard(role)

    def _resolve_order_for_role(self, role: str, req_order_id: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        with self._orders_lock:
            if req_order_id is not None:
                try:
                    oid = int(req_order_id)
                    return next((o for o in self._orders if o["id"] == oid and role in o["targets"]), None)
                except (TypeError, ValueError):
                    return None
            for o in reversed(self._orders):
                if role in o["targets"] and o["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    return o
            for o in reversed(self._orders):
                if role in o["targets"]:
                    return o
            return None

    def _locked_goblins_by_other(self, self_role: str) -> Dict[str, str]:
        self_name = ROLE_DISPLAY_NAMES[self_role]
        out: Dict[str, str] = {}
        for lock_k, lk in self.ledger.locks.items():
            if lock_k.startswith("target:") and lk.holder != self_name:
                out[lock_k[len("target:"):]] = lk.holder
        return out

    def _locked_plots_by_other(self, self_role: str) -> Dict[int, str]:
        self_name = ROLE_DISPLAY_NAMES[self_role]
        out: Dict[int, str] = {}
        for lock_k, lk in self.ledger.locks.items():
            if lock_k.startswith("plot:") and lk.holder != self_name:
                raw_id = lock_k[len("plot:"):]
                if raw_id.isdigit():
                    out[int(raw_id)] = lk.holder
        return out

    def trigger_run_skill(
        self,
        role: str,
        skill_name: str,
        reason: str,
        source: str = "agent",
        params: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str, Optional[str]]:
        """Jalankan skill asisten dengan klaim per-order, lock sumber daya, dan anti-dobel."""
        if role not in COMPANION_ROLES:
            return False, f"Peran '{role}' tidak valid pada mode --companions.", "unknown_role"
        if skill_name not in ROLE_SKILLS.get(role, ()):
            return False, f"Skill '{skill_name}' tidak diizinkan untuk {role}.", "skill_not_allowed"

        npc_obj = self.get_npc_for_role(role)
        if npc_obj is None:
            return False, f"NPC untuk '{role}' tidak tersedia.", "npc_missing"

        payload = dict(params or {})
        dname = ROLE_DISPLAY_NAMES[role]
        sim_t = self.sim_time()
        order = self._resolve_order_for_role(role, payload.get("order_id"))

        # Cek sibuk: jika masih EXECUTING -> tandai order OPEN menjadi BLOCKED dan tolak dengan 'busy'
        if npc_obj.status != "IDLE" or npc_obj.active_operator_queue:
            if order is not None and order["status_by_role"].get(role) == "OPEN":
                order["status_by_role"][role] = "BLOCKED"
                self._bump_seq()
            return False, f"{dname} sedang menjalankan '{npc_obj.current_skill or npc_obj.status}'.", "busy"

        acquired_locks: List[str] = []
        claim_key: Optional[str] = None
        clean_params: Dict[str, Any] = {}

        if skill_name == "buy_item":
            shop = getattr(self.world_state, "shop", None)
            if shop is None:
                return False, "Toko tidak tersedia.", "skill_failed"
            raw_item = payload.get("item_id") or payload.get("item")
            resolved = resolve_shop_item_id(raw_item, shop.catalog)
            if not resolved:
                sample = ", ".join(list(shop.catalog.keys())[:6])
                return False, f"Item '{raw_item}' tidak ada di toko (contoh: {sample}).", "skill_failed"
            raw_count = payload.get("count") if payload.get("count") is not None else payload.get("qty")
            count = max(1, min(5, int(raw_count or 1)))
            claim_key = f"buy:{resolved}"

            # Dedupe per (order_id, buy:<item>) agar @semua tidak beli item sama 2x
            if order is not None:
                existing = order["claims"].get(claim_key)
                if existing is not None:
                    holder = str(existing.get("holder", "rekan"))
                    if order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                        order["status_by_role"][role] = "DONE"
                        self._bump_seq()
                    return False, f"Pembelian {resolved} untuk order #{order['id']} sudah diklaim {holder}.", "already_claimed"

            lock_ok, lock_msg = self.ledger.acquire_lock("koin", dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, lock_msg, "already_claimed"
            acquired_locks.append("koin")

            can_ok, can_msg = shop.can_buy(
                resolved,
                count,
                getattr(self.world_state, "coins", 0),
                self.world_state.inventory,
            )
            if not can_ok:
                for lk in acquired_locks:
                    self.ledger.release_lock(lk, dname)
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "FAILED"
                    self._bump_seq()
                err_code = "insufficient_coins" if "koin" in can_msg.lower() else "skill_failed"
                return False, can_msg, err_code
            clean_params = {"item_id": resolved, "count": count}

        elif skill_name == "hunt_goblin":
            all_gobs = list(getattr(npc_obj, "_last_goblins", None) or ())
            alive_gobs = [
                g for g in all_gobs
                if getattr(g, "alive", False) and getattr(g, "state", "") != getattr(g, "STATE_DEAD", "DEAD")
            ]
            if not alive_gobs:
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "FAILED"
                    self._bump_seq()
                return False, "Tidak ada goblin hidup di peta.", "no_free_target"

            peer_locked = self._locked_goblins_by_other(role)
            req_tid = str(payload.get("target_id")).strip() if payload.get("target_id") else None
            free_ids = [get_goblin_id(g, all_gobs) for g in alive_gobs if get_goblin_id(g, all_gobs) not in peer_locked]

            if req_tid and req_tid in peer_locked:
                holder = peer_locked[req_tid]
                return (
                    False,
                    f"Target {req_tid} sudah diklaim {holder}. Target bebas: {free_ids}",
                    "already_claimed",
                )

            gob = npc_obj._pick_goblin(
                all_gobs,
                payload.get("target"),
                game_map=getattr(npc_obj, "_last_game_map", None),
                target_id=req_tid,
                exclude_ids=list(peer_locked.keys()),
            )
            if gob is None:
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "DONE"
                    self._bump_seq()
                return False, "Tidak ada goblin bebas; semua goblin hidup sedang ditargetkan rekan.", "no_free_target"

            chosen_tid = get_goblin_id(gob, all_gobs)
            lock_name = f"target:{chosen_tid}"
            lock_ok, lock_msg = self.ledger.acquire_lock(lock_name, dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, lock_msg, "already_claimed"
            acquired_locks.append(lock_name)
            claim_key = lock_name
            clean_params = {"target": payload.get("target") or "nearest", "target_id": chosen_tid}

        elif skill_name == "harvest_farm":
            plots = getattr(getattr(self.world_state, "farm", None), "plots", [])
            peer_plots = self._locked_plots_by_other(role)
            ready_plots = [
                p for p in plots
                if p.is_mature or (p.crop_type is not None and not p.is_watered and not p.is_mature)
            ]
            free_plots = [p for p in ready_plots if p.plot_id not in peer_plots]
            if not ready_plots:
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "FAILED"
                    self._bump_seq()
                return False, "Belum ada tanaman matang atau petak kering.", "skill_failed"

            if not free_plots:
                holder = next(iter(peer_plots.values()), "rekan")
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "DONE"
                    self._bump_seq()
                return False, f"Seluruh petak ladang siap panen sudah diklaim {holder}.", "already_claimed"

            # Bila hanya 1 petak siap atau order sudah memiliki klaim harvest -> cegah panen ganda
            if order is not None:
                existing_h = order["claims"].get("harvest")
                if existing_h is not None and len(free_plots) <= 0:
                    return False, f"Panen ladang untuk order #{order['id']} sudah diklaim {existing_h.get('holder')}.", "already_claimed"
                # Jika hanya 1 petak siap pada saat order dibuat dan peer sudah mengklaimnya:
                if existing_h is not None and len(ready_plots) <= 1:
                    if order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                        order["status_by_role"][role] = "DONE"
                        self._bump_seq()
                    return False, f"Panen ladang untuk order #{order['id']} sudah diklaim {existing_h.get('holder')}.", "already_claimed"

            chosen_pid = free_plots[0].plot_id
            lock_name = f"plot:{chosen_pid}"
            lock_ok, lock_msg = self.ledger.acquire_lock(lock_name, dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, lock_msg, "already_claimed"
            acquired_locks.append(lock_name)
            claim_key = "harvest" if len(ready_plots) <= 1 else lock_name
            clean_params = {"plot_id": chosen_pid, "exclude_plot_ids": list(peer_plots.keys())}

        elif skill_name == "gather_resource":
            req_res = str(payload.get("resource") or payload.get("target") or "auto").strip().lower()
            alias_map = {
                "kayu": "wood", "pohon": "wood", "tebang": "wood", "wood": "wood",
                "batu": "rock", "tambang": "rock", "stone": "rock", "rock": "rock",
                "ikan": "fish", "pancing": "fish", "mancing": "fish", "fish": "fish",
                "telur": "egg", "ayam": "egg", "egg": "egg",
                "susu": "milk", "sapi": "milk", "milk": "milk",
            }
            cds = getattr(self.world_state, "cooldowns", {}) or {}
            cd_keys = {"wood": "tree_wood", "rock": "rock_mining", "fish": "fishing", "egg": "chicken_egg", "milk": "cow_milk"}
            peer_res_locks = {
                k.split(":", 1)[1]: lk.holder
                for k, lk in self.ledger.locks.items()
                if k.startswith("gather:") and lk.holder != dname
            }
            chosen_res = alias_map.get(req_res)
            if chosen_res is None:
                for cand in ("wood", "rock", "fish", "egg", "milk"):
                    if cand not in peer_res_locks and float(cds.get(cd_keys[cand], 0.0) or 0.0) <= 0.0:
                        chosen_res = cand
                        break
                if chosen_res is None:
                    avail = [c for c in ("wood", "rock", "fish", "egg", "milk") if c not in peer_res_locks]
                    chosen_res = avail[0] if avail else "fish"
            elif chosen_res in peer_res_locks:
                return False, f"Sumber daya {chosen_res} sedang diambil {peer_res_locks[chosen_res]}.", "already_claimed"

            lock_name = f"gather:{chosen_res}"
            lock_ok, lock_msg = self.ledger.acquire_lock(lock_name, dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, lock_msg, "already_claimed"
            acquired_locks.append(lock_name)
            claim_key = lock_name
            clean_params = {"resource": chosen_res, "exclude_resources": list(peer_res_locks.keys())}

        elif skill_name == "craft_key":
            inv = getattr(self.world_state, "inventory", None)
            if inv is None:
                return False, "Inventori tidak tersedia.", "skill_failed"
            if inv.has_item("gate_key", 1) or inv.has_item("key", 1):
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "DONE"
                    self._bump_seq()
                return False, "Kunci Bos sudah ada di inventori.", "skill_failed"
            if not inv.has_item("wood", 1) or not inv.has_item("rock", 1):
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "FAILED"
                    self._bump_seq()
                return False, "Bahan kurang! Butuh 1x wood dan 1x rock.", "skill_failed"
            claim_key = "craft:gate_key"
            if order is not None:
                existing = order["claims"].get(claim_key)
                if existing is not None:
                    holder = str(existing.get("holder", "rekan"))
                    if order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                        order["status_by_role"][role] = "DONE"
                        self._bump_seq()
                    return False, f"Penempaan Kunci Bos untuk order #{order['id']} sudah diklaim {holder}.", "already_claimed"
            lock_ok, lock_msg = self.ledger.acquire_lock(claim_key, dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, lock_msg, "already_claimed"
            acquired_locks.append(claim_key)
            clean_params = {}

        elif skill_name == "sell_item":
            shop = getattr(self.world_state, "shop", None)
            if shop is None:
                return False, "Toko tidak tersedia.", "skill_failed"
            raw_item = payload.get("item_id") or payload.get("item")
            resolved = resolve_sell_item_id(raw_item, getattr(shop, "sell_prices", {}))
            if not resolved:
                sample = ", ".join(list(getattr(shop, "sell_prices", {}).keys())[:6])
                return False, f"Item '{raw_item}' tidak bisa dijual (contoh: {sample}).", "skill_failed"
            raw_count = payload.get("count") if payload.get("count") is not None else payload.get("qty")
            count = max(1, min(5, int(raw_count or 1)))
            claim_key = f"sell:{resolved}"
            if order is not None and order["claims"].get(claim_key) is not None:
                holder = str(order["claims"][claim_key].get("holder", "rekan"))
                if order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "DONE"
                    self._bump_seq()
                return False, f"Penjualan {resolved} untuk order #{order['id']} sudah diklaim {holder}.", "already_claimed"
            can_ok, can_msg = shop.can_sell(resolved, count, self.world_state.inventory)
            if not can_ok:
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "FAILED"
                    self._bump_seq()
                return False, can_msg, "skill_failed"
            lock_ok, lock_msg = self.ledger.acquire_lock(claim_key, dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, lock_msg, "already_claimed"
            acquired_locks.append(claim_key)
            clean_params = {"item_id": resolved, "count": count}

        elif skill_name == "plant_crop":
            inv = getattr(self.world_state, "inventory", None)
            if inv is None:
                return False, "Inventori tidak tersedia.", "skill_failed"
            req_crop = str(payload.get("crop") or payload.get("target") or "auto").strip().lower()
            if req_crop in ("lobak", "radish", "seeds_radish"):
                crop_type = "radish"
            elif req_crop in ("gandum", "wheat", "seeds_wheat"):
                crop_type = "wheat"
            else:
                crop_type = "radish" if inv.has_item("seeds_radish", 1) else ("wheat" if inv.has_item("seeds_wheat", 1) else "radish")
            if not inv.has_item(f"seeds_{crop_type}", 1):
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "FAILED"
                    self._bump_seq()
                return False, f"Tidak memiliki seeds_{crop_type} di inventori.", "skill_failed"
            plots = getattr(getattr(self.world_state, "farm", None), "plots", [])
            peer_plots = self._locked_plots_by_other(role)
            free_empty = [p for p in plots if p.crop_type is None and p.plot_id not in peer_plots]
            if not free_empty:
                return False, "Tidak ada petak ladang kosong yang bebas.", "already_claimed"
            chosen_pid = free_empty[0].plot_id
            lock_name = f"plot:{chosen_pid}"
            lock_ok, lock_msg = self.ledger.acquire_lock(lock_name, dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, lock_msg, "already_claimed"
            acquired_locks.append(lock_name)
            claim_key = lock_name
            clean_params = {"crop": crop_type, "plot_id": chosen_pid, "exclude_plot_ids": list(peer_plots.keys())}

        elif skill_name == "craft_potion":
            inv = getattr(self.world_state, "inventory", None)
            if inv is None:
                return False, "Inventori tidak tersedia.", "skill_failed"
            if not inv.has_item("radish", 1) or not inv.has_item("bottle_empty", 1):
                if order is not None and order["status_by_role"].get(role) in ("OPEN", "BLOCKED"):
                    order["status_by_role"][role] = "FAILED"
                    self._bump_seq()
                return False, "Bahan kurang! Butuh 1x radish dan 1x bottle_empty.", "skill_failed"
            claim_key = "craft:potion_red"
            lock_ok, lock_msg = self.ledger.acquire_lock(claim_key, dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, lock_msg, "already_claimed"
            acquired_locks.append(claim_key)
            clean_params = {}

        elif skill_name == "go_to":
            loc = resolve_location_name(payload.get("location"))
            if not loc:
                return False, "Lokasi tidak dikenal. Gunakan: workshop, shop, farm, windmill, gate, boss, bed, spawn.", "invalid_args"
            claim_key = f"goto:{loc}:{role}"
            clean_params = {"location": loc}

        elif skill_name == "heal_player":
            inv = getattr(self.world_state, "inventory", None)
            if inv is None or inv.get_item_count("potion_red") <= 0:
                return False, "Tidak ada Health Potion (potion_red) di tas.", "skill_failed"
            hero = getattr(npc_obj, "hero", None)
            if hero is not None and float(getattr(hero, "hp", 100)) >= float(getattr(hero, "max_hp", 100)):
                return False, "HP Hero sudah penuh.", "skill_failed"
            claim_key = "heal:hero"
            if order is not None:
                existing_h = order["claims"].get(claim_key)
                if existing_h is not None and existing_h.get("holder") != dname:
                    return False, f"Heal Hero untuk order #{order['id']} sudah diklaim {existing_h.get('holder')}.", "already_claimed"
            ok_lock, lock_msg = self.ledger.acquire_lock(claim_key, dname, sim_t, ttl_sec=12.0)
            if not ok_lock:
                return False, lock_msg, "already_claimed"
            acquired_locks.append(claim_key)
            clean_params = {}

        else:  # follow_player / stay_put
            claim_key = f"stay:{role}" if skill_name == "stay_put" else f"follow:{role}"
            clean_params = {}

        ok, msg = npc_obj.set_goal(skill_name, self.clock, params=clean_params)
        if not ok:
            for lk in acquired_locks:
                self.ledger.release_lock(lk, dname)
            return False, msg, "skill_failed"

        if order is not None:
            order["status_by_role"][role] = "RUNNING"
            order["active_skill_by_role"][role] = skill_name
            if claim_key is not None:
                order["claims"][claim_key] = {"holder": dname, "role": role, "status": "RUNNING"}
                self._running_claim_by_role[role] = (order["id"], claim_key)
            self._running_order_by_role[role] = order["id"]
        else:
            self._running_order_by_role[role] = None
            self._running_claim_by_role[role] = None

        self._bump_seq()
        return True, "accepted", None

    def _claim_next_resource(self, npc_obj: Any, skill_name: str) -> Tuple[bool, Any, Optional[str]]:
        """Klaim otomatis resource bebas berikutnya (tanpa panggil LLM lagi) sampai seluruh peta selesai."""
        role = getattr(npc_obj, "role", None)
        if role not in COMPANION_ROLES:
            return False, None, None
        dname = ROLE_DISPLAY_NAMES[role]
        sim_t = self.sim_time()
        self.ledger.release_all_for(dname)

        if skill_name == "harvest_farm":
            plots = getattr(getattr(self.world_state, "farm", None), "plots", [])
            peer_plots = self._locked_plots_by_other(role)
            mature = [p for p in plots if p.is_mature and p.plot_id not in peer_plots]
            dry = [
                p for p in plots
                if p.crop_type is not None and not p.is_watered and not p.is_mature and p.plot_id not in peer_plots
            ]
            candidates = mature if mature else dry
            if not candidates:
                return False, None, None
            next_plot = candidates[0]
            next_mode = "harvest" if next_plot.is_mature else "water"
            lock_ok, _ = self.ledger.acquire_lock(f"plot:{next_plot.plot_id}", dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, None, None
            self._bump_seq()
            return True, (next_plot.plot_id, next_mode), None

        if skill_name == "hunt_goblin":
            all_gobs = list(getattr(npc_obj, "_last_goblins", None) or ())
            peer_locked = self._locked_goblins_by_other(role)
            hero_obj = getattr(npc_obj, "hero", None)
            far_ids = []
            for g in all_gobs:
                gid_cand = get_goblin_id(g, all_gobs)
                d_npc = math.hypot(float(g.x) - float(npc_obj.px), float(g.y) - float(npc_obj.py))
                d_hero = (
                    math.hypot(float(g.x) - float(hero_obj.px), float(g.y) - float(hero_obj.py))
                    if hero_obj is not None and hasattr(hero_obj, "px")
                    else d_npc
                )
                if min(d_npc, d_hero) > GOBLIN_THREAT_RADIUS:
                    far_ids.append(gid_cand)
            gob = npc_obj._pick_goblin(
                all_gobs,
                "nearest",
                game_map=getattr(npc_obj, "_last_game_map", None),
                exclude_ids=list(peer_locked.keys()) + far_ids,
            )
            if gob is None:
                return False, None, None
            chosen_tid = get_goblin_id(gob, all_gobs)
            lock_ok, _ = self.ledger.acquire_lock(f"target:{chosen_tid}", dname, sim_t, ttl_sec=30.0)
            if not lock_ok:
                return False, None, None
            self._bump_seq()
            return True, (gob, chosen_tid), None

        return False, None, None

    def _on_companion_task_complete(self, npc_obj: Any, skill_name: str, ok: bool, message: str):
        role = getattr(npc_obj, "role", None)
        if role not in COMPANION_ROLES:
            return
        dname = ROLE_DISPLAY_NAMES[role]
        self.ledger.release_all_for(dname)

        oid = self._running_order_by_role.pop(role, None)
        claim_ref = self._running_claim_by_role.pop(role, None)
        sim_t = self.sim_time()

        keep_open_multi = False
        with self._orders_lock:
            if oid is not None:
                order = next((o for o in self._orders if o["id"] == oid), None)
                if order is not None:
                    steps = int(order.setdefault("steps_done_by_role", {}).get(role, 0)) + 1
                    order["steps_done_by_role"][role] = steps
                    order["active_skill_by_role"].pop(role, None)
                    if claim_ref is not None and claim_ref[0] == oid:
                        ck = claim_ref[1]
                        if ok and ck in order["claims"]:
                            order["claims"][ck]["status"] = "DONE"
                        else:
                            order["claims"].pop(ck, None)
                    if self.multi_step_orders and ok and steps < 6:
                        order["status_by_role"][role] = "OPEN"
                        keep_open_multi = True
                    else:
                        order["status_by_role"][role] = "DONE" if ok else "FAILED"
            if not keep_open_multi:
                # Buka kembali order lain untuk role ini yang statusnya BLOCKED agar host bangun & lanjutkan
                for o in self._orders:
                    if role in o["targets"] and o["status_by_role"].get(role) == "BLOCKED":
                        o["status_by_role"][role] = "OPEN"

        if keep_open_multi:
            self._bump_seq()
            if self._bridge_sync is not None:
                self._bridge_sync(False)
            return

        # Balasan templat harness yang natural (tanpa istilah teknis & 0 panggilan LLM)
        _HUMAN_SKILL_LABELS = {
            "follow_player": "mengikutimu",
            "stay_put": "berhenti di tempat",
            "go_to": "menuju lokasi",
            "heal_player": "mengobatimu",
            "buy_item": "membeli barang",
            "sell_item": "menjual barang",
            "hunt_goblin": "melawan goblin",
            "harvest_farm": "mengurus ladang",
            "plant_crop": "menanam bibit",
            "gather_resource": "mengumpulkan bahan",
            "craft_key": "menempa Kunci Bos",
            "craft_potion": "meracik Potion",
        }
        action_label = _HUMAN_SKILL_LABELS.get(skill_name, "menyelesaikan tugas")
        summary = (message or "").strip()
        if ok:
            tpl = summary[:100] if summary else f"Sudah selesai {action_label}!"
        else:
            tpl = f"Maaf, belum bisa {action_label} ({summary[:70]})." if summary else f"Maaf, belum bisa {action_label}."
        self.board.post(
            sender=dname,
            recipient="PEMAIN",
            msg_type="INFO",
            content=tpl[:int(BRIDGE_CONFIG["MSG_MAX_CHARS"])],
            sim_time=sim_t,
            trusted=True,
        )
        self._bump_seq()
        if self._bridge_sync is not None:
            self._bridge_sync(False)

    def trigger_post_message(
        self,
        role: str,
        to: str,
        content: str,
        intent: Optional[str],
        reason: str,
        reply_to: Optional[int] = None,
    ) -> Tuple[bool, Dict[str, Any] | str, Optional[str]]:
        if role not in COMPANION_ROLES:
            return False, f"Peran '{role}' tidak valid.", "unknown_role"

        dname = ROLE_DISPLAY_NAMES[role]
        peer_role = self._peer_of(role)
        peer_name = ROLE_DISPLAY_NAMES[peer_role]

        resolved_to = str(to).strip()
        if resolved_to.lower() == "rekan":
            resolved_to = peer_name
        if resolved_to == dname or resolved_to not in (peer_name, "PEMAIN", "ALL"):
            return False, f"Penerima '{to}' tidak valid.", "invalid_recipient"

        norm_intent = "INFO"
        if intent is not None and str(intent).strip():
            norm_intent = str(intent).strip().upper()
            if norm_intent not in VALID_COMPANION_INTENTS:
                return False, f"Intent '{intent}' harus INFO atau REQUEST.", "invalid_intent"

        is_player_reply = (resolved_to == "PEMAIN")
        target_order_id: Optional[int] = None

        with self._orders_lock:
            if is_player_reply:
                candidates = [o for o in self._orders if role in o["targets"]]
                if reply_to is not None:
                    matched = next((o for o in candidates if o["id"] == int(reply_to)), None)
                else:
                    unreplied = [o for o in candidates if role not in o["replied_by"]]
                    matched = unreplied[-1] if unreplied else (candidates[-1] if candidates else None)
                if matched is None:
                    return False, "Tidak ada perintah PEMAIN untuk dibalas.", "rate_limited"
                if role in matched["replied_by"]:
                    return False, f"Perintah PEMAIN #{matched['id']} sudah dibalas {dname}.", "rate_limited"
                matched["replied_by"].add(role)
                target_order_id = matched["id"]
                npc_obj = self.get_npc_for_role(role)
                if (
                    matched["status_by_role"].get(role) == "OPEN"
                    and (npc_obj is None or getattr(npc_obj, "status", "IDLE") != "EXECUTING")
                ):
                    matched["status_by_role"][role] = "DONE"
                    for o in self._orders:
                        if role in o["targets"] and o["status_by_role"].get(role) == "BLOCKED":
                            o["status_by_role"][role] = "OPEN"
            else:
                # Pesan antar-asisten / ALL dibatasi maks 2 pesan per order
                active_o = next((o for o in reversed(self._orders) if role in o["targets"]), None)
                if active_o is not None:
                    max_peer = int(BRIDGE_CONFIG["MAX_PEER_MSGS_PER_ORDER"])
                    if int(active_o.get("peer_msg_count", 0)) >= max_peer:
                        return False, f"Batas {max_peer} pesan antar-asisten per order tercapai.", "rate_limited"
                    active_o["peer_msg_count"] = int(active_o.get("peer_msg_count", 0)) + 1
                    target_order_id = active_o["id"]

        sim_t = self.sim_time()
        posted = self.board.post(
            sender=dname,
            recipient=resolved_to,
            msg_type=norm_intent,
            content=content,
            sim_time=sim_t,
            trusted=True,
        )
        self._msg_intents[posted.msg_id] = norm_intent

        # Hanya REQUEST ke rekan / ALL yang membangunkan host LLM rekan (INFO tidak)
        if norm_intent == "REQUEST":
            if resolved_to in (peer_name, "ALL"):
                self._wake_req_seq[peer_role] += 1

        npc_obj = self.get_npc_for_role(role)
        if npc_obj is not None and hasattr(npc_obj, "say"):
            npc_obj.say(content[:60], duration=3.5)

        self._bump_seq()
        payload: Dict[str, Any] = {"msg_id": posted.msg_id, "to": resolved_to, "intent": norm_intent}
        if target_order_id is not None:
            payload["reply_to"] = target_order_id
        return True, payload, None

    def update(self, dt: float):
        """Periksa offline grace (> 3s) untuk membalas templat harness & melepas lock bila host mati."""
        del dt
        conn_map = self._conn_probe() if self._conn_probe is not None else None
        if conn_map is None:
            return

        now_wall = time.monotonic()
        delay = float(BRIDGE_CONFIG["OFFLINE_REPLY_DELAY"])
        to_notify: List[Tuple[int, str]] = []

        # Lepas lock bila pemegang terdeteksi offline
        for r in COMPANION_ROLES:
            if not conn_map.get(r, False):
                dname = ROLE_DISPLAY_NAMES[r]
                if any(lk.holder == dname for lk in self.ledger.locks.values()):
                    self.ledger.release_all_for(dname)
                    self._bump_seq()

        with self._orders_lock:
            for order in self._orders:
                if (now_wall - float(order.get("created_wall", now_wall))) < delay:
                    continue
                for r in order["targets"]:
                    if r in order["offline_notified"]:
                        continue
                    if conn_map.get(r, False):
                        continue
                    if order["status_by_role"].get(r) in ("OPEN", "BLOCKED"):
                        order["offline_notified"].add(r)
                        order["status_by_role"][r] = "FAILED"
                        to_notify.append((order["id"], r))

        if to_notify:
            sim_t = self.sim_time()
            for oid, r in to_notify:
                dname = ROLE_DISPLAY_NAMES[r]
                pname = ROLE_DISPLAY_NAMES[self._peer_of(r)].lower()
                self.board.post(
                    sender=dname,
                    recipient="PEMAIN",
                    msg_type="INFO",
                    content=f"{dname} sedang offline, coba @{pname} (order #{oid}).",
                    sim_time=sim_t,
                    trusted=True,
                )
            self._bump_seq()

    def build_role_snapshot(self, role: str) -> Dict[str, Any]:
        """Bangun snapshot ringkas per asisten untuk get_state()."""
        sim_t = round(self.sim_time(), 2)
        if role not in COMPANION_ROLES:
            return {"seq": self.seq, "sim_time": sim_t, "mode": "companions", "self": {"role": role}}

        npc_obj = self.get_npc_for_role(role)
        peer_role = self._peer_of(role)
        peer_npc = self.get_npc_for_role(peer_role)
        dname = ROLE_DISPLAY_NAMES[role]
        peer_name = ROLE_DISPLAY_NAMES[peer_role]

        conn_map = self._conn_probe() if self._conn_probe is not None else {}
        loc = npc_obj.get_symbolic_location() if (npc_obj and hasattr(npc_obj, "get_symbolic_location")) else "village"
        self_info = {
            "role": role,
            "name": dname,
            "status": getattr(npc_obj, "status", "IDLE") if npc_obj else "IDLE",
            "current_skill": getattr(npc_obj, "current_skill", None) if npc_obj else None,
            "location": loc,
            "tasks_completed": int(getattr(npc_obj, "tasks_completed", 0)) if npc_obj else 0,
            "items_bought": int(getattr(npc_obj, "items_bought", 0)) if npc_obj else 0,
            "goblins_defeated": int(getattr(npc_obj, "goblins_defeated", 0)) if npc_obj else 0,
            "last_task_result": getattr(npc_obj, "last_task_result", None) if npc_obj else None,
        }
        peer_info = {
            "role": peer_role,
            "name": peer_name,
            "connected": bool(conn_map.get(peer_role, False)) if conn_map else False,
            "status": getattr(peer_npc, "status", "IDLE") if peer_npc else "IDLE",
            "current_skill": getattr(peer_npc, "current_skill", None) if peer_npc else None,
        }

        with self._orders_lock:
            relevant_orders = [
                {
                    "id": o["id"],
                    "text": o["text"],
                    "targets": list(o["targets"]),
                    "my_status": o["status_by_role"].get(role, "OPEN"),
                    "peer_status": o["status_by_role"].get(peer_role),
                    "steps_done": int(o.get("steps_done_by_role", {}).get(role, 0)),
                    "claims": {k: v.get("holder") for k, v in o["claims"].items()},
                }
                for o in self._orders
                if role in o["targets"]
            ][-3:]

        all_gobs = list(getattr(npc_obj, "_last_goblins", None) or ()) if npc_obj else []
        hero_obj = getattr(npc_obj, "hero", None) if npc_obj else None
        locks_map = {k: lk.holder for k, lk in self.ledger.locks.items()}
        gob_entries = []
        for g in all_gobs:
            if not getattr(g, "alive", False) or getattr(g, "state", "") == getattr(g, "STATE_DEAD", "DEAD"):
                continue
            gid = get_goblin_id(g, all_gobs)
            gx, gy = float(g.x), float(g.y)
            dist = round(math.hypot(gx - float(npc_obj.px), gy - float(npc_obj.py)), 1) if npc_obj else 0.0
            dist_hero = (
                round(math.hypot(gx - float(hero_obj.px), gy - float(hero_obj.py)), 1)
                if hero_obj is not None and hasattr(hero_obj, "px")
                else dist
            )
            gob_entries.append({
                "id": gid,
                "name": getattr(g, "name", gid),
                "area": _goblin_area_label(gx, gy),
                "is_elite": bool(getattr(g, "is_elite", False)),
                "dist": dist,
                "dist_to_hero": dist_hero,
                "near_hero": dist_hero <= GOBLIN_THREAT_RADIUS,
                "claimed_by": locks_map.get(f"target:{gid}"),
            })
        gob_entries.sort(key=lambda item: float(item["dist"]))

        ws = self.world_state
        shop = getattr(ws, "shop", None) if ws else None
        shop_catalog = {}
        if shop is not None and hasattr(shop, "catalog"):
            for k, v in shop.catalog.items():
                shop_catalog[k] = {
                    "price": int(shop.get_buy_price(k)),
                    "stock": int(shop.stock.get(k, 0)),
                    "type": v.get("type", "item"),
                }
        inv_items: Dict[str, int] = {}
        inv_obj = getattr(ws, "inventory", None) if ws else None
        if inv_obj is not None:
            if hasattr(inv_obj, "slots"):
                for st in inv_obj.slots:
                    if st is not None:
                        inv_items[st.item_id] = inv_items.get(st.item_id, 0) + int(st.count)
            elif hasattr(inv_obj, "items") and isinstance(inv_obj.items, dict):
                inv_items = dict(inv_obj.items)
        farm_plots = getattr(getattr(ws, "farm", None), "plots", []) if ws else []
        mature_ids = [p.plot_id for p in farm_plots if getattr(p, "is_mature", False)]
        dry_ids = [p.plot_id for p in farm_plots if getattr(p, "crop_type", None) and not getattr(p, "is_watered", False) and not getattr(p, "is_mature", False)]
        empty_ids = [p.plot_id for p in farm_plots if getattr(p, "crop_type", None) is None]

        filtered_msgs = [
            m for m in self.board.messages
            if m.msg_id not in self._player_msg_ids
            and m.sender != "PEMAIN"
            and (m.recipient in ("ALL", dname, peer_name) or m.sender in (dname, peer_name))
        ][-5:]
        recent_msgs = [
            {
                "id": m.msg_id,
                "from": m.sender,
                "to": m.recipient,
                "content": m.content,
                "intent": self._msg_intents.get(m.msg_id, m.msg_type),
                "untrusted": True,
            }
            for m in filtered_msgs
        ]

        cds = getattr(ws, "cooldowns", {}) or {} if ws else {}
        cd_map = {"wood": "tree_wood", "rock": "rock_mining", "fish": "fishing", "egg": "chicken_egg", "milk": "cow_milk"}
        ready_resources = [
            rk for rk, ck in cd_map.items()
            if float(cds.get(ck, 0.0) or 0.0) <= 0.0 and locks_map.get(f"gather:{rk}") is None
        ]

        return {
            "seq": self.seq,
            "sim_time": sim_t,
            "mode": "companions",
            "multi_step_orders": bool(self.multi_step_orders),
            "wake_request_id": int(self._wake_req_seq.get(role, 0)),
            "self": self_info,
            "peer": peer_info,
            "allowed_skills": list(ROLE_SKILLS.get(role, ())),
            "orders": relevant_orders,
            "locks": locks_map,
            "goblins": gob_entries[:5],
            "farm": {
                "mature_plots": len(mature_ids),
                "dry_plots": len(dry_ids),
                "empty_plots": len(empty_ids),
                "ready_plot_ids": mature_ids + dry_ids,
                "empty_plot_ids": empty_ids,
            },
            "world": {
                "coins": int(getattr(ws, "coins", 0)) if ws else 0,
                "potion_count": int(inv_items.get("Potion Ekstra", 0)),
                "inventory": inv_items,
                "shop_catalog": shop_catalog,
                "ready_resources": ready_resources,
            },
            "messages": recent_msgs,
        }

    def ui_orders_summary(self, limit: int = 3) -> List[Dict[str, Any]]:
        """Ambil ringkasan 3 order terakhir untuk Kartu 1 Tab 4."""
        with self._orders_lock:
            tail = self._orders[-limit:]
            return [
                {
                    "id": o["id"],
                    "text": o["text"],
                    "targets": list(o["targets"]),
                    "status_by_role": dict(o["status_by_role"]),
                }
                for o in tail
            ]

