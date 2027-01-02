"""``contexer runs``: what was verified or built here, newest first, with links to the evidence.

``contexer restore`` puts the files back to a snapshot one of those runs took.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import stat
import statistics
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import typer
from pydantic import BaseModel, Field
from rich.console import Console
from rich.padding import Padding
from rich.pager import Pager, SystemPager
from rich.table import Table
from rich.text import Text

from contexer.checkpoint import MEANWHILE, PartlyRestored, ShadowRepo, SnapshotError
from contexer.checkpoint.kept import KeptSecrets, every_copy
from contexer.checkpoint.lock import RunLocked, run_lock, who_works
from contexer.checkpoint.outside import named, written_since
from contexer.cli import measure_cli as _measure
from contexer.cli import term
from contexer.cli.term import escape
from contexer.cli.test_cli import is_interactive
from contexer.cli.usage import PARTS, add_up, phase_words, sum_words, turns_words
from contexer.contract import runrecord
from contexer.contract.reading import said_of_run
from contexer.contract.store import CONTEXER_DIR
from contexer.crew.transcript import read_transcript
from contexer.evidence.rundir import RUNS_DIR, TRACE_FILE

_STYLE = {
    "pass": "green",
    "succeeded": "green",
    "fail": "red",
    "failed_checks": "red",
    "error": "red",
    "agent_error": "red",
    "app_error": "red",
    "internal_error": "red",
    "tampered": "red",
}


STOPPED = "stopped"  # how a run that wrote no outcome is listed; no run.json says it


# `contexer runs` lists, as it always did; `contexer runs prune` is its one sub-command.
runs_app = typer.Typer(invoke_without_command=True)


@runs_app.callback()
def runs(
    ctx: typer.Context,
    project_dir: Path = typer.Option(Path("."), "--dir", "-d", help="Project directory.", file_okay=False),
    limit: int = typer.Option(15, "--limit", "-n", min=1, help="How many runs to show."),
    stats: bool = typer.Option(False, "--stats", help="How the agent runs in this project ended, and what they cost."),
    by: str | None = typer.Option(None, "--by", help="With --stats: also a row per model Contexer's agents called (`--by model`)."),
    as_json: bool = typer.Option(False, "--json", help="Print JSON and nothing else: the list, or with --stats the numbers."),
) -> None:
    """List recent verifications and agent runs with their outcome and report path."""
    if ctx.invoked_subcommand is not None:
        return
    if by not in (None, "model"):
        raise typer.BadParameter("the one grouping is `model`", param_hint="--by")
    console = Console()
    if stats or by:
        found = run_stats(project_dir.resolve())
        if as_json:
            typer.echo(found.model_dump_json(indent=2))
        else:
            _print_stats(console, found, by_model=by == "model")
        return
    root = project_dir.resolve() / CONTEXER_DIR / RUNS_DIR
    rows = [row for row in (_summarise(d) or _no_outcome(d) for d in sorted(root.glob("*"), reverse=True) if d.is_dir()) if row]
    _say_how_to_go_on(rows[:limit], project_dir.resolve())
    if as_json:
        typer.echo(json.dumps(rows[:limit], indent=2))
        return
    if not rows:
        console.print("[dim]No runs yet. Try:[/] contexer verify --all")
        return
    shown = rows[:limit]
    table = _runs_table(shown, project_dir.resolve(), with_report=True)
    if console.measure(table, options=console.options.update_width(100_000)).maximum > console.width:
        # A path folded into a column of a few letters cannot be copied. Every report is in the same place.
        console.print(_runs_table(shown, project_dir.resolve(), with_report=False))
        console.print(f"[dim]Each run's report is {CONTEXER_DIR}/{RUNS_DIR}/<run>/report.html in the project.[/]")
        return
    console.print(table)


def _runs_table(rows: list[dict[str, Any]], project: Path, *, with_report: bool) -> Table:
    """The list of runs. The run id is what `runs show`, `restore` and `run --resume` ask for: never shortened."""
    table = Table(box=None, header_style="dim", pad_edge=False)
    table.add_column("run", no_wrap=True, min_width=max(len(row["run_id"]) for row in rows))
    for column in ("kind", "outcome", "checks"):
        table.add_column(column, no_wrap=True)
    table.add_column("detail", overflow="fold")  # the one column that wraps
    if with_report:
        table.add_column("report", no_wrap=True)
    for row in rows:
        first = str(row.get("first_line") or "")  # what the run's last screen said in place of "Succeeded"
        style = "yellow" if first else _STYLE.get(row["outcome"], "yellow")
        detail = " · ".join(part for part in (first, row["detail"]) if part)
        cells = [escape(row["run_id"]), escape(row["kind"]), f"[{style}]{escape(row['outcome'])}[/]", escape(row["checks"]), escape(detail)]
        table.add_row(*cells, *([escape(_from_project(row["report"], project))] if with_report else []))
    return table


def _from_project(path: str, project: Path) -> str:
    """A report's path as `verify` prints it: from the project, ``.contexer/runs/<run>/report.html``."""
    if not path:
        return ""
    try:
        return Path(path).relative_to(project).as_posix()
    except ValueError:
        return path


class ModelStats(BaseModel):
    """What one model did for Contexer's own agents, added up from the runs' ``trace.jsonl``.

    A run counts under every model its agents called. The coding agent's model is not here: the trace
    records Contexer's calls, not the coding agent's.
    """

    provider: str = ""
    model: str = ""
    runs: int = 0
    succeeded: int = 0
    proven_rate: float = 0.0
    attempts_per_success: float | None = None
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    # The part of tokens_in read from the provider's cache. A call that does not say adds nothing.
    tokens_cached: int = 0
    # None: no call of this model has a known cost. Never 0 for "not known".
    cost_usd: float | None = None
    cost_estimated: bool = False
    calls_without_cost: int = 0
    # What the model cost in all its runs, over the runs that were proven.
    cost_per_success: float | None = None
    tool_calls: int = 0
    tool_failed: int = 0
    tool_repaired: int = 0
    tool_error_rate: float | None = None
    tool_repair_rate: float | None = None


