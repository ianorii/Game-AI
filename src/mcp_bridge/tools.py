"""
src/mcp_bridge/tools.py - Empat fungsi tool polos (tanpa MCP SDK) untuk kontrol agen.

Peran diikat pada sisi pemanggil/koneksi internal (`role`), bukan dari payload `args`.
Semua tool tulis mewajibkan `reason` non-kosong yang berada pada argumen pertama skema
dan dipotong ke maksimal REASON_MAX_WORDS (25 kata).
"""

from __future__ import annotations

from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import Any, Dict, Optional

from mcp_bridge.bridge import Command, MCPBridge
from mcp_bridge.config import (
    ALLOWED_RECIPIENTS,
    BRIDGE_CONFIG,
    COMPANION_ROLES,
    ROLE_DISPLAY_NAMES,
    ROLE_SKILLS,
    ROLE_TOOLS,
    VALID_COMPANION_INTENTS,
    VALID_STANCES,
)


_ACTIVE_BRIDGE: Optional[MCPBridge] = None


def set_active_bridge(bridge: Optional[MCPBridge]):
    global _ACTIVE_BRIDGE
    _ACTIVE_BRIDGE = bridge


def get_active_bridge() -> Optional[MCPBridge]:
    return _ACTIVE_BRIDGE


def _resolve_bridge(bridge: Optional[MCPBridge]) -> MCPBridge:
    b = bridge if bridge is not None else _ACTIVE_BRIDGE
    if b is None:
        raise RuntimeError("MCPBridge belum diinisialisasi.")
    return b


def _error(msg: str, error_type: str) -> Dict[str, Any]:
    return {"ok": False, "error": msg, "error_type": error_type}


def _validate_role_and_tool(role: Any, tool_name: str, bridge: MCPBridge, reason: str = "") -> Optional[Dict[str, Any]]:
    if not isinstance(role, str) or role not in ROLE_TOOLS:
        bridge.contract.record_log(str(role), tool_name, reason, False, "unknown_role")
        return _error(f"Peran '{role}' tidak dikenal.", "unknown_role")
    if tool_name not in ROLE_TOOLS[role]:
        bridge.contract.record_log(role, tool_name, reason, False, "tool_not_allowed")
        return _error(f"Tool '{tool_name}' tidak diizinkan untuk peran '{role}'.", "tool_not_allowed")
    return None


def _validate_reason(args: Dict[str, Any], role: str, tool_name: str, bridge: MCPBridge) -> tuple[Optional[str], Optional[Dict[str, Any]]]:
    raw_reason = args.get("reason")
    if not isinstance(raw_reason, str) or not raw_reason.strip():
        bridge.contract.record_log(role, tool_name, "", False, "invalid_reason")
        return None, _error("Argumen 'reason' wajib diisi dan tidak boleh kosong.", "invalid_reason")
    words = raw_reason.strip().split()
    max_words = int(BRIDGE_CONFIG["REASON_MAX_WORDS"])
    clipped = " ".join(words[:max_words])
    return clipped, None


def _enqueue_and_wait(role: str, tool_name: str, args: Dict[str, Any], reason: str, bridge: MCPBridge) -> Dict[str, Any]:
    cmd = Command(role=role, tool=tool_name, args=dict(args), reason=reason, source="agent")
    bridge.queue.push(cmd)
    timeout_sec = float(BRIDGE_CONFIG["CMD_TIMEOUT"])
    try:
        return cmd.future.result(timeout=timeout_sec)
    except FuturesTimeoutError:
        bridge.contract.record_log(role, tool_name, reason, False, "game_busy")
        return _error(f"Timeout {timeout_sec:.1f}s menunggu main loop game.", "game_busy")


def tool_get_state(role: str, args: Optional[Dict[str, Any]] = None, *, bridge: Optional[MCPBridge] = None) -> Dict[str, Any]:
    """Baca snapshot immutable peran tertentu tanpa masuk ke antrean eksekusi."""
    br = _resolve_bridge(bridge)
    err = _validate_role_and_tool(role, "get_state", br)
    if err is not None:
        return err
    snap = br.snapshot_publisher.get_snapshot(role)
    order_ids = [int(o["id"]) for o in snap.get("player_orders", []) if isinstance(o, dict) and "id" in o]
    if order_ids:
        br.contract.mark_player_orders_read(role, order_ids)
    return {"ok": True, "result": snap}


def tool_run_skill(role: str, args: Optional[Dict[str, Any]] = None, *, bridge: Optional[MCPBridge] = None) -> Dict[str, Any]:
    """Jalankan skill HTN sesuai whitelist peran (reason, name)."""
    br = _resolve_bridge(bridge)
    payload = dict(args or {})
    err = _validate_role_and_tool(role, "run_skill", br)
    if err is not None:
        return err

    reason, r_err = _validate_reason(payload, role, "run_skill", br)
    if r_err is not None or reason is None:
        return r_err  # type: ignore[return-value]

    skill_name = payload.get("name")
    allowed = ROLE_SKILLS.get(role, ())
    if not isinstance(skill_name, str) or skill_name not in allowed:
        br.contract.record_log(role, "run_skill", reason, False, "skill_not_allowed")
        return _error(f"Skill '{skill_name}' tidak diizinkan untuk peran '{role}'.", "skill_not_allowed")

    cmd_args: Dict[str, Any] = {"name": skill_name}
    if role in ("assistant", "diki", "dipi"):
        for opt_k in ("item_id", "item", "target", "target_id", "plot_id", "resource", "crop", "location"):
            if payload.get(opt_k) is not None:
                cmd_args[opt_k] = str(payload.get(opt_k))
        if "item" in cmd_args and "item_id" not in cmd_args:
            cmd_args["item_id"] = cmd_args["item"]
        raw_cnt = payload.get("count") if payload.get("count") is not None else payload.get("qty")
        if raw_cnt is not None:
            try:
                cmd_args["count"] = int(raw_cnt)
            except (TypeError, ValueError):
                br.contract.record_log(role, "run_skill", reason, False, "invalid_args")
                return _error("Parameter 'count'/'qty' harus bilangan bulat.", "invalid_args")
        if payload.get("order_id") is not None:
            try:
                cmd_args["order_id"] = int(payload.get("order_id"))
            except (TypeError, ValueError):
                br.contract.record_log(role, "run_skill", reason, False, "invalid_args")
                return _error("Parameter 'order_id' harus bilangan bulat.", "invalid_args")

    return _enqueue_and_wait(role, "run_skill", cmd_args, reason, br)


