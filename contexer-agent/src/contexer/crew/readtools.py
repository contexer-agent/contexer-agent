"""The read tools of Contexer's own agents: ``read_file`` and ``grep``.

The Diagnoser, the Planner, the Reviewer and the Prover read a project with these two and nothing else.
Both are read-only, confined to the project, and closed to Contexer's own files, version control,
dependencies and files that hold credentials.

What they return is sized for a conversation that is sent again at every step: a file read is a window
of lines that says how to ask for the next one, and a search returns a few short matches and says how
many more there are.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from time import monotonic

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

# What the read tools never open: Contexer's own files, version control, dependencies, secrets.
_CLOSED_DIRS = {".contexer", ".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build", ".aws", ".ssh", ".gnupg"}
# Files that hold credentials by convention, lower case. The read tools send what they read to a model provider,
# and from there it can reach the coding agent's prompt and a pull request.
_SECRET_NAMES = {".envrc", ".npmrc", ".netrc", ".pypirc", ".git-credentials", ".dev.vars", "credentials.toml"}
_SECRET_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx")
_SECRET_PREFIXES = (".env.", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
_MAX_FILE_BYTES = 400_000
# The most one call may return, whatever it asks for: lines of a file, matches of a search, characters of a line.
_MAX_READ_LINES = 400
_MAX_MATCHES = 60
_MAX_LINE_CHARS = 300
# What a call gets when it does not say (#241). A result stays in the conversation and is sent again at
# every later step, so the default is what a reader needs most of the time and the answer says how to
# get the rest. The window is 100 lines and not less: SWE-agent (arXiv 2405.15793) measured a 100-line
# file viewer above whole files and a 30-line one below both.
DEFAULT_READ_LINES = 100
# Lines past a default window that come with it: a second call for so few would send the first window again.
_READ_SLACK = 20
DEFAULT_MATCHES = 20
# A matching line as a search shows it: this much of it, around the match. `read_file` shows the whole line.
GREP_LINE_CHARS = 160
# Matches past the ones shown that are still counted, so the answer can say how many were left out.
_MAX_COUNTED = 1_000
_MAX_PATTERN_CHARS = 300
_MAX_SEARCHED_LINE = 2_000
_MAX_WALKED_FILES = 20_000
# What a call on a path that is not there is shown of the nearest folder that is: this many names, each this long.
_MAX_LISTED_NAMES = 10
_MAX_NAME_CHARS = 60
# What marks a pattern as written for a regular expression: an alternation, an escaped parenthesis, `.*`, a class.
_REGEX_LIKE = re.compile(r"\||\\\(|\.\*|\[")
# A group that ends in a quantifier and is itself repeated: the shape of a pattern that backtracks without end.
_NESTED_QUANTIFIER = re.compile(r"\([^()]*[+*][^()]*\)\s*(?:[+*]|\{\d*,\d*\})")
# One search, from the first folder walked to the answer. A regular expression holds the interpreter
# lock while it runs, so no timeout in this process can stop one: it runs in a process that can be killed.
# Starting that process is not counted: on a loaded laptop it took most of the limit, and `tot.l` failed.
_SEARCH_SECONDS = 2.0
# How long the search process may take to start and say it is ready, before the search is given up.
_START_SECONDS = 20.0
# What starting the walk may use of that before a regular expression gets the rest, and what stopping its process may take.
_LISTING_SECONDS = 1.0
_STOP_MARGIN = 0.5
# The search process: standard library only, so it starts fast and needs nothing of Contexer's on its path.
# A match is a line [name, number, text, where the match starts, its length, whether the line is longer
# than what was searched]; the last line is {"more": matches past the ones shown}.
_REGEX_CHILD = """
import json, re, sys
print("ready", flush=True)
job = json.loads(sys.stdin.buffer.read())
try:
    regex = re.compile(job["pattern"])
except Exception as exc:
    print(json.dumps({"error": str(exc)}))
    sys.exit(0)
