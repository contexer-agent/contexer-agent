"""The Designer: three looks for an app, from what the app is about.

``contexer deslop`` takes out what looks generated. What comes instead is a person's choice between three looks, and
this agent proposes them: it is given the app's words, what goes, the fonts and devices there are, and a person's own
wish, and hands in values. It has no tools and reads no file.

What it hands in is an opinion about taste, and taste cannot be checked. What can be is (``look/directions.py:
problems_of``): that every text can be read, that a font is there without a download, that a look is not one of today's
defaults, that the three differ. The model is told once what was wrong. What still does not pass is replaced from the list
made by hand (``suited``), so a person has three to choose from, whatever became of the model.

When a person said what it should look like, their words come before our taste (#527): one of today's defaults may be just
what they asked for, and no look from the list, which knows nothing of the words, stands beside one that follows them.

Its words end here. A name and an idea are shown to the person; everything else is a colour, a number or a name from a
list, or it is refused. So a page that steers this model gets no sentence into the coding agent's prompt.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, Field, ValidationError

from contexer.contract.restyle import BEFORE_THAT, Direction, Item, Palette, Today
from contexer.crew.base import AgentSpec, AgentStatus, run_agent
from contexer.crew.budget import Budget
from contexer.crew.untrusted import untrusted
from contexer.look import directions as look
from contexer.look.colour import parse_hex, to_hex
from contexer.look.values import ANOTHER_FONT, font_name
from contexer.oneline import one_line
from contexer.verification.checks import knows_secrets, masked_first

LOOKS = 3
# One answer, one that mends it, and what a reply in the wrong shape takes (``crew/base.py: MAX_CORRECTIONS``).
DEFAULT_MAX_STEPS = 5
_TIMEOUT = 240.0
# Three looks are about 1,500 tokens. A model that thinks first counts that in, and a cut answer is no answer.
_MAX_OUTPUT_TOKENS = 12_000
_PROMPT = Path(__file__).resolve().parent / "prompts" / "designer.md"

# What of the app goes into the task: enough to know what it is about.
_MAX_WORDS = 24  # texts of one kind
_MAX_WORD_CHARS = 80
_MAX_GONE = 20
_MAX_WISH_CHARS = 4_000


class DraftPalette(BaseModel):
    """Seven colours as the model wrote them. Text until ``_colour`` has read them."""

    paper: str = Field(description="The page.")
    surface: str = Field(description="What stands on the page: a panel, a field.")
    ink: str = Field(description="Text.")
    muted: str = Field(description="Text of less weight. It is still read: 4.5:1 on paper and on surface.")
    line: str = Field(description="Rules between things.")
    accent: str = Field(description="The one colour for what can be used. 4.5:1 on paper and on surface.")
    on_accent: str = Field(description="Text on the accent: 4.5:1.")


class Draft(BaseModel):
    """A look as the model wrote it. The types are wide on purpose: a bad value costs one look, not the whole answer."""

    name: str = Field(description=f"One to three words, at most {look.MAX_NAME} characters. For the person only.")
    idea: str = Field(description=f"One sentence of at most {look.MAX_IDEA} characters. For the person only.")
    light: DraftPalette
    dark: DraftPalette | None = Field(default=None, description="Only when the app has a dark mode.")
    heading_font: str = Field(description="A name from the list of fonts.")
    body_font: str = Field(description="A name from the list of fonts.")
    sizes: list[float] = Field(description=f"{look.SIZES[0]} to {look.SIZES[1]} sizes in px, small to large.")
    weights: list[float] = Field(default_factory=lambda: [400.0, 700.0], description="One to three of 300, 400 ... 900, with 400 or 500 among them.")
    radius: float = Field(default=0, description=f"px, 0 to {look.MAX_RADIUS}.")
    border: float = Field(default=1, description=f"px, 0 to {look.MAX_BORDER}.")
    shadow: str = Field(default="", description="Empty, or one grey shadow such as '0 4px 16px rgba(0, 0, 0, 0.18)'.")
    density: str = Field(default="regular", description="compact, regular or roomy.")
    device: str = Field(description="A name from the list of devices.")


class Drafts(BaseModel):
    directions: list[Draft] = Field(description=f"Exactly {LOOKS} looks; more are cut.")


@dataclass
class DesignResult:
    """The looks to choose from, and how the agent fared. There are three, or as many as are left that were not shown before,
    or as many as follow the person's words."""

    directions: list[Direction]
    status: AgentStatus | Literal["no_model"]
    said: list[str] = field(default_factory=list)  # what a person should know of it, in our own words
    by_wish: bool = True  # False: the person asked for a look in their own words, and none of these was made from them
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    cost_usd: float | None = None
    model: str | None = None
    error: str = ""


