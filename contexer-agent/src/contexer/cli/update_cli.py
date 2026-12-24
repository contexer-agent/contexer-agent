"""``contexer update``: update this copy of Contexer to the newest release on PyPI.

It asks pypi.org for the newest ``contexer-agent`` only when this command is run; no other command checks.
How this copy was installed decides the command that updates it:

- ``uv tool install``: the tool's environment holds ``uv-receipt.toml``, so ``uv tool upgrade contexer-agent``;
- ``pipx install``: the environment holds ``pipx_metadata.json``, so ``pipx upgrade contexer-agent``;
- ``pip``: ``python -m pip install --upgrade contexer-agent`` with the Python Contexer runs on, not a
  ``pip.exe`` launcher, which can point at a Python that is gone ("Fatal error in launcher");
- ``uv pip`` into an environment with no pip in it: ``uv pip install --upgrade --python <that Python>``.

A copy installed from a checkout, a git URL or a file (``direct_url.json``) is not touched: updating it
from PyPI would replace what the person chose to run.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from importlib import metadata
from importlib.util import find_spec
from pathlib import Path

import typer
from rich.console import Console

from contexer import __version__
from contexer.addresses import without_credentials
from contexer.cli import term
from contexer.cli.term import escape

PACKAGE = "contexer-agent"
PYPI_URL = f"https://pypi.org/pypi/{PACKAGE}/json"
CHANGELOG_URL = "https://github.com/contexer-agent/contexer-agent/blob/main/contexer-agent/CHANGELOG.md"
# Seconds to wait for pypi.org: a network that is not there must not make the command hang.
PYPI_TIMEOUT = 10.0
REINSTALL = f"uv tool install --force {PACKAGE}"


class UpdateError(Exception):
    """The newest version could not be found out."""


@dataclass(frozen=True)
class Install:
    """How this copy was installed: its kind, the command that updates it, and for a source install where from."""

    kind: str
    command: list[str] = field(default_factory=list)
    source: str = ""


def detect(prefix: Path, direct_url: str | None, installer: str | None, has_pip: bool) -> Install:
    """The kind of install, from the environment's files and the package's own install records."""
    if direct_url:
        try:
            source = str(json.loads(direct_url).get("url", ""))
        except (ValueError, AttributeError):
            source = ""
        return Install("source", [], source=without_credentials(source) or "a local copy")
    if (prefix / "uv-receipt.toml").is_file():
        return Install("uv tool", ["uv", "tool", "upgrade", PACKAGE])
    if (prefix / "pipx_metadata.json").is_file():
        return Install("pipx", ["pipx", "upgrade", PACKAGE])
    if (installer or "").strip().lower() == "uv" and not has_pip:
        return Install("uv pip", ["uv", "pip", "install", "--upgrade", "--python", sys.executable, PACKAGE])
    return Install("pip", [sys.executable, "-m", "pip", "install", "--upgrade", PACKAGE])


def _read(dist: metadata.Distribution | None, name: str) -> str | None:
    if dist is None:
        return None
    try:
        return dist.read_text(name)
    except OSError:
        return None


def how_installed() -> Install:
    """How the copy of Contexer that is running was installed."""
    try:
        dist: metadata.Distribution | None = metadata.distribution(PACKAGE)
    except metadata.PackageNotFoundError:
        dist = None
    if dist is None:  # run from a source tree with PYTHONPATH, with no install record at all
        return Install("source", [], source=str(Path(__file__).resolve().parents[2]))
    return detect(
        Path(sys.prefix), _read(dist, "direct_url.json"), _read(dist, "INSTALLER"), find_spec("pip") is not None
    )


def newest_version() -> str:
    """The newest release of ``contexer-agent`` on PyPI."""
    import httpx

    try:
        response = httpx.get(PYPI_URL, timeout=PYPI_TIMEOUT, follow_redirects=True)
        response.raise_for_status()
        version = response.json()["info"]["version"]
    except httpx.HTTPError as exc:
        raise UpdateError(f"could not reach pypi.org: {exc}") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise UpdateError(f"pypi.org did not answer with a version: {exc}") from exc
    return str(version)


def _newer(newest: str, current: str) -> bool:
    from packaging.version import InvalidVersion, Version

    try:
        return Version(newest) > Version(current)
    except InvalidVersion:
        return newest != current


def _tool_missing(command: list[str]) -> str:
    """The program of ``command`` when it cannot be found on the PATH, else empty."""
    program = command[0]
    if program == sys.executable:
        return ""
    return "" if shutil.which(program) else program


def _run(command: list[str]) -> int:
    """Run the update with its own output on the terminal; its exit code."""
    try:
        return subprocess.run(command, check=False).returncode
    except OSError:
        return 127


def _running_launcher() -> Path | None:
    """On Windows, the ``contexer.exe`` this process was started from. The launcher keeps its own file open
    until Contexer exits, so no installer can replace it then, and it cannot be renamed out of the way."""
    if sys.platform != "win32" or not sys.argv:
        return None
    exe = Path(sys.argv[0])
    if exe.suffix.lower() != ".exe":  # pip's launcher takes ".exe" off sys.argv[0]
        exe = exe.with_name(f"{exe.name}.exe")
    return exe if exe.name.lower() == "contexer.exe" and exe.is_file() else None


# The process that finishes an update on Windows once contexer.exe has exited. Standard library only: the
# package it would import from is what the update replaces. Its one argument is ``finish_args`` as JSON.
FINISH = r"""
import json, subprocess, sys
a = json.loads(sys.argv[1])
if a["wait_for"] and sys.platform == "win32":
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x00100000, False, a["wait_for"])  # SYNCHRONIZE
    if h:
        k.WaitForSingleObject(h, 60000)
        k.CloseHandle(h)
