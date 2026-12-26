"""The look of files that an earlier run measured is not measured again, and only of files that are the same.

A "before" that is not the project's own would excuse what a change broke, or blame it for what was there. So most of
these tests are about when nothing is taken from memory, one of them with a coding agent that writes into an old run.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import contexer.graph.look as graph_look
import contexer.graph.look_reuse as look_reuse
import contexer.graph.nodes as graph_nodes
from contexer.agents import ScriptedAgent
from contexer.checkpoint.shadow import ShadowRepo
from contexer.config.project import load_project_config, load_project_env
from contexer.evidence.rundir import write_whole
from contexer.look.models import Look, Looks, PageFacts
from tests.loop_helpers import GOOD_JS, RecordingAgent, copy_todo
from tests.test_graph_look import CTA, PAGE, PURPLE, STYLE, _baseline_look, _graph, _made, _shows
from tests.test_look_linked import _shop

pytestmark = pytest.mark.anyio

SAME: dict[str, str | None] = {}
OPEN = {"open": _shows("/", "Clear completed")}
FACTS = [PageFacts(width=375, height=812, elements=3)]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the run did before its first turn that costs time: "start" and "open"."""
    did: list[str] = []
    start, pages = graph_nodes._start_app, graph_look.measure_pages

    def starts(ctx: Any, changed: Any) -> Any:
        did.append("start")
        return start(ctx, changed)

    async def opens(*args: Any, **kwargs: Any) -> None:
        did.append("open")
        await pages(*args, **kwargs)

    monkeypatch.setattr(graph_nodes, "_start_app", starts)
    monkeypatch.setattr(graph_look, "measure_pages", opens)
    return did


class _Watching(RecordingAgent):
    """It notes what the run had done when its first turn began."""

    def __init__(self, turns: list[Any], did: list[str], act: Callable[[Path], None] | None = None) -> None:
        super().__init__(turns)
        self.did, self.act, self.before_the_turn = did, act, [""]

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        self.before_the_turn = list(self.did)
        self.did.clear()
        turn = await super().run_turn(workdir, prompt, **kwargs)
        if self.act is not None:
            self.act(Path(workdir))
        return turn


async def test_a_second_run_on_the_same_files_does_not_start_the_app_to_look(project: Path, started: list[str]) -> None:
    slop = {"index.html": PAGE.replace("</footer>", f"</footer>{CTA}"), "style.css": PURPLE}
    first_agent, second_agent = _Watching([slop], started), _Watching([slop], started)
    contract = _made(project, OPEN)
    first = await _graph(project, first_agent).run(contract)
    (project / "index.html").write_text(PAGE, encoding="utf-8")
    (project / "style.css").write_text(STYLE, encoding="utf-8")
    started.clear()
    said: list[tuple[str, str]] = []
    second = await _graph(project, second_agent, said).run(contract)

    assert first.terminal == second.terminal == "succeeded", second.reason
    assert first_agent.before_the_turn == ["start", "open"] and second_agent.before_the_turn == []
    assert first.look is not None and second.look is not None
    assert first.look.before_from == "" and second.look.before_from == Path(first.run_dir).name
    [line] = [message for _kind, message in said if "is known from run" in message]
    assert Path(first.run_dir).name in line and "ago" in line
    # The same is found, and shown with pictures that this run's folder holds.
    assert {found.rule for found in second.look.found} == {found.rule for found in first.look.found} and second.look.found
    pictures = [shot for row in second.look.rows for shot in row.before.values()]
    assert pictures and all((Path(second.run_dir) / shot).is_file() for shot in pictures)
    assert first_agent.prompts[0].split("\n\n")[-1] == second_agent.prompts[0].split("\n\n")[-1]  # told the same look
    report = (Path(second.run_dir) / "report.html").read_text(encoding="utf-8")
    assert Path(first.run_dir).name in report[report.index("How it looks") :].split("</section>")[0]


