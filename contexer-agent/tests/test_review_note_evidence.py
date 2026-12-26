"""What stands behind a review note's test, and what happens to the files around it.

* #151: a test runner that takes no file argument runs the whole suite. Another test's failure must never
  back a note: only a project whose test script is known to run the one file it is given proves notes,
  and the failure has to be seen in that file.
* #146: when the repair does not make the test pass, the coding agent's own file at the test's path stays
  in the change (it is part of the attempt the checks proved). The note says so, and never that the test
  was dropped while a file is there that a reader can take for it.
* #147: a test kept after the repair is added after the project's lint and typecheck ran. They are run
  again with it in place: one that fails drops it, with a note; one that cannot say is named in the note.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from contexer.crew import proofs
from contexer.crew import reviewer as reviewer_module
from contexer.crew.proofs import Proof
from contexer.crew.reviewer import (
    CommandRun,
    ProjectCommand,
    ReviewNote,
    blocking_notes,
    check_kept_tests,
    settle_proofs,
)
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract
from tests.test_review_proofs import (
    FIXED_JS,
    REAL_NO_TEST_RUNNER,
    TEST,
    AppRunner,
    Runner,
    _graph,
    _note,
    _opinion,
    _project,
    _review,
    _script,
)

pytestmark = pytest.mark.anyio

FILE = "src/total.proof.test.js"


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> Runner:
    fake = Runner()
    monkeypatch.setattr("contexer.crew.reviewer.run_test_file", fake)
    monkeypatch.setattr("contexer.crew.reviewer.no_test_runner", lambda _project: "")
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", lambda *_a, **_k: [])
    return fake


def _with_script(folder: Path, script: str) -> Path:
    project = _project(folder)
    (project / "package.json").write_text(json.dumps({"name": "x", "private": True, "scripts": {"test": script}}), encoding="utf-8")
    return project


# -- #151: a runner that runs the whole suite ----------------------------------------------------------


@pytest.mark.parametrize(
    "script",
    [
        "karma start --single-run",  # runs what its config says, whatever it is given
        "ng test",
        "vitest run && eslint .",  # the file goes to eslint, and vitest runs everything
        "jest || true",
        "node scripts/run-tests.js",
        "playwright test; vitest run",
    ],
)
def test_a_test_script_not_known_to_run_one_file_proves_no_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str
) -> None:
    monkeypatch.setattr("contexer.crew.reviewer.shutil.which", lambda _name: "npm")
    why = REAL_NO_TEST_RUNNER(_with_script(tmp_path, script))

    assert why, script
    assert "only the file" in why and "another test" in why


@pytest.mark.parametrize(
    "script",
    [
        "vitest",
        "vitest run",
        "jest --coverage",
        "mocha",
        "node --test",
        "node --experimental-vm-modules --test",
        "cross-env NODE_ENV=test jest",
        "npx vitest run",
        "react-scripts test",
        "tsc --noEmit && vitest run",  # the file is given to the last command, the runner
    ],
)
def test_a_runner_known_to_run_the_file_it_is_given_may_prove_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str
) -> None:
    monkeypatch.setattr("contexer.crew.reviewer.shutil.which", lambda _name: "npm")
    assert REAL_NO_TEST_RUNNER(_with_script(tmp_path, script)) == ""


@pytest.mark.parametrize(
    "output",
    [
        # vitest: another file failed; the one written is listed as passing.
        "✓ src/total.proof.test.js (1 test) 2ms\n FAIL  src/cart.test.js > adds\nAssertionError: expected 1 to be 2\n",
        # jest, the same.
        "PASS src/total.proof.test.js\nFAIL src/cart.test.js\n  ● adds\n    expect(received).toBe(expected)\n",
        # node --test with the whole suite: the stack is another file's.
        "✖ adds (1ms)\n  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal\n"
        "      at TestContext.<anonymous> (file:///C:/p/test/cart.test.js:4:31)\n",
        # a file whose name only ends like the one written.
        "FAIL src/subtotal.proof.test.js > sums\nAssertionError: expected 1 to be 3\n",
    ],
)
def test_a_failure_that_is_not_in_the_file_written_backs_nothing(output: str) -> None:
    status, why = proofs.verdict("failed", output, FILE)

    assert status == "broken"
    assert FILE in why and "another test" in why


@pytest.mark.parametrize(
    "output",
    [
        " FAIL  src/total.proof.test.js > sums\nAssertionError: expected 1 to be 3\n",  # vitest
        "FAIL src/total.proof.test.js\n  ● sums\n    expect(received).toBe(expected)\n",  # jest
        "✖ sums (1ms)\n  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal\n"
        "      at TestContext.<anonymous> (file:///C:/p/src/total.proof.test.js:4:31)\n",  # node --test
        "✖ failing tests:\n\ntest at src\\total.proof.test.js:4:1\n✖ sums\n  AssertionError [ERR_ASSERTION]: 1 !== 3\n",
        "  1) sums:\n     AssertionError: expected 1 to equal 3\n      at Context.<anonymous> (src/total.proof.test.js:3:20)\n",  # mocha
    ],
)
def test_a_failure_in_the_file_written_backs_the_note(output: str) -> None:
    assert proofs.verdict("failed", output, FILE) == ("failed", "")


async def test_a_note_is_not_backed_by_another_tests_failure(tmp_path: Path, runner: Runner) -> None:
    runner.output = "✓ src/total.proof.test.js (1 test)\n FAIL  src/cart.test.js > adds\nAssertionError: expected 1 to be 2\n"
    [note] = await _review(_project(tmp_path), _note())

    assert not note.backed and note.proof is not None and note.proof.status == "broken"
    assert "another test" in note.proof.said


def test_after_the_repair_another_tests_failure_is_not_said_to_be_the_test_still_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    fake = Runner(output="✓ src/total.proof.test.js (1 test)\n FAIL  src/cart.test.js > adds\nAssertionError: expected 1 to be 2\n")
    monkeypatch.setattr("contexer.crew.reviewer.run_test_file", fake)
    note = ReviewNote(
        file="src/total.js", severity="medium", category="logic", explanation="total returns the first line.",
        source="reviewer", backed=True, proof=Proof(file=FILE, code=TEST, quote="q", status="failed"),
    )  # fmt: skip

    [said], kept = settle_proofs([note], project)

    assert kept == []
    assert said.backed and said.proof is not None and said.proof.status == "still_fails"  # the note stays open
    assert "still fails" not in said.explanation
    assert "another test" in said.explanation  # what is not known is said, not dropped
    assert "still fails" not in reviewer_module.found_by(said)


# -- #146: the coding agent's own file at the test's path ------------------------------------------------


def _proven() -> ReviewNote:
    return ReviewNote(
        file="src/total.js", severity="medium", category="logic", explanation="total returns the first line.",
        source="reviewer", backed=True, proof=Proof(file=FILE, code=TEST, quote="q", status="failed"),
    )  # fmt: skip


def test_a_note_whose_test_still_fails_says_the_coding_agents_own_file_is_at_that_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    (project / FILE).write_text("test('ok', () => {});\n", encoding="utf-8")  # what the repair turn wrote there
    fake = Runner()
    monkeypatch.setattr("contexer.crew.reviewer.run_test_file", fake)

    [said], kept = settle_proofs([_proven()], project)

    assert kept == [] and fake.ran == [(FILE, TEST)]  # the text Contexer wrote is what ran, not the agent's
    assert said.backed and said.proof is not None and said.proof.status == "still_fails"
    assert "still fails" in said.explanation
    assert "dropped" not in said.explanation  # a file is there: a reader would take it for the proof
    assert "coding agent" in said.explanation and f"`{FILE}`" in said.explanation
    assert "not the test" in said.explanation


def test_the_same_text_written_by_the_coding_agent_is_said_to_stay_in_the_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    (project / FILE).write_text(TEST, encoding="utf-8")
    monkeypatch.setattr("contexer.crew.reviewer.run_test_file", Runner())

    [said], _kept = settle_proofs([_proven()], project)

    assert "dropped" not in said.explanation
    assert "coding agent" in said.explanation and "stays in the change" in said.explanation


def test_with_no_file_of_the_coding_agents_the_test_is_said_to_be_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.crew.reviewer.run_test_file", Runner())

    [said], _kept = settle_proofs([_proven()], _project(tmp_path))

    assert "the test was dropped" in said.explanation and "coding agent" not in said.explanation


# -- #147: a kept test and the project's lint and typecheck ----------------------------------------------

LINT_FAILS = f"{FILE}\n  1:1  error  'test' is not defined  no-undef\n\n1 problem (1 error)\n"


def _ran(name: str, status: str, output: str = "") -> CommandRun:
    return CommandRun(name=name, command=f"npm run {name}", status=status, output_tail=output, seconds=1.0)  # type: ignore[arg-type]


class Commands:
    """Stands in for the project's lint and typecheck: says what was run, and whether the kept test was there."""

    def __init__(self, project: Path, **ends: str) -> None:
        self.project, self.ends = project, ends
        self.ran: list[tuple[str, bool]] = []

    def __call__(self, project_dir: Path, commands: Sequence[ProjectCommand], timeout: float = 0, on_command: Any = None) -> list[CommandRun]:
        runs = []
        for command in commands:
            self.ran.append((command.name, (Path(project_dir) / FILE).exists()))
            status = self.ends.get(command.name, "passed")
            runs.append(_ran(command.name, status, LINT_FAILS if status == "failed" else ""))
        return runs


