# Economic Calendar News Filter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read an economic calendar (MT5 primary, ForexFactory fallback), block new trades around high-impact news, handle open EA positions 10 minutes before news, and show news to the AI and on the dashboard.

**Architecture:** A new `ea.news` package normalises both sources into `CalendarEvent`s, picks a source (`CalendarService`), turns events into per-currency `Blackout`s, and runs `NewsGuard` on open positions. The pure `RiskEngine` gets the blackouts through `PortfolioContext`. `TradingService` wires everything together. The monitor loop runs the guard, and the dashboard reads calendar data that the service writes to the journal.

**Tech Stack:** Python 3.11+, stdlib only (`urllib`, `json`, `hashlib`, `zoneinfo`), MQL5 (one Service file), Streamlit + Altair (existing), pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-news-calendar-design.md` (Thai; read it alongside this plan)

## Global Constraints

- Python ≥ 3.11. No new third-party dependencies: fetch HTTP with `urllib.request`.
- `RiskEngine` stays pure, with no I/O. The service computes blackouts and passes them in.
- The dashboard reads the journal only. It never touches MT5 or the network.
- `NewsGuard` acts only on positions whose `magic` equals the EA's `mt5.magic`.
- Times inside the code are always tz-aware UTC. Convert to `dashboard.timezone` only for display.
- Blackout windows are half-open: `[t − before, t + after)`.
- Wording for results is neutral. The AI context uses English: `above forecast` / `below forecast` / `in line`. The dashboard uses Thai: `สูงกว่าค่าคาด` / `ต่ำกว่าค่าคาด` / `ตรงค่าคาด`. Never write beat/miss.
- `[news]` defaults, verbatim: `enabled = true`, `mt5_calendar_path = ""`, `mt5_stale_after_minutes = 10`, `forexfactory_url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"`, `forexfactory_enabled = true`, `ff_refresh_minutes = 60`, `calendar_unavailable_policy = "block"`, `blackout_impacts = ["high"]`, `blackout_before_min = 30`, `blackout_after_min = 30`, `pre_news_action_min = 10`, `pre_news_losing_action = "close"`, `untimed_event_policy = "inform"`, `context_impacts = ["high", "medium"]`, `context_ahead_hours = 4`, `context_released_hours = 2`.
- When `mt5_calendar_path` is empty, default to `%APPDATA%\MetaQuotes\Terminal\Common\Files\ea_calendar.json`, built from `os.environ["APPDATA"]`. If `APPDATA` is unset (non-Windows), the MT5 source is disabled.
- Existing tests must stay green. A `TradingService` built without a calendar behaves as if news is disabled.

## Review Focus

1. **Overlapping events on one currency** (CPI 19:30 + Retail Sales 19:30 + speech 20:00): the blackout runs until the latest end, and there is one blackout entry per currency. Test goes in Task 3.
2. **MT5 file truncated or mid-write (invalid JSON):** that read is treated as "MT5 unavailable" and falls back to FF, with no exception. Test goes in Task 2.
3. **First run with FF unreachable and no cache:** status `unavailable`, new trades rejected with `CALENDAR_UNAVAILABLE`, monitor and CLI keep running. Tests go in Tasks 2 and 3.
4. **EA position on a symbol whose spec lookup fails**, e.g. a symbol removed from Market Watch: the guard logs `FAILED` for it and still processes the other positions. Test goes in Task 6.
5. **Blackout boundaries and timezones:** at exactly `t − 30m` the trade is blocked; at exactly `t + 30m` it is allowed. An FF date with `-05:00` offset converts correctly to UTC. Tests go in Tasks 2 and 3.

---

### Task 1: News models and `[news]` config

**Files:**
- Create: `src/ea/news/__init__.py` (empty), `src/ea/news/models.py`
- Modify: `src/ea/config.py` (add `NewsConfig`, `AppConfig.news`, load `[news]` via `_pick`), `config/settings.example.toml` (add the `[news]` block from the spec §5.9, with comments, after `[dashboard]`)
- Test: `tests/test_news_calendar.py` (new)

