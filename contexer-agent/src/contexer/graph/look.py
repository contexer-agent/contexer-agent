"""How the pages look, inside a run: measured before the first turn and after each attempt, and what is said of it.

``look/`` measures a page and compares two measurements. This module says when that happens in a run and what comes
of it. Before the first turn: ``/``, the pages the goal's checks open and the state each earlier check ends in, on
the untouched project. After an attempt: the page each passing check ends on. The difference is notes beside the
review's (``crew/reviewer.py: ReviewNote``, source ``browser``) and a section of the report.

Three rules hold here:

* It is no verdict. No finding passes, fails or drafts anything, and none changes an exit code. With ``[look] mode =
  "repair"`` one may start the one repair turn a review has, which is undone when a check breaks.
* It costs no run. Whatever goes wrong while a page is measured ends in one sentence (``why``), with a time limit.
* What the page says is data. A finding's sentence is Contexer's; the names of its elements travel apart (``seen``).
"""

from __future__ import annotations

import asyncio
import copy
import subprocess
import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, TypeVar

from contexer.appserver import RunningApp
from contexer.config.project import LookSettings
from contexer.contract import Contract
from contexer.contract.store import CONTEXER_DIR
from contexer.controller.models import Attempt
from contexer.crew.reviewer import ReviewNote, blocking_notes
from contexer.crew.transcript import Masker
from contexer.evidence.rundir import RunDir, write_whole
from contexer.gate.models import LookFound, LookRow, LookSummary
from contexer.gate.session import VerificationSession
from contexer.graph.context import RunContext
from contexer.graph.facts import BASELINE_DIR
from contexer.graph.state import LoopState
from contexer.llm.chat import clean_error
from contexer.look.compare import findings
from contexer.look.measure import LookMeter, measure_pages
from contexer.look.models import Finding, Look, Looks
from contexer.look.words import explain, headline, seen, style_brief
from contexer.verification.access import pages_of
from contexer.verification.checks import DEV_SERVER_TIMEOUT_SCALE, Check, masking
from contexer.verification.verifier import Verifier

# What was measured, in the folder of the baseline or of an attempt.
LOOK_FILE = "look.json"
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
# How many pages are opened before the first turn: the start page and the first ones the goal's checks open.
MAX_PAGES_BEFORE = 10
# How many findings become notes, how many the report lists, and how many pages it shows pictures of.
MAX_NOTES = 8
MAX_LISTED = 40
MAX_ROWS = 6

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

_BEGAN_EARLIER = "the run began before Contexer measured this"  # a checkpoint of an older version

T = TypeVar("T")
# What the nodes hand in (graph/nodes.py): the replay of the earlier checks, `_before_spending_problem` (why the run could
# check nothing, or None) and `_start_to_look` (why the app does not run, or None).
Earlier = Callable[[LoopState], Awaitable[dict[str, Any]]]
CannotCheck = Callable[[RunContext], Awaitable[str | None]]
StartApp = Callable[[RunContext, list[str]], str | None]
GoBack = Callable[[RunContext, str], None]  # `_go_back`: the files of a snapshot
Restart = Callable[[RunContext, str, str], None]  # `_restart_if_dependencies_changed`, between two snapshots


def _on(ctx: RunContext) -> bool:
    return ctx.settings.look != "off"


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
        updates["look_before"] = {"ran": before.measured, "why": _left_out(before), "new_app": new_app}
        prompt = with_style(ctx, {**state, **updates}, updates.get("prompt") or state["prompt"])  # type: ignore[typeddict-item]
        updates["prompt"] = ctx.for_the_coder(prompt)
    except Exception as exc:  # noqa: BLE001 - looking must never cost a run
        updates["look_before"] = {"ran": False, "why": _said(ctx, exc), "new_app": False}
        ctx.looks[0] = Looks(why=_said(ctx, exc))  # as in `measured`: a file that is there later is not Contexer's
    return updates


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
        return await asyncio.wait_for(_open_pages(ctx, app, watch.meter, folder, reset), BEFORE_SECONDS)
    except TimeoutError:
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


