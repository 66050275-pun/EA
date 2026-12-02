"""Synthetic data for previewing the dashboard without MT5 (e.g. on Streamlit
Community Cloud). Every number here is made up."""

from __future__ import annotations

import copy
import math
import random
from datetime import datetime, timedelta, timezone

from ea.journal import Journal

_POSITIONS = [
    {"ticket": 5101, "symbol": "EURUSD", "side": "BUY", "volume": 0.5, "price_open": 1.0982, "sl": 1.0962,
     "tp": 1.1022, "profit": 41.5, "risk_pct": 0.98, "own": True},
    {"ticket": 5107, "symbol": "XAUUSD", "side": "SELL", "volume": 0.1, "price_open": 2412.4, "sl": 2412.4,
     "tp": 2391.0, "profit": 63.0, "risk_pct": 0.0, "own": True},
    {"ticket": 5112, "symbol": "GBPUSD", "side": "SELL", "volume": 0.4, "price_open": 1.2731, "sl": 1.2756,
     "tp": 1.2681, "profit": -18.2, "risk_pct": 1.0, "own": True},
]
_EXPOSURE = {"EUR": 0.98, "USD": 0.02, "GBP": -1.0}
_LIMITS = {"max_heat_pct": 3.0, "max_exposure_pct": 2.0, "max_daily_loss_pct": 3.0, "max_open_positions": 3}

_SAMPLES = [
    ("EURUSD", "BUY", 8, "APPROVED", [], 0.5, 2.0, "BOS above 1.0975 swing high; SL under 1.0962 swing low"),
    ("XAUUSD", "SELL", 7, "APPROVED", [], 0.1, 2.1, "Rejection at 2415 resistance, lower high on M5"),
    ("GBPUSD", "BUY", 7, "REJECTED", [("CURRENCY_EXPOSURE", "net USD exposure would be -3.00% (max ±2.0%)")],
     0, 2.0, "Breakout of Asian range high"),
    ("US30", "BUY", 5, "REJECTED", [("CONFIDENCE", "confidence 5 < 6")], 0, 1.6, "Weak bounce off EMA50"),
    ("BTCUSD", "HOLD", 4, "HOLD", [], 0, None, "Range-bound, no structure break"),
    ("EURUSD", "SELL", 6, "REJECTED",
     [("REWARD_RISK", "R:R 1.20 < 1.5"), ("STALE_ENTRY", "proposed entry is 0.80 ATR from live price")],
     0, 1.2, "Fading the high"),
    ("XAUUSD", "BUY", 6, "REJECTED", [("SPREAD", "spread is 28% of stop distance (max 20%)")], 0, 1.8,
     "Asia open dip buy"),
    ("GBPUSD", "SELL", 7, "APPROVED", [], 0.4, 2.0, "Failed retest of 1.2750, BOS down"),
]


def _calendar_events(now: datetime) -> list[dict]:
    def ev(uid, minutes, cur, title, impact, forecast=None, previous=None, actual=None, effect=None,
           known=True, blackout=False):
        return {"uid": f"mt5:{uid}", "source": "mt5", "time_utc": (now + timedelta(minutes=minutes)).isoformat(),
                "currency": cur, "title": title, "impact": impact, "forecast": forecast, "previous": previous,
                "actual": actual, "time_known": known, "effect": effect, "blackout": blackout}

    today = datetime.combine(now.date(), datetime.min.time(), timezone.utc)
    return [
        ev(1, -60, "EUR", "CPI y/y", "high", "2.2%", "2.0%", "2.4%", "negative"),
        ev(2, 20, "USD", "Nonfarm Payrolls", "high", "180K", "150K", blackout=True),
        ev(3, 20, "USD", "Unemployment Rate", "high", "4.1%", "4.1%", blackout=True),
        ev(4, 180, "USD", "ISM Services PMI", "medium", "52.1", "51.8"),
        {**ev(5, 0, "JPY", "BoJ Policy Rate", "high", "-0.10%", "-0.10%", known=False),
         "time_utc": today.isoformat()},
        ev(6, 60 * 20, "GBP", "GDP m/m", "medium", "0.1%", "-0.1%"),
    ]


def _calendar_status(now: datetime, live: bool) -> dict:
    blackouts = []
    if live:
        blackouts = [{"currency": "USD", "until_utc": (now + timedelta(minutes=50)).isoformat(),
                      "event_title": "Nonfarm Payrolls", "event_time_utc": (now + timedelta(minutes=20)).isoformat()}]
    return {"status": "ok_mt5", "source": "mt5", "blackouts": blackouts}


