"""MCP server exposing the trading service to an AI client.

Design rule: the AI gets tools to READ the market and to PROPOSE trades. There is
no tool that accepts a lot size, and none that releases the kill switch. Every
proposal goes through the deterministic risk engine before anything is sent.

Run (Windows, MT5 terminal open):  ea-mcp --config config/settings.toml
"""

from __future__ import annotations

import argparse
from typing import Any

from mcp.server.mcpserver import MCPServer

from ea.llm.prompts import MCP_PROMPT, build_user_prompt
from ea.llm.schema import parse_signals
from ea.service import TradingService

INSTRUCTIONS = (
    "Tools for a discretionary AI trader on MetaTrader 5. Read data with get_market_snapshot "
    "and get_portfolio_risk, then propose trades with submit_trade_signal. Position size is "
    "computed by the risk engine; you cannot set it. Rejections explain which limit was hit."
)


def build_server(service: TradingService) -> MCPServer:
    server = MCPServer(name="ea-mt5", instructions=INSTRUCTIONS)

    @server.tool()
    def get_account_status() -> dict[str, Any]:
        """Balance, equity, today's P&L, kill switch state and whether dry-run is on."""
        return service.account_status()

    @server.tool()
    def get_market_snapshot(symbols: list[str] | None = None) -> str:
        """Condensed M5 market data (ATR, EMAs, swings, recent bars) for the watchlist or given symbols."""
        return service.market_snapshot(symbols)

    @server.tool()
    def get_portfolio_risk() -> dict[str, Any]:
        """Open positions with their risk, total portfolio heat and net currency exposure."""
        return service.portfolio_risk()

    @server.tool()
    def submit_trade_signal(
        symbol: str,
        action: str,
        confidence: int,
        rationale: str,
        entry: float | None = None,
        stop_loss: float | None = None,
        take_profit: float | None = None,
    ) -> dict[str, Any]:
        """Propose BUY/SELL/HOLD with entry, stop_loss, take_profit and confidence (1-10).

        The risk engine validates the levels, sizes the position at the configured % risk,
        checks portfolio heat / currency exposure / correlation, and only then sends the order
        (unless dry-run is on). Do not pass a volume: sizing is not the AI's job.
        """
        parsed = parse_signals(
            {
                "symbol": symbol,
                "action": action,
                "entry": entry,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "confidence": confidence,
                "rationale": rationale,
            }
        )
        if parsed.errors:
            return {"error": "invalid signal", "details": parsed.errors}
        return service.submit_signal(parsed.signals[0])

    @server.tool()
    def close_position(ticket: int) -> dict[str, Any]:
        """Close one of this EA's positions at market (positions opened by others are refused)."""
        return service.close_position(ticket)

    @server.tool()
    def engage_kill_switch(reason: str) -> dict[str, Any] | None:
        """Stop all new trades until a human releases the switch from the CLI."""
        return service.engage_kill_switch(reason)

    @server.tool()
    def get_recent_decisions(limit: int = 10) -> list[dict[str, Any]]:
        """The journal of recent signals, risk decisions and order results."""
        return service.journal.recent_decisions(min(max(limit, 1), 100))

    @server.prompt()
    def hourly_review() -> str:
        """The hourly discretionary review prompt with live data embedded."""
        return MCP_PROMPT + "\n\n" + build_user_prompt([service.market_snapshot()], service.portfolio_summary())

    return server


def main(argv: list[str] | None = None) -> None:
    from ea.bootstrap import build_service

    parser = argparse.ArgumentParser(description="MT5 trading MCP server")
    parser.add_argument("--config", default="config/settings.toml")
    args = parser.parse_args(argv)

    service, gateway = build_service(args.config)
    try:
        build_server(service).run("stdio")
    finally:
        gateway.shutdown()


if __name__ == "__main__":
    main()
