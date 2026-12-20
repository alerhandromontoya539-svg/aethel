# Remaining validation gates

The local core and synthetic/offline tests are working. The following gates require artifacts or system access that were not included in the validated build.

## Current model qualification gates

- Run the full `scripts/run-tests.ps1` suite after each router or tool-contract change.
- Run `scripts/validate-model-router.py --out docs/evidence/model-router-ollama-2026-10-30.json` against the already-running loopback Ollama. The report must retain `router_status: incomplete` until a real remote provider has been explicitly authorized, selected, and executed.
- Run `scripts/evaluate-personality.py --out docs/evidence/personality-qwen2.5-1.5b-2026-10-30.json` for the fixed five-turn PT-BR conversation. Review every response; lexical checks are screening signals, not a quality certification.
- Groq remains disabled by default. Before a real request, separately approve provider/model, exact public synthetic payload, credential provision, and a spending limit. Never route Aethel history, memory, identity context, or tools remotely.
- Do not load `qwen2.5-coder:7b` or download another Ollama model until sufficient free-memory headroom is measured. `docs/MODEL_ROUTER_RESEARCH.md` documents the candidate comparison and gaps.
- The async chat job API is volatile and process-local. Use synchronous `/api/chat` when durable request completion is needed; no job is recovered after process restart.

## Reproducible core checks

Run in the Windows x64 / CPython 3.11 environment described in `INSTALLATION.md`:

~~~powershell
$Python = Join-Path $env:LOCALAPPDATA 'Aethel\venv\Scripts\python.exe'
$Audit = Join-Path $env:TEMP 'aethel-validation-venv\Scripts\pip-audit.exe'
& $Python -m unittest discover -s tests -v
& $Python -m aethel self-check
& $Python -m pip check
& $Audit --local --progress-spinner off
~~~

The lock file fixes the Python direct and transitive package versions. It does not pin artifact hashes. Install-time isolation is a virtual environment, not an OS sandbox: installation/build hooks may execute code, and native wheels add binaries that execute when imported. Keep installation binary-only and review upstream changes before updating pins.

## Cross-pillar test plan

| Flow | Independent test | Status / prerequisite |
|---|---|---|
| Intelligence + memory | Repeat explicit model writes/searches, restart the process, then correct and resolve contradictions with provenance preserved. | `scripts/qualify-local-llm.py` exercised three writes and three independent-process reads on the installed Ollama 1.5B model. Exact round-trips passed 3/3; direct read-only `memory_search` passed 9/9. Model `remember_information` passed 2/3 and model `memory_search` passed 0/5. Local contradiction/correction and post-restart current-value checks passed; model-mediated memory use remains unqualified. See `docs/evidence/ollama-qwen2.5-1.5b-2026-10-30.json`. |
| Model routing + privacy | Validate local and explicitly authorized public remote route execution; prove no history/memory/tool egress. | Local Ollama selection and generation are tested against the real loopback provider. Fakes cover policy, not cloud execution. Groq remains disabled and the hybrid router is incomplete. |
| Async chat | Submit a long turn, receive SSE tokens, cancel it, and enforce deadline/queue limits. | Local SSE parsing, timeout, cancellation, bounded jobs and authenticated API endpoints have synthetic loopback tests. Jobs do not persist through restart. |
| Intelligence + autonomy | Submit an objective; inspect generated subtasks; pause between tasks; restart; verify completed work is not repeated, pending work resumes, and blocked work waits for explicit resume. | Persistent queue and process-restart recovery tested with the safe internal runner. Model-generated planning and external actions are not enabled. |
| Perception + intelligence | Process a fixed, consented local video; measure decode and event latency; pass structured motion events to a model; check the interpretation against expected events. | Synthetic video and event boundary tested; real video/model interpretation is pending an approved sample and model. Current detector reports motion only. |
| Voice + intelligence | Use a fixed PT-BR audio sample; record ASR real-time factor, latency, word error rate, CPU/RAM; send transcript to the selected model and synthesize a reply; listen and score pronunciation/intelligibility. | Pipeline boundaries tested with doubles only. Must select and license exact Whisper and Piper artifacts first. |
| Autonomy + memory | Interrupt a running goal, terminate the process, reopen the same SQLite file, verify goal/task/event state, then resume and confirm eventual completion without duplicating completed tasks. | Cross-process restart recovery and persistence tests passed; OS reboot/power-loss and long-running service behavior remain untested. |
| Initiative | Change the persisted constitution, add an explicit interest, record goals/outcomes, then compare ranked suggestions; restart and verify the same interests/projects, distinct evidence labels, and no external action from accepting a plan. | Deterministic ranking, persistence, authorization labels, and local UI/API are tested. No long-term user relevance study has been run. |
| Personality and provider continuity | Submit the fixed PT-BR multi-turn conversation through Ollama and review empathy, evidence-based disagreement, persisted preferences, preference application, and invited harmless humor. | `scripts/evaluate-personality.py` runs five live turns and saves each response, latency and lexical checks. Manual review remains mandatory; the 1.5B model is not qualified as primary. |

