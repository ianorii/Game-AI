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


async def _run_scripted_assistant_session(
    url: str,
    poll_interval: float = 0.08,
    max_wall_sec: float = 120.0,
    stop_event: Optional[asyncio.Event] = None,
) -> Dict[str, Any]:
    """Host berskrip deterministik untuk Asisten (`SKRIP`): mengeksekusi perintah `player_orders`."""
    rtts_ms: List[float] = []
    tool_events: List[Dict[str, Any]] = []
    handled_orders: set[int] = set()
    pending_report_order: Optional[int] = None
    last_reported_task_ts: Optional[float] = None
    t_start = time.monotonic()

    def _parse_order(text: str, catalog_keys: List[str]) -> Dict[str, Any]:
        low = text.lower()
        if any(k in low for k in ("goblin", "lawan", "serang", "musuh", "basmi", "hunt")):
            tgt = "elite" if "elit" in low else "nearest"
            return {"skill": "hunt_goblin", "target": tgt}
        if any(k in low for k in ("panen", "ladang", "siram", "kebun")):
            return {"skill": "harvest_farm"}
        if any(k in low for k in ("diam", "berhenti", "tunggu", "jangan ikut", "stop", "stay")):
            return {"skill": "stay_put"}
        if any(k in low for k in ("ikut", "kawal", "follow", "sini", "dampingi")):
            return {"skill": "follow_player"}
        if any(k in low for k in ("beli", "buy", "toko")):
            chosen = None
            for k in catalog_keys:
                if k.lower() in low:
                    chosen = k
                    break
            if chosen is None:
                alias_hits = (
                    ("potion", "Potion Ekstra"),
                    ("obat", "Potion Ekstra"),
                    ("belati", "Belati Cepat"),
                    ("pedang", "Belati Cepat"),
                    ("kapak", "Kapak Berat"),
                    ("tongkat", "Tongkat Api"),
                    ("besi", "Besi"),
                    ("kulit", "Kulit"),
                    ("radish", "seeds_radish"),
                    ("lobak", "seeds_radish"),
                    ("wheat", "seeds_wheat"),
                    ("gandum", "seeds_wheat"),
                    ("botol", "bottle_empty"),
                )
                for kw, canon in alias_hits:
                    if kw in low:
                        chosen = canon
                        break
            return {"skill": "buy_item", "item_id": chosen or "Potion Ekstra", "count": 1}
        return {"skill": "unknown"}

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
                    self_info = snap.get("self") or {}
                    last_res = self_info.get("last_task_result") or {}
                    world = snap.get("world") or {}
                    catalog_keys = list((world.get("shop_catalog") or {}).keys())

                    if (
                        pending_report_order is not None
                        and self_info.get("status") == "IDLE"
                        and last_res
                        and last_res.get("t_sim") != last_reported_task_ts
                    ):
                        last_reported_task_ts = last_res.get("t_sim")
                        msg_txt = str(last_res.get("message") or "Selesai.")[:140]
                        r_res = await _timed_call(
                            session,
                            "post_message",
                            {
                                "reason": "Melaporkan hasil tugas ke PEMAIN.",
                                "to": "PEMAIN",
                                "content": msg_txt,
                                "reply_to": pending_report_order,
                            },
                        )
                        tool_events.append({"tool": "post_message", "res": r_res})
                        pending_report_order = None

                    orders = snap.get("player_orders") or []
                    for o in orders:
                        oid = int(o.get("id", 0))
                        if oid in handled_orders or self_info.get("status") != "IDLE":
                            continue
                        handled_orders.add(oid)
                        parsed = _parse_order(str(o.get("text", "")), catalog_keys)
                        if parsed["skill"] == "unknown":
                            r_res = await _timed_call(
                                session,
                                "post_message",
                                {
                                    "reason": "Menjelaskan perintah asisten yang tersedia.",
                                    "to": "PEMAIN",
                                    "content": "Perintah didukung: beli <item>, lawan goblin, panen, atau ikut.",
                                    "reply_to": oid,
                                },
                            )
                            tool_events.append({"tool": "post_message", "res": r_res})
                            continue

                        args: Dict[str, Any] = {
                            "reason": f"Menjalankan perintah pemain: {parsed['skill']}",
                            "name": parsed["skill"],
                        }
                        if parsed.get("item_id"):
                            args["item_id"] = parsed["item_id"]
                            args["count"] = parsed.get("count", 1)
                        if parsed.get("target"):
                            args["target"] = parsed["target"]
                        if parsed.get("target_id"):
                            args["target_id"] = parsed["target_id"]
                        if parsed.get("plot_id") is not None:
                            args["plot_id"] = parsed["plot_id"]
                        if parsed.get("resource"):
                            args["resource"] = parsed["resource"]
                        if parsed.get("crop"):
                            args["crop"] = parsed["crop"]
                        s_res = await _timed_call(session, "run_skill", args)
                        tool_events.append({"tool": "run_skill", "res": s_res})
                        if s_res.get("ok"):
                            pending_report_order = oid
                            break
                        err_msg = str(s_res.get("error") or "Perintah tidak bisa dijalankan.")[:140]
                        r_res = await _timed_call(
                            session,
                            "post_message",
                            {
                                "reason": "Melaporkan kendala ke PEMAIN.",
                                "to": "PEMAIN",
                                "content": err_msg,
                                "reply_to": oid,
                            },
                        )
                        tool_events.append({"tool": "post_message", "res": r_res})

                    await asyncio.sleep(poll_interval)

    sorted_rtts = sorted(rtts_ms)
    p50 = sorted_rtts[len(sorted_rtts) // 2] if sorted_rtts else 0.0
    p95 = sorted_rtts[int(0.95 * (len(sorted_rtts) - 1))] if sorted_rtts else 0.0
    return {
        "role": "assistant",
        "final_state": "OK",
        "calls": len(rtts_ms),
        "rtts_ms": rtts_ms,
        "rtt_p50_ms": round(p50, 3),
        "rtt_p95_ms": round(p95, 3),
        "events": tool_events,
    }


def _parse_companion_order_text(
    text: str,
    catalog_keys: List[str],
    role: str = "diki",
    snap: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    low = text.lower()
    if any(k in low for k in ("resource", "persiapan", "bos", "kumpul", "semua tugas")) and "goblin" not in low:
        snap_d = snap or {}
        ready_plots = list((snap_d.get("farm") or {}).get("ready_plot_ids") or ())
        ready_res = list((snap_d.get("world") or {}).get("ready_resources") or ())
        if role == "diki":
            if ready_res:
                return {"skill": "gather_resource", "resource": ready_res[0]}
            if ready_plots:
                return {"skill": "harvest_farm", "plot_id": ready_plots[0]}
            return {"skill": "gather_resource", "resource": "wood"}
        if role == "dipi":
            if len(ready_res) >= 2:
                return {"skill": "gather_resource", "resource": ready_res[1]}
            if ready_plots:
                return {"skill": "harvest_farm", "plot_id": ready_plots[0]}
            if ready_res:
                return {"skill": "gather_resource", "resource": ready_res[0]}
            coins = int((snap_d.get("world") or {}).get("coins", 0) or 0)
            if coins >= 22:
                return {"skill": "buy_item", "item_id": "Potion Ekstra", "count": 1}
            return {"skill": "gather_resource", "resource": "rock"}
    if any(k in low for k in ("goblin", "lawan", "serang", "musuh", "basmi", "hunt", "buru")):
        tgt = "elite" if "elit" in low else "nearest"
        out: Dict[str, Any] = {"skill": "hunt_goblin", "target": tgt}
        if role == "dipi" and tgt != "elite" and snap:
            free_gobs = [g for g in (snap.get("goblins") or ()) if not g.get("claimed_by")]
            if len(free_gobs) >= 2:
                out["target_id"] = free_gobs[1]["id"]
        return out
    if any(k in low for k in ("panen", "ladang", "siram", "kebun")):
        out = {"skill": "harvest_farm"}
        if role == "dipi" and snap:
            ready_plots = list((snap.get("farm") or {}).get("ready_plot_ids") or ())
            if len(ready_plots) >= 2:
                out["plot_id"] = ready_plots[1]
        return out
    if any(k in low for k in ("kunci", "tempa", "bengkel", "craft")):
        if "potion" in low or "ramuan" in low or "obat" in low:
            return {"skill": "craft_potion"}
        return {"skill": "craft_key"}
    if any(k in low for k in ("racik", "ramuan")):
        return {"skill": "craft_potion"}
    if any(k in low for k in ("tanam", "plant")) or ("bibit" in low and "beli" not in low and "buy" not in low):
        crop = "wheat" if ("gandum" in low or "wheat" in low) else "radish"
        return {"skill": "plant_crop", "crop": crop}
    if any(k in low for k in ("jual", "sell")):
        for kw, cid in (("ikan", "fish"), ("kayu", "wood"), ("batu", "rock"), ("lobak", "radish"), ("gandum", "wheat"), ("telur", "egg"), ("susu", "milk")):
            if kw in low or cid in low:
                return {"skill": "sell_item", "item_id": cid, "count": 1}
        return {"skill": "sell_item", "item_id": "fish", "count": 1}
    if any(k in low for k in ("pancing", "mancing", "ikan", "fish")):
        return {"skill": "gather_resource", "resource": "fish"}
    if any(k in low for k in ("tebang", "pohon", "kayu", "wood", "chop")):
        return {"skill": "gather_resource", "resource": "wood"}
    if any(k in low for k in ("tambang", "batu", "rock", "mine")):
        return {"skill": "gather_resource", "resource": "rock"}
    if any(k in low for k in ("telur", "ayam", "egg")):
        return {"skill": "gather_resource", "resource": "egg"}
    if any(k in low for k in ("susu", "sapi", "milk")):
        return {"skill": "gather_resource", "resource": "milk"}
    if any(k in low for k in ("diam", "berhenti", "tunggu", "jangan ikut", "stop", "stay")):
        return {"skill": "stay_put"}
    if any(k in low for k in ("heal", "sembuh", "obati", "pulih")):
        return {"skill": "heal_player"}
    if any(k in low for k in ("pergi ke", "jalan ke", "ke workshop", "ke bengkel", "ke toko", "ke ladang", "ke gerbang", "ke kincir")):
        for kw, loc in (
            ("workshop", "workshop"), ("bengkel", "workshop"),
            ("toko", "shop"), ("shop", "shop"),
            ("ladang", "farm"), ("farm", "farm"),
            ("kincir", "windmill"), ("windmill", "windmill"),
            ("gerbang", "gate"), ("gate", "gate"),
            ("bos", "boss"), ("boss", "boss"),
            ("rumah", "bed"), ("kasur", "bed"),
        ):
            if kw in low:
                return {"skill": "go_to", "location": loc}
        return {"skill": "go_to", "location": "workshop"}
    if any(k in low for k in ("ikut", "kawal", "follow", "sini", "dampingi")):
        return {"skill": "follow_player"}
    if any(k in low for k in ("beli", "buy", "toko")):
        chosen = None
        for k in catalog_keys:
            if k.lower() in low:
                chosen = k
                break
        if chosen is None:
            alias_hits = (
                ("potion", "Potion Ekstra"),
                ("obat", "Potion Ekstra"),
                ("belati", "Belati Cepat"),
                ("pedang", "Belati Cepat"),
                ("kapak", "Kapak Berat"),
                ("tongkat", "Tongkat Api"),
                ("besi", "Besi"),
                ("kulit", "Kulit"),
                ("radish", "seeds_radish"),
                ("lobak", "seeds_radish"),
                ("wheat", "seeds_wheat"),
                ("gandum", "seeds_wheat"),
                ("botol", "bottle_empty"),
            )
            for kw, canon in alias_hits:
                if kw in low:
                    chosen = canon
                    break
        return {"skill": "buy_item", "item_id": chosen or "Potion Ekstra", "count": 1}
    return {"skill": "unknown"}


async def _run_scripted_companion_pair_session(
    role: str,
    url: str,
    poll_interval: float = 0.08,
    max_wall_sec: float = 120.0,
    stop_event: Optional[asyncio.Event] = None,
) -> Dict[str, Any]:
    """Host berskrip deterministik untuk Diki / Dipi (`SKRIP`) pada mode --companions."""
    rtts_ms: List[float] = []
    tool_events: List[Dict[str, Any]] = []
    handled_orders: set[int] = set()
    t_start = time.monotonic()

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
                    self_info = snap.get("self") or {}
                    world = snap.get("world") or {}
                    catalog_keys = list((world.get("shop_catalog") or {}).keys())

                    if self_info.get("status") != "IDLE":
                        await asyncio.sleep(poll_interval)
                        continue

                    for o in (snap.get("orders") or []):
                        oid = int(o.get("id", 0))
                        if o.get("my_status") != "OPEN" or oid in handled_orders:
                            continue
                        parsed = _parse_companion_order_text(str(o.get("text", "")), catalog_keys, role=role, snap=snap)
                        if parsed["skill"] == "unknown":
                            handled_orders.add(oid)
                            r_res = await _timed_call(
                                session,
                                "post_message",
                                {
                                    "reason": "Menjelaskan 4 perintah asisten yang didukung.",
                                    "to": "PEMAIN",
                                    "content": "Perintah didukung: beli <item>, buru goblin, panen, atau ikut.",
                                    "intent": "INFO",
                                    "reply_to": oid,
                                },
                            )
                            tool_events.append({"tool": "post_message", "res": r_res})
                            continue

                        args: Dict[str, Any] = {
                            "reason": f"Menjalankan perintah PEMAIN #{oid}: {parsed['skill']}",
                            "name": parsed["skill"],
                            "order_id": oid,
                        }
                        if parsed.get("item_id"):
                            args["item"] = parsed["item_id"]
                            args["qty"] = parsed.get("count", 1)
                        if parsed.get("target"):
                            args["target"] = parsed["target"]
                        if parsed.get("target_id"):
                            args["target_id"] = parsed["target_id"]
                        if parsed.get("plot_id") is not None:
                            args["plot_id"] = parsed["plot_id"]
                        if parsed.get("resource"):
                            args["resource"] = parsed["resource"]
                        if parsed.get("crop"):
                            args["crop"] = parsed["crop"]

                        s_res = await _timed_call(session, "run_skill", args)
                        tool_events.append({"tool": "run_skill", "res": s_res})
                        err_t = s_res.get("error_type")
                        if s_res.get("ok"):
                            handled_orders.add(oid)
                            break
                        if err_t == "busy":
                            # Tunggu sampai skill selesai tanpa menandai handled
                            break
                        handled_orders.add(oid)
                        if err_t in ("already_claimed", "no_free_target", "insufficient_coins", "skill_failed"):
                            # Hanya balas ke PEMAIN jika target memang belum ada/koin kurang; untuk already_claimed cukup INFO singkat
                            msg_txt = str(s_res.get("error") or "Tidak dapat diproses.")[:140]
                            r_res = await _timed_call(
                                session,
                                "post_message",
                                {
                                    "reason": "Melaporkan status klaim atau kendala ke PEMAIN.",
                                    "to": "PEMAIN",
                                    "content": msg_txt,
                                    "intent": "INFO",
                                    "reply_to": oid,
                                },
                            )
                            tool_events.append({"tool": "post_message", "res": r_res})

                    await asyncio.sleep(poll_interval)

    sorted_rtts = sorted(rtts_ms)
    p50 = sorted_rtts[len(sorted_rtts) // 2] if sorted_rtts else 0.0
    p95 = sorted_rtts[int(0.95 * (len(sorted_rtts) - 1))] if sorted_rtts else 0.0
    return {
        "role": role,
        "final_state": "OK",
        "calls": len(rtts_ms),
        "rtts_ms": rtts_ms,
        "rtt_p50_ms": round(p50, 3),
        "rtt_p95_ms": round(p95, 3),
        "events": tool_events,
    }


async def run_scripted_mcp_session(
    role: str,
    url: str,
    plans: Optional[Dict[int, Dict[str, Any]]] = None,
    poll_interval: float = 0.05,
    max_wall_sec: float = 120.0,
    stop_event: Optional[asyncio.Event] = None,
) -> Dict[str, Any]:
    """Hubungkan ke endpoint MCP peran dan jalankan sesi (`farmer`/`miller`/`assistant`/`diki`/`dipi`)."""
    if role in ("diki", "dipi"):
        return await _run_scripted_companion_pair_session(
            role,
            url,
            poll_interval=poll_interval,
            max_wall_sec=max_wall_sec,
            stop_event=stop_event,
        )
    if role == "assistant":
        return await _run_scripted_assistant_session(
            url,
            poll_interval=poll_interval,
            max_wall_sec=max_wall_sec,
            stop_event=stop_event,
        )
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
    parser.add_argument("--role", required=True, choices=["farmer", "miller", "assistant", "diki", "dipi"])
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

