from __future__ import annotations

import os
import sqlite3
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from aethel.storage import Storage


@dataclass(slots=True)
class InternalState:
    operational_status: str = "available"
    current_focus: str = ""
    confidence: float = 0.0
    emotional_state: str = "not modeled"
    last_recovery_at: str = ""
    active_goal_count: int = 0
    updated_at: str = ""
    notes: list[str] = field(default_factory=list)


def refresh_internal_state(storage: Storage, agent_id: str) -> dict:
    goals = storage.list_goals(agent_id, 500)
    active = [goal for goal in goals if goal["status"] in {"active", "blocked", "paused"}]
    db_path = storage.path
    db_ok = db_path.exists()
    database_check = "missing"
    if db_ok:
        try:
            with storage._connect() as connection:
                database_check = str(connection.execute("PRAGMA quick_check").fetchone()[0])
        except sqlite3.Error:
            database_check = "failed"
    try:
        free_bytes = shutil.disk_usage(db_path.parent).free
    except OSError:
        free_bytes = 0
    operational_status = "available" if db_ok and database_check == "ok" and free_bytes > 256 * 1024 * 1024 else "degraded"
    payload = asdict(
        InternalState(
            operational_status=operational_status,
            current_focus=active[0]["title"] if active and active[0]["status"] == "active" else "",
            confidence=0.0,
            emotional_state="not modeled",
            active_goal_count=len(active),
            updated_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            notes=[
                "This is a computational health summary, not a subjective feeling.",
                f"CPU count visible to Python: {os.cpu_count() or 0}.",
                f"SQLite runtime version: {sqlite3.sqlite_version}.",
                f"SQLite integrity check: {database_check}.",
                f"Free space on data volume: {free_bytes // (1024**3)} GiB.",
            ],
        )
    )
    storage.set_internal_state(agent_id, payload)
    return payload
