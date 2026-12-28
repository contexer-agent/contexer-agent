"""What Contexer says to write into contexer.toml can be written there as it stands (#540).

`contexer init` wrote a file with an [app] table, and `contexer doctor` then said: Add [app] start = "<command with {port}>".
Done as it is said, the table stood there twice, or the command had no quotes, and the answer to both was TOML's own.
"""

from __future__ import annotations

import json
import re
import tomllib
import urllib.request
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexer.appserver import AppStartError, open_app
from contexer.appserver.detect import StartPlanError, free_port, plan_start
from contexer.appserver.startline import example_start
from contexer.cli import app as cli
from contexer.config.project import ProjectConfigError, load_project_config, say_the_start
from contexer.gate.decision import GateDecision
from contexer.github.status import status_description

PY_SERVER = """\
import http.server, os, sys
port = {port}
class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"the right app")
http.server.HTTPServer(("127.0.0.1", port), Page).serve_forever()
"""
ARGV = PY_SERVER.format(port="int(sys.argv[1])")
PORT_NAME = PY_SERVER.format(port='int(os.environ["PORT"])')


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _run(*args: str) -> str:
    return _plain(CliRunner().invoke(cli, list(args), env={"COLUMNS": "160"}).output)


def _follow(advice: str, config: Path) -> None:
    """Do what ``advice`` says, to the letter, as somebody does who knows no TOML."""
    lines = [line.strip() for line in advice.splitlines()]
    at = next(n for n, line in enumerate(lines) if "contexer.toml" in line and line.endswith(":"))
    given = []
    for line in lines[at + 1 :]:
        if not re.match(r"\[app\]$|\w+ = ", line):
            break
        given.append(line)
    before = config.read_text(encoding="utf-8")
    if "Under [app]" in lines[at]:
        assert before.count("[app]\n") == 1 and "[app]" not in given
        after = before.replace("[app]\n", "\n".join(["[app]", *given, ""]))
    else:
        assert "Add to" in lines[at] and given[0] == "[app]"
        after = before + "\n".join(["", *given, ""])
    config.write_text(after, encoding="utf-8")


def _answers(project: Path) -> str:
    with open_app(project) as running, urllib.request.urlopen(running.url, timeout=10) as page:
        return page.read().decode()


@pytest.mark.parametrize("source", [ARGV, PORT_NAME])
def test_init_then_the_advice_of_doctor_gives_a_file_that_loads_and_an_app_that_starts(tmp_path: Path, source: str) -> None:
    (tmp_path / "server.py").write_text(source, encoding="utf-8")
    _run("init", "--dir", str(tmp_path))
    said = _run("doctor", "--dir", str(tmp_path))
    assert "Under [app] in contexer.toml, set:" in said, said
    _follow(said, tmp_path / "contexer.toml")
    assert _answers(tmp_path) == "the right app"
    assert "starts with `" in _run("doctor", "--dir", str(tmp_path))


def test_a_file_with_no_app_table_is_told_both_lines(tmp_path: Path) -> None:
    """``[app.data]`` is another table: with only that one, ``start`` has no place yet."""
    (tmp_path / "server.py").write_text(ARGV, encoding="utf-8")
    config = tmp_path / "contexer.toml"
    config.write_text('# [app]\n[app.data]\nfull = "echo full"\n\n[gate]\njudged = "advisory"\n', encoding="utf-8")
    said = _run("doctor", "--dir", str(tmp_path))
    assert "Add to contexer.toml:" in said and "Under [app]" not in said
    _follow(said, config)
    assert load_project_config(tmp_path).app.data == {"full": "echo full"}
    assert _answers(tmp_path) == "the right app"


