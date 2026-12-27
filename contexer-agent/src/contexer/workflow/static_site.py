"""Whether a project with a package.json is plain files all the same: a page, and tools that check it (#541).

A wrong yes serves the wrong app, and every check then judges that; a wrong no is a question the person answers with one
line in contexer.toml. So the files, the scripts and the dependencies are lists of what is known to be harmless, and one
that is on no list is a no. A page or a script of the site is read too: one that asks its own address for something that is
no file here needs a server, wherever that is kept.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Literal, NamedTuple

from contexer.checkpoint.shadow import TOOL_LEFTOVERS
from contexer.config.project import file_may_set
from contexer.workflow.workspaces import listed_above

# Closed folders are never entered: node_modules can hold 100,000 files, and .contexer/runs sorts first.
# Nor are the folders a coding agent's tools write into: they are not the project, and they sort first.
IGNORED_FOLDERS = frozenset({".git", ".venv", "venv", "node_modules", ".next", "__pycache__", "build", "dist", ".contexer", *TOOL_LEFTOVERS})
# The scripts of package.json that start an app, the first one there wins (`appserver/detect.py: plan_start`).
SCRIPTS_THAT_START = ("dev", "start", "serve", "preview")

Kind = Literal["server", "build", "template", "unknown"]


class MoreThanFiles(NamedTuple):
    """Why a project is not served as it is. ``unknown``: nothing here says that it needs a server or a build, only that it may."""

    kind: Kind
    why: str


# -- package.json --------------------------------------------------------------------------------------------

# What only looks at files: linters, formatters, git hooks, tests. By program, as a script calls them.
_CHECKERS = frozenset(
    "biome commitlint cross-env cspell cypress echo eslint exit html-validate htmlhint husky jest jshint lint-staged linkinator markdownlint "
    "markdownlint-cli2 mocha pa11y playwright prettier standard stylelint true vitest".split()
)
# And as a dependency: these packages, their plugins, and what a test needs to look at a page.
_PACKAGES = (_CHECKERS - {"biome", "echo", "exit", "true"}) | {"@biomejs/biome", "chai", "globals", "happy-dom", "jsdom", "markdownlint-cli", "npm-run-all", "puppeteer", "sinon"}
_FAMILIES = ("eslint-", "@eslint/", "stylelint-", "prettier-", "@prettier/", "@commitlint/", "@playwright/", "@testing-library/", "@vitest/")
_DEPENDENCIES = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
_SERVERS = frozenset(
    "express fastify koa hono @hono/node-server @hapi/hapi polka restify @nestjs/core h3 srvx nitropack ws socket.io json-server http-server "
    "live-server lite-server browser-sync serve nodemon http https http2 net".split()
)
_BUILDERS = frozenset(
    "vite webpack parcel rollup esbuild typescript next nuxt astro react react-dom react-scripts preact vue svelte solid-js @angular/core "
    "@babel/core tailwindcss sass less postcss gulp grunt @11ty/eleventy".split()
)
_OF_NODE = frozenset("assert buffer child_process cluster crypto dns events fs module os path process readline stream timers url util v8 vm worker_threads zlib".split())

# -- the files -----------------------------------------------------------------------------------------------

_PAGES = frozenset({".html", ".htm"})
_SCRIPTS = frozenset({".js", ".mjs"})
_FOR_A_BROWSER = (
    _PAGES
    | _SCRIPTS
    | frozenset(
        ".css .map .json .jsonld .geojson .topojson .webmanifest .png .jpg .jpeg .gif .svg .webp .avif .apng .ico .bmp .woff .woff2 .ttf .otf .eot "
        ".mp3 .m4a .wav .flac .aac .ogg .oga .mp4 .m4v .webm .ogv .mov .vtt .srt .txt .md .markdown .csv .tsv .pdf".split()
    )
)
# Names that are harmless whatever they end in: what a repository, an editor and the checkers above keep in a project.
_HARMLESS = re.compile(
    r"licen[cs]e.*|copying.*|notice|readme.*|changelog.*|contributing.*|authors|contributors|codeowners|cname|contexer\.toml"
    r"|package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?"
    r"|\.git|\.git(?:ignore|attributes|keep|modules)|\.keep|\.mailmap|\.nojekyll|\.editorconfig|\.nvmrc|\.node-version|\.npmrc|\.npmignore|\.ds_store|thumbs\.db"
    r"|\.(?:prettier|eslint|stylelint|htmlhint|jshint|commitlint|lintstaged|mocha|cspell|markdownlint)[\w-]*(?:\.(?:json[c5]?|ya?ml|toml|[cm]?js))?"
    r"|\.htmlvalidate\.(?:json|[cm]?js)|\.markdownlint-cli2\.\w+|\.pre-commit-config\.yaml|\.mcp\.json"
    r"|(?:sitemap[\w-]*|rss|feed|atom|browserconfig)\.xml"
)
# These run in Node, beside the page: a bare import is right in them, and an address is one a test opens.
_OF_A_CHECKER = re.compile(
    r"(?:eslint|prettier|stylelint|commitlint|lint-staged|jest|vitest|playwright|cypress|cspell)\.config\.(?:[cm]?[jt]s|json)|.+\.(?:test|spec|cy)\.[cm]?[jt]s"
)
_FOLDERS_OF_TESTS = frozenset({"__tests__", "cypress", "e2e", "spec", "test", "tests"})
_HARMLESS_FOLDERS = frozenset({".github", ".vscode", ".idea", ".zed", ".husky", ".well-known", ".claude", ".cursor", ".codex", ".opencode", ".agents", ".windsurf"})

# Names that say what they are for although what they end in would be harmless, or that is told of a file on no list.
_NAMED: tuple[tuple[Kind, re.Pattern[str]], ...] = (
    (
        "server",
        re.compile(
            r"dockerfile.*|(?:docker-)?compose.*\.ya?ml|procfile|gemfile|go\.mod|cargo\.toml|composer\.json|pom\.xml|web\.xml|deno\.jsonc?|netlify\.toml"
            r"|vercel\.json|now\.json|wrangler\..*|firebase\.json|fly\.toml|render\.yaml|app\.ya?ml|_worker\.js|_redirects|_headers|\.htaccess|web\.config"
            r"|staticwebapp\.config\.json|serve\.json|nodemon\.json|nginx.*\.conf|caddyfile|.*\.(?:py|rb|php|go|rs|java|kts?|cs|fs|exs?|erl|pl|pm|cgi|lua|cljs?|clj"
            r"|scala|sbt|dart|c|cc|cpp|h|hpp|swift|r|jl|hs|ml|nim|zig|cr|groovy|jsp|aspx?|cshtml|cfm|sql|db|sqlite3?|env)"
        ),
    ),
    (
        "template",
        re.compile(r"_config\.ya?ml|hugo\..*|\.eleventy\..*|eleventy\.config\..*|.*\.(?:ejs|hbs|handlebars|mustache|pug|jade|njk|liquid|erb|j2|jinja2?|tmpl|tpl|gohtml|twig|haml|slim)"),
    ),
    (
        "build",
        re.compile(
            r"makefile|build\.gradle.*|gulpfile\..*|gruntfile\..*|pnpm-workspace\.yaml|lerna\.json|nx\.json|turbo\.json|angular\.json|package\.json|\.babelrc.*|\.browserslistrc"
            r"|.+\.config\.[cm]?[jt]s|.*\.(?:tsx?|mts|cts|jsx|cjs|vue|svelte|astro|mdx|coffee|elm|scss|sass|less|styl|sh|bash|bat|cmd|ps1)"
        ),
    ),
)
_SAID: dict[Kind, str] = {
    "server": "is for a server",
    "build": "is for a build, or for Node",
    "template": "is a template",
    "unknown": "is no file a page is known to need",
}
_SERVER_FOLDERS = frozenset({"backend", "functions", "netlify", "server"})
_SERVER_FOLDERS_AT_THE_TOP = frozenset({"api"})  # `js/api/client.js` is for the browser as a rule
_TEMPLATE_FOLDERS = frozenset({"_data", "_includes", "_layouts", "_posts", "_sass"})

# -- what a page and a script say ----------------------------------------------------------------------------

_SERVES = re.compile(r"\bcreate(?:Secure)?Server\s*\(|\.listen\s*\(|\bexpress\s*\(|\bBun\.serve\b|\bDeno\.serve\b|\bwebServer\b")
_TEMPLATE = re.compile(r"\A\s*---\s*\n|<%|<\?(?:php|=)|\{%|%PUBLIC_URL%|%VITE_\w+%|<!--\s*#\s*(?:include|exec|echo|if|set)\b")
_BRACES = re.compile(r"\{\{")
_FILLS_BRACES = re.compile(r"""(?:src\s*=\s*["']?|import[^<>]*?["'])[^"'\s>]*\b(?:vue|petite-vue|angular|alpine|handlebars|mustache|ractive)\b""", re.IGNORECASE)
_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.IGNORECASE | re.DOTALL)
_IMPORTMAP = re.compile(r"""\btype\s*=\s*["']?importmap\b""", re.IGNORECASE)
_BUILT = re.compile(r"""<(?:script|link)\b[^>]*?\b(?:src|href)\s*=\s*["']?(?:\.?/)?((?:dist|build|out|bundle)/[^"'\s>]+)""", re.IGNORECASE)
_FORM = re.compile(r"<form\b[^>]*>", re.IGNORECASE)
_POSTS = re.compile(r"""\bmethod\s*=\s*["']?post\b""", re.IGNORECASE)
_SENT_TO = re.compile(r"""(?<![\w-])(?:action|formaction|(?:data-)?hx-(?:get|post|put|patch|delete))\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", re.IGNORECASE)

_NAMES = r"""(?:(?!\b(?:im|ex)port\b)[^"'`;()])*?"""  # up to the next import, so that a long text is not read again from each
_IMPORT = re.compile(
    rf"""(?:\bimport\b\s*(?:(?=[\w$*{{]){_NAMES}\bfrom\s*)?|\bimport\s*\(\s*|\bexport\b{_NAMES}\bfrom\s*)(["'])([^"'\n]+)\1([^;\n]{{0,40}})"""
)
_REQUIRE = re.compile(r"""\brequire\s*\(\s*["']([^"'\n]+)["']""")
_NODE = re.compile(r"\bprocess\.(?:env|argv|exit)\b|\bmodule\.exports\b|\b__dirname\b")
_FOR_BOTH = re.compile(r"\btypeof\s+(?:module|exports|define|require|process)\b")  # a library for Node and the browser asks which it is in
_ASKS = re.compile(r"\bfetch\s*\(|\bXMLHttpRequest\b|\bEventSource\s*\(|\bWebSocket\s*\(|\bsendBeacon\s*\(|\baxios\b|\$\.(?:ajax|get|post|getJSON)\s*\(")
_ASKED = re.compile(
    r"""(?:\b(?:fetch|EventSource|WebSocket|sendBeacon)\s*\(|\baxios(?:\.\w+)?\s*\(|\$\.(?:get|post|getJSON)\s*\(|\.open\s*\(\s*["']\w+["']\s*,)\s*(["'`])(.*?)\1([^;]{0,200})"""
)
_CHANGES = re.compile(r"""\bmethod\s*:\s*["'](?:POST|PUT|PATCH|DELETE)["']""", re.IGNORECASE)
_AN_ADDRESS_HERE = re.compile(r"""(["'`])(/[A-Za-z][^"'`\s<>\\]*|(?:\./)?api/[^"'`\s<>\\]*)\1""")
_IN_AN_ATTRIBUTE = re.compile(r"""\bdata-[\w-]+\s*=\s*["']?(/[A-Za-z][^"'\s<>]*)""")
_ITS_OWN_ADDRESS = re.compile(r"\blocation\.(?:origin|host|hostname|port)\b")
_ON_THIS_COMPUTER = re.compile(r"""["'`=](?:https?|wss?)://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?=[:/"'`]|$)""", re.IGNORECASE)
_ELSEWHERE = re.compile(r"[a-z][a-z0-9+.-]*:|//", re.IGNORECASE)

_MOST_FILES = 2000
_MOST_READ = 2_000_000  # of one file; a library that is kept beside the page is one long file
_MOST_READ_IN_ALL = 20_000_000


def more_than_files(project: Path) -> MoreThanFiles | None:
    """Why ``project`` cannot be served as it is; None when it can. A folder with no package.json is only its page, as ever.

    Of several reasons the one that says the most: a server before a build, and what is only unknown last.
    """
    if not (project / "index.html").is_file():
        return MoreThanFiles("unknown", "there is no index.html")
    for name in ("pyproject.toml", "requirements.txt", "manage.py"):
        if (project / name).exists():
            return MoreThanFiles("server", f"{name} is for a server")
    if not (project / "package.json").exists():
        return None
    reasons: dict[Kind, MoreThanFiles | None] = {"server": None, "build": None, "template": None, "unknown": None}
    for reason in (*_package_says(project), *_files_say(project)):
        reasons[reason.kind] = reasons[reason.kind] or reason
        if reason.kind == "server":
            break
    return next((reason for reason in reasons.values() if reason is not None), None)


def _package_says(project: Path) -> Iterator[MoreThanFiles]:
    try:
        package: Any = json.loads((project / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        package = None
    if not isinstance(package, Mapping):
        yield MoreThanFiles("unknown", "package.json cannot be read")
        return
    if package.get("workspaces"):
        yield MoreThanFiles("build", "package.json lists the packages of a workspace")
    if above := listed_above(project):
        yield MoreThanFiles("build", f"it is a package of the workspace in {above.name}")
    scripts = package.get("scripts") or {}
    if not isinstance(scripts, Mapping):
        yield MoreThanFiles("unknown", "`scripts` in package.json cannot be read")
        scripts = {}
    for name, command in scripts.items():
        if name in SCRIPTS_THAT_START:
            yield MoreThanFiles("server", f"package.json starts it with `{name}`")
        elif not _only_checks(str(command), scripts):
            yield MoreThanFiles("build", f"the script `{name}` of package.json may build it, or start something")
    for kind in _DEPENDENCIES:
        named = package.get(kind) or {}
        if not isinstance(named, Mapping):
            yield MoreThanFiles("unknown", f"`{kind}` in package.json cannot be read")
            continue
        for name in map(str, named):
            if name in _SERVERS:
                yield MoreThanFiles("server", f"package.json has `{name}`, which is for a server")
            elif name in _BUILDERS:
                yield MoreThanFiles("build", f"package.json has `{name}`, which is for a build")
            elif name not in _PACKAGES and not name.startswith(_FAMILIES):
                yield MoreThanFiles("unknown", f"package.json has `{name}`, and Contexer does not know how the page gets it")


def _only_checks(command: str, scripts: Mapping[str, object]) -> bool:
    """Whether every program in a script of package.json is one that only looks at files."""
    if re.search(r"[`$]", command):
        return False
    for part in re.split(r"[;&|\n]+", command):
        words = part.split()
        words = words[next((n for n, word in enumerate(words) if not re.fullmatch(r"[A-Za-z_]\w*=\S*", word)), len(words)) :]
        if words[:1] in (["npx"], ["cross-env"]):
            words = [word for word in words[1:] if not re.fullmatch(r"[A-Za-z_]\w*=\S*", word)]
        if words[:2] in (["npm", "run"], ["npm", "test"]):
            name = words[2] if words[1] == "run" and len(words) > 2 else words[1]
            if name not in scripts:  # one that is there is read itself
                return False
        elif words[:2] != ["node", "--test"] and words and words[0] not in _CHECKERS:
            return False
    return True


def _files_say(project: Path) -> Iterator[MoreThanFiles]:
    seen = read = 0
    pages: list[tuple[str, str]] = []
    scripts: list[tuple[str, str]] = []
    for here, folders, files in os.walk(project):
        folder = Path(here).relative_to(project)
        yield from _folders_say(folder, folders)
        folders[:] = [name for name in folders if name not in IGNORED_FOLDERS and name.lower() not in _HARMLESS_FOLDERS]
        in_node = bool(_FOLDERS_OF_TESTS.intersection(part.lower() for part in folder.parts))
        for name in files:
            seen += 1
            if seen > _MOST_FILES:
                yield MoreThanFiles("unknown", f"it has more than {_MOST_FILES} files")
                return
            path, low = (folder / name).as_posix(), name.lower()
            if low == "package.json" and not folder.parts:
                continue
            kind = _kind_of(low, project / folder / name)
            if kind is not None:
                yield MoreThanFiles(kind, f"{path} {_SAID[kind]}")
                continue
            suffix = Path(low).suffix
            of_a_checker = in_node or _OF_A_CHECKER.fullmatch(low) is not None
            if suffix not in _PAGES | _SCRIPTS and not (of_a_checker and suffix in {".ts", ".cjs"}) or _HARMLESS.fullmatch(low):
                continue
            text = _text(project / folder / name)
            read += len(text or "")
            if text is None or read > _MOST_READ_IN_ALL:
                yield MoreThanFiles("unknown", f"{path} is too long to be looked through")
                return
            if suffix in _PAGES:
                pages.append((path, text))
            elif _SERVES.search(text):
                yield MoreThanFiles("server", f"{path} starts a server")
            elif not of_a_checker:
                scripts.append((path, text))
    yield from _pages_say(project, pages)
    inline = [(path, body, attributes) for path, text in pages for attributes, body in _SCRIPT.findall(text)]
    mapped = _mapped(body for _, body, attributes in inline if _IMPORTMAP.search(attributes))
    scripts += [(path, body) for path, body, attributes in inline if body.strip() and not _IMPORTMAP.search(attributes)]
    yield from _scripts_say(project, scripts, pages, mapped)


def _folders_say(folder: Path, folders: list[str]) -> Iterator[MoreThanFiles]:
    for name in folders:
        low = name.lower()
        if low in _SERVER_FOLDERS or (low in _SERVER_FOLDERS_AT_THE_TOP and not folder.parts):
            yield MoreThanFiles("server", f"{(folder / name).as_posix()}/ {_SAID['server']}")
        elif low in _TEMPLATE_FOLDERS:
            yield MoreThanFiles("template", f"{(folder / name).as_posix()}/ holds templates")
        elif low.startswith(".") and name not in IGNORED_FOLDERS and low not in _HARMLESS_FOLDERS:
            yield MoreThanFiles("unknown", f"{(folder / name).as_posix()}/ is of a tool Contexer does not know")


def _kind_of(name: str, file: Path) -> Kind | None:
    """What a file with this ``name``, in small letters, is there for; None when a browser can use it, or nothing has to."""
    if _HARMLESS.fullmatch(name) or _OF_A_CHECKER.fullmatch(name) or (name.startswith(".env") and _only_for_contexer(file)):
        return None
    if name.startswith(".env"):
        return "server"
    for kind, names in _NAMED:
        if names.fullmatch(name):
            return kind
    return None if Path(name).suffix in _FOR_A_BROWSER else "unknown"


def _only_for_contexer(file: Path) -> bool:
    """Whether a ``.env`` holds only what Contexer itself reads, such as the key of its model: that says nothing of the app."""
    text = _text(file)
    names = re.findall(r"^[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)[ \t]*=", text or "", re.MULTILINE)
    return text is not None and all(file_may_set(name) for name in names)


def _pages_say(project: Path, pages: list[tuple[str, str]]) -> Iterator[MoreThanFiles]:
    for path, text in pages:
        if _TEMPLATE.search(text) or (_BRACES.search(text) and not _FILLS_BRACES.search(text)):
            yield MoreThanFiles("template", f"{path} is a template")
        if built := _BUILT.search(text):
            yield MoreThanFiles("build", f"{path} loads {built[1]}, which a build writes")
        for form in _FORM.findall(text):
            sent_to = _SENT_TO.search(form)
            if _POSTS.search(form) and (sent_to is None or not _ELSEWHERE.match("".join(sent_to.groups(default="")))):
                yield MoreThanFiles("server", f"{path} sends a form to a server")
        for groups in _SENT_TO.findall(text):
            yield from _asked_of_its_own(project, path, "".join(groups))
        if _ON_THIS_COMPUTER.search(text):
            yield MoreThanFiles("server", f"{path} asks another server on this computer")


def _scripts_say(project: Path, scripts: list[tuple[str, str]], pages: list[tuple[str, str]], mapped: list[str]) -> Iterator[MoreThanFiles]:
    any_asks = any(_ASKS.search(text) for _, text in scripts)
    for path, text in pages if any_asks else ():
        for address in _IN_AN_ATTRIBUTE.findall(text):
            yield from _asked_of_its_own(project, path, address)
    for path, text in scripts:
        if _SERVES.search(text):
            yield MoreThanFiles("server", f"{path} starts a server")
        for _, name, rest in _IMPORT.findall(text):
            if reason := _import_says(project, path, name, rest, mapped):
                yield reason
        if not _FOR_BOTH.search(text):
            for name in _REQUIRE.findall(text):
                yield _of_node(path, name)
            if _NODE.search(text):
                yield MoreThanFiles("build", f"{path} is run by Node")
        for _, address, rest in _ASKED.findall(text):
            yield from _asked_of_its_own(project, path, address)
            if _CHANGES.search(rest) and not _ELSEWHERE.match(address):
                yield MoreThanFiles("server", f"{path} sends something to a server")
        if any_asks:  # the address may be put together from what another line, or another file, holds
            for found in _AN_ADDRESS_HERE.finditer(text):
                if not text[: found.start()].rstrip().endswith("+"):  # `BASE + "/tasks"`: what BASE holds is looked at by itself
                    yield from _asked_of_its_own(project, path, found[2])
            if _ASKS.search(text) and _ITS_OWN_ADDRESS.search(text):
                yield MoreThanFiles("server", f"{path} asks the server it came from")
        if _ON_THIS_COMPUTER.search(text):
            yield MoreThanFiles("server", f"{path} asks another server on this computer")


def _import_says(project: Path, path: str, name: str, rest: str, mapped: list[str]) -> MoreThanFiles | None:
    """Why a browser cannot follow this import as it is written, or None."""
    if any(name == key or (key.endswith("/") and name.startswith(key)) for key in mapped) or re.match(r"(?:https?|data|blob):|//", name):
        return None
    if not name.startswith((".", "/")):
        return _of_node(path, name)
    plain = re.split(r"[?#]", name, maxsplit=1)[0]
    if Path(plain).suffix.lower() not in _SCRIPTS and not re.match(r"\s*\)?\s*(?:with|assert)\s*\{", rest):
        return MoreThanFiles("build", f"{path} imports {name}, which only a build can")
    return None if _is_here(project, path, plain) else MoreThanFiles("build", f"{path} imports {name}, which is no file here")


def _of_node(path: str, name: str) -> MoreThanFiles:
    package = "/".join(name.removeprefix("node:").split("/")[: 2 if name.startswith("@") else 1])
    if package in _SERVERS:
        return MoreThanFiles("server", f"{path} uses `{name}`, which is for a server")
    if name.startswith("node:") or package in _OF_NODE:
        return MoreThanFiles("build", f"{path} is run by Node")
    return MoreThanFiles("build", f"{path} imports `{name}`, and no import map says where it is")


def _asked_of_its_own(project: Path, path: str, address: str) -> Iterator[MoreThanFiles]:
    """A reason when ``address``, asked by the page or script at ``path``, is one of the site itself and no file in it."""
    address = re.split(r"[?#]", address.strip(), maxsplit=1)[0]
    if not address or _ELSEWHERE.match(address) or address in (".", "./", "/"):
        return
    fixed = address.split("${", 1)[0]
    there = _is_here(project, path, address) if fixed == address else "/" in fixed.lstrip("./") and _is_here(project, path, fixed.rsplit("/", 1)[0])
    if not there:
        yield MoreThanFiles("server", f"{path} asks for {address}, which is no file here")


def _is_here(project: Path, path: str, address: str) -> bool:
    """Whether ``address`` is a file or a folder of the site. A script's address goes from the page, and an import from the script: either will do."""
    folders = [project] if address.startswith("/") else [project, (project / path).parent]
    try:
        return any((folder / address.lstrip("/")).exists() for folder in folders)
    except (OSError, ValueError):
        return False


def _mapped(maps: Iterator[str]) -> list[str]:
    """The names an import map of a page says the place of."""
    names: list[str] = []
    for text in maps:
        try:
            imports = json.loads(text).get("imports")
        except (ValueError, AttributeError):
            continue
        names += [str(name) for name in imports] if isinstance(imports, dict) else []
    return names


def _text(file: Path) -> str | None:
    """The file's text; None for one that cannot be read, or is too long to be read here."""
    try:
        return file.read_text(encoding="utf-8", errors="replace") if file.stat().st_size <= _MOST_READ else None
    except OSError:
        return None
