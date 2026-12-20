from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from aethel.agent import AethelAgent
from aethel.storage import Storage


class CountingProvider:
    name = "counting-test-double"

    def __init__(self) -> None:
        self.calls = 0

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        del system_prompt, user_prompt
        self.calls += 1
        return "Resposta de teste."


class CoreMemoryOrchestrationTests(unittest.TestCase):
    def make_agent(self, directory: str, provider: CountingProvider | None = None) -> AethelAgent:
        return AethelAgent(Storage(Path(directory) / "memory.sqlite3"), "orchestration-test", provider)

    def test_explicit_personal_fact_is_written_structurally_without_a_model_call(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = CountingProvider()
            agent = self.make_agent(directory, provider)

            result = agent.respond("Lembre que minha cidade é Manaus.")

            memory = agent.storage.list_memories(agent.agent_id)[0]
            self.assertEqual(result["mode"], "local")
            self.assertEqual((memory["subject"], memory["predicate"], memory["value"]),
                             ("usuário", "cidade", "Manaus"))
            self.assertEqual(memory["assertion_kind"], "fact")
            self.assertIn("minha cidade é Manaus", memory["evidence"])
            self.assertEqual(provider.calls, 0)

    def test_explicit_nonpersonal_statement_is_not_labelled_as_a_user_fact(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            agent = self.make_agent(directory, CountingProvider())
            agent.respond("Lembre que o observatório fictício fica em Parintins.")

            memory = agent.storage.list_memories(agent.agent_id)[0]
            self.assertEqual(memory["subject"], "declaração do usuário")
            self.assertEqual(memory["predicate"], "conteúdo explícito")
            self.assertEqual(memory["assertion_kind"], "fact")
            self.assertIn("observatório fictício", memory["value"])

    def test_fact_hypothesis_inference_opinion_and_preference_remain_distinct(self) -> None:
        statements = {
            "Lembre que minha cidade é Manaus.": "fact",
            "Lembre que talvez o projeto termine hoje.": "hypothesis",
            "Lembre que infiro que o projeto está atrasado.": "inference",
            "Lembre que na minha opinião o projeto é arriscado.": "opinion",
            "Lembre que minha cor favorita é azul.": "preference",
        }
        with tempfile.TemporaryDirectory() as directory:
            agent = self.make_agent(directory)
            for statement in statements:
                agent.respond(statement)
            memories = agent.storage.list_memories(agent.agent_id, 20)
            actual = {
                item["evidence"].split(": ", 1)[1].rstrip("."): item["assertion_kind"]
                for item in memories
            }
            expected = {statement.rstrip("."): kind for statement, kind in statements.items()}
            self.assertEqual(actual, expected)

    def test_explicit_natural_correction_supersedes_prior_fact_without_a_model_call(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = CountingProvider()
            agent = self.make_agent(directory, provider)
            agent.respond("Lembre que minha cidade é Manaus.")
            result = agent.respond("Por favor, corrija minha cidade para Recife.")

            memories = agent.storage.list_memories(agent.agent_id, 10)
            current = [item for item in memories if item["valid_to"] is None]
            old = [item for item in memories if item["valid_to"] is not None]
            self.assertIn("Recife", result["text"])
            self.assertEqual([(item["predicate"], item["value"], item["assertion_kind"]) for item in current],
                             [("cidade", "Recife", "correction")])
            self.assertEqual([(item["value"], item["status"]) for item in old], [("Manaus", "superseded")])
            self.assertEqual(provider.calls, 0)

    def test_ambiguous_correction_requests_clarification_and_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = CountingProvider()
            agent = self.make_agent(directory, provider)

            result = agent.respond("Corrija minha cidade.")

            self.assertIn("valor exato", result["text"])
            self.assertEqual(agent.storage.list_memories(agent.agent_id), [])
            self.assertEqual(provider.calls, 0)

    def test_new_conflicting_facts_are_kept_instead_of_implicitly_corrected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            agent = self.make_agent(directory)
            agent.respond("Lembre que minha cidade é Manaus.")
            agent.respond("Lembre que minha cidade é Belém.")

            memories = agent.storage.list_memories(agent.agent_id, 10)
            self.assertEqual({item["value"] for item in memories}, {"Manaus", "Belém"})
            self.assertTrue(all(item["status"] == "conflicted" for item in memories))

    def test_clear_personal_recall_forms_use_core_and_avoid_thematic_memory_queries(self) -> None:
        positives = (
            "Consulte sua memória local: qual é minha cor favorita?",
            "Você se lembra da minha cor favorita?",
            "O que eu te disse sobre minha cidade?",
            "Qual é minha cor favorita?",
        )
        for prompt in positives:
            with self.subTest(prompt=prompt):
                self.assertTrue(AethelAgent._is_explicit_memory_lookup(prompt))
        negatives = (
            "Pesquise sobre a memória dos elefantes.",
            "Explique como funciona a memória humana.",
            "O que você acha da memória humana?",
        )
        for prompt in negatives:
            with self.subTest(prompt=prompt):
                self.assertFalse(AethelAgent._is_explicit_memory_lookup(prompt))

    def test_natural_personal_recall_is_core_only_and_nonpersonal_topic_is_not(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = CountingProvider()
            agent = self.make_agent(directory, provider)
            agent.respond("Lembre que minha cor favorita é azul.")

            result = agent.respond("Qual é minha cor favorita?")
            self.assertEqual(result["mode"], "local")
            self.assertIn("azul", result["text"])
            self.assertEqual(provider.calls, 0)

            agent.respond("Pesquise sobre a memória dos elefantes.")
            self.assertEqual(provider.calls, 1)

    def test_personal_statement_without_save_or_correction_intent_is_not_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = CountingProvider()
            agent = self.make_agent(directory, provider)

            agent.respond("Minha cidade é Manaus.")

            self.assertEqual(agent.storage.list_memories(agent.agent_id), [])
            self.assertEqual(provider.calls, 1)

    def test_negated_memory_instruction_never_writes(self) -> None:
        for prompt in (
            "Não lembre que minha cidade é Manaus.",
            "Não guarde que minha cor favorita é azul.",
            "Não registre que meu apelido é Lia.",
        ):
            with self.subTest(prompt=prompt), tempfile.TemporaryDirectory() as directory:
                provider = CountingProvider()
                agent = self.make_agent(directory, provider)
                self.assertIsNone(AethelAgent._explicit_memory_note(prompt))
                agent.respond(prompt)
                self.assertEqual(agent.storage.list_memories(agent.agent_id), [])
                self.assertEqual(provider.calls, 0)

    def test_colloquial_and_indirect_explicit_save_forms_remain_core_only(self) -> None:
        cases = (
            ("Anota para mim: meu apelido é Nara.", "apelido", "Nara"),
            ("Pra você não esquecer: prefiro café sem açúcar.", "preferência", "café sem açúcar"),
            ("guarda aí q eu moro em Recife", "local de residência", "Recife"),
            ("guarada que eu moro em Aracaju", "local de residência", "Aracaju"),
            ("Cê consegue anotar que minha fruta preferida é cupuaçu?", "fruta preferida", "cupuaçu"),
            ("Guarda p/ próxima conversa: meu turno é de madrugada.", "turno", "de madrugada"),
        )
        for prompt, predicate, value in cases:
            with self.subTest(prompt=prompt), tempfile.TemporaryDirectory() as directory:
                provider = CountingProvider()
                agent = self.make_agent(directory, provider)
                result = agent.respond(prompt)
                memory = agent.storage.list_memories(agent.agent_id)[0]
                self.assertEqual(result["mode"], "local")
                self.assertEqual(memory["predicate"], predicate)
                self.assertIn(value.casefold(), memory["value"].casefold())
                self.assertEqual(provider.calls, 0)

    def test_hypothesis_is_stored_as_hypothesis_and_imaginary_statement_is_not_saved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            agent = self.make_agent(directory, CountingProvider())
            agent.respond("Anota como hipótese: talvez o projeto termine em novembro.")
            agent.respond("Imagina que eu fosse morar em Marte; nessa brincadeira, teria uma estufa.")
            memories = agent.storage.list_memories(agent.agent_id, 10)
            self.assertEqual(len(memories), 1)
            self.assertEqual(memories[0]["assertion_kind"], "hypothesis")
            self.assertNotIn("Marte", memories[0]["value"])

    def test_third_party_quotes_and_compound_intents_ask_without_mutating(self) -> None:
        prompts = (
            "A Bia comentou: ‘prefiro chá de jasmim’. Guarda essa fala como sendo dela.",
            "Registra que gosto de jazz. Quer saber, deixa pra lá, não salva nada.",
            "Anota que minha cidade é Recife e meu apelido é Lua.",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt), tempfile.TemporaryDirectory() as directory:
                provider = CountingProvider()
                agent = self.make_agent(directory, provider)
                result = agent.respond(prompt)
                self.assertIn("?", result["text"])
                self.assertEqual(agent.storage.list_memories(agent.agent_id), [])
                self.assertEqual(provider.calls, 0)

    def test_explicit_no_store_does_not_persist_message_in_event_or_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            agent = self.make_agent(directory, CountingProvider())
            private_synthetic = "Não quero que você memorize meu apelido de teste: Sol."
            result = agent.respond(private_synthetic, thread_id="no-store")
            self.assertIn("Não vou guardar", result["text"])
            self.assertEqual(agent.storage.list_memories(agent.agent_id), [])
            self.assertIsNone(agent.storage.load_checkpoint(agent.agent_id, "no-store"))
            events = agent.storage.list_events(agent.agent_id, 50)
            self.assertNotIn(private_synthetic, str(events))
            self.assertFalse(any(item["event_type"] == "conversation.message_received" for item in events))
            self.assertEqual(agent.provider.calls, 0)

    def test_indirect_correction_keeps_source_and_supersedes_relation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            agent = self.make_agent(directory, CountingProvider())
            agent.respond("Lembre que minha cidade é Recife.")
            message = "Retificando minha cidade: agora moro em Curitiba."
            result = agent.respond(message)
            memories = agent.storage.list_memories(agent.agent_id, 10)
            current = next(item for item in memories if item["assertion_kind"] == "correction")
            old = next(item for item in memories if item["value"] == "Recife")
            self.assertIn("Curitiba", result["text"])
            self.assertEqual(current["source"], "user correction")
            self.assertEqual(current["evidence"], message)
            self.assertEqual(old["status"], "superseded")
            self.assertTrue(agent.storage.has_event_type(agent.agent_id, "memory.corrected"))
            self.assertEqual(agent.provider.calls, 0)


if __name__ == "__main__":
    unittest.main()