async def _open_pages(ctx: RunContext, app: RunningApp, meter: LookMeter, folder: Path, reset: bool) -> str:
    """Open the pages as a replay would: signed in, after the reset, with the routes. Why not, or ''.

    No sign-in is spent on it: an app may allow few, and the one too many would be the replay's. The pages are opened
    with what the run's own first sign-in got (``nodes.py: _sign_in_problem``), and those behind the sign-in not at all
    when it made none: what is seen signed out would be taken for how they look.
    """
    run = RunDir(run_id=f"{ctx.run.run_id}/{BASELINE_DIR}", path=folder)
    # A copy: the session sets the runner up for itself, and the run's own is the next replay's.
    session = VerificationSession(
        ctx.project, run, verifier=Verifier(llm_provider=None, runner=copy.copy(ctx.runner)), config=ctx.config()
    )
    if session.routes_error is not None:
        return session.routes_error.rstrip(".")
    checks = [c.check for c in ctx.contract.criteria if c.check is not None] if ctx.contract is not None else []
    signed_out = pages_of([check.model_copy(update={"login": None}) for check in checks if check.login is False])
    pages = ["/", *pages_of(checks)]
    if session.auth is None:
        pages, signed_out = [*pages, *signed_out], []  # nobody signs in, so there is one way to open a page
    why = ""
    if session.auth is not None and ctx.signed_in_state is None:
        pages, why = [], "nothing had signed in to the app yet, so the pages behind the sign-in were not opened"
    put_back = session.reset_before_each(app) if reset else None
    problem = await put_back() if put_back is not None else None
    if problem is not None:
        return "the [app] reset did not work before the first turn"
    pause = max(session.verifier.runner.pause, ctx.runner.limits.pace)  # as between two checks
    with masking(session.verifier.runner.secrets):  # what [auth] types can stand on a page
        for paths, signed in ((_openable(pages), ctx.signed_in_state), (_openable(signed_out), None)):
            if paths:
                await measure_pages(
                    app.url,
                    _until_limited(paths, meter.looks),
                    meter,
                    storage_state=signed,
                    routes=session.routes,
                    headless=ctx.runner.headless,
                    navigation_timeout=ctx.runner.navigation_timeout,
                    timeout_scale=DEV_SERVER_TIMEOUT_SCALE if app.kind == "dev" else 1.0,
                    pause=pause,
                )
    return "the app limits how many requests it answers, so no more pages were opened" if _limited(meter.looks) else why


def _limited(looks: Sequence[Look]) -> bool:
    """Whether the app answered 429 to the page that was opened last."""
    return bool(looks) and "(429)" in looks[-1].problem


def _until_limited(paths: Sequence[str], looks: Sequence[Look]) -> Iterator[str]:
    """``paths``, and none after the first 429: what the app still answers is for the checks. ``looks``: of those opened so far."""
    for path in paths:
        if _limited(looks):
            return
        yield path


def _openable(paths: Sequence[str]) -> list[str]:
    """Each path once, the first ones; no path with a ``${NAME}`` in it, which a replay refuses to open too."""
    return [path for path in dict.fromkeys(paths) if "${" not in path][:MAX_PAGES_BEFORE]


