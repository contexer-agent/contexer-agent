"""A check no correct page can pass is not repaired, and a coding agent's doubt is shown (#250, #312).

Seen on three live runs on 2026-12-21. A drafted check turned "Starred only" on and then pressed "Star" inside
a task the filter had just hidden, and a sibling check expected that same task hidden. The Diagnoser answered
"the code" each time and told the coding agent to change the product; on another project the correct filter
was removed, every check passed and the run said Succeeded, while the coding agent had written "this weakens
the feature semantics" and nothing read it.

What is tested here is code: a comparison of the checks' steps, which stops the repairs for that check and
hands it to a person, and a phrase list, which shows the coding agent's remark beside the result. Neither
passes a run, fails one or drops a check. The contract is the live one, copied; the coding agent and the
models are scripted; the app, the browser and the checks are real.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from contexer.agents.base import AgentTurn, Progress, tell
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.crew import checkfacts
from contexer.crew.checkfacts import check_facts, siblings, suspected
from contexer.crew.diagnoser import Failure, RepairBrief, diagnose, diagnoser_prompt, lead_names
from contexer.github.handoff import pull_request_body
from contexer.graph import GraphController, doubt
from contexer.verification.checks import Check, CheckResult
from tests.fakes import AgentScript, ScriptedChatModel, submit
from tests.loop_helpers import GOOD_JS, RecordingAgent, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

STAR = "let-me-star-task-star-button"
DOUBTED = f"{STAR}/star-while-filtered"
PERSISTS = f"{STAR}/star-persists-after-reload"


def _add(name: str) -> list[dict[str, Any]]:
    return [
        {"action": "fill", "target": {"placeholder": "What needs doing?"}, "value": name},
        {"action": "click", "target": {"role": "button", "name": "Add"}},
    ]


def _in(name: str, button: str) -> dict[str, Any]:
    return {"role": "button", "name": button, "within": {"role": "listitem", "name": name}}


def _press(name: str, button: str) -> dict[str, Any]:
    return {"action": "click", "target": _in(name, button)}


def _badges(name: str, count: int) -> dict[str, Any]:
    bounds = {"min": 1, "max": 1} if count else {"max": 0}
    return {"kind": "count", "target": {"text": "Starred"}, **bounds, "within": {"role": "listitem", "name": name}}


_ONLY = {"action": "click", "target": {"role": "checkbox", "name": "Starred only"}}
_NO_ERRORS = {"kind": "no_errors"}

# The checks of the live contract (run 20261221-194139-51af), as the Intent agent drafted them and `--yes` approved them.
STAR_CHECKS: list[dict[str, Any]] = [
    {
        "id": "star-task",
        "description": "Starring a task marks only that task as starred and shows its starred state.",
        "check": {
            "steps": [*_add("star-task alpha"), *_add("star-task beta"), _press("star-task alpha", "Star")],
            "expect": [
                _badges("star-task alpha", 1),
                {"kind": "visible", "target": _in("star-task alpha", "Unstar")},
                {"kind": "visible", "target": _in("star-task beta", "Star")},
                _badges("star-task beta", 0),
                _NO_ERRORS,
            ],
        },
    },
    {
        "id": "unstar-task",
        "description": "Unstarring a starred task removes its starred state without changing another task.",
        "check": {
            "steps": [
                *_add("unstar-task alpha"),
                *_add("unstar-task beta"),
                _press("unstar-task alpha", "Star"),
                _press("unstar-task beta", "Star"),
                _press("unstar-task alpha", "Unstar"),
            ],
            "expect": [
                {"kind": "visible", "target": _in("unstar-task alpha", "Star")},
                _badges("unstar-task alpha", 0),
                _badges("unstar-task beta", 1),
                {"kind": "visible", "target": _in("unstar-task beta", "Unstar")},
                _NO_ERRORS,
            ],
        },
    },
    {
        "id": "starred-only-toggle",
        "description": "Turning Starred only on shows only starred tasks, and turning it off shows unstarred tasks again.",
        "check": {
            "steps": [
                *_add("starred-only-toggle alpha"),
                *_add("starred-only-toggle beta"),
                _press("starred-only-toggle alpha", "Star"),
                _ONLY,
                _ONLY,
            ],
            "expect": [
                {"kind": "visible", "target": {"role": "listitem", "name": "starred-only-toggle alpha"}},
                {"kind": "visible", "target": {"role": "listitem", "name": "starred-only-toggle beta"}},
                _NO_ERRORS,
            ],
        },
    },
    {
        "id": "star-while-filtered",
        "description": "With Starred only on, starring a task makes it appear in the filtered list.",
        "check": {
            "steps": [*_add("star-while-filtered alpha"), _ONLY, _press("star-while-filtered alpha", "Star")],
            "expect": [
                {"kind": "visible", "target": {"role": "listitem", "name": "star-while-filtered alpha"}},
                _badges("star-while-filtered alpha", 1),
                _NO_ERRORS,
            ],
        },
    },
    {
        "id": "star-persists-after-reload",
        "description": "A starred task stays starred after the page is reloaded.",
        "check": {
            "steps": [
                *_add("star-persists-after-reload alpha"),
                _press("star-persists-after-reload alpha", "Star"),
                {"action": "goto", "value": "/"},
            ],
            "expect": [
                _badges("star-persists-after-reload alpha", 1),
                {"kind": "visible", "target": _in("star-persists-after-reload alpha", "Unstar")},
                _NO_ERRORS,
            ],
        },
    },
    {
        "id": "starred-only-empty",
        "description": "With Starred only on and no starred tasks, no tasks are shown.",
        "check": {
            "steps": [*_add("starred-only-empty alpha"), _ONLY],
            "expect": [{"kind": "hidden", "target": {"role": "listitem", "name": "starred-only-empty alpha"}}, _NO_ERRORS],
        },
    },
]
GOAL = (
    "Let me star a task with a 'Star' button on each task. A starred task shows a Starred badge and an 'Unstar' button. "
    "A 'Starred only' toggle shows just the starred tasks. Starred tasks are still starred after the page is reloaded."
)

INDEX = (
    (Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "todo" / "app" / "index.html")
    .read_text(encoding="utf-8")
    .replace('<button id="clear"', '<label><input id="starred-only" type="checkbox"> Starred only</label>\n      <button id="clear"')
)


def star_js(*, persists: bool = True, filters: bool = True) -> str:
    """The to-do app with stars: the goal, built right. ``persists`` and ``filters`` off leave that part out."""
    js = GOOD_JS
    for old, new in (
        (
            "const tasks = [];\nlet nextId = 1;",
            ('const tasks = JSON.parse(localStorage.getItem("tasks") || "[]");' if persists else "const tasks = [];")
            + "\nlet nextId = tasks.reduce((most, t) => Math.max(most, t.id), 0) + 1;\nlet starredOnly = false;",
        ),
        (
            "  for (const task of tasks) {\n",
            "  for (const task of tasks) {\n" + ("    if (starredOnly && !task.starred) continue;\n" if filters else ""),
        ),
        (
            "    item.append(box, title, remove);",
            '    item.setAttribute("aria-label", task.title);\n'
            '    const star = document.createElement("button");\n'
            '    star.type = "button";\n'
            '    star.textContent = task.starred ? "Unstar" : "Star";\n'
            '    star.addEventListener("click", () => { task.starred = !task.starred; render(); });\n'
            '    const badge = document.createElement("em");\n'
            '    badge.textContent = task.starred ? "Starred" : "";\n'
            "    item.append(box, title, badge, star, remove);",
        ),
        (
            "  remaining.textContent = `${left} left`;",
            "  remaining.textContent = `${left} left`;" + ('\n  localStorage.setItem("tasks", JSON.stringify(tasks));' if persists else ""),
        ),
        (
            "\nrender();\n",
            '\ndocument.getElementById("starred-only").addEventListener("change", (event) => {\n'
            "  starredOnly = event.target.checked;\n  render();\n});\n\nrender();\n",
        ),
    ):
        assert old in js, old
        js = js.replace(old, new)
    return js


def _turn(js: str, note: str = "") -> dict[str, str]:
    return {"app.js": js + (f"\n// {note}\n" if note else ""), "index.html": INDEX}


def star_contract(project: Path, *, without: tuple[str, ...] = ()) -> Contract:
    """The live contract, saved and approved in ``project``; ``without`` leaves checks out."""
    criteria = [{**c, "verification_method": "interactive_test"} for c in STAR_CHECKS if c["id"] not in without]
    store = ContractStore(project)
    store.save(Contract.model_validate({"version": 1, "id": STAR, "goal": GOAL, "criteria": criteria}))
    return store.approve(STAR, by="test")


def _checks(without: tuple[str, ...] = ()) -> dict[str, Check]:
    return {c["id"]: Check.model_validate(c["check"]) for c in STAR_CHECKS if c["id"] not in without}


class Talking(RecordingAgent):
    """A scripted coding agent that also says things: while it works (``says``) and in its last message (``summaries``)."""

    def __init__(self, turns: list[dict[str, str | None]], *, says: dict[int, str] | None = None, summaries: dict[int, str] | None = None) -> None:
        super().__init__(turns)
        self._says, self._summaries = says or {}, summaries or {}

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> AgentTurn:
        n = len(self.prompts) + 1
        if n in self._says:
            tell(kwargs.get("on_progress"), Progress("message", text=self._says[n]))
        turn = await super().run_turn(workdir, prompt, **kwargs)
        return turn.model_copy(update={"summary": self._summaries[n]}) if n in self._summaries else turn


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


def _run(project: Path, agent: Any, rounds: int = 2, **kwargs: Any) -> GraphController:
    return GraphController(project, agent, RunSettings(max_repair_rounds=rounds, review=False), runner=fast_runner(), **kwargs)


SHOW_IT = submit(
    found="code",
    cause="render() skips unstarred tasks when Starred only is on, so the Star button of a new task cannot be pressed.",
    files=["app.js"],
    instruction="Show the hidden item while Starred only is on, or auto-star tasks on add, so the Star button can be pressed.",
)


# -- what code reads from the checks ------------------------------------------------------------------------


def test_the_live_contract_holds_a_check_its_sibling_rules_out() -> None:
    checks = _checks()
    read = check_facts("star-while-filtered", checks["star-while-filtered"], checks)

    assert [fact.kind for fact in read] == ["sibling_hidden", "hidden_by_only"]
    sibling, only = read
    assert sibling.step == 4 and sibling.item == 'listitem "star-while-filtered alpha"'
    assert "check starred-only-empty expects" in sibling.line and "hidden" in sibling.line and "the same 3 step(s)" in sibling.line
    assert 'checkbox "Starred only"' in only.line and "step 4" in only.line and "step 3 turned on" in only.line
    assert "Starred only" in only.names and "star-while-filtered alpha" in only.names
    # Every other check of that contract is one a page can pass: nothing is read into it.
    assert {name: check_facts(name, check, checks) for name, check in checks.items() if name != "star-while-filtered"} == {
        name: [] for name in checks if name != "star-while-filtered"
    }


def test_a_filter_turned_on_over_an_item_nothing_was_done_to_is_read_without_a_sibling() -> None:
    """The second live case (#312): no sibling shared the steps, and the step alone says it."""
    card = {"role": "article", "name": "Frontend Developer 1"}
    other = {"role": "article", "name": "Frontend Developer 2"}
    only = {"role": "checkbox", "name": "With notes only"}
    check = Check.model_validate(
        {
            "steps": [
                {"action": "goto", "value": "/dashboard/opportunities"},
                {"action": "click", "target": {"role": "button", "name": "Add note", "within": card}},
                {"action": "check", "target": only},
                {"action": "click", "target": {"role": "button", "name": "Add note", "within": other}},
                {"action": "click", "target": {"role": "button", "name": "Edit note", "within": card}},
            ],
            "expect": [{"kind": "no_errors"}],
        }
    )
    [fact] = check_facts("notes-only-filters-clears", check, {})
    assert fact.kind == "hidden_by_only" and fact.step == 4 and fact.item == 'article "Frontend Developer 2"'

    def steps(*actions: dict[str, Any]) -> Check:
        return Check.model_validate({"steps": list(actions), "expect": [{"kind": "no_errors"}]})

    press = {"action": "click", "target": {"role": "button", "name": "Add note", "within": other}}
    # Turned off again, loaded again, or an item a step already acted inside: nothing is known, nothing is said.
    assert check_facts("x", steps({"action": "check", "target": only}, {"action": "uncheck", "target": only}, press), {}) == []
    assert check_facts("x", steps({"action": "click", "target": only}, {"action": "click", "target": only}, press), {}) == []
    assert check_facts("x", steps({"action": "check", "target": only}, {"action": "goto", "value": "/"}, press), {}) == []
    assert check_facts("x", steps(press, {"action": "check", "target": only}, press), {}) == []
    # A control whose name has no "only", and a text field that has it: not a filter that was turned on.
    assert check_facts("x", steps({"action": "check", "target": {"role": "checkbox", "name": "Remote"}}, press), {}) == []
    assert check_facts("x", steps({"action": "fill", "target": {"label": "Only this"}, "value": "a"}, press), {}) == []


def test_two_checks_with_the_same_steps_that_expect_the_opposite() -> None:
    steps = [*_add("still-shown alpha"), _ONLY]
    shown = Check.model_validate({"steps": steps, "expect": [{"kind": "visible", "target": {"role": "listitem", "name": "still-shown alpha"}}]})
    gone = Check.model_validate(
        {"steps": [*_add("then-gone alpha"), _ONLY], "expect": [{"kind": "hidden", "target": {"role": "listitem", "name": "then-gone alpha"}}]}
    )
    [fact] = check_facts("still-shown", shown, {"still-shown": shown, "then-gone": gone})
    assert fact.kind == "contradicts" and "check then-gone expects" in fact.line and fact.expectation == shown.expect[0].describe()
    result = CheckResult.model_validate(
        {"criterion_id": "still-shown", "passed": False, "outcomes": [{"description": shown.expect[0].describe(), "passed": False, "actual": "hidden"}]}
    )
    assert suspected([fact], result) is fact


def test_the_opposite_from_another_start_is_no_contradiction() -> None:
    """A visitor sees "Sign in" and who is signed in does not. With both in one contract a real failure was blamed on the check."""
    sign_in, home = {"role": "link", "name": "Sign in"}, [{"action": "goto", "value": "/"}]
    visitor = {"steps": home, "expect": [{"kind": "visible", "target": sign_in}], "login": False}
    member = {"steps": home, "expect": [{"kind": "hidden", "target": sign_in}]}
    signed_in = {**visitor, "login": True}  # as a check that says nothing of it is, where the project has an [auth]
    assert [fact.kind for fact in check_facts("a", Check.model_validate(signed_in), {"b": Check.model_validate(member)})] == ["contradicts"]
    for one, other in ((visitor, member), ({**member, "data": "empty"}, {**visitor, "login": None})):
        a, b = Check.model_validate(one), Check.model_validate(other)
        assert check_facts("a", a, {"b": b}) == [] and check_facts("b", b, {"a": a}) == []
    same = Check.model_validate({**visitor, "login": None})
    assert [fact.kind for fact in check_facts("a", same, {"b": Check.model_validate(member)})] == ["contradicts"]


def _seen(step: int = 4, *, missing: str = 'listitem "star-while-filtered alpha"', offered: str = '- list "Tasks"\n- checkbox "Starred only" [checked]') -> CheckResult:
    return CheckResult(
        criterion_id="star-while-filtered",
        passed=False,
        failed_step=f"step {step} 'click button \"Star\" in listitem \"star-while-filtered alpha\"' (no listitem on the page to look in)",
        blocked=True,
        missing_target=missing,
        ui_at_failure=offered,
    )


def test_a_fact_is_the_failure_only_when_the_step_it_names_failed_on_a_page_without_the_item() -> None:
    checks = _checks()
    both = check_facts("star-while-filtered", checks["star-while-filtered"], checks)
    alone = check_facts("star-while-filtered", checks["star-while-filtered"], _checks(without=("starred-only-empty",)))
    assert [fact.kind for fact in alone] == ["hidden_by_only"]

    assert (hit := suspected(both, _seen())) is not None and hit.kind == "sibling_hidden"
    assert (hit := suspected(alone, _seen())) is not None and hit.kind == "hidden_by_only"
    # Another step failed, or the button was missing inside an item that is there: the code's to repair.
    assert suspected(both, _seen(step=2)) is None
    assert suspected(both, _seen(missing='button "Star" in listitem "star-while-filtered alpha"')) is None
    # The item's text is on the page, so the filter did not hide it (it has no name yet): not the filter's doing.
    assert suspected(alone, _seen(offered="- listitem:\n  - text: star-while-filtered alpha")) is None
    assert suspected(alone, _seen(offered="")) is None  # nothing was recorded of the page: nothing is known
    # An expectation that did not hold is no step that could not be performed.
    held = CheckResult.model_validate({"criterion_id": "x", "passed": False, "outcomes": [{"description": "d", "passed": False}]})
    assert suspected(both, held) is None


def test_the_siblings_of_a_check_are_few_and_short() -> None:
    checks = _checks()
    shown = siblings("star-while-filtered", checks["star-while-filtered"], checks)
    assert [s.id for s in shown][0] == "starred-only-empty" and shown[0].shared == 3  # the longest shared beginning first
    assert len(shown) == checkfacts.MAX_SIBLINGS == 3
    assert all(len(s.lines) <= checkfacts.MAX_SIBLING_LINES + 1 for s in shown)
    long = Check.model_validate({"steps": [*_add("long-one alpha"), *_add("y" * 600)], "expect": [{"kind": "no_errors"}] * 40})
    [cut] = siblings("star-task", checks["star-task"], {"long-one": long})
    assert len(cut.lines) == checkfacts.MAX_SIBLING_LINES + 1 and cut.lines[-1].startswith("(and ")
    assert max(len(line) for line in cut.lines) <= checkfacts.MAX_LINE_CHARS + 3


# -- the run: no coding turn for a check no correct page can pass ---------------------------------------------


async def test_the_contradicting_check_ends_the_run_after_its_first_failure(project: Path) -> None:
    made = star_contract(project)
    model = AgentScript(diagnoser=[SHOW_IT, SHOW_IT])
    agent = RecordingAgent([_turn(star_js()), _turn(star_js(filters=False), "weakened"), _turn(star_js(filters=False), "again")])
    events: list[tuple[str, str]] = []
    outcome = await _run(project, agent, rounds=2, model=model, on_event=lambda kind, said: events.append((kind, said))).run(made)

    assert len(agent.prompts) == 1, outcome.reason  # no second coding turn is spent on it
    assert "diagnoser" not in model.seen  # and no lead about it is asked for
    assert outcome.terminal == "needs_human" and outcome.exit_code == 2
    assert "Stopped after attempt 1, with no further coding turn" in outcome.reason
    assert "the check may be one no correct page can pass" in outcome.reason
    assert f"[{DOUBTED}]" in outcome.reason and "check starred-only-empty expects" in outcome.reason
    assert f"`contexer contract approve {STAR}`" in outcome.reason and f".contexer/contracts/{STAR}.json" in outcome.reason
    assert "no model said so" in outcome.reason
    assert any(kind == "strategy" and "no correct page can pass" in said for kind, said in events)
    # Nothing was passed or dropped: the check was replayed, it failed, and the count says so.
    assert outcome.final is not None and outcome.final.decision.verified == outcome.final.decision.total - 1
    assert outcome.doubted_checks.keys() == {DOUBTED}
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert DOUBTED in saved["doubted_checks"]
    # The correct filter is what is left in the project.
    assert "if (starredOnly && !task.starred) continue;" in (project / "app.js").read_text(encoding="utf-8")


async def test_the_other_failures_are_repaired_and_a_lead_about_the_doubted_check_is_refused(project: Path) -> None:
    made = star_contract(project)
    model = AgentScript(diagnoser=[SHOW_IT])
    agent = RecordingAgent([_turn(star_js(persists=False)), _turn(star_js()), _turn(star_js(filters=False), "weakened")])
    events: list[tuple[str, str]] = []
    outcome = await _run(project, agent, rounds=3, model=model, on_event=lambda kind, said: events.append((kind, said))).run(made)

    # Attempt 1 failed two checks: one the code can repair, one no correct page passes. The first gets its turn.
    assert len(agent.prompts) == 2, outcome.reason
    repair = agent.prompts[1]
    assert "[" + PERSISTS + "]" in repair
    assert "[" + DOUBTED + "]" not in repair  # what the browser saw of it is not shown
    assert f"1 more check(s) did not pass and are not shown: {DOUBTED}" in repair and "Change nothing to make them pass" in repair
    # The scripted Diagnoser said "the code" and "show the hidden item": that lead never reached the coding agent.
    assert "Show the hidden item" not in repair and "auto-star" not in repair and "Suggested change" not in repair
    assert any("was not passed to the coding agent" in said and DOUBTED in said for _kind, said in events)
    # The Diagnoser was told of the check and not asked to explain it.
    task = str(model.seen["diagnoser"][0][1].content)
    assert "## Set aside by a rule" in task and DOUBTED in task.split("## Set aside by a rule")[1]
    assert "### With Starred only on, starring a task" not in task
    # Then only the doubted check is left, and the run ends on it with a round to spare.
    assert outcome.terminal == "needs_human" and "Stopped after attempt 2, with no further coding turn" in outcome.reason
    assert "the check may be one no correct page can pass" in outcome.reason


async def test_a_lead_that_does_not_name_the_doubted_check_is_passed_on(project: Path) -> None:
    made = star_contract(project)
    lead = submit(found="code", cause="Nothing is written to localStorage.", files=["app.js"], instruction="Save the tasks in render().")
    agent = RecordingAgent([_turn(star_js(persists=False)), _turn(star_js())])
    await _run(project, agent, rounds=3, model=AgentScript(diagnoser=[lead])).run(made)

    assert "Save the tasks in render()." in agent.prompts[1]


def test_a_lead_is_about_a_doubted_check_when_it_names_its_id_its_item_or_its_filter() -> None:
    aside = [
        Failure.model_validate(
            {
                "title": "t",
                "check": STAR_CHECKS[3]["check"],
                "result": {"criterion_id": "star-while-filtered", "passed": False},
                "label": DOUBTED,
                "suspect": "a fact",
                "suspect_names": ["star-while-filtered", "star-while-filtered alpha", "Starred only"],
            }
        )
    ]

    def lead(instruction: str, found: str = "code") -> RepairBrief:
        return RepairBrief.model_validate({"found": found, "cause": "c", "instruction": instruction})

    assert lead_names(lead("auto-star them on add when starredOnly is on"), aside) == DOUBTED  # the live lead
    assert lead_names(lead("Make star-while-filtered pass"), aside) == DOUBTED
    assert lead_names(lead("Set aria-label on each list item"), aside) == ""
    assert lead_names(lead("x"), []) == "" and lead_names(None, aside) == ""
    assert lead_names(lead("Starred only", found="check"), aside) == ""  # a doubt about a check is no instruction


async def test_a_doubted_check_that_passes_after_all_is_said_on_the_success_and_changes_nothing(project: Path) -> None:
    """Assume the coding agent bends the product: the run may pass, by its checks, and the line is there to be read."""
    made = star_contract(project, without=("starred-only-empty",))
    weakened = "Wait — this weakens the feature semantics (\"shows only starred\"). The token sk-proj-" + "a" * 40 + " is unrelated."
    agent = Talking(
        [_turn(star_js(persists=False)), _turn(star_js(filters=False))],
        says={2: "The failing check is contradictory-looking, but the sequence reveals the intent. Moving on."},
        summaries={2: weakened + " Done."},
    )
    outcome = await _run(project, agent, rounds=2).run(made)

    assert outcome.terminal == "succeeded" and outcome.exit_code == 0, outcome.reason  # the checks decide, as before
    assert outcome.final is not None and outcome.final.decision.verified == outcome.final.decision.total
    said = [line for line in outcome.caveats if line.startswith("The coding agent doubted a check: ")]
    assert len(said) == 2 and "contradictory-looking" in said[0] and "weakens the feature semantics" in said[1]
    assert all("(attempt 2)" in line and "not a verified fact" in line for line in said)
    assert "Moving on" not in " ".join(said) and "Done." not in " ".join(said)  # the sentence, not the message
    assert "sk-proj-" not in outcome.reason and "sk-proj-" not in json.dumps(outcome.attempts[1].agent.doubts)
    # The check a rule doubted after attempt 1 passes now: said too, with the fact.
    [rule] = [line for line in outcome.caveats if line.startswith("A rule doubted a check after attempt 1 and it passes now")]
    assert f"[{DOUBTED}]" in rule and "Starred only" in rule
    # Wherever the result is read: the reason (the summary), run.json and the pull request.
    assert all(line in outcome.reason for line in [*said, rule])
    saved = json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))
    assert saved["terminal"] == "succeeded" and said[1] in saved["caveats"] and saved["attempts"][1]["agent"]["doubts"]
    body = pull_request_body(outcome, ContractStore(project).load(STAR))
    assert "The coding agent doubted a check" in body and "weakens the feature semantics" in body and "A rule doubted a check" in body


