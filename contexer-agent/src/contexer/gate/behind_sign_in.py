"""A draft for a page that is behind the app's sign-in, in a project without ``[auth]`` (#407).

What a new user tries first: a goal on a page of the app, before ``contexer.toml`` says how to sign in. The app answers
with its sign-in page, and checks made from that page can never pass. So nothing is drafted: ``SignInNeeded`` says which
page it was, and what to add to ``contexer.toml``, made by code from the names of the form's own fields.

``grounding.py`` sees the redirect before a model is asked. An app may send the browser on after the page was read; then
every check of the draft ends on the sign-in page when it is tried, which is seen here (``ended_on_the_sign_in``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from contexer.gate.landing import SIGN_IN, about, may_be_behind, step
from contexer.gate.session import SignInFailed
from contexer.verification.checks import MASK, CheckResult

# A line of an outline that is a field or a button with a name.
_CONTROL = re.compile(r"""^\s*- '?(textbox|button) ("(?:[^"\\]|\\.)*")""", re.MULTILINE)
_PASSWORD = re.compile(r"pass(word|wort|code|phrase)|kennwort|mot de passe|contrase|senha", re.IGNORECASE)
_SIGNS_IN = re.compile(r"\b(log|sign)[\s-]?(in|on)\b|\b(continue|next|submit|anmelden|connexion|connecter|entrar)\b", re.IGNORECASE)
# Signing in at another company, and what is not the form's own button.
_ELSEWHERE = re.compile(r"\bwith\b|\bvia\b|\bmit\b|\bavec\b|\bsso\b|show|hide|forgot", re.IGNORECASE)
_MAX_NAME_CHARS = 80
_FROM_TO = re.compile(r"from (/\S*) to (/\S*)")


@dataclass(frozen=True)
class SignInPage:
    """The sign-in page an app answered with when ``asked`` was opened."""

    asked: str
    at: str  # as it is said to a person: its path, with the host when it is another site
    outline: str  # masked

    @property
    def why(self) -> str:
        return (
            f"the app answered {self.asked} with its sign-in page ({self.at}), and contexer.toml has no [auth] section. "
            "Checks made from that page would test the sign-in and not the goal"
        )

    @property
    def advice(self) -> str:
        how = (
            "add an [auth] section like this one to contexer.toml, and the test account's values to .env"
            if self.example
            else 'add an [auth] section to contexer.toml (README, "Apps behind a login")'
        )
        return f"{how}, then run the command again. If the goal is for somebody who is not signed in, add --signed-out."

    @property
    def example(self) -> str:
        """The ``[auth]`` section for this page, or "" when its form cannot be read: a guess would only fail later."""
        controls = [(kind, name) for kind, name in ((found[1], _name(found[2])) for found in _CONTROL.finditer(self.outline)) if name]
        at = next((n for n, (kind, name) in enumerate(controls) if kind == "textbox" and _PASSWORD.search(name)), None)
        if at is None:
            return ""
        password = controls[at][1]
        fields = [name for kind, name in controls[:at] if kind == "textbox"]
        buttons = [name for kind, name in controls[at:] if kind == "button" and _SIGNS_IN.search(name) and not _ELSEWHERE.search(name)]
        steps = [_step("fill", "textbox", fields[-1], "${CONTEXER_TEST_EMAIL}")] if fields else []
        steps.append(_step("fill", "textbox", password, "${CONTEXER_TEST_PASSWORD}"))
        steps.append(_step("click", "button", buttons[0]) if buttons else _step("press", "textbox", password, "Enter"))
        return "\n".join(
            [
                "[auth]",
                f"url = {_text(self.at if self.at.startswith('/') else self.asked)}",  # another site is reached through the page
                "steps = [",
                *(f"  {line}," for line in steps),
                "]",
                f'expect = [{{ kind = "hidden", target = {_target("textbox", password)} }}]  # better: what only a signed-in user sees',
            ]
        )


class SignInNeeded(SignInFailed):
    """Nothing is drafted: the page the goal is about is behind a sign-in Contexer was not told how to do."""

    def __init__(self, page: SignInPage) -> None:
        super().__init__(page.why, page.advice)
        self.example = page.example


def ended_on_the_sign_in(results: Sequence[CheckResult], goal: str, *, in_doubt: bool = False) -> SignInPage | None:
    """The sign-in page every one of a draft's checks ended on when it was tried, or None.

    None too for a goal about signing in. ``in_doubt``: asked of a goal that only may be about that page ("Users can
    register"), for which a draft is not stopped and the page is only said.

    ``CheckResult.redirect_advice`` is there only when nobody was signed in because there is no ``[auth]``, and
    ``redirect`` only when the app moved the browser before the check did anything.
    """
    pages: list[SignInPage] = []
    for result in results:
        moved = _FROM_TO.fullmatch(result.redirect)
        if result.passed or not result.redirect_advice or moved is None:
            return None
        asked, landed = moved.groups()
        at = f"http://app{landed}"
        if step(f"http://app{asked}", at) != SIGN_IN or (not may_be_behind(goal, at) if in_doubt else about(goal, SIGN_IN, at)):
            return None
        pages.append(SignInPage(asked, landed, result.ui_at_failure))
    return pages[0] if pages else None


def _name(written: str) -> str:
    """The name of a control as an outline writes it, or "" for one that cannot stand in an example."""
    try:
        name = json.loads(written)
    except ValueError:
        return ""
    return name if name.strip() and name.isprintable() and len(name) <= _MAX_NAME_CHARS and MASK not in name else ""


def _text(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # one line of a TOML basic string is one of JSON


def _target(role: str, name: str) -> str:
    return f'{{ role = "{role}", name = {_text(name)} }}'


def _step(action: str, role: str, name: str, value: str = "") -> str:
    return f'{{ action = "{action}", target = {_target(role, name)}{f", value = {_text(value)}" if value else ""} }}'