class RunStats(BaseModel):
    """What the agent runs kept in a project's ``.contexer/runs`` add up to. Read from files; nothing is sent anywhere."""

    runs: int = 0
    succeeded: int = 0
    first_try: int = 0
    endings: dict[str, int] = Field(default_factory=dict)
    attempts_per_success: float = 0.0
    # The coding agent's spend plus what Contexer's own agents cost, where that is known.
    cost_usd: float = 0.0
    # None when no run was proven, or when a run's cost is not known: the sum is then too low to divide.
    cost_per_success: float | None = None
    spent_without_proof: float = 0.0
    # Runs where the coding agent's cost, or the cost of Contexer's agents, is not known. They add nothing to the sums.
    runs_with_unknown_cost: int = 0
    runs_with_high_note: int = 0
    median_seconds: float = 0.0
    # What Contexer's own agents used, from the agents of each run.json. tokens_cached is the part of tokens_in
    # read from a provider's cache; a run.json from before that was recorded adds nothing to it.
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    # What the coding agent's turns used, from the attempts of each run.json (issue 241). coder_usage: the parts
    # added up where a turn says them, named as run.json names them (there cache_read is beside input, not part
    # of it); empty when no turn does. coder_tokens: every token of every turn that said any. The last: turns
    # that said a total and no parts (a run.json from before the parts were recorded).
    coder_usage: dict[str, int] = Field(default_factory=dict)
    coder_tokens: int = 0
    coder_turns_without_parts: int = 0
    by_model: list[ModelStats] = Field(default_factory=list)
    # Runs with no model call in a trace: from before 2026-11-26, with no model, or with a trace that cannot be read.
    runs_without_model_calls: int = 0


def run_stats(project: Path) -> RunStats:
    """Outcome numbers for every agent run (``run.json``) in the project. Verifications alone are not counted."""
    folders = [(d, data) for d in sorted((project / CONTEXER_DIR / RUNS_DIR).glob("*")) if d.is_dir() and (data := _load(d / "run.json"))]
    found = [data for _, data in folders]
    stats = RunStats(runs=len(found))
    if not found:
        return stats
    stats.by_model, stats.runs_without_model_calls = _by_model(folders)
    proven = [r for r in found if r.get("terminal") == "succeeded"]
    stats.succeeded = len(proven)
    for run in found:
        ending = str(run.get("terminal") or "unknown")
        stats.endings[ending] = stats.endings.get(ending, 0) + 1
    stats.endings = dict(sorted(stats.endings.items(), key=lambda item: (-item[1], item[0])))
    stats.first_try = sum(1 for r in proven if len(r.get("attempts") or []) == 1)
    if proven:
        stats.attempts_per_success = round(sum(len(r.get("attempts") or []) for r in proven) / len(proven), 2)

    def spent(run: dict[str, Any]) -> float:
        return float(run.get("cost_usd") or 0.0) + float(run.get("crew_cost_usd") or 0.0)

    stats.cost_usd = round(sum(spent(r) for r in found), 2)
    stats.runs_with_unknown_cost = sum(1 for r in found if _cost_unknown(r))
    stats.cost_per_success = round(stats.cost_usd / len(proven), 2) if proven and not stats.runs_with_unknown_cost else None
    stats.spent_without_proof = round(sum(spent(r) for r in found if r.get("terminal") != "succeeded"), 2)
    stats.runs_with_high_note = sum(1 for r in found if any(n.get("severity") == "high" for n in r.get("review") or []))
    stats.median_seconds = float(statistics.median(float(r.get("duration_seconds") or 0.0) for r in found))
    agents = [row for r in found for row in r.get("agents") or [] if isinstance(row, dict)]
    stats.tokens_in, stats.tokens_out, stats.tokens_cached = (
        sum(int(row.get(key) or 0) for row in agents) for key in ("tokens_in", "tokens_out", "tokens_cached")
    )
    turns = [_turn_used(row) for r in found for row in r.get("attempts") or [] if isinstance(row, dict)]
    stats.coder_usage, stats.coder_tokens, stats.coder_turns_without_parts, _ = add_up(turns)
    return stats


def _turn_used(attempt: dict[str, Any]) -> tuple[Any, Any]:
    """An attempt's coding turn as run.json holds it: its usage (absent before issue 241) and its total."""
    turn = attempt.get("agent")
    return (turn.get("usage"), turn.get("tokens")) if isinstance(turn, dict) else (None, None)


def _cost_unknown(run: dict[str, Any]) -> bool:
    """Whether part of what a run cost is not known: the coding agent's turn, or Contexer's agents when any ran."""
    agents = [row for row in run.get("agents") or [] if isinstance(row, dict)]
    if run.get("cost_usd", 0.0) is None or (agents and run.get("crew_cost_usd") is None):
        return True
    # The run's sum leaves out an agent whose cost is null.
    return any("cost_usd" in row and row["cost_usd"] is None for row in agents)


def _by_model(folders: list[tuple[Path, dict[str, Any]]]) -> tuple[list[ModelStats], int]:
    """A row per model, most runs first, and how many runs have no model call in a trace.

    A tool call line names its agent and not a model, so it goes to the model that agent last called.
    """
    rows: dict[tuple[str, str], ModelStats] = {}
    attempts: dict[tuple[str, str], int] = {}
    untraced = 0
    for folder, run in folders:
        try:
            lines = read_transcript(folder / TRACE_FILE)
        except (OSError, ValueError):
            lines = []
        used: set[tuple[str, str]] = set()
        last: dict[str, tuple[str, str]] = {}
        for line in lines:
            if not isinstance(line, dict):
                continue
            agent = str(line.get("gen_ai.agent.name") or "")
            if line.get("event") == "model":
                key = (str(line.get("gen_ai.provider.name") or ""), str(line.get("gen_ai.request.model") or "unknown"))
                row = rows.setdefault(key, ModelStats(provider=key[0], model=key[1]))
                used.add(key)
                last[agent] = key
                row.calls += 1
                row.tokens_in += int(line.get("gen_ai.usage.input_tokens") or 0)
                row.tokens_out += int(line.get("gen_ai.usage.output_tokens") or 0)
                row.tokens_cached += int(line.get("gen_ai.usage.cache_read.input_tokens") or 0)
                cost = line.get("contexer.cost_usd")
                if isinstance(cost, (int, float)):
                    row.cost_usd = (row.cost_usd or 0.0) + float(cost)
                    row.cost_estimated = row.cost_estimated or bool(line.get("contexer.cost_estimated"))
                else:
                    row.calls_without_cost += 1
            elif line.get("event") == "tool" and agent in last:
                row = rows[last[agent]]
                row.tool_calls += 1
                row.tool_failed += line.get("contexer.tool.status") == "failed"
                row.tool_repaired += line.get("contexer.tool.status") == "repaired"
        untraced += not used
        for key in used:
            rows[key].runs += 1
            if run.get("terminal") == "succeeded":
                rows[key].succeeded += 1
                attempts[key] = attempts.get(key, 0) + len(run.get("attempts") or [])
    for key, row in rows.items():
        row.proven_rate = round(row.succeeded / row.runs, 2) if row.runs else 0.0
        if row.succeeded:
            row.attempts_per_success = round(attempts[key] / row.succeeded, 2)
        if row.cost_usd is not None:
            row.cost_usd = round(row.cost_usd, 4)
            # With a call whose cost is not known the sum is too low to divide.
            if row.succeeded and not row.calls_without_cost:
                row.cost_per_success = round(row.cost_usd / row.succeeded, 4)
        if row.tool_calls:
            row.tool_error_rate = round(row.tool_failed / row.tool_calls, 2)
            row.tool_repair_rate = round(row.tool_repaired / row.tool_calls, 2)
    return sorted(rows.values(), key=lambda r: (-r.runs, r.provider, r.model)), untraced


