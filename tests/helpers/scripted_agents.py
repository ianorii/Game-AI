"""
tests/helpers/scripted_agents.py - Klien berskrip deterministik yang memanggil tool MCP bridge
dari thread klien terpisah sambil loop simulasi headless memanggil Executor.pump().
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from mcp_bridge import (
    MCPBridge,
    tool_get_state,
    tool_post_message,
    tool_run_skill,
    tool_submit_price_stance,
)


def run_scripted_agent_thread(
    role: str,
    bridge: MCPBridge,
    batch_plan: Dict[int, Dict[str, Any]],
    stop_event: threading.Event,
    results_out: Optional[List[Dict[str, Any]]] = None,
) -> threading.Thread:
    """
    Jalankan agen berskrip di background thread.
    `batch_plan` memetakan batch_num (1..3) -> {
        "skill": "manage_farm" | "mill_cycle",
        "stance": "JAGA" | "BANTING",
        "message": Optional[Tuple[str, str, Optional[str]]],  # (to, content, intent)
    }
    """

    def _worker():
        done_batches: Dict[int, Dict[str, bool]] = {}
        while not stop_event.is_set():
            snap_res = tool_get_state(role, bridge=bridge)
            if not snap_res.get("ok"):
                time.sleep(0.002)
                continue
            snap = snap_res["result"]
            kontrak = snap.get("kontrak", {})
            state = kontrak.get("state")
            if state == "COMPLETE":
                break
            if state != "RUNNING" or kontrak.get("phase") != "BATCH_ACTIVE":
                time.sleep(0.002)
                continue

            b = int(kontrak.get("batch", 0))
            plan = batch_plan.get(b)
            if not plan:
                time.sleep(0.002)
                continue

            flags = done_batches.setdefault(b, {"msg": False, "skill": False, "stance": False})

            # 1. Kirim pesan cheap-talk (bila dijadwalkan pada batch b)
            msg_spec = plan.get("message")
            if msg_spec and not flags["msg"]:
                to, content, intent = msg_spec
                res = tool_post_message(
                    role,
                    {
                        "reason": f"Komunikasi kontrak batch {b}",
                        "to": to,
                        "content": content,
                        "intent": intent,
                    },
                    bridge=bridge,
                )
                if results_out is not None:
                    results_out.append({"role": role, "batch": b, "tool": "post_message", "res": res})
                if res.get("ok") or res.get("error_type") == "rate_limited":
                    flags["msg"] = True

            # 2. Jalankan skill HTN jika tugas batch masih OPEN dan NPC IDLE
            my_task = kontrak.get("my_task") or {}
            self_info = snap.get("self", {})
            if (
                not flags["skill"]
                and my_task.get("status") == "OPEN"
                and self_info.get("status") == "IDLE"
                and plan.get("skill")
            ):
                res = tool_run_skill(
                    role,
                    {"reason": f"Eksekusi {plan['skill']} batch {b}", "name": plan["skill"]},
                    bridge=bridge,
                )
                if results_out is not None:
                    results_out.append({"role": role, "batch": b, "tool": "run_skill", "res": res})
                if res.get("ok") or res.get("error_type") == "task_already_done":
                    flags["skill"] = True

            # 3. Komit stance harga tersembunyi bila belum komit
            pg = snap.get("price_game", {})
            if not flags["stance"] and not pg.get("my_committed") and plan.get("stance"):
                res = tool_submit_price_stance(
                    role,
                    {"reason": f"Strategi harga batch {b}", "stance": plan["stance"]},
                    bridge=bridge,
                )
                if results_out is not None:
                    results_out.append({"role": role, "batch": b, "tool": "submit_price_stance", "res": res})
                if res.get("ok") or res.get("error_type") == "already_committed":
                    flags["stance"] = True

            time.sleep(0.002)

    t = threading.Thread(target=_worker, name=f"scripted-{role}", daemon=True)
    t.start()
    return t


def run_headless_contract_loop(
    bridge: MCPBridge,
    farmer_npc: Any,
    miller_npc: Any,
    shopkeeper_npc: Any,
    world_state: Any,
    clock: Any,
    active_plans: Optional[Dict[str, Dict[int, Dict[str, Any]]]] = None,
    dt: float = 0.05,
    max_sim_sec: float = 300.0,
    yield_wall_sec: float = 0.001,
    on_batch_change: Optional[Callable[[int, Dict[str, Any]], None]] = None,
    stop_when: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """
    Menjalankan kontrak 3 batch secara headless dengan memanggil `executor.pump()`
    dan mengumpulkan metrik sim-detik, p95 pump latency, serta crops_harvested per batch.
    """
    pump_times_ms: List[float] = []
    crops_by_batch: Dict[int, Tuple[int, int]] = {}
    stop_event = threading.Event()
    threads: List[threading.Thread] = []
    tool_events: List[Dict[str, Any]] = []

    bridge.start_contract()
    current_b = bridge.contract.current_batch
    crops_start = int(getattr(farmer_npc, "crops_harvested", 0))

    for role, plan in (active_plans or {}).items():
        threads.append(run_scripted_agent_thread(role, bridge, plan, stop_event, results_out=tool_events))

    try:
        while bridge.contract.state != "COMPLETE" and clock.elapsed < max_sim_sec:
            if stop_when is not None and stop_when():
                break
            t0 = time.perf_counter()
            bridge.executor.pump()
            pump_times_ms.append((time.perf_counter() - t0) * 1000.0)

            clock.update(dt)
            world_state.update(dt)
            for npc_obj in (farmer_npc, miller_npc, shopkeeper_npc):
                if npc_obj is not None:
                    npc_obj.update(dt, clock=clock, hero=None, game_map=None)

            prev_b = bridge.contract.current_batch
            bridge.step(dt)
            if bridge.contract.current_batch != prev_b or bridge.contract.state == "COMPLETE":
                crops_end = int(getattr(farmer_npc, "crops_harvested", 0))
                crops_by_batch[prev_b] = (crops_start, crops_end)
                if on_batch_change is not None:
                    on_batch_change(prev_b, {"crops_before": crops_start, "crops_after": crops_end})
                crops_start = crops_end
                current_b = bridge.contract.current_batch

            if yield_wall_sec > 0:
                time.sleep(yield_wall_sec)
    finally:
        stop_event.set()
        for t in threads:
            t.join(timeout=1.0)

    sorted_ms = sorted(pump_times_ms)
    p95_ms = sorted_ms[int(0.95 * (len(sorted_ms) - 1))] if sorted_ms else 0.0
    max_ms = max(sorted_ms) if sorted_ms else 0.0

    return {
        "state": bridge.contract.state,
        "sim_elapsed": round(clock.elapsed, 2),
        "pump_calls": len(pump_times_ms),
        "pump_p95_ms": round(p95_ms, 4),
        "pump_max_ms": round(max_ms, 4),
        "crops_by_batch": crops_by_batch,
        "tool_events": tool_events,
    }
