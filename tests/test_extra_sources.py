from __future__ import annotations

import unittest
from datetime import date, timedelta
from unittest.mock import patch

from jobscraper.scoring import location_fit
from jobscraper.sources import hiringcafe, naukri, remote_boards


class FakeConfig:
    def __init__(self, sources: dict | None = None, search: dict | None = None):
        self.sources = sources or {}
        self.search = search or {}

    def section(self, key):
        if key == "sources":
            return self.sources
        if key == "search":
            return self.search
        if key == "runtime":
            return {"request_timeout": 30}
        return {}


WORK_MODE = {
    "allow_remote": True,
    "allow_hybrid": True,
    "hybrid_cities": ["hyderabad"],
    "allow_onsite": False,
    "onsite_cities": [],
}


def himalayas_item(**overrides):
    item = {
        "title": "Senior DevSecOps Engineer",
        "companyName": "Acme",
        "companySlug": "acme",
        "applicationLink": "https://himalayas.app/companies/acme/jobs/senior-devsecops",
        "guid": "https://himalayas.app/companies/acme/jobs/senior-devsecops",
        "locationRestrictions": [],
        "categories": ["DevOps", "Security"],
        "seniority": ["Senior"],
        "description": "<p>Kubernetes, Terraform and Azure.</p>",
        "excerpt": "Remote platform role.",
        "pubDate": 1785983902,
        "minSalary": 100000,
        "maxSalary": 150000,
        "salaryPeriod": "annual",
        "currency": "USD",
        "employmentType": "Full Time",
    }
    item.update(overrides)
    return item


class HimalayasTests(unittest.TestCase):
    def setUp(self):
        self.source = remote_boards.HimalayasSource(FakeConfig())

    def test_worldwide_when_no_restrictions(self):
        job = self.source._parse(himalayas_item())
        self.assertEqual(job.title, "Senior DevSecOps Engineer")
        self.assertEqual(job.company, "Acme")
        self.assertEqual(job.location, "Remote (Worldwide)")
        self.assertEqual(job.work_mode, "remote")
        self.assertEqual(job.url, "https://himalayas.app/companies/acme/jobs/senior-devsecops")
        self.assertIsNotNone(job.posted_at)
        self.assertEqual(job.salary, "USD 100,000 - 150,000")
        self.assertIn("DevOps", job.tags)

    def test_india_restriction_passes_location_rule(self):
        job = self.source._parse(himalayas_item(locationRestrictions=["India"]))
        self.assertEqual(job.location, "India")
        score, hard_fail = location_fit(job, FakeConfig(search={"work_mode": WORK_MODE}))
        self.assertFalse(hard_fail)
        self.assertEqual(score, 1.0)

    def test_foreign_restriction_is_rejected(self):
        job = self.source._parse(himalayas_item(locationRestrictions=["United States"]))
        self.assertEqual(job.location, "United States")
        _, hard_fail = location_fit(job, FakeConfig(search={"work_mode": WORK_MODE}))
        self.assertTrue(hard_fail)

    def test_restriction_objects_are_flattened(self):
        job = self.source._parse(
            himalayas_item(locationRestrictions=[{"name": "India"}, {"name": "Brazil"}])
        )
        self.assertEqual(job.location, "India, Brazil")

    def test_response_items_tolerates_envelope_and_list(self):
        self.assertEqual(remote_boards._response_items({"jobs": [1, 2]}), [1, 2])
        self.assertEqual(remote_boards._response_items([3]), [3])
        self.assertEqual(remote_boards._response_items({"nope": 1}), [])

    def test_fetch_queries_each_keyword_and_dedupes(self):
        source = remote_boards.HimalayasSource(
            FakeConfig(search={"keywords": ["DevSecOps", "Platform"]})
        )
        page = {"jobs": [himalayas_item(), himalayas_item(guid="dup", title="Dup")]}
        with patch.object(remote_boards.util, "get_json", side_effect=[page, page]) as get_json:
            with patch.object(remote_boards.util, "polite_sleep"):
                jobs = source.fetch()

        self.assertEqual(get_json.call_count, 2)
        # The same guid in both searches collapses to one job each.
        self.assertEqual([job.title for job in jobs].count("Senior DevSecOps Engineer"), 1)
        self.assertEqual(len(jobs), 2)
        self.assertIn("2 searches", source.message)


