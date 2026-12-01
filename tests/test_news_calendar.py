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
