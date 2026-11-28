from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from .learning import lookup, normalize_label
from .profile import ApplyProfile, match_field, yes_no

log = logging.getLogger(__name__)

SKIP_INPUT_TYPES = {
    "hidden",
    "submit",
    "button",
    "reset",
    "image",
    "password",
    "file",
    "checkbox",
    "radio",
    "search",
}

# Questions whose answer is a choice, not a typed value.
CHOICE_KEYS = {"authorized_to_work", "require_sponsorship", "willing_to_relocate"}

# How each site gets from a job page to its application form.
# LinkedIn has two paths: Easy Apply opens a modal on the page, while an
# offsite job shows a plain "Apply" that opens the company's own portal.
ENTRY_LABELS = {
    "greenhouse": ["Apply for this job", "Apply for this role", "Apply"],
    "lever": ["Apply for this job", "Apply for this role", "Apply"],
    "ashby": ["Apply for this job", "Apply", "Start application"],
    "smartrecruiters": ["Apply", "Apply now", "I'm interested"],
    "linkedin": ["Easy Apply", "Apply"],
    "indeed": ["Apply now", "Easily apply", "Apply on company site", "Apply"],
    "instahyre": ["Apply", "Apply now"],
}

# Used when the source-specific labels above find nothing. Sites rename
# their button often; these cover the common variants everywhere.
GENERIC_ENTRY_LABELS = [
    "Apply for this job",
    "Apply for this role",
    "Apply now",
    "Easily apply",
    "Easy Apply",
    "I'm interested",
    "Start application",
    "Apply",
]

# Buttons that move a wizard forward, best match first.
STEP_LABELS = [
    "Save and Continue",
    "Save & Continue",
    "Save and continue",
    "Continue",
    "Next",
    "Review",
    "Proceed",
    "Next step",
]

# Only ever clicked when the user explicitly asks for automatic submission.
SUBMIT_LABELS = [
    "Submit application",
    "Submit my application",
    "Send application",
    "Submit",
]

DESCRIBE_JS = """
el => {
  const bits = [];
  const push = value => {
    if (value && String(value).trim()) bits.push(String(value).replace(/\\s+/g, ' ').trim());
  };
  const readable = value => String(value || '')
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ');

  push(el.getAttribute('aria-label'));
  push(el.getAttribute('placeholder'));

  const id = el.getAttribute('id');
  if (id) {
    try {
      const label = document.querySelector(`label[for="${CSS.escape(id)}"]`);
      if (label) push(label.innerText);
    } catch (error) { /* ignore */ }
  }

  const labelledby = el.getAttribute('aria-labelledby');
  if (labelledby) {
    labelledby.split(/\\s+/).forEach(ref => {
      try {
        const node = document.getElementById(ref);
        if (node) push(node.innerText);
      } catch (error) { /* ignore */ }
    });
  }

  const wrapping = el.closest('label');
  if (wrapping) push(wrapping.innerText);

  const fieldset = el.closest('fieldset');
  if (fieldset) {
    const legend = fieldset.querySelector('legend');
    if (legend) push(legend.innerText);
  }

  // Workday and other React ATS builds put the question in the wrapper,
  // not in a <label for=...>. data-automation-id carries the field name.
  const container = el.closest('[data-automation-id], .form-group, .field, .question');
  if (container) {
    const label = container.querySelector('label, legend');
    if (label) push(label.innerText);
    const auto = container.getAttribute('data-automation-id');
    if (auto) push(readable(auto));
  }

  push(el.getAttribute('name'));
  push(el.getAttribute('data-testid'));
  const auto = el.getAttribute('data-automation-id');
  if (auto) push(readable(auto));
  return bits.join(' | ');
}
"""

# Text that identifies the question a radio group belongs to.
QUESTION_JS = """
el => {
  const bits = [];
  const push = value => {
    if (value && String(value).trim()) bits.push(String(value).replace(/\\s+/g, ' ').trim());
  };
  const readable = value => String(value || '')
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/[_-]+/g, ' ');

  let group = el.closest('[role="radiogroup"], fieldset');
  if (!group) {
    // Workday puts the question on an ancestor named formField-*, not on a
    // fieldset. Walk up, but never accept the radio input itself.
    let node = el.parentElement;
    while (node && node !== document.body) {
      const auto = node.getAttribute('data-automation-id') || '';
      if (auto.indexOf('formField') === 0) { group = node; break; }
      node = node.parentElement;
    }
  }
  if (group) {
    push(group.getAttribute('aria-label'));
    const labelledby = group.getAttribute('aria-labelledby');
    if (labelledby) {
      labelledby.split(/\\s+/).forEach(ref => {
        try {
          const node = document.getElementById(ref);
          if (node) push(node.innerText);
        } catch (error) { /* ignore */ }
      });
    }
    const legend = group.querySelector('legend');
    if (legend) push(legend.innerText);
    const label = group.querySelector('label');
    if (label) push(label.innerText);
    push(readable(group.getAttribute('data-automation-id')));
  }
  push(el.getAttribute('aria-label'));
  push(readable(el.getAttribute('name')));
  return bits.join(' | ');
}
"""

