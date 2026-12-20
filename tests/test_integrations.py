from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from aethel.config import Settings
from aethel.local_provider import OpenAICompatibleLocalProvider
from aethel.providers import CancellationToken, ProviderCancelled, ProviderUnavailable
from aethel.robot import (
    NavigationGoal,
    SimulationRobot,
    UnconfiguredNavigationTransport,
)
from aethel.server import create_server
from aethel.storage import Storage


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ConfigAndProviderTests(unittest.TestCase):
    def test_lan_bind_requires_private_address_tls_and_explicit_opt_in(self) -> None:
        with self.assertRaises(ValueError):
            Settings(Path("."), host="0.0.0.0").validate_server()
        with self.assertRaises(ValueError):
            Settings(Path("."), host="192.168.1.25", allow_lan=True).validate_server()
        with self.assertRaises(ValueError):
            Settings(Path("."), host="example.com", allow_lan=True).validate_server()

    def test_local_model_provider_rejects_remote_hosts_and_credentials(self) -> None:
        with self.assertRaises(ValueError):
            OpenAICompatibleLocalProvider("http://example.com:11434", "model")
        with self.assertRaises(ValueError):
            OpenAICompatibleLocalProvider("http://user:pass@127.0.0.1:11434", "model")

    def test_local_model_provider_uses_loopback_openai_compatible_protocol(self) -> None:
        class MockHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(size))
                self.server.payload = body
                encoded = json.dumps({"choices": [{"message": {"content": " resposta local "}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, fmt: str, *args: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), MockHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            provider = OpenAICompatibleLocalProvider(f"http://127.0.0.1:{server.server_port}", "test-model")
            self.assertEqual(provider.generate("system", "user"), " resposta local ")
            self.assertEqual(server.payload["model"], "test-model")
            self.assertEqual([m["role"] for m in server.payload["messages"]], ["system", "user"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_local_model_provider_streams_server_sent_events(self) -> None:
        class MockHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers.get("Content-Length", "0"))
                self.server.payload = json.loads(self.rfile.read(size))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for text in ("Olá", " mundo"):
                    item = json.dumps({"choices": [{"delta": {"content": text}}]}).encode()
                    self.wfile.write(b"data: " + item + b"\n\n")
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

            def log_message(self, fmt: str, *args: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), MockHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            provider = OpenAICompatibleLocalProvider(f"http://127.0.0.1:{server.server_port}", "test-model")
            self.assertEqual(list(provider.stream("system", "user")), ["Olá", " mundo"])
            self.assertTrue(server.payload["stream"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_local_stream_honors_pre_cancelled_token(self) -> None:
        provider = OpenAICompatibleLocalProvider("http://127.0.0.1:11434", "test-model")
        token = CancellationToken()
        token.cancel("test")
        with self.assertRaises(ProviderCancelled):
            list(provider.stream("system", "user", cancel_token=token))

    def test_local_model_provider_enforces_network_timeout(self) -> None:
        class SlowHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                time.sleep(1.2)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                try:
                    self.wfile.write(b"{}")
                except OSError:
                    pass

            def log_message(self, fmt: str, *args: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), SlowHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            provider = OpenAICompatibleLocalProvider(
                f"http://127.0.0.1:{server.server_port}", "test-model", timeout_seconds=1
            )
            with self.assertRaises(ProviderUnavailable):
                provider.generate("system", "user")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class ServerIntegrationTests(unittest.TestCase):
    def test_api_requires_token_and_local_ui_and_memory_routes_work(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "aethel.sqlite3")
            token = storage.create_auth_token("test client")
            settings = Settings(Path(directory), host="127.0.0.1", port=free_port())
            server = create_server(settings, storage)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            root = f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(root + "/", timeout=5) as response:
                    page = response.read()
                    self.assertIn(b"Aethel", page)
                    self.assertIn(b"/api/chat/jobs", page)
                    self.assertIn(b"chat-cancel", page)
                with self.assertRaises(HTTPError) as error:
                    urlopen(root + "/api/status", timeout=5)
                self.assertEqual(error.exception.code, 401)
                request = Request(root + "/api/memory", data=json.dumps({
                    "subject": "system", "predicate": "mode", "value": "test"
                }).encode(), headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(response.status, 201)
                request = Request(root + "/api/memory?q=mode", headers={"Authorization": f"Bearer {token}"})
                with urlopen(request, timeout=5) as response:
                    self.assertIn(b'"value": "test"', response.read())
                request = Request(root + "/api/initiatives", headers={"Authorization": f"Bearer {token}"})
                with urlopen(request, timeout=5) as response:
                    initiative_status = json.loads(response.read())
                    self.assertIn("personality", initiative_status)
                    self.assertIn("interests", initiative_status)
                    self.assertIn("suggestions", initiative_status)
                request = Request(
                    root + "/api/initiatives/interest",
                    data=json.dumps({"label": "privacy-preserving memory", "weight": 0.9}).encode(),
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                )
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(response.status, 201)
                request = Request(root + "/api/personality", headers={"Authorization": f"Bearer {token}"})
                with urlopen(request, timeout=5) as response:
                    profile = json.loads(response.read())
                    self.assertTrue(profile["identity_independent_of_provider"])
                    self.assertFalse(profile["emotion_claims"])
                request = Request(
                    root + "/api/personality/preferences",
                    data=json.dumps({"key": "humor_level", "value": 0.2}).encode(),
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                )
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(json.loads(response.read())["preferences"]["humor_level"], 0.2)
                request = Request(
                    root + "/api/personality/jokes",
                    data=json.dumps({"text": "The error message was technically correct."}).encode(),
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                )
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(response.status, 201)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


class RobotSafetyTests(unittest.TestCase):
    def test_navigation_contract_validates_goals_and_has_no_live_transport(self) -> None:
        with self.assertRaises(ValueError):
            NavigationGoal(float("nan"), 0.0, 0.0)
        with self.assertRaises(ValueError):
            NavigationGoal(0.0, 0.0, 0.0, frame_id=" ")
        transport = UnconfiguredNavigationTransport()
        with self.assertRaisesRegex(RuntimeError, "no goal was sent"):
            transport.send_goal(NavigationGoal(0.0, 0.0, 0.0))

    def test_simulation_startup_stop_velocity_limits_and_watchdog(self) -> None:
        robot = SimulationRobot(max_linear=0.25, watchdog_seconds=0.1)
        self.assertTrue(robot.state().emergency_stop)
        with self.assertRaises(PermissionError):
            robot.enable_motion(False)
        robot.enable_motion(True)
        with self.assertRaises(ValueError):
            robot.command_velocity(1.0, 0.0)
        with self.assertRaises(ValueError):
            robot.command_velocity(float("nan"), 0.0)
        robot.command_velocity(0.1, 0.1)
        time.sleep(0.15)
        stopped = robot.state()
        self.assertTrue(stopped.emergency_stop)
        self.assertEqual(stopped.linear_x, 0.0)
        self.assertIn("watchdog", stopped.safety_reason)

    def test_emergency_stop_is_latched_until_simulation_and_operator_confirmation(self) -> None:
        robot = SimulationRobot()
        with self.assertRaises(PermissionError):
            robot.reset_stop(True, False)
        robot.reset_stop(True, True)
        state = robot.emergency_stop("test")
        self.assertTrue(state.emergency_stop)
        self.assertFalse(state.motion_enabled)

    def test_command_expiry_is_honored_even_when_watchdog_window_is_longer(self) -> None:
        robot = SimulationRobot(watchdog_seconds=1.0)
        robot.enable_motion(True)
        robot.command_velocity(0.1, 0.0, valid_for_seconds=0.05)
        time.sleep(0.08)
        self.assertTrue(robot.state().emergency_stop)


if __name__ == "__main__":
    unittest.main()