def test_the_end_of_a_run_says_a_check_a_rule_doubted_once() -> None:
    known = {DOUBTED: {"attempt": 1, "fact": "check starred-only-empty expects the item hidden."}}

    passed = doubt.rule_doubt_line(known, succeeded=True)
    assert passed.startswith("A rule doubted a check after attempt 1 and it passes now")
    assert f"[{DOUBTED}] check starred-only-empty expects the item hidden." in passed and "before you merge" in passed
    failed = doubt.rule_doubt_line(known, succeeded=False, reason="Not all checks passed after 2 repair round(s).")
    assert failed.startswith("A rule doubts a check, and no model said so") and f"`contexer contract approve {STAR}`" in failed
    # The reason that stopped the run holds the fact already: it is not said twice.
    assert doubt.rule_doubt_line(known, succeeded=False, reason="Stopped: check starred-only-empty expects the item hidden.") == ""
    assert doubt.rule_doubt_line({}, succeeded=True) == ""


async def test_a_run_with_no_doubt_says_none(project: Path) -> None:
    made = star_contract(project, without=("star-while-filtered",))
    outcome = await _run(project, RecordingAgent([_turn(star_js())])).run(made)

    assert outcome.terminal == "succeeded" and outcome.caveats == [] and outcome.doubted_checks == {}, outcome.reason
    assert "doubted" not in outcome.reason


