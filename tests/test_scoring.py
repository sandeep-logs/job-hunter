from __future__ import annotations

import unittest
from datetime import date, timedelta

from jobscraper.config import load_config
from jobscraper.models import Job
from jobscraper.scoring import score_job


class ScoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config("config.yaml")

    def make_job(self, **overrides) -> Job:
        values = {
            "source": "linkedin",
            "title": "Senior DevSecOps Engineer",
            "company": "Acme",
            "location": "Hyderabad, Telangana, India",
            "work_mode": "hybrid",
            "description": (
                "We run Kubernetes on Azure and AWS with Terraform, GitHub Actions, "
                "AKS and workload identity. You will own CI/CD, cloud security and "
                "supply chain security. Experience with AI agents and LLM platforms "
                "is a plus."
            ),
            "posted_at": date.today() - timedelta(days=1),
        }
        values.update(overrides)
        return Job(**values)

    def test_hybrid_hyderabad_scores_well(self):
        job = score_job(self.make_job(), self.cfg)
        self.assertEqual(job.excluded, "")
        self.assertGreaterEqual(job.score, 70)
        self.assertIn("kubernetes", job.matched_skills)

    def test_us_remote_is_excluded(self):
        job = score_job(
            self.make_job(location="Remote - US", work_mode="remote", source="greenhouse"),
            self.cfg,
        )
        self.assertTrue(job.excluded)

    def test_onsite_bengaluru_is_excluded(self):
        job = score_job(
            self.make_job(location="Bengaluru, India", work_mode="onsite"), self.cfg
        )
        self.assertTrue(job.excluded)

    def test_junior_is_excluded(self):
        job = score_job(self.make_job(title="Junior DevOps Engineer"), self.cfg)
        self.assertTrue(job.excluded)

    def test_ai_rich_role_gets_boost(self):
        plain = score_job(
            self.make_job(
                title="Platform Engineer",
                description="Kubernetes, Terraform, Azure, CI/CD and cloud security.",
            ),
            self.cfg,
        )
        ai = score_job(
            self.make_job(
                title="AI Platform Engineer",
                description=(
                    "Kubernetes, Terraform, Azure, CI/CD and cloud security for our "
                    "LLM platform, RAG pipelines and model serving infrastructure."
                ),
            ),
            self.cfg,
        )
        self.assertTrue(ai.ai_rich)
        self.assertGreater(ai.score, plain.score)

    def test_old_posting_is_excluded(self):
        job = score_job(
            self.make_job(posted_at=date.today() - timedelta(days=30)), self.cfg
        )
        self.assertTrue(job.excluded)

    def test_city_labelled_remote_is_allowed(self):
        # The candidate stays in Hyderabad, so a remote role listed against any
        # city is fine — he never has to move.
        job = score_job(
            self.make_job(
                location="Bengaluru, India",
                work_mode="remote",
                description="Fully remote team. Kubernetes, Terraform and Azure.",
            ),
            self.cfg,
        )
        self.assertEqual(job.excluded, "")

    def test_named_city_hybrid_outside_hyderabad_is_excluded(self):
        job = score_job(
            self.make_job(location="Bengaluru, India", work_mode="hybrid"), self.cfg
        )
        self.assertTrue(job.excluded)

    def test_remote_india_role_is_allowed(self):
        job = score_job(
            self.make_job(location="India", work_mode="remote"), self.cfg
        )
        self.assertEqual(job.excluded, "")


class PrefilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config("config.yaml")

    def make_job(self, **overrides) -> Job:
        values = {
            "source": "greenhouse",
            "title": "Senior DevSecOps Engineer",
            "company": "Acme",
            "location": "Hyderabad, Telangana, India",
            "posted_at": date.today() - timedelta(days=1),
        }
        values.update(overrides)
        return Job(**values)

    def test_ats_posting_older_than_window_is_dropped(self):
        from jobscraper.pipeline import prefilter

        stale = self.make_job(posted_at=date.today() - timedelta(days=60))
        self.assertFalse(prefilter(stale, self.cfg))
        self.assertTrue(prefilter(self.make_job(), self.cfg))


if __name__ == "__main__":
    unittest.main()
