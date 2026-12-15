from __future__ import annotations

import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from jobscraper import pipeline
from jobscraper.apply import runner


class FakeConfig:
    def __init__(self, folder: Path, sheets: dict | None = None):
        self.folder = folder
        self.sheets = sheets or {"enabled": True, "spreadsheet_id": "sheet-id"}

    def section(self, key):
        if key == "google_sheets":
            return self.sheets
        if key == "output":
            return {"xlsx_backup": "data/jobs_latest.xlsx"}
        return {}

    def resolve(self, value):
        return self.folder / Path(value).name


def _row(job_id: str, status: str = "Prepared") -> dict:
    return {
        "Job ID": job_id,
        "Dedupe Key": f"acme-{job_id}",
        "Job Title": f"DevSecOps Engineer {job_id}",
        "Company": "Acme",
        "Status": status,
        "First Seen": date.today().isoformat(),
        "Last Seen": date.today().isoformat(),
    }


class SyncTrackerTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path("C:/tmp/sync-test")

    def _run(self, rows, sheets=None, dry_run=False):
        cfg = FakeConfig(self.folder, sheets)
        with patch.object(pipeline, "read_sheets", return_value=rows), patch.object(
            pipeline, "write_excel"
        ) as write_excel, patch.object(pipeline, "write_sheets") as write_sheets, patch.object(
            pipeline.util, "setup_logging"
        ):
            result = pipeline.sync_tracker(cfg, dry_run=dry_run)
        return result, write_excel, write_sheets

    def test_reads_sheet_and_rewrites_both_copies(self):
        rows = [_row("job-a"), _row("job-b", "New")]
        result, write_excel, write_sheets = self._run(rows)

        self.assertTrue(result.saved_sheet)
        self.assertTrue(result.saved_excel)
        write_excel.assert_called_once()
        write_sheets.assert_called_once()
        # The reconciled rows are what both copies are written from.
        self.assertEqual(write_sheets.call_args.args[1], rows)

    def test_dry_run_writes_nothing(self):
        _, write_excel, write_sheets = self._run([_row("job-a")], dry_run=True)
        write_excel.assert_not_called()
        write_sheets.assert_not_called()

    def test_empty_sheet_is_not_an_error(self):
        result, write_excel, _ = self._run([])
        self.assertEqual(result.rows, [])
        write_excel.assert_not_called()

    def test_sheets_must_be_configured(self):
        cfg = FakeConfig(self.folder, {"enabled": False, "spreadsheet_id": ""})
        with patch.object(pipeline.util, "setup_logging"), self.assertRaises(SystemExit):
            pipeline.sync_tracker(cfg)


class FlushUpdatesTests(unittest.TestCase):
    def test_each_job_is_written_immediately(self):
        pending = [{"Job ID": "job-a", "Status": "Prepared"}]
        with patch.object(runner, "update_status", return_value=2) as update:
            touched = runner._flush_updates(FakeConfig(Path("C:/tmp")), pending, dry_run=False)
        self.assertEqual(touched, 2)
        update.assert_called_once()
        self.assertEqual(pending, [])

    def test_dry_run_clears_without_writing(self):
        pending = [{"Job ID": "job-a", "Status": "Prepared"}]
        with patch.object(runner, "update_status") as update:
            runner._flush_updates(FakeConfig(Path("C:/tmp")), pending, dry_run=True)
        update.assert_not_called()
        self.assertEqual(pending, [])

    def test_failed_write_keeps_the_row_for_a_retry(self):
        pending = [{"Job ID": "job-a", "Status": "Prepared"}]
        with patch.object(runner, "update_status", side_effect=RuntimeError("boom")):
            runner._flush_updates(FakeConfig(Path("C:/tmp")), pending, dry_run=False)
        self.assertEqual(len(pending), 1)


class DateNormalizationTests(unittest.TestCase):
    def test_serial_dates_are_normalized_to_iso(self):
        from jobscraper.output.columns import rows_from_values

        rows = rows_from_values(
            [
                ["Job ID", "First Seen", "Last Seen", "Posted"],
                ["job-1", 46357, "46356", ""],
            ]
        )
        self.assertEqual(rows[0]["First Seen"], "2026-12-01")
        self.assertEqual(rows[0]["Last Seen"], "2026-11-30")
        self.assertEqual(rows[0]["Posted"], "")


if __name__ == "__main__":
    unittest.main()
