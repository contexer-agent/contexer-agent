"""Where the app sent the browser, read from two addresses and the goal's words; no model is asked (#342).

Most redirects are how an app works: a default tab, a workspace in the path, a page that does not exist yet. The one
that makes a draft worthless is a step somebody has to finish first (a sign-in, onboarding, terms, a payment): the
checks are then made from that form. ``grounding.py`` holds a draft for such a step only, and says every other one.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urlsplit

from contexer.observer.network import _host, without_tokens

# Not every two letters, and not Croatian: /hr/staff is a department more often.
_LANGUAGE = re.compile(
    r"(ar|bg|bn|ca|cs|da|de|el|en|es|et|fa|fi|fr|he|hi|hu|id|it|ja|ko|lt|lv|ms|nb|nl|no|pl|pt|ro|ru|sk|sl|sr|sv|th|tr|uk|ur|vi|zh)"
    r"([-_]([a-z]{2}|[a-z]{4}|419))?",
    re.IGNORECASE,
)
_PAGE_FILE = re.compile(r"\.(html?|php|aspx?)$", re.IGNORECASE)
# Pages about a step, and pages that say there is none.
_NO_STEP = re.compile(r"docs?|help|guides?|blog|40\d|500|(.*-)?not-?found|error|forbidden|unauthori[sz]ed", re.IGNORECASE)
SIGN_IN = "sign-in"
# Each step: what a path segment is called that can be nothing else, what one is called that may also be a section
# (/settings/billing), and how a goal speaks of it.
_STEPS = {
    name: tuple(re.compile(words, re.IGNORECASE) for words in row)
    for name, row in {
        SIGN_IN: (r"(log|sign)[-_]?[io]n|sso|connexion|anmelden", r"auth|authenticate|authorize", r"\b(log|sign)(s|ged|ging|ed|ing)?[\s-]?(in|on|out|off|up)\b"),
        "onboarding": (r"onboarding|get(ting)?[-_]started|(complete|finish|create)[-_]profile", r"setup|welcome|wizard", r"\bonboard"),
        "terms": (r"accept[-_]terms|terms[-_]of[-_]\w+", r"terms|consent|legal|accept", r"\b(terms|consent)\b"),
        "verification": (r"(verify|confirm)[-_]e?mail|e?mail[-_]verification", r"verify|verification|confirm", r"\bverif"),
        "second factor": (r"two[-_]?factor.*|[2m]fa|otp", r"challenge", r"\b(two[\s-]?factor|[2m]fa)\b"),
        "payment": (r"(choose|select)[-_](a[-_])?plan|paywall", r"billing|payment|checkout|subscribe|upgrade", r"\b(billing|pay|paying|payment|subscri\w+)\b"),
        "organisation": (
            r"(choose|select|switch)[-_](an?[-_])?(org\w*|workspace|team|tenant|company|account)", r"organi[sz]ations?|workspaces?|tenants?",
            r"\b(organi[sz]ation|workspace|tenant)s?\b",
        ),
    }.items()
}  # fmt: skip


def _names(address: str) -> list[str]:
    """The segments of the path in lower case, without the language in front and the ending of a file."""
    names = [_PAGE_FILE.sub("", name).lower() for name in urlsplit(address).path.split("/") if name]
    return names[1:] if names and _LANGUAGE.fullmatch(names[0]) else names


def same_site(asked: str, landed: str) -> bool:
    """One host, whatever the port and scheme: an app on this machine may answer at more than one."""
    return _host(asked).removeprefix("www.") == _host(landed).removeprefix("www.")


def same_page(asked: str, landed: str) -> bool:
    """Whether ``landed`` is the page that was asked for: a language, an ending or a slash more or less. Also for no page."""
    if urlsplit(landed).scheme not in ("http", "https"):
        return True
    return same_site(asked, landed) and _names(asked) == _names(landed)


def below(asked: str, landed: str) -> bool:
    """Whether the names of ``asked`` are all in ``landed``, in order: its default tab, or it in a workspace or a section."""
    rest = iter(_names(landed))
    return same_site(asked, landed) and all(name in rest for name in _names(asked))


def step(asked: str, landed: str) -> str:
    """The step somebody has to finish that ``landed`` is, or "".

    A name that may also be a section counts only when it is new and the page that was asked for is gone.
    """
    before, after = _names(asked), _names(landed)
    if not after or any(_NO_STEP.fullmatch(name) for name in after):
        return ""
    gone = bool(before) and before[-1] not in after
    for name, (sure, perhaps, _) in _STEPS.items():
        if any(sure.fullmatch(old) or perhaps.fullmatch(old) for old in before):
            continue
        if sure.fullmatch(after[-1]) or (gone and any(sure.fullmatch(new) or perhaps.fullmatch(new) for new in after)):
            return name
    return ""


def about(goal: str, found: str, landed: str) -> bool:
    """Whether ``goal`` speaks of the step ``found``, by its name or by the page's. One that signs in first is not about onboarding."""
    if _STEPS[found][2].search(goal):
        return True
    page, said = (" ".join(re.findall(r"[^\W_]+", text.lower())) for text in (_names(landed)[-1], goal))
    return f" {page} " in f" {said} "


def place(address: str, app_url: str, mask: Callable[[str], str]) -> str:
    """``address`` as it is said to a person and a model: its path, with the host when it is another site."""
    path = without_tokens(mask(urlsplit(address).path or "/"))[:120]
    here, there = urlsplit(app_url), urlsplit(address)
    return path if here.netloc == there.netloc else there.netloc + path
