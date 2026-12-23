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
from typing import Any

import pytest

from contexer.contract import Contract, ContractStore
from contexer.contract.filters import CANNOT_BOTH, contradictions
from contexer.contract.lint import check_flags, contract_flags
from contexer.contract.owndata import HELD_BY_NAME, ORDER_AGAINST_GOAL
from contexer.contract.sendback import ask_text, notes, settle
from contexer.controller import RunSettings
from contexer.crew.checkfacts import check_facts, suspected
from contexer.crew.intent import intent_prompt
from contexer.graph import GraphController
from contexer.verification.checks import (
    Check,
    CheckResult,
    Expectation,
    ExpectationOutcome,
    Locator,
    holds,
    only_by_name,
)
from contexer.verification.runner import CheckRunner
from contexer.workflow.criteria import CHECK_DSL_GUIDE
from tests.fakes import AgentScript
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


def test_with_a_neutral_tag_neither_live_contract_has_such_a_flag() -> None:
    for name in ("star-own-name", "pin-own-name"):
        data = json.loads(_raw(name))
        for n, criterion in enumerate(data["criteria"]):
            check = json.dumps(criterion["check"])
            typed = [s["value"].split()[0] for s in criterion["check"]["steps"] if s["action"] == "fill" and "-" in s["value"]]
            for tag in set(typed):
                check = check.replace(tag, f"q{n}")
            criterion["check"] = json.loads(check)
        found = contract_flags(Contract.model_validate(data))
        assert [flag for flags in found.values() for flag in _own(flags)] == []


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
</ul><p>Save A</p><p>Unsave a</p><p>saved</p><input value="typed-by-a-person">"""


@pytest.fixture(scope="module")
def page_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = PAGE.encode()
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


async def _seen(url: str, *expect: dict[str, Any]) -> list[ExpectationOutcome]:
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False)
    [result] = await runner.run(url, [("c", Check.model_validate({"steps": [], "expect": list(expect)}))])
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
    [fields] = await _seen(page_url, {"kind": "count", "target": {"role": "textbox"}, "max": 0})
    assert fields.actual == "1 matching: textbox"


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
async def test_the_rule_and_the_browser_match_a_name_alike(page_url: str) -> None:
    said = ["Save A", "Unsave a", "saved"]
    for text in ("save", "SAVE A", "saved", "a", "unsave"):
        [seen] = await _seen(page_url, {"kind": "count", "target": {"text": text, "within": {"css": "body"}}, "min": 99})
        wanted = [f'p "{s}"' for s in said if holds(Locator(text=text), s)]
        assert [part for part in wanted if part in seen.actual] == wanted
        assert seen.actual.count('p "') == len(wanted), (text, seen.actual)


def test_an_element_is_only_the_name_when_nothing_but_the_name_holds_the_text() -> None:
    star, badge = Locator(role="button", name="Star"), Locator(text="Starred")
    assert only_by_name(star, "Delete star-two gamma", "star-two gamma")
    assert not only_by_name(star, "Star star-two gamma", "star-two gamma")
    assert only_by_name(badge, "starred-x alpha", "starred-x alpha First message")
    assert not only_by_name(badge, "Starred", "Starred alpha")  # called exactly that: the mark itself
    assert not only_by_name(badge, "★ Starred", "starred alpha")


# -- what goes back ----------------------------------------------------------------------------------------------


def _drafts(raw: dict[str, Check]) -> list[tuple[str, str, Check]]:
    return [(name, f"What {name} says", check) for name, check in raw.items()]


def _badge(name: str) -> Check:
    return _check(name, _count(STARRED, name, min=1, max=1), _count({"role": "button", "name": "Unstar"}, name, min=1, max=1))


def test_the_check_goes_back_once_and_the_same_check_with_another_tag_is_kept() -> None:
    first = _drafts({"starred-task": _badge("starred-task alpha")})
    [note] = notes(GOAL, first)
    assert HELD_BY_NAME in note.flag and note.check_id == "starred-task"
    told = ask_text([note], first)
    assert "change only the text the check types" in told and "q7" in told and "other steps" not in told
    kept = settle(GOAL, first, _drafts({"starred-task": _badge("q7 alpha")}))
    assert kept[0][2] == _badge("q7 alpha") and notes(GOAL, kept) == []


def test_an_answer_that_changes_more_than_the_data_is_not_kept() -> None:
    first = _drafts({"starred-task": _badge("starred-task alpha")})
    gutted = _check("q7 alpha", _count(STARRED, "q7 alpha", min=1), _count(STARRED, "q7 alpha", min=1))
    other = Check.model_validate({**_badge("q7 alpha").model_dump(exclude_none=True), "steps": _add("q7 alpha")})
    half = Check.model_validate({**_badge("q7 alpha").model_dump(exclude_none=True), "steps": [*_add("q7 alpha"), _press("starred-task alpha")]})
    for check in (gutted, other, half, _badge("starred-task beta")):
        assert settle(GOAL, first, _drafts({"starred-task": check})) == first


def test_a_check_with_another_finding_may_change_that_too() -> None:
    held = _check("starred-task alpha", _count(STARRED, "starred-task alpha", min=1, max=1), {"kind": "value", "target": {"label": "Task"}, "equals": "starred-task alpha"})
    mended = _check("q7 alpha", _count(STARRED, "q7 alpha", min=1, max=1), {"kind": "value", "target": {"label": "Task"}, "equals": ""})
    first = _drafts({"starred-task": held})
    assert settle(GOAL, first, _drafts({"starred-task": mended}))[0][2] == mended


def test_the_guide_asks_for_a_neutral_tag_and_says_how_to_prove_first() -> None:
    for told in (CHECK_DSL_GUIDE, intent_prompt()):
        flat = " ".join(told.split())
        assert "include the criterion id" not in flat
        assert "no word with the goal" in flat and '"q7 alpha"' in flat and "never the criterion id" in flat
        assert "sorts first in the alphabet" in flat


def test_checks_that_differ_only_by_a_neutral_tag_are_still_compared() -> None:
    # The comparisons of #312 take a check's data tag out. The id was that tag; now it is "q7".
    only = {"action": "click", "target": {"role": "checkbox", "name": "Starred only"}}
    acts = Check.model_validate({"steps": [*_add("q7 alpha"), only, _press("q7 alpha")], "expect": [NO_ERRORS]})
    gone = Check.model_validate({"steps": [*_add("k3 alpha"), only], "expect": [{"kind": "hidden", "target": _item("k3 alpha")}]})
    assert [CANNOT_BOTH in gap.flag for gap in contradictions([("acts", acts), ("gone", gone)])] == [True]
    assert "sibling_hidden" in [fact.kind for fact in check_facts("acts", acts, {"acts": acts, "gone": gone})]
    # And a tag that is not the check's id, as "star-and-unstar-task" in the check star-unstar-task.
    slug = Check.model_validate(json.loads(acts.model_dump_json(exclude_none=True).replace("q7", "star-and-unstar-task")))
    assert "sibling_hidden" in [fact.kind for fact in check_facts("star-unstar-task", slug, {"gone": gone})]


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
async def test_the_same_contract_with_neutral_data_passes_on_the_same_code(tmp_path: Path) -> None:
    tags = {f"q{n}": tag for n, tag in enumerate(("star-and-unstar-task", "unstarred-state-persists-after-reload", "star-two-tasks"), 1)}
    outcome, agent = await _run(tmp_path, _live("star-own-name", **tags), [_turn(_labelled(star_js()))])
    assert len(agent.prompts) == 1 and outcome.terminal == "succeeded", outcome.reason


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
    for goal in ("Pinned entries move to the top.", "Let me pin an entry. It is then shown first."):
        assert _order("q7 Beta", goal=goal), goal


def test_the_order_check_goes_back_and_one_that_acts_on_the_first_is_kept() -> None:
    def pins(name: str, *expect: dict[str, Any]) -> Check:
        order = {"kind": "order", "target": {"role": "listitem"}}
        return Check.model_validate({"steps": [*_add("q7 Beta"), *_add("q7 Alpha"), _press(name, "Pin")], "expect": [*(expect or (order,)), NO_ERRORS]})

    first = _drafts({"first": pins("q7 Beta")})
    [note] = [n for n in notes(PIN_GOAL, first) if ORDER_AGAINST_GOAL in n.flag]
    assert note.rewrite and "sorts first in the alphabet" in ask_text([note], first)
    assert settle(PIN_GOAL, first, _drafts({"first": pins("q7 Alpha")}))[0][2] == pins("q7 Alpha")
    assert settle(PIN_GOAL, first, _drafts({"first": pins("q7 Beta", {"kind": "title", "contains": "x"})})) == first


def test_the_field_is_not_written_where_there_is_nothing_to_say() -> None:
    assert Expectation.model_validate(PINNED_IN_AL).within is not None  # a count's place is its own
    assert ExpectationOutcome(description="x", passed=True).by_own_name is False
