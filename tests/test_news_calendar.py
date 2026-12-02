from datetime import datetime, timezone

from ea.config import load_config
from ea.news.models import CalendarEvent


def test_news_config_defaults_and_example_file():
    cfg = load_config("config/settings.example.toml")
    n = cfg.news
    assert n.enabled and n.calendar_unavailable_policy == "block"
    assert (n.blackout_before_min, n.blackout_after_min, n.pre_news_action_min) == (30, 30, 10)
    assert n.pre_news_losing_action == "close" and n.untimed_event_policy == "inform"
    assert tuple(n.blackout_impacts) == ("high",) and tuple(n.context_impacts) == ("high", "medium")
    assert n.forexfactory_url == "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    assert (n.mt5_stale_after_minutes, n.ff_refresh_minutes) == (10, 60)
    assert (n.context_ahead_hours, n.context_released_hours) == (4, 2)


def test_news_config_defaults_without_file():
    n = load_config(None).news
    assert n.enabled and n.pre_news_action_min == 10 and n.mt5_calendar_path == ""


def test_calendar_event_round_trips_through_dict():
    ev = CalendarEvent("mt5:1", "mt5", datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc), "USD",
                       "Nonfarm Payrolls", "high", "180K", "150K", None, True, None)
    d = ev.to_dict()
    assert d["time_utc"] == "2026-12-04T13:30:00+00:00"
    assert CalendarEvent.from_dict(d) == ev


# ---------------------------------------------------------------- CalendarService (Task 3)
from dataclasses import replace as _replace  # noqa: E402
from datetime import timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from ea.config import NewsConfig  # noqa: E402
from ea.news.calendar import CalendarService, parse_number  # noqa: E402
from ea.news.models import CalendarSnapshot  # noqa: E402
from ea.news.sources import MT5FileCalendar  # noqa: E402

UTC = timezone.utc
T = datetime(2026, 12, 4, 13, 30, tzinfo=UTC)  # NFP release
FIXTURE = Path(__file__).parent / "fixtures" / "mt5_calendar.json"


def ev(uid, t, cur="USD", title="Nonfarm Payrolls", impact="high", known=True, **kw):
    base = dict(forecast=None, previous=None, actual=None, effect=None)
    base.update(kw)
    return CalendarEvent(uid, "mt5", t, cur, title, impact, base["forecast"], base["previous"],
                         base["actual"], known, base["effect"])


def snap(*events, status="ok_mt5", source="mt5"):
    return CalendarSnapshot(tuple(events), source, status, T)


class FakeSource:
    def __init__(self, events):
        self.events = events
        self.calls = 0

    def load(self, now):
        self.calls += 1
        return self.events


def service(**cfg):
    return CalendarService(_replace(NewsConfig(), **cfg), None, None)


def test_prefers_fresh_mt5_then_falls_back_then_unavailable():
    a, b = FakeSource([ev("mt5:1", T)]), FakeSource([ev("ff:1", T)])
    assert CalendarService(NewsConfig(), a, b).snapshot(T).status == "ok_mt5"
    a.events = None
    s = CalendarService(NewsConfig(), a, b).snapshot(T)
    assert (s.status, s.source_used, s.events[0].uid) == ("fallback_forexfactory", "forexfactory", "ff:1")
    b.events = None
    assert CalendarService(NewsConfig(), a, b).snapshot(T).status == "unavailable"
    assert CalendarService(NewsConfig(forexfactory_enabled=False), FakeSource(None), FakeSource([ev("x", T)])) \
        .snapshot(T).status == "unavailable"
    assert CalendarService(NewsConfig(enabled=False), a, b).snapshot(T).status == "disabled"


def test_snapshot_is_cached_for_60_seconds():
    a = FakeSource([ev("mt5:1", T)])
    svc = CalendarService(NewsConfig(), a, None)
    svc.snapshot(T)
    svc.snapshot(T + timedelta(seconds=59))
    assert a.calls == 1
    svc.snapshot(T + timedelta(seconds=61))
    assert a.calls == 2


def test_blackout_window_is_half_open():
    svc, s = service(), snap(ev("mt5:1", T))
    assert "USD" in svc.blackouts(s, T - timedelta(minutes=30), {"USD"})
    assert "USD" in svc.blackouts(s, T + timedelta(minutes=29, seconds=59), {"USD"})
    assert "USD" not in svc.blackouts(s, T + timedelta(minutes=30), {"USD"})
    assert "USD" not in svc.blackouts(s, T - timedelta(minutes=30, seconds=1), {"USD"})
    b = svc.blackouts(s, T, {"USD"})["USD"]
    assert (b.until_utc, b.event_title, b.event_time_utc) == (T + timedelta(minutes=30), "Nonfarm Payrolls", T)


def test_overlapping_events_merge_to_latest_until():
    s = snap(ev("1", T), ev("2", T, title="Unemployment Rate"), ev("3", T + timedelta(minutes=30), title="Fed Speech"))
    out = service().blackouts(s, T + timedelta(minutes=5), {"USD"})
    assert list(out) == ["USD"]
    assert out["USD"].until_utc == T + timedelta(minutes=60) and out["USD"].event_title == "Fed Speech"


def test_only_blackout_impacts_and_listed_currencies():
    s = snap(ev("1", T, impact="medium"), ev("2", T, cur="JPY"))
    assert service().blackouts(s, T, {"USD", "EUR"}) == {}
    assert "USD" in service(blackout_impacts=("high", "medium")).blackouts(s, T, {"USD"})