OPTION_LABEL_JS = """
el => {
  const bits = [];
  const push = value => {
    if (value && String(value).trim()) bits.push(String(value).trim());
  };
  const id = el.getAttribute('id');
  if (id) {
    try {
      const label = document.querySelector(`label[for="${CSS.escape(id)}"]`);
      if (label) push(label.innerText);
    } catch (error) { /* ignore */ }
  }
  const wrapping = el.closest('label');
  if (wrapping) push(wrapping.innerText);
  push(el.getAttribute('aria-label'));
  push(el.getAttribute('value'));
  return bits.join(' | ');
}
"""

CHROME_JS = """
el => !!(el.closest('header, nav, footer, [role="search"], [role="banner"], [role="navigation"]'))
"""

FORM_SELECTOR = "input, textarea, select"

# Everything a site might use for a button or a link that looks like one.
CLICK_CANDIDATE_SELECTOR = (
    'button, a, [role="button"], input[type="submit"], input[type="button"]'
)

# Picks the single best control for a set of labels, in the current frame.
# Two rules matter more than the matching itself:
#   1. A control inside <header>/<nav>/<footer> is never a candidate, so a
#      background "Apply" link can't be pressed instead of the form's.
#   2. When an application dialog is open, only controls inside that dialog
#      are considered. Clicking outside it is what used to navigate away,
#      close the apply panel, and leave a dead backdrop locking the scroll.
# Exact names beat prefixes, which beat loose substring matches.
BEST_CLICK_JS = """
(labels) => {
  const norm = value => String(value || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  const wanted = (labels || []).map(norm).filter(Boolean);
  if (!wanted.length) return -1;

  const chrome = el => !!(el.closest('header, nav, footer, [role="search"], [role="banner"], [role="navigation"]'));
  const shown = el => {
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return false;
    const style = getComputedStyle(el);
    return style.visibility !== 'hidden' && style.display !== 'none' && style.opacity !== '0';
  };
  const isDialog = d => {
    if (chrome(d) || !shown(d)) return false;
    const rect = d.getBoundingClientRect();
    return !!d.querySelector('input, textarea, select') || rect.height >= window.innerHeight * 0.35;
  };

  const dialogs = Array.from(
    document.querySelectorAll('[role="dialog"], dialog[open], [aria-modal="true"]')
  ).filter(isDialog);
  const scope = dialogs.length ? dialogs[dialogs.length - 1] : null;

  const name = el => {
    const bits = [];
    if (el.innerText) bits.push(el.innerText);
    if (el.tagName === 'INPUT') bits.push(el.value);
    bits.push(el.getAttribute('aria-label'));
    bits.push(el.getAttribute('title'));
    return norm(bits.filter(Boolean).join(' '));
  };

  const nodes = document.querySelectorAll(
    'button, a, [role="button"], input[type="submit"], input[type="button"]'
  );
  let best = -1;
  let bestScore = 0;
  for (let i = 0; i < nodes.length; i += 1) {
    const el = nodes[i];
    if (chrome(el) || !shown(el)) continue;
    if (el.disabled === true || el.getAttribute('aria-disabled') === 'true') continue;
    if (scope && !scope.contains(el)) continue;
    const text = name(el);
    if (!text) continue;
    let score = 0;
    for (const want of wanted) {
      if (text === want) score = Math.max(score, 100);
      else if (text.indexOf(want) === 0) score = Math.max(score, 70);
      else if (want.length > 3 && text.indexOf(want) !== -1) score = Math.max(score, 45);
    }
    if (!score) continue;
    // A real button beats a link with the same wording.
    if (el.tagName !== 'A') score += 1;
    if (score > bestScore) {
      bestScore = score;
      best = i;
    }
  }
  return best;
}
"""

# Same scoping rule as BEST_CLICK_JS, for an element already in hand. Used
# only as a fallback for markup the selector sweep cannot see (shadow DOM).
IN_DIALOG_JS = """
el => {
  const shown = node => {
    const rect = node.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return false;
    const style = getComputedStyle(node);
    return style.visibility !== 'hidden' && style.display !== 'none';
  };
  const dialogs = Array.from(
    document.querySelectorAll('[role="dialog"], dialog[open], [aria-modal="true"]')
  ).filter(d => {
    if (!shown(d) || d.closest('header, nav, footer')) return false;
    const rect = d.getBoundingClientRect();
    return !!d.querySelector('input, textarea, select') || rect.height >= window.innerHeight * 0.35;
  });
  if (!dialogs.length) return true;
  return dialogs.some(d => d.contains(el));
}
"""

