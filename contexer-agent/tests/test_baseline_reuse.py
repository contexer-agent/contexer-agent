"""A second run on an unchanged commit does not replay the earlier checks that passed there (#261).

The earlier contracts are replayed on the project as it was found before the first coding turn. On a commit
whose files have not changed, with the same contracts and the same contexer.toml, the checks that passed are
taken from the run before, and the run says so. A check that did not pass then is replayed again: only a
replay may take a failure off this change's account.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from contexer.controller import RunOutcome, RunSettings
from contexer.graph import GraphController
from contexer.graph.baseline_reuse import OFF_SWITCH, baseline_key, find_reusable, keep_for_reuse
from contexer.graph.context import RunEvent
from tests.loop_helpers import COUNT_BUG_JS, RecordingAgent, copy_todo, fast_runner
from tests.test_graph_regressions import COUNT, DELETE, EARLIER, _split

REUSED = "not replayed"


def _git(project: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=tester", "-c", "user.email=tester@example.com", "-c", "commit.gpgsign=false", *args],
        cwd=project, capture_output=True, text=True, check=True,
    )  # fmt: skip
    return done.stdout.strip()


def _committed(tmp_path: Path, app_js: str | None = None) -> tuple[Path, Any, Any]:
    """The todo app as a repository whose files are its one commit, with an earlier contract and a new one."""
    project = copy_todo(tmp_path)
    new, earlier = _split(project)
    if app_js is not None:
        (project / "app.js").write_text(app_js, encoding="utf-8")
    _git(project, "init", "-q")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "the app")
    return project, new, earlier


class _Run:
    def __init__(self, project: Path) -> None:
        self.events: list[tuple[str, str]] = []
        self.details: list[RunEvent] = []
        # A turn that changes no file: the work tree is still the commit when the next run starts.
        self.controller = GraphController(
            project, RecordingAgent([{}]), RunSettings(max_repair_rounds=0), runner=fast_runner(),
            on_event=lambda kind, message: self.events.append((kind, message)), on_detail=self.details.append,
        )  # fmt: skip

    def replayed_before_the_first_turn(self) -> list[str]:
        """The earlier checks a browser ran before the coding agent's first turn."""
        ran: list[str] = []
        for event in self.details:
            if event.kind == "attempt-start":
                break
            if event.kind == "check-start" and event.data.get("contract") == EARLIER:
                ran.append(f"{EARLIER}/{event.data['id']}")
        return ran

    def said(self, words: str) -> list[str]:
        return [message for _kind, message in self.events if words in message]


def _baseline(outcome: RunOutcome) -> dict[str, Any]:
    return json.loads((Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8"))["baseline"]


# -- the key: a commit, its contracts and its contexer.toml, and only when the files are that commit -----


def test_a_project_has_a_key_only_while_its_files_are_a_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, _new, earlier = _committed(tmp_path)
    found = baseline_key(project, [earlier], None)
    assert found is not None and found[1] == _git(project, "rev-parse", "HEAD")
    assert baseline_key(project, [earlier], None) == found  # the same again
    # A contract Contexer wrote into .contexer/ since the commit does not make the files another commit's.
    (project / ".contexer" / "contracts" / "another.json").write_text("{}", encoding="utf-8")
    assert baseline_key(project, [earlier], None) == found
    # Other contracts, or another contexer.toml: another baseline.
    changed = earlier.model_copy(update={"goal": "Something else"})
    assert baseline_key(project, [changed], None) not in (None, found)
    assert baseline_key(project, [earlier], '[app]\nreset = "npm run reset"\n') not in (None, found)
    # A changed file, then an untracked one: the files are no commit's.
    (project / "app.js").write_text("// edited\n", encoding="utf-8")
    assert baseline_key(project, [earlier], None) is None
    _git(project, "checkout", "--", "app.js")
    (project / "notes.txt").write_text("new\n", encoding="utf-8")
    assert baseline_key(project, [earlier], None) is None
    # Committed: a key again, and another one.
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "notes")
    again = baseline_key(project, [earlier], None)
    assert again is not None and again != found
    monkeypatch.setenv(OFF_SWITCH, "1")
    assert baseline_key(project, [earlier], None) is None


def test_a_folder_that_is_no_repository_has_no_key(tmp_path: Path) -> None:
    project = copy_todo(tmp_path)
    _new, earlier = _split(project)
    inside = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=project, capture_output=True, text=True, check=False)
    if inside.returncode == 0:
        pytest.skip("the temporary folder is inside a git repository on this machine")
    assert baseline_key(project, [earlier], None) is None


