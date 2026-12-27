"""How a restyle is shown: what goes from the pages, and the look that comes (``contract/restyle.py``).

It is approved together with the checks of its contract, so every place that prints those checks prints this too: a person
who approves a contract in ``contexer contract`` has to see the same as one who ran ``contexer deslop``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

import typer
from rich.console import Console
from rich.padding import Padding
from rich.table import Table

from contexer.cli import term
from contexer.cli.term import escape
from contexer.contract import Contract
from contexer.contract.restyle import Direction, Restyle, Today
from contexer.look.directions import read_on, wrong_with
from contexer.look.models import Finding
from contexer.look.values import px
from contexer.look.words import widths_said


def print_restyle(console: Console, restyle: Restyle) -> None:
    """The list a person approves, numbered, and the look. What the page says is dimmed under our own sentence."""
    many = len(restyle.remove)
    term.section(console, "What goes", f"{many} thing{'' if many == 1 else 's'}")
    numbered(console, ((_sentence(item.said, item.when), f"{item.path}: {item.seen}" if item.path else item.seen) for item in restyle.remove))
    print_look(console, restyle)


def refuse_a_bad_look(console: Console, contract: Contract, path: Path) -> None:
    """End the command when the look in a contract cannot be used. It is a file: a value in it may be one no code let through."""
    if contract.restyle is not None and (wrong := wrong_with(contract.restyle)):
        why = f"the look in this contract cannot be used: {'; '.join(wrong)}"
        term.error(console, "Not approved", why, f"set it right in {path}, or run `contexer deslop` again.", 2)
        raise typer.Exit(code=2)


def numbered(console: Console, rows: Iterable[tuple[str, str]]) -> None:
    """A numbered list: a sentence of ours, and dimmed under it what the page or the check calls it. A long one stays in its column."""
    table = Table.grid(padding=(0, 2, 0, 0))
    table.add_column(style="dim", justify="right", no_wrap=True, min_width=2)
    table.add_column(overflow="fold")
    for number, (said, seen) in enumerate(rows, 1):
        table.add_row(str(number), escape(said) + (f"\n[dim]{escape(seen)}[/]" if seen else ""))
    if table.row_count:
        console.print(Padding(table, (0, 0, 0, 2), expand=False))


def _sentence(said: str, when: str) -> str:
    whole = said.rstrip(".") + (f", {when}" if when and when not in said else "")
    return whole[:1].upper() + whole[1:]


def finding_said(finding: Finding, measured: Sequence[int]) -> str:
    """What was found, for a list a person takes numbers off: without the advice, and the widths only where they say something."""
    everywhere = not finding.widths or set(measured) <= set(finding.widths)
    return _sentence(finding.said or finding.rule.replace("-", " "), finding.when) + ("" if everywhere else f", at {widths_said(finding.widths)}")


def print_look(console: Console, restyle: Restyle) -> None:
    """The look that comes instead, in values a person can check against the sheet."""
    own = restyle.style == "own"
    term.section(console, "What comes instead", "the app's own style" if own else "a new look")
    rows = look_rows(console, restyle.direction, restyle.today) if restyle.direction is not None else []
    if restyle.wish:
        rows.append(("In your words", escape(restyle.wish)))
    if restyle.guide:
        rows.append(("Guide", f"{escape(restyle.guide)} [dim]the coding agent is told to read it[/]"))
    term.fields(console, rows)


def look_rows(console: Console, look: Direction, today: Today | None = None) -> list[tuple[str, str]]:
    """One look as ``key  value`` lines. The name and the idea may be a model's: shown as text, never as markup.

    ``today``: what the app has, for its own look. A page on a gradient has no colour, and none is shown as its own.
    """
    fonts = " and ".join(dict.fromkeys((look.heading_font, look.body_font)))
    corners = f"{look.radius} px" if look.radius else "square"
    light = look.light
    text, page, surface, accent = light.ink, light.paper, light.surface, light.accent
    if today is not None:
        page, surface = today.page, next(iter(today.panels), "")
        if len(sizes := sorted({one for one in map(px, today.corners[:4]) if one is not None})) > 1:
            corners = f"{', '.join(f'{one:g}' for one in sizes[:-1])} and {sizes[-1]:g} px"
        if not read_on(light, today):
            text, accent = next(iter(today.texts), ""), next(iter(today.accents), "")
    named = [(what, colour) for what, colour in (("text", text), ("page", page), ("surface", surface), ("accent", accent)) if colour]
    # The app's own has no name to be known by: its sentence says what it is.
    called = escape(look.idea) if look.source == "own" and look.idea else f"{escape(look.name)}{f' [dim]· {escape(look.idea)}[/]' if look.idea else ''}"
    return [
        ("Look", called),
        ("Colours", ", ".join(f"{what} {_swatch(console, colour)}{colour}" for what, colour in named)),
        ("Shape", escape(f"{fonts}, corners {corners}, {look.density} spacing")),
    ]


def _swatch(console: Console, colour: str) -> str:
    """The colour itself beside its number, where the terminal can show it. ``colour`` is ``#rrggbb``: the contract's type says so."""
    return f"[on {colour}]  [/] " if console.color_system in ("256", "truecolor") and not term.is_plain(console) else ""
