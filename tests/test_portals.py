from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import patch

from jobscraper import util
from jobscraper.sources import portals


class FakeConfig:
    def __init__(self, sources: dict | None = None):
        self.sources = sources or {}

    def section(self, key):
        if key == "sources":
            return self.sources
        if key == "runtime":
            return {"request_timeout": 30}
        return {}


class FakeAnchor:
    def __init__(self, text: str, href: str):
        self.text = text
        self.attrib = {"href": href}


class FakePage:
    def __init__(self, anchors):
        self.anchors = anchors

    def css(self, selector):
        return self.anchors if selector == "a" else []


class WorkdayEntryTests(unittest.TestCase):
    def test_full_entry(self):
        self.assertEqual(
            portals._parse_workday_entry("nvidia@wd5@NVIDIAExternalCareerSite"),
            ("nvidia", "wd5", "NVIDIAExternalCareerSite"),
        )

    def test_bare_tenant_defaults_to_wd1(self):
        self.assertEqual(portals._parse_workday_entry("acme"), ("acme", "wd1", "acme"))

    def test_bad_entry_raises(self):
        with self.assertRaises(ValueError):
            portals._parse_workday_entry("acme@wd5")

    def test_posting_becomes_a_job(self):
        source = portals.WorkdaySource(FakeConfig({"workday": {"companies": []}}))
        job = source._job_from_posting(
            {
                "title": "Senior DevSecOps Engineer",
                "externalPath": "/job/Remote/Senior-DevSecOps_R123",
                "locationsText": "Remote - India",
                "postedOn": "Posted Today",
                "bulletFields": ["R123"],
            },
            "nvidia",
            "wd5",
            "NVIDIAExternalCareerSite",
        )
        self.assertEqual(job.title, "Senior DevSecOps Engineer")
        self.assertEqual(job.company, "Nvidia")
        self.assertEqual(job.external_id, "R123")
        self.assertEqual(job.work_mode, "remote")
        self.assertEqual(job.posted_at, date.today())
        self.assertIn("NVIDIAExternalCareerSite/job/", job.url)

    def test_pagination_stops_at_total(self):
        cfg = FakeConfig(
            {"workday": {"companies": ["acme@wd1@Acme"], "max_per_company": 60}}
        )
        source = portals.WorkdaySource(cfg)
        page = {
            "total": 2,
            "jobPostings": [
                {"title": "Cloud Security Engineer", "externalPath": "/job/a", "locationsText": "Hyderabad"},
                {"title": "SRE", "externalPath": "/job/b", "locationsText": "Hyderabad"},
            ],
        }
        with patch.object(source, "_search", return_value=page) as search:
            jobs = source.fetch()
        self.assertEqual(len(jobs), 2)
        self.assertEqual(search.call_count, 1)
        self.assertIn("2 jobs from 1 Workday sites", source.message)


class LocationAndTitleTests(unittest.TestCase):
    def test_location_shapes(self):
        self.assertEqual(portals._location_text("Hyderabad, India"), "Hyderabad, India")
        self.assertEqual(
            portals._location_text({"location_str": "Remote - India"}), "Remote - India"
        )
        self.assertEqual(
            portals._location_text({"city": "Hyderabad", "country": "India"}),
            "Hyderabad, India",
        )
        self.assertEqual(
            portals._location_text([{"city": "Pune"}, {"city": "Hyderabad"}]),
            "Pune",
        )

    def test_navigation_labels_are_not_titles(self):
        self.assertEqual(portals._clean_anchor_title("Apply Now"), "")
        self.assertEqual(portals._clean_anchor_title("View job"), "")
        self.assertEqual(portals._clean_anchor_title("ab"), "")
        self.assertEqual(
            portals._clean_anchor_title("Senior Platform Engineer"),
            "Senior Platform Engineer",
        )

    def test_remote_detection(self):
        self.assertEqual(portals._work_mode("Remote - India"), "remote")
        self.assertEqual(portals._work_mode("Hyderabad"), "unknown")
        self.assertEqual(portals._work_mode("", True), "remote")


