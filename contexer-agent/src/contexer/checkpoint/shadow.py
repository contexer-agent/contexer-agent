"""Per-attempt snapshots in a private git repository.

The snapshot repository lives at ``.contexer/shadow.git`` with the project as
its work tree, so it:

* works for directories that are not git repositories at all;
* never touches the user's own ``.git``, branches, index or stash;
* captures edits however they were made (agent tools, shell commands,
  package installs), because it reads the files, not an agent's log.

Restoring never deletes ignored files (``node_modules``) or files that hold
secrets (``secretfiles.is_secret_file``, ignored or not): they are never part of
a snapshot. Files created after the snapshot that are *not*
ignored are removed, which is what makes a revert a real revert.
It deletes and writes over only what a snapshot holds: what else stands in
the way of a file stays, and is named (``there.py``). What the run's first snapshot
left out is in no later one, whatever an ignore file says by then (``begin``).
A snapshot holds no file of a git repository inside the project, and a restore changes no file that is there: each
snapshot notes what was in it (``repositories``), so that a change there can be named.

The repository is a folder in the project, so the coding agent can write to it.
Before each git call its settings are put back to Contexer's own, and no
attributes file is read: a filter driver an attribute names is a program git
would run on every file, and its output would be what the snapshot holds.
"""

from __future__ import annotations

import contextlib
import copy
import fnmatch
import functools
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from pathlib import Path

from contexer.checkpoint import databases
from contexer.checkpoint.ignored import among, fold, ignored_now, left_out_now
from contexer.checkpoint.outside import changed, files_digest, inside, named
from contexer.checkpoint.there import REPOSITORY, in_the_way, is_there, junction, junctions_in
from contexer.procutil import AS_STORED, REPOSITORY_TOKENS, run_to_the_end, to_the_end
from contexer.secretfiles import is_secret_file, is_template

SHADOW_DIR = Path(".contexer") / "shadow.git"

# Env files, as git ignore patterns, and what OpenCode is told to refuse. They do not decide what a snapshot may
# hold: ``secretfiles.is_secret_file`` does, for every path, before each `git add` (``ShadowRepo._stage``). A
# pattern cannot say that rule, and a project's own `.gitignore` wins over a pattern (`!.env.production`).
SECRET_FILES = (".env", ".env.local", ".env.*.local", ".dev.vars")
# Templates that `.env.*.local` would leave out: they hold no value (``secretfiles.is_template``).
_TEMPLATES = ("!.env.example.local", "!.env.sample.local", "!.env.template.local")
# Folders that a coding agent's own tools write into a project, at any depth. None is the agent's work, and each
# can hold what a signed-in page showed, so none reaches a snapshot, a diff, a revert or a hand-over.
TOOL_LEFTOVERS = (
    ".playwright-mcp",  # the Playwright MCP server: page-*.yml (the page as text) and console-*.log. Seen pushed to a public repository
    "playwright-report",  # Playwright's test runner: an HTML report with the screenshots and traces in it
    "test-results",  # Playwright's test runner: traces, screenshots and videos of each test
)
# Not here: .opencode/. `contexer init --agent opencode` writes .opencode/plugins/contexer.js, which is the project's to commit.

# A local database, and the files SQLite keeps beside it. A `-wal` holds rows that are not in the main file yet, so
# it is as private as the database, and an older one put back beside a newer database takes rows out of it.
DATABASES = (".db", ".sqlite", ".sqlite3")
_LOGS = (*databases.LOGS, "-shm")  # the last holds no rows: SQLite makes it anew
_LOCAL_DATA = tuple(f"*{ending}{beside}" for ending in DATABASES for beside in ("", *_LOGS))
_NO_LOGS = tuple(f":(exclude,icase,glob)**/*{ending}{log}" for ending in DATABASES for log in _LOGS)
_FILE_MODES = ("100644", "100755")
# Letters beyond ASCII stand in a name as they are: git writes "gr\\303\\266..." otherwise, which no file is called.
# A name with a control character or a quote in it stays quoted.
_AS_NAMED = ("-c", "core.quotePath=false")
_LOG = re.compile(rf"(?:{'|'.join(map(re.escape, DATABASES))})(-wal|-shm|-journal)$", re.IGNORECASE)

# Heavy or generated directories that should never be snapshotted, even in a
# project with no .gitignore of its own.
DEFAULT_EXCLUDES = (
    "/.contexer/",
    "node_modules/",
    ".next/",
    ".nuxt/",
    ".svelte-kit/",
    ".turbo/",
    ".vercel/",
    ".cache/",
    "dist/",
    "coverage/",
    ".venv/",
    "venv/",
    "__pycache__/",
    "*.log",
    # Files that hold secrets or local data. A project with no .gitignore still must not lose them on a revert,
    # and they must never reach a diff, a prompt or a pull request.
    *SECRET_FILES,
    *_TEMPLATES,
    *_LOCAL_DATA,
    *(f"{folder}/" for folder in TOOL_LEFTOVERS),
)
# Paths git ignored at some snapshot of this project. Once here, a path stays out of every later snapshot.
_SHORT_NAME = re.compile(r"~\d")  # `UPLOAD~1`: Windows opens a file by this name as well, and lists it by its own
_FROZEN_FILE = "contexer-frozen"
_MAX_FROZEN = 5000
# There once the person's own repository has been asked what it ignores (``_freeze_ignored``).
_ASKED_FILE = "contexer-asked-repository"
# Folders that `DEFAULT_EXCLUDES` names as such: not searched for junctions (``ShadowRepo._digest_of``).
_NOT_LOOKED_INTO = frozenset({".git", *(pattern.strip("/") for pattern in DEFAULT_EXCLUDES if pattern.endswith("/"))})
# What a run may be called where its snapshots are listed or dropped: one ref-name component, nothing git reads as a pattern.
_RUN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_PRUNE_PROGRAM = "gc.recentObjectsHook"
# After a run's id, with a number: what was saved in the project one time it held the code as it was found (``graph/saved_meanwhile.py``).
MEANWHILE = "during-asked"

# The last line of a snapshot's message: what was in each repository inside the project (``ShadowRepo.repositories``).
_INSIDE = "Repositories inside the project: "
# Ends the digest of a repository in which git could not read a folder. Two of them alike say nothing of that folder.
_UNREAD = " could not be read"

_IDENTITY = {
    "GIT_AUTHOR_NAME": "contexer",
    "GIT_AUTHOR_EMAIL": "contexer@localhost",
    "GIT_COMMITTER_NAME": "contexer",
    "GIT_COMMITTER_EMAIL": "contexer@localhost",
}


class SnapshotError(Exception):
    """A git operation on the snapshot repository failed."""


class PartlyRestored(SnapshotError):
    """git could not replace a file, which its words name, and went on with the others."""


def left_out(name: str) -> bool:
    """True when ``name`` holds secrets (``secretfiles.is_secret_file``) or ``DEFAULT_EXCLUDES`` covers it.

    ``name`` is a path in the project with forward slashes. The one reading of the list outside git: what
    the Intent agent is not shown of the reset command's files, what a check may not upload, and what the
    map of the repository leaves out. What git ignores is asked of git (``ignored_by_git``).
    """
    if is_secret_file(name):
        return True
    # Compared in lower case: on Windows and macOS `.ENV` opens `.env`.
    *folders, file = name.lower().split("/")
    for pattern in DEFAULT_EXCLUDES:
        if pattern in SECRET_FILES and is_template(file):
            continue
        wanted = pattern.strip("/").lower()
        if pattern.endswith("/"):
            within = folders[:1] if pattern.startswith("/") else folders
            if any(fnmatch.fnmatchcase(folder, wanted) for folder in within):
                return True
        elif any(fnmatch.fnmatchcase(part, wanted) for part in (*folders, file)):
            return True
    return False


