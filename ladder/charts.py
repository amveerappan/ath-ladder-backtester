"""Plotly figures for one stock's backtest (no Streamlit dependency)."""
import math

import pandas as pd
import plotly.graph_objects as go

from .backtest import Summary
from .tables import inr

BLUE, GREEN, RED, AMBER, SLATE = "#2563eb", "#16a34a", "#dc2626", "#f59e0b", "#64748b"


def pie_figure(s: Summary) -> go.Figure | None:
    """Invested (blue) + profit (green), or value retained (blue) + loss (red)."""
    if s.invested <= 0:
        return None
    if s.pnl >= 0:
        labels, values, colors = ["Invested", "Profit"], [s.invested, s.pnl], [BLUE, GREEN]
    else:
        labels, values, colors = ["Invested (value retained)", "Loss"], [s.value, -s.pnl], [BLUE, RED]

    fig = go.Figure(go.Pie(
        labels=labels,
        values=values,
        marker=dict(colors=colors),
        sort=False,
        texttemplate="%{label}<br>%{value:,.0f} (%{percent})",
    ))
    fig.update_layout(
        title=f"{s.symbol}: invested {s.invested:,.0f} → final {s.value:,.0f} ({s.pnl_pct:+.1f}%)",
        height=340, margin=dict(t=60, b=10, l=10, r=10), showlegend=False,
    )
    return fig


def price_figure(symbol: str, rows: list[dict]) -> go.Figure:
    """Daily close, the ATH level driving the ladder, new-ATH markers and buy markers."""
    dates = [r["Date"] for r in rows]
    fig = go.Figure()
    fig.add_scatter(x=dates, y=[r["Close"] for r in rows], mode="lines", name="Close",
                    line=dict(color=SLATE, width=1.5),
                    hovertemplate="%{x|%d-%b-%Y}<br>Close %{y:,.2f}<extra></extra>")
    fig.add_scatter(x=dates, y=[r["ATH"] for r in rows], mode="lines", name="ATH level",
                    line=dict(color=AMBER, width=1.5, dash="dash", shape="hv"),
                    hovertemplate="ATH %{y:,.2f}<extra></extra>")

    ath_rows = [r for r in rows if r["Action"] == "NEW_ATH"]
    if ath_rows:
        fig.add_scatter(x=[r["Date"] for r in ath_rows], y=[r["ATH"] for r in ath_rows],
                        mode="markers", name="New ATH",
                        marker=dict(symbol="star", size=11, color=AMBER, line=dict(color="white", width=1)),
                        hovertemplate="%{x|%d-%b-%Y}<br>New ATH %{y:,.2f}<extra></extra>")

    buys = [r for r in rows if r["Action"] == "BUY"]
    if buys:
        fig.add_scatter(
            x=[r["Date"] for r in buys],
            y=[r["NewInvestment"] / r["UnitsBought"] for r in buys],
            customdata=[[r["UnitsBought"], r["NewInvestment"], r["Reason"]] for r in buys],
            mode="markers", name="Buy",
            marker=dict(symbol="triangle-up", size=13, color=GREEN, line=dict(color="white", width=1)),
            hovertemplate=("%{x|%d-%b-%Y}<br>BUY %{customdata[0]} units @ %{y:,.2f}"
                           "<br>Amount %{customdata[1]:,.0f}<br>%{customdata[2]}<extra></extra>"),
        )

    fig.update_layout(
        title=f"{symbol}: price, ATH and buys",
        height=360, margin=dict(t=50, b=60, l=10, r=10), hovermode="closest",
        legend=dict(orientation="h", yanchor="top", y=-0.12, xanchor="left", x=0),
        yaxis=dict(title="Price"),
    )
    return fig


def _inr_short(v: float) -> str:
    """Indian short form: 12.5 L (lakh), 3.4 Cr (crore); plain digits below a lakh."""
    a = abs(v)
    if a >= 1e7:
        return f"{v / 1e7:.2f}".rstrip("0").rstrip(".") + " Cr"
    if a >= 1e5:
        return f"{v / 1e5:.2f}".rstrip("0").rstrip(".") + " L"
    return inr(v, 0)


