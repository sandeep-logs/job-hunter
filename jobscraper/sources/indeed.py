from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlencode, urljoin

from .. import util
from ..models import Job
from ..normalize import parse_date, strip_html
from .base import BaseSource, node_attr, node_attrib, node_text, scrapling_get

log = logging.getLogger(__name__)


class IndeedSource(BaseSource):
    name = "indeed"

    def _settings(self) -> dict:
        return self.cfg.section("sources").get("indeed", {}) or {}

    def fetch(self) -> list[Job]:
        settings = self._settings()
        search = self.cfg.section("search")

        keywords = [str(k) for k in search.get("keywords", [])][: int(settings.get("max_queries", 4))]
        locations = search.get("locations", {}).get("indeed", ["Remote"])
        max_pages = int(settings.get("max_pages", 1))
        delay = float(settings.get("request_delay", 4.0))
        max_age_days = int(search.get("max_age_days", 7))
        use_browser = bool(settings.get("use_browser", True))
        base_url = str(settings.get("base_url") or "https://www.indeed.com").rstrip("/")

        jobs: list[Job] = []
        seen: set[str] = set()
        request_count = 0
        errors: list[str] = []

        for keyword in keywords:
            for location in locations:
                for page in range(max_pages):
                    params = {
                        "q": keyword,
                        "l": location,
                        "fromage": max_age_days,
                        "sort": "date",
                        "start": page * 10,
                    }
                    url = f"{base_url}/jobs?{urlencode(params)}"
                    try:
                        page_obj = scrapling_get(url, browser=use_browser)
                    except Exception as error:
                        errors.append(util.truncate(error, 70))
                        break

                    request_count += 1
                    try:
                        cards = (
                            page_obj.css("div.job_seen_beacon")
                            or page_obj.css("li.css-5lfssm")
                            or page_obj.css("div.cardOutline")
                            or []
                        )
                    except Exception:
                        cards = []

                    if not cards:
                        break

                    added = 0
                    for card in cards:
                        job = self._parse_card(card, location, base_url=base_url)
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
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} jobs from {request_count} requests"
        if errors:
            self.failed_list.extend(errors[:5])
            self.message += f"; {len(errors)} request errors"
        return jobs

    def enrich(self, jobs: list[Job]) -> None:
        """Indeed's search cards have no description; one batched RPC fills them."""
        settings = self._settings()
        max_fetches = int(settings.get("max_detail_fetches", 30))
        use_browser = bool(settings.get("use_browser", False))
        delay = float(settings.get("request_delay", 4.0))
        base_url = str(settings.get("base_url") or "https://www.indeed.com").rstrip("/")

        ids = [
            job.external_id
            for job in jobs
            if job.external_id and re.fullmatch(r"[0-9a-fA-F]{8,}", job.external_id)
        ][:max_fetches]
        if not ids:
            return

        by_id = {job.external_id: job for job in jobs}
        fetched = 0

        for index in range(0, len(ids), 10):
            chunk = ids[index : index + 10]
            url = f"{base_url}/rpc/jobdescs?jks=" + ",".join(chunk)
            try:
                page = scrapling_get(url, browser=use_browser)
            except Exception as error:
                log.debug("Indeed description batch failed: %s", error)
                continue

            html = str(getattr(page, "html_content", "") or getattr(page, "body", "") or "")
            payload = _extract_json(html)
            if not isinstance(payload, dict):
                continue

            for job_id, description in payload.items():
                job = by_id.get(job_id)
                if job is not None and isinstance(description, str):
                    job.description = strip_html(description)
                    fetched += 1

            util.polite_sleep(delay)

        self.message += f"; descriptions fetched for {fetched}"

    def _parse_card(self, card, search_location: str, base_url: str = "https://www.indeed.com") -> Job | None:
        title = node_text(
            card,
            "h3.jobTitle span::text",
            "h3.jobTitle a span::text",
            "a.jcs-JobTitle span::text",
            "h3.jobTitle::text",
            "h3::text",
        )
        if not title:
            return None

        company = node_text(
            card,
            "span[data-testid='company-name']::text",
            "span.companyName::text",
            "div.companyInfo span::text",
        )
        location = node_text(
            card,
            "div[data-testid='text-location']::text",
            "div.companyLocation::text",
            "div[data-testid='inlineHeader-companyLocation']::text",
        ) or search_location

        href = (
            node_attr(card, "a.jcs-JobTitle", "href")
            or node_attr(card, "h3.jobTitle a", "href")
            or node_attr(card, "a", "href")
        )
        jk = (
            node_attr(card, "a.jcs-JobTitle", "data-jk")
            or node_attrib(card, "data-jk")
        )
        if not jk and href:
            match = re.search(r"[?&]jk=([A-Za-z0-9]+)", href)
            if match:
                jk = match.group(1)

        if jk:
            url = f"{base_url}/viewjob?jk={jk}"
        elif href:
            url = href if href.startswith("http") else urljoin(base_url, href)
        else:
            return None

        posted = parse_date(
            node_text(card, "span[data-testid='myJobsStateDate']::text", "span.date::text")
        )

        return Job(
            source=self.name,
            external_id=jk or url,
            title=title,
            company=company,
            location=location,
            url=url,
            posted_at=posted,
            description="",
        )


def _extract_json(html: str):
    if not html:
        return None
    match = re.search(r"<body>(.*?)</body>", html, re.S)
    text = match.group(1) if match else html
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
