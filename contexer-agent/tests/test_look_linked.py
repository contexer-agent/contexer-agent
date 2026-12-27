"""The pages no check opens, inside a run: which are opened, when, and that they cost the run neither a check nor a sign-in.

A run does it only when ``[look] linked_pages`` says so, and then twice: before the first turn, and once after an attempt whose
checks passed. Everything a page links to is the page's own choice, so a page that is slow, that limits requests, that ends the
session or that empties a cart is tried here too.
"""

from __future__ import annotations

import asyncio
import io
import subprocess
from collections.abc import Iterable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console

import contexer.graph.look as graph_look
import contexer.graph.nodes as graph_nodes
from contexer.agents import ScriptedAgent
from contexer.cli import look_cli
from contexer.contract import ContractStore
from contexer.contract.restyle import Item, Restyle
from contexer.controller import RunSettings
from contexer.look.models import Finding, Look, Looks, PageFacts
from contexer.look.pages import SENDS
from contexer.look.paths import page_of
from contexer.verification.runner import LimitMemory
from tests.loop_helpers import GOOD_JS, RecordingAgent, copy_todo
from tests.test_graph_look import PAGE, STYLE, _baseline_look, _graph, _made, _members, _shows, _start

pytestmark = pytest.mark.anyio

FACTS = [PageFacts(width=375, height=812, elements=3)]
JS_ONLY = {"app.js": GOOD_JS + "// reviewed\n"}


def _attempt_look(outcome: Any, n: int = 1) -> Looks:
    return Looks.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "look.json").read_text(encoding="utf-8"))


class _Site:
    """Stands in for ``measure_pages``: the links of each page, and how a page answers that is not plain."""

    def __init__(self, links: dict[str, list[str]], hangs: str = "", problems: dict[str, str] | None = None) -> None:
        self.links, self.hangs, self.problems = links, hangs, problems or {}
        self.rounds: list[list[str]] = []
        self.states: list[Any] = []

    async def __call__(self, _url: str, paths: Iterable[str], meter: Any, **options: Any) -> None:
        self.rounds.append([])
        self.states.append(options.get("storage_state"))
        for path in paths:
            self.rounds[-1].append(path)
            if path == self.hangs:
                await asyncio.sleep(3600)
            problem = self.problems.get(path, "")
            look = Look(path=page_of(path), pages=[] if problem else FACTS, problem=problem, links=self.links.get(path, []))
            meter.looks.append(look)


def _ctx(tmp_path: Path, *, linked: int = 4, pause: float = 0.0, **more: Any) -> Any:
    """A run whose attempt 1 has passed, of an app that is up."""
    settings = SimpleNamespace(widths=[375], allow=[], linked_pages=linked)
    said: list[str] = []
    given: dict[str, Any] = {
        "project": tmp_path,
        "settings": RunSettings(look="report"),
        "config": lambda: SimpleNamespace(look=settings, checks=SimpleNamespace(pause=pause)),
        "contract": None,
        "others": [],
        "looks": {},
        "look_findings": {},
        "run": SimpleNamespace(path=tmp_path, run_id="20270101-000000-abcd"),
        "attempt_dir": lambda n: SimpleNamespace(path=tmp_path / f"attempt-{n}"),
        "runner": SimpleNamespace(on_judged=None, limits=LimitMemory(), headless=True, navigation_timeout=5.0),
        "said": said,
        "event": lambda _kind, message, **_more: said.append(message),
        "secrets": list,
        "app": SimpleNamespace(url="http://localhost:1/", kind="static", files_changed=True, restartable=False),
        "app_error": "",
        "url": None,
        "signed_in_state": None,
    }
    return SimpleNamespace(**{**given, **more})


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """How a run opens its pages: with no sign-in, no routes and a reset that works, until a test says otherwise."""
    made = SimpleNamespace(auth=None, routes=[], routes_error=None, verifier=SimpleNamespace(runner=SimpleNamespace(secrets=[], pause=0.0)))
    made.reset, made.resets, made.reset_says = "npm run reset", 0, None

    async def reset() -> str | None:
        made.resets += 1
        return made.reset_says

    made.sign_ins = 0

    async def signed_in_state(_app: Any) -> dict[str, Any]:
        made.sign_ins += 1
        return {"cookies": [{"name": "sid", "value": "new"}]}

    made.reset_before_each = lambda _app: reset
    made.signed_in_state = signed_in_state
    monkeypatch.setattr(graph_look, "_session", lambda _ctx, _folder: made)
    return made


def _site(monkeypatch: pytest.MonkeyPatch, links: dict[str, list[str]], **answers: Any) -> _Site:
    site = _Site(links, **answers)
    monkeypatch.setattr(graph_look, "measure_pages", site)
    return site


# -- before the first turn ------------------------------------------------------------------------------------


async def _before(ctx: Any) -> Looks:
    """What is kept of the project as it was found, by a run whose goal has no check of its own."""
    watch = graph_look._Watch.of(ctx, ctx.run.path / "baseline")
    why = await graph_look._measure_before(ctx, watch, watch.folder, lambda *_: None, reset=True)
    return watch.result(why)


async def test_the_pages_the_start_page_links_to_are_measured_before_the_first_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace
) -> None:
    site = _site(monkeypatch, {"/": ["/a", "/b", "/c"], "/a": ["/d"]})
    looks = await _before(_ctx(tmp_path, linked=2))
    assert site.rounds == [["/", "/a", "/b"]] and session.resets == 1
    assert looks.opened == {"/": "/", "/a": "/a", "/b": "/b"} and looks.not_opened == 2 and not looks.why


