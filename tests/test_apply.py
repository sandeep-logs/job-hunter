from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jobscraper.apply.learning import (
    load_learnings,
    lookup,
    normalize_label,
    remember,
    save_learnings,
)
from jobscraper.apply.profile import load_profile, match_field, yes_no
from jobscraper.apply.runner import select_targets


class MatchFieldTests(unittest.TestCase):
    def test_contact_fields(self):
        self.assertEqual(match_field("First Name"), "first_name")
        self.assertEqual(match_field("Last name *"), "last_name")
        self.assertEqual(match_field("Full Name"), "full_name")
        self.assertEqual(match_field("Email address"), "email")
        self.assertEqual(match_field("Mobile number"), "phone")

    def test_links_and_location(self):
        self.assertEqual(match_field("LinkedIn Profile"), "linkedin")
        self.assertEqual(match_field("GitHub"), "github")
        self.assertEqual(match_field("Portfolio URL"), "portfolio")
        self.assertEqual(match_field("Current location"), "city")
        self.assertEqual(match_field("State / Province"), "state")
        self.assertEqual(match_field("Country"), "country")

    def test_work_questions(self):
        self.assertEqual(match_field("Are you legally authorized to work in India?"), "authorized_to_work")
        self.assertEqual(match_field("Will you now or in the future require sponsorship?"), "require_sponsorship")
        self.assertEqual(match_field("Are you willing to relocate?"), "willing_to_relocate")
        self.assertEqual(match_field("Notice period"), "notice_period")
        self.assertEqual(match_field("Years of experience"), "years_experience")
        self.assertEqual(match_field("Expected CTC"), "expected_ctc")
        self.assertEqual(match_field("Current company"), "current_company")

    def test_company_name_is_not_a_person_name(self):
        self.assertEqual(match_field("Company name"), "current_company")

    def test_unknown_questions_stay_blank(self):
        self.assertIsNone(match_field("What is your favourite colour?"))
        self.assertIsNone(match_field(""))

    def test_yes_no_normalisation(self):
        self.assertEqual(yes_no("yes"), "Yes")
        self.assertEqual(yes_no("N"), "No")
        self.assertEqual(yes_no("True"), "Yes")
        self.assertEqual(yes_no("Maybe"), "Maybe")


