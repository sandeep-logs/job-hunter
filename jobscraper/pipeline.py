from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date

from . import util
from .models import Job
from .normalize import detect_seniority, detect_work_mode, extract_salary, parse_required_years, strip_html
from .output.excel import read_existing as read_excel, write as write_excel
from .output.merge import applied_rows, merge_history, new_today
from .output.outreach import enrich_outreach_fields, save_descriptions_cache
from .output.sheets import read_existing as read_sheets, write as write_sheets
from .scoring import company_excluded, location_fit, score_job, title_relevant
from .sources import SourceReport, build_sources

log = logging.getLogger(__name__)

SOURCE_PRIORITY = {
    "greenhouse": 3,
    "lever": 3,
    "ashby": 3,
    "smartrecruiters": 3,
    "workday": 3,
    "workable": 3,
    "recruitee": 3,
    "jazzhr": 3,
    "jobvite": 3,
    "icims": 3,
    "linkedin": 2,
    "naukri": 2,
    "indeed": 1,
    "glassdoor": 1,
    "wellfound": 1,
    "instahyre": 1,
    "himalayas": 1,
    "hiringcafe": 1,
    "cutshort": 1,
}

ATS_SOURCES = {name for name, priority in SOURCE_PRIORITY.items() if priority == 3}


@dataclass
class RunResult:
    rows: list[dict] = field(default_factory=list)
    reports: list[SourceReport] = field(default_factory=list)
    saved_sheet: bool = False
    saved_excel: bool = False
    dry_run: bool = False
    validate_lines: list[str] = field(default_factory=list)


def normalize_job(job: Job, cfg) -> Job:
    """Fill in the fields sources often leave blank."""
    if job.description and "<" in job.description:
        job.description = strip_html(job.description)

    if not job.work_mode or job.work_mode == "unknown":
        job.work_mode = detect_work_mode(job.title, job.location, job.description)

    if not job.seniority or job.seniority == "unknown":
        job.seniority = detect_seniority(job.title)

    if job.required_years is None:
        job.required_years = parse_required_years(f"{job.title} {job.description}")

    if not job.salary:
        job.salary = extract_salary(f"{job.title} {job.description}")

    return job


def prefilter(job: Job, cfg) -> bool:
    """Cheap checks before doing expensive detail fetches."""
    if company_excluded(job.company, cfg):
        return False

    if not title_relevant(job, cfg):
        return False

    _, hard_fail = location_fit(job, cfg)
    if hard_fail:
        return False

    max_age = int(cfg.section("search").get("max_age_days", 7))
    if job.source in ATS_SOURCES:
        # Company ATS boards rarely refresh updated_at weekly on open roles.
        max_age = int(cfg.section("search").get("ats_max_age_days", max(max_age, 30)))
    if job.posted_at is not None:
        if (date.today() - job.posted_at).days > max_age:
            return False

    profile = cfg["profile"]
    min_years = float(profile.get("seniority_min_years", 0))
    max_years = float(profile.get("seniority_max_years", 99))
    if job.required_years is not None:
        if job.required_years < min_years or job.required_years > max_years:
            return False

    return True


def dedupe(jobs: list[Job]) -> list[Job]:
    """Keep the best copy of each job when the same role appears twice."""
    best: dict[str, Job] = {}
    for job in jobs:
        key = job.dedupe_key
        current = best.get(key)
        if current is None:
            best[key] = job
            continue
        if (job.score, SOURCE_PRIORITY.get(job.source, 0)) > (
            current.score,
            SOURCE_PRIORITY.get(current.source, 0),
        ):
            best[key] = job
    return list(best.values())


