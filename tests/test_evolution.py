from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from aethel.evolution import (
    EvolutionEngine,
    EvolutionError,
    EvolutionPolicy,
    EvolutionWorkspace,
    GitHubRepositorySource,
    PromotionEvidence,
    PyPIMetadataSource,
    ReleasePointer,
    SandboxUnavailable,
    tree_sha256,
)
from aethel.agent import AethelAgent
from aethel.planner import GoalPlanner
from aethel.storage import Storage


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class EvolutionLedgerTests(unittest.TestCase):
    def test_observation_starts_one_persistent_cycle_and_system_goal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "aethel.sqlite3"
            storage = Storage(database)
            planner = GoalPlanner(storage, "test-agent")
            engine = EvolutionEngine(storage, "test-agent", PROJECT_ROOT, root, planner=planner)
            observation = engine.observe(
                "test", "capability_limit", "local fixture demonstrates a missing capability", {"signal": "fixture"}
            )
            self.assertEqual(
                engine.observe("test", "capability_limit", "local fixture demonstrates a missing capability", {"signal": "fixture"}),
                observation,
            )
            self.assertEqual(len(storage.list_improvement_proposals("test-agent")), 1)
            self.assertEqual(len(storage.list_goals("test-agent")), 1)
            cycle = engine.status()["cycles"][0]
            self.assertEqual(cycle["observation_id"], observation)
            self.assertEqual(cycle["latest_stage"]["status"], "blocked")

            reopened = EvolutionEngine(Storage(database), "test-agent", PROJECT_ROOT, root)
            self.assertEqual(len(reopened.status()["observations"]), 1)
            self.assertEqual(len(reopened.status()["cycles"]), 1)

    def test_autonomy_turns_a_persisted_provider_failure_into_a_proposal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage = Storage(root / "aethel.sqlite3")
            storage.append_event("test-agent", "model.request_failed", {"provider": "test", "error_type": "timeout"})
            # Keep the test focused on the provider failure; the host's installed
            # packages may legitimately differ from the project's pinned lock file.
            storage.append_event("test-agent", "evolution.inventory_checked", {"fixture": True})
            engine = EvolutionEngine(
                storage,
                "test-agent",
                PROJECT_ROOT,
                root,
                planner=GoalPlanner(storage, "test-agent"),
            )
            self.assertEqual(engine.tick()["observations_created"], 1)
            self.assertEqual(len(storage.list_improvement_proposals("test-agent")), 1)
            self.assertEqual(len(storage.list_goals("test-agent")), 1)

    def test_repeated_provider_failures_are_rate_limited(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage = Storage(root / "aethel.sqlite3")
            for _ in range(2):
                storage.append_event("test-agent", "model.request_failed", {"provider": "test", "error_type": "timeout"})
            storage.append_event("test-agent", "evolution.inventory_checked", {"fixture": True})
            engine = EvolutionEngine(
                storage,
                "test-agent",
                PROJECT_ROOT,
                root,
                planner=GoalPlanner(storage, "test-agent"),
            )
            self.assertEqual(engine.tick()["observations_created"], 1)
            self.assertEqual(len(storage.list_improvement_proposals("test-agent")), 1)

    def test_local_inventory_reads_pins_without_network_or_installation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            engine = EvolutionEngine(Storage(Path(directory) / "db.sqlite3"), "test-agent", PROJECT_ROOT, Path(directory))
            inventory = engine.inventory_versions()
            names = {item["package"] for item in inventory}
            self.assertIn("aethel", names)
            self.assertIn("python-runtime", names)
            self.assertIn("pydantic-ai-slim", names)
            self.assertIn("opencv-python-headless", names)
            self.assertTrue(all("pinned" in item and "installed" in item for item in inventory))

    def test_public_research_sources_reject_arbitrary_targets_before_network(self) -> None:
        with self.assertRaises(ValueError):
            GitHubRepositorySource().search("arbitrary query")
        with self.assertRaises(ValueError):
            PyPIMetadataSource().latest("pypi.org/../../untrusted")

    def test_background_patch_generation_does_not_call_remote_providers(self) -> None:
        class RemoteProvider:
            name = "pydantic-ai/groq"

            def generate(self, system_prompt: str, user_prompt: str) -> str:
                raise AssertionError("background evolution must not invoke a remote model")

        with tempfile.TemporaryDirectory() as directory:
            agent = AethelAgent(Storage(Path(directory) / "aethel.sqlite3"), provider=RemoteProvider())
            self.assertIsNone(agent.evolution.patch_generator)


class EvolutionWorkspaceTests(unittest.TestCase):
    def test_safe_patch_creates_separate_candidate_and_preserves_stable_snapshot(self) -> None:
        if not shutil.which("git"):
            self.skipTest("Git apply is unavailable")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "project"
            package = source / "src" / "aethel"
            package.mkdir(parents=True)
            (package / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
            storage = Storage(root / "aethel.sqlite3")
            proposal_id = storage.propose_improvement("test-agent", "safe edit", "fixture", "")
            patch = (
                "diff --git a/src/aethel/sample.py b/src/aethel/sample.py\n"
                "index 1111111..2222222 100644\n"
                "--- a/src/aethel/sample.py\n"
                "+++ b/src/aethel/sample.py\n"
                "@@ -1 +1 @@\n"
                "-VALUE = 1\n"
                "+VALUE = 2\n"
            )
            storage.update_improvement_patch("test-agent", proposal_id, patch)
            engine = EvolutionEngine(storage, "test-agent", source, root)
            prepared = engine.prepare_experiment(proposal_id)
            candidate = Path(prepared["workspace"])
            stable = root / "evolution" / "stable" / prepared["stable_sha256"]
            self.assertEqual((candidate / "src/aethel/sample.py").read_text(encoding="utf-8"), "VALUE = 2\n")
            self.assertEqual((stable / "src/aethel/sample.py").read_text(encoding="utf-8"), "VALUE = 1\n")
            self.assertNotEqual(prepared["candidate_sha256"], prepared["stable_sha256"])

    def test_patch_path_escape_is_rejected(self) -> None:
        patch = (
            "diff --git a/src/aethel/../../outside.py b/src/aethel/../../outside.py\n"
            "--- a/src/aethel/../../outside.py\n+++ b/src/aethel/../../outside.py\n"
            "@@ -1 +1 @@\n-old\n+new\n"
        )
        with self.assertRaises(EvolutionError):
            EvolutionWorkspace(Path.cwd(), Path(tempfile.gettempdir())).prepare_experiment(
                "00000000-0000-0000-0000-000000000000", patch
            )

    def test_experiment_execution_fails_closed_without_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "db.sqlite3")
            engine = EvolutionEngine(storage, "test-agent", PROJECT_ROOT, Path(directory))
            with self.assertRaises(SandboxUnavailable):
                engine.execute_experiment("00000000-0000-0000-0000-000000000000")
            event = storage.list_events("test-agent", 1)[0]
            self.assertEqual(event["event_type"], "evolution.experiment_blocked")


class ReleasePointerTests(unittest.TestCase):
    @staticmethod
    def _verified_stage(root: Path) -> Path:
        stage = root / "releases" / "candidate"
        source = stage / "source"
        (stage / "Scripts").mkdir(parents=True)
        (stage / "Scripts" / "python.exe").write_bytes(b"fixture interpreter path")
        module = source / "src" / "aethel"
        module.mkdir(parents=True)
        (module / "__init__.py").write_text("__version__ = 'fixture'\n", encoding="utf-8")
        manifest = {
            "version": "fixture",
            "path": str(stage),
            "python": str(stage / "Scripts" / "python.exe"),
            "source": str(source),
            "source_sha256": tree_sha256(source),
            "lock_sha256": "0" * 64,
            "pip_check_passed": True,
            "tests_passed": True,
            "sandbox_verified": True,
        }
        (stage / "aethel-release.json").write_text(json.dumps(manifest), encoding="utf-8")
        return stage

    def test_release_cannot_promote_before_sandbox_tests_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root / "releases" / "candidate"
            source = stage / "source"
            (stage / "Scripts").mkdir(parents=True)
            (stage / "Scripts" / "python.exe").write_bytes(b"fixture interpreter path")
            module = source / "src" / "aethel"
            module.mkdir(parents=True)
            (module / "__init__.py").write_text("__version__ = 'fixture'\n", encoding="utf-8")
            manifest = {
                "version": "fixture",
                "path": str(stage),
                "python": str(stage / "Scripts" / "python.exe"),
                "source": str(source),
                "source_sha256": tree_sha256(source),
                "lock_sha256": "0" * 64,
                "pip_check_passed": True,
                "tests_passed": False,
                "sandbox_verified": False,
            }
            (stage / "aethel-release.json").write_text(json.dumps(manifest), encoding="utf-8")
            storage = Storage(root / "db.sqlite3")
            pointer = ReleasePointer(root, storage, "test-agent")
            evidence = PromotionEvidence(True, True, True, "MIT", True, True)
            with self.assertRaises(EvolutionError):
                pointer.promote(stage, evidence)
            self.assertIsNone(pointer.current())

    def test_release_without_validation_ledger_record_cannot_promote(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self._verified_stage(root)
            pointer = ReleasePointer(root, Storage(root / "db.sqlite3"), "test-agent")
            evidence = PromotionEvidence(True, True, True, "MIT", True, True, sensitive_change=False)
            with self.assertRaisesRegex(EvolutionError, "persistent event ledger"):
                pointer.promote(stage, evidence)
            self.assertIsNone(pointer.current())

    def test_automatic_promotion_fails_closed_without_a_sandbox_runner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self._verified_stage(root)
            engine = EvolutionEngine(Storage(root / "db.sqlite3"), "test-agent", PROJECT_ROOT, root)
            with self.assertRaises(SandboxUnavailable):
                engine.auto_promote_validated_release(stage)

    def test_rollback_restores_the_previous_versioned_pointer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            releases = root / "releases"
            old_python = releases / "old" / "Scripts" / "python.exe"
            new_python = releases / "new" / "Scripts" / "python.exe"
            old_python.parent.mkdir(parents=True)
            new_python.parent.mkdir(parents=True)
            old_python.write_bytes(b"old")
            new_python.write_bytes(b"new")
            (root / "active-release.json").write_text(
                json.dumps({
                    "active": {"path": str(new_python.parent.parent), "python": str(new_python), "version": "new"},
                    "previous": {"path": str(old_python.parent.parent), "python": str(old_python), "version": "old"},
                }),
                encoding="utf-8",
            )
            pointer = ReleasePointer(root, Storage(root / "db.sqlite3"), "test-agent")
            restored = pointer.rollback("test fixture")
            self.assertEqual(restored["active"]["version"], "old")
            self.assertEqual(restored["previous"]["version"], "new")

    def test_sensitive_classification_is_required_before_promotion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self._verified_stage(root)
            storage = Storage(root / "db.sqlite3")
            manifest = json.loads((stage / "aethel-release.json").read_text(encoding="utf-8"))
            storage.append_event(
                "test-agent", "evolution.staged_release_validation",
                {"path": str(stage), "source_sha256": manifest["source_sha256"], "status": "validated"},
            )
            pointer = ReleasePointer(root, storage, "test-agent")
            evidence = PromotionEvidence(True, True, True, "MIT", True, True)
            with self.assertRaisesRegex(EvolutionError, "explicitly classified"):
                pointer.promote(stage, evidence)
            self.assertIsNone(pointer.current())

    def test_automatic_promotion_requires_an_explicit_license_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self._verified_stage(root)
            storage = Storage(root / "db.sqlite3")
            manifest = json.loads((stage / "aethel-release.json").read_text(encoding="utf-8"))
            storage.append_event(
                "test-agent", "evolution.staged_release_validation",
                {"path": str(stage), "source_sha256": manifest["source_sha256"], "status": "validated"},
            )
            pointer = ReleasePointer(root, storage, "test-agent")
            evidence = PromotionEvidence(True, True, True, "MIT", True, True, sensitive_change=False)
            policy = EvolutionPolicy()
            self.assertEqual(policy.approved_license_ids, set())
            with self.assertRaisesRegex(EvolutionError, "license on the explicit allowlist"):
                pointer.promote(stage, evidence, automatic=True, approved_license_ids=policy.approved_license_ids)
            self.assertIsNone(pointer.current())
            promoted = pointer.promote(stage, evidence, automatic=True, approved_license_ids={"MIT"})
            self.assertEqual(promoted["active"]["version"], "fixture")

    def test_later_failed_validation_revokes_earlier_promotion_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self._verified_stage(root)
            storage = Storage(root / "db.sqlite3")
            manifest = json.loads((stage / "aethel-release.json").read_text(encoding="utf-8"))
            for status in ("validated", "regression_or_incomparable"):
                storage.append_event(
                    "test-agent", "evolution.staged_release_validation",
                    {"path": str(stage), "source_sha256": manifest["source_sha256"], "status": status},
                )
            pointer = ReleasePointer(root, storage, "test-agent")
            evidence = PromotionEvidence(True, True, True, "MIT", True, True, sensitive_change=False)
            with self.assertRaisesRegex(EvolutionError, "sandbox-validation record"):
                pointer.promote(stage, evidence)
            self.assertIsNone(pointer.current())


if __name__ == "__main__":
    unittest.main()
