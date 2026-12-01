from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .columns import (
    COLUMNS,
    COLUMN_PIXEL_WIDTHS,
    LOG_COLUMNS,
    STATUS_VALUES,
    row_values,
    rows_from_values,
)
from .merge import applied_rows, new_today

log = logging.getLogger(__name__)

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)
BODY_FONT = Font(size=10)
LINK_FONT = Font(size=10, color="0563C1", underline="single")
THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP_COLUMNS = {"Matched Skills", "Why It Fits", "Notes", "Hiring Contact", "Outreach Draft"}


def read_existing(path: str | Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
        worksheet = workbook[workbook.sheetnames[0]]
        values = [list(row) for row in worksheet.iter_rows(values_only=True)]
        workbook.close()
        return rows_from_values(values)
    except Exception as error:  # corrupted file, locked file, etc.
        log.warning("Could not read existing xlsx %s: %s", path, error)
        return []


def write(
    path: str | Path,
    rows: list[dict],
    reports: list | None = None,
    timestamp: str | None = None,
    today: date | None = None,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    workbook.remove(workbook.active)

    _write_jobs_sheet(workbook, "All Jobs", rows)
    _write_jobs_sheet(workbook, "New Today", new_today(rows, today))
    _write_jobs_sheet(workbook, "Applied", applied_rows(rows))

    if reports is not None:
        log_sheet = workbook.create_sheet("Run Log")
        _write_log_sheet(log_sheet, reports, timestamp or "")

    workbook.save(path)
    return path


def _write_jobs_sheet(workbook: Workbook, title: str, rows: list[dict]) -> None:
    worksheet = workbook.create_sheet(title)
    worksheet.append(COLUMNS)

    for cell in worksheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER

    for row in rows:
        worksheet.append(row_values(row))

    last_row = max(1, worksheet.max_row)
    last_col = len(COLUMNS)

    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = f"A1:{get_column_letter(last_col)}{last_row}"
    worksheet.sheet_view.showGridLines = False

    for index, column in enumerate(COLUMNS, start=1):
        pixels = COLUMN_PIXEL_WIDTHS.get(column, 120)
        worksheet.column_dimensions[get_column_letter(index)].width = max(10, pixels / 7)

    # Bookkeeping columns (First Seen, Last Seen, Job ID, Dedupe Key) are
    # hidden: the sheet the user reads ends at Notes.
    for index in range(COLUMNS.index("First Seen") + 1, last_col + 1):
        worksheet.column_dimensions[get_column_letter(index)].hidden = True

    apply_column = COLUMNS.index("Apply Link") + 1
    manager_column = COLUMNS.index("Find Manager") + 1
    status_column = COLUMNS.index("Status") + 1

    for row_index in range(2, last_row + 1):
        for col_index in range(1, last_col + 1):
            cell = worksheet.cell(row=row_index, column=col_index)
            cell.font = BODY_FONT
            cell.border = BORDER
            cell.alignment = Alignment(
                vertical="top",
                wrap_text=COLUMNS[col_index - 1] in WRAP_COLUMNS,
            )

        for link_col in (apply_column, manager_column):
            url = worksheet.cell(row=row_index, column=link_col).value
            if url and str(url).startswith("http"):
                link_cell = worksheet.cell(row=row_index, column=link_col)
                link_cell.hyperlink = str(url)
                link_cell.font = LINK_FONT

        worksheet.cell(row=row_index, column=1).number_format = "0.0"

    if last_row >= 2:
        validation = DataValidation(
            type="list",
            formula1='"' + ",".join(STATUS_VALUES) + '"',
            allow_blank=True,
        )
        worksheet.add_data_validation(validation)
        status_letter = get_column_letter(status_column)
        validation.add(f"{status_letter}2:{status_letter}{last_row}")

        worksheet.conditional_formatting.add(
            f"A2:A{last_row}",
            ColorScaleRule(
                start_type="num",
                start_value=50,
                start_color="F8696B",
                mid_type="num",
                mid_value=70,
                mid_color="FFEB84",
                end_type="num",
                end_value=90,
                end_color="63BE7B",
            ),
        )


def _write_log_sheet(worksheet, reports: list, timestamp: str) -> None:
    worksheet.append(LOG_COLUMNS)
    for cell in worksheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for report in reports:
        worksheet.append(report.as_row(timestamp))

    worksheet.freeze_panes = "A2"
    widths = [180, 120, 90, 70, 520, 90]
    for index, width in enumerate(widths, start=1):
        worksheet.column_dimensions[get_column_letter(index)].width = width / 7
