"""`ea-cli ai-check`: verify the relay before running the worker.

Lists the models, sends one tiny ping, and if the ping fails, retries with optional
features switched off to tell the operator which `[ai]` flag the relay rejects.
It never writes config and never prints the key.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from ea.config import AIConfig
from ea.llm.client import LLMClient
from ea.llm.schema import parse_signals

PING_SYSTEM = "You are a connectivity check. Reply with JSON only."
PING_USER = (
    'Return exactly: {"signals": [{"symbol": "TEST", "action": "HOLD", "entry": null, "stop_loss": null, '
    '"take_profit": null, "confidence": 1, "rationale": "ping"}]}'
)
_OPTIONAL_FEATURES = ("refusal_fallback", "structured_output", "prompt_cache")


def _error(exc: BaseException) -> str:
    status = getattr(exc, "status_code", None)
    return f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")  # never the message: it may echo request data


def _is_auth_error(exc: BaseException) -> bool:
    return getattr(exc, "status_code", None) in (401, 403) or type(exc).__name__ in (
        "AuthenticationError", "PermissionDeniedError")


class _AuthFailed(Exception):
    def __init__(self, text: str, status: int | None):
        super().__init__(text)
        self.status = status


def _ping(cfg: AIConfig, make_llm: Callable[[AIConfig], LLMClient]) -> tuple[bool, list[str]]:
    try:
        res = make_llm(cfg).complete(PING_SYSTEM, PING_USER)
    except Exception as exc:
        if _is_auth_error(exc):
            raise _AuthFailed(_error(exc), getattr(exc, "status_code", None)) from None
        return False, [f"ping failed: {_error(exc)}"]
    parsed = parse_signals(res.text)
    found = any(s.symbol == "TEST" for s in parsed.signals)
    u = res.usage
    lines = [
        f"ping: stop_reason={res.stop_reason} model={res.model} request_id={res.request_id}",
        f"usage: input={u.input_tokens} output={u.output_tokens} cache_read={u.cache_read_input_tokens}"
        + (" (refusal fallback used)" if res.fallback_used else ""),
        f"TEST signal parsed: {'yes' if found else 'no'}",
    ]
    return (found and not res.refused), lines


def ai_check(cfg: AIConfig, api_key: str | None, make_llm: Callable[[AIConfig], LLMClient]) -> tuple[bool, list[str]]:
    if not api_key:
        return False, [f"no API key: set the {cfg.api_key_env} environment variable"]

    lines = [f"base_url: {cfg.base_url}", f"model: {cfg.model}, effort: {cfg.effort}"]
    try:
        models = make_llm(cfg).list_models()
        lines.append(f"models: {', '.join(models)}")
        lines.append(f"{cfg.model}: available" if cfg.model in models else f"{cfg.model}: NOT in the relay's model list")
    except Exception as exc:
        lines.append(f"list models failed: {_error(exc)}")

    try:
        ok, ping_lines = _ping(cfg, make_llm)
    except _AuthFailed as exc:
        if exc.status == 403 or (exc.status is None and "PermissionDenied" in str(exc)):
            advice = ("the relay refused the request (HTTP 403): the key may lack access to this model, "
                      "or a firewall (e.g. Cloudflare) is blocking this machine")
        else:
            advice = f"the relay rejected the API key: check {cfg.api_key_env}"
        lines += [f"ping failed: {exc}", advice]
        return False, lines
    lines += ping_lines
    if ok:
        lines.append("OK: the worker can use this configuration")
        return True, lines

    trial, disabled = cfg, []
    for flag in _OPTIONAL_FEATURES:
        if not getattr(trial, flag):
            continue
        trial = replace(trial, **{flag: False})
        disabled.append(flag)
        try:
            works, _ = _ping(trial, make_llm)
        except _AuthFailed:
            works = False
        if works:
            lines += [f"set {name} = false in [ai]" for name in disabled]
            return False, lines
    lines.append("the relay rejected every feature combination: check the key, model and base_url")
    return False, lines
