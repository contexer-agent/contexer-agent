"""What the Prover may spend, and what the run says it spent (#154).

On a real app (2026-12-03) the Prover was asked about notes on a page and a database query, which no unit
test can reach. It read files until its 8 steps ran out: 65,135 tokens, and no test. Each call carries the
whole conversation again, so the last steps cost the most.

Now notes on files code can tell are not unit-testable (pages, routes, migrations, styles) are not offered;
the prompt makes an empty answer the cheap way out; and once its calls have carried
``proofs.PROVER_HAND_IN_TOKENS`` the next call is its last, with only `submit` offered. What it spent, and
that it handed in no test, is said in the run. A test handed in at that point goes through the same program
and the same second reading as any other: a cheaper Prover never proves a note on its own word.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.controller import RunSettings
from contexer.crew import proofs
from contexer.crew.budget import Budget
from contexer.crew.reviewer import ReviewNote, prover_prompt, review
from contexer.graph import GraphController
from tests.fakes import AgentScript, calls, submit
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner
from tests.test_review_proofs import DIFF, GOAL, TEST, Runner, _note, _project

pytestmark = pytest.mark.anyio

# What one of the Prover's reads carried on the real app, near enough: 65,135 tokens over 8 calls.
_READ_TOKENS = (9_000, 100)


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> Runner:
    fake = Runner()
    monkeypatch.setattr("contexer.crew.reviewer.run_test_file", fake)
    monkeypatch.setattr("contexer.crew.reviewer.no_test_runner", lambda _project: "")
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", lambda *_a, **_k: [])
    return fake


def _reads(count: int) -> list[Any]:
    return [calls(("read_file", {"path": "src/total.js", "start": 1 + i}), tokens=_READ_TOKENS) for i in range(count)]


def _plain(note: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in note.items() if k not in ("test_file", "test_code", "goal_quote")}


def _agrees(messages: list[Any]) -> Any:
    shown = str(messages[-1].content).count("## Test ")
    return submit(verdicts=[{"test": n, "required": True, "because": "the goal says so"} for n in range(1, shown + 1)])


# -- the token mark --------------------------------------------------------------------------------


async def test_a_prover_that_reads_without_end_is_stopped_at_its_token_mark(tmp_path: Path, runner: Runner) -> None:
    model = AgentScript(reviewer=[submit(notes=[_plain(_note())])], prover=_reads(8))
    budget = Budget()
    found = await review(DIFF, _project(tmp_path), model, intent=GOAL, lookup=None, budget=budget)

    # 9,100 tokens a call: past 24,000 after three, so the fourth is its last. It was all eight.
    spent = len(model.seen["prover"])
    assert (spent - 2) * sum(_READ_TOKENS) < proofs.PROVER_HAND_IN_TOKENS <= (spent - 1) * sum(_READ_TOKENS)
    assert spent == 4
    [note] = [n for n in found.notes if n.source == "reviewer"]
    assert note.proof is None and not note.backed and runner.ran == []  # nothing handed in: nothing proven
    assert "referee" not in model.seen
    # Counted against the run's budget, and with the review it belongs to.
    assert budget.tokens >= spent * sum(_READ_TOKENS) and found.tokens_in >= spent * _READ_TOKENS[0]
    assert found.prover is not None
    assert (found.prover.asked, found.prover.steps, found.prover.tests) == (1, 4, 0)
    assert found.prover.tokens == spent * sum(_READ_TOKENS)


async def test_a_test_handed_in_at_the_token_mark_is_run_and_read_again_like_any_other(tmp_path: Path, runner: Runner) -> None:
    test = {"note": 1, "test_file": "src/total.proof.test.js", "test_code": TEST, "goal_quote": "The total is the sum of every line."}
    no = submit(verdicts=[{"test": 1, "required": False, "because": "The goal does not say so."}])
    model = AgentScript(reviewer=[submit(notes=[_plain(_note())])], prover=[*_reads(3), submit(tests=[test])], referee=[no])
    found = await review(DIFF, _project(tmp_path), model, intent=GOAL, lookup=None)

    [note] = [n for n in found.notes if n.source == "reviewer"]
    assert len(model.seen["prover"]) == 4 and runner.ran == [("src/total.proof.test.js", TEST)]
    assert "referee" in model.seen  # the program ran it, it failed, and a second reading set it aside
    assert note.proof is not None and note.proof.status == "set_aside" and not note.backed
    assert found.prover is not None and found.prover.tests == 1


# -- what is offered ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "app/patients/page.tsx",
        "src/app/dashboard/layout.tsx",
        "app/api/patients/route.ts",
        "src/pages/index.tsx",
        "src/routes/+page.svelte",
        "server/routes/users.js",
        "db/migrations/001_init.sql",
        "prisma/migrations/20261201_add/migration.sql",
        "src/queries/report.sql",
        "src/styles/main.css",
        "src/App.module.scss",
        "templates/home.html",
        "views/index.ejs",
    ],
)
def test_a_file_code_can_tell_no_unit_test_reaches_is_not_unit_testable(path: str) -> None:
    assert not proofs.unit_testable(path)


@pytest.mark.parametrize("path", ["src/total.js", "src/lib/db.ts", "src/shared/pages.ts", "lib/route_helpers.py", "src/App.vue", ""])
def test_a_file_that_may_hold_a_plain_function_is_offered(path: str) -> None:
    assert proofs.unit_testable(path)


_THREE_FILES = (
    "--- a/app/patients/page.tsx\n+++ b/app/patients/page.tsx\n@@ -1 +1,2 @@\n export default function Page() {}\n+// tidied\n"
    "--- a/db/migrations/002_add.sql\n+++ b/db/migrations/002_add.sql\n@@ -0,0 +1 @@\n+ALTER TABLE patients ADD age int;\n"
    + DIFF
)


def _three_files(folder: Path) -> Path:
    """The project with the page and the migration of ``_THREE_FILES`` in it: a note has to quote a line that is there (#248)."""
    project = _project(folder)
    (project / "app" / "patients").mkdir(parents=True)
    (project / "app" / "patients" / "page.tsx").write_text("export default function Page() {}\n// tidied\n", encoding="utf-8")
    (project / "db" / "migrations").mkdir(parents=True)
    (project / "db" / "migrations" / "002_add.sql").write_text("ALTER TABLE patients ADD age int;\n", encoding="utf-8")
    return project


async def test_notes_on_pages_and_migrations_are_not_offered_to_the_prover(tmp_path: Path, runner: Runner) -> None:
    notes = [
        _plain(_note(file="app/patients/page.tsx", quote="export default function Page() {}", explanation="The page shows the wrong total.")),
        _plain(_note(file="db/migrations/002_add.sql", quote="ALTER TABLE patients ADD age int;", explanation="The column has no default.")),
        _plain(_note()),
    ]
    model = AgentScript(reviewer=[submit(notes=notes)], prover=[submit(tests=[])])
    found = await review(_THREE_FILES, _three_files(tmp_path), model, intent=GOAL, lookup=None)

    [asked] = model.seen["prover"]
    task = str(asked[-1].content)
    assert "1. `src/total.js:1`" in task and "page.tsx" not in task and "002_add.sql" not in task
    assert found.prover is not None and (found.prover.asked, found.prover.left_out) == (1, 2)


async def test_when_no_note_can_be_unit_tested_nobody_is_asked(tmp_path: Path, runner: Runner) -> None:
    notes = [_plain(_note(file="app/patients/page.tsx", quote="export default function Page() {}", explanation="The page shows the wrong total."))]
    model = AgentScript(reviewer=[submit(notes=notes)])
    found = await review(_THREE_FILES, _three_files(tmp_path), model, intent=GOAL, lookup=None)

    assert "prover" not in model.seen and runner.ran == []
    assert found.prover is not None and (found.prover.asked, found.prover.left_out, found.prover.steps) == (0, 1, 0)
    assert "page" in found.prover.describe().lower() and "unit test" in found.prover.describe()


def test_the_prover_is_told_an_empty_answer_is_the_cheap_way_out() -> None:
    prompt = prover_prompt()
    # Said in how it works, before it is told how to write a test: the first decision, made before any reading.
    assert "hand in an empty list at once" in prompt
    assert prompt.index("## How you work") < prompt.index("hand in an empty list at once") < prompt.index("Write the test")


# -- what the run says -------------------------------------------------------------------------------


def test_the_line_says_what_was_spent_and_that_no_test_was_handed_in() -> None:
    none = proofs.ProverSpend(asked=3, steps=4, tokens=36_400, tests=0, hand_in_at=proofs.PROVER_HAND_IN_TOKENS)
    line = none.describe()
    assert "4 step(s)" in line and "36,400 tokens" in line and "no test" in line and "no note is proven" in line
    assert "24,000" in line  # it was told to hand in, and the run says so
    some = proofs.ProverSpend(asked=3, steps=2, tokens=12_000, tests=2).describe()
    assert "2 test(s)" in some and "12,000 tokens" in some and "proven" not in some.replace("not proven", "")


async def test_a_run_says_what_the_prover_spent_and_that_it_handed_in_no_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = copy_todo(tmp_path)
    monkeypatch.setattr("contexer.crew.reviewer.no_test_runner", lambda _project: "")
    monkeypatch.setattr("contexer.crew.reviewer.run_commands", lambda *_a, **_k: [])
    note = {
        "file": "app.js", "line": 3, "quote": "const tasks = [];", "severity": "medium", "category": "logic",
        "explanation": "The count leaves out the done ones.",
    }  # fmt: skip
    model = AgentScript(reviewer=[submit(notes=[note])], prover=_reads(8))
    events: list[tuple[str, str]] = []
    agent = RecordingAgent([{"app.js": GOOD_JS + "// tidied\n"}])
    graph = GraphController(
        project, agent, RunSettings(max_repair_rounds=2, repair_notes=False), runner=fast_runner(), model=model,
        on_event=lambda kind, message: events.append((kind, message)),
    )  # fmt: skip
    outcome = await graph.run(contract(project))

    assert outcome.terminal == "succeeded" and len(agent.prompts) == 1  # the Prover asks for no turn without a test
    [said] = [message for _kind, message in events if "Prover" in message]
    assert "no test" in said and "4 step(s)" in said and f"{4 * sum(_READ_TOKENS):,} tokens" in said
    [kept] = outcome.review
    assert isinstance(kept, ReviewNote) and not kept.backed and kept.proof is None
