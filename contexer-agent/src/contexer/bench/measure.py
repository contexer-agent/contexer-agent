"""One row per run, and two files of rows set side by side: what a change to the tokens did (issue 241, step 2).

A change that makes a run cheaper is only a saving when the run still proves what it proved. So a row holds
both: the checks proven of all that were replayed, the attempts, and what was paid for, by who paid it.

* The coding agent: its model calls, fresh input, cached input, output and largest single call, added up
  over the run's coding turns (``attempts[].agent.usage`` and ``.largest_call`` in ``run.json``). Fresh input
  is everything the model was sent that was not read from a cache; a cache write is in it, since it is paid
  as input or more.
* Each of Contexer's own agents: the same, from the ``model`` lines of the run's ``trace.jsonl``. Here
  ``input`` is the provider's own count, of which ``cached`` is a part.

A row is read from a run folder (:func:`row_of`), so the benchmark's runs and a run on any repository give
the same row. A cell nobody recorded is None, which a table shows as empty: a run from before the counts were
kept did not use zero tokens. A file of rows is JSON Lines, one row to a line, so rows can be added to it.

:func:`compare` sets two such files side by side, case by case. It gives the numbers whatever they are, and
its verdict never calls the difference a saving when a case proved fewer checks, when its checks were not
recorded, or when the two ran different checks.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from contexer.agents.lean import Lean
from contexer.contract.store import CONTEXER_DIR
from contexer.crew.transcript import read_transcript
from contexer.evidence.rundir import RUNS_DIR, TRACE_FILE

CODER = "coding agent"


class Counts(BaseModel):
    """What one actor's model calls came to in a run. None: not recorded, never zero."""

    calls: int | None = None
    # The coding agent: fresh input, the cache left out. One of Contexer's agents: all input, the cache included.
    input: int | None = None
    cached: int | None = None
    output: int | None = None
    # The input tokens of the largest single call, cached ones included.
    largest_call: int | None = None


class Row(BaseModel):
    """One run, as a line of the file."""

    # The name of what was measured ("before", "lean"), given by whoever ran it.
    configuration: str = ""
    # A benchmark app and its seeded bug; for a run on another repository, the project and what was built.
    app: str = ""
    bug: str = ""
    repeat: int = 0
    run_id: str = ""
    agent: str = ""
    model: str | None = None
    # Whether the coding turns were lean, and what that turned off. None: the run folder does not say.
    lean: bool | None = None
    off: str = ""
    terminal: str = ""
    attempts: int | None = None
    # Checks proven, of every check replayed. None: the run ended with nothing replayed.
    proven: int | None = None
    checks: int | None = None
    coder: Counts = Field(default_factory=Counts)
    # Contexer's own agents, by name. An agent that was never asked has no entry.
    crew: dict[str, Counts] = Field(default_factory=dict)

    @property
    def case(self) -> str:
        """``todo/count-ignores-done``, and ``#2`` for the second run of it: what two files are matched by."""
        return f"{self.app}/{self.bug}" + (f" #{self.repeat + 1}" if self.repeat else "")


# --- a row from a run folder ------------------------------------------------------------------------------------


def row_of(run_dir: Path) -> Row:
    """The row of the agent run in ``run_dir``. ValueError when the folder holds no agent run."""
    run_dir = Path(run_dir)
    run = _load(run_dir / "run.json")
    if run is None:
        raise ValueError(f"no agent run in {run_dir}: it has no run.json that can be read")
    attempts = [row for row in run.get("attempts") or [] if isinstance(row, dict)]
    proven, checks = _proven((_load(run_dir / "result.json") or {}).get("decision"))
    lean, off = _lean(run_dir)
    model = run.get("agent_model")
    return Row(
        app=_project(run_dir).name,
        bug=str(run.get("contract_id") or ""),
        run_id=str(run.get("run_id") or run_dir.name),
        agent=str(run.get("agent") or ""),
        model=model if isinstance(model, str) and model else None,
        lean=lean,
        off=off,
        terminal=str(run.get("terminal") or ""),
        attempts=len(attempts),
        proven=proven,
        checks=checks,
        coder=_coder(attempts),
        crew=_crew(run_dir, run),
    )


