from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aethel.agent import AethelAgent
from aethel.curiosity import CuriosityLedger
from aethel.learning import LearningManager
from aethel.research import BoundedResearchClient, ResearchDenied, ResearchPolicy
from aethel.situational import SensorReading, WorldState
from aethel.speech import Transcription
from aethel.storage import Storage
from aethel.telemetry import OpenTelemetryLocal
from aethel.voice_pipeline import VoiceConversation
from aethel.perception import (
    HighContrastBlobDetector,
    LocalObjectAndMotionProcessor,
    MotionProcessor,
    UnconfiguredDepthSource,
    UnconfiguredPersonPerceiver,
    UnconfiguredSpatialLocalizer,
    event_as_dict,
    process_video_file,
)


class LearningAndSituationTests(unittest.TestCase):
    def test_explicit_preference_is_durable_and_not_inferred_from_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "db.sqlite3")
            learning = LearningManager(storage, "test-agent")
            preference = learning.record_explicit_preference("user", "concise answers")
            outcome = learning.record_outcome("task-1", "task completed", accepted=True)
            self.assertEqual(preference.kind, "explicit_preference")
            self.assertEqual(outcome.kind, "outcome")
            memories = storage.search_memories("test-agent", "concise")
            self.assertEqual(memories[0]["assertion_kind"], "preference")
            self.assertEqual(learning.recent_experiences()[0]["event_type"], "learning.outcome_recorded")

    def test_stale_sensor_is_identified_and_fresh_reading_clears_stale_flag(self) -> None:
        state = WorldState()
        old_time = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
        state.update_sensor(SensorReading("front-range", "distance", 1.2, "m", old_time, "simulation"))
        self.assertEqual(state.mark_stale(5), ["front-range"])
        state.update_sensor(SensorReading("front-range", "distance", 1.1, "m", datetime.now(timezone.utc).isoformat(), "simulation"))
        self.assertEqual(state.mark_stale(5), [])


class HardwareBoundaryTests(unittest.TestCase):
    def test_unconfigured_depth_person_and_localization_fail_closed(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "depth sensor"):
            UnconfiguredDepthSource().read_depth()
        with self.assertRaisesRegex(RuntimeError, "Person perception is disabled"):
            UnconfiguredPersonPerceiver().detect_people(
                object(), consent_confirmed=True, purpose="test"
            )
        with self.assertRaisesRegex(RuntimeError, "localization adapter"):
            UnconfiguredSpatialLocalizer().estimate_pose()


