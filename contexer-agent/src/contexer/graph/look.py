"""How the pages look, inside a run: measured before the first turn and after each attempt, and what is said of it.

``look/`` measures a page and compares two measurements. This module says when that happens in a run and what comes
of it. Before the first turn: ``/``, the pages the goal's checks open, some they link to where a person wants that, and
the state each earlier check ends in, on the untouched project. After an attempt: the page each passing check ends on; and once every check
passed, the pages no check ended on. The difference is notes beside the review's (``crew/reviewer.py: ReviewNote``,
source ``browser``) and a section of the report.

Three rules hold here:

* It is no verdict. No finding passes, fails or drafts anything, and none changes an exit code. With ``[look] mode =
  "repair"`` one may start the one repair turn a review has, which is undone when a check breaks.
* It costs no run. Whatever goes wrong while a page is measured ends in one sentence (``why``), with a time limit.
* What the page says is data. A finding's sentence is Contexer's; the names of its elements travel apart (``seen``).
"""

from __future__ import annotations

import asyncio
import copy
import re
import subprocess
import time
from collections.abc import Awaitable, Callable, Collection, Iterable, Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, TypeVar

from contexer.appserver import RunningApp
from contexer.config.project import LookSettings
from contexer.contract import Contract
from contexer.contract.store import CONTEXER_DIR
from contexer.controller.models import Attempt
from contexer.crew.reviewer import ReviewNote, blocking_notes
from contexer.crew.transcript import Masker
from contexer.evidence.rundir import RunDir
from contexer.gate.models import LookFound, LookRow, LookSummary
from contexer.gate.session import VerificationSession
from contexer.graph.context import RunContext
from contexer.graph.facts import BASELINE_DIR
from contexer.graph.look_record import measured_in, note_measured, read_noted, write_noted
from contexer.graph.state import LoopState
from contexer.llm.chat import clean_error
from contexer.look.compare import findings, only_judged, seen_whole
from contexer.look.measure import LookMeter, measure_pages
from contexer.look.models import Finding, Look, Looks, PageFacts
from contexer.look.pages import Pages, may_follow
from contexer.look.paths import page_of
from contexer.look.said import SaidMeter
from contexer.look.words import explain, headline, seen, style_brief
from contexer.verification.access import pages_of
from contexer.verification.checks import DEV_SERVER_TIMEOUT_SCALE, Check, masking
from contexer.verification.verifier import Verifier

# What was measured, in the folder of the baseline or of an attempt.
LOOK_FILE = "look.json"
# In an attempt's folder: the pictures of the pages no check ended on. A meter numbers its pictures from one.
LINKED_DIR = "linked"
# Seconds the pages are measured for before the first turn, all together, and for one check's page after an attempt.
# The meter has limits of its own; these hold when it does not come back. The runner waits 30 s for a page (JUDGED_SECONDS
# there): shorter here, so that the run can say why.
BEFORE_SECONDS = 90.0
JUDGED_SECONDS = 25.0
# A page that took longer than this is the last one of its replay: the meter gives a page up after its own limit, and a
# page that uses all of it would hold every check that ends on it.
SLOW_SECONDS = 8.0
# What the pages of one replay may take together: a contract with many checks waits for each of them.
REPLAY_SECONDS = 60.0
# How many pages are opened before the first turn: the start page, the first ones the goal's checks open, and then pages
# those link to, as many as `[look] linked_pages` says.
MAX_PAGES_BEFORE = 10
# What the linked ones may take of that, all together: nobody asked for them, so one that hangs costs the run this much.
LINKED_SECONDS = 20.0
# The same for the pages no check ended on, after an attempt that passed: how many, and seconds for all of them.
MAX_PAGES_AFTER = 10
AFTER_SECONDS = 30.0
# How many findings become notes, how many the report lists, and how many pages it shows pictures of.
MAX_NOTES = 8
MAX_LISTED = 40
MAX_ROWS = 6
MAX_LINKED_ROWS = 3  # and of the pages no check ends on, those with a finding

# A file somebody can look at in a browser, or that says how one looks. Without any, the app is still to be made.
_PAGE_FILES = (
    ".html", ".htm", ".xhtml", ".jsx", ".tsx", ".vue", ".svelte", ".astro", ".mdx", ".css", ".scss", ".sass", ".less", ".styl",
    ".erb", ".haml", ".slim", ".ejs", ".hbs", ".handlebars", ".mustache", ".twig", ".liquid", ".njk", ".blade.php", ".phtml",
    ".jinja", ".jinja2", ".j2", ".pug", ".templ", ".gohtml", ".tmpl", ".heex", ".leex", ".eex", ".ftl", ".jsp", ".cshtml",
    ".razor", ".vbhtml", ".aspx",
)  # fmt: skip
# Code that can write a page without such a file.
_CODE_FILES = (
    ".js", ".mjs", ".cjs", ".ts", ".mts", ".py", ".rb", ".php", ".go", ".rs", ".java", ".kt", ".scala", ".clj", ".cs", ".fs", ".ex", ".exs",
    ".pl", ".lua", ".cr", ".hs", ".ml", ".swift", ".dart", ".elm",
)  # fmt: skip
_NOT_THE_PROJECT = frozenset({"node_modules", "vendor", "bower_components", "site-packages", ".venv", "venv", CONTEXER_DIR})

_ONLY_LOOKS = ("goto", "wait", "hover")  # the steps of a check that leave the app's data as it is

_BEGAN_EARLIER = "the run began before Contexer measured this"  # a checkpoint of an older version

T = TypeVar("T")
# What the nodes hand in (graph/nodes.py): the replay of the earlier checks, `_before_spending_problem` (why the run could
# check nothing, or None) and `_start_to_look` (why the app does not run, or None).
Earlier = Callable[[LoopState], Awaitable[dict[str, Any]]]
CannotCheck = Callable[[RunContext], Awaitable[str | None]]
StartApp = Callable[[RunContext, list[str]], str | None]
GoBack = Callable[[RunContext, str], None]  # `_go_back`: the files of a snapshot
Restart = Callable[[RunContext, str, str], None]  # `_restart_if_dependencies_changed`, between two snapshots
RunIt = Callable[[RunContext], Awaitable[str]]  # `_run_as_for_a_replay`: the app runs and is signed in to, or why not


