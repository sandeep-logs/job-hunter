from __future__ import annotations

import argparse
import sys

from .config import load_config
from .pipeline import run, sync_tracker
from .util import setup_logging


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobscraper",
        description="Scrape job boards, score matches against the CV, and update the tracker.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=["run", "validate", "apply", "sync"],
        help=(
            "run a scrape (default), check each source, prepare application forms, "
            "or reconcile the tracker from the Sheet"
        ),
    )
    parser.add_argument("--config", default="config.yaml", help="path to config.yaml")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="fetch and score without writing to Google Sheets (apply: preview only)",
    )
    parser.add_argument("--source", help="only run one source, e.g. linkedin")
    parser.add_argument("--limit", type=int, help="cap jobs per source (apply: jobs to open)")
    parser.add_argument("--job", help="apply: only the job whose title, company, URL or ID matches")
    parser.add_argument("--verbose", action="store_true", help="debug logging")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    cfg = load_config(args.config, include_local=True)
    if args.verbose:
        cfg.data.setdefault("runtime", {})["log_level"] = "DEBUG"
    setup_logging(cfg)

    if args.command == "sync":
        sync_tracker(cfg, dry_run=args.dry_run)
        return 0

    if args.command == "apply":
        from .apply import prepare_applications

        prepare_applications(
            cfg,
            limit=args.limit,
            only=args.job,
            dry_run=args.dry_run,
        )
        return 0

    result = run(
        cfg,
        dry_run=args.dry_run,
        only_source=args.source,
        limit=args.limit,
        validate=args.command == "validate",
    )

    if result.validate_lines:
        return 0

    if result.reports and all(report.status == "failed" for report in result.reports):
        print("\nEvery source failed. Check logs/run.log for details.", file=sys.stderr)
        return 2

    return 0
