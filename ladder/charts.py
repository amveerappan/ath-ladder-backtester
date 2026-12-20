"""Plotly figures for one stock's backtest (no Streamlit dependency)."""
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
        height=340, margin=dict(t=60, b=10, l=10, r=10), hovermode="closest",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        yaxis=dict(title="Price"),
    )
    return fig
