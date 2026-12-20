from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from aethel.domain import GoalOrigin
from aethel.planner import GoalPlanner
from aethel.storage import Storage


class EvolutionError(RuntimeError):
    pass


class SandboxUnavailable(EvolutionError):
    pass


@dataclass(slots=True)
class LatestRelease:
    package: str
    version: str
    license_reported: str
    metadata_url: str
    source_url: str
    wheel_url: str
    wheel_filename: str
    wheel_sha256: str
    published_at: str


class VersionSource(Protocol):
    def latest(self, package: str) -> LatestRelease: ...


class PatchGenerator(Protocol):
    def generate(self, title: str, rationale: str) -> str: ...


class ModelPatchGenerator:
    """Asks the configured provider for a source diff; output is untrusted and never executed here."""

    def __init__(self, provider: Any) -> None:
        self.provider = provider

    def generate(self, title: str, rationale: str) -> str:
        system = (
            "You propose a minimal unified git diff for Aethel. Output only a standard git diff. "
            "Change only files under src/aethel/. Do not change tests, dependencies, scripts, "
            "security policy, permissions, networking, credentials, or hardware interfaces. "
            "Do not claim tests passed. The patch will be inspected and tested in an OS sandbox."
        )
        user = f"Observed limitation: {title}\nEvidence: {rationale}\nReturn a minimal diff or an empty response if no safe fix is justified."
        return self.provider.generate(system, user)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class PyPIMetadataSource:
    """Read-only PyPI metadata client pinned to pypi.org and files.pythonhosted.org."""

    API_HOST = "pypi.org"
    ARTIFACT_HOST = "files.pythonhosted.org"
    MAX_BYTES = 2_000_000

    def __init__(self, timeout_seconds: float = 5.0) -> None:
        self.timeout_seconds = min(max(timeout_seconds, 1.0), 10.0)
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def latest(self, package: str) -> LatestRelease:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", package):
            raise ValueError("invalid package name")
        url = f"https://{self.API_HOST}/pypi/{quote(package, safe='')}/json"
        request = Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "Aethel-update-check/0.1"},
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self.timeout_seconds) as response:
                final = urlsplit(response.geturl())
                if final.scheme != "https" or final.hostname != self.API_HOST:
                    raise EvolutionError("PyPI metadata response left the exact HTTPS host")
                if response.headers.get_content_type() != "application/json":
                    raise EvolutionError("PyPI metadata response was not JSON")
                body = response.read(self.MAX_BYTES + 1)
                if len(body) > self.MAX_BYTES:
                    raise EvolutionError("PyPI metadata exceeded the response limit")
        except HTTPError as exc:
            if 300 <= exc.code < 400:
                raise EvolutionError("PyPI redirects are disabled") from exc
            raise EvolutionError(f"PyPI returned HTTP {exc.code}") from exc
        except URLError as exc:
            raise EvolutionError("PyPI is unavailable or timed out") from exc

        try:
            data = json.loads(body)
            info = data["info"]
            version = str(info["version"])
            files = data["urls"]
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise EvolutionError("PyPI metadata did not match the expected schema") from exc
        canonical = lambda value: re.sub(r"[-_.]+", "-", value).casefold()
        if canonical(str(info.get("name", ""))) != canonical(package):
            raise EvolutionError("PyPI metadata package name did not match the requested project")
        wheels = [
            item for item in files
            if item.get("packagetype") == "bdist_wheel" and not item.get("yanked", False)
        ]
        compatible = [
            item for item in wheels
            if item.get("filename", "").endswith("py3-none-any.whl")
            or "win_amd64" in item.get("filename", "")
            or "abi3-win_amd64" in item.get("filename", "")
        ]
        if not compatible:
            raise EvolutionError("latest release has no unyanked universal or Windows x64 wheel")
        wheel = sorted(compatible, key=lambda item: ("py3-none-any" not in item["filename"], item["filename"]))[0]
        artifact = urlsplit(str(wheel.get("url", "")))
        digest = str(wheel.get("digests", {}).get("sha256", ""))
        if (
            artifact.scheme != "https"
            or artifact.hostname != self.ARTIFACT_HOST
            or artifact.username
            or artifact.password
            or not re.fullmatch(r"[a-fA-F0-9]{64}", digest)
        ):
            raise EvolutionError("PyPI artifact origin or SHA-256 metadata failed validation")
        license_reported = str(info.get("license_expression") or info.get("license") or "").strip()
        if not license_reported:
            classifiers = info.get("classifiers", [])
            license_reported = next(
                (item.rsplit("::", 1)[-1].strip() for item in classifiers if item.startswith("License ::")),
                "unknown",
            )
        source_url = ""
        for label, candidate in (info.get("project_urls") or {}).items():
            if any(word in label.casefold() for word in ("source", "repository", "github")):
                parsed = urlsplit(str(candidate))
                if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
                    source_url = str(candidate)
                    break
        return LatestRelease(
            package=package,
            version=version,
            license_reported=license_reported,
            metadata_url=url,
            source_url=source_url,
            wheel_url=artifact._replace(fragment="").geturl(),
            wheel_filename=str(wheel["filename"]),
            wheel_sha256=digest.lower(),
            published_at=str(wheel.get("upload_time_iso_8601", "")),
        )


@dataclass(slots=True)
class TechnologyCandidate:
    name: str
    description: str
    repository_url: str
    license_spdx: str
    last_pushed_at: str
    stars: int


