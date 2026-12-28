"""What projects look like that have an index.html and a package.json, and whether their files may be served as they are (#541).

A review of the first version tried these 67 and found that it served twenty-five of them wrongly: the files were a list of what is
known to need a server, and a page is not only its files. A wrong yes serves the wrong app and every check judges that one, so
there is none. A wrong no costs the person one line in contexer.toml; those there are, are marked.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from contexer.appserver.detect import StartPlanError, plan_start
from contexer.workflow.inspector import RepositoryInspector

STATIC, ASKED = "its files are served", "the person is asked"
WRONG_NO = "asked, though the files would do"
PAGE = "<!doctype html><title>T</title><h1>Hi</h1><script src='app.js'></script>"


def _package(**named: Any) -> str:
    return json.dumps({"name": "x", "private": True, **named})


PRETTIER = _package(devDependencies={"prettier": "^3"}, scripts={"format": "prettier --write ."})
ESLINT = _package(devDependencies={"eslint": "^9", "@eslint/js": "^9", "globals": "^15"}, scripts={"lint": "eslint ."})

# The name, what is right, the files, and the folder that is the project where that is not the top.
SHAPES: list[tuple[Any, ...]] = [
    ("prettier only", STATIC, {"index.html": PAGE, "app.js": "let a=1", "package.json": PRETTIER}),
    ("eslint + globals + eslint.config.js", STATIC, {"index.html": PAGE, "app.js": "let a=1", "package.json": ESLINT, "eslint.config.js": "export default []"}),
    ("npm init -y default (test: echo && exit 1)", STATIC, {"index.html": PAGE, "app.js": "1", "package.json": '{"name": "x", "version": "1.0.0", "main": "index.js", "scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}'}),
    ("empty package.json {}", STATIC, {"index.html": PAGE, "app.js": "1", "package.json": '{}'}),
    ("jest + jsdom", STATIC, {"index.html": PAGE, "app.js": "1", "package.json": _package(scripts={"test": "jest"}, devDependencies={"jest": "29", "jsdom": "24"}), "tests/a.test.js": "test('a',()=>{})"}),
    ("playwright test, config without webServer", STATIC, {"index.html": PAGE, "app.js": "1", "package.json": _package(scripts={"test": "playwright test"}, devDependencies={"@playwright/test": "1"}), "playwright.config.js": "module.exports={use:{baseURL:'http://x'}}"}),
    ("playwright.config.js with webServer", ASKED, {"index.html": PAGE, "app.js": "1", "package.json": _package(scripts={"test": "playwright test"}, devDependencies={"@playwright/test": "1"}), "playwright.config.js": "module.exports={webServer:{command:'node s.js'}}"}),
    ("husky + lint-staged + prettier", STATIC, {"index.html": PAGE, "app.js": "1", "package.json": _package(scripts={"prepare": "husky", "lint": "npm run eslint", "eslint": "eslint ."}, devDependencies={"husky": "9", "lint-staged": "15", "prettier": "3", "eslint": "9"})}),
    ("importmap CDN, type module", STATIC, {"index.html": "<script type=importmap>{\"imports\":{\"vue\":\"https://unpkg.com/vue\"}}</script><script type=module src=app.js></script>", "app.js": "import {createApp} from 'vue'", "package.json": _package(type="module", devDependencies={"prettier": "3"})}),
    ("bare imports, dep listed", ASKED, {"index.html": "<script type=module src=app.js></script>", "app.js": "import confetti from 'canvas-confetti'", "package.json": _package(type="module", dependencies={"canvas-confetti": "1"})}),
    ("bare imports, NOT listed (vite by npx)", ASKED, {"index.html": "<script type=module src=/src/main.js></script>", "src/main.js": "import './style.css'\nimport { h } from 'preact'", "src/style.css": "", "package.json": ESLINT}),
    ("import css in js (vite global), eslint only", ASKED, {"index.html": "<script type=module src=/src/main.js></script>", "src/main.js": "import './style.css'", "src/style.css": "", "package.json": PRETTIER}),
    ("CDN React, text/babel inline", STATIC, {"index.html": "<script src=https://unpkg.com/react></script><script type=text/babel>const A=()=><p>Hi</p></script>", "package.json": PRETTIER}),
    ("CDN React, src=app.jsx text/babel", WRONG_NO, {"index.html": "<script type=text/babel src=app.jsx></script>", "app.jsx": "const A=()=><p/>", "package.json": PRETTIER}),
    ("vite", ASKED, {"index.html": PAGE, "package.json": _package(scripts={"dev": "vite"}, devDependencies={"vite": "5"})}),
    ("TypeScript source", ASKED, {"index.html": PAGE, "src/main.ts": "let a:number=1", "package.json": PRETTIER}),
    ("tsc built, js committed, .d.ts only", WRONG_NO, {"index.html": PAGE, "app.js": "1", "types.d.ts": "", "package.json": PRETTIER}),
    ("tsconfig checkJs only", STATIC, {"index.html": PAGE, "app.js": "1", "tsconfig.json": "{}", "package.json": PRETTIER}),
    ("express server.js", ASKED, {"index.html": PAGE, "server.js": "const app=require('express')();app.listen(3000)", "package.json": _package(dependencies={"express": "4"})}),
    ("node http server.js no deps", ASKED, {"index.html": PAGE, "server.js": "const {createServer}=require('node:http')", "package.json": PRETTIER}),
    ("server named app.mjs, import http", ASKED, {"index.html": PAGE, "app.mjs": "import http from 'http'\nhttp.createServer(f).listen(1)", "package.json": PRETTIER}),
    ("backend/ folder python", ASKED, {"index.html": PAGE, "app.js": "fetch('/api')", "backend/main.py": "", "package.json": PRETTIER}),
    ("backend sibling: web/ is the project, ../server/server.js, page calls /api", ASKED, {"web/index.html": PAGE, "web/app.js": "fetch('/api/tasks').then(r=>r.json())", "web/package.json": PRETTIER, "server/server.js": "require('http').createServer()", "package.json": _package(scripts={"dev": "node server/server.js"})}, "web"),
    ("page calls /api/tasks, no server anywhere", ASKED, {"index.html": PAGE, "app.js": "fetch('/api/tasks').then(r=>r.json())", "package.json": ESLINT}),
    ("form posts to /login on its own origin", ASKED, {"index.html": "<form method=post action=/login><input name=u></form>", "package.json": PRETTIER}),
    ("php contact form", ASKED, {"index.html": PAGE, "contact.php": "<?php", "package.json": PRETTIER}),
    ("php in public/", ASKED, {"index.html": PAGE, "public/index.php": "<?php", "package.json": PRETTIER}),
    ("nginx.conf proxying /api", ASKED, {"index.html": PAGE, "app.js": "1", "nginx.conf": "location /api { proxy_pass http://b:3000; }", "package.json": PRETTIER}),
    ("Caddyfile", ASKED, {"index.html": PAGE, "app.js": "1", "Caddyfile": "reverse_proxy /api/* b:3000", "package.json": PRETTIER}),
    (".htaccess SPA rewrite", ASKED, {"index.html": PAGE, "app.js": "history.pushState({},'','/a')", ".htaccess": "RewriteRule . /index.html [L]", "package.json": PRETTIER}),
    ("_redirects SPA/proxy (netlify)", ASKED, {"index.html": PAGE, "app.js": "1", "_redirects": "/api/* https://b.example/:splat 200", "package.json": PRETTIER}),
    ("staticwebapp.config.json (Azure)", ASKED, {"index.html": PAGE, "app.js": "1", "staticwebapp.config.json": "{\"navigationFallback\":{\"rewrite\":\"/index.html\"}}", "package.json": PRETTIER}),
    ("web.config (IIS)", ASKED, {"index.html": PAGE, "app.js": "1", "web.config": "<configuration/>", "package.json": PRETTIER}),
    ("service worker + manifest", STATIC, {"index.html": PAGE, "sw.js": "self.addEventListener('fetch',e=>e.respondWith(caches.match(e.request)))", "manifest.json": "{}", "app.js": "navigator.serviceWorker.register('sw.js')", "package.json": PRETTIER}),
    ("monorepo root with landing page, packages/", ASKED, {"index.html": PAGE, "packages/web/package.json": _package(scripts={"dev": "vite"}), "package.json": PRETTIER}),
    ("workspaces root", ASKED, {"index.html": PAGE, "package.json": _package(workspaces=["packages/*"], devDependencies={"prettier": "3"})}),
    ("member of a workspace run from the root (vite apps/site)", ASKED, {"package.json": _package(workspaces=["apps/*"], scripts={"dev": "vite apps/site"}, devDependencies={"vite": "5", "react": "18"}), "apps/site/package.json": ESLINT, "apps/site/index.html": "<script type=module src=/main.js></script>", "apps/site/main.js": "import {render} from 'react-dom'"}, "apps/site"),
    ("dist/index.html built, source index.html, build script", ASKED, {"index.html": "<script type=module src=/src/main.js></script>", "src/main.js": "1", "dist/index.html": PAGE, "package.json": _package(scripts={"build": "node build.js"})}),
    ("out/index.html (a build output) next to source", ASKED, {"index.html": "<script type=module src=/src/main.js></script>", "src/main.js": "import a from './a.vue'", "src/a.vue": "", "out/index.html": PAGE, "package.json": PRETTIER}),
    ("project IS a build output folder w/o package.json", STATIC, {"dist/index.html": PAGE, "dist/app.js": "1", "package.json": _package(scripts={"build": "vite build"})}, "dist"),
    ("build.js concat, not in scripts", ASKED, {"index.html": "<script src=dist/bundle.js></script>", "build.js": "const fs=require('fs');fs.writeFileSync('dist/bundle.js','')", "src/a.js": "1", "package.json": PRETTIER}),
    ("build.sh with esbuild binary", ASKED, {"index.html": "<script src=dist/bundle.js></script>", "build.sh": "esbuild src/a.js --bundle --outfile=dist/bundle.js", "src/a.js": "import x from './b.js'", "package.json": PRETTIER}),
    ("go server without go.mod", ASKED, {"index.html": PAGE, "main.go": "package main", "package.json": PRETTIER}),
    ("C++ server (main.cpp, CMakeLists.txt)", ASKED, {"index.html": PAGE, "main.cpp": "crow::SimpleApp app;", "CMakeLists.txt": "", "package.json": PRETTIER}),
    ("Lua / OpenResty (app.lua)", ASKED, {"index.html": PAGE, "app.lua": "ngx.say(1)", "package.json": PRETTIER}),
    ("Clojure project.clj src/core.clj", ASKED, {"index.html": PAGE, "project.clj": "", "src/core.clj": "", "package.json": PRETTIER}),
    ("Scala build.sbt", ASKED, {"index.html": PAGE, "build.sbt": "", "app/Main.scala": "", "package.json": PRETTIER}),
    ("Dart / Flutter web", ASKED, {"index.html": PAGE, "lib/main.dart": "", "pubspec.yaml": "", "package.json": PRETTIER}),
    ("Go templates .tmpl / .gohtml", ASKED, {"index.html": "<h1>{{ .Title }}</h1>", "index.gohtml": "", "package.json": PRETTIER}),
    ("JSP / Tomcat WEB-INF/web.xml", ASKED, {"index.html": PAGE, "WEB-INF/web.xml": "", "a.jsp": "", "package.json": PRETTIER}),
    ("Jekyll front matter, no _config.yml", ASKED, {"index.html": "---\nlayout: default\n---\n<h1>{{ site.title }}</h1>", "_layouts/default.html": "{{ content }}", "package.json": PRETTIER}),
    ("SSI includes", ASKED, {"index.html": "<!--#include virtual='head.html' --><h1>a</h1>", "package.json": PRETTIER}),
    ("json-server db.json, page calls localhost:3000", ASKED, {"index.html": PAGE, "app.js": "fetch('http://localhost:3000/tasks')", "db.json": "{\"tasks\":[]}", "package.json": PRETTIER}),
    ("json-server as dependency", ASKED, {"index.html": PAGE, "app.js": "1", "db.json": "{}", "package.json": _package(devDependencies={"json-server": "0.17"})}),
    ("tailwind CLI", ASKED, {"index.html": PAGE, "input.css": "@import 'tailwindcss'", "package.json": _package(devDependencies={"tailwindcss": "4"})}),
    ("sass", ASKED, {"index.html": PAGE, "a.scss": "", "package.json": PRETTIER}),
    ("dockerfile nginx static", ASKED, {"index.html": PAGE, "Dockerfile": "FROM nginx", "package.json": PRETTIER}),
    ("NODE_ENV=test jest / cross-env", STATIC, {"index.html": PAGE, "app.js": "1", "package.json": _package(scripts={"test": "NODE_ENV=test jest"}, devDependencies={"jest": "29"})}),
    ("js/api/client.js browser folder named api", STATIC, {"index.html": PAGE, "app.js": "1", "js/api/client.js": "export const a=1", "package.json": PRETTIER}),
    ("vendored three.module.js 1.2 MB", STATIC, {"index.html": PAGE, "app.js": "1", "vendor/three.module.js": '//x' * 400000, "package.json": PRETTIER}),
    ("biome", STATIC, {"index.html": PAGE, "app.js": "1", "package.json": _package(scripts={"check": "biome check ."}, devDependencies={"@biomejs/biome": "1"})}),
    ("prettier in docs with vitest.config.ts", STATIC, {"index.html": PAGE, "app.js": "1", "vitest.config.ts": "export default {}", "package.json": _package(scripts={"test": "vitest"}, devDependencies={"vitest": "1"})}),
    ("start script: live-server", ASKED, {"index.html": PAGE, "package.json": _package(scripts={"start": "live-server"}, devDependencies={"live-server": "1"})}),
    ("tests/fixtures/server.py beside a page", WRONG_NO, {"index.html": PAGE, "tests/serve.py": "", "package.json": PRETTIER}),
    ("deno/hono: main.js with Deno.serve", ASKED, {"index.html": PAGE, "main.js": "Deno.serve(()=>new Response('x'))", "package.json": PRETTIER}),
    ("server.js handing to a framework via dynamic import", ASKED, {"index.html": PAGE, "server.js": "import {serve} from 'srvx'\nserve({fetch(){return new Response('x')}})", "package.json": PRETTIER}),
    ("node server over net.Server var", ASKED, {"index.html": PAGE, "server.js": "import s from './lib.js'; s.start(process.env.PORT)", "lib.js": "import * as h from 'node:http2'; export default {start(p){h.createSecureServer().listen(p)}}", "package.json": PRETTIER}),
]


def _write(folder: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _is_static(project: Path) -> bool:
    return RepositoryInspector().inspect(project).is_static_site


@pytest.mark.parametrize("name, right, files, inside", [(*shape, ".")[:4] for shape in SHAPES], ids=[shape[0] for shape in SHAPES])
def test_a_project_is_served_as_files_only_when_that_is_the_app(name: str, right: str, files: dict[str, str], inside: str, tmp_path: Path) -> None:
    _write(tmp_path, files)
    assert _is_static(tmp_path / inside) == (right == STATIC), name


def test_every_shape_the_review_tried_is_here() -> None:
    assert len(SHAPES) == 67 and [shape[1] for shape in SHAPES].count(WRONG_NO) == 3


# -- what a page or a script asks for, and where the rules end ------------------------------------------------


@pytest.mark.parametrize(
    "files, right",
    [
        # An address that is put together somewhere else.
        ({"app.js": "const API = '/api/tasks'; fetch(API).then(r => r.json())"}, ASKED),
        ({"app.js": "import { API } from './config.js'; fetch(API + 'tasks')", "config.js": "export const API = '/v1/'"}, ASKED),
        ({"app.js": "fetch(`${location.origin}/tasks`)"}, ASKED),
        ({"app.js": "fetch(`/tasks/${id}`)"}, ASKED),
        ({"app.js": "axios.get('/tasks')"}, ASKED),
        ({"app.js": "const r = new XMLHttpRequest(); r.open('GET', '/tasks')"}, ASKED),
        ({"app.js": "new EventSource('events')"}, ASKED),
        ({"app.js": "new WebSocket('ws://127.0.0.1:9000')"}, ASKED),
        ({"app.js": "fetch('data.json', { method: 'POST' })", "data.json": "{}"}, ASKED),
        ({"about.html": "<form action='/search'><input name=q></form>"}, ASKED),
        ({"about.html": "<form method='post'><input name=q></form>"}, ASKED),
        ({"about.html": "<button hx-post='/like'>Like</button>"}, ASKED),
        ({"about.html": "<ul data-from='/tasks'></ul>", "app.js": "fetch(list.dataset.from)"}, ASKED),
        ({"about.html": "<script>fetch('/api/tasks')</script>"}, ASKED),
        # What the page itself loads, and what only a build makes of it.
        ({"about.html": "<script src='bundle.js'></script>"}, ASKED),
        ({"about.html": "<script src='/assets/app.js?v=2'></script>", "public/assets/app.js": "1"}, ASKED),
        ({"about.html": "<link rel=stylesheet href='site.css'>"}, ASKED),
        ({"about.html": "<link href='site.css' rel='preload stylesheet'>", "site.css": "@tailwind base;"}, ASKED),
        ({"about.html": "<link rel=stylesheet href=site.css>", "site.css": ".a { @apply p-4 }"}, ASKED),
        ({"about.html": "<link rel=stylesheet href=site.css>", "site.css": "@import 'tailwindcss';"}, ASKED),
        ({"app.js": "const API = import.meta.env.VITE_API"}, ASKED),
        ({"docs/about.html": "<link rel=stylesheet href='site.css'><script src='../app.js'></script>", "docs/site.css": "h1 { color: red }"}, STATIC),
        ({"about.html": "<!-- <script src='old.js'></script> --><link rel=icon href=x.ico><script src='//cdn.example.com/a.js'></script><script data-src='x.js'></script>"}, STATIC),
        ({"about.html": "<script src='my%20app.js'></script>", "my app.js": "1"}, STATIC),
        ({"tests/page.html": "<script src='gone.js'></script>"}, STATIC),
        # What is there is no reason to ask, nor is what another site answers.
        ({"app.js": "fetch('data.json'); fetch('./data.json?v=2'); fetch('/data.json')", "data.json": "{}"}, STATIC),
        ({"app.js": "fetch(`data/${name}.json`)", "data/one.json": "{}"}, STATIC),
        ({"app.js": "const BASE = 'https://api.example.com'; fetch(BASE + '/tasks', { method: 'POST' })"}, STATIC),
        ({"app.js": "fetch('https://api.example.com/tasks')"}, STATIC),
        ({"app.js": "const BASE = 'https://api.example.com'; fetch(`${BASE}/tasks`, { method: 'POST' })"}, STATIC),
        ({"about.html": "<form action='https://forms.example.com/x' method=post></form><form id=add><button data-action='delete'>x</button></form>"}, STATIC),
        ({"app.js": "if (link.startsWith('http')) open(link); go('/about')"}, STATIC),
        # Imports.
        ({"app.js": "import { a } from './lib/a.js'; import('/lib/a.js')", "lib/a.js": "export const a = 1"}, STATIC),
        ({"app.js": "import { a } from './lib/a'", "lib/a.js": "export const a = 1"}, ASKED),
        ({"app.js": "import data from './data.json' with { type: 'json' }", "data.json": "{}"}, STATIC),
        ({"app.js": "import data from './data.json'", "data.json": "{}"}, ASKED),
        ({"app.js": "export { h } from 'preact'"}, ASKED),
        ({"about.html": "<script type=module>import { h } from 'preact'</script>"}, ASKED),
        ({"about.html": "<script src='dist/app.js'></script>"}, ASKED),
        ({"tests/page.spec.ts": "import { test } from '@playwright/test'; test('x', async ({ page }) => page.goto('/'))"}, STATIC),
        ({"tests/page.test.js": "import { createServer } from 'node:http'; createServer(f).listen(0)"}, ASKED),
        # A server of Bun, Deno or a worker is an object with a `fetch` that answers. The page's own may have one that asks.
        ({"server.js": "export default { port: 3000, fetch(req) { return new Response('hi') } }"}, ASKED),
        ({"src/worker.js": "export default {\n  async fetch(request, env, ctx) {\n    return Response.json({ a: 1 })\n  },\n}"}, ASKED),
        ({"server.mjs": "const app = { hostname: '0.0.0.0', fetch: (req) => new Response('hi') }\nexport default app"}, ASKED),
        ({"store.js": "export default { items: [], fetch(id) { return this.items.find(item => item.id === id) } }"}, STATIC),
        ({"stand-in.js": "export default (url) => new Response('made up')"}, STATIC),
        ({"sw.js": "self.addEventListener('fetch', (event) => event.respondWith(new Response('offline')))"}, STATIC),
        # Braces are a template's, unless the page loads what fills them in.
        ({"about.html": "<h1>{{ title }}</h1>"}, ASKED),
        ({"about.html": "<script src='https://unpkg.com/vue@3'></script><div id=app>{{ title }}</div>"}, STATIC),
        # What a repository keeps, and what is on no list.
        ({"LICENSE": "", "README.md": "", ".gitignore": "", ".github/workflows/ci.yml": "", ".vscode/settings.json": "{}", "contexer.toml": "", "yarn.lock": ""}, STATIC),
        ({"notes.xyz": ""}, ASKED),
        ({".vitepress/config.js": ""}, ASKED),
        ({"api/hello.js": "export default () => {}"}, ASKED),
        # A `.env` with the key of Contexer's own model says nothing of the app; any other name does.
        ({".env": "AZURE_OPENAI_API_KEY=made-up\n# a comment\nCONTEXER_TEST_PASSWORD=made-up\n"}, STATIC),
        ({".env": "DATABASE_URL=made-up\n"}, ASKED),
        # Names of a server, each beside a page that would do without it.
        *(({name: ""}, ASKED) for name in ("config.ru", "app.psgi", "app.wsgi", "shop.csproj", "Index.razor", "index.phtml", "justfile", "Procfile", "a.vb")),
    ],
)
def test_what_a_file_says_counts_and_not_only_its_name(files: dict[str, str], right: str, tmp_path: Path) -> None:
    _write(tmp_path, {"index.html": PAGE, "app.js": "let a = 1", "package.json": PRETTIER, **files})
    assert _is_static(tmp_path) == (right == STATIC)


LONG = {
    "imports": {"app.js": "// " + "import x export y " * 8000},
    "tags left open": {"about.html": "".join(tag * 20_000 for tag in ("<script>", "<link ", "<form ", "<!-- "))},
    "names of attributes": {"app.js": "fetch(x)", "about.html": "data-a-" * 40_000},
    "calls": {"app.js": "fetch(" * 40_000},
    "addresses": {"app.js": "fetch(x);" + "a + '/b/c';" * 30_000},
}


@pytest.mark.parametrize("above", [False, True], ids=["of the project", "of the folder above"])
def test_a_package_json_that_is_nested_without_end_is_one_that_cannot_be_read(above: bool, tmp_path: Path) -> None:
    """Python gives up on it with another error than on a text that is no JSON, and that one ended the command."""
    project = tmp_path / "web"
    _write(tmp_path, {".git/HEAD": "", "web/index.html": PAGE, "web/app.js": "1", "web/package.json": PRETTIER})
    ((tmp_path if above else project) / "package.json").write_text("[" * 100_000, encoding="utf-8")
    assert _is_static(project) == above
    if not above:
        with pytest.raises(StartPlanError, match="package.json"):
            plan_start(project)


@pytest.mark.parametrize("files", LONG.values(), ids=LONG)
def test_a_long_text_does_not_hold_the_start_up(files: dict[str, str], tmp_path: Path) -> None:
    _write(tmp_path, {"index.html": PAGE, "app.js": "1", "package.json": PRETTIER, **files})
    began = time.process_time()
    assert _is_static(tmp_path)
    assert time.process_time() - began < 3


@pytest.mark.parametrize("named_in", ["package.json", "pnpm-workspace.yaml"])
def test_a_folder_that_a_workspace_above_lists_is_not_served_by_itself(named_in: str, tmp_path: Path) -> None:
    _write(tmp_path, {"site/index.html": PAGE, "site/app.js": "1", "site/package.json": PRETTIER, ".git/HEAD": "", "package.json": "{}"})
    assert _is_static(tmp_path / "site")
    listed = {"package.json": '{"workspaces": ["site"], "scripts": {"dev": "vite site"}}', "pnpm-workspace.yaml": "packages:\n  - site\n"}
    (tmp_path / named_in).write_text(listed[named_in], encoding="utf-8")
    assert not _is_static(tmp_path / "site")
