"""The path of a page, and which links of a page lead to one more page of the app. No browser in here.

An address comes from the page: it is data. A path is masked where it is read, and one that could let its reader in (a
token, an invitation) is never kept.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any
from unicodedata import normalize
from urllib.parse import unquote, urlsplit

from contexer.observer.network import site, without_tokens
from contexer.verification.checks import mask_here

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_HEX = re.compile(r"(?=[a-f]*\d)[0-9a-f]{8,}", re.IGNORECASE)
_WORD_AND_NUMBER = re.compile(r"[a-z]+\d{1,4}", re.IGNORECASE)
MAX_PATH = 200  # it is a title in the report and a key to find the same page by, and longer ones are made up


def page_of(url: str) -> str:
    """The page an address is of: its path with each id as ``:id``, no query and no fragment but a route (``#/settings``).

    Two addresses of one page must read alike, because a look after a change is compared with the look of the same page
    before it. What an address can carry besides the page (a token, a mail address) is left out or masked.
    """
    parts = urlsplit(url)
    if parts.scheme and parts.scheme not in ("http", "https"):
        return url[:MAX_PATH] if parts.scheme == "about" else f"{parts.scheme}:"
    path = _without_ids(parts.path)
    route = re.match(r"!?/", parts.fragment)
    if route:
        path += f"#{route.group().rstrip('/')}{_without_ids(re.split('[?&#]', parts.fragment[route.end() - 1:])[0])}"
    return path[:MAX_PATH]


def _without_ids(path: str) -> str:
    # Masked first, and whole: an id of a secret is no secret, and a piece of one still is.
    written = re.sub(r"[\x00-\x20\x7f]+", " ", mask_here()(unquote(path)))
    # `app;jsessionid=...` and `access_token=...`: what stands behind the name says who asked, not which page it is.
    segments = [_segment(re.split("[;=]", one)[0]) for one in written.strip("/").split("/")]
    return "/" + "/".join(segments)


def _segment(segment: str) -> str:
    if "@" in segment or _is_id(segment) or _UUID.fullmatch(segment):
        return ":id"
    if len(segment) >= 16 and re.fullmatch(r"[\w-]+", segment) and re.search("[a-z]", segment) and re.search("[A-Z]", segment) and re.search(r"\d", segment):
        return ":id"  # one that has dashes of its own, such as a nanoid
    segment = _UUID.sub(":id", segment)
    return "".join(":id" if _is_id(part) and len(part) > 2 else part for part in re.split(r"([-_.~])", segment))


def _is_id(part: str) -> bool:
    if part.isdigit() or _HEX.fullmatch(part):
        return True
    return len(part) >= 10 and part.isalnum() and len(re.findall(r"\d", part)) >= 2 and bool(re.search("[A-Za-z]", part)) and not _WORD_AND_NUMBER.fullmatch(part)


def of_one_thing(page: str) -> bool:
    """Whether ``page`` (:func:`page_of`) is that of one of many things: with an id in it, or any number, which may be one."""
    return ":id" in page or bool(re.search(r"\d", page))


# -- where a page leads --------------------------------------------------------------------------------------------

MOST_LINKS = 40  # more than anybody opens of them: measure.py keeps them, and graph/look.py takes a few

# To open a page is a GET, which should change nothing, and many apps change something with one: "/todos/3/complete",
# "/basket/remove?id=3", "/bye". No list of words has all of them. So the shape of an address comes first: a link is
# followed when its path is a few plain words, with nothing in it that says which thing it is about. The page of one order
# is lost with that, and nobody's order is changed.
MOST_SEGMENTS = 3
# Words of letters, one or more with a dash between them. Long ones and those with capitals inside are tokens.
_PLAIN = re.compile(r"[^\W\d_]{1,30}(?:[-_][^\W\d_]{1,30})*")
# An answer for a script, or a step of signing in or out: nothing with one of these anywhere in its path is opened, ...
_NO_PAGES = frozenset(
    "api apis rest rpc trpc graphql webhook webhooks cgi ajax auth oauth oidc openid sso saml callback session sessions token tokens connect".split()
)
# ... and nothing below one of these, which are pages themselves: "/login/github" leads to GitHub.
_NO_PAGES_BELOW = frozenset({"login", "signin", "logon", "signup", "register"})

# The second line: a link with one of these words in its path or its name is not followed. They end the session, delete,
# fetch a file, spend something, or tell somebody. Whole words, so "orders" and "resets" are pages. Not in it are words
# that mostly lead to a form, which changes nothing until it is sent: new, add, edit, create, update, import. In a few
# languages for deleting, and in more for the end of the session, because a link is called in the language of the app.
_WORDS_THAT_ACT = (
    # the session, and another one instead of it
    "logout logoff signout signoff meout endsession exit disconnect impersonate switch "
    # what is there afterwards
    "delete remove destroy erase purge wipe trash discard clear reset revoke undo restore archive unarchive save addto cartadd "
    "enable disable activate deactivate suspend close reopen lock unlock toggle publish unpublish approve reject accept decline confirm "
    "cancel stop restart retry rerun deploy rollback merge sync duplicate clone regenerate rotate "
    "complete void ban unban dismiss readall markread markall markas pause resume run trigger flush seed reboot shutdown "
    # money, and what others see of it
    "checkout buy pay purchase subscribe unsubscribe refund renew upgrade downgrade redeem send resend like unlike follow unfollow hide unhide "
    "vote unvote upvote downvote flag unflag block unblock mute unmute leave verify optout "
    # a file, or what is no page
    "download export print raw attachment "
    # deleting and the like: German, French, Spanish, Portuguese, Italian, Dutch
    "löschen loeschen entfernen kündigen kuendigen abbrechen herunterladen supprimer annuler télécharger eliminar borrar cancelar descargar "
    "excluir remover apagar baixar elimina rimuovi annulla scarica verwijderen annuleren "
    # the end of the session: German, French, Spanish and Portuguese, Italian, Dutch, Polish, Czech and Slovak
    "abmelden abmeldung ausloggen déconnexion déconnecter salir cerrarsesión finalizarsesión desconectar desconectarse sair terminarsessão encerrarsessão "
    "esci disconnetti disconnettiti chiudisessione uitloggen afmelden loguit wyloguj wylogować wylogowanie odhlásit odhlásiť odhlášení odhlásenie "
    # Swedish, Danish, Norwegian, Finnish, Hungarian, Romanian, Greek, Croatian and Serbian, Turkish
    "loggaut logud loggut loggav kirjauduulos kijelentkezés kilépés deconectare deconectează delogare ieșire αποσύνδεση έξοδος odjava odjavi çıkış cikis oturumukapat "
    # Russian, Ukrainian, Bulgarian
    "выйти выход вийти вихід изход"
)
# What a page may end in. Any other ending is that of a file.
_PAGE_ENDINGS = frozenset({"html", "htm", "xhtml", "php", "asp", "aspx", "jsp", "do", "cfm"})
_WORD = re.compile(r"[^\W\d_]+")
_NEW_WORD = re.compile(r"(?<=[a-z])(?=[A-Z])")  # signOut
_ACCENTS = re.compile("[\u0300-\u036f]")
_A_CROSS = re.compile(r"\s*[xX×✕✖✗✘❌]\ufe0f?\s*")  # what takes a thing out of a list is often called this and nothing else


def _words(text: str) -> list[str]:
    """The words of ``text`` as they are compared: without capitals and accents."""
    return [word.casefold() for word in _WORD.findall(_ACCENTS.sub("", normalize("NFKD", _NEW_WORD.sub(" ", text))))]


NOT_FOLLOWED = frozenset(_words(_WORDS_THAT_ACT))


def followed(links: Iterable[Mapping[str, Any]], address: str) -> list[str]:
    """The paths of ``links`` (``page.js``: ``links``) that can be opened to look at another page of this app.

    Only a plain link to an address of a few plain words: see :data:`MOST_SEGMENTS`. One that asks for something in its
    query is not opened without it either, because that is another address than the one the page has.
    """
    here, home = page_of(address), site(address)
    found: dict[str, str] = {}
    for link in links:
        try:
            path = _openable(str(link["href"]), home)
        except ValueError:  # "http://[bad": the browser keeps such a link as it is written
            continue
        name = str(link["name"])
        if not path or link["acts"] or _does_something(unquote(path)) or _does_something(name) or _A_CROSS.fullmatch(name):
            continue
        page = page_of(home + path)
        if page != here and page not in found:
            found[page] = path
            if len(found) == MOST_LINKS:
                break
    return list(found.values())


def _openable(href: str, home: str) -> str:
    """The path of an address of this app, with the route in its fragment when it has one; '' when it is not to be opened."""
    parts = urlsplit(href)
    if parts.scheme not in ("http", "https") or parts.username or site(href) != home or parts.query:
        return ""
    route = parts.fragment if re.match(r"!?/", parts.fragment) else ""
    path = (parts.path or "/") + (f"#{route}" if route else "")
    segments = [*_segments(parts.path), *_segments(route.lstrip("!"))]
    if len(segments) > MOST_SEGMENTS or not all(map(_is_plain, segments)):
        return ""
    names = [_words(one) for one in segments]
    if any(_NO_PAGES.intersection(name) for name in names) or any(_NO_PAGES_BELOW.intersection([*name, "".join(name)]) for name in names[:-1]):
        return ""
    written = unquote(path)
    if len(path) > MAX_PATH or mask_here()(written) != written or any(without_tokens(one) != one for one in (parts.path, route)):
        return ""
    return path


def _segments(path: str) -> list[str]:
    """The segments of ``path`` as a person reads them, the last without the ending of a page. An empty one between two others is one too."""
    if not path.strip("/"):
        return []
    segments = [normalize("NFC", unquote(one)) for one in path.removeprefix("/").removesuffix("/").split("/")]
    name, dot, ending = segments[-1].rpartition(".")
    if dot and ending.lower() in _PAGE_ENDINGS:
        segments[-1] = name
    return segments


def _is_plain(segment: str) -> bool:
    """Whether ``segment`` is a word or a few, and so the name of a page: "about-us", "Help". Not "12", "3f2a9c1e" or "xGhKdLs"."""
    return bool(_PLAIN.fullmatch(segment)) and all(word[1:] == word[1:].lower() for word in re.split("[-_]", segment))


def _does_something(text: str) -> bool:
    """Whether a word of ``text`` is one of :data:`NOT_FOLLOWED`, or two beside each other are ("log out", "sign-out")."""
    words = _words(text)
    if any(word in NOT_FOLLOWED for word in (*words, *(one + two for one, two in zip(words, words[1:])))):
        return True
    return any(word.startswith(("logout", "logoff", "signout", "signoff")) for word in words)  # "logoutall"
