from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from aethel.agent import AethelAgent
from aethel.async_jobs import AsyncChatJobs
from aethel.config import Settings
from aethel.providers import ProviderUnavailable
from aethel.server import create_server
from aethel.storage import Storage


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class TokenAgent:
    def respond(self, message, thread_id, *, on_token, cancel_token):
        on_token("Resposta ")
        on_token("gradual.")
        return {"text": "Resposta gradual.", "mode": "model"}


class WaitingAgent:
    def __init__(self) -> None:
        self.started = threading.Event()

    def respond(self, message, thread_id, *, on_token, cancel_token):
        self.started.set()
        while not cancel_token.cancelled:
            time.sleep(0.01)
        cancel_token.raise_if_cancelled()
        return {"text": "unreachable", "mode": "model"}


class FailingProvider:
    name = "failing-provider"

    def generate(self, system_prompt, user_prompt):
        raise ProviderUnavailable("synthetic provider failure")


class AsyncChatJobTests(unittest.TestCase):
    def test_streamed_job_collects_tokens_and_terminal_result(self) -> None:
        jobs = AsyncChatJobs(TokenAgent(), workers=1, max_pending=2)
        try:
            submitted = jobs.submit("ola")
            deadline = time.monotonic() + 2
            while jobs.get(submitted["job_id"])["status"] == "pending" and time.monotonic() < deadline:
                time.sleep(0.01)
            result = jobs.get(submitted["job_id"])
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(result["text"], "Resposta gradual.")
            events, _ = jobs.next_events(submitted["job_id"], 0)
            self.assertEqual([event["type"] for event in events], ["queued", "started", "token", "token", "completed"])
        finally:
            jobs.shutdown(wait=True)

    def test_cancel_stops_active_job_and_publishes_cancelled_state(self) -> None:
        agent = WaitingAgent()
        jobs = AsyncChatJobs(agent, workers=1, max_pending=2)
        try:
            job = jobs.submit("aguarde")
            self.assertTrue(agent.started.wait(2))
            result = jobs.cancel(job["job_id"])
            self.assertEqual(result["status"], "cancelled")
            events, _ = jobs.next_events(job["job_id"], 0)
            self.assertEqual(events[-1]["type"], "cancelled")
        finally:
            jobs.shutdown(wait=True)

    def test_job_deadline_cancels_running_worker(self) -> None:
        agent = WaitingAgent()
        jobs = AsyncChatJobs(agent, workers=1, max_pending=1, default_timeout_seconds=5)
        try:
            job = jobs.submit("aguarde", timeout_seconds=5)
            self.assertTrue(agent.started.wait(2))
            deadline = time.monotonic() + 6
            while jobs.get(job["job_id"])["status"] not in {"timed_out", "failed", "succeeded"} and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(jobs.get(job["job_id"])["status"], "timed_out")
        finally:
            jobs.shutdown(wait=True)

    def test_provider_failure_is_not_reported_as_successful_async_job(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            agent = AethelAgent(Storage(Path(directory) / "aethel.sqlite3"), "async-failure", FailingProvider())
            jobs = AsyncChatJobs(agent, workers=1, max_pending=1)
            try:
                submitted = jobs.submit("Explique uma coisa")
                deadline = time.monotonic() + 2
                while jobs.get(submitted["job_id"])["status"] in {"pending", "running"} and time.monotonic() < deadline:
                    time.sleep(0.01)
                result = jobs.get(submitted["job_id"])
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["error_type"], "ProviderUnavailable")
            finally:
                jobs.shutdown(wait=True)

    def test_authenticated_http_job_stream_and_explicit_cancellation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "aethel.sqlite3")
            token = storage.create_auth_token("async test")

            class BlockingStreamProvider:
                name = "local-test-stream"

                def __init__(self) -> None:
                    self.started = threading.Event()

                def generate(self, system_prompt, user_prompt):
                    return "unused"

                def complete(self, system_prompt, messages, **kwargs):
                    raise AssertionError("streaming path should not request a non-streaming completion")

                def stream(self, system_prompt, user_prompt, *, cancel_token=None):
                    self.started.set()
                    while not cancel_token.cancelled:
                        time.sleep(0.01)
                    cancel_token.raise_if_cancelled()
                    yield "unreachable"

            provider = BlockingStreamProvider()
            agent = AethelAgent(storage, "async-test", provider=provider)
            settings = Settings(Path(directory), host="127.0.0.1", port=free_port())
            server = create_server(settings, storage, agent=agent)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            root = f"http://127.0.0.1:{server.server_port}"
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            try:
                request = Request(
                    root + "/api/chat/jobs",
                    data=json.dumps({"message": "Converse comigo", "thread_id": "stream-test"}).encode(),
                    headers=headers,
                    method="POST",
                )
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(response.status, 202)
                    job = json.loads(response.read())
                self.assertTrue(provider.started.wait(3))

                cancel = Request(
                    root + f"/api/chat/jobs/{job['job_id']}",
                    headers={"Authorization": f"Bearer {token}"},
                    method="DELETE",
                )
                with urlopen(cancel, timeout=5) as response:
                    cancelled = json.loads(response.read())
                self.assertEqual(cancelled["status"], "cancelled")

                stream_request = Request(
                    root + f"/api/chat/jobs/{job['job_id']}/events",
                    headers={"Authorization": f"Bearer {token}"},
                )
                with urlopen(stream_request, timeout=5) as response:
                    event_stream = response.read().decode("utf-8")
                self.assertIn("event: queued", event_stream)
                self.assertIn("event: started", event_stream)
                self.assertIn("event: cancelled", event_stream)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
