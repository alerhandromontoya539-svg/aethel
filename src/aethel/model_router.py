from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from aethel.providers import ModelProvider, ProviderUnavailable


class TaskComplexity(StrEnum):
    SIMPLE = "simple"
    STANDARD = "standard"
    COMPLEX = "complex"


@dataclass(frozen=True, slots=True)
class RouteDecision:
    complexity: TaskComplexity
    provider: str
    reason: str
    remote: bool


class ModelRouter:
    """Provider-neutral local-first router with an explicit public-data egress gate.

    Normal agent calls always stay local: their system prompt can contain identity,
    conversation history, or retrieved memories. A remote provider can only be
    selected by ``generate_public`` for a single explicitly consented prompt.
    This class never reads environment variables or discovers credentials.
    """

    _COMPLEX_PATTERNS = re.compile(
        r"\b(analise|analisa|compare|comparar|avalie|avalia|arquitetura|projete|"
        r"implemente|depure|investigue|planeje|plano|estrategia|passo\s+a\s+passo|"
        r"multi(?:etapa|ple)|trade-?off|prove|demonstre|racioc[ií]nio)\b",
        re.IGNORECASE,
    )
    _STANDARD_PATTERNS = re.compile(
        r"\b(explique|resuma|resumo|por\s+que|como\s+funciona|diferen[cç]a|"
        r"exemplo|ajude|sugira|escreva|traduza|revise)\b",
        re.IGNORECASE,
    )

    def __init__(
        self,
        local_provider: ModelProvider,
        remote_provider: ModelProvider | None = None,
        *,
        remote_enabled: bool = False,
    ) -> None:
        if remote_enabled and remote_provider is None:
            raise ValueError("remote routing requires an explicitly injected provider")
        self.local_provider = local_provider
        self.remote_provider = remote_provider
        self.remote_enabled = bool(remote_enabled)
        self.name = "model-router"

    @classmethod
    def classify(cls, prompt: str) -> TaskComplexity:
        normalized = " ".join(prompt.split())
        words = normalized.split()
        if cls._COMPLEX_PATTERNS.search(normalized) or len(words) >= 80:
            return TaskComplexity.COMPLEX
        if cls._STANDARD_PATTERNS.search(normalized) or len(words) >= 20:
            return TaskComplexity.STANDARD
        return TaskComplexity.SIMPLE

    def select(
        self,
        prompt: str,
        *,
        is_private: bool = True,
        has_context: bool = False,
        has_tools: bool = False,
        remote_consent: bool = False,
    ) -> RouteDecision:
        complexity = self.classify(prompt)
        if complexity != TaskComplexity.COMPLEX:
            return RouteDecision(complexity, self.local_provider.name, "local route for simple/standard task", False)
        if is_private or has_context or has_tools:
            return RouteDecision(complexity, self.local_provider.name, "private context, history, memory, or tools require local execution", False)
        if not remote_consent:
            return RouteDecision(complexity, self.local_provider.name, "complex remote route requires per-request consent", False)
        if not self.remote_enabled or self.remote_provider is None:
            return RouteDecision(complexity, self.local_provider.name, "remote provider is disabled", False)
        return RouteDecision(complexity, self.remote_provider.name, "explicitly consented public prompt", True)

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        # An ordinary provider call is conservatively private. Never infer consent
        # from configuration, task complexity, or a caller-provided system prompt.
        self.select(user_prompt, is_private=True, has_context=bool(system_prompt))
        return self.local_provider.generate(system_prompt, user_prompt)

    def generate_public(self, prompt: str, *, remote_consent: bool = False) -> str:
        """Generate from one public prompt, without history/system/memory context."""
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 20_000:
            raise ValueError("public prompt must contain 1 to 20,000 characters")
        decision = self.select(
            prompt,
            is_private=False,
            remote_consent=remote_consent,
        )
        provider = self.remote_provider if decision.remote else self.local_provider
        if provider is None:
            raise ProviderUnavailable("The selected provider is unavailable.")
        return provider.generate("", prompt)

    def complete(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 384,
        **kwargs: Any,
    ) -> Any:
        """Tool-capable requests are pinned to the local provider."""
        last_user = next(
            (str(item.get("content", "")) for item in reversed(messages)
             if isinstance(item, dict) and item.get("role") == "user"),
            "",
        )
        self.select(
            last_user,
            is_private=True,
            has_context=True,
            has_tools=bool(tools),
        )
        complete = getattr(self.local_provider, "complete", None)
        if not callable(complete):
            raise ProviderUnavailable("The selected local provider does not support chat completions.")
        return complete(
            system_prompt,
            messages,
            tools=tools,
            max_tokens=max_tokens,
            **kwargs,
        )

    def stream(self, system_prompt: str, user_prompt: str, *, cancel_token: Any = None):
        """Forward local streaming; no remote stream receives agent context."""
        stream = getattr(self.local_provider, "stream", None)
        if not callable(stream):
            raise ProviderUnavailable("The selected local provider does not support streaming.")
        yield from stream(system_prompt, user_prompt, cancel_token=cancel_token)
