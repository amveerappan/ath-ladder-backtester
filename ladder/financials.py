"""Latest-quarter financials from Yahoo Finance: Sales, EBIT, Net profit, EPS."""
import pandas as pd
import streamlit as st
import yfinance as yf

from .symbols import yahoo_candidates

COLS = ["Sales", "EBIT", "Net profit", "EPS"]
# column -> Yahoo income-statement row names (first one found wins)
ROWS = {
    "Sales": ("Total Revenue", "Operating Revenue"),
    "EBIT": ("EBIT", "Operating Income"),
    "Net profit": ("Net Income", "Net Income Common Stockholders"),
    "EPS": ("Diluted EPS", "Basic EPS"),
}


def _from_yahoo(symbol: str) -> dict | None:
    for cand in yahoo_candidates(symbol):
        try:
            q = yf.Ticker(cand).quarterly_income_stmt
        except Exception:
            continue
        if q is None or q.empty:
            continue
        indian = cand.endswith((".NS", ".BO"))
        scale = 1e7 if indian else 1e6                       # INR -> crore, others -> millions
        cols = sorted(q.columns)[-6:]                         # oldest -> newest
        data = {}
        for label, names in ROWS.items():
            n = next((x for x in names if x in q.index), None)
            div = 1 if label == "EPS" else scale
            data[label] = [None if n is None else float(q.at[n, c]) / div for c in cols]
        df = pd.DataFrame(data, index=[pd.Timestamp(c).strftime("%b %Y") for c in cols])
        return dict(df=df, source=f"Yahoo Finance ({cand})",
                    unit="₹ crore (EPS in ₹)" if indian else "millions of reporting currency (EPS per share)")
    return None


def _growth(cur, prev) -> float | None:
    if cur is None or prev is None or pd.isna(cur) or pd.isna(prev) or prev <= 0:
        return None
    return (cur / prev - 1.0) * 100.0


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def load_financials(symbol: str) -> dict:
    """Return {'table', 'source', 'unit', 'yoy_base'}: rows YOY % + last three quarters, columns COLS."""
    res = _from_yahoo(symbol)
    if not res or res["df"].isna().all().all():
        raise ValueError(f"No financial data found for '{symbol}' on Yahoo Finance.")
    df = res["df"]
    latest = pd.to_datetime(df.index[-1], format="%b %Y")
    year_ago = next((lab for lab in df.index
                     if abs((latest - pd.to_datetime(lab, format="%b %Y")).days - 365) <= 20), None)
    rows = {"YOY %": {c: _growth(df[c].iloc[-1], df[c].loc[year_ago] if year_ago else None) for c in COLS}}
    for lab in list(df.index[-3:])[::-1]:                  # this quarter, last quarter, last but 1
        rows[lab] = {c: df.at[lab, c] for c in COLS}
    return dict(table=pd.DataFrame(rows).T[COLS], source=res["source"], unit=res["unit"], yoy_base=year_ago)
