"""Economic calendar data types shared by sources, the calendar service, the risk
engine and the dashboard. All times are tz-aware UTC."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class CalendarEvent:
    uid: str  # "mt5:<value id>" or "ff:<hash>"
    source: str  # "mt5" | "forexfactory"
    time_utc: datetime
    currency: str
    title: str
    impact: str  # "high" | "medium" | "low" | "holiday"
    forecast: str | None
    previous: str | None
    actual: str | None  # always None from ForexFactory
    time_known: bool  # False for tentative / all-day / no-time events
    effect: str | None  # MT5 impact_type after release: "positive" | "negative" (for the currency)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["time_utc"] = self.time_utc.isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CalendarEvent:
        return cls(**{**d, "time_utc": datetime.fromisoformat(d["time_utc"])})


@dataclass(frozen=True)
class CalendarSnapshot:
    events: tuple[CalendarEvent, ...]
    source_used: str | None  # "mt5" | "forexfactory" | None
    status: str  # "ok_mt5" | "fallback_forexfactory" | "unavailable" | "disabled"
    generated_utc: datetime | None
    detail: str | None = None  # why the primary source was not used, e.g. "MT5: stale: file is 15 min old"


@dataclass(frozen=True)
class Blackout:
    currency: str
    until_utc: datetime
    event_title: str
    event_time_utc: datetime | None  # None for an untimed event under block_day
