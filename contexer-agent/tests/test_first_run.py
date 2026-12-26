"""The first minutes of a new user (T5.3): a clean install has no browser yet.

Found by following `docs/try-it.md` from a wheel in a fresh environment: `contexer demo`, the first command
the help names, ended with "Run: python -m playwright install chromium". With `uv tool install` or `pipx`,
the install the guide recommends, `python` is another Python that has no Playwright, so that command fails.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app, setup_cli
from contexer.observer.browser import INSTALL_HINT, LINUX_DEPS_HINT

WORKS_ANYWHERE = "contexer setup --browser"


@pytest.fixture
def chromium(monkeypatch: pytest.MonkeyPatch):
    """Chromium is missing until the install command has run. Returns the install commands that were run."""
    calls: list[list[str]] = []

    async def status() -> tuple[bool, str]:
        return (True, "Chromium 140.0") if calls else (False, INSTALL_HINT)

    monkeypatch.setattr("contexer.observer.browser.chromium_status", status)
    monkeypatch.setattr(setup_cli.subprocess, "call", lambda argv: calls.append(argv) or 0)
    return calls


def test_every_hint_names_a_command_that_works_however_contexer_was_installed() -> None:
    assert WORKS_ANYWHERE in INSTALL_HINT and "python -m playwright install chromium" not in INSTALL_HINT
    # The Linux libraries are installed by Playwright itself: the hint names this install's Python, not "python".
    assert sys.executable in LINUX_DEPS_HINT and "install-deps chromium" in LINUX_DEPS_HINT


def test_setup_browser_installs_chromium_and_asks_for_nothing_else(chromium: list[list[str]]) -> None:
    result = CliRunner().invoke(app, ["setup", "--browser"])  # no input given: a question would end it
    assert result.exit_code == 0, result.output
    assert chromium == [[sys.executable, "-m", "playwright", "install", "chromium"]]
    assert "Chromium 140.0" in result.output and "provider" not in result.output.lower()


def test_setup_browser_says_so_when_chromium_is_already_there(monkeypatch: pytest.MonkeyPatch) -> None:
    async def status() -> tuple[bool, str]:
        return True, "Chromium 140.0"

    monkeypatch.setattr("contexer.observer.browser.chromium_status", status)
    monkeypatch.setattr(setup_cli.subprocess, "call", lambda argv: pytest.fail("nothing to install"))
    result = CliRunner().invoke(app, ["setup", "--browser"])
    assert result.exit_code == 0 and "Chromium 140.0" in result.output


def test_setup_browser_fails_loudly_when_the_download_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async def status() -> tuple[bool, str]:
        return False, INSTALL_HINT

    monkeypatch.setattr("contexer.observer.browser.chromium_status", status)
    monkeypatch.setattr(setup_cli.subprocess, "call", lambda argv: 1)
    result = CliRunner().invoke(app, ["setup", "--browser"])
    assert result.exit_code == 1 and "did not install" in result.output


def test_declining_the_download_leaves_the_command_that_works(chromium: list[list[str]]) -> None:
    console = Console(record=True, width=120)
    assert not setup_cli.ensure_browser(console, ask=False)  # --yes never downloads 150 MB unasked
    assert WORKS_ANYWHERE in console.export_text() and chromium == []


def test_doctor_names_the_same_command(monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.cli import doctor_cli

    async def status() -> tuple[bool, str]:
        return False, INSTALL_HINT

    monkeypatch.setattr("contexer.observer.browser.chromium_status", status)
    browser = next(f for f in doctor_cli.environment_findings() if f.area == "Browser")
    assert browser.fix == WORKS_ANYWHERE


def test_the_demo_offers_the_browser_to_a_person_before_it_runs_the_checks(
    chromium: list[list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The demo is the first command a new user runs. With a person there, it installs what it needs and goes on."""
    from contexer.cli import demo_cli

    asked: list[str] = []
    monkeypatch.setattr(demo_cli, "is_interactive", lambda: True)
    monkeypatch.setattr(setup_cli.typer, "confirm", lambda text, **_k: asked.append(text) or True)
    result = CliRunner().invoke(app, ["demo", "--dir", str(tmp_path / "demo")])
    assert len(asked) == 1 and "Chromium" in asked[0]
    assert chromium == [[sys.executable, "-m", "playwright", "install", "chromium"]]
    assert result.exit_code == 1 and "refesh is not defined" in result.output  # and the demo went on to catch the bug