async def test_no_link_is_followed_when_it_is_turned_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace) -> None:
    site = _site(monkeypatch, {"/": ["/a"]})
    assert (await _before(_ctx(tmp_path, linked=0))).measured and site.rounds == [["/"]]


def _limited() -> SimpleNamespace:
    return SimpleNamespace(on_judged=None, limits=LimitMemory(pace=2.0), headless=True, navigation_timeout=5.0)


@pytest.mark.parametrize(
    ("more", "why"),
    [
        ({"pause": 1.0}, "limits how many requests"),
        ({"runner": _limited()}, "limits how many requests"),
        ({"url": "https://staging.example.com/app"}, "does not run on this machine"),
    ],
)
async def test_an_app_that_is_not_ours_to_look_around_in_is_asked_for_nothing_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace, more: dict[str, Any], why: str
) -> None:
    site = _site(monkeypatch, {"/": ["/a"]})
    looks = await _before(_ctx(tmp_path, **more))
    assert site.rounds == [["/"]] and looks.not_opened == 1 and why in looks.why_not_opened and not looks.why


@pytest.mark.parametrize("url", ["http://localhost:3000", "http://127.0.0.1:3000/x", "http://[::1]:3000"])
async def test_an_app_somebody_started_here_is_looked_around_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace, url: str
) -> None:
    site = _site(monkeypatch, {"/": ["/a"]})
    await _before(_ctx(tmp_path, url=url))
    assert site.rounds == [["/", "/a"]]


async def test_a_linked_page_that_hangs_costs_the_run_its_own_time_and_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace
) -> None:
    monkeypatch.setattr(graph_look, "LINKED_SECONDS", 0.3)
    _site(monkeypatch, {"/": ["/a", "/hangs", "/b"]}, hangs="/hangs")
    looks = await asyncio.wait_for(_before(_ctx(tmp_path)), 10)
    assert looks.opened == {"/": "/", "/a": "/a"} and not looks.why  # what the run needs is all there
    assert looks.not_opened == 2 and "longer than 0.3 s" in looks.why_not_opened


async def test_a_page_the_run_needs_that_hangs_is_still_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace) -> None:
    monkeypatch.setattr(graph_look, "BEFORE_SECONDS", 0.3)
    _site(monkeypatch, {}, hangs="/")
    looks = await asyncio.wait_for(_before(_ctx(tmp_path)), 10)
    assert "longer than 0.3 s" in looks.why


async def test_a_linked_page_that_answers_with_an_error_is_no_gap_in_the_look_before(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _site(monkeypatch, {"/": ["/a"]}, problems={"/a": "the app answered with an error (500)"})
    outcome = await _graph(project, RecordingAgent([JS_ONLY])).run(_made(project, {"open": _shows("/", "Clear completed")}))
    assert outcome.look is not None and outcome.look.why_before == ""


# -- the server that was started to look ------------------------------------------------------------------------


@pytest.mark.parametrize("stops", [True, False])
async def test_an_app_that_was_started_to_be_looked_at_is_stopped_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace, stops: bool
) -> None:
    """A dev server left up holds its port and its files while the coding agent works, and is started again after that anyway."""
    _site(monkeypatch, {})
    ended: list[int] = []

    def stop() -> None:
        ended.append(1)
        if not stops:
            raise subprocess.TimeoutExpired("npm run dev", 5)

    ctx = _ctx(tmp_path, app=None, app_error="")
    app = SimpleNamespace(url="http://localhost:1/", kind="dev", stop=stop)
    watch = graph_look._Watch.of(ctx, tmp_path / "baseline")
    assert await graph_look._measure_before(ctx, watch, watch.folder, lambda ctx, _: setattr(ctx, "app", app), reset=False) == ""
    assert ended == [1] and bool(ctx.said) is not stops


async def test_an_app_the_run_had_started_already_is_left_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace) -> None:
    _site(monkeypatch, {})
    await _before(_ctx(tmp_path))  # its app has no `stop`: calling it would be an error that is said


# -- after an attempt that passed -------------------------------------------------------------------------------

async def test_which_pages_a_link_led_to_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace) -> None:
    _site(monkeypatch, {"/": ["/a", "/b", "/c"]}, problems={"/b": SENDS})
    looks = await _before(_ctx(tmp_path, linked=2))
    assert looks.linked == ["/a", "/b"] and looks.opened == {"/": "/", "/a": "/a"}
    assert looks.not_opened == 2 and "1 of them sends something" in looks.why_not_opened


async def test_what_a_linked_page_sends_is_held_back_and_of_no_other(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace) -> None:
    told: list[tuple[str, bool]] = []

    async def measure(_url: str, paths: Iterable[str], meter: Any, *, sends_nothing: Any, **_options: Any) -> None:
        for path in paths:
            told.append((path, sends_nothing()))
            meter.looks.append(_look(path, links=["/a"]))

    monkeypatch.setattr(graph_look, "measure_pages", measure)
    await _before(_ctx(tmp_path))
    assert told == [("/", False), ("/a", True)]


STATE: Any = {"n": 1, "snapshots": {"0": "a", "1": "b"}, "look_before": {"ran": True, "why": "", "new_app": False}}


def _look(path: str, after: str = "", links: Iterable[str] = (), **more: Any) -> Look:
    return Look(path=path, after=after, links=list(links), **{"pages": FACTS, **more})


