from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from unittest.mock import patch

from bs4 import BeautifulSoup

from jobscraper.models import Job
from jobscraper.output import sheets
from jobscraper.output.columns import COLUMNS
from jobscraper.output.excel import read_existing as read_excel, write as write_excel
from jobscraper.output.merge import merge_history
from jobscraper.output.outreach import (
    build_manager_search_url,
    enrich_outreach_fields,
    extract_emails,
    save_descriptions_cache,
    write_outreach_updates,
)
from jobscraper.sources.linkedin import _parse_hiring_team


class OutreachExtractionTests(unittest.TestCase):
    def test_extract_emails_filters_noise_and_keeps_contacts(self):
        text = (
            "Send your CV to hiring.lead@acme.io or jobs@acme.io. "
            "Ignore noreply@acme.io, privacy@acme.io, icon@2x.png, and test@example.com."
        )
        self.assertEqual(extract_emails(text), ["hiring.lead@acme.io", "jobs@acme.io"])

    def test_build_manager_search_url_encodes_company(self):
        url = build_manager_search_url("Acme Cloud")
        self.assertTrue(url.startswith("https://www.linkedin.com/search/results/people/?keywords="))
        self.assertIn("Acme+Cloud", url)
        self.assertEqual(build_manager_search_url(""), "")

    def test_parse_hiring_team_extracts_name_role_and_profile(self):
        html = """
        <div class="message-the-recruiter">
          <h3 class="base-main-card__title">Priya Sharma</h3>
          <h4 class="base-main-card__subtitle">Senior Technical Recruiter</h4>
          <a class="message-the-recruiter__cta" href="https://www.linkedin.com/in/priya-sharma-123?trk=public_jobs">Message</a>
        </div>
        """
        soup = BeautifulSoup(html, "lxml")
        self.assertEqual(
            _parse_hiring_team(soup),
            "Priya Sharma (Senior Technical Recruiter) — https://www.linkedin.com/in/priya-sharma-123",
        )

    def test_enrich_outreach_fields_combines_team_and_jd_email(self):
        job = Job(
            source="linkedin",
            title="Senior DevSecOps Engineer",
            company="Acme Cloud",
            description="Reach out to talent@acmecloud.com for questions.",
            hiring_contact="Priya Sharma (Recruiter) — https://www.linkedin.com/in/priya",
        )
        enrich_outreach_fields(job)
        self.assertIn("Priya Sharma", job.hiring_contact)
        self.assertIn("talent@acmecloud.com", job.hiring_contact)
        self.assertIn("Acme+Cloud", job.find_manager_url)


class OutreachPersistenceTests(unittest.TestCase):
    def test_merge_history_preserves_outreach_draft_and_hiring_contact(self):
        job = Job(source="linkedin", title="Platform Engineer", company="Acme")
        job.score = 88.0
        job.posted_at = date.today()
        enrich_outreach_fields(job)

        existing = [
            {
                "Job ID": job.uid,
                "Dedupe Key": job.dedupe_key,
                "Status": "New",
                "Notes": "",
                "Hiring Contact": "Manual Contact <mgr@acme.com>",
                "Find Manager": "",
                "Outreach Draft": "Hi Jane, saw the Platform Engineer role...",
                "First Seen": "2026-11-30",
                "Last Seen": "2026-11-30",
                "Match Score": "85.0",
                "Company": "Acme",
                "Job Title": "Platform Engineer",
            }
        ]
        merged = merge_history([job], existing, min_score=75)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["Outreach Draft"], "Hi Jane, saw the Platform Engineer role...")
        self.assertEqual(merged[0]["Hiring Contact"], "Manual Contact <mgr@acme.com>")
        self.assertIn("Acme", merged[0]["Find Manager"])

    def test_excel_round_trip_with_new_columns(self):
        self.assertEqual(COLUMNS.index("Status"), 13)  # Column N
        self.assertEqual(COLUMNS.index("Notes"), 14)   # Column O
        job = Job(
            source="greenhouse",
            title="DevSecOps Engineer",
            company="Acme",
            url="https://example.com/job/1",
            hiring_contact="devsecops-hiring@acme.io",
            find_manager_url="https://www.linkedin.com/search/results/people/?keywords=Acme",
            outreach_draft="Hi team, excited about this role.",
        )
        job.score = 91.0
        job.posted_at = date.today()
        row = merge_history([job], [], min_score=75)[0]

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "jobs.xlsx"
            write_excel(path, [row])
            loaded = read_excel(path)

        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["Hiring Contact"], "devsecops-hiring@acme.io")
        self.assertEqual(loaded[0]["Outreach Draft"], "Hi team, excited about this role.")
        self.assertTrue(loaded[0]["Find Manager"].startswith("https://www.linkedin.com/"))

    def test_save_descriptions_cache_writes_json(self):
        job = Job(
            source="linkedin",
            title="AI Platform Engineer",
            company="Acme",
            description="Build AKS and LLM inference pipelines.",
            matched_skills=["aks", "llm"],
        )
        job.score = 92.0
        job.last_seen = "2026-12-01"
        with tempfile.TemporaryDirectory() as folder:
            cache_path = Path(folder) / "job_descriptions.json"
            save_descriptions_cache([job], cache_path)
            data = json.loads(cache_path.read_text(encoding="utf-8"))
        self.assertIn(job.uid, data)
        self.assertEqual(data[job.uid]["description"], "Build AKS and LLM inference pipelines.")

    def test_write_outreach_updates_patches_excel_and_sheets(self):
        job = Job(source="linkedin", title="DevSecOps Engineer", company="Acme")
        job.score = 90.0
        job.posted_at = date.today()
        row = merge_history([job], [], min_score=75)[0]

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            xlsx_path = root / "jobs.xlsx"
            write_excel(xlsx_path, [row])

            class FakeCfg:
                def section(self, name):
                    if name == "output":
                        return {"xlsx_backup": str(xlsx_path)}
                    if name == "google_sheets":
                        return {"enabled": True, "spreadsheet_id": "sheet-1"}
                    return {}

                def resolve(self, val):
                    return Path(val)

            updates = [
                {
                    "Job ID": job.uid,
                    "Dedupe Key": job.dedupe_key,
                    "Hiring Contact": "Jane Doe (EM)",
                    "Outreach Draft": "Hi Jane, saw your DevSecOps Engineer opening.",
                }
            ]
            with patch("jobscraper.output.outreach.update_status", return_value=1) as mock_sheets:
                excel_count, sheets_ok = write_outreach_updates(FakeCfg(), updates)

            self.assertEqual(excel_count, 1)
            self.assertTrue(sheets_ok)
            mock_sheets.assert_called_once()
            loaded = read_excel(xlsx_path)
            self.assertEqual(loaded[0]["Hiring Contact"], "Jane Doe (EM)")
            self.assertEqual(loaded[0]["Outreach Draft"], "Hi Jane, saw your DevSecOps Engineer opening.")


if __name__ == "__main__":
    unittest.main()