# A dialog that holds form fields is the application itself; leave it alone.
# A small dialog with no fields is a leftover popup (upsell, chat, sign-in
# prompt) and closing it is safe and often what unblocks the page.
STRAY_DIALOG_JS = """
() => {
  const shown = el => {
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return false;
    const style = getComputedStyle(el);
    return style.visibility !== 'hidden' && style.display !== 'none';
  };
  const dialogs = Array.from(
    document.querySelectorAll('[role="dialog"], dialog[open], [aria-modal="true"]')
  ).filter(d => shown(d) && !d.closest('header, nav, footer'));
  let form = 0;
  let stray = 0;
  for (const d of dialogs) {
    const rect = d.getBoundingClientRect();
    if (d.querySelector('input, textarea, select') || rect.height >= window.innerHeight * 0.35) {
      form += 1;
    } else if (rect.height >= 80) {
      stray += 1;
    }
  }
  return {form, stray};
}
"""

# Only restores scrolling when nothing is actually open. Sites set
# overflow:hidden on <html>/<body> while a modal is up and often forget to
# remove it, which leaves the page unable to scroll to the bottom.
RELEASE_SCROLL_JS = """
() => {
  const shown = el => {
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return false;
    const style = getComputedStyle(el);
    return style.visibility !== 'hidden' && style.display !== 'none';
  };
  const blocking = Array.from(
    document.querySelectorAll('[role="dialog"], dialog[open], [aria-modal="true"]')
  ).filter(d => {
    if (!shown(d) || d.closest('header, nav, footer')) return false;
    const rect = d.getBoundingClientRect();
    return !!d.querySelector('input, textarea, select') || rect.height >= window.innerHeight * 0.35;
  });
  if (blocking.length) return 0;
  let fixed = 0;
  for (const node of [document.documentElement, document.body]) {
    if (!node) continue;
    const style = getComputedStyle(node);
    if (style.overflow === 'hidden' || style.overflowY === 'hidden') {
      node.style.setProperty('overflow', 'auto', 'important');
      node.style.setProperty('overflow-y', 'auto', 'important');
      fixed += 1;
    }
  }
  return fixed;
}
"""

# Cookie banners sit on top of the Apply button and swallow the click.
CONSENT_CONTAINER_SELECTOR = (
    '[id*="cookie" i], [class*="cookie" i], [id*="consent" i], [class*="consent" i], '
    '[aria-label*="cookie" i], [aria-label*="consent" i]'
)

# Only ever pressed inside a banner that actually talks about cookies.
CONSENT_LABELS = [
    "Accept all",
    "Accept all cookies",
    "Accept cookies",
    "I accept",
    "Accept",
    "Agree",
    "Got it",
]


@dataclass
class FillResult:
    url: str
    filled: list[str] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)
    resume_uploaded: bool = False
    screenshot: str = ""
    error: str = ""
    submitted: bool = False
    blocked: str = ""
    steps: int = 0
    debug: str = ""
    page: object | None = None


BRAVE_LOCATIONS = [
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/usr/bin/brave-browser",
    "/usr/bin/brave",
]


def find_brave() -> Path | None:
    for raw in BRAVE_LOCATIONS:
        candidate = Path(os.path.expandvars(raw))
        if candidate.exists():
            return candidate
    on_path = shutil.which("brave") or shutil.which("brave-browser")
    return Path(on_path) if on_path else None


def _browser_choices(browser: str, executable_path: str) -> list[tuple[str, dict]]:
    """Which executables to try, in order, for the configured browser."""
    wanted = (browser or "auto").strip().lower()

    brave_path = find_brave()
    brave = {"name": "Brave", "exe": str(brave_path)} if brave_path else None
    custom = {"name": "custom browser", "exe": str(Path(executable_path).expanduser())} if executable_path else None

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
                "Brave is not installed where the apply assistant expects it. "
                "Set apply.browser_path in config.yaml to brave.exe, or run: python -m playwright install chromium"
            )
    else:  # auto: Brave first because it is the user's everyday browser
        choices = [brave, {"name": "Chrome", "channel": "chrome"}, {"name": "Edge", "channel": "msedge"}, {"name": "Chromium"}]

    resolved = []
    if custom:
        resolved.append((custom["name"], {"executable_path": custom["exe"]}))
    for choice in choices:
        if not choice:
            continue
        extra = {}
        if choice.get("exe"):
            extra["executable_path"] = choice["exe"]
        elif choice.get("channel"):
            extra["channel"] = choice["channel"]
        resolved.append((choice["name"], extra))
    return resolved


DEFAULT_CDP_URL = "http://127.0.0.1:9222"


def cdp_address(cdp_url: str) -> tuple[str, int]:
    parsed = urlparse(cdp_url or DEFAULT_CDP_URL)
    return parsed.hostname or "127.0.0.1", parsed.port or 9222


def _port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _brave_running() -> bool:
    try:
        output = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq brave.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
        return "brave.exe" in output.lower()
    except Exception:
        return False


