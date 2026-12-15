from __future__ import annotations

import logging
import random
import time
from datetime import date, datetime, timezone
from typing import Any

import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_SESSION: requests.Session | None = None


def http_session() -> requests.Session:
    global _SESSION
    if _SESSION is None:
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        _SESSION = session
    return _SESSION


def request(
    method: str,
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: int = 30,
    retries: int = 3,
    backoff: float = 2.0,
    session: requests.Session | None = None,
    **kwargs: Any,
) -> requests.Response:
    """HTTP request with retries and backoff on throttling / transient errors."""
    client = session or http_session()
    last_error: Exception | None = None

    for attempt in range(max(1, retries)):
        try:
            response = client.request(
                method, url, params=params, headers=headers, timeout=timeout, **kwargs
            )
            if response.status_code in (429, 500, 502, 503, 504):
                last_error = RuntimeError(f"HTTP {response.status_code} from {url}")
                time.sleep(min(30.0, backoff * (2**attempt)) + random.random())
                continue
            response.raise_for_status()
            return response
        except requests.HTTPError:
            # 4xx client errors (other than 429, handled above) are permanent;
            # retrying a 404/403 just wastes backoff seconds per dead token.
            raise
        except requests.RequestException as error:
            last_error = error
            if attempt >= retries - 1:
                break
            time.sleep(min(30.0, backoff * (2**attempt)) + random.random())

    raise last_error or RuntimeError(f"Request failed: {url}")


def get_json(url: str, **kwargs: Any) -> Any:
    return request("GET", url, **kwargs).json()


def get_text(url: str, **kwargs: Any) -> str:
    return request("GET", url, **kwargs).text


def polite_sleep(seconds: float) -> None:
    time.sleep(max(0.0, float(seconds)))


def today() -> date:
    return date.today()


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def truncate(value: Any, limit: int) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= limit else text[: max(0, limit - 1)].rstrip() + "…"


def setup_logging(cfg) -> None:
    runtime = cfg.section("runtime")
    level_name = str(runtime.get("log_level", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)

    log_file = cfg.resolve(runtime.get("log_file", "logs/run.log"))
    log_file.parent.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(level)

    if not any(isinstance(h, logging.StreamHandler) for h in root.handlers):
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        root.addHandler(stream)

    already_logging_to_file = any(
        isinstance(h, logging.FileHandler) and getattr(h, "baseFilename", "") == str(log_file.resolve())
        for h in root.handlers
    )
    if not already_logging_to_file:
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
