"""Altair charts for the dashboard.

Colours come from the validated reference palette (slots 1-2 for the equity
lines, blue/red diverging poles for exposure), with separate light and dark
steps. Text always uses ink colours, never series colours.
"""

from __future__ import annotations

import altair as alt
import pandas as pd

PALETTES = {
    "light": {
        "surface": "#ffffff",
        "ink": "#191919",
        "ink2": "#666666",
        "grid": "#e7e7e7",
        "axis": "#c2c2c2",
        "s1": "#257de0",
        "s2": "#f47230",
        "pos": "#257de0",
        "neg": "#ec4647",
        "critical": "#dc3c3d",
    },
    "dark": {
        "surface": "#191919",
        "ink": "#efefef",
        "ink2": "#9c9c9c",
        "grid": "#303030",
        "axis": "#474747",
        "s1": "#338ced",
        "s2": "#e76624",
        "pos": "#338ced",
        "neg": "#eb6263",
        "critical": "#dc3c3d",
    },
}

FONT = 'system-ui, -apple-system, "Segoe UI", "Noto Sans Thai", "Leelawadee UI", sans-serif'


def _style(chart: alt.Chart | alt.LayerChart, p: dict[str, str]) -> alt.Chart | alt.LayerChart:
    return (
        chart.configure(background="transparent", font=FONT)
        .configure_view(strokeWidth=0)
        .configure_axis(
            gridColor=p["grid"],
            gridWidth=1,
            domainColor=p["axis"],
            tickColor=p["axis"],
            labelColor=p["ink2"],
            titleColor=p["ink2"],
            labelFontSize=11,
            titleFontSize=11,
            titleFontWeight="normal",
        )
        .configure_legend(labelColor=p["ink2"], titleColor=p["ink2"], orient="top", title=None, symbolStrokeWidth=2)
    )


def equity_chart(df: pd.DataFrame, theme: str, currency: str = "") -> alt.LayerChart:
    """Equity and balance on one axis, crosshair tooltip, direct labels at line ends."""
    p = PALETTES[theme]
    color = alt.Color(
        "series:N",
        scale=alt.Scale(domain=["Equity", "Balance"], range=[p["s1"], p["s2"]]),
        legend=alt.Legend(title=None),
    )
    x = alt.X("time:T", title=None, axis=alt.Axis(grid=False, format="%d %b %H:%M", labelOverlap=True, tickCount=6))
    y = alt.Y("value:Q", title=currency or None, scale=alt.Scale(zero=False, nice=True), axis=alt.Axis(tickCount=5))

    base = alt.Chart(df).encode(x=x, y=y, color=color)
    lines = base.mark_line(strokeWidth=2, interpolate="monotone")

    hover = alt.selection_point(fields=["time"], nearest=True, on="pointerover", clear="pointerout", empty=False)
    wide = df.pivot_table(index="time", columns="series", values="value").reset_index()
    tooltip = [alt.Tooltip("time:T", title="เวลา", format="%d %b %H:%M")] + [
        alt.Tooltip(f"{s}:Q", title=s, format=",.2f") for s in ("Equity", "Balance") if s in wide.columns
    ]
    rule = (
        alt.Chart(wide)
        .mark_rule(color=p["axis"], strokeWidth=1)
        .encode(x="time:T", opacity=alt.condition(hover, alt.value(1), alt.value(0)), tooltip=tooltip)
        .add_params(hover)
    )
    points = base.mark_point(filled=True, size=64, stroke=p["surface"], strokeWidth=2).encode(
        opacity=alt.condition(hover, alt.value(1), alt.value(0))
    ).transform_filter(hover)

    last = df.sort_values("time").groupby("series", as_index=False).tail(1)
    labels = (
        alt.Chart(last)
        .mark_text(align="left", dx=6, fontSize=11, color=p["ink2"])
        .encode(x="time:T", y="value:Q", text="series:N")
    )
    chart = alt.layer(lines, rule, points, labels).properties(height=280)
    return _style(chart, p)


