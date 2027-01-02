"""``contexer deslop``: find the UI that looks generated, and have the coding agent replace it.

The pages are measured (as by ``contexer look``) and what stands out is listed: what looks generated, what strays from the
app's own style, what is broken. A person takes numbers off that list and says which look comes instead: the app's own, or a
new one from a sheet. What stays is made into ordinary checks by code (``look/keep.py``), and each was seen to pass on the
untouched app before anybody is asked. The three together are a contract, and from there it is a run like any other
(``run_cli.py: prepare, drive``). What such a run does differently is in ``graph/restyle.py``, and why in decision 0008.

Nothing here decides that a page looks good. The list is what was measured, and what goes is the person's word.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, NoReturn

import typer
from rich.console import Console

from contexer.appserver import RunningApp
from contexer.browser.tools import sign_in_secrets
from contexer.cli import live_site, run_cli, term
from contexer.cli.ctrl_c import ends_at_ctrl_c
from contexer.cli.gate_cli import DirOption, UrlOption
from contexer.cli.live_server import settle_live_servers
from contexer.cli.look_cli import (
    MAX_PAGES,
    _as_json,
    _known_pages,
    _left_out,
    _measure,
    _page,
    because_of_a_link,
    links_wanted,
)
from contexer.cli.restyle_view import finding_said, look_rows, numbered, print_look, print_restyle
from contexer.cli.run_approval import _ask_approval, _edit_contract
from contexer.cli.run_cli import Ready, _fail, drive, emit_json, prepare, record_approval, say_quota
from contexer.cli.term import escape
from contexer.cli.test_cli import GET_A_MODEL, is_interactive
from contexer.config.project import ProjectConfig, ProjectConfigError, load_project_config
from contexer.contract import Contract
from contexer.contract.restyle import BEFORE_THAT, Direction, Restyle, Style, Today
from contexer.contract.store import AUTOMATIC_APPROVAL
from contexer.crew.designer import DesignResult, design
from contexer.evidence.rundir import RunDir, write_whole
from contexer.evidence.test_report import AgentUsage
from contexer.gate.session import VerificationSession
from contexer.llm.chat import close_connections
from contexer.look.compare import absolute, items_of, seen_whole
from contexer.look.directions import AppWords, OwnStyle, app_kind, marks_of, own_style, words_of
from contexer.look.keep import MAX_KEPT_PAGES, apart, kept, named_in, openable, together, worded
from contexer.look.measure import LookMeter
from contexer.look.models import Finding, Look, Looks
from contexer.look.pages import Pages
from contexer.look.parts import values_of_today
from contexer.look.said import SaidMeter, read_pages
from contexer.look.sheet import sheet
from contexer.look.strays import StyleValues, style_values
from contexer.look.words import headline, seen, widths_said
from contexer.oneline import one_line
from contexer.verification.checks import Expectation, masked_first, masking
from contexer.verification.models import AcceptanceCriterion

LOOKS = 3  # on a sheet (crew/designer.py)
APPROVE_QUESTION = "Have the coding agent do this?"
# Where a project describes its design, by the names people give such a file.
_GUIDES = ("design.md", "design-system.md", "styleguide.md", "style-guide.md")
_MOST_WORDS = 40  # of one kind that a sheet is given
_CTRL_C = 130  # the exit code of a run that was stopped too
_LONGEST_ERROR = 160  # of an error a page opens with, where a person approves without it


@dataclass
class _Found:
    """What was read from the untouched app: the list, what stays, and what a new look is made with."""

    run: RunDir
    looks: Looks = field(default_factory=Looks)
    linked: set[str] = field(default_factory=set)
    address: str = ""
    listed: list[Finding] = field(default_factory=list)
    checks: list[AcceptanceCriterion] = field(default_factory=list)  # each seen to pass
    opens: dict[str, str] = field(default_factory=dict)  # a page as it is named -> the address it is opened at
    twice: dict[str, str] = field(default_factory=dict)  # a page that is another one at a second address, and that one
    no_check: dict[str, str] = field(default_factory=dict)  # a page nothing can prove to be whole after a change, and why
    dropped: int = 0  # names that did not hold on the untouched app
    errors: dict[str, str] = field(default_factory=dict)  # a page that opens with an error already, and the first one. Page text
    spent: list[AgentUsage] = field(default_factory=list)  # what the designer agent used before the run, for the run's own count
    words: AppWords = field(default_factory=AppWords)
    secrets: list[str] = field(default_factory=list)  # masked in what a model is told


def deslop(
    pages: list[str] = typer.Argument(None, help="Pages of the app, such as settings. Default: / and the pages the approved checks open."),
    project_dir: Path = DirOption,
    url: str | None = UrlOption,
    linked: bool | None = typer.Option(
        None,
        "--linked/--no-linked",
        help=f"Go on to pages that these link to, up to {MAX_PAGES} pages in all. Default: as many as \\[look] linked_pages says when no page is named.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Only list what stands out. No coding agent is started and nothing is written to the app."),
    style: str | None = typer.Option(
        None, "--style", help="What comes instead: own (the app's own style, without what goes) or fresh (one of three new looks). Default: you are asked."
    ),
    like: str | None = typer.Option(None, "--like", help='A fresh look in your own words, such as "a printed timetable". A model has to read them.'),
    pick: int | None = typer.Option(None, "--pick", min=1, max=LOOKS, metavar="N", help="Take this one of the three new looks without asking."),
    agent_name: str | None = typer.Option(None, "--agent", help="claude-code (default), codex or opencode."),
    model: str | None = typer.Option(None, "--model", help="Model for the coding agent."),
    attempts: int | None = typer.Option(
        None, "--attempts", min=1, metavar="N", help="Attempts the coding agent gets: the first build and each repair after it (default 3)."
    ),
    budget: float | None = typer.Option(None, "--budget", help="Stop when the agent has spent this many USD."),
    max_usd: float | None = typer.Option(None, "--max-usd", min=0.01, metavar="USD", help="One budget in USD for the coding agent and Contexer's agents together."),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Take the whole list and approve without asking; the approval is recorded as not reviewed by a person."
    ),
    no_replay: bool = typer.Option(False, "--no-replay", help="Skip re-checking other approved contracts."),
    no_review: bool = typer.Option(False, "--no-review", help="Do not read the diff of a passing run before it ends. The pages are measured again all the same."),
    pr: bool = typer.Option(False, "--pr", help="Commit the result to a new branch and open a pull request with the evidence."),
    open_report: bool = typer.Option(False, "--open", help="Open the HTML report when done."),
    json_output: bool = typer.Option(
        False, "--json", help="With --dry-run: the list as JSON. Else one JSON event per line, the list first (needs --yes)."
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Keep every tool call of the coding agent in the output."),
    plain: bool = typer.Option(False, "--plain", help="No colour, nothing redrawn, marks as words: for a CI log, a pipe or a screen reader."),
    allow_write_token: bool = typer.Option(
        False, "--allow-write-token", help="In GitHub Actions, with --pr: run the coding agent in a job whose token can push."
    ),
    allow_remote: bool = live_site.AllowRemoteOption,
) -> None:
    """Find UI that looks generated and have the coding agent replace it with the app's own style or a new look."""
    console = Console(quiet=True) if json_output else term.plain_console() if plain else Console()

    def refuse(why: str, next_step: str) -> NoReturn:
        _fail(console, "Not started", why, next_step, code=2)

    asked = [_page(page) for page in pages or []]
    if not project_dir.is_dir():  # a run would make the folder, and measure an empty one
        refuse(f"there is no folder {project_dir}", "give the folder of your app with --dir PATH, or leave it out in that folder.")
    chosen = _style(style, like, pick, refuse)
    if like and _no_words(like, project_dir):  # not shown again: an address can have a password in it
        refuse(f"--like {_TAKES_WORDS}", "say it in words, or drop --like to choose from three looks.")
    if json_output and plain:
        refuse("--plain and --json are two forms of output", "choose one: --json for a tool that reads events, --plain for a log a person reads.")
    if json_output and not (yes or dry_run):
        refuse("--json cannot stop to ask what goes and which look comes", "add --yes to take the whole list, or --dry-run for the list alone.")
    if not (yes or dry_run or is_interactive()):
        refuse(
            "this is not a terminal, so nobody can say what goes and approve it",
            "run it in a terminal. Or pass --yes: that takes the whole list without a reading and is recorded as not reviewed by a person. "
            "--dry-run only shows the list.",
        )
    if dry_run and (pr or open_report):
        refuse("--dry-run only lists what stands out, so there is no pull request and no report", "drop --dry-run, or drop the other option.")
    live_site.refuse_two_hosts(console, url)
    if yes and not dry_run and (refused := live_site.unread_refusal(url, allow_remote)):
        refuse(*refused)
    project = project_dir.resolve()
    ready: Ready | None = None
    if not dry_run:  # who builds, and within which limits, is settled before a browser is opened
        ready = prepare(
            console, project, refuse,
            agent_name=agent_name, model=model, attempts=attempts, budget=budget, max_usd=max_usd,
            pr=pr, allow_write_token=allow_write_token, no_replay=no_replay, no_review=no_review,
        )  # fmt: skip
        if yes and chosen == "fresh" and (like or "").strip() and ready.model is None:
            refuse(
                "no model is set up to read the words of --like, and with --yes nobody would see that the look is not from them",
                f"run {GET_A_MODEL}, or leave out --yes and choose one of the looks on Contexer's own list.",
            )
        live_site.say_real(console, url)
    try:
        config = load_project_config(project)
    except ProjectConfigError as exc:
        refuse(str(exc), "correct the file, then run this again.")

    term.header(console, "deslop", project.name)
    live = settle_live_servers(console, project, url, ask=ready is not None and not yes and not json_output and is_interactive())
    if ready is not None:
        ready.settings.live_servers = live
    found = _read_the_app(console, project, url, asked, linked, config, only_list=dry_run)
    if json_output:
        listed = {"event": "deslop", **_listed(found)}
        if dry_run:
            # ASCII, as `emit_json` writes: a name is text of the page, and a terminal obeys some of what can be in one.
            sys.stdout.write(json.dumps(listed, indent=2) + "\n")
        else:
            emit_json(listed)
    _print_list(console, found)
    if not found.listed:
        return
    if dry_run or ready is None:
        console.print()
        term.fields(console, [("Pictures", escape(term.path(found.run.path / "look"))), ("Next", "contexer deslop [dim]asks what goes and which look comes[/]")])
        return
    if not found.checks:
        refuse(
            "no check of what these pages show passes on the app as it is, so nothing could prove that a change kept it",
            "`contexer doctor --start` starts the app and says what is wrong with it.",
        )

    asks = not yes and is_interactive()
    try:
        going = _what_goes(console, found.listed) if asks else found.listed
        if going is None:
            _stopped(console, found, "you stopped before anything was approved")
        if not going:
            console.print("  Nothing was left on the list, so there is nothing to do.")
            return
        restyle = _the_look(console, ready, found, going, chosen, like or "", pick, refuse, asks=asks)
        contract = _contract(ready, found, restyle)
        say_quota(console, ready, yes, drafts=False)
    except typer.Abort:  # Ctrl+C at a question, or the end of what is typed
        console.print()
        _stopped(console, found, "you stopped before anything was approved", code=_CTRL_C)
    contract = _approved(console, ready, found, contract, yes=yes)
    if json_output:
        emit_json(_approved_as_json(contract, reviewed=not yes))
    drive(
        console, ready, contract, url=url, yes=yes, pr=pr, json_output=json_output, verbose=verbose, open_report=open_report, spent=found.spent
    )  # fmt: skip


