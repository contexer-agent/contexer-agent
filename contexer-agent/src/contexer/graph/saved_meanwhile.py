"""What was saved in the project while it held the code as it was found (#418).

That code is there for some seconds to minutes (``found_code.py``), and after a kill until somebody puts the attempt's files
back. Who works in the project then saves into files that are about to go. So first each file is compared with both: one that is
neither as it was found nor as the attempt has it was written since. It is kept in the snapshot ``<run>/during-asked``. Then

* a file that neither has stays where it is, and no later restore of the run removes it (``ShadowRepo.made_meanwhile``), unless
  the files that go in have one at that path or in its way;
* any other is as in the attempt again, one that was deleted too, and is named with the command that brings it back.

Whether a person or the app wrote a file cannot be told, so the line says so. What no snapshot holds is not in question, and no
restore touches it: logs, build folders, what git ignores, files that hold secrets.
"""

from __future__ import annotations

from pathlib import Path

from contexer.checkpoint import MEANWHILE, ShadowRepo
from contexer.checkpoint.ignored import fold
from contexer.checkpoint.outside import named
from contexer.controller.shared import LOCK_FILES


def keep_saved(shadow: ShadowRepo, run: str, now: str = "") -> bool:
    """Before the files of an attempt go back: keep what was saved since the code as it was found was put in. Whether anything was.

    ``now`` is a snapshot of the files as they are, for who has one. A run that was killed in the middle of this does it again.
    """
    found, held = shadow.resolve(f"{run}/0"), shadow.resolve(f"{run}/asked")
    if found is None or held is None:
        return False
    now = now or shadow.snapshot()
    saved = shadow.unlike(now, found, held)
    if not any(Path(path).name == "package.json" for path in saved):
        saved = {path for path in saved if Path(path).name not in LOCK_FILES}  # the install made for the question writes it
    if saved:
        known = {fold(path) for path in shadow.paths(found) | shadow.paths(held)}
        shadow.keep_meanwhile(run, now, saved, {path for path in saved & shadow.paths(now) if fold(path) not in known})
    return bool(saved)


def what_became(shadow: ShadowRepo, run: str, put: str, as_in: str) -> str:
    """What the restore of the snapshot ``put`` made of all that was saved in such a time of ``run``, in a line; '' when nothing was.

    ``as_in`` says which snapshot that is: "in attempt 2".
    """
    found, then = shadow.resolve(f"{run}/0"), shadow.resolve(f"{run}/{MEANWHILE}")
    if found is None or then is None:
        return ""
    saved, now = shadow.unlike(then, found), shadow.snapshot()
    gone = saved & shadow.unlike(now, then) - shadow.unlike(now, put)  # a new file may have been edited again since
    said = ["While the project held the code as it was found, somebody or the app saved files in it."]
    if kept := sorted((saved - gone) & shadow.paths(now)):
        said.append(f"{named(kept)} {'is' if len(kept) == 1 else 'are'} kept.")
    if gone:
        said.append(
            f"{named(sorted(gone))} {'is' if len(gone) == 1 else 'are'} as {as_in} again: `contexer restore {run} --{MEANWHILE}` brings back what was saved."
        )
    return " ".join(said)