def _on(ctx: RunContext) -> bool:
    return ctx.settings.look != "off"


def _may_follow(ctx: RunContext, wanted: int) -> tuple[int, str]:
    """How many of the ``wanted`` pages may be opened only because one links to them, and why none of them (``pages.py``).

    A page more is requests more, and the run's own replays come first: an app that limited one of them, or that a person
    said does, is asked for nothing that no check needs.
    """
    config = ctx.config()
    limited = ctx.runner.limits.pace > 0 or (config is not None and config.checks.pause > 0)
    return may_follow(wanted, url=ctx.url, limited=limited)


def _linked_pages(ctx: RunContext) -> int:
    """How many pages a person wants opened because one links to them. None where their look is to be replaced: there the pages
    were named, and they are opened again after the change, with a sign-in that a link could end."""
    return 0 if _replaces_the_look(ctx) else _settings(ctx).linked_pages


def _replaces_the_look(ctx: RunContext) -> bool:
    """Whether the run is there to replace how the pages look (``contract/restyle.py``, ``graph/restyle.py``)."""
    return ctx.contract is not None and ctx.contract.restyle is not None


def _meter(ctx: RunContext, folder: Path, widths: list[int]) -> LookMeter:
    """What measures the pages. Where their look is to be replaced it reads their texts too: none of them may go with it."""
    return SaidMeter(folder, widths, twice=folder.name == BASELINE_DIR) if _replaces_the_look(ctx) else LookMeter(folder, widths)


def _settings(ctx: RunContext) -> LookSettings:
    """The widths and the allowed rules, from the ``contexer.toml`` the guard keeps: the defaults when that is not valid."""
    config = ctx.config()
    return config.look if config is not None else LookSettings()


# -- before the first turn ------------------------------------------------------------------------------------


async def before_first_turn(
    ctx: RunContext, state: LoopState, earlier: Earlier, cannot_check: CannotCheck, start: StartApp
) -> dict[str, Any]:
    """The replay of the earlier checks (``earlier``), with how the untouched project looks measured beside it.

    Once in a run, and only on the project as it was found: an attempt's files say nothing about "before". Returns what
    ``earlier`` returns, with ``look_before`` and the coding agent's instruction, which gets the look of the app last.
    """
    if not _on(ctx) or state.get("look_before") is not None or state.get("n", 0) > 0:
        return await earlier(state)
    folder = ctx.run.path / BASELINE_DIR
    watch = _Watch.of(ctx, folder)
    updates = dict(await _watched(ctx, watch, earlier(state)))
    if updates.get("terminal"):
        return updates  # the run ends here, for a reason of its own
    # What the first coding turn is refused for (a sign-in or a reset that does not work) is asked now, before the pages
    # are opened with it. It is asked once in a run, so what it says has to end the run here as it would there.
    refused = await cannot_check(ctx)
    if refused:
        return {**updates, "terminal": "needs_human", "reason": refused}
    try:
        as_it_was = ctx.shadow.snapshot() if ctx.app is None and not ctx.app_error else ""
        try:
            # The reset ran a moment ago, unless checks were replayed since: they leave their data behind.
            why = await _measure_before(ctx, watch, folder, start, reset=bool(updates.get("baseline")))
        finally:
            if as_it_was:
                _take_back(ctx, as_it_was)
        before = watch.result(why)
        before.looks += _reused(ctx, updates.get("baseline") or {}, before)
        _keep(ctx, 0, before)
        new_app = _no_page_yet(ctx, state)
        # A linked page that could not be measured is nobody's loss, and is not said.
        said = _left_out(before, but=watch.pages.linked if watch.pages is not None else ())
        updates["look_before"] = {"ran": before.measured, "why": said, "new_app": new_app}
        prompt = with_style(ctx, {**state, **updates}, updates.get("prompt") or state["prompt"])  # type: ignore[typeddict-item]
        updates["prompt"] = ctx.for_the_coder(prompt)
    except Exception as exc:  # noqa: BLE001 - looking must never cost a run
        updates["look_before"] = {"ran": False, "why": _said(ctx, exc), "new_app": False}
        ctx.looks[0] = Looks(why=_said(ctx, exc))  # as in `measured`: a file that is there later is not Contexer's
    return updates


def _pages_to_open(ctx: RunContext, *, signs_in: bool) -> tuple[list[str], list[str]]:
    """The start page and the pages the goal's checks open, and apart from them those that signed-out checks open."""
    checks = [c.check for c in ctx.contract.criteria if c.check is not None] if ctx.contract is not None else []
    signed_out = pages_of([check.model_copy(update={"login": None}) for check in checks if check.login is False])
    pages = ["/", *pages_of(checks)]
    # Where nobody signs in there is one way to open a page.
    return (pages, signed_out) if signs_in else ([*pages, *signed_out], [])


async def _measure_before(ctx: RunContext, watch: _Watch, folder: Path, start: StartApp, *, reset: bool) -> str:
    """Measure the start page and the pages the goal's checks open. Why that was not possible, or ''."""
    if watch.meter is None:
        return watch.why
    only_to_look, error = ctx.app is None, ctx.app_error
    if only_to_look and not error:  # none was tried yet; one that did not start is not waited for again
        error = start(ctx, []) or ""
    app = ctx.app
    if app is None:
        lines = error.strip().splitlines()
        said = f" ({lines[0].rstrip('.')})" if lines else ""
        return f"the app did not start before the first turn{said}"
    try:
        return await asyncio.wait_for(_open_pages(ctx, app, watch, watch.meter, folder, reset), BEFORE_SECONDS)
    except TimeoutError:
        if watch.pages is not None and watch.pages.following:  # what the run needs was measured by then
            watch.pages.stopped = f"measuring the pages took longer than {BEFORE_SECONDS:g} s"
            return ""
        return f"measuring the pages before the first turn took longer than {BEFORE_SECONDS:g} s"
    except Exception as exc:  # noqa: BLE001 - as above
        return _said(ctx, exc)
    finally:
        if only_to_look:
            _stop_app(ctx, app)


