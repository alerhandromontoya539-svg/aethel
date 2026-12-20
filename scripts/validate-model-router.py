#!/usr/bin/env python3
"""Validate one real Ollama selection/execution; never probes a remote provider."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aethel.local_provider import OpenAICompatibleLocalProvider
from aethel.model_router import ModelRouter


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="qwen2.5:1.5b")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    router = ModelRouter(OpenAICompatibleLocalProvider(args.base_url, args.model, timeout_seconds=90))
    prompt = "Responda em português: quantos lados tem um triângulo?"
    decision = router.select(prompt, is_private=False)
    started = time.perf_counter()
    response = router.generate_public(prompt, remote_consent=False)
    elapsed = time.perf_counter() - started
    complex_prompt = "Compare duas arquiteturas e avalie os trade-offs em um plano passo a passo."
    protected = router.select(
        complex_prompt,
        is_private=True,
        has_context=True,
        has_tools=True,
        remote_consent=True,
    )
    report = {
        "router_status": "incomplete",
        "local_real_selection": {
            "complexity": decision.complexity.value,
            "provider_selected": decision.provider,
            "provider_executed": args.model,
            "response_received": bool(response.strip()),
            "response": response.strip(),
            "latency_seconds": round(elapsed, 3),
        },
        "private_complex_request": {
            "complexity": protected.complexity.value,
            "provider_selected": protected.provider,
            "remote": protected.remote,
            "reason": protected.reason,
        },
        "remote_provider": {
            "status": "not_configured_or_enabled",
            "selection_and_execution": "not_run",
            "reason": "No credential, cloud request, account access, or external-provider authorization was used.",
        },
        "external_calls": 0,
        "model_downloads": 0,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "router_status": report["router_status"],
        "provider_selected": decision.provider,
        "response_received": bool(response.strip()),
        "latency_seconds": round(elapsed, 3),
        "private_complex_route": protected.provider,
        "external_calls": 0,
    }, ensure_ascii=False, indent=2))
    print(f"Evidence: {args.out}")
    return 0 if response.strip() and decision.provider == router.local_provider.name and protected.remote is False else 1


if __name__ == "__main__":
    raise SystemExit(main())
