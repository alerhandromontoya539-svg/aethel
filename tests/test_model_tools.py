from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from aethel.agent import AethelAgent
from aethel.local_provider import LocalToolCall
from aethel.storage import Storage


class ScriptedToolProvider:
    name = "scripted-local-tool-provider"

    def __init__(self, call: LocalToolCall) -> None:
        self.call = call
        self.calls = 0
        self.tool_names: list[str] = []
        self.last_tool_result = ""

    def complete(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 384,
    ) -> SimpleNamespace:
        del system_prompt, max_tokens
        self.calls += 1
        self.tool_names = [item["function"]["name"] for item in tools or []]
        tool_messages = [item for item in messages if item.get("role") == "tool"]
        if tool_messages:
            self.last_tool_result = tool_messages[-1]["content"]
            return SimpleNamespace(content="Resposta após a ferramenta.", tool_calls=[])
        return SimpleNamespace(content="", tool_calls=[self.call])


class MisleadingNoToolProvider:
    name = "no-tool-provider"

    def __init__(self) -> None:
        self.calls = 0
        self.tool_names: list[str] = []

    def complete(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 384,
    ) -> SimpleNamespace:
        del system_prompt, messages, max_tokens
        self.calls += 1
        self.tool_names = [item["function"]["name"] for item in tools or []]
        return SimpleNamespace(content="Pronto, salvei essa informação.", tool_calls=[])


