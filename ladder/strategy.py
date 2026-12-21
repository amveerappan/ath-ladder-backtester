"""Pure strategy logic: state + one-bar decision. No I/O."""
import math
from dataclasses import dataclass, field
from datetime import datetime

from .config import EPS, Config
from .data import Bar


@dataclass
class StockState:
    symbol: str
    ath: float
    ath_date: datetime           # date the current ATH was made (drives "days since ATH")
    allocation: float            # base allocation (grows by +invested on each 100% gain, capped)
    original_allocation: float   # starting base allocation, used for the cap
    cash: float                  # un-invested cash
    cycle_base: float            # denominator for ladder % buys
    invested: float = 0.0
    shares: int = 0
    raised_at: float = 0.0       # invested amount when the base was last raised
    raises: int = 0              # number of base top-ups done so far
    filled: set = field(default_factory=set)
    partial: dict = field(default_factory=dict)   # rung level -> amount already spent on a part-filled rung

    @classmethod
    def start(cls, symbol: str, balance: float, ath: float, ath_date: datetime) -> "StockState":
        return cls(symbol, ath, ath_date, balance, balance, balance, balance)

    def days_since_ath(self, on: datetime) -> int:
        return max(0, (on - self.ath_date).days)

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

    def new_ath(self, price: float, on: datetime, cfg: Config) -> None:
        self.ath = price
        self.ath_date = on
        self.filled.clear()
        self.partial.clear()
        self._rebase(cfg)

    def raise_base(self, cfg: Config) -> bool:
        """Top-up: new base = original base + invested so far, never above N x the original base
        (e.g. 50,000 -> at most 1,50,000; 1,00,000 -> at most 3,00,000), in any number of steps."""
        cap = self.original_allocation * cfg.max_allocation_multiple
        new_alloc = min(self.original_allocation + self.invested, cap)
        if new_alloc <= self.allocation + EPS:
            return False
        self.allocation = new_alloc
        self.raised_at = self.invested
        self.raises += 1
        self._rebase(cfg)
        return True


@dataclass
class Decision:
    action: str          # "BUY" | "WAIT" | "STALLED" | "NEW_ATH"
    reason: str = ""
    shares: int = 0
    amount: float = 0.0
    capped: bool = False  # a rung was held back by the monthly investment limit


def _fill_price(level: float, bar: Bar, ath: float, cfg: Config) -> float:
    """Price at which the rung `level` is assumed to fill on this bar."""
    if cfg.price_mode != "intraday":
        return bar.close
    if cfg.fill_mode == "low":
        return bar.low
    rung = ath * (1.0 + level)                       # price at which the rung triggers (>= bar.low)
    px = min(rung, bar.open) if bar.open > 0 else rung   # gapped below the rung -> filled at the open
    return max(px, bar.low)


def step(state: StockState, bar: Bar, cfg: Config, spend_cap: float = math.inf) -> Decision:
    """Evaluate one bar and mutate `state` if a buy / reset happens.

    `spend_cap` is what may still be invested in this stock now (the lower of the monthly room left
    across all stocks and the stock's own monthly room). A rung that does not fit is bought in part;
    the rest stays open and is retried on later bars, including next month.

    Note: a bar's High and Low cannot be ordered within the day, so a bar that sets a new ATH is
    treated as a reset only; any dip on that same bar is ignored (buying starts from the next bar).
    """
    high, low = (bar.high, bar.low) if cfg.price_mode == "intraday" else (bar.close, bar.close)

    # 1st top-up at a 100% gain on the invested amount, later top-ups only at a 200% gain
    # (once per invested amount)
    tag = ""
    gain = cfg.first_raise_gain if state.raises == 0 else cfg.next_raise_gain
    if state.invested > state.raised_at + EPS and state.value(bar.close) >= (1 + gain) * state.invested:
        if state.raise_base(cfg):
            tag = f" | {gain:.0%} gain: base -> {state.allocation:,.0f}"

    if high > state.ath:
        state.new_ath(high, bar.date, cfg)
        return Decision("NEW_ATH", f"New ATH {high:,.2f}{tag}")

    days_since_ath = state.days_since_ath(bar.date)

    stall_applies = state.invested > 0 or not cfg.stall_requires_position
    if stall_applies and days_since_ath > cfg.max_days_since_ath and bar.close < state.ath:
        return Decision("STALLED", f"No new ATH for >{cfg.max_days_since_ath}d, buying paused{tag}")

    drawdown = (low - state.ath) / state.ath
    if drawdown > cfg.ladder[0][0]:
        return Decision("WAIT", f"Above {cfg.ladder[0][0]:.0%} drawdown{tag}")

    pending = [(lvl, pct) for lvl, pct in cfg.ladder if drawdown <= lvl and lvl not in state.filled]
    if not pending:
        return Decision("WAIT", f"Rungs already filled{tag}")
    if state.cash <= EPS:
        return Decision("WAIT", f"No cash left{tag}")

    cash, shares, cost, capped = state.cash, 0, 0.0, False
    done: list[tuple[float, float]] = []             # rungs completed on this bar
    part: list[tuple[float, float]] = []             # rungs only part-filled because of a monthly limit
    room = spend_cap
    for lvl, pct in pending:                         # shallowest rung first, each at its own fill price
        if cash <= EPS:
            break
        px = _fill_price(lvl, bar, state.ath, cfg)
        want = min(cash, max(0.0, state.cycle_base * pct - state.partial.get(lvl, 0.0)))
        n_want = math.floor(want / px)               # whole shares only
        n = math.floor(min(n_want, max(room, 0.0) / px))     # room is infinite when no limit applies
        if n < n_want:
            capped = True                            # a monthly limit cut this rung short
        if n < 1:
            continue                                 # rung stays open, retried on a later bar
        spend = n * px
        room -= spend
        shares += n
        cost += spend
        cash -= spend
        if want - spend < px:                        # less than one share of the rung left: rung complete
            state.partial.pop(lvl, None)
            done.append((lvl, pct))
        else:                                        # the rest waits (next month / next day)
            state.partial[lvl] = state.partial.get(lvl, 0.0) + spend
            part.append((lvl, pct))
    if shares == 0:
        if capped:
            return Decision("WAIT", f"Investment limit reached{tag}", capped=True)
        return Decision("WAIT", f"Budget below 1 share{tag}")

    state.shares += shares
    state.invested += cost
    state.cash = 0.0 if cash < EPS else cash
    state.filled.update(lvl for lvl, _ in done)

    levels = "+".join(f"{lvl:.0%}" for lvl, _ in done + part)
    total_pct = sum(pct for _, pct in done + part)
    note = " | part-filled, rest waits for the monthly limit" if part else ""
    return Decision("BUY", f"{levels} ({total_pct:.0%}){note}{tag}", shares, cost, capped)
