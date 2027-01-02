"""Decide how to start a project's dev server.

Order of precedence: ``[app].start`` in ``contexer.toml``, then the
``dev``/``start`` script in ``package.json`` with port flags for the framework
it runs. Ports are pinned explicitly (and Vite told ``--strictPort``) because a
dev server that silently moves to another port makes every check fail for the
wrong reason.
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import sys
from dataclasses import dataclass, field
from pathlib import Path

from contexer.appserver.startline import example_start
from contexer.config.project import AppSettings, given_to_the_app, say_the_start
from contexer.workflow.static_site import SCRIPTS_THAT_START, MoreThanFiles, more_than_files
from contexer.workflow.workspaces import PNPM_WORKSPACE, folders_above, lists_folder

HOST = "127.0.0.1"
_PORT_IN_SCRIPT = re.compile(r"(?:--port[ =]|-p[ =]|PORT=)(\d{2,5})")


class StartPlanError(Exception):
    """No way to start the project could be determined. ``why`` in a line, and ``advice``: what to write into contexer.toml.

    The advice is no part of the message: that goes into results and to a coding agent, to which contexer.toml is closed.
    """

    def __init__(self, why: str, advice: str = "") -> None:
        super().__init__(why)
        self.why = why
        self.advice = advice


@dataclass
class StartPlan:
    argv: list[str]
    display: str
    port: int
    cwd: Path
    framework: str = "unknown"
    env: dict[str, str] = field(default_factory=dict)
    install_argv: list[str] | None = None
    ready_path: str = "/"
    ready_timeout: float = 120.0
    # The name the browser uses for the app ([app] host). The app still listens on HOST.
    host: str = HOST
    # Said when the app does not answer: [app] start names no port and none is set (start_port_hint).
    port_hint: str = ""
    # Contexer chose the port, and nobody asked for it: another one is as good when it is taken before the start (#504).
    picked: bool = False
    # The top of the workspace the app belongs to, whose lockfile pins its packages and where they may all be. None: it is
    # a project of its own.
    top: Path | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"


def start_port_hint(settings: AppSettings) -> str:
    """What to say about ``[app] start`` when it names no port: '' when it has ``{port}`` or ``[app] port`` is set.

    Contexer then picks a free port, passes it as ``PORT`` and waits for the app there. A command that
    listens on a port of its own (``node server.js 3987``) is never found: each turn waited the whole
    ``ready_timeout`` while the server's log said "listening" (REL-26).
    """
    if not settings.start or "{port}" in settings.start or settings.port is not None:
        return ""
    return (
        "[app] start has no {port} and there is no [app] port, so Contexer waits on a free port it passes as PORT; "
        "put {port} in the command, or set [app] port to the port the app listens on"
    )


def start_advice(project: Path, more: MoreThanFiles | None = None) -> str:
    """What to write into this project's contexer.toml so that Contexer can start its app. ``more``: see ``example_start``."""
    example = example_start(project, more)
    return say_the_start(project, example.lines, known=example.known)


