from __future__ import annotations

import threading
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from aethel.agent import AethelAgent
from aethel.providers import CancellationToken, ProviderCancelled


_TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}


@dataclass(slots=True)
class _Job:
    job_id: str
    thread_id: str
    message: str
    created_at: str
    timeout_seconds: float
    token: CancellationToken = field(default_factory=CancellationToken)
    condition: threading.Condition = field(default_factory=threading.Condition)
    events: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=2048))
    output: list[str] = field(default_factory=list)
    status: str = "pending"
    result: dict[str, Any] | None = None
    error_type: str | None = None
    next_event_id: int = 1
    timer: threading.Timer | None = None
    future: Future[Any] | None = None


class AsyncChatJobs:
    """Bounded in-process job queue with streaming, deadline, and cancellation."""

    def __init__(
        self,
        agent: AethelAgent,
        *,
        workers: int = 1,
        max_pending: int = 4,
        default_timeout_seconds: float = 120.0,
    ) -> None:
        if workers < 1 or max_pending < workers:
            raise ValueError("max_pending must be at least the positive worker count")
        if not 5 <= default_timeout_seconds <= 600:
            raise ValueError("job timeout must be between 5 and 600 seconds")
        self.agent = agent
        self.default_timeout_seconds = float(default_timeout_seconds)
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="aethel-chat")
        self._capacity = threading.BoundedSemaphore(max_pending)
        self._lock = threading.Lock()
        self._jobs: dict[str, _Job] = {}
        self._closed = False

    def submit(
        self,
        message: str,
        thread_id: str = "default",
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        if not isinstance(message, str) or not message.strip() or len(message) > 20_000:
            raise ValueError("message must contain 1 to 20,000 characters")
        timeout = float(timeout_seconds if timeout_seconds is not None else self.default_timeout_seconds)
        if not 5 <= timeout <= 600:
            raise ValueError("job timeout must be between 5 and 600 seconds")
        with self._lock:
            if self._closed:
                raise RuntimeError("chat job manager is shutting down")
            if not self._capacity.acquire(blocking=False):
                raise RuntimeError("chat job queue is full")
            job = _Job(
                job_id=uuid4().hex,
                thread_id=(thread_id or "default")[:128],
                message=message.strip(),
                created_at=datetime.now(timezone.utc).isoformat(),
                timeout_seconds=timeout,
            )
            self._jobs[job.job_id] = job
            self._publish(job, "queued", {"timeout_seconds": timeout})
            job.timer = threading.Timer(timeout, self._timeout, args=(job.job_id,))
            job.timer.daemon = True
            job.timer.start()
            try:
                job.future = self._executor.submit(self._run, job)
            except Exception:
                self._jobs.pop(job.job_id, None)
                self._capacity.release()
                if job.timer:
                    job.timer.cancel()
                raise
        return self.get(job.job_id)

    def get(self, job_id: str) -> dict[str, Any]:
        job = self._find(job_id)
        with job.condition:
            return self._snapshot(job)

    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self._find(job_id)
        with job.condition:
            if job.status not in _TERMINAL:
                job.token.cancel("cancelled")
                job.status = "cancelled"
                if job.timer:
                    job.timer.cancel()
                self._publish(job, "cancelled", {})
                job.condition.notify_all()
            return self._snapshot(job)

    def next_events(
        self,
        job_id: str,
        after_event_id: int,
        *,
        wait_seconds: float = 15.0,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        job = self._find(job_id)
        with job.condition:
            if not any(event["id"] > after_event_id for event in job.events) and job.status not in _TERMINAL:
                job.condition.wait(max(0.0, min(wait_seconds, 15.0)))
            events = [dict(event) for event in job.events if event["id"] > after_event_id]
            return events, self._snapshot(job)

    def shutdown(self, *, wait: bool = False) -> None:
        with self._lock:
            self._closed = True
            jobs = list(self._jobs.values())
        for job in jobs:
            with job.condition:
                if job.status not in _TERMINAL:
                    job.token.cancel("shutdown")
                    job.status = "cancelled"
                    if job.timer:
                        job.timer.cancel()
                    self._publish(job, "cancelled", {"reason": "shutdown"})
                    job.condition.notify_all()
        self._executor.shutdown(wait=wait, cancel_futures=True)

    def _run(self, job: _Job) -> None:
        with job.condition:
            if job.status in _TERMINAL:
                self._capacity.release()
                return
            job.status = "running"
            self._publish(job, "started", {})
        try:
            result = self.agent.respond(
                job.message,
                job.thread_id,
                on_token=lambda text: self._append_token(job, text),
                cancel_token=job.token,
            )
            job.token.raise_if_cancelled()
            with job.condition:
                if job.status in _TERMINAL:
                    return
                job.result = result
                job.status = "succeeded"
                if not job.output and result.get("text"):
                    job.output.append(str(result["text"]))
                    self._publish(job, "token", {"text": str(result["text"])})
                self._publish(job, "completed", {"mode": result.get("mode", "local")})
                job.condition.notify_all()
        except ProviderCancelled:
            with job.condition:
                if job.status not in _TERMINAL:
                    job.status = "timed_out" if job.token.reason == "timeout" else "cancelled"
                    self._publish(job, job.status, {"reason": job.token.reason})
                    job.condition.notify_all()
        except Exception as exc:
            with job.condition:
                if job.status not in _TERMINAL:
                    job.status = "failed"
                    job.error_type = type(exc).__name__
                    self._publish(job, "failed", {"error_type": job.error_type})
                    job.condition.notify_all()
        finally:
            if job.timer:
                job.timer.cancel()
            self._capacity.release()

    def _append_token(self, job: _Job, text: str) -> None:
        if not text:
            return
        with job.condition:
            if job.status in _TERMINAL or job.token.cancelled:
                return
            joined_size = sum(len(item) for item in job.output)
            if joined_size + len(text) > 100_000:
                job.token.cancel("output_limit")
                job.status = "failed"
                job.error_type = "OutputLimitExceeded"
                self._publish(job, "failed", {"error_type": job.error_type})
                job.condition.notify_all()
                return
            job.output.append(text)
            self._publish(job, "token", {"text": text})

    def _timeout(self, job_id: str) -> None:
        try:
            job = self._find(job_id)
        except KeyError:
            return
        with job.condition:
            if job.status in _TERMINAL:
                return
            job.token.cancel("timeout")
            job.status = "timed_out"
            self._publish(job, "timed_out", {"timeout_seconds": job.timeout_seconds})
            job.condition.notify_all()

    def _publish(self, job: _Job, event_type: str, data: dict[str, Any]) -> None:
        with job.condition:
            job.events.append({
                "id": job.next_event_id,
                "type": event_type,
                "data": data,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
            job.next_event_id += 1
            job.condition.notify_all()

    def _find(self, job_id: str) -> _Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise KeyError("chat job not found")
        return job

    @staticmethod
    def _snapshot(job: _Job) -> dict[str, Any]:
        return {
            "job_id": job.job_id,
            "status": job.status,
            "created_at": job.created_at,
            "thread_id": job.thread_id,
            "timeout_seconds": job.timeout_seconds,
            "text": "".join(job.output),
            "result": job.result,
            "error_type": job.error_type,
        }
