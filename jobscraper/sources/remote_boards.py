from __future__ import annotations

import logging
import os
import xml.etree.ElementTree as ET

from .. import util
from ..models import Job
from ..normalize import as_text, clean_space, extract_salary, parse_date, strip_html
from .base import BaseSource

log = logging.getLogger(__name__)

# These boards publish a free, unauthenticated feed of remote-only jobs.
# They widen the "remote from anywhere" side of the search, which is the part
# ATS boards and LinkedIn cover worst. Himalayas also supports keyword search.


def _response_items(data) -> list:
    """Pull the job array out of a browse/search envelope, tolerating a bare list."""
    if isinstance(data, dict):
        items = data.get("jobs")
        if isinstance(items, list):
            return items
    if isinstance(data, list):
        return data
    return []


def _money(low, high, currency: str = "USD") -> str:
    def fmt(value) -> str:
        try:
            return f"{int(float(value)):,}"
        except (TypeError, ValueError):
            return ""

    low_text, high_text = fmt(low), fmt(high)
    if low_text and high_text:
        return f"{currency} {low_text} - {high_text}"
    if low_text:
        return f"{currency} {low_text}+"
    return ""


class RemoteOKSource(BaseSource):
    name = "remoteok"

    def fetch(self) -> list[Job]:
        data = util.get_json("https://remoteok.com/api", timeout=30)
        if not isinstance(data, list):
            return []

        jobs: list[Job] = []
        for item in data:
            if not isinstance(item, dict) or not item.get("id"):
                continue  # the first element is a legal notice
            title = clean_space(item.get("position") or item.get("title"))
            if not title:
                continue

            tags = [str(tag) for tag in (item.get("tags") or []) if tag]
            description = clean_space(
                strip_html(item.get("description", "")) + " " + " ".join(tags)
            )

            jobs.append(
                Job(
                    source=self.name,
                    external_id=str(item.get("id")),
                    title=title,
                    company=clean_space(item.get("company")),
                    location=clean_space(item.get("location")) or "Remote",
                    url=str(item.get("url") or item.get("apply_url") or ""),
                    description=description,
                    posted_at=parse_date(item.get("date") or item.get("epoch")),
                    salary=_money(item.get("salary_min"), item.get("salary_max")),
                    work_mode="remote",
                    tags=tags,
                )
            )
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} remote jobs"
        return self._cap(jobs)


class RemotiveSource(BaseSource):
    name = "remotive"

    def fetch(self) -> list[Job]:
        limit = int((self.cfg.section("sources").get("remotive") or {}).get("limit", 200))
        data = util.get_json(
            "https://remotive.com/api/remote-jobs",
            params={"limit": limit},
            timeout=30,
        )
        items = data.get("jobs") if isinstance(data, dict) else None
        if not items:
            return []

        jobs: list[Job] = []
        for item in items:
            title = clean_space(item.get("title"))
            if not title:
                continue
            tags = item.get("tags") or []
            if isinstance(tags, str):
                tags = [part.strip() for part in tags.split(",") if part.strip()]

            description = clean_space(
                strip_html(item.get("description", "")) + " " + " ".join(map(str, tags))
            )

            jobs.append(
                Job(
                    source=self.name,
                    external_id=str(item.get("id") or item.get("url") or ""),
                    title=title,
                    company=clean_space(item.get("company_name")),
                    location=clean_space(item.get("candidate_required_location")) or "Remote",
                    url=str(item.get("url") or ""),
                    description=description,
                    posted_at=parse_date(item.get("publication_date")),
                    salary=extract_salary(str(item.get("salary") or "")),
                    work_mode="remote",
                    tags=[str(tag) for tag in tags],
                    raw={"job_type": item.get("job_type")},
                )
            )
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} remote jobs"
        return self._cap(jobs)


