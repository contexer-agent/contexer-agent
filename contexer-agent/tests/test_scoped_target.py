"""A target says which element it is inside, and a key of a target nobody reads is refused (#308).

Seen on a live run: the Intent agent drafted every click scoped to its card, ``click button "Mark applied"``
with ``"within": {"role": "article", "name": "Frontend Developer 1"}`` in the target. The target's model
ignored a key it did not know, so the approved contract said ``click button "Mark applied"`` and the replay
pressed the first of several identical buttons. What the person approved was not what the model wrote.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from contexer.contract import Contract, ContractStore
from contexer.contract.coverage import required_texts
from contexer.contract.gaps import NOT_TWICE, gap_flags
from contexer.contract.keys import unknown_keys
from contexer.contract.lint import named_targets
from contexer.contract.store import ContractError
from contexer.crew.intent import intent_prompt, run_intent
from contexer.verification.checks import Check, Expectation, Locator, Step
from contexer.verification.models import AcceptanceCriterion
from contexer.verification.near import not_found
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.criteria import CHECK_DSL_GUIDE, parse_check
from tests.fakes import ScriptedChatModel, submit

CARD = """
  <article aria-label="{name}">
    <h3>{title}</h3>
    <button>Mark applied</button>
    <label><input type="checkbox"> Saved</label>
    <span data-testid="status">Not applied</span>
  </article>"""

PAGE = (
    """<!doctype html>
<html><head><meta charset="utf-8"><title>Jobs</title><link rel="icon" href="data:,"></head>
<body>"""
    + CARD.format(name="Card 1", title="Frontend Developer 1")
    + CARD.format(name="Card 2", title="Frontend Developer 2")
    + CARD.format(name="Card 3", title="Frontend Developer 3")
    + CARD.format(name="Card 1 copy", title="A copy")
    + """
  <article aria-label="Card 5"><button>Remove</button><button>Remove</button><span data-testid="status">Not applied</span></article>
  <section aria-label="Twin"><button>Mark applied</button></section>
  <section aria-label="Twin"><button>Mark applied</button></section>
  <div id="late"></div>
  <script>
    document.addEventListener("click", (event) => {
      if (event.target.tagName !== "BUTTON") return;
      const card = event.target.closest("article, section");
      const status = card.querySelector("[data-testid=status]");
      if (status) status.textContent = "Applied";
      const badge = document.createElement("span");
      badge.setAttribute("data-testid", "badge");
      badge.textContent = "Done";
      card.appendChild(badge);
    });
    setTimeout(() => {
      document.getElementById("late").innerHTML =
        '<article aria-label="Card late"><button>Mark applied</button><span data-testid="status">Not applied</span></article>';
    }, 400);
  </script>
