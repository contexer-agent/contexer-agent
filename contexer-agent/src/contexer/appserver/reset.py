"""``[app] reset``: put the app's server-side data back before each check.

Every check gets a fresh browser, but they all talk to the same running app,
so data one check saves on the server (a message, an order, a user) is still
there for the next. A reset command, such as ``npm run db:reset`` or
``curl -X POST {url}/api/test/reset``, makes each check start from the same
data. It must leave the ``[auth]`` test account in place.

``[app.data]`` names more such commands. A check that says ``"data": "<name>"`` starts from that
command instead of the default one, so one run can check two states of a page.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from urllib.parse import urlparse

from contexer.addresses import without_credentials_in
from contexer.appserver.detect import shell_argv
from contexer.checkpoint.shadow import ignored_by_git, left_out
from contexer.config.project import pass_env_hint, then_say
from contexer.procutil import ProcessTree, child_env, run_tree
from contexer.verification.checks import masked_first

RESET_TIMEOUT_SECONDS = 120.0
# Files the command names that are left out are named, this many of them.
_MAX_LEFT_OUT = 5


def reset_command(template: str, url: str) -> str:
    """Fill ``{url}`` (no trailing slash) and ``{port}`` from the running app."""
    port = urlparse(url).port
    return template.replace("{url}", url.rstrip("/")).replace("{port}", str(port or ""))


# How much of a file the reset command names is shown to the Intent agent, and of how many files.
START_DATA_CHARS = 4000
START_DATA_FILES = 2
# And of all files together, the default's and every named data set's: the prompt does not grow with their number.
START_DATA_TOTAL = 3 * START_DATA_CHARS
_WORD = re.compile(r"""[^\s"'=<>|;&()]+""")


def starting_data(project: Path, template: str | None, data: Mapping[str, str] | None = None) -> str:
    """The reset command and the files in the project it names: the data every check starts from.

    ``data`` is ``[app.data]``, the starting data a check can name instead: each is listed the same way,
    by name, so the Intent agent can write a check for a state the default data never shows.

    Seen in a field test: the goal quoted sentences with the values of the seeded test account
    ("HbA1c of 6.1 % ..."), the seed file was named in ``[app] reset``, and the Intent agent, never shown
    it, wrote the sentences as templates no check could expect. A word of the command is read as a file
    only when it is an existing file under the project, and never when it holds secrets or local data
    (``.env.development``, ``*.db``; ``checkpoint/shadow.py: left_out``) or git ignores it: such a file is
    named as left out, and none of it is shown (#228). The command is not run here.
    """
    command = (template or "").strip()
    named = {name: text.strip() for name, text in (data or {}).items() if text.strip()}
    if not command and not named:
        return ""
    left = [START_DATA_TOTAL]  # file text still to show, over the default and every named data set together
    parts: list[str] = []
    if command:
        parts += [
            "Before every check the project runs this command to put the app's data back, so what it loads is "
            "the data every check starts from:",
            f"  {command}",
            *_file_parts(Path(project), command, left),
        ]
    if named:
        parts += [""] if parts else []
        parts.append(
            'The project also names other starting data. A check that says "data": "<name>" starts from that data: '
            "its command runs before the check instead of the one above."
            if command
            else 'The project names starting data. A check that says "data": "<name>" starts from that data: its '
            "command runs before the check. A check that names none starts from whatever the app holds."
        )
        for name, text in named.items():
            parts += ["", f'"data": "{name}" runs:', f"  {text}", *_file_parts(Path(project), text, left)]
    return "\n".join(parts)


# A file with data in it by its ending, or by what it is called: a command can name the app's own program or its settings too.
_DATA_ENDS = (".sql", ".csv", ".tsv", ".jsonl", ".ndjson")
_CALLED_DATA = re.compile(r"seed|fixture|sample|testdata", re.IGNORECASE)


def data_files(project: Path, template: str | None, data: Mapping[str, str] | None = None) -> list[str]:
    """The files of the project that ``[app] reset`` and ``[app.data]`` name and that hold the data the checks start from (#354)."""
    commands = [text for text in (template, *(data or {}).values()) if text and text.strip()]
    named = {name for command in commands for name, _path in _named_files(Path(project), command)[0]}
    return sorted(name for name in named if name.lower().endswith(_DATA_ENDS) or _CALLED_DATA.search(name))


def data_changed_line(files: Sequence[str]) -> str:
    """What a run says when its change holds such files; '' for none. Nothing is put back: a feature may need another column in them."""
    if not files:
        return ""
    named = ", ".join(files[:_MAX_LEFT_OUT]) + (f" and {len(files) - _MAX_LEFT_OUT} more" if len(files) > _MAX_LEFT_OUT else "")
    return (
        f"The coding agent changed {named}, the data that [app] reset puts in before every check. The checks may pass on rows it wrote "
        "for them: read that part of the change."
    )


