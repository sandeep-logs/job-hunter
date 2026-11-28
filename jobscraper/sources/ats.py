from __future__ import annotations

import logging
from typing import Any

from .. import util
from ..models import Job
from ..normalize import clean_space, extract_salary, parse_date, strip_html
from .base import BaseSource

log = logging.getLogger(__name__)

DISPLAY_NAMES = {
    "dbtlabs": "dbt Labs",
    "weightsandbiases": "Weights & Biases",
    "scaleai": "Scale AI",
    "anysphere": "Anysphere",
    "hashicorp": "HashiCorp",
    "smartrecruiters": "SmartRecruiters",
    "posthog": "PostHog",
    "elevenlabs": "ElevenLabs",
    "razorpay": "Razorpay",
}

WORK_MODE_MAP = {
    "remote": "remote",
    "hybrid": "hybrid",
    "onsite": "onsite",
    "on-site": "onsite",
    "on site": "onsite",
    "office": "onsite",
}


def display_name(token: str) -> str:
    return DISPLAY_NAMES.get(token, token.replace("-", " ").replace("_", " ").title())


class _ATSSource(BaseSource):
    token_key = "companies"
    endpoint = ""

    @property
    def companies(self) -> list[str]:
        section = self.cfg.section("sources").get(self.name, {}) or {}
        return [str(c) for c in section.get(self.token_key, []) if str(c).strip()]

    def _companies_message(self, ok: int, total: int) -> None:
        if not self.failed_list:
            self.message = f"{ok}/{total} companies returned data"
        else:
            self.message = (
                f"{ok}/{total} companies returned data; failed: "
                + ", ".join(self.failed_list[:8])
            )

    def validate(self) -> list[str]:
        results: list[str] = []
        for token in self.companies:
            try:
                util.get_json(self.validate_url(token), timeout=15, retries=1)
                results.append(f"{self.name}/{token}: OK")
            except Exception as error:
                results.append(f"{self.name}/{token}: FAIL ({util.truncate(error, 70)})")
        return results

    def validate_url(self, token: str) -> str:
        raise NotImplementedError


class GreenhouseSource(_ATSSource):
    name = "greenhouse"

    def _url(self, token: str) -> str:
        return f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs"

    def validate_url(self, token: str) -> str:
        return self._url(token)

    def fetch(self) -> list[Job]:
        jobs: list[Job] = []
        companies = self.companies
        ok = 0
        for index, token in enumerate(companies, 1):
            self._progress(index, len(companies), token)
            try:
                data = util.get_json(
                    self._url(token),
                    params={"content": "true"},
                    timeout=int(self.cfg.section("runtime").get("request_timeout", 30)),
                )
            except Exception as error:
                self._note_failure(token, error)
                continue
            ok += 1
            for item in data.get("jobs", []) or []:
                title = clean_space(item.get("title"))
                if not title:
                    continue
                content = item.get("content") or ""
                metadata = item.get("metadata") or []
                tags = [str(m.get("value", "")) for m in metadata if m.get("value")]
                location = (item.get("location") or {}).get("name") or ""
                job = Job(
                    source=self.name,
                    external_id=str(item.get("id", "")),
                    title=title,
                    company=display_name(token),
                    location=location,
                    url=item.get("absolute_url", "") or "",
                    description=clean_space(strip_html(content) + " " + " ".join(tags)),
                    posted_at=parse_date(item.get("updated_at") or item.get("first_published")),
                    salary=extract_salary(content),
                    raw={"token": token},
                )
                jobs.append(job)
                if self.limit and len(jobs) >= self.limit:
                    break
            util.polite_sleep(0.25)
            if self.limit and len(jobs) >= self.limit:
                break
        self._companies_message(ok, len(companies))
        return self._cap(jobs)


class LeverSource(_ATSSource):
    name = "lever"

    def _url(self, token: str) -> str:
        return f"https://api.lever.co/v0/postings/{token}"

    def validate_url(self, token: str) -> str:
        return self._url(token)

    def fetch(self) -> list[Job]:
        jobs: list[Job] = []
        companies = self.companies
        ok = 0
        for index, token in enumerate(companies, 1):
            self._progress(index, len(companies), token)
            try:
                data = util.get_json(
                    self._url(token),
                    params={"mode": "json"},
                    timeout=int(self.cfg.section("runtime").get("request_timeout", 30)),
                )
            except Exception as error:
                self._note_failure(token, error)
                continue
            ok += 1
            if not isinstance(data, list):
                continue
            for item in data:
                title = clean_space(item.get("text"))
                if not title:
                    continue
                categories = item.get("categories") or {}
                lists = item.get("lists") or []
                list_text = " ".join(
                    f"{entry.get('text', '')} {strip_html(entry.get('content', ''))}"
                    for entry in lists
                )
                description = clean_space(
                    (item.get("descriptionPlain") or strip_html(item.get("description", "")))
                    + " "
                    + list_text
                )
                job = Job(
                    source=self.name,
                    external_id=str(item.get("id", "")),
                    title=title,
                    company=display_name(token),
                    location=categories.get("location") or "",
                    url=item.get("hostedUrl") or item.get("applyUrl") or "",
                    description=description,
                    posted_at=parse_date(item.get("createdAt")),
                    salary=extract_salary(description),
                    tags=[str(categories.get("team", "")), str(categories.get("commitment", ""))],
                    raw={"token": token},
                )
                jobs.append(job)
                if self.limit and len(jobs) >= self.limit:
                    break
            util.polite_sleep(0.25)
            if self.limit and len(jobs) >= self.limit:
                break
        self._companies_message(ok, len(companies))
        return self._cap(jobs)