async def test_what_a_run_handed_over_is_the_look_before_the_next_one(project: Path, started: list[str]) -> None:
    first = await _graph(project, RecordingAgent([{"style.css": PURPLE, "app.js": GOOD_JS}])).run(_made(project, OPEN))
    agent = _Watching([{"style.css": PURPLE + "footer { width: 1500px; }\n"}], started)
    started.clear()
    other = _made(project, {"loads": _shows("/", "Clear completed")}, "next-goal")
    second = await _graph(project, agent).run(other)
    assert first.terminal == second.terminal == "succeeded", second.reason
    assert agent.before_the_turn == [] and second.look is not None and second.look.before_from == Path(first.run_dir).name
    assert "sideways-scroll" in {found.rule for found in second.look.found}


async def test_an_old_look_that_the_coding_agent_rewrote_is_not_used(project: Path, started: list[str]) -> None:
    """The change of its next run would find its faults in the "before", and be told that they were always there."""

    def forge(workdir: Path) -> None:
        for kept in workdir.glob(".contexer/runs/*/baseline/look.json"):
            looks = Looks.model_validate_json(kept.read_text(encoding="utf-8"))
            looks.looks[0].pages[0].elements += 1
            kept.write_text(looks.model_dump_json(indent=1), encoding="utf-8")

    contract = _made(project, OPEN)
    await _graph(project, _Watching([{"app.js": GOOD_JS + "// one\n"}], started, forge)).run(contract)
    (project / "app.js").write_text((copy_todo(project.parent / "again") / "app.js").read_text(encoding="utf-8"), encoding="utf-8")
    agent = _Watching([SAME], started)
    started.clear()
    second = await _graph(project, agent).run(contract)
    assert second.look is not None and second.look.before_from == "" and agent.before_the_turn == ["start", "open"], second.look


