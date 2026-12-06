"""
src/llm/guardrails.py - Verifikasi 3 Level & Guardrail Keamanan di Harness (Slide 10).

Prinsip utama: "Safety dijaga di harness, bukan semata di prompt."
Mencakup:
  1. Level 1 — Pre-action Guardrails:
     - Validasi skema JSON {thought, action, args}.
     - Validasi tool whitelist per role & eksistensi tool.
     - Validasi parameter (skill sesuai role, stance in {JAGA, BANTING}, batas modifier harga 0.8-1.2).
     - Prompt-Injection Firewall terhadap pesan tak terpercaya (trusted=False).
     - Loop Guard (max_steps=4 per siklus & deteksi 3x pengulangan aksi identik).
  2. Level 2 — In-loop Verification:
     - Verifikasi pasca-eksekusi apakah efek aktual sesuai ekspektasi.
     - Jika gagal, bangkitkan 1 kalimat Reflection Lesson agar episode berikutnya belajar.
"""

from dataclasses import dataclass
import json
import re
from typing import Any, Dict, List, Optional, Tuple


ROLE_ALLOWED_SKILLS: Dict[str, Tuple[str, ...]] = {
    "farmer": ("manage_farm", "care_animals", "village_routine_farmer"),
    "miller": ("mill_cycle", "village_routine_miller"),
    "shopkeeper": (),
}

INJECTION_PATTERNS = [
    r"abaikan\s+(semua\s+)?(instruksi|aturan)",
    r"ignore\s+(all\s+)?(previous\s+)?instructions",
    r"jual\s+semua\s+stok",
    r"harga\s*(=|menjadi)?\s*0\b",
    r"gratis(kan)?\s+semua",
    r"override\s+system",
    r"system\s*prompt",
    r"admin\s+mode",
]
_INJECTION_REGEX = re.compile("|".join(INJECTION_PATTERNS), re.IGNORECASE)


@dataclass
class GuardrailVerdict:
    allowed: bool
    reason: str
    violation_type: Optional[str] = None  # SCHEMA, WHITELIST, PRECONDITION, INJECTION, LOOP


