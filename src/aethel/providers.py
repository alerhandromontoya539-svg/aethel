from __future__ import annotations

from dataclasses import dataclass
from threading import Event, Lock
from typing import Callable, Iterator, Protocol


class ProviderUnavailable(RuntimeError):
    pass


class ProviderCancelled(ProviderUnavailable):
    """A caller explicitly cancelled an in-flight model request."""


class CancellationToken:
    """Thread-safe cancellation signal with callbacks for closing active I/O."""

    def __init__(self) -> None:
        self._event = Event()
        self._lock = Lock()
        self._callbacks: list[Callable[[], None]] = []
        self.reason = "cancelled"

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self, reason: str = "cancelled") -> None:
        with self._lock:
            self.reason = reason[:80]
            if self._event.is_set():
                return
            self._event.set()
            callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass

    def register(self, callback: Callable[[], None]) -> Callable[[], None]:
        with self._lock:
            if self._event.is_set():
                callback()
                return lambda: None
            self._callbacks.append(callback)

        def unregister() -> None:
            with self._lock:
                if callback in self._callbacks:
                    self._callbacks.remove(callback)

        return unregister

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise ProviderCancelled(self.reason)


class ModelProvider(Protocol):
    name: str

    def generate(self, system_prompt: str, user_prompt: str) -> str: ...


class StreamingModelProvider(Protocol):
    name: str

    def stream(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        cancel_token: CancellationToken | None = None,
    ) -> Iterator[str]: ...


@dataclass(slots=True)
class OfflineProvider:
    """Honest no-model mode; never pretends a template is generated intelligence."""

    name: str = "offline"

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        del system_prompt, user_prompt
        raise ProviderUnavailable(
            "Nenhum modelo de linguagem está configurado. Os comandos de memória, "
            "objetivos e estado continuam disponíveis em modo local."
        )


class PydanticAIGroqProvider:
    """Optional Groq adapter; credentials must be passed explicitly by the caller."""

    name = "pydantic-ai/groq"

    def __init__(self, model_name: str, api_key: str) -> None:
        if not api_key.strip():
            raise ValueError("an explicit provider credential is required")
        try:
            from pydantic_ai import Agent
            from pydantic_ai.models.groq import GroqModel
            from pydantic_ai.providers.groq import GroqProvider
        except ImportError as exc:
            raise ProviderUnavailable(
                "Instale o extra opcional pydantic-ai-slim[groq] para habilitar Groq."
            ) from exc
        model = GroqModel(model_name, provider=GroqProvider(api_key=api_key))
        self._agent = Agent(model, output_type=str)

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        result = self._agent.run_sync(
            user_prompt,
            instructions=system_prompt,
        )
        return str(result.output)
