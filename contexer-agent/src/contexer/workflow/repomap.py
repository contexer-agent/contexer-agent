"""A ranked map of a project's files, small enough to put in an agent's first message.

``RepositoryContext.format_summary`` names the framework and ten files in the order of the alphabet. On
a real repository that told the Planner nothing about where things are, and it spent its steps finding
out (#241). The map is the layout it was looking for: the files that matter most for the task first,
with their length and their top-level names, then other paths, within about 1,000 tokens (the budget
Aider's repository map uses).

No model ranks it. A file scores for the words of the goal and the checks that its path or its text
holds, for being an entry point, for a recent commit, and a little for its size. What git ignores is
left out, and so are lock files, build output, binaries, Contexer's own files and files that hold
secrets.

Everything in the map is text from the repository. The caller puts it into a prompt as data
(``crew/untrusted.py``); here a path is cut to one line, so a name cannot start a line of its own.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic

from contexer.checkpoint.shadow import left_out
from contexer.workflow.inspector import ENTRY_POINT_CANDIDATES, IGNORED_FOLDERS

# The whole map: about 1,000 tokens at four characters a token.
MAP_MAX_CHARS = 4_000
_MAX_ROW_CHARS = 160
# When not every file fits: the share of the map that names files. The rest names the folders of the others.
_FILES_SHARE = 0.7
_MAX_FOLDER_CHARS = 80
_BY_FOLDER = ", by folder: "
# Prose says every word of a goal; it is seldom where the change is made.
_PROSE = (".md", ".mdx", ".txt", ".rst", ".adoc")
# The files at the top of the map that are shown with their top-level names, and how many names each.
_SYMBOL_FILES = 12
_MAX_SYMBOLS = 10
_MAX_SYMBOL_CHARS = 60
# Files looked at in all, files opened (for their words, their length and their names), and the time for opening them.
_MAX_LISTED = 5_000
_MAX_OPENED = 300
_MAX_OPENED_BYTES = 200_000
_OPEN_SECONDS = 2.0
_GIT_SECONDS = 5.0
# A file changed in one of this many latest commits is "recently changed".
_RECENT_COMMITS = 10
_MAX_WORDS = 60

# Build and tool output a project may not have told git to ignore, beside the folders the inspector never enters.
_OUTPUT_FOLDERS = frozenset(
    {"out", "target", "coverage", "htmlcov", ".turbo", ".cache", ".nuxt", ".svelte-kit", ".output", ".parcel-cache", ".vercel"}
    | {".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".idea", ".vscode"}
)
_LOCK_FILES = frozenset({"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "bun.lockb", "go.sum"})
_NOT_TEXT = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".ico", ".icns", ".bmp", ".tiff", ".psd", ".pdf",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".mp4", ".mov", ".webm", ".wav", ".ogg",
    ".zip", ".gz", ".tgz", ".tar", ".bz2", ".xz", ".7z", ".rar", ".jar", ".war", ".whl",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".wasm", ".pyc", ".pyo", ".class", ".o", ".a",
    ".min.js", ".min.css", ".map", ".lock", ".snap",
)  # fmt: skip
# Files that hold credentials by name. The read tools refuse to open them (``crew/readtools.py``); the map does not name them.
_SECRET_PREFIXES = (".env", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
_SECRET_NAMES = frozenset({".envrc", ".npmrc", ".netrc", ".pypirc", ".git-credentials", "credentials.toml"})
# Names an entry point has in any folder near the top, beside the paths the inspector knows.
_ENTRY_STEMS = frozenset({"index", "main", "app", "server"})
# Words of a goal or a check that say nothing about where the work is.
_STOP_WORDS = frozenset(
    "the and for with that this from into when then than have has had not are was were will can should must its "
    "you your our they them their there here what which who how why all any each every both one two more most "
    "also only just after before over under about between while does did done use uses used using see sees".split()
)
_WORD = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# A definition that starts in the first column, by file suffix. A regular expression and not a parser:
# the map is a lead for where to read, and a missed name costs nothing.
_SCRIPT = r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s*\*?|class|const|let|var|interface|type|enum)\s+([A-Za-z_]\w*)"
_DEFINITIONS = {
    ".py": r"^(?:async\s+def|def|class)\s+([A-Za-z_]\w*)",
    ".go": r"^(?:func\s+(?:\([^)]*\)\s*)?|type\s+)([A-Za-z_]\w*)",
    ".rb": r"^(?:def|class|module)\s+([A-Za-z_]\w*)",
    ".rs": r"^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|trait|mod)\s+([A-Za-z_]\w*)",
    ".php": r"^(?:abstract\s+|final\s+)*(?:function|class|interface|trait)\s+([A-Za-z_]\w*)",
    ".java": r"^(?:public\s+|final\s+|abstract\s+)*(?:class|interface|enum|record)\s+([A-Za-z_]\w*)",
    ".kt": r"^(?:public\s+|internal\s+|private\s+|data\s+|open\s+)*(?:class|interface|object|fun)\s+([A-Za-z_]\w*)",
    ".cs": r"^(?:public\s+|internal\s+|static\s+|sealed\s+|abstract\s+)*(?:class|interface|enum|struct|record)\s+([A-Za-z_]\w*)",
    **dict.fromkeys((".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"), _SCRIPT),
}
_DEFINITION = {suffix: re.compile(pattern, re.MULTILINE) for suffix, pattern in _DEFINITIONS.items()}


@dataclass
class _File:
    path: str
    size: int
    score: float = 0.0
    lines: int | None = None  # None: not opened
    names: list[str] = field(default_factory=list)


def repository_map(project_dir: str | Path, about: str = "", max_chars: int = MAP_MAX_CHARS) -> str:
    """The map of the project at ``project_dir`` for a task described by ``about`` (the goal and the checks).

    One header line, then a file a line, the most relevant first: ``path (N lines): name, name`` for
    the first few, ``path (N lines)`` or the bare path after them. When not every file fits, a last
    line says how many are not shown and which folders hold most of them. At most ``max_chars``
    characters. '' for a folder with nothing to show.
    """
    root = Path(project_dir).resolve()
    if not root.is_dir():
        return ""
    listed = [path for path in dict.fromkeys(_listed(root)) if _shown(path)]
    capped = len(listed) > _MAX_LISTED
    files = [_File(path, size) for path in listed[:_MAX_LISTED] if (size := _size(root, path)) is not None]
    if not files:
        return ""
    words = _words(about)
    recent = _recently_changed(root)
    for file in files:
        file.score = _path_score(file.path, words, recent)
    _open(root, sorted(files, key=_order), words)
    files = sorted((file for file in files if file.lines != 0 or file.size == 0), key=_order)  # lines 0 with a size: a binary

    total = len(files)
    header = f"Repository map: {'more than ' if capped else ''}{total} file(s), ranked by a program, the likeliest for this task first."
    rows = [_row(file, with_names=position < _SYMBOL_FILES) for position, file in enumerate(files)]
    if len(header) + sum(len(row) + 1 for row in rows) <= max_chars:
        return "\n".join([header, *rows])
    # Too many to name: files for most of the room, and for the rest of them the folders they are in.
    kept: list[str] = []
    used = len(header)
    for row in rows:
        if used + len(row) + 1 > max_chars * _FILES_SHARE:
            break
        kept.append(row)
        used += len(row) + 1
    rest = files[len(kept) :]
    closing = f"... {len(rest)}{'+' if capped else ''} more files not shown"
    folders: dict[str, int] = {}
    for file in rest:
        folder = _one_line(file.path.rpartition("/")[0])[:_MAX_FOLDER_CHARS] or "."
        folders[folder] = folders.get(folder, 0) + 1
    named = ""
    for folder, count in sorted(folders.items(), key=lambda item: (-item[1], item[0])):
        more = f"{', ' if named else ''}{folder}/ ({count})"
        if used + 1 + len(closing) + len(_BY_FOLDER) + len(named) + len(more) > max_chars:
            break
        named += more
    return "\n".join([header, *kept, closing + (_BY_FOLDER + named if named else "")])


def _order(file: _File) -> tuple[float, str]:
    return (-file.score, file.path)


def _one_line(path: str) -> str:
    """A path as one line of text: a line break or a control character in a name is not passed on."""
    return _CONTROL.sub("", " ".join(path.split()))


def _row(file: _File, *, with_names: bool) -> str:
    path = _one_line(file.path)
    row = path if file.lines is None else f"{path} ({file.lines} line{'' if file.lines == 1 else 's'})"
    if len(row) > _MAX_ROW_CHARS:
        return row[: _MAX_ROW_CHARS - 3] + "..."
    if with_names and file.names:
        shown: list[str] = []
        for name in file.names[:_MAX_SYMBOLS]:
            if len(row) + 2 + len(", ".join([*shown, name])) > _MAX_ROW_CHARS:
                break
            shown.append(name)
        if shown:
            row += ": " + ", ".join(shown)
    return row


# -- which files ---------------------------------------------------------------------


def _listed(root: Path) -> list[str]:
    """The project's files as paths from its root: what git tracks or would add, else what is on the disk."""
    out = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    names = [name for name in (out or "").split("\0") if name]
    if names:
        return names
    # Not a repository, or one that ignores this whole folder: the folder itself, without what is never the project.
    found: list[str] = []
    for here, folders, names in os.walk(root):
        folders[:] = sorted(name for name in folders if name not in IGNORED_FOLDERS)
        found.extend((Path(here) / name).relative_to(root).as_posix() for name in sorted(names))
        if len(found) > _MAX_LISTED:
            break
    return found


