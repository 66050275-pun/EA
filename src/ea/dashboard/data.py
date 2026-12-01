"""Shape journal data for the dashboard. Pure functions over plain data + pandas,
so they are testable without Streamlit."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

from ea.news.calendar import vs_forecast

RANGES: dict[str, timedelta | None] = {
    "1D": timedelta(days=1),
    "7D": timedelta(days=7),
    "30D": timedelta(days=30),
    "ทั้งหมด": None,
}


@dataclass(frozen=True)
class Level:
    key: str  # good | warning | critical | unknown
    icon: str
    label: str


GOOD = Level("good", "🟢", "ปกติ")
WARN = Level("warning", "🟡", "ใกล้เพดาน")
CRIT = Level("critical", "🔴", "ถึงเพดาน")
UNKNOWN = Level("unknown", "⚪", "ไม่มีข้อมูล")


def parse_ts(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def heartbeat_age(ts: str | None, now: datetime | None = None) -> float | None:
    if not ts:
        return None
    return ((now or datetime.now(timezone.utc)) - parse_ts(ts)).total_seconds()


def usage_level(used: float | None, limit: float, warn_fraction: float = 0.67) -> Level:
    """Status for a quantity that must stay under `limit` (heat, daily loss, positions)."""
    if used is None or limit <= 0:
        return UNKNOWN
    if used >= limit - 1e-9:
        return CRIT
    if used >= limit * warn_fraction:
        return WARN
    return GOOD


def range_start(label: str, now: datetime | None = None) -> str | None:
    span = RANGES.get(label)
    if span is None:
        return None
    return ((now or datetime.now(timezone.utc)) - span).isoformat(timespec="seconds")


def equity_frame(history: list[dict[str, Any]], tz: str) -> pd.DataFrame:
    """Long format (time, series, value) for a one-axis line chart."""
    if not history:
        return pd.DataFrame(columns=["time", "series", "value"])
    df = pd.DataFrame(history)
    df["time"] = pd.to_datetime(df["ts"], utc=True, format="ISO8601").dt.tz_convert(tz).dt.tz_localize(None)
    long = df.melt(id_vars="time", value_vars=["equity", "balance"], var_name="series", value_name="value")
    long["series"] = long["series"].map({"equity": "Equity", "balance": "Balance"})
    return long


def exposure_frame(exposure: dict[str, float], limit: float) -> pd.DataFrame:
    rows = [
        {
            "name": name,
            "pct": pct,
            "direction": "Long" if pct > 0 else "Short",
            "breach": abs(pct) > limit + 1e-9,
            "label": f"{pct:+.2f}%",
        }
        for name, pct in exposure.items()
        if abs(pct) > 1e-9
    ]
    df = pd.DataFrame(rows, columns=["name", "pct", "direction", "breach", "label"])
    if not df.empty:
        df = df.reindex(df["pct"].abs().sort_values(ascending=False).index).reset_index(drop=True)
    return df


def decisions_frame(decisions: list[dict[str, Any]], tz: str) -> pd.DataFrame:
    rows = []
    for d in decisions:
        signal, decision = d.get("signal") or {}, d.get("decision") or {}
        order = d.get("order_result") or {}
        rows.append(
            {
                "id": d["id"],
                "time": parse_ts(d["ts"]),
                "symbol": d.get("symbol") or signal.get("symbol", ""),
                "action": signal.get("action", ""),
                "status": d.get("status", ""),
                "confidence": signal.get("confidence"),
                "volume": decision.get("volume") or None,
                "rr": decision.get("reward_risk"),
                "risk_pct": decision.get("risk_pct") or None,
                "reasons": ", ".join(r["code"] for r in decision.get("rejections", [])),
                "order": ("✓ #" + str(order.get("ticket"))) if order.get("ok") else (order.get("message") or ""),
                "rationale": signal.get("rationale", ""),
                "_rejections": decision.get("rejections", []),
                "_metrics": decision.get("metrics", {}),
            }
        )
    df = pd.DataFrame(rows)
    if not df.empty:
        df["time"] = pd.to_datetime(df["time"], utc=True).dt.tz_convert(tz).dt.tz_localize(None)
        for col in ("confidence", "volume", "rr", "risk_pct"):
            df[col] = pd.to_numeric(df[col], errors="coerce")  # None -> NaN, shown as blank
    return df


def rejection_counts(decisions: pd.DataFrame) -> pd.DataFrame:
    if decisions.empty:
        return pd.DataFrame(columns=["code", "count"])
    codes = [r["code"] for rs in decisions["_rejections"] for r in rs]
    if not codes:
        return pd.DataFrame(columns=["code", "count"])
    s = pd.Series(codes).value_counts()
    return pd.DataFrame({"code": s.index, "count": s.values})


def positions_frame(positions: list[dict[str, Any]]) -> pd.DataFrame:
    cols = ["ticket", "symbol", "side", "volume", "price_open", "sl", "tp", "profit", "risk_pct", "own"]
    return pd.DataFrame(positions, columns=cols)


_VS_FORECAST_TH = {"above forecast": "สูงกว่าค่าคาด", "below forecast": "ต่ำกว่าค่าคาด", "in line": "ตรงค่าคาด"}
CALENDAR_COLUMNS = ["time", "currency", "impact", "title", "actual", "forecast", "previous", "vs_forecast", "in_blackout"]


def calendar_frame(events: list[dict[str, Any]], tz: str, impacts: Iterable[str]) -> pd.DataFrame:
    """Economic calendar rows for the news tab (blackout rows get a 🚫 marker, not just a colour)."""
    keep = set(impacts)
    rows = []
    for e in events:
        if e.get("impact") not in keep:
            continue
        blocking = bool(e.get("blackout"))
        title = e["title"] if e.get("time_known", True) else f"{e['title']} (ไม่ทราบเวลา)"
        rows.append(
            {
                "time": e["time_utc"],
                "currency": e["currency"],
                "impact": str(e["impact"]).capitalize(),
                "title": f"🚫 {title}" if blocking else title,
                "actual": e.get("actual"),
                "forecast": e.get("forecast"),
                "previous": e.get("previous"),
                "vs_forecast": _VS_FORECAST_TH.get(vs_forecast(e.get("actual"), e.get("forecast")) or "", ""),
                "in_blackout": blocking,
                "_untimed": not e.get("time_known", True),
            }
        )
    df = pd.DataFrame(rows, columns=[*CALENDAR_COLUMNS, "_untimed"])
    if not df.empty:
        utc = pd.to_datetime(df["time"], utc=True, format="ISO8601")
        local = utc.dt.tz_convert(tz).dt.tz_localize(None)
        # an untimed event has only a (UTC) date: show that date at 00:00, not a converted fake time
        df["time"] = local.where(~df["_untimed"].astype(bool), utc.dt.tz_localize(None).dt.normalize())
        df = df.sort_values("time").reset_index(drop=True)
    return df.drop(columns=["_untimed"])