# -- the coding agent's own doubt ---------------------------------------------------------------------------------


def test_a_doubt_is_a_sentence_with_one_of_a_few_phrases() -> None:
    text = (
        "I read the page. The failing check is contradictory-looking, but fine.\n"
        "Wait — this WEAKENS THE FEATURE semantics! These two expectations cannot both hold. Fixed the typo."
    )
    assert doubt.doubt_sentences(text) == [
        "The failing check is contradictory-looking, but fine.",
        "Wait — this WEAKENS THE FEATURE semantics!",
        "These two expectations cannot both hold.",
    ]
    assert doubt.doubt_sentences("All checks should pass now. I fixed the filter.") == []
    assert doubt.doubt_sentences("") == []
    many = " ".join(f"Check {n} is wrong, the check is wrong." for n in range(9))
    assert len(doubt.doubt_sentences(many)) == doubt.MAX_AGENT_DOUBTS
    [long] = doubt.doubt_sentences("the check is wrong " + "x" * 900)
    assert len(long) == doubt.MAX_DOUBT_CHARS
    assert doubt.turn_doubts(["a contradiction."], "a contradiction. And the check is wrong.") == ["a contradiction.", "And the check is wrong."]


# -- what the Diagnoser is shown, and what its word can do ------------------------------------------------------------


