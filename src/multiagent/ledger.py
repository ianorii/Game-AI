"""
src/multiagent/ledger.py - TaskLedger & ResourceLock untuk Koordinasi Multi-Agent.

Mengatur:
  - Kepemilikan eksklusif (exclusive claim) atas task T1..T4.
  - Ketergantungan (dependency graph), mis. T4 Paket Festival bergantung T1, T2, T3.
  - Resource Lock sederhana (`loket_toko`, `sumber_air_sungai`) untuk demonstrasi konflik.
  - Timeout claim tanpa progres -> re-assign otomatis + pencatatan kegagalan MAS.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class LedgerTask:
    task_id: str
    title: str
    target_role: str
    skill: str
    dependencies: List[str] = field(default_factory=list)
    owner: Optional[str] = None
    status: str = "OPEN"  # OPEN, CLAIMED, IN_PROGRESS, DONE, FAILED, ESCALATED
    created_at_sim: float = 0.0
    claimed_at_sim: Optional[float] = None
    completed_at_sim: Optional[float] = None
    claim_timeout_sec: float = 45.0
    retry_count: int = 0
    max_retries: int = 2
    note: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "target_role": self.target_role,
            "skill": self.skill,
            "deps": list(self.dependencies),
            "owner": self.owner,
            "status": self.status,
            "note": self.note,
        }


@dataclass
class ResourceLock:
    resource_name: str
    holder: str
    acquired_at_sim: float
    ttl_sec: float = 8.0


class TaskLedger:
    """Buku besar koordinasi task, eligibility berbasis AgentCard, dan penguncian resource."""

    def __init__(self, agent_registry: Optional[Any] = None):
        self.agent_registry = agent_registry
        self.tasks: Dict[str, LedgerTask] = {}
        self.locks: Dict[str, ResourceLock] = {}
        self.coordination_failures: int = 0
        self.lock_conflicts: int = 0
        self.failure_logs: List[str] = []

    def clear(self):
        self.tasks.clear()
        self.locks.clear()
        self.coordination_failures = 0
        self.lock_conflicts = 0
        self.failure_logs.clear()

    def create_task(
        self,
        task_id: str,
        title: str,
        target_role: str,
        skill: str,
        dependencies: Optional[List[str]] = None,
        sim_time: float = 0.0,
        claim_timeout_sec: float = 45.0,
    ) -> Tuple[bool, str]:
        if task_id in self.tasks:
            return False, f"Task '{task_id}' sudah ada di ledger."
        self.tasks[task_id] = LedgerTask(
            task_id=task_id,
            title=title,
            target_role=target_role,
            skill=skill,
            dependencies=list(dependencies or []),
            created_at_sim=sim_time,
            claim_timeout_sec=claim_timeout_sec,
        )
        return True, f"Task {task_id} ({title}) dibuat untuk {target_role}."

    def are_dependencies_done(self, task: LedgerTask) -> Tuple[bool, List[str]]:
        missing = [
            dep for dep in task.dependencies
            if dep not in self.tasks or self.tasks[dep].status != "DONE"
        ]
        return (len(missing) == 0), missing

    def claim_task(
        self,
        task_id: str,
        owner: str,
        owner_role: Optional[str] = None,
        sim_time: float = 0.0,
    ) -> Tuple[bool, str]:
        task = self.tasks.get(task_id)
        if task is None:
            return False, f"Task '{task_id}' tidak ditemukan di ledger."
        if task.status == "DONE":
            return False, f"Task '{task_id}' sudah DONE."
        if task.owner and task.owner != owner and task.status in ("CLAIMED", "IN_PROGRESS"):
            self._log_failure(f"Konflik klaim {task_id}: sudah dimiliki {task.owner}")
            return False, f"Task '{task_id}' sudah diklaim secara eksklusif oleh {task.owner}."
        if owner_role and task.target_role and owner_role != task.target_role:
            return False, f"Task '{task_id}' spesialisasi '{task.target_role}', bukan '{owner_role}'."

        elig_ok, elig_msg = self._is_eligible_by_card(task, owner)
        if not elig_ok:
            return False, elig_msg

        deps_ok, missing = self.are_dependencies_done(task)
        if not deps_ok:
            return False, f"Dependency belum selesai untuk {task_id}: {missing}"

        task.owner = owner
        task.status = "CLAIMED"
        task.claimed_at_sim = sim_time
        return True, f"{owner} mengklaim {task_id}."

    def _is_eligible_by_card(self, task: LedgerTask, owner: str) -> Tuple[bool, str]:
        if self.agent_registry is None or not task.skill:
            return True, ""
        card = self.agent_registry.get(owner)
        if card is None:
            return False, f"Agen '{owner}' tidak terdaftar di AgentRegistry."
        if task.skill not in card.skills:
            return False, f"AgentCard '{owner}' tidak memiliki skill '{task.skill}'."
        return True, ""

    def assign_task(self, task_id: str, owner: str, sim_time: float = 0.0) -> Tuple[bool, str]:
        task = self.tasks.get(task_id)
        if task is None:
            return False, f"Task '{task_id}' tidak ada."
        elig_ok, elig_msg = self._is_eligible_by_card(task, owner)
        if not elig_ok:
            return False, elig_msg
        task.owner = owner
        if task.status == "OPEN":
            task.status = "CLAIMED"
            task.claimed_at_sim = sim_time
        return True, f"Task {task_id} ditugaskan ke {owner}."

    def mark_in_progress(self, task_id: str, owner: str) -> Tuple[bool, str]:
        task = self.tasks.get(task_id)
        if task is None:
            return False, f"Task '{task_id}' tidak ada."
        if task.owner not in (None, owner):
            return False, f"Task '{task_id}' milik {task.owner}."
        task.owner = owner
        task.status = "IN_PROGRESS"
        return True, f"Task {task_id} sedang dikerjakan {owner}."

    def complete_by_skill(self, owner: str, skill: str, sim_time: float = 0.0) -> Optional[LedgerTask]:
        """Menandai task milik `owner` yang cocok dengan `skill` HTN sebagai DONE (dipanggil harness/HTN)."""
        for task in self.tasks.values():
            if task.skill == skill and task.owner == owner and task.status in ("CLAIMED", "IN_PROGRESS", "OPEN"):
                task.status = "DONE"
                task.completed_at_sim = sim_time
                task.note = f"Verified HTN '{skill}' @ {sim_time:.1f}s"
                return task
        return None

    def try_auto_complete_dependent_tasks(self, sim_time: float = 0.0) -> List[LedgerTask]:
        """Menyelesaikan task orchestrator tanpa skill HTN (mis. T4 Paket Festival) bila seluruh dep DONE."""
        completed: List[LedgerTask] = []
        for task in self.tasks.values():
            if task.skill == "" and task.status != "DONE" and task.dependencies:
                deps_ok, _ = self.are_dependencies_done(task)
                if deps_ok:
                    task.status = "DONE"
                    task.completed_at_sim = sim_time
                    task.note = f"Seluruh dependency selesai @ {sim_time:.1f}s"
                    completed.append(task)
        return completed

    def acquire_lock(self, resource_name: str, holder: str, sim_time: float, ttl_sec: float = 8.0) -> Tuple[bool, str]:
        existing = self.locks.get(resource_name)
        if existing is not None:
            if (sim_time - existing.acquired_at_sim) >= existing.ttl_sec:
                del self.locks[resource_name]
            elif existing.holder != holder:
                self.lock_conflicts += 1
                self._log_failure(f"Resource lock '{resource_name}' bentrok: dipakai {existing.holder}, diminta {holder}")
                return False, f"Resource '{resource_name}' sedang dikunci oleh {existing.holder}."
            else:
                existing.acquired_at_sim = sim_time
                return True, f"Lock '{resource_name}' diperbarui oleh {holder}."
        self.locks[resource_name] = ResourceLock(resource_name, holder, sim_time, ttl_sec=ttl_sec)
        return True, f"Lock '{resource_name}' diambil oleh {holder}."

    def release_lock(self, resource_name: str, holder: str):
        existing = self.locks.get(resource_name)
        if existing is not None and existing.holder == holder:
            del self.locks[resource_name]

    def release_all_for(self, holder: str):
        for rname in [k for k, v in self.locks.items() if v.holder == holder]:
            del self.locks[rname]

    def check_timeouts(self, sim_time: float) -> List[str]:
        """Melepas claim & lock macet; bila melewati batas retry -> tandai ESCALATED (gagal MAS)."""
        events: List[str] = []
        for task in self.tasks.values():
            if task.status in ("CLAIMED", "IN_PROGRESS") and task.claimed_at_sim is not None:
                if (sim_time - task.claimed_at_sim) >= task.claim_timeout_sec:
                    old_owner = task.owner
                    task.retry_count += 1
                    task.owner = None
                    task.claimed_at_sim = None
                    if task.retry_count > task.max_retries:
                        task.status = "ESCALATED"
                        task.note = f"Eskalasi pasca {task.retry_count}x timeout ({old_owner})"
                        msg = f"Task {task.task_id} ESCALATED ke Penjaga Toko (worker gagal berulang)."
                    else:
                        task.status = "OPEN"
                        task.note = f"Timeout #{task.retry_count} dari {old_owner} -> OPEN"
                        msg = f"Task {task.task_id} timeout dari {old_owner}; di-reset menjadi OPEN."
                    self._log_failure(msg)
                    events.append(msg)

        expired_locks = [
            name for name, lk in self.locks.items()
            if (sim_time - lk.acquired_at_sim) >= lk.ttl_sec
        ]
        for name in expired_locks:
            del self.locks[name]
        return events

    def _log_failure(self, msg: str):
        self.coordination_failures += 1
        self.failure_logs.append(msg)
        if len(self.failure_logs) > 20:
            self.failure_logs.pop(0)

    def all_done(self) -> bool:
        return bool(self.tasks) and all(t.status == "DONE" for t in self.tasks.values())

    def snapshot(self) -> Dict[str, object]:
        return {
            "tasks": [t.to_dict() for t in self.tasks.values()],
            "locks": {k: v.holder for k, v in self.locks.items()},
            "failures": self.coordination_failures,
        }