def _reused(ctx: RunContext, baseline: dict[str, Any], measured: Looks) -> list[Look]:
    """The looks of the earlier checks that were not replayed here, from the run their passes were taken from (#261).

    The files were the same commit's, so what it measured is how this project looks. Without its pictures: those are in
    that run's folder, and the report shows files of its own.
    """
    run = str(baseline.get("reused_from") or "")
    if not run:
        return []
    kept = _read(ctx.run.path.parent / run / BASELINE_DIR / LOOK_FILE)
    if kept is None:
        return []
    passed, here = set(baseline.get("passed") or []), {look.after for look in measured.looks}
    return [look.model_copy(update={"shots": {}}) for look in kept.looks if look.after in passed and look.after not in here]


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

    The Planner's brief stays last: it is a model's text, and what code wrote stands before it.
    """
    found = state.get("look_before")
    if not _on(ctx) or found is None:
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


async def measured(ctx: RunContext, n: int, replay: Awaitable[T]) -> T:
    """The replay of attempt ``n``, with the page of each check that passes measured where the check left it."""
    if not _on(ctx):
        return await replay
    watch = _Watch.of(ctx, ctx.attempt_dir(n).path)
    result = await _watched(ctx, watch, replay)
    try:
        looks = watch.result()
        if not looks.measured and not looks.why:
            # One may be proven by a later replay, after a rate limit: that one is of the check alone, and measures nothing.
            looks.why = "no check passed at the first try, so no page was measured"
        _keep(ctx, n, looks)
    except Exception as exc:  # noqa: BLE001 - as everywhere here
        ctx.looks[n] = Looks(why=_said(ctx, exc))  # never nothing: the file would be read, and a coding agent can write that
    return result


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
        self.stopped = ""  # why no more pages of this replay are measured
        self.spent = 0.0  # seconds, on all of them

    @classmethod
    def of(cls, ctx: RunContext, folder: Path) -> _Watch:
        widths = _settings(ctx).widths
        try:
            folder.mkdir(parents=True, exist_ok=True)
            return cls(ctx, folder, LookMeter(folder, widths), widths)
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
        if looks.measured:
            # The meter names a picture from its own folder; it is kept as the run folder has it, whichever attempt's it is.
            named = [{width: f"{self.folder.name}/{shot}" for width, shot in look.shots.items()} for look in looks.looks]
            return looks.model_copy(update={"looks": [look.model_copy(update={"shots": shots}) for look, shots in zip(looks.looks, named, strict=True)]})
        problem = next((look.problem for look in looks.looks if look.problem), "")
        return looks.model_copy(update={"why": looks.why or self.why or problem or why})


# -- what is kept ---------------------------------------------------------------------------------------------


def _folder(ctx: RunContext, n: int) -> Path:
    return ctx.run.path / BASELINE_DIR if n == 0 else ctx.run.path / f"attempt-{n}"


def _keep(ctx: RunContext, n: int, looks: Looks) -> None:
    """Attempt ``n``'s looks (0: the project as it was found), for this process and, in the run folder, for a resumed one.

    This process goes by what it measured. The coding agent can write to that folder, and can let this write fail.
    """
    ctx.looks[n] = looks
    folder = _folder(ctx, n)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        write_whole(folder / LOOK_FILE, looks.model_dump_json(indent=1))
    except OSError as exc:
        ctx.event("strategy", f"How the pages look could not be written to the run's folder ({type(exc).__name__}).")


def _looks(ctx: RunContext, n: int) -> Looks | None:
    if n not in ctx.looks:
        read = _read(_folder(ctx, n) / LOOK_FILE)
        if read is None:
            return None
        ctx.looks[n] = read
    return ctx.looks[n]


def _read(path: Path) -> Looks | None:
    try:
        return Looks.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _said(ctx: RunContext, exc: Exception) -> str:
    """Why nothing was measured, for a person: one line, masked. An error of the browser can quote the page."""
    mask = Masker(ctx.secrets()).text
    return " ".join(f"measuring failed ({type(exc).__name__}: {mask(clean_error(exc, mask))}".split())[:240].rstrip(": ") + ")"


# -- what is said ---------------------------------------------------------------------------------------------


def _findings(ctx: RunContext, state: LoopState, n: int) -> list[Finding]:
    """What is new, or cannot be told, in how attempt ``n`` looks, the worst first. The allowed rules are left in, to be counted."""
    if n not in ctx.look_findings:
        after = _looks(ctx, n)
        if after is None or not after.measured:
            return []
        first = state.get("look_before") or {}
        before = _looks(ctx, 0) if first else None  # a run begun before this was measured has none, whatever lies there
        snapshots = state["snapshots"]
        ctx.look_findings[n] = findings(
            before,
            after,
            diff=ctx.shadow.diff(snapshots["0"], snapshots[str(n)], max_chars=None),
            goal=ctx.contract.goal if ctx.contract is not None else "",
            new_app=bool(first.get("new_app")),
        )
    return ctx.look_findings[n]


def _said_of(ctx: RunContext, state: LoopState, n: int) -> list[Finding]:
    """The findings held to be the change's: new, and by a rule this app does not allow."""
    allowed = _settings(ctx).allow
    return [f for f in _findings(ctx, state, n) if f.origin == "new" and f.rule not in allowed]


