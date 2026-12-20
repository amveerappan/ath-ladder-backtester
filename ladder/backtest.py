"""Run the strategy over a bar series and collect results."""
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
    first_bar: datetime
    last_bar: datetime
    last_close: float
    initial_ath: float
    ath: float
    trades: int
    shares: int
    invested: float
    cash: float
    value: float
    pnl: float
    pnl_pct: float
    xirr: float | None                      # annualised %, None if undefined
    flows: list                             # (date, cash flow): buys negative, final value positive


def run_backtest(
    symbol: str,
    yahoo_symbol: str,
    bars: list[Bar],
    start: datetime,
    end: datetime,
    balance: float,
    cfg: Config,
) -> tuple[list[dict], Summary]:
    window = [b for b in bars if start <= b.date <= end]
    if not window:
        raise ValueError(
            f"No trading data between {start:%d-%m-%Y} and {end:%d-%m-%Y} "
            f"(data available {bars[0].date:%d-%m-%Y} to {bars[-1].date:%d-%m-%Y})."
        )

    peak = (lambda b: b.high) if cfg.price_mode == "intraday" else (lambda b: b.close)
    prior_bars = [b for b in bars if b.date < start]
    # latest bar that set the highest peak before the start date
    ath_bar = max(prior_bars, key=lambda b: (peak(b), b.date)) if prior_bars else None
    initial_ath = peak(ath_bar) if ath_bar else peak(window[0])

    state = StockState.start(symbol, balance, initial_ath)
    # days since that ATH as of the first bar (not 0), so the 100-day rule is honoured from day one
    state.days_since_ath = (window[0].date - ath_bar.date).days if ath_bar else 0
    rows: list[dict] = []
    trades = 0
    flows: list[tuple[datetime, float]] = []
    prev = None

    for bar in window:
        days = (bar.date - prev).days if prev else 0
        prev = bar.date
        d = step(state, bar, days, cfg)
        trades += d.action == "BUY"
        if d.action == "BUY":
            flows.append((bar.date, -d.amount))
        rows.append({
            "Stock": symbol,
            "Date": bar.date.date(),
            "Action": d.action,
            "Close": bar.close,
            "ATH": state.ath,
            "UnitsBought": d.shares,
            "NewInvestment": d.amount,
            "BaseAllocation": state.allocation,
            "InvestedAmount": state.invested,
            "RemainAmount": state.cash,
            "CurrentValue": state.value(bar.close),
            "UnrealizedP&L": state.pnl(bar.close),
            "P&L%": state.pnl_pct(bar.close),
            "Reason": d.reason,
        })

    last = window[-1]
    flows.append((last.date, state.value(last.close)))
    summary = Summary(
        symbol=symbol,
        yahoo_symbol=yahoo_symbol,
        first_bar=window[0].date,
        last_bar=last.date,
        last_close=last.close,
        initial_ath=initial_ath,
        ath=state.ath,
        trades=trades,
        shares=state.shares,
        invested=state.invested,
        cash=state.cash,
        value=state.value(last.close),
        pnl=state.pnl(last.close),
        pnl_pct=state.pnl_pct(last.close),
        xirr=xirr(flows) if state.invested > 0 else None,
        flows=flows,
    )
    return rows, summary
