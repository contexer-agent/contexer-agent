"""The files of a change that CI, an install or a build runs, so a person sees them before CI does.

A branch Contexer pushes to the repository itself is not a pull request from a fork. Pushed with a token
that starts workflows (a person's own, a personal or app token), it starts the repository's ``push`` and
``pull_request`` workflows, and they have its secrets. They run more than the files under ``.github/``,
which ``handoff.patch_problems`` refuses: package scripts (``pretest``, ``postinstall``, ``prepare``),
dependencies that run code when installed, Makefiles, test configuration, and local actions such as a
root ``action.yml`` used as ``uses: ./``. A change to those is often the work itself, so it is not refused:
it is named in the pull request and on the issue (``handoff.pull_request_body``, ``Handoff.note``).

What is found here is a list for a person to read, not a guarantee: a workflow can run any file.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

# A file as it was before the change (``after`` False) or as the change has it (True); None when absent.
Read = Callable[[str, bool], "bytes | None"]


@dataclass(frozen=True)
class CiFile:
    """A changed file that CI, an install or a build runs. Names are as the change wrote them."""

    path: str  # from the repository's root
    kind: str
    deleted: bool = False
    scripts: tuple[str, ...] = ()  # the package scripts a package.json added or changed
    dependencies: tuple[str, ...] = ()  # the dependencies it added or changed


_MANIFEST, _LOCKFILE, _INSTALL = "dependency manifest", "lockfile", "install settings"
_BUILD, _CODE_CONFIG, _ACTION, _HOOKS, _OTHER_CI = (
    "build or task file", "configuration that runs as code", "local action", "git hooks", "CI configuration",
)  # fmt: skip

# Compared by name, in lower case, wherever the file is in the repository.
_BY_NAME = {
    **dict.fromkeys(
        ("package.json", "pyproject.toml", "setup.py", "setup.cfg", "pipfile", "gemfile", "cargo.toml", "go.mod",
         "composer.json", "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts",
         "deno.json", "deno.jsonc"),
        _MANIFEST,
    ),
    **dict.fromkeys(
        ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb",
         "poetry.lock", "pipfile.lock", "uv.lock", "pdm.lock", "gemfile.lock", "cargo.lock", "go.sum",
         "composer.lock", "deno.lock"),
        _LOCKFILE,
    ),
    **dict.fromkeys((".npmrc", ".yarnrc", ".yarnrc.yml", ".pnpmfile.cjs", "pnpm-workspace.yaml", "pip.conf"), _INSTALL),
    **dict.fromkeys(
        ("makefile", "gnumakefile", "dockerfile", "containerfile", "justfile", "taskfile.yml", "taskfile.yaml",
         "rakefile", "build.rs", "cmakelists.txt", "meson.build", "noxfile.py", "tox.ini", "conftest.py",
         "pytest.ini", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml",
         ".pre-commit-config.yaml", "lefthook.yml", ".lefthook.yml", ".babelrc", ".eslintrc", ".eslintrc.json"),
        _BUILD,
    ),
    **dict.fromkeys(("action.yml", "action.yaml"), _ACTION),
    **dict.fromkeys(
        (".gitlab-ci.yml", ".travis.yml", "azure-pipelines.yml", "bitbucket-pipelines.yml", "jenkinsfile",
         ".drone.yml"),
        _OTHER_CI,
    ),
}  # fmt: skip
# Any file inside one of these folders.
_BY_FOLDER = {".husky": _HOOKS, ".githooks": _HOOKS, ".yarn": _INSTALL, ".circleci": _OTHER_CI, ".buildkite": _OTHER_CI}
_BY_PATTERN = (
    (re.compile(r"requirements[\w.-]*\.(txt|in)"), _MANIFEST),
    (re.compile(r".+\.mk|dockerfile\..+|.+\.dockerfile"), _BUILD),
    # jest.config.js, vite.config.ts, .eslintrc.cjs: JavaScript that a test or a build loads and runs.
    (re.compile(r".+\.config\.[cm]?[jt]s|\..+rc\.[cm]?js"), _CODE_CONFIG),
)
_DEPENDENCY_FIELDS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
    "overrides",
    "resolutions",
)


def kind_of(path: str) -> str | None:
    """What a file is to CI, or None when it is none of the files listed here."""
    parts = path.casefold().split("/")
    name = parts[-1]
    if name in _BY_NAME:
        return _BY_NAME[name]
    folder = next((_BY_FOLDER[part] for part in parts[:-1] if part in _BY_FOLDER), None)
    if folder is not None:
        return folder
    return next((kind for pattern, kind in _BY_PATTERN if pattern.fullmatch(name)), None)


def runs_in_ci(changes: Iterable[tuple[str, bool]], read: Read) -> list[CiFile]:
    """The changed files that CI, an install or a build runs, in the order given.

    ``changes`` are (path from the repository's root, whether the change deletes it). ``read`` is asked only
    for a package.json the change keeps, to name the scripts and dependencies it added or changed.
    """
    found: list[CiFile] = []
    for path, deleted in changes:
        kind = kind_of(path)
        if kind is None:
            continue
        if deleted or path.casefold().rsplit("/", 1)[-1] != "package.json":
            found.append(CiFile(path, kind, deleted=deleted))
            continue
        old, new = _package(read(path, False)), _package(read(path, True))
        scripts = _changed(old.get("scripts"), new.get("scripts"))
        dependencies = sorted(
            {name for field in _DEPENDENCY_FIELDS for name in _changed(old.get(field), new.get(field))}
        )
        found.append(CiFile(path, kind, scripts=tuple(scripts), dependencies=tuple(dependencies)))
    return found


def _package(data: bytes | None) -> dict[str, object]:
    """A package.json as a dict; an empty one when there is none or it is not JSON."""
    if not data:
        return {}
    try:
        loaded = json.loads(data.decode("utf-8-sig", errors="replace"))
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _changed(old: object, new: object) -> list[str]:
    """The names a package.json field (a name-to-value table) added, or gave another value. Sorted."""
    before = old if isinstance(old, dict) else {}
    after = new if isinstance(new, dict) else {}
    return sorted(str(name) for name, value in after.items() if before.get(name) != value)