def _style(style: str | None, like: str | None, pick: int | None, refuse: Any) -> Style | None:
    """Which look the options ask for; None when they leave it open."""
    if style not in (None, "own", "fresh"):
        refuse(f"--style is own or fresh, not '{style}'", "own keeps the app's own style, fresh offers three new looks.")
    if pick is not None and style == "own":
        refuse("--pick takes one of the new looks, and --style own asks for none", "drop one of the two.")
    if style == "own" and (like or "").strip():
        refuse("--like says what a new look should be, and --style own asks for none", "drop one of the two.")
    if style is not None:
        return "own" if style == "own" else "fresh"
    return "fresh" if pick is not None or (like or "").strip() else None


# What only an address or the name of a file looks like. "like linear.app, but warmer" is a sentence.
_ADDRESS = re.compile(r"[a-z][a-z0-9+.-]*://|\bwww\.|^\S+@\S+$|^[\w-]+(?:\.[\w-]+)+(?::\d+)?(?:[/?#]\S*)?$", re.IGNORECASE)
_TAKES_WORDS = 'takes words, such as "a printed timetable", and no address or file: nothing is opened to look at'


def _no_words(said: str, project: Path) -> bool:
    """Whether a wish is an address or something in the project. A model would be told it, and make up what is there."""
    text = said.strip()
    if _ADDRESS.search(text):
        return True
    try:
        return bool(text) and any((folder / text).exists() for folder in (Path.cwd(), project))
    except (OSError, ValueError):  # no name a file could have
        return False


