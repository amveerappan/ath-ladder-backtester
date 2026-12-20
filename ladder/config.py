"""All tunable strategy parameters in one place."""
from dataclasses import dataclass

EPS = 1e-6


@dataclass(frozen=True)
class Config:
    # (drawdown from ATH, fraction of cycle base allocation to buy at that rung)
    ladder: tuple[tuple[float, float], ...] = (
        (-0.10, 0.10),
        (-0.15, 0.05),
        (-0.20, 0.20),
        (-0.25, 0.10),
        (-0.30, 0.30),
        (-0.35, 0.15),
        (-0.40, 0.10),
    )
    max_allocation_multiple: float = 3.0  # base allocation can grow to at most 3x the original
    max_days_since_ath: int = 100       # stop buying if stalled this long below ATH
    stall_requires_position: bool = True  # True: the stall pause only applies once something is bought
                                          # (first entry is always allowed); False: pause applies to all
    price_mode: str = "close"           # "close": ATH, drawdown and fills all use the closing price |
                                        # "intraday": ATH=High, rungs trigger when Low touches them
    fill_mode: str = "rung"             # (intraday mode only) fills: "rung" = at the rung price (or the open if it
                                        # gapped below it) | "low" = at the day's Low (optimistic)
    rebase_mode: str = "remaining"      # "remaining" | "original" (cycle base on new ATH)
    lookback_days: int = 0              # history before start used to seed the ATH; 0 = full history,
                                        # so the ATH is a true all-time high
    auto_adjust: bool = False           # False: split-adjusted prices as actually traded (no dividend
                                        # back-adjustment, so whole-share counts are realistic)
    monthly_limit_multiple: float = 100.0  # default monthly investment limit = this x the base allocation
