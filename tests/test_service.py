import asyncio

import pytest

from ea.config import TradingConfig, load_config
from ea.journal import Journal
from ea.mcp_server import build_server
from ea.models import Action, Side, TradeSignal
from ea.risk.engine import RiskConfig
from ea.service import TradingService
from fakes import FakeGateway

SIGNAL = TradeSignal("EURUSD", Action.BUY, 1.10000, 1.09800, 1.10400, 7, "test")


def make_service(dry_run: bool = True, gw: FakeGateway | None = None) -> tuple[TradingService, FakeGateway]:
    gw = gw or FakeGateway()
    trading = TradingConfig(watchlist=("EURUSD", "GBPUSD", "XAUUSD"), dry_run=dry_run)
    return TradingService(gw, RiskConfig(), trading, Journal(":memory:")), gw


def test_dry_run_evaluates_and_journals_without_sending():
    svc, gw = make_service(dry_run=True)
    out = svc.submit_signal(SIGNAL)
    assert out["decision"]["status"] == "APPROVED"
    assert out["order"] is None and gw.sent == []
    assert svc.journal.recent_decisions()[0]["status"] == "APPROVED"


def test_live_mode_sends_engine_sized_order():
    svc, gw = make_service(dry_run=False)
    out = svc.submit_signal(SIGNAL)
    assert out["order"]["ok"]
    sent = gw.sent[0]
    assert (sent.side, sent.volume, sent.sl, sent.tp) == (Side.BUY, 0.5, 1.098, 1.104)
    # the new position now counts towards portfolio risk
    assert svc.portfolio_risk()["heat_pct"] == pytest.approx(1.0)
    # and a second EURUSD idea is blocked as a duplicate
    assert svc.submit_signal(SIGNAL)["decision"]["status"] == "REJECTED"


def test_symbol_outside_watchlist_is_rejected():
    svc, _ = make_service()
    out = svc.submit_signal(TradeSignal("US30", Action.BUY, 44002, 43900, 44300, 8))
    assert out["decision"]["rejections"][0]["code"] == "WATCHLIST"


def test_daily_loss_engages_persistent_kill_switch():
    svc, gw = make_service(dry_run=False)
    svc.account_status()  # anchors day-start equity at 10,000
    gw.set_equity(9_650.0)
    first = svc.submit_signal(SIGNAL)
    assert first["decision"]["rejections"][0]["code"] == "DAILY_LOSS"
    assert svc.journal.kill_switch() is not None
    gw.set_equity(10_000.0)  # even after recovery, a human must release it
    assert svc.submit_signal(SIGNAL)["decision"]["rejections"][0]["code"] == "KILL_SWITCH"
    svc.release_kill_switch()
    assert svc.submit_signal(SIGNAL)["decision"]["status"] == "APPROVED"


def test_snapshot_and_summary_text():
    svc, gw = make_service()
    gw.add_position("XAUUSD", Side.BUY, 0.1, 2400.0, sl=2390.0)
    snap = svc.market_snapshot()
    assert "## EURUSD M5" in snap and "## XAUUSD M5" in snap and "live bid" in snap
    assert "heat 1.0%" in svc.portfolio_summary()


def test_close_refused_in_dry_run():
    svc, gw = make_service(dry_run=True)
    pos = gw.add_position("EURUSD", Side.BUY, 0.1, 1.1, sl=1.098)
    assert not svc.close_position(pos.ticket)["ok"]
    assert gw.positions()


def test_mcp_server_exposes_no_sizing_or_release_tool():
    svc, _ = make_service()
    server = build_server(svc)
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert set(tools) == {
        "get_account_status",
        "get_market_snapshot",
        "get_portfolio_risk",
        "submit_trade_signal",
        "close_position",
        "engage_kill_switch",
        "get_recent_decisions",
    }
    params = set(tools["submit_trade_signal"].input_schema["properties"])
    assert not params & {"volume", "lot", "lots", "size"}
    assert not any("release" in name for name in tools)


def test_mcp_submit_round_trip():
    svc, _ = make_service()
    server = build_server(svc)
    result = asyncio.run(
        server.call_tool(
            "submit_trade_signal",
            {"symbol": "EURUSD", "action": "BUY", "confidence": 7, "rationale": "t",
             "entry": 1.1, "stop_loss": 1.098, "take_profit": 1.104},
        )
    )
    assert not result.is_error
    assert result.structured_content["decision"]["status"] == "APPROVED"
    assert result.structured_content["decision"]["volume"] == 0.5
    assert result.structured_content["decision"]["risk_amount"] == 100.0


