"""One approved check with its last press as a double click, before a passed run is handed over (#630).

Seen live: ten of ten checks were proven, and a double click on "Save payment" with 10 took 20 off the balance. A check presses
once. So code takes one check that types into a form and saves it by a button (:func:`to_press`), and replays it up to that
press, which is a double click then (``verification/twice.py``). Two requests that are the same and that the server both answered
with success (:func:`sent_again`) are a fact a program saw. No model has a part in it.

It asks for the one repair a review has, and it is no verdict: a run whose checks passed has passed with it as well. Still there
after the repair, it is a note for a person. What a page sends with a click can be much else than a form, so a request counts
only when it has a value in it that the check typed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, unquote_plus, urlsplit

from contexer.contract.gaps import saved_and_seen
from contexer.crew.reviewer import ReviewNote
from contexer.observer.network import _request, may_store
from contexer.oneline import one_line
from contexer.verification.checks import Check, CheckResult, Expectation
from contexer.verification.twice import Post

FOLDER = "double-press"
# A replay takes some seconds, and the repair it may ask for needs time too: with less than this left nothing is tried.
LEAST_SECONDS = 60.0
_MOST_CHARS = 60
_ONE_SAVE = re.compile(r"POST (?P<path>/.*) 2\d\d")
# A POST that saves nothing, or that may be sent twice: a sign-in, a search, a preview, a counter of visits.
_NO_SAVE = re.compile(
    r"/(?:log-?in|log-?on|log-?out|sign-?in|sign-?out|authenticate|token|refresh|search|autocomplete|suggest(?:ions)?|preview|validate|verify|calculate|estimate"
    r"|track(?:ing)?|analytics|telemetry|collect|metrics|beacon)/?$",
    re.IGNORECASE,
)
# What tells a server that the second request is the first one again: a header, or a field of what is sent.
_KEY = r"(?:idempoten[\w-]*|dedup[\w-]*|(?:client|form)?[_-]?request[_-]?id|submission[_-]?id)"
_KEY_HEADER = re.compile(rf"(?:x-)?{_KEY}", re.IGNORECASE)
_KEY_FIELD = re.compile(rf"(?<![\w-]){_KEY}[\"']?\s*[:=\r\n]", re.IGNORECASE)
_A_RECORD = re.compile(r'"(?:_?id|uuid)"\s*:')
_BOUNDARY = re.compile(r"boundary=\"?([^\";]+)")
_A_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?!\w)")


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
    once: bool = False  # the form was sent and saved: that it was not sent twice says something then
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
    forms = [post for post in posts if post.saved and may_store("POST", post.url, "fetch", post.body) and _carries(post, typed)]
    pairs = ((one, other) for n, one in enumerate(forms) for other in forms[n + 1 :])
    return SentAgain(bool(forms), next((pair for pair in pairs if _the_same(*pair) and not _known_again(*pair)), None))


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
    return one.answer == other.answer and _A_RECORD.search(one.answer.decode("utf-8", "replace")) is not None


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
    """Whether ``text`` has ``value`` as a whole word or number; an amount may be sent in its hundredths."""
    value = " ".join(value.split()).casefold()
    if re.search(rf"(?<![\w.]){re.escape(value)}(?!\w)", text):
        return True
    try:
        number = Decimal(value)
    except InvalidOperation:
        return False
    return number.is_finite() and any(Decimal(found) in (number, number * 100) for found in _A_NUMBER.findall(text))


def twice_note(button: str, pair: tuple[Post, Post], typed: Sequence[str], mask: Callable[[str], str] = str, *, again: bool = False) -> ReviewNote:
    """What the double click sent, as a note code stands behind. ``again``: after the repair, and then it is for a person."""
    name = _short(button, typed, mask)
    first, second = (_short(_request("POST", post.url, mask), typed, mask) for post in pair)
    double = f'double click on "{name}" sends the same form twice.'
    return _note(
        f"{'After the repair a' if again else 'A'} {double} A program pressed it twice in a row in the browser: the page sent {first} two times with the same "
        f"content, and the server answered {pair[0].status} and {pair[1].status}. What it saves may be there twice.",
        f'"{name}", first press: {first} {pair[0].status}\n"{name}", second press: {second} {pair[1].status}, with the same content',
        for_person=again,
    )


def shown_button(pressed: Pressed, mask: Callable[[str], str] = str) -> str:
    """The name of the button as a run keeps it in its state."""
    return _short(pressed.button, pressed.typed, mask)


def not_known_note(button: str, mask: Callable[[str], str] = str) -> ReviewNote:
    """It sent the form twice before the repair, and the replay after it could not be done: nobody has seen that it is gone."""
    said = f'A double click on "{_short(button, (), mask)}" sent the same form twice before the repair, and a program could not try it again after it.'
    return _note(said, "", for_person=True)


def _note(explanation: str, evidence: str, **more: Any) -> ReviewNote:
    return ReviewNote(severity="medium", category="logic", source="press", backed=True, explanation=explanation, evidence=evidence, **more)


def _short(text: str, typed: Sequence[str], mask: Callable[[str], str]) -> str:
    """``text`` on one line, without a secret or a value the check typed. Both are taken out before it is cut."""
    line = mask(text)
    for value in sorted({said for one in typed for said in (one.strip(), quote(one.strip(), safe=""))} - {""}, key=len, reverse=True):
        line = re.sub(rf"(?<!\w){re.escape(value)}(?!\w)", "…", line, flags=re.IGNORECASE)
    return one_line(line, _MOST_CHARS)
