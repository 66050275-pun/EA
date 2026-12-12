import json

import pytest

from ea.config import load_config
from ea.llm.schema import STRICT_SIGNAL_SCHEMA


# ---------------------------------------------------------------- Task 1: config + strict schema
def test_ai_config_defaults_and_example_file():
    a = load_config("config/settings.example.toml").ai
    assert (a.model, a.effort, a.max_retries, a.timeout_seconds, a.minute_offset) == ("claude-opus-5-5", "medium", 0, 300, 1)
    assert a.base_url == "https://api.maxplus-ai.cc/claude-native" and a.api_key_env == "MAXPLUS_API_KEY"
    assert a.structured_output and a.refusal_fallback and a.prompt_cache and not a.trade_weekends
    assert a.market_stale_minutes == 10 and a.max_tokens == 16000 and load_config(None).ai.enabled


def test_ai_effort_validated(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[ai]\neffort = "High"\n')
    assert load_config(p).ai.effort == "high"
    p.write_text('[ai]\neffort = "extreme"\n')
    with pytest.raises(ValueError, match="must be one of"):
        load_config(p)


def test_ai_config_rejects_unknown_keys(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[ai]\napi_key = "ccsk-should-not-be-here"\n')
    with pytest.raises(ValueError, match="unknown AIConfig keys"):
        load_config(p)


def test_strict_schema_is_closed_and_has_no_bounds():
    def walk(node):
        if isinstance(node, dict):
            if "properties" in node:
                assert node.get("additionalProperties") is False
                assert sorted(node["required"]) == sorted(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(STRICT_SIGNAL_SCHEMA)
    text = json.dumps(STRICT_SIGNAL_SCHEMA)
    assert "minimum" not in text and "maximum" not in text
    item = STRICT_SIGNAL_SCHEMA["properties"]["signals"]["items"]["properties"]
    assert set(item) == {"symbol", "action", "entry", "stop_loss", "take_profit", "confidence", "rationale"}
    assert item["entry"]["type"] == ["number", "null"] and item["action"]["enum"] == ["BUY", "SELL", "HOLD"]


# ---------------------------------------------------------------- Task 3: AI cycle
from dataclasses import replace  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

from ea.config import AIConfig, NewsConfig, TradingConfig  # noqa: E402
from ea.journal import Journal  # noqa: E402
from ea.llm.client import LLMResult, LLMUsage  # noqa: E402
from ea.models import Side  # noqa: E402
from ea.news.calendar import CalendarService  # noqa: E402
from ea.news.models import CalendarEvent  # noqa: E402
from ea.risk.engine import RiskConfig  # noqa: E402
from ea.service import TradingService  # noqa: E402
from ea.worker import AIWorker, CycleResult, MarketWatch, Prepared  # noqa: E402
from fakes import SPECS, TICKS, FakeGateway  # noqa: E402

NOW = datetime(2026, 12, 3, 10, 1, tzinfo=timezone.utc)  # a Thursday
WATCH = ("EURUSD", "GBPUSD", "XAUUSD")
GOOD = ('{"signals": [{"symbol": "EURUSD", "action": "BUY", "entry": 1.1, "stop_loss": 1.098, '
        '"take_profit": 1.104, "confidence": 7, "rationale": "bos"}]}')


def result(text=GOOD, stop_reason="end_turn"):
    return LLMResult(text, stop_reason, "claude-opus-5-5", "req_1", LLMUsage(1000, 200, 800, 0),
                     stop_reason == "refusal", False)


class FakeLLM:
    def __init__(self, outcome=None):
        self.outcome = outcome if outcome is not None else result()
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome

    def list_models(self):
        return ["claude-opus-5-5"]


class OpenWatch(MarketWatch):
    """Markets known to be open (prices already seen moving)."""

    def is_open(self, symbol, now, stale_minutes):
        return True

    def warming_up(self, now, stale_minutes):
        return False


def make(llm=None, gw=None, calendar=None, cfg=None, watch=None, key=True, clock=NOW):
    gw = gw or FakeGateway()
    svc = TradingService(gw, RiskConfig(), TradingConfig(watchlist=WATCH, dry_run=True), Journal(":memory:"),
                         calendar=calendar, clock=lambda: clock)
    llm = llm if llm is not None else FakeLLM()
    worker = AIWorker(svc, llm, cfg or AIConfig(), RiskConfig(), watch=watch or OpenWatch(), api_key_present=key)
    return worker, svc, gw, llm


def cycle(worker, now=NOW):
    res = worker.run_cycle(now)
    worker.record(res, now)
    return res


def _weekend(w, svc, gw):
    return datetime(2026, 12, 5, 10, 1, tzinfo=timezone.utc)


def _kill(w, svc, gw):
    svc.journal.engage_kill_switch("test")


def _daily_loss(w, svc, gw):
    svc.account_status()  # anchors day-start equity 10,000
    gw.set_equity(9_650.0)


def _full(w, svc, gw):
    for sym, px, sl in (("EURUSD", 1.1, 1.098), ("GBPUSD", 1.27, 1.268), ("XAUUSD", 2400.0, 2390.0)):
        gw.add_position(sym, Side.BUY, 0.01, px, sl=sl)


def _naked(w, svc, gw):
    gw.add_position("EURUSD", Side.BUY, 0.01, 1.1, sl=None)


def _closed(w, svc, gw):
    w.watch = MarketWatch()  # nothing observed moving


@pytest.mark.parametrize("setup, reason", [
    (_weekend, "weekend"),
    (_kill, "kill switch"),
    (_daily_loss, "daily loss limit"),
    (_full, "portfolio full"),
    (_naked, "position without SL"),
    (_closed, "no tradeable symbols (market closed)"),
])
def test_skips_never_call_the_llm(setup, reason):
    w, svc, gw, llm = make()
    when = setup(w, svc, gw) or NOW
    res = cycle(w, when)
    assert (res.status, res.reason) == ("SKIPPED", reason) and llm.calls == []
    assert svc.journal.recent_decisions()[0]["signal"]["action"] == "AI_CYCLE"


def test_news_blackout_skip():
    class Src:
        def load(self, now):
            return [CalendarEvent("mt5:1", "mt5", NOW + timedelta(minutes=20), "USD", "NFP", "high",
                                  None, None, None, True, None)]

    w, svc, gw, llm = make(calendar=CalendarService(NewsConfig(), Src(), None))
    res = cycle(w)
    assert res.reason == "no tradeable symbols (news blackout or calendar unavailable)" and llm.calls == []


def test_disabled_and_no_key_write_only_latest():
    for kw, status, reason in ((dict(cfg=replace(AIConfig(), enabled=False)), "DISABLED", "ai disabled"),
                               (dict(key=False), "NO_KEY", "no api key (set MAXPLUS_API_KEY)")):
        w, svc, gw, llm = make(**kw)
        res = cycle(w)
        assert (res.status, res.reason) == (status, reason) and llm.calls == []
        assert svc.journal.recent_decisions() == []
        assert svc.journal.get_json("ai_cycle_latest")["status"] == status


def test_held_symbol_and_trade_disallowed_are_removed_from_prompt():
    class Gw(FakeGateway):
        def symbol_spec(self, symbol):
            return replace(SPECS[symbol], trade_allowed=symbol != "XAUUSD")

    gw = Gw()
    gw.add_position("EURUSD", Side.BUY, 0.01, 1.1, sl=1.098)
    w, svc, _, llm = make(gw=gw)
    prepared = w.prepare(NOW)
    assert isinstance(prepared, Prepared) and prepared.symbols == ("GBPUSD",)
    assert "## GBPUSD" in prepared.user and "## EURUSD" not in prepared.user and "## XAUUSD" not in prepared.user


def test_already_holding_everything_reason():
    gw = FakeGateway()
    w, svc, _, llm = make(gw=gw, cfg=AIConfig())
    svc.trading = replace(svc.trading, watchlist=("EURUSD",))
    gw.add_position("EURUSD", Side.BUY, 0.01, 1.1, sl=1.098)
    assert cycle(w).reason == "no tradeable symbols (already holding all symbols)"


def test_ok_cycle_submits_through_risk_engine():
    w, svc, gw, llm = make()
    res = cycle(w)
    assert (res.status, res.reason, res.signals, res.approved) == ("OK", "1 signals, 1 approved", 1, 1)
    assert gw.sent == []  # dry run
    system, user = llm.calls[0]
    assert "Output ONLY JSON" in system and "## EURUSD" in user and "## Economic calendar" not in user
    rows = svc.journal.recent_decisions()
    assert rows[0]["signal"]["action"] == "AI_CYCLE" and rows[0]["status"] == "OK"
    assert rows[1]["symbol"] == "EURUSD" and rows[1]["status"] == "APPROVED"
    latest = svc.journal.get_json("ai_cycle_latest")
    assert latest["status"] == "OK" and latest["model"] == "claude-opus-5-5" and latest["ts"].startswith("2026-12-03T10:01")


def test_out_of_list_and_duplicate_signals_dropped():
    text = ('{"signals": ['
            '{"symbol": "US30", "action": "BUY", "entry": 1, "stop_loss": 0.5, "take_profit": 2, "confidence": 9, "rationale": "x"},'
            '{"symbol": "GBPUSD", "action": "HOLD", "confidence": 3, "rationale": "range"},'
            '{"symbol": "GBPUSD", "action": "SELL", "entry": 1.27, "stop_loss": 1.272, "take_profit": 1.266, "confidence": 7, "rationale": "dup"}]}')
    w, svc, gw, llm = make(llm=FakeLLM(result(text)))
    res = cycle(w)
    assert res.status == "OK" and res.signals == 1 and res.approved == 0
    assert any("US30" in e for e in res.errors) and any("duplicate" in e for e in res.errors)


def test_prose_and_fence_wrapped_json_is_parsed():
    w, svc, gw, llm = make(llm=FakeLLM(result("Here is my analysis.\n```json\n" + GOOD + "\n```\nGood luck.")))
    assert cycle(w).approved == 1


def test_truncated_json_is_failed_invalid_output():
    reply = GOOD[:60]
    w, svc, gw, llm = make(llm=FakeLLM(result(reply, stop_reason="max_tokens")))
    res = cycle(w)
    assert (res.status, res.reason) == ("FAILED", "invalid output") and res.errors[0].startswith(reply[:50])
    assert gw.sent == [] and [r["symbol"] for r in svc.journal.recent_decisions()] == [""]


def test_refusal_is_failed():
    w, svc, gw, llm = make(llm=FakeLLM(result("", stop_reason="refusal")))
    assert (cycle(w).status, cycle(w).reason) == ("FAILED", "refusal")


def test_prepare_exception_is_failed_and_recorded():
    gw = FakeGateway()

    def boom(symbol):
        raise RuntimeError("symbol_info_tick failed")

    gw.tick = boom
    w, svc, _, llm = make(gw=gw)
    res = cycle(w)
    assert (res.status, res.reason) == ("FAILED", "RuntimeError") and llm.calls == []
    assert svc.journal.get_json("ai_cycle_latest")["status"] == "FAILED"


def test_auth_error_reason_and_no_key_leak(monkeypatch):
    monkeypatch.setenv("MAXPLUS_API_KEY", "ccsk-secret-value")

    class AuthenticationError(Exception):
        pass

    w, svc, gw, llm = make(llm=FakeLLM(AuthenticationError("invalid x-api-key ccsk-secret-value")))
    res = cycle(w)
    assert (res.status, res.reason) == ("FAILED", "AuthenticationError")
    dump = json.dumps(svc.journal.recent_decisions()) + json.dumps(svc.journal.get_json("ai_cycle_latest"))
    assert "ccsk-secret" not in dump


def test_tokens_accumulate_per_month():
    w, svc, gw, llm = make()
    cycle(w)
    svc.journal.set_json("ai_cycle_last_hour", None)
    cycle(w, NOW + timedelta(hours=1))
    assert svc.journal.get_json("ai_tokens_month:2026-12") == {
        "input_tokens": 2000, "output_tokens": 400, "cache_read_input_tokens": 1600, "cache_creation_input_tokens": 0}


def test_market_watch_needs_a_change_within_window():
    watch, t = MarketWatch(), TICKS["EURUSD"]
    watch.observe("EURUSD", t, NOW)
    assert not watch.is_open("EURUSD", NOW, 10)  # first sighting is only a baseline
    watch.observe("EURUSD", replace(t, bid=t.bid + 0.00001), NOW + timedelta(seconds=30))
    assert watch.is_open("EURUSD", NOW + timedelta(minutes=10, seconds=30), 10)
    watch.observe("EURUSD", replace(t, bid=t.bid + 0.00001), NOW + timedelta(minutes=5))  # unchanged
    assert not watch.is_open("EURUSD", NOW + timedelta(minutes=11), 10)
    assert not watch.is_open("GBPUSD", NOW, 10)


def test_cycle_result_is_json_friendly():
    r = CycleResult("OK", "1 signals, 1 approved", ("EURUSD",), 1, 1, "m", "req", {"input_tokens": 1}, ("e",))
    assert json.loads(json.dumps(r.to_dict()))["symbols"] == ["EURUSD"]


# ---------------------------------------------------------------- Task 4: scheduling, background call, worker loop
import threading  # noqa: E402
import time  # noqa: E402


def at(h, m, s=0, day=3):
    return datetime(2026, 12, day, h, m, s, tzinfo=timezone.utc)


def drain(worker, now, timeout=3.0):
    """Tick until the background call's result is applied (it runs on this thread)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = worker.tick(now)
        if res is not None:
            return res
        time.sleep(0.01)
    raise AssertionError("background cycle did not finish")


class BlockingLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def complete(self, system, user):
        self.started.set()
        assert self.release.wait(5), "test never released the call"
        return super().complete(system, user)


def test_runs_once_per_hour_after_minute_offset():
    w, svc, gw, llm = make()
    assert w.tick(at(10, 0, 30)) is None and llm.calls == []
    assert w.tick(at(10, 1)) is None  # started in the background
    assert drain(w, at(10, 1, 30)).status == "OK"
    assert w.tick(at(10, 30)) is None and len(llm.calls) == 1
    w.tick(at(11, 1))
    assert drain(w, at(11, 1, 30)).status == "OK" and len(llm.calls) == 2


def test_hour_guard_survives_restart(tmp_path):
    path = tmp_path / "j.sqlite3"
    for attempt in range(2):
        gw = FakeGateway()
        svc = TradingService(gw, RiskConfig(), TradingConfig(watchlist=WATCH), Journal(path), clock=lambda: NOW)
        llm = FakeLLM()
        w = AIWorker(svc, llm, AIConfig(), RiskConfig(), watch=OpenWatch())
        if attempt == 0:
            w.tick(at(10, 1))
            drain(w, at(10, 2))
            assert len(llm.calls) == 1
        else:
            assert w.tick(at(10, 5)) is None and llm.calls == []  # same hour after restart: no second call


def test_skipped_cycle_counts_as_ran():
    w, svc, gw, llm = make()
    sat = at(10, 1, day=5)
    assert w.tick(sat).reason == "weekend"
    assert w.tick(at(10, 2, day=5)) is None
    assert len([r for r in svc.journal.recent_decisions() if r["signal"]["action"] == "AI_CYCLE"]) == 1


def test_call_runs_in_background_and_applies_on_main_thread():
    llm = BlockingLLM()
    w, svc, gw, _ = make(llm=llm)
    main = threading.get_ident()
    submit_threads = []
    original = svc.submit_signal

    def spy(signal):
        submit_threads.append(threading.get_ident())
        return original(signal)

    svc.submit_signal = spy
    assert w.tick(at(10, 1)) is None
    assert llm.started.wait(2)
    assert w.tick(at(10, 1, 30)) is None  # still thinking: the 30-second loop is not blocked
    llm.release.set()
    res = drain(w, at(10, 2))
    assert res.status == "OK" and submit_threads == [main]


def test_pending_call_blocks_next_hour_start():
    llm = BlockingLLM()
    w, svc, gw, _ = make(llm=llm)
    w.tick(at(10, 1))
    assert llm.started.wait(2)
    assert w.tick(at(11, 1)) is None and len(llm.calls) == 0  # no second call while one is pending
    llm.release.set()
    assert drain(w, at(11, 1, 30)).status == "OK" and len(llm.calls) == 1


def test_worker_loop_steps_are_isolated(capsys):
    from ea.cli import run_worker

    class Svc:
        published = 0

        def run_news_guard(self):
            raise RuntimeError("guard down")

        def publish_status(self):
            Svc.published += 1
            return {"account": {"equity": 1.0}, "portfolio": {"heat_pct": 0.0}}

    class Ai:
        def tick(self, now):
            raise RuntimeError("ai down")

    run_worker(Svc(), Ai(), interval=0, iterations=2)
    err = capsys.readouterr().err
    assert Svc.published == 2 and err.count("guard down") == 2 and err.count("ai down") == 2


def test_worker_loop_prints_cycle_results(capsys):
    from ea.cli import run_worker

    class Svc:
        def run_news_guard(self):
            return []

        def publish_status(self):
            return {"account": {"equity": 1.0}, "portfolio": {"heat_pct": 0.0}}

    class Ai:
        def tick(self, now):
            return CycleResult("SKIPPED", "weekend")

    run_worker(Svc(), Ai(), interval=0, iterations=1)
    assert "AI SKIPPED: weekend" in capsys.readouterr().out


def test_build_ai_worker_without_key_is_no_key(monkeypatch):
    from ea.bootstrap import build_ai_worker
    from ea.config import AppConfig

    monkeypatch.delenv("MAXPLUS_API_KEY", raising=False)
    w, svc, gw, _ = make()
    worker = build_ai_worker(AppConfig(), svc)
    assert worker.llm is None and not worker.api_key_present
    assert worker.prepare(NOW).status == "NO_KEY"


def test_build_ai_worker_with_key_uses_relay(monkeypatch):
    pytest.importorskip("anthropic")
    from ea.bootstrap import build_ai_worker
    from ea.config import AppConfig
    from ea.llm.client import AnthropicLLM

    monkeypatch.setenv("MAXPLUS_API_KEY", "ccsk-test")
    w, svc, gw, _ = make()
    worker = build_ai_worker(AppConfig(), svc)
    assert isinstance(worker.llm, AnthropicLLM) and worker.api_key_present


# ---------------------------------------------------------------- final review fixes
def test_truncation_records_stop_reason_and_fallback_flag():
    w, svc, gw, llm = make(llm=FakeLLM(result(GOOD[:60], stop_reason="max_tokens")))
    res = cycle(w)
    assert res.stop_reason == "max_tokens" and res.fallback_used is False
    metrics = svc.journal.recent_decisions()[0]["decision"]["metrics"]
    assert metrics["stop_reason"] == "max_tokens" and metrics["fallback_used"] is False
    assert svc.journal.get_json("ai_cycle_latest")["stop_reason"] == "max_tokens"


def test_valid_empty_answer_is_ok_not_failed():
    w, svc, gw, llm = make(llm=FakeLLM(result('{"signals": []}')))
    res = cycle(w)
    assert (res.status, res.reason) == ("OK", "0 signals, 0 approved")


def test_failed_reason_includes_http_status():
    class InternalServerError(Exception):
        status_code = 524

    w, svc, gw, llm = make(llm=FakeLLM(InternalServerError("timeout at edge")))
    assert cycle(w).reason == "InternalServerError (HTTP 524)"


def test_restart_mid_hour_warms_up_instead_of_skipping_as_market_closed():
    gw = FakeGateway()
    bid = {"EURUSD": TICKS["EURUSD"].bid}

    def moving_tick(symbol):
        t = TICKS[symbol]
        if symbol == "EURUSD":
            bid["EURUSD"] += 0.00001
            return replace(t, bid=bid["EURUSD"], ask=bid["EURUSD"] + 0.00002)
        return t

    gw.tick = moving_tick
    w, svc, _, llm = make(gw=gw, watch=MarketWatch())  # real watch: fresh process
    assert w.tick(at(10, 20)) is None  # warming up: hour not consumed
    assert svc.journal.get_json("ai_cycle_last_hour") is None
    assert w.tick(at(10, 20, 30)) is None  # EURUSD moved -> cycle starts in the background
    res = drain(w, at(10, 21))
    assert res.status == "OK" and res.symbols == ("EURUSD",)  # others never moved: closed


def test_warm_up_ends_after_stale_window_and_then_closed_means_closed():
    w, svc, gw, llm = make(watch=MarketWatch())  # static FakeGateway ticks never move
    assert w.tick(at(10, 20)) is None
    assert w.tick(at(10, 25)) is None
    res = w.tick(at(10, 30, 1))
    assert res is not None and res.reason == "no tradeable symbols (market closed)" and llm.calls == []


def test_missing_sdk_does_not_crash_the_worker(monkeypatch):
    import builtins

    from ea.bootstrap import build_ai_worker
    from ea.config import AppConfig

    real_import = builtins.__import__

    def no_anthropic(name, *a, **kw):
        if name == "anthropic" or name.startswith("anthropic."):
            raise ModuleNotFoundError("No module named 'anthropic'")
        return real_import(name, *a, **kw)

    monkeypatch.setenv("MAXPLUS_API_KEY", "ccsk-test")
    monkeypatch.setattr(builtins, "__import__", no_anthropic)
    w, svc, gw, _ = make()
    worker = build_ai_worker(AppConfig(), svc)
    res = worker.prepare(NOW)
    assert (res.status, res.reason) == ("DISABLED", 'anthropic SDK not installed: pip install -e ".[ai]"')


# ---------------------------------------------------------------- stale chart history (MT5 never downloaded recent bars)
class StaleHistoryGateway(FakeGateway):
    def __init__(self, stale=("EURUSD",)):
        super().__init__()
        self.stale = set(stale)

    def candles(self, symbol, timeframe, count):
        bars = super().candles(symbol, timeframe, count)
        if symbol in self.stale:
            return [replace(b, time=b.time - timedelta(days=280)) for b in bars]
        return bars


def test_stale_chart_history_symbol_is_excluded_and_noted():
    w, svc, gw, llm = make(gw=StaleHistoryGateway())
    prepared = w.prepare(NOW)
    assert prepared.symbols == ("GBPUSD", "XAUUSD")
    assert prepared.notes == ("EURUSD: chart history is stale (open an M5 chart in MT5), skipped",)
    res = cycle(w)
    assert any("EURUSD: chart history is stale" in e for e in res.errors)


def test_all_stale_history_skips_without_calling_the_llm():
    w, svc, gw, llm = make(gw=StaleHistoryGateway(stale=WATCH))
    res = cycle(w)
    assert (res.status, res.reason) == ("SKIPPED", "no tradeable symbols (stale chart history)") and llm.calls == []


def test_snapshot_warns_when_chart_history_is_stale():
    w, svc, gw, llm = make(gw=StaleHistoryGateway())
    text = svc.market_snapshot(["EURUSD", "GBPUSD"])
    assert text.count("warning: chart history is stale") == 1
    assert "if bars" not in text and "(last bar 2026-02-" in text and "open an M5 chart for EURUSD" in text
    assert svc.chart_is_fresh("GBPUSD", 10) and not svc.chart_is_fresh("EURUSD", 10)
