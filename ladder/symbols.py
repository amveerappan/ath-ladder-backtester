"""Convert user tickers (NSE:APOLLO, BOM:540879, AAPL ...) into Yahoo Finance symbols."""
from pathlib import Path

SYMBOLS_VERSION = 2   # app.py uses this to spot an old copy of this file


def yahoo_candidates(symbol: str) -> list[str]:
    """Ordered list of Yahoo symbols to try for a user-entered ticker."""
    sym = symbol.strip().upper()
    exch, _, code = sym.rpartition(":") if ":" in sym else ("", "", sym)
    code = code.strip()

    if code.endswith((".NS", ".BO")):
        return [code]

    if exch == "NSE":
        if code.isdigit():
            return [f"{code}.BO"]
        out = [f"{code}.NS", f"{code}.BO"]
        if "-" in code:  # series suffix such as KLBRENG-B: try the bare code last
            out.append(f"{code.split('-')[0]}.NS")
        return out

    if exch in ("BOM", "BSE"):
        # BOM is the user's label for the BSE exchange. Yahoo uses .BO
        # for both numeric BSE scrip codes and company-symbol tickers.
        return [f"{code}.BO"]

    return [code]  # global ticker (AAPL, MSFT, ...)


def load_symbols(path: Path) -> list[str]:
    """One ticker per line; blank lines and '#' comments ignored; duplicates removed."""
    if not path.exists():
        raise FileNotFoundError(f"'{path}' not found.")
    lines = (ln.strip().upper() for ln in path.read_text(encoding="utf-8").splitlines())
    return list(dict.fromkeys(ln for ln in lines if ln and not ln.startswith("#")))
