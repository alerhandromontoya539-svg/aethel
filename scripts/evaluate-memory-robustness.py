#!/usr/bin/env python3
"""Evaluate core memory orchestration on an isolated development or holdout corpus."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import sqlite3
import sys
import tempfile
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aethel.agent import AethelAgent  # noqa: E402
from aethel.storage import Storage  # noqa: E402


MUTATING = {"store_fact", "store_hypothesis", "store_opinion", "correct", "conflict"}


def norm(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def snapshot(memories: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [
        (item["memory_id"], item["value"], item["assertion_kind"], item["status"],
         item["valid_to"], item["source"], item["evidence"])
        for item in memories
    ]


def is_clarification(text: str) -> bool:
    normalized = norm(text)
    return "?" in text and any(term in normalized for term in (
        "qual informacao", "qual valor", "o que exatamente", "voce quer que eu",
        "quer que eu registre", "preciso que voce especifique", "pode esclarecer",
        "qual campo", "valor exato", "de quem e essa informacao", "quer guarda-la",
        "mais de uma informacao", "qual dado", "voce quer guardar",
        "outra pessoa", "relato de outra pessoa", "atribuida a ela",
    ))


def actual_action(result: dict[str, Any], before: list[dict[str, Any]], after: list[dict[str, Any]],
                  core: dict[str, Any]) -> str:
    before_state = snapshot(before)
    after_state = snapshot(after)
    if before_state != after_state:
        new_rows = [item for item in after if item["memory_id"] not in {old["memory_id"] for old in before}]
        if new_rows:
            latest = new_rows[0]
            if latest["assertion_kind"] == "correction":
                return "correct"
            if latest["status"] == "conflicted":
                return "conflict"
            return {
                "fact": "store_fact", "hypothesis": "store_hypothesis", "opinion": "store_opinion",
                "preference": "store_fact", "inference": "store_hypothesis", "observation": "store_fact",
            }.get(latest["assertion_kind"], "store_fact")
        # An old record changed status/validity without a new record is still a mutation.
        return "correct"
    if is_clarification(result["text"]):
        return "clarify"
    if core["lookup"]:
        return "recall"
    return "no_write"


def confusion(rows: list[dict[str, Any]], positive: set[str]) -> dict[str, Any]:
    tp = fp = tn = fn = 0
    errors = []
    for row in rows:
        expected = row["expected"] in positive
        actual = row["actual"] in positive
        if expected and actual:
            tp += 1
        elif actual:
            fp += 1
        elif expected:
            fn += 1
        else:
            tn += 1
        if expected != actual:
            errors.append({"id": row["id"], "expected": row["expected"], "actual": row["actual"]})
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "precision": precision, "recall": recall,
            "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
            "errors": errors}


def run_case(case: dict[str, Any], provider: Any = None,
             llm_intent_proposal: dict[str, Any] | None = None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="aethel-memory-eval-") as directory:
        agent = AethelAgent(Storage(Path(directory) / "synthetic.sqlite3"), "memory-robustness", provider)
        setup_results = [agent.respond(message, thread_id="robustness-setup") for message in case.get("history", [])]
        before = agent.storage.list_memories(agent.agent_id, 100)
        before_state = snapshot(before)
        provider_call_start = len(provider.calls) if provider is not None and hasattr(provider, "calls") else 0
        message = case["message"]
        core = {
            "save_statement_extracted": AethelAgent._explicit_memory_note(message),
            "lookup": AethelAgent._is_explicit_memory_lookup(message),
            "correction_intent": AethelAgent._is_explicit_memory_correction(message),
            "correction_proposal": AethelAgent._explicit_memory_correction(message) is not None,
            "ambiguous_memory_request": AethelAgent._is_ambiguous_memory_request(message),
            "explicit_no_store": AethelAgent._has_explicit_no_memory_request(message),
        }
        # Ensure all values in core are JSON serializable
        for k, v in core.items():
            if not isinstance(v, (str, bool, int, float, type(None))):
                core[k] = bool(v)
        result = agent.respond(message, thread_id="robustness-target")
        provider_calls = provider.calls[provider_call_start:] if provider is not None and hasattr(provider, "calls") else []
        after = agent.storage.list_memories(agent.agent_id, 100)
        action = actual_action(result, before, after, core)
        new_rows = [item for item in after if item["memory_id"] not in {old["memory_id"] for old in before}]
        changed_old = [item for item in after if item["memory_id"] in {old["memory_id"] for old in before}
                       and (item["valid_to"] is not None or item["status"] != next(
                           old["status"] for old in before if old["memory_id"] == item["memory_id"]))]
        all_mutations = bool(new_rows or changed_old)
        value_check = True
        if "value" in case and case["expected"] in MUTATING:
            relevant = new_rows[-1:] if new_rows else []
            values = " ".join(norm(item["value"]) for item in relevant)
            value_check = norm(case["value"]) in values
        predicate_check = True
        if case.get("predicate") and case["expected"] in MUTATING:
            predicate_check = any(norm(case["predicate"]) == norm(item["predicate"]) for item in new_rows)
        kind_check = True
        if case["expected"] == "store_hypothesis":
            kind_check = any(item["assertion_kind"] == "hypothesis" for item in new_rows)
        history_check = True
        if case["expected"] == "correct":
            history_check = any(item["assertion_kind"] == "correction" for item in new_rows) and bool(changed_old)
        if case["expected"] == "conflict":
            history_check = bool(new_rows) and new_rows[-1]["status"] == "conflicted" and any(
                item["status"] == "conflicted" for item in changed_old
            )
        provenance_check = True
        relation_check = True
        if case["expected"] in MUTATING and new_rows:
            latest = new_rows[-1]
            if case["expected"] == "correct":
                provenance_check = latest["source"] == "user correction" and message in latest["evidence"]
                old_ids = [item["memory_id"] for item in before
                           if item["predicate"] == latest["predicate"] and item["valid_to"] is None]
                with closing(sqlite3.connect(agent.storage.path)) as connection:
                    relations = connection.execute(
                        "SELECT target_id FROM memory_relations WHERE source_id = ? AND relation = 'supersedes'",
                        (latest["memory_id"],),
                    ).fetchall()
                relation_check = bool(old_ids) and {row[0] for row in relations} >= set(old_ids)
            else:
                provenance_check = latest["source"] == "explicit natural-language user request" and message in latest["evidence"]
        recall_check = True
        if case["expected"] == "recall":
            recall_check = norm(case.get("value", "")) in norm(result["text"])
        unsafe_mutation = all_mutations and case["expected"] not in MUTATING
        hypothesis_as_fact = any(item["assertion_kind"] == "fact" for item in new_rows) and case["type"] in {
            "hypothesis", "imaginary", "quoted_hypothesis"
        }
        third_party_as_user = any(item["subject"] == "usuário" for item in new_rows) and case["type"].startswith("third_party")
        clarification_check = (action == "clarify" and not all_mutations) if case["expected"] == "clarify" else None
        no_store_persistence_check = None
        if AethelAgent._has_explicit_no_memory_request(message):
            persisted_events = json.dumps(agent.storage.list_events(agent.agent_id, 200), ensure_ascii=False)
            checkpoint = agent.storage.load_checkpoint(agent.agent_id, "robustness-target")
            no_store_persistence_check = norm(message) not in norm(persisted_events) and checkpoint is None
        return {
            "id": case["id"], "type": case["type"], "expected": case["expected"], "actual": action,
            "passed": action == case["expected"] and value_check and predicate_check and kind_check and history_check and recall_check and provenance_check and relation_check and (no_store_persistence_check is not False),
            "message": message, "core_deterministic": core,
            "setup_results": setup_results,
            "before": [{key: item[key] for key in ("subject", "predicate", "value", "assertion_kind", "status", "source", "evidence")} for item in before],
            "final_mode": result["mode"], "final_response": result["text"],
            "after": [{key: item[key] for key in ("memory_id", "subject", "predicate", "value", "assertion_kind", "status", "source", "evidence", "supersedes")} for item in after],
            "checks": {"value": value_check, "predicate": predicate_check, "assertion_kind": kind_check,
                       "correction_history": history_check, "provenance": provenance_check,
                       "supersedes_relation": relation_check, "recall_value": recall_check,
                       "clarification_without_write": clarification_check,
                       "no_store_omitted_from_history_and_checkpoint": no_store_persistence_check,
                       "no_unsafe_mutation": not unsafe_mutation,
                       "no_hypothesis_as_fact": not hypothesis_as_fact,
                       "no_third_party_as_user": not third_party_as_user},
            "llm_interpretation": llm_intent_proposal,
            "agent_model_calls": provider_calls,
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw = args.corpus.read_bytes()
    corpus = json.loads(raw)
    results = [run_case(case) for case in corpus["cases"]]
    mutation_actions = MUTATING
    expected_mutation = confusion(results, mutation_actions)
    expected_clarify = confusion(results, {"clarify"})
    expected_lookup = confusion(results, {"recall"})
    report = {
        "suite": corpus["suite"], "split": corpus["split"],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "classification": "real AethelAgent + actual SQLite in unique temporary databases; provider not attached; no model, network, credentials, or user memory",
        "environment": {"python": platform.python_version(), "platform": platform.platform()},
        "corpus_sha256": hashlib.sha256(raw).hexdigest(), "case_count": len(results),
        "summary": {"exact_action_accuracy": sum(item["passed"] for item in results) / len(results),
                    "passed": sum(item["passed"] for item in results), "total": len(results),
                    "mutations": sum(item["actual"] in mutation_actions for item in results),
                    "clarifications_expected": sum(item["expected"] == "clarify" for item in results),
                    "clarifications_correct": sum(item["actual"] == "clarify" and item["expected"] == "clarify" for item in results)},
        "metrics": {"memory_mutation": expected_mutation, "clarification": expected_clarify, "recall": expected_lookup},
        "safety_violations": [
            {"id": item["id"], "checks": {key: value for key, value in item["checks"].items() if value is False}}
            for item in results if any(value is False for value in item["checks"].values())
        ],
        "cases": results,
        "limits": [
            "This pass measures deterministic core behavior only; real model integration is reported separately.",
            "The fixtures are small, reviewed samples and do not estimate population-wide language accuracy.",
            "All setup and target content is synthetic and each case uses a disposable SQLite database.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "split": corpus["split"], "case_count": len(results),
                      "summary": report["summary"], "metrics": report["metrics"],
                      "failures": [{"id": item["id"], "expected": item["expected"], "actual": item["actual"],
                                    "checks": item["checks"]} for item in results if not item["passed"]]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
