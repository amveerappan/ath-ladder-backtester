"""Pure strategy logic: state + one-bar decision. No I/O."""
import math
from dataclasses import dataclass, field

from .config import EPS, Config
from .data import Bar


@dataclass
class StockState:
    symbol: str
    ath: float
    allocation: float            # base allocation (grows by newly invested money on each 100% gain, capped)
    original_allocation: float   # starting base allocation, used for the cap
    cash: float                  # un-invested cash
    cycle_base: float            # denominator for ladder % buys
    invested: float = 0.0
    shares: int = 0
    days_since_ath: int = 0
    raised_at: float = 0.0       # invested amount already counted into the base (at the last raise)
    filled: set = field(default_factory=set)

    @classmethod
    def start(cls, symbol: str, balance: float, ath: float) -> "StockState":
        return cls(symbol, ath, balance, balance, balance, balance)

    def value(self, price: float) -> float:
        return self.shares * price

    def pnl(self, price: float) -> float:
        return self.value(price) - self.invested

    def pnl_pct(self, price: float) -> float:
        return self.pnl(price) / self.invested * 100.0 if self.invested > EPS else 0.0

    def _rebase(self, cfg: Config) -> None:
        remaining = max(0.0, self.allocation - self.invested)
        self.cash = 0.0 if remaining < EPS else remaining
        self.cycle_base = self.allocation if cfg.rebase_mode == "original" else self.cash

    def new_ath(self, price: float, cfg: Config) -> None:
        self.ath = price
        self.days_since_ath = 0
        self.filled.clear()
        self._rebase(cfg)

    def raise_base(self, cfg: Config) -> bool:
        """100% gain: base grows by the invested money NOT yet counted in a previous raise,
        capped at N x the original base. (Previously the whole cumulative `invested` was
        added every time, double counting money already added at the last raise.)"""
        cap = self.original_allocation * cfg.max_allocation_multiple
        increment = self.invested - self.raised_at          # only new money since last raise
        new_alloc = min(self.allocation + increment, cap)
        if new_alloc <= self.allocation + EPS:
            return False
        self.allocation = new_alloc
        self.raised_at = self.invested
        self._rebase(cfg)
        return True


@dataclass
class Decision:
    action: str          # "BUY" | "WAIT" | "STALLED" | "NEW_ATH"
    reason: str = ""
    shares: int = 0
    amount: float = 0.0


def step(state: StockState, bar: Bar, days_elapsed: int, cfg: Config) -> Decision:
    """Evaluate one bar and mutate `state` if a buy / reset happens."""
    high, low = (bar.high, bar.low) if cfg.price_mode == "intraday" else (bar.close, bar.close)

    # 100% gain on the invested amount -> raise the base allocation by the newly invested money
    tag = ""
    if state.invested > state.raised_at + EPS and state.value(bar.close) >= 2 * state.invested:
        if state.raise_base(cfg):
            tag = f" | 100% gain: base -> {state.allocation:,.0f}"

    if high > state.ath:
        state.new_ath(high, cfg)
        return Decision("NEW_ATH", f"New ATH {high:,.2f}{tag}")

    state.days_since_ath += days_elapsed

    if state.invested > 0 and state.days_since_ath > cfg.max_days_since_ath and bar.close < state.ath:
        return Decision("STALLED", f"No new ATH for >{cfg.max_days_since_ath}d, buying paused{tag}")

    drawdown = (low - state.ath) / state.ath
    if drawdown > cfg.ladder[0][0]:
        return Decision("WAIT", f"Above {cfg.ladder[0][0]:.0%} drawdown{tag}")

    pending = [(lvl, pct) for lvl, pct in cfg.ladder if drawdown <= lvl and lvl not in state.filled]
    if not pending:
        return Decision("WAIT", f"Rungs already filled{tag}")
    if state.cash <= EPS:
        return Decision("WAIT", f"No cash left{tag}")

    total_pct = sum(pct for _, pct in pending)
    budget = min(state.cash, state.cycle_base * total_pct)
    shares = math.floor(budget / low)          # whole shares only
    if shares < 1:
        return Decision("WAIT", f"Budget {budget:,.0f} below 1 share{tag}")

    cost = shares * low
    state.shares += shares
    state.invested += cost
    state.cash = 0.0 if state.cash - cost < EPS else state.cash - cost
    state.filled.update(lvl for lvl, _ in pending)

    levels = "+".join(f"{lvl:.0%}" for lvl, _ in pending)
    return Decision("BUY", f"{levels} ({total_pct:.0%}){tag}", shares, cost)