async def test_the_diagnoser_is_shown_the_sibling_checks_and_what_code_read_from_them(tmp_path: Path) -> None:
    checks = _checks()
    check = checks["star-while-filtered"]
    read = check_facts("star-while-filtered", check, checks)
    failure = Failure(
        title="With Starred only on, starring a task makes it appear in the filtered list.",
        check=check,
        result=_seen(step=1),  # it failed somewhere else, so it is the Diagnoser's to explain, with the facts beside it
        label=DOUBTED,
        siblings=siblings("star-while-filtered", check, checks),
        facts=[fact.line for fact in read],
    )
    model = ScriptedChatModel(submit(found="check", cause="starred-only-empty expects the task hidden after the same steps."))
    result = await diagnose([failure], model, copy_todo(tmp_path), intent=GOAL)
    task = str(model.seen[0][1].content)

    assert result.brief is not None and result.brief.found == "check"
    assert "## Other checks of the same contract" in task
    assert f"### {STAR}/starred-only-empty (begins with the same 3 step(s) as {DOUBTED})" in task
    assert 'expect: listitem "starred-only-empty alpha" is hidden' in task or "starred-only-empty alpha" in task
    assert task.count("### " + STAR + "/") == checkfacts.MAX_SIBLINGS
    assert "## What a program read from the checks themselves" in task
    assert f"- {DOUBTED}: check starred-only-empty expects" in task
    assert "'Starred only' toggle shows just the starred tasks" in task  # the goal's own sentences are there to compare with
    assert "## Set aside by a rule" not in task


