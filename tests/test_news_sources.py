import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ea.news.sources import ForexFactoryCalendar, MT5FileCalendar, default_mt5_calendar_path

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 4, 12, 5, tzinfo=timezone.utc)
UTC = timezone.utc


@pytest.fixture
def mt5_file(tmp_path):
    p = tmp_path / "ea_calendar.json"
    shutil.copy(FIX / "mt5_calendar.json", p)
    return p


def test_mt5_fixture_parses(mt5_file):
    evs = MT5FileCalendar(mt5_file, 10).load(NOW)
    nfp = next(e for e in evs if e.title == "Nonfarm Payrolls")
    assert nfp.uid == "mt5:101" and nfp.source == "mt5" and nfp.currency == "USD"
    assert nfp.time_utc == datetime(2026, 12, 4, 13, 30, tzinfo=UTC) and nfp.time_known
    assert (nfp.impact, nfp.forecast, nfp.previous, nfp.actual, nfp.effect) == ("high", "180K", "150K", None, None)
    cpi = next(e for e in evs if e.uid == "mt5:103")
    assert (cpi.actual, cpi.effect) == ("2.4%", "negative")


def test_mt5_stale_file_returns_none(mt5_file):
    assert MT5FileCalendar(mt5_file, 10).load(NOW + timedelta(minutes=11)) is None


def test_mt5_fresh_but_empty_returns_none(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"generated_utc": "2026-12-04T12:01:00Z", "server_offset_sec": 0, "events": []}))
    assert MT5FileCalendar(p, 10).load(NOW) is None


def test_mt5_fresh_with_only_past_events_returns_none(tmp_path):
    data = json.loads((FIX / "mt5_calendar.json").read_text())
    data["events"] = [e for e in data["events"] if e["id"] == 103]  # released earlier today
    p = tmp_path / "c.json"
    p.write_text(json.dumps(data))
    assert MT5FileCalendar(p, 10).load(NOW) is None


def test_mt5_truncated_json_returns_none(tmp_path):
    p = tmp_path / "c.json"
    p.write_bytes((FIX / "mt5_calendar.json").read_bytes()[:40])
    assert MT5FileCalendar(p, 10).load(NOW) is None


def test_mt5_missing_file_returns_none(tmp_path):
    assert MT5FileCalendar(tmp_path / "nope.json", 10).load(NOW) is None


def test_mt5_untimed_event(mt5_file):
    boj = next(e for e in MT5FileCalendar(mt5_file, 10).load(NOW) if e.uid == "mt5:104")
    assert not boj.time_known


def test_default_mt5_path(monkeypatch):
    monkeypatch.setenv("APPDATA", "/x/AppData/Roaming")
    assert default_mt5_calendar_path() == Path("/x/AppData/Roaming/MetaQuotes/Terminal/Common/Files/ea_calendar.json")
    monkeypatch.delenv("APPDATA")
    assert default_mt5_calendar_path() is None


class Fetch:
    def __init__(self, payload: bytes | None = None, fail: bool = False):
        self.payload = payload if payload is not None else (FIX / "ff_calendar.json").read_bytes()
        self.fail = fail
        self.calls = 0

    def __call__(self, url):
        self.calls += 1
        if self.fail:
            raise OSError("network down")
        return self.payload


def test_ff_parses_offset_to_utc(tmp_path):
    evs = ForexFactoryCalendar("u", tmp_path / "cache.json", 60, fetch=Fetch()).load(NOW)
    nfp = next(e for e in evs if e.title == "Nonfarm Payrolls")
    assert nfp.time_utc == datetime(2026, 12, 4, 13, 30, tzinfo=UTC)
    assert nfp.source == "forexfactory" and nfp.uid.startswith("ff:") and len(nfp.uid) == 15
    assert (nfp.impact, nfp.actual, nfp.effect, nfp.time_known) == ("high", None, None, True)
    ism = next(e for e in evs if e.title == "ISM Services PMI")
    assert ism.impact == "medium" and ism.forecast == "52.1"