def look_notes(ctx: RunContext, state: LoopState) -> list[ReviewNote]:
    """What the passing attempt changed in how the pages look, as notes for its review; said in one line when there is any.

    With the review off there are no notes; the line is said all the same, and the report has the findings.
    """
    if not _on(ctx):
        return []
    n = state["n"]
    try:
        held = [f for f in _said_of(ctx, state, n) if not f.asked_for]
        line = _line(ctx, state, n, held)
        notes = [_note(ctx, state, f) for f in held[:MAX_NOTES]] if ctx.settings.review else []
    except Exception as exc:  # noqa: BLE001 - as everywhere here
        line, notes = f"How the pages look was not compared: {_said(ctx, exc)}.", []
    if line:
        ctx.event("strategy", line)
    return notes


def _line(ctx: RunContext, state: LoopState, n: int, held: list[Finding]) -> str:
    """What the run says of it when it happens: what was found, or why nothing could be; '' for a look that did not change."""
    first = state.get("look_before") or {}
    after = _looks(ctx, n)
    if after is None or not after.measured:
        why = f": {after.why.rstrip('.')}" if after is not None and after.why else ""
        return f"How the pages look was not measured after attempt {n}{why}."
    said = f"How it looks: {headline(held).rstrip('.')}." if held else ""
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

    Known: the page was looked at before the first turn (an address that answered 404 then was looked at too), and none of
    its looks was cut short: what was not seen may have been there. Or there was no app. A colour that is new is for a
    person to judge: the goal may need it.
    """
    first = state.get("look_before") or {}
    if ctx.settings.look != "repair" or f.family == "drift" or not first:
        return False
    before = _looks(ctx, 0)
    then = [look for look in before.looks if look.path == f.path] if before is not None else []
    seen_whole = any(look.pages or look.missing for look in then) and not any(look.problem for look in then)
    return bool(first.get("new_app")) or seen_whole


# -- the one repair turn --------------------------------------------------------------------------------------


def looks_alone(state: LoopState) -> bool:
    """Whether the turn that just ended was the repair of a review, asked for by what was measured and by no other note."""
    if state.get("review_passed") is None:
        return False
    asked = blocking_notes([ReviewNote.model_validate(note) for note in state.get("review") or []])
    return bool(asked) and all(note.source == "browser" for note in asked)


def looks_worse(ctx: RunContext, state: LoopState) -> str:
    """Why the repair of the looks is not kept although every check passes, or '': more is broken after it than before.

    Only what is held against the change counts, and only what stops somebody from using the page: taste is not a
    reason to undo a turn. For a turn that had other notes to mend too, it is said and nothing is undone. And a pass that
    the gate will not count (``[gate] flaky = "fail"``) is not taken in place of the one the turn followed.
    """
    accepted = state.get("review_passed")
    if accepted is None or not looks_alone(state):
        return ""
    if ctx.settings.flaky_policy == "fail" and (result := ctx.result(state["n"])) is not None and result.decision.flaky:
        return f'{", ".join(result.decision.flaky)} passed only on a second replay (flaky), which [gate] flaky = "fail" does not count as passed'
    try:
        # What nobody measured after the first turn may have been broken then: only what was, after both, is compared.
        then, since = (_measured_whole(_looks(ctx, n)) for n in (accepted, state["n"]))
        both = {path for path, after in then.items() if since.get(path) == after}
        was, now = (sum(1 for f in _said_of(ctx, state, n) if f.family == "broken" and f.path in both) for n in (accepted, state["n"]))
    except Exception:  # noqa: BLE001 - as everywhere here
        return ""
    return f"the pages looked worse after it ({now} broken, {was} before it)" if now > was else ""


def _measured_whole(looks: Looks | None) -> dict[str, set[str]]:
    """The pages of which no look was cut short, each with the checks it was measured after."""
    found = looks.looks if looks is not None else []
    partly = {look.path for look in found if look.problem or not look.pages}
    return {path: {look.after for look in found if look.path == path} for path in {look.path for look in found} - partly}


def undo_look_repair(ctx: RunContext, state: LoopState, attempt: Attempt, why: str, go_back: GoBack, restart: Restart) -> dict[str, Any]:
    """Go back to the attempt that passed before the pages were to be mended, as for any repair a review asked for.

    How a page looks is never a verdict, so a turn spent on it alone cannot cost the pass it followed.
    """
    accepted = state.get("review_passed")
    assert accepted is not None and attempt.snapshot is not None
    passed = state["snapshots"][str(accepted)]
    go_back(ctx, passed)
    attempt.reverted_to = accepted
    attempt.note = (
        f"The repair of how the pages look was undone: {why}. Went back to attempt {accepted}, which passed; its review's notes stay open."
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
        after = _looks(ctx, n)
        if after is None or not after.measured:
            summary.why = (after.why if after is not None else "") or "the run left no attempt whose checks were replayed"
            return summary
        summary.widths = after.widths
        summary.partly = _left_out(after)
        summary.pages = len({look.path for look in after.looks if look.pages})
        found = _findings(ctx, state, n)
        mine = _said_of(ctx, state, n)
        summary.found = [
            LookFound(rule=f.rule, family=f.family, said=explain(f), seen=seen(f), asked_for=f.asked_for) for f in mine[:MAX_LISTED]
        ]
        summary.more = max(0, len(mine) - MAX_LISTED)
        summary.unclear = sum(1 for f in found if f.origin == "unclear")
        summary.allowed = sum(1 for f in found if f.origin == "new") - len(mine)
        summary.unknown_contrast = _unknown_contrast(after)
        summary.rows = _rows(ctx.contract, _looks(ctx, 0), after, summary)
    except Exception as exc:  # noqa: BLE001 - the run has ended, and its record is written whatever this says
        summary.why = _said(ctx, exc)
    return summary


def _left_out(looks: Looks) -> str:
    """Why not every page, or not every width of one, was measured; '' when each was. In Contexer's words."""
    return "; ".join(dict.fromkeys(why.rstrip(".") for why in (looks.why, *(look.problem for look in looks.looks)) if why))[:400]


