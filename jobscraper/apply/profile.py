from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class ApplyProfile:
    personal: dict = field(default_factory=dict)
    work: dict = field(default_factory=dict)
    resume_path: Path | None = None
    cover_letter: str = ""

    def value(self, key: str) -> str:
        if key == "cover_letter":
            return self.cover_letter
        if key in self.personal:
            return str(self.personal.get(key) or "").strip()
        if key in self.work:
            return str(self.work.get(key) or "").strip()
        return ""

    def answers(self) -> dict[str, str]:
        keys = list(self.personal) + list(self.work) + ["cover_letter"]
        return {key: self.value(key) for key in keys}


def load_profile(path: str | Path) -> ApplyProfile:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"Apply profile not found: {path}. Copy apply_profile.yaml from the project root and fill it in."
        )

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    resume = data.get("resume") or {}
    resume_path = resume.get("path") or ""
    if resume_path:
        candidate = Path(resume_path)
        if not candidate.is_absolute():
            candidate = (path.parent / candidate).resolve()
    else:
        candidate = None

    return ApplyProfile(
        personal={str(k): v for k, v in (data.get("personal") or {}).items()},
        work={str(k): v for k, v in (data.get("work") or {}).items()},
        resume_path=candidate if candidate and candidate.exists() else None,
        cover_letter=str(data.get("cover_letter") or "").strip(),
    )


# Ordered: the first pattern that matches wins, so specific keys come first.
FIELD_PATTERNS: list[tuple[str, list[str]]] = [
    ("first_name", [r"\bfirst\s*name\b", r"\bgiven\s*name\b", r"\bfname\b"]),
    ("last_name", [r"\blast\s*name\b", r"\bsur\s*name\b", r"\bfamily\s*name\b", r"\blname\b"]),
    # Before full_name, so "Company name" is not read as a person's name.
    ("current_company", [r"\b(?:current|present)\s+(?:company|employer)\b", r"\bcompany\s*name\b", r"\bemployer\b"]),
    ("current_title", [r"\b(?:current|present)\s+(?:title|role|designation)\b", r"\bdesignation\b", r"\bjob\s*title\b"]),
    ("full_name", [r"\bfull\s*name\b", r"\byour\s*name\b", r"^name\b", r"\bname\s*\*?$"]),
    ("email", [r"\bemail\b", r"\be-mail\b"]),
    ("phone", [r"\bphone\b", r"\bmobile\b", r"\btelephone\b", r"\bcontact\s*number\b"]),
    ("linkedin", [r"\blinked\s*in\b", r"\blinkedin\b"]),
    ("github", [r"\bgithub\b"]),
    ("portfolio", [r"\bportfolio\b", r"\bwebsite\b", r"\bpersonal\s*site\b"]),
    ("city", [r"\bcity\b", r"\bcurrent\s*location\b", r"\blocation\b", r"\bwhere\s+are\s+you\s+based\b"]),
    ("state", [r"\bstate\b", r"\bprovince\b"]),
    ("country", [r"\bcountry\b"]),
    ("expected_ctc", [r"\bexpected\s*(?:ctc|salary|compensation|pay)\b", r"\bsalary\s*expectation\b", r"\bdesired\s*salary\b"]),
    ("current_ctc", [r"\bcurrent\s*(?:ctc|salary|compensation|pay)\b"]),
    ("notice_period", [r"\bnotice\s*period\b", r"\bhow\s+soon\s+can\s+you\s+start\b", r"\bavailable\s+to\s+start\b"]),
    ("years_experience", [r"\byears?\s+of\s+experience\b", r"\btotal\s+experience\b", r"\byoe\b", r"\bexperience\s+in\s+years\b"]),
    ("require_sponsorship", [r"\bsponsor\w*\b", r"\bvisa\b"]),
    ("authorized_to_work", [r"\bauthori[sz]ed\s+to\s+work\b", r"\blegally\s+(?:authori[sz]ed|eligible)\b", r"\bwork\s+permit\b", r"\bright\s+to\s+work\b"]),
    ("willing_to_relocate", [r"\brelocat\w*\b"]),
    ("cover_letter", [r"\bcover\s*letter\b", r"\bwhy\s+do\s+you\s+want\b", r"\bmessage\s+to\s+(?:the\s+)?hiring\b"]),
]


def match_field(label: str) -> str | None:
    """Map a form label to a profile key. Returns None when unsure.

    Deliberately conservative: an unrecognised question is left blank for
    the human rather than guessed at.
    """
    text = re.sub(r"\s+", " ", str(label or "")).strip().lower()
    if not text:
        return None

    for key, patterns in FIELD_PATTERNS:
        for pattern in patterns:
            if re.search(pattern, text):
                return key
    return None


def yes_no(value: str) -> str:
    text = str(value or "").strip().lower()
    if text in {"yes", "y", "true", "1"}:
        return "Yes"
    if text in {"no", "n", "false", "0"}:
        return "No"
    return str(value or "").strip()
