"""Build a connected TradingService from a config file."""

from __future__ import annotations

import os
from pathlib import Path

from ea.config import AppConfig, load_config
from ea.gateway.mt5 import MT5Gateway
from ea.journal import Journal
from ea.news.calendar import CalendarService
from ea.news.sources import ForexFactoryCalendar, MT5FileCalendar, default_mt5_calendar_path
from ea.service import TradingService
from ea.worker import AIWorker


def build_ai_worker(cfg: AppConfig, service: TradingService) -> AIWorker:
    """The key is read from the environment only; without it the worker runs with no AI cycle."""
    key = os.environ.get(cfg.ai.api_key_env) or None
    llm = None
    unavailable = None
    if cfg.ai.enabled and key:
        from ea.llm.client import AnthropicLLM

        try:
            llm = AnthropicLLM(cfg.ai, key)
        except ImportError:  # keep the news guard and heartbeat running without the AI cycle
            unavailable = 'anthropic SDK not installed: pip install -e ".[ai]"'
    return AIWorker(service, llm, cfg.ai, cfg.risk, api_key_present=key is not None,
                    unavailable_reason=unavailable)


def build_calendar(cfg: AppConfig) -> CalendarService | None:
    news = cfg.news
    if not news.enabled:
        return None
    mt5_path = Path(news.mt5_calendar_path) if news.mt5_calendar_path else default_mt5_calendar_path()
    mt5 = MT5FileCalendar(mt5_path, news.mt5_stale_after_minutes) if mt5_path else None
    ff = None
    if news.forexfactory_enabled:
        cache = Path(cfg.journal_path).parent / "ff_calendar_cache.json"
        ff = ForexFactoryCalendar(news.forexfactory_url, cache, news.ff_refresh_minutes)
    return CalendarService(news, mt5, ff)


def build_service(config_path: str | None) -> tuple[TradingService, MT5Gateway]:
    cfg = load_config(config_path)
    gateway = MT5Gateway(
        magic=cfg.mt5.magic,
        deviation_points=cfg.mt5.deviation_points,
        allow_live=cfg.mt5.allow_live,
        terminal_path=cfg.mt5.terminal_path,
        login=cfg.mt5.login,
        password=cfg.mt5.password,
        server=cfg.mt5.server,
    )
    gateway.connect()
    service = TradingService(
        gateway,
        cfg.risk,
        cfg.trading,
        Journal(cfg.journal_path),
        calendar=build_calendar(cfg),
        news=cfg.news,
        display_tz=cfg.dashboard.timezone,
    )
    return service, gateway
