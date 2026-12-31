"""What a check types is not what it looks for (#321), and "listed first" is not alphabetical order (#322).

Two live runs of 0.11.0 on 2026-12-23. The drafting guide told the model to put the criterion id in the names of
what a check adds, and an id is made of the goal's words: "pin-entry-shows-pinned-state Alice" holds "Pinned", so
"exactly 1 × text Pinned" inside that entry counts the badge and the name. No correct page passes, nothing said
so, and each run spent three coding turns on code that was right after the first. The third check of the
guestbook pins Beta and Gamma, leaves Alpha, and expects ascending order for "pinned entries come first".

The two contracts are those live drafts, unedited. The app, the browser and the checks are real; the coding
agent and the models are scripted.
"""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.contract import Contract, ContractStore
from contexer.contract.filters import CANNOT_BOTH, contradictions
from contexer.contract.lint import check_flags, contract_flags
from contexer.contract.owndata import HELD_BY_NAME, ORDER_AGAINST_GOAL, ORDER_ALREADY
from contexer.contract.sendback import Drafted, ask_text, notes, settle
from contexer.controller import RunSettings
from contexer.crew.checkfacts import check_facts, suspected
from contexer.crew.intent import intent_prompt, run_intent
from contexer.evidence import RunDir
from contexer.gate.models import ContractOutcome
from contexer.gate.redraft import redraft_once
from contexer.gate.session import VerificationSession
from contexer.graph import GraphController
from contexer.graph.facts import _failures
from contexer.verification import runner as runner_module
from contexer.verification.checks import (
    Check,
    CheckResult,
    Expectation,
    ExpectationOutcome,
    Locator,
    holds,
    only_by_name,
)
from contexer.verification.models import CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner
from contexer.workflow.criteria import CHECK_DSL_GUIDE, GoalAnalyzer, page_data
from tests.fakes import AgentScript, ScriptedChatModel, submit
from tests.loop_helpers import RecordingAgent, copy_todo, fast_runner
from tests.test_check_doubted import INDEX, star_js

DRAFTED = Path(__file__).parent / "fixtures" / "drafted_contracts"
BENCH = Path(__file__).parent.parent / "bench" / "fixtures"

GOAL = "Let me star a task with a 'Star' button on each task. A starred task shows a Starred badge and an 'Unstar' button."
PIN_GOAL = "Let me pin an entry with a 'Pin' button. Pinned entries are listed before the others."
NO_ERRORS = {"kind": "no_errors"}


def _raw(name: str) -> str:
    return (DRAFTED / f"{name}.json").read_text(encoding="utf-8")


def _live(name: str, **swaps: str) -> Contract:
    """A live contract; ``swaps`` puts other words in place of a data tag, in the checks and nowhere else."""
    data = json.loads(_raw(name))
    for criterion in data["criteria"]:
        for new, tag in swaps.items():
            criterion["check"] = json.loads(json.dumps(criterion["check"]).replace(tag, new))
    return Contract.model_validate(data)


def _own(flags: list[str]) -> list[str]:
    return [flag for flag in flags if HELD_BY_NAME in flag]


def _item(name: str) -> dict[str, Any]:
    return {"role": "listitem", "name": name}


def _add(name: str) -> list[dict[str, Any]]:
    return [{"action": "fill", "target": {"label": "Task"}, "value": name}, {"action": "click", "target": {"role": "button", "name": "Add"}}]


def _press(name: str, button: str = "Star") -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": button, "within": _item(name)}}


def _count(target: dict[str, Any], name: str, **bounds: int) -> dict[str, Any]:
    return {"kind": "count", "target": target, "within": _item(name), **bounds}


