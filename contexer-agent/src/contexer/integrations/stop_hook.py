"""The stop hook: a coding agent may not end its turn while an approved check fails.

An agent that may call a verifier may also not call it. A rule in a prompt is advice; a hook is code. The
agent's own harness (Claude Code, Codex) runs ``contexer hook stop`` when the agent says it is done; in
OpenCode, Contexer's plugin runs ``contexer hook stop --agent opencode`` when a session goes idle. This
module replays the approved contracts and answers: let it stop, or keep it working with what the browser
saw.

Three things keep it from being a trap or a tax:

* a cap on blocks in a row per session, after which the stop goes through and the person is told the work
  is not proven;
* nothing is replayed when no file and no contract changed since the last replay passed, so a turn that
  only answered a question costs a hash, not a browser;
* any failure of Contexer itself lets the stop through and says so.

It never approves, edits or skips a check, and it writes only under ``.contexer/``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from contexer.checkpoint.lock import RunLocked, run_lock
from contexer.checkpoint.shadow import ShadowRepo, SnapshotError
from contexer.contract import Contract, ContractError, ContractStore
from contexer.contract.store import CONTEXER_DIR
from contexer.evidence.rundir import write_whole
from contexer.gate import RunResult
from contexer.integrations.replay import ReplayNote, checks_said, replay, verdict
from contexer.verification.runner import CheckRunner

MAX_BLOCKS = 3
STATE_FILE = str(Path(CONTEXER_DIR) / "hook-state.json")
HOOK_COMMAND = "contexer hook stop"
# A replay starts the app and a browser. Both Claude Code and Codex count this in seconds.
HOOK_TIMEOUT_SECONDS = 600


@dataclass(frozen=True)
class StopAnswer:
    """Whether the agent must keep working, and what it (``block``) or the person (otherwise) is told.

    ``gave_up``: the checks still fail but the cap on blocks in a row was reached, so the stop goes through.
    """

    block: bool
    message: str = ""
    gave_up: bool = False


_ALLOW = StopAnswer(block=False)


def answer_stop(
    project_dir: str | Path,
    payload: dict[str, Any],
    *,
    max_blocks: int = MAX_BLOCKS,
    make_runner: Callable[[], CheckRunner] | None = None,
    on_replay: Callable[[str], None] | None = None,
) -> StopAnswer:
    """Decide one stop. ``payload`` is what the agent's harness sent; only ``session_id`` is read.

    ``on_replay`` is told, once and before the app is started, that the checks are being replayed and how
    many there are. It is not called for a stop that replays nothing, and it changes no answer.
    """
    project = Path(project_dir).resolve()
    store = ContractStore(project)
    if not store.root.is_dir():
        return _ALLOW  # not a Contexer project: nothing to hold, and nothing is written
    try:
        approved = [c for c in store.list() if c.status == "approved"]
    except ContractError as exc:
        return StopAnswer(block=False, message=f"Contexer checked nothing: a contract cannot be read. {exc}")
    if not approved:
        return _ALLOW
    session = str(payload.get("session_id") or "")
    try:
        with run_lock(project, "contexer hook (stop)"):
            return _decide(project, approved, session, max(0, max_blocks), make_runner or _default_runner, on_replay)
    except RunLocked:
        return _ALLOW  # a Contexer run is working here and has its own verdict


def claude_code_output(answer: StopAnswer) -> str:
    """What the hook prints for Claude Code. Codex reads the same shape."""
    if answer.block:
        return json.dumps({"decision": "block", "reason": answer.message})
    if answer.message:
        return json.dumps({"systemMessage": answer.message})
    return ""


def opencode_output(answer: StopAnswer) -> str:
    """What the hook prints for Contexer's OpenCode plugin: one JSON object, always, even when all is well.

    OpenCode has no stop to refuse. The plugin sends ``message`` into the session as its next prompt when
    ``refuse`` is true, and shows it without starting the model otherwise.
    """
    return json.dumps({"refuse": answer.block, "message": answer.message, "gave_up": answer.gave_up})


def opencode_note(text: str) -> str:
    """A line for Contexer's OpenCode plugin while the command still works: one JSON object, ``{"note": ...}``.

    It comes before the answer, which stays the last line. The plugin shows the first note of a check run in
    the session without starting the model; a plugin from before 0.11 reads only the last line.
    """
    return json.dumps({"note": text})


OUTPUTS: dict[str, Callable[[StopAnswer], str]] = {"claude-code": claude_code_output, "codex": claude_code_output, "opencode": opencode_output}
# Who can be told something before the answer. Claude Code and Codex parse all of stdout as one object when
# the hook ends, so a line before the decision would break it: they are told nothing while the hook works.
NOTES: dict[str, Callable[[str], str]] = {"opencode": opencode_note}


def main(
    raw: str,
    project_dir: str | Path | None,
    *,
    cwd_from_env: str = "",
    max_blocks: int | None = None,
    agent: str = "claude-code",
    say: Callable[[str], None] | None = None,
) -> str:
    """The whole command: read the harness's JSON, decide, return what to print in ``agent``'s shape. Never raises.

    ``max_blocks`` is the flag; without it the cap is ``[hook] max_blocks`` in the project's ``contexer.toml``,
    else ``MAX_BLOCKS``. ``say`` writes one line at once, while the command still works: it is given the note
    that a replay begins, for an agent whose side reads such a line (``NOTES``), and nothing for the others.
    """
    output = OUTPUTS.get(agent, claude_code_output)
    note = NOTES.get(agent)
    try:
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        project = Path(project_dir or cwd_from_env or str(payload.get("cwd") or "") or ".").resolve()
        from contexer.config.project import load_project_env

        load_project_env(project)  # what `[auth]` names: test accounts for the sign-in
        cap = max_blocks if max_blocks is not None else _configured_blocks(project)
        on_replay = (lambda text: say(note(text))) if say is not None and note is not None else None
        return output(answer_stop(project, payload, max_blocks=cap, on_replay=on_replay))
    except Exception as exc:  # noqa: BLE001 - a hook that breaks must not trap the agent
        from contexer.llm.chat import clean_error

        text = clean_error(exc)
        return output(StopAnswer(block=False, message=f"Contexer's stop hook failed, so nothing was checked: {text}"))


def whole_fingerprint(project: Path, contracts: list[Contract]) -> str:
    """The fingerprint to record when ``contracts`` pass, if they are every approved contract; else empty.

    For a caller that replays on the agent's request (``contexer_verify``): a pass of everything that defines
    done need not be replayed again when the agent stops. Take it before the replay, under the run lock.
    """
    try:
        approved = [c for c in ContractStore(project).list() if c.status == "approved"]
    except ContractError:
        return ""
    if sorted(c.id for c in approved) != sorted(c.id for c in contracts):
        return ""
    return _fingerprint(project, approved)


def record_pass(project: Path, fingerprint: str) -> None:
    """Note that the files and contracts behind ``fingerprint`` passed, keeping whose session it is."""
    if fingerprint:
        _write_state(project, str(_read_state(project).get("session") or ""), 0, fingerprint, "pass")


# -- internals ----------------------------------------------------------------------------------------


def _default_runner() -> CheckRunner:
    return CheckRunner(trace="on-failure")


def _configured_blocks(project: Path) -> int:
    """``[hook] max_blocks`` of the project. The default when its ``contexer.toml`` cannot be used: the replay says why."""
    from contexer.config.project import ProjectConfigError, load_project_config

    try:
        return load_project_config(project).hook.max_blocks
    except ProjectConfigError:
        return MAX_BLOCKS


def _replaying(checks: int) -> str:
    """What a person who watches the agent's session is told when a replay begins, so the wait has a name."""
    return (
        f"Contexer is replaying {checks_said(checks)} in Chromium: it starts the app and uses it in a real browser, "
        "which can take a minute. You are told here how it ends."
    )


