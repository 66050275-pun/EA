from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest  # noqa: E402

from ea.dashboard import data as D  # noqa: E402
from ea.journal import Journal  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "src" / "ea" / "dashboard" / "app.py")


def snapshot(equity=10_100.0, heat=1.5, exposure=None, positions=None):
    return {
        "account": {"login": 1, "is_demo": True, "currency": "USD", "balance": 10_000.0, "equity": equity,
                    "margin_free": 9_000.0, "day_start_equity": 10_000.0,
                    "day_pnl_pct": (equity - 10_000) / 100, "kill_switch": None, "dry_run": True},
        "portfolio": {"risk_base": 10_000.0, "heat_pct": heat, "max_heat_pct": 3.0,
                      "exposure_pct": exposure or {}, "max_exposure_pct": 2.0, "positions": []},
        "positions": positions or [],
        "limits": {"max_heat_pct": 3.0, "max_exposure_pct": 2.0, "max_daily_loss_pct": 3.0, "max_open_positions": 3},
        "watchlist": ["EURUSD"],
    }


# ---------------------------------------------------------------- pure data helpers
def test_usage_levels():
    assert D.usage_level(1.0, 3.0) is D.GOOD
    assert D.usage_level(2.1, 3.0) is D.WARN
    assert D.usage_level(3.0, 3.0) is D.CRIT
    assert D.usage_level(None, 3.0) is D.UNKNOWN


def test_heartbeat_age():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    assert D.heartbeat_age("2026-12-01T11:58:00+00:00", now) == 120
    assert D.heartbeat_age(None, now) is None


def test_exposure_frame_sorted_and_flags_breach():
    df = D.exposure_frame({"USD": -2.5, "EUR": 1.0, "JPY": 0.0}, 2.0)
    assert list(df["name"]) == ["USD", "EUR"]
    assert df.loc[0, "breach"] and not df.loc[1, "breach"]
    assert df.loc[0, "direction"] == "Short" and df.loc[0, "label"] == "-2.50%"


def test_decisions_and_rejection_counts():
    j = Journal(":memory:")
    j.log_decision({"symbol": "EURUSD", "action": "BUY", "confidence": 5, "rationale": "x"},
                   {"status": "REJECTED", "symbol": "EURUSD", "volume": 0.0,
                    "rejections": [{"code": "CONFIDENCE", "message": "low"}, {"code": "SPREAD", "message": "wide"}]})
    j.log_decision({"symbol": "GBPUSD", "action": "SELL", "confidence": 8},
                   {"status": "APPROVED", "symbol": "GBPUSD", "volume": 0.4, "risk_pct": 1.0, "rejections": []},
                   {"ok": True, "ticket": 77})
    df = D.decisions_frame(j.recent_decisions(), "Asia/Bangkok")
    assert list(df["status"]) == ["APPROVED", "REJECTED"]
    assert df.loc[0, "order"] == "✓ #77"
    assert df["volume"].isna().iloc[1]  # 0 lot shows blank, not 0.00
    rc = D.rejection_counts(df)
    assert set(rc["code"]) == {"CONFIDENCE", "SPREAD"}


def test_equity_history_thinning_and_range():
    j = Journal(":memory:")
    base = datetime(2026, 11, 1, tzinfo=timezone.utc)
    for i in range(50):
        j.write_snapshot(snapshot(equity=10_000 + i), ts=(base + timedelta(hours=i)).isoformat())
    full = j.equity_history(max_points=10)
    assert len(full) <= 11 and full[-1]["equity"] == 10_049  # latest point always kept
    since = (base + timedelta(hours=40)).isoformat()
    assert len(j.equity_history(since=since)) == 10
    df = D.equity_frame(full, "Asia/Bangkok")
    assert set(df["series"]) == {"Equity", "Balance"}


# ---------------------------------------------------------------- the Streamlit page
@pytest.fixture
def app(tmp_path, monkeypatch):
    journal = tmp_path / "j.sqlite3"
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(f'journal_path = "{journal.as_posix()}"\n')
    monkeypatch.setenv("EA_CONFIG", str(cfg))
    return Journal(journal)


def test_page_renders_empty_journal(app):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert any("ea-cli monitor" in i.value for i in at.info)


def test_page_renders_with_data_and_flags_stale_heartbeat(app):
    old = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="seconds")
    app.write_snapshot(snapshot(exposure={"USD": -2.4, "EUR": 1.2}), ts=old)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert any("Equity" in m.label for m in at.metric)
    assert any("ไม่ได้รับ snapshot ใหม่" in w.value for w in at.warning)
    assert any("USD" in w.value and "เกินเพดาน" in w.value for w in at.warning)


def test_kill_switch_from_dashboard_requires_confirmation(app):
    app.write_snapshot(snapshot())
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.text_input[0].input("NFP")
    at.button[0].click().run()  # not confirmed yet
    assert app.kill_switch() is None
    at.checkbox[0].check()
    at.button[0].click().run()
    assert not at.exception
    ks = app.kill_switch()
    assert ks and ks["reason"] == "dashboard: NFP"
    # release is not offered in the UI
    assert not any("release" in b.label.lower() or "ปลด" in b.label for b in at.button)


def test_cloud_entry_point_runs_demo_mode():
    entry = str(Path(__file__).resolve().parents[1] / "streamlit_app.py")
    at = AppTest.from_file(entry, default_timeout=30).run()
    assert not at.exception
    assert any("โหมดสาธิต" in i.value for i in at.info)
    assert any("Equity" in m.label for m in at.metric)
    # demo-only release exists after engaging, and works
    at.text_input[0].input("test")
    at.checkbox[0].check()
    at.button[0].click().run()
    release = [b for b in at.button if "โหมดสาธิต" in b.label]
    assert release
    release[0].click().run()
    assert not any("Kill switch เปิดอยู่" in e.value for e in at.error)


def test_demo_tick_appends_fresh_snapshot():
    from ea.dashboard import demo

    j = Journal(":memory:")
    demo.seed(j, now=datetime(2026, 12, 1, tzinfo=timezone.utc), days=1)
    n = len(j.equity_history())
    assert demo.tick(j, now=datetime(2026, 12, 1, 0, 1, tzinfo=timezone.utc))
    assert not demo.tick(j, now=datetime(2026, 12, 1, 0, 1, 5, tzinfo=timezone.utc))  # too soon
    assert len(j.equity_history()) == n + 1
    assert len(j.recent_decisions(100)) == 60