def _print_stats(console: Console, stats: RunStats, by_model: bool = False) -> None:
    if not stats.runs:
        console.print("[dim]No agent runs in this project yet. Try:[/] contexer run \"what should be true\"")
        return
    console.print(f"[bold]{stats.succeeded} of {stats.runs} runs ended with every check proven[/]")
    rows = [("How runs ended", " · ".join(f"{name} {count}" for name, count in stats.endings.items()))]
    if stats.succeeded:
        rows.append(
            ("When proven", f"{stats.first_try} at the first attempt · {stats.attempts_per_success:g} attempts on average")
        )
    unknown = stats.runs_with_unknown_cost
    cost = f"${stats.cost_usd:.2f} {'known' if unknown else 'in all'}"
    if unknown == stats.runs and not stats.cost_usd:
        cost = "not known"
    if stats.cost_per_success is not None:
        cost += f" · ${stats.cost_per_success:.2f} per proven run"
    if stats.spent_without_proof:
        cost += f" · ${stats.spent_without_proof:.2f} spent on runs that proved nothing"
    if unknown and cost != "not known":
        # What is known is summed above; the sentence says it is not all of it, not that nothing is known.
        cost += f" · part of the cost of {_count(unknown, 'run')} is not known"
    rows.append(("Cost", cost))
    if stats.tokens_in or stats.tokens_out:
        cached = _cached_share(stats.tokens_cached, stats.tokens_in, "read from cache")
        rows.append(("Agents' tokens", f"{stats.tokens_in:,} in{cached} · {stats.tokens_out:,} out"))
    unsplit = stats.coder_tokens - sum(stats.coder_usage.get(name, 0) for name in PARTS)
    coder = sum_words(stats.coder_usage, stats.coder_turns_without_parts, unsplit, exact=True)
    if coder:
        rows.append(("Coding agent", coder))
    rows.append(("Review", f"{stats.runs_with_high_note} run(s) with a high-severity note"))
    rows.append(("Typical run", term.duration(stats.median_seconds)))
    term.fields(console, rows)
    console.print("[dim]Counted from run.json in .contexer/runs. A cost that is not known adds nothing to the sums.[/]")
    if by_model:
        _print_models(console, stats)


def _print_models(console: Console, stats: RunStats) -> None:
    term.section(console, "By model", "what Contexer's own agents called, from each run's trace.jsonl")
    if not stats.by_model:
        console.print("  [dim]No model call in any trace.[/]")
    else:
        table = Table(box=None, header_style="dim", pad_edge=False)
        for column in ("provider", "model", "proven", "attempts", "calls", "tokens in / out", "cost", "per proven run", "tool errors", "repaired"):
            table.add_column(column)
        for row in stats.by_model:
            table.add_row(
                escape(row.provider),
                escape(row.model),
                f"{row.succeeded} of {row.runs}",
                f"{row.attempts_per_success:g}" if row.attempts_per_success is not None else "",
                str(row.calls),
                f"{row.tokens_in:,} / {row.tokens_out:,}{_cached_share(row.tokens_cached, row.tokens_in, 'cached')}",
                _model_cost(row),
                f"${row.cost_per_success:.2f}" if row.cost_per_success is not None else "",
                _rate(row.tool_failed, row.tool_calls),
                _rate(row.tool_repaired, row.tool_calls),
            )
        console.print(Padding(table, (0, 0, 0, 2), expand=False))
        console.print("[dim]A run counts under every model its agents called. The coding agent's own model is not in the trace.[/]")
    if stats.runs_without_model_calls:
        runs = stats.runs_without_model_calls
        console.print(f"[dim]{_count(runs, 'run')} {'has' if runs == 1 else 'have'} no model call in a trace (older than the trace, or run with no model).[/]")


def _model_cost(row: ModelStats) -> str:
    if row.cost_usd is None:
        return "not known"
    text = f"${row.cost_usd:.2f}" + (" estimated" if row.cost_estimated else "")
    return text + (f", {_count(row.calls_without_cost, 'call')} not known" if row.calls_without_cost else "")


def _cached_share(cached: int, tokens_in: int, words: str) -> str:
    """The share of the input that was read from a cache, to stand beside the count. '' when none was reported:
    a provider that does not say is not shown as 0%.
    """
    return f" ({cached / tokens_in:.0%} {words})" if cached and tokens_in else ""


def _rate(part: int, whole: int) -> str:
    return f"{part / whole:.0%} ({part} of {whole})" if whole else ""


def _summarise(run_dir: Path) -> dict[str, Any] | None:
    result = _load(run_dir / "result.json")
    run = _load(run_dir / "run.json")
    if result is None and run is None:
        return None
    report = run_dir / "report.html"
    decision = (result or {}).get("decision") or {}
    checks = _proven_of(decision) if decision else ""
    if run is not None:
        attempts = len(run.get("attempts") or [])
        cost = run.get("cost_usd", 0)
        spent = " · cost not known" if cost is None else f" · ${cost:.2f}" if cost else ""
        detail = f"{run.get('contract_id', '')} · {attempts} attempt(s){spent}"
        return {
            "attempts": attempts,
            "cost_usd": cost,
            "run_id": run_dir.name,
            "kind": f"run ({run.get('agent', '')})",
            "outcome": str(run.get("terminal", "")),
            "first_line": said_of_run(run),
            "checks": checks,
            "detail": detail,
            "report": str(report) if report.exists() else "",
        }
    contracts = ", ".join(o.get("contract", {}).get("id", "") for o in (result or {}).get("contracts", []))
    return {
        "run_id": run_dir.name,
        "kind": "verify",
        "outcome": str(decision.get("outcome", "")),
        "first_line": "",  # of a run; every row has the same keys
        "checks": checks,
        "detail": contracts or ((result or {}).get("error") or ""),
        "report": str(report) if report.exists() else "",
    }


def _no_outcome(run_dir: Path) -> dict[str, Any] | None:
    """The row of an agent run that wrote no outcome: it was killed with its process, or is working now (#269)."""
    from contexer.graph.build import CHECKPOINT_FILE  # the graph, only for a folder that nothing else tells of

    if not (run_dir / CHECKPOINT_FILE).is_file():
        return None  # a look, a probe, or a verification that was cut off: there is nothing to go on with
    row = {"run_id": run_dir.name, "kind": "run", "outcome": STOPPED, "first_line": "", "checks": "", "detail": "", "report": ""}
    return {"attempts": None, "cost_usd": None, **row}


