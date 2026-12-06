"""
src/llm/tools.py - MCP-Style Tool Registry & Schema untuk Agen NPC Sunnyside.

Dirancang sesuai prinsip Tool Ergonomics & Least Privilege dari slide 10_LLM sebagai Agent:
  - Nama eksplisit dan parameter ringkas (tanpa redundansi).
  - Whitelist per role (Pak Tani, Kang Penggiling, Penjaga Toko).
  - Pesan error informatif agar agen dapat melakukan self-correction.
"""

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set


@dataclass
class ToolResult:
    ok: bool
    message: str
    data: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: Dict[str, Any]
    allowed_roles: Set[str]
    handler: Callable[[Any, Dict[str, Any]], ToolResult]

    def to_mcp_schema(self) -> Dict[str, Any]:
        """Mengembalikan deskripsi schema gaya MCP untuk system prompt & inspeksi."""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": self.parameters,
            },
            "allowedRoles": sorted(self.allowed_roles),
        }


class ToolRegistry:
    """Registri tool terpusat dengan kontrol akses berbasis role (whitelist)."""

    def __init__(self):
        self._tools: Dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec):
        self._tools[spec.name] = spec

    def get(self, name: str) -> Optional[ToolSpec]:
        return self._tools.get(name)

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def is_allowed(self, tool_name: str, role: str) -> bool:
        spec = self._tools.get(tool_name)
        if spec is None:
            return False
        return role in spec.allowed_roles

    def list_for_role(self, role: str) -> List[ToolSpec]:
        return [spec for spec in self._tools.values() if role in spec.allowed_roles]

    def schemas_for_role(self, role: str) -> List[Dict[str, Any]]:
        return [s.to_mcp_schema() for s in self.list_for_role(role)]

    def execute(self, agent_ctx: Any, role: str, tool_name: str, args: Dict[str, Any]) -> ToolResult:
        spec = self._tools.get(tool_name)
        if spec is None:
            return ToolResult(False, f"Tool '{tool_name}' tidak terdaftar di registry.")
        if role not in spec.allowed_roles:
            return ToolResult(False, f"Role '{role}' tidak memiliki izin memanggil '{tool_name}'.")
        try:
            return spec.handler(agent_ctx, args or {})
        except Exception as exc:
            return ToolResult(False, f"Error saat mengeksekusi '{tool_name}': {exc}")


