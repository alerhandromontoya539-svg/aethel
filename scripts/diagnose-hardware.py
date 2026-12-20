#!/usr/bin/env python3
"""Measure host resources idle and during one local inference, without touching other processes."""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

import psutil


OLLAMA = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
BASE_URL = "http://127.0.0.1:11434"
MODEL = "qwen2.5:1.5b"


def api(path: str, payload: dict | None = None, timeout: float = 180.0) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        BASE_URL + path,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def process_snapshot() -> list[dict[str, object]]:
    processes = []
    for proc in psutil.process_iter(["pid", "name", "memory_info", "cpu_times"]):
        try:
            info = proc.info
            memory = info.get("memory_info")
            if memory:
                processes.append({
                    "pid": info["pid"],
                    "name": info.get("name") or "unknown",
                    "rss_mib": round(memory.rss / 2**20, 1),
                })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(processes, key=lambda item: float(item["rss_mib"]), reverse=True)[:12]


def sample(seconds: float, interval: float = 1.0) -> dict[str, object]:
    points: list[dict[str, float]] = []
    psutil.cpu_percent(None)
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        cpu = psutil.cpu_percent(interval=interval)
        memory = psutil.virtual_memory()
        points.append({
            "cpu_percent_total": cpu,
            "ram_available_mib": memory.available / 2**20,
            "ram_used_percent": memory.percent,
        })
    return {
        "duration_seconds": round(time.monotonic() - started, 2),
        "sample_count": len(points),
        "cpu_percent_total_mean": round(mean(point["cpu_percent_total"] for point in points), 2),
        "cpu_percent_total_max": round(max(point["cpu_percent_total"] for point in points), 2),
        "ram_available_mib_min": round(min(point["ram_available_mib"] for point in points), 1),
        "ram_available_mib_mean": round(mean(point["ram_available_mib"] for point in points), 1),
        "ram_used_percent_mean": round(mean(point["ram_used_percent"] for point in points), 2),
        "top_processes_at_end": process_snapshot(),
    }


def sample_until(stop: threading.Event) -> dict[str, object]:
    points: list[dict[str, float]] = []
    model_process_peaks: list[float] = []
    while not stop.is_set():
        cpu = psutil.cpu_percent(interval=1.0)
        memory = psutil.virtual_memory()
        procs = process_snapshot()
        points.append({"cpu_percent_total": cpu, "ram_available_mib": memory.available / 2**20,
                       "ram_used_percent": memory.percent})
        model_process_peaks.append(sum(float(proc["rss_mib"]) for proc in procs
                                       if ("ollama" in str(proc["name"]).casefold()
                                           or "llama-server" in str(proc["name"]).casefold())))
    if not points:
        return {"duration_seconds": 0, "sample_count": 0, "top_processes_at_end": process_snapshot(),
                "model_process_rss_peak_mib": 0}
    return {
        "duration_seconds": len(points),
        "sample_count": len(points),
        "cpu_percent_total_mean": round(mean(point["cpu_percent_total"] for point in points), 2),
        "cpu_percent_total_max": round(max(point["cpu_percent_total"] for point in points), 2),
        "ram_available_mib_min": round(min(point["ram_available_mib"] for point in points), 1),
        "ram_available_mib_mean": round(mean(point["ram_available_mib"] for point in points), 1),
        "ram_used_percent_mean": round(mean(point["ram_used_percent"] for point in points), 2),
        "model_process_rss_peak_mib": round(max(model_process_peaks), 1),
        "top_processes_at_end": process_snapshot(),
    }


