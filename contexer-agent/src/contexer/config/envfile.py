"""What a ``.env`` file holds, with the ``${NAME}`` in its values filled in. Every read of such a file starts here.

A file can come with a checkout nobody has read, and the coding agent can write one. Two rules go by a
variable's name: what no process of the app is given (``procutil.child_env``), and that an endpoint counts
only with a key from the same file (``config/project.py: load_env_file``). A reference gives a value another
name, so it is filled in from the same file and from what the app may see, and from nothing else.
"""

from __future__ import annotations

import io
import os
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from contexer.config.project import _carries_a_credential, file_may_set
from contexer.config.user import saved_names

# The test account of the sign-in and the checks. It is typed into the app, so it is the app's to know.
_TEST_ACCOUNT = "CONTEXER_TEST_"

# What Next.js, Vite and others read before `.env` when an app is started for development; the last one wins.
BEFORE_ENV = (".env.development", ".env.local", ".env.development.local")
# An app of a monorepo is often started from the top (`npm run dev -w apps/web`) and reads the files of its own folder.
_FOLDERS_DOWN = 3
_NOT_LOOKED_IN = frozenset({"node_modules", "venv", "vendor", "dist", "build", "coverage", "target"})


class FileValues(NamedTuple):
    # What may be taken from the file. None: the name stands alone, with no `=`.
    values: dict[str, str | None]
    # Each name that is left out, and the environment's variable its value refers to. Names only.
    left_out: dict[str, str]


def file_values(content: bytes, environment: Mapping[str, str] | None = None) -> FileValues:
    """The names and values in ``content``, read from top to bottom as python-dotenv reads them.

    ``${NAME}`` and ``${NAME:-default}`` are filled in from the lines above, then from ``environment``
    (``os.environ``), then with the default or nothing. A name is left out whole, and never empty, when its value
    refers to:

    * a variable the app is not given, or one ``contexer setup`` saved;
    * a credential Contexer or the coding agent reads (``OPENAI_API_KEY``), exported or not: the rules that keep
      one out of a page or a project command know it by its name;
    * anything of the environment, when Contexer reads the name itself (a key, an endpoint, a model): such a
      setting is only what the file says, so a key that was filled in is not one the file brought;
    * a name that was left out.

    Left out and not empty, because with ``[app] pass_env`` a variable that is set wins over the file in the app's own reader (dotenv,
    Vite, Next.js): an empty one would switch a feature off without a word. An app that reads the file itself
    fills the reference in as it does without Contexer, from the environment it is given.
    """
    from dotenv.main import DotEnv
    from dotenv.variables import Variable, parse_variables

    from contexer.procutil import child_env

    environment = dict(os.environ) if environment is None else environment
    may_be_referred_to = child_env(files=True)
    values: dict[str, str | None] = {}
    left_out: dict[str, str] = {}
    from_outside: dict[str, str] = {}  # a name of the file, and a variable of the environment its value holds

    def held_back(name: str) -> bool:
        if name in environment:
            return name not in may_be_referred_to or _a_credential(name)
        return name in saved_names()  # not applied yet: the nearest .env is read before what setup saved

    text = io.TextIOWrapper(io.BytesIO(content), encoding="utf-8-sig")
    # `parse` and not `dotenv_values`: a name that is written twice has its first value for the lines in between.
    for name, written in DotEnv(None, stream=text, interpolate=False).parse():
        filled, outside, refused = "", None, None
        for part in parse_variables(written or ""):
            if not isinstance(part, Variable):
                filled += part.resolve({})
            elif part.name in left_out:
                refused = refused or left_out[part.name]
            elif part.name in values:
                filled += values[part.name] or ""
                outside = outside or from_outside.get(part.name)
            elif held_back(part.name):
                refused = refused or part.name
            else:
                filled += part.resolve(environment)
                outside = outside or (part.name if part.name in environment else None)
        if outside and _a_setting_of_contexers(name):
            refused = refused or outside
        for known in (values, left_out, from_outside):
            known.pop(name, None)  # the last line that names it counts
        if refused:
            left_out[name] = refused
        else:
            values[name] = filled if written is not None else None
            if outside:
                from_outside[name] = outside
    return FileValues(values, left_out)


def is_env_file(name: str) -> bool:
    """Whether a file with this ``name`` holds the values of an environment, whichever; an example of one does not."""
    return name == ".env" or (name.startswith(".env.") and not name.endswith((".example", ".sample", ".template")))


def env_files(folder: Path, before_env: Sequence[str] | None = BEFORE_ENV) -> Iterator[Path]:
    """The environment files an app reads by itself, in ``folder`` and the folders below it. In development, if not said;
    ``None``: those of every environment."""
    for here, below, files in os.walk(folder):
        deep = len(Path(here).relative_to(folder).parts)
        below[:] = sorted(name for name in below if deep < _FOLDERS_DOWN and not name.startswith(".") and name not in _NOT_LOOKED_IN)
        for name in (".env", *before_env) if before_env is not None else sorted(filter(is_env_file, files)):
            if name in files and (Path(here) / name).is_file():
                yield Path(here) / name


def before_env(folder: Path, mode: str = "development") -> tuple[str, ...]:
    """The files that count more than ``.env`` for the tool of the app in ``folder``, the strongest last.

    In Next.js the person's own file counts more than the one of the mode; in Vite it is the other way round. A Next.js
    project often has a config of Vite for its tests.
    """
    of_mode, own = f".env.{mode}", ".env.local"
    is_vite = any(folder.glob("vite.config.*")) and not any(folder.glob("next.config.*"))
    return (*((own, of_mode) if is_vite else (of_mode, own)), f"{of_mode}.local")


def names_before_env(folder: Path) -> dict[str, str]:
    """Each name that a file read before ``.env`` sets, and that file as ``folder`` sees it. No value."""
    from dotenv.main import DotEnv

    found: dict[str, str] = {}
    for path in env_files(folder):
        if path.name == ".env":
            continue
        try:
            text = io.TextIOWrapper(io.BytesIO(path.read_bytes()), encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for name, written in DotEnv(None, stream=text, interpolate=False).parse():
            if written is not None:
                found.setdefault(name, path.relative_to(folder).as_posix())
    return found


def _a_credential(name: str) -> bool:
    """Whether ``name`` holds a key or a token of Contexer's or the coding agent's, and not only an id or a region."""
    upper = name.upper()
    return _carries_a_credential(upper) and upper != "AWS_REGION" and not upper.endswith("_ORG_ID")


def _a_setting_of_contexers(name: str) -> bool:
    return file_may_set(name) and not name.upper().startswith(_TEST_ACCOUNT)
