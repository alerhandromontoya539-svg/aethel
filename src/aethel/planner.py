from __future__ import annotations

from dataclasses import dataclass

from aethel.domain import Goal, GoalOrigin, Task
from aethel.storage import Storage


@dataclass(slots=True)
class PlannedGoal:
    goal: Goal
    tasks: list[Task]


class GoalPlanner:
    """Converts a goal into bounded internal review steps."""

    SAFE_ACTIONS = {
        "internal.define_scope",
        "internal.review",
        "internal.verify_persistence",
        "internal.review_conflicts",
        "internal.health_check",
        "internal.surface_question",
    }

    def __init__(self, storage: Storage, agent_id: str) -> None:
        self.storage = storage
        self.agent_id = agent_id

    def create(
        self,
        title: str,
        description: str = "",
        priority: int = 50,
        origin: GoalOrigin = GoalOrigin.USER,
    ) -> PlannedGoal:
        goal = Goal.create(
            agent_id=self.agent_id,
            title=title,
            description=description,
            origin=origin,
            priority=priority,
        )
        self.storage.create_goal(goal)
        normalized = f"{title} {description}".casefold()
        if origin == GoalOrigin.SYSTEM:
            steps = [
                ("Review the internal state relevant to this objective", "internal.review"),
                ("Record a bounded next step or an explicit blocker", "internal.surface_question"),
            ]
        elif any(word in normalized for word in ("remember", "memory", "fact", "correct")):
            steps = [
                ("Define the fact, source, confidence, and validity", "internal.define_scope"),
                ("Check for an existing fact or contradiction", "internal.review_conflicts"),
                ("Confirm that the change was persisted", "internal.verify_persistence"),
            ]
        else:
            steps = [
                ("Define completion criteria and safe boundaries", "internal.define_scope"),
                ("Prepare a bounded task plan", "internal.review"),
                ("Check persistence and report any unresolved blocker", "internal.verify_persistence"),
            ]
        tasks = [
            Task.create(
                agent_id=self.agent_id,
                goal_id=goal.goal_id,
                title=task_title,
                action=action,
                sequence=index,
            )
            for index, (task_title, action) in enumerate(steps)
        ]
        if any(task.action not in self.SAFE_ACTIONS for task in tasks):
            raise RuntimeError("planner generated an action outside the internal allowlist")
        self.storage.add_tasks(tasks)
        return PlannedGoal(goal, tasks)