class AshbySource(_ATSSource):
    name = "ashby"

    def _url(self, token: str) -> str:
        return f"https://api.ashbyhq.com/posting-api/job-board/{token}"

    def validate_url(self, token: str) -> str:
        return self._url(token)

    def fetch(self) -> list[Job]:
        jobs: list[Job] = []
        companies = self.companies
        ok = 0
        for index, token in enumerate(companies, 1):
            self._progress(index, len(companies), token)
            try:
                data = util.get_json(
                    self._url(token),
                    params={"includeCompensation": "true"},
                    timeout=int(self.cfg.section("runtime").get("request_timeout", 30)),
                )
            except Exception as error:
                self._note_failure(token, error)
                continue
            ok += 1
            for item in data.get("jobs", []) or []:
                if item.get("isListed") is False:
                    continue
                title = clean_space(item.get("title"))
                if not title:
                    continue
                description = clean_space(
                    (item.get("descriptionPlain") or strip_html(item.get("descriptionHtml", "")))
                    + " "
                    + str(item.get("department", ""))
                    + " "
                    + str(item.get("team", ""))
                )
                workplace = str(item.get("workplaceType", "")).lower()
                job = Job(
                    source=self.name,
                    external_id=str(item.get("id", "")),
                    title=title,
                    company=display_name(token),
                    location=item.get("location") or "",
                    url=item.get("jobUrl") or item.get("applyUrl") or "",
                    description=description,
                    posted_at=parse_date(item.get("publishedAt") or item.get("updatedAt")),
                    work_mode=WORK_MODE_MAP.get(workplace, "unknown"),
                    salary=extract_salary(description),
                    tags=[str(item.get("department", "")), str(item.get("team", ""))],
                    raw={"token": token, "workplaceType": workplace},
                )
                jobs.append(job)
                if self.limit and len(jobs) >= self.limit:
                    break
            util.polite_sleep(0.25)
            if self.limit and len(jobs) >= self.limit:
                break
        self._companies_message(ok, len(companies))
        return self._cap(jobs)


class SmartRecruitersSource(_ATSSource):
    name = "smartrecruiters"

    def _url(self, token: str) -> str:
        return f"https://api.smartrecruiters.com/v1/companies/{token}/postings"

    def validate_url(self, token: str) -> str:
        return self._url(token)

    def fetch(self) -> list[Job]:
        jobs: list[Job] = []
        companies = self.companies
        ok = 0
        for index, token in enumerate(companies, 1):
            self._progress(index, len(companies), token)
            try:
                data = util.get_json(
                    self._url(token),
                    params={"limit": 100},
                    timeout=int(self.cfg.section("runtime").get("request_timeout", 30)),
                )
            except Exception as error:
                self._note_failure(token, error)
                continue
            ok += 1
            for item in data.get("content", []) or []:
                title = clean_space(item.get("name"))
                if not title:
                    continue
                location = item.get("location") or {}
                parts = [location.get("city"), location.get("region"), location.get("country")]
                location_text = ", ".join(str(p) for p in parts if p)
                work_mode = "remote" if location.get("remote") else "unknown"
                company = (item.get("company") or {}).get("name") or display_name(token)
                job = Job(
                    source=self.name,
                    external_id=str(item.get("id", "")),
                    title=title,
                    company=company,
                    location=location_text,
                    url=f"https://jobs.smartrecruiters.com/{token}/{item.get('id', '')}",
                    description="",
                    posted_at=parse_date(item.get("releasedDate")),
                    work_mode=work_mode,
                    raw={"token": token},
                )
                jobs.append(job)
                if self.limit and len(jobs) >= self.limit:
                    break
            util.polite_sleep(0.25)
            if self.limit and len(jobs) >= self.limit:
                break
        self._companies_message(ok, len(companies))
        return self._cap(jobs)