found = 0
more = 0
for path, name in job["files"]:
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except (OSError, UnicodeDecodeError):
        continue
    for number, line in enumerate(lines, 1):
        searched = line[: job["searched"]]
        match = regex.search(searched)
        if not match:
            continue
        if found < job["most"]:
            print(json.dumps([name, number, searched, match.start(), match.end() - match.start(), len(line) > len(searched)]), flush=True)
            found += 1
            continue
        more += 1
        if more >= job["counted"]:
            print(json.dumps({"more": more}))
            sys.exit(0)
print(json.dumps({"more": more}))
"""


def existing_files(names: Sequence[str], project_dir: Path) -> list[str]:
    """The names that are files inside the project and outside the closed folders, as paths from its root.

    Everything else is dropped: an absolute path, a path that leaves the project, a folder, a file that
    is not there, Contexer's own files, a file that holds credentials. This is the one check every
    model-written file list passes before a coding agent reads it.
    """
    root = Path(project_dir).resolve()
    files: list[str] = []
    for name in names:
        raw = name.strip().replace("\\", "/")
        if not raw or raw.startswith("/") or ":" in raw.split("/")[0]:
            continue  # absolute, or a drive or scheme
        try:
            target = (root / raw).resolve()
        except OSError:
            continue
        if root not in target.parents or not target.is_file() or _closed(target.relative_to(root)):
            continue
        relative = target.relative_to(root).as_posix()
        if relative not in files:
            files.append(relative)
    return files


class _ReadFile(BaseModel):
    path: str = Field(description="A file path inside the project, e.g. 'src/app.js'.")
    start: int = Field(1, description="The first line to read (1 is the top).")
    lines: int = Field(
        DEFAULT_READ_LINES, description=f"How many lines to read: {DEFAULT_READ_LINES} unless you need more, at most {_MAX_READ_LINES}."
    )


class _Grep(BaseModel):
    pattern: str = Field(description="The text to look for, exactly as it is written in the file.")
    path: str = Field(".", description="A file or folder inside the project to search; the whole project by default.")
    regex: bool = Field(False, description="True when the pattern is a regular expression and not literal text.")
    limit: int = Field(DEFAULT_MATCHES, description=f"How many matches to return: {DEFAULT_MATCHES} unless you need more, at most {_MAX_MATCHES}.")


def project_tools(project_dir: Path) -> list[BaseTool]:
    """``read_file`` and ``grep``: read-only, confined to the project, closed to Contexer's files and secrets."""
    root = Path(project_dir).resolve()

    def resolve(path: str) -> Path | str:
        raw = path.strip() or "."
        try:
            target = (root / raw).resolve()
        except OSError as exc:
            return f"Error: '{path}' is not a usable path: {exc}"
        if target != root and root not in target.parents:
            return f"Error: '{path}' is outside the project. Only files inside the project can be read."
        closed = _closed(target.relative_to(root))
        if closed:
            return f"Error: '{path}' is not available: {closed}"
        return target

    def read_file(path: str, start: int = 1, lines: int = DEFAULT_READ_LINES) -> str:
        target = resolve(path)
        if isinstance(target, str):
            return target
        if not target.exists():
            return _not_there(path, target, root)
        if not target.is_file():
            return f"Error: '{_said(path)}' is a folder, not a file. {_holds(target, root, 'It')} Read one of its files, or search it with grep."
        if target.stat().st_size > _MAX_FILE_BYTES:
            return f"Error: '{path}' is too large to read ({target.stat().st_size:,} bytes). Use grep to find the part you need."
        try:
            content = target.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return f"Error: '{path}' is not a text file."
        total = len(content)
        first = max(1, start)
        if first > total:
            return f"Error: '{path}' has {total} lines."
        last = min(total, first + max(1, min(lines, _MAX_READ_LINES)) - 1)
        if lines >= DEFAULT_READ_LINES and total - last <= _READ_SLACK and total - first < _MAX_READ_LINES:
            last = total
        body = [f"{n}: {content[n - 1][:_MAX_LINE_CHARS]}" for n in range(first, last + 1)]
        # One closing line, always: which lines these are of how many, and the call that gives the next ones.
        if last < total:
            asked = " ".join(path.split())[:_MAX_LINE_CHARS]
            closing = (
                f'[lines {first}-{last} of {total}. Next window: read_file(path="{asked}", start={last + 1}); '
                f"lines may be up to {_MAX_READ_LINES}.]"
            )
        else:
            closing = f"[lines {first}-{last} of {total}: the end of the file.]"
        return "\n".join([*body, closing])

    def searchable(file: Path) -> str:
        """The file's path from the project's root when a search may open it, else ''."""
        relative = file.relative_to(root)
        try:
            real = file.resolve()
            # A link or a junction can point out of the project or into a closed folder; the name alone does not say.
            if root not in real.parents or _closed(relative) or _closed(real.relative_to(root)) or real.stat().st_size > _MAX_FILE_BYTES:
                return ""
        except OSError:
            return ""
        return relative.as_posix()

    def grep(pattern: str, path: str = ".", regex: bool = False, limit: int = DEFAULT_MATCHES) -> str:
        target = resolve(path)
        if isinstance(target, str):
            return target
        if not target.exists():
            # Before, the walk found no file and the answer was "No match": read as "it is there and does not say this".
            return _not_there(path, target, root)
        if len(pattern) > _MAX_PATTERN_CHARS:
            return f"Error: the pattern is longer than {_MAX_PATTERN_CHARS} characters. Search for a shorter, more exact one."
        if regex and _NESTED_QUANTIFIER.search(pattern):
            # Refused at once: the time limit below would stop it too, two seconds later.
            return "Error: the pattern repeats a group that already repeats (a nested quantifier such as (a+)+). Write it without the nesting."
        most = max(1, min(limit, _MAX_MATCHES))
        started = monotonic()
        deadline = started + _SEARCH_SECONDS
        files = [target] if target.is_file() else _open_files(target, deadline)
        out_of_time = f"Stopped at the limit of {_SEARCH_SECONDS:g} seconds before every file was searched. Narrow the path."
        matches: list[str] = []
        more: int | None = 0  # matches past the ones shown; None when the search was stopped before it could count
        stopped = ""  # why the search ended before its last file
        if regex:
            listed: list[tuple[str, str]] = []
            for file in files:
                if monotonic() > started + _LISTING_SECONDS:
                    stopped = out_of_time
                    break
                name = searchable(file)
                if name:
                    listed.append((str(file), name))
            matches, more, problem = _regex_matches(pattern, listed, most, deadline - monotonic() - _STOP_MARGIN)
            stopped = problem or stopped
        else:
            counted = 0
            for file in files:
                if monotonic() > deadline:
                    stopped = out_of_time
                    break
                name = searchable(file)
                try:
                    lines = file.read_text(encoding="utf-8").splitlines() if name else []
                except (OSError, UnicodeDecodeError):
                    continue
                for number, line in enumerate(lines, 1):
                    at = line[:_MAX_SEARCHED_LINE].find(pattern)
                    if at < 0:
                        continue
                    if len(matches) < most:
                        matches.append(f"{name}:{number}: {_match_line(line, at, len(pattern))}")
                    else:
                        counted += 1
                if counted >= _MAX_COUNTED:
                    break
            more = counted
        if len(matches) >= most and (more or stopped):
            # The search was cut. One closing line says by how much, and what to do about it.
            if not more:  # stopped before anything past these was counted
                left = f"... more matches may exist: the search was stopped at its limit of {_SEARCH_SECONDS:g} seconds."
            else:
                at_least = "at least " if more >= _MAX_COUNTED or stopped else ""
                left = f"... {at_least}{min(more, _MAX_COUNTED):,} more match(es) not shown."
            wider = f", or ask for up to {_MAX_MATCHES} with limit" if most < _MAX_MATCHES else ""
            return "\n".join([*matches, f"{left} Narrow the pattern or the path{wider}."])
        if stopped:
            return "\n".join([*matches, stopped])
        if matches:
            return "\n".join(matches)
        # A pattern written as a regular expression and sent as text finds nothing, and "No match" alone does not say why.
        as_text = " Searched as literal text. Set regex to true if this is a regular expression." if not regex and _REGEX_LIKE.search(pattern) else ""
        return f"No match for '{pattern}'.{as_text}"

    return [
        StructuredTool.from_function(
            read_file,
            name="read_file",
            description=f"Read a window of a file in the project, with line numbers: {DEFAULT_READ_LINES} lines from `start` "
            f"unless `lines` asks for more (at most {_MAX_READ_LINES}). The last line of the answer says which lines "
            "these are of how many, and where the next window starts.",
            args_schema=_ReadFile,
        ),
        StructuredTool.from_function(
            grep,
            name="grep",
            description="Search the project's files for a text, exactly as written. Returns file:line: text, "
            f"{DEFAULT_MATCHES} matches unless `limit` asks for more (at most {_MAX_MATCHES}), a long line cut around the match. "
            "When there are more matches the last line says how many: narrow the pattern or the path. "
            "With regex true the pattern is a regular expression. A search stops after two seconds.",
            args_schema=_Grep,
        ),
    ]