def _load(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _project(run_dir: Path) -> Path:
    """The project a run folder is in (``<project>/.contexer/runs/<run>``); the folder itself anywhere else."""
    inside = run_dir.parent.name == RUNS_DIR and run_dir.parent.parent.name == CONTEXER_DIR
    return run_dir.resolve().parents[2] if inside else run_dir.resolve()


def _number(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _proven(decision: Any) -> tuple[int | None, int | None]:
    """Checks proven and every check replayed, as `contexer runs` counts them (the stale ones are in the total)."""
    if not isinstance(decision, dict):
        return None, None
    counts = [_number(decision.get(key)) or 0 for key in ("verified", "refuted", "unverified", "advisory")]
    aside = sum(len(found) for key in ("stale", "not_judged") if isinstance(found := decision.get(key), list))
    total = sum(counts) + aside
    return (counts[0], total) if total else (None, None)


def _coder(attempts: list[dict[str, Any]]) -> Counts:
    """The coding turns added up. A turn that did not say its counts leaves every sum it belongs in empty."""
    turns: list[dict[str, Any]] = []
    known: list[dict[str, Any]] = []
    for row in attempts:
        turn = row.get("agent")
        turns.append(turn if isinstance(turn, dict) else {})
        usage = turns[-1].get("usage")
        if isinstance(usage, dict):
            known.append(usage)
    if not known or len(known) != len(turns):
        return Counts()

    def total(*parts: str) -> int:
        return sum(_number(usage.get(part)) or 0 for usage in known for part in parts)

    calls = [_number(usage.get("calls")) for usage in known]
    largest = [_number(turn.get("largest_call")) for turn in turns]
    return Counts(
        calls=None if any(n is None for n in calls) else sum(n or 0 for n in calls),
        input=total("input", "cache_write"),
        cached=total("cache_read"),
        output=total("output"),
        largest_call=None if any(n is None for n in largest) else max(n or 0 for n in largest),
    )


def _crew(run_dir: Path, run: dict[str, Any]) -> dict[str, Counts]:
    """Contexer's own agents from the trace's model calls; without any, from what run.json kept of each."""
    try:
        lines = read_transcript(run_dir / TRACE_FILE)
    except (OSError, ValueError):
        lines = []
    calls: dict[str, list[dict[str, Any]]] = {}
    for line in lines:
        if isinstance(line, dict) and line.get("event") == "model":
            calls.setdefault(str(line.get("gen_ai.agent.name") or "unknown"), []).append(line)
    if calls:
        return {name: _traced(made) for name, made in sorted(calls.items())}
    kept = [row for row in run.get("agents") or [] if isinstance(row, dict) and row.get("agent")]
    return {
        str(row["agent"]): Counts(input=_number(row.get("tokens_in")), cached=_number(row.get("tokens_cached")), output=_number(row.get("tokens_out")))
        for row in sorted(kept, key=lambda row: str(row["agent"]))
    }


def _traced(made: list[dict[str, Any]]) -> Counts:
    sent = [_number(line.get("gen_ai.usage.input_tokens")) or 0 for line in made]
    # None on a line: the provider did not say. Only when none of the calls said is the cell empty.
    read = [n for line in made if (n := _number(line.get("gen_ai.usage.cache_read.input_tokens"))) is not None]
    return Counts(
        calls=len(made),
        input=sum(sent),
        cached=sum(read) if read else None,
        output=sum(_number(line.get("gen_ai.usage.output_tokens")) or 0 for line in made),
        largest_call=max(sent),
    )


def _lean(run_dir: Path) -> tuple[bool | None, str]:
    """Whether the run was started lean and what that turned off, from its checkpoint. None with no checkpoint."""
    from contexer.graph.build import CHECKPOINT_FILE

    inside = run_dir.parent.name == RUNS_DIR and run_dir.parent.parent.name == CONTEXER_DIR
    if not inside or not (run_dir / CHECKPOINT_FILE).is_file():
        return None, ""
    from contexer.graph.resume_point import started_lean

    return said_lean(Lean.from_json(started_lean(_project(run_dir), run_dir.name)))


def said_lean(lean: Lean | None) -> tuple[bool, str]:
    """A row's ``lean`` and ``off`` for what a coding agent was started with."""
    return (False, "") if lean is None else (True, lean.describe())


# --- a file of rows ---------------------------------------------------------------------------------------------


def append_row(path: Path, row: Row) -> None:
    """Add ``row`` to the file as one line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(row.model_dump_json() + "\n")


def read_rows(path: Path) -> list[Row]:
    """Every row of the file. ValueError names the file, and the line that is not a row."""
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path} cannot be read as a file of rows: {exc}") from exc
    rows: list[Row] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            rows.append(Row.model_validate_json(line))
        except ValidationError as exc:
            raise ValueError(f"{path} is not a file of rows: line {number} is not a row ({exc.errors()[0]['msg']})") from exc
    return rows


# --- before and after -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    """One measure over the cases both files have. An empty side is None, and then there is no difference."""

    who: str
    name: str
    before: int | None
    after: int | None

    @property
    def difference(self) -> int | None:
        return None if self.before is None or self.after is None else self.after - self.before

    def words(self) -> str:
        """``-75,000 (-75%)``; '' when a side is empty."""
        change = self.difference
        if change is None:
            return ""
        if not change:
            return "0"
        return f"{change:+,}" + (f" ({change / self.before:+.0%})" if self.before else "")


@dataclass(frozen=True)
class Case:
    """One case in both files: its checks, attempts and the coding agent's fresh input, before and after."""

    name: str
    before: Row
    after: Row


@dataclass
class Comparison:
    before_label: str = ""
    after_label: str = ""
    pairs: list[Case] = field(default_factory=list)
    only_before: list[str] = field(default_factory=list)
    only_after: list[str] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    # Why the difference is not a saving, a sentence for each reason; empty when every case proved as much.
    fewer: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)

    @property
    def cases(self) -> list[str]:
        return [pair.name for pair in self.pairs]

    @property
    def saving(self) -> bool:
        """Whether a lower number here may be called a saving: every shared case proved the same checks or more."""
        return bool(self.pairs) and not self.fewer and not self.unknown

    def verdict(self) -> str:
        if not self.pairs:
            return "Nothing was compared: no case is in both files."
        if self.fewer or self.unknown:
            opening = "Not a saving: fewer checks were proven" if self.fewer else "Cannot be called a saving"
            return f"{opening} ({'; '.join([*self.fewer, *self.unknown])}). Tokens that bought less proof were not saved."
        n = len(self.pairs)
        proven = sum(pair.after.proven or 0 for pair in self.pairs)
        was = sum(pair.before.proven or 0 for pair in self.pairs)
        of = sum(pair.after.checks or 0 for pair in self.pairs)
        more = f", and {proven - was} more" if proven > was else ""
        return (
            f"The same checks were proven in {'the 1 case' if n == 1 else f'all {n} cases'} "
            f"({was} of {of} before{more}): the differences are like for like."
        )

    def markdown(self) -> str:
        """The two tables and the verdict, for a results page."""
        out = [f"Before: {self.before_label}. After: {self.after_label}.", ""]
        out += ["| Who | Measure | Before | After | Difference |", "| --- | --- | --- | --- | --- |"]
        out += [f"| {line.who} | {line.name} | {cell(line.before)} | {cell(line.after)} | {line.words()} |" for line in self.lines]
        out += ["", "| Case | Checks before | Checks after | Attempts before | Attempts after | Fresh input before | Fresh input after |"]
        out += ["| --- | --- | --- | --- | --- | --- | --- |"]
        out += [
            f"| {pair.name} | {proven_of(pair.before)} | {proven_of(pair.after)} | {cell(pair.before.attempts)} | "
            f"{cell(pair.after.attempts)} | {cell(pair.before.coder.input)} | {cell(pair.after.coder.input)} |"
            for pair in self.pairs
        ]
        out += ["", self.verdict()]
        out += [f"\n{sentence}" for sentence in self.left_out()]
        return "\n".join(out) + "\n"

    def left_out(self) -> list[str]:
        """The cases only one file has: named, and in none of the numbers."""
        return [
            f"Only in the {which} file, and not compared: {', '.join(names)}."
            for which, names in (("first", self.only_before), ("second", self.only_after))
            if names
        ]


def cell(value: int | None) -> str:
    """A number as a table shows it; '' for one that was not recorded."""
    return "" if value is None else f"{value:,}"


def proven_of(row: Row) -> str:
    """``7 of 7``; '' when the run replayed nothing."""
    return "" if row.proven is None or row.checks is None else f"{row.proven} of {row.checks}"


def label(rows: Sequence[Row]) -> str:
    """What a file of rows is of: ``lean · opencode (azure/x) · lean · 4 runs``."""

    def said(values: Iterable[str]) -> str:
        return ", ".join(dict.fromkeys(value for value in values if value))

    lean = said("lean" if row.lean else "not lean" for row in rows if row.lean is not None)
    parts = [said(row.configuration for row in rows), said(row.agent or row.model or "" for row in rows), lean]
    return " · ".join([*(part for part in parts if part), f"{len(rows)} run{'' if len(rows) == 1 else 's'}"])


def compare(before: Sequence[Row], after: Sequence[Row]) -> Comparison:
    """Set two files of rows side by side over the cases both have. ValueError when a file has a case twice."""
    first, second = _by_case(before, "first"), _by_case(after, "second")
    found = Comparison(before_label=label(before), after_label=label(after))
    found.pairs = [Case(name, row, second[name]) for name, row in first.items() if name in second]
    found.only_before = [name for name in first if name not in second]
    found.only_after = [name for name in second if name not in first]
    for pair in found.pairs:
        was, now = pair.before, pair.after
        if was.proven is None or now.proven is None:
            found.unknown.append(f"the checks proven are not recorded for {pair.name}")
        elif was.checks != now.checks:
            found.unknown.append(f"{pair.name} replayed {was.checks} checks before and {now.checks} after, which are not the same checks")
        elif now.proven < was.proven:
            found.fewer.append(f"{pair.name}: {proven_of(was)} before, {proven_of(now)} after")
    if found.pairs:
        found.lines = _lines([pair.before for pair in found.pairs], [pair.after for pair in found.pairs])
    return found


def _by_case(rows: Sequence[Row], which: str) -> dict[str, Row]:
    cases: dict[str, Row] = {}
    for row in rows:
        if row.case in cases:
            raise ValueError(f"the {which} file has two rows for {row.case}: a case is compared with one run of it")
        cases[row.case] = row
    return cases


_MEASURES: tuple[tuple[str, str, Callable[[Counts], int | None]], ...] = (
    ("model calls", "sum", lambda counts: counts.calls),
    ("input", "sum", lambda counts: counts.input),
    ("cached input", "sum", lambda counts: counts.cached),
    ("output", "sum", lambda counts: counts.output),
    ("largest call", "max", lambda counts: counts.largest_call),
)


def _lines(before: list[Row], after: list[Row]) -> list[Line]:
    def over(rows: list[Row], pick: Callable[[Row], int | None], how: str = "sum") -> int | None:
        values = [pick(row) for row in rows]
        if any(value is None for value in values):
            return None
        return (max if how == "max" else sum)(value or 0 for value in values)

    lines = [
        Line("all", "checks proven", over(before, lambda row: row.proven), over(after, lambda row: row.proven)),
        Line("all", "attempts", over(before, lambda row: row.attempts), over(after, lambda row: row.attempts)),
    ]
    for name, how, pick in _MEASURES:
        measure = "fresh input" if name == "input" else name

        def of_coder(row: Row, pick: Callable[[Counts], int | None] = pick) -> int | None:
            return pick(row.coder)

        lines.append(Line(CODER, measure, over(before, of_coder, how), over(after, of_coder, how)))
    # An agent that was not asked in a run made no call in it: that is a zero, not an empty cell.
    never = Counts(calls=0, input=0, cached=0, output=0, largest_call=0)
    for agent in sorted({name for row in [*before, *after] for name in row.crew}):
        for name, how, pick in _MEASURES:

            def of_agent(row: Row, pick: Callable[[Counts], int | None] = pick, agent: str = agent) -> int | None:
                return pick(row.crew.get(agent, never))

            lines.append(Line(agent, name, over(before, of_agent, how), over(after, of_agent, how)))
    return lines