class GitHubRepositorySource:
    """Small unauthenticated repository search with fixed query templates and no code fetch."""

    API_HOST = "api.github.com"
    MAX_BYTES = 1_000_000
    TOPIC_QUERIES = {
        "agents": "topic:agent-framework language:Python",
        "memory": "topic:memory topic:knowledge-graph language:Python",
        "robotics": "topic:ros2 robotics language:Python",
        "vision": "topic:computer-vision opencv language:Python",
    }

    def __init__(self, timeout_seconds: float = 5.0) -> None:
        self.timeout_seconds = min(max(timeout_seconds, 1.0), 10.0)
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def search(self, topic: str) -> list[TechnologyCandidate]:
        if topic not in self.TOPIC_QUERIES:
            raise ValueError("technology query is outside the fixed allowlist")
        query = urlencode({"q": self.TOPIC_QUERIES[topic], "sort": "updated", "order": "desc", "per_page": "5"})
        url = f"https://{self.API_HOST}/search/repositories?{query}"
        request = Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "Aethel-open-source-research/0.1",
            },
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self.timeout_seconds) as response:
                final = urlsplit(response.geturl())
                if final.scheme != "https" or final.hostname != self.API_HOST:
                    raise EvolutionError("GitHub response left the exact HTTPS API host")
                if response.headers.get_content_type() != "application/json":
                    raise EvolutionError("GitHub repository search response was not JSON")
                body = response.read(self.MAX_BYTES + 1)
                if len(body) > self.MAX_BYTES:
                    raise EvolutionError("GitHub response exceeded the configured size limit")
        except HTTPError as exc:
            if 300 <= exc.code < 400:
                raise EvolutionError("GitHub redirects are disabled") from exc
            raise EvolutionError(f"GitHub API returned HTTP {exc.code}") from exc
        except URLError as exc:
            raise EvolutionError("GitHub API is unavailable or timed out") from exc
        try:
            items = json.loads(body)["items"]
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise EvolutionError("GitHub search response did not match the expected schema") from exc
        candidates: list[TechnologyCandidate] = []
        for item in items[:5]:
            repo_url = urlsplit(str(item.get("html_url", "")))
            if repo_url.scheme != "https" or repo_url.hostname != "github.com":
                continue
            license_info = item.get("license") or {}
            candidates.append(
                TechnologyCandidate(
                    name=str(item.get("full_name", "unknown"))[:160],
                    description=str(item.get("description") or "")[:500],
                    repository_url=repo_url.geturl(),
                    license_spdx=str(license_info.get("spdx_id") or "unknown")[:80],
                    last_pushed_at=str(item.get("pushed_at") or "")[:40],
                    stars=max(0, int(item.get("stargazers_count") or 0)),
                )
            )
        return candidates


@dataclass(slots=True)
class EvolutionPolicy:
    inventory_interval_hours: int = 24
    public_update_checks: bool = True
    public_update_interval_hours: int = 24
    max_packages_per_check: int = 8
    experiment_timeout_seconds: int = 900
    auto_promote_non_sensitive: bool = True
    approved_license_ids: set[str] = field(default_factory=set)


@dataclass(slots=True)
class SandboxTestResult:
    sandbox_id: str
    sandbox_verified: bool
    return_code: int
    tests_run: int
    failures: int
    errors: int
    duration_seconds: float
    metrics: dict[str, float] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return (
            self.sandbox_verified
            and self.return_code == 0
            and self.tests_run > 0
            and self.failures == 0
            and self.errors == 0
            and self.metrics.get("skipped_tests", 0.0) == 0.0
        )


class SandboxRunner(Protocol):
    verified: bool

    def run_tests(
        self,
        project_root: Path,
        timeout_seconds: int,
        python_executable: Path | None = None,
    ) -> SandboxTestResult: ...


class UnconfiguredSandboxRunner:
    verified = False

    def run_tests(
        self,
        project_root: Path,
        timeout_seconds: int,
        python_executable: Path | None = None,
    ) -> SandboxTestResult:
        del project_root, timeout_seconds, python_executable
        raise SandboxUnavailable(
            "Experimental tests are blocked: no independently verified OS sandbox backend is configured."
        )


def _ignored_source(_directory: str, names: list[str]) -> set[str]:
    ignored = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "aethel.egg-info"}
    return {name for name in names if name in ignored or name.endswith(".egg-info")}


def tree_sha256(root: Path) -> str:
    root = root.resolve()
    digest = hashlib.sha256()
    items = list(root.rglob("*"))
    if any(item.is_symlink() for item in items):
        raise EvolutionError("version tree contains a symbolic link")
    for path in sorted(item for item in items if item.is_file()):
        relative = path.relative_to(root)
        if any(part in {".git", ".venv", "venv", "__pycache__", ".pytest_cache"} or part.endswith(".egg-info") for part in relative.parts):
            continue
        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def _path_has_symlink(root: Path, path: Path) -> bool:
    base = Path(os.path.abspath(root))
    target = Path(os.path.abspath(path))
    try:
        relative = target.relative_to(base)
    except ValueError:
        return True
    if ".." in relative.parts:
        return True
    current = base
    if current.is_symlink():
        return True
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def _safe_patch_path(path: str) -> str:
    if path == "/dev/null":
        return path
    normalized = path[2:] if path.startswith(("a/", "b/")) else path
    parsed = PurePosixPath(normalized)
    if (
        not normalized
        or normalized.startswith("/")
        or "\\" in normalized
        or ":" in normalized
        or any(part in {"", ".", ".."} for part in parsed.parts)
        or not normalized.startswith("src/aethel/")
    ):
        raise EvolutionError("experimental patches may only change src/aethel files")
    return normalized


def _validate_patch_paths(patch: str) -> None:
    if not patch.strip() or len(patch.encode("utf-8")) > 100_000:
        raise EvolutionError("a non-empty unified diff under 100 KiB is required")
    if "GIT binary patch" in patch or r"\ No newline at end of file" in patch:
        raise EvolutionError("binary patches and newline-sensitive patches are not accepted")
    blocks = [line for line in patch.splitlines() if line.startswith("diff --git ")]
    if not blocks:
        raise EvolutionError("patch must use standard git unified-diff headers")
    for line in blocks:
        fields = line.split(" ")
        if len(fields) != 4:
            raise EvolutionError("quoted or ambiguous patch paths are not accepted")
        old_path, new_path = fields[2], fields[3]
        if old_path == new_path == "/dev/null":
            raise EvolutionError("patch has no file target")
        old_safe = _safe_patch_path(old_path) if old_path != "/dev/null" else old_path
        new_safe = _safe_patch_path(new_path) if new_path != "/dev/null" else new_path
        if old_safe != "/dev/null" and new_safe != "/dev/null" and old_safe != new_safe:
            raise EvolutionError("rename-style diffs are not accepted in experiments")
    for line in patch.splitlines():
        if line.startswith(("--- ", "+++ ")):
            target = line[4:].split("\t", 1)[0].strip()
            if target != "/dev/null":
                _safe_patch_path(target)
        if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ", "old mode ", "new mode ")):
            raise EvolutionError("rename, copy, and file-mode changes are not accepted in experiments")


