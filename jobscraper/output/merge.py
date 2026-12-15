from __future__ import annotations

from datetime import date

from ..models import Job
from ..scoring import _contains_any
from .columns import COLUMNS, job_to_row, normalize_row


def _repair_apply_link(row: dict) -> None:
    """Fix relative HiringCafe /applyclick/... paths stored in older tracker rows."""
    url = str(row.get("Apply Link") or "").strip()
    source = str(row.get("Source") or "").strip().lower()
    if url.startswith("/") and (source == "hiringcafe" or url.startswith("/applyclick/")):
        row["Apply Link"] = f"https://hiringcafe.com{url}"


def merge_history(
    current_jobs: list[Job],
    existing_rows: list[dict],
    today: date | None = None,
    history_days: int = 10,
    min_score: float | None = None,
    exclude_companies: list[str] | None = None,
) -> list[dict]:
    """Merge this run into the cumulative tracker.

    The user owns only the Status and Notes columns. Everything else is
    refreshed, and First Seen survives across runs. Historical rows are kept
    even when a source fails to return them again, so the sheet stays a full
    application tracker rather than a snapshot.
    """
    today_iso = (today or date.today()).isoformat()

    by_uid = {str(row.get("Job ID", "")).strip(): row for row in existing_rows if row.get("Job ID")}
    by_dedupe = {
        str(row.get("Dedupe Key", "")).strip(): row
        for row in existing_rows
        if row.get("Dedupe Key")
    }

    output: list[dict] = []
    consumed_ids: set[str] = set()

    for job in current_jobs:
        job.first_seen = job.first_seen or today_iso
        job.last_seen = today_iso

        row = job_to_row(job)
        old = by_uid.get(job.uid) or by_dedupe.get(job.dedupe_key)

        if old:
            row["Status"] = old.get("Status") or "New"
            row["Notes"] = old.get("Notes") or ""
            row["First Seen"] = old.get("First Seen") or today_iso
            row["Hiring Contact"] = old.get("Hiring Contact") or row.get("Hiring Contact") or ""
            row["Find Manager"] = row.get("Find Manager") or old.get("Find Manager") or ""
            row["Outreach Draft"] = old.get("Outreach Draft") or row.get("Outreach Draft") or ""
            if not row.get("Posted"):
                row["Posted"] = old.get("Posted", "")
            if old.get("Job ID"):
                consumed_ids.add(str(old.get("Job ID")))
        else:
            row["Status"] = "New"
            row["Notes"] = ""
            row["First Seen"] = today_iso

        row["Last Seen"] = today_iso
        output.append(row)
        consumed_ids.add(job.uid)

    cutoff = (today or date.today()).toordinal() - max(0, int(history_days))
    excluded_terms = [
        str(term).strip().lower()
        for term in (exclude_companies or [])
        if str(term).strip()
    ]

    for old in existing_rows:
        old_id = str(old.get("Job ID", ""))
        if old_id and old_id in consumed_ids:
            continue

        status = str(old.get("Status", "") or "New").strip()

        if excluded_terms and status in {"", "New"}:
            old_company = str(old.get("Company") or "").lower()
            if _contains_any(old_company, excluded_terms):
                continue

        # A row nobody has touched that no longer clears the score floor is
        # dropped: raising min_score should clean out the rows the old floor
        # let in. Anything acted on is kept regardless of score.
        if min_score is not None and status in {"", "New"}:
            try:
                if float(old.get("Match Score") or 0) < float(min_score):
                    continue
            except (TypeError, ValueError):
                pass

        # Keep anything the user has acted on, plus recent New rows. Older
        # untouched rows fall out so the tracker does not grow forever.
        if status in {"", "New", "Skipped"}:
            last_seen = str(old.get("Last Seen", "")).strip()
            try:
                if last_seen and date.fromisoformat(last_seen).toordinal() < cutoff:
                    continue
            except ValueError:
                pass

        normalized = normalize_row(old)
        _repair_apply_link(normalized)
        output.append(normalized)

    output.sort(
        key=lambda row: (
            -float(row.get("Match Score") or 0),
            str(row.get("Company", "")).lower(),
            str(row.get("Job Title", "")).lower(),
        )
    )
    return output


def new_today(rows: list[dict], today: date | None = None) -> list[dict]:
    today_iso = (today or date.today()).isoformat()
    return [row for row in rows if str(row.get("First Seen", "")) == today_iso]


def applied_rows(rows: list[dict]) -> list[dict]:
    statuses = {"Applied", "Interviewing", "Rejected", "Offer"}
    return [row for row in rows if str(row.get("Status", "")).strip() in statuses]
