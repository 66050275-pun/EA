"""In-memory broker used by the tests (no MetaTrader needed)."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from ea.models import AccountInfo, Candle, OrderRequest, OrderResult, Position, Side, SymbolSpec, Tick
from ea.risk.sizing import tick_loss_per_lot


def _spec(name, digits, tick, base, profit, contract, tick_value=1.0, stops_level=0):
    return SymbolSpec(
        name=name,
        digits=digits,
        point=tick,
        tick_size=tick,
        tick_value_loss=tick_value,
        contract_size=contract,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        stops_level=stops_level,
        freeze_level=0,
        currency_base=base,
        currency_profit=profit,
    )


SPECS = {
    "EURUSD": _spec("EURUSD", 5, 0.00001, "EUR", "USD", 100_000),
    "GBPUSD": _spec("GBPUSD", 5, 0.00001, "GBP", "USD", 100_000),
    "XAUUSD": _spec("XAUUSD", 2, 0.01, "XAU", "USD", 100),
    "US30": _spec("US30", 1, 0.1, "USD", "USD", 1, tick_value=0.1),
}

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)

TICKS = {
    "EURUSD": Tick("EURUSD", 1.09998, 1.10000, NOW),
    "GBPUSD": Tick("GBPUSD", 1.26998, 1.27000, NOW),
    "XAUUSD": Tick("XAUUSD", 2399.80, 2400.00, NOW),
    "US30": Tick("US30", 44000.0, 44002.0, NOW),
}

ACCOUNT = AccountInfo(login=1, currency="USD", balance=10_000.0, equity=10_000.0, margin_free=10_000.0, leverage=100, is_demo=True)


def make_candles(price: float, rng: float, count: int, step_minutes: int = 5, phase: float = 0.0) -> list[Candle]:
    """Deterministic wave with a fixed bar range `rng` (ATR ~= rng)."""
    start = NOW - timedelta(minutes=step_minutes * count)
    out = []
    prev = price
    for i in range(count):
        close = price + rng * 3 * math.sin(i / 7 + phase)
        o = prev
        hi = max(o, close) + rng / 2
        lo = min(o, close) - rng / 2
        out.append(Candle(start + timedelta(minutes=step_minutes * i), o, hi, lo, close, 100))
        prev = close
    return out


class FakeGateway:
    def __init__(self, account: AccountInfo = ACCOUNT):
        self._account = account
        self._positions: list[Position] = []
        self._next_ticket = 1000
        self.sent: list[OrderRequest] = []
        self.magic = 42

    # test helpers
    def set_equity(self, equity: float) -> None:
        self._account = replace(self._account, equity=equity)

    def add_position(self, symbol: str, side: Side, volume: float, price_open: float, sl: float | None, tp: float | None = None) -> Position:
        self._next_ticket += 1
        pos = Position(self._next_ticket, symbol, side, volume, price_open, sl, tp, 0.0, self.magic)
        self._positions.append(pos)
        return pos

    # BrokerGateway
    def account(self) -> AccountInfo:
        return self._account

    def symbol_spec(self, symbol: str) -> SymbolSpec:
        return SPECS[symbol]

    def tick(self, symbol: str) -> Tick:
        return TICKS[symbol]

    def candles(self, symbol: str, timeframe: str, count: int) -> list[Candle]:
        t = TICKS[symbol]
        mid = (t.bid + t.ask) / 2
        if timeframe == "H1":
            # distinct phase per symbol so correlations are not trivially 1
            phase = {"EURUSD": 0.0, "GBPUSD": 0.3, "XAUUSD": 2.0, "US30": 4.0}[symbol]
            return make_candles(mid, mid * 0.001, count, 60, phase)
        rng = {"EURUSD": 0.0008, "GBPUSD": 0.0010, "XAUUSD": 3.0, "US30": 40.0}[symbol]
        return make_candles(mid, rng, count)

    def positions(self) -> list[Position]:
        return list(self._positions)

    def loss_per_lot(self, symbol: str, side: Side, entry: float, stop: float) -> float:
        return tick_loss_per_lot(SPECS[symbol], entry, stop)

    def place_market_order(self, request: OrderRequest) -> OrderResult:
        self.sent.append(request)
        t = TICKS[request.symbol]
        price = t.ask if request.side is Side.BUY else t.bid
        pos = self.add_position(request.symbol, request.side, request.volume, price, request.sl, request.tp)
        return OrderResult(ok=True, ticket=pos.ticket, price=price, volume=request.volume, retcode=10009, message="done")

    def modify_position(self, ticket: int, sl: float | None, tp: float | None) -> OrderResult:
        return OrderResult(ok=True, ticket=ticket)

    def close_position(self, ticket: int) -> OrderResult:
        self._positions = [p for p in self._positions if p.ticket != ticket]
        return OrderResult(ok=True, ticket=ticket)