def test_the_demo_asks_nobody_when_nobody_is_there(chromium: list[list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup_cli.typer, "confirm", lambda *_a, **_k: pytest.fail("nobody to ask"))
    CliRunner().invoke(app, ["demo", "--dir", str(tmp_path / "demo")])
    assert chromium == []


# -- a browser that is there and does not start (#365) ------------------------------------------------------------------

INSTALL = [sys.executable, "-m", "playwright", "install", "chromium"]
# What Playwright 1.62 answered for a browser folder with no program in it, a damaged program, and one that ends at once.
GONE = "BrowserType.launch: Executable doesn't exist at {exe}\n╔═════╗\n║ Looks like Playwright was just installed or updated. ║"
DAMAGED = "BrowserType.launch: spawn UNKNOWN\nCall log:\n  - <launching> {exe} --headless --no-sandbox\n"
ENDS = "BrowserType.launch: Target page, context or browser has been closed\nBrowser logs:\n\n<launching> {exe} --headless\n<launched> pid=7\n"


def _setup_browser(monkeypatch: pytest.MonkeyPatch, *answers: Exception | None, exit_code: int = 0) -> tuple[int, str, list[list[str]]]:
    """`contexer setup --browser` with a Chromium that gives ``answers`` in turn (None: it starts)."""
    from contextlib import asynccontextmanager

    left, calls = list(answers), []

    @asynccontextmanager
    async def start(headless: bool = True):
        answer = left.pop(0)
        if answer is not None:
            raise answer
        yield SimpleNamespace(version="140.0")

    monkeypatch.setattr("contexer.observer.browser.chromium", start)
    monkeypatch.setattr(setup_cli.subprocess, "call", lambda argv: calls.append(argv) or exit_code)
    result = CliRunner().invoke(app, ["setup", "--browser"])
    assert left == [] and isinstance(result.exception, SystemExit | None), result.output
    return result.exit_code, " ".join(result.output.split()), calls


def _folder(tmp_path: Path) -> tuple[Path, Path]:
    folder = tmp_path / "ms playwright" / "chromium_headless_shell-1234"  # a home folder can have a space in its name
    folder.mkdir(parents=True)
    return folder, folder / "chrome-headless-shell-win64" / "chrome-headless-shell.exe"


@pytest.mark.parametrize("answer", [GONE, DAMAGED, ENDS], ids=["its program is gone", "damaged", "ends at once"])
def test_an_installed_browser_that_does_not_start_is_downloaded_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    """Without `--force` Playwright sees the folder, says nothing, downloads nothing and ends well."""
    _, exe = _folder(tmp_path)
    code, said, calls = _setup_browser(monkeypatch, Exception(answer.format(exe=exe)), None)

    assert calls == [[*INSTALL, "--force"]]
    assert code == 0 and "Chromium 140.0" in said
    assert "downloaded again" in said and WORKS_ANYWHERE not in said


@pytest.mark.parametrize("was_there", [True, False], ids=["downloaded again", "downloaded for the first time"])
@pytest.mark.parametrize("answer", [GONE, DAMAGED, ENDS], ids=["its program is gone", "damaged", "ends at once"])
def test_a_browser_that_does_not_start_after_its_download_is_named_with_its_folder_and_its_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, was_there: bool
) -> None:
    folder, exe = _folder(tmp_path)
    broken = Exception(answer.format(exe=exe))
    code, said, calls = _setup_browser(monkeypatch, broken if was_there else Exception(GONE.format(exe="/not/there")), broken)

    assert code == 1 and len(calls) == 1  # about 150 MB, never twice for one command
    told = said.replace(" ", "")  # the terminal folds a long path
    assert str(folder).replace(" ", "") in told and answer.splitlines()[0].format(exe=exe).replace(" ", "") in told
    assert WORKS_ANYWHERE not in said


def test_a_browser_that_is_not_found_after_its_download_is_said_without_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    unknown = Exception(GONE.format(exe="/somewhere/else/chrome"))
    code, said, calls = _setup_browser(monkeypatch, unknown, unknown)
    assert code == 1 and calls == [INSTALL] and "does not find it" in said and WORKS_ANYWHERE not in said


def test_missing_system_libraries_are_no_reason_for_a_download(monkeypatch: pytest.MonkeyPatch) -> None:
    libraries = Exception("Host system is missing dependencies to run browsers")
    code, said, calls = _setup_browser(monkeypatch, libraries, libraries)
    assert code == 1 and calls == [INSTALL] and "install-deps chromium" in said  # not forced: it downloads what is not there


def test_a_start_that_ran_out_of_time_is_no_reason_for_a_download(monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.browser.launch import BrowserStartError

    slow = BrowserStartError("the browser did not start within 90 s; or `contexer setup --browser` may be needed")
    code, said, calls = _setup_browser(monkeypatch, slow, slow)
    assert code == 1 and calls == [INSTALL] and "within 90 s" in said and WORKS_ANYWHERE not in said


def test_a_start_that_playwright_gave_up_on_is_said_in_its_words(monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.browser.launch import BrowserStartError
    from contexer.observer.browser import chromium_status

    def start(headless: bool = True):
        raise BrowserStartError("BrowserType.launch: Target closed") from Exception("BrowserType.launch: Target closed")

    monkeypatch.setattr("contexer.observer.browser.chromium", start)
    ok, said = asyncio.run(chromium_status())
    assert not ok and "Target closed" in said and "within" not in said  # only a start that ran out of time was too slow


def test_a_download_again_that_fails_says_what_to_look_at(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, said, calls = _setup_browser(monkeypatch, Exception(GONE.format(exe=_folder(tmp_path)[1])), exit_code=1)
    assert code == 1 and len(calls) == 1 and "did not install" in said and "network" in said


@pytest.mark.parametrize(
    ("answer", "says", "fix"),
    [
        (GONE, "does not start", "contexer setup --browser (downloads it again)"),
        (DAMAGED, "spawn UNKNOWN", "contexer setup --browser (downloads it again)"),
        ("Host system is missing dependencies to run browsers", "install-deps chromium", ""),
    ],
    ids=["its program is gone", "damaged", "system libraries"],
)
def test_doctor_says_what_is_wrong_with_the_browser_and_what_helps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, says: str, fix: str
) -> None:
    from contexer.cli import doctor_cli

    def start(headless: bool = True):
        raise Exception(answer.format(exe=_folder(tmp_path)[1]))

    monkeypatch.setattr("contexer.observer.browser.chromium", start)
    browser = next(f for f in doctor_cli.environment_findings() if f.area == "Browser")
    assert browser.status == "fail" and says in browser.detail and browser.fix == fix
    assert "is not installed" not in browser.detail
