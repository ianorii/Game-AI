"""
src/mcp_bridge/bridge.py - CommandQueue thread-safe, Executor.pump, dan SnapshotPublisher.
"""

from __future__ import annotations

from collections import deque
from concurrent.futures import Future
import copy
from dataclasses import dataclass, field
import threading
import time
from typing import Any, Deque, Dict, Optional

from mcp_bridge.config import BRIDGE_CONFIG, COMPANION_ROLES, ROLE_TOOLS
from mcp_bridge.contract import ContractManager


@dataclass
class Command:
    role: str
    tool: str
    args: Dict[str, Any]
    reason: str
    future: Future = field(default_factory=Future)
    source: str = "agent"


class CommandQueue:
    """Antrean perintah thread-safe dari thread klien/MCP ke main thread game."""

    def __init__(self):
        self._lock = threading.Lock()
        self._items: Deque[Command] = deque()

    def push(self, cmd: Command):
        with self._lock:
            self._items.append(cmd)

    def pop_batch(self, max_items: int) -> list[Command]:
        batch: list[Command] = []
        with self._lock:
            while self._items and len(batch) < max_items:
                batch.append(self._items.popleft())
        return batch

    def clear(self):
        with self._lock:
            while self._items:
                cmd = self._items.popleft()
                if not cmd.future.done():
                    cmd.future.set_result({
                        "ok": False,
                        "error": "Antrean dibersihkan saat reset kontrak.",
                        "error_type": "reset",
                    })

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


class SnapshotPublisher:
    """Menerbitkan salinan snapshot immutable tiap SNAPSHOT_INTERVAL sim-detik."""

    def __init__(self, contract: ContractManager):
        self.contract = contract
        self._lock = threading.Lock()
        self._snapshots: Dict[str, Dict[str, Any]] = {}
        self._last_publish_sim: float = -999.0

    def publish_now(self):
        roles = (
            self.contract.active_roles()
            if hasattr(self.contract, "active_roles")
            else tuple(ROLE_TOOLS.keys())
        )
        built = {
            role: self.contract.build_role_snapshot(role)
            for role in roles
        }
        with self._lock:
            self._snapshots = built
            self._last_publish_sim = self.contract.sim_time()

    def maybe_publish(self, force: bool = False):
        sim_t = self.contract.sim_time()
        interval = float(BRIDGE_CONFIG["SNAPSHOT_INTERVAL"])
        if force or sim_t < self._last_publish_sim or (sim_t - self._last_publish_sim) >= interval:
            self.publish_now()

    def get_snapshot(self, role: str) -> Dict[str, Any]:
        with self._lock:
            snap = self._snapshots.get(role)
        if snap is None:
            return {}
        return copy.deepcopy(snap)


class Executor:
    """Eksekutor main-thread yang memompa CommandQueue hingga MAX_CMDS_PER_FRAME per frame."""

    def __init__(self, contract: ContractManager, queue: CommandQueue, snapshot_publisher: SnapshotPublisher):
        self.contract = contract
        self.queue = queue
        self.snapshot_publisher = snapshot_publisher

    def _execute_command(self, cmd: Command) -> Dict[str, Any]:
        if cmd.tool == "run_skill":
            skill_name = str(cmd.args.get("name", ""))
            extra_params = {k: v for k, v in cmd.args.items() if k != "name"}
            ok, msg, err = self.contract.trigger_run_skill(
                role=cmd.role,
                skill_name=skill_name,
                reason=cmd.reason,
                source=cmd.source,
                params=extra_params or None,
            )
            self.contract.record_log(cmd.role, cmd.tool, cmd.reason, ok, err, source=cmd.source)
            if ok:
                return {"ok": True, "result": {"status": msg, "skill": skill_name}}
            return {"ok": False, "error": msg, "error_type": err}

        if cmd.tool == "post_message":
            to = str(cmd.args.get("to", ""))
            content = str(cmd.args.get("content", ""))
            intent = cmd.args.get("intent")
            if intent is not None:
                intent = str(intent).strip().upper()
            reply_to = cmd.args.get("reply_to")
            ok, payload, err = self.contract.trigger_post_message(
                role=cmd.role,
                to=to,
                content=content,
                intent=intent,
                reason=cmd.reason,
                reply_to=reply_to,
            )
            display_txt = None
            if ok and to == "PEMAIN":
                short_sender = {
                    "farmer": "Tani",
                    "miller": "Kang",
                    "assistant": "Asisten",
                    "diki": "Diki",
                    "dipi": "Dipi",
                }.get(cmd.role, cmd.role)
                display_txt = f"{short_sender} -> PEMAIN: {content}"
            self.contract.record_log(cmd.role, cmd.tool, cmd.reason, ok, err, source=cmd.source, display_text=display_txt)
            if ok:
                return {"ok": True, "result": payload}
            return {"ok": False, "error": payload, "error_type": err}

        if cmd.tool == "submit_price_stance":
            stance = str(cmd.args.get("stance", ""))
            ok, payload, err = self.contract.trigger_submit_stance(
                role=cmd.role,
                stance=stance,
                reason=cmd.reason,
                source=cmd.source,
            )
            self.contract.record_log(cmd.role, cmd.tool, cmd.reason, ok, err, source=cmd.source)
            if ok:
                return {"ok": True, "result": payload}
            return {"ok": False, "error": payload, "error_type": err}

        self.contract.record_log(cmd.role, cmd.tool, cmd.reason, False, "unknown_tool", source=cmd.source)
        return {"ok": False, "error": f"Tool '{cmd.tool}' tidak dikenal.", "error_type": "unknown_tool"}

    def pump(self, max_cmds: Optional[int] = None) -> int:
        """Jalankan maksimal `max_cmds` perintah dari antrean di main thread tanpa blocking."""
        limit = int(BRIDGE_CONFIG["MAX_CMDS_PER_FRAME"]) if max_cmds is None else max(1, int(max_cmds))
        cmds = self.queue.pop_batch(limit)
        executed = 0
        for cmd in cmds:
            if cmd.future.cancelled():
                continue
            try:
                res = self._execute_command(cmd)
            except Exception as exc:
                res = {"ok": False, "error": str(exc), "error_type": "internal_error"}
            if not cmd.future.done():
                cmd.future.set_result(res)
            executed += 1
        if executed > 0:
            self.snapshot_publisher.publish_now()
        return executed