def attach_to_brave(
    playwright,
    cdp_url: str = DEFAULT_CDP_URL,
) -> tuple[object, object]:
    """Attach to an already-visible Brave over the DevTools Protocol.

    Chromium 136 stopped exposing the debugging port on the default
    profile, so this only succeeds when Brave was deliberately started
    with a separate user-data-dir that has the port open. The runner
    falls back to its own Brave profile when it does not.
    """
    host, port = cdp_address(cdp_url)

    if not _port_open(host, port):
        state = "Brave is open" if _brave_running() else "Brave is not running with a debugging port"
        raise RuntimeError(
            f"{state}, but port {port} is closed.\n"
            "Since Chromium 136, Brave and Chrome refuse to open the debugging port\n"
            "on your everyday profile — the change exists to stop malware stealing\n"
            "cookies through it. Attaching to that profile is not possible."
        )

    browser = playwright.chromium.connect_over_cdp(cdp_url)
    context = browser.contexts[0] if browser.contexts else browser.new_context()
    return browser, context


def launch_context(
    playwright,
    session_dir: Path,
    headless: bool = False,
    browser: str = "auto",
    executable_path: str = "",
) -> tuple[object, str]:
    """Open a browser that remembers logins between runs.

    Brave is the default: it is the user's everyday browser, and a Chromium
    build driven through Playwright behaves identically to Chrome here.
    The profile lives in its own folder (apply/session), so Brave can stay
    open while a job run uses it.
    """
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
            log.info("Apply assistant is using %s", name)
            return context, name
        except Exception as error:
            failures.append(f"{name}: {str(error).splitlines()[0][:160]}")
            log.debug("Browser %s unavailable: %s", name, error)

    detail = "; ".join(failures) or "no browser configured"
    raise RuntimeError(
        f"No browser could be launched ({detail}). "
        "Set apply.browser_path in config.yaml, or run: python -m playwright install chromium"
    )


# ---------------------------------------------------------------------
# Page helpers
# ---------------------------------------------------------------------


def _iter_frames(page):
    """Every live frame of the page, including ATS iframes."""
    try:
        frames = list(page.frames)
    except Exception:
        frames = []
    for frame in frames:
        try:
            if frame.is_detached():
                continue
        except Exception:
            pass
        yield frame


def _elements(page, selector: str):
    """Every matching element in every frame."""
    for frame in _iter_frames(page):
        try:
            for element in frame.query_selector_all(selector):
                yield element
        except Exception:
            continue


def _describe(element) -> str:
    try:
        return str(element.evaluate(DESCRIBE_JS) or "")
    except Exception:
        return ""


def _question(element) -> str:
    try:
        return str(element.evaluate(QUESTION_JS) or "")
    except Exception:
        return ""


def _label_parts(label: str) -> list[str]:
    parts: list[str] = []
    for part in str(label or "").split(" | "):
        cleaned = part.strip()
        if cleaned and cleaned.lower() not in {p.lower() for p in parts}:
            parts.append(cleaned)
    return parts[:6]


def _visible(element) -> bool:
    try:
        return element.is_visible() and element.is_enabled()
    except Exception:
        return False


def _in_page_chrome(element) -> bool:
    """True for site navigation, headers and footers.

    Those contain search boxes and newsletter fields that must never be
    treated as application questions.
    """
    try:
        return bool(element.evaluate(CHROME_JS))
    except Exception:
        return False


def _has_value(element) -> bool:
    try:
        return bool(str(element.input_value() or "").strip())
    except Exception:
        return False


def _exact_role_target(page, labels):
    """Fallback for markup the selector sweep cannot see, e.g. shadow DOM.

    Exact accessible names only, and the same chrome/dialog rules apply, so
    this can never click a background control either.
    """
    for label in labels:
        for frame in _iter_frames(page):
            try:
                locator = frame.get_by_role("button", name=label, exact=True)
                if not locator.count():
                    locator = frame.get_by_role("link", name=label, exact=True)
                count = int(locator.count())
            except Exception:
                continue
            if count <= 0:
                continue
            for index in range(min(count, 3)):
                try:
                    element = locator.nth(index).element_handle()
                except Exception:
                    continue
                if element is None:
                    continue
                try:
                    if not element.is_visible() or not element.is_enabled():
                        continue
                    if element.evaluate(CHROME_JS) or not element.evaluate(IN_DIALOG_JS):
                        continue
                except Exception:
                    continue
                return element
    return None


def _best_click(page, labels):
    """The single best button/link for `labels`, or None.

    Delegates the choice to BEST_CLICK_JS, which skips site chrome, skips
    disabled and hidden controls, and — when an application dialog is open —
    only accepts controls inside that dialog.
    """
    labels = [label for label in labels if label]
    if not labels:
        return None
    for frame in _iter_frames(page):
        try:
            index = frame.evaluate(BEST_CLICK_JS, list(labels))
        except Exception:
            continue
        if not isinstance(index, int) or index < 0:
            continue
        try:
            nodes = frame.query_selector_all(CLICK_CANDIDATE_SELECTOR)
            if 0 <= index < len(nodes):
                return nodes[index]
        except Exception:
            continue
    return _exact_role_target(page, labels)


