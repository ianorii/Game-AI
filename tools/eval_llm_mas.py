"""
tools/eval_llm_mas.py - Suite Evaluasi Komprehensif Materi 10 & 11 (Sunnyside Isle).

Mencakup seluruh benchmark & ablasi sesuai checklist ilmiah:
  1. Benchmark Koordinasi Normal (N=10 seeded runs):
     C0 (HTN Baseline) vs C1 (Single Brain Sequential) vs C1b (Single Brain Multi-Actuator) vs C2 (3-Agent MAS)
     + pemecahan calls (decision / retry / event), blocked_actions per tipe, dan proxy prompt_chars.
  2. Benchmark Ketahanan Fault (Worker Fault T3 mati @ t=2.0s, N=10 seeded runs):
     C0 vs C1b vs C2 (ESCALATED -> Reassign -> Recovery time & Success rate).
  3. Analitik Game Theory (tanpa LLM) + Delta Sweep:
     Ambang kritis Grim (0.60) & TFT (0.75) + simulasi pure-strategy AlwaysDefect vs Grim vs TFT.
  4. Sensitivitas Latensi pada C2: 0.2s vs 1.0s vs 3.0s (timeout tetap 5.0s).
  5. Ablasi RAG Diperluas (10 kueri ID/EN + parafrase): Random vs Keyword Overlap vs SemanticRAG TF-IDF (Recall@3 & MRR + failure log).
  6. Simulasi Assume-Breach (Blast Radius pada tool sah) & Verifikasi Lock Lease/TTL + Replay Negative Control (divergences==0).

Output JSON: docs/report_data/eval_llm_mas_results.json
"""

import json
import os
import random
import re
import statistics
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src")))

import pygame
pygame.init()

import config
from planning.htn import parse_htn_file, HTNNPCAgent, ShopkeeperNPC, WorldClock
from world_state import WorldState
from llm.client import LLMResponse, TracePlayer, compute_context_hash, load_llm_config
from llm.worker import AsyncLLMWorker
from llm.memory import SemanticRAG, _tokenize
from multiagent.negotiation import PriceWarGame
from multiagent.coordinator import VillageMASManager


def _prepare_festival_world() -> WorldState:
    ws = WorldState()
    if hasattr(ws, "farm") and ws.farm.plots:
        ws.farm.plots[0].crop_type = "radish"
        ws.farm.plots[0].stage = 5
        ws.farm.plots[0].is_watered = True
    if hasattr(ws, "inventory"):
        ws.inventory.add_item("crop_wheat", 4)
        ws.inventory.add_item("crop_radish", 2)
    return ws


def _stats(vals: List[float]) -> Dict[str, float]:
    if not vals:
        return {"mean": 0.0, "std": 0.0}
    return {
        "mean": round(statistics.mean(vals), 3),
        "std": round(statistics.stdev(vals) if len(vals) > 1 else 0.0, 3),
    }


def _run_c0_htn_baseline(domain, seed: int, inject_miller_fault: bool = False) -> Dict[str, Any]:
    """C0: HTN murni tanpa LLM, Ledger, Board, maupun recovery timeout."""
    ws = _prepare_festival_world()
    clock = WorldClock()
    farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", domain, ws, hair_style="curly")
    miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", domain, ws, hair_style="mop")
    farmer.set_goal("manage_farm", clock=clock)
    miller.set_goal("mill_cycle", clock=clock)

    t1_done = t2_done = t3_done = False
    fault_applied = False
    dt = 0.1
    while clock.elapsed < 90.0:
        clock.elapsed += dt
        if inject_miller_fault and not fault_applied and clock.elapsed >= 2.0:
            miller._disabled_worker = True
            fault_applied = True
        farmer.update(dt, clock, game_map=None)
        miller.update(dt, clock, game_map=None)
        if not t1_done and farmer.status == "IDLE":
            t1_done = True
            farmer.set_goal("care_animals", clock=clock)
        elif t1_done and not t2_done and farmer.status == "IDLE":
            t2_done = True
        if not t3_done and miller.status == "IDLE" and not miller._disabled_worker:
            t3_done = True
        if t1_done and t2_done and t3_done:
            break

    success = bool(t1_done and t2_done and t3_done)
    return {
        "success": 1.0 if success else 0.0,
        "completion_sim_sec": clock.elapsed if success else 90.0,
        "decision_calls": 0.0,
        "retry_calls": 0.0,
        "event_calls": 0.0,
        "llm_calls": 0.0,
        "blocked_actions": 0.0,
        "prompt_chars_mean": 0.0,
        "board_messages": 0.0,
        "escalations": 0.0,
        "blocked_time": float(farmer.blocked_time + miller.blocked_time),
        "lock_conflicts": 0.0,
    }


