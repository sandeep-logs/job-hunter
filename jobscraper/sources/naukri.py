from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from urllib.parse import quote

from .. import util
from ..models import Job
from ..normalize import clean_space, extract_salary, parse_date, parse_required_years, strip_html
from .base import BaseSource

log = logging.getLogger(__name__)

ENDPOINT = "https://www.naukri.com/jobapi/v3/search"

# Naukri renders every page client-side and its API answers "recaptcha
# required" (HTTP 406) without a token minted inside the page, so a plain
# request can never see a job. A real browser gets the token for free and the
# cards appear in the DOM. The two snippets below are deliberately loose:
# Naukri renames its CSS classes often, but the job links keep the
# /job-listings-<slug> shape and the description keeps a "job-desc" name.
CARDS_JS = """
(() => {
  const out = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href*="/job-listings-"]')) {
    const href = a.href;
    const title = (a.innerText || '').trim();
    if (!href || title.length < 4 || seen.has(href)) continue;
    seen.add(href);
    let node = a;
    for (let i = 0; i < 6 && node.parentElement; i++) {
      node = node.parentElement;
      if ((node.innerText || '').length > 120) break;
    }
    out.push({href: href, title: title, card: (node.innerText || '').slice(0, 800)});
    if (out.length >= 80) break;
  }
  return out;
})()
"""

DETAIL_JS = """
(() => {
  const picks = ['[class*="job-desc"]', '[class*="jobDesc"]', 'section.job-desc',
                 '[class*="dang-inner-html"]', '[class*="description"]'];
  let desc = '';
  for (const sel of picks) {
    const el = document.querySelector(sel);
    if (el && (el.innerText || '').length > 80) { desc = el.innerText; break; }
  }
  const locSelectors = ['[class*="jhc__loc"]', '[class*="loc"] a', '[class*="location"]', '[class*="loc"]'];
  let loc = '';
  for (const sel of locSelectors) {
    for (const el of document.querySelectorAll(sel)) {
      if (el.closest('header, nav, [role="search"]')) continue;
      const txt = (el && el.innerText ? el.innerText : '').trim();
      if (txt && txt.length > 2 && txt.length < 100 && !/^\\d+(\\.\\d+)?$/.test(txt)) {
        loc = txt;
        break;
      }
    }
    if (loc) break;
  }
  const body = document.body ? document.body.innerText : '';
  if (!desc) desc = body;
  return {
    desc: desc.slice(0, 6000),
    text: body.slice(0, 1200),
    location: loc,
    title: document.title || '',
    url: location.href
  };
})()
"""

PLACES = re.compile(
    r"hyderabad|secunderabad|bengaluru|bangalore|pune|mumbai|navi mumbai|thane|"
    r"chennai|delhi|gurugram|gurgaon|noida|kolkata|ahmedabad|jaipur|kochi|"
    r"coimbatore|indore|trivandrum|thiruvananthapuram|chandigarh|"
    r"work from home|wfh|pan india|remote|india",
    re.I,
)
POSTED_DAYS = re.compile(r"(\d+)\+?\s*days?\s*ago", re.I)
POSTED_WEEKS = re.compile(r"(\d+)\+?\s*weeks?\s*ago", re.I)
POSTED_MONTHS = re.compile(r"(\d+)\+?\s*months?\s*ago", re.I)
_RATING_LINE = re.compile(r"^\d(?:\.\d)?$")
_REVIEWS_LINE = re.compile(r"\breviews?\b", re.I)
_POSTED_LABEL = re.compile(r"posted\s*:?\s*([^\n]+)", re.I)


def _search_url(keyword: str, location: str, page: int = 1, max_age_days: int | None = None) -> str:
    """Build a Naukri search URL from a keyword and a city."""
    keyword_slug = re.sub(r"\s+", "-", keyword.strip().lower())
    location_slug = re.sub(r"\s+", "-", location.strip().lower())
    url = f"https://www.naukri.com/{quote(keyword_slug)}-jobs-in-{quote(location_slug)}"
    params: list[str] = []
    if page > 1:
        params.append(f"page={page}")
    if max_age_days and int(max_age_days) > 0:
        params.append(f"jobAge={int(max_age_days)}")
    if params:
        url += "?" + "&".join(params)
    return url