class JobicySource(BaseSource):
    name = "jobicy"

    def fetch(self) -> list[Job]:
        count = int((self.cfg.section("sources").get("jobicy") or {}).get("count", 50))
        data = util.get_json(
            "https://jobicy.com/api/v2/remote-jobs",
            params={"count": count, "geo": "anywhere"},
            timeout=30,
        )
        items = data.get("jobs") if isinstance(data, dict) else None
        if not items:
            return []

        jobs: list[Job] = []
        for item in items:
            title = clean_space(item.get("jobTitle"))
            if not title:
                continue

            industry = [str(item.get("jobIndustry") or "")]
            description = clean_space(
                strip_html(item.get("jobDescription", ""))
                + " "
                + " ".join(industry)
                + " "
                + str(item.get("jobExcerpt") or "")
            )
            salary = _money(
                item.get("annualSalaryMin"),
                item.get("annualSalaryMax"),
                str(item.get("salaryCurrency") or "USD"),
            )

            jobs.append(
                Job(
                    source=self.name,
                    external_id=str(item.get("id") or item.get("url") or ""),
                    title=title,
                    company=clean_space(item.get("companyName")),
                    location=clean_space(item.get("jobGeo")) or "Remote",
                    url=str(item.get("url") or ""),
                    description=description,
                    posted_at=parse_date(item.get("pubDate")),
                    salary=salary,
                    work_mode="remote",
                    tags=[tag for tag in industry if tag],
                    raw={"job_level": item.get("jobLevel")},
                )
            )
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} remote jobs"
        return self._cap(jobs)


class WeWorkRemotelySource(BaseSource):
    name = "weworkremotely"

    FEEDS = [
        "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
        "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    ]

    def validate(self) -> list[str]:
        results = []
        for feed in self.FEEDS:
            try:
                text = util.get_text(feed, timeout=20, retries=1)
                count = text.count("<item>")
                results.append(f"OK — {count} items from {feed.rsplit('/', 1)[-1]}")
            except Exception as error:
                results.append(f"FAIL — {util.truncate(error, 120)}")
        return results

    def fetch(self) -> list[Job]:
        settings = self.cfg.section("sources").get("weworkremotely") or {}
        feeds = self.FEEDS[: int(settings.get("max_feeds", len(self.FEEDS)))]

        jobs: list[Job] = []
        seen: set[str] = set()

        for feed in feeds:
            try:
                text = util.get_text(feed, timeout=30)
            except Exception as error:
                self._note_failure(feed.rsplit("/", 1)[-1], error)
                continue

            try:
                root = ET.fromstring(text)
            except ET.ParseError as error:
                self._note_failure(feed.rsplit("/", 1)[-1], error)
                continue

            for item in root.iter("item"):
                raw_title = clean_space(item.findtext("title"))
                link = clean_space(item.findtext("link"))
                if not raw_title or not link or link in seen:
                    continue
                seen.add(link)

                # WWR puts "Company: Job title" in the title element.
                if ":" in raw_title:
                    company, title = raw_title.split(":", 1)
                else:
                    company, title = "", raw_title
                title = clean_space(title)
                if not title:
                    continue

                region = clean_space(item.findtext("region"))
                description = clean_space(strip_html(item.findtext("description") or ""))

                jobs.append(
                    Job(
                        source=self.name,
                        external_id=link.rsplit("/", 1)[-1],
                        title=title,
                        company=clean_space(company),
                        location=region or "Remote",
                        url=link,
                        description=description,
                        posted_at=parse_date(item.findtext("pubDate")),
                        work_mode="remote",
                    )
                )
                if self.limit and len(jobs) >= self.limit:
                    break
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} remote jobs from {len(feeds)} feeds"
        if self.failed_list:
            self.message += f"; failed: {', '.join(self.failed_list[:3])}"
        return self._cap(jobs)