**Interfaces:**
- Produces, in `ea.news.models`:
  - `CalendarEvent(uid: str, source: str, time_utc: datetime, currency: str, title: str, impact: str, forecast: str|None, previous: str|None, actual: str|None, time_known: bool, effect: str|None)`: frozen dataclass. `impact` is lowercase. `effect` is `"positive"|"negative"|None`. Add a `to_dict()` that writes `time_utc` as an ISO string, and a `from_dict()` classmethod for the reverse.
  - `CalendarSnapshot(events: tuple[CalendarEvent, ...], source_used: str|None, status: str, generated_utc: datetime|None)`. `status` is one of `"ok_mt5"`, `"fallback_forexfactory"`, `"unavailable"`, `"disabled"`.
  - `Blackout(currency: str, until_utc: datetime, event_title: str, event_time_utc: datetime|None)`. `event_time_utc` is None for untimed `block_day`.
- Produces, in `ea.config`: `NewsConfig` (frozen dataclass, fields and defaults exactly as in Global Constraints, list fields as tuples) and `AppConfig.news: NewsConfig`.

- [ ] **Step 1: Write failing tests**
```python
def test_news_config_defaults_and_example_file():
    cfg = load_config("config/settings.example.toml")
    n = cfg.news
    assert n.enabled and n.calendar_unavailable_policy == "block"
    assert (n.blackout_before_min, n.blackout_after_min, n.pre_news_action_min) == (30, 30, 10)
    assert n.pre_news_losing_action == "close" and n.untimed_event_policy == "inform"
    assert tuple(n.blackout_impacts) == ("high",) and tuple(n.context_impacts) == ("high", "medium")

def test_calendar_event_round_trips_through_dict():
    ev = CalendarEvent("mt5:1", "mt5", datetime(2026,12,4,13,30,tzinfo=timezone.utc), "USD",
                       "Nonfarm Payrolls", "high", "180K", "150K", None, True, None)
    assert CalendarEvent.from_dict(ev.to_dict()) == ev
```
- [ ] **Step 2:** Run `pytest tests/test_news_calendar.py -v`. Expected: FAIL (import errors).
- [ ] **Step 3:** Implement the models and `NewsConfig`. `load_config` converts list values to tuples, like it does for `watchlist`.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `git commit -m "feat(news): calendar models and [news] config"`

### Task 2: Calendar sources (MT5 file, ForexFactory)

**Files:**
- Create: `src/ea/news/sources.py`, `tests/fixtures/mt5_calendar.json`, `tests/fixtures/ff_calendar.json`
- Test: `tests/test_news_sources.py`

**Interfaces:**
- Consumes: `CalendarEvent` (Task 1).
- Produces:
  - `MT5FileCalendar(path: str|Path, stale_after_minutes: int)` with `.load(now: datetime) -> list[CalendarEvent] | None`. It returns None when the file is missing, is invalid JSON, `generated_utc` is older than the stale limit, or the file has no event in `[now, now+7d]`.
  - `ForexFactoryCalendar(url: str, cache_path: str|Path, refresh_minutes: int, fetch: Callable[[str], bytes] | None = None)` with `.load(now: datetime) -> list[CalendarEvent] | None`. The default `fetch` uses `urllib.request.urlopen(url, timeout=10)` with a generic `User-Agent: ea-calendar/1.0`.
  - `default_mt5_calendar_path() -> Path | None`

**MT5 file format** (the fixture is the contract the MQL5 file in Task 7 must match):
```json
{"generated_utc": "2026-12-04T12:01:00Z", "server_offset_sec": 7200,
 "events": [{"id": 101, "time_utc": "2026-12-04T13:30:00Z", "currency": "USD", "title": "Nonfarm Payrolls",
             "importance": "high", "time_mode": "datetime", "forecast": "180K", "previous": "150K",
             "actual": null, "impact_type": null}]}
```
Mapping rules:
- `uid` is `f"mt5:{id}"`.
- `time_known` is `time_mode == "datetime"`.
- `effect` is `impact_type`.
- `impact` is `importance` lowercased.

**FF rules:**
- `uid` is `"ff:" + sha1(f"{title}|{country}|{date}")[:12]`.
- `currency` is `country`.
- `impact` is lowercased.
- `actual` and `effect` are None.
- `time_known=False` when the raw local time is exactly `00:00:00`, or when the title or date contains "Tentative" or "All Day".
- Caching:
  - Fetch only if the cache file is missing or older than `refresh_minutes` (by mtime).
  - On fetch failure, use the cache if its newest event falls in the same ISO week (UTC) as `now`. Otherwise return None.
  - Write the cache atomically: write a tmp file, then `os.replace`.

