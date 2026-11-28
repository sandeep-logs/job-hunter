from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "scoring": {
        "min_score": 75,
        "skills_target_weight": 10,
        "ai_target_weight": 3.5,
        "ai_boost_points": {"moderate": 5, "strong": 8},
    },
    "google_sheets": {
        "enabled": False,
        "credentials_file": "credentials/service_account.json",
        "worksheet_all": "All Jobs",
        "worksheet_new": "New Today",
        "worksheet_applied": "Applied",
        "worksheet_log": "Run Log",
    },
    "output": {"xlsx_backup": "data/jobs_latest.xlsx"},
    "apply": {
        "profile_file": "apply_profile.yaml",
        "daily_cap": 20,
        "screenshots": "apply/screenshots",
        "session_dir": "apply/session",
        "learnings_file": "apply_learnings.yaml",
        "browser_mode": "attach",
        "cdp_url": "http://127.0.0.1:9222",
        "browser": "auto",
        "browser_path": "",
        "pause": True,
        "headless": False,
        "max_steps": 6,
        "submit": False,
    },
    "runtime": {
        "request_timeout": 30,
        "max_retries": 3,
        "log_file": "logs/run.log",
        "log_level": "INFO",
    },
}


def _deep_merge(base: dict, override: dict | None) -> dict:
    out = deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    def __init__(self, data: dict, path: Path):
        self.data = data
        self.path = path.resolve()
        self.root = self.path.parent

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def section(self, key: str) -> dict:
        return self.data.get(key) or {}

    def resolve(self, relative: str | Path) -> Path:
        path = Path(relative)
        return path if path.is_absolute() else (self.root / path)


def load_config(path: str | Path = "config.yaml") -> Config:
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with config_path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}

    data = _deep_merge(DEFAULTS, raw)

    for required in ("profile", "search", "sources"):
        if required not in data:
            raise ValueError(f"config.yaml is missing the '{required}' section")

    weights = data.get("scoring", {}).get("weights", {})
    if weights:
        total = sum(float(v) for v in weights.values())
        if total <= 0:
            raise ValueError("scoring.weights must sum to a positive number")
        if abs(total - 1.0) > 0.02:
            # Normalise instead of failing so a small edit does not break a run.
            for key in list(weights):
                weights[key] = float(weights[key]) / total

    return Config(data, config_path)
