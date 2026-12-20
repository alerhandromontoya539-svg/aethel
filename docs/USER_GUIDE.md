# User guide

## First launch

~~~powershell
$Python = Join-Path $env:LOCALAPPDATA 'Aethel\venv\Scripts\python.exe'
& $Python -m aethel token create desktop-ui
& $Python -m aethel serve
~~~

The token is printed once. Paste it into the local browser page. It is kept in session storage until that browser tab/session ends. `/health` is public and reveals only that the local server responds; every API route requires authentication.

## Chat and memory

The default build is offline and honest about not having a language model. It supports:

- `/remember subject | predicate | value [| fact|hypothesis|preference]`
- `/correct subject | predicate | corrected value`
- `/recall search terms`
- `/goal objective`
- `/goals`, `/run [count]`, `/status`, `/identity`, `/memory`
- `/curiosity` lists unanswered knowledge gaps; `/resolve ID | answer` closes one.
- `/initiatives` lists persistently ranked suggestions, evidence classes, hypotheses, project counts, and authorization gates.
- `/personality` shows the current computational mode and persistent interaction preferences.
- `/style` lists controls; use `/style humor_level=0.3`, `/style teasing_level=0.2`, `/style preferred_name=Andrew`, `/style use_casual_name=true`, or `/style jokes_allowed=false` to adjust them.
- `/joke add texto`, `/joke list`, and `/joke remove ID` explicitly manage remembered inside jokes.

Conflicting facts remain visible as conflicts. A correction supersedes active earlier fact/correction records and preserves them in history. A hypothesis remains labeled as a hypothesis.

## Goals and autonomy

User goals are decomposed into internal review/verification tasks. The server starts the background loop by default. It performs no shell command, arbitrary URL fetch, account operation, or model-written code execution. Unknown task actions block their goal. After resolving the blocker, use the API `POST /api/resume` or `aethel resume GOAL_ID`; then the same allowlisted runner continues. `/api/run` is an authenticated explicit one-shot operation.

System goals include contradiction review and low-risk, internal initiative plans. The initiative engine ranks opportunities from Aethel's persisted constitution, interests, preference memories, questions, goals, prior outcomes, and local health. It labels observations separately from hypotheses and does not claim human feelings. The browser presents new suggestions and refreshes while visible; accepting one creates only an internal plan. Network research beyond the fixed-host metadata checks, downloads, installations, spending, and permission changes are not authorized by accepting a suggestion.

When offline recall finds no relevant memory, Aethel records a bounded question in its curiosity ledger. The queue does not browse or contact the internet. Resolve a gap after obtaining a trustworthy answer, or leave it open for later review.

Interests and initiative projects are stored in the event history and survive a restart. Add an explicit computational interest in the browser panel. Automatic starts are limited to one safe internal project per day; external work remains gated. User-reported outcomes are labeled unverified until system evidence exists.

## Personality

The behavioral profile is stored separately from model weights. It combines stable traits with adjustable humor and teasing levels, a preferred name, an optional casual name, explicit inside jokes, and the last four exchanges in the same conversation thread. The authenticated browser panel also edits preferences and lets you remove a remembered joke. Explicit feedback such as “Aethel, menos sarcasmo” or “me chame de Andy” updates preferences persistently; inferred feedback is not treated as permission for external actions. High-stakes or sensitive topics suppress humor, and repeated task failures can put the system into a task-focused recovery mode.

When a provider is configured, its request includes the personality instructions, up to five explicit inside jokes, selected memory matches, and up to four recent turns from that thread. A remote provider therefore receives that context along with the current message. The offline mode preserves the profile and controls but cannot produce open-ended expressive language without a language model. The modes are computational communication settings, not claims of feelings or consciousness.

## Backups and logs

~~~powershell
& $Python -m aethel backup 'D:\AethelBackups\aethel-2026-10-29.sqlite3'
~~~

Backups refuse to overwrite an existing destination or the live database. The service writes a rotating log under the local Aethel data directory. Conversation text is retained in the SQLite event/checkpoint store; treat that database, its logs, and backups as private plaintext.
