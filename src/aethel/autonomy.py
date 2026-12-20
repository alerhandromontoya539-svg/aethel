from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path

from aethel.domain import GoalOrigin, TaskStatus, utc_now
from aethel.curiosity import CuriosityLedger
from aethel.evolution import EvolutionEngine
from aethel.initiative import InitiativeEngine
from aethel.planner import GoalPlanner
from aethel.storage import Storage


@dataclass(slots=True)
class StepResult:
    task_id: str
    goal_id: str
    status: str
    detail: str


class MotivationEngine:
    """Generates only bounded, local review goals from explicit system signals."""

    def __init__(self, storage: Storage, planner: GoalPlanner, agent_id: str) -> None:
        self.storage = storage
        self.planner = planner
        self.agent_id = agent_id

    def propose_if_needed(self) -> str | None:
        conflicts = [
            item
            for item in self.storage.list_memories(self.agent_id, 500)
            if item["status"] == "conflicted" and item["valid_to"] is None
        ]
        if not conflicts:
            return None
        conflict_ids = sorted(item["memory_id"] for item in conflicts)
        fingerprint = hashlib.sha256("|".join(conflict_ids).encode("utf-8")).hexdigest()[:12]
        title = f"Review memory contradictions {fingerprint}"
        for goal in self.storage.list_goals(self.agent_id, 500):
            if goal["title"] == title:
                return None
        planned = self.planner.create(
            title=title,
            description=f"{len(conflicts)} contradictory fact record(s) need review.",
            priority=30,
            origin=GoalOrigin.SYSTEM,
        )
        self.storage.append_event(
            self.agent_id,
            "motivation.goal_generated",
            {"goal_id": planned.goal.goal_id, "signal": "unresolved_memory_conflict"},
        )
        return planned.goal.goal_id


class AutonomyEngine:
    """Persistent, allowlisted task runner. It never executes shell or model-generated code."""

    ACTIONS = frozenset(
        {
            "internal.define_scope",
            "internal.review",
            "internal.verify_persistence",
            "internal.review_conflicts",
            "internal.health_check",
            "internal.surface_question",
        }
    )

    def __init__(
        self,
        storage: Storage,
        planner: GoalPlanner,
        agent_id: str,
        poll_seconds: float = 10.0,
        evolution: EvolutionEngine | None = None,
        initiatives: InitiativeEngine | None = None,
    ) -> None:
        self.storage = storage
        self.planner = planner
        self.agent_id = agent_id
        self.poll_seconds = max(1.0, poll_seconds)
        self.motivation = MotivationEngine(storage, planner, agent_id)
        self.evolution = evolution or EvolutionEngine(
            storage,
            agent_id,
            project_root=Path(__file__).resolve().parents[2],
            data_dir=storage.path.parent,
            planner=planner,
        )
        self.curiosity = CuriosityLedger(storage, agent_id)
        self.initiatives = initiatives or InitiativeEngine(
            storage,
            agent_id,
            planner,
            self.curiosity,
            self.evolution,
        )
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.recover_interrupted_tasks()

    def recover_interrupted_tasks(self) -> int:
        recovered = 0
        for task in self.storage.list_tasks(self.agent_id):
            if task["status"] == TaskStatus.RUNNING.value:
                self.storage.update_task(
                    task["task_id"],
                    TaskStatus.PENDING,
                    "Requeued after process restart; action is idempotent internal review.",
                )
                recovered += 1
        if recovered:
            self.storage.append_event(
                self.agent_id, "autonomy.recovered", {"requeued_tasks": recovered}
            )
        return recovered

    def run_once(self) -> StepResult | None:
        try:
            self.evolution.tick()
        except Exception as exc:
            self.storage.append_event(
                self.agent_id,
                "evolution.tick_failed",
                {"error_type": type(exc).__name__},
            )
        try:
            self.initiatives.tick()
        except Exception as exc:
            self.storage.append_event(
                self.agent_id,
                "initiative.tick_failed",
                {"error_type": type(exc).__name__},
            )
        self.motivation.propose_if_needed()
        task = self.storage.claim_next_task(self.agent_id)
        if task is None:
            return None
        if task["action"] not in self.ACTIONS:
            self.storage.update_task(
                task["task_id"],
                TaskStatus.BLOCKED,
                "Blocked: action is outside the internal allowlist.",
            )
            return StepResult(task["task_id"], task["goal_id"], "blocked", "unsafe action")

        try:
            detail = self._execute_internal(task["action"], task["title"], task["goal_id"])
        except Exception as exc:
            message = f"{type(exc).__name__}: internal task failed"
            self.storage.update_task(task["task_id"], TaskStatus.BLOCKED, message)
            return StepResult(task["task_id"], task["goal_id"], "blocked", message)
        self.storage.update_task(task["task_id"], TaskStatus.COMPLETED, detail)
        self.storage.save_checkpoint(
            self.agent_id,
            f"goal:{task['goal_id']}",
            {
                "last_task_id": task["task_id"],
                "task_status": TaskStatus.COMPLETED.value,
                "saved_at": utc_now(),
            },
        )
        return StepResult(task["task_id"], task["goal_id"], "completed", detail)

    def run_available(self, limit: int = 10) -> list[StepResult]:
        results: list[StepResult] = []
        if limit <= 0:
            return results
        for _ in range(min(limit, 100)):
            result = self.run_once()
            if result is None:
                break
            results.append(result)
        return results

    def _execute_internal(self, action: str, title: str, goal_id: str) -> str:
        if action == "internal.define_scope":
            return f"Completion criteria recorded for: {title}. No external action was taken."
        if action == "internal.review":
            return f"Internal plan reviewed for goal {goal_id}. No external action was taken."
        if action == "internal.verify_persistence":
            if self.storage.get_goal(goal_id) is None:
                raise RuntimeError("goal record is missing")
            return "Goal and task records are present in the persistent database."
        if action == "internal.review_conflicts":
            conflicts = [
                item
                for item in self.storage.list_memories(self.agent_id, 500)
                if item["status"] == "conflicted" and item["valid_to"] is None
            ]
            return f"Found {len(conflicts)} unresolved contradiction record(s); none were discarded."
        if action == "internal.health_check":
            identity = self.storage.get_identity(self.agent_id)
            if identity is None:
                raise RuntimeError("identity record is missing")
            return "Identity and persistent storage are available."
        if action == "internal.surface_question":
            return "Aethel recorded the next review step; no external action was taken."
        raise RuntimeError("action is not permitted")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="aethel-autonomy",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:
                self.storage.append_event(
                    self.agent_id,
                    "autonomy.loop_error",
                    {"message": "An internal autonomy step failed; see local diagnostic logs."},
                )
            self._stop.wait(self.poll_seconds)