def _stopped(console: Console, found: _Found, why: str, next_step: str = "`contexer deslop` starts again.", *, code: int = 2) -> NoReturn:
    """The person said no. What was paid for until then is said: there is no run that would show it."""
    paid = ""
    for row in found.spent:
        much = f"cost ${row.cost_usd:.4f}" if row.cost_usd is not None else f"took {row.tokens_in + row.tokens_out:,} tokens"
        paid = f". Asking a model for the looks {much}" if row.tokens_in + row.tokens_out else ""
    _fail(console, "Not approved", f"{why}, so nothing was changed{paid}", next_step, code=code)


# -- the untouched app ---------------------------------------------------------------------------------------------------


def _read_the_app(
    console: Console, project: Path, url: str | None, asked: Sequence[str], linked: bool | None, config: ProjectConfig, *, only_list: bool
) -> _Found:
    """Open the app once: measure its pages, list what stands out, and make the checks of what stays and replay them."""
    read: list[_Found] = []
    settings = config.look

    async def keep(session: VerificationSession, app: RunningApp, meter: LookMeter, pages: Pages) -> None:
        looks = meter.result()
        found = _Found(session.run, listed=absolute(looks, allow=settings.allow), secrets=list(sign_in_secrets(session.auth)))
        read.append(found)
        assert isinstance(meter, SaidMeter)
        outlines = {one.path: one.outline for one in meter.said(list(pages.opened))}
        for address, path in pages.opened.items():
            found.opens.setdefault(path, address)
        found.twice = _twice(found.listed, looks)
        found.listed = [finding for finding in found.listed if finding.path not in found.twice]
        found.opens = {path: address for path, address in found.opens.items() if path not in found.twice}
        if only_list or not found.listed:
            return
        # The pages something goes from come first: there is a limit, and a page no check opens is not touched.
        first = dict.fromkeys(finding.path for finding in found.listed)
        order = list(dict.fromkeys(found.opens[path] for path in [*first, *found.opens] if path in found.opens))
        with console.status("[dim]Trying the checks of what has to stay on the app as it is...[/dim]"):
            made = _checks_of(order, outlines)
            # The browser gives no outline when it is busy, or half of one, and says so to nobody. Such a page is read again.
            if without := [address for address in order if address not in {_opened_by(one) for one in made if _names(one)}][:MAX_KEPT_PAGES]:
                state = await session.signed_in_state(app)
                again = await read_pages(app.url, without, storage_state=state, routes=session.routes)
                outlines |= {one.path: one.outline for one in again if len(one.outline) > len(outlines.get(one.path, ""))}
                for one in again:  # what the page is made of was not read either
                    for look in looks.looks:
                        if look.parts is None and one.parts is not None and found.opens.get(look.path) == one.path:
                            look.parts, look.texts = one.parts, look.texts or one.texts
                made = _checks_of(order, outlines)
            found.checks, found.dropped, found.errors = await _that_hold(session, app, made)
        found.words = _words(looks, list(outlines.values()))
        found.no_check = _why_no_check(found, outlines, made)

    known = list(asked) or _known_pages(project)
    wanted, counts = links_wanted(linked, asked, settings)
    with ends_at_ctrl_c(console, project, url) as stop:
        run, looks, by_link, address = stop.run(
            _measure(project, url, known, wanted, counts, (), config.checks.pause, settings.widths, console, meter_for=partial(SaidMeter, again=True), then=keep)
        )
    if not any(look.pages and not look.missing for look in looks.looks):
        problem = looks.why or next((look.problem for look in looks.looks if look.problem), "")
        if (missing := [look.path for look in looks.looks if look.missing]) and not looks.why:
            also = f". And of another one: {problem}" if problem else ""
            _fail(
                console,
                "Not measured",
                f"the app answers that it has no page {', '.join(missing)}{also}",
                "name a page it has, or name none: the start page is opened then.",
                code=3,
            )
        _fail(console, "Not measured", problem or "no page could be opened", "`contexer doctor --start` starts the app and says what is missing.", code=3)
    found = read[0] if read else _Found(run)
    found.looks, found.linked, found.address = looks, by_link, address
    return found


