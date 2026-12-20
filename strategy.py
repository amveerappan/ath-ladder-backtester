from dataclasses import dataclass, field
from datetime import datetime, timedelta
import re
import time
from typing import Dict, List, Optional, Tuple

import requests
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
DEFAULT_LOOKBACK_DAYS = 365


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

    def reset_for(self, new_ath: float) -> None:
        """Backward-compatible alias for reset_for_new_ath."""
        self.reset_for_new_ath(new_ath)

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


@dataclass
class MarketFetchResult:
    series: List[Tuple[datetime, float, float, float]]
    source: str  # "yfinance_download", "yfinance_history", "google_spot_only", "none"
    spot_price: Optional[float] = None
    warning: Optional[str] = None


def extract_ticker_code(symbol: str) -> str:
    """Return the core ticker without exchange prefix or Yahoo suffix."""
    sym = symbol.strip().upper()
    if ":" in sym:
        sym = sym.split(":", 1)[1].strip()
    for suffix in (".NS", ".BO"):
        if sym.endswith(suffix):
            sym = sym[: -len(suffix)]
    return sym


def is_numeric_ticker(symbol: str) -> bool:
    """True for numeric exchange codes such as BOM:506854, NSE:543234, or 506854."""
    code = extract_ticker_code(symbol)
    return bool(code) and code.isdigit()


def normalize_yahoo_symbol(symbol: str) -> str:
    """Convert exchange-prefixed tickers like NSE:APOLLO or BOM:540879 to Yahoo suffixes."""
    sym = symbol.strip().upper()
    if sym.startswith("NSE:"):
        ticker = sym.removeprefix("NSE:").strip().split("-")[0]
        if ticker.isdigit():
            return f"{ticker}.BO"
        return ticker if ticker.endswith(".NS") else f"{ticker}.NS"
    if sym.startswith(("BOM:", "BSE:")):
        prefix = "BOM:" if sym.startswith("BOM:") else "BSE:"
        ticker = sym.removeprefix(prefix).strip()
        return ticker if ticker.endswith(".BO") else f"{ticker}.BO"
    if ":" in sym:
        _, ticker = sym.split(":", 1)
        return ticker.strip()
    return sym


def to_google_finance_path(symbol: str) -> Optional[str]:
    """Convert tickers/suffixes to Google Finance quote path format (e.g., 506854:BOM)."""
    sym = symbol.strip().upper()
    if ":" in sym:
        exch, ticker = [p.strip() for p in sym.split(":", 1)]
        if exch == "BSE" or ticker.isdigit():
            exch = "BOM"
        return f"{ticker}:{exch}"
    if sym.endswith(".NS"):
        return f"{sym[:-3]}:NSE"
    if sym.endswith(".BO"):
        return f"{sym[:-3]}:BOM"
    if sym.isdigit():
        return f"{sym}:BOM"
    return None


def _parse_google_finance_price(html: str) -> Optional[float]:
    """Extract spot price from Google Finance HTML across known markup/script variants."""
    m = re.search(r'data-last-price="([0-9,]+(?:\.[0-9]+)?)"', html)
    if m:
        return float(m.group(1).replace(",", ""))

    m = re.search(
        r'class="[^"]*YMlKec fxKbKc[^"]*"[^>]*>(?:₹|Rs\.?|INR\s*)?([0-9,]+(?:\.[0-9]+)?)',
        html,
    )
    if m:
        return float(m.group(1).replace(",", ""))

    for pat in (
        r'\["[^"]+":\s*\[([0-9]+(?:\.[0-9]+)?),',
        r'"price"\s*:\s*\{[^}]*"amount"\s*:\s*"?([0-9,]+(?:\.[0-9]+)?)"?',
    ):
        m = re.search(pat, html)
        if m:
            val = float(m.group(1).replace(",", ""))
            if val > 0:
                return val

    return None


def fetch_google_finance_latest_price(symbol: str, timeout: float = 10.0) -> Optional[float]:
    """Best-effort Google Finance spot quote lookup (no historical OHLC bars)."""
    gf_ticker = to_google_finance_path(symbol)
    if not gf_ticker:
        return None

    url = f"https://www.google.com/finance/quote/{gf_ticker}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        resp = requests.get(url, headers=headers, params={"hl": "en"}, timeout=timeout)
        if resp.status_code != 200:
            return None
        return _parse_google_finance_price(resp.text)
    except Exception:
        return None


