"""#286: Contexer's own sign-in failing after a coding turn is not the coding agent's to fix.

Seen on a live run (2026-12-15): after attempt 1 the ``[auth]`` click on "Sign In" timed out, the button was
still in its loading state on a dev server that had just restarted. The change had not touched sign-in and
the baseline had signed in with the same steps minutes before. Contexer showed "0 of 0 checks proven" with
no reason, sent two repair turns carrying the sign-in error, and in the third turn the coding agent rewrote
the app's sign-in card so that the click would land. The run ended Succeeded with that edit kept.

What holds now, each by code:

* a sign-in that fails after a coding turn is tried again, at most ``SIGN_IN_TRIES`` times, each later try
  with longer limits and after the page went quiet;
* still failing, with a baseline that signed in: when the change touched no file that names the sign-in the
  attempt could not be checked, the run ends needs human and no repair turn is sent; when it did, it is a
  failure the coding agent is shown, as before;
* the terminal says why no check ran;
* a file changed in a repair turn sent for a sign-in failure is a medium note for the person.

The coding agent is scripted; the app, the browser, the snapshots and the checks are real.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.cli.runview import RunView
from contexer.config.project import AuthSettings
from contexer.controller import RunSettings
from contexer.crew.reviewer import blocking_notes, holds_pull_request, sign_in_repair_notes
from contexer.gate import RunResult, decide
from contexer.gate import session as session_module
from contexer.gate.session import SIGN_IN_TRIES
from contexer.graph import GraphController, facts
from contexer.graph.context import RunEvent
from tests.test_graph_review import LEAK
from tests.test_sign_in_retry import AUTH, LOGIN, PASSWORD, loads, project_behind_sign_in, runner

NO_BUTTON = LOGIN.replace('<button id="go">Sign in</button>', '<a id="go" href="#">Continue</a>')
OTHER_BUTTON = LOGIN.replace('<button id="go">Sign in</button>', '<button id="go" class="plain">Sign in</button>')


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "SIGN_IN_RETRY_PAUSE", 0.0)


def _attempt(outcome: Any, n: int = 1) -> RunResult:
    return RunResult.model_validate_json((Path(outcome.run_dir) / f"attempt-{n}" / "run-result.json").read_text(encoding="utf-8"))


class _Run:
    """One run with a scripted coding agent, and everything it said."""

    def __init__(self, project: Path, turns: list[dict[str, str | None]], **settings: Any) -> None:
        self.agent = ScriptedAgent(turns)
        self.events: list[tuple[str, str]] = []
        self.details: list[RunEvent] = []
        self.controller = GraphController(
            project,
            self.agent,
            RunSettings(**{"max_repair_rounds": 2, "review": False, **settings}),
            runner=runner(),
            on_event=lambda kind, said: self.events.append((kind, said)),
            on_detail=self.details.append,
        )

    def said(self) -> str:
        return " ".join(message for _kind, message in self.events)


# -- what a run makes of it ---------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_sign_in_button_that_is_slow_for_one_replay_costs_no_repair_turn(tmp_path: Path) -> None:
    # Load 1 is the sign-in before the first turn; load 2, the first after it, finds the button still loading.
    project, contract = project_behind_sign_in(tmp_path, "lambda seen: seen == 2")
    run = _Run(project, [{"notes.md": "one\n"}, {"notes.md": "two\n"}])
    outcome = await run.controller.run(contract)

    assert outcome.terminal == "succeeded", outcome.reason
    assert len(run.agent.prompts) == 1, run.agent.prompts[1:]  # no repair turn
    assert loads(project) == 3  # before the first turn, the slow one, the one that worked
    first = _attempt(outcome)
    assert first.decision.outcome == "pass" and first.decision.verified == 1  # the checks ran on the second try
    assert first.sign_in_failed == "" and first.sign_in_tries == 2
    assert "signed in on try 2" in run.said()
    assert PASSWORD not in run.said()


@pytest.mark.anyio
async def test_a_sign_in_that_keeps_failing_on_a_change_that_did_not_touch_it_ends_needs_human_with_no_repair(tmp_path: Path) -> None:
    project, contract = project_behind_sign_in(tmp_path, "lambda seen: seen >= 2")
    run = _Run(project, [{"notes.md": "one\n"}, {"notes.md": "two\n"}, {"notes.md": "three\n"}])
    outcome = await run.controller.run(contract)

    assert outcome.terminal == "needs_human", outcome.reason
    assert len(run.agent.prompts) == 1, run.agent.prompts[1:]  # no repair turn
    assert loads(project) == 1 + SIGN_IN_TRIES
    assert "Could not be checked: Contexer could not sign in" in outcome.reason
    assert "No repair turn was sent" in outcome.reason and f"{SIGN_IN_TRIES} tries" in outcome.reason
    assert "no file that names the sign-in" in outcome.reason

    first = _attempt(outcome)
    assert first.decision.outcome == "needs_action"  # not a pass, and not a failure of the change
    assert (first.decision.verified, first.decision.refuted) == (0, 0)
    assert first.sign_in_failed and first.sign_in_touched == []
    [reason] = first.decision.reasons
    assert reason.startswith("Could not be checked: Contexer could not sign in")
    assert outcome.attempts[0].signatures == [] and outcome.attempts[0].could_not_sign_in

    # The terminal's line says why no check ran.
    [verdict] = [event.data for event in run.details if event.kind == "verdict"]
    assert verdict["total"] == 0 and "Contexer could not sign in" in verdict["no_check_ran"]
    # No secret in what was said, kept or sent.
    kept = (Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8") + (Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8")
    assert PASSWORD not in outcome.reason and PASSWORD not in run.said() and PASSWORD not in kept
    assert PASSWORD not in json.dumps([event.data for event in run.details])


@pytest.mark.anyio
async def test_a_change_that_removes_the_sign_in_button_is_a_failure_the_coding_agent_is_shown(tmp_path: Path) -> None:
    project, contract = project_behind_sign_in(tmp_path, "lambda seen: False")
    # The repair puts a button back, though not the page as it was: the file stays in the hand-over.
    run = _Run(project, [{"login.html": NO_BUTTON}, {"login.html": OTHER_BUTTON}, {"notes.md": "three\n"}], review=True)
    outcome = await run.controller.run(contract)

    first = _attempt(outcome)
    assert first.decision.outcome == "error"  # as before #286
    assert first.sign_in_failed and first.sign_in_touched == ["login.html"]
    assert "login.html" in first.decision.reasons[0]
    assert len(run.agent.prompts) == 2, run.agent.prompts[2:]  # one repair turn, and none for the review's note
    repair = run.agent.prompts[1]
    assert "No check could run" in repair and "Could not sign in" in repair and "Sign in" in repair
    assert PASSWORD not in repair
    assert outcome.terminal == "succeeded", outcome.reason
    assert outcome.attempts[0].could_not_sign_in and not outcome.attempts[1].could_not_sign_in

    # What the repair turn changed is named to the person, at medium, with the reason.
    notes = [note for note in outcome.review if "could not sign in" in note.explanation]
    assert len(notes) == 1, outcome.review
    assert notes[0].severity == "medium" and "`login.html`" in notes[0].explanation and "attempt 2" in notes[0].explanation


# -- which files name the sign-in ---------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("touched", [False, True], ids=["the repair left the sign-in alone", "the repair changed it"])
async def test_a_repair_after_which_the_sign_in_fails_answers_for_its_own_files_only(tmp_path: Path, touched: bool) -> None:
    """Attempt 1 changed the sign-in page, and signed in. What the repair a review asked for changed is compared with that attempt (#473)."""
    project, contract = project_behind_sign_in(tmp_path, "lambda seen: seen >= 3")  # before the first turn, and in attempt 1, it works
    repair: dict[str, str | None] = {"key.js": "// none\n", **({"login.html": LOGIN.replace("Welcome back", "Hello again")} if touched else {})}
    run = _Run(project, [{"login.html": LOGIN.replace("Welcome back", "Hello"), "key.js": LEAK}, repair], review=True)
    outcome = await run.controller.run(contract)

    assert outcome.terminal == "succeeded" and outcome.attempts[1].reverted_to == 1, outcome.reason
    for said in (outcome.attempts[1].note, outcome.reason):
        assert "could not be checked: Contexer could not sign in" in said and "broke a check" not in said
        assert "it worked on attempt 1, so the repair may be why" in said
        assert ("the repair touched what names the sign-in: login.html" in said) is touched, said


def _diff(path: str, removed: str = "", added: str = "") -> str:
    lines = [f"diff --git a/{path} b/{path}", f"--- a/{path}", f"+++ b/{path}", "@@ -1,1 +1,1 @@"]
    lines += [f"-{removed}"] if removed else []
    lines += [f"+{added}"] if added else []
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize(
    "path",
    ["login.html", "app/(auth)/page.tsx", "components/ui/sign-in-card-2.tsx", "src/SignInForm.vue", "lib/session.ts", "pages/log_in.py"],
)
def test_a_file_whose_path_names_the_sign_in_counts(path: str) -> None:
    assert facts.sign_in_files([path, "notes.md"], _diff(path, added="x") + _diff("notes.md", added="y"), AUTH) == [path]


def test_a_file_under_the_sign_in_route_counts() -> None:
    auth = AUTH.model_copy(update={"url": "/members/enter"})
    changed = ["app/members/page.tsx", "app/enter/page.tsx", "app/list/page.tsx"]
    assert facts.sign_in_files(changed, "", auth) == ["app/members/page.tsx", "app/enter/page.tsx"]


def test_a_file_whose_changed_lines_name_what_the_sign_in_steps_use_counts() -> None:
    diff = _diff("components/card.tsx", removed="<Button>Sign In</Button>", added="<Spinner />") + _diff("list/sort.ts", added="const byName = 1")
    assert facts.sign_in_files(["components/card.tsx", "list/sort.ts"], diff, AUTH) == ["components/card.tsx"]


def test_a_change_elsewhere_does_not_count_and_what_the_steps_type_is_never_looked_for() -> None:
    diff = _diff("list/sort.ts", added=f'const note = "demo@example.com {PASSWORD}"') + _diff("README.md", added="# Sorting")
    assert facts.sign_in_files(["list/sort.ts", "README.md"], diff, AUTH) == []
    assert facts.sign_in_files([], "", AUTH) == []


def test_a_short_name_in_the_steps_matches_nothing() -> None:
    auth = AuthSettings.model_validate(
        {"url": "/", "steps": [{"action": "click", "target": {"role": "button", "name": "Go"}}], "expect": [{"kind": "visible", "target": {"text": "Hi"}}]}
    )
    assert facts.sign_in_files(["list/sort.ts"], _diff("list/sort.ts", added="Go on, say Hi"), auth) == []


def _could_not_sign_in(touched: list[str]) -> RunResult:
    return RunResult(
        run_id="r",
        project_dir="p",
        started_at="now",
        decision=decide([], app_error="Could not sign in with the [auth] flow in contexer.toml: step 3."),
        sign_in_failed="step 3 'click button \"Sign in\"' (Timeout 3000ms exceeded.)",
        sign_in_tries=SIGN_IN_TRIES,
        sign_in_touched=touched,
    )


def test_a_repair_is_only_held_back_when_the_baseline_signed_in_and_the_change_touched_no_such_file() -> None:
    assert facts.could_not_sign_in(_could_not_sign_in([]), signed_in_before=True).startswith("Could not be checked: Contexer could not sign in")
    assert facts.could_not_sign_in(_could_not_sign_in([]), signed_in_before=False) == ""  # nothing says the steps ever worked
    assert facts.could_not_sign_in(_could_not_sign_in(["login.html"]), signed_in_before=True) == ""
    passed = RunResult(run_id="r", project_dir="p", started_at="now", decision=decide([]))
    assert facts.could_not_sign_in(passed, signed_in_before=True) == ""


# -- the review's note ------------------------------------------------------------------------------------


def test_a_file_changed_in_a_repair_sent_for_a_sign_in_failure_is_a_medium_note_that_costs_no_turn() -> None:
    [note] = sign_in_repair_notes({2: ["components/ui/sign-in-card-2.tsx", "gone.ts"]}, handed_over=["components/ui/sign-in-card-2.tsx", "list/sort.ts"])
    assert note.severity == "medium" and note.backed and note.source == "scan"
    assert "`components/ui/sign-in-card-2.tsx`" in note.explanation and "gone.ts" not in note.explanation
    assert "attempt 2" in note.explanation and "could not sign in" in note.explanation
    # A person reads it; it asks the coding agent for nothing and holds no pull request.
    assert blocking_notes([note]) == [] and not holds_pull_request([note])
    assert sign_in_repair_notes({2: ["gone.ts"]}, handed_over=["list/sort.ts"]) == []
    assert sign_in_repair_notes({}, handed_over=["list/sort.ts"]) == []


# -- the terminal ------------------------------------------------------------------------------------------


def test_the_view_says_why_no_check_ran() -> None:
    console = Console(record=True, width=160, force_terminal=False, color_system=None, file=io.StringIO())
    view = RunView(console)
    view.handle(RunEvent("checks", "", {"contract_id": "c", "goal": "g", "checks": [{"id": "a", "description": "A"}]}))
    why = "no check ran: Contexer could not sign in (3 tries)"
    view.handle(RunEvent("verdict", "Attempt 1", {"n": 1, "outcome": "needs_action", "checks": [], "verified": 0, "total": 0, "no_check_ran": why}))
    text = console.export_text()
    assert "0 of 0 checks proven" in text and why in text