class EvolutionWorkspace:
    """Immutable stable snapshot plus non-overwriting experimental workspaces."""

    def __init__(self, source_root: Path, data_dir: Path) -> None:
        self.source_root = source_root.resolve()
        self.data_root = data_dir.resolve()
        root = self.data_root / "evolution"
        if root.is_symlink():
            raise EvolutionError("evolution workspace root cannot be a symbolic link")
        self.root = root
        self.stable_root = root / "stable"
        self.experimental_root = root / "experimental"

    def ensure_stable_snapshot(self) -> tuple[Path, str]:
        if not self.source_root.is_dir():
            raise EvolutionError("project source root is unavailable")
        if self.stable_root.is_symlink() or self.experimental_root.is_symlink():
            raise EvolutionError("stable and experimental roots cannot be symbolic links")
        if any(path.is_symlink() for path in self.source_root.rglob("*")):
            raise EvolutionError("project source tree contains a symbolic link")
        version_hash = tree_sha256(self.source_root)
        destination = self.stable_root / version_hash
        if destination.exists():
            if tree_sha256(destination) != version_hash:
                raise EvolutionError("stable snapshot integrity check failed")
            return destination, version_hash
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.source_root, destination, ignore=_ignored_source, symlinks=True)
        if tree_sha256(destination) != version_hash:
            raise EvolutionError("stable snapshot did not match the source tree")
        return destination, version_hash

    def prepare_experiment(self, proposal_id: str, patch: str) -> tuple[Path, str, str]:
        if not re.fullmatch(r"[A-Fa-f0-9-]{36}", proposal_id):
            raise EvolutionError("proposal ID is invalid")
        _validate_patch_paths(patch)
        stable_path, stable_hash = self.ensure_stable_snapshot()
        candidate = self.experimental_root / proposal_id / str(uuid4())
        if candidate.exists():
            raise EvolutionError("experimental workspace already exists and will not be overwritten")
        if candidate.parent.is_symlink() or self.experimental_root.is_symlink():
            raise EvolutionError("experimental workspace path cannot contain a symbolic link")
        candidate.parent.mkdir(parents=True, exist_ok=True)
        if candidate.parent.is_symlink() or self.experimental_root.is_symlink() or candidate.is_symlink():
            raise EvolutionError("experimental workspace path cannot contain a symbolic link")
        shutil.copytree(stable_path, candidate, ignore=_ignored_source, symlinks=True)
        git = shutil.which("git")
        if not git:
            raise EvolutionError("Git is required to apply a proposal diff to the experimental copy")
        env = os.environ.copy()
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_CONFIG_GLOBAL"] = str(candidate / ".no-global-git-config")
        try:
            subprocess.run([git, "init", "--quiet"], cwd=candidate, env=env, check=True, timeout=10, capture_output=True)
            subprocess.run(
                [git, "apply", "--check", "--whitespace=error", "-"],
                cwd=candidate, env=env, input=patch, text=True, check=True, timeout=15, capture_output=True,
            )
            subprocess.run(
                [git, "apply", "--whitespace=error", "-"],
                cwd=candidate, env=env, input=patch, text=True, check=True, timeout=15, capture_output=True,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            raise EvolutionError("proposal diff could not be safely applied to the experimental copy") from exc
        candidate_hash = tree_sha256(candidate)
        return candidate, stable_hash, candidate_hash


@dataclass(slots=True)
class PromotionEvidence:
    source_verified: bool
    integrity_verified: bool
    license_reviewed: bool
    license_id: str
    sandbox_verified: bool
    tests_passed: bool
    sensitive_change: bool | None = None
    sensitive_change_authorized: bool = False


class ReleasePointer:
    """Atomic active-venv pointer with retained previous release for rollback."""

    def __init__(self, data_dir: Path, storage: Storage, agent_id: str) -> None:
        self.data_root = data_dir.resolve()
        self.release_root = self.data_root / "releases"
        self.pointer_file = self.data_root / "active-release.json"
        self.history_file = self.data_root / "release-history.jsonl"
        self.storage = storage
        self.agent_id = agent_id
        self._state_lock = threading.Lock()

    def current(self) -> dict[str, Any] | None:
        if not self.pointer_file.is_file():
            return None
        try:
            payload = json.loads(self.pointer_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EvolutionError("active release pointer is unreadable") from exc
        active = payload.get("active")
        if not isinstance(active, dict):
            raise EvolutionError("active release pointer has an invalid schema")
        return payload

    def _write(self, payload: dict[str, Any]) -> None:
        self.data_root.mkdir(parents=True, exist_ok=True)
        transaction_id = str(uuid4())

        def append_history(phase: str) -> None:
            record = {"transaction_id": transaction_id, "phase": phase, "pointer": payload}
            with self.history_file.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
                stream.flush()
                os.fsync(stream.fileno())

        append_history("prepared")
        temporary = self.pointer_file.with_name(f".{self.pointer_file.name}.{uuid4().hex}.tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.pointer_file)
        append_history("committed")

    def promote(
        self,
        staging_path: Path,
        evidence: PromotionEvidence,
        *,
        automatic: bool = False,
        approved_license_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        with self._state_lock:
            return self._promote(
                staging_path,
                evidence,
                automatic=automatic,
                approved_license_ids=approved_license_ids,
            )

    def _promote(
        self,
        staging_path: Path,
        evidence: PromotionEvidence,
        *,
        automatic: bool,
        approved_license_ids: set[str] | None,
    ) -> dict[str, Any]:
        if staging_path.is_symlink() or self.release_root.is_symlink() or _path_has_symlink(self.release_root, staging_path):
            raise EvolutionError("release paths cannot contain a symbolic link")
        root = self.release_root.resolve()
        stage = staging_path.resolve()
        if stage == root or not stage.is_relative_to(root):
            raise EvolutionError("release must be staged in the versioned releases directory")
        manifest_path = stage / "aethel-release.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise EvolutionError("staging release manifest is missing")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EvolutionError("staging release manifest is unreadable") from exc
        raw_python = Path(str(manifest.get("python", "")))
        raw_source = Path(str(manifest.get("source", "")))
        if _path_has_symlink(stage, raw_python) or _path_has_symlink(stage, raw_source):
            raise EvolutionError("staged release source and interpreter cannot traverse symbolic links")
        python_path = raw_python.resolve()
        source_path = raw_source.resolve()
        if (
            not python_path.is_file()
            or not python_path.is_relative_to(stage)
            or not source_path.is_dir()
            or not source_path.is_relative_to(stage)
            or tree_sha256(source_path) != manifest.get("source_sha256")
            or manifest.get("tests_passed") is not True
            or manifest.get("pip_check_passed") is not True
        ):
            raise EvolutionError("staging release lacks passing tests, pip check, or a contained interpreter")
        validation = next(
            (
                event for event in self.storage.list_events(self.agent_id, 1000)
                if event["event_type"] == "evolution.staged_release_validation"
                and event["payload"].get("path") == str(stage)
                and event["payload"].get("source_sha256") == manifest.get("source_sha256")
            ),
            None,
        )
        if validation is None or validation["payload"].get("status") != "validated":
            raise EvolutionError("release has no matching sandbox-validation record in the persistent event ledger")
        required = {
            "source_verified": evidence.source_verified,
            "integrity_verified": evidence.integrity_verified,
            "license_reviewed": evidence.license_reviewed and bool(evidence.license_id.strip()),
            "sandbox_verified": evidence.sandbox_verified,
            "tests_passed": evidence.tests_passed,
        }
        missing = [key for key, passed in required.items() if not passed]
        if missing:
            raise EvolutionError("release validation evidence missing: " + ", ".join(missing))
        if evidence.sensitive_change and not evidence.sensitive_change_authorized:
            raise EvolutionError("sensitive release changes require explicit operator authorization")
        if evidence.sensitive_change is None:
            raise EvolutionError("release must be explicitly classified as sensitive or non-sensitive")
        if automatic:
            approved = {value.casefold() for value in (approved_license_ids or set())}
            if not evidence.license_id.strip().casefold() in approved:
                raise EvolutionError("automatic promotion requires a license on the explicit allowlist")
            if evidence.sensitive_change:
                raise EvolutionError("sensitive changes cannot be promoted automatically")
        if manifest.get("sandbox_verified") is not True:
            raise EvolutionError("staging manifest does not record sandbox-verified tests")
        previous = (self.current() or {}).get("active")
        if previous is None:
            initial_python = self.data_root / "venv" / "Scripts" / "python.exe"
            if initial_python.is_file():
                previous = {
                    "path": str(initial_python.parent.parent),
                    "python": str(initial_python),
                    "version": "initial-stable",
                    "known_stable": True,
                }
        active = {
            "path": str(stage),
            "python": str(python_path),
            "source": str(source_path),
            "version": str(manifest.get("version", "unknown")),
            "lock_sha256": str(manifest.get("lock_sha256", "")),
            "tests_passed": True,
            "sandbox_verified": True,
            "license_id": evidence.license_id,
            "source_sha256": str(manifest.get("source_sha256", "")),
            "activated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        payload = {"active": active, "previous": previous}
        self._write(payload)
        self.storage.append_event(
            self.agent_id,
            "evolution.release_promoted",
            {"version": active["version"], "path": active["path"], "previous": previous, "sensitive_change": evidence.sensitive_change},
        )
        return payload

    def rollback(self, reason: str) -> dict[str, Any]:
        with self._state_lock:
            return self._rollback(reason)

    def _rollback(self, reason: str) -> dict[str, Any]:
        payload = self.current()
        if not payload or not isinstance(payload.get("previous"), dict):
            raise EvolutionError("no previous release is available for rollback")
        previous = payload["previous"]
        current = payload["active"]
        python_path = Path(str(previous.get("python", ""))).resolve()
        legacy_stable = (self.data_root / "venv").resolve()
        if not python_path.is_file() or not (
            python_path.is_relative_to(self.release_root.resolve())
            or python_path.is_relative_to(legacy_stable)
        ):
            raise EvolutionError("previous release interpreter is missing or outside the releases directory")
        restored = {"active": previous, "previous": current}
        self._write(restored)
        self.storage.append_event(
            self.agent_id,
            "evolution.release_rolled_back",
            {"restored_version": previous.get("version", "unknown"), "reason": reason[:500]},
        )
        return restored


class EvolutionEngine:
    """Persistent observe-to-proposal loop with fail-closed experiment execution."""

    FAILURE_EVENTS = {
        "model.request_failed",
        "model.perception_request_failed",
        "autonomy.loop_error",
    }

    def __init__(
        self,
        storage: Storage,
        agent_id: str,
        project_root: Path,
        data_dir: Path,
        planner: GoalPlanner | None = None,
        version_source: VersionSource | None = None,
        technology_source: GitHubRepositorySource | None = None,
        sandbox: SandboxRunner | None = None,
        policy: EvolutionPolicy | None = None,
    ) -> None:
        self.storage = storage
        self.agent_id = agent_id
        self.project_root = project_root.resolve()
        self.data_dir = data_dir.resolve()
        self.planner = planner
        self.version_source = version_source
        self.technology_source = technology_source
        self.patch_generator: PatchGenerator | None = None
        self.sandbox = sandbox or UnconfiguredSandboxRunner()
        self.policy = policy or EvolutionPolicy()
        self.workspace = EvolutionWorkspace(self.project_root, self.data_dir)
        self.releases = ReleasePointer(self.data_dir, storage, agent_id)
        self._tick_lock = threading.Lock()

    def _events(self, limit: int = 1000) -> list[dict[str, Any]]:
        return self.storage.list_events(self.agent_id, limit)

    def _event_due(self, event_type: str, interval_hours: int) -> bool:
        latest = next((event for event in self._events(1000) if event["event_type"] == event_type), None)
        if latest is None:
            return True
        try:
            occurred = datetime.fromisoformat(latest["occurred_at"])
            if occurred.tzinfo is None:
                occurred = occurred.replace(tzinfo=timezone.utc)
            return datetime.now(timezone.utc) - occurred >= timedelta(hours=interval_hours)
        except ValueError:
            return True

    def observe(
        self,
        source: str,
        category: str,
        summary: str,
        evidence: dict[str, Any] | None = None,
        *,
        start_cycle: bool = True,
    ) -> str:
        if not source.strip() or not category.strip() or not summary.strip():
            raise ValueError("observation source, category, and summary are required")
        safe_evidence = evidence or {}
        encoded = json.dumps(safe_evidence, ensure_ascii=False, sort_keys=True)
        if len(encoded) > 8_000:
            raise ValueError("observation evidence exceeds 8 KiB")
        fingerprint = hashlib.sha256(
            f"{source.strip()}|{category.strip()}|{summary.strip()}|{encoded}".encode("utf-8")
        ).hexdigest()
        for event in self._events(1000):
            if event["event_type"] == "evolution.observation" and event["payload"].get("fingerprint") == fingerprint:
                observation_id = event["event_id"]
                if start_cycle:
                    self.start_cycle(observation_id)
                return observation_id
        observation_id = self.storage.append_event(
            self.agent_id,
            "evolution.observation",
            {
                "source": source[:100],
                "category": category[:100],
                "summary": summary[:2000],
                "evidence": safe_evidence,
                "fingerprint": fingerprint,
            },
        )
        if start_cycle:
            self.start_cycle(observation_id)
        return observation_id

    def start_cycle(self, observation_id: str) -> str:
        events = self._events(1000)
        existing = next(
            (
                event for event in events
                if event["event_type"] == "evolution.cycle_started"
                and event["payload"].get("observation_id") == observation_id
            ),
            None,
        )
        if existing:
            return str(existing["payload"]["cycle_id"])
        observation = next(
            (event for event in events if event["event_id"] == observation_id and event["event_type"] == "evolution.observation"),
            None,
        )
        if observation is None:
            raise KeyError(observation_id)
        cycle_id = str(uuid4())
        title = f"Evolution review: {observation['payload']['category']}"
        if self.planner:
            planned = self.planner.create(
                title,
                observation["payload"]["summary"],
                priority=20,
                origin=GoalOrigin.SYSTEM,
            )
            goal_id = planned.goal.goal_id
        else:
            goal_id = ""
        self.storage.append_event(
            self.agent_id,
            "evolution.cycle_started",
            {"cycle_id": cycle_id, "observation_id": observation_id, "goal_id": goal_id, "stage": "observe"},
        )
        self.storage.append_event(
            self.agent_id,
            "evolution.stage_changed",
            {"cycle_id": cycle_id, "stage": "identify_limitation", "status": "completed"},
        )
        research_status = "metadata source configured" if self.version_source else "local evidence only; public research source unavailable"
        self.storage.append_event(
            self.agent_id,
            "evolution.stage_changed",
            {"cycle_id": cycle_id, "stage": "research", "status": "recorded", "detail": research_status},
        )
        rationale = (
            f"Observed {observation['payload']['category']} from "
            f"{observation['payload']['source']}: {observation['payload']['summary']}"
        )
        proposal_id = self.storage.propose_improvement(self.agent_id, title, rationale, "")
        self.storage.append_event(
            self.agent_id,
            "evolution.proposal_created",
            {"cycle_id": cycle_id, "observation_id": observation_id, "proposal_id": proposal_id, "code_patch_generated": False},
        )
        if self.patch_generator:
            try:
                patch = self.patch_generator.generate(title, rationale)
                _validate_patch_paths(patch)
                self.storage.update_improvement_patch(self.agent_id, proposal_id, patch)
                self.storage.append_event(
                    self.agent_id,
                    "evolution.patch_generated",
                    {
                        "cycle_id": cycle_id,
                        "proposal_id": proposal_id,
                        "patch_sha256": hashlib.sha256(patch.encode("utf-8")).hexdigest(),
                        "patch_bytes": len(patch.encode("utf-8")),
                    },
                )
                experiment = self.prepare_experiment(proposal_id)
                self.storage.append_event(
                    self.agent_id,
                    "evolution.stage_changed",
                    {
                        "cycle_id": cycle_id,
                        "stage": "test",
                        "status": "blocked",
                        "detail": "Candidate prepared; tests await a verified OS sandbox.",
                        "candidate_sha256": experiment["candidate_sha256"],
                    },
                )
            except Exception as exc:
                self.storage.append_event(
                    self.agent_id,
                    "evolution.stage_changed",
                    {
                        "cycle_id": cycle_id,
                        "stage": "develop",
                        "status": "blocked",
                        "detail": f"Patch generation or validation failed ({type(exc).__name__}); candidate not executed.",
                    },
                )
        else:
            self.storage.append_event(
                self.agent_id,
                "evolution.stage_changed",
                {
                    "cycle_id": cycle_id,
                    "stage": "develop",
                    "status": "blocked",
                    "detail": "No model patch generator or verified OS sandbox is configured.",
                },
            )
        return cycle_id

    def submit_proposal(self, title: str, rationale: str, patch_text: str) -> str:
        if not title.strip() or not rationale.strip():
            raise ValueError("title and rationale are required")
        if len(patch_text.encode("utf-8")) > 100_000:
            raise ValueError("proposal exceeds the 100 KiB review limit")
        proposal_id = self.storage.propose_improvement(
            self.agent_id, title.strip(), rationale.strip(), patch_text
        )
        self.storage.append_event(
            self.agent_id,
            "evolution.proposal_submitted",
            {"proposal_id": proposal_id, "title": title.strip(), "patch_present": bool(patch_text.strip())},
        )
        return proposal_id

    def _direct_pins(self) -> dict[str, str]:
        lock_file = self.project_root / "requirements-win-py311.lock"
        pyproject = self.project_root / "pyproject.toml"
        if not lock_file.is_file() or not pyproject.is_file():
            return {}
        try:
            import tomllib

            project = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        names: set[str] = set()
        optional = project.get("project", {}).get("optional-dependencies", {})
        for values in optional.values():
            for requirement in values:
                match = re.match(r"\s*([A-Za-z0-9_.-]+)", requirement)
                if match:
                    names.add(match.group(1))
        normalized_names = {re.sub(r"[-_.]+", "-", name).casefold() for name in names}
        pins: dict[str, str] = {}
        for line in lock_file.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"\s*([A-Za-z0-9_.-]+)==([^\s;]+)\s*", line)
            if match and re.sub(r"[-_.]+", "-", match.group(1)).casefold() in normalized_names:
                pins[match.group(1)] = match.group(2)
        return pins

    def inventory_versions(self) -> list[dict[str, str]]:
        result: list[dict[str, str]] = []
        project_version = "unknown"
        pyproject = self.project_root / "pyproject.toml"
        if pyproject.is_file():
            try:
                import tomllib

                project_version = str(tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {}).get("version", "unknown"))
            except (OSError, ValueError):
                pass
        try:
            installed_aethel = importlib.metadata.version("aethel")
        except importlib.metadata.PackageNotFoundError:
            installed_aethel = "source checkout"
        result.append({
            "package": "aethel",
            "installed": installed_aethel,
            "pinned": project_version,
            "matches_pin": str(installed_aethel == project_version).lower() if installed_aethel != "source checkout" else "unknown",
        })
        result.append({
            "package": "python-runtime",
            "installed": platform.python_version(),
            "pinned": ">=3.11,<3.13",
            "matches_pin": str((3, 11) <= tuple(int(part) for part in platform.python_version_tuple()[:2]) < (3, 13)).lower(),
        })
        for package, pinned in sorted(self._direct_pins().items(), key=lambda item: item[0].casefold()):
            try:
                installed = importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError:
                installed = "missing"
            result.append({"package": package, "installed": installed, "pinned": pinned, "matches_pin": str(installed == pinned).lower()})
        return result

    def check_public_updates(self) -> list[LatestRelease]:
        if not self.version_source:
            raise EvolutionError("no public version source is configured")
        pins = self._direct_pins()
        packages = list(pins.items())[: self.policy.max_packages_per_check]
        candidates: list[LatestRelease] = []
        failures = 0
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {pool.submit(self.version_source.latest, name): (name, pinned) for name, pinned in packages}
            for future in as_completed(futures):
                name, pinned = futures[future]
                try:
                    release = future.result()
                except Exception as exc:
                    failures += 1
                    self.storage.append_event(
                        self.agent_id,
                        "evolution.version_check_failed",
                        {"package": name, "error_type": type(exc).__name__},
                    )
                    continue
                try:
                    from packaging.version import InvalidVersion, Version

                    if Version(release.version) <= Version(pinned):
                        continue
                except ImportError:
                    failures += 1
                    self.storage.append_event(
                        self.agent_id,
                        "evolution.version_check_failed",
                        {"package": name, "error_type": "version_ordering_unavailable"},
                    )
                    continue
                except InvalidVersion:
                    failures += 1
                    self.storage.append_event(
                        self.agent_id,
                        "evolution.version_check_failed",
                        {"package": name, "error_type": "invalid_version_metadata"},
                    )
                    continue
                self.storage.append_event(
                    self.agent_id,
                    "evolution.update_candidate",
                    {
                        **asdict(release),
                        "installed_pin": pinned,
                        "source_verified": False,
                        "integrity_verified": False,
                        "license_reviewed": False,
                        "status": "metadata_only_review_required",
                    },
                )
                self.observe(
                    "pypi_metadata",
                    "dependency_update_available",
                    f"{name} is pinned at {pinned}; PyPI reports {release.version}.",
                    {"package": name, "pinned": pinned, "latest": release.version, "license_reported": release.license_reported},
                )
                candidates.append(release)
        self.storage.append_event(
            self.agent_id,
            "evolution.version_check_completed",
            {
                "packages_checked": len(packages),
                "updates_found": len(candidates),
                "failures": failures,
                "source": "https://pypi.org",
                "network_requests": len(packages),
            },
        )
        return candidates

    def research_technologies(self) -> dict[str, list[dict[str, Any]]]:
        if not self.technology_source:
            raise EvolutionError("no public technology research source is configured")
        results: dict[str, list[dict[str, Any]]] = {}
        topics = list(self.technology_source.TOPIC_QUERIES)
        with ThreadPoolExecutor(max_workers=min(4, len(topics))) as pool:
            futures = {pool.submit(self.technology_source.search, topic): topic for topic in topics}
            for future in as_completed(futures):
                topic = futures[future]
                try:
                    candidates = future.result()
                except Exception as exc:
                    self.storage.append_event(
                        self.agent_id,
                        "evolution.technology_research_failed",
                        {"topic": topic, "error_type": type(exc).__name__},
                    )
                    continue
                items = [asdict(candidate) for candidate in candidates]
                results[topic] = items
                self.storage.append_event(
                    self.agent_id,
                    "evolution.technology_candidates",
                    {"topic": topic, "candidates": items, "metadata_only": True},
                )
        found = sum(len(items) for items in results.values())
        self.storage.append_event(
            self.agent_id,
            "evolution.technology_research_completed",
            {"topics_checked": len(self.technology_source.TOPIC_QUERIES), "candidates_found": found, "source": "https://api.github.com", "code_fetched": False},
        )
        if found:
            compact_results = {
                topic: [
                    {
                        "name": item["name"],
                        "repository_url": item["repository_url"],
                        "license_spdx": item["license_spdx"],
                        "last_pushed_at": item["last_pushed_at"],
                        "stars": item["stars"],
                    }
                    for item in items[:3]
                ]
                for topic, items in results.items()
            }
            self.observe(
                "public_repository_metadata",
                "technology_review",
                f"Found {found} repository metadata candidate(s) across {len(results)} topics; none were cloned, installed, or executed.",
                {"topics": compact_results},
            )
        return results

    def _observe_runtime_limitations(self) -> int:
        created = 0
        history = self._events(1000)
        existing_observations = [event for event in history if event["event_type"] == "evolution.observation"]
        cooldown = timedelta(hours=6)

        def recently_observed(category: str, source: str) -> bool:
            now = datetime.now(timezone.utc)
            for previous in existing_observations:
                payload = previous["payload"]
                if payload.get("category") != category or payload.get("source") != source:
                    continue
                try:
                    occurred = datetime.fromisoformat(previous["occurred_at"])
                    if occurred.tzinfo is None:
                        occurred = occurred.replace(tzinfo=timezone.utc)
                    if now - occurred < cooldown:
                        return True
                except ValueError:
                    continue
            return False

        for event in history[:100]:
            if event["event_type"] in self.FAILURE_EVENTS:
                if recently_observed("runtime_failure", event["event_type"]):
                    continue
                self.observe(
                    event["event_type"],
                    "runtime_failure",
                    f"Aethel recorded {event['event_type']}; review the associated module and evidence.",
                    {"source_event_id": event["event_id"], "failure": event["payload"]},
                )
                created += 1
                existing_observations.append({
                    "event_type": "evolution.observation",
                    "payload": {"category": "runtime_failure", "source": event["event_type"]},
                    "occurred_at": datetime.now(timezone.utc).isoformat(),
                })
        blocked_seen = False
        for task in self.storage.list_tasks(self.agent_id):
            if task["status"] == "blocked" and not blocked_seen:
                blocked_seen = True
                source = "persistent_task_queue"
                if recently_observed("blocked_capability", source):
                    continue
                self.observe(
                    source,
                    "blocked_capability",
                    f"Task {task['task_id']} is blocked: {task['result'][:300]}",
                    {"task_id": task["task_id"], "action": task["action"], "updated_at": task["updated_at"]},
                )
                created += 1
                existing_observations.append({
                    "event_type": "evolution.observation",
                    "payload": {"category": "blocked_capability", "source": source},
                    "occurred_at": datetime.now(timezone.utc).isoformat(),
                })
                break
        return created

    def tick(self) -> dict[str, int]:
        if not self._tick_lock.acquire(blocking=False):
            return {"observations_created": 0, "updates_found": 0}
        try:
            observations = self._observe_runtime_limitations()
            updates: list[LatestRelease] = []
            if self._event_due("evolution.inventory_checked", self.policy.inventory_interval_hours):
                inventory = self.inventory_versions()
                mismatches = [
                    item for item in inventory
                    if item["installed"] != "missing" and item["matches_pin"] == "false"
                ]
                self.storage.append_event(
                    self.agent_id,
                    "evolution.inventory_checked",
                    {"components": inventory, "mismatches": len(mismatches)},
                )
                for item in mismatches:
                    self.observe(
                        "installed_environment",
                        "dependency_pin_drift",
                        f"{item['package']} installed={item['installed']} pinned={item['pinned']}.",
                        item,
                    )
                    observations += 1
            if (
                self.policy.public_update_checks
                and self.version_source
                and self._event_due("evolution.version_check_completed", self.policy.public_update_interval_hours)
            ):
                updates = self.check_public_updates()
            if (
                self.policy.public_update_checks
                and self.technology_source
                and self._event_due("evolution.technology_research_completed", self.policy.public_update_interval_hours)
            ):
                self.research_technologies()
            return {"observations_created": observations, "updates_found": len(updates)}
        finally:
            self._tick_lock.release()

    def prepare_experiment(self, proposal_id: str) -> dict[str, str]:
        proposal = self.storage.get_improvement_proposal(self.agent_id, proposal_id)
        if proposal is None:
            raise KeyError(proposal_id)
        path, stable_hash, candidate_hash = self.workspace.prepare_experiment(
            proposal_id, proposal["patch_text"]
        )
        event_id = self.storage.append_event(
            self.agent_id,
            "evolution.experiment_prepared",
            {
                "proposal_id": proposal_id,
                "stable_sha256": stable_hash,
                "candidate_sha256": candidate_hash,
                "workspace": str(path),
                "tests_executed": False,
            },
        )
        return {"event_id": event_id, "workspace": str(path), "stable_sha256": stable_hash, "candidate_sha256": candidate_hash}

    def execute_experiment(self, proposal_id: str) -> dict[str, Any]:
        if not getattr(self.sandbox, "verified", False):
            self.storage.append_event(
                self.agent_id,
                "evolution.experiment_blocked",
                {"proposal_id": proposal_id, "reason": "verified_os_sandbox_unavailable"},
            )
            raise SandboxUnavailable(
                "Experimental code remains unexecuted until a verified OS-level sandbox backend is configured."
            )
        prepared = next(
            (
                event for event in self._events(1000)
                if event["event_type"] == "evolution.experiment_prepared"
                and event["payload"].get("proposal_id") == proposal_id
            ),
            None,
        )
        if prepared is None:
            raise KeyError(f"no experimental workspace is registered for proposal {proposal_id}")
        payload = prepared["payload"]
        stable_path = self.workspace.stable_root / payload["stable_sha256"]
        candidate_path = Path(payload["workspace"]).resolve()
        if (
            not stable_path.is_dir()
            or not candidate_path.is_dir()
            or not candidate_path.is_relative_to(self.workspace.experimental_root.resolve())
            or tree_sha256(stable_path) != payload["stable_sha256"]
            or tree_sha256(candidate_path) != payload["candidate_sha256"]
        ):
            raise EvolutionError("stable or experimental workspace integrity check failed")
        timeout = min(max(int(self.policy.experiment_timeout_seconds), 30), 3600)
        baseline = self.sandbox.run_tests(stable_path, timeout)
        candidate = self.sandbox.run_tests(candidate_path, timeout)
        for role, result in (("baseline", baseline), ("candidate", candidate)):
            if not isinstance(result, SandboxTestResult) or not result.sandbox_verified:
                raise SandboxUnavailable(f"{role} test result did not prove verified sandbox execution")
            self.storage.append_event(
                self.agent_id,
                "evolution.experiment_test_result",
                {
                    "proposal_id": proposal_id,
                    "role": role,
                    "sandbox_id": result.sandbox_id,
                    "return_code": result.return_code,
                    "tests_run": result.tests_run,
                    "failures": result.failures,
                    "errors": result.errors,
                    "duration_seconds": result.duration_seconds,
                    "metrics": result.metrics,
                    "passed": result.passed,
                },
            )
        comparable = baseline.tests_run == candidate.tests_run and baseline.tests_run > 0
        validated = comparable and baseline.passed and candidate.passed
        duration_delta = candidate.duration_seconds - baseline.duration_seconds
        comparison = {
            "proposal_id": proposal_id,
            "status": "validated" if validated else "regression_or_incomparable",
            "comparable_test_count": comparable,
            "baseline_tests": baseline.tests_run,
            "candidate_tests": candidate.tests_run,
            "baseline_passed": baseline.passed,
            "candidate_passed": candidate.passed,
            "duration_delta_seconds": duration_delta,
            "candidate_metrics": candidate.metrics,
            "baseline_metrics": baseline.metrics,
        }
        comparison["event_id"] = self.storage.append_event(
            self.agent_id, "evolution.experiment_comparison", comparison
        )
        return comparison

    def validate_staged_release(self, staging_path: Path) -> dict[str, Any]:
        if not getattr(self.sandbox, "verified", False):
            raise SandboxUnavailable("A staged release cannot be tested without a verified OS sandbox.")
        if staging_path.is_symlink() or _path_has_symlink(self.releases.release_root, staging_path):
            raise EvolutionError("staged release path cannot be a symbolic link")
        stage = staging_path.resolve()
        if not stage.is_relative_to(self.releases.release_root.resolve()):
            raise EvolutionError("staged release is outside the versioned release directory")
        manifest_path = stage / "aethel-release.json"
        if manifest_path.is_symlink():
            raise EvolutionError("staged release manifest cannot be a symbolic link")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EvolutionError("staged release manifest is missing or invalid") from exc
        raw_source = Path(str(manifest.get("source", "")))
        raw_python = Path(str(manifest.get("python", "")))
        if _path_has_symlink(stage, raw_source) or _path_has_symlink(stage, raw_python):
            raise EvolutionError("staged source and interpreter cannot traverse symbolic links")
        source_path = raw_source.resolve()
        python_path = raw_python.resolve()
        source_hash = str(manifest.get("source_sha256", ""))
        if (
            not source_path.is_dir()
            or not source_path.is_relative_to(stage)
            or not python_path.is_file()
            or not python_path.is_relative_to(stage)
            or not re.fullmatch(r"[a-f0-9]{64}", source_hash)
            or tree_sha256(source_path) != source_hash
        ):
            raise EvolutionError("staged source or interpreter integrity check failed")
        active = self.releases.current()
        previous = active.get("active") if active else None
        baseline_python = (
            Path(previous["python"]).resolve()
            if previous
            else (self.data_dir / "venv" / "Scripts" / "python.exe").resolve()
        )
        baseline_source = (
            Path(previous["source"]).resolve()
            if previous and previous.get("source")
            else self.project_root
        )
        if not baseline_python.is_file() or not baseline_source.is_dir():
            raise EvolutionError("stable baseline source or interpreter is unavailable")
        timeout = min(max(int(self.policy.experiment_timeout_seconds), 30), 3600)
        baseline = self.sandbox.run_tests(baseline_source, timeout, baseline_python)
        candidate = self.sandbox.run_tests(source_path, timeout, python_path)
        if not baseline.sandbox_verified or not candidate.sandbox_verified:
            raise SandboxUnavailable("sandbox runner did not attest both baseline and staged runs")
        comparable = baseline.tests_run > 0 and baseline.tests_run == candidate.tests_run
        passed = comparable and baseline.passed and candidate.passed
        comparison = {
            "status": "validated" if passed else "regression_or_incomparable",
            "baseline": asdict(baseline),
            "candidate": asdict(candidate),
            "comparable_test_count": comparable,
            "duration_delta_seconds": candidate.duration_seconds - baseline.duration_seconds,
        }
        manifest.update(
            {
                "tests_passed": passed,
                "sandbox_verified": True,
                "test_status": comparison["status"],
                "test_results": comparison,
                "validated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
        )
        temporary = manifest_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(temporary, manifest_path)
        event_id = self.storage.append_event(
            self.agent_id,
            "evolution.staged_release_validation",
            {
                "path": str(stage),
                "version": manifest.get("version"),
                "source_sha256": source_hash,
                **comparison,
            },
        )
        result: dict[str, Any] = {"event_id": event_id, **comparison, "promotion": None}
        if passed and self.policy.auto_promote_non_sensitive:
            try:
                result["promotion"] = self.auto_promote_validated_release(stage)
            except EvolutionError as exc:
                self.storage.append_event(
                    self.agent_id,
                    "evolution.auto_promotion_blocked",
                    {"path": str(stage), "reason": str(exc)[:300]},
                )
        return result

    def promote_release(self, staging_path: Path, evidence: PromotionEvidence) -> dict[str, Any]:
        return self.releases.promote(staging_path, evidence)

    def auto_promote_validated_release(self, staging_path: Path) -> dict[str, Any]:
        """Promote only a fully reviewed non-sensitive release with sandbox evidence."""
        if not self.policy.auto_promote_non_sensitive:
            raise EvolutionError("automatic promotion is disabled by policy")
        if not getattr(self.sandbox, "verified", False):
            raise SandboxUnavailable("automatic promotion requires the configured verified OS sandbox")
        if staging_path.is_symlink() or _path_has_symlink(self.releases.release_root, staging_path):
            raise EvolutionError("staged release path cannot be a symbolic link")
        stage = staging_path.resolve()
        if not stage.is_relative_to(self.releases.release_root.resolve()):
            raise EvolutionError("release must be staged in the versioned release directory")
        try:
            manifest = json.loads((stage / "aethel-release.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EvolutionError("staging release manifest is missing or invalid") from exc
        evidence = PromotionEvidence(
            source_verified=manifest.get("source_verified") is True,
            integrity_verified=manifest.get("integrity_verified") is True,
            license_reviewed=manifest.get("license_reviewed") is True,
            license_id=str(manifest.get("license_id", "")),
            sandbox_verified=manifest.get("sandbox_verified") is True,
            tests_passed=manifest.get("tests_passed") is True,
            sensitive_change=(manifest.get("sensitive_change") if isinstance(manifest.get("sensitive_change"), bool) else None),
        )
        return self.releases.promote(
            stage,
            evidence,
            automatic=True,
            approved_license_ids=self.policy.approved_license_ids,
        )

    def rollback_release(self, reason: str) -> dict[str, Any]:
        return self.releases.rollback(reason)

    def status(self) -> dict[str, Any]:
        events = self._events(1000)
        observations = [event for event in events if event["event_type"] == "evolution.observation"][:100]
        cycles = [event for event in events if event["event_type"] == "evolution.cycle_started"][:100]
        updates = [event for event in events if event["event_type"] == "evolution.update_candidate"][:100]
        technologies = [event for event in events if event["event_type"] == "evolution.technology_candidates"][:100]
        stages: dict[str, dict[str, Any]] = {}
        for event in events:
            if event["event_type"] == "evolution.stage_changed":
                stages.setdefault(event["payload"].get("cycle_id", ""), event["payload"])
        return {
            "stable_experimental": {
                "active_release": self.releases.current(),
                "stable_snapshot": "immutable source snapshot on first experiment",
                "experimental": "versioned per proposal",
                "sandbox_verified": bool(getattr(self.sandbox, "verified", False)),
            },
            "local_inventory": self.inventory_versions(),
            "observations": [event["payload"] | {"event_id": event["event_id"]} for event in observations],
            "cycles": [event["payload"] | {"event_id": event["event_id"], "latest_stage": stages.get(event["payload"].get("cycle_id", ""), {})} for event in cycles],
            "update_candidates": [event["payload"] | {"event_id": event["event_id"]} for event in updates],
            "technology_candidates": [event["payload"] | {"event_id": event["event_id"]} for event in technologies],
            "recent_proposals": self.storage.list_improvement_proposals(self.agent_id)[:100],
        }
