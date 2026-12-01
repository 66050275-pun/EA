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
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Journal:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.executescript(_SCHEMA)

    def _get(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set(self, key: str, value: str) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, value))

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
        self, signal: dict[str, Any], decision: dict[str, Any], order_result: dict[str, Any] | None = None
    ) -> int:
        with self._db:
            cur = self._db.execute(
                "INSERT INTO decisions (ts, symbol, status, signal, decision, order_result) VALUES (?,?,?,?,?,?)",
                (
                    _now(),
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