</body></html>
"""
)


def card(name: str) -> dict[str, str]:
    return {"role": "article", "name": name}


def button(name: str, inside: str) -> dict[str, Any]:
    return {"role": "button", "name": name, "within": card(inside)}


def status(inside: str, says: str) -> dict[str, Any]:
    return {"kind": "text", "target": {"test_id": "status", "within": card(inside)}, "equals": says}


def badge(kind: str, inside: str) -> dict[str, Any]:
    return {"kind": kind, "target": {"test_id": "badge", "within": card(inside)}}


@pytest.fixture(scope="module")
def app_url(tmp_path_factory: pytest.TempPathFactory):
    site: Path = tmp_path_factory.mktemp("site")
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def runner() -> CheckRunner:
    return CheckRunner(action_timeout=4.0, expect_timeout=1.0, replay_failed=False)  # a click has taken more than a second on a busy computer


async def ran(runner: CheckRunner, url: str, steps: list[dict[str, Any]], *expect: dict[str, Any]):
    [result] = await runner.run(url, [("scoped", Check.model_validate({"steps": steps, "expect": list(expect)}))])
    return result


# -- the language ---------------------------------------------------------------------------------


def test_a_target_may_say_what_it_is_inside_and_the_line_a_person_reads_says_it() -> None:
    step = Step.model_validate({"action": "click", "target": button("Mark applied", "Card 2")})
    assert step.target is not None and step.target.within == Locator(role="article", name="Card 2")
    assert step.describe() == 'click button "Mark applied" in article "Card 2"'
    fill = Step.model_validate({"action": "fill", "target": {"label": "Note", "within": {"role": "listitem"}}, "value": "hi"})
    assert fill.describe() == 'fill field labelled "Note" in listitem with "hi"'
    seen = Expectation.model_validate(badge("visible", "Card 2"))
    assert seen.describe() == '[data-testid="badge"] in article "Card 2" is visible'
    assert Expectation.model_validate(badge("hidden", "Card 1")).describe() == '[data-testid="badge"] in article "Card 1" is hidden or absent'
    assert Expectation.model_validate(status("Card 2", "Applied")).describe() == 'text of [data-testid="status"] in article "Card 2" equals "Applied"'
    check = Check.model_validate({"steps": [step.model_dump(exclude_none=True)], "expect": [seen.model_dump(exclude_none=True)]})
    assert check.describe_lines() == ['do:     click button "Mark applied" in article "Card 2"', 'expect: [data-testid="badge"] in article "Card 2" is visible']
    assert Check.model_validate(check.model_dump(exclude_none=True, by_alias=True)) == check


def test_a_scope_is_one_level_deep() -> None:
    nested = {"role": "button", "name": "Go", "within": {"role": "article", "name": "A", "within": {"role": "main"}}}
    with pytest.raises(ValidationError, match="one level"):
        Locator.model_validate(nested)
    with pytest.raises(ValidationError, match="one level"):
        Expectation.model_validate({"kind": "count", "target": {"text": "x"}, "within": nested["within"], "min": 1})


def test_within_beside_the_target_of_a_step_or_an_expectation_is_read_as_the_target_s_own() -> None:
    """Where a model puts the key is its own business; what it meant is not dropped."""
    beside = Step.model_validate({"action": "click", "target": {"role": "button", "name": "Mark applied"}, "within": card("Card 2")})
    assert beside == Step.model_validate({"action": "click", "target": button("Mark applied", "Card 2")})
    seen = Expectation.model_validate({"kind": "visible", "target": {"test_id": "badge"}, "within": card("Card 2")})
    assert seen == Expectation.model_validate(badge("visible", "Card 2")) and seen.within is None
    with pytest.raises(ValidationError, match="within"):
        Step.model_validate({"action": "press", "value": "Enter", "within": card("Card 2")})
    with pytest.raises(ValidationError, match="within"):
        Expectation.model_validate({"kind": "url", "contains": "/", "within": card("Card 2")})
    with pytest.raises(ValidationError, match="twice"):
        Expectation.model_validate({**badge("visible", "Card 2"), "within": card("Card 1")})


def test_a_count_keeps_its_own_within_and_one_in_its_target_is_read_as_that() -> None:
    """One place for it: beside the target, where it means every element it matches."""
    beside = Expectation.model_validate({"kind": "count", "target": {"text": "Done"}, "within": card("Card 2"), "min": 1})
    inside = Expectation.model_validate({"kind": "count", "target": {"text": "Done", "within": card("Card 2")}, "min": 1})
    assert inside == beside and inside.target == Locator(text="Done") and inside.within == Locator(role="article", name="Card 2")
    assert inside.describe() == 'at least 1 × text "Done" in each article "Card 2"'
    with pytest.raises(ValidationError, match="twice"):
        Expectation.model_validate({"kind": "count", "target": {"text": "Done", "within": card("Card 2")}, "within": card("Card 1"), "min": 1})


@pytest.mark.parametrize("key", ["exact", "nth", "index", "inside", "withn"])
def test_a_key_of_a_target_the_language_does_not_know_is_refused_by_name(key: str) -> None:
    with pytest.raises(ValidationError, match=f'"{key}" is not a key of a target') as refused:
        Locator.model_validate({"role": "button", "name": "Mark applied", key: card("Card 2")})
    assert '"within"' in str(refused.value)  # the keys it has are said
    assert parse_check("c", {"steps": [{"action": "click", "target": {"text": "Go", key: 1}}], "expect": [{"kind": "no_errors"}]}) is None


def test_the_other_names_a_target_has_always_taken_and_a_note_are_still_read() -> None:
    assert Locator.model_validate({"selector": "#go"}) == Locator(css="#go")
    assert Locator.model_validate({"testId": "go"}) == Locator.model_validate({"data-testid": "go"}) == Locator(test_id="go")
    assert Locator.model_validate({"text": "Go", "_comment": "the big one", "$note": 1, "//": "x"}) == Locator(text="Go")


# -- hashes ---------------------------------------------------------------------------------------


def _fixtures() -> list[Path]:
    return sorted((Path(__file__).parents[1] / "bench" / "fixtures").glob("*/app/.contexer/contracts/*.json"))


def test_a_contract_with_no_scope_hashes_as_it_did() -> None:
    """Every approved contract in the wild: the hash in its file is still the hash of its content."""
    files = _fixtures()
    assert len(files) >= 7
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        contract = Contract.model_validate(data)
        assert contract.content_hash() == data["approval"]["sha256"], path.name
        assert contract.status == "approved"
        assert '"within"' not in json.dumps([c.check.model_dump(mode="json", exclude_none=True) for c in contract.criteria if c.check])


def test_a_scope_is_part_of_what_is_approved() -> None:
    def contract(target: dict[str, Any]) -> Contract:
        check = Check.model_validate({"steps": [{"action": "click", "target": target}], "expect": [{"kind": "no_errors"}]})
        return Contract(id="c", goal="g", criteria=[AcceptanceCriterion(id="a", description="d", verification_method="interactive_test", check=check)])

    bare = contract({"role": "button", "name": "Mark applied"})
    assert contract(button("Mark applied", "Card 2")).content_hash() != bare.content_hash()
    assert contract(button("Mark applied", "Card 2")).content_hash() != contract(button("Mark applied", "Card 1")).content_hash()


# -- the browser ----------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_click_within_a_card_presses_that_card_s_button(runner: CheckRunner, app_url: str) -> None:
    result = await ran(
        runner,
        app_url,
        [{"action": "click", "target": button("Mark applied", "Card 2")}],
        status("Card 2", "Applied"),
        status("Card 1", "Not applied"),
        status("Card 3", "Not applied"),
        badge("visible", "Card 2"),
        badge("hidden", "Card 1"),
    )
    assert result.passed, result.summary()
    assert result.ambiguous == []  # the card has one such button: nothing was guessed
    assert 'text of [data-testid="status"] in article "Card 2" equals "Applied"' in result.summary()


@pytest.mark.anyio
async def test_the_same_click_with_no_scope_still_presses_the_first_and_says_so(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, [{"action": "click", "target": {"role": "button", "name": "Mark applied"}}], status("Card 1", "Applied"))
    assert result.passed, result.summary()
    assert len(result.ambiguous) == 1 and result.ambiguous[0].endswith("more); the first was used")
    where = 'on the page (the first in "Card 1" under "Frontend Developer 1", the second in "Card 2" under "Frontend Developer 2", the third in "Card 3"'
    assert where in result.ambiguous[0]  # each with its own card's name and heading (#376)


@pytest.mark.anyio
async def test_a_scope_the_page_does_not_have_fails_the_step_and_says_the_scope_is_missing(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, [{"action": "click", "target": button("Mark applied", "Card 9")}], status("Card 1", "Not applied"))
    assert not result.passed and result.blocked
    assert 'no article "Card 9" on the page to look in' in (result.failed_step or "")
    assert result.missing_target == 'article "Card 9"'
    assert result.near.startswith('no article "Card 9" on the page; closest: an article "Card 1"'), result.near


@pytest.mark.anyio
async def test_a_scope_that_names_several_elements_fails_the_step_and_says_how_many(runner: CheckRunner, app_url: str) -> None:
    twin = {"role": "button", "name": "Mark applied", "within": {"role": "region", "name": "Twin"}}
    result = await ran(runner, app_url, [{"action": "click", "target": twin}], {"kind": "count", "target": {"test_id": "badge"}, "max": 0})
    assert not result.passed and result.blocked
    assert 'region "Twin" matched 2 elements on the page' in (result.failed_step or "")
    assert result.missing_target == "" and result.near == ""  # nothing is missing: the check has to say which
    every = {"role": "button", "name": "Mark applied", "within": {"role": "article"}}
    result = await ran(runner, app_url, [{"action": "click", "target": every}], {"kind": "no_errors"})
    assert "any article matched" in (result.failed_step or "") and "elements on the page" in (result.failed_step or "")


@pytest.mark.anyio
async def test_a_scope_called_exactly_that_wins_over_one_that_only_holds_the_name(runner: CheckRunner, app_url: str) -> None:
    """ "Card 1" is whole words of "Card 1 copy": as for a step's own target (#298), the exact name is the one meant."""
    result = await ran(
        runner, app_url, [{"action": "click", "target": button("Mark applied", "Card 1")}], status("Card 1", "Applied"), status("Card 1 copy", "Not applied")
    )
    assert result.passed, result.summary()
    by_text = {"role": "button", "name": "Mark applied", "within": {"role": "article", "name": "Frontend Developer 3"}}
    result = await ran(runner, app_url, [{"action": "click", "target": by_text}], status("Card 3", "Applied"), status("Card 1", "Not applied"))
    assert result.passed, result.summary()  # a card named by what it shows, as the live draft named it