- [ ] **Step 1: Write failing tests**
```python
NOW = datetime(2026,12,4,12,5,tzinfo=timezone.utc)

def test_mt5_fixture_parses(tmp_path):            # copies fixture into tmp_path
    evs = MT5FileCalendar(p, 10).load(NOW)
    nfp = next(e for e in evs if e.title == "Nonfarm Payrolls")
    assert nfp.uid == "mt5:101" and nfp.time_utc == datetime(2026,12,4,13,30,tzinfo=timezone.utc) and nfp.time_known
def test_mt5_stale_file_returns_none(tmp_path):   # load(NOW + 11 min) -> None
def test_mt5_fresh_but_empty_returns_none(tmp_path)
def test_mt5_truncated_json_returns_none(tmp_path)   # Review Focus 2: file = first 40 bytes of fixture
def test_mt5_untimed_event(tmp_path)              # fixture event time_mode "tentative" -> time_known False
def test_ff_parses_offset_to_utc(tmp_path):       # "2026-12-04T08:30:00-05:00" -> 13:30 UTC (Review Focus 5)
def test_ff_midnight_and_tentative_are_untimed(tmp_path)
def test_ff_uses_cache_within_refresh(tmp_path):  # fetch called once across two loads 5 min apart
def test_ff_fetch_failure_uses_same_week_cache(tmp_path)
def test_ff_fetch_failure_without_cache_returns_none(tmp_path)   # Review Focus 3
```
- [ ] **Step 2:** Run `pytest tests/test_news_sources.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `sources.py` and the two fixtures.
  - The MT5 fixture holds: NFP (high, datetime), ISM Services (medium), a released EUR CPI (`actual` "2.4%", `impact_type` "negative"), and a tentative JPY BoJ event.
  - The FF fixture holds: one `-05:00` event, one midnight event, and one "Tentative" event.
- [ ] **Step 4:** Run `pytest tests/test_news_sources.py -v`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(news): MT5 file and ForexFactory calendar sources`

### Task 3: `CalendarService` (source choice, blackouts, AI context)

**Files:**
- Create: `src/ea/news/calendar.py`
- Test: `tests/test_news_calendar.py` (extend)

**Interfaces:**
- Consumes: `NewsConfig`, `CalendarEvent`, `CalendarSnapshot`, `Blackout`, `MT5FileCalendar`, `ForexFactoryCalendar`.
- Produces: `CalendarService(cfg: NewsConfig, mt5: MT5FileCalendar|None, ff: ForexFactoryCalendar|None)` with these methods:
  - `.snapshot(now) -> CalendarSnapshot`
    - Returns `disabled` if `not cfg.enabled`.
    - Otherwise tries MT5, then FF if `forexfactory_enabled`, else returns `unavailable`.
    - Caches the result for 60 s to avoid re-reading the file on every call within one cycle.
  - `.blackouts(snap, now, currencies: Iterable[str]) -> dict[str, Blackout]`
    - Only events with `impact in blackout_impacts` and `currency in currencies` count.
    - Timed events: active when `t − before ≤ now < t + after`, with `until = t + after`.
    - Untimed events under `block_day`: active for the whole UTC date of `time_utc`, with `until` = next UTC midnight.
    - Untimed events under `inform`: never active.
    - Merge per currency, keeping the latest `until`.
  - `.due_for_guard(snap, now) -> list[CalendarEvent]`: timed events with `impact in blackout_impacts` and `t − pre_news_action_min ≤ now < t`.
  - `.trading_blocked(snap) -> bool`: True iff `status == "unavailable"` and `calendar_unavailable_policy == "block"`.
  - `.context_text(snap, now, currencies, tz: str) -> str` (format below).
  - `parse_number(s: str|None) -> float|None` (module function): handles `"215K"`, `"1.2M"`, `"0.3B"`, `"3.2%"`, `"-0.1%"`, `"<0.1%"`. Returns None if it cannot parse.

