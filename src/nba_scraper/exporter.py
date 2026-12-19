"""Format stored game logs for human-friendly CSV / Excel export."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

# DB column -> display label, in display order.
DISPLAY_COLUMNS = [
    ("season_year", "Season"),
    ("season_type", "Type"),
    ("player_name", "Player"),
    ("game_date", "Date"),
    ("matchup", "Matchup"),
    ("wl", "Result"),
    ("min", "MIN"),
    ("fgm", "FGM"),
    ("fga", "FGA"),
    ("fg_pct", "FG%"),
    ("fg3m", "3PM"),
    ("fg3a", "3PA"),
    ("fg3_pct", "3P%"),
    ("ftm", "FTM"),
    ("fta", "FTA"),
    ("ft_pct", "FT%"),
    ("oreb", "OREB"),
    ("dreb", "DREB"),
    ("reb", "REB"),
    ("ast", "AST"),
    ("tov", "TOV"),
    ("stl", "STL"),
    ("blk", "BLK"),
    ("pf", "PF"),
    ("pts", "PTS"),
    ("plus_minus", "+/-"),
]

PCT_COLUMNS = {"fg_pct", "fg3_pct", "ft_pct"}


def _minutes_to_clock(minutes: float) -> str:
    total_seconds = int(round(minutes * 60))
    return f"{total_seconds // 60}:{total_seconds % 60:02d}"


def format_logs(df: pd.DataFrame) -> pd.DataFrame:
    """Convert raw DB rows into a display-ready DataFrame."""
    if df.empty:
        return df

    out = pd.DataFrame(index=df.index)
    for col, label in DISPLAY_COLUMNS:
        if col not in df.columns:
            continue
        series = df[col]
        if col == "min":
            series = series.map(
                lambda m: _minutes_to_clock(m) if pd.notna(m) else ""
            )
        elif col in PCT_COLUMNS:
            series = (series * 100).round(1)
        elif col == "player_name":
            team = df.get("team_abbreviation", pd.Series([""] * len(df)))
            series = series + " (" + team.fillna("") + ")"
        elif col == "plus_minus":
            series = series.astype("Int64")
        out[label] = series
    return out


def export_logs(df: pd.DataFrame, output: str | Path) -> Path:
    """Write formatted logs to .csv or .xlsx (chosen by file extension)."""
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    formatted = format_logs(df)

    if path.suffix.lower() == ".xlsx":
        _write_xlsx(formatted, path)
    else:
        formatted.to_csv(path, index=False)
    return path


def _write_xlsx(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_excel(path, index=False, sheet_name="Box Scores")

    from openpyxl import load_workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = load_workbook(path)
    ws = wb["Box Scores"]

    # Header styling + freeze
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ws.freeze_panes = "A2"

    # Column widths from content
    for i, column_cells in enumerate(ws.columns, start=1):
        width = max(
            (len(str(c.value)) if c.value is not None else 0) for c in column_cells
        )
        ws.column_dimensions[get_column_letter(i)].width = min(width + 2, 30)

    # Percent columns already scaled x100 — suffix a literal % sign.
    pct_headers = {label for col, label in DISPLAY_COLUMNS if col in PCT_COLUMNS}
    for i, header in enumerate(
        [c.value for c in ws[1]], start=1
    ):
        if header in pct_headers:
            for row in range(2, ws.max_row + 1):
                cell = ws.cell(row=row, column=i)
                if isinstance(cell.value, (int, float)):
                    cell.number_format = '0.0"%"'

    wb.save(path)
