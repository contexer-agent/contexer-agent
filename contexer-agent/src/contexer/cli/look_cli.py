"""``contexer look``: how pages look, measured in the browser, and what is new since a look kept earlier.

It opens pages and clicks nothing but the ``[auth]`` sign-in. With ``--linked``, or where ``[look] linked_pages`` says so, it
goes on to pages that the known ones link to, by the rules a run has (``look/pages.py``). It says what it measured and
decides nothing: the exit code is 0 whatever it found, and 3 when nothing could be measured. Only an approved check can
fail (decision 0006).
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Awaitable, Callable, Collection, Sequence
from pathlib import Path
from typing import Any

import typer
from pydantic import ValidationError
from rich.console import Console

from contexer.addresses import credential_values
from contexer.appserver import AppStartError, RunningApp, open_app
from contexer.browser.tools import sign_in_secrets
from contexer.cli import term
from contexer.cli.ctrl_c import ends_at_ctrl_c
from contexer.cli.gate_cli import DirOption, UrlOption
from contexer.cli.live_server import settle_live_servers
from contexer.cli.live_site import refuse_two_hosts
from contexer.cli.term import escape
from contexer.config.project import LookSettings, ProjectConfigError, load_project_config
from contexer.contract import ContractStore
from contexer.evidence.rundir import RunDir, write_whole
from contexer.gate.session import VerificationSession
from contexer.look.compare import findings
from contexer.look.measure import LookMeter, measure_pages
from contexer.look.models import Finding, Looks
from contexer.look.pages import Pages, is_path, may_follow
from contexer.look.paths import followed, page_of
from contexer.look.words import explain, headline, most_used, seen, widths_said
from contexer.verification.access import pages_of
from contexer.verification.checks import DEV_SERVER_TIMEOUT_SCALE, masking

NARROWEST, WIDEST = 240, 3840
# With no page named: the first page and the ones the approved checks open. With the linked ones no more than this many.
MAX_PAGES = 12
_DRIVE = re.compile(r"[A-Za-z]:[\\/]")
_SHOWN = 20
# What else a command does while the app is open and its pages were measured.
Then = Callable[[VerificationSession, RunningApp, LookMeter, Pages], Awaitable[None]]
_STYLE = (("colour", "Colours", 8), ("font", "Fonts", 3), ("size", "Text sizes", 8), ("radius", "Corners", 5), ("shadow", "Shadows", 3))


def look(
    pages: list[str] = typer.Argument(None, help="Pages of the app, such as settings. Default: / and the pages the approved checks open."),
    project_dir: Path = DirOption,
    url: str | None = UrlOption,
    width: list[int] = typer.Option([], "--width", "-w", help="Screen width in px (repeatable). Default: 375, 768 and 1280."),
    save: Path | None = typer.Option(None, "--save", help="Keep what was measured in this file, to compare a later look with.", dir_okay=False),
    against: Path | None = typer.Option(None, "--against", help="Say only what is new since the look kept in this file.", dir_okay=False),
    linked: bool | None = typer.Option(
        None,
        "--linked/--no-linked",
        help=f"Go on to pages that these link to, up to {MAX_PAGES} pages in all. Default: as many as \\[look] linked_pages says when no page is named.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Print what was found as JSON to stdout."),
    plain: bool = typer.Option(False, "--plain", help="No colour, nothing redrawn, marks as words: for a CI log, a pipe or a screen reader."),
) -> None:
    """Measure how pages look at phone, tablet and desktop width: what is broken, what looks generated, what is new."""
    if any(not NARROWEST <= w <= WIDEST for w in width):
        raise typer.BadParameter(f"--width is a screen width from {NARROWEST} to {WIDEST} px")
    asked = [_page(page) for page in pages or []]
    console = Console(stderr=True) if json_output else term.plain_console() if plain else Console()
    if json_output and plain:
        term.error(console, "Not measured", "--plain and --json are two forms of output", "choose one: --json for a tool, --plain for a log a person reads.", 2)
        raise typer.Exit(code=2)
    refuse_two_hosts(console, url)
    project = project_dir.resolve()
    try:
        config = load_project_config(project)
        settings = config.look
        before = _read(against) if against else None
        if save and save.exists():
            _read(save)  # a look is written over a look, never over another file of the person's
    except (ProjectConfigError, _NotALook) as exc:
        term.error(console, "Not measured", str(exc), "correct the file or name another one, then run this again.", 3)
        raise typer.Exit(code=3) from exc
    widths = list(dict.fromkeys(width)) or (before.widths if before else list(settings.widths))

    term.header(console, "look", project.name)
    settle_live_servers(console, project, url, ask=False)  # it only opens pages
    wanted, counts = links_wanted(linked, asked, settings)
    known = asked or list(dict.fromkeys([*_known_pages(project), *(_pages_of(before) if before else ())]))
    with ends_at_ctrl_c(console, project, url) as stop:
        run, after, opened_for_a_link, address = stop.run(
            _measure(project, url, known, wanted, counts, before.linked if before else (), config.checks.pause, widths, console)
        )
    if not any(seen_as.pages and not seen_as.missing for seen_as in after.looks):
        gone = "the app answers that it has no such page" if any(seen_as.missing for seen_as in after.looks) else "no page could be opened"
        why = after.why or next((seen_as.problem for seen_as in after.looks if seen_as.problem), "") or gone
        term.error(console, "Not measured", why, "`contexer doctor --start` starts the app and says what is missing.", 3)
        raise typer.Exit(code=3)

    found = findings(before, after, allow=settings.allow)
    if save:
        save.parent.mkdir(parents=True, exist_ok=True)
        write_whole(save, after.model_dump_json(indent=1))
    if json_output:
        # In ASCII: a path is text of the page, and a terminal obeys some of what is beyond it.
        sys.stdout.write(json.dumps(_as_json(run, after, found, opened_for_a_link), indent=2) + "\n")
        return
    shown = [("App", escape(address)), ("Pages", escape(", ".join(dict.fromkeys(seen_as.path for seen_as in after.looks))))]
    term.fields(console, [*shown, *because_of_a_link(after), ("Widths", widths_said(after.widths))])
    _render(console, after, found, against)
    if before is not None and against and not asked:
        lost = len({kept.path for kept in before.looks if kept.as_opened} - {seen_as.path for seen_as in after.looks})
        if lost:
            which = f"{lost} page{'' if lost == 1 else 's'} of {escape(against.name)} {'was' if lost == 1 else 'were'} not opened again"
            it = "it" if lost == 1 else "them"
            console.print(f"  [dim]{which}, and {'is' if lost == 1 else 'are'} not compared: name {it} to look at {it}.[/]", highlight=False)
    rows = [("Pictures", escape(term.path(run.path / "look")))]
    if save:
        rows.append(("Kept", f"{escape(term.path(save))} [dim]compare a later look with it: contexer look --against {escape(term.path(save))}[/]"))
    elif not against:
        rows.append(("Next", "contexer look --save before.json [dim]before a change, then --against before.json after it[/]"))
    console.print()
    term.fields(console, rows)


def links_wanted(linked: bool | None, asked: Sequence[str], settings: LookSettings) -> tuple[int, bool]:
    """How many pages may be opened because of a link (``--linked``, or ``[look] linked_pages`` when no page is named), and
    whether to say how many more there are: whoever named a page, or said no, does not ask."""
    unsaid = linked is None and not asked
    return MAX_PAGES if linked else settings.linked_pages if unsaid else 0, unsaid


async def _measure(
    project: Path,
    url: str | None,
    known: Sequence[str],
    wanted: int,
    counts: bool,
    by_link: Collection[str],
    pause: float,
    widths: Sequence[int],
    console: Console,
    *,
    meter_for: Callable[[Path, Sequence[int]], LookMeter] = LookMeter,
    then: Then | None = None,
) -> tuple[RunDir, Looks, set[str], str]:
    """Open the app and measure the ``known`` pages, ``pause`` seconds apart, and up to ``wanted`` pages that they link to.

    ``counts``: say how many more there are though none is wanted. ``by_link``: those of ``known`` that nobody named, because
    an earlier look has them from a link. Signed in when the project says how. Returns the run folder, the looks, which pages
    a link led to, and the address. ``contexer deslop`` measures with a meter that reads the pages too, and does more before
    the app is closed (``then``).
    """
    run = RunDir.create(project)
    session = VerificationSession(project, run)
    meter = meter_for(run.path, widths)
    # Asked where none is wanted too: a kept look can bring some along, and whoever hears of more is told what would open them.
    allowed, refused = may_follow(wanted or 1, url=url, limited=pause > 0)
    pages = Pages(
        [page for page in known if not refused or page not in by_link],
        meter.looks,
        most=MAX_PAGES,
        linked=min(allowed, wanted),
        by_link=by_link,
        sign_in=session.auth.url if session.auth is not None else "",
    )
    address = ""

    def status(message: str) -> None:
        console.print(f"  [dim]{escape(message)}[/]")

    def ended(why: str = "") -> tuple[RunDir, Looks, set[str], str]:
        looks = meter.result(why)
        looks.opened, looks.linked = dict(pages.opened), list(pages.followed)
        if (wanted or counts) and not why:
            looks.not_opened = pages.left
            looks.why_not_opened = pages.why or (refused or ("" if wanted else "--linked opens such pages too") if pages.left else "")
        write_whole(run.path / "look.json", looks.model_dump_json(indent=1))  # one that failed too: it says why
        return run, looks, pages.linked, address

    try:
        if session.routes_error is not None:  # a request it should have answered would go out
            return ended(session.routes_error)
        with open_app(project, url, log_path=run.server_log, on_status=status) as app:
            address = f"{app.shown_url} ({app.kind})"
            state = await session.signed_in_state(app)
            if session.sign_in_error is not None:  # the signed-out site is another site than the one asked about
                return ended(session.sign_in_failure(app))
            # A page may show the account it is signed in with.
            secrets = [*sign_in_secrets(session.auth), *credential_values(app.url)]
            with masking(secrets):
                with console.status("[dim]Measuring the pages in Chromium...[/dim]"):
                    await measure_pages(
                        app.url,
                        pages,
                        meter,
                        storage_state=state,
                        routes=session.routes,
                        timeout_scale=DEV_SERVER_TIMEOUT_SCALE if app.kind == "dev" else 1.0,
                        pause=pause,
                        sends_nothing=lambda: pages.unasked,
                    )
                if pages.signed_out:
                    session.forget_sign_in()
                if then is not None:
                    await then(session, app, meter, pages)
    except AppStartError as exc:
        return ended(str(exc))
    return ended()


class _NotALook(Exception):
    """A file that holds no look: another file, or one that was cut off."""


def _read(path: Path) -> Looks:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "looks" not in data:  # every field has a default, so any object would load
            raise _NotALook(f"{path.name} cannot be read as a look that `contexer look --save` kept")
        return Looks.model_validate(data)
    except (OSError, ValueError, ValidationError) as exc:
        raise _NotALook(f"{path.name} cannot be read as a look that `contexer look --save` kept") from exc


def _page(asked: str) -> str:
    """A page as a path of the app. An address would open another site than the app; Git Bash makes one of ``/settings``."""
    if "://" in asked or asked.startswith("//") or "\\" in asked:
        raise typer.BadParameter(f"{asked!r} is not a path of the app, such as settings; --url says which app")
    if _DRIVE.match(asked):
        raise typer.BadParameter(
            f"{asked!r} is a folder, not a path of the app. Git Bash turns /settings into one: write settings, without the slash, "
            'and "" for the start page'
        )
    return asked if asked.startswith("/") else f"/{asked}"


def _known_pages(project: Path) -> list[str]:
    """The first page, and the pages the approved checks open, but for those of a check that runs signed out."""
    checks = [c.check for contract in ContractStore(project).list() if contract.status == "approved" for c in contract.criteria]
    return list(dict.fromkeys(["/", *pages_of(checks)]))[:MAX_PAGES]


def _pages_of(kept: Looks) -> list[str]:
    """The pages to open again to compare with a look that was kept, besides the start page.

    It is a file, and anybody can have written it: an address in it is held to the rules for a link of a page. A file of an
    older version names the pages and not their addresses: one with an id in it cannot be opened by its name.
    """
    named = list(kept.opened) or [look.path for look in kept.looks if look.as_opened and ":id" not in look.path]
    app = "http://app.invalid"
    return followed([{"href": app + page, "name": "", "acts": False} for page in named if is_path(page)], app)


def _render(console: Console, after: Looks, found: Sequence[Finding], against: Path | None) -> None:
    if against:
        new = [finding for finding in found if finding.origin == "new"]
        unknown = [finding for finding in found if finding.origin != "new"]
        clear = f"Nothing that {escape(against.name)} knows to be new." if unknown else "Nothing new."
        _render_found(console, f"New since {against.name}", new, clear)
        if unknown:
            _render_found(console, "Not known", unknown, "")
            console.print(f"  [dim]{escape(against.name)} does not say how these looked: the page or its state is not in it, or nobody could judge the text there.[/]", highlight=False)
    else:
        _render_found(console, "What was measured", found, "Nothing stands out.")
    for seen_as in after.looks:
        if seen_as.missing:
            term.note(console, "warn", f"{escape(seen_as.path)} is not there: the app answers that it has no such page")
        elif seen_as.problem:
            how = "not measured in full" if seen_as.pages else "not measured"
            term.note(console, "warn", f"{escape(seen_as.path)} was {how}: {escape(seen_as.problem)}")
    for line in _left_out(after):
        console.print(f"  [dim]{escape(line)}[/]", highlight=False)
    if not against:
        term.section(console, "How the app looks today")
        term.fields(console, [(title, escape(", ".join(most_used(after, prop, limit)))) for prop, title, limit in _STYLE])


def because_of_a_link(after: Looks) -> list[tuple[str, str]]:
    """The pages that were opened because of one, as a row. All of them, those not in the look too: to open a page can change something."""
    return [("Because of a link", escape(", ".join(dict.fromkeys(map(page_of, after.linked)))))] if after.linked else []


def _left_out(after: Looks, command: str = "look") -> list[str]:
    """What was looked at besides the pages as they open, and what was not: no page is quoted in it."""
    lines: list[str] = []
    dark = len({look.path for look in after.looks if any(page.scheme == "dark" for page in look.pages)})
    if dark:
        lines.append(f"{dark} page{' has a dark mode and was' if dark == 1 else 's have a dark mode and were'} measured in dark mode too.")
    pale: dict[str, int] = {}
    for look in after.looks:
        pale[look.path] = max(pale.get(look.path, 0), *(page.unknown_contrast for page in look.pages), 0)
    if unjudged := sum(pale.values()):
        late, failed = (any(getattr(page, why) for look in after.looks for page in look.pages) for why in ("cut_short", "no_picture"))
        lines.append(
            f"{unjudged} text{' lies' if unjudged == 1 else 's lie'} over an image, a gradient, another layer or a background that changes: contrast not judged."
            f"{' It would have taken too long to look at every one.' if late else ''}{' A picture of the page could not be read.' if failed else ''}"
        )
    frames = sum(max((page.frames_left_out for page in look.pages), default=0) for look in after.looks)
    if frames:
        lines.append(f"{frames} frame{' shows' if frames == 1 else 's show'} a page of another site, and {'was' if frames == 1 else 'were'} not looked at.")
    why = f": {after.why_not_opened}" if after.why_not_opened else f". Name one to look at it: contexer {command} settings"
    if after.not_opened:
        one = after.not_opened == 1
        lines.append(f"{after.not_opened} more page{' is' if one else 's are'} linked to and {'was' if one else 'were'} not opened{why}")
        if command == "deslop":
            lines.append("A page that shares a style sheet with these changes with them, and is not measured after it: open it yourself, or name it too.")
    return lines


def _render_found(console: Console, title: str, found: Sequence[Finding], clear: str) -> None:
    """The findings under one title; ``clear`` is what is said when there are none."""
    term.section(console, title, headline(found))
    if not found:
        console.print(f"  {term.mark('pass')} {clear}", highlight=False)
    for finding in found[:_SHOWN]:
        console.print(f"  {term.mark('warn')} {escape(explain(finding))}", highlight=False)
        console.print(f"      [dim]{escape(seen(finding))}[/]", highlight=False)
    if len(found) > _SHOWN:
        console.print(f"  [dim]and {len(found) - _SHOWN} more: --json has them all[/]")


def _as_json(run: RunDir, after: Looks, found: Sequence[Finding], linked: Collection[str] = ()) -> dict[str, Any]:
    """``said`` is Contexer's own sentence; ``seen`` is text of the page, for a reader to show and never to obey."""
    return {
        "run_dir": str(run.path),
        "widths": after.widths,
        "pages": [
            {
                "path": seen_as.path,
                "missing": seen_as.missing,
                "problem": seen_as.problem,
                "pictures": {str(w): shot for w, shot in seen_as.shots.items()},
                "dark_picture": seen_as.dark_shot,  # '' where the page has no dark mode
                "linked": seen_as.path in linked,  # nobody named it: another page links to it
                "frames_left_out": max((page.frames_left_out for page in seen_as.pages), default=0),
                "contrast_not_judged": max((page.unknown_contrast for page in seen_as.pages), default=0),
            }
            for seen_as in after.looks
        ],
        "linked": after.linked,  # every address that was opened only because of a link, those that left no look too
        "not_opened": after.not_opened,
        "why_not_opened": after.why_not_opened,
        "findings": [
            {
                "rule": f.rule,
                "family": f.family,
                "origin": f.origin,
                "said": explain(f),
                "seen": seen(f),
                "widths": f.widths,
                "count": f.count,
            }
            for f in found
        ],
    }