@pytest.mark.anyio
async def test_a_scope_that_is_not_there_yet_is_waited_for(app_url: str) -> None:
    runner = CheckRunner(action_timeout=10.0, replay_failed=False)  # it comes after 0.4 s, and later on a busy computer
    result = await ran(runner, app_url, [{"action": "click", "target": button("Mark applied", "Card late")}], status("Card late", "Applied"))
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_several_matches_inside_the_scope_are_said_with_the_scope(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, [{"action": "click", "target": button("Remove", "Card 5")}], status("Card 5", "Applied"))
    assert result.passed, result.summary()
    assert result.ambiguous == ['the step on button "Remove" in article "Card 5" matched 2 elements in article "Card 5"; the first was used']


@pytest.mark.anyio
async def test_a_target_missing_from_its_scope_is_compared_with_what_the_scope_has(runner: CheckRunner, app_url: str) -> None:
    result = await ran(runner, app_url, [{"action": "click", "target": button("Mark as applied", "Card 2")}], status("Card 2", "Applied"))
    assert not result.passed and result.blocked
    assert result.missing_target == 'button "Mark as applied" in article "Card 2"'
    assert result.near.startswith('no button "Mark as applied" in article "Card 2"; closest in it: a button "Mark applied"'), result.near
    assert "Remove" not in result.near  # another card's button is not what this card has


