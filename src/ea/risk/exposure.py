"""Net currency exposure, measured in risk units (% of account at risk).

A trade on BASE/QUOTE is long BASE and short QUOTE (reversed for SELL), weighted
by the money at risk. Example from the proposal: Long EURUSD 1% + Long XAUUSD 1%
=> USD exposure -2%, so a further Long GBPUSD (short USD) must be blocked.

Symbols whose base and profit currency are the same (e.g. US30 quoted in USD on
many brokers) are treated as a single asset leg named after the symbol, unless
an override is configured.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence

from ea.models import Side

Leg = tuple[str, int]


def exposure_legs(
    symbol: str,
    currency_base: str,
    currency_profit: str,
    overrides: Mapping[str, Sequence[Sequence[str | int]]] | None = None,
) -> tuple[Leg, ...]:
    if overrides and symbol in overrides:
        return tuple((str(name), int(sign)) for name, sign in overrides[symbol])
    if currency_base and currency_profit and currency_base != currency_profit:
        return ((currency_base, 1), (currency_profit, -1))
    return ((symbol, 1),)


def net_exposure(items: Iterable[tuple[Sequence[Leg], Side, float]]) -> dict[str, float]:
    """items: (legs, side, risk_pct). Returns signed exposure per currency/asset."""
    totals: dict[str, float] = defaultdict(float)
    for legs, side, risk_pct in items:
        for name, sign in legs:
            totals[name] += sign * side.sign * risk_pct
    return dict(totals)
