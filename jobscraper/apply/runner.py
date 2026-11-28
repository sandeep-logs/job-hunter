from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from ..config import Config
from ..output.sheets import read_existing, update_status
from .filler import (
    FillResult,
    attach_to_brave,
    capture_answers,
    clear_overlays,
    launch_context,
    page_has_form,
    prepare_form,
    refill,
)
from .learning import load_learnings, remember
from .profile import ApplyProfile, load_profile

log = logging.getLogger(__name__)

# Rows in these states were already dealt with; never reopen them.
DONE_STATUSES = {"Prepared", "Applied", "Interviewing", "Rejected", "Offer", "Skipped"}


@dataclass
class ApplicationOutcome:
    title: str
    company: str
    url: str
    status: str
    filled: list[str] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)
    resume_uploaded: bool = False
    screenshot: str = ""
    error: str = ""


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


def _notes_for(result: FillResult) -> str:
    stamp = date.today().isoformat()
    parts = [f"Form filled {stamp}"]
    if result.filled:
        parts.append(f"{len(result.filled)} fields")
    if result.steps > 1:
        parts.append(f"{result.steps} steps")
    if result.submitted:
        parts.append("submitted automatically")
    if not result.resume_uploaded:
        parts.append("resume NOT uploaded")
    if result.unanswered:
        parts.append(f"{len(result.unanswered)} left for you")
    if result.blocked:
        parts.append(f"needs {result.blocked}")
    if result.error:
        parts.append(f"error: {result.error[:80]}")
    return " · ".join(parts)


