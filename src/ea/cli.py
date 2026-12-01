"""Operator CLI for Sprint 1 checks on a demo account.

  ea-cli status                     account, kill switch, portfolio risk
  ea-cli spec EURUSD XAUUSD         contract specs as MT5 reports them
  ea-cli snapshot [SYMBOL ...]      the condensed text the LLM sees
  ea-cli submit signal.json         run a signal through the risk engine (and send if dry_run=false)
  ea-cli kill on "reason" | off     engage / release the kill switch (release is CLI-only)
  ea-cli decisions [N]              recent journal entries
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from ea.llm.schema import parse_signals


def _print(obj: object) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def main(argv: list[str] | None = None) -> int:
    from ea.bootstrap import build_service

    parser = argparse.ArgumentParser(prog="ea-cli", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="config/settings.toml")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p_spec = sub.add_parser("spec")
    p_spec.add_argument("symbols", nargs="+")
    p_snap = sub.add_parser("snapshot")
    p_snap.add_argument("symbols", nargs="*")
    p_submit = sub.add_parser("submit")
    p_submit.add_argument("file", help="JSON file with one signal or {'signals': [...]}")
    p_kill = sub.add_parser("kill")
    p_kill.add_argument("state", choices=["on", "off"])
    p_kill.add_argument("reason", nargs="?", default="manual")
    p_dec = sub.add_parser("decisions")
    p_dec.add_argument("limit", nargs="?", type=int, default=10)
    args = parser.parse_args(argv)

    service, gateway = build_service(args.config)
    try:
        if args.cmd == "status":
            _print({"account": service.account_status(), "portfolio": service.portfolio_risk()})
        elif args.cmd == "spec":
            _print([asdict(gateway.symbol_spec(s)) for s in args.symbols])
        elif args.cmd == "snapshot":
            print(service.market_snapshot(args.symbols or None))
        elif args.cmd == "submit":
            parsed = parse_signals(Path(args.file).read_text(encoding="utf-8"))
            for err in parsed.errors:
                print(f"invalid: {err}", file=sys.stderr)
            _print([service.submit_signal(s) for s in parsed.signals])
        elif args.cmd == "kill":
            if args.state == "on":
                _print(service.engage_kill_switch(args.reason))
            else:
                service.release_kill_switch()
                print("kill switch released")
        elif args.cmd == "decisions":
            _print(service.journal.recent_decisions(args.limit))
    finally:
        gateway.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
