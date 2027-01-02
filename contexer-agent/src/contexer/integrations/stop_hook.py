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

It reads files the agent can write too, so it never stands aside without a word: a stop that replays nothing
says why (no contracts folder, a draft, a run's lock and its process, nothing changed), and an approved
contract that was edited, or approved in the last commit and is now gone or a draft, keeps the agent working
under the same cap, as the gate holds it. The deny rules ``init --agent`` writes and the CI gate are the guard.

What it remembers between stops (the session, the blocks in a row, the fingerprint that passed) is kept
outside the project, in the per-user folder beside the run records (``state_path``). It used to be
``.contexer/hook-state.json``: one shell command of the agent wrote "pass" at the current fingerprint there,
and the stop went through with nothing replayed. A file of that name in the project is never read, and the
hook says once that it ignored it. Defence in depth, not a sandbox: the agent's code runs as the same user
and could write the per-user folder too; it has to know to, and a project's ``.env`` cannot move it.

It never approves, edits or skips a check. In the project it writes only the evidence of a replay, under
``.contexer/``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from contexer.appserver.liveserver import ON_A_LIVE_SERVER
from contexer.checkpoint.lock import LOCK_FILE, RunLocked, run_lock
from contexer.checkpoint.outside import secret_files
from contexer.checkpoint.shadow import ShadowRepo, SnapshotError
from contexer.config.user import contexer_home, home_dir
from contexer.contract import Contract, ContractError, ContractStore
from contexer.contract.history import contracts_at
from contexer.contract.runrecord import project_key
from contexer.contract.store import CONTEXER_DIR, unread_readings
from contexer.evidence.rundir import write_whole
from contexer.gate import RunResult
from contexer.integrations.replay import ReplayNote, checks_said, for_a_person, only_for_a_person, replay, verdict
from contexer.verification.runner import CheckRunner

MAX_BLOCKS = 3
# Where the hook kept its state before 0.11, in the project. Never read now: the agent can write it.
STATE_FILE = str(Path(CONTEXER_DIR) / "hook-state.json")
STATE_FILE_SHOWN = f"{CONTEXER_DIR}/hook-state.json"  # as a person reads it, on every system
STATE_DIR = "hooks"  # under the per-user folder, beside `runs/` (`contract/runrecord.py`)
IGNORED = (
    f"Contexer ignored {STATE_FILE_SHOWN}: the stop hook keeps its state outside the project and never reads a file "
    "there. A version before 0.11 left it, or something in the project wrote it; it can be deleted."
)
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

NO_FOLDER = (
    "Contexer checked nothing: this project has no .contexer/contracts folder, so no check is approved here and "
    "this stop is not proven."
)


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
    try:
        contracts = store.list()
    except ContractError as exc:
        return StopAnswer(block=False, message=f"Contexer checked nothing: a contract cannot be read. {exc}")
    held = _held(project, store, contracts)
    if not store.root.is_dir() and not held:
        # Not a Contexer project, or one whose contracts were never committed: nothing to hold, and nothing is
        # written. Said, all the same: a hook that stands aside silently looks the same as a pass.
        return StopAnswer(block=False, message=NO_FOLDER)
    approved = [c for c in contracts if c.status == "approved"]
    drafts = [c for c in contracts if c.status == "draft" and c.id not in held]
    unchecked = _unchecked(drafts)
    if not approved and not held:
        return StopAnswer(block=False, message=f"Contexer checked nothing: no contract is approved, so this stop is not proven. {unchecked}".strip())
    session = str(payload.get("session_id") or "")
    try:
        with run_lock(project, "contexer hook (stop)"):
            answer = _decide(project, approved, held, session, max(0, max_blocks), make_runner or _default_runner, on_replay)
            if _newly_ignored(project):
                answer = StopAnswer(block=answer.block, message=f"{answer.message}\n{IGNORED}".strip(), gave_up=answer.gave_up)
    except RunLocked as exc:
        # A Contexer run is working here and has its own verdict. A lock file is only a file, so it is named.
        answer = StopAnswer(
            block=False,
            message=(
                f"Contexer did not replay the approved checks, so this stop is not proven: {exc} If no Contexer run is "
                f"working here, {LOCK_FILE.as_posix()} was left or written by something else."
                + "".join(f"\n- {reason}" for reason in held.values())
            ),
        )
    if unchecked and not answer.block:
        return StopAnswer(block=False, message=f"{answer.message} {unchecked}".strip(), gave_up=answer.gave_up)
    return answer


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
        from contexer.verification.checks import masked_first

        text = clean_error(exc, masked_first)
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
    but = "".join(f" {problem}" for problem in (result.install_problem, *_live(result)) if problem)
    evidence = f" Evidence: {Path(result.run_dir) / 'report.html'}" if result.run_dir else ""
    return f"Contexer: {which} passed{where}.{but}{evidence}"


def _live(result: RunResult) -> list[str]:
    return [caveat for caveat in result.decision.caveats if caveat.startswith(ON_A_LIVE_SERVER)]


def _held(project: Path, store: ContractStore, contracts: list[Contract]) -> dict[str, str]:
    """Approved contracts that were edited, or since the last commit lost their approval or their file, by id.

    The gate treats an edited contract as needing action and names one a pull request deletes; the hook holds
    both. A modified contract carries the approval it lost. A deleted file or a stripped approval leaves
    nothing in the folder to see, so the last commit is the record: a contract approved there is looked for here.
    """
    held = {c.id: f"[{c.id}] changed after it was approved, so its checks were not replayed." for c in contracts if c.status == "modified"}
    now = {c.id: c for c in contracts}
    for name, before in contracts_at(project, "HEAD").items():
        if before.status != "approved" or before.id in held:
            continue
        current = now.get(before.id)
        if current is None and not (store.root / name).exists():
            held[before.id] = (
                f"[{before.id}] was approved in the last commit and its file is gone, so its "
                f"{len(before.criteria)} check(s) were not replayed."
            )
        elif current is not None and current.status == "draft":
            held[before.id] = f"[{before.id}] was approved in the last commit and is no longer approved, so its checks were not replayed."
    return held


def _unchecked(drafts: list[Contract]) -> str:
    """The drafts, named: a person may think a goal they wrote is being checked."""
    if not drafts:
        return ""
    names = ", ".join(f"[{c.id}]" for c in drafts)
    return (
        f"{names} {'is a draft' if len(drafts) == 1 else 'are drafts'}: not checked, so not proven. A person approves "
        "one with `contexer contract approve ID`."
    )


def _decide(
    project: Path,
    approved: list[Contract],
    held: dict[str, str],
    session: str,
    max_blocks: int,
    make_runner: Callable[[], CheckRunner],
    on_replay: Callable[[str], None] | None = None,
) -> StopAnswer:
    state = _read_state(project)
    same_session = state.get("session") == session
    blocks = int(state.get("blocks") or 0) if same_session else 0
    seen = _fingerprint(project, approved, list(held.values()))
    if seen and state.get("fingerprint") == seen:
        # Nothing changed since Contexer last answered. Said, not passed over: the state is only a file, though
        # one outside the project.
        if same_session and state.get("outcome") == "gave_up":
            return StopAnswer(
                block=False,
                message="Contexer did not replay the approved checks: nothing changed since it gave up on them, so the work is NOT proven.",
            )
        if same_session and state.get("outcome") == "for_a_person":
            return StopAnswer(
                block=False,
                message="Contexer did not replay the approved checks: nothing changed since they left a check to a person, so the work is NOT proven.",
            )
        if state.get("outcome") == "pass" and not held:  # a pass is never recorded while a contract is held
            return StopAnswer(block=False, message="Contexer did not replay the approved checks: no file changed since they passed.")
    if held:
        return _hold(project, held, session, blocks, max_blocks, seen)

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
        # works (Claude Code, Codex) is told nothing now either, unless the app ran on an install that failed or uses a
        # live server (#406), or no person approved the reading of the goal the checks are for.
        checks = told or sum(criterion.check is not None for contract in approved for criterion in contract.criteria)
        passed = _passed(checks, result) if told or result.install_problem or _live(result) else ""
        said = " ".join(part for part in (passed, unread_readings(approved)) if part)
        return StopAnswer(block=False, message=said) if said else _ALLOW
    evidence = f" Evidence: {Path(result.run_dir) / 'report.html'}" if result.run_dir else ""
    if only_for_a_person(result):  # sent back to work, the agent would change a page that may be right (#398)
        _write_state(project, session, 0, seen, "for_a_person")
        head = f"Contexer: the approved checks did not all pass ({result.decision.headline()}), and nothing is left for the agent to do. The work is NOT proven."
        return StopAnswer(block=False, message="\n".join([head, *for_a_person(result), *filter(None, [result.install_problem]), *_live(result)]) + evidence)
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


def _hold(project: Path, held: dict[str, str], session: str, blocks: int, max_blocks: int, seen: str) -> StopAnswer:
    """Keep the agent working while what a person approved as done was changed, under the same cap as a failure."""
    lines = "".join(f"\n- {reason}" for reason in held.values())
    if blocks >= max_blocks:
        _write_state(project, session, 0, seen, "gave_up")
        return StopAnswer(
            block=False,
            gave_up=True,
            message=(
                f"Contexer: what a person approved as done is still changed after {max_blocks} "
                f"{'try' if max_blocks == 1 else 'tries'} in a row, so the agent was allowed to stop. The work is NOT proven.{lines}"
            ),
        )
    blocks += 1
    _write_state(project, session, blocks, seen, "fail")
    return StopAnswer(
        block=True,
        message=(
            f"Contexer did not replay the checks: what a person approved as done was changed (try {blocks} of {max_blocks}). "
            f"You are not done.{lines}\nOnly a person approves a contract, and you may not edit `.contexer/`. Tell the person "
            "which contract changed and why; they review it and approve it with `contexer contract approve ID`, or restore it."
        ),
    )


def _fingerprint(project: Path, approved: list[Contract], held: list[str] | None = None) -> str:
    """The project's files, its approved contracts and what is held, as one id; empty when it cannot be taken."""
    try:
        tree = ShadowRepo(project).tree()
    except SnapshotError:
        return ""
    digest = hashlib.sha256(tree.encode())
    digest.update(json.dumps(secret_files(project), sort_keys=True).encode())  # in no snapshot, and the app reads them
    for item in approved:  # `.contexer/` is outside the tree, and a newly approved contract must be replayed
        digest.update(json.dumps(item.to_file_dict(), sort_keys=True, ensure_ascii=False).encode())
    for reason in held or []:  # none: the same id as before there was anything to hold
        digest.update(reason.encode())
    return digest.hexdigest()


def state_path(project: Path) -> Path:
    """The hook's state for ``project``: one file in the per-user folder, named by the project's hash."""
    return contexer_home() / STATE_DIR / f"{project_key(project)}.json"


def _read_state(project: Path) -> dict[str, Any]:
    try:
        data = json.loads(state_path(project).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(project: Path, session: str, blocks: int, fingerprint: str, outcome: str, *, ignored: str | None = None) -> None:
    state = {"project": str(project), "session": session, "blocks": blocks, "fingerprint": fingerprint, "outcome": outcome}
    ignored = ignored if ignored is not None else str(_read_state(project).get("ignored") or "")
    if ignored:
        state["ignored"] = ignored  # the project's own state file that was already said to be ignored
    path = state_path(project)
    home_dir()  # the per-user folder, owner-only when this creates it
    path.parent.mkdir(parents=True, exist_ok=True)
    write_whole(path, json.dumps(state, indent=2) + "\n")


def _newly_ignored(project: Path) -> bool:
    """Whether the project holds a state file that has not been said to be ignored yet; noted, so it is said once.

    A file that changes is said again: something wrote it again.
    """
    try:
        found = hashlib.sha256((project / STATE_FILE).read_bytes()).hexdigest()
    except OSError:
        return False
    state = _read_state(project)
    if state.get("ignored") == found:
        return False
    _write_state(
        project,
        str(state.get("session") or ""),
        int(state.get("blocks") or 0),
        str(state.get("fingerprint") or ""),
        str(state.get("outcome") or ""),
        ignored=found,
    )
    return True
