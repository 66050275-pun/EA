"""Hourly AI worker: ask Claude for signals on every tradeable symbol, once an hour.

Design (docs/superpowers/specs/2026-12-02-ai-worker-design.md):
* Skip before calling the model whenever no new trade could be approved (no cost).
* The AI only proposes; every signal goes through TradingService.submit_signal
  (risk engine, sizing, dry-run), exactly like the MCP path.
* Failures never place trades: they are recorded and the next hour tries again.
* MT5 is used only on the calling (main) thread; `tick()` runs the model call in
  one background thread and applies the result on a later main-thread tick.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from ea.config import AIConfig
from ea.llm.client import LLMClient, LLMResult
from ea.llm.prompts import SYSTEM_PROMPT, build_user_prompt
from ea.llm.schema import parse_signals
from ea.models import Tick
from ea.risk.engine import RiskConfig

_EPS = 1e-9
_REPLY_KEEP = 2000  # chars of an unparseable reply kept for diagnosis


def _reason(exc: BaseException) -> str:
    """Class name plus HTTP status: never the message, which may echo request details."""
    status = getattr(exc, "status_code", None)
    return f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")


class MarketWatch:
    """Is a market open? MT5 tick times are broker server time, so instead of tick
    age we watch for price changes on the wall clock: open = changed recently."""

    def __init__(self) -> None:
        self._last_seen: dict[str, tuple[float, float, datetime]] = {}
        self._last_change: dict[str, datetime] = {}
        self.first_seen: datetime | None = None

    def warming_up(self, now: datetime, stale_minutes: int) -> bool:
        """Right after a (re)start nothing has been seen moving yet; that is not "closed"."""
        if self._last_change:
            return False
        return self.first_seen is None or now - self.first_seen <= timedelta(minutes=stale_minutes)

    def observe(self, symbol: str, tick: Tick, now: datetime) -> None:
        if self.first_seen is None:
            self.first_seen = now
        key = (tick.bid, tick.ask, tick.time)
        previous = self._last_seen.get(symbol)
        if previous is not None and previous != key:
            self._last_change[symbol] = now
        self._last_seen[symbol] = key

    def is_open(self, symbol: str, now: datetime, stale_minutes: int) -> bool:
        changed = self._last_change.get(symbol)
        return changed is not None and now - changed <= timedelta(minutes=stale_minutes)


@dataclass(frozen=True)
class CycleResult:
    status: str  # OK | SKIPPED | FAILED | DISABLED | NO_KEY
    reason: str
    symbols: tuple[str, ...] = ()
    signals: int = 0
    approved: int = 0
    model: str | None = None
    request_id: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    errors: tuple[str, ...] = ()
    stop_reason: str | None = None
    fallback_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["symbols"] = list(self.symbols)
        d["errors"] = list(self.errors)
        return d


@dataclass(frozen=True)
class Prepared:
    system: str
    user: str
    symbols: tuple[str, ...]
    notes: tuple[str, ...] = ()  # symbols dropped for data problems, reported in the cycle's errors


class AIWorker:
    def __init__(
        self,
        service: Any,
        llm: LLMClient | None,
        cfg: AIConfig,
        risk: RiskConfig,
        watch: MarketWatch | None = None,
        api_key_present: bool = True,
        unavailable_reason: str | None = None,
    ):
        self.service = service
        self.llm = llm
        self.cfg = cfg
        self.risk = risk
        self.watch = watch or MarketWatch()
        self.api_key_present = api_key_present
        self.unavailable_reason = unavailable_reason  # e.g. SDK not installed
        self._executor: ThreadPoolExecutor | None = None
        self._pending: tuple[Prepared, Future] | None = None

    # ------------------------------------------------------------------ prepare
    def prepare(self, now: datetime) -> Prepared | CycleResult:
        """Pre-call checks in spec order; a CycleResult means "skip, don't call the model"."""
        cfg, risk = self.cfg, self.risk
        if not cfg.enabled:
            return CycleResult("DISABLED", "ai disabled")
        if self.unavailable_reason:
            return CycleResult("DISABLED", self.unavailable_reason)
        if not self.api_key_present or self.llm is None:
            return CycleResult("NO_KEY", f"no api key (set {cfg.api_key_env})")
        try:
            if not cfg.trade_weekends and now.weekday() >= 5:
                return CycleResult("SKIPPED", "weekend")
            status = self.service.account_status()
            if status.get("kill_switch"):
                return CycleResult("SKIPPED", "kill switch")
            pnl = status.get("day_pnl_pct")
            if pnl is not None and pnl <= -risk.max_daily_loss_pct + _EPS:
                return CycleResult("SKIPPED", "daily loss limit")
            positions = self.service.positions_detail()
            heat = self.service.portfolio_risk()["heat_pct"]
            if len(positions) >= risk.max_open_positions or heat + risk.risk_per_trade_pct > risk.max_portfolio_heat_pct + _EPS:
                return CycleResult("SKIPPED", "portfolio full")
            if any(p.get("sl") is None for p in positions):
                return CycleResult("SKIPPED", "position without SL")

            symbols = list(self.service.tradeable_symbols())
            if not symbols:
                return CycleResult("SKIPPED", "no tradeable symbols (news blackout or calendar unavailable)")
            symbols = [s for s in symbols if self.service.gw.symbol_spec(s).trade_allowed]
            if not symbols:
                return CycleResult("SKIPPED", "no tradeable symbols (trading disabled)")
            if risk.one_position_per_symbol:
                held = {p["symbol"] for p in positions}
                symbols = [s for s in symbols if s not in held]
                if not symbols:
                    return CycleResult("SKIPPED", "no tradeable symbols (already holding all symbols)")
            symbols = [s for s in symbols if self.watch.is_open(s, now, cfg.market_stale_minutes)]
            if not symbols:
                return CycleResult("SKIPPED", "no tradeable symbols (market closed)")
            stale = [s for s in symbols if not self.service.chart_is_fresh(s, cfg.market_stale_minutes)]
            symbols = [s for s in symbols if s not in stale]
            notes = tuple(f"{s}: chart history is stale (open an M5 chart in MT5), skipped" for s in stale)
            if not symbols:
                return CycleResult("SKIPPED", "no tradeable symbols (stale chart history)", errors=notes)

            user = build_user_prompt([self.service.market_snapshot(symbols)], self.service.portfolio_summary())
            return Prepared(SYSTEM_PROMPT, user, tuple(symbols), notes)
        except Exception as exc:  # MT5 hiccup etc.: record and try again next hour
            return CycleResult("FAILED", _reason(exc))

    # ------------------------------------------------------------------ finish
    def finish(self, prepared: Prepared, outcome: LLMResult | BaseException, now: datetime) -> CycleResult:
        """Apply the model's answer through the risk engine (main thread only)."""
        if isinstance(outcome, BaseException):
            # class name only: SDK error messages may echo request details
            return CycleResult("FAILED", _reason(outcome), prepared.symbols, model=self.cfg.model)
        meta = dict(
            symbols=prepared.symbols,
            model=outcome.model or self.cfg.model,
            request_id=outcome.request_id,
            usage=outcome.usage.to_dict(),
            stop_reason=outcome.stop_reason,
            fallback_used=outcome.fallback_used,
        )
        if outcome.refused:
            return CycleResult("FAILED", "refusal", **meta)
        parsed = parse_signals(outcome.text)
        if not parsed.signals and parsed.errors:  # a valid {"signals": []} is a normal "no setups" answer
            return CycleResult("FAILED", "invalid output", errors=(outcome.text[:_REPLY_KEEP], *parsed.errors), **meta)

        allowed = set(prepared.symbols)
        seen: set[str] = set()
        errors = [*prepared.notes, *parsed.errors]
        kept = []
        for signal in parsed.signals:
            if signal.symbol not in allowed:
                errors.append(f"{signal.symbol}: not offered this cycle, ignored")
            elif signal.symbol in seen:
                errors.append(f"{signal.symbol}: duplicate signal, ignored")
            else:
                seen.add(signal.symbol)
                kept.append(signal)

        approved = 0
        for signal in kept:
            try:
                out = self.service.submit_signal(signal)
                approved += out["decision"]["status"] == "APPROVED"
            except Exception as exc:
                errors.append(f"{signal.symbol}: submit failed ({type(exc).__name__})")
        return CycleResult("OK", f"{len(kept)} signals, {approved} approved", signals=len(kept),
                           approved=approved, errors=tuple(errors), **meta)

    # ------------------------------------------------------------------ scheduling
    def tick(self, now: datetime) -> CycleResult | None:
        """Called every loop iteration (~30 s) on the main thread.

        1. watch prices (market-open detection);
        2. if the background model call finished, apply it here and return the result;
        3. otherwise, once per UTC hour after `minute_offset`, prepare and either record a
           skip or start the model call in the background. Returns None when nothing finished.
        """
        for symbol in self.service.trading.watchlist:
            try:
                self.watch.observe(symbol, self.service.gw.tick(symbol), now)
            except Exception:
                pass  # a missing quote just means "not seen moving"

        if self._pending is not None:
            prepared, future = self._pending
            if not future.done():
                return None
            self._pending = None
            try:
                outcome: LLMResult | BaseException = future.result()
            except Exception as exc:
                outcome = exc
            result = self.finish(prepared, outcome, now)
            self.record(result, now)
            return result

        if self.watch.warming_up(now, self.cfg.market_stale_minutes):
            return None  # just (re)started: don't spend the hour on "market closed"
        hour = now.strftime("%Y-%m-%dT%H")
        journal = self.service.journal
        if now.minute < self.cfg.minute_offset or journal.get_json("ai_cycle_last_hour") == hour:
            return None
        journal.set_json("ai_cycle_last_hour", hour)  # before calling: an exception must not cause a re-call
        prepared = self.prepare(now)
        if isinstance(prepared, CycleResult):
            self.record(prepared, now)
            return prepared
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ai-call")
        future = self._executor.submit(self.llm.complete, prepared.system, prepared.user)  # type: ignore[union-attr]
        self._pending = (prepared, future)
        return None

    def close(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ run / record
    def run_cycle(self, now: datetime) -> CycleResult:
        """Synchronous cycle (tests, manual runs). The worker loop uses tick()."""
        prepared = self.prepare(now)
        if isinstance(prepared, CycleResult):
            return prepared
        try:
            outcome: LLMResult | BaseException = self.llm.complete(prepared.system, prepared.user)  # type: ignore[union-attr]
        except Exception as exc:
            outcome = exc
        return self.finish(prepared, outcome, now)

    def record(self, result: CycleResult, now: datetime) -> None:
        journal = self.service.journal
        journal.set_json("ai_cycle_latest", {"ts": now.isoformat(timespec="seconds"), **result.to_dict()})
        if result.usage:
            journal.add_ai_tokens(now.strftime("%Y-%m"), result.usage)
        if result.status in ("DISABLED", "NO_KEY"):
            return  # shown by the dashboard badge; no hourly journal rows
        journal.log_decision(
            {
                "action": "AI_CYCLE",
                "symbol": "",
                "model": result.model or self.cfg.model,
                "symbols": list(result.symbols),
                "rationale": result.reason,
            },
            {
                "status": result.status,
                "symbol": "",
                "rejections": [],
                "metrics": {
                    "usage": result.usage,
                    "request_id": result.request_id,
                    "signals": result.signals,
                    "approved": result.approved,
                    "stop_reason": result.stop_reason,
                    "fallback_used": result.fallback_used,
                    "errors": list(result.errors),
                },
            },
            None,
            ts=now.isoformat(timespec="seconds"),
        )
