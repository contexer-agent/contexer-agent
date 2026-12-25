"""How the pages looked is not measured a second time on files whose look is known.

To measure how the untouched project looks, a run may have to start the app for nothing else: 4 s more for a server that
needs 2 s until it answers, on the bench shop, and a real dev server needs more. An earlier run may know it already: one
that began on the same files, or one that left them so and measured what it handed over.

A run whose look has no gap leaves a note of it under the per-user folder (``CONTEXER_HOME``), with the digests of its
``look.json`` and pictures, which stay in that run's folder. The note's name is a key of all that is known to change how an
app looks: the files as a tree, the untracked ones included; Contexer's and the browser driver's version, and whether the
browser has a window; ``contexer.toml``; the variables the app is started with; by size and time the installed packages and
each file that no snapshot holds, such as ``.env``, a local database, a folder of uploads and what a build made. When any
of it differs, or cannot be told, the pages are measured again: that is a few seconds, and a wrong "before" is a wrong
report.

What nobody can see from here is data elsewhere. An app that seems to have a server with its data, or that has a service of
its own, is taken from memory only when ``[app] reset`` puts its data back before the pages are opened. It seems so when a
variable or a file such as ``package.json`` names one. No look is used after ``MAX_AGE_SECONDS``: a page can show the date.

The notes are kept outside the project because the coding agent works inside it. A "before" with the change's own faults in
it would excuse them, so a file that is not the one that was measured is not used (``contract/runrecord.py`` says what that
is worth). ``CONTEXER_NO_BASELINE_CACHE=1`` turns this off too.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Iterable, Sequence, Set
from contextlib import suppress
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from contexer import __version__
from contexer.checkpoint.outside import is_database
from contexer.config.project import CONFIG_FILE, ProjectConfig
from contexer.config.user import contexer_home, home_dir
from contexer.contract import Contract
from contexer.contract.runrecord import RecordError, keep_look, project_key, read_record
from contexer.evidence.rundir import write_whole
from contexer.graph.baseline_reuse import MAX_RUNS, OFF_SWITCH
from contexer.graph.context import RunContext
from contexer.graph.facts import BASELINE_DIR
from contexer.look import models
from contexer.look.models import Look, Looks
from contexer.look.paths import page_of
from contexer.procutil import child_env
from contexer.secretfiles import is_template

NOTES_DIR = "looks"
MAX_AGE_SECONDS = 3 * 24 * 3600.0
_FORMAT = 1  # of the notes
_MEASURES = Path(models.__file__).parent  # what a look is measured with: a look of an older measurement is not one of this
_RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")
_FOLDER = re.compile(r"baseline|attempt-\d{1,4}")
# A terminal's own variables, different in each window. Any other one that changed means that the pages are measured again.
_OF_THE_TERMINAL = re.compile(
    r"WT_\w+|TERM\w*|SHLVL|PWD|OLDPWD|_|WINDOWID|SSH_\w+|XDG_SESSION_\w+|VSCODE_\w+|COLUMNS|LINES|PROMPT|PS1|TE?MP|TMPDIR|MSYS\w*|"
    r"SESSIONNAME|COLORTERM|FORCE_COLOR|NO_COLOR|CI|PYTEST_\w+|CONTEXER_HOME|=.*",
    re.IGNORECASE,
)
# Files that no snapshot holds and that are looked at, and all files that are passed on the way: with more there is no key.
MOST_FILES = 3000
_MOST_PASSED = 60_000
# Folders of tools, which write there whenever they run, from files that are in the key.
_OF_A_TOOL = frozenset(
    {".git", ".contexer", "node_modules", ".venv", "venv", "__pycache__", ".next", ".nuxt", ".svelte-kit", ".turbo", ".cache", ".vercel", ".angular"}
    | {".parcel-cache", ".pytest_cache", ".ruff_cache", ".mypy_cache", "coverage", ".playwright-mcp", "playwright-report", "test-results"}
)
# What a build writes anew in two of them, and its server serves: a dev server makes neither.
_BUILT = {".next": "BUILD_ID", ".svelte-kit": "output"}
_LOG_OF_A_DATABASE = re.compile(r"-(?:wal|shm|journal)$", re.IGNORECASE)

# An app keeps its data elsewhere. A variable has the address of a database server, whatever driver is in it, ...
_DATABASE_SERVER = re.compile(
    r"\b(?:postgres(?:ql)?|postgis|mysql2?|mariadb|mssql|sqlserver|oracle|mongodb|redis|rediss|valkey|libsql|cockroachdb|clickhouse|cassandra|neo4j)"
    r"(?:\+[\w.-]+)?://",
    re.IGNORECASE,
)
# ... or it is called after one, or after an API: PGHOST, DB_HOST, NEXT_PUBLIC_API_URL ...
_NAMES_A_SERVER = re.compile(
    r"(?:^|_)(?:PG(?:HOST|SERVICE|DATABASE)|(?:DB|DATABASE|POSTGRES(?:QL)?|PG|MYSQL|MARIADB|MONGO(?:DB)?|REDIS|KV|SQL|SUPABASE|FIREBASE|CONVEX|API|BACKEND"
    r"|GRAPHQL|CMS)(?:_\w+)?_?(?:HOST(?:NAME)?|SERVER|URL|URI|ADDR(?:ESS)?|ENDPOINT|DSN|ORIGIN|BASE|PROJECT_ID))$",
    re.IGNORECASE,
)
# ... unless its value is a file here, or it is what a CI job and the client of a model are told.
_A_FILE_HERE = re.compile(r"(?:file:|sqlite|:memory:|\.{0,2}[\\/]|[a-z]:[\\/])|.*\.(?:db|sqlite3?)$", re.IGNORECASE)
_NOT_OF_THE_APP = re.compile(r"(?:GITHUB|ACTIONS|RUNNER|CI|GITLAB|OPENAI|AZURE_OPENAI|ANTHROPIC)_", re.IGNORECASE)
# ... or one of these files names a server, or the package that talks to one.
_SAYS_WHAT_IT_NEEDS = re.compile(
    r"package\.json|requirements[\w.-]*\.txt|pyproject\.toml|pipfile|gemfile|composer\.json|go\.mod|cargo\.toml|pom\.xml|build\.gradle(?:\.kts)?|mix\.exs"
    r"|(?:docker-)?compose[\w.-]*\.ya?ml|database\.ya?ml|application[\w.-]*\.(?:ya?ml|properties)|appsettings[\w.-]*\.json|schema\.prisma"
    r"|(?:drizzle\.config|knexfile|ormconfig)\.\w+|settings\.py|contexer\.toml",
    re.IGNORECASE,
)
_A_SERVER = re.compile(
    r"\b(?:postgres\w*|postgis|psycopg\w*|asyncpg|pgx?|mysql\w*|pymysql|mariadb|mssql|sqlserver|tedious|oracledb|mongo\w*|redis|ioredis|valkey|cockroachdb|supabase"
    r"|firebase|firestore|dynamodb|cassandra|neo4j|elasticsearch|planetscale|libsql|convex|appwrite|pocketbase|contentful|strapi|graphql-request)\b",
    re.IGNORECASE,
)
_MOST_READ = 200_000  # characters of such a file


@dataclass(frozen=True)
class Known:
    """What an earlier run measured on these files, with its pictures in this run's folder."""

    run: str
    age: float  # seconds
    looks: Looks