def test_only_a_baseline_with_the_same_key_is_found_and_never_the_run_itself(tmp_path: Path) -> None:
    runs = tmp_path / ".contexer" / "runs"
    keep_for_reuse(runs / "20261211-100000-aaaa" / "baseline", "key-1", "abc", ["c/one", "c/two"])
    keep_for_reuse(runs / "20261211-110000-bbbb" / "baseline", "key-2", "def", ["c/one"])
    found = find_reusable(tmp_path, "key-1", "20261211-120000-cccc")
    assert found is not None and (found.run, found.commit, found.passed) == ("20261211-100000-aaaa", "abc", ["c/one", "c/two"])
    assert find_reusable(tmp_path, "key-3", "20261211-120000-cccc") is None
    assert find_reusable(tmp_path, "key-2", "20261211-110000-bbbb") is None
    (runs / "20261211-100000-aaaa" / "baseline" / "reuse.json").write_text("not json", encoding="utf-8")
    assert find_reusable(tmp_path, "key-1", "20261211-120000-cccc") is None  # a file that cannot be read is no baseline


# -- a run ---------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_second_run_on_an_unchanged_commit_reuses_the_baseline_and_says_so(tmp_path: Path) -> None:
    project, new, earlier = _committed(tmp_path)
    first = _Run(project)
    before = await first.controller.run(new, [earlier])
    assert sorted(first.replayed_before_the_first_turn()) == [COUNT, DELETE] and not first.said(REUSED)
    assert _baseline(before)["ran"] is True and "reused" not in _baseline(before)

    second = _Run(project)
    after = await second.controller.run(new, [earlier])
    assert second.replayed_before_the_first_turn() == []  # no browser for what passed on these files
    [said] = second.said(REUSED)
    assert "2 earlier checks" in said and before.run_id in said and _git(project, "rev-parse", "HEAD")[:8] in said
    kept = _baseline(after)
    assert kept["ran"] is True and sorted(kept["passed"]) == [COUNT, DELETE] and kept["failing"] == []
    assert kept["reused"] == 2 and kept["reused_from"] == before.run_id
    assert after.terminal == before.terminal

    # The files change: the next run replays everything again.
    (project / "style.css").write_text((project / "style.css").read_text(encoding="utf-8") + "\n/* edited */\n", encoding="utf-8")
    third = _Run(project)
    await third.controller.run(new, [earlier])
    assert sorted(third.replayed_before_the_first_turn()) == [COUNT, DELETE] and not third.said(REUSED)


@pytest.mark.anyio
async def test_a_check_that_was_failing_is_replayed_again_and_the_ones_that_passed_are_not(tmp_path: Path) -> None:
    project, new, earlier = _committed(tmp_path, COUNT_BUG_JS)  # the count is wrong on the commit itself
    first = _Run(project)
    before = await first.controller.run(new, [earlier])
    assert _baseline(before)["failing"] == [COUNT] and _baseline(before)["passed"] == [DELETE]

    second = _Run(project)
    after = await second.controller.run(new, [earlier])
    assert second.replayed_before_the_first_turn() == [COUNT]  # "already failing" is seen again, never remembered
    [said] = second.said(REUSED)
    assert "1 earlier check" in said
    kept = _baseline(after)
    assert kept["failing"] == [COUNT] and kept["passed"] == [DELETE] and kept["reused"] == 1
    assert after.stale == before.stale == [COUNT]  # and it is still told apart from what this change broke
