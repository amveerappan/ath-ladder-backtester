from datetime import datetime
import math
from pathlib import Path
from typing import List, Tuple

import streamlit as st

from strategy import (
    EPS,
    StockState,
    evaluate_and_execute,
    fetch_ohlc_series,
    normalize_yahoo_symbol,
)

DEFAULT_PRICE_MODE = "intraday"
DEFAULT_LOOKBACK_DAYS = 365
DEFAULT_AUTO_ADJUST = True
STOCKS_FILE = Path("okstocks.txt")

st.set_page_config(page_title="ATH Drawdown Ladder Backtester", layout="wide")
st.title("ATH Drawdown Ladder Backtester")
st.caption(
    "Enter an Indian (NSE/BSE) or global ticker, or **ALL** to run every stock in `okstocks.txt`."
)

# Front-page 2-column input form
with st.form("backtest_form"):
    col1, col2 = st.columns(2)
    with col1:
        symbol_input = st.text_input(
            "Stock Name / Ticker",
            value="NSE:APOLLO",
            placeholder="e.g., NSE:SANSERA, BOM:540879, AAPL, or ALL",
        )
    with col2:
        start_str = st.text_input(
            "Start Date (DDMMYYYY)",
            value="01012024",
            placeholder="e.g., 01012024",
            max_chars=8,
        )

    with st.expander("Advanced Settings (Optional)"):
        a1, a2 = st.columns(2)
        with a1:
            balance = st.number_input(
                "Initial Balance", min_value=1000.0, value=100000.0, step=5000.0
            )
        with a2:
            max_days = st.number_input("Max Days", min_value=1, value=100, step=5)
        all_rows = st.checkbox("Show all rows", value=False)

    run_btn = st.form_submit_button("Run Backtest", type="primary")


@st.cache_data(ttl=3600, show_spinner=False)
def cached_ohlc(yahoo_symbol: str, start_iso: str, lookback: int, auto_adjust: bool):
    start_dt = datetime.fromisoformat(start_iso)
    return fetch_ohlc_series(
        yahoo_symbol,
        start_dt,
        lookback_days=lookback,
        auto_adjust=auto_adjust,
    )


