"""
src/multiagent - Subsistem AI Multi-Agent (Materi 11: Kooperatif & Kompetitif).

Mencakup:
  - registry.py     : A2A AgentCard & AgentRegistry
  - board.py        : MessageBoard (komunikasi asynchronous antar agen + tanda trusted)
  - ledger.py       : TaskLedger & ResourceLock (koordinasi eksklusif, dependensi, timeout)
  - negotiation.py  : PriceWarGame (Prisoner's Dilemma, Nash Equilibrium, cheap-talk betrayal)
  - coordinator.py  : VillageMASManager yang mengintegrasikan 3 agen di Sunnyside Isle
"""

from multiagent.registry import AgentCard, AgentRegistry, build_default_agent_registry
from multiagent.board import MessageBoard, BoardMessage
from multiagent.ledger import TaskLedger, LedgerTask, ResourceLock
from multiagent.negotiation import PriceWarGame, RoundOutcome
from multiagent.coordinator import VillageMASManager

__all__ = [
    "AgentCard",
    "AgentRegistry",
    "build_default_agent_registry",
    "MessageBoard",
    "BoardMessage",
    "TaskLedger",
    "LedgerTask",
    "ResourceLock",
    "PriceWarGame",
    "RoundOutcome",
    "VillageMASManager",
]