def _payload(balance: float, equity: float, day_start: float, heat: float, live: bool,
             now: datetime | None = None) -> dict:
    return {
        "account": {
            "login": 1, "is_demo": True, "currency": "USD", "balance": round(balance, 2),
            "equity": round(equity, 2), "margin_free": round(equity * 0.86, 2),
            "day_start_equity": round(day_start, 2),
            "day_pnl_pct": round((equity - day_start) / day_start * 100, 3),
            "kill_switch": None, "dry_run": True,
        },
        "portfolio": {
            "risk_base": round(min(balance, equity), 2), "heat_pct": heat, "max_heat_pct": 3.0,
            "exposure_pct": dict(_EXPOSURE) if live else {}, "max_exposure_pct": 2.0, "positions": [],
        },
        "positions": copy.deepcopy(_POSITIONS) if live else [],
        "limits": dict(_LIMITS),
        "watchlist": ["EURUSD", "GBPUSD", "XAUUSD", "US30", "BTCUSD"],
        "calendar": _calendar_status(now or datetime.now(timezone.utc), live),
    }


def seed(journal: Journal, now: datetime | None = None, days: int = 10) -> None:
    """Ten days of 10-minute equity snapshots plus 60 hourly AI decisions."""
    rng = random.Random(7)
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    t = now - timedelta(days=days)
    i = 0
    while t <= now:
        drift = 2.2 * i / 60
        balance = 10_000 + drift + (35 if i % 400 > 200 else 0)
        equity = balance + 60 * math.sin(i / 37) + rng.uniform(-12, 12)
        live = t + timedelta(minutes=10) > now
        heat = 1.98 if live else round(rng.uniform(0, 3), 2)
        journal.write_snapshot(_payload(balance, equity, 10_000 + drift * 0.98, heat, live, now),
                               ts=t.isoformat(timespec="seconds"))
        t += timedelta(minutes=10)
        i += 1

    journal.set_json("calendar_latest", {"generated_utc": now.isoformat(), "status": "ok_mt5", "source": "mt5",
                                         "events": _calendar_events(now)})

    for k in range(60):
        sym, act, conf, status, rej, vol, rr, why = _SAMPLES[k % len(_SAMPLES)]
        if status == "APPROVED" and k >= len(_SAMPLES):
            status, rej, vol = "REJECTED", [("PORTFOLIO_HEAT", "heat would be 3.40% (max 3.0%)")], 0
        journal.log_decision(
            {"symbol": sym, "action": act, "confidence": conf, "rationale": why},
            {
                "status": status, "symbol": sym, "volume": vol, "reward_risk": rr,
                "risk_pct": 1.0 if vol else 0.0,
                "rejections": [{"code": c, "message": m} for c, m in rej],
                "metrics": {"reward_risk": rr, "spread_to_stop": 0.04},
            },
            {"ok": True, "ticket": 5000 + k} if status == "APPROVED" else None,
            ts=(now - timedelta(hours=60 - k)).isoformat(timespec="seconds"),
        )
    usage = {"input_tokens": 5200, "output_tokens": 1900, "cache_read_input_tokens": 4100,
             "cache_creation_input_tokens": 0}
    journal.log_decision(
        {"action": "AI_CYCLE", "symbol": "", "model": "claude-opus-5-5", "symbols": ["EURUSD", "GBPUSD", "XAUUSD"],
         "rationale": "3 signals, 1 approved"},
        {"status": "OK", "symbol": "", "rejections": [],
         "metrics": {"usage": usage, "request_id": "req_demo", "signals": 3, "approved": 1, "errors": []}},
        None,
        ts=(now - timedelta(minutes=2)).isoformat(timespec="seconds"),
    )
    journal.add_ai_tokens(now.strftime("%Y-%m"), {k: v * 180 for k, v in usage.items()})
    journal.set_json("ai_cycle_latest", {"ts": now.isoformat(timespec="seconds"), "status": "OK",
                                         "reason": "3 signals, 1 approved", "model": "claude-opus-5-5",
                                         "usage": usage})
    journal.log_decision(
        {"action": "PRE_NEWS_BE", "symbol": "EURUSD", "ticket": 5101, "event": "Nonfarm Payrolls",
         "rationale": "move SL to break-even 1.0982 before news"},
        {"status": "DRY_RUN", "symbol": "EURUSD", "rejections": []},
        None,
        ts=(now - timedelta(minutes=1)).isoformat(timespec="seconds"),
    )


def tick(journal: Journal, min_interval_s: float = 20.0, now: datetime | None = None) -> bool:
    """Stand in for `ea-cli monitor`: append a jittered snapshot if the last one is old."""
    now = now or datetime.now(timezone.utc)
    ai = journal.get_json("ai_cycle_latest")
    if ai and (now - datetime.fromisoformat(ai["ts"])).total_seconds() > 3600:
        journal.set_json("ai_cycle_latest", {**ai, "ts": now.isoformat(timespec="seconds")})  # an "hourly" cycle
    last = journal.latest_snapshot()
    if last is None:
        return False
    if (now - datetime.fromisoformat(last["ts"])).total_seconds() < min_interval_s:
        return False
    payload = {k: v for k, v in last.items() if k != "ts"}
    acct = payload["account"]
    equity = acct["equity"] + random.uniform(-6, 6.5)
    acct["equity"] = round(equity, 2)
    acct["margin_free"] = round(equity * 0.86, 2)
    acct["day_pnl_pct"] = round((equity - acct["day_start_equity"]) / acct["day_start_equity"] * 100, 3)
    journal.write_snapshot(payload, ts=now.isoformat(timespec="seconds"))
    return True
