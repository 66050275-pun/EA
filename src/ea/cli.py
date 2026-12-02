"""Operator CLI for Sprint 1 checks on a demo account.

  ea-cli status                     account, kill switch, portfolio risk
  ea-cli spec EURUSD XAUUSD         contract specs as MT5 reports them
  ea-cli snapshot [SYMBOL ...]      the condensed text the LLM sees
  ea-cli submit signal.json         run a signal through the risk engine (and send if dry_run=false)
  ea-cli kill on "reason" | off     engage / release the kill switch (release is CLI-only)
  ea-cli decisions [N]              recent journal entries
  ea-cli monitor [--interval 30]    publish status snapshots for the dashboard (runs until Ctrl+C)
  ea-cli calendar                   economic calendar health, blackouts now, next 24h, symbol legs
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

from ea.llm.schema import parse_signals


def _print(obj: object) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def run_monitor(service, interval: float, iterations: int | None = None) -> None:
    """Heartbeat loop: one snapshot per interval; errors are logged and retried, never fatal."""
    count = 0
    last_prune = 0.0
    while iterations is None or count < iterations:
        started = time.monotonic()
        run_guard = getattr(service, "run_news_guard", None)
        if run_guard is not None:
            try:
                for act in run_guard():
                    print(f"{time.strftime('%H:%M:%S')} news guard: {act.action} #{act.ticket} {act.symbol} "
                          f"-> {act.status} ({act.message})", flush=True)
            except Exception as exc:  # the heartbeat below must still run
                print(f"{time.strftime('%H:%M:%S')} news guard failed: {exc}", file=sys.stderr, flush=True)
        try:
            snap = service.publish_status()
            acct = snap["account"]
            print(f"{time.strftime('%H:%M:%S')} equity {acct['equity']:.2f} heat {snap['portfolio']['heat_pct']}%", flush=True)
            if started - last_prune > 86_400:
                service.journal.prune_snapshots()
                last_prune = started
        except Exception as exc:  # keep the heartbeat alive across MT5 hiccups
            print(f"{time.strftime('%H:%M:%S')} snapshot failed: {exc}", file=sys.stderr, flush=True)
        count += 1
        if iterations is None or count < iterations:
            time.sleep(max(0.0, interval - (time.monotonic() - started)))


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
    sub.add_parser("calendar")
    p_mon = sub.add_parser("monitor")
    p_mon.add_argument("--interval", type=float, default=30.0, help="seconds between snapshots")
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
        elif args.cmd == "calendar":
            _print(service.calendar_report())
        elif args.cmd == "monitor":
            run_monitor(service, args.interval)
    finally:
        gateway.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
