from dataclasses import replace
from datetime import datetime, timedelta, timezone

from ea.config import NewsConfig
from ea.journal import Journal
from ea.models import OrderResult, Side
from ea.news.guard import NewsGuard
from ea.news.models import CalendarEvent
from ea.risk.exposure import exposure_legs
from fakes import SPECS, FakeGateway

T = datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc)
NOW = T - timedelta(minutes=5)
NFP = CalendarEvent("mt5:101", "mt5", T, "USD", "Nonfarm Payrolls", "high", "180K", "150K", None, True, None)
JPY = CalendarEvent("mt5:104", "mt5", T, "JPY", "BoJ", "high", None, None, None, True, None)


class Gateway(FakeGateway):
    def __init__(self, stops_level=0, fail=False):
        super().__init__()
        self.stops_level = stops_level
        self.fail = fail
        self.modified: list[tuple] = []
        self.closed: list[int] = []

    def symbol_spec(self, symbol):
        return replace(SPECS[symbol], stops_level=self.stops_level)

    def modify_position(self, ticket, sl, tp):
        self.modified.append((ticket, sl, tp))
        return OrderResult(ok=not self.fail, ticket=ticket, message="rejected" if self.fail else "done")

    def close_position(self, ticket):
        self.closed.append(ticket)
        return OrderResult(ok=not self.fail, ticket=ticket, message="rejected" if self.fail else "done")


def legs(symbol):
    if symbol not in SPECS:
        raise KeyError(f"unknown symbol {symbol}")
    s = SPECS[symbol]
    return exposure_legs(s.name, s.currency_base, s.currency_profit)


def guard(gw, journal=None, dry_run=False, **cfg):
    return NewsGuard(gw, journal or Journal(":memory:"), replace(NewsConfig(), **cfg), magic=gw.magic,
                     dry_run=dry_run, legs_fn=legs)


def test_profitable_buy_moves_sl_to_open_price():
    gw = Gateway()
    pos = gw.add_position("EURUSD", Side.BUY, 0.5, 1.0990, sl=1.0970, tp=1.1030)
    acts = guard(gw).run([NFP], NOW)
    assert gw.modified == [(pos.ticket, 1.0990, 1.1030)] and gw.closed == []
    assert [(a.action, a.status) for a in acts] == [("BE", "DONE")]


def test_profitable_sell_moves_sl_to_open_price():
    gw = Gateway()
    pos = gw.add_position("EURUSD", Side.SELL, 0.5, 1.1010, sl=1.1030, tp=1.0970)
    guard(gw).run([NFP], NOW)
    assert gw.modified == [(pos.ticket, 1.1010, 1.0970)]


def test_tiny_profit_below_threshold_counts_as_not_profitable():
    gw = Gateway(stops_level=10)  # threshold = 10 points + 2 points spread = 0.00012
    pos = gw.add_position("EURUSD", Side.BUY, 0.5, 1.09993, sl=1.0980)  # +5 points
    guard(gw).run([NFP], NOW)
    assert gw.modified == [] and gw.closed == [pos.ticket]


def test_losing_position_closed_by_default_and_kept_with_keep():
    gw = Gateway()
    pos = gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    assert [a.action for a in guard(gw).run([NFP], NOW)] == ["CLOSE"]
    assert gw.closed == [pos.ticket]

    gw2 = Gateway()
    gw2.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    acts = guard(gw2, pre_news_losing_action="keep").run([NFP], NOW)
    assert [(a.action, a.status) for a in acts] == [("KEEP", "DONE")]
    assert gw2.closed == [] and gw2.modified == []


def test_position_already_at_breakeven_is_untouched():
    gw = Gateway()
    gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.1010)  # losing now, but SL at BE
    gw.add_position("GBPUSD", Side.SELL, 0.5, 1.2690, sl=1.2680)  # SL beyond BE
    assert guard(gw).run([NFP], NOW) == []
    assert gw.modified == [] and gw.closed == []


def test_foreign_magic_and_unrelated_currency_untouched():
    gw = Gateway()
    gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    gw._positions[0] = replace(gw._positions[0], magic=7)
    gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    assert guard(gw).run([JPY], NOW) == []
    assert [a.ticket for a in guard(gw).run([NFP], NOW)] == [gw._positions[1].ticket]


def test_acts_once_per_position_and_event_even_after_restart():
    gw, j = Gateway(), Journal(":memory:")
    gw.add_position("EURUSD", Side.BUY, 0.5, 1.0990, sl=1.0970)
    guard(gw, j).run([NFP], NOW)
    guard(gw, j).run([NFP], NOW + timedelta(seconds=30))  # new instance, same journal
    assert len(gw.modified) == 1