@pytest.mark.anyio
async def test_scoped_expectations_read_their_own_card(runner: CheckRunner, app_url: str) -> None:
    saved = {"label": "Saved", "within": card("Card 3")}
    result = await ran(
        runner,
        app_url,
        [{"action": "check", "target": saved}, {"action": "click", "target": button("Mark applied", "Card 3")}],
        {"kind": "checked", "target": saved},
        {"kind": "unchecked", "target": {"label": "Saved", "within": card("Card 1")}},
        badge("visible", "Card 3"),
        badge("hidden", "Card 2"),
        {"kind": "text", "target": {"role": "heading", "within": card("Card 3")}, "contains": "Developer 3"},
    )
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_scoped_expectation_fails_on_another_card_s_state(runner: CheckRunner, app_url: str) -> None:
    result = await ran(
        runner,
        app_url,
        [{"action": "click", "target": button("Mark applied", "Card 2")}],
        badge("visible", "Card 1"),
        badge("hidden", "Card 2"),
        status("Card 3", "Applied"),
    )
    assert not result.passed
    assert [(o.passed, o.actual) for o in result.outcomes] == [(False, "<no matching element>"), (False, "visible"), (False, '"Not applied"')]
    assert result.missing_target == '[data-testid="badge"] in article "Card 1"'


@pytest.mark.anyio
async def test_an_expectation_whose_scope_is_missing_or_names_several_says_so(runner: CheckRunner, app_url: str) -> None:
    result = await ran(
        runner,
        app_url,
        [],
        badge("visible", "Card 9"),
        badge("hidden", "Card 9"),
        {"kind": "visible", "target": {"role": "button", "name": "Mark applied", "within": {"role": "region", "name": "Twin"}}},
        {"kind": "hidden", "target": {"test_id": "badge", "within": {"role": "region", "name": "Twin"}}},
    )
    gone, absent, twins, hidden_in_twins = result.outcomes
    assert (gone.passed, gone.actual) == (False, '<no matching element>: no article "Card 9" on the page to look in')
    assert (absent.passed, absent.actual) == (True, 'hidden: no article "Card 9" on the page to look in')  # what is in nothing is absent
    assert not twins.passed and 'region "Twin" matched 2 elements on the page' in twins.actual
    assert not hidden_in_twins.passed and "matched 2 elements" in hidden_in_twins.actual  # which of them is not said: not proven
    assert result.missing_target == 'article "Card 9"' and result.near.startswith('no article "Card 9" on the page; closest: ')


