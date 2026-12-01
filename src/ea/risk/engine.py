"""Deterministic risk guardrails.

The LLM proposes direction, entry, SL, TP and confidence. This engine alone
decides whether the trade is allowed and how large it is. It is pure: it does no
I/O and gets everything through its arguments, so it is fully unit-testable.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from ea.models import AccountInfo, OpenRisk, Position, Side, SymbolSpec, Tick, TradeSignal
from ea.news.models import Blackout
from ea.risk.exposure import exposure_legs, net_exposure
from ea.risk.sizing import round_to_tick, size_position

LossFn = Callable[[str, Side, float, float], float]
_EPS = 1e-9


@dataclass(frozen=True)
class RiskConfig:
    risk_per_trade_pct: float = 1.0
    max_portfolio_heat_pct: float = 3.0
    max_currency_exposure_pct: float = 2.0
    max_daily_loss_pct: float = 3.0
    min_reward_risk: float = 1.5
    min_confidence: int = 6
    max_open_positions: int = 3
    one_position_per_symbol: bool = True
    # spread must be at most this fraction of the stop distance
    max_spread_to_stop_ratio: float = 0.2
    # |LLM entry - live price| must be within this many ATRs (stale/hallucinated levels)
    max_entry_deviation_atr: float = 0.5
    # stop distance band in ATRs of the analysis timeframe
    min_stop_atr: float = 0.5
    max_stop_atr: float = 6.0
    correlation_threshold: float = 0.8
    max_correlated_risk_pct: float = 2.0
    commission_per_lot: float = 0.0
    exposure_overrides: Mapping[str, Sequence[Sequence[str | int]]] = field(default_factory=dict)


class Status(str, Enum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    HOLD = "HOLD"


@dataclass(frozen=True)
class Rejection:
    code: str
    message: str


@dataclass(frozen=True)
class Decision:
    status: Status
    symbol: str
    side: Side | None = None
    volume: float = 0.0
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    risk_amount: float = 0.0
    risk_pct: float = 0.0
    reward_risk: float | None = None
    rejections: tuple[Rejection, ...] = ()
    metrics: Mapping[str, Any] = field(default_factory=dict)

    @property
    def approved(self) -> bool:
        return self.status is Status.APPROVED

    def has(self, code: str) -> bool:
        return any(r.code == code for r in self.rejections)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        d["side"] = self.side.value if self.side else None
        d["metrics"] = dict(self.metrics)
        d["risk_amount"] = round(self.risk_amount, 2)
        d["risk_pct"] = round(self.risk_pct, 4)
        d["reward_risk"] = None if self.reward_risk is None else round(self.reward_risk, 3)
        return d


@dataclass(frozen=True)
class MarketContext:
    spec: SymbolSpec
    tick: Tick
    atr: float | None = None  # ATR of the analysis timeframe, in price units


@dataclass(frozen=True)
class PortfolioContext:
    account: AccountInfo
    open_risks: Sequence[OpenRisk] = ()
    day_start_equity: float | None = None
    kill_switch: bool = False
    # pairwise return correlation, keyed (a, b) in either order
    correlations: Mapping[tuple[str, str], float] = field(default_factory=dict)
    # active news blackouts keyed by currency / leg name (computed by the calendar service)
    news_blackouts: Mapping[str, Blackout] = field(default_factory=dict)
    calendar_unavailable: bool = False


def position_open_risk(position: Position, loss_fn: LossFn, legs: tuple[tuple[str, int], ...] = ()) -> OpenRisk:
    """Money lost if this position's SL is hit, measured from its open price."""
    if position.sl is None:
        risk: float | None = None
    elif (position.side is Side.BUY and position.sl >= position.price_open) or (
        position.side is Side.SELL and position.sl <= position.price_open
    ):
        risk = 0.0  # SL at or beyond breakeven
    else:
        risk = position.volume * loss_fn(position.symbol, position.side, position.price_open, position.sl)
    return OpenRisk(position.ticket, position.symbol, position.side, risk, legs)


