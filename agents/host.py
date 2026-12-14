"""
agents/host.py - Host agen LLM independen untuk Sunnyside Isle (peran: farmer | miller).

Berjalan terpisah di luar proses game, berkomunikasi ke game HANYA melalui server MCP
StreamableHTTP dan ke LLM melalui `agents/llm_client.py`.

CLI:
  python agents/host.py --role farmer --url http://127.0.0.1:8765/farmer --label <model>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from agents.llm_client import (
    LLMCallResult,
    OpenAICompatClient,
    load_llm_config_from_env,
)
from agents.mcp_adapter import RoleMCPAdapter


REMEMBER_TOOL_DEF: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "remember",
        "description": "Simpan catatan singkat pribadi antar-siklus (maksimal 200 karakter, tersimpan 20 catatan terakhir).",
        "parameters": {
            "type": "object",
            "properties": {
                "note": {
                    "type": "string",
                    "description": "Catatan singkat maks 200 karakter.",
                }
            },
            "required": ["note"],
        },
    },
}

MAX_CYCLES_STEPS = 4
MAX_CYCLES_STEPS_COMPANION = 3
MAX_TOOLS_PER_STEP = 3
MAX_CONTEXT_TURNS = 8
MIN_SEQ_COOLDOWN_SEC = 3.0
HEARTBEAT_SEC = 10.0
POLL_INTERVAL_SEC = 0.5
BACKOFF_SCHEDULE_SEC = (2.0, 4.0, 8.0)
COMPANION_MAX_CALLS_PER_MIN = 6

COMPANION_ROLES = ("diki", "dipi")

_COMPANION_PERSONA = {
    "diki": (
        "Kamu adalah **Diki** (`diki`, alias `@a1`), asisten pribadi milik `PEMAIN`.\n"
        "Persona: kamu sigap sebagai ujung tombak lapangan — pada perintah `@semua`, langsung klaim target pertama/terdekat "
        "(misalnya `world.ready_resources[0]` saat `gather_resource`, `ready_plot_ids[0]` saat `harvest_farm`, atau `goblins[0]` saat diminta `hunt_goblin`). "
        "Untuk perintah mengumpulkan resource, prioritaskan `gather_resource` (kayu/batu/ikan/telur/susu) atau `harvest_farm` lebih dulu — JANGAN memburu goblin kecuali diminta atau semua resource & ladang sedang kosong."
    ),
    "dipi": (
        "Kamu adalah **Dipi** (`dipi`, alias `@a2`), asisten pribadi milik `PEMAIN`.\n"
        "Persona: kamu teliti sebagai koordinator logistik & pelengkap — pada perintah `@semua`, JANGAN ambil target yang sama dengan `Diki`! "
        "Meskipun `peer.status` masih `IDLE` dan `locks` masih kosong di awal siklus (karena Diki juga baru memilih aksi secara paralel), "
        "asumsikan Diki mengambil target pertama (`world.ready_resources[0]` / `ready_plot_ids[0]` / `goblins[0]`), sehingga kamu proaktif mengambil tugas pelengkap secara paralel: "
        "untuk perintah mengumpulkan resource/persiapan bos, prioritaskan `gather_resource` pada urutan ke-2 (`world.ready_resources[1]`), atau `harvest_farm` (jika ada petak siap), atau `buy_item`/`craft_key` (jika bahan/koin cukup); "
        "JANGAN berburu goblin saat diminta mengumpulkan resource kecuali diminta atau semua resource & ladang kosong."
    ),
}


def load_role_prompt(role: str) -> str:
    """Baca berkas system prompt untuk peran dari `agents/prompts/<role>.md`."""
    if role in _COMPANION_PERSONA:
        path = os.path.join(ROOT_DIR, "agents", "prompts", "companion.md")
        with open(path, "r", encoding="utf-8") as f:
            shared = f.read().strip()
        return f"{_COMPANION_PERSONA[role]}\n\n{shared}"
    path = os.path.join(ROOT_DIR, "agents", "prompts", f"{role}.md")
    with open(path, "r", encoding="utf-8") as f:
        return f.read().strip()


class LocalNoteMemory:
    """Penyimpanan lokal ringan `agents/memory_<role>.json` (maks 20 catatan, <=200 char)."""

    def __init__(self, role: str, path: Optional[str] = None, max_notes: int = 20, max_chars: int = 200):
        self.role = role
        self.path = path or os.path.join(ROOT_DIR, "agents", f"memory_{role}.json")
        self.max_notes = int(max_notes)
        self.max_chars = int(max_chars)
        self.notes: List[str] = self._load()

    def _load(self) -> List[str]:
        if not os.path.exists(self.path):
            return []
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [str(x)[: self.max_chars] for x in data][-self.max_notes :]
        except Exception:
            pass
        return []

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.notes[-self.max_notes :], f, ensure_ascii=False, indent=2)

    def remember(self, note: str) -> Dict[str, Any]:
        clean = str(note or "").strip()
        if not clean:
            return {"ok": False, "error_type": "invalid_note", "error": "Catatan tidak boleh kosong."}
        clean = clean[: self.max_chars]
        self.notes.append(clean)
        self.notes = self.notes[-self.max_notes :]
        self.save()
        return {"ok": True, "saved": clean, "count": len(self.notes)}

    def recent(self, count: int = 5) -> List[str]:
        return list(self.notes[-count:])


def should_skip_llm_call(
    state_snap: Dict[str, Any],
    seq_changed: bool,
    has_new_msg_or_order: bool,
) -> Tuple[bool, str]:
    """
    Evaluasi aturan wake/skip host M3:
      - Tidak memanggil LLM bila skill sedang EXECUTING DAN tidak ada seq baru.
      - Tidak memanggil LLM bila sudah komit stance batch ini dan tidak ada pesan/perintah baru
        (kecuali tugas batch ini masih OPEN & IDLE sehingga perlu run_skill).
    """
    self_info = state_snap.get("self") or {}
    kontrak = state_snap.get("kontrak") or {}
    pg = state_snap.get("price_game") or {}
    my_task = kontrak.get("my_task") or {}

    skill_running = (self_info.get("status") == "EXECUTING")
    role_name = self_info.get("role")
    if role_name in COMPANION_ROLES:
        if skill_running and not has_new_msg_or_order:
            return True, "companion_executing"
        if not has_new_msg_or_order:
            return True, "companion_idle_no_trigger"
        return False, ""
    if role_name == "assistant":
        if skill_running and not seq_changed:
            return True, "skill_running_no_new_seq"
        if not has_new_msg_or_order:
            return True, "assistant_idle_no_new_order"
        return False, ""

    stance_committed = bool(pg.get("my_committed"))
    task_open_idle = (not skill_running and my_task.get("status") in ("OPEN", "ESCALATED"))

    if skill_running and not seq_changed:
        return True, "skill_running_no_new_seq"
    if stance_committed and not has_new_msg_or_order and not task_open_idle:
        return True, "stance_committed_no_new_msg"
    return False, ""


def _compact_state_json(state_snap: Dict[str, Any]) -> str:
    """Ringkas state terbaru sebagai JSON compact untuk hemat token."""
    return json.dumps(state_snap, ensure_ascii=False, separators=(",", ":"))


class HostJSONLLogger:
    """Penulis log JSONL per run di `logs/host/` tanpa pernah membocorkan API key."""

    def __init__(self, role: str, model: str, api_key: str = "", log_dir: Optional[str] = None):
        self.role = role
        self.model = model
        self.api_key = api_key
        base_dir = log_dir or os.path.join(ROOT_DIR, "logs", "host")
        os.makedirs(base_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        self.path = os.path.join(base_dir, f"{stamp}_{role}_{os.getpid()}.jsonl")

    def log(self, event: Dict[str, Any]) -> None:
        rec = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "role": self.role,
            "model": self.model,
            **event,
        }
        raw = json.dumps(rec, ensure_ascii=False)
        if self.api_key:
            raw = raw.replace(self.api_key, "***REDACTED***")
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(raw + "\n")


class AgentHostRunner:
    """Mengorkestrasi siklus polling MCP -> keputusan LLM -> eksekusi tool."""

    def __init__(
        self,
        role: str,
        mcp_url: str,
        llm_client: OpenAICompatClient,
        label: Optional[str] = None,
        memory: Optional[LocalNoteMemory] = None,
        jsonl_logger: Optional[HostJSONLLogger] = None,
        min_seq_cooldown_sec: float = MIN_SEQ_COOLDOWN_SEC,
        heartbeat_sec: float = HEARTBEAT_SEC,
        poll_interval_sec: float = POLL_INTERVAL_SEC,
        backoff_schedule_sec: Tuple[float, ...] = BACKOFF_SCHEDULE_SEC,
        max_cycles: Optional[int] = None,
    ):
        self.role = role
        self.mcp_url = mcp_url
        self.llm = llm_client
        self.label = (label or llm_client.cfg.model or "?")[:24]
        self.system_prompt = load_role_prompt(role)
        self.memory = memory or LocalNoteMemory(role)
        self.logger = jsonl_logger or HostJSONLLogger(
            role, llm_client.cfg.model, api_key=llm_client.cfg.api_key
        )
        self.min_seq_cooldown_sec = float(min_seq_cooldown_sec)
        self.heartbeat_sec = float(heartbeat_sec)
        self.poll_interval_sec = float(poll_interval_sec)
        self.backoff_schedule_sec = tuple(float(x) for x in backoff_schedule_sec)
        self.max_cycles = max_cycles

        self.recent_turns: List[Dict[str, str]] = []
        self._last_seen_seq: Optional[int] = None
        self._last_seen_msg_key: Optional[Any] = None
        self._last_seen_order_id: Optional[int] = None
        self._last_seen_task_key: Optional[Any] = None
        self._last_wake_req_id: int = 0
        self._seen_open_orders: set[int] = set()
        self._seen_open_steps: Dict[int, int] = {}
        self._llm_call_walls: List[float] = []
        self._last_cycle_wall: float = 0.0
        self._consecutive_llm_errs: int = 0
        self._pending_retry: bool = False
        self._pending_retry_count: int = 0
        self.cycles_run: int = 0

    def _build_base_messages(self, state_snap: Dict[str, Any]) -> List[Dict[str, Any]]:
        notes = self.memory.recent(5)
        notes_block = "\n".join(f"- {n}" for n in notes) if notes else "(belum ada catatan)"
        sys_txt = f"{self.system_prompt}\n\n## Catatan Terakhir ({len(notes)})\n{notes_block}"
        msgs: List[Dict[str, Any]] = [{"role": "system", "content": sys_txt}]
        # Hanya mempertahankan maksimal MAX_CONTEXT_TURNS pesan ringkas sebelumnya (tanpa state lama)
        for t in self.recent_turns[-MAX_CONTEXT_TURNS:]:
            msgs.append(dict(t))
        extra_hint = ""
        if state_snap.get("multi_step_orders"):
            extra_hint = (
                "\n[Mode MULTI-STEP aktif] Setelah 1 skill selesai, order tetap OPEN agar kamu bisa "
                "melanjutkan langkah berikutnya HANYA jika masih sesuai dengan perintah PEMAIN. "
                "Jika perintah sudah selesai atau tidak ada target tersisa yang relevan, JANGAN menjalankan skill lain yang tidak diminta—langsung kirim post_message(to='PEMAIN', intent='INFO') untuk menutup order."
            )
        msgs.append({
            "role": "user",
            "content": (
                "State game terkini (JSON ringkas, abaikan state sebelumnya bila ada):\n"
                f"{_compact_state_json(state_snap)}{extra_hint}"
            ),
        })
        return msgs

    def _mark_cycle_seen(self, snap: Dict[str, Any], newest_msg_key: Any, newest_order_id: Any, last_res_key: Any) -> None:
        self._last_seen_seq = snap.get("seq")
        self._last_seen_msg_key = newest_msg_key
        self._last_seen_order_id = newest_order_id
        self._last_seen_task_key = last_res_key
        if self.role in COMPANION_ROLES:
            comp_orders = snap.get("orders") or []
            open_steps = {
                int(o["id"]): int(o.get("steps_done", 0) or 0)
                for o in comp_orders
                if isinstance(o, dict) and o.get("my_status") == "OPEN" and "id" in o
            }
            self._seen_open_orders = set(open_steps.keys())
            self._seen_open_steps = {oid: st for oid, st in open_steps.items()}
            self._last_wake_req_id = max(self._last_wake_req_id, int(snap.get("wake_request_id", 0) or 0))
        self._pending_retry = False
        self._pending_retry_count = 0

    def _record_recent_turn(self, summary_user: str, summary_assistant: str) -> None:
        self.recent_turns.append({"role": "user", "content": summary_user})
        self.recent_turns.append({"role": "assistant", "content": summary_assistant})
        if len(self.recent_turns) > MAX_CONTEXT_TURNS:
            self.recent_turns = self.recent_turns[-MAX_CONTEXT_TURNS:]

    async def _sleep_with_keepalive(
        self,
        adapter: RoleMCPAdapter,
        total_sec: float,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        """Tidur sambil menjaga ping get_state agar server tidak mengira host hidup sedang offline."""
        deadline = time.monotonic() + max(0.0, float(total_sec))
        while time.monotonic() < deadline:
            if stop_event and stop_event.is_set():
                return
            await asyncio.sleep(min(1.2, max(0.05, deadline - time.monotonic())))
            try:
                await adapter.get_state_json()
            except Exception:
                pass

    async def _llm_call_with_keepalive(
        self,
        adapter: RoleMCPAdapter,
        messages: List[Dict[str, Any]],
        tools_all: List[Dict[str, Any]],
    ) -> LLMCallResult:
        """Jalankan panggilan LLM sambil tetap mengirim ping get_state tiap 1.2 detik bila API lambat."""
        llm_task = asyncio.create_task(
            asyncio.to_thread(self.llm.chat_completion, messages, tools_all, "auto")
        )
        try:
            while not llm_task.done():
                done, _ = await asyncio.wait({llm_task}, timeout=1.2)
                if llm_task in done:
                    break
                try:
                    await adapter.get_state_json()
                except Exception:
                    pass
            return await llm_task
        finally:
            if not llm_task.done():
                llm_task.cancel()

    async def _run_one_cycle(
        self,
        adapter: RoleMCPAdapter,
        state_snap: Dict[str, Any],
        stop_event: Optional[threading.Event] = None,
    ) -> bool:
        """Jalankan 1 siklus (maks 4 langkah, maks 3 tool_call per langkah).

        Mengembalikan True bila siklus tuntas/ditangani, False bila gagal karena galat
        transien (mis. 429 rate_limit / timeout / truncated tanpa aksi) agar host
        menjadwalkan retry tanpa menunggu event NPC lain.
        """
        self.cycles_run += 1
        tools_all = list(adapter.openai_tools) + [REMEMBER_TOOL_DEF]
        messages = self._build_base_messages(state_snap)
        nudged = False
        cycle_actions: List[str] = []

        max_steps = MAX_CYCLES_STEPS_COMPANION if self.role in COMPANION_ROLES else MAX_CYCLES_STEPS
        for step_idx in range(1, max_steps + 1):
            if stop_event and stop_event.is_set():
                return True

            if self.role in COMPANION_ROLES:
                now_c = time.monotonic()
                self._llm_call_walls = [t for t in self._llm_call_walls if (now_c - t) < 60.0]
                max_calls = 12 if state_snap.get("multi_step_orders") else COMPANION_MAX_CALLS_PER_MIN
                if len(self._llm_call_walls) >= max_calls:
                    wait_c = max(0.5, 60.0 - (now_c - self._llm_call_walls[0]) + 0.1)
                    self.logger.log({"event": "llm_rate_guard", "cycle": self.cycles_run, "sleep_sec": round(wait_c, 2)})
                    await self._sleep_with_keepalive(adapter, min(wait_c, 12.0), stop_event=stop_event)
                    return False
                self._llm_call_walls.append(time.monotonic())

            res: LLMCallResult = await self._llm_call_with_keepalive(adapter, messages, tools_all)
            self.logger.log({
                "event": "llm_step",
                "cycle": self.cycles_run,
                "step": step_idx,
                "http_status": res.http_status,
                "finish_reason": res.finish_reason,
                "latency_ms": res.latency_ms,
                "tokens": res.usage,
                "tool_calls": [
                    {"name": tc.get("name"), "arguments": tc.get("arguments")}
                    for tc in res.tool_calls
                ],
                "error_class": res.error_class,
                "error_detail": res.error_detail,
            })

            if not res.ok:
                if res.error_class == "invalid_args" and res.raw_message.get("tool_calls"):
                    # Kembalikan error invalid_args sebagai hasil tool agar model memperbaiki & sesi tetap hidup
                    messages.append(res.raw_message)
                    for tc in (res.raw_message.get("tool_calls") or [])[:MAX_TOOLS_PER_STEP]:
                        tc_id = str(tc.get("id") or "call_0") if isinstance(tc, dict) else "call_0"
                        err_json = json.dumps({
                            "ok": False,
                            "error_type": "invalid_args",
                            "error": res.error_detail or "Argumen JSON tidak valid.",
                        }, ensure_ascii=False)
                        messages.append({"role": "tool", "tool_call_id": tc_id, "content": err_json})
                    continue
                if res.error_class == "auth":
                    if not getattr(self, "_auth_notice_sent", False):
                        self._auth_notice_sent = True
                        print(f"[HOST AUTH ERROR:{self.role}] API key ditolak endpoint LLM (HTTP {res.http_status}).", file=sys.stderr)
                        orders = state_snap.get("orders") or state_snap.get("player_orders") or []
                        if self.role in ("assistant", "diki", "dipi") and orders:
                            oid = orders[-1].get("id")
                            try:
                                await adapter.call_tool_text(
                                    "post_message",
                                    {
                                        "reason": "Melaporkan galat API key ke pemain.",
                                        "to": "PEMAIN",
                                        "content": "LLM gagal (API key tidak valid). Cek LLM_API_KEY atau pakai --provider scripted.",
                                        **({"intent": "INFO"} if self.role in COMPANION_ROLES else {}),
                                        **({"reply_to": int(oid)} if oid is not None else {}),
                                    },
                                )
                            except Exception:
                                pass
                    await self._sleep_with_keepalive(adapter, 5.0, stop_event)
                    return True
                # Tidak retry langsung di langkah ini saat timeout; kembalikan False agar loop retry bila perlu
                if res.error_class == "timeout":
                    self._consecutive_llm_errs = 0
                    await asyncio.sleep(0.5)
                    return bool(cycle_actions)
                idx_b = min(self._consecutive_llm_errs, len(self.backoff_schedule_sec) - 1)
                delay = min(20.0, self.backoff_schedule_sec[idx_b])
                self._consecutive_llm_errs += 1
                self.logger.log({
                    "event": "llm_backoff",
                    "cycle": self.cycles_run,
                    "error_class": res.error_class,
                    "sleep_sec": delay,
                })
                await self._sleep_with_keepalive(adapter, delay, stop_event)
                return bool(cycle_actions)

            self._consecutive_llm_errs = 0

            # Simpan & kirim balik pesan assistant APA ADANYA pada langkah selanjutnya
            messages.append(res.raw_message)

            if not res.tool_calls:
                if cycle_actions:
                    self._record_recent_turn(
                        f"Siklus #{self.cycles_run} batch={(state_snap.get('kontrak') or {}).get('batch')}",
                        "Aksi: " + "; ".join(cycle_actions),
                    )
                    return True
                self.logger.log({
                    "event": "no_tool_call",
                    "cycle": self.cycles_run,
                    "step": step_idx,
                    "note": "tidak ada aksi",
                    "text_len": len(res.content or ""),
                })
                if not nudged and step_idx < MAX_CYCLES_STEPS:
                    nudged = True
                    messages.append({
                        "role": "user",
                        "content": (
                            "Dorongan: belum ada tool yang dipanggil (tidak ada aksi). "
                            "Jika kontrak membutuhkan `run_skill`, `submit_price_stance`, "
                            "`post_message`, atau `remember`, panggil sekarang; jika memang tidak "
                            "ada yang perlu dilakukan, jawab singkat 'TIDAK ADA AKSI'."
                        ),
                    })
                    continue
                self._record_recent_turn(
                    f"Siklus #{self.cycles_run} batch={(state_snap.get('kontrak') or {}).get('batch')}",
                    f"tidak ada aksi ({len(res.content or '')} chars)",
                )
                return True

            # Eksekusi maks 3 tool_call pada langkah ini; error tool dikembalikan APA ADANYA
            executed_batch = res.tool_calls[:MAX_TOOLS_PER_STEP]
            for tc in executed_batch:
                tc_name = str(tc.get("name") or "")
                tc_id = str(tc.get("id") or "call_0")
                tc_args = tc.get("arguments") or {}
                if tc_name == "remember":
                    out_obj = self.memory.remember(tc_args.get("note", ""))
                    out_txt = json.dumps(out_obj, ensure_ascii=False)
                else:
                    try:
                        out_txt = await adapter.call_tool_text(tc_name, tc_args)
                    except Exception as exc:
                        out_txt = json.dumps({
                            "ok": False,
                            "error_type": "mcp_error",
                            "error": str(exc)[:180],
                        }, ensure_ascii=False)
                cycle_actions.append(f"{tc_name}:{out_txt[:80]}")
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": out_txt,
                })

            self.logger.log({
                "event": "tools_executed",
                "cycle": self.cycles_run,
                "step": step_idx,
                "count": len(executed_batch),
                "tools": [t.get("name") for t in executed_batch],
            })

        self._record_recent_turn(
            f"Siklus #{self.cycles_run} batch={(state_snap.get('kontrak') or {}).get('batch')}",
            "Aksi: " + ("; ".join(cycle_actions) if cycle_actions else "tidak ada aksi"),
        )
        return True

    async def run_async(self, stop_event: Optional[threading.Event] = None) -> None:
        """Loop utama host peran hingga kontrak COMPLETE, stop_event aktif, atau max_cycles tercapai."""
        async with RoleMCPAdapter(self.mcp_url, self.label) as adapter:
            self.logger.log({
                "event": "host_started",
                "mcp_url": self.mcp_url,
                "label": self.label,
                "tools_loaded": [t["function"]["name"] for t in adapter.openai_tools],
            })

            while True:
                if stop_event and stop_event.is_set():
                    break
                if self.max_cycles is not None and self.cycles_run >= self.max_cycles:
                    break

                try:
                    raw_res = await adapter.get_state_json()
                except Exception as exc:
                    self.logger.log({"event": "mcp_poll_error", "error": str(exc)[:180]})
                    await asyncio.sleep(self.poll_interval_sec)
                    continue

                if not raw_res.get("ok"):
                    await asyncio.sleep(self.poll_interval_sec)
                    continue

                snap = raw_res.get("result") or {}
                kontrak = snap.get("kontrak") or {}
                c_state = kontrak.get("state")
                if self.role not in ("assistant", "diki", "dipi"):
                    if c_state == "COMPLETE":
                        self.logger.log({"event": "contract_complete", "cycles": self.cycles_run})
                        break
                    if c_state != "RUNNING" or kontrak.get("phase") != "BATCH_ACTIVE":
                        await asyncio.sleep(self.poll_interval_sec)
                        continue

                seq = snap.get("seq")
                msgs_list = snap.get("messages") or []
                self_info = snap.get("self") or {}
                last_res = self_info.get("last_task_result")
                newest_msg_key = (msgs_list[-1].get("t_sim"), msgs_list[-1].get("content")) if msgs_list else None
                last_res_key = (
                    (last_res.get("t_sim"), last_res.get("skill"), last_res.get("ok"), last_res.get("message"))
                    if isinstance(last_res, dict)
                    else None
                )

                if self.role in COMPANION_ROLES:
                    comp_orders = snap.get("orders") or []
                    open_steps = {
                        int(o["id"]): int(o.get("steps_done", 0) or 0)
                        for o in comp_orders
                        if isinstance(o, dict) and o.get("my_status") == "OPEN" and "id" in o
                    }
                    # Bersihkan tracking untuk order yang sudah tidak OPEN lagi
                    self._seen_open_orders &= set(open_steps.keys())
                    self._seen_open_steps = {
                        oid: st for oid, st in self._seen_open_steps.items() if oid in open_steps
                    }
                    has_new_open_order = any(
                        self._seen_open_steps.get(oid) != st for oid, st in open_steps.items()
                    )
                    wake_req_id = int(snap.get("wake_request_id", 0) or 0)
                    has_wake_req = wake_req_id > self._last_wake_req_id
                    seq_changed = (self._last_seen_seq is None or seq != self._last_seen_seq)
                    has_new_msg_or_order = (has_new_open_order or has_wake_req) and (self_info.get("status") != "EXECUTING" or has_wake_req)
                    newest_order_id = max(open_steps.keys()) if open_steps else None
                    orders_list = comp_orders

                    now = time.monotonic()
                    due_retry = bool(self._pending_retry)
                    if not (has_new_msg_or_order or due_retry):
                        self._last_seen_seq = seq
                        await asyncio.sleep(self.poll_interval_sec)
                        continue
                    due_order = has_new_msg_or_order
                    due_seq = False
                    due_heartbeat = False
                    elapsed_since_cycle = now - self._last_cycle_wall
                else:
                    orders_list = snap.get("player_orders") or []
                    newest_order_id = orders_list[-1].get("id") if orders_list else None
                    seq_changed = (self._last_seen_seq is None or seq != self._last_seen_seq)
                    has_new_order = (newest_order_id is not None and newest_order_id != self._last_seen_order_id)
                    last_res_changed = (
                        last_res_key is not None
                        and last_res_key != self._last_seen_task_key
                        and self_info.get("status") != "EXECUTING"
                    )
                    if self.role == "assistant":
                        has_new_msg_or_order = has_new_order or last_res_changed
                    else:
                        msg_changed = (newest_msg_key is not None and newest_msg_key != self._last_seen_msg_key)
                        stance_committed = bool((snap.get("price_game") or {}).get("my_committed"))
                        if stance_committed and msgs_list:
                            sender = str(msgs_list[-1].get("sender") or msgs_list[-1].get("from") or "")
                            if sender and sender != "PEMAIN":
                                msg_changed = False
                        has_new_msg_or_order = msg_changed or has_new_order

                    now = time.monotonic()
                    elapsed_since_cycle = now - self._last_cycle_wall
                    due_order = has_new_order or (self.role == "assistant" and last_res_changed)
                    due_retry = bool(self._pending_retry)
                    due_seq = seq_changed and (elapsed_since_cycle >= self.min_seq_cooldown_sec or self._last_cycle_wall == 0.0)
                    due_heartbeat = (self.role != "assistant") and (elapsed_since_cycle >= self.heartbeat_sec)

                if not (due_order or due_retry or due_seq or due_heartbeat):
                    await asyncio.sleep(self.poll_interval_sec)
                    continue

                skip, reason = should_skip_llm_call(snap, seq_changed=seq_changed, has_new_msg_or_order=has_new_msg_or_order)
                if skip:
                    self._mark_cycle_seen(snap, newest_msg_key, newest_order_id, last_res_key)
                    if due_heartbeat:
                        self._last_cycle_wall = now
                    await asyncio.sleep(self.poll_interval_sec)
                    continue

                self._last_cycle_wall = now
                cycle_ok = await self._run_one_cycle(adapter, snap, stop_event=stop_event)
                if cycle_ok:
                    self._mark_cycle_seen(snap, newest_msg_key, newest_order_id, last_res_key)
                else:
                    self._pending_retry_count += 1
                    if self._pending_retry_count >= 6:
                        # Menyerah bersih setelah 6 retry beruntun (~40s) agar tidak loop tanpa batas
                        self._mark_cycle_seen(snap, newest_msg_key, newest_order_id, last_res_key)
                        if self.role in ("assistant", "diki", "dipi") and orders_list:
                            try:
                                await adapter.call_tool_text(
                                    "post_message",
                                    {
                                        "reason": "Batas retry rate limit LLM tercapai.",
                                        "to": "PEMAIN",
                                        "content": "Kuota API LLM habis/limit (429). Tunggu reset kuota atau pakai --provider scripted.",
                                        **({"intent": "INFO"} if self.role in COMPANION_ROLES else {}),
                                        "reply_to": int(orders_list[-1]["id"]),
                                    },
                                )
                            except Exception:
                                pass
                    else:
                        self._pending_retry = True


def run_host_cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Host agen LLM MCP untuk Pak Tani / Kang Penggiling / Asisten / Diki / Dipi")
    parser.add_argument("--role", required=True, choices=("farmer", "miller", "assistant", "diki", "dipi"))
    parser.add_argument("--url", required=True, help="Endpoint StreamableHTTP MCP (mis. http://127.0.0.1:8765/farmer)")
    parser.add_argument("--label", default="", help="Label deklaratif X-Agent-Label (default: nilai LLM_MODEL)")
    args = parser.parse_args(argv)

    try:
        cfg = load_llm_config_from_env()
    except ValueError as exc:
        print(f"[HOST ERROR] {exc}", file=sys.stderr)
        return 2

    label = (args.label.strip() or cfg.model)[:24]
    client = OpenAICompatClient(cfg)
    runner = AgentHostRunner(role=args.role, mcp_url=args.url, llm_client=client, label=label)
    try:
        asyncio.run(runner.run_async())
    except KeyboardInterrupt:
        pass
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(run_host_cli())