def _ran(tmp_path: Path, *, links: Iterable[str] = ("/a", "/b"), **more: Any) -> Any:
    """Before: ``/`` with links to /a and /b, which were opened, and to /old, which was not. After: the goal's check ended on ``/``."""
    before = Looks(
        looks=[_look("/", links=["/a", "/b", "/old"]), _look("/a"), _look("/b")], opened={"/": "/", "/a": "/a", "/b": "/b"}, not_opened=1
    )
    return _ctx(tmp_path, looks={0: before, 1: Looks(looks=[_look("/", "goal/opens", links)])}, **more)


async def test_after_a_pass_the_pages_no_check_ended_on_are_measured_and_then_the_new_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace
) -> None:
    site = _site(monkeypatch, {"/new": ["/newer", "/b"]})
    ctx = _ran(tmp_path, links=["/a", "/b", "/old", "/new"])
    ctx.look_findings[1] = []
    await graph_look.look_at_the_rest(ctx, STATE)

    assert site.rounds == [["/a", "/b", "/new", "/newer"]] and session.resets == 1
    after = ctx.looks[1]
    assert [look.path for look in after.looks] == ["/", "/a", "/b", "/new", "/newer"] and after.why_not_opened == ""
    assert list(after.opened) == ["/a", "/b", "/new", "/newer"]
    assert 1 not in ctx.look_findings  # what was found before these were measured is not all there is
    kept = Looks.model_validate_json((tmp_path / "attempt-1" / "look.json").read_text(encoding="utf-8"))
    assert kept.opened == after.opened
    await graph_look.look_at_the_rest(ctx, STATE)  # a run that was stopped at the review and resumed
    assert len(site.rounds) == 1


@pytest.mark.parametrize(
    ("more", "state"),
    [
        ({"settings": RunSettings(look="off")}, {}),
        ({}, {"look_before": {"ran": False, "why": "the app did not start", "new_app": False}}),
        ({}, {"look_before": None}),
        ({"links": []}, {"n": 2}),  # an attempt with no look
    ],
)
async def test_nothing_is_opened_where_nothing_could_be_said_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace, more: dict[str, Any], state: dict[str, Any]
) -> None:
    site = _site(monkeypatch, {})
    ctx = _ran(tmp_path, **more)
    await graph_look.look_at_the_rest(ctx, {**STATE, **state})
    assert site.rounds == [] and session.resets == 0 and ctx.looks[1].why_not_opened == ""


async def test_with_no_link_to_follow_the_pages_that_were_opened_before_the_change_are_opened_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace
) -> None:
    """The start page is one of them, and a change to a shared style breaks it whatever page the check ends on."""
    site = _site(monkeypatch, {"/a": ["/new"]})
    ctx = _ran(tmp_path, links=["/a", "/b", "/old", "/new"], linked=0)
    await graph_look.look_at_the_rest(ctx, STATE)
    assert site.rounds == [["/a", "/b"]] and session.resets == 1
    assert ctx.looks[1].opened == {"/a": "/a", "/b": "/b"} and ctx.looks[1].linked == []

    ctx = _ran(tmp_path, linked=0)
    ctx.looks[0].opened = {"/": "/"}  # and the check ended on that one
    await graph_look.look_at_the_rest(ctx, STATE)
    assert len(site.rounds) == 1 and session.resets == 1 and ctx.looks[1].why_not_opened == ""


@pytest.mark.parametrize("linked", [0, 4])
@pytest.mark.parametrize(
    ("more", "why"),
    [
        ({"pause": 2.0}, "limits how many requests"),
        ({"runner": _limited()}, "limits how many requests"),  # a check of this run met the limit: the next replay needs what is left
        ({"app": None}, "not running"),  # a resumed run: it is not started for this
        ({"app": SimpleNamespace(url="", kind="dev", files_changed=True, restartable=True)}, "not running"),
        ({"url": "https://staging.example.com"}, "not run on this machine"),
    ],
)
async def test_why_the_pages_were_left_out_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace, more: dict[str, Any], why: str, linked: int
) -> None:
    site = _site(monkeypatch, {})
    ctx = _ran(tmp_path, linked=linked, **more)
    await graph_look.look_at_the_rest(ctx, STATE)
    assert site.rounds == [] and session.resets == 0 and why in ctx.looks[1].why_not_opened
    ctx.contract = SimpleNamespace(id="goal", goal="")
    summary = graph_look.look_summary(ctx, STATE, 1)
    assert summary is not None and why in summary.why_not_opened and bool(summary.not_opened) == bool(linked)


async def test_nobody_signs_in_for_it_and_a_page_that_ends_the_session_is_the_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace
) -> None:
    session.auth = SimpleNamespace(url="/login")
    site = _site(monkeypatch, {})
    ctx = _ran(tmp_path)
    await graph_look.look_at_the_rest(ctx, STATE)
    assert site.rounds == [] and "signed in" in ctx.looks[1].why_not_opened

    class SignsOut(_Site):
        async def __call__(self, url: str, paths: Iterable[str], meter: Any, **options: Any) -> None:
            self.states.append(options["storage_state"])
            for path in paths:
                self.rounds.append([path])
                meter.looks.append(_look("/login" if path == "/bye" else path))

    ends = SignsOut({})
    monkeypatch.setattr(graph_look, "measure_pages", ends)
    ctx = _ran(tmp_path, links=["/bye", "/more"], signed_in_state={"cookies": []})
    await graph_look.look_at_the_rest(ctx, STATE)
    assert ends.rounds == [["/a"], ["/b"], ["/bye"]] and ends.states == [{"cookies": []}] and "session may have ended" in ctx.looks[1].why_not_opened
    # What it showed is no page of the app. The next replay signs in by itself, and a sign-in more could be the one too many.
    assert [look.path for look in ctx.looks[1].looks] == ["/", "/a", "/b"] and "/bye" not in ctx.looks[1].opened
    assert session.sign_ins == 0 and ctx.signed_in_state is None


