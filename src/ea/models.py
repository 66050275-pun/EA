"""Broker-neutral data types shared by the gateway, risk engine and services."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1


class Action(str, Enum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"

    def to_side(self) -> Side | None:
        return None if self is Action.HOLD else Side(self.value)


@dataclass(frozen=True)
class SymbolSpec:
    """Contract specification needed for sizing and order validation."""

    name: str
    digits: int
    point: float
    tick_size: float
    # Value of one tick move for 1.0 lot, in ACCOUNT currency, on the losing side.
    tick_value_loss: float
    contract_size: float
    volume_min: float
    volume_max: float
    volume_step: float
    stops_level: int  # minimum SL/TP distance from price, in points
    freeze_level: int  # in points
    currency_base: str
    currency_profit: str
    trade_allowed: bool = True


@dataclass(frozen=True)
class Tick:
    symbol: str
    bid: float
    ask: float
    time: datetime

    @property
    def spread(self) -> float:
        return self.ask - self.bid


@dataclass(frozen=True)
class Candle:
    time: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: int = 0


@dataclass(frozen=True)
class AccountInfo:
    login: int
    currency: str
    balance: float
    equity: float
    margin_free: float
    leverage: int
    is_demo: bool


@dataclass(frozen=True)
class Position:
    ticket: int
    symbol: str
    side: Side
    volume: float
    price_open: float
    sl: float | None  # None when the position has no stop loss
    tp: float | None
    profit: float
    magic: int = 0
    comment: str = ""


@dataclass(frozen=True)
class OrderRequest:
    symbol: str
    side: Side
    volume: float
    sl: float
    tp: float
    comment: str = ""


@dataclass(frozen=True)
class OrderResult:
    ok: bool
    ticket: int | None = None
    price: float | None = None
    volume: float | None = None
    retcode: int | None = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TradeSignal:
    """What the LLM is allowed to decide. Note: no volume field, by design."""

    symbol: str
    action: Action
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    confidence: int = 0
    rationale: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["action"] = self.action.value
        return d


@dataclass(frozen=True)
class OpenRisk:
    """Risk currently carried by one open position (input to portfolio checks)."""

    ticket: int
    symbol: str
    side: Side
    # Loss in account currency if the SL is hit; 0 when SL is at/beyond breakeven;
    # None when the position has no SL (unbounded risk).
    risk_amount: float | None
    legs: tuple[tuple[str, int], ...] = field(default_factory=tuple)
