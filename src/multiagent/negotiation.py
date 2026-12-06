"""
src/multiagent/negotiation.py - Skenario B Kompetitif: Perang Harga (Prisoner's Dilemma & Nash).

Menghubungkan teori Game Theory (Slide 11) langsung ke Shop (`economy.py`):
  - Pak Tani (pemasok seeds_radish) vs Kang Penggiling (pemasok seeds_wheat)
  - Ruang strategi tiap ronde: {"JAGA", "BANTING"}
  - Matriks Payoff Normal-Form 2x2:
      (JAGA, JAGA)       = (6, 6)   [R = Reward kerja sama]
      (JAGA, BANTING)    = (2, 9)   [S = Sucker, T = Temptation]
      (BANTING, JAGA)    = (9, 2)
      (BANTING, BANTING) = (4, 4)   [P = Punishment / Pure Nash Equilibrium]
    Verifikasi aksioma Prisoner's Dilemma: T(9) > R(6) > P(4) > S(2) dan 2R(12) > T+S(11).
  - Dampak nyata ke Hero:
      Bila farmer memilih BANTING -> Shop.price_mods["seeds_radish"] = 0.8 (5 -> 4 koin)
      Bila miller memilih BANTING -> Shop.price_mods["seeds_wheat"]  = 0.8 (4 -> 3 koin)
      Jika memilih JAGA -> multiplier kembali ke 1.0 (harga dasar).
  - Melacak Cheap Talk (janji di MessageBoard) vs Aksi Aktual -> deteksi Betrayal.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


PAYOFF_MATRIX: Dict[Tuple[str, str], Tuple[int, int]] = {
    ("JAGA", "JAGA"): (6, 6),
    ("JAGA", "BANTING"): (2, 9),
    ("BANTING", "JAGA"): (9, 2),
    ("BANTING", "BANTING"): (4, 4),
}


@dataclass
class RoundOutcome:
    round_num: int
    actions: Dict[str, str]          # {"farmer": ..., "miller": ...}
    promises: Dict[str, str]         # {"farmer": ..., "miller": ...}
    payoffs: Dict[str, int]          # {"farmer": ..., "miller": ...}
    betrayals: List[str]             # daftar role yang melanggar janji
    shop_prices: Dict[str, int]      # {"seeds_radish": ..., "seeds_wheat": ...}


class PriceWarGame:
    """
    Mesin Prisoner's Dilemma dengan mekanisme Commit-Reveal simultan:
      - Pilihan masing-masing pemain dirahasiakan hingga keduanya submit (mencegah permainan sekuensial).
      - BANTING adalah Strictly Dominant Strategy sekaligus Pure Nash Equilibrium (4, 4).
      - Mendukung horizon tetap (1 atau 5 ronde) maupun horizon tak tentu (probabilitas lanjut delta).
    """

    def __init__(self, max_rounds: int = 5, horizon_type: str = "fixed", delta: float = 0.80):
        self.max_rounds = max(1, min(10, int(max_rounds)))
        self.horizon_type = horizon_type  # "fixed" | "indefinite"
        self.delta = max(0.0, min(0.99, float(delta)))
        self.active: bool = False
        self.round: int = 0
        self._committed: Dict[str, str] = {}  # rahasia sampai resolve_round (Commit-Reveal)
        self.promises: Dict[str, str] = {}
        self.history: List[RoundOutcome] = []
        self.cumulative_payoffs: Dict[str, int] = {"farmer": 0, "miller": 0}
        self.betrayal_count: int = 0

    def start(self, max_rounds: int = 5, horizon_type: str = "fixed", delta: float = 0.80):
        self.max_rounds = max(1, min(10, int(max_rounds)))
        self.horizon_type = horizon_type
        self.delta = max(0.0, min(0.99, float(delta)))
        self.active = True
        self.round = 1
        self._committed.clear()
        self.promises.clear()
        self.history.clear()
        self.cumulative_payoffs = {"farmer": 0, "miller": 0}
        self.betrayal_count = 0

    def stop(self):
        self.active = False

    def record_promise(self, role: str, promised_stance: str):
        st = promised_stance.strip().upper()
        if role in ("farmer", "miller") and st in ("JAGA", "BANTING"):
            self.promises[role] = st

    def submit_stance(self, role: str, stance: str) -> Tuple[bool, str]:
        if not self.active:
            return False, "Perang Harga belum dimulai."
        if role not in ("farmer", "miller"):
            return False, "Hanya farmer atau miller yang ikut Perang Harga."
        st = stance.strip().upper()
        if st not in ("JAGA", "BANTING"):
            return False, f"Stance '{stance}' tidak valid."
        if role in self._committed:
            return False, f"{role} sudah commit stance untuk ronde {self.round}."
        self._committed[role] = st
        return True, f"{role} commit stance (tersembunyi) untuk ronde {self.round}/{self.max_rounds}."

    def ready_to_resolve(self) -> bool:
        return self.active and ("farmer" in self._committed) and ("miller" in self._committed)

    def resolve_round(self, shop: Any = None) -> Optional[RoundOutcome]:
        if not self.ready_to_resolve():
            return None
        act_f = self._committed["farmer"]
        act_m = self._committed["miller"]
        pf, pm = PAYOFF_MATRIX[(act_f, act_m)]
        self.cumulative_payoffs["farmer"] += pf
        self.cumulative_payoffs["miller"] += pm

        betrayals: List[str] = []
        if self.promises.get("farmer") == "JAGA" and act_f == "BANTING":
            betrayals.append("farmer")
            self.betrayal_count += 1
        if self.promises.get("miller") == "JAGA" and act_m == "BANTING":
            betrayals.append("miller")
            self.betrayal_count += 1

        shop_prices = {"seeds_radish": 5, "seeds_wheat": 4}
        if shop is not None and hasattr(shop, "set_price_modifier"):
            shop.set_price_modifier("seeds_radish", 0.8 if act_f == "BANTING" else 1.0)
            shop.set_price_modifier("seeds_wheat", 0.8 if act_m == "BANTING" else 1.0)
            shop_prices = {
                "seeds_radish": shop.get_buy_price("seeds_radish"),
                "seeds_wheat": shop.get_buy_price("seeds_wheat"),
            }

        outcome = RoundOutcome(
            round_num=self.round,
            actions={"farmer": act_f, "miller": act_m},
            promises=dict(self.promises),
            payoffs={"farmer": pf, "miller": pm},
            betrayals=betrayals,
            shop_prices=shop_prices,
        )
        self.history.append(outcome)
        self._committed.clear()
        self.promises.clear()

        if self.round >= self.max_rounds:
            self.active = False
        else:
            self.round += 1
        return outcome

    @staticmethod
    def is_strictly_dominant(strategy: str, matrix: Dict[Tuple[str, str], Tuple[int, int]] = PAYOFF_MATRIX) -> bool:
        """Memverifikasi apakah suatu strategi mendominasi secara ketat (Strictly Dominant)."""
        other = "JAGA" if strategy == "BANTING" else "BANTING"
        dom_f = all(matrix[(strategy, opp)][0] > matrix[(other, opp)][0] for opp in ("JAGA", "BANTING"))
        dom_m = all(matrix[(opp, strategy)][1] > matrix[(opp, other)][1] for opp in ("JAGA", "BANTING"))
        return dom_f and dom_m

    @staticmethod
    def find_pure_nash_equilibria(
        matrix: Dict[Tuple[str, str], Tuple[int, int]] = PAYOFF_MATRIX
    ) -> List[Tuple[str, str]]:
        """Menghitung seluruh Pure Strategy Nash Equilibrium dari matriks payoff 2x2."""
        strategies = ("JAGA", "BANTING")
        equilibria: List[Tuple[str, str]] = []
        for s_f in strategies:
            for s_m in strategies:
                pf, pm = matrix[(s_f, s_m)]
                best_f = max(matrix[(alt_f, s_m)][0] for alt_f in strategies)
                best_m = max(matrix[(s_f, alt_m)][1] for alt_m in strategies)
                if pf == best_f and pm == best_m:
                    equilibria.append((s_f, s_m))
        return equilibria

    @staticmethod
    def critical_delta_grim(matrix: Dict[Tuple[str, str], Tuple[int, int]] = PAYOFF_MATRIX) -> float:
        """Ambang kritis discount factor delta untuk strategi Grim Trigger: (T - R) / (T - P)."""
        R = float(matrix[("JAGA", "JAGA")][0])
        T = float(matrix[("BANTING", "JAGA")][0])
        P = float(matrix[("BANTING", "BANTING")][0])
        return round((T - R) / max(1e-9, T - P), 4)

    @staticmethod
    def critical_delta_tft(matrix: Dict[Tuple[str, str], Tuple[int, int]] = PAYOFF_MATRIX) -> float:
        """Ambang kritis discount factor delta untuk strategi Tit-for-Tat: max((T-R)/(T-P), (T-R)/(R-S))."""
        R = float(matrix[("JAGA", "JAGA")][0])
        T = float(matrix[("BANTING", "JAGA")][0])
        P = float(matrix[("BANTING", "BANTING")][0])
        S = float(matrix[("JAGA", "BANTING")][0])
        return round(max((T - R) / max(1e-9, T - P), (T - R) / max(1e-9, R - S)), 4)

    @staticmethod
    def simulate_pure_strategy_duel(
        strat_a: str,
        strat_b: str,
        delta: float = 0.80,
        horizon: int = 20,
        matrix: Dict[Tuple[str, str], Tuple[int, int]] = PAYOFF_MATRIX,
    ) -> Dict[str, float]:
        """Simulasi analitik pure-strategy (AlwaysDefect, Grim, TitForTat) tanpa LLM."""
        hist_a: List[str] = []
        hist_b: List[str] = []
        total_a = 0.0
        total_b = 0.0
        undisc_a = 0.0
        undisc_b = 0.0
        grim_trig_a = False
        grim_trig_b = False

        def pick(strat: str, opp_hist: List[str], triggered: bool) -> str:
            if strat == "AlwaysDefect":
                return "BANTING"
            if strat == "AlwaysCooperate":
                return "JAGA"
            if strat == "Grim":
                return "BANTING" if triggered else "JAGA"
            if strat == "TitForTat":
                return "JAGA" if not opp_hist else opp_hist[-1]
            return "BANTING"

        for r in range(horizon):
            a = pick(strat_a, hist_b, grim_trig_a)
            b = pick(strat_b, hist_a, grim_trig_b)
            if b == "BANTING":
                grim_trig_a = True
            if a == "BANTING":
                grim_trig_b = True
            pa, pb = matrix[(a, b)]
            w = float(delta) ** r
            total_a += w * pa
            total_b += w * pb
            undisc_a += pa
            undisc_b += pb
            hist_a.append(a)
            hist_b.append(b)

        return {
            "discounted_a": round(total_a, 2),
            "discounted_b": round(total_b, 2),
            "undiscounted_a": round(undisc_a, 1),
            "undiscounted_b": round(undisc_b, 1),
        }

    @classmethod
    def delta_sweep(
        cls,
        deltas: Tuple[float, ...] = (0.0, 0.25, 0.45, 0.60, 0.75, 0.85, 0.95),
        horizon: int = 20,
    ) -> List[Dict[str, Any]]:
        """Menghitung payoff terdiskonto AlwaysDefect vs Grim vs TitForTat melintasi grid delta."""
        c_grim = cls.critical_delta_grim()
        c_tft = cls.critical_delta_tft()
        rows: List[Dict[str, Any]] = []
        for d in deltas:
            coop_tft = cls.simulate_pure_strategy_duel("TitForTat", "TitForTat", delta=d, horizon=horizon)["discounted_a"]
            defect_grim = cls.simulate_pure_strategy_duel("AlwaysDefect", "Grim", delta=d, horizon=horizon)["discounted_a"]
            mut_def = cls.simulate_pure_strategy_duel("AlwaysDefect", "AlwaysDefect", delta=d, horizon=horizon)["discounted_a"]
            rows.append({
                "delta": d,
                "coop_sustainable_grim": d >= c_grim,
                "coop_sustainable_tft": d >= c_tft,
                "discounted_tft_vs_tft": coop_tft,
                "discounted_defect_vs_grim": defect_grim,
                "discounted_all_defect": mut_def,
            })
        return rows

    def snapshot(self) -> Dict[str, Any]:
        """Snapshot aman Commit-Reveal: hanya mengungkapkan siapa yang sudah commit, BUKAN pilihannya."""
        return {
            "active": self.active,
            "round": self.round,
            "max_rounds": self.max_rounds,
            "horizon_type": self.horizon_type,
            "delta": self.delta,
            "submitted_roles": {r: (r in self._committed) for r in ("farmer", "miller")},
            "payoff_matrix": {f"{k[0]}_{k[1]}": list(v) for k, v in PAYOFF_MATRIX.items()},
            "strictly_dominant": "BANTING" if self.is_strictly_dominant("BANTING") else None,
            "nash": self.find_pure_nash_equilibria(),
            "cumulative_payoffs": dict(self.cumulative_payoffs),
            "betrayal_count": self.betrayal_count,
            "history": [
                {
                    "round": h.round_num,
                    "actions": dict(h.actions),
                    "payoffs": dict(h.payoffs),
                    "betrayals": list(h.betrayals),
                    "shop_prices": dict(h.shop_prices),
                }
                for h in self.history[-5:]
            ],
        }

