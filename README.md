# Aethel

Aethel is a local-first assistant foundation for Windows. Persistent identity, memory, goals, task history, and operational state live in SQLite independently of any model provider. It binds to loopback and exposes an authenticated local web interface. The core needs no network, but `serve` enables daily read-only PyPI and GitHub metadata checks for its evolution subsystem unless started with `--disable-public-update-checks`.

This build is a verified software foundation, not a finished autonomous general intelligence or a robot-ready release. The model weights, speech models, camera hardware, ROS 2 installation, and physical robot are not included. See [the validation report](docs/VALIDATION.md) for tested and unverified parts of all 13 pillars.

## Start

Follow [installation](docs/INSTALLATION.md). Then create a local UI token and start the server:

~~~powershell
$Python = Join-Path $env:LOCALAPPDATA 'Aethel\venv\Scripts\python.exe'
& $Python -m aethel token create desktop-ui
& $Python -m aethel serve
~~~

Open `http://127.0.0.1:8765` and paste the one-time token. The UI keeps it in the current browser session only. Never bind to a LAN address unless TLS is configured and you intend to use the API from a trusted private network.

## Included

- SQLite identity, temporal memory, contradiction handling, goals, tasks, checkpoints, events, and safe backups.
- A persistent task loop limited to an internal allowlist; it does not execute shell commands or model-generated code.
- Persistent evolution observations, version inventory, metadata-only update research, stable/experimental source snapshots, release evidence gates, and rollback pointers. Candidate execution stays blocked until a verified OS sandbox runner is configured.
- Persistent computational interests and personality-weighted initiative ranking, with spontaneous suggestions that label evidence, hypothesis, priority reasons, and any required authorization. Safe internal review plans can continue across restarts; accepting a suggestion never authorizes an external action.
- A provider-independent behavioral profile with adjustable humor and forms of address, context-sensitive computational modes, explicit inside-joke memory, and bounded recent-turn continuity. The persona is original, assertive and playful; it respects user boundaries and does not claim human feelings.
- An offline provider, a local loopback OpenAI-compatible adapter, and an optional Pydantic AI/Groq adapter that requires an explicit key from the caller.
- Authenticated local API and responsive installable web app for Android browsers.
- OpenCV motion events from local images/videos, sensor staleness tracking, and simulation-only robot controls.
- File-based faster-whisper/Piper voice pipeline interfaces. Models and voice files must be supplied separately.
- Local OpenTelemetry metrics with an in-memory reader; no exporter is configured.

## Checks

~~~powershell
& (Join-Path $env:LOCALAPPDATA 'Aethel\venv\Scripts\python.exe') -m aethel self-check
~~~

See `docs/` for the environment inventory, 13-pillar architecture, security boundaries, candidate decisions, installation/update steps, operation/recovery, robot contracts, and remaining validation gates.
