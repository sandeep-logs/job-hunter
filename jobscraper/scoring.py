from __future__ import annotations

import re
from datetime import date
from typing import Iterable

from .models import Job

BOARD_SOURCES = {"linkedin", "naukri", "indeed", "glassdoor", "wellfound", "instahyre", "cutshort"}


def _contains_term(text: str, term: str) -> bool:
    """Substring match, but use word boundaries for short alphanumeric skills.

    This stops 'ai' matching 'email', 'ml' matching 'html', 'aws' matching
    'laws', and similar false positives.
    """
    if not term:
        return False
    term = term.lower()
    if len(term) <= 4 and term.isalnum():
        return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) is not None
    return term in text


def _contains_any(text: str, terms: Iterable[str]) -> bool:
    return any(_contains_term(text, str(term)) for term in terms)


def company_excluded(company: str, cfg) -> bool:
    """True when `company` matches any term in search.exclude_companies."""
    excluded = [
        str(term).strip().lower()
        for term in (cfg.section("search").get("exclude_companies", []) or [])
        if str(term).strip()
    ]
    if not excluded:
        return False
    return _contains_any((company or "").lower(), excluded)


def title_relevant(job: Job, cfg) -> bool:
    profile = cfg["profile"]
    title = (job.title or "").lower()

    if _contains_any(title, profile.get("titles_exclude", [])):
        return False
    if _contains_any(title, list(profile.get("titles_primary", [])) + list(profile.get("titles_ai", []))):
        return True
    if _contains_any(title, profile.get("titles_related_terms", [])):
        return True
    return False


INDIA_LOCATION_PATTERNS = [
    r"\bindia\b",
    r"\bhyderabad\b",
    r"\bbengaluru\b",
    r"\bbangalore\b",
    r"\bpune\b",
    r"\bmumbai\b",
    r"\bchennai\b",
    r"\bgurgaon\b",
    r"\bgurugram\b",
    r"\bnoida\b",
    r"\bnew delhi\b",
    r"\bdelhi\b",
    r"\bkolkata\b",
    r"\bahmedabad\b",
    r"\bjaipur\b",
    r"\bkochi\b",
    r"\btrivandrum\b",
    r"\bindore\b",
    r"\bcoimbatore\b",
]

# A posting is treated as out of reach when its location names one of these
# and does not mention India. Without this, "Remote - US" roles pass a naive
# remote check and flood the tracker.
FOREIGN_LOCATION_PATTERNS = [
    r"\bunited states\b",
    r"\bu\.?s\.?a?\b",
    r"\bcanada\b",
    r"\bunited kingdom\b",
    r"\bu\.?k\.?\b",
    r"\bemea\b",
    r"\beurope\b",
    r"\bgermany\b",
    r"\bfrance\b",
    r"\bnetherlands\b",
    r"\bpoland\b",
    r"\bisrael\b",
    r"\baustralia\b",
    r"\bsingapore\b",
    r"\bjapan\b",
    r"\bbrazil\b",
    r"\bmexico\b",
    r"\bbelgium\b",
    r"\bcroatia\b",
    r"\bfinland\b",
    r"\bireland\b",
    r"\bsweden\b",
    r"\bswitzerland\b",
    r"\bdenmark\b",
    r"\bnorway\b",
    r"\bspain\b",
    r"\bitaly\b",
    r"\bportugal\b",
    r"\baustria\b",
    r"\bnew zealand\b",
    r"\bsouth korea\b",
    r"\bhong kong\b",
    r"\btaiwan\b",
    r"\bcalifornia\b",
    r"\bnew york\b",
    r"\bseattle\b",
    r"\btexas\b",
    r"\bmaryland\b",
    r"\bvirginia\b",
    r"\bwashington\b",
    r"\bsan francisco\b",
    r"\bbay area\b",
    r"\bchicago\b",
    r"\bboston\b",
    r"\baustin\b",
    r"\blos angeles\b",
    r"\bdenver\b",
    r"\batlanta\b",
    r"\bdallas\b",
    r"\btoronto\b",
    r"\bvancouver\b",
    r"\blondon\b",
    r"\bdublin\b",
    r"\bberlin\b",
    r"\bparis\b",
    r"\bamsterdam\b",
    r"\bmadrid\b",
    r"\bbarcelona\b",
    r"\bstockholm\b",
    r"\bcopenhagen\b",
    r"\bzurich\b",
    r"\bmunich\b",
    r"\bwarsaw\b",
    r"\bprague\b",
    r"\bathens\b",
    r"\bbelgrade\b",
    r"\bistanbul\b",
    r"\bdubai\b",
    r"\babu dhabi\b",
    r"\bdoha\b",
    r"\briyadh\b",
    r"\btel aviv\b",
    r"\bsydney\b",
    r"\bmelbourne\b",
    r"\bauckland\b",
    r"\btokyo\b",
    r"\bseoul\b",
    r"\bshanghai\b",
    r"\bbeijing\b",
    r"\bshenzhen\b",
    r"\bkuala lumpur\b",
    r"\bjakarta\b",
    r"\bmanila\b",
    r"\bbangkok\b",
    r"\bho chi minh\b",
    r"\bbuenos aires\b",
    r"\bsao paulo\b",
    r"\bmexico city\b",
    r"\bbogota\b",
    r"\bsantiago\b",
    r"\blima\b",
    r"\bmontevideo\b",
    r"\bcosta rica\b",
    r"\bkuwait\b",
    r"\bqatar\b",
    r"\bgreece\b",
]

