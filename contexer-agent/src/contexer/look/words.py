"""What is said about how a page looks: to a person, and to the coding agent before it builds and when it repairs.

The sentences go into a prompt as they are, so they hold Contexer's own words and numbers only. A name, a class, a
path is text of the page and could be written to steer a coding agent; ``seen`` is the one function that gives
such text, and whoever calls it wraps or escapes it. The values of a style come from ``values.py``, which writes them.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from functools import lru_cache

from contexer.look.goal import asks_for
from contexer.look.models import DEFAULT_WIDTHS, MOST_PER_RULE, Finding, Looks, family_of
from contexer.look.values import ANOTHER_FONT, font_key, number_said, readable

# What the brief may cost: it is part of every first prompt, and of each one that carries it on.
MAX_BRIEF_CHARS = 1_400
# Values of a kind the brief lists.
BRIEF_LIMITS = {"colour": 8, "font": 3, "size": 8, "radius": 4, "shadow": 3}
MAX_ELEMENTS = 3  # that a finding names; the rest are counted
_MAX_SEEN_CHARS = 120
_MAX_WIDTHS_NAMED = 6
_FONT_OF_ITS_OWN = "a font of its own"  # in the brief, for one whose name is not passed on

# What a person would say of it, one and many. The numbers follow after a comma.
_DECORATION = {
    "purple-gradient": ("a purple gradient", "{n} purple gradients"),
    "gradient": ("a gradient", "{n} gradients"),
    "gradient-text": ("text filled with a gradient", "{n} texts filled with a gradient"),
    "glow": ("a coloured glow", "{n} coloured glows"),
    "glass": ("a see-through, blurred panel", "{n} see-through, blurred panels"),
    "accent-stripe": ("a coloured stripe along one side", "{n} boxes with a coloured stripe along one side"),
    "emoji-icons": ("an emoji used as an icon", "{n} emoji used as icons"),
    "icon-tiles": ("an icon in a tile", "{n} icons in tiles that look alike"),
    "nested-cards": ("a card inside a card", "{n} cards inside cards"),
    "purple-accent": ("an indigo or violet button", "{n} indigo or violet buttons"),
    "feature-cards": ("a card with an icon, a heading and a sentence", "{n} cards alike in a row, each an icon, a heading and a sentence"),
    "eyebrow-pill": ("a small pill of text over the main heading", "{n} small pills of text over a main heading"),
    "hover-lift": ("a card that moves or grows under the pointer", "{n} cards that move or grow under the pointer"),
}
_UP_TO = frozenset({"nested-cards", "hover-lift"})  # the number behind them is the most of any
_GENERATED = "Generated pages are known for this:"
_NEEDED = {
    "sideways-scroll": "Nothing may be wider than the screen: let it wrap, shrink or scroll inside its own box. "
    "A grid or flex item gets narrower than its content only with min-width: 0.",
    "cut-off-control": "Let the row wrap or shrink until each control is on the screen.",
    "covered-control": "A click there goes to the other element: give each of them its own room.",
    "clipped-text": "Let the box grow or the text wrap, or end the line with an ellipsis.",
    "sticks-out": "Let the row wrap, the word break or the card grow until all of it is inside. Do not cut it off.",
    "touching-text": "Give them room: a gap in their row, or a margin between the two.",
    "broken-image": "Correct its address or add the file.",
    "low-contrast": "Text needs 4.5:1, or 3:1 when it is large. The colours named are those on the screen: where the style sheet gives the text "
    "another, a stronger rule wins.",
    "small-target": "It needs 24 x 24 px, or that much room around it.",
    "hidden-focus": "Somebody who uses the keyboard has to see where they are: give it an outline with :focus-visible.",
    "lost-mark": "aria-current and aria-selected say it to a screen reader only: show it again, by a colour, a line or a weight the app has. Where a class does that already, a stronger rule wins.",
    "purple-gradient": f"{_GENERATED} use a plain colour of the app instead.",
    "gradient": f"{_GENERATED} use a plain colour of the app instead.",
    "gradient-text": f"{_GENERATED} use a text colour of the app instead.",
    "glow": f"{_GENERATED} use a shadow the app has, or none.",
    "glass": f"{_GENERATED} use a plain surface of the app instead.",
    "accent-stripe": f"{_GENERATED} use the app's own border instead.",
    "emoji-icons": f"{_GENERATED} use the app's own icons, or words.",
    "icon-tiles": f"{_GENERATED} leave the tiles out, or use the app's own icons.",
    "nested-cards": f"{_GENERATED} use one card and space inside it.",
    "purple-accent": f"{_GENERATED} use the app's own accent colour instead.",
    "feature-cards": f"{_GENERATED} show what the app does, or write it as a plain list.",
    "eyebrow-pill": f"{_GENERATED} leave it out, or say it in the text under the heading.",
    "hover-lift": f"{_GENERATED} let the card stay where it is and change its border or its colour.",
    "new-colour": "Use a colour the app already has.",
    "new-font": "Use a font the app already has.",
    "new-size": "Use a text size the app already has.",
    "new-radius": "Use a corner radius the app already has, or none.",
    "new-shadow": "Use a shadow the app already has, or none.",
}
_VALUE = {
    "new-colour": ("a new {role}colour", "colours"),
    "new-font": ("a new font", "fonts"),
    "new-size": ("a new text size", "text sizes"),
    "new-radius": ("a new corner radius", "corner radii"),
    "new-shadow": ("a new shadow", "shadows"),
}
# The same rules, said of a value that strays from the app's own (`strays.py`): the app has it, a few times.
_STRAY = {
    "new-colour": ("a near-copy of a colour the app uses", "near-copies of colours the app uses"),
    "new-size": ("a near-copy of a text size the app uses", "near-copies of text sizes the app uses"),
    "new-radius": ("a near-copy of a corner radius the app uses", "near-copies of corner radii the app uses"),
    "new-shadow": ("a near-copy of a shadow the app uses", "near-copies of shadows the app uses"),
    "new-font": ("a font used in one place only", "fonts used in one place only"),
}
_STRAY_NEEDED = {"new-font": "Use the app's own font there."}
_SO_MANY = re.compile(r"(\d+) (?:near-copies|fonts) ")
_NOT_LISTED = re.compile(r" \(and (\d+) more new [a-z ]+\)$")
_NUMBER = re.compile(r"\d{1,9}(?:\.\d+)?")


# sentences


def explain(finding: Finding) -> str:
    """What was measured, where, and what is needed. No text of the page: it may go into a prompt as it is."""
    said = finding.said or finding.rule.replace("-", " ")
    when = finding.when.removeprefix(_WHEN["focus"]).lstrip(", ") if finding.rule == "hidden-focus" else finding.when  # it says so itself
    if finding.count > 1:
        when = when.replace(_WHEN["focus"], "with the keyboard on them")
    for part in (when, f"at {widths_said(finding.widths)}" if finding.widths else ""):
        said += f"{',' if ',' in said else ''} {part}" if part else ""
    needed = _STRAY_NEEDED.get(finding.rule, "Use the one the app uses everywhere else.") if is_stray(finding) else _NEEDED[finding.rule]
    return f"{said[:1].upper()}{said[1:]}. {'The goal asks for it.' if finding.asked_for else needed}"


def is_stray(finding: Finding) -> bool:
    """A value the app has already, a few times, beside the one it uses everywhere: what is new to an app is never that."""
    return finding.origin == "before" and family_of(finding.rule) == "drift"


def seen(finding: Finding) -> str:
    """The page and the elements it was seen on. Text of the page: the caller wraps or escapes it."""
    named = [_one_line(element) for element in finding.elements]
    rest = finding.count - len(named)
    if not named:
        what = f"{finding.count} element{'' if finding.count == 1 else 's'}"
    else:
        what = ", ".join(named) + (f" and {rest} more" if rest > 0 else "")
    return f"{_one_line(finding.path)}: {what}" if finding.path else what


def headline(findings: Sequence[Finding]) -> str:
    """``2 broken, 1 looks generated, 3 values new to this app``; '' for none. What the goal asks for is counted apart."""
    held = [f for f in findings if not f.asked_for]
    broken, slop = (sum(family_of(f.rule) == family for f in held) for family in ("broken", "slop"))
    values = sum(1 + _left_out(f.said) for f in held if family_of(f.rule) == "drift" and not is_stray(f))
    strays = sum(int(many.group(1)) if (many := _SO_MANY.match(f.said)) else 1 for f in held if is_stray(f))
    asked = len(findings) - len(held)
    parts = [
        f"{broken} broken" if broken else "",
        f"{slop} look{'s' if slop == 1 else ''} generated" if slop else "",
        f"{values} value{'' if values == 1 else 's'} new to this app" if values else "",
        f"{strays} value{' strays' if strays == 1 else 's stray'} from the app's own" if strays else "",
        f"{asked} the goal asks for" if asked else "",
    ]
    return ", ".join(part for part in parts if part)


def widths_said(widths: Sequence[int]) -> str:
    """``375, 768 and 1280 px``."""
    numbers = [str(width) for width in widths]
    if len(numbers) > _MAX_WIDTHS_NAMED:
        return f"{', '.join(numbers[: _MAX_WIDTHS_NAMED - 1])} px and {len(numbers) - _MAX_WIDTHS_NAMED + 1} more widths"
    return (f"{', '.join(numbers[:-1])} and {numbers[-1]}" if len(numbers) > 1 else "".join(numbers)) + " px"


def named(elements: Iterable[str]) -> list[str]:
    """The first few that differ, for ``Finding.elements``."""
    names: dict[str, None] = {}
    for element in elements:
        names.setdefault(element)
        if len(names) == MAX_ELEMENTS:
            break
    return list(names)


def _one_line(text: str) -> str:
    line = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return line if len(line) <= _MAX_SEEN_CHARS else line[: _MAX_SEEN_CHARS - 1] + "…"


_WHEN = {"hover": "under the pointer", "focus": "with the keyboard on it"}


def when_said(scheme: str, state: str) -> str:
    """For ``Finding.when``: '' for the page as it stands, by day."""
    return ", ".join(part for part in (_WHEN.get(state, ""), "in dark mode" if scheme == "dark" else "") if part)


# what was measured, for `Finding.said`


@lru_cache(maxsize=10_000)
def severity(rule: str, found: str) -> float:
    """How bad one measurement is beside another of its rule: more is worse."""
    numbers = _numbers(found)
    if not numbers:
        return 0.0
    if rule == "low-contrast":
        return -numbers[0]
    if rule == "small-target":
        return -min(numbers[:2])
    return _cut_px(numbers) if rule == "clipped-text" else numbers[0]


def problem_said(rule: str, count: int, worst: str) -> str:
    """``count`` elements broken in one way, and the worst number among them. Only its numbers are taken from ``worst``."""
    numbers = _numbers(worst)
    amount = number_said(numbers[0]) if numbers else ""
    many, n = count > 1, f"{count} or more" if count >= MOST_PER_RULE else count
    if rule == "hidden-focus":
        return f"nothing shows on {f'{n} controls' if many else 'a control'} when the keyboard is on {'them' if many else 'it'}"
    if rule == "lost-mark":
        what = f"{n} menus or rows of tabs do" if many else "a menu or a row of tabs does"
        return f"{what} not show any more which one is open"
    if rule == "sideways-scroll":
        return f"the page is {amount} px wider than the screen" if amount else "the page is wider than the screen"
    if rule == "cut-off-control":
        what = f"{n} controls are cut off" if many else "a control is cut off"
        return f"{what}, {'up to ' if many else ''}{amount} px past the edge" if amount else what
    if rule == "covered-control":
        if many:
            return f"other elements cover {n} controls" + (f", up to {amount}% of one" if amount else "")
        return f"another element covers {f'{amount}% of ' if amount else ''}a control"
    if rule == "clipped-text":
        what = f"{n} texts are cut off by their boxes" if many else "a text is cut off by its box"
        return f"{what}, {'up to ' if many else ''}{number_said(_cut_px(numbers))} px of a line" if numbers else what
    if rule == "sticks-out":
        what = f"{n} controls or texts stick out of their cards" if many else "a control or a text sticks out of its card"
        return f"{what}, {'up to ' if many else ''}{amount} px past the edge" if amount else what
    if rule == "touching-text":
        return f"{n} buttons stand right against the text beside them" if many else "a button stands right against the text beside it"
    if rule == "broken-image":
        return f"{n} images did not load" if many else "an image did not load"
    if rule == "low-contrast":
        what = f"{n} texts have" if many else "a text has"
        # Cut and not rounded: 4.47:1 is too little, and "4.5:1" would read as enough.
        return f"{what} a contrast {'as low as' if many else 'of only'} {int(numbers[0] * 10) / 10:g}:1" if numbers else f"{what} too little contrast"
    size = f"{amount} x {number_said(numbers[1])} px" if len(numbers) > 1 else "too small"
    return f"{n} click targets are too small, one of them {size}" if many else f"a click target is only {size}"


def decoration_said(rule: str, count: int, detail: str = "") -> str:
    """``3 purple gradients, such as #6366f1 to #8b5cf6``. ``detail`` holds numbers ``rules.py`` wrote."""
    one, many = _DECORATION[rule]
    if count == 1:
        return f"{one}, {detail}" if detail else one
    like = "up to" if rule in _UP_TO else "such as"
    return many.format(n=count) + (f", {like} {detail}" if detail else "")