async def test_a_run_that_replaces_the_look_signs_in_again_after_a_page_that_ended_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace
) -> None:
    """It opens pages again right after this one, and no replay comes in between that would sign in."""
    session.auth = SimpleNamespace(url="/login")

    async def ends(_url: str, paths: Iterable[str], meter: Any, **_options: Any) -> None:
        for path in paths:
            meter.looks.append(_look(path, lost_cookies=["sid"] if path == "/b" else []))

    monkeypatch.setattr(graph_look, "measure_pages", ends)
    ctx = _ran(tmp_path, signed_in_state={"cookies": []}, contract=SimpleNamespace(restyle=Restyle(pages=["/"], remove=[Item(rule="glow")]), criteria=[]))
    await graph_look.look_at_the_rest(ctx, STATE)
    assert session.sign_ins == 1 and ctx.signed_in_state == {"cookies": [{"name": "sid", "value": "new"}]}


async def test_a_session_that_ended_before_the_first_turn_is_not_used_again_and_costs_no_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace
) -> None:
    """The replay signs in by itself, and an app may allow few sign-ins."""
    session.auth = SimpleNamespace(url="/login")

    async def ends(_url: str, paths: Iterable[str], meter: Any, **_options: Any) -> None:
        for path in paths:
            meter.looks.append(_look(path, links=["/bye", "/more"], lost_cookies=["sid"] if path == "/bye" else []))

    monkeypatch.setattr(graph_look, "measure_pages", ends)
    ctx = _ctx(tmp_path, signed_in_state={"cookies": []})
    looks = await _before(ctx)
    assert looks.opened == {"/": "/"} and [look.path for look in looks.looks] == ["/"] and "ended the session" in looks.why_not_opened and not looks.why
    assert ctx.signed_in_state is None and session.sign_ins == 0


@pytest.mark.parametrize(
    ("answer", "why"),
    [({"lost_cookies": ["sid"]}, ""), ({"problem": "the app answered with an error (429)"}, "the app limits how many requests it answers, so no more pages were opened")],
)
async def test_only_an_app_that_limits_its_requests_is_said_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace, answer: dict[str, Any], why: str
) -> None:
    """A page the run needs can end the session too. Then nothing is missing of what the run needs."""

    async def answers(_url: str, paths: Iterable[str], meter: Any, **_options: Any) -> None:
        for path in paths:
            meter.looks.append(_look(path, links=["/more"], **(answer if path == "/bye" else {})))

    monkeypatch.setattr(graph_look, "measure_pages", answers)
    monkeypatch.setattr(graph_look, "_pages_to_open", lambda _ctx, *, signs_in: (["/", "/bye"], []))
    looks = await _before(_ctx(tmp_path))
    assert looks.why == why and [look.path for look in looks.looks] == ["/", "/bye"] and looks.why_not_opened


async def test_a_reset_that_fails_leaves_them_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace) -> None:
    site = _site(monkeypatch, {})
    session.reset_says = "exit 1"
    ctx = _ran(tmp_path)
    await graph_look.look_at_the_rest(ctx, STATE)
    assert site.rounds == [] and "reset" in ctx.looks[1].why_not_opened


@pytest.mark.parametrize("wrong", ["hangs", "fails"])
async def test_a_page_that_hangs_or_a_browser_that_dies_costs_what_was_measured_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace, wrong: str
) -> None:
    monkeypatch.setattr(graph_look, "AFTER_SECONDS", 0.3)
    site = _site(monkeypatch, {}, hangs="/b")
    if wrong == "fails":

        async def dies(url: str, paths: Iterable[str], meter: Any, **options: Any) -> None:
            meter.looks.append(_look(next(iter(paths))))
            raise RuntimeError("the browser went away")

        monkeypatch.setattr(graph_look, "measure_pages", dies)
    ctx = _ran(tmp_path)
    await asyncio.wait_for(graph_look.look_at_the_rest(ctx, STATE), 10)
    after = ctx.looks[1]
    assert [look.path for look in after.looks] == ["/", "/a"] and after.measured
    assert ("longer than 0.3 s" if wrong == "hangs" else "the browser went away") in after.why_not_opened
    assert site.rounds == ([["/a", "/b"]] if wrong == "hangs" else [])


async def test_in_a_new_app_every_link_is_new(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: SimpleNamespace) -> None:
    """What its server answered before the change was its own list of the files, not a page anybody compares with."""
    site = _site(monkeypatch, {})
    ctx = _ran(tmp_path)
    await graph_look.look_at_the_rest(ctx, {**STATE, "look_before": {"ran": True, "why": "", "new_app": True}})
    assert site.rounds == [["/a", "/b"]]


# -- a page that does not open any more -------------------------------------------------------------------------


def _with_after(tmp_path: Path, path: str, look: Look, **before: Any) -> Any:
    looks = {
        0: Looks(looks=[_look("/"), _look(page_of(path), **before)], opened={"/": "/", path: page_of(path)}),
        1: Looks(looks=[_look("/", "goal/opens"), look], opened={path: look.path}),
    }
    return _ctx(tmp_path, looks=looks, look_findings={1: []})


