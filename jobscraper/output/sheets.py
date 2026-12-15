from __future__ import annotations

import json
import logging
import re

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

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

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def _settings(cfg) -> dict:
    return cfg.section("google_sheets")


def _spreadsheet_id(cfg) -> str:
    raw = str(_settings(cfg).get("spreadsheet_id") or "").strip()
    if not raw:
        raise ValueError("google_sheets.spreadsheet_id is empty in config.yaml")

    # Accept a pasted Sheet URL as well as a bare ID.
    match = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", raw)
    if match:
        return match.group(1)
    return raw.split("#")[0].split("?")[0].strip()


def _service(cfg):
    credentials_path = cfg.resolve(
        _settings(cfg).get("credentials_file", "credentials/service_account.json")
    )
    if not credentials_path.exists():
        raise FileNotFoundError(f"Google credentials not found: {credentials_path}")

    credentials = service_account.Credentials.from_service_account_file(
        str(credentials_path), scopes=SCOPES
    )
    return build("sheets", "v4", credentials=credentials, cache_discovery=False)


def _api(cfg):
    return _service(cfg), _spreadsheet_id(cfg)


# How far along an application is. When the same job shows a different
# status on two tabs, the more advanced one wins, so editing Status on
# "New Today" is not undone by the older copy in "All Jobs".
STATUS_PROGRESS = {
    "": 0,
    "New": 0,
    "Skipped": 1,
    "Prepared": 1,
    "Applied": 2,
    "Interviewing": 3,
    "Rejected": 4,
    "Offer": 5,
}


# What the assistant last wrote for each job. Comparing the tabs against
# this makes a deliberate Status edit detectable: the assistant writes the
# same status to every tab, so the tab that differs from the last write is
# the one a human changed. Without it, a job set back to New would be
# outvoted by the older copy on another tab and never re-enter the queue.
STATE_FILE = "apply/status_state.json"


def _state_path(cfg):
    try:
        return cfg.resolve(STATE_FILE)
    except Exception:
        return None


def _load_state(cfg) -> dict[str, str]:
    path = _state_path(cfg)
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): str(value) for key, value in data.items()}


def _save_state(cfg, updates: list[dict]) -> None:
    path = _state_path(cfg)
    if path is None:
        return
    try:
        state = _load_state(cfg)
        for update in updates:
            key = _row_key(update)
            status = str(update.get("Status") or "").strip()
            if key and status:
                state[key] = status
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except Exception as error:
        log.debug("Could not save the apply status state: %s", error)


def _table_range(title: str) -> str:
    return f"'{title}'!A1:{_column_letter(len(COLUMNS) - 1)}"


def _read_tab(service, spreadsheet_id: str, title: str) -> list[dict]:
    try:
        response = (
            service.spreadsheets()
            .values()
            .get(
                spreadsheetId=spreadsheet_id,
                range=_table_range(title),
                # Return raw stored values rather than Google's evaluated,
                # formatted representation.  FORMATTED_VALUE (the default)
                # forces Sheets' calculation engine to run on every cell
                # before responding, which causes multi-minute hangs on
                # sheets that have accumulated many conditional-format rules
                # over successive runs.  FORMULA is fast in all cases and
                # gives us exactly what we need: the stored text/number/URL.
                valueRenderOption="FORMULA",
            )
            .execute()
        )
    except HttpError as error:
        if error.resp.status in (400, 404):
            return []
        log.warning("Google Sheets read of '%s' failed: %s", title, error)
        return None
    except Exception as error:
        log.warning("Google Sheets read of '%s' failed: %s", title, error)
        return None

    return rows_from_values(response.get("values", []))


def _row_key(row: dict) -> str:
    uid = str(row.get("Job ID") or "").strip()
    if uid:
        return uid
    dedupe = str(row.get("Dedupe Key") or "").strip()
    if dedupe:
        return dedupe
    company = str(row.get("Company") or "").strip().lower()
    title = str(row.get("Job Title") or "").strip().lower()
    return f"{company}|{title}" if company or title else ""


