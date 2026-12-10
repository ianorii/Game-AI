"""
debug_overlay.py - Compatibility shim untuk DebugOverlay modular (`src/core/debug/`).

  [F1] Pathfinding      : A* + Dijkstra metrics, OPEN/CLOSED, klik-ke-gerak (Dota)
  [V]  Path Detail      : L1 (jalur bersih) -> L2 (+OPEN/CLOSED) -> L3 (+Dijkstra & hover f/g/h)
  [F2] CSP              : R1/R2/R3 checks, domain summary, hover alasan penolakan
  [F3] Local Search     : Simulated Annealing [O] (Temp, Delta, Accept%, Sparkline)
  [F4] Adversarial      : Minimax + Alpha-Beta Pruning (Live/Preview, Pure vs AB, Tree)
  [Shift+F5] Planning   : STRIPS automated planning monitor
  [Shift+F12] Toggle All: nyalakan/matikan seluruh overlay sekaligus
"""

from core.debug.cards import ACCENT_AMBER
from core.debug.overlay import DebugOverlay

__all__ = ["DebugOverlay", "ACCENT_AMBER"]
