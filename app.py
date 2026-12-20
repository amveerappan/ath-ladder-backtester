"""Streamlit UI for the ATH drawdown-ladder backtester. Run: streamlit run app.py"""
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from ladder.backtest import Summary, run_backtest
from ladder.charts import pie_figure, price_figure
from ladder.config import EPS, Config
from ladder.data import fetch_bars
from ladder.metrics import xirr
from ladder.symbols import load_symbols
from ladder.grid import show_table
from ladder.tables import (
    CONCENTRATION, SUMMARY_COLORED, SUMMARY_FORMATS, TRADE_COLORED, TRADE_FORMATS,
    inr, rank_buckets, summary_frame, trades_frame,
)

STOCKS_FILE = Path(__file__).parent / "okstocks.txt"

st.set_page_config(page_title="OK Soldier ATH BackTester", layout="wide")
st.markdown(
    """<style>
    @media (max-width: 640px) {
        .block-container { padding: 1rem 0.6rem 3rem; }
        h1 { font-size: 1.5rem !important; }
    }
    </style>""",
    unsafe_allow_html=True,
)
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


@st.cache_data(ttl=3600, show_spinner=False)
def cached_bars(symbol: str, start_iso: str, cfg: Config):
    return fetch_bars(symbol, datetime.fromisoformat(start_iso), cfg)


def backtest_one(symbol: str, start: datetime, end: datetime, bal: float, cfg: Config):
    yahoo_symbol, bars = cached_bars(symbol, start.isoformat(), cfg)
    return run_backtest(symbol, yahoo_symbol, bars, start, end, bal, cfg)


def fmt_xirr(v: float | None) -> str:
    return "n/a" if v is None else f"{v:+.1f}%"


# ------------------------------------------------------------------ run
def run_all(raw: str, start_date: date, end_date: date, balance: float, max_days: int,
            show_all: bool, show_charts: bool) -> dict:
    """Validate inputs, run the backtests, and return everything needed to render."""
    if not raw:
        st.error("Please enter a ticker (e.g. NSE:APOLLO) or ALL.")
        st.stop()
    if end_date < start_date:
        st.error("End date cannot be before the start date.")
        st.stop()

    start = datetime.combine(start_date, datetime.min.time())
    end = datetime.combine(end_date, datetime.min.time())
    cfg = replace(Config(), max_days_since_ath=max_days)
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
            rows, summ = backtest_one(sym, start, end, balance, cfg)
            all_rows += rows
            summaries.append(summ)
        except Exception as exc:
            errors.append(f"{sym}: {exc}")
    progress.empty()

    if not summaries:
        st.error("No stocks succeeded. " + " | ".join(errors))
        st.stop()

    return dict(raw=raw, symbols=symbols, start=start, summaries=summaries, all_rows=all_rows,
                errors=errors, show_all=show_all, show_charts=show_charts)


# --------------------------------------------------------------- render
def banner(text: str):
    """Colourful table title."""
    st.markdown(
        f"<div style='background:linear-gradient(90deg,#2563eb,#7c3aed,#db2777);color:#fff;"
        f"padding:6px 14px;border-radius:6px;font-weight:700;margin:10px 0 6px'>{text}</div>",
        unsafe_allow_html=True,
    )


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


def render(res: dict):
    summaries, all_rows, symbols = res["summaries"], res["all_rows"], res["symbols"]
    single = len(symbols) == 1

    if res["errors"]:
        st.warning("Skipped: " + " ; ".join(res["errors"]))

    invested = sum(s.invested for s in summaries)
    value = sum(s.value for s in summaries)
    pnl_pct = (value - invested) / invested * 100.0 if invested > EPS else 0.0
    label = res["raw"] if single else f"ALL ({len(summaries)}/{len(symbols)} stocks)"
    as_of = max(s.last_bar for s in summaries)
    overall_xirr = xirr([f for x in summaries for f in x.flows])
    st.success(f"**{label}** | As of **{as_of:%d-%m-%Y}** | Invested: **{inr(invested)}** | "
               f"Current Value: **{inr(value)}** | Profit %: **{pnl_pct:+.2f}%** | "
               f"XIRR: **{fmt_xirr(overall_xirr)}**")

    late = [s for s in summaries if (s.first_bar - res["start"]).days > 7]
    if late:
        st.info("Limited history (data starts later than the start date): "
                + ", ".join(f"{s.symbol} ({s.first_bar:%d-%m-%Y})" for s in late))

    rows_by_symbol: dict[str, list[dict]] = {}
    for r in all_rows:
        rows_by_symbol.setdefault(r["Stock"], []).append(r)
    ranked = sorted(summaries, key=lambda x: x.value, reverse=True)
    trades = trades_frame(all_rows, res["show_all"], with_stock=not single)
    no_buys = "No buy signals in this period."

    if single:
        if res["show_charts"]:
            draw_stock(summaries[0], rows_by_symbol[summaries[0].symbol], side_by_side=True)
        banner("Trades")
        if trades.empty:
            st.info(no_buys)
        else:
            show_table(trades, TRADE_FORMATS, TRADE_COLORED, "trades_single", sort_col="Date")
        return

    tab_sum, tab_trades, tab_charts = st.tabs(["Per-stock summary", "Trades", "Charts"])
    with tab_sum:
        banner("Per-stock summary")
        show_table(summary_frame(ranked), SUMMARY_FORMATS, SUMMARY_COLORED, "summary",
                   sort_col="% of Value", ascending=False)
        banner("Concentration by rank (blocks of 10 stocks, best first)")
        for col, (attr, label) in zip(st.columns(3), CONCENTRATION):   # side by side; stacks on phones
            with col:
                st.markdown(f"**By {label}**")
                show_table(rank_buckets(summaries, attr, label),
                           {label: "inr0", f"% of {label}": "pct1"},
                           colored=[label] if attr == "pnl" else (),
                           key=f"buckets_{attr}", hint=False)
        st.caption("Profit share is of net profit, so it can pass 100% when other stocks make a loss.")
    with tab_trades:
        banner("Trades")
        if trades.empty:
            st.info(no_buys)
        else:
            show_table(trades, TRADE_FORMATS, TRADE_COLORED, "trades_all", sort_col="Stock")
    with tab_charts:
        if not res["show_charts"]:
            st.info("Tick 'Show charts' under Advanced Settings and run again.")
        else:
            for i in range(0, len(ranked), 2):              # two stocks per row
                for col, s in zip(st.columns(2), ranked[i:i + 2]):
                    with col:
                        st.markdown(f"#### {s.symbol}")
                        draw_stock(s, rows_by_symbol[s.symbol])


# ----------------------------------------------------------------- main
# Results live in session_state so sorting (a widget outside the form) doesn't wipe them.
if run_btn:
    st.session_state["result"] = run_all(
        symbol_input.strip().upper(), start_date, end_date, float(balance), int(max_days),
        bool(show_all), bool(show_charts),
    )
if "result" in st.session_state:
    render(st.session_state["result"])
