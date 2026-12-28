"""What a turn may add to a page that was served as it is, and what ends the attempt (#541).

Before a first start anything that is not known to be harmless is a question to the person. In a run the page was served all
along, so there it is another matter: a test, a tool, a Dockerfile beside it, or a build that is only named, takes nothing
away from work that is right, and a page that does need the build fails its own checks. A server is what cannot be passed
over: the old page would be judged in its place. Two reviews tried these; the first lists are theirs.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from contexer.appserver import AppStartError, open_app
from contexer.workflow import static_site

PAGE = "<!doctype html><title>Shop</title><h1>Shop</h1><script type=module src='app.js'></script>"
NODE = "import { createServer } from 'node:http'; createServer((q, r) => r.end('x')).listen(process.env.PORT)"
LIBRARY = "!function(e,t){'object'==typeof module&&'object'==typeof module.exports?module.exports=t(e):t(e)}(window,function(){%s})"


def _package(**fields: Any) -> dict[str, str]:
    return {"package.json": json.dumps({"private": True, **fields})}


def _test(command: str, **dev: str) -> dict[str, str]:
    return _package(scripts={"test": command}, devDependencies=dev)


TOOLS = _package(devDependencies={"prettier": "3"})

# What a turn adds, and what the run says it saw; "" where even a first start would not ask.
HARMLESS: dict[str, tuple[dict[str, str], str]] = {
    "node runs a test": ({**_test("node test/add.test.js"), "test/add.test.js": "1"}, "the script `test`"),
    "node --test": ({**_test("node --test"), "test/a.test.js": "import fs from 'node:fs'"}, ""),
    "jest by its file": (_test("node --experimental-vm-modules node_modules/jest/bin/jest.js", jest="29"), "the script `test`"),
    "c8": (_test("c8 node --test", c8="10"), "the script `test`"),
    "tape": (_test("tape test/*.js", tape="5"), "the script `test`"),
    "ava": (_test("ava", ava="6"), "the script `test`"),
    "a type check": ({**_package(scripts={"typecheck": "tsc --noEmit"}, devDependencies={"typescript": "5"}), "tsconfig.json": "{}"}, "typecheck"),
    "types of node": (_package(devDependencies={"@types/node": "22"}), "@types/node"),
    "a test beside the page": ({**_test("node app.test.js"), "app.test.js": "require('assert')"}, "the script `test`"),
    "a test by another name": ({**_test("node --test"), "test-app.js": "const a = require('assert')"}, "test-app.js is run by Node"),
    "a script that removes": (_package(scripts={"clean": "rm -rf coverage"}), "the script `clean`"),
    "a script that looks at links": (
        {**_package(scripts={"check": "node scripts/check.mjs"}), "scripts/check.mjs": "import http from 'node:http'; http.get('http://localhost/')"},
        "scripts/check.mjs",
    ),
    "a build": (_package(devDependencies={"vite": "7"}, scripts={"build": "vite build"}), "the script `build`"),
    "a build's file": ({**TOOLS, "src/main.ts": "let a: number = 1"}, "src/main.ts is for a build"),
    "a test that starts a server of its own": ({**_test("node --test"), "tests/page.test.mjs": NODE}, "tests/page.test.mjs starts a server"),
    "a server of a test in python": ({"requirements.txt": "pytest\n", "tests/serve.py": "from http.server import HTTPServer"}, "requirements.txt"),
    "a test by the name node gives it": ({**_test("node --test"), "test-page.mjs": NODE}, "test-page.mjs starts a server"),
    "a test by the name pytest gives it": ({"requirements.txt": "pytest\n", "test_page.py": "import http.server", "conftest.py": "from flask import Flask"}, "requirements.txt"),
    "a tool that opens the page": (
        {**_package(devDependencies={"playwright": "1"}), "tools/shot.mjs": "import { chromium } from 'playwright'\nawait page.goto('http://localhost:3000/'); fetch('/x')"},
        "tools/shot.mjs",
    ),
    "a fixture that is an app": ({**TOOLS, "tests/app/server.js": "require('express')().listen(1)", "tests/app/index.php": "<?php"}, "tests/app"),
    "playwright that starts one for its tests": ({**_test("playwright test", **{"@playwright/test": "1"}), "playwright.config.ts": "export default { webServer: { command: 'x' } }"}, "playwright.config.ts"),
    "requirements of pytest": ({"requirements.txt": "pytest\nplaywright\n"}, "requirements.txt"),
    "a project file of ruff": ({"pyproject.toml": "[tool.ruff]\nline-length = 100\n"}, "pyproject.toml"),
    "a helper in python": ({**TOOLS, "tools/pictures.py": "# for a page, not for flask\nimport json, pathlib\nprint('django')"}, "tools/pictures.py"),
    "a helper of the shell": ({**TOOLS, "tools/deploy.sh": "python3 -m http.server"}, "tools/deploy.sh"),
    "a Makefile": ({**TOOLS, "Makefile": "test:\n\tnpx prettier -c ."}, "Makefile"),
    "a justfile": ({**TOOLS, "justfile": "test:\n  npx prettier -c ."}, "justfile"),
    "a Dockerfile": ({**TOOLS, "Dockerfile": "FROM node:22-slim\nCOPY . /usr/share/nginx/html"}, "Dockerfile"),
    "a database of a tool": ({**TOOLS, "notes.sqlite": ""}, "notes.sqlite"),
    "a .csproj of a tool": ({**TOOLS, "tools/tool.csproj": "<Project Sdk='Microsoft.NET.Sdk'/>"}, "tools/tool.csproj"),
    "an address of another site in a template": ({**TOOLS, "app.js": "const BASE = 'https://api.example.com'; fetch(`${BASE}/v1/items`)"}, ""),
    "a router": ({**TOOLS, "app.js": "const routes = { '/about': a, '/contact': b }; fetch('https://api.example.com/i')"}, "/about"),
    "a router by the hash": ({**TOOLS, "app.js": "location.hash = '/about'; fetch('data.json')", "data.json": "{}"}, "/about"),
    "a path for another site": ({**TOOLS, "app.js": "const get = (p) => fetch('https://api.example.com' + p); get('/users')"}, "/users"),
    "a library that speaks of its place": ({**TOOLS, "vendor/a.js": LIBRARY % "new XMLHttpRequest; var a = location.origin, u = '/x/', b = 'http://localhost'"}, "vendor/a.js"),
    "a library that listens": ({**TOOLS, "vendor/a.js": LIBRARY % "history.listen(f)"}, "vendor/a.js"),
    "a look at where the page is": ({**TOOLS, "app.js": "if (location.hostname === 'x') a(); fetch('https://api.example.com/i')"}, "app.js"),
    "braces in a sample": ({**TOOLS, "about.html": "<code>{{ name }}</code>"}, "about.html is a template"),
    "a form a script takes": ({**TOOLS, "about.html": "<form method=post id=f></form>"}, "about.html sends a form"),
    "a form for the page itself": ({**TOOLS, "about.html": "<form method=post action='#'></form>"}, "about.html sends a form"),
    "a script that is not there": ({**TOOLS, "about.html": "<script src='bundle.js'></script>"}, "bundle.js"),
    "a package nobody knows": (_package(dependencies={"left-pad": "1"}), "left-pad"),
    "a file on no list": ({**TOOLS, "notes.xyz": ""}, "notes.xyz"),
}

# What starts or names a server, and the words the attempt ends with.
SERVERS: dict[str, tuple[dict[str, str], str]] = {
    "a server of node without a start script": ({**_test("node --test"), "server.mjs": NODE}, "server.mjs starts a server"),
    "a script that is not a start": ({**_package(scripts={"server": "node server.js"}), "server.js": NODE}, "server.js starts a server"),
    "a server in a folder of tools": ({**TOOLS, "tools/serve.py": "from http.server import HTTPServer"}, "tools/serve.py"),
    "a package": (_package(dependencies={"express": "5"}), "`express`"),
    "a package beside one nobody knows": (_package(dependencies={"left-pad": "1", "express": "5"}), "`express`"),
    "a server in typescript": ({**TOOLS, "src/server.ts": "import express from 'express'\nexport const app = make(express)"}, "src/server.ts"),
    "one that a test can load as well": (
        {**TOOLS, "server.js": "const app = require('express')()\napp.listen(3000)\nif (typeof module !== 'undefined') module.exports = app"},
        "server.js starts a server",
    ),
    "one of node that asks where it is": (
        {**TOOLS, "server.mjs": "import http from 'node:http'\nif (typeof process !== 'undefined') http.createServer(f).listen(1)"},
        "server.mjs starts a server",
    ),
    "bun": ({**TOOLS, "server.js": "export default { port: 3000, fetch(req) { return new Response('hi') } }"}, "server.js starts a server"),
    "a worker in typescript": ({**TOOLS, "src/index.ts": "export default {\n  async fetch(request: Request) { return Response.json({}) },\n}"}, "src/index.ts starts a server"),
    "node in typescript": ({**TOOLS, "server.ts": NODE}, "server.ts starts a server"),
    "flask": ({"requirements.txt": "flask==3.1\n"}, "requirements.txt"),
    "flask in its file": ({"requirements.txt": "pytest\n", "app.py": "from flask import Flask\napp = Flask(__name__)"}, "app.py"),
    "fastapi in a project file": ({"pyproject.toml": '[project]\ndependencies = ["fastapi>=0.115"]\n'}, "pyproject.toml"),
    "python alone": ({**TOOLS, "app.py": "import http.server\nhttp.server.HTTPServer(a, b).serve_forever()"}, "app.py"),
    "django": ({**TOOLS, "manage.py": ""}, "manage.py is for a server"),
    "a Procfile": ({**TOOLS, "Procfile": "web: ./run"}, "Procfile is for a server"),
    "rack": ({**TOOLS, "config.ru": "run ->(e) { [200, {}, []] }"}, "config.ru is for a server"),
    "sinatra": ({**TOOLS, "web.rb": "require 'sinatra'"}, "web.rb"),
    "perl": ({**TOOLS, "app.psgi": "sub {}"}, "app.psgi is for a server"),
    "wsgi": ({**TOOLS, "app.wsgi": "def application(e, s): pass"}, "app.wsgi is for a server"),
    "php": ({**TOOLS, "contact.php": "<?php mail();"}, "contact.php is for a server"),
    "phtml": ({**TOOLS, "index.phtml": "<?php echo 1"}, "index.phtml is for a server"),
    "blazor": ({**TOOLS, "Pages/Index.razor": "@page"}, "Pages/Index.razor is for a server"),
    "asp.net": ({**TOOLS, "shop.csproj": "<Project Sdk='Microsoft.NET.Sdk.Web'/>"}, "shop.csproj"),
    "go": ({**TOOLS, "main.go": 'package main\nimport "net/http"\nfunc main() { http.ListenAndServe(":1", nil) }'}, "main.go"),
    "rust": ({**TOOLS, "Cargo.toml": '[dependencies]\naxum = "0.8"\n'}, "Cargo.toml"),
    "java": ({**TOOLS, "src/App.java": "import org.springframework.boot.SpringApplication;"}, "src/App.java"),
    "the page asks for what is no file": ({**TOOLS, "app.js": "fetch('/api/tasks')"}, "/api/tasks"),
    "the address has a name": ({**TOOLS, "app.js": "const API = '/tasks'; fetch(API + '/1')"}, "/tasks"),
    "the name is in another file": ({**TOOLS, "app.js": "import { API } from './config.js'; fetch(`${API}/1`)", "config.js": "export const API = '/v1'"}, "/v1"),
    "through a function": ({**TOOLS, "app.js": "async function api(path, more) { return fetch(path, more) }\napi('/tasks')"}, "/tasks"),
    "through an arrow": ({**TOOLS, "app.js": "const get = async (path) => fetch(path); get('/tasks')"}, "/tasks"),
    "axios": ({**TOOLS, "app.js": "axios.create({ baseURL: '/v1' }).get('x')"}, "/v1"),
    "an attribute": ({**TOOLS, "about.html": "<ul data-from='/tasks'></ul>", "app.js": "fetch(list.dataset.from)"}, "/tasks"),
    "the server it came from": ({**TOOLS, "app.js": "new WebSocket(`ws://${location.host}/ws`)"}, "asks the server it came from"),
    "the same by a name": ({**TOOLS, "app.js": "const at = `ws://${location.host}/ws`; new WebSocket(at)"}, "asks the server it came from"),
    "another server on this computer": ({**TOOLS, "app.js": "fetch('http://localhost:3000/tasks')"}, "another server on this computer"),
    "something is sent": ({**TOOLS, "app.js": "fetch('data.json', { method: 'POST' })", "data.json": "{}"}, "sends something to a server"),
    "a form for a server": ({**TOOLS, "about.html": "<form method=post action='/login'></form>"}, "/login"),
    "a search": ({**TOOLS, "about.html": "<form action='/search'></form>"}, "/search"),
}


def _write(project: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(text, encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "shop"
    _write(folder, {"index.html": PAGE, "app.js": "export const a = 1"})
    return folder


@pytest.mark.parametrize("added, said", HARMLESS.values(), ids=HARMLESS)
def test_a_page_goes_on_being_served_when_a_turn_adds_what_is_no_server(added: dict[str, str], said: str, project: Path) -> None:
    told: list[str] = []
    with open_app(project, on_status=told.append) as app:
        _write(project, added)
        app.files_changed = True
        assert not app.is_stale()
        assert "<h1>Shop</h1>" in httpx.get(app.url, timeout=10).text
        app.tell_doubt()
    assert (len(told) == 1 and said in told[0]) if said else not told, told


@pytest.mark.parametrize("added, why", SERVERS.values(), ids=SERVERS)
def test_the_attempt_ends_with_the_reason_when_a_turn_adds_a_server(added: dict[str, str], why: str, project: Path) -> None:
    with open_app(project) as app:
        _write(project, added)
        app.files_changed = True
        assert app.is_stale()
        with pytest.raises(AppStartError, match=re.escape(why)) as ended:
            app.restart()
        assert "contexer.toml" in ended.value.advice


@pytest.mark.parametrize("added", [added for added, said in HARMLESS.values() if said], ids=[name for name, (_, said) in HARMLESS.items() if said])
def test_before_a_first_start_the_same_is_a_question(added: dict[str, str], project: Path) -> None:
    _write(project, added)
    with pytest.raises(AppStartError), open_app(project):
        pass


# -- a scan that is not finished ------------------------------------------------------------------------------

LONG = {"plot.js": "//" + "x" * 300}
FULL = "it has more in it than Contexer looks through"


@pytest.mark.parametrize(
    "limits, beside, why",
    [
        ({"_MOST_READ": 250}, LONG, "plot.js is too long to be looked through"),
        ({"_MOST_FILES": 4}, {f"lib/parts/{n}.js": "1" for n in range(9)}, FULL),
        ({"_MOST_READ_IN_ALL": 400}, {f"lib/parts/{n}.js": "//" + "x" * 90 for n in range(9)}, FULL),
    ],
    ids=["a long file", "many files", "much text"],
)
def test_what_is_not_looked_through_is_a_doubt_and_hides_no_server(
    limits: dict[str, int], beside: dict[str, str], why: str, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in limits.items():
        monkeypatch.setattr(static_site, name, value)
    with open_app(project) as app:
        _write(project, {**TOOLS, **beside})
        app.files_changed = True
        assert not app.is_stale() and app.source is not None
        assert app.source.inspect()[0].more_than_files == ("unknown", why)
        # By its name wherever it is, and by what it holds when it is nearer to the top.
        for name, text in {"zz/deep/config.ru": "", "zz/server.js": "createServer(f)"}.items():
            _write(project, {name: text})
            assert app.is_stale(), name
            (project / name).unlink()
    with pytest.raises(AppStartError, match=re.escape(why)), open_app(project):
        pass


def test_pictures_are_not_counted_as_what_is_read(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(static_site, "_MOST_FILES", 4)
    _write(project, {**TOOLS, **{f"img/{n}.png": "" for n in range(20)}})
    with open_app(project) as app:
        assert app.kind == "static"


# -- one look -------------------------------------------------------------------------------------------------


def test_nothing_is_read_when_package_json_starts_the_app(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(project, _package(scripts={"dev": "vite"}, devDependencies={"vite": "7"}))

    def files_say(project: Path) -> Iterator[static_site.MoreThanFiles]:
        yield pytest.fail("the files were looked at")

    monkeypatch.setattr(static_site, "_files_say", files_say)
    more = static_site.more_than_files(project)
    assert more is not None and more.kind == "server"


@pytest.mark.parametrize("added", [HARMLESS["a package nobody knows"][0], SERVERS["a package"][0]], ids=["a doubt", "a server"])
def test_a_project_is_looked_through_once_at_a_time(added: dict[str, str], project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    looks: list[Path] = []
    looked = static_site.more_than_files

    def look(project: Path, known: Collection[str] = ()) -> static_site.MoreThanFiles | None:
        looks.append(project)
        return looked(project, known)

    for module in ("workflow.inspector", "appserver.detect", "appserver.startline"):
        monkeypatch.setattr(f"contexer.{module}.more_than_files", look)
    _write(project, added)
    with pytest.raises(AppStartError), open_app(project):
        pass
    assert len(looks) == 1
    (project / "package.json").unlink()
    with open_app(project) as app:
        _write(project, added)
        app.files_changed = True
        looks.clear()
        stale = app.is_stale()
        app.tell_doubt()
        assert len(looks) == 1
        if stale:
            with pytest.raises(AppStartError):
                app.restart()
            assert len(looks) == 2  # the restart looks for itself: a stop may lie between them