def test_dry_run_sends_nothing_and_logs_DRY_RUN():
    gw, j = Gateway(), Journal(":memory:")
    gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    acts = guard(gw, j, dry_run=True).run([NFP], NOW)
    assert gw.closed == [] and [(a.action, a.status) for a in acts] == [("CLOSE", "DRY_RUN")]
    log = j.recent_decisions()[0]
    assert log["signal"]["action"] == "PRE_NEWS_CLOSE" and log["status"] == "DRY_RUN"
    assert log["signal"]["event"] == "Nonfarm Payrolls"
    assert guard(gw, j, dry_run=True).run([NFP], NOW) == []  # logged once


def test_failed_broker_call_retries_at_most_3_times():
    gw, j = Gateway(fail=True), Journal(":memory:")
    gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    for i in range(5):
        acts = guard(gw, j).run([NFP], NOW + timedelta(seconds=30 * i))
        if i < 3:
            assert acts[0].status == "FAILED"
    assert len(gw.closed) == 3


def test_spec_lookup_failure_skips_only_that_position():
    gw = Gateway()
    gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    broken = replace(gw._positions[0], ticket=999, symbol="BROKEN")
    gw._positions.insert(0, broken)
    acts = guard(gw).run([NFP], NOW)
    assert [(a.ticket, a.status) for a in acts] == [(999, "FAILED"), (gw._positions[1].ticket, "DONE")]
    assert gw.closed == [gw._positions[1].ticket]


def test_monitor_loop_runs_guard_each_iteration():
    from ea.cli import run_monitor

    class Svc:
        guard_calls = 0

        def run_news_guard(self):
            Svc.guard_calls += 1
            return []

        def publish_status(self):
            return {"account": {"equity": 1.0}, "portfolio": {"heat_pct": 0.0}}

    run_monitor(Svc(), interval=0, iterations=2)
    assert Svc.guard_calls == 2


def test_service_run_news_guard_uses_due_events():
    from ea.config import TradingConfig
    from ea.news.calendar import CalendarService
    from ea.risk.engine import RiskConfig
    from ea.service import TradingService

    class Src:
        def load(self, now):
            return [NFP]

    gw = Gateway()
    pos = gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    svc = TradingService(gw, RiskConfig(), TradingConfig(watchlist=("EURUSD",), dry_run=False), Journal(":memory:"),
                         calendar=CalendarService(NewsConfig(), Src(), None), clock=lambda: NOW)
    assert [a.action for a in svc.run_news_guard()] == ["CLOSE"] and gw.closed == [pos.ticket]
    later = TradingService(gw, RiskConfig(), TradingConfig(watchlist=("EURUSD",)), Journal(":memory:"),
                           calendar=CalendarService(NewsConfig(), Src(), None), clock=lambda: T - timedelta(minutes=11))
    assert later.run_news_guard() == []


def test_two_due_events_on_one_currency_act_once_per_position():
    gw, j = Gateway(), Journal(":memory:")
    retail = CalendarEvent("mt5:102", "mt5", T, "USD", "Retail Sales", "high", None, None, None, True, None)
    losing = gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    winning = gw.add_position("GBPUSD", Side.BUY, 0.5, 1.2690, sl=1.2670)
    acts = guard(gw, j).run([NFP, retail], NOW)
    assert gw.closed == [losing.ticket] and gw.modified == [(winning.ticket, 1.2690, None)]
    assert sorted(a.status for a in acts) == ["DONE", "DONE"]
    assert guard(gw, j).run([NFP, retail], NOW) == []  # both (ticket, event) keys recorded


def test_failure_before_decision_is_labelled_check():
    gw = Gateway()
    gw.add_position("EURUSD", Side.BUY, 0.5, 1.1010, sl=1.0990)
    gw._positions[0] = replace(gw._positions[0], symbol="BROKEN")
    acts = guard(gw).run([NFP], NOW)
    assert [(a.action, a.status) for a in acts] == [("CHECK", "FAILED")]


def test_guard_failure_does_not_skip_the_heartbeat():
    from ea.cli import run_monitor

    class Svc:
        published = 0

        def run_news_guard(self):
            raise RuntimeError("positions_get failed")

        def publish_status(self):
            Svc.published += 1
            return {"account": {"equity": 1.0}, "portfolio": {"heat_pct": 0.0}}

    run_monitor(Svc(), interval=0, iterations=2)
    assert Svc.published == 2
