from __future__ import annotations

import json
import logging
import re
import urllib.parse

from .. import util
from ..models import Job
from ..normalize import as_text, clean_space, extract_salary, parse_date, strip_html
from .base import BaseSource

log = logging.getLogger(__name__)

# The site migrated from hiring.cafe to hiringcafe.com; the old host 308s
# every path to the new one. Its search results are server-rendered: the
# search page embeds the whole result set in __NEXT_DATA__, so there is no
# authenticated API call to make. `?searchState=<json>&page=N` drives it, the
# same parameters the site's own UI uses.
BASE_URL = "https://hiringcafe.com"
NEXT_DATA = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S
)

# India + "anywhere in the world" expansion. This is the location object the
# site itself attaches to a first-time visitor, and it yields India-eligible
# and worldwide-remote roles while excluding jobs tied to one foreign country.
INDIA_LOCATION = [
    {
        "formatted_address": "India",
        "types": ["country"],
        "geometry": {"location": {"lat": 0, "lon": 0}},
        "id": "user_country",
        "address_components": [
            {"long_name": "India", "short_name": "IN", "types": ["country"]}
        ],
        "options": {"flexible_regions": ["anywhere_in_continent", "anywhere_in_world"]},
    }
]


def _page_props(html: str) -> dict | None:
    """Return the Next.js pageProps blob carrying the search results."""
    match = NEXT_DATA.search(html or "")
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    props = (data.get("props") or {}).get("pageProps")
    return props if isinstance(props, dict) else None


def _salary(low, high, currency: str = "USD") -> str:
    def fmt(value) -> str:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return ""
        if number <= 0:
            return ""
        return f"{int(number):,}"

    low_text, high_text = fmt(low), fmt(high)
    if low_text and high_text:
        return f"{currency} {low_text} - {high_text}"
    if low_text:
        return f"{currency} {low_text}+"
    if high_text:
        return f"{currency} up to {high_text}"
    return ""


