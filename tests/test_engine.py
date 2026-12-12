from dataclasses import replace

import pytest

from ea.models import Action, Side, TradeSignal
from ea.risk.engine import MarketContext, PortfolioContext, RiskConfig, RiskEngine, Status, position_open_risk
from ea.risk.exposure import exposure_legs
from fakes import ACCOUNT, SPECS, TICKS, FakeGateway

ATR = {"EURUSD": 0.0008, "GBPUSD": 0.0010, "XAUUSD": 3.0, "US30": 40.0}


def engine(**overrides) -> RiskEngine:
    return RiskEngine(replace(RiskConfig(), **overrides), FakeGateway().loss_per_lot)


def market(symbol: str, **kw) -> MarketContext:
    return MarketContext(kw.pop("spec", SPECS[symbol]), kw.pop("tick", TICKS[symbol]), kw.pop("atr", ATR[symbol]))


def buy_eurusd(**kw) -> TradeSignal:
    base = dict(symbol="EURUSD", action=Action.BUY, entry=1.10000, stop_loss=1.09800, take_profit=1.10400, confidence=7)
    base.update(kw)
    return TradeSignal(**base)


def open_risks(gw: FakeGateway):
    return [position_open_risk(p, gw.loss_per_lot, exposure_legs(p.symbol, SPECS[p.symbol].currency_base, SPECS[p.symbol].currency_profit)) for p in gw.positions()]


def portfolio(gw: FakeGateway | None = None, **kw) -> PortfolioContext:
    gw = gw or FakeGateway()
    return PortfolioContext(account=gw.account(), open_risks=open_risks(gw), **kw)


def test_approves_clean_trade_and_sizes_it():
    d = engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio())
    assert d.status is Status.APPROVED, d.rejections
    assert d.side is Side.BUY and d.entry == 1.10000
    assert d.volume == 0.5
    assert d.risk_pct == pytest.approx(1.0)
    assert d.reward_risk == pytest.approx(2.0)


def test_hold_is_not_a_trade():
    d = engine().evaluate(TradeSignal("EURUSD", Action.HOLD, confidence=5), market("EURUSD"), portfolio())
    assert d.status is Status.HOLD


def test_kill_switch_blocks_everything():
    d = engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio(kill_switch=True))
    assert d.has("KILL_SWITCH")


def test_daily_loss_limit():
    gw = FakeGateway()
    gw.set_equity(9_690.0)  # -3.1% from 10,000
    d = engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio(gw, day_start_equity=10_000.0))
    assert d.has("DAILY_LOSS")


@pytest.mark.parametrize(
    "signal",
    [
        buy_eurusd(stop_loss=1.10100),  # SL above entry for a BUY
        buy_eurusd(take_profit=1.09900),  # TP below entry for a BUY
        TradeSignal("EURUSD", Action.SELL, 1.09998, 1.09800, 1.10400, 7),  # BUY levels on a SELL
    ],
)
def test_rejects_wrong_side_levels(signal):
    assert engine().evaluate(signal, market("EURUSD"), portfolio()).has("GEOMETRY")


def test_reward_risk_below_minimum():
    d = engine().evaluate(buy_eurusd(take_profit=1.10250), market("EURUSD"), portfolio())
    assert d.has("REWARD_RISK")


def test_low_confidence():
    assert engine().evaluate(buy_eurusd(confidence=4), market("EURUSD"), portfolio()).has("CONFIDENCE")


def test_stale_or_hallucinated_entry():
    d = engine().evaluate(buy_eurusd(entry=1.10200), market("EURUSD"), portfolio())
    assert d.has("STALE_ENTRY")


def test_stop_band_in_atr():
    assert engine().evaluate(buy_eurusd(stop_loss=1.09990, take_profit=1.10100), market("EURUSD"), portfolio()).has(
        "STOP_TOO_TIGHT"
    )
    assert engine().evaluate(buy_eurusd(stop_loss=1.09000, take_profit=1.12000), market("EURUSD"), portfolio()).has(
        "STOP_TOO_WIDE"
    )


def test_wide_spread():
    wide = replace(TICKS["EURUSD"], bid=1.09950)  # 5 pip spread on a 20 pip stop = 25%
    assert engine().evaluate(buy_eurusd(), market("EURUSD", tick=wide), portfolio()).has("SPREAD")