def value_said(rule: str, value: str, count: int, role: str = "", left_out: int = 0) -> str:
    """``a new surface colour, #16a34a, on 9 elements``. ``value`` is one that ``readable`` gave."""
    one, many = _VALUE[rule]
    rest = f" (and {left_out} more new {many})" if left_out else ""
    return f"{one.format(role=f'{role} ' if role else '')}, {value}, on {count} element{'' if count == 1 else 's'}{rest}"


def stray_said(rule: str, copies: int, value: str, beside: str, count: int) -> str:
    """``3 near-copies of colours the app uses, such as #6365f0 beside #6366f1, on 5 elements``. Values that ``readable`` gave."""
    one, many = _STRAY[rule]
    what = f"{copies} {many}, such as" if copies > 1 else f"{one},"
    return f"{what} {value}{f' beside {beside}' if beside else ''}, on {count} element{'' if count == 1 else 's'}"


def _left_out(said: str) -> int:
    match = _NOT_LISTED.search(said)
    return int(match.group(1)) if match else 0


def _cut_px(numbers: Sequence[float]) -> float:
    """How much of a line of text is gone: "12 px of a line cut off", or "a line 18 px high cut to 6 px"."""
    return abs(numbers[0] - numbers[1]) if len(numbers) > 1 else numbers[0]


