from __future__ import annotations

from copy import deepcopy
import unittest
from datetime import date, timedelta

from jobscraper.config import Config, load_config
from jobscraper.models import Job
from jobscraper.scoring import score_job


def _regional_cfg(base: Config, **work_mode_overrides) -> Config:
    data = deepcopy(base.data)
    data["search"]["work_mode"].update(work_mode_overrides)
    return Config(data, base.path)


class ScoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config("config.yaml")
        cls.india_cfg = _regional_cfg(
            cls.cfg,
            home_countries=["india"],
            hybrid_cities=["hyderabad"],
            allow_onsite=False,
        )
        cls.us_cfg = _regional_cfg(
            cls.cfg,
            home_countries=["united states"],
            hybrid_cities=["austin"],
            allow_onsite=False,
        )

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
        job = score_job(self.make_job(), self.india_cfg)
        self.assertEqual(job.excluded, "")
        self.assertGreaterEqual(job.score, 70)
        self.assertIn("kubernetes", job.matched_skills)

    def test_us_remote_is_allowed_globally_and_excluded_when_india_locked(self):
        global_job = score_job(
            self.make_job(location="Remote - US", work_mode="remote", source="greenhouse"),
            self.cfg,
        )
        self.assertEqual(global_job.excluded, "")

        india_job = score_job(
            self.make_job(location="Remote - US", work_mode="remote", source="greenhouse"),
            self.india_cfg,
        )
        self.assertTrue(india_job.excluded)

    def test_us_config_allows_austin_and_excludes_india(self):
        austin_job = score_job(
            self.make_job(location="Austin, Texas, United States", work_mode="hybrid"),
            self.us_cfg,
        )
        self.assertEqual(austin_job.excluded, "")

        india_job = score_job(
            self.make_job(location="Hyderabad, India", work_mode="remote"),
            self.us_cfg,
        )
        self.assertTrue(india_job.excluded)

    def test_onsite_bengaluru_is_excluded(self):
        job = score_job(
            self.make_job(location="Bengaluru, India", work_mode="onsite"), self.india_cfg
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
        # A remote role listed against another city in home_countries is allowed.
        job = score_job(
            self.make_job(
                location="Bengaluru, India",
                work_mode="remote",
                description="Fully remote team. Kubernetes, Terraform and Azure.",
            ),
            self.india_cfg,
        )
        self.assertEqual(job.excluded, "")

    def test_named_city_hybrid_outside_hyderabad_is_excluded(self):
        job = score_job(
            self.make_job(location="Bengaluru, India", work_mode="hybrid"), self.india_cfg
        )
        self.assertTrue(job.excluded)

    def test_remote_india_role_is_allowed(self):
        job = score_job(
            self.make_job(location="India", work_mode="remote"), self.india_cfg
        )
        self.assertEqual(job.excluded, "")

    def test_remote_label_with_us_only_description_is_excluded(self):
        job = score_job(
            self.make_job(
                location="Remote",
                work_mode="remote",
                description=(
                    "Location: Remote - US. This position must be performed from within "
                    "the United States. Kubernetes, Terraform and AWS."
                ),
            ),
            self.india_cfg,
        )
        self.assertTrue(job.excluded)

    def test_anywhere_label_with_uk_work_auth_is_excluded(self):
        job = score_job(
            self.make_job(
                location="Anywhere",
                work_mode="remote",
                description="Must be authorized to work in the United Kingdom. Kubernetes, AWS.",
            ),
            self.india_cfg,
        )
        self.assertTrue(job.excluded)

    def test_remote_with_india_and_us_co_listed_is_allowed(self):
        job = score_job(
            self.make_job(
                location="Remote",
                work_mode="remote",
                description="Remote - US / India. Kubernetes, Terraform, Azure, AWS.",
            ),
            self.india_cfg,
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

    def test_prefilter_drops_out_of_range_required_years(self):
        from jobscraper.pipeline import prefilter

        cfg_data = deepcopy(self.cfg.data)
        cfg_data["profile"]["seniority_min_years"] = 4
        cfg_data["profile"]["seniority_max_years"] = 7
        cfg = Config(cfg_data, self.cfg.path)
        self.assertFalse(prefilter(self.make_job(required_years=8), cfg))
        self.assertFalse(prefilter(self.make_job(required_years=2), cfg))
        self.assertTrue(prefilter(self.make_job(required_years=6), cfg))

    def test_ats_posting_within_ats_window_is_kept(self):
        from jobscraper.pipeline import prefilter

        ats_recent = self.make_job(source="greenhouse", posted_at=date.today() - timedelta(days=14))
        board_stale = self.make_job(source="linkedin", posted_at=date.today() - timedelta(days=14))
        self.assertTrue(prefilter(ats_recent, self.cfg))
        self.assertFalse(prefilter(board_stale, self.cfg))

    def test_excluded_company_substring_is_dropped(self):
        from jobscraper.pipeline import prefilter

        cfg_data = deepcopy(self.cfg.data)
        cfg_data["search"]["exclude_companies"] = ["infosys", "epam"]
        cfg = Config(cfg_data, self.cfg.path)
        self.assertFalse(prefilter(self.make_job(company="Infosys Limited"), cfg))
        self.assertFalse(prefilter(self.make_job(company="Epam Systems"), cfg))

    def test_http_404_is_not_retried(self):
        from unittest.mock import MagicMock, patch
        import requests
        from jobscraper import util

        resp = MagicMock()
        resp.status_code = 404
        resp.raise_for_status.side_effect = requests.HTTPError("404 Not Found", response=resp)
        session = MagicMock()
        session.request.return_value = resp

        with patch("jobscraper.util.time.sleep") as sleep_mock:
            with self.assertRaises(requests.HTTPError):
                util.request("GET", "https://example.com/missing", retries=3, session=session)

        self.assertEqual(session.request.call_count, 1)
        sleep_mock.assert_not_called()

    def test_config_local_override_applies_only_when_include_local_is_true(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config.yaml").write_text(
                "profile:\n  name: Template\nsearch:\n  max_age_days: 7\nsources: {}\n",
                encoding="utf-8",
            )
            (root / "config.local.yaml").write_text(
                "profile:\n  name: Local User\n",
                encoding="utf-8",
            )
            base_cfg = load_config(root / "config.yaml")
            local_cfg = load_config(root / "config.yaml", include_local=True)
        self.assertEqual(base_cfg["profile"]["name"], "Template")
        self.assertEqual(local_cfg["profile"]["name"], "Local User")
        self.assertEqual(local_cfg["search"]["max_age_days"], 7)


if __name__ == "__main__":
    unittest.main()