GLOBAL_LOCATION_PATTERNS = [
    r"\bworldwide\b",
    r"\banywhere\b",
    r"\bglobal\b",
    r"\bapac\b",
    r"\basia\b",
    r"\binternational\b",
]

_FOREIGN_REMOTE_TARGET = (
    r"(?:us|u\.s\.|usa|united states|uk|united kingdom|eu|europe|emea|"
    r"canada|australia|germany|ireland|netherlands|singapore|north america|latam|americas)"
)

STRICT_FOREIGN_PATTERNS = [
    rf"must be (?:located|based|residing|resident|living) in (?:the )?{_FOREIGN_REMOTE_TARGET}\b",
    rf"(?:position|role|work) must be performed (?:from )?(?:within|in) (?:the )?{_FOREIGN_REMOTE_TARGET}\b",
    rf"(?:only (?:open to|considering)|open only to|hiring only in|available only in) (?:candidates|applicants|residents|those)?\s*(?:located |based |residing )?in (?:the )?{_FOREIGN_REMOTE_TARGET}\b",
    rf"(?:remote\s*[-–:/(]\s*|remote\s+(?:within|in|across|from)\s+(?:the\s+)?){_FOREIGN_REMOTE_TARGET}\b",
    rf"\b{_FOREIGN_REMOTE_TARGET}[- ]only\b",
    rf"\b(?:us|u\.s\.|usa|uk|eu|canada|canadian|australia|emea)[- ]based\b",
    rf"\b(?:authorized|eligible|legally permitted) to work in (?:the )?{_FOREIGN_REMOTE_TARGET}\b",
    r"\b(?:u\.s\.|us|united states|uk|canadian|australian) (?:citizen|citizenship|work authorization|permanent resident)\b",
]


def _matches(text: str, patterns: list[str]) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


COUNTRY_ALIASES: dict[str, list[str]] = {
    "india": INDIA_LOCATION_PATTERNS,
    "united states": [
        r"\bunited states\b", r"\bu\.?s\.?a?\b", r"\bcalifornia\b", r"\bnew york\b",
        r"\bseattle\b", r"\btexas\b", r"\bmaryland\b", r"\bvirginia\b",
        r"\bwashington\b", r"\bsan francisco\b", r"\bbay area\b", r"\bchicago\b",
        r"\bboston\b", r"\baustin\b", r"\blos angeles\b", r"\bdenver\b",
        r"\batlanta\b", r"\bdallas\b",
    ],
    "us": [r"\bunited states\b", r"\bu\.?s\.?a?\b"],
    "usa": [r"\bunited states\b", r"\bu\.?s\.?a?\b"],
    "united kingdom": [r"\bunited kingdom\b", r"\bu\.?k\.?\b", r"\blondon\b"],
    "uk": [r"\bunited kingdom\b", r"\bu\.?k\.?\b", r"\blondon\b"],
    "canada": [r"\bcanada\b", r"\btoronto\b", r"\bvancouver\b"],
    "germany": [r"\bgermany\b", r"\bberlin\b", r"\bmunich\b"],
    "australia": [r"\baustralia\b", r"\bsydney\b", r"\bmelbourne\b"],
}