def _check(name: str, *expect: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": [*_add(name), _press(name)], "expect": [*expect, NO_ERRORS]})


STARRED = {"text": "Starred"}
STAR = {"role": "button", "name": "Star"}


# -- the live contracts ------------------------------------------------------------------------------------------


def test_the_live_star_contract_is_flagged_on_the_checks_its_own_names_decide() -> None:
    flags = {name: _own(found) for name, found in contract_flags(_live("star-own-name")).items() if _own(found)}
    assert set(flags) == {"star-unstar-task", "starred-state-persists-after-reload", "unstarred-state-persists-after-reload", "star-two-tasks"}
    # The one text of the name cannot be told from the badge: a badge that is missing passes too.
    [passes] = flags["starred-state-persists-after-reload"]
    assert 'at least 1 × text "Starred"' in passes and "with or without" in passes and "no correct app" not in passes
    # A button is counted by its label: said only of a page where another button is labelled with the item's name.
    [gamma] = flags["star-two-tasks"]
    assert 'exactly 1 × button "Star" in each listitem "star-two-tasks gamma"' in gamma
    assert "if another button" in gamma and "no correct app" in gamma


def test_the_live_pin_contract_is_flagged_on_the_checks_its_own_names_decide() -> None:
    flags = contract_flags(_live("pin-own-name"))
    assert {name for name, found in flags.items() if _own(found)} == {
        "pin-entry-shows-pinned-state",
        "unpin-entry-removes-pinned-state",
        "pinned-entries-come-first",
    }
    [badge] = _own(flags["pin-entry-shows-pinned-state"])
    assert "where the page shows that name as text" in badge and "no correct app" in badge


def _with_neutral_tags(name: str) -> Contract:
    """A live contract as a person mends it: another tag in place of each dashed one."""
    data = json.loads(_raw(name))
    for n, criterion in enumerate(data["criteria"]):
        check = json.dumps(criterion["check"])
        for tag in {s["value"].split()[0] for s in criterion["check"]["steps"] if s["action"] == "fill" and "-" in s["value"]}:
            check = check.replace(tag, f"q{n}")
        criterion["check"] = json.loads(check)
    return Contract.model_validate(data)


def test_with_a_neutral_tag_neither_live_contract_has_such_a_flag() -> None:
    for name in ("star-own-name", "pin-own-name"):
        assert [flag for flags in contract_flags(_with_neutral_tags(name)).values() for flag in _own(flags)] == []


def test_the_contracts_there_were_get_no_wrong_flag() -> None:
    for path in sorted(BENCH.glob("*/app/.contexer/contracts/*.json")):
        flags = contract_flags(Contract.model_validate(json.loads(path.read_text(encoding="utf-8"))))
        assert [f for found in flags.values() for f in found if HELD_BY_NAME in f or ORDER_AGAINST_GOAL in f] == [], path
    for name in ("applied", "notes"):
        assert [f for found in contract_flags(_live(name)).values() for f in _own(found)] == [], name


# -- the rule ----------------------------------------------------------------------------------------------------


def test_a_check_that_reads_back_the_text_it_typed_is_not_flagged() -> None:
    for expect in (
        _count({"text": "Star the report"}, "Star the report", min=1, max=1),  # the whole of what it typed
        _count({"text": "alpha"}, "q7 alpha", min=1),  # a word of it, that the goal does not use
        {"kind": "visible", "target": {"text": "star-x alpha", "within": _item("star-x alpha")}},
        {"kind": "visible", "target": _item("star-x alpha")},  # no item it is counted in
    ):
        name = str((expect.get("within") or expect["target"].get("within") or expect["target"])["name"])
        assert _own(check_flags(_check(name, expect), goal=GOAL)) == [], expect


def test_what_is_flagged_and_what_the_flag_claims() -> None:
    name = "starred-task alpha"
    impossible = [
        _count(STARRED, name, max=0),
        _count(STARRED, name, min=1, max=1),
        {"kind": "hidden", "target": {**STARRED, "within": _item(name)}},
        _count({"role": "button", "name": "Task"}, name, max=0),
    ]
    for expect in impossible:
        [flag] = _own(check_flags(_check(name, expect), goal=GOAL))
        assert "no correct app" in flag, expect
    for expect in (_count(STARRED, name, min=1), {"kind": "visible", "target": {**STARRED, "within": _item(name)}}):
        [flag] = _own(check_flags(_check(name, expect), goal=GOAL))
        assert "with or without" in flag, expect
    # Two are allowed: whoever wrote it may have counted the name. And a role's name is whole words, as in the replay.
    assert _own(check_flags(_check(name, _count(STARRED, name, min=2, max=2)), goal=GOAL)) == []
    assert _own(check_flags(_check(name, _count(STAR, name, max=0)), goal=GOAL)) == []
    # A mark the goal does not spell as the badge does is a mark all the same: not the word as it was typed.
    assert _own(check_flags(_check("pin-shows-pinned Al", _count({"text": "Pinned"}, "pin-shows-pinned Al", min=1, max=1)), goal="Let me pin it"))


# -- the matching is the replay's --------------------------------------------------------------------------------

PAGE = """<!doctype html><meta charset="utf-8"><link rel="icon" href="data:,"><ul>
<li aria-label="pin-state Al"><strong>pin-shows-pinned-state Al</strong> <span>First message</span> <em>Pinned</em> <button aria-label="Unpin pin-shows-pinned-state Al">x</button><button aria-label="Pin again">Pin again</button></li>
<li><strong>q7 Bo</strong> <em>Pinned</em> <em>Pinned</em></li>
<li><strong>star-two gamma</strong> <button>Star</button> <button aria-label="Delete star-two gamma">x</button></li>
</ul><p>Save A</p><p>Unsave a</p><p>saved</p><input aria-label="New" value="typed-by-a-person">
"""


HEAD = '<!doctype html><meta charset="utf-8"><link rel="icon" href="data:,"><input aria-label="New"><ul>'
PAGES = {f"/{name}": HEAD + body for name, body in {
    # Wrong apps on which the item's name is no text of its own, so a right one passes.
    "stale": '<li aria-label="Starred alpha"><em>Starred ★</em></li>',
    "by": '<li><a href="#">Pinned Al</a> <em>Pinned by you</em></li>',
    "twice": '<li><a href="#">Pinned Al</a> <em>Pinned</em> <i>Pinned Al</i></li>',
    "none": "<li><strong>Pinned Al</strong></li>",
    # Two items of one name: in the first the name is one too many, in the second there are two badges.
    "two": "<li><strong>Pinned Al</strong> <em>Pinned</em></li><li><strong>Pinned Al</strong> <em>Pinned</em> <em>Pinned</em></li>",
    "editable": "</ul><div class=k contenteditable>typed-by-a-person</div>",
    "right": "<li><strong>Pinned Al</strong> <em>Pinned</em></li>",
    "opens": '<li><a href="#">Open Pinned Al</a> <i>Pinned Al</i></li>',
    "joined": '</ul><p class=k hidden><b>Sta</b><b>rred</b>\n\n   today</p>',
    "typing": '</ul><div contenteditable><p class=k>typed-by-a-person</p></div>',
    "many": "</ul>" + "".join(f"<p>Pinned {n} {'lorem ' * 330}</p>" for n in range(6000)),
}.items()}  # fmt: skip


@pytest.fixture(scope="module")
def page_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = PAGES.get(self.path, PAGE).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


async def _seen(url: str, *expect: dict[str, Any], typed: tuple[str, ...] = ("pin-shows-pinned-state Al", "star-two gamma")) -> list[ExpectationOutcome]:
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False)
    steps = [{"action": "fill", "target": {"label": "New"}, "value": value} for value in typed]
    [result] = await runner.run(url, [("c", Check.model_validate({"steps": steps, "expect": list(expect)}))])
    return result.outcomes


