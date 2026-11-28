from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from .. import util
from ..models import Job

log = logging.getLogger(__name__)


@dataclass
class SourceReport:
    name: str
    status: str = "ok"          # ok | partial | failed | disabled | skipped
    jobs: int = 0
    message: str = ""
    elapsed: float = 0.0

    def as_row(self, timestamp: str) -> list[str]:
        return [
            timestamp,
            self.name,
            self.status,
            str(self.jobs),
            self.message,
            f"{self.elapsed:.1f}",
        ]


class BaseSource:
    name = "base"

    def __init__(self, cfg, limit: Optional[int] = None):
        self.cfg = cfg
        self.limit = limit
        self.failed_list: list[str] = []
        self.message: str = ""

    def fetch(self) -> list[Job]:
        raise NotImplementedError

    def enrich(self, jobs: list[Job]) -> None:
        """Optional second pass (e.g. fetch job descriptions)."""
        return

    def validate(self) -> list[str]:
        return []

    def _cap(self, jobs: list[Job]) -> list[Job]:
        if self.limit and len(jobs) > self.limit:
            return jobs[: self.limit]
        return jobs

    def _note_failure(self, label: str, error: Exception) -> None:
        self.failed_list.append(f"{label} ({util.truncate(error, 80)})")
        # Log immediately: a list of dead company tokens inside one source used
        # to be invisible until every remaining company had been tried.
        log.info("%s: %s skipped — %s", self.name, label, util.truncate(error, 90))

    def _progress(self, done: int, total: int, label: str = "") -> None:
        """Occasional INFO while a source works through many companies."""
        message = "%s: reading %s (%d/%d)"
        if done in (1, total) or done % 10 == 0:
            log.info(message, self.name, label or "…", done, total)
        else:
            log.debug(message, self.name, label or "…", done, total)


# --------------------------------------------------------------------------
# Scrapling helpers
# --------------------------------------------------------------------------
def _response_status(response) -> int:
    status = getattr(response, "status", None)
    if status is None:
        status = getattr(getattr(response, "response", None), "status_code", None)
    try:
        return int(status) if status is not None else 200
    except (TypeError, ValueError):
        return 200


def scrapling_get(url: str, *, browser: bool = False, headers: dict | None = None,
                  solve_cloudflare: bool = False, retries: int = 3):
    """Fetch a page through Scrapling, retrying on throttling.

    HTTP mode is fast and enough for LinkedIn's guest endpoint. Browser mode
    uses the stealth browser for Cloudflare/PerimeterX-protected boards.
    """
    import time

    from scrapling.fetchers import Fetcher, StealthyFetcher

    if browser:
        base: dict[str, Any] = {"headless": True, "network_idle": True}
        if headers:
            base["headers"] = headers
        if solve_cloudflare:
            base["solve_cloudflare"] = True
        attempts: list[dict[str, Any]] = [base, {"headless": True}, {}]
        fetch = StealthyFetcher.fetch
    else:
        attempts = [
            {"stealthy_headers": True, "impersonate": "chrome"},
            {"stealthy_headers": True},
            {},
        ]
        if headers:
            attempts = [{**extra, "headers": headers} for extra in attempts]
        fetch = Fetcher.get

    last_error: Exception | None = None
    for round_number in range(max(1, retries)):
        for extra in attempts:
            try:
                response = fetch(url, **extra)
            except TypeError as error:
                last_error = error
                continue
            except Exception as error:
                last_error = error
                break

            if _response_status(response) in (429, 500, 502, 503, 504):
                last_error = RuntimeError(f"HTTP {_response_status(response)} from {url}")
                break
            return response

        if round_number < retries - 1:
            time.sleep(12 + round_number * 8)

    raise last_error or RuntimeError(f"Scrapling fetch failed: {url}")


def node_text(node, *selectors: str) -> str:
    for selector in selectors:
        try:
            value = node.css(selector).get()
        except Exception:
            continue
        if value:
            return str(value).strip()
    return ""


def node_attr(node, selector: str, attribute: str = "href") -> str:
    try:
        value = node.css(f"{selector}::attr({attribute})").get()
    except Exception:
        return ""
    return str(value).strip() if value else ""


def node_all_text(node, selector: str) -> list[str]:
    try:
        values = node.css(selector).getall()
    except Exception:
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def node_attrib(node, key: str, default: str = "") -> str:
    try:
        return str(node.attrib.get(key, default) or default).strip()
    except Exception:
        return default
