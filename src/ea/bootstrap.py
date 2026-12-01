"""Build a connected TradingService from a config file."""

from __future__ import annotations

from ea.config import load_config
from ea.gateway.mt5 import MT5Gateway
from ea.journal import Journal
from ea.service import TradingService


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
    service = TradingService(gateway, cfg.risk, cfg.trading, Journal(cfg.journal_path))
    return service, gateway
