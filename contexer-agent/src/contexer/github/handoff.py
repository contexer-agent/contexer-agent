"""Hand a run's work over for review: a branch, one commit and a pull request.

The pull request's description carries the evidence: every check with its
verdict, the regression replay, the attempts and what they cost. A run whose
checks all passed opens a pull request ready for review; any other run with
changes opens a draft that says what still fails. A run that passed but whose
review found a high-severity security note is a draft too: the checks did
pass, and a person looks before it is merged. So is one beside an earlier check
that a run before it left to a person (#370).

For a run on the graph engine the description also carries what was
understood (the intent), each attempt with what was decided after it, and the
review's notes.

Text that comes from an issue, the app, a model or git is written so that
GitHub shows it and does nothing with it (``_plain``, ``_inert``, ``_code``).
Screenshots are pushed and shown only when asked for (``_push_screenshots``).

Everything that can be checked before the agent starts is checked by
:func:`plan_handoff`, so a run never spends its budget and then finds it
cannot hand anything over. The commit holds only the files the run changed
and the approved contract, never other work in the checkout.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from typing import TYPE_CHECKING, ParamSpec, TypeVar

from contexer.checkpoint.ignored import among, fold, left_out_now, untracked_now
from contexer.checkpoint.shadow import TOOL_LEFTOVERS, left_out
from contexer.checkpoint.there import is_junction
from contexer.config.project import ProjectConfigError, from_a_file, load_project_config
from contexer.contract import Contract
from contexer.contract.models import UNCHECKED_HEADING, unchecked_line, unobservable_line
from contexer.contract.reading import DISPUTED, PASSED_FOR, Narrowed, first_of, read_words, smaller_choices
from contexer.contract.runrecord import RecordError, RunRecord, read_record
from contexer.contract.store import (
    AUTOMATIC_APPROVAL_UNSEEN,
    CONTEXER_DIR,
    CONTRACTS_DIR,
    approved_automatically,
    open_readings,
    settled_readings,
)
from contexer.crew.review_check import refuted_note
from contexer.crew.reviewer import found_by, holds_pull_request, prescan
from contexer.crew.triage import MOVE_LABELS
from contexer.evidence.rundir import write_whole
from contexer.evidence.screenshots import CheckScreenshot, check_screenshots
from contexer.github.api import GitHubClient, GitHubError, github_token, repo_of, repository_tokens
from contexer.github.left_behind import checks_need_note, config_files, left_behind, left_behind_note
from contexer.github.left_behind import listed as _listed
from contexer.github.runs_in_ci import CiFile, runs_in_ci
from contexer.look.words import widths_said
from contexer.oneline import drawn, shorten
from contexer.procutil import AS_STORED, REPOSITORY_TOKENS, run_to_the_end
from contexer.secretfiles import is_secret_file
from contexer.verification.checks import masked_first, masking

if TYPE_CHECKING:
    from contexer.controller.models import RunOutcome
    from contexer.gate.models import GateDecision, RunResult
    from contexer.intent.store import IntentSpec

PROJECT_URL = "https://github.com/contexer-agent/contexer-agent"
_BOT = ("Contexer", "contexer@users.noreply.github.com")
# Where the text of a pull request that could not be opened is kept, in the run folder.
PULL_REQUEST_FILE = "pull-request.md"


_P = ParamSpec("_P")
_T = TypeVar("_T")


def _knows_the_project(step: Callable[_P, _T]) -> Callable[_P, _T]:
    """A step of the hand-off, given the project or its plan first: the project's secrets are masked in what it says.

    What git and the repository's hooks print is cut and goes into a ``HandoffError``, which a terminal shows and
    the issue workflow posts as a comment.
    """

    @wraps(step)
    def run(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        from contexer.browser.tools import project_secrets  # only for a hand-off: it loads the browser

        given = args[0]
        with masking(project_secrets(given.project if isinstance(given, HandoffPlan) else Path(str(given)).resolve())):
            return step(*args, **kwargs)

    return run


class HandoffError(Exception):
    """The work cannot be handed over as a pull request.

    Its text can hold file names an agent chose and what git printed, and it is posted in an issue
    comment, so it is made plain (see ``_plain``).
    """

    def __init__(self, message: str) -> None:
        super().__init__(_plain(message))


@dataclass
class HandoffPlan:
    project: Path
    root: Path  # the top of the git checkout; the project may be a folder inside it
    base: str  # the branch the work starts from
    remote: str | None
    repo: str | None  # owner/name on GitHub
    # The commit the checkout was on before any agent ran. The agent has a shell and can commit: what is
    # handed over is read against this commit, never against wherever HEAD is by then.
    start: str
    # The repository's settings and hooks as they were before any agent ran (see ``_git_state``).
    git_state: dict[str, str] = field(default_factory=dict)
    # What was seen while planning that does not stop the run and that the person should read before it starts.
    warnings: list[str] = field(default_factory=list)
    # The files that were in the checkout and not in git before any agent ran, from the repository's root
    # (ignored ones left out). They are a person's own work that nobody chose to publish (``own_work``, #305).
    untracked: frozenset[str] = frozenset()
    # What git ignored before any agent ran, and the repositories inside this one, from its root (``checkpoint/ignored.py``).
    # None of it is handed over: of a repository inside, git has the commit it is on, and that stays as it is.
    ignored: list[str] = field(default_factory=list)
    # The links to another folder that the run made (``checkpoint/there.py``), from the root, with a slash at the end: git reads
    # what is behind one as files of the repository, wherever it leads.
    links: list[str] = field(default_factory=list)
    resumed: bool = False  # the run began before this plan was made: a commit since ``start`` can be the person's too
    unnoted: bool = False  # it did, and nobody noted where: ``start`` and both lists are as they were when it was resumed
    # Then: whether the remote may lack a commit from before the resume, and the last one that it is known to have (or '').
    # Such a commit can be the agent's and hold what git ignored until then, so none is pushed.
    unread: bool = False
    common: str = ""
    withheld: list[str] = field(default_factory=list)  # what ``make_patch`` left out of the patch because it is on that list


@dataclass
class Handoff:
    branch: str
    commit: str
    pushed: bool
    url: str | None  # the pull request, or a link that opens one
    is_pull_request: bool
    draft: bool
    note: str = ""
    # A sentence of Contexer's own that ends the note as it is, with a command to copy (``_renamed``). Every
    # name in it was checked, so it is not made plain: that would put a zero-width space in the command.
    remote_fix: str = ""

    def __post_init__(self) -> None:
        # The note names files an agent chose, and is posted in an issue comment.
        self.note = _plain(self.note) + (f"{' ' if self.note.strip() else ''}{self.remote_fix}" if self.remote_fix else "")


@_knows_the_project
def plan_handoff(project: str | Path, resumed: str = "") -> HandoffPlan:
    """Check the checkout can take a branch and a pull request, before any agent runs.

    The one thing asked of the remote is whether it has the base branch (``_base_on_remote``).
    ``resumed``: the run that goes on. An agent has worked in the checkout by then, so where that run began and what
    git ignored there come from the run's record outside the project. One of 0.11.1 or earlier has neither: then both are as now.
    """
    project = Path(project).resolve()
    top = _git(project, "rev-parse", "--show-toplevel")
    if top is None:
        raise HandoffError(f"{project} is not in a git repository; `git init` and commit it, or run without --pr")
    root = Path(top).resolve()
    start = _git(root, "rev-parse", "--verify", "--quiet", "HEAD")
    if not start:
        raise HandoffError("the repository has no commits yet; commit the project first, so the pull request has a base")
    base = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    if base is None:
        raise HandoffError("HEAD is detached; check out the branch the pull request should target")
    status = _run_git(root, ("status", "--porcelain", "--untracked-files=no"), 30)  # unstripped: "XY path"
    dirty = [line[3:] for line in status.stdout.splitlines() if line.strip()] if status.returncode == 0 else []
    if dirty:
        listed = ", ".join(dirty[:3]) + (f" and {len(dirty) - 3} more" if len(dirty) > 3 else "")
        raise HandoffError(
            f"uncommitted changes in {listed}; commit or stash them first, so the pull request holds only this run's work"
        )
    remotes = (_git(root, "remote") or "").split()
    remote = "origin" if "origin" in remotes else (remotes[0] if remotes else None)
    repo = repo_of(root, remote) if remote else None
    untracked = untracked_now(root)
    if untracked is None:
        # Not guessed: without the list, a file of the person's that the agent edits would be pushed whole (#305).
        raise HandoffError("git could not list the untracked files in the checkout, so a pull request could publish one of them unasked")
    began = _began(project, resumed) if resumed else None
    ignored = began.ignored if began is not None else left_out_now(root)
    if ignored is None:
        raise HandoffError("git could not list the files it ignores in the checkout, so a pull request could publish one of them unasked")
    if began is not None:
        untracked += began.untracked or []  # git can have one by now: the agent has a shell
        # What was committed before the run was stopped is read as the rest is, also when that commit itself was written anew.
        start = _git(root, "merge-base", began.start, start) or began.start
    plan = HandoffPlan(
        project=project, root=root, base=base, remote=remote, repo=repo, start=start, git_state=_git_state(root),
        untracked=frozenset(untracked), ignored=ignored, resumed=began is not None, unnoted=bool(resumed) and began is None,
    )  # fmt: skip
    if remote is not None:
        plan.warnings, there = _base_on_remote(plan, remote)
        if began is not None and there and _is_published(plan, remote, there):
            plan.start = there  # pulled while the run was stopped: it is on the remote, and nothing of this run's
        if plan.unnoted and (not there or _git(root, "merge-base", "--is-ancestor", start, there) is None):
            plan.unread, plan.common = True, (there and _git(root, "merge-base", start, there)) or ""
            plan.warnings.append(
                "Nobody noted where this run began (0.11.1 and earlier did not), so a commit that is only on this computer can be the coding "
                f"agent's, with files that git ignored until then. Until {remote} has them all, the work stays on a local branch: look "
                "through them, and push them yourself if all of it may be published."
            )
    return plan


def _is_published(plan: HandoffPlan, remote: str, there: str) -> bool:
    """Whether the remote's base branch is at ``there`` and that commit lies between the start and the checkout's.

    ``there`` is what the remote answered (`ls-remote`). It is asked again as a push asks, without sending anything: a push
    can go to another address than a fetch, and what is not read again has to be where the push goes.
    """
    if there == plan.start or any(
        _git(plan.root, "merge-base", "--is-ancestor", first, then) is None for first, then in ((plan.start, there), (there, "HEAD"))
    ):
        return False
    said = _to_remote(plan, *_NO_HOOKS, "push", "--dry-run", "--porcelain", remote, f"{there}:refs/heads/{plan.base}", timeout=60)
    return any(line.startswith("=") for line in (said or "").splitlines())


def _began(project: Path, run_id: str) -> RunRecord | None:
    """The record of a run that goes on, when it says where the run began. The resume itself refuses one that cannot be read."""
    try:
        record = read_record(project, run_id)
    except (RecordError, ValueError):
        return None
    return record if record and record.start and record.untracked is not None else None


def write_token_exposed(client: GitHubClient | None, *, allowed: bool) -> str | None:
    """What a coding agent would reach in this job, or None when it reaches no token that can push.

    GHSA-xxrm-f8cp-6hrj. The agent's processes run as the same user as Contexer, so they can read Contexer's
    environment and the token in it (``/proc/<pid>/environ`` on Linux): taking the token out of the agent's own
    environment is not enough. So the agent does not run in a job whose token can push, unless the workflow says
    it wants that (``allowed``). Only GitHub Actions is asked. When GitHub does not say whether the token can push,
    it counts as able to: a job that builds and publishes pushes with that very token.

    Every token in the environment is asked (``CONTEXER_GITHUB_TOKEN``, ``GITHUB_TOKEN``, ``GH_TOKEN``), not only
    the one Contexer would use, which ``client`` holds: the agent's code reads them all, so a read-only token
    under the first name does not make a write token under another one safe.
    """
    if allowed or client is None or os.environ.get("GITHUB_ACTIONS") != "true":
        return None
    answers = [client.can_push()]
    others = repository_tokens()[1:]  # the first is the one ``client`` was made with (``github_token``)
    for token in others:
        if True in answers:
            break
        with GitHubClient(client.repo, token, api_url=client.api_url) as other:
            answers.append(other.can_push())
    if all(answer is False for answer in answers):
        return None
    can = "can push to the repository" if True in answers else "may be able to push to the repository (GitHub did not say it cannot)"
    which = "A token in this job's environment" if others else "This job's token"
    return (
        f"{which} {can}, and the coding agent would run in this job. Code it writes can read that token, "
        "then push, comment and edit issues and pull requests with it."
    )


def _base_on_remote(plan: HandoffPlan, remote: str) -> tuple[list[str], str]:
    """Stop when the remote answers and does not have the base branch. Otherwise what the person should know, and the
    commit the remote says the branch is at, or ''. Never taken from ``refs/remotes/``: the coding agent can write those.

    Seen on a real project: the base was a branch only that machine had. The run worked for 19 minutes, the
    push went through, and GitHub refused the pull request (422 on ``base``).

    A remote that does not answer (no network, no access) stops nothing, as when the new branch's name is
    looked for there (``_branch_taken``): the push is where that fails, with the work already committed.
    Commits on the base that the remote does not have do not stop the run either. They are said, because
    the pull request will show them beside the run's own commit.
    """
    base, ref = plan.base, f"refs/heads/{plan.base}"
    push = f"`git push -u {remote} {base}`"
    listed = _to_remote(plan, *_NO_HOOKS, "ls-remote", "--heads", remote, ref, timeout=30)
    if listed is None:
        return [
            f"Could not ask {remote} whether it has the branch {base} (no network, or no access to it), so that was not "
            f"checked. If it does not, the pull request cannot be opened: {push} puts it there."
        ], ""
    # A pattern matches the end of a name too (team/next for next), so the name is compared whole.
    there = next((parts[0] for line in listed.splitlines() if (parts := line.split()) and parts[1:] == [ref]), None)
    if there is None:
        raise HandoffError(
            f"the branch {base} is not on {remote}, so the pull request would have no base there; push it first with "
            f"{push}, or check out the branch the pull request should target"
        )
    # What this machine has and the remote does not. When the remote has moved on to commits that were never
    # fetched, the last state fetched from it is compared instead; when neither is known, nothing is said.
    known = there if _git(plan.root, "rev-parse", "--verify", "--quiet", f"{there}^{{commit}}") else f"refs/remotes/{remote}/{base}"
    ahead = _git(plan.root, "rev-list", "--count", f"{known}..HEAD")
    if ahead and ahead.isdigit() and int(ahead) > 0:
        one, first = int(ahead) == 1, f"`git push {remote} {base}` first keeps it to this run's work."
        kept = _not_meant_to_go(plan, f"{known}..HEAD")
        if kept:  # they can be the person's own, so nothing is stopped
            it, its, holds = ("it", "its name", "says it holds") if len(kept) == 1 else ("them", "their names", "say they hold")
            began = f"git did not have {it} when the run began, " if plan.resumed else ""
            first = f"Look at {drawn(_listed(kept))} there first: {began}git is told to ignore {it}, or {its} {holds} secrets, and any push of this branch publishes {it}."
        elif plan.unnoted:
            first = ""  # not "push them": see ``unread``
        return [
            f"{base} has {ahead} commit{'' if one else 's'} that {remote} does not have, so the pull request will show "
            f"{'it' if one else 'them'} beside this run's work. {first}".rstrip()
        ], there
    return [], there


def _not_meant_to_go(plan: HandoffPlan, commits: str) -> list[str]:
    """The files that ``commits`` add and that git is told to ignore, or did not have when the run began, or that hold secrets by
    their name. Named from the project."""
    log = _git_raw(plan.root, "log", "-m", "--root", "--format=", "--name-only", "-z", "--no-renames", "--diff-filter=A", commits, "--")
    added = sorted({*log.stdout.decode("utf-8", errors="replace").split("\0")} - {""}) if log is not None and log.returncode == 0 else []
    # git has them, so without `--no-index` it says of none that it is ignored
    ignored = {*_ignored(plan.root, added, "--no-index"), *among([*plan.ignored, *plan.untracked], added)}
    return [_in_project(path, plan.project.relative_to(plan.root)) for path in added if path in ignored or is_secret_file(path)]


def own_work(plan: HandoffPlan, outcome: RunOutcome) -> list[str]:
    """The files the run changed that were in the project, not in git, before it started. Named from the project (#305).

    A file the coding agent created during the run is its work, and a commit of it is the usual case. A file
    that was already there and in no commit is the person's own, unfinished or private: `git add` takes all
    of it, not the lines the run changed. Seen on a real project: 12 lines changed, 254 published. So
    ``hand_off`` does not push such a file unless the person said so, and a command asks with this list.
    Two records say which it is: the plan's list of what was untracked before any agent ran, and the run's
    first snapshot (``RunOutcome.created_files``). A resumed run plans its hand-over with the files of its
    earlier turns already there, and the snapshot knows the run made them.
    A file the run deleted, or one the repository ignores, is in no commit and is not named.
    """
    prefix = plan.project.relative_to(plan.root)
    paths = [(prefix / p).as_posix() for p in outcome.changed_files if (plan.project / p).is_file()]
    ignored = {*_ignored(plan.root, paths), *among(plan.ignored, paths)}
    return _persons_own(plan, outcome, [("", path) for path in paths if path not in ignored])


def _persons_own(plan: HandoffPlan, outcome: RunOutcome, entries: Iterable[tuple[str, str]], contract_file: str = "") -> list[str]:
    """The files among ``entries``, (new mode, path), that were there and not in git before any agent ran, named from the project.
    The contract is none of them: its approval says that it is handed over."""
    there, prefix = {fold(path) for path in plan.untracked}, plan.project.relative_to(plan.root)
    paths = {path for mode, path in entries if mode != _DELETED and fold(path) in there} - {contract_file}
    return sorted({_in_project(path, prefix) for path in paths - (_at_the_start(plan) if paths else set())} - {*outcome.created_files})


def _at_the_start(plan: HandoffPlan) -> set[str]:
    """The files of the commit the run started from. git goes on with a file it has, whatever a rule or a list says."""
    had = _git_raw(plan.root, "ls-tree", "-r", "--name-only", "-z", plan.start)
    return set(had.stdout.decode("utf-8", errors="replace").split("\0")) if had is not None and had.returncode == 0 else set()


def _left_behind(plan: HandoffPlan, diff: str, committed: list[str]) -> list[str]:
    """The untracked files of the project that the staged change is beside or names (``left_behind.py``), from the root.

    What a snapshot never holds (``left_out``: secret files, databases, ``node_modules``, Contexer's own folder,
    what an agent's tools wrote) is not named here: the run did not rest on a change to it, and each has its own note.
    """
    prefix = plan.project.relative_to(plan.root)
    top = "" if prefix.as_posix() == "." else prefix.as_posix()
    there = [path for path in untracked_now(plan.root, top) or [] if not left_out(_in_project(path, prefix))]
    kept = set(among([*plan.ignored, *plan.links], there))  # git ignored them: that this branch does not have them is no news
    return left_behind(diff, committed, [path for path in there if path not in kept], top)


def _own_work_names(named: list[str]) -> tuple[str, str, str]:
    """The files as a list for a sentence, with "was"/"were" and "it"/"them"."""
    one = len(named) == 1
    return _listed(named), "was" if one else "were", "it" if one else "them"


def _checks_need(plan: HandoffPlan) -> list[str]:
    """The files ``contexer.toml`` names for the checks that are in the project and not in git. Named from the project (#310).

    A file the repository ignores is not named: nobody commits it by mistake, and its own rule says why it is
    not there. A ``contexer.toml`` that cannot be read names nothing, and stops no hand-over.
    """
    try:
        named = config_files(load_project_config(plan.project))
    except (ProjectConfigError, OSError):
        return []
    named = [path for path in named if (plan.project / path).is_file()]
    if not named:
        return []
    prefix = plan.project.relative_to(plan.root)
    top = "" if prefix.as_posix() == "." else prefix.as_posix()
    untracked = set(untracked_now(plan.root, top) or [])
    return [path for path in named if (prefix / path).as_posix() in untracked]


def own_checks(outcome: RunOutcome, contract: Contract) -> tuple[int, int]:
    """How many of the goal's own checks passed in the state the run kept, and how many it has (#310).

    Read from the run's final result, which is the replay of the attempt whose files were kept. Only a check
    that ran in a browser and passed counts: one that could not be checked did not pass, and a model's opinion
    proves nothing. The checks of earlier contracts are not this goal's. A run that left no result for the
    contract (the app never started, the agent stopped) has passed none of the contract's checks.
    """
    final = _final(outcome)
    for held in final.contracts if final is not None else []:
        if held.contract.id == contract.id and held.verification is not None and held.verification.criteria_results:
            rows = held.verification.criteria_results
            return sum(1 for row in rows if row.verdict == "verified" and row.proven), len(rows)
    return 0, len(contract.criteria)


def nothing_passed(outcome: RunOutcome, contract: Contract) -> bool:
    """Whether the run did not succeed and none of the goal's own checks passed: a command asks before that is published."""
    return outcome.terminal != "succeeded" and own_checks(outcome, contract)[0] == 0


def _none_passed(total: int) -> str:
    """``none of this goal's 3 checks passed``."""
    return f"none of this goal's {total} checks passed" if total != 1 else "this goal's one check did not pass"


@_knows_the_project
def hand_off(
    plan: HandoffPlan,
    outcome: RunOutcome,
    contract: Contract,
    *,
    issue: int | None = None,
    client_factory: Callable[[str, str], GitHubClient] | None = None,
    screenshots: bool = False,
    own_work_allowed: bool = False,
    unproven_allowed: bool = False,
) -> Handoff | None:
    """Commit the run's changes to a new branch, push it and open a pull request. None if nothing changed.

    A pushed branch can start the repository's workflows, with its secrets, before anyone reads it. So what
    ``patch_problems`` refuses in a patch (a file under ``.github/``, a contract other than the approved one, a
    link) is committed on the local branch and not pushed, as a change that adds a secret is. The files CI runs
    (``runs_in_ci.py``) are named in the note and in the pull request.

    What is read is everything the push would add to the commit the run started from (``plan.start``): the
    commits the agent made itself, each one, and the whole index, not only the files the run recorded. The
    agent has a shell: it can `git commit` a workflow, or `git add -f` a file the run never watched.

    With ``screenshots``, one screenshot per check is pushed to a branch of its own and shown in the pull
    request. It is asked for, never the default: they show the app's data to whoever can read the repository.

    A changed file that was in the project and not in git before the run (``own_work``) is committed on the
    local branch and not pushed, unless ``own_work_allowed``: only a person at a terminal says that (#305).
    What git ignored before the run (``HandoffPlan.ignored``) is never pushed, whatever an ignore file says by now and
    whoever staged it: it is taken out of what is staged and named, and the pull request is a draft. A commit that holds
    one stays on the local branch.
    The untracked files the commit leaves behind and seems to need are named (``left_behind.py``): the checks
    were replayed in the working folder, not on a clean checkout of the commit, which is not done here.
    So are the files ``contexer.toml`` names for the checks that git does not have (``_checks_need``).

    A run in which none of the goal's own checks passed (``nothing_passed``) is committed on the local branch
    and not pushed, unless ``unproven_allowed``: a person at a terminal, a flag, or the issue flow, where the
    draft is what the issue is told about (#310). Nobody asked for a pull request of code that fails all of
    its own checks, and a push to a public repository is not taken back.
    """
    if not outcome.changed_files:
        return None
    now = _unchanged_or_fail(plan, outcome, contract)
    hooks_changed = bool(plan.git_state) and {k: v for k, v in now.items() if k != _CONFIG} != {
        k: v for k, v in plan.git_state.items() if k != _CONFIG
    }
    quiet = _NO_HOOKS if hooks_changed or os.environ.get("GITHUB_ACTIONS") == "true" else ()
    prefix = plan.project.relative_to(plan.root)
    paths = _changed_here(plan, outcome)
    contract_file = (prefix / CONTEXER_DIR / CONTRACTS_DIR / f"{contract.id}.json").as_posix()
    note = "The repository's git hooks changed during the run, so they were not run for this commit or this push. " if hooks_changed else ""
    if plan.unnoted:
        note += (
            "It is not on record what git ignored or did not have when this run began (0.11.1 and earlier did not note it). So this goes by "
            "what was so when the run was resumed: look through the branch before you merge. "
        )
    ignored = _ignored(plan.root, paths)
    if ignored:
        # Seen: `git add` stopped at such a path after the whole run, with the new branch made and half of the change staged.
        paths = [p for p in paths if p not in ignored]
        named = [_in_project(p, prefix) for p in ignored]
        listed = ", ".join(named[:5]) + (f" and {len(named) - 5} more" if len(named) > 5 else "")
        if not paths:
            raise HandoffError(f"the repository ignores every file the run changed ({listed}), so there is nothing to commit")
        note += f"Not committed: {listed} (the repository ignores {'it' if len(named) == 1 else 'them'}; `git add -f` takes a file that belongs in it). "
    if (plan.root / contract_file).is_file():
        if _git(plan.root, "check-ignore", "--quiet", contract_file) is None:
            paths.append(contract_file)
        else:
            note += f"{contract_file} is ignored by git, so the contract is not in the pull request. "
    config_file = (prefix / "contexer.toml").as_posix()
    if (plan.root / config_file).is_file() and _git(plan.root, "ls-files", "--error-unmatch", "--", config_file) is None:
        # Seen on a real project: the contract was in the pull request and the sign-in its checks need was not.
        note += (
            f"{config_file} is not in git, so a teammate or the CI gate replays these checks without the way this "
            "project starts and signs in to its app: commit it (test credentials stay in .env or in CI secrets). "
        )
    left = left_by_tools(plan.project)
    if left:
        # Seen on a real project: a browser tool of the coding agent left dumps of signed-in pages, and they were pushed.
        note += (
            f"Not committed: {', '.join(left[:3])}{f' and {len(left) - 3} more' if len(left) > 3 else ''} (what a tool wrote "
            "there, which can show what a signed-in page showed; Contexer leaves such folders out). Delete them, or add them "
            "to .gitignore. "
        )

    branch = _free_branch(plan, f"contexer/{contract.id}")
    _git_or_fail(plan.root, *quiet, "switch", "--quiet", "-c", branch)
    try:
        if paths := _known_to_git(plan.root, paths):  # without a path, `git add --all` takes everything
            _git_or_fail(plan.root, *quiet, "add", "--all", "--", *paths)
        unstaged = _unstage_secret_files(plan)
        private = _ignored_before(plan, [(mode, path) for mode, _blob, path in _staged_entries(plan.root, "HEAD") or []])
        _unstage(plan.root, private)
    except HandoffError as exc:
        raise HandoffError(f"{exc}\n{_back_to_base(plan, branch, quiet)}") from exc
    head = _git(plan.root, "rev-parse", "HEAD")
    # An agent that committed all of its work left nothing here: then its commits are the change (#357).
    if _git(plan.root, "diff", "--cached", "--quiet", "--ignore-submodules=none") is None:
        try:
            _git_or_fail(plan.root, *quiet, *_identity(plan.root), "commit", "--quiet", "-m", _commit_message(outcome, contract))
        except HandoffError as exc:  # a pre-commit hook, usually
            raise HandoffError(f"{exc}\nThe changes are staged on branch {branch}; commit and push them yourself.") from exc
    elif head == plan.start:
        raise HandoffError(f"there is nothing to commit: what the run changed is as it was before, or left out. {_back_to_base(plan, branch, quiet)}")
    # Everything below is read from the commits, and pushed by this id. A hook of the repository's can have put more into the
    # commit than was staged, or made commits of its own. The diff a run keeps is cut to size, and a lockfile alone can fill it.
    commit = _git(plan.root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}") or ""
    # Each commit since the start is pushed with the branch, so each is read: one can add what a later one removes.
    own = _own_commits(plan.root, plan.start, commit) if commit else None
    # Path by path, as publish_patch reads a patch: the same rules for what may be pushed.
    entries, staged = (own.entries, own.diff) if own is not None else (None, None)
    if own is not None and own.count > 1:  # and all of it against the start
        whole = _git_raw(plan.root, "diff", *_SCANNED, plan.start, commit, "--")
        staged = f"{_scanned(whole.stdout)}\n{own.diff}" if whole is not None and whole.returncode == 0 else None
        entries = _changes(plan.root, plan.start, commit)
    earlier = 0 if head == plan.start else int(_git(plan.root, "rev-list", "--count", f"{plan.start}..{head}", "--") or 0)
    if earlier:
        one = earlier == 1
        made = f"The agent made {earlier} commit{'' if one else 's'} of its own during the run"
        if plan.resumed:  # it can also be the person's, made while the run was stopped
            made = f"{earlier} commit{' was' if one else 's were'} made since the run began"
        note += (
            f"{made}; {'it is' if one else 'they are'} "
            f"on the branch, and what was read before the push includes {'it' if one else 'them'}. "
        )

    def put_in(paths: Iterable[str]) -> str:
        """Who put those of ``paths``, from the project, into the commits that the run did not record. '' when it recorded them all."""
        others = [path for path in dict.fromkeys(paths) if path not in outcome.changed_files]
        who = f"{'You, a' if plan.resumed else 'A'} hook of the repository's or the coding agent"
        return f"{who} put {_listed(others)} into the commit. " if others else ""

    in_history = [(mode, path) for mode, _blob, path in own.entries] if own is not None else []
    now_staged = [(mode, path) for mode, _blob, path in entries or []]
    refused = list(dict.fromkeys(patch_problems(now_staged + in_history, contract_file, _moved(plan.root, plan.start, [*(entries or []), *(own.entries if own else [])]))))
    # What a commit has is not said to be left out, a deletion the agent committed among it.
    committed = {_in_project(path, prefix): mode for mode, path in in_history + now_staged}
    outside = [path for path in outcome.outside_changes if path not in committed]
    withheld = sorted({path for path in [*(_in_project(p, prefix) for p in unstaged), *outside] if is_secret_file(path)} - committed.keys())
    if withheld:
        one = len(withheld) == 1
        note += (
            f"Not committed: {_listed(withheld)} (left out because {'its name says it holds' if one else 'their names say they hold'} secrets; if "
            f"{'it belongs' if one else 'they belong'} in the repository, commit {'it' if one else 'them'} yourself). "
        )
    note += _withheld_note([_in_project(p, prefix) for p in private], [_in_project(link, prefix) for link in plan.links])
    ci_files = runs_in_ci([(path, mode == _DELETED) for mode, path in now_staged], _reader(plan.root, base=plan.start, now=commit))
    note += _ci_note(ci_files)
    behind = _left_behind(plan, staged or "", [path for mode, path in now_staged if mode != _DELETED])
    needed = _checks_need(plan)
    behind = [p for p in behind if _in_project(p, prefix) not in needed]  # said once, with the reason that is known
    note += left_behind_note([_in_project(p, prefix) for p in behind])
    note += checks_need_note(needed)
    # Read from what the push would add, not only from what the run recorded: the agent can commit a file itself.
    mine = _persons_own(plan, outcome, now_staged + in_history, contract_file)
    # A yes covers the files that were named in the question (``own_work``), and no other.
    own_work_allowed = own_work_allowed and set(mine) <= set(own_work(plan, outcome))
    if mine and own_work_allowed:
        names, was, it = _own_work_names(mine)
        note += f"{names} {was} in the project before the run and not in git; all of {it} is in the commit, as you answered. "
    automatic = contract.approval is not None and approved_automatically(contract.approval.by)
    flaky, left_open = flaky_checks(outcome), left_open_checks(outcome)
    deleted = _deleted_secrets(now_staged, prefix)
    readings = _readings_left_open(outcome, contract)
    held = _held_back(outcome, contract, deleted, private)
    succeeded = outcome.terminal == "succeeded" and not held
    # Why a draft, said as done only once a pull request was opened (#300); until then it is what is left to do.
    why_draft: list[str] = []
    if outside:  # #227: the checks may rest on files this commit leaves out
        why_draft.append(f"{', '.join(outside[:6])} changed during the run and this commit leaves them out. ")
    if deleted:
        why_draft.append(_deletes(deleted))
    if private:
        why_draft.append(_WITHHELD)
    if held and outcome.terminal == "succeeded":
        if _review_holds(outcome):
            why_draft.append("the review has a high-severity note. ")
        elif automatic:
            why_draft.append("the checks were approved with --yes and nobody read them. ")
        if flaky:
            why_draft.append(
                f"{', '.join(flaky)} failed on the first replay and passed on the second (flaky). "
                "An intermittent bug looks the same. "
            )
        if left_open:  # #370
            why_draft.append(f"{_left_open_words(left_open)} ")
        if readings:  # #371
            why_draft.append(_NOBODY_SAID_WHICH)
    opened_note = note + "".join(f"Opened as a draft: {why}" for why in why_draft)
    note += "".join(f"Open it as a draft: {why}" for why in why_draft)

    if plan.remote is None:
        return Handoff(branch, commit, False, None, False, not succeeded, note + "The repository has no remote to push to.")
    # Every reason to keep it here is said at once: who acts on one alone would push what the others are about.
    why: list[str] = []
    if mine and not own_work_allowed:
        # Nobody chose to publish a file that was in no commit, and a push to a public repository is not taken back.
        names, was, it = _own_work_names(mine)
        why.append(
            f"{names} {was} in the project before the run and not in git, so the commit holds all of {it}, not only the lines the run changed. "
            f"{put_in(mine)}Before the next run, commit {it} yourself or add {it} to .gitignore. "
        )
    if plan.unread:
        why.append(
            f"commits from before the run was resumed are not on {plan.remote}, as far as it could be asked. They can be the coding agent's, "
            "with files that git ignored until then, and they were not read. "
        )
    # A draft is still a push. Whatever the outcome, a change that adds a secret stays on this machine.
    if staged is None or entries is None or own is None:
        why.append("the change could not be read back to scan it for secrets. ")
    # So does what ``patch_problems`` refuses, each kind for its own reason (#467).
    if refused:
        at_fault = [_in_project(path, prefix) for mode, path in now_staged + in_history if patch_problems([(mode, path)], contract_file)]
        more = f" and {len(refused) - 3} more" if len(refused) > 3 else ""
        why.append(
            f"{'; '.join(refused[:3])}{more}. {_why_refused(now_staged + in_history, contract_file)}{put_in(at_fault)}"
        )
    # By its path, from git's own list: the scan below reads lines, and a binary, a UTF-16 or an empty file has none.
    secret = _secret_paths(now_staged + in_history)
    if secret:
        named, one = [_in_project(p, prefix) for p in secret], len(secret) == 1
        why.append(f"a commit on the branch holds {_listed(named)}, and {'its name says it holds' if one else 'their names say they hold'} secrets. {put_in(named)}")
    kept_back = [path for path in _ignored_before(plan, in_history) if path not in secret]
    if kept_back:
        named = [f"{_in_project(p, prefix)} (in commit {own.holding.get(p, commit)[:8] if own else commit[:8]})" for p in kept_back]
        why.append(f"{_why_apart(kept_back, 'it' if len(named) == 1 else 'them', _listed(named))}{', or the run made a link to where it is' if plan.links else ''}. ")
    leaked = [n for n in prescan(staged or "") if n.category == "security" and n.severity == "high"]
    if leaked:
        # Once each: a line that a commit of the agent's added and that is still there is found in both readings.
        places = dict.fromkeys(f"{_in_project(n.file, prefix)}:{n.line}" if n.line else _in_project(n.file, prefix) for n in leaked)
        why.append(
            f"the change adds what looks like a secret ({_listed(list(places), 3)}); revoke it if it is real. "
            f"{put_in(_in_project(n.file, prefix) for n in leaked)}"
        )
    if why:
        return Handoff(
            branch, commit, False, None, False, True,
            note + f"Not pushed: {'Also: '.join(why)}Nothing left this computer: the work is committed on the local branch {branch}. "
            "If all of it may be published, push the branch yourself. If not:", remote_fix=_without_it(plan, branch),
        )  # fmt: skip
    if nothing_passed(outcome, contract) and not unproven_allowed:
        # Seen on a real project: --pr --yes opened a draft on a public repository for code that failed all three of its checks.
        said = f"Not pushed: {_none_passed(own_checks(outcome, contract)[1])}. The work is committed on the local branch {branch}."
        how = f"`git push -u {plan.remote} {branch}` and open the pull request yourself, or run again."
        if not _REMOTE_NAME.fullmatch(plan.remote):  # the command is given as it is to be typed, so every name in it is checked
            said, how = f"{said} Push the branch and open the pull request yourself, or run again.", ""
        return Handoff(branch, commit, False, None, False, True, note + said, remote_fix=how)
    # By its id, and no tag with it (`push.followTags`): this commit was read, and the branch can be moved in the meantime. git
    # then sets no upstream, so that is done here.
    pushed = _to_remote(plan, *quiet, "push", "--quiet", "--no-follow-tags", plan.remote, f"{commit}:refs/heads/{branch}", timeout=180)
    if pushed is not None:
        for name, value in (("remote", plan.remote), ("merge", f"refs/heads/{branch}")):
            _git(plan.root, "config", f"branch.{branch}.{name}", value)
    if pushed is None:
        return Handoff(
            branch, commit, False, None, False, not succeeded,
            note + f"`git push {plan.remote} {branch}` failed; push the branch yourself.",
        )
    if plan.repo is None:
        return Handoff(branch, commit, True, None, False, not succeeded, note + f"Pushed to {plan.remote}; open a merge request there.")

    def written(shown: Screenshots | None = None) -> tuple[str, str]:
        text = pull_request_body(
            outcome, contract, issue=issue, intent=_intent(plan.project, outcome), screenshots=shown, ci_files=ci_files,
            left_behind=[_in_project(p, prefix) for p in behind], checks_need=needed, deleted=deleted,
        )  # fmt: skip
        return _pull_title(outcome, contract), text

    token = github_token()
    if token is None:
        kept = _keep_text(plan, outcome, *written())
        return Handoff(
            branch, commit, True, _compare(plan.repo, plan.base, branch), False, not succeeded,
            note + f"No GitHub token (GITHUB_TOKEN or `gh auth login`); open the pull request from the link.{kept}",
        )  # fmt: skip
    factory = client_factory or (lambda repo, tok: GitHubClient(repo, tok))
    client = factory(plan.repo, token)
    try:
        # A renamed repository: git followed the redirect on the push. The request, the link and the screenshots' links use the name it has now.
        repo = client.resolve()
        fix = _renamed(plan, client.renamed_from, repo) if client.renamed_from else ""
        compare = _compare(repo, plan.base, branch)
        # Only here: the change passed the secret scan and is on the remote, and a pull request can show them.
        shown: Screenshots | None = None
        later = ""
        if screenshots:
            shots = check_screenshots(outcome.final, contract.id, outcome.run_dir)
            pushed_to = f"contexer-evidence/{contract.id}-{commit[:8]}"
            if not shots:
                later += "No screenshots were pushed: the run kept none in its folder. "
            elif _push_screenshots(plan, shots, pushed_to, contract.id):
                shown = Screenshots(repo, pushed_to, shots)
            else:
                later += f"The screenshots could not be pushed to {plan.remote}, so the pull request has none. "
        title, body = written(shown)
        try:
            pull = client.open_pull(title=title, head=branch, base=plan.base, body=body, draft=not succeeded)
        except GitHubError as exc:
            left = f" The screenshots are on the branch {shown.branch} of {plan.remote}; delete it if they should not stay there." if shown else ""
            failed = f"Opening the pull request failed: {exc}.{_keep_text(plan, outcome, title, body)}{left}"
            return Handoff(branch, commit, True, compare, False, not succeeded, note + later + failed, remote_fix=fix)
    finally:
        client.close()
    is_draft = bool(pull.get("draft", not succeeded))
    return Handoff(branch, commit, True, str(pull.get("html_url") or compare), True, is_draft, opened_note + later, remote_fix=fix)


def _compare(repo: str, base: str, branch: str) -> str:
    """The page that opens a pull request for ``branch``."""
    return f"https://github.com/{repo}/compare/{base}...{branch}?expand=1"


_REMOTE_NAME = re.compile(r"[A-Za-z0-9_.-]+")


def _without_it(plan: HandoffPlan, branch: str) -> str:
    """How to push the branch without what a note names. A commit on top that takes it out would still send it, so all since the
    start becomes one commit. No command holds a file's name: an agent may have chosen it."""
    if plan.unread and not plan.common:
        return f"`git fetch {plan.remote}` and `git log --stat` show which commits it does not have." if _REMOTE_NAME.fullmatch(plan.remote or "") else ""
    start, since = (plan.common, f"that {plan.remote} does not have") if plan.unread else (plan.start, "since the run began")
    push = f"`git push -u {plan.remote} {branch}`" if _REMOTE_NAME.fullmatch(plan.remote or "") else "push the branch"
    return (
        f"`git reset --soft {start}` makes one change of every commit {since} (`git status` lists it). Take each file {'that may not go' if plan.unread else 'named here'} out of it with "
        "`git restore --staged` and its name, or change the line and `git add` the file. Then `git commit -C ORIG_HEAD`, and when "
        f"`git show` has none of it any more, {push}."
    )


def _renamed(plan: HandoffPlan, old: str, new: str) -> str:
    """That the remote has the repository's old name, with the command that gives it the new one (#300).

    Both names passed ``api._REPO_NAME`` (the old one is the one GitHub answered for) and the remote's name is
    checked here, so the command is given as it is to be typed. The address is written again from the name:
    the one the remote has can hold a password.
    """
    said = f"The remote {plan.remote or ''} still has the repository's old name ({old}); GitHub now calls it {new}."
    if not plan.remote or not _REMOTE_NAME.fullmatch(plan.remote) or not _REMOTE_NAME.fullmatch(old.replace("/", "")):
        return _plain(said)
    has = _git(plan.root, "remote", "get-url", plan.remote) or ""
    server = _server()
    host = server.split("://", 1)[-1]
    url = f"git@{host}:{new}.git" if has.startswith(("git@", "ssh://")) else f"{server}/{new}.git"
    if not re.fullmatch(r"[A-Za-z0-9_.:/@-]+", url):  # GITHUB_SERVER_URL is the environment's word
        return _plain(said)
    return f"{said} `git remote set-url {plan.remote} {url}` gives it the new one."


def _keep_text(plan: HandoffPlan, outcome: RunOutcome, title: str, body: str) -> str:
    """Write the pull request's title and text to ``pull-request.md`` in the run folder, and say where (#300).

    Seen on a real project: opening failed after a run of many minutes and the evidence table had to be written
    again by hand. The text is the one that was built for GitHub, after the secret scan of the change, and it
    stays on this machine beside ``result.json``, which holds the same evidence.
    """
    if not outcome.run_dir or not Path(outcome.run_dir).is_dir():
        return ""
    file = Path(outcome.run_dir) / PULL_REQUEST_FILE
    try:
        write_whole(file, f"# {title}\n\n{body}")
    except OSError:
        return " Its text could not be kept in the run folder."
    try:
        where = file.resolve().relative_to(plan.project.resolve()).as_posix()
    except ValueError:
        where = f"{PULL_REQUEST_FILE} in the run folder"
    return f" Its title and text are in {where}: the first line is the title, the rest is the description."


def _ignored(root: Path, paths: list[str], *how: str) -> list[str]:
    """Which of ``paths`` the repository ignores. `git add` refuses such a path, and stops there.

    The rules of the whole repository are asked: its ``.gitignore`` files at every level and its
    ``.git/info/exclude``. A file that is in git already is never one of them, whatever a rule says, but with ``--no-index``.
    """
    if not paths:
        return []
    asked = _git_raw(root, "check-ignore", *how, "--stdin", "-z", data="\0".join(paths).encode("utf-8", errors="surrogateescape"))
    if asked is None or asked.returncode != 0:  # 1 when it ignores none of them
        return []
    found = set(asked.stdout.decode("utf-8", errors="surrogateescape").split("\0"))
    return [path for path in paths if path in found]


def _known_to_git(root: Path, paths: list[str], index: Path | None = None) -> list[str]:
    """``paths`` without those that are neither in the folder nor in the index. `git add` refuses such a path, and stops there.

    The old name of a file the agent moved with `git mv`, and one it deleted with `git rm` (#357): that it is gone is staged already.
    """
    gone = [path for path in paths if not os.path.lexists(root / path)]
    if not gone:
        return paths
    data = _raw_or_fail(root, "ls-files", "-z", "--", *(f":(top,literal){path}" for path in gone), index=index)
    known = set(data.decode("utf-8", errors="surrogateescape").split("\0"))
    return [path for path in paths if path not in gone or path in known]


def _unstage_secret_files(plan: HandoffPlan) -> list[str]:
    """Take the files that hold secrets (``secretfiles.py``) out of what is staged, and return them.

    The run's snapshots hold none, so ``changed_files`` names none. The agent has a shell, and `git add -A` in it
    stages them for the commit that takes the whole index. The files stay as they are on disk, and a file
    that is in git keeps the content it has there. One in a commit of the agent's own is for the scan before the push.
    """
    secret = [path for _mode, _blob, path in _staged_entries(plan.root, "HEAD") or [] if is_secret_file(path)]
    _unstage(plan.root, secret)
    return secret


def _unstage(root: Path, paths: Sequence[str], commit: str = "HEAD", index: Path | None = None) -> None:
    """Put ``paths`` in the index back to what ``commit`` has of them, or to nothing. The files on disk stay as they are.

    Entry by entry: `git reset` compares every path with every entry (8 seconds for 8,000 files, 0.3 this way).
    """
    if paths:
        names = {path.encode("utf-8", errors="surrogateescape") for path in paths}
        _raw_or_fail(root, "update-index", "--force-remove", "-z", "--stdin", data=b"\0".join(names), index=index)
        has = _raw_or_fail(root, "ls-tree", "-r", "-z", "--full-tree", commit, index=index).split(b"\0")
        back = b"\0".join(entry for entry in has if entry.partition(b"\t")[2] in names)
        _raw_or_fail(root, "update-index", "-z", "--index-info", data=back, index=index)


def _changed_here(plan: HandoffPlan, outcome: RunOutcome) -> list[str]:
    """The files the run changed, from the root, without those that a link it made hides (``HandoffPlan.links``, noted here).

    `git add` of `src/a.ts` would take the file of that name in the folder that `src` leads to now.
    """
    prefix = plan.project.relative_to(plan.root)
    plan.links = [f"{(prefix / path).as_posix()}/" for path in outcome.outside_changes if is_junction(plan.project / path)]
    paths = [(prefix / path).as_posix() for path in outcome.changed_files]
    hidden = among(plan.links, paths)
    here = [path for path in paths if path not in hidden]
    if paths and not here:
        raise HandoffError(f"every file the run changed is behind {_listed(plan.links)}, a link to another folder that it made, so there is nothing to commit")
    return here


def _ignored_before(plan: HandoffPlan, entries: Iterable[tuple[str, str]]) -> list[str]:
    """The files among ``entries``, (new mode, path), that git ignored before any agent ran (``HandoffPlan.ignored``), or that are
    behind a link the run made.

    Never one that the commit the run started from has.
    """
    paths = sorted({path for mode, path in entries if mode != _DELETED})
    beside = {folder for path in paths if not plan.root.joinpath(path).is_relative_to(plan.project) for folder in Path(path).parents}
    # The run names the links in the project; what is beside it, in the same repository, no snapshot looks at.
    plan.links = sorted({*plan.links, *(f"{folder.as_posix()}/" for folder in beside if is_junction(plan.root / folder))})
    behind, found = among(plan.links, paths), among([*plan.ignored, *plan.links], paths)
    known = _at_the_start(plan) if found else set[str]()
    return [path for path in found if path in behind or path not in known]


def _why_apart(paths: Sequence[str], it: str, named: str = "") -> str:
    """Why ``paths`` are not handed over (``HandoffPlan.ignored``). Another repository is a folder, so it is no word for `seed.csv`."""
    return f"git ignored {named or it} when the run began" + (f", or another repository in this one holds {it}" if any("/" in path for path in paths) else "")


def _withheld_note(paths: Sequence[str], links: Sequence[str] = ()) -> str:
    """The sentence for the hand-over's note. Empty when nothing was held back."""
    it, belongs = ("it", "it belongs") if len(paths) == 1 else ("them", "they belong")
    why = _why_apart(paths, it) + (f", or {_listed(links)} is a link to another folder that the run made" if links else "")
    return f"Not committed: {_listed(paths)} ({why}; if {belongs} in the repository, commit {it} yourself). " if paths else ""


_WITHHELD = "the run would have published files that git ignored when it began. "


def _back_to_base(plan: HandoffPlan, branch: str, quiet: tuple[str, ...]) -> str:
    """Undo the start of a hand-over that stopped before its commit. A sentence that says where the checkout is.

    Seen: `git add` failed after the branch was made, and the checkout was left on ``contexer/<id>`` with
    half of the change staged. The index goes back to the last commit (nothing was staged when the run
    began: ``plan_handoff``), then the checkout to the base branch, and the new branch, which holds nothing,
    is deleted. The files themselves are not touched.
    """
    _git(plan.root, "reset", "--quiet")
    if _git(plan.root, *quiet, "switch", "--quiet", plan.base) is None:
        return f"Nothing was committed. The checkout is on the new branch {branch}: `git switch {plan.base}` goes back."
    _git(plan.root, "branch", "--quiet", "-d", branch)
    return f"Nothing was committed, and the checkout is back on {plan.base}; the files are as the run left them."


def left_by_tools(project: Path) -> list[str]:
    """The folders in ``project`` that hold what a coding agent's tools wrote (``TOOL_LEFTOVERS``) and git would take.

    A run never records those folders, so a hand-over never commits them; this is how a person hears they are
    there. A folder the project's own ``.gitignore`` covers is not named: the next `git add` leaves it out too.
    """
    inside = [f":(glob)**/{folder}/**" for folder in TOOL_LEFTOVERS]
    listed = _git(project, "ls-files", "--others", "--exclude-standard", "-z", "--", *inside, timeout=60)
    found: set[str] = set()
    for path in (listed or "").split("\0"):
        parts = path.split("/")
        at = next((i for i, part in enumerate(parts[:-1]) if part in TOOL_LEFTOVERS), None)
        if at is not None:
            found.add("/".join(parts[: at + 1]) + "/")
    return sorted(found)


def _unchanged_or_fail(plan: HandoffPlan, outcome: RunOutcome, contract: Contract) -> dict[str, str]:
    """Stop when the contract or the repository's git settings changed during the run. The git state as it is now."""
    if outcome.approved_hash and contract.content_hash() != outcome.approved_hash:
        # The run proved the checks it remembers. A contract file that now says something else was written
        # after they were approved, by something other than an approval: it is not committed as "approved".
        raise HandoffError(
            f"the contract {contract.id} changed after its checks were approved in this run, so nothing was committed. "
            f"Look at {CONTEXER_DIR}/{CONTRACTS_DIR}/{contract.id}.json, approve it again if the change is yours, and hand the work off yourself."
        )
    # The coding agent ran in this checkout with a shell. What it could have left for git to run is looked at before
    # git is asked to do anything: a changed setting stops the hand-off, a changed hook is not run.
    now = _git_state(plan.root)
    if plan.git_state and now.get(_CONFIG) != plan.git_state.get(_CONFIG):
        raise HandoffError(
            "the repository's git settings (.git/config) changed while the agent worked, so nothing was committed: a setting "
            "there can name a program for git to run. Look at the file, put it right, and hand the work off yourself."
        )
    return now


# -- a build with no write token: the change leaves as a patch, another job pushes it -----------------

# A patch larger than this is not published. A lockfile is well under it; a change this large is read by nobody.
MAX_PATCH_BYTES = 5_000_000
# What a published change may hold: files, and files that can be run. A deletion has no mode. Not a
# symbolic link (120000) and not a submodule (160000): each makes a path mean something other than its content.
_DELETED = "000000"
_FILE_MODES = frozenset({"100644", "100755", _DELETED})
# The index refuses the names Windows and macOS read as ``.git``, whatever system applies the patch.
_STRICT_NAMES = ("-c", "core.protectNTFS=true", "-c", "core.protectHFS=true")
# A .gitmodules can have git leave a submodule out of what it says changed, and the change can bring that file itself.
_EACH = "--ignore-submodules=none"
_LISTED = ("--raw", "-z", "--no-renames", "--no-abbrev", _EACH)  # a change, path by path, for ``_raw_entries``


@_knows_the_project
def make_patch(plan: HandoffPlan, outcome: RunOutcome, contract: Contract) -> bytes | None:
    """The run's change as a patch: the files the run changed and the approved contract. None if nothing changed.

    For a job that holds no token to push with (the issue workflow's first job). The checkout's own index and
    branch are left as they are: the files are staged in an index of their own. What git ignored before the run is
    left out and is in ``plan.withheld`` then, for the job that publishes to name.
    """
    if not outcome.changed_files:
        return None
    _unchanged_or_fail(plan, outcome, contract)
    prefix = plan.project.relative_to(plan.root)
    paths = _changed_here(plan, outcome)
    ignored = _ignored(plan.root, paths)
    paths = [p for p in paths if p not in ignored and not is_secret_file(p)]
    if not paths:  # the repository ignores everything the run changed
        return None
    contract_file = (prefix / CONTEXER_DIR / CONTRACTS_DIR / f"{contract.id}.json").as_posix()
    if (plan.root / contract_file).is_file() and _git(plan.root, "check-ignore", "--quiet", contract_file) is None:
        paths.append(contract_file)
    with tempfile.TemporaryDirectory() as scratch:
        index = Path(scratch) / "index"
        _raw_or_fail(plan.root, "read-tree", "HEAD", index=index)
        if paths := _known_to_git(plan.root, paths, index=index):
            _raw_or_fail(plan.root, "add", "--all", "--", *paths, index=index)
        # HEAD holds what the agent committed itself. A secret file there is as it was before the run in the patch,
        # which a workflow uploads: left out by its path, like one that was not committed.
        def staged() -> list[tuple[str, str]]:
            raw = _raw_or_fail(plan.root, "diff-index", "--cached", *_LISTED, plan.start, "--", index=index)
            return [(mode, path) for mode, _blob, path in _raw_entries(raw)]

        private = _ignored_before(plan, staged())
        _unstage(plan.root, [*_secret_paths(staged()), *private], plan.start, index)
        plan.withheld = [_in_project(path, prefix) for path in private]
        if private and _ignored_before(plan, staged()):  # a name that is no text cannot be told to git
            raise HandoffError(f"{_listed(plan.withheld)}: git ignored this when the run began and it could not be left out, so nothing was handed over")
        mine = _persons_own(plan, outcome, staged(), contract_file)
        if mine:
            # Nobody is there to ask in a workflow, and the other job publishes what this one hands it (#305).
            names, was, it = _own_work_names(mine)
            raise HandoffError(
                f"{names} {was} in the checkout before the run and not in git, and the run changed or committed {it}: a pull request would "
                f"publish all of {it}, so nothing was handed over. Commit {it} or add {it} to .gitignore, then run again."
            )
        # Against the commit the run started from, which is what the other job checks out: a patch against HEAD
        # would not apply there once the agent has committed something itself. That job reads all of it.
        patch = _raw_or_fail(
            plan.root, "diff", "--cached", "--binary", "--full-index", "--no-renames", "--no-ext-diff", "--no-textconv",
            "--no-color", _EACH, plan.start, "--", index=index,
        )  # fmt: skip
    return patch or None


def _secret_paths(entries: list[tuple[str, str]]) -> list[str]:
    """The files among ``entries``, (new mode, path), that are added or changed and hold secrets by their name."""
    return list(dict.fromkeys(path for mode, path in entries if mode != _DELETED and is_secret_file(path)))


def _deleted_secrets(entries: list[tuple[str, str]], prefix: Path) -> list[str]:
    """The files among ``entries``, (new mode, path), that are deleted and hold secrets by their name, from the project's folder."""
    return list(dict.fromkeys(_in_project(path, prefix) for mode, path in entries if mode == _DELETED and is_secret_file(path)))


def _deletes(deleted: Sequence[str]) -> str:
    """Why a branch that deletes them is a draft. It is read in an issue's comment too, and a name in a repository can hold anything."""
    return f"the branch deletes {_plain(_listed([_code(path)[:200] for path in deleted]))}, which {'holds secrets by its name' if len(deleted) == 1 else 'hold secrets by their names'}. "


def _held_back(outcome: RunOutcome, contract: Contract, deleted: Sequence[str], withheld: Sequence[str]) -> bool:
    """Whether the pull request of a run whose checks passed is a draft all the same, for a person to look at first.

    Asked by ``hand_off`` and by ``publish_patch``: a reason that only one of them knew made a ready pull request in the other (#393).
    """
    return (
        _review_holds(outcome)
        or (contract.approval is not None and approved_automatically(contract.approval.by))
        or bool(flaky_checks(outcome) or left_open_checks(outcome) or _readings_left_open(outcome, contract))
        or bool(outcome.outside_changes or deleted or withheld)
    )


_LINK, _SUBMODULE = "120000", "160000"
_WHY_REFUSED = {
    "workflow": "A pushed workflow runs with the repository's secrets. ",
    "contract": "The contracts are what later pull requests are held to. ",
    "link": "A symbolic link points to something the run did not show. ",
    "submodule": "A submodule's commit holds code the run did not show. ",
}


def _kind_refused(mode: str, path: str, contract_file: str) -> str:
    """Which of ``_WHY_REFUSED`` a changed path is; '' for what may be pushed, as far as its name goes."""
    parts = [part.casefold() for part in path.split("/")]
    if parts[0] == ".github":
        return "workflow"
    if path != contract_file and any(pair == (CONTEXER_DIR, CONTRACTS_DIR) for pair in zip(parts, parts[1:], strict=False)):
        return "contract"
    return {_LINK: "link", _SUBMODULE: "submodule"}.get(mode, "")


def _why_refused(entries: list[tuple[str, str]], contract_file: str) -> str:
    """Why the kinds of change among ``entries`` are refused, each reason once. '' for a name that is at fault by itself."""
    kinds = {_kind_refused(mode, path, contract_file) for mode, path in entries}
    return "".join(why for kind, why in _WHY_REFUSED.items() if kind in kinds)


def _moved(root: Path, start: str, entries: list[tuple[str, str, str]]) -> dict[str, str]:
    """What to say of each submodule among ``entries`` (new mode, new id, path; the whole change first): the commits it went between."""
    said: dict[str, str] = {}
    for mode, commit, path in entries:
        if mode == _SUBMODULE and path not in said:
            was = (_git(root, "ls-tree", "--full-tree", start, "--", path) or "").split()
            there = was[2][:12] if was[:1] == [_SUBMODULE] else ""
            said[path] = f"moved from commit {there} to {commit[:12]}" if there else f"added at commit {commit[:12]}"
    return said


def patch_problems(entries: list[tuple[str, str]], contract_file: str, moved: Mapping[str, str] | None = None) -> list[str]:
    """Why a change may not be published, one sentence per entry at fault. ``entries`` are (new mode, path).

    Nothing under ``.github/``: a workflow there runs with the repository's secrets. No contract except the
    approved one, added, changed or deleted: the contracts are what later pull requests are held to. Only files.
    ``moved``: what to say of a submodule (``_moved``).
    """
    problems: list[str] = []
    for mode, path in entries:
        parts =[part.casefold() for part in path.split("/")]
        shown = _code(path)[:200]
        kind = _kind_refused(mode, path, contract_file)
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in path) or "\\" in path:
            problems.append(f"a file name has a control character or a backslash ({shown})")
        elif ".git" in parts or ".." in parts:
            problems.append(f"{shown} is not a path inside the repository's files")
        elif kind == "workflow":
            problems.append(f"{shown} is under .github/")
        elif kind == "contract":
            problems.append(f"{shown} is a contract other than the approved one")
        elif kind == "link":
            problems.append(f"{shown} is a symbolic link")
        elif kind == "submodule":
            problems.append(f"{shown} is a submodule{f', {moved[path]}' if moved and path in moved else ''}")
        elif mode not in _FILE_MODES:
            problems.append(f"{shown} is no file (mode {_code(mode)})")
    return problems


@_knows_the_project
def publish_patch(
    plan: HandoffPlan,
    patch: bytes,
    outcome: RunOutcome,
    contract: Contract,
    *,
    approved_by: str,
    issue: int | None = None,
    intent: IntentSpec | None = None,
    client_factory: Callable[[str, str], GitHubClient] | None = None,
    withheld: Sequence[str] = (),
) -> Handoff:
    """Commit a patch that another job made, push it and open the pull request.

    The patch and ``outcome`` come from a job in which a coding agent had a shell, so neither is believed.
    ``contract`` and ``approved_by`` are what this job read on the issue itself. The patch is applied to an
    index of its own and the commit is made from that index: no file of it is written to the checkout, and
    nothing of the project is run. What it would commit is then read back from the index (not from the
    patch's text) and refused when ``patch_problems`` finds anything, when the contract in it is not the one
    approved on the issue, or when the secret scan finds a secret. What ``outcome`` says about the checks is
    shown as it was reported; this job cannot replay them. So is ``withheld``, what the other job left out of the
    patch because git ignored it before the run: it is named, and the pull request is a draft.
    """
    if len(patch) > MAX_PATCH_BYTES:
        raise HandoffError(f"the change is {len(patch):,} bytes as a patch, over the {MAX_PATCH_BYTES:,} this job publishes; nothing was pushed")
    if plan.remote is None or plan.repo is None:
        raise HandoffError("the checkout has no GitHub remote to push to")
    prefix = plan.project.relative_to(plan.root)
    contract_file = (prefix / CONTEXER_DIR / CONTRACTS_DIR / f"{contract.id}.json").as_posix()
    shown = contract.model_copy(update={"approval": None})
    with tempfile.TemporaryDirectory() as scratch:
        index = Path(scratch) / "index"
        _raw_or_fail(plan.root, "read-tree", "HEAD", index=index)
        applied = _git_raw(plan.root, *_STRICT_NAMES, "apply", "--cached", "--whitespace=nowarn", "-", data=patch, index=index)
        if applied is None or applied.returncode != 0:
            said = masked_first(applied.stderr.decode("utf-8", errors="replace").strip())[-400:] if applied is not None else "git could not be run"
            raise HandoffError(f"the change does not apply to {plan.base} as this job checked it out, so nothing was pushed: {said}")
        raw = _raw_or_fail(plan.root, "diff-index", "--cached", *_LISTED, "HEAD", index=index)
        entries = _raw_entries(raw)
        if not entries:
            raise HandoffError("the change is empty once applied; nothing was pushed")
        paths = [(mode, path) for mode, _blob, path in entries]
        problems = patch_problems(paths, contract_file, _moved(plan.root, "HEAD", entries))
        reasons = _why_refused(paths, contract_file)
        problems += [f"{_code(path)[:200]} holds secrets by its name" for path in _secret_paths(paths)]
        for _mode, blob, path in entries:
            if path == contract_file and not problems:
                held = _approved_contract(plan.root, blob)
                if held is None or held.content_hash() != contract.content_hash():
                    problems.append(f"{_code(path)} does not hold the checks that were approved on the issue")
                elif held.approval is None or held.approval.by != approved_by or held.approval.sha256 != contract.content_hash():
                    problems.append(f"{_code(path)} does not record the approval that was given on the issue")
                else:
                    shown = held
        if problems:
            more = f" and {len(problems) - 3} more" if len(problems) > 3 else ""
            raise HandoffError(f"the change was not pushed: {'; '.join(problems[:3])}{more}{f'. {reasons}' if reasons else ''}".rstrip(". "))
        staged = _raw_or_fail(plan.root, "diff-index", "--cached", "-p", *_SCANNED, "HEAD", index=index)
        leaked = [n for n in prescan(_scanned(staged)) if n.category == "security" and n.severity == "high"]
        if leaked:
            where = ", ".join(f"{_in_project(n.file, prefix)}:{n.line}" if n.line else _in_project(n.file, prefix) for n in leaked[:3])
            raise HandoffError(
                f"the change was not pushed: it adds what looks like a secret ({where}). Revoke it if it is real; the change is in "
                "this workflow run's artifact for whoever takes it from here."
            )
        ci_files = runs_in_ci([(path, mode == _DELETED) for mode, _blob, path in entries], _reader(plan.root, index))
        # For the issue's comment, beside the pull request.
        ci_note = _withheld_note([path[:200] for path in withheld]) + _ci_note(ci_files)
        tree = _raw_or_fail(plan.root, "write-tree", index=index).decode().strip()

    # Text for a commit message: the run's id is the other job's word, and a line break in it would add a trailer.
    # So is its run folder: no file is read from a path the other job chose (``_final``), and none is written there.
    run_id = outcome.run_id if re.fullmatch(r"[\w.-]{1,80}", outcome.run_id) else "unknown"
    outcome = outcome.model_copy(update={"run_id": run_id, "run_dir": ""})
    who = ("-c", f"user.name={_BOT[0]}", "-c", f"user.email={_BOT[1]}")
    message = _commit_message(outcome, shown)
    commit = _raw_or_fail(plan.root, *who, "commit-tree", "--no-gpg-sign", "-p", "HEAD", "-m", message, tree).decode().strip()
    readings = _readings_left_open(outcome, shown)
    deleted = _deleted_secrets(paths, prefix)
    succeeded = outcome.terminal == "succeeded" and not _held_back(outcome, shown, deleted, withheld)
    branch = _free_branch(plan, f"contexer/{contract.id}")
    # Pushed by its id: no local branch, no checkout, and no hook of the repository.
    ref = f"{commit}:refs/heads/{branch}"
    if _to_remote(plan, *_NO_HOOKS, "push", "--quiet", plan.remote, ref, timeout=180) is None:
        raise HandoffError(f"`git push {plan.remote} {branch}` failed, so there is no pull request")
    token = github_token()
    if token is None:
        no_token = "No GitHub token; open the pull request from the link."
        return Handoff(branch, commit, True, _compare(plan.repo, plan.base, branch), False, not succeeded, ci_note + no_token)
    factory = client_factory or (lambda repo, tok: GitHubClient(repo, tok))
    client = factory(plan.repo, token)
    compare = _compare(client.resolve(), plan.base, branch)  # the name the repository has now (#300)
    try:
        pull = client.open_pull(
            title=_pull_title(outcome, shown),
            head=branch,
            base=plan.base,
            body=pull_request_body(outcome, shown, issue=issue, intent=intent, ci_files=ci_files, deleted=deleted),
            draft=not succeeded,
        )
    except GitHubError as exc:
        failed = f"Opening the pull request failed: {exc}"
        return Handoff(branch, commit, True, compare, False, not succeeded, ci_note + failed)
    finally:
        client.close()
    url = str(pull.get("html_url") or compare)
    why_draft = f"Opened as a draft: {_NOBODY_SAID_WHICH}" if readings and outcome.terminal == "succeeded" else ""
    why_draft += f"Opened as a draft: {_deletes(deleted)}" if deleted else ""
    why_draft += f"Opened as a draft: {_WITHHELD}" if withheld else ""
    return Handoff(branch, commit, True, url, True, bool(pull.get("draft", not succeeded)), ci_note + why_draft)


def _raw_entries(raw: bytes) -> list[tuple[str, str, str]]:
    """``git diff-index --raw -z`` as (new mode, new blob, path), one per changed path."""
    fields = raw.decode("utf-8", errors="surrogateescape").split("\0")
    entries: list[tuple[str, str, str]] = []
    for meta, path in zip(fields[0::2], fields[1::2], strict=False):
        parts = meta.lstrip(":").split()  # old mode, new mode, old blob, new blob, status
        if len(parts) >= 5:
            entries.append((parts[1], parts[3], path.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="replace")))
    return entries


def _changes(root: Path, start: str, commit: str) -> list[tuple[str, str, str]] | None:
    """What ``commit`` changes against ``start``, as ``_raw_entries``. None if git could not say."""
    raw = _git_raw(root, "diff-tree", "-r", *_LISTED, start, commit, "--")
    return _raw_entries(raw.stdout) if raw is not None and raw.returncode == 0 else None


def _staged_entries(root: Path, start: str) -> list[tuple[str, str, str]] | None:
    """What the checkout's whole index changes against the commit ``start``, as ``_raw_entries``. None if git could not say."""
    raw = _git_raw(root, "diff-index", "--cached", *_LISTED, start, "--")
    return _raw_entries(raw.stdout) if raw is not None and raw.returncode == 0 else None


# `--text`: whether a file is shown is not for a .gitattributes to say, which the change can bring itself, nor for a NUL in it.
# A real binary file costs the scan as much as text of its size: up to 2 s per MB on a busy computer.
_SCANNED = ("--text", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", _EACH)


def _scanned(raw: bytes) -> str:
    """A diff as the secret scan reads it. Without the NULs, UTF-16 reads like any other text."""
    return raw.decode("utf-8", errors="replace").replace("\0", "")


@dataclass
class _OwnCommits:
    """The commits a push sends that the run did not start from: Contexer's, and what the coding agent or a hook made."""

    count: int = 0
    entries: list[tuple[str, str, str]] = field(default_factory=list)  # every path any of them changes, as ``_raw_entries``
    diff: str = ""  # what each of them changes, for the secret scan
    holding: dict[str, str] = field(default_factory=dict)  # a file any of them has -> the first that has it


def _own_commits(root: Path, start: str, commit: str) -> _OwnCommits | None:
    """What the commits from ``start`` to ``commit`` change, each against its parents. None if git could not say.

    The difference between the two does not show a file that one commit adds and a later one
    removes, and the push sends both commits. A merge is read against each of its parents.
    """
    listed = _git(root, "rev-list", f"{start}..{commit}", "--", timeout=60)
    if listed is None:
        return None
    found = _OwnCommits(count=len(listed.split()))
    for one in listed.split():
        raw = _git_raw(root, "diff-tree", "-r", "-m", "--root", "--no-commit-id", *_LISTED, one, "--")
        if raw is None or raw.returncode != 0:
            return None
        changed = _raw_entries(raw.stdout)
        found.entries += changed
        found.holding |= {path: one for mode, _blob, path in changed if mode != _DELETED}  # the newest commit comes first
    if found.count:
        # `-m` shows a merge the way `log.diffMerges` says, which can be not at all.
        log = _git_raw(root, "-c", "log.diffMerges=separate", "log", "-p", "-m", "--root", "--format=", *_SCANNED, f"{start}..{commit}", "--")
        if log is None or log.returncode != 0:
            return None
        found.diff = _scanned(log.stdout)
    return found


def _reader(root: Path, index: Path | None = None, base: str = "HEAD", now: str = ":0") -> Callable[[str, bool], bytes | None]:
    """Reads a file as ``base`` has it (``after`` False) or as ``now``, the index or a commit, has it (True). None when it is not there."""

    def read(path: str, after: bool) -> bytes | None:
        found = _git_raw(root, "cat-file", "blob", f"{now if after else base}:{path}", index=index)
        return found.stdout if found is not None and found.returncode == 0 else None

    return read


def _approved_contract(root: Path, blob: str) -> Contract | None:
    """The contract a blob holds, or None when it is not one."""
    found = _git_raw(root, "cat-file", "blob", blob)
    if found is None or found.returncode != 0:
        return None
    try:
        return Contract.model_validate_json(found.stdout)
    except ValueError:
        return None


@dataclass
class Screenshots:
    """The screenshots that were pushed, and where: what the pull request's body shows."""

    repo: str
    branch: str
    shots: list[CheckScreenshot]


def _push_screenshots(plan: HandoffPlan, shots: list[CheckScreenshot], branch: str, contract_id: str) -> bool:
    """Push the screenshots to ``branch`` as one commit with no parent. False if a step failed.

    No local branch, no index and no checkout: the files go into git's store, a tree and a commit are made
    from them, and the commit is pushed by its id. So nothing lands on the default branch or in the work's
    history, and the pull request links the images by the branch's name: once the branch is deleted the
    links no longer resolve. No hook of the repository runs for this push: it is not the person's work.
    """
    entries = []
    for shot in shots:
        blob = _git_in(plan.root, shot.data, "hash-object", "-w", "--no-filters", "--stdin")
        if not blob:
            return False
        entries.append(f"100644 blob {blob}\t{shot.name}\0")
    tree = _git_in(plan.root, "".join(entries).encode(), "mktree", "-z")
    if not tree:
        return False
    message = f"Contexer: screenshots of the checks of {contract_id}"
    who = ("-c", f"user.name={_BOT[0]}", "-c", f"user.email={_BOT[1]}")
    made = _git(plan.root, *who, "commit-tree", "--no-gpg-sign", "-m", message, tree)
    if not made:
        return False
    ref = f"{made}:refs/heads/{branch}"
    return _to_remote(plan, *_NO_HOOKS, "push", "--quiet", plan.remote or "", ref, timeout=180) is not None


def _final(outcome: RunOutcome) -> RunResult | None:
    """The run's final result: the one the outcome holds, else the one its run folder kept in ``result.json``.

    ``run.json`` leaves the final result out (``controller/shared.py``), so an outcome read back from it has
    none, and the text built from it called a run that succeeded "not done yet" (#300). None when the file is
    not there or does not hold a result.
    """
    if outcome.final is not None or not outcome.run_dir:
        return outcome.final
    from contexer.gate.models import RunResult

    try:
        return RunResult.model_validate_json((Path(outcome.run_dir) / "result.json").read_bytes())
    except (OSError, ValueError):
        return None


def flaky_checks(outcome: RunOutcome) -> list[str]:
    """The checks of the final result that failed on the first replay and passed on the second."""
    final = _final(outcome)
    found: list[str] = []
    for held in final.contracts if final is not None else []:
        for result in held.verification.criteria_results if held.verification is not None else []:
            if result.check_result is not None and result.check_result.flaky:
                found.append(result.criterion_id)
    return found


def left_open_checks(outcome: RunOutcome) -> dict[str, str]:
    """The earlier checks that fail since an earlier run left them to a person -> that run (#370).

    Such a check fails before the first turn of the next run, which counts it as no fault of its own. Without this, running
    again would turn the draft of the first run into an ordinary pull request, and nobody would have decided. It ends when
    a later run sees the check pass before its first turn, or the check is removed. The run whose own work makes it pass
    has none left open, so an ordinary pull request. A check of a contract that never passed whole is not replayed after
    a turn (#319), so nothing says that of it, and it stays open. Read from the outcome, so from a ``run.json`` as well.
    """
    never = (outcome.baseline or {}).get("never_passed")
    fails = [*outcome.stale, *(label for label in never if isinstance(label, str))] if isinstance(never, list) else outcome.stale
    return {label: run for label in fails if (run := outcome.not_judged_since.get(label))}


def _left_open_words(left_open: Mapping[str, str]) -> str:
    """Which run left which checks to a person, and that nobody has settled them."""
    said: list[str] = []
    for run in dict.fromkeys(left_open.values()):
        labels = [label for label, since in left_open.items() if since == run]
        still = "it: it still fails" if len(labels) == 1 else "them: they still fail"
        said.append(f"run {run} left {', '.join(labels)} to a person, and nobody has settled {still}")
    return "; ".join(said) + "."


# -- the pull request ---------------------------------------------------------------------


def _intent(project: Path, outcome: RunOutcome) -> IntentSpec | None:
    """The intent the run wrote, when it wrote one (graph engine, from a goal)."""
    if not outcome.intent_id:
        return None
    from contexer.intent.store import IntentStore

    store = IntentStore(project)
    try:
        return store.load(outcome.intent_id) if store.exists(outcome.intent_id) else None
    except Exception:  # the evidence matters more than one section of it
        return None


# Why a pull request whose checks passed is a draft when a reading of the goal was left open (#371).
_NOBODY_SAID_WHICH = "nobody said which reading of the goal is meant. "


def _readings_left_open(outcome: RunOutcome, contract: Contract) -> list[Narrowed]:
    """The readings of the goal nobody was asked about, from the run and from the contract that is pushed.

    Both: in the two-job issue flow the run's word is the other job's, and the contract says who approved it.
    """
    return list(dict.fromkeys([*outcome.narrowed, *open_readings(contract)]))


def pull_request_body(
    outcome: RunOutcome,
    contract: Contract,
    *,
    issue: int | None = None,
    intent: IntentSpec | None = None,
    screenshots: Screenshots | None = None,
    ci_files: Sequence[CiFile] = (),
    left_behind: Sequence[str] = (),
    checks_need: Sequence[str] = (),
    deleted: Sequence[str] = (),
) -> str:
    final = _final(outcome)
    decision = final.decision if final is not None else None
    lines: list[str] = []
    if outcome.terminal == "succeeded" and outcome.disputed:
        # First, before any count of what was proven: Contexer's own review says this sentence of the goal is
        # not met. A model's note, checked by no program; the checks below did pass (#314).
        lines += [
            f"⚠️ **{DISPUTED}:** «{_md(outcome.disputed)}» A model read the change and says the code does not do "
            "this. No program checked that, so the run did not fail on it: read the note under Review before merging.",
            "",
        ]
    readings = _readings_left_open(outcome, contract)
    if outcome.terminal == "succeeded" and readings:
        # The checks below are for the smaller of two readings of the goal, and nobody was asked which is meant (#371).
        # This is a draft for that (``why_draft``), so it says what makes it ready and not "before merging".
        for reading in readings:
            lines += [
                f"⚠️ **{PASSED_FOR}:** {_md(reading.line())} {reading.nobody()} **Opened as a draft:** if {'that' if reading.settled else 'the first'} is meant, "
                "mark this ready for review; if not, say so in the goal and run it again.",
                "",
            ]
    if outcome.terminal == "succeeded" and outcome.read_first:
        # What a person has to read, named before what was proven (#355). The notes are under Review.
        broken = next((found for found in outcome.look.found if found.to_read), None) if outcome.look is not None else None
        in_a_row = any(note.source == "browser" for note in outcome.review)  # with --no-review it is in none
        where = "See Review below." if broken is None or in_a_row else f"Where: {_md(broken.seen, 300)}"
        said = "Read before merging" if lines else f"Checks passed · {read_words(outcome.read_first)}"
        lines += [f"⚠️ **{said}:** {_md(first_of(outcome.read_first))}. {where}", ""]
    if outcome.terminal == "succeeded" and decision is not None:
        if decision.stale or decision.not_judged:
            # Never "all": an earlier approved check was failing before the run, or fails and could not be judged.
            lines += [f"✅ **{decision.verified} checks proven in a real browser.**"]
            if decision.not_judged:
                lines += ["", f"⚠️ {_md(decision.not_judged_line())} See \"Not judged\" below."]
            if decision.stale:
                lines += ["", f"⚠️ {_md(decision.stale_line())} See \"Already failing before this change\" below."]
        elif decision.verified != decision.total:
            # Never "all" here either: a check that a model judged counts for nothing, and it is not proven.
            lines += [
                f"✅ **{decision.proven_count()} proven in a real browser.**",
                "",
                f"⚠️ {_md(decision.not_proven())}.",
            ]
        else:
            lines.append(f"✅ **All {decision.verified} checks proven in a real browser.**")
        # What the run does not know, right under what it proved: a project command that did not finish, a
        # coding turn that was stopped at its time limit (RunOutcome.caveats).
        for unknown in outcome.caveats:
            lines += ["", f"⚠️ {_md(unknown)}"]
        if _review_holds(outcome):
            lines += [
                "",
                "⚠️ **Opened as a draft:** reading the diff found a high-severity note (see Review below). "
                "The checks passed; a person should look at it before this is merged.",
            ]
        if outcome.outside_changes:  # #227: named in the caveat above
            lines += [
                "",
                "⚠️ **Opened as a draft:** files that no snapshot holds changed while the checks were proven "
                "(named above). A person should check that the change passes on a clean checkout before this is merged.",
            ]
        flaky = flaky_checks(outcome)
        if flaky:
            lines += [
                "",
                f"⚠️ **Opened as a draft: flaky.** {', '.join(f'`{_code(name)}`' for name in flaky)} failed on the "
                "first replay and passed on the second. A slow page and an intermittent bug look the same; a person "
                "should look before this is merged.",
            ]
    elif outcome.terminal == "succeeded":
        # Never "not done yet" for a run that ended as succeeded, and never "proven" without the result that says so.
        lines.append(
            "ℹ️ **The run ended as succeeded, and its result file is missing** (`result.json` in the run folder), "
            "so what was proven cannot be listed here."
        )
    else:
        lines += [*_refuted_check_lines(outcome), *_to_judge_lines(decision), *_not_done_lines(outcome, contract)]
        for unknown in outcome.caveats:  # of a run that proved its goal and is left to a person (#370)
            lines += ["", f"⚠️ {_md(unknown)}"]
        # That person may merge it. So the reading is said here too, as the report and the last screen say it (#371).
        lines += [line for reading in readings for line in ("", f"⚠️ **Left open:** {_md(reading.line())} {reading.nobody()}")]
    for reading in settled_readings(contract):
        if reading not in readings:  # calm: a person read it beside the checks and approved them
            covered, not_covered = reading.halves()
            how = reading.settled_how()
            lines += ["", f"ℹ️ **Covers:** {_md(covered)} **Not:** {_md(not_covered)} {how[:1].upper()}{how[1:]}."]
    left_open = left_open_checks(outcome)
    if left_open and outcome.terminal == "succeeded":
        lines += [
            "",
            f"⚠️ **Opened as a draft:** {_md(_left_open_words(left_open))} The change of that run may be why. "
            "A person should decide before this is merged: it is settled once a later run finds it passing before its first turn, or it is removed.",
        ]
    if contract.approval is not None and approved_automatically(contract.approval.by):
        unseen = contract.approval.by == AUTOMATIC_APPROVAL_UNSEEN
        lines += [
            "",
            "⚠️ **The checks were approved automatically (`--yes`).** Nobody read them before the work was built "
            "against them. Read the definition of done below as carefully as the code: a check can pass for the wrong reason."
            + (" They were also drafted without seeing the app: no page of it could be read at the time." if unseen else ""),
        ]
    if deleted:
        names = ", ".join(f"`{_code(path)[:200]}`" for path in deleted[:8]) + (f" and {len(deleted) - 8} more" if len(deleted) > 8 else "")
        by_name = "holds secrets by its name" if len(deleted) == 1 else "hold secrets by their names"
        lines += ["", f"⚠️ **Opened as a draft:** this branch deletes {names}, which {by_name}. A person should look before this is merged."]
    lines += _ci_lines(ci_files)
    lines += _left_behind_lines(left_behind)
    lines += _checks_need_lines(checks_need)
    left_out = contract.unchecked_lines()
    if left_out:
        # Next to "all checks proven": the checks are not the whole goal.
        lines += ["", f"⚠️ **{unchecked_line(len(left_out))}** {UNCHECKED_HEADING}", "", *[f"- {_md(line)}" for line in left_out]]
    not_checked = contract.unobservable_lines()
    if not_checked:
        # The same for what was never a check: no "proven" above covers these.
        lines += ["", f"⚠️ **{unobservable_line(len(not_checked))}**", "", *[f"- {_md(line)}" for line in not_checked]]
    # A note: the goal may not mean that field (#409). What the run found of it stands in its place (#509).
    for line in outcome.unused_fields if outcome.terminal == "succeeded" else outcome.unused_fields or contract.unused_lines():
        lines += ["", f"ℹ️ {_md(line)}"]
    lines += ["", "### Goal", "", _quote(contract.goal), ""]
    assumed = smaller_choices(intent.assumptions, contract.narrowed) if intent is not None else []  # the readings are said above
    if intent is not None and (intent.behaviours or assumed or intent.corrections):
        lines += ["### What was understood", ""]
        lines += [f"- {_md(line)}" for line in intent.behaviours]
        if intent.corrections:
            lines += ["", "Corrections from the person:", "", *[f"- {_md(c.text)}" for c in intent.corrections]]
        if assumed:
            lines += ["", "Assumed without asking, in a model's words:", "", *[f"- {_md(line)}" for line in assumed]]
        lines.append("")

    for result in final.contracts if final is not None else []:
        target = result.contract.id == contract.id
        rows = result.verification.criteria_results if result.verification else []
        if target:
            lines += ["### Definition of done", "", "| | Check | Evidence |", "|---|---|---|"]
            for r in rows:
                mark = {"verified": "✅", "refuted": "❌", "unverified": "❔"}[r.verdict]
                how = "" if r.proven else (" *(LLM-judged)*" if r.method == "judgment" else " *(heuristic)*")
                lines.append(f"| {mark} | {_md(r.description)}{how} | {_md(r.evidence, 200)} |")
            lines.append("")
    lines += _restyle_lines(outcome)
    if screenshots is not None:
        lines += _screenshot_lines(screenshots)
    others = [r for r in (final.contracts if final is not None else []) if r.contract.id != contract.id]
    if others:
        held = sum(1 for r in others for c in (r.verification.criteria_results if r.verification else []) if c.verdict == "verified")
        total = sum(len(r.verification.criteria_results) if r.verification else 0 for r in others)
        lines += [
            "### Regression replay",
            "",
            f"{held} of {total} checks from {len(others)} earlier approved contract(s) still pass.",
            "",
        ]
    lines += _earlier_lines(final)

    lines += _attempt_lines(outcome)
    lines += _review_lines(outcome)

    lines += ["### How it got here", "", agent_line(outcome)]
    if contract.approval is not None:
        lines.append(
            f"- **Contract:** `{CONTEXER_DIR}/{CONTRACTS_DIR}/{contract.id}.json`, approved by "
            f"{_md(contract.approval.by)} (sha256 `{_code(contract.approval.sha256[:12])}`)"
        )
    lines.append(f"- **Evidence:** {_evidence_link(outcome)}")
    lines.append("")
    if issue is not None:
        lines += [f"Closes #{issue}", ""]
    lines += [
        "---",
        f"Opened by [Contexer]({PROJECT_URL}). The agent's own report never counts: every check above ran "
        "in Chromium against the app as changed here, and the contract's checks replay on later pull requests.",
    ]
    return "\n".join(lines) + "\n"


# Of a list that was approved to go: more of it than this is in the report. What is left of it stands first.
_MOST_RESTYLED = 40
_RESTYLED = {"still there": "❌", "unclear": "❔", "not measured": "❔", "gone": "✅"}


def _restyle_lines(outcome: RunOutcome) -> list[str]:
    """What a person approved to go from the pages and what became of it (``contexer deslop``); none for another run.

    A page has a say in its own address and a model in the name of a look, so both are masked and made plain like the rest.
    """
    restyle = outcome.look.restyle if outcome.look is not None else None
    if restyle is None or not restyle.items:
        return []
    gone = sum(item.state == "gone" for item in restyle.items)
    comes = f"a new look, {_md(masked_first(restyle.look), 60)}" if restyle.style == "fresh" else "the app's own style"
    lines = [
        "### What was approved to go",
        "",
        f"{gone} of {len(restyle.items)} gone, as the browser measured it after the change. What comes instead: {comes}.",
        "",
        "| | What | Page | Now |",
        "|---|---|---|---|",
    ]
    listed = sorted(restyle.items, key=lambda item: list(_RESTYLED).index(item.state))
    for item in listed[:_MOST_RESTYLED]:
        where = f" at {widths_said(item.widths)}" if item.widths else ""
        lines.append(f"| {_RESTYLED[item.state]} | {_md(masked_first(item.said), 200)} | {_md(masked_first(item.path), 80)} | {item.state}{where} |")
    if more := len(listed) - _MOST_RESTYLED:
        lines += ["", f"and {more} more, in the report."] if more > 0 else []
    return [*lines, ""]


def _refuted_check_lines(outcome: RunOutcome) -> list[str]:
    """The top of the text for a run that ended on a check drafted from the review's note (#314); none otherwise.

    First the sentence of the goal the browser refuted, and what that rests on: a check a model wrote and
    nobody approved. Then the check and what the browser saw, so a person can judge it without opening a file.
    """
    note = refuted_note(outcome.review)
    if note is None or note.check is None:
        return []
    kept = note.check
    return [
        f"⚠️ **Not done yet: the browser refuted a sentence of the goal:** «{_md(kept.quote)}» The approved checks passed. "
        "This rests on a check a model drafted from the review's note, which nobody approved: read it before you trust it.",
        "",
        "The check, replayed on the delivered code:",
        "",
        *[f"- `{_code(' '.join(line.split()))}`" for line in kept.lines()],
        f"- the browser: {_md(kept.said, 600)}",
        "",
    ]


def _to_judge_lines(decision: GateDecision | None) -> list[str]:
    """The top of the text for a run that leaves an earlier check to a person, with what it saw on both codes; none otherwise (#370)."""
    if decision is None or not decision.fails_as_found:
        return []
    count = f"{len(decision.fails_as_found)} earlier check{'' if len(decision.fails_as_found) == 1 else 's'}"
    return [
        f"⚠️ **Not done yet: a person has to decide about {count}.** See \"Not judged\" below.",
        "",
        f"⚠️ {_md(decision.not_judged_line())}",
        "",
    ]


def _not_done_lines(outcome: RunOutcome, contract: Contract) -> list[str]:
    """The top of the text for a run that did not succeed: one sentence with the count, then what the run said, folded (#310).

    Seen on a real project: the text began with about 2,000 characters of raw failure text. The sentence says
    how many of the goal's own checks did not pass (``own_checks``) and which attempt was kept when the run
    had more than one. With no check to count, the reason is the sentence, as it always was.
    """
    passed, total = own_checks(outcome, contract)
    if total == 0:
        return [f"⚠️ **Not done yet:** {_md(outcome.reason)}"]
    if passed == 0:
        said = _none_passed(total)
    elif passed == total:
        said = f"this goal's {total} checks passed, and the run did not end as succeeded" if total != 1 else "this goal's one check passed, and the run did not end as succeeded"
    else:
        said = f"{total - passed} of this goal's {total} checks did not pass"
    kept, attempts = outcome.best_attempt, len(outcome.attempts)
    if kept is not None and attempts > 1 and 1 <= kept <= attempts:
        said += f" (attempt {kept} of {attempts} kept)"
    lines = [f"⚠️ **Not done yet:** {said}."]
    if outcome.reason.strip():
        lines += ["", "<details>", "<summary>What the run said</summary>", "", _md(outcome.reason), "", "</details>"]
    return lines


def _checks_need_lines(paths: Sequence[str]) -> list[str]:
    """The files ``contexer.toml`` names for the checks that are not in git (``_checks_need``, #310)."""
    if not paths:
        return []
    one = len(paths) == 1
    return [
        "",
        f"⚠️ **The checks need {_listed([f'`{_code(path)}`' for path in paths])}, which {'is' if one else 'are'} not in git.** "
        f"`contexer.toml` names {'it' if one else 'them'} (a `[checks.routes]` fixture, or a file the sign-in uploads), so a "
        f"teammate or the CI gate cannot replay these checks until {'it is' if one else 'they are'} committed.",
    ]


def _left_behind_lines(paths: Sequence[str]) -> list[str]:
    """Where the checks ran, said only when it was not what this commit holds (#305). They are not replayed on a clean checkout."""
    if not paths:
        return []
    one = len(paths) == 1
    return [
        "",
        f"⚠️ **The checks ran in the working folder, not on a checkout of this commit.** That folder has {len(paths)} "
        f"untracked file{'' if one else 's'} this branch does not have, which the change names or sits beside: "
        f"{_listed([f'`{_code(path)}`' for path in paths])}. Check that it builds and passes on a clean checkout before this is merged.",
    ]


def _earlier_lines(final: RunResult | None) -> list[str]:
    """Earlier approved checks that fail in the state handed over: what the run broke, and what failed before it."""
    if final is None:
        return []
    described = {f"{o.contract.id}/{c.id}": c.description for o in final.contracts for c in o.contract.criteria}
    lines: list[str] = []
    if final.decision.regressions:
        lines += ["### Regressions", "", "These earlier approved checks passed before this change and fail now:", ""]
        lines += [
            f"- ❌ {_md(described.get(label, label))} (`{_code(label)}`), broken in attempt {n}"
            for label, n in final.decision.regressions.items()
        ]
        lines.append("")
    if final.decision.stale:
        lines += [
            "### Already failing before this change",
            "",
            "These earlier approved checks were already failing before this change. They did not count toward the "
            "result above, nobody was asked to repair them, and they are not proven:",
            "",
        ]
        for label in final.decision.stale:
            since = final.decision.since(label)  # an earlier run could not judge it (#370)
            lines.append(f"- ❔ {_md(described.get(label, label))} (`{_code(label)}`)" + (f": {_md(since)}" if since else ""))
        lines.append("")
    if final.decision.not_judged:
        from contexer.gate.models import AS_FOUND, WHOSE_DATA

        lines += ["### Not judged", ""]
        known = f" ({_md(final.decision.fails_as_found_why)})" if final.decision.fails_as_found_why else ""
        for labels, why in (
            (
                final.decision.no_baseline,
                "the earlier checks were not replayed before the first turn, so nothing says whether they passed before this change",
            ),
            (
                final.decision.fails_as_found,
                f"they passed before this change, and {AS_FOUND.format(verb='fail')}{known}. {WHOSE_DATA[:-1]}",
            ),
        ):
            if not labels:
                continue
            lines += [
                f"These earlier approved checks fail, and they could not be judged: {why}. They did not count toward "
                "the result above, nobody was asked to repair them, and they are not proven:",
                "",
            ]
            for label in labels:
                seen = final.decision.fails_as_found.get(label)
                saw = f": on the change {_md(seen.here)}; on the code as it was found {_md(seen.there)}" if seen is not None else ""
                lines.append(f"- ❔ {_md(described.get(label, label))} (`{_code(label)}`){saw}")
            lines.append("")
    return lines


def _ci_lines(files: Sequence[CiFile], limit: int = 20) -> list[str]:
    """The files of the change that CI runs (``runs_in_ci.py``), near the top of the pull request's body."""
    if not files:
        return []
    lines = [
        "",
        "⚠️ **This change edits files that CI runs.** A workflow that installs, builds or tests this branch runs "
        "them with the secrets it holds, so read them before such a workflow runs, and before this is merged:",
        "",
    ]
    lines += [f"- {_ci_item(found)}" for found in files[:limit]]
    return lines + ([f"- and {len(files) - limit} more"] if len(files) > limit else [])


def _ci_note(files: Sequence[CiFile], limit: int = 8) -> str:
    """The same, as a sentence of the hand-over's note: the issue's comment and the terminal show it."""
    if not files:
        return ""
    listed = ", ".join(_ci_item(found, brief=True) for found in files[:limit])
    more = f" and {len(files) - limit} more" if len(files) > limit else ""
    return (
        f"This change edits files that CI runs: {listed}{more}. A workflow that runs on this branch runs them with its "
        "secrets; read them first. "
    )


def _ci_item(found: CiFile, brief: bool = False, limit: int = 10) -> str:
    """One file: in the body ``package.json`` (dependency manifest), adds or changes: package scripts ``pretest``;
    briefly, for the note, package.json (package scripts pretest; dependencies left-pad). Names a change wrote
    are shown as code in the body, and plain in the note (``Handoff`` makes the note plain)."""
    tick = "" if brief else "`"

    def names(listed: tuple[str, ...]) -> str:
        shown = ", ".join(f"{tick}{_code(name)[:100]}{tick}" for name in listed[:limit])
        return shown + (f" and {len(listed) - limit} more" if len(listed) > limit else "")

    parts = [f"package scripts {names(found.scripts)}"] if found.scripts else []
    parts += [f"dependencies {names(found.dependencies)}"] if found.dependencies else []
    path = f"{tick}{_code(found.path)[:200]}{tick}"
    if brief:
        said = "; ".join(parts) or ("deleted" if found.deleted else "")
        return f"{path} ({said})" if said else path
    what = f"{found.kind}, deleted" if found.deleted else found.kind
    return f"{path} ({what})" + (f", adds or changes: {'; '.join(parts)}" if parts else "")


def _screenshot_lines(screens: Screenshots) -> list[str]:
    """The checks that did not pass first and open, the others folded away. Says where the files are."""
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")

    def shown(shot: CheckScreenshot) -> list[str]:
        mark, last = ("✅", "") if shot.passed else ("❌", " (did not pass: the last screen it reached)")
        image = f"{server}/{screens.repo}/blob/{screens.branch}/{shot.name}?raw=true"
        return [f"{mark} `{_code(shot.check_id)}` {_md(shot.description, 200)}{last}", "", f"![Screenshot]({image})", ""]

    passed = [shot for shot in screens.shots if shot.passed]
    lines = [
        "### Screenshots",
        "",
        f"The page as each check last saw it. These are files Contexer pushed to the branch `{screens.branch}` of "
        "this repository because it was asked to (`--screenshots`). They show the app's data as the checks saw "
        "it, to everyone who can read the repository. Deleting that branch removes them from this description.",
        "",
    ]
    for shot in screens.shots:
        lines += shown(shot) if not shot.passed else []
    if passed:
        lines += ["<details>", f"<summary>{len(passed)} that passed</summary>", ""]
        for shot in passed:
            lines += shown(shot)
        lines += ["</details>", ""]
    return lines


def agent_line(outcome: RunOutcome) -> str:
    """The coding agent, its attempts and what they cost. A turn that hung before it changed a file is no repair (#434)."""
    attempts, hung = len(outcome.attempts), sum(1 for a in outcome.attempts if a.hung)
    stopped = f", {hung} turn(s) stopped in a command before a file changed" if hung else ""
    cost = f" · ${outcome.cost_usd:.2f}" if outcome.cost_usd else ""
    return (
        f"- **Agent:** {_md(outcome.agent)} · {attempts} attempt(s), {max(attempts - hung - 1, 0)} repair round(s){stopped}{cost} · "
        f"{_duration(outcome.duration_seconds)}"
    )


def _attempt_lines(outcome: RunOutcome) -> list[str]:
    """Each attempt and what was decided after it. Only when there was more than one, or a decision to show."""
    if len(outcome.attempts) < 2 and not outcome.triage:
        return []
    decided = {d.attempt: d for d in outcome.triage}
    # A run that switched coding models says which one built each attempt.
    switched = outcome.escalated_at is not None
    lines = ["### Attempts", "", "| # | Result | What was decided next |", "|---|---|---|"]
    if switched:
        lines[2:] = ["| # | Model | Result | What was decided next |", "|---|---|---|---|"]
    for attempt in outcome.attempts:
        result = f"{attempt.outcome}: {attempt.verified} proven, {attempt.refuted} failed, {attempt.unverified} not run"
        if attempt.hung:
            result = "stopped in a command before a file changed"
        decision = decided.get(attempt.n)
        if decision is not None:
            who = "a model" if decision.source == "model" else "the rules"
            after = f"{MOVE_LABELS.get(decision.move, decision.move).capitalize()} ({who}): {_md(decision.reason, 300)}"
        else:
            after = _md(attempt.note, 300) if attempt.note else ""
        model = f" {_md(attempt.model or 'its default')} |" if switched else ""
        lines.append(f"| {attempt.n} |{model} {_md(result)} | {after} |")
    return [*lines, ""]


def _looks_line(outcome: RunOutcome) -> list[str]:
    """What the notes named "look" are, and how many are not in the table. Nothing when there are none."""
    shown = sum(1 for note in outcome.review if note.source == "browser")
    if not shown:
        return []
    look = outcome.look
    more = sum(1 for found in look.found if not found.asked_for) + look.more - shown if look is not None else 0
    rest = f" {more} more {'is' if more == 1 else 'are'} in the run's report." if more > 0 else ""
    if look is not None and look.new_app:
        against = ". The project held no page before this change."
    elif look is not None and look.why_before:
        against = ". Not every page was measured before this change."
    else:
        against = ", compared with the app before this change."
    return ["", f"A note about \"look\" was measured on the page in the browser{against}{rest}"]


def _review_holds(outcome: RunOutcome) -> bool:
    """A high note holds the pull request, and so does one whose code was changed since: no program confirmed that it is gone."""
    return holds_pull_request(outcome.review) or bool(outcome.note_repair is not None and outcome.note_repair.unsettled)


def _note_repair_lines(outcome: RunOutcome) -> list[str]:
    """The repair turn that a model's notes had a part in (#262). The notes themselves only where their code was changed since."""
    done = outcome.note_repair
    if done is None:
        return []
    lines = [_md(done.line, 1000)]
    if done.changed_since:
        lines += ["", *(f"- {note.severity}, `{_code(note.where)}`, as the code was before: {_md(note.explanation, 400)}" for note in done.changed_since)]
    if done.agent_says:
        lines += ["", f"The coding agent's own words, which nobody checked: {_md(done.agent_says, 500)}"]
    return [*lines, ""]


def _review_lines(outcome: RunOutcome) -> list[str]:
    repair = _note_repair_lines(outcome)
    if not outcome.review:
        return ["### Review", "", *repair] if repair else []
    lines = [
        "### Review",
        "",
        "What reading the diff found after the checks passed. A note does not change the verdict: the checks "
        "decide that. \"A program\" means code saw it in the diff or ran a command; \"a model\" is advice, unless a "
        "program ran a test the model wrote and says what it saw.",
        *_looks_line(outcome),
        "",
        "| Severity | About | Where | Found by | Note |",
        "|---|---|---|---|---|",
    ]
    for note in outcome.review:
        file = _code(note.file).replace("|", "\\|")  # in a table a bar ends the cell, inside a code span too
        where = f"`{file}:{note.line}`" if file and note.line else (f"`{file}`" if file else "")
        by = found_by(note)
        said = _md(note.explanation, 400)
        # What a model's note shows for its claim: the input it names, and the line code found where it points.
        if note.case:
            said += f" **Case:** {_md(note.case, 300)}"
        if note.quote:
            quoted = _code(note.quote).replace("|", "\\|")
            said += f" **{'Line the change removed' if note.quote_removed else 'Line'}:** `{quoted}`"
        # Which page and which elements: the page's own words, so nothing in them is live on GitHub.
        if note.seen:
            said += f" **Where:** {_md(note.seen, 300)}"
        lines.append(f"| {note.severity} | {note.category} | {where} | {by} | {said} |")
    return [*lines, "", *repair]


def _title(outcome: RunOutcome, contract: Contract, limit: int = 100) -> str:
    """The goal's first line, shortened and then made plain: a goal that says "closes #12" closes nothing."""
    title = contract.goal.strip().splitlines()[0].strip() if contract.goal.strip() else contract.id
    return _plain(shorten(title, limit))


def _pull_title(outcome: RunOutcome, contract: Contract, limit: int = 100) -> str:
    """The pull request's title. For a run that did not succeed it starts with what failed (#310).

    ``[2 of 3 checks failing] Users can…``, inside the same limit: a title that is the goal alone reads as
    done in a list of pull requests. A run that succeeded keeps the goal as its title. The commit's subject
    is the goal either way (``_commit_message``).
    """
    if outcome.terminal == "succeeded":
        return _title(outcome, contract, limit)
    passed, total = own_checks(outcome, contract)
    failing = total - passed
    mark = f"[{failing} of {total} check{'' if total == 1 else 's'} failing] " if failing else "[not done] "
    return mark + _title(outcome, contract, limit - len(mark))


def _commit_message(outcome: RunOutcome, contract: Contract) -> str:
    subject = _title(outcome, contract, 72)
    final = _final(outcome)
    decision = final.decision if final is not None else None
    if outcome.terminal == "succeeded" and decision is not None:
        # "all" only when nothing stands beside the proven checks. Still one line, and plain: the id of a
        # check that was failing before is whatever its contract calls it, a trailer or "closes #12" included.
        beside = decision.not_proven()
        proof = _plain(f"Contexer proved {decision.proven_count()} in Chromium" + (f"; {beside}" if beside else ""))
    else:
        # One line: a reason of several could add a trailer to the commit, or a line that closes an issue.
        proof = f"Contexer: not done yet — {_plain(' '.join(outcome.reason.split()))}"
    return f"{subject}\n\n{proof} (contract {contract.id}, run {outcome.run_id}).\n"


def _evidence_link(outcome: RunOutcome) -> str:
    run_id = os.environ.get("GITHUB_RUN_ID")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if run_id and repo:
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
        # The gate's Action names it contexer-report, the issue Action contexer-report-issue-<n>-<attempt>.
        return (
            "screenshots and expected-vs-actual in the artifact whose name starts with `contexer-report`, on "
            f"[this workflow run]({server}/{repo}/actions/runs/{run_id})"
        )
    return f"`report.html` in `{CONTEXER_DIR}/runs/{outcome.run_id}/` on the machine that ran it"


_HEADING = re.compile(r"^(\s*)#")


def _quote(text: str) -> str:
    """Several lines as one quote. No line of it is a heading."""
    lines = (_HEADING.sub(r"\1\\#", _inert(line)) for line in text.strip()[:3000].splitlines())
    return "\n".join(f"> {line}" if line.strip() else ">" for line in lines)


def _md(text: str, limit: int | None = None) -> str:
    """One line for a table cell or a list item. Shortened first: a cut after escaping can halve an escape."""
    return _inert(" ".join(str(text).split())[:limit]).replace("|", "\\|")


def _code(text: str) -> str:
    """Text for a code span: nothing in it ends the span, and a file name is copied as it is."""
    return " ".join(drawn(str(text)).replace("`", "").split())


# What GitHub acts on in text, each matched just before the character that completes it: a mention or an
# e-mail address, #12 and GH-12, a bare URL, a tag or a comment, a link, an image, a link definition, a
# character reference (&#64; is an @) and a code fence.
_LIVE = re.compile(
    r"@(?=[A-Za-z0-9])|#(?=\d)|(?i:GH-)(?=\d)|:(?=//)|(?i:www)(?=\.)|<(?=[A-Za-z/!?])"
    r"|\](?=[(\[:])|!(?=\[)|&(?=[#A-Za-z])|`(?=`)|~(?=~)"
)


def _plain(text: str) -> str:
    """Text from the app, an issue, a model or git, so that GitHub shows it and does nothing with it.

    A zero-width space goes where a mention, an issue reference, a URL, a link, an image, a tag or a code
    fence would otherwise form: nobody is notified and no issue is linked or closed. Control characters and
    direction overrides are taken out first (``oneline.drawn``); nothing else is removed, and doing it twice
    changes nothing. Used alone where the text is not markdown or is shown as it is: a title, a commit
    message, a note, an error.
    """
    return _LIVE.sub(lambda found: found.group(0) + "\u200b", drawn(text))


def _inert(text: str) -> str:
    """``_plain``, then ``&``, ``<`` and ``[`` as character references. For the pull request's body.

    The only issue reference the body acts on is the ``Closes #N`` Contexer writes itself.
    """
    return _plain(text).replace("&", "&amp;").replace("<", "&lt;").replace("[", "&#91;")


def _duration(seconds: float) -> str:
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


# -- git ----------------------------------------------------------------------------------


def _free_branch(plan: HandoffPlan, wanted: str) -> str:
    candidate, n = wanted, 2
    while _branch_taken(plan, candidate):
        candidate, n = f"{wanted}-{n}", n + 1
    return candidate


def _branch_taken(plan: HandoffPlan, branch: str) -> bool:
    if _git(plan.root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}") is not None:
        return True
    if plan.remote is None:
        return False
    return bool(_to_remote(plan, *_NO_HOOKS, "ls-remote", "--heads", plan.remote, branch, timeout=60))


def _push_auth(plan: HandoffPlan) -> list[str]:
    """In Actions, push with the token directly, when the remote is the repository on the Actions server.

    The issue workflow checks out without persisted credentials, so the coding agent finds no token in
    .git/config; only this push uses one. A remote elsewhere (ssh with a deploy key, a folder) is
    reached with its own credentials, and the token is not given to it.
    """
    token = github_token() if os.environ.get("GITHUB_ACTIONS") == "true" and plan.repo and plan.remote else None
    if token is None:
        return []
    server = _server()
    remote = f"remote.{plan.remote}"
    url = _git(plan.root, "config", "--local", "--get", f"{remote}.pushurl") or _git(plan.root, "config", "--local", "--get", f"{remote}.url") or ""
    if not url.lower().startswith(server.lower() + "/"):
        return []
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return ["-c", f"http.{server}/.extraheader=AUTHORIZATION: basic {basic}"]


def _server() -> str:
    return os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")


def _to_remote(plan: HandoffPlan, *args: str, timeout: float = 60) -> str | None:
    """Git that talks to the remote (``ls-remote``, ``push``). What it printed, or None if it failed.

    When Contexer gives the token itself (``_push_auth``), git reads no settings but the repository's own,
    and those are checked before the hand-off (``_unchanged_or_fail``). The coding agent could write the
    user's ``~/.gitconfig`` (in Actions, the runner's): a proxy there, or a rewrite of the server's address
    to a transport that runs a program, would have taken the token. So: no global or system settings, a
    home folder of its own, https alone, no credential helper, no proxy but the one Contexer was started
    with, and no repository token in the environment: the token is on this one command line only.

    Otherwise git runs with the settings and credentials of whoever started Contexer. In Actions that is a
    remote elsewhere (ssh with a deploy key, a folder): its global settings are still read, because that is
    where a deploy key's ``core.sshCommand`` and address rewrites are set, and the call gets no repository
    token at all (``_git_env``), so a program a planted setting names finds nothing it could not already read.
    """
    auth = _push_auth(plan)
    if not auth:
        return _git(plan.root, *args, timeout=timeout, tokens=True)
    scheme = "http" if _server().lower().startswith("http://") else "https"  # GitHub Enterprise Server may serve plain http
    allowed = [f"protocol.{name}.allow={'always' if name == scheme else 'never'}" for name in _TRANSPORTS]
    # The global settings, where actions/checkout marks the workspace safe (in a container another user owns it),
    # are not read: the repository Contexer already works in is named here instead.
    settings = (*_SEALED_PUSH, *allowed, f"http.proxy={_proxy_of_the_environment(scheme)}", f"safe.directory={plan.root.as_posix()}")
    sealed = [arg for setting in settings for arg in ("-c", setting)]
    with tempfile.TemporaryDirectory(prefix="contexer-git-home-") as home:
        env = {k: v for k, v in os.environ.items() if k not in REPOSITORY_TOKENS} | AS_STORED
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", HOME=home, XDG_CONFIG_HOME=home, GIT_TERMINAL_PROMPT="0")
        try:
            out = subprocess.run(
                ["git", *sealed, *auth, *args],
                cwd=str(plan.root), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            )  # fmt: skip
        except (OSError, subprocess.SubprocessError):
            return None
    return out.stdout.strip() if out.returncode == 0 else None


# Given on the command line, so they win over the repository's own settings too. `protocol.allow` alone would
# lose to a `protocol.<name>.allow` written anywhere, so each transport is named (`_to_remote`).
_SEALED_PUSH = (
    f"core.hooksPath={os.devnull}",
    "core.fsmonitor=false",
    "core.useReplaceRefs=false",
    "credential.helper=",
    "http.sslVerify=true",
    "protocol.allow=never",
)
_TRANSPORTS = ("https", "http", "ext", "fd", "file", "ssh", "git")


def _proxy_of_the_environment(scheme: str) -> str:
    """The proxy git would take from Contexer's own environment for ``scheme``, or '' for none.

    Given as ``http.proxy`` it wins over a proxy in any settings file, and an empty one turns proxies off.
    The environment is the job's: what the agent's code runs cannot change it.
    """
    names = ("https_proxy", "HTTPS_PROXY") if scheme == "https" else ("http_proxy",)
    for name in (*names, "all_proxy", "ALL_PROXY"):
        if os.environ.get(name):
            return os.environ[name]
    return ""


def _identity(root: Path) -> list[str]:
    """A commit identity for checkouts that have none, such as a fresh CI runner."""
    if _git(root, "config", "user.email"):
        return []
    return ["-c", f"user.name={_BOT[0]}", "-c", f"user.email={_BOT[1]}"]


def _git(cwd: Path, *args: str, timeout: float = 30, tokens: bool = False) -> str | None:
    try:
        out = _run_git(cwd, args, timeout, tokens=tokens)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _git_in(cwd: Path, data: bytes, *args: str) -> str | None:
    """Run git with ``data`` on its standard input. What it printed, or None if it failed."""
    try:
        out = run_to_the_end(
            ["git", *_AS_IT_IS, *args], cwd=str(cwd), env=_git_env(False), input=data, capture_output=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.decode("utf-8", errors="replace").strip() if out.returncode == 0 else None


def _git_raw(
    cwd: Path, *args: str, data: bytes | None = None, index: Path | None = None, timeout: float = 120
) -> subprocess.CompletedProcess[bytes] | None:
    """Run git and keep what it printed as bytes (a patch is not always text). None if it could not be run.

    With ``index``, git works on that index file and leaves the checkout's own alone. No repository token.
    """
    env = _git_env(False)
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    try:
        return run_to_the_end(
            ["git", *_AS_IT_IS, *args], cwd=str(cwd), env=env, input=data, capture_output=True, timeout=timeout
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _raw_or_fail(cwd: Path, *args: str, data: bytes | None = None, index: Path | None = None) -> bytes:
    out = _git_raw(cwd, *args, data=data, index=index)
    verb = next((a for a in args if not a.startswith("-") and "=" not in a), args[0])
    if out is None:
        raise HandoffError(f"git {verb} could not be run")
    if out.returncode != 0:
        raise HandoffError(f"git {verb} failed: {masked_first((out.stderr or out.stdout).decode('utf-8', errors='replace').strip())[-600:]}")
    return out.stdout


def _git_or_fail(cwd: Path, *args: str) -> str:
    try:
        out = _run_git(cwd, args, 120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise HandoffError(f"git {args[0]} failed: {exc}") from exc
    if out.returncode != 0:
        verb = next((a for a in args if not a.startswith("-") and "=" not in a), args[0])
        raise HandoffError(f"git {verb} failed: {masked_first((out.stderr or out.stdout).strip())[-600:]}")
    return out.stdout.strip()


def _in_project(path: str, prefix: Path) -> str:
    """A path from the repository's root as the person knows it: from the project's folder."""
    lead = prefix.as_posix()
    return path[len(lead) + 1 :] if lead not in ("", ".") and path.startswith(lead + "/") else path


_CONFIG = ".git/config"
# No hook of the repository is run, whatever its settings say where they are.
_NO_HOOKS = ("-c", f"core.hooksPath={os.devnull}")


def _git_state(root: Path) -> dict[str, str]:
    """A digest of the repository's own settings and of each of its hooks.

    Taken before any agent runs and again before the hand-off. The hooks are looked for where git itself
    looks (``core.hooksPath`` can point into the project, as husky does), and a sample that git ships is
    not a hook.
    """
    state: dict[str, str] = {}
    for name, args in ((_CONFIG, ("rev-parse", "--git-path", "config")), ("hooks", ("rev-parse", "--git-path", "hooks"))):
        found = _git(root, *args)
        if not found:
            continue
        path = (root / found).resolve()
        files = [path] if name == _CONFIG else (sorted(p for p in path.iterdir() if p.is_file() and p.suffix != ".sample") if path.is_dir() else [])
        for file in files:
            try:
                digest = hashlib.sha256(file.read_bytes()).hexdigest()
            except OSError:
                digest = "unreadable"
            state[name if name == _CONFIG else f"hooks/{file.name}"] = digest
    return state


# The second beside `AS_STORED`: before git 2.41 a setting of the repository's wins over the environment.
_AS_IT_IS = ("-c", "core.fsmonitor=false", "-c", "core.useReplaceRefs=false")


def _run_git(cwd: Path, args: tuple[str, ...], timeout: float, *, tokens: bool = False) -> subprocess.CompletedProcess[str]:
    """Run git in the person's checkout.

    Without ``tokens`` (everything but a push) the environment has no repository token: a hook that
    runs on a commit is the project's code. The file-system monitor setting names a program too, and is
    never used.

    Git that works in the checkout is not cut short by Ctrl+C in the terminal (``procutil.run_to_the_end``):
    a `git add` or a commit that dies with the press leaves the index half written. Git that talks to the
    remote (``tokens``) stays on the terminal: over ssh it may ask there for a key's passphrase, and a push
    that Ctrl+C ends loses nothing, because the commit is on the local branch.
    """
    run = subprocess.run if tokens else run_to_the_end
    return run(
        ["git", *_AS_IT_IS, *args],
        cwd=str(cwd), env=_git_env(tokens), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )  # fmt: skip


def _git_env(tokens: bool) -> dict[str, str]:
    """The environment for git. The repository tokens stay only for a call to the remote on a person's machine.

    There a credential helper may read one (``gh auth setup-git`` reads ``GH_TOKEN``). In Actions the token is
    given on the command line when the remote is the repository (``_to_remote``); a remote elsewhere (ssh with a
    deploy key, a folder) has no use for it, and that call reads the job's global git settings, which the coding
    agent could have written: a program named there would have found the token in its environment.

    Nothing else of a ``.env``: a commit runs the project's hooks, and one that runs the tests would do so with the live
    keys of that file (#442).
    """
    keep = tokens and os.environ.get("GITHUB_ACTIONS") != "true"
    env = {k: v for k, v in os.environ.items() if (keep if k in REPOSITORY_TOKENS else not from_a_file(k))}
    env["GIT_TERMINAL_PROMPT"] = "0"  # never wait on a password prompt nobody sees
    return env | AS_STORED  # what is read here is what a push sends