`context_text` format (exact header; times in `tz` as `HH:MM`; omit empty lines except the header):
```
## Economic calendar (source: mt5, times Asia/Bangkok)
blackout now: USD until 20:00 (Nonfarm Payrolls 19:30)
upcoming 4h: 19:30 USD High Nonfarm Payrolls f=180K p=150K | 21:00 USD Medium ISM Services f=52.1 p=51.8
released 2h: 16:00 EUR High CPI a=2.4% f=2.2% (above forecast; MT5: negative for EUR)
today, time unknown: JPY High BoJ Policy Rate
calendar unavailable: new trades are blocked
```
Only events with `impact in context_impacts` appear. When `status == "unavailable"`, emit only the header with `source: none` and the last line.

- [ ] **Step 1: Write failing tests**
```python
def test_prefers_fresh_mt5_then_falls_back_then_unavailable()
def test_blackout_window_is_half_open():          # Review Focus 5
    # t=13:30Z, before/after 30: 13:00 -> blocked, 13:59:59 -> blocked, 14:00 -> not blocked, 12:59:59 -> not
def test_overlapping_events_merge_to_latest_until():  # Review Focus 1
    # USD 13:30 and USD 14:00 -> one entry, until 14:30
def test_only_blackout_impacts_and_listed_currencies()   # medium USD ignored; JPY ignored when "JPY" not in currencies
def test_untimed_inform_never_blocks_and_block_day_blocks_whole_utc_day()
def test_due_for_guard_window_is_10_minutes():    # 13:20 due, 13:19:59 not, 13:30 not
def test_trading_blocked_only_when_unavailable_and_policy_block()
def test_context_text_neutral_wording_and_mt5_effect():
    txt = svc.context_text(snap, NOW, {"USD","EUR","JPY"}, "Asia/Bangkok")
    assert "above forecast; MT5: negative for EUR" in txt and "beat" not in txt and "miss" not in txt
    assert "today, time unknown: JPY High BoJ" in txt
@pytest.mark.parametrize("s,v", [("215K",215e3),("1.2M",1.2e6),("3.2%",3.2),("-0.1%",-0.1),("n/a",None)])
def test_parse_number(s, v)
```
- [ ] **Step 2:** Run `pytest tests/test_news_calendar.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `calendar.py`.
- [ ] **Step 4:** Run `pytest tests/test_news_calendar.py -v`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(news): calendar service with blackouts and AI context`

### Task 4: Risk engine checks `NEWS_BLACKOUT` and `CALENDAR_UNAVAILABLE`

**Files:**
- Modify: `src/ea/risk/engine.py`
  - `PortfolioContext`: add `news_blackouts: Mapping[str, Blackout] = field(default_factory=dict)` and `calendar_unavailable: bool = False`.
  - `RiskEngine.evaluate`: add the checks right after the HOLD return and before `NAKED_POSITION`.
- Test: `tests/test_engine.py` (extend)

**Interfaces:**
- Consumes: `Blackout` (Task 1), `exposure_legs` (existing).
- Produces two rejection codes:
  - `"CALENDAR_UNAVAILABLE"`, message `"economic calendar unavailable; new trades blocked"`.
  - `"NEWS_BLACKOUT"`, message `f"{b.currency} {b.event_title} {b.event_time_utc:%H:%M} UTC · new trades allowed after {b.until_utc:%H:%M} UTC"`. When `event_time_utc` is None, use `f"{b.currency} {b.event_title} (time unknown) · ..."`.

  The blackout check uses the signal symbol's legs: `exposure_legs(spec.name, spec.currency_base, spec.currency_profit, cfg.exposure_overrides)`. A blackout on any leg name rejects the trade.

