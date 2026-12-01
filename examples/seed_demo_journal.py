"""Fill a journal with synthetic data so the dashboard can be previewed without MT5.

    python examples/seed_demo_journal.py data/demo.sqlite3
    EA_CONFIG=examples/demo.toml streamlit run src/ea/dashboard/app.py

All numbers are made up. Do not point this at your real journal.
"""

from __future__ import annotations

import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ea.journal import Journal


def main(path: str) -> None:
    if Path(path).exists():
        sys.exit(f"{path} already exists; pick a new file")
    j = Journal(path)
    rng = random.Random(7)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now - timedelta(days=10)

    positions = [
        {"ticket": 5101, "symbol": "EURUSD", "side": "BUY", "volume": 0.5, "price_open": 1.0982, "sl": 1.0962,
         "tp": 1.1022, "profit": 41.5, "risk_pct": 0.98, "own": True},
        {"ticket": 5107, "symbol": "XAUUSD", "side": "SELL", "volume": 0.1, "price_open": 2412.4, "sl": 2412.4,
         "tp": 2391.0, "profit": 63.0, "risk_pct": 0.0, "own": True},
        {"ticket": 5112, "symbol": "GBPUSD", "side": "SELL", "volume": 0.4, "price_open": 1.2731, "sl": 1.2756,
         "tp": 1.2681, "profit": -18.2, "risk_pct": 1.0, "own": True},
    ]
    exposure = {"EUR": 0.98, "USD": 0.02, "GBP": -1.0}

    balance = 10_000.0
    t = start
    i = 0
    while t <= now:
        drift = 2.2 * i / 60
        balance = 10_000 + drift * 1.0 + (35 if i % 400 > 200 else 0)
        equity = balance + 60 * math.sin(i / 37) + rng.uniform(-12, 12)
        day_start = 10_000 + drift * 0.98
        last = t + timedelta(minutes=10) > now
        j.write_snapshot(
            {
                "account": {
                    "login": 1, "is_demo": True, "currency": "USD", "balance": round(balance, 2),
                    "equity": round(equity, 2), "margin_free": round(equity * 0.86, 2),
                    "day_start_equity": round(day_start, 2),
                    "day_pnl_pct": round((equity - day_start) / day_start * 100, 3),
                    "kill_switch": None, "dry_run": True,
                },
                "portfolio": {
                    "risk_base": round(min(balance, equity), 2), "heat_pct": 1.98 if last else round(rng.uniform(0, 3), 2),
                    "max_heat_pct": 3.0, "exposure_pct": exposure if last else {}, "max_exposure_pct": 2.0,
                    "positions": [],
                },
                "positions": positions if last else [],
                "limits": {"max_heat_pct": 3.0, "max_exposure_pct": 2.0, "max_daily_loss_pct": 3.0,
                           "max_open_positions": 3},
                "watchlist": ["EURUSD", "GBPUSD", "XAUUSD", "US30", "BTCUSD"],
            },
            ts=t.isoformat(timespec="seconds"),
        )
        t += timedelta(minutes=10)
        i += 1

    samples = [
        ("EURUSD", "BUY", 8, "APPROVED", [], 0.5, 2.0, "BOS above 1.0975 swing high; SL under 1.0962 swing low"),
        ("XAUUSD", "SELL", 7, "APPROVED", [], 0.1, 2.1, "Rejection at 2415 resistance, lower high on M5"),
        ("GBPUSD", "BUY", 7, "REJECTED", [("CURRENCY_EXPOSURE", "net USD exposure would be -3.00% (max ±2.0%)")],
         0, 2.0, "Breakout of Asian range high"),
        ("US30", "BUY", 5, "REJECTED", [("CONFIDENCE", "confidence 5 < 6")], 0, 1.6, "Weak bounce off EMA50"),
        ("BTCUSD", "HOLD", 4, "HOLD", [], 0, None, "Range-bound, no structure break"),
        ("EURUSD", "SELL", 6, "REJECTED", [("REWARD_RISK", "R:R 1.20 < 1.5"), ("STALE_ENTRY", "proposed entry is 0.80 ATR from live price")],
         0, 1.2, "Fading the high"),
        ("XAUUSD", "BUY", 6, "REJECTED", [("SPREAD", "spread is 28% of stop distance (max 20%)")], 0, 1.8, "Asia open dip buy"),
        ("GBPUSD", "SELL", 7, "APPROVED", [], 0.4, 2.0, "Failed retest of 1.2750, BOS down"),
    ]
    for k in range(60):
        sym, act, conf, status, rej, vol, rr, why = samples[k % len(samples)]
        if status == "APPROVED" and k >= len(samples):
            status, rej, vol = "REJECTED", [("PORTFOLIO_HEAT", "heat would be 3.40% (max 3.0%)")], 0
        ts = (now - timedelta(hours=60 - k)).isoformat(timespec="seconds")
        j._db.execute(
            "INSERT INTO decisions (ts, symbol, status, signal, decision, order_result) VALUES (?,?,?,?,?,?)",
            (
                ts, sym, status,
                __import__("json").dumps({"symbol": sym, "action": act, "confidence": conf, "rationale": why}),
                __import__("json").dumps({
                    "status": status, "symbol": sym, "volume": vol, "reward_risk": rr,
                    "risk_pct": 1.0 if vol else 0.0,
                    "rejections": [{"code": c, "message": m} for c, m in rej],
                    "metrics": {"reward_risk": rr, "spread_to_stop": 0.04},
                }),
                None,
            ),
        )
    j._db.commit()
    print(f"demo journal written to {path}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/demo.sqlite3")