def _kept(project: Path) -> ReviewNote:
    """What settle_proofs hands back for a test that passes after the repair, with the test written."""
    proof = Proof(file=FILE, code=TEST, quote="q", status="kept")
    proofs.write(project, proof)
    return ReviewNote(
        file=FILE, severity="low", category="tests", explanation="A model wrote this test. It was kept.",
        source="reviewer", backed=True, proof=proof,
    )  # fmt: skip


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch) -> None:
    lint = ProjectCommand(name="lint", argv=["npm", "run", "lint"])
    typecheck = ProjectCommand(name="typecheck", argv=["npm", "run", "typecheck"])
    test = ProjectCommand(name="test", argv=["npm", "run", "test"])
    monkeypatch.setattr("contexer.crew.reviewer.project_commands", lambda _project: [test, lint, typecheck])


BEFORE = [_ran("test", "passed"), _ran("lint", "passed"), _ran("typecheck", "passed")]


def test_a_kept_test_that_breaks_the_projects_lint_is_dropped_with_a_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commands: None
) -> None:
    project = _project(tmp_path)
    fake = Commands(project, lint="failed")
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", fake)

    [note], runs = check_kept_tests([_kept(project)], project, BEFORE, 60.0)

    assert fake.ran == [("lint", True), ("typecheck", True)]  # with the test in place; the test script is not run again
    assert note.proof is not None and note.proof.status == "dropped"
    assert "npm run lint" in note.explanation and "not kept" in note.explanation
    assert "no-undef" in note.evidence
    assert note.severity == "low" and not blocking_notes([note])  # the repair worked: nothing to fix
    assert [r.name for r in runs] == ["lint", "typecheck"]
    assert "lint" in reviewer_module.found_by(note)


