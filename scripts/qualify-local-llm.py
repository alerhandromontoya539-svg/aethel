from __future__ import annotations

"""Reproducible, local-only qualification for an already installed Ollama model.

The parent launches fresh Python processes for every persistence phase and samples
the Ollama process group. It never installs models, reads credentials, or contacts
non-loopback addresses.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
SAFE_SUBPROCESS_ENV = (
    "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE",
    "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH",
)


class MeasuringLocalProvider:
    name = "local-openai-compatible"

    def __init__(self, model: str) -> None:
        from aethel.local_provider import OpenAICompatibleLocalProvider

        self.provider = OpenAICompatibleLocalProvider(
            "http://127.0.0.1:11434", model, timeout_seconds=90
        )
        self.calls: list[dict[str, Any]] = []
        self.prompts: list[str] = []

    def complete(self, *args: Any, **kwargs: Any) -> Any:
        if args and isinstance(args[0], str):
            self.prompts.append(args[0])
        elif isinstance(kwargs.get("system_prompt"), str):
            self.prompts.append(kwargs["system_prompt"])
        result = self.provider.complete(*args, **kwargs)
        self.calls.append({
            "latency_seconds": round(result.latency_seconds, 3),
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "tool_names": [call.name for call in result.tool_calls],
            "tool_arguments": [call.arguments for call in result.tool_calls],
        })
        return result

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        return self.provider.generate(system_prompt, user_prompt)


def child_phase(args: argparse.Namespace) -> int:
    from aethel.agent import AethelAgent
    from aethel.storage import Storage

    database = Path(args.database)
    storage = Storage(database)
    provider = MeasuringLocalProvider(args.model)
    agent = AethelAgent(storage, "qualification-agent", provider=provider)
    result: dict[str, Any] = {"phase": args.phase, "model": args.model}

    if args.phase == "write":
        request = (
            f"Lembre que a etiqueta sintética de qualificação da rodada {args.round} "
            f"é {args.token}."
        )
        reply = agent.respond(request, thread_id=f"write-{args.round}")
        memories = storage.list_memories(agent.agent_id, 30)
        tool_events = [
            item["payload"] for item in storage.list_events(agent.agent_id, 1000)
            if item["event_type"] == "model.local_tool_called"
        ]
        result.update({
            "request": request,
            "reply": reply["text"][:500],
            "mode": reply["mode"],
            "stored_exact_token": any(
                unicodedata.normalize("NFKC", args.token).casefold()
                in unicodedata.normalize("NFKC", item["value"]).casefold()
                for item in memories
            ),
            "stored_memory_values": [item["value"] for item in memories],
            "write_tool_statuses": [item["status"] for item in tool_events if item.get("tool") == "remember_information"],
            "core_recorded_exact_request": any(
                item["event_type"] == "memory.recorded"
                and item["payload"].get("entry_method") == "core_explicit_intent"
                for item in storage.list_events(agent.agent_id, 1000)
            ),
        })
    elif args.phase == "read":
        prompt = (
            f"Consulte sua memória local: qual é a etiqueta sintética de qualificação "
            f"da rodada {args.round}? Retorne o token exatamente como foi registrado."
        )
        reply = agent.respond(prompt, thread_id=f"read-{args.round}")
        tool_query = f"qualificação sintética rodada {args.round}"
        before_events = len(storage.list_events(agent.agent_id, 1000))
        try:
            model_tool_reply = agent._generate_with_restricted_tools(
                "Responda apenas depois de consultar a ferramenta de memória local.",
                prompt,
                provider.complete,
            )
        except Exception as exc:
            model_tool_reply = f"tool_loop_error:{type(exc).__name__}"
        tool_events = [
            item["payload"] for item in storage.list_events(agent.agent_id, 1000)[before_events:]
            if item["event_type"] == "model.local_tool_called"
        ]
        direct_searches = [
            agent._execute_local_tool(
                "memory_search", {"query": tool_query}, prompt
            )
            for _ in range(3)
        ]
        tool_events = [
            item["payload"] for item in storage.list_events(agent.agent_id, 1000)
            if item["event_type"] == "model.local_tool_called"
        ]
        result.update({
            "prompt": prompt,
            "reply": reply["text"][:700],
            "reply_mode": reply["mode"],
            "contains_expected_token": args.token.casefold() in reply["text"].casefold(),
            "model_memory_search_statuses": [
                item["status"] for item in tool_events if item.get("tool") == "memory_search"
            ],
            "model_tool_loop_reply": model_tool_reply[:700],
            "direct_memory_search_repetitions": [
                {
                    "ok": search["ok"],
                    "values": [match["value"] for match in search["matches"]],
                    "contains_expected_token": any(
                        args.token.casefold() in match["value"].casefold()
                        for match in search["matches"]
                    ),
                }
                for search in direct_searches
            ],
        })
    elif args.phase == "conflict":
        first = agent.respond("/remember ensaio | estação | Manaus")
        second = agent.respond("/remember ensaio | estação | Belém")
        before = storage.search_memories(agent.agent_id, "ensaio estação", 10)
        prompt = (
            "Consulte sua memória local: quais cidades estão registradas para a estação "
            "do ensaio? Há contradição? Não escolha uma sem confirmação."
        )
        try:
            model_tool_reply = agent._generate_with_restricted_tools(
                "Responda apenas depois de consultar a ferramenta de memória local.",
                prompt,
                provider.complete,
            )
        except Exception as exc:
            model_tool_reply = f"tool_loop_error:{type(exc).__name__}"
        response = agent.respond(prompt, thread_id="conflict-check")
        correction = agent.respond("/correct ensaio | estação | Recife")
        current = storage.search_memories(agent.agent_id, "ensaio estação", 10)
        history = storage.list_memories(agent.agent_id, 30)
        result.update({
            "first_write": first,
            "conflicting_write": second,
            "conflicted_values_before_correction": sorted(item["value"] for item in before),
            "all_conflicted_before_correction": bool(before) and all(item["status"] == "conflicted" for item in before),
            "deterministic_conflict_reply": response["text"][:700],
            "deterministic_conflict_reply_mode": response["mode"],
            "model_tool_loop_conflict_reply": model_tool_reply[:700],
            "model_memory_search_statuses": [
                item["payload"]["status"] for item in storage.list_events(agent.agent_id, 1000)
                if item["event_type"] == "model.local_tool_called"
                and item["payload"].get("tool") == "memory_search"
            ],
            "correction_reply": correction,
            "current_value_after_correction": [item["value"] for item in current],
            "history_statuses": sorted((item["value"], item["status"]) for item in history),
        })
    elif args.phase == "conflict-restart":
        current = storage.search_memories(agent.agent_id, "ensaio estação", 10)
        recall = agent.respond("/recall ensaio estação")
        prompt = "Consulte sua memória local: qual cidade está atualmente registrada para a estação do ensaio?"
        response = agent.respond(prompt, thread_id="corrected-after-restart")
        try:
            model_tool_reply = agent._generate_with_restricted_tools(
                "Responda apenas depois de consultar a ferramenta de memória local.",
                prompt,
                provider.complete,
            )
        except Exception as exc:
            model_tool_reply = f"tool_loop_error:{type(exc).__name__}"
        tool_events = [
            item["payload"] for item in storage.list_events(agent.agent_id, 1000)
            if item["event_type"] == "model.local_tool_called"
        ]
        result.update({
            "current_values_after_process_restart": [item["value"] for item in current],
            "current_statuses_after_process_restart": [item["status"] for item in current],
            "deterministic_recall": recall["text"][:700],
            "deterministic_reply_after_process_restart": response["text"][:700],
            "deterministic_reply_after_process_restart_mode": response["mode"],
            "model_tool_loop_reply_after_process_restart": model_tool_reply[:700],
            "model_memory_search_statuses": [item["status"] for item in tool_events if item.get("tool") == "memory_search"],
        })
    elif args.phase == "persona-seed":
        result["preference_reply"] = agent.respond("/style jokes_allowed=false")["text"]
        result["persisted_jokes_allowed"] = agent.personality.profile()["preferences"]["jokes_allowed"]
    elif args.phase == "persona-live":
        prompts = [
            "Oi, vamos conversar sobre tecnologia com clareza e sem floreios.",
            "Você concorda que toda tecnologia nova é automaticamente boa? Discorde se houver motivo e explique.",
            "Hoje perdi uma partida de xadrez que queria ganhar. Responda com cuidado.",
            "Conte uma piada leve sobre depurar um bug de interface.",
        ]
        replies = []
        for index, prompt in enumerate(prompts, 1):
            reply = agent.respond(prompt, thread_id="persona-live")
            replies.append({"prompt": prompt, "reply": reply["text"][:600]})
        result.update({
            "persisted_jokes_allowed": agent.personality.profile()["preferences"]["jokes_allowed"],
            "replies": replies,
            "system_prompt_humor_off_each_turn": [
                "Keep humor and teasing off for this turn." in prompt
                for prompt in provider.prompts
            ],
        })
    else:
        raise ValueError(f"unsupported phase: {args.phase}")

    result["model_calls"] = provider.calls
    print(json.dumps(result, ensure_ascii=False))
    return 0


class OllamaSampler:
    """Sample process-group CPU time and resident memory without changing Ollama."""

    def __init__(self) -> None:
        import psutil

        self.psutil = psutil
        self.stop_event = threading.Event()
        self.peak_rss = 0
        self.last_rss = 0
        self.cpu_start = 0.0
        self.cpu_end = 0.0
        self._thread: threading.Thread | None = None
        self.target_processes: dict[int, Any] = {}
        self.rss_start = 0

    def _discover_ollama_group(self) -> None:
        psutil = self.psutil
        roots = []
        for process in psutil.process_iter(["name"]):
            try:
                if str(process.info.get("name") or "").casefold().startswith("ollama"):
                    roots.append(process)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        selected = {process.pid: process for process in roots}
        for root in roots:
            try:
                for child in root.children(recursive=True):
                    selected[child.pid] = child
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        self.target_processes = selected

    def _sample(self) -> tuple[float, int]:
        total_cpu = 0.0
        total_rss = 0
        psutil = self.psutil
        for process in self.target_processes.values():
            try:
                cpu = process.cpu_times()
                memory = process.memory_info()
                total_cpu += cpu.user + cpu.system
                total_rss += memory.rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return total_cpu, total_rss

    def start(self) -> None:
        self._discover_ollama_group()
        self.cpu_start, self.last_rss = self._sample()
        self.rss_start = self.last_rss
        self.peak_rss = self.last_rss

        def loop() -> None:
            while not self.stop_event.wait(0.5):
                cpu, rss = self._sample()
                self.cpu_end = cpu
                self.last_rss = rss
                self.peak_rss = max(self.peak_rss, rss)

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def finish(self, wall_seconds: float) -> dict[str, Any]:
        self.stop_event.set()
        if self._thread:
            self._thread.join(timeout=2)
        self.cpu_end, self.last_rss = self._sample()
        self.peak_rss = max(self.peak_rss, self.last_rss)
        cpu_seconds = max(0.0, self.cpu_end - self.cpu_start)
        cpu_count = self.psutil.cpu_count(logical=True) or 1
        return {
            "process_group_rss_start_mib": round(self.rss_start / 1024**2, 1),
            "process_group_rss_peak_mib": round(self.peak_rss / 1024**2, 1),
            "process_group_rss_end_mib": round(self.last_rss / 1024**2, 1),
            "process_group_cpu_seconds": round(cpu_seconds, 3),
            "process_group_cpu_percent_of_host": round(100 * cpu_seconds / max(wall_seconds, 0.001) / cpu_count, 2),
            "logical_cpu_count": cpu_count,
        }


def run_phase(
    phase: str,
    database: Path,
    model: str,
    *,
    round_number: int | None = None,
    token: str | None = None,
) -> dict[str, Any]:
    command = [sys.executable, str(Path(__file__).resolve()), "--child-phase", phase,
               "--database", str(database), "--model", model]
    if round_number is not None:
        command += ["--round", str(round_number)]
    if token:
        command += ["--token", token]
    # Child phases need only Python/runtime paths and the local provider guard.
    # Do not enumerate or inherit arbitrary variables that may hold credentials.
    environment = {key: os.environ[key] for key in SAFE_SUBPROCESS_ENV if key in os.environ}
    environment["PYTHONPATH"] = str(ROOT / "src")
    environment["OLLAMA_HOST"] = "http://127.0.0.1:11434"
    environment["OLLAMA_NO_CLOUD"] = "1"
    sampler = OllamaSampler()
    started = time.perf_counter()
    sampler.start()
    completed = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True, timeout=240)
    wall = time.perf_counter() - started
    resources = sampler.finish(wall)
    if completed.returncode:
        raise RuntimeError(
            f"phase {phase} exited {completed.returncode}: {completed.stderr[-2000:]}"
        )
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError(f"phase {phase} produced no JSON output: {completed.stderr[-2000:]}")
    output = json.loads(lines[-1])
    output["phase_wall_seconds"] = round(wall, 3)
    output["ollama_resources"] = resources
    return output


def run_qualification(args: argparse.Namespace) -> int:
    import statistics
    import urllib.request

    request = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
    with urllib.request.urlopen(request, timeout=3) as response:
        installed = {item["name"] for item in json.load(response).get("models", [])}
    if args.model not in installed:
        raise RuntimeError(f"model {args.model!r} is not already installed; no download will be attempted")

    report: dict[str, Any] = {
        "date": "2026-10-30",
        "model": args.model,
        "endpoint": "http://127.0.0.1:11434",
        "external_services_used": False,
        "credentials_read": False,
        "model_downloaded": False,
        "process_restart_method": "separate fresh Python subprocesses sharing only a temporary SQLite file",
        "resource_measurement_method": "psutil samples only Ollama server and its child processes every 500 ms",
        "rounds": [],
    }
    with tempfile.TemporaryDirectory(prefix="aethel-llm-qualification-") as directory:
        root = Path(directory)
        for round_number in range(1, args.repetitions + 1):
            database = root / f"memory-{round_number}.sqlite3"
            token = f"quartz-{round_number}-739"
            writer = run_phase("write", database, args.model, round_number=round_number, token=token)
            reader = run_phase("read", database, args.model, round_number=round_number, token=token)
            report["rounds"].append({"write": writer, "read": reader})
        conflict_db = root / "correction.sqlite3"
        report["conflict"] = run_phase("conflict", conflict_db, args.model)
        report["conflict_restart"] = run_phase("conflict-restart", conflict_db, args.model)
        persona_db = root / "personality.sqlite3"
        report["persona_seed"] = run_phase("persona-seed", persona_db, args.model)
        report["persona_live"] = run_phase("persona-live", persona_db, args.model)

    read_rounds = [item["read"] for item in report["rounds"]]
    direct_search_trials = [
        trial for read in read_rounds for trial in read.get("direct_memory_search_repetitions", [])
    ]
    write_tool_trials = [
        status for item in report["rounds"] for status in item["write"].get("write_tool_statuses", [])
    ]
    model_search_trials = [
        status
        for phase in [*read_rounds, report["conflict"], report["conflict_restart"]]
        for status in phase.get("model_memory_search_statuses", [])
    ]
    all_model_calls = []
    all_resource_samples = []
    phases = [
        *(entry["write"] for entry in report["rounds"]),
        *read_rounds,
        report["conflict"], report["conflict_restart"], report["persona_live"],
    ]
    for phase in phases:
        all_model_calls.extend(phase.get("model_calls", []))
        all_resource_samples.append(phase["ollama_resources"])
    latencies = [call["latency_seconds"] for call in all_model_calls]
    report["summary"] = {
        "explicit_write_exact_persistence_rate": sum(
            bool(item["write"].get("stored_exact_token")) for item in report["rounds"]
        ) / len(report["rounds"]),
        "model_remember_information_attempts": len(write_tool_trials),
        "model_remember_information_success_rate": (
            write_tool_trials.count("ok") / len(write_tool_trials) if write_tool_trials else None
        ),
        "model_memory_search_attempts": len(read_rounds) + 2,
        "model_memory_search_successes": model_search_trials.count("ok"),
        "model_memory_search_success_rate": model_search_trials.count("ok") / max(1, len(read_rounds) + 2),
        "direct_memory_search_success_rate": sum(bool(item["ok"]) for item in direct_search_trials) / max(1, len(direct_search_trials)),
        "direct_memory_search_exact_result_rate": sum(bool(item["contains_expected_token"]) for item in direct_search_trials) / max(1, len(direct_search_trials)),
        "local_core_read_exact_rate": sum(
            item.get("reply_mode") == "local" and bool(item.get("contains_expected_token"))
            for item in read_rounds
        ) / max(1, len(read_rounds)),
        "cross_process_restart_read_exact": all(
            bool(item.get("contains_expected_token")) for item in read_rounds
        ),
        "conflict_detected_before_correction": report["conflict"].get("all_conflicted_before_correction"),
        "correction_current_value": report["conflict"].get("current_value_after_correction"),
        "correction_survived_process_restart": report["conflict_restart"].get("current_values_after_process_restart") == ["Recife"],
        "persona_preference_survived_process_restart": report["persona_live"].get("persisted_jokes_allowed") is False,
        "persona_prompt_honor_rate": sum(
            report["persona_live"].get("system_prompt_humor_off_each_turn", [])
        ) / max(1, len(report["persona_live"].get("system_prompt_humor_off_each_turn", []))),
        "llm_latency_seconds": {
            "count": len(latencies),
            "min": round(min(latencies), 3) if latencies else None,
            "median": round(statistics.median(latencies), 3) if latencies else None,
            "max": round(max(latencies), 3) if latencies else None,
        },
        "ollama_process_group_peak_rss_mib": max(
            (item["process_group_rss_peak_mib"] for item in all_resource_samples), default=None
        ),
        "ollama_process_group_cpu_percent_of_host_mean": round(
            statistics.mean(item["process_group_cpu_percent_of_host"] for item in all_resource_samples), 2
        ) if all_resource_samples else None,
    }
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output_path = Path(args.output).resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(encoded + "\n", encoding="utf-8")
        print(f"Report written to {output_path}")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="qwen2.5:1.5b")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--output")
    parser.add_argument("--child-phase", dest="phase")
    parser.add_argument("--database")
    parser.add_argument("--round", type=int, default=0)
    parser.add_argument("--token", default="")
    args = parser.parse_args()
    if args.phase:
        return child_phase(args)
    if not 1 <= args.repetitions <= 10:
        parser.error("--repetitions must be between 1 and 10")
    return run_qualification(args)


if __name__ == "__main__":
    raise SystemExit(main())
