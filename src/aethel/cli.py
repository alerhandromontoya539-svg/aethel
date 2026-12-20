from __future__ import annotations

import argparse
import ctypes
import getpass
import importlib.util
import logging
from logging.handlers import RotatingFileHandler
import os
import platform
import shutil
import signal
import sqlite3
import sys
import unittest
from pathlib import Path

from aethel.agent import AethelAgent
from aethel.config import Settings, default_data_dir
from aethel.evolution import (
    EvolutionEngine,
    EvolutionPolicy,
    GitHubRepositorySource,
    PromotionEvidence,
    PyPIMetadataSource,
    ReleasePointer,
)
from aethel.internal_state import refresh_internal_state
from aethel.local_provider import OpenAICompatibleLocalProvider
from aethel.model_router import ModelRouter
from aethel.planner import GoalPlanner
from aethel.server import create_server
from aethel.speech import FasterWhisperRecognizer, PiperSynthesizer
from aethel.storage import Storage
from aethel.voice_pipeline import VoiceConversation


def _settings(args: argparse.Namespace) -> Settings:
    return Settings(
        data_dir=Path(args.data_dir).expanduser() if args.data_dir else default_data_dir(),
        agent_id=getattr(args, "agent_id", None) or "aethel-primary",
        host=getattr(args, "host", None) or "127.0.0.1",
        port=getattr(args, "port", None) or 8765,
        tls_cert=Path(args.tls_cert) if getattr(args, "tls_cert", None) else None,
        tls_key=Path(args.tls_key) if getattr(args, "tls_key", None) else None,
        allow_lan=bool(getattr(args, "allow_lan", False)),
    )


