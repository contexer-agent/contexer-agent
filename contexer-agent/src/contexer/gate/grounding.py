"""Which pages of the running app a draft is grounded on, and saying so.

Checks drafted without the page they are about name things the app does not have. The page the browser
lands on is read (``session.py: observe``); this module adds the pages the goal is about and keeps the list
of what was read, so a draft can say "Drafted from: /dashboard (after sign-in), /dashboard/opportunities",
or that it was drafted from the goal alone.

A goal names a page by its path (``/app/symptoms``) or in words ("the opportunities page"). For words, code
looks for a link on the page that was read whose whole name is in the goal, and reads where it leads. No
model picks a page. A link is followed only with a ``GET``, only on the app's own origin, never when its
name or address says it signs out or deletes, without its query, and at most ``MAX_GOAL_PAGES`` pages are
read beyond the first.

An app may answer a page with another one (#342). The list then names both, and the page is given to the model
as the one it is. ``landing.py`` tells a step somebody has to finish first from every other redirect.

What is not done here: reading a page again after an action the goal describes (a search, opening a
dialog). Which control to press and what to type would have to be chosen from the goal's words; done in
code that is a guess that submits forms on a person's app, and done by a model it is an agent acting before
anybody approved a step. The Intent agent is told the page is read as it loads.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

from contexer.addresses import credential_values, with_credentials_of
from contexer.appserver import RunningApp
from contexer.gate.landing import SIGN_IN, about, below, place, same_page, same_site, step
from contexer.gate.session import DEV_SERVER_LOAD_TIMEOUT, VerificationSession
from contexer.observer.network import site
from contexer.verification.checks import mask_here, masking

MAX_GOAL_PAGES = 3
GOAL_ALONE = "Drafted from the goal alone: no page of the app was read, so the names in these checks are guesses."

# Not the end of a tag (</form>), an import (@/components), a home folder (~/x) or a route's pattern (/users/[id]/edit).
_PAGE_IN_GOAL = re.compile(r"(?<![\w:/.<@~\])}>])/[a-z][\w.-]*(?:/[\w.-]+)*(?![\w-]|/[\[{:<$])", re.IGNORECASE)
# What is written like a page and is none: a file of the project, an endpoint.
_NO_PAGE = re.compile(r"/api(/.*)?|.*\.([cm]?[jt]sx?|py|rb|go|rs|java|cs|vue|svelte|css|scss|json|ya?ml|toml|md|sql|sh)", re.IGNORECASE)
_WORD = re.compile(r"[a-z0-9]+")
# Words that are in most goals and name no page.
_SMALL_WORDS = frozenset(
    "a an and are as at be by can for from has have here in is it its link more new of on or page pages see "
    "show shows that the their then this to view was when with".split()
)
# A link that ends a session or removes something is not read to learn what a page shows.
_NEVER_FOLLOWED = re.compile(r"log[\s_-]*(out|off)|sign[\s_-]*(out|off)|delete|remove|destroy|unsubscribe|deactivate", re.IGNORECASE)
_MAX_LINK_WORDS = 4


def pages_in_goal(goal: str) -> list[str]:
    """The paths a goal names (``/app/symptoms``), in order, at most three. Not ``and/or``, not a full URL."""
    found: list[str] = []
    for match in _PAGE_IN_GOAL.finditer(goal):
        path = match.group(0).rstrip(".")
        if path not in found and not _NO_PAGE.fullmatch(path):
            found.append(path)
    return found[:MAX_GOAL_PAGES]


@dataclass(frozen=True)
class PageLink:
    """A link as the page has it: the name a person reads, and its address made absolute."""

    name: str
    url: str


class _Links(HTMLParser):
    """Collects every ``<a href>`` with its name: ``aria-label``, else its text, else the ``alt`` of an image in it."""

    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = base
        self.found: list[PageLink] = []
        self._href: str | None = None
        self._label = ""
        self._text: list[str] = []
        self._alt: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = {name: value or "" for name, value in attrs}
        if tag == "a":
            self._close()
            if given.get("href", "").strip():
                self._href, self._label, self._text, self._alt = given["href"].strip(), given.get("aria-label", ""), [], []
        elif tag == "img" and self._href is not None:
            self._alt.append(given.get("alt", ""))

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._close()

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def _close(self) -> None:
        if self._href is None:
            return
        name = " ".join((self._label or " ".join(self._text) or " ".join(self._alt)).split())
        if name:
            self.found.append(PageLink(name=name, url=urljoin(self.base, self._href)))
        self._href = None


def links_in(html: str, page_url: str) -> list[PageLink]:
    """The links of a page, in the order the page has them, each address resolved against ``page_url``."""
    parser = _Links(page_url)
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # a page that cannot be parsed has no links to follow
        return []
    return parser.found


def _stem(word: str) -> str:
    """One opportunity or many opportunities: the same word."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _words(text: str) -> list[str]:
    return [_stem(word) for word in _WORD.findall(text.lower())]