def key_of(ctx: RunContext, snapshot: str) -> str | None:
    """A key for how the project looks on the files of ``snapshot`` as it stands now; None when that cannot be told.

    None too with ``--url``: which files that app runs on is not known here.
    """
    if ctx.url or os.environ.get(OFF_SWITCH, "").strip().lower() not in ("", "0", "false", "no"):
        return None
    config = ctx.config()
    if config is None:
        return None
    env = {name: value for name, value in child_env(config.app.env).items() if not _OF_THE_TERMINAL.fullmatch(name)}
    held = {path for path in ctx.shadow._git("ls-tree", "-r", "-z", "--name-only", snapshot).split("\0") if path}
    beside = _beside(ctx.project, held)
    if beside is None:
        return None
    if config.app.reset is not None:  # it makes the data what it was, so when a database file was written says nothing
        beside = {path: seen for path, seen in beside.items() if not is_database(_LOG_OF_A_DATABASE.sub("", path))}
    elif config.app.services or any(_is_elsewhere(name, value) for name, value in env.items()) or _a_file_says_so(ctx.project, [*held, *beside]):
        return None
    said = {
        "format": _FORMAT,
        "contexer": __version__,
        "measured_with": [_digest(file.read_bytes()) for file in sorted(_MEASURES.iterdir()) if file.suffix in (".py", ".js")],
        "browser": _version("playwright"),
        "headless": ctx.runner.headless,  # one with a window draws scrollbars, which take their width from the page
        "tree": ctx.shadow._git("rev-parse", "--verify", f"{snapshot}^{{tree}}").strip(),
        "config": hashlib.sha256(_config_bytes(ctx).replace(b"\r\n", b"\n")).hexdigest(),
        "beside": beside,
        "packages": _packages(ctx.project),
        # Only as part of the digest: the values are the person's, and secrets are among them.
        "env": sorted([name, value] for name, value in env.items()),
    }
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode("utf-8", "surrogatepass")).hexdigest()


