# Operations and recovery

## Normal stop and restart

Stop the console server with Ctrl+C. The SQLite connection is short-lived per operation and closes its Windows file handle. SQLite uses WAL mode. On next startup, any `running` internal task is moved back to `pending`; tasks are safe to re-run because the allowlisted actions only inspect or record internal state.

## Recovery steps

1. Stop Aethel.
2. Copy the SQLite database and its `-wal`/`-shm` siblings as a group, or make a consistent backup with `aethel backup DESTINATION` while the service is running.
3. If a goal is blocked, inspect `/api/goals`, resolve the stated blocker, and explicitly resume it.
4. Restart Aethel and check `/api/status` and the local rotating log.
5. Restore a backup only while Aethel is stopped. Keep the damaged file aside instead of overwriting it.

`doctor` reports runtime availability without printing the data directory. `self-check` runs the repository test suite. The internal SQLite check is performed when the service starts. There is no Windows service registration, automatic restore, crash dump upload, remote telemetry, or self-repair of database corruption.

## Failure behavior

- An unavailable optional provider produces a bounded user-facing error; the SQLite core remains available.
- Unconfigured speech or object detection fails explicitly. No fallback pretends a model ran.
- The robot simulation begins with a latched stop. Velocity is limited, command expiry and watchdog stop motion, and stop reset requires simulation plus operator confirmation.
- Evolution observations, goals, proposals, patch hashes, metadata findings, experiment records, and release transitions are stored in the event ledger. A local loopback model may draft a source patch; the system prepares it in a separate experimental tree but will not execute it until an independently verified OS sandbox runner is configured.
- Computational interests, initiative suggestions, project-to-goal links, evidence classes, and user dismissals are also stored in the event ledger. Restarting resumes the project view from those records without duplicating a completed or dismissed suggestion.
- `aethel serve` checks exact-host public metadata once daily by default; start with `--disable-public-update-checks` to keep evolution offline. No Aethel memory, prompts, source, or credentials are sent in these checks.
- `scripts/stage-update.ps1` only creates a versioned source copy and hash. It does not install dependencies. A release pointer changes only after a matching sandbox-validation event, passing `pip check`, source-integrity, provenance, license, and explicit sensitive-change checks. Keep the previous release until the candidate has run safely and rollback has been verified.