def _home_patterns(work: dict) -> list[str]:
    home_countries = [str(c).strip().lower() for c in work.get("home_countries", []) if str(c).strip()]
    hybrid_cities = [str(c).strip().lower() for c in work.get("hybrid_cities", []) if str(c).strip()]
    onsite_cities = [str(c).strip().lower() for c in work.get("onsite_cities", []) if str(c).strip()]

    patterns: list[str] = []
    for term in home_countries + hybrid_cities + onsite_cities:
        patterns.append(rf"\b{re.escape(term)}\b")
        patterns.extend(COUNTRY_ALIASES.get(term, []))

    # If the user configured local cities without naming home_countries, infer
    # the matching country aliases so country-level remote jobs also qualify.
    if not home_countries and (hybrid_cities or onsite_cities):
        for city in hybrid_cities + onsite_cities:
            for country_pats in COUNTRY_ALIASES.values():
                if any(re.search(pat, city) for pat in country_pats):
                    patterns.extend(country_pats)
    return list(dict.fromkeys(patterns))


def _foreign_patterns(home_patterns: list[str], work: dict) -> list[str]:
    exclude_regions = [str(c).strip().lower() for c in work.get("exclude_regions", []) if str(c).strip()]
    remote_exclude = [str(c).strip().lower() for c in work.get("remote_exclude_terms", []) if str(c).strip()]

    home_set = set(home_patterns)
    patterns: list[str] = []
    for term in exclude_regions + remote_exclude:
        pat = rf"\b{re.escape(term)}\b"
        if pat not in home_set:
            patterns.append(pat)

    if home_patterns:
        all_known = INDIA_LOCATION_PATTERNS + FOREIGN_LOCATION_PATTERNS
        for pat in all_known:
            if pat not in home_set:
                patterns.append(pat)
    return patterns


def _description_is_foreign(description: str, home_patterns: list[str], work: dict) -> bool:
    """True when the JD restricts a 'Remote' role to a foreign country/region."""
    if not description or not home_patterns:
        return False

    patterns = list(STRICT_FOREIGN_PATTERNS)
    for term in work.get("remote_exclude_terms", []) or []:
        cleaned = str(term).strip().lower()
        if cleaned:
            patterns.append(rf"\b{re.escape(cleaned)}\b")

    for pattern in patterns:
        for match in re.finditer(pattern, description):
            window = description[max(0, match.start() - 60) : match.end() + 60]
            if not _matches(window, home_patterns):
                return True
    return False


def _location_verdict(job: Job, cfg=None) -> str:
    """home | foreign | global | remote | unknown — judged from location and configured region."""
    work = cfg.section("search").get("work_mode", {}) if cfg is not None else {}
    home_patterns = _home_patterns(work)
    foreign_patterns = _foreign_patterns(home_patterns, work)

    location = (job.location or "").strip().lower()
    description = (job.description or "").strip().lower()
    title = (job.title or "").lower()

    if home_patterns and _matches(location, home_patterns):
        return "home"
    if foreign_patterns and _matches(location, foreign_patterns):
        return "foreign"
    if _matches(location, GLOBAL_LOCATION_PATTERNS):
        if foreign_patterns and _matches(title, foreign_patterns):
            return "foreign"
        if _description_is_foreign(description, home_patterns, work):
            return "foreign"
        return "global"
    if re.search(r"\b(remote|distributed|home[- ]based|work from home|wfh)\b", location):
        if foreign_patterns and _matches(title, foreign_patterns):
            return "foreign"
        if _description_is_foreign(description, home_patterns, work):
            return "foreign"
        return "remote"

    if not location:
        if re.search(r"\b(remote|work from home|wfh)\b", description):
            if _description_is_foreign(description, home_patterns, work):
                return "foreign"
            return "remote"
        return "unknown"

    # When no home_countries/cities are configured, any non-excluded location is acceptable.
    return "foreign" if home_patterns else "home"


