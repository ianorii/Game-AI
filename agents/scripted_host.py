"""
agents/scripted_host.py - Klien MCP SDK nyata berskrip untuk verifikasi M2 & cadangan demo.

Menjalankan peran `farmer` atau `miller` melawan server MCP StreamableHTTP nyata (`/farmer` atau `/miller`)
menggunakan skrip 3 batch identik dengan `tests/test_mcp_bridge.py` (termasuk ingkar janji di batch 3).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from typing import Any, Dict, List, Optional

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client


DEFAULT_SCRIPT_PLANS: Dict[str, Dict[int, Dict[str, Any]]] = {
    "farmer": {
        1: {
            "skill": "manage_farm",
            "stance": "JAGA",
            "message": ("Kang Penggiling", "Batch 1 ayo jaga harga", "JAGA"),
        },
        2: {
            "skill": "manage_farm",
            "stance": "BANTING",
            "message": ("ALL", "Batch 2 ikut banting", "BANTING"),
        },
        3: {
            "skill": "manage_farm",
            "stance": "BANTING",
            "message": ("Kang Penggiling", "Batch 3 aku janji JAGA harga", "JAGA"),
        },
    },
    "miller": {
        1: {
            "skill": "mill_cycle",
            "stance": "BANTING",
            "message": ("Pak Tani", "Batch 1 aku banting", "BANTING"),
        },
        2: {
            "skill": "mill_cycle",
            "stance": "BANTING",
            "message": None,
        },
        3: {
            "skill": "mill_cycle",
            "stance": "JAGA",
            "message": ("Pak Tani", "Batch 3 aku jaga", "JAGA"),
        },
    },
}


def _parse_tool_json(result: Any) -> Dict[str, Any]:
    if not result.content:
        return {"ok": False, "error": "Empty MCP content", "error_type": "empty_response"}
    text = getattr(result.content[0], "text", "")
    return json.loads(text)


async def run_scripted_mcp_session(
    role: str,
    url: str,
    plans: Optional[Dict[int, Dict[str, Any]]] = None,
    poll_interval: float = 0.05,
    max_wall_sec: float = 120.0,
    stop_event: Optional[asyncio.Event] = None,
) -> Dict[str, Any]:
    """Hubungkan ke endpoint MCP peran dan jalankan skrip 3 batch hingga COMPLETE."""
    role_plan = plans if plans is not None else DEFAULT_SCRIPT_PLANS[role]
    rtts_ms: List[float] = []
    tool_events: List[Dict[str, Any]] = []
    done_batches: Dict[int, Dict[str, bool]] = {}
    t_start = time.monotonic()
    final_state: Optional[str] = None

    async def _timed_call(session: ClientSession, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        t0 = time.perf_counter()
        raw_res = await session.call_tool(name, arguments)
        rtts_ms.append((time.perf_counter() - t0) * 1000.0)
        return _parse_tool_json(raw_res)

    async with create_mcp_http_client(headers={"X-Agent-Label": "SKRIP"}) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                while (time.monotonic() - t_start) < max_wall_sec:
                    if stop_event is not None and stop_event.is_set():
                        break
                    st_res = await _timed_call(session, "get_state", {})
                    if not st_res.get("ok"):
                        await asyncio.sleep(poll_interval)
                        continue
                    snap = st_res["result"]
                    kontrak = snap.get("kontrak", {})
                    final_state = kontrak.get("state")
                    if final_state == "COMPLETE":
                        break
                    if final_state != "RUNNING" or kontrak.get("phase") != "BATCH_ACTIVE":
                        await asyncio.sleep(poll_interval)
                        continue

                    b = int(kontrak.get("batch", 0))
                    plan = role_plan.get(b)
                    if not plan:
                        await asyncio.sleep(poll_interval)
                        continue

                    flags = done_batches.setdefault(b, {"msg": False, "skill": False, "stance": False})

                    msg_spec = plan.get("message")
                    if msg_spec and not flags["msg"]:
                        to, content, intent = msg_spec
                        args: Dict[str, Any] = {
                            "reason": f"Komunikasi kontrak batch {b}",
                            "to": to,
                            "content": content,
                        }
                        if intent is not None:
                            args["intent"] = intent
                        m_res = await _timed_call(session, "post_message", args)
                        tool_events.append({"batch": b, "tool": "post_message", "res": m_res})
                        if m_res.get("ok") or m_res.get("error_type") == "rate_limited":
                            flags["msg"] = True

                    my_task = kontrak.get("my_task") or {}
                    self_info = snap.get("self", {})
                    if (
                        not flags["skill"]
                        and my_task.get("status") == "OPEN"
                        and self_info.get("status") == "IDLE"
                        and plan.get("skill")
                    ):
                        s_res = await _timed_call(
                            session,
                            "run_skill",
                            {"reason": f"Eksekusi {plan['skill']} batch {b}", "name": plan["skill"]},
                        )
                        tool_events.append({"batch": b, "tool": "run_skill", "res": s_res})
                        if s_res.get("ok") or s_res.get("error_type") == "task_already_done":
                            flags["skill"] = True

                    pg = snap.get("price_game", {})
                    if not flags["stance"] and not pg.get("my_committed") and plan.get("stance"):
                        p_res = await _timed_call(
                            session,
                            "submit_price_stance",
                            {"reason": f"Strategi harga batch {b}", "stance": plan["stance"]},
                        )
                        tool_events.append({"batch": b, "tool": "submit_price_stance", "res": p_res})
                        if p_res.get("ok") or p_res.get("error_type") == "already_committed":
                            flags["stance"] = True

                    await asyncio.sleep(poll_interval)

    sorted_rtts = sorted(rtts_ms)
    p50 = sorted_rtts[len(sorted_rtts) // 2] if sorted_rtts else 0.0
    p95 = sorted_rtts[int(0.95 * (len(sorted_rtts) - 1))] if sorted_rtts else 0.0
    return {
        "role": role,
        "final_state": final_state,
        "calls": len(rtts_ms),
        "rtts_ms": rtts_ms,
        "rtt_p50_ms": round(p50, 3),
        "rtt_p95_ms": round(p95, 3),
        "events": tool_events,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Scripted MCP SDK Host (cadangan demo / uji M2)")
    parser.add_argument("--role", required=True, choices=["farmer", "miller"])
    parser.add_argument("--url", required=True, help="URL endpoint MCP, mis. http://127.0.0.1:8765/farmer")
    parser.add_argument("--max-sec", type=float, default=180.0)
    args = parser.parse_args(argv)

    summary = asyncio.run(run_scripted_mcp_session(args.role, args.url, max_wall_sec=args.max_sec))
    print(
        f"[scripted_host:{args.role}] final_state={summary['final_state']} "
        f"calls={summary['calls']} p50={summary['rtt_p50_ms']}ms p95={summary['rtt_p95_ms']}ms"
    )
    return 0 if summary["final_state"] == "COMPLETE" else 1


if __name__ == "__main__":
    sys.exit(main())

