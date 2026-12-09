"""The read tools of Contexer's own agents: ``read_file`` and ``grep``.

The Diagnoser, the Planner, the Reviewer and the Prover read a project with these two and nothing else.
Both are read-only, confined to the project, and closed to Contexer's own files, version control,
dependencies and files that hold credentials.

What they return is sized for a conversation that is sent again at every step: a file read is a window
of lines that says how to ask for the next one, and a search returns a few short matches and says how
many more there are.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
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
_MAX_READ_LINES = 400
_MAX_MATCHES = 60
_MAX_LINE_CHARS = 300
_MAX_PATTERN_CHARS = 300
_MAX_SEARCHED_LINE = 2_000
_MAX_WALKED_FILES = 20_000
# A group that ends in a quantifier and is itself repeated: the shape of a pattern that backtracks without end.
_NESTED_QUANTIFIER = re.compile(r"\([^()]*[+*][^()]*\)\s*(?:[+*]|\{\d*,\d*\})")
# One search, from the first folder walked to the answer. A regular expression holds the interpreter
# lock while it runs, so no timeout in this process can stop one: it runs in a process that can be killed.
_SEARCH_SECONDS = 2.0
# What starting the walk may use of that before a regular expression gets the rest, and what stopping its process may take.
_LISTING_SECONDS = 1.0
_STOP_MARGIN = 0.5
# The search process: standard library only, so it starts fast and needs nothing of Contexer's on its path.
_REGEX_CHILD = """
import json, re, sys
job = json.loads(sys.stdin.buffer.read())
try:
    regex = re.compile(job["pattern"])
except Exception as exc:
    print(json.dumps({"error": str(exc)}))
    sys.exit(0)
found = 0
for path, name in job["files"]:
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except (OSError, UnicodeDecodeError):
        continue
    for number, line in enumerate(lines, 1):
        if regex.search(line[: job["searched"]]):
            print(json.dumps([name, number, line.strip()[: job["shown"]]]), flush=True)
            found += 1
            if found >= job["most"]:
                sys.exit(0)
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
    lines: int = Field(200, description="How many lines to read.")


class _Grep(BaseModel):
    pattern: str = Field(description="The text to look for, exactly as it is written in the file.")
    path: str = Field(".", description="A file or folder inside the project to search; the whole project by default.")
    regex: bool = Field(False, description="True when the pattern is a regular expression and not literal text.")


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

    def read_file(path: str, start: int = 1, lines: int = 200) -> str:
        target = resolve(path)
        if isinstance(target, str):
            return target
        if not target.is_file():
            return f"Error: there is no file '{path}' in the project."
        if target.stat().st_size > _MAX_FILE_BYTES:
            return f"Error: '{path}' is too large to read ({target.stat().st_size:,} bytes). Use grep to find the part you need."
        try:
            content = target.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return f"Error: '{path}' is not a text file."
        first = max(1, start)
        last = min(len(content), first + max(1, min(lines, _MAX_READ_LINES)) - 1)
        if first > len(content):
            return f"Error: '{path}' has {len(content)} lines."
        body = [f"{n}: {content[n - 1][:_MAX_LINE_CHARS]}" for n in range(first, last + 1)]
        more = f"\n... {len(content) - last} more line(s)" if last < len(content) else ""
        return "\n".join(body) + more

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

    def grep(pattern: str, path: str = ".", regex: bool = False) -> str:
        target = resolve(path)
        if isinstance(target, str):
            return target
        if len(pattern) > _MAX_PATTERN_CHARS:
            return f"Error: the pattern is longer than {_MAX_PATTERN_CHARS} characters. Search for a shorter, more exact one."
        if regex and _NESTED_QUANTIFIER.search(pattern):
            # Refused at once: the time limit below would stop it too, two seconds later.
            return "Error: the pattern repeats a group that already repeats (a nested quantifier such as (a+)+). Write it without the nesting."
        started = monotonic()
        deadline = started + _SEARCH_SECONDS
        files = [target] if target.is_file() else _open_files(target, deadline)
        out_of_time = f"Stopped at the limit of {_SEARCH_SECONDS:g} seconds before every file was searched. Narrow the path."
        matches: list[str] = []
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
            matches, problem = _regex_matches(pattern, listed, deadline - monotonic() - _STOP_MARGIN)
            stopped = problem or stopped
        else:
            for file in files:
                if monotonic() > deadline:
                    stopped = out_of_time
                    break
                name = searchable(file)
                try:
                    lines = file.read_text(encoding="utf-8").splitlines() if name else []
                except (OSError, UnicodeDecodeError):
                    continue
                matches += [
                    f"{name}:{number}: {line.strip()[:_MAX_LINE_CHARS]}"
                    for number, line in enumerate(lines, 1)
                    if pattern in line[:_MAX_SEARCHED_LINE]
                ][: _MAX_MATCHES - len(matches)]
                if len(matches) >= _MAX_MATCHES:
                    break
        if len(matches) >= _MAX_MATCHES:
            return "\n".join(matches[:_MAX_MATCHES]) + f"\n... stopped at {_MAX_MATCHES} matches; narrow the pattern or the path"
        if stopped:
            return "\n".join([*matches, stopped])
        return "\n".join(matches) if matches else f"No match for '{pattern}'."

    return [
        StructuredTool.from_function(
            read_file,
            name="read_file",
            description="Read part of a file in the project, with line numbers.",
            args_schema=_ReadFile,
        ),
        StructuredTool.from_function(
            grep,
            name="grep",
            description="Search the project's files for a text, exactly as written. Returns file:line: text. "
            "With regex true the pattern is a regular expression. A search stops after two seconds.",
            args_schema=_Grep,
        ),
    ]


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


def _regex_matches(pattern: str, files: list[tuple[str, str]], seconds: float) -> tuple[list[str], str]:
    """Search ``files`` (path, name to show) with a regular expression, in a process that is killed after ``seconds``.

    Returns the matches found and, when the search did not finish, an error the model can read.
    """
    job = {"pattern": pattern, "files": files, "searched": _MAX_SEARCHED_LINE, "shown": _MAX_LINE_CHARS, "most": _MAX_MATCHES}
    problem = ""
    try:
        ran = subprocess.run(
            [sys.executable, "-I", "-S", "-c", _REGEX_CHILD],
            input=json.dumps(job).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=max(seconds, 0.1),
        )
        output = ran.stdout
        if ran.returncode != 0:
            problem = "Error: the regular expression search failed. Search for the literal text instead."
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or b""
        problem = (
            f"Error: the regular expression ran into the limit of {_SEARCH_SECONDS:g} seconds and was stopped. "
            "Write a simpler one, search a narrower path, or search for the literal text."
        )
    except OSError as exc:
        return [], f"Error: the regular expression search could not start ({exc}). Search for the literal text instead."
    matches: list[str] = []
    for raw in output.split(b"\n")[:-1]:  # a line cut off by the stop has no newline, and is dropped
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if isinstance(item, dict):
            return [], f"Error: '{pattern}' is not a valid regular expression: {item.get('error', '')}"
        name, number, line = item
        matches.append(f"{name}:{number}: {line}")
    return matches, problem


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