def test_a_kept_test_the_projects_lint_and_typecheck_pass_with_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commands: None
) -> None:
    project = _project(tmp_path)
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", Commands(project))

    [note], _runs = check_kept_tests([_kept(project)], project, BEFORE, 60.0)

    assert note.proof is not None and note.proof.status == "kept"
    assert "npm run lint" in note.explanation and "npm run typecheck" in note.explanation and "passed" in note.explanation


def test_a_command_that_did_not_pass_without_the_test_is_not_run_and_the_note_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commands: None
) -> None:
    project = _project(tmp_path)
    fake = Commands(project)
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", fake)
    before = [_ran("test", "passed"), _ran("lint", "failed", "3 problems"), _ran("typecheck", "not_run", "npm is not installed")]

    [note], _runs = check_kept_tests([_kept(project)], project, before, 60.0)

    assert fake.ran == []  # a failure with the test in place would say nothing about the test
    assert note.proof is not None and note.proof.status == "kept"
    assert "npm run lint" in note.explanation and "npm run typecheck" in note.explanation
    assert "not run on it" in note.explanation


def test_a_command_that_does_not_finish_with_the_test_in_place_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commands: None
) -> None:
    project = _project(tmp_path)
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", Commands(project, typecheck="timed_out"))

    [note], _runs = check_kept_tests([_kept(project)], project, BEFORE, 60.0)

    assert note.proof is not None and note.proof.status == "kept"
    assert "npm run typecheck" in note.explanation and "not known" in note.explanation


def test_nothing_is_run_when_no_test_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commands: None) -> None:
    project = _project(tmp_path)
    fake = Commands(project)
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", fake)
    still = _proven().model_copy(update={"proof": Proof(file=FILE, code=TEST, quote="q", status="still_fails")})

    notes, runs = check_kept_tests([still], project, BEFORE, 60.0)

    assert fake.ran == [] and runs == [] and notes == [still]


async def test_in_a_run_a_kept_test_that_breaks_the_lint_is_not_handed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.loop_helpers import copy_todo

    project = copy_todo(tmp_path)
    monkeypatch.setattr("contexer.crew.reviewer.run_test_file", AppRunner())
    monkeypatch.setattr("contexer.crew.reviewer.no_test_runner", lambda _project: "")
    lint = ProjectCommand(name="lint", argv=["npm", "run", "lint"])
    monkeypatch.setattr("contexer.crew.reviewer.project_commands", lambda _project: [lint])
    proof_at = project / "tests" / "count.proof.test.js"

    def run_commands(project_dir: Path, commands: Sequence[ProjectCommand], timeout: float = 0, on_command: Any = None) -> list[CommandRun]:
        # The lint passes on the app, and fails on the test a model wrote.
        return [_ran(c.name, "failed" if proof_at.exists() else "passed", LINT_FAILS) for c in commands]

    monkeypatch.setattr("contexer.crew.reviewer.run_commands", run_commands)
    agent = RecordingAgent([{"app.js": GOOD_JS + "// tidied\n"}, {"app.js": FIXED_JS}])
    outcome = await _graph(project, agent, _script(_opinion(project), more_reviews=1)).run(contract(project))

    assert outcome.terminal == "succeeded" and len(agent.prompts) == 2
    assert not proof_at.exists()
    assert "tests/count.proof.test.js" not in outcome.attempts[1].changed_files
    [note] = [n for n in outcome.review if n.proof is not None]
    assert note.proof is not None and note.proof.status == "dropped" and "npm run lint" in note.explanation