class HiringCafeTests(unittest.TestCase):
    def setUp(self):
        self.source = hiringcafe.HiringCafeSource(FakeConfig())

    def test_parses_v5_job_data(self):
        job = self.source._parse(
            {
                "id": "abc123",
                "source": "greenhouse",
                "board_token": "acme",
                "apply_url": "https://boards.greenhouse.io/acme/jobs/1",
                "job_information": {"title": "Platform Engineer"},
                "v5_processed_job_data": {
                    "core_job_title": "Platform Engineer",
                    "company_name": "Acme",
                    "formatted_workplace_location": "Hyderabad, Telangana, India",
                    "workplace_type": "Remote",
                    "seniority_level": "Senior Level",
                    "requirements_summary": "Terraform and Kubernetes",
                    "technical_tools": ["Terraform", "Kubernetes", "Azure"],
                    "estimated_publish_date": "2026-11-26T10:00:00Z",
                    "yearly_min_compensation": 3500000,
                    "yearly_max_compensation": 4500000,
                    "listed_compensation_currency": "INR",
                },
            }
        )
        self.assertEqual(job.title, "Platform Engineer")
        self.assertEqual(job.company, "Acme")
        self.assertEqual(job.location, "Hyderabad, Telangana, India")
        self.assertEqual(job.work_mode, "remote")
        self.assertEqual(job.url, "https://boards.greenhouse.io/acme/jobs/1")
        self.assertEqual(job.salary, "INR 3,500,000 - 4,500,000")
        self.assertIn("Terraform", job.tags)
        self.assertIn("Kubernetes", job.description)
        self.assertIsNotNone(job.posted_at)

    def test_falls_back_to_title_and_viewjob_url(self):
        job = self.source._parse(
            {
                "id": "job-9",
                "job_information": {"title": "Site Reliability Engineer"},
                "v5_processed_job_data": {
                    "workplace_type": "Hybrid",
                    "is_workplace_worldwide_ok": True,
                },
            }
        )
        self.assertEqual(job.title, "Site Reliability Engineer")
        self.assertEqual(job.url, "https://hiringcafe.com/viewjob/job-9")

    def test_relative_applyclick_url_is_made_absolute(self):
        job = self.source._parse(
            {
                "id": "job-10",
                "apply_url": "/applyclick/0/eqn62r307omqyws9",
                "job_information": {"title": "Sr Platform Engineer - DevOps"},
                "v5_processed_job_data": {"company_name": "Evolent", "workplace_type": "Remote"},
            }
        )
        self.assertEqual(job.url, "https://hiringcafe.com/applyclick/0/eqn62r307omqyws9")

    def test_enrich_resolves_applyclick_redirect(self):
        job = self.source._parse(
            {
                "id": "job-10",
                "apply_url": "/applyclick/0/eqn62r307omqyws9",
                "job_information": {"title": "Sr Platform Engineer - DevOps"},
                "v5_processed_job_data": {"company_name": "Evolent", "workplace_type": "Remote"},
            }
        )
        with patch.object(
            self.source,
            "_resolve_apply_url",
            return_value="https://evolent.wd1.myworkdayjobs.com/external/job/Pune/Sr-Platform-Engineer_JR-916917",
        ):
            self.source.enrich([job])
        self.assertEqual(
            job.url,
            "https://evolent.wd1.myworkdayjobs.com/external/job/Pune/Sr-Platform-Engineer_JR-916917",
        )

    def test_expired_jobs_are_skipped(self):
        self.assertIsNone(
            self.source._parse(
                {
                    "id": "old",
                    "is_expired": True,
                    "job_information": {"title": "DevSecOps Engineer"},
                }
            )
        )

    def test_state_defaults_to_worldwide_and_remote(self):
        state = self.source._state("DevSecOps Engineer")
        self.assertEqual(state["searchQuery"], "DevSecOps Engineer")
        self.assertEqual(state["sortBy"], "date")
        self.assertEqual(state["locations"], [])
        self.assertEqual(state["workplaceTypes"], ["Remote"])
        self.assertEqual(state["dateFetchedPastNDays"], 7)
        self.assertIn("searchState=", self.source._url("SRE", 2))

    def test_page_props_reads_next_data(self):
        html = (
            '<html><script id="__NEXT_DATA__" type="application/json">'
            '{"props": {"pageProps": {"ssrHits": [{"id": "x"}], "ssrTotalCount": 9}}}'
            "</script></html>"
        )
        props = hiringcafe._page_props(html)
        self.assertEqual(props["ssrHits"], [{"id": "x"}])
        self.assertIsNone(hiringcafe._page_props("<html>no data</html>"))

    def test_fetch_reads_one_page_per_keyword(self):
        source = hiringcafe.HiringCafeSource(
            FakeConfig(search={"keywords": ["DevSecOps", "SRE"]})
        )

        def page(job_id: str, title: str) -> dict:
            return {
                "ssrHits": [
                    {
                        "id": job_id,
                        "job_information": {"title": title},
                        "v5_processed_job_data": {
                            "company_name": "Acme",
                            "workplace_type": "Remote",
                            "formatted_workplace_location": "India",
                        },
                    }
                ],
                "ssrIsLastPage": True,
            }

        with patch.object(
            source,
            "_page",
            side_effect=[page("1", "DevSecOps Engineer"), page("2", "SRE")],
        ) as get_page:
            with patch.object(hiringcafe.util, "polite_sleep"):
                jobs = source.fetch()

        self.assertEqual(get_page.call_count, 2)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(get_page.call_args_list[0].args[0], "DevSecOps")
        self.assertEqual(get_page.call_args_list[0].args[1], 0)
        self.assertIn("2 searches", source.message)


