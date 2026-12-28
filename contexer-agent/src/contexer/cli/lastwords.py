"""What an app or a service that did not start said last, under the reason, for a terminal (#536).

A terminal can be the public log of a CI job, so this is held to more than ``server.log`` in the run folder: no value of
the project's environment files and of ``[app.env]``, nothing that is written like a secret, and a line that cannot be
masked for certain is left out. All of it on whole lines, before one is cut. And the lines have to be the ones that name
the cause: what a package manager adds below them and the frames of a stack are not.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from rich.console import Console
from rich.padding import Padding
from rich.text import Text

from contexer.browser.tools import _SECRET_NAME, _is_plain
from contexer.cli import term
from contexer.config.envfile import env_files, file_values, is_env_file
from contexer.config.project import ProjectConfigError, load_project_config
from contexer.crew.transcript import Masker
from contexer.oneline import shorten
from contexer.verification.checks import MASK
from contexer.workflow.workspaces import folders_above

_LINES = 20
_WIDTH = 200


@dataclass(frozen=True)
class LastWords:
    """The lines to show, masked. ``left_out``: what is not shown, and why, in a sentence without its full stop."""

    lines: list[str] = field(default_factory=list)
    left_out: str = ""


def last_words(printed: str, project: Path | None) -> LastWords:
    """The end of what a program ``printed`` that did not start, as a terminal may show it. ``project``: whose secrets those are."""
    if not printed.strip():
        return LastWords()
    masked = _masker(project)
    if masked is None:
        return LastWords(left_out="What it printed is not shown: an environment file or contexer.toml cannot be read, and it may hold a secret")
    chosen = _the_cause([line.rstrip() for line in masked(printed) if line.strip()])
    left_out = "A line that may hold a secret is not shown" if _LEFT_OUT in chosen else ""
    return LastWords([shorten(line, _WIDTH) for line in chosen if line != _LEFT_OUT], left_out)


def say_why(console: Console, project: Path | None, printed: str, advice: str = "", file: Path | None = None, indent: int = 4) -> None:
    """Under the reason an app or a service did not start: what it said last, and ``advice`` where nothing could be started.

    Text and never markup. ``file`` has all that the program printed.
    """
    words = last_words(printed, project)

    def put(text: str, more: int = 0, style: str = "") -> None:
        console.print(Padding(Text(term.inert(text), style=style, overflow="fold"), (0, 0, 0, indent + more), expand=False))

    if words.lines:
        put(f"The end of {term.path(file)}:" if file is not None else "It printed last:", style="dim")
    for line in words.lines:
        put(line, 2)
    if words.left_out:
        put(f"{words.left_out}.{f' {term.path(file)} has all it printed.' if file is not None else ''}", style="dim")
    for line in advice.splitlines():
        put(line)


# -- the secrets ---------------------------------------------------------------------------------------------

# A line that is not shown. No program prints it: a NUL is dropped before a line comes here.
_LEFT_OUT = "\0"
_KEY_STARTS, _KEY_ENDS = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY"), re.compile(r"-----END [A-Z ]*PRIVATE KEY")
_SAYS_NOTHING = re.compile(r"(?:true|false|none|null|undefined|•+)", re.IGNORECASE)
_AT_HOME = re.compile(r"(?:https?://)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d+)?/?")
# How a secret is written that nobody named here: a header, and a value beside a name that says what it is.
_HEADER = re.compile(r"(\b(?:[Bb]earer|BEARER)\s+|\b(?:[Bb]asic|BASIC)\s+(?=[\w+/]*[A-Z0-9=]))[\w.~+/=-]{6,}")
# A key that says itself what it is: Stripe's, and a JSON Web Token.
_KEY = re.compile(r"(?<![A-Za-z0-9_])(?:[sr]k_(?:live|test)_|whsec_)[\w+/=]{4,}|(?<![\w-])eyJ[\w-]{5,}\.[\w-]{5,}(?:\.[\w-]*)?")
_NAME = re.compile(r"[\w.-]+")
_SAYS_SECRET = re.compile(r"pass|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|session|signature|jwt|otp|pwd", re.IGNORECASE)
# A long line can be one word with such a name again and again. So what follows one is looked at once, or 4,000 letters of it.
_ITS_VALUE = re.compile(
    r"=([^\s&;,\"'<>)\]}]+|\"[^\"]*\"|'[^']*')|\\*[\"']?\s*(?:=>|[:=])\s*\\*(\"[^\"]*\"|'[^']*'|(?=[^\s,;}\"'\d]{0,4000}+\d)"
    r"[^\s,;}\"']{6,4000}+(?:(?=\s*(?:[,;}]|$))|[^\s,;}\"']++))"
)
# Between the characters of a value these hide it from a search, and a terminal or a reader puts it together again.
_UNSEEN = re.compile(r"[\x01-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
# `KEYCLOAK_PORT`, `TOKEN_TTL`, `MAX_TOKENS`: a number that is no secret, whatever else the name says.
_NAMES_A_NUMBER = re.compile(r"(?:PORT|TOKENS|TTL|LENGTH|SIZE|LIMIT|TIMEOUT|AGE|COUNT|SECONDS|MINUTES|HOURS|DAYS|ROUNDS|EXPIR\w*)$")


def _masker(project: Path | None) -> Callable[[str], list[str]] | None:
    """What turns a text into its lines, masked; None when the project's secrets cannot be read, so that none can be told."""
    # Only here: it brings a model package with it, and `contexer hook` and `mcp`, which load this file, have to be quick.
    from contexer.crew.reviewer import secret_kind

    named = _named_values(project)
    if named is None:
        return None
    anywhere: list[str] = []
    words: list[str] = []  # a password that is a word people write: masked where it stands alone, and not inside another
    unsure: list[str] = []  # one that is too short, or a small number: a line with it is not shown
    for name, value in named:
        for line in [value, *(value.splitlines() if "\n" in value else ())]:
            line = line.strip()
            if line.isdigit() and _NAMES_A_NUMBER.search(name.upper()):
                continue
            if not _is_plain(line):
                if _SECRET_NAME.search(name.upper()) or not _AT_HOME.fullmatch(line):
                    anywhere.append(line)
            elif line and _SECRET_NAME.search(name.upper()) and not _SAYS_NOTHING.fullmatch(line):
                (unsure if len(line) < 4 or line.isdigit() else words).append(line)
    masker, word, short = Masker(anywhere), _alone(words), _alone(unsure)

    def hidden(line: str) -> bool:
        """Whether a value is left in a line that was masked, written in a way that the search for it does not reach."""
        return any(seen != line and masker.text(seen) != seen for seen in (unquote(line), _UNSEEN.sub("", line)))

    def masked(printed: str) -> list[str]:
        lines, in_a_key = [], False
        for line in printed.replace("\0", "").splitlines():
            in_a_key = in_a_key or _KEY_STARTS.search(line) is not None
            ends_a_key, has_short = _KEY_ENDS.search(line) is not None, short.search(line) is not None
            line = _KEY.sub(MASK, _HEADER.sub(rf"\1{MASK}", word.sub(MASK, masker.text(line))))
            line = _without_what_names_say(line)
            lines.append(_LEFT_OUT if in_a_key or has_short or hidden(line) or secret_kind(line) else line)
            in_a_key = in_a_key and not ends_a_key
        return lines

    return masked