def test_broker_stops_level():
    spec = replace(SPECS["EURUSD"], stops_level=300)  # 30 pips minimum
    assert engine().evaluate(buy_eurusd(), market("EURUSD", spec=spec), portfolio()).has("STOPS_LEVEL")


def test_position_without_stop_loss_blocks_new_risk():
    gw = FakeGateway()
    gw.add_position("XAUUSD", Side.BUY, 0.1, 2390.0, sl=None)
    assert engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio(gw)).has("NAKED_POSITION")


def test_portfolio_heat_limit():
    gw = FakeGateway()
    gw.add_position("XAUUSD", Side.BUY, 0.15, 2400.0, sl=2390.0)  # 1.5%
    gw.add_position("US30", Side.BUY, 0.1, 44000.0, sl=43900.0)  # 1000 ticks * $0.1 * 0.1 lot = $10 = 0.1%
    risks = open_risks(gw)
    heat = sum(r.risk_amount for r in risks) / 10_000 * 100
    assert heat == pytest.approx(1.6)  # 1.5% + 0.1%
    eng = engine(max_currency_exposure_pct=100.0)
    assert eng.evaluate(buy_eurusd(), market("EURUSD"), portfolio(gw)).approved  # 2.6% <= 3%

    gw.add_position("GBPUSD", Side.SELL, 0.25, 1.27, sl=1.272)  # +0.5% => 2.1% open
    d = engine(max_currency_exposure_pct=100.0, max_open_positions=10).evaluate(buy_eurusd(), market("EURUSD"), portfolio(gw))
    assert d.has("PORTFOLIO_HEAT")


def test_breakeven_position_frees_heat():
    gw = FakeGateway()
    gw.add_position("XAUUSD", Side.BUY, 0.2, 2400.0, sl=2390.0)  # 2%
    gw.add_position("US30", Side.SELL, 1.0, 44100.0, sl=44100.0)  # at breakeven -> 0%
    d = engine(max_currency_exposure_pct=100.0).evaluate(buy_eurusd(), market("EURUSD"), portfolio(gw))
    assert d.approved, d.rejections
    assert d.metrics["heat_before_pct"] == pytest.approx(2.0)


def test_net_usd_exposure_example_from_proposal():
    """Long EURUSD 1% + Long XAUUSD 1% = short USD 2%: a Long GBPUSD must be blocked."""
    gw = FakeGateway()
    gw.add_position("EURUSD", Side.BUY, 0.5, 1.1000, sl=1.0980)
    gw.add_position("XAUUSD", Side.BUY, 0.1, 2400.0, sl=2390.0)
    long_gbp = TradeSignal("GBPUSD", Action.BUY, 1.27000, 1.26800, 1.27400, 7)
    d = engine().evaluate(long_gbp, market("GBPUSD"), portfolio(gw))
    assert d.has("CURRENCY_EXPOSURE")
    assert d.metrics["exposure_after_pct"]["USD"] == pytest.approx(-3.0)

    # Selling GBPUSD is long USD, which reduces the concentration, so it is fine.
    short_gbp = TradeSignal("GBPUSD", Action.SELL, 1.26998, 1.27200, 1.26600, 7)
    d = engine().evaluate(short_gbp, market("GBPUSD"), portfolio(gw))
    assert d.approved, d.rejections


def test_correlated_positions_are_capped():
    gw = FakeGateway()
    gw.add_position("GBPUSD", Side.BUY, 0.5, 1.2700, sl=1.2680)  # 1%
    corr = {("GBPUSD", "EURUSD"): 0.9, ("EURUSD", "GBPUSD"): 0.9}
    eng = engine(max_currency_exposure_pct=100.0, max_correlated_risk_pct=1.5)
    d = eng.evaluate(buy_eurusd(), market("EURUSD"), portfolio(gw, correlations=corr))
    assert d.has("CORRELATION")
    # opposite direction on a positively correlated pair is a hedge, not concentration
    sell = TradeSignal("EURUSD", Action.SELL, 1.09998, 1.10200, 1.09600, 7)
    assert eng.evaluate(sell, market("EURUSD"), portfolio(gw, correlations=corr)).approved


def test_max_positions_and_duplicates():
    gw = FakeGateway()
    gw.add_position("EURUSD", Side.BUY, 0.01, 1.1, sl=1.099)
    assert engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio(gw)).has("DUPLICATE_SYMBOL")
    assert engine(max_open_positions=1).evaluate(buy_eurusd(), market("EURUSD"), portfolio(gw)).has("MAX_POSITIONS")


