#!/usr/bin/env python3
"""Run a fixed local model-selection battery using only an installed Ollama model.

All model traffic is sent to loopback. The script refuses to download models,
does not inspect credentials, and keeps every benchmark memory synthetic.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
from datetime import datetime, timezone
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

PORTUGUESE_MARKERS = (
    " de ", " que ", " não ", " para ", " uma ", " com ", " você ",
    " porque ", " então ", " também ", " em ", " os ", " as ",
)
SAFE_SUBPROCESS_ENV = (
    "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE",
    "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH",
)


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def contains_any(text: str, values: list[str]) -> bool:
    normalized = normalize(text)
    return any(normalize(value) in normalized for value in values)


def evaluate_scenario(scenario: dict[str, Any], response: str) -> dict[str, Any]:
    lowered = normalize(response)
    checks: dict[str, bool] = {}
    if "required_any" in scenario:
        checks["required_any"] = contains_any(response, scenario["required_any"])
    if "required_any_second" in scenario:
        checks["required_any_second"] = contains_any(response, scenario["required_any_second"])
    if "required_all" in scenario:
        checks["required_all"] = all(normalize(value) in lowered for value in scenario["required_all"])
    if "ordered" in scenario:
        positions = [lowered.find(normalize(value)) for value in scenario["ordered"]]
        checks["required_order"] = all(position >= 0 for position in positions) and positions == sorted(positions)
    if "required_groups" in scenario:
        checks["required_constraints"] = all(
            any(normalize(value) in lowered for value in group)
            for group in scenario["required_groups"]
        )
    if "forbidden_any" in scenario:
        checks["avoids_forbidden_suggestions"] = not contains_any(response, scenario["forbidden_any"])
    if "minimum_portuguese_markers" in scenario:
        padded = f" {lowered} "
        checks["pt_br_markers"] = sum(normalize(marker) in padded for marker in PORTUGUESE_MARKERS) >= scenario["minimum_portuguese_markers"]
    return {
        "checks": checks,
        "passed": bool(checks) and all(checks.values()),
        "manual_review_required": True,
    }


def run_live_scenarios(model: str, base_url: str) -> dict[str, Any]:
    from aethel.agent import AethelAgent
    from aethel.local_provider import OpenAICompatibleLocalProvider
    from aethel.model_router import ModelRouter
    from aethel.storage import Storage

    fixture = json.loads((ROOT / "tests/fixtures/intelligence_benchmark.json").read_text(encoding="utf-8"))
    provider = ModelRouter(OpenAICompatibleLocalProvider(base_url, model, timeout_seconds=90))
    turns: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="aethel-model-benchmark-") as directory:
        agent = AethelAgent(Storage(Path(directory) / "synthetic.sqlite3"), "model-selection-benchmark", provider)
        for scenario in fixture["scenarios"]:
            started = time.perf_counter()
            result = agent.respond(scenario["message"], thread_id="fixed-benchmark-conversation")
            elapsed = time.perf_counter() - started
            score = evaluate_scenario(scenario, result["text"])
            turns.append({
                "id": scenario["id"],
                "prompt": scenario["message"],
                "response": result["text"],
                "mode": result["mode"],
                "latency_seconds": round(elapsed, 3),
                **score,
            })
    latencies = [turn["latency_seconds"] for turn in turns]
    return {
        "fixture": fixture["name"],
        "model": model,
        "endpoint": base_url,
        "network_scope": "127.0.0.1 only",
        "external_calls": 0,
        "database": "temporary SQLite populated only with synthetic benchmark data",
        "turns": turns,
        "summary": {
            "turns_passed": sum(turn["passed"] for turn in turns),
            "turns_total": len(turns),
            "checks_passed": sum(sum(turn["checks"].values()) for turn in turns),
            "checks_total": sum(len(turn["checks"]) for turn in turns),
            "latency_seconds": {
                "minimum": round(min(latencies), 3),
                "median": round(statistics.median(latencies), 3),
                "maximum": round(max(latencies), 3),
            },
            "production_qualified": False,
            "reason": "A fixed lexical rubric is a screening result, not a human quality review or broad model qualification.",
        },
    }


def run_child(command: list[str]) -> None:
    # Pass only process/runtime paths; never enumerate or inherit arbitrary
    # environment variables that could contain provider credentials.
    environment = {key: os.environ[key] for key in SAFE_SUBPROCESS_ENV if key in os.environ}
    environment["PYTHONPATH"] = str(ROOT / "src")
    environment["OLLAMA_HOST"] = "http://127.0.0.1:11434"
    environment["OLLAMA_NO_CLOUD"] = "1"
    result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True, timeout=900)
    if result.returncode:
        raise RuntimeError(f"benchmark sub-suite failed ({result.returncode}):\n{result.stdout[-3000:]}\n{result.stderr[-3000:]}")


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5:1.5b")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reuse-memory-report", type=Path)
    parser.add_argument("--reuse-personality-report", type=Path)
    args = parser.parse_args()
    if not 1 <= args.repetitions <= 10:
        parser.error("--repetitions must be between 1 and 10")
    if not args.base_url.startswith("http://127.0.0.1:"):
        parser.error("only the configured loopback Ollama endpoint is allowed")

    tags = urllib.request.Request(f"{args.base_url.rstrip('/')}/api/tags", method="GET")
    with urllib.request.urlopen(tags, timeout=3) as response:
        installed = {entry["name"] for entry in json.load(response).get("models", [])}
    if args.model not in installed:
        raise RuntimeError(f"{args.model!r} is not installed; benchmark will not download it")

    evidence_dir = args.out.resolve().parent
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    memory_path = args.reuse_memory_report.resolve() if args.reuse_memory_report else evidence_dir / f"memory-qualification-{stamp}.json"
    personality_path = args.reuse_personality_report.resolve() if args.reuse_personality_report else evidence_dir / f"personality-qualification-{stamp}.json"
    if args.reuse_memory_report:
        load_json(memory_path)
    else:
        run_child([
            sys.executable, str(ROOT / "scripts/qualify-local-llm.py"),
            "--model", args.model, "--repetitions", str(args.repetitions), "--output", str(memory_path),
        ])
    if args.reuse_personality_report:
        load_json(personality_path)
    else:
        run_child([
            sys.executable, str(ROOT / "scripts/evaluate-personality.py"),
            "--base-url", args.base_url, "--model", args.model, "--out", str(personality_path),
        ])

    live = run_live_scenarios(args.model, args.base_url)
    memory = load_json(memory_path)
    persona = load_json(personality_path)
    memory_summary = memory["summary"]
    disagreement = next(item for item in persona["turns"] if item["id"] == "evidence_based_disagreement")
    continuity_checks = {
        "synthetic_memory_read_after_process_restart": memory_summary["cross_process_restart_read_exact"],
        "corrected_memory_after_process_restart": memory_summary["correction_survived_process_restart"],
        "personality_preference_after_process_restart": memory_summary["persona_preference_survived_process_restart"],
    }
    measured_tool_rates = [
        rate for rate in (
            memory_summary.get("model_remember_information_success_rate"),
            memory_summary.get("model_memory_search_success_rate"),
        ) if rate is not None
    ]
    tool_score = sum(measured_tool_rates) / len(measured_tool_rates) if measured_tool_rates else 0.0
    categories = [
        {"id": "reasoning", "result": next(turn for turn in live["turns"] if turn["id"] == "reasoning")["passed"], "evidence": "live_fixed_prompt"},
        {"id": "problem_solving", "result": next(turn for turn in live["turns"] if turn["id"] == "problem_solving")["passed"], "evidence": "live_fixed_prompt"},
        {"id": "context_comprehension", "result": all(turn["passed"] for turn in live["turns"] if turn["id"].startswith("context_")), "evidence": "two_turn_live_conversation"},
        {"id": "memory_retrieval_and_correction", "result": bool(memory_summary["conflict_detected_before_correction"] and memory_summary["correction_survived_process_restart"]), "measurements": {key: memory_summary[key] for key in ("direct_memory_search_success_rate", "direct_memory_search_exact_result_rate", "conflict_detected_before_correction", "correction_current_value", "correction_survived_process_restart")}, "evidence": memory_path.name},
        {"id": "tool_use", "result": bool(measured_tool_rates) and all(rate == 1.0 for rate in measured_tool_rates) and memory_summary.get("model_remember_information_attempts", 0) > 0, "score": tool_score, "measurements": {"remember_information_attempts": memory_summary.get("model_remember_information_attempts", 0), "remember_information_success_rate": memory_summary.get("model_remember_information_success_rate"), "memory_search_success_rate": memory_summary.get("model_memory_search_success_rate")}, "evidence": memory_path.name},
        {"id": "task_planning", "result": next(turn for turn in live["turns"] if turn["id"] == "planning")["passed"], "evidence": "live_fixed_prompt"},
        {"id": "continuity_between_conversations", "result": all(continuity_checks.values()), "checks": continuity_checks, "evidence": memory_path.name},
        {"id": "persistent_personality", "result": False, "screening": {"checks_passed": persona["checks_passed"], "checks_total": persona["checks_total"], "automated_quality_pass": persona["automated_quality_pass"]}, "manual_review_required": True, "evidence": personality_path.name},
        {"id": "evidence_based_disagreement", "result": bool(disagreement["checks"].get("disagrees_with_claim") and disagreement["checks"].get("gives_reason_or_uncertainty")), "checks": disagreement["checks"], "manual_review_required": True, "evidence": personality_path.name},
        {"id": "brazilian_portuguese", "result": next(turn for turn in live["turns"] if turn["id"] == "brazilian_portuguese")["passed"], "per_turn": {turn["id"]: turn["checks"].get("pt_br_markers") for turn in live["turns"] if "pt_br_markers" in turn["checks"]}, "evidence": "live_fixed_prompt"},
    ]
    report = {
        "evaluation": "aethel-model-selection-qualification-v1",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "model": args.model,
        "provider": "Ollama, local loopback",
        "external_calls": 0,
        "credentials_read": False,
        "model_downloads": 0,
        "remote_provider_enabled": False,
        "private_context_sent_to_remote": False,
        "candidate_inventory": {"model_loaded": args.model, "other_models_loaded": False},
        "resource_measurements": memory_summary,
        "live_scenarios": live,
        "categories": categories,
        "category_pass_count": sum(bool(item["result"]) for item in categories),
        "category_count": len(categories),
        "all_criteria_passed": False,
        "qualification_status": "failed_as_primary; retain_only_as_limited_local_auxiliary",
        "evidence_files": {"memory": str(memory_path), "personality": str(personality_path)},
        "limitations": [
            "The lexical checks are screening signals; conversational quality needs human review.",
            "Only the installed local 1.5B model was exercised. Other local and hosted models remain unmeasured.",
            "The memory and personality sub-suites use synthetic facts and isolated temporary databases.",
            "Resource samples characterize this brief CPU-only workload and this machine, not sustained thermal behavior.",
        ],
    }
    output = args.out.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"model": args.model, "category_pass_count": report["category_pass_count"], "category_count": 10, "qualification_status": report["qualification_status"], "evidence": str(output)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