def test_ff_midnight_and_tentative_are_untimed(tmp_path):
    evs = {e.title: e for e in ForexFactoryCalendar("u", tmp_path / "c.json", 60, fetch=Fetch()).load(NOW)}
    assert not evs["BOJ Policy Rate"].time_known
    assert not evs["ECB President Lagarde Speaks (Tentative)"].time_known
    assert evs["ECB President Lagarde Speaks (Tentative)"].forecast is None  # "" -> None


def test_ff_uses_cache_within_refresh(tmp_path):
    fetch = Fetch()
    cal = ForexFactoryCalendar("u", tmp_path / "c.json", 60, fetch=fetch)
    assert cal.load(NOW)
    assert ForexFactoryCalendar("u", tmp_path / "c.json", 60, fetch=fetch).load(NOW + timedelta(minutes=5))
    assert fetch.calls == 1
    assert cal.load(NOW + timedelta(minutes=61))
    assert fetch.calls == 2


def test_ff_fetch_failure_uses_same_week_cache(tmp_path):
    ForexFactoryCalendar("u", tmp_path / "c.json", 60, fetch=Fetch()).load(NOW)
    down = ForexFactoryCalendar("u", tmp_path / "c.json", 60, fetch=Fetch(fail=True))
    assert down.load(NOW + timedelta(hours=3))  # same ISO week
    assert down.load(NOW + timedelta(days=7)) is None  # next week: cache too old


def test_ff_fetch_failure_without_cache_returns_none(tmp_path):
    assert ForexFactoryCalendar("u", tmp_path / "c.json", 60, fetch=Fetch(fail=True)).load(NOW) is None


def test_ff_garbage_response_returns_none(tmp_path):
    assert ForexFactoryCalendar("u", tmp_path / "c.json", 60, fetch=Fetch(payload=b"<html>")).load(NOW) is None


def test_mql5_exporter_writes_every_key_of_the_fixture_contract():
    """The MQL5 service can't be compiled here; at least pin its JSON keys to the fixture."""
    src = (Path(__file__).parents[1] / "mql5" / "EA_CalendarExport.mq5").read_text()
    data = json.loads((FIX / "mt5_calendar.json").read_text())
    keys = set(data) | set(data["events"][0])
    missing = [k for k in sorted(keys) if f'\\"{k}\\"' not in src]
    assert missing == []
    for value in ('"datetime"', '"date"', '"notime"', '"tentative"', '"high"', '"medium"', '"low"',
                  '\\"positive\\"', '\\"negative\\"', "FILE_COMMON", "#property service"):
        assert value in src


# ---------------------------------------------------------------- final-review fixes
def test_mql5_uses_bool_calendar_value_history_and_writes_utf8():
    src = (Path(__file__).parents[1] / "mql5" / "EA_CalendarExport.mq5").read_text()
    assert "int n = CalendarValueHistory" not in src  # it returns bool, not a count
    assert "ArraySize(values)" in src
    assert "CP_UTF8" in src and "FILE_BIN" in src


def test_mt5_non_utf8_file_still_loads(tmp_path):
    data = json.loads((FIX / "mt5_calendar.json").read_text())
    data["events"][0]["title"] = "การจ้างงานนอกภาคเกษตร"
    p = tmp_path / "c.json"
    p.write_bytes(json.dumps(data, ensure_ascii=False).encode("cp874"))  # Thai-language terminal, ANSI file
    evs = MT5FileCalendar(p, 10).load(NOW)
    assert evs and evs[0].uid == "mt5:101" and evs[0].currency == "USD"


def test_mt5_untimed_event_uses_server_local_date(mt5_file):
    boj = next(e for e in MT5FileCalendar(mt5_file, 10).load(NOW) if e.uid == "mt5:104")
    assert boj.time_utc == datetime(2026, 12, 4, tzinfo=UTC)  # not 2026-12-03T22:00Z


def test_ff_untimed_event_keeps_its_feed_date(tmp_path):
    evs = {e.title: e for e in ForexFactoryCalendar("u", tmp_path / "c.json", 60, fetch=Fetch()).load(NOW)}
    assert evs["BOJ Policy Rate"].time_utc == datetime(2026, 12, 4, tzinfo=UTC)


def test_ff_empty_feed_counts_as_unavailable(tmp_path):
    assert ForexFactoryCalendar("u", tmp_path / "c.json", 60, fetch=Fetch(payload=b"[]")).load(NOW) is None
