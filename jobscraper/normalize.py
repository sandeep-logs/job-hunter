from __future__ import annotations

import html
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

try:
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover - bs4 is a hard dependency in practice
    BeautifulSoup = None  # type: ignore


def clean_space(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def as_text(value: Any) -> str:
    """Flatten a string, list or dict into readable text.

    Loose job APIs return the same field as a string one day and as a list of
    objects the next (Himalayas' locationRestrictions, HiringCafe's locations).
    This keeps the parsers from caring which.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return clean_space(value)
    if isinstance(value, (list, tuple, set)):
        parts = [as_text(item) for item in value]
        return clean_space(", ".join(part for part in parts if part))
    if isinstance(value, dict):
        for key in (
            "name",
            "formatted_address",
            "label",
            "title",
            "city",
            "country",
            "location",
            "value",
        ):
            if value.get(key):
                text = as_text(value[key])
                if text:
                    return text
        return ""
    return clean_space(value)


def strip_html(value: Any) -> str:
    """Turn HTML fragments into readable plain text."""
    if value is None:
        return ""
    text = str(value)
    if "<" in text and ">" in text and BeautifulSoup is not None:
        try:
            text = BeautifulSoup(text, "lxml").get_text(" ")
        except Exception:
            text = re.sub(r"<[^>]+>", " ", text)
    elif "<" in text and ">" in text:
        text = re.sub(r"<[^>]+>", " ", text)
    return clean_space(html.unescape(text))


def norm_company(value: Any) -> str:
    s = unicodedata.normalize("NFKD", str(value or ""))
    s = s.encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"\b(inc|incorporated|ltd|limited|llc|corp|corporation|co|gmbh|plc|pvt|private|technologies|technology|solutions|systems|labs)\b", " ", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return clean_space(s)


_TITLE_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_TITLE_EXPERIENCE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:to|-|–)\s*\d+(?:\.\d+)?\s*(?:yrs?|years?)\b"
    r"|\b\d+\s*\+\s*(?:yrs?|years?)\b"
    r"|\b\d+\s*(?:yrs?|years?)\b"
)
_TITLE_NOISE = re.compile(
    r"\b(?:urgent|hiring|opening|openings|for|immediate|joiners?|joinee|apply|now|"
    r"vacancy|vacancies|requirement|requirements|required|wfh|remote|onsite|"
    r"hybrid|fulltime|parttime|contract|permanent|jobs?|positions?|roles?|"
    r"opportunity|opportunities)\b"
)
_TITLE_CITY = re.compile(
    r"\b(?:hyderabad|bengaluru|bangalore|pune|mumbai|chennai|delhi|noida|"
    r"gurgaon|gurugram|kolkata|ahmedabad|india|remote)\b"
)


def norm_title(value: Any) -> str:
    """Reduce a title to the words that identify the role.

    Boards decorate the same posting differently — "Urgent Opening for
    DevOps Engineer (Hyderabad)", "Senior DevOps Engineer - Remote",
    "DevOps Engineer | Acme" — and those decorations must not create a
    second tracker row for the same job. Seniority words are kept on
    purpose: a company posting both "DevOps Engineer" and "Lead DevOps
    Engineer" is advertising two different roles.
    """
    s = str(value or "").lower()
    s = s.replace("sr.", "senior").replace("sr ", "senior ")
    s = s.replace("jr.", "junior").replace("jr ", "junior ")
    s = s.replace("&", " and ")

    # The part before a pipe is the title; everything after is usually the
    # company or a location.
    s = s.split("|", 1)[0]
    s = _TITLE_BRACKETS.sub(" ", s)
    s = _TITLE_EXPERIENCE.sub(" ", s)

    # "DevOps Engineer - Hyderabad" / "DevOps Engineer - Remote" keep only
    # the role; "DevOps Engineer - Azure" keeps the qualifier.
    parts = re.split(r"\s+[-–]\s+", s)
    kept = [parts[0]]
    kept.extend(part for part in parts[1:] if not _TITLE_CITY.search(part))
    s = " ".join(kept)

    s = _TITLE_NOISE.sub(" ", s)
    s = re.sub(r"[^a-z0-9+# ]+", " ", s)
    return clean_space(s)


def detect_work_mode(title: str = "", location: str = "", description: str = "") -> str:
    """Best-effort work-mode detection.

    The title and location are authoritative; the description is only used
    when they are silent. Otherwise a single boilerplate line like "we offer
    hybrid working" would reclassify every remote role as hybrid.
    """
    headline = f"{title or ''} {location or ''}".lower()
    body = (description or "").lower()

    if re.search(r"\bhybrid\b", headline):
        return "hybrid"
    if re.search(r"\b(remote|wfh|work from home|home[- ]based|anywhere)\b", headline):
        return "remote"
    if re.search(r"\b(on[- ]?site|in[- ]office|in[- ]person)\b", headline):
        return "onsite"

    if re.search(r"\b(fully[- ]remote|remote[- ]first|100% remote|work from home|home[- ]based|wfh|telecommut\w*|remote[- ]friendly|anywhere)\b", body):
        return "remote"
    if re.search(r"\bhybrid\b", body):
        return "hybrid"
    if re.search(r"\b(on[- ]?site|in[- ]office|in[- ]person)\b", body):
        return "onsite"
    return "unknown"


def detect_seniority(title: str) -> str:
    t = (title or "").lower()
    if any(k in t for k in ("intern", "fresher", "graduate", "junior", "jr", "trainee", "apprentice")):
        return "junior"
    if any(k in t for k in ("principal", "staff", "lead", "head", "director", "vp", "vice president", "chief")):
        return "lead"
    if re.search(r"\b(senior|sr)\b", t):
        return "senior"
    if "manager" in t:
        return "manager"
    return "mid"


_COMPANY_AGE_RE = re.compile(
    r"\b(?:over|for|after|nearly|almost|more than)?\s*\d+\+?\s*(?:years?|yrs?)\s+"
    r"(?:in\s+business|of\s+history|in\s+the\s+industry|old|ago)\b"
)
_OPTIONAL_YEARS_RE = re.compile(
    r"\b(?:preferred|nice to have|bonus|desirable|advantage|a plus|ideal(?:ly)?)\b"
)


_YEARS_UNIT = r"(?:years?|yrs?)'?"
_YEARS_PATTERN = re.compile(
    rf"(?:"
    rf"(?P<range>\d+(?:\.\d+)?)\s*(?:\+|plus)?\s*(?:-|to)\s*\d+(?:\.\d+)?\s*\+?\s*{_YEARS_UNIT}"
    rf"|(?P<plus>\d+(?:\.\d+)?)\s*\+\s*{_YEARS_UNIT}"
    rf"|(?:minimum|min\.?|at\s+least)\s*(?:of\s*)?(?P<min>\d+(?:\.\d+)?)\s*{_YEARS_UNIT}"
    rf"|(?P<exp>\d+(?:\.\d+)?)\s*{_YEARS_UNIT}\s*(?:of\s*)?(?:experience|exp\.?)"
    rf"|(?P<in>\d+(?:\.\d+)?)\s*{_YEARS_UNIT}\s*(?:in|with|working)\b"
    rf")"
)


def parse_required_years(text: str) -> Optional[float]:
    """Extract the highest required years-of-experience gate from a posting."""
    if not text:
        return None
    t = str(text).lower().replace("–", "-").replace("—", "-")
    t = _COMPANY_AGE_RE.sub(" ", t)
    required: list[float] = []
    optional: list[float] = []
    for match in _YEARS_PATTERN.finditer(t):
        raw = next((g for g in match.groups() if g is not None), None)
        if raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if not (0 <= value <= 20):
            continue
        context = f"{t[max(0, match.start() - 20) : match.start()]} {t[match.end() : match.end() + 35]}"
        if _OPTIONAL_YEARS_RE.search(context):
            optional.append(value)
        else:
            required.append(value)
    if required:
        return max(required)
    return min(optional) if optional else None


_REL_AGO = re.compile(r"(\d+)\s*(minute|hour|day|week|month)s?\s+ago", re.I)


def parse_date(value: Any, now: Optional[date] = None) -> Optional[date]:
    """Parse ISO dates, epoch seconds/ms, and relative phrases like '3 days ago'."""
    if value in (None, "", 0):
        return None
    today = now or date.today()

    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    if isinstance(value, (int, float)):
        return _epoch_to_date(float(value))

    text = clean_space(value).lower()
    if not text:
        return None

    if text in {"today", "just posted", "just now", "new", "posted today"}:
        return today
    if text in {"yesterday", "posted yesterday"}:
        return today - timedelta(days=1)

    if re.fullmatch(r"\d{10,13}", text):
        return _epoch_to_date(float(text))

    match = _REL_AGO.search(text.replace("+", ""))
    if match:
        amount = int(match.group(1))
        unit = match.group(2).lower()
        days = amount * {"minute": 0, "hour": 0, "day": 1, "week": 7, "month": 30}[unit]
        return today - timedelta(days=days)

    # ISO or common date formats
    cleaned = text.replace("z", "+00:00")
    try:
        return datetime.fromisoformat(cleaned).date()
    except ValueError:
        pass
    try:
        from dateutil import parser as date_parser

        return date_parser.parse(text, fuzzy=True).date()
    except Exception:
        return None


def _epoch_to_date(value: float) -> Optional[date]:
    try:
        if value > 10_000_000_000:  # milliseconds
            value = value / 1000.0
        return datetime.fromtimestamp(value, tz=timezone.utc).date()
    except (OverflowError, OSError, ValueError):
        return None


def extract_salary(text: str) -> str:
    if not text:
        return ""
    patterns = [
        r"(?:₹|rs\.?|inr)\s*[\d,.]+\s*(?:-|to)\s*(?:₹|rs\.?|inr)?\s*[\d,.]+\s*(?:lpa|lakhs?|lacs?|per annum|pa)?",
        r"(?:₹|rs\.?|inr)\s*[\d,.]+\s*(?:lpa|lakhs?|lacs?|per annum|pa)",
        r"\$[\d,.]+\s*(?:-|to)\s*\$?[\d,.]+\s*(?:per year|/yr|annually)?",
        r"\$[\d,.]+\s*(?:per year|/yr|annually)",
        r"[\d,.]+\s*(?:-|to)\s*[\d,.]+\s*(?:lpa|lakhs?|lacs?)",
        r"[\d,.]+\s*(?:lpa|lakhs?|lacs?)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            return clean_space(match.group(0))[:60]
    return ""


def location_city(location: str) -> str:
    first = clean_space(location).split(",")[0]
    return first.strip().lower()