def _unknown_contrast(after: Looks) -> int:
    """How many texts lay over something no contrast can be said of: the most at one width, page by page."""
    worst: dict[str, int] = {}
    for look in after.looks:
        worst[look.path] = max(worst.get(look.path, 0), *(page.unknown_contrast for page in look.pages), 0)
    return sum(worst.values())


def _rows(contract: Contract | None, before: Looks | None, after: Looks, summary: LookSummary) -> list[LookRow]:
    """The pages the goal's own checks ended on, each once, beside the same page before the change.

    The page before is the page as it opens, so of several checks that end on one page the picture is of one that only
    opened it, where there is one.
    """
    own = f"{contract.id}/" if contract is not None else ""
    ours = sorted((look for look in after.looks if own and look.after.startswith(own) and look.shots), key=lambda look: not look.as_opened)
    rows: dict[str, LookRow] = {}
    for look in ours:
        if look.path in rows:
            continue
        known_before = before.looks if before is not None and not summary.new_app else []
        then = [known for known in known_before if known.path == look.path and known.as_opened]
        shown = next((known for known in then if known.shots), None)
        if shown is not None:
            no_before = ""
        elif summary.new_app or any(known.missing for known in then):
            no_before = "this page was not there before the change"
        else:
            no_before = "this page was not measured before the change"
        rows[look.path] = LookRow(
            path=look.path,
            check="" if look.as_opened else look.after,
            before=dict(shown.shots) if shown is not None else {},
            after=dict(look.shots),
            no_before=no_before,
        )
    in_order = [rows[path] for path in dict.fromkeys(look.path for look in after.looks) if path in rows]
    return in_order[:MAX_ROWS]
