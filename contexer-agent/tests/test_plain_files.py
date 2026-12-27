"""An index.html beside a package.json is served as it is only when nothing says that it needs more (#541).

A wrong yes serves the wrong app, and every check then judges that one. So what is not known to be harmless is a no, and
the person is asked for the start command.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

import pytest

from contexer.appserver import AppStartError, open_app
from contexer.workflow.inspector import RepositoryInspector

NPM_INIT = {"test": 'echo "Error: no test specified" && exit 1'}  # what `npm init` writes


def _site(folder: Path, package: dict | str, files: dict[str, str] | None = None) -> Path:
    (folder / "index.html").write_text("<!doctype html><title>t</title><h1>the page</h1><script src=app.js></script>", encoding="utf-8")
    (folder / "app.js").write_text("document.title = 'ready'", encoding="utf-8")
    (folder / "package.json").write_text(package if isinstance(package, str) else json.dumps(package), encoding="utf-8")
    for name, text in (files or {}).items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


def _is_static(folder: Path) -> bool:
    return RepositoryInspector().inspect(folder).is_static_site


@pytest.mark.parametrize(
    "package, files",
    [
        ({}, {}),
        ({"name": "x", "version": "1.0.0", "main": "app.js", "scripts": NPM_INIT}, {}),
        ({"devDependencies": {"prettier": "3"}, "scripts": {"format": "prettier --write ."}}, {".prettierrc": "{}"}),
        (
            {"devDependencies": {"eslint": "9", "@eslint/js": "9", "globals": "15", "eslint-config-prettier": "9"}, "scripts": {"lint": "npx eslint . && npm run format", "format": "prettier --check ."}},
            {"eslint.config.js": "export default []"},
        ),
        ({"devDependencies": {"@playwright/test": "1"}, "scripts": {"test": "playwright test"}}, {"playwright.config.js": "export default {}", "tests/page.spec.js": "test('x', () => {})"}),
        ({"devDependencies": {"husky": "9", "lint-staged": "15"}, "scripts": {"prepare": "husky"}, "lint-staged": {"*": "prettier --write"}}, {}),
        ({"scripts": {"test": "node --test"}}, {"css/site.css": "h1{}", "about/index.html": "<h1>about</h1>", "data.json": "{}", "README.md": "x"}),
        ({"devDependencies": {"prettier": "3"}}, {"node_modules/prettier/server.ts": "createServer()", "node_modules/prettier/package.json": "{}"}),
    ],
)
def test_a_page_beside_tools_that_only_look_at_it_is_served(tmp_path: Path, package: dict, files: dict[str, str]) -> None:
    project = _site(tmp_path, package, files)
    assert _is_static(project)
    with open_app(project) as running, urllib.request.urlopen(running.url, timeout=10) as page:
        assert running.kind == "static" and b"the page" in page.read()


@pytest.mark.parametrize(
    "package",
    [
        "not json",
        "[]",
        {"scripts": {"dev": "vite"}},
        {"scripts": {"start": "node server.js"}},
        {"scripts": {"serve": "http-server"}},
        {"scripts": {"preview": "echo no"}},  # a name that Contexer starts, whatever it does
        {"scripts": {"develop": "eleventy --serve"}},
        {"scripts": {"build": "tsc"}},
        {"scripts": {"build": "echo building && node build.js"}},
        {"scripts": {"lint": "prettier . ; php -S localhost:8000"}},
        {"scripts": {"test": "echo `node server.js`"}},
        {"scripts": {"test": "npm run something-else"}},
        {"scripts": ["odd"]},
        {"dependencies": {"express": "4"}},
        {"dependencies": {"react": "19"}},
        {"dependencies": {"jquery": "3"}},  # served from node_modules or put in by a bundler: nobody here knows
        {"devDependencies": {"vite": "7"}},
        {"devDependencies": {"typescript": "5"}},
        {"devDependencies": {"tailwindcss": "4"}},
        {"devDependencies": {"prettier": "3", "a-package-nobody-knows": "1"}},
        {"optionalDependencies": {"fastify": "5"}},
        {"dependencies": ["odd"]},
        {"workspaces": ["packages/*"]},
    ],
)
def test_what_package_json_says_of_a_server_a_build_or_something_unknown_is_a_no(tmp_path: Path, package: dict | str) -> None:
    assert not _is_static(_site(tmp_path, package))


@pytest.mark.parametrize(
    "name, text",
    [
        ("server.js", "require('http').createServer(f).listen(3000)"),
        ("lib/web.mjs", "import express from 'express'; const app = express(); app.listen(3000)"),
        ("main.go", "package main"),
        ("app.py", "app = Flask(__name__)"),
        ("api.php", "<?php echo 1;"),
        ("src/main.ts", "let a: number = 1"),
        ("src/App.jsx", "<App/>"),
        ("style.scss", "$a: 1"),
        ("views/list.ejs", "<%= x %>"),
        ("api/hello.js", "export default () => {}"),
        ("functions/hello.js", "export const onRequest = () => {}"),
        ("client/package.json", "{}"),
        ("webpack.config.js", "module.exports = {}"),
        ("playwright.config.js", "export default { webServer: { command: 'x' } }"),
        ("Dockerfile", "FROM node"),
        ("Procfile", "web: x"),
        ("vercel.json", "{}"),
        ("_config.yml", "theme: x"),
        ("index.html", "<h1><%= title %></h1>"),
        ("index.html", "<link href='%PUBLIC_URL%/x.css'>"),
    ],
)
def test_a_file_of_a_server_or_a_build_is_a_no(tmp_path: Path, name: str, text: str) -> None:
    assert not _is_static(_site(tmp_path, {"devDependencies": {"prettier": "3"}}, {name: text}))


@pytest.mark.parametrize("name", ["requirements.txt", "pyproject.toml", "manage.py"])
def test_a_python_project_is_none_as_before(tmp_path: Path, name: str) -> None:
    assert not _is_static(_site(tmp_path, {}, {name: ""}))


def test_a_project_too_large_to_look_through_is_a_no(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.workflow.static_site._MOST_FILES", 5)
    assert not _is_static(_site(tmp_path, {}, {f"pages/{n}.html": "x" for n in range(6)}))


def test_a_file_too_long_to_read_is_a_no(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.workflow.static_site._MOST_READ", 200)
    assert _is_static(_site(tmp_path, {}))
    assert not _is_static(_site(tmp_path, {}, {"long.js": "x" * 300}))


def test_what_is_not_served_is_asked_for_with_an_example(tmp_path: Path) -> None:
    project = _site(tmp_path, {"dependencies": {"jquery": "3"}})
    with pytest.raises(AppStartError) as unknown, open_app(project):
        pass
    assert "package.json has no dev/start/serve/preview script" in str(unknown.value) and "`jquery`" in str(unknown.value)
    said = unknown.value.advice
    assert "[app]" in said and "http.server {port}" in said  # a page and no build: this is the likely one
    (tmp_path / "package.json").write_text('{"scripts": {"build": "tsc"}}', encoding="utf-8")
    with pytest.raises(AppStartError) as unknown, open_app(project):
        pass
    assert "http.server" not in unknown.value.advice and 'start = "node server.js"' in unknown.value.advice
