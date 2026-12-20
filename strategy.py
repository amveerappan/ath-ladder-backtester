import argparse
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import yfinance as yf


LADDER_TRANCHES: List[Tuple[float, float]] = [
    (-0.10, 0.10),
    (-0.15, 0.05),
    (-0.20, 0.20),
    (-0.25, 0.10),
    (-0.30, 0.30),
    (-0.35, 0.15),
    (-0.40, 0.10),
]

EPS = 1e-6
TOPUP_AMOUNT = 100_000.0


@dataclass
class StockState:
    symbol: str
    original_balance: float          # Total base allocation (invested + topup on >100% gain)
    cycle_base_allocation: float     # Denominator for drawdown % buys
    available_balance: float         # Remaining balance tracked by the state machine
    purchased_amount: float = 0.0
    shares: float = 0.0
    avg_cost: float = 0.0
    ath: float = 0.0
    days_since_ath: int = 0
    passed_screen: bool = True
    filled_levels: Dict[float, bool] = field(
        default_factory=lambda: {lvl: False for lvl, _ in LADDER_TRANCHES}
    )
    doubled_triggered: bool = False
    topup_done_in_ath_cycle: bool = False
    rebase_mode: str = "remaining"   # "remaining" (default) or "original"

    @property
    def already_bought(self) -> bool:
        return self.purchased_amount > 0.0

    def current_value(self, price: float) -> float:
        return self.shares * price

    def unrealized_pnl(self, price: float) -> float:
        return self.current_value(price) - self.purchased_amount

    def unrealized_pnl_pct(self, price: float) -> float:
        if self.purchased_amount <= EPS:
            return 0.0
        return (self.unrealized_pnl(price) / self.purchased_amount) * 100.0

    def drawdown_from_ath(self, price: float) -> float:
        if self.ath <= 0:
            return 0.0
        return (price - self.ath) / self.ath

    def unfilled_reached_levels(self, drawdown: float) -> List[Tuple[float, float]]:
        """All ladder rungs <= current drawdown that have not yet been filled in this ATH cycle."""
        return [
            (lvl, pct)
            for lvl, pct in LADDER_TRANCHES
            if drawdown <= lvl and not self.filled_levels.get(lvl, False)
        ]

    def reset_for_new_ath(self, new_ath: float) -> None:
        """On a new ATH: reset days/levels/cycle-topup flag and rebase cycle allocation."""
        self.ath = new_ath
        self.days_since_ath = 0
        self.filled_levels = {lvl: False for lvl, _ in LADDER_TRANCHES}
        self.topup_done_in_ath_cycle = False
        remaining = max(0.0, self.original_balance - self.purchased_amount)
        self.available_balance = 0.0 if remaining < EPS else remaining
        if self.rebase_mode == "original":
            self.cycle_base_allocation = self.original_balance
        else:
            self.cycle_base_allocation = self.available_balance

    def apply_100pct_gain_topup(self, topup_amount: float = TOPUP_AMOUNT) -> None:
        """Set base allocation to (purchased_amount + topup_amount) and refill remaining cash."""
        self.original_balance = self.purchased_amount + topup_amount
        self.available_balance = topup_amount
        self.cycle_base_allocation = self.original_balance
        self.doubled_triggered = True
        self.topup_done_in_ath_cycle = True


@dataclass
class DecisionAction:
    symbol: str
    action: str  # "BUY", "WAIT", "ROTATE_OUT", "RESET_NEW_ATH"
    levels: List[float] = field(default_factory=list)
    amount: float = 0.0
    shares_bought: float = 0.0
    reason: str = ""


def rank_candidates_by_ath_age(
    states: List[StockState],
    max_days_rule: int = 100,
) -> List[StockState]:
    """Sort candidates by fewest days since ATH (freshest pullbacks first)."""
    eligible = [s for s in states if s.passed_screen]
    return sorted(
        eligible,
        key=lambda s: (s.days_since_ath > max_days_rule, s.days_since_ath, s.symbol),
    )


