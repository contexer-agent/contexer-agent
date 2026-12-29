"""The ``[app] start`` line to show somebody whose app Contexer cannot start by itself.

It is an example and never run: a command read out of a project's files is a guess, and the person puts it into
contexer.toml. So it is one that works as it stands where the project says enough, and says that it is an example where not.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from contexer.workflow.static_site import MoreThanFiles, more_than_files

# The files that hold a small server, by the names people give them. The first that serves something wins.
_PYTHON_FILES = ("server.py", "serve.py", "app.py", "main.py", "run.py")
# An example in the language of a project where no file says enough. Contexer sets PORT for every app.
_IN_ITS_LANGUAGE = (
    ("go run .", ("go.mod", "*.go")),
    ("php -S 127.0.0.1:{port}", ("composer.json", "*.php")),
    ("ruby app.rb", ("Gemfile", "*.rb", "*.ru")),
    ("node server.js", ("package.json",)),
)
# An example of a command that puts the app's data back, by the program that starts the app. Any other is Python.
_RESETS = {"go": "go run ./reset_data", "php": "php reset_data.php", "ruby": "ruby reset_data.rb", "node": "node reset_data.js"}
_NODE_FILES = ("server.js", "server.mjs", "server.cjs", "app.js", "app.mjs", "main.js", "index.js", "index.mjs", "serve.js", "serve.mjs")
_MOST_READ = 200_000

_FASTAPI = re.compile(r"^(\w+)\s*(?::[^=\n]+)?=\s*(?:\w+\.)?(?:FastAPI|Starlette)\(", re.MULTILINE)
_FLASK = re.compile(r"^(\w+)\s*(?::[^=\n]+)?=\s*(?:\w+\.)?Flask\(", re.MULTILINE)
_SERVES = re.compile(r"HTTPServer\(|TCPServer\(|make_server\(|\bserve\(|run_app\(|\.run\(|createServer\(|\.listen\(|Bun\.serve\(|WebSocketServer\(")
_READS_PORT = re.compile(r"(?:environ|getenv|process\.env)\b[^\n]{0,12}\bPORT\b|\{[^{}\n]*\bPORT\b[^{}\n]*\}\s*=\s*process\.env\b")
_READS_ARGV = re.compile(r"\bsys\.argv\b|\bprocess\.argv\b|\bargparse\b")
# The port a program has of its own. In what the call that serves is given: `("127.0.0.1", 8000)`, `3000`, `port=5000`; the
# other calls in there are taken out first. Or a constant that is named so: `const PORT = 4000`. Any other number may be a
# database's: `connect(port=5432)`.
_SERVING = re.compile(r"(?:HTTPServer|TCPServer|make_server|\bserve|run_app|\.run|\.listen|Bun\.serve|WebSocketServer)\(")
_CALL_INSIDE = re.compile(r"[\w.$]+\([^()]*\)")
_PORT_GIVEN = re.compile(r"""\A\s*(?:\(?\s*["'][^"'\n]*["']\s*,\s*)?(\d{4,5})\b|\bport\s*[=:]\s*(\d{4,5})\b""", re.IGNORECASE)
_PORT_CONSTANT = re.compile(
    r"^[ \t]*(?:(?:export[ \t]+)?(const|let|var)[ \t]+)?port[ \t]*(?::[ \t]*\w+[ \t]*)?=[ \t]*(\d{4,5})[ \t]*;?[ \t]*(?:(?:#|//).*)?$", re.IGNORECASE | re.MULTILINE
)


@dataclass(frozen=True)
class Example:
    """The lines for ``[app]``. ``known``: they were read out of the project's files, not made up for it."""

    lines: list[str]
    known: bool = True


def example_start(project: Path, more: MoreThanFiles | None = None) -> Example:
    """How this project's app may be started, as the lines that say it in contexer.toml. ``more``: why its files are not
    served as they are, where that is known; else it is looked up."""
    if (project / "manage.py").is_file():
        return _start(f"{_python()} manage.py runserver {{port}}")
    for name in _PYTHON_FILES:
        text = _text(project / name)
        module = name.removesuffix(".py")
        if app := _FASTAPI.search(text):
            return _start(f"{_python()} -m uvicorn {module}:{app[1]} --port {{port}}")
        if app := _FLASK.search(text):
            named = module if app[1] in ("app", "application") else f"{module}:{app[1]}"
            return _start(f"{_python()} -m flask --app {named} run --port {{port}}")
        if _SERVES.search(text):
            return _with_port(f"{_python()} {name}", text)
    for name in (*_NODE_FILES, _main_of_the_package(project)):
        text = _text(project / name) if name else ""
        if _SERVES.search(text):
            return _with_port(f"node {name}", text)
    if _only_a_page(project, more):
        return _start(f"{_python()} -m http.server {{port}} --bind 127.0.0.1", known=False)
    for command, files in _IN_ITS_LANGUAGE:
        if any(any(project.glob(name)) for name in files):
            return _start(command, known=False)
    return _start(f"{_python()} server.py {{port}}", known=False)


def example_reset(project: Path, more: MoreThanFiles | None = None) -> str:
    """An ``[app] reset`` line to stand below :func:`example_start`, in the language of that. The command it names is the
    person's to write (#537)."""
    [program] = re.findall(r'^start = "(\w+)', example_start(project, more).lines[0])
    if program == "node" and (project / "package.json").is_file():
        return 'reset = "npm run db:reset"'
    return f'reset = "{_RESETS.get(program, f"{program} reset_data.py")}"'


def _main_of_the_package(project: Path) -> str:
    """The file `main` of package.json names, when it is one in this project and can stand in a command as it is; else ''."""
    try:
        main = json.loads(_text(project / "package.json") or "{}").get("main")
    except (ValueError, AttributeError, RecursionError):
        return ""
    return main if isinstance(main, str) and re.fullmatch(r"(?!\.\.)[\w./-]+\.[cm]?js", main) and ".." not in main and not main.startswith("/") else ""


def _only_a_page(project: Path, more: MoreThanFiles | None) -> bool:
    """A page, and nothing that serves, fills or builds it: not enough to serve it unasked, but the likely answer.

    The function that decides the first decides this too, or the advice would be to serve what it had just refused.
    """
    if not (project / "index.html").is_file():
        return False
    more = more or more_than_files(project)
    return more is None or more.kind in ("unknown", "broken")


def _with_port(command: str, text: str) -> Example:
    """``command``, and how the program in ``text`` gets its port: an option, ``PORT``, an argument, or a number of its own."""
    if "--port" in text:
        return _start(f"{command} --port {{port}}")
    if _READS_PORT.search(text):
        return _start(command)  # Contexer sets PORT for every app
    if _READS_ARGV.search(text):
        return _start(f"{command} {{port}}")
    ports = _ports_of_its_own(text)
    if len(ports) == 1:
        return Example([*_lines(command), f"port = {ports.pop()}"])
    if ports:  # which one is the app's is not for this code to say
        return Example(_lines(command), known=False)
    return Example(_lines(f"{command} {{port}}"), known=False)


def _ports_of_its_own(text: str) -> set[str]:
    ports = {found[1] or found[2] for call in _SERVING.finditer(text) for found in _PORT_GIVEN.finditer(_given(text, call.end()))}
    for found in _PORT_CONSTANT.finditer(text):
        before = text[: found.start()]
        if found[1] or before.count("(") <= before.count(")"):  # `port=5432` on a line of its own can be a keyword of a call
            ports.add(found[2])
    return ports


def _given(text: str, start: int) -> str:
    """What stands between the parentheses of the call that opens before ``start``, without the calls in there."""
    depth, end = 1, start
    while end < min(len(text), start + 1000) and depth:
        depth += {"(": 1, ")": -1}.get(text[end], 0)
        end += 1
    given, before = text[start : end - 1 if not depth else end], ""
    while given != before:
        given, before = _CALL_INSIDE.sub("", given), given
    return given


def _start(command: str, known: bool = True) -> Example:
    return Example(_lines(command), known)


def _lines(command: str) -> list[str]:
    line = f'start = "{command}"'
    return [line, "# `py` is on Windows only: Linux and macOS, so CI too, need `python3`"] if command.startswith("py ") else [line]


def _python() -> str:
    """The name Python has in a terminal here. Windows has a ``python`` of its own that only names the Microsoft Store."""
    for name in ("python", "python3", "py"):
        found = shutil.which(name)
        if found and "windowsapps" not in found.lower():
            return name
    return "python"


def _text(file: Path) -> str:
    try:
        with file.open(encoding="utf-8", errors="replace") as opened:
            return opened.read(_MOST_READ)
    except OSError:
        return ""