def _say_how_to_go_on(rows: list[dict[str, Any]], project: Path) -> None:
    """Fill in the rows of the runs with no outcome: which one is working, and where a resume of another would go on."""
    left = [row for row in rows if row["outcome"] == STOPPED]
    if not left:
        return
    working, since = who_works(project) or (None, 0.0)
    if working == "":
        # A new run takes the lock before it has an id, so its lock has none: it is the newest of them, once it has a checkpoint.
        working = left[0]["run_id"] if _checkpoint_time(project, left[0]["run_id"]) >= since else None
    for row in left:
        if row["run_id"] == working:
            row.update(outcome="running", detail="no outcome yet")
        else:
            # The lock of a run on another computer, in a folder both see, says nothing here.
            resumes = _resume_line(project, row["run_id"], None)
            row["detail"] = "no outcome written" + (f". If it is not running: {resumes}" if resumes else "")


def _checkpoint_time(project: Path, run: str) -> float:
    from contexer.graph.build import CHECKPOINT_FILE

    try:
        return (project / CONTEXER_DIR / RUNS_DIR / run / CHECKPOINT_FILE).stat().st_mtime
    except OSError:
        return 0.0


def _proven_of(decision: dict[str, Any]) -> str:
    """``6 of 8``: the checks proven of every check replayed, as the terminal and the report count them.

    The total is ``GateDecision.total``: earlier checks that were already failing before the run, or could not be judged, are in it.
    """
    counts = [int(decision.get(key) or 0) for key in ("verified", "refuted", "unverified", "advisory")]
    aside = sum(len(found) for key in ("stale", "not_judged") if isinstance(found := decision.get(key), list))
    return f"{counts[0]} of {sum(counts) + aside}"


