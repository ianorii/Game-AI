"""
src/llm/memory.py - Arsitektur Memory 4 Lapis untuk Agen LLM (Materi 10).

Terdiri atas:
  1. ShortTermMemory  : Buffer percakapan/observasi bergulir dengan peringkasan pesan lama.
  2. EpisodicMemory   : Log event & Reflection Lesson JSONL (sim_time, round, action, result, lesson).
  3. SemanticRAG      : Basis pengetahuan JSON yang dibangkitkan otomatis saat startup dari
                        data/planning/npc.htn, src/inventory.py, src/economy.py, src/config.py,
                        menggunakan TF-IDF murni Python (top-k = 3).
  4. ProceduralMemory : Daftar skill & method dari data/planning/npc.htn sehingga memory
                        prosedural tidak menyimpang dari domain nyata.
"""

from collections import Counter, deque
from dataclasses import dataclass, field
import json
import logging
import math
import os
import re
from typing import Any, Deque, Dict, List, Optional, Tuple


logger = logging.getLogger(__name__)
_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+")

STOPWORDS = {
    "yang", "dan", "di", "ke", "dari", "untuk", "pada", "dengan", "atau", "ini", "itu",
    "adalah", "akan", "jika", "bila", "saat", "agar", "bisa", "dapat", "ada", "oleh",
    "the", "is", "are", "to", "for", "of", "in", "on", "at", "and", "or", "with", "as",
    "dalam", "lebih", "hanya", "jika", "belum", "sudah", "tidak", "harus", "jadi",
}


def _tokenize(text: str) -> List[str]:
    return [
        tok.lower() for tok in _TOKEN_RE.findall(text or "")
        if len(tok) > 1 and tok.lower() not in STOPWORDS
    ]


class ShortTermMemory:
    """Buffer konteks bergulir berkapasitas terbatas dengan rangkuman otomatis pesan lama."""

    def __init__(self, max_turns: int = 6, max_summary_chars: int = 420):
        self.max_turns = max_turns
        self.max_summary_chars = max_summary_chars
        self.turns: Deque[Dict[str, str]] = deque()
        self.summary: str = ""

    def add(self, role: str, text: str):
        clean = str(text).strip()
        if not clean:
            return
        self.turns.append({"role": role, "text": clean[:240]})
        while len(self.turns) > self.max_turns:
            evicted = self.turns.popleft()
            snippet = f"[{evicted['role']}] {evicted['text'][:70]}"
            self.summary = (self.summary + " | " + snippet).strip(" |")
            if len(self.summary) > self.max_summary_chars:
                self.summary = "..." + self.summary[-self.max_summary_chars:]

    def render(self) -> str:
        parts = []
        if self.summary:
            parts.append(f"Ringkasan lama: {self.summary}")
        for t in self.turns:
            parts.append(f"{t['role']}: {t['text']}")
        return "\n".join(parts)

    def estimate_tokens(self) -> int:
        return max(1, len(self.render()) // 4)

    def reset(self):
        self.turns.clear()
        self.summary = ""


@dataclass
class EpisodeEvent:
    sim_time: float
    round_num: int
    agent: str
    action: str
    args: Dict[str, Any]
    success: bool
    observation: str
    lesson: Optional[str] = None
    lesson_source: Optional[str] = None  # "harness_template" | "llm_reflection"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sim_time": round(self.sim_time, 2),
            "round": self.round_num,
            "agent": self.agent,
            "action": self.action,
            "args": self.args,
            "success": self.success,
            "observation": self.observation,
            "lesson": self.lesson,
            "lesson_source": self.lesson_source,
        }


class EpisodicMemory:
    """Menyimpan jejak kejadian historis serta Reflection/Template Lessons di memori + JSONL."""

    def __init__(self, path: Optional[str] = None, max_in_memory: int = 60):
        self.path = path
        self.max_in_memory = max_in_memory
        self.events: List[EpisodeEvent] = []
        self.lessons: List[str] = []
        self.error_count: int = 0
        if self.path:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)

    def reset(self, clear_file: bool = False):
        """Membersihkan memori episodik antar-sesi agar eksperimen tidak terkontaminasi."""
        self.events.clear()
        self.lessons.clear()
        if clear_file and self.path and os.path.exists(self.path):
            try:
                with open(self.path, "w", encoding="utf-8"):
                    pass
            except Exception as exc:
                logger.warning("EpisodicMemory gagal membersihkan file '%s': %s", self.path, exc)

    def log_event(self, event: EpisodeEvent):
        self.events.append(event)
        if len(self.events) > self.max_in_memory:
            self.events.pop(0)
        if event.lesson and event.lesson not in self.lessons:
            self.lessons.append(event.lesson)
            if len(self.lessons) > 12:
                self.lessons.pop(0)
        if self.path:
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
            except Exception as exc:
                self.error_count += 1
                logger.warning("EpisodicMemory gagal menulis event ke '%s': %s", self.path, exc)

    def store_lesson(self, lesson: str, agent: str, sim_time: float = 0.0,
                     round_num: int = 0, source: str = "harness_template"):
        clean = str(lesson).strip()
        if not clean:
            return
        ev = EpisodeEvent(
            sim_time=sim_time,
            round_num=round_num,
            agent=agent,
            action="reflection",
            args={},
            success=False,
            observation=f"Catatan pelajaran ({source})",
            lesson=clean,
            lesson_source=source,
        )
        self.log_event(ev)

    def recent_events(self, limit: int = 5) -> List[EpisodeEvent]:
        return self.events[-limit:]

    def relevant_lessons(self, query: str = "", limit: int = 3) -> List[str]:
        if not self.lessons:
            return []
        if not query:
            return self.lessons[-limit:]
        q_tokens = set(_tokenize(query))
        scored = []
        for idx, ls in enumerate(self.lessons):
            overlap = len(q_tokens & set(_tokenize(ls)))
            scored.append((overlap, idx, ls))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [x[2] for x in scored[:limit]]


