"""Parse and validate LLM trade decisions. Anything malformed is dropped, never guessed."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any

from ea.models import Action, TradeSignal

SIGNAL_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "signals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "action": {"type": "string", "enum": ["BUY", "SELL", "HOLD"]},
                    "entry": {"type": ["number", "null"]},
                    "stop_loss": {"type": ["number", "null"]},
                    "take_profit": {"type": ["number", "null"]},
                    "confidence": {"type": "integer", "minimum": 1, "maximum": 10},
                    "rationale": {"type": "string"},
                },
                "required": ["symbol", "action", "confidence", "rationale"],
            },
        }
    },
    "required": ["signals"],
}

# For structured outputs (output_config.format): every object closed, every property required,
# no numeric bounds (not supported there). Range checks stay in parse_signals.
STRICT_SIGNAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "signals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "action": {"type": "string", "enum": ["BUY", "SELL", "HOLD"]},
                    "entry": {"type": ["number", "null"]},
                    "stop_loss": {"type": ["number", "null"]},
                    "take_profit": {"type": ["number", "null"]},
                    "confidence": {"type": "integer"},
                    "rationale": {"type": "string"},
                },
                "required": ["symbol", "action", "entry", "stop_loss", "take_profit", "confidence", "rationale"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["signals"],
    "additionalProperties": False,
}

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class ParseResult:
    signals: list[TradeSignal]
    errors: list[str]


def _num(value: Any, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{field} must be a number")
    x = float(value)
    if not math.isfinite(x) or x <= 0:
        raise ValueError(f"{field} must be a positive finite number")
    return x


def _one(item: Any) -> TradeSignal:
    if not isinstance(item, dict):
        raise ValueError("signal must be an object")
    symbol = str(item.get("symbol", "")).strip().upper()
    if not symbol:
        raise ValueError("symbol is required")
    try:
        action = Action(str(item.get("action", "")).strip().upper())
    except ValueError as exc:
        raise ValueError(f"{symbol}: action must be BUY, SELL or HOLD") from exc
    conf = item.get("confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)) or int(conf) != conf or not 1 <= conf <= 10:
        raise ValueError(f"{symbol}: confidence must be an integer 1-10")
    signal = TradeSignal(
        symbol=symbol,
        action=action,
        entry=_num(item.get("entry"), f"{symbol}.entry"),
        stop_loss=_num(item.get("stop_loss"), f"{symbol}.stop_loss"),
        take_profit=_num(item.get("take_profit"), f"{symbol}.take_profit"),
        confidence=int(conf),
        rationale=str(item.get("rationale", ""))[:1000],
    )
    if action is not Action.HOLD and (signal.stop_loss is None or signal.take_profit is None):
        raise ValueError(f"{symbol}: {action.value} requires stop_loss and take_profit")
    return signal


def _extract_json(text: str) -> Any:
    """Find the signals JSON in a reply that may carry prose or several code fences.

    Tries every fenced block and the whole text, then scans for an embedded object or
    array. Prefers an object with a "signals" key. Truncated JSON still fails."""
    candidates = [m.group(1).strip() for m in _FENCE.finditer(text)] + [text]
    found: list[Any] = []
    for chunk in candidates:
        try:
            found.append(json.loads(chunk))
            continue
        except json.JSONDecodeError:
            pass
        decoder = json.JSONDecoder()
        for i, ch in enumerate(chunk):
            if ch in "{[":
                try:
                    obj, _ = decoder.raw_decode(chunk, i)
                except json.JSONDecodeError:
                    continue
                found.append(obj)
                break
    for obj in found:
        if isinstance(obj, dict) and "signals" in obj:
            return obj
    for obj in found:
        if isinstance(obj, (dict, list)):
            return obj
    json.loads(text)  # nothing usable: raise the decoder's error for the message
    return None


def parse_signals(payload: str | dict[str, Any] | list[Any]) -> ParseResult:
    if isinstance(payload, str):
        try:
            payload = _extract_json(payload.strip())
        except json.JSONDecodeError as exc:
            return ParseResult([], [f"invalid JSON: {exc}"])

    if isinstance(payload, dict):
        items = payload["signals"] if "signals" in payload else [payload]
    elif isinstance(payload, list):
        items = payload
    else:
        return ParseResult([], ["payload must be an object or array"])
    if not isinstance(items, list):
        return ParseResult([], ["'signals' must be an array"])

    signals: list[TradeSignal] = []
    errors: list[str] = []
    for item in items:
        try:
            signals.append(_one(item))
        except ValueError as exc:
            errors.append(str(exc))
    return ParseResult(signals, errors)
