"""MetaTrader 5 gateway built on MetaQuotes' official `MetaTrader5` Python package.

Requirements: Windows (or Wine), a running MT5 terminal with "Algo Trading" enabled.
The package talks to the local terminal over IPC; it has no remote/REST mode.

Safety rails implemented here (independent of the risk engine):
* Orders that OPEN risk are refused on a non-demo account unless `allow_live=True`.
* Modify/close only touch positions carrying this EA's magic number.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import ModuleType
from typing import Any

from ea.gateway.base import TIMEFRAMES, GatewayError
from ea.models import AccountInfo, Candle, OrderRequest, OrderResult, Position, Side, SymbolSpec, Tick
from ea.risk.sizing import round_to_tick, tick_loss_per_lot

_OK_RETCODES_NAMES = ("TRADE_RETCODE_DONE", "TRADE_RETCODE_PLACED", "TRADE_RETCODE_DONE_PARTIAL")


def _import_mt5() -> ModuleType:
    try:
        import MetaTrader5  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - depends on platform
        raise GatewayError(
            "MetaTrader5 package not available. Install on Windows with: pip install MetaTrader5"
        ) from exc
    return MetaTrader5


def _ts(epoch: float) -> datetime:
    # MT5 returns broker SERVER time encoded as an epoch; we keep it tz-aware for
    # consistency, but it is server time, not true UTC.
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc)


class MT5Gateway:
    def __init__(
        self,
        *,
        magic: int,
        deviation_points: int = 20,
        allow_live: bool = False,
        terminal_path: str | None = None,
        login: int | None = None,
        password: str | None = None,
        server: str | None = None,
        mt5_module: ModuleType | Any | None = None,
    ):
        self.magic = magic
        self.deviation = deviation_points
        self.allow_live = allow_live
        self._terminal_path = terminal_path
        self._login = login
        self._password = password
        self._server = server
        self._mt5 = mt5_module if mt5_module is not None else _import_mt5()
        self._spec_cache: dict[str, SymbolSpec] = {}

    # ------------------------------------------------------------------ session
    def connect(self) -> None:
        args: list[Any] = [self._terminal_path] if self._terminal_path else []
        kwargs: dict[str, Any] = {}
        if self._login:
            kwargs.update(login=int(self._login), password=self._password or "", server=self._server or "")
        if not self._mt5.initialize(*args, **kwargs):
            raise GatewayError(f"MT5 initialize failed: {self._mt5.last_error()}")

    def shutdown(self) -> None:
        self._mt5.shutdown()

    def _error(self, what: str) -> GatewayError:
        return GatewayError(f"{what} failed: {self._mt5.last_error()}")

    # ------------------------------------------------------------------ reads
    def account(self) -> AccountInfo:
        ai = self._mt5.account_info()
        if ai is None:
            raise self._error("account_info")
        return AccountInfo(
            login=int(ai.login),
            currency=ai.currency,
            balance=float(ai.balance),
            equity=float(ai.equity),
            margin_free=float(ai.margin_free),
            leverage=int(ai.leverage),
            is_demo=ai.trade_mode == self._mt5.ACCOUNT_TRADE_MODE_DEMO,
        )

    def _symbol_info(self, symbol: str) -> Any:
        if not self._mt5.symbol_select(symbol, True):
            raise self._error(f"symbol_select({symbol})")
        info = self._mt5.symbol_info(symbol)
        if info is None:
            raise self._error(f"symbol_info({symbol})")
        return info

    def symbol_spec(self, symbol: str) -> SymbolSpec:
        info = self._symbol_info(symbol)
        tick_value_loss = getattr(info, "trade_tick_value_loss", 0.0) or info.trade_tick_value
        spec = SymbolSpec(
            name=info.name,
            digits=int(info.digits),
            point=float(info.point),
            tick_size=float(info.trade_tick_size),
            tick_value_loss=float(tick_value_loss),
            contract_size=float(info.trade_contract_size),
            volume_min=float(info.volume_min),
            volume_max=float(info.volume_max),
            volume_step=float(info.volume_step),
            stops_level=int(info.trade_stops_level),
            freeze_level=int(info.trade_freeze_level),
            currency_base=info.currency_base,
            currency_profit=info.currency_profit,
            trade_allowed=info.trade_mode == self._mt5.SYMBOL_TRADE_MODE_FULL,
        )
        self._spec_cache[symbol] = spec
        return spec

    def tick(self, symbol: str) -> Tick:
        self._symbol_info(symbol)
        t = self._mt5.symbol_info_tick(symbol)
        if t is None:
            raise self._error(f"symbol_info_tick({symbol})")
        return Tick(symbol=symbol, bid=float(t.bid), ask=float(t.ask), time=_ts(t.time))

    def candles(self, symbol: str, timeframe: str, count: int) -> list[Candle]:
        if timeframe not in TIMEFRAMES:
            raise ValueError(f"unknown timeframe {timeframe}; use one of {TIMEFRAMES}")
        self._symbol_info(symbol)
        tf = getattr(self._mt5, f"TIMEFRAME_{timeframe}")
        rates = self._mt5.copy_rates_from_pos(symbol, tf, 0, count + 1)
        if rates is None:
            raise self._error(f"copy_rates_from_pos({symbol}, {timeframe})")
        bars = [
            Candle(
                time=_ts(r["time"]),
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                tick_volume=int(r["tick_volume"]),
            )
            for r in rates
        ]
        return bars[:-1][-count:]  # drop the still-forming bar

    def _to_position(self, p: Any) -> Position:
        return Position(
            ticket=int(p.ticket),
            symbol=p.symbol,
            side=Side.BUY if p.type == self._mt5.POSITION_TYPE_BUY else Side.SELL,
            volume=float(p.volume),
            price_open=float(p.price_open),
            sl=float(p.sl) or None,
            tp=float(p.tp) or None,
            profit=float(p.profit),
            magic=int(p.magic),
            comment=p.comment,
        )

    def positions(self) -> list[Position]:
        raw = self._mt5.positions_get()
        if raw is None:
            raise self._error("positions_get")
        return [self._to_position(p) for p in raw]

    def loss_per_lot(self, symbol: str, side: Side, entry: float, stop: float) -> float:
        order_type = self._mt5.ORDER_TYPE_BUY if side is Side.BUY else self._mt5.ORDER_TYPE_SELL
        profit = self._mt5.order_calc_profit(order_type, symbol, 1.0, entry, stop)
        if profit is not None:
            return abs(float(profit))
        spec = self._spec_cache.get(symbol) or self.symbol_spec(symbol)
        return tick_loss_per_lot(spec, entry, stop)

    # ------------------------------------------------------------------ writes
    def _filling(self, info: Any) -> int:
        mode = int(getattr(info, "filling_mode", 0))
        if mode & int(getattr(self._mt5, "SYMBOL_FILLING_FOK", 1)):
            return self._mt5.ORDER_FILLING_FOK
        if mode & int(getattr(self._mt5, "SYMBOL_FILLING_IOC", 2)):
            return self._mt5.ORDER_FILLING_IOC
        return self._mt5.ORDER_FILLING_RETURN

    def _ok_retcodes(self) -> set[int]:
        return {getattr(self._mt5, n) for n in _OK_RETCODES_NAMES if hasattr(self._mt5, n)}

    def _send(self, request: dict[str, Any]) -> OrderResult:
        result = self._mt5.order_send(request)
        if result is None:
            return OrderResult(ok=False, message=f"order_send returned None: {self._mt5.last_error()}")
        ok = result.retcode in self._ok_retcodes()
        return OrderResult(
            ok=ok,
            ticket=int(result.order) or None,
            price=float(result.price) or None,
            volume=float(result.volume) or None,
            retcode=int(result.retcode),
            message=str(result.comment),
        )

    def _own_position(self, ticket: int) -> Position:
        raw = self._mt5.positions_get(ticket=ticket)
        if not raw:
            raise GatewayError(f"position {ticket} not found")
        pos = self._to_position(raw[0])
        if pos.magic != self.magic:
            raise GatewayError(f"position {ticket} does not belong to this EA (magic {pos.magic} != {self.magic})")
        return pos

    def place_market_order(self, request: OrderRequest) -> OrderResult:
        account = self.account()
        if not account.is_demo and not self.allow_live:
            return OrderResult(ok=False, message="refused: live account and allow_live is false")
        info = self._symbol_info(request.symbol)
        spec = self._spec_cache.get(request.symbol) or self.symbol_spec(request.symbol)
        t = self.tick(request.symbol)
        buy = request.side is Side.BUY
        return self._send(
            {
                "action": self._mt5.TRADE_ACTION_DEAL,
                "symbol": request.symbol,
                "volume": float(request.volume),
                "type": self._mt5.ORDER_TYPE_BUY if buy else self._mt5.ORDER_TYPE_SELL,
                "price": t.ask if buy else t.bid,
                "sl": round_to_tick(request.sl, spec),
                "tp": round_to_tick(request.tp, spec),
                "deviation": self.deviation,
                "magic": self.magic,
                "comment": request.comment[:31],
                "type_time": self._mt5.ORDER_TIME_GTC,
                "type_filling": self._filling(info),
            }
        )

    def modify_position(self, ticket: int, sl: float | None, tp: float | None) -> OrderResult:
        pos = self._own_position(ticket)
        spec = self._spec_cache.get(pos.symbol) or self.symbol_spec(pos.symbol)
        return self._send(
            {
                "action": self._mt5.TRADE_ACTION_SLTP,
                "position": ticket,
                "symbol": pos.symbol,
                "sl": round_to_tick(sl, spec) if sl else 0.0,
                "tp": round_to_tick(tp, spec) if tp else 0.0,
                "magic": self.magic,
            }
        )

    def close_position(self, ticket: int) -> OrderResult:
        pos = self._own_position(ticket)
        info = self._symbol_info(pos.symbol)
        t = self.tick(pos.symbol)
        closing_buy = pos.side is Side.SELL
        return self._send(
            {
                "action": self._mt5.TRADE_ACTION_DEAL,
                "position": ticket,
                "symbol": pos.symbol,
                "volume": pos.volume,
                "type": self._mt5.ORDER_TYPE_BUY if closing_buy else self._mt5.ORDER_TYPE_SELL,
                "price": t.ask if closing_buy else t.bid,
                "deviation": self.deviation,
                "magic": self.magic,
                "comment": "ea:close",
                "type_time": self._mt5.ORDER_TIME_GTC,
                "type_filling": self._filling(info),
            }
        )
