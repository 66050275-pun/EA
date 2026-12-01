"""Broker gateway interface.

Everything above this layer (risk engine, LLM prompts, MCP tools, dashboard) only
talks to this Protocol, so a cTrader / IBKR gateway can be added later without
touching the risk logic.
"""

from __future__ import annotations

from typing import Protocol

from ea.models import AccountInfo, Candle, OrderRequest, OrderResult, Position, Side, SymbolSpec, Tick

TIMEFRAMES = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")


class GatewayError(RuntimeError):
    pass


class BrokerGateway(Protocol):
    def account(self) -> AccountInfo: ...

    def symbol_spec(self, symbol: str) -> SymbolSpec: ...

    def tick(self, symbol: str) -> Tick: ...

    def candles(self, symbol: str, timeframe: str, count: int) -> list[Candle]:
        """Return up to `count` CLOSED candles, oldest first (the forming bar is excluded)."""
        ...

    def positions(self) -> list[Position]: ...

    def loss_per_lot(self, symbol: str, side: Side, entry: float, stop: float) -> float:
        """Loss in account currency for 1.0 lot opened at `entry` and closed at `stop`."""
        ...

    def place_market_order(self, request: OrderRequest) -> OrderResult: ...

    def modify_position(self, ticket: int, sl: float | None, tp: float | None) -> OrderResult: ...

    def close_position(self, ticket: int) -> OrderResult: ...