def _flush_updates(cfg, pending: list[dict], dry_run: bool) -> int:
    """Write one job's outcome to the tracker as soon as it is decided.

    The queue is rebuilt from Status = New on every run, so a row that is
    never stamped comes back — the bot would keep re-filling the same job if
    the window were closed mid-session. On failure the row stays in `pending`
    so the end-of-session write retries it.
    """
    if not pending:
        return 0
    if dry_run:
        pending.clear()
        return 0
    try:
        touched = update_status(cfg, list(pending))
    except Exception as error:
        log.warning("Could not update the tracker: %s", error)
        print(f"    tracker update failed: {error} (will retry at the end)")
        return 0
    pending.clear()
    return touched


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
    should_pause = bool(settings.get("pause", True)) if pause is None else pause
    run_headless = bool(settings.get("headless", False)) if headless is None else headless
    auto_submit = bool(settings.get("submit", False)) if submit is None else submit
    max_steps = int(settings.get("max_steps", 6))

    profile_file = cfg.resolve(settings.get("profile_file", "apply_profile.yaml"))
    profile: ApplyProfile = load_profile(profile_file)
    if profile.resume_path is None:
        print(f"Warning: no resume found at {profile_file} -> resume.path. Uploads will be skipped.")

    screenshots = cfg.resolve(settings.get("screenshots", "apply/screenshots"))
    session_dir = cfg.resolve(settings.get("session_dir", "apply/session"))
    learnings_path = cfg.resolve(settings.get("learnings_file", "apply_learnings.yaml"))
    learnings = load_learnings(learnings_path)
    browser = str(settings.get("browser", "auto"))
    browser_path = str(settings.get("browser_path", "") or "")
    browser_mode = str(settings.get("browser_mode", "attach")).strip().lower()
    cdp_url = str(settings.get("cdp_url", "http://127.0.0.1:9222"))

    rows = read_existing(cfg)
    if not rows:
        print("No tracker rows found. Run `python -m jobscraper run` first.")
        return []

    min_score = float(cfg.section("scoring").get("min_score", 75))
    targets = select_targets(rows, daily_cap, only=only, min_score=min_score)
    if not targets:
        print("Nothing to prepare: no New rows above the score threshold.")
        return []

    queue = select_targets(rows, len(rows), only=only, min_score=min_score)
    print(f"Tracker read: {len(rows)} row(s); {len(queue)} queued (Status = New, score >= {min_score:g}).")
    print("The queue is rebuilt from the sheet every run, so rows you set back")
    print("to New are included and it continues from your last position.")

    if learnings:
        print(f"Reusing {len(learnings)} learned answer(s) from {learnings_path.name}.")

    print(f"Preparing {len(targets)} application form(s).")
    if should_pause:
        print("Each form is filled and left open on its review step.")
        print("Press Enter once you have submitted it, or let it submit with --submit.")
    else:
        print("Each form is filled and left open. Nothing is submitted without --submit.")
    print("Type k + Enter while a form is open to remember answers you typed by hand.")
    print("Type r + Enter to make it read the current page again and fill what it finds.")
    print("Type s + Enter to skip a job, q + Enter to stop.\n")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit(
            "Playwright is not installed. Run: pip install playwright && python -m playwright install chromium"
        )

    outcomes: list[ApplicationOutcome] = []
    updates: list[dict] = []

    with sync_playwright() as playwright:
        owns_browser = True
        if browser_mode == "attach":
            try:
                _browser, context = attach_to_brave(playwright, cdp_url)
                owns_browser = False
                print("Browser: your everyday Brave profile, attached over CDP\n")
            except RuntimeError as error:
                print(f"{error}")
                print("Opening the assistant's own Brave profile instead.\n")

        if owns_browser:
            context, browser_name = launch_context(
                playwright,
                session_dir,
                headless=run_headless,
                browser=browser,
                executable_path=browser_path,
            )
            print(f"Browser: {browser_name}")
            print("If a site asks you to sign in, do it once in this window —")
            print("the profile keeps it for later runs.\n")

        try:
            page = context.new_page()
            for index, row in enumerate(targets, start=1):
                title = str(row.get("Job Title") or "").strip()
                company = str(row.get("Company") or "").strip()
                url = str(row.get("Apply Link") or "").strip()
                source = str(row.get("Source") or "").strip().lower()

                print(f"[{index}/{len(targets)}] {title} — {company}")
                print(f"    {url}")

                result = prepare_form(
                    page,
                    source,
                    url,
                    profile,
                    screenshots,
                    f"{index:02d}-{company}-{title}",
                    learnings,
                    submit=auto_submit,
                    max_steps=max_steps,
                )
                form_page = result.page or page

                if result.error:
                    print(f"    could not prepare: {result.error}")
                else:
                    print(f"    filled: {', '.join(result.filled) or 'nothing recognised'}")
                    print(f"    resume: {'uploaded' if result.resume_uploaded else 'NOT uploaded'}")
                    if result.steps > 1:
                        print(f"    steps: {result.steps}")
                    if result.submitted:
                        print("    submitted automatically")
                    if result.blocked == "sign-in":
                        print("    this site needs a one-time sign-in: use the open window to")
                        print("    sign in or create the account, then type r + Enter to carry on")
                    elif result.blocked:
                        print(f"    blocked by: {result.blocked} — handle this one by hand")
                    if result.unanswered:
                        shown = "; ".join(result.unanswered[:6])
                        more = "" if len(result.unanswered) <= 6 else f" (+{len(result.unanswered) - 6} more)"
                        print(f"    check: {shown}{more}")
                if result.screenshot:
                    print(f"    screenshot: {result.screenshot}")
                if result.debug:
                    print(f"    page saved for diagnosis: {result.debug}")

                answer = ""
                if should_pause and not result.error and not result.submitted:
                    while True:
                        try:
                            answer = input(
                                "    Enter = submitted · r = read this page again · "
                                "k = learn what I typed · c = clear a stuck popup · "
                                "s = skip · q = quit: "
                            ).strip().lower()
                        except EOFError:
                            answer = "q"

                        if answer == "r":
                            # Second pass on whatever is on screen now: after
                            # a sign-in, a slow render, or a page opened by hand.
                            print("    reading the page again...")
                            again = refill(form_page, profile, learnings, max_steps=max_steps)

                            if not again.filled and not again.submitted and not page_has_form(form_page):
                                # No form here at all — you may still be on the
                                # job page or a sign-in screen. Go through the
                                # site's Apply flow again, now that you are in.
                                print("    no form on this page — reopening the job and trying Apply again...")
                                retry = prepare_form(
                                    page,
                                    source,
                                    url,
                                    profile,
                                    screenshots,
                                    f"{index:02d}-{company}-{title}",
                                    learnings,
                                    submit=auto_submit,
                                    max_steps=max_steps,
                                )
                                if retry.page:
                                    form_page = retry.page
                                if retry.error:
                                    print(f"    could not prepare: {retry.error}")
                                again = retry

                            if again.filled:
                                print(f"    filled: {', '.join(again.filled)}")
                            elif not again.error:
                                print("    still nothing fillable — the form may be behind a sign-in")
                            if again.screenshot:
                                print(f"    screenshot: {again.screenshot}")
                            if again.resume_uploaded:
                                result.resume_uploaded = True
                            for item in again.unanswered:
                                if item not in result.unanswered:
                                    result.unanswered.append(item)
                            result.filled.extend(again.filled)
                            result.steps = max(result.steps, again.steps)
                            if again.filled or again.blocked:
                                result.blocked = again.blocked
                            if again.submitted:
                                result.submitted = True
                                break
                            continue

                        if answer == "c":
                            # Something is covering the page or the scroll is
                            # stuck. Only banner buttons are pressed and only
                            # popups with no form fields are closed.
                            cleared = clear_overlays(form_page)
                            print(
                                "    " + (", ".join(cleared) if cleared
                                            else "nothing in the way — the page is clear")
                            )
                            continue

                        if answer == "k":
                            captured = capture_answers(form_page, profile)
                            added = remember(learnings_path, captured, learnings)
                            if added:
                                preview = " · ".join(
                                    f"{label} = {value}" for label, value in list(captured.items())[:4]
                                )
                                print(f"    learned {added} answer(s): {preview}")
                                print(f"    saved to {learnings_path}")
                            else:
                                print("    nothing new to learn — fill a blank field, then type k again")
                            continue

                        break

                if result.error or answer == "s":
                    status = "Skipped"
                elif result.submitted:
                    status = "Applied"
                elif answer == "q":
                    # Quitting is not submitting: keep it as prepared so the
                    # row comes back next session.
                    status = "Prepared"
                elif should_pause:
                    # Enter means you pressed the real Submit button yourself.
                    status = "Applied"
                else:
                    status = "Prepared"

                outcomes.append(
                    ApplicationOutcome(title, company, url, status, result.filled,
                                       result.unanswered, result.resume_uploaded,
                                       result.screenshot, result.error)
                )

                updates.append(
                    {
                        "Job ID": row.get("Job ID", ""),
                        "Dedupe Key": row.get("Dedupe Key", ""),
                        "Status": status,
                        "Notes": _notes_for(result) if not str(row.get("Notes") or "").strip() else "",
                    }
                )
                # Stamp the tracker now, not at the end of the session: if the
                # window is closed or the run is killed, the next run must not
                # pick these jobs up again.
                _flush_updates(cfg, updates, dry_run)
                print(f"    status -> {status}\n")

                if answer == "q":
                    print("Stopped. Every form prepared so far is marked Prepared.")
                    break
        except KeyboardInterrupt:
            print("\nInterrupted — saving the rows handled so far, so the next run")
            print("continues from the next Status = New row.")
        finally:
            # Never close an attached Brave: it is the everyday browser and
            # may have other windows open. Only clean up our own copy.
            if owns_browser:
                context.close()

    if updates and not dry_run:
        try:
            update_status(cfg, updates)
            print(f"Tracker updated: {len(updates)} row(s).")
        except Exception as error:
            log.warning("Could not update the tracker: %s", error)
            print(f"Tracker update failed: {error}")
    elif updates:
        print("Dry run: the tracker was not changed.")

    questions: Counter = Counter()
    for outcome in outcomes:
        for item in outcome.unanswered:
            label = item.split(" (")[0].strip()
            if label:
                questions[label] += 1
    if questions:
        print("\nQuestions worth adding to apply_profile.yaml (or answer once, then press k):")
        for label, count in questions.most_common(8):
            print(f"  {count}x {label}")

    return outcomes
