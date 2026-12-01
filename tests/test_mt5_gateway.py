"""MT5Gateway against a stand-in for the MetaTrader5 module (constants match the real package)."""

from types import SimpleNamespace

import pytest

from ea.gateway.base import GatewayError
from ea.gateway.mt5 import MT5Gateway
from ea.models import OrderRequest, Side

MAGIC = 26120101


class StubMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_REAL = 2
    SYMBOL_TRADE_MODE_FULL = 4
    SYMBOL_FILLING_FOK = 1
    SYMBOL_FILLING_IOC = 2
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    POSITION_TYPE_BUY = 0
    POSITION_TYPE_SELL = 1
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_SLTP = 6
    ORDER_TIME_GTC = 0
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_PLACED = 10008
    TIMEFRAME_M5 = 5

    def __init__(self, trade_mode=0, filling_mode=2):
        self.trade_mode = trade_mode
        self.filling_mode = filling_mode
        self.requests = []
        self.init_args = None
        self._positions = [
            SimpleNamespace(ticket=7, symbol="EURUSD", type=0, volume=0.5, price_open=1.1, sl=1.098, tp=0.0,
                            profit=12.0, magic=MAGIC, comment="ea"),
            SimpleNamespace(ticket=8, symbol="EURUSD", type=1, volume=1.0, price_open=1.1, sl=0.0, tp=0.0,
                            profit=-3.0, magic=0, comment="manual"),
        ]

    def initialize(self, *args, **kwargs):
        self.init_args = (args, kwargs)
        return True

    def shutdown(self):
        pass

    def last_error(self):
        return (1, "stub")

    def account_info(self):
        return SimpleNamespace(login=1, currency="USD", balance=10_000.0, equity=10_050.0, margin_free=9_000.0,
                               leverage=100, trade_mode=self.trade_mode)

    def symbol_select(self, symbol, enable):
        return True

    def symbol_info(self, symbol):
        return SimpleNamespace(
            name=symbol, digits=5, point=0.00001, trade_tick_size=0.00001, trade_tick_value=1.0,
            trade_tick_value_loss=1.0, trade_contract_size=100_000.0, volume_min=0.01, volume_max=100.0,
            volume_step=0.01, trade_stops_level=10, trade_freeze_level=0, currency_base="EUR",
            currency_profit="USD", trade_mode=4, filling_mode=self.filling_mode,
        )

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=1.09998, ask=1.10000, time=1_764_583_200)

    def copy_rates_from_pos(self, symbol, tf, start, count):
        return [
            {"time": 1_764_583_200 + i * 300, "open": 1.1, "high": 1.1005, "low": 1.0995, "close": 1.1 + i * 1e-5,
             "tick_volume": 10}
            for i in range(count)
        ]

    def positions_get(self, ticket=None):
        if ticket is None:
            return tuple(self._positions)
        return tuple(p for p in self._positions if p.ticket == ticket)

    def order_calc_profit(self, order_type, symbol, volume, price_open, price_close):
        sign = 1 if order_type == self.ORDER_TYPE_BUY else -1
        return sign * (price_close - price_open) * 100_000 * volume

    def order_send(self, request):
        self.requests.append(request)
        return SimpleNamespace(retcode=10009, order=555, price=request.get("price", 0.0),
                               volume=request.get("volume", 0.0), comment="Request executed")


def gateway(**kw):
    stub = StubMT5(**kw)
    return MT5Gateway(magic=MAGIC, mt5_module=stub, login=123, password="x", server="Demo"), stub


def test_reads_are_mapped():
    gw, stub = gateway()
    gw.connect()
    assert stub.init_args[1]["login"] == 123
    assert gw.account().is_demo
    spec = gw.symbol_spec("EURUSD")
    assert spec.tick_size == 0.00001 and spec.stops_level == 10 and spec.trade_allowed
    bars = gw.candles("EURUSD", "M5", 10)
    assert len(bars) == 10 and bars[-1].close == pytest.approx(1.1 + 9e-5)  # forming bar dropped
    pos = {p.ticket: p for p in gw.positions()}
    assert pos[7].side is Side.BUY and pos[7].tp is None and pos[8].sl is None
    assert gw.loss_per_lot("EURUSD", Side.BUY, 1.1, 1.098) == pytest.approx(200.0)


def test_market_order_request():
    gw, stub = gateway(filling_mode=2)
    res = gw.place_market_order(OrderRequest("EURUSD", Side.BUY, 0.5, 1.0980000001, 1.104, "ea c7"))
    assert res.ok and res.ticket == 555
    req = stub.requests[0]
    assert req["type"] == stub.ORDER_TYPE_BUY and req["price"] == 1.10000
    assert req["sl"] == 1.098 and req["magic"] == MAGIC
    assert req["type_filling"] == stub.ORDER_FILLING_IOC


def test_filling_mode_fallback_to_return():
    gw, stub = gateway(filling_mode=0)
    gw.place_market_order(OrderRequest("EURUSD", Side.SELL, 0.1, 1.102, 1.096))
    assert stub.requests[0]["type_filling"] == stub.ORDER_FILLING_RETURN
    assert stub.requests[0]["price"] == 1.09998


def test_live_account_is_refused_unless_allowed():
    gw, stub = gateway(trade_mode=StubMT5.ACCOUNT_TRADE_MODE_REAL)
    res = gw.place_market_order(OrderRequest("EURUSD", Side.BUY, 0.1, 1.098, 1.104))
    assert not res.ok and "live" in res.message and stub.requests == []


def test_only_own_positions_can_be_closed_or_modified():
    gw, stub = gateway()
    with pytest.raises(GatewayError, match="does not belong"):
        gw.close_position(8)
    with pytest.raises(GatewayError, match="does not belong"):
        gw.modify_position(8, 1.0, None)
    assert gw.close_position(7).ok
    req = stub.requests[-1]
    assert req["position"] == 7 and req["type"] == stub.ORDER_TYPE_SELL and req["price"] == 1.09998