def plan_start(
    project_dir: str | Path, settings: AppSettings | None = None, was_on: int | None = None, more: MoreThanFiles | None = None
) -> StartPlan:
    """How the project's app is started, as its files are now. ``was_on``: its port until now, kept when the project names none.
    ``more``: why its files are not served as they are, for a caller that has looked; else it is looked up when it is said."""
    project = Path(project_dir).resolve()
    settings = settings or AppSettings()
    pkg = _read_package_json(project)
    manager, named_in = _manager(project, pkg)
    # Runs when node_modules is missing, or after an agent changes dependencies.
    install = _install_argv(manager, project, named_in) if pkg is not None and settings.install else None
    top = named_in if named_in != project else None

    if settings.start:
        port = settings.port or was_on or free_port()
        command = settings.start.replace("{port}", str(port))
        return StartPlan(
            argv=shell_argv(command),
            display=command,
            port=port,
            cwd=project,
            framework="configured",
            env={**given_to_the_app(settings), "PORT": str(port), **settings.env},
            install_argv=install,
            ready_path=settings.ready_path,
            ready_timeout=settings.ready_timeout,
            host=settings.host,
            port_hint=start_port_hint(settings),
            picked=not settings.port,
            top=top,
        )

    named = (pkg or {}).get("scripts")
    scripts: dict[str, str] = {k: str(v) for k, v in named.items()} if isinstance(named, dict) else {}
    script = next((s for s in SCRIPTS_THAT_START if s in scripts), None)
    if pkg is None or script is None:
        if pkg is None:
            why = f"Don't know how to start '{project.name}': no package.json and no [app].start in contexer.toml."
        else:
            why = f"package.json has no {'/'.join(SCRIPTS_THAT_START)} script, and contexer.toml has no [app].start."
        if (project / "index.html").is_file():
            more = more or more_than_files(project)
            why += f" Its index.html is not served as it is: {more.why}." if more is not None else ""
        raise StartPlanError(why, start_advice(project, more))

    body = scripts[script]
    framework = detect_framework(body, pkg)
    pinned = _PORT_IN_SCRIPT.search(body)
    port = int(pinned.group(1)) if pinned else (settings.port or was_on or free_port())
    extra = [] if pinned else _port_args(framework, port)
    argv = _run_script_argv(manager, script, extra)
    env = {**given_to_the_app(settings), "PORT": str(port), "BROWSER": "none", "HOST": HOST, **settings.env}
    return StartPlan(
        argv=argv,
        display=" ".join([manager, "run", script, *(["--"] if extra and manager == "npm" else []), *extra]),
        port=port,
        cwd=project,
        framework=framework,
        env=env,
        install_argv=install,
        ready_path=settings.ready_path,
        ready_timeout=settings.ready_timeout,
        host=settings.host,
        picked=pinned is None and not settings.port,
        top=top,
    )


_FRAMEWORK_COMMANDS = (
    (re.compile(r"\bnext\b"), "next"),
    (re.compile(r"\bastro\b"), "astro"),
    (re.compile(r"\bnuxi?\b|\bnuxt\b"), "nuxt"),
    (re.compile(r"\bvite\b"), "vite"),
    (re.compile(r"\breact-scripts\b"), "cra"),
)


def detect_framework(script_body: str, pkg: dict) -> str:
    """The dev server the script actually runs, from the command first, then dependencies."""
    command = script_body.lower()
    for pattern, name in _FRAMEWORK_COMMANDS:
        if pattern.search(command):
            return name
    deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
    if "next" in deps:
        return "next"
    if "vite" in deps or any(d.startswith("@vitejs/") for d in deps):
        return "vite"
    return "unknown"


def _port_args(framework: str, port: int) -> list[str]:
    if framework == "vite":
        return ["--port", str(port), "--strictPort", "--host", HOST]
    if framework == "next":
        return ["-p", str(port), "-H", HOST]
    if framework in ("astro", "nuxt"):
        return ["--port", str(port), "--host", HOST]
    return []  # PORT / HOST environment variables only


_LOCKFILES = (
    ("pnpm-lock.yaml", "pnpm"),
    ("yarn.lock", "yarn"),
    ("bun.lockb", "bun"),
    ("bun.lock", "bun"),
    ("package-lock.json", "npm"),
    ("npm-shrinkwrap.json", "npm"),
)


LOCKFILES = tuple(name for name, _ in _LOCKFILES)
# What an install in a folder of a workspace can change at its top, apart from what it installs.
WRITTEN_AT_THE_TOP = (*LOCKFILES, "package.json", PNPM_WORKSPACE)


def package_manager(project: Path, pkg: dict | None) -> str:
    """The package manager of ``project``: what its ``packageManager`` or lockfile names, or its workspace's; else npm."""
    return _manager(project, pkg)[0]


def _manager(project: Path, pkg: dict | None) -> tuple[str, Path]:
    """The package manager, and the folder that names it: the project, or the top of the workspace that lists it.

    A workspace has one lockfile and one ``packageManager``, at its top. npm in a folder of a pnpm or yarn
    workspace fails on what only they read (``workspace:*``), or installs versions nobody pinned. A lockfile above a
    folder that no workspace lists says nothing of it: the repository's tooling can have one of its own.
    """
    if own := _named_by(project, pkg):
        return own, project
    for folder in folders_above(project):
        above = _package_json_above(folder)
        named = _named_by(folder, above)
        if named and lists_folder(folder, above, named, project):
            return named, folder
        if named == "pnpm" and (folder / PNPM_WORKSPACE).exists():
            break  # pnpm looks no further up than this file
    return "npm", project


