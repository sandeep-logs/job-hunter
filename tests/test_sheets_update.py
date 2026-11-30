from __future__ import annotations

import json
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from jobscraper.output import sheets
from jobscraper.output.columns import COLUMNS, row_values


class FakeRequest:
    def __init__(self, payload=None):
        self.payload = payload or {}

    def execute(self):
        return self.payload


class FakeSheets:
    """Minimal stand-in for the Google Sheets client used by update_status."""

    def __init__(self, tabs: dict[str, list[list[str]]]):
        self.tabs = tabs
        self.cell_updates: list[dict] = []
        self.sheet_requests: list[dict] = []
        self.writes: list[tuple[str, list[list[str]]]] = []

    def spreadsheets(self):
        return self

    def values(self):
        return self

    def get(self, spreadsheetId, range=None, fields=None, **kwargs):
        # Accept any extra keyword arguments (e.g. valueRenderOption) so the
        # fake tolerates the same call shapes as the real Google Sheets client.
        if range is None:  # metadata call from _ensure_tabs / _format_table
            sheets_list = [
                {"properties": {"title": title, "sheetId": index}, "conditionalFormats": []}
                for index, title in enumerate(self.tabs)
            ]
            return FakeRequest({"sheets": sheets_list})
        title = range.split("!")[0].strip("'")
        return FakeRequest({"values": self.tabs.get(title, [])})

    def batchUpdate(self, spreadsheetId, body):
        if "requests" in body:  # formatting / data-validation calls
            self.sheet_requests.extend(body["requests"])
            return FakeRequest()
        self.cell_updates.extend(body["data"])
        for item in body["data"]:
            self._apply_cell(item["range"], item["values"][0][0])
        return FakeRequest()

    def _apply_cell(self, cell_range: str, value: str) -> None:
        """Mirror the real API by writing a single A1 cell into the fake tabs."""
        title, cell = cell_range.split("!")
        title = title.strip("'")
        match = re.match(r"([A-Z]+)(\d+)$", cell)
        column = 0
        for letter in match.group(1):
            column = column * 26 + (ord(letter) - 64)
        row_index = int(match.group(2)) - 1

        rows = self.tabs.setdefault(title, [])
        while len(rows) <= row_index:
            rows.append([])
        row = rows[row_index]
        while len(row) < column:
            row.append("")
        row[column - 1] = value

    def update(self, spreadsheetId, range, valueInputOption, body):
        title = range.split("!")[0].strip("'")
        self.writes.append((title, body["values"]))
        return FakeRequest()

    def clear(self, spreadsheetId, range, body):
        return FakeRequest()


class FakeConfig:
    def section(self, key):
        if key == "google_sheets":
            return {
                "worksheet_all": "All Jobs",
                "worksheet_new": "New Today",
                "worksheet_applied": "Applied",
                "worksheet_log": "Run Log",
            }
        return {}


def _job_row(uid: str, status: str = "New", score: float = 90.0) -> list[str]:
    return row_values(
        {
            "Match Score": score,
            "Job Title": f"DevSecOps Engineer {uid}",
            "Company": "Acme",
            "Apply Link": f"https://example.com/{uid}",
            "Source": "greenhouse",
            "Status": status,
            "Notes": "",
            "First Seen": date.today().isoformat(),
            "Last Seen": date.today().isoformat(),
            "Job ID": uid,
            "Dedupe Key": f"acme-{uid}",
        },
        COLUMNS,
    )


class StateConfig(FakeConfig):
    """Config whose resolve() points at a real state file."""

    def __init__(self, path: Path):
        self.path = path

    def resolve(self, value):
        return self.path