def designer_prompt() -> str:
    return _PROMPT.read_text(encoding="utf-8")


@knows_secrets
async def design(
    model: BaseChatModel | None,
    *,
    app_name: str,
    kind: str,
    words: look.AppWords,
    now: Direction | None = None,
    today: Today | None = None,
    remove: Sequence[Item] = (),
    wish: str = "",
    allow_fonts: Sequence[str] = (),
    dark: bool = False,
    taken: Sequence[Direction] = (),
    sheet: Sequence[Direction] = (),
    anew: bool = False,
    run_dir: Path | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
    secrets: Sequence[str] = (),
    budget: Budget | None = None,
) -> DesignResult:
    """Three looks for the app, from ``model`` as far as code lets them through and from the list made by hand for the rest.
    With a ``wish`` the list answers only when nothing of the model's can be used.

    ``kind`` is what ``app_kind`` said, ``now`` the app's own style (``own_direction``), ``today`` its colours as they were measured, ``allow_fonts`` the fonts it loads,
    ``dark`` whether it has a dark mode, and ``taken`` the looks the person has seen already: ``sheet`` are those they have
    before them, by the numbers on that page. ``anew``: they looked at them and then said something. That may be one of them
    with something changed, and not only others. Without a model the list alone answers. Nothing here raises for a model: a
    person still gets a choice, and ``said`` says where it is from.
    """
    seen = list(taken)
    asked = bool(wish.strip())

    def finished(stand: Sequence[Direction], status: AgentStatus | Literal["no_model"]) -> DesignResult:
        listed = [] if asked and stand else look.suited(kind, [*seen, *stand], seed=app_name)
        filled = [*stand, *listed][:LOOKS]
        shown = [direction if dark else direction.model_copy(update={"dark": None}) for direction in filled]
        return DesignResult(shown, status, _whence(len(stand), len(filled), status, asked=asked, refused=refused), by_wish=bool(stand) or not asked)

    # What they say after looking may be about the app's own look, which stands on the page too.
    own = next((one for one in sheet if one.source == "own"), None) if anew else None

    def standing(answer: BaseModel | None) -> tuple[list[Direction], list[str]]:
        return _standing(answer, allow_fonts, seen, dark=dark, wish=wish, anew=anew, own=own)

    refused = False  # whether a look of the last answer did not pass the rules. It may also have fewer
    if model is None:
        return finished((), "no_model")
    first: list[Direction] | None = None  # what stood in the answer that was sent back

    def check(answer: BaseModel) -> str:
        """What code would refuse, said once: a second answer is taken as it is, and the list fills up."""
        nonlocal first, refused
        stand, wrong = standing(answer)
        refused = bool(wrong)
        given = len(answer.directions) if isinstance(answer, Drafts) else 0
        if given < LOOKS:
            wrong.append(f"there are {given} looks, and {LOOKS} are asked for")
        if first is not None or not wrong:
            return ""
        first = stand
        return f"{'; '.join(wrong)}. Hand in all {LOOKS} looks again, with these mended and the others as they are"

    spec = AgentSpec(
        name="designer",
        system_prompt=designer_prompt(),
        output_schema=Drafts,
        max_steps=max_steps,
        timeout=_TIMEOUT,
        max_output_tokens=_MAX_OUTPUT_TOKENS,
        check=check,
    )
    task = _task(app_name, kind, words, now, today, remove, wish, allow_fonts, seen, sheet, dark=dark, anew=anew)
    ran = await run_agent(spec, model, [], task, run_dir=run_dir, secrets=list(secrets), budget=budget)
    last = standing(ran.output)[0]
    # Asked to mend one, a model may spoil the others or give no answer at all. What stood in either answer stands.
    more, fewer = sorted((last, first or []), key=len, reverse=True)
    # By its name one is a version of the other: it was mended, and both would stand on the page.
    also = [one for one in fewer if all(one.name != other.name and look.unlike(one, other, asked=asked) for other in more)]
    result = finished([*more, *also][:LOOKS], ran.status)
    result.steps, result.tokens_in, result.tokens_out, result.tokens_cached = ran.steps, ran.tokens_in, ran.tokens_out, ran.tokens_cached
    result.cost_usd, result.model, result.error = ran.cost_usd, ran.model, ran.error
    return result


