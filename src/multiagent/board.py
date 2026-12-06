"""
src/multiagent/board.py - Channel Komunikasi Multi-Agent (MessageBoard).

Memisahkan secara tegas komponen Komunikasi (MessageBoard) dari Koordinasi (TaskLedger).
Mendukung field `trusted=False` untuk menandai pesan pengunjung/papan pengumuman tak terpercaya
guna mendemonstrasikan pertahanan Prompt Injection di harness.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Set


@dataclass
class BoardMessage:
    msg_id: int
    sender: str
    recipient: str  # Nama agen spesifik atau "ALL"
    msg_type: str   # INFO, HANDOFF, PROMISE, ALERT, INJECTION_TEST
    content: str
    sim_time: float = 0.0
    trusted: bool = True
    read_by: Set[str] = field(default_factory=set)

    def to_dict(self) -> Dict[str, object]:
        return {
            "id": self.msg_id,
            "sender": self.sender,
            "to": self.recipient,
            "type": self.msg_type,
            "content": self.content,
            "sim_time": round(self.sim_time, 1),
            "trusted": self.trusted,
        }


class MessageBoard:
    """Papan pesan asinkron antar agen NPC Sunnyside."""

    def __init__(self, max_history: int = 40):
        self.max_history = max_history
        self._next_id = 1
        self.messages: List[BoardMessage] = []

    def clear(self):
        self.messages.clear()
        self._next_id = 1

    def post(
        self,
        sender: str,
        recipient: str,
        msg_type: str,
        content: str,
        sim_time: float = 0.0,
        trusted: bool = True,
    ) -> BoardMessage:
        msg = BoardMessage(
            msg_id=self._next_id,
            sender=sender,
            recipient=recipient,
            msg_type=msg_type,
            content=str(content)[:160],
            sim_time=sim_time,
            trusted=trusted,
        )
        self._next_id += 1
        self.messages.append(msg)
        if len(self.messages) > self.max_history:
            self.messages.pop(0)
        return msg

    def peek_inbox(self, agent_name: str, limit: int = 5) -> List[BoardMessage]:
        """Mengintip pesan belum dibaca untuk agen tertentu tanpa menandai terbaca."""
        unread = [
            m for m in self.messages
            if m.sender != agent_name
            and (m.recipient == agent_name or m.recipient == "ALL")
            and agent_name not in m.read_by
        ]
        return unread[-limit:]

    def read_inbox(self, agent_name: str, mark_read: bool = True, limit: int = 6) -> List[BoardMessage]:
        inbox = self.peek_inbox(agent_name, limit=limit)
        if mark_read:
            for m in inbox:
                m.read_by.add(agent_name)
        return inbox

    def recent_messages(self, limit: int = 5) -> List[BoardMessage]:
        return self.messages[-limit:]

