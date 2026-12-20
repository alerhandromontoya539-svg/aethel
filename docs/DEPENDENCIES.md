# Dependency and license record

The Windows x64 / CPython 3.11 resolved set is pinned in `requirements-win-py311.lock`. Direct dependencies were imported in the temporary virtualenv. `pip-audit` reported no known dependency vulnerabilities after upgrading its install tools. This table records selected direct packages; transitive notices still apply and should be rechecked before redistributing a bundle.

| Component | Pinned version | License | Evidence and use |
|---|---:|---|---|
| Aethel | 0.1.0 | MIT | Local `LICENSE`; core owned here |
| Pydantic AI slim | 2.61.0 | MIT | [Official license](https://github.com/pydantic/pydantic-ai/blob/main/LICENSE); optional typed text model adapter |
| Groq Python SDK | 1.7.0 | Apache-2.0 | Installed wheel metadata; used through Pydantic AI. No request/key was made |
| OpenCV headless | 4.14.0.94 | Apache-2.0 | [Official OpenCV 4.x license](https://github.com/opencv/opencv/blob/4.x/LICENSE); CPU frame differencing |
| faster-whisper | 1.2.0 | MIT | [Official license](https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE); CPU int8 ASR path, model absent |
| Piper TTS | 1.8.0 | GPL-3.0-or-later | [Official repository](https://github.com/OHF-Voice/piper1-gpl); optional local TTS. Review copyleft compatibility before redistributing Aethel with it |
| OpenTelemetry Python | 1.45.1 | Apache-2.0 | [Official repository/license](https://github.com/open-telemetry/opentelemetry-python); in-memory metrics only |
| requests | 2.34.2 | Apache-2.0 | Explicit pin added after the faster-whisper import smoke test exposed a missing runtime import |

## Candidate decision after local validation

These labels describe evidence for this build, not a general ranking of the upstream projects.

| Candidate | Decision | Verified boundary |
|---|---|---|
| Pydantic AI | EXPERIMENTAL | Pinned package/provider imports and call signatures checked; no live provider or model response tested. |
| LangGraph | NÃO VERIFICADO | Not installed or exercised; the current bounded goal queue already persists state in SQLite. Reconsider if branching/replay requirements exceed that queue. |
| Letta, Mem0, Graphiti | NÃO VERIFICADO | Not installed or exercised. Deferred to keep SQLite as the single canonical owner of identity, corrections, goals, and continuity until an actual retrieval requirement justifies another memory service. |
| OpenCV | APROVADO COM RESTRIÇÕES | CPU motion detection, malformed-frame rejection, and synthetic local video tested. No object/person/depth detection or camera was tested. |
| RTAB-Map | NÃO VERIFICADO | Not installed or exercised; ROS 2 and spatial sensors are unavailable in the current Windows environment. |
| faster-whisper | EXPERIMENTAL | Pinned package imported; no weights/audio were supplied, so PT-BR quality, latency, and memory use are unknown. |
| Piper | EXPERIMENTAL | Pinned package imported and API inspected; no voice was downloaded or listened to. GPL-3.0-or-later code and each voice's separate terms require review before redistribution. |
| ROS 2 Jazzy, Nav2, Gazebo Harmonic | NÃO VERIFICADO | Official compatibility target selected for the existing Ubuntu 24.04 WSL distro; packages and simulator were not installed or run. |
| Webots | NÃO VERIFICADO | Not installed or exercised; deferred as an alternative simulator, not rejected on test results. |
| OpenTelemetry | APROVADO COM RESTRIÇÕES | In-memory metrics and duration instrumentation tested; no remote exporter or collector is configured. |

LangGraph and the external memory projects were not rejected as nonfunctional. They were not needed for the verified local state model and would duplicate responsibilities before any comparative behavior test was possible.

OpenCV's tested Python wheel reports runtime version 4.14.0. Pydantic AI v2.61.0's Groq provider constructor and `Agent.run_sync(instructions=...)` signature were checked against the installed version. The selected upstream versions had recent official releases/maintenance as of the build; pins should not be upgraded automatically.

## Artifacts not included

- Whisper model checkpoints and evaluation audio.
- Piper voice ONNX files/configs and source datasets.
- LLM weights or an inference server.
- ROS 2, Nav2, Gazebo, Webots, RTAB-Map or platform drivers.

These artifacts have separate licenses, sizes, and provenance from the Python packages. A future selected voice must be audited by its own model card and source terms; no claim about the voice model follows from Piper's code license.
