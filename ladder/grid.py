"""Interactive tables: click-to-sort headers (with visible sort arrows), colourful headers, zebra rows.

Uses streamlit-aggrid (AG Grid). If it is not installed, falls back to a plain styled st.dataframe.
"""
import json

import pandas as pd
import streamlit as st

from .tables import style

try:
    from st_aggrid import AgGrid, GridOptionsBuilder, JsCode
except ImportError:                       # keep the app usable without the extra dependency
    AgGrid = None

HEADER_CSS = {
    ".ag-header": {"background": "linear-gradient(90deg, #2563eb, #7c3aed, #db2777) !important"},
    ".ag-header-cell, .ag-header-group-cell": {"background": "transparent !important"},
    ".ag-header-cell-text": {"color": "#ffffff !important", "font-weight": "700 !important",
                             "white-space": "normal !important", "word-break": "break-word !important"},
    ".ag-header-icon, .ag-sort-indicator-icon .ag-icon, .ag-sort-none-icon, "
    ".ag-sort-ascending-icon, .ag-sort-descending-icon":
        {"color": "#ffffff !important", "opacity": "1 !important"},
    ".ag-header-cell-sortable": {"cursor": "pointer"},
    # wrapped cells/headers: break long unbroken text (e.g. symbols) instead of cutting it off with "..."
    ".ag-cell-wrap-text": {"word-break": "break-word !important", "line-height": "1.4 !important",
                           "padding-top": "6px !important", "padding-bottom": "6px !important"},
}

# kind -> (decimals, signed, percent)
NUMBER_KINDS = {
    "inr0": (0, False, False), "inr1": (1, False, False), "inr2": (2, False, False),
    "pct1": (1, False, True), "spct1": (1, True, True), "spct2": (2, True, True),
}

ZEBRA = JsCode("""function(p) {
    if (p.node.rowIndex % 2 === 1) { return {background: 'rgba(59, 130, 246, 0.10)'}; }
    return null;
}""") if AgGrid else None

SIGN_COLOR = JsCode("""function(p) {
    if (p.value > 0) { return {color: '#16a34a', fontWeight: '600'}; }
    if (p.value < 0) { return {color: '#dc2626', fontWeight: '600'}; }
    return null;
}""") if AgGrid else None

DATE_FORMAT = JsCode("""function(p) {
    if (!p.value) { return ''; }
    var s = String(p.value).substring(0, 10).split('-');
    return s[2] + '-' + s[1] + '-' + s[0];
}""") if AgGrid else None


DMY_COMPARE = JsCode("""function(a, b) {
    function key(s) { var p = String(s).split('-'); return p.length === 3 ? p[2] + p[1] + p[0] : String(s); }
    var x = key(a), y = key(b);
    return x < y ? -1 : (x > y ? 1 : 0);
}""") if AgGrid else None


def _number_formatter(decimals: int, signed: bool, percent: bool):
    return JsCode(f"""function(p) {{
        if (p.value === null || p.value === undefined || isNaN(p.value)) {{ return '–'; }}
        var t = new Intl.NumberFormat('en-IN', {{minimumFractionDigits: {decimals},
                                                 maximumFractionDigits: {decimals}}}).format(p.value);
        return ({'p.value > 0 ? "+" : ""' if signed else '""'}) + t + {'"%"' if percent else '""'};
    }}""")


def show_table(df: pd.DataFrame, formats: dict[str, str], colored=(), key: str = "grid",
               sort_col: str | None = None, ascending: bool = True) -> None:
    """Render `df` as an interactive grid (or a styled dataframe if AG Grid is unavailable)."""
    if sort_col:
        df = df.sort_values(sort_col, ascending=ascending, kind="mergesort", na_position="last")
    if AgGrid is None:
        st.dataframe(style(df, formats, colored), width="stretch", hide_index=True)
        return

    df = df.reset_index(drop=True).copy()
    if "Date" in df.columns:
        df["Date"] = df["Date"].astype(str)          # ISO strings sort correctly; shown as DD-MM-YYYY
    # other date columns (e.g. Start / End): turn into plain DD-MM-YYYY text up front, sorted by a date comparator
    text_dates = [c for c in df.columns if c != "Date" and formats.get(c) == "date"]
    for c in text_dates:
        df[c] = [d.strftime("%d-%m-%Y") for d in pd.to_datetime(df[c])]

    gb = GridOptionsBuilder.from_dataframe(df)
    # unSortIcon: show a faint up/down arrow on every header so sortable columns are obvious
    gb.configure_default_column(filter=False, sortable=True, resizable=True, unSortIcon=True,
                                suppressMenu=True, suppressHeaderMenuButton=True, minWidth=60,
                                wrapText=True, autoHeight=True, wrapHeaderText=True, autoHeaderHeight=True)
    for col in df.columns:
        kind = formats.get(col)
        if kind in NUMBER_KINDS:
            gb.configure_column(col, type=["numericColumn"],
                                valueFormatter=_number_formatter(*NUMBER_KINDS[kind]))
        elif kind == "date" and col in text_dates:
            gb.configure_column(col, comparator=DMY_COMPARE)
        elif kind == "date":
            gb.configure_column(col, valueFormatter=DATE_FORMAT)
        if col in colored:
            gb.configure_column(col, cellStyle=SIGN_COLOR)
    if "Reason" in df.columns:
        gb.configure_column("Reason", width=320, wrapText=True, autoHeight=True,
                            cellStyle=JsCode("function(p){ return {whiteSpace: 'normal', lineHeight: '1.4', "
                                             "paddingTop: '6px', paddingBottom: '6px'}; }"))   # wrap long text
    if sort_col:
        gb.configure_column(sort_col, sort="asc" if ascending else "desc")
    gb.configure_column(df.columns[0], cellStyle=JsCode(
        "function(p){ return {fontWeight: '600'}; }") if df.columns[0] not in colored else SIGN_COLOR)
    if len(df.columns) > 5:                  # keep the first column visible while scrolling sideways (mobile)
        gb.configure_column(df.columns[0], pinned="left")
    # size every column to its widest content (header included); "Reason" is long wrapped text, so it keeps a fixed width
    fit_cols = [c for c in df.columns if c != "Reason"]
    auto_size = JsCode(f"""function(params) {{
        var api = params.columnApi || params.api;
        api.autoSizeColumns({json.dumps(fit_cols)}, false);
    }}""")
    gb.configure_grid_options(getRowStyle=ZEBRA, animateRows=True, rowHeight=38, headerHeight=44,
                              onFirstDataRendered=auto_size)

    AgGrid(
        df,
        gridOptions=gb.build(),
        height=min(640, 100 + 38 * len(df)),
        allow_unsafe_jscode=True,
        theme="streamlit",
        custom_css=HEADER_CSS,
        update_on=[],                        # sorting/filtering stays in the browser, no app rerun
        fit_columns_on_grid_load=False,
        show_download_button=False,
        key=key,
    )
