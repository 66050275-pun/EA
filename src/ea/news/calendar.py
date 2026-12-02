"""Choose a calendar source and turn events into blackouts, guard triggers and AI context."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ea.config import NewsConfig
from ea.news.models import Blackout, CalendarEvent, CalendarSnapshot

_CACHE_SECONDS = 60
_MULTIPLIERS = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}
_NUMBER = re.compile(r"^[<>~]?\s*(-?\d+(?:\.\d+)?)\s*([KMBT%]?)$", re.IGNORECASE)


def parse_number(s: str | None) -> float | None:
    """'215K' -> 215000, '3.2%' -> 3.2, '-0.1%' -> -0.1; None when not a plain number."""
    if s is None:
        return None
    m = _NUMBER.match(s.strip())
    if not m:
        return None
    value = float(m.group(1))
    return value * _MULTIPLIERS.get(m.group(2).upper(), 1.0)


def vs_forecast(actual: str | None, forecast: str | None) -> str | None:
    a, f = parse_number(actual), parse_number(forecast)
    if a is None or f is None:
        return None
    if abs(a - f) <= 1e-9 * max(1.0, abs(f)):
        return "in line"
    return "above forecast" if a > f else "below forecast"


class CalendarService:
    def __init__(self, cfg: NewsConfig, mt5, ff):
        self.cfg = cfg
        self._mt5 = mt5
        self._ff = ff
        self._cached: tuple[datetime, CalendarSnapshot] | None = None

    # ---------------------------------------------------------------- source choice
    def snapshot(self, now: datetime) -> CalendarSnapshot:
        if not self.cfg.enabled:
            return CalendarSnapshot((), None, "disabled", None)
        if self._cached:
            at, snap = self._cached
            if timedelta(0) <= now - at < timedelta(seconds=_CACHE_SECONDS):
                return snap
        snap = self._load(now)
        self._cached = (now, snap)
        return snap

    def _load(self, now: datetime) -> CalendarSnapshot:
        events = self._mt5.load(now) if self._mt5 else None
        if events is not None:
            return CalendarSnapshot(tuple(events), "mt5", "ok_mt5", now)
        reason = getattr(self._mt5, "last_error", None) if self._mt5 else "not configured (no APPDATA path)"
        detail = f"MT5: {reason}" if reason else None
        if self._ff and self.cfg.forexfactory_enabled:
            events = self._ff.load(now)
            if events is not None:
                return CalendarSnapshot(tuple(events), "forexfactory", "fallback_forexfactory", now, detail)
        return CalendarSnapshot((), None, "unavailable", now, detail)

    def trading_blocked(self, snap: CalendarSnapshot) -> bool:
        return snap.status == "unavailable" and self.cfg.calendar_unavailable_policy == "block"

    # ---------------------------------------------------------------- blackouts
    def is_blocking(self, e: CalendarEvent, now: datetime) -> bool:
        """Does this event put its currency in a no-new-trade window right now?"""
        if e.impact not in self.cfg.blackout_impacts:
            return False
        if e.time_known:
            before = timedelta(minutes=self.cfg.blackout_before_min)
            after = timedelta(minutes=self.cfg.blackout_after_min)
            return e.time_utc - before <= now < e.time_utc + after
        return self.cfg.untimed_event_policy == "block_day" and e.time_utc.date() == now.date()

    def blackouts(self, snap: CalendarSnapshot, now: datetime, currencies: Iterable[str]) -> dict[str, Blackout]:
        wanted = set(currencies)
        out: dict[str, Blackout] = {}
        for e in snap.events:
            if e.currency not in wanted or not self.is_blocking(e, now):
                continue
            if e.time_known:
                b = Blackout(e.currency, e.time_utc + timedelta(minutes=self.cfg.blackout_after_min), e.title, e.time_utc)
            else:
                day_end = datetime.combine(e.time_utc.date() + timedelta(days=1), datetime.min.time(), timezone.utc)
                b = Blackout(e.currency, day_end, e.title, None)
            current = out.get(e.currency)
            if current is None or b.until_utc > current.until_utc:
                out[e.currency] = b
        return out

    def due_for_guard(self, snap: CalendarSnapshot, now: datetime) -> list[CalendarEvent]:
        lead = timedelta(minutes=self.cfg.pre_news_action_min)
        return [
            e
            for e in snap.events
            if e.time_known and e.impact in self.cfg.blackout_impacts and e.time_utc - lead <= now < e.time_utc
        ]

    # ---------------------------------------------------------------- AI context
    def context_text(self, snap: CalendarSnapshot, now: datetime, currencies: Iterable[str], tz: str) -> str:
        zone = ZoneInfo(tz)
        source = snap.source_used or "none"
        lines = [f"## Economic calendar (source: {source}, times {tz})"]
        if snap.status == "unavailable":
            lines.append(
                "calendar unavailable: new trades are blocked"
                if self.trading_blocked(snap)
                else "calendar unavailable: trading without a news filter"
            )
            return "\n".join(lines)

        wanted = set(currencies)

        def hm(t: datetime) -> str:
            return t.astimezone(zone).strftime("%H:%M")

        blackouts = self.blackouts(snap, now, wanted)
        if blackouts:
            parts = []
            for cur, b in sorted(blackouts.items()):
                when = hm(b.event_time_utc) if b.event_time_utc else "time unknown"
                parts.append(f"{cur} until {hm(b.until_utc)} ({b.event_title} {when})")
            lines.append("blackout now: " + "; ".join(parts))

        shown = sorted(
            (e for e in snap.events if e.currency in wanted and e.impact in self.cfg.context_impacts),
            key=lambda e: e.time_utc,
        )
        ahead = now + timedelta(hours=self.cfg.context_ahead_hours)
        since = now - timedelta(hours=self.cfg.context_released_hours)

        def head(e: CalendarEvent) -> str:
            return f"{e.currency} {e.impact.capitalize()} {e.title}"

        upcoming = []
        for e in shown:
            if e.time_known and now <= e.time_utc < ahead:
                extra = "".join(f" {k}={v}" for k, v in (("f", e.forecast), ("p", e.previous)) if v)
                upcoming.append(f"{hm(e.time_utc)} {head(e)}{extra}")
        if upcoming:
            lines.append(f"upcoming {self.cfg.context_ahead_hours}h: " + " | ".join(upcoming))

        released = []
        for e in shown:
            if e.time_known and e.actual and since <= e.time_utc < now:
                notes = [n for n in (vs_forecast(e.actual, e.forecast),) if n]
                if e.effect:
                    notes.append(f"MT5: {e.effect} for {e.currency}")
                extra = f" f={e.forecast}" if e.forecast else ""
                suffix = f" ({'; '.join(notes)})" if notes else ""
                released.append(f"{hm(e.time_utc)} {head(e)} a={e.actual}{extra}{suffix}")
        if released:
            lines.append(f"released {self.cfg.context_released_hours}h: " + " | ".join(released))

        untimed = [head(e) for e in shown if not e.time_known and e.time_utc.date() == now.date()]
        if untimed:
            lines.append("today, time unknown: " + " | ".join(untimed))
        return "\n".join(lines)