def _click(page, labels, timeout: int = 4000) -> bool:
    """Click the best match for `labels`, scrolling it into view first."""
    target = _best_click(page, labels)
    if target is None:
        return False
    try:
        target.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    try:
        target.click(timeout=timeout)
        return True
    except Exception:
        pass
    # Covered by an overlay: press it directly rather than give up.
    try:
        target.evaluate("el => el.click()")
        return True
    except Exception:
        return False


def _banner_button(container, labels):
    """The first visible button in `container` whose whole label is in `labels`."""
    wanted = {re.sub(r"\s+", " ", label).strip().lower() for label in labels}
    try:
        buttons = container.query_selector_all(
            'button, [role="button"], input[type="button"], input[type="submit"]'
        )
    except Exception:
        return None
    for button in buttons:
        try:
            if not button.is_visible():
                continue
            text = button.inner_text() or button.get_attribute("value") or ""
        except Exception:
            continue
        if re.sub(r"\s+", " ", str(text)).strip().lower() in wanted:
            return button
    return None


def _cookie_containers(page):
    """Visible containers that are both labelled and worded as cookie notices."""
    for frame in _iter_frames(page):
        try:
            containers = frame.query_selector_all(CONSENT_CONTAINER_SELECTOR)
        except Exception:
            continue
        for container in containers:
            try:
                if not container.is_visible():
                    continue
                text = (container.inner_text() or "").lower()
            except Exception:
                continue
            if "cookie" in text:
                yield container


def dismiss_consent(page) -> bool:
    """Accept a cookie banner, but only inside a real cookie banner.

    Scoped to a container whose id/class/aria-label mentions cookies or
    consent *and* whose visible text mentions cookies, so an "Accept" button
    that belongs to the application (a consent checkbox, a terms step) is
    never pressed by mistake. Nothing on the page is hidden or removed.
    """
    clicked = False
    for container in _cookie_containers(page):
        target = _banner_button(container, CONSENT_LABELS)
        if target is None:
            continue
        try:
            target.click(timeout=2000)
            clicked = True
        except Exception:
            continue
    if clicked:
        try:
            page.wait_for_timeout(700)
        except Exception:
            pass
    return clicked


def reject_consent(page) -> bool:
    """Press the reject path when a banner offers no plain Accept."""
    for container in _cookie_containers(page):
        target = _banner_button(
            container, ["Reject all", "Decline", "Only necessary", "Necessary only"]
        )
        if target is None:
            continue
        try:
            target.click(timeout=2000)
            return True
        except Exception:
            continue
    return False


def _dialog_state(page) -> dict:
    state = {"form": 0, "stray": 0}
    for frame in _iter_frames(page):
        try:
            found = frame.evaluate(STRAY_DIALOG_JS) or {}
        except Exception:
            continue
        if not isinstance(found, dict):
            continue
        state["form"] += int(found.get("form") or 0)
        state["stray"] += int(found.get("stray") or 0)
    return state


def release_scroll(page) -> int:
    """Undo a leftover modal scroll lock. Never runs while a form is open."""
    fixed = 0
    for frame in _iter_frames(page):
        try:
            fixed += int(frame.evaluate(RELEASE_SCROLL_JS) or 0)
        except Exception:
            continue
    return fixed


def clear_overlays(page) -> list:
    """Clear what a site left over, without touching the application form.

    Returns a short list of what was done, for the console log. It only
    clicks inside cookie banners, presses Escape on popups that hold no
    form fields, and restores scrolling when nothing is open.
    """
    actions: list = []
    if dismiss_consent(page):
        actions.append("accepted a cookie banner")

    for _ in range(2):
        state = _dialog_state(page)
        if state["form"] or not state["stray"]:
            break
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
            actions.append("closed a leftover popup")
        except Exception:
            break

    if release_scroll(page):
        actions.append("restored page scrolling")
    return actions


def _form_ready(page) -> bool:
    for frame in _iter_frames(page):
        try:
            if frame.query_selector(FORM_SELECTOR):
                return True
        except Exception:
            continue
    return False


def wait_for_form(page, timeout: int = 12000, poll: int = 500) -> bool:
    """Wait until any input appears, in the page or in a nested frame."""
    waited = 0
    while waited < timeout:
        if _form_ready(page):
            return True
        try:
            page.wait_for_timeout(poll)
        except Exception:
            return False
        waited += poll
    return False


def _entry_ready(page) -> bool:
    """True once a real application form (not the site chrome) is showing."""
    selectors = [
        "[role=dialog] input, [role=dialog] textarea, [role=dialog] select",
        "form input, form textarea, form select",
        "[data-automation-id] input, [data-automation-id] textarea, [data-automation-id] select",
    ]
    for frame in _iter_frames(page):
        for selector in selectors:
            try:
                candidates = frame.query_selector_all(selector)
            except Exception:
                continue
            for element in candidates:
                try:
                    if element.is_visible() and not element.evaluate(CHROME_JS):
                        return True
                except Exception:
                    continue
    return False


