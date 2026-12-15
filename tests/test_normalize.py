from __future__ import annotations

import unittest
from datetime import date

from jobscraper.normalize import (
    detect_seniority,
    detect_work_mode,
    extract_salary,
    norm_company,
    norm_title,
    parse_date,
    parse_required_years,
)


class WorkModeTests(unittest.TestCase):
    def test_location_wins_over_description(self):
        self.assertEqual(
            detect_work_mode("Platform Engineer", "Remote, India", "Our hybrid offices are lovely"),
            "remote",
        )

    def test_hybrid_in_title(self):
        self.assertEqual(detect_work_mode("DevSecOps Engineer (Hybrid)", "Hyderabad"), "hybrid")

    def test_description_fallback(self):
        self.assertEqual(
            detect_work_mode("Platform Engineer", "", "This is a fully remote role."), "remote"
        )

    def test_unknown(self):
        self.assertEqual(detect_work_mode("Platform Engineer", "Hyderabad, India", "Build things."), "unknown")

    def test_home_based_location_is_remote_over_in_person_body(self):
        self.assertEqual(
            detect_work_mode(
                "Senior Site Reliability Engineer",
                "Home based - Worldwide",
                "Travel occasionally for in-person company sprints.",
            ),
            "remote",
        )


class SeniorityTests(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(detect_seniority("Senior DevSecOps Engineer"), "senior")
        self.assertEqual(detect_seniority("Staff Platform Engineer"), "lead")
        self.assertEqual(detect_seniority("Junior DevOps Engineer"), "junior")
        self.assertEqual(detect_seniority("Engineering Manager"), "manager")
        self.assertEqual(detect_seniority("Cloud Engineer"), "mid")


class ParseTests(unittest.TestCase):
    def test_required_years(self):
        self.assertEqual(parse_required_years("Minimum of 6 years of experience"), 6)
        self.assertEqual(parse_required_years("5-8 years in platform engineering"), 5)
        self.assertEqual(parse_required_years("7-12 yrs"), 7)
        self.assertEqual(
            parse_required_years("8+ years in cybersecurity roles, with 5+ years in cloud"),
            8,
        )
        self.assertEqual(
            parse_required_years("After 25 years in business, minimum 5 years of experience"),
            5,
        )
        self.assertEqual(
            parse_required_years("5+ years required, 10+ years preferred"),
            5,
        )
        self.assertIsNone(parse_required_years("No numbers here"))

    def test_dates(self):
        self.assertEqual(parse_date("2026-11-20"), date(2026, 11, 20))
        self.assertEqual(parse_date("3 days ago", now=date(2026, 11, 26)), date(2026, 11, 23))
        self.assertEqual(parse_date("yesterday", now=date(2026, 11, 26)), date(2026, 11, 25))

    def test_salary(self):
        self.assertIn("25", extract_salary("Compensation: 25-30 LPA depending on level"))

    def test_normalisation(self):
        self.assertEqual(norm_company("Acme Technologies Pvt. Ltd."), "acme")
        self.assertEqual(norm_title("Sr. DevSecOps Engineer"), "senior devsecops engineer")


if __name__ == "__main__":
    unittest.main()
