"""A copy of the project's secret files from before a run, so that a run never loses the person's only one.

No snapshot holds such a file (``shadow.py``), and git may not have it either. Before the first coding turn the
bytes of each (``outside.py: secret_files``) are copied under the per-user folder, for its owner only::

    kept/<project hash>/<run id>/0.json           path in the project -> which copy, and its mode
                                 1.json, 2.json   the same, of what each `contexer restore --secrets` wrote over
                                 <sha-256>.key    the bytes, once each, under a name no snapshot takes

A list is written once and never again. A run fills in what is missing and nothing else: a file that changed may
hold what a person typed since. Only a person's command writes over one, after keeping what is there under the next
number. The coding agent runs as the same person and could write here, so nothing read back is believed: a path that
is no secret file inside the project is not written, and bytes that are not the ones a copy is named for are not used.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from contexer.checkpoint.outside import inside, secret_files
from contexer.config.user import contexer_home, home_dir
from contexer.contract.runrecord import project_key
from contexer.secretfiles import is_secret_file

MAX_BYTES = 20_000_000  # a larger file is not copied, and is named: `.key` is also what a presentation is called
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
Files = dict[str, dict[str, Any]]
# How each file is beside a copy, and why: `same`, `missing`, `changed`, `back` (put back just now), or `lost` when
# no command can bring it back.
Found = dict[str, tuple[str, str]]


class KeptSecrets:
    def __init__(self, project: str | Path, run_id: str) -> None:
        if not _RUN_ID.fullmatch(run_id):
            raise ValueError(f"'{run_id}' is not a run id")
        self.project = Path(project).resolve()
        self.folder = contexer_home().resolve() / "kept" / project_key(self.project) / run_id
        self._before: Files | None = None

    def keep(self) -> list[tuple[str, str]]:
        """Copy every secret file as it is now, as number 0. The files that have no copy, and why."""
        if self.files() is None:  # half a list, from a process that was killed while it wrote one
            with contextlib.suppress(OSError):
                (self.folder / "0.json").unlink()
        self._before = self._keep(0, secret_files(self.project))
        return [(path, about["missed"]) for path, about in self._before.items() if "missed" in about]

    def files(self, number: int = 0) -> Files | None:
        """What was kept as ``number``; None when nothing was, or the list cannot be read."""
        if number == 0 and self._before is not None:
            return self._before
        try:
            listed = json.loads((self.folder / f"{number}.json").read_text(encoding="utf-8"))["files"]
            return {path: dict(about) for path, about in listed.items() if _may_write(path)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def versions(self) -> list[int]:
        """The numbers of what restores wrote over, oldest first."""
        return sorted(int(file.stem) for file in self.folder.glob("*.json") if re.fullmatch(r"[1-9]\d{0,8}", file.stem))

    def compare(self, number: int = 0) -> Found:
        return {path: self._now(path, about) for path, about in sorted((self.files(number) or {}).items())}

    def put(self, number: int = 0, *, over: bool = False) -> Found:
        """Put back what is missing; ``over``: what changed too, once what is there is kept under a new number."""
        files, found = self.files(number) or {}, self.compare(number)
        there = [path for path, (how, _why) in found.items() if over and how == "changed"]
        kept = self._keep(max([0, *self.versions()]) + 1, there) if there else {}
        for path in [path for path, (how, _why) in found.items() if how == "missing" or path in kept]:
            try:
                if "missed" in kept.get(path, {}):
                    raise ValueError(f"what is there could not be kept: {kept[path]['missed']}")
                self._write(path, files[path], kept.get(path))
                found[path] = self._now(path, files[path])
                if found[path][0] == "same":
                    found[path] = "back", ""
            except (OSError, ValueError) as exc:
                found[path] = "changed" if os.path.lexists(self.project / path) else "missing", _why(exc)
        return found

    def drop(self) -> None:
        """Delete every copy of this run."""
        if os.path.lexists(self.folder):
            shutil.rmtree(self.folder)
        with contextlib.suppress(OSError):
            self.folder.parent.rmdir()  # only when it was the last run of the project

    def _now(self, path: str, about: dict[str, Any]) -> tuple[str, str]:
        here = self.project / path
        there, link = os.path.lexists(here), os.readlink(here) if here.is_symlink() else None
        if "missed" in about:
            return ("same", "") if _seen(here) == about.get("seen") else ("lost", str(about["missed"]))
        if there and link == about.get("link") and _digest(here) == about.get("copy"):
            return "same", ""
        if not inside(self.project, path):
            return "lost", "a link leads out of the project"
        if ("copy" in about or "link" not in about) and self._bytes(about) is None:
            return "lost", "its copy is gone or was changed"
        if link is None and here.is_dir():
            return "lost", "a folder has its name now"
        if link is not None and link == about.get("link"):  # behind it can be outside the project: nothing is written there
            return "lost", "it is a link and the file behind it changed"
        return ("changed" if there else "missing"), ""

    def _keep(self, number: int, paths: Iterable[str]) -> Files:
        files: Files = {}
        try:
            if self.folder.is_relative_to(self.project):
                raise ValueError("Contexer's own folder, CONTEXER_HOME, is inside the project")
            home_dir()
            for folder in (self.folder.parent.parent, self.folder.parent, self.folder):
                folder.mkdir(mode=0o700, exist_ok=True)
            for path in sorted(paths):
                try:
                    files[path] = self._copy(path)
                except (OSError, ValueError) as exc:
                    files[path] = {"missed": _why(exc), "seen": _seen(self.project / path)}
            listed = {"project": str(self.project), "files": files}
            create(self.folder / f"{number}.json", json.dumps(listed, indent=1).encode("utf-8"))
        except (OSError, ValueError) as exc:  # a copy that no list names cannot be found again
            files = {path: {"missed": _why(exc), "seen": _seen(self.project / path)} for path in sorted(paths)}
        return files

    def _copy(self, path: str) -> dict[str, Any]:
        here = self.project / path
        if not inside(self.project, path):
            raise ValueError("a link leads out of the project")
        about: dict[str, Any] = {"link": os.readlink(here)} if here.is_symlink() else {}
        if about and not here.is_file():  # it leads to nothing, or to a folder
            return about
        status = here.stat()
        if status.st_size > MAX_BYTES:
            raise ValueError(f"it is over {MAX_BYTES // 1_000_000} MB")
        data = here.read_bytes()
        about |= {"copy": hashlib.sha256(data).hexdigest(), "mode": stat.S_IMODE(status.st_mode)}
        if self._bytes(about) is None:
            self._copy_of(about).unlink(missing_ok=True)
            create(self._copy_of(about), data)
        return about

    def where(self, path: str, number: int) -> str:
        """Which file holds the copy, when it is good. For the terminal only: its name is a digest of the secret."""
        about = (self.files(number) or {}).get(path, {})
        return f". Its copy is {self._copy_of(about)}" if self._bytes(about) is not None else ""

    def _copy_of(self, about: dict[str, Any]) -> Path:
        return self.folder / f"{about.get('copy')}.key"

    def _bytes(self, about: dict[str, Any]) -> bytes | None:
        named = re.fullmatch(r"[0-9a-f]{64}", str(about.get("copy")))
        return self._copy_of(about).read_bytes() if named and _digest(self._copy_of(about)) == about["copy"] else None

    def _write(self, path: str, about: dict[str, Any], over: dict[str, Any] | None) -> None:
        """Write one file. ``over``: what was kept of the one that is there, which must still be that one."""
        target, data, mode = self.project / path, self._bytes(about), about.get("mode")
        if data is None and "link" not in about:
            raise ValueError("its copy is gone or was changed")
        target.parent.mkdir(parents=True, exist_ok=True)
        if over is not None:
            if _digest(target) != over.get("copy"):
                raise ValueError("it was changed again while this ran")
            if not target.is_symlink():
                os.chmod(target, 0o600)  # Windows removes no read-only file
            target.unlink()
        if "link" in about:
            os.symlink(str(about["link"]), target)
        elif data is not None:
            create(target, data, mode & 0o777 if isinstance(mode, int) else 0o600)


def create(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Make a new file. It raises when anything is there, a link too, and leaves nothing of a file it could not finish."""
    handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(path, mode)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(path)
        raise


