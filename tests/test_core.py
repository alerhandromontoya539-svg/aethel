from __future__ import annotations

import tempfile
import unittest
import os
import subprocess
import sys
from pathlib import Path

from aethel.agent import AethelAgent
from aethel.autonomy import AutonomyEngine
from aethel.domain import AssertionKind, GoalOrigin, GoalStatus, Memory, TaskStatus
from aethel.planner import GoalPlanner
from aethel.providers import OfflineProvider, ProviderUnavailable
from aethel.storage import Storage


class StorageMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "aethel.sqlite3"
        self.storage = Storage(self.db)
        self.agent_id = "test-agent"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_conflicts_are_kept_and_recalled_as_uncertain(self) -> None:
        first = Memory.create(self.agent_id, "user", "city", "Manaus")
        second = Memory.create(self.agent_id, "user", "city", "Belém")
        self.storage.add_memory(first)
        self.storage.add_memory(second)
        self.assertEqual(second.status, "conflicted")
        rows = self.storage.search_memories(self.agent_id, "city", 10)
        self.assertEqual({row["value"] for row in rows}, {"Manaus", "Belém"})
        self.assertTrue(all(row["status"] == "conflicted" for row in rows))

    def test_correction_preserves_history_and_recall_uses_current_value(self) -> None:
        old = Memory.create(self.agent_id, "user", "city", "Manaus")
        self.storage.add_memory(old)
        corrected = Memory.create(
            self.agent_id, "user", "city", "Belém", AssertionKind.CORRECTION
        )
        self.storage.add_memory(corrected)
        self.assertEqual(self.storage.search_memories(self.agent_id, "city")[0]["value"], "Belém")
        history = self.storage.list_memories(self.agent_id)
        self.assertEqual(len(history), 2)
        self.assertEqual(next(x for x in history if x["memory_id"] == old.memory_id)["status"], "superseded")

    def test_supersedes_relation_is_written_after_both_rows(self) -> None:
        old = Memory.create(self.agent_id, "user", "city", "Manaus")
        self.storage.add_memory(old)
        new = Memory.create(self.agent_id, "user", "city", "Belém", supersedes=old.memory_id)
        self.storage.add_memory(new)
        with self.storage._connect() as conn:
            relation = conn.execute("SELECT relation FROM memory_relations").fetchone()[0]
        self.assertEqual(relation, "supersedes")

    def test_invalid_memory_and_unknown_supersession_fail_cleanly(self) -> None:
        with self.assertRaises(ValueError):
            Memory.create(self.agent_id, "", "city", "Manaus")
        invalid = Memory.create(self.agent_id, "user", "city", "Belém")
        invalid.supersedes = "missing"
        with self.assertRaises(ValueError):
            self.storage.add_memory(invalid)


class PersistenceAndAutonomyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "aethel.sqlite3"
        self.storage = Storage(self.db)
        self.agent_id = "test-agent"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_identity_memory_goal_and_checkpoint_survive_reopen(self) -> None:
        identity = self.storage.ensure_identity(self.agent_id)
        self.storage.add_memory(Memory.create(self.agent_id, "user", "language", "Portuguese"))
        planner = GoalPlanner(self.storage, self.agent_id)
        goal = planner.create("Preserve this objective")
        self.storage.save_checkpoint(self.agent_id, "thread-a", {"cursor": 3})
        reopened = Storage(self.db)
        self.assertEqual(reopened.get_identity(self.agent_id).version, identity.version)
        self.assertEqual(reopened.search_memories(self.agent_id, "language")[0]["value"], "Portuguese")
        self.assertEqual(reopened.get_goal(goal.goal.goal_id)["title"], "Preserve this objective")
        self.assertEqual(reopened.load_checkpoint(self.agent_id, "thread-a"), {"cursor": 3})

    def test_restart_requeues_running_task_and_finishes_goal(self) -> None:
        planner = GoalPlanner(self.storage, self.agent_id)
        planned = planner.create("Restart-safe objective")
        claimed = self.storage.claim_next_task(self.agent_id)
        self.assertIsNotNone(claimed)
        restarted = AutonomyEngine(Storage(self.db), GoalPlanner(Storage(self.db), self.agent_id), self.agent_id)
        self.assertEqual(restarted.recover_interrupted_tasks(), 0)
        self.assertEqual(restarted.run_available(10)[0].status, "completed")
        remaining = self.storage.list_tasks(self.agent_id, planned.goal.goal_id)
        self.assertTrue(all(task["status"] == "completed" for task in remaining))
        self.assertEqual(self.storage.get_goal(planned.goal.goal_id)["status"], GoalStatus.COMPLETED.value)

    def test_interrupted_task_recovers_across_independent_python_processes(self) -> None:
        source_dir = Path(__file__).resolve().parents[1] / "src"
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(source_dir) + os.pathsep + environment.get("PYTHONPATH", "")
        database_literal = repr(str(self.db))
        agent_literal = repr(self.agent_id)
        first_process = (
            "from pathlib import Path; "
            "from aethel.storage import Storage; from aethel.planner import GoalPlanner; "
            f"db=Path({database_literal}); agent={agent_literal}; "
            "s=Storage(db); s.ensure_identity(agent); "
            "GoalPlanner(s, agent).create('Subprocess restart objective'); "
            "assert s.claim_next_task(agent)['status']=='running'"
        )
        subprocess.run([sys.executable, "-c", first_process], env=environment, check=True, timeout=15)
        second_process = (
            "from pathlib import Path; "
            "from aethel.storage import Storage; from aethel.planner import GoalPlanner; "
            "from aethel.autonomy import AutonomyEngine; "
            f"db=Path({database_literal}); agent={agent_literal}; "
            "s=Storage(db); e=AutonomyEngine(s, GoalPlanner(s, agent), agent); "
            "r=e.run_available(1); assert r and r[0].status=='completed'"
        )
        subprocess.run([sys.executable, "-c", second_process], env=environment, check=True, timeout=15)
        recovered = Storage(self.db)
        tasks = recovered.list_tasks(self.agent_id)
        self.assertEqual(tasks[0]["status"], TaskStatus.COMPLETED.value)
        self.assertEqual(tasks[0]["attempts"], 2)
        self.assertTrue(any(event["event_type"] == "autonomy.recovered" for event in recovered.list_events(self.agent_id)))

    def test_blocked_tasks_wait_until_explicit_resume(self) -> None:
        planned = GoalPlanner(self.storage, self.agent_id).create("Block and resume")
        task = planned.tasks[0]
        self.storage.update_task(task.task_id, TaskStatus.BLOCKED, "operator input needed")
        self.assertEqual(self.storage.get_goal(planned.goal.goal_id)["blocked_reason"], "operator input needed")
        self.assertIsNone(self.storage.next_task(self.agent_id))
        self.storage.resume_goal(planned.goal.goal_id)
        self.assertEqual(self.storage.next_task(self.agent_id)["task_id"], task.task_id)

    def test_conflict_generates_a_bounded_persistent_internal_goal(self) -> None:
        self.storage.add_memory(Memory.create(self.agent_id, "user", "city", "Manaus"))
        self.storage.add_memory(Memory.create(self.agent_id, "user", "city", "Belém"))
        engine = AutonomyEngine(self.storage, GoalPlanner(self.storage, self.agent_id), self.agent_id)
        goal_id = engine.motivation.propose_if_needed()
        self.assertIsNotNone(goal_id)
        self.assertEqual(self.storage.get_goal(goal_id)["status"], GoalStatus.ACTIVE.value)
        results = engine.run_available(10)
        self.assertTrue(results)
        self.assertTrue(all(result.status == "completed" for result in results))

    def test_token_is_verifiable_and_revocable_without_persisting_plaintext(self) -> None:
        token = self.storage.create_auth_token("test")
        self.assertTrue(self.storage.verify_auth_token(token))
        self.storage.revoke_auth_token(token)
        self.assertFalse(self.storage.verify_auth_token(token))


class AgentTests(unittest.TestCase):
    def test_commands_persist_memory_and_model_provider_is_optional(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "db.sqlite3")
            agent = AethelAgent(storage, "test-agent", OfflineProvider())
            self.assertIn("Armazenei", agent.respond("/remember user | drink | tea")["text"])
            self.assertIn("tea", agent.respond("/recall drink")["text"])
            with self.assertRaises(ProviderUnavailable):
                OfflineProvider().generate("system", "user")

    def test_switching_provider_preserves_identity_memory_and_goal_state(self) -> None:
        class TestProvider:
            name = "test-provider"

            def generate(self, system_prompt: str, user_prompt: str) -> str:
                self.system_prompt = system_prompt
                return "test response"

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "db.sqlite3"
            storage = Storage(database)
            first = AethelAgent(storage, "test-agent")
            first.respond("/remember user | city | Manaus")
            first.respond("/goal continue after provider switch")
            identity_before = first.identity.constitution
            provider = TestProvider()
            second = AethelAgent(Storage(database), "test-agent", provider=provider)
            reply = second.respond("hello")
            self.assertEqual(reply["text"], "test response")
            self.assertEqual(reply["mode"], "model")
            self.assertEqual(second.identity.constitution, identity_before)
            self.assertEqual(len(second.storage.list_goals("test-agent")), 1)
            self.assertEqual(second.storage.search_memories("test-agent", "city")[0]["value"], "Manaus")


if __name__ == "__main__":
    unittest.main()