# Why the list had to answer, by how the agent ended. The provider's own message is in `error`, not in a sentence of ours.
_ENDED: dict[str, str] = {
    "timeout": "took too long",
    "model_error": "could not be reached",
    "budget_exhausted": "had no budget left",
    "invalid_output": "gave no answer that could be read",
    "step_limit": "gave no answer that could be read",
}
_COUNTED = ("None", "One", "Two")


def _whence(stand: int, shown: int, status: str, *, asked: bool, refused: bool) -> list[str]:
    """Where the looks are from, when they are not what was asked for. ``asked``: the person said what it should look like.
    ``refused``: one that the model handed in did not pass the rules."""
    if not shown:
        return []
    if asked and 0 < stand < LOOKS:
        why = "what else the designer agent made of your words did not pass the rules" if refused else "the designer agent gave no more"
        return [f"There {'is one new look' if stand == 1 else 'are two new looks'} and not three: {why}."]
    unread = asked and not stand
    words = [f"So your words did not choose {'it' if shown == 1 else 'them'}: Contexer's list is a fixed one."] if unread else []
    if status == "no_model":
        return ["No model is set up, so these looks are from Contexer's own list.", *words] if unread else []
    if stand >= shown:
        return []
    if status in _ENDED and not stand:
        return [f"The designer agent {_ENDED[status]}: these looks are from Contexer's own list.", *words]
    if not stand:
        return ["No look of the designer agent passed Contexer's rules: these are from Contexer's own list.", *words]
    listed = shown - stand
    return [
        f"{_COUNTED[listed]} of the {'three' if shown == LOOKS else shown} {'is' if listed == 1 else 'are'} from Contexer's own list: "
        f"{'what the designer agent gave there did not pass the rules' if refused else 'the designer agent gave no more'}."
    ]


# -- what it hands in --------------------------------------------------------------------------------------------------


def _standing(
    answer: BaseModel | None, allow_fonts: Sequence[str], seen: Sequence[Direction], *, dark: bool, wish: str, anew: bool, own: Direction | None
) -> tuple[list[Direction], list[str]]:
    """The looks that may be shown, and for each other one every reason, in our own words."""
    drafts = answer.directions[:LOOKS] if isinstance(answer, Drafts) else []
    asked = bool(wish.strip())
    stand: list[tuple[int, Direction]] = []
    wrong: list[str] = []
    for number, draft in enumerate(drafts, 1):
        direction, found = _read(draft, dark=dark)
        if direction is not None:
            found += look.problems_of(direction, allow_fonts, asked=asked)
            if asked and not look.asks_for_the_worn_out(wish) and not (own and look.builds_on(direction, own)):
                fonts = {"heading_font": direction.heading_font, "body_font": direction.body_font}
                found += [f"{which} is Inter, the font of generated pages, and the person did not ask for it" for which, font in fonts.items() if look.worn_out(font)]
            # Two that differ in colour only are one look, and so is one the person has seen.
            twin = next((earlier for earlier, other in stand if not look.unlike(direction, other, asked=asked)), 0)
            known = look.the_same if anew else look.nearly_the_same
            if twin:
                open_ = ", as far as the person's words leave them open" if asked else ""
                found.append(f"it is too much like look {twin}: take another device, other letters and another page{open_}")
            elif any(known(direction, other) for other in seen):
                found.append("the person has seen this one already")
            elif not asked and any(direction.device == other.device for other in seen):
                found.append("the person has seen one with this device already")
        if direction is not None and not found:
            stand.append((number, direction))
        elif found:
            wrong.append(f"look {number}: {', '.join(found)}")
    return [direction for _, direction in stand], wrong


