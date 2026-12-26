"""The stop hook: a coding agent may not end its turn while an approved check fails (INT-2).

A rule in a prompt is advice; a hook is code. The hook replays the approved contracts when the agent says it
is done, and hands back what failed. It gives up after a few times in a row and says so, and it never
changes what defines done.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexer.checkpoint.lock import run_lock
from contexer.cli import app
from contexer.contract import ContractStore
from contexer.integrations.stop_hook import (
    MAX_BLOCKS,
    STATE_FILE,
    answer_stop,
    claude_code_output,
    opencode_output,
    state_path,
)
from contexer.verification.runner import CheckRunner
from tests.loop_helpers import CONTRACT_ID, COUNT_BUG_JS, GOOD_JS, copy_todo, fast_runner


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


def _break(project: Path) -> None:
    (project / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8")


def _runs(project: Path) -> int:
    runs = project / ".contexer" / "runs"
    return len([p for p in runs.iterdir() if p.is_dir()]) if runs.is_dir() else 0


def _defines_done(project: Path) -> dict[str, str]:
    files = [*sorted((project / ".contexer" / "contracts").glob("*.json")), project / "contexer.toml"]
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in files if f.is_file()}


def test_a_failing_check_blocks_the_stop_and_says_what_the_browser_saw(project: Path) -> None:
    _break(project)

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert answer.block
    assert "FAIL" in answer.message and "expected" in answer.message and "actual" in answer.message
    assert "Do not edit the checks" in answer.message
    assert f"1 of {MAX_BLOCKS}" in answer.message  # the agent is told how many tries are left


def test_a_passing_project_lets_the_agent_stop_and_says_nothing(project: Path) -> None:
    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert not answer.block and answer.message == ""
    assert claude_code_output(answer) == ""


def test_a_fix_between_two_stops_is_seen(project: Path) -> None:
    _break(project)
    first = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)
    (project / "app.js").write_text(GOOD_JS, encoding="utf-8")
    second = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert first.block and not second.block


def test_a_check_that_cannot_pass_does_not_loop_for_ever(project: Path) -> None:
    _break(project)

    answers = [answer_stop(project, {"session_id": "s1"}, max_blocks=2, make_runner=fast_runner) for _ in range(3)]

    assert [a.block for a in answers] == [True, True, False]
    gave_up = answers[-1].message
    assert "not proven" in gave_up.lower() and "2" in gave_up  # it stops, and says the work is not proven
    # ... and it does not start again on the next stop while nothing has changed.
    runs = _runs(project)
    again = answer_stop(project, {"session_id": "s1"}, max_blocks=2, make_runner=fast_runner)
    assert not again.block and _runs(project) == runs


def test_a_change_after_giving_up_is_checked_again(project: Path) -> None:
    _break(project)
    for _ in range(2):
        answer_stop(project, {"session_id": "s1"}, max_blocks=1, make_runner=fast_runner)
    (project / "app.js").write_text(COUNT_BUG_JS + "\n// another try\n", encoding="utf-8")

    answer = answer_stop(project, {"session_id": "s1"}, max_blocks=1, make_runner=fast_runner)

    assert answer.block


def test_a_new_session_starts_its_own_count(project: Path) -> None:
    _break(project)
    answer_stop(project, {"session_id": "s1"}, max_blocks=2, make_runner=fast_runner)
    answer_stop(project, {"session_id": "s1"}, max_blocks=2, make_runner=fast_runner)

    other = answer_stop(project, {"session_id": "s2"}, max_blocks=2, make_runner=fast_runner)

    assert other.block and "1 of 2" in other.message


def test_nothing_is_replayed_when_nothing_changed_since_it_passed(project: Path) -> None:
    made: list[CheckRunner] = []

    def counting() -> CheckRunner:
        made.append(fast_runner())
        return made[-1]

    first = answer_stop(project, {"session_id": "s1"}, make_runner=counting)
    second = answer_stop(project, {"session_id": "s1"}, make_runner=counting)  # a turn that only answered a question

    assert not first.block and not second.block
    assert len(made) == 1 and _runs(project) == 1


def test_a_project_with_no_approved_contract_is_not_replayed_and_says_so(project: Path) -> None:
    store = ContractStore(project)
    store.save(store.load(CONTRACT_ID).model_copy(update={"status": "draft", "approval": None}))
    _break(project)

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert not answer.block and "no contract is approved" in answer.message  # issue 226: never silent
    assert _runs(project) == 0


def test_a_folder_that_is_not_a_contexer_project_is_left_alone_and_not_written_to(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")

    answer = answer_stop(tmp_path, {"session_id": "s1"}, make_runner=fast_runner)

    assert not answer.block
    assert not (tmp_path / ".contexer").exists()


def test_the_hook_stands_aside_while_a_run_works_in_the_project(project: Path) -> None:
    _break(project)

    with run_lock(project, "20261126-000000-busy"):
        answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert not answer.block  # the run has its own verdict; two replays at once would fight over the app
    assert _runs(project) == 0


def test_the_hook_never_changes_what_defines_done_or_the_code(project: Path) -> None:
    _break(project)
    before = _defines_done(project)

    for _ in range(MAX_BLOCKS + 2):
        answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert _defines_done(project) == before
    assert (project / "app.js").read_text(encoding="utf-8") == COUNT_BUG_JS
    assert not (project / STATE_FILE).exists()  # its own notes are outside the project, where the agent does not work
    assert state_path(project).is_file() and project.resolve() not in state_path(project).resolve().parents


def test_what_claude_code_is_told() -> None:
    from contexer.integrations.stop_hook import StopAnswer

    blocked = json.loads(claude_code_output(StopAnswer(block=True, message="fix [count]")))
    assert blocked == {"decision": "block", "reason": "fix [count]"}
    gave_up = json.loads(claude_code_output(StopAnswer(block=False, message="not proven")))
    assert gave_up == {"systemMessage": "not proven"}  # shown to the person; the stop goes ahead


# -- the command the hook runs -----------------------------------------------------------------------


def test_the_command_reads_the_agents_message_and_answers_in_its_format(project: Path) -> None:
    _break(project)
    payload = json.dumps({"session_id": "s1", "hook_event_name": "Stop", "cwd": str(project), "stop_hook_active": False})

    result = CliRunner().invoke(app, ["hook", "stop", "--dir", str(project)], input=payload)

    assert result.exit_code == 0, result.output  # the answer is in the JSON, not the exit code
    answer = json.loads(result.stdout)
    assert answer["decision"] == "block" and "expected" in answer["reason"]


def test_the_command_finds_the_project_from_the_agents_message(project: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    _break(project)

    result = CliRunner().invoke(app, ["hook", "stop"], input=json.dumps({"session_id": "s1", "cwd": str(project)}))

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["decision"] == "block"


def test_the_command_lets_a_stop_through_when_it_cannot_read_its_input(project: Path) -> None:
    result = CliRunner().invoke(app, ["hook", "stop", "--dir", str(project)], input="not json at all")

    # A hook that breaks must not trap the agent: it still replays, for the project it was given.
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == ""


def test_the_command_never_fails_the_agent_when_contexer_itself_breaks(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.integrations import stop_hook

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("playwright fell over")

    monkeypatch.setattr(stop_hook, "answer_stop", boom)

    result = CliRunner().invoke(app, ["hook", "stop", "--dir", str(project)], input="{}")

    assert result.exit_code == 0
    told = json.loads(result.stdout)
    assert "decision" not in told and "playwright fell over" in told["systemMessage"]


# -- contexer init --agent -----------------------------------------------------------------------------


def _stop_commands(settings: Path) -> list[str]:
    data = json.loads(settings.read_text(encoding="utf-8"))
    return [hook["command"] for group in data["hooks"]["Stop"] for hook in group["hooks"]]


def test_init_writes_the_stop_hook_for_claude_code(project: Path) -> None:
    result = CliRunner().invoke(app, ["init", "--dir", str(project), "--agent", "claude-code"])

    assert result.exit_code == 0, result.output
    settings = project / ".claude" / "settings.json"
    assert _stop_commands(settings) == ["contexer hook stop"]
    hook = json.loads(settings.read_text(encoding="utf-8"))["hooks"]["Stop"][0]["hooks"][0]
    assert hook["type"] == "command" and hook["timeout"] >= 300  # a replay starts an app and a browser


def test_init_keeps_the_settings_and_hooks_a_person_already_has(project: Path) -> None:
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir()
    mine = {
        "permissions": {"allow": ["Bash(npm test)"]},
        "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": "say done"}]}],
            "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}],
        },
    }
    settings.write_text(json.dumps(mine), encoding="utf-8")

    for _ in range(2):  # and running it twice adds it once
        result = CliRunner().invoke(app, ["init", "--dir", str(project), "--agent", "claude-code"])
        assert result.exit_code == 0, result.output

    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["permissions"] == {**mine["permissions"], "deny": ["Edit(/.contexer/**)"]}  # and the deny rule (issue 226)
    assert data["hooks"]["PreToolUse"] == mine["hooks"]["PreToolUse"]
    assert _stop_commands(settings) == ["say done", "contexer hook stop"]


def test_init_does_not_overwrite_settings_it_cannot_read(project: Path) -> None:
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text("{ not json", encoding="utf-8")

    result = CliRunner().invoke(app, ["init", "--dir", str(project), "--agent", "claude-code"])

    assert result.exit_code == 0, result.output
    assert settings.read_text(encoding="utf-8") == "{ not json"
    assert "left unchanged" in " ".join(result.output.split())


def test_init_refuses_an_agent_it_does_not_know(project: Path) -> None:
    result = CliRunner().invoke(app, ["init", "--dir", str(project), "--agent", "emacs"])

    assert result.exit_code != 0
    assert "claude-code" in result.output


def test_init_writes_the_same_hook_for_codex_and_says_it_must_be_trusted(project: Path) -> None:
    result = CliRunner().invoke(app, ["init", "--dir", str(project), "--agent", "codex"])

    assert result.exit_code == 0, result.output
    assert _stop_commands(project / ".codex" / "hooks.json") == ["contexer hook stop"]
    assert "/hooks" in result.output  # Codex runs a project hook only once a person has trusted it


def test_init_installs_the_opencode_plugin_that_runs_the_hook(project: Path) -> None:
    result = CliRunner().invoke(app, ["init", "--dir", str(project), "--agent", "opencode"])

    assert result.exit_code == 0, result.output
    plugin = (project / ".opencode" / "plugins" / "contexer.js").read_text(encoding="utf-8")
    assert "--agent" in plugin and "opencode" in plugin


# -- OpenCode: the same decision, in a shape its plugin reads ------------------------------------------


def test_what_the_opencode_plugin_is_told_when_a_check_fails(project: Path) -> None:
    _break(project)

    told = json.loads(opencode_output(answer_stop(project, {"session_id": "ses_1"}, make_runner=fast_runner)))

    assert set(told) == {"refuse", "message", "gave_up"}
    assert told["refuse"] is True and told["gave_up"] is False
    assert "expected" in told["message"] and f"1 of {MAX_BLOCKS}" in told["message"]


def test_what_the_opencode_plugin_is_told_when_the_checks_pass(project: Path) -> None:
    told = json.loads(opencode_output(answer_stop(project, {"session_id": "ses_1"}, make_runner=fast_runner)))

    assert told == {"refuse": False, "message": "", "gave_up": False}


def test_the_opencode_plugin_is_told_when_the_hook_gave_up_and_then_nothing_while_nothing_changed(project: Path) -> None:
    _break(project)
    for _ in range(2):
        answer_stop(project, {"session_id": "ses_1"}, max_blocks=2, make_runner=fast_runner)

    gave_up = json.loads(opencode_output(answer_stop(project, {"session_id": "ses_1"}, max_blocks=2, make_runner=fast_runner)))
    runs = _runs(project)
    after = json.loads(opencode_output(answer_stop(project, {"session_id": "ses_1"}, max_blocks=2, make_runner=fast_runner)))

    assert gave_up["refuse"] is False and gave_up["gave_up"] is True and "not proven" in gave_up["message"].lower()
    assert after["refuse"] is False and after["gave_up"] is False and _runs(project) == runs
    assert "did not replay" in after["message"] and "NOT proven" in after["message"]  # said, not silent (issue 226)


def test_the_command_answers_the_opencode_plugin_in_its_shape(project: Path) -> None:
    _break(project)
    payload = json.dumps({"session_id": "ses_1", "cwd": str(project)})

    result = CliRunner().invoke(app, ["hook", "stop", "--agent", "opencode", "--dir", str(project)], input=payload)

    assert result.exit_code == 0, result.output
    told = json.loads(result.stdout.strip().splitlines()[-1])  # the answer is the last line, as the plugin reads it
    assert told["refuse"] is True and "expected" in told["message"] and told["gave_up"] is False


def test_the_command_tells_the_opencode_plugin_when_contexer_itself_breaks(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.integrations import stop_hook

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("playwright fell over")

    monkeypatch.setattr(stop_hook, "answer_stop", boom)

    result = CliRunner().invoke(app, ["hook", "stop", "--agent", "opencode", "--dir", str(project)], input="{}")

    assert result.exit_code == 0
    told = json.loads(result.stdout)
    assert told["refuse"] is False and told["gave_up"] is False and "playwright fell over" in told["message"]


def test_a_verify_the_agent_just_passed_is_not_replayed_again_at_the_stop(project: Path) -> None:
    from contexer.integrations.mcp_server import _replay_locked

    approved = [c for c in ContractStore(project).list() if c.status == "approved"]
    result = _replay_locked(project, approved, fast_runner)  # what contexer_verify does
    assert result.decision.outcome == "pass"
    runs = _runs(project)

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert not answer.block and _runs(project) == runs


def test_a_verify_of_one_contract_out_of_several_does_not_excuse_the_stop(project: Path) -> None:
    from contexer.integrations.mcp_server import _replay_locked

    store = ContractStore(project)
    first = store.load(CONTRACT_ID)
    store.save(first.model_copy(update={"id": "second"}).approved_by("tester"))
    runs_before = _runs(project)
    _replay_locked(project, [store.load(CONTRACT_ID)], fast_runner)

    answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert _runs(project) == runs_before + 2  # the hook replayed: only part of what defines done was proven


# -- while it replays: the wait has a name, and the browser has one too (issue 237) -------------------


def _check_count(project: Path) -> int:
    return len([c for c in ContractStore(project).load(CONTRACT_ID).criteria if c.check is not None])


def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """The command's own replays, with the short waits the other tests use."""
    from contexer.integrations import stop_hook

    monkeypatch.setattr(stop_hook, "_default_runner", fast_runner)