def _checks_of(order: Sequence[str], outlines: dict[str, str]) -> list[AcceptanceCriterion]:
    """The checks of the pages that were read. Of any other one all that could be said is that it opens, and that keeps nothing."""
    return kept({address: outlines[address] for address in order if outlines.get(address)})


def _why_no_check(found: _Found, outlines: dict[str, str], made: list[AcceptanceCriterion]) -> dict[str, str]:
    """The pages no check opens, by the reason, which a person is told: what stands out on them has to stay."""
    tried, hold = set(map(_opened_by, made)), set(map(_opened_by, found.checks))
    whys: dict[str, str] = {}
    for path, address in found.opens.items():
        if address in tried and address not in hold:
            whys[path] = "its check did not pass on the app as it is"
        elif address not in tried and not outlines.get(address):
            whys[path] = "it could not be read"
        elif not openable(address):
            whys[path] = "its address has a sign in it that no check can open"
        elif address not in tried:
            whys[path] = f"at most {MAX_KEPT_PAGES} pages have one" if len(made) >= MAX_KEPT_PAGES else "it has no heading and no control with a name that stays"
    return whys


def _twice(listed: Sequence[Finding], looks: Looks) -> dict[str, str]:
    """The pages that are another one at a second address, such as ``/index.html`` beside ``/``, and which one that is.

    They say the same and the same stands out on them. A person would read one list twice, and take a number off in vain.
    What they say is what was read when they were measured. Their outline is another reading, and may be empty for one of the two.

    A busy browser may not get through one of them, which then shows fewer of the same things. So there the kinds of things
    are compared, and the page that was seen whole is the one that stays on the list. Of two that were both seen whole every
    word and value counts: the same page in other colours is another page.
    """
    of = {look.path: [one for one in listed if one.path == look.path] for look in looks.looks}

    def whole(look: Look) -> bool:
        return seen_whole(look, looks.widths)

    def values(look: Look) -> list[str]:
        return sorted(f"{one.rule} {one.said} {one.when} {seen(one.model_copy(update={'path': ''}))}" for one in of[look.path])

    def same(one: Look, other: Look) -> bool:
        if [*map(worded, one.texts)] != [*map(worded, other.texts)]:
            return False
        if values(one) == values(other):
            return True
        kinds, others = ({finding.rule for finding in of[look.path]} for look in (one, other))
        return not (whole(one) and whole(other)) and (kinds <= others or others <= kinds)

    pages: list[Look] = []
    again: dict[str, str] = {}
    for look in looks.looks:
        if not look.as_opened or not look.texts or look.path in again or any(page.path == look.path for page in pages):
            continue
        at = next((n for n, page in enumerate(pages) if same(page, look)), None)
        if at is None:
            pages.append(look)
            continue
        stays, goes = (look, pages[at]) if whole(look) and not whole(pages[at]) else (pages[at], look)
        pages[at] = stays
        again = {path: stays.path if it == goes.path else it for path, it in again.items()} | {goes.path: stays.path}
    return again