def every_copy() -> list[tuple[str, str, Path, list[str]]]:
    """Each run's copy, of every project: the project's path ('' when the list cannot be read), the run, the folder, the files."""
    found: list[tuple[str, str, Path, list[str]]] = []
    for folder in sorted((contexer_home().resolve() / "kept").glob("*/*")):
        try:
            listed = json.loads((folder / "0.json").read_text(encoding="utf-8"))
            found.append((str(listed["project"]), folder.name, folder, sorted(listed["files"])))
        except (OSError, ValueError, KeyError, TypeError):
            found.append(("", folder.name, folder, []))
    return found


def _may_write(path: str) -> bool:
    """Whether a path read back from a list is one that can have been written there."""
    if os.name == "nt" and ("\\" in path or ":" in path):  # elsewhere both are part of a name
        return False
    return not any(part in ("", ".", "..") or part.lower() == ".git" for part in path.split("/")) and is_secret_file(path)


def _digest(file: Path) -> str | None:
    try:
        return hashlib.sha256(file.read_bytes()).hexdigest() if file.stat().st_size <= MAX_BYTES else None
    except OSError:
        return None


def _seen(file: Path) -> str:
    try:
        status = os.lstat(file)
        return f"{status.st_size}:{status.st_mtime_ns}"
    except OSError:
        return ""


def _why(exc: Exception) -> str:
    return exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
