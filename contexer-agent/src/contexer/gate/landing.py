"""Where the app sent the browser, read from two addresses and the goal's words; no model is asked (#342).

Most redirects are how an app works: a default tab, a workspace in the path, a page that does not exist yet. The one
that makes a draft worthless is a step somebody has to finish first (a sign-in, onboarding, terms, a payment): the
checks are then made from that form. ``grounding.py`` holds a draft for such a step only, and says every other one.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import unquote, urlsplit

from contexer.observer.network import _host, without_tokens

# Not every two letters, and not Croatian: /hr/staff is a department more often.
_LANGUAGE = re.compile(
    r"(ar|bg|bn|ca|cs|da|de|el|en|es|et|fa|fi|fr|he|hi|hu|id|it|ja|ko|lt|lv|ms|nb|nl|no|pl|pt|ro|ru|sk|sl|sr|sv|th|tr|uk|ur|vi|zh)"
    r"([-_]([a-z]{2}|[a-z]{4}|419))?",
    re.IGNORECASE,
)
_PAGE_FILE = re.compile(r"\.(html?|php|aspx?)$", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+")
# These lists are closed (#342): a name they miss is a limit, said in docs/usage.md, and not one more word here.
# Pages about a step, and pages that say there is none.
_NO_STEP = re.compile(
    r"docs?|documentation|manual|handbook|help|support|faq|guides?|learn|academy|tutorials?|wiki|reference|blog"
    r"|40\d|500|(.*-)?not-?found|error|forbidden|unauthori[sz]ed",
    re.IGNORECASE,
)
SIGN_IN = "sign-in"
# A label of a host that is a sign-in where its path says nothing: https://login.example.com/
_SIGN_IN_HOSTS = {"login", "signin", "auth", "accounts", "sso", "id"}
# What else a sign-in page is for (#380): registering as a person, and a forgotten password. The forms that count, and no others
# ("register a loan" and "the cash register" are about pages behind it, and a draft stops). A form can still be about a record, so
# a draft that goes on for one of these alone always says which page it was made from.
_OWN = r"(a|an|the|their|your|my|his|her)"
_CREDENTIAL = (
    rf"({_OWN}\s+)?(name\s*(,|and|,\s*and)\s*)?(\w+\s+)?(e-?mail|password|google|github|gitlab|microsoft|apple|facebook|linkedin|discord|slack)\b"
    r"(?!\s+(account\s+for|records?|entry|entries)\b)"
)
_PERSON = r"(visitors?|guests?|users?|customers?|people|person|someone|anyone|i)"
_BESIDE_SIGN_IN = re.compile(
    "|".join(
        (
            # "Users can register.", "I want to register so that ...", "register with an email and a password"
            rf"(^\W*|\b({_PERSON}|can|could|may|must|cannot|wants?\s+to|how\s+to|able\s+to)\s+)registers?(\s*($|[.!?\n])|\s+so\s+that\b|\s+(with|using|via)\s+{_CREDENTIAL})",
            rf"\bregistering\s+(with|using|via)\s+{_CREDENTIAL}",
            r"\b(registration|register)\s+(form|page)\b[^.]{0,200}\bpassword\b",
            # "Visitors can create an account", "create an account with an email"
            rf"\b{_PERSON}\s+((can|could|may|must|wants?\s+to)\s+)?creates?\s+(an|their|my)\s+(new\s+)?account\b(?!\s+for\b)",
            rf"\bcreate\s+(an|their|my)\s+(new\s+)?account\s+(with|using|via)\s+{_CREDENTIAL}",
            # "a forgot password link", "whoever forgot their password", "reset their password"
            r"\bforgot(ten)?\W+(\w+\W+){0,2}password\b",
            r"\breset(s|ting)?\s+(their|your|my|his|her)\s+(own\s+|forgotten\s+)?password\b",
        )
    ),
    re.IGNORECASE,
)
# Each step: what a path segment is called that can be nothing else, what one is called that may also be a section
# (/settings/billing), and how a goal asks for it. A noun does not: "a workspace member" is not about choosing one.
_STEPS = {
    name: tuple(re.compile(words, re.IGNORECASE) for words in row)
    for name, row in {
        SIGN_IN: (
            r"(log|sign)[-_]?[io]n|sso|connexion|anmelden", r"auth|authenticate|authorize",
            r"(?<!dollar )(?<!plus )(?<!minus )\b(log|sign)(s|ged|ging|ed|ing)?[\s-]?(in|out|off|up)\b",
        ),
        "onboarding": (r"onboarding|get(ting)?[-_]started|(complete|finish|create)[-_]profile", r"setup|wizard", r"\bonboard"),
        "terms": (r"accept[-_]terms|terms[-_]of[-_]\w+", r"terms|consent|legal|accept", r"\baccept\w*\W+(\w+\W+){0,3}terms\b"),
        "verification": (r"(verify|confirm)[-_]e?mail|e?mail[-_]verification", r"verify|verification|confirm", r"\bverif\w+\W+(\w+\W+){0,3}e-?mails?\b"),
        "second factor": (r"two[-_]?factor.*|[2m]fa|otp", r"challenge", r"\b(two[\s-]?factor|[2m]fa)\b"),
        "payment": (r"(choose|select)[-_](a[-_])?plan|paywall", r"billing|payment|checkout|subscribe|upgrade", r"\b(billing|checkout|subscrib(e[sd]?|ing)|upgrad(e[sd]?|ing))\b"),
        "organisation": (
            r"(choose|select|switch)[-_](an?[-_])?(org\w*|workspace|team|tenant|company|account)", r"organi[sz]ations?|workspaces?|tenants?",
            r"\b(choos|select|switch|pick)\w*\W+(\w+\W+){0,3}(organi[sz]ation|workspace)s?\b",
        ),
    }.items()
}  # fmt: skip


def _names(address: str) -> list[str]:
    """The segments of the path in lower case, without the language in front, the ending of a file and ``;jsessionid=...``."""
    segments = [unquote(name.partition(";")[0]) for name in urlsplit(address).path.split("/")]
    names = [_PAGE_FILE.sub("", name).lower() for name in segments if name]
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

    A name that may also be a section counts only when it is new, the last one, and the page that was asked for is gone.
    """
    before, after = _names(asked), _names(landed)
    if not after and not same_site(asked, landed) and _SIGN_IN_HOSTS.intersection(_host(landed).split(".")[:-1]):
        return SIGN_IN  # the last label is a country or "com": shop.id is no sign-in
    if not after or any(_NO_STEP.fullmatch(name) for name in after):
        return ""
    gone = bool(before) and before[-1] not in after
    for name, (sure, perhaps, _) in _STEPS.items():
        if any(sure.fullmatch(old) or perhaps.fullmatch(old) for old in before):
            continue
        if any(sure.fullmatch(new) for new in after) or (gone and perhaps.fullmatch(after[-1])):
            return name
    return ""


