"""Saved Drawdown / Run-up test runs (last 10), kept in a JSON file next to the app."""
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

HISTORY_FILE = Path(__file__).resolve().parent.parent / "scan_history.json"
MAX_ENTRIES = 10
TABLE_KEYS = ("top_down", "top_up", "top")      # "top" = single-mode tests saved by older versions


def load_history() -> list[dict]:
    """Newest first. Each entry: id, ts, mode, label, config (ordered label -> text), tried, traded, top (DataFrame)."""
    try:
        raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for e in raw if isinstance(raw, list) else []:
        try:
            tables = {}
            for key in TABLE_KEYS:
                if key in e:
                    t = pd.DataFrame(e[key])
                    for c in ("Start", "End"):
                        if c in t.columns:
                            t[c] = pd.to_datetime(t[c]).dt.date
                    tables[key] = t
            out.append({**e, **tables})
        except Exception:
            continue
    return out[:MAX_ENTRIES]


def _write(entries: list[dict]) -> None:
    ser = []
    for e in entries:
        item = dict(e)
        for key in TABLE_KEYS:
            if key in item:
                t = item[key].copy()
                for c in ("Start", "End"):
                    if c in t.columns:
                        t[c] = [d.isoformat() for d in t[c]]
                item[key] = json.loads(t.to_json(orient="records"))
        ser.append(item)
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