def _posted_from_text(text: str) -> date | None:
    """Read "Posted: 3 days ago" style text from a card or detail page."""
    if not text:
        return None
    lowered = text.lower()
    if "just now" in lowered or "today" in lowered or "few hours" in lowered:
        return date.today()
    match = POSTED_DAYS.search(text)
    if match:
        return date.today() - timedelta(days=int(match.group(1)))
    match = POSTED_WEEKS.search(text)
    if match:
        return date.today() - timedelta(weeks=int(match.group(1)))
    match = POSTED_MONTHS.search(text)
    if match:
        return date.today() - timedelta(days=int(match.group(1)) * 30)
    return None


def _card_meta(title: str, card_text: str) -> dict:
    """Pull company, location and posting age out of a card's visible text.

    A Naukri card reads roughly: title, company, [rating, reviews], experience,
    [salary], city, ..., "Posted: 3 days ago". Skip rating/review/experience
    lines so a company star rating is never misread as a city.
    """
    lines = [line.strip() for line in (card_text or "").splitlines() if line.strip()]
    rest = [line for line in lines if line != title]

    company = rest[0] if rest else ""
    experience = next(
        (line for line in rest if re.search(r"\d+\s*-\s*\d+\s*(yrs|years)|fresher", line, re.I)),
        "",
    )
    salary = extract_salary(card_text) or ""

    location = ""
    for line in rest[1:8]:
        if _RATING_LINE.match(line) or _REVIEWS_LINE.search(line):
            continue
        if line == experience or line.lower() == "not disclosed":
            continue
        if PLACES.search(line) and len(line) < 90:
            location = line
            break

    mode = "unknown"
    if re.search(r"\b(remote|work from home|wfh)\b", f"{location} {card_text}", re.I):
        mode = "remote"
    elif re.search(r"\bhybrid\b", f"{location} {card_text}", re.I):
        mode = "hybrid"

    return {
        "company": clean_space(company),
        "location": clean_space(location),
        "experience": clean_space(experience),
        "salary": salary,
        "posted_at": _posted_from_text(card_text),
        "work_mode": mode,
    }


def _mask_fingerprint(page, headless: bool) -> None:
    """Hide the two tells that get a Playwright browser bounced by Akamai.

    naukri.com sits behind Akamai's bot manager, which answers the default
    headless fingerprint with an "Access Denied ... Reference #18..." page
    before any job card can exist. A headless Chromium announces itself
    twice — `navigator.webdriver` is true and the user agent carries
    "HeadlessChrome" — so both are masked here. Cookies from a signed-in
    profile do the rest, which is why `headless: false` plus one manual
    login is the documented way in.
    """
    try:
        page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
    except Exception:
        pass
    if not headless:
        return
    try:
        ua = str(page.evaluate("navigator.userAgent") or "")
    except Exception:
        ua = ""
    if "Headless" not in ua:
        return
    try:
        page.set_extra_http_headers(
            {"User-Agent": ua.replace("HeadlessChrome", "Chrome").replace("Headless", "")}
        )
    except Exception:
        pass


_BLOCK_MARKERS = (
    "access denied",
    "edgesuite",
    "don't have permission",
    "you don't have permission",
)


def _looks_blocked(text: str) -> bool:
    """True for Akamai's "Access Denied" page rather than real results.

    A page with no cards is usually just the end of the results, so telling
    the two apart is what decides whether reloading is worth a try.
    """
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _BLOCK_MARKERS)


def _page_text(page, limit: int = 600) -> str:
    try:
        return str(
            page.evaluate(
                f"document.body ? document.body.innerText.slice(0, {int(limit)}) : ''"
            )
            or ""
        )
    except Exception:
        return ""