def _reconcile_row(base: dict, others: list[dict], known: str = "") -> None:
    """Pick the Status a human most likely set, and keep the Notes.

    `known` is what the assistant last wrote for this job. When the tabs
    disagree, the value that differs from it is the edit. With no
    recorded history, a reset to New beats Skipped/Prepared (that is how
    a job is put back in the queue by hand), otherwise the most advanced
    status wins so an application is never undone by a stale tab.
    """
    statuses = {str(row.get("Status") or "").strip() for row in [base, *others]}
    statuses.discard("")

    if len(statuses) > 1:
        chosen = ""
        if known:
            changed = {status for status in statuses if status != known}
            if len(changed) == 1:
                chosen = changed.pop()
        if not chosen:
            if "New" in statuses and statuses <= {"New", "Skipped", "Prepared"}:
                chosen = "New"
            else:
                chosen = max(statuses, key=lambda status: STATUS_PROGRESS.get(status, 0))
        base["Status"] = chosen
    elif statuses:
        base["Status"] = next(iter(statuses))

    for field in ("Notes", "Hiring Contact", "Find Manager", "Outreach Draft"):
        if not str(base.get(field) or "").strip():
            for row in others:
                value = str(row.get(field) or "").strip()
                if value:
                    base[field] = value
                    break


def _table_titles(settings: dict) -> list[str]:
    return [
        settings.get("worksheet_all", "All Jobs"),
        settings.get("worksheet_new", "New Today"),
        settings.get("worksheet_applied", "Applied"),
    ]


def _merged_rows(service, spreadsheet_id: str, settings: dict, known: dict[str, str] | None = None) -> list[dict]:
    """Read every table tab and reconcile the user's Status/Notes edits."""
    known = known or {}
    all_title = settings.get("worksheet_all", "All Jobs")
    gathered: dict[str, list[dict]] = {}
    for title in _table_titles(settings):
        tab_rows = _read_tab(service, spreadsheet_id, title)
        if tab_rows is None:
            if title == all_title:
                # Never return a partial tracker when the primary tab failed to read.
                return []
            continue
        for row in tab_rows:
            key = _row_key(row)
            if not key:
                continue
            gathered.setdefault(key, []).append(row)

    merged: list[dict] = []
    for key, rows in gathered.items():
        base = dict(rows[0])
        _reconcile_row(base, rows[1:], known.get(key, ""))
        merged.append(base)
    return merged


def read_existing(cfg) -> list[dict]:
    """Read every table tab and merge in the user's Status/Notes edits.

    The tabs are three views of one tracker. Before a run reads them back,
    the copies are reconciled so a status set in "New Today" or "Applied"
    survives the rewrite of "All Jobs", and vice versa. The apply queue is
    rebuilt from this read every time, so a row you set back to New is
    picked up on the next run.
    """
    settings = _settings(cfg)
    try:
        service, spreadsheet_id = _api(cfg)
    except Exception as error:
        log.warning("Google Sheets read skipped: %s", error)
        return []

    return _merged_rows(service, spreadsheet_id, settings, _load_state(cfg))


