"""
src/llm/worker.py - Worker Non-Blocking berbasis Thread + Queue + Epoch/Request-ID.

Menjamin:
  - Maksimal 1 panggilan LLM in-flight per agen pada satu waktu.
  - Game loop utama tidak pernah memblokir menunggu jaringan/model (poll O(1) per tick).
  - Epoch & Request-ID guarding: respons yang datang terlambat (pasca timeout/fallback,
    reset skenario, toggle provider, atau load game) dibuang bersih sebagai stale response.
  - Snapshot state dibangun sepenuhnya di main thread sebelum submit; worker thread tidak
    pernah menyentuh surface Pygame maupun state game.
"""

from dataclasses import dataclass
import queue
import threading
import time
import uuid
from typing import Callable, Dict, Optional

from llm.client import LLMResponse


@dataclass
class LLMTaskTicket:
    """Tiket tugas inferensi asinkron untuk satu agen."""
    ticket_id: str
    request_id: int
    epoch: int
    agent_name: str
    submitted_wall_time: float
    timeout_sec: float
    done: bool = False
    timed_out: bool = False
    response: Optional[LLMResponse] = None


class AsyncLLMWorker:
    """Eksekutor thread background + Queue non-blocking dengan proteksi stale response."""

    def __init__(self, timeout_sec: float = 5.0):
        self.timeout_sec = float(timeout_sec)
        self._result_queue: queue.Queue = queue.Queue()
        self._in_flight: Dict[str, LLMTaskTicket] = {}
        self._epochs: Dict[str, int] = {}
        self._next_req_id: int = 1
        self._lock = threading.Lock()
        self.stale_dropped_count: int = 0

    def get_epoch(self, agent_name: str) -> int:
        with self._lock:
            return self._epochs.get(agent_name, 0)

    def bump_epoch(self, agent_name: Optional[str] = None):
        """Menaikkan epoch agar seluruh respons in-flight lama otomatis dibuang."""
        with self._lock:
            if agent_name is None:
                names = set(self._epochs.keys()) | set(self._in_flight.keys())
                for nm in names:
                    self._epochs[nm] = self._epochs.get(nm, 0) + 1
                self._in_flight.clear()
            else:
                self._epochs[agent_name] = self._epochs.get(agent_name, 0) + 1
                self._in_flight.pop(agent_name, None)

    def is_busy(self, agent_name: str) -> bool:
        with self._lock:
            return agent_name in self._in_flight

    def submit(self, agent_name: str, fn: Callable[[], LLMResponse],
               timeout_sec: Optional[float] = None) -> Optional[LLMTaskTicket]:
        """Mengirim pekerjaan inferensi ke daemon thread bila agen tidak sedang sibuk."""
        t_out = float(timeout_sec or self.timeout_sec)
        with self._lock:
            if agent_name in self._in_flight:
                return None
            ep = self._epochs.get(agent_name, 0)
            req_id = self._next_req_id
            self._next_req_id += 1
            ticket = LLMTaskTicket(
                ticket_id=uuid.uuid4().hex[:10],
                request_id=req_id,
                epoch=ep,
                agent_name=agent_name,
                submitted_wall_time=time.monotonic(),
                timeout_sec=t_out,
            )
            self._in_flight[agent_name] = ticket

        def _runner():
            try:
                resp = fn()
            except Exception as exc:
                resp = LLMResponse(raw_text="", error=f"Worker exception: {exc}")
            self._result_queue.put((ticket.ticket_id, req_id, ep, agent_name, resp))

        th = threading.Thread(target=_runner, daemon=True, name=f"LLMWorker-{agent_name}-{req_id}")
        th.start()
        return ticket

    def poll_completed(self) -> Dict[str, LLMTaskTicket]:
        """
        Mengambil tiket selesai di main thread dan membuang respons stale (epoch/request_id kadaluarsa).
        Kompleksitas O(1) terhadap loop game 60 FPS.
        """
        finished: Dict[str, LLMTaskTicket] = {}

        while True:
            try:
                tid, req_id, ep, agent_name, resp = self._result_queue.get_nowait()
            except queue.Empty:
                break
            with self._lock:
                cur_epoch = self._epochs.get(agent_name, 0)
                cur = self._in_flight.get(agent_name)
                if ep != cur_epoch or cur is None or cur.ticket_id != tid or cur.request_id != req_id:
                    # Stale response (datang sesudah timeout, reset, atau ganti provider) -> buang!
                    self.stale_dropped_count += 1
                    continue
                cur.done = True
                cur.response = resp
                finished[agent_name] = cur
                del self._in_flight[agent_name]

        # Cek timeout berbasis wall clock -> naikkan epoch agar hasil terlambat dibuang
        now = time.monotonic()
        with self._lock:
            expired_agents = []
            for agent_name, ticket in self._in_flight.items():
                if (now - ticket.submitted_wall_time) >= ticket.timeout_sec:
                    ticket.done = True
                    ticket.timed_out = True
                    ticket.response = LLMResponse(
                        raw_text="",
                        latency_ms=(now - ticket.submitted_wall_time) * 1000.0,
                        error=f"Timeout melebihi {ticket.timeout_sec:.1f}s -> fallback ke HTN",
                    )
                    finished[agent_name] = ticket
                    expired_agents.append(agent_name)
            for ag in expired_agents:
                self._epochs[ag] = self._epochs.get(ag, 0) + 1
                del self._in_flight[ag]

        return finished