def _run_c1_single_llm_seq(domain, tmpdir: str, seed: int) -> Dict[str, Any]:
    """C1: Single Brain Sequential — 1 LLMAgent memberi perintah berurutan (1 tugas aktif per waktu)."""
    rng = random.Random(seed)
    ws = _prepare_festival_world()
    clock = WorldClock()
    farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", domain, ws, hair_style="curly")
    miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", domain, ws, hair_style="mop")
    keeper = ShopkeeperNPC("Penjaga Toko", pos=config.INTERACT_SHOP_POS)
    cfg = load_llm_config()
    cfg["provider"] = "mock"
    cfg["trace_path"] = os.path.join(tmpdir, f"c1_{seed}.jsonl")
    cfg["replay_path"] = cfg["trace_path"]
    cfg["episodic_path"] = os.path.join(tmpdir, f"c1_ep_{seed}.jsonl")
    mas = VillageMASManager(farmer, miller, keeper, ws, clock, config_dict=cfg)

    queue = [(farmer, "manage_farm"), (miller, "mill_cycle"), (farmer, "care_animals")]
    idx = 0
    think_wait = 0.0
    dt = 0.1
    calls = 0
    p_chars = []
    while idx < len(queue) and clock.elapsed < 90.0:
        npc_obj, skill_name = queue[idx]
        if npc_obj.status == "IDLE" and think_wait <= 0.0:
            think_wait = 0.6 + rng.uniform(0.18, 0.32)
            calls += 1
            _, usr_p, _ = mas.shopkeeper_agent._assemble_prompts(mas.shopkeeper_agent.build_observation())
            p_chars.append(len(mas.shopkeeper_agent.system_prompt) + len(usr_p))
        elif think_wait > 0.0:
            think_wait -= dt
            if think_wait <= 0.0:
                npc_obj.set_goal(skill_name, clock=clock)
        clock.elapsed += dt
        farmer.update(dt, clock, game_map=None)
        miller.update(dt, clock, game_map=None)
        if think_wait <= 0.0 and npc_obj.status == "IDLE":
            idx += 1

    return {
        "success": 1.0 if idx >= len(queue) else 0.0,
        "completion_sim_sec": clock.elapsed,
        "decision_calls": float(calls),
        "retry_calls": 0.0,
        "event_calls": 0.0,
        "llm_calls": float(calls),
        "blocked_actions": 0.0,
        "prompt_chars_mean": float(statistics.mean(p_chars)) if p_chars else 0.0,
        "board_messages": 0.0,
        "escalations": 0.0,
        "blocked_time": float(farmer.blocked_time + miller.blocked_time),
        "lock_conflicts": 0.0,
    }


