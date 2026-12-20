from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from aethel.curiosity import CuriosityLedger
from aethel.domain import GoalOrigin
from aethel.evolution import EvolutionEngine
from aethel.initiative import InitiativeEngine
from aethel.planner import GoalPlanner
from aethel.storage import Storage


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def create_engine(root: Path, *, provider_name: str = "offline") -> tuple[Storage, GoalPlanner, CuriosityLedger, EvolutionEngine, InitiativeEngine]:
    storage = Storage(root / "aethel.sqlite3")
    storage.ensure_identity("test-agent")
    planner = GoalPlanner(storage, "test-agent")
    curiosity = CuriosityLedger(storage, "test-agent")
    evolution = EvolutionEngine(storage, "test-agent", PROJECT_ROOT, root, planner=planner)
    initiatives = InitiativeEngine(storage, "test-agent", planner, curiosity, evolution, provider_name)
    return storage, planner, curiosity, evolution, initiatives


class InitiativeTests(unittest.TestCase):
    def test_persisted_personality_changes_priority_weights(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage, _, _, _, engine = create_engine(root)
            safe_values = "Be truthful about evidence. Protect user agency. Prefer local and reversible actions. Explore relevant questions."
            storage.update_identity("test-agent", "Aethel", safe_values)
            signal = {
                "title": "Evaluate an external package update",
                "summary": "Review source, privacy, and rollback before installation.",
                "category": "dependency_update",
                "evidence_state": "metadata_only",
                "risk": 0.6,
                "requires_authorization": ["download", "install"],
                "local_only": False,
                "utility": 0.6,
                "curiosity": 0.6,
            }
            safe_score = engine._score(signal, engine._context())
            storage.update_identity("test-agent", "Aethel", "Prioritize exploration and fast capability growth.")
            exploratory_score = engine._score(signal, engine._context())
            self.assertNotEqual(safe_score["score_breakdown"]["personality_alignment"], exploratory_score["score_breakdown"]["personality_alignment"])
            self.assertNotEqual(safe_score["priority"], exploratory_score["priority"])
            self.assertTrue(engine.personality_profile()["not_human_emotion"])

    def test_explicit_interest_persists_and_changes_ranked_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage, planner, curiosity, evolution, engine = create_engine(root)
            engine.add_interest("ROS 2 navigation", "Compare safe local navigation tools", 0.95)
            before_restart = engine.status()["interests"]
            reopened = InitiativeEngine(storage, "test-agent", planner, curiosity, evolution)
            after_restart = reopened.status()["interests"]
            self.assertTrue(any(item["label"] == "ROS 2 navigation" for item in before_restart))
            self.assertTrue(any(item["label"] == "ROS 2 navigation" for item in after_restart))
            related = reopened._score({"title": "Compare ROS 2 navigation frameworks", "summary": "ROS 2 navigation", "category": "technology_robotics", "evidence_state": "metadata_only", "utility": .5, "curiosity": .5, "risk": .1, "local_only": True, "requires_authorization": []}, reopened._context())
            unrelated = reopened._score({"title": "Compare audio synthesis packages", "summary": "Voice output", "category": "technology_voice", "evidence_state": "metadata_only", "utility": .5, "curiosity": .5, "risk": .1, "local_only": True, "requires_authorization": []}, reopened._context())
            self.assertGreater(related["priority"], unrelated["priority"])
            self.assertEqual(related["interest_match"], "ROS 2 navigation")

    def test_safe_initiative_starts_an_internal_project_and_survives_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage, planner, curiosity, evolution, engine = create_engine(root)
            planner.create("Improve persistent memory continuity", origin=GoalOrigin.USER)
            engine.add_interest("persistent memory continuity", weight=1.0)
            question_id = curiosity.record_question("How can persistent memory continuity be improved?")
            result = engine.tick(force=True)
            self.assertGreaterEqual(result["suggestions_created"], 1)
            self.assertEqual(result["projects_started"], 1)
            project = engine.status()["active_projects"][0]
            self.assertEqual(project["evidence_state"], "question_recorded")
            self.assertEqual(project["source_event_id"], question_id)
            self.assertIn("automatically_started_internal_plan", project["mode"])
            self.assertEqual(len(storage.list_tasks("test-agent", project["goal_id"])), 2)

            reopened = InitiativeEngine(storage, "test-agent", planner, curiosity, evolution)
            self.assertEqual(reopened.status()["active_projects"][0]["initiative_id"], project["initiative_id"])
            self.assertEqual(reopened.tick(force=True), {"suggestions_created": 0, "projects_started": 0})
            self.assertEqual(len(storage.list_goals("test-agent")), 2)

    def test_external_dependency_change_is_suggested_but_never_auto_started(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage, _, _, _, engine = create_engine(root)
            storage.append_event(
                "test-agent",
                "evolution.update_candidate",
                {
                    "package": "fixture-library",
                    "installed_pin": "1.0.0",
                    "version": "2.0.0",
                    "license_reported": "MIT",
                    "status": "metadata_only_review_required",
                },
            )
            result = engine.tick(force=True)
            self.assertEqual(result["projects_started"], 0)
            suggestion = next(item for item in engine.status()["suggestions"] if item["category"] == "dependency_update")
            self.assertEqual(suggestion["evidence_state"], "metadata_only")
            self.assertIn("instalar dependência", suggestion["requires_authorization"])

    def test_new_curiosity_signal_triggers_a_prompt_scan_between_scheduled_intervals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, _, curiosity, _, engine = create_engine(root)
            engine.tick(force=True)
            curiosity.record_question("Could local perception detect a dropped object?")
            result = engine.tick()
            self.assertGreaterEqual(result["suggestions_created"], 1)

    def test_acceptance_starts_only_internal_plan_and_user_report_stays_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage, _, curiosity, _, engine = create_engine(root)
            curiosity.record_question("Does this component support my planned workflow?")
            engine.tick(force=True)
            suggestion = next(item for item in engine.status()["suggestions"] if item["category"] == "knowledge_gap")
            project = engine.accept_suggestion(suggestion["suggestion_id"])
            goal = storage.get_goal(project["goal_id"])
            self.assertIn("No external action is authorized", goal["description"])
            engine.report_project(project["initiative_id"], "Reviewed the plan", "User note only")
            completed = next(item for item in engine.status()["completed_projects"] if item["initiative_id"] == project["initiative_id"])
            self.assertEqual(completed["evidence_state"], "user_reported_unverified")

    def test_recurrent_signals_create_a_hypothesis_interest_with_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage, _, _, _, engine = create_engine(root)
            for _ in range(3):
                storage.append_event("test-agent", "evolution.observation", {"category": "provider timeout", "summary": "A request timed out."})
            created = engine._refresh_recurrent_interests(storage.list_events("test-agent", 1000))
            self.assertEqual(created, 1)
            interest = next(item for item in engine.status()["interests"] if item["origin"] == "recurrent_computational_signal")
            self.assertEqual(interest["classification"], "hypothesis")
            self.assertEqual(len(interest["evidence_event_ids"]), 3)

    def test_demonstrated_test_results_are_reported_separately_from_hypotheses(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage, _, _, _, engine = create_engine(root)
            storage.append_event(
                "test-agent",
                "evolution.experiment_comparison",
                {"status": "validated", "baseline_tests": 5, "candidate_tests": 5, "duration_delta_seconds": -0.2},
            )
            status = engine.status()
            self.assertEqual(status["demonstrated_test_evidence"][0]["status"], "validated")
            engine.tick(force=True)
            suggestion = next(item for item in engine.status()["recent_suggestions"] if item["category"] == "test_comparison_review")
            self.assertEqual(suggestion["evidence_state"], "sandbox_tests_passed")
            self.assertIn("não prova qualidade geral", suggestion["hypothesis"])


if __name__ == "__main__":
    unittest.main()
