"""Shared test doubles."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator, Sequence
from typing import Any, TypeVar

import pytest

from contexer.llm.base import LLMProvider, LLMResponse


class FakeLLM(LLMProvider):
    """Scripted provider: returns (or raises) queued replies in order and records every prompt."""

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []
        self.kwargs: list[dict[str, Any]] = []

    @property
    def name(self) -> str:
        return "fake"

    @property
    def model(self) -> str:
        return "fake-model"

    async def generate(
        self,
        prompt: str | list[Any],
        system_instruction: str | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        self.prompts.append(str(prompt))
        self.kwargs.append(dict(kwargs))
        if not self.replies:
            raise AssertionError("FakeLLM received an unexpected call")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return LLMResponse(text=reply)

    def validate_configuration(self) -> tuple[bool, str | None]:
        return True, None


@pytest.fixture
def fake_llm() -> Callable[..., FakeLLM]:
    return FakeLLM


NO_BROWSER_REASON = "needs a browser (--no-browser)"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--no-browser",
        action="store_true",
        default=False,
        help="Skip a test at the moment it starts a browser. For machines with no Chromium installed.",
    )
    parser.addoption("--part", default=None, metavar="K/N", help="Run only every N-th test, from the K-th on. CI runs the parts side by side.")


_Test = TypeVar("_Test")


def part_of(tests: Sequence[_Test], part: str) -> tuple[list[_Test], list[_Test]]:
    """The tests of ``part`` (``1/2``) and the others. The parts 1/N to N/N together are every test, each once.

    One after the other and not file by file: the slow tests of one file would all be in one part.
    """
    found = re.fullmatch(r"([0-9]+)/([0-9]+)", part)
    number, total = (int(found[1]), int(found[2])) if found else (0, 0)
    if not 1 <= number <= total:
        raise pytest.UsageError(f"--part takes K/N with K from 1 to N, such as 1/2, and not {part!r}")
    return list(tests[number - 1 :: total]), [test for at, test in enumerate(tests) if at % total != number - 1]


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    part = config.getoption("--part")
    if part is None:
        return
    items[:], others = part_of(items, part)
    config.hook.pytest_deselected(items=others)


_wanted_a_browser = pytest.StashKey[bool]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Any:
    item.session.stash[_wanted_a_browser] = False
    return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Any:
    """A browser started in a background task skips that task, and the test then fails waiting for it.

    Such a test asked for a browser under ``--no-browser``, so it is skipped like the others.
    """
    try:
        return (yield)
    except Exception:
        if item.session.stash.get(_wanted_a_browser, False):
            pytest.skip(NO_BROWSER_REASON)
        raise


@pytest.fixture(autouse=True, scope="session")
def _no_browser(request: pytest.FixtureRequest) -> Iterator[None]:
    """With ``--no-browser``, a test that starts a browser is skipped there; every other test runs whole.

    Which tests need a browser is decided by what they do, not by a list that can fall behind. A
    skip is not an ``Exception``, so code under test that reports a browser that cannot start does
    not take it for one. For the whole session, so that a fixture that starts one browser for all
    tests of a file finds it too: it is set up before the fixtures of its tests.
    """
    if not request.config.getoption("--no-browser"):
        yield
        return
    from playwright.async_api import BrowserType as AsyncBrowserType
    from playwright.sync_api import BrowserType as SyncBrowserType

    def no_launch(*_args: Any, **_kwargs: Any) -> Any:
        request.session.stash[_wanted_a_browser] = True
        pytest.skip(NO_BROWSER_REASON)

    with pytest.MonkeyPatch.context() as patch:
        for browser_type in (AsyncBrowserType, SyncBrowserType):
            patch.setattr(browser_type, "launch", no_launch)
            patch.setattr(browser_type, "launch_persistent_context", no_launch)
        yield


@pytest.fixture
def _environment_put_back() -> Iterator[None]:
    """The environment as it was, put back last: after ``monkeypatch`` has undone what a test changed with it.

    A test that read a ``.env`` and then deleted what came from it had that value put back by ``monkeypatch``, and the
    next test on the worker found a key it took for the person's own.
    """
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture
def monkeypatch(_environment_put_back: None, monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    return monkeypatch


@pytest.fixture(autouse=True)
def _isolated_user_settings(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch):
    """No test reads or writes a real ~/.contexer, and none leaks environment changes into the next."""
    monkeypatch.setenv("CONTEXER_HOME", str(tmp_path_factory.mktemp("contexer-home")))
    # A developer's own .env may hold an OpenRouter key; asking OpenRouter about it is not hermetic.
    monkeypatch.setattr("contexer.llm.discovery.openrouter_free_quota", lambda *_a, **_k: None)
    # A run whose goal came from an issue reads that issue's comments, with the developer's own GitHub token.
    monkeypatch.setattr("contexer.github.issues.read_discussion", lambda *_a, **_k: None)
    # The same for asking a provider's model list what a model can do (`contexer doctor`, and before agents
    # start). A test that passes its own transport is still answered by it.
    from contexer.llm import capabilities

    asked = capabilities._catalogue_row
    monkeypatch.setattr(capabilities, "_catalogue_row", lambda *a, **k: asked(*a, **k) if (len(a) > 4 and a[4]) or k.get("transport") else None)
    # And for `contexer doctor` asking whether the provider answers: not asked, unless the test brings a transport.
    from contexer.cli import doctor_cli

    ask = doctor_cli.ask_provider
    monkeypatch.setattr(doctor_cli, "ask_provider", lambda choice, transport=None: ask(choice, transport) if transport else None)
    # What a project's .env gave goes with the environment it was read beside, and so does which files were read.
    from contexer.config import project

    saved_for_the_app = dict(project._APP_VALUES)
    monkeypatch.setattr(project, "_BY_FILE", {})
    monkeypatch.setattr(project, "_BESIDE_ENV", {})
    monkeypatch.setattr(project, "_env_is_given", False)
    monkeypatch.setattr(project, "_GIVEN", {})
    monkeypatch.setattr(project, "_env_loaded", set())
    yield
    project._APP_VALUES.clear()
    project._APP_VALUES.update(saved_for_the_app)


@pytest.fixture(autouse=True)
def _not_in_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test runs as on a person's machine, CI included. A test about GitHub Actions sets these itself.

    Actions sets ``GITHUB_ACTIONS`` for the step that runs the suite. Without this, an issue build refuses
    there (its token can push) and a push is sealed to https, while the same test passes on a laptop.
    ``GITHUB_BASE_REF`` is set in a pull request's job, where `verify` and `replay` compare with the base branch.
    """
    # `CI` too: the merge gate decides a flaky check by it ([gate] flaky), and every CI sets it.
    for name in ("GITHUB_ACTIONS", "GITHUB_STEP_SUMMARY", "GITHUB_BASE_REF", "CI"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _coding_agents_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every coding agent counts as installed, so no test depends on what this machine has on its PATH.

    The adapters are faked where a test starts them; whether a run starts at all with a missing agent is
    tests/test_agent_installed.py, which asks the PATH again.
    """
    from contexer.agents import installed

    monkeypatch.setattr(installed, "on_path", lambda _command: True)


@pytest.fixture(autouse=True)
def _forget_allowed_secret_names():
    """What one test let checks read from the environment must not carry over to the next."""
    from contexer.verification import checks

    before = set(checks._allowed_secret_names)
    yield
    checks._allowed_secret_names.clear()
    checks._allowed_secret_names.update(before)
