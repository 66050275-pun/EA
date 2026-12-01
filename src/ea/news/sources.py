"""Calendar sources. Each `load(now)` returns events, or None when the source is
unusable right now (missing, stale, unreadable) so the caller can fall back."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ea.news.models import CalendarEvent

FetchFn = Callable[[str], bytes]


def _utc(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def default_mt5_calendar_path() -> Path | None:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "MetaQuotes" / "Terminal" / "Common" / "Files" / "ea_calendar.json"


class MT5FileCalendar:
    """Reads the JSON written by mql5/EA_CalendarExport.mq5."""

    def __init__(self, path: str | Path, stale_after_minutes: int):
        self.path = Path(path)
        self.stale_after = timedelta(minutes=stale_after_minutes)

    def load(self, now: datetime) -> list[CalendarEvent] | None:
        try:
            raw = self.path.read_bytes()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                # older exporter / ANSI code page (e.g. a Thai terminal): keys and numbers are ASCII,
                # so a lossy decode only garbles event titles
                text = raw.decode("utf-8", errors="replace")
            data = json.loads(text)
            generated = _utc(data["generated_utc"])
            events = [self._event(e) for e in data["events"]]
        except (OSError, ValueError, KeyError, TypeError):
            return None  # missing, mid-write, or malformed: let the caller fall back
        if now - generated > self.stale_after:
            return None
        horizon = now + timedelta(days=7)
        if not any(now <= e.time_utc <= horizon for e in events):
            return None  # fresh but empty (e.g. written while the terminal was offline)
        return events

    @staticmethod
    def _event(e: dict[str, Any]) -> CalendarEvent:
        timed = e.get("time_mode") == "datetime"
        when = _utc(e["time_utc"])
        if not timed and e.get("date_local"):
            # untimed events sit at 00:00 *server* time, i.e. the previous day in UTC for GMT+ brokers;
            # keep their calendar date instead
            when = datetime.fromisoformat(str(e["date_local"])).replace(tzinfo=timezone.utc)
        return CalendarEvent(
            uid=f"mt5:{e['id']}",
            source="mt5",
            time_utc=when,
            currency=str(e["currency"]).upper(),
            title=str(e["title"]),
            impact=str(e["importance"]).lower(),
            forecast=_text(e.get("forecast")),
            previous=_text(e.get("previous")),
            actual=_text(e.get("actual")),
            time_known=timed,
            effect=_text(e.get("impact_type")),
        )


def _default_fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ea-calendar/1.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - fixed https URL from config
        return resp.read()


class ForexFactoryCalendar:
    """Unofficial weekly ForexFactory feed, cached on disk (it is rate limited)."""

    def __init__(self, url: str, cache_path: str | Path, refresh_minutes: int, fetch: FetchFn | None = None):
        self.url = url
        self.cache_path = Path(cache_path)
        self.refresh = timedelta(minutes=refresh_minutes)
        self._fetch = fetch or _default_fetch

    def load(self, now: datetime) -> list[CalendarEvent] | None:
        cache = self._read_cache()
        if cache and now - _utc(cache["fetched_utc"]) < self.refresh:
            return self._parse(cache["raw"])
        try:
            raw = json.loads(self._fetch(self.url))
            events = self._parse(raw)
            if not events:
                raise ValueError("ForexFactory feed is empty")
        except Exception:  # network, HTTP, JSON, schema or empty feed all mean "fetch failed"
            return self._stale_cache_events(cache, now)
        self._write_cache({"fetched_utc": now.isoformat(), "raw": raw})
        return events

    def _stale_cache_events(self, cache: dict[str, Any] | None, now: datetime) -> list[CalendarEvent] | None:
        if not cache:
            return None
        try:
            events = self._parse(cache["raw"])
        except Exception:
            return None
        if not events:
            return None
        newest = max(e.time_utc for e in events)
        return events if newest.isocalendar()[:2] == now.isocalendar()[:2] else None

    def _read_cache(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            _utc(data["fetched_utc"])
            return data
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _write_cache(self, data: dict[str, Any]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.cache_path)

    @staticmethod
    def _parse(raw: Any) -> list[CalendarEvent]:
        if not isinstance(raw, list):
            raise ValueError("ForexFactory feed is not a list")
        events = []
        for e in raw:
            date = str(e["date"])
            local = datetime.fromisoformat(date)
            title = str(e["title"])
            untimed = (
                (local.hour, local.minute, local.second) == (0, 0, 0)
                or "tentative" in title.lower()
                or "all day" in title.lower()
            )
            digest = hashlib.sha1(f"{title}|{e['country']}|{date}".encode()).hexdigest()[:12]
            when = _utc(date)
            if untimed:  # keep the feed's calendar date, not a converted placeholder time
                when = datetime.combine(local.date(), datetime.min.time(), timezone.utc)
            events.append(
                CalendarEvent(
                    uid=f"ff:{digest}",
                    source="forexfactory",
                    time_utc=when,
                    currency=str(e["country"]).upper(),
                    title=title,
                    impact=str(e.get("impact", "")).lower(),
                    forecast=_text(e.get("forecast")),
                    previous=_text(e.get("previous")),
                    actual=None,
                    time_known=not untimed,
                    effect=None,
                )
            )
        return events