def test_example_config_loads(monkeypatch):
    monkeypatch.setenv("MT5_LOGIN", "123")
    cfg = load_config("config/settings.example.toml")
    assert cfg.mt5.login == 123 and cfg.mt5.allow_live is False
    assert cfg.trading.dry_run is True and "XAUUSD" in cfg.trading.watchlist
    assert cfg.risk.max_portfolio_heat_pct == 3.0
    assert cfg.risk.exposure_overrides["US30"] == [["US30", 1], ["USD", -1]]


def test_config_rejects_unknown_keys(tmp_path):
    p = tmp_path / "bad.toml"
    p.write_text("[risk]\nrisk_per_trade = 5\n")
    with pytest.raises(ValueError, match="unknown RiskConfig keys"):
        load_config(p)


def test_publish_status_feeds_dashboard_and_monitor_loop(capsys):
    from ea.cli import run_monitor

    svc, gw = make_service(dry_run=False)
    gw.add_position("XAUUSD", Side.BUY, 0.1, 2400.0, sl=2390.0)
    snap = svc.publish_status()
    assert snap["portfolio"]["heat_pct"] == pytest.approx(1.0)
    assert snap["positions"][0]["risk_pct"] == pytest.approx(1.0) and snap["positions"][0]["own"]
    latest = svc.journal.latest_snapshot()
    assert latest["account"]["equity"] == 10_000.0 and latest["limits"]["max_heat_pct"] == 3.0

    run_monitor(svc, interval=0, iterations=2)
    assert len(svc.journal.equity_history()) == 3
    assert "heat 1.0%" in capsys.readouterr().out

    # an order also refreshes the dashboard immediately
    svc.submit_signal(SIGNAL)
    assert len(svc.journal.latest_snapshot()["positions"]) == 2


def test_monitor_survives_errors(capsys):
    from ea.cli import run_monitor

    class Broken:
        def publish_status(self):
            raise RuntimeError("terminal disconnected")

    run_monitor(Broken(), interval=0, iterations=2)
    assert capsys.readouterr().err.count("terminal disconnected") == 2


# ---------------------------------------------------------------- economic calendar wiring
from datetime import datetime, timedelta, timezone  # noqa: E402

from ea.config import NewsConfig  # noqa: E402
from ea.news.calendar import CalendarService  # noqa: E402
from ea.news.models import CalendarEvent  # noqa: E402

CLOCK = datetime(2026, 12, 4, 13, 10, tzinfo=timezone.utc)


def news_event(uid, minutes, cur="USD", title="Nonfarm Payrolls", impact="high"):
    return CalendarEvent(uid, "mt5", CLOCK + timedelta(minutes=minutes), cur, title, impact,
                         "180K", "150K", None, True, None)


class Src:
    def __init__(self, events):
        self.events = events

    def load(self, now):
        return self.events


def cal_service(events, ff_events=None, dry_run=True):
    gw = FakeGateway()
    cal = CalendarService(NewsConfig(), Src(events), Src(ff_events))
    trading = TradingConfig(watchlist=("EURUSD", "GBPUSD", "XAUUSD", "US30"), dry_run=dry_run)
    svc = TradingService(gw, RiskConfig(), trading, Journal(":memory:"), calendar=cal, clock=lambda: CLOCK)
    return svc, gw


def test_blackout_blocks_submit_and_tradeable_symbols():
    svc, gw = cal_service([news_event("mt5:1", 20)])
    out = svc.submit_signal(SIGNAL)
    assert out["decision"]["rejections"][0]["code"] == "NEWS_BLACKOUT"
    assert svc.tradeable_symbols() == ["US30"]  # no USD leg without an override
    assert set(svc.active_blackouts()) == {"USD"}
    assert "USD" in svc.watchlist_currencies() and "EUR" in svc.watchlist_currencies()


def test_no_blackout_after_window_allows_trade():
    svc, _ = cal_service([news_event("mt5:1", -31)])
    assert svc.submit_signal(SIGNAL)["decision"]["status"] == "APPROVED"
    assert svc.tradeable_symbols() == ["EURUSD", "GBPUSD", "XAUUSD", "US30"]


