"""Which pages are opened to be looked at: the known ones, then the ones they link to, and never for ever.

Nothing here opens a browser: ``_open`` stands in for ``measure.py: measure_pages``, which asks for the next page when it
has measured the last. The links are a page's own text, so some of these pages are written to keep the browser busy.
"""

from __future__ import annotations

import time

import pytest

from contexer.look.models import Look, PageFacts
from contexer.look.pages import MAX_LINKS, SENDS, SLOW_SECONDS, Pages, may_follow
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


def test_a_link_that_leads_somewhere_else_may_have_ended_the_session_on_the_server() -> None:
    """The cookie stays, and the app sends whoever it forgot to a page for everybody. "/about" that leads to "/en/about" is lost with it."""
    looks: list[Look] = []
    pages = Pages(["/", "/old"], looks, most=10, linked=10, sign_in="/login")
    asked = _open(pages, looks, {"/": ["/a", "/door", "/b"]}, old=Look(path="/new", pages=FACTS), door=Look(path="/public", pages=FACTS))
    assert asked == ["/", "/old", "/a", "/door"] and "session may have ended" in pages.stopped and pages.left == 1
    assert [look.path for look in looks] == ["/", "/new", "/a"] and pages.signed_out  # the known one is the app's own way to a page


def test_a_link_that_leads_out_of_the_app_may_have_ended_it_too() -> None:
    looks: list[Look] = []
    pages = Pages(["/"], looks, most=10, linked=10, sign_in="/login")
    asked = _open(pages, looks, {"/": ["/door", "/b"]}, door=Look(path="/door", problem="it led to a page that is not the app's"))
    assert asked == ["/", "/door"] and pages.signed_out and len(looks) == 1


def test_where_nobody_signs_in_a_link_may_lead_elsewhere() -> None:
    asked, pages = _follow({"/": ["/about", "/b"]}, about=Look(path="/en/about", pages=FACTS))
    assert asked == ["/", "/about", "/b"] and pages.opened["/about"] == "/en/about" and not pages.stopped


def test_a_linked_page_that_was_kept_from_sending_is_not_one_of_the_looks() -> None:
    """Its own links are not followed either: what it showed is not what a visitor sees."""
    looks: list[Look] = []
    pages = Pages(["/"], looks, most=10, linked=2)
    asked = _open(pages, looks, {"/": ["/a", "/b", "/c"], "/a": ["/d"]}, a=Look(path="/a", problem=SENDS))
    assert asked == ["/", "/a", "/b"] and [look.path for look in looks] == ["/", "/b"] and list(pages.opened) == ["/", "/b"]
    assert pages.left == 2 and pages.stopped == "" and "1 of them sends something" in pages.why
    pages = Pages(["/a"], looks := [], most=10, linked=2)
    _open(pages, looks, {}, a=Look(path="/a", problem=SENDS))
    assert len(looks) == 1 and pages.why == ""  # of a page that somebody asked for it is a problem like any other


def test_every_page_that_was_opened_for_a_link_is_known_the_ones_thrown_away_too() -> None:
    """They were asked for all the same, and nobody else would say so."""
    looks: list[Look] = []
    pages = Pages(["/"], looks, most=10, linked=10)
    _open(pages, looks, {"/": ["/a", "/b", "/bye", "/c"]}, a=Look(path="/a", problem=SENDS), bye=Look(path="/", lost_cookies=["sid"], pages=FACTS))
    assert pages.followed == ["/a", "/b", "/bye"]


def test_a_page_that_an_earlier_look_has_from_a_link_is_held_to_what_a_linked_page_is() -> None:
    looks: list[Look] = []
    pages = Pages(["/", "/a", "/b"], looks, most=10, linked=0, by_link=["/a"])
    unasked = []
    for path in pages:
        unasked.append(pages.unasked)
        looks.append(Look(path=path, problem=SENDS if path == "/a" else "", pages=[] if path == "/a" else FACTS))
    assert unasked == [False, True, False] and pages.followed == ["/a"] and list(pages.opened) == ["/", "/b"]
    assert "1 of them sends something" in pages.why


@pytest.mark.parametrize("url", [None, "http://localhost:3000", "http://127.0.0.1:3000/x", "http://[::1]:3000"])
def test_links_are_followed_on_this_machine(url: str | None) -> None:
    assert may_follow(4, url=url, limited=False) == (4, "") and may_follow(0, url=url, limited=False) == (0, "")


@pytest.mark.parametrize(
    ("url", "limited", "why"),
    [("https://staging.example.com/app", False, "does not run on this machine"), ("http://10.0.0.4:3000", False, "does not run on this machine"), (None, True, "limits how many requests")],
)
def test_no_link_is_followed_on_another_machine_or_where_requests_are_limited(url: str | None, limited: bool, why: str) -> None:
    allowed, said = may_follow(4, url=url, limited=limited)
    assert allowed == 0 and why in said
    assert may_follow(0, url=url, limited=limited) == (0, "")  # nobody wanted any: there is nothing to say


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


def test_after_a_change_the_pages_from_before_come_first_and_then_the_new_links() -> None:
    """A link can end the session on the server and show nothing of it. The pages a run compares were measured by then."""
    looks = [Look(path="/", after="goal/opens", links=["/about", "/new", "/old-and-never-opened"], pages=FACTS)]
    pages = Pages(["/about", "/notes/3"], looks, most=10, linked=2, not_new=["/", "/about", "/old-and-never-opened"])
    site = {"/new": ["/newer", "/newest"]}
    assert pages.any and _open(pages, looks, site) == ["/about", "/notes/3", "/new", "/newer"]
    assert pages.left == 1


def test_with_nothing_to_open_no_browser_is_asked_for() -> None:
    looks = [Look(path="/", links=["/about"], pages=FACTS)]
    assert not Pages([], looks, most=10, linked=5, not_new=["/about"]).any
    assert Pages([], looks, most=10, linked=5).any and not Pages([], looks, most=10, linked=0).any


def test_a_page_that_signs_out_is_noticed_when_it_is_the_first_one_too() -> None:
    """Only what the start page takes as well, such as a message that is shown once, says nothing of the session."""
    for first, ended in (("/", False), ("/logout", True)):
        looks: list[Look] = []
        pages = Pages([first, "/a"], looks, most=10, linked=0)
        for path in pages:
            looks.append(Look(path=path, pages=FACTS, lost_cookies=["sid"] if path == first else []))
        assert pages.signed_out is ended, first


@pytest.mark.parametrize(
    ("known", "links", "opened"),
    [
        (["/"], ["/index.html", "/about.html"], ["/", "/about.html"]),
        (["/index.html"], ["/"], ["/index.html"]),
        (["/shop"], ["/shop/index.htm", "/index.html", "/"], ["/shop", "/index.html"]),
        (["/index.html#/"], ["/index.html#/settings"], ["/index.html#/", "/index.html#/settings"]),
        (["/"], ["/reindex.html", "/index.html/more"], ["/", "/reindex.html", "/index.html/more"]),
        (["/", "/index.html"], [], ["/", "/index.html"]),  # a person named both
    ],
)
def test_the_page_a_folder_opens_with_is_one_page_under_both_its_names(known: list[str], links: list[str], opened: list[str]) -> None:
    looks: list[Look] = []
    asked = []
    for path in Pages(known, looks, most=10, linked=10):
        asked.append(path)
        looks.append(Look(path=path, links=links if len(asked) == 1 else []))
    assert asked == opened
