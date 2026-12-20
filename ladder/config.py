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
    price_mode: str = "intraday"        # "intraday": ATH=High, buys at Low | "close"
    rebase_mode: str = "remaining"      # "remaining" | "original" (cycle base on new ATH)
    lookback_days: int = 365            # history before start date used to seed the ATH
    auto_adjust: bool = True            # use split/dividend adjusted prices