def test_unavailable_calendar_blocks_everything():
    svc, _ = cal_service(None, None)
    assert svc.submit_signal(SIGNAL)["decision"]["rejections"][0]["code"] == "CALENDAR_UNAVAILABLE"
    assert svc.tradeable_symbols() == []


def test_snapshot_text_includes_calendar_section():
    svc, _ = cal_service([news_event("mt5:1", 20)])
    text = svc.market_snapshot(["EURUSD"])
    assert "## Economic calendar (source: mt5, times Asia/Bangkok)" in text
    assert "blackout now: USD until 21:00 (Nonfarm Payrolls 20:30)" in text


def test_publish_status_stores_calendar_status_and_latest_events():
    svc, _ = cal_service([news_event("mt5:1", 20), news_event("mt5:2", 60, cur="JPY", title="BoJ"),
                          news_event("mt5:3", 60 * 49, title="Too far")])
    payload = svc.publish_status()
    assert payload["calendar"]["status"] == "ok_mt5" and payload["calendar"]["source"] == "mt5"
    assert payload["calendar"]["blackouts"][0]["currency"] == "USD"
    latest = svc.journal.get_json("calendar_latest")
    assert latest["status"] == "ok_mt5"
    assert [e["uid"] for e in latest["events"]] == ["mt5:1"]  # JPY not on the watchlist, +49h beyond window


def test_calendar_report_for_cli():
    svc, _ = cal_service([news_event("mt5:1", 20)])
    rep = svc.calendar_report()
    assert rep["status"] == "ok_mt5" and rep["blackouts_now"][0]["currency"] == "USD"
    assert rep["next_24h"][0]["title"] == "Nonfarm Payrolls"
    assert rep["legs"]["XAUUSD"] == [["XAU", 1], ["USD", -1]]


def test_journal_json_kv_round_trip():
    j = Journal(":memory:")
    assert j.get_json("x") is None
    j.set_json("x", {"a": [1, 2]})
    assert j.get_json("x") == {"a": [1, 2]}


def test_service_without_calendar_is_unchanged():
    svc, _ = make_service()
    assert "Economic calendar" not in svc.market_snapshot(["EURUSD"])
    assert svc.submit_signal(SIGNAL)["decision"]["status"] == "APPROVED"
    assert svc.publish_status()["calendar"]["status"] == "disabled"


def test_calendar_latest_marks_events_causing_blackout():
    svc, _ = cal_service([news_event("mt5:1", 20), news_event("mt5:2", 180, title="ISM")])
    svc.publish_status()
    flags = {e["uid"]: e["blackout"] for e in svc.journal.get_json("calendar_latest")["events"]}
    assert flags == {"mt5:1": True, "mt5:2": False}


def test_unresolvable_watchlist_symbol_does_not_break_evaluate_or_status():
    gw = FakeGateway()
    cal = CalendarService(NewsConfig(), Src([news_event("mt5:1", 20)]), None)
    trading = TradingConfig(watchlist=("EURUSD", "BTCUSD"), dry_run=True)  # BTCUSD unknown to this broker
    svc = TradingService(gw, RiskConfig(), trading, Journal(":memory:"), calendar=cal, clock=lambda: CLOCK)
    assert svc.submit_signal(SIGNAL)["decision"]["rejections"][0]["code"] == "NEWS_BLACKOUT"
    assert svc.publish_status()["calendar"]["blackouts"][0]["currency"] == "USD"
    assert svc.tradeable_symbols() == []
    assert svc.calendar_report()["legs"]["BTCUSD"] == "unavailable"


def test_calendar_detail_reaches_report_and_status():
    class Mt5:
        last_error = "missing: no such file"

        def load(self, now):
            return None

    gw = FakeGateway()
    cal = CalendarService(NewsConfig(), Mt5(), Src([news_event("ff:1", 20)]))
    svc = TradingService(gw, RiskConfig(), TradingConfig(watchlist=("EURUSD",)), Journal(":memory:"),
                         calendar=cal, clock=lambda: CLOCK)
    assert svc.calendar_report()["detail"] == "MT5: missing: no such file"
    assert svc.publish_status()["calendar"]["detail"] == "MT5: missing: no such file"