async def _that_hold(
    session: VerificationSession, app: RunningApp, made: list[AcceptanceCriterion]
) -> tuple[list[AcceptanceCriterion], int, dict[str, str]]:
    """The checks that pass on the untouched app, how many names were taken out of them because they do not hold there, and
    the pages that open with an error already, with the first one.

    A check that fails is tried again thing by thing, and what held is one check again: a name that is gone when a page is
    opened a second time would fail a run that did nothing wrong.
    """
    passed = await _passing(session, app, made)
    broken = [one for one in made if one.id not in passed]
    if not broken:
        return made, 0, {}
    parts = [part for one in broken for part in apart(one)]
    errors: dict[str, str] = {}
    held = await _passing(session, app, parts, errors)
    mended = {one.id: whole for one in broken if (whole := together(one, held)) is not None}
    sure = await _passing(session, app, list(mended.values()))
    result = [one if one.id in passed else mended[one.id] for one in made if one.id in passed or one.id in sure]
    names = {one.id: _names(one) for one in made}
    pages = {part.id: _opened_by(part) for part in parts}
    return result, sum(names.values()) - sum(_names(one) for one in result), {pages[cid]: error for cid, error in errors.items()}


def _names(criterion: AcceptanceCriterion) -> int:
    return sum(1 for one in criterion.check.expect if one.target is not None) if criterion.check is not None else 0


async def _passing(
    session: VerificationSession, app: RunningApp, criteria: list[AcceptanceCriterion], errors: dict[str, str] | None = None
) -> set[str]:
    """The ids of the checks that pass the first time they are replayed. One that needed a second try is no footing.

    ``errors`` gets, by the id of a check that says a page opens without errors and did not hold, the first of them.
    """
    if not criteria:
        return set()
    trial = Contract(id="deslop-trial", goal="The pages as they are.", criteria=criteria)
    result = await session.verify(app, [trial], require_approval=False)
    passed: set[str] = set()
    for outcome in result.contracts:
        for one in outcome.verification.criteria_results if outcome.verification is not None else ():
            ran = one.check_result
            if one.verdict == "verified" and not (ran is not None and ran.flaky):
                passed.add(one.criterion_id)
            elif errors is not None and ran is not None and any(told.kind == "no_errors" for told in _expected(criteria, one.criterion_id)):
                first = next(iter([*ran.page_errors, *ran.network_errors, *ran.console_errors]), "")
                with masking(session.verifier.runner.secrets):
                    errors[one.criterion_id] = one_line(masked_first(first), _LONGEST_ERROR)
    return passed


def _expected(criteria: Sequence[AcceptanceCriterion], cid: str) -> list[Expectation]:
    return next((list(one.check.expect) for one in criteria if one.id == cid and one.check is not None), [])


def _words(looks: Looks, outlines: Sequence[str]) -> AppWords:
    """The app's own words for the sheet and for the designer: the names on the pages, then what the measurement named."""
    words, measured = AppWords(), words_of(looks)
    home = {"heading": words.headings, "button": words.buttons, "tab": words.buttons, "link": words.links, "item": words.items}
    for outline in outlines:
        for role, name in named_in(outline):
            place = home.get(role, words.fields)
            if name not in place and len(place) < _MOST_WORDS:
                place.append(name)
    for more, place in zip(measured, words, strict=True):  # a page whose outline says little still has elements
        place[1].extend(name for name in more[1] if name not in place[1])
    return words


# -- the list ------------------------------------------------------------------------------------------------------------


def _listed(found: _Found) -> dict[str, Any]:
    """The list for a tool. The numbers are the ones a person sees."""
    data = _as_json(found.run, found.looks, found.listed, found.linked)
    data["findings"] = [{"number": number, **one} for number, one in enumerate(data["findings"], 1)]
    return data


def _print_list(console: Console, found: _Found) -> None:
    looks = found.looks
    term.fields(
        console,
        [
            ("App", escape(found.address)),
            ("Pages", escape(", ".join(dict.fromkeys(look.path for look in looks.looks)))),
            *because_of_a_link(looks),
            ("Widths", widths_said(looks.widths)),
        ],
    )
    term.section(console, "What stands out", headline(found.listed))
    if not found.listed:
        console.print(f"  {term.mark('pass')} Nothing that looks generated, strays from the app's own style or is broken.", highlight=False)
    # All of it: a person approves this list, and what is not shown is not on it.
    numbered(console, ((finding_said(finding, looks.widths), seen(finding)) for finding in found.listed))
    for look in looks.looks:
        if look.missing or look.problem:
            why = "the app answers that it has no such page" if look.missing else look.problem
            term.note(console, "warn", f"{escape(look.path)} was not measured{' in full' if look.pages and not look.missing else ''}: {escape(why)}")
    for again, path in found.twice.items():
        console.print(f"  [dim]{escape(again)} shows the same as {escape(path)}, so it is listed once.[/]", highlight=False)
    for line in _left_out(looks, "deslop"):
        console.print(f"  [dim]{escape(line)}[/]", highlight=False)


def read_numbers(typed: str, count: int) -> set[int] | None:
    """The numbers a line takes off a list of ``count``: none for an empty line, and None for a line that does not say.

    ``not 3 5`` and ``only 1 2``, ``all`` and ``none``. Two numbers alone could mean either, so they are asked about again.
    """
    text = typed.strip().lower()
    if text in ("", "all", "everything"):
        return set()
    if text in ("none", "nothing"):
        return set(range(1, count + 1))
    said = re.fullmatch(r"(not|only)\s+((?:\d+(?:\s*-\s*\d+)?)(?:(?:\s*,\s*|\s+)(?:and\s+)?\d+(?:\s*-\s*\d+)?)*)", text)
    if said is None:
        return None
    named: set[int] = set()
    for first, last in re.findall(r"(\d+)(?:\s*-\s*(\d+))?", said[2]):
        if len(first) > 4 or len(last) > 4:
            return None
        low, high = int(first), int(last or first)
        if not 1 <= low <= high <= count:
            return None
        named.update(range(low, high + 1))
    return named if said[1] == "not" else set(range(1, count + 1)) - named


