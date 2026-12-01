from __future__ import annotations

import logging
import os
import subprocess
import webbrowser
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..config import Config
from ..output.excel import read_existing as read_excel, write as write_excel
from ..output.sheets import read_existing as read_sheets, update_status

log = logging.getLogger(__name__)

# Rows in these states were already dealt with; never reopen them.
DONE_STATUSES = {"Prepared", "Applied", "Interviewing", "Rejected", "Offer", "Skipped"}


@dataclass
class ApplicationOutcome:
    title: str
    company: str
    url: str
    status: str
    note: str = ""


def _score(row: dict) -> float:
    try:
        return float(row.get("Match Score") or 0)
    except (TypeError, ValueError):
        return 0.0


def select_targets(
    rows: list[dict],
    limit: int,
    only: str | None = None,
    min_score: float = 0,
) -> list[dict]:
    """Pick the highest-scoring New rows that have not been touched yet."""
    candidates = []
    for row in rows:
        status = str(row.get("Status") or "").strip() or "New"
        url = str(row.get("Apply Link") or "").strip()
        uid = str(row.get("Job ID") or "").strip()
        if status in DONE_STATUSES or not url:
            continue
        if _score(row) < min_score:
            continue
        if only:
            needle = only.strip().lower()
            haystack = f"{uid} {url} {row.get('Job Title', '')} {row.get('Company', '')}".lower()
            if needle not in haystack:
                continue
        candidates.append(row)

    candidates.sort(key=lambda row: -_score(row))
    return candidates[: max(1, int(limit))]


def _row_key(row: dict) -> str:
    uid = str(row.get("Job ID") or "").strip()
    if uid:
        return uid
    dedupe = str(row.get("Dedupe Key") or "").strip()
    if dedupe:
        return dedupe
    company = str(row.get("Company") or "").strip().lower()
    title = str(row.get("Job Title") or "").strip().lower()
    return f"{company}|{title}" if company or title else ""


def _open_url(url: str, browser_pref: str = "", browser_path: str = "") -> None:
    """Open URL in user's everyday browser profile."""
    if browser_path and Path(browser_path).exists():
        try:
            subprocess.Popen([browser_path, url])
            return
        except Exception as error:
            log.debug("Could not launch configured browser path: %s", error)

    if browser_pref and browser_pref.lower() == "brave":
        candidates = [
            Path(os.environ.get("PROGRAMFILES", "C:\\Program Files")) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", "C:\\Program Files (x86)")) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
        ]
        for candidate in candidates:
            if candidate.exists():
                try:
                    subprocess.Popen([str(candidate), url])
                    return
                except Exception as error:
                    log.debug("Could not launch Brave executable: %s", error)

    # Standard fallback to system default browser
    webbrowser.open(url)


def _flush_updates(cfg, pending: list[dict], dry_run: bool) -> int:
    """Write one job's outcome to the tracker as soon as it is decided."""
    if not pending:
        return 0
    if dry_run:
        pending.clear()
        return 0
    try:
        touched = update_status(cfg, list(pending))
    except Exception as error:
        log.warning("Could not update the tracker: %s", error)
        return 0
    pending.clear()
    return touched


def _sync_update(cfg: Config, updates: list[dict], dry_run: bool = False) -> None:
    """Update both Google Sheets and the local Excel backup."""
    if not updates or dry_run:
        return

    # 1. Update Google Sheets
    sheets_cfg = cfg.section("google_sheets")
    if sheets_cfg.get("enabled"):
        pending = list(updates)
        touched = _flush_updates(cfg, pending, dry_run=dry_run)
        if touched:
            print("    [✓] Google Sheets updated")
        elif not pending:
            print("    [✓] Google Sheets updated")
        else:
            print("    [!] Google Sheets update failed")

    # 2. Update Excel backup (data/jobs_latest.xlsx)
    xlsx_path = cfg.resolve(
        cfg.section("output").get("xlsx_backup", "data/jobs_latest.xlsx")
    )
    try:
        excel_rows = read_excel(xlsx_path)
        if excel_rows:
            by_key = {_row_key(u): u for u in updates if _row_key(u)}
            for row in excel_rows:
                k = _row_key(row)
                if k in by_key:
                    u = by_key[k]
                    row["Status"] = u.get("Status", row.get("Status"))
                    if u.get("Notes"):
                        row["Notes"] = u.get("Notes")
            write_excel(xlsx_path, excel_rows)
            print(f"    [✓] Excel backup updated ({xlsx_path.name})")
    except Exception as error:
        log.warning("Could not update Excel backup: %s", error)
        print(f"    [!] Excel update failed: {error}")


