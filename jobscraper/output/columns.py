from __future__ import annotations

from typing import Any

from ..models import Job

COLUMNS = [
    "Match Score",
    "Match",
    "AI-rich",
    "Job Title",
    "Company",
    "Location",
    "Work Mode",
    "Posted",
    "Apply Link",
    "Matched Skills",
    "Source",
    "Seniority",
    "Why It Fits",
    "Status",
    "Notes",
    "Hiring Contact",
    "Find Manager",
    "Outreach Draft",
    "First Seen",
    "Last Seen",
    "Job ID",
    "Dedupe Key",
]

LOG_COLUMNS = ["Timestamp", "Source", "Status", "Jobs", "Message", "Elapsed (s)"]

STATUS_VALUES = ["New", "Prepared", "Applied", "Interviewing", "Rejected", "Offer", "Skipped"]

COLUMN_PIXEL_WIDTHS = {
    "Match Score": 95,
    "Match": 95,
    "AI-rich": 75,
    "Job Title": 320,
    "Company": 200,
    "Location": 200,
    "Work Mode": 105,
    "Posted": 100,
    "Apply Link": 280,
    "Matched Skills": 320,
    "Source": 110,
    "Seniority": 95,
    "Why It Fits": 360,
    "Status": 120,
    "Notes": 220,
    "Hiring Contact": 240,
    "Find Manager": 240,
    "Outreach Draft": 420,
    "First Seen": 110,
    "Last Seen": 110,
    "Job ID": 150,
    "Dedupe Key": 220,
}


def job_to_row(job: Job) -> dict[str, Any]:
    return {
        "Match Score": round(float(job.score or 0), 1),
        "Match": job.match_label,
        "AI-rich": "Yes" if job.ai_rich else "",
        "Job Title": job.title,
        "Company": job.company,
        "Location": job.location,
        "Work Mode": job.work_mode,
        "Posted": job.posted_at.isoformat() if job.posted_at else "",
        "Apply Link": job.url,
        "Matched Skills": ", ".join(job.matched_skills),
        "Source": job.source,
        "Seniority": job.seniority,
        "Why It Fits": job.reasons,
        "Status": job.status or "New",
        "Notes": job.notes,
        "Hiring Contact": job.hiring_contact,
        "Find Manager": job.find_manager_url,
        "Outreach Draft": job.outreach_draft,
        "First Seen": job.first_seen,
        "Last Seen": job.last_seen,
        "Job ID": job.uid,
        "Dedupe Key": job.dedupe_key,
    }


def normalize_row(row: dict) -> dict[str, str]:
    return {column: row.get(column, "") for column in COLUMNS}


def rows_from_values(values: list[list[Any]] | None) -> list[dict[str, str]]:
    if not values:
        return []
    header = [str(h).strip() for h in values[0]]
    rows: list[dict[str, str]] = []
    for raw in values[1:]:
        raw = list(raw) + [""] * (len(header) - len(raw))
        rows.append({header[i]: raw[i] for i in range(len(header))})
    return rows


def row_values(row: dict, columns: list[str] | None = None) -> list[Any]:
    columns = columns or COLUMNS
    return [row.get(column, "") for column in columns]
