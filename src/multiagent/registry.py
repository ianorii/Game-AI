"""
src/multiagent/registry.py - A2A-Style AgentCard Registry untuk Agen Desa Sunnyside.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class AgentCard:
    """Kartu identitas kapabilitas agen (mengikuti konsep A2A Agent Card)."""
    name: str
    role: str
    skills: List[str]
    tools: List[str]
    location: str
    peas_summary: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "role": self.role,
            "skills": list(self.skills),
            "tools": list(self.tools),
            "location": self.location,
            "peas": self.peas_summary,
        }


class AgentRegistry:
    """Direktori kartu agen untuk discovery spesialisasi sebelum delegasi tugas."""

    def __init__(self):
        self._cards: Dict[str, AgentCard] = {}

    def register(self, card: AgentCard):
        self._cards[card.name] = card

    def get(self, name: str) -> Optional[AgentCard]:
        return self._cards.get(name)

    def find_by_skill(self, skill: str) -> List[AgentCard]:
        return [c for c in self._cards.values() if skill in c.skills]

    def find_by_role(self, role: str) -> List[AgentCard]:
        return [c for c in self._cards.values() if c.role == role]

    def all_cards(self) -> List[AgentCard]:
        return list(self._cards.values())


def build_default_agent_registry() -> AgentRegistry:
    reg = AgentRegistry()
    reg.register(AgentCard(
        name="Penjaga Toko",
        role="shopkeeper",
        skills=[],
        tools=["get_state", "read_inbox", "post_message", "say", "create_task", "assign_task", "retrieve_knowledge"],
        location="shop",
        peas_summary="P: Pesanan terpenuhi & harga stabil | E: Toko, Ledger, Board",
    ))
    reg.register(AgentCard(
        name="Pak Tani",
        role="farmer",
        skills=["manage_farm", "care_animals"],
        tools=["get_state", "list_skills", "run_skill", "read_inbox", "post_message", "say", "claim_task", "submit_price_stance", "retrieve_knowledge"],
        location="farm",
        peas_summary="P: T1/T2 tepat waktu, 0 aksi invalid | E: Ladang, Kandang, Toko",
    ))
    reg.register(AgentCard(
        name="Kang Penggiling",
        role="miller",
        skills=["mill_cycle"],
        tools=["get_state", "list_skills", "run_skill", "read_inbox", "post_message", "say", "claim_task", "submit_price_stance", "retrieve_knowledge"],
        location="windmill",
        peas_summary="P: T3 tepat waktu, tanpa bentrok lock | E: Kincir, Sungai, Toko",
    ))
    return reg

