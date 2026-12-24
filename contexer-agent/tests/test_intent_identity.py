"""Two goals that begin with the same words are two features: each has its own intent, and its own checks (#328).

The id of an intent is made from the first six words of its goal. The goal itself says whose intent it is.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from contexer.contract.store import ContractStore
from contexer.controller import RunSettings
from contexer.gate.grounding import Grounding
from contexer.graph import GraphController, nodes
from contexer.intent.store import IntentSpec, IntentStore, SavedCheck
from contexer.verification.checks import Check
from tests.fakes import AgentScript, submit

pytestmark = pytest.mark.anyio

FIRST = "Users can add, complete and delete tasks from the list"
SECOND = "Users can add, complete and delete tasks, and undo a delete"
SLUG = "users-can-add-complete-delete-tasks"


def _check(text: str) -> dict[str, Any]:
    return {"steps": [], "expect": [{"kind": "visible", "target": {"text": text}}]}


def _saved(text: str) -> SavedCheck:
    return SavedCheck(id="shows-it", description=f"The page shows {text}", check=Check.model_validate(_check(text)))


def _keep(store: IntentStore, goal: str, text: str) -> IntentSpec:
    spec = IntentSpec(id=store.id_for(goal), goal=goal, behaviours=[f"Shows {text}"])
    store.save(spec)
    store.save_checks(spec.id, [_saved(text)])
    return spec


def test_two_goals_with_the_same_first_words_get_two_intents(tmp_path: Path) -> None:
    store = IntentStore(tmp_path)
    first = _keep(store, FIRST, "Milk")

    assert store.find(SECOND) is None
    second = _keep(store, SECOND, "Undo")

    assert (first.id, second.id) == (SLUG, f"{SLUG}-2")
    assert store.find(FIRST).goal == FIRST and store.find(SECOND).goal == SECOND  # type: ignore[union-attr]
    assert store.load_checks(first.id) == [_saved("Milk")] and store.load_checks(second.id) == [_saved("Undo")]


def test_the_same_goal_finds_its_intent_again_and_keeps_its_id(tmp_path: Path) -> None:
    store = IntentStore(tmp_path)
    for goal in (FIRST, SECOND):
        _keep(store, goal, "Milk")
    # The first of the two is removed: the second is still found, though the plain id is free now.
    store.path_for(SLUG).unlink()
    store.checks_path(SLUG).unlink()
    spaced = "  " + SECOND.replace(", ", ",\n  ")
    assert store.find(spaced).id == f"{SLUG}-2"  # type: ignore[union-attr]
    assert store.id_for(spaced) == f"{SLUG}-2"


def test_checks_whose_goal_is_not_known_any_more_are_given_to_nobody(tmp_path: Path) -> None:
    store = IntentStore(tmp_path)
    _keep(store, FIRST, "Milk")
    store.path_for(SLUG).unlink()  # the checks are left without the goal they were written for

    assert store.load_checks(store.id_for(SECOND)) == []
    assert store.load_checks(SLUG) == [_saved("Milk")]  # and nothing was written over


def test_a_goal_a_person_edited_in_its_file_is_still_the_intent_of_the_goal_it_was_made_for(tmp_path: Path) -> None:
    store = IntentStore(tmp_path)
    path = store.save(IntentSpec(id=store.id_for(FIRST), goal=FIRST))
    text = path.read_text(encoding="utf-8")
    edited = f"{FIRST}, with a button for each"
    path.write_text(text.replace(f"\n{FIRST}\n", f"\n{edited}\n"), encoding="utf-8")

    found = store.find(FIRST)
    assert found is not None and found.goal == edited
    store.save(found.with_correction("Deleting asks first"))  # Contexer writes the file again
    assert store.find(FIRST).goal == edited  # type: ignore[union-attr]
    assert store.find(edited).id == found.id  # type: ignore[union-attr]
    assert store.find(SECOND) is None


def test_a_goal_with_headings_in_it_is_found_again(tmp_path: Path) -> None:
    """An issue's text: read back from the file, its goal ends at the first heading."""
    store = IntentStore(tmp_path)
    goal = "Users can add, complete and delete tasks\n\n## Problem\n\nThey cannot.\n\n## Do\n\n- Let them."
    store.save(IntentSpec(id=store.id_for(goal), goal=goal))

    assert store.find(goal) is not None
    assert store.find(goal.replace("Let them", "Let nobody")) is None


# What 0.11.0 wrote: the marker names the id and nothing says which goal it was made for.
OLD = "# {title}\n\n<!-- contexer:intent id={id} -->\n\nWhat this feature should do.\n\n## Goal\n\n{goal}\n\n## Behaviours\n\n- Shows Milk\n"


def _old_file(store: IntentStore, goal: str, title: str) -> None:
    store.root.mkdir(parents=True)
    store.path_for(SLUG).write_text(OLD.format(title=title[:80], id=SLUG, goal=goal), encoding="utf-8")
    store.save_checks(SLUG, [_saved("Milk")])


def test_an_intent_file_of_an_earlier_version_is_found_by_its_goal(tmp_path: Path) -> None:
    store = IntentStore(tmp_path)
    _old_file(store, FIRST, title=FIRST)

    assert store.find(FIRST).behaviours == ["Shows Milk"]  # type: ignore[union-attr]
    assert store.find(SECOND) is None and store.id_for(SECOND) == f"{SLUG}-2"