def _said(path: str) -> str:
    """A path as the model wrote it, on one capped line: it goes back into the answer."""
    return " ".join(path.split())[:_MAX_LINE_CHARS]


def _not_there(path: str, target: Path, root: Path) -> str:
    """What a call on a path that does not exist is told: that it is not there, and what the nearest folder holds.

    ``target`` passed ``resolve``: it is inside the project and no part of it is closed, so neither is
    any folder above it. The nearest one that exists is listed, so the next call can name something real.
    """
    nearest = target.parent
    while nearest != root and root in nearest.parents and not nearest.is_dir():
        nearest = nearest.parent
    if nearest != root and root not in nearest.parents:
        nearest = root
    missing = target.relative_to(nearest).parts[0] if target != nearest else ""
    where = "The project's root" if nearest == root else f"`{nearest.relative_to(root).as_posix()}/`"
    return f"Error: there is no file or folder '{_said(path)}' in the project. {_holds(nearest, root, where, like=missing)}"


def _holds(folder: Path, root: Path, where: str, like: str = "") -> str:
    """``<where> holds: a, b/, c (and 12 more).``: at most ``_MAX_LISTED_NAMES`` names of ``folder``, a folder with a slash.

    Never a name the tools would refuse to open (a closed folder, a file that holds credentials, a link
    that leads out of the project): saying it is there would tell what a read is not allowed to.
    The names closest to ``like`` (what was asked for and is not there) come first, then the alphabet.
    """
    names: list[str] = []
    try:
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except OSError:
        entries = []
    for entry in entries[:_MAX_WALKED_FILES]:
        child = Path(entry.path)
        try:
            real = child.resolve()
            if root not in real.parents or _closed(child.relative_to(root)) or _closed(real.relative_to(root)):
                continue
            names.append(entry.name[:_MAX_NAME_CHARS] + ("/" if real.is_dir() else ""))
        except (OSError, ValueError):
            continue
    if not names:
        return f"{where} holds nothing this tool can open."
    close = difflib.get_close_matches(like, names, n=3, cutoff=0.6) if like else []
    shown = [*close, *(name for name in names if name not in close)][:_MAX_LISTED_NAMES]
    more = f" (and {len(names) - len(shown)} more)" if len(names) > len(shown) else ""
    return f"{where} holds: {', '.join(shown)}{more}."