def _without_what_names_say(line: str) -> str:
    """``line`` with the values masked that stand beside a name like `token`. Name by name, and not in one search: a line of
    minified code, which Node prints above an error, can be one word of a hundred thousand letters, and that took minutes."""
    parts, at = [], 0
    for name in _NAME.finditer(line):
        value = _ITS_VALUE.match(line, name.end()) if name.start() >= at and _SAYS_SECRET.search(name[0]) else None
        if value is None or value.lastindex is None:
            continue
        said = value[value.lastindex].strip("\"'")
        if not _SAYS_NOTHING.fullmatch(said) and not (said.isdigit() and _NAMES_A_NUMBER.search(name[0].upper())):
            parts += [line[at : value.start(value.lastindex)], MASK]
            at = value.end()
    return "".join([*parts, line[at:]])


def _alone(values: list[str]) -> re.Pattern[str]:
    return re.compile("|".join(rf"(?<!\w){re.escape(value)}(?!\w)" for value in values) or r"(?!)")


def _named_values(project: Path | None) -> list[tuple[str, str]] | None:
    """What the app of ``project`` may know that nobody else is to read, by name; None when a file of it cannot be read. Where
    no project is known, what the environment has. There a name has to say that it is a secret, or the value is an address with
    a password in it: then that alone."""
    given: list[Mapping[str, str | None]] = [{name: value for name, value in os.environ.items() if len(value) > 5 and _SECRET_NAME.search(name.upper())}]
    try:
        if project is not None:
            above = [file for folder in folders_above(project) for file in folder.glob(".env*") if is_env_file(file.name) and file.is_file()]
            given += [file_values(file.read_bytes()).values for file in (*env_files(project, None), *above)]
            app = load_project_config(project).app
            given += [app.env, *(service.env for service in app.services)]
    except (OSError, ValueError, ProjectConfigError):
        return None
    named = [(name, value) for values in given for name, value in values.items() if value]
    return named + [(f"{name}_PASSWORD", password) for name, value in [*named, *os.environ.items()] for password in _in_its_address(value)]