def wait_for_entry(page, timeout: int = 15000, poll: int = 500) -> bool:
    """Wait for an application form after clicking Apply.

    A page almost always has *some* input (a search box), so waiting for
    "any input" is not enough here — this looks for a dialog, a <form>,
    or Workday's data-automation-id markup, then falls back to any input.
    """
    waited = 0
    while waited < timeout:
        if _entry_ready(page):
            return True
        try:
            page.wait_for_timeout(poll)
        except Exception:
            return False
        waited += poll
    return wait_for_form(page, timeout=2000)


def _page_text(page) -> str:
    try:
        return (page.inner_text("body") or "").lower()
    except Exception:
        return ""


def page_has_form(page) -> bool:
    """True when an application form is on screen (not just site chrome)."""
    return _entry_ready(page)


def _click_entry(page, source: str) -> bool:
    labels = list(ENTRY_LABELS.get(source, []))
    for label in GENERIC_ENTRY_LABELS:
        if label not in labels:
            labels.append(label)
    return _click(page, labels)


def open_application(page, source: str, url: str, timeout: int = 60000):
    """Go to the job, click its Apply control, and return the form's page.

    Some sites (LinkedIn offsite jobs, Indeed especially) open the
    application in a second tab. When that happens the filler follows it,
    because the original tab has no form on it.
    """
    page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    page.wait_for_timeout(1500)

    # A cookie banner sits over the Apply button and eats the click.
    if dismiss_consent(page) or reject_consent(page):
        page.wait_for_timeout(500)
    release_scroll(page)

    # Watch for a second tab without blocking: expect_page would sit for its
    # whole timeout on every job that opens in place, which is most of them.
    try:
        before = list(page.context.pages)
    except Exception:
        before = []

    clicked = _click_entry(page, source)
    popup = None

    if clicked:
        try:
            page.wait_for_timeout(1500)
        except Exception:
            pass
        try:
            candidates = list(page.context.pages)
        except Exception:
            candidates = []
        for candidate in candidates:
            if not any(candidate is seen for seen in before):
                popup = candidate

    if popup is not None:
        try:
            popup.wait_for_load_state("domcontentloaded", timeout=timeout)
            popup.bring_to_front()
        except Exception:
            popup = None

    if popup is not None:
        page = popup
        wait_for_entry(page)
        return page

    if clicked:
        wait_for_entry(page)
    return page


def _select_answer(element, key: str, answer: str) -> bool:
    if key not in CHOICE_KEYS:
        return False
    target = yes_no(answer).lower()
    try:
        for option in element.query_selector_all("option"):
            text = str(option.inner_text() or "").strip().lower()
            if text == target or text.startswith(target):
                value = option.get_attribute("value")
                element.select_option(value=value if value is not None else text)
                return True
    except Exception:
        return False
    return False


def _select_text(element, answer: str) -> bool:
    """Choose the option whose text matches a learned free-text answer."""
    target = normalize_label(answer)
    try:
        for option in element.query_selector_all("option"):
            text = str(option.inner_text() or "").strip()
            if not text:
                continue
            normalized = normalize_label(text)
            if normalized == target or normalized.startswith(target):
                value = option.get_attribute("value")
                element.select_option(value=value if value is not None else text)
                return True
    except Exception:
        return False
    return False


def _choose_radio(options: list, answer: str) -> bool:
    """Click the radio whose label matches the answer."""
    target = normalize_label(answer)
    if not target:
        return False
    for option in options:
        try:
            label = str(option.evaluate(OPTION_LABEL_JS) or "")
        except Exception:
            continue
        text = normalize_label(label)
        if not text:
            continue
        if text == target or text.startswith(target) or target in text:
            try:
                option.check(timeout=3000)
                return True
            except Exception:
                continue
    return False


def _radio_groups(page) -> list[tuple[str, list]]:
    """Radio inputs grouped by name, with the question they answer."""
    groups: dict[str, dict] = {}
    for element in _elements(page, "input[type=radio]"):
        try:
            if not _visible(element) or _in_page_chrome(element):
                continue
            name = element.get_attribute("name") or ""
            question = _question(element)
            key = f"{name}::{normalize_label(question)}"
            groups.setdefault(key, {"question": question, "options": []})["options"].append(element)
        except Exception:
            continue
    return [(group["question"], group["options"]) for group in groups.values()]


