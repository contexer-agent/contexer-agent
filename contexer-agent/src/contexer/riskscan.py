"""A look at the project before a coding agent works in it: what could leak into a commit or a pull request.

A run ends in files a coding agent wrote, and with ``--pr`` in a commit that
is pushed. Two things in a project make that risky, and both can be seen
before anything is spent:

* a file that holds secrets by convention (``.env``, ``.env.*``, ``.dev.vars``,
  ``.npmrc``, a key; ``secretfiles.is_secret_file``) at the project's top that git
  does not ignore, or one anywhere that is committed already. An ``.npmrc`` also
  holds settings that are meant to be committed, so it is read, and is a risk
  only for a credential written out in it (#332);
* a secret in a committed file, or one named like a saved session or credentials
  (``auth.json``, ``cookies.txt``; ``secretfiles.named_like_a_session``, #272).

The scan reports; it never blocks a run and never prints a secret. It needs
git: a folder that is not a repository has nothing that can be committed.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel

from contexer.crew.reviewer import secret_kind
from contexer.secretfiles import is_secret_file, named_like_a_session

MAX_RISKS = 20
_SESSIONS_NAMED = 3
_MAX_FILES = 3000
_MAX_BYTES = 200_000
_SKIP_SUFFIXES = (".lock", ".min.js", ".map", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pdf")
_SKIP_NAMES = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock"}


class Risk(BaseModel):
    kind: str  # env-not-ignored | env-committed | secret-committed | session-committed
    path: str
    line: int = 0
    message: str


def _committed(path: str) -> Risk:
    return Risk(
        kind="env-committed",
        path=path,
        message=f"{path} is committed. A file of this name holds secrets, and what it holds is in the repository's "
        f"history: move the values out, add {path} to .gitignore, and change any that are real.",
    )


def _sessions(paths: list[str]) -> list[Risk]:
    """One risk for all files that are only named like a saved session: many such files hold none, so they stay one line."""
    if not paths:
        return []
    more = len(paths) - _SESSIONS_NAMED
    named = ", ".join(paths[:_SESSIONS_NAMED]) + (f" and {more} more" if more > 0 else "")
    one = len(paths) == 1
    return [
        Risk(
            kind="session-committed",
            path=paths[0],
            message=f"{named} {'is' if one else 'are'} committed, and a file of such a name often holds a saved session or credentials. "
            f"If {'this one' if one else 'one of them'} does, they are in the repository's history: take it out of git, add it to "
            ".gitignore, and change or end what is real.",
        )
    ]


# npm's settings that are a credential, by the last part of their name: `_authToken`, `//host/:_authToken`.
_NPM_CREDENTIALS = ("_authToken", "_auth", "_password", "key")
# What a `//host/:` setting may say that is no credential. Any other one is taken for one.
_NPM_HOST_SETTINGS = ("username", "email", "always-auth", "certfile", "keyfile", "cafile", "ca", "cert", "registry")
# The only names a message may hold: any other text of the file can be the credential itself.
_NPM_NAMES = {name.lower(): name for name in (*_NPM_CREDENTIALS, *_NPM_HOST_SETTINGS, "proxy", "https-proxy")}
# A value that is only a reference: `${NAME}`, `${NAME?}`, `${NAME-}`. One with a fallback written in it is not.
_REFERENCE = re.compile(r"\$\{\w+(?:\?|:?-)?\}")
_NPM_TOKEN = re.compile(r"\bnpm_[A-Za-z0-9]{30,}")
_ADDRESS = re.compile(r"(?:^|:)//([^\s\"']+)")
# In a comment: words that stand where a credential goes, not one.
_STAND_IN = re.compile(r"(?i)your|token>|changeme|placeholder|example_|xxx|\.\.\.|:pass(?:word)?@|=(?:token|password|secret)$")


def _address_credential(text: str) -> bool:
    """Whether an address in ``text`` (its references taken out) has a password, or a token for its user."""
    for rest in _ADDRESS.findall(text):
        host, _, path = rest.partition("/")
        if "@" in host:
            user, _, password = host.rpartition("@")[0].partition(":")
        elif ":" in host and "@" in path and not host.startswith("["):  # a password with a `/` in it
            user, _, after = rest.partition(":")
            password, _, behind = after.partition("@")
            if after.partition("/")[0].isdigit() and "." not in behind.partition("/")[0]:
                continue  # a port, and a scope in the path: `host:8443/@acme/`
        else:
            continue
        if password or (len(user) >= 16 and any(c.isdigit() for c in user) and "%40" not in user):
            return True
    return False


def _npmrc(file: Path) -> tuple[int, str] | None:
    """The line and the place of the first credential written out in an ``.npmrc``; None when it has none.

    The place is a name of ``_NPM_NAMES`` in quotes, or "a setting": no text of the file is returned, because
    a token can stand where a name belongs. (0, '') for a file that cannot be read: its name decides.
    """
    try:
        if file.stat().st_size > _MAX_BYTES:
            return 0, ""
        text = file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return 0, ""
    if "\0" in text:  # not UTF-8 text: npm's names would not be found in it
        return 0, ""
    for number, raw in enumerate(text.splitlines(), 1):
        line = _REFERENCE.sub("", raw).strip()
        comment = line.startswith(("#", ";"))
        line = line.lstrip("#; \t")
        name, _, value = line.partition("=")
        name = name.strip().strip("\"'").removesuffix("[]")
        setting = name.rsplit(":", 1)[-1].lower()
        value = re.split(r"\s[#;]", value, maxsplit=1)[0].strip().strip("\"'")
        secret = setting in map(str.lower, _NPM_CREDENTIALS) or (
            not comment and name.startswith("//") and setting not in _NPM_HOST_SETTINGS
        )
        written_out = (secret and bool(value)) or _address_credential(name) or _address_credential(value)
        if comment and written_out:  # prose about a setting is no credential; one commented out still is
            written_out = not _STAND_IN.search(line) and not re.search(r"\s", value)
        if written_out or secret_kind(line) or _NPM_TOKEN.search(line):
            known = _NPM_NAMES.get(setting)
            return number, (f"`{known}`" if known else "a setting") + (" in a comment" if comment else "")
    return None


def _secret_file(project: Path, path: str) -> Risk | None:
    """The risk of a committed file that holds secrets by its name; None for an ``.npmrc`` with no credential in it."""
    if path.rsplit("/", 1)[-1].lower() != ".npmrc":
        return _committed(path)
    found = _npmrc(project / path)
    if found is None:
        return None
    line, setting = found
    if not line:
        return _committed(path)
    return Risk(
        kind="env-committed",
        path=path,
        line=line,
        message=f"{path}:{line} has a credential written out in {setting}, and the file is committed, so it is in the "
        "repository's history: put a ${NAME} reference in its place, and change the credential if it is real.",
    )


def scan_project(project_dir: str | Path) -> list[Risk]:
    """The risks in ``project_dir``, the same order every time. Empty when it is not a git repository."""
    project = Path(project_dir).resolve()
    if _git(project, "rev-parse", "--is-inside-work-tree") != "true":
        return []
    tracked = [line for line in (_git(project, "ls-files", "-z") or "").split("\0") if line]
    tracked_set = set(tracked)
    risks: list[Risk] = []

    try:
        here = sorted(p.name for p in project.iterdir() if p.is_file() and is_secret_file(p.name))
    except OSError:
        here = []
    for name in here:
        if name in tracked_set:
            risk = _secret_file(project, name)
            if risk is not None:
                risks.append(risk)
        elif name.lower() == ".npmrc" and _npmrc(project / name) is None:
            continue  # settings only: it is meant to be committed
        elif _git(project, "check-ignore", "--quiet", name) is None:
            risks.append(
                Risk(
                    kind="env-not-ignored",
                    path=name,
                    message=f"{name} is not ignored by git, so a commit could include it. Add it to .gitignore.",
                )
            )

    for path in tracked[:_MAX_FILES]:
        if len(risks) >= MAX_RISKS:
            break
        name = path.rsplit("/", 1)[-1]
        if is_secret_file(path):
            risk = _secret_file(project, path) if "/" in path else None  # one at the top was named above
            if risk is not None:
                risks.append(risk)
            continue
        if name in _SKIP_NAMES or name.endswith(_SKIP_SUFFIXES):
            continue
        file = project / path
        try:
            if not file.is_file() or file.stat().st_size > _MAX_BYTES:
                continue
            lines = file.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for number, text in enumerate(lines, 1):
            found = secret_kind(text)
            if found:
                risks.append(
                    Risk(
                        kind="secret-committed",
                        path=path,
                        line=number,
                        message=f"{path}:{number} holds what looks like a secret ({found}), and it is committed. "
                        "Read it from the environment, and change the value if it is real.",
                    )
                )
                break  # one line per file is enough to send a person there
    # Names alone come last and do not count toward the limit: they must not push out a secret that was found.
    found_in = {risk.path for risk in risks}
    return risks[:MAX_RISKS] + _sessions([path for path in tracked if path not in found_in and named_like_a_session(path) and not is_secret_file(path)])


def _git(cwd: Path, *args: str) -> str | None:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        out = subprocess.run(
            ["git", *args], cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip("\n") if out.returncode == 0 else None
