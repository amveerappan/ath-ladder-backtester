"""Streamlit UI for the ATH drawdown-ladder backtester. Run: streamlit run app.py"""
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from ladder.backtest import Summary, run_backtest
from ladder.charts import pie_figure, price_figure
from ladder.metrics import xirr
from ladder.config import EPS, Config
from ladder.data import fetch_bars
from ladder.symbols import load_symbols

STOCKS_FILE = Path(__file__).parent / "okstocks.txt"

st.set_page_config(page_title="OK Soldier ATH BackTester", layout="wide")
st.title("OK Soldier ATH BackTester")
st.caption("Enter an Indian (NSE/BSE) or global ticker, or **ALL** to run every stock in `okstocks.txt`.")

with st.form("backtest_form"):
    c1, c2 = st.columns(2)
    symbol_input = c1.text_input("Stock Name / Ticker", value="NSE:APOLLO",
                                 placeholder="e.g. NSE:SANSERA, BOM:540879, AAPL, or ALL")
    d1, d2 = c2.columns(2)
    start_date = d1.date_input("Start Date", value=date(2026, 1, 1),
                               max_value=date.today(), format="DD/MM/YYYY")
    end_date = d2.date_input("End Date", value=date.today(),
                             max_value=date.today(), format="DD/MM/YYYY")
    with st.expander("Advanced Settings (Optional)"):
        a1, a2 = st.columns(2)
        balance = a1.number_input("Initial Balance (per stock)", min_value=1000.0, value=100_000.0, step=5000.0)
        max_days = a2.number_input("Max Days below ATH", min_value=1, value=100, step=5)
        show_all = st.checkbox("Show all rows (not just buys)", value=False)
        show_charts = st.checkbox("Show charts", value=True)
    run_btn = st.form_submit_button("Run Backtest", type="primary")


def inr(x: float, decimals: int = 2) -> str:
    """Format a number with Indian digit grouping, e.g. 12,34,567.89."""
    whole, _, frac = f"{abs(x):.{decimals}f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if x < 0 else "") + whole + (f".{frac}" if frac else "")


@st.cache_data(ttl=3600, show_spinner=False)
def cached_bars(symbol: str, start_iso: str, cfg: Config):
    return fetch_bars(symbol, datetime.fromisoformat(start_iso), cfg)


def backtest_one(symbol: str, start: datetime, end: datetime, bal: float, cfg: Config):
    yahoo_symbol, bars = cached_bars(symbol, start.isoformat(), cfg)
    return run_backtest(symbol, yahoo_symbol, bars, start, end, bal, cfg)


TABLE_COLS = [
    "Date", "Close", "ATH", "UnitsBought", "NewInvestment", "BaseAllocation",
    "InvestedAmount", "RemainAmount", "CurrentValue", "UnrealizedP&L", "P&L%", "Reason",
]


def show_table(df: pd.DataFrame, with_stock: bool = False):
    if df.empty:
        st.info("No buy signals in this period.")
        return
    money = st.column_config.NumberColumn(format="%.2f")
    st.dataframe(
        df[(["Stock"] if with_stock else []) + TABLE_COLS],
        width="stretch",
        hide_index=True,
        column_config={
            "Date": st.column_config.DateColumn(format="DD-MM-YYYY"),
            "UnitsBought": st.column_config.NumberColumn(format="%d"),
            "P&L%": st.column_config.NumberColumn(format="%+.2f%%"),
            **{c: money for c in ("Close", "ATH", "NewInvestment", "BaseAllocation", "InvestedAmount",
                                  "RemainAmount", "CurrentValue", "UnrealizedP&L")},
        },
    )


def trade_table(rows: list[dict], everything: bool) -> pd.DataFrame:
    return pd.DataFrame(rows if everything else [r for r in rows if r["Action"] == "BUY"])


def fmt_xirr(v: float | None) -> str:
    return "n/a" if v is None else f"{v:+.1f}%"


def rank_buckets(ranked: list[Summary], size: int = 10) -> pd.DataFrame:
    """Share of total current value held by each block of `size` stocks (ranked by value)."""
    total = sum(x.value for x in ranked)
    out = []
    for i in range(0, len(ranked), size):
        chunk = ranked[i:i + size]
        v = sum(x.value for x in chunk)
        out.append({"Stocks": f"{i + 1}-{i + len(chunk)}", "Value": v,
                    "% of Value": v / total * 100.0 if total > EPS else 0.0})
    return pd.DataFrame(out)


def draw_stock(s: Summary, rows: list[dict], side_by_side: bool = False):
    pie, line = pie_figure(s), price_figure(s.symbol, rows)

    def draw_pie():
        if pie:
            st.plotly_chart(pie, width="stretch", key=f"pie_{s.symbol}")
        else:
            st.info(f"{s.symbol}: no buys in this period.")

    def draw_line():
        st.plotly_chart(line, width="stretch", key=f"px_{s.symbol}")

    if side_by_side:
        left, right = st.columns([1, 2])
        with left:
            draw_pie()
        with right:
            draw_line()
    else:
        draw_pie()
        draw_line()


