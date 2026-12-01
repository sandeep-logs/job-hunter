from __future__ import annotations

import logging
import re
from urllib.parse import urlencode, urljoin

from bs4 import BeautifulSoup

from .. import util
from ..models import Job
from ..normalize import clean_space, parse_date, strip_html
from .base import BaseSource, node_all_text, node_attr, node_attrib, node_text, scrapling_get

log = logging.getLogger(__name__)

LIST_ENDPOINT = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
DETAIL_ENDPOINT = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"


class LinkedInSource(BaseSource):
    name = "linkedin"

    def _settings(self) -> dict:
        return self.cfg.section("sources").get("linkedin", {}) or {}

    def fetch(self) -> list[Job]:
        settings = self._settings()
        search = self.cfg.section("search")

        keywords = [str(k) for k in search.get("keywords", [])][: int(settings.get("max_queries", 10))]
        locations = search.get("locations", {}).get("linkedin", ["Worldwide"])
        max_pages = int(settings.get("max_pages", 2))
        delay = float(settings.get("request_delay", 2.5))
        max_age_days = int(search.get("max_age_days", 7))

        jobs: list[Job] = []
        seen: set[str] = set()
        request_count = 0
        errors: list[str] = []

        for keyword in keywords:
            for location in locations:
                for page in range(max_pages):
                    params = {
                        "keywords": keyword,
                        "location": location,
                        "start": page * 25,
                        "f_TPR": f"r{max_age_days * 86400}",
                    }
                    url = f"{LIST_ENDPOINT}?{urlencode(params)}"
                    try:
                        page_obj = scrapling_get(url)
                    except Exception as error:
                        errors.append(util.truncate(error, 70))
                        break

                    request_count += 1
                    try:
                        cards = page_obj.css("li")
                    except Exception:
                        cards = []
                    if not cards:
                        break

                    added = 0
                    for card in cards:
                        job = self._parse_card(card, keyword)
                        if job is None:
                            continue
                        if job.external_id in seen:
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

        self.message = f"{len(jobs)} jobs from {request_count} list requests"
        if errors:
            self.failed_list.extend(errors[:5])
            self.message += f"; {len(errors)} request errors"
        return jobs

    def _parse_card(self, card, keyword: str) -> Job | None:
        title = node_text(
            card,
            "h3.base-search-card__title::text",
            "h3.base-search-card__title",
            "h3::text",
        )
        if not title:
            return None

        company = node_text(
            card,
            "h4.base-search-card__subtitle a::text",
            "h4.base-search-card__subtitle::text",
            "h4 a::text",
            "h4::text",
        )
        location = node_text(
            card,
            "span.job-search-card__location::text",
            "span.job-search-card__location",
        )

        href = (
            node_attr(card, "a.base-card__full-link", "href")
            or node_attr(card, "a.base-search-card__title-link", "href")
            or node_attr(card, "a", "href")
        )
        if not href:
            return None
        href = href.split("?")[0]
        if href.startswith("/"):
            href = urljoin("https://www.linkedin.com", href)

        urn = node_attrib(card, "data-entity-urn")
        job_id = ""
        for pattern in (
            r"urn:li:jobPosting:(\d+)",
            r"-(\d{6,})$",
            r"/(\d{6,})$",
            r"(\d{6,})",
        ):
            match = re.search(pattern, urn or href)
            if match:
                job_id = match.group(1)
                break

        posted = parse_date(node_attr(card, "time", "datetime")) or parse_date(
            node_text(card, "time::text", "time")
        )

        return Job(
            source=self.name,
            external_id=job_id or href,
            title=title,
            company=company,
            location=location,
            url=href,
            posted_at=posted,
            description="",
            raw={"keyword": keyword},
        )

    def enrich(self, jobs: list[Job]) -> None:
        settings = self._settings()
        if not settings.get("fetch_details", True):
            return

        max_fetches = int(settings.get("max_detail_fetches", 40))
        fetched = 0

        for job in jobs:
            if fetched >= max_fetches:
                break
            if not job.external_id.isdigit():
                continue
            try:
                page = scrapling_get(DETAIL_ENDPOINT.format(job_id=job.external_id))
            except Exception as error:
                log.debug("LinkedIn detail fetch failed for %s: %s", job.external_id, error)
                continue

            # LinkedIn's detail markup nests the description inside several
            # wrappers, so parse the whole page rather than relying on ::text.
            html = str(getattr(page, "html_content", "") or getattr(page, "body", "") or "")
            description, criteria = "", ""
            if html:
                try:
                    soup = BeautifulSoup(html, "lxml")
                    node = soup.select_one("div.show-more-less-html__markup") or soup.select_one(
                        "div.description__text"
                    )
                    if node is not None:
                        description = node.get_text(" ", strip=True)
                    criteria = " ".join(
                        element.get_text(" ", strip=True)
                        for element in soup.select("div.description__job-criteria-item")
                    )
                    contact = _parse_hiring_team(soup)
                    if contact:
                        job.hiring_contact = contact
                except Exception as error:
                    log.debug("LinkedIn detail parse failed for %s: %s", job.external_id, error)

            if description or criteria:
                job.description = clean_space(strip_html(description) + " " + criteria)

            fetched += 1
            util.polite_sleep(3.0)

        self.message += f"; details fetched for {fetched}"


def _parse_hiring_team(soup: BeautifulSoup) -> str:
    """Extract the public 'Meet the hiring team' contact from LinkedIn guest HTML if shown."""
    block = soup.select_one("div.message-the-recruiter")
    if block is None:
        return ""

    name_node = block.select_one("h3.base-main-card__title") or block.select_one("h3")
    role_node = block.select_one("h4.base-main-card__subtitle") or block.select_one("h4")
    link_node = block.select_one("a[href*='/in/']") or block.select_one("a.message-the-recruiter__cta")

    name = clean_space(name_node.get_text(" ", strip=True)) if name_node else ""
    role = clean_space(role_node.get_text(" ", strip=True)) if role_node else ""
    profile_url = ""
    if link_node and link_node.get("href"):
        raw_url = str(link_node.get("href")).split("?")[0].strip()
        if "/in/" in raw_url:
            profile_url = raw_url

    if not name and not profile_url:
        return ""
    label = f"{name} ({role})" if name and role else (name or "Hiring Team")
    return f"{label} — {profile_url}" if profile_url else label
