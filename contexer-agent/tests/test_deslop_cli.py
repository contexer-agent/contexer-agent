"""``contexer deslop``: what looks generated is listed, a person says what goes and what comes, and a run does it.

The app, the browser and the run are real; the coding agent is scripted and no model is asked unless a test installs one.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import deslop_cli
from contexer.cli.deslop_cli import read_numbers
from contexer.cli.gate_cli import print_checklist
from contexer.cli.restyle_view import look_rows
from contexer.contract import Contract, ContractStore
from contexer.contract.restyle import Item, Restyle, Today
from contexer.contract.store import AUTOMATIC_APPROVAL
from contexer.controller.prompts import restyle_brief
from contexer.crew.designer import DesignResult
from contexer.evidence.rundir import RunDir
from contexer.look.directions import CURATED, AppWords, Direction, OwnStyle, own_style, problems_of
from contexer.look.keep import kept
from contexer.look.models import Element, Finding, Look, Looks, PageFacts, Used
from contexer.look.said import SaidMeter
from contexer.look.strays import Colours, StyleValues
from contexer.verification.checks import Expectation, Locator
from tests.loop_helpers import copy_todo
from tests.test_graph_restyle import HOSTILE, WITH_BANNER
from tests.test_graph_restyle import OWN_CSS as RESTYLED
from tests.test_graph_restyle import SLOP_CSS as BANNER_CSS
from tests.test_look_cli import PLAIN

# A colour the app chose for what can be used: the todo app alone has greys and a system font, which is no style to go back to.
BUTTONS = "button { background: #0f766e; color: #fff; border: 0; padding: 8px 12px; }\n"
SLOP_CSS, OWN_CSS = BANNER_CSS + BUTTONS, RESTYLED + BUTTONS


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """The todo app with a banner in a purple gradient, no contract, and no other page."""
    made = copy_todo(tmp_path)
    shutil.rmtree(made / ".contexer")
    (made / "index.html").write_text(WITH_BANNER, encoding="utf-8")
    (made / "style.css").write_text(SLOP_CSS, encoding="utf-8")
    return made


@pytest.fixture(autouse=True)
def crew(monkeypatch: pytest.MonkeyPatch) -> Any:
    """No model unless a test installs one, and a person at the terminal: a test's input is what they type."""
    monkeypatch.setattr("contexer.cli.run_cli.compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr("contexer.cli.run_cli.is_interactive", lambda: True)
    monkeypatch.setattr("contexer.cli.deslop_cli.is_interactive", lambda: True)

    def install(model: Any) -> Any:
        monkeypatch.setattr("contexer.cli.run_cli.crew_model", lambda *_a, **_k: model)
        return model

    install(None)
    return install


def _joined(text: str) -> str:
    """Without any white space: a path is broken at the end of a line."""
    return _plain(text).replace(" ", "")


def _turns(tmp_path: Path, *turns: dict[str, str | None]) -> str:
    path = tmp_path / f"turns-{len(list(tmp_path.glob('turns-*.json')))}.json"
    path.write_text(json.dumps(list(turns)), encoding="utf-8")
    return str(path)


def _deslop(project: Path, *args: str, input: str | None = None) -> Any:
    return CliRunner().invoke(cli, ["deslop", "--dir", str(project), *args], input=input)


def _built(project: Path, tmp_path: Path, *args: str, input: str | None = None, css: str = OWN_CSS) -> Any:
    return _deslop(project, "--agent", "scripted", "--model", _turns(tmp_path, {"style.css": css}), *args, input=input)


def _contracts(project: Path) -> list[Contract]:
    return ContractStore(project).list()


def _css(project: Path) -> str:
    return (project / "style.css").read_text(encoding="utf-8")


def _numbers(output: str) -> dict[int, str]:
    """The numbered list of what was found."""
    listed = re.sub(r"\x1b\[[0-9;]*m", "", output).split("What stands out", 1)[1]
    return {int(number): said for number, said in re.findall(r"(?m)^ {2} ?(\d+)  (\S.*)$", listed)}


# -- the list ------------------------------------------------------------------------------------------------------


def test_a_dry_run_lists_what_stands_out_and_starts_nothing(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.cli.run_cli.create_agent", lambda *_a, **_k: pytest.fail("no agent is needed for a list"))
    result = _deslop(project, "--dry-run", "--plain")
    assert result.exit_code == 0, result.output
    listed = _numbers(result.output)
    assert list(listed) == list(range(1, len(listed) + 1)) and any("gradient" in said for said in listed.values()), result.output
    assert _contracts(project) == [] and _css(project) == SLOP_CSS


def test_nothing_that_stands_out_is_said_and_is_a_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clean = tmp_path / "notes"
    clean.mkdir()
    (clean / "index.html").write_text(PLAIN % "", encoding="utf-8")
    monkeypatch.setattr("contexer.cli.deslop_cli.drive", lambda *_a, **_k: pytest.fail("there is nothing to build"))
    result = _deslop(clean, "--agent", "scripted", "--model", _turns(tmp_path, {}))
    assert result.exit_code == 0 and "Nothing" in result.output, result.output
    assert _contracts(clean) == []


def test_the_list_as_json_has_the_numbers_and_keeps_page_text_apart(project: Path) -> None:
    page = WITH_BANNER.replace("Take the tour", HOSTILE)
    (project / "index.html").write_text(page, encoding="utf-8")
    result = _deslop(project, "--dry-run", "--json")
    assert result.exit_code == 0, result.output
    found = json.loads(result.stdout)["findings"]
    assert [one["number"] for one in found] == list(range(1, len(found) + 1))
    assert "purple-gradient" in {one["rule"] for one in found}
    assert not any(HOSTILE in one["said"] for one in found)


@pytest.mark.parametrize(
    ("options", "config", "opened"),
    [((), "", False), (("--linked",), "", True), ((), "[look]\nlinked_pages = 4\n", True), (("--no-linked",), "[look]\nlinked_pages = 4\n", False)],
)
def test_a_page_that_is_only_linked_to_is_opened_when_a_person_asks_for_it(options: tuple[str, ...], config: str, opened: bool, project: Path) -> None:
    """To open a page can change something in an app, so it is not done unasked, and a list that leaves pages out says so."""
    (project / "index.html").write_text(WITH_BANNER.replace("</body>", "<a href=/about.html>About</a></body>"), encoding="utf-8")
    (project / "about.html").write_text(WITH_BANNER, encoding="utf-8")
    with (project / "contexer.toml").open("a", encoding="utf-8") as kept:
        kept.write("\n" + config)
    result = _deslop(project, "--dry-run", "--plain", *options)
    said = _plain(result.output)
    assert result.exit_code == 0, result.output
    assert ("Because of a link /about.html" in said) is opened, said
    assert ("1 more page is linked to and was not opened: --linked opens such pages too" in said) is (not opened and not options), said
    # The one style sheet of a small app is that of every page: what is replaced here is replaced there, unseen.
    assert ("A page that shares a style sheet with these changes with them, and is not measured after it" in said) is (not opened and not options), said


def test_a_page_at_two_addresses_is_listed_once(project: Path) -> None:
    """The todo app links to nothing, so it is asked for by both its names."""
    twice = json.loads(_deslop(project, "/", "index.html", "--dry-run", "--json").stdout)
    once = json.loads(_deslop(project, "/", "--dry-run", "--json").stdout)
    assert [page["path"] for page in twice["pages"]] == ["/", "/index.html"]
    assert [(one["rule"], one["seen"]) for one in twice["findings"]] == [(one["rule"], one["seen"]) for one in once["findings"]]


@pytest.mark.parametrize("args", [("--dry-run",), ("--yes",)], ids=["list", "run"])
def test_the_json_holds_no_character_a_terminal_obeys(project: Path, tmp_path: Path, args: tuple[str, ...]) -> None:
    """A page says its own address. 0x9b begins an order to a terminal, and U+202E turns the rest of a line round."""
    moved = "<script>history.replaceState(0, '', '/a%C2%9B31m%E2%80%AEb')</script></body>"
    (project / "index.html").write_text(WITH_BANNER.replace("</body>", moved), encoding="utf-8")
    result = _built(project, tmp_path, *args, "--json") if "--yes" in args else _deslop(project, *args, "--json")
    listed = json.loads(result.stdout if "--dry-run" in args else result.stdout.splitlines()[0])
    assert [one["path"] for one in listed["pages"]] == ["/a\x9b31m\u202eb"], result.stdout
    assert result.stdout.isascii()


def _page_of(path: str, *, whole: bool = True) -> Look:
    pages = [PageFacts(width=width, height=800, elements=9) for width in (375, 768, 1280)]
    return Look(path=path, pages=pages, texts=["Plan your day", "Take the tour"], unfinished=not whole)


def _stands_out(path: str, said: str, rule: str = "purple-gradient") -> Finding:
    return Finding(rule=rule, family="slop", path=path, widths=[1280], said=said, elements=["section.banner"])


@pytest.mark.parametrize(
    ("start_whole", "index_whole", "start", "index", "twice"),
    [
        (True, True, ["12 gradients"], ["12 gradients"], {"/index.html": "/"}),
        (False, True, ["11 gradients"], ["12 gradients"], {"/": "/index.html"}),
        (True, False, ["12 gradients"], ["11 gradients"], {"/index.html": "/"}),
        (True, False, ["12 gradients"], [], {"/index.html": "/"}),
        (False, False, ["11 gradients"], ["12 gradients"], {"/index.html": "/"}),
        (True, True, ["A gradient, #7c3aed"], ["A gradient, #0f766e"], {}),
    ],
    ids=["the-same", "start-cut-short", "index-cut-short", "index-showed-nothing", "both-cut-short", "in-other-colours"],
)
def test_a_page_at_two_addresses_is_one_also_when_one_was_not_measured_in_full(
    start_whole: bool, index_whole: bool, start: list[str], index: list[str], twice: dict[str, str]
) -> None:
    """A page that took too long shows fewer of the same things. The one that was seen whole is the one to list."""
    looks = Looks(looks=[_page_of("/", whole=start_whole), _page_of("/index.html", whole=index_whole)])
    listed = [_stands_out("/", said) for said in start] + [_stands_out("/index.html", said) for said in index]
    assert deslop_cli._twice(listed, looks) == twice


def test_two_pages_with_the_same_words_and_other_things_that_stand_out_are_two() -> None:
    looks = Looks(looks=[_page_of("/", whole=False), _page_of("/plain.html")])
    listed = [_stands_out("/", "A gradient"), _stands_out("/plain.html", "A glow", "glow")]
    assert deslop_cli._twice(listed, looks) == {}


def _outline_fails(monkeypatch: pytest.MonkeyPatch, fails: Any) -> None:
    """The outline comes back empty when the browser is busy: ``fails`` says for which opening, by its number and its address."""
    from contexer.look import said

    real, count = said.capture_ui_snapshot, [0]

    async def capture(page: Any, limit: Any = None) -> str:
        count[0] += 1
        return "" if fails(count[0], page.url) else await real(page, limit)

    monkeypatch.setattr(said, "capture_ui_snapshot", capture)


def test_a_page_at_two_addresses_is_one_also_when_its_outline_could_not_be_read(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen live: one list had every finding of the start page twice, and the next one, on the same files, had not."""
    _outline_fails(monkeypatch, lambda _n, url: url.endswith("index.html"))
    twice = json.loads(_deslop(project, "/", "index.html", "--dry-run", "--json").stdout)
    assert twice["findings"] and not [one["seen"] for one in twice["findings"] if "/index.html" in one["seen"]]


def test_what_the_project_allows_is_not_on_the_list(project: Path) -> None:
    (project / "contexer.toml").write_text('[look]\nmode = "off"\nallow = ["purple-gradient", "gradient"]\n', encoding="utf-8")
    result = _deslop(project, "--dry-run", "--json")
    assert result.exit_code == 0, result.output
    assert not {"purple-gradient", "gradient"} & {one["rule"] for one in json.loads(result.stdout)["findings"]}


def test_an_app_that_does_not_answer_is_exit_3_and_spends_nothing(project: Path, tmp_path: Path) -> None:
    result = _built(project, tmp_path, "--url", "http://127.0.0.1:9", "--yes")
    assert result.exit_code == 3 and "Not measured" in result.output, result.output
    assert _contracts(project) == []


# -- options that cannot be -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (["--json"], "--json cannot stop to ask"),
        (["--json", "--plain", "--yes"], "two forms of output"),
        (["--style", "own", "--pick", "2"], "--pick"),
        (["--style", "own", "--like", "a printed timetable"], "--like"),
        (["--like", "https://ann:hunter2@shop.example/look"], "takes words"),
        (["--like", "ann:hunter2@shop.example"], "takes words"),
        (["--like", "linear.app"], "takes words"),
        (["--like", "style.css"], "takes words"),  # a file of the project
        (["--like", "a printed timetable", "--yes"], "no model"),
        (["--style", "purple"], "own or fresh"),
        (["--dry-run", "--pr"], "--dry-run"),
        (["--yes", "--url", "https://shop.example.com"], "shop.example.com"),
    ],
)
def test_options_that_do_not_go_together_are_refused_before_the_app_is_opened(project: Path, tmp_path: Path, args: list[str], why: str) -> None:
    result = _built(project, tmp_path, *args)
    assert result.exit_code == 2 and why in _plain(result.output), result.output
    assert not (project / ".contexer").exists() and "hunter2" not in result.output


def test_a_folder_that_is_not_there_is_not_made(tmp_path: Path) -> None:
    for args in (("--dry-run",), ("--yes", "--agent", "scripted", "--model", _turns(tmp_path, {}))):
        result = _deslop(tmp_path / "typo", *args)
        assert result.exit_code == 2 and "typo" in _joined(result.output), result.output
        assert not (tmp_path / "typo").exists()


def test_a_page_the_app_does_not_have_is_named(project: Path) -> None:
    result = _deslop(project, "nope", "--dry-run", "--plain")
    out = _plain(result.output)
    assert result.exit_code == 3 and "/nope" in out and "doctor" not in out, result.output


def test_a_page_is_a_path_of_the_app(project: Path) -> None:
    assert _deslop(project, "https://example.com/a", "--dry-run").exit_code == 2


def test_an_agent_that_is_not_installed_is_said_before_the_app_is_opened(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.cli.run_cli.agent_not_installed", lambda *_a, **_k: ("codex is not installed", "install it."))
    result = _deslop(project, "--agent", "codex")
    assert result.exit_code == 2 and "codex is not installed" in result.output
    assert not (project / ".contexer").exists()


# -- numbers taken off the list ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "off"),
    [
        ("", set()),
        ("not 3 5", {3, 5}),
        ("not 3, 5 and 6", {3, 5, 6}),
        ("NOT 2-4", {2, 3, 4}),
        ("only 1 7", {2, 3, 4, 5, 6}),
        ("all", set()),
        ("none", {1, 2, 3, 4, 5, 6, 7}),
        ("Nothing", {1, 2, 3, 4, 5, 6, 7}),
        ("all 3", None),
        ("3 5", None),  # to go, or to stay? Nobody can tell
        ("not 9", None),
        ("not", None),
        ("not 5-2", None),
        ("yes", None),
        ("not 3 please", None),
    ],
)
def test_numbers_are_taken_off_in_words_that_can_mean_one_thing(typed: str, off: set[int] | None) -> None:
    assert read_numbers(typed, 7) == off


# -- it is done -------------------------------------------------------------------------------------------------------


def test_a_person_is_shown_the_list_the_look_and_what_stays_and_the_run_does_the_rest(project: Path, tmp_path: Path) -> None:
    (project / "DESIGN.md").write_text("Plain.\n", encoding="utf-8")
    result = _built(project, tmp_path, input="\n1\ny\n")
    out = _plain(result.output)
    assert result.exit_code == 0, result.output
    assert _css(project) == OWN_CSS
    [made] = _contracts(project)
    assert made.status == "approved" and made.approval is not None and made.approval.by != AUTOMATIC_APPROVAL
    assert made.restyle is not None and made.restyle.style == "own" and made.restyle.guide == "DESIGN.md"
    assert made.restyle.pages == ["/"] and "purple-gradient" in {item.rule for item in made.restyle.remove}
    assert made.restyle.direction is not None and made.restyle.direction.source == "own"
    # What stays: the heading and the controls, seen to be there on the untouched app.
    [check] = [criterion.check for criterion in made.criteria]
    assert check is not None and {"Todo", "Take the tour"} <= {one.target.name for one in check.expect if one.target is not None}
    assert "What stays" in out and "Take the tour" in out
    assert out.index("What stands out") < out.index("What stays") < out.index("Approved") < out.index("1 of 1 thing approved to go is gone.")


def test_neither_the_person_nor_the_coding_agent_is_told_a_ground_nobody_measured(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    css = SLOP_CSS + "body { background: linear-gradient(135deg, #667eea, #764ba2); color: #fff; }\nheader b { background: #fde68a; color: #1a1a1a; }\n"
    (project / "style.css").write_text(css, encoding="utf-8")
    page = WITH_BANNER.replace("<h1>Todo</h1>", "<header><b>Beta</b> <b>New</b></header><h1>Todo</h1>")
    assert page != WITH_BANNER
    (project / "index.html").write_text(page, encoding="utf-8")
    monkeypatch.setattr("contexer.cli.deslop_cli.drive", lambda *_a, **_k: None)
    result = _built(project, tmp_path, "--style", "own", "--yes")
    assert result.exit_code == 0, result.output
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.today is not None and made.restyle.today.page == ""
    assert "#fde68a" not in restyle_brief(made.restyle)
    shown = _plain(result.output).split("What comes instead")[1]
    assert "accent #0f766e" in shown and "#fde68a" not in shown and "page #" not in shown, result.output


@pytest.mark.parametrize("times", [1, 2, None])
def test_the_coding_agent_is_told_no_value_of_the_app_that_was_only_guessed(times: int | None, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen live, on a busy computer: the page "stood on" the colour of a label, and the buttons got a colour that came from it."""
    reads, tries = SaidMeter._reads, []

    async def busy(self: SaidMeter, page: Any, said: Any) -> None:
        tries.append(1)
        if times and len(tries) <= times:
            raise TimeoutError
        await reads(self, page, said)
        if times is None:  # everything but what the page is made of
            said.parts = None

    monkeypatch.setattr(SaidMeter, "_reads", busy)
    monkeypatch.setattr("contexer.cli.deslop_cli.drive", lambda *_a, **_k: None)
    result = _built(project, tmp_path, "--style", "own", "--yes")
    assert result.exit_code == 0, result.output
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.style == "own"
    brief = restyle_brief(made.restyle)
    assert (made.restyle.direction is None, made.restyle.today is None, "What things stand on" not in brief) == ((times is None,) * 3)
    assert "The look to keep: the app's own, as it is." in brief
    assert ("could not be read" in _plain(result.output)) == (times is None), result.output


def test_what_a_person_takes_off_the_list_is_not_in_the_contract(project: Path, tmp_path: Path) -> None:
    listed = _numbers(_deslop(project, "--dry-run", "--plain").output)
    [gradient] = [number for number, said in listed.items() if "purple" in said.lower() and "gradient" in said.lower()]
    result = _built(project, tmp_path, input=f"3 5 what\nonly {gradient}\n1\nn\n")
    assert result.exit_code == 2 and "Not approved" in result.output, result.output
    [made] = _contracts(project)
    assert made.status == "draft" and made.restyle is not None
    assert [item.rule for item in made.restyle.remove] == ["purple-gradient"]
    assert _css(project) == SLOP_CSS


def test_taking_everything_off_the_list_ends_there(project: Path, tmp_path: Path) -> None:
    many = len(_numbers(_deslop(project, "--dry-run", "--plain").output))
    result = _built(project, tmp_path, input=f"not 1-{many}\n")
    assert result.exit_code == 0 and "Nothing" in result.output, result.output
    assert _contracts(project) == [] and _css(project) == SLOP_CSS


def test_yes_takes_the_list_and_the_apps_own_style_and_is_recorded_as_read_by_nobody(project: Path, tmp_path: Path) -> None:
    result = _built(project, tmp_path, "--yes")
    assert result.exit_code == 0, result.output
    [made] = _contracts(project)
    assert made.approval is not None and made.approval.by == AUTOMATIC_APPROVAL
    assert made.restyle is not None and made.restyle.style == "own"
    # What the app has by role is approved with it: the coding agent takes a replacement from there.
    assert made.restyle.today is not None and (made.restyle.today.page, made.restyle.today.panels) == ("#f5f5f4", ["#ffffff"])
    out = _plain(result.output)
    assert "The app as it is, without what goes" in out and "Your own, The app" not in out


def test_where_nobody_is_at_the_terminal_nothing_is_approved(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.cli.deslop_cli.is_interactive", lambda: False)
    result = _built(project, tmp_path)
    out = _plain(result.output)
    assert result.exit_code == 2 and "not a terminal" in out and "--yes" in out and "--dry-run" in out, result.output
    assert not (project / ".contexer").exists() and _css(project) == SLOP_CSS  # said before the app is opened: no draft is left


def test_an_agent_that_changes_nothing_ends_for_a_person(project: Path, tmp_path: Path) -> None:
    result = _deslop(project, "--yes", "--attempts", "1", "--agent", "scripted", "--model", _turns(tmp_path, {"notes.txt": "All done!\n"}))
    assert result.exit_code not in (0, 3), result.output
    assert "still there" in _plain(result.output)


def test_a_run_as_json_is_one_event_a_line_and_the_first_is_the_list(project: Path, tmp_path: Path) -> None:
    result = _built(project, tmp_path, "--yes", "--json")
    assert result.exit_code == 0, result.output
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert events[0]["event"] == "deslop" and events[0]["findings"] and events[-1]["event"] == "end"
    assert (events[1]["event"], events[1]["style"], events[1]["look"]) == ("approved", "own", "")


# -- what is asked in between: the app was read before, and the run is only written down --------------------------------


class _Asked:
    """The Designer and the run, as they were called."""

    def __init__(self) -> None:
        self.rounds: list[DesignResult] = []
        self.wishes: list[str] = []
        self.given: list[dict[str, Any]] = []
        self.driven: list[dict[str, Any]] = []

    def answers(self, *rounds: DesignResult) -> _Asked:
        self.rounds = list(rounds)
        return self

    async def design(self, _model: Any, **given: Any) -> DesignResult:
        self.wishes.append(given["wish"])
        self.given.append(given)
        return self.rounds.pop(0) if self.rounds else DesignResult([], "ok")


@pytest.fixture
def asked(project: Path, monkeypatch: pytest.MonkeyPatch) -> _Asked:
    calls = _Asked().answers(DesignResult(list(CURATED[:3]), "ok"))
    page = PageFacts(width=1280, height=800, elements=20)
    looks = Looks(looks=[Look(path="/", pages=[page], texts=["Todo"])], widths=[1280])

    def read(*_a: Any, **_k: Any) -> Any:
        listed = [_stands_out("/", "A purple gradient on 1 element"), _stands_out("/", "A glow on 2 elements", "glow")]
        checks = kept({"/": '- heading "Todo" [level=1]\n- button "Add"'})
        return deslop_cli._Found(RunDir.create(project), looks=looks, listed=listed, checks=checks, opens={"/": "/"}, words=AppWords(headings=["Todo"]))

    monkeypatch.setattr(deslop_cli, "_read_the_app", read)
    monkeypatch.setattr(deslop_cli, "design", calls.design)
    monkeypatch.setattr(deslop_cli, "drive", lambda *_a, **given: calls.driven.append(given))
    return calls


def test_when_there_are_no_more_looks_the_designer_is_not_asked_again(project: Path, tmp_path: Path, asked: _Asked) -> None:
    """Seven times "more" were seven rounds of a paid model that had nothing left to say."""
    result = _built(project, tmp_path, "--style", "fresh", input="\nmore\nmore\nmore\n2\nn\n")
    assert result.exit_code == 2 and len(asked.wishes) == 2, result.output
    assert _plain(result.output).count("There are no more looks") == 3
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.direction is not None and made.restyle.direction.name == CURATED[1].name


class _OneLoop:
    """A model whose connection belongs to the event loop that used it first, as one of langchain-openai has it since 1.8.2."""

    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.closed_in: asyncio.AbstractEventLoop | None = None
        self.root_async_client = self

    async def ask(self) -> None:
        self.loop = self.loop or asyncio.get_running_loop()
        if self.loop is not asyncio.get_running_loop():
            raise RuntimeError("Event loop is closed")

    async def close(self) -> None:
        self.closed_in = asyncio.get_running_loop()


@pytest.mark.parametrize("shared", [True, False])
def test_a_connection_the_model_of_the_run_has_too_is_left_open(shared: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen live with an older library, which gives all models one: "The Reviewer did not finish (Connection error.)"."""

    async def design(model: _OneLoop, **_k: Any) -> DesignResult:
        await model.ask()
        return DesignResult(list(CURATED[:3]), "ok")

    monkeypatch.setattr(deslop_cli, "design", design)
    one, of_the_run = _OneLoop(), _OneLoop()
    one._client, of_the_run._client = object(), object()  # type: ignore[attr-defined]
    if shared:
        one._client = of_the_run._client  # type: ignore[attr-defined]
    assert asyncio.run(deslop_cli._designed(of_the_run, one)).status == "ok"
    assert (one.closed_in is None) == shared and of_the_run.closed_in is None


@pytest.mark.parametrize(
    ("today", "said"),
    [
        (Today(text_font="Lora", page="#fbfaf6"), False),
        (Today(text_font="Lora"), True),  # a gradient, or a flat purple that goes: it does stand on a flat colour then
        (Today(text_font="Lora", page="#2563eb"), True),  # one in the middle, on which no sample can be drawn
        (Today(), True),  # nobody could read what it stands on
    ],
)
def test_the_sample_of_the_own_look_is_said_to_stand_on_another_ground(today: Today, said: bool, tmp_path: Path) -> None:
    own = CURATED[0].model_copy(update={"source": "own", "light": CURATED[0].light.model_copy(update={"paper": "#fbfaf6"})})
    out = io.StringIO()
    console = Console(file=out, width=200)
    deslop_cli._print_looks(console, [own, CURATED[1]], DesignResult([own, CURATED[1]], "ok"), tmp_path / "looks.html", today)
    assert ("The sample of your own look is drawn on a plain ground." in out.getvalue()) == said
    assert "no flat colour" not in out.getvalue()


def test_the_own_look_is_shown_with_every_corner_the_app_has() -> None:
    own = CURATED[0].model_copy(update={"source": "own", "radius": 10})
    shown = lambda corners: look_rows(Console(), own, Today(corners=corners))[-1][1]  # noqa: E731
    assert "corners 10, 12.5 and 18 px" in shown(["10px", "pill", "18px", "12.5px"])
    assert "corners 10 px" in shown(["10px", "pill"]) and "corners 10 px" in shown([])


def test_the_designer_can_be_asked_again_and_the_run_can_still_ask_its_model(project: Path, tmp_path: Path, asked: _Asked, monkeypatch: pytest.MonkeyPatch) -> None:
    """Seen live in a new installation: after "more" or a wish "the designer agent could not be reached", each time."""
    given: list[Any] = []
    asked_ones: list[_OneLoop] = []

    async def design(model: _OneLoop, **_k: Any) -> DesignResult:
        await model.ask()
        asked_ones.append(model)
        return DesignResult(list(CURATED[:3]), "ok")

    monkeypatch.setattr("contexer.cli.run_cli.crew_model", lambda *_a, **_k: _OneLoop())
    monkeypatch.setattr(deslop_cli, "design", design)
    monkeypatch.setattr(deslop_cli, "drive", lambda _console, ready, *_a, **_k: given.append(ready.model))
    result = _built(project, tmp_path, "--style", "fresh", input="\nmore\nlike a bus ticket\n1\ny\n")
    assert result.exit_code == 0, (result.output, result.exception)
    [model] = given
    asyncio.run(model.ask())
    assert len(asked_ones) == 3 and all(one.closed_in is one.loop for one in asked_ones)
    assert model.closed_in is None


@pytest.mark.parametrize(("typed", "wish"), [("brutalist", "brutalist"), ("like a bus ticket", "like a bus ticket")])
def test_any_other_word_is_what_it_should_look_like(project: Path, tmp_path: Path, asked: _Asked, typed: str, wish: str) -> None:
    asked.answers(DesignResult(list(CURATED[:3]), "ok"), DesignResult(_by_a_model(*CURATED[3:6]), "ok"))
    result = _built(project, tmp_path, "--style", "fresh", input=f"\n9\nhttps://ann:hunter2@shop.example\n{typed}\n1\nn\n")
    assert result.exit_code == 2 and asked.wishes == ["", wish], result.output
    assert "'9' is not one of these" in _plain(result.output) and "takes words" in _plain(result.output)
    assert "https" not in result.output.split("takes words", 1)[1]
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.wish == wish


@pytest.mark.parametrize(
    ("typed", "by_wish", "look"),
    [("", True, "own"), ("brown bags, warm\n", True, CURATED[3].name), ("more\n", True, CURATED[3].name), ("brown bags, warm\n", False, "own")],
    ids=["at once", "after a wish", "after more", "after a wish nobody read"],
)
def test_enter_is_the_first_of_the_looks_that_were_asked_for(
    project: Path, tmp_path: Path, asked: _Asked, monkeypatch: pytest.MonkeyPatch, typed: str, by_wish: bool, look: str
) -> None:
    """It was the app as it is, also for who had just said what it should look like instead (#527)."""
    own = CURATED[8].model_copy(update={"source": "own"})
    monkeypatch.setattr(deslop_cli, "own_style", lambda *_a: OwnStyle(own))
    asked.answers(DesignResult(list(CURATED[:3]), "ok"), DesignResult(list(CURATED[3:6]), "ok", by_wish=by_wish))
    result = _built(project, tmp_path, input=f"\n{typed}\nn\n")
    assert result.exit_code == 2, result.output
    assert f"Which one? [{1 if look == 'own' else 2}]:" in _plain(result.output).split("4 looks to choose from")[-1], result.output
    [made] = _contracts(project)
    assert made.restyle is not None and (made.restyle.direction.name if made.restyle.style == "fresh" and made.restyle.direction else "own") == look


def _by_a_model(*looks: Direction) -> list[Direction]:
    return [look.model_copy(update={"source": "model"}) for look in looks]


def test_enter_stays_with_the_new_looks_when_words_or_more_bring_nothing(project: Path, tmp_path: Path, asked: _Asked, monkeypatch: pytest.MonkeyPatch) -> None:
    own = CURATED[8].model_copy(update={"source": "own"})
    monkeypatch.setattr(deslop_cli, "own_style", lambda *_a: OwnStyle(own))
    unread = DesignResult(list(CURATED[3:6]), "no_model", by_wish=False)
    asked.answers(DesignResult(list(CURATED[:3]), "ok"), unread, DesignResult(list(CURATED[5:8]), "no_model", by_wish=False), DesignResult([], "no_model"))
    result = _built(project, tmp_path, input="\nbrown bags\nmore\nstill browner\n\nn\n")
    # At first the app as it is, and after words nobody read. Others that were asked for are the new ones, and stay it.
    assert re.findall(r"Which one\? \[(\d)\]", _plain(result.output)) == ["1", "1", "2", "2"], result.output
    assert [(one["wish"], one["anew"]) for one in asked.given] == [
        ("", False), ("brown bags", True), ("brown bags", False), ("still browner; before that: brown bags", True),
    ]  # fmt: skip
    assert [[look.name for look in one["sheet"]] for one in asked.given[:2]] == [[], [own.name, *(look.name for look in CURATED[:3])]]


def test_what_was_said_before_is_not_forgotten_with_the_next_words(project: Path, tmp_path: Path, asked: _Asked) -> None:
    """Seen live: "the third one, but with a green button" was all that the coding agent and the Designer were told, and the
    old grocer's shop was gone."""
    asked.answers(*(DesignResult(_by_a_model(*CURATED[n : n + 3]), "ok") for n in (0, 3, 6, 9)))
    result = _built(project, tmp_path, "--like", "a grocer's shop", input="\nwarmer\nmore\nthe third one, but green\n1\nn\n")
    all_of_it = "the third one, but green; before that: warmer; before that: a grocer's shop"
    assert asked.wishes == ["a grocer's shop", "warmer; before that: a grocer's shop", "warmer; before that: a grocer's shop", all_of_it], result.output
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.wish == all_of_it
    brief = restyle_brief(made.restyle)
    assert all_of_it in brief and "while they chose among several looks" in brief


@pytest.mark.parametrize("json_too", [(), ("--json",)])
def test_a_look_with_a_number_there_is_not_is_not_another_one(project: Path, tmp_path: Path, asked: _Asked, crew: Any, json_too: tuple[str, ...]) -> None:
    """Of two looks `--pick 3 --yes` took the first and said nothing of it."""
    crew(object())
    asked.answers(DesignResult(_by_a_model(*CURATED[:2]), "ok"))
    result = _built(project, tmp_path, "--like", "brown bags", "--pick", "3", "--yes", *json_too)
    assert result.exit_code == 2 and asked.driven == [] and _contracts(project) == [], result.output
    assert "there are 2 new looks and no number 3" in _plain(result.output)


def test_at_a_terminal_such_a_number_is_asked_about(project: Path, tmp_path: Path, asked: _Asked) -> None:
    asked.answers(DesignResult(_by_a_model(CURATED[4]), "ok"))
    result = _built(project, tmp_path, "--like", "brown bags", "--pick", "3", input="\n1\nn\n")
    out = _plain(result.output)
    assert "There is 1 new look and no number 3" in out and "1 look to choose from" in out and "1 · more" in " ".join(out.split()), result.output
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.direction is not None and made.restyle.direction.name == CURATED[4].name


@pytest.mark.parametrize(("source", "wish"), [("curated", ""), ("model", "brown bags")])
def test_the_words_go_only_with_a_look_that_was_made_from_them(project: Path, tmp_path: Path, asked: _Asked, source: str, wish: str) -> None:
    """ "In your words: brown bags" stood over a look of the fixed list, and the coding agent was told both."""
    looks = _by_a_model(*CURATED[:3]) if source == "model" else list(CURATED[:3])
    asked.answers(DesignResult(looks, "ok", by_wish=source == "model"))
    result = _built(project, tmp_path, "--like", "brown bags", input="\n1\nn\n")
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.wish == wish, result.output


@pytest.mark.parametrize("typed", ["q", "quit", "no"])
def test_a_person_can_stop_at_every_question(project: Path, tmp_path: Path, asked: _Asked, typed: str) -> None:
    asked.answers(DesignResult(list(CURATED[:3]), "ok", steps=1, tokens_in=900, tokens_out=300, cost_usd=0.0123))
    result = _built(project, tmp_path, "--style", "fresh", input=f"\n{typed}\n")
    assert result.exit_code == 2 and "nothing was changed" in _plain(result.output) and "$0.0123" in _plain(result.output).split("Which one?")[1], result.output
    assert _contracts(project) == [] and asked.driven == []
    result = _built(project, tmp_path, "--style", "fresh", input="q\n")
    assert result.exit_code == 2 and "nothing was changed" in _plain(result.output) and _contracts(project) == []


def test_ctrl_c_at_the_approval_says_what_is_left_as_a_no_does(project: Path, tmp_path: Path, asked: _Asked) -> None:
    """Click ends both a Ctrl+C and the end of what is typed in the same way. It said "Aborted." and left a draft nobody was told of."""
    asked.answers(DesignResult(list(CURATED[:3]), "ok", steps=1, tokens_in=900, tokens_out=300, cost_usd=0.0123))
    result = _built(project, tmp_path, "--style", "fresh", input="\n1\n")
    said = _plain(result.output).split("Have the coding agent do this?")[1]
    [made] = _contracts(project)
    assert result.exit_code == 130 and made.status == "draft" and asked.driven == [], result.output
    assert "nothing was changed" in said and "$0.0123" in said and "Aborted" not in said
    assert f"contexer run --contract {made.id}" in said and f"contexer contract remove {made.id}" in said


@pytest.mark.parametrize("typed", ["", "\n"], ids=["what-goes", "which-look"])
def test_ctrl_c_at_a_question_before_that_leaves_nothing_and_says_so(project: Path, tmp_path: Path, asked: _Asked, typed: str) -> None:
    result = _built(project, tmp_path, "--style", "fresh", input=typed)
    assert result.exit_code == 130 and "nothing was changed" in _plain(result.output) and "Aborted" not in result.output, result.output
    assert _contracts(project) == [] and asked.driven == []


def test_the_json_says_which_look_comes(project: Path, tmp_path: Path, asked: _Asked) -> None:
    result = _built(project, tmp_path, "--style", "fresh", "--pick", "2", "--yes", "--json")
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert [one["event"] for one in events] == ["deslop", "approved"], result.output
    [made] = _contracts(project)
    assert events[1] == {"event": "approved", "contract": made.id, "reviewed": False, "style": "fresh", "look": CURATED[1].name, "things": 2, "pages": 1}


def test_all_and_none_are_answers_too(project: Path, tmp_path: Path, asked: _Asked) -> None:
    none = _built(project, tmp_path, "--style", "fresh", input="none\n")
    assert none.exit_code == 0 and "Nothing was left on the list" in none.output and asked.wishes == []
    _built(project, tmp_path, "--style", "fresh", input="all\n1\nn\n")
    [made] = _contracts(project)
    assert made.restyle is not None and len(made.restyle.remove) == 2


def test_what_the_designer_cost_is_in_the_run_and_is_said_when_there_is_none(project: Path, tmp_path: Path, asked: _Asked) -> None:
    def twice() -> list[DesignResult]:
        return [DesignResult(list(CURATED[n : n + 3]), "ok", steps=1, tokens_in=900, tokens_out=300, cost_usd=0.0123, model="m") for n in (0, 3)]

    asked.answers(*twice())
    result = _built(project, tmp_path, "--style", "fresh", input="\nmore\n1\nn\n")
    assert result.exit_code == 2 and "$0.0246" in _plain(result.output).split("Not approved")[1], result.output
    asked.answers(*twice())
    _built(project, tmp_path, "--style", "fresh", input="\nmore\n1\ny\n")
    [row] = asked.driven[0]["spent"]
    assert (row.agent, row.steps, row.tokens_in, row.tokens_out, row.model) == ("designer", 2, 1800, 600, "m") and row.cost_usd == pytest.approx(0.0246)


def test_words_that_chose_nothing_are_said_and_with_yes_nothing_is_built_on_them(project: Path, tmp_path: Path, asked: _Asked, crew: Any) -> None:
    said = "The designer agent took too long, so your words did not choose these looks."
    asked.answers(DesignResult(list(CURATED[:3]), "timeout", [said], by_wish=False))
    crew(object())
    result = _built(project, tmp_path, "--like", "a printed timetable", "--yes")
    assert result.exit_code == 2 and "did not choose" in _plain(result.output), result.output
    assert _contracts(project) == [] and asked.driven == []
    asked.answers(DesignResult(list(CURATED[:3]), "timeout", [said], by_wish=False))
    result = _built(project, tmp_path, "--like", "a printed timetable", input="\n1\ny\n")
    assert result.exit_code == 0 and "did not choose" in _plain(result.output) and len(asked.driven) == 1, result.output


def test_the_daily_allowance_is_said_before_the_approval(project: Path, tmp_path: Path, asked: _Asked, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deslop_cli, "say_quota", lambda console, *_a, **_k: console.print("QUOTA"))
    result = _built(project, tmp_path, "--style", "fresh", input="\n1\ny\n")
    out = _plain(result.output)
    assert result.exit_code == 0 and out.index("QUOTA") < out.index(deslop_cli.APPROVE_QUESTION), result.output


def test_an_edited_contract_is_shown_with_its_own_list(project: Path, tmp_path: Path, asked: _Asked, monkeypatch: pytest.MonkeyPatch) -> None:
    def edit(_console: Any, store: ContractStore, contract_id: str) -> Contract:
        was = store.load(contract_id)
        assert was.restyle is not None
        edited = was.model_copy(update={"restyle": was.restyle.model_copy(update={"remove": was.restyle.remove[1:]})})
        store.save(edited)
        return edited

    monkeypatch.setattr(deslop_cli, "_edit_contract", edit)
    result = _built(project, tmp_path, "--style", "fresh", input="\n1\ne\nn\n")
    first, after = _plain(result.output).split(deslop_cli.APPROVE_QUESTION)[:2]
    assert "2 things of the list above" in first and "of the list above" not in after, result.output
    assert "1 thing" in after and "A glow on 2 elements" in after and "A purple gradient" not in after


def test_a_look_that_was_spoiled_in_the_editor_is_not_kept_and_not_approved(project: Path, tmp_path: Path, asked: _Asked, monkeypatch: pytest.MonkeyPatch) -> None:
    """Unreadable text, and no sizes: values the coding agent would have built, or a crash after the approval."""
    def editor(argv: list[str], **_k: Any) -> None:
        path = Path(argv[-1])
        contract = json.loads(path.read_text(encoding="utf-8"))
        contract["restyle"]["direction"]["sizes"] = []
        contract["restyle"]["direction"]["light"]["muted"] = contract["restyle"]["direction"]["light"]["paper"]
        path.write_text(json.dumps(contract), encoding="utf-8")

    monkeypatch.setenv("EDITOR", "vi")
    monkeypatch.setattr("contexer.cli.run_approval.subprocess", SimpleNamespace(run=editor))
    result = _built(project, tmp_path, "--style", "fresh", input="\n1\ne\nn\n")
    out = _plain(result.output)
    assert result.exit_code == 2 and "The edit was not kept" in out and "muted on paper" in out, result.output
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.direction is not None and made.restyle.direction.sizes

    path = ContractStore(project).path_for(made.id)
    editor(["vi", str(path)])
    spoiled = CliRunner().invoke(cli, ["contract", "approve", made.id, "--dir", str(project)])
    assert spoiled.exit_code == 2 and "muted on paper" in _plain(spoiled.output), spoiled.output
    assert ContractStore(project).load(made.id).status == "draft"


# -- another look -----------------------------------------------------------------------------------------------------


def test_a_fresh_look_is_chosen_from_a_sheet(project: Path, tmp_path: Path) -> None:
    result = _built(project, tmp_path, "--style", "fresh", input="\n2\nn\n")
    assert result.exit_code == 2, result.output
    [sheet] = (project / ".contexer" / "runs").glob("*/looks.html")
    assert f"{sheet.parent.name}\\{sheet.name}" in _joined(result.output) or f"{sheet.parent.name}/{sheet.name}" in _joined(result.output)
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.style == "fresh" and made.restyle.direction is not None
    chosen = made.restyle.direction
    assert chosen.name in {one.name for one in CURATED} and chosen.dark is None  # the app has no dark mode
    page = sheet.read_text(encoding="utf-8")
    assert page.index('id="look-2"') < page.index(chosen.name, page.index('id="look-2"'))


def test_the_apps_own_style_is_the_first_on_the_sheet_and_new_ones_stand_after_it(project: Path, tmp_path: Path) -> None:
    """One question, not two: a person chooses among all of them by the number on the page."""
    result = _built(project, tmp_path, input="\n3\nn\n")
    assert result.exit_code == 2, result.output
    [sheet] = (project / ".contexer" / "runs").glob("*/looks.html")
    page = sheet.read_text(encoding="utf-8")
    assert page.count('id="look-') == 4 and page.index("Your own") < page.index('id="look-2"')
    assert "Take the tour" in page  # the app's own words, not stand-ins
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.style == "fresh" and made.restyle.direction is not None
    assert made.restyle.direction.source == "curated"
    assert page.index('id="look-3"') < page.index(made.restyle.direction.name) < page.index('id="look-4"')


def test_more_looks_can_be_asked_for(project: Path, tmp_path: Path) -> None:
    result = _built(project, tmp_path, "--style", "fresh", input="\nmore\n1\nn\n")
    assert result.exit_code == 2, result.output
    assert len(list((project / ".contexer" / "runs").glob("*/looks*.html"))) == 2


def test_the_persons_own_words_are_the_wish_and_ask_for_a_fresh_look(project: Path, tmp_path: Path) -> None:
    result = _built(project, tmp_path, "--like", "a printed timetable", "--pick", "3", input="\nn\n")
    assert result.exit_code == 2, result.output
    [made] = _contracts(project)
    # No model here: the look is from the fixed list, and nobody's words chose it.
    assert made.restyle is not None and (made.restyle.style, made.restyle.wish) == ("fresh", "") and "did not choose them" in _plain(result.output)


def test_an_app_with_no_style_of_its_own_is_offered_a_fresh_one(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.look.directions import OwnStyle

    monkeypatch.setattr(deslop_cli, "own_style", lambda *_a, **_k: OwnStyle(None, ["Greys and a plain font are left."]))
    refused = _built(project, tmp_path, "--style", "own", "--yes")
    assert refused.exit_code == 2 and "Greys and a plain font are left." in refused.output and "--style fresh" in refused.output
    assert _contracts(project) == []
    _built(project, tmp_path, "--yes", "--attempts", "1")
    [made] = _contracts(project)
    assert made.restyle is not None and made.restyle.style == "fresh"


def _measured(ground: str, **colours: list[str]) -> tuple[StyleValues, Looks]:
    """An app whose page has this background, and the values that were read from it."""
    body = Used(prop="colour", value=ground, role="surface", element=Element(tag="body"))
    page = PageFacts(width=1280, height=800, elements=20, used=[body])
    return StyleValues(light=Colours(**colours), fonts=["Lora"], sizes=["16px"]), Looks(looks=[Look(path="/", pages=[page])], widths=[1280])


def test_the_own_style_of_an_app_that_is_dark_from_the_start_is_dark() -> None:
    """Seen on a real app: its mint accent became the page, because a dark ground was looked for in the dark mode only."""
    values, looks = _measured(
        "#0b0f14", text=["#9aa7b4", "#eaf0f6", "#ffb454"], surface=["#11161d", "#5ee0b0", "#0b0f14"], accent=["#11161d"]
    )
    own = own_style(values, looks).direction
    assert own is not None and problems_of(own, ["Lora"]) == []
    assert (own.light.paper, own.light.surface, own.light.ink, own.dark) == ("#0b0f14", "#11161d", "#eaf0f6", None)
    assert own.light.accent == "#5ee0b0"  # the fill of its fields is no accent: nobody can tell it from the page


def test_a_white_button_on_a_coloured_section_is_not_the_colour_of_what_can_be_used() -> None:
    values, looks = _measured("#ffffff", text=["#1f2937", "#0a5c8f"], surface=["#ffffff"], accent=["#ffffff"])
    style = own_style(values, looks)
    assert style.direction is not None and style.direction.light.accent == "#0a5c8f" and style.said == []


# -- what stays -------------------------------------------------------------------------------------------------------


def test_a_check_that_does_not_hold_on_the_untouched_app_is_dropped_and_said(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make = deslop_cli.kept

    def with_one_that_is_not_there(outlines: Any) -> Any:
        [made] = make(outlines)
        assert made.check is not None
        gone = Expectation(kind="visible", target=Locator(role="button", name="Not on this page"))
        return [made.model_copy(update={"check": made.check.model_copy(update={"expect": [gone, *made.check.expect]})})]

    monkeypatch.setattr(deslop_cli, "kept", with_one_that_is_not_there)
    result = _built(project, tmp_path, input="\n1\nn\n")
    assert result.exit_code == 2, result.output
    [made] = _contracts(project)
    [check] = [criterion.check for criterion in made.criteria]
    names = {one.target.name for one in check.expect if one.target is not None} if check is not None else set()
    assert "Take the tour" in names and "Not on this page" not in names
    assert "1 name was left out" in _plain(result.output)


def test_a_page_that_opens_with_an_error_already_is_named_with_the_error(project: Path, tmp_path: Path) -> None:
    """Nothing can hold such a page to opening without errors. That was dropped, and nobody was told."""
    broken = "<script>setTimeout(() => { throw new Error('[bold]no such till') })</script></body>"
    (project / "index.html").write_text(WITH_BANNER.replace("</body>", broken), encoding="utf-8")
    result = _built(project, tmp_path, input="\n1\nn\n")
    before = _plain(result.output).split(deslop_cli.APPROVE_QUESTION)[0]
    assert "/ opens with an error already" in before and "[bold]no such till" in before, result.output
    [made] = _contracts(project)
    assert not [one for criterion in made.criteria if criterion.check for one in criterion.check.expect if one.kind == "no_errors"]


def test_a_page_whose_outline_came_back_empty_is_read_once_more(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _outline_fails(monkeypatch, lambda n, _url: n == 1)
    result = _built(project, tmp_path, input="\n1\nn\n")
    assert result.exit_code == 2 and len(_contracts(project)) == 1, result.output
    assert "Not started" not in result.output


def test_a_page_nobody_can_read_has_no_check_and_that_is_said(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "about.html").write_text(WITH_BANNER.replace("Plan your day", "About us"), encoding="utf-8")
    _outline_fails(monkeypatch, lambda _n, url: url.endswith("about.html"))
    result = _deslop(project, "/", "about.html", "--agent", "scripted", "--model", _turns(tmp_path, {}), input="\n1\nn\n")
    out = _plain(result.output)
    assert "/about.html" in out and "could not be read" in out and "at most 8 pages" not in out, result.output
    [made] = _contracts(project)
    assert made.restyle is not None and {item.path for item in made.restyle.remove} == {"/"}


def test_the_reason_a_page_has_no_check_is_the_real_one(project: Path) -> None:
    named = '- heading "Todo" [level=1]'
    outlines = {"/": named, "/a b": named, "/chart": "- img", "/dark": ""}
    found = deslop_cli._Found(RunDir.create(project), opens={path: path for path in outlines})
    whys = deslop_cli._why_no_check(found, outlines, kept(outlines))
    assert "did not pass" in whys["/"] and "address" in whys["/a b"] and "no heading and no control" in whys["/chart"] and "not be read" in whys["/dark"]


def test_no_page_with_a_check_that_holds_is_refused(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def none_holds(*_a: Any, **_k: Any) -> tuple[list[Any], int, dict[str, str]]:
        return [], 3, {}

    monkeypatch.setattr(deslop_cli, "_that_hold", none_holds)
    result = _built(project, tmp_path, "--yes")
    assert result.exit_code == 2 and "Not started" in result.output, result.output
    assert _contracts(project) == [] and _css(project) == SLOP_CSS


def test_a_secret_of_the_sign_in_is_in_no_check_no_list_and_on_no_sheet(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A page can show who is signed in. The names of a page go into a contract that is committed."""
    monkeypatch.setattr("contexer.cli.look_cli.sign_in_secrets", lambda _auth: ["Take the tour"])
    result = _built(project, tmp_path, input="\n1\nn\n")
    assert result.exit_code == 2 and _contracts(project), result.output
    written = [file for file in (project / ".contexer").rglob("*") if file.suffix in (".json", ".html", ".txt", ".jsonl")]
    assert "Take the tour" not in result.output and len(written) >= 3
    assert not [file.name for file in written if "Take the tour" in file.read_text(encoding="utf-8")]


# -- wherever the contract is read ------------------------------------------------------------------------------------


def test_the_checklist_of_such_a_contract_shows_what_goes_and_what_comes() -> None:
    item = Item(rule="purple-gradient", path="/", said="A purple gradient on 1 element", seen="section [bold]x[/]")
    restyle = Restyle(style="fresh", pages=["/"], remove=[item], direction=CURATED[0], wish="like a timetable")
    out = io.StringIO()
    print_checklist(Console(file=out, width=200), Contract(id="deslop", goal="Replace it.", criteria=[], restyle=restyle))
    said = " ".join(out.getvalue().split())
    assert "A purple gradient on 1 element" in said and "section [bold]x[/]" in said
    assert CURATED[0].name in said and CURATED[0].light.accent in said and "like a timetable" in said
