"""An item named by the heading it is ``under``, when a page has two of that name (#350).

Seen live: a page lists each medicine twice, in "Today's medicines" and in "Current medicines", and a scope that
matches two elements is refused, so six drafted checks of six could not run. The pages here are made to be read
wrongly: every one that gives no item is one where a check would otherwise read, or press, another row.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from contexer.browser.tools import Target
from contexer.contract import Contract
from contexer.contract.coverage import required_texts
from contexer.contract.gaps import NOT_TWICE, gap_flags
from contexer.controller.prompts import RULES, repair_prompt
from contexer.crew.checkfacts import check_facts, suspected
from contexer.crew.intent import intent_prompt
from contexer.gate.redraft import missed_steps, renames_only
from contexer.graph.doubt import doubted_labels, only_doubted
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome, Locator, Step
from contexer.verification.models import AcceptanceCriterion
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.criteria import CHECK_DSL_GUIDE, parse_check
from tests.test_repair_prompt import run_result, todo

NOW, DAY, NAME = "Current medicines", "Today's medicines", "Atorvastatin 20 mg"


def item(heading: str = NOW, name: str = NAME) -> dict[str, Any]:
    return {"role": "listitem", "name": name, "under": heading}


def inside(target: dict[str, Any], heading: str = NOW, name: str = NAME) -> dict[str, Any]:
    return {**target, "within": item(heading, name)}


STOP = {"role": "button", "name": "Stop"}


# -- the language ---------------------------------------------------------------------------------


def test_the_line_a_person_reads_says_the_heading() -> None:
    step = Step.model_validate({"action": "click", "target": inside(STOP)})
    assert step.describe() == 'click button "Stop" in listitem "Atorvastatin 20 mg" under "Current medicines"'
    spaced = Locator.model_validate(item("  Current \n medicines "))
    assert spaced.under == NOW and spaced.bare() == Locator(role="listitem", name=NAME)


@pytest.mark.parametrize(
    "scope",
    [
        {"role": "listitem", "under": NOW},  # any item: which one is not said
        {"role": "button", "name": "Stop", "under": NOW},
        {"role": "region", "name": "Doses", "under": NOW},
        {"text": NAME, "under": NOW},
        {"css": "li", "under": NOW},
        {"role": "listitem", "name": NAME, "under": "  "},
    ],
)
def test_only_one_named_item_is_under_a_heading(scope: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="'under' takes the text of a heading"):
        Locator.model_validate(scope)


def test_a_target_is_not_under_a_heading_itself_and_the_reason_says_where_it_goes() -> None:
    for part in ({"steps": [{"action": "click", "target": item()}], "expect": [{"kind": "no_errors"}]}, {"expect": [{"kind": "hidden", "target": item()}]}):
        with pytest.raises(ValidationError, match="it goes in the 'within' of the target"):
            Check.model_validate(part)
        assert parse_check("c", part) is None


def test_the_heading_is_part_of_what_is_approved_and_a_contract_without_one_hashes_as_before() -> None:
    def contract(target: dict[str, Any]) -> Contract:
        check = Check.model_validate({"steps": [{"action": "click", "target": target}], "expect": [{"kind": "no_errors"}]})
        return Contract(id="c", goal="g", criteria=[AcceptanceCriterion(id="a", description="d", verification_method="interactive_test", check=check)])

    plain = {**STOP, "within": {"role": "listitem", "name": NAME}}
    assert "under" not in contract(plain).model_dump_json(exclude_none=True, by_alias=True)
    assert len({contract(t).content_hash() for t in (plain, inside(STOP), inside(STOP, DAY))}) == 3


def test_what_reads_the_checks_reads_the_heading() -> None:
    one = Check.model_validate({"steps": [{"action": "click", "target": inside(STOP)}], "expect": [{"kind": "no_errors"}]})
    assert required_texts(one) == ["Stop", NAME, NOW]  # a heading the page does not have fails the check
    asked = Target.model_validate(inside(STOP))
    assert Locator.model_validate(asked.model_dump(exclude_none=True)) == one.steps[0].target

    def presses(*pressed: tuple[str, str]) -> Check:
        steps = [{"action": "click", "target": inside({"role": "button", "name": name}, heading)} for name, heading in pressed]
        return Check.model_validate({"steps": steps, "expect": [{"kind": "visible", "target": {"text": "Hidden"}}]})

    seen = '- listitem "A"\n  - button "Hide"\n- listitem "B"\n  - button "Hide"'
    goal = "An item can be hidden and unhidden"
    back = ("back", presses(("Hide", NOW), ("Unhide", NOW)))
    apart = gap_flags(goal, [("a", presses(("Hide", NOW))), ("b", presses(("Hide", DAY))), back], seen)
    assert any(NOT_TWICE in flag for flag in apart), apart  # the same name under two headings is two items
    both = gap_flags(goal, [("a", presses(("Hide", NOW), ("Hide", DAY))), back], seen)
    assert not any(NOT_TWICE in flag for flag in both), both


def test_a_sibling_that_says_the_item_is_nowhere_is_still_a_contradiction() -> None:
    press = {"action": "click", "target": {"role": "button", "name": "Clear"}}
    mine = Check.model_validate({"steps": [press, {"action": "click", "target": inside(STOP)}], "expect": [{"kind": "no_errors"}]})
    other = Check.model_validate({"steps": [press], "expect": [{"kind": "hidden", "target": {"role": "listitem", "name": NAME}}]})
    assert [f.kind for f in check_facts("mine", mine, {"mine": mine, "other": other})] == ["sibling_hidden"]


# -- what the models are told ---------------------------------------------------------------------


def test_the_drafting_model_is_told_when_to_say_the_heading_and_how_a_plain_row_s_control_is_named() -> None:
    for told in (" ".join(intent_prompt().split()), " ".join(CHECK_DSL_GUIDE.split())):
        assert '"under": "Current medicines"' in told and "two lists" in told
        assert "only when the page has that heading once and nothing but the list follows it" in told
        assert '"Edit Car loan"' in told and "already on the page keeps its name" in told


def test_the_coding_agent_is_told_that_a_longer_name_leaves_the_visible_text_alone() -> None:
    told = " ".join(RULES.split())
    assert "Where a name is longer than the text shown, keep the text and put the name in aria-label." in told


# -- the pages ------------------------------------------------------------------------------------


def li(mark: str, name: str = NAME, more: str = "") -> str:
    return f'<li><span>{name}</span> <b data-testid="mark">{mark}</b> <button>Stop</button>{more}</li>'


HERE = li("here")
OTHER = li("other", "Bisoprolol 5 mg")
DOSES = f"<section><div><h2>{DAY}</h2><p>Tuesday</p></div><ul>{li('dose')}</ul></section>"
CURRENT = f"<section><div><h2>{NOW}</h2><label><input type=checkbox> Show stopped</label></div><ul>{HERE}{OTHER}</ul></section>"
H = f"<h2>{NOW}</h2>"

# (the page, the heading a check names, the mark of the item it reads; "" when it may read none)
PAGES: dict[str, tuple[str, str, str]] = {
    "the page of the issue": (DOSES + CURRENT, NOW, "here"),
    "its other list": (DOSES + CURRENT, DAY, "dose"),
    "lists and headings side by side": (f"<div><h2>{DAY}</h2><ul>{li('dose')}</ul>{H}<ul>{HERE}</ul></div>", NOW, "here"),
    "a heading by its role": (f'<div><div role=heading aria-level=2>{NOW}</div><ul>{HERE}</ul></div>', NOW, "here"),
    "a card that is an article": (f"<article><h2>{DAY}</h2><ul>{li('dose')}</ul></article><article>{H}<ul>{HERE}</ul></article>", NOW, "here"),
    "items with headings of their own": (f"{H}<ul><li><h3>Bisoprolol 5 mg</h3></li><li><h3>{NAME}</h3><b data-testid=mark>here</b></li></ul>", NOW, "here"),
    "a description in the heading's block": (f"<div><div>{H}<p>What you take now</p></div><ul>{HERE}</ul></div>", NOW, "here"),
    "a status between them": (f"<div>{H}<p role=status>Saved</p><ul>{HERE}</ul></div>", NOW, "here"),
    "a longer name beside it": (f"<section>{H}<ul>{HERE}{li('xr', NAME + ' XR')}</ul></section>", NOW, "here"),
    "a no-break space in the heading": (f"<section><h2>Current&nbsp;medicines</h2><ul>{HERE}</ul></section>", NOW, "here"),
    "a level skipped, read under the nearer heading": (f"<section>{H}<h4>As needed</h4><ul>{HERE}</ul></section>", "As needed", "here"),
    # Nothing below may be read.
    "two headings of the same text": (CURRENT + CURRENT.replace("here", "again"), NOW, ""),
    "a second one that is hidden": (f"<h2 hidden>{NOW}</h2>{CURRENT}", NOW, ""),
    "the heading inside the row": (f"<ul><li>{H}{NAME} <b data-testid=mark>x</b><button>Stop</button></li></ul>", NOW, ""),
    "the heading inside the row before": (f"<ul><li>{H}Bisoprolol 5 mg</li>{HERE}</ul>", NOW, ""),
    "a heading level skipped": (f"<section>{H}<h4>As needed</h4><ul>{HERE}</ul></section>", NOW, ""),
    "a hidden heading between": (f"<section>{H}<h4 hidden>As needed</h4><ul>{HERE}</ul></section>", NOW, ""),
    "a nested list": (f"<section>{H}<ul><li>Bisoprolol 5 mg, not with <button>Stop</button><ul>{HERE}</ul></li></ul></section>", NOW, ""),
    "the item in the other list only": (DOSES + CURRENT.replace(HERE, ""), NOW, ""),
    "a longer name here, the item elsewhere": (
        f"<section><h2>{DAY}</h2><ul><li aria-label='{NAME}'><b data-testid=mark>dose</b><button>Stop</button></li></ul></section>"
        f"<section>{H}<ul>{li('xr', NAME + ' XR')}</ul></section>", NOW, "",
    ),
    "the list not drawn, the next in its own section": (f"<section>{H}<p>None</p></section><section><div>Stopped</div><ul>{HERE}</ul></section>", NOW, ""),
    "the list not drawn, the next titled in a div": (f"<div><div>{H}<p>None</p></div><div><div>Stopped</div><ul>{HERE}</ul></div></div>", NOW, ""),
    "side by side, the next title no heading": (f"<div>{H}<ul>{OTHER}</ul><div>Stopped</div><ul>{HERE}</ul></div>", NOW, ""),
    "the next title a button": (f"<div>{H}<ul>{OTHER}</ul><button>Stopped</button><ul>{HERE}</ul></div>", NOW, ""),
    "a table with a caption": (f"{H}<table><caption>Stopped</caption><tr><td>{NAME}</td></tr></table><ul>{HERE}</ul>", NOW, ""),
    "both lists in one live region": (f"<main aria-live=polite><div>{H}<p>None</p></div><div><div>Stopped</div><ul>{HERE}</ul></div></main>", NOW, ""),
    "a live region that is off": (f"<main aria-live=off><div>{H}<p>None</p></div><div><div>Stopped</div><ul>{HERE}</ul></div></main>", NOW, ""),
    "a row of headings over two columns": (f"<div><div><h2>{DAY}</h2>{H}</div><div><ul>{HERE}</ul><ul>{OTHER}</ul></div></div>", NOW, ""),
    "another item here that mentions it": (DOSES + f"<section>{H}<ul>{li('y', 'Bisoprolol 5 mg, not with ' + NAME)}</ul></section>", NOW, ""),
    "the heading below the list": (f"<div><ul>{HERE}</ul>{H}</div>", NOW, ""),
    "a longer heading": (f"<div><h2>{NOW} (2)</h2><ul>{HERE}</ul></div>", NOW, ""),
    "a title that is no heading": (f"<section><div>{NOW}</div><ul>{HERE}</ul></section>", NOW, ""),
    "a heading in a hidden part": (f"<div hidden>{CURRENT}</div>{DOSES}", NOW, ""),
    "a heading in a closed part": (f"<details><summary>More</summary>{CURRENT}</details>{DOSES}", NOW, ""),
    "the item hidden under a heading in sight": (f"<section>{H}<ul hidden>{HERE}</ul></section>{DOSES}", NOW, ""),
    "the only one, hidden, its name split": (f"<section>{H}<ul hidden><li><b>Atorvastatin</b><i>20 mg</i> <b data-testid=mark>x</b><button>Stop</button></li></ul></section>", NOW, ""),
    "two of the item under the heading": (f"<section>{H}<ul>{HERE}{li('twice')}</ul></section>", NOW, ""),
    "the control in an item inside the item": (f"<section>{H}<ul><li>{NAME}<ul><li>Note <b data-testid=mark>x</b><button>Stop</button></li></ul></li></ul></section>", NOW, ""),
}
SHELL = '<!doctype html><html><head><meta charset="utf-8"><title>App</title><link rel="icon" href="data:,"></head><body>{}</body></html>'


def _serve(site: Path, pages: dict[str, str]) -> None:
    for name, body in pages.items():
        (site / name).write_text(SHELL.format(body), encoding="utf-8")


async def _run(site: Path, checks: list[tuple[str, dict[str, Any]]]) -> dict[str, CheckResult]:
    runner = CheckRunner(action_timeout=0.6, expect_timeout=0.4, replay_failed=False)
    with StaticAppServer(site) as server:
        results = await runner.run(server.url, [(name, Check.model_validate(check)) for name, check in checks])
    return {name: result for (name, _), result in zip(checks, results, strict=True)}


@pytest.mark.anyio
async def test_the_item_read_is_the_one_under_the_heading_or_none(tmp_path: Path) -> None:
    _serve(tmp_path, {"index.html": "", **{f"p{n}.html": body for n, (body, _, _) in enumerate(PAGES.values())}})
    mark, checks = {"test_id": "mark"}, []
    for n, (name, (_, heading, read)) in enumerate(PAGES.items()):
        opened = {"action": "goto", "value": f"/p{n}.html"}
        found = [
            ("read", {"steps": [opened], "expect": [{"kind": "text", "target": inside(mark, heading), "matches": read or "."}]}),
            # Each holds of an item that has no such text, and may not hold of an item that is not there.
            ("hidden", {"steps": [opened], "expect": [{"kind": "hidden", "target": inside({"text": "Running low"} if read else mark, heading)}]}),
            ("none", {"steps": [opened], "expect": [{"kind": "count", "target": {"text": "Running low"} if read else mark, "within": item(heading), "max": 0}]}),
        ]
        if not read:
            found.append(("press", {"steps": [opened, {"action": "click", "target": inside(STOP, heading)}], "expect": [{"kind": "no_errors"}]}))
        checks += [(f"{name}: {what}", check) for what, check in found]

    results = await _run(tmp_path, checks)
    wrong = [f"{name}: {result.summary()}" for name, result in results.items() if result.passed != bool(PAGES[name.rpartition(": ")[0]][2])]
    assert not wrong, "\n\n".join(wrong)


@pytest.mark.anyio
async def test_the_reason_says_what_stands_in_the_way(tmp_path: Path) -> None:
    said = {
        "two headings of the same text": f'2 headings on the page say "{NOW}"',
        "a title that is no heading": f'no heading "{NOW}" in sight on the page',
        "side by side, the next title no heading": "may be the title of another list",
        "a row of headings over two columns": "another heading or text stands between them",
        "another item here that mentions it": "another item on the page says exactly that, and the one here more",
        "the item in the other list only": f'no listitem "{NAME}" under the heading "{NOW}" (1 elsewhere on the page)',
        "the item hidden under a heading in sight": "it is there and not in sight",
        "the only one, hidden, its name split": "it is there and not in sight",
        "two of the item under the heading": f'matched 2 elements under "{NOW}"',
        "the control in an item inside the item": "is in an item inside",
    }
    _serve(tmp_path, {"index.html": "", **{f"p{n}.html": PAGES[name][0] for n, name in enumerate(said)}})
    results = await _run(
        tmp_path,
        [(name, {"steps": [{"action": "goto", "value": f"/p{n}.html"}, {"action": "click", "target": inside(STOP)}], "expect": [{"kind": "no_errors"}]}) for n, name in enumerate(said)],
    )
    for name, reason in said.items():
        result = results[name]
        assert not result.passed and result.blocked and reason in (result.failed_step or "") and reason in result.near, result.summary()
        # A page with no such heading is the app's to repair; what a page does not tell is a person's to decide.
        assert result.not_told == (name != "a title that is no heading"), result.summary()


@pytest.mark.anyio
async def test_an_expectation_the_page_does_not_tell_is_doubted_and_one_that_is_not_met_is_repaired(tmp_path: Path) -> None:
    pages = {"told": DOSES + CURRENT, "gone": DOSES + CURRENT.replace(HERE, ""), "no heading": DOSES}
    _serve(tmp_path, {"index.html": "", **{f"p{n}.html": body for n, body in enumerate(pages.values())}})
    low = {"kind": "text", "target": inside({"test_id": "mark"}), "equals": "12 left"}
    count = {"kind": "count", "target": {"text": "12 left"}, "within": item(), "min": 1}
    checks = [
        (f"{name}: {what}", {"steps": [{"action": "goto", "value": f"/p{n}.html"}], "expect": [expectation]})
        for n, name in enumerate(pages)
        for what, expectation in (("text", low), ("count", count))
    ]
    results = await _run(tmp_path, checks)
    assert not any(result.passed for result in results.values())
    assert {name for name, result in results.items() if result.outcomes[0].not_told} == {"gone: text", "gone: count"}


# -- a page that does not tell the item: a person decides, with no browser ------------------------------

TWICE = f'2 headings on the page say "{NOW}"; "under" has to name one'


def _refused(**more: Any) -> CheckResult:
    return CheckResult(criterion_id="complete-decrements", passed=False, **more)


STEP = _refused(failed_step=f"step 1 'click button \"Stop\"' ({TWICE})", blocked=True, not_told=True)
EXPECTED = _refused(outcomes=[ExpectationOutcome(description='text "Low" is visible', passed=False, actual=f"<no matching element>: {TWICE}", not_told=True)])


@pytest.mark.parametrize("result", [STEP, EXPECTED], ids=["a step", "an expectation"])
def test_no_coding_turn_is_spent_on_a_page_that_does_not_tell_the_item(result: CheckResult) -> None:
    other = ExpectationOutcome(description='text "Saved" is visible', passed=False, actual="<no matching element>")
    for failed in (result, result.model_copy(update={"outcomes": [*result.outcomes, other]})):
        assert (fact := suspected([], failed)) is not None and fact.kind == "not_told" and NOW not in fact.line
    run = run_result({"complete-decrements": result})
    [(label, fact_line)] = doubted_labels(run).items()
    reason = only_doubted(run)
    assert reason.startswith("the check may be one no correct page can pass, or the app did not do it.") and fact_line in reason
    assert TWICE not in repair_prompt(todo(), run, doubted={label: fact_line}, repeated=[], reverted_from=None)


def test_a_missing_heading_is_repaired() -> None:
    assert suspected([], STEP.model_copy(update={"not_told": False})) is None


def test_a_draft_the_page_refuses_goes_back_to_the_model_before_a_person_sees_it() -> None:
    check = Check.model_validate({"steps": [{"action": "click", "target": inside(STOP)}], "expect": [{"kind": "no_errors"}]})
    criterion = AcceptanceCriterion(id="complete-decrements", description="d", verification_method="interactive_test", check=check)
    draft = Contract(id="c", goal='Each medicine has a "Stop" button', criteria=[criterion])
    tried = STEP.model_copy(update={"missing_target": check.steps[0].target.within.describe(), "near": TWICE})  # type: ignore[union-attr]
    [missed] = missed_steps(draft, run_result({"complete-decrements": tried}))  # though the goal names "Stop"
    assert missed.near == TWICE

    def to(scope: dict[str, Any]) -> Check:
        return Check.model_validate({"steps": [{"action": "click", "target": {**STOP, "within": scope}}], "expect": [{"kind": "no_errors"}]})

    assert renames_only(check, to(item("My medicines")))
    assert not renames_only(check, to({"role": "listitem", "name": NAME}))  # two lists have it: that would be a guess


# -- after a step ---------------------------------------------------------------------------------

# Two lists of the same medicines; "Save" in a row of the second calls the app under test, `save(row, value)`.
APP = (
    f"""<section><h2>{DAY}</h2><ul id=day><li><span>{NAME}</span> 08:00</li></ul></section>
