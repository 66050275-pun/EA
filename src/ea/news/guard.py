"""Pre-news handling of open EA positions (spec §5.6).

Shortly before a high-impact release, for each of the EA's own positions that the
news affects:
  * SL already at/beyond break-even  -> leave it alone
  * in profit beyond stops level + spread -> move SL to break-even
  * otherwise -> close it (pre_news_losing_action="close") or keep it ("keep")
Each (position, event) is handled once, tracked in the journal so restarts do
not repeat it; failed broker calls are retried up to `max_attempts` times.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ea.config import NewsConfig
from ea.journal import Journal
from ea.models import Position, Side
from ea.news.models import CalendarEvent

LegsFn = Callable[[str], tuple[tuple[str, int], ...]]
_FINISHED = {"DONE", "DRY_RUN"}


@dataclass(frozen=True)
class GuardAction:
    ticket: int
    symbol: str
    event_uid: str
    action: str  # "BE" | "CLOSE" | "KEEP"
    status: str  # "DONE" | "DRY_RUN" | "FAILED"
    message: str


def _at_or_beyond_breakeven(p: Position) -> bool:
    if p.sl is None:
        return False
    return p.sl >= p.price_open if p.side is Side.BUY else p.sl <= p.price_open


class NewsGuard:
    def __init__(
        self,
        gateway: Any,
        journal: Journal,
        cfg: NewsConfig,
        magic: int | None,
        dry_run: bool,
        legs_fn: LegsFn,
        max_attempts: int = 3,
    ):
        self.gw = gateway
        self.journal = journal
        self.cfg = cfg
        self.magic = magic
        self.dry_run = dry_run
        self.legs_fn = legs_fn
        self.max_attempts = max_attempts

    def run(self, due: list[CalendarEvent], now: datetime) -> list[GuardAction]:
        if not due:
            return []
        actions: list[GuardAction] = []
        for pos in self.gw.positions():
            if self.magic is None or pos.magic != self.magic:
                continue
            action = self._handle(pos, due)
            if action is not None:
                actions.append(action)
        return actions

    # ------------------------------------------------------------------ one position
    def _handle(self, pos: Position, due: list[CalendarEvent]) -> GuardAction | None:
        """Act at most once per position per run, even when several due events hit it."""
        def key(e: CalendarEvent) -> str:
            return f"news_guard:{pos.ticket}:{e.uid}"

        states = {e.uid: self.journal.get_json(key(e)) or {"status": None, "attempts": 0} for e in due}
        pending = [
            e for e in due
            if states[e.uid]["status"] not in _FINISHED and states[e.uid]["attempts"] < self.max_attempts
        ]
        if not pending:
            return None
        action = "CHECK"  # failures before a decision is made are not a close attempt
        try:
            currencies = {leg for leg, _ in self.legs_fn(pos.symbol)}
            pending = [e for e in pending if e.currency in currencies]
            if not pending or _at_or_beyond_breakeven(pos):
                return None
            action = self._decide(pos)
            status, message, order = self._execute(pos, action)
        except Exception as exc:  # one bad position must not stop the others
            status, message, order = "FAILED", f"{type(exc).__name__}: {exc}", None

        for e in pending:
            attempts = states[e.uid]["attempts"] + (1 if status == "FAILED" else 0)
            self.journal.set_json(key(e), {"status": status, "attempts": attempts})
        titles = ", ".join(dict.fromkeys(e.title for e in pending))
        self.journal.log_decision(
            {
                "action": f"PRE_NEWS_{action}",
                "symbol": pos.symbol,
                "ticket": pos.ticket,
                "event": titles,
                "rationale": message,
            },
            {"status": status, "symbol": pos.symbol, "rejections": []},
            order,
        )
        return GuardAction(pos.ticket, pos.symbol, pending[0].uid, action, status, message)

    def _decide(self, pos: Position) -> str:
        spec = self.gw.symbol_spec(pos.symbol)
        tick = self.gw.tick(pos.symbol)
        threshold = spec.stops_level * spec.point + tick.spread
        gain = tick.bid - pos.price_open if pos.side is Side.BUY else pos.price_open - tick.ask
        if gain > threshold:
            return "BE"
        return "CLOSE" if self.cfg.pre_news_losing_action == "close" else "KEEP"

    def _execute(self, pos: Position, action: str) -> tuple[str, str, dict[str, Any] | None]:
        what = {
            "BE": f"move SL to break-even {pos.price_open} before news",
            "CLOSE": "close position before news (not in profit)",
            "KEEP": "keep position through news (pre_news_losing_action=keep)",
        }[action]
        if action == "KEEP":
            return "DONE", what, None
        if self.dry_run:
            return "DRY_RUN", f"dry run: would {what}", None
        if action == "BE":
            result = self.gw.modify_position(pos.ticket, pos.price_open, pos.tp)
        else:
            result = self.gw.close_position(pos.ticket)
        order = result.to_dict()
        if not result.ok:
            return "FAILED", f"{what}: broker refused ({result.message})", order
        return "DONE", what, order