async def test_a_run_that_is_told_to_measure_everything_does(project: Path, started: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTEXER_NO_BASELINE_CACHE", "1")
    contract = _made(project, OPEN)
    for _ in range(2):
        agent = _Watching([SAME], started)
        started.clear()
        outcome = await _graph(project, agent).run(contract)
        assert outcome.look is not None and agent.before_the_turn == ["start", "open"], outcome.look and outcome.look.why_before
        assert outcome.look.before_from == ""


@pytest.mark.parametrize(("when", "kept"), [("the pages are opened", ["attempt-1"]), ("the checks are replayed", ["baseline"])])
async def test_a_look_is_kept_only_when_nothing_changed_while_it_was_taken(
    project: Path, monkeypatch: pytest.MonkeyPatch, when: str, kept: list[str]
) -> None:
    """The key says which data the look is of. One that is worked out afterwards says it of data the pages did not show."""
    _write(".gitignore", "/stock.json\n")(project)
    _write("stock.json", "[]")(project)
    pages, judged = graph_look.measure_pages, graph_look._Watch.judged

    async def opens(*args: Any, **kwargs: Any) -> None:
        await pages(*args, **kwargs)
        if when == "the pages are opened":
            _write("stock.json", "[1, 2, 3]")(project)

    async def judges(self: Any, *args: Any) -> None:
        await judged(self, *args)
        if when == "the checks are replayed":
            _write("stock.json", "[1, 2, 3]")(project)

    monkeypatch.setattr(graph_look, "measure_pages", opens)
    monkeypatch.setattr(graph_look._Watch, "judged", judges)
    outcome = await _graph(project, RecordingAgent([{"app.js": GOOD_JS + "// reviewed\n"}])).run(_made(project, OPEN))
    notes = [json.loads(file.read_text(encoding="utf-8")) for file in look_reuse._notes(project).glob("*.json")]
    assert outcome.terminal == "succeeded" and sorted(note["folder"] for note in notes) == kept


async def test_what_the_checks_of_one_run_left_behind_is_not_what_the_next_one_begins_with(tmp_path: Path) -> None:
    """A check empties the cart. What the run measured on the full one is not how the next run finds the shop: its text there is pale."""
    project = _shop(tmp_path, "[look]\nwidths = [1280]\n")
    app = (project / "app.py").read_text(encoding="utf-8")
    pale = app.replace('or "It is empty"', """or "<span style='color:#ccc'>It is empty</span>" """)
    assert pale != app
    (project / "app.py").write_text(pale, encoding="utf-8")
    empties = {
        "steps": [{"action": "goto", "value": "/"}, {"action": "click", "target": {"role": "link", "name": "Empty cart"}}],
        "expect": [{"kind": "visible", "target": {"text": "It is empty"}}],
    }
    first = await _graph(project, ScriptedAgent([{"part.html": "<p>One</p>"}]), look="repair").run(
        _made(project, {"open": _shows("/", "Milk"), "empties": empties})
    )
    turns = ScriptedAgent([{"part.html": "<p>Two</p>"}, {"part.html": "<p>Two</p><!-- mended -->"}])
    second = await _graph(project, turns, look="repair").run(_made(project, {"two": _shows("/", "Two")}, "next"))
    assert first.terminal == second.terminal == "succeeded", second.reason
    assert second.look is not None and second.look.before_from == ""
    assert second.look.found == [] and len(second.attempts) == 1  # no finding that is not the change's, and no turn paid for one


# -- the key -------------------------------------------------------------------------------------------------


def _ctx(project: Path, run: str = "20270101-000000-abcd", **more: Any) -> Any:
    shadow = ShadowRepo(project)
    path = project / ".contexer" / "runs" / run
    path.mkdir(parents=True, exist_ok=True)
    given = {
        "project": project, "url": None, "guard": None, "config": lambda: load_project_config(project), "shadow": shadow, "contract": None,
        "others": [], "unbuilt": [], "signed_in_state": None, "run": SimpleNamespace(run_id=run, path=path), "runner": SimpleNamespace(headless=True),
    }  # fmt: skip
    return SimpleNamespace(**{**given, **more})


def _key(project: Path, **more: Any) -> str | None:
    return look_reuse.key_of(_ctx(project, **more))


def _write(path: str, text: str) -> Callable[[Path], None]:
    def change(project: Path) -> None:
        (project / path).parent.mkdir(parents=True, exist_ok=True)
        (project / path).write_text(text, encoding="utf-8")

    return change


@pytest.mark.parametrize(
    "change",
    [
        _write("style.css", "body { color: red }"),
        _write("new-and-untracked.css", "body { color: red }"),
        _write(".env", "THEME=dark"),
        _write("data.sqlite", "rows"),
        _write("contexer.toml", "[look]\nwidths = [400]\n"),
        _write("node_modules/a-package/index.js", "module.exports = 1"),
        _write("web/node_modules/a-package/index.js", "module.exports = 1"),
        _write(".venv/lib/python3.12/site-packages/a_package/__init__.py", "x = 1"),
        _write("dist/app.css", "body { color: red }"),  # no snapshot holds it
        _write(".next/BUILD_ID", "another build"),
        _write("web/.env.local", "THEME=dark"),
    ],
)
def test_whatever_can_change_how_the_app_looks_changes_the_key(project: Path, change: Callable[[Path], None]) -> None:
    before = _key(project)
    assert before is not None and _key(project) == before
    change(project)
    assert _key(project) not in (None, before)


@pytest.mark.parametrize("path", ["static/app.css", "public/uploads/a.png", "data.json", "config/local.json"])
def test_a_file_that_the_repository_ignores_is_in_the_key_by_its_size_and_time(project: Path, path: str) -> None:
    """The app serves it all the same, and no snapshot holds it."""
    _write(".gitignore", f"/{path}\n")(project)
    _write(path, "one")(project)
    before = _key(project)
    assert before is not None and _key(project) == before
    _write(path, "another")(project)
    changed = _key(project)
    assert changed not in (None, before)
    (project / path).unlink()
    assert _key(project) not in (None, before, changed)


def test_the_key_is_the_same_before_and_after_somebody_read_the_env_file(project: Path) -> None:
    """The first replay of a run does, between the two keys that have to be the same for a look to be kept."""
    before = _key(project)
    load_project_env(project)
    assert before is not None and _key(project) == before


def test_what_a_server_writes_for_itself_is_not_in_the_key(project: Path) -> None:
    """A dev server writes there at each start, from the files of the project: no look would be known again."""
    before = _key(project)
    for path in ("server.log", ".next/server/page.js", ".next/trace", ".nuxt/app.mjs", "__pycache__/app.pyc", ".contexer/notes.txt"):
        _write(path, "x")(project)
    assert before is not None and _key(project) == before


def test_more_files_that_no_snapshot_holds_than_are_looked_at_and_there_is_no_key(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(look_reuse, "MOST_FILES", 5)
    for n in range(4):  # and the .env of the fixture
        _write(f"dist/{n}.css", "")(project)
    assert _key(project) is not None
    _write("dist/4.css", "")(project)
    assert _key(project) is None


def test_a_link_to_a_folder_elsewhere_and_there_is_no_key(project: Path, tmp_path: Path) -> None:
    (tmp_path / "uploads").mkdir()
    (project / "own").mkdir()
    _write("own/a.txt", "a")(project)
    try:
        (project / "alias").symlink_to(project / "own", target_is_directory=True)
        assert _key(project) is not None  # what is behind it is in the project
        (project / "uploads").symlink_to(tmp_path / "uploads", target_is_directory=True)
    except OSError:
        pytest.skip("links to folders need a right this user does not have")
    assert _key(project) is None


def test_a_browser_with_a_window_measures_for_itself(project: Path) -> None:
    """It draws scrollbars, which take their width from the page."""
    assert _key(project) not in (None, _key(project, runner=SimpleNamespace(headless=False)))


def test_the_environment_the_app_is_started_with_is_in_the_key_and_not_to_be_read_in_it(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _key(project)
    monkeypatch.setenv("WT_SESSION", "another window")
    assert _key(project) == before
    monkeypatch.setenv("SHOP_THEME", "a-secret-theme")
    key = _key(project)
    assert key is not None and key != before and "secret" not in key


def test_another_version_measures_again(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _key(project)
    monkeypatch.setattr(look_reuse, "__version__", "99.0")
    assert _key(project) != before


def test_an_app_that_is_not_started_here_has_no_key(project: Path) -> None:
    assert _key(project, url="http://localhost:3000") is None


# An app with a server of its own can have its data anywhere, and nothing here sees all of it: a database, a file in another
# folder, the memory of a process that the checks wrote to.
@pytest.mark.parametrize(
    "server",
    [
        {"contexer.toml": "[app]\nstart = 'python app.py'\nport = 3000\n"},
        {"contexer.toml": "[[app.services]]\nname = 'db'\nstart = 'x'\nport = 5432\n"},
        {"package.json": '{"scripts": {"dev": "vite"}}'},
        {"requirements.txt": "flask\n"},
        {"manage.py": "", ".env": "DATABASE_URL=sqlite:///C:/shared/app.db\n"},
        {"package.json": '{"scripts": {"start": "node server.js"}}', "server.js": "const db = new Database('../shared/app.db')"},
        {"pyproject.toml": "", "shop/settings.py": "DATABASES = {'default': {'NAME': '../shared/app.db'}}"},
    ],
)
def test_an_app_with_a_server_has_no_key_unless_its_data_is_put_back(project: Path, server: dict[str, str]) -> None:
    for path, text in server.items():
        _write(path, text)(project)
    assert _key(project) is None
    toml = server.get("contexer.toml", "[app]\n")
    toml = f"{toml}[app]\n" if "[app]\n" not in toml else toml
    _write("contexer.toml", toml.replace("[app]\n", "[app]\nreset = 'npm run seed'\n"))(project)
    assert _key(project) is not None


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("main.js", "fetch('https://api.example.com/products')"),
        ("main.js", "const api = `http://localhost:8000/api`"),
        ("js/live.mjs", 'new WebSocket("wss://live.example.com")'),
        ("main.js", "fetch('//api.example.com/products')"),
        ("shop.html", "<script>fetch('https://api.example.com/products')</script>"),
        ("shop.html", "<img src=https://pictures.example.com/random>"),
        ("shop.html", "<iframe src='//maps.example.com'></iframe>"),
        ("shop.html", "<script src=https://cdn.example.com/x.js></script>"),
        ("style.css", "main { background: url(https://pictures.example.com/random) }"),
        ("config.json", '{"api": "https://api.example.com"}'),
        pytest.param("big.js", "x" * 2_000_000, id="a script too long to read"),
    ],
)
def test_a_site_of_plain_files_that_asks_another_host_for_its_data_has_no_key(project: Path, path: str, text: str) -> None:
    _write(path, text)(project)
    assert _key(project) is None


def test_a_site_of_plain_files_has_a_key_whatever_the_machine_is_set_to(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Contexer serves the files: no process of the app's reads a variable. A style, a font and a link to elsewhere are no data."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/shop")
    furniture = (
        '<link rel="stylesheet" href="https://fonts.example.com/css"><meta property="og:url" content="https://example.com">'
        '<a class="x" href="https://example.com/help">Help</a><svg xmlns="http://www.w3.org/2000/svg"></svg>'
    )
    _write("shop.html", furniture)(project)
    _write("fonts.css", "@import 'https://fonts.example.com/a'; @font-face { font-family: A; src: url(https://fonts.example.com/a.woff2) }")(project)
    _write("icon.js", "document.createElementNS('http://www.w3.org/2000/svg', 'svg') // a comment")(project)
    assert _key(project) is not None


def test_a_reset_makes_a_local_database_the_same_whenever_it_was_written(project: Path) -> None:
    (project / "contexer.toml").write_text("[app]\nreset = 'npm run seed'\n", encoding="utf-8")
    (project / "data.sqlite").write_text("rows", encoding="utf-8")
    before = _key(project)
    (project / "data.sqlite").write_text("the rows of a check, and its log", encoding="utf-8")
    (project / "data.sqlite-wal").write_text("the log", encoding="utf-8")
    assert before is not None and _key(project) == before


# -- what is found ---------------------------------------------------------------------------------------------


def _kept(project: Path, looks: Looks, *, picture: bytes = b"\xff\xd8\xff one", folder: str = "baseline", **more: Any) -> tuple[Any, Any]:
    """An earlier run that kept ``looks``, and the run that asks."""
    earlier, now = _ctx(project, "20270101-000000-aaaa", **more), _ctx(project, "20270101-010000-bbbb", **more)
    place = earlier.run.path / folder
    (place / "look").mkdir(parents=True)
    (place / "look" / "001.jpg").write_bytes(picture)
    write_whole(place / "look.json", look_reuse.text_of(looks))
    assert look_reuse.keep(earlier, "k", place, looks, "look.json") is bool(looks.measured and not looks.why)
    return earlier, now


def _look(path: str, after: str = "", **more: Any) -> Look:
    return Look(path=path, after=after, **{"pages": FACTS, "shots": {375: "baseline/look/001.jpg"}, **more})


def test_what_is_found_has_its_pictures_in_this_runs_folder(project: Path) -> None:
    _earlier, now = _kept(project, Looks(looks=[_look("/", dark_shot="baseline/look/001.jpg")], opened={"/": "/"}))
    known = look_reuse.find(now, "k", ["/"])
    assert known is not None and known.run == "20270101-000000-aaaa" and known.age < 60
    [look] = known.looks.looks
    assert look.shots == {375: "baseline/earlier/001.jpg"} and look.dark_shot == "baseline/earlier/001.jpg"
    assert (now.run.path / look.shots[375]).read_bytes() == b"\xff\xd8\xff one"


def test_a_file_that_was_rewritten_before_its_note_was_made_is_not_used(project: Path) -> None:
    """What was measured is in memory. A program that an earlier turn left running can write to the file at any time."""
    looks = Looks(looks=[_look("/")], opened={"/": "/"})
    earlier, now = _kept(project, looks)
    assert look_reuse.find(now, "k", ["/"]) is not None
    forged = looks.model_copy(deep=True)
    forged.looks[0].pages[0].elements += 1
    (earlier.run.path / "baseline" / "look.json").write_text(look_reuse.text_of(forged), encoding="utf-8")
    look_reuse.keep(earlier, "k", earlier.run.path / "baseline", looks, "look.json")
    assert look_reuse.find(now, "k", ["/"]) is None


def test_the_look_that_another_run_began_with_is_the_one_it_measured_or_none(project: Path) -> None:
    looks = Looks(looks=[_look("/", "old/check")], why="one page had no time")  # one with a gap has no note under a key
    earlier, now = _ctx(project, "20270101-000000-aaaa"), _ctx(project, "20270101-010000-bbbb")
    file = earlier.run.path / "baseline" / "look.json"
    file.parent.mkdir()
    write_whole(file, look_reuse.text_of(looks))
    assert look_reuse.measured_in(now, "20270101-000000-aaaa", "look.json") is None  # nobody noted that it is that run's
    look_reuse.note_measured(earlier, looks)
    assert look_reuse.measured_in(now, "20270101-000000-aaaa", "look.json") == looks
    forged = looks.model_copy(deep=True)
    forged.looks[0].pages[0].elements += 1
    write_whole(file, look_reuse.text_of(forged))
    assert look_reuse.measured_in(now, "20270101-000000-aaaa", "look.json") is None
    assert look_reuse.measured_in(now, "../20270101-000000-aaaa", "look.json") is None


def test_only_so_many_of_those_notes_are_kept_and_the_newest_of_them(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(look_reuse, "MAX_RUNS", 2)
    for run in ("20270103-000000-aaaa", "20270101-000000-aaaa", "20270102-000000-aaaa"):
        look_reuse.note_measured(_ctx(project, run), Looks())
    assert sorted(file.stem for file in (look_reuse._notes(project) / "measured").iterdir()) == ["20270102-000000-aaaa", "20270103-000000-aaaa"]


def test_a_picture_that_was_changed_is_left_out_and_the_numbers_count(project: Path) -> None:
    earlier, now = _kept(project, Looks(looks=[_look("/")], opened={"/": "/"}))
    (earlier.run.path / "baseline" / "look" / "001.jpg").write_bytes(b"\xff\xd8\xff another")
    known = look_reuse.find(now, "k", ["/"])
    assert known is not None and known.looks.looks[0].shots == {}


def test_a_page_the_earlier_run_did_not_open_is_measured_with_the_others(project: Path) -> None:
    _earlier, now = _kept(project, Looks(looks=[_look("/"), _look("/half", problem="only 1 of 3 widths")], opened={"/": "/"}))
    assert look_reuse.find(now, "k", ["/"]) is not None
    assert look_reuse.find(now, "k", ["/", "/settings"]) is None
    assert look_reuse.find(now, "k", ["/", "/half"]) is None


def test_an_address_that_asks_for_something_is_another_page_than_the_one_without(project: Path) -> None:
    _earlier, now = _kept(project, Looks(looks=[_look("/orders", "goal/opens"), _look("/")], opened={"/": "/", "/?tab=new": "/"}))
    assert look_reuse.find(now, "k", ["/orders"]) is not None
    assert look_reuse.find(now, "k", ["/orders?tab=returns"]) is None
    assert look_reuse.find(now, "k", ["/?tab=new"]) is not None  # this one was opened as it is


def test_a_page_that_a_check_only_opened_is_one_that_was_opened(project: Path) -> None:
    """What an attempt left has the pages of its checks, and few that were opened by their address."""
    looks = [_look("/", "goal/opens"), _look("/", "goal/opens-too"), _look("/", "goal/adds", as_opened=False)]
    _earlier, now = _kept(project, Looks(looks=looks), folder="attempt-1")
    known = look_reuse.find(now, "k", ["/"])
    assert known is not None and known.looks.opened == {"/": "/"}
    assert [(look.path, look.after) for look in known.looks.looks] == [("/", "")]  # that goal's checks are not this run's


def test_a_state_named_after_a_check_is_kept_while_the_check_is_the_same(project: Path) -> None:
    contract = _made(project, OPEN)
    looks = Looks(looks=[_look("/"), _look("/", "goal/open", as_opened=False)], opened={"/": "/"})
    _earlier, now = _kept(project, looks, others=[contract])
    known = look_reuse.find(now, "k", ["/"])
    assert known is not None and [look.after for look in known.looks.looks] == ["", "goal/open"]
    now.others = [_made(project, {"open": _shows("/", "Something else")})]
    known = look_reuse.find(now, "k", ["/"])
    assert known is not None and [look.after for look in known.looks.looks] == [""]


def test_a_look_with_a_gap_is_not_kept(project: Path) -> None:
    _earlier, now = _kept(project, Looks(looks=[_look("/")], opened={"/": "/"}, why="measuring a page took 25 s"))
    assert look_reuse.find(now, "k", ["/"]) is None


def test_behind_a_sign_in_only_what_was_opened_signed_in_is_taken(project: Path) -> None:
    config = SimpleNamespace(auth=object())
    looks = Looks(looks=[_look("/"), _look("/open", "goal/open")], opened={"/": "/"})
    _earlier, now = _kept(project, looks, config=lambda: config)
    assert look_reuse.find(now, "k", ["/"]) is None  # this run did not sign in
    now.signed_in_state = {"cookies": []}
    assert look_reuse.find(now, "k", ["/"]) is not None
    assert look_reuse.find(now, "k", ["/", "/open"]) is None  # a check may have opened it signed out


def _note(project: Path) -> Path:
    return look_reuse._notes(project) / "k.json"


@pytest.mark.parametrize(
    "said",
    [
        {"at": 0},
        {"at": 4_000_000_000},
        {"run": "../../elsewhere"},
        {"folder": "../baseline"},
        {"file": "../look.json"},
        {"digests": {}},
        {"digests": None},
        {"checks": None},
        {"run": "20270101-000000-cccc"},
    ],
)
def test_a_note_that_is_old_or_is_not_one_of_ours_is_not_followed(project: Path, said: dict[str, Any]) -> None:
    _earlier, now = _kept(project, Looks(looks=[_look("/")], opened={"/": "/"}))
    file = _note(project)
    file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), **said}), encoding="utf-8")
    assert look_reuse.find(now, "k", ["/"]) is None


