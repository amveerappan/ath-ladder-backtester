"""Streamlit UI for the ATH drawdown-ladder backtester. Run: streamlit run app.py"""
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st
from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx

# Guarded import: if a file in the deployed `ladder/` folder is out of date, say exactly which one and what is
# missing (Streamlit otherwise redacts the message).
import importlib
import sys
import traceback

_CHECKS = {
    "ladder.tables": ["CONCENTRATION", "SUMMARY_COLORED", "SUMMARY_FORMATS", "TRADE_COLORED", "TRADE_FORMATS",
                      "inr", "rank_buckets", "summary_frame", "to_excel_bytes", "trades_frame"],
    "ladder.data": ["IST", "fetch_bars", "market_is_open", "price_freshness_key"],
    "ladder.config": ["DEFAULT_LADDER", "EPS", "LADDER_PRESETS", "Config"],
    "ladder.grid": ["show_table"],
    "ladder.backtest": ["Summary", "run_portfolio"],
    "ladder.charts": ["investment_figure", "pie_figure", "price_figure"],
    "ladder.metrics": ["xirr"],
    "ladder.symbols": ["load_symbols", "SYMBOLS_VERSION"],
    "ladder.rolling": ["scan_both", "one_year_fits", "window_end"],
    "ladder.history": ["add_entry", "clear_history", "load_history"],
}
_PARAMS = {   # (module, function) -> parameters it must accept; catches a half-updated deployment
    ("ladder.rolling", "scan_both"): ["daily_limit", "day1", "day1_total"],
    ("ladder.backtest", "run_portfolio"): ["stock_daily_limit", "day1_investment", "day1_total"],
}
# An old ladder.symbols left in memory (or on disk) sends 'BOM:XYZ' to Yahoo as 'XYZ' instead of 'XYZ.BO'.
# Other modules hold their own reference to its functions, so drop every ladder module and re-import.
if "ladder.symbols" in sys.modules and getattr(sys.modules["ladder.symbols"], "SYMBOLS_VERSION", 0) < 2:
    for _name in [n for n in sys.modules if n == "ladder" or n.startswith("ladder.")]:
        del sys.modules[_name]
    st.cache_data.clear()
_problems = []
for _mod, _names in _CHECKS.items():
    try:
        _m = importlib.import_module(_mod)
    except Exception:
        _problems.append(f"**{_mod}** failed to import:\n```\n{traceback.format_exc()}\n```")
        continue
    _missing = [n for n in _names if not hasattr(_m, n)]
    if _missing:                       # a soft redeploy can leave an old copy of the module in memory: reload once
        try:
            _m = importlib.reload(_m)
            _missing = [n for n in _names if not hasattr(_m, n)]
        except Exception:
            pass
    if _missing:
        _problems.append(f"**{_mod}** is out of date (file: `{getattr(_m, '__file__', '?')}`). "
                         f"Missing: `{', '.join(_missing)}`")
import inspect
for (_mod, _fn), _need in _PARAMS.items():
    try:
        _have = inspect.signature(getattr(importlib.import_module(_mod), _fn)).parameters
        _lack = [n for n in _need if n not in _have]
        if _lack:
            _problems.append(f"**{_mod}.{_fn}** is out of date: it lacks `{', '.join(_lack)}`. "
                             f"Replace `ladder/{_mod.split('.')[-1]}.py` with the latest version.")
    except Exception:
        pass
if _problems:
    st.set_page_config(page_title="OK Soldier ATH BackTester", layout="wide")
    st.error("Some files in the `ladder/` folder are out of date or broken. Replace them with the latest versions:")
    for _p in _problems:
        st.markdown(_p)
    st.stop()

from ladder.backtest import Summary, run_portfolio
from ladder.charts import investment_figure, pie_figure, price_figure
from ladder.config import DEFAULT_LADDER, EPS, LADDER_PRESETS, Config
from ladder.data import IST, fetch_bars, market_is_open, price_freshness_key
from ladder.metrics import xirr
from ladder.symbols import load_symbols
from ladder.history import add_entry, clear_history, load_history
from ladder.rolling import one_year_fits, scan_both, window_end
from ladder.grid import show_table
from ladder.tables import (
    CONCENTRATION, SUMMARY_COLORED, SUMMARY_FORMATS, TRADE_COLORED, TRADE_FORMATS,
    inr, rank_buckets, summary_frame, to_excel_bytes, trades_frame,
)

