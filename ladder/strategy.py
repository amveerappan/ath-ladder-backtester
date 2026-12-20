"""Pure strategy logic: state + one-bar decision. No I/O."""
import math
from dataclasses import dataclass, field

from .config import EPS, Config
from .data import Bar


@dataclass
class StockState:
    symbol: str
    ath: float
    allocation: float            # total capital earmarked (grows on top-up)
    cash: float                  # un-invested cash
    cycle_base: float            # denominator for ladder % buys
    invested: float = 0.0
    shares: int = 0
    days_since_ath: int = 0
    topup_done: bool = False     # one top-up per ATH cycle
    filled: set = field(default_factory=set)

    @classmethod
    def start(cls, symbol: str, balance: float, ath: float) -> "StockState":
        return cls(symbol, ath, allocation=balance, cash=balance, cycle_base=balance)

    def value(self, price: float) -> float:
        return self.shares * price

    def pnl(self, price: float) -> float:
        return self.value(price) - self.invested

    def pnl_pct(self, price: float) -> float:
        return self.pnl(price) / self.invested * 100.0 if self.invested > EPS else 0.0

    def new_ath(self, price: float, cfg: Config) -> None:
        self.ath = price
        self.days_since_ath = 0
        self.filled.clear()
        self.topup_done = False
        remaining = max(0.0, self.allocation - self.invested)
        self.cash = 0.0 if remaining < EPS else remaining
        self.cycle_base = self.allocation if cfg.rebase_mode == "original" else self.cash

    def topup(self, amount: float) -> None:
        self.allocation = self.invested + amount
        self.cash = amount
        self.cycle_base = self.allocation
        self.topup_done = True


@dataclass
class Decision:
    action: str          # "BUY" | "WAIT" | "STALLED" | "NEW_ATH"
    reason: str = ""
    shares: int = 0
    amount: float = 0.0


def step(state: StockState, bar: Bar, days_elapsed: int, cfg: Config) -> Decision:
    """Evaluate one bar and mutate `state` if a buy / reset happens."""
    high, low = (bar.high, bar.low) if cfg.price_mode == "intraday" else (bar.close, bar.close)

    if high > state.ath:
        state.new_ath(high, cfg)
        return Decision("NEW_ATH", f"New ATH {high:,.2f}")

    state.days_since_ath += days_elapsed

    tag = ""
    if state.invested > 0 and not state.topup_done and state.value(bar.close) > 2 * state.invested:
        state.topup(cfg.topup_amount)
        tag = f" +{cfg.topup_amount:,.0f} top-up"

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
