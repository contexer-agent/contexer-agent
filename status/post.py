"""Post the ``contexer/acceptance`` commit status of a replay that has already ended.

Run by ``action.yml`` in a step after the replay, and by ``status/action.yml`` in a job of its own. It is the
only code of the gate that is given the token, so it stands alone: Python's standard library, nothing of the
project, nothing installed. Only a replay that ended well and said ``pass`` is a success; an empty or unknown
outcome, a crash, a cancelled job or a job that never ran is an ``error``.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

# The same two as in contexer/github/status.py; tests/test_gate_token.py holds them together.
CONTEXT = "contexer/acceptance"
STATES = {"pass": "success", "fail": "failure", "needs_action": "failure", "error": "error"}
LIMIT = 140  # characters in a description, GitHub's rule


def decide(outcome: str, result: str, description: str) -> tuple[str, str]:
    """The state and the description. ``result`` is the runner's own word for how the step or the job ended."""
    if outcome not in STATES:
        return "error", f"Could not verify: the gate gave no outcome (it ended: {result or 'unknown'})"
    if outcome == "pass" and result != "success":
        return "error", f"Could not verify: the gate's job did not end well (it ended: {result or 'unknown'})"
    text = " ".join(description.split()) or f"Contexer acceptance gate: {outcome}"
    return STATES[outcome], text if len(text) <= LIMIT else text[: LIMIT - 3] + "..."


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the token along; the answer is then an HTTPError like any refusal."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def post(state: str, description: str) -> str | None:
    """Post it; None when GitHub took it, else why not, never with the token in the words."""
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token or not token.isascii() or not token.isprintable() or " " in token:
        return "no usable github-token"
    repo, sha = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("CONTEXER_SHA", "")
    if not repo or not sha:
        return "the repository or the commit is not known"
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    payload = {"state": state, "context": CONTEXT, "description": description}
    if run := os.environ.get("GITHUB_RUN_ID"):
        payload["target_url"] = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com').rstrip('/')}/{repo}/actions/runs/{run}"
    request = urllib.request.Request(
        f"{api}/repos/{repo}/statuses/{sha}",
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "contexer-acceptance-gate",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="POST",
    )
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=20):
            return None
    except urllib.error.HTTPError as exc:
        hint = " (the token needs statuses: write; a pull request from a fork never has it)" if exc.code in (403, 404) else ""
        return f"GitHub answered {exc.code}{hint}"
    except (OSError, http.client.HTTPException, ValueError) as exc:
        return f"GitHub could not be reached ({type(exc).__name__})"


def main() -> int:
    env = os.environ
    state, description = decide(env.get("CONTEXER_OUTCOME", ""), env.get("CONTEXER_RESULT", ""), env.get("CONTEXER_DESCRIPTION", ""))
    problem = post(state, description)
    if problem is None:
        print(f"Posted {CONTEXT}: {state}")
        return 0
    print(f"::warning::{CONTEXT} ({state}) was not posted: {problem}")
    # A pass that is not posted leaves the required status missing, which blocks. Anything else could leave an
    # older success on this commit standing, so it is a failed step as well.
    return 0 if state == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