def _file_parts(project: Path, command: str, left: list[int]) -> list[str]:
    """The files ``command`` names, as lines to show; ``left[0]`` is the file text that may still be shown."""
    parts: list[str] = []
    named, kept_out = _named_files(project, command)
    if kept_out:
        # Said, so the Intent agent does not take the data for missing; never a word of what is in them.
        shown = ", ".join(kept_out[:_MAX_LEFT_OUT]) + (f" and {len(kept_out) - _MAX_LEFT_OUT} more" if len(kept_out) > _MAX_LEFT_OUT else "")
        parts += ["", f"The command also names {shown}, left out here: a secret, local data or a file git ignores is never shown."]
    for name, path in named[:START_DATA_FILES]:
        try:
            text = path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        if "\x00" in text:  # not a text file
            continue
        if left[0] <= 0:
            parts += ["", f"{name}, which the command names, is not shown: enough starting data is shown above."]
            continue
        shown = min(START_DATA_CHARS, left[0])
        left[0] -= min(shown, len(text))
        if len(text) > shown:
            from contexer.browser.tools import project_masker  # it imports the runner

            text = project_masker(project)(text)
        cut = f"\n[cut: the first {shown} of {len(text)} characters]" if len(text) > shown else ""
        parts += ["", f"{name}, which the command names:", text[:shown].rstrip() + cut]
    return parts


def unknown_data(name: str, defined: Iterable[str]) -> str:
    """Why a check that starts from ``name`` cannot run in a project that defines ``defined``."""
    names = ", ".join(sorted(defined))
    has = f"it defines: {names}" if names else "it defines no starting data"
    return f'the project has no starting data named "{name}" under [app.data] in contexer.toml ({has})'


def _named_files(project: Path, command: str) -> tuple[list[tuple[str, Path]], list[str]]:
    """The words of ``command`` that are files inside ``project``: those that may be shown, as (path in the
    project, file), and the paths of those that may not (``left_out``, or ignored by git)."""
    root = project.resolve()
    found: dict[str, Path] = {}
    kept_out: list[str] = []
    for word in _WORD.findall(command):
        if ":" in word[2:]:  # past a drive letter a colon names a stream of a file on Windows, or it is no path
            continue
        try:
            path = (root / word).resolve()
            inside = path.is_relative_to(root) and path.is_file()
        except (OSError, ValueError):  # a word no path can be made of
            continue
        if not inside:
            continue
        name = path.relative_to(root).as_posix()
        if left_out(name):
            kept_out.append(name)
        else:
            found.setdefault(name, path)
    ignored = ignored_by_git(root, list(found))  # `.env.test` by another name, a local export of real data
    kept_out += [name for name in found if name in ignored]
    return [(name, path) for name, path in found.items() if name not in ignored], list(dict.fromkeys(kept_out))


def run_reset(
    command: str,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout: float = RESET_TIMEOUT_SECONDS,
    started: list[ProcessTree] | None = None,
) -> str | None:
    """Run the reset command; ``None`` when it succeeded, else why it did not.

    The command runs through a shell, so the limit ends the whole tree (``procutil.run_tree``): a reset
    that goes on after its limit changes the app's data under the checks that follow. ``started`` is given
    the tree, so a run that is stopped while it waits here can end the command.
    """
    shown = masked_first(without_credentials_in(command))  # `{url}` in it is the app's address as it was given
    try:
        proc = run_tree(
            shell_argv(command),
            cwd,
            child_env(env),  # the command is the project's, the code it runs may be the agent's
            timeout=timeout,
            started=started,
        )
    except subprocess.TimeoutExpired:
        return f"`{shown}` did not finish within {timeout:.0f}s"
    except OSError as exc:
        return f"`{shown}` could not start: {without_credentials_in(str(exc))}"
    if proc.returncode != 0:
        printed = proc.stdout.decode("utf-8", errors="replace")
        said = _first_lines(without_credentials_in(printed))
        return then_say(f"`{shown}` exited with code {proc.returncode}" + (f": {said}" if said else ""), pass_env_hint(f"{command}\n{printed}", cwd, env))
    return None


def _first_lines(output: str, head: int = 2, tail: int = 2, chars: int = 200) -> str:
    """The first lines a failed command printed and its last: npm says why first, a traceback last.

    Only the last 300 characters were kept, and npm's "Missing script" is its first line (REL-26).
    """
    lines = [line.strip() for line in masked_first(output).strip().splitlines() if line.strip()]
    kept = lines if len(lines) <= head + tail else [*lines[:head], "...", *lines[-tail:]]
    return " | ".join(line if len(line) <= chars else line[: chars - 3] + "..." for line in kept)
