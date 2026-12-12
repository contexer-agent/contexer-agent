"""What defines done in a pull request, compared with its base branch.

The gate replays the contracts and reads the ``contexer.toml`` the pull request itself carries. An approval is
a hash whoever edits the file can recompute, a deleted contract leaves nothing to replay, and one line of
``contexer.toml`` (``[checks] network_errors = "off"``, another ``[app] start``) changes what a passing check
means. None of that shows in the checks: they pass.

So the gate reads both as the base holds them. A contract approved there that the pull request changed,
deleted, made unreadable or left unapproved, and a changed key of ``[checks]``, ``[gate]``, ``[auth]`` or
``[app]``, are each named, and the outcome is ``needs_action``: a person reads the change. A new contract
weakens nothing, and neither does anything when the base approved no contract at all. What turns the hold
into a warning is ``[gate] definition_changes = "warn"`` on the base, never in the pull request's own copy.

A base that cannot be read is said and is ``needs_action`` too: a gate that could not compare must not look
like one that compared and found nothing.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from contexer.contract import Contract, ContractError, ContractStore
from contexer.contract.history import contracts_at, file_at, remote_branch
from contexer.gate.decision import _SEVERITY
from contexer.gate.models import GateDecision

CONFIG_FILE = "contexer.toml"  # `config/project.py: CONFIG_FILE`; read here as plain tables, so a base an older Contexer wrote still reads
# The tables that decide what a replay proves: how a check judges, what the gate holds, who signs in, which app runs.
DEFINING_TABLES = ("checks", "gate", "auth", "app")
# Their values are names from a fixed list, so they are shown. A command or a sign-in step can hold a secret: only its key is named.
_SHOWN_TABLES = ("checks", "gate")
ALLOW_KEY = "definition_changes"


@dataclass(frozen=True)
class BaseComparison:
    """What a pull request changed in what defines done, against ``base`` (``origin/main``)."""

    base: str
    # False: the base's commit is not in this checkout and could not be fetched, so nothing was compared.
    readable: bool = True
    changes: tuple[str, ...] = ()
    # The base's own contexer.toml says `[gate] definition_changes = "warn"`.
    allowed: bool = False

    @property
    def blocks(self) -> bool:
        return not self.readable or (bool(self.changes) and not self.allowed)

    def reasons(self) -> list[str]:
        """Why the gate does not pass, for the decision; nothing when it does not hold."""
        if not self.readable:
            branch = self.base.split("/", 1)[-1]
            return [
                f"Contexer did not compare the contracts and {CONFIG_FILE} with {self.base}: that commit is not in this "
                "checkout and could not be fetched, so a contract or a setting this pull request changed would not be "
                f"seen. Make it available before the gate (`git fetch origin {branch}`, or `fetch-depth: 0` on "
                "actions/checkout) and run again."
            ]
        if not self.blocks:
            return []
        return [
            *self.changes,
            "This pull request changes what defines done, so the gate does not pass on its own. A person reads the "
            f'changes named above and decides; `[gate] {ALLOW_KEY} = "warn"` in {CONFIG_FILE} on {self.base} (not in '
            "this pull request) makes them a warning.",
        ]


def compare_with_base(project_dir: str | Path, branch: str, *, remote: str = "origin") -> BaseComparison:
    """Compare the project's contracts and ``contexer.toml`` with ``branch`` of ``remote``, fetching it when it is missing."""
    project = Path(project_dir).resolve()
    base = f"{remote}/{branch}"
    ref = remote_branch(project, branch, remote)
    if ref is None:
        return BaseComparison(base=base, readable=False)
    before = {name: c for name, c in contracts_at(project, ref).items() if c.status == "approved"}
    if not before:
        return BaseComparison(base=base)  # the base approved nothing, so there is no definition of done to weaken
    theirs, _ = _tables(file_at(project, ref, CONFIG_FILE))
    changes = (*contract_changes(project, before, base), *setting_changes(project, theirs, base))
    return BaseComparison(base=base, changes=changes, allowed=_allows(theirs))


def held_for_base(decision: GateDecision, compared: BaseComparison | None) -> GateDecision:
    """``decision`` with what the comparison holds: never a pass while it blocks. An outcome that is already worse stays."""
    if compared is None or not compared.blocks:
        return decision
    outcome = decision.outcome if _SEVERITY[decision.outcome] > _SEVERITY["needs_action"] else "needs_action"
    return decision.model_copy(update={"outcome": outcome, "reasons": [*compared.reasons(), *decision.reasons]})