def _load(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


# -- show: the attempts of one run, and what they changed ---------------------------------------------


@runs_app.command("show")
def show(
    ctx: typer.Context,
    run: str = typer.Argument(..., help="The run, as `contexer runs` lists it."),
    diff: bool = typer.Option(False, "--diff", help="Print what the run changed, as a diff."),
    attempt: int | None = typer.Option(None, "--attempt", "-a", min=1, help="With --diff: the change of this attempt alone."),
    project_dir: Path | None = typer.Option(None, "--dir", "-d", help="Project directory.", file_okay=False),
) -> None:
    """The attempts of one agent run. With --diff, the change of the run or of one attempt, paged in a terminal."""
    console = Console()
    given = project_dir or (ctx.parent.params.get("project_dir") if ctx.parent else None) or Path(".")
    project = Path(given).resolve()
    # The name is checked before it is joined to a path: a run is never named by a path.
    data = _load(project / CONTEXER_DIR / RUNS_DIR / run / "run.json") if _RUN_ID.fullmatch(run) else None
    # A run that was killed wrote no run.json; its checkpoint is what is left, and what a resume reads.
    resumes = _resume_line(project, run, data) if _RUN_ID.fullmatch(run) and not diff else ""
    left = _asking_line(project, run) if _RUN_ID.fullmatch(run) and not diff else ""
    if data is None and not resumes:
        _stop(console, f"No agent run named {escape(run)} in this project. `contexer runs` lists them.")
    data = data or {}
    attempts = [row for row in data.get("attempts") or [] if isinstance(row, dict)]
    if not diff:
        if attempt is not None:
            _stop(console, f"`--attempt` goes with `--diff`: `contexer runs show {run} --diff --attempt {attempt}`.")
        term.header(console, "runs show", f"{run} · {said_of_run(data) or data.get('terminal') or 'no outcome written'}")
        if not data:
            console.print("  [dim]The run is still going, or was ended before it could write an outcome.[/]")
        elif not attempts:
            console.print("  [dim]The run made no attempt.[/]")
        folder = project / CONTEXER_DIR / RUNS_DIR / run
        term.fields(console, [(str(row.get("n", "")), escape(_attempt_line(row, folder))) for row in attempts])
        where = phase_words(data.get("phases"), float(data.get("duration_seconds") or 0.0), data.get("limit_waits"))
        if where:  # where the run's time went (#261)
            console.print(f"  [dim]Time · {escape(where)}[/]")
        for line in _not_found_lines(folder, attempts):
            console.print(f"  [dim]{escape(line)}[/]")
        if left:  # its files are not in the project (#370)
            term.note(console, "warn", escape(f"If it is not running: {left}"))  # a run that went on after a stop has a run.json too
        if resumes:
            term.note(console, "info", escape(resumes if data else f"If it is not running: {resumes}"))
        if attempts:
            console.print(f"[dim]`contexer runs show {run} --diff` prints the change of the run; add `--attempt N` for one attempt.[/]")
        return
    if attempt is None:
        text = str(data.get("diff") or "")
    else:
        text = _attempt_diff(console, project, run, attempts, attempt)
    if not text.strip():
        console.print("[dim]" + ("This attempt changed no file." if attempt is not None else "This run changed no file.") + "[/]")
        return
    _print_diff(console, text)


def _resume_line(project: Path, run: str, data: dict[str, Any] | None) -> str:
    """Where `contexer run --resume` would continue this run from; '' for a run that reached its own end."""
    if data is not None and data.get("terminal") not in ("cancelled", "internal_error"):
        return ""
    from contexer.graph.resume_point import resume_point  # the graph and its checkpoint, only when asked

    return resume_point(project, run)


def _asking_line(project: Path, run: str) -> str:
    """That this run was killed while the project held the code as it was found, and how to undo that; '' for any other."""
    from contexer.graph.resume_point import asking_line  # as above

    return asking_line(project, run)


def _stop(console: Console, sentence: str) -> None:
    term.note(console, "fail", sentence)
    raise typer.Exit(code=2)


def _attempt_line(row: dict[str, Any], folder: Path | None = None) -> str:
    """``repair · 2 of 3 checks proven · 1 file changed``, and where the files went when the attempt was undone.

    The count is the one the terminal and the report give: from the attempt's own replay in ``folder`` when it
    is there, so earlier checks that were already failing are in the total. ``run.json`` alone leaves them out.
    """
    replayed = _load(folder / f"attempt-{row.get('n')}" / "run-result.json") if folder is not None else None
    decision = (replayed or {}).get("decision")
    if isinstance(decision, dict):
        proven = _proven_of(decision)
    else:
        counts = [int(row.get(key) or 0) for key in ("verified", "refuted", "unverified")]
        proven = f"{counts[0]} of {sum(counts)}"
    parts = [str(row.get("kind") or ""), f"{proven} checks proven", _count(len(row.get("changed_files") or []), "file") + " changed"]
    back = row.get("reverted_to")
    if back is not None:
        parts.append(f"undone, back to {'attempt ' + str(back) if back else 'the files as they were found'}")
    parts.append(turns_words([_turn_used(row)]))  # what its coding turn used; nothing for a turn that did not say
    return " · ".join(part for part in parts if part)


def _not_found_lines(folder: Path, attempts: list[dict[str, Any]]) -> list[str]:
    """For the last attempt that was replayed: the targets its checks did not find, with the closest things the page had (#257).

    Checks that missed the same target are one line. The text was masked and cut where the replay made it.
    """
    for row in reversed(attempts):
        replayed = _load(folder / f"attempt-{row.get('n')}" / "run-result.json")
        if replayed is None:
            continue
        missed: dict[str, list[str]] = {}
        for outcome in replayed.get("contracts") or []:
            for result in ((outcome or {}).get("verification") or {}).get("criteria_results") or []:
                near = str(((result or {}).get("check_result") or {}).get("near") or "")
                if near and not result.get("passed"):
                    missed.setdefault(" ".join(near.split()), []).append(str(result.get("criterion_id") or ""))
        return [f"attempt {row.get('n')} · {', '.join(ids[:6])}{' and ' + str(len(ids) - 6) + ' more' if len(ids) > 6 else ''}: {near}" for near, ids in missed.items()]
    return []


def _attempt_diff(console: Console, project: Path, run: str, attempts: list[dict[str, Any]], n: int) -> str:
    """What attempt ``n`` changed: from the files it began with (the attempt before, or the one that was put back) to its snapshot."""
    numbers = [int(row.get("n") or 0) for row in attempts]
    if n not in numbers:
        had = f"attempts 1 to {max(numbers)}" if len(numbers) > 1 else "one attempt" if numbers else "no attempt"
        _stop(console, f"Run {run} has {had}. `contexer runs show {run}` lists them.")
    before = attempts[numbers.index(n) - 1] if numbers.index(n) else None
    began = 0 if before is None else before.get("reverted_to") if before.get("reverted_to") is not None else before.get("n")
    shadow = ShadowRepo(project)
    try:
        old, new = shadow.resolve(f"{run}/{began}"), shadow.resolve(f"{run}/{n}")
        if old and new:
            return shadow.diff(old, new)
    except SnapshotError:
        pass
    _stop(
        console,
        f"The snapshots of run {run} are not in this project any more, so the change of one attempt cannot be shown. "
        f"`contexer runs show {run} --diff` prints the change of the whole run.",
    )
    return ""


def _print_diff(console: Console, text: str, pager: Pager | None = None, colour: bool | None = None) -> None:
    """A diff: as it is into a pipe or a file, coloured and through the system pager in a terminal.

    Lines are never wrapped or cut, so what is printed can be applied as a patch. In a terminal the agent's
    control characters are shown, not obeyed (``term.inert``): `less -R` would pass them on.
    """
    if not console.is_terminal:
        console.out(text.rstrip("\n"), highlight=False)
        return
    if colour is None:
        # git's own default for `less`: quit when it fits a screen, show colour, leave the text on the screen.
        os.environ.setdefault("LESS", "FRX")
        # Without a PAGER, Windows pages with `more`, which prints colour codes as text.
        colour = os.name != "nt" or bool(os.environ.get("PAGER"))
    if not colour:
        (pager or SystemPager()).show(term.inert(text))
        return
    shown = Text(no_wrap=True)
    for line in text.splitlines():
        shown.append(term.inert(line) + "\n", style=_diff_style(line))
    with console.pager(pager, styles=True):
        console.print(shown, soft_wrap=True, highlight=False, end="")


def _diff_style(line: str) -> str:
    if line.startswith(("diff --git", "--- ", "+++ ", "index ")):
        return "bold"
    if line.startswith("@@"):
        return "cyan"
    if line.startswith("+"):
        return "green"
    if line.startswith("-"):
        return "red"
    return ""


# -- prune -------------------------------------------------------------------------------------------

# A run folder is named by `RunDir.create`. Prune removes folders with such a name and no others.
_RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")
_JUNCTION = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT
_UNDO = ".undo"  # after a run's id: the record of what the snapshot before a restore from it left out


@dataclass
class _Plan:
    remove: list[Path] = field(default_factory=list)
    unfinished: list[str] = field(default_factory=list)
    left: list[tuple[str, str]] = field(default_factory=list)
    runs: int = 0
    looks: int = 0  # folders of `contexer look`, counted apart: `contexer runs` does not list them


@runs_app.command("prune")
def prune(
    ctx: typer.Context,
    keep: int = typer.Option(20, "--keep", "-k", min=0, help="How many of the newest runs to keep."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Remove without asking."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be removed, and remove nothing."),
    include_unfinished: bool = typer.Option(
        False, "--include-unfinished", help="Also remove older runs that were stopped and can still be resumed."
    ),
    project_dir: Path | None = typer.Option(None, "--dir", "-d", help="Project directory.", file_okay=False),
) -> None:
    """Remove old run folders and their snapshots, keeping the newest. Contracts, intent and your files are not touched."""
    console = Console()
    given = project_dir or (ctx.parent.params.get("project_dir") if ctx.parent else None) or Path(".")
    project = Path(given).resolve()
    root = project / CONTEXER_DIR / RUNS_DIR
    if _is_link(root) or _is_link(root.parent):
        term.note(console, "fail", f"[red]Nothing was removed:[/] {escape(str(root))} is a link, and prune does not follow links.")
        raise typer.Exit(code=1)
    if not root.is_dir() and not any(_copies_left(project, root)):
        console.print("[dim]No runs yet; nothing to remove.[/]")
        return
    # The lock is held from the listing to the last removal, so no run starts in a folder that is being emptied.
    deleting = not dry_run and (yes or is_interactive())
    try:
        with contextlib.ExitStack() as held:
            if deleting:
                held.enter_context(run_lock(project, "contexer runs prune"))
            code = _prune(console, project, root, keep, include_unfinished, dry_run=dry_run, yes=yes)
    except RunLocked as exc:
        term.note(console, "fail", f"[red]Nothing was removed:[/] {escape(str(exc))}")
        raise typer.Exit(code=2) from None
    if code:
        raise typer.Exit(code=code)


def _prune(console: Console, project: Path, root: Path, keep: int, include_unfinished: bool, *, dry_run: bool, yes: bool) -> int:
    shadow = ShadowRepo(project)
    plan = _plan(root, keep, include_unfinished) if root.is_dir() else _Plan()
    looks = f" runs and {keep} of {plan.looks} looks" if plan.looks else ""
    term.header(console, "runs prune", f"keeping the newest {keep} of {plan.runs}{looks}")
    rows: list[tuple[str, str]] = []
    sizes = {path: _size(path) for path in plan.remove}
    for path in plan.remove:
        try:
            snapshots = len(shadow.run_refs(path.name))
        except SnapshotError:
            snapshots = 0
        outcome = (_summarise(path) or {}).get("outcome", "")
        rows.append((path.name, " · ".join(filter(None, [_bytes(sizes[path]), _count(snapshots, "snapshot"), escape(outcome)]))))
    orphans, elsewhere = _copies_left(project, root)
    rows += [(run, "a copy of secret files, its run folder is gone") for run in orphans]
    if rows:
        term.section(console, "Dry run: would remove" if dry_run else "To remove", _bytes(sum(sizes.values())) + " in run folders")
        term.fields(console, rows)
    for run in plan.unfinished:
        term.note(
            console,
            "warn",
            f"Kept {run}: it was stopped before it ended and can still be continued (`contexer run --resume {run}`). "
            "`--include-unfinished` removes it too.",
        )
    for name, why in plan.left:
        term.note(console, "warn", f"Left {escape(name)}: {why}.")
    for run in [*(path.name for path in plan.remove), *orphans]:
        _say_only_copies(console, project, shadow, run)
    for where, run, folder, names in elsewhere:
        term.note(
            console,
            "warn",
            (f"Left {run} of {escape(where)}, whose folder is not there: moved, renamed, or on a disk that is not connected. " if where
             else f"Left {run} of another project; the list that says which cannot be read. ")
            + f"It holds {escape(_names(names)) or 'secret files'}. Contexer never deletes it; if you do not need it, delete {escape(str(folder))}",
        )
    if not rows:
        term.note(console, "pass", "Nothing to remove.")
        return 0
    if dry_run:
        console.print("[dim]Dry run: nothing was removed.[/]")
        return 0
    if not yes:
        if not is_interactive():
            term.note(console, "warn", "Nothing was removed: nobody is at the terminal to confirm. Pass --yes to remove these.")
            return 2
        if not typer.confirm(f"Remove {_count(len(rows), 'run')}? This cannot be undone.", default=False):
            console.print("Nothing was removed.")
            return 0

    before = _size(shadow.git_dir)
    removed, folders, failed = 0, 0, 0
    for path in plan.remove:
        try:
            if path.parent != root or _is_link(path):  # it changed since it was listed
                raise OSError("it is no longer a plain folder in the runs folder")
            _remove_tree(path)
            shadow.drop_run(path.name)  # only once the folder is gone: a run that is still listed keeps its snapshots
            KeptSecrets(project, path.name).drop()
            for record in (path.name, f"{path.name}{_UNDO}"):  # what a resume or a restore of it went by: nothing does now
                runrecord.forget(project, record)
        except (OSError, SnapshotError) as exc:
            failed += 1
            term.note(console, "fail", f"[red]Could not remove {path.name}:[/] {escape(str(exc))}")
            continue
        removed += 1
        folders += sizes[path]
    for run in orphans:
        try:
            KeptSecrets(project, run).drop()
            removed += 1
        except OSError as exc:
            failed += 1
            term.note(console, "fail", f"[red]Could not remove the copy of {run}:[/] {escape(str(exc))}")
    if removed:
        try:
            shadow.collect()
        except SnapshotError as exc:
            term.note(console, "warn", f"The snapshots were dropped, but their space was not freed: {escape(str(exc))}")
        snapshots = max(0, before - _size(shadow.git_dir))
        term.note(
            console,
            "pass",
            f"Removed {_count(removed, 'run')}, freed {_bytes(folders + snapshots)} "
            f"[dim](run folders {_bytes(folders)}, snapshots {_bytes(snapshots)})[/]",
        )
    return 1 if failed else 0


def _copies_left(project: Path, root: Path) -> tuple[list[str], list[tuple[str, str, Path, list[str]]]]:
    """The copies of secret files that no run folder leads to: this project's runs whose folder a person deleted, and those
    of projects that are not where they were. Those may be somewhere else with no other copy, so they are only named."""
    copies, own = every_copy(), KeptSecrets(project, "any").folder.parent
    orphans = [run for _where, run, folder, _names in copies if folder.parent == own and _RUN_ID.fullmatch(run) and not os.path.lexists(root / run)]
    return orphans, [copy for copy in copies if copy[2].parent != own and not (copy[0] and os.path.lexists(copy[0]))]


def _say_only_copies(console: Console, project: Path, shadow: ShadowRepo, run: str) -> None:
    """Name every version of a secret file that only ``run`` still has, with the command that writes it back."""
    kept = KeptSecrets(project, run)
    said: set[str] = set()
    for number in (0, *kept.versions()):
        files = kept.files(number)
        if files is None and (number or kept.folder.is_dir()):
            term.note(console, "warn", f"{run} keeps copies of secret files, and the list that names them cannot be read. They are in {escape(str(kept.folder))}")
        differs = {path: found for path, found in kept.compare(number).items() if found[0] != "same" and "missed" not in (files or {})[path]}
        back = [path for path, (how, _why) in differs.items() if how != "lost"]
        said |= set(back)
        if back:
            term.note(
                console,
                "warn",
                f"{run} keeps {escape(_names(back))} as {'before the run' if not number else f'a restore found it (version {number})'}; "
                f"in the project it is missing or different now. To put it back, do not prune yet: `contexer restore {run} --secrets{f' --kept {number}' if number else ''}`",
            )
        for path, (how, why) in differs.items():
            if how == "lost":
                term.note(console, "warn", f"{run} keeps a copy of {escape(path)} ({escape(why)}){escape(kept.where(path, number))}")
    try:
        refs = shadow.run_refs(run)
        lost = {ref: shadow.lost_secrets(commit) for ref in refs if (commit := shadow.resolve(ref))}
    except SnapshotError:
        return
    for ref, paths in lost.items():
        if set(paths) - said:
            said |= set(paths)
            term.note(
                console,
                "warn",
                f"A snapshot of {run} that an earlier version made holds {escape(_names(paths))}, missing in the project now. "
                f"To write it back, do not prune yet: `contexer restore {run} {_flag(ref.rpartition('/')[2])} --secrets`",
            )


def _flag(name: str) -> str:
    """The option of `contexer restore` that names a snapshot."""
    if name.startswith(f"{MEANWHILE}-"):
        return f"--{MEANWHILE} {name.removeprefix(f'{MEANWHILE}-')}"
    return f"--attempt {name}" if name.isdigit() else f"--{name}"


def _names(paths: list[str]) -> str:
    return ", ".join(paths[:6]) + (f" and {len(paths) - 6} more" if len(paths) > 6 else "")


def _plan(root: Path, keep: int, include_unfinished: bool) -> _Plan:
    """Which direct children of the runs folder go. Newest first by name, as `contexer runs` lists them."""
    plan = _Plan()
    found: list[Path] = []
    for name in sorted(os.listdir(root), reverse=True):
        path = root / name
        if _is_link(path):
            plan.left.append((name, "it is a link, and prune does not follow links"))
        elif not path.is_dir():
            continue
        elif not _RUN_ID.fullmatch(name):
            plan.left.append((name, "it is not a run folder"))
        else:
            found.append(path)
    looks = [path for path in found if _is_look(path)]
    runs = [path for path in found if path not in looks]
    plan.runs, plan.looks = len(runs), len(looks)
    for path in [*runs[keep:], *looks[keep:]]:
        if not include_unfinished and _unfinished(path):
            plan.unfinished.append(path.name)
        else:
            plan.remove.append(path)
    return plan


def _is_look(run_dir: Path) -> bool:
    """Whether `contexer look` made the folder: a run keeps a look too, beside what it writes of itself."""
    return (run_dir / "look.json").is_file() and _summarise(run_dir) is None and not _unfinished(run_dir)


def _unfinished(run_dir: Path) -> bool:
    """Whether a run was cut short: stopped, crashed, or killed before it wrote an outcome.

    Such a run can be continued with `run --resume`, and the work it had not finished exists only in its
    `stopped` snapshot, so it is not removed just for being old.
    """
    from contexer.graph.build import CHECKPOINT_FILE
    from contexer.graph.context import STOPPED_FILE

    run = _load(run_dir / "run.json")
    if (run_dir / STOPPED_FILE).is_file() or (run or {}).get("terminal") in ("cancelled", "internal_error"):
        return True
    return run is None and (run_dir / CHECKPOINT_FILE).is_file()


def _is_link(path: str | Path) -> bool:
    """A symlink or a Windows junction. Other reparse points are ordinary folders (a OneDrive folder is one)."""
    try:
        status = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(status.st_mode) or getattr(status, "st_reparse_tag", 0) == _JUNCTION


def _size(path: Path) -> int:
    """Bytes of the files under ``path``. A link counts as nothing and is never entered."""
    total = 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if _is_link(entry.path):
                    continue
                total += _size(Path(entry.path)) if entry.is_dir(follow_symlinks=False) else entry.stat(follow_symlinks=False).st_size
    except OSError:
        pass
    return total


def _remove_tree(path: Path) -> None:
    """Remove one run folder. A link inside it is removed as a link; ``shutil.rmtree`` does not enter one.

    On Windows a read-only file cannot be deleted (git writes its objects that way, and a trace can hold
    some), so it is made writable and tried once more; the ``\\\\?\\`` form lifts the 260-character limit.
    """

    def writable(function: Callable[..., Any], target: str, _error: object) -> None:
        os.chmod(target, stat.S_IWRITE)
        function(target)

    target = str(path)
    if sys.platform == "win32" and not target.startswith("\\\\"):
        target = "\\\\?\\" + target
    if sys.version_info >= (3, 12):
        shutil.rmtree(target, onexc=writable)
    else:
        shutil.rmtree(target, onerror=writable)


def _bytes(size: int) -> str:
    amount = float(size)
    for unit in ("B", "KB", "MB"):
        if amount < 1024:
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} GB"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" + ("" if number == 1 else "s")


