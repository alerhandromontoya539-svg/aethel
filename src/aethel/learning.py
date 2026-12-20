from __future__ import annotations

from dataclasses import dataclass

from aethel.domain import AssertionKind, Memory
from aethel.storage import Storage


@dataclass(slots=True)
class LearningRecord:
    event_id: str
    memory_id: str
    kind: str
    description: str


class LearningManager:
    """Stores explicit feedback and observed outcomes; does not silently train weights."""

    def __init__(self, storage: Storage, agent_id: str) -> None:
        self.storage = storage
        self.agent_id = agent_id

    def record_explicit_preference(self, subject: str, preference: str, source: str = "user") -> LearningRecord:
        memory = Memory.create(
            self.agent_id,
            subject,
            "prefers",
            preference,
            assertion_kind=AssertionKind.PREFERENCE,
            source=source,
            confidence=1.0,
            evidence="Explicit preference; no inference from behavior.",
        )
        self.storage.add_memory(memory)
        event_id = self.storage.append_event(
            self.agent_id,
            "learning.explicit_preference_recorded",
            {"memory_id": memory.memory_id, "subject": subject.strip()},
        )
        return LearningRecord(event_id, memory.memory_id, "explicit_preference", preference)

    def record_outcome(self, task_id: str, outcome: str, accepted: bool, source: str = "system") -> LearningRecord:
        if not task_id.strip() or not outcome.strip():
            raise ValueError("task_id and outcome are required")
        event_id = self.storage.append_event(
            self.agent_id,
            "learning.outcome_recorded",
            {"task_id": task_id, "outcome": outcome[:2000], "accepted": bool(accepted), "source": source[:100]},
        )
        return LearningRecord(event_id, "", "outcome", outcome[:2000])

    def recent_experiences(self, limit: int = 20) -> list[dict]:
        return [
            event for event in self.storage.list_events(self.agent_id, 1000)
            if event["event_type"].startswith("learning.")
        ][: min(max(limit, 1), 100)]
