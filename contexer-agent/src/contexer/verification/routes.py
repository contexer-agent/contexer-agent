"""``[checks.routes]``: a request the page makes is answered from a fixture file of the project (#265).

A check on an app that calls a live third party proves less than it looks: the answer changes between
replays, so the check can only assert structure, and a rate limit fails it as if the code were wrong. A route
names the requests (a host, a path of the app's own API, or an address with stars) and the file that answers
them: its status, its headers and its body. The answer is given through Playwright's ``context.route``, so it
reaches only what the browser asks for. A call the app's own server makes to a third party is not a request
of the browser and is not answered here.

The rules, each with a test (``tests/test_check_routes.py``):

* A fixture is a file inside the project and never one that holds secrets (``secretfiles.is_secret_file``).
  The words of the path are judged when ``contexer.toml`` is read (``config/project.py``), and the file it
  resolves to here, links followed, before a byte of it is read. The file is read once, when the replay is
  set up; what was read is what every context of that replay answers with.
* A route that cannot be used refuses the whole replay (:class:`RouteRefused`). Replaying without it would
  send the request to the live service, which is what the route is there to prevent.
* A check that was answered by a route says so (``CheckResult.stubbed``): it proves the app against the
  fixture, not against the live service.

A stub does not test the third party's CORS rules: unless the fixture sets ``access-control-allow-origin``
itself, the answer allows the page that asked, and a preflight is answered for it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from contexer.config.project import RouteKind, path_inside_project, route_kind
from contexer.observer.network import site
from contexer.secretfiles import is_secret_file

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext

SECTION = "[checks.routes]"
# A recorded page of search results is tens of kilobytes; an image or a bundle answered from a file is not
# what a route is for, and the whole file is held in memory for the replay.
MAX_FIXTURE_BYTES = 5 * 1024 * 1024
_FIXTURE_KEYS = ("status", "headers", "body")
_SECRET = "it is a file that holds secrets (.env, a key, anything under .git/), and a route may not answer with one"


class RouteRefused(ValueError):
    """A route of ``[checks.routes]`` cannot be used: its fixture is outside the project, a secret, or not an answer."""


@dataclass(frozen=True)
class Fixture:
    """What a fixture file says to answer with. ``path`` is the file's path in the project, as written."""

    path: str
    status: int
    headers: dict[str, str]
    body: bytes


@dataclass(frozen=True)
class Route:
    """One line of ``[checks.routes]``: the requests it answers, and the answer."""

    pattern: str
    kind: RouteKind
    fixture: Fixture
    _glob: re.Pattern[str] | None = field(default=None, repr=False, compare=False)

    def matches(self, url: str, app_url: str) -> bool:
        """Whether the request to ``url`` is this route's, for an app served at ``app_url``."""
        try:
            asked = urlsplit(url)
            host, port = (asked.hostname or "").lower(), asked.port
        except ValueError:
            return False
        if asked.scheme not in ("http", "https") or not host:
            return False
        if self.kind == "host":
            name, _, wanted = self.pattern.lower().partition(":")
            if host != name:
                return False
            return not wanted or int(wanted) == (port or (443 if asked.scheme == "https" else 80))
        assert self._glob is not None
        if self.kind == "path":
            # A path is of the app's own address and of no other host: `/api/search` on a third party is not it.
            return site(url) == site(app_url) and self._glob.fullmatch(asked.path or "/") is not None
        address = f"{asked.scheme}://{asked.netloc.rpartition('@')[2].lower()}{asked.path}"
        with_query = f"{address}?{asked.query}" if asked.query else address
        return self._glob.fullmatch(with_query) is not None or self._glob.fullmatch(address) is not None

    def describe(self) -> str:
        """What a result says of it: the route and the file, never the request's query or the answer."""
        return f"{self.pattern} answered from {self.fixture.path}"


