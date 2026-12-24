"""Which names of the ``[auth]`` sign-in a CI job may be given from the repository's secrets.

``contexer.toml`` is text from the project, and a name taken from it is written into a workflow file and into
``${{ secrets.NAME }}``. So only what is a secret name on GitHub is let through, and none that would change how
the job itself runs or that a sign-in may not type. Names only: no value is read here.
"""

from __future__ import annotations

import re

from contexer.config.project import AuthSettings, _steers
from contexer.verification.checks import _never_typed

# GitHub: letters, digits and underscores, not starting with a digit. `fullmatch`, so a line end is no part of one.
_SECRET_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*", re.ASCII)
# GitHub refuses a secret whose name starts with GITHUB_; the runner sets the other two for itself.
_RUNNER_PREFIXES = ("GITHUB_", "RUNNER_", "ACTIONS_")
# An unset secret is an empty value: these, empty or not, would break or steer every step of the job.
_JOB_NAMES = frozenset({"CI", "HOME", "BASH_ENV", "ENV", "IFS", "TMPDIR"})


def ci_secret_names(auth: AuthSettings | None) -> tuple[list[str], list[str]]:
    """The ``${NAME}`` names the sign-in types, as (may be passed from a repository secret, may not)."""
    passed: list[str] = []
    refused: list[str] = []
    for name in auth.as_check().secrets() if auth is not None else []:
        (passed if _may_pass(name) else refused).append(name)
    return passed, refused


def _may_pass(name: str) -> bool:
    upper = name.upper()
    return (
        _SECRET_NAME.fullmatch(name) is not None
        and not upper.startswith(_RUNNER_PREFIXES)
        and upper not in _JOB_NAMES
        and not _steers(name)
        and not _never_typed(upper)
    )