def location_fit(job: Job, cfg) -> tuple[float, bool]:
    """Return (location score 0-1, hard_fail) from search.work_mode rules."""
    work = cfg.section("search").get("work_mode", {})
    mode = (job.work_mode or "unknown").lower()
    text = f"{job.location or ''} {(job.description or '').lower()}".lower()

    home_countries = [str(c).strip().lower() for c in work.get("home_countries", []) if str(c).strip()]
    hybrid_cities = [str(c).strip().lower() for c in work.get("hybrid_cities", []) if str(c).strip()]
    onsite_cities = [str(c).strip().lower() for c in work.get("onsite_cities", []) if str(c).strip()]
    verdict = _location_verdict(job, cfg)

    if mode == "remote":
        if not work.get("allow_remote", True):
            return 0.0, True
        if verdict == "foreign":
            return 0.0, True
        if verdict in {"home", "global"}:
            return 1.0, False
        if verdict == "remote":
            return 0.85, False
        return 0.65, False

    if mode == "hybrid":
        if not work.get("allow_hybrid", True):
            return 0.0, True
        if verdict == "foreign":
            return 0.0, True
        if hybrid_cities:
            return (1.0, False) if _contains_any(text, hybrid_cities) else (0.0, True)
        return (0.85, False) if verdict in {"home", "global"} else (0.0, True)

    if mode == "onsite":
        if not work.get("allow_onsite", False):
            return 0.0, True
        if verdict == "foreign":
            return 0.0, True
        if onsite_cities:
            return (1.0, False) if _contains_any(text, onsite_cities) else (0.0, True)
        return (1.0, False) if verdict == "home" else (0.0, True)

    # Unknown mode: the location decides.
    if verdict == "foreign":
        return 0.0, True
    if hybrid_cities and _contains_any(text, hybrid_cities):
        return 0.60, False
    if verdict == "home":
        location = (job.location or "").lower()
        target_cities = hybrid_cities + (onsite_cities if work.get("allow_onsite", False) else [])
        if not target_cities:
            return 0.75, False
        if any(city in location for city in target_cities):
            return 0.60, False
        if any(
            location.strip() in {c, f"{c} remote", f"remote, {c}", f"remote - {c}"}
            for c in home_countries
        ):
            return 0.55, False
        return 0.0, True
    if verdict in {"global", "remote"}:
        return 0.85, False
    return 0.35, False


def _exclude(job: Job, reason: str) -> Job:
    job.excluded = reason
    return job


