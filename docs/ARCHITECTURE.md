# Architecture

## Durable core and replaceable edges

`Storage` owns the SQLite database. The model provider receives prompts, but it does not own identity, memory, goals, or conversation checkpoints. Replacing a provider therefore leaves those records intact; a regression test reopens the same database with a different provider adapter.

~~~mermaid
flowchart LR
  UI[Browser / Android PWA] --> API[Authenticated local API]
  API --> Agent[AethelAgent]
  Agent --> Store[(SQLite: identity, memory, goals, events, checkpoints)]
  Agent --> Router[Complexity and privacy router]
  Router --> Provider[Replaceable local provider]
  Router -. explicit public consent only .-> Remote[Optional remote provider]
  Agent --> Planner[Bounded planner]
  Planner --> Autonomy[Persistent allowlisted runner]
  Perception[OpenCV / future sensors] --> Events[Structured events]
  Events --> Agent
  Robot[Simulation transport] --> API
  Voice[Local audio files: ASR → Agent → TTS] --> Agent
  Autonomy --> Store
  Autonomy --> Evolution[Persistent evolution cycle]
  Evolution --> Store
  Autonomy --> Initiative[Personality-weighted initiative engine]
  Initiative --> Store
  Initiative --> Goals[Spontaneous suggestions / internal plans]
  Evolution --> Metadata[PyPI / GitHub metadata only]
  Evolution --> Experimental[Versioned source candidate]
  Experimental --> Sandbox[Verified OS sandbox required]
  Sandbox --> Release[Stable release pointer + rollback]
~~~

The web server is standard-library `http.server`, bound to `127.0.0.1` by default. Every `/api/*` route requires a random bearer token stored only as a SHA-256 hash. Non-loopback binding requires a private IP, explicit `--allow-lan`, and TLS certificate/key paths. Wildcard binding is rejected.

`ModelRouter` classifies prompts as simple, standard, or complex. The CLI wraps an explicitly configured loopback Ollama adapter and leaves remote routing disabled. Normal agent requests are local-only because the system prompt, same-thread context, retrieved memories, and tool payloads are private. Only `generate_public(prompt, remote_consent=True)` can route a complex public prompt to an explicitly injected remote adapter when `remote_enabled=True`; this path accepts no separate system prompt, history, tools, or memory context. There is no environment-variable credential discovery and no automatic cloud fallback. Groq remains unconfigured in the CLI. The real local selection/execution check is recorded in `docs/evidence/model-router-ollama-2026-10-30.json`; no real Groq provider validation has happened, so the hybrid router is not complete.

For long chat turns, authenticated `POST /api/chat/jobs` returns a volatile in-process job ID. `GET /api/chat/jobs/{id}/events` streams SSE token/status events, `GET /api/chat/jobs/{id}` returns status/output, and `DELETE /api/chat/jobs/{id}` cancels the job. The queue has one worker and four total slots to limit concurrent model memory. Per-job deadlines and local provider socket timeouts are enforced. Jobs are not durable across process restart; ordinary `POST /api/chat` remains synchronous. See `docs/evidence/` for synthetic API/stream tests and the real local conversation sample.

## Persistent records

- **Identity:** versioned constitution and display name. It is loaded from SQLite, then passed to a provider as system context.
- **Memory:** subject/predicate/value, assertion type, source, confidence, evidence, timestamps, status, and relations. Contradictory facts are retained and marked; explicit corrections supersede earlier versions while preserving history. Recall excludes superseded records by default.
- **Goals and tasks:** priority queue, bounded internal actions, attempt count, state transitions, and idempotency keys. Tasks are claimed transactionally. A process restart requeues `running` tasks; blocked tasks wait for explicit resume.
- **Checkpoints and events:** JSON state per thread plus an append-only event history.
- **Curiosity and learning:** unanswered knowledge gaps are stored in a bounded, deduplicated local queue. There is no automatic web fetch. Explicit preferences and outcomes are persisted; the system does not infer a preference from one accepted outcome or change model weights.
- **Initiative:** persistent interests, inferred system hypotheses from repeated technical signals, initiative scores, suggestions, and project progress are appended to the event ledger. Ranking combines the persisted constitution, behavioral traits and state, explicit interests, preference memories, open questions, active goals, recent outcomes, operational health, utility, curiosity, resources, and risk. Each suggestion identifies its source, evidence class, hypothesis, score factors, and required authorization. A low-risk local review may start as an internal goal; accepting other suggestions creates only an internal plan.
- **Personality and interaction:** a versioned local profile stores behavioral traits, current computational mode, humor and name preferences, explicit inside jokes, and interaction history. The provider adapter receives these instructions with each free-form request, while the initiative engine reads traits and state locally. The persona uses broad traits in an original voice; it does not claim human feelings, consciousness, or a romantic/familial relationship. A provider change retains the profile and recent conversation context.
- **Self-improvement and evolution:** persistent version inventory, failure observations, deduplicated cycles, system review goals, proposals, patch hashes, and release history are stored in SQLite events. The autonomous loop can query PyPI and GitHub metadata once daily, without sending Aethel data or fetching source code. A running local model can draft a narrowly scoped diff. Candidates are copied to separate immutable stable and per-proposal experimental trees; only `src/aethel/` diffs are accepted. Tests and execution are blocked until an independently verified OS sandbox runner exists. Versioned release activation checks test, sandbox, integrity, provenance, license, and sensitive-change evidence. Automatic promotion is limited to explicitly allowlisted licenses and non-sensitive releases; the allowlist is empty by default. The previous active interpreter is retained for rollback.