- [ ] **Step 1: Write failing tests**
```python
def test_news_blackout_rejects_symbols_with_affected_leg():
    bo = {"USD": Blackout("USD", T+30min, "Nonfarm Payrolls", T)}
    assert engine().evaluate(buy_eurusd(), market("EURUSD"), portfolio(news_blackouts=bo)).has("NEWS_BLACKOUT")
    sig = TradeSignal("XAUUSD", Action.BUY, 2400.0, 2390.0, 2420.0, 7)
    assert engine().evaluate(sig, market("XAUUSD"), portfolio(news_blackouts=bo)).has("NEWS_BLACKOUT")
def test_us30_blocked_through_exposure_override():   # RiskConfig(exposure_overrides={"US30": [["US30",1],["USD",-1]]})
def test_jpy_blackout_does_not_block_eurusd()
def test_calendar_unavailable_rejects_new_trades_but_hold_is_still_hold()
```
- [ ] **Step 2:** Run `pytest tests/test_engine.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `feat(risk): NEWS_BLACKOUT and CALENDAR_UNAVAILABLE checks`

### Task 5: Service wiring, AI context, `ea-cli calendar`

**Files:**
- Modify:
  - `src/ea/journal.py`: add public `get_json(key) -> Any|None` and `set_json(key, value) -> None` on the kv table.
  - `src/ea/service.py`: add constructor params `calendar: CalendarService | None = None`, `news: NewsConfig | None = None`, `clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)`.
  - `src/ea/bootstrap.py`: build `CalendarService` from `cfg.news`. FF cache goes to `Path(cfg.journal_path).parent / "ff_calendar_cache.json"`. MT5 path comes from config or `default_mt5_calendar_path()`.
  - `src/ea/llm/prompts.py`: in `_ROLE_AND_RULES` add the line `- Never propose BUY/SELL for a symbol whose currency is listed under "blackout now".`
  - `src/ea/cli.py`: add the `calendar` subcommand.
- Test: `tests/test_service.py` (extend)

**Interfaces:**
- Consumes: Tasks 1–4.
- Produces on `TradingService`:
  - `calendar_snapshot() -> CalendarSnapshot`: returns a `disabled` snapshot when `calendar` is None.
  - `watchlist_currencies() -> set[str]`: union of leg names over the watchlist.
  - `active_blackouts() -> dict[str, Blackout]`
  - `tradeable_symbols() -> list[str]`: watchlist symbols with no leg under blackout. Returns an empty list when `trading_blocked`.
  - `evaluate()` passes `news_blackouts` and `calendar_unavailable` into `PortfolioContext`.
  - `market_snapshot()` appends `"\n\n" + context_text(...)` when a calendar is configured.
  - `publish_status()` adds `payload["calendar"] = {"status", "source", "blackouts": [{"currency","until_utc","event_title","event_time_utc"}]}` and calls `journal.set_json("calendar_latest", {"generated_utc", "status", "source", "events": [ev.to_dict() for watchlist-currency events within now−12h … now+48h]})`.
- CLI: `ea-cli calendar` prints JSON with keys `status`, `source`, `generated_utc`, `blackouts_now`, `next_24h` (events), and `legs` (symbol → leg list, for checking XAUUSD/BTCUSD base currencies).

- [ ] **Step 1: Write failing tests**, using a `CalendarService` built on a `FakeSource` (`load` returns given events) and a fixed `clock`:
```python
def test_blackout_blocks_submit_and_tradeable_symbols():
    # USD NFP at clock()+20min -> submit EURUSD rejected NEWS_BLACKOUT; tradeable_symbols() excludes EURUSD/GBPUSD/XAUUSD
def test_unavailable_calendar_blocks_everything():  # Review Focus 3: both sources None -> CALENDAR_UNAVAILABLE, tradeable_symbols()==[]
def test_snapshot_text_includes_calendar_section():
    assert "## Economic calendar (source: mt5" in svc.market_snapshot(["EURUSD"])
def test_publish_status_stores_calendar_status_and_latest_events()
def test_service_without_calendar_is_unchanged():   # existing make_service(): no calendar section, evaluate approves
```
- [ ] **Step 2:** Run `pytest tests/test_service.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement the service, journal, bootstrap, prompt and CLI changes.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `feat(news): wire calendar into service, AI context and CLI`

### Task 6: `NewsGuard` (pre-news position handling) in the monitor loop

**Files:**
- Create: `src/ea/news/guard.py`
- Modify:
  - `src/ea/service.py`: add `run_news_guard() -> list[GuardAction]`.
  - `src/ea/cli.py`: in `run_monitor`, call `getattr(service, "run_news_guard", None)` before `publish_status` each iteration, inside the existing try.
- Test: `tests/test_news_guard.py`

