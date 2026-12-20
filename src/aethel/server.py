from __future__ import annotations

import json
import logging
import re
import ssl
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from aethel.agent import AethelAgent
from aethel.async_jobs import AsyncChatJobs
from aethel.config import Settings
from aethel.domain import AssertionKind, Memory, GoalOrigin
from aethel.evolution import EvolutionError, PromotionEvidence
from aethel.initiative import InitiativeError
from aethel.learning import LearningManager
from aethel.planner import GoalPlanner
from aethel.providers import ModelProvider
from aethel.robot import SimulationRobot
from aethel.self_improvement import SelfImprovementManager
from aethel.storage import Storage

LOG = logging.getLogger("aethel.server")
MAX_BODY_BYTES = 64 * 1024


def create_server(
    settings: Settings,
    storage: Storage | None = None,
    provider: ModelProvider | None = None,
    agent: AethelAgent | None = None,
) -> ThreadingHTTPServer:
    settings.validate_server()
    store = storage or Storage(settings.database_path)
    agent = agent or AethelAgent(store, settings.agent_id, provider=provider)
    chat_jobs = AsyncChatJobs(agent)
    robot = SimulationRobot()
    learning = LearningManager(store, settings.agent_id)
    improvement = SelfImprovementManager(store, settings.agent_id, agent.evolution)
    static_root = Path(__file__).parent / "static"

    class Handler(BaseHTTPRequestHandler):
        server_version = "Aethel/0.1"
        sys_version = ""

        def log_message(self, fmt: str, *args: object) -> None:
            LOG.info("client=%s method=%s path=%s", self.client_address[0], self.command, urlparse(self.path).path)

        def _send(self, status: int, payload: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:")
            self.end_headers()
            self.wfile.write(payload)

        def _json(self, status: int, value: object) -> None:
            data = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self._send(status, data, "application/json; charset=utf-8")

        def _authorized(self) -> bool:
            header = self.headers.get("Authorization", "")
            scheme, _, token = header.partition(" ")
            if scheme.casefold() == "bearer" and store.verify_auth_token(token):
                return True
            self._json(401, {"error": "authentication_required"})
            return False

        def _body(self) -> dict:
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("invalid content length")
            if size <= 0 or size > MAX_BODY_BYTES:
                raise ValueError("body must be between 1 byte and 64 KiB")
            raw = self.rfile.read(size)
            value = json.loads(raw.decode("utf-8"))
            if not isinstance(value, dict):
                raise ValueError("JSON body must be an object")
            return value

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                self._json(200, {"status": "ok", "mode": getattr(agent.provider, "name", "offline")})
                return
            if parsed.path in {"/", "/index.html"}:
                self._send(200, (static_root / "index.html").read_bytes(), "text/html; charset=utf-8")
                return
            if parsed.path == "/manifest.webmanifest":
                self._send(200, (static_root / "manifest.webmanifest").read_bytes(), "application/manifest+json; charset=utf-8")
                return
            if parsed.path == "/icon.svg":
                self._send(200, (static_root / "icon.svg").read_bytes(), "image/svg+xml")
                return
            if not parsed.path.startswith("/api/"):
                self._json(404, {"error": "not_found"})
                return
            if not self._authorized():
                return
            job_match = re.fullmatch(r"/api/chat/jobs/([a-f0-9]{32})(/events)?", parsed.path)
            if job_match:
                try:
                    job_id = job_match.group(1)
                    if job_match.group(2):
                        self._stream_job_events(job_id)
                    else:
                        self._json(200, chat_jobs.get(job_id))
                except KeyError:
                    self._json(404, {"error": "chat_job_not_found"})
            elif parsed.path == "/api/status":
                goals = store.list_goals(settings.agent_id, 500)
                tasks = store.list_tasks(settings.agent_id)
                self._json(200, {
                    "identity": {"name": agent.identity.display_name, "version": agent.identity.version},
                    "provider": getattr(agent.provider, "name", "offline"),
                    "goals": len(goals), "tasks": len(tasks),
                    "active_goals": sum(g["status"] in {"active", "blocked", "paused"} for g in goals),
                })
            elif parsed.path == "/api/personality":
                self._json(200, agent.personality.profile())
            elif parsed.path == "/api/initiatives":
                self._json(200, agent.initiatives.status())
            elif parsed.path == "/api/goals":
                self._json(200, {"goals": store.list_goals(settings.agent_id, 100)})
            elif parsed.path == "/api/memory":
                query = parse_qs(parsed.query).get("q", [""])[0]
                if query:
                    self._json(200, {"memories": store.search_memories(settings.agent_id, query, 20)})
                else:
                    self._json(200, {"memories": store.list_memories(settings.agent_id, 100)})
            elif parsed.path == "/api/events":
                self._json(200, {"events": store.list_events(settings.agent_id, 100)})
            elif parsed.path == "/api/robot/state":
                self._json(200, {"mode": "simulation-only", "state": asdict(robot.state())})
            elif parsed.path == "/api/improvements":
                self._json(200, {"proposals": store.list_improvement_proposals(settings.agent_id)})
            elif parsed.path == "/api/evolution":
                self._json(200, agent.evolution.status())
            elif parsed.path == "/api/curiosity":
                self._json(200, {"questions": agent.curiosity.open_questions(100)})
            else:
                self._json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/"):
                self._json(404, {"error": "not_found"})
                return
            if not self._authorized():
                return
            try:
                data = self._body()
                if parsed.path == "/api/chat/jobs":
                    result = chat_jobs.submit(
                        str(data.get("message", "")),
                        str(data.get("thread_id", "default"))[:128],
                        timeout_seconds=data.get("timeout_seconds"),
                    )
                    self._json(202, result)
                elif parsed.path == "/api/chat":
                    message = str(data.get("message", ""))
                    thread_id = str(data.get("thread_id", "default"))[:128]
                    if not message or len(message) > 20_000:
                        raise ValueError("message must be between 1 and 20,000 characters")
                    self._json(200, agent.respond(message, thread_id))
                elif parsed.path == "/api/memory":
                    kind = AssertionKind(str(data.get("kind", "fact")))
                    memory = Memory.create(
                        settings.agent_id,
                        str(data.get("subject", "")),
                        str(data.get("predicate", "")),
                        str(data.get("value", "")),
                        kind,
                        source="authenticated local API",
                        confidence=float(data.get("confidence", 1.0)),
                    )
                    store.add_memory(memory)
                    self._json(201, {"memory_id": memory.memory_id, "status": memory.status})
                elif parsed.path == "/api/goals":
                    planner = GoalPlanner(store, settings.agent_id)
                    result = planner.create(
                        str(data.get("title", "")),
                        str(data.get("description", "")),
                        int(data.get("priority", 50)),
                        GoalOrigin.USER,
                    )
                    self._json(201, {"goal_id": result.goal.goal_id, "tasks": len(result.tasks)})
                elif parsed.path == "/api/run":
                    limit = int(data.get("limit", 1))
                    results = agent.autonomy.run_available(limit)
                    self._json(200, {"results": [
                        {"task_id": row.task_id, "goal_id": row.goal_id, "status": row.status, "detail": row.detail}
                        for row in results
                    ]})
                elif parsed.path == "/api/resume":
                    goal_id = str(data.get("goal_id", ""))
                    if not goal_id:
                        raise ValueError("goal_id is required")
                    store.resume_goal(goal_id)
                    self._json(200, {"status": "resumed", "goal_id": goal_id})
                elif parsed.path == "/api/perception/interpret":
                    events = data.get("events")
                    if not isinstance(events, list) or not all(isinstance(item, dict) for item in events):
                        raise ValueError("events must be an array of JSON objects")
                    self._json(200, {"interpretation": agent.interpret_perception(events), "mode": getattr(agent.provider, "name", "offline")})
                elif parsed.path == "/api/learning/preference":
                    record = learning.record_explicit_preference(
                        str(data.get("subject", "")), str(data.get("preference", "")), "authenticated local API"
                    )
                    self._json(201, {"memory_id": record.memory_id, "event_id": record.event_id})
                elif parsed.path == "/api/learning/outcome":
                    record = learning.record_outcome(
                        str(data.get("task_id", "")), str(data.get("outcome", "")),
                        bool(data.get("accepted", False)), "authenticated local API",
                    )
                    self._json(201, {"event_id": record.event_id})
                elif parsed.path == "/api/curiosity/resolve":
                    event_id = str(data.get("event_id", ""))
                    resolution = str(data.get("resolution", ""))
                    resolved_event_id = agent.curiosity.resolve(event_id, resolution)
                    self._json(201, {"event_id": resolved_event_id, "status": "resolved"})
                elif parsed.path == "/api/initiatives/interest":
                    interest = agent.initiatives.add_interest(
                        str(data.get("label", "")),
                        str(data.get("rationale", "")),
                        float(data.get("weight", 0.7)),
                    )
                    self._json(201, interest)
                elif parsed.path == "/api/personality/preferences":
                    result = agent.personality.set_preference(
                        str(data.get("key", "")), data.get("value"), source="authenticated_local_ui"
                    )
                    self._json(200, {"preferences": result})
                elif parsed.path == "/api/personality/jokes":
                    joke = agent.personality.add_inside_joke(str(data.get("text", "")))
                    self._json(201, joke)
                elif parsed.path == "/api/personality/jokes/remove":
                    event_id = agent.personality.remove_inside_joke(str(data.get("event_id", "")))
                    self._json(200, {"event_id": event_id, "status": "removed"})
                elif parsed.path == "/api/initiatives/accept":
                    project = agent.initiatives.accept_suggestion(str(data.get("suggestion_id", "")))
                    self._json(201, project)
                elif parsed.path == "/api/initiatives/dismiss":
                    event_id = agent.initiatives.dismiss_suggestion(
                        str(data.get("suggestion_id", "")), str(data.get("reason", ""))
                    )
                    self._json(201, {"event_id": event_id, "status": "dismissed"})
                elif parsed.path == "/api/initiatives/report":
                    event_id = agent.initiatives.report_project(
                        str(data.get("initiative_id", "")),
                        str(data.get("outcome", "")),
                        str(data.get("evidence_note", "")),
                    )
                    self._json(201, {"event_id": event_id, "evidence_state": "user_reported_unverified"})
                elif parsed.path == "/api/improvements":
                    proposal = improvement.propose(
                        str(data.get("title", "")), str(data.get("rationale", "")), str(data.get("patch", ""))
                    )
                    self._json(201, {"proposal_id": proposal.proposal_id, "status": proposal.status, "execution": "sandbox-gated"})
                elif parsed.path == "/api/evolution/observe":
                    observation_id = agent.evolution.observe(
                        "authenticated local API",
                        str(data.get("category", "capability_limitation")),
                        str(data.get("summary", "")),
                        data.get("evidence", {}) if isinstance(data.get("evidence", {}), dict) else {},
                    )
                    self._json(201, {"observation_id": observation_id, "status": "persisted"})
                elif parsed.path == "/api/evolution/check-updates":
                    candidates = agent.evolution.check_public_updates()
                    self._json(200, {"updates": [asdict(item) for item in candidates]})
                elif parsed.path == "/api/evolution/research":
                    self._json(200, {"topics": agent.evolution.research_technologies()})
                elif parsed.path == "/api/evolution/experiment/prepare":
                    result = agent.evolution.prepare_experiment(str(data.get("proposal_id", "")))
                    self._json(201, result)
                elif parsed.path == "/api/evolution/experiment/run":
                    result = agent.evolution.execute_experiment(str(data.get("proposal_id", "")))
                    self._json(200, result)
                elif parsed.path == "/api/evolution/release/validate":
                    result = agent.evolution.validate_staged_release(Path(str(data.get("staging_path", ""))))
                    self._json(200, result)
                elif parsed.path == "/api/evolution/release/promote":
                    evidence = PromotionEvidence(
                        source_verified=data.get("source_verified") is True,
                        integrity_verified=data.get("integrity_verified") is True,
                        license_reviewed=data.get("license_reviewed") is True,
                        license_id=str(data.get("license_id", "")),
                        sandbox_verified=data.get("sandbox_verified") is True,
                        tests_passed=data.get("tests_passed") is True,
                        sensitive_change=(data.get("sensitive_change") if isinstance(data.get("sensitive_change"), bool) else None),
                        sensitive_change_authorized=data.get("sensitive_change_authorized") is True,
                    )
                    result = agent.evolution.promote_release(Path(str(data.get("staging_path", ""))), evidence)
                    self._json(200, result)
                elif parsed.path == "/api/evolution/release/rollback":
                    result = agent.evolution.rollback_release(str(data.get("reason", "API rollback")))
                    self._json(200, result)
                elif parsed.path == "/api/robot/enable-simulation":
                    if data.get("simulation_confirmed") is not True:
                        raise ValueError("explicit simulation_confirmed=true is required")
                    self._json(200, {"mode": "simulation-only", "state": asdict(robot.enable_motion(True))})
                elif parsed.path == "/api/robot/command":
                    state = robot.command_velocity(
                        float(data.get("linear_x", 0.0)), float(data.get("angular_z", 0.0)),
                        float(data.get("valid_for_seconds", 0.5)),
                    )
                    self._json(200, {"mode": "simulation-only", "state": asdict(state)})
                elif parsed.path == "/api/robot/stop":
                    state = robot.emergency_stop(str(data.get("reason", "API stop")))
                    self._json(200, {"mode": "simulation-only", "state": asdict(state)})
                else:
                    self._json(404, {"error": "not_found"})
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                self._json(400, {"error": "invalid_request", "detail": str(exc)[:300]})
            except EvolutionError as exc:
                self._json(409, {"error": "evolution_gate_blocked", "detail": str(exc)[:300]})
            except InitiativeError as exc:
                self._json(409, {"error": "initiative_action_blocked", "detail": str(exc)[:300]})
            except RuntimeError as exc:
                self._json(429, {"error": "chat_job_queue_unavailable", "detail": str(exc)[:200]})
            except Exception as exc:
                LOG.exception("API request failed (%s)", type(exc).__name__)
                self._json(500, {"error": "internal_error"})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/chat/jobs/"):
                self._json(404, {"error": "not_found"})
                return
            if not self._authorized():
                return
            job_match = re.fullmatch(r"/api/chat/jobs/([a-f0-9]{32})", parsed.path)
            if not job_match:
                self._json(404, {"error": "not_found"})
                return
            try:
                self._json(200, chat_jobs.cancel(job_match.group(1)))
            except KeyError:
                self._json(404, {"error": "chat_job_not_found"})

        def _stream_job_events(self, job_id: str) -> None:
            chat_jobs.get(job_id)
            last_event_id = self.headers.get("Last-Event-ID", "0")
            try:
                cursor = max(0, int(last_event_id))
            except ValueError:
                cursor = 0
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                while True:
                    events, snapshot = chat_jobs.next_events(job_id, cursor, wait_seconds=10)
                    for event in events:
                        cursor = event["id"]
                        payload = json.dumps(event["data"], ensure_ascii=False)
                        frame = f"id: {cursor}\nevent: {event['type']}\ndata: {payload}\n\n".encode("utf-8")
                        self.wfile.write(frame)
                    if not events and snapshot["status"] not in {"pending", "running"}:
                        self.wfile.write(b"event: close\ndata: {}\n\n")
                        self.wfile.flush()
                        return
                    if not events:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                # A disconnected event stream does not implicitly cancel the job;
                # cancellation remains an explicit authenticated DELETE action.
                return

    class AethelHTTPServer(ThreadingHTTPServer):
        def server_close(self) -> None:
            chat_jobs.shutdown(wait=False)
            super().server_close()

    server = AethelHTTPServer((settings.host, settings.port), Handler)
    server.daemon_threads = True
    if settings.tls_cert and settings.tls_key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(settings.tls_cert, settings.tls_key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    return server
