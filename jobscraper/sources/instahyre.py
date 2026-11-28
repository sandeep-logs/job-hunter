from __future__ import annotations

import logging

from .. import util
from ..models import Job
from ..normalize import clean_space
from .base import BaseSource

log = logging.getLogger(__name__)

ENDPOINT = "https://www.instahyre.com/api/v1/job_search"
PAGE_SIZE = 35

DEFAULT_SKILLS = [
    "devops",
    "devsecops",
    "kubernetes",
    "platform",
    "cloud security",
    "sre",
    "terraform",
    "ai",
]


class InstahyreSource(BaseSource):
    """Instahyre's public job search API.

    No login needed: the site's own job_search endpoint returns the same
    cards the logged-out search page shows. The `skills` parameter is the
    only filter that works, and it accepts one term per request, so the
    config lists a handful of terms instead of free-text queries.
    """

    name = "instahyre"

    def _settings(self) -> dict:
        return self.cfg.section("sources").get("instahyre", {}) or {}

    def _terms(self) -> list[str]:
        settings = self._settings()
        terms = settings.get("skills") or DEFAULT_SKILLS
        return [str(term).strip() for term in terms if str(term).strip()]

    def _params(self, term: str, offset: int) -> dict:
        return {"skills": term, "offset": offset}

    def _headers(self) -> dict:
        return {
            "Accept": "application/json",
            "Referer": "https://www.instahyre.com/",
            "User-Agent": util.USER_AGENT,
        }

    def validate(self) -> list[str]:
        try:
            data = util.get_json(
                ENDPOINT,
                params=self._params("devops", 0),
                headers=self._headers(),
                timeout=20,
                retries=1,
            )
        except Exception as error:
            return [f"FAIL — {util.truncate(error, 160)}"]

        objects = data.get("objects") or [] if isinstance(data, dict) else []
        total = (data.get("meta") or {}).get("total_count") if isinstance(data, dict) else None
        return [f"OK — {len(objects)} cards returned, {total} jobs for 'devops'"]

    def fetch(self) -> list[Job]:
        settings = self._settings()
        runtime = self.cfg.section("runtime")
        max_pages = int(settings.get("max_pages", 2))
        delay = float(settings.get("request_delay", 1.5))
        timeout = int(runtime.get("request_timeout", 30))

        jobs: list[Job] = []
        seen: set[str] = set()
        requests_made = 0
        terms = self._terms()

        for term in terms:
            for page in range(max_pages):
                try:
                    data = util.get_json(
                        ENDPOINT,
                        params=self._params(term, page * PAGE_SIZE),
                        headers=self._headers(),
                        timeout=timeout,
                    )
                except Exception as error:
                    self._note_failure(term, error)
                    break

                requests_made += 1
                objects = data.get("objects") if isinstance(data, dict) else None
                if not objects:
                    break

                added = 0
                for item in objects:
                    job = self._parse(item)
                    if job is None or job.external_id in seen:
                        continue
                    seen.add(job.external_id)
                    jobs.append(job)
                    added += 1
                    if self.limit and len(jobs) >= self.limit:
                        break

                util.polite_sleep(delay)
                if added == 0 or len(objects) < PAGE_SIZE:
                    break
                if self.limit and len(jobs) >= self.limit:
                    break
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} jobs from {requests_made} requests"
        if self.failed_list:
            self.message += f"; errors: {', '.join(self.failed_list[:4])}"
        return jobs

    def _parse(self, item: dict) -> Job | None:
        if not isinstance(item, dict):
            return None

        title = clean_space(item.get("title") or item.get("candidate_title"))
        if not title:
            return None

        employer = item.get("employer") or {}
        company = clean_space(employer.get("company_name"))

        locations = item.get("locations") or ""
        if isinstance(locations, list):
            locations = ", ".join(str(part) for part in locations)
        location = clean_space(locations)

        keywords = [str(word).strip() for word in (item.get("keywords") or []) if str(word).strip()]

        description = clean_space(
            " ".join(keywords)
            + " "
            + str(employer.get("company_tagline") or "")
            + " "
            + str(employer.get("instahyre_note") or "")
            + " "
            + location
        )

        work_mode = "unknown"
        if "work from home" in location.lower() or "remote" in location.lower():
            work_mode = "remote"

        return Job(
            source=self.name,
            external_id=str(item.get("id") or item.get("public_url") or ""),
            title=title,
            company=company,
            location=location,
            url=str(item.get("public_url") or ""),
            description=description,
            work_mode=work_mode,
            tags=keywords,
            raw={"accept_outstation": item.get("accept_outstation")},
        )