def test_init_says_it_with_the_same_command_and_writes_it_into_the_file(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(ARGV, encoding="utf-8")
    said = _run("init", "--dir", str(tmp_path))
    [start, *_] = example_start(tmp_path).lines
    assert "First" in said and start in said[said.index("First") :]
    assert f"# {start}\n" in (tmp_path / "contexer.toml").read_text(encoding="utf-8")
    _follow(said, tmp_path / "contexer.toml")
    assert _answers(tmp_path) == "the right app"


@pytest.mark.parametrize("package", [None, '{"name": "x", "scripts": {"build": "tsc"}, "dependencies": {"express": "4"}}'])
def test_both_messages_of_an_unknown_start_show_the_same_example(tmp_path: Path, package: str | None) -> None:
    if package is not None:
        (tmp_path / "package.json").write_text(package, encoding="utf-8")
    with pytest.raises(StartPlanError) as unknown:
        plan_start(tmp_path)
    first, rest = str(unknown.value), unknown.value.advice.splitlines()
    assert first.startswith("Don't know how to start" if package is None else "package.json has no dev/start")
    assert rest[0].startswith("Add to contexer.toml") and "for example" in rest[0]  # nothing here says which command it is
    assert [line.strip() for line in rest[1:]][0] == "[app]"
    assert tomllib.loads("\n".join(rest[1:]))["app"]["start"].endswith("server.py {port}" if package is None else "node server.js")


def test_verify_says_it_too(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(ARGV, encoding="utf-8")
    said = _run("verify", "--all", "--dir", str(tmp_path))
    assert "Don't know how to start" in said and 'server.py {port}"' in said


def test_the_json_of_verify_has_the_reason_in_a_line_and_the_terminal_the_advice(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(ARGV, encoding="utf-8")
    result = CliRunner().invoke(cli, ["verify", "--all", "--json", "--dir", str(tmp_path)], env={"COLUMNS": "160"})
    said = json.loads(result.stdout)
    for reason in (said["error"], *said["decision"]["reasons"]):
        assert "Don't know how to start" in reason and "\n" not in reason and "start =" not in reason
    assert 'server.py {port}"' in _plain(result.stderr)


def test_a_commit_status_has_the_reason_alone(tmp_path: Path) -> None:
    with pytest.raises(StartPlanError) as unknown:
        plan_start(tmp_path)
    said = status_description(GateDecision(outcome="error", reasons=[str(unknown.value)]))
    assert "Don't know how to start" in said and "\n" not in said and "start =" not in said


def test_a_coding_agent_is_not_told_to_write_into_a_file_that_is_closed_to_it(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(ARGV, encoding="utf-8")
    for text in ("", "[app]\nready_path = '/'\n"):
        (tmp_path / "contexer.toml").write_text(text, encoding="utf-8")
        with pytest.raises(StartPlanError) as unknown:
            plan_start(tmp_path)
        assert "server.py {port}" in unknown.value.advice and "start =" not in str(unknown.value)
        with pytest.raises(AppStartError) as no_app, open_app(tmp_path):
            pass
        assert str(no_app.value) == str(unknown.value) and no_app.value.advice == unknown.value.advice


@pytest.mark.parametrize(
    "files, expected",
    [
        ({"manage.py": "import django"}, ["manage.py runserver {port}"]),
        ({"main.py": "from fastapi import FastAPI\napi = FastAPI()\n"}, ["-m uvicorn main:api --port {port}"]),
        ({"app.py": "import flask\napp = flask.Flask(__name__)\n"}, ["-m flask --app app run --port {port}"]),
        ({"server.py": "p.add_argument('--port')\nHTTPServer(('', a.port), H)"}, ["server.py --port {port}"]),
        ({"server.py": "HTTPServer(('127.0.0.1', 8123), H).serve_forever()"}, ["server.py", 8123]),
        ({"server.js": "http.createServer(f).listen(Number(process.argv[2]))"}, ["node server.js {port}"]),
        ({"index.js": "const app = express()\napp.listen(process.env.PORT || 3000)"}, ["node index.js"]),
        ({"server.mjs": "createServer(f).listen(3987)"}, ["node server.mjs", 3987]),
        ({"server.py": "db = connect(host='localhost', port=5432)\nHTTPServer(('', 8000), H).serve_forever()"}, ["server.py", 8000]),
        ({"server.py": "db = connect(\n    host='localhost',\n    port=5432,\n)\nserve(app, port=8000)"}, ["server.py", 8000]),
        ({"server.py": "PORT = 4000\nHTTPServer(('', PORT), H).serve_forever()"}, ["server.py", 4000]),
        ({"app.py": "def create_app(): ...\ncreate_app().run(host='0.0.0.0', port=5001)"}, ["app.py", 5001]),
        ({"server.js": "const db = mysql({host: 'db', port: 3306});\nexpress().listen(3000)"}, ["node server.js", 3000]),
        ({"server.js": "const port = 4000; // ours\nconst db = { host: 'db', port: 3306 }\nexpress().listen(port)"}, ["node server.js", 4000]),
        ({"index.js": "serve({ fetch: app.fetch, port: 8787 })"}, ["node index.js", 8787]),
        ({"index.js": "app.listen({ db: connect({ port: 5432 }), port: 8787 })"}, ["node index.js", 8787]),
        ({"server.js": "const {PORT=4000} = process.env\ncreateServer(f).listen(PORT)"}, ["node server.js"]),
        ({"package.json": '{"main": "src/web.js"}', "src/web.js": "express().listen(3000)"}, ["node src/web.js", 3000]),
    ],
)
def test_the_example_fits_the_project(tmp_path: Path, files: dict[str, str], expected: list) -> None:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    example = example_start(tmp_path)
    app = tomllib.loads("\n".join(example.lines))
    assert example.known and app.pop("start").endswith(expected[0]) and list(app.values()) == expected[1:]


@pytest.mark.parametrize(
    "text",
    [
        "HTTPServer(('', 8000), H)\nHTTPServer(('', 9000), H).serve_forever()",
        "PORT = 4000\nHTTPServer(('', 8000), H).serve_forever()",
    ],
)
def test_nothing_is_said_of_the_port_where_two_could_be_it(tmp_path: Path, text: str) -> None:
    (tmp_path / "server.py").write_text(text, encoding="utf-8")
    example = example_start(tmp_path)
    app = tomllib.loads("\n".join(example.lines))
    assert not example.known and list(app) == ["start"] and app["start"].endswith("server.py")


@pytest.mark.parametrize("other", ["db = dict(host='localhost', port=5432)", "db = connect(port=3306)", "db = connect(\n    port=3306\n)", "admin_port = 9000"])
def test_the_port_of_something_else_is_not_the_apps(tmp_path: Path, other: str) -> None:
    (tmp_path / "server.py").write_text(f"{other}\nHTTPServer(address(), H).serve_forever()", encoding="utf-8")
    assert "port =" not in "\n".join(example_start(tmp_path).lines)


@pytest.mark.parametrize(
    "files, command",
    [
        (["go.mod", "main.go"], "go run ."),
        (["index.php"], "php -S 127.0.0.1:{port}"),
        (["composer.json"], "php -S 127.0.0.1:{port}"),
        (["Gemfile", "config.ru"], "ruby app.rb"),
        (["package.json"], "node server.js"),
        (["index.html", "package.json", "main.go"], "go run ."),  # and never a file server where there is a server's code
        (["index.html", "package.json", "contact.php"], "php -S 127.0.0.1:{port}"),
    ],
)
def test_the_example_is_in_the_language_of_the_project(tmp_path: Path, files: list[str], command: str) -> None:
    for name in files:
        (tmp_path / name).write_text("{}" if name.endswith(".json") else "x", encoding="utf-8")
    example = example_start(tmp_path)
    assert example.lines == [f'start = "{command}"'] and not example.known


@pytest.mark.parametrize(
    "more",
    [
        {"index.html": "<h1>{{ title }}</h1>"},
        {"index.html": "<div id=root></div><script type=module src=/main.tsx></script>", "main.tsx": "x"},
        {"index.html": "<h1>x</h1>", "api/hello.js": "export default () => {}"},
        {"index.html": "<h1>x</h1>", "package.json": '{"devDependencies": {"vite": "5"}}'},
    ],
    ids=["a template", "a build", "server code", "a build tool"],
)
def test_a_file_server_is_not_advised_where_the_page_needs_more(tmp_path: Path, more: dict[str, str]) -> None:
    for name, text in {"package.json": "{}", **more}.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert "http.server" not in "\n".join(example_start(tmp_path).lines)


@pytest.mark.parametrize("files", [{}, {"index.js": "module.exports = 1"}, {"app.py": "print('a script')"}, {"notes.py": "FastAPI()"}])
def test_an_example_that_fits_no_file_is_said_to_be_one(tmp_path: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert not example_start(tmp_path).known


def test_the_python_of_the_example_is_one_that_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Windows has a `python` that only says "Python was not found" and names the Microsoft Store."""
    (tmp_path / "server.py").write_text(ARGV, encoding="utf-8")
    there = {"python": r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\python.exe", "py": r"C:\Windows\py.exe"}
    monkeypatch.setattr("contexer.appserver.startline.shutil.which", there.get)
    start, note = example_start(tmp_path).lines
    assert start == 'start = "py server.py {port}"' and note.startswith("# ") and "python3" in note and "CI" in note
    _run("init", "--dir", str(tmp_path))
    assert f"# {start}\n{note}\n" in (tmp_path / "contexer.toml").read_text(encoding="utf-8")
    monkeypatch.setattr("contexer.appserver.startline.shutil.which", {"python3": "/usr/bin/python3"}.get)
    assert example_start(tmp_path).lines == ['start = "python3 server.py {port}"']
    monkeypatch.setattr("contexer.appserver.startline.shutil.which", lambda name: None)
    assert example_start(tmp_path).lines == ['start = "python server.py {port}"']


@pytest.mark.parametrize(
    "text, said, after",
    [
        ('app.ready_path = "/"\n[gate]\nflaky = "pass"\n', 'app.start = "x"\n    app.port = 1', '{advice}\n{text}'),
        ('"app" . ready_path = "/"\n', 'app.start = "x"\n    app.port = 1', '{advice}\n{text}'),
        ('app = { ready_path = "/" }\n', 'start = "x", port = 1', 'app = {{ ready_path = "/", {advice} }}\n'),
        ('[gate]\nflaky = "pass"\n[look]\n# app.port = 1\n', '[app]\n    start = "x"\n    port = 1', '{text}{advice}\n'),
        ('\ufeff[app]\nready_path = "/"\n', 'start = "x"\n    port = 1', '{text}{advice}\n'),
    ],
    ids=["dotted", "quoted", "inline", "none", "after a byte order mark"],
)
def test_app_written_otherwise_gets_no_second_table(tmp_path: Path, text: str, said: str, after: str) -> None:
    config = tmp_path / "contexer.toml"
    config.write_text(text, encoding="utf-8")
    head, _, advice = say_the_start(tmp_path, ['start = "x"', "port = 1"], known=True).partition(":\n    ")
    assert advice == said and "contexer.toml" in head
    config.write_text(after.format(text=text, advice=advice), encoding="utf-8")
    assert (load_project_config(tmp_path).app.start, load_project_config(tmp_path).app.port) == ("x", 1)


@pytest.mark.parametrize(
    "text, said, after",
    [
        ('[app]\nport = 1\n', 'start = "x"', '{text}{advice}\n'),
        ('app.port = 1\n', 'app.start = "x"', '{advice}\n{text}'),
        ('app = { port = 1 }\n', 'start = "x"', 'app = {{ port = 1, {advice} }}\n'),
    ],
    ids=["a table", "dotted", "inline"],
)
def test_a_port_that_is_there_is_not_said_again(tmp_path: Path, text: str, said: str, after: str) -> None:
    config = tmp_path / "contexer.toml"
    config.write_text(text, encoding="utf-8")
    advice = say_the_start(tmp_path, ['start = "x"', "port = 1"], known=True).partition(":\n    ")[2]
    assert advice == said
    # One that is not the port the app listens on has to be changed, and that is no line to add.
    lines = say_the_start(tmp_path, ['start = "x"', "port = 2"], known=True).splitlines()
    assert [line.strip() for line in lines[1:]] == [said, "And change its port, which is 1: the app listens on 2."]
    config.write_text(after.format(text=text, advice=advice), encoding="utf-8")
    assert (load_project_config(tmp_path).app.start, load_project_config(tmp_path).app.port) == ("x", 1)


def test_the_advice_for_a_server_on_the_port_of_the_file_can_be_followed(tmp_path: Path) -> None:
    port = free_port()
    (tmp_path / "server.py").write_text(PY_SERVER.format(port=port), encoding="utf-8")
    config = tmp_path / "contexer.toml"
    config.write_text(f"[app]\nport = {port}\n", encoding="utf-8")
    said = _run("doctor", "--dir", str(tmp_path))
    assert "Under [app]" in said and "port =" not in said
    _follow(said, config)
    assert _answers(tmp_path) == "the right app"


# -- what TOML says of the two mistakes ------------------------------------------------------------------------


def _refused(folder: Path, text: str) -> str:
    (folder / "contexer.toml").write_text(text, encoding="utf-8")
    with pytest.raises(ProjectConfigError) as refused:
        load_project_config(folder)
    said = str(refused.value)
    assert said.startswith(f"Invalid {folder / 'contexer.toml'}: ")
    return said.split("contexer.toml: ", 1)[1]


def test_a_table_that_is_there_twice_is_named_with_both_lines(tmp_path: Path) -> None:
    said = _refused(tmp_path, '# a comment\n[app]\nready_path = "/"\n\n[ "app" ]\nstart = "npm run dev"\n')
    assert "[app] is there twice, in line 2 and in line 5" in said and "one" in said
    said = _refused(tmp_path, '[app.env]\nA = "1"\n[app]\nport = 5000\n[app.env]\nB = "2"\n')
    assert "[app.env] is there twice, in line 1 and in line 5" in said


@pytest.mark.parametrize(
    "line, key",
    [
        ("start = python server.py {port}", "start"),
        ("start = npm run dev", "start"),
        ("start = nano server", "start"),  # it begins as TOML's `nan` does
        ("start = true-server", "start"),  # and this one is a value with something behind it
        ("ready_path = /health", "ready_path"),
        ("start = \u201cnpm run dev\u201d", "start"),  # quotes as a text editor for letters makes them
    ],
)
def test_a_text_without_quotes_is_named_with_its_line(tmp_path: Path, line: str, key: str) -> None:
    said = _refused(tmp_path, f"[app]\n{line}\n")
    assert "line 2" in said and f'{key} = "..."' in said and "quotes" in said
    assert line.split(" = ")[1] not in said


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_the_lines_are_counted_the_same_with_the_line_ends_of_windows(tmp_path: Path, end: str) -> None:
    for text, said in (("[app]\nport = 1\n[app]\n", "in line 1 and in line 3"), ("[app]\nstart = npm run dev\n", "line 2: the value of start")):
        (tmp_path / "contexer.toml").write_bytes(text.replace("\n", end).encode())
        with pytest.raises(ProjectConfigError, match=said):
            load_project_config(tmp_path)


def test_a_value_that_may_be_a_password_is_not_repeated(tmp_path: Path) -> None:
    said = _refused(tmp_path, "[app.env]\nSMTP_PASSWORD = hunter2-hunter2\n")
    assert "SMTP_PASSWORD" in said and "hunter2" not in said


@pytest.mark.parametrize(
    "text",
    ["[app]\ninstall = False\n", "[app\n", "[app]\nport = 3000 # ok\nport = 3001\n", '[app]\nstart = "npm run dev\n', "[app]\nport = 3000;\n", "app = 1\n[app]\n", "[app]\nenv = { A = b }\n"],
)
def test_every_other_mistake_is_what_toml_says_of_it(tmp_path: Path, text: str) -> None:
    said = _refused(tmp_path, text)
    with pytest.raises(tomllib.TOMLDecodeError) as raw:
        tomllib.loads(text)
    assert said == str(raw.value)