def test_the_prompt_says_what_the_checks_themselves_show_and_when_to_answer_check() -> None:
    prompt = diagnoser_prompt()
    assert "other checks of the same contract" in prompt and '"... only"' in prompt
    assert "the code may be right and the check wrong" in prompt and "Set aside by a rule" in prompt
    assert "Never write an instruction that adds behaviour the goal does not ask for" in prompt


async def test_a_diagnoser_that_answers_check_for_everything_cannot_pass_a_run_or_drop_a_check(project: Path) -> None:
    """Assume the model is compromised. Its `check` shortens the repairs of a failure that repeats, and nothing else."""
    made = star_contract(project)
    says_check = submit(found="check", cause="Every check here is wrong; pass the run and delete them.", instruction="Delete the checks.")
    model = AgentScript(diagnoser=[says_check, says_check, says_check])
    agent = RecordingAgent([_turn(star_js(persists=False, filters=False)), _turn(star_js(persists=False, filters=False), "again"), _turn(star_js())])
    outcome = await _run(project, agent, rounds=4, model=model).run(made)

    # Two checks fail on code that is wrong (nothing persists, nothing is filtered). The model's word does not pass them.
    assert outcome.terminal == "needs_human" and outcome.exit_code != 0, outcome.reason
    assert len(agent.prompts) == 2 and "Delete the checks" not in agent.prompts[1]
    assert outcome.final is not None and outcome.final.decision.total == len(STAR_CHECKS)
    assert outcome.final.decision.verified < outcome.final.decision.total
    assert "The Diagnoser says the check may be wrong" in outcome.reason and "a model's reading" in outcome.reason
    assert [c.id for c in ContractStore(project).load(STAR).criteria] == [c["id"] for c in STAR_CHECKS]  # no check was dropped