def wait_for_server(process: subprocess.Popen[bytes], timeout: float = 45.0) -> None:
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if process.poll() is not None:
            raise RuntimeError(f"Ollama server exited early with code {process.returncode}")
        try:
            api("/api/tags", timeout=2.0)
            return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.5)
    raise TimeoutError("Ollama loopback API did not become ready")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--idle-seconds", type=float, default=12.0)
    args = parser.parse_args()
    if not OLLAMA.exists():
        raise SystemExit(f"Ollama executable not found at expected install path: {OLLAMA}")
    try:
        api("/api/tags", timeout=1.0)
    except (urllib.error.URLError, TimeoutError):
        pass
    else:
        raise SystemExit("Ollama loopback already responds; refusing to interfere with an existing service")
    existing = [p.pid for p in psutil.process_iter(["name"]) if (p.info.get("name") or "").casefold() == "ollama.exe"]
    if existing:
        raise SystemExit(f"Ollama process already exists ({existing}); refusing to take ownership")

    total_ram = psutil.virtual_memory().total
    cpu_count = psutil.cpu_count(logical=True)
    pre_idle_top = process_snapshot()
    idle = sample(args.idle_seconds)
    before_model_available = psutil.virtual_memory().available

    # Deliberately pass a minimal environment and force local-only, cloud-disabled service.
    child_env = {key: os.environ[key] for key in (
        "PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA",
        "USERPROFILE", "APPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH",
    ) if key in os.environ}
    child_env.update({"OLLAMA_NO_CLOUD": "1", "OLLAMA_HOST": "127.0.0.1:11434"})
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    server = subprocess.Popen([str(OLLAMA), "serve"], env=child_env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, creationflags=creationflags)
    workload: dict[str, object] = {}
    inference: dict[str, object] = {}
    error: str | None = None
    try:
        wait_for_server(server)
        tags = api("/api/tags")
        installed = sorted(item["name"] for item in tags.get("models", []))
        if MODEL not in installed:
            raise RuntimeError(f"Required already-installed model {MODEL!r} missing; installed={installed}")
        result_holder: dict[str, object] = {}
        error_holder: dict[str, BaseException] = {}

        def infer() -> None:
            try:
                result_holder.update(api("/api/generate", {
                    "model": MODEL,
                    "prompt": "Responda em português em duas frases: qual é o resultado de 17 + 25?",
                    "stream": False,
                    "keep_alive": "5m",
                    "options": {"num_ctx": 2048, "temperature": 0},
                }, timeout=300.0))
            except BaseException as exc:
                error_holder["error"] = exc

        worker = threading.Thread(target=infer, daemon=True)
        stop_sampling = threading.Event()
        sampled: dict[str, object] = {}
        sampler = threading.Thread(target=lambda: sampled.update(sample_until(stop_sampling)), daemon=True)
        sampler.start()
        worker.start()
        worker.join(timeout=300.0)
        stop_sampling.set()
        sampler.join(timeout=5.0)
        workload = sampled
        if worker.is_alive():
            raise TimeoutError("Local inference exceeded 300 seconds")
        if error_holder:
            raise error_holder["error"]
        inference = {
            "model": MODEL,
            "response": result_holder.get("response", ""),
            "total_duration_ms": round(float(result_holder.get("total_duration", 0)) / 1e6, 1),
            "load_duration_ms": round(float(result_holder.get("load_duration", 0)) / 1e6, 1),
            "prompt_eval_count": result_holder.get("prompt_eval_count"),
            "eval_count": result_holder.get("eval_count"),
            "eval_duration_ms": round(float(result_holder.get("eval_duration", 0)) / 1e6, 1),
            "num_ctx": 2048,
        }
        # Continue sampling while model is resident after inference, without another prompt.
        loaded_resident = sample(5.0)
    except BaseException as exc:
        error = f"{type(exc).__name__}: {exc}"
        loaded_resident = {}
        installed = []
    finally:
        if server.poll() is None:
            try:
                api("/api/generate", {"model": MODEL, "keep_alive": 0, "prompt": "", "stream": False}, timeout=15)
            except Exception:
                pass
            server.terminate()  # only the server process this script created
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()  # only the server process this script created

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "classification": "local hardware observation; one real CPU inference against the preinstalled Ollama model; not a sustained-load benchmark",
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "logical_cpu_count": cpu_count, "physical_ram_mib": round(total_ram / 2**20, 1)},
        "server_policy": {"host": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1", "environment": "minimal allowlist",
                          "server_started_by_script": True, "server_return_code": server.returncode,
                          "server_stopped_by_script": server.poll() is not None},
        "installed_models_seen": installed,
        "idle": {"sample": idle, "top_processes_before_sampling": pre_idle_top},
        "ollama_before_model_load": {"ram_available_mib": round(before_model_available / 2**20, 1)},
        "inference": inference,
        "model_loaded_after_inference": workload,
        "loaded_resident_after_inference": loaded_resident,
        "run_error": error,
        "raw_health_gates": {
            "qwen25_7b_loaded": False,
            "qwen3_4b_downloaded_or_loaded": False,
            "other_processes_terminated": False,
            "external_calls": False,
            "credential_access": False,
        },
        "interpretation": {
            "safe_load_policy": "Require available RAM >= measured Ollama model peak RSS + 2048 MiB OS/app reserve + 25% of the measured model RSS. This is a conservative gate, not a guarantee.",
            "model_peak_rss_mib": None,
            "safe_minimum_available_ram_mib": None,
            "note": "The current measurement captures total host RAM and top process RSS; Ollama may delegate the runner to a child process, so use process-group RSS if captured and do not infer a larger model's quality or footprint from this 1.5B run.",
        },
    }
    report["interpretation"]["model_peak_rss_mib"] = max(
        [float(workload.get("model_process_rss_peak_mib", 0))]
        + [float(proc["rss_mib"]) for proc in workload.get("top_processes_at_end", []) if
           ("ollama" in str(proc["name"]).casefold() or "llama-server" in str(proc["name"]).casefold())]
        + [float(proc["rss_mib"]) for proc in loaded_resident.get("top_processes_at_end", []) if
           ("ollama" in str(proc["name"]).casefold() or "llama-server" in str(proc["name"]).casefold())]
        + [0.0]
    )
    if inference:
        report["interpretation"]["safe_minimum_available_ram_mib"] = round(
            float(report["interpretation"]["model_peak_rss_mib"]) * 1.25 + 2048, 1
        )
    else:
        report["interpretation"]["safe_minimum_available_ram_mib"] = None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "error": error, "idle": idle,
                      "inference": inference, "loaded_resident": loaded_resident,
                      "safe_minimum_available_ram_mib": report["interpretation"]["safe_minimum_available_ram_mib"]},
                     ensure_ascii=False, indent=2))
    return int(error is not None)


if __name__ == "__main__":
    raise SystemExit(main())