def about(goal: str, found: str, landed: str) -> bool:
    """Whether ``goal`` is about the step ``found``: it asks for it, or may be about what a sign-in page is for besides signing in."""
    return _asks_for(goal, found, landed) or (found == SIGN_IN and _BESIDE_SIGN_IN.search(goal) is not None)


def may_be_behind(goal: str, landed: str) -> bool:
    """Whether ``goal`` counts as about the sign-in ``landed`` only for words that can be about a page behind it too."""
    return about(goal, SIGN_IN, landed) and not _asks_for(goal, SIGN_IN, landed)


def made_from_the_sign_in(at: str) -> str:
    """What is said of every draft that went on for such words."""
    return f"These checks were made from the app's sign-in page ({at}). If the goal is about a page behind it, set up [auth] in contexer.toml."


def _asks_for(goal: str, found: str, landed: str) -> bool:
    """Whether ``goal`` asks for the step ``found``, or says the name in ``landed`` that is one. Signing in first is not onboarding."""
    sure, perhaps, asks = _STEPS[found]
    if asks.search(goal):
        return True
    steps = [name for name in _names(landed) if sure.fullmatch(name) or perhaps.fullmatch(name)]
    said, *named = (f" {' '.join(_WORD.findall(text.lower()))} " for text in (goal, *steps))
    return any(name in said for name in named)


def place(address: str, app_url: str, mask: Callable[[str], str]) -> str:
    """``address`` as it is said to a person and a model: its path, with the host when it is another site."""
    path = without_tokens(mask(urlsplit(address).path or "/"))[:120]
    here, there = (urlsplit(given).netloc.rpartition("@")[2] for given in (app_url, address))  # without a user and password
    return path if here == there else there + path
