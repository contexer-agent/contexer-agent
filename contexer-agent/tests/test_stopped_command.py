"""What a run does after a turn was stopped because a command did not end (#324).

A turn that changed files is checked as it is. One that had changed nothing uses a repair round and goes on in the
same session: before, it ended the run with rounds left. Either way every later prompt names the command once, and
the command is masked before it is cut, wherever it is kept.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from contexer.controller import RunSettings
from contexer.crew.untrusted import KEEP_THE_GOAL
from contexer.graph import GraphController
from contexer.graph.context import RunEvent
from tests.loop_helpers import BROKEN_JS, GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

FIND = "find / -name 'cockatiel*'"
WHY = "command was still running after 2m 01s, past the 1m 00s it asked for"
FIXED = {"app.js": GOOD_JS + "// tidied\n"}


class _Stuck(RecordingAgent):
    """Plays its turns; those in ``stuck`` are stopped in a command, as the OpenCode adapter reports it."""

    def __init__(self, turns: list[Any], stuck: dict[int, str]) -> None:
        super().__init__(turns)
        self.stuck = stuck

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        turn = await super().run_turn(workdir, prompt, **kwargs)
        command = self.stuck.get(len(self.prompts))
        if command is None:
            return turn
        return turn.model_copy(
            update={
                "status": "failed",
                "error": f"OpenCode's {WHY}, so the turn was stopped.",
                "stopped_early": f"its {WHY}",
                "stopped_command": command,
            }
        )


async def _run(tmp_path: Path, agent: _Stuck, rounds: int = 2) -> tuple[Any, list[RunEvent]]:
    project = copy_todo(tmp_path)
    seen: list[RunEvent] = []
    settings = RunSettings(max_repair_rounds=rounds, review=False, plan=False)
    outcome = await GraphController(project, agent, settings, runner=fast_runner(), on_detail=seen.append).run(contract(project))
    return outcome, seen


async def test_a_turn_that_changed_nothing_uses_a_repair_round_in_the_same_session(tmp_path: Path) -> None:
    agent = _Stuck([{}, FIXED], {1: FIND})
    outcome, _seen = await _run(tmp_path, agent)
    assert outcome.terminal == "succeeded", outcome.reason
    assert [a.n for a in outcome.attempts] == [1, 2] and FIND in outcome.attempts[0].note
    assert agent.sessions[0] is None and agent.sessions[1] == outcome.attempts[0].agent.session_id
    first, second = agent.prompts
    assert FIND not in first
    assert second.count(FIND) == 1 and "Do not run" in second and second.count(KEEP_THE_GOAL) == 1
    assert first.strip() in second  # the job itself is in it: a session that is gone loses nothing
    assert not any("may be unfinished" in line for line in outcome.caveats)  # the second turn ended by itself


async def test_the_run_ends_when_the_rounds_are_used_up(tmp_path: Path) -> None:
    agent = _Stuck([{}, {}, {}, FIXED], {1: FIND, 2: FIND, 3: "npm run watch"})
    outcome, _seen = await _run(tmp_path, agent, rounds=2)
    assert outcome.terminal == "agent_error" and "npm run watch" in outcome.reason
    assert len(outcome.attempts) == 3 == len(agent.prompts)
    assert agent.prompts[2].count(FIND) == 1  # stopped twice, said once

    alone = _Stuck([{}, FIXED], {1: FIND})
    outcome, _seen = await _run(tmp_path / "none", alone, rounds=0)
    assert outcome.terminal == "agent_error" and len(alone.prompts) == 1


async def test_every_later_prompt_says_it_once_also_when_files_had_changed(tmp_path: Path) -> None:
    broken = [{"app.js": BROKEN_JS + f"// {n}\n"} for n in range(2)]
    agent = _Stuck([*broken, FIXED], {1: FIND})
    outcome, _seen = await _run(tmp_path, agent)
    assert len(agent.prompts) >= 2 and outcome.attempts[0].outcome != "error"  # the files it left were checked
    assert FIND not in agent.prompts[0]
    assert all(prompt.count(FIND) == 1 for prompt in agent.prompts[1:])


async def test_a_turn_that_failed_for_another_reason_still_ends_the_run(tmp_path: Path) -> None:
    class _Refused(RecordingAgent):
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
            turn = await super().run_turn(workdir, prompt, **kwargs)
            return turn.model_copy(update={"status": "failed", "error": "401 invalid key"})

    project = copy_todo(tmp_path)
    settings = RunSettings(review=False, plan=False)
    outcome = await GraphController(project, _Refused([{}, FIXED]), settings, runner=fast_runner()).run(contract(project))
    assert outcome.terminal == "agent_error" and len(outcome.attempts) == 1


@pytest.mark.parametrize("before", [150, 170, 190])
@pytest.mark.parametrize("secret", ["sk-" + "a1B2" * 8, "correct-horse-battery-staple-99"], ids=["key-shaped", "a known value"])
async def test_a_secret_across_the_cut_reaches_no_record_and_no_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: int, secret: str
) -> None:
    """The attack: a (scripted) model puts a key where the cut would leave a part the masker does not know."""
    monkeypatch.setenv("OPENAI_API_KEY", "correct-horse-battery-staple-99")
    command = f"curl {'x' * (before - 6)} {secret} and more"
    agent = _Stuck([{}, FIXED], {1: command})
    outcome, seen = await _run(tmp_path, agent)
    assert outcome.terminal == "succeeded", outcome.reason
    kept = [outcome.model_dump_json(), agent.prompts[1], *(event.model_dump_json() if hasattr(event, "model_dump_json") else repr(event) for event in seen)]
    assert "curl xxx" in agent.prompts[1] and "curl xxx" in kept[0]
    for text in kept:
        assert secret[:8] not in text.replace("sk-...", "")


async def test_the_files_of_a_stopped_turn_are_checked_and_the_command_is_said(tmp_path: Path) -> None:
    outcome, _seen = await _run(tmp_path, _Stuck([FIXED], {1: FIND}))
    assert outcome.terminal == "succeeded", outcome.reason
    assert any(FIND in line for line in outcome.caveats)