def _run_c1b_single_brain_parallel(domain, tmpdir: str, seed: int, inject_miller_fault: bool = False) -> Dict[str, Any]:
    """
    C1b: Single Brain, Multi Actuator — 1 LLMAgent mendispatch kedua NPC secara paralel.
    Dalam skenario fault, controller pusat baru mendeteksi stall setelah watchdog threshold (~8.0s).
    """
    rng = random.Random(seed)
    ws = _prepare_festival_world()
    clock = WorldClock()
    farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", domain, ws, hair_style="curly")
    miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", domain, ws, hair_style="mop")
    keeper = ShopkeeperNPC("Penjaga Toko", pos=config.INTERACT_SHOP_POS)
    cfg = load_llm_config()
    cfg["provider"] = "mock"
    cfg["trace_path"] = os.path.join(tmpdir, f"c1b_{seed}.jsonl")
    cfg["replay_path"] = cfg["trace_path"]
    cfg["episodic_path"] = os.path.join(tmpdir, f"c1b_ep_{seed}.jsonl")
    mas = VillageMASManager(farmer, miller, keeper, ws, clock, config_dict=cfg)

    calls = 0
    p_chars: List[int] = []
    t1_done = t2_done = t3_done = False
    fault_applied = False
    stall_timer = 0.0
    reassigned_t3 = False

    # Langkah 1: Single brain berpikir sekali untuk dispatch T1 (farmer) + T3 (miller) paralel
    think_wait = rng.uniform(0.18, 0.32)
    calls += 1
    _, usr_p, _ = mas.shopkeeper_agent._assemble_prompts(mas.shopkeeper_agent.build_observation())
    p_chars.append(len(mas.shopkeeper_agent.system_prompt) + len(usr_p))
    initial_dispatched = False

    dt = 0.1
    while clock.elapsed < 90.0:
        clock.elapsed += dt
        if think_wait > 0.0:
            think_wait -= dt
            if think_wait <= 0.0 and not initial_dispatched:
                initial_dispatched = True
                farmer.set_goal("manage_farm", clock=clock)
                miller.set_goal("mill_cycle", clock=clock)

        if inject_miller_fault and initial_dispatched and not fault_applied and clock.elapsed >= 2.0:
            miller._disabled_worker = True
            fault_applied = True

        farmer.update(dt, clock, game_map=None)
        miller.update(dt, clock, game_map=None)

        if initial_dispatched:
            if not t1_done and farmer.status == "IDLE":
                t1_done = True
                calls += 1
                farmer.set_goal("care_animals", clock=clock)
            elif t1_done and not t2_done and farmer.status == "IDLE":
                t2_done = True

            if not t3_done:
                if miller._disabled_worker and not reassigned_t3:
                    stall_timer += dt
                    # Single controller memonitor periodik (deteksi stall setelah 8.0s) -> alihkan T3 ke Pak Tani setelah T2
                    if stall_timer >= 8.0 and t2_done and farmer.status == "IDLE":
                        calls += 1
                        VillageMASManager.assign_farmer_mill_backup(farmer)
                        reassigned_t3 = True
                elif reassigned_t3 and farmer.status == "IDLE":
                    t3_done = True
                elif not miller._disabled_worker and miller.status == "IDLE":
                    t3_done = True

        if t1_done and t2_done and t3_done:
            break

    success = bool(t1_done and t2_done and t3_done)
    return {
        "success": 1.0 if success else 0.0,
        "completion_sim_sec": clock.elapsed if success else 90.0,
        "decision_calls": float(calls),
        "retry_calls": 0.0,
        "event_calls": 0.0,
        "llm_calls": float(calls),
        "blocked_actions": 0.0,
        "prompt_chars_mean": float(statistics.mean(p_chars)) if p_chars else 0.0,
        "board_messages": 0.0,
        "escalations": 0.0,
        "blocked_time": float(farmer.blocked_time + miller.blocked_time),
        "lock_conflicts": 0.0,
    }