def _error(path: str, status: int) -> Look:
    return Look(path=path, problem=f"the app answered with an error ({status})")


def test_a_page_no_check_opens_that_answers_with_an_error_now_is_said(tmp_path: Path) -> None:
    ctx = _with_after(tmp_path, "/settings", _error("/settings", 500))
    [note] = graph_look.look_notes(ctx, STATE)
    assert "error (500)" in note.explanation and "/settings" not in note.explanation and note.seen == "/settings"
    assert note.for_person and note.severity == "medium" and note.source == "browser"
    assert ctx.said == ["How it looks: 1 page that opened before the change and does not after it."]
    summary = graph_look.look_summary(ctx, STATE, 1)
    assert summary is not None and [found.family for found in summary.found] == ["broken"] and summary.partly == ""


def test_a_page_that_is_gone_is_said_and_an_item_that_is_gone_is_not(tmp_path: Path) -> None:
    [found] = graph_look._broke(_with_after(tmp_path, "/about", _look("/about", missing=True)), 1)
    assert "has no page any more" in found.said
    for path in ("/notes/12", "/notes/a1b2c3d4e5f6", "/page-2"):  # a check may have deleted it
        assert graph_look._broke(_with_after(tmp_path, path, _look(page_of(path), missing=True)), 1) == []


def test_a_page_that_is_gone_after_the_checks_changed_the_data_may_be_what_they_deleted(tmp_path: Path) -> None:
    assert graph_look._broke(_with_after(tmp_path, "/posts/hello", _look("/posts/hello", missing=True, after_checks=True)), 1) == []
    [found] = graph_look._broke(_with_after(tmp_path, "/settings", _error("/settings", 500).model_copy(update={"after_checks": True})), 1)
    assert "error (500)" in found.said and "may be why" in found.said
    [found] = graph_look._broke(_with_after(tmp_path, "/", _look("/", missing=True, after_checks=True)), 1)  # no check deletes that one
    assert "no page any more" in found.said and "may be why" in found.said


@pytest.mark.parametrize("status", [401, 403, 429])
def test_an_app_that_did_not_want_to_answer_broke_nothing(tmp_path: Path, status: int) -> None:
    assert graph_look._broke(_with_after(tmp_path, "/about", _error("/about", status)), 1) == []


def test_a_page_that_was_broken_before_is_not_the_changes(tmp_path: Path) -> None:
    then = {"pages": [], "problem": "the app answered with an error (500)"}
    assert graph_look._broke(_with_after(tmp_path, "/about", _error("/about", 500), **then), 1) == []


# -- what is shown of them ------------------------------------------------------------------------------------


def _shot(path: str, after: str = "", **more: Any) -> Look:
    return _look(path, after, shots={375: f"{after or 'open'}{path}.jpg"}, **more)


def _scroll(path: str) -> Finding:
    return Finding(rule="sideways-scroll", family="broken", path=path, widths=[375], said="the page is 34 px wider than the screen", elements=["html"])


def test_a_page_with_a_finding_is_shown_and_the_other_ones_are_counted(tmp_path: Path) -> None:
    before = Looks(looks=[_shot("/"), _shot("/a"), _shot("/b")], opened={"/": "/", "/a": "/a", "/b": "/b"}, not_opened=3)
    after = Looks(looks=[_shot("/", "goal/opens"), _shot("/a"), _shot("/b")], opened={"/a": "/a", "/b": "/b"}, not_opened=1)
    ctx = _ctx(tmp_path, looks={0: before, 1: after}, look_findings={1: [_scroll("/b")]}, contract=SimpleNamespace(id="goal", goal=""))
    summary = graph_look.look_summary(ctx, STATE, 1)
    assert summary is not None and (summary.pages, summary.rest, summary.not_opened) == (3, 2, 4)
    assert [(row.path, row.rest) for row in summary.rows] == [("/", False), ("/b", True)]
    assert summary.rows[1].before == {375: "open/b.jpg"} and summary.rows[1].after == {375: "open/b.jpg"}


def test_the_report_is_given_every_page_that_a_link_led_to_once(tmp_path: Path) -> None:
    before = Looks(looks=[_shot("/"), _shot("/a")], opened={"/": "/", "/a": "/a"}, linked=["/a", "/sends"])
    after = Looks(looks=[_shot("/", "goal/opens"), _shot("/a"), _shot("/new")], opened={"/a": "/a", "/new": "/new"}, linked=["/new"])
    ctx = _ctx(tmp_path, looks={0: before, 1: after}, look_findings={1: []}, contract=SimpleNamespace(id="goal", goal=""))
    summary = graph_look.look_summary(ctx, STATE, 1)
    assert summary is not None and summary.linked == ["/a", "/sends", "/new"]