# -- row, compare: what a run was sent and proved, and two sets of runs side by side (measure_cli.py) ------------

runs_app.command("row")(_measure.row)
runs_app.command("compare")(_measure.compare)


def restore(
    run_id: str = typer.Argument(..., help="The run, as `contexer runs` lists it."),
    attempt: int | None = typer.Option(None, "--attempt", "-a", min=0, help="An attempt (0 is the project before the run)."),
    stopped: bool = typer.Option(False, "--stopped", help="The unfinished work of a run you stopped."),
    undo: bool = typer.Option(False, "--undo", help="The files as they were before the last restore from this run."),
    before_resume: bool = typer.Option(False, "--before-resume", help="The files as they were when the run was last resumed."),
    during_asked: int | None = typer.Option(
        None, "--during-asked", min=1, help="Only the files saved while the run had put the code as it was found back into the project, by the number it printed."
    ),
    secrets: bool = typer.Option(
        False, "--secrets", help="Only the files that hold secrets (.env, .npmrc, keys), as before the run. What is there is kept first."
    ),
    kept_as: int | None = typer.Option(None, "--kept", min=1, help="With --secrets: what an earlier restore wrote over, by the number it printed."),
    project_dir: Path = typer.Option(Path("."), "--dir", "-d", help="Project directory.", file_okay=False),
) -> None:
    """Put the files back to a snapshot a run took.

    Files that hold secrets are in no snapshot and are touched only with --secrets: the run copied them before its
    first turn. What is there is kept first. Other ignored files, such as node_modules, are not touched, nor is a local
    database (*.db, *.sqlite) the snapshot does not hold: one that was written to since is named.
    """
    chosen = sum((attempt is not None, stopped, undo, before_resume, during_asked is not None, kept_as is not None))
    if chosen > 1 or not (chosen or secrets) or (kept_as is not None and not secrets):
        raise typer.BadParameter("choose one of --attempt N, --stopped, --before-resume, --during-asked N or --undo; or --secrets, alone or with --kept N")
    console, project = Console(), project_dir.resolve()
    if not project.is_dir():
        raise typer.BadParameter(f"{project} is not a folder")
    flags = {"stopped": stopped, "undo": undo, "before-resume": before_resume, f"{MEANWHILE}-{during_asked}": during_asked is not None}
    name = next((flag for flag, given in flags.items() if given), "" if attempt is None else str(attempt))
    try:
        with run_lock(project, "contexer restore"):  # a run writes these files, and prune deletes what this keeps
            _restore(console, project, run_id, name, secrets, kept_as or 0)
    except RunLocked as exc:
        term.note(console, "fail", f"[red]Nothing was restored:[/] {escape(str(exc))}")
        raise typer.Exit(code=2) from None
    except PartlyRestored as exc:
        back = f"Close the program that has the file open, then `contexer restore {escape(run_id)} --undo` puts back what was there, and you can restore again."
        term.note(console, "fail", f"[red]Partly restored:[/] {escape(str(exc))}. The other files were put back. {back}")
        raise typer.Exit(code=1) from None
    except SnapshotError as exc:
        term.note(console, "fail", f"[red]Not restored:[/] {escape(str(exc))}")
        raise typer.Exit(code=1) from None


