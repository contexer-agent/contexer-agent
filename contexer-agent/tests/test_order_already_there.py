"""An order check passes when nothing is sorted, in a list where the items were in that order already (issue 367).

Seen live: for "pinned entries are listed before the others" the drafted check added two entries, pinned the second and
expected ascending order. The guestbook lists the newest entry first, so the order was there before the pin, and the same
app with no sorting at all was verified 6 of 6. The flag of #322 knew only a list that puts new items last.

With two items the order is always there in one of the two kinds of list. Two checks that add them in opposite ways prove
it for both: that is asked of the drafting model, and one such check alone is flagged. Code changes no check.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import run_cli
from contexer.contract import Contract, ContractStore
from contexer.contract.lint import contract_flags
from contexer.contract.owndata import ORDER_ALREADY
from contexer.contract.sendback import notes
from contexer.contract.store import AUTOMATIC_APPROVAL
from contexer.crew.intent import run_intent
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.criteria import CHECK_DSL_GUIDE
from tests.fakes import AgentScript, ScriptedChatModel, submit

GOAL = "Let me pin an entry with a 'Pin' button. Pinned entries are listed before the others."

PAGE = """<!doctype html><html><head><title>Guestbook</title><link rel="icon" href="data:,"></head><body>
<h1>Guestbook</h1><label>Name <input id="name"></label><button id="sign">Sign</button><ul id="list"></ul>
<script>
const entries = [];
const show = () => {
  const shown = NEWEST_FIRST ? [...entries].reverse() : [...entries];
  if (SORTS) shown.sort((a, b) => b.pinned - a.pinned);
  document.querySelector("#list").replaceChildren(...shown.map((entry) => {
    const item = document.createElement("li"), pin = document.createElement("button");
    item.setAttribute("aria-label", entry.name);
    pin.textContent = entry.pinned ? "Unpin" : "Pin";
    pin.onclick = () => { entry.pinned = !entry.pinned; show(); };
    item.append(entry.name + " ", pin);
    return item;
  }));
};
document.querySelector("#sign").onclick = () => {
  entries.push({ name: document.querySelector("#name").value, pinned: false });
  show();
};
</script></body></html>
"""


def _page(*, newest_first: bool, sorts: bool) -> str:
    return PAGE.replace("NEWEST_FIRST", str(newest_first).lower()).replace("SORTS", str(sorts).lower())


def _pins_alpha(*added: str, pinned: str = "q7 alpha", control: str = "Pin", direction: str = "ascending") -> Check:
    steps: list[dict[str, Any]] = []
    for name in added:
        steps += [{"action": "fill", "target": {"label": "Name"}, "value": name}, {"action": "click", "target": {"role": "button", "name": "Sign"}}]
    steps.append({"action": "click", "target": {"role": "button", "name": control, "within": {"role": "listitem", "name": pinned}}})
    order = {"kind": "order", "target": {"role": "listitem"}, "direction": direction}
    return Check.model_validate({"steps": steps, "expect": [order, {"kind": "no_errors"}]})


FIRST, LAST = _pins_alpha("q7 alpha", "q7 beta"), _pins_alpha("q7 beta", "q7 alpha")


def _draft(name: str, check: Check) -> dict[str, Any]:
    return {"id": name, "description": "Pinned entries are listed before the others", "check": check.model_dump(mode="json", exclude_none=True)}


def _contract(goal: str = GOAL, **checks: Check) -> Contract:
    criteria = [{**_draft(name, check), "verification_method": "interactive_test"} for name, check in checks.items()]
    return Contract.model_validate({"id": "guestbook", "goal": goal, "criteria": criteria})


def _flags(goal: str = GOAL, **checks: Check) -> dict[str, list[str]]:
    found = {name: [flag for flag in flags if ORDER_ALREADY in flag] for name, flags in contract_flags(_contract(goal, **checks)).items()}
    return {name: flags for name, flags in found.items() if flags}


@pytest.mark.anyio
@pytest.mark.parametrize("sorts", [True, False], ids=["pinned first", "not sorted"])
@pytest.mark.parametrize("newest_first", [True, False], ids=["the newest first", "the newest last"])
async def test_the_two_checks_tell_a_right_app_from_one_that_does_not_sort(tmp_path: Path, newest_first: bool, sorts: bool) -> None:
    (tmp_path / "index.html").write_text(_page(newest_first=newest_first, sorts=sorts), encoding="utf-8")
    with StaticAppServer(tmp_path) as server:
        results = await CheckRunner(action_timeout=1.5, expect_timeout=0.6).run(server.url, [("first", FIRST), ("last", LAST)])

    if sorts:
        assert [r.passed for r in results] == [True, True], [r.summary() for r in results]
    else:  # one of them passes with nothing sorted: which one is the flag's point
        assert [r.passed for r in results] == ([False, True] if newest_first else [True, False])


def test_one_check_alone_is_flagged_for_the_kind_of_list_it_passes_in() -> None:
    """The live one is the second: `gamma` and then `delta`, which is pinned."""
    [[last]] = _flags(only=FIRST).values()
    assert "where new items go last" in last and '"q7 alpha" is added first' in last and 'even if "pin" moves nothing' in last
    [[first]] = _flags(only=_pins_alpha("q2 gamma", "q2 delta", pinned="q2 delta")).values()
    assert "where new items go first" in first and '"q2 gamma" is added first' in first
    assert "a second check that adds them the other way round" in first


def test_two_checks_that_add_in_opposite_ways_are_not_flagged() -> None:
    assert _flags(one=FIRST, other=LAST) == {}
    assert _flags(one=FIRST, other=_pins_alpha("q8 delta", "q8 gamma", pinned="q8 gamma", direction="descending")) == {}
    against = _pins_alpha("q8 gamma", "q8 delta", pinned="q8 delta", direction="descending")  # no app passes it: it has a flag of its own
    assert _flags(one=FIRST, other=against).keys() == {"one"}


def test_two_checks_that_add_in_the_same_way_are_both_flagged() -> None:
    assert _flags(one=LAST, other=_pins_alpha("q8 beta", "q8 alpha", pinned="q8 alpha")).keys() == {"one", "other"}


def test_a_check_of_another_control_does_not_settle_it() -> None:
    goal = "Let me pin or star an entry. Pinned entries are listed first. Starred entries are listed first."
    assert _flags(goal, one=FIRST, other=_pins_alpha("q8 beta", "q8 alpha", pinned="q8 alpha", control="Star")).keys() == {"one", "other"}


def test_nothing_is_said_where_no_list_has_the_order_already_or_the_goal_names_another() -> None:
    assert _flags(only=_pins_alpha("q7 beta", "q7 alpha", "q7 beta")) == {}
    assert _flags(goal="Let me pin an entry.", only=LAST) == {}
    assert _flags(goal="Let me pin an entry. Entries are sorted by name. Pinned ones come first.", only=LAST) == {}


def test_it_does_not_go_back_and_the_model_is_told_how_to_prove_it() -> None:
    assert not [note for note in notes(GOAL, [("only", "Pinned entries come first", LAST)]) if ORDER_ALREADY in note.flag]
    told = " ".join(CHECK_DSL_GUIDE.split())
    assert "write two checks that add two items in opposite orders" in told and "acts only on the item that sorts first in the alphabet" in told


# -- it is shown, and it holds nothing up --------------------------------------------------------------------------------


def _guestbook(root: Path, *, sorts: bool) -> Path:
    project = root / "guestbook"
    project.mkdir()
    (project / "index.html").write_text(_page(newest_first=False, sorts=sorts), encoding="utf-8")
    return project


def test_a_flagged_contract_is_approved_and_proven_like_any_other(tmp_path: Path) -> None:
    project = _guestbook(tmp_path, sorts=True)
    ContractStore(project).save(_contract(only=LAST))

    approved = CliRunner().invoke(cli, ["contract", "approve", "guestbook", "--dir", str(project), "--by", "tester"])
    assert approved.exit_code == 0 and ORDER_ALREADY in " ".join(approved.output.split()), approved.output  # said before the approval
    replayed = CliRunner().invoke(cli, ["replay", "--dir", str(project), "--json"])
    assert replayed.exit_code == 0 and ORDER_ALREADY not in replayed.output, replayed.output
    [run] = (project / ".contexer" / "runs").iterdir()
    decision = json.loads((run / "result.json").read_text(encoding="utf-8"))["decision"]
    assert decision["outcome"] == "pass" and decision["reasons"] == [] and decision["caveats"] == []


def test_yes_is_not_stopped_by_it_and_the_run_keeps_the_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _guestbook(tmp_path, sorts=False)
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"index.html": _page(newest_first=False, sorts=True)}]), encoding="utf-8")
    drafted = submit(behaviours=["Pinned entries are listed before the others"], checks=[_draft("pinned-first", LAST)])
    model = AgentScript(intent=[drafted] * 3)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    ran = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "scripted", GOAL, "--model", str(turns), "--yes"])

    assert ran.exit_code == 0, ran.output
    assert ORDER_ALREADY in " ".join(ran.output.split())
    [stored] = ContractStore(project).list()
    assert stored.approval is not None and stored.approval.by == AUTOMATIC_APPROVAL
    [run] = [path for path in (project / ".contexer" / "runs").iterdir() if (path / "run.json").is_file()]
    kept = json.loads((run / "run.json").read_text(encoding="utf-8"))
    assert [flag for flag in kept["approved_flags"] if ORDER_ALREADY in flag]


@pytest.mark.anyio
async def test_a_draft_with_one_such_check_costs_no_round_for_it(tmp_path: Path) -> None:
    """At most the one round there is for what else code finds in the draft, and this flag is not in it."""
    drafted = submit(behaviours=["Pinned entries are listed before the others"], checks=[_draft("pinned-first", LAST)])
    model = ScriptedChatModel(drafted, submit(checks=[]), submit(checks=[]))
    result = await run_intent(GOAL, model, run_dir=tmp_path)

    assert result.status == "ok" and [(c.id, c.check) for c in result.checks] == [("pinned-first", LAST)]
    assert len(model.seen) <= 2
    assert not [message for asked in model.seen for message in asked if ORDER_ALREADY in str(message.content)]