def say(marks, text):
    fancy, plain = marks
    try:
        fancy.encode(sys.stdout.encoding or "utf-8")
    except (UnicodeEncodeError, LookupError):
        fancy = plain
    print(fancy + " " + text, flush=True)
print(flush=True)
try:
    code = subprocess.run(a["command"], check=False).returncode
except OSError:
    code = 127
print(flush=True)
if code != 0:
    say(a["fail"], "Not updated: `" + a["shown"] + "` exited with " + str(code) + "; its own output is above.")
    print("  Next: run `" + a["shown"] + "` yourself, with no Contexer command running.", flush=True)
    sys.exit(3)
check = "import importlib.metadata as m; print(m.version('contexer-agent'))"
try:
    now = subprocess.run([sys.executable, "-c", check], capture_output=True, text=True, timeout=60).stdout.strip()
except Exception:
    now = ""
if now == a["newest"]:
    say(a["done"], "Contexer is now " + now + ". What changed: " + a["changelog"])
    sys.exit(0)
say(a["fail"], "Not updated: Contexer is still " + (now or "the old version") + " after `" + a["shown"] + "`.")
print("  Next: try `contexer update` again in a minute; if it stays, reinstall with `" + a["reinstall"] + "`.", flush=True)
sys.exit(2)
"""


def finish_args(command: list[str], newest: str, wait_for: int) -> dict[str, object]:
    """What ``FINISH`` needs: the command, the version it should leave, and the process to wait for."""
    return {
        "command": command,
        "shown": _shown(command),
        "newest": newest,
        "wait_for": wait_for,
        "done": ["✓", "+"],  # the marks of cli/term.py, and the ones it uses where they cannot be shown
        "fail": ["✗", "x"],
        "changelog": CHANGELOG_URL,
        "reinstall": REINSTALL,
    }


def _hand_off(command: list[str], newest: str) -> None:
    """Start ``FINISH`` in this console, waiting for the launcher (this process's parent) to exit."""
    args = [sys.executable, "-c", FINISH, json.dumps(finish_args(command, newest, wait_for=os.getppid()))]
    # Out of the launcher's job, so ending the launcher does not end this process with it.
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        subprocess.Popen(args, creationflags=breakaway)
    except OSError:
        subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _version_after() -> str:
    """The version installed now, asked of a new Python process: this one still has the old one loaded."""
    code = f"import importlib.metadata as m; print(m.version({PACKAGE!r}))"
    try:
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip()


def _shown(command: list[str]) -> str:
    """The command as it would be typed, with the full path of the Python it runs on."""
    if sys.platform == "win32":
        return subprocess.list2cmdline(command)
    import shlex

    return shlex.join(command)


def update(
    check: bool = typer.Option(False, "--check", help="Say whether a newer release is out, and change nothing."),
) -> None:
    """Update Contexer to the newest release on PyPI, with the command for how it was installed."""
    console = Console()
    term.header(console, "update", f"version {__version__}")
    install = how_installed()
    run_yourself = (
        f"run `{_shown(install.command)}` yourself, or see {CHANGELOG_URL}."
        if install.command
        else f"see {CHANGELOG_URL}."
    )
    try:
        newest = newest_version()
    except UpdateError as exc:
        term.error(
            console, "Cannot check for updates", f"{exc}.", f"check the connection and try again, or {run_yourself}", 2
        )
        raise typer.Exit(code=2) from None

    if not _newer(newest, __version__):
        term.note(console, "pass", f"Contexer {escape(__version__)} is the newest release.")
        raise typer.Exit(code=0)
    if check:
        term.note(
            console,
            "info",
            f"Contexer {escape(newest)} is out; this is {escape(__version__)}. Update with `contexer update`.",
        )
        console.print(f"  [dim]What changed: {CHANGELOG_URL}[/]")
        raise typer.Exit(code=0)

    if install.kind == "source":
        term.error(
            console,
            "Not updated",
            f"this copy of Contexer was installed from {install.source}, not from PyPI, so it is left as it is.",
            f"in a checkout, `git pull`; to move to the release on PyPI instead, `{REINSTALL}` (or pip install {PACKAGE}).",
            2,
        )
        raise typer.Exit(code=2)
    missing = _tool_missing(install.command)
    if missing:
        term.error(
            console,
            "Not updated",
            f"this copy was installed with {install.kind}, and `{missing}` is not on the PATH.",
            f"put `{missing}` on the PATH and run `contexer update` again, or run `{_shown(install.command)}` where it is.",
            2,
        )
        raise typer.Exit(code=2)

    term.note(
        console, "info", f"Updating {escape(__version__)} to {escape(newest)} with `{escape(_shown(install.command))}`"
    )
    if _running_launcher() is not None:
        term.note(
            console,
            "info",
            "It finishes in this window as soon as this command ends: Windows cannot replace the contexer.exe "
            "that is running.",
        )
        _hand_off(install.command, newest)
        raise typer.Exit(code=0)
    console.print()
    code = _run(install.command)
    console.print()
    if code != 0:
        term.error(
            console,
            "Not updated",
            f"`{_shown(install.command)}` exited with {code}; its own output is above.",
            f"fix what it said and run `contexer update` again, or {run_yourself}",
            3,
        )
        raise typer.Exit(code=3)

    now = _version_after()
    if now and not _newer(newest, now):
        term.note(console, "pass", f"Contexer is now {escape(now)}. What changed: {CHANGELOG_URL}")
        raise typer.Exit(code=0)
    term.error(
        console,
        "Not updated",
        f"Contexer is still {now or 'the old version'} after `{_shown(install.command)}`.",
        f"a new release can take a minute to reach every PyPI mirror, so try again soon; if it stays, the install may be "
        f"pinned to a version: reinstall with `{REINSTALL}`.",
        2,
    )
    raise typer.Exit(code=2)