def run(
    cfg,
    *,
    dry_run: bool = False,
    only_source: str | None = None,
    limit: int | None = None,
    validate: bool = False,
) -> RunResult:
    started = time.time()
    util.setup_logging(cfg)

    sources = build_sources(cfg, limit)
    if only_source:
        wanted = only_source.strip().lower()
        sources = [source for source in sources if source.name == wanted]
        if not sources:
            raise SystemExit(f"No enabled source named '{only_source}' in config.yaml")

    if validate:
        return _validate(cfg, sources)

    if not sources:
        log.warning("No sources are enabled in config.yaml; nothing to scrape.")

    reports: list[SourceReport] = []
    fetched: list[Job] = []

    total = len(sources)
    log.info(
        "Scrape started — %d source(s): %s",
        total,
        ", ".join(source.name for source in sources) or "none",
    )

    for position, source in enumerate(sources, 1):
        source_started = time.time()
        log.info("[%d/%d] Fetching %s ...", position, total, source.name)
        try:
            jobs = source.fetch()
            status = "partial" if source.failed_list else "ok"
            message = source.message or ("; ".join(source.failed_list) if source.failed_list else "")
            reports.append(
                SourceReport(source.name, status, len(jobs), message, time.time() - source_started)
            )
            fetched.extend(jobs)
            log.info("%s: %d jobs (%s)", source.name, len(jobs), message or "ok")
        except Exception as error:
            reports.append(
                SourceReport(
                    source.name,
                    "failed",
                    0,
                    util.truncate(error, 200),
                    time.time() - source_started,
                )
            )
            log.exception("%s failed", source.name)

    for job in fetched:
        normalize_job(job, cfg)

    candidates = [job for job in fetched if prefilter(job, cfg)]
    log.info("Prefilter kept %d of %d fetched jobs", len(candidates), len(fetched))

    for source in sources:
        subset = [job for job in candidates if job.source == source.name]
        if not subset:
            continue
        log.info("Enriching %d %s job(s) ...", len(subset), source.name)
        try:
            source.enrich(subset)
        except Exception as error:
            log.warning("%s enrich failed: %s", source.name, error)
            reports.append(
                SourceReport(source.name, "partial", 0, f"enrich: {util.truncate(error, 120)}", 0.0)
            )
        for job in subset:
            normalize_job(job, cfg)

    min_score = float(cfg.section("scoring").get("min_score", 75))
    scored: list[Job] = []
    below_floor = 0
    for job in candidates:
        score_job(job, cfg)
        if job.excluded:
            log.debug("excluded %s — %s", job.title, job.excluded)
            continue
        if job.score < min_score:
            below_floor += 1
            continue
        scored.append(job)

    scored = dedupe(scored)
    for job in scored:
        enrich_outreach_fields(job)

    log.info(
        "Scored %d matching jobs (%d below the %g floor)",
        len(scored),
        below_floor,
        min_score,
    )

    descriptions_path = cfg.resolve(
        cfg.section("output").get("descriptions_cache", "data/job_descriptions.json")
    )
    save_descriptions_cache(scored, descriptions_path)

    existing = _read_history(cfg)
    rows = merge_history(
        scored,
        existing,
        min_score=min_score,
        exclude_companies=cfg.section("search").get("exclude_companies", []),
    )

    timestamp = util.utcnow_iso()
    xlsx_path = cfg.resolve(
        cfg.section("output").get("xlsx_backup", "data/jobs_latest.xlsx")
    )
    write_excel(xlsx_path, rows, reports, timestamp=timestamp)
    saved_excel = True

    saved_sheet = False
    sheets_cfg = cfg.section("google_sheets")
    if not dry_run and sheets_cfg.get("enabled"):
        if not str(sheets_cfg.get("spreadsheet_id") or "").strip():
            log.warning(
                "Google Sheets is enabled but google_sheets.spreadsheet_id is empty; "
                "skipping the upload. See SETUP_GOOGLE.md."
            )
        else:
            try:
                write_sheets(cfg, rows, reports, timestamp)
                saved_sheet = True
            except Exception as error:
                log.error("Google Sheets write failed: %s", error)

    result = RunResult(
        rows=rows,
        reports=reports,
        saved_sheet=saved_sheet,
        saved_excel=saved_excel,
        dry_run=dry_run,
    )
    _print_summary(result, xlsx_path, len(scored), time.time() - started)
    return result


