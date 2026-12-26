"""A small GitHub REST client for issues, pull requests and comments.

The token comes from ``CONTEXER_GITHUB_TOKEN``, then ``GITHUB_TOKEN`` or
``GH_TOKEN``, else from the GitHub CLI's own login (``gh auth token``), so a
developer who already uses ``gh`` needs nothing more. In Actions the job's own
token is the safe one: what it pushes and opens starts no workflow. A personal
or app token starts the repository's workflows on the agent's unreviewed
change, with its secrets (docs/architecture.md, section 17).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx

_REMOTE = re.compile(r"github\.com[:/](?P<repo>[^/\s]+/[^/\s]+?)(?:\.git)?/?$")
# What an owner and a repository can be called. A name the API gives is put in a link and in a command.
_REPO_NAME = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
# A renamed or moved repository answers 301 to a GET and 307 to anything else, to /repositories/<id>.
_REDIRECTS = (301, 302, 307, 308)
_KEEPS_METHOD = (307, 308)
_MAX_REDIRECTS = 3


class GitHubError(Exception):
    """GitHub could not be reached, or refused the request."""


_TOKEN_NAMES = ("CONTEXER_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN")


def repository_tokens() -> list[str]:
    """Every distinct GitHub token in the environment, the one :func:`github_token` returns first.

    Contexer uses the first. A process started beside Contexer can read all of them.
    """
    return list(dict.fromkeys(value for name in _TOKEN_NAMES if (value := os.environ.get(name))))


def github_token() -> str | None:
    token = next(iter(repository_tokens()), None)
    if token:
        return token
    gh = shutil.which("gh")
    if gh is None:
        return None
    try:
        out = subprocess.run([gh, "auth", "token"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def repo_from_url(url: str) -> str | None:
    """``owner/name`` from a GitHub remote URL (https or ssh)."""
    match = _REMOTE.search(url.strip())
    return match.group("repo") if match else None


def repo_of(project_dir: str | Path, remote: str = "origin") -> str | None:
    """The GitHub repository a checkout pushes to: ``GITHUB_REPOSITORY`` in Actions, else the remote."""
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    try:
        out = subprocess.run(
            ["git", "remote", "get-url", remote], cwd=str(project_dir), capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return repo_from_url(out.stdout) if out.returncode == 0 else None


class GitHubClient:
    def __init__(
        self,
        repo: str,
        token: str,
        api_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.repo = repo
        # The name the client was made with, once GitHub has said the repository has another one (``resolve``).
        self.renamed_from: str | None = None
        self._resolved = False
        self.api_url = (api_url or os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")
        self._http = httpx.Client(
            timeout=30.0,
            transport=transport,
            follow_redirects=False,  # ``_request`` follows them itself, on the API's own host only
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GitHubClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # -- issues and comments ------------------------------------------------------

    def issue(self, number: int) -> dict[str, Any]:
        issue = self._request("GET", f"/repos/{self.repo}/issues/{number}")
        if issue.get("pull_request"):
            raise GitHubError(f"#{number} in {self.repo} is a pull request, not an issue")
        return issue

    def comments(self, number: int) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for page in range(1, 11):
            batch = self._request("GET", f"/repos/{self.repo}/issues/{number}/comments?per_page=100&page={page}")
            found.extend(batch)
            if len(batch) < 100:
                break
        return found

    def comment(self, number: int, body: str) -> dict[str, Any]:
        return self._request("POST", f"/repos/{self.repo}/issues/{number}/comments", {"body": body})

    def edit_comment(self, comment_id: int, body: str) -> dict[str, Any]:
        return self._request("PATCH", f"/repos/{self.repo}/issues/comments/{comment_id}", {"body": body})

    def identity(self) -> str:
        """The login this token posts as, or '' when it cannot be told.

        A personal token answers ``/user``. The token Actions provides does not, and posts as
        ``github-actions[bot]``.
        """
        try:
            return str(self._request("GET", "/user").get("login") or "")
        except GitHubError:
            return "github-actions[bot]" if os.environ.get("GITHUB_ACTIONS") == "true" else ""

    def permission(self, user: str) -> str:
        """``admin``, ``maintain``, ``write``, ``triage``, ``read`` or ``none``."""
        data = self._request("GET", f"/repos/{self.repo}/collaborators/{user}/permission")
        return str(data.get("role_name") or data.get("permission") or "none")

    def resolve(self) -> str:
        """The repository's name as GitHub has it now, asked once; ``self.repo`` is that name from then on.

        A repository that was renamed or moved answers on its old name with a redirect, which git follows on
        a push while the remote keeps the old name (#300). ``renamed_from`` then holds the old name. When
        GitHub does not answer, or gives a name that is not one, the name stays as it was.
        """
        if self._resolved:
            return self.repo
        self._resolved = True
        try:
            data = self._request("GET", f"/repos/{self.repo}")
        except GitHubError:
            return self.repo
        name = data.get("full_name") if isinstance(data, dict) else None
        if isinstance(name, str) and _REPO_NAME.fullmatch(name) and name.lower() != self.repo.lower():
            self.renamed_from, self.repo = self.repo, name
        return self.repo

    def can_push(self) -> bool | None:
        """Whether this token may push to the repository, as the API reports it. None when it does not say."""
        try:
            data = self._request("GET", f"/repos/{self.repo}")
        except GitHubError:
            return None
        granted = data.get("permissions") if isinstance(data, dict) else None
        return bool(granted["push"]) if isinstance(granted, dict) and "push" in granted else None

    # -- pull requests --------------------------------------------------------------

    def open_pull(self, *, title: str, head: str, base: str, body: str, draft: bool) -> dict[str, Any]:
        """Open a pull request, or return the one already open for ``head``."""
        payload = {"title": title, "head": head, "base": base, "body": body, "draft": draft}
        self.resolve()
        try:
            return self._request("POST", f"/repos/{self.repo}/pulls", payload)
        except GitHubError as exc:
            text = str(exc).lower()
            if draft and "draft" in text and "not supported" in text:
                # Private repositories on some plans have no draft pull requests.
                payload.update(draft=False, title=f"[Draft] {title}")
                return self._request("POST", f"/repos/{self.repo}/pulls", payload)
            if "already exists" in text:
                owner = self.repo.split("/", 1)[0]
                existing = self._request("GET", f"/repos/{self.repo}/pulls?state=open&head={owner}:{head}")
                if existing:
                    return existing[0]
            raise

    # -- internals ------------------------------------------------------------------

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        url = httpx.URL(f"{self.api_url}{path}")
        shown = path.split("?")[0]
        hop = 0
        while True:
            try:
                response = self._http.request(method, url, json=payload)
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                raise GitHubError(f"could not reach GitHub: {exc}") from exc
            to = response.headers.get("Location") if response.status_code in _REDIRECTS else None
            # 301 and 302 make a GET of any request in most clients: a comment sent again as a read would look posted.
            if not to or hop == _MAX_REDIRECTS or (method != "GET" and response.status_code not in _KEEPS_METHOD):
                break
            try:
                target = url.join(to)
            except httpx.InvalidURL as exc:
                raise GitHubError(f"GitHub answered {response.status_code} to {method} {shown} with a redirect that cannot be read") from exc
            # The token is in every request this client sends, so a redirect is followed on the API's own
            # scheme, host and port and nowhere else: whoever can answer for GitHub cannot ask for the token.
            if (target.scheme, target.host, target.port) != (url.scheme, url.host, url.port):
                raise GitHubError(
                    f"GitHub answered {response.status_code} to {method} {shown} with a redirect to another host "
                    f"({target.host[:80]}), which was not followed: the token is sent to {url.host} only"
                )
            url, hop = target, hop + 1
        if response.status_code >= 300:
            try:
                data = response.json()
                detail = data.get("message", "")
                errors = "; ".join(str(e.get("message") or e) for e in data.get("errors", []) if e)
                detail = f"{detail} ({errors})" if errors else detail
            except (ValueError, AttributeError):
                detail = response.text[:300]
            raise GitHubError(f"GitHub answered {response.status_code} to {method} {shown}: {detail}")
        return response.json() if response.content else {}