def _column_letter(index: int) -> str:
    letters = ""
    position = index + 1
    while position:
        position, remainder = divmod(position - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def update_status(cfg, updates: list[dict]) -> int:
    """Write Status back for the given jobs on every tab.

    The apply assistant marks jobs Prepared/Skipped without a full scrape,
    so it cannot go through `write`. This patches the individual cells and
    then rebuilds the two view tabs from the reconciled tracker.
    """
    settings = _settings(cfg)
    service, spreadsheet_id = _api(cfg)

    by_key: dict[str, dict] = {}
    for update in updates:
        key = _row_key(update)
        if key:
            by_key[key] = update
    if not by_key:
        return 0

    status_column = _column_letter(COLUMNS.index("Status"))
    notes_column = _column_letter(COLUMNS.index("Notes"))
    contact_column = _column_letter(COLUMNS.index("Hiring Contact"))
    draft_column = _column_letter(COLUMNS.index("Outreach Draft"))
    touched = 0

    for title in _table_titles(settings):
        try:
            response = (
                service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=spreadsheet_id,
                    range=_table_range(title),
                    valueRenderOption="FORMULA",
                )
                .execute()
            )
        except HttpError as error:
            if error.resp.status in (400, 404):
                continue
            raise

        data = []
        for offset, row in enumerate(rows_from_values(response.get("values", []))):
            update = by_key.get(_row_key(row))
            if not update:
                continue
            sheet_row = offset + 2
            status = str(update.get("Status") or "").strip()
            if status and str(row.get("Status") or "").strip() != status:
                data.append(
                    {
                        "range": f"'{title}'!{status_column}{sheet_row}",
                        "values": [[status]],
                    }
                )
            notes = str(update.get("Notes") or "").strip()
            if notes and not str(row.get("Notes") or "").strip():
                data.append(
                    {
                        "range": f"'{title}'!{notes_column}{sheet_row}",
                        "values": [[notes]],
                    }
                )
            contact = str(update.get("Hiring Contact") or "").strip()
            if contact and str(row.get("Hiring Contact") or "").strip() != contact:
                data.append(
                    {
                        "range": f"'{title}'!{contact_column}{sheet_row}",
                        "values": [[contact]],
                    }
                )
            draft = str(update.get("Outreach Draft") or "").strip()
            if draft and str(row.get("Outreach Draft") or "").strip() != draft:
                data.append(
                    {
                        "range": f"'{title}'!{draft_column}{sheet_row}",
                        "values": [[draft]],
                    }
                )

        if data:
            service.spreadsheets().values().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"valueInputOption": "USER_ENTERED", "data": data},
            ).execute()
            touched += 1

    if touched:
        _refresh_views(cfg, service, spreadsheet_id, settings)
        _save_state(cfg, updates)
    return touched


def _refresh_views(cfg, service, spreadsheet_id: str, settings: dict) -> None:
    """Re-derive New Today and Applied from the reconciled tracker."""
    try:
        rows = _merged_rows(service, spreadsheet_id, settings, _load_state(cfg))
        _write_table(
            service,
            spreadsheet_id,
            settings.get("worksheet_new", "New Today"),
            COLUMNS,
            new_today(rows),
        )
        _write_table(
            service,
            spreadsheet_id,
            settings.get("worksheet_applied", "Applied"),
            COLUMNS,
            applied_rows(rows),
        )
    except Exception as error:
        log.warning("Could not refresh the New Today / Applied tabs: %s", error)

    _refresh_status_dropdown(service, spreadsheet_id, settings)


def _refresh_status_dropdown(service, spreadsheet_id: str, settings: dict) -> None:
    """Keep the Status dropdown in step with STATUS_VALUES.

    The apply assistant adds "Prepared" to the tracker before the next
    scrape, so the dropdown has to learn that value now rather than on the
    next full run.
    """
    try:
        titles = _table_titles(settings)
        sheet_ids = _ensure_tabs(service, spreadsheet_id, titles)
        status_index = COLUMNS.index("Status")
        requests = []
        for title in titles:
            sheet_id = sheet_ids.get(title)
            if sheet_id is None:
                continue
            requests.append(
                {
                    "setDataValidation": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": 1000,
                            "startColumnIndex": status_index,
                            "endColumnIndex": status_index + 1,
                        },
                        "rule": {
                            "condition": {
                                "type": "ONE_OF_LIST",
                                "values": [{"userEnteredValue": value} for value in STATUS_VALUES],
                            },
                            "showCustomUi": True,
                            "strict": False,
                        },
                    }
                }
            )
        if requests:
            service.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id, body={"requests": requests}
            ).execute()
    except Exception as error:
        log.warning("Could not refresh the Status dropdown: %s", error)