def fill_radios(
    page,
    profile: ApplyProfile,
    learnings: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    filled: list[str] = []
    unanswered: list[str] = []

    for group in _radio_groups(page):
        question, options = group
        if not question:
            continue
        if any(_is_checked(option) for option in options):
            continue  # already answered, do not override

        key = match_field(question)
        answer = ""
        if key and profile.value(key):
            answer = profile.value(key)
        else:
            learned = lookup(learnings or {}, _label_parts(question))
            if learned:
                answer = learned[1]

        if not answer:
            text = _label_parts(question)
            if text:
                unanswered.append(text[0])
            continue

        if _choose_radio(options, answer):
            filled.append(key or "learned")
        else:
            label = _label_parts(question)
            unanswered.append(f"{label[0] if label else 'choice question'} (choice)")

    return filled, unanswered


def _is_checked(element) -> bool:
    try:
        return bool(element.is_checked())
    except Exception:
        return False


def fill_fields(
    page,
    profile: ApplyProfile,
    learnings: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    filled: list[str] = []
    unanswered: list[str] = []
    seen_labels: set[str] = set()

    for element in _elements(page, "input, textarea, select"):
        try:
            if not _visible(element) or _has_value(element) or _in_page_chrome(element):
                continue

            tag = str(element.evaluate("el => el.tagName.toLowerCase()") or "").lower()
            input_type = str(element.get_attribute("type") or "text").lower()
            if tag == "input" and input_type in SKIP_INPUT_TYPES:
                continue
            if element.get_attribute("readonly") is not None:
                continue

            label = _describe(element)
            parts = _label_parts(label)
            key = match_field(label)

            if key:
                answer = profile.value(key)
                source = key
                if not answer:
                    unanswered.append(f"{parts[0] if parts else label} ({key} is empty in apply_profile.yaml)")
                    continue
            else:
                # Nothing in the profile matched: reuse an answer typed into
                # an earlier form, if this exact question has been seen.
                learned = lookup(learnings or {}, parts)
                if not learned:
                    text = parts[0] if parts else ""
                    if text and text.lower() not in seen_labels:
                        seen_labels.add(text.lower())
                        unanswered.append(text)
                    continue
                source = "learned"
                answer = learned[1]

            if tag == "select":
                if key and _select_answer(element, key, answer):
                    filled.append(source)
                elif _select_text(element, answer):
                    filled.append(source)
                else:
                    unanswered.append(f"{parts[0] if parts else label} (dropdown)")
                continue

            element.fill(answer)
            filled.append(source)
        except Exception as error:
            log.debug("Could not fill a field: %s", error)

    return filled, unanswered


def capture_answers(page, profile: ApplyProfile) -> dict[str, str]:
    """Read back the fields the user filled by hand so they can be learned.

    Only values that are not already in the profile are kept, which means
    a form copy of the profile is never mistaken for a new answer.
    """
    known = {
        str(value).strip().casefold()
        for value in profile.answers().values()
        if str(value).strip()
    }
    captured: dict[str, str] = {}

    for element in _elements(page, "input, textarea, select"):
        try:
            if not _visible(element) or _in_page_chrome(element):
                continue

            tag = str(element.evaluate("el => el.tagName.toLowerCase()") or "").lower()
            input_type = str(element.get_attribute("type") or "text").lower()
            if tag == "input" and input_type in SKIP_INPUT_TYPES:
                continue

            if tag == "select":
                value = element.evaluate("el => (el.options[el.selectedIndex] || {}).text || ''")
            else:
                value = element.input_value()
            value = str(value or "").strip()
            if not value or value.casefold() in known:
                continue

            parts = _label_parts(_describe(element))
            if not parts:
                continue
            captured[parts[0]] = value
        except Exception:
            continue

    return captured


def upload_resume(page, resume_path: Path | None) -> bool:
    if not resume_path or not Path(resume_path).exists():
        return False
    for element in _elements(page, "input[type=file]"):
        try:
            element.set_input_files(str(resume_path))
            page.wait_for_timeout(1500)
            return True
        except Exception:
            continue
    return False


def _click_step(page) -> bool:
    """Advance a multi-step form (Workday, Lever, LinkedIn Easy Apply)."""
    return _click(page, STEP_LABELS)


def _click_submit(page) -> bool:
    """Press the site's final Submit. Only called when --submit was asked for."""
    return _click(page, SUBMIT_LABELS, timeout=5000)


def _signature(page) -> str:
    try:
        length = page.evaluate("() => (document.body ? document.body.innerText.length : 0)")
    except Exception:
        length = 0
    try:
        return f"{page.url}|{length}"
    except Exception:
        return str(length)


def _needs_signin(page) -> bool:
    """A password field plus sign-in wording means the site wants an account."""
    for frame in _iter_frames(page):
        try:
            password = frame.query_selector("input[type=password]")
            if not password or not password.is_visible():
                continue
            text = (frame.inner_text("body") or "").lower()
            if any(word in text for word in ("create account", "sign in", "log in", "register")):
                return True
        except Exception:
            continue
    return False


def _looks_blocked(page) -> str:
    """Name a wall the assistant cannot pass on its own."""
    text = _page_text(page)
    for needle, reason in (
        ("verify you are human", "captcha"),
        ("captcha", "captcha"),
        ("unusual activity", "captcha"),
        ("access denied", "blocked"),
    ):
        if needle in text:
            return reason
    if ("sign in" in text or "log in" in text) and "apply" in text and not _entry_ready(page):
        return "sign-in"
    return ""


def screenshot(page, directory: Path, label: str) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-z0-9]+", "-", str(label).lower()).strip("-")[:60] or "job"
    path = directory / f"{safe}.png"
    try:
        page.screenshot(path=str(path), full_page=True)
        return str(path)
    except Exception as error:
        log.debug("Screenshot failed: %s", error)
        return ""


def save_debug(page, directory: Path, label: str) -> str:
    """Keep the HTML of a page the filler could not read.

    Without this, "nothing recognised" is impossible to diagnose: the page
    is gone once the browser moves on.
    """
    directory.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-z0-9]+", "-", str(label).lower()).strip("-")[:60] or "job"
    stamp = datetime.now().strftime("%H%M%S")
    path = directory / f"{safe}-{stamp}.html"
    try:
        path.write_text(page.content(), encoding="utf-8")
        return str(path)
    except Exception as error:
        log.debug("Debug HTML failed: %s", error)
        return ""