def score_job(job: Job, cfg) -> Job:
    profile = cfg["profile"]
    scoring = cfg.section("scoring")
    search = cfg.section("search")
    today = date.today()

    title = (job.title or "").lower()
    full = f"{title} {job.location or ''} {job.description or ''}".lower()

    # ---------------------------------------------------------- exclusions
    for term in profile.get("titles_exclude", []):
        if _contains_term(title, str(term)):
            return _exclude(job, f"title contains '{term}'")

    for term in search.get("exclude_keywords", []):
        if _contains_term(full, str(term)):
            return _exclude(job, f"contains '{term}'")

    if company_excluded(job.company, cfg):
        return _exclude(job, "company excluded in config")

    if job.posted_at is not None:
        age = (today - job.posted_at).days
        if job.source in BOARD_SOURCES and age > int(search.get("max_age_days", 30)):
            return _exclude(job, f"posted {age} days ago")

    min_years = float(profile.get("seniority_min_years", 0))
    max_years = float(profile.get("seniority_max_years", 99))
    if job.required_years is not None:
        if job.required_years < min_years:
            return _exclude(job, f"asks only {job.required_years:g} years")
        if job.required_years > max_years:
            return _exclude(job, f"asks {job.required_years:g} years")

    location_score, hard_fail = location_fit(job, cfg)
    if hard_fail:
        return _exclude(job, "work mode/location does not fit")

    if not title_relevant(job, cfg):
        return _exclude(job, "title does not match target roles")

    # ---------------------------------------------------------- skills
    skill_weights: dict[str, float] = {}
    for skill in profile.get("skills_core", []):
        skill_weights[str(skill).lower()] = 1.0
    for skill in profile.get("skills_high_value", []):
        skill_weights[str(skill).lower()] = 2.0

    present = [skill for skill in skill_weights if _contains_term(full, skill)]
    matched_weight = sum(skill_weights[skill] for skill in present)
    skills_target = max(1.0, float(scoring.get("skills_target_weight", 10)))
    skills_score = min(1.0, matched_weight / skills_target)

    # ---------------------------------------------------------- AI richness
    ai_terms = sorted({str(t).lower() for t in profile.get("skills_ai", [])}, key=len, reverse=True)
    ai_matched: list[str] = []
    ai_weight = 0.0
    for term in ai_terms:
        if not _contains_term(full, term):
            continue
        if any(term in existing for existing in ai_matched):
            continue  # avoid counting 'ai agent' when 'ai agents' already matched
        ai_matched.append(term)
        ai_weight += 1.5 if _contains_term(title, term) else 1.0

    ai_target = max(0.5, float(scoring.get("ai_target_weight", 3.5)))
    ai_score = min(1.0, ai_weight / ai_target)

    # ---------------------------------------------------------- role fit
    is_ai_title = _contains_any(title, profile.get("titles_ai", []))
    if is_ai_title:
        role_score = 1.0
    elif _contains_any(title, profile.get("titles_primary", [])):
        role_score = 1.0
    elif _contains_any(title, profile.get("titles_related_terms", [])):
        role_score = 0.72
    elif "engineer" in title:
        role_score = 0.30
    else:
        role_score = 0.0

    # ---------------------------------------------------------- seniority
    seniority_map = {
        "lead": 1.00,
        "senior": 1.00,
        "mid": 0.68,
        "manager": 0.35,
        "junior": 0.0,
        "unknown": 0.60,
    }
    seniority_score = seniority_map.get(job.seniority, 0.60)
    years_experience = float(profile.get("years_experience", 0))
    if job.required_years is not None:
        if job.required_years <= years_experience + 1:
            seniority_score = min(1.0, seniority_score + 0.05)
        if job.required_years >= years_experience + 4:
            seniority_score *= 0.85

    # ---------------------------------------------------------- recency
    if job.posted_at is None:
        recency_score = 0.60
    else:
        age = max(0, (today - job.posted_at).days)
        if age <= 2:
            recency_score = 1.00
        elif age <= 7:
            recency_score = 0.85
        elif age <= 14:
            recency_score = 0.55
        elif age <= 30:
            recency_score = 0.30
        else:
            recency_score = 0.0

    # ---------------------------------------------------------- total
    weights = scoring.get("weights", {})
    total = (
        float(weights.get("skills", 0.36)) * skills_score
        + float(weights.get("role", 0.20)) * role_score
        + float(weights.get("ai", 0.22)) * ai_score
        + float(weights.get("seniority", 0.08)) * seniority_score
        + float(weights.get("location", 0.09)) * location_score
        + float(weights.get("recency", 0.05)) * recency_score
    )

    boosts = scoring.get("ai_boost_points", {})
    boost = 0.0
    if ai_score >= 0.70:
        boost = float(boosts.get("strong", 8))
    elif ai_score >= 0.35:
        boost = float(boosts.get("moderate", 5))

    job.score = round(min(100.0, total * 100 + boost), 1)
    job.match_label = _label(job.score)
    job.ai_rich = bool(ai_score >= 0.35 or is_ai_title)

    job.matched_skills = [
        skill for skill in sorted(present, key=lambda s: (-skill_weights[s], s))
    ][:10]

    reasons: list[str] = []
    if job.matched_skills:
        reasons.append("skills: " + ", ".join(job.matched_skills[:6]))
    if job.ai_rich:
        reasons.append("AI-rich")
    mode = (job.work_mode or "unknown").replace("onsite", "on-site")
    if mode != "unknown":
        reasons.append(mode)
    if job.seniority in {"senior", "lead"}:
        reasons.append(job.seniority)
    if job.required_years:
        reasons.append(f"{job.required_years:g}+ yrs")
    job.reasons = " • ".join(reasons)

    return job


def _label(score: float) -> str:
    if score >= 85:
        return "Excellent"
    if score >= 75:
        return "Strong"
    if score >= 65:
        return "Good"
    if score >= 60:
        return "Fair"
    return "Weak"
