"""What Contexer says to write into contexer.toml can be written there as it stands (#540).

`contexer init` wrote a file with an [app] table, and `contexer doctor` then said: Add [app] start = "<command with {port}>".
Done as it is said, the table stood there twice, or the command had no quotes, and the answer to both was TOML's own.
"""

from __future__ import annotations

import re
import tomllib
import urllib.request
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexer.appserver import open_app
from contexer.appserver.detect import StartPlanError, plan_start
from contexer.appserver.startline import example_start
from contexer.cli import app as cli
from contexer.config.project import ProjectConfigError, for_an_agent, load_project_config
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
    first, *rest = str(unknown.value).splitlines()
    assert first.startswith("Don't know how to start" if package is None else "package.json has no dev/start")
    assert rest[0].startswith("Add to contexer.toml") and "for example" in rest[0]  # nothing here says which command it is
    assert [line.strip() for line in rest[1:]][0] == "[app]" and "{port}" in rest[2]
    assert tomllib.loads("\n".join(rest[1:]))["app"]["start"].endswith("server.py {port}")


def test_verify_says_it_too(tmp_path: Path) -> None:
    (tmp_path / "server.py").write_text(ARGV, encoding="utf-8")
    said = _run("verify", "--all", "--dir", str(tmp_path))
    assert "Don't know how to start" in said and 'server.py {port}"' in said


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
        said = str(unknown.value)
        assert "server.py {port}" in said
        assert for_an_agent(f"{said}\nand the log") == f"{said.splitlines()[0]}\nand the log"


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
    ],
)
def test_the_example_fits_the_project(tmp_path: Path, files: dict[str, str], expected: list) -> None:
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    example = example_start(tmp_path)
    app = tomllib.loads("\n".join(example.lines))
    assert example.known and app.pop("start").endswith(expected[0]) and list(app.values()) == expected[1:]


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
    assert example_start(tmp_path).lines == ['start = "py server.py {port}"']
    monkeypatch.setattr("contexer.appserver.startline.shutil.which", {"python3": "/usr/bin/python3"}.get)
    assert example_start(tmp_path).lines == ['start = "python3 server.py {port}"']
    monkeypatch.setattr("contexer.appserver.startline.shutil.which", lambda name: None)
    assert example_start(tmp_path).lines == ['start = "python server.py {port}"']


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
