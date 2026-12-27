"""Whether a project with a package.json is plain files all the same: a page, and tools that check it (#541).

A wrong yes serves the wrong app, and every check then judges that; a wrong no is a question the person answers in
contexer.toml. So everything here is a list of what is known to be harmless, and one thing that is not on it is a no.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Mapping
from pathlib import Path

# The scripts of package.json that start an app, the first one there wins (`appserver/detect.py: plan_start`).
SCRIPTS_THAT_START = ("dev", "start", "serve", "preview")
# What only looks at files: linters, formatters, git hooks, tests. By program, as a script calls them.
_CHECKERS = frozenset(
    "commitlint cspell cypress echo eslint exit html-validate htmlhint husky jest jshint lint-staged linkinator markdownlint "
    "markdownlint-cli2 mocha pa11y playwright prettier standard stylelint true vitest".split()
)
# And as a dependency: these packages, their plugins, and what a test needs to look at a page.
_PACKAGES = (_CHECKERS - {"echo", "exit", "true"}) | {"chai", "globals", "happy-dom", "jsdom", "markdownlint-cli", "npm-run-all", "puppeteer", "sinon"}
_FAMILIES = ("eslint-", "@eslint/", "stylelint-", "prettier-", "@prettier/", "@commitlint/", "@playwright/", "@testing-library/", "@vitest/")
_DEPENDENCIES = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")

# Files a browser cannot use as they are, or that a server on this computer runs.
_NOT_FOR_A_BROWSER = frozenset(
    ".ts .tsx .jsx .vue .svelte .astro .mdx .coffee .elm .scss .sass .less .styl .ejs .hbs .pug .njk .liquid .erb .j2 .jinja "
    ".py .rb .php .go .rs .java .kt .cs .ex .exs .pl .cgi".split()
)
_NAMES_A_SERVER_OR_A_BUILD = re.compile(
    r"dockerfile.*|(?:docker-)?compose.*\.ya?ml|procfile|makefile|gemfile|go\.mod|cargo\.toml|composer\.json|pom\.xml|build\.gradle.*"
    r"|deno\.jsonc?|netlify\.toml|vercel\.json|wrangler\..*|firebase\.json|fly\.toml|render\.yaml|app\.ya?ml|_config\.yml|hugo\..*"
    r"|\.eleventy\..*|gulpfile\..*|gruntfile\..*|pnpm-workspace\.yaml|lerna\.json|nx\.json|turbo\.json|package\.json|_worker\.js"
    r"|(?!(?:eslint|prettier|stylelint|commitlint|lint-staged|jest|vitest|playwright)\.).+\.config\.[cm]?[jt]s"
)
_SERVER_FOLDERS = frozenset({"api", "backend", "functions", "netlify", "server"})
_SCRIPTS = frozenset({".js", ".mjs", ".cjs"})
_SERVES = re.compile(r"createServer\s*\(|\.listen\s*\(|\bexpress\s*\(|Bun\.serve|Deno\.serve|\bwebServer\b|[\"'](?:node:)?https?[\"']")
_TEMPLATE = re.compile(r"<%|<\?php|\{%|%PUBLIC_URL%")
_MOST_FILES = 2000
_MOST_READ = 500_000


def is_plain_files(project: Path, package: object, ignored: Collection[str]) -> bool:
    """Whether ``project``, with ``package`` as its package.json, can be served as it is. ``ignored``: folders not to enter."""
    if not isinstance(package, Mapping) or package.get("workspaces"):
        return False
    scripts = package.get("scripts") or {}
    if not isinstance(scripts, Mapping) or any(name in scripts for name in SCRIPTS_THAT_START):
        return False
    if not all(_only_checks(str(command), scripts) for command in scripts.values()):
        return False
    for kind in _DEPENDENCIES:
        named = package.get(kind) or {}
        if not isinstance(named, Mapping) or not all(name in _PACKAGES or str(name).startswith(_FAMILIES) for name in named):
            return False
    page = _text(project / "index.html")
    return page is not None and _TEMPLATE.search(page) is None and _only_files_for_a_browser(project, ignored)


def _only_checks(command: str, scripts: Mapping[str, object]) -> bool:
    """Whether every program in a script of package.json is one that only looks at files."""
    if re.search(r"[`$]", command):
        return False
    for part in re.split(r"[;&|\n]+", command):
        words = part.split()
        if words[:1] == ["npx"]:
            words = words[1:]
        if words[:2] in (["npm", "run"], ["npm", "test"]):
            name = words[2] if words[1] == "run" and len(words) > 2 else words[1]
            if name not in scripts:  # one that is there is read itself
                return False
        elif words[:2] != ["node", "--test"] and words and words[0] not in _CHECKERS:
            return False
    return True


def _only_files_for_a_browser(project: Path, ignored: Collection[str]) -> bool:
    seen = 0
    for here, folders, files in os.walk(project):
        top = Path(here) == project
        folders[:] = [name for name in folders if name not in ignored]
        if _SERVER_FOLDERS.intersection(name.lower() for name in folders):
            return False
        for name in files:
            seen += 1
            low = name.lower()
            suffix = Path(low).suffix
            if seen > _MOST_FILES or suffix in _NOT_FOR_A_BROWSER:
                return False
            if _NAMES_A_SERVER_OR_A_BUILD.fullmatch(low) and not (top and low == "package.json"):
                return False
            if suffix in _SCRIPTS and ((text := _text(Path(here) / name)) is None or _SERVES.search(text)):
                return False
    return True


def _text(file: Path) -> str | None:
    """The file's text; None for one that cannot be read, or is too long to be read here."""
    try:
        return file.read_text(encoding="utf-8", errors="replace") if file.stat().st_size <= _MOST_READ else None
    except OSError:
        return None
