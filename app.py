from datetime import datetime
import streamlit as st

from strategy import (
    StockState,
    evaluate_and_execute,
    fetch_ohlc_series,
    format_log_table,
    normalize_yahoo_symbol,
)

st.set_page_config(page_title="ATH Drawdown Ladder Backtester", layout="wide")
st.title("ATH Drawdown Ladder Backtester")
st.caption("Enter an Indian (NSE/BSE) or global stock ticker and a start date to run the backtest.")

# Front-page 2-column input form
with st.form("backtest_form"):
    col1, col2 = st.columns(2)
    with col1:
        symbol_input = st.text_input(
            "Stock Name / Ticker",
            value="NSE:APOLLO",
            placeholder="e.g., NSE:SANSERA, BOM:540879, AAPL",
        )
    with col2:
        start_str = st.text_input(
            "Start Date (DDMMYYYY)",
            value="01012024",
            placeholder="e.g., 01012024",
            max_chars=8,
        )

    with st.expander("Advanced Settings (Optional)"):
        a1, a2, a3, a4 = st.columns(4)
        with a1:
            balance = st.number_input("Initial Balance", min_value=1000.0, value=100000.0, step=5000.0)
        with a2:
            price_mode = st.selectbox("Price Mode", ["intraday", "close"], index=0)
        with a3:
            max_days = st.number_input("Max Days Since ATH", min_value=1, value=100, step=5)
        with a4:
            lookback_days = st.number_input("Lookback Days", min_value=30, value=365, step=30)
        raw_prices = st.checkbox("Use unadjusted prices (--raw-prices)", value=False)
        all_rows = st.checkbox("Show all rows (not just BUY)", value=False)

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


if run_btn:
    # --- Validation 1: Stock ticker presence ---
    raw_symbol = symbol_input.strip().upper()
    if not raw_symbol:
        st.error("Validation Error: Please enter a stock name or ticker (e.g., NSE:APOLLO).")
        st.stop()

    # --- Validation 2: Date format & future-date check ---
    clean_date = start_str.strip()
    if len(clean_date) != 8 or not clean_date.isdigit():
        st.error("Validation Error: Date must be exactly 8 digits in DDMMYYYY format (e.g., 01012024).")
        st.stop()

    try:
        start_dt = datetime.strptime(clean_date, "%d%m%Y")
    except ValueError:
        st.error(f"Validation Error: '{clean_date}' is not a valid calendar date. Use DDMMYYYY.")
        st.stop()

    if start_dt.date() > datetime.now().date():
        st.error("Validation Error: Start date cannot be in the future.")
        st.stop()

    # --- Validation 3: Fetch market data & check ticker exists ---
    yahoo_symbol = normalize_yahoo_symbol(raw_symbol)
    auto_adjust = not raw_prices

    with st.spinner(f"Fetching data for {yahoo_symbol}..."):
        try:
            series = cached_ohlc(
                yahoo_symbol,
                start_dt.isoformat(),
                int(lookback_days),
                auto_adjust,
            )
        except ValueError:
            st.error(
                f"Stock Not Found: No market data returned for '{raw_symbol}' ({yahoo_symbol}). "
                "Check the ticker symbol and exchange prefix (e.g., NSE: or BOM:)."
            )
            st.stop()
        except Exception as exc:
            st.error(f"Error fetching data for '{raw_symbol}': {exc}")
            st.stop()

    if not series:
        st.error(f"Stock Not Found: Empty price history returned for '{raw_symbol}' ({yahoo_symbol}).")
        st.stop()

    # --- Validation 4: Check date exists within available trading history ---
    earliest_dt = series[0][0]
    latest_dt = series[-1][0]
    backtest_rows = [(dt, hi, lo, cl) for dt, hi, lo, cl in series if dt >= start_dt]

    if not backtest_rows:
        st.error(
            f"Date Out of Range: No trading data found for '{raw_symbol}' on or after "
            f"{start_dt.strftime('%d%m%Y')}. Available data ends on {latest_dt.strftime('%d%m%Y')}."
        )
        st.stop()

    if start_dt < earliest_dt:
        st.warning(
            f"Note: Requested start date {start_dt.strftime('%d%m%Y')} is earlier than the oldest fetched bar "
            f"({earliest_dt.strftime('%d%m%Y')}). Starting from the earliest available data."
        )

    # --- Run backtest ---
    prior_highs = [hi for dt, hi, _lo, _cl in series if dt < start_dt]
    initial_ath = max(prior_highs) if prior_highs else backtest_rows[0][1]

    stock = StockState(
        symbol=raw_symbol,
        original_balance=float(balance),
        cycle_base_allocation=float(balance),
        available_balance=float(balance),
        ath=initial_ath,
        days_since_ath=0,
        rebase_mode="remaining",
    )

    records = []
    prev_dt = backtest_rows[0][0]
    for idx, (dt, hi, lo, cl) in enumerate(backtest_rows):
        days_elapsed = 0 if idx == 0 else max(1, (dt - prev_dt).days)
        prev_dt = dt
        res = evaluate_and_execute(
            stock,
            close_price=cl,
            high_price=hi,
            low_price=lo,
            price_mode=price_mode,
            max_days_since_ath=int(max_days),
            days_elapsed=days_elapsed,
        )
        if not all_rows and res.action != "BUY":
            continue
        records.append((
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
        ))

    latest_bar_dt, _hi, _lo, latest_cl = backtest_rows[-1]
    records.append((
        latest_bar_dt.strftime("%d%m%Y"),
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
    ))

    st.success(
        f"**{raw_symbol}** ({yahoo_symbol}) | Seed ATH: **{initial_ath:,.2f}** | "
        f"Latest Close ({latest_bar_dt.strftime('%d%m%Y')}): **{latest_cl:,.2f}**"
    )
    st.markdown(format_log_table(records))
