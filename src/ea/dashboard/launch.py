"""`ea-dashboard` entry point: runs Streamlit headless, bound to localhost only.

Expose it remotely through Cloudflare Tunnel + Cloudflare Access, never by
opening a public port.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ea-dashboard")
    parser.add_argument("--config", default="config/settings.toml")
    parser.add_argument("--port", type=int, default=8501)
    parser.add_argument("--address", default="127.0.0.1")
    args = parser.parse_args(argv)

    from streamlit.web import cli as stcli

    app = Path(__file__).with_name("app.py")
    sys.argv = [
        "streamlit",
        "run",
        str(app),
        "--server.headless=true",
        f"--server.address={args.address}",
        f"--server.port={args.port}",
        "--browser.gatherUsageStats=false",
        "--",
        "--config",
        str(Path(args.config).resolve()),
    ]
    sys.exit(stcli.main())


if __name__ == "__main__":
    main()