class NaukriHelperTests(unittest.TestCase):
    """The browser path can't run in CI; its text handling is still worth pinning."""

    def test_search_url_shape(self):
        self.assertEqual(
            naukri._search_url("Senior DevSecOps Engineer", "Hyderabad"),
            "https://www.naukri.com/senior-devsecops-engineer-jobs-in-hyderabad",
        )
        self.assertTrue(naukri._search_url("DevOps", "India", 2).endswith("?page=2"))
        self.assertEqual(
            naukri._search_url("DevOps", "Hyderabad", 1, max_age_days=7),
            "https://www.naukri.com/devops-jobs-in-hyderabad?jobAge=7",
        )
        self.assertEqual(
            naukri._search_url("DevOps", "Hyderabad", 2, max_age_days=7),
            "https://www.naukri.com/devops-jobs-in-hyderabad?page=2&jobAge=7",
        )

    def test_posted_age_from_text(self):
        today = date.today()
        self.assertEqual(naukri._posted_from_text("Posted: 3 days ago"), today - timedelta(days=3))
        self.assertEqual(naukri._posted_from_text("Posted: 30+ days ago"), today - timedelta(days=30))
        self.assertEqual(naukri._posted_from_text("Posted 2 weeks ago"), today - timedelta(weeks=2))
        self.assertEqual(naukri._posted_from_text("Posted: 3+ weeks ago"), today - timedelta(weeks=3))
        self.assertEqual(naukri._posted_from_text("Just now"), today)
        self.assertIsNone(naukri._posted_from_text("Actively hiring"))

    def test_card_meta_skips_rating_and_reviews(self):
        card = (
            "Sr DevSecOps Engineer\n"
            "S&P Global Market Intelligence\n"
            "3.8\n"
            "3642 Reviews\n"
            "5-8 Yrs\n"
            "Not Disclosed\n"
            "Hyderabad\n"
            "Posted: 2 days ago"
        )
        meta = naukri._card_meta("Sr DevSecOps Engineer", card)
        self.assertEqual(meta["company"], "S&P Global Market Intelligence")
        self.assertEqual(meta["location"], "Hyderabad")
        self.assertEqual(meta["experience"], "5-8 Yrs")
        self.assertEqual(meta["posted_at"], date.today() - timedelta(days=2))

    def test_card_meta_does_not_treat_rating_as_location(self):
        card = "DevSecOps Engineer\nAcme\n4.1\n120 Reviews\n5-8 Yrs"
        meta = naukri._card_meta("DevSecOps Engineer", card)
        self.assertEqual(meta["location"], "")

    def test_card_meta_reads_company_city_and_salary(self):
        card = (
            "Senior DevOps Engineer\n"
            "Acme Technologies Pvt Ltd\n"
            "Hyderabad\n"
            "4-8 Yrs\n"
            "₹ 18-28 LPA\n"
            "Posted: 2 days ago"
        )
        meta = naukri._card_meta("Senior DevOps Engineer", card)
        self.assertEqual(meta["company"], "Acme Technologies Pvt Ltd")
        self.assertEqual(meta["location"], "Hyderabad")
        self.assertEqual(meta["experience"], "4-8 Yrs")
        self.assertEqual(meta["posted_at"], date.today() - timedelta(days=2))
        self.assertEqual(meta["work_mode"], "unknown")
        self.assertIn("18", meta["salary"])

    def test_card_meta_flags_remote(self):
        meta = naukri._card_meta(
            "Platform Engineer", "Platform Engineer\nBeta Ltd\nRemote\n2-5 Yrs"
        )
        self.assertEqual(meta["location"], "Remote")
        self.assertEqual(meta["work_mode"], "remote")

    def test_job_from_card_builds_a_job(self):
        source = naukri.NaukriSource(FakeConfig())
        job = source._job_from_card(
            {
                "href": "https://www.naukri.com/job-listings-devops-engineer-acme-hyderabad-4-to-8-years-241126900123",
                "title": "DevOps Engineer",
                "card": "DevOps Engineer\nAcme\nHyderabad\n4-8 Yrs",
            }
        )
        self.assertIsNotNone(job)
        self.assertEqual(job.title, "DevOps Engineer")
        self.assertEqual(job.company, "Acme")
        self.assertEqual(job.external_id, "241126900123")
        self.assertEqual(job.work_mode, "unknown")