def _numbers(text: str) -> list[float]:
    return [float(number) for number in _NUMBER.findall(text[:80])]


# what the app looks like


def most_used(looks: Looks, prop: str, limit: int) -> list[str]:
    """The values of one property over every page and width, most used first and none twice.

    An element counts once for its page: a page is measured at three widths and in several states, and that
    makes nothing more used.
    """
    return [value for value, _ in _ranked(looks, prop)[:limit]]


def _ranked(looks: Looks, prop: str) -> list[tuple[str, str]]:
    """Each value with the role it has most, most used first. Not what only controls that nobody styled have (``by_browser``)."""
    by_page: dict[str, dict[str, int]] = {}
    roles: dict[str, Counter[str]] = {}
    for look in looks.looks:
        if look.missing:  # an error page is not how the app looks
            continue
        most = by_page.setdefault(look.path, {})
        for page in look.pages:
            if page.scheme == "dark":  # another palette on the same elements
                continue
            here: Counter[str] = Counter()
            for used in page.used:
                value = readable(prop, used.value) if used.prop == prop and not used.by_browser else ""
                if value:
                    here[value] += used.count
                    roles.setdefault(value, Counter())[used.role] += used.count
            for value, count in here.items():
                most[value] = max(count, most.get(value, 0))
    total: Counter[str] = Counter()
    for most in by_page.values():
        total.update(most)
    names: dict[str, tuple[str, str]] = {}
    for value, _ in sorted(total.items(), key=lambda item: -item[1]):
        # One family under two names ("Inter", "Inter var") is one font, under the name it has most.
        key = font_key(value) if prop == "font" and value != ANOTHER_FONT else value
        names.setdefault(key, (value, roles[value].most_common(1)[0][0]))
    return list(names.values())