def _stop_app(ctx: RunContext, app: RunningApp) -> None:
    """End an app that was started only to be looked at. The first replay starts one, as it would without a look.

    Left up, the server holds its port and its files while the coding agent works, and may write to the project. One that
    does not end is kept: the next start ends it first, where a second one beside it would find the port taken.
    """
    try:
        app.stop()
    except (OSError, subprocess.SubprocessError) as exc:
        ctx.event("app", f"The app that was started to be looked at did not stop ({type(exc).__name__}); it is stopped with the run.")
    else:
        ctx.app = None


def _take_back(ctx: RunContext, as_it_was: str) -> None:
    """Undo what a start only to look wrote (a lockfile, `next-env.d.ts`): the first turn would be taken for its author."""
    try:
        if ctx.shadow.changed_paths(as_it_was, ctx.shadow.snapshot()):
            ctx.shadow.restore(as_it_was)
    except Exception as exc:  # noqa: BLE001 - as above
        ctx.event("strategy", f"What starting the app to look at it wrote could not be taken back ({type(exc).__name__}).")


_LIMITED = "the app limits how many requests it answers, so no more pages were opened"  # after a 429, whose rest is for the checks


async def _open_pages(ctx: RunContext, app: RunningApp, watch: _Watch, meter: LookMeter, folder: Path, reset: bool) -> str:
    """Open the pages as a replay would: signed in, after the reset, with the routes. Why not, or ''.

    No sign-in is spent on it: an app may allow few, and the one too many would be the replay's. The pages are opened
    with what the run's own first sign-in got (``nodes.py: _sign_in_problem``), and those behind the sign-in not at all
    when it made none: what is seen signed out would be taken for how they look.
    """
    session = _session(ctx, folder)
    if session.routes_error is not None:
        return session.routes_error.rstrip(".")
    pages, signed_out = _pages_to_open(ctx, signs_in=session.auth is not None)
    why = ""
    if session.auth is not None and ctx.signed_in_state is None:
        pages, why = [], "nothing had signed in to the app yet, so the pages behind the sign-in were not opened"
    put_back = session.reset_before_each(app) if reset else None
    problem = await put_back() if put_back is not None else None
    if problem is not None:
        return "the [app] reset did not work before the first turn"
    if signed_out:
        apart = Pages(_openable(signed_out), meter.looks, most=MAX_PAGES_BEFORE, linked=0)
        await _measure(ctx, app, session, apart, meter, None)
        if apart.stopped:
            return _LIMITED
    if pages:
        linked, why_not = _may_follow(ctx, _linked_pages(ctx))
        watch.pages = Pages(
            _openable(pages), meter.looks, most=MAX_PAGES_BEFORE, linked=linked, sign_in=session.auth.url if session.auth is not None else ""
        )
        await _measure(ctx, app, session, watch.pages, meter, ctx.signed_in_state)
        if "(429)" in watch.pages.stopped and not watch.pages.following:  # a page less that only a link leads to is no gap
            why = _LIMITED
        watch.pages.stopped = watch.pages.stopped or why_not
        if watch.pages.signed_out:  # the first replay signs in by itself, and one more now might be one too many
            ctx.signed_in_state = None
    return why


def _session(ctx: RunContext, folder: Path) -> VerificationSession:
    """How the app is opened: its routes, its sign-in and its reset, as a replay has them. No model, and no check is run."""
    run = RunDir(run_id=f"{ctx.run.run_id}/{folder.relative_to(ctx.run.path).as_posix()}", path=folder)
    # A copy: the session sets the runner up for itself, and the run's own is the next replay's.
    return VerificationSession(ctx.project, run, verifier=Verifier(llm_provider=None, runner=copy.copy(ctx.runner)), config=ctx.config())


async def _measure(
    ctx: RunContext, app: RunningApp, session: VerificationSession, pages: Pages, meter: LookMeter, signed_in: dict[str, Any] | None
) -> None:
    """Open ``pages`` and measure them, at the pace of the checks. Those there only because of a link have ``LINKED_SECONDS`` together, and no word is lost on it."""
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(None) as limit:

            def paths() -> Iterator[str]:
                for path in pages:
                    if pages.following and limit.when() is None:
                        limit.reschedule(loop.time() + LINKED_SECONDS)
                    yield path

            with masking(session.verifier.runner.secrets):  # what [auth] types can stand on a page
                await measure_pages(
                    app.url,
                    paths(),
                    meter,
                    storage_state=signed_in,
                    routes=session.routes,
                    headless=ctx.runner.headless,
                    navigation_timeout=ctx.runner.navigation_timeout,
                    timeout_scale=DEV_SERVER_TIMEOUT_SCALE if app.kind == "dev" else 1.0,
                    pause=max(session.verifier.runner.pause, ctx.runner.limits.pace),  # as between two checks
                    sends_nothing=lambda: pages.unasked,
                )
    except TimeoutError:
        pages.stopped = f"opening the pages that others link to took longer than {LINKED_SECONDS:g} s"


def _openable(paths: Sequence[str]) -> list[str]:
    """Each path once, the first ones; no path with a ``${NAME}`` in it, which a replay refuses to open too."""
    return [path for path in dict.fromkeys(paths) if "${" not in path][:MAX_PAGES_BEFORE]


def _reused(ctx: RunContext, baseline: dict[str, Any], measured: Looks) -> list[Look]:
    """The looks of the earlier checks that were not replayed here, from the run their passes were taken from (#261).

    The files were the same commit's, so what it measured is how this project looks. Without its pictures: those are in
    that run's folder, and the report shows files of its own. The coding agent could write in that folder too, so only what
    that run noted elsewhere that it measured counts.
    """
    run = str(baseline.get("reused_from") or "")
    if not run:
        return []
    kept = measured_in(ctx, run, LOOK_FILE)
    if kept is None:
        return []
    passed, here = set(baseline.get("passed") or []), {look.after for look in measured.looks}
    # A look that was one with another names it, and that one may not be here. Its numbers are its own.
    return [
        look.model_copy(update={"shots": {}, "dark_shot": "", "same_as": ""}) for look in kept.looks if look.after in passed and look.after not in here
    ]


