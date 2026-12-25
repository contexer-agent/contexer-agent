"""Which pages are opened to be looked at: the ones that are known, and then the ones they link to.

A check opens the pages its task is about. A change to a shared style breaks the others too, and nobody opens those. So
the links of the pages that were measured are followed, breadth first, and each kind of page once.

A link is the page's own text, and the page may be written to keep a browser busy or to end the session. What bounds this
is code: how many pages there may be, how many links of one page are read, addresses that differ only in a number or an id
count as one page, and following ends where the app limits requests, takes long to answer, or ended the session. Which
links are safe to open at all is decided where they are read (``paths.py: followed``). A link may still sign out under a
name nobody knows: what it left is thrown away, and ``signed_out`` says that somebody has to sign in again.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from time import monotonic

from contexer.look.models import Look
from contexer.look.paths import page_of

# Links of one page that are read. Naming the page of an address takes about 0.4 ms, and a page can hold any number of links.
MAX_LINKS = 500
MAX_ADDRESS = 2_000
# A linked page that takes longer to open and measure than this is the last one: on the bench apps a page takes about one
# second, and the first build of a route by a dev server several. An app that is slower than that has better things to do.
SLOW_SECONDS = 10.0


class Pages:
    """The addresses to open, one at a time: whoever opens one puts its look into ``looks`` before asking for the next.

    ``known`` are opened whatever they are, up to all of them; ``linked`` is how many more may be opened because a page
    links to them, and ``most`` how many there may be together. ``linked_first`` is for the look after a change: the pages
    that are new in the links come first, and the known ones with what is left of ``most``. ``not_new`` are pages that no
    link has to lead to: they were seen, or left out, before. ``links_from`` are looks that were there already, whose links
    count too. ``sign_in`` is the page the app asks for a sign-in on.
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
        linked_first: bool = False,
        sign_in: str = "",
    ) -> None:
        self._names: dict[str, str] = {}
        self._known = list(dict.fromkeys(known))
        self._looks = looks
        self._most = most
        self._linked = linked
        self._linked_first = linked_first
        self._sign_in = page_of(sign_in) if sign_in else ""
        self._taken = {self._key(path) for path in (*self._known, *not_new)}
        self._found: dict[str, str] = {}  # the page -> the first address that led to it, in the order they were found
        self._read = 0  # looks whose links were read
        self._folders: Counter[str] = Counter()
        self._gather(links_from)
        self.opened: dict[str, str] = {}  # the address -> the `path` of the look it left
        self.linked: set[str] = set()  # the `path` of each look there is because of a link
        self.following = False  # the page asked for last is there because of a link
        self.stopped = ""  # why no more pages are opened, in Contexer's words; "" when none were left, or no more were allowed
        # A page ended the session, so the signed-in state the pages were opened with lets nobody in: it is not to be used
        # again. A cookie that the first page takes as well is no sign of it: a message that is shown once is kept in one.
        self.signed_out = False
        self._lost_anyway: set[str] = set()

    @property
    def any(self) -> bool:
        """Whether there is a page to open: a browser is not started for nothing."""
        return bool(self._known) or (self._linked > 0 and bool(self._waiting()))

    @property
    def left(self) -> int:
        """How many pages the links lead to that were not opened."""
        return len(self._waiting())

    def __iter__(self) -> Iterator[str]:
        if self._linked_first:
            yield from self._follow(min(self._linked, self._most))
            yield from self._go_through(self._known[: max(0, self._most - len(self.opened))])
        else:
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
        if not self.following and not self.opened:
            self._lost_anyway = lost
        ended = not lost <= self._lost_anyway
        asks_to_sign_in = bool(self._sign_in) and look.path == self._sign_in and page_of(path) != self._sign_in
        if self.following and (ended or asks_to_sign_in):
            # Nobody asked for this page, and what it shows is not how the app looks to who is signed in.
            self._looks.pop()
            self.signed_out = True
            self.stopped = "a linked page ended the session" if ended else "a linked page led to the sign-in page, so the session may have ended"
            return
        self.signed_out = self.signed_out or ended
        self.opened[path] = look.path
        if self.following:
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
        """The kind of page: ``/page-1`` and ``/page-2`` are one, as ``/notes/1`` and ``/notes/2`` are."""
        if address not in self._names:
            self._names[address] = re.sub(r":id|\d+", "#", page_of(address))
        return self._names[address]


def _folder(key: str) -> str:
    """``/blog`` for ``/blog/a-post`` and for ``/blog``. A page at the top has no folder but its own."""
    return key.rstrip("/").rpartition("/")[0] or key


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