class NaukriSource(BaseSource):
    """Naukri through a real browser, with the dead JSON API kept as fallback.

    `mode: browser` (the default) opens the search page in Brave, lets the
    site's own JavaScript fetch the listings, and reads the rendered cards.
    Descriptions are fetched for a capped number of postings because the
    scoring rewards skills found in the text, and Naukri won't hand them out
    any other way.

    `mode: api` keeps the old endpoint for the day Naukri drops the captcha;
    today it answers HTTP 406.
    """

    name = "naukri"

    def _settings(self) -> dict:
        return self.cfg.section("sources").get("naukri", {}) or {}

    # -- entry point -----------------------------------------------------
    def fetch(self) -> list[Job]:
        if str(self._settings().get("mode", "browser")).lower() == "api":
            return self._fetch_api()
        return self._fetch_browser()

    def _open_browser_page(self, playwright):
        settings = self._settings()
        headless = bool(settings.get("headless", True))
        from ..browser import launch_context

        session_dir = self.cfg.resolve(
            settings.get("session_dir") or "apply/session"
        )
        context, browser_name = launch_context(
            playwright,
            session_dir,
            headless=headless,
            browser=self.cfg.section("apply").get("browser", "auto"),
            executable_path=self.cfg.section("apply").get("browser_path", ""),
        )
        log.info("naukri: using %s (headless=%s)", browser_name, headless)
        page = context.new_page()
        _mask_fingerprint(page, headless)
        return context, page

    # -- browser path ----------------------------------------------------
    def _fetch_browser(self) -> list[Job]:
        settings = self._settings()
        search = self.cfg.section("search")
        keywords = [
            str(k) for k in search.get("keywords", [])
        ][: int(settings.get("max_queries", 4))]
        locations = search.get("locations", {}).get("naukri", ["hyderabad", "india"])
        max_pages = max(1, int(settings.get("max_pages", 1)))
        delay = float(settings.get("request_delay", 3.0))
        wait_ms = int(float(settings.get("wait_seconds", 20)) * 1000)
        max_age = int(search.get("max_age_days", 7))

        jobs: list[Job] = []
        seen: set[str] = set()
        requests_made = 0

        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            context, page = self._open_browser_page(playwright)

            try:
                for keyword in keywords:
                    for location in locations:
                        for page_number in range(1, max_pages + 1):
                            url = _search_url(keyword, location, page_number, max_age_days=max_age)
                            try:
                                cards = self._search_page(page, url, wait_ms)
                            except Exception as error:
                                self._note_failure(f"{keyword}@{location}", error)
                                break

                            requests_made += 1
                            if not cards:
                                break

                            fresh = 0
                            for card in cards:
                                href = str(card.get("href") or "")
                                if not href or href in seen:
                                    continue
                                seen.add(href)
                                job = self._job_from_card(card)
                                if job is None:
                                    continue
                                jobs.append(job)
                                fresh += 1
                                if self.limit and len(jobs) >= self.limit:
                                    break

                            util.polite_sleep(delay)
                            if fresh == 0:
                                break
                            if self.limit and len(jobs) >= self.limit:
                                break
                        if self.limit and len(jobs) >= self.limit:
                            break
                    if self.limit and len(jobs) >= self.limit:
                        break
            finally:
                try:
                    context.close()
                except Exception:
                    pass

        self.message = f"{len(jobs)} jobs from {requests_made} searches"
        if self.failed_list:
            self.message += f"; errors: {', '.join(self.failed_list[:4])}"
        return jobs

    def enrich(self, jobs: list[Job]) -> None:
        """Fetch full descriptions only for prefiltered Naukri candidates."""
        settings = self._settings()
        if str(settings.get("mode", "browser")).lower() == "api":
            return

        detail_cap = max(0, int(settings.get("max_detail_fetches", 30)))
        if not jobs or detail_cap <= 0:
            return

        delay = float(settings.get("request_delay", 3.0))
        wait_ms = int(float(settings.get("wait_seconds", 20)) * 1000)
        search = self.cfg.section("search")
        max_age = int(search.get("max_age_days", 7))
        cutoff = date.today() - timedelta(days=max_age)

        detail_pages = 0
        misses = 0

        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            context, page = self._open_browser_page(playwright)
            try:
                for job in jobs:
                    if detail_pages >= detail_cap or misses >= 3:
                        break
                    if job.posted_at is not None and job.posted_at < cutoff:
                        continue
                    if job.description and len(job.description) > 200:
                        continue
                    try:
                        page.goto(job.url, wait_until="domcontentloaded", timeout=30000)
                        try:
                            page.wait_for_selector(
                                '[class*="job-desc"], section.job-desc, [class*="dang-inner-html"]',
                                timeout=wait_ms,
                            )
                        except Exception:
                            pass
                        detail = page.evaluate(DETAIL_JS) or {}
                        detail_pages += 1
                        misses = 0 if len(str(detail.get("desc") or "")) > 200 else misses + 1
                        self._apply_detail(job, detail)
                        util.polite_sleep(delay)
                    except Exception as error:
                        misses += 1
                        self._note_failure(job.external_id, error)
                        continue
            finally:
                try:
                    context.close()
                except Exception:
                    pass

        log.info("naukri: fetched %d descriptions out of %d prefiltered job(s)", detail_pages, len(jobs))
        self.message += f", {detail_pages} descriptions"
        if self.failed_list and "errors:" not in self.message:
            self.message += f"; errors: {', '.join(self.failed_list[:4])}"

    def _search_page(self, page, url: str, wait_ms: int) -> list[dict]:
        """Open a search page and read its cards, outlasting Akamai's bounces.

        Akamai sometimes turns an automated request away and then serves the
        same page perfectly a few seconds later, so a blocked load is retried
        before it counts as a miss. A page that simply has no cards any more
        is the end of the results and is not retried.
        """
        attempts = 3
        for attempt in range(1, attempts + 1):
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            timeout = wait_ms if attempt == 1 else min(wait_ms, 8000)
            try:
                page.wait_for_selector('a[href*="/job-listings-"]', timeout=timeout)
            except Exception:
                pass
            cards = page.evaluate(CARDS_JS) or []
            if cards:
                return cards
            if not _looks_blocked(_page_text(page)):
                return []
            if attempt < attempts:
                log.info(
                    "naukri: Akamai blocked %s (attempt %d/%d), waiting before retry",
                    url,
                    attempt,
                    attempts,
                )
                util.polite_sleep(10)
        return []

    def _job_from_card(self, card: dict) -> Job | None:
        title = clean_space(card.get("title"))
        href = str(card.get("href") or "")
        if not title or not href:
            return None
        if "/job-listings-" not in href:
            return None

        meta = _card_meta(title, str(card.get("card") or ""))
        slug = href.split("/job-listings-")[-1].split("?")[0]
        job_id = slug.rsplit("-", 1)[-1] if slug else href
        card_years = parse_required_years(meta["experience"]) or parse_required_years(slug.replace("-", " "))

        return Job(
            source=self.name,
            external_id=job_id or href,
            title=title,
            company=meta["company"],
            location=meta["location"],
            url=href,
            description=meta["experience"],  # replaced by the detail pass
            posted_at=meta["posted_at"],
            salary=meta["salary"],
            work_mode=meta["work_mode"],
            required_years=card_years,
            tags=[],
            raw={"experience": meta["experience"], "slug": slug},
        )

    def _apply_detail(self, job: Job, detail: dict) -> None:
        text = str(detail.get("desc") or "")
        page_text = str(detail.get("text") or "")
        detail_loc = clean_space(detail.get("location") or "")
        if text:
            job.description = clean_space(text)[:6000]
            detail_years = parse_required_years(f"{job.title} {job.description}")
            if detail_years is not None and (job.required_years is None or detail_years > job.required_years):
                job.required_years = detail_years
        if not job.location and detail_loc and PLACES.search(detail_loc):
            job.location = detail_loc
        if job.posted_at is None:
            posted_match = _POSTED_LABEL.search(page_text)
            if posted_match:
                job.posted_at = _posted_from_text(posted_match.group(1))
            if job.posted_at is None:
                job.posted_at = _posted_from_text(page_text) or parse_date(page_text[:200])
        if not job.salary:
            job.salary = extract_salary(page_text) or ""

    # -- API path (kept for the day the captcha is lifted) ---------------
    def _fetch_api(self) -> list[Job]:
        settings = self._settings()
        search = self.cfg.section("search")
        runtime = self.cfg.section("runtime")

        keywords = [
            str(k) for k in search.get("keywords", [])
        ][: int(settings.get("max_queries", 10))]
        locations = search.get("locations", {}).get("naukri", ["india"])
        max_pages = int(settings.get("max_pages", 2))
        delay = float(settings.get("request_delay", 2.0))
        min_years = int(float(self.cfg["profile"].get("seniority_min_years", 0)))

        headers = {
            "appid": "109",
            "systemid": "Naukri",
            "Accept": "application/json",
            "Referer": "https://www.naukri.com/",
            "User-Agent": util.USER_AGENT,
        }

        jobs: list[Job] = []
        seen: set[str] = set()
        request_count = 0

        for keyword in keywords:
            for location in locations:
                for page_number in range(max_pages):
                    params = {
                        "noOfResults": 20,
                        "urlType": "search_by_keyword",
                        "searchType": "adv",
                        "keyword": keyword,
                        "pageNo": page_number + 1,
                        "k": keyword,
                        "l": location,
                        "experience": min_years,
                        "sort": "r",
                    }
                    try:
                        data = util.get_json(
                            ENDPOINT,
                            params=params,
                            headers=headers,
                            timeout=int(runtime.get("request_timeout", 30)),
                        )
                    except Exception as error:
                        self._note_failure(f"{keyword}@{location}", error)
                        break

                    request_count += 1
                    if not isinstance(data, dict):
                        break

                    details = data.get("jobDetails") or []
                    if not isinstance(details, list) or not details:
                        break

                    added = 0
                    for item in details:
                        job = self._parse(item)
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
        if self.failed_list:
            self.message += f"; errors: {', '.join(self.failed_list[:4])}"
        return jobs

    def _parse(self, item: dict) -> Job | None:
        title = clean_space(item.get("title"))
        if not title:
            return None

        placeholders = {
            str(p.get("type", "")).lower(): str(p.get("value", ""))
            for p in (item.get("placeholders") or [])
            if isinstance(p, dict)
        }
        location = placeholders.get("location") or item.get("location") or ""
        experience = placeholders.get("experience") or ""
        salary = placeholders.get("salary") or ""

        jd_url = str(item.get("jdURL") or "")
        if jd_url.startswith("/"):
            url = "https://www.naukri.com" + jd_url
        elif jd_url.startswith("http"):
            url = jd_url
        else:
            url = f"https://www.naukri.com/job-listings-{item.get('jobId', '')}"

        description = clean_space(
            strip_html(item.get("jobDescription") or "")
            + " "
            + str(item.get("tagsAndSkills") or "")
            + " "
            + experience
        )

        company = clean_space(item.get("companyName"))

        return Job(
            source=self.name,
            external_id=str(item.get("jobId") or url),
            title=title,
            company=company,
            location=clean_space(location),
            url=url,
            description=description,
            posted_at=parse_date(item.get("createdDate")),
            salary=clean_space(salary),
            tags=[t.strip() for t in str(item.get("tagsAndSkills") or "").split(",") if t.strip()],
            raw={"experience": experience},
        )

    def validate(self) -> list[str]:
        """Open one search page and report what the browser actually sees."""
        settings = self._settings()
        if str(settings.get("mode", "browser")).lower() == "api":
            try:
                data = util.get_json(
                    ENDPOINT,
                    params={
                        "noOfResults": 20,
                        "urlType": "search_by_keyword",
                        "searchType": "adv",
                        "keyword": "devops engineer",
                        "location": "hyderabad",
                        "pageNo": 1,
                    },
                    headers={"appid": "109", "systemid": "Naukri"},
                    timeout=20,
                )
                count = len((data or {}).get("jobDetails") or [])
                return [f"OK — {count} jobs on page 1"]
            except Exception as error:
                return [f"FAIL — {util.truncate(error, 160)}"]

        from playwright.sync_api import sync_playwright

        from ..browser import launch_context

        session_dir = self.cfg.resolve(settings.get("session_dir") or "apply/session")
        headless = bool(settings.get("headless", True))
        lines: list[str] = []
        with sync_playwright() as playwright:
            context, browser_name = launch_context(
                playwright,
                session_dir,
                headless=headless,
                browser=self.cfg.section("apply").get("browser", "auto"),
                executable_path=self.cfg.section("apply").get("browser_path", ""),
            )
            try:
                page = context.new_page()
                _mask_fingerprint(page, headless)
                url = _search_url("devops engineer", "hyderabad")
                cards = self._search_page(
                    page, url, int(float(settings.get("wait_seconds", 20)) * 1000)
                )
                body = _page_text(page, 400)
                lines.append(f"browser: {browser_name}")
                lines.append(f"cards found: {len(cards)}")
                for card in cards[:3]:
                    lines.append(f"  · {clean_space(card.get('title'))[:70]}")
                if not cards:
                    lowered = body.lower()
                    hint = "check `headless: false` and sign in once"
                    if "login" in lowered or "sign in" in lowered:
                        hint = "the page is asking for a login — run once with headless: false"
                    if "captcha" in lowered or "recaptcha" in lowered:
                        hint = "the page is serving a captcha — try headless: false"
                    if (
                        "access denied" in lowered
                        or "edgesuite" in lowered
                        or "don't have permission" in lowered
                    ):
                        hint = (
                            "Akamai turned the browser away — run once with `headless: false`, "
                            "sign in to Naukri in the window, then validate again"
                        )
                    lines.append(f"no job links on the page ({hint})")
                    lines.append(f"page text: {clean_space(body)[:200]}")
            finally:
                try:
                    context.close()
                except Exception:
                    pass
        return lines