def _no_page_yet(ctx: RunContext, state: LoopState) -> bool:
    """Whether the project as it was found holds no page and nothing that could write one: all there is to see is the change's.

    What a server answers there is its own page, such as a list of the files, and nobody wants that look matched. Code
    may write its pages itself: when such an app did not start, nobody knows how it looked, and it is not called new.
    """
    names = ctx.shadow._git("ls-tree", "-r", "-z", "--name-only", state["snapshots"]["0"]).split("\0")
    ours = [name.lower() for name in names if not _NOT_THE_PROJECT & set(PurePosixPath(name).parts[:-1])]
    return not any(name.endswith(_PAGE_FILES + _CODE_FILES) for name in ours)


def with_style(ctx: RunContext, state: LoopState, prompt: str) -> str:
    """``prompt`` with how the app looks today after it, wherever a session is told the whole job. As it is when that is not known.

    The Planner's brief stays last: it is a model's text, and what code wrote stands before it. A run that replaces the look
    has the approved one in its job (``prompts.py: restyle_brief``): to be told to match what is there would say the opposite.
    """
    found = state.get("look_before")
    if not _on(ctx) or found is None or _replaces_the_look(ctx):
        return prompt
    try:
        goal = ctx.contract.goal if ctx.contract is not None else ""
        brief = style_brief(_looks(ctx, 0), _settings(ctx).widths, new_app=bool(found.get("new_app")), goal=goal).strip()
    except Exception:  # noqa: BLE001 - the instruction is whole without it
        return prompt
    if brief in prompt:
        return prompt
    planned = state.get("brief", "").strip()
    job, planned = (prompt[: -len(planned)].rstrip(), planned) if planned and prompt.endswith(planned) else (prompt, "")
    return "\n\n".join(part for part in (job, brief, planned) if part)


# -- after an attempt -----------------------------------------------------------------------------------------


async def measured(ctx: RunContext, n: int, replay: Awaitable[T], session: VerificationSession | None = None) -> T:
    """The replay of attempt ``n`` in ``session``, with the page of each check that passes measured where the check left it."""
    if not _on(ctx):
        return await replay
    watch = _Watch.of(ctx, ctx.attempt_dir(n).path)
    result = await _watched(ctx, watch, replay)
    try:
        if session is not None and session.last_sign_in is not None:  # the app was started since, and may have forgotten the first
            ctx.signed_in_state = session.last_sign_in
        looks = watch.result()
        if not looks.measured and not looks.why:
            # One may be proven by a later replay, after a rate limit: that one is of the check alone, and measures nothing.
            looks.why = "no check passed at the first try, so no page was measured"
        _keep(ctx, n, looks)
    except Exception as exc:  # noqa: BLE001 - as everywhere here
        # Never nothing, or the file would be asked, and a coding agent can write that.
        ctx.looks[n] = Looks(widths=watch.widths, why=_said(ctx, exc))
    return result


async def look_at_the_rest(ctx: RunContext, state: LoopState) -> None:
    """Measure the pages no check ended on, on the attempt whose checks just passed: a change to a shared style breaks them too.

    Those that were opened before the first turn, the start page among them, and where links are followed (``[look]
    linked_pages``) those the pages link to now and did not before. Once for an attempt, when it is about to be reviewed or
    handed over: never between two attempts, where a page more is time and requests the repair needs. As before the first
    turn, no sign-in is spent on it, the app is not started for it, and ``[app] reset`` runs once: the checks left their data
    behind. Without a reset the pages show that data, and less can be put down to the change (``Look.after_checks``).
    """
    n = state["n"]
    after, first = _looks(ctx, n) if _on(ctx) else None, state.get("look_before") or {}
    if after is None or not after.measured:
        return
    # Not a second time in a run that was stopped here, and not with no "before": nothing on these pages could be put down
    # to the change then.
    if not after.opened and not after.why_not_opened and (first.get("ran") or first.get("new_app")):
        await _add_the_rest(ctx, n, after, bool(first.get("new_app")))


async def _add_the_rest(ctx: RunContext, n: int, after: Looks, new_app: bool) -> None:
    try:
        why = await _open_the_rest(ctx, n, after, Looks() if new_app else _looks(ctx, 0) or Looks())
    except Exception as exc:  # noqa: BLE001 - as everywhere here
        why = _said(ctx, exc)
    after.why_not_opened = why
    _keep(ctx, n, after)
    ctx.look_findings.pop(n, None)


async def _open_the_rest(ctx: RunContext, n: int, after: Looks, before: Looks) -> str:
    """Add the looks of these pages to ``after``. Why not all of them could be opened, or ''."""
    ended_on = {look.path for look in after.looks if look.pages}
    then = {look.path for look in before.looks if look.pages and not look.after}
    known = [address for address, path in before.opened.items() if path in then and path not in ended_on]
    wanted = _linked_pages(ctx)
    if not wanted and not known:
        return ""
    linked, why = _may_follow(ctx, wanted or 1)  # one that is opened again is a page more too
    if why:
        return why
    not_new = [*before.opened, *(path for look in before.looks for path in (look.path, *look.links))]
    folder = ctx.attempt_dir(n).path / LINKED_DIR
    meter = _meter(ctx, folder, _settings(ctx).widths)
    session = _session(ctx, folder)
    pages = Pages(
        known, meter.looks, most=MAX_PAGES_AFTER, linked=min(linked, wanted), not_new=not_new, links_from=after.looks, by_link=before.linked,
        sign_in=session.auth.url if session.auth is not None else "",
    )  # fmt: skip
    if not pages.any:
        return ""
    app = ctx.app
    if app is None or app.is_stale():
        return "the app was not running any more"
    if session.routes_error is not None or (session.auth is not None and ctx.signed_in_state is None):
        return "nothing had signed in to the app" if session.routes_error is None else session.routes_error.rstrip(".")
    put_back = session.reset_before_each(app)
    if put_back is not None and await put_back() is not None:
        return "the [app] reset did not work"
    acted = not session.reset and _checks_act(ctx)  # a command of [app.data] runs for the checks that name it, and not here
    ctx.event("phase-quiet", "Looking at the pages no check ended on", actor="chromium")
    try:
        await asyncio.wait_for(_measure(ctx, app, session, pages, meter, ctx.signed_in_state), AFTER_SECONDS)
    except TimeoutError:
        pages.stopped = f"opening them took longer than {AFTER_SECONDS:g} s"
    finally:
        after.looks += [look.model_copy(update={"after_checks": acted}) for look in _with_pictures_of(ctx, folder, meter.looks)]
        after.opened, after.linked, after.not_opened = dict(pages.opened), list(pages.followed), pages.left
    if pages.signed_out:
        # As before the first turn: the next replay signs in by itself, and one more now might be one too many. Where the look of
        # the pages is to be replaced they are opened again before any replay (restyle.py).
        ctx.signed_in_state = await session.signed_in_state(app) if _replaces_the_look(ctx) else None
    return pages.why