def load_stocks_from_file(path: Path) -> List[str]:
    if not path.exists():
        raise FileNotFoundError(f"`{path}` was not found in the app directory.")
    symbols: List[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        cleaned = line.strip().upper()
        if not cleaned or cleaned.startswith("#"):
            continue
        if cleaned not in symbols:
            symbols.append(cleaned)
    return symbols


def format_portfolio_table(
    records: List[
        Tuple[str, str, float, float, int, float, float, float, float, float, float, float, str]
    ]
) -> str:
    headers = [
        "Stock",
        "Date",
        "Close",
        "ATH",
        "Units",
        "NewInvestment",
        "BaseAlloc",
        "Invested",
        "Remain",
        "Value",
        "P&L",
        "P&L%",
        "Reason",
    ]
    rows = [
        [
            sym,
            dt_str,
            f"{cl:,.2f}",
            f"{ath:,.2f}",
            f"{units:d}" if action == "BUY" else "-",
            f"{new_inv:,.2f}" if action == "BUY" else "-",
            f"{base:,.2f}",
            f"{invested:,.2f}",
            f"{remain:,.2f}",
            f"{curr_val:,.2f}",
            f"{pnl:,.2f}",
            f"{pnl_pct:+.2f}%" if invested > EPS else "-",
            reason,
        ]
        for (
            sym,
            dt_str,
            cl,
            ath,
            action,
            units,
            new_inv,
            base,
            invested,
            remain,
            curr_val,
            pnl,
            pnl_pct,
            reason,
        ) in records
    ]
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    aligns = ["l", "l", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "l"]

    def fmt_row(vals: List[str]) -> str:
        parts = [
            v.rjust(w) if a == "r" else v.ljust(w)
            for v, w, a in zip(vals, widths, aligns)
        ]
        return "| " + " | ".join(parts) + " |"

    sep = (
        "| "
        + " | ".join(
            ("-" * max(1, w - 1) + ":" if a == "r" else "-" * w)
            for w, a in zip(widths, aligns)
        )
        + " |"
    )
    return "\n".join([fmt_row(headers), sep, *(fmt_row(r) for r in rows)])


def run_single_stock_backtest(
    raw_symbol: str,
    start_dt: datetime,
    balance_val: float,
    max_days_val: int,
    show_all: bool,
):
    yahoo_symbol = normalize_yahoo_symbol(raw_symbol)
    series = cached_ohlc(
        yahoo_symbol,
        start_dt.isoformat(),
        DEFAULT_LOOKBACK_DAYS,
        DEFAULT_AUTO_ADJUST,
    )
    if not series:
        raise ValueError(f"Empty price history returned for '{raw_symbol}' ({yahoo_symbol}).")

    earliest_dt = series[0][0]
    latest_dt = series[-1][0]
    backtest_rows = [(dt, hi, lo, cl) for dt, hi, lo, cl in series if dt >= start_dt]
    if not backtest_rows:
        raise ValueError(
            f"No trading data on or after {start_dt:%d%m%Y} (latest: {latest_dt:%d%m%Y})."
        )

    prior_highs = [hi for dt, hi, _lo, _cl in series if dt < start_dt]
    initial_ath = max(prior_highs) if prior_highs else backtest_rows[0][1]

    stock = StockState(
        symbol=raw_symbol,
        original_balance=balance_val,
        cycle_base_allocation=balance_val,
        available_balance=balance_val,
        ath=initial_ath,
        days_since_ath=0,
        rebase_mode="remaining",
    )

    records: List[
        Tuple[str, str, float, float, int, float, float, float, float, float, float, float, str]
    ] = []
    prev_dt = backtest_rows[0][0]

    for idx, (dt, hi, lo, cl) in enumerate(backtest_rows):
        days_elapsed = 0 if idx == 0 else max(1, (dt - prev_dt).days)
        prev_dt = dt

        prev_shares = stock.shares
        res = evaluate_and_execute(
            stock,
            close_price=cl,
            high_price=hi,
            low_price=lo,
            price_mode=DEFAULT_PRICE_MODE,
            max_days_since_ath=max_days_val,
            days_elapsed=days_elapsed,
        )

        units_bought = 0
        if res.action == "BUY":
            units_bought = max(0, math.floor(res.shares_bought))
            # Keep share count floored to whole units while refunding fractional remainder
            added_fractional_shares = max(0.0, stock.shares - prev_shares)
            fractional_diff = max(0.0, added_fractional_shares - units_bought)
            if fractional_diff > 0:
                exec_price = lo if (DEFAULT_PRICE_MODE == "intraday" and lo > 0) else cl
                refund = fractional_diff * exec_price
                stock.shares = prev_shares + units_bought
                stock.purchased_amount = max(0.0, stock.purchased_amount - refund)
                stock.available_balance += refund
                stock.avg_cost = (
                    stock.purchased_amount / stock.shares if stock.shares > 0 else 0.0
                )

        if not show_all and res.action != "BUY":
            continue

        records.append(
            (
                raw_symbol,
                dt.strftime("%d%m%Y"),
                cl,
                stock.ath,
                res.action if res.action == "BUY" else "-",
                units_bought,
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

    latest_bar_dt, _hi, _lo, latest_cl = backtest_rows[-1]
    final_invested = stock.purchased_amount
    final_value = stock.current_value(latest_cl)
    final_pnl = final_value - final_invested
    final_pnl_pct = (final_pnl / final_invested * 100.0) if final_invested > EPS else 0.0

    records.append(
        (
            raw_symbol,
            latest_bar_dt.strftime("%d%m%Y"),
            latest_cl,
            stock.ath,
            "TODAY",
            0,
            0.0,
            stock.original_balance,
            final_invested,
            stock.available_balance,
            final_value,
            final_pnl,
            final_pnl_pct,
            "Today's value",
        )
    )

    summary = {
        "symbol": raw_symbol,
        "yahoo_symbol": yahoo_symbol,
        "initial_ath": initial_ath,
        "latest_dt": latest_bar_dt,
        "latest_cl": latest_cl,
        "earliest_dt": earliest_dt,
        "invested": final_invested,
        "value": final_value,
        "pnl": final_pnl,
        "pnl_pct": final_pnl_pct,
    }
    return records, summary


if run_btn:
    # --- Validation 1: Stock ticker presence ---
    raw_input = symbol_input.strip().upper()
    if not raw_input:
        st.error("Validation Error: Please enter a stock name or ticker (e.g., NSE:APOLLO or ALL).")
        st.stop()

    # --- Validation 2: Date format & future-date check ---
    clean_date = start_str.strip()
    if len(clean_date) != 8 or not clean_date.isdigit():
        st.error(
            "Validation Error: Date must be exactly 8 digits in DDMMYYYY format (e.g., 01012024)."
        )
        st.stop()

    try:
        start_dt = datetime.strptime(clean_date, "%d%m%Y")
    except ValueError:
        st.error(f"Validation Error: '{clean_date}' is not a valid calendar date. Use DDMMYYYY.")
        st.stop()

    if start_dt.date() > datetime.now().date():
        st.error("Validation Error: Start date cannot be in the future.")
        st.stop()

    is_all_mode = raw_input == "ALL"

    if is_all_mode:
        try:
            symbols = load_stocks_from_file(STOCKS_FILE)
        except Exception as exc:
            st.error(f"File Error: {exc}")
            st.stop()

        if not symbols:
            st.error(f"`{STOCKS_FILE}` is empty. Add one ticker per line (e.g., NSE:APOLLO).")
            st.stop()

        all_records = []
        summaries = []
        errors = []

        with st.spinner(f"Running backtest for {len(symbols)} stocks from {STOCKS_FILE}..."):
            for sym in symbols:
                try:
                    recs, summ = run_single_stock_backtest(
                        raw_symbol=sym,
                        start_dt=start_dt,
                        balance_val=float(balance),
                        max_days_val=int(max_days),
                        show_all=bool(all_rows),
                    )
                    all_records.extend(recs)
                    summaries.append(summ)
                except Exception as exc:
                    errors.append(f"{sym}: {exc}")

        if not summaries:
            st.error("No stocks succeeded. " + " | ".join(errors))
            st.stop()

        total_invested = sum(s["invested"] for s in summaries)
        total_value = sum(s["value"] for s in summaries)
        total_pnl = total_value - total_invested
        total_pnl_pct = (total_pnl / total_invested * 100.0) if total_invested > EPS else 0.0

        st.success(
            f"**ALL ({len(summaries)}/{len(symbols)} stocks)** | "
            f"Invested: **{total_invested:,.2f}** | "
            f"Current Value: **{total_value:,.2f}** | "
            f"Profit %: **{total_pnl_pct:+.2f}%**"
        )
        if errors:
            st.warning("Skipped tickers: " + " ; ".join(errors))
        st.markdown(format_portfolio_table(all_records))

    else:
        try:
            with st.spinner(f"Fetching data for {normalize_yahoo_symbol(raw_input)}..."):
                records, summ = run_single_stock_backtest(
                    raw_symbol=raw_input,
                    start_dt=start_dt,
                    balance_val=float(balance),
                    max_days_val=int(max_days),
                    show_all=bool(all_rows),
                )
        except ValueError as exc:
            st.error(f"Backtest Error: {exc}")
            st.stop()
        except Exception as exc:
            st.error(f"Error fetching data for '{raw_input}': {exc}")
            st.stop()

        if start_dt < summ["earliest_dt"]:
            st.warning(
                f"Note: Requested start date {start_dt:%d%m%Y} is earlier than the oldest fetched bar "
                f"({summ['earliest_dt']:%d%m%Y}). Starting from the earliest available data."
            )

        st.success(
            f"**{summ['symbol']}** ({summ['yahoo_symbol']}) | "
            f"Invested: **{summ['invested']:,.2f}** | "
            f"Current Value: **{summ['value']:,.2f}** | "
            f"Profit %: **{summ['pnl_pct']:+.2f}%**"
        )
        st.markdown(format_portfolio_table(records))
