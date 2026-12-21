"""Run the strategy over all stocks day by day (shared monthly limit, priority by days since ATH)."""
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from .config import Config
from .data import Bar
from .metrics import xirr
from .strategy import StockState, step


@dataclass
class Summary:
    symbol: str
    yahoo_symbol: str
    balance: float                          # capital allocated to this stock
    first_bar: datetime
    last_bar: datetime
    last_close: float
    initial_ath: float
    ath: float
    days_since_ath: int                     # on the last bar
    trades: int
    shares: int
    invested: float
    cash: float
    value: float
    pnl: float
    pnl_pct: float
    xirr: float | None                      # annualised %, None if undefined
    flows: list                             # (date, cash flow): buys negative, final value positive


def run_portfolio(
    data: dict[str, tuple[str, list[Bar]]],     # symbol -> (yahoo symbol, bars)
    symbols: list[str],
    start: datetime,
    end: datetime,
    balance: float,
    cfg: Config,
    monthly_limit: float | None = None,
    stock_monthly_limit: float | None = None,
    stock_daily_limit: float | None = None,
    day1_investment: float | None = None,
    day1_total: float | None = None,
) -> tuple[list[dict], list[Summary], list[str], dict]:
    """Returns (rows, summaries, errors, info).

    Every stock has its own `balance`. Each day the stocks that have a bar are processed in priority
    order: fewest days since their ATH first. A buy only goes through while the total invested in
    that calendar month (all stocks together) stays within `monthly_limit`
    (default: cfg.monthly_limit_multiple x balance). `stock_monthly_limit` (default: none) also caps what
    a single stock may take per calendar month, and `stock_daily_limit` (default: none) caps what a single stock may take on one day; a rung that hits either cap is bought in part and its
    rest waits for the following days / month while the price is still at that rung.
    `day1_investment` (default: none) is an extra amount per stock bought at the close of its first bar in the
    window, outside the ladder; it comes out of the stock's balance.
    `day1_total` (default: none) is the Day 1 budget for all stocks together. On its own it is split equally
    between the stocks; with `day1_investment` also set, each stock gets that amount, in priority order, until
    the total is used up.
    When either Day 1 figure is set, `monthly_limit`, `stock_monthly_limit` and `stock_daily_limit` start from
    the 2nd calendar month: none of them applies to any buy in the month of `start`. A stock whose first bar
    comes later has its Day 1 buy held to `stock_monthly_limit`.
    """
    limit = monthly_limit if monthly_limit and monthly_limit > 0 else cfg.monthly_limit_multiple * balance
    peak = (lambda b: b.high) if cfg.price_mode == "intraday" else (lambda b: b.close)

    stocks: dict[str, dict] = {}
    errors: list[str] = []
    for sym in symbols:
        if sym not in data:
            continue
        yahoo, bars = data[sym]
        window = [b for b in bars if start <= b.date <= end]
        if not window:
            errors.append(f"{sym}: No trading data between {start:%d-%m-%Y} and {end:%d-%m-%Y} "
                          f"(data available {bars[0].date:%d-%m-%Y} to {bars[-1].date:%d-%m-%Y}).")
            continue
        prior = [b for b in bars if b.date < start]
        seed = max(prior, key=peak) if prior else window[0]        # the bar that made the ATH
        stocks[sym] = dict(
            yahoo=yahoo, window=window, by_date={b.date: b for b in window},
            initial_ath=peak(seed),
            state=StockState.start(sym, balance, peak(seed), seed.date),
            rows=[], flows=[], trades=0,
        )

    def log_row(sym, d, bar, st, action, shares, amount, reason):
        return {
            "Stock": sym,
            "Date": d.date(),
            "Action": action,
            "Close": bar.close,
            "ATH": st.ath,
            "ATHDiff": (bar.close / st.ath - 1.0) * 100.0 if st.ath > 0 else 0.0,
            "DaysSinceATH": st.days_since_ath(d),
            "UnitsBought": shares,
            "NewInvestment": amount,
            "BaseAllocation": st.allocation,
            "InvestedAmount": st.invested,
            "RemainAmount": st.cash,
            "CurrentValue": st.value(bar.close),
            "UnrealizedP&L": st.pnl(bar.close),
            "P&L%": st.pnl_pct(bar.close),
            "Reason": reason,
        }

    order = {s: i for i, s in enumerate(symbols)}
    dates = sorted({b.date for s in stocks.values() for b in s["window"]})
    spent: dict[tuple[int, int], float] = defaultdict(float)
    spent_stock: dict[tuple[str, int, int], float] = defaultdict(float)
    stock_cap = stock_monthly_limit if stock_monthly_limit and stock_monthly_limit > 0 else float('inf')
    day_cap = stock_daily_limit if stock_daily_limit and stock_daily_limit > 0 else float('inf')
    day1 = day1_investment if day1_investment and day1_investment > 0 else 0.0
    total = day1_total if day1_total and day1_total > 0 else 0.0
    day1_each = day1 or (total / len(stocks) if stocks else 0.0)      # total only: equal split
    day1_left = total or float('inf')
    held_back = 0

    for d in dates:
        month = (d.year, d.month)
        free = bool(day1_each) and month == (start.year, start.month)      # Day 1 set: no limits in the 1st month
        month_limit, month_stock_cap, today_cap = (float('inf'),) * 3 if free else (limit, stock_cap, day_cap)
        today = [sym for sym in stocks if d in stocks[sym]["by_date"]]
        today.sort(key=lambda sym: (stocks[sym]["state"].days_since_ath(d), order[sym]))
        for sym in today:
            s, st, bar = stocks[sym], stocks[sym]["state"], stocks[sym]["by_date"][d]
            if day1_each and "day1" not in s:             # first bar of the window: the separate Day 1 purchase
                s["day1"] = True
                want = min(day1_each, day1_left, st.cash)
                month_room = max(0.0, month_stock_cap - spent_stock[(sym, *month)])
                n = math.floor(min(want, month_room) / bar.close) if bar.close > 0 else 0
                limited = bar.close > 0 and n < math.floor(want / bar.close)     # the monthly limit cut it short
                held_back += limited
                if n >= 1:
                    cost = n * bar.close
                    st.cash -= cost
                    st.shares += n
                    st.invested += cost
                    spent_stock[(sym, *month)] += cost
                    day1_left -= cost
                    if cfg.rebase_mode != "original":          # ladder sizes its rungs on what Day 1 left
                        st.cycle_base = st.cash
                    s["trades"] += 1
                    s["flows"].append((d, -cost))
                    reason = "Day 1 initial investment" + (" | cut by the per-stock monthly limit" if limited else "")
                    s["rows"].append(log_row(sym, d, bar, st, "BUY", n, cost, reason))
            room = min(month_limit - spent[month], month_stock_cap - spent_stock[(sym, *month)], today_cap)   # one step per stock per day
            dec = step(st, bar, cfg, room)
            held_back += dec.capped
            if dec.action == "BUY":
                spent[month] += dec.amount
                spent_stock[(sym, *month)] += dec.amount
                s["trades"] += 1
                s["flows"].append((d, -dec.amount))
            s["rows"].append(log_row(sym, d, bar, st, dec.action, dec.shares, dec.amount, dec.reason))

    rows: list[dict] = []
    summaries: list[Summary] = []
    for sym in symbols:
        if sym not in stocks:
            continue
        s, st = stocks[sym], stocks[sym]["state"]
        last = s["window"][-1]
        flows = s["flows"] + [(last.date, st.value(last.close))]
        rows += s["rows"]
        summaries.append(Summary(
            symbol=sym, yahoo_symbol=s["yahoo"], balance=balance,
            first_bar=s["window"][0].date, last_bar=last.date, last_close=last.close,
            initial_ath=s["initial_ath"], ath=st.ath, days_since_ath=st.days_since_ath(last.date),
            trades=s["trades"], shares=st.shares, invested=st.invested, cash=st.cash,
            value=st.value(last.close), pnl=st.pnl(last.close), pnl_pct=st.pnl_pct(last.close),
            xirr=xirr(flows) if st.invested > 0 else None, flows=flows,
        ))
    info = dict(limit=limit, stock_limit=None if stock_cap == float('inf') else stock_cap, daily_limit=None if day_cap == float('inf') else day_cap, day1=day1 or None, day1_total=total or None, held_back=held_back, spent={f"{y}-{m:02d}": v for (y, m), v in sorted(spent.items())})
    return rows, summaries, errors, info