def fill_page(
    page,
    profile: ApplyProfile,
    learnings: dict[str, str] | None = None,
    submit: bool = False,
    max_steps: int = 6,
) -> FillResult:
    """Fill the form that is on screen now, walking any wizard steps.

    Separate from prepare_form so it can be run again on demand — after
    you sign in, after a page finishes loading, or after you click into a
    portal by hand. It never navigates.
    """
    result = FillResult(url=str(getattr(page, "url", "") or ""))
    result.page = page

    # Popups left over from the site can cover fields and lock the scroll.
    cleared = clear_overlays(page)
    if cleared:
        log.info("Cleared before filling: %s", ", ".join(cleared))

    total_filled: list[str] = []
    total_unanswered: list[str] = []
    previous = None

    for step in range(1, max_steps + 1):
        filled, unanswered = fill_fields(page, profile, learnings)
        radio_filled, radio_unanswered = fill_radios(page, profile, learnings)
        filled.extend(radio_filled)
        unanswered.extend(radio_unanswered)
        if upload_resume(page, profile.resume_path):
            result.resume_uploaded = True

        total_filled.extend(filled)
        for item in unanswered:
            if item not in total_unanswered:
                total_unanswered.append(item)

        result.steps = step

        if submit and _click_submit(page):
            result.submitted = True
            page.wait_for_timeout(3000)
            break

        if not _click_step(page):
            break

        page.wait_for_timeout(1200)
        wait_for_form(page, timeout=8000)

        signature = _signature(page)
        if signature == previous:
            # The step did not change: a validation error is blocking
            # progress, so stop instead of clicking Next forever.
            break
        previous = signature

    result.filled = total_filled
    result.unanswered = total_unanswered
    # Leave the page scrollable for the person reviewing it.
    release_scroll(page)
    return result


def refill(
    page,
    profile: ApplyProfile,
    learnings: dict[str, str] | None = None,
    submit: bool = False,
    max_steps: int = 6,
) -> FillResult:
    """Read the current page again and fill whatever it now shows."""
    wait_for_form(page, timeout=4000)
    result = fill_page(page, profile, learnings, submit=submit, max_steps=max_steps)
    if _needs_signin(page):
        result.blocked = result.blocked or "sign-in"
    return result


def prepare_form(
    page,
    source: str,
    url: str,
    profile: ApplyProfile,
    screenshots: Path,
    label: str,
    learnings: dict[str, str] | None = None,
    submit: bool = False,
    max_steps: int = 6,
    debug_dir: Path | None = None,
) -> FillResult:
    """Open a job, fill its form — including every step of a wizard.

    The assistant fills and moves forward, then stops on the review page
    unless `submit` is true. It never presses Submit on its own otherwise.
    """
    result = FillResult(url=url)
    try:
        page = open_application(page, source, url)
        result.page = page
        wait_for_form(page, timeout=8000)

        filled = fill_page(page, profile, learnings, submit=submit, max_steps=max_steps)
        result.filled = filled.filled
        result.unanswered = list(filled.unanswered)
        result.resume_uploaded = filled.resume_uploaded
        result.submitted = filled.submitted
        result.steps = filled.steps

        if _needs_signin(page):
            result.blocked = "sign-in"
            result.unanswered.append("This site wants you to sign in or create an account first")
        elif not result.filled and not result.submitted:
            result.blocked = _looks_blocked(page)

        result.screenshot = screenshot(page, screenshots, label)

        if not result.filled and not result.submitted:
            target = Path(debug_dir) if debug_dir else Path(screenshots).parent / "debug"
            result.debug = save_debug(page, target, label)
    except Exception as error:
        result.error = str(error)[:300]
        result.screenshot = screenshot(page, screenshots, f"{label}-error")
    return result