def _beside(project: Path, held: Set[str]) -> dict[str, str] | None:
    """The files of ``project`` that are not in the snapshot (``held``), by size and time. A log and a tool's own are left out.

    None when that cannot be told: there are too many of them, or a link leads out of the project to a folder of files.
    """
    root = project.resolve()
    found: dict[str, str] = {}
    waiting, passed = [(root, "")], 0
    while waiting:
        folder, rel = waiting.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return None
        passed += len(entries)
        for entry in entries:
            path = f"{rel}{entry.name}"
            if entry.name in _OF_A_TOOL:
                if built := _BUILT.get(entry.name):
                    found |= {f"{path}/{built}": seen for seen in [_size_and_time(folder / entry.name / built)] if seen}
            elif entry.is_dir():
                where = Path(entry.path).resolve()
                if not where.is_relative_to(root):
                    return None
                if where == folder / entry.name:  # what a link in the project leads to is passed where it is
                    waiting.append((where, f"{path}/"))
            elif path not in held and not entry.name.lower().endswith(".log"):
                found[path] = _size_and_time(Path(entry.path))
        if len(found) > MOST_FILES or passed > _MOST_PASSED:
            return None
    return found


def _size_and_time(file: Path) -> str:
    try:
        stat = file.stat()  # of `.env -> ../shared/app.env` what is behind the link, which is what the app reads
    except OSError:
        return ""
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def _is_elsewhere(name: str, value: str) -> bool:
    """Whether a variable tells that the data of the app are on a server. Its value goes no further than this."""
    value = value.strip(" \t\r\n'\"")
    if not value or _NOT_OF_THE_APP.match(name):
        return False
    return bool(_DATABASE_SERVER.search(value) or (_NAMES_A_SERVER.search(name) and not _A_FILE_HERE.match(value)))


def _a_file_says_so(project: Path, paths: Iterable[str]) -> bool:
    """Whether a file of the project tells the same: one that names what the app needs, or an env file. Only that is taken from it."""
    for path in paths:
        name = path.rpartition("/")[2]
        env_file = name.lower().startswith((".env", ".dev.vars")) and not is_template(name.lower())
        if not env_file and not _SAYS_WHAT_IT_NEEDS.fullmatch(name):
            continue
        try:
            with (project / path).open(encoding="utf-8", errors="replace") as file:
                text = file.read(_MOST_READ)
        except OSError:
            continue
        if env_file:
            lines = [line.strip().removeprefix("export ").partition("=") for line in text.splitlines() if not line.lstrip().startswith("#")]
            if any(_is_elsewhere(name.strip(), value) for name, _, value in lines):
                return True
        elif _A_SERVER.search(text):
            return True
    return False


def any_note(project: Path) -> bool:
    """Whether an earlier run left one for this project at all: without any, no key is worked out."""
    try:
        return any(_notes(project).glob("*.json"))
    except OSError:
        return False


def keep(ctx: RunContext, key: str, folder: Path, looks: Looks, file: str) -> bool:
    """Note that ``looks`` (``folder / file``) is how the project looks under ``key``. Not one with a gap. Never fails a run.

    The digest is of what this process measured, and not of the file: something else may have written to that by now.
    """
    if not looks.measured or looks.why or not all(_whole(look) for look in looks.looks if look.after or look.path in looks.opened.values()):
        return False
    try:
        digests = {file: _digest(text_of(looks).encode("utf-8"))}
        for name in pictures(looks):
            picture = ctx.run.path / name
            if picture.is_file():
                digests[name] = _digest(picture.read_bytes())
        home_dir()  # the per-user folder, owner-only when this creates it
        notes = _notes(ctx.project)
        notes.mkdir(parents=True, exist_ok=True)
        for old in notes.glob("*.json"):
            if time.time() - old.stat().st_mtime > MAX_AGE_SECONDS:
                old.unlink(missing_ok=True)
        labels = {f"{contract.id}/{criterion.id}": contract.content_hash() for contract in _contracts(ctx) for criterion in contract.criteria}
        note = {"run": ctx.run.run_id, "folder": folder.name, "file": file, "at": time.time(), "digests": digests, "checks": labels}
        write_whole(notes / f"{key}.json", json.dumps(note, indent=1))
    except (OSError, ValueError):
        return False
    return True


