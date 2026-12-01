from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from jobscraper import browser
from jobscraper.apply.runner import select_targets


class BrowserChoiceTests(unittest.TestCase):
    def test_auto_includes_system_browsers_and_chromium_fallback(self):
        with patch.object(browser, "find_brave", return_value=Path("C:/Brave/brave.exe")):
            choices = browser._browser_choices("auto", "")
        names = [name for name, _ in choices]
        self.assertEqual(names[0], "Chrome")
        self.assertIn("Edge", names)
        self.assertIn("Brave", names)
        self.assertIn("Chromium", names)

    def test_auto_works_without_brave_installed(self):
        with patch.object(browser, "find_brave", return_value=None):
            choices = browser._browser_choices("auto", "")
        names = [name for name, _ in choices]
        self.assertEqual(names, ["Chrome", "Edge", "Chromium"])

    def test_explicit_browser_path_wins(self):
        with patch.object(browser, "find_brave", return_value=None):
            choices = browser._browser_choices("chromium", r"C:\Elsewhere\browser.exe")
        self.assertEqual(choices[0], ("custom browser", {"executable_path": r"C:\Elsewhere\browser.exe"}))

    def test_missing_explicit_brave_raises_with_guidance(self):
        with patch.object(browser, "find_brave", return_value=None):
            with self.assertRaises(RuntimeError) as caught:
                browser._browser_choices("brave", "")
        self.assertIn("auto", str(caught.exception))

    def test_open_url_auto_uses_system_default_browser(self):
        with patch("jobscraper.browser.webbrowser.open") as mock_open:
            browser.open_url_in_browser("https://example.com/job", browser_pref="auto")
        mock_open.assert_called_once_with("https://example.com/job")


def _row(score, status="New", url="https://example.com/job"):
    return {
        "Match Score": score,
        "Status": status,
        "Apply Link": url,
        "Job ID": f"id-{score}",
        "Dedupe Key": f"dedupe-{score}",
        "Job Title": f"DevSecOps Engineer {score}",
        "Company": "Acme",
    }


class SelectTargetsTests(unittest.TestCase):
    def test_only_new_rows_with_links_above_the_threshold(self):
        rows = [
            _row(95),
            _row(90, status="Applied"),
            _row(88, status="Prepared"),
            _row(85, status="Skipped"),
            _row(80, url=""),
            _row(59),
            _row(70, status=""),
        ]

        picked = select_targets(rows, limit=20, min_score=60)

        self.assertEqual([row["Match Score"] for row in picked], [95, 70])

    def test_sorted_by_score_and_capped(self):
        rows = [_row(score) for score in (62, 91, 74, 88)]
        picked = select_targets(rows, limit=2, min_score=60)
        self.assertEqual([row["Match Score"] for row in picked], [91, 88])

    def test_only_filter_matches_title_or_company(self):
        rows = [_row(91), _row(88)]
        picked = select_targets(rows, limit=20, only="Engineer 91", min_score=60)
        self.assertEqual(len(picked), 1)
        self.assertEqual(picked[0]["Match Score"], 91)

    def test_status_rankings_keep_prepared_ahead_of_new(self):
        from jobscraper.output.sheets import STATUS_PROGRESS

        self.assertGreater(STATUS_PROGRESS["Prepared"], STATUS_PROGRESS["New"])
        self.assertGreater(STATUS_PROGRESS["Applied"], STATUS_PROGRESS["Prepared"])


if __name__ == "__main__":
    unittest.main()
