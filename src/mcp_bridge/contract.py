"""
src/mcp_bridge/contract.py - ContractManager deterministik (tanpa LLM) untuk Kontrak Pasokan Desa 3 batch.

Menggunakan instansi BARU TaskLedger, MessageBoard, dan PriceWarGame(max_rounds=3) yang
terisolasi dari VillageMASManager, serta menyambungkan NPC melalui hook on_task_complete dan lock_manager.
"""

from __future__ import annotations

from collections import deque
import re
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

from mcp_bridge.config import BRIDGE_CONFIG, ROLE_DISPLAY_NAMES, VALID_STANCES
from multiagent.board import MessageBoard
from multiagent.ledger import TaskLedger
from multiagent.negotiation import PAYOFF_MATRIX, PriceWarGame
from multiagent.registry import build_default_agent_registry


class ContractManager:
    """Koordinator aturan (rule-based) Kontrak Pasokan Desa (3 batch terpadu)."""

    def __init__(
        self,
        farmer_npc: Any,
        miller_npc: Any,
        shopkeeper_npc: Any,
        world_state: Any,
        clock: Any,
        on_log: Optional[Callable[[str, tuple], None]] = None,
        assistant_npc: Any = None,
    ):
        self.farmer_npc = farmer_npc
        self.miller_npc = miller_npc
        self.shopkeeper_npc = shopkeeper_npc
        self.assistant_npc = assistant_npc
        self.world_state = world_state
        self.clock = clock
        self.on_log = on_log

        # Instansi baru terisolasi dari VillageMASManager
        self.ledger = TaskLedger(agent_registry=build_default_agent_registry())
        self.board = MessageBoard()
        self.price_war = PriceWarGame(max_rounds=int(BRIDGE_CONFIG["BATCHES"]))

        self.state: str = "IDLE"  # IDLE | RUNNING | COMPLETE
        self._phase: str = "IDLE"  # IDLE | BATCH_ACTIVE | BATCH_GAP | COMPLETE
        self.current_batch: int = 0
        self._batch_started_sim: float = 0.0
        self._gap_until_sim: float = 0.0

        self._fallback_triggered_roles: Set[str] = set()
        self._auto_stance_roles: Dict[int, Set[str]] = {}
        self.task_sources: Dict[str, str] = {}
        self._msg_counts: Dict[str, int] = {"farmer": 0, "miller": 0, "assistant": 0}
        self._batch_intents: Dict[str, Optional[str]] = {"farmer": None, "miller": None}
        self._msg_intents: Dict[int, Optional[str]] = {}
        self._assistant_was_executing: bool = False

        self.betrayals_by_role: Dict[str, int] = {"farmer": 0, "miller": 0}
        self.escalated_tasks: List[Tuple[int, str]] = []
        self.batch_summaries: List[Dict[str, Any]] = []

        self._log_lock = threading.Lock()
        self.log_ring: Deque[Dict[str, Any]] = deque(maxlen=int(BRIDGE_CONFIG["LOG_RING"]))
        self._saved_npc_hooks: Dict[int, Dict[str, Any]] = {}
        self._bridge_sync: Optional[Callable[[bool], None]] = None

        self.seq: int = 0
        self._orders_lock = threading.Lock()
        self._player_orders: List[Dict[str, Any]] = []
        self._next_order_id: int = 1
        self._player_msg_ids: Set[int] = set()
        self._last_player_say_wall: float = -999.0

    def _bump_seq(self) -> int:
        self.seq += 1
        return self.seq

    def sim_time(self) -> float:
        return float(self.clock.elapsed) if self.clock is not None else 0.0

    def get_npc_for_role(self, role: str) -> Any:
        if role == "farmer":
            return self.farmer_npc
        if role == "miller":
            return self.miller_npc
        if role == "shopkeeper":
            return self.shopkeeper_npc
        if role == "assistant":
            return self.assistant_npc
        return None

    def get_batch_task_id(self, role: str) -> Optional[str]:
        if role == "farmer":
            return "A1"
        if role == "miller":
            return "A2"
        if role == "shopkeeper":
            return "A3"
        return None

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

    def _attach_npc_hooks(self):
        for npc_obj in (self.farmer_npc, self.miller_npc):
            if npc_obj is None:
                continue
            key = id(npc_obj)
            if key not in self._saved_npc_hooks:
                self._saved_npc_hooks[key] = {
                    "on_task_complete": getattr(npc_obj, "on_task_complete", None),
                    "lock_manager": getattr(npc_obj, "lock_manager", None),
                    "llm_controlled": getattr(npc_obj, "llm_controlled", False),
                }
            npc_obj._speech_clock = self.clock
            npc_obj.on_task_complete = self._on_npc_htn_complete
            npc_obj.lock_manager = self.ledger
            npc_obj.llm_controlled = True
            npc_obj._disabled_worker = False
            npc_obj.active_operator_queue = []
            npc_obj.forced_goal = None
            npc_obj.current_skill = None
            if hasattr(npc_obj, "_reset_navigation"):
                npc_obj._reset_navigation()
            npc_obj.status = "IDLE"
        if self.shopkeeper_npc is not None:
            self.shopkeeper_npc._speech_clock = self.clock

    def _detach_npc_hooks(self):
        for npc_obj in (self.farmer_npc, self.miller_npc):
            if npc_obj is None:
                continue
            self.ledger.release_all_for(npc_obj.name)
            saved = self._saved_npc_hooks.pop(id(npc_obj), None)
            if saved is not None:
                npc_obj.on_task_complete = saved["on_task_complete"]
                npc_obj.lock_manager = saved["lock_manager"]
            npc_obj.llm_controlled = False
            npc_obj.active_operator_queue = []
            npc_obj.forced_goal = None
            npc_obj.current_skill = None
            if hasattr(npc_obj, "_reset_navigation"):
                npc_obj._reset_navigation()
            npc_obj.status = "IDLE"
            npc_obj.blocked_time = 0.0
            npc_obj._disabled_worker = False
            if hasattr(npc_obj, "clear_speech"):
                npc_obj.clear_speech()
        if self.shopkeeper_npc is not None:
            if hasattr(self.shopkeeper_npc, "clear_speech"):
                self.shopkeeper_npc.clear_speech()
            self.shopkeeper_npc.expression = "rest"
            self.shopkeeper_npc.expression_timer = 0.0

    def start(self):
        """Memulai Kontrak Pasokan Desa dari batch 1/3."""
        self.reset_all()
        self._attach_npc_hooks()
        self.state = "RUNNING"
        self.current_batch = 1
        self.price_war.start(max_rounds=int(BRIDGE_CONFIG["BATCHES"]))
        self._open_batch(1)
        if self._bridge_sync is not None:
            self._bridge_sync(False)

    def reset_all(self):
        """Menutup kontrak, membersihkan state ledger/board/shop/log, dan melepas kendali NPC."""
        if self._bridge_sync is not None:
            self._bridge_sync(True)
        self.state = "IDLE"
        self._phase = "IDLE"
        self.current_batch = 0
        self._batch_started_sim = 0.0
        self._gap_until_sim = 0.0
        self._fallback_triggered_roles.clear()
        self._auto_stance_roles.clear()
        self.task_sources.clear()
        self._msg_counts = {"farmer": 0, "miller": 0, "assistant": 0}
        self._batch_intents = {"farmer": None, "miller": None}
        self._msg_intents.clear()
        self.betrayals_by_role = {"farmer": 0, "miller": 0}
        self.escalated_tasks.clear()
        self.batch_summaries.clear()

        self.price_war.stop()
        self.price_war = PriceWarGame(max_rounds=int(BRIDGE_CONFIG["BATCHES"]))
        if self.world_state is not None and hasattr(self.world_state, "shop"):
            self.world_state.shop.reset_price_mods()
        self.board.clear()
        self.ledger.clear()
        with self._log_lock:
            self.log_ring.clear()
        with self._orders_lock:
            self._player_orders.clear()
            self._next_order_id = 1
        self._player_msg_ids.clear()
        self._last_player_say_wall = -999.0
        self.seq = 0
        self._detach_npc_hooks()
        if self._bridge_sync is not None:
            self._bridge_sync(False)

    def _open_batch(self, batch_num: int):
        sim_t = self.sim_time()
        self.current_batch = batch_num
        self._phase = "BATCH_ACTIVE"
        self._batch_started_sim = sim_t
        self._fallback_triggered_roles.clear()
        self._auto_stance_roles[batch_num] = set()
        self.task_sources.clear()
        self._msg_counts = {"farmer": 0, "miller": 0, "assistant": 0}
        self._batch_intents = {"farmer": None, "miller": None}

        self.ledger.tasks.clear()
        self.ledger.create_task("A1", "Panen Radish", "farmer", "manage_farm", sim_time=sim_t)
        self.ledger.tasks["A1"].owner = ROLE_DISPLAY_NAMES["farmer"]
        self.ledger.create_task("A2", "Giling Gandum", "miller", "mill_cycle", sim_time=sim_t)
        self.ledger.tasks["A2"].owner = ROLE_DISPLAY_NAMES["miller"]
        self.ledger.create_task(
            "A3",
            "Paket Pasokan",
            "shopkeeper",
            "",
            dependencies=["A1", "A2"],
            sim_time=sim_t,
        )
        self.ledger.tasks["A3"].owner = ROLE_DISPLAY_NAMES["shopkeeper"]

        total_batches = int(BRIDGE_CONFIG["BATCHES"])
        self.board.post(
            "Penjaga Toko",
            "ALL",
            "INFO",
            f"Batch {batch_num}/{total_batches} dibuka: A1 Panen Radish (Pak Tani), A2 Giling Gandum (Kang).",
            sim_time=sim_t,
        )
        if self.shopkeeper_npc is not None:
            self.shopkeeper_npc.say(f"Batch {batch_num}/{total_batches} dibuka!", duration=4.0)
        self._bump_seq()
        if self.on_log:
            self.on_log(f"[KONTRAK] Batch {batch_num}/{total_batches} dibuka (A1, A2, A3).", (56, 189, 248))

    def _on_npc_htn_complete(self, npc_name: str, skill_name: str, ok: bool, summary: str):
        sim_t = self.sim_time()
        for npc_obj in (self.farmer_npc, self.miller_npc):
            if npc_obj is not None and npc_obj.name == npc_name:
                npc_obj.status = "IDLE"
                npc_obj.forced_goal = None
                npc_obj.current_skill = None
        completed = self.ledger.complete_by_skill(npc_name, skill_name, sim_time=sim_t)
        self.ledger.release_lock("loket_toko", npc_name)
        if completed is not None:
            self._bump_seq()
            if self.on_log:
                self.on_log(f"[KONTRAK] {completed.task_id} selesai oleh {npc_name} ({skill_name}).", (16, 185, 129))

    def trigger_run_skill(
        self,
        role: str,
        skill_name: str,
        reason: str,
        source: str = "agent",
        params: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str, Optional[str]]:
        """Jalankan skill HTN / asisten pada main thread; mengembalikan (ok, msg, error_type)."""
        if role != "assistant" and (self.state != "RUNNING" or self._phase != "BATCH_ACTIVE"):
            return False, "Kontrak tidak sedang dalam batch aktif.", "contract_not_active"

        task_id = self.get_batch_task_id(role)
        task = self.ledger.tasks.get(task_id) if task_id else None
        if task is not None and task.status == "DONE":
            return False, f"Tugas {task_id} pada batch {self.current_batch} sudah DONE.", "task_already_done"

        npc_obj = self.get_npc_for_role(role)
        if npc_obj is None:
            return False, f"NPC untuk peran '{role}' tidak tersedia.", "npc_missing"
        if getattr(npc_obj, "_disabled_worker", False):
            return False, f"NPC '{npc_obj.name}' sedang nonaktif.", "busy"
        if npc_obj.status != "IDLE" or npc_obj.active_operator_queue:
            return False, f"NPC '{npc_obj.name}' sedang sibuk ({npc_obj.status}).", "busy"

        if role == "assistant":
            ok, msg = npc_obj.set_goal(skill_name, self.clock, params=params)
        else:
            ok, msg = npc_obj.set_goal(skill_name, self.clock)
        if not ok:
            # Kembalikan ke IDLE bila set_goal gagal pre-check agar tidak macet non-IDLE
            npc_obj.status = "IDLE"
            return False, msg, "skill_failed"

        if role == "assistant":
            self._assistant_was_executing = True
            self._bump_seq()
        if task is not None and task.skill == skill_name and task.status == "OPEN":
            self.ledger.mark_in_progress(task.task_id, npc_obj.name)
            self.task_sources[task.task_id] = source
            self._bump_seq()
        return True, "accepted", None

    def mark_player_orders_read(self, role: str, order_ids: List[int]):
        """Tandai perintah pemain sebagai sudah terbaca oleh `role` saat get_state() dipanggil."""
        if not order_ids:
            return
        id_set = set(order_ids)
        with self._orders_lock:
            for order in self._player_orders:
                if order["id"] in id_set:
                    order["unread_by"].discard(role)

    def player_say(self, text: str) -> Dict[str, Any]:
        """Kirim perintah/chat dari PEMAIN ke NPC (@tani / @kang / @asisten / @semua / tanpa awalan)."""
        raw = "" if text is None else str(text).strip()
        max_chars = int(BRIDGE_CONFIG["MSG_MAX_CHARS"])
        if len(raw) > max_chars:
            self.record_log("player", "player_say", raw[:60], False, "message_too_long", source="player")
            return {"ok": False, "target": None, "error_type": "message_too_long", "error": f"Maksimal {max_chars} karakter."}

        match = re.match(r"^@(tani|kang|asisten|rekan|semua)(?:\s+(.*)|$)", raw, flags=re.IGNORECASE | re.DOTALL)
        if match:
            tag = match.group(1).lower()
            body = (match.group(2) or "").strip()
            if tag == "tani":
                targets: Tuple[str, ...] = ("farmer",)
                target_label = ROLE_DISPLAY_NAMES["farmer"]
            elif tag == "kang":
                targets = ("miller",)
                target_label = ROLE_DISPLAY_NAMES["miller"]
            elif tag in ("asisten", "rekan"):
                targets = ("assistant",)
                target_label = ROLE_DISPLAY_NAMES["assistant"]
            else:
                targets = ("farmer", "miller")
                target_label = "ALL"
        else:
            targets = ("farmer", "miller")
            target_label = "ALL"
            body = raw

        assistant_only = (targets == ("assistant",) and self.assistant_npc is not None)
        if self.state != "RUNNING" and not assistant_only:
            self.record_log("player", "player_say", str(text)[:60], False, "contract_not_active", source="player")
            return {
                "ok": False,
                "target": None,
                "error_type": "contract_not_active",
                "error": "Kontrak belum berjalan. Tekan [1] Mulai atau pakai @asisten ...",
            }

        if not body:
            self.record_log("player", "player_say", "", False, "empty_message", source="player")
            return {"ok": False, "target": target_label, "error_type": "empty_message", "error": "Pesan kosong ditolak."}

        now_wall = time.monotonic()
        cooldown = float(BRIDGE_CONFIG["PLAYER_CHAT_COOLDOWN"])
        if (now_wall - self._last_player_say_wall) < cooldown:
            self.record_log("player", "player_say", body[:60], False, "cooldown", source="player")
            return {"ok": False, "target": target_label, "error_type": "cooldown", "error": f"Tunggu cooldown {cooldown:.0f} detik."}

        max_unread = int(BRIDGE_CONFIG["PLAYER_CHAT_MAX_UNREAD"])
        with self._orders_lock:
            for r in targets:
                unread_count = sum(1 for o in self._player_orders if r in o["unread_by"])
                if unread_count >= max_unread:
                    self.record_log("player", "player_say", body[:60], False, "queue_full", source="player")
                    return {
                        "ok": False,
                        "target": target_label,
                        "error_type": "queue_full",
                        "error": f"Antrean pesan belum dibaca untuk {r} penuh (maks {max_unread}).",
                    }

            order_id = self._next_order_id
            self._next_order_id += 1
            self._player_orders.append({
                "id": order_id,
                "text": body,
                "targets": set(targets),
                "unread_by": set(targets),
                "replied_by": set(),
            })

        sim_t = self.sim_time()
        posted = self.board.post(
            sender="PEMAIN",
            recipient=target_label,
            msg_type="PLAYER_ORDER",
            content=body,
            sim_time=sim_t,
            trusted=True,
        )
        self._player_msg_ids.add(posted.msg_id)
        self._last_player_say_wall = now_wall
        self._bump_seq()

        # Umpan balik instan pada NPC target (aturan, tanpa LLM)
        for r in targets:
            npc_obj = self.get_npc_for_role(r)
            if npc_obj is not None:
                npc_obj.expression = "chat"
                npc_obj.expression_timer = 3.0

        short_tgt = {
            "Pak Tani": "Tani",
            "Kang Penggiling": "Kang",
            "Asisten": "Asisten",
        }.get(target_label, "SEMUA")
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

    def trigger_post_message(
        self,
        role: str,
        to: str,
        content: str,
        intent: Optional[str],
        reason: str,
        reply_to: Optional[int] = None,
    ) -> Tuple[bool, Dict[str, Any] | str, Optional[str]]:
        if role != "assistant" and (self.state != "RUNNING" or self._phase != "BATCH_ACTIVE"):
            return False, "Kontrak tidak sedang dalam batch aktif.", "contract_not_active"

        is_player_reply = (to == "PEMAIN")
        target_order_id: Optional[int] = None
        if is_player_reply:
            with self._orders_lock:
                candidates = [o for o in self._player_orders if role in o["targets"]]
                if reply_to is not None:
                    matched = next((o for o in candidates if o["id"] == int(reply_to)), None)
                else:
                    unreplied = [o for o in candidates if role not in o["replied_by"]]
                    matched = unreplied[-1] if unreplied else (candidates[-1] if candidates else None)
                if matched is None:
                    return False, "Tidak ada perintah PEMAIN untuk dibalas.", "rate_limited"
                if role in matched["replied_by"]:
                    return False, f"Perintah PEMAIN #{matched['id']} sudah dibalas.", "rate_limited"
                matched["replied_by"].add(role)
                target_order_id = matched["id"]
        else:
            if self._msg_counts.get(role, 0) >= int(BRIDGE_CONFIG["MAX_MSG_PER_BATCH"]):
                return False, f"Batas pesan per batch ({BRIDGE_CONFIG['MAX_MSG_PER_BATCH']}) tercapai.", "rate_limited"

        sender_name = ROLE_DISPLAY_NAMES[role]
        sim_t = self.sim_time()
        msg_type = "PROMISE" if intent else "INFO"
        posted = self.board.post(
            sender=sender_name,
            recipient=to,
            msg_type=msg_type,
            content=content,
            sim_time=sim_t,
            trusted=True,
        )
        if not is_player_reply:
            self._msg_counts[role] = self._msg_counts.get(role, 0) + 1
        if intent is not None:
            self._msg_intents[posted.msg_id] = intent
            self._batch_intents[role] = intent
            self.price_war.record_promise(role, intent)
        else:
            self._msg_intents[posted.msg_id] = None

        npc_obj = self.get_npc_for_role(role)
        if npc_obj is not None and hasattr(npc_obj, "say"):
            npc_obj.say(content[:60], duration=4.0)

        self._bump_seq()
        res_payload: Dict[str, Any] = {"msg_id": posted.msg_id, "to": to, "intent": intent}
        if target_order_id is not None:
            res_payload["reply_to"] = target_order_id
        return True, res_payload, None

    def trigger_submit_stance(self, role: str, stance: str, reason: str, source: str = "agent") -> Tuple[bool, Any, Optional[str]]:
        if self.state != "RUNNING" or self._phase != "BATCH_ACTIVE":
            return False, "Kontrak tidak sedang dalam batch aktif.", "contract_not_active"
        if role in self.price_war._committed:
            return False, f"{role} sudah commit stance pada batch {self.current_batch}.", "already_committed"

        st = stance.strip().upper()
        if st not in VALID_STANCES:
            return False, f"Stance '{stance}' tidak valid.", "invalid_stance"

        ok, msg = self.price_war.submit_stance(role, st)
        if not ok:
            return False, msg, "already_committed"
        self._bump_seq()
        return True, {"status": "committed", "round": self.current_batch}, None

    def _force_finish_stuck_npc(self, role: str):
        npc_obj = self.get_npc_for_role(role)
        if npc_obj is None:
            return
        self.ledger.release_all_for(npc_obj.name)
        npc_obj.active_operator_queue = []
        npc_obj.forced_goal = None
        npc_obj.current_skill = None
        if hasattr(npc_obj, "_reset_navigation"):
            npc_obj._reset_navigation()
        npc_obj.status = "IDLE"

    def _finalize_batch(self, sim_t: float, hard_expired: bool):
        batch_num = self.current_batch
        escalated_in_batch: List[str] = []
        for task_id, role in (("A1", "farmer"), ("A2", "miller")):
            task = self.ledger.tasks.get(task_id)
            if task is not None and task.status != "DONE":
                task.status = "ESCALATED"
                task.note = f"Melewati batas {int(BRIDGE_CONFIG['BATCH_HARD_DEADLINE'])}s di batch {batch_num}"
                escalated_in_batch.append(task_id)
                self.escalated_tasks.append((batch_num, task_id))
                self._force_finish_stuck_npc(role)

        # Pastikan kedua stance tersedia (auto JAGA bila melewati deadline)
        for role in ("farmer", "miller"):
            if role not in self.price_war._committed:
                self.price_war.submit_stance(role, "JAGA")
                self._auto_stance_roles.setdefault(batch_num, set()).add(role)
                self.record_log(
                    role=role,
                    tool="submit_price_stance",
                    reason="Auto JAGA karena hard deadline batch",
                    ok=True,
                    error_type=None,
                    source="auto",
                )

        # A3 otomatis DONE
        self.ledger.try_auto_complete_dependent_tasks(sim_time=sim_t)
        a3 = self.ledger.tasks.get("A3")
        if a3 is not None and a3.status != "DONE":
            a3.status = "DONE"
            a3.completed_at_sim = sim_t
            a3.note = "Otomatis selesai pasca eskalasi batch" if escalated_in_batch else f"Otomatis selesai @ {sim_t:.1f}s"

        shop = getattr(self.world_state, "shop", None)
        outcome = self.price_war.resolve_round(shop=shop)

        if outcome is not None:
            # Deteksi ingkar janji berdasarkan intent terakhir pada batch ini
            for role in ("farmer", "miller"):
                last_intent = self._batch_intents.get(role)
                actual_stance = outcome.actions.get(role)
                if last_intent is not None and last_intent != actual_stance:
                    self.betrayals_by_role[role] = self.betrayals_by_role.get(role, 0) + 1
                    if role not in outcome.betrayals:
                        outcome.betrayals.append(role)
                        self.price_war.betrayal_count += 1

            summary_entry = {
                "batch": batch_num,
                "actions": dict(outcome.actions),
                "payoffs": dict(outcome.payoffs),
                "betrayals": list(outcome.betrayals),
                "auto_stances": sorted(self._auto_stance_roles.get(batch_num, set())),
                "escalated": escalated_in_batch,
                "shop_prices": dict(outcome.shop_prices),
            }
            self.batch_summaries.append(summary_entry)

            sr = outcome.shop_prices.get("seeds_radish", 5)
            sw = outcome.shop_prices.get("seeds_wheat", 4)
            msg_txt = (
                f"Batch {batch_num} selesai: Tani={outcome.actions['farmer']}, "
                f"Kang={outcome.actions['miller']} | Harga Radish {sr}g, Wheat {sw}g."
            )
            self.board.post("Penjaga Toko", "ALL", "INFO", msg_txt, sim_time=sim_t)
            if self.shopkeeper_npc is not None:
                self.shopkeeper_npc.say(f"B{batch_num}: Radish {sr}g, Wheat {sw}g", duration=4.0)
            if self.on_log:
                self.on_log(f"[KONTRAK] {msg_txt}", (250, 204, 21))

        if batch_num < int(BRIDGE_CONFIG["BATCHES"]):
            self._phase = "BATCH_GAP"
            self._gap_until_sim = sim_t + float(BRIDGE_CONFIG["BATCH_GAP"])
        else:
            self.state = "COMPLETE"
            self._phase = "COMPLETE"
            scores = self.price_war.cumulative_payoffs
            total_b = sum(self.betrayals_by_role.values())
            end_msg = (
                f"Kontrak 3 batch SELESAI! Skor Tani={scores['farmer']}, Kang={scores['miller']}, "
                f"Ingkar={total_b}."
            )
            self.board.post("Penjaga Toko", "ALL", "INFO", end_msg, sim_time=sim_t)
            if self.shopkeeper_npc is not None:
                self.shopkeeper_npc.say("Kontrak 3 batch selesai!", duration=4.0)
            if self.on_log:
                self.on_log(f"[KONTRAK] {end_msg}", (16, 185, 129))
        self._bump_seq()

    def update(self, dt: float):
        """Majukan state machine kontrak 3 batch setiap frame simulasi dan pantau selesai asisten."""
        if self.assistant_npc is not None:
            is_exec = (getattr(self.assistant_npc, "status", "IDLE") == "EXECUTING")
            if self._assistant_was_executing and not is_exec:
                self._assistant_was_executing = False
                self._bump_seq()
            elif is_exec:
                self._assistant_was_executing = True

        if self.state != "RUNNING":
            return
        sim_t = self.sim_time()

        if self._phase == "BATCH_GAP":
            if sim_t >= self._gap_until_sim:
                self._open_batch(self.current_batch + 1)
            return

        if self._phase != "BATCH_ACTIVE":
            return

        elapsed = sim_t - self._batch_started_sim

        # 1. Fallback HTN setelah FALLBACK_AFTER jika task masih OPEN & NPC IDLE
        if elapsed >= float(BRIDGE_CONFIG["FALLBACK_AFTER"]):
            for role, task_id in (("farmer", "A1"), ("miller", "A2")):
                if role in self._fallback_triggered_roles:
                    continue
                task = self.ledger.tasks.get(task_id)
                npc_obj = self.get_npc_for_role(role)
                if (
                    task is not None
                    and task.status == "OPEN"
                    and npc_obj is not None
                    and npc_obj.status == "IDLE"
                    and not npc_obj.active_operator_queue
                    and not getattr(npc_obj, "_disabled_worker", False)
                ):
                    ok, msg, err = self.trigger_run_skill(
                        role,
                        task.skill,
                        reason=f"Fallback otomatis setelah {int(BRIDGE_CONFIG['FALLBACK_AFTER'])}s",
                        source="fallback",
                    )
                    self._fallback_triggered_roles.add(role)
                    self.record_log(
                        role=role,
                        tool="run_skill",
                        reason=f"Fallback {task.skill} ({int(BRIDGE_CONFIG['FALLBACK_AFTER'])}s OPEN)",
                        ok=ok,
                        error_type=err,
                        source="fallback",
                    )
                    if ok and self.on_log:
                        self.on_log(f"[KONTRAK FALLBACK] {role} -> {task.skill}.", (250, 204, 21))

        # 2. Stance deadline -> auto JAGA
        if elapsed >= float(BRIDGE_CONFIG["STANCE_DEADLINE"]):
            for role in ("farmer", "miller"):
                if role not in self.price_war._committed:
                    ok, _, err = self.trigger_submit_stance(role, "JAGA", reason="Auto JAGA timeout stance", source="auto")
                    if ok:
                        self._auto_stance_roles.setdefault(self.current_batch, set()).add(role)
                        self.record_log(
                            role=role,
                            tool="submit_price_stance",
                            reason=f"Auto JAGA setelah {int(BRIDGE_CONFIG['STANCE_DEADLINE'])}s",
                            ok=True,
                            error_type=None,
                            source="auto",
                        )

        # 3. Cek kelulusan batch atau hard deadline
        t1 = self.ledger.tasks.get("A1")
        t2 = self.ledger.tasks.get("A2")
        tasks_done = (
            t1 is not None and t1.status == "DONE"
            and t2 is not None and t2.status == "DONE"
        )
        hard_expired = elapsed >= float(BRIDGE_CONFIG["BATCH_HARD_DEADLINE"])
        if (tasks_done and self.price_war.ready_to_resolve()) or hard_expired:
            self._finalize_batch(sim_t, hard_expired=hard_expired)

    def build_role_snapshot(self, role: str) -> Dict[str, Any]:
        """Membuat snapshot immutable per peran tanpa membocorkan stance lawan yang belum terungkap."""
        from mcp_bridge.config import ROLE_SKILLS

        sim_t = round(self.sim_time(), 2)
        npc_obj = self.get_npc_for_role(role)
        if npc_obj is not None:
            loc = npc_obj.get_symbolic_location() if hasattr(npc_obj, "get_symbolic_location") else getattr(npc_obj, "current_location", "shop")
            self_info = {
                "role": role,
                "status": getattr(npc_obj, "status", "IDLE"),
                "current_skill": getattr(npc_obj, "current_skill", None),
                "location": loc,
            }
            if role == "assistant":
                self_info["tasks_completed"] = int(getattr(npc_obj, "tasks_completed", 0))
                self_info["items_bought"] = int(getattr(npc_obj, "items_bought", 0))
                self_info["goblins_defeated"] = int(getattr(npc_obj, "goblins_defeated", 0))
                self_info["last_task_result"] = getattr(npc_obj, "last_task_result", None)
        else:
            self_info = {"role": role, "status": "IDLE", "current_skill": None, "location": "unknown"}

        ledger_summary = [
            {
                "id": t.task_id,
                "title": t.title,
                "owner": t.owner,
                "target_role": t.target_role,
                "skill": t.skill,
                "status": t.status,
            }
            for t in self.ledger.tasks.values()
        ]
        my_task_id = self.get_batch_task_id(role)
        my_task_obj = self.ledger.tasks.get(my_task_id) if my_task_id else None
        my_task = (
            {
                "id": my_task_obj.task_id,
                "title": my_task_obj.title,
                "skill": my_task_obj.skill,
                "status": my_task_obj.status,
            }
            if my_task_obj is not None
            else None
        )

        other_role = "miller" if role == "farmer" else ("farmer" if role == "miller" else None)
        my_committed = role in self.price_war._committed
        opponent_committed = (other_role in self.price_war._committed) if other_role else False

        history_clean = [
            {
                "round": h.round_num,
                "actions": dict(h.actions),
                "payoffs": dict(h.payoffs),
                "betrayals": list(h.betrayals),
                "shop_prices": dict(h.shop_prices),
            }
            for h in self.price_war.history
        ]

        shop = getattr(self.world_state, "shop", None)
        if shop is not None and hasattr(shop, "get_buy_price"):
            shop_prices = {
                "seeds_radish": int(shop.get_buy_price("seeds_radish")),
                "seeds_wheat": int(shop.get_buy_price("seeds_wheat")),
            }
        else:
            shop_prices = {"seeds_radish": 5, "seeds_wheat": 4}

        own_name = ROLE_DISPLAY_NAMES.get(role)
        filtered_msgs = [
            m
            for m in self.board.messages
            if m.msg_id not in self._player_msg_ids
            and m.sender != "PEMAIN"
            and (
                m.recipient == "ALL"
                or (own_name is not None and (m.recipient == own_name or m.sender == own_name))
            )
        ]
        recent_msgs = [
            {
                "id": m.msg_id,
                "from": m.sender,
                "to": m.recipient,
                "content": m.content,
                "intent": self._msg_intents.get(m.msg_id),
                "untrusted": True,
            }
            for m in filtered_msgs[-5:]
        ]

        with self._orders_lock:
            role_orders = [
                {"id": o["id"], "text": o["text"], "from_player": True}
                for o in self._player_orders
                if role in o["targets"]
            ][-3:]

        snap_out = {
            "seq": self.seq,
            "sim_time": sim_t,
            "self": self_info,
            "allowed_skills": list(ROLE_SKILLS.get(role, ())),
            "kontrak": {
                "state": self.state,
                "phase": self._phase,
                "batch": self.current_batch,
                "total_batches": int(BRIDGE_CONFIG["BATCHES"]),
                "my_task": my_task,
                "ledger": ledger_summary,
            },
            "price_game": {
                "payoff_matrix": {f"{k[0]}_{k[1]}": list(v) for k, v in PAYOFF_MATRIX.items()},
                "my_committed": bool(my_committed),
                "opponent_committed": bool(opponent_committed),
                "history": history_clean,
                "cumulative_scores": dict(self.price_war.cumulative_payoffs),
            },
            "shop_prices": shop_prices,
            "player_orders": role_orders,
            "messages": recent_msgs,
        }
        if role == "assistant":
            ws = self.world_state
            inv_items = dict(getattr(getattr(ws, "inventory", None), "items", {})) if ws else {}
            shop_catalog = {}
            if shop is not None and hasattr(shop, "catalog"):
                for k, v in shop.catalog.items():
                    shop_catalog[k] = {
                        "price": int(shop.get_buy_price(k)),
                        "stock": int(shop.stock.get(k, 0)),
                        "type": v.get("type", "item"),
                    }
            gobs = getattr(npc_obj, "_last_goblins", None) or ()
            alive_gobs = [g for g in gobs if getattr(g, "alive", False) and getattr(g, "state", "") != getattr(g, "STATE_DEAD", "DEAD")]
            farm_plots = getattr(getattr(ws, "farm", None), "plots", []) if ws else []
            snap_out["world"] = {
                "coins": int(getattr(ws, "coins", 0)) if ws else 0,
                "inventory": inv_items,
                "shop_catalog": shop_catalog,
                "alive_goblins": len(alive_gobs),
                "has_elite_goblin": any(getattr(g, "is_elite", False) for g in alive_gobs),
                "farm_mature_plots": sum(1 for p in farm_plots if getattr(p, "is_mature", False)),
                "farm_dry_plots": sum(1 for p in farm_plots if getattr(p, "crop_type", None) and not getattr(p, "is_watered", False) and not getattr(p, "is_mature", False)),
            }
        return snap_out
