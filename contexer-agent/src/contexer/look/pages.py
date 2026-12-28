"""Which pages are opened to be looked at: the ones that are known, and then, where a person wants that, the ones they link to.

A check opens the pages its task is about. A change to a shared style breaks the others too, and nobody opens those. So
the links of the pages that were measured can be followed, breadth first, and each kind of page once.

To open a page can change something in the app, so nobody's links are followed unasked (``may_follow``), and which ones are
safe to open at all is decided where they are read (``paths.py: followed``). A linked page may send nothing either: one that
wants to is not looked at (``SENDS``). A link may still sign out under a name nobody knows: what it left is thrown away, and
``signed_out`` says that somebody has to sign in again.

A link is the page's own text, and the page may be written to keep a browser busy. What bounds this is code: how many pages
there may be, how many links of one page are read, addresses that differ only in a number or an id count as one page, and
following ends where the app limits requests, takes long to answer, or ended the session.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from itertools import islice
from time import monotonic
from urllib.parse import urlsplit

from contexer.look.models import Look
from contexer.look.paths import page_of

# Links of one page that are read. Naming the page of an address takes about 0.4 ms, and a page can hold any number of links.
MAX_LINKS = 500
MAX_ADDRESS = 2_000
# A linked page that takes longer to open and measure than this is the last one: on the bench apps a page takes about one
# second, and the first build of a route by a dev server several. An app that is slower than that has better things to do.
SLOW_SECONDS = 10.0


# Why a page has no look, in the words of `measure.py`: what this module goes by.
SENDS = "it sends something as soon as it is opened, which is held back on a page that only a link leads to"
LEFT_THE_APP = "it led to a page that is not the app's"
_THIS_MACHINE = ("localhost", "127.0.0.1", "::1")


def may_follow(wanted: int, *, url: str | None, limited: bool) -> tuple[int, str]:
    """How many pages may be opened only because one links to them, of the ``wanted``, and why none when some were wanted.

    ``url`` is where the app runs when Contexer did not start it: elsewhere it may be somebody else's to look around in.
    ``limited``: it answers so many requests and no more, and what is left of them is for what somebody asked for.
    """
    if not wanted:
        return 0, ""
    if limited:
        return 0, "the app limits how many requests it answers"
    if url and (urlsplit(url.strip()).hostname or "") not in _THIS_MACHINE:
        return 0, "the app does not run on this machine"
    return wanted, ""


class Pages:
    """The addresses to open, one at a time: whoever opens one puts its look into ``looks`` before asking for the next.

    ``known`` are opened whatever they are, up to all of them; ``linked`` is how many more may be opened because a page
    links to them, and ``most`` how many there may be together. The known ones come first: a link can end the session on the
    server and show nothing of it. ``not_new`` are pages that no link has to lead to: they were seen, or left out, before.
    ``links_from`` are looks that were there already, whose links count too. ``by_link`` are those of ``known`` that were
    first found through a link: they are held to what a linked page is. ``sign_in`` is the page the app asks for a sign-in
    on; given, the pages are opened signed in.
    """

    def __init__(
        self,
        known: Iterable[str],
        looks: list[Look],
        *,
        most: int,
        linked: int,
        not_new: Iterable[str] = (),
        links_from: Iterable[Look] = (),
        by_link: Iterable[str] = (),
        sign_in: str = "",
    ) -> None:
        self._names: dict[str, str] = {}
        self._known = list(dict.fromkeys(known))
        self._looks = looks
        self._most = most
        self._linked = linked
        self._sign_in = page_of(sign_in) if sign_in else ""
        self._taken = {self._key(path) for path in (*self._known, *not_new)}
        self._found: dict[str, str] = {}  # the page -> the first address that led to it, in the order they were found
        self._read = 0  # looks whose links were read
        self._folders: Counter[str] = Counter()
        self._gather(links_from)
        self.opened: dict[str, str] = {}  # the address -> the `path` of the look it left
        self.linked: set[str] = set()  # the `path` of each look there is because of a link
        self.followed: list[str] = []  # each address that was asked for because of a link, those whose look was thrown away too
        self.following = False  # the page asked for last is there because of a link
        self.unasked = False  # the same, or because of one that was followed earlier: nobody named this page
        self.stopped = ""  # why no more pages are opened, in Contexer's words; "" when none were left, or no more were allowed
        self._by_link = set(by_link)
        self._sent = 0  # linked pages that wanted to send something
        # A page ended the session, so the signed-in state the pages were opened with lets nobody in: it is not to be used
        # again. A cookie that the start page takes as well is no sign of it: a message that is shown once is kept in one.
        self.signed_out = False
        self._lost_anyway: set[str] = set()

    @property
    def why(self) -> str:
        """Why not every page that the links lead to was looked at; '' when as many were as were allowed."""
        one = self._sent == 1
        sent = f"{self._sent} of them send{'s' if one else ''} something as soon as {'it is' if one else 'they are'} opened, which is held back"
        return "; ".join(why for why in (self.stopped, sent if self._sent else "") if why)

    @property
    def any(self) -> bool:
        """Whether there is a page to open: a browser is not started for nothing."""
        return bool(self._known) or (self._linked > 0 and bool(self._waiting()))

    @property
    def left(self) -> int:
        """How many pages the links lead to that were not opened, or not looked at because they wanted to send something."""
        return len(self._waiting()) + self._sent

    @property
    def waiting(self) -> list[str]:
        """An address of each page that the links lead to and that was not opened."""
        return list(self._waiting().values())

    def __iter__(self) -> Iterator[str]:
        yield from self._go_through(self._known)
        yield from self._follow(min(self._linked, self._most - len(self._known)))

    def _go_through(self, paths: list[str]) -> Iterator[str]:
        self.following = False
        for path in paths:
            if self.stopped:
                return
            yield from self._ask(path)

    def _follow(self, allowed: int) -> Iterator[str]:
        for _ in range(allowed):
            waiting = self._waiting()
            if self.stopped or not waiting:
                return
            if self.signed_out:  # a check may open the page that does it: what a link leads to would be the signed-out site
                self.stopped = "one of the pages that were opened before ended the session"
                return
            self.following = True
            # Of a folder that was opened already as little as can be: fifty posts of a blog are fifty addresses with nothing
            # in them to tell that they are one kind of page. `min` keeps the order in which the pages were found.
            yield from self._ask(waiting[min(waiting, key=lambda key: self._folders[_folder(key)])])

    def _ask(self, path: str) -> Iterator[str]:
        self.unasked = self.following or path in self._by_link
        if self.unasked:
            self.followed.append(path)
        measured, began = len(self._looks), monotonic()
        yield path
        took = monotonic() - began
        key = self._key(path)
        self._taken.add(key)
        self._folders[_folder(key)] += 1
        if len(self._looks) <= measured:
            return
        look = self._looks[-1]
        lost = set(look.lost_cookies)
        if not self.opened and page_of(path) == "/":
            self._lost_anyway = lost
        ended = not lost <= self._lost_anyway
        # A session can end on the server alone: the cookie stays, and the app shows who has it a page for everybody.
        elsewhere = bool(self._sign_in) and (look.path != page_of(path) or look.problem == LEFT_THE_APP)
        if self.unasked and (ended or elsewhere):
            # Nobody asked for this page, and what it shows is not how the app looks to who is signed in.
            self._looks.pop()
            self.signed_out = True
            where = "the sign-in page" if look.path == self._sign_in else "another page than the one it names"
            self.stopped = "a linked page ended the session" if ended else f"a linked page led to {where}, so the session may have ended"
            return
        if self.unasked and look.problem == SENDS:
            self._looks.pop()
            self._sent += 1
        else:
            self.signed_out = self.signed_out or ended
            self.opened[path] = look.path
            if self.unasked:
                self.linked.add(look.path)
        if "(429)" in look.problem:
            self.stopped = "the app limits how many requests it answers (429)"
        elif self.following and took > SLOW_SECONDS:
            self.stopped = f"a linked page took {took:.0f} s"

    def _waiting(self) -> dict[str, str]:
        """The pages the links lead to that were not opened and are not one of the known: each with an address."""
        self._gather(self._looks[self._read :])
        self._read = len(self._looks)
        return {key: link for key, link in self._found.items() if key not in self._taken}

    def _gather(self, looks: Iterable[Look]) -> None:
        for look in looks:
            self._taken.add(self._key(look.path))
            for link in look.links[:MAX_LINKS]:
                if is_path(link):
                    self._found.setdefault(self._key(link), link)

    def _key(self, address: str) -> str:
        """The kind of page: ``/page-1`` and ``/page-2`` are one, as ``/notes/1`` and ``/notes/2`` are, and ``/`` and ``/index.html``."""
        if address not in self._names:
            page, hashed, route = page_of(address).partition("#")
            page = re.sub(r"/index\.html?$", "", page) or "/"
            self._names[address] = re.sub(r":id|\d+", "#", page + hashed + route)
        return self._names[address]


def _folder(key: str) -> str:
    """``/blog`` for ``/blog/a-post`` and for ``/blog``. A page at the top has no folder but its own."""
    return key.rstrip("/").rpartition("/")[0] or key


def not_opened(looks: Sequence[Look], opened: Iterable[str]) -> list[str]:
    """An address of each page that these link to and nobody looked at. ``opened``: addresses that led to one of the looks."""
    links = islice(dict.fromkeys(link for look in looks for link in look.links), MAX_LINKS)
    pages = Pages((), [], most=0, linked=0, not_new=[*opened, *(look.path for look in looks)], links_from=[Look(path="/", links=list(links))])
    return pages.waiting


def is_path(link: str) -> bool:
    """Whether ``link`` is an address inside the app. ``paths.py`` gives no other; a look that was read from a file may."""
    return (
        link.startswith("/")
        and not link.startswith("//")
        and len(link) <= MAX_ADDRESS
        and "\\" not in link
        and "${" not in link  # `verification/checks.py` puts a value from the environment there
        and not re.search(r"[\x00-\x20\x7f]", link)
    )