**Interfaces:**
- Consumes: `CalendarService.due_for_guard`, gateway `positions/tick/symbol_spec/modify_position/close_position`, `Journal.get_json/set_json/log_decision`.
- Produces:
  - `GuardAction(ticket: int, symbol: str, event_uid: str, action: str, status: str, message: str)`. `action` is one of `"BE"`, `"CLOSE"`, `"KEEP"`. `status` is one of `"DONE"`, `"DRY_RUN"`, `"FAILED"`.
  - `NewsGuard(gateway, journal, cfg: NewsConfig, magic: int, dry_run: bool, legs_fn: Callable[[str], tuple[tuple[str,int],...]], max_attempts: int = 3)` with `.run(due: list[CalendarEvent], now: datetime) -> list[GuardAction]`.

**Rules** (spec §5.6):
- Skip positions with `magic != magic`, and positions whose legs don't include `event.currency`.
- Skip positions whose SL is already at or beyond break-even: BUY `sl >= price_open`, SELL `sl <= price_open`.
- A position is "in profit" when it is beyond `stops_level*point + spread` in the profit direction: BUY `bid − price_open`, SELL `price_open − ask`.
  - In profit → `modify_position(ticket, sl=price_open, tp=pos.tp)`.
  - Otherwise → `close_position` if `pre_news_losing_action == "close"`. Otherwise record `KEEP` with no broker call.
- `dry_run` → no broker call, status `DRY_RUN`.
- State key is `f"news_guard:{ticket}:{event_uid}"`, storing `{"status": ..., "attempts": n}`.
  - Skip if the status is DONE, DRY_RUN or KEEP, or `attempts >= max_attempts`.
  - A failed broker result or exception means `FAILED` with `attempts += 1`.
- Each action is logged: `journal.log_decision({"action": f"PRE_NEWS_{action}", "symbol", "ticket", "event": title, "rationale": message}, {"status": status, "symbol": symbol, "rejections": []}, order_result_dict_or_None)`.
- An exception from `legs_fn`/`symbol_spec` for one position → `FAILED` for that position. Continue with the others.