def _in_its_address(value: str) -> set[str]:
    """The password in ``value`` when that is an address with one, as it is written there and as it is sent: a program names it alone."""
    try:
        password = urlsplit(value).password if "@" in value else None
    except ValueError:
        return set()
    return {password, unquote(password)} if password else set()


# -- the lines -----------------------------------------------------------------------------------------------

# What a package manager says of a script that ended, below what the script said itself.
_MANAGER = re.compile(
    r"\s*npm (?:ERR!|(?:error|warn|notice|info)\b).*|\s*(?:ELIFECYCLE|ERR_PNPM_\w+)\b.*|error Command failed with exit code \d+\.?|error: script \"[^\"]*\" .*"
    r"|info Visit https://yarnpkg\.com/.*",
    re.IGNORECASE,
)
_ECHO = re.compile(r"> .*|\$ .*|yarn run v.*")  # the script as npm, pnpm and yarn print it before they run it
# Node, Java and C#; Java's rest; Ruby; PHP; Rust; Go's places. Not Python's: its last line is the cause.
_FRAME = re.compile(
    r"\s+at \S.*|\s*\.{3} \d+ (?:more|common frames omitted)|\s*from \S+:\d+:in\b.*|(?:PHP )?Stack trace:|\s*#\d+ .*|PHP +\d+\. .*|\s+thrown in \S.* on line \d+"
    r"|\s+\d+: +(?:0x[0-9a-f]+ - \S.*|<.+>::\S.*|\S*::\S.*|_*(?:main|start|clone\d*|libc_start\w*|rust_\w+)|<unknown>)|stack backtrace:|note: .*RUST_BACKTRACE.*|goroutine \d+ .*:|created by \S.*|exit status \d+|\s+\S+\.go:\d+(?: \+0x[0-9a-f]+)?"
)
_GO_PLACE = re.compile(r"\s+\S+\.go:\d+(?: \+0x[0-9a-f]+)?")
_CAUSE = re.compile(
    r"(?:Error|Exception)\b|\berror\b|\bpanic(?:ked)?\b|\bfatal\b|\bcannot find\b|\bnot found\b|address already in use|\bis not recognized\b|could not connect"
    r"|no such file",
    re.IGNORECASE,
)


def _the_cause(lines: list[str]) -> list[str]:
    """The last lines, without what stands between them and the cause; the line that names it first when it is further up."""
    own = [line for line in lines if not _MANAGER.fullmatch(line)]
    if all(_ECHO.fullmatch(line) for line in own):  # it said nothing itself: the package manager's own trouble is the cause
        own = lines
    rest = [line for n, line in enumerate(own) if not _FRAME.fullmatch(line) and not (n + 1 < len(own) and _GO_PLACE.fullmatch(own[n + 1]))] or own
    shown = rest[-_LINES:]
    at = next((n for n in reversed(range(len(rest))) if _CAUSE.search(rest[n])), None)
    return shown if at is None or at >= len(rest) - len(shown) else [rest[at], "...", *rest[2 - _LINES :]]