def test_a_dark_page_is_no_second_page_and_its_picture_is_shown(tmp_path: Path) -> None:
    """The dark one has its texts over pictures too: they are the same texts."""
    pages = [PageFacts(width=375, height=812, unknown_contrast=2, frames_left_out=1), PageFacts(width=1280, height=800, unknown_contrast=3)]
    pages.append(PageFacts(width=1280, height=800, scheme="dark", unknown_contrast=3, frames_left_out=1))
    before, after = _shot("/", dark_shot="b/dark.jpg"), _shot("/", "goal/opens", dark_shot="a/dark.jpg")
    looks = {0: Looks(looks=[before]), 1: Looks(looks=[after.model_copy(update={"pages": pages})])}
    ctx = _ctx(tmp_path, looks=looks, look_findings={1: []}, contract=SimpleNamespace(id="goal", goal=""))
    summary = graph_look.look_summary(ctx, STATE, 1)
    assert summary is not None and (summary.pages, summary.unknown_contrast, summary.frames_left_out, summary.dark) == (1, 3, 1, True)
    [row] = summary.rows
    assert (row.dark_before, row.dark_after) == ("b/dark.jpg", "a/dark.jpg")


def test_two_checks_that_left_a_page_in_one_state_are_one_page(tmp_path: Path) -> None:
    """The meter measured it once: the second look has the numbers and the pictures of the first (``Look.same_as``)."""
    pages = [PageFacts(width=375, height=812, unknown_contrast=2, frames_left_out=1)]
    looks = [_shot("/", after, pages=pages, same_as=twin) for after, twin in (("goal/opens", ""), ("goal/stays", "goal/opens"))]
    ctx = _ctx(tmp_path, looks={0: Looks(looks=[_shot("/")]), 1: Looks(looks=looks)}, look_findings={1: []})
    ctx.contract = SimpleNamespace(id="goal", goal="")
    summary = graph_look.look_summary(ctx, STATE, 1)
    assert summary is not None and (summary.pages, summary.unknown_contrast, summary.frames_left_out, len(summary.rows)) == (1, 2, 1, 1)


def test_a_repair_is_not_better_for_the_pages_nobody_opened_after_it(tmp_path: Path) -> None:
    """The pages no check ends on are opened once a turn is about to be handed over, so later than this is asked."""
    ctx = _ctx(tmp_path, look_findings={1: [_scroll("/a")], 2: [_scroll("/")]})
    ctx.looks = {1: Looks(looks=[_look("/", "goal/opens"), _look("/a")]), 2: Looks(looks=[_look("/", "goal/opens")])}
    note = graph_look._note(ctx, STATE, _scroll("/a")).model_copy(update={"for_person": False})
    state = {**STATE, "n": 2, "review_passed": 1, "review": [note.model_dump()]}
    assert "(1 broken, 0 before it)" in graph_look.looks_worse(ctx, state)


# -- the whole run --------------------------------------------------------------------------------------------