def _passed(checks: int, result: RunResult) -> str:
    """What the same person is told when that replay passed: a wait that was named gets an end.

    Shown without starting the model. Seen in OpenCode before this line existed: "replaying 7 approved
    checks" stood in the session, and whoever read it never learned that they had passed.
    """
    which = "the 1 approved check" if checks == 1 else f"all {checks_said(checks)}"
    where = f" in {result.browser.describe()}" if result.browser is not None else ""
    evidence = f" Evidence: {Path(result.run_dir) / 'report.html'}" if result.run_dir else ""
    return f"Contexer: {which} passed{where}.{evidence}"


def _decide(
    project: Path,
    approved: list[Contract],
    session: str,
    max_blocks: int,
    make_runner: Callable[[], CheckRunner],
    on_replay: Callable[[str], None] | None = None,
) -> StopAnswer:
    state = _read_state(project)
    same_session = state.get("session") == session
    blocks = int(state.get("blocks") or 0) if same_session else 0
    seen = _fingerprint(project, approved)
    if seen and state.get("fingerprint") == seen:
        if state.get("outcome") == "pass" or (same_session and state.get("outcome") == "gave_up"):
            return _ALLOW  # nothing changed since Contexer last answered

    told = 0  # how many checks the listener was told are being replayed; 0: it was told nothing

    def begun(note: ReplayNote) -> None:
        nonlocal told
        if on_replay is not None and note.kind == "start" and note.checks:
            on_replay(_replaying(note.checks))
            told = note.checks  # a listener that broke was told nothing, and is told nothing more

    result = asyncio.run(replay(project, approved, make_runner(), begun if on_replay is not None else None))
    if result.decision.outcome == "pass":
        _write_state(project, session, 0, seen, "pass")
        # Who read that a replay began reads that it passed. A harness that is told nothing while the hook
        # works (Claude Code, Codex) is told nothing now either.
        return StopAnswer(block=False, message=_passed(told, result)) if told else _ALLOW
    evidence = f" Evidence: {Path(result.run_dir) / 'report.html'}" if result.run_dir else ""
    if blocks >= max_blocks:
        _write_state(project, session, 0, seen, "gave_up")
        return StopAnswer(
            block=False,
            gave_up=True,
            message=(
                f"Contexer: the approved checks still fail after {max_blocks} "
                f"{'try' if max_blocks == 1 else 'tries'} in a row ({result.decision.headline()}), so the agent "
                f"was allowed to stop. The work is NOT proven.{evidence}"
            ),
        )
    blocks += 1
    _write_state(project, session, blocks, seen, "fail")
    # No browser in the result: the app did not start or did not load, and no check was replayed.
    found = "replayed the approved checks in a real browser and they do not pass" if result.browser is not None else "could not replay the approved checks"
    head = f"Contexer {found} (try {blocks} of {max_blocks}). You are not done.\n"
    return StopAnswer(block=True, message=head + verdict(result, then="Contexer replays the checks when you stop again."))


def _fingerprint(project: Path, approved: list[Contract]) -> str:
    """The project's files and its approved contracts as one id; empty when it cannot be taken."""
    try:
        tree = ShadowRepo(project).tree()
    except SnapshotError:
        return ""
    digest = hashlib.sha256(tree.encode())
    for item in approved:  # `.contexer/` is outside the tree, and a newly approved contract must be replayed
        digest.update(json.dumps(item.to_file_dict(), sort_keys=True, ensure_ascii=False).encode())
    return digest.hexdigest()


def _read_state(project: Path) -> dict[str, Any]:
    try:
        data = json.loads((project / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(project: Path, session: str, blocks: int, fingerprint: str, outcome: str) -> None:
    state = {"session": session, "blocks": blocks, "fingerprint": fingerprint, "outcome": outcome}
    write_whole(project / STATE_FILE, json.dumps(state, indent=2) + "\n")
