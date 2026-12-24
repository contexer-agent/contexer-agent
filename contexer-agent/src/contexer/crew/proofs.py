"""What stands behind a Reviewer's note: a test a model wrote, and what code saw when it ran it.

A model's note is advice. On a real app the advice was right three runs in a row and nothing was done
with it, because nothing a model says may cost a coding turn. A test is something code can run. So the
Reviewer may hand in a unit test with a note, and the sentence of the goal the test is about, and code
decides in three steps, none of them a model's:

1. ``refusal``: the sentence is in the goal or in an approved check, word for word; the file is a new
   test file inside the project; the text asserts something, and does not reach for files, the
   environment or the network.
2. the project's own test script runs that one file (``crew/reviewer.py: run_test_file``).
3. ``verdict``: the run failed, it failed on an assertion, and the failure is seen in the file that was
   written. A test that could not be loaded, that timed out, that failed with no assertion to show for
   it, or a run whose failure may be another test's proves nothing.

What code does not know: whether the test asserts what the sentence means. Code finds the sentence and
sees the test fail; that the one is about the other is the model's claim, and on a real app that claim
was wrong at the first try. So a failing test is read once more by a model that is shown the goal and
the test and not the note (``crew/reviewer.py: referee_tests``), and that reading can only set it aside.
The test is shown in the repair prompt and in the hand-over, a repair that breaks a check is undone as
before, and a test is kept only when it failed before the repair and passes after it.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from contexer.contract.gaps import plain

# refused: code would not run it. broken: it ran and proved nothing. failed: it backs the note.
# passed: it ran and found nothing wrong. set_aside: it failed, and a second reading found that the goal
# does not require what it asserts. After the repair: kept (it passes now), still_fails, or dropped (it passes
# now, and the project's lint or typecheck failed with it in place: crew/reviewer.py: check_kept_tests).
ProofStatus = Literal["unrun", "refused", "broken", "failed", "passed", "set_aside", "kept", "still_fails", "dropped"]

MAX_PROOFS = 3
# How many notes the Prover is asked about: it says which of them a unit test can reach.
MAX_ASKED = 8
MAX_TEST_CHARS = 8_000
# A quote shorter than this is a few words anyone could find in any goal.
MIN_QUOTE_CHARS = 15
MAX_QUOTE_SHOWN = 300
# Seconds one test file may take, and never more than `[review] command_timeout`. It was 120 until a run on a
# real app: a test file that takes 15 s there when the laptop is idle took 45 s during the run, and the next
# one was stopped at 120 s with the dev server, a browser and 0.5 GB of free memory beside it.
PROOF_TIMEOUT = 300.0
# Once the Prover's calls have carried this many tokens, its next call is its last: it hands in what it has.
# On a real app (2026-12-03) it handed in two tests after 3 calls and 17,256 tokens, and no test after
# 8 calls and 65,135 tokens, reading about a page and a query no unit test reaches. Each call sends the
# whole conversation again, so the reading it does past this mark is the dearest and the least useful.
PROVER_HAND_IN_TOKENS = 24_000

# Files no unit test of a plain function reaches, where the path alone says so: a page, a route, a
# migration, a query in SQL, a stylesheet, markup or a template. A note on one is not offered to the Prover.
# What the path does not settle (a module that holds a query, a component) is the Prover's to decide.
_NOT_UNIT_TESTED_FOLDERS = frozenset({"pages", "routes", "migrations", "views", "templates"})
_NOT_UNIT_TESTED_SUFFIXES = (
    ".sql", ".css", ".scss", ".sass", ".less", ".html", ".htm", ".ejs", ".hbs", ".njk", ".jinja", ".jinja2", ".j2",
    ".liquid", ".astro", ".prisma",
)  # fmt: skip
# A page or a route by its name: Next's app folder (page.tsx, route.ts) and SvelteKit's +page.svelte.
_ROUTE_FILE = re.compile(r"\+?(?:page|layout|route|server|loading|error|template|not-found)\.(?:[cm]?[jt]sx?|svelte)")

_SAFE_PATH = re.compile(r"[\w@+.-]+(?:/[\w@+.-]+)*")
_ASSERTS = re.compile(r"\bexpect\s*\(|\bassert\b|\bassert[A-Z]\w*\s*\(|\.should\b")
# What a unit test of a plain function has no use for: files, the environment, other programs, the network.
# The test is written by a model that read a diff a coding agent wrote, and what it prints is quoted in a
# note and in the repair prompt. This is a filter on the text, not a sandbox: the test runs with what the
# project's own tests run with (and without the variables named like credentials, as they do).
_REACHES_OUT = re.compile(
    r"child_process|process\.env|import\.meta\.env|\.env\b|\bfetch\s*\(|XMLHttpRequest|WebSocket|"
    r"""['"](?:node:)?(?:fs|fs/promises|net|http|https|http2|dgram|dns|os|worker_threads|vm)['"]"""
)
# What a test runner prints when an assertion did not hold (vitest, jest, node:test, mocha, pytest).
_ASSERTION_FAILED = re.compile(
    r"AssertionError|ERR_ASSERTION|AssertionFailedError|expect\(received\)|\bexpected\b[^\n]{0,200}\b(?:to|but)\b",
    re.IGNORECASE,
)
# What it prints when the test never got as far as asserting.
_NOT_LOADED = re.compile(
    r"No test files? found|No tests found|SyntaxError|Cannot find module|Cannot find package|Failed to resolve import|"
    r"Failed to load|Transform failed|ERR_MODULE_NOT_FOUND|Missing script"
)
# A line that says something failed (vitest and jest's FAIL, TAP's not ok, the crosses of vitest and node:test).
_FAILED_LINE = re.compile(r"\bFAIL(?:ED)?\b|\bnot ok\b|[×✖✗]")