ABOUT = '<!doctype html><html lang=en><title>About</title><link rel=stylesheet href=style.css><main><p class="note">Who made this</p></main>'


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The to-do app with a second page, which its start page links to and no check opens."""
    project = copy_todo(tmp_path)
    (project / "index.html").write_text(PAGE.replace("</footer>", '<a href="about.html">About</a> <a href="/logout">Log out</a></footer>'), encoding="utf-8")
    (project / "about.html").write_text(ABOUT, encoding="utf-8")
    _follow_links(project)
    return project


def _follow_links(project: Path) -> None:
    with (project / "contexer.toml").open("a", encoding="utf-8") as file:
        file.write("[look]\nlinked_pages = 4\n")


async def test_a_change_that_breaks_a_page_no_check_opens_is_reported_and_decides_nothing(project: Path) -> None:
    agent = RecordingAgent([{"style.css": STYLE + ".note { width: 1500px; }\n"}])
    said: list[tuple[str, str]] = []
    outcome = await _graph(project, agent, said).run(_made(project, {"open": _shows("/", "Clear completed")}))

    assert outcome.terminal == "succeeded" and outcome.exit_code == 0 and len(agent.prompts) == 1, outcome.reason
    assert set(_baseline_look(outcome).opened) == {"/", "/about.html"}
    assert _attempt_look(outcome).opened == {"/about.html": "/about.html"}
    assert outcome.look is not None and (outcome.look.pages, outcome.look.rest) == (2, 1)
    [scroll] = [found for found in outcome.look.found if found.rule == "sideways-scroll"]
    assert "/about.html" in scroll.seen
    [row] = [row for row in outcome.look.rows if row.rest]
    pictures = [*row.before.values(), *row.after.values()]
    assert pictures and all((Path(outcome.run_dir) / shot).is_file() for shot in pictures)
    assert not set(row.after.values()) & {shot for other in outcome.look.rows if other is not row for shot in other.after.values()}
    report = (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    section = report[report.index("How it looks") :].split("</section>")[0]
    assert "no check" in section and "Opened only because a page links to it: /about.html." in section


async def test_a_change_that_breaks_the_start_page_is_reported_when_the_check_ends_on_another(project: Path) -> None:
    (project / "contexer.toml").unlink()  # with nothing set
    agent = RecordingAgent([{"style.css": STYLE + "footer { width: 1500px; }\n"}])
    outcome = await _graph(project, agent).run(_made(project, {"open": _shows("/about.html", "Who made this")}))
    assert outcome.terminal == "succeeded" and _attempt_look(outcome).opened == {"/": "/"}, outcome.reason
    look = outcome.look
    assert look is not None and (look.pages, look.rest, look.linked, look.not_opened) == (2, 1, [], 0)
    assert ["/" in found.seen for found in look.found if found.rule == "sideways-scroll"] == [True]


async def test_a_run_follows_no_link_when_nothing_says_that_it_may(project: Path) -> None:
    (project / "contexer.toml").unlink()
    outcome = await _graph(project, RecordingAgent([JS_ONLY])).run(_made(project, {"open": _shows("/", "Clear completed")}))
    assert outcome.terminal == "succeeded" and set(_baseline_look(outcome).opened) == {"/"} and _attempt_look(outcome).opened == {}
    look = outcome.look
    assert look is not None and (look.rest, look.not_opened, look.why_not_opened, look.linked) == (0, 0, "", [])


# A shop that keeps its cart in a file, as a small app does. Three links lead on from its page: one empties the cart when it is
# opened, one leads to a page that empties it with a request of its own, and one leads to a page.
SHOP = '''
import http.server, pathlib, socketserver, sys
HERE = pathlib.Path(__file__).parent
CART = HERE / "cart.db"
HEAD = "<!doctype html><html lang=en><head><meta charset=utf-8><title>Shop</title><link rel=icon href=data:,></head><body><main>"
LINKS = "<a href=/cart/empty>Empty cart</a> <a href=/news>News</a> <a href=/help>Help</a>"
class App(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def send(self, status, body, **headers):
        data = body.encode()
        self.send_response(status)
        for name, value in {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(data)), **headers}.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(data)
    def asked(self):
        with open(HERE.parent / "asked.txt", "a") as kept:
            kept.write(self.command + self.path + "\\n")
    def do_POST(self):
        self.asked()
        CART.write_text("")
        self.send(200, "")
    def do_GET(self):
        self.asked()
        if self.path == "/cart/empty":
            CART.write_text("")
            return self.send(302, "", Location="/")
        if self.path == "/news":
            return self.send(200, HEAD + "<h1>News</h1><script>fetch('/seen', {method: 'POST'})</script>")
        if self.path == "/help":
            return self.send(200, HEAD + "<h1>Help</h1>")
        self.send(200, HEAD + "<h1>Your cart</h1><p>" + (CART.read_text() or "It is empty") + "</p>" + (HERE / "part.html").read_text() + LINKS)
class Quick(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
Quick(("127.0.0.1", int(sys.argv[1])), App).serve_forever()
'''


def _shop(root: Path, look: str = "") -> Path:
    project = root / "shop"
    project.mkdir()
    (project / "app.py").write_text(SHOP, encoding="utf-8")
    (project / "part.html").write_text("<p>old</p>", encoding="utf-8")
    (project / "cart.db").write_text("Milk", encoding="utf-8")
    (project / ".gitignore").write_text("*.db\n", encoding="utf-8")
    (project / "contexer.toml").write_text(f"[app]\n{_start('app.py')}\n{look}", encoding="utf-8")
    return project


@pytest.mark.parametrize("linked", [None, 4], ids=["with nothing set", "with links followed"])
async def test_a_run_leaves_the_cart_of_a_shop_as_it_was(linked: int | None, tmp_path: Path) -> None:
    """Never leave a project worse than it was found: one check needs what is in the cart, and so does whoever put it there."""
    project = _shop(tmp_path, "" if linked is None else f"[look]\nlinked_pages = {linked}\n")
    agent = ScriptedAgent([{"part.html": "<p>All new</p>"}] * 3)
    outcome = await _graph(project, agent).run(_made(project, {"new": _shows("/", "All new"), "kept": _shows("/", "Milk")}))

    asked = set((tmp_path / "asked.txt").read_text(encoding="utf-8").split())
    assert (project / "cart.db").read_text(encoding="utf-8") == "Milk"
    assert outcome.terminal == "succeeded" and len(outcome.attempts) == 1, outcome.reason
    assert asked == ({"GET/"} if linked is None else {"GET/", "GET/news", "GET/help"}) and outcome.look is not None
    if linked:
        assert outcome.look.linked == ["/news", "/help"] and "sends something" in outcome.look.why_not_opened
        assert {look.path for look in _baseline_look(outcome).looks} == {"/", "/help"}


async def test_looking_around_signs_nobody_in_and_nobody_out(tmp_path: Path) -> None:
    """The app lets the run's own two sign-ins through. Its page links to one more page, and to the end of the session."""
    project = _members(tmp_path, allowed=2)
    links = "<p>%s</p><a href=/more>More</a><a href=/logout>Bye</a>"
    app = (project / "app.py").read_text(encoding="utf-8")
    log = "        with open(HERE.parent / 'asked.txt', 'a') as kept:\n            kept.write(self.path + '\\n')\n"
    (project / "app.py").write_text(app.replace("    def do_GET(self):\n", f"    def do_GET(self):\n{log}"), encoding="utf-8")
    (project / "part.html").write_text(links % "old", encoding="utf-8")
    _follow_links(project)
    outcome = await _graph(project, ScriptedAgent([{"part.html": links % "All new"}])).run(_made(project, {"new": _shows("/", "All new")}))

    assert outcome.terminal == "succeeded", outcome.reason
    assert (tmp_path / "sign-ins.txt").read_text(encoding="utf-8") == "xx"
    asked = (tmp_path / "asked.txt").read_text(encoding="utf-8").split()
    assert asked.count("/more") == 2 and "/logout" not in asked
    after = _attempt_look(outcome)
    assert after.opened == {"/more": "/more"} and after.why_not_opened == ""  # behind the sign-in, with the replay's own