class WorkableTests(unittest.TestCase):
    def test_widget_feed_is_parsed(self):
        payload = {
            "name": "Preply",
            "jobs": [
                {
                    "title": "Security Engineer",
                    "shortcode": "ABC123",
                    "location": {"city": "Hyderabad", "country": "India"},
                    "description": "<p>Own our cloud security.</p>",
                    "requirements": "<p>Terraform, AWS</p>",
                    "telecommuting": True,
                    "published_on": "2026-11-20",
                }
            ],
        }
        cfg = FakeConfig({"workable": {"companies": ["preply"]}})
        source = portals.WorkableSource(cfg)
        with patch.object(util, "get_json", return_value=payload):
            jobs = source.fetch()

        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.company, "Preply")
        self.assertEqual(job.location, "Hyderabad, India")
        self.assertEqual(job.url, "https://apply.workable.com/preply/j/ABC123/")
        self.assertEqual(job.work_mode, "remote")
        self.assertEqual(job.posted_at, date(2026, 11, 20))
        self.assertIn("cloud security", job.description)

    def test_empty_list_says_so(self):
        source = portals.WorkableSource(FakeConfig({"workable": {"companies": []}}))
        self.assertEqual(source.fetch(), [])
        self.assertIn("no companies configured", source.message)


class RecruiteeTests(unittest.TestCase):
    def test_offers_are_parsed(self):
        payload = {
            "offers": [
                {
                    "id": 42,
                    "title": "DevOps Engineer",
                    "city": "Hyderabad",
                    "description": "<p>Kubernetes</p>",
                    "careers_url": "https://acme.recruitee.com/o/devops-engineer",
                    "published_at": "2026-11-25 10:00:00 UTC",
                    "remote": False,
                }
            ]
        }
        cfg = FakeConfig({"recruitee": {"companies": ["acme"]}})
        source = portals.RecruiteeSource(cfg)
        with patch.object(util, "get_json", return_value=payload):
            jobs = source.fetch()

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].title, "DevOps Engineer")
        self.assertEqual(jobs[0].external_id, "42")
        self.assertEqual(jobs[0].url, "https://acme.recruitee.com/o/devops-engineer")


class JazzHRTests(unittest.TestCase):
    def test_xml_export_is_parsed(self):
        xml = """<jobs>
          <job id="77">
            <title>Platform Engineer</title>
            <url>https://acme.applytojob.com/apply/abc/platform-engineer</url>
            <location>Hyderabad</location>
            <description><![CDATA[<p>Terraform and Kubernetes</p>]]></description>
          </job>
          <job id="78"><title>  </title><url>https://acme.applytojob.com/apply/def</url></job>
        </jobs>"""
        source = portals.JazzHRSource(FakeConfig({"jazzhr": {"companies": ["acme"]}}))
        jobs = source._from_xml(xml, "Acme")

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].title, "Platform Engineer")
        self.assertEqual(jobs[0].external_id, "77")
        self.assertEqual(jobs[0].location, "Hyderabad")
        self.assertIn("Kubernetes", jobs[0].description)


class AnchorJobsTests(unittest.TestCase):
    def test_only_job_links_survive(self):
        page = FakePage(
            [
                FakeAnchor("Apply Now", "/job/1"),
                FakeAnchor("Senior SRE", "/job/2"),
                FakeAnchor("Senior SRE", "/job/2"),
                FakeAnchor("Read more", "/about"),
                FakeAnchor("Security Architect", "/job/3"),
            ]
        )
        jobs = portals._anchor_jobs(page, "https://jobs.jobvite.com/acme/jobs", r"/job/", "Acme", "jobvite")
        self.assertEqual([job.title for job in jobs], ["Senior SRE", "Security Architect"])
        self.assertEqual(jobs[1].url, "https://jobs.jobvite.com/job/3")


if __name__ == "__main__":
    unittest.main()