def _glob(pattern: str) -> re.Pattern[str]:
    """``*`` is anything inside one path segment, ``**`` is anything at all."""
    parts = re.split(r"(\*\*|\*)", pattern)
    return re.compile("".join(".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part) for part in parts))


def fixture_file(project_root: Path | None, path: str) -> Path:
    """The file ``path`` names in the project, or :class:`RouteRefused` saying which rule it breaks. Nothing is read."""
    try:
        written = path_inside_project(path, "the fixture")
    except ValueError as exc:
        raise RouteRefused(str(exc)) from exc
    if is_secret_file(written):
        raise RouteRefused(_SECRET)
    if project_root is None:
        raise RouteRefused("this replay was not given the project folder, so it cannot read a fixture from it")
    try:
        root = Path(project_root).resolve()
        file = (root / written).resolve()  # follows every link on the way
    except (OSError, ValueError) as exc:
        raise RouteRefused("there is no such file in the project") from exc
    if file == root or not file.is_relative_to(root):
        raise RouteRefused("it resolves outside the project (a link that points out of it)")
    if not file.is_file():
        raise RouteRefused("there is no such file in the project")
    if is_secret_file(file.relative_to(root).as_posix()):  # a link inside the project to its .env, or into .git/
        raise RouteRefused(_SECRET)
    if file.stat().st_size > MAX_FIXTURE_BYTES:
        raise RouteRefused(f"it is larger than the {MAX_FIXTURE_BYTES // (1024 * 1024)} MB a fixture may be")
    return file


def read_fixture(project_root: Path | None, path: str) -> Fixture:
    """Check the path and read the answer it holds. Its content is never quoted in an error.

    The file is JSON: ``{"status": 200, "headers": {"content-type": "..."}, "body": ...}``. ``status`` (200) and
    ``headers`` (none) may be left out. A ``body`` that is text is sent as it is; any other JSON value is sent
    as JSON, with ``content-type: application/json`` unless the headers say otherwise.
    """
    file = fixture_file(project_root, path)
    try:
        with file.open("rb") as handle:
            raw = handle.read(MAX_FIXTURE_BYTES + 1)
    except OSError as exc:
        raise RouteRefused(f"it could not be read ({type(exc).__name__})") from exc
    if len(raw) > MAX_FIXTURE_BYTES:  # it grew after it was measured
        raise RouteRefused(f"it is larger than the {MAX_FIXTURE_BYTES // (1024 * 1024)} MB a fixture may be")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        line = f" (line {exc.lineno})" if isinstance(exc, json.JSONDecodeError) else ""
        raise RouteRefused(f"it is not JSON{line}: a fixture is {_SHAPE}") from exc
    if not isinstance(data, dict):
        raise RouteRefused(f"it is not a JSON object: a fixture is {_SHAPE}")
    unknown = [str(key) for key in data if key not in _FIXTURE_KEYS]
    if unknown:
        raise RouteRefused(f"it has {', '.join(sorted(unknown)[:3])}, which a fixture does not take: a fixture is {_SHAPE}")
    status = data.get("status", 200)
    if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status <= 599:
        raise RouteRefused("its status must be a number from 200 to 599")
    given = data.get("headers", {})
    if not isinstance(given, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in given.items()):
        raise RouteRefused('its headers must be an object of text values, such as {"content-type": "application/json"}')
    if "body" not in data:
        raise RouteRefused("it has no body: give the text the request is answered with, or a JSON value")
    headers = {name.lower(): value for name, value in given.items()}
    body = data["body"]
    if isinstance(body, str):
        headers.setdefault("content-type", "text/plain; charset=utf-8")
        content = body.encode("utf-8")
    else:
        headers.setdefault("content-type", "application/json")
        content = json.dumps(body).encode("utf-8")
    return Fixture(path=path.strip(), status=status, headers=headers, body=content)


_SHAPE = '{"status": 200, "headers": {...}, "body": ...}'


def load_routes(project_root: Path | None, routes: Mapping[str, str]) -> list[Route]:
    """Every route of ``[checks.routes]`` with its answer read, in the order written, or :class:`RouteRefused`.

    One route that cannot be used refuses them all, and the error names the route and its file.
    """
    loaded: list[Route] = []
    for pattern, path in routes.items():
        try:
            kind = route_kind(pattern)
            fixture = read_fixture(project_root, path)
        except ValueError as exc:  # RouteRefused, or a pattern that was never read through contexer.toml
            raise RouteRefused(f'{SECTION} "{pattern}" cannot be answered from {path}: {exc}') from exc
        lowered = pattern
        if kind == "url":
            address = urlsplit(pattern)
            lowered = f"{address.scheme.lower()}://{address.netloc.lower()}{pattern.split(address.netloc, 1)[1]}"
        loaded.append(Route(pattern=pattern, kind=kind, fixture=fixture, _glob=None if kind == "host" else _glob(lowered)))
    return loaded


def fixture_paths(routes: Mapping[str, str]) -> list[str]:
    """The fixture files ``routes`` names, as written, each once: what a run's guard keeps beside ``contexer.toml``."""
    return list(dict.fromkeys(path.strip() for path in routes.values()))


async def install_routes(context: BrowserContext, routes: Sequence[Route], app_url: str, used: list[str]) -> None:
    """Answer the requests of ``context`` that a route names. ``used`` is given each route that answered, once.

    The first route written that matches a request answers it. A request no route names goes out as it would
    without this.
    """
    for route in reversed(routes):  # Playwright asks the handler registered last first
        await context.route(partial(_asked, route, app_url), partial(_answer, route, app_url, used))


def _asked(route: Route, app_url: str, url: str) -> bool:
    return route.matches(url, app_url)


async def _answer(route: Route, app_url: str, used: list[str], asked: Any) -> None:
    request = asked.request
    headers = dict(route.fixture.headers)
    sent = {name.lower(): value for name, value in request.headers.items()}
    if route.kind != "path" and "access-control-allow-origin" not in headers:
        # The page that asked is allowed to read the answer: a stub does not test the third party's CORS rules.
        asker = urlsplit(sent.get("origin") or sent.get("referer") or app_url)
        headers["access-control-allow-origin"] = f"{asker.scheme}://{asker.netloc.rpartition('@')[2]}"
        headers["access-control-allow-credentials"] = "true"
        headers.setdefault("vary", "origin")
        if request.method == "OPTIONS" and "access-control-request-method" in sent:
            headers["access-control-allow-methods"] = sent["access-control-request-method"]
            headers["access-control-allow-headers"] = sent.get("access-control-request-headers", "*")
            headers.pop("content-type", None)
            await asked.fulfill(status=204, headers=headers, body="")
            return
    said = route.describe()
    if said not in used:
        used.append(said)
    await asked.fulfill(status=route.fixture.status, headers=headers, body=route.fixture.body)
