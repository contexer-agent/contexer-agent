"""When a run copies the project's secret files and puts missing ones back (``checkpoint/kept.py`` holds the copy).

All of it runs on the loop's own thread, never in a worker: after a Ctrl+C a worker would go on writing beside the
code that ends the run.
"""

from __future__ import annotations

import contextlib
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


def _put(ctx: RunContext) -> Found:
    """Put back what is missing. The app may have loaded its files without it: it is started again before the next check (#341)."""
    found = _kept(ctx).put()
    if ctx.app is not None and any(how == "back" for how, _why in found.values()):
        ctx.app.files_changed = True
    return found


def put_back_missing(ctx: RunContext) -> list[str]:
    """After each turn, before the checks, and at a resume. No command is named: a restore is refused while the run works."""
    back = [path for path, (how, _why) in _put(ctx).items() if how == "back"]
    if back:
        ctx.event("revert", f"Put back as it was before the run, because it was gone: {named(back)}.")
    return back


def put_back_at_the_end(ctx: RunContext, outside: Sequence[str], earlier: Sequence[str]) -> tuple[str, list[str], bool]:
    """At an end and a stop: what to say of the secret files, what is still not as it was before the run,
    and whether any was put back just now.

    ``outside``: what the run's turns changed that no snapshot holds, installed packages and databases among it.
    ``earlier``: what was put back after a turn.
    """
    kept, found = _kept(ctx), _put(ctx)
    put_back = any(how == "back" for how, _why in found.values())
    if kept.files() is None:
        found = {path: ("lost", "there is no copy of it from before the run") for path in outside if is_secret_file(path)}
    found |= {path: ("back", "") for path in earlier if found.get(path) == ("same", "")}
    as_before = {path for path, (how, _why) in found.items() if how in ("same", "back")}
    said, inside = _line(ctx.run.run_id, found), changed_inside(ctx)
    unread = ctx.shadow.unread_inside()
    if known := [path for path in inside if path not in unread]:
        own = "a git repository of its own" if len(known) == 1 else "git repositories of their own"
        said = f"{said} Changed since the run began, by the agent or by you, and left as it is: {named(known)} ({own}).".strip()
    if unread:
        own = "a git repository of its own" if len(unread) == 1 else "git repositories of their own"
        said = f"{said} Could not be read, so a change since the run began would not be known: {named(unread)} ({own}).".strip()
    return said, sorted({*outside, *changed_since_the_start(ctx), *inside} - as_before), put_back


def changed_inside(ctx: RunContext) -> list[str]:
    """The git repositories inside the project that are not as they were when the run began (#466)."""
    began = ctx.shadow.resolve(f"{ctx.run.run_id}/0")
    return ctx.shadow.changed_inside(began) if began is not None else []


def drop_when_as_before(ctx: RunContext) -> None:
    """The last act of a run: delete the copy when the project holds all that is in it."""
    kept = _kept(ctx)
    if kept.files() is not None and not kept.versions() and all(how == "same" for how, _why in kept.compare().values()):
        with contextlib.suppress(OSError):  # `runs prune` finds what is left
            kept.drop()


def changed_since_the_start(ctx: RunContext) -> list[str]:
    """The secret files that are not as they were before the run, and those made since. Empty when nothing was copied."""
    files = _kept(ctx).files()
    if files is None:
        return []
    return sorted({path for path, (how, _why) in _kept(ctx).compare().items() if how != "same"} | (secret_files(ctx.project).keys() - files.keys()))


def _line(run_id: str, found: Found) -> str:
    """What a run says of the secret files, by name; '' when all are as they were. A command is named only where it can work."""
    said = []
    for how, words in (
        ("back", "Put back as it was before the run, because it was gone"),
        ("missing", "Gone, and could not be put back"),
        ("changed", "Changed since the run began, by the agent or by you, and left as it is"),
        ("lost", "Not as before the run, and Contexer cannot put it back"),
    ):
        paths = [f"{path} ({why})" if why else path for path, (is_now, why) in found.items() if is_now == how]
        said += [f"{words}: {named(paths)}."] if paths else []
        if how == "changed" and any(is_now in ("missing", "changed") for is_now, _why in found.values()):
            said.append(f"To go back to the version from before the run: `contexer restore {run_id} --secrets` (it saves a copy of the present one first).")
    return " ".join(said)


def named(paths: Sequence[str]) -> str:
    return ", ".join(paths[:6]) + (f" and {len(paths) - 6} more" if len(paths) > 6 else "")