if run_btn:
    raw = symbol_input.strip().upper()
    if not raw:
        st.error("Please enter a ticker (e.g. NSE:APOLLO) or ALL.")
        st.stop()

    if end_date < start_date:
        st.error("End date cannot be before the start date.")
        st.stop()

    start = datetime.combine(start_date, datetime.min.time())
    end = datetime.combine(end_date, datetime.min.time())
    cfg = replace(Config(), max_days_since_ath=int(max_days))
    symbols = [raw]
    if raw == "ALL":
        try:
            symbols = load_symbols(STOCKS_FILE)
        except Exception as exc:
            st.error(f"File error: {exc}")
            st.stop()
        if not symbols:
            st.error(f"`{STOCKS_FILE.name}` is empty. Add one ticker per line.")
            st.stop()

    all_rows: list[dict] = []
    summaries: list[Summary] = []
    errors: list[str] = []
    progress = st.progress(0.0, text="Starting...")
    for i, sym in enumerate(symbols, 1):
        progress.progress(i / len(symbols), text=f"{sym} ({i}/{len(symbols)})")
        try:
            rows, summ = backtest_one(sym, start, end, float(balance), cfg)
            all_rows += rows
            summaries.append(summ)
        except Exception as exc:
            errors.append(f"{sym}: {exc}")
    progress.empty()

    if not summaries:
        st.error("No stocks succeeded. " + " | ".join(errors))
        st.stop()
    if errors:
        st.warning("Skipped: " + " ; ".join(errors))

    invested = sum(s.invested for s in summaries)
    value = sum(s.value for s in summaries)
    pnl_pct = (value - invested) / invested * 100.0 if invested > EPS else 0.0
    label = raw if len(symbols) == 1 else f"ALL ({len(summaries)}/{len(symbols)} stocks)"
    as_of = max(s.last_bar for s in summaries)
    overall_xirr = xirr([f for x in summaries for f in x.flows])
    st.success(f"**{label}** | As of **{as_of:%d-%m-%Y}** | Invested: **{inr(invested)}** | "
               f"Current Value: **{inr(value)}** | Profit %: **{pnl_pct:+.2f}%** | "
               f"XIRR: **{fmt_xirr(overall_xirr)}**")

    late = [s for s in summaries if (s.first_bar - start).days > 7]
    if late:
        st.info("Limited history (data starts later than the start date): "
                + ", ".join(f"{s.symbol} ({s.first_bar:%d-%m-%Y})" for s in late))

    trades_df = trade_table(all_rows, show_all)
    rows_by_symbol: dict[str, list[dict]] = {}
    for r in all_rows:
        rows_by_symbol.setdefault(r["Stock"], []).append(r)
    ranked = sorted(summaries, key=lambda x: x.value, reverse=True)

    if len(symbols) == 1:
        s = summaries[0]
        if show_charts:
            draw_stock(s, rows_by_symbol[s.symbol], side_by_side=True)
        show_table(trades_df)
    else:
        tab_sum, tab_trades, tab_charts = st.tabs(["Per-stock summary", "Trades", "Charts"])
        with tab_sum:
            total_value = sum(x.value for x in ranked)
            fields = ["symbol", "last_close", "ath", "trades", "shares", "invested", "value", "pnl", "pnl_pct", "xirr"]
            sdf = pd.DataFrame([
                {**{c: getattr(x, c) for c in fields},
                 "pct_value": x.value / total_value * 100.0 if total_value > EPS else 0.0}
                for x in ranked
            ])[["symbol", "last_close", "ath", "trades", "shares", "invested", "value",
                "pct_value", "pnl", "pnl_pct", "xirr"]]
            one = lambda label: st.column_config.NumberColumn(label, format="%.1f")
            zero = lambda label: st.column_config.NumberColumn(label, format="%.0f")
            st.dataframe(
                sdf,
                width="stretch",
                hide_index=True,
                column_config={
                    "symbol": "Stock",
                    "last_close": one("Close"),
                    "ath": one("ATH"),
                    "trades": st.column_config.NumberColumn("Trades", format="%d"),
                    "shares": st.column_config.NumberColumn("Units", format="%d"),
                    "invested": one("Invested"),
                    "value": zero("Value"),
                    "pct_value": st.column_config.NumberColumn("% of Value", format="%.1f%%"),
                    "pnl": zero("P&L"),
                    "pnl_pct": st.column_config.NumberColumn("P&L %", format="%+.1f%%"),
                    "xirr": st.column_config.NumberColumn("XIRR", format="%+.1f%%"),
                },
            )
            st.markdown("**Value concentration by rank** (stocks ranked by current value)")
            st.dataframe(
                rank_buckets(ranked),
                width="content",
                hide_index=True,
                column_config={
                    "Value": zero("Value"),
                    "% of Value": st.column_config.NumberColumn("% of Value", format="%.1f%%"),
                },
            )
        with tab_trades:
            show_table(trades_df, with_stock=True)
        with tab_charts:
            if not show_charts:
                st.info("Tick 'Show charts' under Advanced Settings and run again.")
            else:
                for i in range(0, len(ranked), 2):          # two stocks per row
                    for col, s in zip(st.columns(2), ranked[i:i + 2]):
                        with col:
                            st.markdown(f"#### {s.symbol}")
                            draw_stock(s, rows_by_symbol[s.symbol])
