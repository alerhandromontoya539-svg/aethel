from __future__ import annotations

import unittest
from types import SimpleNamespace

from aethel.model_router import ModelRouter, TaskComplexity
from aethel.providers import ProviderUnavailable


class FakeProvider:
    def __init__(self, name: str) -> None:
        self.name = name
        self.generated: list[tuple[str, str]] = []
        self.completions: list[dict] = []

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        self.generated.append((system_prompt, user_prompt))
        return f"{self.name}: {user_prompt}"

    def complete(self, system_prompt: str, messages: list[dict], **kwargs):
        self.completions.append({"system_prompt": system_prompt, "messages": messages, **kwargs})
        return SimpleNamespace(content=f"{self.name} completion", tool_calls=[])

    def stream(self, system_prompt: str, user_prompt: str, *, cancel_token=None):
        yield f"{self.name} stream"


class ModelRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.local = FakeProvider("local")
        self.remote = FakeProvider("remote")

    def test_classifier_assigns_simple_standard_and_complex_tasks(self) -> None:
        self.assertEqual(ModelRouter.classify("Qual é a capital do Brasil?"), TaskComplexity.SIMPLE)
        self.assertEqual(ModelRouter.classify("Explique como funciona o SQLite local."), TaskComplexity.STANDARD)
        self.assertEqual(ModelRouter.classify("Compare arquiteturas e avalie os trade-offs."), TaskComplexity.COMPLEX)

    def test_remote_is_disabled_by_default_and_not_selected_even_when_injected(self) -> None:
        router = ModelRouter(self.local, self.remote)
        decision = router.select(
            "Compare arquiteturas e avalie os trade-offs.",
            is_private=False,
            remote_consent=True,
        )
        self.assertFalse(decision.remote)
        self.assertEqual(decision.provider, "local")
        router.generate_public("Compare arquiteturas e avalie os trade-offs.", remote_consent=True)
        self.assertEqual(len(self.remote.generated), 0)
        self.assertEqual(len(self.local.generated), 1)

    def test_enabled_remote_requires_explicit_public_prompt_consent_each_call(self) -> None:
        router = ModelRouter(self.local, self.remote, remote_enabled=True)
        prompt = "Compare arquiteturas e avalie os trade-offs em um plano passo a passo."
        self.assertFalse(router.select(prompt, is_private=False).remote)
        self.assertFalse(router.select(prompt, is_private=False, remote_consent=True, has_context=True).remote)
        self.assertFalse(router.select(prompt, is_private=False, remote_consent=True, has_tools=True).remote)
        selected = router.select(prompt, is_private=False, remote_consent=True)
        self.assertTrue(selected.remote)
        self.assertEqual(router.generate_public(prompt, remote_consent=True), f"remote: {prompt}")
        self.assertEqual(len(self.remote.generated), 1)
        self.assertEqual(self.local.generated, [])

    def test_agent_style_generation_and_tool_calls_are_always_local(self) -> None:
        router = ModelRouter(self.local, self.remote, remote_enabled=True)
        private_system = "Persistent identity, retrieved memories, and private history."
        complex_request = "Compare architectures and implement a step-by-step plan."
        self.assertEqual(router.generate(private_system, complex_request), f"local: {complex_request}")
        router.complete(
            private_system,
            [{"role": "user", "content": complex_request}, {"role": "assistant", "content": "history"}],
            tools=[{"type": "function", "function": {"name": "memory_search"}}],
        )
        self.assertEqual(len(self.local.generated), 1)
        self.assertEqual(len(self.local.completions), 1)
        self.assertEqual(len(self.remote.generated), 0)
        self.assertEqual(len(self.remote.completions), 0)

    def test_simple_and_standard_public_requests_stay_local(self) -> None:
        router = ModelRouter(self.local, self.remote, remote_enabled=True)
        router.generate_public("Qual é a capital do Brasil?", remote_consent=True)
        router.generate_public("Explique o funcionamento do SQLite.", remote_consent=True)
        self.assertEqual(len(self.local.generated), 2)
        self.assertEqual(self.remote.generated, [])

    def test_remote_cannot_be_enabled_without_explicit_provider_injection(self) -> None:
        with self.assertRaises(ValueError):
            ModelRouter(self.local, remote_enabled=True)

    def test_remote_failure_does_not_automatically_retry_or_double_send_locally(self) -> None:
        class FailingRemote(FakeProvider):
            def generate(self, system_prompt: str, user_prompt: str) -> str:
                self.generated.append((system_prompt, user_prompt))
                raise ProviderUnavailable("remote failed")

        remote = FailingRemote("remote")
        router = ModelRouter(self.local, remote, remote_enabled=True)
        with self.assertRaises(ProviderUnavailable):
            router.generate_public(
                "Compare architectures and evaluate the trade-offs step by step.",
                remote_consent=True,
            )
        self.assertEqual(len(remote.generated), 1)
        self.assertEqual(self.local.generated, [])

    def test_missing_local_tool_capability_fails_closed(self) -> None:
        class GenerateOnly:
            name = "generate-only"

            def generate(self, system_prompt: str, user_prompt: str) -> str:
                return "ok"

        router = ModelRouter(GenerateOnly())
        with self.assertRaises(ProviderUnavailable):
            router.complete("system", [{"role": "user", "content": "search memory"}], tools=[])


if __name__ == "__main__":
    unittest.main()
