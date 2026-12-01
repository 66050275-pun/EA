"""Application service: wires gateway + risk engine + journal.

Used by the MCP server now and by the hourly background worker later, so both
paths go through exactly the same guardrails.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ea.config import TradingConfig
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


class TradingService:
    def __init__(
        self,
        gateway: BrokerGateway,
        risk: RiskConfig,
        trading: TradingConfig,
        journal: Journal,
    ):
        self.gw = gateway
        self.risk = risk
        self.trading = trading
        self.journal = journal
        self.engine = RiskEngine(risk, gateway.loss_per_lot)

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
        self.journal.write_snapshot(payload)
        return payload

    # ------------------------------------------------------------ market data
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

