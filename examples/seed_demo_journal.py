"""Fill a journal file with synthetic data to preview the dashboard without MT5.

    python examples/seed_demo_journal.py data/demo.sqlite3

All numbers are made up. Do not point this at your real journal.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ea.dashboard.demo import seed  # noqa: E402
from ea.journal import Journal  # noqa: E402

if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "data/demo.sqlite3"
    if Path(path).exists():
        sys.exit(f"{path} already exists; pick a new file")
    seed(Journal(path))
    print(f"demo journal written to {path}")
