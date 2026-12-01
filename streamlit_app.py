"""Entry point for Streamlit Community Cloud (streamlit.app).

Runs the dashboard in DEMO mode with synthetic data: the cloud cannot reach the
MT5 terminal or the journal on your VPS, and this repository is public, so real
account data must never be shown here. For the real dashboard run
`ea-dashboard --config config/settings.toml` on the VPS.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from ea.dashboard.app import main  # noqa: E402

main(demo=True)