def _match_line(line: str, at: int, length: int, longer: bool = False) -> str:
    """A matching line as a search shows it: whole when it is short, else ``GREP_LINE_CHARS`` of it around the match.

    ``at`` and ``length`` say where the match is in ``line``; ``longer`` that the line goes on past what was given.
    """
    text = line.strip()
    if len(text) <= GREP_LINE_CHARS and not longer:
        return text
    at = max(0, at - (len(line) - len(line.lstrip())))
    # From the start of the line when the match begins in view; else with a quarter of the room before it.
    start = 0 if at + min(length, GREP_LINE_CHARS // 2) <= GREP_LINE_CHARS else at - GREP_LINE_CHARS // 4
    piece = text[start : start + GREP_LINE_CHARS]
    return ("..." if start else "") + piece + ("..." if longer or start + GREP_LINE_CHARS < len(text) else "")


def _open_files(folder: Path, deadline: float) -> list[Path]:
    """The files under ``folder``, without ever stepping into a closed folder (``node_modules`` can hold 100,000 files).

    The walk stops at ``deadline`` (a ``monotonic`` time) with what it has: the search that follows says it ran out of time.
    """
    found: list[Path] = []
    for here, folders, names in os.walk(folder):
        folders[:] = sorted(name for name in folders if name not in _CLOSED_DIRS)
        found.extend(Path(here) / name for name in sorted(names))
        if len(found) > _MAX_WALKED_FILES or monotonic() > deadline:
            break
    return found


def _regex_matches(pattern: str, files: list[tuple[str, str]], most: int, seconds: float) -> tuple[list[str], int | None, str]:
    """Search ``files`` (path, name to show) with a regular expression, in a process that is killed after ``seconds``.

    Returns at most ``most`` matches, how many more there were (None when the search was stopped before
    it had counted them) and, when the search did not finish, an error the model can read.
    """
    job = {"pattern": pattern, "files": files, "searched": _MAX_SEARCHED_LINE, "most": most, "counted": _MAX_COUNTED}
    problem = ""
    try:
        process = subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", _REGEX_CHILD],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        return [], 0, f"Error: the regular expression search could not start ({exc}). Search for the literal text instead."
    # The limit is for the search, so it starts when the process says it is ready. A process that never
    # says so is killed after _START_SECONDS, which ends the read below.
    starting = threading.Timer(_START_SECONDS, process.kill)
    starting.start()
    try:
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(json.dumps(job).encode())
        process.stdin.close()
        ready = process.stdout.readline()
    except OSError:  # the process was killed while the job was handed over
        ready = b""
    finally:
        starting.cancel()
    if ready.strip() != b"ready":
        process.kill()
        process.wait()
        return [], 0, "Error: the regular expression search did not start in time. Search for the literal text instead."
    # The rest is read through the same reader as the ready line: what came with that line may already be in
    # its buffer. `communicate` reads the pipe itself on Linux and macOS and lost it (CI, 2026-12-10).
    stopped = threading.Event()

    def stop() -> None:
        if process.poll() is None:
            stopped.set()
            process.kill()

    searching = threading.Timer(max(seconds, 0.1), stop)
    searching.start()
    try:
        output = process.stdout.read() if process.stdout is not None else b""
    finally:
        searching.cancel()
    process.wait()
    if not stopped.is_set() and process.returncode != 0:
        problem = "Error: the regular expression search failed. Search for the literal text instead."
    if stopped.is_set():
        problem = (
            f"Error: the regular expression ran into the limit of {_SEARCH_SECONDS:g} seconds and was stopped. "
            "Write a simpler one, search a narrower path, or search for the literal text."
        )
    matches: list[str] = []
    more: int | None = None
    for raw in output.split(b"\n")[:-1]:  # a line cut off by the stop has no newline, and is dropped
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if isinstance(item, dict):
            if "error" in item:
                return [], 0, f"Error: '{pattern}' is not a valid regular expression: {item.get('error', '')}"
            more = int(item.get("more", 0))
            continue
        name, number, line, at, length, longer = item
        matches.append(f"{name}:{number}: {_match_line(line, at, length, longer)}")
    return matches, more, problem


def _closed(relative: Path) -> str:
    """Why a path inside the project may not be read, or '' when it may."""
    parts = relative.parts
    for part in parts[:-1] if parts else ():
        if part in _CLOSED_DIRS:
            return f"`{part}/` is closed to this tool."
    if parts and parts[-1] in _CLOSED_DIRS:
        return f"`{parts[-1]}/` is closed to this tool."
    name = parts[-1].lower() if parts else ""
    if name == ".env" or name in _SECRET_NAMES or name.endswith(_SECRET_SUFFIXES) or name.startswith(_SECRET_PREFIXES):
        return "environment and credential files hold secrets."
    return ""