_ROLES = (("text", "text"), ("surface", "surfaces"), ("border", "borders"), ("", "other"))
# What a page is better without, and the rule that is about it. Left out when the goal asks for it.
_UNASKED = (
    ("gradient", "gradients"),
    ("glow", "glows"),
    ("glass", "glass panels"),
    ("emoji-icons", "emoji as icons"),
    ("accent-stripe", "coloured side stripes"),
    ("nested-cards", "cards inside cards"),
    ("purple-accent", "indigo or violet buttons"),
    ("feature-cards", "rows of icon cards"),
    ("eyebrow-pill", "pills over the heading"),
    ("hover-lift", "cards that move under the pointer"),
)


_BOTH = "The app has a dark mode too, whose colours are not listed here: what you add has to be styled for both.\n"


def _has_a_dark_mode(looks: Looks) -> bool:
    return any(page.scheme == "dark" for look in looks.looks if not look.missing for page in look.pages)


def style_brief(before: Looks | None, widths: Sequence[int], *, new_app: bool = False, goal: str = "") -> str:
    """What the coding agent is told about the look before it builds. It names nothing of the goal and nothing of the page."""
    measured = _measured_lines(before) if before is not None and not new_app else []
    afterwards = (
        f"Contexer opens the pages at {widths_said(widths or DEFAULT_WIDTHS)} afterwards. Nothing may scroll sideways, be cut off or be "
        "covered. A wide table scrolls inside a box of its own, and the grid or flex item around it has min-width: 0. Text needs a "
        "contrast of 4.5:1 (3:1 when it is large), a click target at least 24 x 24 px, and a control shows it when the keyboard is on it."
    )
    if not measured:
        why = "There is no look to copy yet, so keep it plain" if new_app else "The look of this app was not measured. Follow the styles it has; else keep it plain"
        unasked = _listed([words for rule, words in _UNASKED if not asks_for(goal, rule)])
        return "\n".join(
            [
                f"{why}: one accent colour, one font family, a small scale of text sizes, plain surfaces.",
                "Reuse the project's own components, tokens and classes where it has any.",
                *([f"Unless the goal asks for them, no {unasked}."] if unasked else []),
                afterwards,
            ]
        )
    opening = "What this app looks like today, measured in the browser, most used first:"
    closing = (
        f"{_BOTH if before is not None and _has_a_dark_mode(before) else ''}"
        "Match it: reuse the project's own components, tokens and classes. Add no colour, font, text size, corner, shadow or decoration "
        "(gradient, glow, glass, side stripe, emoji as icon, pill over the heading, card that moves under the pointer) the app does not have, "
        f"unless the goal asks for it.\n{afterwards}"
    )
    while len("\n".join([opening, *measured, closing])) >= MAX_BRIEF_CHARS:
        measured.pop()  # the shadows first, then the corners: colours and fonts are what is seen
    return "\n".join([opening, *measured, closing])


def _measured_lines(looks: Looks) -> list[str]:
    ranked = {prop: _ranked(looks, prop)[:limit] for prop, limit in BRIEF_LIMITS.items()}
    if not any(ranked.values()):
        return []
    colours = [
        f"{title} {', '.join(value for value, has in ranked['colour'] if has == role)}"
        for role, title in _ROLES
        if any(has == role for _, has in ranked["colour"])
    ]
    lines = [f"- colours: {'; '.join(colours)}"] if colours else []
    for prop, title in (("font", "fonts"), ("size", "text sizes"), ("radius", "corners"), ("shadow", "shadows")):
        values = ", ".join(_FONT_OF_ITS_OWN if value == ANOTHER_FONT else value for value, _ in ranked[prop])
        lines.append(f"- {title}: {values or 'none'}")
    return lines


def _listed(words: Sequence[str]) -> str:
    return f"{', '.join(words[:-1])} or {words[-1]}" if len(words) > 1 else "".join(words)
