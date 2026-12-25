"""Which pages are opened to be looked at: the known ones, then the ones they link to, and never for ever.

Nothing here opens a browser: ``_open`` stands in for ``measure.py: measure_pages``, which asks for the next page when it
has measured the last. The links are a page's own text, so some of these pages are written to keep the browser busy.
"""

from __future__ import annotations

import time

import pytest

from contexer.look.models import Look, PageFacts
from contexer.look.pages import MAX_LINKS, SLOW_SECONDS, Pages
from contexer.look.paths import page_of

FACTS = [PageFacts(width=375, height=812, elements=3)]


def _open(pages: Pages, looks: list[Look], site: dict[str, list[str]], **answers: Look) -> list[str]:
    """Open what ``pages`` asks for. ``site`` holds the links of each page; ``answers`` the look of one that is not plain."""
    asked = []
    for path in pages:
        asked.append(path)
        look = answers.get(path.strip("/")) or Look(path=page_of(path), pages=FACTS)
        looks.append(look.model_copy(update={"links": site.get(path, [])}))
    return asked


def _follow(site: dict[str, list[str]], known: tuple[str, ...] = ("/",), most: int = 10, linked: int = 10, **answers: Look) -> tuple[list[str], Pages]:
    looks: list[Look] = []
    pages = Pages(known, looks, most=most, linked=linked)
    return _open(pages, looks, site, **answers), pages


def test_the_known_pages_come_first_and_then_the_links_of_each_page_in_turn() -> None:
    site = {"/": ["/about", "/notes"], "/settings": ["/help"], "/about": ["/team"], "/notes": ["/about"]}
    asked, pages = _follow(site, known=("/", "/settings", "/"))
    assert asked == ["/", "/settings", "/about", "/notes", "/help", "/team"]
    assert pages.opened == {path: path for path in asked} and pages.left == 0 and pages.stopped == ""


def test_no_more_are_opened_than_were_allowed_and_the_rest_is_counted() -> None:
    site = {"/": [f"/{name}" for name in ("a", "b", "c", "d", "e")]}
    asked, pages = _follow(site, linked=2)
    assert asked == ["/", "/a", "/b"] and pages.left == 3
    asked, pages = _follow(site, most=4)
    assert asked == ["/", "/a", "/b", "/c"] and pages.left == 2
    asked, pages = _follow(site, linked=0)
    assert asked == ["/"] and pages.left == 5  # known of, and left alone


def test_every_known_page_is_opened_even_where_that_is_more_than_all_there_may_be() -> None:
    asked, _ = _follow({"/": ["/x"]}, known=("/", "/1", "/2"), most=2)
    assert asked == ["/", "/1", "/2"]


@pytest.mark.parametrize(
    "links",
    [
        [f"/notes/{n}" for n in range(200)],
        [f"/page-{n}" for n in range(200)],
        [f"/p{n}/edit" for n in range(200)],
        [f"/list?page={n}" for n in range(200)],
        [f"/#/note/{n}" for n in range(200)],
        ["/notes/3f2b8c1e-aaaa-bbbb-cccc-0123456789ab", "/notes/9d2b8c1e-aaaa-bbbb-cccc-0123456789ab"],
    ],
)
def test_links_that_differ_only_in_a_number_are_one_page(links: list[str]) -> None:
    asked, pages = _follow({"/": links})
    assert asked == ["/", links[0]] and pages.left == 0


def test_a_page_that_is_known_or_was_reached_is_not_opened_again_for_its_link() -> None:
    home = Look(path="/dashboard", pages=FACTS)  # the app sent "/" there
    looks: list[Look] = []
    pages = Pages(["/", "/notes/1"], looks, most=10, linked=10)
    asked = _open(pages, looks, {"/": ["/dashboard", "/notes/7", "/", "/new"]}, **{"": home})
    assert asked == ["/", "/notes/1", "/new"]
    assert pages.opened == {"/": "/dashboard", "/notes/1": "/notes/:id", "/new": "/new"}


def test_a_long_list_does_not_keep_the_other_pages_from_being_opened() -> None:
    """The posts of a blog have no number to tell that they are alike: one of a folder, then the others with what is left."""
    posts = [f"/blog/{word}" for word in ("red", "green", "blue", "grey", "pink")]
    asked, _ = _follow({"/": [*posts, "/about", "/docs/start"]}, linked=4)
    assert asked == ["/", "/blog/red", "/about", "/docs/start", "/blog/green"]


def test_a_page_with_ten_thousand_links_costs_nothing_that_can_be_noticed() -> None:
    """Words, not numbers: each of them is a page of its own as far as the address tells."""
    links = [f"/{chr(97 + n // 676 % 26)}{chr(97 + n // 26 % 26)}{chr(97 + n % 26)}/word" for n in range(10_000)]
    began = time.monotonic()
    asked, pages = _follow({"/": links}, linked=5)
    assert len(asked) == 6 and time.monotonic() - began < 2
    assert 0 < pages.left <= MAX_LINKS


@pytest.mark.parametrize("link", ["//evil.example/a", "https://evil.example/a", "\\\\evil.example", "/\\evil.example", "a", "", "/${TOKEN}", "/a\nb", "javascript:x"])
def test_what_is_no_path_of_the_app_is_not_followed(link: str) -> None:
    """``paths.py`` lets none of these through. A look that somebody kept in a file is not made by it."""
    asked, pages = _follow({"/": [link, "/ok"]})
    assert asked == ["/", "/ok"] and pages.left == 0


# -- when to stop ---------------------------------------------------------------------------------------------


def test_an_app_that_limits_requests_is_left_alone_from_there_on() -> None:
    limited = Look(path="/a", problem="the app answered with an error (429)")
    asked, pages = _follow({"/": ["/a", "/b", "/c"]}, a=limited)
    assert asked == ["/", "/a"] and pages.left == 2 and "429" in pages.stopped


