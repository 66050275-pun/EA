"""SQLite journal: kill switch, daily equity anchor and every decision (for audit
and for the forward-test evaluation, since LLM decisions cannot be backtested)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    symbol TEXT NOT NULL,
    status TEXT NOT NULL,
    signal TEXT NOT NULL,
    decision TEXT NOT NULL,
    order_result TEXT
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    equity REAL NOT NULL,
    balance REAL NOT NULL,
    heat_pct REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshots_ts ON snapshots (ts);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Journal:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        if str(path) != ":memory:":
            # WAL lets the dashboard read while the trading process writes.
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def _get(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set(self, key: str, value: str) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, value))

    # ---- small JSON values (calendar cache for the dashboard, news-guard state) ----
    def get_json(self, key: str) -> Any | None:
        raw = self._get(key)
        return json.loads(raw) if raw is not None else None

    def set_json(self, key: str, value: Any) -> None:
        self._set(key, json.dumps(value, default=str))

    def add_ai_tokens(self, month: str, usage: dict[str, int]) -> None:
        """Running token totals per month (YYYY-MM) for the dashboard."""
        key = f"ai_tokens_month:{month}"
        totals = self.get_json(key) or {}
        for name, value in usage.items():
            totals[name] = int(totals.get(name, 0)) + int(value or 0)
        self.set_json(key, totals)

    # ---- kill switch (persisted, survives restarts) ----
    def kill_switch(self) -> dict[str, Any] | None:
        raw = self._get("kill_switch")
        return json.loads(raw) if raw else None

    def engage_kill_switch(self, reason: str) -> None:
        if self.kill_switch() is None:
            self._set("kill_switch", json.dumps({"reason": reason, "since": _now()}))

    def release_kill_switch(self) -> None:
        with self._db:
            self._db.execute("DELETE FROM kv WHERE key = 'kill_switch'")

    # ---- daily equity anchor ----
    def day_start_equity(self, equity: float, now: datetime | None = None) -> float:
        """Store the first equity seen on each UTC day and return it."""
        day = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
        key = f"day_start_equity:{day}"
        stored = self._get(key)
        if stored is None:
            self._set(key, repr(float(equity)))
            return float(equity)
        return float(stored)

    # ---- decisions ----
    def log_decision(
        self,
        signal: dict[str, Any],
        decision: dict[str, Any],
        order_result: dict[str, Any] | None = None,
        ts: str | None = None,
    ) -> int:
        with self._db:
            cur = self._db.execute(
                "INSERT INTO decisions (ts, symbol, status, signal, decision, order_result) VALUES (?,?,?,?,?,?)",
                (
                    ts or _now(),
                    decision.get("symbol", signal.get("symbol", "")),
                    decision.get("status", ""),
                    json.dumps(signal),
                    json.dumps(decision, default=str),
                    json.dumps(order_result) if order_result is not None else None,
                ),
            )
        return int(cur.lastrowid or 0)

    def recent_decisions(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT id, ts, symbol, status, signal, decision, order_result FROM decisions ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {
                "id": r[0],
                "ts": r[1],
                "symbol": r[2],
                "status": r[3],
                "signal": json.loads(r[4]),
                "decision": json.loads(r[5]),
                "order_result": json.loads(r[6]) if r[6] else None,
            }
            for r in rows
        ]

    # ---- status snapshots (feed the dashboard; written by the trading process) ----
    def write_snapshot(self, payload: dict[str, Any], ts: str | None = None) -> None:
        account = payload["account"]
        with self._db:
            self._db.execute(
                "INSERT INTO snapshots (ts, equity, balance, heat_pct, payload) VALUES (?,?,?,?,?)",
                (
                    ts or _now(),
                    float(account["equity"]),
                    float(account["balance"]),
                    float(payload["portfolio"]["heat_pct"]),
                    json.dumps(payload, default=str),
                ),
            )

    def latest_snapshot(self) -> dict[str, Any] | None:
        row = self._db.execute("SELECT ts, payload FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return None
        return {"ts": row[0], **json.loads(row[1])}

    def equity_history(self, since: str | None = None, max_points: int = 2000) -> list[dict[str, Any]]:
        """Equity/balance points, oldest first, thinned evenly to at most `max_points`."""
        rows = self._db.execute(
            "SELECT ts, equity, balance, heat_pct FROM snapshots WHERE ts >= ? ORDER BY id",
            (since or "",),
        ).fetchall()
        step = max(1, -(-len(rows) // max_points))
        picked = rows[::step]
        if rows and picked[-1] is not rows[-1]:
            picked.append(rows[-1])
        return [{"ts": r[0], "equity": r[1], "balance": r[2], "heat_pct": r[3]} for r in picked]

    def prune_snapshots(self, keep_days: int = 90) -> None:
        with self._db:
            self._db.execute("DELETE FROM snapshots WHERE ts < strftime('%Y-%m-%dT%H:%M:%S', 'now', ?)", (f"-{int(keep_days)} days",))
