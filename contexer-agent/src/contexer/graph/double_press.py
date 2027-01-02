"""One approved check with its last press as a double click, before a passed run is handed over (#630).

Seen live: ten of ten checks were proven, and a double click on "Save payment" with 10 took 20 off the balance. A check presses
once. So code takes one check that types into a form and saves it by a button (:func:`to_press`), and replays it up to that
press, which is a double click then (``verification/twice.py``). Two requests that are the same and that the server both answered
with success (:func:`sent_again`) are a fact a program saw. No model has a part in it.

Whether the second one counted, the requests do not say: one that only sets a value does no harm twice. So the same check is
replayed once more with one press, and what the page shows when it is opened again is compared (:class:`Reopened`, :func:`compared`).
Where it differs, a second replay with one press shows whether the page says something else each time by itself.

When that differs it asks for the one repair a review has, else it is a note for a person. It is no verdict: a run whose checks passed has passed with it as well. Still there
after the repair, it is a note for a person. What a page sends with a click can be much else than a form, so a request counts
only when it has a value in it that the check typed.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote, unquote_plus, urlsplit

from contexer.contract.gaps import saved_and_seen
from contexer.crew.reviewer import ReviewNote
from contexer.observer.network import _request, may_store
from contexer.oneline import one_line
from contexer.verification.checks import Check, CheckResult, Expectation
from contexer.verification.twice import Post

if TYPE_CHECKING:
    from pathlib import Path

    from playwright.async_api import Page

FOLDER = "double-press"
# For one replay with its resets and the pages it opens again: with less than this left for each that may be needed, none is made.
LEAST_SECONDS = 60.0
# What the page shows after the two presses, beside what it shows after one: "more" lines, something "other", or the "same".
Shows = Literal["more", "other", "same", "unknown"]
_MOST_CHARS = 60
_ONE_SAVE = re.compile(r"POST (?P<path>/.*) 2\d\d")
# A POST that saves nothing, or that may be sent twice: a sign-in, a search, a preview, a counter of visits.
_NO_SAVE = re.compile(
    r"/(?:log-?in|log-?on|log-?out|sign-?in|sign-?out|authenticate|token|refresh|search|autocomplete|suggest(?:ions)?|preview|validate|verify|calculate|estimate"
    r"|track(?:ing)?|analytics|telemetry|collect|metrics|beacon|session|quote|convert|filter|query|auth/callback/.*)/?$",
    re.IGNORECASE,
)
# What tells a server that the second request is the first one again: a header, or a field of what is sent.
_KEY = r"(?:idempoten[\w-]*|dedup[\w-]*|(?:client|form)?[_-]?request[_-]?id|submission[_-]?id)"
_KEY_HEADER = re.compile(rf"(?:x-)?{_KEY}", re.IGNORECASE)
_KEY_FIELD = re.compile(rf"(?<![\w-]){_KEY}[\"']?\s*[:=\r\n]", re.IGNORECASE)
_ID_NAMES = ("id", "_id", "uuid")
_BOUNDARY = re.compile(r"boundary=\"?([^\";]+)")
_A_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?!\w)")
_IN_THOUSANDS = re.compile(r"(?<![\w.,])\d{1,3}(?:,\d{3})+(?![\w,])")
_NEARLY = Decimal("0.000001")  # 19.99 * 100 is 1998.9999999999998 in a browser
# The time of day on a page, and how long ago something was, is another one in each replay, whatever was saved.
_TIME_OF_DAY = re.compile(r"\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:\s?[AaPp]\.?[Mm]\b\.?)?Z?")
_AGO = re.compile(r"\bjust now\b|\b(?:\d+|an?|one|a few)\s*(?:s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?)\s+ago\b", re.IGNORECASE)
_OPENS_SECONDS, _IDLE_SECONDS, _STILL_SECONDS, _RESTS_SECONDS = 10.0, 4.0, 0.7, 4.0


@dataclass(frozen=True)
class Pressed:
    """The check to replay: it ends with its last press, which is step ``at``."""

    check_id: str
    check: Check
    at: int
    button: str
    typed: list[str]


@dataclass(frozen=True)
class SentAgain:
    sent: int = 0  # how often the form was sent, whatever came of it: only one says that it is not sent twice
    saved: int = 0  # how many of them the server answered with success
    pair: tuple[Post, Post] | None = None


def to_press(goal: str, checks: Sequence[tuple[str, Check, CheckResult | None]], only: str = "") -> Pressed | None:
    """The one check whose last press is tried as a double click; None when there is none.

    Its replay has passed, and that press sent the app exactly one ``POST``, which the server answered with success. One that
    sees the value it saved comes first. ``only``: this one, whatever its replay sent, as it was taken before a repair.
    """
    can: list[tuple[bool, Pressed]] = []
    for check_id, check, result in checks:
        at = max((n for n, step in enumerate(check.steps, 1) if step.action in ("click", "press")), default=0)
        target = check.steps[at - 1].target if at else None
        if target is None or target.role != "button" or check.steps[at - 1].action != "click" or check.secrets() or (only and check_id != only):
            continue
        since = 0
        if not only:
            posts = [line for line in result.press_sent if line.startswith("POST ")] if result is not None and result.passed and not result.stubbed else []
            one = _ONE_SAVE.fullmatch(posts[0]) if len(posts) == 1 else None
            if result is None or one is None or _NO_SAVE.search(one["path"]):
                continue
            if result.writes != result.press_sent:  # an earlier press sent something too: what was typed before it was for that one
                since = max((n for n, step in enumerate(check.steps[: at - 1], 1) if step.action in ("click", "press")), default=0)
        typed = [step.value for step in check.steps[since : at - 1] if step.action == "fill" and step.value and step.value.strip()]
        if not typed:
            continue
        # Its own expectations are about one press, so what comes after that press is left out.
        until = check.model_copy(update={"steps": check.steps[:at], "expect": [Expectation(kind="url", matches=".")]})
        seen = any(saves_at == at - 1 for _step, saves_at in saved_and_seen(goal, check))
        can.append((not seen, Pressed(check_id, until, at, target.name or target.describe(), typed)))
    return min(can, key=lambda one: one[0])[1] if can else None


def sent_again(posts: Sequence[Post], typed: Sequence[str]) -> SentAgain:
    """Whether two of ``posts`` are the same form, sent and saved twice. Only one with a value of ``typed`` in it is of the form."""
    forms = [post for post in posts if may_store("POST", post.url, "fetch", post.body) and _carries(post, typed)]
    saved = [post for post in forms if post.saved]
    pairs = ((one, other) for n, one in enumerate(saved) for other in saved[n + 1 :])
    return SentAgain(len(forms), len(saved), next((pair for pair in pairs if _the_same(*pair) and not _known_again(*pair)), None))


def _the_same(one: Post, other: Post) -> bool:
    return one.url == other.url and _sent(one) == _sent(other)


def _sent(post: Post) -> bytes:
    """The body without the mark between the parts of form data, which the browser makes up for each request."""
    mark = _BOUNDARY.search(post.headers.get("content-type", ""))
    return post.body.replace(mark[1].encode(), b"") if mark else post.body


def _known_again(one: Post, other: Post) -> bool:
    """Whether the server can know the second for the first, or showed that it did: the same key, or the same record as its answer."""
    keys = [{name: value for name, value in post.headers.items() if _KEY_HEADER.fullmatch(name)} for post in (one, other)]
    if any(keys[1].get(name) == value for name, value in keys[0].items()) or _KEY_FIELD.search(one.body.decode("utf-8", "replace")):
        return True
    return one.answer == other.answer and _names_a_new_record(one)


def _names_a_new_record(post: Post) -> bool:
    """Whether the answer is a record with an id of its own, at its top or in the one object it consists of.

    An id that the request has too, in its address or its body, is of what the form belongs to: the loan of a payment.
    """
    try:
        answer = json.loads(post.answer)
    except (ValueError, RecursionError):  # not JSON
        return False
    if isinstance(answer, dict) and len(answer) == 1 and isinstance(inner := next(iter(answer.values())), dict):
        answer = inner
    if not isinstance(answer, dict):
        return False
    asked = f"{unquote_plus(urlsplit(post.url).path)} {unquote_plus(post.body.decode('utf-8', 'replace'))}"
    ids = [str(answer[name]) for name in _ID_NAMES if isinstance(answer.get(name), (str, int)) and answer[name] != ""]
    return any(not re.search(rf"(?<![\w-]){re.escape(one)}(?![\w-])", asked) for one in ids)


def _carries(post: Post, typed: Sequence[str]) -> bool:
    raw = f"{post.body.decode('utf-8', 'replace')} {urlsplit(post.url).query}"
    texts = [raw, unquote_plus(raw)]
    try:
        texts.append(json.dumps(json.loads(post.body), ensure_ascii=False))
    except (ValueError, RecursionError):  # not JSON
        pass
    said = [" ".join(text.replace("\\n", " ").split()).casefold() for text in texts]
    return any(_holds(text, value) for value in typed for text in said)


def _holds(text: str, value: str) -> bool:
    """Whether ``text`` has ``value`` as a whole word or number; an amount may be sent in its hundredths, or with "," in it."""
    value, text = _plain(" ".join(value.split()).casefold()), _plain(text)
    if re.search(rf"(?<![\w.]){re.escape(value)}(?!\w)", text):
        return True
    try:
        number = Decimal(value)
    except InvalidOperation:
        return False
    found = [Decimal(one) for one in _A_NUMBER.findall(text)]
    return number.is_finite() and any(abs(one - wanted) < _NEARLY for one in found for wanted in (number, number * 100))


def _plain(text: str) -> str:
    return _IN_THOUSANDS.sub(lambda found: found[0].replace(",", ""), text)


class Reopened:
    """What the pages of a replay show when they are opened again after its last press: the one it ended on and the one with the form.

    Its two functions are for the runner (``before_step`` and ``on_judged``). ``wanted``: asked when the page is there. What was
    read is kept in memory only.
    """

    def __init__(self, at: int, wanted: Callable[[], bool] = lambda: True) -> None:
        self._at, self._wanted, self._form = at, wanted, ""
        self.shown: dict[str, tuple[str, ...] | None] = {}  # by address; None: it does not come to rest

    async def before_step(self, step: int, page: Page) -> None:
        if step == self._at:
            self._form = page.url

    async def on_judged(self, _id: str, _check: Check, page: Page, _folder: Path | None) -> None:
        if self._wanted():
            for url in dict.fromkeys(url for url in (page.url, self._form) if url):
                self.shown[urlsplit(url)._replace(scheme="", netloc="").geturl()] = None  # also when the time for it ends meanwhile
                self.shown[urlsplit(url)._replace(scheme="", netloc="").geturl()] = await _shows(page, url)


async def _shows(page: Page, url: str) -> tuple[str, ...] | None:
    """The lines of the page at ``url``, opened anew; None when it is no page, has none, or does not say the same a second time."""
    read = list[tuple[str, ...]]()
    with contextlib.suppress(Exception):  # it cannot be opened, or never stops asking its server
        for again in (False, True):
            if again:
                await asyncio.sleep(1.0)  # "2 seconds ago" says something else by then
            await page.goto("about:blank")  # an address with a "#" is not opened again from itself, and one that was sent is not sent again
            opened = await page.goto(url, timeout=_OPENS_SECONDS * 1000)
            if opened is not None and opened.status >= 400:
                return None
            await page.wait_for_load_state("networkidle", timeout=_IDLE_SECONDS * 1000)
            read.append(await _at_rest(page))
    return read[0] if len(read) == 2 and read[0] and read[0] == read[1] else None


async def _at_rest(page: Page) -> tuple[str, ...]:
    """Its lines once they stay as they are for a moment; none when they go on changing."""
    ends, since, last = time.monotonic() + _RESTS_SECONDS, time.monotonic(), ""
    while time.monotonic() < ends:
        text = await page.locator("body").inner_text(timeout=2000)
        if text != last:
            since, last = time.monotonic(), text
        elif time.monotonic() - since >= _STILL_SECONDS:
            return _lines(text)
        await asyncio.sleep(0.1)
    return ()


def _lines(text: str) -> tuple[str, ...]:
    """The lines of a page in an order of their own: where a line stands says nothing of how often it was saved.

    A mark stands for a time: what it says differs between two replays, and how many there are (booked times) can have doubled.
    """
    lines = (" ".join(_AGO.sub("…", _TIME_OF_DAY.sub("…", line)).split()) for line in text.splitlines())
    return tuple(sorted(line for line in lines if line))


def compared(double: Reopened, single: Reopened) -> Shows:
    """What the pages show in the first replay, beside what the same pages show in the second."""
    both = [(after, once) for url, after in double.shown.items() if after is not None and (once := single.shown.get(url)) is not None]
    if any(len(after) > len(once) for after, once in both):
        return "more"
    if any(after != once for after, once in both):
        return "other"
    return "same" if both and len(both) == len(double.shown) == len(single.shown) else "unknown"


_SHOWS: dict[str, str] = {
    "more": "Opened again, the page has more on it than after one press, so what was saved is there twice.",
    "other": "Opened again, the page shows something else than after one press, so the second press counted too.",
    "same": "Opened again, the page shows the same as after one press, apart from times. It may only set a value, and then nothing is wrong; or what is there twice is not on that page.",
    "unknown": "Whether what it saves is there twice could not be told from the page.",
}


def twice_note(button: str, pair: tuple[Post, Post], typed: Sequence[str], mask: Callable[[str], str] = str, *, again: bool = False, shows: Shows = "other") -> ReviewNote:
    """What the double click sent, as a note code stands behind.

    It is for a person after the repair (``again``), when nothing was compared, and when the page does not show that the second press counted (``shows``).
    """
    name = _short(button, typed, mask)
    first, second = (_short(_request("POST", post.url, mask), typed, mask) for post in pair)
    double = f'double click on "{name}" sends the same form twice.'
    return _note(
        f"{'After the repair a' if again else 'A'} {double} A program pressed it twice in a row in the browser: the page sent {first} two times with the same "
        f"content, and the server answered {pair[0].status} and {pair[1].status}. {'What it saves may be there twice.' if again else _SHOWS[shows]}",
        f'"{name}", first press: {first} {pair[0].status}\n"{name}", second press: {second} {pair[1].status}, with the same content',
        for_person=again or shows in ("same", "unknown"),
    )


def shown_button(pressed: Pressed, mask: Callable[[str], str] = str) -> str:
    """The name of the button as a run keeps it in its state."""
    return _short(pressed.button, pressed.typed, mask)


def not_known_note(button: str, mask: Callable[[str], str] = str) -> ReviewNote:
    """It sent the form twice before the repair, and after it a replay could not be done, or sent more than one that are not the same."""
    said = f'A double click on "{_short(button, (), mask)}" sent the same form twice before the repair, and a program could not tell whether that is gone after it.'
    return _note(said, "", for_person=True)


def _note(explanation: str, evidence: str, **more: Any) -> ReviewNote:
    return ReviewNote(severity="medium", category="logic", source="press", backed=True, explanation=explanation, evidence=evidence, **more)


def _short(text: str, typed: Sequence[str], mask: Callable[[str], str]) -> str:
    """``text`` on one line, without a secret or a value the check typed. Both are taken out before it is cut."""
    line = mask(text)
    for value in sorted({said for one in typed for said in (one.strip(), quote(one.strip(), safe=""))} - {""}, key=len, reverse=True):
        line = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)", "…", line, flags=re.IGNORECASE)
    return one_line(line, _MOST_CHARS)