def _says_goodbye(tmp_path: Path, takes_the_cookie: bool) -> Path:
    """A members' app with a link that ends the session under a name nobody knows: on the server, and in the browser when it ``takes_the_cookie``.

    It leads to a page for everybody, as ``/`` is for who is signed out: nothing shows the sign-in page.
    """
    project = _members(tmp_path)
    app = (project / "app.py").read_text(encoding="utf-8")
    was, post = '        signed_in = "s=1" in (self.headers.get("Cookie") or "")\n', "    def do_POST(self):\n"
    cookie = "Set_Cookie='s=; Path=/; Max-Age=0', " if takes_the_cookie else ""
    ends = (
        "        with open(HERE.parent / 'asked.txt', 'a') as kept:\n            kept.write(self.path + '\\n')\n"
        f"        if self.path == '/the-door':\n            App.live = False\n            return self.send(302, '', {cookie}Location='/public')\n"
        "        signed_in = App.live and 's=1' in (self.headers.get('Cookie') or '')\n"
        "        if self.path == '/' and not signed_in:\n            return self.send(200, HEAD + '<h1>Hello, visitor</h1>')\n"
    )
    assert was in app and post in app
    (project / "app.py").write_text(app.replace(was, ends).replace(post, f"    live = False\n{post}        App.live = True\n"), encoding="utf-8")
    (project / "part.html").write_text(GOODBYE % "old", encoding="utf-8")
    _follow_links(project)
    return project


GOODBYE = "<p>%s</p><a href=/the-door>So long</a><a href=/more>More</a>"


@pytest.mark.parametrize("cookie", [True, False], ids=["the cookie goes", "only on the server"])
@pytest.mark.parametrize("brought", [False, True], ids=["it was there", "the change brings it"])
async def test_a_link_that_ends_the_session_under_another_name_costs_the_run_nothing(brought: bool, cookie: bool, tmp_path: Path) -> None:
    project = _says_goodbye(tmp_path, cookie)
    if brought:
        (project / "part.html").write_text("<p>old</p>", encoding="utf-8")
    contract = _made(project, {"new": _shows("/", "All new"), "in": _shows("/", "Welcome")})
    outcome = await _graph(project, ScriptedAgent([{"part.html": GOODBYE % "All new"}])).run(contract)

    assert outcome.terminal == "succeeded" and len(outcome.attempts) == 1, outcome.reason
    asked = (tmp_path / "asked.txt").read_text(encoding="utf-8").split()
    assert asked.count("/the-door") == 1 and "/more" not in asked  # one time was enough, and no page after it
    for looks in (_baseline_look(outcome), _attempt_look(outcome)):
        assert "/public" not in {look.path for look in looks.looks} and "/the-door" not in looks.opened
    it_ended = _attempt_look(outcome) if brought else _baseline_look(outcome)
    why = "ended the session" if cookie else "session may have ended"
    assert why in it_ended.why_not_opened and it_ended.not_opened == 1
    assert outcome.look is not None and outcome.look.not_opened == 1 and why in outcome.look.why_not_opened and outcome.look.linked == ["/the-door"]
    # The run's own and the replay's, and none to look at more pages: an app that allows few would have none left for a repair.
    assert (tmp_path / "sign-ins.txt").read_text(encoding="utf-8") == "xx"


async def test_the_checks_that_follow_a_look_from_the_terminal_are_signed_in(tmp_path: Path) -> None:
    """``contexer deslop`` replays the checks of what has to stay in the session its pages were measured in."""
    project = _says_goodbye(tmp_path, True)
    contract = _made(project, {"in": _shows("/", "Welcome")})
    passed: list[bool] = []

    async def then(session: Any, app: Any, _meter: Any, _pages: Any) -> None:
        result = await session.verify(app, [contract], require_approval=False)
        passed.append(result.decision.exit_code == 0 and session.signed_in_again == 0)  # and no check had to find out

    console = Console(file=io.StringIO())
    _run, looks, linked, _address = await look_cli._measure(project, None, ["/"], 5, False, (), 0.0, [375], console, then=then)
    assert passed == [True]
    assert [look.path for look in looks.looks] == ["/"] and not linked and "ended the session" in looks.why_not_opened


async def test_a_run_that_replaces_the_look_opens_only_the_pages_a_person_named(tmp_path: Path) -> None:
    """They are opened again after the change, signed in, and a link can end that."""
    project = _says_goodbye(tmp_path, True)
    sale = "<div style='background:linear-gradient(90deg,#6366f1,#a855f7);color:#111;height:200px'>Sale</div>"
    (project / "part.html").write_text(sale + GOODBYE % "old", encoding="utf-8")
    goes = Restyle(pages=["/"], style="own", remove=[Item(rule="purple-gradient", path="/", said="A gradient", seen="/")])
    contract = _made(project, {"in": _shows("/", "Welcome")}).model_copy(update={"restyle": goes}).approved_by("tester")
    ContractStore(project).save(contract)
    agent = ScriptedAgent([{"part.html": "<div>Sale</div>" + GOODBYE % "old"}])
    outcome = await _graph(project, agent).run(contract)
    assert len(outcome.attempts) == 1 and "/the-door" not in (tmp_path / "asked.txt").read_text(encoding="utf-8"), outcome.reason
    assert outcome.terminal == "succeeded", outcome.reason


async def test_a_run_that_fails_opens_no_page_more(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Any] = []
    real = graph_nodes.look_at_the_rest

    async def counted(ctx: Any, state: Any) -> None:
        asked.append(state["n"])
        await real(ctx, state)

    monkeypatch.setattr(graph_nodes, "look_at_the_rest", counted)
    outcome = await _graph(project, RecordingAgent([JS_ONLY, JS_ONLY]), rounds=1).run(_made(project, {"open": _shows("/", "Nobody writes this")}))
    assert outcome.terminal != "succeeded" and asked == []