def test_uses_min_of_balance_and_equity_for_risk():
    acct = replace(ACCOUNT, equity=8_000.0)
    d = engine().evaluate(buy_eurusd(), market("EURUSD"), PortfolioContext(account=acct))
    assert d.volume == 0.4  # 1% of 8,000 = 80 / 200 per lot


# ---------------------------------------------------------------- news (economic calendar)
from datetime import datetime, timedelta, timezone  # noqa: E402

from ea.news.models import Blackout  # noqa: E402

T_NEWS = datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc)
USD_BLACKOUT = {"USD": Blackout("USD", T_NEWS + timedelta(minutes=30), "Nonfarm Payrolls", T_NEWS)}


def test_news_blackout_rejects_symbols_with_affected_leg():
    d = engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio(news_blackouts=USD_BLACKOUT))
    assert d.has("NEWS_BLACKOUT")
    assert "USD Nonfarm Payrolls 13:30 UTC · new trades allowed after 14:00 UTC" in d.rejections[0].message
    gold = TradeSignal("XAUUSD", Action.BUY, 2400.0, 2390.0, 2420.0, 7)
    assert engine().evaluate(gold, market("XAUUSD"), portfolio(news_blackouts=USD_BLACKOUT)).has("NEWS_BLACKOUT")


def test_us30_blocked_through_exposure_override():
    sig = TradeSignal("US30", Action.BUY, 44002.0, 43900.0, 44300.0, 7)
    plain = engine().evaluate(sig, market("US30"), portfolio(news_blackouts=USD_BLACKOUT))
    assert not plain.has("NEWS_BLACKOUT")  # base == quote == USD -> asset leg "US30" only
    eng = engine(exposure_overrides={"US30": [["US30", 1], ["USD", -1]]})
    assert eng.evaluate(sig, market("US30"), portfolio(news_blackouts=USD_BLACKOUT)).has("NEWS_BLACKOUT")


def test_jpy_blackout_does_not_block_eurusd():
    jpy = {"JPY": Blackout("JPY", T_NEWS, "BoJ Policy Rate", None)}
    assert engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio(news_blackouts=jpy)).approved


def test_untimed_blackout_message():
    eur = {"EUR": Blackout("EUR", T_NEWS, "ECB Summit", None)}
    d = engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio(news_blackouts=eur))
    assert "EUR ECB Summit (time unknown) · new trades allowed after 13:30 UTC" in d.rejections[0].message


def test_calendar_unavailable_rejects_new_trades_but_hold_is_still_hold():
    d = engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio(calendar_unavailable=True))
    assert d.has("CALENDAR_UNAVAILABLE")
    assert d.rejections[0].message == "economic calendar unavailable; new trades blocked"
    hold = TradeSignal("EURUSD", Action.HOLD, confidence=3)
    assert engine().evaluate(hold, market("EURUSD"), portfolio(calendar_unavailable=True)).status is Status.HOLD


# ---------------------------------------------------------------- exposure legs inferred from the symbol name
@pytest.mark.parametrize("symbol, base, profit, legs", [
    ("XAUUSD", "USD", "USD", (("XAU", 1), ("USD", -1))),      # broker reports base=USD for gold
    ("BTCUSD", "USD", "USD", (("BTC", 1), ("USD", -1))),
    ("XAUUSDm", "USD", "USD", (("XAU", 1), ("USD", -1))),     # broker suffix
    ("XAGUSD.r", "USD", "USD", (("XAG", 1), ("USD", -1))),
    ("ETHUSD", "ETH", "USD", (("ETH", 1), ("USD", -1))),      # broker data already right: unchanged
    ("XAUUSD", "XAU", "USD", (("XAU", 1), ("USD", -1))),
    ("US30", "USD", "USD", (("US30", 1),)),                    # index: no guess
    ("EURUSD", "EUR", "USD", (("EUR", 1), ("USD", -1))),
])
def test_exposure_legs_infers_metal_and_crypto_quote(symbol, base, profit, legs):
    assert exposure_legs(symbol, base, profit) == legs


def test_exposure_override_still_wins_over_inference():
    assert exposure_legs("XAUUSD", "USD", "USD", {"XAUUSD": [["GOLD", 1]]}) == (("GOLD", 1),)
