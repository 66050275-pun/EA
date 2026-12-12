"""Net currency exposure, measured in risk units (% of account at risk).

A trade on BASE/QUOTE is long BASE and short QUOTE (reversed for SELL), weighted
by the money at risk. Example from the proposal: Long EURUSD 1% + Long XAUUSD 1%
=> USD exposure -2%, so a further Long GBPUSD (short USD) must be blocked.

When a broker reports base == profit currency, metals and crypto are inferred from
the symbol name (XAUUSD -> XAU / USD, BTCUSDm -> BTC / USD). Anything else (e.g. US30
quoted in USD) is treated as a single asset leg named after the symbol, unless an
override is configured.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence

from ea.models import Side

Leg = tuple[str, int]

# Metals and crypto that some brokers report with base currency = USD (e.g. XAUUSD base "USD").
_ASSET_QUOTE = re.compile(r"^(XAU|XAG|XPT|XPD|BTC|ETH|LTC|XRP|SOL|BCH|ADA|DOT)(USD|EUR|GBP|JPY|AUD|CHF|CAD)",
                          re.IGNORECASE)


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
    m = _ASSET_QUOTE.match(symbol)
    if m:  # broker reported base == profit: infer from the name (XAUUSDm -> XAU / USD)
        return ((m.group(1).upper(), 1), (m.group(2).upper(), -1))
    return ((symbol, 1),)


def net_exposure(items: Iterable[tuple[Sequence[Leg], Side, float]]) -> dict[str, float]:
    """items: (legs, side, risk_pct). Returns signed exposure per currency/asset."""
    totals: dict[str, float] = defaultdict(float)
    for legs, side, risk_pct in items:
        for name, sign in legs:
            totals[name] += sign * side.sign * risk_pct
    return dict(totals)