def test_a_dropped_test_whose_path_holds_the_coding_agents_file_says_so(tmp_path: Path) -> None:
    project = _project(tmp_path)
    dropped = _proven().model_copy(update={"proof": Proof(file=FILE, code=TEST, quote="q", status="dropped")})
    other = _proven().model_copy(update={"proof": Proof(file="src/other.proof.test.js", code=TEST, quote="q", status="dropped")})
    (project / FILE).write_text("test('ok', () => {});\n", encoding="utf-8")  # the attempt's own file, put back

    said = reviewer_module.name_agents_files([dropped, other], project)

    assert f"`{FILE}`" in said[0].explanation and "coding agent" in said[0].explanation
    assert "not the test that was run" in said[0].explanation
    assert said[1] == other  # nothing at its path: nothing to say


# -- review of the batch: what the file matching and the refusal miss ---------------------------------


def test_a_failure_in_a_file_whose_path_only_ends_like_the_one_written_backs_nothing() -> None:
    # vitest and jest match the file given as part of a path: tests/utils.test.ts also runs src/tests/utils.test.ts.
    output = (
        " FAIL  src/tests/utils.test.ts > adds\nAssertionError: expected 1 to be 2\n"
        " ❯ src/tests/utils.test.ts:5:15\n ✓ tests/utils.test.ts (1 test)\n"
    )
    status, why = proofs.verdict("failed", output, "tests/utils.test.ts")

    assert status == "broken" and "another test" in why


def test_an_absolute_path_counts_only_when_it_is_the_projects(tmp_path: Path) -> None:
    root = tmp_path.resolve().as_posix()
    mine = f"  1) sums:\n     AssertionError: expected 1 to equal 3\n      at Context.<anonymous> ({root}/tests/sum.test.js:3:20)\n"
    other = mine.replace(f"{root}/tests/", f"{root}/vendor/tests/")

    assert proofs.verdict("failed", mine, "tests/sum.test.js", root=tmp_path) == ("failed", "")
    assert proofs.verdict("failed", other, "tests/sum.test.js", root=tmp_path)[0] == "broken"


def test_a_test_path_written_with_a_leading_dot_is_matched_like_one_without() -> None:
    output = "  1) sums:\n     AssertionError: expected 1 to equal 3\n      at Context.<anonymous> (/home/u/proj/tests/sum.test.js:3:20)\n"

    assert proofs.verdict("failed", output, "./tests/sum.test.js") == ("failed", "")


@pytest.mark.parametrize(
    "script",
    [
        "pnpm vitest",
        "yarn jest",
        "npx --yes vitest run",
        "bunx vitest",
        "node --experimental-vm-modules node_modules/jest/bin/jest.js",
        "node node_modules/.bin/mocha",
    ],
)
def test_runners_started_through_a_package_manager_or_node_may_prove_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str
) -> None:
    monkeypatch.setattr("contexer.crew.reviewer.shutil.which", lambda _name: "npm")
    assert REAL_NO_TEST_RUNNER(_with_script(tmp_path, script)) == ""


@pytest.mark.parametrize("script", ["npm run test:unit", "yarn test:unit", "pnpm run test:all"])
def test_a_script_that_runs_another_script_is_not_known_to_run_one_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str
) -> None:
    monkeypatch.setattr("contexer.crew.reviewer.shutil.which", lambda _name: "npm")
    assert "only the file" in REAL_NO_TEST_RUNNER(_with_script(tmp_path, script))


async def test_the_review_says_why_no_note_was_offered_a_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.crew.reviewer import review
    from tests.test_review_proofs import DIFF, GOAL

    monkeypatch.setattr("contexer.crew.reviewer.shutil.which", lambda _name: "npm")
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", lambda *_a, **_k: [])
    project = _with_script(tmp_path, "karma start --single-run")

    found = await review(DIFF, project, _script(_note()), intent=GOAL, lookup=None)

    assert found.prover is not None
    said = found.prover.describe()
    assert "karma start --single-run" in said and "no note" in said.lower()