def write(cfg, rows: list[dict], reports: list, timestamp: str) -> None:
    service, spreadsheet_id = _api(cfg)
    settings = _settings(cfg)

    all_title = settings.get("worksheet_all", "All Jobs")
    new_title = settings.get("worksheet_new", "New Today")
    applied_title = settings.get("worksheet_applied", "Applied")
    log_title = settings.get("worksheet_log", "Run Log")

    sheet_ids = _ensure_tabs(service, spreadsheet_id, [all_title, new_title, applied_title, log_title])

    tables = [
        (all_title, rows),
        (new_title, new_today(rows)),
        (applied_title, applied_rows(rows)),
    ]

    for title, table_rows in tables:
        _write_table(service, spreadsheet_id, title, COLUMNS, table_rows)

    _write_log(service, spreadsheet_id, log_title, reports, timestamp)

    for title, table_rows in tables:
        _format_table(
            service,
            spreadsheet_id,
            sheet_ids.get(title),
            row_count=len(table_rows) + 1,
        )


def _ensure_tabs(service, spreadsheet_id: str, titles: list[str]) -> dict[str, int]:
    metadata = (
        service.spreadsheets()
        .get(spreadsheetId=spreadsheet_id, fields="sheets.properties(sheetId,title)")
        .execute()
    )
    existing = {
        sheet["properties"]["title"]: sheet["properties"]["sheetId"]
        for sheet in metadata.get("sheets", [])
    }

    missing = [title for title in titles if title not in existing]
    if missing:
        requests = [{"addSheet": {"properties": {"title": title}}} for title in missing]
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id, body={"requests": requests}
        ).execute()
        metadata = (
            service.spreadsheets()
            .get(spreadsheetId=spreadsheet_id, fields="sheets.properties(sheetId,title)")
            .execute()
        )
        existing = {
            sheet["properties"]["title"]: sheet["properties"]["sheetId"]
            for sheet in metadata.get("sheets", [])
        }

    return existing


def _write_table(service, spreadsheet_id: str, title: str, columns: list[str], rows: list[dict]) -> None:
    data = [columns] + [row_values(row, columns) for row in rows]
    service.spreadsheets().values().clear(
        spreadsheetId=spreadsheet_id, range=f"'{title}'", body={}
    ).execute()
    service.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id,
        range=f"'{title}'!A1",
        valueInputOption="USER_ENTERED",
        body={"values": data},
    ).execute()


def _write_log(service, spreadsheet_id: str, title: str, reports: list, timestamp: str) -> None:
    try:
        response = (
            service.spreadsheets()
            .values()
            .get(spreadsheetId=spreadsheet_id, range=f"'{title}'!A1:F")
            .execute()
        )
        existing = response.get("values", [])
    except Exception:
        existing = []

    rows = existing[1:] if existing else []
    for report in reports:
        rows.append(report.as_row(timestamp))
    rows = rows[-500:]

    data = [LOG_COLUMNS] + rows
    service.spreadsheets().values().clear(
        spreadsheetId=spreadsheet_id, range=f"'{title}'", body={}
    ).execute()
    service.spreadsheets().values().update(
        spreadsheetId=spreadsheet_id,
        range=f"'{title}'!A1",
        valueInputOption="RAW",
        body={"values": data},
    ).execute()


def _rgb(red: float, green: float, blue: float) -> dict:
    return {"red": red, "green": green, "blue": blue}


