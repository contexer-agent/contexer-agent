"""``contexer runs row`` and ``contexer runs compare``: what a run was sent and proved, and two sets of runs side by side.

The row is the one ``contexer bench --suite repair --rows`` writes for each of its runs
(:mod:`contexer.bench.measure`), read here from any run folder, so a run on a real repository goes in the
same file as the benchmark's. ``compare`` prints before, after and the difference, and exits 1 when the
difference may not be called a saving: a case proved fewer checks, or its checks cannot be compared.
"""

from __future__ import annotations

import re
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from contexer.cli import term
from contexer.cli.term import escape
from contexer.contract.store import CONTEXER_DIR
from contexer.evidence.rundir import RUNS_DIR

# A run is named as `contexer runs` lists it, never by a path.
_RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")


def row(
    ctx: typer.Context,
    run: str = typer.Argument(..., help="The run, as `contexer runs` lists it."),
    rows: Path | None = typer.Option(None, "--rows", help="Add the row to this file (JSON Lines) instead of printing it."),
    label: str | None = typer.Option(None, "--label", help="The name of what was measured, kept in the row (as `bench --label`)."),
    named: str | None = typer.Option(
        None, "--as", help="The case, as APP/NAME, when the same task is run again elsewhere (default: the project folder and the contract)."
    ),
    lean: bool | None = typer.Option(
        None, "--lean/--no-lean", help="Say whether the run's coding turns were lean, where the run folder no longer does."
    ),
    project_dir: Path | None = typer.Option(None, "--dir", "-d", help="Project directory.", file_okay=False),
) -> None:
    """One agent run as a row: checks proven, attempts, and the model calls and tokens of each actor."""
    from contexer.bench.measure import append_row, row_of

    console = Console()
    given = project_dir or (ctx.parent.params.get("project_dir") if ctx.parent else None) or Path(".")
    folder = Path(given).resolve() / CONTEXER_DIR / RUNS_DIR / run
    try:
        if not _RUN_ID.fullmatch(run):
            raise ValueError(run)
        found = row_of(folder)
    except ValueError:
        console.print(f"No agent run named {escape(run)} in this project. `contexer runs` lists them.")
        raise typer.Exit(code=1) from None
    update: dict[str, object] = {}
    if label is not None:
        update["configuration"] = label
    if named is not None:
        app, _, name = named.partition("/")
        if not app.strip() or not name.strip():
            raise typer.BadParameter("a case is named APP/NAME, as the benchmark names app/bug", param_hint="--as")
        update.update(app=app.strip(), bug=name.strip())
    if lean is not None and found.lean is None:
        update["lean"] = lean
    found = found.model_copy(update=update)
    if rows is None:
        typer.echo(found.model_dump_json(indent=2))
        return
    append_row(rows, found)
    console.print(f"[dim]Row of {escape(found.case)} added to {escape(str(rows))}[/]")


def compare(
    before: Path = typer.Argument(..., help="A file of rows (`bench --rows`, `runs row --rows`): the runs before the change."),
    after: Path = typer.Argument(..., help="The same cases after the change."),
    out: Path | None = typer.Option(None, "--out", help="Also write the tables and the verdict as Markdown."),
) -> None:
    """Two files of rows side by side: before, after and the difference. Exit 1 when fewer checks were proven."""
    from contexer.bench.measure import cell, proven_of, read_rows
    from contexer.bench.measure import compare as compare_rows

    console = Console()
    try:
        found = compare_rows(read_rows(before), read_rows(after))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    term.header(console, "runs compare", f"{term.path(before)} · {term.path(after)}")
    term.fields(console, [("Before", escape(found.before_label)), ("After", escape(found.after_label))])
    if found.lines:
        table = Table(box=None, header_style="dim", pad_edge=False)
        for column in ("who", "measure", "before", "after", "difference"):
            table.add_column(column, justify="left" if column in ("who", "measure") else "right", no_wrap=True)
        for line in found.lines:
            table.add_row(escape(line.who), line.name, cell(line.before), cell(line.after), line.words())
        console.print()
        console.print(table)
        cases = Table(box=None, header_style="dim", pad_edge=False)
        for column in ("case", "checks before", "checks after", "attempts", "fresh input before", "fresh input after"):
            cases.add_column(column, justify="left" if column == "case" else "right")
        for pair in found.pairs:
            was, now = pair.before, pair.after
            cases.add_row(
                escape(pair.name), proven_of(was), proven_of(now), f"{cell(was.attempts)} → {cell(now.attempts)}",
                cell(was.coder.input), cell(now.coder.input),
            )  # fmt: skip
        console.print()
        console.print(cases)
        console.print()
    for sentence in found.left_out():
        term.note(console, "info", escape(sentence))
    term.note(console, "pass" if found.saving else "fail", escape(found.verdict()))
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(found.markdown(), encoding="utf-8", newline="\n")
        console.print(f"[dim]Written to {escape(str(out))}[/]")
    raise typer.Exit(code=0 if found.saving else 1)
