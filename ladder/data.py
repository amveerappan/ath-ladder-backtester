"""Market data access (Yahoo Finance via yfinance)."""
import time
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import pandas as pd
import yfinance as yf

from .config import Config
from .symbols import yahoo_candidates


IST = timezone(timedelta(hours=5, minutes=30))


def market_is_open(now: datetime | None = None) -> bool:
    """NSE/BSE cash session: Mon-Fri 09:15-15:30 IST (exchange holidays are not known here)."""
    now = (now or datetime.now(IST)).astimezone(IST)
    return now.weekday() < 5 and (9, 15) <= (now.hour, now.minute) <= (15, 30)


def price_freshness_key() -> str:
    """Cache-busting key: changes every minute while the market is open (so the last bar's close is
    the live CMP), and once per day otherwise (the last bar is then the final close)."""
    now = datetime.now(IST)
    return f"live-{int(time.time() // 60)}" if market_is_open(now) else f"closed-{now:%Y-%m-%d}"


class Bar(NamedTuple):
    date: datetime
    high: float
    low: float
    close: float
    open: float = 0.0          # 0 / missing -> treated as the close


def _history(yahoo_symbol: str, start: str | None, auto_adjust: bool, retries: int = 2):
    """Daily OHLC history plus corporate-action events from `start` (YYYY-MM-DD),
    or the full history when `start` is None."""
    span = {"period": "max"} if start is None else {"start": start}
    for attempt in range(retries):
        try:
            df = yf.Ticker(yahoo_symbol).history(auto_adjust=auto_adjust, actions=True, **span)
            if df is not None and not df.empty:
                return df
        except Exception:
            pass
        time.sleep(0.4 * (attempt + 1))
    return None



def _adjust_for_splits(df):
    """Put all OHLC bars on the latest share basis using Yahoo's Stock Splits events.

    Yahoo may return either already split-adjusted history or unadjusted history,
    depending on the corporate action/data source. Detect this per event by checking
    the price ratio across the ex-date:
      * ratio near 1: history is already adjusted; do nothing.
      * pre-close / ex-date-close near split ratio: history is unadjusted; rebase
        all pre-event OHLC prices by the split ratio.

    A bonus issue is economically a split for this purpose (e.g. 4:1 bonus = 5:1
    total share ratio). All prices are normalized to the latest share basis, so
    the backtester can keep share counts in that same basis without a separate
    portfolio-level share conversion.
    """
    if df is None or df.empty or "Stock Splits" not in df.columns:
        return df

    out = df.copy()
    split_values = pd.to_numeric(out["Stock Splits"], errors="coerce").fillna(0.0)
    # Process events chronologically. Each detected event adjusts all earlier rows;
    # later events therefore compound naturally.
    for pos, (idx, ratio) in enumerate(split_values.items()):
        try:
            ratio = float(ratio)
        except (TypeError, ValueError):
            continue
        if not ratio or ratio <= 0 or pos <= 0:
            continue

        prior_close = pd.to_numeric(out["Close"].iloc[:pos], errors="coerce").dropna()
        event_close = pd.to_numeric(pd.Series([out["Close"].iloc[pos]]), errors="coerce").iloc[0]
        if prior_close.empty or pd.isna(event_close) or event_close <= 0:
            continue

        observed = float(prior_close.iloc[-1]) / float(event_close)
        # If already adjusted, observed is normally near 1. If unadjusted,
        # observed is near the split ratio. Allow room for ordinary market movement.
        if abs(observed / ratio - 1.0) <= 0.35:
            factor = ratio
            cols = [c for c in ("Open", "High", "Low", "Close") if c in out.columns]
            out.loc[out.index[:pos], cols] = out.loc[out.index[:pos], cols] / factor

    return out


def _to_bars(df) -> list[Bar]:
    df = _adjust_for_splits(df)
    df = df.dropna(subset=["High", "Low", "Close"])
    opens = df["Open"] if "Open" in df.columns else df["Close"]
    bars = []
    for ts, hi, lo, cl, op in zip(df.index, df["High"], df["Low"], df["Close"], opens):
        if cl <= 0:
            continue
        hi = max(hi, cl)
        lo = min(lo, cl) if lo > 0 else cl
        op = cl if not (op == op and op > 0) else min(max(op, lo), hi)     # NaN/0 -> close; clamp to range
        bars.append(Bar(ts.to_pydatetime().replace(tzinfo=None), float(hi), float(lo), float(cl), float(op)))
    return bars


def fetch_bars(symbol: str, start: datetime, cfg: Config) -> tuple[str, list[Bar]]:
    """Return (yahoo_symbol_used, daily bars). Raises ValueError if nothing is found."""
    fetch_start = None if cfg.lookback_days <= 0 else (start - timedelta(days=cfg.lookback_days)).strftime("%Y-%m-%d")
    tried = yahoo_candidates(symbol)
    for candidate in tried:
        df = _history(candidate, fetch_start, cfg.auto_adjust)
        if df is not None:
            bars = _to_bars(df)
            if bars:
                return candidate, bars
    raise ValueError(f"No price data for '{symbol}' (tried {', '.join(tried)}).")
