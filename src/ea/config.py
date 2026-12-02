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
class NewsConfig:
    enabled: bool = True
    mt5_calendar_path: str = ""  # empty = %APPDATA%\MetaQuotes\Terminal\Common\Files\ea_calendar.json
    mt5_stale_after_minutes: int = 10
    forexfactory_url: str = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    forexfactory_enabled: bool = True
    ff_refresh_minutes: int = 60
    calendar_unavailable_policy: str = "block"  # block | allow
    blackout_impacts: tuple[str, ...] = ("high",)
    blackout_before_min: int = 30
    blackout_after_min: int = 30
    pre_news_action_min: int = 10
    pre_news_losing_action: str = "close"  # close | keep
    untimed_event_policy: str = "inform"  # inform | block_day
    context_impacts: tuple[str, ...] = ("high", "medium")
    context_ahead_hours: int = 4
    context_released_hours: int = 2


EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class AIConfig:
    """Hourly AI worker (Claude via the maxplus relay). The key itself is read from the
    environment variable named by `api_key_env`, never from this file."""

    enabled: bool = True
    base_url: str = "https://api.maxplus-ai.cc/claude-native"
    api_key_env: str = "MAXPLUS_API_KEY"
    model: str = "claude-opus-5-5"
    effort: str = "medium"  # low | medium | high | xhigh | max
    max_tokens: int = 16000
    timeout_seconds: int = 300
    max_retries: int = 0  # a retried timeout may be billed twice; a missed hour just waits for the next
    structured_output: bool = True
    refusal_fallback: bool = True
    prompt_cache: bool = True
    minute_offset: int = 1
    market_stale_minutes: int = 10
    trade_weekends: bool = False


@dataclass(frozen=True)
class AppConfig:
    mt5: MT5Config = field(default_factory=MT5Config)
    trading: TradingConfig = field(default_factory=TradingConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    dashboard: DashboardConfig = field(default_factory=DashboardConfig)
    news: NewsConfig = field(default_factory=NewsConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    journal_path: str = "data/journal.sqlite3"


_NEWS_CHOICES = {
    "calendar_unavailable_policy": {"block", "allow"},
    "pre_news_losing_action": {"close", "keep"},
    "untimed_event_policy": {"inform", "block_day"},
}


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

    news_data = dict(data.get("news", {}))
    for key in ("blackout_impacts", "context_impacts"):
        if key in news_data:
            news_data[key] = tuple(str(v).lower() for v in news_data[key])
    for key, allowed in _NEWS_CHOICES.items():
        if key in news_data:
            value = str(news_data[key]).strip().lower()
            if value not in allowed:
                # a typo must not silently fall back to the permissive behaviour
                raise ValueError(f"[news] {key} must be one of {sorted(allowed)}, got {news_data[key]!r}")
            news_data[key] = value

    ai_data = dict(data.get("ai", {}))
    if "effort" in ai_data:
        effort = str(ai_data["effort"]).strip().lower()
        if effort not in EFFORT_LEVELS:
            raise ValueError(f"[ai] effort must be one of {list(EFFORT_LEVELS)}, got {ai_data['effort']!r}")
        ai_data["effort"] = effort

    return AppConfig(
        mt5=MT5Config(**_pick(MT5Config, mt5_data)),
        trading=TradingConfig(**_pick(TradingConfig, trading_data)),
        risk=RiskConfig(**_pick(RiskConfig, dict(data.get("risk", {})))),
        dashboard=DashboardConfig(**_pick(DashboardConfig, dict(data.get("dashboard", {})))),
        news=NewsConfig(**_pick(NewsConfig, news_data)),
        ai=AIConfig(**_pick(AIConfig, ai_data)),
        journal_path=str(data.get("journal_path", AppConfig.journal_path)),
    )