def _shown(path: str) -> bool:
    """False for what a map never names: output, dependencies, lock files, binaries, secrets, Contexer's files."""
    *folders, name = path.split("/")
    low = name.lower()
    if any(folder in IGNORED_FOLDERS or folder in _OUTPUT_FOLDERS or folder.endswith(".egg-info") for folder in folders):
        return False
    if left_out(path) or low in _SECRET_NAMES or low.startswith(_SECRET_PREFIXES) or low.endswith(_SECRET_SUFFIXES):
        return False
    return not (low in _LOCK_FILES or low.endswith(_NOT_TEXT))


def _size(root: Path, path: str) -> int | None:
    """The file's size, or None when it is not a file that is there (git lists a file that was deleted and not committed)."""
    try:
        target = root / path
        return target.stat().st_size if target.is_file() else None
    except (OSError, ValueError):
        return None


def _git(root: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", *args], cwd=str(root), stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=_GIT_SECONDS
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def _recently_changed(root: Path) -> set[str]:
    out = _git(root, "log", "-n", str(_RECENT_COMMITS), "--name-only", "--relative", "--format=")
    return {line.strip() for line in (out or "").splitlines() if line.strip()}


# -- ranking -------------------------------------------------------------------------


def _words(about: str) -> set[str]:
    """The words of the goal and the checks worth looking for: a name in full (`remaining-count`) and its parts."""
    found: dict[str, None] = {}
    for compound in _WORD.findall(about.lower()):
        for word in (compound, *re.split(r"[-_]", compound)):
            if len(word) >= 3 and word not in _STOP_WORDS and not word.isdigit():
                found[word] = None
    return set(list(found)[:_MAX_WORDS])


def _path_score(path: str, words: set[str], recent: set[str]) -> float:
    parts = path.split("/")
    stem = parts[-1].split(".")[0].lower()
    named = {token for token in re.split(r"[^a-z0-9]+", _CAMEL.sub(" ", path).lower()) if token}
    score = 6.0 * len(named & words)
    if path in ENTRY_POINT_CANDIDATES:
        score += 4.0
    elif stem in _ENTRY_STEMS and len(parts) <= 2:
        score += 2.0
    if path in recent:
        score += 2.0
    return score - 0.25 * (len(parts) - 1)


def _open(root: Path, files: list[_File], words: set[str]) -> None:
    """Open the likeliest files and add to their score what their text says: the words they hold, and their size.

    A word counts for less the more of the opened files hold it, and for nothing when half of them do:
    `button` is in every component, `remaining-count` in one.
    """
    deadline = monotonic() + _OPEN_SECONDS
    held: dict[str, set[str]] = {}
    opened: list[_File] = []
    for file in files[:_MAX_OPENED]:
        if monotonic() > deadline:
            break
        if file.size > _MAX_OPENED_BYTES:
            continue
        try:
            data = (root / file.path).read_bytes()
        except (OSError, ValueError):
            continue
        if b"\0" in data[:4096]:
            file.lines = 0  # a binary: left out of the map
            continue
        text = data.decode("utf-8", errors="replace")
        file.lines = len(text.splitlines())
        pattern = _DEFINITION.get(Path(file.path).suffix.lower())
        if pattern is not None:
            file.names = [name[:_MAX_SYMBOL_CHARS] for name in dict.fromkeys(pattern.findall(text))]
        low = text.lower()
        held[file.path] = {word for word in words if word in low}
        opened.append(file)
    holders = {word: sum(1 for found in held.values() if word in found) for word in words}
    for file in opened:
        prose = file.path.lower().endswith(_PROSE)
        for word in held[file.path]:
            share = holders[word] / len(opened)
            if len(opened) < 4:
                file.score += 1.0  # too few files to say which words are common
            elif share <= 0.5:
                file.score += (1.0 if prose else 3.0) * (1 - share)
        # A longer file holds more of the project than a stub, up to a point.
        if not prose:
            file.score += min(1.0, math.log10(file.size + 1) / 5)