SCAN_FORMATS = {"Start": "date", "End": "date", "Stocks traded": "inr0", "Trades": "inr0", "Invested": "inr0",
                "Value": "inr0", "P&L": "inr0", "P&L %": "spct2", "XIRR": "spct1"}
SCAN_COLORED = ["P&L", "P&L %", "XIRR"]
STOCKS_FILE = Path(__file__).parent / "okstocks.txt"
ALL_STOCKS_KEYWORD = "OKSOLDIER"      # typing this as the ticker runs every stock in okstocks.txt

st.set_page_config(page_title="OK Soldier ATH BackTester", layout="wide")
st.markdown(
    """<style>
    @media (max-width: 640px) {
        .block-container { padding: 1rem 0.6rem 3rem; }
        h1 { font-size: 1.5rem !important; }
    }

    /* ---- title ---- */
    h1 { background: linear-gradient(90deg, #2563eb, #7c3aed, #db2777); -webkit-background-clip: text;
         background-clip: text; -webkit-text-fill-color: transparent; font-weight: 800 !important; }

    /* ---- input card ---- */
    [data-testid="stForm"] { position: relative; overflow: hidden; border-radius: 16px;
        border: 1px solid rgba(124, 58, 237, 0.30); padding: 1.6rem 1.4rem 1.3rem;
        background: linear-gradient(180deg, rgba(124,58,237,0.05), rgba(37,99,235,0.03));
        box-shadow: 0 8px 28px rgba(37, 99, 235, 0.10); }
    [data-testid="stForm"]::before { content: ""; position: absolute; inset: 0 0 auto 0; height: 5px;
        background: linear-gradient(90deg, #2563eb, #7c3aed, #db2777); }
    .ath-form-title { font-weight: 800; font-size: 1.05rem; margin: 0 0 0.8rem; letter-spacing: .2px; }

    /* labels */
    [data-testid="stForm"] [data-testid="stWidgetLabel"] p { font-weight: 700; font-size: 0.9rem; }

    /* text / number / date inputs */
    [data-testid="stForm"] div[data-baseweb="input"],
    [data-testid="stForm"] div[data-baseweb="base-input"] { border-radius: 10px; }
    [data-testid="stForm"] div[data-baseweb="input"] { border: 1.5px solid rgba(124, 58, 237, 0.30);
        transition: border-color .15s, box-shadow .15s; }
    [data-testid="stForm"] div[data-baseweb="input"]:hover { border-color: rgba(124, 58, 237, 0.60); }
    [data-testid="stForm"] div[data-baseweb="input"]:focus-within { border-color: #7c3aed;
        box-shadow: 0 0 0 3px rgba(124, 58, 237, 0.20); }

    /* advanced settings box */
    [data-testid="stForm"] [data-testid="stExpander"] details { border-radius: 12px;
        border: 1px dashed rgba(124, 58, 237, 0.40); background: rgba(124, 58, 237, 0.03); }
    [data-testid="stForm"] [data-testid="stExpander"] summary { font-weight: 700; }

    /* run button */
    [data-testid="stFormSubmitButton"] button { background: linear-gradient(90deg, #2563eb, #7c3aed, #db2777);
        color: #fff; border: 0; border-radius: 12px; padding: 0.65rem 2.2rem; min-width: 180px;
        font-weight: 800; font-size: 1.05rem; letter-spacing: .3px;
        box-shadow: 0 6px 18px rgba(124, 58, 237, 0.35); transition: transform .12s, box-shadow .12s; }
    [data-testid="stFormSubmitButton"] button:hover { transform: translateY(-2px); color: #fff;
        box-shadow: 0 10px 24px rgba(124, 58, 237, 0.45); }
    [data-testid="stFormSubmitButton"] button:active { transform: translateY(0); }
    @media (max-width: 640px) { [data-testid="stFormSubmitButton"] button { width: 100%; } }
    </style>""",
    unsafe_allow_html=True,
)
st.title("OK Soldier ATH BackTester")
st.caption("Enter an Indian (NSE/BSE) or global ticker.")

if "_daily_next" in st.session_state:        # auto-fill chosen on the previous run, applied before the widget is drawn
    st.session_state["stock_daily_limit"] = st.session_state.pop("_daily_next")

tab_run, tab_hist = st.tabs(["Backtest", "Test history"])