def test_the_agent_is_told_which_browser_replayed_the_checks(project: Path) -> None:
    _break(project)

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert answer.block
    assert re.search(r"Replayed in a real browser: Chromium \d+\.\d+\S* \(headless\)", answer.message), answer.message


def test_the_hook_says_once_that_a_replay_begins_and_how_many_checks_it_has(project: Path) -> None:
    _break(project)
    said: list[str] = []

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner, on_replay=said.append)

    assert answer.block
    assert len(said) == 1
    assert f"Contexer is replaying {_check_count(project)} approved checks in Chromium" in said[0]


def test_the_hook_says_nothing_of_a_replay_it_does_not_make(project: Path) -> None:
    said: list[str] = []

    answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner, on_replay=said.append)
    answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner, on_replay=said.append)  # nothing changed

    assert len(said) == 1


def test_who_was_told_that_a_replay_began_is_told_that_it_passed(project: Path) -> None:
    """Seen live in OpenCode: "replaying 7 approved checks" stood in the session and nothing ever followed it."""
    said: list[str] = []

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner, on_replay=said.append)

    assert len(said) == 1 and "You are told here how it ends" in said[0] and "nothing more is said" not in said[0]
    assert not answer.block and not answer.gave_up  # shown to the person; the model is not started
    count = _check_count(project)
    assert re.fullmatch(
        rf"Contexer: all {count} approved checks passed in Chromium \d+\.\d+\S* \(headless\)\. Evidence: \S.*report\.html", answer.message
    ), answer.message
    assert str(project) in answer.message


