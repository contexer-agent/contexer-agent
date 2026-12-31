"""What the goal asks for in its own words: "a gradient header" asks for a gradient, "no gradients" does not.

What was asked for is said and never held against the change. The words are matched wide on purpose: when it is not clear
whether somebody asked, they did. A refusal is the exception, because what it names is what must not be there.

A goal may be an issue somebody else wrote, so nothing here looks further than a few words from the word it is about.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from functools import lru_cache

from contexer.look.colour import RGB, alike, oklch, parse_hex
from contexer.look.rules import is_purple
from contexer.look.values import ANOTHER_FONT, SAME_SIZE_PX, font_key, font_name, px, written_font

_ASKED = {
    rule: re.compile(rf"\b(?:{words})\b")
    for rule, words in {
        "purple-gradient": r"gradients?",
        "gradient": r"gradients?",
        "gradient-text": r"gradients?",
        "glow": r"glow(?:s|ing|y)?|neon|halos?",
        "glass": r"glass(?:y|morphism|morphic)?|frosted|blur(?:s|red|ry)?|translucent",
        "accent-stripe": r"strip(?:e|es|ed)|accent (?:bar|border|line|edge)s?|(?:left|right|side|top|colou?red) borders?",
        "emoji-icons": r"emojis?",
        # A clause begins after "with": "each with an icon".
        "icon-tiles": r"tiles?|^(?:an|its own|their own) icons?|^icons?$|icons (?:next to|beside|over|above|for)|icons? in (?:an? |the )?(?:\w+ )?(?:box|circle|square|badge)(?:s|es)?",
        "nested-cards": r"cards?",
        "purple-accent": r"purple|violet|indigo|lilac|lavender|mauve",
        # "A feature to export notes" is no row of cards, "a features section" is.
        "feature-cards": r"cards?|features (?:section|grid|list|page|row|area|block|overview)|feature (?:section|grid|list|tiles?|row|overview)"
        r"|benefits|highlights|(?:two|three|four|2|3|4)[ -]columns?"
        # "Our three features", "four reasons to book": several of a kind side by side.
        r"|(?:our|main|key|top|two|three|four|five|six|[2-6]) (?:(?:main|key|top|short|big|\w+est|two|three|four|five|six|[2-6]) )?(?:features|services|reasons|steps|advantages|values|offers)",
        "eyebrow-pill": r"eyebrows?|kickers?|pills?|badges?|chips?|tag ?lines?|announc\w+|banners?",
        "hover-lift": r"hover\w*|mouse ?overs?|under the (?:pointer|mouse|cursor)|lift(?:s|ed|ing)?|zoom\w*|animat\w+|bounc\w+|tilt\w*|micro-?interactions?",
        "new-colour": r"(?:dark|light|night)[ -]?(?:mode|theme|appearance)|themes?|theming|re-?(?:design|style|brand|skin)\w*"
        r"|colou?r(?:ed|ful|[- ]coded)|(?:new|own|other|another|different|bright) (?:colou?rs?|palette)",
        "new-font": r"(?:new|other|another|different|change the) (?:fonts?|typefaces?)",
        "new-size": r"big(?:ger)?|larg(?:e|er)|small(?:er)?|tiny|huge|(?:font|text) sizes?",
        "new-radius": r"rounded(?! (?:to|up|down|off)\b)|pills?|circles?|circular|capsules?|corner radius|"
        r"round (?:corners?|buttons?|badges?|avatars?|edges)",
        "new-shadow": r"shadows?|elevat(?:ed|ion)|glow(?:s|ing|y)?|neon",
    }.items()
}
_PURPLE_WORD = _ASKED["purple-accent"]

# The same words with another meaning, taken out of the goal before anything else is read.
_DATABASE = re.compile(r"\b(?:postgres\w*|databases?|db|sql|serverless|drizzle|prisma)\b")
_NEON_THE_COMPANY = re.compile(r"\bneon\b(?! (?:style|light|glow|colou?r|text|sign|look|effect|border|red|orange|yellow|green|blue|purple|pink))")
_STRIPE_THE_COMPANY = re.compile(
    r"\b(with|via|through|using|uses?|by|to|from|in|adds?|integrate|connect|support|set up) stripe\b(?! (?:on|along|down|at|across|of|border|pattern))"
)
_ANOTHER_MEANING = re.compile(
    r"\bstripe(?:'s)? (?:checkout|payments?|api|webhooks?|account|billing|elements|connect|customers?|subscriptions?|integration|sdk|portal|keys?"
    r"|sessions?|invoices?|prices?|products?|docs|dashboard)\b"
    r"|\bneon (?:postgres\w*|databases?|db|serverless|sql|projects?|branch(?:es)?|console|api|auth)\b"
    r"|\b(?:on|after|upon|until) blur\b|\bblur (?:events?|handlers?|validation)\b"
    r"|\b(?:credit|debit|payment|gift|bank|sim|id|loyalty|prepaid)[ -]cards?\b|\bcard (?:numbers?|details|payments?|holders?|expiry|readers?)\b|\bby card\b"
    r"|\bshadow (?:dom|root|cop(?:y|ies))\b"
    r"|\b(?:big|bigger|large|larger|small|smaller|huge|tiny) (?:files?|(?:file )?uploads?|screens?|lists?|datasets?|teams?)\b"
)

# The colours people name, as the hues they cover in OKLCH. Wide on purpose: a doubt is held for the goal.
_HUES = {
    "red": (5, 40), "crimson": (5, 40), "scarlet": (5, 45), "maroon": (5, 40), "burgundy": (0, 40), "coral": (15, 60), "salmon": (15, 60),
    "orange": (40, 78), "brown": (30, 85), "peach": (30, 80), "amber": (55, 95), "gold": (70, 108), "golden": (70, 108), "beige": (55, 115),
    "cream": (55, 115), "yellow": (78, 118), "olive": (95, 130), "lime": (110, 145), "green": (118, 178), "emerald": (145, 178),
    "mint": (135, 185), "teal": (168, 210), "turquoise": (175, 235), "cyan": (180, 235), "aqua": (180, 235), "sky": (212, 260),
    "blue": (222, 280), "navy": (240, 285), "indigo": (262, 302), "violet": (268, 318), "purple": (268, 335), "lavender": (268, 335),
    "lilac": (268, 335), "mauve": (268, 345), "magenta": (308, 358), "fuchsia": (308, 358), "pink": (335, 380), "rose": (355, 392),
}  # fmt: skip
_NEUTRALS: dict[str, Callable[[float], bool]] = {
    "black": lambda lightness: lightness < 0.3,
    "charcoal": lambda lightness: lightness < 0.45,
    "white": lambda lightness: lightness > 0.94,
    **dict.fromkeys(("grey", "gray", "silver", "slate"), lambda lightness: True),
}
_GREY_CHROMA = 0.05  # Tailwind's slate, the most tinted grey in common use, reaches 0.046
_TINT_CHROMA = 0.01  # below it a colour has no hue anybody could name
_COLOUR_WORD = re.compile(rf"\b(?:{'|'.join([*_HUES, *_NEUTRALS])})\b")
# Nobody writes "a red error": an error is red and a warning amber wherever there is one.
_ALARM = re.compile(r"\b(?:errors?|warn(?:s|ings?)?|danger(?:ous)?|invalid|fail(?:s|ed|ures?)?|destructive|critical|urgent|overdue|alerts?)\b")
_ALARM_HUES = (0, 100)
_HEX_IN_GOAL = re.compile(r"#(?:[0-9a-f]{6}|[0-9a-f]{3})\b")
_PX_IN_GOAL = re.compile(r"\b(\d{1,6}(?:\.\d+)?) ?px\b")

# Where one thought of a goal ends and what was refused before it is refused no more.
_CLAUSE = re.compile(
    r"[.;:!?](?=\s|$)|[()]|\bbut\b|(?<!not )(?<!n't )\bwith\b|, ?(?=(?:use|add|make|give|put|show|just|only)\b)|\band (?=(?:use|add|make|give|put|show)\b)"
)


@lru_cache(maxsize=4096)
def asks_for(goal: str, rule: str, value: str = "") -> bool:
    """Whether the goal's own words ask for what ``rule`` found: "a gradient header" does, "no gradients" does not.

    ``value`` is the new value of a drift rule, as the page has it. Broken things are never asked for.
    """
    clauses, words = _clauses(goal), _ASKED.get(rule)
    if not clauses or words is None:
        return False
    if rule == "purple-gradient":
        if any(_refused(clause, purple) for clause in clauses for purple in _PURPLE_WORD.finditer(clause)):
            return False
        # "A gradient" may be purple, "a green gradient" may not.
        return _wants([clause for clause in clauses if _PURPLE_WORD.search(clause) or not _COLOUR_WORD.search(clause)], words)
    if _wants(clauses, words):
        return True
    if rule == "purple-accent":
        return _wants(clauses, _HEX_IN_GOAL, lambda text: is_purple(parse_hex(text) or (0, 0, 0)))
    if rule == "new-colour":
        colour = parse_hex(value)
        return colour is not None and (
            _wants(clauses, _HEX_IN_GOAL, lambda text: _near(text, colour))
            or _wants(clauses, _COLOUR_WORD, lambda name: _called(name, colour))
            or (_in_hues(_ALARM_HUES, colour) and _wants(clauses, _ALARM))
        )
    if rule == "new-font":
        return _wants_font(clauses, value)
    size = px(value)
    if rule not in ("new-size", "new-radius") or size is None:
        return False
    return _wants(clauses, _PX_IN_GOAL, lambda text: abs((px(text.replace(" ", "")) or 0) - size) <= SAME_SIZE_PX)


@lru_cache(maxsize=16)
def _clauses(goal: str) -> tuple[str, ...]:
    found = []
    for line in goal.casefold().replace("’", "'").splitlines():
        line = _ANOTHER_MEANING.sub("it", _STRIPE_THE_COMPANY.sub(r"\1 it", " ".join(line.split())))
        if _DATABASE.search(line):
            line = _NEON_THE_COMPANY.sub("it", line)
        found += [part.strip() for part in _CLAUSE.split(line)]
    return tuple(part for part in found if part)


def _wants(clauses: Sequence[str], words: re.Pattern[str], fits: Callable[[str], bool] = lambda text: True) -> bool:
    return any(fits(match.group(0)) and not _refused(clause, match) for clause in clauses for match in words.finditer(clause))


# what the goal refuses


_REACH = 160  # characters before and after a word in which something may refuse it
_REMOVE = r"remov(?:es?|ing)|delet(?:es?|ing)|drop(?:s|ping)?(?! shadow)|replac(?:es?|ing)|swap(?:s|ping)?"
# What refuses the words after it, and how many words of weight may stand between.
_REFUSALS = (
    (re.compile(r"\b(?:no|not|nothing|none|zero|less(?! than)|fewer)\b"), 2),
    (
        re.compile(
            r"\b(?:without|avoid(?:s|ing)?|never|cannot|[a-z]+n't|instead of|rather than|free of|stop(?:s|ping)?|get(?:ting)? rid of"
            r"|(?:turn|switch)(?:s|ing)? off)\b"
        ),
        3,
    ),
)
# "Remove the gradient" refuses it. "A remove button in red" does not refuse the red, so the word has to be an order.
_TAKEN_AWAY = re.compile(
    rf"(?:^|\b(?:please|also|then|and|to|should|must|we|let's|just|now) )(?:{_REMOVE})\b"
    rf"|\b(?:{_REMOVE}) (?:the|all|any|every|those|these|our|my|its|that|this)\b"
)
_SOMETHING_ELSE = re.compile(r"\b(?:with|for|by|to|into|in|on|from|around|under|of)\b")  # what is put in its place, or where it was
_LIGHT = frozenset(
    "a an the any all of ever use using uses have having has add adding adds show showing shows put putting be being been make making give giving include "
    "including too so very many much such those these that this your our its my it in and or nor".split()
)
_GIVES = frozenset("use add make give put show mark highlight turn paint colour color set".split())
_FREE = re.compile(r"[- ]free\b")
_FROM = re.compile(r"\bfrom\b")
_INTO = re.compile(r"\b(?:in)?to\b")
_BLEND = re.compile(r"\b(?:gradients?|fad(?:es?|ing)|blend(?:s|ing)?)\b")
_TURN = re.compile(r"\b(?:turn|switch)(?:s|es|ing)?\b")
_WORDS = re.compile(r"[^\s,]+")


def _refused(clause: str, match: re.Match[str]) -> bool:
    """Whether what is close to it says no to it, a list included: "no gradients, glows or emoji"."""
    begin, end = match.span()
    after = clause[end : end + _REACH]
    if _FREE.match(after):
        return True
    first = max(0, begin - _REACH)
    for refusal, reach in _REFUSALS:
        if any(_within(clause[no.end() : begin], reach) for no in refusal.finditer(clause, first, begin)):
            return True
    for order in _TAKEN_AWAY.finditer(clause, first, begin):
        between = clause[order.end() : begin]
        if _within(between, 3) and not _SOMETHING_ELSE.search(between):
            return True
    if after.startswith(" off") and any(_within(clause[turn.end() : begin], 3) for turn in _TURN.finditer(clause, first, begin)):
        return True
    return _is_left_behind(clause[first:begin], after)


def _within(between: str, reach: int) -> bool:
    """Whether a refusal still holds after these words: "isn't saved, show it in" is about something else by then."""
    heavy = 0
    for word in _WORDS.findall(between):
        if heavy and word in _GIVES:
            return False
        heavy += word not in _LIGHT
    in_a_list = "," in between or " or " in between or " nor " in between
    return heavy <= (8 if in_a_list else reach)


def _is_left_behind(before: str, after: str) -> bool:
    """Whether a change starts from it: "from a purple gradient to plain white", and not "a gradient from purple to blue"."""
    froms = list(_FROM.finditer(before))
    into = _INTO.search(after)
    if not froms or not into:
        return False
    between = before[froms[-1].end() :]
    blended = _BLEND.search(before[: froms[-1].start()]) or _BLEND.search(after[into.end() :])
    return not blended and not _INTO.search(between) and _within(between, 3)


# colours and fonts


def _near(text: str, colour: RGB) -> bool:
    asked = parse_hex(text)
    return asked is not None and alike(asked, colour)


def _called(name: str, colour: RGB) -> bool:
    if name in _HUES:
        return _in_hues(_HUES[name], colour)
    lightness, chroma, _ = oklch(colour)
    return chroma < _GREY_CHROMA and _NEUTRALS[name](lightness)


def _in_hues(hues: tuple[int, int], colour: RGB) -> bool:
    _, chroma, hue = oklch(colour)
    return chroma >= _TINT_CHROMA and any(hues[0] <= turned <= hues[1] for turned in (hue, hue + 360))


_FONT_KINDS = {"mono": r"mono(?:space[d]?)?", "serif": r"(?<!sans )(?<!sans-)serif", "sans": r"sans[- ]serif|system font"}
_FONT_WORD = re.compile(r"\b(?:fonts?|typefaces?)\b")


def _wants_font(clauses: Sequence[str], value: str) -> bool:
    known, written, key = font_name(value).casefold(), written_font(value).casefold()[:40], font_key(value)
    kind = key if key in _FONT_KINDS else next((kind for kind in ("mono", "serif") if key.endswith(kind)), "")
    if kind and _wants(clauses, re.compile(rf"(?<![\w-])(?:{_FONT_KINDS[kind]})(?![\w-])")):
        return True
    if known == ANOTHER_FONT:  # a page may name its font after any word of the goal, so the goal has to speak of fonts
        clauses = [clause for clause in clauses if _FONT_WORD.search(clause)]
    names = "|".join(re.escape(name) for name in {known, written} if len(name) >= 3 and name != ANOTHER_FONT)
    return bool(names) and _wants(clauses, re.compile(rf"(?<![\w-])(?:{names})(?![\w-])"))