def test_what_is_close_to_a_scoped_target_is_said_of_the_scope() -> None:
    target = Locator.model_validate(button("Archive", "Card 2"))
    assert not_found(target, []) == 'no button "Archive" in article "Card 2"; nothing in it is close'
    assert not_found(Locator(role="button", name="Archive"), []) == 'no button "Archive" on the page; nothing on the page is close'


# -- a contract file, a draft, and what reads the checks -------------------------------------------


def _file(target: dict[str, Any]) -> dict[str, Any]:
    check = {"steps": [{"action": "click", "target": target}], "expect": [{"kind": "no_errors"}]}
    return {"id": "apply", "goal": "A job can be marked applied", "criteria": [{"id": "marks", "description": "Marks it", "check": check}]}


def test_a_contract_file_with_a_scope_is_read_and_one_with_a_key_nobody_reads_is_refused_by_name(tmp_path: Path) -> None:
    folder = tmp_path / ".contexer" / "contracts"
    folder.mkdir(parents=True)
    store = ContractStore(tmp_path)
    (folder / "apply.json").write_text(json.dumps(_file(button("Mark applied", "Card 2"))), encoding="utf-8")
    [criterion] = store.load("apply").criteria
    assert criterion.check is not None and criterion.check.describe_lines()[0] == 'do:     click button "Mark applied" in article "Card 2"'

    assert unknown_keys(_file(button("Mark applied", "Card 2"))) == []
    misspelt = {"role": "button", "name": "Mark applied", "withn": card("Card 2")}
    [found] = unknown_keys(_file(misspelt))
    assert (found.key, found.part) == ("withn", "a target") and "within" in found.known
    (folder / "apply.json").write_text(json.dumps(_file(misspelt)), encoding="utf-8")
    with pytest.raises(ContractError, match='"withn" is not a key of a target \\(did you mean "within"\\?\\)'):
        store.load("apply")
    inner = {"role": "button", "name": "Mark applied", "within": {"role": "article", "nme": "Card 2"}}
    (folder / "apply.json").write_text(json.dumps(_file(inner)), encoding="utf-8")
    with pytest.raises(ContractError, match='"nme" is not a key of a target'):
        store.load("apply")


def _draft(name: str, target: dict[str, Any]) -> dict[str, Any]:
    check = {"steps": [{"action": "click", "target": target}], "expect": [status("Frontend Developer 2", "Applied")]}
    return {"id": name, "description": "Marking a job applied says so on its card", "check": check}


SEEN = '- article "Frontend Developer 1"\n  - button "Mark applied"\n- article "Frontend Developer 2"\n  - button "Mark applied"'


@pytest.mark.anyio
async def test_a_scope_the_intent_agent_drafts_is_in_the_saved_contract(tmp_path: Path) -> None:
    """The live run: the scope was in the draft and not in the contract a person approved."""
    scoped = button("Mark applied", "Frontend Developer 2")
    model = ScriptedChatModel(submit(behaviours=["A job can be marked applied"], checks=[_draft("marks-applied", scoped)]))
    result = await run_intent("A job can be marked applied", model, ui_snapshot=SEEN, run_dir=tmp_path)
    assert result.status == "ok" and result.dropped == []
    [drafted] = result.checks
    assert drafted.check.steps[0].target == Locator.model_validate(scoped)

    criteria = [AcceptanceCriterion(id=c.id, description=c.description, verification_method="interactive_test", check=c.check) for c in result.checks]
    store = ContractStore(tmp_path)
    store.save(Contract(id="apply", goal="A job can be marked applied", criteria=criteria))
    store.approve("apply", by="someone")
    [path] = (tmp_path / ".contexer" / "contracts").glob("*.json")
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["criteria"][0]["check"]["steps"][0]["target"] == scoped
    loaded = store.load("apply")
    assert loaded.status == "approved"
    assert loaded.criteria[0].check is not None
    assert loaded.criteria[0].check.describe_lines()[0] == 'do:     click button "Mark applied" in article "Frontend Developer 2"'