def tool_post_message(role: str, args: Optional[Dict[str, Any]] = None, *, bridge: Optional[MCPBridge] = None) -> Dict[str, Any]:
    """Kirim pesan ke MessageBoard dan tampilkan balon ucapan singkat (reason, to, content, intent=None)."""
    br = _resolve_bridge(bridge)
    payload = dict(args or {})
    err = _validate_role_and_tool(role, "post_message", br)
    if err is not None:
        return err

    reason, r_err = _validate_reason(payload, role, "post_message", br)
    if r_err is not None or reason is None:
        return r_err  # type: ignore[return-value]

    to = payload.get("to")
    own_name = ROLE_DISPLAY_NAMES.get(role, "")
    if not isinstance(to, str) or to not in ALLOWED_RECIPIENTS or to == own_name:
        br.contract.record_log(role, "post_message", reason, False, "invalid_recipient")
        return _error(f"Penerima '{to}' tidak valid.", "invalid_recipient")

    content = payload.get("content")
    if not isinstance(content, str) or not content.strip():
        br.contract.record_log(role, "post_message", reason, False, "invalid_message")
        return _error("Isi pesan 'content' tidak boleh kosong.", "invalid_message")
    clean_content = content.strip()
    max_chars = int(BRIDGE_CONFIG["MSG_MAX_CHARS"])
    if len(clean_content) > max_chars:
        br.contract.record_log(role, "post_message", reason, False, "message_too_long")
        return _error(f"Panjang pesan melebihi batas {max_chars} karakter.", "message_too_long")

    intent = payload.get("intent")
    if intent is not None:
        valid_set = VALID_COMPANION_INTENTS if role in COMPANION_ROLES else VALID_STANCES
        if not isinstance(intent, str) or intent.strip().upper() not in valid_set:
            br.contract.record_log(role, "post_message", reason, False, "invalid_intent")
            expected = "INFO atau REQUEST" if role in COMPANION_ROLES else "JAGA atau BANTING"
            return _error(f"Intent '{intent}' harus {expected}.", "invalid_intent")
        intent = intent.strip().upper()

    reply_to = payload.get("reply_to")
    if reply_to is not None:
        try:
            reply_to = int(reply_to)
        except (TypeError, ValueError):
            br.contract.record_log(role, "post_message", reason, False, "invalid_reply_to")
            return _error("Argumen 'reply_to' harus berupa bilangan bulat id perintah.", "invalid_reply_to")

    return _enqueue_and_wait(
        role,
        "post_message",
        {"to": to, "content": clean_content, "intent": intent, "reply_to": reply_to},
        reason,
        br,
    )


def tool_submit_price_stance(role: str, args: Optional[Dict[str, Any]] = None, *, bridge: Optional[MCPBridge] = None) -> Dict[str, Any]:
    """Komit stance harga tersembunyi (reason, stance in {JAGA, BANTING}) sekali per batch."""
    br = _resolve_bridge(bridge)
    payload = dict(args or {})
    err = _validate_role_and_tool(role, "submit_price_stance", br)
    if err is not None:
        return err

    reason, r_err = _validate_reason(payload, role, "submit_price_stance", br)
    if r_err is not None or reason is None:
        return r_err  # type: ignore[return-value]

    stance = payload.get("stance")
    if not isinstance(stance, str) or stance.strip().upper() not in VALID_STANCES:
        br.contract.record_log(role, "submit_price_stance", reason, False, "invalid_stance")
        return _error(f"Stance '{stance}' tidak valid; gunakan JAGA atau BANTING.", "invalid_stance")

    return _enqueue_and_wait(
        role,
        "submit_price_stance",
        {"stance": stance.strip().upper()},
        reason,
        br,
    )


def call_tool(role: str, tool_name: str, args: Optional[Dict[str, Any]] = None, *, bridge: Optional[MCPBridge] = None) -> Dict[str, Any]:
    """Dispatcher umum berdasarkan nama tool."""
    br = _resolve_bridge(bridge)
    dispatch = {
        "get_state": tool_get_state,
        "run_skill": tool_run_skill,
        "post_message": tool_post_message,
        "submit_price_stance": tool_submit_price_stance,
    }
    fn = dispatch.get(tool_name)
    if fn is None:
        if not isinstance(role, str) or role not in ROLE_TOOLS:
            br.contract.record_log(str(role), tool_name, "", False, "unknown_role")
            return _error(f"Peran '{role}' tidak dikenal.", "unknown_role")
        br.contract.record_log(role, tool_name, "", False, "unknown_tool")
        return _error(f"Tool '{tool_name}' tidak dikenal.", "unknown_tool")
    return fn(role, args, bridge=br)

