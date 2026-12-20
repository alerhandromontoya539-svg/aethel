from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class AssertionKind(StrEnum):
    FACT = "fact"
    HYPOTHESIS = "hypothesis"
    INFERENCE = "inference"
    OPINION = "opinion"
    PREFERENCE = "preference"
    CORRECTION = "correction"
    OBSERVATION = "observation"


class GoalOrigin(StrEnum):
    USER = "user"
    SYSTEM = "system"


class GoalStatus(StrEnum):
    PROPOSED = "proposed"
    ACTIVE = "active"
    PAUSED = "paused"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class Identity:
    agent_id: str
    display_name: str
    constitution: str
    version: int = 1
    updated_at: str = field(default_factory=utc_now)


@dataclass(slots=True)
class Memory:
    memory_id: str
    agent_id: str
    subject: str
    predicate: str
    value: str
    assertion_kind: AssertionKind
    source: str
    confidence: float
    recorded_at: str
    valid_from: str
    valid_to: str | None = None
    status: str = "active"
    evidence: str = ""
    supersedes: str | None = None

    @classmethod
    def create(
        cls,
        agent_id: str,
        subject: str,
        predicate: str,
        value: str,
        assertion_kind: AssertionKind = AssertionKind.FACT,
        source: str = "user",
        confidence: float = 1.0,
        evidence: str = "",
        supersedes: str | None = None,
        at: str | None = None,
    ) -> Memory:
        now = at or utc_now()
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        if not subject.strip() or not predicate.strip() or not value.strip():
            raise ValueError("subject, predicate, and value are required")
        return cls(
            memory_id=str(uuid4()),
            agent_id=agent_id,
            subject=subject.strip(),
            predicate=predicate.strip(),
            value=value.strip(),
            assertion_kind=assertion_kind,
            source=source.strip(),
            confidence=confidence,
            recorded_at=now,
            valid_from=now,
            evidence=evidence.strip(),
            supersedes=supersedes,
        )


@dataclass(slots=True)
class Goal:
    goal_id: str
    agent_id: str
    title: str
    description: str
    origin: GoalOrigin
    priority: int
    status: GoalStatus
    created_at: str
    updated_at: str
    due_at: str | None = None
    blocked_reason: str = ""

    @classmethod
    def create(
        cls,
        agent_id: str,
        title: str,
        description: str = "",
        origin: GoalOrigin = GoalOrigin.USER,
        priority: int = 50,
        due_at: str | None = None,
    ) -> Goal:
        if not 0 <= priority <= 100:
            raise ValueError("priority must be between 0 and 100")
        now = utc_now()
        return cls(
            goal_id=str(uuid4()),
            agent_id=agent_id,
            title=title.strip(),
            description=description.strip(),
            origin=origin,
            priority=priority,
            # System goals are only created by the bounded internal motivation engine.
            status=GoalStatus.ACTIVE,
            created_at=now,
            updated_at=now,
            due_at=due_at,
        )


@dataclass(slots=True)
class Task:
    task_id: str
    goal_id: str
    agent_id: str
    title: str
    action: str
    status: TaskStatus
    sequence: int
    created_at: str
    updated_at: str
    result: str = ""
    attempts: int = 0
    idempotency_key: str = ""

    @classmethod
    def create(
        cls,
        agent_id: str,
        goal_id: str,
        title: str,
        action: str = "internal.review",
        sequence: int = 0,
    ) -> Task:
        now = utc_now()
        return cls(
            task_id=str(uuid4()),
            goal_id=goal_id,
            agent_id=agent_id,
            title=title.strip(),
            action=action,
            status=TaskStatus.PENDING,
            sequence=sequence,
            created_at=now,
            updated_at=now,
            idempotency_key=str(uuid4()),
        )


def jsonable(instance: Any) -> dict[str, Any]:
    result = asdict(instance)
    for key, value in tuple(result.items()):
        if isinstance(value, StrEnum):
            result[key] = value.value
    return result