class LoadProfileTests(unittest.TestCase):
    def test_resume_resolves_relative_to_the_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "resume").mkdir()
            (root / "resume" / "cv.pdf").write_bytes(b"%PDF-1.4")
            (root / "profile.yaml").write_text(
                "personal:\n  first_name: Alex\n"
                "work:\n  years_experience: 6.5\n"
                "resume:\n  path: resume/cv.pdf\n"
                "cover_letter: >\n  Hello there.\n",
                encoding="utf-8",
            )

            profile = load_profile(root / "profile.yaml")

            self.assertEqual(profile.value("first_name"), "Alex")
            self.assertEqual(profile.value("years_experience"), "6.5")
            self.assertEqual(profile.value("cover_letter"), "Hello there.")
            self.assertEqual(profile.resume_path, (root / "resume" / "cv.pdf").resolve())

    def test_missing_resume_is_reported_as_none(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "profile.yaml"
            path.write_text("personal:\n  first_name: Alex\n", encoding="utf-8")
            self.assertIsNone(load_profile(path).resume_path)

    def test_missing_file_raises_with_guidance(self):
        with self.assertRaises(FileNotFoundError) as caught:
            load_profile("does-not-exist.yaml")
        self.assertIn("apply_profile.yaml", str(caught.exception))


class LearningTests(unittest.TestCase):
    def test_normalize_label_ignores_case_and_punctuation(self):
        self.assertEqual(normalize_label("Do you have 5+ years' experience?"), "do you have 5 years experience")
        self.assertEqual(normalize_label("  Kubernetes   experience "), "kubernetes experience")

    def test_round_trip_through_the_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "apply_learnings.yaml"
            save_learnings(path, {"how many years of kubernetes": "5"})
            self.assertEqual(load_learnings(path), {"how many years of kubernetes": "5"})

    def test_missing_file_is_an_empty_mapping(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(load_learnings(Path(folder) / "none.yaml"), {})

    def test_lookup_tries_every_part_of_the_field_label(self):
        learnings = {"willing to work from office": "Yes"}
        parts = ["office", "Willing to work from office?"]
        self.assertEqual(lookup(learnings, parts), ("willing to work from office", "Yes"))
        self.assertIsNone(lookup(learnings, ["favourite colour"]))

    def test_remember_updates_file_and_in_memory_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "apply_learnings.yaml"
            learnings = {}
            added = remember(path, {"Current CTC": "24 LPA"}, learnings)

            self.assertEqual(added, 1)
            self.assertEqual(learnings["current ctc"], "24 LPA")
            self.assertEqual(load_learnings(path)["current ctc"], "24 LPA")

            # Remembering the same answer again is not a change.
            self.assertEqual(remember(path, {"current ctc": "24 LPA"}, learnings), 0)

    def test_placeholder_dropdown_values_are_not_learned(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "apply_learnings.yaml"
            self.assertEqual(remember(path, {"Gender": "Please select"}, {}), 0)


class CdpTests(unittest.TestCase):
    def test_default_debugging_address(self):
        from jobscraper.apply import filler

        self.assertEqual(filler.cdp_address(""), ("127.0.0.1", 9222))
        self.assertEqual(filler.cdp_address("http://127.0.0.1:9222"), ("127.0.0.1", 9222))

    def test_custom_host_and_port(self):
        from jobscraper.apply import filler

        self.assertEqual(filler.cdp_address("http://localhost:9333"), ("localhost", 9333))


class AttachTests(unittest.TestCase):
    def test_running_brave_without_the_port_asks_the_user_to_quit(self):
        from jobscraper.apply import filler

        with patch.object(filler, "_port_open", return_value=False), patch.object(
            filler, "_brave_running", return_value=True
        ):
            with self.assertRaises(RuntimeError) as caught:
                filler.attach_to_brave(None, "http://127.0.0.1:9222")
        self.assertIn("Chromium 136", str(caught.exception))

    def test_connects_to_the_open_port_and_reuses_the_context(self):
        from jobscraper.apply import filler

        class FakeBrowser:
            contexts = ["existing-context"]

        class FakeChromium:
            @staticmethod
            def connect_over_cdp(url):
                FakeChromium.url = url
                return FakeBrowser()

        class FakePlaywright:
            chromium = FakeChromium

        with patch.object(filler, "_port_open", return_value=True):
            browser, context = filler.attach_to_brave(FakePlaywright(), "http://127.0.0.1:9222")

        self.assertEqual(context, "existing-context")
        self.assertEqual(FakeChromium.url, "http://127.0.0.1:9222")


class BrowserChoiceTests(unittest.TestCase):
    def test_auto_prefers_brave(self):
        from jobscraper.apply import filler

        with patch.object(filler, "find_brave", return_value=Path("C:/Brave/brave.exe")):
            choices = filler._browser_choices("auto", "")
        self.assertEqual(choices[0], ("Brave", {"executable_path": str(Path("C:/Brave/brave.exe"))}))
        self.assertIn(("Chrome", {"channel": "chrome"}), choices)

    def test_explicit_brave_path_wins(self):
        from jobscraper.apply import filler

        with patch.object(filler, "find_brave", return_value=None):
            choices = filler._browser_choices("chromium", r"C:\Elsewhere\brave.exe")
        self.assertEqual(choices[0], ("custom browser", {"executable_path": r"C:\Elsewhere\brave.exe"}))

    def test_missing_brave_raises_with_guidance(self):
        from jobscraper.apply import filler

        with patch.object(filler, "find_brave", return_value=None):
            with self.assertRaises(RuntimeError) as caught:
                filler._browser_choices("brave", "")
        self.assertIn("browser_path", str(caught.exception))


class FakeElement:
    """Enough of a Playwright element handle for the filler's logic."""

    def __init__(self, label="", tag="input", type_="text", value="", chrome=False, checked=False):
        self.label = label
        self.tag = tag
        self.type = type_
        self.value = value
        self.chrome = chrome
        self.checked = checked
        self.filled = None

    def evaluate(self, js):
        if "tagName" in js:
            return self.tag
        if "header, nav" in js:
            return self.chrome
        if "radiogroup" in js:
            return self.label
        if "placeholder" in js:
            return self.label
        if "'value'" in js:
            return self.label
        return ""

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def is_checked(self):
        return self.checked

    def input_value(self):
        return self.value

    def get_attribute(self, name):
        if name == "type":
            return self.type
        return None

    def fill(self, value):
        self.filled = value

    def check(self, timeout=None):
        self.checked = True


class FakeFrame:
    def __init__(self, elements):
        self.elements = elements

    def is_detached(self):
        return False

    def query_selector_all(self, selector):
        return self.elements

    def query_selector(self, selector):
        return self.elements[0] if self.elements else None


class FakePage:
    def __init__(self, elements):
        self.frames = [FakeFrame(elements)]
        self.url = "https://example.com/apply"


class FillerTests(unittest.TestCase):
    def _profile(self):
        from jobscraper.apply.profile import ApplyProfile

        return ApplyProfile(personal={"first_name": "Alex", "email": "s@example.com"})

    def test_linkedin_tries_easy_apply_before_plain_apply(self):
        from jobscraper.apply import filler

        self.assertEqual(filler.ENTRY_LABELS["linkedin"][0], "Easy Apply")
        self.assertIn("Apply", filler.ENTRY_LABELS["linkedin"])

    def test_fields_are_filled_from_the_profile(self):
        from jobscraper.apply import filler

        first = FakeElement(label="First Name")
        email = FakeElement(label="Email address")
        page = FakePage([first, email])

        filled, _ = filler.fill_fields(page, self._profile())

        self.assertEqual(first.filled, "Alex")
        self.assertEqual(email.filled, "s@example.com")
        self.assertEqual(filled, ["first_name", "email"])

    def test_page_chrome_is_never_filled(self):
        from jobscraper.apply import filler

        search = FakeElement(label="Search by title, skill, or company", chrome=True)
        page = FakePage([search])

        filler.fill_fields(page, self._profile())

        self.assertIsNone(search.filled)

    def test_radio_answers_match_yes_and_option_text(self):
        from jobscraper.apply import filler

        yes = FakeElement(label="Yes, I am authorised to work")
        no = FakeElement(label="No")

        self.assertTrue(filler._choose_radio([yes, no], "Yes"))
        self.assertTrue(yes.checked)
        self.assertFalse(no.checked)

    def test_radio_answer_matches_a_learned_choice(self):
        from jobscraper.apply import filler

        english = FakeElement(label="English (English)")
        self.assertTrue(filler._choose_radio([english], "English (English)"))

    def test_radio_with_no_matching_option_is_left_alone(self):
        from jobscraper.apply import filler

        option = FakeElement(label="Maybe")
        self.assertFalse(filler._choose_radio([option], "Yes"))
        self.assertFalse(option.checked)


class FakeLocator:
    def __init__(self, label="Accept all", visible=True):
        self.label = label
        self._visible = visible
        self.clicked = False

    def is_visible(self):
        return self._visible

    def inner_text(self):
        return self.label

    def get_attribute(self, name):
        return None

    def click(self, timeout=None):
        self.clicked = True


class FakeBanner:
    def __init__(self, text, button=None):
        self.text = text
        self.buttons = [button] if button is not None else []

    def is_visible(self):
        return True

    def inner_text(self):
        return self.text

    def query_selector_all(self, selector):
        return self.buttons


class FakeBannerFrame:
    def __init__(self, banners):
        self.banners = banners

    def is_detached(self):
        return False

    def query_selector_all(self, selector):
        return self.banners


class ClickSelectionTests(unittest.TestCase):
    """The click helpers must never reach into site chrome or a backdrop."""

    def _page(self, *frames):
        page = unittest.mock.MagicMock()
        page.frames = list(frames)
        return page

    def _frame(self, index):
        frame = unittest.mock.MagicMock()
        frame.is_detached.return_value = False
        frame.evaluate.return_value = index
        return frame

    def test_best_click_uses_the_frame_that_matched(self):
        from jobscraper.apply import filler

        miss = self._frame(-1)
        hit = self._frame(1)
        first, target = unittest.mock.MagicMock(), unittest.mock.MagicMock()
        hit.query_selector_all.return_value = [first, target]
        page = self._page(miss, hit)

        self.assertIs(filler._best_click(page, ["Apply"]), target)

    def test_no_match_returns_none(self):
        from jobscraper.apply import filler

        self.assertIsNone(filler._best_click(self._page(self._frame(-1)), ["Apply"]))
        self.assertIsNone(filler._best_click(self._page(), []))

    def test_click_scrolls_into_view_before_clicking(self):
        from jobscraper.apply import filler

        target = unittest.mock.MagicMock()
        frame = self._frame(0)
        frame.query_selector_all.return_value = [target]
        page = self._page(frame)

        self.assertTrue(filler._click(page, ["Apply"]))
        target.scroll_into_view_if_needed.assert_called_once()
        target.click.assert_called_once()

    def test_a_covered_button_is_pressed_directly(self):
        from jobscraper.apply import filler

        target = unittest.mock.MagicMock()
        target.click.side_effect = RuntimeError("intercepted")
        frame = self._frame(0)
        frame.query_selector_all.return_value = [target]
        page = self._page(frame)

        self.assertTrue(filler._click(page, ["Apply"]))
        target.evaluate.assert_called_once()

    def test_entry_labels_start_with_the_site_specific_ones(self):
        from jobscraper.apply import filler

        self.assertEqual(filler.ENTRY_LABELS["linkedin"][0], "Easy Apply")
        # The click chooser itself excludes chrome and scopes to a dialog.
        self.assertIn("header, nav, footer", filler.BEST_CLICK_JS)
        self.assertIn('[role="dialog"]', filler.BEST_CLICK_JS)
        self.assertIn("scope.contains(el)", filler.BEST_CLICK_JS)


class ConsentTests(unittest.TestCase):
    def test_only_a_banner_that_mentions_cookies_is_accepted(self):
        from jobscraper.apply import filler

        button = FakeLocator("Accept all")
        banner = FakeBanner("We use cookies to improve this site. Accept all", button)
        frame = FakeBannerFrame([banner])
        page = unittest.mock.MagicMock()
        page.frames = [frame]

        self.assertTrue(filler.dismiss_consent(page))
        self.assertTrue(button.clicked)

    def test_an_application_consent_block_is_left_alone(self):
        from jobscraper.apply import filler

        button = FakeLocator("Accept all")
        # id/class says "consent", but the text is about the application.
        banner = FakeBanner("I consent to the processing of my personal data.", button)
        frame = FakeBannerFrame([banner])
        page = unittest.mock.MagicMock()
        page.frames = [frame]

        self.assertFalse(filler.dismiss_consent(page))
        self.assertFalse(button.clicked)


class ClearOverlaysTests(unittest.TestCase):
    def test_reports_what_it_cleared(self):
        from jobscraper.apply import filler

        page = unittest.mock.MagicMock()
        page.frames = []

        with patch.object(filler, "dismiss_consent", return_value=True), patch.object(
            filler, "_dialog_state", side_effect=[{"form": 0, "stray": 1}, {"form": 0, "stray": 0}]
        ), patch.object(filler, "release_scroll", return_value=1):
            actions = filler.clear_overlays(page)

        self.assertEqual(
            actions,
            ["accepted a cookie banner", "closed a leftover popup", "restored page scrolling"],
        )
        page.keyboard.press.assert_called_once_with("Escape")

    def test_the_application_dialog_is_never_escaped(self):
        from jobscraper.apply import filler

        page = unittest.mock.MagicMock()
        page.frames = []

        with patch.object(filler, "dismiss_consent", return_value=False), patch.object(
            filler, "_dialog_state", return_value={"form": 1, "stray": 1}
        ), patch.object(filler, "release_scroll", return_value=0):
            actions = filler.clear_overlays(page)

        self.assertEqual(actions, [])
        page.keyboard.press.assert_not_called()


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