class HiringCafeSource(BaseSource):
    """HiringCafe's server-rendered job search.

    HiringCafe has no published API. Its search page renders the full result
    set into `__NEXT_DATA__`, which the adapter reads with a browser-like
    request (Scrapling's curl_cffi client, falling back to plain requests).
    Cloudflare fronts the site, so a 403 is reported as a failed source and
    the rest of the run continues.

    The payload lives under `v5_processed_job_data`; `job_information` now
    carries only the title. Location is `formatted_workplace_location`, a
    readable "City, State, Country" string the scorer already understands.
    """

    name = "hiringcafe"

    def _settings(self) -> dict:
        return self.cfg.section("sources").get("hiringcafe", {}) or {}

    def _terms(self) -> list[str]:
        settings = self._settings()
        keywords = [
            str(term).strip()
            for term in self.cfg.section("search").get("keywords", [])
            if str(term).strip()
        ]
        return keywords[: int(settings.get("max_queries", 6))]

    def _state(self, term: str) -> dict:
        settings = self._settings()
        return {
            "searchQuery": term,
            "sortBy": "date",  # only "date" actually orders by publish date
            "locations": settings.get("locations") or [],
            "workplaceTypes": settings.get("workplace_types") or ["Remote"],
            "commitmentTypes": settings.get("commitment_types") or ["Full Time"],
            "seniorityLevel": settings.get("seniority_levels")
            or ["Mid Level", "Senior Level"],
            "dateFetchedPastNDays": int(settings.get("date_fetched_days", 7)),
        }

    def _url(self, term: str, page: int, *, classic: bool = False) -> str:
        state = urllib.parse.quote(json.dumps(self._state(term)))
        prefix = f"{BASE_URL}/classic" if classic else BASE_URL
        return f"{prefix}/?searchState={state}&page={page}" if not classic else f"{prefix}?searchState={state}&page={page}"

    def _fetch_url_html(self, url: str, timeout: int) -> tuple[int, str]:
        try:
            from scrapling.fetchers import Fetcher

            response = Fetcher.get(
                url, impersonate="chrome", timeout=timeout, retries=2
            )
            status = int(getattr(response, "status", 200) or 200)
            body = getattr(response, "body", b"") or b""
            html = (
                body.decode("utf-8", "ignore")
                if isinstance(body, (bytes, bytearray))
                else str(body)
            )
            return status, html
        except Exception as error:  # scrapling missing or the request blew up
            log.debug("hiringcafe: scrapling GET failed (%s); using requests", error)
            html = util.get_text(
                url,
                headers={"Accept-Language": "en-US,en;q=0.9"},
                timeout=timeout,
                retries=2,
            )
            return 200, html

    def _get_html(self, url: str, timeout: int) -> str:
        status, html = self._fetch_url_html(url, timeout)
        if status == 403 and "/classic?" not in url:
            classic_url = url.replace(f"{BASE_URL}/?", f"{BASE_URL}/classic?", 1)
            status, html = self._fetch_url_html(classic_url, timeout)

        if status in (403, 429, 503):
            raise RuntimeError(f"HTTP {status} — Cloudflare/bot check on hiringcafe.com")
        if status >= 400:
            raise RuntimeError(f"HTTP {status} from hiringcafe.com")
        return html

    def _page(self, term: str, page: int, timeout: int) -> dict:
        props = _page_props(self._get_html(self._url(term, page), timeout))
        if props is None:
            raise RuntimeError("no __NEXT_DATA__ in the search page")
        return props

    def validate(self) -> list[str]:
        try:
            props = self._page("devops engineer", 0, timeout=20)
        except Exception as error:
            return [f"FAIL — {util.truncate(error, 160)}"]

        hits = props.get("ssrHits") or []
        return [
            f"OK — {len(hits)} jobs on page 0, {props.get('ssrTotalCount')} total "
            "for 'devops engineer'"
        ]

    def fetch(self) -> list[Job]:
        settings = self._settings()
        runtime = self.cfg.section("runtime")
        max_pages = max(1, int(settings.get("max_pages", 1)))
        delay = float(settings.get("request_delay", 2.0))
        timeout = int(runtime.get("request_timeout", 30))

        jobs: list[Job] = []
        seen: set[str] = set()
        requests_made = 0

        for term in self._terms():
            for page in range(max_pages):
                try:
                    props = self._page(term, page, timeout)
                except Exception as error:
                    self._note_failure(term, error)
                    break

                requests_made += 1
                hits = props.get("ssrHits") or []
                if not hits:
                    break

                for item in hits:
                    job = self._parse(item)
                    if job is None or job.external_id in seen:
                        continue
                    seen.add(job.external_id)
                    jobs.append(job)
                    if self.limit and len(jobs) >= self.limit:
                        break

                util.polite_sleep(delay)
                if props.get("ssrIsLastPage"):
                    break
                if self.limit and len(jobs) >= self.limit:
                    break
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} jobs from {requests_made} searches"
        if self.failed_list:
            self.message += f"; errors: {', '.join(self.failed_list[:4])}"
        return jobs

    def _resolve_apply_url(self, url: str, timeout: int) -> str:
        """Resolve /applyclick/ redirects to the final employer ATS URL."""
        if not url.startswith(f"{BASE_URL}/applyclick/"):
            return url
        try:
            from scrapling.fetchers import Fetcher

            response = Fetcher.get(
                url,
                impersonate="chrome",
                timeout=min(timeout, 15),
                retries=1,
                follow_redirects=False,
            )
            headers = getattr(response, "headers", None) or {}
            location = headers.get("location") or headers.get("Location") or ""
            if isinstance(location, str) and location.startswith(("http://", "https://")):
                return clean_space(location)
        except Exception as error:
            log.debug("hiringcafe: redirect resolve failed for %s: %s", url, error)
        return url

    def enrich(self, jobs: list[Job]) -> None:
        """Resolve relative/redirect apply links only for prefiltered candidates."""
        if not jobs:
            return
        timeout = int(self.cfg.section("runtime").get("request_timeout", 30))
        resolved = 0
        for job in jobs:
            if not job.url:
                continue
            if job.url.startswith("/"):
                job.url = urllib.parse.urljoin(BASE_URL, job.url)
            if job.url.startswith(f"{BASE_URL}/applyclick/"):
                target = self._resolve_apply_url(job.url, timeout)
                if target != job.url:
                    job.url = target
                    resolved += 1
        if resolved:
            self.message += f", {resolved} direct links"

    def _parse(self, item: dict) -> Job | None:
        if not isinstance(item, dict) or item.get("is_expired"):
            return None

        v5 = item.get("v5_processed_job_data")
        v5 = v5 if isinstance(v5, dict) else {}
        info = item.get("job_information")
        info = info if isinstance(info, dict) else {}
        company_data = item.get("enriched_company_data")
        company_data = company_data if isinstance(company_data, dict) else {}

        title = clean_space(
            info.get("title") or v5.get("core_job_title") or item.get("title")
        )
        if not title:
            return None

        company = clean_space(
            v5.get("company_name")
            or company_data.get("name")
            or item.get("company_name")
            or item.get("company")
        )

        location = clean_space(v5.get("formatted_workplace_location"))
        if not location:
            location = as_text(v5.get("workplace_cities")) or as_text(
                v5.get("workplace_countries")
            )
        if not location and v5.get("is_workplace_worldwide_ok"):
            location = "Remote (Worldwide)"

        workplace = clean_space(v5.get("workplace_type")).lower()
        work_mode = {
            "remote": "remote",
            "hybrid": "hybrid",
            "on-site": "onsite",
            "onsite": "onsite",
            "in-office": "onsite",
        }.get(workplace, "unknown")
        if work_mode == "remote" and not location:
            location = "Remote"

        tags = [
            as_text(tool)
            for tool in (v5.get("technical_tools") or [])
            if as_text(tool)
        ]
        description = clean_space(
            " ".join(tags)
            + " "
            + as_text(v5.get("requirements_summary"))
            + " "
            + as_text(v5.get("role_activities"))
            + " "
            + as_text(v5.get("job_category"))
            + " "
            + as_text(v5.get("company_sector_and_industry"))
            + " "
            + as_text(v5.get("seniority_level"))
        )

        salary = ""
        currency = clean_space(v5.get("listed_compensation_currency")) or "USD"
        for period in ("yearly", "monthly", "weekly", "daily", "hourly"):
            low = v5.get(f"{period}_min_compensation")
            high = v5.get(f"{period}_max_compensation")
            if low or high:
                salary = _salary(low, high, currency)
                if salary and period != "yearly":
                    salary = f"{salary} / {period}"
                break
        if not salary:
            salary = extract_salary(as_text(v5.get("requirements_summary")))

        job_id = clean_space(
            str(item.get("id") or item.get("objectID") or v5.get("id") or "")
        )
        url = clean_space(item.get("apply_url") or "")
        if url.startswith("/"):
            url = urllib.parse.urljoin(BASE_URL, url)
        elif url and not url.startswith(("http://", "https://")):
            url = urllib.parse.urljoin(BASE_URL + "/", url)
        if not url and job_id:
            url = f"{BASE_URL}/viewjob/{job_id}"

        return Job(
            source=self.name,
            external_id=job_id or url,
            title=title,
            company=company,
            location=location,
            url=url,
            description=description,
            posted_at=parse_date(v5.get("estimated_publish_date")),
            salary=salary,
            work_mode=work_mode,
            tags=tags,
            raw={
                "ats": item.get("source"),
                "board_token": item.get("board_token"),
                "workplace": workplace,
                "seniority": v5.get("seniority_level"),
            },
        )