class Proof(BaseModel):
    """The test a model handed in with a note, and what code made of it. ``status`` is set by code only."""

    file: str
    code: str
    quote: str = ""
    status: ProofStatus = "unrun"
    # Why it was refused or proved nothing, in one sentence. '' otherwise.
    said: str = ""
    seconds: float = 0.0


class ProverSpend(BaseModel):
    """What the Prover was asked about, what it spent and what it handed in, for the run to say."""

    asked: int = 0
    # Notes worth a test that were not offered: their file is one no unit test reaches (``unit_testable``).
    left_out: int = 0
    steps: int = 0
    tokens: int = 0
    # Tests handed in, before code has run any of them.
    tests: int = 0
    # The token mark it was told to hand in at, when it got there (``PROVER_HAND_IN_TOKENS``); None otherwise.
    hand_in_at: int | None = None
    # Why it ended without an answer ('' when it handed one in).
    stopped: str = ""
    # Why no note was offered a test at all, when notes were worth one (the project's test script, npm).
    not_run: str = ""

    def describe(self) -> str:
        left = (
            f"{self.left_out} note(s) on a page, a route, a migration or a stylesheet were not offered to the Prover: "
            "a unit test cannot reach them."
            if self.left_out
            else ""
        )
        if self.not_run:
            return " ".join(part for part in (f"No note was offered a test: {self.not_run}.", left) if part)
        if not self.asked:
            return left
        spent = f"{self.steps} step(s), {self.tokens:,} tokens"
        if self.hand_in_at is not None:
            spent += f", told to hand in after {self.hand_in_at:,}"
        if self.tests:
            head = (
                f"The Prover handed in {self.tests} test(s) for {self.asked} note(s) ({spent}); a program runs each, "
                "and a second reading checks it, before it may back a note."
            )
        else:
            stopped = f"; it stopped: {self.stopped}" if self.stopped else ""
            head = f"The Prover handed in no test for {self.asked} note(s) ({spent}{stopped}), so no note is proven by a test."
        return " ".join(part for part in (head, left) if part)


def unit_testable(path: str) -> bool:
    """False when the path alone says no unit test of a plain function reaches the file; True when it may."""
    parts = path.strip().replace("\\", "/").lower().split("/")
    name, folders = parts[-1], parts[:-1]
    if not name:
        return True
    if _NOT_UNIT_TESTED_FOLDERS.intersection(folders) or name.endswith(_NOT_UNIT_TESTED_SUFFIXES):
        return False
    return not (_ROUTE_FILE.fullmatch(name) and (name.startswith("+") or "app" in folders))


def _flat(text: str) -> str:
    return " ".join(text.replace("’", "'").replace("“", '"').replace("”", '"').split())


def quoted_in(quote: str, texts: Sequence[str]) -> bool:
    """True when ``quote`` is in one of ``texts`` word for word (spaces and the case of letters aside)."""
    wanted = _flat(quote).strip("\"'` ").lower()
    return len(wanted) >= MIN_QUOTE_CHARS and any(wanted in _flat(text).lower() for text in texts)


def quoted_in_goal(quote: str, texts: Sequence[str]) -> bool:
    """``quoted_in`` for texts a person wrote: the goal, a behaviour, a check's description. Both sides without Markdown emphasis.

    The Reviewer is given parts of the goal without it (``contract/claims.py``), and a long part cut with "...". What is
    left has to be long enough by itself and hold words: marks alone quote nothing. Code is compared with ``quoted_in``,
    where ``*args`` is not ``args``.
    """
    said = plain(quote).strip("\"'` .…")
    return any(letter.isalnum() for letter in said) and quoted_in(said, [plain(text) for text in texts])


