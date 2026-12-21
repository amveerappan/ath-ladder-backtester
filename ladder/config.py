"""All tunable strategy parameters in one place."""
from dataclasses import dataclass

EPS = 1e-6

# Selectable buy ladders: (drawdown from ATH, fraction of the base allocation bought at that rung).
# Rungs go from shallow to deep and every ladder sums to 100%.
DEFAULT_LADDER = "Default"
LADDER_PRESETS: dict[str, tuple[tuple[float, float], ...]] = {
    "Default": ((-0.10, 0.10), (-0.15, 0.05), (-0.20, 0.20), (-0.25, 0.10),
                (-0.30, 0.30), (-0.35, 0.15), (-0.40, 0.10)),
    "Gentle (spread evenly)": ((-0.10, 0.15), (-0.15, 0.15), (-0.20, 0.15), (-0.25, 0.15),
                               (-0.30, 0.15), (-0.35, 0.15), (-0.40, 0.10)),
    "Front-loaded (buy early)": ((-0.10, 0.30), (-0.15, 0.25), (-0.20, 0.20), (-0.25, 0.15), (-0.30, 0.10)),
    "Back-loaded (buy deep)": ((-0.10, 0.05), (-0.15, 0.05), (-0.20, 0.10), (-0.25, 0.15),
                               (-0.30, 0.20), (-0.35, 0.20), (-0.40, 0.25)),
    "Few big steps": ((-0.10, 0.20), (-0.20, 0.30), (-0.30, 0.30), (-0.40, 0.20)),
    "Shallow only (to -25%)": ((-0.10, 0.25), (-0.15, 0.25), (-0.20, 0.25), (-0.25, 0.25)),
    "Aggressive (deep dips)": ((-0.10, 0.05), (-0.20, 0.10), (-0.30, 0.25), (-0.40, 0.35), (-0.50, 0.25)),
}


def ladder_label(name: str) -> str:
    """e.g. 'Default  [-10%:10 -15%:5 ...]' for the drop-down."""
    return f"{name}  [" + " ".join(f"{lvl * 100:.0f}%:{pct * 100:.0f}" for lvl, pct in LADDER_PRESETS[name]) + "]"


@dataclass(frozen=True)
class Config:
    # (drawdown from ATH, fraction of cycle base allocation to buy at that rung)
    ladder: tuple[tuple[float, float], ...] = LADDER_PRESETS[DEFAULT_LADDER]
    # (drawdown from ATH, fraction of cycle base allocation to buy at that rung); see LADDER_PRESETS
    first_raise_gain: float = 1.0       # 1st base top-up when value >= (1 + this) x invested (100% gain)
    next_raise_gain: float = 2.0        # 2nd and later top-ups need this gain (200% gain => value >= 3x invested)
    max_allocation_multiple: float = 3.0  # base allocation can grow to at most 3x the original
    max_days_since_ath: int = 100       # stop buying if stalled this long below ATH
    stall_requires_position: bool = False # True: the stall pause only applies once something is bought
                                          # (first entry is always allowed); False: pause applies to all
    price_mode: str = "close"           # "close": ATH, drawdown and fills all use the closing price |
                                        # "intraday": ATH=High, rungs trigger when Low touches them
    fill_mode: str = "rung"             # (intraday mode only) fills: "rung" = at the rung price (or the open if it
                                        # gapped below it) | "low" = at the day's Low (optimistic)
    rebase_mode: str = "remaining"      # "remaining" | "original" (cycle base on new ATH)
    lookback_days: int = 0              # history before start used to seed the ATH; 0 = full history,
                                        # so the ATH is a true all-time high
    auto_adjust: bool = False           # False: do not dividend-adjust prices. Split/bonus actions are
                                        # separately normalized to the latest share basis in data.py.
    monthly_limit_multiple: float = 100.0  # default monthly investment limit = this x the base allocation
