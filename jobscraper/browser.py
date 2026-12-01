from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

log = logging.getLogger(__name__)

BRAVE_LOCATIONS = [
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/usr/bin/brave-browser",
    "/usr/bin/brave",
]

CHROME_LOCATIONS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium-browser",
    "/usr/bin/chromium",
]

EDGE_LOCATIONS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/microsoft-edge",
]


def _find_executable(locations: list[str], commands: tuple[str, ...]) -> Path | None:
    for raw in locations:
        candidate = Path(os.path.expandvars(raw))
        if candidate.exists():
            return candidate
    for cmd in commands:
        on_path = shutil.which(cmd)
        if on_path:
            return Path(on_path)
    return None


def find_brave() -> Path | None:
    return _find_executable(BRAVE_LOCATIONS, ("brave", "brave-browser"))


def find_chrome() -> Path | None:
    return _find_executable(CHROME_LOCATIONS, ("google-chrome", "chrome", "chromium", "chromium-browser"))


def find_edge() -> Path | None:
    return _find_executable(EDGE_LOCATIONS, ("msedge", "microsoft-edge"))


def _browser_choices(browser: str, executable_path: str) -> list[tuple[str, dict]]:
    """Return Playwright launch candidates in priority order for the user's PC."""
    wanted = (browser or "auto").strip().lower()
    brave_path = find_brave()
    brave = {"name": "Brave", "exe": str(brave_path)} if brave_path else None
    custom = (
        {"name": "custom browser", "exe": str(Path(executable_path).expanduser())}
        if executable_path
        else None
    )

    named = {
        "brave": [brave] if brave else [],
        "chrome": [{"name": "Chrome", "channel": "chrome"}],
        "edge": [{"name": "Edge", "channel": "msedge"}],
        "chromium": [{"name": "Chromium"}],
    }

    if wanted in named:
        choices = named[wanted]
        if not choices:
            raise RuntimeError(
                f"Configured browser '{wanted}' was not found on this machine. "
                "Set apply.browser to 'auto' or set apply.browser_path in config.yaml."
            )
    else:
        choices = [
            {"name": "Chrome", "channel": "chrome"},
            {"name": "Edge", "channel": "msedge"},
            brave,
            {"name": "Chromium"},
        ]

    resolved: list[tuple[str, dict]] = []
    if custom:
        resolved.append((custom["name"], {"executable_path": custom["exe"]}))
    for choice in choices:
        if not choice:
            continue
        extra: dict[str, str] = {}
        if choice.get("exe"):
            extra["executable_path"] = choice["exe"]
        elif choice.get("channel"):
            extra["channel"] = choice["channel"]
        resolved.append((choice["name"], extra))
    return resolved


def launch_context(
    playwright,
    session_dir: Path,
    headless: bool = False,
    browser: str = "auto",
    executable_path: str = "",
) -> tuple[object, str]:
    """Open a persistent Playwright browser context using whatever browser is available."""
    session_dir.mkdir(parents=True, exist_ok=True)
    options = {
        "user_data_dir": str(session_dir),
        "headless": headless,
        "viewport": {"width": 1400, "height": 950},
        "args": ["--disable-blink-features=AutomationControlled"],
    }

    failures = []
    for name, extra in _browser_choices(browser, executable_path):
        try:
            context = playwright.chromium.launch_persistent_context(**options, **extra)
            log.info("Browser session is using %s", name)
            return context, name
        except Exception as error:
            failures.append(f"{name}: {str(error).splitlines()[0][:160]}")
            log.debug("Browser %s unavailable: %s", name, error)

    detail = "; ".join(failures) or "no browser configured"
    raise RuntimeError(
        f"No browser could be launched ({detail}). "
        "Set apply.browser_path in config.yaml, or run: python -m playwright install chromium"
    )


def open_url_in_browser(url: str, browser_pref: str = "auto", browser_path: str = "") -> None:
    """Open a URL in the user's configured browser or OS system default browser."""
    if browser_path:
        expanded = Path(os.path.expandvars(browser_path)).expanduser()
        if expanded.exists():
            try:
                subprocess.Popen([str(expanded), url])
                return
            except Exception as error:
                log.debug("Could not launch configured browser_path %s: %s", expanded, error)

    pref = (browser_pref or "auto").strip().lower()
    exe: Path | None = None
    if pref == "brave":
        exe = find_brave()
    elif pref == "chrome":
        exe = find_chrome()
    elif pref == "edge":
        exe = find_edge()

    if exe and exe.exists():
        try:
            if sys.platform == "darwin" and ".app/" in str(exe):
                app_bundle = str(exe).split(".app/")[0] + ".app"
                subprocess.Popen(["open", "-a", app_bundle, url])
            else:
                subprocess.Popen([str(exe), url])
            return
        except Exception as error:
            log.debug("Could not launch %s executable (%s): %s", pref, exe, error)

    # 'auto' (or fallback): use the OS's native default browser and active profile.
    webbrowser.open(url)