def _checks_act(ctx: RunContext) -> bool:
    """Whether a check of this run does more than open pages. What it did is in the app's data after it: an item less, an empty cart."""
    replayed = [*([ctx.contract] if ctx.contract is not None else []), *ctx.others]
    steps = [step for contract in replayed for criterion in contract.criteria if criterion.check is not None for step in criterion.check.steps]
    return any(step.action not in _ONLY_LOOKS for step in steps)


async def _watched(ctx: RunContext, watch: _Watch, replay: Awaitable[T]) -> T:
    """``replay`` with ``watch`` told of its checks; never of those of the replay after it."""
    ctx.runner.on_judged = watch.judged if watch.meter is not None else None
    try:
        return await replay
    finally:
        ctx.runner.on_judged = None


class _Watch:
    """The meter as a replay sees it: one that fails or does not come back changes nothing about a check."""

    def __init__(self, ctx: RunContext, folder: Path, meter: LookMeter | None, widths: list[int], why: str = "") -> None:
        self.ctx, self.folder, self.meter, self.widths, self.why = ctx, folder, meter, widths, why
        self.pages: Pages | None = None  # which pages were opened by their address, before the first turn
        self.stopped = ""  # why no more pages of this replay are measured
        self.spent = 0.0  # seconds, on all of them

    @classmethod
    def of(cls, ctx: RunContext, folder: Path) -> _Watch:
        widths = _settings(ctx).widths
        try:
            folder.mkdir(parents=True, exist_ok=True)
            return cls(ctx, folder, _meter(ctx, folder, widths), widths)
        except Exception as exc:  # noqa: BLE001 - as everywhere here
            return cls(ctx, folder, None, widths, _said(ctx, exc))

    async def judged(self, criterion_id: str, check: Check, page: Any, artifacts_dir: Path | None) -> None:
        if self.meter is None:
            return
        if self.stopped:
            self.why = self.stopped  # said only when a page was left out for it
            return
        began, slow = time.monotonic(), SLOW_SECONDS
        try:
            await asyncio.wait_for(self.meter.judged(criterion_id, check, page, artifacts_dir), JUDGED_SECONDS)
        except TimeoutError:
            self.why, slow = f"measuring a page took longer than {JUDGED_SECONDS:g} s", 0.0
        except Exception as exc:  # noqa: BLE001 - as everywhere here
            self.why = self.why or _said(self.ctx, exc)
        took = time.monotonic() - began
        if took > slow:
            self.stopped = f"measuring a page took {took:.0f} s, so the pages after it were not measured"
        self.spent += took
        if not self.stopped and self.spent > REPLAY_SECONDS:
            self.stopped = f"measuring took {self.spent:.0f} s in all, so the pages after it were not measured"

    def result(self, why: str = "") -> Looks:
        """What was measured, and why not all of it was: what went wrong in here comes before ``why``."""
        if self.meter is None:
            return Looks(widths=self.widths, why=self.why or why)
        looks = self.meter.result(self.why or why)
        if self.pages is not None:
            looks.opened, looks.linked = dict(self.pages.opened), list(self.pages.followed)
            looks.not_opened, looks.why_not_opened = self.pages.left, self.pages.why
        if looks.measured:
            return looks.model_copy(update={"looks": _with_pictures_of(self.ctx, self.folder, looks.looks)})
        problem = next((look.problem for look in looks.looks if look.problem), "")
        return looks.model_copy(update={"why": looks.why or self.why or problem or why})


def _with_pictures_of(ctx: RunContext, folder: Path, looks: Sequence[Look]) -> list[Look]:
    """``looks`` with the pictures named from the run folder: the meter names them from its own, ``folder``."""
    place = folder.relative_to(ctx.run.path).as_posix()
    return [
        look.model_copy(
            update={
                "shots": {width: f"{place}/{shot}" for width, shot in look.shots.items()},
                "dark_shot": f"{place}/{look.dark_shot}" if look.dark_shot else "",
            }
        )
        for look in looks
    ]


# -- what is kept ---------------------------------------------------------------------------------------------


def _folder(ctx: RunContext, n: int) -> Path:
    return ctx.run.path / BASELINE_DIR if n == 0 else ctx.run.path / f"attempt-{n}"


def _file(n: int) -> str:
    """Where attempt ``n``'s looks are written (0: the project as it was found), in the run folder."""
    return f"{BASELINE_DIR if n == 0 else f'attempt-{n}'}/{LOOK_FILE}"


def _keep(ctx: RunContext, n: int, looks: Looks) -> None:
    """Attempt ``n``'s looks: for this process as they are, and in the run folder for a resumed one.

    The coding agent can write in that folder, and can stop this process from writing there. Its own measurement therefore
    counts from memory whatever becomes of the file, and a resumed run takes the file only when it is the one noted here.
    """
    ctx.looks[n] = looks
    write_noted(ctx, _file(n), looks)
    if n == 0:
        note_measured(ctx, looks)