def contract_changes(project: Path, before: dict[str, Contract], base: str, now: dict[str, Contract] | None = None) -> list[str]:
    """A line for each contract of ``before`` (by file name, as the base holds it) that the project no longer has as it was.

    ``now`` gives contracts already read, by id; any other is read from the project's folder.
    """
    store = ContractStore(project)
    changes: list[str] = []
    for name, was in sorted(before.items()):
        path = store.root / name
        if not path.exists():  # the strongest way to weaken a definition of done
            changes.append(
                f"[{was.id}] was deleted in this pull request: its {len(was.criteria)} check(s) are no longer verified. "
                "Read the pull request's diff before relying on this result."
            )
            continue
        current = (now or {}).get(was.id)
        if current is None:
            try:
                current = store.load(str(path))
            except ContractError:
                changes.append(
                    f"[{was.id}] cannot be read in this pull request: its {len(was.criteria)} check(s) on {base} are no longer verified."
                )
                continue
        if was.content_hash() != current.content_hash():
            changes.append(
                f"[{was.id}] changed in this pull request: {len(was.criteria)} check(s) on {base}, "
                f"{len(current.criteria)} now. An approval can be recomputed by whoever edits the file, so read the "
                "contract's diff before relying on this result."
            )
        elif was.status == "approved" and current.status != "approved":
            changes.append(f"[{was.id}] is approved on {base} and is no longer approved in this pull request.")
        elif was.approval is not None and current.approval is not None and was.approval.by != current.approval.by:
            changes.append(f"[{was.id}] has another approval in this pull request than on {base}: read who approved it.")
    return changes


def setting_changes(project: Path, theirs: dict[str, dict[str, Any]], base: str) -> list[str]:
    """A line for each key of the tables that define done whose value differs from the base's."""
    try:
        content: bytes | None = (project / CONFIG_FILE).read_bytes()
    except FileNotFoundError:
        content = None
    except OSError:
        return [f"{CONFIG_FILE} cannot be read in this pull request, so its settings could not be compared with {base}."]
    ours, readable = _tables(content)
    if not readable:
        return [f"{CONFIG_FILE} cannot be read in this pull request, so its settings could not be compared with {base}."]
    changes: list[str] = []
    for table in DEFINING_TABLES:
        was, now = theirs.get(table, {}), ours.get(table, {})
        for key in sorted({*was, *now}):
            if was.get(key, _UNSET) == now.get(key, _UNSET):
                continue
            name = f"{CONFIG_FILE}: [{table}] {key}"
            if table in _SHOWN_TABLES and _plain(was.get(key)) and _plain(now.get(key)):
                changes.append(f"{name} is {_shown(now, key)} in this pull request and {_shown(was, key)} on {base}.")
            elif key not in was:
                changes.append(f"{name} is set in this pull request and not set on {base}.")
            elif key not in now:
                changes.append(f"{name} is set on {base} and removed in this pull request.")
            else:
                changes.append(f"{name} differs in this pull request from {base}.")
    return changes


_UNSET = object()


def _tables(content: bytes | None) -> tuple[dict[str, dict[str, Any]], bool]:
    """The tables of a ``contexer.toml``, each flattened to ``key`` and ``sub.key``; and whether it could be read.

    No file is no tables. The keys are not checked against what this version knows: only compared.
    """
    if content is None:
        return {}, True
    try:
        data = tomllib.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return {}, False
    return {name: _flat(table) for name, table in data.items() if isinstance(table, dict)}, True


def _flat(table: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in table.items():
        if isinstance(value, dict):
            flat.update(_flat(value, f"{prefix}{key}."))
        else:
            flat[f"{prefix}{key}"] = value
    return flat


def _allows(theirs: dict[str, dict[str, Any]]) -> bool:
    return theirs.get("gate", {}).get(ALLOW_KEY) == "warn"


def _plain(value: object) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _shown(table: dict[str, Any], key: str) -> str:
    if key not in table:
        return "not set"
    value = table[key]
    return json.dumps(value if not isinstance(value, str) else " ".join(value.split())[:60])
