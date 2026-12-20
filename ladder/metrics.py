"""Return metrics."""
from datetime import datetime

MIN_SPAN_DAYS = 30        # shorter windows annualise into meaningless numbers


def xirr(flows: list[tuple[datetime, float]]) -> float | None:
    """Annualised return in % for dated cash flows (buys negative, final value positive).

    Returns None when undefined (no buys, no value, or a span under MIN_SPAN_DAYS).
    """
    flows = sorted(flows)
    if len(flows) < 2 or not any(a < 0 for _, a in flows) or not any(a > 0 for _, a in flows):
        return None
    t0 = flows[0][0]
    pts = [((d - t0).days / 365.0, a) for d, a in flows]
    if pts[-1][0] * 365.0 < MIN_SPAN_DAYS:
        return None

    def npv(rate: float) -> float:
        return sum(a * (1.0 + rate) ** -t for t, a in pts)

    lo, hi = -0.9999, 1e6
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):                      # bisection
        mid = (lo + hi) / 2.0
        f_mid = npv(mid)
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2.0 * 100.0