def _restore(console: Console, project: Path, run_id: str, name: str, secrets: bool, number: int) -> None:
    """``name``: the snapshot, or '' for the run's own copy of the secret files, of which ``number`` is the version."""
    stays: list[str] = []  # what is not put back, or in no snapshot, and why
    shadow, run = ShadowRepo(project, f"{run_id}{_UNDO}" if name == "undo" else run_id, stays.append), escape(run_id)
    commit = shadow.resolve(f"{run_id}/{name or 0}")
    try:
        kept = KeptSecrets(project, run_id)
    except ValueError:
        console.print(f"[red]'{run}' is not a run.[/] `contexer runs` lists the runs.")
        raise typer.Exit(code=1) from None
    if secrets and not name and kept.files(number) is not None:
        _restore_secrets(console, kept, number, run)
        return
    if secrets and (number or commit is None or not shadow.holds_secrets(commit)):
        wanted = f" as version {number}" if number else f" in '{name}'" if name else ""
        also = f" From before the run: `contexer restore {run} --secrets`" if wanted and kept.files() is not None else ""
        said = f"Run {run} has no copy of secret files{wanted}."
        if kept.files() is None and kept.folder.is_dir():
            said = f"The list of what run {run} copied cannot be read. The copies are in {escape(str(kept.folder))}"
        console.print(f"[red]{said}[/]{also}")
        raise typer.Exit(code=1)
    if commit is None:
        console.print(f"[red]No snapshot '{name}' for run {run}.[/] `contexer runs` lists the runs.")
        raise typer.Exit(code=1)
    if secrets:
        _write_lost(console, shadow, commit)
        return
    only = ""
    every, meanwhile = shadow.whole(), name.startswith(MEANWHILE)
    if meanwhile:  # on the files as they are now: what was saved then, and is not there as it was saved
        shadow = every
        there = shadow.snapshot()
        wanted = shadow.unlike(commit, shadow.resolve(f"{run_id}/0") or there) & shadow.unlike(commit, there)
        if not wanted:
            console.print(f"[green]✓[/] Nothing to bring back: each file that was saved then is still there ({run}).")
            return
        commit, only = shadow.with_files(there, commit, wanted), f", only {escape(named(sorted(wanted)))}"
    in_use = shadow.open_databases(commit)
    if in_use:
        what = f"[red]Nothing was restored:[/] a program has {escape(_names(in_use))} open, so it cannot be put back."
        term.note(console, "fail", f"{what} Stop your app, close whatever else uses it, and run the command again.")
        raise typer.Exit(code=2)
    before, beside = every.snapshot(message="before a restore"), every.beside_snapshot()

    def keep_undo() -> None:  # with what it left out: the ignore files go back too, so that may not be ignored when it is undone
        shadow.keep(f"{run_id}/undo", before)
        try:
            runrecord.keep_start(project, f"{run_id}{_UNDO}", "", [], None, *beside)
        except (OSError, ValueError):
            runrecord.forget(project, f"{run_id}{_UNDO}")

    if name != "undo":
        keep_undo()
    whole = name != "undo" and not meanwhile and _RUN_ID.fullmatch(run_id) is not None
    asking = whole and bool(_asking_line(project, run_id))
    if asking:  # the code as it was found may still be there: what was saved since is kept, as the run does it
        from contexer.graph.saved_meanwhile import keep_saved

        keep_saved(shadow, run_id)
    left = shadow.restore(commit)
    if name == "undo":  # only now: one that git could not finish is run again, and goes back to the same
        keep_undo()
    if whole:
        from contexer.graph.saved_meanwhile import files_are_back

        files_are_back(project / CONTEXER_DIR / RUNS_DIR / run_id, left)
    but = f", except {escape(_names(left))}" if left else ""
    console.print(f"[green]✓[/] Files restored to {run} {_flag(name).removeprefix('--') if meanwhile else name}{only}{but}. Undo: `contexer restore {run} --undo`")
    for line in stays:
        term.note(console, "warn", escape(line))
    if whole and (asking or shadow.made_there()):
        from contexer.graph.saved_meanwhile import what_became

        if became := what_became(shadow, run_id, shadow.times_kept(run_id), commit, "in this snapshot"):
            term.note(console, "info", escape(became))
    if left:  # opened after the question above, or a file made since
        what = f"Not restored: {escape(_names(left))}. A program has it open. Stop that program, undo, and restore again."
        term.note(console, "warn", what)
    known = {*shadow.paths(commit), *left}  # put back, or named above
    written = [path for path in written_since(project, shadow.taken_at(commit)) if path not in known]
    if written:
        what, them = ("It was", "it") if len(written) == 1 else ("They were", "them")
        said = f"{what} written to after this snapshot was taken, and the snapshot does not hold {them}."
        term.note(console, "warn", f"Not put back: {escape(named(written))}. {said}")
    differs = [path for path, (how, _why) in kept.compare().items() if how in ("missing", "changed")]
    if differs:
        what = f"Not touched, and not as before the run: {escape(_names(differs))}. To put back what was there: `contexer restore {run} --secrets`"
        term.note(console, "warn", what)
    lost = shadow.lost_secrets(commit)
    if lost:
        what = f"This snapshot, made by an earlier version, also holds {escape(_names(lost))}, missing in the project now. "
        term.note(console, "warn", f"{what}Not written back; to do it: `contexer restore {run} {_flag(name)} --secrets`")


