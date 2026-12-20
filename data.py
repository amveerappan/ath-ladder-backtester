"""Market data access (Yahoo Finance via yfinance)."""
import time
from datetime import datetime, timedelta
from typing import NamedTuple

import yfinance as yf

from .config import Config
from .symbols import yahoo_candidates


class Bar(NamedTuple):
    date: datetime
    high: float
    low: float
    close: float


def _history(yahoo_symbol: str, start: str, auto_adjust: bool, retries: int = 2):
    for attempt in range(retries):
        try:
            df = yf.Ticker(yahoo_symbol).history(start=start, auto_adjust=auto_adjust)
            if df is not None and not df.empty:
                return df
        except Exception:
            pass
        time.sleep(0.4 * (attempt + 1))
    return None


def _to_bars(df) -> list[Bar]:
    df = df.dropna(subset=["High", "Low", "Close"])
    bars = []
    for ts, hi, lo, cl in zip(df.index, df["High"], df["Low"], df["Close"]):
        if cl <= 0:
            continue
        hi = max(hi, cl)
        lo = min(lo, cl) if lo > 0 else cl
        bars.append(Bar(ts.to_pydatetime().replace(tzinfo=None), float(hi), float(lo), float(cl)))
    return bars


def fetch_bars(symbol: str, start: datetime, cfg: Config) -> tuple[str, list[Bar]]:
    """Return (yahoo_symbol_used, daily bars). Raises ValueError if nothing is found."""
    fetch_start = (start - timedelta(days=cfg.lookback_days)).strftime("%Y-%m-%d")
    tried = yahoo_candidates(symbol)
    for candidate in tried:
        df = _history(candidate, fetch_start, cfg.auto_adjust)
        if df is not None:
            bars = _to_bars(df)
            if bars:
                return candidate, bars
    raise ValueError(f"No price data for '{symbol}' (tried {', '.join(tried)}).")
