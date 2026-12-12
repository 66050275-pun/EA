"""Application service: wires gateway + risk engine + journal.

Used by the MCP server now and by the hourly background worker later, so both
paths go through exactly the same guardrails.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from typing import Any

from ea.config import NewsConfig, TradingConfig
from ea.gateway.base import BrokerGateway
from ea.llm.condense import atr, condense
from ea.models import OpenRisk, OrderRequest, SymbolSpec, TradeSignal
from ea.risk.correlation import correlation_matrix
from ea.risk.engine import (
    Decision,
    MarketContext,
    PortfolioContext,
    Rejection,
    RiskConfig,
    RiskEngine,
    Status,
    position_open_risk,
)
from ea.risk.exposure import exposure_legs, net_exposure
from ea.journal import Journal
from ea.news.calendar import CalendarService
from ea.news.guard import GuardAction, NewsGuard
from ea.news.models import Blackout, CalendarSnapshot


_TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _blackout_dict(b: Blackout) -> dict[str, Any]:
    return {
        "currency": b.currency,
        "until_utc": b.until_utc.isoformat(),
        "event_title": b.event_title,
        "event_time_utc": b.event_time_utc.isoformat() if b.event_time_utc else None,
    }


class TradingService:
    def __init__(
        self,
        gateway: BrokerGateway,
        risk: RiskConfig,
        trading: TradingConfig,
        journal: Journal,
        calendar: CalendarService | None = None,
        news: NewsConfig | None = None,
        clock: Callable[[], datetime] = _utcnow,
        display_tz: str = "Asia/Bangkok",
    ):
        self.gw = gateway
        self.risk = risk
        self.trading = trading
        self.journal = journal
        self.engine = RiskEngine(risk, gateway.loss_per_lot)
        self.calendar = calendar
        self.news = news or (calendar.cfg if calendar else NewsConfig(enabled=False))
        self.clock = clock
        self.display_tz = display_tz

    # ------------------------------------------------------------ economic calendar
    def calendar_snapshot(self) -> CalendarSnapshot:
        if self.calendar is None:
            return CalendarSnapshot((), None, "disabled", None)
        return self.calendar.snapshot(self.clock())

    def symbol_legs(self, symbol: str) -> tuple[tuple[str, int], ...]:
        return self._legs(self.gw.symbol_spec(symbol))

    def _safe_legs(self, symbol: str) -> tuple[tuple[str, int], ...] | None:
        """Legs, or None when the broker can't resolve the symbol (it must not break everything else)."""
        try:
            return self.symbol_legs(symbol)
        except Exception:
            return None

    def watchlist_currencies(self) -> set[str]:
        return {leg for s in self.trading.watchlist for leg, _ in (self._safe_legs(s) or ())}

    def active_blackouts(self, watchlist_only: bool = False) -> dict[str, Blackout]:
        """Blackouts per currency. The engine gets all of them (it checks the signal's own legs);
        displays pass watchlist_only=True."""
        if self.calendar is None:
            return {}
        snap = self.calendar_snapshot()
        currencies = self.watchlist_currencies() if watchlist_only else {e.currency for e in snap.events}
        return self.calendar.blackouts(snap, self.clock(), currencies)

    def _calendar_blocked(self) -> bool:
        return self.calendar is not None and self.calendar.trading_blocked(self.calendar_snapshot())

    def tradeable_symbols(self) -> list[str]:
        """Watchlist symbols the AI may trade right now (lets the worker skip LLM calls)."""
        if self._calendar_blocked():
            return []
        blocked = set(self.active_blackouts())
        out = []
        for s in self.trading.watchlist:
            legs = self._safe_legs(s)
            if legs is not None and not {leg for leg, _ in legs} & blocked:
                out.append(s)
        return out

    def run_news_guard(self) -> list[GuardAction]:
        """Handle open EA positions shortly before high-impact news (called by the monitor loop)."""
        if self.calendar is None:
            return []
        now = self.clock()
        due = self.calendar.due_for_guard(self.calendar_snapshot(), now)
        if not due:
            return []
        guard = NewsGuard(
            self.gw,
            self.journal,
            self.news,
            magic=getattr(self.gw, "magic", None),
            dry_run=self.trading.dry_run,
            legs_fn=self.symbol_legs,
        )
        return guard.run(due, now)

    def _calendar_events_window(self, snap: CalendarSnapshot) -> list[dict[str, Any]]:
        now = self.clock()
        wanted = self.watchlist_currencies()
        lo, hi = now - timedelta(hours=12), now + timedelta(hours=48)
        return [
            {**e.to_dict(), "blackout": self.calendar.is_blocking(e, now)}
            for e in sorted(snap.events, key=lambda e: e.time_utc)
            if e.currency in wanted and lo <= e.time_utc <= hi
        ]

    def calendar_report(self) -> dict[str, Any]:
        """What `ea-cli calendar` prints: source health, blackouts, next 24h, symbol legs."""
        snap = self.calendar_snapshot()
        now = self.clock()
        wanted = self.watchlist_currencies()
        return {
            "status": snap.status,
            "source": snap.source_used,
            "generated_utc": snap.generated_utc.isoformat() if snap.generated_utc else None,
            "detail": snap.detail,
            "blackouts_now": [_blackout_dict(b) for b in self.active_blackouts(watchlist_only=True).values()],
            "next_24h": [
                e.to_dict()
                for e in sorted(snap.events, key=lambda e: e.time_utc)
                if e.currency in wanted and now <= e.time_utc <= now + timedelta(hours=24)
            ],
            "legs": {
                s: [list(leg) for leg in legs] if (legs := self._safe_legs(s)) is not None else "unavailable"
                for s in self.trading.watchlist
            },
        }

    # ------------------------------------------------------------ portfolio
    def _legs(self, spec: SymbolSpec) -> tuple[tuple[str, int], ...]:
        return exposure_legs(spec.name, spec.currency_base, spec.currency_profit, self.risk.exposure_overrides)

    def open_risks(self) -> list[OpenRisk]:
        specs: dict[str, SymbolSpec] = {}
        risks = []
        for pos in self.gw.positions():
            spec = specs.get(pos.symbol) or specs.setdefault(pos.symbol, self.gw.symbol_spec(pos.symbol))
            risks.append(position_open_risk(pos, self.gw.loss_per_lot, self._legs(spec)))
        return risks

    def _correlations(self, symbols: Iterable[str]) -> dict[tuple[str, str], float]:
        unique = sorted(set(symbols))
        if len(unique) < 2:
            return {}
        bars = {
            s: self.gw.candles(s, self.trading.correlation_timeframe, self.trading.correlation_bars) for s in unique
        }
        return correlation_matrix(bars)

    def portfolio_risk(self) -> dict[str, Any]:
        account = self.gw.account()
        base = min(account.balance, account.equity)
        risks = self.open_risks()
        pct = {r.ticket: (r.risk_amount or 0.0) / base * 100 if base > 0 else 0.0 for r in risks}
        exposure = net_exposure((r.legs, r.side, pct[r.ticket]) for r in risks)
        return {
            "risk_base": base,
            "heat_pct": round(sum(pct.values()), 3),
            "max_heat_pct": self.risk.max_portfolio_heat_pct,
            "exposure_pct": {k: round(v, 3) for k, v in exposure.items() if abs(v) > 1e-9},
            "max_exposure_pct": self.risk.max_currency_exposure_pct,
            "positions": [
                {
                    "ticket": r.ticket,
                    "symbol": r.symbol,
                    "side": r.side.value,
                    "risk_amount": r.risk_amount,
                    "risk_pct": None if r.risk_amount is None else round(pct[r.ticket], 3),
                }
                for r in risks
            ],
        }

    def account_status(self) -> dict[str, Any]:
        account = self.gw.account()
        day_start = self.journal.day_start_equity(account.equity)
        return {
            "login": account.login,
            "is_demo": account.is_demo,
            "currency": account.currency,
            "balance": account.balance,
            "equity": account.equity,
            "margin_free": account.margin_free,
            "day_start_equity": day_start,
            "day_pnl_pct": round((account.equity - day_start) / day_start * 100, 3) if day_start else None,
            "kill_switch": self.journal.kill_switch(),
            "dry_run": self.trading.dry_run,
        }

    def portfolio_summary(self) -> str:
        r = self.portfolio_risk()
        lines = [
            f"heat {r['heat_pct']}% / max {r['max_heat_pct']}%; "
            f"net exposure {r['exposure_pct'] or 'none'} (max ±{r['max_exposure_pct']}%)",
            f"risk per trade {self.risk.risk_per_trade_pct}%, min R:R {self.risk.min_reward_risk}",
        ]
        for p in r["positions"]:
            lines.append(f"- #{p['ticket']} {p['side']} {p['symbol']} risk {p['risk_pct']}%")
        return "\n".join(lines)

    def positions_detail(self) -> list[dict[str, Any]]:
        risk = {r["ticket"]: r for r in self.portfolio_risk()["positions"]}
        return [
            {
                "ticket": p.ticket,
                "symbol": p.symbol,
                "side": p.side.value,
                "volume": p.volume,
                "price_open": p.price_open,
                "sl": p.sl,
                "tp": p.tp,
                "profit": p.profit,
                "risk_pct": risk.get(p.ticket, {}).get("risk_pct"),
                "own": getattr(self.gw, "magic", None) == p.magic,
            }
            for p in self.gw.positions()
        ]

    def publish_status(self) -> dict[str, Any]:
        """Write one status snapshot for the dashboard (heartbeat + equity curve point)."""
        payload = {
            "account": self.account_status(),
            "portfolio": self.portfolio_risk(),
            "positions": self.positions_detail(),
            "limits": {
                "max_heat_pct": self.risk.max_portfolio_heat_pct,
                "max_exposure_pct": self.risk.max_currency_exposure_pct,
                "max_daily_loss_pct": self.risk.max_daily_loss_pct,
                "max_open_positions": self.risk.max_open_positions,
            },
            "watchlist": list(self.trading.watchlist),
        }
        snap = self.calendar_snapshot()
        payload["calendar"] = {
            "status": snap.status,
            "source": snap.source_used,
            "detail": snap.detail,
            "blackouts": [_blackout_dict(b) for b in self.active_blackouts(watchlist_only=True).values()],
        }
        if self.calendar is not None:
            self.journal.set_json(
                "calendar_latest",
                {
                    "generated_utc": snap.generated_utc.isoformat() if snap.generated_utc else None,
                    "status": snap.status,
                    "source": snap.source_used,
                    "events": self._calendar_events_window(snap),
                },
            )
        self.journal.write_snapshot(payload)
        return payload

    # ------------------------------------------------------------ market data
    def chart_is_fresh(self, symbol: str, extra_minutes: float = 10) -> bool:
        """Does the terminal's bar history reach the live tick? (both are broker server time)

        MT5 serves whatever history it has cached; until a chart is opened it can be months old."""
        bars = self.gw.candles(symbol, self.trading.timeframe, 1)
        if not bars:
            return False
        lag = (self.gw.tick(symbol).time - bars[-1].time).total_seconds() / 60
        return lag <= 2 * _TF_MINUTES.get(self.trading.timeframe, 5) + extra_minutes

    def _stale_warning(self, symbol: str, bars: list, tick: Any) -> str:
        if self.chart_is_fresh(symbol):
            return ""
        last = f"{bars[-1].time:%Y-%m-%d %H:%M}" if bars else "none"
        return (f"\nwarning: chart history is stale (last bar {last}, live tick {tick.time:%Y-%m-%d %H:%M}): "
                f"open an M5 chart for {symbol} in MT5")

    def market_snapshot(self, symbols: Iterable[str] | None = None) -> str:
        out = []
        for symbol in symbols or self.trading.watchlist:
            spec = self.gw.symbol_spec(symbol)
            tick = self.gw.tick(symbol)
            bars = self.gw.candles(symbol, self.trading.timeframe, self.trading.snapshot_bars)
            out.append(
                condense(
                    symbol,
                    bars,
                    spec.digits,
                    timeframe=self.trading.timeframe,
                    raw_bars=self.trading.raw_bars,
                    spread=tick.spread,
                )
                + f"\nlive bid {tick.bid} ask {tick.ask}"
                + self._stale_warning(symbol, bars, tick)
            )
        if self.calendar is not None:
            out.append(
                self.calendar.context_text(
                    self.calendar_snapshot(), self.clock(), self.watchlist_currencies(), self.display_tz
                )
            )
        return "\n\n".join(out)

    # ------------------------------------------------------------ actions
    def evaluate(self, signal: TradeSignal) -> Decision:
        if signal.symbol not in self.trading.watchlist:
            return Decision(
                Status.REJECTED, signal.symbol, rejections=(Rejection("WATCHLIST", f"{signal.symbol} not in watchlist"),)
            )
        account = self.gw.account()
        spec = self.gw.symbol_spec(signal.symbol)
        tick = self.gw.tick(signal.symbol)
        bars = self.gw.candles(signal.symbol, self.trading.timeframe, self.trading.snapshot_bars)
        risks = self.open_risks()
        portfolio = PortfolioContext(
            account=account,
            open_risks=risks,
            day_start_equity=self.journal.day_start_equity(account.equity),
            kill_switch=self.journal.kill_switch() is not None,
            correlations=self._correlations([signal.symbol, *(r.symbol for r in risks)]),
            news_blackouts=self.active_blackouts(),
            calendar_unavailable=self._calendar_blocked(),
        )
        return self.engine.evaluate(signal, MarketContext(spec, tick, atr(bars)), portfolio)

    def submit_signal(self, signal: TradeSignal) -> dict[str, Any]:
        decision = self.evaluate(signal)
        if decision.has("DAILY_LOSS"):
            self.journal.engage_kill_switch("daily loss limit reached")

        order = None
        if decision.approved and not self.trading.dry_run:
            assert decision.side is not None and decision.stop_loss and decision.take_profit
            order = self.gw.place_market_order(
                OrderRequest(
                    symbol=decision.symbol,
                    side=decision.side,
                    volume=decision.volume,
                    sl=decision.stop_loss,
                    tp=decision.take_profit,
                    comment=f"ea c{signal.confidence}",
                )
            ).to_dict()

        decision_dict = decision.to_dict()
        self.journal.log_decision(signal.to_dict(), decision_dict, order)
        if order is not None:
            self._publish_quietly()
        return {"dry_run": self.trading.dry_run, "decision": decision_dict, "order": order}

    def _publish_quietly(self) -> None:
        try:
            self.publish_status()
        except Exception:  # the dashboard feed must never break trading
            pass

    def close_position(self, ticket: int) -> dict[str, Any]:
        if self.trading.dry_run:
            return {"ok": False, "message": "dry_run is on: no orders are sent"}
        result = self.gw.close_position(ticket).to_dict()
        self.journal.log_decision({"action": "CLOSE", "ticket": ticket}, {"status": "CLOSE", "symbol": ""}, result)
        return result

    def engage_kill_switch(self, reason: str) -> dict[str, Any] | None:
        self.journal.engage_kill_switch(reason)
        return self.journal.kill_switch()

    def release_kill_switch(self) -> None:
        self.journal.release_kill_switch()