class RequeueTests(unittest.TestCase):
    """A job set back to New must re-enter the queue on the next read."""

    def _read(self, tabs, tmp_path=None, state=None):
        service = FakeSheets(tabs)
        with patch.object(sheets, "_api", return_value=(service, "sheet-id")):
            if tmp_path is None:
                return sheets.read_existing(FakeConfig())
            if state is not None:
                tmp_path.write_text(json.dumps(state), encoding="utf-8")
            return sheets.read_existing(StateConfig(tmp_path))

    def test_a_reset_to_new_beats_the_prepared_copy(self):
        tabs = {
            "All Jobs": [COLUMNS, _job_row("job-a", status="New")],
            "New Today": [COLUMNS, _job_row("job-a", status="Prepared")],
            "Applied": [COLUMNS],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "status_state.json"
            rows = self._read(tabs, path, {"job-a": "Prepared"})
        self.assertEqual(rows[0]["Status"], "New")

    def test_a_reset_to_new_works_before_any_state_exists(self):
        tabs = {
            "All Jobs": [COLUMNS, _job_row("job-a", status="New")],
            "New Today": [COLUMNS],
            "Applied": [COLUMNS, _job_row("job-a", status="Skipped")],
        }
        rows = self._read(tabs)
        self.assertEqual(rows[0]["Status"], "New")

    def test_an_applied_job_is_not_revived_by_a_stale_new_copy(self):
        tabs = {
            "All Jobs": [COLUMNS, _job_row("job-a", status="New")],
            "New Today": [COLUMNS],
            "Applied": [COLUMNS, _job_row("job-a", status="Applied")],
        }
        rows = self._read(tabs)
        self.assertEqual(rows[0]["Status"], "Applied")

    def test_editing_the_applied_tab_is_detected_too(self):
        tabs = {
            "All Jobs": [COLUMNS, _job_row("job-a", status="Applied")],
            "New Today": [COLUMNS],
            "Applied": [COLUMNS, _job_row("job-a", status="New")],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "status_state.json"
            rows = self._read(tabs, path, {"job-a": "Applied"})
        self.assertEqual(rows[0]["Status"], "New")

    def test_update_status_records_what_it_wrote(self):
        tabs = {
            "All Jobs": [COLUMNS, _job_row("job-a")],
            "New Today": [COLUMNS, _job_row("job-a")],
            "Applied": [COLUMNS],
        }
        service = FakeSheets(tabs)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "status_state.json"
            with patch.object(sheets, "_api", return_value=(service, "sheet-id")):
                sheets.update_status(
                    StateConfig(path),
                    [{"Job ID": "job-a", "Dedupe Key": "acme-job-a", "Status": "Prepared", "Notes": ""}],
                )
            state = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(state["job-a"], "Prepared")


class UpdateStatusTests(unittest.TestCase):
    def setUp(self):
        self.today = date.today().isoformat()
        self.tabs = {
            "All Jobs": [COLUMNS, _job_row("job-a"), _job_row("job-b", score=80.0)],
            "New Today": [COLUMNS, _job_row("job-a"), _job_row("job-b", score=80.0)],
            "Applied": [COLUMNS],
        }
        self.service = FakeSheets(self.tabs)
        patcher = patch.object(sheets, "_api", return_value=(self.service, "sheet-id"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_marks_status_on_every_tab_that_holds_the_row(self):
        sheets.update_status(
            FakeConfig(),
            [{"Job ID": "job-a", "Dedupe Key": "acme-job-a", "Status": "Prepared", "Notes": "Form filled"}],
        )

        ranges = {update["range"]: update["values"][0][0] for update in self.service.cell_updates}
        # Status is column N and Notes is column O; row 2 is the first data row.
        self.assertEqual(ranges["'All Jobs'!N2"], "Prepared")
        self.assertEqual(ranges["'All Jobs'!O2"], "Form filled")
        self.assertEqual(ranges["'New Today'!N2"], "Prepared")
        self.assertNotIn("'Applied'!N2", ranges)

    def test_applied_job_moves_into_the_applied_tab(self):
        sheets.update_status(
            FakeConfig(),
            [{"Job ID": "job-b", "Dedupe Key": "acme-job-b", "Status": "Applied", "Notes": ""}],
        )

        written = {title: values for title, values in self.service.writes}
        applied_ids = [row[COLUMNS.index("Job ID")] for row in written["Applied"][1:]]
        new_ids = [row[COLUMNS.index("Job ID")] for row in written["New Today"][1:]]

        self.assertEqual(applied_ids, ["job-b"])
        # New Today is "everything first seen today", so the row stays there
        # as Applied rather than disappearing mid-session.
        self.assertEqual(new_ids, ["job-a", "job-b"])

    def test_status_dropdown_learns_prepared(self):
        sheets.update_status(
            FakeConfig(),
            [{"Job ID": "job-a", "Dedupe Key": "", "Status": "Prepared", "Notes": ""}],
        )

        rules = [item for item in self.service.sheet_requests if "setDataValidation" in item]
        self.assertTrue(rules)
        allowed = [
            value["userEnteredValue"]
            for value in rules[0]["setDataValidation"]["rule"]["condition"]["values"]
        ]
        self.assertIn("Prepared", allowed)

    def test_unknown_job_changes_nothing(self):
        touched = sheets.update_status(
            FakeConfig(),
            [{"Job ID": "missing", "Dedupe Key": "", "Status": "Applied", "Notes": ""}],
        )
        self.assertEqual(touched, 0)
        self.assertEqual(self.service.cell_updates, [])


if __name__ == "__main__":
    unittest.main()