class MCPBridge:
    """Bundel runtime ContractManager + CommandQueue + SnapshotPublisher + Executor."""

    def __init__(self, contract: Any):
        self.contract = contract
        self.queue = CommandQueue()
        self.snapshot_publisher = SnapshotPublisher(contract)
        self.executor = Executor(contract, self.queue, self.snapshot_publisher)
        self.contract._bridge_sync = self._on_contract_sync
        self._roles: Tuple[str, ...] = (
            COMPANION_ROLES
            if getattr(contract, "is_companions_mode", False)
            else ("farmer", "miller", "assistant")
        )
        self._conn_lock = threading.Lock()
        self._last_seen_wall: Dict[str, float] = {}
        self._agent_labels: Dict[str, Optional[str]] = {r: None for r in self._roles}
        if hasattr(self.contract, "_conn_probe"):
            grace = float(BRIDGE_CONFIG.get("LIVENESS_TIMEOUT_SEC", 10.0))
            self.contract._conn_probe = lambda: self.connection_status(timeout_sec=grace)
        self.snapshot_publisher.publish_now()

    def touch_role(self, role: str):
        """Catat timestamp wall terakhir peran menghubungi server MCP."""
        if role in self._roles:
            with self._conn_lock:
                self._last_seen_wall[role] = time.monotonic()

    def set_agent_label(self, role: str, label: Optional[str]):
        """Simpan label sumber agen dari header X-Agent-Label (None bila header absen)."""
        if role in self._roles:
            clean = label.strip()[:24] if isinstance(label, str) and label.strip() else None
            with self._conn_lock:
                self._agent_labels[role] = clean

    def agent_labels(self) -> Dict[str, Optional[str]]:
        """Kembalikan snapshot label sumber agen per peran."""
        with self._conn_lock:
            return dict(self._agent_labels)

    def connection_status(self, timeout_sec: float = 20.0) -> Dict[str, bool]:
        """Kembalikan status koneksi per peran dalam `timeout_sec` detik terakhir."""
        now = time.monotonic()
        with self._conn_lock:
            return {
                r: (r in self._last_seen_wall and (now - self._last_seen_wall[r]) <= timeout_sec)
                for r in self._roles
            }

    def _on_contract_sync(self, clear_queue: bool):
        if clear_queue:
            self.queue.clear()
        else:
            self.snapshot_publisher.publish_now()

    def start_contract(self):
        self.queue.clear()
        self.contract.start()
        self.snapshot_publisher.publish_now()

    def reset_contract(self):
        self.queue.clear()
        self.contract.reset_all()
        self.snapshot_publisher.publish_now()

    def step(self, dt: float):
        """Dipanggil dari main loop tiap frame saat --mcp-bridge aktif."""
        self.executor.pump()
        prev_batch = self.contract.current_batch
        prev_state = self.contract.state
        prev_phase = self.contract._phase
        prev_seq = self.contract.seq
        self.contract.update(dt)
        changed = (
            self.contract.current_batch != prev_batch
            or self.contract.state != prev_state
            or self.contract._phase != prev_phase
            or self.contract.seq != prev_seq
        )
        self.snapshot_publisher.maybe_publish(force=changed)