def prepare_applications(
    cfg: Config,
    limit: int | None = None,
    only: str | None = None,
    pause: bool | None = None,
    headless: bool | None = None,
    dry_run: bool = False,
    submit: bool | None = None,
) -> list[ApplicationOutcome]:
    settings = cfg.section("apply")
    daily_cap = int(limit or settings.get("daily_cap", 20))
    browser_pref = str(settings.get("browser", "brave"))
    browser_path = str(settings.get("browser_path", "") or "")

    # Read existing tracker from Google Sheets if enabled, else Excel
    sheets_cfg = cfg.section("google_sheets")
    rows = []
    if sheets_cfg.get("enabled"):
        rows = read_sheets(cfg)
    if not rows:
        xlsx_path = cfg.resolve(
            cfg.section("output").get("xlsx_backup", "data/jobs_latest.xlsx")
        )
        rows = read_excel(xlsx_path)

    if not rows:
        print("No tracker rows found. Run the job scraper first.")
        return []

    min_score = float(cfg.section("scoring").get("min_score", 75))
    targets = select_targets(rows, daily_cap, only=only, min_score=min_score)
    if not targets:
        print("Nothing to apply: no New rows found above the score threshold.")
        return []

    queue = select_targets(rows, len(rows), only=only, min_score=min_score)
    print(f"\nTracker loaded: {len(rows)} rows ({len(queue)} pending New with score >= {min_score:g}).")
    print(f"Opening up to {len(targets)} jobs in your everyday browser profile.\n")

    outcomes: list[ApplicationOutcome] = []

    try:
        for index, row in enumerate(targets, start=1):
            title = str(row.get("Job Title") or "").strip()
            company = str(row.get("Company") or "").strip()
            url = str(row.get("Apply Link") or "").strip()
            score = _score(row)
            loc = str(row.get("Location") or "").strip() or "Unspecified"
            mode = str(row.get("Work Mode") or "").strip() or "Unspecified"

            print("=" * 65)
            print(f"[{index}/{len(targets)}] {title} @ {company}")
            print(f"    Score: {score:.1f} | Location: {loc} ({mode})")
            print(f"    URL:   {url}")
            print("=" * 65)

            _open_url(url, browser_pref=browser_pref, browser_path=browser_path)
            print("    -> Link opened in your browser.")
            print("\n    Options: [Enter] = Applied  ·  [s] = Skip  ·  [q] = Save & Quit")

            try:
                choice = input("    Action: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print("\nQuitting session...")
                break

            if choice in ("q", "quit", "exit"):
                print("Stopping session. Jobs handled so far are saved.")
                break

            today_str = date.today().isoformat()
            if choice in ("s", "skip", "skipped"):
                status = "Skipped"
                default_note = f"Skipped {today_str}"
                note_prompt = input(f"    Note [{default_note}]: ").strip()
                note = note_prompt or default_note
            else:
                status = "Applied"
                default_note = f"Applied manually {today_str}"
                note_prompt = input(f"    Note [{default_note}]: ").strip()
                note = note_prompt or default_note

            update_item = {
                "Job ID": row.get("Job ID", ""),
                "Dedupe Key": row.get("Dedupe Key", ""),
                "Company": company,
                "Job Title": title,
                "Status": status,
                "Notes": note,
            }

            _sync_update(cfg, [update_item], dry_run=dry_run)
            outcomes.append(ApplicationOutcome(title, company, url, status, note))
            print(f"    Status updated: {status} ({note})\n")

    except KeyboardInterrupt:
        print("\nInterrupted by user. All completed applications were saved.")

    applied_count = sum(1 for o in outcomes if o.status == "Applied")
    skipped_count = sum(1 for o in outcomes if o.status == "Skipped")
    print(f"\nSession summary: {applied_count} Applied, {skipped_count} Skipped (out of {len(targets)} targets).")
    return outcomes
