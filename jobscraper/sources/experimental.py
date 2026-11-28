from __future__ import annotations

import logging
import re
from urllib.parse import quote_plus, urljoin

from .. import util
from ..models import Job
from .base import BaseSource, node_attr, node_text, scrapling_get

log = logging.getLogger(__name__)


class GlassdoorSource(BaseSource):
    """Best-effort. Glassdoor sits behind Cloudflare and frequently changes markup."""

    name = "glassdoor"

    def _settings(self) -> dict:
        return self.cfg.section("sources").get("glassdoor", {}) or {}

    def fetch(self) -> list[Job]:
        settings = self._settings()
        search = self.cfg.section("search")
        keywords = [str(k) for k in search.get("keywords", [])][: int(settings.get("max_queries", 3))]
        max_pages = int(settings.get("max_pages", 1))
        delay = float(settings.get("request_delay", 4.0))

        jobs: list[Job] = []
        seen: set[str] = set()
        errors: list[str] = []

        for keyword in keywords:
            for page in range(max_pages):
                url = (
                    "https://www.glassdoor.co.in/Job/jobs.htm"
                    f"?sc.keyword={quote_plus(keyword)}&p={page + 1}"
                )
                try:
                    page_obj = scrapling_get(url, browser=True, solve_cloudflare=True)
                except Exception as error:
                    errors.append(util.truncate(error, 70))
                    break

                try:
                    cards = (
                        page_obj.css("li[data-test='jobListing']")
                        or page_obj.css("li.JobsList_jobListItem__wjTHv")
                        or []
                    )
                except Exception:
                    cards = []

                if not cards:
                    break

                added = 0
                for card in cards:
                    job = self._parse_card(card)
                    if job is None or job.external_id in seen:
                        continue
                    seen.add(job.external_id)
                    jobs.append(job)
                    added += 1
                    if self.limit and len(jobs) >= self.limit:
                        break

                util.polite_sleep(delay)
                if added == 0:
                    break
                if self.limit and len(jobs) >= self.limit:
                    break
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} jobs"
        if errors:
            self.failed_list.extend(errors[:3])
            self.message += f"; errors: {len(errors)}"
        return jobs

    def _parse_card(self, card) -> Job | None:
        title = node_text(
            card,
            "a[data-test='job-title']::text",
            "a.JobCard_jobTitle__GLyJ1::text",
            "a::text",
        )
        if not title:
            return None

        company = node_text(
            card,
            "[data-test='emp-name']::text",
            "span.EmployerProfile_compactEmployerName__LE242::text",
        )
        location = node_text(
            card,
            "[data-test='emp-location']::text",
            "div.JobCard_location__Ds1fM::text",
        )
        href = node_attr(card, "a[data-test='job-title']", "href") or node_attr(card, "a", "href")
        if not href:
            return None
        if href.startswith("/"):
            href = urljoin("https://www.glassdoor.co.in", href)

        match = re.search(r"(\d{6,})", href)
        external_id = match.group(1) if match else href

        return Job(
            source=self.name,
            external_id=external_id,
            title=title,
            company=company,
            location=location,
            url=href,
            description="",
        )


class WellfoundSource(BaseSource):
    """Best-effort. Wellfound's public pages are JS-rendered and change often."""

    name = "wellfound"

    def _settings(self) -> dict:
        return self.cfg.section("sources").get("wellfound", {}) or {}

    def fetch(self) -> list[Job]:
        settings = self._settings()
        search = self.cfg.section("search")
        keywords = [str(k) for k in search.get("keywords", [])][: int(settings.get("max_queries", 3))]
        delay = float(settings.get("request_delay", 4.0))

        jobs: list[Job] = []
        seen: set[str] = set()
        errors: list[str] = []

        for keyword in keywords:
            url = f"https://wellfound.com/jobs?query={quote_plus(keyword)}"
            try:
                page_obj = scrapling_get(url, browser=True)
            except Exception as error:
                errors.append(util.truncate(error, 70))
                continue

            try:
                cards = (
                    page_obj.css("div[data-test='JobSearchJobCard']")
                    or page_obj.css("div[data-test='job-card']")
                    or []
                )
            except Exception:
                cards = []

            if not cards:
                continue

            for card in cards:
                job = self._parse_card(card)
                if job is None or job.external_id in seen:
                    continue
                seen.add(job.external_id)
                jobs.append(job)
                if self.limit and len(jobs) >= self.limit:
                    break

            util.polite_sleep(delay)
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} jobs"
        if errors:
            self.failed_list.extend(errors[:3])
            self.message += f"; errors: {len(errors)}"
        return jobs

    def _parse_card(self, card) -> Job | None:
        title = node_text(
            card,
            "a[data-test='job-title']::text",
            "h2::text",
            "h3::text",
        )
        if not title:
            return None
        href = node_attr(card, "a[data-test='job-title']", "href") or node_attr(card, "a", "href")
        if not href:
            return None
        if href.startswith("/"):
            href = urljoin("https://wellfound.com", href)

        return Job(
            source=self.name,
            external_id=href,
            title=title,
            company=node_text(card, "[data-test='company-name']::text", "h4::text"),
            location=node_text(card, "[data-test='job-location']::text", "span::text"),
            url=href,
            description="",
        )


class UnsupportedSource(BaseSource):
    """A source that needs a logged-in session we deliberately don't automate."""

    def __init__(self, cfg, name: str, note: str, limit=None):
        super().__init__(cfg, limit)
        self.name = name
        self.note = note

    def fetch(self) -> list[Job]:
        raise RuntimeError(self.note)