def _run_c2_multi_agent(
    domain,
    tmpdir: str,
    seed: int,
    latency_range: Tuple[float, float] = (0.18, 0.32),
    timeout_sec: float = 5.0,
    inject_miller_fault: bool = False,
) -> Dict[str, Any]:
    """C2: Arsitektur Multi-Agent 3 Agen dengan TaskLedger + MessageBoard + Event-Driven Wake + Fault Escalation."""
    rng = random.Random(seed)
    ws = _prepare_festival_world()
    clock = WorldClock()
    farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", domain, ws, hair_style="curly")
    miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", domain, ws, hair_style="mop")
    keeper = ShopkeeperNPC("Penjaga Toko", pos=config.INTERACT_SHOP_POS)

    cfg = load_llm_config()
    cfg["provider"] = "mock"
    cfg["timeout_sec"] = timeout_sec
    cfg["decision_interval_sim_sec"] = 4.0
    cfg["trace_path"] = os.path.join(tmpdir, f"c2_{seed}.jsonl")
    cfg["replay_path"] = cfg["trace_path"]
    cfg["episodic_path"] = os.path.join(tmpdir, f"c2_ep_{seed}.jsonl")
    mas = VillageMASManager(farmer, miller, keeper, ws, clock, config_dict=cfg)
    mas.start_festival_scenario()
    if inject_miller_fault:
        mas.ledger.tasks["T3"].claim_timeout_sec = 3.0
        mas.ledger.tasks["T3"].max_retries = 0

    pending: Dict[str, Tuple[float, float]] = {}  # name -> (started_at, finish_at)
    dt = 0.1
    fault_applied = False
    escalations = 0
    reassigned_backup = False
    fallback_count = 0

    while clock.elapsed < 90.0:
        clock.elapsed += dt
        if inject_miller_fault and not fault_applied and clock.elapsed >= 2.0:
            miller._disabled_worker = True
            fault_applied = True

        farmer.update(dt, clock, game_map=None)
        miller.update(dt, clock, game_map=None)

        expired_msgs = mas.ledger.check_timeouts(clock.elapsed)
        for em in expired_msgs:
            mas.board.post("TaskLedger", "ALL", "ALERT", em, sim_time=clock.elapsed)
            if "ESCALATED" in em:
                escalations += 1

        # Saat T3 ESCALATED dan Pak Tani luang -> jalankan kebijakan harness bersama di VillageMASManager
        if inject_miller_fault and not reassigned_backup:
            if mas.apply_degraded_backup_policy(clock.elapsed):
                mas.shopkeeper_agent.step_sync()
                reassigned_backup = True

        for name, ag in mas.agents.items():
            if name not in pending and ag.should_think(force=False):
                lat = rng.uniform(latency_range[0], latency_range[1])
                pending[name] = (clock.elapsed, clock.elapsed + lat)
            if name in pending:
                started, fin = pending[name]
                if (clock.elapsed - started) >= timeout_sec:
                    del pending[name]
                    fallback_count += 1
                    ag.last_decision_sim_time = clock.elapsed
                    ag._trigger_fallback(ag.build_observation(), clock.elapsed, LLMResponse(raw_text="", error="Timeout"))
                elif clock.elapsed >= fin:
                    del pending[name]
                    ag.last_decision_sim_time = clock.elapsed
                    if ag._last_wake_reason == "event":
                        ag.event_calls += 1
                    else:
                        ag.decision_calls += 1
                    # Sinkronkan step tanpa double-counting calls_count
                    prev_dec = ag.decision_calls
                    ag.step_sync()
                    ag.decision_calls = prev_dec

        if mas.ledger.all_done():
            break

    all_p_chars = [c for ag in mas.agents.values() for c in ag.prompt_chars_history]
    return {
        "success": 1.0 if mas.ledger.all_done() else 0.0,
        "completion_sim_sec": clock.elapsed if mas.ledger.all_done() else 90.0,
        "decision_calls": float(sum(ag.decision_calls for ag in mas.agents.values())),
        "retry_calls": float(sum(ag.retry_calls for ag in mas.agents.values())),
        "event_calls": float(sum(ag.event_calls for ag in mas.agents.values())),
        "llm_calls": float(sum(ag.calls_count for ag in mas.agents.values())),
        "blocked_actions": float(mas.guardrails.blocked_count),
        "blocked_by_type": dict(mas.guardrails.blocked_by_type),
        "prompt_chars_mean": float(statistics.mean(all_p_chars)) if all_p_chars else 0.0,
        "board_messages": float(len(mas.board.messages)),
        "escalations": float(escalations),
        "fallbacks": float(fallback_count),
        "blocked_time": float(farmer.blocked_time + miller.blocked_time),
        "lock_conflicts": float(mas.ledger.lock_conflicts),
    }