<section><h2>{NOW}</h2><ul id=now>"""
    + "".join(
        f'<li><span>{name}</span> <i data-testid=left>20 left</i> <label>Tablets left <input></label> <button>Save</button></li>'
        for name in ("Bisoprolol 5 mg", NAME)
    )
    + """</ul></section>
<section><h2>Stopped medicines</h2><ul id=stopped></ul></section>
<script>
  const day = document.querySelector("#day li"), now = document.getElementById("now"), stopped = document.getElementById("stopped");
  const show = (row, value) => { (row.querySelector("[data-testid=left]") || row.appendChild(document.createElement("i"))).textContent = value + " left"; };
  const save = (row, value) => { %s };
  now.addEventListener("click", (event) => {
    if (event.target.tagName === "BUTTON") save(event.target.closest("li"), event.target.closest("li").querySelector("input").value);
  });
</script>"""
)
SAVES = {
    "right": "show(row, value)",
    "right, and the row moves to the top": "show(row, value); now.prepend(row)",
    "right, and the row is drawn anew with more text": "show(row, value); row.outerHTML = row.outerHTML.replace('</span>', '</span> (' + value + ' left)')",
    # Right too, and refused: the other list says the name alone, and this one is now called something longer.
    "the name in the row says more": "show(row, value); row.outerHTML = row.outerHTML.replace('20 mg', '20 mg (' + value + ' left)')",
    "nothing happens": "",
    "the row of the other list shows it": "show(day, value)",
    "the row that now stands in its place shows it": "now.prepend(row); show(now.lastElementChild, value)",
    "the row is gone": "row.remove()",
    "the row went to another list": "show(row, value); stopped.append(row)",
    "the list was closed": "show(row, value); now.hidden = true",
}


@pytest.mark.anyio
async def test_the_row_a_step_used_is_found_again_and_no_other_is_read_for_it(tmp_path: Path) -> None:
    # `changed` compares with the page as it was opened, before the first step.
    _serve(tmp_path, {"index.html": APP % "", **{f"s{n}.html": APP % body for n, body in enumerate(SAVES.values())}})
    left = {"test_id": "left"}
    expect = {
        "text": {"kind": "text", "target": inside(left), "equals": "12 left"},
        "changed": {"kind": "text", "target": inside(left), "changed": True},
        "not low": {"kind": "hidden", "target": inside({"text": "Running low"})},
        "none low": {"kind": "count", "target": {"text": "Running low"}, "within": item(), "max": 0},
    }
    checks = []
    for n, name in enumerate(SAVES):
        for what, expectation in expect.items():
            steps = [
                {"action": "goto", "value": f"/s{n}.html"},
                {"action": "fill", "target": inside({"label": "Tablets left"}), "value": "12"},
                {"action": "click", "target": inside({"role": "button", "name": "Save"})},
            ]
            checks.append((f"{name}: {what}", {"steps": steps, "expect": [expectation]}))
    passed = {name for name, result in (await _run(tmp_path, checks)).items() if result.passed}

    right = {f"{name}: {what}" for name in SAVES if name.startswith("right") for what in expect}
    # The row is there and has no "Running low": those two say nothing about the number, and are true.
    true = {f"{name}: {what}" for name in ("nothing happens", "the row of the other list shows it", "the row that now stands in its place shows it") for what in ("not low", "none low")}
    assert passed == right | true


@pytest.mark.anyio
async def test_an_item_that_moved_is_read_under_its_new_heading(tmp_path: Path) -> None:
    _serve(tmp_path, {"index.html": APP % SAVES["the row went to another list"]})
    steps = [{"action": "fill", "target": inside({"label": "Tablets left"}), "value": "12"}, {"action": "click", "target": inside({"role": "button", "name": "Save"})}]
    results = await _run(
        tmp_path,
        [
            (heading, {"steps": steps, "expect": [{"kind": "text", "target": inside({"test_id": "left"}, heading), "equals": "12 left"}]})
            for heading in ("Stopped medicines", NOW, DAY)
        ],
    )
    assert [name for name, result in results.items() if result.passed] == ["Stopped medicines"]


@pytest.mark.anyio
async def test_a_field_only_the_other_row_has_is_not_filled(tmp_path: Path) -> None:
    _serve(tmp_path, {"index.html": APP % ""})
    check = {"steps": [{"action": "fill", "target": inside({"label": "Tablets left"}, DAY), "value": "12"}], "expect": [{"kind": "no_errors"}]}
    result = (await _run(tmp_path, [("fill", check)]))["fill"]
    assert not result.passed and result.blocked and f'"{NAME}" under "{DAY}"' in (result.missing_target or ""), result.summary()