def _position(goal_words: list[str], name_words: list[str]) -> int | None:
    """Where the words of a link's name stand in the goal, next to each other and in order; None when they do not."""
    size = len(name_words)
    for start in range(len(goal_words) - size + 1):
        if goal_words[start : start + size] == name_words:
            return start
    return None


def links_the_goal_names(goal: str, links: Sequence[PageLink], page_url: str, *, limit: int = MAX_GOAL_PAGES) -> list[str]:
    """The paths of the links whose whole name is in ``goal``, in the order the goal names them, at most ``limit``.

    ``page_url`` is the page the links were read on: only its origin is followed, and not that page again.
    """
    here = urlsplit(page_url)
    goal_words = _words(goal)
    found: dict[str, int] = {}
    for link in links:
        there = urlsplit(link.url)
        path = there.path or "/"
        if there.scheme not in ("http", "https") or (there.scheme, there.netloc) != (here.scheme, here.netloc):
            continue
        if path.rstrip("/") == here.path.rstrip("/") or _NEVER_FOLLOWED.search(link.name) or _NEVER_FOLLOWED.search(path):
            continue
        name_words = _words(link.name)
        if not name_words or len(name_words) > _MAX_LINK_WORDS:
            continue
        if not any(len(word) >= 3 and word not in _SMALL_WORDS for word in name_words):
            continue
        position = _position(goal_words, name_words)
        if position is not None and position < found.get(path, len(goal_words)):
            found[path] = position
    return sorted(found, key=lambda path: found[path])[: max(limit, 0)]


@dataclass(frozen=True)
class Grounding:
    """What a draft is given of the app, and the pages it came from, each as it is said to a person."""

    ui_snapshot: str = ""
    pages: tuple[str, ...] = ()
    # What whoever approves the draft has to know: a page the goal is about was answered with another one (which, and
    # what to do), and an install that failed before the app was started. "" when there is nothing.
    warning: str = ""
    # That page is a step somebody has to finish, so the checks are not approved or passed unread.
    held: bool = False

    @property
    def line(self) -> str:
        return drafted_from(self.pages)


def drafted_from(pages: Sequence[str]) -> str:
    """The one line that says which pages a draft was grounded on, or that none was read."""
    return f"Drafted from: {', '.join(pages)}" if pages else GOAL_ALONE


def _missed(goal: str, asked: str, name: str, landed: str, app_url: str, to: str, *, signed_in: bool, app_seen: bool) -> tuple[str, bool]:
    """What is said when the page ``name`` was answered with ``to``, and whether a person has to read the checks first.

    ``app_seen``: the app's first page was no such step. An app sends whoever is not signed in to its sign-in from a
    page it does not have yet, too, so that alone holds nothing.
    """
    given = pages_in_goal(goal)
    if same_page(asked, landed) or any(same_page(app_url.rstrip("/") + path, landed) for path in given):
        return "", False  # also when the goal names the page it ended on
    found = step(asked, landed)
    # Whoever is signed in and is sent to the sign-in is not where the goal is, whatever it says of signing in or out.
    unfinished = bool(found) and ((found == SIGN_IN and signed_in) or not about(goal, found, landed))
    if not unfinished and (urlsplit(asked).path not in given or below(asked, landed)):
        return "", False
    held = unfinished and (found != SIGN_IN or signed_in or not app_seen or not same_site(asked, landed))
    said = f"These checks were not made from {name}: the app sent the browser to {to}"
    if held:
        said += (
            f", which looks like a step somebody has to finish first ({found}). Finish it for the account the checks use, "
            "or have [app] reset in contexer.toml prepare that account."
        )
    else:
        said += f". That is expected when {name} is not there yet, or when the goal is about being sent there."
    if found == SIGN_IN and not signed_in:
        said += " For a page behind a sign-in, set up [auth] in contexer.toml."
    return said + (f" If {to} is the page you mean, name it in the goal." if pages_in_goal(to) == [to] else ""), held


