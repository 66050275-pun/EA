"""Condense candles into compact text for the LLM (token-cheap, no images).

Gives the model: recent raw bars, ATR, EMAs, swing highs/lows and the session
range, so it can judge structure (BOS, ranges) and anchor SL/TP to real levels.
"""

from __future__ import annotations

from collections.abc import Sequence

from ea.models import Candle


def atr(candles: Sequence[Candle], period: int = 14) -> float | None:
    """Wilder's ATR."""
    if len(candles) < period + 1:
        return None
    trs = [
        max(c.high - c.low, abs(c.high - p.close), abs(c.low - p.close))
        for p, c in zip(candles, candles[1:])
    ]
    value = sum(trs[:period]) / period
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def ema(values: Sequence[float], period: int) -> float | None:
    if len(values) < period:
        return None
    k = 2 / (period + 1)
    value = sum(values[:period]) / period
    for v in values[period:]:
        value = v * k + value * (1 - k)
    return value


def swing_points(candles: Sequence[Candle], strength: int = 3) -> tuple[list[Candle], list[Candle]]:
    """Fractal swings: a bar whose high (low) is the extreme of `strength` bars each side."""
    highs: list[Candle] = []
    lows: list[Candle] = []
    for i in range(strength, len(candles) - strength):
        window = candles[i - strength : i + strength + 1]
        c = candles[i]
        if c.high == max(w.high for w in window):
            highs.append(c)
        if c.low == min(w.low for w in window):
            lows.append(c)
    return highs, lows


def condense(
    symbol: str,
    candles: Sequence[Candle],
    digits: int,
    *,
    timeframe: str = "M5",
    raw_bars: int = 36,
    swings: int = 5,
    spread: float | None = None,
) -> str:
    if not candles:
        return f"## {symbol} {timeframe}: no data"
    f = f"{{:.{digits}f}}"
    closes = [c.close for c in candles]
    last = candles[-1]
    a = atr(candles)
    e20, e50 = ema(closes, 20), ema(closes, 50)
    highs, lows = swing_points(candles)
    hi = max(c.high for c in candles)
    lo = min(c.low for c in candles)

    def fmt(x: float | None) -> str:
        return f.format(x) if x is not None else "n/a"

    lines = [
        f"## {symbol} {timeframe} ({len(candles)} closed bars, broker time) last={last.time:%Y-%m-%d %H:%M}",
        f"close {fmt(last.close)} | ATR14 {fmt(a)} | EMA20 {fmt(e20)} | EMA50 {fmt(e50)}"
        + (f" | spread {fmt(spread)}" if spread is not None else ""),
        f"window range {fmt(lo)} - {fmt(hi)}",
        "swing highs: " + ", ".join(f"{fmt(c.high)}@{c.time:%H:%M}" for c in highs[-swings:]),
        "swing lows: " + ", ".join(f"{fmt(c.low)}@{c.time:%H:%M}" for c in lows[-swings:]),
        f"last {min(raw_bars, len(candles))} bars (time,o,h,l,c):",
    ]
    for c in candles[-raw_bars:]:
        lines.append(f"{c.time:%H:%M},{fmt(c.open)},{fmt(c.high)},{fmt(c.low)},{fmt(c.close)}")
    return "\n".join(lines)
