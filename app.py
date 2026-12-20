from datetime import datetime
from typing import List, Tuple

import streamlit as st

from strategy import (  # Replace with your module name if these live in the same file
    EPS,
    LADDER_TRANCHES,
    TOPUP_AMOUNT,
    StockState,
    evaluate_and_execute,
    fetch_ohlc_series,
    format_log_table,
    normalize_yahoo_symbol,
)

DEFAULT_LOOKBACK_DAYS = 365

st.set_page_config(page_title="ATH Drawdown Ladder Backtester", layout="wide")
st.title("ATH Drawdown Ladder Backtester")


@st.cache_data(ttl=3600, show_spinner=False)
def load_ohlc(yahoo_symbol: str, start_dt: datetime):
    return fetch_ohlc_series(
        yahoo_symbol,
        start_dt,
        lookback_days=DEFAULT_LOOKBACK_DAYS,
        auto_adjust=True,
    )


def parse_user_date(raw_date: str) -> datetime:
    cleaned = raw_date.strip()
    for fmt in ("%d%m%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    raise ValueError("Enter date as DDMMYYYY (e.g., 01012024).")


with st.form("backtest_form"):
    col1, col2 = st.columns(2)
    with col1:
        symbol_input = st.text_input("Stock Name", placeholder="e.g., NSE:APOLLO, BOM:540879, AAPL")
    with col2:
        date_input = st.text_input("Date (DDMMYYYY)", placeholder="e.g., 01012024")

    submitted = st.form_submit_button("Run Backtest")

if submitted:
    if not symbol_input or not symbol_input.strip():
        st.error("Please enter a stock name.")
        st.stop()

    try:
        start_dt = parse_user_date(date_input)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()

    raw_symbol = symbol_input.strip().upper()
    yahoo_symbol = normalize_yahoo_symbol(raw_symbol)

    try:
        with st.spinner(f"Fetching data for {raw_symbol} ({yahoo_symbol})..."):
            series = load_ohlc(yahoo_symbol, start_dt)
    except Exception as exc:
        st.error(f"Failed to fetch data for {raw_symbol}: {exc}")
        st.stop()

    prior_highs = [hi for dt, hi, _lo, _cl in series if dt < start_dt]
    backtest_rows = [(dt, hi, lo, cl) for dt, hi, lo, cl in series if dt >= start_dt]
    if not backtest_rows:
        st.warning(f"No trading data found for {raw_symbol} on or after {start_dt:%d%m%Y}.")
        st.stop()

    initial_ath = max(prior_highs) if prior_highs else backtest_rows[0][1]

    stock = StockState(
        symbol=raw_symbol,
        original_balance=TOPUP_AMOUNT,
        cycle_base_allocation=TOPUP_AMOUNT,
        available_balance=TOPUP_AMOUNT,
        ath=initial_ath,
        days_since_ath=0,
        rebase_mode="remaining",
    )

    records: List[
        Tuple[str, float, float, str, float, float, float, float, float, float, float, float, str]
    ] = []
    prev_dt = backtest_rows[0][0]

    for idx, (dt, hi, lo, cl) in enumerate(backtest_rows):
        days_elapsed = 0 if idx == 0 else max(1, (dt - prev_dt).days)
        prev_dt = dt

        res = evaluate_and_execute(
            stock,
            close_price=cl,
            high_price=hi,
            low_price=lo,
            price_mode="intraday",
            max_days_since_ath=100,
            days_elapsed=days_elapsed,
            topup_amount=TOPUP_AMOUNT,
        )
        if res.action != "BUY":
            continue

        records.append(
            (
                dt.strftime("%d%m%Y"),
                cl,
                stock.ath,
                res.action,
                res.shares_bought,
                res.amount,
                stock.original_balance,
                stock.purchased_amount,
                stock.available_balance,
                stock.current_value(cl),
                stock.unrealized_pnl(cl),
                stock.unrealized_pnl_pct(cl),
                res.reason,
            )
        )

    latest_dt, _hi, _lo, latest_cl = backtest_rows[-1]
    records.append(
        (
            latest_dt.strftime("%d%m%Y"),
            latest_cl,
            stock.ath,
            "TODAY",
            0.0,
            0.0,
            stock.original_balance,
            stock.purchased_amount,
            stock.available_balance,
            stock.current_value(latest_cl),
            stock.unrealized_pnl(latest_cl),
            stock.unrealized_pnl_pct(latest_cl),
            "Today's value",
        )
    )

    st.caption(
        f"Symbol: {raw_symbol} ({yahoo_symbol}) | Start: {start_dt:%d%m%Y} | Seed ATH: {initial_ath:,.2f}"
    )
    st.markdown(format_log_table(records))
