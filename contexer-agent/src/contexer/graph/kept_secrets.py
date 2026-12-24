"""When a run copies the project's secret files and puts missing ones back (``checkpoint/kept.py`` holds the copy).

All of it runs on the loop's own thread, never in a worker: after a Ctrl+C a worker would go on writing beside the
code that ends the run.
"""

from __future__ import annotations

from collections.abc import Sequence

from contexer.checkpoint.kept import Found, KeptSecrets
from contexer.checkpoint.outside import secret_files
from contexer.graph.context import RunContext
from contexer.secretfiles import is_secret_file


def _kept(ctx: RunContext) -> KeptSecrets:
    ctx.kept = ctx.kept or KeptSecrets(ctx.project, ctx.run.run_id)
    return ctx.kept


def keep_before_the_first_turn(ctx: RunContext, *, begun: bool) -> None:
    """Copy the secret files once in a run. ``begun``: a turn ran already, so what is there now is not from before it."""
    if _kept(ctx).files() is not None:
        return
    if begun:
        ctx.event("strategy", "This run has no copy of the files that hold secrets from before its first turn: one changed or deleted since is not put back.")
        return
    missed = [f"{path} ({why})" for path, why in _kept(ctx).keep()]
    if missed:
        ctx.event("strategy", f"Not copied before the first turn, so not put back if the coding agent changes or deletes it: {named(missed)}.")


def put_back_missing(ctx: RunContext, outside: Sequence[str] = (), *, ended: bool = False) -> tuple[str, list[str]]:
    """At an end, a stop and a resume: what to say of the secret files, and what is still not as it was before the run.

    ``outside``: what the run's turns changed that no snapshot holds, installed packages and databases among it.
    """
    kept = _kept(ctx)
    found = kept.put()
    if kept.files() is None:
        found = {path: ("lost", "no copy was made before the run") for path in outside if is_secret_file(path)}
    as_before = {path for path, (how, _why) in found.items() if how in ("same", "back")}
    remains = sorted({*outside, *changed_since_the_start(ctx)} - as_before)
    if ended and len(as_before) == len(found) and not kept.versions():
        kept.drop()
    return _line(ctx.run.run_id, found), remains


def changed_since_the_start(ctx: RunContext) -> list[str]:
    """The secret files that are not as they were before the run, and those made since. Empty when nothing was copied."""
    files = _kept(ctx).files()
    if files is None:
        return []
    return sorted({path for path, (how, _why) in _kept(ctx).compare().items() if how != "same"} | (secret_files(ctx.project).keys() - files.keys()))


def _line(run_id: str, found: Found) -> str:
    """What a run says of the secret files, by name; '' when all are as they were. A command is named only where it can work."""
    by = {how: [f"{path} ({why})" if why else path for path, (is_now, why) in found.items() if is_now == how] for how in ("back", "missing", "changed", "lost")}
    said = [
        f"Put back, because it was gone: {named(by['back'])}." if by["back"] else "",
        f"Gone, and could not be put back: {named(by['missing'])}." if by["missing"] else "",
        f"Changed since the run began, and left as it is: {named(by['changed'])}." if by["changed"] else "",
        f"`contexer restore {run_id} --secrets` puts back what was there before the run and keeps what is there now." if by["missing"] or by["changed"] else "",
        f"Not as before the run, and Contexer cannot put it back: {named(by['lost'])}." if by["lost"] else "",
    ]
    return " ".join(filter(None, said))


def named(paths: Sequence[str]) -> str:
    return ", ".join(paths[:6]) + (f" and {len(paths) - 6} more" if len(paths) > 6 else "")