def _named_by(folder: Path, pkg: dict | None) -> str | None:
    declared = str((pkg or {}).get("packageManager") or "")
    named = next((name for name in ("pnpm", "yarn", "bun", "npm") if declared.startswith(name)), None)
    return named or next((name for file, name in _LOCKFILES if (folder / file).exists()), None)


def _package_json_above(folder: Path) -> dict | None:
    try:
        return _read_package_json(folder)
    except StartPlanError:  # not this app's file: the lockfiles still say
        return None


def _run_script_argv(manager: str, script: str, extra: list[str]) -> list[str]:
    exe = _resolve(manager)
    if manager == "npm":
        return [exe, "run", script, *(["--", *extra] if extra else [])]
    return [exe, "run", script, *extra]


def _install_argv(manager: str, project: Path, named_in: Path) -> list[str]:
    """Install what the lockfile pins, as CI does.

    It runs in ``project``. In a folder its workspace lists, the package manager finds the top itself and installs
    all of it, so what is above the project can change too. ``named_in``: that top, or the project (``_manager``).
    yarn and bun are held to a lockfile at the top alone: one in the project is in the snapshots of a run, and they would
    refuse a turn that gives `package.json` a new package (#336). `npm ci` and pnpm do refuse that in a project of its own,
    and so, probably, do Yarn 2 and later: an install runs with ``CI=1``, for which they keep the lockfile.
    """
    exe = _resolve(manager)
    if manager == "npm" and (project / "package-lock.json").exists():
        return [exe, "ci"]
    held = manager == "pnpm" or (manager != "npm" and named_in != project)
    if held and any((named_in / name).exists() for name, whose in _LOCKFILES if whose == manager):
        return [exe, "install", "--immutable" if manager == "yarn" and _is_yarn_2(named_in) else "--frozen-lockfile"]
    return [exe, "install"]


def free_of_the_lockfile(install_argv: list[str]) -> list[str] | None:
    """The same install, free to write the lockfile; None when it is already. It runs with ``CI=1``, for which pnpm and Yarn 2
    and later keep the lockfile unless they are told otherwise."""
    *command, last = install_argv
    if last == "--immutable":
        return [*command, "--no-immutable"]
    if last == "--frozen-lockfile":
        return [*command, "--no-frozen-lockfile"] if Path(command[0]).stem == "pnpm" else command
    return None


def _is_yarn_2(top: Path) -> bool:
    """Whether the project at ``top`` is for Yarn 2 or later. Yarn 1 passes over ``--immutable``, and would write the lockfile."""
    declared = re.match(r"yarn@(\d+)", str((_package_json_above(top) or {}).get("packageManager") or ""))
    if declared:
        return int(declared[1]) > 1
    if (top / ".yarnrc.yml").exists():  # Yarn 1 reads `.yarnrc`
        return True
    try:
        return "__metadata:" in (top / "yarn.lock").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def node_install(project: Path) -> tuple[str, str, Path] | None:
    """The package manager of ``project``, the command that installs what its lockfile pins, and the folder that
    names the manager (a workspace's top, or the project). None with no package.json."""
    if not (project / "package.json").is_file():
        return None
    try:
        pkg = _read_package_json(project)
    except StartPlanError:  # said where the start is planned; the lockfile still names the manager
        pkg = None
    manager, named_in = _manager(project, pkg)
    return manager, " ".join([manager, *_install_argv(manager, project, named_in)[1:]]), named_in


def _resolve(executable: str) -> str:
    """Full path to an executable (``npm`` is ``npm.cmd`` on Windows)."""
    return shutil.which(executable) or executable


def shell_argv(command: str) -> list[str]:
    """Run ``command`` through the platform shell (see procutil.popen_args for Windows quoting)."""
    if sys.platform == "win32":
        return ["cmd.exe", "/d", "/s", "/c", command]
    return ["/bin/sh", "-c", command]


def _read_package_json(project: Path) -> dict | None:
    path = project / "package.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:  # not JSON, not UTF-8, or nested without end
        raise StartPlanError(f"Unreadable package.json: {exc}") from exc
    return data if isinstance(data, dict) else None


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])