def evaluate_and_execute(
    state: StockState,
    close_price: float,
    high_price: Optional[float] = None,
    low_price: Optional[float] = None,
    price_mode: str = "intraday",
    max_days_since_ath: int = 100,
    days_elapsed: int = 1,
    topup_amount: float = TOPUP_AMOUNT,
    execute: bool = True,
) -> DecisionAction:
    if close_price <= 0:
        return DecisionAction(state.symbol, "WAIT", reason="Invalid price")

    if not state.passed_screen:
        return DecisionAction(state.symbol, "WAIT", reason="Failed screen")

    ath_ref = high_price if (price_mode == "intraday" and high_price and high_price > 0) else close_price
    low_ref = low_price if (price_mode == "intraday" and low_price and low_price > 0) else close_price

    # 1. New ATH -> rebase cycle_base_allocation & reset ladder (and allow 1 top-up in new cycle)
    if ath_ref > state.ath:
        if execute:
            state.reset_for_new_ath(ath_ref)
        return DecisionAction(
            state.symbol,
            "RESET_NEW_ATH",
            reason=f"New ATH {ath_ref:,.2f}",
        )

    # Advance ATH age on non-ATH bars when executing
    if execute and days_elapsed > 0:
        state.days_since_ath += days_elapsed

    # 2. If unrealized profit > 100%, set base allocation to invested + topup_amount (once/ATH cycle)
    topup_tag = ""
    pre_val = state.current_value(close_price)
    if (
        state.purchased_amount > 0
        and not state.topup_done_in_ath_cycle
        and pre_val > 2.0 * state.purchased_amount
    ):
        if execute:
            state.apply_100pct_gain_topup(topup_amount)
        topup_tag = " +100k top-up"

    # 3. Stalled / High ATH age rotation check
    if state.already_bought and state.days_since_ath > max_days_since_ath and close_price < state.ath:
        return DecisionAction(
            state.symbol,
            "ROTATE_OUT",
            reason=f"Stalled >{max_days_since_ath}d{topup_tag}",
        )

    drawdown = state.drawdown_from_ath(low_ref)
    if drawdown > -0.10:
        return DecisionAction(state.symbol, "WAIT", reason=f"Above -10% DD{topup_tag}")

    # 4. Cumulative unfilled rungs <= drawdown
    pending_tranches = state.unfilled_reached_levels(drawdown)
    if not pending_tranches:
        deepest = min(lvl for lvl, _ in LADDER_TRANCHES if drawdown <= lvl)
        return DecisionAction(
            state.symbol,
            "WAIT",
            levels=[deepest],
            reason=f"Filled{topup_tag}",
        )

    if state.available_balance <= EPS:
        return DecisionAction(
            state.symbol,
            "WAIT",
            levels=[lvl for lvl, _ in pending_tranches],
            reason=f"No balance{topup_tag}",
        )

    total_pct = sum(pct for _, pct in pending_tranches)
    raw_buy_amount = state.cycle_base_allocation * total_pct
    buy_amount = min(state.available_balance, raw_buy_amount)

    exec_price = low_ref if price_mode == "intraday" else close_price
    shares = buy_amount / exec_price
    levels_str = "+".join(f"{lvl:.0%}" for lvl, _ in pending_tranches)

    if execute:
        total_cost_before = state.avg_cost * state.shares
        state.shares += shares
        state.purchased_amount += buy_amount
        rem = state.available_balance - buy_amount
        state.available_balance = 0.0 if rem < EPS else rem
        state.avg_cost = (total_cost_before + buy_amount) / state.shares if state.shares else 0.0
        for lvl, _ in pending_tranches:
            state.filled_levels[lvl] = True

    reason = f"{levels_str} ({total_pct:.0%}){topup_tag}"
    return DecisionAction(
        state.symbol,
        "BUY",
        levels=[lvl for lvl, _ in pending_tranches],
        amount=buy_amount,
        shares_bought=shares,
        reason=reason,
    )


def normalize_yahoo_symbol(symbol: str) -> str:
    """Convert exchange-prefixed tickers like NSE:SANSERA or BOM:SANSERA to Yahoo suffixes."""
    sym = symbol.strip().upper()
    if sym.startswith("NSE:"):
        ticker = sym.removeprefix("NSE:").strip()
        return ticker if ticker.endswith(".NS") else f"{ticker}.NS"
    if sym.startswith("BOM:"):
        ticker = sym.removeprefix("BOM:").strip()
        return ticker if ticker.endswith(".BO") else f"{ticker}.BO"
    if sym.startswith("BSE:"):
        ticker = sym.removeprefix("BSE:").strip()
        return ticker if ticker.endswith(".BO") else f"{ticker}.BO"
    return sym


def parse_ddmmyyyy(date_str: str) -> datetime:
    try:
        return datetime.strptime(date_str, "%d%m%Y")
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid date '{date_str}'. Expected format ddmmyyyy (e.g., 01012024)."
        ) from exc


def _extract_col(df, col_name: str):
    col = df[col_name]
    if hasattr(col, "columns"):
        col = col.iloc[:, 0]
    return col


