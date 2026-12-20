"""Plotly figures for one stock's backtest (no Streamlit dependency)."""
import pandas as pd
import plotly.graph_objects as go

from .backtest import Summary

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


def investment_figure(rows: list[dict], freq: str, title: str) -> go.Figure | None:
    """Bar chart of money invested per day or month (+ cumulative line).

    `rows` are backtest rows (one stock, or all stocks to get the sum). `freq` is "Day" or "Month".
    Returns None when there are no buys.
    """
    buys = [r for r in rows if r["Action"] == "BUY"]
    if not buys:
        return None

    df = pd.DataFrame(buys)
    df["Date"] = pd.to_datetime(df["Date"])
    df["Period"] = df["Date"].dt.to_period("M").dt.to_timestamp() if freq == "Month" else df["Date"].dt.normalize()
    g = (df.groupby("Period")
           .agg(Amount=("NewInvestment", "sum"), Buys=("NewInvestment", "size"),
                Stocks=("Stock", "nunique"), Units=("UnitsBought", "sum"))
           .sort_index())
    g["Cumulative"] = g["Amount"].cumsum()
    fmt = "%b %Y" if freq == "Month" else "%d-%b-%Y"

    fig = go.Figure()
    fig.add_bar(
        x=g.index, y=g["Amount"], name=f"Invested ({freq.lower()})", marker_color=BLUE,
        customdata=g[["Buys", "Stocks", "Units", "Cumulative"]].to_numpy(),
        hovertemplate=("%{x|" + fmt + "}<br>Invested %{y:,.0f}<br>Buys %{customdata[0]} | "
                       "Stocks %{customdata[1]} | Units %{customdata[2]:,.0f}"
                       "<br>Cumulative %{customdata[3]:,.0f}<extra></extra>"),
    )
    fig.add_scatter(x=g.index, y=g["Cumulative"], name="Cumulative invested", mode="lines+markers",
                    yaxis="y2", line=dict(color=AMBER, width=2), marker=dict(size=5),
                    hovertemplate="Cumulative %{y:,.0f}<extra></extra>")
    fig.update_layout(
        title=title, height=420, margin=dict(t=60, b=60, l=10, r=10), bargap=0.25,
        hovermode="x unified" if freq == "Month" else "closest",
        legend=dict(orientation="h", yanchor="top", y=-0.15, xanchor="left", x=0),
        yaxis=dict(title="Invested per " + freq.lower()),
        yaxis2=dict(title="Cumulative", overlaying="y", side="right", showgrid=False),
        xaxis=dict(type="date", tickformat="%b %Y" if freq == "Month" else "%d-%b"),
    )
    return fig