class RestrictedLocalToolTests(unittest.TestCase):
    def test_tool_loop_rejects_claim_of_memory_write_without_successful_tool(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = MisleadingNoToolProvider()
            agent = AethelAgent(Storage(Path(directory) / "memory.sqlite3"), provider=provider)
            result = agent._generate_with_restricted_tools(
                "system prompt", "Lembre que minha cor favorita é azul.", provider.complete
            )

            self.assertIn("remember_information", provider.tool_names)
            self.assertNotIn("Pronto, salvei", result)
            self.assertIn("Nenhuma alteração foi registrada", result)
            self.assertEqual(agent.storage.list_memories(agent.agent_id), [])

    def test_explicit_memory_search_fails_closed_when_model_skips_tool(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = MisleadingNoToolProvider()
            agent = AethelAgent(Storage(Path(directory) / "memory.sqlite3"), provider=provider)
            result = agent._generate_with_restricted_tools(
                "system prompt",
                "Consulte sua memória local: qual cidade registrei?",
                provider.complete,
            )

            self.assertIn("memory_search", provider.tool_names)
            self.assertIn("Não consegui executar a busca local", result)
            self.assertNotIn("Pronto, salvei", result)

    def test_memory_search_not_offered_for_unrelated_chat(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = ScriptedToolProvider(LocalToolCall(
                "unneeded-read-1", "memory_search", {"query": "unrelated"}
            ))
            agent = AethelAgent(Storage(Path(directory) / "memory.sqlite3"), provider=provider)
            agent.respond("Oi, pode me explicar uma curiosidade sobre a Lua?")

            self.assertNotIn("memory_search", provider.tool_names)
            self.assertEqual(agent.storage.list_memories(agent.agent_id), [])
            events = [
                event["payload"] for event in agent.storage.list_events(agent.agent_id)
                if event["event_type"] == "model.local_tool_called"
            ]
            self.assertEqual(events[-1]["status"], "denied")

    def test_local_memory_search_repeats_without_mutating_records(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            agent = AethelAgent(Storage(database), "test-agent")
            agent.respond("/remember ensaio | etiqueta | quartz-1-739")
            before = agent.storage.list_memories("test-agent", 10)

            results = [
                agent._execute_local_tool(
                    "memory_search", {"query": "ensaio etiqueta"}, "Consulte a memória local."
                )
                for _ in range(5)
            ]

            self.assertTrue(all(item["ok"] for item in results))
            self.assertEqual(
                [[match["value"] for match in item["matches"]] for item in results],
                [["quartz-1-739"]] * 5,
            )
            self.assertEqual(agent.storage.list_memories("test-agent", 10), before)

    def test_explicit_natural_memory_request_falls_back_to_exact_local_note(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = MisleadingNoToolProvider()
            agent = AethelAgent(Storage(Path(directory) / "memory.sqlite3"), provider=provider)
            result = agent.respond("Lembre que minha cor favorita é azul.")

            self.assertNotIn("Pronto, salvei", result["text"])
            self.assertIn("Registrei na memória local [preference]", result["text"])
            self.assertEqual(result["mode"], "local")
            memories = agent.storage.list_memories(agent.agent_id)
            self.assertEqual(len(memories), 1)
            self.assertEqual(memories[0]["assertion_kind"], "preference")
            self.assertEqual((memories[0]["subject"], memories[0]["predicate"], memories[0]["value"]),
                             ("usuário", "cor favorita", "azul"))
            self.assertIn("minha cor favorita é azul", memories[0]["evidence"])
            self.assertEqual(provider.tool_names, [])
            self.assertEqual(provider.calls, 0)

    def test_user_explicit_memory_write_then_search_survives_agent_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            writer = ScriptedToolProvider(LocalToolCall(
                "write-1",
                "remember_information",
                {
                    "subject": "Andrew",
                    "predicate": "cor favorita",
                    "value": "azul",
                    "assertion_kind": "preference",
                },
            ))
            first = AethelAgent(Storage(database), "test-agent", provider=writer)
            first.respond("Lembre que minha cor favorita é azul.")
            self.assertEqual(writer.tool_names, [])
            self.assertEqual(len(first.storage.search_memories("test-agent", "cor favorita")), 1)

            reader = ScriptedToolProvider(LocalToolCall(
                "read-1", "memory_search", {"query": "cor favorita"}
            ))
            restarted = AethelAgent(Storage(database), "test-agent", provider=reader)
            result = restarted.respond("Consulte sua memória: qual é minha cor favorita?")
            self.assertEqual(result["mode"], "local")
            self.assertIn("azul", result["text"])
            self.assertEqual(reader.calls, 0)

            # The public natural-language recall is deterministic and local;
            # separately exercise the model's restricted memory_search path.
            model_result = restarted._generate_with_restricted_tools(
                "Consulte a ferramenta local antes de responder.",
                "Consulte sua memória: qual é minha cor favorita?",
                reader.complete,
            )
            self.assertEqual(model_result, "Resposta após a ferramenta.")
            self.assertIn('"value": "azul"', reader.last_tool_result)
            self.assertIn("memory_search", reader.tool_names)
            self.assertNotIn("remember_information", reader.tool_names)

    def test_explicit_memory_lookup_returns_conflicts_without_model_rewriting_them(self) -> None:
        class NeverCallProvider:
            name = "must-not-run"

            def generate(self, system_prompt: str, user_prompt: str) -> str:
                del system_prompt, user_prompt
                raise AssertionError("explicit local memory lookup must not use the model")

        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "memory.sqlite3")
            agent = AethelAgent(storage, "test-agent", provider=NeverCallProvider())
            agent.respond("/remember ensaio | estação | Manaus")
            agent.respond("/remember ensaio | estação | Belém")

            result = agent.respond(
                "Consulte sua memória local: quais cidades estão registradas para a estação do ensaio?"
            )

            self.assertEqual(result["mode"], "local")
            self.assertIn("contraditórias", result["text"])
            self.assertIn("Manaus", result["text"])
            self.assertIn("Belém", result["text"])

    def test_explicit_memory_lookup_after_correction_hides_old_value_and_survives_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            first = AethelAgent(Storage(database), "test-agent")
            first.respond("/remember ensaio | estação | Manaus")
            first.respond("/remember ensaio | estação | Belém")
            first.respond("/correct ensaio | estação | Recife")

            reopened = AethelAgent(Storage(database), "test-agent")
            result = reopened.respond(
                "Consulte sua memória local: qual cidade está atualmente registrada para a estação do ensaio?"
            )

            self.assertEqual(result["mode"], "local")
            self.assertIn("Recife", result["text"])
            self.assertNotIn("Manaus", result["text"])
            self.assertNotIn("Belém", result["text"])
            history = reopened.storage.list_memories("test-agent", 10)
            self.assertEqual(len(history), 3)
            self.assertEqual({row["status"] for row in history if row["value"] != "Recife"}, {"superseded"})

    def test_memory_evidence_retrieves_user_wording_even_if_model_normalizes_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            request = "Lembre que o valor sintético de teste para a cor favorita é ciano-731."
            provider = ScriptedToolProvider(LocalToolCall(
                "write-normalized-1",
                "remember_information",
                {
                    "subject": "memory",
                    "predicate": "content",
                    "value": "ciano-731",
                    "assertion_kind": "fact",
                },
            ))
            agent = AethelAgent(Storage(Path(directory) / "memory.sqlite3"), "test-agent", provider=provider)
            result = agent._execute_local_tool(
                "remember_information",
                {
                    "subject": "memory",
                    "predicate": "content",
                    "value": "ciano-731",
                    "assertion_kind": "fact",
                },
                request,
            )
            self.assertTrue(result["ok"])

            matches = agent.storage.search_memories("test-agent", "qual é a cor favorita?")
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["value"], "ciano-731")
            self.assertEqual(matches[0]["subject"], "declaração do usuário")
            self.assertEqual(matches[0]["predicate"], "conteúdo explícito")
            self.assertIn(request, matches[0]["evidence"])

    def test_memory_write_tool_is_not_offered_without_explicit_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = ScriptedToolProvider(LocalToolCall(
                "unauthorized-1",
                "remember_information",
                {
                    "subject": "Andrew",
                    "predicate": "secret",
                    "value": "invented",
                    "assertion_kind": "fact",
                },
            ))
            agent = AethelAgent(Storage(Path(directory) / "memory.sqlite3"), provider=provider)
            agent.respond("Oi, como você está?")
            self.assertNotIn("remember_information", provider.tool_names)
            self.assertEqual(agent.storage.list_memories(agent.agent_id), [])
            last_tool_event = [
                event for event in agent.storage.list_events(agent.agent_id)
                if event["event_type"] == "model.local_tool_called"
            ][-1]
            self.assertEqual(last_tool_event["payload"]["status"], "denied")

    def test_model_cannot_store_a_value_it_invented(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = ScriptedToolProvider(LocalToolCall(
                "write-2",
                "remember_information",
                {
                    "subject": "Andrew",
                    "predicate": "cor favorita",
                    "value": "verde",
                    "assertion_kind": "preference",
                },
            ))
            agent = AethelAgent(Storage(Path(directory) / "memory.sqlite3"), provider=provider)
            with self.assertRaisesRegex(PermissionError, "not stated verbatim"):
                agent._execute_local_tool(
                    "remember_information",
                    {"subject": "Andrew", "predicate": "cor favorita", "value": "verde", "assertion_kind": "preference"},
                    "Lembre que minha cor favorita é azul.",
                )
            agent.respond("Lembre que minha cor favorita é azul.")
            memories = agent.storage.list_memories(agent.agent_id)
            self.assertEqual(len(memories), 1)
            self.assertIn("azul", memories[0]["value"])
            self.assertNotIn("verde", memories[0]["value"])

    def test_model_cannot_store_an_incidental_number_from_the_request_as_the_fact(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = ScriptedToolProvider(LocalToolCall(
                "write-incidental-number-1",
                "remember_information",
                {
                    "subject": "quartz-1-739",
                    "predicate": "qualificationTagOfRally",
                    "value": "1",
                    "assertion_kind": "fact",
                },
            ))
            agent = AethelAgent(Storage(Path(directory) / "memory.sqlite3"), provider=provider)
            request = "Lembre que a etiqueta sintética de qualificação da rodada 1 é quartz-1-739."
            result = agent.respond(request)

            self.assertIn("Registrei na memória local", result["text"])
            memories = agent.storage.list_memories(agent.agent_id, 10)
            self.assertEqual(len(memories), 1)
            self.assertNotEqual(memories[0]["value"], "1")
            self.assertIn("quartz-1-739", memories[0]["value"])
            self.assertEqual(memories[0]["assertion_kind"], "fact")

    def test_model_cannot_misclassify_an_explicit_fact_as_preference(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = ScriptedToolProvider(LocalToolCall(
                "write-wrong-kind-1",
                "remember_information",
                {
                    "subject": "usuário",
                    "predicate": "nota",
                    "value": "Recife",
                    "assertion_kind": "preference",
                },
            ))
            agent = AethelAgent(Storage(Path(directory) / "memory.sqlite3"), provider=provider)
            agent.respond("Lembre que a cidade do ensaio é Recife.")

            self.assertEqual(agent.storage.list_memories(agent.agent_id)[0]["assertion_kind"], "fact")


if __name__ == "__main__":
    unittest.main()
