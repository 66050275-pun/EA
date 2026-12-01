"""Position sizing: fixed-fractional risk per trade.

The proposal's formula `Lot = Balance*1% / (|Entry-SL| * TickValue)` omits the
tick size. Tick value is the money value of ONE TICK, so the price distance must
first be converted into ticks:

    loss_per_lot = (|Entry - SL| / tick_size) * tick_value
    lot          = risk_budget / loss_per_lot

Without that conversion XAUUSD (tick 0.01) would be sized 100x too large.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from ea.models import SymbolSpec

_EPS = 1e-9


def tick_loss_per_lot(spec: SymbolSpec, entry: float, stop: float) -> float:
    ticks = abs(entry - stop) / spec.tick_size
    return ticks * spec.tick_value_loss


def round_to_tick(price: float, spec: SymbolSpec) -> float:
    ticks = round(price / spec.tick_size)
    return round(ticks * spec.tick_size, spec.digits)


def _step_decimals(step: float) -> int:
    exponent = Decimal(str(step)).normalize().as_tuple().exponent
    return max(0, -int(exponent))


def floor_to_step(volume: float, step: float) -> float:
    """Round DOWN to the broker's volume step (never round risk up)."""
    steps = math.floor(volume / step + _EPS)
    return round(steps * step, _step_decimals(step))


@dataclass(frozen=True)
class SizeResult:
    volume: float
    raw_volume: float
    loss_per_lot: float  # including commission
    risk_amount: float  # actual money at risk with `volume`
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


def size_position(
    *,
    risk_budget: float,
    loss_per_lot: float,
    spec: SymbolSpec,
    commission_per_lot: float = 0.0,
) -> SizeResult:
    per_lot = loss_per_lot + max(0.0, commission_per_lot)
    if risk_budget <= 0:
        return SizeResult(0.0, 0.0, per_lot, 0.0, "risk budget must be positive")
    if per_lot <= 0 or not math.isfinite(per_lot):
        return SizeResult(0.0, 0.0, per_lot, 0.0, f"invalid loss per lot: {per_lot}")

    raw = risk_budget / per_lot
    volume = floor_to_step(min(raw, spec.volume_max), spec.volume_step)

    if volume < spec.volume_min - _EPS:
        min_risk = spec.volume_min * per_lot
        return SizeResult(
            0.0,
            raw,
            per_lot,
            0.0,
            f"minimum volume {spec.volume_min} would risk {min_risk:.2f}, above budget {risk_budget:.2f}",
        )
    return SizeResult(volume, raw, per_lot, volume * per_lot)