def _what_goes(console: Console, listed: list[Finding]) -> list[Finding] | None:
    """Ask which of it goes. All of it unless the person takes numbers off; None when they stop here."""
    console.print()
    console.print("  [dim]Enter or all: all of it goes · not 3 5: these stay · only 1 2: nothing else goes · none · q: stop[/]", highlight=False)
    while True:
        typed = typer.prompt("What goes?", default="", show_default=False)
        if typed.strip().lower() in _STOPS:
            return None
        off = read_numbers(typed, len(listed))
        if off is not None:
            break
        console.print(f"  '{escape(typed)}' does not say which stay. Write `not` or `only` and numbers from 1 to {len(listed)}, `all`, `none` or `q`.", highlight=False)
    going = [finding for number, finding in enumerate(listed, 1) if number not in off]
    if off and going:
        console.print(f"  {len(going)} of {len(listed)} go. The others stay as they are.", highlight=False)
    return going


# -- the look that comes --------------------------------------------------------------------------------------------------


def _the_look(
    console: Console,
    ready: Ready,
    found: _Found,
    going: list[Finding],
    chosen: Style | None,
    wish: str,
    pick: int | None,
    refuse: Any,
    *,
    asks: bool,
) -> Restyle:
    """What a person chose, as the part of the contract that holds it."""
    checked = {_opened_by(one) for one in found.checks}
    pages = {path: address for path, address in found.opens.items() if address in checked}
    # A thing on a page that no check opens cannot be approved to go: nothing would say what the change did to that page.
    left_out = [finding for finding in going if finding.path and finding.path not in pages]
    going = [finding for finding in going if finding not in left_out]
    for path in dict.fromkeys(finding.path for finding in left_out):
        many = sum(finding.path == path for finding in left_out)
        why = found.no_check.get(path, "it was not opened by its address")
        term.note(
            console,
            "warn",
            f"{escape(path)} has no check that could show it is still whole after a change: {why}. "
            f"{many} thing{'' if many == 1 else 's'} of the list {'stays' if many == 1 else 'stay'} there.",
        )
    if not going:
        refuse("everything that goes is on pages no check could be made for", "name one page to work on: `contexer deslop settings`.")
    values = style_values(found.looks, going)
    today = values_of_today(found.looks, items_of(going), values.light.text, marks_of(values.light), values.corners)
    own = own_style(values, found.looks, today)
    if chosen == "own" and own.direction is None:
        refuse(" ".join(own.said), "`--style fresh` offers three new looks.")
    if chosen is None and not asks:
        chosen = "own" if own.direction is not None else "fresh"
    direction = own.direction
    unread = not any(look.parts is not None for look in found.looks.looks)
    if chosen != "fresh" and (direction is None or not unread):
        for line in own.said:  # why the app has no style left, or what was repaired in it where that is told at all
            console.print(f"  [dim]{escape(line)}[/]", highlight=False)
    if chosen != "own":
        direction, wish = _from_a_sheet(console, ready, found, going, values, own, wish, pick, today, beside_own=chosen is None, asks=asks)
    stays = direction is not None and direction.source == "own"
    if stays and unread:
        # What was used most is no answer to what the page stands on: a guess sent the coding agent to a colour of a label.
        term.note(console, "warn", "What the pages stand on could not be read, so the coding agent is told no colour or font of your app. It takes them from what stands beside a thing.")
        direction, today = None, None
    return Restyle(
        style="own" if stays else "fresh",
        pages=[pages[path] for path in dict.fromkeys(finding.path for finding in going) if path in pages] or list(pages.values()),
        remove=items_of(going),
        direction=direction,
        today=today if stays else None,
        wish=" ".join(wish.split()),
        guide=_guide(ready.project),
    )