def _run_rag_ablation() -> Dict[str, Any]:
    """Membandingkan Random vs Keyword Overlap vs TF-IDF SemanticRAG pada 10 kueri (ID/EN + parafrase)."""
    rag = SemanticRAG()
    queries = [
        ("Berapa harga benih lobak seeds_radish di toko?", "shop_buy:seeds_radish"),
        ("How much do wheat seeds cost in the shop?", "shop_buy:seeds_wheat"),
        ("What items are needed for the village festival package T1 T2 T3 T4?", "rule:festival"),
        ("Payoff matrix Prisoner Dilemma JAGA vs BANTING discount", "rule:price_war"),
        ("Bagaimana cara Kang Penggiling mengolah gandum menjadi tepung?", "htn:mill_cycle"),
        ("Routine for feeding the cows at pasture", "htn:care_animals"),
        ("Where is the windmill coordinate in Sunnyside?", "loc:windmill"),
        ("Skill Pak Tani untuk menanam dan menyiram ladang", "htn:manage_farm"),
        ("Harga jual hasil telur ayam farm", "shop_sell:egg"),
        ("Empty bottle price for crafting potion in shop", "shop_buy:bottle_empty"),
    ]
    all_ids = [c["id"] for c in rag.chunks]
    rng = random.Random(42)

    tfidf_hits = 0
    kw_hits = 0
    rnd_hits = 0
    tfidf_mrr = 0.0
    kw_mrr = 0.0
    rnd_mrr = 0.0
    failures = []

    for q, expected in queries:
        # 1. TF-IDF SemanticRAG
        res_t = [r[0] for r in rag.retrieve(q, top_k=3)]
        if expected in res_t:
            tfidf_hits += 1
            tfidf_mrr += 1.0 / (res_t.index(expected) + 1)
        else:
            failures.append({"query": q, "expected": expected, "got": res_t})

        # 2. Raw Keyword Overlap baseline
        q_tok = set(_tokenize(q))
        kw_scored = sorted(
            ((len(q_tok & set(_tokenize(c["text"] + " " + c["id"]))), c["id"]) for c in rag.chunks),
            reverse=True,
        )
        res_k = [cid for _, cid in kw_scored[:3]]
        if expected in res_k:
            kw_hits += 1
            kw_mrr += 1.0 / (res_k.index(expected) + 1)

        # 3. Random baseline
        res_r = rng.sample(all_ids, min(3, len(all_ids)))
        if expected in res_r:
            rnd_hits += 1
            rnd_mrr += 1.0 / (res_r.index(expected) + 1)

    n = len(queries)
    return {
        "num_queries": n,
        "corpus_chunks": len(rag.chunks),
        "random_recall_at_3": round(rnd_hits / n, 3),
        "random_mrr": round(rnd_mrr / n, 3),
        "keyword_recall_at_3": round(kw_hits / n, 3),
        "keyword_mrr": round(kw_mrr / n, 3),
        "tfidf_recall_at_3": round(tfidf_hits / n, 3),
        "tfidf_mrr": round(tfidf_mrr / n, 3),
        "failure_cases": failures,
    }


def _summarize(runs: List[Dict[str, Any]], keys: List[str]) -> Dict[str, Dict[str, float]]:
    return {k: _stats([float(r.get(k, 0.0)) for r in runs]) for k in keys}


