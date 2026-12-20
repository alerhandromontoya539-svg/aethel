#!/usr/bin/env python3
"""Evaluate the deterministic memory-intent parser against a fixed reviewed corpus."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aethel.agent import AethelAgent  # noqa: E402


def confusion(rows: list[dict[str, object]], expected: str, actual: str) -> dict[str, object]:
    tp = fp = tn = fn = 0
    errors: list[dict[str, str]] = []
    for row in rows:
        wanted = bool(row[expected])
        observed = bool(row[actual])
        if wanted and observed:
            tp += 1
        elif observed:
            fp += 1
        elif wanted:
            fn += 1
        else:
            tn += 1
        if wanted != observed:
            errors.append({"id": str(row["id"]), "expected": str(wanted), "actual": str(observed)})
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "accuracy": (tp + tn) / len(rows), "errors": errors}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", type=Path, default=ROOT / "tests/fixtures/memory_intent_cases.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw = args.fixture.read_bytes()
    fixture = json.loads(raw)
    rows: list[dict[str, object]] = []
    for case in fixture["cases"]:
        text = case["text"]
        correction = AethelAgent._explicit_memory_correction(text)
        row = dict(case)
        row["actual_save"] = AethelAgent._explicit_memory_note(text) is not None
        row["actual_lookup"] = AethelAgent._is_explicit_memory_lookup(text)
        row["actual_correction"] = AethelAgent._is_explicit_memory_correction(text)
        if case["correction"]:
            row["actual_correction_parse"] = correction is not None
        rows.append(row)
    correction_cases = [row for row in rows if row["correction"]]
    report = {
        "suite": fixture["suite"],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "classification": "deterministic parser evaluation on a fixed reviewed fixture; no LLM, network, database, or credentials",
        "environment": {"python": platform.python_version(), "platform": platform.platform()},
        "fixture_sha256": hashlib.sha256(raw).hexdigest(),
        "case_count": len(rows),
        "metrics": {
            "save_intent": confusion(rows, "save", "actual_save"),
            "memory_lookup": confusion(rows, "lookup", "actual_lookup"),
            "correction_intent": confusion(rows, "correction", "actual_correction"),
            "correction_parse": confusion(correction_cases, "correction_parse", "actual_correction_parse"),
        },
        "cases": rows,
        "limits": [
            "Fixture results characterize only these hand-reviewed phrases; they are not population accuracy.",
            "Natural-language interpretations here are deterministic rules, not an LLM evaluation.",
            "Core persistence, ambiguity, corrections, and conflict behavior are covered separately by unit/integration tests.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "case_count": len(rows), "metrics": report["metrics"]}, ensure_ascii=False, indent=2))
    return int(any(report["metrics"][key]["fp"] or report["metrics"][key]["fn"] for key in report["metrics"]))


if __name__ == "__main__":
    raise SystemExit(main())