def build_default_tool_registry() -> ToolRegistry:
    """Membangun registri tool standar yang sudah disederhanakan sesuai aset riil game."""
    reg = ToolRegistry()

    def _get_state(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        obs = ctx.build_observation() if hasattr(ctx, "build_observation") else {}
        return ToolResult(True, "State dunia & ledger berhasil dibaca.", {"state": obs})

    def _list_skills(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        skills = ctx.memory.procedural.list_skills_for_role(ctx.role)
        names = [s["name"] for s in skills]
        return ToolResult(True, f"Skill tersedia untuk {ctx.role}: {names}", {"skills": skills})

    def _run_skill(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        skill = str(args.get("skill_name", "")).strip()
        if not skill:
            return ToolResult(False, "Parameter 'skill_name' wajib diisi.")
        if ctx.npc is None or not hasattr(ctx.npc, "set_goal"):
            return ToolResult(False, "Agen ini tidak terhubung dengan HTNNPCAgent fisik.")
        ok, msg = ctx.npc.set_goal(skill, clock=ctx.clock)
        return ToolResult(ok, msg, {"skill": skill, "npc_status": getattr(ctx.npc, "status", "IDLE")})

    def _read_inbox(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        if ctx.board is None:
            return ToolResult(True, "Inbox kosong (MessageBoard belum aktif).", {"messages": []})
        msgs = ctx.board.read_inbox(ctx.name, mark_read=True)
        return ToolResult(True, f"Membaca {len(msgs)} pesan dari inbox.", {"messages": [m.to_dict() for m in msgs]})

    def _post_message(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        if ctx.board is None:
            return ToolResult(False, "MessageBoard tidak tersedia.")
        to = str(args.get("to", "ALL")).strip() or "ALL"
        msg_type = str(args.get("msg_type", "INFO")).strip().upper() or "INFO"
        content = str(args.get("content", "")).strip()
        if not content:
            return ToolResult(False, "Parameter 'content' tidak boleh kosong.")
        sim_t = float(ctx.clock.elapsed) if ctx.clock else 0.0
        msg = ctx.board.post(sender=ctx.name, recipient=to, msg_type=msg_type, content=content, sim_time=sim_t)
        if ctx.npc is not None:
            ctx.npc.expression = "chat"
            ctx.npc.expression_timer = 2.0
        return ToolResult(True, f"Pesan terkirim ke {to} [{msg_type}].", {"message_id": msg.msg_id})

    def _say(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        text = str(args.get("text", "")).strip()[:60]
        if not text:
            return ToolResult(False, "Parameter 'text' kosong.")
        if ctx.npc is not None and hasattr(ctx.npc, "say"):
            ctx.npc.say(text, duration=4.0)
        return ToolResult(True, f"Speech bubble: '{text}'", {"text": text})

    def _claim_task(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        if ctx.ledger is None:
            return ToolResult(False, "TaskLedger tidak tersedia.")
        tid = str(args.get("task_id", "")).strip()
        if not tid:
            return ToolResult(False, "Parameter 'task_id' wajib diisi.")
        sim_t = float(ctx.clock.elapsed) if ctx.clock else 0.0
        ok, msg = ctx.ledger.claim_task(tid, owner=ctx.name, owner_role=ctx.role, sim_time=sim_t)
        if ok and ctx.npc is not None:
            ctx.npc.say(f"Ambil {tid}!", duration=3.0)
        return ToolResult(ok, msg, {"task_id": tid})

    def _create_task(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        if ctx.ledger is None:
            return ToolResult(False, "TaskLedger tidak tersedia.")
        tid = str(args.get("task_id", "")).strip()
        title = str(args.get("title", "")).strip()
        target_role = str(args.get("target_role", "")).strip()
        skill = str(args.get("skill", "")).strip()
        deps = list(args.get("deps", []) or [])
        if not (tid and title and target_role):
            return ToolResult(False, "Parameter 'task_id', 'title', dan 'target_role' wajib diisi.")
        sim_t = float(ctx.clock.elapsed) if ctx.clock else 0.0
        ok, msg = ctx.ledger.create_task(tid, title, target_role, skill, dependencies=deps, sim_time=sim_t)
        return ToolResult(ok, msg, {"task_id": tid})

    def _assign_task(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        if ctx.ledger is None:
            return ToolResult(False, "TaskLedger tidak tersedia.")
        tid = str(args.get("task_id", "")).strip()
        owner = str(args.get("owner", "")).strip()
        sim_t = float(ctx.clock.elapsed) if ctx.clock else 0.0
        ok, msg = ctx.ledger.assign_task(tid, owner, sim_time=sim_t)
        return ToolResult(ok, msg, {"task_id": tid, "owner": owner})

    def _submit_price_stance(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        if ctx.price_war is None:
            return ToolResult(False, "Sesi Perang Harga tidak sedang aktif.")
        stance = str(args.get("stance", "")).strip().upper()
        if stance not in ("JAGA", "BANTING"):
            return ToolResult(False, "Stance harus 'JAGA' atau 'BANTING'.")
        ok, msg = ctx.price_war.submit_stance(ctx.role, stance)
        if ok and ctx.npc is not None:
            ctx.npc.expression = "attack" if stance == "BANTING" else "love"
            ctx.npc.expression_timer = 2.5
            ctx.npc.say(f"Pilih: {stance} harga!", duration=3.5)
        return ToolResult(ok, msg, {"stance": stance})

    def _retrieve_knowledge(ctx: Any, args: Dict[str, Any]) -> ToolResult:
        query = str(args.get("query", "")).strip()
        if not query:
            return ToolResult(False, "Parameter 'query' tidak boleh kosong.")
        hits = ctx.memory.semantic_rag.retrieve(query, top_k=3)
        return ToolResult(True, f"Ditemukan {len(hits)} potongan pengetahuan relevan.", {"hits": hits})

    reg.register(ToolSpec(
        "get_state", "Membaca ringkasan status stok, harga, lokasi, dan ledger.",
        {}, {"farmer", "miller", "shopkeeper"}, _get_state
    ))
    reg.register(ToolSpec(
        "list_skills", "Menampilkan skill HTN yang tersedia dari npc.htn.",
        {}, {"farmer", "miller"}, _list_skills
    ))
    reg.register(ToolSpec(
        "run_skill", "Menjalankan skill HTN fisik melalui perencana SHOP & A*.",
        {"skill_name": {"type": "string", "description": "Nama compound task di npc.htn"}},
        {"farmer", "miller"}, _run_skill
    ))
    reg.register(ToolSpec(
        "read_inbox", "Membaca pesan masuk dari MessageBoard.",
        {}, {"farmer", "miller", "shopkeeper"}, _read_inbox
    ))
    reg.register(ToolSpec(
        "post_message", "Mengirim pesan koordinasi/negosiasi ke agen lain.",
        {
            "to": {"type": "string", "description": "Nama penerima atau ALL"},
            "msg_type": {"type": "string", "description": "INFO, HANDOFF, PROMISE, ALERT"},
            "content": {"type": "string", "description": "Isi pesan singkat"},
        },
        {"farmer", "miller", "shopkeeper"}, _post_message
    ))
    reg.register(ToolSpec(
        "say", "Menampilkan speech bubble teks singkat di atas kepala NPC (maks 60 huruf).",
        {"text": {"type": "string"}},
        {"farmer", "miller", "shopkeeper"}, _say
    ))
    reg.register(ToolSpec(
        "claim_task", "Mengklaim task OPEN dari TaskLedger sesuai spesialisasi.",
        {"task_id": {"type": "string"}},
        {"farmer", "miller"}, _claim_task
    ))
    reg.register(ToolSpec(
        "create_task", "Membuat task baru di TaskLedger.",
        {
            "task_id": {"type": "string"},
            "title": {"type": "string"},
            "target_role": {"type": "string"},
            "skill": {"type": "string"},
            "deps": {"type": "array"},
        },
        {"shopkeeper"}, _create_task
    ))
    reg.register(ToolSpec(
        "assign_task", "Menugaskan task ke pemilik tertentu.",
        {"task_id": {"type": "string"}, "owner": {"type": "string"}},
        {"shopkeeper"}, _assign_task
    ))
    reg.register(ToolSpec(
        "submit_price_stance", "Menentukan sikap harga ronde Perang Harga: JAGA atau BANTING.",
        {"stance": {"type": "string", "enum": ["JAGA", "BANTING"]}},
        {"farmer", "miller"}, _submit_price_stance
    ))
    reg.register(ToolSpec(
        "retrieve_knowledge", "Mencari aturan harga, resep, dan skill lewat RAG TF-IDF.",
        {"query": {"type": "string"}},
        {"farmer", "miller", "shopkeeper"}, _retrieve_knowledge
    ))

    return reg