@pytest.mark.anyio
async def test_a_drafted_target_with_a_key_nobody_reads_goes_back_once_by_name(tmp_path: Path) -> None:
    wrong = {"role": "button", "name": "Mark applied", "inside": card("Frontend Developer 2")}
    right = button("Mark applied", "Frontend Developer 2")
    model = ScriptedChatModel(
        submit(behaviours=["A job can be marked applied"], checks=[_draft("marks-applied", wrong)]),
        submit(checks=[_draft("marks-applied", right)]),
    )
    result = await run_intent("A job can be marked applied", model, ui_snapshot=SEEN, run_dir=tmp_path)
    assert len(model.seen) == 2  # the draft, and the one round for what cannot be used
    told = str(model.seen[1][1].content)
    assert '"inside" is not a key of a target' in told and "marks-applied" in told and '"within"' in told
    assert [c.check.steps[0].target for c in result.checks] == [Locator.model_validate(right)] and result.dropped == []


@pytest.mark.anyio
async def test_a_draft_that_keeps_the_key_is_not_saved_without_it_and_the_person_is_told(tmp_path: Path) -> None:
    """A scripted model that will not let go of the key: the check is never kept with the key taken out."""
    wrong = {"role": "button", "name": "Mark applied", "inside": card("Frontend Developer 2")}
    model = ScriptedChatModel(
        submit(behaviours=["A job can be marked applied"], checks=[_draft("marks-applied", wrong)]),
        submit(checks=[_draft("marks-applied", wrong)]),
    )
    result = await run_intent("A job can be marked applied", model, ui_snapshot=SEEN, run_dir=tmp_path)
    assert len(model.seen) == 2 and result.checks == []
    [(check_id, why)] = result.dropped
    assert check_id == "marks-applied" and '"inside" is not a key of a target' in why


def test_the_drafting_model_is_told_to_press_a_repeated_control_within_its_item() -> None:
    for told in (" ".join(intent_prompt().split()), " ".join(CHECK_DSL_GUIDE.split())):
        assert "repeats on every item" in told and '"within": {"role": "article", "name": "Card 2"}' in told, told[:80]


def test_what_reads_the_checks_reads_a_scope_too() -> None:
    def clicks(*inside: str) -> Check:
        steps = [{"action": "click", "target": button("Hide", name)} for name in inside]
        return Check.model_validate({"steps": steps, "expect": [badge("visible", inside[0])]})

    one = Check.model_validate({"steps": [{"action": "click", "target": button("Mark applied", "Card 2")}], "expect": [badge("visible", "Card 2")]})
    assert required_texts(one) == ["Mark applied", "Card 2", "Card 2"]  # a scope the page does not have fails the check
    contract = Contract(id="c", goal="g", criteria=[AcceptanceCriterion(id="a", description="d", verification_method="interactive_test", check=one)])
    assert Locator(role="article", name="Card 2") in named_targets(contract)

    goal = "A card can be hidden and unhidden"
    unhide = Check.model_validate(
        {"steps": [{"action": "click", "target": button("Hide", "Card A")}, {"action": "click", "target": button("Unhide", "Card A")}], "expect": [badge("hidden", "Card A")]}
    )
    seen = '- article "Card A"\n  - button "Hide"\n- article "Card B"\n  - button "Hide"'
    once = gap_flags(goal, [("hides", clicks("Card A")), ("unhides", unhide), ("hides-b", clicks("Card B"))], seen)
    assert any(NOT_TWICE in flag for flag in once), once  # each check hides one card: the same control in two scopes is two items
    twice = gap_flags(goal, [("hides", clicks("Card A", "Card B")), ("unhides", unhide)], seen)
    assert not any(NOT_TWICE in flag for flag in twice), twice


def test_the_tester_s_target_takes_a_scope_and_refuses_a_key_nobody_reads() -> None:
    from contexer.browser.tools import Target

    asked = Target.model_validate(button("Mark applied", "Card 2"))
    assert Locator.model_validate(asked.model_dump(exclude_none=True)) == Locator.model_validate(button("Mark applied", "Card 2"))
    with pytest.raises(ValidationError, match='"nth" is not a key of a target'):
        Locator.model_validate(Target.model_validate({"role": "button", "nth": 2}).model_dump(exclude_none=True))
