from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

from .normalize import clean_space, norm_company, norm_title


def _hash(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8", "ignore")).hexdigest()[:16]


@dataclass
class Job:
    """A normalized job posting, regardless of which source produced it."""

    source: str
    title: str
    company: str
    url: str = ""
    external_id: str = ""
    location: str = ""
    description: str = ""
    posted_at: Optional[date] = None
    salary: str = ""
    work_mode: str = "unknown"      # remote | hybrid | onsite | unknown
    seniority: str = "unknown"      # junior | mid | senior | lead | manager | unknown
    required_years: Optional[float] = None
    tags: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    # Computed by the pipeline
    uid: str = ""
    dedupe_key: str = ""
    score: float = 0.0
    match_label: str = ""
    matched_skills: list[str] = field(default_factory=list)
    ai_rich: bool = False
    reasons: str = ""
    excluded: str = ""

    # Outreach metadata
    hiring_contact: str = ""
    find_manager_url: str = ""
    outreach_draft: str = ""

    # Carried across runs
    status: str = "New"
    notes: str = ""
    first_seen: str = ""
    last_seen: str = ""

    def __post_init__(self) -> None:
        self.source = clean_space(self.source or "unknown").lower()
        self.title = clean_space(self.title)
        self.company = clean_space(self.company)
        self.location = clean_space(self.location)
        self.url = (self.url or "").strip()
        self.description = clean_space(self.description)

        if not self.uid:
            basis = f"{self.source}|{self.external_id or self.url}|{self.title}|{self.company}"
            self.uid = _hash(basis)
        if not self.dedupe_key:
            self.dedupe_key = f"{norm_company(self.company)}|{norm_title(self.title)}"

    @property
    def apply_url(self) -> str:
        return self.url or ""