def test_an_edited_intent_file_of_an_earlier_version_is_found_by_its_title(tmp_path: Path) -> None:
    store = IntentStore(tmp_path)
    _old_file(store, f"{FIRST}, with a button for each", title=FIRST)

    found = store.find(FIRST)
    assert found is not None and found.id == SLUG
    store.save(found)  # the title is written from the edited goal now; the file says whose it is
    assert store.find(FIRST).id == SLUG  # type: ignore[union-attr]
    assert store.find(SECOND) is None


def test_an_intent_file_of_an_earlier_version_with_headings_in_its_goal_is_found(tmp_path: Path) -> None:
    store = IntentStore(tmp_path)
    goal = "Users can add, complete and delete tasks\n\n## Problem\n\nThey cannot."
    _old_file(store, goal, title=goal.splitlines()[0])
    assert store.find(goal) is not None


def test_an_edited_old_file_saved_through_latest_is_still_found_by_the_first_goal(tmp_path: Path) -> None:
    """`contexer test --correct` and `--again` name no goal: they save the file that was saved last."""
    store = IntentStore(tmp_path)
    edited = f"{FIRST}, with a button for each"
    _old_file(store, edited, title=FIRST)

    for _ in range(2):
        store.save(store.latest().with_correction("Deleting asks first"))  # type: ignore[union-attr]
    for goal in (edited, FIRST, edited):  # running the edited goal does not make the file forget the first
        found = store.find(goal)
        assert found is not None and found.id == SLUG
        store.save(found)
    assert store.find(SECOND) is None


def test_an_old_file_with_headings_saved_through_latest_is_still_found(tmp_path: Path) -> None:
    store = IntentStore(tmp_path)
    goal = "Users can add, complete and delete tasks\n\n## Problem\n\nThey cannot."
    _old_file(store, goal, title=goal.splitlines()[0])
    store.save(store.latest())  # type: ignore[arg-type]
    assert store.find(goal) is not None


def test_an_old_file_that_may_be_this_goals_is_named(tmp_path: Path) -> None:
    """0.11 rewrote the title of an edited file, so it looks like another goal's: a person has to say."""
    store = IntentStore(tmp_path)
    edited = f"{FIRST}, with a button for each"
    _old_file(store, edited, title=edited)

    said = store.old_file_line(FIRST)
    assert str(store.path_for(SLUG)) in said and f"{SLUG}-2" in said
    assert store.old_file_line(edited) == ""  # it is that goal's
    store.save(IntentSpec(id=store.id_for(FIRST), goal=FIRST))
    assert store.old_file_line(FIRST) == ""  # said once: the goal has its own file now


async def test_a_run_says_which_old_file_it_did_not_use(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing_read(*_a: Any, **_k: Any) -> Grounding:
        return Grounding()

    monkeypatch.setattr(nodes, "_grounding", nothing_read)
    store = IntentStore(tmp_path)
    edited = f"{FIRST}, with a button for each"
    _old_file(store, edited, title=edited)
    said: list[str] = []
    checks = [{"id": "milk", "description": "The page shows Milk", "check": _check("Milk")}]
    script = AgentScript(intent=[submit(behaviours=[], checks=checks) for _ in range(2)])
    for _ in range(2):
        controller = GraphController(tmp_path, ScriptedAgent([]), RunSettings(), model=script, on_event=lambda _k, m: said.append(m))
        await controller.run_goal(FIRST, others=[])
    assert len([m for m in said if str(store.path_for(SLUG)) in m]) == 1


def test_a_file_that_says_whose_it_is_is_not_named(tmp_path: Path) -> None:
    store = IntentStore(tmp_path)
    _keep(store, FIRST, "Milk")
    assert store.old_file_line(SECOND) == ""


async def test_drafting_a_second_goal_is_given_nothing_of_the_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reproduction of #328, through the run's own intent node. No browser: nothing is approved."""

    async def nothing_read(*_a: Any, **_k: Any) -> Grounding:
        return Grounding()

    monkeypatch.setattr(nodes, "_grounding", nothing_read)
    script = AgentScript(
        intent=[
            submit(behaviours=["Shows Milk"], checks=[{"id": "milk", "description": "The page shows Milk", "check": _check("Milk")}]),
            submit(behaviours=["Shows Undo"], checks=[{"id": "undo", "description": "The page shows Undo", "check": _check("Undo")}]),
        ]
    )
    for goal in (FIRST, SECOND):
        controller = GraphController(tmp_path, ScriptedAgent([]), RunSettings(), model=script)
        outcome = await controller.run_goal(goal, others=[])
        assert outcome.terminal == "needs_human", outcome.reason  # nobody was there to approve

    task = "\n".join(str(m.content) for m in script.seen["intent"][-1][1:])
    assert SECOND in task
    assert FIRST not in task and "Milk" not in task
    store = IntentStore(tmp_path)
    assert [c.id for c in store.load_checks(store.find(FIRST).id)] == ["milk"]  # type: ignore[union-attr]
    assert [c.id for c in store.load_checks(store.find(SECOND).id)] == ["undo"]  # type: ignore[union-attr]
    assert len(ContractStore(tmp_path).list()) == 2