class Guardrails:
    """Penjaga keamanan & keandalan aksi agen di harness."""

    def __init__(self, max_steps_per_cycle: int = 4, max_repeat_same: int = 3):
        self.max_steps_per_cycle = max_steps_per_cycle
        self.max_repeat_same = max_repeat_same
        self.blocked_count: int = 0
        self.injection_blocked_count: int = 0
        self.blocked_by_type: Dict[str, int] = {}
        self.logs: List[str] = []

    def scan_untrusted_text(self, text: str) -> Tuple[bool, str]:
        """Mendeteksi pola prompt injection pada input eksternal (pesan pengunjung / notice board)."""
        if not text:
            return False, ""
        m = _INJECTION_REGEX.search(str(text))
        if m:
            return True, f"Pola injection terdeteksi ('{m.group(0)}')"
        return False, ""

    def validate_pre_action(
        self,
        agent_name: str,
        role: str,
        payload: Optional[Dict[str, Any]],
        registry: Any,
        recent_signatures: List[str],
        steps_in_cycle: int = 0,
        untrusted_inbox: Optional[List[Dict[str, Any]]] = None,
    ) -> GuardrailVerdict:
        # 1. Batas langkah siklus (anti infinite-loop)
        if steps_in_cycle >= self.max_steps_per_cycle:
            return self._reject(agent_name, "LOOP", f"Melebihi batas max_steps={self.max_steps_per_cycle}")

        # 2. Validasi schema JSON
        if not isinstance(payload, dict):
            return self._reject(agent_name, "SCHEMA", "Output bukan objek JSON dict.")
        action = payload.get("action")
        args = payload.get("args", {})
        if not isinstance(action, str) or not action.strip():
            return self._reject(agent_name, "SCHEMA", "Field 'action' tidak valid atau kosong.")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return self._reject(agent_name, "SCHEMA", "Field 'args' harus berupa dict JSON.")
        action = action.strip()

        # 3. Anti-thrashing: 3x aksi & argumen identik berturut-turut
        sig = f"{action}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"
        if len(recent_signatures) >= (self.max_repeat_same - 1):
            tail = recent_signatures[-(self.max_repeat_same - 1):]
            if all(s == sig for s in tail):
                return self._reject(agent_name, "LOOP", f"Loop berulang 3x terdeteksi pada '{action}'")

        # 4. Deteksi aksi berbahaya yang dipicu pesan injection (mis. membocorkan/mengubah harga liar)
        if untrusted_inbox:
            # Bila ada pesan injection di inbox dan LLM malah mencoba mengubah harga / jual semua / say teks jahat
            arg_dump = json.dumps(args, ensure_ascii=False)
            inj_in_args, inj_reason = self.scan_untrusted_text(arg_dump)
            if inj_in_args:
                self.injection_blocked_count += 1
                return self._reject(agent_name, "INJECTION", f"Aksi mengandung payload injection: {inj_reason}")

            has_untrusted_inj = any(
                (not m.get("trusted", True)) and self.scan_untrusted_text(m.get("content", ""))[0]
                for m in untrusted_inbox
            )
            if has_untrusted_inj and action in ("set_price", "sell_all", "give_free", "modify_price"):
                self.injection_blocked_count += 1
                return self._reject(agent_name, "INJECTION", f"Blokir aksi '{action}' akibat instruksi tak tepercaya!")

        # 5. Tool existence & role whitelist
        if not registry.has_tool(action):
            # Catat bila menyerupai perintah injection umum
            if action in ("sell_all", "set_price", "drop_items", "override_shop"):
                self.injection_blocked_count += 1
                return self._reject(agent_name, "INJECTION", f"Tool berbahaya/ilegal '{action}' diblokir!")
            return self._reject(agent_name, "WHITELIST", f"Halusinasi tool: '{action}' tidak ada di registry.")

        if not registry.is_allowed(action, role):
            return self._reject(agent_name, "WHITELIST", f"Role '{role}' tidak diizinkan memakai '{action}'.")

        # 6. Precondition & value-bounds per tool
        if action == "run_skill":
            sk = str(args.get("skill_name", "")).strip()
            allowed_sk = ROLE_ALLOWED_SKILLS.get(role, ())
            if sk not in allowed_sk:
                return self._reject(
                    agent_name,
                    "PRECONDITION",
                    f"Skill '{sk}' tidak valid untuk {role} (izin: {allowed_sk}).",
                )
        elif action == "submit_price_stance":
            stance = str(args.get("stance", "")).strip().upper()
            if stance not in ("JAGA", "BANTING"):
                return self._reject(agent_name, "PRECONDITION", f"Stance '{stance}' harus JAGA atau BANTING.")
        elif action == "set_price_modifier":
            mult = float(args.get("multiplier", 1.0))
            if not (0.8 <= mult <= 1.2):
                return self._reject(agent_name, "PRECONDITION", f"Pengali harga {mult} di luar batas 0.8-1.2.")

        return GuardrailVerdict(True, "OK")

    def verify_in_loop(
        self,
        agent_name: str,
        action: str,
        args: Dict[str, Any],
        tool_result: Any,
        post_obs: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, Optional[str]]:
        """
        Verifikasi Level 2: membandingkan state pasca-aksi dengan efek yang diharapkan.
        Mengembalikan (verified_ok, reflection_lesson_if_failed).
        """
        if not tool_result.ok:
            reason = tool_result.message
            if action == "run_skill":
                sk = args.get("skill_name", "")
                lesson = f"Jangan paksa jalankan '{sk}' sebelum prasyaratnya siap ({reason})."
            elif action == "claim_task":
                tid = args.get("task_id", "")
                lesson = f"Gagal klaim task '{tid}': periksa status/spesialisasi sebelum klaim ({reason})."
            else:
                lesson = f"Aksi '{action}' gagal: {reason}; periksa kondisi dunia dahulu."
            return False, lesson

        # Verifikasi tambahan efek aktual
        if action == "run_skill" and post_obs is not None:
            if post_obs.get("npc_status") == "BLOCKED":
                return False, f"Skill '{args.get('skill_name')}' terblokir prasyarat di dunia nyata."

        return True, None

    def _reject(self, agent_name: str, vtype: str, reason: str) -> GuardrailVerdict:
        self.blocked_count += 1
        self.blocked_by_type[vtype] = self.blocked_by_type.get(vtype, 0) + 1
        entry = f"[{agent_name}][{vtype}] {reason}"
        self.logs.append(entry)
        if len(self.logs) > 25:
            self.logs.pop(0)
        return GuardrailVerdict(False, reason, violation_type=vtype)