def test_a_pass_is_said_once_and_not_again_while_nothing_changes(project: Path) -> None:
    said: list[str] = []
    first = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner, on_replay=said.append)

    again = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner, on_replay=said.append)

    assert first.message and "passed in Chromium" not in again.message and len(said) == 1
    assert "did not replay" in again.message  # what was not replayed is said, not passed over (issue 226)


def test_a_harness_that_was_told_of_no_replay_is_told_nothing_when_it_passes(project: Path) -> None:
    """Claude Code and Codex are told nothing while the hook works (``NOTES``), so a pass stays silent for them."""
    assert answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner).message == ""


def test_a_fix_that_passes_at_the_next_stop_is_said_to_the_person_not_the_model(project: Path) -> None:
    _break(project)
    said: list[str] = []
    assert answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner, on_replay=said.append).block
    (project / "app.js").write_text(GOOD_JS, encoding="utf-8")

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner, on_replay=said.append)

    assert len(said) == 2 and not answer.block
    assert "approved checks passed in Chromium" in answer.message
    assert json.loads(opencode_output(answer))["refuse"] is False


def test_a_listener_that_breaks_does_not_change_the_answer(project: Path) -> None:
    def broken(text: str) -> None:
        raise RuntimeError("the pipe is closed")

    _break(project)

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner, on_replay=broken)

    assert answer.block and "expected" in answer.message


