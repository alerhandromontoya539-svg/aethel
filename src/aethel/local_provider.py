from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from time import perf_counter
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

from aethel.providers import CancellationToken, ProviderUnavailable


@dataclass(slots=True)
class LocalToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(slots=True)
class LocalCompletion:
    content: str
    tool_calls: list[LocalToolCall]
    latency_seconds: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass(slots=True)
class OpenAICompatibleLocalProvider:
    """Adapter for a local OpenAI-compatible server; non-loopback hosts are refused."""

    base_url: str
    model_name: str
    timeout_seconds: float = 90.0
    name: str = "local-openai-compatible"

    def __post_init__(self) -> None:
        parsed = urllib.parse.urlsplit(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("base_url must be an HTTP(S) URL on a loopback host")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("credentials, query strings, and fragments are not accepted in base_url")
        if parsed.hostname.casefold() not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("local provider must bind to localhost or a loopback IP")
        if not self.model_name.strip():
            raise ValueError("model_name is required")
        if not 1 <= self.timeout_seconds <= 600:
            raise ValueError("timeout must be between 1 and 600 seconds")

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        completion = self.complete(
            system_prompt,
            [{"role": "user", "content": user_prompt}],
        )
        if completion.tool_calls:
            raise ProviderUnavailable("Local model returned a tool call when no tools were supplied.")
        return completion.content

    def complete(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 384,
        cancel_token: CancellationToken | None = None,
    ) -> LocalCompletion:
        """Call a local OpenAI-compatible chat endpoint and parse bounded tool calls."""
        if not isinstance(messages, list) or len(messages) > 32:
            raise ValueError("messages must be a list containing at most 32 entries")
        if not 1 <= max_tokens <= 2048:
            raise ValueError("max_tokens must be between 1 and 2048")
        if tools is not None and (not isinstance(tools, list) or len(tools) > 8):
            raise ValueError("at most eight local tools may be supplied")
        safe_messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt}
        ]
        for message in messages:
            if not isinstance(message, dict) or message.get("role") not in {
                "user", "assistant", "tool"
            }:
                raise ValueError("message roles must be user, assistant, or tool")
            safe_messages.append(dict(message))
        payload_data: dict[str, Any] = {
            "model": self.model_name,
            "messages": safe_messages,
            "stream": False,
            "max_tokens": max_tokens,
        }
        if tools:
            payload_data["tools"] = tools
            payload_data["tool_choice"] = "auto"
        payload = json.dumps(payload_data, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self._chat_endpoint(),
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        started = perf_counter()
        if cancel_token:
            cancel_token.raise_if_cancelled()
        active_response: list[Any] = [None]
        unregister = cancel_token.register(
            lambda: active_response[0].close() if active_response[0] is not None else None
        ) if cancel_token else (lambda: None)
        try:
            with opener.open(request, timeout=self.timeout_seconds) as response:
                active_response[0] = response
                if cancel_token:
                    cancel_token.raise_if_cancelled()
                if response.status != 200:
                    raise ProviderUnavailable(f"Local model server returned HTTP {response.status}.")
                data = json.loads(response.read(2_000_000).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ProviderUnavailable(f"Local model server returned HTTP {exc.code}.") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if cancel_token and cancel_token.cancelled:
                cancel_token.raise_if_cancelled()
            raise ProviderUnavailable("Local model server is unavailable or timed out.") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderUnavailable("Local model server returned invalid JSON.") from exc
        finally:
            unregister()
        try:
            message = data["choices"][0]["message"]
            content = message.get("content") or ""
            raw_calls = message.get("tool_calls") or []
        except (KeyError, IndexError, AttributeError, TypeError) as exc:
            raise ProviderUnavailable("Local model server returned an unexpected response shape.") from exc
        if not isinstance(content, str) or not isinstance(raw_calls, list) or len(raw_calls) > 8:
            raise ProviderUnavailable("Local model server returned invalid chat content or too many tool calls.")
        calls: list[LocalToolCall] = []
        for raw_call in raw_calls:
            try:
                function = raw_call["function"]
                name = function["name"]
                raw_arguments = function.get("arguments", {})
                if isinstance(raw_arguments, str):
                    arguments = json.loads(raw_arguments)
                else:
                    arguments = raw_arguments
            except (KeyError, TypeError, json.JSONDecodeError) as exc:
                raise ProviderUnavailable("Local model returned malformed tool-call arguments.") from exc
            if not isinstance(name, str) or not 1 <= len(name) <= 80 or not isinstance(arguments, dict):
                raise ProviderUnavailable("Local model returned an invalid tool-call shape.")
            call_id = raw_call.get("id") if isinstance(raw_call, dict) else None
            calls.append(LocalToolCall(str(call_id or uuid4()), name, arguments))
        usage = data.get("usage") if isinstance(data, dict) else None
        usage = usage if isinstance(usage, dict) else {}
        return LocalCompletion(
            content=content,
            tool_calls=calls,
            latency_seconds=perf_counter() - started,
            prompt_tokens=self._optional_count(usage.get("prompt_tokens")),
            completion_tokens=self._optional_count(usage.get("completion_tokens")),
        )

    def stream(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        cancel_token: CancellationToken | None = None,
    ) -> Iterator[str]:
        """Stream OpenAI-compatible SSE content from the loopback model server."""
        if len(user_prompt) > 20_000 or len(system_prompt) > 40_000:
            raise ValueError("stream prompts exceed the local request limit")
        if cancel_token:
            cancel_token.raise_if_cancelled()
        request = urllib.request.Request(
            self._chat_endpoint(),
            data=json.dumps({
                "model": self.model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "stream": True,
                "max_tokens": 384,
            }, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        started = perf_counter()
        active_response: list[Any] = [None]
        unregister = cancel_token.register(
            lambda: active_response[0].close() if active_response[0] is not None else None
        ) if cancel_token else (lambda: None)
        try:
            with opener.open(request, timeout=self.timeout_seconds) as response:
                active_response[0] = response
                if cancel_token:
                    cancel_token.raise_if_cancelled()
                if response.status != 200:
                    raise ProviderUnavailable(f"Local model server returned HTTP {response.status}.")
                while True:
                    if cancel_token:
                        cancel_token.raise_if_cancelled()
                    remaining = self.timeout_seconds - (perf_counter() - started)
                    if remaining <= 0:
                        raise ProviderUnavailable("Local model stream exceeded its total timeout.")
                    try:
                        response.fp.raw._sock.settimeout(min(self.timeout_seconds, remaining))
                    except (AttributeError, OSError):
                        pass
                    line = response.readline(1_000_000)
                    if not line:
                        break
                    if not line.startswith(b"data:"):
                        continue
                    data = line[5:].strip()
                    if data == b"[DONE]":
                        return
                    try:
                        chunk = json.loads(data.decode("utf-8"))
                        choices = chunk.get("choices", [])
                        delta = choices[0].get("delta", {}) if choices else {}
                        content = delta.get("content", "") if isinstance(delta, dict) else ""
                    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, TypeError, IndexError) as exc:
                        raise ProviderUnavailable("Local model server returned invalid stream data.") from exc
                    if content:
                        if not isinstance(content, str):
                            raise ProviderUnavailable("Local model stream contained non-text content.")
                        yield content
        except urllib.error.HTTPError as exc:
            raise ProviderUnavailable(f"Local model server returned HTTP {exc.code}.") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if cancel_token and cancel_token.cancelled:
                cancel_token.raise_if_cancelled()
            raise ProviderUnavailable("Local model stream is unavailable or timed out.") from exc
        finally:
            unregister()

    def _chat_endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        elif base.endswith("/v1"):
            return f"{base}/chat/completions"
        return f"{base}/v1/chat/completions"

    @staticmethod
    def _optional_count(value: Any) -> int | None:
        return value if isinstance(value, int) and value >= 0 else None
