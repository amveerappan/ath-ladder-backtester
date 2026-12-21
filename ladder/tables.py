"""Table building, sorting and styling (pandas only, no Streamlit)."""
import io

import pandas as pd

from .backtest import Summary
from .config import EPS

GREEN, RED = "#16a34a", "#dc2626"
STRIPE = "background-color: rgba(59, 130, 246, 0.10)"      # translucent: works in light & dark themes

TRADE_COLS = [
    "Date", "Close", "ATH", "ATHDiff", "DaysSinceATH", "UnitsBought", "NewInvestment", "BaseAllocation",
    "InvestedAmount", "RemainAmount", "CurrentValue", "UnrealizedP&L", "P&L%", "Reason",
]


def inr(x: float, decimals: int = 2) -> str:
    """Format a number with Indian digit grouping, e.g. 12,34,567.89."""
    whole, _, frac = f"{abs(x):.{decimals}f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if x < 0 else "") + whole + (f".{frac}" if frac else "")


# ---------------------------------------------------------------- frames
def summary_frame(ranked: list[Summary]) -> pd.DataFrame:
    total = sum(x.value for x in ranked)
    return pd.DataFrame([
        {
            "Stock": x.symbol, "CMP/Close": x.last_close, "ATH": x.ath,
            "ATH Diff": (x.last_close / x.ath - 1.0) * 100.0 if x.ath > EPS else 0.0,
            "Days since ATH": x.days_since_ath, "Trades": x.trades,
            "Units": x.shares, "Invested": x.invested, "Value": x.value,
            "% of Value": x.value / total * 100.0 if total > EPS else 0.0,
            "P&L": x.pnl, "P&L %": x.pnl_pct,
            "XIRR": x.xirr if x.xirr is not None else float("nan"),
        }
        for x in ranked
    ])


CONCENTRATION = [("value", "Value"), ("invested", "Invested"), ("pnl", "Profit")]


def rank_buckets(summaries: list[Summary], attr: str, label: str, size: int = 10) -> pd.DataFrame:
    """Rank stocks by `attr` (highest first) and show each block of `size` stocks' share of the total."""
    ordered = sorted(summaries, key=lambda x: getattr(x, attr), reverse=True)
    total = sum(getattr(x, attr) for x in ordered)
    out = []
    for i in range(0, len(ordered), size):
        chunk = ordered[i:i + size]
        v = sum(getattr(x, attr) for x in chunk)
        out.append({"Stocks": f"{i + 1}-{i + len(chunk)}", label: v,
                    f"% of {label}": v / abs(total) * 100.0 if abs(total) > EPS else 0.0})
    return pd.DataFrame(out)


def trades_frame(rows: list[dict], everything: bool, with_stock: bool) -> pd.DataFrame:
    data = rows if everything else [r for r in rows if r["Action"] == "BUY"]
    df = pd.DataFrame(data, columns=(["Stock"] if with_stock else []) + TRADE_COLS)
    return df.rename(columns={"Close": "CMP/Close"})      # last row = live CMP during market hours


def sort_df(df: pd.DataFrame, column: str, ascending: bool) -> pd.DataFrame:
    """Stable sort, so ties keep their original (e.g. stock-then-date) order."""
    return df.sort_values(column, ascending=ascending, kind="mergesort", na_position="last")


# ---------------------------------------------------------------- styling
FORMATS = {
    "inr0": lambda v: inr(v, 0),
    "inr1": lambda v: inr(v, 1),
    "inr2": lambda v: inr(v, 2),
    "pct1": lambda v: f"{v:.1f}%",
    "spct1": lambda v: f"{v:+.1f}%",
    "spct2": lambda v: f"{v:+.2f}%",
    "date": lambda v: v.strftime("%d-%m-%Y"),
}

SUMMARY_FORMATS = {"CMP/Close": "inr1", "ATH": "inr1", "ATH Diff": "spct1", "Days since ATH": "inr0", "Trades": "inr0", "Units": "inr0", "Invested": "inr1",
                   "Value": "inr0", "% of Value": "pct1", "P&L": "inr0", "P&L %": "spct1", "XIRR": "spct1"}
SUMMARY_COLORED = ["P&L", "P&L %", "XIRR"]

TRADE_FORMATS = {"Date": "date", "CMP/Close": "inr2", "ATH": "inr2", "ATHDiff": "spct2", "DaysSinceATH": "inr0", "UnitsBought": "inr0", "NewInvestment": "inr2",
                 "BaseAllocation": "inr2", "InvestedAmount": "inr2", "RemainAmount": "inr2",
                 "CurrentValue": "inr2", "UnrealizedP&L": "inr2", "P&L%": "spct2"}
TRADE_COLORED = ["UnrealizedP&L", "P&L%"]



def _safe(fn):
    return lambda v: "–" if pd.isna(v) else fn(v)


def _sign_color(v) -> str:
    if pd.isna(v) or v == 0:
        return ""
    return f"color: {GREEN if v > 0 else RED}; font-weight: 600"


def style(df: pd.DataFrame, formats: dict[str, str], colored: list[str] | tuple = ()):
    """Indian-format numbers, zebra-striped rows, green/red P&L, bold first column."""
    sty = df.reset_index(drop=True).style
    sty = sty.format({c: _safe(FORMATS[k]) for c, k in formats.items() if c in df.columns})
    sty = sty.apply(lambda row: [STRIPE if row.name % 2 else ""] * len(row), axis=1)
    colored = [c for c in colored if c in df.columns]
    if colored:
        apply_cells = getattr(sty, "map", None) or sty.applymap      # pandas >=2.1 / older
        sty = apply_cells(_sign_color, subset=colored)
    return sty.set_properties(subset=[df.columns[0]], **{"font-weight": "600"})


# ---------------------------------------------------------------- excel export
def to_excel_bytes(sheets: dict[str, pd.DataFrame]) -> bytes:
    """One .xlsx with a sheet per frame: styled header, frozen top row, widths fitted to the content."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for name, df in sheets.items():
            name = name[:31]                                   # Excel's sheet-name limit
            df.to_excel(xw, sheet_name=name, index=False)
            ws = xw.sheets[name]
            ws.freeze_panes = "A2"
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="2563EB")
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for i, col in enumerate(df.columns, 1):
                letter = get_column_letter(i)
                series = df[col]
                if pd.api.types.is_datetime64_any_dtype(series) or (len(series) and hasattr(series.iloc[0], "year")):
                    fmt = "DD-MM-YYYY"
                elif pd.api.types.is_float_dtype(series):
                    fmt = "#,##0.00"
                elif pd.api.types.is_integer_dtype(series):
                    fmt = "#,##0"
                else:
                    fmt = None
                if fmt:
                    for cell in ws[letter][1:]:
                        cell.number_format = fmt
                shown = series.map(lambda v: "" if pd.isna(v) else (f"{v:,.2f}" if isinstance(v, float) else str(v)))
                width = max([len(str(col))] + [len(s) for s in shown.head(500)]) + 3
                ws.column_dimensions[letter].width = min(max(width, 10), 60 if col == "Reason" else 30)
    return buf.getvalue()