def _looks(ctx: RunContext, n: int) -> Looks | None:
    """How attempt ``n`` looks; None when nobody measured it, whatever lies in the run folder."""
    if n not in ctx.looks:
        read = read_noted(ctx, _file(n))
        if read is None:
            return None
        ctx.looks[n] = read
    return ctx.looks[n]


def _said(ctx: RunContext, exc: Exception) -> str:
    """Why nothing was measured, for a person: one line, masked. An error of the browser can quote the page."""
    mask = Masker(ctx.secrets()).text
    return " ".join(f"measuring failed ({type(exc).__name__}: {mask(clean_error(exc, mask))}".split())[:240].rstrip(": ") + ")"


# -- what is said ---------------------------------------------------------------------------------------------


def _findings(ctx: RunContext, state: LoopState, n: int, known: Sequence[Look] = ()) -> list[Finding]:
    """What is new, or cannot be told, in how attempt ``n`` looks, the worst first. The allowed rules are left in, to be counted.

    ``known``: looks that are the app's though no page had them, such as the values of a look a person approved.
    """
    if n not in ctx.look_findings:
        after = _looks(ctx, n)
        if after is None or not after.measured:
            return []
        ctx.look_findings[n] = _findings_in(ctx, state, n, after, known)
    return ctx.look_findings[n]


def _findings_in(ctx: RunContext, state: LoopState, n: int, after: Looks, known: Sequence[Look] = ()) -> list[Finding]:
    first = state.get("look_before") or {}
    before = _looks(ctx, 0) if first else None  # a run begun before this was measured has none, whatever lies there
    if before is not None and known:
        before = before.model_copy(update={"looks": [*before.looks, *known]})
    snapshots = state["snapshots"]
    return findings(
        before,
        after,
        diff=ctx.shadow.diff(snapshots["0"], snapshots[str(n)], max_chars=None),
        goal=ctx.contract.goal if ctx.contract is not None else "",
        new_app=bool(first.get("new_app")),
    )


def _said_of(ctx: RunContext, state: LoopState, n: int, *, judged_in: int | None = None) -> list[Finding]:
    """The findings held to be the change's: new, and by a rule this app does not allow.

    ``judged_in``: another attempt to compare this one with. A text that nobody could judge in that one is left out.
    """
    found, after, other = _findings(ctx, state, n), _looks(ctx, n), _looks(ctx, judged_in) if judged_in is not None else None
    if after is not None and other is not None and (known := only_judged(after, other)) is not after:
        found = _findings_in(ctx, state, n, known)
    allowed = _settings(ctx).allow
    return [f for f in found if f.origin == "new" and f.rule not in allowed]


def look_notes(ctx: RunContext, state: LoopState) -> list[ReviewNote]:
    """What the passing attempt changed in how the pages look, as notes for its review; said in one line when there is any.

    With the review off there are no notes; the line is said all the same, and the report has the findings.
    """
    if not _on(ctx):
        return []
    n = state["n"]
    try:
        held = [f for f in _said_of(ctx, state, n) if not f.asked_for]
        broke = _broke(ctx, n)
        line = _line(ctx, state, n, held, len(broke))
        notes = [_of_a_page(found) for found in broke] + [_note(ctx, state, f) for f in held]
        notes = notes[:MAX_NOTES] if ctx.settings.review else []
    except Exception as exc:  # noqa: BLE001 - as everywhere here
        line, notes = f"How the pages look was not compared: {_said(ctx, exc)}.", []
    if line:
        ctx.event("strategy", line)
    return notes


_STATUS = re.compile(r"\((\d{3})\)$")


def _broke(ctx: RunContext, n: int) -> list[LookFound]:
    """The pages that opened before the change and answer with an error after it. No check ends on them, or it would say so.

    A page of one item is not said to be gone: a check may have deleted the item. Where the checks changed the data that can
    be any page but the first, whatever its address says. Nor is one that asks for a sign-in, or that the app had no time for.
    """
    before, after = _looks(ctx, 0), _looks(ctx, n)
    if before is None or after is None:
        return []
    opened = {look.path for look in before.looks if look.pages and not look.missing and not look.problem and not look.after}
    now = {look.path: look for look in after.looks if not look.after}
    found: list[LookFound] = []
    for address, path in before.opened.items():
        look = now.get(after.opened.get(address, ""))
        if look is None or path not in opened:
            continue
        status = _STATUS.search(look.problem)
        fails = False
        of_an_item = ":id" in path or re.search(r"\d", path) is not None or (look.after_checks and path != "/")
        if status is not None and int(status.group(1)) >= 500:
            said = f"The app answers with an error ({status.group(1)}) where it had a page before this change."
            fails = not look.after_checks
        elif look.missing and not of_an_item:
            said = "The app has no page any more where it had one before this change."
        else:
            continue
        said += " No check ends on that page."
        if look.after_checks:
            said += " The checks had changed the app's data by then, which may be why."
        # In the run's first line only what no goal asks for: a page that is gone may have been taken away on purpose.
        found.append(LookFound(rule="", family="broken", said=said, seen=path, to_read=fails))
    return found


def _of_a_page(found: LookFound) -> ReviewNote:
    """A page that does not open any more, as a note. For a person: the goal may have been to take it away."""
    return ReviewNote(
        source="browser", category="look", backed=True, severity="medium", explanation=found.said, seen=found.seen, for_person=True
    )


def _line(ctx: RunContext, state: LoopState, n: int, held: list[Finding], broke: int = 0) -> str:
    """What the run says of it when it happens: what was found, or why nothing could be; '' for a look that did not change."""
    first = state.get("look_before") or {}
    after = _looks(ctx, n)
    if after is None or not after.measured:
        why = f": {after.why.rstrip('.')}" if after is not None and after.why else ""
        return f"How the pages look was not measured after attempt {n}{why}."
    gone = f"{broke} page{'' if broke == 1 else 's'} that opened before the change and {'does' if broke == 1 else 'do'} not after it" if broke else ""
    said = "; ".join(part for part in (gone, headline(held).rstrip(".")) if part)
    said = f"How it looks: {said}." if said else ""
    if (not first.get("ran") or _looks(ctx, 0) is None) and not first.get("new_app"):
        why = _why_not_before(ctx, state).rstrip(".")
        unknown = f"How it looked before the first turn was not measured ({why}), so not everything can be put down to this change."
        return f"{said} {unknown}".strip()
    return said


