"""A person's untracked files and the hand-over (#305).

Seen on a real project: a page the developer had in the working folder, not yet in git, was changed by the
coding agent in 12 lines, and the hand-over pushed all 254 lines of it to a public repository. Three untracked
folders the committed code linked to were left out, so the branch was broken on a clean checkout while the
checks, replayed in the working folder, had passed.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import typer
from rich.console import Console

from contexer.contract import ContractStore
from contexer.contract.models import Contract
from contexer.controller import RunOutcome
from contexer.github.handoff import HandoffError, hand_off, make_patch, own_work, plan_handoff, pull_request_body
from contexer.github.left_behind import left_behind
from tests.test_handoff import GOOD_JS, FakeGitHub, _run, git, repo  # noqa: F401  (repo is a fixture)
from tests.test_handoff_patch import Repos, _approved, _outcome, repos  # noqa: F401  (repos is a fixture)

pytestmark = pytest.mark.anyio

MINE = "my own scratch notes\n"
EDITED = MINE + "a line the agent added\n"


def _remote_heads(root: Path) -> list[str]:
    return [line.split("refs/heads/")[1] for line in git(root, "ls-remote", "--heads", "origin").splitlines()]


# -- a file that was there, untracked, before the run ----------------------------------------------


async def test_the_plan_remembers_what_was_untracked_before_the_run(repo: Path) -> None:  # noqa: F811
    (repo / ".gitignore").write_text("build/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "--quiet", "-m", "ignore build")
    git(repo, "push", "--quiet", "origin", "main")
    (repo / "build").mkdir()
    (repo / "build" / "out.js").write_text("x\n", encoding="utf-8")
    plan = plan_handoff(repo)
    assert "notes.txt" in plan.untracked
    assert "app.js" not in plan.untracked and "build/out.js" not in plan.untracked  # in git; ignored


async def test_a_file_the_person_had_untracked_is_not_pushed_and_the_note_names_it(repo: Path) -> None:  # noqa: F811
    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS, "notes.txt": EDITED}])
    assert outcome.changed_files == ["app.js", "notes.txt"] and outcome.created_files == []
    assert own_work(plan, outcome) == ["notes.txt"]

    github = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=github.factory)

    assert handoff is not None and not handoff.pushed and not handoff.is_pull_request and handoff.url is None
    assert github.pulls == [] and _remote_heads(repo) == ["main"]  # nothing of it left this machine
    assert "Not pushed: notes.txt" in handoff.note and "before the run" in handoff.note
    assert "push the branch yourself" in handoff.note and ".gitignore" in handoff.note
    # The work is kept, on a local branch, as for any change that is not pushed.
    assert git(repo, "branch", "--show-current") == handoff.branch == "contexer/todo-basics"
    assert (repo / "notes.txt").read_text(encoding="utf-8") == EDITED


async def test_with_yes_the_command_does_not_ask_and_does_not_push(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:  # noqa: F811
    from contexer.cli import run_cli

    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS, "notes.txt": EDITED}])
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)  # even at a terminal, --yes answers nothing for the person
    monkeypatch.setattr(typer, "confirm", lambda *_a, **_k: pytest.fail("asked with --yes"))
    console = Console(width=200, force_terminal=False)
    with pytest.raises(typer.Exit):
        run_cli._finish(console, outcome, contract, plan, True, None, False, yes=True)
    assert _remote_heads(repo) == ["main"]
    shown = " ".join(capsys.readouterr().out.split())
    assert "Not pushed: notes.txt" in shown


async def test_with_no_terminal_the_command_does_not_ask_and_does_not_push(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from contexer.cli import run_cli

    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS, "notes.txt": EDITED}])
    monkeypatch.setattr(run_cli, "is_interactive", lambda: False)
    monkeypatch.setattr(typer, "confirm", lambda *_a, **_k: pytest.fail("asked with nobody there"))
    with pytest.raises(typer.Exit):
        run_cli._finish(Console(quiet=True), outcome, contract, plan, True, None, False)
    assert _remote_heads(repo) == ["main"]


@pytest.mark.parametrize("answer", [True, False])
async def test_at_a_terminal_the_person_is_asked_once(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys, answer: bool) -> None:  # noqa: F811
    from contexer.cli import run_cli

    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS, "notes.txt": EDITED}])
    asked: list[str] = []

    def confirm(text: str, default: bool = True, **_k: object) -> bool:
        asked.append(text)
        assert default is False  # Enter alone publishes nothing
        return answer

    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    monkeypatch.setattr(typer, "confirm", confirm)
    monkeypatch.setattr("contexer.github.handoff.github_token", lambda: None)  # a link, no API call
    with pytest.raises(typer.Exit):
        run_cli._finish(Console(width=200, force_terminal=False), outcome, contract, plan, True, None, False)
    assert len(asked) == 1
    assert "notes.txt" in " ".join(capsys.readouterr().out.split())  # named before the question
    pushed = "contexer/todo-basics" in _remote_heads(repo)
    assert pushed is answer
    if answer:
        assert git(repo, "show", "origin/contexer/todo-basics:notes.txt") == EDITED.strip()


async def test_a_file_the_agent_created_is_still_committed_and_pushed(repo: Path) -> None:  # noqa: F811
    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS, "helper.js": "export const one = 1;\n"}])
    assert own_work(plan, outcome) == []
    github = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=github.factory)
    assert handoff is not None and handoff.pushed and handoff.is_pull_request
    files = git(repo, "ls-tree", "-r", "--name-only", "origin/contexer/todo-basics").splitlines()
    assert "helper.js" in files and "notes.txt" not in files
    assert "untracked" not in handoff.note and "working folder" not in github.pulls[0]["body"]


async def test_a_file_an_earlier_turn_of_a_resumed_run_made_is_the_runs_own(repo: Path) -> None:  # noqa: F811
    before = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"helper.js": "export const one = 1;\n"}])
    assert outcome.changed_files == ["helper.js"] and outcome.created_files == ["helper.js"]
    # As a resume plans it: the file is there, untracked, and the run's first snapshot did not hold it.
    plan = replace(before, untracked=before.untracked | {"helper.js"})
    assert own_work(plan, outcome) == []
    handoff = hand_off(plan, outcome, contract, client_factory=FakeGitHub().factory)
    assert handoff is not None and handoff.pushed


async def test_allowed_by_the_person_the_file_is_pushed_and_the_note_says_so(repo: Path) -> None:  # noqa: F811
    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS, "notes.txt": EDITED}])
    github = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=github.factory, own_work_allowed=True)
    assert handoff is not None and handoff.pushed and handoff.is_pull_request
    assert "notes.txt" in handoff.note and "as you answered" in handoff.note


async def test_a_file_the_run_did_not_change_is_nobodys_question(repo: Path) -> None:  # noqa: F811
    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS}])
    assert own_work(plan, outcome) == []
    handoff = hand_off(plan, outcome, contract, client_factory=FakeGitHub().factory)
    assert handoff is not None and handoff.pushed


def test_a_patch_is_not_made_of_a_file_the_checkout_had_untracked(repos: Repos) -> None:  # noqa: F811
    built = repos.clone("built")
    (built / "draft.txt").write_text("what a build step or a person left here\n", encoding="utf-8")
    plan = plan_handoff(built)
    (built / "app.js").write_text("count = open only\n", encoding="utf-8")
    (built / "draft.txt").write_text("what a build step or a person left here\nand the agent's line\n", encoding="utf-8")
    ContractStore(built).save(_approved())
    with pytest.raises(HandoffError, match=r"draft\.txt.*before the run"):
        make_patch(plan, _outcome("app.js", "draft.txt"), _approved())
    assert make_patch(plan, _outcome("app.js"), _approved())  # without it, as before


# -- untracked files the commit leaves behind ------------------------------------------------------


async def test_a_committed_file_that_imports_an_untracked_one_is_said_in_the_note_and_the_pull_request(repo: Path) -> None:  # noqa: F811
    (repo / "lib").mkdir()
    (repo / "lib" / "helper.js").write_text("export const one = 1;\n", encoding="utf-8")  # the person's, never committed
    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS + '\nconst helperModule = "./lib/helper.js";\n'}])
    assert outcome.changed_files == ["app.js"]
    github = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=github.factory)
    assert handoff is not None and handoff.pushed and handoff.is_pull_request
    assert "replayed in the working folder, which has 1 untracked file this branch does not have: lib/helper.js" in handoff.note
    assert "notes.txt" not in handoff.note  # beside nothing the change holds, and named by none of it
    body = github.pulls[0]["body"]
    assert "The checks ran in the working folder, not on a checkout of this commit" in body
    assert "`lib/helper.js`" in body and "notes.txt" not in body
    assert "lib/helper.js" not in git(repo, "ls-tree", "-r", "--name-only", "origin/contexer/todo-basics")  # said, not taken


def test_the_body_says_nothing_of_the_working_folder_when_nothing_was_left_behind() -> None:
    contract = Contract(id="c", goal="g")
    outcome = RunOutcome(run_id="r", contract_id="c", agent="scripted", terminal="failed_checks", reason="x")
    assert "working folder" not in pull_request_body(outcome, contract)
    body = pull_request_body(outcome, contract, left_behind=["a/b.ts", "x`y @team #3.ts"])
    line = next(line for line in body.splitlines() if "working folder" in line)
    assert "2 untracked files" in line and "`a/b.ts`" in line
    assert "`xy @team #3.ts`" in line  # in a code span, which its own backtick cannot end: nobody is mentioned


def _diff(path: str, *added: str) -> str:
    lines = "\n".join(f"+{line}" for line in added)
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,0 +1,{len(added)} @@\n{lines}\n"


def test_an_import_names_the_file_it_resolves_to() -> None:
    untracked = ["src/lib/money.ts", "src/other/money.ts", "src/lib/unused.ts", "scratch.md"]
    diff = _diff("src/pages/total.ts", 'import { sum } from "../lib/money";')
    assert left_behind(diff, ["src/pages/total.ts"], untracked) == ["src/lib/money.ts"]


def test_an_alias_a_route_and_an_index_file_are_found_by_the_end_of_the_path() -> None:
    untracked = ["components/Chart.tsx", "app/dashboard/income/page.tsx", "app/api/rates/route.ts", "lib/dates/index.ts", "lib/far.ts"]
    diff = _diff(
        "components/Nav.tsx",
        'import Chart from "@/components/Chart";',
        '<Link href="/dashboard/income">Income</Link>',
        "const rates = await fetch('/api/rates?base=usd');",
        "import { today } from `~/lib/dates`;",
    )
    found = left_behind(diff, ["nav/Nav.tsx"], untracked)
    assert found == ["app/api/rates/route.ts", "app/dashboard/income/page.tsx", "components/Chart.tsx", "lib/dates/index.ts"]


def test_a_python_import_names_its_module() -> None:
    untracked = ["shop/pricing.py", "shop/tax/__init__.py", "shop/unrelated.py"]
    diff = _diff("main.py", "from shop.pricing import total", "import shop.tax")
    assert left_behind(diff, ["main.py"], untracked) == ["shop/pricing.py", "shop/tax/__init__.py"]


def test_only_added_lines_are_read_and_a_url_names_no_file() -> None:
    diff = (
        "diff --git a/a.js b/a.js\n--- a/a.js\n+++ b/a.js\n@@ -1,2 +1,2 @@\n"
        '-import "./gone";\n import "./kept";\n+const site = "https://example.com/gone";\n'
    )
    assert left_behind(diff, ["a.js"], ["gone.js", "kept.js"]) == []


def test_a_file_beside_a_committed_one_counts_and_the_top_folder_does_not() -> None:
    untracked = ["app/dashboard/income/page.tsx", "app/dashboard/draft.tsx", "app/other/x.tsx", "notes.txt"]
    assert left_behind("", ["app/dashboard/expenses.tsx", "README.md"], untracked) == [
        "app/dashboard/draft.tsx",
        "app/dashboard/income/page.tsx",
    ]
    # In a monorepo the project's own folder is its top folder.
    assert left_behind("", ["web/package.json"], ["web/notes.txt", "web/src/a.ts"], top="web") == []
    assert left_behind("", ["web/src/b.ts"], ["web/notes.txt", "web/src/a.ts"], top="web") == ["web/src/a.ts"]


async def test_the_note_caps_the_list_and_leaves_out_what_git_ignores(repo: Path) -> None:  # noqa: F811
    (repo / ".gitignore").write_text("lib/cache/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "--quiet", "-m", "ignore the cache")
    git(repo, "push", "--quiet", "origin", "main")
    (repo / "lib" / "cache").mkdir(parents=True)
    (repo / "lib" / "cache" / "big.bin").write_text("x\n", encoding="utf-8")
    for n in range(9):
        (repo / "lib" / f"mine{n}.js").write_text("x\n", encoding="utf-8")
    plan = plan_handoff(repo)
    outcome, contract = await _run(repo, [{"app.js": GOOD_JS, "lib/new.js": "export {};\n"}])
    github = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=github.factory)
    assert handoff is not None and handoff.pushed
    assert "which has 9 untracked files this branch does not have: lib/mine0.js" in handoff.note
    assert "and 4 more" in handoff.note and "big.bin" not in handoff.note and "lib/new.js" not in handoff.note
