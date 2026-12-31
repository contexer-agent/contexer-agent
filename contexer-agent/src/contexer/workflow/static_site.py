"""Whether a project is plain files: a page, and with a package.json also tools that check it (#541).

A wrong yes serves the wrong app, and every check then judges that; a wrong no is a question the person answers with one
line in contexer.toml. So the files, the scripts and the dependencies are lists of what is known to be harmless, and one
that is on no list is a no. A page or a script of the site is read too: one that asks its own address for something that is
no file here needs a server, wherever that is kept.

A folder with no package.json is its page, as ever, unless a file in it is a server's (#559): what is only not known, or asked for,
is no reason there.

In a run the page was served before, and there only a reason of the kind ``server`` counts (``appserver/app.py``): so that
one is told from a name that only sounds like it, and from a server that a test starts for itself.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Collection, Iterator, Mapping
from functools import partial
from itertools import chain
from pathlib import Path
from typing import Any, Literal, NamedTuple, get_args
from urllib.parse import unquote

from contexer.checkpoint.shadow import TOOL_LEFTOVERS
from contexer.config.project import file_may_set
from contexer.workflow.servers import hands_out_files, may_serve, only_for_a_server, server_in
from contexer.workflow.workspaces import listed_above

# Closed folders are never entered: node_modules can hold 100,000 files, and .contexer/runs sorts first.
# Nor are the folders a coding agent's tools write into: they are not the project, and they sort first.
IGNORED_FOLDERS = frozenset({".git", ".venv", "venv", "node_modules", ".next", "__pycache__", "build", "dist", ".contexer", *TOOL_LEFTOVERS})
# The scripts of package.json that start an app, the first one there wins (`appserver/detect.py: plan_start`).
SCRIPTS_THAT_START = ("dev", "start", "serve", "preview")

# In the order they are said in, when there are several reasons.
Kind = Literal["broken", "server", "named", "build", "template", "unknown"]


class MoreThanFiles(NamedTuple):
    """Why a project is not served as it is. ``broken``: its page or its package.json cannot be used. ``server``: something is
    started, serves, or is asked for. ``named``: a name says so and nothing else, or it is a test's. ``unknown``: nothing here says
    that it needs a server or a build, only that it may."""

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
    "live-server lite-server browser-sync serve nodemon http https http2 net elysia oak @oak/oak @std/http std/http sails".split()
)
_BUILDERS = frozenset(
    "vite webpack parcel rollup esbuild typescript next nuxt astro react react-dom react-scripts preact vue svelte solid-js @angular/core "
    "@babel/core tailwindcss sass less postcss gulp grunt @11ty/eleventy".split()
)
_SERVERS_OF_NODE = frozenset({"http", "https", "http2", "net"})  # a script that looks at links has them too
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
# The names Node, pytest, Go and others look for. What serves in such a file is the test's; beside a page the rest of it is looked at.
_A_TEST = re.compile(r"(?:test|(?:test[-_]|.+[-_]test\b).*)\.[cm]?js|(?:test_.+|.+_test|conftest)\.py|.+_(?:test|spec)\.(?:go|rb|exs|dart)")
_FOLDERS_OF_TESTS = frozenset({"__tests__", "cypress", "e2e", "spec", "test", "tests"})
_HARMLESS_FOLDERS = frozenset({".github", ".vscode", ".idea", ".zed", ".husky", ".well-known", ".claude", ".cursor", ".codex", ".opencode", ".agents", ".windsurf"})

# Names that say what they are for although what they end in would be harmless, or that is told of a file on no list.
_NAMED: tuple[tuple[Kind, re.Pattern[str]], ...] = (
    (
        "named",
        re.compile(
            r"dockerfile.*|(?:docker-)?compose.*\.ya?ml|gemfile|go\.mod|cargo\.toml|composer\.json|pom\.xml|web\.xml|deno\.jsonc?|netlify\.toml"
            r"|vercel\.json|now\.json|wrangler\..*|firebase\.json|fly\.toml|render\.yaml|app\.ya?ml|_worker\.js|_redirects|_headers|\.htaccess|web\.config"
            r"|staticwebapp\.config\.json|serve\.json|nodemon\.json|nginx.*\.conf|caddyfile|.*\.(?:py|rb|go|rs|java|kts?|cs|fs|vb|(?:cs|fs|vb)proj|exs?|erl|gleam|pl|pm|lua"
            r"|cljs?|clj|scala|sbt|dart|c|cc|cpp|h|hpp|swift|r|jl|hs|ml|nim|zig|cr|groovy|sql|db|sqlite3?|env)"
        ),
    ),
    (
        "template",
        re.compile(r"_config\.ya?ml|hugo\..*|\.eleventy\..*|eleventy\.config\..*|.*\.(?:ejs|hbs|handlebars|mustache|pug|jade|njk|liquid|erb|j2|jinja2?|tmpl|tpl|gohtml|twig|haml|slim)"),
    ),
    (
        "build",
        re.compile(
            r"makefile|justfile|build\.gradle.*|gulpfile\..*|gruntfile\..*|pnpm-workspace\.yaml|lerna\.json|nx\.json|turbo\.json|angular\.json|package\.json|\.babelrc.*|\.browserslistrc"
            r"|.+\.config\.[cm]?[jt]s|.*\.(?:tsx?|mts|cts|jsx|cjs|vue|svelte|astro|mdx|coffee|elm|scss|sass|less|styl|sh|bash|bat|cmd|ps1)"
        ),
    ),
)
_SAID: dict[Kind, str] = {
    "server": "is for a server",
    "named": "is for a server",
    "build": "is for a build, or for Node",
    "template": "is a template",
    "unknown": "is no file a page is known to need",
}
_SERVER_FOLDERS = frozenset({"backend", "functions", "netlify", "server"})
_SERVER_FOLDERS_AT_THE_TOP = frozenset({"api"})  # `js/api/client.js` is for the browser as a rule
_CODE = frozenset({".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".tsx", ".jsx"})  # what may start a server in Node
_TEMPLATE_FOLDERS = frozenset({"_data", "_includes", "_layouts", "_posts", "_sass"})

# -- what a page and a script say ----------------------------------------------------------------------------

_SERVES = re.compile(r"\bcreate(?:Secure)?Server\s*\(|\.listen\s*\(|\bexpress\s*\(|\bBun\.serve\b|\bDeno\.serve\b|\bwebServer\b")
_DRIVES_A_BROWSER = re.compile(r"""["'](?:@playwright/test|playwright(?:-core)?|puppeteer(?:-core)?)["']""")
_ON_A_PAGE = re.compile(r"\b(?:document|localStorage)\.\w")
_FOLDERS_OF_FUNCTIONS = re.compile(r"(?:api|functions|netlify)/", re.IGNORECASE)
_A_FUNCTION = re.compile(
    r"\bexport\s+default\s+(?:async\s+)?(?:function\b[^(]{0,80})?\(\s*req|\bexport\s+(?:async\s+function|function|const)\s+(?:handler|onRequest\w*)\b"
    r"|\bexport\s+(?:async\s+function|function|const)\s+(?:GET|POST|PUT|PATCH|DELETE)\s*(?:=\s*(?:async\s*)?)?\(\s*(?:\)|\{|_?req|_?ctx|_?context|_?event)"
    r"|\b(?:exports\.handler|module\.exports)\s*=\s*(?:async\s*)?(?:function\b[^(]{0,80})?\("
)
_OF_A_REGISTRY = re.compile(r"(?:npm|jsr):/?|https://(?:deno\.land/(?:x/)?|esm\.sh/)")
_OF_A_RUNTIME = re.compile(r"\bBun\.serve\b|\bDeno\.serve\b")
# A server of Bun, Deno or a worker is an object that whoever runs the file is given: it has a `fetch`, and that answers.
_ITS_FETCH = re.compile(r"(?<![.\w$])fetch\s*(?:\(\s*[\w$\s,:<>{}]{0,200}\)\s*(?::[^{};]{0,80})?\{|:\s*(?:async\b|function\b|\())")
_RESPONDS = re.compile(r"\bnew\s+Response\s*\(|\bResponse\.json\s*\(")
_TEMPLATE = re.compile(r"\A\s*---\s*\n|<%|<\?(?:php|=)|\{%|%PUBLIC_URL%|%VITE_\w+%|<!--\s*#\s*(?:include|exec|echo|if|set)\b")
_BRACES = re.compile(r"\{\{")
_FILLS_BRACES = re.compile(r"""(?:src\s*=\s*["']?|import[^<>]{0,300}?["'])[^"'\s>]{0,300}?\b(?:vue|petite-vue|angular|alpine|handlebars|mustache|ractive)\b""", re.IGNORECASE)
# A tag ends before the next one begins, so that a long text with many that are left open is not read again from each.
_SCRIPT, _SCRIPT_ENDS = re.compile(r"<script\b([^<>]*)>", re.IGNORECASE), re.compile(r"</script\b", re.IGNORECASE)
_IMPORTMAP = re.compile(r"""\btype\s*=\s*["']?importmap\b""", re.IGNORECASE)
_BUILT = re.compile(r"""<(?:script|link)\b[^<>]*?\b(?:src|href)\s*=\s*["']?(?:\.?/)?((?:dist|build|out|bundle)/[^"'\s>]+)""", re.IGNORECASE)
_LOADS = re.compile(r"<(script|link)\b([^<>]*)>", re.IGNORECASE)
_LOADED = re.compile(r"""(?<![\w-])(?:src|href)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", re.IGNORECASE)
_STYLESHEET = re.compile(r"""(?<![\w-])rel\s*=\s*["']?[^"'>=]*\bstylesheet\b""", re.IGNORECASE)
_UNBUILT_STYLE = re.compile(r"""@tailwind\b|@apply\b|@import\s+(?:url\()?["']?tailwindcss""")
_FORM = re.compile(r"<form\b[^<>]*>", re.IGNORECASE)
_POSTS = re.compile(r"""\bmethod\s*=\s*["']?post\b""", re.IGNORECASE)
_SENT_TO = re.compile(r"""(?<![\w-])(?:action|formaction|(?:data-)?hx-(?:get|post|put|patch|delete))\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", re.IGNORECASE)

_NAMES = r"""(?:(?!\b(?:im|ex)port\b)[^"'`;()])*?"""  # up to the next import, so that a long text is not read again from each
_IMPORT = re.compile(
    rf"""(?:\bimport\b\s*(?:(?=[\w$*{{]){_NAMES}\bfrom\s*)?|\bimport\s*\(\s*|\bexport\b{_NAMES}\bfrom\s*)(["'])([^"'\n]+)\1([^;\n]{{0,40}})"""
)
_REQUIRE = re.compile(r"""\brequire\s*\(\s*["']([^"'\n]+)["']""")
_NODE = re.compile(r"\bprocess\.(?:env|argv|exit)\b|\bmodule\.exports\b|\b__dirname\b")
_FOR_BOTH = re.compile(r"\btypeof\s+(?:module|exports|define|require|process)\b|\bwindow\.\w+\s*\|\|")  # a library for Node and the browser asks which it is in
_ASKS = re.compile(r"\bfetch\s*\(|\bXMLHttpRequest\b|\bEventSource\s*\(|\bWebSocket\s*\(|\bsendBeacon\s*\(|\baxios\b|\$\.(?:ajax|get|post|getJSON)\s*\(")
_ASKED = re.compile(
    r"""(?:\b(?:fetch|EventSource|WebSocket|sendBeacon)\s*\(|\baxios(?:\.\w+)?\s*\(|\$\.(?:get|post|getJSON)\s*\(|\.open\s*\(\s*["']\w+["']\s*,)\s*(["'`])(.*?)\1([^;]{0,200})"""
)
_ASKED_IN_BRACES = re.compile(r"""(?:\baxios(?:\.\w+)?|\$\.ajax)\s*\(\s*\{[^{}]{0,300}?\b(?:baseURL|url)\s*:\s*(["'`])(.*?)\1""")
_NAMED_TO = r"""(?:\b(?:fetch|EventSource|WebSocket|sendBeacon|Request|axios(?:\.\w+)?)\s*\(|\$\.\w+\s*\(|\.open\s*\(\s*["']\w+["']\s*,)\s*"""
_ASKED_BY_NAME = re.compile(_NAMED_TO + r"(?:`\$\{\s*)?((?:[A-Za-z_$][\w$]*\.){0,6}[A-Za-z_$][\w$]*)")
# `function get(path) {`, or a method, and `get = async (path) =>`: the name, and the first thing it is given.
_TAKES = re.compile(
    r"(?<![\w$])(?!(?:if|for|while|switch|catch|with)\b)([\w$]{1,60})\s*\(\s*([\w$]{1,60})[^()]{0,200}\)\s*\{"
    r"|(?<![\w$])([\w$]{1,60})\s*[:=]\s*(?:async\s*)?(?:\(\s*([\w$]{1,60})[^()]{0,200}\)|([\w$]{1,60}))\s*=>"
)
_CHANGES = re.compile(r"""\bmethod\s*:\s*["'](?:POST|PUT|PATCH|DELETE)["']""", re.IGNORECASE)
_AN_ADDRESS_HERE = re.compile(r"""(["'`])(/[A-Za-z][^"'`\s<>\\]*|(?:\./)?api/[^"'`\s<>\\]*)\1""")
_IN_AN_ATTRIBUTE = re.compile(r"""(?<![\w-])data-([\w-]+)\s*=\s*["']?(/[A-Za-z][^"'\s<>]*)""")
_ITS_OWN_ADDRESS = re.compile(r"\blocation\.(?:origin|host|hostname|port)\b")
_ASKED_WHERE_IT_IS = re.compile(_NAMED_TO + r"[^;,]{0,200}?" + _ITS_OWN_ADDRESS.pattern)
_HAS_WHERE_IT_IS = re.compile(r"(?<![\w$])([\w$]{1,60})\s*[:=][^;=]{0,200}?" + _ITS_OWN_ADDRESS.pattern)
_ON_THIS_COMPUTER = re.compile(r"""["'`=](?:https?|wss?)://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?:(:\d)|(?=[:/"'`]|$))""", re.IGNORECASE)
_ELSEWHERE = re.compile(r"[a-z][a-z0-9+.-]*:|//", re.IGNORECASE)

_MOST_FILES = 2000  # that are read; names are looked at to the end
_MOST_READ = 2_000_000  # of one file; a library that is kept beside the page is one long file
_MOST_READ_IN_ALL = 20_000_000


def more_than_files(project: Path, known: Collection[str] = ()) -> MoreThanFiles | None:
    """Why ``project`` cannot be served as it is; None when it can. With no package.json only a file that is a server's says so.

    Of several reasons the one that says the most: a server before a build, and what is only unknown last. ``known``: what
    ``servers_in`` found before a turn of a run, which is no reason now.
    """
    if not (project / "index.html").is_file():
        return MoreThanFiles("broken", "there is no index.html")
    python = [name for name in ("manage.py", "pyproject.toml", "requirements.txt") if (project / name).exists()]
    packaged = (project / "package.json").exists()
    first: dict[Kind, MoreThanFiles] = {}
    # package.json first: where it names a server or a script that starts one, no file is read.
    says = chain(_package_says(project) if packaged else (), _python_says(project, python), _files_say(project))
    for reason in says if python or packaged else _servers_beside(project):
        if reason.kind != "server" or reason.why not in known:
            first.setdefault(reason.kind, reason)
        if reason.kind == "broken" or "server" in first:
            break
    return next((first[kind] for kind in get_args(Kind) if kind in first), None)


def servers_in(project: Path) -> list[str]:
    """What is of the kind ``server`` in a project that is served all the same: one with no package.json whose page asks for it."""
    if (project / "package.json").exists() or not (project / "index.html").is_file():
        return []
    return [reason.why for reason in _files_say(project) if reason.kind == "server"]


def _servers_beside(project: Path) -> Iterator[MoreThanFiles]:
    return (reason for reason in _files_say(project, only_servers=True) if reason.kind == "server")


def _python_says(project: Path, names: list[str]) -> Iterator[MoreThanFiles]:
    for name in names:
        if found := server_in(name, _text(project / name) or ""):
            yield MoreThanFiles("server", f"{name} has `{found}`, which is for a server")
        else:
            yield MoreThanFiles("server" if only_for_a_server(name) else "named", f"{name} is for a server")


def _package_says(project: Path) -> Iterator[MoreThanFiles]:
    try:
        package: Any = json.loads((project / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # the last: nested without end
        package = None
    if not isinstance(package, Mapping):
        yield MoreThanFiles("broken", "package.json cannot be read")
        return
    if package.get("workspaces"):
        yield MoreThanFiles("build", "package.json lists the packages of a workspace")
    if above := listed_above(project):
        yield MoreThanFiles("build", f"it is a package of the workspace in {above.name}")
    scripts = package.get("scripts") or {}
    if not isinstance(scripts, Mapping):
        yield MoreThanFiles("broken", "`scripts` in package.json cannot be read")
        return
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


class _File(NamedTuple):
    path: str  # as it is said to a person
    name: str  # in small letters
    of_a_test: bool


def _files_say(project: Path, only_servers: bool = False) -> Iterator[MoreThanFiles]:
    """Names first, all of them: they are cheap, and one of a server settles it. Then what the files say, up to a limit.

    ``only_servers``: what a file serves is all that is asked, so no page and no script of one is looked through.
    """
    to_read: list[_File] = []
    for here, folders, files in os.walk(project):
        folder = Path(here).relative_to(project)
        yield from _folders_say(folder, folders)
        folders[:] = [name for name in folders if name not in IGNORED_FOLDERS and name.lower() not in _HARMLESS_FOLDERS]
        in_tests = bool(_FOLDERS_OF_TESTS.intersection(part.lower() for part in folder.parts))
        for name in files:
            low = name.lower()
            if low == "package.json" and not folder.parts:
                continue
            file = _File((folder / name).as_posix(), low, in_tests or _OF_A_CHECKER.fullmatch(low) is not None)
            kind = _kind_of(file, project)
            if kind is not None:
                yield MoreThanFiles(kind, f"{file.path} {_SAID[kind]}")
            if Path(low).suffix in _PAGES | _CODE and not _HARMLESS.fullmatch(low) or may_serve(low):
                to_read.append(file)
    if only_servers:
        to_read = [file for file in to_read if Path(file.name).suffix not in _PAGES]
    yield from _texts_say(project, sorted(to_read, key=lambda file: file.path.count("/")), only_servers)  # a server is seldom far down


def _texts_say(project: Path, files: list[_File], only_servers: bool = False) -> Iterator[MoreThanFiles]:
    read = 0
    pages: list[tuple[str, str]] = []
    scripts: list[tuple[str, str]] = []
    for n, (path, name, of_a_test) in enumerate(files):
        if n == _MOST_FILES or read > _MOST_READ_IN_ALL:
            yield MoreThanFiles("unknown", "it has more in it than Contexer looks through")
            break
        text = _text(project / path)
        if text is None:
            yield MoreThanFiles("unknown", f"{path} is too long to be looked through")
            continue
        read += len(text)
        suffix = Path(name).suffix
        if suffix in _PAGES:
            pages.append((path, text))
            if not of_a_test:
                yield from _loads_what_is_missing(project, path, text)
        elif suffix not in _CODE:
            if (found := server_in(name, text)) and not (only_servers and hands_out_files(name, text)):
                yield MoreThanFiles("named" if of_a_test or _A_TEST.fullmatch(name) else "server", f"{path} has `{found}`, which is for a server")
        elif only_servers:
            if (found := _server_of_node(path, name, text)) and not (of_a_test or _A_TEST.fullmatch(name)):
                yield MoreThanFiles("server", f"{path} {found}")
        elif _serves(text):
            its_own = of_a_test or _A_TEST.fullmatch(name) or (_FOR_BOTH.search(text) and not _loads_a_server(text))
            yield MoreThanFiles("named" if its_own else "server", f"{path} starts a server")
        elif not of_a_test and suffix in _SCRIPTS:
            scripts.append((path, text))
        elif not of_a_test:  # a browser does not run it, so nothing but a server in it matters here
            yield from (reason for reason in map(partial(_of_node, path), _imported(text)) if reason.kind == "server")
    if only_servers:
        return
    yield from _pages_say(project, pages)
    inline = [(path, body, attributes) for path, text in pages for attributes, body in _inline_scripts(text)]
    mapped = _mapped(body for _, body, attributes in inline if _IMPORTMAP.search(attributes))
    scripts += [(path, body) for path, body, attributes in inline if body.strip() and not _IMPORTMAP.search(attributes)]
    yield from _scripts_say(project, scripts, pages, mapped)


def _inline_scripts(text: str) -> Iterator[tuple[str, str]]:
    at = 0
    while (opened := _SCRIPT.search(text, at)) and (ended := _SCRIPT_ENDS.search(text, opened.end())):
        yield opened[1], text[opened.end() : ended.start()]
        at = ended.end()


def _folders_say(folder: Path, folders: list[str]) -> Iterator[MoreThanFiles]:
    for name in folders:
        low = name.lower()
        if low in _SERVER_FOLDERS or (low in _SERVER_FOLDERS_AT_THE_TOP and not folder.parts):
            yield MoreThanFiles("named", f"{(folder / name).as_posix()}/ {_SAID['named']}")
        elif low in _TEMPLATE_FOLDERS:
            yield MoreThanFiles("template", f"{(folder / name).as_posix()}/ holds templates")
        elif low.startswith(".") and name not in IGNORED_FOLDERS and low not in _HARMLESS_FOLDERS:
            yield MoreThanFiles("unknown", f"{(folder / name).as_posix()}/ is of a tool Contexer does not know")


def _kind_of(file: _File, project: Path) -> Kind | None:
    """What ``file`` is there for by its name; None when a browser can use it, or nothing has to."""
    name = file.name
    if _HARMLESS.fullmatch(name) or _OF_A_CHECKER.fullmatch(name) or (name.startswith(".env") and _only_for_contexer(project / file.path)):
        return None
    if only_for_a_server(name):
        return "named" if file.of_a_test else "server"
    if name.startswith(".env"):
        return "named"
    for kind, names in _NAMED:
        if names.fullmatch(name):
            return kind
    return None if Path(name).suffix in _FOR_A_BROWSER else "unknown"


def _only_for_contexer(file: Path) -> bool:
    """Whether a ``.env`` holds only what Contexer itself reads, such as the key of its model: that says nothing of the app."""
    text = _text(file)
    names = re.findall(r"^[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)[ \t]*=", text or "", re.MULTILINE)
    return text is not None and all(file_may_set(name) for name in names)


def _loads_what_is_missing(project: Path, path: str, text: str) -> Iterator[MoreThanFiles]:
    """What a page loads of its own site and a browser does not get: a script or a stylesheet that a build has yet to write."""
    for tag, attributes in _LOADS.findall(_without_comments(text)):
        found = _LOADED.search(attributes)
        if found is None or (tag.lower() == "link" and not _STYLESHEET.search(attributes)):
            continue
        address = re.split(r"[?#]", "".join(found.groups(default="")).strip(), maxsplit=1)[0]
        if not address or _ELSEWHERE.match(address) or re.search(r"[{}$%<]", unquote(address)):  # a template's is said of the page
            continue
        there = _here(project, path, unquote(address))
        if there is None:
            yield MoreThanFiles("build", f"{path} loads {address}, which is no file here")
        elif there.suffix.lower() == ".css" and _UNBUILT_STYLE.search(_text(there) or ""):
            yield MoreThanFiles("build", f"{address} has to be built: it is written for Tailwind")


def _without_comments(text: str) -> str:
    kept, at = [], 0
    while (start := text.find("<!--", at)) >= 0 and (end := text.find("-->", start + 4)) >= 0:
        kept.append(text[at:start])
        at = end + 3
    return "".join([*kept, text[at:]])


def _pages_say(project: Path, pages: list[tuple[str, str]]) -> Iterator[MoreThanFiles]:
    for path, text in pages:
        if _TEMPLATE.search(text) or (_BRACES.search(text) and not _FILLS_BRACES.search(text)):
            yield MoreThanFiles("template", f"{path} is a template")
        if built := _BUILT.search(text):
            yield MoreThanFiles("build", f"{path} loads {built[1]}, which a build writes")
        for form in _FORM.findall(text):
            sent_to = _SENT_TO.search(form)
            if _POSTS.search(form) and (sent_to is None or not _ELSEWHERE.match("".join(sent_to.groups(default="")))):
                yield MoreThanFiles("named", f"{path} sends a form to a server")  # or a script takes it; one with an address is asked for below
        for groups in _SENT_TO.findall(text):
            yield from _asked_of_its_own(project, path, "".join(groups))
        yield from _asks_this_computer(path, text)


def _scripts_say(project: Path, scripts: list[tuple[str, str]], pages: list[tuple[str, str]], mapped: list[str]) -> Iterator[MoreThanFiles]:
    asked = _Asked([text for _, text in scripts])
    for path, text in pages if asked.anything else ():
        for name, address in _IN_AN_ATTRIBUTE.findall(text):
            yield from _asked_of_its_own(project, path, address, "server" if _in_a_script(name) in asked.names else "named")
    for path, text in scripts:
        if _serves(text):
            yield MoreThanFiles("server", f"{path} starts a server")
        no_browser_runs_it = list(_what_no_browser_runs(project, path, text, mapped))
        yield from no_browser_runs_it
        for reason in _script_asks(project, path, text, asked):  # and what a tool that Node runs asks for is not what the page does
            yield reason._replace(kind="named") if no_browser_runs_it else reason


def _serves(text: str) -> bool:
    if _SERVES.search(text):
        return True
    return _is_given_requests(text)


def _is_given_requests(text: str) -> bool:
    return "export default" in text and _RESPONDS.search(text) is not None and _ITS_FETCH.search(text) is not None


def _server_of_node(path: str, name: str, text: str) -> str:
    """What makes the script ``path``, beside a page, a server that has more than the files here; "" when nothing does.

    `history.listen(` is a page's, so what listens has to load what a server is made with, or be written for a runtime that has
    one. One that loads `ws` or `express` needs no word for listening: `new WebSocketServer({ port })`, `require("./app")`.
    """
    if hands_out_files(name, text) or _DRIVES_A_BROWSER.search(text):
        return ""
    loaded = [package for package in map(_package_of, _imported(text)) if package in _SERVERS]
    if _serves(text) and (loaded or _OF_A_RUNTIME.search(text) or _is_given_requests(text)):
        return "starts a server"
    if used := [package for package in loaded if package not in _SERVERS_OF_NODE] if not _FOR_BOTH.search(text) else []:
        return f"uses `{used[0]}`, which is for a server"
    is_function = _FOLDERS_OF_FUNCTIONS.match(path) and _A_FUNCTION.search(text) and not _ON_A_PAGE.search(text)
    return "answers requests at a host for such functions" if is_function else ""


def _imported(text: str) -> list[str]:
    return [name for _, name, _ in _IMPORT.findall(text)] + _REQUIRE.findall(text)


def _loads_a_server(text: str) -> bool:
    """Whether a script loads what a server is made with, by the names of its packages."""
    return any(_package_of(name) in _SERVERS for name in _imported(text))


def _what_no_browser_runs(project: Path, path: str, text: str, mapped: list[str]) -> Iterator[MoreThanFiles]:
    for _, name, rest in _IMPORT.findall(text):
        if reason := _import_says(project, path, name, rest, mapped):
            yield reason
    if not _FOR_BOTH.search(text):
        for name in _REQUIRE.findall(text):
            yield _of_node(path, name)
        if _NODE.search(text):
            yield MoreThanFiles("build", f"{path} is run by Node")
    if "import.meta.env" in text:
        yield MoreThanFiles("build", f"{path} has `import.meta.env`, which only a build fills in")


def _script_asks(project: Path, path: str, text: str, asked: _Asked) -> Iterator[MoreThanFiles]:
    for _, address, rest in _ASKED.findall(text):
        yield from _asked_of_its_own(project, path, address)
        if _CHANGES.search(rest) and not _ELSEWHERE.match(address) and not address.startswith("${"):
            yield MoreThanFiles("server", f"{path} sends something to a server")
    for _, address in _ASKED_IN_BRACES.findall(text):
        yield from _asked_of_its_own(project, path, address)
    if asked.anything:  # the address may be put together from what another line, or another file, holds
        kinds: dict[tuple[str, Kind], None] = {}
        for found in _AN_ADDRESS_HERE.finditer(text):
            before = text[max(0, found.start() - 80) : found.start()].rstrip()
            if not before.endswith("+"):  # `BASE + "/tasks"`: what BASE holds is looked at by itself
                kinds[found[2], "server" if asked.for_what_follows(before) else "named"] = None
        for address, kind in kinds:
            yield from _asked_of_its_own(project, path, address, kind)
    if _ASKS.search(text) and _ITS_OWN_ADDRESS.search(text):
        yield MoreThanFiles("server" if asked.where_it_came_from(text) else "named", f"{path} asks the server it came from")
    yield from _asks_this_computer(path, text)


class _Asked:
    """What the scripts of a site ask for by a name: `fetch(API + "/1")`, or `get("/tasks")` where `get` hands it to `fetch`.

    Only then is an address that stands in quotes one that is asked for. It may as well be a route of the page, or a path of
    another site: that is a question before a first start, and no reason to give up work that is right.
    """

    def __init__(self, texts: list[str]) -> None:
        self.anything = any(_ASKS.search(text) for text in texts)
        names = {name.rsplit(".", 1)[-1] for text in texts for name in _ASKED_BY_NAME.findall(text)}
        takes = [(one or other, first or inside or only) for text in texts if names for one, first, other, inside, only in _TAKES.findall(text)]
        self.functions = {function for function, first in takes if first in names}
        # What a function is given is not what an object has under the same name: `{ path: "/about" }` is a route.
        self.names = (names - {first for _, first in takes}) | {"baseURL"}

    def for_what_follows(self, before: str) -> bool:
        """Whether an address that stands behind ``before`` is asked for."""
        named, called = re.search(r"([\w$]+)[\"']?\s*[:=]$", before), re.search(r"([\w$]+)\s*\($", before)
        return bool(named and named[1] in self.names or called and called[1] in self.functions)

    def where_it_came_from(self, text: str) -> bool:
        return _ASKED_WHERE_IT_IS.search(text) is not None or any(name in self.names for name in _HAS_WHERE_IT_IS.findall(text))


def _in_a_script(attribute: str) -> str:
    """`data-list-url` as a script has it: `listUrl`."""
    return re.sub(r"-(\w)", lambda found: found[1].upper(), attribute.lower())


def _asks_this_computer(path: str, text: str) -> Iterator[MoreThanFiles]:
    ports = _ON_THIS_COMPUTER.findall(text)
    if ports:  # without a port it is as often what a library falls back to
        yield MoreThanFiles("server" if any(ports) else "named", f"{path} asks another server on this computer")


def _import_says(project: Path, path: str, name: str, rest: str, mapped: list[str]) -> MoreThanFiles | None:
    """Why a browser cannot follow this import as it is written, or None."""
    if any(name == key or (key.endswith("/") and name.startswith(key)) for key in mapped) or re.match(r"(?:https?|data|blob):|//", name):
        return None
    if not name.startswith((".", "/")):
        return _of_node(path, name)
    plain = re.split(r"[?#]", name, maxsplit=1)[0]
    if Path(plain).suffix.lower() not in _SCRIPTS and not re.match(r"\s*\)?\s*(?:with|assert)\s*\{", rest):
        return MoreThanFiles("build", f"{path} imports {name}, which only a build can")
    return None if _here(project, path, plain) else MoreThanFiles("build", f"{path} imports {name}, which is no file here")


def _package_of(name: str) -> str:
    """The package an import names: `@hono/node-server` of `@hono/node-server/serve-static`, `oak` of an address at deno.land."""
    name = _OF_A_REGISTRY.sub("", name.removeprefix("node:"))
    parts = [part[:1] + part[1:].split("@")[0] for part in name.split("/")]
    return "/".join(parts[: 2 if name.startswith("@") or parts[:2] == ["std", "http"] else 1])


def _of_node(path: str, name: str) -> MoreThanFiles:
    package = _package_of(name)
    if package in _SERVERS:
        return MoreThanFiles("named" if package in _SERVERS_OF_NODE else "server", f"{path} uses `{name}`, which is for a server")
    if name.startswith("node:") or package in _OF_NODE:
        return MoreThanFiles("build", f"{path} is run by Node")
    return MoreThanFiles("build", f"{path} imports `{name}`, and no import map says where it is")


def _asked_of_its_own(project: Path, path: str, address: str, kind: Kind = "server") -> Iterator[MoreThanFiles]:
    """A reason when ``address``, asked by the page or script at ``path``, is one of the site itself and no file in it."""
    address = re.split(r"[?#]", address.strip(), maxsplit=1)[0]
    fixed = address.split("${", 1)[0]
    if not fixed or _ELSEWHERE.match(address) or address in (".", "./", "/"):  # one that begins with a name is where the name says
        return
    there = _here(project, path, address) if fixed == address else "/" in fixed.lstrip("./") and _here(project, path, fixed.rsplit("/", 1)[0])
    if not there:
        yield MoreThanFiles(kind, f"{path} asks for {address}, which is no file here")


def _here(project: Path, path: str, address: str) -> Path | None:
    """The file or folder of the site at ``address``. A script's address goes from the page, and an import from the script: either will do."""
    folders = [project] if address.startswith("/") else [project, (project / path).parent]
    try:
        return next((there for folder in folders if (there := folder / address.lstrip("/")).exists()), None)
    except (OSError, ValueError):
        return None


def _mapped(maps: Iterator[str]) -> list[str]:
    """The names an import map of a page says the place of."""
    names: list[str] = []
    for text in maps:
        try:
            imports = json.loads(text).get("imports")
        except (ValueError, AttributeError, RecursionError):
            continue
        names += [str(name) for name in imports] if isinstance(imports, dict) else []
    return names


def _text(file: Path) -> str | None:
    """The file's text; None for one that cannot be read, or is too long to be read here."""
    try:
        return file.read_text(encoding="utf-8", errors="replace") if file.stat().st_size <= _MOST_READ else None
    except OSError:
        return None