with tab_run:
    with st.form("backtest_form"):
        st.markdown("<div class='ath-form-title'>⚙️ Backtest Setup</div>", unsafe_allow_html=True)
        c1, c2 = st.columns(2)
        symbol_input = c1.text_input("📈 Stock Name / Ticker", value="NSE:APOLLO",
                                     placeholder="e.g. NSE:SANSERA, AAPL")
        d1, d2 = c2.columns(2)
        start_date = d1.date_input("📅 Start Date", value=date(2026, 1, 1),
                                   max_value=date.today(), format="DD/MM/YYYY")
        end_date = d2.date_input("📅 End Date", value=date.today(),
                                 max_value=date.today(), format="DD/MM/YYYY")
        with st.expander("🛠️ Advanced Settings (Optional)"):
            a1, a2 = st.columns(2)
            balance = a1.number_input("💰 Initial Balance (per stock)", min_value=1000.0, value=100_000.0, step=5000.0)
            max_days = a2.number_input("⏳ Max Days below ATH", min_value=1, value=100, step=5)
            with st.container(border=True):
                st.markdown("**🚀 Initial month investment**")
                st.caption("Optional. Bought on the first trading day. If either box is filled in, no monthly "
                           "or daily limit applies in the first month.")
                f1, f2 = st.columns(2)
                day1_investment = f2.number_input(
                    "🚀 Day 1 initial investment (per stock, optional)", min_value=0.0, value=None, step=5_000.0,
                    placeholder="Default: none",
                    help="Bought at the close of the first trading day of the period, separately from the ladder. "
                         "It comes out of the Initial Balance. When set, the monthly and daily limits start from the 2nd month.")
                day1_total_input = f1.number_input(
                    "💼 Day 1 initial investment total (all stocks, optional)", min_value=0.0, value=None,
                    step=50_000.0, placeholder="Default: none",
                    help="Day 1 budget for all stocks together. On its own it is split equally between the stocks. "
                         "With the per-stock figure also filled in, each stock gets that amount, fewest days since ATH "
                         "first, until this total is used up. When set, the monthly and daily limits start from the 2nd month.")
            with st.container(border=True):
                st.markdown("**🗓️ Subsequent months investment limits**")
                st.caption("Start from the 2nd month if an initial month box is filled in; otherwise they apply "
                           "from the first month.")
                monthly_limit = st.number_input(
                    "🗓️ Max investment per month (all stocks together)", min_value=0.0, value=None, step=100_000.0,
                    placeholder="Default: 100 × base amount",
                    help="Buys are made in order of fewest days since ATH until this monthly total is reached.")
                l1, l2 = st.columns(2)
                stock_limit = l1.number_input(
                    "📊 Max investment per stock per month (optional)", min_value=0.0, value=None, step=5_000.0,
                    placeholder="Default: no limit",
                    help="Once a stock has taken this much in a calendar month, the rest of its buys wait for next month.")
                stock_daily_limit = l2.number_input(
                    "📆 Max investment per stock per day (optional)", min_value=0.0, value=None, step=5_000.0,
                    key="stock_daily_limit", placeholder="Default: same as the monthly figure",
                    help="Most a single stock may buy on any one day; the rest of a rung waits for the following days. "
                         "Filled in automatically from the per-stock monthly limit (you can change it) and cannot be "
                         "higher than that limit.")
            strict_stall = st.checkbox(
                "Apply 'Max Days below ATH' to the first buy too", value=True,
                help="On: no buy at all (including the first entry) while the stock is more than Max Days below its ATH. "
                     "Off: the very first entry is always allowed; the limit only pauses later buys.")
            show_all = st.checkbox("Show all rows (not just buys)", value=False)
            show_charts = st.checkbox("Show charts", value=True)
        b1, b2 = st.columns(2)
        run_btn = b1.form_submit_button("🚀 Run Backtest", type="primary")
        test_btn = b2.form_submit_button("📊 Drawdown & Run-up Test", type="primary",
                                         help="Backtests every 1-year window in the date range once, then shows "
                                              "the worst (drawdown) and best (run-up) windows by Profit %.")


@st.cache_data(ttl=3600, show_spinner=False)
def cached_bars(symbol: str, start_iso: str, lookback_days: int, auto_adjust: bool, freshness: str = ""):
    """Cached on the data-affecting settings only, so changing e.g. Max Days never re-downloads."""
    cfg = replace(Config(), lookback_days=lookback_days, auto_adjust=auto_adjust)
    return fetch_bars(symbol, datetime.fromisoformat(start_iso) if start_iso else datetime.min, cfg)


def fmt_xirr(v: float | None) -> str:
    return "n/a" if v is None else f"{v:+.1f}%"