def sync_tracker(cfg, *, dry_run: bool = False) -> RunResult:
    """Reconcile the tracker without scraping.

    Reads the live Google Sheet (which holds every status the apply bot wrote),
    resolves the status across the three tabs, then rewrites the Excel backup
    and the sheet views from that reconciled copy. No source is fetched, so it
    finishes in seconds and is safe to run after every application session.
    """
    util.setup_logging(cfg)

    sheets_cfg = cfg.section("google_sheets")
    if not (
        sheets_cfg.get("enabled")
        and str(sheets_cfg.get("spreadsheet_id") or "").strip()
    ):
        raise SystemExit(
            "Tracker sync reads the Google Sheet, so google_sheets.enabled must be "
            "true and google_sheets.spreadsheet_id must be set."
        )

    rows = read_sheets(cfg)
    if not rows:
        print("The Google Sheet has no job rows yet. Run the Job Hunt Bot first.")
        return RunResult(rows=[])

    timestamp = util.utcnow_iso()
    xlsx_path = cfg.resolve(
        cfg.section("output").get("xlsx_backup", "data/jobs_latest.xlsx")
    )

    if not dry_run:
        # The apply bot stamps the Sheet per job, so this copy already has the
        # latest status; the workbook is only a local backup of it.
        write_excel(xlsx_path, rows, None, timestamp=timestamp)
        write_sheets(cfg, rows, [], timestamp)

    counts: dict[str, int] = {}
    for row in rows:
        status = str(row.get("Status") or "").strip() or "(blank)"
        counts[status] = counts.get(status, 0) + 1

    print()
    print("=" * 62)
    print(" Job tracker sync")
    print("=" * 62)
    print(f"Rows read from the Sheet : {len(rows)}")
    for status, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        print(f"  {status:<12}{count:>5}")
    print(f"New today                : {len(new_today(rows))}")
    if dry_run:
        print("Excel backup             : not written (dry run)")
        print("Google Sheet             : not written (dry run)")
    else:
        print(f"Excel backup             : {xlsx_path}")
        print("Google Sheet             : reconciled")

    return RunResult(
        rows=rows,
        saved_sheet=not dry_run,
        saved_excel=not dry_run,
        dry_run=dry_run,
    )


def _read_history(cfg) -> list[dict]:
    """Prefer the live Sheet; fall back to the local workbook."""
    sheets_cfg = cfg.section("google_sheets")
    if sheets_cfg.get("enabled") and str(sheets_cfg.get("spreadsheet_id") or "").strip():
        rows = read_sheets(cfg)
        if rows:
            return rows

    xlsx_path = cfg.resolve(
        cfg.section("output").get("xlsx_backup", "data/jobs_latest.xlsx")
    )
    return read_excel(xlsx_path)


def _validate(cfg, sources) -> RunResult:
    lines: list[str] = []
    for source in sources:
        try:
            checks = source.validate()
        except Exception as error:
            checks = [f"FAIL — {util.truncate(error, 160)}"]

        if not checks:
            try:
                jobs = source.fetch()
                checks = [
                    f"fetched {len(jobs)} jobs"
                    + (f" ({util.truncate(source.message, 120)})" if source.message else "")
                ]
            except Exception as error:
                checks = [f"FAIL — {util.truncate(error, 160)}"]

        lines.append(f"[{source.name}]")
        lines.extend(f"  {line}" for line in checks)
        lines.append("")

    print("Source validation")
    print("=================")
    print("\n".join(lines))
    return RunResult(validate_lines=lines)


def _print_summary(result: RunResult, xlsx_path, matched: int, elapsed: float) -> None:
    print()
    print("=" * 62)
    print(" Job scraper run summary")
    print("=" * 62)
    print(f"{'Source':<17}{'Status':<10}{'Jobs':>5}  Message")
    for report in result.reports:
        print(
            f"{report.name:<17}{report.status:<10}{report.jobs:>5}  "
            f"{util.truncate(report.message, 70)}"
        )

    rows = result.rows
    print()
    print(f"Matching jobs this run : {matched}")
    print(f"Rows in tracker        : {len(rows)}")
    print(f"New today              : {len(new_today(rows))}")
    print(f"AI-rich in tracker     : {sum(1 for row in rows if row.get('AI-rich') == 'Yes')}")

    top = rows[0] if rows else None
    if top:
        print(
            f"Top match              : {top.get('Match Score')} — "
            f"{top.get('Job Title')} @ {top.get('Company')}"
        )

    print(f"Excel backup           : {xlsx_path}")
    if result.dry_run:
        print("Google Sheet           : skipped (dry run)")
    elif result.saved_sheet:
        print("Google Sheet           : updated")
    else:
        print("Google Sheet           : not written (see log)")
    print(f"Elapsed                : {elapsed:.1f}s")
