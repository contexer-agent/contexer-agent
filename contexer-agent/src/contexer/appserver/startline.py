"""The ``[app] start`` line to show somebody whose app Contexer cannot start by itself.

It is an example and never run: a command read out of a project's files is a guess, and the person puts it into
contexer.toml. So it is one that works as it stands where the project says enough, and says that it is an example where not.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

# The files that hold a small server, by the names people give them. The first that serves something wins.
_PYTHON_FILES = ("server.py", "serve.py", "app.py", "main.py", "run.py")
_NODE_FILES = ("server.js", "server.mjs", "server.cjs", "app.js", "app.mjs", "main.js", "index.js", "index.mjs")
_MOST_READ = 200_000
_BUILDS = re.compile(r'"(?:build[\w:-]*|vite|webpack|parcel|rollup|esbuild|typescript|next|nuxt|astro|react-scripts|@angular/core)"')

_FASTAPI = re.compile(r"^(\w+)\s*(?::[^=\n]+)?=\s*(?:\w+\.)?(?:FastAPI|Starlette)\(", re.MULTILINE)
_FLASK = re.compile(r"^(\w+)\s*(?::[^=\n]+)?=\s*(?:\w+\.)?Flask\(", re.MULTILINE)
_SERVES = re.compile(r"HTTPServer\(|TCPServer\(|make_server\(|\bserve\(|run_app\(|\.run\(|createServer\(|\.listen\(|Bun\.serve\(")
_READS_PORT = re.compile(r"(?:environ|getenv|process\.env)\b[^\n]{0,12}\bPORT\b")
_READS_ARGV = re.compile(r"\bsys\.argv\b|\bprocess\.argv\b|\bargparse\b")
# The port as code writes it: `("127.0.0.1", 8000)`, `.listen(3000`, `port=5000`, `const PORT = 4000`.
_FIXED = re.compile(r"""(?:\(\s*["'][^"'\n]*["']\s*,\s*|\.listen\(\s*|\bport\s*[=:]\s*)(\d{4,5})\b""", re.IGNORECASE)


@dataclass(frozen=True)
class Example:
    """The lines for ``[app]``. ``known``: they were read out of the project's files, not made up for it."""

    lines: list[str]
    known: bool = True


def example_start(project: Path) -> Example:
    """How this project's app may be started, as the lines that say it in contexer.toml."""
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
    for name in _NODE_FILES:
        text = _text(project / name)
        if _SERVES.search(text):
            return _with_port(f"node {name}", text)
    if _only_a_page(project):
        return Example([_line(f"{_python()} -m http.server {{port}} --bind 127.0.0.1")], known=False)
    return Example([_line(f"{_python()} server.py {{port}}")], known=False)


def _only_a_page(project: Path) -> bool:
    """A page, and nothing seen here that builds it. Not enough to serve it unasked (`workflow/static_site.py`), but the likely answer."""
    if not (project / "index.html").is_file() or any((project / name).exists() for name in ("pyproject.toml", "requirements.txt")):
        return False
    return _BUILDS.search(_text(project / "package.json")) is None


def _with_port(command: str, text: str) -> Example:
    """``command``, and how the program in ``text`` gets its port: an option, ``PORT``, an argument, or a number of its own."""
    if "--port" in text:
        return _start(f"{command} --port {{port}}")
    if _READS_PORT.search(text):
        return _start(command)  # Contexer sets PORT for every app
    if _READS_ARGV.search(text):
        return _start(f"{command} {{port}}")
    if fixed := _FIXED.search(text):
        return Example([_line(command), f"port = {fixed[1]}"])
    return Example([_line(f"{command} {{port}}")], known=False)


def _start(command: str) -> Example:
    return Example([_line(command)])


def _line(command: str) -> str:
    return f'start = "{command}"'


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