Contradiction/recovery checks must include: opposing fact assertions remain visible with uncertainty; an explicit correction supersedes the active value without deleting provenance; unsupported guesses remain labeled hypotheses; relevance recall returns current facts and prior evidence appropriately; reopening the database preserves those relations; a failed provider does not erase memory or goal state.

## Dependency-ordered external validation

1. **Keep the local LLM in limited qualification.** The repeatable result and model limitations are recorded in `docs/VALIDATION.md` and the evidence JSON. Explicit memory lookup now answers from SQLite; the model's tool-call path is not dependable and the real personality sample failed. `qwen2.5-coder:7b` is already present but untested; after the qualification run only 1.8 GiB RAM was free. Do not load it until the host has safe free-memory headroom and can tolerate its measured load. No model was downloaded or remote provider called. The official [Ollama API documentation](https://ollama.com/blog/openai-compatibility) describes its compatible chat endpoint, and the official [Qwen2.5 model page](https://ollama.com/library/qwen2.5%3A1.5b) describes multilingual Portuguese support.
2. **Hybrid Ollama/Groq routing is implemented but unqualified.** See `docs/PROVIDER_ROUTER_EVALUATION.md` and `docs/MODEL_ROUTER_RESEARCH.md`. No Groq credential was read and no request was sent. Keep it disabled until explicit approval covers data egress, credential handling, model choice, and a spending limit, then test only a synthetic public prompt.
3. **Select voice artifacts.** Choose one faster-whisper checkpoint and one PT-BR Piper voice. Review exact sources, model-card terms, checksums, hardware needs, and voice/source-data terms before download. A prior project instruction requires explicit authorization before downloading weights, voices, or datasets. No voice or audio files are bundled.
4. **Run model and voice benchmarks.** Use fixed local prompts and audio; record cold/warm latency, RAM, CPU, GPU use, errors, PT-BR transcription WER, and voice intelligibility. The iGPU has no CUDA path, so plan CPU inference and expect the 11.4 GiB system RAM to constrain model size.
5. **Validate ROS simulation in WSL2.** Target ROS 2 Jazzy on Ubuntu 24.04, Nav2 Jazzy packages, and the officially paired Gazebo Harmonic. Test simulated sensors, localization, navigation, velocity limits, heartbeat loss, stale data, and latched stop. No `rclpy`/Nav2 adapter currently exists; packages and simulator remain uninstalled.
6. **Validate Android PWA on trusted LAN.** Use a private address, trusted TLS, separate revocable API token, and verify the Windows firewall rule is narrow and removable. No native APK exists.
7. **Enable experimental evolution only after a verified OS sandbox exists.** The running service records version drift and may perform daily metadata-only PyPI/GitHub checks; it can create system goals and proposals, and a loopback model can draft a source-only patch. `stage-update.ps1` makes a source snapshot but does not install it. Configure and independently verify an OS-level sandbox that restricts filesystem, process, network, and device access before testing candidate code or package build hooks. A Python venv or unrestricted container is insufficient. Only sandbox-validated releases with provenance, integrity, approved-license, and change-classification evidence can promote automatically; otherwise promotion remains blocked.

## Additional authorization needed

- Exact model/voice downloads: earlier instruction prohibited downloading weights, voices, and datasets; select artifacts and obtain explicit authorization before downloading.
- Remote model calls: provide an explicit credential and approve the provider, data sent, model, and spending ceiling. No credentials were used.
- Existing WSL system changes: authorize installing ROS 2 dependencies into the Ubuntu distro, or designate a disposable WSL image. The current distro requests package-manager authorization; that gate was not bypassed.
- Android LAN testing: approve the trusted Wi-Fi test and any narrow firewall/TLS setup before opening the API beyond loopback.
- Physical robots or sensors: separate explicit authorization and a hardware-specific safety review are required. No real hardware interface is implemented.
- Self-improvement execution: first provision a verified OS sandbox runner. Future dependency installs/build hooks require explicit authorization for the chosen packages, their exact pinned artifacts/hashes, and sandbox egress policy. Automatic promotion requires a non-empty approved-license allowlist; sensitive changes still require explicit operator authorization.

The validated source is designed so providers, speech backends, and future robot transports are replaceable adapters. Identity, conversation checkpoints, goals, and memories live in versioned SQLite data and do not belong to the model provider. Before changing storage or memory semantics, require a migration that preserves IDs, evidence, assertion types, conflict/supersession links, goals, and checkpoints; back up and verify the database before cutover. A provider swap is covered by a regression test, but a different memory backend migration has not been run.