def _why_not_before(ctx: RunContext, state: LoopState) -> str:
    """Why it is not known, or not in full, how the pages looked before the first turn; '' when it is."""
    first = state.get("look_before") or {}
    if first.get("ran") and _looks(ctx, 0) is None:
        return "the record of it could not be read"
    return str(first.get("why") or ("" if first.get("ran") else _BEGAN_EARLIER))


def _note(ctx: RunContext, state: LoopState, f: Finding) -> ReviewNote:
    """One finding as a note. It holds no pull request (never high) and starts a repair only where ``_may_repair`` says so."""
    repair = _may_repair(ctx, state, f)
    if f.family == "broken":
        severity = "medium"
    elif f.family == "slop" and ctx.settings.look == "repair":
        severity = "medium"
    else:
        severity = "low"
    return ReviewNote(
        source="browser", category="look", backed=True, severity=severity, explanation=explain(f), seen=seen(f), for_person=not repair
    )


def _may_repair(ctx: RunContext, state: LoopState, f: Finding) -> bool:
    """Whether a coding turn may be spent on it: asked for in the settings, broken or generated, and known to be new.

    A colour that is new is for a person to judge: the goal may need it.
    """
    return ctx.settings.look == "repair" and f.family != "drift" and _surely_new(ctx, state, f)


def _surely_new(ctx: RunContext, state: LoopState, f: Finding) -> bool:
    """Whether a finding that is held to be the change's is known to be it, and not only on an element the diff names.

    Known: the page was looked at before the first turn (an address that answered 404 then was looked at too), and each of
    its looks would have shown such a thing: what was not seen may have been there. Or there was no app.
    """
    first = state.get("look_before") or {}
    if not first:
        return False
    before = _looks(ctx, 0)
    then = [look for look in before.looks if look.path == f.path] if before is not None else []
    known = before is not None and bool(then) and all(look.missing or seen_whole(look, before.widths, f.when) for look in then)
    return bool(first.get("new_app")) or known


# -- the one repair turn --------------------------------------------------------------------------------------


def spent_on_advice(state: LoopState) -> bool:
    """Whether the turn that just ended was the repair of a review, and nothing a program saw in the code asked for it: only how
    the pages look, notes of a model (crew/model_notes.py), or a double click that sends twice (double_press.py). None is a verdict, so what such a turn makes worse is undone."""
    if state.get("review_passed") is None:
        return False
    asked = blocking_notes([ReviewNote.model_validate(note) for note in state.get("review") or []])
    # A mark that told items apart is read from the change by code (graph/restyle.py). A model may call its note "look" too.
    if not asked:
        return bool(state.get("note_repair"))
    return all(note.source in ("browser", "press") or (note.source == "scan" and note.category == "look") for note in asked)


def looks_worse(ctx: RunContext, state: LoopState) -> str:
    """Why the repair of the looks is not kept although every check passes, or '': more is broken after it than before.

    Only what is held against the change counts, and only what stops somebody from using the page: taste is not a
    reason to undo a turn. For a turn that had other notes to mend too, it is said and nothing is undone. And a pass that
    the gate will not count (``[gate] flaky = "fail"``) is not taken in place of the one the turn followed.
    """
    accepted = state.get("review_passed")
    if accepted is None or not spent_on_advice(state):
        return ""
    if ctx.settings.flaky_policy == "fail" and (result := ctx.result(state["n"])) is not None and result.decision.flaky:
        return f'{", ".join(result.decision.flaky)} passed only on a second replay (flaky), which [gate] flaky = "fail" does not count as passed'
    try:
        # What nobody measured after the first turn may have been broken then, and the pages no check ends on are opened
        # later than this: only what was measured whole after both turns is compared, and of the texts those that were judged in both.
        turns = [(accepted, state["n"]), (state["n"], accepted)]
        then, since = (_measured_whole(_looks(ctx, n)) for n, _ in turns)
        both = {path for path, after in then.items() if since.get(path) == after}
        was, now = (sum(1 for f in _said_of(ctx, state, n, judged_in=other) if f.family == "broken" and f.path in both) for n, other in turns)
    except Exception:  # noqa: BLE001 - as everywhere here
        return ""
    return f"the pages looked worse after it ({now} broken, {was} before it)" if now > was else ""


def _measured_whole(looks: Looks | None) -> dict[str, set[str]]:
    """The pages of which no look was cut short, each with the checks it was measured after."""
    found = looks.looks if looks is not None else []
    partly = {look.path for look in found if look.problem or not look.pages}
    return {path: {look.after for look in found if look.path == path} for path in {look.path for look in found} - partly}


def undo_advised_repair(ctx: RunContext, state: LoopState, attempt: Attempt, why: str, go_back: GoBack, restart: Restart) -> dict[str, Any]:
    """Go back to the attempt that passed before the turn, as for any repair a review asked for.

    How a page looks is never a verdict, and neither is a model's note, so what a turn spent on those alone makes worse does not cost the pass.
    """
    accepted = state.get("review_passed")
    assert accepted is not None and attempt.snapshot is not None
    passed = state["snapshots"][str(accepted)]
    go_back(ctx, passed)
    attempt.reverted_to = accepted
    of_review = state.get("note_repair") or any(note.get("source") == "press" for note in state.get("review") or [])
    attempt.note = (
        f"{'The repair the review asked for' if of_review else 'The repair of how the pages look'} was undone: {why}. Went back to attempt {accepted}, which passed; its review's notes stay open."
    )
    ctx.event("revert", attempt.note)
    restart(ctx, attempt.snapshot, passed)
    return {
        "current": passed,
        "reverted_from": accepted,
        "best": accepted,
        "accepted": accepted,
        "reviewed": state["n"],  # what the review found on that attempt still stands; it is not read again
        "terminal": "succeeded",
        "reason": f"Every check proven in the browser (attempt {accepted}). A repair the review asked for was undone: {why}.",
    }