def fetch_ohlc_series(
    symbol: str,
    start_date: datetime,
    lookback_days: int = 365,
    auto_adjust: bool = True,
) -> List[Tuple[datetime, float, float, float]]:
    """Fetch daily High, Low, Close prices starting from start_date (with lookback to seed ATH)."""
    fetch_start = (start_date - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    df = yf.download(symbol, start=fetch_start, auto_adjust=auto_adjust, progress=False)
    if df.empty:
        raise ValueError(f"No market data returned for symbol '{symbol}'.")

    high_s = _extract_col(df, "High")
    low_s = _extract_col(df, "Low")
    close_s = _extract_col(df, "Close")

    series: List[Tuple[datetime, float, float, float]] = []
    for ts in close_s.index:
        hi = float(high_s.loc[ts])
        lo = float(low_s.loc[ts])
        cl = float(close_s.loc[ts])
        if cl > 0:
            hi = max(hi, cl) if hi > 0 else cl
            lo = min(lo, cl) if lo > 0 else cl
            series.append((ts.to_pydatetime().replace(tzinfo=None), hi, lo, cl))
    return series


def format_log_table(
    records: List[
        Tuple[str, float, float, str, float, float, float, float, float, float, float, float, str]
    ]
) -> str:
    headers = [
        "Date",
        "Close",
        "ATH",
        "UnitsBought",
        "NewInvestment",
        "BaseAllocation",
        "InvestedAmount",
        "RemainAmount",
        "CurrentValue",
        "UnrealizedP&L",
        "P&L%",
        "Reason",
    ]
    rows = [
        [
            dt_str,
            f"{cl:,.2f}",
            f"{ath:,.2f}",
            f"{units:,.4f}" if action == "BUY" else "-",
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
    aligns = ["l", "r", "r", "r", "r", "r", "r", "r", "r", "r", "r", "l"]

    def fmt_row(vals: List[str]) -> str:
        parts = [
            v.rjust(w) if a == "r" else v.ljust(w)
            for v, w, a in zip(vals, widths, aligns)
        ]
        return "| " + " | ".join(parts) + " |"

    sep = "| " + " | ".join(
        ("-" * max(1, w - 1) + ":" if a == "r" else "-" * w)
        for w, a in zip(widths, aligns)
    ) + " |"
    return "\n".join([fmt_row(headers), sep, *(fmt_row(r) for r in rows)])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backtest the ATH drawdown ladder strategy on a real stock."
    )
    parser.add_argument(
        "symbol",
        help="Stock ticker (e.g., AAPL, NSE:APOLLO, BOM:540879, APOLLO.NS)",
    )
    parser.add_argument(
        "start_date",
        type=parse_ddmmyyyy,
        help="Backtest start date in ddmmyyyy format (e.g., 01012024)",
    )
    parser.add_argument(
        "--price-mode",
        choices=["intraday", "close"],
        default="intraday",
        help="Use High/Low for ATH & ladder triggers (intraday) or Close only (close)",
    )
    parser.add_argument(
        "--raw-prices",
        action="store_true",
        help="Fetch unadjusted OHLC prices (auto_adjust=False) instead of split/dividend adjusted",
    )
    parser.add_argument(
        "--balance",
        type=float,
        default=100_000.0,
        help="Initial allocation balance (default: 100000)",
    )
    parser.add_argument(
        "--topup-amount",
        type=float,
        default=TOPUP_AMOUNT,
        help="Top-up cash added on >100%% gain (default: 100000)",
    )
    parser.add_argument(
        "--max-days",
        type=int,
        default=100,
        help="Max days since ATH before rotation flag (default: 100)",
    )
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=365,
        help="Prior calendar days used to seed initial ATH (default: 365)",
    )
    parser.add_argument(
        "--all-rows",
        action="store_true",
        help="Print all rows (WAIT, RESET_NEW_ATH, ROTATE_OUT) instead of BUY rows only",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    raw_symbol = args.symbol.strip().upper()
    yahoo_symbol = normalize_yahoo_symbol(raw_symbol)
    auto_adjust = not args.raw_prices
    series = fetch_ohlc_series(
        yahoo_symbol,
        args.start_date,
        lookback_days=args.lookback_days,
        auto_adjust=auto_adjust,
    )

    prior_highs = [hi for dt, hi, _lo, _cl in series if dt < args.start_date]
    backtest_rows = [(dt, hi, lo, cl) for dt, hi, lo, cl in series if dt >= args.start_date]
    if not backtest_rows:
        raise SystemExit(
            f"No trading bars found for {raw_symbol} ({yahoo_symbol}) on or after {args.start_date:%Y-%m-%d}."
        )

    initial_ath = max(prior_highs) if prior_highs else backtest_rows[0][1]

    stock = StockState(
        symbol=raw_symbol,
        original_balance=args.balance,
        cycle_base_allocation=args.balance,
        available_balance=args.balance,
        ath=initial_ath,
        days_since_ath=0,
        rebase_mode="remaining",
    )

    records: List[
        Tuple[str, float, float, str, float, float, float, float, float, float, float, float, str]
    ] = []
    prev_dt: datetime = backtest_rows[0][0]

    for idx, (dt, hi, lo, cl) in enumerate(backtest_rows):
        days_elapsed = 0 if idx == 0 else max(1, (dt - prev_dt).days)
        prev_dt = dt

        res = evaluate_and_execute(
            stock,
            close_price=cl,
            high_price=hi,
            low_price=lo,
            price_mode=args.price_mode,
            max_days_since_ath=args.max_days,
            days_elapsed=days_elapsed,
            topup_amount=args.topup_amount,
        )
        if not args.all_rows and res.action != "BUY":
            continue

        records.append(
            (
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
            )
        )

    # Append final row showing today's (latest available close) value
    latest_dt, _latest_hi, _latest_lo, latest_cl = backtest_rows[-1]
    records.append(
        (
            latest_dt.strftime("%d%m%Y"),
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
        )
    )

    adj_label = "unadjusted" if args.raw_prices else "auto_adjust"
    print(
        f"Symbol: {raw_symbol} ({yahoo_symbol}) | Mode: {args.price_mode} ({adj_label}) | "
        f"Start: {args.start_date:%d%m%Y} | Seed ATH: {initial_ath:,.2f}"
    )
    print(format_log_table(records))
