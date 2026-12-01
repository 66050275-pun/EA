"""Rolling return correlation between symbols (time-aligned closes)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from itertools import combinations

from ea.models import Candle


def log_returns(closes: Sequence[float]) -> list[float]:
    return [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]


def pearson(a: Sequence[float], b: Sequence[float]) -> float | None:
    n = min(len(a), len(b))
    if n < 3:
        return None
    a, b = a[-n:], b[-n:]
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return None
    return cov / math.sqrt(va * vb)


def correlation_matrix(
    candles_by_symbol: Mapping[str, Sequence[Candle]], min_points: int = 30
) -> dict[tuple[str, str], float]:
    """Pairwise correlation of log returns on bars present for both symbols.

    Keys are stored in both orders, so lookups need not sort the pair.
    """
    closes = {s: {c.time: c.close for c in cs} for s, cs in candles_by_symbol.items()}
    result: dict[tuple[str, str], float] = {}
    for a, b in combinations(sorted(closes), 2):
        common = sorted(closes[a].keys() & closes[b].keys())
        if len(common) < min_points + 1:
            continue
        rho = pearson(
            log_returns([closes[a][t] for t in common]),
            log_returns([closes[b][t] for t in common]),
        )
        if rho is not None:
            result[(a, b)] = result[(b, a)] = rho
    return result
