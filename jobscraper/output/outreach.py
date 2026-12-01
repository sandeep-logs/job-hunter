from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from urllib.parse import quote_plus

from ..models import Job
from .excel import read_existing as read_excel, write as write_excel
from .sheets import update_status

log = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

_IGNORED_EMAIL_PREFIXES = (
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "support",
    "privacy",
    "legal",
    "security",
    "abuse",
    "info",
)

_IGNORED_EMAIL_DOMAINS = (
    "example.com",
    "sentry.io",
    "wixpress.com",
    "w3.org",
    "schema.org",
)

_IMAGE_TLDS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")


def extract_emails(text: str) -> list[str]:
    """Extract plausible hiring contact emails from a job description."""
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in _EMAIL_RE.findall(text):
        email = match.strip().rstrip(".")
        lower = email.lower()
        if lower in seen or lower.endswith(_IMAGE_TLDS):
            continue
        local, _, domain = lower.partition("@")
        if local in _IGNORED_EMAIL_PREFIXES:
            continue
        if any(domain == bad or domain.endswith(f".{bad}") for bad in _IGNORED_EMAIL_DOMAINS):
            continue
        seen.add(lower)
        found.append(email)
    return found


def build_manager_search_url(company: str) -> str:
    """Build a 1-click LinkedIn People Search URL for hiring managers at `company`."""
    cleaned = (company or "").strip()
    if not cleaned:
        return ""
    query = (
        f'"{cleaned}" '
        '("Engineering Manager" OR "Head of DevOps" OR "Platform" OR "DevSecOps" OR "Technical Recruiter")'
    )
    return f"https://www.linkedin.com/search/results/people/?keywords={quote_plus(query)}"


def enrich_outreach_fields(job: Job) -> None:
    """Populate public hiring contacts (LinkedIn team + JD emails) and manager search URL."""
    parts: list[str] = []
    existing_contact = (job.hiring_contact or "").strip()
    if existing_contact:
        parts.append(existing_contact)

    for email in extract_emails(job.description):
        if email.lower() not in existing_contact.lower():
            parts.append(email)

    job.hiring_contact = " | ".join(parts)
    if not job.find_manager_url:
        job.find_manager_url = build_manager_search_url(job.company)


def save_descriptions_cache(jobs: list[Job], path: Path, max_entries: int = 500) -> None:
    """Persist full JDs of surviving matches locally so an LLM assistant can draft outreach."""
    try:
        cache: dict[str, dict] = {}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cache = loaded
            except Exception:
                cache = {}

        for job in jobs:
            if not job.uid:
                continue
            cache[job.uid] = {
                "uid": job.uid,
                "dedupe_key": job.dedupe_key,
                "title": job.title,
                "company": job.company,
                "location": job.location,
                "work_mode": job.work_mode,
                "score": round(float(job.score or 0), 1),
                "url": job.url,
                "matched_skills": list(job.matched_skills),
                "reasons": job.reasons,
                "hiring_contact": job.hiring_contact,
                "find_manager_url": job.find_manager_url,
                "last_seen": job.last_seen,
                "description": (job.description or "")[:6000],
            }

        if len(cache) > max_entries:
            sorted_items = sorted(
                cache.items(),
                key=lambda item: (str(item[1].get("last_seen", "")), float(item[1].get("score", 0))),
                reverse=True,
            )[:max_entries]
            cache = dict(sorted_items)

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception as error:
        log.debug("Could not save descriptions cache: %s", error)


def write_outreach_updates(cfg, updates: list[dict]) -> tuple[int, bool]:
    """Write Outreach Draft / Hiring Contact updates to both Excel and Google Sheets."""
    if not updates:
        return 0, False

    by_id = {str(u.get("Job ID") or "").strip(): u for u in updates if u.get("Job ID")}
    by_dedupe = {str(u.get("Dedupe Key") or "").strip(): u for u in updates if u.get("Dedupe Key")}

    excel_updated = 0
    xlsx_path = cfg.resolve(cfg.section("output").get("xlsx_backup", "data/jobs_latest.xlsx"))
    excel_rows = read_excel(xlsx_path)
    if excel_rows:
        for row in excel_rows:
            uid = str(row.get("Job ID") or "").strip()
            dedupe = str(row.get("Dedupe Key") or "").strip()
            patch = by_id.get(uid) or by_dedupe.get(dedupe)
            if not patch:
                continue
            changed = False
            for field in ("Outreach Draft", "Hiring Contact"):
                val = str(patch.get(field) or "").strip()
                if val and str(row.get(field) or "").strip() != val:
                    row[field] = val
                    changed = True
            if changed:
                excel_updated += 1
        if excel_updated:
            write_excel(xlsx_path, excel_rows)

    sheets_updated = False
    sheets_cfg = cfg.section("google_sheets")
    if sheets_cfg.get("enabled") and str(sheets_cfg.get("spreadsheet_id") or "").strip():
        try:
            touched = update_status(cfg, updates)
            sheets_updated = touched > 0
        except Exception as error:
            log.warning("Could not sync outreach updates to Google Sheets: %s", error)

    return excel_updated, sheets_updated