class _FakePage:
    def __init__(self, user_agent: str = "Mozilla/5.0 HeadlessChrome/131.0 Safari/537.36"):
        self.user_agent = user_agent
        self.scripts: list[str] = []
        self.headers: dict = {}

    def add_init_script(self, script):
        self.scripts.append(script)

    def evaluate(self, expression):
        return self.user_agent

    def set_extra_http_headers(self, headers):
        self.headers.update(headers)


class NaukriFingerprintTests(unittest.TestCase):
    """Akamai answers a headless browser with "Access Denied"; these are the masks."""

    def test_webdriver_flag_is_hidden_either_way(self):
        for headless in (True, False):
            page = _FakePage()
            naukri._mask_fingerprint(page, headless=headless)
            self.assertTrue(
                any("webdriver" in script for script in page.scripts), headless
            )

    def test_headless_user_agent_is_replaced(self):
        page = _FakePage()
        naukri._mask_fingerprint(page, headless=True)
        self.assertNotIn("Headless", page.headers["User-Agent"])

    def test_headed_browser_keeps_its_own_agent(self):
        page = _FakePage(user_agent="Mozilla/5.0 Chrome/131.0 Safari/537.36")
        naukri._mask_fingerprint(page, headless=False)
        self.assertEqual(page.headers, {})


class NaukriBlockTests(unittest.TestCase):
    """Akamai's block page must be told apart from an empty result page."""

    BLOCK_PAGE = (
        "Access Denied You don't have permission to access "
        '"http://www.naukri.com/devops-engineer-jobs-in-hyderabad" on this server. '
        "Reference #18.15361ab8.1795860292.1da23f01 https://errors.edgesuite.net/18.1"
    )

    def test_akamai_page_is_recognised(self):
        self.assertTrue(naukri._looks_blocked(self.BLOCK_PAGE))

    def test_end_of_results_is_not_a_block(self):
        self.assertFalse(naukri._looks_blocked("No jobs found for this search."))
        self.assertFalse(naukri._looks_blocked(""))

    def test_enrich_skips_in_api_mode_or_zero_cap(self):
        job = naukri.Job(source="naukri", title="DevOps Engineer", company="Acme")
        api_source = naukri.NaukriSource(FakeConfig(sources={"naukri": {"mode": "api"}}))
        api_source.enrich([job])
        self.assertEqual(job.description, "")

        zero_source = naukri.NaukriSource(FakeConfig(sources={"naukri": {"mode": "browser", "max_detail_fetches": 0}}))
        zero_source.enrich([job])
        self.assertEqual(job.description, "")


if __name__ == "__main__":
    unittest.main()