def ignored_by_git(project: str | Path, paths: Sequence[str]) -> set[str]:
    """Which of ``paths`` (in the project, forward slashes) the person's own repository ignores.

    Every ignore file of that repository is read, those above the project folder too. A file that is in git
    already is never one of them. Empty when the project is in no repository, or git cannot say: then
    ``left_out`` is the only rule. No program a repository's settings name is started (``_NO_PROGRAMS``).
    """
    if not paths:
        return set()
    env = {name: value for name, value in os.environ.items() if name not in REPOSITORY_TOKENS}
    try:
        proc = run_to_the_end(
            ["git", *_NO_PROGRAMS, "check-ignore", "--stdin", "-z"],
            cwd=Path(project), env=env, input="\0".join(paths), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if proc.returncode != 0:  # 1 when it ignores none of them; 128 outside a repository
        return set()
    return {path for path in proc.stdout.split("\0") if path} & set(paths)


def unsafe_work_tree(path: str | Path) -> str | None:
    """Why ``path`` must not be snapshotted, if it must not: a home folder or a drive root holds far
    more than an app, and a snapshot would copy all of it."""
    resolved = Path(path).resolve()
    if resolved == Path(resolved.anchor):
        return f"{resolved} is the root of a drive"
    if resolved == Path.home().resolve():
        return f"{resolved} is your home folder"
    return None


def _named_in(listed: str) -> list[str]:
    return [line for line in listed.split("\n") if line]


def _literal(path: str) -> str:
    """``path`` as an ignore pattern that means it alone."""
    return re.sub(r"([\\*?\[\]!# ])", r"\\\1", path)


def _before_log(name: str) -> str:
    """The database whose log ``name`` can be, where that has a name of another kind than ``DATABASES``; '' when none."""
    name = next((name[: -len(log)] for log in _LOGS if name.endswith(log)), "")
    return "" if name.lower().endswith(DATABASES) else name


def _with_their_wal(logs: set[str], known: Collection[str]) -> set[str]:
    """``logs`` without each ``-shm`` that has no ``-wal`` beside it, there or in ``known``: SQLite makes none alone."""
    return {path for path in logs if not path.endswith("-shm") or (wal := f"{path[: -len('-shm')]}-wal") in logs or wal in known}


class ShadowRepo:
    """Snapshots and restores one project directory.

    ``run`` is the run whose snapshots are taken or gone back to: what was there when it began is in its record. Without
    one, or for a run nobody noted it for, git's word of now is taken. ``say`` hears what is left out, or not put back.
    """

    def __init__(self, project_dir: str | Path, run: str = "", say: Callable[[str], object] | None = None) -> None:
        self.work_tree = Path(project_dir).resolve()
        self.git_dir = self.work_tree / SHADOW_DIR
        self._format = "sha1"  # the object format, as `git init` chose it (`_seal`)
        self._clean: dict[str, str] = {}  # snapshot -> the same with no secret file in it (`_without_secrets`)
        self.say = say
        self._said: set[str] = set()
        self.left_out: list[str] | None = None  # what the run's first snapshot left out; None: not known
        self.links: dict[str, str] = {}  # the junctions there when the run began (``fold``) -> where they led
        self.made_links: list[str] = []  # those the run made or led elsewhere, as the last snapshot found them
        # Databases with a name of another kind than ``DATABASES``: told by their first bytes, and looked into only where a log is
        # beside one (``_learn``, ``_look_into``). ``_logs_by_bytes``: the files beside one that are told to be a log in the same way;
        # another file there is a file like any other. ``_beside_logs``: what has one on the disk, as the last snapshot found it.
        self._by_bytes: set[str] = set()
        self._beside_logs: set[str] = set()
        self._logs_by_bytes: set[str] = set()
        self._called_logs: dict[str, tuple[set[str], set[str]]] = {}  # a snapshot -> its files that are called like a log, and those that are one
        self._told: dict[tuple[str, str], bool] = {}  # a blob and the end of its name -> whether it is such a log ("": a database)
        self._inside: set[str] = set()  # the repositories inside the project, as the last snapshot found them: `lib/`
        self._unread: set[str] = set()  # those of which it is not known whether they changed, as ``changed_inside`` found them
        self.made_meanwhile: set[str] = set()  # files somebody made while the run had put other code in: in no later snapshot, as what is left out
        if run:
            self._read(run)
            self.made_meanwhile = self._made_meanwhile(run)

    # -- public API ---------------------------------------------------------------

    def snapshot(self, ref: str | None = None, message: str = "contexer snapshot") -> str:
        """Record the current files; return the snapshot's commit id.

        A database that the project keeps in git is recorded with its log (``databases.read``): the newest rows
        are in there, and without it the file alone can be half a transaction.
        """
        self._ensure()
        logs = self._stage()
        self._index(logs)
        tree = self._git("write-tree").strip()
        self._forget(list(logs))  # `tree` does not count them
        noted = f"{message}\n\n{_INSIDE}{json.dumps(self.repositories())}"
        commit = self._git("commit-tree", tree, given=noted).strip()  # not in the command line, which has a length limit
        if ref:
            self.keep(ref, commit)
        return commit

    def repositories(self) -> dict[str, str]:
        """The git repositories inside the project, as the last snapshot found them (`lib/`) -> a digest of the files in each.

        A snapshot holds the commit one is on, and nothing when it has none. What its own ignore files leave out does not
        count. None of its settings is read: the agent can have written them.
        """
        found = {path: self._digest_of(path) for path in sorted(self._inside) if self._is_there(path)}
        return {path: digest for path, digest in found.items() if digest}

    def unsubmodules(self) -> list[str]:
        """Those of ``repositories`` that the person's own repository does not have as a submodule."""
        if not self._inside:
            return []
        listed = self._ask_repository("ls-files", "--stage", "-z") or ""
        theirs = {fold(f"{entry.partition(chr(9))[2]}/") for entry in listed.split("\0") if entry.startswith(REPOSITORY)}
        return sorted(path for path in self._inside if fold(path) not in theirs)

    def changed_inside(self, commit: str) -> list[str]:
        """The repositories inside the project whose files are not as they were when the snapshot ``commit`` was taken.

        Empty for one of an earlier version, which does not say. Call it after a snapshot: that finds those made since.
        """
        last = self._git("show", "--no-patch", "--format=%B", commit).strip().rpartition("\n")[2]
        try:
            then = json.loads(last.removeprefix(_INSIDE)) if last.startswith(_INSIDE) else None
        except ValueError:
            then = None
        self._unread = set()
        if not isinstance(then, dict):
            return []
        before = {str(path): str(digest) for path, digest in then.items()}
        now = {path: digest for path in {*before, *self._inside} if self._is_there(path) and (digest := self._digest_of(path))}
        self._unread = {path for path, digest in now.items() if _UNREAD in digest or _UNREAD in before.get(path, "")}
        return changed(before, now)

    def unread_inside(self) -> list[str]:
        """Those ``changed_inside`` cannot answer for, as git could not read a folder in them, then or now. Some are in its answer too."""
        return sorted(self._unread)

    def _is_there(self, folder: str) -> bool:
        """Whether ``folder`` is one in the project, and not behind a link the run made."""
        path = self.work_tree / folder
        return is_there(path) and not path.is_file() and not path.is_symlink() and inside(self.work_tree, folder) and folder.rstrip("/") not in self.made_links

    def _digest_of(self, folder: str) -> str:
        """Which files are in the repository ``folder`` is asked of git with an empty index and without that repository.

        '' when it is gone by now. It never fails: the coding agent can make a folder that git cannot read, and no snapshot or
        restore may stop for that. The digest says so then (``_UNREAD``). A junction counts as one file: behind it can be the
        folder it is in, or one outside the project.
        """
        root, unread = self.work_tree / folder, ""
        try:
            files = junctions_in(root, _NOT_LOOKED_INTO)
        except OSError:
            return f"{files_digest(root, [])}{_UNREAD}"
        links = [*files]
        pending = [""]
        with tempfile.TemporaryDirectory(prefix="contexer-") as scratch:
            while pending:
                at = pending.pop()
                without = [f"--exclude={pattern}" for pattern in (*DEFAULT_EXCLUDES, *(f"/{_literal(link[len(at) :])}" for link in links if link.startswith(at)))]
                try:
                    listed = self._git(
                        "-c", "core.longPaths=true", "ls-files", "--others", "-z", "--exclude-per-directory=.gitignore", *without,
                        index=Path(scratch) / "index", tree=root / at, errors="surrogateescape",
                    )  # fmt: skip
                except SnapshotError:
                    unread = _UNREAD if is_there(root / at) else unread
                    continue
                for path in listed.split("\0"):
                    if path.endswith("/"):  # another one in it
                        pending.append(at + path)
                    elif path:
                        files.append(at + path)
        return files_digest(root, files) + unread if is_there(root) else ""

    def keep(self, ref: str, commit: str) -> None:
        self._git("update-ref", f"refs/contexer/{ref}", commit)

    def _read(self, run: str) -> None:
        """Take up what the record of ``run`` says was there when it began. Without one, nothing is known."""
        from contexer.contract.runrecord import RecordError, read_record  # its package imports this module

        try:
            began = read_record(self.work_tree, run)
        except (RecordError, ValueError) as exc:
            self._tell(f"What was in the project when run {run} began cannot be read ({exc}), so this goes by what git ignores now.")
            return
        if began is not None:
            self.left_out, self.links = began.left_out, began.links

    def keep_meanwhile(self, run: str, now: str, saved: Collection[str], made: Collection[str]) -> None:
        """Keep the files ``saved``, as the snapshot ``now`` has them, in the next ``<run>/during-asked-<number>``: the run's first
        snapshot with only such files in it. Its message names those that were ``made`` then, for whoever opens this run later."""
        found = self.resolve(f"{run}/0") or now
        self.keep(f"{run}/{MEANWHILE}-{self.times_kept(run) + 1}", self.with_files(found, now, saved, json.dumps(sorted(made))))
        self.made_meanwhile |= {*made}

    def times_kept(self, run: str) -> int:
        """The number of the newest ``<run>/during-asked-<number>``; 0 for none."""
        if not _RUN_NAME.fullmatch(run):
            return 0
        return max((int(ref.rpartition("-")[2]) for ref in self.run_refs(run) if re.fullmatch(rf"{MEANWHILE}-[0-9]{{1,6}}", ref.partition("/")[2])), default=0)

    def _made_meanwhile(self, run: str) -> set[str]:
        """The files that ``keep_meanwhile`` noted as made. Never one that was there when the run began: that is in the run's diff."""
        found: set[str] = set()
        for number in range(1, self.times_kept(run) + 1):
            kept = self.resolve(f"{run}/{MEANWHILE}-{number}")
            with contextlib.suppress(SnapshotError, ValueError):
                made = json.loads(self._git("show", "--no-patch", "--format=%B", kept)) if kept else None
                found |= self._names(kept).intersection(map(str, made if isinstance(made, list) else ()))
        began = self.resolve(f"{run}/0") if found else None
        there = {fold(path) for path in self._names(began)} if began else set[str]()
        return {path for path in found if fold(path) not in there}

    def made_there(self) -> list[str]:
        """Those of ``made_meanwhile`` that are still in the project."""
        return sorted(path for path in self.made_meanwhile if os.path.lexists(self.work_tree / path))

    def whole(self) -> ShadowRepo:
        """The same project, with the files of ``made_meanwhile`` in its snapshots as any other: for the undo of a restore."""
        every = copy.copy(self)
        every.made_meanwhile = set()
        return every

    def begin(self) -> None:
        """Right after a run's first snapshot, before any agent runs: what that left out is the person's.

        It stays out of every later snapshot, so no diff shows it and going back does not delete it. The junctions there now
        are folders of the project, as git has them; one made later is left out (``_left_apart``).
        """
        self.left_out, self.links = self.beside_snapshot()

    def beside_snapshot(self) -> tuple[list[str], dict[str, str]]:
        """What the snapshot that was just taken left out, and the junctions in it -> where they lead (``left_out``, ``links``).

        A path that the snapshot holds is never one of the first.
        """
        ignored = left_out_now(self.work_tree, lambda *args: self._git(*args, errors="surrogateescape")) or []
        links = {fold(folder): target for folder, target in self._junctions(self._entries()).items()}
        return sorted({*ignored, *(self.left_out or ())}), links

    def tree(self) -> str:
        """The id of the current files as a tree: the same files give the same id. Records no snapshot."""
        self._ensure()
        self._stage()
        return self._git("write-tree").strip()

    def restore(self, commit: str) -> list[str]:
        """Make the work tree match ``commit`` (ignored files and secret files are left alone).

        A database that differs, in its file or its log, is replaced or removed together with its log
        (``databases.put``); one that does not is not touched, because an app may be using it. Returns what is left as it is
        because a program has it open, where that keeps a file from being replaced (Windows): a database, or a file made since.
        A file is not put back where something stands that the index does not hold as it is now; that is said.
        One of ``made_meanwhile`` is in no snapshot and stays, also where ``commit`` has a file there. So does all that is in a
        repository inside the project; when that is not as it was, it is said.
        """
        left = self._restore(commit)
        if self.say is not None:
            self._say_what_is_inside(commit)
        return left

    def _say_what_is_inside(self, commit: str) -> None:
        """After a restore: the repositories inside the project that are not as they were, and those made since in a folder of it."""
        moved = self.changed_inside(commit)
        unread = self.unread_inside()
        if other := [path for path in moved if path not in unread]:
            one = len(other) == 1
            self._tell(
                f"Not put back: {named(other)}, {'a git repository' if one else 'git repositories'} of {'its' if one else 'their'} own inside the "
                f"project. Files in {'it' if one else 'them'} changed after this snapshot was taken, and no snapshot holds them."
            )
        if unread:
            self._tell(
                f"Could not be read: {named(unread)}, {'a git repository of its own' if len(unread) == 1 else 'git repositories of their own'} inside the project. Whether files there changed after this "
                "snapshot was taken is not known, and no snapshot holds them."
            )
        files = [path for path, (mode, _) in self._entries(commit).items() if mode in _FILE_MODES]
        folders = {path[:at] for path in files for at, char in enumerate(path) if char == "/"}
        if made := sorted(f"{folder}/.git" for folder in folders if is_there(self.work_tree / folder / ".git")):
            self._tell(f"Left as it is: {named(made)}. It makes that folder a git repository of its own, and no snapshot holds it. Delete it if you did not make it.")

    def _restore(self, commit: str) -> list[str]:
        self._ensure()
        wanted = self._without_secrets(commit)  # no secret file passes through the index
        lone = self._lone_logs(self._names(wanted))
        if lone:
            wanted = self._without(wanted, lone)
        then = self._entries(wanted)
        links = {name for name, (mode, _) in then.items() if mode not in _FILE_MODES}
        kept = self._own_databases(then) - links
        # Index the current state first so files created since the snapshot
        # are known to git and get removed by the reset.
        logs = self._stage(kept, then)
        self._look_into(wanted, then, self._beside_logs)  # recorded alone, and by now there is a log beside it, or what is left of it
        kept |= self._own_databases(then) - links
        self._forget(self._lone_logs(self._names()))  # git would remove it, and the rows in it
        now = self._entries() | logs
        stays = self._in_the_way(then, now)
        if stays:
            wanted = self._without(wanted, sorted(stays))
            then = {path: entry for path, entry in then.items() if path not in stays}
        kept |= self._own_databases(now) - links
        theirs = [name + end for name in kept for end in ("", *self._logs_of(name))]
        there = {fold(path) for path in (*then, *theirs)}
        gone = [path for path in now if fold(path) not in there]
        if not kept:
            return self._check_out(wanted, gone)
        self._forget(theirs)  # known to neither side, so git touches none of these files
        with tempfile.TemporaryDirectory(prefix="contexer-") as scratch:
            written = self._write_out(wanted, [path for path in theirs if path in then], Path(scratch))
            try:
                left = self._check_out(self._without(wanted, theirs), gone)
                for name in sorted(kept):
                    logs = self._logs_of(name)
                    rows = ("", *(log for log in logs if log in databases.LOGS))
                    if all(now.get(name + end) == then.get(name + end) for end in rows):
                        continue
                    new = {end: written / (name + end) for end in rows if name + end in then}
                    # Ctrl+C is held until it stands there: a database on its way has no name a person knows.
                    if not to_the_end(functools.partial(databases.put, self.work_tree / name, new, ("", *logs))):
                        left.append(name)
                        continue
                    now.pop(name, None)
                    now |= {name: then[name]} if name in then else {}
            except OSError as exc:
                raise PartlyRestored(f"a database could not be put back: {exc}") from exc
            finally:  # in the index whatever an ignore file says by now, or no later snapshot would hold them
                self._index({name: now[name] for name in kept if name in now})
        return left

    def _check_out(self, tree: str, gone: Iterable[str]) -> list[str]:
        """Write the files of ``tree`` and delete those of ``gone``. Which of them could not be deleted: git only warns of that."""
        try:
            self._git("read-tree", "-u", "--reset", tree)
        except SnapshotError as exc:
            raise PartlyRestored(str(exc)) from exc
        return [path for path in gone if (self.work_tree / path).is_file()]

    def open_databases(self, commit: str) -> list[str]:
        """The databases that differ from ``commit`` and that a program has open where that keeps a file from being
        replaced (Windows). A restore leaves them as they are, so who asks for one is told before anything is done."""
        self._ensure()
        self._stage(self._own_databases(self._entries(self._without_secrets(commit))))
        now = self.snapshot()
        held = {*self._databases(commit), *self._databases(now)}
        return [path for path in self.changed_paths(commit, now) if path in held and databases.in_use(self.work_tree / path)]

    def _in_the_way(self, then: Mapping[str, tuple[str, str]], now: Mapping[str, tuple[str, str]]) -> set[str]:
        """The files of ``then`` that are not put back, because something that ``now`` does not hold stands there (``there.py``)."""
        known = {fold(path) for path, (mode, _) in now.items() if mode != REPOSITORY}

        def held(path: str) -> bool:
            return fold(path) in known or (path != self._database_of(path) and fold(self._database_of(path)) in known)

        def foreign(folder: str) -> bool:
            try:
                return self._is_made(folder, junction(self.work_tree / folder), then)
            except OSError:
                return True

        found = in_the_way(self.work_tree, {path: entry for path, entry in then.items() if fold(path) not in known}, held, foreign)
        if found:
            self._tell(
                f"Not put back: {named(sorted(set(found.values())))}. What stands there now is in no snapshot, so it was left as it is. "
                "Move it away and restore again to have the files of then."
            )
        return {path for path in then if path in found or self._database_of(path) in found}

    def _names(self, commit: str | None = None) -> set[str]:
        """The files in the snapshot ``commit``, or in the index."""
        return set(self._entries(commit))

    def _entries(self, commit: str | None = None) -> dict[str, tuple[str, str]]:
        """path -> its mode and its blob, in the snapshot ``commit`` or in the index."""
        listed = self._git(*(("ls-tree", "-r", commit) if commit else ("ls-files", "--stage")), "-z", errors="surrogateescape")
        entries = (entry.partition("\t") for entry in listed.split("\0") if entry)
        # "100644 blob <id>" in a snapshot, "100644 <id> 0" in the index
        found = {path: (about.split()[0], about.split()[2 if commit else 1]) for about, _, path in entries}
        if commit:
            self._look_into(commit, found)
        return found

    def _look_into(self, commit: str, entries: Mapping[str, tuple[str, str]], names: Collection[str] = ()) -> None:
        """Find the databases that are told by their bytes, as ``commit`` has them: those with a log beside them, and among
        ``names``. Never a file that holds secrets."""

        def told(ends: Mapping[str, str]) -> set[str]:
            """Those of the paths in ``ends`` that are what a file with that end of its name is called for."""
            asked = {path: (entries[path][1], end) for path, end in ends.items() if entries[path][0] in _FILE_MODES and not is_secret_file(path)}
            unknown = {about: path for path, about in asked.items() if about not in self._told}
            if unknown:  # all at once: git is asked twice however many there are
                with tempfile.TemporaryDirectory(prefix="contexer-") as scratch:  # to files: one can be larger than the memory
                    written = self._write_out(commit, list(unknown.values()), Path(scratch))
                    for (blob, end), path in unknown.items():
                        self._told[blob, end] = databases.is_log(written / path, end) if end else databases.is_sqlite(written / path)
            return {path for path, about in asked.items() if self._told[about]}

        beside = {path: name for path in entries if (name := _before_log(path))}
        ends = {path: path[len(name) :] for path, name in beside.items() if name in entries or name in self._by_bytes}
        logs = _with_their_wal(told(ends), self._logs_by_bytes)
        self._called_logs[commit] = ({*beside}, logs)
        self._logs_by_bytes |= logs
        self._by_bytes |= told(dict.fromkeys(entries.keys() & {*names, *(beside[path] for path in logs)} - self._by_bytes, ""))

    def _as_in(self, *commits: str) -> None:
        """Take for a log what is one in ``commits``: the last that has a file of the name decides. One that was a log can be a text by now."""
        for commit in commits:
            if commit not in self._called_logs:
                self._entries(commit)
            called, logs = self._called_logs[commit]
            self._logs_by_bytes = self._logs_by_bytes - called | logs

    def _learn(self, names: Iterable[str]) -> None:
        """Find the databases that are told by their bytes among the files that have a log beside them, of ``names``."""
        beside = {path: name for path in names if (name := _before_log(path))}
        found = {path for path, name in beside.items() if databases.is_plain(there := self.work_tree / path) and databases.is_log(there, path[len(name) :])}
        logs = _with_their_wal(found, ())
        self._logs_by_bytes = self._logs_by_bytes - beside.keys() | logs  # what is there now decides
        self._beside_logs = {beside[path] for path in logs}
        self._by_bytes |= {name for name in self._beside_logs if databases.is_plain(self.work_tree / name) and databases.is_sqlite(self.work_tree / name)}

    def _is_database(self, name: str) -> bool:
        return name.lower().endswith(DATABASES) or name in self._by_bytes

    def _database_of(self, name: str) -> str:
        """The database whose log ``name`` is, or ``name`` itself."""
        log = _LOG.search(name)
        if log:
            return name[: log.start(1)]
        database = _before_log(name)
        return database if name in self._logs_by_bytes and database in self._by_bytes else name

    def _logs_of(self, name: str) -> tuple[str, ...]:
        """What a file beside the database ``name`` is called when it is a log of it: what its name ends with."""
        return tuple(log for log in _LOGS if name not in self._by_bytes or name + log in self._logs_by_bytes)

    def _lone_logs(self, names: set[str]) -> list[str]:
        """The logs among ``names`` whose database is not there.

        Versions up to 0.11.0 recorded such logs. An older one, put back beside the database as it is now, takes out
        the rows written since, and so does removing the one that is there.
        """
        return sorted(name for name in names if (database := self._database_of(name)) != name and database not in names)

    def _databases(self, commit: str | None = None) -> set[str]:
        return {name for name in self._names(commit) if self._is_database(name)}

    def _own_databases(self, names: Iterable[str]) -> set[str]:
        """The databases among ``names`` that Contexer reads and writes itself: a file, or one that is gone.

        A link, a folder of that name and what lies behind a link are git's, as every other file is.
        """
        paths = {name: self.work_tree / name for name in names if self._is_database(name)}
        return {
            name
            for name, path in paths.items()
            if (databases.is_plain(path) or not os.path.lexists(path)) and path.parent.resolve().is_relative_to(self.work_tree)
        }

    def _stage_databases(self, names: Iterable[str]) -> dict[str, tuple[str, str]]:
        """Put each database into the index as it is at one moment; return the entries of the logs beside them."""
        entries: dict[str, tuple[str, str]] = {}
        with tempfile.TemporaryDirectory(prefix="contexer-") as scratch:
            found: list[tuple[str, Path]] = []
            gone: list[str] = []
            for number, name in enumerate(sorted(names)):
                folder = Path(scratch) / str(number)
                folder.mkdir()
                try:
                    read = databases.read(self.work_tree / name, folder, self._logs_of(name))
                except TimeoutError as exc:
                    raise SnapshotError(f"{name} could not be recorded: a program writes to it without a pause. Stop your app and try again") from exc
                except OSError as exc:
                    raise SnapshotError(f"{name} could not be recorded: {exc}") from exc
                if read is None:
                    gone.append(name)
                    continue
                found += [(name + end, copied) for end, copied in read.items()]
                self._logs_by_bytes |= {name + end for end in read if end and name in self._by_bytes}  # one can be new since ``_learn``
            self._forget(gone)
            if found:
                given = "".join(f"{copied.as_posix()}\n" for _, copied in found)
                blobs = self._git("hash-object", "-w", "--no-filters", "--stdin-paths", given=given).split()
                entries = {path: (self._mode(path), blob) for (path, _), blob in zip(found, blobs, strict=True)}
        logs = {path: entry for path, entry in entries.items() if self._database_of(path) != path}
        self._index({path: entry for path, entry in entries.items() if path not in logs})
        return logs

    def _mode(self, path: str) -> str:
        """The mode git gives the file. A log has its database's in no way that matters, so it is a plain file."""
        try:
            runs = os.name != "nt" and self._database_of(path) == path and (self.work_tree / path).stat().st_mode & 0o100
        except OSError:  # gone since it was read
            runs = False
        return "100755" if runs else "100644"

    def _index(self, entries: dict[str, tuple[str, str]], index: Path | None = None) -> None:
        """Put ``entries`` into the index, whatever an ignore file says. The files on disk are not read."""
        if entries:
            given = "".join(f"{mode} {blob}\t{path}\0" for path, (mode, blob) in entries.items())
            self._git("update-index", "-z", "--index-info", given=given, index=index, errors="surrogateescape")

    def _write_out(self, commit: str, paths: Sequence[str], folder: Path) -> Path:
        """Write ``paths`` as ``commit`` holds them into a folder in ``folder``, and return that."""
        written, index = folder / "files", folder / "index"
        if paths:
            self._git("read-tree", commit, index=index)
            prefix = f"--prefix={written.as_posix()}/"
            self._git("checkout-index", prefix, "-z", "--stdin", given="\0".join(paths), index=index, errors="surrogateescape")
        return written

    def _without(self, commit: str, paths: Sequence[str]) -> str:
        """The files of ``commit`` as a tree without ``paths``. The index stays as it is."""
        with tempfile.TemporaryDirectory(prefix="contexer-") as scratch:
            index = Path(scratch) / "index"
            self._git("read-tree", commit, index=index)
            self._forget(paths, index)
            return self._git("write-tree", index=index).strip()

    def with_files(self, commit: str, other: str, paths: Collection[str], message: str = "contexer snapshot") -> str:
        """A snapshot of ``commit`` in which ``paths`` are as ``other`` has them: gone where it has none. A database goes with its log."""
        commit, other, wanted = self._without_secrets(commit), self._without_secrets(other), {fold(path) for path in paths}

        def those(of: str) -> dict[str, tuple[str, str]]:
            entries = self._entries(of)
            self._as_in(commit, other)
            return {path: entry for path, entry in entries.items() if fold(self._database_of(path)) in wanted}

        with tempfile.TemporaryDirectory(prefix="contexer-") as scratch:
            index = Path(scratch) / "index"
            self._git("read-tree", commit, index=index)
            self._forget(sorted(those(commit)), index)
            self._index(those(other), index)  # a file or a folder in the way of one goes
            tree = self._git("write-tree", index=index).strip()
        return self._git("commit-tree", tree, given=message).strip()  # not in the command line, which has a length limit

    def resolve(self, ref: str) -> str | None:
        """The commit a snapshot ref (``<run>/<n>``) points to, if it exists."""
        if not (self.git_dir / "HEAD").is_file():
            return None
        try:
            return self._git("rev-parse", "--verify", "--quiet", f"refs/contexer/{ref}^{{commit}}").strip() or None
        except SnapshotError:
            return None

    def taken_at(self, commit: str) -> int:
        """When a snapshot was taken, in whole seconds since 1970."""
        return int(self._git("show", "--no-patch", "--format=%ct", commit).strip())

    def paths(self, commit: str) -> set[str]:
        """The files a snapshot holds."""
        return self._names(commit)

    def files(self, commit: str) -> set[str]:
        """The files a snapshot holds the content of: no link, of which it has where it leads, and no repository."""
        return {path for path, (mode, _) in self._entries(commit).items() if mode in _FILE_MODES}

    def changed_paths(self, a: str, b: str) -> list[str]:
        """The files that differ. A log is named as its database: that is what a program changed."""
        a, b = self._without_secrets(a), self._without_secrets(b)
        out = self._git(*_AS_NAMED, "diff", "--no-ext-diff", "--no-textconv", "--name-only", "--no-renames", a, b)
        paths = _named_in(out)
        self._as_in(a, b)
        logs = {path: database for path in paths if (database := self._database_of(path)) != path}
        if not logs:
            return paths
        held = self._databases(a) | self._databases(b)
        return sorted({logs.get(path, path) for path in paths if path not in logs or logs[path] in held})

    def changed_logs(self, a: str, b: str) -> list[str]:
        """The logs of databases that are told by their bytes which ``b`` has and ``a`` has not, or otherwise. No diff shows one
        and no commit gets it, so the rows in it are missing there, or whatever else somebody put into it."""
        a, b = self._without_secrets(a), self._without_secrets(b)
        before, after = self._entries(a), self._entries(b)
        self._as_in(a, b)
        return sorted(path for path in after.keys() & self._logs_by_bytes if self._database_of(path) != path and after[path] != before.get(path))

    def unlike(self, now: str, *others: str) -> set[str]:
        """The files that ``now`` has otherwise than every one of ``others``, or lacks where each has one: by the names on the
        disk, as ``now`` spells them, and a log as its database."""
        commits = [self._without_secrets(commit) for commit in (now, *others)]
        read = [self._entries(commit) for commit in commits]
        self._as_in(*reversed(commits))
        spelled = {fold(path): path for entries in reversed(read) for path in entries}
        here, *there = ({fold(path): entry for path, entry in entries.items()} for entries in read)
        return {self._database_of(path) for name, path in spelled.items() if all(here.get(name) != of.get(name) for of in there)}

    def created_paths(self, a: str, b: str) -> list[str]:
        """The files ``b`` holds that ``a`` did not: what was made between the two snapshots."""
        a, b = self._without_secrets(a), self._without_secrets(b)
        out = self._git(*_AS_NAMED, "diff", "--no-ext-diff", "--no-textconv", "--name-only", "--no-renames", "--diff-filter=A", a, b, "--", ".", *self._no_logs(a, b))
        return _named_in(out)

    def _no_logs(self, a: str, b: str) -> list[str]:
        """What keeps the logs of databases out of a diff from ``a`` to ``b``."""
        self._as_in(a, b)
        return [*_NO_LOGS, *(f":(exclude,literal){path}" for path in sorted(self._logs_by_bytes) if self._database_of(path) != path)]

    def read_file(self, commit: str, path: str, max_bytes: int = 1_000_000) -> str | None:
        """The text of ``path`` as snapshot ``commit`` recorded it; None when it was not a file there, or is larger.

        For what must be read as it was before a coding agent's turn, whatever the agent wrote since.
        A link is not followed: the snapshot holds where it points, not a file. A secret file is None too.
        """
        if is_secret_file(path):
            return None
        try:
            listed = self._git("ls-tree", "-l", commit, "--", path).strip()
            mode, kind, blob, size = listed.split("\t")[0].split()
            if kind != "blob" or mode not in ("100644", "100755") or int(size) > max_bytes:
                return None
            return self._git("cat-file", "blob", blob)
        except (SnapshotError, ValueError):
            return None

    def texts(self, commit: str, max_bytes: int = 2_000_000) -> Iterator[tuple[str, str]]:
        """(path, text) of each text file ``commit`` holds, read from the work tree: ask while it is what ``commit`` is.

        Not a link, a binary file (one with a NUL in its first bytes, as git tells), one over ``max_bytes`` or a secret file.
        """
        for entry in self._git("ls-tree", "-r", "-l", "-z", commit, errors="surrogateescape").split("\0"):
            about, _tab, path = entry.partition("\t")
            mode, _kind, _blob, size = about.split() if len(about.split()) == 4 else ("", "", "", "-")
            if mode not in _FILE_MODES or int(size) > max_bytes or is_secret_file(path):
                continue
            try:
                data = (self.work_tree / path).read_bytes()
            except OSError:
                continue
            if b"\0" not in data[:8000]:
                yield path, data.decode("utf-8", errors="replace")

    def diff(self, a: str, b: str, max_chars: int | None = 200_000, *, whole: bool = False) -> str:
        """The change from ``a`` to ``b``, cut by ``cut_diff``. ``None`` is all of it as git gives it, unmasked: for code to read, never to show.

        ``whole``: with every line of the files that changed, and not only those near a change.
        """
        a, b = self._without_secrets(a), self._without_secrets(b)
        text = self._git("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--stat", "--patch", *(["--unified=1000000"] if whole else []), a, b, "--", ".", *self._no_logs(a, b))
        return text if max_chars is None else cut_diff(text, max_chars)

    def ignored(self) -> list[str]:
        """What no snapshot holds because git ignores it, or ``DEFAULT_EXCLUDES`` names it; a folder has a slash at its end."""
        return ignored_now(self.work_tree, self._git) or []

    def run_refs(self, run: str) -> list[str]:
        """The snapshots one run owns, as ``<run>/<name>``. A run is named exactly: never a pattern, never a path."""
        if not _RUN_NAME.fullmatch(run):
            raise SnapshotError(f"'{run}' is not the name of a run")
        if not (self.git_dir / "HEAD").is_file():
            return []
        prefix = f"refs/contexer/{run}/"
        listed = self._git("for-each-ref", "--format=%(refname)", prefix).splitlines()
        return sorted(ref.removeprefix("refs/contexer/") for ref in listed if ref.startswith(prefix))

    def drop_run(self, run: str) -> int:
        """Forget one run's snapshots; return how many there were. The space comes back at the next :meth:`collect`."""
        refs = self.run_refs(run)
        for ref in refs:
            self._git("update-ref", "-d", f"refs/contexer/{ref}")
        return len(refs)

    def collect(self) -> None:
        """Delete what no remaining snapshot needs. ``gc.auto`` is 0, so nothing else ever does this."""
        if not (self.git_dir / "HEAD").is_file():
            return
        # `gc.recentObjectsHook` names a program that git starts while pruning, and no command-line setting
        # turns it off. Contexer never sets it, so one found in this repository's config was planted: remove it.
        if self._configured(_PRUNE_PROGRAM):
            with contextlib.suppress(SnapshotError):
                self._git("config", "--local", "--unset-all", _PRUNE_PROGRAM)
            if self._configured(_PRUNE_PROGRAM):
                raise SnapshotError(f"{_PRUNE_PROGRAM} is set in your git configuration; nothing was collected")
        # The index keeps what it names from being pruned, and one an earlier version wrote may name a secret file.
        self._forget(self._secret_paths("--cached"))
        self._git("gc", "--prune=now", "--quiet")

    def _configured(self, key: str) -> bool:
        try:
            return bool(self._git("config", "--get-all", key).strip())
        except SnapshotError:  # git config exits 1 for a key that is not set
            return False

    # -- internals ----------------------------------------------------------------

    def _ensure(self) -> None:
        if (self.git_dir / "HEAD").is_file():
            return
        unsafe = unsafe_work_tree(self.work_tree)
        if unsafe:
            raise SnapshotError(f"{unsafe}; run Contexer in your app's folder")
        from contexer.contract.store import ensure_contexer_dir

        ensure_contexer_dir(self.work_tree)  # keeps shadow.git out of the user's repo
        self._git("init", "--quiet")
        self._seal()  # Contexer's own settings (`_SETTINGS`): byte-exact snapshots, no automatic gc
        exclude = self.git_dir / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("\n".join(DEFAULT_EXCLUDES) + "\n", encoding="utf-8")

    def _freeze_ignored(self) -> list[str]:
        """Keep out of this and every later snapshot whatever git ignores right now, and return that.

        The shadow repository reads the project's own ``.gitignore``. A coding agent can edit that file,
        and without this, a path it un-ignores (``.env``, a data folder) would be snapshotted: its
        contents would enter the diff, the prompts and a pull request, and a revert to an earlier
        snapshot would delete it from disk. The first snapshot of a run is taken before the agent
        starts, so what the person ignored is frozen then, and the list only grows.
        """
        info = self.git_dir / "info"
        frozen_file = info / _FROZEN_FILE
        known = frozenset(frozen_file.read_text(encoding="utf-8").splitlines()) if frozen_file.is_file() else frozenset()
        self._refresh_excludes(known)
        ignored = ignored_now(self.work_tree, self._git) or []
        now = {_as_pattern(path) for path in ignored}
        above = self._ignored_by_repository()
        now |= {_as_pattern(path) for path in above or ()}
        if not (now <= known or len(known) >= _MAX_FROZEN):
            frozen = sorted(known | now)[:_MAX_FROZEN]
            frozen_file.write_text("\n".join(frozen) + "\n", encoding="utf-8")
            (info / "exclude").write_text("\n".join([*DEFAULT_EXCLUDES, *frozen]) + "\n", encoding="utf-8")
        if above is not None and not (info / _ASKED_FILE).is_file():
            # A snapshot repository made before the person's repository was asked may hold these files already.
            # Forgotten once, not deleted: a file the run itself made and then ignored stays in its snapshots.
            for start in range(0, len(above), 200):
                named = [f":(literal){path}" for path in above[start : start + 200]]
                self._git("rm", "--cached", "-r", "--force", "--quiet", "--ignore-unmatch", "--", *named)
            (info / _ASKED_FILE).write_text("", encoding="utf-8")
        return ignored

    def _ignored_by_repository(self) -> list[str] | None:
        """What the person's own repository ignores in the project folder; None when there is none to ask.

        The snapshot repository reads the ignore files inside the project and no others. In a project that
        is a folder of a larger repository, the ``.gitignore`` above it and that repository's
        ``.git/info/exclude`` were never seen. Seen with a build folder and a local secrets file ignored at
        the top: both were in the run's diff, went to a model with it, and stopped the hand-over at `git add`.

        None too when the project folder itself is ignored there (a demo in a scratch folder): git has
        no answer for that, and the repository's rules say nothing about the files inside.
        """
        listed = self._ask_repository("ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z")
        if listed is None:
            return None
        paths = [path for path in listed.split("\0") if path and not path.startswith(".contexer/")]
        folders = [path for path in paths if path.endswith("/")]
        # Git names a folder too when every file in it is ignored one by one, and then names those files as
        # well. Only a folder that a rule names is left out whole: a file the agent adds to the other is the run's.
        by_rule = set((self._ask_repository("check-ignore", "--stdin", "-z", given="\0".join(folders)) or "").split("\0")) if folders else set()
        return [
            path
            for path in paths
            if not path.endswith("/") or path in by_rule or not any(other != path and other.startswith(path) for other in paths)
        ]

    def _ask_repository(self, *args: str, given: str | None = None) -> str | None:
        """What git prints in the person's own repository, which is only read; None when it fails or there is none.

        The coding agent can write to that repository's settings, so no program they name is started
        (``_NO_PROGRAMS``), and the repository's tokens are not in the environment.
        """
        env = {name: value for name, value in os.environ.items() if name not in REPOSITORY_TOKENS} | AS_STORED
        try:
            proc = run_to_the_end(
                ["git", *_NO_PROGRAMS, *args],
                cwd=self.work_tree,
                env=env,
                input=given,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return proc.stdout if proc.returncode == 0 else None

    def _junctions(self, paths: Iterable[str]) -> dict[str, str]:
        """The Windows junctions among the folders ``paths`` are in -> where each leads."""
        folders = {path.rpartition("/")[0] for path in paths} - {""} if os.name == "nt" else set[str]()
        folders |= {folder[:at] for folder in folders for at, char in enumerate(folder) if char == "/"}
        try:
            return {folder: target for folder in sorted(folders) if (target := junction(self.work_tree / folder)) is not None}
        except OSError as exc:  # nothing is recorded then, and nothing deleted
            raise SnapshotError(f"a folder of the project cannot be looked at: {exc}") from exc

    def _is_made(self, link: str, target: str | None, then: Iterable[str] | None = None) -> bool:
        """Whether the junction ``link`` was not there, or led elsewhere, when the run began. When nobody noted that: whether
        ``then``, the snapshot that is gone back to, has nothing behind it."""
        if self.left_out is None:
            return then is not None and not among([f"{link}/"], then)
        return self.links.get(fold(link)) != target

    def _left_apart(self, paths: Iterable[str], then: Iterable[str] | None = None) -> dict[str, str]:
        """Those of ``paths`` that no snapshot of the run may hold -> the file or folder that is left out for it.

        What was there when the run began and its first snapshot left out, a log beside such a database, and what is behind a
        junction the run made: git reads that as a folder of the project, wherever it leads. And ``made_meanwhile``, which the
        run names when it finds them.
        """
        paths = list(paths)
        logs = {path: database for path in paths if (database := self._database_of(path)) != path}
        before = among(self.left_out or (), {*paths, *logs.values()})
        found = {path: before.get(path, path) for path in paths if path in before or logs.get(path) in before}
        made_then = {fold(path) for path in self.made_meanwhile}  # git lists a repository of its own as `lib/`
        theirs = {path: path for path in paths if fold(self._database_of(path.rstrip("/"))) in made_then} if made_then else {}
        looks = self.left_out is not None or then is not None
        there = self._junctions(path for path in paths if path not in found) if looks else {}
        made = [link for link, target in there.items() if self._is_made(link, target, then)]
        behind = among([f"{link}/" for link in made], made)
        self.made_links = [link for link in made if link not in behind]
        if found:
            self._tell(f"Left out of the snapshots, and as it is: {named(sorted({*found.values()}))} (ignored, or a repository of its own, when the run began).")
        for link in self.made_links:
            self._tell(f"Left out of the snapshots, and as it is: {named([link])}, a link to another folder that was not there when the run began.")
        return theirs | found | among((f"{link}/" for link in self.made_links), paths)

    def _tell(self, line: str) -> None:
        """Say ``line`` once."""
        if self.say is not None and line not in self._said:
            self._said.add(line)
            self.say(line)

    def _stage(self, also: Iterable[str] = (), then: Iterable[str] | None = None) -> dict[str, tuple[str, str]]:
        """Put the files as they are now into the index, except what is left out.

        A secret file (``secretfiles.is_secret_file``) is left out by its path, whatever an ignore file says and
        whether or not the person's own git has it. One an earlier version recorded is forgotten, not deleted.
        A database is not read by git, which fails on a file that changes meanwhile and takes its log at another
        moment (``_stage_databases``). ``also``: databases an earlier snapshot holds, though they are ignored now.
        ``then``: the files of the snapshot that is gone back to. What was there before the run, or is behind a link the
        run made, is left out whatever an ignore file says, and forgotten where an earlier version recorded it (``_left_apart``).
        Returns the entries of the logs beside the databases, which are in no index but a snapshot's own.
        """
        ignored = self._freeze_ignored()
        self._forget(self._secret_paths("--cached"))
        # Listed after that: where case does not count, git names `.npmrc` only once the `.NPMRC` it knew is forgotten.
        secret = self._secret_paths("--cached", "--others", "--exclude-standard")
        self._forget(secret)
        known = self._names()
        if os.name == "nt":  # one that is really named so is added again below
            self._forget([name for name in known if _SHORT_NAME.search(name)])
        self._forget([name for name in known if (log := _LOG.search(name)) and name[: log.start(1)] in known])  # left by a snapshot that was cut off
        self._forget(sorted(set(self._left_apart(known, then).values())))
        listed = self._git("ls-files", "--cached", "--others", "--exclude-standard", "-z", errors="surrogateescape").split("\0")
        self._learn([*listed, *ignored])
        out = self._left_apart(listed, then)
        held = {name for name in self._own_databases({*listed, *also} - out.keys()) if (self.work_tree / name).is_file()} - set(secret)
        logs = {name + log for name in held | self._by_bytes for log in self._logs_of(name)}
        apart = (held | logs) & set(listed)  # git refuses to be told of one it ignores
        self._forget(sorted(logs & known))  # of a database that is told by its bytes: an earlier version recorded it as a file
        self._add_all([*secret, *sorted(apart | {*out.values()})], [path for path in listed if path.endswith("/")])
        entries = self._entries()
        self._inside = {path for path in listed if path.endswith("/")} | {f"{path}/" for path, (mode, _) in entries.items() if mode == REPOSITORY}
        return self._stage_databases(held | self._own_databases(entries))

    def _add_all(self, out: Sequence[str], repositories: Sequence[str]) -> None:
        """`git add --all` without ``out``. ``repositories``: those inside the project that the index does not know.

        git adds nothing at all when one of them has no commit, or when it cannot look into one that it knows (a very long path).
        Those are left out, and one it knows stays in the index as it was.
        """

        def add(out: Sequence[str]) -> None:
            self._git_on(["add", "--all"], [".", *(f":(exclude,literal){path}" for path in out)])

        try:
            add(out)
        except SnapshotError:
            known = [path for path, (mode, _) in self._entries().items() if mode == REPOSITORY]
            empty = [path for path in (*repositories, *known) if path not in out and not self._can_add(path)]
            if not empty:
                raise
            add([*out, *empty])

    def _can_add(self, path: str) -> bool:
        try:
            self._git_on(["add", "--dry-run"], [f":(literal){path}"])
        except SnapshotError:
            return False
        return True

    def _secret_paths(self, *which: str) -> list[str]:
        """The files that hold secrets among those `git ls-files` names with ``which``."""
        listed = self._git("ls-files", *which, "-z", errors="surrogateescape").split("\0")
        # A folder here is a repository of its own (git names no other), and is recorded without its files.
        return sorted({p for p in listed if p and is_secret_file(p) and not (p.endswith("/") or (self.work_tree / p).is_dir())})

    def _forget(self, paths: Sequence[str], index: Path | None = None) -> None:
        """Take ``paths`` out of the index, where they are in it. The files on disk are not touched.

        ``-r``: a folder ``id_card/`` that a file ``id_card`` replaced is in the index as its files.
        """
        if paths:
            self._git_on(["rm", "--cached", "-r", "--force", "--quiet", "--ignore-unmatch"], [f":(literal){path}" for path in paths], index)

    def _git_on(self, args: Sequence[str], pathspecs: Sequence[str], index: Path | None = None) -> None:
        """A git call on many paths: they go in on its input, because a command line has a length limit."""
        self._git(*args, "--pathspec-from-file=-", "--pathspec-file-nul", given="\0".join(pathspecs), index=index, errors="surrogateescape")

    def _without_secrets(self, commit: str) -> str:
        """``commit``, or its files as a tree with no secret file when an earlier version recorded one in it.

        Every diff and restore reads a snapshot through this. A run that an update interrupts compares a snapshot
        that holds such a file with one that does not: the diff would show the whole file as deleted, and a
        restore would write its old text over the one on disk. The snapshot itself is left as it is.
        """
        if commit not in self._clean:
            secret = list(self._secrets_in(commit))
            clean = commit
            if secret:
                clean = self._without(commit, secret)
            self._clean[commit] = clean
        return self._clean[commit]

    def _secrets_in(self, commit: str) -> dict[str, str]:
        """The secret files a snapshot of an earlier version holds: path -> blob."""
        return {path: blob for path, (mode, blob) in self._entries(commit).items() if mode != REPOSITORY and is_secret_file(path)}

    def holds_secrets(self, commit: str) -> bool:
        return bool(self._secrets_in(commit))

    def lost_secrets(self, commit: str) -> list[str]:
        """The secret files ``commit`` holds that are not in the project now: 0.11.0 and earlier recorded them,
        and no restore writes one (``_without_secrets``), so this may be the person's only copy."""
        return sorted(path for path in self._secrets_in(commit) if not os.path.lexists(self.work_tree / path))

    def write_lost_secrets(self, commit: str) -> list[str]:
        """Write what :meth:`lost_secrets` names back to the project, byte for byte; never over a file that is there,
        and never through a link that leads out of the project (git stops at a symlink, not at a Windows junction)."""
        lost = [path for path in self.lost_secrets(commit) if inside(self.work_tree, path)]
        if lost:
            with tempfile.TemporaryDirectory(prefix="contexer-") as scratch:
                index = Path(scratch) / "index"
                self._git("read-tree", commit, index=index)
                # Without `--force`, git leaves a file that is there as it is.
                self._git("checkout-index", "-z", "--stdin", given="\0".join(lost), index=index, errors="surrogateescape")
        return [path for path in lost if os.path.lexists(self.work_tree / path)]

    def _refresh_excludes(self, known: frozenset[str]) -> None:
        """Give a snapshot repository that an earlier version made the list of today (``DEFAULT_EXCLUDES``).

        The list is written when the repository is made, and the project a leak was found in already had one.
        What an earlier run recorded in a folder that is now left out, or beside a database, is forgotten, not
        deleted: the files stay on disk, and no later diff or revert sees them.
        """
        exclude = self.git_dir / "info" / "exclude"
        try:
            lines = exclude.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        if lines[: len(DEFAULT_EXCLUDES)] == list(DEFAULT_EXCLUDES):
            return
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("\n".join([*DEFAULT_EXCLUDES, *sorted(known)]) + "\n", encoding="utf-8")
        inside = [*(f":(glob)**/{folder}/**" for folder in TOOL_LEFTOVERS), *(f":(glob)**/{name}" for name in _LOCAL_DATA)]
        self._git("rm", "--cached", "-r", "--force", "--quiet", "--ignore-unmatch", "--", *inside)

    def _seal(self) -> None:
        """Put the snapshot repository's settings back to Contexer's own, before git reads them.

        A setting written there can name a program (a filter driver), include another file, hide a file
        from every later snapshot, or keep a restore from writing files back. What `git init` found out
        about the file system and the formats it chose are kept, as checked values (``_found_by_init``);
        nothing else is. ``info/attributes`` would assign a filter, and ``commondir`` would send git to
        another repository's settings: both are removed. Seen in GHSA-xxrm-f8cp-6hrj.
        """
        settings = self.git_dir / "config"
        try:
            current = settings.read_text(encoding="utf-8", errors="replace")
        except OSError:
            current = ""
        found = _found_by_init(current)
        self._format = found.get("objectformat", "sha1")
        wanted = _settings_text(found)
        if current != wanted or settings.is_symlink():
            _replace(settings, wanted)
        for planted in ("info/attributes", "commondir", "config.worktree"):
            _remove(self.git_dir / planted)

    def _env(self) -> dict[str, str]:
        """The environment of the snapshot git: the person's, without the repository's tokens."""
        env = {name: value for name, value in os.environ.items() if name not in REPOSITORY_TOKENS}
        env.update(_IDENTITY)
        env["GIT_DIR"] = str(self.git_dir)
        env["GIT_WORK_TREE"] = str(self.work_tree)
        env.pop("GIT_INDEX_FILE", None)
        env.pop("GIT_ATTR_SOURCE", None)  # where attributes come from is given on the command line (`_no_filters`)
        env["GIT_ATTR_NOSYSTEM"] = "1"  # the system's attributes file: hosted runners give the agent sudo
        return env | AS_STORED

    def _no_filters(self, env: dict[str, str]) -> list[str]:
        """What keeps git from running a filter driver: no attribute, from any file, names one.

        Git 2.41 and later read the project's `.gitattributes` from a tree that is named, here the empty one.
        An older git reads them from the files, so each filter any setting defines is given no program.
        """
        if _attributes_from_a_tree():
            return [f"--attr-source={_EMPTY_TREE.get(self._format, _EMPTY_TREE['sha1'])}"]
        try:
            proc = run_to_the_end(
                ["git", *_NO_PROGRAMS, "config", "-z", "--name-only", "--get-regexp", r"^filter\."],
                cwd=self.work_tree, env=env, capture_output=True, timeout=60,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SnapshotError(f"git config failed: {exc}") from exc
        names = {key[len("filter.") : key.rindex(".")] for key in proc.stdout.decode("utf-8", errors="replace").split("\0") if key.count(".") >= 2}
        return [arg for name in sorted(names) for key in ("clean=", "smudge=", "process=", "required=false") for arg in ("-c", f"filter.{name}.{key}")]

    def _git(self, *args: str, given: str | None = None, index: Path | None = None, errors: str = "replace", tree: Path | None = None) -> str:
        """What git prints. ``given`` is its input, ``index`` an index other than the repository's own, ``tree`` a folder
        to take for the project, and ``errors`` is ``surrogateescape`` where a file name that is not UTF-8 goes back to git."""
        made = (self.git_dir / "HEAD").is_file()
        if made:
            self._seal()
        env = self._env()
        if index is not None:
            env["GIT_INDEX_FILE"] = str(index)
        if tree is not None:
            env["GIT_WORK_TREE"] = str(tree)
        # The person's own attributes file (`~/.config/git/attributes` when none is set) is not read either.
        sealed = ["-c", f"core.attributesFile={os.devnull}", *(self._no_filters(env) if made else ())]
        try:
            # Ctrl+C in the terminal must not end a git that is putting files back (procutil.run_to_the_end).
            proc = run_to_the_end(
                ["git", *_NO_PROGRAMS, *sealed, *args],
                cwd=tree or self.work_tree,
                env=env,
                input=given,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors=errors,
                timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SnapshotError(f"git {args[0]} failed: {exc}") from exc
        if proc.returncode != 0:
            raise SnapshotError(f"git {' '.join(args[:2])} failed: {proc.stderr.strip() or proc.stdout.strip()}")
        return proc.stdout


_FILE_START = re.compile(r"^diff --git ", re.MULTILINE)
_NEW_PATH = re.compile(r"^\+\+\+ b/(.+?)\t?$", re.MULTILINE)
_OLD_PATH = re.compile(r"^--- a/(.+?)\t?$", re.MULTILINE)
_HEADER_PATH = re.compile(r"^diff --git a/.+? b/(.+)$", re.MULTILINE)
# A file named by what failed is shown in part when it does not fit whole, if at least this much room is left.
_MIN_PART = 400
_MAX_NAMED = 20


def cut_diff(diff: str, max_chars: int, mentioned_in: str = "") -> str:
    """``diff`` in about ``max_chars``, cut by file, and saying which files are missing.

    A diff cut at a character count keeps whatever git listed first, which is the alphabet's choice and
    often a lock file. Here the files whose names appear in ``mentioned_in`` (the page's errors, the
    server log, the steps that failed) come first, then the rest from the smallest up, each whole. A
    mentioned file that does not fit is shown in part. A diff that fits is returned as it is.
    """
    if len(diff) <= max_chars:
        return diff
    from contexer.verification.checks import masked_first  # it imports this module

    diff = masked_first(diff)  # a line that is cut can hold a secret
    starts = [match.start() for match in _FILE_START.finditer(diff)]
    if not starts:
        return diff[:max_chars] + "\n... (cut short)\n"
    files = [(_changed_path(diff[a:b]), diff[a:b]) for a, b in zip(starts, [*starts[1:], len(diff)], strict=True)]
    mentioned = mentioned_in.replace("\\", "/")
    first = [item for item in files if _mentions(mentioned, item[0])]
    rest = sorted((item for item in files if item not in first), key=lambda item: len(item[1]))
    kept = [diff[: starts[0]][: max_chars // 4]]  # the --stat list of everything that changed
    room = max_chars - len(kept[0])
    left_out: list[str] = []
    cut_short: list[str] = []
    ordered = [*first, *rest]
    for position, (path, text) in enumerate(ordered):
        if len(text) <= room:
            kept.append(text)
            room -= len(text)
        elif position < len(first) and room >= _MIN_PART:
            # Half of what is left, so that the files after it are not all lost to one.
            part = room if position == len(ordered) - 1 else room // 2
            kept.append(text[:part].rstrip("\n") + "\n")
            room -= part
            cut_short.append(path)
        else:
            left_out.append(path)
    notes = [f"{label}: {_named(paths)}" for label, paths in (("cut short", cut_short), ("left out to fit", left_out)) if paths]
    return "".join(kept) + f"... ({'; '.join(notes)})\n"


def _changed_path(section: str) -> str:
    for pattern in (_NEW_PATH, _OLD_PATH, _HEADER_PATH):
        match = pattern.search(section)
        if match:
            return match.group(1).strip().strip('"')
    return "a file"


def _mentions(text: str, path: str) -> bool:
    """True when ``text`` names the file: by its path, or by its file name standing on its own."""
    if not text or not path:
        return False
    name = path.rsplit("/", 1)[-1]
    return path in text or re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", text) is not None


def _named(paths: list[str]) -> str:
    unique = list(dict.fromkeys(paths))
    more = f" and {len(unique) - _MAX_NAMED} more" if len(unique) > _MAX_NAMED else ""
    return ", ".join(unique[:_MAX_NAMED]) + more


# The snapshot repository is a folder in the project, so the coding agent can write to it. These settings, given
# on the command line, win over anything written into its config: no hook, no file-system monitor and
# no signing program is ever started by a snapshot, a diff or a restore. Filter drivers: `ShadowRepo._no_filters`.
_NO_PROGRAMS = (
    "-c", f"core.hooksPath={os.devnull}",
    "-c", "core.fsmonitor=false",
    "-c", "commit.gpgSign=false",
    "-c", "core.pager=cat",
)  # fmt: skip

# The empty tree, by object format. Read as the source of attributes, it assigns none.
_EMPTY_TREE = {
    "sha1": "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    "sha256": "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321",
}
_TRUE = frozenset({"true", "yes", "on", "1"})
_FALSE = frozenset({"false", "no", "off", "0"})
# What `git init` finds out about the file system and writes into the settings. A value an agent changes can
# only be wrong, never name a program, so each is kept as true or false.
_FOUND_BY_INIT = ("filemode", "symlinks", "ignorecase", "precomposeunicode")
_FORMATS = {"objectformat": ("sha1", "sha256"), "refstorage": ("files", "reftable")}
# Contexer's own: byte-exact snapshots (no line-ending conversion), long paths on Windows, no automatic gc.
_SETTINGS = (("bare", "false"), ("logallrefupdates", "true"), ("autocrlf", "false"), ("safecrlf", "false"), ("longpaths", "true"))


def _found_by_init(text: str) -> dict[str, str]:
    """From a settings file: the values `git init` chose (``_FOUND_BY_INIT``, ``_FORMATS``), each checked."""
    found: dict[str, str] = {}
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            section = line.split("]", 1)[0].strip("[ \t").lower()  # `[filter "x"]` is a section of another name
            continue
        if "=" not in line or line.startswith(("#", ";")):
            continue
        key, value = (part.strip().strip('"').lower() for part in line.split("=", 1))
        if section == "core" and key in _FOUND_BY_INIT and value in _TRUE | _FALSE:
            found[key] = "true" if value in _TRUE else "false"
        elif section == "extensions" and value in _FORMATS.get(key, ()):
            found[key] = value
    return found


def _settings_text(found: dict[str, str]) -> str:
    """The snapshot repository's whole settings file: Contexer's own, with what ``_found_by_init`` kept."""
    formats = [(key, found[key]) for key in _FORMATS if key in found]
    core = [("repositoryformatversion", "1" if formats else "0"), *((k, found[k]) for k in _FOUND_BY_INIT if k in found), *_SETTINGS]
    lines = ["[core]", *(f"\t{k} = {v}" for k, v in core), "[gc]", "\tauto = 0"]
    if formats:
        lines += ["[extensions]", *(f"\t{k} = {v}" for k, v in formats)]
    return "\n".join(lines) + "\n"


def _replace(path: Path, text: str) -> None:
    """Make ``path`` a file that holds ``text``, without following a link an agent left there."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".contexer-")
    with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
        file.write(text)
    for attempt in range(5):
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            os.replace(temporary, path)
            return
        except OSError as exc:  # on Windows a git that reads the file at that moment holds it open
            if attempt == 4:
                Path(temporary).unlink(missing_ok=True)
                raise SnapshotError(f"{path} could not be written: {exc}") from exc
            time.sleep(0.05)


def _remove(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    except OSError as exc:
        raise SnapshotError(f"{path} could not be removed: {exc}") from exc


@functools.cache
def _attributes_from_a_tree() -> bool:
    """Whether this git can read attributes from a named tree (``--attr-source``, git 2.41 and later)."""
    try:
        out = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    found = re.search(r"(\d+)\.(\d+)", out)
    return found is not None and (int(found[1]), int(found[2])) >= (2, 41)


def _as_pattern(path: str) -> str:
    """One path, as git printed it, as an ignore pattern that matches that path and nothing else."""
    escaped = "".join(f"\\{char}" if char in "\\*?[]" else char for char in path)
    if escaped.endswith(" "):
        escaped = escaped[:-1] + "\\ "
    return "/" + escaped