def test_another_error_is_that_pages_own() -> None:
    broken = Look(path="/a", problem="the app answered with an error (500)")
    asked, pages = _follow({"/": ["/a", "/b"]}, a=broken)
    assert asked == ["/", "/a", "/b"] and pages.stopped == ""


def test_a_link_that_ended_the_session_is_the_last_one() -> None:
    """The app shows its sign-in from there on: what is measured after it is not the page that was asked for."""
    looks: list[Look] = []
    pages = Pages(["/", "/login"], looks, most=10, linked=10, sign_in="/login?next=/")
    asked = _open(pages, looks, {"/": ["/bye", "/a"], "/bye": ["/b"]}, bye=Look(path="/login", pages=FACTS))
    assert asked == ["/", "/login", "/bye"] and "sign-in" in pages.stopped and pages.left == 1
    # The look is of no page of the app, and whoever holds the session has to sign in again.
    assert [look.path for look in looks] == ["/", "/login"] and list(pages.opened) == ["/", "/login"] and not pages.linked and pages.signed_out


def test_a_link_that_took_the_cookies_of_the_session_ended_it_wherever_it_led() -> None:
    looks: list[Look] = []
    pages = Pages(["/"], looks, most=10, linked=10, sign_in="/login")
    asked = _open(pages, looks, {"/": ["/a", "/bye", "/b"]}, bye=Look(path="/", pages=FACTS, lost_cookies=["sid"]))
    assert asked == ["/", "/a", "/bye"] and "ended the session" in pages.stopped and pages.left == 1
    assert [look.path for look in looks] == ["/", "/a"] and list(pages.opened) == ["/", "/a"] and pages.signed_out


def test_a_cookie_that_the_first_page_takes_too_is_not_the_session() -> None:
    """A message that is shown once is kept in one: every page that is opened with this state takes it."""
    first, other = Look(path="/", pages=FACTS, lost_cookies=["flash"]), Look(path="/a", pages=FACTS, lost_cookies=["flash"])
    looks: list[Look] = []
    pages = Pages(["/"], looks, most=10, linked=10)
    assert _open(pages, looks, {"/": ["/a", "/b"]}, **{"": first, "a": other}) == ["/", "/a", "/b"]
    assert pages.stopped == "" and not pages.signed_out and len(looks) == 3


def test_a_page_a_check_opens_is_kept_when_it_ends_the_session_and_no_link_is_followed_then() -> None:
    looks: list[Look] = []
    pages = Pages(["/", "/bye", "/known"], looks, most=10, linked=10)
    asked = _open(pages, looks, {"/": ["/a"]}, bye=Look(path="/bye", pages=FACTS, lost_cookies=["sid"]))
    assert asked == ["/", "/bye", "/known"] and len(looks) == 3 and pages.signed_out
    assert "ended the session" in pages.stopped and pages.left == 1


def test_what_the_cookies_were_called_is_in_no_file() -> None:
    assert "lost_cookies" not in Look(path="/", lost_cookies=["sid"]).model_dump_json()


def test_a_slow_page_is_the_last_one(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]
    monkeypatch.setattr("contexer.look.pages.monotonic", lambda: clock[0])
    looks: list[Look] = []
    pages = Pages(["/"], looks, most=10, linked=10)
    asked = []
    for path in pages:
        asked.append(path)
        clock[0] += SLOW_SECONDS + 1 if path in ("/", "/b") else 0.5  # a slow start page is what a dev server has
        looks.append(Look(path=path, links=["/a", "/b", "/c"], pages=FACTS))
    assert asked == ["/", "/a", "/b"] and pages.left == 1 and "took" in pages.stopped


def test_whoever_opens_them_can_tell_a_linked_page_from_a_known_one() -> None:
    """A run that has no time left says that the known pages were not all measured, and says nothing about the others."""
    looks: list[Look] = []
    pages = Pages(["/", "/known"], looks, most=10, linked=2)
    told = []
    for path in pages:
        told.append((path, pages.following))
        looks.append(Look(path=path, links=["/a", "/b", "/c"], pages=FACTS))
    assert told == [("/", False), ("/known", False), ("/a", True), ("/b", True)]


def test_a_page_whose_turn_was_cut_off_does_not_count_as_opened() -> None:
    looks: list[Look] = []
    pages = Pages(["/"], looks, most=10, linked=10)
    going = iter(pages)
    assert next(going) == "/"
    looks.append(Look(path="/", links=["/hangs", "/b"], pages=FACTS))
    assert next(going) == "/hangs"
    going.close()  # type: ignore[attr-defined]
    assert pages.opened == {"/": "/"} and pages.left == 2


# -- after a change -------------------------------------------------------------------------------------------


def test_after_a_change_the_new_links_come_first_and_then_the_pages_from_before() -> None:
    looks = [Look(path="/", after="goal/opens", links=["/about", "/new", "/old-and-never-opened"], pages=FACTS)]
    pages = Pages(["/about", "/notes/3"], looks, most=10, linked=2, not_new=["/", "/about", "/old-and-never-opened"], linked_first=True)
    site = {"/new": ["/newer", "/newest"]}
    assert pages.any and _open(pages, looks, site) == ["/new", "/newer", "/about", "/notes/3"]
    assert pages.left == 1


def test_with_nothing_to_open_no_browser_is_asked_for() -> None:
    looks = [Look(path="/", links=["/about"], pages=FACTS)]
    assert not Pages([], looks, most=10, linked=5, not_new=["/about"]).any
    assert Pages([], looks, most=10, linked=5).any and not Pages([], looks, most=10, linked=0).any
