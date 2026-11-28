"""Per-company career portals on other applicant tracking systems.

Every platform here publishes a public board for each employer, with no API
key and no login. The bot follows the same pattern as the ATS sources: list
company tokens (or, for Workday, tenant/site triples) in config.yaml and read
each board's public feed.

Workday, Workable and Recruitee expose clean JSON. JazzHR publishes an RSS
feed. Jobvite and iCIMS only publish HTML, so those two read the job links off
the listing page and are the most likely to need a touch-up when a portal
changes its markup.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote, urljoin

from .. import util
from ..models import Job
from ..normalize import clean_space, extract_salary, parse_date, strip_html
from .base import BaseSource, scrapling_get

log = logging.getLogger(__name__)

# Anchor text that means "this is a link to the application form", never a
# job title. Portals often repeat it once per row.
_NOT_A_TITLE = {
    "apply",
    "apply now",
    "apply online",
    "apply for this job",
    "view job",
    "view job description",
    "details",
    "learn more",
    "read more",
    "more",
    "see more",
    "click here",
}


def _settings(cfg, name: str) -> dict:
    return cfg.section("sources").get(name, {}) or {}


def _company_name(token: str) -> str:
    return clean_space(token.replace("-", " ").replace("_", " ").title())


def _timeout(cfg) -> int:
    return int(cfg.section("runtime").get("request_timeout", 30))


def _text(node) -> str:
    """Readable text from a Scrapling selector, however the portal nests it."""
    text = clean_space(getattr(node, "text", "") or "")
    if text:
        return text
    try:
        return clean_space(node.get_all_text())
    except Exception:
        return ""


def _attr(node, name: str) -> str:
    try:
        return clean_space((getattr(node, "attrib", {}) or {}).get(name))
    except Exception:
        return ""


def _clean_anchor_title(text: str) -> str:
    """Drop navigation labels so only real job titles survive."""
    value = clean_space(text)
    if value.lower() in _NOT_A_TITLE:
        return ""
    if value.lower().startswith(("apply ", "view ", "see all")):
        return ""
    if len(value) < 4 or len(value) > 160:
        return ""
    return value


def _anchor_jobs(page, base_url: str, pattern: str, company: str, source: str) -> list[Job]:
    """Generic HTML fallback: job links whose anchor text is the job title."""
    jobs: list[Job] = []
    seen: set[str] = set()
    try:
        anchors = page.css("a")
    except Exception:
        return jobs

    for anchor in anchors:
        href = _attr(anchor, "href")
        if not href or not re.search(pattern, href):
            continue
        title = _clean_anchor_title(_text(anchor))
        if not title:
            continue
        url = urljoin(base_url, href)
        if url in seen:
            continue
        seen.add(url)
        jobs.append(
            Job(
                source=source,
                external_id=url,
                title=title,
                company=company,
                url=url,
                description="",
            )
        )
    return jobs


def _location_text(value) -> str:
    """Normalize the several shapes Workable/Recruitee use for a location."""
    if isinstance(value, str):
        return clean_space(value)
    if isinstance(value, dict):
        for key in ("location_str", "name", "label"):
            if value.get(key):
                return clean_space(value.get(key))
        parts = [value.get("city"), value.get("region"), value.get("country")]
        return clean_space(", ".join(str(part) for part in parts if part))
    if isinstance(value, list):
        for item in value:
            text = _location_text(item)
            if text:
                return text
    return ""


def _work_mode(location: str, flag=None) -> str:
    if flag is True:
        return "remote"
    text = f" {location} ".lower()
    if "remote" in text or "anywhere" in text:
        return "remote"
    return "unknown"


def _parse_workday_entry(entry: str) -> tuple[str, str, str]:
    """'tenant@wd5@Site' -> parts.

    A bare tenant is accepted and assumed to live on wd1 with its own name as
    the site, which is right for a surprising number of boards.
    """
    parts = [part.strip() for part in entry.split("@")]
    if len(parts) == 3 and all(parts):
        return parts[0], parts[1], parts[2]
    if len(parts) == 1 and parts[0]:
        return parts[0], "wd1", parts[0]
    raise ValueError("expected tenant@wdN@SiteName, e.g. nvidia@wd5@NVIDIAExternalCareerSite")


class _TokenSource(BaseSource):
    """Base for boards that are read one company token at a time."""

    token_key = "companies"

    def _companies(self) -> list[str]:
        return [
            str(token).strip()
            for token in (_settings(self.cfg, self.name).get(self.token_key) or [])
            if str(token).strip()
        ]

    def _fetch_company(self, token: str) -> list[Job]:
        raise NotImplementedError

    def fetch(self) -> list[Job]:
        companies = self._companies()
        if not companies:
            self.message = f"no companies configured under sources.{self.name}"
            log.info("%s: %s", self.name, self.message)
            return []

        jobs: list[Job] = []
        for index, token in enumerate(companies, 1):
            self._progress(index, len(companies), token)
            try:
                jobs.extend(self._fetch_company(token))
            except Exception as error:
                self._note_failure(token, error)
            util.polite_sleep(0.25)
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} jobs from {len(companies)} companies"
        if self.failed_list:
            self.message += f"; failed: {', '.join(self.failed_list[:5])}"
        return self._cap(jobs)

    def validate(self) -> list[str]:
        companies = self._companies()
        if not companies:
            return [f"{self.name}: no companies configured"]
        results: list[str] = []
        for token in companies:
            try:
                jobs = self._fetch_company(token)
                results.append(f"{self.name}/{token}: OK — {len(jobs)} jobs")
            except Exception as error:
                results.append(f"{self.name}/{token}: FAIL ({util.truncate(error, 70)})")
        return results


class WorkdaySource(_TokenSource):
    """Workday career sites.

    Workday's own frontend posts to a JSON search endpoint that needs no key:
    /wday/cxs/{tenant}/{site}/jobs. Configure one line per employer:

        companies:
          - nvidia@wd5@NVIDIAExternalCareerSite
    """

    name = "workday"

    def _url(self, tenant: str, host: str, site: str) -> str:
        return f"https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"

    def _search(self, tenant: str, host: str, site: str, limit: int, offset: int) -> dict:
        settings = _settings(self.cfg, self.name)
        body = {
            "appliedFacets": {},
            "limit": limit,
            "offset": offset,
            "searchText": str(settings.get("search_text") or ""),
        }
        response = util.request(
            "POST",
            self._url(tenant, host, site),
            json=body,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=_timeout(self.cfg),
            retries=2,
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("unexpected Workday response")
        return payload

    def validate(self) -> list[str]:
        results = []
        for entry in self._companies():
            try:
                tenant, host, site = _parse_workday_entry(entry)
                payload = self._search(tenant, host, site, limit=2, offset=0)
                results.append(f"workday/{entry}: OK — {payload.get('total', '?')} postings")
            except Exception as error:
                results.append(f"workday/{entry}: FAIL ({util.truncate(error, 90)})")
        return results or ["workday: no companies configured"]

    def fetch(self) -> list[Job]:
        entries = self._companies()
        if not entries:
            self.message = f"no companies configured under sources.{self.name}"
            log.info("%s: %s", self.name, self.message)
            return []

        settings = _settings(self.cfg, self.name)
        per_company = int(settings.get("max_per_company", 60))
        page_size = min(20, max(1, per_company))
        jobs: list[Job] = []

        for index, entry in enumerate(entries, 1):
            self._progress(index, len(entries), entry)
            try:
                tenant, host, site = _parse_workday_entry(entry)
            except ValueError as error:
                self._note_failure(entry, error)
                continue

            offset = 0
            kept = 0
            expected_total: int | None = None
            while kept < per_company:
                try:
                    payload = self._search(
                        tenant, host, site, limit=page_size, offset=offset
                    )
                except Exception as error:
                    self._note_failure(entry, error)
                    break

                postings = payload.get("jobPostings") or []
                if not postings:
                    break
                # Workday only reports a trustworthy total on the first page;
                # later pages often say 0, which must not end the paging loop.
                if expected_total is None:
                    expected_total = int(payload.get("total") or 0)
                for item in postings:
                    job = self._job_from_posting(item, tenant, host, site)
                    if job is None:
                        continue
                    jobs.append(job)
                    kept += 1
                    if kept >= per_company or (self.limit and len(jobs) >= self.limit):
                        break

                offset += page_size
                if (expected_total and offset >= expected_total) or (
                    self.limit and len(jobs) >= self.limit
                ):
                    break
                util.polite_sleep(0.4)

            util.polite_sleep(0.25)
            if self.limit and len(jobs) >= self.limit:
                break

        self.message = f"{len(jobs)} jobs from {len(entries)} Workday sites"
        if self.failed_list:
            self.message += f"; failed: {', '.join(self.failed_list[:5])}"
        return self._cap(jobs)

    def _job_from_posting(self, item: dict, tenant: str, host: str, site: str) -> Job | None:
        title = clean_space(item.get("title"))
        if not title:
            return None
        path = str(item.get("externalPath") or "")
        location = clean_space(item.get("locationsText"))
        url = (
            f"https://{tenant}.{host}.myworkdayjobs.com/en-US/{site}{path}"
            if path
            else f"https://{tenant}.{host}.myworkdayjobs.com/{site}"
        )
        bullets = item.get("bulletFields") or []
        external_id = clean_space(str(bullets[0])) if bullets else (path or url)
        remote_type = clean_space(str(item.get("remoteType") or "")).lower()
        work_mode = _work_mode(location)
        if "remote" in remote_type:
            work_mode = "remote"
        elif "hybrid" in remote_type:
            work_mode = "hybrid"
        return Job(
            source=self.name,
            external_id=external_id,
            title=title,
            company=_company_name(tenant),
            location=location,
            url=url,
            description="",
            posted_at=parse_date(item.get("postedOn")),
            work_mode=work_mode,
            raw={"tenant": tenant, "site": site},
        )


class WorkableSource(_TokenSource):
    """Workable boards via the public widget feed, e.g. apply.workable.com/preply."""

    name = "workable"

    def _url(self, token: str) -> str:
        return f"https://apply.workable.com/api/v1/widget/accounts/{quote(token)}?details=true"

    def _fetch_company(self, token: str) -> list[Job]:
        payload = util.get_json(self._url(token), timeout=_timeout(self.cfg))
        if isinstance(payload, dict):
            items = payload.get("jobs") or []
            name = clean_space(payload.get("name")) or _company_name(token)
        elif isinstance(payload, list):
            items = payload
            name = _company_name(token)
        else:
            items = []
            name = _company_name(token)

        jobs: list[Job] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            title = clean_space(item.get("title"))
            if not title:
                continue
            code = clean_space(str(item.get("shortcode") or item.get("code") or ""))
            url = clean_space(item.get("url") or item.get("shortlink"))
            if not url and code:
                url = f"https://apply.workable.com/{token}/j/{code}/"
            location = _location_text(item.get("location")) or _location_text(
                item.get("locations")
            )
            description = clean_space(
                strip_html(item.get("description") or "")
                + " "
                + strip_html(item.get("requirements") or "")
            )
            jobs.append(
                Job(
                    source=self.name,
                    external_id=code or url or title,
                    title=title,
                    company=name,
                    location=location,
                    url=url,
                    description=description,
                    posted_at=parse_date(
                        item.get("published_on") or item.get("published") or item.get("created_at")
                    ),
                    salary=extract_salary(description),
                    work_mode=_work_mode(location, item.get("telecommuting")),
                    tags=[clean_space(str(item.get("department") or ""))],
                    raw={"token": token},
                )
            )
            if self.limit and len(jobs) >= self.limit:
                break
        return jobs


class RecruiteeSource(_TokenSource):
    """Recruitee boards, e.g. {company}.recruitee.com/api/offers/."""

    name = "recruitee"

    def _url(self, token: str) -> str:
        return f"https://{quote(token)}.recruitee.com/api/offers/"

    def _fetch_company(self, token: str) -> list[Job]:
        payload = util.get_json(self._url(token), timeout=_timeout(self.cfg))
        items = payload.get("offers") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            items = []

        company = _company_name(token)
        jobs: list[Job] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            title = clean_space(item.get("title"))
            if not title:
                continue
            location = clean_space(
                item.get("location") or item.get("city") or item.get("country_code")
            )
            description = clean_space(
                strip_html(item.get("description") or "")
                + " "
                + strip_html(item.get("requirements") or "")
            )
            jobs.append(
                Job(
                    source=self.name,
                    external_id=str(item.get("id") or item.get("careers_url") or title),
                    title=title,
                    company=clean_space(str(item.get("company_name") or "")) or company,
                    location=location,
                    url=clean_space(item.get("careers_url") or item.get("careers_apply_url")),
                    description=description,
                    posted_at=parse_date(item.get("published_at") or item.get("created_at")),
                    salary=extract_salary(description),
                    work_mode=_work_mode(location, item.get("remote")),
                    tags=[clean_space(str(item.get("department") or ""))],
                    raw={"token": token},
                )
            )
            if self.limit and len(jobs) >= self.limit:
                break
        return jobs


def _local(tag: str) -> str:
    """Tag name without any XML namespace, lower-cased."""
    return tag.rsplit("}", 1)[-1].lower()


class JazzHRSource(_TokenSource):
    """JazzHR boards.

    The keyless route is JazzHR's XML export on app.jazz.co; a few accounts
    disable it, so the public career page is the fallback. Neither route
    carries a posting date, so those jobs rely on recency scoring only.
    """

    name = "jazzhr"

    def _feed_url(self, token: str) -> str:
        return f"https://app.jazz.co/feeds/export/jobs/{quote(token)}"

    def _board_url(self, token: str) -> str:
        return f"https://{quote(token)}.applytojob.com/apply/jobs/"

    def _fetch_company(self, token: str) -> list[Job]:
        company = _company_name(token)
        try:
            text = util.get_text(self._feed_url(token), timeout=_timeout(self.cfg))
            jobs = self._from_xml(text, company)
            if jobs:
                return jobs
        except Exception as error:
            log.debug("jazzhr/%s: XML export failed (%s); trying the board page", token, error)

        board = self._board_url(token)
        page = scrapling_get(board)
        return _anchor_jobs(page, board, r"/apply/\d+", company, self.name)

    def _from_xml(self, text: str, company: str) -> list[Job]:
        try:
            root = ET.fromstring(text)
        except ET.ParseError as error:
            raise ValueError(f"XML export parse failed: {error}") from error

        jobs: list[Job] = []
        for node in root.iter():
            if _local(node.tag) not in {"job", "item", "posting"}:
                continue
            fields = {key.lower(): clean_space(value) for key, value in node.attrib.items()}
            fields.update(
                {_local(child.tag): clean_space(child.text) for child in list(node)}
            )
            title = fields.get("title") or fields.get("jobtitle") or fields.get("name") or ""
            url = (
                fields.get("url")
                or fields.get("link")
                or fields.get("absolute_url")
                or fields.get("applyurl")
                or fields.get("joburl")
                or ""
            )
            if not title or not url:
                continue
            location = (
                fields.get("location") or fields.get("city") or fields.get("country") or ""
            )
            description = clean_space(strip_html(fields.get("description") or ""))
            jobs.append(
                Job(
                    source=self.name,
                    external_id=fields.get("id") or url,
                    title=title,
                    company=company,
                    location=location,
                    url=url,
                    description=description,
                    salary=extract_salary(description),
                    work_mode=_work_mode(location),
                )
            )
            if self.limit and len(jobs) >= self.limit:
                break
        return jobs


class JobviteSource(_TokenSource):
    """Jobvite career sites, e.g. jobs.jobvite.com/{company}.

    Jobvite's JSON API needs a customer API key, so this reads the public
    listing page and takes the job links from it.
    """

    name = "jobvite"

    def _listing_url(self, token: str) -> str:
        if "." in token:
            return f"https://{token}/jobs"
        return f"https://jobs.jobvite.com/{quote(token)}/jobs"

    def _fetch_company(self, token: str) -> list[Job]:
        url = self._listing_url(token)
        page = scrapling_get(url)
        jobs = _anchor_jobs(page, url, r"/job/", _company_name(token), self.name)
        if not jobs:
            # Older Jobvite sites expose /job/{id} links without the trailing
            # slash; the same extraction with a looser pattern covers both.
            jobs = _anchor_jobs(page, url, r"/job\b", _company_name(token), self.name)
        return jobs


class ICIMSSource(_TokenSource):
    """iCIMS career portals, e.g. careers-{company}.icims.com.

    iCIMS serves its job list as server-rendered HTML. A full portal hostname
    can be given instead of a bare token when the site does not use the
    careers- prefix.
    """

    name = "icims"

    def _listing_url(self, token: str) -> str:
        host = token if "." in token else f"careers-{token}.icims.com"
        return f"https://{host}/jobs/search?ss=1&searchRelation=keyword_all&mobile=false"

    def _fetch_company(self, token: str) -> list[Job]:
        url = self._listing_url(token)
        page = scrapling_get(url)
        jobs = _anchor_jobs(page, url, r"/jobs/\d+", _company_name(token), self.name)
        return jobs