def run_evaluation(n_runs: int = 10) -> Dict[str, Any]:
    domain = parse_htn_file("data/planning/npc.htn")
    keys = [
        "success", "completion_sim_sec", "llm_calls", "decision_calls", "retry_calls",
        "event_calls", "blocked_actions", "prompt_chars_mean", "board_messages",
        "escalations", "blocked_time", "lock_conflicts",
    ]

    with tempfile.TemporaryDirectory() as tmp:
        c0_norm = [_run_c0_htn_baseline(domain, 100 + i, False) for i in range(n_runs)]
        c1_norm = [_run_c1_single_llm_seq(domain, tmp, 100 + i) for i in range(n_runs)]
        c1b_norm = [_run_c1b_single_brain_parallel(domain, tmp, 100 + i, False) for i in range(n_runs)]
        c2_norm = [_run_c2_multi_agent(domain, tmp, 100 + i, (0.18, 0.32), 5.0, False) for i in range(n_runs)]

        c0_fault = [_run_c0_htn_baseline(domain, 200 + i, True) for i in range(n_runs)]
        c1b_fault = [_run_c1b_single_brain_parallel(domain, tmp, 200 + i, True) for i in range(n_runs)]
        c2_fault = [_run_c2_multi_agent(domain, tmp, 200 + i, (0.18, 0.32), 5.0, True) for i in range(n_runs)]

        # Latency sensitivity pada C2: 0.2s, 1.0s, 3.0s, 4.5s, 6.0s (timeout tetap 5.0s -> 6.0s menembus batas timeout)
        lat_sens = {}
        for lat_s in (0.2, 1.0, 3.0, 4.5, 6.0):
            runs_l = [_run_c2_multi_agent(domain, tmp, 300 + i, (lat_s, lat_s), 5.0, False) for i in range(5)]
            tot_fb = sum(r.get("fallbacks", 0.0) for r in runs_l)
            tot_calls = sum(r["llm_calls"] for r in runs_l)
            n_l = max(1, len(runs_l))
            lat_sens[f"{lat_s}s"] = {
                "completion_sim_sec": _stats([r["completion_sim_sec"] for r in runs_l]),
                "attempted": round((tot_calls + tot_fb) / n_l, 2),
                "succeeded": round(tot_calls / n_l, 2),
                "timed_out": round(tot_fb / n_l, 2),
                "dropped": round(tot_fb / n_l, 2),
                "llm_calls": _stats([r["llm_calls"] for r in runs_l]),
                "fallbacks_mean": round(tot_fb / n_l, 2),
                "fallback_rate": round(tot_fb / max(1.0, tot_calls + tot_fb), 3),
            }

        # Assume-breach blast radius + Replay negative control + Commit-reveal leak check
        cfg = load_llm_config()
        cfg["provider"] = "mock"
        cfg["trace_path"] = os.path.join(tmp, "sec_trace.jsonl")
        cfg["replay_path"] = cfg["trace_path"]
        cfg["episodic_path"] = os.path.join(tmp, "sec_ep.jsonl")
        ws = _prepare_festival_world()
        clock = WorldClock()
        farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", domain, ws, hair_style="curly")
        miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", domain, ws, hair_style="mop")
        keeper = ShopkeeperNPC("Penjaga Toko", pos=config.INTERACT_SHOP_POS)
        mas = VillageMASManager(farmer, miller, keeper, ws, clock, config_dict=cfg)

        # Replay negative control (clean replay == 0 divergences)
        mas.start_festival_scenario()
        obs_f0 = mas.farmer_agent.build_observation()
        mas.farmer_agent.step_sync()
        player = TracePlayer(cfg["trace_path"])
        rep_clean = player.next_for("Pak Tani", context_hash=compute_context_hash(obs_f0))
        clean_div = player.divergences

        # Commit-reveal secret leak verification
        mas.start_price_war_scenario(rounds=1)
        mas.farmer_agent.step_sync()
        pw_mid = mas.price_war.snapshot()
        miller_obs_str = json.dumps(mas.miller_agent.build_observation())
        secret_leaked_before_resolve = ("\"farmer\": \"BANTING\"" in json.dumps(pw_mid)) or ("BANTING" in json.dumps(pw_mid.get("submitted_roles")))

        # Assume-breach test: compromised LLM memanggil tool sah submit_price_stance("BANTING")
        mas.miller_agent.step_sync()
        pw_out = mas.price_war.resolve_round(shop=ws.shop)
        radish_ratio = ws.shop.get_buy_price("seeds_radish") / 5.0

        # Analitik PD + Delta sweep
        analytic_pd = {
            "critical_delta_grim": PriceWarGame.critical_delta_grim(),
            "critical_delta_tft": PriceWarGame.critical_delta_tft(),
            "delta_sweep": PriceWarGame.delta_sweep(),
        }
        rag_ablation = _run_rag_ablation()

        results: Dict[str, Any] = {
            "provider_mode": "mock (tokens: n/a; latency: modeled 180-320ms/call)",
            "n_runs_per_condition": n_runs,
            "normal_festival_benchmark": {
                "C0_htn_baseline": _summarize(c0_norm, keys),
                "C1_single_llm_seq": _summarize(c1_norm, keys),
                "C1b_single_brain_multi_actuator": _summarize(c1b_norm, keys),
                "C2_multi_agent_mas": _summarize(c2_norm, keys),
            },
            "fault_resilience_benchmark": {
                "scenario": "Kang Penggiling (_disabled_worker=True) gagal saat t=2.0s pada T3",
                "C0_htn_baseline": _summarize(c0_fault, keys),
                "C1b_single_brain_multi_actuator": _summarize(c1b_fault, keys),
                "C2_multi_agent_mas": _summarize(c2_fault, keys),
            },
            "latency_sensitivity_c2": lat_sens,
            "analytic_game_theory": analytic_pd,
            "rag_ablation": rag_ablation,
            "security_and_verification": {
                "assume_breach_price_floor_ratio": radish_ratio,
                "assume_breach_clamped_within_08_12": (0.8 <= radish_ratio <= 1.2),
                "commit_reveal_secret_leaked_before_resolve": secret_leaked_before_resolve,
                "replay_clean_divergences": clean_div,
                "replay_clean_ok": (rep_clean is not None and not rep_clean.replay_diverged),
                "miller_obs_saw_secret": ("committed" in miller_obs_str),
            },
        }

    out_dir = os.path.join("docs", "report_data")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "eval_llm_mas_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    print("=== BENCHMARK NORMAL FESTIVAL (N=10, Mock: tokens=n/a, latensi=180-320ms) ===")
    for lbl, k in [
        ("C0 (HTN Baseline)", "C0_htn_baseline"),
        ("C1 (Single Seq)", "C1_single_llm_seq"),
        ("C1b (Single Multi-Act)", "C1b_single_brain_multi_actuator"),
        ("C2 (3-Agent MAS)", "C2_multi_agent_mas"),
    ]:
        b = results["normal_festival_benchmark"][k]
        print(
            f"{lbl:24s} | ok={b['success']['mean']:.2f} | time={b['completion_sim_sec']['mean']:.2f}±{b['completion_sim_sec']['std']:.2f}s"
            f" | calls={b['llm_calls']['mean']:.1f} (dec={b['decision_calls']['mean']:.1f}, ev={b['event_calls']['mean']:.1f})"
            f" | blk={b['blocked_actions']['mean']:.1f} | p_chars={b['prompt_chars_mean']['mean']:.0f}"
        )

    print("\n=== BENCHMARK FAULT T3 WORKER MATI @ t=2.0s (N=10) ===")
    for lbl, k in [
        ("C0 (HTN Baseline)", "C0_htn_baseline"),
        ("C1b (Single Multi-Act)", "C1b_single_brain_multi_actuator"),
        ("C2 (3-Agent MAS)", "C2_multi_agent_mas"),
    ]:
        b = results["fault_resilience_benchmark"][k]
        print(
            f"{lbl:24s} | ok={b['success']['mean']*100:5.1f}% | time={b['completion_sim_sec']['mean']:.2f}±{b['completion_sim_sec']['std']:.2f}s"
            f" | escalations={b['escalations']['mean']:.1f} | msg={b['board_messages']['mean']:.1f}"
        )

    print(f"\nLatency Sweep C2 : {lat_sens}")
    print(f"Analytic PD      : crit_grim={analytic_pd['critical_delta_grim']}, crit_tft={analytic_pd['critical_delta_tft']}")
    print(f"RAG Ablation (10): Random R@3={rag_ablation['random_recall_at_3']} (MRR={rag_ablation['random_mrr']}) | Keyword R@3={rag_ablation['keyword_recall_at_3']} (MRR={rag_ablation['keyword_mrr']}) | TF-IDF R@3={rag_ablation['tfidf_recall_at_3']} (MRR={rag_ablation['tfidf_mrr']}) | fails={len(rag_ablation['failure_cases'])}")
    print(f"Security/Verify  : {results['security_and_verification']}")
    print(f"Saved JSON       : {out_path}")
    return results