def exposure_chart(df: pd.DataFrame, limit: float, theme: str) -> alt.LayerChart:
    """Diverging bars of net exposure per currency with the ±limit marked."""
    p = PALETTES[theme]
    span = max(limit * 1.4, float(df["pct"].abs().max()) * 1.15 if not df.empty else limit)
    y = alt.Y("name:N", sort=list(df["name"]), title=None, scale=alt.Scale(paddingInner=0.4, paddingOuter=0.2),
              axis=alt.Axis(ticks=False, domain=False, labelPadding=6))
    x = alt.X("pct:Q", title="% ของพอร์ตที่เสี่ยง", scale=alt.Scale(domain=[-span, span]),
              axis=alt.Axis(format="+.1f", tickCount=5))
    color = alt.Color("direction:N", scale=alt.Scale(domain=["Long", "Short"], range=[p["pos"], p["neg"]]),
                      legend=alt.Legend(title=None))
    tooltip = [
        alt.Tooltip("name:N", title="สกุลเงิน/สินทรัพย์"),
        alt.Tooltip("pct:Q", title="Exposure %", format="+.2f"),
        alt.Tooltip("direction:N", title="ทิศ"),
    ]
    # One bar layer (split filtered layers break the shared band scale); the 4px
    # rounding sits on the data end, whichever side of zero that is.
    bars = (
        alt.Chart(df)
        .mark_bar(
            cornerRadiusTopRight=alt.expr("datum.pct > 0 ? 4 : 0"),
            cornerRadiusBottomRight=alt.expr("datum.pct > 0 ? 4 : 0"),
            cornerRadiusTopLeft=alt.expr("datum.pct < 0 ? 4 : 0"),
            cornerRadiusBottomLeft=alt.expr("datum.pct < 0 ? 4 : 0"),
        )
        .encode(y=y, x=x, color=color, tooltip=tooltip)
    )
    text = (
        alt.Chart(df)
        .mark_text(fontSize=11, color=p["ink"], dx=alt.expr("datum.pct > 0 ? 6 : -6"),
                   align=alt.expr("datum.pct > 0 ? 'left' : 'right'"))
        .encode(y=y, x="pct:Q", text="label:N")
    )
    limits = pd.DataFrame({"pct": [-limit, limit]})
    lim = alt.Chart(limits).mark_rule(color=p["ink2"], strokeDash=[4, 3], strokeWidth=1).encode(x="pct:Q")
    zero = alt.Chart(pd.DataFrame({"pct": [0.0]})).mark_rule(color=p["axis"], strokeWidth=1).encode(x="pct:Q")
    chart = alt.layer(zero, lim, bars, text).properties(height=alt.Step(36))
    return _style(chart, p)


def rejections_chart(df: pd.DataFrame, theme: str) -> alt.LayerChart:
    """How often each guardrail fired (one hue: it is a magnitude, not an identity)."""
    p = PALETTES[theme]
    y = alt.Y("code:N", sort="-x", title=None, scale=alt.Scale(paddingInner=0.4, paddingOuter=0.2),
              axis=alt.Axis(ticks=False, domain=False, labelPadding=6, labelLimit=220))
    x = alt.X("count:Q", title="จำนวนครั้ง", axis=alt.Axis(tickMinStep=1, format="d"))
    base = alt.Chart(df).encode(y=y, x=x)
    bars = base.mark_bar(color=p["s1"], cornerRadiusTopRight=4, cornerRadiusBottomRight=4).encode(
        tooltip=[alt.Tooltip("code:N", title="ด่าน"), alt.Tooltip("count:Q", title="ครั้ง")]
    )
    text = base.mark_text(align="left", dx=6, fontSize=11, color=p["ink"]).encode(text="count:Q")
    return _style(alt.layer(bars, text).properties(height=alt.Step(30)), p)