def _restore_secrets(console: Console, kept: KeptSecrets, number: int, run: str) -> None:
    """Make the secret files as the run kept them. By name: what one holds is never shown."""
    versions = kept.versions()
    found = kept.put(number, over=True)
    back = [path for path, (how, _why) in found.items() if how == "back"]
    if back:
        console.print(f"[green]✓[/] Secret files put back: {escape(_names(back))}.")
    for made in [new for new in kept.versions() if new not in versions]:  # also when a write failed: it may be the only one
        console.print(f"What was there is kept: `contexer restore {run} --secrets --kept {made}`")
    left = [(path, why) for path, (how, why) in found.items() if how not in ("same", "back")]
    for path, why in left:
        term.note(console, "fail", f"[red]Not put back:[/] {escape(path)} ({escape(why)}){escape(kept.where(path, number))}")
    if left:
        raise typer.Exit(code=1)
    if not back:
        console.print("[green]✓[/] The secret files are already as they were; nothing was written.")


def _write_lost(console: Console, shadow: ShadowRepo, commit: str) -> None:
    """Write back the secret files that a snapshot of an earlier version holds and that are missing."""
    try:
        written, left = shadow.write_lost_secrets(commit), shadow.lost_secrets(commit)
    except SnapshotError as exc:
        term.note(console, "fail", f"[red]Could not write them back:[/] {escape(str(exc))}")
        raise typer.Exit(code=1) from None
    if written:
        console.print(f"[green]✓[/] Written back: {escape(_names(written))}")
    elif not left:
        console.print("[green]✓[/] Every secret file of that snapshot is in the project; none was written over.")
    if left:
        term.note(console, "fail", f"[red]Not written back:[/] {escape(_names(left))} (a link leads out of the project)")
        raise typer.Exit(code=1)