# -- what is kept of it ---------------------------------------------------------------------------------------


def look_summary(ctx: RunContext, state: LoopState, n: int) -> LookSummary | None:
    """How the pages looked before the run and in the state it leaves (attempt ``n``), for run.json and the report."""
    if not _on(ctx) or n <= 0:  # no attempt was made: there is no change to look at
        return None
    first = state.get("look_before") or {}
    summary = LookSummary(
        mode=ctx.settings.look,
        widths=_settings(ctx).widths,
        why_before=_why_not_before(ctx, state),
        new_app=bool(first.get("new_app")),
    )
    try:
        looks = [_looks(ctx, k) for k in range(max(n, state.get("n", n)) + 1)]  # by this run, on any of its attempts
        summary.linked = list(dict.fromkeys(page_of(path) for one in looks if one is not None for path in one.linked))[:MAX_LISTED]
        after = _looks(ctx, n)
        if after is None or not after.measured:
            summary.why = (after.why if after is not None else "") or "the run left no attempt whose checks were replayed"
            return summary
        before = _looks(ctx, 0)
        ended_on = {look.path for look in after.looks if look.pages and look.after}
        summary.widths = after.widths
        summary.partly = _left_out(after, but=after.opened.values())
        summary.pages = len({look.path for look in after.looks if look.pages})
        summary.rest = summary.pages - len(ended_on)
        counted = before if before is not None and before.not_opened and not summary.new_app else Looks()
        summary.not_opened = after.not_opened + counted.not_opened
        summary.why_not_opened = after.why_not_opened or counted.why_not_opened
        if not _settings(ctx).linked_pages:  # nobody is waiting for those that others link to
            summary.not_opened, summary.why_not_opened = 0, after.why_not_opened
        found = _findings(ctx, state, n)
        mine = _said_of(ctx, state, n)
        listed = _broke(ctx, n) + [
            LookFound(
                rule=f.rule, family=f.family, said=explain(f), seen=seen(f), asked_for=f.asked_for, to_read=f.family == "broken" and _surely_new(ctx, state, f)
            )
            for f in mine
        ]
        summary.found = listed[:MAX_LISTED]
        summary.more = max(0, len(listed) - MAX_LISTED)
        summary.unclear = sum(1 for f in found if f.origin == "unclear")
        summary.allowed = sum(1 for f in found if f.origin == "new") - len(mine)
        summary.unknown_contrast = _at_most(after, lambda page: page.unknown_contrast)
        summary.frames_left_out = _at_most(after, lambda page: page.frames_left_out)
        summary.dark = any(page.scheme == "dark" for look in after.looks for page in look.pages)
        summary.rows = _rows(ctx.contract, before, after, summary, {f.path for f in mine})
    except Exception as exc:  # noqa: BLE001 - the run has ended, and its record is written whatever this says
        summary.why = _said(ctx, exc)
    return summary


def _left_out(looks: Looks, but: Iterable[str] = ()) -> str:
    """Why not every page, or not every width of one, was measured; '' when each was. In Contexer's words.

    ``but``: pages that were opened though no check needs them. One that does not open is no gap in what the run looked at.
    """
    counted = [look for look in looks.looks if look.after or look.path not in set(but)]
    pages = [page for look in counted for page in look.pages]
    late = "it would have taken too long to look at every text that lies over something" if any(page.cut_short for page in pages) else ""
    failed = "a picture of the page could not be read, so a text that lies over something was not judged" if any(page.no_picture for page in pages) else ""
    return "; ".join(dict.fromkeys(why.rstrip(".") for why in (looks.why, *(look.problem for look in counted), late, failed) if why))[:400]


def _at_most(after: Looks, count: Callable[[PageFacts], int]) -> int:
    """How many there are of what ``count`` counts: the most at one width, light or dark and after any check, page by page."""
    worst: dict[str, int] = {}
    for look in after.looks:
        worst[look.path] = max(worst.get(look.path, 0), *(count(page) for page in look.pages), 0)
    return sum(worst.values())


def _rows(contract: Contract | None, before: Looks | None, after: Looks, summary: LookSummary, found_on: Collection[str] = ()) -> list[LookRow]:
    """The pages the goal's own checks ended on, each once, beside the same page before the change.

    The page before is the page as it opens, so of several checks that end on one page the picture is of one that only
    opened it, where there is one. After them the pages no check ends on, of those only the ones something was ``found_on``.
    """
    own = f"{contract.id}/" if contract is not None else ""
    ours = sorted((look for look in after.looks if own and look.after.startswith(own) and look.shots), key=lambda look: not look.as_opened)
    rest = [look for look in after.looks if not look.after and look.shots and look.path in found_on]
    rows: dict[str, LookRow] = {}
    for look in (*ours, *rest):
        if look.path in rows:
            continue
        known_before = before.looks if before is not None and not summary.new_app else []
        then = [known for known in known_before if known.path == look.path and known.as_opened]
        first = next((known for known in then if known.shots), None)
        if first is not None:
            no_before = ""
        elif summary.new_app or any(known.missing for known in then):
            no_before = "this page was not there before the change"
        else:
            no_before = "this page was not measured before the change"
        rows[look.path] = LookRow(
            path=look.path,
            check="" if look.as_opened else look.after,
            before=dict(first.shots) if first is not None else {},
            after=dict(look.shots),
            no_before=no_before,
            rest=not look.after,
            dark_before=first.dark_shot if first is not None else "",
            dark_after=look.dark_shot,
        )
    in_order = [rows[path] for path in dict.fromkeys(look.path for look in after.looks) if path in rows]
    return [row for row in in_order if not row.rest][:MAX_ROWS] + [row for row in in_order if row.rest][:MAX_LINKED_ROWS]