def _inr_ticks(vmax: float, n: int = 5) -> tuple[list[float], list[str]]:
    """Round tick values from 0 up to just above `vmax`, labelled in lakh / crore."""
    if vmax <= 0:
        return [0.0], ["0"]
    raw = vmax / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    vals = [step * i for i in range(int(vmax // step) + 2)]
    return vals, [_inr_short(v) for v in vals]


def _money(v: float) -> str:
    return f"₹{inr(v, 0)} ({_inr_short(v)})"


def investment_figure(rows: list[dict], freq: str, title: str) -> go.Figure | None:
    """Bars of money invested per day / month, plus lines for total invested so far and the
    current market value of those holdings. Axes are in lakh / crore.

    `rows` are ALL backtest rows (every day, not just buys) of one stock, or of all stocks to get the
    sum. `freq` is "Day" or "Month". Returns None when there are no buys.
    """
    if not any(r["Action"] == "BUY" for r in rows):
        return None

    df = pd.DataFrame(rows)
    df["Date"] = pd.to_datetime(df["Date"])
    df["Period"] = df["Date"].dt.to_period("M").dt.to_timestamp() if freq == "Month" else df["Date"].dt.normalize()
    periods = sorted(df["Period"].unique())

    buys = df[df["Action"] == "BUY"]
    g = (buys.groupby("Period")
             .agg(Amount=("NewInvestment", "sum"), Buys=("NewInvestment", "size"),
                  Stocks=("Stock", "nunique"), Units=("UnitsBought", "sum"))
             .reindex(periods, fill_value=0))

    # position at the end of each period: last known value per stock, carried forward, summed over stocks
    def stock_total(col: str) -> pd.Series:
        last = df.sort_values("Date").groupby(["Period", "Stock"])[col].last().unstack()
        return last.reindex(periods).ffill().fillna(0.0).sum(axis=1)

    g["Cumulative"] = stock_total("InvestedAmount")
    g["Value"] = stock_total("CurrentValue")
    fmt = "%b %Y" if freq == "Month" else "%d-%b-%Y"
    x = list(g.index)

    fig = go.Figure()
    fig.add_bar(
        x=x, y=g["Amount"], name=f"Invested this {freq.lower()}", marker_color=BLUE,
        customdata=[f"{_money(a)}<br>{int(b)} buys | {int(s)} stocks | {int(u):,} units"
                    for a, b, s, u in zip(g["Amount"], g["Buys"], g["Stocks"], g["Units"])],
        hovertemplate="%{customdata}<extra>Invested this " + freq.lower() + "</extra>",
    )
    fig.add_scatter(x=x, y=g["Cumulative"], name="Total invested so far", mode="lines", yaxis="y2",
                    line=dict(color=AMBER, width=2, shape="hv"),
                    customdata=[_money(v) for v in g["Cumulative"]],
                    hovertemplate="%{customdata}<extra>Total invested</extra>")
    fig.add_scatter(x=x, y=g["Value"], name="Current value of holdings", mode="lines", yaxis="y2",
                    line=dict(color=GREEN, width=2.5),
                    customdata=[_money(v) for v in g["Value"]],
                    hovertemplate="%{customdata}<extra>Value of holdings</extra>")

    bar_vals, bar_text = _inr_ticks(float(g["Amount"].max()))
    line_vals, line_text = _inr_ticks(float(max(g["Cumulative"].max(), g["Value"].max())))
    fig.update_layout(
        title=title, height=460, margin=dict(t=60, b=70, l=10, r=10), bargap=0.25, hovermode="x unified",
        legend=dict(orientation="h", yanchor="top", y=-0.15, xanchor="left", x=0),
        yaxis=dict(title=f"Invested per {freq.lower()} (₹)", tickmode="array", tickvals=bar_vals,
                   ticktext=bar_text, range=[0, bar_vals[-1]]),
        yaxis2=dict(title="Total invested / value (₹)", overlaying="y", side="right", showgrid=False,
                    tickmode="array", tickvals=line_vals, ticktext=line_text, range=[0, line_vals[-1]]),
        xaxis=dict(type="date", tickformat="%b %Y" if freq == "Month" else "%d-%b"),
    )
    return fig