def refusal(proof: Proof, project_dir: Path, texts: Sequence[str], *, test_path: bool) -> str:
    """Why code will not run this test, or '' when it will. Nothing is written and nothing is run here.

    ``texts`` is the goal and the approved checks' descriptions. ``test_path`` says whether the file's
    name is a test file's (``crew/reviewer.py: is_test_path``).
    """
    file = proof.file
    if (
        not _SAFE_PATH.fullmatch(file)
        or file.startswith((".contexer/", "node_modules/", ".git/"))
        or "/node_modules/" in file
    ):
        if ".." in file.split("/") or file.startswith("/") or ":" in file:
            return "the test's path does not stay inside the project"
        return "the test's path has characters a test file's path does not need, or is in a folder that is not the project's code"
    if ".." in file.split("/"):
        return "the test's path does not stay inside the project"
    root = Path(project_dir).resolve()
    target = (root / file).resolve()
    if not target.is_relative_to(root):
        return "the test's path does not stay inside the project"
    if not test_path:
        return "the path is not a test file's (a name like x.test.js, or a folder named tests)"
    if target.exists():
        return "there is a test file at that path already, and it is never written over"
    if len(proof.code) > MAX_TEST_CHARS:
        return f"the test is too long ({len(proof.code):,} characters; at most {MAX_TEST_CHARS:,})"
    if not _ASSERTS.search(proof.code):
        return "the test does not assert anything"
    if _REACHES_OUT.search(proof.code):
        return "the test reaches for files, the environment, another program or the network, which a unit test of the code does not need"
    if not quoted_in_goal(proof.quote, texts):
        return "the quote is not a sentence of the goal or of an approved check, word for word"
    return ""


def failed_in(file: str, output: str, root: Path | str | None = None) -> bool:
    """True when what a run printed puts a failure in ``file``: on a line that says it failed, or as a place in a stack trace.

    A runner given the file may run more than it (vitest matches it as a part of a path, jest as a pattern;
    mocha and ``node --test`` also run what their own arguments name), and a file that passed is listed too,
    so its name alone shows nothing. The name may be printed without the folders a runner's own root leaves
    out, or as an absolute path (a ``file://`` URL, Windows separators): then what is in front of ``file``
    has to be the project's own folder (``root``), or ``src/tests/x.test.ts`` failing would back a note whose
    test is ``tests/x.test.ts``. With no ``root`` given, any absolute path in front of it is taken.
    """
    file = posixpath.normpath(file.strip().replace("\\", "/"))
    name = file.rsplit("/", 1)[-1]
    if not name or name == ".":
        return False
    roots = {_folder(Path(root).absolute()), _folder(Path(root).resolve())} if root is not None else set()
    token = re.compile(rf"(?<![^\s()'\"<>])([^\s()'\"<>]*?[\\/])?{re.escape(name)}(?![\w.-])(:\d+)?")
    for line in output.splitlines():
        for match in token.finditer(line):
            shown = ((match.group(1) or "").replace("\\", "/")) + name
            if shown.startswith("file://"):
                shown = shown[len("file://") :]
            shown = re.sub(r"^/(?=[A-Za-z]:/)", "", shown)  # file:///C:/p/x -> C:/p/x
            if shown.startswith("/") or re.match(r"[A-Za-z]:/", shown):
                same = shown.endswith("/" + file) and (not roots or _folder(shown[: -len(file) - 1]) in roots)
            else:
                shown = posixpath.normpath(shown)
                same = shown == file or file.endswith("/" + shown)
            if same and (match.group(2) or _FAILED_LINE.search(line)):
                return True
    return False


def _folder(path: Path | str) -> str:
    """A folder's path as a runner prints it, to compare: forward slashes, no slash at the end, any case."""
    shown = path.as_posix() if isinstance(path, Path) else path
    return shown.rstrip("/").lower()


def verdict(status: str, output: str, file: str = "", root: Path | str | None = None) -> tuple[ProofStatus, str]:
    """What a run of the test says: (``failed`` | ``passed`` | ``broken``, why it proves nothing or '').

    ``file`` is the test that was written, inside the project at ``root``: a failure backs its note only
    when it is seen in that file (``failed_in``). Another test's failure, in a run that ran more than the
    one file, proves nothing.
    """
    if status == "passed":
        return "passed", ""
    if status == "timed_out":
        return "broken", "the test did not finish in its time limit"
    if status != "failed":
        return "broken", "the test could not be run"
    if _NOT_LOADED.search(output):
        return "broken", "the test could not be loaded, so it never got as far as asserting"
    if not _ASSERTION_FAILED.search(output):
        return "broken", "the test run failed, and nothing it printed shows an assertion that did not hold"
    if file and not failed_in(file, output, root):
        return "broken", f"the test run failed, and nothing it printed shows a failure in {file}: it may be another test's"
    return "failed", ""


def write(project_dir: Path, proof: Proof) -> Path:
    target = Path(project_dir) / proof.file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(proof.code.encode("utf-8"))  # byte for byte: the same text before the repair and after it
    return target


def remove(project_dir: Path, proof: Proof) -> None:
    """Take the test out again, and the folders that were made only for it."""
    root = Path(project_dir)
    target = root / proof.file
    target.unlink(missing_ok=True)
    folder = target.parent
    while folder != root and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent
