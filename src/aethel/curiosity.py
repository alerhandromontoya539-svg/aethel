from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aethel.storage import Storage


class CuriosityLedger:
    """Bounded local queue of knowledge gaps; it never searches the web by itself."""

    def __init__(self, storage: Storage, agent_id: str, daily_limit: int = 20) -> None:
        self.storage = storage
        self.agent_id = agent_id
        self.daily_limit = min(max(daily_limit, 1), 100)

    def record_question(self, question: str, source: str = "conversation") -> str:
        text = " ".join(question.split())[:1000]
        if not text:
            raise ValueError("question cannot be empty")
        events = self.storage.list_events(self.agent_id, 1000)
        questions = {event["event_id"]: event for event in events if event["event_type"] == "curiosity.question"}
        resolved = {
            event["payload"].get("question_event_id")
            for event in events if event["event_type"] == "curiosity.resolved"
        }
        normalized = text.casefold()
        for event_id, event in questions.items():
            if event_id not in resolved and event["payload"].get("question", "").casefold() == normalized:
                return event_id
        since = datetime.now(timezone.utc) - timedelta(days=1)
        recent_count = 0
        for event in questions.values():
            try:
                occurred = datetime.fromisoformat(event["occurred_at"])
                recent_count += occurred >= since
            except ValueError:
                continue
        if recent_count >= self.daily_limit:
            raise RuntimeError("curiosity question budget is exhausted for the last 24 hours")
        return self.storage.append_event(
            self.agent_id,
            "curiosity.question",
            {"question": text, "source": source[:100], "automatic_research": False},
        )

    def open_questions(self, limit: int = 50) -> list[dict]:
        events = self.storage.list_events(self.agent_id, 1000)
        resolved = {
            event["payload"].get("question_event_id")
            for event in events if event["event_type"] == "curiosity.resolved"
        }
        return [
            {"event_id": event["event_id"], **event["payload"], "occurred_at": event["occurred_at"]}
            for event in events
            if event["event_type"] == "curiosity.question" and event["event_id"] not in resolved
        ][: min(max(limit, 1), 100)]

    def resolve(self, question_event_id: str, resolution: str) -> str:
        if not resolution.strip():
            raise ValueError("resolution is required")
        exists = any(
            event["event_id"] == question_event_id and event["event_type"] == "curiosity.question"
            for event in self.storage.list_events(self.agent_id, 1000)
        )
        if not exists:
            raise KeyError(question_event_id)
        if any(
            event["event_type"] == "curiosity.resolved"
            and event["payload"].get("question_event_id") == question_event_id
            for event in self.storage.list_events(self.agent_id, 1000)
        ):
            raise ValueError("question is already resolved")
        return self.storage.append_event(
            self.agent_id,
            "curiosity.resolved",
            {"question_event_id": question_event_id, "resolution": resolution.strip()[:2000]},
        )