def _read(draft: Draft, *, dark: bool) -> tuple[Direction | None, list[str]]:
    """The draft as values, or why it cannot be read as values. What it wrote is never quoted."""
    wrong: list[str] = []
    light = _palette(draft.light, "light", wrong)
    night = _palette(draft.dark, "dark", wrong) if dark and draft.dark else None
    if dark and draft.dark is None:
        wrong.append("it has no dark palette, and the app has a dark mode")
    density = draft.density.strip().lower()
    if density not in look.SPACE:
        wrong.append("density is compact, regular or roomy")
    if light is None or wrong:
        return None, wrong
    try:
        return (
            Direction(
                name=one_line(masked_first(draft.name), look.MAX_NAME),
                source="model",
                idea=one_line(masked_first(draft.idea), look.MAX_IDEA),
                light=light,
                dark=night,
                heading_font=draft.heading_font.strip(),
                body_font=draft.body_font.strip(),
                sizes=[round(size) for size in draft.sizes],
                weights=sorted({round(weight) for weight in draft.weights}),
                radius=round(draft.radius),
                border=round(draft.border),
                shadow="" if draft.shadow.strip().lower() == "none" else draft.shadow.strip(),
                density=density,  # pyright: ignore[reportArgumentType] - it is a key of SPACE
                device=draft.device.strip(),
            ),
            wrong,
        )
    except (ValidationError, ValueError, OverflowError):  # a size that is no number
        return None, ["one of its numbers is none"]


def _palette(draft: DraftPalette, which: str, wrong: list[str]) -> Palette | None:
    read = {name: parse_hex(value if value.strip().startswith("#") else f"#{value.strip()}") for name, value in draft.model_dump().items()}
    if bad := [name for name, colour in read.items() if colour is None]:
        wrong.append(f"{', '.join(bad)} in the {which} palette is not written #rrggbb")
        return None
    return Palette(**{name: to_hex(colour) for name, colour in read.items() if colour})


# -- what it is told ---------------------------------------------------------------------------------------------------


def _task(
    app_name: str,
    kind: str,
    words: look.AppWords,
    now: Direction | None,
    today: Today | None,
    remove: Sequence[Item],
    wish: str,
    allow_fonts: Sequence[str],
    seen: Sequence[Direction],
    sheet: Sequence[Direction],
    *,
    dark: bool,
    anew: bool,
) -> str:
    loaded: list[str] = []
    for name in dict.fromkeys(map(font_name, allow_fonts)):
        if name == ANOTHER_FONT or name in look.FONTS:
            continue
        if not look.worn_out(name) or look.asks_for_the_worn_out(wish):
            loaded.append(f"{name}: the app loads it already")
        elif anew and any(one.source == "own" for one in sheet):
            loaded.append(f"{name}: the app loads it already. Only for the app's own style with something changed")
    said = [f"Name: {_short(app_name)}", *(f"{title}: {listed}" for title, given in _parts(words) if (listed := _listed(given)))]
    parts = [
        "## What the app says",
        untrusted("page", "\n".join(said)),
        "",
        f"A program takes it for: {kind if kind in look.KINDS and kind != look.GENERAL else 'nothing in particular. Judge by its words'}.",
        "It has a dark mode: hand in both palettes." if dark else "It has no dark mode: leave `dark` out.",
        "",
        "## The style it has, without what goes",
        _style(now, today) if now else "Nothing worth keeping: greys and a plain font.",
        "",
    ]
    if remove:
        gone = dict.fromkeys(one_line(f"{item.rule}: {item.said}" if item.said else item.rule) for item in remove)
        parts += ["## What will be removed", *[f"- {line}" for line in list(gone)[:_MAX_GONE]], ""]
    if wish.strip():
        parts += ["## What the person asked for", masked_first(wish.strip())[:_MAX_WISH_CHARS], ""]
    if sheet:
        # By the numbers a person says: "the third one, but green". A name may be a model's, so it stands apart, as data.
        styles = [f"the app's own style, as above; {_shape(one)}" if one.source == "own" else _all_of(one) for one in sheet]
        if anew:
            earlier = " A number in what they said before that is of an earlier page." if BEFORE_THAT in wish else ""
            now_ = f"What they said last, they said while they looked at these.{earlier}"
        else:
            now_ = "They asked for others: hand in none of these again, whatever number or name is in their words."
        parts += [
            "## What the person has before them, and did not take as it is",
            now_,
            *[f"{number}. {style}" for number, style in enumerate(styles, 1)],
            "",
            "By these names:",
            untrusted("page", "\n".join(f"{number}. {one_line(one.name, look.MAX_NAME)}" for number, one in enumerate(sheet, 1))),
            "",
        ]
    if before := [direction for direction in seen if direction not in sheet]:
        said_before = "before that, " if sheet else "already, "
        parts += [f"## What the person was shown {said_before}and did not take", *[f"- {_style(direction)}" for direction in before[-9:]], ""]
    parts += [
        "## Fonts",
        *[f"- {name}: {stack}" for name, stack in look.FONTS.items()],
        *[f"- {line}" for line in loaded],
        "",
        "## Devices",
        *[f"- {name}: {says}" for name, says in look.DEVICES.items()],
        "",
        "## Limits",
        f"- Contrast: ink, muted and accent on paper and on surface, and on_accent on accent, at least {look.TEXT_CONTRAST:g}:1.",
        f"- Sizes: {look.SIZES[0]} to {look.SIZES[1]}, from {look.SMALLEST} to {look.LARGEST} px, each at least a tenth larger than the one before. The first "
        f"or the second is the running text, {look.RUNNING_TEXT[0]} to {look.RUNNING_TEXT[1]} px, and the largest is at least {look.MIN_TITLE:g} times that.",
        f"- radius at most {look.MAX_RADIUS} px, border at most {look.MAX_BORDER} px.",
        "",
        f"Hand in {LOOKS} looks.",
    ]
    return "\n".join(parts)


