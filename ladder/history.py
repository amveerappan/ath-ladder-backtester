"""Saved Drawdown / Run-up test runs (last 10), kept in a JSON file next to the app."""
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

HISTORY_FILE = Path(__file__).resolve().parent.parent / "scan_history.json"
MAX_ENTRIES = 10


def load_history() -> list[dict]:
    """Newest first. Each entry: id, ts, mode, label, config (ordered label -> text), tried, traded, top (DataFrame)."""
    try:
        raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for e in raw if isinstance(raw, list) else []:
        try:
            top = pd.DataFrame(e["top"])
            for c in ("Start", "End"):
                if c in top.columns:
                    top[c] = pd.to_datetime(top[c]).dt.date
            out.append({**e, "top": top})
        except Exception:
            continue
    return out[:MAX_ENTRIES]


def _write(entries: list[dict]) -> None:
    ser = []
    for e in entries:
        top = e["top"].copy()
        for c in ("Start", "End"):
            if c in top.columns:
                top[c] = [d.isoformat() for d in top[c]]
        ser.append({**e, "top": json.loads(top.to_json(orient="records"))})
    HISTORY_FILE.write_text(json.dumps(ser, indent=1), encoding="utf-8")


def add_entry(entry: dict) -> None:
    """Prepend a run and keep only the latest MAX_ENTRIES. Never raises (history is best-effort)."""
    entry = {**entry, "id": datetime.now().strftime("%Y%m%d%H%M%S%f")}
    try:
        _write(([entry] + load_history())[:MAX_ENTRIES])
    except Exception:
        pass


def clear_history() -> None:
    try:
        HISTORY_FILE.unlink(missing_ok=True)
    except Exception:
        pass