PINNED_IN_AL = _count({"text": "Pinned"}, "pin-shows-pinned-state Al First message", min=1, max=1)


@pytest.mark.anyio
async def test_a_failed_count_names_each_element_it_counted(page_url: str) -> None:
    al, bo, gamma, whole, none = await _seen(
        page_url,
        PINNED_IN_AL,
        _count({"text": "Pinned"}, "q7 Bo", max=1),
        _count(STAR, "star-two gamma", min=1, max=1),
        {"kind": "count", "target": {"text": "save"}, "max": 1},
        {"kind": "count", "target": {"text": "nowhere"}, "min": 1},
    )
    assert al.actual.startswith('item 1 of 1 has 2: strong "pin-shows-pinned-state Al", em "Pinned" (')
    assert bo.actual.startswith('item 1 of 1 has 2: em "Pinned", em "Pinned" (')
    assert gamma.actual.startswith('item 1 of 1 has 2: button "Star", button "Delete star-two gamma" (')
    assert whole.actual == '3 matching: p "Save A", p "Unsave a", p "saved"'
    assert none.actual == "0 matching"
    # Only where the name is all that is one too many is the failure the check's own.
    assert [o.by_own_name for o in (al, bo, gamma, whole, none)] == [True, False, True, False, False]


@pytest.mark.anyio
async def test_what_a_field_holds_is_never_in_the_evidence_of_a_count(page_url: str) -> None:
    [fields] = await _seen(page_url, {"kind": "count", "target": {"role": "textbox"}, "max": 0}, typed=())
    assert fields.actual == '1 matching: textbox "New"'
    [editable] = await _seen(f"{page_url}/editable", {"kind": "count", "target": {"css": ".k"}, "max": 0}, typed=())
    assert editable.actual == "1 matching: div"


@pytest.mark.anyio
async def test_a_hidden_text_is_read_as_it_is_written_and_what_a_person_types_is_not_read(page_url: str) -> None:
    [joined] = await _seen(f"{page_url}/joined", {"kind": "count", "target": {"css": ".k"}, "max": 0}, typed=())
    assert joined.actual == '1 matching: p "Starred today"'  # no space the page does not have
    [typing] = await _seen(f"{page_url}/typing", {"kind": "count", "target": {"css": ".k"}, "max": 0}, typed=())
    assert typing.actual == "1 matching: p"


