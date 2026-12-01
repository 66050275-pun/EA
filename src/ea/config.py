"""Load settings from TOML. Credentials come from environment variables only."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from ea.risk.engine import RiskConfig


@dataclass(frozen=True)
class MT5Config:
    magic: int = 26_120_101
    deviation_points: int = 20
    allow_live: bool = False
    terminal_path: str | None = None
    # from environment: MT5_LOGIN / MT5_PASSWORD / MT5_SERVER
    login: int | None = None
    password: str | None = None
    server: str | None = None


@dataclass(frozen=True)
class TradingConfig:
    watchlist: tuple[str, ...] = ("EURUSD", "GBPUSD", "XAUUSD")
    dry_run: bool = True
    timeframe: str = "M5"
    snapshot_bars: int = 288  # 24h of M5
    raw_bars: int = 36  # raw bars shown to the LLM (3h of M5)
    correlation_timeframe: str = "H1"
    correlation_bars: int = 200


@dataclass(frozen=True)
class DashboardConfig:
    refresh_seconds: int = 15
    stale_after_seconds: int = 120  # heartbeat older than this shows a warning
    timezone: str = "Asia/Bangkok"
    decisions_limit: int = 500


@dataclass(frozen=True)
class AppConfig:
    mt5: MT5Config = field(default_factory=MT5Config)
    trading: TradingConfig = field(default_factory=TradingConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    dashboard: DashboardConfig = field(default_factory=DashboardConfig)
    journal_path: str = "data/journal.sqlite3"


def _pick(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown {cls.__name__} keys: {sorted(unknown)}")
    return data


def load_config(path: str | Path | None) -> AppConfig:
    data: dict[str, Any] = {}
    if path:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)

    mt5_data = dict(data.get("mt5", {}))
    if mt5_data.get("terminal_path") == "":
        mt5_data["terminal_path"] = None
    login = os.environ.get("MT5_LOGIN")
    mt5_data.update(
        login=int(login) if login else None,
        password=os.environ.get("MT5_PASSWORD"),
        server=os.environ.get("MT5_SERVER"),
    )

    trading_data = dict(data.get("trading", {}))
    if "watchlist" in trading_data:
        trading_data["watchlist"] = tuple(trading_data["watchlist"])

    return AppConfig(
        mt5=MT5Config(**_pick(MT5Config, mt5_data)),
        trading=TradingConfig(**_pick(TradingConfig, trading_data)),
        risk=RiskConfig(**_pick(RiskConfig, dict(data.get("risk", {})))),
        dashboard=DashboardConfig(**_pick(DashboardConfig, dict(data.get("dashboard", {})))),
        journal_path=str(data.get("journal_path", AppConfig.journal_path)),
    )
