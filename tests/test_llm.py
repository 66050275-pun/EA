import pytest

from ea.llm.condense import atr, condense, ema, swing_points
from ea.llm.schema import parse_signals
from ea.models import Action
from ea.risk.correlation import correlation_matrix, pearson
from fakes import make_candles


def test_parse_fenced_batch_and_normalises():
    text = """Here you go:
```json
{"signals": [
  {"symbol": "eurusd", "action": "buy", "entry": 1.1, "stop_loss": 1.098, "take_profit": 1.104, "confidence": 7, "rationale": "bos"},
  {"symbol": "XAUUSD", "action": "HOLD", "confidence": 3, "rationale": "range"}
]}
```"""
    r = parse_signals(text)
    assert r.errors == []
    assert [s.symbol for s in r.signals] == ["EURUSD", "XAUUSD"]
    assert r.signals[0].action is Action.BUY and r.signals[1].action is Action.HOLD


@pytest.mark.parametrize(
    "item, fragment",
    [
        ({"symbol": "EURUSD", "action": "LONG", "confidence": 5}, "action"),
        ({"symbol": "EURUSD", "action": "BUY", "confidence": 5, "stop_loss": 1.09}, "requires stop_loss"),
        ({"symbol": "EURUSD", "action": "BUY", "confidence": 11, "stop_loss": 1, "take_profit": 2}, "confidence"),
        ({"symbol": "EURUSD", "action": "BUY", "confidence": 5, "stop_loss": -1, "take_profit": 2}, "positive"),
        ({"symbol": "EURUSD", "action": "BUY", "confidence": 5, "stop_loss": "nan", "take_profit": 2}, "finite"),
    ],
)
def test_parse_rejects_bad_items_but_keeps_good_ones(item, fragment):
    good = {"symbol": "GBPUSD", "action": "HOLD", "confidence": 2}
    r = parse_signals({"signals": [item, good]})
    assert len(r.signals) == 1 and r.signals[0].symbol == "GBPUSD"
    assert fragment in r.errors[0]


def test_parse_invalid_json():
    assert parse_signals("not json").errors


def test_indicators():
    bars = make_candles(1.1, 0.0008, 300)
    a = atr(bars)
    assert a is not None and 0.0008 <= a < 0.003
    assert ema([1.0] * 30, 20) == pytest.approx(1.0)
    assert atr(bars[:5]) is None
    highs, lows = swing_points(bars)
    assert highs and lows


def test_condense_is_compact_and_has_levels():
    bars = make_candles(1.1, 0.0008, 288)
    text = condense("EURUSD", bars, 5, raw_bars=36, spread=0.00002)
    assert text.startswith("## EURUSD M5 (288 closed bars")
    assert "ATR14" in text and "swing highs:" in text
    assert len(text.splitlines()) == 6 + 36
    assert len(text) < 2500  # cheap enough to send hourly for 5 symbols


def test_correlation():
    assert pearson([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert pearson([1, 2, 3, 4], [8, 6, 4, 2]) == pytest.approx(-1.0)
    assert pearson([1, 1, 1], [1, 2, 3]) is None
    a = make_candles(1.1, 0.001, 200, 60)
    m = correlation_matrix({"A": a, "B": a, "C": make_candles(1.1, 0.001, 200, 60, phase=3.0)})
    assert m[("A", "B")] == pytest.approx(1.0) and m[("B", "A")] == pytest.approx(1.0)
    assert m[("A", "C")] < 0.9


def test_prompts_forbid_trading_symbols_in_blackout():
    from ea.llm.prompts import MCP_PROMPT, SYSTEM_PROMPT

    rule = '- Never propose BUY/SELL for a symbol whose currency is listed under "blackout now".'
    assert rule in SYSTEM_PROMPT and rule in MCP_PROMPT


# ---------------------------------------------------------------- final review: JSON wrapped without a fence
_SIG = '{"signals": [{"symbol": "EURUSD", "action": "HOLD", "confidence": 3, "rationale": "range"}]}'


def test_parse_json_after_unfenced_prose():
    r = parse_signals("Here are my signals:\n" + _SIG)
    assert [s.symbol for s in r.signals] == ["EURUSD"] and r.errors == []


def test_parse_json_followed_by_trailing_prose():
    r = parse_signals(_SIG + "\n\nLet me know if you need more.")
    assert [s.symbol for s in r.signals] == ["EURUSD"]


def test_parse_skips_a_non_json_fence_before_the_json_fence():
    text = "```python\nprint('levels')\n```\nThen:\n```json\n" + _SIG + "\n```"
    assert [s.symbol for s in parse_signals(text).signals] == ["EURUSD"]


def test_parse_still_rejects_truncated_json():
    assert parse_signals("Signals: " + _SIG[:40]).signals == []