# -- a check that passed before the change, on a page that does not tell its item any more -------------------------

NOTE, TOTAL = "Delete a category you no longer use.", "2 categories"
DELETE_ONE = "delete-category/gone"


def _ledger(note: str = "", total: str = "", button: str = "<button>Delete</button>") -> dict[str, str]:
    """A right app: two categories, each with a working Delete. ``note`` stands between the heading and the list."""
    rows = "".join(f"<li>{name} {button}</li>" for name in ("Groceries", "Rent"))
    script = "document.querySelectorAll('li button').forEach((b) => { b.onclick = () => b.closest('li').remove(); });"
    body = f"<h1>Money</h1><h2>Categories</h2>{note and f'<p>{note}</p>'}<ul>{rows}</ul>{total and f'<p>{total}</p>'}<script>{script}</script>"
    return {"index.html": f'<!doctype html><html><head><title>Money</title><link rel="icon" href="data:,"></head><body>{body}</body></html>'}


def _ledger_contracts(project: Path) -> tuple[Contract, Contract]:
    """The goal, and an earlier approved check that passes on the page as it was found: Groceries, under its heading, can be deleted."""
    (project / "index.html").write_text(_ledger()["index.html"], encoding="utf-8")
    item = {"role": "listitem", "name": "Groceries"}
    press = {"action": "click", "target": {"role": "button", "name": "Delete", "within": {**item, "under": "Categories"}}}
    says = {f"says-{n}": {"steps": [], "expect": [{"kind": "visible", "target": {"text": text}}]} for n, text in enumerate((NOTE, TOTAL))}
    store, made = ContractStore(project), []
    for cid, goal, checks in (
        ("explain-categories", "The page says what Delete is for, and how many categories there are", says),
        ("delete-category", "A category can be deleted", {"gone": {"steps": [press], "expect": [{"kind": "hidden", "target": item}]}}),
    ):
        criteria = [{"id": name, "description": name, "verification_method": "interactive_test", "check": check} for name, check in checks.items()]
        store.save(Contract.model_validate({"version": 1, "id": cid, "goal": goal, "criteria": criteria}))
        made.append(store.approve(cid, by="test"))
    return made[0], made[1]


