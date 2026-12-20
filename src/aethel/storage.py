from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from aethel.domain import (
    AssertionKind,
    Goal,
    GoalStatus,
    Identity,
    Memory,
    Task,
    TaskStatus,
    utc_now,
)

SCHEMA_VERSION = 1


class ClosingConnection(sqlite3.Connection):
    """Make `with connection:` also release the Windows file handle."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class Storage:
    """SQLite persistence for identity, memory, tasks, events, and recovery."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._init_lock = threading.Lock()
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(
            self.path,
            timeout=10,
            isolation_level=None,
            factory=ClosingConnection,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _transaction(self, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._init_lock:
            connection = self._connect()
            try:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS schema_version (
                        version INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS identity_versions (
                        agent_id TEXT NOT NULL,
                        version INTEGER NOT NULL,
                        display_name TEXT NOT NULL,
                        constitution TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (agent_id, version)
                    );
                    CREATE TABLE IF NOT EXISTS memories (
                        memory_id TEXT PRIMARY KEY,
                        agent_id TEXT NOT NULL,
                        subject TEXT NOT NULL,
                        predicate TEXT NOT NULL,
                        value TEXT NOT NULL,
                        assertion_kind TEXT NOT NULL,
                        source TEXT NOT NULL,
                        confidence REAL NOT NULL,
                        recorded_at TEXT NOT NULL,
                        valid_from TEXT NOT NULL,
                        valid_to TEXT,
                        status TEXT NOT NULL,
                        evidence TEXT NOT NULL,
                        supersedes TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_memories_scope
                        ON memories(agent_id, status, assertion_kind);
                    CREATE INDEX IF NOT EXISTS idx_memories_subject
                        ON memories(agent_id, subject, predicate, valid_to);
                    CREATE TABLE IF NOT EXISTS memory_relations (
                        source_id TEXT NOT NULL,
                        target_id TEXT NOT NULL,
                        relation TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        PRIMARY KEY(source_id, target_id, relation),
                        FOREIGN KEY(source_id) REFERENCES memories(memory_id),
                        FOREIGN KEY(target_id) REFERENCES memories(memory_id)
                    );
                    CREATE TABLE IF NOT EXISTS goals (
                        goal_id TEXT PRIMARY KEY,
                        agent_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        description TEXT NOT NULL,
                        origin TEXT NOT NULL,
                        priority INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        due_at TEXT,
                        blocked_reason TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_goals_queue
                        ON goals(agent_id, status, priority DESC, created_at);
                    CREATE TABLE IF NOT EXISTS tasks (
                        task_id TEXT PRIMARY KEY,
                        goal_id TEXT NOT NULL,
                        agent_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        action TEXT NOT NULL,
                        status TEXT NOT NULL,
                        sequence INTEGER NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        result TEXT NOT NULL,
                        attempts INTEGER NOT NULL,
                        idempotency_key TEXT NOT NULL UNIQUE,
                        FOREIGN KEY(goal_id) REFERENCES goals(goal_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_tasks_queue
                        ON tasks(agent_id, status, sequence, created_at);
                    CREATE TABLE IF NOT EXISTS events (
                        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id TEXT NOT NULL UNIQUE,
                        agent_id TEXT NOT NULL,
                        occurred_at TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        payload_json TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_events_agent_type_sequence
                        ON events(agent_id, event_type, sequence DESC);
                    CREATE TABLE IF NOT EXISTS checkpoints (
                        checkpoint_id TEXT PRIMARY KEY,
                        agent_id TEXT NOT NULL,
                        thread_id TEXT NOT NULL,
                        version INTEGER NOT NULL,
                        state_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_checkpoint_thread
                        ON checkpoints(agent_id, thread_id, version DESC);
                    CREATE TABLE IF NOT EXISTS internal_state (
                        agent_id TEXT PRIMARY KEY,
                        state_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS auth_tokens (
                        token_id TEXT PRIMARY KEY,
                        token_hash TEXT NOT NULL UNIQUE,
                        label TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        revoked_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS improvement_proposals (
                        proposal_id TEXT PRIMARY KEY,
                        agent_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        rationale TEXT NOT NULL,
                        patch_text TEXT NOT NULL,
                        status TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        reviewed_at TEXT,
                        review_note TEXT NOT NULL
                    );
                    """
                )
                versions = connection.execute("SELECT version FROM schema_version").fetchall()
                if not versions:
                    connection.execute(
                        "INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,)
                    )
                elif max(row["version"] for row in versions) > SCHEMA_VERSION:
                    raise RuntimeError("database schema is newer than this Aethel version")
            finally:
                connection.close()

    def ensure_identity(self, agent_id: str = "aethel-primary") -> Identity:
        with self._transaction(immediate=True) as connection:
            row = connection.execute(
                """SELECT * FROM identity_versions WHERE agent_id = ?
                   ORDER BY version DESC LIMIT 1""",
                (agent_id,),
            ).fetchone()
            if row is None:
                now = utc_now()
                constitution = (
                    "Be truthful about uncertainty. Protect user agency. "
                    "Prefer reversible, local actions. Never treat a model as identity."
                )
                connection.execute(
                    """INSERT INTO identity_versions
                       (agent_id, version, display_name, constitution, updated_at)
                       VALUES (?, 1, ?, ?, ?)""",
                    (agent_id, "Aethel", constitution, now),
                )
                return Identity(agent_id, "Aethel", constitution, 1, now)
            return Identity(
                agent_id=row["agent_id"],
                display_name=row["display_name"],
                constitution=row["constitution"],
                version=row["version"],
                updated_at=row["updated_at"],
            )

    def get_identity(self, agent_id: str) -> Identity | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT * FROM identity_versions WHERE agent_id = ?
                   ORDER BY version DESC LIMIT 1""",
                (agent_id,),
            ).fetchone()
        if row is None:
            return None
        return Identity(**dict(row))

    def update_identity(self, agent_id: str, display_name: str, constitution: str) -> Identity:
        with self._transaction(immediate=True) as connection:
            row = connection.execute(
                "SELECT MAX(version) AS version FROM identity_versions WHERE agent_id = ?",
                (agent_id,),
            ).fetchone()
            version = (row["version"] or 0) + 1
            now = utc_now()
            connection.execute(
                """INSERT INTO identity_versions
                   (agent_id, version, display_name, constitution, updated_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (agent_id, version, display_name.strip(), constitution.strip(), now),
            )
        return Identity(agent_id, display_name.strip(), constitution.strip(), version, now)

    def add_memory(self, memory: Memory) -> Memory:
        if not memory.subject.strip() or not memory.predicate.strip() or not memory.value.strip():
            raise ValueError("memory subject, predicate, and value are required")
        if not 0.0 <= memory.confidence <= 1.0:
            raise ValueError("memory confidence must be between 0 and 1")
        relations: list[tuple[str, str, str]] = []
        with self._transaction(immediate=True) as connection:
            if memory.supersedes:
                old = connection.execute(
                    "SELECT memory_id FROM memories WHERE memory_id = ? AND agent_id = ?",
                    (memory.supersedes, memory.agent_id),
                ).fetchone()
                if old is None:
                    raise ValueError("the memory being superseded does not exist for this agent")
                connection.execute(
                    """UPDATE memories SET valid_to = ?, status = 'superseded'
                       WHERE memory_id = ? AND agent_id = ? AND valid_to IS NULL""",
                    (memory.recorded_at, memory.supersedes, memory.agent_id),
                )
                relations.append((memory.supersedes, "supersedes", memory.recorded_at))
            elif memory.assertion_kind == AssertionKind.CORRECTION:
                previous = connection.execute(
                    """SELECT memory_id FROM memories
                       WHERE agent_id = ? AND subject = ? AND predicate = ?
                         AND assertion_kind IN (
                             'fact', 'correction', 'preference', 'hypothesis',
                             'inference', 'opinion', 'observation'
                         )
                         AND valid_to IS NULL AND status IN ('active', 'conflicted')""",
                    (memory.agent_id, memory.subject, memory.predicate),
                ).fetchall()
                for old in previous:
                    connection.execute(
                        """UPDATE memories SET valid_to = ?, status = 'superseded'
                           WHERE memory_id = ?""",
                        (memory.recorded_at, old["memory_id"]),
                    )
                    relations.append((old["memory_id"], "supersedes", memory.recorded_at))
            elif memory.assertion_kind == AssertionKind.FACT:
                previous = connection.execute(
                    """SELECT memory_id, value FROM memories
                       WHERE agent_id = ? AND subject = ? AND predicate = ?
                         AND assertion_kind = 'fact' AND valid_to IS NULL
                         AND status IN ('active', 'conflicted')""",
                    (memory.agent_id, memory.subject, memory.predicate),
                ).fetchall()
                for old in previous:
                    if old["value"] != memory.value:
                        connection.execute(
                            "UPDATE memories SET status = 'conflicted' WHERE memory_id = ?",
                            (old["memory_id"],),
                        )
                        relations.append((old["memory_id"], "conflicts", memory.recorded_at))
                        memory.status = "conflicted"

            connection.execute(
                """INSERT INTO memories
                   (memory_id, agent_id, subject, predicate, value, assertion_kind,
                    source, confidence, recorded_at, valid_from, valid_to, status,
                    evidence, supersedes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    memory.memory_id,
                    memory.agent_id,
                    memory.subject,
                    memory.predicate,
                    memory.value,
                    memory.assertion_kind.value,
                    memory.source,
                    memory.confidence,
                    memory.recorded_at,
                    memory.valid_from,
                    memory.valid_to,
                    memory.status,
                    memory.evidence,
                    memory.supersedes,
                ),
            )
            # Both relation endpoints must exist before SQLite checks the foreign keys.
            for old_id, relation, created_at in relations:
                connection.execute(
                    """INSERT OR IGNORE INTO memory_relations
                       (source_id, target_id, relation, created_at)
                       VALUES (?, ?, ?, ?)""",
                    (memory.memory_id, old_id, relation, created_at),
                )
        return memory

    def search_memories(self, agent_id: str, query: str, limit: int = 10) -> list[dict[str, Any]]:
        tokens = {part.casefold().strip(".,!?;:()[]{}\"'") for part in query.split()}
        tokens.discard("")
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT * FROM memories WHERE agent_id = ?
                   AND valid_to IS NULL
                   ORDER BY recorded_at DESC LIMIT 500""",
                (agent_id,),
            ).fetchall()
        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            item = dict(row)
            terms = {
                term.casefold().strip(".,!?;:()[]{}\"'")
                for term in (
                    f"{item['subject']} {item['predicate']} {item['value']} {item['evidence']}"
                ).split()
            }
            overlap = len(tokens & terms)
            exact = 1.0 if query.casefold() in item["value"].casefold() else 0.0
            kind_weight = {
                "fact": 1.0,
                "correction": 1.0,
                "preference": 0.85,
                "observation": 0.75,
                "inference": 0.65,
                "hypothesis": 0.55,
                "opinion": 0.5,
            }.get(item["assertion_kind"], 0.5)
            score = (overlap + exact) * kind_weight * float(item["confidence"])
            if item["status"] == "conflicted":
                score += 0.01
            if score > 0:
                item["score"] = round(score, 4)
                scored.append((score, item))
        scored.sort(key=lambda pair: (pair[0], pair[1]["recorded_at"]), reverse=True)
        return [item for _, item in scored[: max(1, min(limit, 50))]]

    def list_memories(self, agent_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT * FROM memories WHERE agent_id = ?
                   ORDER BY recorded_at DESC LIMIT ?""",
                (agent_id, max(1, min(limit, 500))),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_goal(self, goal: Goal) -> Goal:
        with self._transaction(immediate=True) as connection:
            connection.execute(
                """INSERT INTO goals
                   (goal_id, agent_id, title, description, origin, priority, status,
                    created_at, updated_at, due_at, blocked_reason)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    goal.goal_id,
                    goal.agent_id,
                    goal.title,
                    goal.description,
                    goal.origin.value,
                    goal.priority,
                    goal.status.value,
                    goal.created_at,
                    goal.updated_at,
                    goal.due_at,
                    goal.blocked_reason,
                ),
            )
            self._event(
                connection,
                goal.agent_id,
                "goal.created",
                {"goal_id": goal.goal_id, "origin": goal.origin.value},
                goal.created_at,
            )
        return goal

    def add_tasks(self, tasks: list[Task]) -> None:
        with self._transaction(immediate=True) as connection:
            for task in tasks:
                connection.execute(
                    """INSERT INTO tasks
                       (task_id, goal_id, agent_id, title, action, status, sequence,
                        created_at, updated_at, result, attempts, idempotency_key)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        task.task_id,
                        task.goal_id,
                        task.agent_id,
                        task.title,
                        task.action,
                        task.status.value,
                        task.sequence,
                        task.created_at,
                        task.updated_at,
                        task.result,
                        task.attempts,
                        task.idempotency_key,
                    ),
                )
                self._event(
                    connection,
                    task.agent_id,
                    "task.created",
                    {"task_id": task.task_id, "goal_id": task.goal_id, "action": task.action},
                    task.created_at,
                )

    def get_goal(self, goal_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM goals WHERE goal_id = ?", (goal_id,)).fetchone()
        return dict(row) if row else None

    def list_goals(self, agent_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT * FROM goals WHERE agent_id = ?
                   ORDER BY CASE status
                     WHEN 'active' THEN 0 WHEN 'blocked' THEN 1 WHEN 'paused' THEN 2
                     WHEN 'proposed' THEN 3 ELSE 4 END,
                     priority DESC, created_at LIMIT ?""",
                (agent_id, max(1, min(limit, 500))),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_tasks(self, agent_id: str, goal_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as connection:
            if goal_id:
                rows = connection.execute(
                    """SELECT * FROM tasks WHERE agent_id = ? AND goal_id = ?
                       ORDER BY sequence, created_at""",
                    (agent_id, goal_id),
                ).fetchall()
            else:
                rows = connection.execute(
                    """SELECT * FROM tasks WHERE agent_id = ?
                       ORDER BY updated_at DESC""",
                    (agent_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    def next_task(self, agent_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT t.* FROM tasks t JOIN goals g ON g.goal_id = t.goal_id
                   WHERE t.agent_id = ? AND t.status IN ('pending', 'running')
                     AND g.status = 'active'
                   ORDER BY g.priority DESC, t.sequence, t.created_at LIMIT 1""",
                (agent_id,),
            ).fetchone()
        return dict(row) if row else None

    def claim_next_task(self, agent_id: str) -> dict[str, Any] | None:
        """Atomically claim one pending task so two runner calls cannot execute it twice."""
        with self._transaction(immediate=True) as connection:
            row = connection.execute(
                """SELECT t.* FROM tasks t JOIN goals g ON g.goal_id = t.goal_id
                   WHERE t.agent_id = ? AND t.status = 'pending' AND g.status = 'active'
                   ORDER BY g.priority DESC, t.sequence, t.created_at LIMIT 1""",
                (agent_id,),
            ).fetchone()
            if row is None:
                return None
            now = utc_now()
            connection.execute(
                "UPDATE tasks SET status = 'running', attempts = attempts + 1, updated_at = ? WHERE task_id = ?",
                (now, row["task_id"]),
            )
            self._event(
                connection, agent_id, "task.state_changed",
                {"task_id": row["task_id"], "from": row["status"], "to": "running"}, now,
            )
            return {**dict(row), "status": "running", "attempts": row["attempts"] + 1}

    def update_task(
        self,
        task_id: str,
        status: TaskStatus,
        result: str = "",
        increment_attempt: bool = False,
    ) -> None:
        now = utc_now()
        with self._transaction(immediate=True) as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise KeyError(task_id)
            attempts = row["attempts"] + int(increment_attempt)
            connection.execute(
                """UPDATE tasks SET status = ?, result = ?, updated_at = ?, attempts = ?
                   WHERE task_id = ?""",
                (status.value, result, now, attempts, task_id),
            )
            self._event(
                connection,
                row["agent_id"],
                "task.state_changed",
                {"task_id": task_id, "from": row["status"], "to": status.value},
                now,
            )
            if status == TaskStatus.BLOCKED:
                connection.execute(
                    """UPDATE goals SET status = 'blocked', blocked_reason = ?, updated_at = ?
                       WHERE goal_id = ?""",
                    (result[:1000], now, row["goal_id"]),
                )
            elif status == TaskStatus.COMPLETED:
                remaining = connection.execute(
                    """SELECT COUNT(*) AS n FROM tasks
                       WHERE goal_id = ? AND status NOT IN ('completed', 'cancelled')""",
                    (row["goal_id"],),
                ).fetchone()["n"]
                if remaining == 0:
                    connection.execute(
                        """UPDATE goals SET status = 'completed', updated_at = ?
                           WHERE goal_id = ?""",
                        (now, row["goal_id"]),
                    )

    def set_goal_status(
        self, goal_id: str, status: GoalStatus, blocked_reason: str = ""
    ) -> None:
        with self._transaction(immediate=True) as connection:
            row = connection.execute(
                "SELECT agent_id FROM goals WHERE goal_id = ?", (goal_id,)
            ).fetchone()
            if row is None:
                raise KeyError(goal_id)
            connection.execute(
                """UPDATE goals SET status = ?, blocked_reason = ?, updated_at = ?
                   WHERE goal_id = ?""",
                (status.value, blocked_reason, utc_now(), goal_id),
            )
            self._event(
                connection,
                row["agent_id"],
                "goal.state_changed",
                {"goal_id": goal_id, "status": status.value},
            )

    def save_checkpoint(self, agent_id: str, thread_id: str, state: dict[str, Any]) -> int:
        with self._transaction(immediate=True) as connection:
            row = connection.execute(
                """SELECT MAX(version) AS version FROM checkpoints
                   WHERE agent_id = ? AND thread_id = ?""",
                (agent_id, thread_id),
            ).fetchone()
            version = (row["version"] or 0) + 1
            connection.execute(
                """INSERT INTO checkpoints
                   (checkpoint_id, agent_id, thread_id, version, state_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    str(uuid4()),
                    agent_id,
                    thread_id,
                    version,
                    json.dumps(state, ensure_ascii=False, sort_keys=True),
                    utc_now(),
                ),
            )
            return version

    def load_checkpoint(self, agent_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT state_json FROM checkpoints
                   WHERE agent_id = ? AND thread_id = ?
                   ORDER BY version DESC LIMIT 1""",
                (agent_id, thread_id),
            ).fetchone()
        return json.loads(row["state_json"]) if row else None

    def set_internal_state(self, agent_id: str, state: dict[str, Any]) -> None:
        now = utc_now()
        with self._transaction(immediate=True) as connection:
            connection.execute(
                """INSERT INTO internal_state(agent_id, state_json, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(agent_id) DO UPDATE SET
                   state_json = excluded.state_json, updated_at = excluded.updated_at""",
                (agent_id, json.dumps(state, ensure_ascii=False, sort_keys=True), now),
            )
            self._event(connection, agent_id, "state.updated", state, now)

    def get_internal_state(self, agent_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT state_json FROM internal_state WHERE agent_id = ?", (agent_id,)
            ).fetchone()
        return json.loads(row["state_json"]) if row else {}

    def create_auth_token(self, label: str) -> str:
        raw = secrets.token_urlsafe(32)
        token_id = str(uuid4())
        token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        with self._transaction(immediate=True) as connection:
            connection.execute(
                """INSERT INTO auth_tokens(token_id, token_hash, label, created_at)
                   VALUES (?, ?, ?, ?)""",
                (token_id, token_hash, label.strip()[:100], utc_now()),
            )
        return raw

    def verify_auth_token(self, raw: str) -> bool:
        if not raw or len(raw) > 512:
            return False
        token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        with self._connect() as connection:
            row = connection.execute(
                """SELECT token_id FROM auth_tokens
                   WHERE token_hash = ? AND revoked_at IS NULL""",
                (token_hash,),
            ).fetchone()
        return row is not None

    def revoke_auth_token(self, raw_token: str) -> None:
        """Revoke a raw token by hashing it; token IDs are never exposed to callers."""
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with self._transaction(immediate=True) as connection:
            connection.execute(
                "UPDATE auth_tokens SET revoked_at = ? WHERE token_hash = ?",
                (utc_now(), token_hash),
            )

    def resume_goal(self, goal_id: str) -> None:
        """Explicitly resume a blocked goal and requeue its blocked tasks."""
        now = utc_now()
        with self._transaction(immediate=True) as connection:
            row = connection.execute(
                "SELECT agent_id, status FROM goals WHERE goal_id = ?", (goal_id,)
            ).fetchone()
            if row is None:
                raise KeyError(goal_id)
            if row["status"] in {"completed", "cancelled"}:
                raise ValueError("completed or cancelled goals cannot be resumed")
            connection.execute(
                "UPDATE goals SET status = 'active', blocked_reason = '', updated_at = ? WHERE goal_id = ?",
                (now, goal_id),
            )
            connection.execute(
                "UPDATE tasks SET status = 'pending', updated_at = ? WHERE goal_id = ? AND status = 'blocked'",
                (now, goal_id),
            )
            self._event(connection, row["agent_id"], "goal.resumed", {"goal_id": goal_id}, now)

    def propose_improvement(self, agent_id: str, title: str, rationale: str, patch: str) -> str:
        proposal_id = str(uuid4())
        with self._transaction(immediate=True) as connection:
            connection.execute(
                """INSERT INTO improvement_proposals
                   (proposal_id, agent_id, title, rationale, patch_text, status, created_at,
                    reviewed_at, review_note)
                   VALUES (?, ?, ?, ?, ?, 'proposed', ?, NULL, '')""",
                (proposal_id, agent_id, title.strip(), rationale.strip(), patch, utc_now()),
            )
            self._event(
                connection,
                agent_id,
                "improvement.proposed",
                {"proposal_id": proposal_id, "title": title.strip()},
            )
        return proposal_id

    def list_improvement_proposals(self, agent_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT proposal_id, title, rationale, status, created_at, reviewed_at,
                          review_note
                   FROM improvement_proposals WHERE agent_id = ?
                   ORDER BY created_at DESC""",
                (agent_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_improvement_proposal(self, agent_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT proposal_id, agent_id, title, rationale, patch_text, status,
                          created_at, reviewed_at, review_note
                   FROM improvement_proposals WHERE agent_id = ? AND proposal_id = ?""",
                (agent_id, proposal_id),
            ).fetchone()
        return dict(row) if row else None

    def update_improvement_patch(self, agent_id: str, proposal_id: str, patch_text: str) -> None:
        if len(patch_text.encode("utf-8")) > 100_000:
            raise ValueError("proposal patch exceeds the 100 KiB limit")
        with self._transaction(immediate=True) as connection:
            row = connection.execute(
                "SELECT title FROM improvement_proposals WHERE agent_id = ? AND proposal_id = ?",
                (agent_id, proposal_id),
            ).fetchone()
            if row is None:
                raise KeyError(proposal_id)
            connection.execute(
                "UPDATE improvement_proposals SET patch_text = ? WHERE agent_id = ? AND proposal_id = ?",
                (patch_text, agent_id, proposal_id),
            )
            self._event(
                connection,
                agent_id,
                "improvement.patch_updated",
                {"proposal_id": proposal_id, "title": row["title"], "patch_bytes": len(patch_text.encode("utf-8"))},
            )

    def append_event(self, agent_id: str, event_type: str, payload: dict[str, Any]) -> str:
        event_id = str(uuid4())
        with self._transaction(immediate=True) as connection:
            self._event(connection, agent_id, event_type, payload, event_id=event_id)
        return event_id

    def list_events(self, agent_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT sequence, event_id, agent_id, occurred_at, event_type, payload_json
                   FROM events WHERE agent_id = ? ORDER BY sequence DESC LIMIT ?""",
                (agent_id, max(1, min(limit, 1000))),
            ).fetchall()
        return [{**dict(row), "payload": json.loads(row["payload_json"])} for row in rows]

    def has_event_type(self, agent_id: str, event_type: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM events WHERE agent_id = ? AND event_type = ? LIMIT 1",
                (agent_id, event_type),
            ).fetchone()
        return row is not None

    def latest_event(self, agent_id: str, event_type: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT sequence, event_id, agent_id, occurred_at, event_type, payload_json
                   FROM events WHERE agent_id = ? AND event_type = ? ORDER BY sequence DESC LIMIT 1""",
                (agent_id, event_type),
            ).fetchone()
        return {**dict(row), "payload": json.loads(row["payload_json"])} if row is not None else None

    def list_events_by_types(
        self,
        agent_id: str,
        event_types: tuple[str, ...],
        limit: int | None = 1000,
    ) -> list[dict[str, Any]]:
        if not event_types:
            return []
        placeholders = ", ".join("?" for _ in event_types)
        limit_clause = ""
        parameters: tuple[Any, ...] = (agent_id, *event_types)
        if limit is not None:
            limit_clause = " LIMIT ?"
            parameters += (max(1, min(limit, 1000)),)
        with self._connect() as connection:
            rows = connection.execute(
                f"""SELECT sequence, event_id, agent_id, occurred_at, event_type, payload_json
                    FROM events WHERE agent_id = ? AND event_type IN ({placeholders})
                    ORDER BY sequence DESC{limit_clause}""",
                parameters,
            ).fetchall()
        return [{**dict(row), "payload": json.loads(row["payload_json"])} for row in rows]

    @staticmethod
    def _event(
        connection: sqlite3.Connection,
        agent_id: str,
        event_type: str,
        payload: dict[str, Any],
        occurred_at: str | None = None,
        event_id: str | None = None,
    ) -> None:
        connection.execute(
            """INSERT INTO events(event_id, agent_id, occurred_at, event_type, payload_json)
               VALUES (?, ?, ?, ?, ?)""",
            (
                event_id or str(uuid4()),
                agent_id,
                occurred_at or utc_now(),
                event_type,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
            ),
        )

    def backup(self, destination: str | Path) -> Path:
        target = Path(destination)
        if target.resolve() == self.path.resolve():
            raise ValueError("backup destination must differ from the active database")
        if target.exists():
            raise FileExistsError("backup destination already exists; choose a new filename")
        target.parent.mkdir(parents=True, exist_ok=True)
        source = self._connect()
        target_connection = sqlite3.connect(target)
        try:
            source.backup(target_connection)
        finally:
            target_connection.close()
            source.close()
        return target
