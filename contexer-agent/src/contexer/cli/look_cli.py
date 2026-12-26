"""``contexer look``: how pages look, measured in the browser, and what is new since a look kept earlier.

It opens pages and clicks nothing but the ``[auth]`` sign-in. It says what it measured and decides nothing: the exit
code is 0 whatever it found, and 3 when nothing could be measured. Only an approved check can fail (decision 0006).
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import typer
from pydantic import ValidationError
from rich.console import Console

from contexer.addresses import credential_values
from contexer.appserver import AppStartError, open_app
from contexer.browser.tools import sign_in_secrets
from contexer.cli import term
from contexer.cli.gate_cli import DirOption, UrlOption
from contexer.cli.live_server import settle_live_servers
from contexer.cli.live_site import refuse_two_hosts
from contexer.cli.term import escape
from contexer.config.project import ProjectConfigError, load_project_config
from contexer.contract import ContractStore
from contexer.evidence.rundir import RunDir, write_whole
from contexer.gate.session import VerificationSession
from contexer.look.compare import findings
from contexer.look.measure import LookMeter, measure_pages
from contexer.look.models import Finding, Looks
from contexer.look.words import explain, headline, most_used, seen, widths_said
from contexer.verification.access import pages_of
from contexer.verification.checks import DEV_SERVER_TIMEOUT_SCALE, masking

NARROWEST, WIDEST = 240, 3840
# With no page named: the first page and the ones the approved checks open, and no more than this many.
MAX_PAGES = 12
_DRIVE = re.compile(r"[A-Za-z]:[\\/]")
_SHOWN = 20
_STYLE = (("colour", "Colours", 8), ("font", "Fonts", 3), ("size", "Text sizes", 8), ("radius", "Corners", 5), ("shadow", "Shadows", 3))


def look(
    pages: list[str] = typer.Argument(None, help="Pages of the app, such as settings. Default: / and the pages the approved checks open."),
    project_dir: Path = DirOption,
    url: str | None = UrlOption,
    width: list[int] = typer.Option([], "--width", "-w", help="Screen width in px (repeatable). Default: 375, 768 and 1280."),
    save: Path | None = typer.Option(None, "--save", help="Keep what was measured in this file, to compare a later look with.", dir_okay=False),
    against: Path | None = typer.Option(None, "--against", help="Say only what is new since the look kept in this file.", dir_okay=False),
    json_output: bool = typer.Option(False, "--json", help="Print what was found as JSON to stdout."),
) -> None:
    """Measure how pages look at phone, tablet and desktop width: what is broken, what looks generated, what is new."""
    if any(not NARROWEST <= w <= WIDEST for w in width):
        raise typer.BadParameter(f"--width is a screen width from {NARROWEST} to {WIDEST} px")
    asked = [_page(page) for page in pages or []]
    console = Console(stderr=json_output)
    refuse_two_hosts(console, url)
    project = project_dir.resolve()
    try:
        settings = load_project_config(project).look
        before = _read(against) if against else None
        if save and save.exists():
            _read(save)  # a look is written over a look, never over another file of the person's
    except (ProjectConfigError, _NotALook) as exc:
        term.error(console, "Not measured", str(exc), "correct the file or name another one, then run this again.", 3)
        raise typer.Exit(code=3) from exc
    widths = list(dict.fromkeys(width)) or (before.widths if before else list(settings.widths))

    term.header(console, "look", project.name)
    settle_live_servers(console, project, url, ask=False)  # it only opens pages
    run, after, address = asyncio.run(_measure(project, url, asked or _known_pages(project), widths, console))
    write_whole(run.path / "look.json", after.model_dump_json(indent=1))
    if not any(seen_as.pages and not seen_as.missing for seen_as in after.looks):
        gone = "the app answers that it has no such page" if any(seen_as.missing for seen_as in after.looks) else "no page could be opened"
        why = after.why or next((seen_as.problem for seen_as in after.looks if seen_as.problem), "") or gone
        term.error(console, "Not measured", why, "`contexer doctor` starts the app and says what is missing.", 3)
        raise typer.Exit(code=3)

    found = findings(before, after, allow=settings.allow)
    if save:
        save.parent.mkdir(parents=True, exist_ok=True)
        write_whole(save, after.model_dump_json(indent=1))
    if json_output:
        # In ASCII: a path is text of the page, and a terminal obeys some of what is beyond it.
        sys.stdout.write(json.dumps(_as_json(run, after, found), indent=2) + "\n")
        return
    term.fields(
        console,
        [("App", escape(address)), ("Pages", escape(", ".join(dict.fromkeys(seen_as.path for seen_as in after.looks)))), ("Widths", widths_said(after.widths))],
    )
    _render(console, after, found, against)
    rows = [("Pictures", escape(term.path(run.path / "look")))]
    if save:
        rows.append(("Kept", f"{escape(term.path(save))} [dim]compare a later look with it: contexer look --against {escape(term.path(save))}[/]"))
    elif not against:
        rows.append(("Next", "contexer look --save before.json [dim]before a change, then --against before.json after it[/]"))
    console.print()
    term.fields(console, rows)


async def _measure(project: Path, url: str | None, pages: Sequence[str], widths: Sequence[int], console: Console) -> tuple[RunDir, Looks, str]:
    """Open the app and measure ``pages``, signed in when the project says how. The run folder, the looks, the address."""
    run = RunDir.create(project)
    session = VerificationSession(project, run)
    meter = LookMeter(run.path, widths)
    address = ""

    def status(message: str) -> None:
        console.print(f"  [dim]{escape(message)}[/]")

    try:
        if session.routes_error is not None:  # a request it should have answered would go out
            return run, meter.result(session.routes_error), address
        with open_app(project, url, log_path=run.server_log, on_status=status) as app:
            address = f"{app.shown_url} ({app.kind})"
            state = await session.signed_in_state(app)
            if session.sign_in_error is not None:  # the signed-out site is another site than the one asked about
                return run, meter.result(session.sign_in_failure(app)), address
            # A page may show the account it is signed in with.
            secrets = [*sign_in_secrets(session.auth), *credential_values(app.url)]
            with masking(secrets), console.status("[dim]Measuring the pages in Chromium...[/dim]"):
                await measure_pages(
                    app.url,
                    pages,
                    meter,
                    storage_state=state,
                    routes=session.routes,
                    timeout_scale=DEV_SERVER_TIMEOUT_SCALE if app.kind == "dev" else 1.0,
                )
    except AppStartError as exc:
        return run, meter.result(str(exc)), address
    return run, meter.result(), address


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
            f"{asked!r} is a folder, not a path of the app. Git Bash turns /settings into one: write settings, without the slash"
        )
    return asked if asked.startswith("/") else f"/{asked}"


def _known_pages(project: Path) -> list[str]:
    """The first page, and the pages the approved checks open, but for those of a check that runs signed out."""
    checks = [c.check for contract in ContractStore(project).list() if contract.status == "approved" for c in contract.criteria]
    return list(dict.fromkeys(["/", *pages_of(checks)]))[:MAX_PAGES]


def _render(console: Console, after: Looks, found: Sequence[Finding], against: Path | None) -> None:
    if against:
        new = [finding for finding in found if finding.origin == "new"]
        unknown = [finding for finding in found if finding.origin != "new"]
        clear = f"Nothing that {escape(against.name)} knows to be new." if unknown else "Nothing new."
        _render_found(console, f"New since {against.name}", new, clear)
        if unknown:
            _render_found(console, "Not known", unknown, "")
            console.print(f"  [dim]{escape(against.name)} does not say how these looked: the page or its state is not in it.[/]", highlight=False)
    else:
        _render_found(console, "What was measured", found, "Nothing stands out.")
    for seen_as in after.looks:
        if seen_as.missing:
            term.note(console, "warn", f"{escape(seen_as.path)} is not there: the app answers that it has no such page")
        elif seen_as.problem:
            how = "not measured in full" if seen_as.pages else "not measured"
            term.note(console, "warn", f"{escape(seen_as.path)} was {how}: {escape(seen_as.problem)}")
    if not against:
        term.section(console, "How the app looks today")
        term.fields(console, [(title, escape(", ".join(most_used(after, prop, limit)))) for prop, title, limit in _STYLE])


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


def _as_json(run: RunDir, after: Looks, found: Sequence[Finding]) -> dict[str, Any]:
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
            }
            for seen_as in after.looks
        ],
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
