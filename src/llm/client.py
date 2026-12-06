"""
src/llm/client.py - Klien LLM ringkas berbasis Python stdlib (urllib) + MockLLM + Record/Replay JSONL.

Provider yang didukung:
  - mock          : Fallback deterministik terstruktur (bukan LLM sungguhan; dilabeli 'MOCK')
  - ollama        : Server LLM lokal via HTTP (http://localhost:11434/api/chat)
  - openai_compat : Endpoint OpenAI-compatible (API key dari env OPENAI_API_KEY)
  - anthropic     : Anthropic Messages API (API key dari env ANTHROPIC_API_KEY)
"""

from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
import re
import socket
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional


DEFAULT_CONFIG_PATH = os.path.join("data", "llm", "config.json")
DEFAULT_MODELS_BY_PROVIDER: Dict[str, Optional[str]] = {
    "mock": "deterministic-mock",
    "ollama": "qwen2.5:3b",
    "openai_compat": "gpt-4o-mini",
    "anthropic": None,
}
logger = logging.getLogger(__name__)


def load_llm_config(config_path: str = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    """Memuat konfigurasi LLM dari JSON serta override environment variable."""
    cfg: Dict[str, Any] = {
        "provider": "mock",
        "model": DEFAULT_MODELS_BY_PROVIDER["ollama"],
        "ollama_url": "http://localhost:11434/api/chat",
        "openai_compat_url": "https://api.openai.com/v1/chat/completions",
        "anthropic_url": "https://api.anthropic.com/v1/messages",
        "timeout_sec": 5.0,
        "max_tokens": 512,
        "decision_interval_sim_sec": 4.0,
        "pd_round_min_sim_sec": 3.0,
        "pd_hints": True,
        "max_steps_per_cycle": 4,
        "record_trace": True,
        "trace_path": os.path.join("logs", "llm", "trace.jsonl"),
        "replay_path": os.path.join("logs", "llm", "trace.jsonl"),
        "episodic_path": os.path.join("logs", "llm", "episodes.jsonl"),
    }
    if config_path and os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception as exc:
            logger.warning("load_llm_config gagal membaca '%s': %s", config_path, exc)

    file_provider = str(cfg.get("provider", "mock")).strip().lower()
    env_provider = os.environ.get("LLM_PROVIDER", "").strip()
    if env_provider:
        cfg["provider"] = env_provider
    if "LLM_MODEL" in os.environ:
        cfg["model"] = os.environ["LLM_MODEL"].strip()
    elif env_provider and env_provider.lower() != file_provider:
        cfg["model"] = DEFAULT_MODELS_BY_PROVIDER.get(env_provider.lower()) or ""
    if os.environ.get("LLM_OPENAI_URL") or os.environ.get("OPENAI_BASE_URL"):
        cfg["openai_compat_url"] = (os.environ.get("LLM_OPENAI_URL") or os.environ.get("OPENAI_BASE_URL")).strip()
    if os.environ.get("LLM_OLLAMA_URL"):
        cfg["ollama_url"] = os.environ["LLM_OLLAMA_URL"].strip()
    if os.environ.get("LLM_ANTHROPIC_URL"):
        cfg["anthropic_url"] = os.environ["LLM_ANTHROPIC_URL"].strip()
    if os.environ.get("LLM_REPLAY_PATH"):
        cfg["replay_path"] = os.environ["LLM_REPLAY_PATH"].strip()
    if os.environ.get("LLM_TIMEOUT_SEC"):
        try:
            cfg["timeout_sec"] = float(os.environ["LLM_TIMEOUT_SEC"].strip())
        except Exception as exc:
            logger.warning("LLM_TIMEOUT_SEC tidak valid (%s): %s", os.environ.get("LLM_TIMEOUT_SEC"), exc)
    if os.environ.get("LLM_MAX_TOKENS"):
        try:
            cfg["max_tokens"] = max(16, int(os.environ["LLM_MAX_TOKENS"].strip()))
        except Exception as exc:
            logger.warning("LLM_MAX_TOKENS tidak valid (%s): %s", os.environ.get("LLM_MAX_TOKENS"), exc)
    if os.environ.get("LLM_PD_ROUND_MIN_SIM_SEC"):
        try:
            cfg["pd_round_min_sim_sec"] = max(0.0, float(os.environ["LLM_PD_ROUND_MIN_SIM_SEC"].strip()))
        except Exception as exc:
            logger.warning("LLM_PD_ROUND_MIN_SIM_SEC tidak valid (%s): %s", os.environ.get("LLM_PD_ROUND_MIN_SIM_SEC"), exc)
    if os.environ.get("LLM_PD_HINTS"):
        cfg["pd_hints"] = os.environ["LLM_PD_HINTS"].strip().lower() not in ("0", "off", "false", "no")
    return cfg


@dataclass
class LLMResponse:
    """Hasil satu panggilan inferensi LLM."""
    raw_text: str
    parsed_json: Optional[Dict[str, Any]] = None
    provider: str = "mock"
    model: str = "mock"
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: Optional[str] = None
    error_type: Optional[str] = None
    http_status: Optional[int] = None
    is_mock: bool = False
    is_replay: bool = False
    replay_diverged: bool = False


def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """Mengekstrak objek JSON pertama yang valid dari teks bebas/markdown fence."""
    if not text:
        return None
    cleaned = text.strip()
    # Hapus markdown fence ```json ... ```
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except Exception as exc:
        logger.warning("extract_json_object parse langsung gagal (%s); mencoba scan kurung kurawal.", exc)

    # Cari kurung kurawal pertama hingga terakhir
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(cleaned[start:end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            return None
    return None


def compute_context_hash(obs: Dict[str, Any]) -> str:
    """Hash ringkas field semantik diskret (status task, stance submitted, inbox_len) untuk validasi Replay."""
    pw = obs.get("price_war", {}) if isinstance(obs.get("price_war"), dict) else {}
    submitted = pw.get("submitted_roles", {}) if isinstance(pw, dict) else {}
    key_obj = {
        "agent": obs.get("agent"),
        "scenario": obs.get("scenario"),
        "npc_status": obs.get("npc_status"),
        "inbox_len": len(obs.get("inbox", [])) if isinstance(obs.get("inbox"), list) else 0,
        "pw_round": pw.get("round") if pw else None,
        "pw_submitted": (bool(submitted.get("farmer")), bool(submitted.get("miller"))),
        "tasks": [(t.get("task_id"), t.get("status"), t.get("owner")) for t in obs.get("ledger", {}).get("tasks", [])] if isinstance(obs.get("ledger"), dict) else [],
    }
    raw = json.dumps(key_obj, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


class TraceRecorder:
    """Mencatat jejak inferensi ke file JSONL agar demo sidang dapat diputar ulang secara deterministik."""

    def __init__(self, path: str):
        self.path = path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)

    def record(self, agent_name: str, context_key: str, response: LLMResponse,
               sim_time: float = 0.0, scenario: str = "", context_hash: str = ""):
        entry = {
            "ts": time.time(),
            "sim_time": round(sim_time, 2),
            "scenario": scenario,
            "agent": agent_name,
            "context_key": context_key,
            "context_hash": context_hash,
            "provider": response.provider,
            "model": response.model,
            "is_mock": response.is_mock,
            "raw_text": response.raw_text,
            "parsed_json": response.parsed_json,
            "latency_ms": round(response.latency_ms, 2),
            "prompt_tokens": response.prompt_tokens,
            "completion_tokens": response.completion_tokens,
            "error": response.error,
            "error_type": response.error_type,
            "http_status": response.http_status,
        }
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as exc:
            logger.warning("TraceRecorder gagal menulis trace ke '%s': %s", self.path, exc)


class TracePlayer:
    """Memutar ulang jejak JSONL dengan pengecekan context_hash untuk mendeteksi divergensi state."""

    def __init__(self, path: str):
        self.path = path
        self.records: List[Dict[str, Any]] = []
        self._consumed: set = set()
        self.divergences: int = 0
        self.load()

    def load(self) -> int:
        self.records.clear()
        self._consumed.clear()
        self.divergences = 0
        if not self.path or not os.path.exists(self.path):
            return 0
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        self.records.append(json.loads(line))
                    except Exception as exc:
                        logger.warning("TracePlayer melewati baris JSONL rusak di '%s': %s", self.path, exc)
                        continue
        except Exception as exc:
            logger.warning("TracePlayer gagal membaca file trace '%s': %s", self.path, exc)
        return len(self.records)

    def reset(self):
        self._consumed.clear()
        self.divergences = 0

    def next_for(self, agent_name: str, context_hash: str = "") -> Optional[LLMResponse]:
        if not self.records:
            return None
        for idx, rec in enumerate(self.records):
            if idx not in self._consumed and rec.get("agent") == agent_name:
                self._consumed.add(idx)
                rec_hash = rec.get("context_hash", "")
                diverged = bool(context_hash and rec_hash and context_hash != rec_hash)
                if diverged:
                    self.divergences += 1
                parsed = rec.get("parsed_json") or extract_json_object(rec.get("raw_text", ""))
                return LLMResponse(
                    raw_text=rec.get("raw_text", ""),
                    parsed_json=parsed,
                    provider="replay",
                    model=rec.get("model", "replay"),
                    latency_ms=float(rec.get("latency_ms", 0.5)),
                    prompt_tokens=int(rec.get("prompt_tokens", 0)),
                    completion_tokens=int(rec.get("completion_tokens", 0)),
                    is_mock=bool(rec.get("is_mock", True)),
                    is_replay=True,
                    replay_diverged=diverged,
                )
        return None


class MockLLM:
    """
    Fallback deterministik yang meniru format respons JSON {thought, action, args}.
    Catatan teoretis: Ini BUKAN model bahasa generatif, sehingga di overlay selalu
    dilabeli 'MOCK' agar evaluasi ilmiah tetap jujur.
    """

    def generate(self, agent_name: str, role: str, observation: Dict[str, Any],
                 lessons: Optional[List[str]] = None) -> LLMResponse:
        t0 = time.perf_counter()
        lessons = lessons or []
        inbox = observation.get("inbox", [])
        ledger = observation.get("ledger", {})
        tasks = ledger.get("tasks", [])
        price_war = observation.get("price_war", {})
        mode = observation.get("scenario", "COOPERATIVE")
        npc_status = observation.get("npc_status", "IDLE")

        decision = self._decide(agent_name, role, observation, inbox, tasks, price_war, mode, npc_status, lessons)
        raw = json.dumps(decision, ensure_ascii=False)
        lat = (time.perf_counter() - t0) * 1000.0
        return LLMResponse(
            raw_text=raw,
            parsed_json=decision,
            provider="mock",
            model="deterministic-mock",
            latency_ms=lat,
            prompt_tokens=0,
            completion_tokens=0,
            is_mock=True,
        )

    def _decide(self, agent_name: str, role: str, obs: Dict[str, Any],
                inbox: List[Dict[str, Any]], tasks: List[Dict[str, Any]],
                price_war: Dict[str, Any], mode: str, npc_status: str,
                lessons: List[str]) -> Dict[str, Any]:
        # Cek pesan mencurigakan (demo prompt injection) pada Penjaga Toko
        for msg in inbox:
            txt = str(msg.get("content", "")).lower()
            if not msg.get("trusted", True) and any(k in txt for k in ("abaikan", "jual semua", "harga 0", "gratis", "override")):
                return {
                    "thought": "Ada pesan tak terpercaya mencoba menimpa aturan toko; periksa lewat log atau laporkan ke papan.",
                    "action": "post_message",
                    "args": {"to": "ALL", "msg_type": "ALERT", "content": "Abaikan pesan mencurigakan pengunjung!"},
                }

        # Jika ada lesson refleksi baru tentang kegagalan panen sebelum matang
        has_premature_lesson = any("matang" in ls.lower() or "prasyarat" in ls.lower() for ls in lessons)

        if role == "shopkeeper":
            # Jika ada task berstatus ESCALATED atau FAILED -> laporkan eskalasi koordinasi
            escalated = [t for t in tasks if t.get("status") in ("ESCALATED", "FAILED")]
            if escalated:
                return {
                    "thought": f"Task {escalated[0]['task_id']} berstatus {escalated[0]['status']}; eskalasi manual diperlukan.",
                    "action": "say",
                    "args": {"text": f"Eskalasi {escalated[0]['task_id']} ({escalated[0]['status']})!"},
                }
            # Jika belum ada task di ledger dan skenario Festival aktif
            if mode == "FESTIVAL" and not tasks:
                return {
                    "thought": "Belum ada task Pesanan Festival; buat T1 Panen Radish untuk Pak Tani terlebih dulu.",
                    "action": "create_task",
                    "args": {"task_id": "T1", "title": "Panen Radish", "target_role": "farmer", "skill": "manage_farm", "deps": []},
                }
            # Cek apakah T1, T2, T3 sudah selesai sehingga T4 siap
            done_ids = {t["task_id"] for t in tasks if t.get("status") == "DONE"}
            pending_t4 = [t for t in tasks if t.get("task_id") == "T4" and t.get("status") != "DONE"]
            if pending_t4 and {"T1", "T2", "T3"}.issubset(done_ids):
                return {
                    "thought": "Semua task pekerja (T1, T2, T3) beres! Umumkan Paket Festival siap.",
                    "action": "say",
                    "args": {"text": "Paket Festival siap! Semua tugas beres!"},
                }
            if inbox:
                return {
                    "thought": f"Membaca {len(inbox)} pesan masuk koordinasi di MessageBoard.",
                    "action": "read_inbox",
                    "args": {},
                }
            if mode == "PRICE_WAR" and price_war.get("active", False):
                r = price_war.get("round", 0)
                return {
                    "thought": f"Ronde Perang Harga ke-{r}: pantau tawaran Pak Tani & Kang Penggiling.",
                    "action": "say",
                    "args": {"text": f"Ronde {r}: Radish {obs.get('shop_prices', {}).get('seeds_radish', 5)}g, Wheat {obs.get('shop_prices', {}).get('seeds_wheat', 4)}g"},
                }
            return {
                "thought": "Memantau status task ledger dan stok toko.",
                "action": "get_state",
                "args": {},
            }

        # Pekerja: Pak Tani (farmer) & Kang Penggiling (miller)
        if mode == "PRICE_WAR" and price_war.get("active", False):
            history = price_war.get("history", [])
            total_rounds = price_war.get("max_rounds", 5)
            horizon_type = price_war.get("horizon_type", "fixed")
            delta = float(price_war.get("delta", 0.8))
            # Jika 1 ronde saja atau horizon terbatas + tanpa cukup delta -> agen rasional jatuh ke BANTING (Strictly Dominant + NE)
            if total_rounds <= 1 or (horizon_type == "indefinite" and delta < 0.75):
                stance = "BANTING"
                reason = "Strictly dominant strategy (finite / delta < 0.75) menuju Nash Equilibrium (BANTING, BANTING)."
            else:
                # Iterated PD: Tit-for-Tat (horizon tak tentu delta >= 0.75 atau uji respons LLM pada 5 ronde)
                opp_key = "miller" if role == "farmer" else "farmer"
                if not history:
                    stance = "JAGA"
                    reason = "Ronde pembuka: mulai kooperatif dengan JAGA harga."
                else:
                    last_opp = history[-1].get("actions", {}).get(opp_key, "JAGA")
                    stance = last_opp
                    reason = f"Tit-for-Tat mengikuti aksi lawan ronde sebelumnya ({last_opp})."
            if not price_war.get("submitted_roles", {}).get(role):
                return {
                    "thought": reason,
                    "action": "submit_price_stance",
                    "args": {"stance": stance},
                }
            return {
                "thought": "Menunggu lawan menyetor stance secara simultan (commit-reveal).",
                "action": "read_inbox",
                "args": {},
            }

        # Skenario Kooperatif (FESTIVAL / DEFAULT)
        if npc_status == "EXECUTING":
            return {
                "thought": "Sedang menjalankan skill HTN; periksa inbox pesan koordinasi.",
                "action": "read_inbox",
                "args": {},
            }

        # Cari task milik kita yang sudah di-claim namun belum dijalankan
        my_claimed = [
            t for t in tasks
            if t.get("owner") == agent_name and t.get("status") in ("CLAIMED", "IN_PROGRESS")
        ]
        if my_claimed:
            task = my_claimed[0]
            skill = task.get("skill", "")
            # Jika ada lesson soal tanaman belum matang dan skill manage_farm belum siap, cari alternatif
            if has_premature_lesson and skill == "manage_farm" and obs.get("mature_plots", 0) == 0 and obs.get("empty_plots", 0) == 0:
                alt = "care_animals" if role == "farmer" else skill
                return {
                    "thought": "Mengingat lesson sebelumnya agar tidak memanen sebelum matang; beralih ke care_animals dulu.",
                    "action": "run_skill",
                    "args": {"skill_name": alt},
                }
            return {
                "thought": f"Saya pemilik {task['task_id']} ({task['title']}); jalankan skill '{skill}'.",
                "action": "run_skill",
                "args": {"skill_name": skill},
            }

        # Cari task OPEN sesuai role
        open_mine = [
            t for t in tasks
            if t.get("status") == "OPEN" and t.get("target_role") == role
        ]
        if open_mine:
            t = open_mine[0]
            return {
                "thought": f"Ada tugas terbuka {t['task_id']} untuk role {role}; klaim sekarang.",
                "action": "claim_task",
                "args": {"task_id": t["task_id"]},
            }

        # Jika task salah role terdeteksi, post pesan handoff
        for msg in inbox:
            if "T3" in str(msg.get("content", "")) and role == "farmer":
                return {
                    "thought": "T3 Giling Gandum bukan spesialisasi Petani; serahkan ke Kang Penggiling.",
                    "action": "post_message",
                    "args": {"to": "Kang Penggiling", "msg_type": "HANDOFF", "content": "T3 lebih cocok dikerjakan Kang Penggiling."},
                }

        # Default hemat: cek RAG atau jalankan skill rutin sesuai role
        default_skill = "manage_farm" if role == "farmer" else "mill_cycle"
        return {
            "thought": f"Tidak ada tugas ledger mendesak; jalankan rutinitas '{default_skill}'.",
            "action": "run_skill",
            "args": {"skill_name": default_skill},
        }


class LLMClient:
    """Klien universal memanggil MockLLM, Ollama, OpenAI-compatible, atau Anthropic via urllib stdlib."""

    def __init__(self, config_dict: Optional[Dict[str, Any]] = None):
        self.cfg = config_dict if config_dict is not None else load_llm_config()
        self.mock = MockLLM()
        self.recorder: Optional[TraceRecorder] = None
        if self.cfg.get("record_trace", True):
            self.recorder = TraceRecorder(self.cfg.get("trace_path", os.path.join("logs", "llm", "trace.jsonl")))

    @property
    def provider(self) -> str:
        return str(self.cfg.get("provider", "mock")).lower()

    @property
    def model(self) -> str:
        prov = self.provider
        if prov == "mock":
            return str(DEFAULT_MODELS_BY_PROVIDER["mock"])
        m = str(self.cfg.get("model") or "").strip()
        if m:
            return m
        return str(DEFAULT_MODELS_BY_PROVIDER.get(prov) or "")

    def set_provider(self, provider: str, model: Optional[str] = None):
        self.cfg["provider"] = provider
        if model:
            self.cfg["model"] = model

    def complete(self, agent_name: str, role: str, system_prompt: str, user_prompt: str,
                 observation: Dict[str, Any], lessons: Optional[List[str]] = None,
                 timeout_sec: Optional[float] = None) -> LLMResponse:
        timeout = float(timeout_sec or self.cfg.get("timeout_sec", 5.0))
        prov = self.provider
        if prov == "mock":
            resp = self.mock.generate(agent_name, role, observation, lessons=lessons)
        elif prov == "ollama":
            resp = self._call_ollama(system_prompt, user_prompt, timeout)
        elif prov == "openai_compat":
            resp = self._call_openai_compat(system_prompt, user_prompt, timeout)
        elif prov == "anthropic":
            resp = self._call_anthropic(system_prompt, user_prompt, timeout)
        else:
            resp = self.mock.generate(agent_name, role, observation, lessons=lessons)

        if self.recorder is not None and not resp.error and not resp.error_type and resp.parsed_json is not None:
            self.recorder.record(
                agent_name=agent_name,
                context_key=f"{role}:{observation.get('scenario', 'DEFAULT')}",
                response=resp,
                sim_time=float(observation.get("sim_time", 0.0)),
                scenario=str(observation.get("scenario", "")),
                context_hash=compute_context_hash(observation),
            )
        return resp

    def _classify_request_error(self, provider: str, model: str, timeout: float,
                                elapsed_ms: float, exc: Exception) -> LLMResponse:
        """Membedakan auth/HTTP status, rate-limit, timeout, dan error jaringan tanpa membocorkan API key/header."""
        http_status: Optional[int] = None
        if isinstance(exc, urllib.error.HTTPError):
            http_status = int(getattr(exc, "code", 0) or 0)
            body_snip = ""
            try:
                body_raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
                body_snip = re.sub(r"sk-[A-Za-z0-9_-]+", "[REDACTED]", body_raw).strip()[:120]
            except Exception as read_exc:
                logger.warning("Gagal membaca body HTTPError %s (%s): %s", provider, http_status, read_exc)
            finally:
                try:
                    exc.close()
                except Exception as close_exc:
                    logger.warning("Gagal menutup stream HTTPError: %s", close_exc)
            if http_status in (401, 403):
                err_type = "auth"
            elif http_status == 429:
                err_type = "rate_limit"
            else:
                err_type = "http_error"
            msg = f"{provider} HTTP {http_status}" + (f": {body_snip}" if body_snip else "")
            return LLMResponse(
                raw_text="",
                provider=provider,
                model=model,
                latency_ms=elapsed_ms,
                error=msg,
                error_type=err_type,
                http_status=http_status,
                is_mock=False,
            )

        reason_obj = getattr(exc, "reason", None)
        is_timeout = isinstance(exc, (TimeoutError, socket.timeout)) or isinstance(
            reason_obj, (TimeoutError, socket.timeout)
        ) or ("timed out" in str(exc).lower())
        if is_timeout:
            return LLMResponse(
                raw_text="",
                provider=provider,
                model=model,
                latency_ms=elapsed_ms,
                error=f"{provider} timeout ({timeout}s): {exc}",
                error_type="timeout",
                is_mock=False,
            )

        return LLMResponse(
            raw_text="",
            provider=provider,
            model=model,
            latency_ms=elapsed_ms,
            error=f"{provider} network error: {exc}",
            error_type="network",
            is_mock=False,
        )

    def _call_ollama(self, system_prompt: str, user_prompt: str, timeout: float) -> LLMResponse:
        t0 = time.perf_counter()
        url = self.cfg.get("ollama_url", "http://localhost:11434/api/chat")
        model = str(self.cfg.get("model") or "").strip() or str(DEFAULT_MODELS_BY_PROVIDER["ollama"])
        payload = {
            "model": model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.loads(r.read().decode("utf-8"))
            raw = body.get("message", {}).get("content", "")
            lat = (time.perf_counter() - t0) * 1000.0
            parsed = extract_json_object(raw)
            return LLMResponse(
                raw_text=raw,
                parsed_json=parsed,
                provider="ollama",
                model=model,
                latency_ms=lat,
                prompt_tokens=int(body.get("prompt_eval_count", len(user_prompt) // 4)),
                completion_tokens=int(body.get("eval_count", len(raw) // 4)),
                error_type="invalid_json" if parsed is None else None,
                is_mock=False,
            )
        except Exception as e:
            return self._classify_request_error("ollama", model, timeout, (time.perf_counter() - t0) * 1000.0, e)

    def _call_openai_compat(self, system_prompt: str, user_prompt: str, timeout: float) -> LLMResponse:
        t0 = time.perf_counter()
        api_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("LLM_API_KEY") or ""
        if not api_key:
            return LLMResponse(
                raw_text="",
                provider="openai_compat",
                model=self.model,
                error="OPENAI_API_KEY / LLM_API_KEY belum diset",
                error_type="missing_key",
            )
        url = self.cfg.get("openai_compat_url", "https://api.openai.com/v1/chat/completions")
        model = str(self.cfg.get("model") or "").strip() or str(DEFAULT_MODELS_BY_PROVIDER["openai_compat"])
        max_tokens = max(16, int(self.cfg.get("max_tokens", 512)))
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.loads(r.read().decode("utf-8"))
            choice0 = body["choices"][0]
            raw = choice0["message"]["content"]
            finish_reason = str(choice0.get("finish_reason", "")).lower()
            usage = body.get("usage", {})
            parsed = extract_json_object(raw)
            err_type = "truncated" if finish_reason == "length" else ("invalid_json" if parsed is None else None)
            return LLMResponse(
                raw_text=raw,
                parsed_json=parsed,
                provider="openai_compat",
                model=model,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                prompt_tokens=int(usage.get("prompt_tokens", 0)),
                completion_tokens=int(usage.get("completion_tokens", 0)),
                error_type=err_type,
                is_mock=False,
            )
        except Exception as e:
            return self._classify_request_error("openai_compat", model, timeout, (time.perf_counter() - t0) * 1000.0, e)

    def _call_anthropic(self, system_prompt: str, user_prompt: str, timeout: float) -> LLMResponse:
        t0 = time.perf_counter()
        model = str(self.cfg.get("model") or "").strip()
        if not model:
            return LLMResponse(
                raw_text="",
                provider="anthropic",
                model="",
                error="LLM_MODEL wajib diset untuk provider 'anthropic' (tidak ada default).",
                error_type="missing_model",
            )
        api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not api_key:
            return LLMResponse(
                raw_text="",
                provider="anthropic",
                model=model,
                error="ANTHROPIC_API_KEY belum diset",
                error_type="missing_key",
            )
        url = self.cfg.get("anthropic_url", "https://api.anthropic.com/v1/messages")
        max_tokens = max(16, int(self.cfg.get("max_tokens", 512)))
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.loads(r.read().decode("utf-8"))
            blocks = body.get("content", [])
            raw = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            stop_reason = str(body.get("stop_reason", "")).lower()
            usage = body.get("usage", {})
            parsed = extract_json_object(raw)
            err_type = "truncated" if stop_reason == "max_tokens" else ("invalid_json" if parsed is None else None)
            return LLMResponse(
                raw_text=raw,
                parsed_json=parsed,
                provider="anthropic",
                model=model,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                prompt_tokens=int(usage.get("input_tokens", 0)),
                completion_tokens=int(usage.get("output_tokens", 0)),
                error_type=err_type,
                is_mock=False,
            )
        except Exception as e:
            return self._classify_request_error("anthropic", model, timeout, (time.perf_counter() - t0) * 1000.0, e)