def _format_table(service, spreadsheet_id: str, sheet_id: int | None, row_count: int) -> None:
    if sheet_id is None:
        return

    status_index = COLUMNS.index("Status")
    end_row = max(2, row_count)

    # Remove every existing conditional-format rule on this sheet before
    # adding the single gradient rule below.  Without this, each run of
    # the bot appends another rule (at index 0) so the sheet accumulates
    # N rules after N runs.  Sheets' evaluation engine must recompute all
    # N rules on every cell read, which causes multi-minute API timeouts.
    try:
        meta = (
            service.spreadsheets()
            .get(
                spreadsheetId=spreadsheet_id,
                fields="sheets(properties.sheetId,conditionalFormats)",
            )
            .execute()
        )
        existing_rules = next(
            (
                s.get("conditionalFormats", [])
                for s in meta.get("sheets", [])
                if s.get("properties", {}).get("sheetId") == sheet_id
            ),
            [],
        )
        # Delete from highest index first so indices stay stable.
        delete_requests = [
            {"deleteConditionalFormatRule": {"sheetId": sheet_id, "index": i}}
            for i in reversed(range(len(existing_rules)))
        ]
        if delete_requests:
            service.spreadsheets().batchUpdate(
                spreadsheetId=spreadsheet_id, body={"requests": delete_requests}
            ).execute()
    except Exception as error:
        log.debug("Could not clear existing conditional-format rules: %s", error)

    requests = [
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1},
                "cell": {
                    "userEnteredFormat": {
                        "textFormat": {"bold": True, "foregroundColor": _rgb(1, 1, 1)},
                        "backgroundColor": _rgb(0.12, 0.22, 0.39),
                        "horizontalAlignment": "CENTER",
                    }
                },
                "fields": "userEnteredFormat(textFormat,backgroundColor,horizontalAlignment)",
            }
        },
        {
            "updateSheetProperties": {
                "properties": {
                    "sheetId": sheet_id,
                    "gridProperties": {"frozenRowCount": 1},
                },
                "fields": "gridProperties.frozenRowCount",
            }
        },
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 1,
                    "endRowIndex": end_row,
                    "startColumnIndex": 0,
                    "endColumnIndex": 1,
                },
                "cell": {
                    "userEnteredFormat": {
                        "numberFormat": {"type": "NUMBER", "pattern": "0.0"}
                    }
                },
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        {
            "setDataValidation": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 1,
                    "endRowIndex": end_row,
                    "startColumnIndex": status_index,
                    "endColumnIndex": status_index + 1,
                },
                "rule": {
                    "condition": {
                        "type": "ONE_OF_LIST",
                        "values": [{"userEnteredValue": value} for value in STATUS_VALUES],
                    },
                    "showCustomUi": True,
                    "strict": False,
                },
            }
        },
        {
            "addConditionalFormatRule": {
                "rule": {
                    "ranges": [
                        {
                            "sheetId": sheet_id,
                            "startRowIndex": 1,
                            "endRowIndex": end_row,
                            "startColumnIndex": 0,
                            "endColumnIndex": 1,
                        }
                    ],
                    "gradientRule": {
                        "minpoint": {
                            "color": _rgb(0.97, 0.41, 0.42),
                            "type": "NUMBER",
                            "value": "50",
                        },
                        "midpoint": {
                            "color": _rgb(1.0, 0.92, 0.52),
                            "type": "NUMBER",
                            "value": "70",
                        },
                        "maxpoint": {
                            "color": _rgb(0.39, 0.75, 0.48),
                            "type": "NUMBER",
                            "value": "90",
                        },
                    },
                },
                "index": 0,
            }
        },
    ]

    hidden_from = COLUMNS.index("First Seen")
    for index, column in enumerate(COLUMNS):
        properties = {"pixelSize": COLUMN_PIXEL_WIDTHS.get(column, 120)}
        fields = "pixelSize"
        if index >= hidden_from:
            # Keep the bookkeeping columns (First Seen .. Dedupe Key) for the
            # tracker, but out of the user's way: the visible sheet ends at
            # Notes.
            properties["hiddenByUser"] = True
            fields = "pixelSize,hiddenByUser"
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": index,
                        "endIndex": index + 1,
                    },
                    "properties": properties,
                    "fields": fields,
                }
            }
        )

    try:
        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id, body={"requests": requests}
        ).execute()
    except Exception as error:
        # Formatting is cosmetic; never fail a run because of it.
        log.warning("Google Sheets formatting skipped: %s", error)
