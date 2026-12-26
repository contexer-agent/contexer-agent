"""Recognising a missing or broken browser, so users get the fix, not a red herring.

When Playwright's Chromium is not installed, every launch fails with a long
message; surfaced naively it reads as "application unreachable".
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from contexer.browser.launch import START_TIMEOUT_SECONDS, BrowserStartError, chromium

# Playwright has to be run with the Python that Contexer is installed in. After `uv tool install` or `pipx`
# that is not the `python` on PATH, so the hints never say `python -m playwright`.
INSTALL_COMMAND = "contexer setup --browser"
INSTALL_ADVICE = f". Run: {INSTALL_COMMAND}"
INSTALL_HINT = f"Chromium for Playwright is not installed{INSTALL_ADVICE}"
# How a browser that is there is described when it does not start: another download may help, a plain install does not.
DOES_NOT_START = "Chromium is installed and does not start"
SLOW_HINT = f"Chromium did not start within {START_TIMEOUT_SECONDS:.0f} s; the machine may be short of memory"
LINUX_DEPS_HINT = (
    "Chromium cannot start: system libraries are missing. Run: "
    f'"{sys.executable}" -m playwright install-deps chromium'
)

_MISSING_MARKERS = (
    "executable doesn't exist",
    "looks like playwright was just installed",
    "please run the following command to download new browsers",
)
_DEPS_MARKERS = ("host system is missing dependencies", "error while loading shared libraries")
_PROGRAM = re.compile(r"(?:doesn't exist at |<launching> )(.+?)(?= --|$)", re.MULTILINE)


def browser_problem(error: str | None) -> str | None:
    """A one-line, actionable diagnosis if ``error`` is a browser-install problem."""
    if not error:
        return None
    lowered = error.lower()
    if any(marker in lowered for marker in _MISSING_MARKERS):
        return INSTALL_HINT
    if any(marker in lowered for marker in _DEPS_MARKERS):
        return LINUX_DEPS_HINT
    return None


def did_not_start(error: BrowserStartError) -> str:
    """Why there is no browser, in one line for a person: the fix where it is known, else what the second start said."""
    first = (str(error).strip().splitlines() or ["it did not say why"])[0]
    return browser_problem(str(error)) or f"Chromium did not start, and was started twice: {first[:300]}"


def _folder_of(error: str) -> Path | None:
    """The folder Playwright keeps the browser in (``ms-playwright/chromium-1234``), by the program it named, when it is there."""
    program = _PROGRAM.search(error)
    folder = next((parent for parent in Path(program[1]).parents if parent.name.startswith("chromium")), None) if program else None
    return folder if folder is not None and folder.is_dir() else None


async def chromium_status() -> tuple[bool, str]:
    """(ok, detail): whether Chromium can actually launch here."""
    try:
        import playwright.async_api  # noqa: F401
    except ImportError:
        return False, "The playwright package is missing. Run: pip install playwright"
    try:
        async with chromium(headless=True) as browser:
            return True, f"Chromium {browser.version}"
    except Exception as exc:
        if isinstance(exc, BrowserStartError) and exc.__cause__ is None:  # Playwright said nothing until the time was up
            return False, SLOW_HINT
        problem, folder = browser_problem(str(exc)), _folder_of(str(exc))
        if folder is not None and problem != LINUX_DEPS_HINT:
            return False, f"{DOES_NOT_START}. It is in {folder} and answered: {str(exc).splitlines()[0][:300]}"
        return False, problem or f"Chromium failed to start: {str(exc).splitlines()[0][:200]}"
