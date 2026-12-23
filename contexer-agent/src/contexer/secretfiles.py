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

# Files that hold credentials by convention, in lower case.
SECRET_NAMES = frozenset({".env", ".envrc", ".npmrc", ".netrc", ".pypirc", ".git-credentials", ".dev.vars", "credentials.toml"})
# An environment's values (`.env.production`, `.dev.vars.staging`), unless the name ends as a template's does.
ENV_PREFIXES = (".env.", ".dev.vars.")
EXAMPLE_ENDINGS = (".example", ".sample", ".template")
# Keys and certificates, and an env file by another name (`production.env`).
SECRET_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx")
# SSH keys, with their `.pub` beside them. A name with no dot (`id_github`) is a key named for a host;
# `id_utils.ts` is source code.
KEY_TYPES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")


def is_secret_file(path: str) -> bool:
    """True when the file at ``path`` (in the project, either slash) holds secrets by convention.

    ``.env.example``, ``.env.sample`` and ``.env.template`` do not: they say which names an app reads, and hold no value.
    Anything under a ``.git/`` folder does: its ``config`` can hold a token in a remote's address. Compared in
    lower case, because on Windows and macOS ``.ENV`` opens ``.env``.
    """
    parts = [part for part in path.replace("\\", "/").lower().split("/") if part]
    if not parts:
        return False
    *folders, name = parts
    if ".git" in folders:
        return True
    if name in SECRET_NAMES or name.endswith(SECRET_SUFFIXES):
        return True
    if name.startswith(ENV_PREFIXES):
        return not name.endswith(EXAMPLE_ENDINGS)
    return name.startswith(KEY_TYPES) or (name.startswith("id_") and "." not in name)
