"""What stands behind a review note's test, and what happens to the files around it.

* #151: a test runner that takes no file argument runs the whole suite. Another test's failure must never
  back a note: only a project whose test script is known to run the one file it is given proves notes,
  and the failure has to be seen in that file.
* #146: when the repair does not make the test pass, the coding agent's own file at the test's path stays
  in the change (it is part of the attempt the checks proved). The note says so, and never that the test
  was dropped while a file is there that a reader can take for it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from contexer.crew import proofs
from contexer.crew import reviewer as reviewer_module
from contexer.crew.proofs import Proof
from contexer.crew.reviewer import ReviewNote, settle_proofs
from tests.test_review_proofs import REAL_NO_TEST_RUNNER, TEST, Runner, _note, _project, _review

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