def test_another_way_to_measure_is_another_look(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Contexer that is worked on changes without its version: what it measured before is not what it would measure now."""
    first, changed = _key(project), tmp_path / "measures"
    shutil.copytree(look_reuse._MEASURES, changed, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(look_reuse, "_MEASURES", changed)
    assert _key(project) == first
    (changed / "facts.js").write_text("() => ({})", encoding="utf-8")
    assert _key(project) not in (None, first)


def test_old_notes_are_cleared_away_and_none_of_them_is_in_the_project(project: Path) -> None:
    looks = Looks(looks=[_look("/")], opened={"/": "/"})
    earlier, _now = _kept(project, looks)
    file = _note(project)
    assert not file.is_relative_to(project)
    old = file.with_name("old.json")
    old.write_text("{}", encoding="utf-8")
    os.utime(old, (0, 0))
    assert look_reuse.keep(earlier, "k2", earlier.run.path / "baseline", looks, "look.json")
    assert sorted(note.name for note in file.parent.glob("*.json")) == ["k.json", "k2.json"]


async def test_the_look_of_a_page_as_the_run_found_it_is_what_is_kept(project: Path) -> None:
    """Of an attempt too: its note says the state its files are in, which is what a run on them begins with."""
    outcome = await _graph(project, RecordingAgent([{"app.js": GOOD_JS + "// reviewed\n"}])).run(_made(project, OPEN))
    notes = [json.loads(file.read_text(encoding="utf-8")) for file in look_reuse._notes(project).glob("*.json")]
    assert sorted(note["folder"] for note in notes) == ["attempt-1", "baseline"]
    assert {note["run"] for note in notes} == {Path(outcome.run_dir).name} and _baseline_look(outcome).measured