## Thirteen pillars: current implementation boundary

| Pillar | Implementation in this build | State |
|---|---|---|
| Intelligence | Offline core; provider-independent complexity/privacy router; loopback-only Ollama-compatible provider; optional explicit-key Pydantic AI/Groq adapter | Qwen2.5 1.5B CPU inference measured, and remains unqualified as primary. Direct memory operations stay core-controlled. Router classification/privacy selection, local SSE, cancellation, deadlines and async API are tested. One real Ollama route/execution is measured; Groq is disabled and unvalidated, so hybrid routing is incomplete |
| Perception | OpenCV grayscale frame difference; structured motion events; camera/depth/object-tracker/person/localizer protocols; fail-closed unconfigured adapters | Synthetic frames and video tested; no camera, object/person/depth model, tracker, or spatial-localization adapter |
| Memory | Temporal SQLite records, factual/hypothesis labels, conflict/correction handling | Tested across database reopen |
| Autonomy, motivation, and goals | Background polling loop with transactional claims and restart recovery; prioritized user/system goals; bounded internal task runner | Internal actions tested; no external task executor |
| Learning and curiosity | Explicit preference/outcome history; bounded unanswered-question ledger | Persistence tested; outcomes do not change model weights; curiosity alone does not fetch the web |
| Self-improvement and evolution | Persistent observe → research → propose loop; dependency inventory; metadata-only public research; stable/experimental source snapshots; test comparison interface; versioned release pointer and rollback | Static source proposals can be prepared. No sandbox runner is configured, so candidate execution, staged dependency installation, validation, and promotion remain blocked |
| Internal state | Database health, disk-space summary, active focus; no subjective emotion model | Tested at startup; health monitor is not a Windows service |
| Communication | Persistent constitution, Portuguese response policy, API and browser client | Offline commands/UI tested; local Qwen PT-BR turns were evaluated, with inconsistent empathy, humor, and instruction following |
| Situational awareness | Sensor readings, pose, confidence, staleness calculation | Pure software tests; no sensor stream |
| Body/action | Differential-drive simulation state, expiry, velocity limits, latched stop; navigation goal/result/stop protocols and ROS 2 contract | In-memory safety and interface guards tested; no Gazebo/Webots/ROS adapter |
| Operational preservation | Health check, WAL database, safe backup, recovery queue, bounded logs, robot stop state | Core tests passed; no power-loss or disk-full fault injection |
| Initiative | Persistent computational interests; weighted ranking from constitution, memories, questions, goals, experience, internal state, usefulness, curiosity, resources, and risk; spontaneous suggestions with evidence/authorization labels | Ranking and project continuity tested. Research beyond bounded existing metadata, experimental execution, and external actions still require sandbox or authorization |
| Personality and identity dynamics | Persistent behavioral traits, feminine Portuguese presentation, adaptive computational modes, humor/name preferences, explicit inside jokes, and recent interaction continuity; local controls survive provider changes; traits and current mode adjust initiative ranking | Prompt now prioritizes direct answers, concrete empathy, evidence-based disagreement and requested harmless humor. Fixed five-turn PT-BR live evaluation uses the real local model with a temporary database and requires manual review; it does not confer production qualification. Prior four-turn sample had empathy/humor failures |

## Data boundaries

The default database and rotating logs are local and unencrypted. API tokens are hashed; conversation text and memory contents are stored in plaintext in the SQLite event/checkpoint records. Use a Windows account with a protected profile and do not enter passwords, API keys, or other secrets into Aethel. Backups contain the same data and need the same protection.
