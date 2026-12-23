"""Market data access (Yahoo Finance via yfinance)."""
import time
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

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
    """Daily history from `start` (YYYY-MM-DD), or the full history when `start` is None.

    Ask Yahoo Finance for corporate-action-aware, repaired history. `repair=True` lets
    yfinance correct certain split/dividend-related price anomalies where supported.
    """
    span = {"period": "max"} if start is None else {"start": start}
    for attempt in range(retries):
        try:
            df = yf.Ticker(yahoo_symbol).history(
                auto_adjust=auto_adjust,
                actions=True,
                repair=attempt == 0,     # retry without repair if the repaired download fails
                **span,
            )
            if df is not None and not df.empty:
                return df
        except Exception:
            pass
        time.sleep(0.4 * (attempt + 1))
    return None


def _to_bars(df) -> list[Bar]:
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