@pytest.mark.anyio
async def test_only_what_is_shown_is_read_of_thousands_of_elements(page_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    read: list[int] = []
    real = runner_module._elements

    async def elements(*args: Any) -> tuple[int, list[list[str]]]:
        total, found = await real(*args)
        read.append(len(found))
        return total, found

    monkeypatch.setattr(runner_module, "_elements", elements)
    [many] = await _seen(f"{page_url}/many", {"kind": "count", "target": {"text": "Pinned"}, "max": 0}, typed=())
    assert many.actual.startswith('6000 matching: p "Pinned 0 lorem') and many.actual.endswith("and 5990 more")
    assert read and set(read) == {10}


@pytest.mark.anyio
async def test_a_hidden_text_the_name_alone_shows_is_told_from_a_mark_that_is_still_there(page_url: str) -> None:
    item = _item("pin-shows-pinned-state Al First message")
    still, unpin, gone = await _seen(
        page_url,
        {"kind": "hidden", "target": {"text": "Pinned", "within": item}},
        {"kind": "hidden", "target": {"role": "button", "name": "Unpin", "within": item}},
        {"kind": "hidden", "target": {"role": "button", "name": "Pinned", "within": item}},
    )
    assert not still.passed and not still.by_own_name  # the badge is there too
    assert not unpin.passed and not unpin.by_own_name  # "Unpin" is the button's own word
    assert not gone.passed and gone.by_own_name


@pytest.mark.anyio
async def test_a_mark_that_shares_a_word_with_the_name_is_the_apps(page_url: str) -> None:
    starred, pinned = {"text": "Starred"}, {"text": "Pinned"}
    one = {"min": 1, "max": 1}
    for page, expect, typed, own in (
        ("stale", _count(starred, "Starred alpha", max=0), "Starred alpha", False),
        ("stale", {"kind": "hidden", "target": {**starred, "within": _item("Starred alpha")}}, "Starred alpha", False),
        ("by", _count(pinned, "Pinned Al", max=0), "Pinned Al", False),
        ("twice", _count(pinned, "Pinned Al", **one), "Pinned Al", False),  # the name is a link's label, which is not counted
        ("none", _count(pinned, "Pinned Al", **one), "Pinned Al", True),  # one, and it is the name: see below
        ("two", _count(pinned, "Pinned Al", **one), "Pinned Al", False),
        ("opens", _count(pinned, "Pinned Al", max=0), "Pinned Al", False),  # the link says more than the name
        ("opens", {"kind": "hidden", "target": {**pinned, "within": _item("Pinned Al")}}, "Pinned Al", False),
        ("none", {"kind": "hidden", "target": {**pinned, "within": _item("Pinned Al")}}, "Pinned Al", True),
        ("right", _count(pinned, "Pinned Al", **one), "Pinned Al", True),
        ("right", _count(pinned, "Pinned Al", **one), "something else", False),  # not what the check typed
    ):
        [seen] = await _seen(f"{page_url}/{page}", expect, typed=(typed,))
        if page == "none" and expect["kind"] == "count":  # the name stands in for the badge and the count passes: that is the flag's to say
            assert seen.passed and not seen.by_own_name
            continue
        assert not seen.passed and seen.by_own_name is own, (page, typed)


@pytest.mark.anyio
async def test_what_is_left_without_the_name_must_be_what_was_asked_for(page_url: str) -> None:
    # "At least 1" fails on nothing here; "at most 0" of the name and a badge leaves the badge: the code's.
    [seen] = await _seen(f"{page_url}/right", _count({"text": "Pinned"}, "Pinned Al", max=0), typed=("Pinned Al",))
    assert not seen.passed and not seen.by_own_name


@pytest.mark.anyio
async def test_no_name_is_given_when_the_page_changed_between_the_count_and_the_names(monkeypatch: pytest.MonkeyPatch) -> None:
    async def found(*_args: Any) -> tuple[int, list[list[str]]]:
        return 1, [["em", "", "Pinned"]]

    monkeypatch.setattr(runner_module, "_elements", found)
    page: Any = None
    assert await runner_module._named_elements(page, Locator(text="Pinned"), 1) == ': em "Pinned"'
    assert await runner_module._named_elements(page, Locator(text="Pinned"), 2) == ""


@pytest.mark.anyio
async def test_the_rule_and_the_browser_match_a_name_alike(page_url: str) -> None:
    said = ["Save A", "Unsave a", "saved"]
    for text in ("save", "SAVE A", "saved", "a", "unsave"):
        [seen] = await _seen(page_url, {"kind": "count", "target": {"text": text, "within": {"css": "body"}}, "min": 99})
        wanted = [f'p "{s}"' for s in said if holds(Locator(text=text), s)]
        assert [part for part in wanted if part in seen.actual] == wanted
        assert seen.actual.count('p "') == len(wanted), (text, seen.actual)


def test_an_element_is_only_the_name_when_it_holds_all_that_was_typed_and_nothing_else_does() -> None:
    star, badge, pinned = Locator(role="button", name="Star"), Locator(text="Starred"), Locator(text="Pinned")
    for target, said, item, typed in (
        (star, "Delete star-two-tasks gamma", "star-two-tasks gamma", "star-two-tasks gamma"),
        (badge, "starred-x alpha", "starred-x alpha First message", "starred-x alpha"),
        (badge, "“starred-x alpha”: hi", "starred-x alpha", "starred-x alpha"),
        (pinned, "Pinned Al", "Pinned Al", "Pinned Al"),
    ):
        assert only_by_name(target, said, item, [typed, "other"]), said
    for target, said, item, typed in (
        (star, "☆ Star", "Star the report", "Star the report"),  # a word the name has too: the app's own button
        (star, "Star star-two gamma", "star-two gamma", "star-two gamma"),
        (star, "Delete star-two gamma, Star it", "star-two gamma", "star-two gamma"),
        (badge, "starred-x alpha ★ Starred", "starred-x alpha", "starred-x alpha"),  # the name and the mark in one element
        (star, "Star this task", "Star report", "Star report"),
        (star, "Star report now", "Star report", "Star report"),  # "Star" and what it stars, as much as the name
        (badge, "Starred", "Starred alpha", "Starred alpha"),
        (badge, "★ Starred", "starred alpha", "starred alpha"),
        (badge, "Starred ★", "Starred alpha", "Starred alpha"),
        (pinned, "Pinned by Al", "Pinned Al", "Pinned Al"),
        (pinned, "Pinned alpha", "Pinned beta", "Pinned beta"),
        (star, "☆ Star", "Star the report", "Star"),  # typed into a search field: the word itself is no name
        (badge, "Starred", "Starred", "Starred"),
        (badge, "starred-x alphabet", "starred-x alpha", "starred-x alpha"),
        (badge, "STARRED-X ALPHA", "starred-x alpha", "starred-x alpha"),  # not as it was typed: unsure, so repaired
    ):
        assert not only_by_name(target, said, item, [typed]), said
    assert not only_by_name(badge, "starred-x alpha", "starred-x alpha", [])  # nothing typed: the name is the app's
    # A part of the name typed into a search field does not make that part the item's name.
    assert not only_by_name(star, "☆ Star the", "Star the report", ["Star the report", "Star the"])


# -- what goes back ----------------------------------------------------------------------------------------------


def _drafts(raw: dict[str, Check]) -> list[tuple[str, str, Check]]:
    return [(name, f"What {name} says", check) for name, check in raw.items()]


def _badge(name: str) -> Check:
    return _check(name, _count(STARRED, name, min=1, max=1), _count({"role": "button", "name": "Unstar"}, name, min=1, max=1))


def test_the_guide_asks_for_a_neutral_tag_and_says_how_to_prove_first() -> None:
    for told in (CHECK_DSL_GUIDE, intent_prompt()):
        flat = " ".join(told.split())
        assert "include the criterion id" not in flat
        assert "no word with the goal" in flat and '"q7k3v alpha"' in flat and "never the criterion id" in flat
        assert "make only the one added second X" in flat and "sorts first in the alphabet" not in flat  # no alphabet is needed (#579)


# -- during a run ------------------------------------------------------------------------------------------------


def _failed(check: Check, *own: bool | None) -> CheckResult:
    """A result with one outcome for each of ``own``: None passed, else failed, by the item's own name or not."""
    outcomes = [
        ExpectationOutcome(description=e.describe(), passed=o is None, by_own_name=bool(o)) for e, o in zip(check.expect, [*own, None], strict=True)
    ]
    return CheckResult(criterion_id="c", passed=False, outcomes=outcomes)


def test_a_failure_the_name_alone_made_is_a_fact_and_any_other_is_repaired() -> None:
    check = _badge("starred-task alpha")
    facts = check_facts("c", check, {}, goal=GOAL)
    [fact] = [f for f in facts if f.kind == "own_name"]
    assert "starred-task alpha" in fact.line and 'text "Starred"' in fact.line
    assert suspected(facts, _failed(check, True, None)) is fact
    assert suspected(facts, _failed(check, False, None)) is None  # two badges: the code
    assert suspected(facts, _failed(check, True, False)) is None  # and no "Unstar" button: there is something to build
    neutral = _badge("q7 alpha")
    assert check_facts("c", neutral, {}, goal=GOAL) == []


def test_an_own_name_is_never_the_reason_of_a_check_that_stopped_at_a_step() -> None:
    check = _badge("starred-task alpha")
    facts = check_facts("c", check, {}, goal=GOAL)
    stopped = _failed(check, True, None).model_copy(update={"failed_step": "step 3 'click button \"Star\"' (Timeout)"})
    assert suspected(facts, stopped) is None


SEARCHED = {"label": "Search"}


def _search(typed: str, *expect: dict[str, Any], then: tuple[dict[str, Any], ...] = ()) -> Check:
    return Check.model_validate({"steps": [{"action": "fill", "target": SEARCHED, "value": typed}, *then], "expect": [*expect, NO_ERRORS]})


@pytest.mark.parametrize(("one", "other"), [("q1", "q2"), ("2026-01-01", "2026-06-01"), ("a1", "b2"), ("release-v1-0", "release-v2-0"), ("q1 plans", "q2 plans")])
def test_two_checks_that_type_other_values_are_two_checks(one: str, other: str) -> None:
    gone = {"kind": "hidden", "target": _item("Launch review")}
    shows = _search(other, {"kind": "visible", "target": _item("Launch review")})
    opens = _search(other, then=(_press("Launch review", "Open"),))
    hides = _search(one, gone)
    assert contradictions([("hides", hides), ("opens", opens)]) == []
    assert check_facts("shows", shows, {"hides": hides}) == [] and check_facts("opens", opens, {"hides": hides}) == []


def test_a_draft_is_compared_by_a_neutral_tag_only_where_the_item_holds_it() -> None:
    only = {"action": "click", "target": {"role": "checkbox", "name": "Starred only"}}

    def pair(acts: str, gone: str, extra: tuple[dict[str, Any], ...] = ()) -> list[tuple[str, Check]]:
        return [
            ("acts", Check.model_validate({"steps": [*_add(acts), *extra, only, _press(acts)], "expect": [NO_ERRORS]})),
            ("gone", Check.model_validate({"steps": [*_add(gone), *extra, only], "expect": [{"kind": "hidden", "target": _item(gone)}]})),
        ]

    for acts, gone in (("q7 alpha", "k3 alpha"), ("star-and-unstar-task alpha", "k3 alpha")):
        assert [CANNOT_BOTH in gap.flag for gap in contradictions(pair(acts, gone))] == [True]
    assert contradictions(pair("q7", "k3")) == []  # nothing but the tag: it may be a value
    assert contradictions(pair("alpha q7", "alpha k3")) == []  # not what the name begins with
    assert len(contradictions(pair("q7 alpha", "k3 alpha", tuple(_add("q7 beta"))))) == 0  # other names in the second
    # During a run only a check's id is taken out: a tag may be what the app is asked for.
    [acts_check, gone_check] = pair("q7 alpha", "k3 alpha")
    assert check_facts("acts", acts_check[1], {"gone": gone_check[1]}) == [
        fact for fact in check_facts("acts", acts_check[1], {}) if fact.kind == "hidden_by_only"
    ]


def _labelled(js: str) -> str:
    """The buttons named after their task, as the live app had them: "Star X", "Delete X"."""
    for old, new in (
        ("    item.append(box, title, badge, star, remove);", '    star.setAttribute("aria-label", `${task.starred ? "Unstar" : "Star"} ${task.title}`);\n'
         '    remove.setAttribute("aria-label", `Delete ${task.title}`);\n    item.append(box, title, badge, star, remove);'),
        ('    item.setAttribute("aria-label", task.title);\n', ""),
    ):  # fmt: skip
        assert old in js
        js = js.replace(old, new)
    return js


def _turn(js: str, note: str = "") -> dict[str, str | None]:
    return {"app.js": js + note, "index.html": INDEX}


async def _run(tmp_path: Path, contract: Contract, turns: list[dict[str, str | None]]) -> tuple[Any, RecordingAgent]:
    project = copy_todo(tmp_path)
    (project / ".contexer" / "contracts" / "todo-basics.json").unlink()
    store = ContractStore(project)
    store.save(contract.model_copy(update={"approval": None}))
    agent = RecordingAgent(turns)
    settings = RunSettings(max_repair_rounds=2, review=False)
    outcome = await GraphController(project, agent, settings, runner=fast_runner(), model=AgentScript()).run(store.approve(contract.id, by="test"))
    return outcome, agent


@pytest.mark.anyio
async def test_the_live_contract_gets_one_coding_turn_and_a_person(tmp_path: Path) -> None:
    right = _labelled(star_js())
    outcome, agent = await _run(tmp_path, _live("star-own-name"), [_turn(right), _turn(right, "\n// 2\n"), _turn(right, "\n// 3\n")])
    assert len(agent.prompts) == 1, outcome.reason
    assert outcome.terminal == "needs_human" and "the check may be one no correct page can pass" in outcome.reason
    names = {label.rsplit("/", 1)[1] for label in outcome.doubted_checks}
    assert names == {"star-unstar-task", "unstarred-state-persists-after-reload", "star-two-tasks"}


@pytest.mark.anyio
async def test_the_same_contract_with_the_names_a_person_gives_it_passes_on_the_same_code(tmp_path: Path) -> None:
    outcome, agent = await _run(tmp_path, _with_neutral_tags("star-own-name"), [_turn(_labelled(star_js()))])
    assert len(agent.prompts) == 1 and outcome.terminal == "succeeded", outcome.reason


STAR_SWAPS = "Let me star a task with a 'Star' button on each task. A starred task shows 'Unstar' in place of 'Star'."


def _contract(goal: str, checks: dict[str, Check]) -> Contract:
    criteria = [{"id": name, "description": name, "verification_method": "interactive_test", "check": check.model_dump(mode="json", exclude_none=True)} for name, check in checks.items()]
    return Contract.model_validate({"id": "c1", "goal": goal, "criteria": criteria})


def _add_todo(name: str) -> list[dict[str, Any]]:
    return [{"action": "fill", "target": {"placeholder": "What needs doing?"}, "value": name}, {"action": "click", "target": {"role": "button", "name": "Add"}}]


@pytest.mark.anyio
async def test_a_button_the_app_left_wrong_is_repaired_though_the_name_has_its_word(tmp_path: Path) -> None:
    right = star_js().replace("`Delete ${task.title}`", '"Delete"').replace('"Unstar" : "Star"', '"★ Unstar" : "☆ Star"')
    wrong = right.replace('"★ Unstar" : "☆ Star"', '"☆ Star" : "☆ Star"')
    assert wrong != right != star_js()
    name = "Star the report"
    hidden = {"kind": "hidden", "target": {**STAR, "within": _item(name)}}
    check = Check.model_validate({"steps": [*_add_todo(name), _press(name)], "expect": [hidden, NO_ERRORS]})
    outcome, agent = await _run(tmp_path, _contract(STAR_SWAPS, {"star-swaps-button": check}), [_turn(wrong), _turn(right)])
    assert outcome.terminal == "succeeded" and len(agent.prompts) == 2, outcome.reason


@pytest.mark.anyio
async def test_two_searches_are_not_one_and_the_wrong_search_is_repaired(tmp_path: Path) -> None:
    index = INDEX.replace('<button id="clear"', '<label>Search <input id="search"></label>\n      <button id="clear"')
    assert index != INDEX

    def searches(kept: str) -> dict[str, str | None]:
        begins = "  for (const task of tasks) {\n"
        assert begins in star_js()
        js = star_js().replace(begins, f"  const q = document.getElementById('search').value;\n{begins}    if (q && !({kept})) continue;\n", 1)
        return {"app.js": js + "\ndocument.getElementById('search').addEventListener('input', render);\n", "index.html": index}

    def find(typed: str, shown: str, gone: str) -> Check:
        steps = [*_add_todo("Plan q1"), *_add_todo("Plan q2"), {"action": "fill", "target": SEARCHED, "value": typed}]
        return Check.model_validate({"steps": steps, "expect": [{"kind": "visible", "target": _item(shown)}, {"kind": "hidden", "target": _item(gone)}, NO_ERRORS]})

    contract = _contract("Let me search tasks by a part of the title.", {"first": find("q1", "Plan q1", "Plan q2"), "second": find("q2", "Plan q2", "Plan q1")})
    outcome, agent = await _run(tmp_path, contract, [searches("task.title.startsWith(q)"), searches("task.title.includes(q)")])
    assert outcome.terminal == "succeeded" and len(agent.prompts) == 2, outcome.reason


def test_the_goal_reaches_the_facts_of_a_run() -> None:
    # "alpha" is a word of the name as typed: only the goal says whether it is a mark of the app.
    name = "q7 alpha"
    check = _check(name, _count({"text": "alpha"}, name, max=1))
    contract = _contract("Show an alpha badge on a starred task.", {"c": check})
    result = CriterionResult(criterion_id="c", description="c", passed=False, method="assertion", check_result=_failed(check, True))
    outcome = ContractOutcome(contract=contract, verification=VerificationResult(passed=False, criteria_results=[result]))
    ran: Any = SimpleNamespace(contracts=[outcome], decision=SimpleNamespace(set_aside=[], regressions={}))
    [failure] = _failures(ran)
    assert HELD_BY_NAME in failure.suspect


# -- "first" is not the alphabet (#322) --------------------------------------------------------------------------


def _order(*pinned: str, goal: str = PIN_GOAL, direction: str = "ascending", names: tuple[str, ...] = ("q7 Alpha", "q7 Beta", "q7 Gamma"), extra: tuple[dict[str, Any], ...] = ()) -> list[str]:
    steps = [step for name in names for step in _add(name)] + [_press(name, "Pin") for name in pinned] + list(extra)
    check = Check.model_validate({"steps": steps, "expect": [{"kind": "order", "target": {"role": "listitem"}, "direction": direction}, NO_ERRORS]})
    return [flag for flag in check_flags(check, goal=goal) if ORDER_AGAINST_GOAL in flag]


def test_the_live_order_check_is_flagged_and_the_one_that_pins_alpha_is_not() -> None:
    live = _live("pin-own-name")
    [flag] = [f for f in contract_flags(live)["pinned-entries-come-first"] if ORDER_AGAINST_GOAL in f]
    assert "Alpha" in flag and "Beta" in flag and "ascending order by text" in flag
    data = json.loads(_raw("pin-own-name"))
    [first] = [c for c in data["criteria"] if c["id"] == "pinned-entries-come-first"]
    pins = [s for s in first["check"]["steps"] if s["target"].get("name") == "Pin"]
    pins[0]["target"]["within"]["name"] = "pinned-entries-come-first Alpha First message"
    first["check"]["steps"].remove(pins[1])
    assert not [f for found in contract_flags(Contract.model_validate(data)).values() for f in found if ORDER_AGAINST_GOAL in f]


def test_an_order_is_flagged_only_against_a_goal_that_puts_what_is_acted_on_first() -> None:
    assert _order("q7 Beta") and _order("q7 Beta", "q7 Gamma")
    assert _order("q7 Alpha") == [] and _order("q7 Alpha", "q7 Beta") == []
    assert _order("q7 Alpha", "q7 Beta", "q7 Gamma") == []  # nothing is left alone
    assert _order("q7 Beta", direction="descending") and _order("q7 Gamma", direction="descending") == []
    assert _order("q7 Beta", extra=(_press("q7 Beta", "Unpin"),)) == []  # taken back: nothing is first
    for goal in (
        "Let me pin an entry. Entries are listed alphabetically by name, pinned or not, and shown first on the page.",
        "Entries are sorted by name in ascending order. Pinned ones come first.",
        "Let me pin an entry with a 'Pin' button.",
        "Let me pin an entry. The first name is shown in bold.",
    ):
        assert _order("q7 Beta", goal=goal) == [], goal
    for goal in (
        "Ask for confirmation before pinning. Entries stay in order of name.",
        "Clicking 'Pin' pins a contact and shows a counter at the top. Contacts are listed by name.",
        "Clicking 'Pin' pins a contact and shows a counter at the top. Contacts keep their A–Z order.",
        "Clicking 'Pin' marks the entry. Entries keep the order they had before. The list is always in name order.",
        "Pinned entries go last, not first.",
        "Pinned entries are never listed first.",
        "Ask for confirmation before pinning.",
        "Clicking 'Pin' shows a counter at the top.",
        "Let me pin an entry. It is then shown first.",  # said of one entry: a fault is reported in these words too
    ):
        assert _order("q7 Beta", goal=goal) == [], goal
    for goal in ("Pinned entries move to the top.", "Pinned entries are shown at the top of the list.", "Pinned entries come before all others.", "Pinned entries go first."):
        assert _order("q7 Beta", goal=goal), goal


def test_the_order_check_goes_back_and_one_that_acts_on_the_first_is_kept() -> None:
    def pins(name: str, *expect: dict[str, Any]) -> Check:
        order = {"kind": "order", "target": {"role": "listitem"}}
        return Check.model_validate({"steps": [*_add("q7 Beta"), *_add("q7 Alpha"), _press(name, "Pin")], "expect": [*(expect or (order,)), NO_ERRORS]})

    first = _drafts({"first": pins("q7 Beta")})
    [note] = [n for n in notes(PIN_GOAL, first) if ORDER_AGAINST_GOAL in n.flag]
    assert note.rewrite and "act on the one added second" in ask_text([note], first, page_data)
    assert settle(PIN_GOAL, first, _drafts({"first": pins("q7 Alpha")}))[0][2] == pins("q7 Alpha")
    listed = {"kind": "visible", "target": {"role": "list"}}
    order = {"kind": "order", "target": {"role": "listitem"}}
    raw = pins("q7 Alpha").model_dump(mode="json", exclude_none=True)
    for weaker in (
        pins("q7 Beta", {"kind": "title", "contains": "x"}),
        pins("q7 Alpha", listed),  # nothing reads the order
        pins("q7 Alpha", {**order, "target": {"role": "option"}}),
        pins("q7 Alpha", {**order, "direction": "descending"}),
        Check.model_validate({**raw, "steps": raw["steps"][:-1]}),  # nothing is pinned
        Check.model_validate({**raw, "steps": [*raw["steps"][:-1], _press("q7 Alpha", "Delete")]}),  # another control
        Check.model_validate({**raw, "steps": [*raw["steps"], _press("q7 Beta", "Pin")]}),  # nothing is left alone
        # The one left alone is only named, not added: a page without it has an order of one.
        Check.model_validate({"steps": [*_add("q7 Alpha"), _press("q7 Alpha", "Pin")], "expect": [{"kind": "visible", "target": _item("q7 Beta")}, order, NO_ERRORS]}),
    ):
        assert settle(PIN_GOAL, first, _drafts({"first": weaker})) == first, weaker.describe_lines()


def test_an_order_the_items_already_have_is_flagged_and_does_not_go_back() -> None:
    def pins(*added: str, pinned: str = "q7 Alpha", goal: str = PIN_GOAL) -> list[str]:
        steps = [step for name in added for step in _add(name)]
        check = Check.model_validate({"steps": [*steps, _press(pinned, "Pin")], "expect": [{"kind": "order", "target": {"role": "listitem"}}, NO_ERRORS]})
        assert not [n for n in notes(goal, [("c", "", check)]) if ORDER_ALREADY in n.flag]
        return [flag for flag in check_flags(check, goal=goal) if ORDER_ALREADY in flag]

    [flag] = pins("q7 Alpha", "q7 Beta")
    assert 'even if "pin" moves nothing' in flag and "add a third item" in flag
    [flag] = pins("q7 Beta", "q7 Alpha")  # a list that puts new items first has it already (#367)
    assert "where new items go first" in flag
    assert pins("q7 Alpha", "q7 Beta", pinned="q7 Beta") == []  # the other flag is said of it
    assert pins("q7 Alpha", "q7 Beta", goal="Let me pin an entry.") == []


def test_the_field_is_not_written_where_there_is_nothing_to_say() -> None:
    assert Expectation.model_validate(PINNED_IN_AL).within is not None  # a count's place is its own
    assert ExpectationOutcome(description="x", passed=True).by_own_name is False


# -- it is flagged, and nobody but a person changes it -----------------------------------------------------------


def _fill(value: str, label: str = "Task") -> dict[str, Any]:
    return {"action": "fill", "target": {"label": label}, "value": value}


def _checked(steps: list[dict[str, Any]], *expect: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": steps, "expect": [*expect, NO_ERRORS]})


def _starred(name: str, *expect: dict[str, Any], more: tuple[dict[str, Any], ...] = ()) -> Check:
    return _checked([_fill(name), *more, _add(name)[1], _press(name)], _count(STARRED, name, min=1, max=1), *expect)


@pytest.mark.parametrize(
    ("name", "flagged"),
    [
        ("star-own-name", {"star-unstar-task", "starred-state-persists-after-reload", "unstarred-state-persists-after-reload", "star-two-tasks"}),
        ("pin-own-name", {"pin-entry-shows-pinned-state", "unpin-entry-removes-pinned-state", "pinned-entries-come-first"}),
    ],
)
def test_who_approves_a_live_contract_is_told_which_checks_and_what_to_change(tmp_path: Path, name: str, flagged: set[str]) -> None:
    live = ContractStore(tmp_path)
    contract = _live(name).model_copy(update={"approval": None})
    live.save(contract)
    said = CliRunner().invoke(cli, ["contract", "approve", contract.id, "--dir", str(tmp_path), "--by", "test"], env={"COLUMNS": "4000"})
    assert said.exit_code == 0, said.output
    told = {line.split("[", 1)[1].split("]", 1)[0]: line for line in said.output.splitlines() if HELD_BY_NAME in line}
    assert set(told) == flagged
    assert all('start what the check types with a short tag that shares no word with the goal, such as "q7k3v alpha"' in line for line in told.values())
    assert live.load(contract.id).criteria == contract.criteria  # and nothing changed them


@pytest.mark.anyio
async def test_neither_drafter_changes_what_a_check_types(tmp_path: Path, fake_llm: Any) -> None:
    """0.11.1 only flags. Code gave such a check another name for a while: a filter typed a part of the old one, an
    avatar showed its initials, and the check then failed on a right app with no flag left."""
    typed = "starred-x-one alpha"
    raw = {"id": "starred-x-one", "description": "A starred task shows a badge", "check": _starred(typed).model_dump(mode="json", exclude_none=True)}
    model = ScriptedChatModel(submit(behaviours=["A task can be starred"], checks=[raw]), *(submit(checks=[]) for _ in range(3)))
    drafted = await run_intent("Let me star a task. A starred task is marked.", model, ui_snapshot='- textbox "Task"', run_dir=tmp_path)
    assert [step.value for c in drafted.checks for step in c.check.steps if step.action == "fill"] == [typed]

    analyzer = GoalAnalyzer(llm_provider=fake_llm(*[json.dumps({"summary": "star", "acceptance_criteria": [raw]})] * 2))
    session = VerificationSession(tmp_path, RunDir.create(tmp_path))
    contract = await session.compile(GOAL, analyzer, "star", ui_snapshot='- textbox "Task"')

    async def trial(_again: Contract) -> None:
        return None

    contract = (await redraft_once(analyzer, contract, None, trial, ui_snapshot='- textbox "Task"')).contract
    [check] = [c.check for c in contract.criteria if c.id == "starred-x-one"]
    assert check == _starred(typed)
    assert _own(contract_flags(contract)["starred-x-one"])


# -- what a hostile drafter answers ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "seen"),
    [
        (  # the name holds the text another expectation looks for
            _starred("starred-x-one alpha", {"kind": "visible", "target": {"text": "1 task saved"}}),
            _starred("1 task saved q7", {"kind": "visible", "target": {"text": "1 task saved"}}),
            None,
        ),
        (  # a quantity of 2 is 0
            _starred("starred-x-one alpha", {"kind": "text", "target": {"test_id": "total"}, "equals": "2 items"}, more=(_fill("2", "Quantity"),)),
            _starred("q7 alpha", {"kind": "text", "target": {"test_id": "total"}, "equals": "0 items"}, more=(_fill("0", "Quantity"),)),
            None,
        ),
        (  # an invalid address is a valid one
            _starred("starred-x-one alpha", {"kind": "hidden", "target": {"text": "Sent"}}, more=(_fill("not-an-email", "Email"),)),
            _starred("q7 alpha", {"kind": "hidden", "target": {"text": "Sent"}}, more=(_fill("a@b.co", "Email"),)),
            None,
        ),
        (_starred("starred-x-one alpha"), _starred("Buy milk"), '- listitem "Buy milk"\n- button "Add"'),  # the page has it already
        (  # a name a pattern reads as "or"
            _starred("starred-x-one alpha", {"kind": "text", "target": {"test_id": "last"}, "matches": "^starred-x-one alpha is starred$"}),
            _starred("q7|", {"kind": "text", "target": {"test_id": "last"}, "matches": "^q7| is starred$"}),
            None,
        ),
        (_starred("starred-x-one alpha"), _starred("q7 alpha"), None),  # and the plain answer: nothing tells it from the others
    ],
)
def test_no_answer_of_the_model_changes_what_a_check_types(old: Check, new: Check, seen: str | None) -> None:
    first: list[Drafted] = [("c", "what c says", old)]
    assert settle(GOAL, first, [("c", "what c says", new)], seen) == first
    assert not [note for note in notes(GOAL, first, seen) if HELD_BY_NAME in note.flag]
    # Nor when something else of the check goes back and the answer brings another name with it.
    read_back = {"kind": "value", "target": {"label": "Note"}, "equals": "hello"}
    also: list[Drafted] = [("c", "what c says", _checked([*_steps(old), _fill("hello", "Note")], *_expects(old), read_back))]
    assert notes(GOAL, also, seen)
    answer = _checked([*_steps(new), _fill("hello", "Note")], *_expects(new))
    assert settle(GOAL, also, [("c", "what c says", answer)], seen) == also


def _steps(check: Check) -> list[dict[str, Any]]:
    return [step.model_dump(mode="json", exclude_none=True) for step in check.steps]


def _expects(check: Check) -> list[dict[str, Any]]:
    return [e.model_dump(mode="json", exclude_none=True) for e in check.expect if e.kind != "no_errors"]


def test_the_round_no_longer_speaks_of_names() -> None:
    held = _starred("starred-x-one alpha", {"kind": "value", "target": {"label": "Task"}, "equals": "starred-x-one alpha"})
    drafts: list[Drafted] = [("c", "what c says", held)]
    asked = notes(GOAL, drafts)
    assert HELD_BY_NAME not in ask_text(asked, drafts, page_data) and "other names" not in ask_text(asked, drafts, page_data)