def test_untimed_inform_never_blocks_and_block_day_blocks_whole_utc_day():
    boj = ev("1", datetime(2026, 12, 4, 0, 0, tzinfo=UTC), cur="JPY", title="BoJ Policy Rate", known=False)
    s = snap(boj)
    assert service().blackouts(s, T, {"JPY"}) == {}
    day = service(untimed_event_policy="block_day")
    b = day.blackouts(s, datetime(2026, 12, 4, 23, 59, tzinfo=UTC), {"JPY"})["JPY"]
    assert b.until_utc == datetime(2026, 12, 5, tzinfo=UTC) and b.event_time_utc is None
    assert day.blackouts(s, datetime(2026, 12, 5, 0, 0, tzinfo=UTC), {"JPY"}) == {}


def test_untimed_events_are_never_due_for_guard():
    s = snap(ev("1", T, known=False))
    assert service().due_for_guard(s, T - timedelta(minutes=5)) == []


def test_due_for_guard_window_is_10_minutes():
    s, svc = snap(ev("1", T)), service()
    assert [e.uid for e in svc.due_for_guard(s, T - timedelta(minutes=10))] == ["1"]
    assert svc.due_for_guard(s, T - timedelta(minutes=10, seconds=1)) == []
    assert svc.due_for_guard(s, T) == []
    assert service().due_for_guard(snap(ev("1", T, impact="medium")), T - timedelta(minutes=5)) == []


def test_trading_blocked_only_when_unavailable_and_policy_block():
    unavailable = snap(status="unavailable", source=None)
    assert service().trading_blocked(unavailable)
    assert not service(calendar_unavailable_policy="allow").trading_blocked(unavailable)
    assert not service().trading_blocked(snap())
    assert not service().trading_blocked(snap(status="disabled", source=None))


def test_context_text_neutral_wording_and_mt5_effect():
    now = datetime(2026, 12, 4, 11, 30, tzinfo=UTC)
    evs = MT5FileCalendar(FIXTURE, 10_000).load(now)
    svc = service()
    txt = svc.context_text(snap(*evs), now, {"USD", "EUR", "JPY"}, "Asia/Bangkok")
    lines = txt.splitlines()
    assert lines[0] == "## Economic calendar (source: mt5, times Asia/Bangkok)"
    assert "upcoming 4h: 20:30 USD High Nonfarm Payrolls f=180K p=150K | 22:00 USD Medium ISM Services PMI f=52.1 p=51.8" in lines
    assert "released 2h: 17:00 EUR High CPI y/y a=2.4% f=2.2% (above forecast; MT5: negative for EUR)" in lines
    assert "today, time unknown: JPY High BoJ Policy Rate" in lines
    assert "beat" not in txt and "miss" not in txt
    assert "GBP" not in txt  # low impact / not listed


def test_context_text_shows_active_blackout():
    txt = service().context_text(snap(ev("1", T)), T - timedelta(minutes=10), {"USD"}, "Asia/Bangkok")
    assert "blackout now: USD until 21:00 (Nonfarm Payrolls 20:30)" in txt


def test_context_text_when_unavailable():
    txt = service().context_text(snap(status="unavailable", source=None), T, {"USD"}, "UTC")
    assert txt.splitlines() == ["## Economic calendar (source: none, times UTC)",
                                "calendar unavailable: new trades are blocked"]


@pytest.mark.parametrize("s,v", [("215K", 215e3), ("1.2M", 1.2e6), ("0.3B", 0.3e9), ("3.2%", 3.2),
                                 ("-0.1%", -0.1), ("<0.1%", 0.1), ("52.1", 52.1), ("n/a", None), (None, None)])
def test_parse_number(s, v):
    assert parse_number(s) == (pytest.approx(v) if v is not None else None)


def test_is_blocking_matches_blackout_rules():
    svc = service()
    nfp, med = ev("1", T), ev("2", T, impact="medium")
    assert svc.is_blocking(nfp, T - timedelta(minutes=30)) and not svc.is_blocking(nfp, T + timedelta(minutes=30))
    assert not svc.is_blocking(med, T)
    untimed = ev("3", datetime(2026, 12, 4, tzinfo=UTC), known=False)
    assert not svc.is_blocking(untimed, T)
    assert service(untimed_event_policy="block_day").is_blocking(untimed, T)


def test_policy_values_are_validated_and_normalised(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[news]\ncalendar_unavailable_policy = "Block"\npre_news_losing_action = "CLOSE"\n'
                 'untimed_event_policy = "Block_Day"\n')
    n = load_config(p).news
    assert (n.calendar_unavailable_policy, n.pre_news_losing_action, n.untimed_event_policy) == \
        ("block", "close", "block_day")
    for bad in ('calendar_unavailable_policy = "blocked"', 'pre_news_losing_action = "exit"',
                'untimed_event_policy = "block-day"'):
        p.write_text(f"[news]\n{bad}\n")
        with pytest.raises(ValueError, match="must be one of"):
            load_config(p)


def test_snapshot_carries_mt5_fallback_reason():
    class Mt5:
        last_error = "stale: file is 15 min old"

        def load(self, now):
            return None

    snap_ = CalendarService(NewsConfig(), Mt5(), FakeSource([ev("ff:1", T)])).snapshot(T)
    assert snap_.status == "fallback_forexfactory" and snap_.detail == "MT5: stale: file is 15 min old"