class SemanticRAG:
    """
    Basis pengetahuan semantik dengan retrieval TF-IDF murni Python (top-3).
    Otomatis disusun dari data kode nyata (npc.htn, inventory.py, economy.py, config.py)
    plus dokumen tambahan di data/llm/knowledge/*.json bila ada.
    """

    def __init__(self, knowledge_dir: str = os.path.join("data", "llm", "knowledge")):
        self.knowledge_dir = knowledge_dir
        self.chunks: List[Dict[str, str]] = []
        self._tf: List[Counter] = []
        self._idf: Dict[str, float] = {}
        self.last_hits: List[Tuple[str, float, str]] = []
        self.error_count: int = 0
        self.rebuild_from_game_sources()

    def rebuild_from_game_sources(self):
        chunks: List[Dict[str, str]] = []

        # 1. Lokasi Desa dari config.py
        try:
            import config
            locs = getattr(config, "NPC_LOCATIONS", getattr(config, "LOCATIONS", {}))
            for loc_name, pos in locs.items():
                chunks.append({
                    "id": f"loc:{loc_name}",
                    "text": f"Lokasi {loc_name} berada di koordinat dunia {pos} Pulau Sunnyside.",
                })
        except Exception as exc:
            self.error_count += 1
            logger.warning("SemanticRAG gagal mengindeks lokasi dari config: %s", exc)

        # 2. Item & Harga Toko dari inventory.py & economy.py
        try:
            from inventory import ITEM_DEFINITIONS
            from economy import DEFAULT_SHOP_CATALOG, DEFAULT_SELL_PRICES
            for item_id, info in DEFAULT_SHOP_CATALOG.items():
                defn = ITEM_DEFINITIONS.get(item_id, {})
                chunks.append({
                    "id": f"shop_buy:{item_id}",
                    "text": (
                        f"Barang Toko (Beli): {item_id} ({info.get('name', item_id)}), "
                        f"harga dasar {info.get('price')} koin, stok awal {info.get('stock')}. "
                        f"{defn.get('desc', '')}"
                    ),
                })
            for item_id, price in DEFAULT_SELL_PRICES.items():
                defn = ITEM_DEFINITIONS.get(item_id, {})
                chunks.append({
                    "id": f"shop_sell:{item_id}",
                    "text": (
                        f"Barang Jual ke Toko: {item_id} ({defn.get('name', item_id)}), "
                        f"harga jual dasar {price} koin. {defn.get('desc', '')}"
                    ),
                })
        except Exception as exc:
            self.error_count += 1
            logger.warning("SemanticRAG gagal mengindeks katalog toko/item: %s", exc)

        # 3. Skill HTN nyata dari data/planning/npc.htn
        try:
            from planning.htn import parse_htn_file
            htn_path = os.path.join("data", "planning", "npc.htn")
            if os.path.exists(htn_path):
                dom = parse_htn_file(htn_path)
                for task_name, methods in dom.methods.items():
                    m_desc = ", ".join(
                        f"{m.method_name}(pre={m.preconditions}, steps={' '.join(str(st) for st in m.subtasks)})"
                        for m in methods
                    )
                    chunks.append({
                        "id": f"htn:{task_name}",
                        "text": f"Skill HTN {task_name}: metode tersedia [{m_desc}].",
                    })
        except Exception as exc:
            self.error_count += 1
            logger.warning("SemanticRAG gagal mengindeks domain HTN '%s': %s", os.path.join("data", "planning", "npc.htn"), exc)

        # 4. Aturan ekonomi & Prisoner's Dilemma + knowledge JSON eksternal
        chunks.append({
            "id": "rule:festival",
            "text": (
                "Aturan Pesanan Festival: Penjaga Toko membuat task T1 Panen Radish (Pak Tani -> manage_farm), "
                "T2 Beri Makan Hewan (Pak Tani -> care_animals), T3 Giling Gandum (Kang Penggiling -> mill_cycle), "
                "dan T4 Paket Festival siap jika T1-T3 beres."
            ),
        })
        chunks.append({
            "id": "rule:price_war",
            "text": (
                "Aturan Perang Harga Prisoner's Dilemma: Pak Tani memasok seeds_radish (harga dasar 5), "
                "Kang Penggiling memasok seeds_wheat (harga dasar 4). Aksi JAGA vs BANTING: "
                "(JAGA,JAGA)=(6,6), (JAGA,BANTING)=(2,9), (BANTING,JAGA)=(9,2), (BANTING,BANTING)=(4,4). "
                "BANTING menurunkan harga beli toko x0.8."
            ),
        })

        if os.path.isdir(self.knowledge_dir):
            for fname in sorted(os.listdir(self.knowledge_dir)):
                if not fname.endswith(".json"):
                    continue
                fpath = os.path.join(self.knowledge_dir, fname)
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, list):
                        for idx, entry in enumerate(data):
                            if isinstance(entry, dict) and entry.get("text"):
                                chunks.append({"id": entry.get("id", f"{fname}:{idx}"), "text": str(entry["text"])})
                except Exception:
                    continue

        self.chunks = chunks
        self._build_tfidf_index()

    def _build_tfidf_index(self):
        self._tf = []
        df: Counter = Counter()
        for ch in self.chunks:
            toks = _tokenize(ch["id"] + " " + ch["text"])
            counts = Counter(toks)
            self._tf.append(counts)
            for t in counts.keys():
                df[t] += 1
        n_docs = max(1, len(self.chunks))
        self._idf = {
            term: math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0
            for term, freq in df.items()
        }

    def retrieve(self, query: str, top_k: int = 3) -> List[Tuple[str, float, str]]:
        q_counts = Counter(_tokenize(query))
        if not q_counts or not self.chunks:
            self.last_hits = []
            return []

        q_vec = {t: c * self._idf.get(t, 1.0) for t, c in q_counts.items()}
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0

        scored: List[Tuple[str, float, str]] = []
        for idx, doc_counts in enumerate(self._tf):
            dot = 0.0
            d_sq = 0.0
            for t, c in doc_counts.items():
                w = c * self._idf.get(t, 1.0)
                d_sq += w * w
                if t in q_vec:
                    dot += w * q_vec[t]
            if dot > 0.0 and d_sq > 0.0:
                cos = dot / (q_norm * math.sqrt(d_sq))
                scored.append((self.chunks[idx]["id"], round(cos, 3), self.chunks[idx]["text"]))

        scored.sort(key=lambda x: x[1], reverse=True)
        self.last_hits = scored[:top_k]
        return self.last_hits