def _candidate_yahoo_symbols(symbol: str) -> List[str]:
    primary = normalize_yahoo_symbol(symbol)
    candidates = [primary]
    if primary.endswith(".BO"):
        candidates.append(primary[:-3] + ".NS")
    elif primary.endswith(".NS"):
        candidates.append(primary[:-3] + ".BO")
    return candidates


def _extract_col(df, col_name: str):
    col = df[col_name]
    if hasattr(col, "columns"):
        col = col.iloc[:, 0]
    return col


def _download_candidate(candidate: str, fetch_start: str, auto_adjust: bool):
    for attempt in range(2):
        try:
            df = yf.download(
                candidate,
                start=fetch_start,
                auto_adjust=auto_adjust,
                progress=False,
                threads=False,
            )
            if df is not None and not df.empty:
                return df, "yfinance_download"
        except Exception:
            pass
        time.sleep(0.4 * (attempt + 1))

    try:
        hist = yf.Ticker(candidate).history(start=fetch_start, auto_adjust=auto_adjust)
        if hist is not None and not hist.empty:
            return hist, "yfinance_history"
    except Exception:
        pass

    return None, "none"


def fetch_ohlc_series_with_fallback(
    symbol: str,
    start_date: datetime,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    auto_adjust: bool = True,
    spot_as_single_bar: bool = False,
) -> MarketFetchResult:
    """Use Google Finance spot lookup first for numeric codes; use yfinance for OHLC history."""
    if is_numeric_ticker(symbol):
        gf_price = fetch_google_finance_latest_price(symbol)
        if gf_price is not None and gf_price > 0:
            series = (
                [(datetime.now().replace(tzinfo=None), gf_price, gf_price, gf_price)]
                if spot_as_single_bar
                else []
            )
            return MarketFetchResult(
                series=series,
                source="google_spot_only",
                spot_price=gf_price,
                warning=f"Google Finance spot {gf_price:,.2f} (no historical OHLC bars)",
            )

    fetch_start = (start_date - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    for candidate in _candidate_yahoo_symbols(symbol):
        df, source = _download_candidate(candidate, fetch_start, auto_adjust)
        if df is None:
            continue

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

        if series:
            return MarketFetchResult(series=series, source=source)

    gf_price = fetch_google_finance_latest_price(symbol)
    if gf_price is not None and gf_price > 0:
        series = (
            [(datetime.now().replace(tzinfo=None), gf_price, gf_price, gf_price)]
            if spot_as_single_bar
            else []
        )
        return MarketFetchResult(
            series=series,
            source="google_spot_only",
            spot_price=gf_price,
            warning=f"Google Finance spot {gf_price:,.2f} (no historical OHLC bars)",
        )

    return MarketFetchResult(
        series=[],
        source="none",
        warning=f"No market data returned for symbol '{symbol}'.",
    )


def fetch_ohlc_series(
    symbol: str,
    start_date: datetime,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    auto_adjust: bool = True,
) -> List[Tuple[datetime, float, float, float]]:
    """Backward-compatible wrapper returning daily OHLC bars or raising ValueError."""
    res = fetch_ohlc_series_with_fallback(symbol, start_date, lookback_days, auto_adjust)
    if not res.series:
        raise ValueError(res.warning or f"No market data returned for symbol '{symbol}'.")
    return res.series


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
    if close_price is None or close_price <= 0:
        return DecisionAction(state.symbol, "WAIT", reason="Invalid price")

    if not state.passed_screen:
        return DecisionAction(state.symbol, "WAIT", reason="Failed screen")

    ath_ref = (
        high_price
        if (price_mode == "intraday" and high_price and high_price > 0)
        else close_price
    )
    low_ref = (
        low_price
        if (price_mode == "intraday" and low_price and low_price > 0)
        else close_price
    )

    if ath_ref > state.ath:
        if execute:
            state.reset_for_new_ath(ath_ref)
        return DecisionAction(
            state.symbol,
            "RESET_NEW_ATH",
            reason=f"New ATH {ath_ref:,.2f}",
        )

    if execute and days_elapsed > 0:
        state.days_since_ath += days_elapsed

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

    if (
        state.already_bought
        and state.days_since_ath > max_days_since_ath
        and close_price < state.ath
    ):
        return DecisionAction(
            state.symbol,
            "ROTATE_OUT",
            reason=f"Stalled >{max_days_since_ath}d{topup_tag}",
        )

    drawdown = state.drawdown_from_ath(low_ref)
    if drawdown > -0.10:
        return DecisionAction(state.symbol, "WAIT", reason=f"Above -10% DD{topup_tag}")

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
        state.avg_cost = (
            (total_cost_before + buy_amount) / state.shares if state.shares else 0.0
        )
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