def find(ctx: RunContext, key: str, needed: Sequence[str]) -> Known | None:
    """How these files looked in an earlier run, with each of the pages ``needed`` in it; None when no run can say.

    A look that a check left behind is kept only when the check is the same today: its state is named after the check. The
    pictures are copied into this run's ``baseline`` folder, so that its report is whole when the other run is deleted.
    """
    try:
        note = json.loads((_notes(ctx.project) / f"{key}.json").read_text(encoding="utf-8"))
        run, folder, file, digests = str(note["run"]), str(note["folder"]), str(note["file"]), dict(note["digests"])
        age = time.time() - float(note["at"])
        if not (_RUN_ID.fullmatch(run) and _FOLDER.fullmatch(folder) and Path(file).name == file and 0 <= age <= MAX_AGE_SECONDS):
            return None
        there = ctx.run.path.parent / run
        kept = _read(there / folder / file, digests.get(file))
        if kept is None:
            return None
        now = {f"{contract.id}/{criterion.id}": contract.content_hash() for contract in _contracts(ctx) for criterion in contract.criteria}
        then = dict(note["checks"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if ctx.signed_in_state is None and _signs_in(ctx.config()):
        return None  # what is behind the sign-in is not this run's to show while it has none
    if not all(_covers(kept, address, signs_in=_signs_in(ctx.config())) for address in needed):
        return None
    # Of a page that a check only opened, nothing is the check's: it is a page that was opened by its address.
    opened = {**{address: page_of(address) for address in needed}, **kept.opened}
    names = _copied(there, ctx.run.path, pictures(kept), digests)
    ours: list[Look] = []
    for look in kept.looks:
        after = "" if look.as_opened else look.after
        if after and now.get(after, "") != then.get(after):
            continue
        if not after and any(look.path == other.path and not other.after for other in ours):
            continue  # two checks that opened one page
        shots = {width: names[shot] for width, shot in look.shots.items() if shot in names}
        ours.append(look.model_copy(update={"after": after, "same_as": "", "shots": shots, "dark_shot": names.get(look.dark_shot, "")}))
    return Known(run=run, age=age, looks=kept.model_copy(update={"looks": ours, "opened": opened}))


def note_measured(ctx: RunContext, looks: Looks) -> None:
    """Note the digest of how the project looked when this run found it, gaps and all, for :func:`measured_in`. Never fails a run."""
    try:
        home_dir()
        folder = _notes(ctx.project) / "measured"
        folder.mkdir(parents=True, exist_ok=True)
        write_whole(folder / f"{ctx.run.run_id}.txt", _digest(text_of(looks).encode("utf-8")))
        for old in sorted(folder.glob("*.txt"), reverse=True)[MAX_RUNS:]:  # no run takes anything from an older one
            old.unlink(missing_ok=True)
    except OSError:
        return


def measured_in(ctx: RunContext, run: str, file: str) -> Looks | None:
    """How the project looked when ``run`` found it (``file`` in its baseline), for a run that takes its earlier checks from that one (#261).

    None when nobody noted what that run measured, or its file is another one now.
    """
    if not _RUN_ID.fullmatch(run):
        return None
    try:
        digest = (_notes(ctx.project) / "measured" / f"{run}.txt").read_text(encoding="utf-8")
        return _read(ctx.run.path.parent / run / BASELINE_DIR / file, digest)
    except (OSError, ValueError):
        return None


def write_noted(ctx: RunContext, name: str, looks: Looks) -> None:
    """Write ``looks`` to ``name`` in the run folder, for :func:`read_noted`. Never fails a run: this process has them in memory.

    The digest comes first. The coding agent can stop the write, and what lies there is then not what was noted.
    """
    text = text_of(looks)
    with suppress(OSError, ValueError):
        keep_look(ctx.project, ctx.run.run_id, name, _digest(text.encode("utf-8")))
    with suppress(OSError):
        (ctx.run.path / name).parent.mkdir(parents=True, exist_ok=True)
        write_whole(ctx.run.path / name, text)


def read_noted(ctx: RunContext, name: str) -> Looks | None:
    """The looks in ``name`` of the run folder, for a run that is resumed. None when they are not what this run measured."""
    try:
        record = read_record(ctx.project, ctx.run.run_id)
        return _read(ctx.run.path / name, record.looks.get(name)) if record is not None else None
    except (OSError, ValueError, RecordError):
        return None


def text_of(looks: Looks) -> str:
    """``looks`` as they are written into a run folder."""
    return looks.model_dump_json(indent=1)


def _read(file: Path, digest: object) -> Looks | None:
    """The looks in ``file`` when they are those with this ``digest``. A line may end in the way of the system it was written on."""
    written = file.read_bytes().replace(b"\r\n", b"\n")
    return Looks.model_validate_json(written) if _digest(written) == digest else None


def pictures(looks: Looks) -> list[str]:
    """Every picture of ``looks``, as they name it."""
    return list(dict.fromkeys(name for look in looks.looks for name in (*look.shots.values(), look.dark_shot) if name))


def _copied(there: Path, here: Path, names: Sequence[str], digests: dict[str, str]) -> dict[str, str]:
    """The pictures that are still what was measured, copied from one run folder into another: old name -> new name."""
    place = Path("baseline") / "earlier"
    copied: dict[str, str] = {}
    for name in names:
        try:
            source = (there / name).resolve()
            if not source.is_relative_to(there.resolve()):
                continue
            data = source.read_bytes()
            if _digest(data) != digests.get(name):
                continue
            (here / place).mkdir(parents=True, exist_ok=True)
            new = place / f"{len(copied) + 1:03d}.jpg"
            (here / new).write_bytes(data)
        except OSError:
            continue
        copied[name] = new.as_posix()
    return copied


def _covers(kept: Looks, address: str, *, signs_in: bool) -> bool:
    """Whether the page at ``address`` was measured as it opens. Behind a sign-in only by the address it was opened with:
    a check can be one that runs signed out, and its look does not say so."""
    if address in kept.opened:
        path = kept.opened[address]
        return any(look.path == path and not look.after and _whole(look) for look in kept.looks)
    return not signs_in and any(look.path == page_of(address) and look.as_opened and _whole(look) for look in kept.looks)


def _whole(look: Look) -> bool:
    return bool(look.pages) and not look.problem


def _signs_in(config: ProjectConfig | None) -> bool:
    return config is not None and config.auth is not None


def _contracts(ctx: RunContext) -> list[Contract]:
    return [*([ctx.contract] if ctx.contract is not None else []), *ctx.others, *ctx.unbuilt]


def _config_bytes(ctx: RunContext) -> bytes:
    if ctx.guard is not None:
        return ctx.guard.saved.get(CONFIG_FILE) or b""
    try:
        return (ctx.project / CONFIG_FILE).read_bytes()
    except OSError:
        return b""


def _packages(project: Path) -> list[list[str]]:
    """The installed packages, by the time each folder changed: an install writes there. Not a file in one that was edited.

    ``checkpoint/outside.py`` sees that too and reads every file for it, which took 8 s for 345 packages: more than the
    start of an app that this is here to save.
    """
    found: list[list[str]] = []
    of_python = [f"{env}/{lib}/site-packages" for env in (".venv", "venv", "*/.venv", "*/venv") for lib in ("Lib", "lib/python*")]
    for pattern in ("node_modules", "*/node_modules", "*/*/node_modules", *of_python):
        for folder in sorted(project.glob(pattern)):
            if "node_modules" in folder.relative_to(project).parts[:-1]:
                continue
            try:
                entries = [(entry.name, entry.stat().st_mtime_ns) for entry in os.scandir(folder) if not entry.name.startswith((".cache", ".vite", "__pycache__"))]
            except OSError:
                entries = []
            found.append([folder.relative_to(project).as_posix(), _digest(json.dumps(sorted(entries)).encode("utf-8", "surrogatepass"))])
    return found


def _version(package: str) -> str:
    try:
        return version(package)
    except PackageNotFoundError:
        return ""


def _notes(project: Path) -> Path:
    return contexer_home() / NOTES_DIR / project_key(project)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