def _parts(words: look.AppWords) -> list[tuple[str, list[str]]]:
    return [
        ("Headings", words.headings),
        ("Buttons", words.buttons),
        ("Fields", words.fields),
        ("Links", words.links),
        ("In its lists", words.items),
    ]


def _short(text: str) -> str:
    return one_line(masked_first(text), _MAX_WORD_CHARS)


def _listed(texts: Sequence[str]) -> str:
    return " | ".join(short for text in list(dict.fromkeys(texts))[:_MAX_WORDS] if (short := _short(text)))


def _all_of(direction: Direction) -> str:
    """Every value of a look, under the names it is handed in by: who is to repeat it needs them all."""
    palettes = [("", direction.light), *([("dark: ", direction.dark)] if direction.dark else [])]
    colours = "; ".join(which + ", ".join(f"{name} {colour}" for name, colour in palette.model_dump().items()) for which, palette in palettes)
    fonts = {which: getattr(direction, which) for which in ("heading_font", "body_font")}
    named = ", ".join(f"{which} {name if name in look.FONTS else font_name(name)}" for which, name in fonts.items())
    return f"{colours}; {named}; {_shape(direction)}, device {direction.device}"


def _shape(direction: Direction) -> str:
    return (
        f"sizes {', '.join(map(str, direction.sizes))}; weights {', '.join(map(str, direction.weights))}; radius {direction.radius}, "
        f"border {direction.border}, shadow {direction.shadow or 'none'}, density {direction.density}"
    )


def _style(direction: Direction, today: Today | None = None) -> str:
    """A look in one line of values code checked: no name and no idea. Of the app's own the ground is told as it was measured."""
    light = direction.light
    fonts = dict.fromkeys(name if name in look.FONTS else font_name(name) for name in (direction.heading_font, direction.body_font))
    device = f", device: {direction.device}" if direction.device in look.DEVICES else ""
    on = f"page {light.paper}, surface {light.surface}, text {light.ink}, accent {light.accent}"
    if today is not None:
        measured = today.text_font or today.heading_sizes or today.panels
        page = today.page or ("of no flat colour that stays" if measured else "not measured")
        panels = f", panels {' and '.join(today.panels)}" if today.panels else ""
        known = bool(look.read_on(light, today))
        text = light.ink if known else " and ".join(today.texts) or "not measured"
        on = f"page {page}{panels}, text {text}, accent {light.accent if known else ' and '.join(today.accents) or 'none'}"
    return (
        f"{on}; fonts: {', '.join(fonts)}; "
        f"corners {direction.radius}px{device}"
    )
