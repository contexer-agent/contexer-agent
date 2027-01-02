"""Which files of a project hold secrets: the one rule (#228).

Every place that keeps a file away from a model, an upload or the list of files the coding agent is shown asks
:func:`is_secret_file`: the snapshots, and so every diff, revert and hand-over (``checkpoint/shadow.py``), the
reset preview and the ``upload`` step (``left_out`` there), what a turn changed that no snapshot holds
(``checkpoint/outside.py``), the scan before a push (``crew/reviewer.py: prescan``), the read tools of Contexer's own agents (``crew/readtools.py``), the map of the
repository, the list of key files and the risk scan. There were several lists, and the narrowest guarded the
reset preview: ``.env.development`` named by a reset command went to the Intent agent.

It lives here, at the bottom of the package (``docs/decisions/0004-where-code-lives.md``), because the risk
scan beside it needs it too and may import nothing above it.
"""

from __future__ import annotations

import re

# Files that hold credentials by convention, in lower case.
SECRET_NAMES = frozenset(
    {".env", ".envrc", ".npmrc", ".netrc", ".pypirc", ".pgpass", ".git-credentials", ".dev.vars", "credentials.toml"}
)
# An environment's values (`.env.production`, `.dev.vars.staging`), unless the name is a template's.
ENV_PREFIXES = (".env.", ".dev.vars.")
# A template says which names an app reads and holds no value: `.env.example`, `.env.example.local`, `example.env`.
_TEMPLATE_WORDS = frozenset({"example", "sample", "template"})
_TEMPLATE_ENDINGS = (".dist", ".schema", ".defaults", ".d.ts")
# Keys and certificates, and an env file by another name (`production.env`).
SECRET_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx", ".jks")
# What an editor or a person adds to the name of a file it copies: `.npmrc.bak` holds what `.npmrc` does.
_BACKUP = re.compile(r"(?:\.bak|\.old|\.orig|~)$")
# SSH keys: the name itself, its `.pub`, and one named for a host or a person (`id_rsa_work`, `id_ed25519.old`).
KEY_TYPES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
# `id_rsa_helper.ts` and `id_ed25519_test.go` are source code about keys.
_SOURCE = frozenset(
    "ts tsx mts cts js jsx mjs cjs vue svelte py pyi go rs rb php java kt kts scala swift c h cc cpp hpp cs m mm dart ex exs "
    "lua sql sh bash zsh ps1 bat html css scss less md mdx rst snap".split()
)
# A file with no ending in one of these is a program or source, not a key: `bin/id_gen`.
_PROGRAM_FOLDERS = frozenset({"bin", "sbin", "cmd", "scripts", "tools", "src", "lib"})


def is_template(name: str) -> bool:
    """True for the name of an env file that holds no value (``.env.example``, ``.env.d.ts``, ``sample.env``)."""
    low = name.lower()
    if low.startswith(ENV_PREFIXES):
        return low.endswith(_TEMPLATE_ENDINGS) or not _TEMPLATE_WORDS.isdisjoint(low.split("."))
    return low.endswith(".env") and low.removesuffix(".env") in _TEMPLATE_WORDS


def is_secret_file(path: str) -> bool:
    """True when the file at ``path`` (in the project, either slash) holds secrets by convention.

    A template (:func:`is_template`) does not. A backup of a secret file does (``.npmrc.bak``, ``server.key~``).
    Anything under a ``.git/`` folder does: its ``config`` can hold a token in a remote's address. Compared in
    lower case, because on Windows and macOS ``.ENV`` opens ``.env``.
    """
    parts = [part for part in path.replace("\\", "/").lower().split("/") if part]
    if not parts:
        return False
    *folders, name = parts
    if ".git" in folders:
        return True
    while _BACKUP.search(name):
        name = _BACKUP.sub("", name)
    if is_template(name):
        return False
    if name in SECRET_NAMES or name.endswith(SECRET_SUFFIXES) or name.startswith(ENV_PREFIXES):
        return True
    if name.startswith(KEY_TYPES):
        return name.rpartition(".")[2] not in _SOURCE if "." in name else not _is_program(name, folders)
    return name.startswith("id_") and "." not in name and not _is_program(name, folders)


# What tools call a saved session or an account's credentials, without `-`, `_` and the dot in front.
_SESSION_NAMES = frozenset(
    {"auth.json", "cookies.txt", "cookies.json", "credentials.json", "storagestate.json", "serviceaccount.json", "serviceaccountkey.json"}
)
# `locales/en/auth.json` is the text of a sign-in page, and so is `content/de/auth.json`: a folder named as a language.
_TEXT_FOLDERS = frozenset("i18n intl lang langs language languages locale locales messages translation translations".split())
_LANGUAGE_FOLDER = re.compile(
    r"(ar|bg|bn|ca|cs|da|de|el|en|es|et|fa|fi|fr|he|hi|hr|hu|id|it|ja|ko|lt|lv|ms|nb|nl|no|pl|pt|ro|ru|sk|sl|sr|sv|th|tr|uk|ur|vi|zh)"
    r"([-_]([a-z]{2}|[a-z]{4}|419))?"
)
# In a `.auth/` folder, where a browser's state is kept, these are no state.
_SETTINGS = frozenset({"package", "tsconfig", "jsconfig"})


def named_like_a_session(path: str) -> bool:
    """True when the file at ``path`` is named like a saved session or credentials (``auth.json``, ``cookies.txt``).

    Only for a warning that a person reads (``riskscan.py``): many such files hold neither, so nothing is kept
    away from an agent, a snapshot or a commit for it. That is :func:`is_secret_file`.
    """
    *folders, name = [part for part in path.replace("\\", "/").lower().split("/") if part] or [""]
    words = re.split(r"[._-]", name)
    if "schema" in words or not _TEMPLATE_WORDS.isdisjoint(words):
        return False
    if name.endswith(".json") and any(
        _LANGUAGE_FOLDER.fullmatch(folder) or not _TEXT_FOLDERS.isdisjoint(re.split(r"[._-]", folder)) for folder in folders
    ):
        return False
    plain = re.sub(r"[-_]", "", name).lstrip(".")
    state = ".auth" in folders and words[0] not in _SETTINGS
    return plain in _SESSION_NAMES or (name.endswith(".json") and (plain.startswith("clientsecret") or state))


def _is_program(name: str, folders: list[str]) -> bool:
    return name not in KEY_TYPES and bool(folders) and folders[-1] in _PROGRAM_FOLDERS