def test_the_opencode_plugin_is_told_that_a_replay_begins_before_it_is_told_the_answer(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fast(monkeypatch)
    _break(project)
    payload = json.dumps({"session_id": "ses_1", "cwd": str(project)})

    result = CliRunner().invoke(app, ["hook", "stop", "--agent", "opencode", "--dir", str(project)], input=payload)

    assert result.exit_code == 0, result.output
    lines = [json.loads(line) for line in result.stdout.strip().splitlines()]
    assert len(lines) == 2
    assert set(lines[0]) == {"note"}
    assert f"Contexer is replaying {_check_count(project)} approved checks in Chromium" in lines[0]["note"]
    assert lines[1]["refuse"] is True  # the answer stays the last line, where a plugin from before 0.11 reads it


def test_the_opencode_plugin_is_told_that_a_replay_passed_on_the_last_line(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fast(monkeypatch)

    result = CliRunner().invoke(app, ["hook", "stop", "--agent", "opencode", "--dir", str(project)], input=json.dumps({"session_id": "ses_1"}))

    assert result.exit_code == 0, result.output
    lines = [json.loads(line) for line in result.stdout.strip().splitlines()]
    assert len(lines) == 2 and set(lines[0]) == {"note"}
    assert lines[1]["refuse"] is False and lines[1]["gave_up"] is False  # shown without starting the model
    assert f"all {_check_count(project)} approved checks passed in Chromium" in lines[1]["message"]


@pytest.mark.parametrize("agent", ["claude-code", "codex"])
def test_a_pass_prints_nothing_for_a_harness_that_reads_a_decision(project: Path, monkeypatch: pytest.MonkeyPatch, agent: str) -> None:
    _fast(monkeypatch)

    result = CliRunner().invoke(app, ["hook", "stop", "--agent", agent, "--dir", str(project)], input=json.dumps({"session_id": "s1"}))

    assert result.exit_code == 0 and result.stdout.strip() == ""


def test_the_opencode_plugin_is_told_of_no_replay_when_nothing_is_replayed(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fast(monkeypatch)
    answer_stop(project, {"session_id": "ses_1"}, make_runner=fast_runner)  # passes, and is remembered

    result = CliRunner().invoke(app, ["hook", "stop", "--agent", "opencode", "--dir", str(project)], input=json.dumps({"session_id": "ses_1"}))

    [told] = [json.loads(line) for line in result.stdout.strip().splitlines()]  # no note: nothing is replayed
    assert told["refuse"] is False and told["gave_up"] is False
    assert told["message"].startswith("Contexer did not replay the approved checks")


@pytest.mark.parametrize("agent", ["claude-code", "codex"])
def test_a_harness_that_reads_one_object_is_printed_one_object(project: Path, monkeypatch: pytest.MonkeyPatch, agent: str) -> None:
    _fast(monkeypatch)
    _break(project)

    result = CliRunner().invoke(app, ["hook", "stop", "--agent", agent, "--dir", str(project)], input=json.dumps({"session_id": "s1"}))

    assert result.exit_code == 0, result.output
    assert len(result.stdout.strip().splitlines()) == 1  # their harness parses all of stdout: no line before the decision
    assert json.loads(result.stdout)["decision"] == "block"


# -- how many times in a row: --max-blocks, or [hook] max_blocks in contexer.toml ----------------------


def _stop(project: Path, *flags: str) -> dict[str, str]:
    result = CliRunner().invoke(app, ["hook", "stop", "--dir", str(project), *flags], input=json.dumps({"session_id": "s1"}))
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_the_cap_can_be_set_in_contexer_toml(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fast(monkeypatch)
    (project / "contexer.toml").write_text("[hook]\nmax_blocks = 1\n", encoding="utf-8")
    _break(project)

    first, second = _stop(project), _stop(project)

    assert first["decision"] == "block" and "try 1 of 1" in first["reason"]
    assert "decision" not in second  # the stop goes through after the one try the file allows
    assert "after 1 try in a row" in second["systemMessage"] and "NOT proven" in second["systemMessage"]


def test_the_flag_wins_over_contexer_toml(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fast(monkeypatch)
    (project / "contexer.toml").write_text("[hook]\nmax_blocks = 1\n", encoding="utf-8")
    _break(project)

    assert "try 1 of 2" in _stop(project, "--max-blocks", "2")["reason"]


def test_with_neither_the_cap_is_three(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fast(monkeypatch)
    _break(project)

    assert MAX_BLOCKS == 3 and "try 1 of 3" in _stop(project)["reason"]


def test_a_contexer_toml_that_cannot_be_read_does_not_break_the_hook(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fast(monkeypatch)
    (project / "contexer.toml").write_text("[hook]\nmax_block = 1\n", encoding="utf-8")  # misspelt
    _break(project)

    told = _stop(project)

    # The replay says what is wrong with the file, as every replay does; the cap is the default meanwhile.
    assert told["decision"] == "block" and "try 1 of 3" in told["reason"] and "max_block" in told["reason"]
