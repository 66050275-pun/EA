"""Streamlit monitoring dashboard.

Reads only the SQLite journal, never MT5 directly, so it cannot slow down or
crash the trading process. Its single write is engaging the kill switch, which
only makes the system safer; releasing it stays a CLI-only action.

Run:  ea-dashboard --config config/settings.toml
Demo: streamlit run streamlit_app.py   (synthetic data, used on Streamlit Community Cloud)
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from datetime import datetime, timezone

import streamlit as st

from ea.config import AppConfig, load_config
from ea.dashboard import charts as C
from ea.dashboard import data as D
from ea.dashboard import demo as demo_data
from ea.journal import Journal

# Set by main(); module globals so the render functions stay simple.
CFG: AppConfig
JOURNAL: Journal
DCFG = AppConfig().dashboard
DEMO = False


def _config_path() -> str:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", default=os.environ.get("EA_CONFIG", "config/settings.toml"))
    args, _ = parser.parse_known_args(sys.argv[1:])
    return args.config


@st.cache_resource
def get_config(path: str) -> AppConfig:
    return load_config(path if os.path.exists(path) else None)


@st.cache_resource
def get_journal(path: str) -> Journal:
    return Journal(path)


@st.cache_resource
def get_demo_journal() -> Journal:
    """One synthetic journal per server process, in a temp file (never the real one)."""
    journal = Journal(os.path.join(tempfile.mkdtemp(prefix="ea-demo-"), "demo.sqlite3"))
    demo_data.seed(journal)
    return journal


def theme() -> str:
    return "dark" if st.context.theme.type == "dark" else "light"


def local_time(ts: str | None) -> str:
    if not ts:
        return "-"
    from zoneinfo import ZoneInfo

    return D.parse_ts(ts).astimezone(ZoneInfo(DCFG.timezone)).strftime("%d %b %H:%M")


def ago(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} วินาทีที่แล้ว"
    if seconds < 5400:
        return f"{seconds / 60:.0f} นาทีที่แล้ว"
    return f"{seconds / 3600:.1f} ชั่วโมงที่แล้ว"



# --------------------------------------------------------------------------- header
AI_STALE_SECONDS = 2 * 3600  # the worker records a cycle (or a skip) every hour


def _ai_badge(latest: dict | None) -> None:
    """Hourly AI worker status from the journal (written by `ea-cli worker`)."""
    age = D.heartbeat_age(latest.get("ts")) if latest else None
    status = (latest or {}).get("status")
    reason = (latest or {}).get("reason")
    if status == "DISABLED":
        st.badge("AI: ปิดอยู่", icon=":material/smart_toy:", color="gray", help="[ai] enabled = false")
    elif status == "NO_KEY":
        st.badge("AI: ไม่มี key", icon=":material/key_off:", color="orange", help=reason)
    elif age is None or age > AI_STALE_SECONDS:
        st.badge("AI: ไม่ทำงาน", icon=":material/smart_toy:", color="gray",
                 help="ไม่มีรอบ AI ในช่วง 2 ชั่วโมงที่ผ่านมา: ตรวจว่า `ea-cli worker` ยังรันอยู่")
    elif status == "FAILED":
        st.badge(f"AI: {local_time(latest['ts'])[-5:]} ✗", icon=":material/smart_toy:", color="red", help=reason)
    else:  # OK / SKIPPED
        st.badge(f"AI: {local_time(latest['ts'])[-5:]} ✓", icon=":material/smart_toy:", color="green", help=reason)


def render_header(snap: dict | None, kill: dict | None, age: float | None) -> None:
    left, right = st.columns([2, 3], vertical_alignment="bottom")
    with left:
        st.title("EA · MetaTrader 5", anchor=False)
    with right:
        badges = st.container(horizontal=True, horizontal_alignment="right", gap="small")
        with badges:
            if snap:
                acct = snap["account"]
                if acct["is_demo"]:
                    st.badge("บัญชีเดโม", icon=":material/science:", color="blue")
                else:
                    st.badge("บัญชีจริง", icon=":material/warning:", color="red")
                if acct["dry_run"]:
                    st.badge("Dry run (ไม่ส่งออเดอร์)", icon=":material/visibility:", color="gray")
                else:
                    st.badge("ส่งออเดอร์จริง", icon=":material/bolt:", color="orange")
            cal = (snap or {}).get("calendar")
            if cal:
                status = cal.get("status")
                if status == "ok_mt5":
                    st.badge("ปฏิทิน: MT5", icon=":material/event:", color="green")
                elif status == "fallback_forexfactory":
                    st.badge("ปฏิทิน: สำรอง FF", icon=":material/event:", color="orange", help=cal.get("detail"))
                elif status == "unavailable":
                    st.badge("ไม่มีปฏิทิน", icon=":material/event_busy:", color="red", help=cal.get("detail"))
                for b in cal.get("blackouts", []):
                    st.badge(f"ช่วงห้าม: {b['currency']} ถึง {local_time(b['until_utc'])}",
                             icon=":material/do_not_disturb_on:", color="orange")
            _ai_badge(JOURNAL.get_json("ai_cycle_latest"))
            if kill:
                st.badge("Kill switch เปิดอยู่", icon=":material/block:", color="red")
            else:
                st.badge("ระบบเทรดทำงาน", icon=":material/check_circle:", color="green")
            if age is None:
                st.badge("ยังไม่มี heartbeat", icon=":material/help:", color="gray")
            elif age > DCFG.stale_after_seconds:
                st.badge(f"ข้อมูลค้าง · {ago(age)}", icon=":material/schedule:", color="orange")
            else:
                st.badge(f"สด · {ago(age)}", icon=":material/sensors:", color="green")

    if DEMO:
        st.info("**โหมดสาธิต:** ทุกตัวเลขในหน้านี้เป็นข้อมูลสมมติ ยังไม่ได้เชื่อมกับบัญชี MT5 จริง",
                icon=":material/science:")
    if kill:
        st.error(f"**Kill switch เปิดอยู่:** {kill.get('reason')} · ตั้งแต่ {local_time(kill.get('since'))}  \n"
                 "ระบบจะไม่เปิดออเดอร์ใหม่ ส่วนโพซิชันที่เปิดอยู่ยังมี SL ที่โบรกเกอร์ ปลดได้จาก VPS ด้วย `ea-cli kill off`",
                 icon=":material/block:")
    if age is not None and age > DCFG.stale_after_seconds:
        st.warning(f"ไม่ได้รับ snapshot ใหม่มา {ago(age)}: ตรวจว่า `ea-cli monitor` และ MT5 Terminal ยังทำงานอยู่",
                   icon=":material/schedule:")


# --------------------------------------------------------------------------- KPIs
def render_kpis(snap: dict) -> None:
    acct, port, lim = snap["account"], snap["portfolio"], snap["limits"]
    ccy = acct["currency"]
    day_pnl_pct = acct.get("day_pnl_pct")
    day_pnl_amt = acct["equity"] - acct["day_start_equity"] if acct.get("day_start_equity") else None
    loss_used = max(0.0, -(day_pnl_pct or 0.0))
    heat_lvl = D.usage_level(port["heat_pct"], lim["max_heat_pct"])
    loss_lvl = D.usage_level(loss_used, lim["max_daily_loss_pct"])
    n_pos = len(snap["positions"])
    pos_lvl = D.usage_level(n_pos, lim["max_open_positions"], warn_fraction=1.0)

    c = st.columns(5)
    c[0].metric(f"Equity ({ccy})", f"{acct['equity']:,.2f}",
                delta=None if day_pnl_amt is None else f"{day_pnl_amt:+,.2f} วันนี้", border=True)
    c[1].metric(f"Balance ({ccy})", f"{acct['balance']:,.2f}",
                delta=f"Free margin {acct['margin_free']:,.0f}", delta_color="off", delta_arrow="off", border=True)
    c[2].metric("กำไร/ขาดทุนวันนี้", "n/a" if day_pnl_pct is None else f"{day_pnl_pct:+.2f}%",
                delta=f"{loss_lvl.icon} {loss_lvl.label} · เพดานขาดทุน {lim['max_daily_loss_pct']}%",
                delta_color="off", delta_arrow="off", border=True)
    c[3].metric("Portfolio heat", f"{port['heat_pct']:.2f}% / {lim['max_heat_pct']}%",
                delta=f"{heat_lvl.icon} {heat_lvl.label}", delta_color="off", delta_arrow="off", border=True)
    c[4].metric("โพซิชันที่เปิด", f"{n_pos} / {lim['max_open_positions']}",
                delta=f"{pos_lvl.icon} {pos_lvl.label if n_pos else 'ว่าง'}", delta_color="off", delta_arrow="off",
                border=True)


# --------------------------------------------------------------------------- charts
def render_charts(snap: dict | None) -> None:
    left, right = st.columns([2, 1], gap="large")
    with left:
        head, ctrl = st.columns([1, 1], vertical_alignment="bottom")
        head.subheader("Equity curve", anchor=False)
        with ctrl:
            rng = st.segmented_control("ช่วงเวลา", list(D.RANGES), default="7D", key="equity_range",
                                       label_visibility="collapsed", required=True)
        history = JOURNAL.equity_history(since=D.range_start(rng or "7D"))
        df = D.equity_frame(history, DCFG.timezone)
        if df.empty:
            st.info("ยังไม่มีข้อมูล equity · รัน `ea-cli monitor` บนเครื่องที่มี MT5", icon=":material/info:")
        else:
            ccy = snap["account"]["currency"] if snap else ""
            st.altair_chart(C.equity_chart(df, theme(), ccy), width="stretch")
            with st.expander("ดูเป็นตาราง"):
                wide = df.pivot_table(index="time", columns="series", values="value").reset_index()
                st.dataframe(wide.sort_values("time", ascending=False), hide_index=True, width="stretch",
                             column_config={s: st.column_config.NumberColumn(format="%.2f") for s in ("Equity", "Balance")})

    with right:
        st.subheader("Net currency exposure", anchor=False)
        if not snap:
            st.info("ยังไม่มีข้อมูล", icon=":material/info:")
            return
        limit = snap["limits"]["max_exposure_pct"]
        ex = D.exposure_frame(snap["portfolio"]["exposure_pct"], limit)
        st.caption(f"ความเสี่ยงสุทธิต่อสกุลเงิน · เพดาน ±{limit}% (เส้นประ)")
        if ex.empty:
            st.info("ไม่มี exposure · ไม่มีโพซิชันที่ยังเสี่ยงอยู่", icon=":material/check_circle:")
        else:
            st.altair_chart(C.exposure_chart(ex, limit, theme()), width="stretch")
            for row in ex[ex["breach"]].itertuples():
                st.warning(f"{row.name} {row.label} เกินเพดาน ±{limit}%", icon=":material/warning:")


# --------------------------------------------------------------------------- tabs
def render_positions(snap: dict | None) -> None:
    if not snap or not snap["positions"]:
        st.info("ไม่มีโพซิชันที่เปิดอยู่", icon=":material/inbox:")
        return
    df = D.positions_frame(snap["positions"])
    st.dataframe(
        df,
        hide_index=True,
        width="stretch",
        column_config={
            "ticket": st.column_config.NumberColumn("Ticket", format="%d"),
            "symbol": "สัญลักษณ์",
            "side": "ทิศ",
            "volume": st.column_config.NumberColumn("Lot", format="%.2f"),
            "price_open": st.column_config.NumberColumn("ราคาเปิด", format="%.5g"),
            "sl": st.column_config.NumberColumn("SL", format="%.5g"),
            "tp": st.column_config.NumberColumn("TP", format="%.5g"),
            "profit": st.column_config.NumberColumn("กำไร/ขาดทุน", format="%+.2f"),
            "risk_pct": st.column_config.NumberColumn("เสี่ยง %", format="%.2f", help="0 = SL อยู่ที่จุดคุ้มทุนแล้ว"),
            "own": st.column_config.CheckboxColumn("ของ EA", help="เปิดโดย EA นี้ (magic number ตรงกัน)"),
        },
    )
    naked = df[df["sl"].isna()]
    if not naked.empty:
        st.error(f"โพซิชันไม่มี SL: {', '.join(map(str, naked['ticket']))} · ระบบจะไม่เปิดออเดอร์ใหม่จนกว่าจะตั้ง SL",
                 icon=":material/warning:")


def render_news() -> None:
    latest = JOURNAL.get_json("calendar_latest")
    if not latest or not latest.get("events"):
        st.info("ยังไม่มีข้อมูลปฏิทินข่าว · ต้องรัน `ea-cli monitor` และติดตั้ง Service ปฏิทินใน MT5 ตามคู่มือ",
                icon=":material/info:")
        return
    source = {"mt5": "MT5", "forexfactory": "ForexFactory (สำรอง)"}.get(latest.get("source"), "ไม่มี")
    st.caption(f"แหล่งข้อมูล: {source} · อัปเดต {local_time(latest.get('generated_utc'))} · "
               "🚫 = ข่าวที่ทำให้ห้ามเปิดไม้ใหม่อยู่ตอนนี้ · แสดง 12 ชม. ที่ผ่านมาถึง 48 ชม. ข้างหน้า")
    impacts = st.multiselect("ระดับข่าว", ["high", "medium", "low"], default=["high", "medium"], key="news_impacts",
                             format_func=lambda x: {"high": "High", "medium": "Medium", "low": "Low"}[x])
    df = D.calendar_frame(latest["events"], DCFG.timezone, impacts)
    if df.empty:
        st.caption("ไม่มีข่าวตามตัวกรองนี้")
        return
    st.dataframe(
        df.drop(columns=["in_blackout"]),
        hide_index=True,
        width="stretch",
        placeholder="–",
        column_config={
            "time": st.column_config.DatetimeColumn("เวลา", format="ddd DD MMM HH:mm"),
            "currency": "สกุลเงิน",
            "impact": "ระดับ",
            "title": "ข่าว",
            "actual": "ค่าจริง",
            "forecast": "ค่าคาด",
            "previous": "ค่าก่อน",
            "vs_forecast": "เทียบค่าคาด",
        },
    )


def render_decisions() -> None:
    df = D.decisions_frame(JOURNAL.recent_decisions(DCFG.decisions_limit), DCFG.timezone)
    if df.empty:
        st.info("ยังไม่มีการตัดสินใจในบันทึก", icon=":material/inbox:")
        return

    f1, f2 = st.columns(2)
    statuses = f1.multiselect("สถานะ", sorted(df["status"].unique()), key="dec_status", placeholder="ทั้งหมด")
    symbols = f2.multiselect("สัญลักษณ์", sorted(s for s in df["symbol"].unique() if s), key="dec_symbol",
                             placeholder="ทั้งหมด")
    mask = df["status"].isin(statuses) if statuses else df["status"].notna()
    if symbols:
        mask &= df["symbol"].isin(symbols)
    view = df[mask].reset_index(drop=True)

    latest_ai = JOURNAL.get_json("ai_cycle_latest") or {}
    tokens = JOURNAL.get_json(f"ai_tokens_month:{datetime.now(timezone.utc):%Y-%m}") or {}
    t = st.columns(4)
    t[0].metric("Token เดือนนี้ (input)", f"{tokens.get('input_tokens', 0):,}", border=True)
    t[1].metric("Token เดือนนี้ (output)", f"{tokens.get('output_tokens', 0):,}", border=True)
    t[2].metric("Token เดือนนี้ (cache read)", f"{tokens.get('cache_read_input_tokens', 0):,}", border=True)
    t[3].metric("โมเดล AI", latest_ai.get("model") or "–", border=True)

    counts = view["status"].value_counts()
    k = st.columns(4)
    k[0].metric("ทั้งหมด", len(view), border=True)
    k[1].metric("อนุมัติ", int(counts.get("APPROVED", 0)), border=True)
    k[2].metric("ปฏิเสธ", int(counts.get("REJECTED", 0)), border=True)
    k[3].metric("HOLD", int(counts.get("HOLD", 0)), border=True)

    left, right = st.columns([2, 1], gap="large")
    with left:
        st.caption("ติ๊กช่องซ้ายสุดของแถวเพื่อดูเหตุผลของ AI และผลของแต่ละด่าน")
        event = st.dataframe(
            view.drop(columns=["_rejections", "_metrics", "rationale"]),
            hide_index=True,
            width="stretch",
            height=360,
            key="dec_table",
            on_select="rerun",
            selection_mode="single-row",
            placeholder="–",
            column_config={
                "id": st.column_config.NumberColumn("#", format="%d"),
                "time": st.column_config.DatetimeColumn("เวลา", format="DD MMM HH:mm"),
                "symbol": "สัญลักษณ์",
                "action": "AI เสนอ",
                "status": "ผล",
                "confidence": st.column_config.NumberColumn("มั่นใจ", format="%d"),
                "volume": st.column_config.NumberColumn("Lot", format="%.2f"),
                "rr": st.column_config.NumberColumn("R:R", format="%.2f"),
                "risk_pct": st.column_config.NumberColumn("เสี่ยง %", format="%.2f"),
                "reasons": "ด่านที่ไม่ผ่าน",
                "order": "ออเดอร์",
            },
        )
    with right:
        st.markdown("**ด่านที่ปฏิเสธบ่อย**")
        rc = D.rejection_counts(view)
        if rc.empty:
            st.caption("ยังไม่มีการปฏิเสธ")
        else:
            st.altair_chart(C.rejections_chart(rc, theme()), width="stretch")

    rows = event.selection.rows if event else []
    if rows:
        row = view.iloc[rows[0]]
        with st.container(border=True):
            st.markdown(f"**#{row['id']} · {row['symbol']} {row['action']} → {row['status']}**")
            st.markdown(f"> {row['rationale'] or '(ไม่มีเหตุผลแนบมา)'}")
            for r in row["_rejections"]:
                st.markdown(f"- ❌ `{r['code']}` {r['message']}")
            if row["_metrics"]:
                with st.expander("ตัวเลขที่ Risk Engine ใช้ตัดสิน"):
                    st.json(row["_metrics"])


def render_controls(kill: dict | None) -> None:
    st.markdown("#### Kill switch")
    if kill:
        st.error(f"เปิดอยู่: {kill.get('reason')} · ตั้งแต่ {local_time(kill.get('since'))}", icon=":material/block:")
        st.markdown("การปลดต้องทำบนเครื่อง VPS โดยคนเท่านั้น:")
        st.code("ea-cli kill off", language="bash")
        if DEMO and st.button("ปลด (มีเฉพาะในโหมดสาธิต)", icon=":material/science:"):
            JOURNAL.release_kill_switch()
            st.rerun()
    else:
        st.caption("หยุดการเปิดออเดอร์ใหม่ทั้งหมดทันที (ไม่ปิดโพซิชันเดิม เพราะทุกโพซิชันมี SL ที่โบรกเกอร์อยู่แล้ว)")
        with st.form("kill_form", border=True):
            reason = st.text_input("เหตุผล", placeholder="เช่น ข่าว NFP / ระบบทำงานผิดปกติ")
            confirm = st.checkbox("ยืนยันว่าต้องการหยุดรับออเดอร์ใหม่")
            submitted = st.form_submit_button("หยุดการเทรด", icon=":material/block:", type="primary")
        if submitted:
            if not confirm:
                st.warning("กรุณาติ๊กยืนยันก่อน", icon=":material/warning:")
            else:
                JOURNAL.engage_kill_switch(f"dashboard: {reason.strip() or 'ไม่ระบุเหตุผล'}")
                st.toast("เปิด Kill switch แล้ว", icon=":material/block:")
                st.rerun()

    st.markdown("#### ค่าเพดานความเสี่ยงที่ใช้อยู่")
    r = CFG.risk
    table_col, _ = st.columns([1, 1])
    table_col.dataframe(
        [
            {"กฎ": "ความเสี่ยงต่อไม้", "ค่า": f"{r.risk_per_trade_pct}%"},
            {"กฎ": "Portfolio heat สูงสุด", "ค่า": f"{r.max_portfolio_heat_pct}%"},
            {"กฎ": "Net currency exposure สูงสุด", "ค่า": f"±{r.max_currency_exposure_pct}%"},
            {"กฎ": "ขาดทุนต่อวันสูงสุด", "ค่า": f"{r.max_daily_loss_pct}% (แล้วเปิด kill switch)"},
            {"กฎ": "R:R ขั้นต่ำ", "ค่า": f"{r.min_reward_risk}"},
            {"กฎ": "ความมั่นใจขั้นต่ำ", "ค่า": f"{r.min_confidence}/10"},
            {"กฎ": "โพซิชันพร้อมกันสูงสุด", "ค่า": f"{r.max_open_positions}"},
            {"กฎ": "Correlated risk สูงสุด", "ค่า": f"{r.max_correlated_risk_pct}% (ρ ≥ {r.correlation_threshold})"},
        ],
        hide_index=True,
        width="stretch",
    )
    st.caption("แก้ค่าได้ใน `config/settings.toml` แล้วรีสตาร์ท MCP server / worker")


# --------------------------------------------------------------------------- page
def live_page() -> None:
    if DEMO:
        demo_data.tick(JOURNAL)  # stands in for `ea-cli monitor`
    snap = JOURNAL.latest_snapshot()
    kill = JOURNAL.kill_switch()  # read directly: fresher than the snapshot
    age = D.heartbeat_age(snap["ts"]) if snap else None

    render_header(snap, kill, age)
    if snap:
        render_kpis(snap)
    else:
        st.info("ยังไม่มี snapshot · บนเครื่องที่มี MT5 ให้รัน `ea-cli monitor` เพื่อส่งข้อมูลมาที่แดชบอร์ด",
                icon=":material/info:")
    render_charts(snap)

    t_pos, t_news, t_dec, t_ctl = st.tabs(["โพซิชัน", "ข่าว", "การตัดสินใจของ AI", "ควบคุม"], key="main_tabs",
                                          on_change="rerun")
    with t_news:
        render_news()
    with t_pos:
        render_positions(snap)
    with t_dec:
        render_decisions()
    with t_ctl:
        render_controls(kill)

    source = "ข้อมูลสมมติ (demo)" if DEMO else f"journal: `{CFG.journal_path}`"
    st.caption(f"รีเฟรชอัตโนมัติทุก {DCFG.refresh_seconds} วินาที · เวลาแสดงเป็น {DCFG.timezone} · "
               f"{source} · {datetime.now(timezone.utc):%H:%M:%S} UTC")


def main(demo: bool = False) -> None:
    global CFG, JOURNAL, DCFG, DEMO
    st.set_page_config(page_title="EA Dashboard", page_icon="📈", layout="wide")
    DEMO = demo
    if demo:
        CFG = AppConfig()
        JOURNAL = get_demo_journal()
    else:
        CFG = get_config(_config_path())
        JOURNAL = get_journal(CFG.journal_path)
    DCFG = CFG.dashboard
    st.fragment(live_page, run_every=DCFG.refresh_seconds)()


if __name__ == "__main__":
    main(demo=os.environ.get("EA_DEMO") == "1")