def _from_a_sheet(
    console: Console,
    ready: Ready,
    found: _Found,
    going: list[Finding],
    values: StyleValues,
    own: OwnStyle,
    wish: str,
    pick: int | None,
    today: Today,
    *,
    beside_own: bool,
    asks: bool,
) -> tuple[Direction, str]:
    """Three new looks on a page a person can open, until one is chosen. The looks were checked by code, whoever made them.

    ``beside_own``: nobody said yet which kind of look comes, so the app's own style is the first of them. The numbers are
    those of the page.
    """
    kept_as_it_is = [own.direction] if beside_own and own.direction is not None else []
    kind = app_kind(found.looks, found.words)
    before = next((shot for look in found.looks.looks if look.shots for shot in [look.shots[max(look.shots)]]), "")
    shown: list[Direction] = []
    choice: list[Direction] = []  # of the sheet that was shown last
    sheets = 0
    first = 1  # the one that Enter stands for
    anew = False  # the person looked at a sheet and then said something
    said = [wish] if wish.strip() else []
    while True:
        with console.status("[dim]Making three looks...[/dim]"):
            made = asyncio.run(
                _designed(
                    ready.model,
                    # A model of its own each time: its connection ends with this event loop, and the run needs one too.
                    run_cli.crew_model(ready.project) if ready.model is not None else None,
                    app_name=ready.project.name,
                    kind=kind,
                    words=found.words,
                    now=own.direction,
                    today=today,
                    remove=items_of(going),
                    wish=wish,
                    allow_fonts=values.fonts,
                    dark=values.dark is not None,
                    taken=shown,
                    sheet=choice,
                    anew=anew,
                    run_dir=found.run.path,
                    secrets=found.secrets,
                    budget=ready.budget,
                )
            )
        _count(found, made, ready.budget.cost_of(made.tokens_in, made.tokens_out, made.cost_usd))
        if not asks and not made.by_wish:  # with --yes nobody reads that the look is not the one that was asked for
            _stopped(console, found, " ".join(made.said).rstrip("."), "run it again, or leave out --yes and choose one of these looks.")
        if made.directions:
            sheets += 1
            page = found.run.path / ("looks.html" if sheets == 1 else f"looks-{sheets}.html")
            choice = [*kept_as_it_is, *made.directions]
            write_whole(page, sheet(choice, app_name=ready.project.name, words=found.words, now=before))
            _print_looks(console, choice, made, page, today)
        elif choice:
            console.print(f"  {_NO_MORE}", highlight=False)
        else:  # cannot be: the list made by hand has more than three
            _stopped(console, found, "there is no look to choose from")
        if pick is not None or not asks:
            number = pick or 1
            if number <= len(choice):
                return _with_its_words(choice[number - 1], wish)
            # A wish may bring fewer than three, and another look than the one that was named is nobody's choice.
            there = f"here {'is 1 new look' if len(choice) == 1 else f'are {len(choice)} new looks'} and no number {number}"
            if not asks:
                _stopped(console, found, f"t{there}", "run it again, or leave out --pick.")
            console.print(f"  T{there}.", highlight=False)
            pick = None
        shown += made.directions
        if made.directions and sheets > 1:
            # Who asked for others, or said what it should look like, does not mean the app as it is with the Enter key (#527).
            first = len(kept_as_it_is) + 1 if made.by_wish or not anew else 1
        answer = _which_one(console, ready.project, len(choice), more=bool(made.directions), first=first)
        if answer is None:
            _stopped(console, found, "you chose none of the looks")
        if isinstance(answer, int):
            return _with_its_words(choice[answer - 1], wish)
        anew = bool(answer)
        if answer:
            # "The third one, but green" alone forgets the old grocer's shop, and tells a coding agent nothing.
            said.append(answer)
            wish = BEFORE_THAT.join(reversed(said))


def _with_its_words(look: Direction, wish: str) -> tuple[Direction, str]:
    """The person's words go with a look that was made from them, and not with their own style or one of the fixed list."""
    return look, wish if look.source == "model" else ""


_STOPS = ("q", "quit", "exit")
_NO_MORE = "There are no more looks to show. Take one of the last ones, or say in your own words what it should look like."


def _which_one(console: Console, project: Path, count: int, *, more: bool, first: int = 1) -> int | str | None:
    """The number of a look, the person's words for others, '' for others as they come, or None to stop.

    ``first``: the one that Enter stands for.
    ``more``: whether there may be others. When the last ones were shown, asking again would only pay a model for nothing.
    """
    console.print(f"  [dim]{f'1 to {count}' if count > 1 else '1'} · more: others · q: stop · or say what it should look like, in your own words[/]", highlight=False)
    while True:
        typed = " ".join(typer.prompt("Which one?", default=str(first)).split())
        low = typed.lower()
        if typed.isdecimal():
            if len(typed) < 4 and 1 <= int(typed) <= count:
                return int(typed)
            console.print(f"  '{escape(typed)}' is not one of these.", highlight=False)
        elif low in (*_STOPS, "n", "no", "none"):
            return None
        elif low == "more":
            if more:
                return ""
            console.print(f"  {_NO_MORE}", highlight=False)
        elif _no_words(typed, project):
            console.print(f"  This {_TAKES_WORDS}.", highlight=False)
        elif typed:
            return typed


def _count(found: _Found, made: DesignResult, cost: float | None) -> None:
    """Keep what the designer agent used: the run that follows has it among its agents, and a no says what it cost."""
    if not made.steps and not made.tokens_in:
        return
    if not found.spent:
        found.spent.append(AgentUsage(agent="designer"))
    found.spent[0].add(made, cost)


async def _designed(model_of_the_run: Any, model: Any, **given: Any) -> DesignResult:
    try:
        return await design(model, **given)
    finally:
        await close_connections(model, unless_used_by=model_of_the_run)


