"""A folder with an index.html and no package.json is its page, unless a file beside it serves (#559).

Served without its server, a right app fails its checks, and the coding agent is sent to repair code that is right. The
other way round, a page with a script that builds a picture has to start without a question, as it always did: only a file
that is a server's counts here, and not what the page asks for or what a name sounds like.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

from contexer.appserver import AppStartError, open_app
from contexer.workflow.inspector import RepositoryInspector

PAGE = "<!doctype html><title>Shop</title><h1>Shop</h1><script type=module src='app.js'></script>"
GO = 'package main\nimport "net/http"\nfunc main() { http.ListenAndServe(":8080", nil) }'
PYTHON = "from http.server import BaseHTTPRequestHandler, HTTPServer\n\nclass Api(BaseHTTPRequestHandler):\n    def do_GET(self): ...\n\nHTTPServer(('127.0.0.1', 8000), Api).serve_forever()\n"
NODE = "const http = require('http')\nhttp.createServer((q, r) => r.end('x')).listen(4000)"
# Hands out the files of the folder and nothing else, which is what Contexer does too.
A_LOOK = "import http.server\n\nclass Fresh(http.server.SimpleHTTPRequestHandler):\n    def end_headers(self): ...\n\nhttp.server.HTTPServer(('', 8000), Fresh).serve_forever()\n"

FILES_OF_NODE = "import http from 'node:http'\nimport fs from 'node:fs'\nhttp.createServer((q, r) => fs.readFile('.' + q.url, (e, d) => r.end(d))).listen(8000)"

# The file, what the message says of it, and the example it gives.
SERVERS: dict[str, tuple[dict[str, str], str, str]] = {
    "go": ({"main.go": GO}, "main.go has `ListenAndServe`", "go run ."),
    "go further down": ({"cmd/web/main.go": GO}, "cmd/web/main.go has `ListenAndServe`", "start ="),
    "php": ({"api.php": "<?php echo json_encode([]);"}, "api.php is for a server", "php -S"),
    "python": ({"server.py": PYTHON}, "server.py has `", "server.py"),
    "flask in one file": ({"app.py": "from flask import Flask\napp = Flask(__name__)"}, "app.py has `", "flask --app app run"),
    "files, and an answer of its own": ({"serve.py": A_LOOK.replace("end_headers(self)", "do_POST(self)")}, "serve.py has `", "serve.py"),
    "ruby": ({"app.rb": "require 'sinatra'"}, "app.rb has `sinatra`", "ruby app.rb"),
    "node": ({"server.js": NODE}, "server.js starts a server", "node server.js"),
    "node by import": ({"server.mjs": "import express from 'express'\nconst app = express()\napp.listen(3000)"}, "server.mjs starts a server", "node server.mjs"),
    "bun": ({"server.js": "Bun.serve({ fetch: () => new Response('x') })"}, "server.js starts a server", "server.js"),
    "a chat": ({"server.js": "const { WebSocketServer } = require('ws')\nnew WebSocketServer({ port: 8080 })"}, "server.js uses `ws`", "node server.js"),
    "a server in a folder": ({"server/index.js": "import { WebSocketServer } from 'ws'\nnew WebSocketServer({ port: 8080 })", "server/package.json": "{}"}, "server/index.js uses `ws`", "start ="),
    "hono": ({"server.mjs": "import { serve } from '@hono/node-server'\nserve({ fetch: app.fetch, port: 3000 })"}, "server.mjs uses `@hono/node-server`", "node server.mjs"),
    "deno": ({"server.ts": "import { Application } from 'https://deno.land/x/oak@v12/mod.ts'\nawait new Application().listen({ port: 8000 })"}, "server.ts starts a server", "start ="),
    "deno, by a registry": ({"server.ts": "import express from 'npm:express@4'\nexpress().listen(8000)"}, "server.ts starts a server", "start ="),
    "python sockets": ({"server.py": "import websockets\nasync def main():\n    async with websockets.serve(echo, '', 8765): ..."}, "server.py has `websockets.serve`", "server.py"),
    "cgi": ({"cgi-bin/form.py": "#!/usr/bin/env python3\nimport cgi"}, "cgi-bin/form.py has `import cgi`", "start ="),
    "a function of a host": ({"api/hello.js": "export default function handler(req, res) { res.json({}) }"}, "api/hello.js answers requests", "start ="),
    "node, files and an answer of its own": ({"serve.mjs": FILES_OF_NODE.replace("fs.readFile", "if (q.method === 'POST') save(q); else fs.readFile")}, "serve.mjs starts a server", "node serve.mjs"),
    "a count beside the files": ({"serve.mjs": FILES_OF_NODE.replace("fs.readFile", "q.url === '/count' ? r.end(String(++n)) : fs.readFile")}, "serve.mjs starts a server", "node serve.mjs"),
    "a page that is filled in": ({"serve.mjs": FILES_OF_NODE.replace("r.end(d)", "r.end(String(d).replace('{{visits}}', ++n))")}, "serve.mjs starts a server", "node serve.mjs"),
    "notes that are kept": ({"serve.mjs": FILES_OF_NODE.replace("fs.readFile", "q.url.startsWith('/add') ? add(q) : fs.readFile")}, "serve.mjs starts a server", "node serve.mjs"),
    "express and a module": (
        {"server.js": "const express = require('express')\nconst app = express()\napp.use(express.static('.'))\napp.use('/notes', require('./notes'))\napp.listen(3000)"},
        "server.js starts a server",
        "node server.js",
    ),
    "a chat on socket.io": (
        {"server.js": "const app = require('express')()\nconst server = require('http').createServer(app)\nrequire('socket.io')(server)\napp.use(express.static('.'))\nserver.listen(3000)"},
        "server.js starts a server",
        "node server.js",
    ),
    "go, files and a socket": (
        {"main.go": 'package main\nfunc main() {\n http.Handle("/", http.FileServer(http.Dir(".")))\n http.Handle("/ws", echo)\n http.ListenAndServe(":80", nil)\n}'},
        "main.go has `http.Handle`",
        "go run .",
    ),
    **{
        name: ({"serve.mjs": text}, "serve.mjs starts a server", "node serve.mjs")
        for name, text in {
            # An address of the page's own shows the page there, and nothing on a server of files.
            "the page for every address": FILES_OF_NODE.replace("fs.readFile('.' + q.url", "fs.readFile(fs.existsSync('.' + q.url) ? '.' + q.url : 'index.html'"),
            "the page where a file is missing": FILES_OF_NODE.replace("r.end(d)", "e ? fs.createReadStream('index.html').pipe(r) : r.end(d)"),
            "answers in a table": "const routes = { '/count': (r) => r.end(`${++n}`) }\n" + FILES_OF_NODE.replace("fs.readFile", "routes[q.url] ? routes[q.url](r) : fs.readFile"),
            "an address by its form": FILES_OF_NODE.replace("fs.readFile", "/^.count/.test(q.url) ? r.end(`${++n}`) : fs.readFile"),
            "an address by its end": FILES_OF_NODE.replace("fs.readFile", "q.url.endsWith('count') ? r.end(`${++n}`) : fs.readFile"),
            "what is sent, by another name": FILES_OF_NODE.replace("fs.readFile", "{ const { method } = q; if (method === 'POST') keep(q); fs.readFile").replace("r.end(d))", "r.end(d)) }"),
            "a password for the page": FILES_OF_NODE.replace("fs.readFile", "!q.headers.authorization ? r.writeHead(401).end() : fs.readFile"),
            "what a page with threads needs": FILES_OF_NODE.replace("fs.readFile", "r.setHeader('Cross-Origin-Embedder-Policy', 'require-corp') && fs.readFile"),
        }.items()
    },
    **{
        name: ({"server.js": f"const express = require('express')\nconst app = express()\n{line}\napp.use(express.static('.'))\napp.listen(3000)"}, "server.js starts a server", "node server.js")
        for name, line in {
            "express, notes at an address": "app.use('/notes', (q, r) => r.json(notes))",
            "express, a folder at an address": "app.use('/shop', express.static('.'))",
            "express, a count of visits": "app.use((q, r, next) => { r.cookie('visits', ++n); next() })",
            "express, the page for every address": "app.use((q, r) => r.sendFile(path.join(__dirname, 'index.html')))",
        }.items()
    },
    "a server of files with one page": ({"serve.mjs": "import sirv from 'sirv'\nimport http from 'node:http'\nhttp.createServer(sirv('.', { single: true })).listen(3000)"}, "serve.mjs starts a server", "node serve.mjs"),
    "python, files and a socket": ({"server.py": "import http.server, websockets\n" + A_LOOK + "websockets.serve(chat, '', 8765)\n"}, "server.py has `", "server.py"),
    "python, a list of its own": ({"serve.py": A_LOOK.replace("end_headers(self)", "list_directory(self, path)")}, "serve.py has `", "serve.py"),
    "python, the page for every address": ({"serve.py": A_LOOK.replace("end_headers(self)", "send_error(self, code, *a)")}, "serve.py has `", "serve.py"),
    "python, what a page with threads needs": ({"serve.py": A_LOOK.replace("end_headers(self): ...", "end_headers(self): self.send_header('Cross-Origin-Opener-Policy', 'same-origin')")}, "serve.py has `", "serve.py"),
    "go, a page that is filled in": (
        {"main.go": 'package main\nvar files = http.FileServer(http.Dir("."))\nfunc (p *page) ServeHTTP(w http.ResponseWriter, r *http.Request) { t.Execute(w, p.n) }\nfunc main() { http.ListenAndServe(":80", &page{}) }'},
        "main.go has `",
        "go run .",
    ),
    "a page in a server's text": ({"server.js": "const http = require('http')\nhttp.createServer((q, r) => r.end('<script>document.title = 1</script>')).listen(3000)"}, "server.js starts a server", "node server.js"),
    "a Procfile": ({"Procfile": "web: ./run"}, "Procfile is for a server", "start ="),
}

ONLY_A_PAGE: dict[str, dict[str, str]] = {
    "styles, pictures and texts": {"css/site.css": "h1{}", "a.svg": "<svg/>", "data.json": "{}", "README.md": "run `python -m http.server`", "LICENSE": "x"},
    "a tool in python": {"tools/build.py": "# for flask pages too\nimport json, pathlib\nprint('built')"},
    "a tool beside the page": {"build.py": "import pathlib", "deploy.sh": "python3 -m http.server", "Makefile": "all:\n\tpython build.py"},
    "a tool of node": {"tools/pictures.mjs": "import fs from 'node:fs'\nfs.readFileSync('a')"},
    "a look at the folder": {"serve.py": A_LOOK},
    "the same in node": {"serve.mjs": FILES_OF_NODE},
    "one with types and a guard": {
        "serve.js": "const http = require('http'), fs = require('fs'), path = require('path')\nconst types = { '.html': 'text/html' }\nhttp.createServer((req, res) => {\n"
        "  const file = path.join(__dirname, req.url === '/' ? 'index.html' : req.url.replace(/\\?.*/, ''))\n  if (req.url.includes('..')) return res.writeHead(400).end()\n"
        "  console.log(req.method, req.url)\n  fs.readFile(file, (err, data) => { if (err) { res.writeHead(404); return res.end('Not found') } res.end(data) })\n}).listen(8080)"
    },
    "the page for the folder": {"serve.mjs": FILES_OF_NODE.replace("'.' + q.url", "q.url.endsWith('/') ? '.' + q.url + 'index.html' : '.' + q.url")},
    "the page for the first address": {"serve.mjs": "import http from 'node:http'\nimport fs from 'node:fs'\nhttp.createServer((q, r) => {\n  let file = '.' + q.url\n  if (file === './') {\n    file = './index.html'\n  }\n  fs.readFile(file, (e, d) => r.end(d))\n}).listen(8000)"},
    "a look that opens the browser": {"serve.py": "import os, sys, webbrowser\nfrom functools import partial\n" + A_LOOK},
    "live-server from a script": {"serve.js": "const live = require('live-server')\nlive.start({ port: 8181, root: '.', open: false })"},
    "a page's own api folder": {"api/client.js": "export async function GET(path) { return (await fetch('https://x.example' + path)).json() }"},
    "a page's own functions folder": {"functions/handler.js": "export function handler(event) { document.title = event.target.value }"},
    "a library that looks for a socket": {"lib/peer.js": "var WS = window.WebSocket || require('ws')"},
    "the same in go": {"serve.go": 'package main\nimport "net/http"\nfunc main() { http.ListenAndServe(":8000", http.FileServer(http.Dir("."))) }'},
    "a tool that takes pictures": {"tools/shot.mjs": "import { chromium } from 'playwright'\nimport http from 'node:http'\nhttp.createServer(f).listen(0)"},
    "a word in a comment": {"plot.R": "# not shiny\nlibrary(ggplot2)", "build.rb": "# puts it on rails\nputs 1", "src/lib.rs": "// hyper fast\nuse wasm_bindgen::prelude::*;"},
    "go for the browser": {"main.go": 'package main\nimport "syscall/js"\nfunc main() { js.Global() }', "go.mod": "module x", "main.wasm": ""},
    "a test's server": {"tests/server.py": PYTHON, "test_page.py": "import http.server"},
    "a router": {"app.js": "import { history } from './history.js'; history.listen(draw)", "history.js": "export const history = { listen(f) { f() } }"},
    "a library": {"vendor/a.js": "!function(e,t){'object'==typeof module?module.exports=t():e.a=t()}(window,function(){history.listen(f)})"},
    "a page that asks another site": {"app.js": "fetch('https://api.example.com/items')"},
    "a page that asks for what is not there": {"app.js": "fetch('/api/tasks')"},  # its server is not in this folder: as before
    "a build that is only named": {"src/main.ts": "let a: number = 1", "Dockerfile": "FROM nginx", "notes.xyz": ""},
    "what is not the project's": {"node_modules/a/server.js": NODE, ".venv/lib/server.py": PYTHON},
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "shop"
    _write(folder, {"index.html": PAGE, "app.js": "export const a = 1"})
    return folder


def _write(project: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(text, encoding="utf-8")


@pytest.mark.parametrize("files, why, example", SERVERS.values(), ids=SERVERS)
def test_a_page_beside_its_server_is_not_served_without_it(files: dict[str, str], why: str, example: str, project: Path) -> None:
    _write(project, files)
    assert not RepositoryInspector().inspect(project).is_static_site
    with pytest.raises(AppStartError, match=re.escape(why)) as refused, open_app(project):
        pass
    assert "contexer.toml" in refused.value.advice and example in refused.value.advice


@pytest.mark.parametrize("files", ONLY_A_PAGE.values(), ids=ONLY_A_PAGE)
def test_a_page_with_only_what_belongs_to_it_is_served_as_before(files: dict[str, str], project: Path) -> None:
    _write(project, files)
    with open_app(project) as app:
        assert app.kind == "static" and "<h1>Shop</h1>" in httpx.get(app.url, timeout=10).text


def test_a_server_that_a_turn_puts_beside_the_page_ends_the_attempt(project: Path) -> None:
    with open_app(project) as app:
        _write(project, {"tools/build.py": "import json"})
        app.files_changed = True
        assert not app.is_stale()
        _write(project, {"server.py": PYTHON})
        assert app.is_stale()
        with pytest.raises(AppStartError, match=r"server\.py has "):
            app.restart()