async def read_goal_pages(session: VerificationSession, app: RunningApp, goal: str, *, first_only: bool = False) -> Grounding:
    """The page ``session`` loaded, and the pages ``goal`` names by path or by the name of a link on it.

    ``session.observe_to_draft(app)`` is called first by whoever calls this; with no page loaded there is nothing here.
    A page that will not load is left out, and the draft is grounded on the others. ``first_only``: no other page is opened.
    """
    load = session.load
    if load is None or not load.success or not load.ui_snapshot.strip():
        return Grounding(warning=app.install_problem)
    state = await session.signed_in_state(app)
    with masking(session.verifier.runner.secrets), masking(credential_values(app.url)):
        mask = mask_here()
    began, home = session.opened  # compared as they are: a masked value can be a word of a path
    # A path in the goal is a path of the app, as before; a link's address is where the page itself says it leads.
    # A path that signs out is not opened: the pages after it would be read signed out.
    given = pages_in_goal(goal)
    wanted = {path: app.url.rstrip("/") + path for path in given if not _NEVER_FOLLOWED.search(path)}
    if site(home) == site(app.url):
        for path in links_the_goal_names(goal, links_in(load.html, home), home):
            wanted.setdefault(path, with_credentials_of(urljoin(home, path), app.url))
    opening = [(path, url) for path, url in wanted.items() if not same_page(url, began) and not same_page(url, home)]
    extra: dict[str, Any] = {"storage_state": state} if state is not None else {}
    if app.kind == "dev":
        extra["timeout"] = DEV_SERVER_LOAD_TIMEOUT  # a dev server compiles a page the first time it is asked for
    parts = [load.ui_snapshot]
    read = [(place(began, app.url, mask), began, home)]
    for path, url in [] if first_only else opening[:MAX_GOAL_PAGES]:
        try:
            with masking(session.verifier.runner.secrets), masking(credential_values(app.url)):  # the observer cuts what it reads
                page = await session.observer.observe(url, screenshot=False, patient=True, **extra)
        except Exception:  # one page that will not load is not a reason to draft blind on the others
            continue
        if not page.success or not page.ui_snapshot.strip():
            continue
        landed = page.landed_url or url
        name = path if path in given else place(url, app.url, mask)  # the goal's own words, or the address of a link
        said = f"The page at {name}"
        if not same_page(url, landed):
            said = f"The app answered {name} with the page at {place(landed, app.url, mask)}"
        above = any(same_page(before, landed) for _, _, before in read)
        parts.append(f"{said}, which is shown above." if above else f"{said}:\n{mask(page.ui_snapshot)}")
        read.append((name, url, landed))

    pages: list[str] = []
    missed: list[tuple[str, bool]] = []
    for n, (name, asked, landed) in enumerate(read):
        to = place(landed, app.url, mask)
        notes = ["after sign-in"] if n == 0 and state is not None else []
        notes += [f"the app sent the browser to {to}"] if not same_page(asked, landed) else []
        pages.append(f"{name} ({'; '.join(notes)})" if notes else name)
        if n > 0 or len(read) == 1 or urlsplit(began).path in given:  # else the first page is only where the browser started
            missed.append(_missed(goal, asked, name, landed, app.url, to, signed_in=state is not None, app_seen=not step(began, home)))
    return Grounding(
        ui_snapshot="\n\n".join(parts), pages=tuple(pages),
        warning=" ".join(said for said in (*(said for said, _ in missed), app.install_problem) if said),
        held=any(held for _, held in missed),
    )  # fmt: skip