def _print_looks(console: Console, choice: Sequence[Direction], made: DesignResult, page: Path, today: Today) -> None:
    term.section(console, "What comes instead", f"{len(choice)} look{'' if len(choice) == 1 else 's'} to choose from")
    for number, look in enumerate(choice, 1):
        [(_, name), *rest] = look_rows(console, look, today if look.source == "own" else None)
        console.print(f"  [dim]{number:>2}[/]  {name}", highlight=False)
        term.fields(console, rest, indent=6)
    for line in made.said:
        console.print(f"  [dim]{escape(line)}[/]", highlight=False)
    if any(look.source == "own" and look.light.paper != today.page for look in choice):
        console.print("  [dim]The sample of your own look is drawn on a plain ground.[/]", highlight=False)
    if made.cost_usd:
        console.print(f"  [dim]Asking for them cost ${made.cost_usd:.4f}.[/]", highlight=False)
    term.fields(console, [("Samples", f"{escape(term.path(page))} [dim]open it in a browser[/]")])


def _guide(project: Path) -> str:
    """The file in which the project describes its design, as a path inside it; '' when there is none."""
    for folder in (project, project / "docs"):
        try:
            files = {file.name.lower(): file for file in folder.iterdir()}
        except OSError:
            continue
        for name in _GUIDES:
            file = files.get(name)
            # A link could lead the coding agent out of the project.
            if file is not None and file.is_file() and not file.is_symlink() and not folder.is_symlink():
                return file.relative_to(project).as_posix()
    return ""


# -- the contract ---------------------------------------------------------------------------------------------------------


def _opened_by(criterion: AcceptanceCriterion) -> str:
    steps = criterion.check.steps if criterion.check is not None else []
    return (steps[0].value if steps else "") or "/"


def _contract(ready: Ready, found: _Found, restyle: Restyle) -> Contract:
    """The checks of what stays, with what goes and what comes. In our own words: a page's name is in the checks alone."""
    many = len(restyle.pages)
    comes = "the app's own style" if restyle.style == "own" else "a new look"
    return Contract(
        id=ready.store.unique_id("deslop"),
        goal=f"Replace what looks generated on {many} page{'' if many == 1 else 's'} with {comes}, and keep what the pages do and say.",
        criteria=found.checks,
        restyle=restyle,
    )


def _approved(console: Console, ready: Ready, found: _Found, contract: Contract, *, yes: bool) -> Contract:
    """Show what is approved and ask. Without a person nothing is approved, unless ``--yes`` says so."""
    _print_contract(console, contract, found)
    ready.store.save(contract)
    kept_as = (
        f"`contexer deslop` starts again. This one is kept as a draft: `contexer run --contract {contract.id}` asks about it, "
        f"and `contexer contract remove {contract.id}` removes it."
    )
    try:
        while not yes:
            with term.waiting(console):
                kind, _ = _ask_approval(console, can_correct=False, question=APPROVE_QUESTION)
            if kind == "approve":
                break
            if kind == "reject":
                _stopped(console, found, "you answered no", kept_as)
            edited = _edit_contract(console, ready.store, contract.id)
            if edited is not None:
                contract = edited
                _print_contract(console, contract)
    except typer.Abort:
        console.print()
        _stopped(console, found, "you stopped at the question", kept_as, code=_CTRL_C)
    return record_approval(console, ready.store, contract, by=AUTOMATIC_APPROVAL if yes else None)


def _approved_as_json(contract: Contract, *, reviewed: bool) -> dict[str, Any]:
    """What was approved, for a tool: the list stands in the event before, and this one says how much of it goes and what comes."""
    restyle = contract.restyle
    assert restyle is not None
    return {
        "event": "approved",
        "contract": contract.id,
        "reviewed": reviewed,  # False: `--yes`, so nobody read it
        "style": restyle.style,
        "look": restyle.direction.name if restyle.style == "fresh" and restyle.direction is not None else "",
        "things": len(restyle.remove),
        "pages": len(restyle.pages),
    }


def _print_contract(console: Console, contract: Contract, found: _Found | None = None) -> None:
    """What goes in one line (the list stands above), what comes, and what has to stay.

    Without ``found`` the contract was edited: it may have another list than the one above, so its own is shown.
    """
    restyle = contract.restyle
    if restyle is not None and found is None:
        print_restyle(console, restyle)
    elif restyle is not None:
        many = len(restyle.remove)
        term.section(console, "What goes", f"{many} thing{'' if many == 1 else 's'} of the list above")
        print_look(console, restyle)
    count = len(contract.criteria)
    term.section(console, "What stays", f"{contract.id} · {count} check{'' if count == 1 else 's'}, passed on the app as it is now")
    named = {one.id: [part.target.describe() for part in one.check.expect if part.target is not None] for one in contract.criteria if one.check is not None}
    numbered(console, ((one.description, ", ".join(named.get(one.id, []))) for one in contract.criteria))
    dropped, errors = (found.dropped, found.errors) if found is not None else (0, {})
    for path, error in errors.items():
        term.note(console, "warn", f"{escape(path)} opens with an error already, so no check says that it opens without one{': ' if error else '.'}{escape(error)}")
    if dropped:
        console.print(
            f"  [dim]{dropped} name{' was' if dropped == 1 else 's were'} left out: not there when the app was opened a second time.[/]", highlight=False
        )
    also = ", and so are the fonts, the size of the headings, the corners and what the pages stand on" if restyle is not None and restyle.style == "own" else ""
    console.print(f"  [dim]The texts and the pictures of the pages are compared too{also}. What is not as it was is said at the end.[/]", highlight=False)
    console.print()