# ------------------------------------------------------------------ run
def prepare(raw: str, start_date: date, end_date: date, max_days: int, strict_stall: bool,
            min_one_year: bool = False) -> dict:
    """Validate inputs and download prices. Returns the data every kind of run needs."""
    if not raw:
        st.error("Please enter a ticker (e.g. NSE:APOLLO).")
        st.stop()
    if end_date < start_date:
        st.error("End date cannot be before the start date.")
        st.stop()
    if min_one_year and not one_year_fits(start_date, end_date):
        st.error(f"Drawdown / Run-up tests need at least 1 year between the start and end date "
                 f"(a start of {start_date:%d-%m-%Y} needs an end date of {window_end(start_date):%d-%m-%Y} or later).")
        st.stop()

    start = datetime.combine(start_date, datetime.min.time())
    cfg = replace(Config(), max_days_since_ath=max_days, ladder=LADDER_PRESETS[DEFAULT_LADDER],
                  stall_requires_position=not strict_stall)
    symbols = [raw]
    if raw == ALL_STOCKS_KEYWORD:
        try:
            symbols = load_symbols(STOCKS_FILE)
        except Exception as exc:
            st.error(f"File error: {exc}")
            st.stop()
        if not symbols:
            st.error(f"`{STOCKS_FILE.name}` is empty. Add one ticker per line.")
            st.stop()

    ctx = get_script_run_ctx()
    freshness = price_freshness_key()      # refetch every minute in market hours so the last bar = live CMP
    key_start = start.isoformat() if cfg.lookback_days > 0 else ""    # full history doesn't depend on start

    def fetch(sym: str):
        add_script_run_ctx(threading.current_thread(), ctx)          # lets cached calls run in worker threads
        return cached_bars(sym, key_start, cfg.lookback_days, cfg.auto_adjust, freshness)

    errors: list[str] = []
    data: dict = {}
    progress = st.progress(0.0, text="Downloading prices...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(fetch, s): s for s in symbols}
        for done, fut in enumerate(as_completed(futures), 1):
            sym = futures[fut]
            progress.progress(done / len(symbols), text=f"{sym} ({done}/{len(symbols)})")
            set_busy(f"Downloading prices... {sym} ({done}/{len(symbols)})")
            try:
                data[sym] = fut.result()
            except Exception as exc:
                errors.append(f"{sym}: {exc}")
    progress.empty()
    return dict(symbols=symbols, data=data, errors=errors, cfg=cfg, start=start)


def run_all(raw: str, start_date: date, end_date: date, balance: float, max_days: int,
            monthly_limit: float | None, stock_limit: float | None, daily_limit: float | None, day1: float | None,
            day1_total: float | None, show_all: bool, show_charts: bool, strict_stall: bool = True) -> dict:
    """Validate inputs, download data, run the portfolio backtest, and return everything needed to render."""
    p = prepare(raw, start_date, end_date, max_days, strict_stall)
    end = datetime.combine(end_date, datetime.min.time())
    all_rows, summaries, run_errors, info = run_portfolio(
        p["data"], p["symbols"], p["start"], end, balance, p["cfg"], monthly_limit, stock_limit, daily_limit, day1,
        day1_total)
    errors = p["errors"] + run_errors
    if not summaries:
        st.error("No stocks succeeded. " + " | ".join(errors))
        st.stop()

    return dict(kind="backtest", raw=raw, symbols=p["symbols"], start=p["start"], summaries=summaries,
                all_rows=all_rows, errors=errors, show_all=show_all, show_charts=show_charts, portfolio=info)


def run_scan(raw: str, start_date: date, end_date: date, balance: float, max_days: int,
             monthly_limit: float | None, stock_limit: float | None, daily_limit: float | None,
             day1: float | None, day1_total: float | None, config: dict, strict_stall: bool = True) -> dict:
    """Drawdown + run-up test: backtest every 1-year window in the range once and keep the top 10 of each."""
    p = prepare(raw, start_date, end_date, max_days, strict_stall, min_one_year=True)
    if not p["data"]:
        st.error("No stocks succeeded. " + " | ".join(p["errors"]))
        st.stop()
    bar = st.progress(0.0, text="Testing 1-year windows...")
    set_busy("Testing 1-year windows...")

    def on_progress(i: int, n: int) -> None:
        text = f"Testing 1-year windows... {i}/{n}"
        bar.progress(i / n, text=text)
        set_busy(text)

    top_down, top_up, tried, traded = scan_both(
        p["data"], p["symbols"], start_date, end_date, balance, p["cfg"], monthly_limit, stock_limit,
        daily_limit=daily_limit, day1=day1, day1_total=day1_total,
        progress=on_progress)
    bar.empty()
    return dict(kind="scan", mode="both", raw=raw, symbols=p["symbols"], errors=p["errors"], top_down=top_down,
                top_up=top_up, tried=tried, traded=traded, start_date=start_date, end_date=end_date,
                config=config, ts=datetime.now(IST).strftime("%d-%m-%Y %H:%M"))


# --------------------------------------------------------------- render
def banner(text: str):
    """Colourful table title."""
    st.markdown(
        f"<div style='background:linear-gradient(90deg,#2563eb,#7c3aed,#db2777);color:#fff;"
        f"padding:6px 14px;border-radius:6px;font-weight:700;margin:10px 0 6px'>{text}</div>",
        unsafe_allow_html=True,
    )


def excel_button(sheets: dict, name: str, key: str):
    """Download button: all frames in `sheets` as one Excel workbook."""
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)
    st.download_button(
        "📥 Download Excel", data=to_excel_bytes(sheets), file_name=f"{safe}_{datetime.now(IST):%Y%m%d}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=key, on_click="ignore")                    # "ignore": a click does not re-run the whole app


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


def draw_investments(all_rows: list[dict], symbols: list[str], single: bool, info: dict):
    """Day-wise / month-wise investment bars: one stock's detail, or the sum across all stocks."""
    st.caption(f"Monthly investment limit (all stocks together): **{inr(info['limit'], 0)}** | "
               f"Per-stock monthly limit: **{inr(info['stock_limit'], 0) if info['stock_limit'] else 'none'}** | "
               f"Per-stock daily limit: **{inr(info['daily_limit'], 0) if info['daily_limit'] else 'none'}** | "
               f"Buys cut short by a limit: **{info['held_back']}**"
               + (" | Day 1 is set, so limits start from the 2nd month" if info.get('day1') or info.get('day1_total') else ""))
    c1, c2 = st.columns(2)
    freq = c1.selectbox("Group by", ["Day", "Month"], index=1, key="inv_freq")
    if single:
        pick, rows = symbols[0], all_rows
    else:
        names = sorted({r["Stock"] for r in all_rows})
        pick = c2.selectbox("Stock", ["ALL (sum of all stocks)"] + names, key="inv_stock")
        rows = all_rows if pick.startswith("ALL") else [r for r in all_rows if r["Stock"] == pick]

    fig = investment_figure(rows, freq, f"{pick}: amount invested per {freq.lower()}")
    if fig is None:
        st.info("No buys in this period.")
        return
    st.plotly_chart(fig, width="stretch", key=f"inv_{pick}_{freq}")

    buys = [r for r in rows if r["Action"] == "BUY"]
    df = pd.DataFrame(buys)
    df["Date"] = pd.to_datetime(df["Date"])
    df["Period"] = df["Date"].dt.to_period("M").dt.to_timestamp() if freq == "Month" else df["Date"]
    tbl = (df.groupby("Period")
             .agg(Buys=("NewInvestment", "size"), Units=("UnitsBought", "sum"), Invested=("NewInvestment", "sum"))
             .sort_index().reset_index())
    tbl["Period"] = tbl["Period"].dt.strftime("%b %Y" if freq == "Month" else "%d-%m-%Y")
    tbl = tbl.rename(columns={"Period": freq})
    banner(f"{freq}-wise investment detail")
    excel_button({f"{freq}-wise investment": tbl}, f"{pick}_investments_{freq}", f"xl_inv_{pick}_{freq}")
    show_table(tbl, {"Buys": "inr0", "Units": "inr0", "Invested": "inr2"}, key=f"inv_tbl_{pick}_{freq}")


def config_dict(raw, balance, max_days, monthly_limit, stock_limit, daily_limit, day1, day1_total, strict_stall) -> dict:
    """The settings a run used, as ordered label -> text (shown on the ribbon and saved with the test)."""
    money = lambda v, none: inr(v, 0) if v else none
    return {
        "Initial balance (per stock)": inr(balance, 0),
        "Max days below ATH": str(int(max_days)),
        "Monthly limit (all stocks)": money(monthly_limit, "default (100 × balance)"),
        "Per stock per month": money(stock_limit, "no limit"),
        "Per stock per day": money(daily_limit, "no limit"),
        "Day 1 investment (per stock)": money(day1, "none"),
        "Day 1 investment (total)": money(day1_total, "none"),
        "Max days applies to first buy": "yes" if strict_stall else "no",
        "Ladder": DEFAULT_LADDER,
    }


def scan_ribbon_text(mode: str, label: str, start_date, end_date, tried: int, traded: int, config: dict) -> str:
    cfg = " | ".join(f"{k}: **{v}**" for k, v in config.items())
    name = {"drawdown": "Drawdown", "runup": "Run-up"}.get(mode, "Drawdown & Run-up")
    return (f"**{label}** | {name} test | "
            f"{start_date:%d-%m-%Y} to {end_date:%d-%m-%Y} | "
            f"**{tried}** one-year windows tested, **{traded}** with buys\n\n"
            f"⚙️ **Configuration:** {cfg}")


def scan_label(raw: str, n_symbols: int) -> str:
    return raw if n_symbols == 1 else f"{ALL_STOCKS_KEYWORD} ({n_symbols} stocks)"


def draw_history():
    entries = load_history()
    if not entries:
        st.info("No Drawdown or Run-up tests saved yet. The last 10 you run will appear here.")
        return
    c1, c2 = st.columns([4, 1])
    c1.caption(f"Last {len(entries)} of 10 saved tests, newest first.")
    c2.button("🗑️ Clear history", key="clear_hist", on_click=clear_history)
    for i, e in enumerate(entries, 1):
        try:
            draw_history_entry(i, e)
        except Exception:
            st.warning(f"{i}. This saved test could not be displayed (it may have been saved by an older version). "
                       "Use Clear history to remove it.")


def draw_history_entry(i: int, e: dict):
    kind = {"drawdown": "📉 Drawdown", "runup": "📈 Run-up"}.get(e.get("mode"), "📊 Drawdown & Run-up")
    sd, ed = e["config_dates"]
    with st.expander(f"{i}. {kind} test | {e['label']} | {sd} to {ed} | run on {e['ts']}", expanded=(i == 1)):
        if not e.get("traded"):
            st.warning(f"No window had a buy ({e.get('tried', 0)} windows tested).")
            return
        st.success(scan_ribbon_text(e["mode"], e["label"], pd.to_datetime(sd, format="%d-%m-%Y"),
                                    pd.to_datetime(ed, format="%d-%m-%Y"), e["tried"], e["traded"], e["config"]))
        if "top" in e:                                      # test saved by an older, single-mode version
            tables = [("down" if e["mode"] == "drawdown" else "up", e["top"])]
        else:
            tables = [("down", e["top_down"]), ("up", e["top_up"])]
        cols = st.columns(len(tables))
        for col, (side, tbl) in zip(cols, tables):
            with col:
                scan_section(tbl, side == "down", f"hist_{e['id']}_{side}")


def scan_section(top: pd.DataFrame, down: bool, key: str):
    banner(f"📉 Drawdown: top {len(top)}, worst Profit % first" if down
           else f"📈 Run-up: top {len(top)}, best Profit % first")
    show_table(top, SCAN_FORMATS, SCAN_COLORED, key, sort_col="P&L %", ascending=down)


def render_scan(res: dict):
    if res["errors"]:
        st.warning("Skipped: " + " ; ".join(res["errors"]))
    label = scan_label(res["raw"], len(res["symbols"]))
    if res["traded"] == 0:
        st.warning(f"**{label}**: none of the {res['tried']} one-year windows had a buy, so there is nothing to rank.")
        return
    st.success(scan_ribbon_text(res["mode"], label, res["start_date"], res["end_date"], res["tried"],
                                res["traded"], res["config"]))
    excel_button({"Drawdown test": res["top_down"], "Run-up test": res["top_up"]},
                 f"{res['raw']}_drawdown_runup_test", "xl_scan")
    left, right = st.columns(2)
    with left:
        scan_section(res["top_down"], True, "scan_down")
    with right:
        scan_section(res["top_up"], False, "scan_up")
    st.caption("Each window starts on a different calendar day and lasts exactly one year "
               "(e.g. 01-01-2020 to 31-12-2020, then 02-01-2020 to 01-01-2021, ...). "
               "Profit % is on the amount invested within that window; windows with no buys are ignored. "
               "Neighbouring windows overlap heavily, so the top results often cluster around the same dates.")


def render(res: dict):
    if res.get("kind") == "scan":
        render_scan(res)
        return
    summaries, all_rows, symbols = res["summaries"], res["all_rows"], res["symbols"]
    single = len(symbols) == 1

    if res["errors"]:
        st.warning("Skipped: " + " ; ".join(res["errors"]))

    invested = sum(s.invested for s in summaries)
    value = sum(s.value for s in summaries)
    pnl_pct = (value - invested) / invested * 100.0 if invested > EPS else 0.0
    label = res["raw"] if single else f"{ALL_STOCKS_KEYWORD} ({len(summaries)}/{len(symbols)} stocks)"
    as_of = max(s.last_bar for s in summaries)
    overall_xirr = xirr([f for x in summaries for f in x.flows])
    st.success(f"**{label}** | As of **{as_of:%d-%m-%Y}** | Invested: **{inr(invested)}** | "
               f"Current Value: **{inr(value)}** | Profit % (on invested): **{pnl_pct:+.2f}%** | "
               f"XIRR: **{fmt_xirr(overall_xirr)}**")

    st.caption(f"CMP/Close: live market price as of {datetime.now(IST):%H:%M} IST (Yahoo quotes can lag a few minutes)."
               if market_is_open() else "CMP/Close: market closed, showing the latest close.")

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
        tab_main, tab_inv = st.tabs(["Backtest", "Investments"])
        with tab_main:
            if res["show_charts"]:
                draw_stock(summaries[0], rows_by_symbol[summaries[0].symbol], side_by_side=True)
            banner("Trades")
            if trades.empty:
                st.info(no_buys)
            else:
                excel_button({"Trades": trades}, f"{res['raw']}_trades", "xl_trades_single")
                show_table(trades, TRADE_FORMATS, TRADE_COLORED, "trades_single", sort_col="Date")
        with tab_inv:
            draw_investments(all_rows, symbols, single=True, info=res['portfolio'])
        return

    tab_sum, tab_trades, tab_charts, tab_inv = st.tabs(
        ["Per-stock summary", "Trades", "Charts", "Investments"])
    with tab_inv:
        draw_investments(all_rows, symbols, single=False, info=res['portfolio'])
    with tab_sum:
        banner("Per-stock summary")
        shown = [x for x in ranked if x.trades > 0]
        if shown:
            sheets = {"Per-stock summary": summary_frame(shown)}
            for attr, lab in CONCENTRATION:
                sheets[f"By {lab}"] = rank_buckets(summaries, attr, lab)
            excel_button(sheets, "per_stock_summary", "xl_summary")
            show_table(summary_frame(shown), SUMMARY_FORMATS, SUMMARY_COLORED, "summary",
                       sort_col="% of Value", ascending=False)
        else:
            st.info("No stock traded in this period.")
        banner("Concentration by rank (blocks of 10 stocks, best first)")
        for col, (attr, label) in zip(st.columns(3), CONCENTRATION):   # side by side; stacks on phones
            with col:
                st.markdown(f"**By {label}**")
                show_table(rank_buckets(summaries, attr, label),
                           {label: "inr0", f"% of {label}": "pct1"},
                           colored=[label] if attr == "pnl" else (),
                           key=f"buckets_{attr}")
        st.caption("Profit share is of net profit, so it can pass 100% when other stocks make a loss.")
    with tab_trades:
        banner("Trades")
        if trades.empty:
            st.info(no_buys)
        else:
            excel_button({"Trades": trades}, "all_trades", "xl_trades_all")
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
# Full-screen "please wait" overlay shown while a run is computing / rendering.
BUSY_TEMPLATE = """
<style>
@keyframes ath-spin { to { transform: rotate(360deg); } }
.ath-busy { position: fixed; inset: 0; z-index: 999999; display: flex; align-items: center;
            justify-content: center; background: rgba(15, 23, 42, 0.45); }
.ath-busy-card { background: #ffffff; color: #111827; padding: 28px 40px; border-radius: 14px;
                 text-align: center; box-shadow: 0 10px 40px rgba(0,0,0,.35); max-width: 80vw; }
.ath-busy-spin { width: 54px; height: 54px; margin: 0 auto 16px; border-radius: 50%;
                 border: 6px solid #e5e7eb; border-top-color: #7c3aed; animation: ath-spin .9s linear infinite; }
</style>
<div class="ath-busy"><div class="ath-busy-card">
  <div class="ath-busy-spin"></div>
  <div style="font-weight:700;font-size:1.1rem">Processing&hellip;</div>
  <div style="margin-top:6px;font-size:.95rem;font-weight:600">__STATUS__</div>
  <div style="margin-top:6px;font-size:.9rem">This can take a while for many stocks, please wait.</div>
</div></div>
"""


DEFAULT_BUSY_STATUS = "Downloading prices and running the backtest(s)."


def set_busy(status: str = DEFAULT_BUSY_STATUS) -> None:
    """(Re)draw the full-screen 'Processing' overlay with the current status line."""
    busy.markdown(BUSY_TEMPLATE.replace("__STATUS__", status), unsafe_allow_html=True)

# Results live in session_state so sorting (a widget outside the form) doesn't wipe them.
busy = st.empty()
with tab_hist:
    draw_history()
try:
  with tab_run:
    if run_btn or test_btn:
        month_cap = float(stock_limit) if stock_limit else None
        day_cap = float(stock_daily_limit) if stock_daily_limit else None
        if day_cap is None or day_cap == st.session_state.get("_daily_auto"):
            day_cap = month_cap                       # empty / still the auto-filled value: follow the monthly figure
            st.session_state["_daily_auto"] = day_cap
        if day_cap != (float(stock_daily_limit) if stock_daily_limit else None):
            st.session_state["_daily_next"] = day_cap   # show the auto-filled value in the box
            st.session_state["_rerun_for_daily"] = True
        if day_cap and month_cap and day_cap > month_cap:
            st.session_state.pop("_rerun_for_daily", None)
            st.session_state.pop("_daily_next", None)
            st.error("Max investment per stock per day cannot be more than Max investment per stock per month "
                     f"({inr(day_cap, 0)} > {inr(month_cap, 0)}).")
            st.stop()
        day1 = float(day1_investment) if day1_investment else None
        if day1 and day1 > balance:
            st.session_state.pop("_rerun_for_daily", None)
            st.error(f"Day 1 initial investment ({inr(day1, 0)}) cannot be more than the Initial Balance "
                     f"({inr(balance, 0)}).")
            st.stop()
        day1_total = float(day1_total_input) if day1_total_input else None
        n_stocks = 1
        if day1_total and symbol_input.strip().upper() == ALL_STOCKS_KEYWORD:
            try:
                n_stocks = len(load_symbols(STOCKS_FILE))
            except Exception:
                n_stocks = 0                          # prepare() reports the file problem
        if day1_total and n_stocks and day1_total > balance * n_stocks:
            st.session_state.pop("_rerun_for_daily", None)
            st.error(f"Day 1 initial investment total ({inr(day1_total, 0)}) cannot be more than the Initial Balance "
                     f"of all stocks together ({inr(balance * n_stocks, 0)}).")
            st.stop()
        if test_btn and not one_year_fits(start_date, end_date):
            st.session_state.pop("_rerun_for_daily", None)
            st.session_state.pop("result", None)
            st.error(f"Drawdown & Run-up test needs at least 1 year between the start and end date. "
                     f"A start of {start_date:%d-%m-%Y} needs an end date of {window_end(start_date):%d-%m-%Y} or later "
                     f"(you chose {end_date:%d-%m-%Y}).")
            st.stop()
        set_busy()
        st.session_state.pop("result", None)          # a failed run must not leave the old result on screen
        raw_symbol = symbol_input.strip().upper()
        common = (raw_symbol, start_date, end_date, float(balance), int(max_days),
                  float(monthly_limit) if monthly_limit else None, month_cap, day_cap, day1, day1_total)
        if run_btn:
            st.session_state["result"] = run_all(*common, bool(show_all), bool(show_charts),
                                                 strict_stall=bool(strict_stall))
        else:
            cfg_used = config_dict(raw_symbol, balance, max_days, monthly_limit, month_cap, day_cap, day1,
                                   day1_total, strict_stall)
            res = run_scan(*common, config=cfg_used,
                           strict_stall=bool(strict_stall))
            st.session_state["result"] = res
            add_entry(dict(ts=res["ts"], mode=res["mode"], label=scan_label(res["raw"], len(res["symbols"])),
                           config=res["config"], config_dates=[f"{start_date:%d-%m-%Y}", f"{end_date:%d-%m-%Y}"],
                           tried=res["tried"], traded=res["traded"], top_down=res["top_down"], top_up=res["top_up"]))
            st.session_state["_rerun_for_daily"] = True   # redraw so the new test shows in the history tab
    if "result" in st.session_state:
        render(st.session_state["result"])
    if st.session_state.pop("_rerun_for_daily", False):
        st.rerun()                                    # redraw the form / history with the latest values
finally:
    busy.empty()                                      # also clears the overlay if the run stops on an error