- [ ] **Step 1: Write failing tests** (FakeGateway from `tests/fakes.py`; set ticks via a dict override)
```python
def test_profitable_buy_moves_sl_to_open_price()
def test_tiny_profit_below_threshold_counts_as_not_profitable()   # spread 2pts, stops_level 10 -> +5pts is "not profitable"
def test_losing_position_closed_by_default_and_kept_with_keep()
def test_position_already_at_breakeven_is_untouched()
def test_foreign_magic_and_unrelated_currency_untouched()
def test_acts_once_per_position_and_event_even_after_restart()   # new NewsGuard on same journal -> no second call
def test_dry_run_sends_nothing_and_logs_DRY_RUN()
def test_failed_broker_call_retries_at_most_3_times()
def test_spec_lookup_failure_skips_only_that_position()          # Review Focus 4
def test_monitor_loop_runs_guard_each_iteration()                 # run_monitor(svc, 0, 2) -> guard called twice
```
- [ ] **Step 2:** Run `pytest tests/test_news_guard.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `guard.py`, `TradingService.run_news_guard()` (builds the guard from `self.news`, `self.gw.magic`, `self.trading.dry_run`, and `legs_fn` from `symbol_spec` + `exposure_legs`), and the monitor hook.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `feat(news): pre-news position guard in monitor loop`

### Task 7: MQL5 calendar exporter and install docs

**Files:**
- Create: `mql5/EA_CalendarExport.mq5`
- Modify: `README.md` (new section "ปฏิทินข่าวเศรษฐกิจ": install the service, verify with `ea-cli calendar`, explain the FF fallback and every `[news]` setting)

**Interfaces:**
- Produces: the file format in Task 2, byte-compatible with `tests/fixtures/mt5_calendar.json`.

MQL5 requirements (this can't be compiled here, so keep it small and follow the docs exactly):
- Declare `#property service`. Loop until `IsStopped()` with `Sleep(60000)`.
- Each cycle:
  - Compute `offset = TimeTradeServer() - TimeGMT()`.
  - Call `CalendarValueHistory(values, TimeTradeServer()-86400, TimeTradeServer()+7*86400)`.
  - For each value: get the event with `CalendarEventById(v.event_id, ev)` and the currency with `CalendarCountryById(ev.country_id, c)` → `c.currency`.
  - Skip `ev.importance == CALENDAR_IMPORTANCE_NONE`.
  - `time_utc` is `v.time - offset`, formatted `YYYY-MM-DDTHH:MM:SSZ`.
  - `importance` maps to `low|medium|high`. `time_mode` maps from `ev.time_mode` to `datetime|date|notime|tentative`.
  - `actual`, `forecast` and `previous` come from `v.HasActualValue()/GetActualValue()` (and the forecast/previous equivalents). Format with `ev.digits`, suffix K/M/B from `ev.multiplier`, plus `%` when `ev.unit == CALENDAR_UNIT_PERCENT`. Use `null` when absent.
  - `impact_type` maps from `v.impact_type` to `positive|negative|null`.
  - Escape `"` and `\` in titles.
- Write `ea_calendar.tmp` with `FILE_WRITE|FILE_TXT|FILE_ANSI|FILE_COMMON`, then `FileMove("ea_calendar.tmp", FILE_COMMON, "ea_calendar.json", FILE_REWRITE|FILE_COMMON)`.

- [ ] **Step 1:** Write `mql5/EA_CalendarExport.mq5` per the requirements above.
- [ ] **Step 2:** Self-check: every JSON key and value domain matches the Task 2 fixture. List them in the file header comment.
- [ ] **Step 3:** Write the README section with the manual test:
  1. Open MetaEditor, compile the file.
  2. In the Navigator, go to Services, right-click, Add Service, then Start.
  3. After about 1 minute, `ea-cli calendar` shows `"status": "ok_mt5"`.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass (docs-only change for Python).
- [ ] **Step 5:** Commit: `feat(news): MQL5 calendar exporter service and docs`

### Task 8: Dashboard news tab, badges and demo data

**Files:**
- Modify:
  - `src/ea/dashboard/data.py`: add `calendar_frame(events: list[dict], tz: str, impacts: Iterable[str]) -> pd.DataFrame`, with columns `time, currency, impact, title, actual, forecast, previous, vs_forecast, in_blackout`. `vs_forecast` holds Thai neutral wording via `parse_number`.
  - `src/ea/dashboard/app.py`: changes listed below.
  - `src/ea/dashboard/demo.py`: `seed()` also writes `calendar_latest` and `payload["calendar"]`, relative to `now`:
    - USD Nonfarm Payrolls at now+20min (blackout active)
    - EUR CPI released 1h ago (`actual` "2.4%", `forecast` "2.2%", `effect` "negative")
    - USD ISM Services at now+3h (medium)
    - JPY BoJ untimed today
- Test: `tests/test_dashboard.py` (extend)

**`app.py` changes:**
- Header badges:
  - `ปฏิทิน: MT5` (green), `ปฏิทิน: สำรอง FF` (orange), `ไม่มีปฏิทิน` (red), from `snap["calendar"]["status"]`.
  - When blackouts exist, `ช่วงห้าม: USD ถึง 20:00` (orange), with local time from `local_time()`.
- New tab order: `["โพซิชัน", "ข่าว", "การตัดสินใจของ AI", "ควบคุม"]`.
- The `ข่าว` tab:
  - An impact multiselect (default high+medium).
  - A table from `journal.get_json("calendar_latest")`. Rows in blackout use a `🚫` prefix on the title (no colour-only cue).
  - An info message when there is no data.

- [ ] **Step 1: Write failing tests**
```python
def test_calendar_frame_neutral_wording_and_blackout_flag():
    df = D.calendar_frame(events, "Asia/Bangkok", ["high","medium"])
    assert "สูงกว่าค่าคาด" in set(df["vs_forecast"]) and df["in_blackout"].any()
def test_page_shows_news_tab_and_blackout_badge(app):   # write snapshot + calendar_latest; AppTest finds tab label "ข่าว" and no exception
def test_demo_mode_has_calendar():                       # streamlit_app.py renders; "ช่วงห้าม" appears in header badges
```
- [ ] **Step 2:** Run `pytest tests/test_dashboard.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass. Then start `streamlit run streamlit_app.py`, screenshot the header and the ข่าว tab in light and dark mode, and check there is no clipping or exception.
- [ ] **Step 5:** Commit: `feat(dashboard): news tab, calendar and blackout badges, demo calendar`
