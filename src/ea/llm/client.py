"""Claude client for the hourly AI worker, via the maxplus relay (Anthropic Messages format).

The API key is passed in by the caller (read from the environment); it is never
logged or stored. `anthropic` is imported lazily so the rest of the package and
the tests run without it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Protocol

from ea.config import AIConfig
from ea.llm.schema import STRICT_SIGNAL_SCHEMA

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass(frozen=True)
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    def to_dict(self) -> dict[str, int]:
        return asdict(self)


@dataclass(frozen=True)
class LLMResult:
    text: str
    stop_reason: str | None
    model: str
    request_id: str | None
    usage: LLMUsage
    refused: bool
    fallback_used: bool


class LLMClient(Protocol):
    def complete(self, system: str, user: str) -> LLMResult: ...

    def list_models(self) -> list[str]: ...


def _int(value: Any) -> int:
    return int(value) if isinstance(value, (int, float)) else 0


class AnthropicLLM:
    def __init__(self, cfg: AIConfig, api_key: str, client: Any | None = None):
        self.cfg = cfg
        if client is None:
            import anthropic

            client = anthropic.Anthropic(
                base_url=cfg.base_url,
                api_key=api_key,
                timeout=float(cfg.timeout_seconds),
                max_retries=cfg.max_retries,
            )
        self._client = client

    def _request(self, system: str, user: str) -> dict[str, Any]:
        system_block: dict[str, Any] = {"type": "text", "text": system}
        if self.cfg.prompt_cache:
            system_block["cache_control"] = {"type": "ephemeral"}
        output_config: dict[str, Any] = {"effort": self.cfg.effort}
        if self.cfg.structured_output:
            output_config["format"] = {"type": "json_schema", "schema": STRICT_SIGNAL_SCHEMA}
        # No `thinking` (always adaptive on current models), no sampling params, no prefill.
        return {
            "model": self.cfg.model,
            "max_tokens": self.cfg.max_tokens,
            "system": [system_block],
            "messages": [{"role": "user", "content": user}],
            "output_config": output_config,
        }

    def complete(self, system: str, user: str) -> LLMResult:
        # Stream: a long Opus answer through a Cloudflare-fronted relay can exceed the
        # 100 s limit for a silent HTTP response; streamed events keep the connection alive.
        kwargs = self._request(system, user)
        if self.cfg.refusal_fallback:
            manager = self._client.beta.messages.stream(**kwargs, betas=[FALLBACK_BETA], fallbacks="default")
        else:
            manager = self._client.messages.stream(**kwargs)
        with manager as stream:
            response = stream.get_final_message()
            request_id = getattr(stream, "request_id", None)  # streamed: the id lives on the stream
        return self._result(response, request_id)

    @staticmethod
    def _result(response: Any, request_id: str | None = None) -> LLMResult:
        content = list(getattr(response, "content", None) or [])
        # after a server-side fallback, everything before the last fallback block is the declined model's output
        last_fallback = max((i for i, b in enumerate(content) if getattr(b, "type", None) == "fallback"), default=-1)
        text = "".join(b.text for b in content[last_fallback + 1 :] if getattr(b, "type", None) == "text")
        u = getattr(response, "usage", None)
        usage = LLMUsage(
            _int(getattr(u, "input_tokens", 0)),
            _int(getattr(u, "output_tokens", 0)),
            _int(getattr(u, "cache_read_input_tokens", 0)),
            _int(getattr(u, "cache_creation_input_tokens", 0)),
        )
        iterations = getattr(u, "iterations", None) or []
        stop_reason = getattr(response, "stop_reason", None)
        return LLMResult(
            text=text,
            stop_reason=stop_reason,
            model=str(getattr(response, "model", "")),
            request_id=request_id or getattr(response, "_request_id", None),
            usage=usage,
            refused=stop_reason == "refusal",
            fallback_used=any(getattr(i, "type", None) == "fallback_message" for i in iterations),
        )

    def list_models(self) -> list[str]:
        return [m.id for m in self._client.models.list()]
