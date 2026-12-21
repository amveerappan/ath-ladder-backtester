"""Rolling 1-year window scan: run the backtest on every 1-year window inside a date range."""
from datetime import date, datetime, timedelta
from typing import Callable

import pandas as pd

from .backtest import run_portfolio
from .config import EPS, Config
from .data import Bar
from .metrics import xirr


def window_end(start: date) -> date:
    """Last day of the 1-year window that begins on `start` (1 Jan 2020 -> 31 Dec 2020, 2 Jan 2020 -> 1 Jan 2021)."""
    try:
        nxt = start.replace(year=start.year + 1)
    except ValueError:                                   # 29 Feb -> 28 Feb next year
        nxt = start.replace(year=start.year + 1, day=28)
    return nxt - timedelta(days=1)


def one_year_fits(start: date, end: date) -> bool:
    return window_end(start) <= end


def windows(start: date, end: date) -> list[tuple[date, date]]:
    """Every 1-year window [s, window_end(s)] with s moving one calendar day at a time, ending by `end`."""
    out, s = [], start
    while window_end(s) <= end:
        out.append((s, window_end(s)))
        s += timedelta(days=1)
    return out


def scan_both(
    data: dict[str, tuple[str, list[Bar]]],
    symbols: list[str],
    start: date,
    end: date,
    balance: float,
    cfg: Config,
    monthly_limit: float | None,
    stock_limit: float | None,
    daily_limit: float | None,
    day1: float | None,
    top: int = 10,
    progress: Callable[[int, int], None] | None = None,
    day1_total: float | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, int, int]:
    """Backtest every 1-year window once and return (drawdown top-N, run-up top-N, windows tried, windows with buys).

    Ranked by Profit % on the invested amount: drawdown = most negative first, run-up = most positive first.
    Windows in which nothing was bought are ignored (they have no profit % to rank).
    """
    wins = windows(start, end)
    if not wins:
        raise ValueError("The date range must cover at least 1 year (start date to the day before its next anniversary).")
    results = []
    for i, (ws, we) in enumerate(wins, 1):
        _, summaries, _, _ = run_portfolio(
            data, symbols, datetime.combine(ws, datetime.min.time()), datetime.combine(we, datetime.min.time()),
            balance, cfg, monthly_limit, stock_limit, daily_limit, day1, day1_total)
        if progress and (i % 10 == 0 or i == len(wins)):
            progress(i, len(wins))
        invested = sum(s.invested for s in summaries)
        if invested <= EPS:
            continue
        value = sum(s.value for s in summaries)
        results.append({
            "Start": ws, "End": we,
            "Stocks traded": sum(1 for s in summaries if s.trades > 0),
            "Trades": sum(s.trades for s in summaries),
            "Invested": invested, "Value": value, "P&L": value - invested,
            "P&L %": (value - invested) / invested * 100.0,
            "XIRR": xirr([f for s in summaries for f in s.flows]),
        })
    cols = ["Start", "End", "Stocks traded", "Trades", "Invested", "Value", "P&L", "P&L %", "XIRR"]
    df = pd.DataFrame(results, columns=cols)
    df["XIRR"] = df["XIRR"].astype(float)

    def ranked(ascending: bool) -> pd.DataFrame:
        out = df.sort_values("P&L %", ascending=ascending, kind="mergesort").head(top).reset_index(drop=True)
        out.insert(0, "Rank", range(1, len(out) + 1))
        return out

    return ranked(True), ranked(False), len(wins), len(results)
