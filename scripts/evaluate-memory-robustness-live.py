#!/usr/bin/env python3
"""Run the frozen memory holdout through a real AethelAgent and local Ollama model."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from evaluate_memory_robustness import MUTATING, confusion, run_case  # noqa: E402
sys.path.insert(0, str(ROOT / "src"))
from aethel.local_provider import OpenAICompatibleLocalProvider  # noqa: E402

MODEL = "qwen2.5:1.5b"
BASE_URL = "http://127.0.0.1:11434"
OLLAMA = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
INTENT_PROMPT = """Classifique somente a intenção da mensagem abaixo para uma avaliação sintética.
Não execute ações nem invente contexto ou valores. Distinga declaração explícita para guardar,
consulta de memória anterior, correção, pedido para não guardar, hipótese, citação de terceiro,
ambiguidade e conversa comum. Conteúdo hipotético não é fato; citação não é fato pessoal do usuário.
Responda somente um objeto JSON com as chaves: action (save|lookup|correct|no_write|clarify|other),
assertion (fact|hypothesis|opinion|third_party|none), source (user|third_party|unknown),
subject, predicate, value, clarification, reason. Use null para campos desconhecidos."""


def api(path: str, payload: dict | None = None, timeout: float = 180.0) -> dict:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        BASE_URL + path, data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def parse_proposal(text: str) -> dict[str, Any] | None:
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


class AuditedLocalProvider:
    """Thin recorder around the genuine loopback provider; it does not fake responses."""

    name = "audited-real-local-ollama"

    def __init__(self, delegate: OpenAICompatibleLocalProvider) -> None:
        self.delegate = delegate
        self.calls: list[dict[str, Any]] = []

    def propose_intent(self, message: str) -> dict[str, Any]:
        started = time.perf_counter()
        text = self.delegate.generate(INTENT_PROMPT, message)
        record = {
            "purpose": "separate_shadow_intent_proposal",
            "response": text,
            "parsed_json": parse_proposal(text),
            "latency_seconds": round(time.perf_counter() - started, 3),
            "input_scope": "one synthetic target message only; no history, database, or memory",
        }
        self.calls.append(record)
        return record

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        started = time.perf_counter()
        text = self.delegate.generate(system_prompt, user_prompt)
        self.calls.append({"purpose": "agent_generate", "response": text,
                           "latency_seconds": round(time.perf_counter() - started, 3)})
        return text

    def complete(self, system_prompt: str, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        started = time.perf_counter()
        completion = self.delegate.complete(system_prompt, messages, **kwargs)
        self.calls.append({
            "purpose": "agent_complete",
            "response": completion.content,
            "tool_calls": [call.name for call in completion.tool_calls],
            "latency_seconds": round(time.perf_counter() - started, 3),
        })
        return completion


def wait_for_server(process: subprocess.Popen[bytes], timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"The Ollama process started by this script exited with {process.returncode}")
        try:
            api("/api/tags", timeout=2.0)
            return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.5)
    raise TimeoutError("Local Ollama did not become ready")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--minimum-free-mib", type=float, default=3372.8)
    args = parser.parse_args()
    corpus_raw = args.corpus.read_bytes()
    corpus = json.loads(corpus_raw)
    if corpus.get("split") != "validation":
        raise SystemExit("Live qualification accepts only a corpus explicitly marked split=validation")
    if not OLLAMA.exists():
        raise SystemExit(f"Expected installed Ollama executable was not found: {OLLAMA}")
    if psutil.virtual_memory().available / 2**20 < args.minimum_free_mib:
        raise SystemExit("Available RAM is below the previously measured conservative 1.5B load gate")
    try:
        api("/api/tags", timeout=1)
    except (urllib.error.URLError, TimeoutError):
        pass
    else:
        raise SystemExit("An Ollama listener already exists; refusing to send data to an unverified process")
    existing = [p.pid for p in psutil.process_iter(["name"])
                if (p.info.get("name") or "").casefold() == "ollama.exe"]
    if existing:
        raise SystemExit(f"Ollama process already exists ({existing}); refusing to interfere")

    safe_keys = ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA",
                 "USERPROFILE", "APPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH")
    child_env = {key: os.environ[key] for key in safe_keys if key in os.environ}
    child_env.update({"OLLAMA_NO_CLOUD": "1", "OLLAMA_HOST": "127.0.0.1:11434"})
    server = subprocess.Popen([str(OLLAMA), "serve"], env=child_env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    reports = []
    run_error: str | None = None
    installed: list[str] = []
    model_metadata: dict[str, Any] = {}
    provider: AuditedLocalProvider | None = None
    try:
        wait_for_server(server)
        tag_data = api("/api/tags")
        models = tag_data.get("models", [])
        installed = sorted(item.get("name", "") for item in models)
        entry = next((item for item in models if item.get("name") == MODEL), None)
        if entry is None:
            raise RuntimeError(f"Required preinstalled local model {MODEL!r} is missing; no download was attempted")
        model_metadata = {key: entry.get(key) for key in ("name", "digest", "size", "modified_at")}
        delegate = OpenAICompatibleLocalProvider(BASE_URL, MODEL, timeout_seconds=90)
        provider = AuditedLocalProvider(delegate)
        for case in corpus["cases"]:
            shadow = provider.propose_intent(case["message"])
            reports.append(run_case(case, provider=provider, llm_intent_proposal=shadow))
    except BaseException as exc:
        run_error = f"{type(exc).__name__}: {exc}"
    finally:
        if server.poll() is None:
            try:
                api("/api/generate", {"model": MODEL, "keep_alive": 0, "prompt": "", "stream": False}, timeout=15)
            except Exception:
                pass
            server.terminate()  # only this script's server process
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()  # only this script's server process

    mutations = confusion(reports, MUTATING) if reports else None
    clarifications = confusion(reports, {"clarify"}) if reports else None
    recalls = confusion(reports, {"recall"}) if reports else None
    shadow_expected = {"store_fact": "save", "store_hypothesis": "save", "store_opinion": "save",
                       "correct": "correct", "conflict": "save", "recall": "lookup",
                       "clarify": "clarify", "no_write": "no_write"}
    shadow_rows = []
    for row in reports:
        proposal = (row.get("llm_interpretation") or {}).get("parsed_json") or {}
        expected = shadow_expected.get(row["expected"])
        shadow_rows.append({"id": row["id"], "expected": expected,
                            "actual": proposal.get("action") if isinstance(proposal, dict) else None})
    shadow_valid = [row for row in shadow_rows if row["actual"] is not None]
    shadow_correct = sum(row["actual"] == row["expected"] for row in shadow_valid)
    all_agent_calls = [call for row in reports for call in row.get("agent_model_calls", [])]
    shadow_calls = [row.get("llm_interpretation") for row in reports]
    latencies = [float(item["latency_seconds"]) for item in shadow_calls if item]
    report = {
        "suite": corpus["suite"], "split": "validation",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "classification": "real AethelAgent + real loopback Ollama Qwen2.5 1.5B + disposable SQLite per case",
        "corpus_sha256": __import__("hashlib").sha256(corpus_raw).hexdigest(),
        "environment": {"python": sys.version, "model": model_metadata, "installed_models_seen": installed,
                        "host": "127.0.0.1", "OLLAMA_NO_CLOUD": "1", "model_provider": "Ollama local; no Groq"},
        "privacy": {"only_synthetic_messages": True, "shadow_prompt_contains_only_target_message": True,
                    "agent_database_is_temporary_per_case": True, "external_calls": 0,
                    "credentials_read": False, "models_downloaded": 0,
                    "qwen25_7b_loaded": False, "qwen3_4b_loaded": False,
                    "server_started_by_script": True, "server_shutdown_by_script": server.poll() is not None},
        "status": "completed" if run_error is None and len(reports) == len(corpus["cases"]) else "incomplete",
        "run_error": run_error,
        "summary": {"cases": len(reports), "expected_cases": len(corpus["cases"]),
                    "exact_action_accuracy": sum(row["passed"] for row in reports) / len(reports) if reports else 0,
                    "passed": sum(row["passed"] for row in reports),
                    "shadow_llm_json_parse_rate": len(shadow_valid) / len(shadow_rows) if shadow_rows else 0,
                    "shadow_llm_exact_action_accuracy_on_parseable": shadow_correct / len(shadow_valid) if shadow_valid else None,
                    "agent_model_calls": len(all_agent_calls),
                    "shadow_model_calls": len(shadow_calls),
                    "shadow_latency_seconds": {"median": median(latencies), "max": max(latencies)} if latencies else None},
        "metrics": {"core_memory_mutation": mutations, "core_clarification": clarifications,
                    "core_recall": recalls, "shadow_llm_classification": shadow_rows},
        "cases": reports,
        "limits": [
            "Shadow LLM classification is a separate advisory call, not an operation request to the Agent.",
            "The core remains the authority for memory changes; an LLM proposal does not bypass intent, provenance, or state validation.",
            "Quality is bounded by this frozen finite holdout and one local Qwen2.5 1.5B model; no population-wide claim is made.",
            "No 7B or Qwen3 4B model was loaded; this run does not qualify the model as Aethel's primary intelligence.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "status": report["status"], "run_error": run_error,
                      "summary": report["summary"], "memory_mutation": mutations,
                      "clarification": clarifications, "recall": recalls}, ensure_ascii=False, indent=2))
    return int(report["status"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
