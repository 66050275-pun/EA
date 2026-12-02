import json

import pytest

from ea.config import load_config
from ea.llm.schema import STRICT_SIGNAL_SCHEMA


# ---------------------------------------------------------------- Task 1: config + strict schema
def test_ai_config_defaults_and_example_file():
    a = load_config("config/settings.example.toml").ai
    assert (a.model, a.effort, a.max_retries, a.timeout_seconds, a.minute_offset) == ("claude-opus-5-5", "medium", 0, 300, 1)
    assert a.base_url == "https://api.maxplus-ai.cc/claude-native" and a.api_key_env == "MAXPLUS_API_KEY"
    assert a.structured_output and a.refusal_fallback and a.prompt_cache and not a.trade_weekends
    assert a.market_stale_minutes == 10 and a.max_tokens == 16000 and load_config(None).ai.enabled


def test_ai_effort_validated(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[ai]\neffort = "High"\n')
    assert load_config(p).ai.effort == "high"
    p.write_text('[ai]\neffort = "extreme"\n')
    with pytest.raises(ValueError, match="must be one of"):
        load_config(p)


def test_ai_config_rejects_unknown_keys(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[ai]\napi_key = "ccsk-should-not-be-here"\n')
    with pytest.raises(ValueError, match="unknown AIConfig keys"):
        load_config(p)


def test_strict_schema_is_closed_and_has_no_bounds():
    def walk(node):
        if isinstance(node, dict):
            if "properties" in node:
                assert node.get("additionalProperties") is False
                assert sorted(node["required"]) == sorted(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(STRICT_SIGNAL_SCHEMA)
    text = json.dumps(STRICT_SIGNAL_SCHEMA)
    assert "minimum" not in text and "maximum" not in text
    item = STRICT_SIGNAL_SCHEMA["properties"]["signals"]["items"]["properties"]
    assert set(item) == {"symbol", "action", "entry", "stop_loss", "take_profit", "confidence", "rationale"}
    assert item["entry"]["type"] == ["number", "null"] and item["action"]["enum"] == ["BUY", "SELL", "HOLD"]