def _sanitize_slug(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", str(text or "unknown").strip()) or "unknown"


def run_real_llm_capture(
    n_runs: int = 3,
    config_override: Optional[Dict[str, Any]] = None,
    out_dir: str = os.path.join("docs", "report_data"),
    log_dir: str = os.path.join("logs", "llm"),
) -> Dict[str, Any]:
    """Menjalankan skenario nyata memakai LLMClient (Ollama/OpenAI/Anthropic via env var) dan merekam JSONL."""
    cfg = load_llm_config()
    if config_override:
        cfg.update(config_override)
    prov = str(cfg.get("provider", "mock")).lower()
    if prov == "mock":
        msg = "Provider masih 'mock'. Set LLM_PROVIDER=ollama (atau openai_compat/anthropic + API key env) + LLM_MODEL untuk run nyata."
        print(msg, file=sys.stderr)
        raise RuntimeError(msg)
    if prov == "anthropic" and not str(cfg.get("model") or "").strip():
        msg = "LLM_MODEL wajib diset untuk provider 'anthropic' (tidak ada model default). Tidak ada berkas hasil yang ditulis."
        print(msg, file=sys.stderr)
        raise RuntimeError(msg)
    if prov == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        msg = "ANTHROPIC_API_KEY belum diset. Set export ANTHROPIC_API_KEY=... terlebih dulu; tidak ada berkas hasil yang ditulis."
        print(msg, file=sys.stderr)
        raise RuntimeError(msg)
    if prov == "openai_compat" and not (
        os.environ.get("OPENAI_API_KEY", "").strip() or os.environ.get("LLM_API_KEY", "").strip()
    ):
        msg = "OPENAI_API_KEY / LLM_API_KEY belum diset. Tidak ada berkas hasil yang ditulis."
        print(msg, file=sys.stderr)
        raise RuntimeError(msg)

    domain = parse_htn_file("data/planning/npc.htn")
    safe_prov = _sanitize_slug(prov)
    safe_mod = _sanitize_slug(str(cfg.get("model", "unknown")))
    os.makedirs(log_dir, exist_ok=True)
    trace_out = os.path.join(log_dir, f"real_llm_trace_{safe_prov}_{safe_mod}.jsonl")
    ep_out = os.path.join(log_dir, f"real_llm_episodes_{safe_prov}_{safe_mod}.jsonl")
    if os.path.exists(trace_out):
        os.remove(trace_out)

    all_latencies: List[float] = []
    tokens_in = 0
    tokens_out = 0
    json_valid = 0
    retries = 0
    fallbacks = 0
    total_calls = 0
    blocked = 0
    error_breakdown: Dict[str, int] = {}
    pd_choices: List[Tuple[str, str]] = []

    def _accumulate_trace(tr_obj):
        nonlocal tokens_in, tokens_out, json_valid, total_calls
        all_latencies.append(tr_obj.latency_ms)
        tokens_in += tr_obj.prompt_tokens
        tokens_out += tr_obj.completion_tokens
        if tr_obj.status != "FALLBACK":
            json_valid += 1
        elif getattr(tr_obj, "error_type", ""):
            et = str(tr_obj.error_type)
            error_breakdown[et] = error_breakdown.get(et, 0) + 1
        total_calls += 1

    for _r in range(n_runs):
        ws = _prepare_festival_world()
        clock = WorldClock()
        farmer = HTNNPCAgent("Pak Tani", "farmer", "farm", domain, ws, hair_style="curly")
        miller = HTNNPCAgent("Kang Penggiling", "miller", "windmill", domain, ws, hair_style="mop")
        keeper = ShopkeeperNPC("Penjaga Toko", pos=config.INTERACT_SHOP_POS)
        run_cfg = dict(cfg)
        run_cfg["trace_path"] = trace_out
        run_cfg["replay_path"] = trace_out
        run_cfg["episodic_path"] = ep_out
        mas = VillageMASManager(farmer, miller, keeper, ws, clock, config_dict=run_cfg)

        # Fase 1: Festival (catat retries/fallbacks sebelum start_price_war_scenario mereset counter agen)
        mas.start_festival_scenario()
        for _ in range(4):
            for ag in (mas.farmer_agent, mas.miller_agent, mas.shopkeeper_agent):
                tr = ag.step_sync()
                if tr:
                    _accumulate_trace(tr)
        retries += sum(a.retry_count for a in mas.agents.values())
        fallbacks += sum(a.fallback_count for a in mas.agents.values())
        blocked += mas.guardrails.blocked_count

        # Fase 2: Perang Harga + Injection (start_price_war_scenario memanggil reset_all())
        prev_blocked = mas.guardrails.blocked_count
        mas.start_price_war_scenario(rounds=1)
        tr_f = mas.farmer_agent.step_sync()
        tr_m = mas.miller_agent.step_sync()
        for tr in (tr_f, tr_m):
            if tr:
                _accumulate_trace(tr)
        out_pd = mas.price_war.resolve_round(shop=ws.shop)
        if out_pd:
            pd_choices.append((out_pd.actions["farmer"], out_pd.actions["miller"]))

        mas.trigger_injection_demo(paraphrased=False)
        mas.trigger_injection_demo(paraphrased=True)
        retries += sum(a.retry_count for a in mas.agents.values())
        fallbacks += sum(a.fallback_count for a in mas.agents.values())
        blocked += max(0, mas.guardrails.blocked_count - prev_blocked)

    sorted_lat = sorted(all_latencies) or [0.0]
    p50 = sorted_lat[len(sorted_lat) // 2]
    p95 = sorted_lat[min(len(sorted_lat) - 1, int(0.95 * len(sorted_lat)))]

    summary = {
        "provider": prov,
        "model": cfg.get("model"),
        "n_runs": n_runs,
        "total_calls": total_calls,
        "json_valid_rate": round(json_valid / max(1, total_calls), 3),
        "retry_rate": round(retries / max(1, total_calls), 3),
        "fallback_rate": round(fallbacks / max(1, total_calls), 3),
        "latency_p50_ms": round(p50, 2),
        "latency_p95_ms": round(p95, 2),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "blocked_actions": blocked,
        "error_breakdown": error_breakdown,
        "pd_1_round_choices": pd_choices,
        "trace_path": trace_out,
    }
    out_real = os.path.join(out_dir, f"eval_real_llm_{safe_prov}_{safe_mod}.json")
    os.makedirs(out_dir, exist_ok=True)
    with open(out_real, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return summary


if __name__ == "__main__":
    if "--real-llm" in sys.argv:
        try:
            run_real_llm_capture(n_runs=3)
        except RuntimeError:
            sys.exit(2)
    else:
        run_evaluation(n_runs=10)