class CuriosityTests(unittest.TestCase):
    def test_questions_are_persistent_deduplicated_bounded_and_resolvable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "db.sqlite3")
            ledger = CuriosityLedger(storage, "test-agent", daily_limit=1)
            question_id = ledger.record_question("  How   does   this   work?  ")
            self.assertEqual(ledger.record_question("how does this work?"), question_id)
            with self.assertRaises(RuntimeError):
                ledger.record_question("A second question")
            self.assertEqual(ledger.open_questions()[0]["event_id"], question_id)
            ledger.resolve(question_id, "No model was configured, so this remains unanswered.")
            self.assertEqual(ledger.open_questions(), [])
            reopened = CuriosityLedger(Storage(Path(directory) / "db.sqlite3"), "test-agent")
            self.assertEqual(reopened.open_questions(), [])

    def test_offline_agent_records_an_unanswered_gap_without_claiming_web_research(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            agent = AethelAgent(Storage(Path(directory) / "db.sqlite3"), "test-agent")
            reply = agent.respond("What is the meaning of this unknown term?")
            self.assertIn("não fiz pesquisa externa", reply["text"])
            self.assertEqual(len(agent.curiosity.open_questions()), 1)


class VoiceContractTests(unittest.TestCase):
    def test_file_voice_pipeline_calls_recognizer_agent_and_synthesizer(self) -> None:
        class FakeRecognizer:
            def transcribe(self, audio_path: Path) -> Transcription:
                self.path = audio_path
                return Transcription("/help", "pt", 0.99, 0.01, "test-fixture")

        class FakeSynthesizer:
            def synthesize(self, text: str, output_path: Path) -> Path:
                output_path.write_text(text, encoding="utf-8")
                return output_path

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic-input.wav"
            source.write_bytes(b"synthetic test fixture")
            target = Path(directory) / "response.txt"
            storage = Storage(Path(directory) / "db.sqlite3")
            recognizer = FakeRecognizer()
            turn = VoiceConversation(AethelAgent(storage, "test-agent"), recognizer, FakeSynthesizer()).process_file(source, target)
            self.assertEqual(turn.transcription.language, "pt")
            self.assertIn("Comandos:", target.read_text(encoding="utf-8"))
            self.assertEqual(recognizer.path, source)


class ResearchPolicyTests(unittest.TestCase):
    def test_research_is_disabled_without_exact_host_allowlist(self) -> None:
        client = BoundedResearchClient(ResearchPolicy())
        with self.assertRaises(ResearchDenied):
            client.fetch("https://docs.example.org/page")

    def test_research_refuses_non_https_credentials_and_redirect_targets(self) -> None:
        policy = ResearchPolicy(allowed_hosts={"docs.example.org"})
        for url in (
            "http://docs.example.org/page",
            "https://user:password@docs.example.org/page",
            "https://docs.example.org/search?token=do-not-send",
            "https://other.example.org/page",
        ):
            with self.subTest(url=url), self.assertRaises(ResearchDenied):
                policy.validate(url)


class OpenCVTests(unittest.TestCase):
    def test_synthetic_motion_is_detected_and_bad_frames_fail_closed(self) -> None:
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("optional OpenCV extra is not installed")
        processor = MotionProcessor(minimum_changed_pixels=20)
        black = np.zeros((64, 64, 3), dtype=np.uint8)
        white_patch = black.copy()
        cv2.rectangle(white_patch, (10, 10), (30, 30), (255, 255, 255), -1)
        self.assertEqual(processor.process(black, 0), [])
        events = processor.process(white_patch, 1)
        self.assertEqual(events[0].event_type, "motion.detected")
        self.assertGreater(events[0].payload["changed_pixels"], 20)
        with self.assertRaises(ValueError):
            processor.process(None, 2)
        with self.assertRaises(ValueError):
            processor.process(np.zeros((32, 32, 3), dtype=np.uint8), 3)

    def test_synthetic_local_video_produces_events_for_the_intelligence_boundary(self) -> None:
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("optional OpenCV extra is not installed")
        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "synthetic.avi"
            writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 5, (64, 64))
            if not writer.isOpened():
                writer.release()
                self.skipTest("no local MJPG video encoder is available")
            dark = np.zeros((64, 64, 3), dtype=np.uint8)
            changed = dark.copy()
            cv2.rectangle(changed, (12, 12), (38, 38), (255, 255, 255), -1)
            for frame in (dark, dark, changed, changed):
                writer.write(frame)
            writer.release()
            events = process_video_file(str(video), MotionProcessor(minimum_changed_pixels=20), max_frames=20)
            self.assertTrue(any(event.event_type == "motion.detected" for event in events))
            storage = Storage(Path(directory) / "db.sqlite3")
            result = AethelAgent(storage, "test-agent").interpret_perception([event_as_dict(events[0])])
            self.assertIn("LLM offline", result)

    def test_local_object_candidates_and_motion_events_are_bounded_and_explicit(self) -> None:
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("optional OpenCV extra is not installed")
        detector = HighContrastBlobDetector(minimum_area=40)
        frame = np.zeros((96, 96, 3), dtype=np.uint8)
        cv2.rectangle(frame, (12, 14), (40, 42), (255, 255, 255), -1)
        with self.assertRaises(PermissionError):
            detector.detect(frame, consent_confirmed=False)
        found = detector.detect(frame, consent_confirmed=True)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].payload["class_name"], "unclassified_high_contrast_region")
        self.assertEqual(found[0].payload["classification"], "generic_blob_only")
        self.assertEqual(found[0].payload["bounding_box_xyxy"], [12, 14, 41, 43])

        processor = LocalObjectAndMotionProcessor(minimum_area=40, minimum_changed_pixels=20)
        self.assertFalse(any(event.event_type == "motion.detected" for event in processor.process(np.zeros_like(frame), 0)))
        next_events = processor.process(frame, 1)
        self.assertTrue(any(event.event_type == "object.candidate_detected" for event in next_events))
        self.assertTrue(any(event.event_type == "motion.detected" for event in next_events))
        with self.assertRaises(ValueError):
            detector.detect(np.zeros((5000, 5000), dtype=np.uint8), consent_confirmed=True)


class BackupSafetyTests(unittest.TestCase):
    def test_backup_never_overwrites_database_or_existing_destination(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "db.sqlite3"
            storage = Storage(database)
            with self.assertRaises(ValueError):
                storage.backup(database)
            existing = Path(directory) / "existing.sqlite3"
            existing.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                storage.backup(existing)
            self.assertEqual(existing.read_text(encoding="utf-8"), "keep")


class TelemetryTests(unittest.TestCase):
    def test_opentelemetry_uses_in_memory_reader_without_export(self) -> None:
        try:
            telemetry = OpenTelemetryLocal()
        except RuntimeError:
            self.skipTest("optional OpenTelemetry extra is not installed")
        telemetry.increment("aethel.requests")
        telemetry.increment("aethel.requests")
        with telemetry.measure("aethel.response"):
            pass
        snapshot = telemetry.snapshot()
        names = {metric["name"] for metric in snapshot["metrics"]}
        self.assertEqual(snapshot["exporter"], "in-memory")
        self.assertIn("aethel.requests", names)
        self.assertIn("aethel.response.duration", names)
        with self.assertRaises(ValueError):
            telemetry.increment("9bad-name")
        telemetry.shutdown()


if __name__ == "__main__":
    unittest.main()
