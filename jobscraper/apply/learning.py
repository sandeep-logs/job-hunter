from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

HEADER = """\
# =====================================================================
# Answers the apply assistant learned from you.
#
# Written automatically: while a form is on screen, type `k` at the
# prompt and every field you filled by hand is remembered here. The next
# form that asks the same question is filled for you.
#
# Keys are the question text, lowercased and stripped of punctuation.
# Edit or delete any line; the assistant reads this file fresh each run.
# Answers in apply_profile.yaml always win over these.
# =====================================================================
"""

# A dropdown sitting on its placeholder is not an answer.
PLACEHOLDER_VALUES = {
    "",
    "-",
    "--",
    "select",
    "select...",
    "please select",
    "choose",
    "choose...",
    "none selected",
}


def normalize_label(label: str) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", str(label or "").lower())
    return re.sub(r"\s+", " ", text).strip()


def load_learnings(path: str | Path) -> dict[str, str]:
    path = Path(path)
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {}
    answers = data.get("answers") or {}
    return {
        normalize_label(key): str(value).strip()
        for key, value in answers.items()
        if str(value).strip()
    }


def save_learnings(path: str | Path, answers: dict[str, str]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [HEADER.rstrip(), "", "answers:"]
    for key in sorted(answers):
        lines.append(f"  {json.dumps(key)}: {json.dumps(str(answers[key]))}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def lookup(learnings: dict[str, str], label_parts: list[str]) -> tuple[str, str] | None:
    """Return (learned_key, answer) when a question has been answered before."""
    for part in label_parts:
        key = normalize_label(part)
        if key and key in learnings:
            return key, learnings[key]
    return None


def is_real_answer(value: str) -> bool:
    return normalize_label(value) not in PLACEHOLDER_VALUES


def remember(
    path: str | Path,
    captured: dict[str, str],
    learnings: dict[str, str] | None = None,
) -> int:
    """Merge newly captured answers into the file, and into `learnings`."""
    answers = learnings if learnings is not None else load_learnings(path)
    added = 0
    for label, value in captured.items():
        key = normalize_label(label)
        value = str(value or "").strip()
        if not key or not is_real_answer(value):
            continue
        if answers.get(key) == value:
            continue
        answers[key] = value
        added += 1
    if added:
        save_learnings(path, answers)
    return added