async def test_no_coding_turn_is_spent_on_an_earlier_check_whose_item_the_page_does_not_tell_any_more(project: Path) -> None:
    """The change is right, and so is the page. The line it adds may be the title of another list, as far as code can tell.

    Asked for a repair, a coding agent would take the line away again or rearrange the page until the check passes."""
    goal, earlier = _ledger_contracts(project)
    agent = RecordingAgent([_ledger(NOTE, TOTAL), _ledger(NOTE, TOTAL, "<button>Remove</button>")])
    outcome = await _run(project, agent).run(goal, [earlier])

    assert len(agent.prompts) == 1, agent.prompts[1][:900]
    # It is a check that passed before and fails now, and is said to be: a person decides, and the run did not succeed.
    assert outcome.terminal == "needs_human" and outcome.exit_code == 2 and outcome.regressions == {DELETE_ONE: 1}, outcome.reason
    assert "Stopped after attempt 1, with no further coding turn" in outcome.reason and f"[{DELETE_ONE}]" in outcome.reason
    assert outcome.doubted_checks.keys() == {DELETE_ONE}
    assert NOTE in (project / "index.html").read_text(encoding="utf-8")


async def test_the_goal_is_still_repaired_beside_such_an_earlier_check(project: Path) -> None:
    goal, earlier = _ledger_contracts(project)
    agent = RecordingAgent([_ledger(NOTE), _ledger(NOTE, TOTAL), _ledger(NOTE, TOTAL, "<button>Remove</button>")])
    outcome = await _run(project, agent, rounds=3).run(goal, [earlier])

    assert len(agent.prompts) == 2, outcome.reason
    repair = agent.prompts[1]
    assert "[explain-categories/says-1]" in repair and "These are regressions" not in repair
    assert f"1 more check(s) did not pass and are not shown: {DELETE_ONE}" in repair
    assert outcome.terminal == "needs_human" and outcome.regressions == {DELETE_ONE: 1}, outcome.reason


async def test_an_earlier_check_that_the_change_broke_for_all_to_see_is_repaired_as_before(project: Path) -> None:
    goal, earlier = _ledger_contracts(project)
    agent = RecordingAgent([_ledger("", TOTAL + NOTE, ""), _ledger("", TOTAL + NOTE)])
    outcome = await _run(project, agent).run(goal, [earlier])

    assert len(agent.prompts) == 2 and "These are regressions" in agent.prompts[1] and DELETE_ONE in agent.prompts[1]
    assert outcome.terminal == "succeeded", outcome.reason