class RiskEngine:
    def __init__(self, config: RiskConfig, loss_fn: LossFn):
        self.config = config
        self._loss_fn = loss_fn

    def evaluate(self, signal: TradeSignal, market: MarketContext, portfolio: PortfolioContext) -> Decision:
        cfg = self.config
        spec, tick = market.spec, market.tick
        account = portfolio.account

        def reject(*rejections: Rejection, **extra: Any) -> Decision:
            return Decision(Status.REJECTED, signal.symbol, rejections=tuple(rejections), **extra)

        # ---- 1. account-level circuit breakers (checked even for HOLD) ----
        if portfolio.kill_switch:
            return reject(Rejection("KILL_SWITCH", "kill switch is engaged"))

        base = min(account.balance, account.equity)
        if base <= 0:
            return reject(Rejection("ACCOUNT", f"non-positive balance/equity: {base}"))

        if portfolio.day_start_equity and portfolio.day_start_equity > 0:
            dd_pct = (portfolio.day_start_equity - account.equity) / portfolio.day_start_equity * 100
            if dd_pct >= cfg.max_daily_loss_pct - _EPS:
                return reject(
                    Rejection(
                        "DAILY_LOSS",
                        f"daily drawdown {dd_pct:.2f}% reached limit {cfg.max_daily_loss_pct}%",
                    )
                )

        side = signal.action.to_side()
        if side is None:
            return Decision(Status.HOLD, signal.symbol)

        # ---- news: no new risk around high-impact releases ----
        if portfolio.calendar_unavailable:
            return reject(Rejection("CALENDAR_UNAVAILABLE", "economic calendar unavailable; new trades blocked"))
        legs = exposure_legs(spec.name, spec.currency_base, spec.currency_profit, cfg.exposure_overrides)
        for leg, _ in legs:
            b = portfolio.news_blackouts.get(leg)
            if b is not None:
                when = f"{b.event_time_utc:%H:%M} UTC" if b.event_time_utc else "(time unknown)"
                return reject(
                    Rejection(
                        "NEWS_BLACKOUT",
                        f"{b.currency} {b.event_title} {when} · new trades allowed after {b.until_utc:%H:%M} UTC",
                    )
                )

        naked = [r.ticket for r in portfolio.open_risks if r.risk_amount is None]
        if naked:
            return reject(Rejection("NAKED_POSITION", f"open positions without stop loss: {naked}"))

        if signal.symbol != spec.name or signal.symbol != tick.symbol:
            return reject(Rejection("SYMBOL", "signal/spec/tick symbol mismatch"))
        if not spec.trade_allowed:
            return reject(Rejection("SYMBOL", f"trading disabled for {spec.name}"))
        if signal.stop_loss is None or signal.take_profit is None:
            return reject(Rejection("LEVELS", "stop loss and take profit are required"))

        # ---- 2. signal geometry, using the LIVE fill price ----
        entry = tick.ask if side is Side.BUY else tick.bid
        sl = round_to_tick(signal.stop_loss, spec)
        tp = round_to_tick(signal.take_profit, spec)
        if side is Side.BUY and not (sl < entry < tp):
            return reject(Rejection("GEOMETRY", f"BUY needs SL < entry < TP (sl={sl}, entry={entry}, tp={tp})"))
        if side is Side.SELL and not (tp < entry < sl):
            return reject(Rejection("GEOMETRY", f"SELL needs TP < entry < SL (tp={tp}, entry={entry}, sl={sl})"))

        stop_dist = abs(entry - sl)
        reward_dist = abs(tp - entry)
        rr = reward_dist / stop_dist
        metrics: dict[str, Any] = {"entry": entry, "stop_distance": stop_dist, "reward_risk": round(rr, 3)}
        problems: list[Rejection] = []

        # ---- 3. signal quality checks (all collected) ----
        if signal.confidence < cfg.min_confidence:
            problems.append(Rejection("CONFIDENCE", f"confidence {signal.confidence} < {cfg.min_confidence}"))

        if rr < cfg.min_reward_risk - _EPS:
            problems.append(Rejection("REWARD_RISK", f"R:R {rr:.2f} < {cfg.min_reward_risk}"))

        # broker minimum stop distance (MT5: BUY measured from Bid, SELL from Ask)
        min_dist = spec.stops_level * spec.point
        if min_dist > 0:
            if side is Side.BUY:
                sl_gap, tp_gap = tick.bid - sl, tp - tick.bid
            else:
                sl_gap, tp_gap = sl - tick.ask, tick.ask - tp
            if sl_gap < min_dist - _EPS or tp_gap < min_dist - _EPS:
                problems.append(Rejection("STOPS_LEVEL", f"SL/TP closer than broker stops level ({spec.stops_level} points)"))

        spread_ratio = tick.spread / stop_dist
        metrics["spread_to_stop"] = round(spread_ratio, 3)
        if spread_ratio > cfg.max_spread_to_stop_ratio + _EPS:
            problems.append(
                Rejection("SPREAD", f"spread is {spread_ratio:.0%} of stop distance (max {cfg.max_spread_to_stop_ratio:.0%})")
            )

        if market.atr and market.atr > 0:
            atr = market.atr
            stop_atr = stop_dist / atr
            metrics["stop_atr"] = round(stop_atr, 2)
            if signal.entry is not None:
                dev_atr = abs(signal.entry - entry) / atr
                metrics["entry_deviation_atr"] = round(dev_atr, 2)
                if dev_atr > cfg.max_entry_deviation_atr + _EPS:
                    problems.append(
                        Rejection("STALE_ENTRY", f"proposed entry is {dev_atr:.2f} ATR from live price")
                    )
            if stop_atr < cfg.min_stop_atr - _EPS:
                problems.append(Rejection("STOP_TOO_TIGHT", f"stop is {stop_atr:.2f} ATR (min {cfg.min_stop_atr})"))
            if stop_atr > cfg.max_stop_atr + _EPS:
                problems.append(Rejection("STOP_TOO_WIDE", f"stop is {stop_atr:.2f} ATR (max {cfg.max_stop_atr})"))

        if len(portfolio.open_risks) >= cfg.max_open_positions:
            problems.append(Rejection("MAX_POSITIONS", f"{len(portfolio.open_risks)} positions already open"))
        if cfg.one_position_per_symbol and any(r.symbol == spec.name for r in portfolio.open_risks):
            problems.append(Rejection("DUPLICATE_SYMBOL", f"a position on {spec.name} is already open"))

        if problems:
            return reject(*problems, side=side, entry=entry, stop_loss=sl, take_profit=tp, reward_risk=rr, metrics=metrics)

        # ---- 4. position sizing (Python, never the LLM) ----
        budget = base * cfg.risk_per_trade_pct / 100
        sized = size_position(
            risk_budget=budget,
            loss_per_lot=self._loss_fn(spec.name, side, entry, sl),
            spec=spec,
            commission_per_lot=cfg.commission_per_lot,
        )
        if not sized.ok:
            return reject(Rejection("SIZING", sized.error or "sizing failed"), side=side, entry=entry,
                          stop_loss=sl, take_profit=tp, reward_risk=rr, metrics=metrics)
        new_risk_pct = sized.risk_amount / base * 100
        metrics.update(raw_volume=round(sized.raw_volume, 4), loss_per_lot=round(sized.loss_per_lot, 2))

        # ---- 5. portfolio checks ----
        open_pct = {r.ticket: (r.risk_amount or 0.0) / base * 100 for r in portfolio.open_risks}
        heat_now = sum(open_pct.values())
        heat_after = heat_now + new_risk_pct
        metrics.update(heat_before_pct=round(heat_now, 3), heat_after_pct=round(heat_after, 3))
        if heat_after > cfg.max_portfolio_heat_pct + _EPS:
            problems.append(
                Rejection("PORTFOLIO_HEAT", f"heat would be {heat_after:.2f}% (max {cfg.max_portfolio_heat_pct}%)")
            )

        new_legs = legs
        before = net_exposure((r.legs, r.side, open_pct[r.ticket]) for r in portfolio.open_risks)
        after = net_exposure(
            [(r.legs, r.side, open_pct[r.ticket]) for r in portfolio.open_risks] + [(new_legs, side, new_risk_pct)]
        )
        metrics["exposure_after_pct"] = {k: round(v, 3) for k, v in after.items() if abs(v) > _EPS}
        for name, _ in new_legs:
            old, new = before.get(name, 0.0), after.get(name, 0.0)
            if abs(new) > cfg.max_currency_exposure_pct + _EPS and abs(new) > abs(old) + _EPS:
                problems.append(
                    Rejection("CURRENCY_EXPOSURE", f"net {name} exposure would be {new:+.2f}% (max ±{cfg.max_currency_exposure_pct}%)")
                )

        correlated_pct = new_risk_pct
        linked: list[str] = []
        for r in portfolio.open_risks:
            rho = 1.0 if r.symbol == spec.name else portfolio.correlations.get((r.symbol, spec.name))
            if rho is None:
                continue
            if rho * r.side.sign * side.sign >= cfg.correlation_threshold - _EPS:
                correlated_pct += open_pct[r.ticket]
                linked.append(f"{r.symbol}({rho:+.2f})")
        metrics["correlated_risk_pct"] = round(correlated_pct, 3)
        if linked and correlated_pct > cfg.max_correlated_risk_pct + _EPS:
            problems.append(
                Rejection("CORRELATION", f"correlated risk would be {correlated_pct:.2f}% with {', '.join(linked)} (max {cfg.max_correlated_risk_pct}%)")
            )

        status = Status.REJECTED if problems else Status.APPROVED
        return Decision(
            status=status,
            symbol=spec.name,
            side=side,
            volume=sized.volume if not problems else 0.0,
            entry=entry,
            stop_loss=sl,
            take_profit=tp,
            risk_amount=sized.risk_amount if not problems else 0.0,
            risk_pct=new_risk_pct if not problems else 0.0,
            reward_risk=rr,
            rejections=tuple(problems),
            metrics=metrics,
        )
