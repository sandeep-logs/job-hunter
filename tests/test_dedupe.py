from __future__ import annotations

import unittest
from datetime import date

from jobscraper.models import Job
from jobscraper.normalize import norm_title
from jobscraper.output.merge import merge_history
from jobscraper.pipeline import dedupe


def make_job(title: str, company: str = "Acme", source: str = "linkedin", score: float = 80.0) -> Job:
    job = Job(source=source, title=title, company=company)
    job.score = score
    job.posted_at = date.today()
    return job


def make_row(**overrides) -> dict:
    row = {
        "Job ID": "id-1",
        "Dedupe Key": "acme|devops engineer",
        "Status": "New",
        "Notes": "",
        "First Seen": "2026-11-20",
        "Last Seen": "2026-11-27",
        "Match Score": "70",
        "Company": "Acme",
        "Job Title": "DevOps Engineer",
        "Posted": "2026-11-20",
    }
    row.update(overrides)
    return row


class NormTitleTests(unittest.TestCase):
    def test_decorations_reduce_to_one_title(self):
        base = norm_title("Senior DevOps Engineer")
        for variant in (
            "Urgent Opening for Senior DevOps Engineer (Hyderabad)",
            "Senior DevOps Engineer - Remote",
            "Senior DevOps Engineer | Acme Technologies",
            "SENIOR DEVOPS ENGINEER - 4-8 Yrs",
            "Hiring: Senior DevOps Engineer",
        ):
            self.assertEqual(norm_title(variant), base, variant)

    def test_qualifiers_survive(self):
        self.assertEqual(norm_title("DevOps Engineer - Azure"), "devops engineer azure")

    def test_levels_stay_separate(self):
        self.assertNotEqual(norm_title("Lead DevOps Engineer"), norm_title("DevOps Engineer"))
        self.assertNotEqual(norm_title("Senior DevOps Engineer"), norm_title("DevOps Engineer"))


class DedupeTests(unittest.TestCase):
    def test_same_job_from_two_sites_collapses(self):
        jobs = [
            make_job("Senior DevOps Engineer", source="linkedin", score=82.0),
            make_job("Urgent Opening for Senior DevOps Engineer (Hyderabad)", source="naukri", score=88.0),
            make_job("Platform Engineer", source="indeed", score=79.0),
        ]
        kept = dedupe(jobs)
        self.assertEqual(len(kept), 2)
        devops = next(job for job in kept if "devops" in job.title.lower())
        self.assertEqual(devops.source, "naukri")  # the higher-scoring copy wins
        self.assertAlmostEqual(devops.score, 88.0)

    def test_similar_titles_at_different_companies_are_kept(self):
        jobs = [
            make_job("DevOps Engineer", company="Acme"),
            make_job("DevOps Engineer", company="Beta"),
        ]
        self.assertEqual(len(dedupe(jobs)), 2)


class MergeFloorTests(unittest.TestCase):
    def test_untouched_row_below_floor_is_dropped(self):
        rows = merge_history([], [make_row(**{"Match Score": "70"})], today=date(2026, 11, 28), min_score=75)
        self.assertEqual(rows, [])

    def test_untouched_row_above_floor_is_kept(self):
        rows = merge_history([], [make_row(**{"Match Score": "90"})], today=date(2026, 11, 28), min_score=75)
        self.assertEqual(len(rows), 1)

    def test_row_the_user_acted_on_survives_any_score(self):
        for status in ("Applied", "Interviewing", "Skipped"):
            rows = merge_history(
                [],
                [make_row(Status=status, **{"Match Score": "40"})],
                today=date(2026, 11, 28),
                min_score=75,
            )
            self.assertEqual(len(rows), 1, status)

    def test_current_job_updates_existing_row_and_keeps_status(self):
        old = make_row(Status="Applied", Notes="referred", **{"Match Score": "80"})
        job = make_job("DevOps Engineer", score=92.0)
        rows = merge_history([job], [old], today=date(2026, 11, 28), min_score=75)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Status"], "Applied")
        self.assertEqual(rows[0]["Notes"], "referred")
        self.assertEqual(float(rows[0]["Match Score"]), 92.0)

    def test_repairs_legacy_relative_hiringcafe_link(self):
        old = make_row(
            Source="hiringcafe",
            Status="New",
            **{"Match Score": "84.3", "Apply Link": "/applyclick/0/eqn62r307omqyws9"},
        )
        rows = merge_history([], [old], today=date(2026, 11, 28), min_score=75)
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["Apply Link"],
            "https://hiringcafe.com/applyclick/0/eqn62r307omqyws9",
        )

    def test_untouched_excluded_company_row_is_dropped_while_applied_survives(self):
        new_epam = make_row(**{"Job ID": "1", "Company": "Epam Systems", "Status": "New", "Match Score": "90"})
        applied_epam = make_row(**{"Job ID": "2", "Company": "Epam Systems", "Status": "Applied", "Match Score": "90"})
        rows = merge_history(
            [],
            [new_epam, applied_epam],
            today=date(2026, 11, 28),
            min_score=75,
            exclude_companies=["epam", "tcs"],
        )
        self.assertEqual([r["Job ID"] for r in rows], ["2"])


if __name__ == "__main__":
    unittest.main()