def _doctor() -> int:
    print(f"Aethel {__import__('aethel').__version__}")
    if os.name == "nt":
        version = sys.getwindowsversion()
        print(f"OS: Windows NT {version.major}.{version.minor}, build {version.build} ({platform.machine()})")
    else:
        print(f"OS: {platform.system()} {platform.release()} ({platform.machine()})")
    print(f"Python: {platform.python_version()}")
    print(f"SQLite runtime: {sqlite3.sqlite_version}")
    print(f"CPU threads visible: {__import__('os').cpu_count() or 'unknown'}")
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            print(f"RAM: {status.ullTotalPhys // (1024**3)} GiB total, {status.ullAvailPhys // (1024**3)} GiB available")
        else:
            print("RAM: unavailable")
    else:
        try:
            import psutil
            print(f"RAM: {psutil.virtual_memory().total // (1024**3)} GiB")
        except ImportError:
            print("RAM: unavailable (optional psutil not installed)")
    try:
        disk_free = shutil.disk_usage(Path.cwd()).free
        print(f"Disk free on project volume: {disk_free // (1024**3)} GiB")
    except OSError:
        print("Disk space: unavailable")
    print("Optional modules:")
    for module in ("cv2", "faster_whisper", "piper", "pydantic_ai", "opentelemetry"):
        print(f"  {module}: {'available' if importlib.util.find_spec(module) else 'not installed'}")
    print("Tools:")
    for tool in ("docker", "wsl", "ros2", "git", "cmake", "node"):
        print(f"  {tool}: {shutil.which(tool) or 'not found on PATH'}")
    print("Data directory: configured (path hidden)")
    print("Model provider: offline; no credentials read")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aethel", description="Aethel local-first assistant")
    parser.add_argument("--data-dir", help="override the local application-data directory")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="inspect runtime availability without changing the system")
    serve = sub.add_parser("serve", help="start the local web application")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--allow-lan", action="store_true")
    serve.add_argument("--tls-cert")
    serve.add_argument("--tls-key")
    serve.add_argument("--no-autonomy", action="store_true")
    serve.add_argument("--disable-public-update-checks", action="store_true", help="keep evolution checks fully offline")
    serve.add_argument(
        "--auto-promote-license",
        action="append",
        default=[],
        metavar="SPDX_ID",
        help="allow automatic promotion for this reviewed license (repeatable; source, sandbox, integrity, and non-sensitive gates still apply)",
    )
    serve.add_argument("--local-model", help="model name for an already-running local OpenAI-compatible server")
    serve.add_argument("--local-url", default="http://127.0.0.1:11434", help="loopback-only local model server URL")

    chat = sub.add_parser("chat", help="send one request through the offline core")
    chat.add_argument("message")
    chat.add_argument("--thread", default="cli")

    sub.add_parser("run-once", help="run at most one persisted, allowlisted internal task")
    resume = sub.add_parser("resume", help="resume a blocked goal by ID")
    resume.add_argument("goal_id")

    token = sub.add_parser("token", help="manage local API tokens")
    token_sub = token.add_subparsers(dest="token_action", required=True)
    token_create = token_sub.add_parser("create")
    token_create.add_argument("label")
    token_sub.add_parser("revoke")

    backup = sub.add_parser("backup", help="create a consistent SQLite backup")
    backup.add_argument("destination")

    voice = sub.add_parser("voice-file", help="transcribe and answer one local audio file")
    voice.add_argument("input_audio")
    voice.add_argument("output_audio")
    voice.add_argument("--asr-model", required=True, help="path to a previously installed local faster-whisper model")
    voice.add_argument("--voice-model", required=True, help="path to a previously installed local Piper voice and .onnx.json config")
    voice.add_argument("--cpu-threads", type=int, default=4)

    sub.add_parser("self-check", help="run the repository's standard-library test suite")
    release = sub.add_parser("release", help="inspect, promote, or roll back a validated versioned release")
    release_sub = release.add_subparsers(dest="release_action", required=True)
    release_sub.add_parser("status", help="show active and previous release pointers")
    promote = release_sub.add_parser("promote", help="atomically select a staged release after all evidence gates pass")
    promote.add_argument("staging_path")
    promote.add_argument("--source-verified", action="store_true")
    promote.add_argument("--integrity-verified", action="store_true")
    promote.add_argument("--license-reviewed", action="store_true")
    promote.add_argument("--license-id", required=True)
    promote.add_argument("--sandbox-verified", action="store_true")
    promote.add_argument("--tests-passed", action="store_true")
    classification = promote.add_mutually_exclusive_group(required=True)
    classification.add_argument("--sensitive-change", action="store_true")
    classification.add_argument("--non-sensitive-change", action="store_true")
    promote.add_argument("--authorize-sensitive-change", action="store_true")
    rollback = release_sub.add_parser("rollback", help="restore the previous validated version")
    rollback.add_argument("--reason", required=True)
    args = parser.parse_args(argv)

    if args.command == "doctor":
        return _doctor()
    if args.command == "self-check":
        tests = Path.cwd() / "tests"
        if not tests.is_dir():
            print("Test directory not found. Run this command from the project checkout.", file=sys.stderr)
            return 2
        suite = unittest.defaultTestLoader.discover(str(tests))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1

    if args.command == "release":
        settings = _settings(args)
        store = Storage(settings.database_path)
        pointer = ReleasePointer(settings.data_dir, store, settings.agent_id)
        if args.release_action == "status":
            print(json.dumps(pointer.current() or {"active": None, "previous": None}, ensure_ascii=False, indent=2))
        elif args.release_action == "rollback":
            print(json.dumps(pointer.rollback(args.reason), ensure_ascii=False, indent=2))
        else:
            evidence = PromotionEvidence(
                source_verified=args.source_verified,
                integrity_verified=args.integrity_verified,
                license_reviewed=args.license_reviewed,
                license_id=args.license_id,
                sandbox_verified=args.sandbox_verified,
                tests_passed=args.tests_passed,
                sensitive_change=not args.non_sensitive_change,
                sensitive_change_authorized=args.authorize_sensitive_change,
            )
            print(json.dumps(pointer.promote(Path(args.staging_path), evidence), ensure_ascii=False, indent=2))
        return 0

    settings = _settings(args)
    storage = Storage(settings.database_path)
    storage.ensure_identity(settings.agent_id)

    if args.command == "chat":
        print(AethelAgent(storage, settings.agent_id).respond(args.message, args.thread)["text"])
        return 0
    if args.command == "run-once":
        planner = GoalPlanner(storage, settings.agent_id)
        from aethel.autonomy import AutonomyEngine
        result = AutonomyEngine(storage, planner, settings.agent_id).run_once()
        print("No pending internal task." if result is None else f"{result.status}: {result.detail}")
        return 0
    if args.command == "resume":
        storage.resume_goal(args.goal_id)
        print("Goal resumed; execution remains limited to the internal allowlist.")
        return 0
    if args.command == "token":
        if args.token_action == "create":
            print("Copy this token now; it is stored only as a hash and cannot be shown again:")
            print(storage.create_auth_token(args.label))
        else:
            raw = getpass.getpass("Token to revoke (input hidden): ")
            storage.revoke_auth_token(raw)
            print("Revocation recorded.")
        return 0
    if args.command == "backup":
        target = storage.backup(args.destination)
        print(f"Backup created: {target}")
        return 0
    if args.command == "voice-file":
        recognizer = FasterWhisperRecognizer(Path(args.asr_model), cpu_threads=args.cpu_threads)
        synthesizer = PiperSynthesizer(Path(args.voice_model))
        turn = VoiceConversation(AethelAgent(storage, settings.agent_id), recognizer, synthesizer).process_file(
            Path(args.input_audio), Path(args.output_audio), thread_id="voice-file"
        )
        print(f"Language: {turn.transcription.language}; latency: {turn.transcription.latency_seconds:.2f}s")
        print(f"Recognized: {turn.transcription.text}")
        print(f"Reply mode: {turn.response_mode}; audio: {turn.audio_output}")
        return 0
    if args.command == "serve":
        settings.validate_server()
        refresh_internal_state(storage, settings.agent_id)
        provider = None
        if args.local_model:
            local_provider = OpenAICompatibleLocalProvider(args.local_url, args.local_model)
            # Groq is intentionally not constructed or enabled by the CLI. A
            # future caller must inject it explicitly and obtain per-call consent.
            provider = ModelRouter(local_provider)
        settings.data_dir.joinpath("logs").mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            settings.data_dir / "logs" / "aethel.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s %(message)s")
        evolution = EvolutionEngine(
            storage,
            settings.agent_id,
            project_root=Path(__file__).resolve().parents[2],
            data_dir=settings.data_dir,
            version_source=None if args.disable_public_update_checks else PyPIMetadataSource(),
            technology_source=None if args.disable_public_update_checks else GitHubRepositorySource(),
            policy=EvolutionPolicy(approved_license_ids=set(args.auto_promote_license)),
        )
        agent = AethelAgent(storage, settings.agent_id, provider=provider, evolution=evolution)
        server = create_server(settings, storage, provider, agent)
        if not args.no_autonomy:
            agent.autonomy.start()
        scheme = "https" if settings.tls_cert else "http"
        print(f"Aethel listening on {scheme}://{settings.host}:{settings.port}")
        print("API access requires a bearer token. Press Ctrl+C to stop.")
        try:
            server.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            pass
        finally:
            agent.autonomy.stop()
            server.shutdown()
            server.server_close()
        return 0
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