class HimalayasSource(BaseSource):
    """Himalayas' free, keyless remote-jobs JSON API.

    Unlike the four feed boards above, Himalayas supports keyword search, so
    the sweep follows `search.keywords` instead of downloading the whole
    (heavily paginated, 20-per-page) feed. Listings are remote-only by
    definition. `locationRestrictions` names the countries a posting is open
    to; an empty list means worldwide, which is exactly the distinction the
    scorer already draws.

    A free key from https://himalayas.app/signup/developer raises the rate
    limit. Put it in `sources.himalayas.api_key` or the HIMALAYAS_API_KEY
    environment variable; without it the shared keyless allowance applies.
    """

    name = "himalayas"
    ENDPOINT = "https://himalayas.app/jobs/api/search"

    def _settings(self) -> dict:
        return self.cfg.section("sources").get("himalayas", {}) or {}

    def _headers(self) -> dict:
        key = str(
            self._settings().get("api_key") or os.environ.get("HIMALAYAS_API_KEY") or ""
        ).strip()
        headers = {
            "Accept": "application/json",
            "Referer": "https://himalayas.app/jobs",
            "User-Agent": util.USER_AGENT,
        }
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _terms(self) -> list[str]:
        settings = self._settings()
        keywords = [
            str(term).strip()
            for term in self.cfg.section("search").get("keywords", [])
            if str(term).strip()
        ]
        return keywords[: int(settings.get("max_queries", 8))]

    def validate(self) -> list[str]:
        try:
            data = util.get_json(
                self.ENDPOINT,
                params={"q": "devops engineer", "sort": "recent", "page": 1},
                headers=self._headers(),
                timeout=20,
                retries=1,
            )
        except Exception as error:
            return [f"FAIL — {util.truncate(error, 160)}"]

        items = _response_items(data)
        total = data.get("totalCount") if isinstance(data, dict) else None
        return [
            f"OK — {len(items)} jobs returned for 'devops engineer'"
            + (f" (total reported ~{total})" if total else "")
        ]

    def fetch(self) -> list[Job]:
        settings = self._settings()
        runtime = self.cfg.section("runtime")
        max_pages = max(1, int(settings.get("max_pages", 1)))
        delay = float(settings.get("request_delay", 1.5))
        timeout = int(runtime.get("request_timeout", 30))

        jobs: list[Job] = []
        seen: set[str] = set()
        requests_made = 0

        for term in self._terms():
            for page in range(1, max_pages + 1):
                try:
                    data = util.get_json(
                        self.ENDPOINT,
                        params={"q": term, "sort": "recent", "page": page},
                        headers=self._headers(),
                        timeout=timeout,
                    )
                except Exception as error:
                    self._note_failure(term, error)
                    break

                requests_made += 1
                items = _response_items(data)
                if not items:
                    break

                for item in items:
                    job = self._parse(item)
                    if job is None or job.external_id in seen:
                        continue
                    seen.add(job.external_id)
                    jobs.append(job)
                    if self.limit and len(jobs) >= self.limit:
                        break

                util.polite_sleep(delay)
                if len(items) < 20:
                    break  # the API caps a page at 20 jobs
                if self.limit and len(jobs) >= self.limit:
                    break
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} jobs from {requests_made} searches"
        if self.failed_list:
            self.message += f"; errors: {', '.join(self.failed_list[:4])}"
        return jobs

    def _parse(self, item: dict) -> Job | None:
        if not isinstance(item, dict):
            return None

        title = clean_space(item.get("title"))
        if not title:
            return None

        restrictions = item.get("locationRestrictions") or []
        if isinstance(restrictions, str):
            restrictions = [restrictions]
        countries = [as_text(part) for part in restrictions if as_text(part)]
        # Keep the raw country names: the scorer reads "India"/"worldwide" and
        # rejects a named foreign country. Prefixing "Remote (" here would
        # make every restriction look like an unqualified remote role.
        location = ", ".join(countries) if countries else "Remote (Worldwide)"

        categories = [as_text(part) for part in (item.get("categories") or []) if as_text(part)]
        seniority = [as_text(part) for part in (item.get("seniority") or []) if as_text(part)]

        description = clean_space(
            strip_html(item.get("description", ""))
            + " "
            + clean_space(item.get("excerpt"))
            + " "
            + " ".join(categories)
        )

        salary = _money(
            item.get("minSalary"),
            item.get("maxSalary"),
            str(item.get("currency") or "USD"),
        )
        period = str(item.get("salaryPeriod") or "annual").lower()
        if salary and period not in {"annual", "yearly", ""}:
            salary = f"{salary} / {period}"

        guid = clean_space(item.get("guid")) or clean_space(item.get("applicationLink"))
        return Job(
            source=self.name,
            external_id=guid,
            title=title,
            company=clean_space(item.get("companyName")),
            location=location,
            url=clean_space(item.get("applicationLink")),
            description=description,
            posted_at=parse_date(item.get("pubDate")),
            salary=salary,
            work_mode="remote",
            tags=categories + seniority,
            raw={
                "employment_type": item.get("employmentType"),
                "timezones": item.get("timezoneRestrictions"),
            },
        )