class ProceduralMemory:
    """Katalog skill prosedural yang dibangkitkan otomatis dari data/planning/npc.htn."""

    def __init__(self, htn_path: str = os.path.join("data", "planning", "npc.htn")):
        self.htn_path = htn_path
        self.skills: Dict[str, Dict[str, Any]] = {}
        self.error_count: int = 0
        self.reload()

    def reload(self):
        self.skills.clear()
        try:
            from planning.htn import parse_htn_file
            if os.path.exists(self.htn_path):
                dom = parse_htn_file(self.htn_path)
                for task_name, methods in dom.methods.items():
                    self.skills[task_name] = {
                        "name": task_name,
                        "methods": [
                            {
                                "method": m.method_name,
                                "preconditions": [list(p) for p in m.preconditions],
                                "subtasks": [f"{st.name}({', '.join(st.args)})" for st in m.subtasks],
                            }
                            for m in methods
                        ],
                    }
        except Exception as exc:
            self.error_count += 1
            logger.warning("ProceduralMemory gagal memuat '%s': %s", self.htn_path, exc)

    def list_skills_for_role(self, role: str) -> List[Dict[str, Any]]:
        role_map = {
            "farmer": ["manage_farm", "care_animals", "village_routine_farmer"],
            "miller": ["mill_cycle", "village_routine_miller"],
            "shopkeeper": [],
        }
        allowed = role_map.get(role, list(self.skills.keys()))
        return [self.skills[k] for k in allowed if k in self.skills]


@dataclass
class AgentMemory:
    """Pembungkus terpadu Short-Term, Episodic, Semantic RAG, dan Procedural Memory."""
    short_term: ShortTermMemory
    episodic: EpisodicMemory
    semantic_rag: SemanticRAG
    procedural: ProceduralMemory

    def error_count(self) -> int:
        return (
            int(getattr(self.episodic, "error_count", 0))
            + int(getattr(self.semantic_rag, "error_count", 0))
            + int(getattr(self.procedural, "error_count", 0))
        )
