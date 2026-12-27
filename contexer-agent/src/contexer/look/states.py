"""What the pointer and the keyboard change on a page: a text that gets too pale, a control that does not show that the
keyboard is on it, a card that moves. And whether it has a look for a dark screen.

Nothing is pointed at and nothing is focused. The browser is told to draw elements as if (CDP ``CSS.forcePseudoState``), so
no script of the page runs because of it. ``facts.js`` says which elements the page's own rules are about, each look only
once; everything here is done to all of them at once, and what it finds is looked at again alone.

A focus that shows nothing is said only when nobody can doubt it: no style of the control or of what is near it changed,
no script listens for the focus (it may draw the ring itself), and two pictures of the place are the same to the last pixel.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from contexer.look.world import World

# Of a page's own 12 s (measure.py: PAGE_SECONDS), so that no page spends them all here. A small page takes 0.2 to 0.5 s.
# On a machine that had run out of memory one of 112 took 5.8 s, and a look that is cut short here is not whole.
STATES_SECONDS = 5.0
_MOST_PALE = 6  # each is looked at once more, alone
_MOST_SCREENS = 3  # a control that shows no focus is looked at on the screen, and there may be some on each

# Runs in the page's own world, because only there are its listeners: whether a script hears that the keyboard came to an
# element. React hears of every event at its root, so there the question is whether a component asked for it.
#
# The page may have put its own functions in the place of the browser's there. So the answer is put together here, letter by
# letter, "1" or "0" for each: it is as long as the question, and not what a `map` of the page makes of it.
_HEARD_JS = """((ways, many) => {
  // A form answers `form.parentNode` with its field of that name (page.js), and a document `document.host` with a form.
  const asks = (kind, name) => { const { get } = Object.getOwnPropertyDescriptor(kind.prototype, name); return (n) => get.call(n); };
  const above = asks(Node, "parentNode"), children = asks(Element, "children"), shadow = asks(Element, "shadowRoot");
  const inShadow = (n) => n instanceof ShadowRoot;
  const heard = (steps) => {
    try {
      const hears = (n) => { const all = getEventListeners(n); return !!(all.focus || all.focusin); };
      let el = document.documentElement;
      for (const step of steps) el = step < 0 ? shadow(el) : (inShadow(el) ? el.children : children(el))[step];
      for (let n = el; n; n = above(n) || (inShadow(n) ? n.host : null)) {
        const names = Object.getOwnPropertyNames(n);
        const asked = names.find((name) => /^__react(?:Props|EventHandlers)\\$/.test(name));
        if (asked && n[asked] && (n[asked].onFocus || n[asked].onFocusCapture)) return true;
        if (n !== document && names.some((name) => /^_reactListening/.test(name))) continue;
        if (hears(n)) return true;
      }
      return hears(window);
    } catch { return true; }
  };
  let said = "";
  for (let i = 0; i < many; i++) said += heard(ways[i]) ? "1" : "0";
  return said;
})"""


@dataclass
class States:
    """What was found so far, in the words of ``facts.js``: kept when time runs out."""

    problems: list[dict[str, Any]] = field(default_factory=list)
    decor: list[dict[str, Any]] = field(default_factory=list)
    tried: list[str] = field(default_factory=list)  # what was looked at to the end


async def look_at_states(world: World, plan: dict[str, Any], options: dict[str, Any], into: States) -> None:
    """Put what ``plan`` names (``facts.js``: ``states``) under the pointer and then the keyboard, and say what is wrong.

    A state was ``tried`` when all there is was looked at. Of seven texts that get pale six are said, and when one of those
    is mended the seventh is said for the first time: it is not new because the look before did not have it.
    """
    cut = plan["cut"]
    if not plan["nodes"]:  # no rule of the page is about either
        into.tried += [state for state in ("hover", "focus") if state not in cut]
        return
    await world.call("calm", True)
    try:
        forced = await _Forced.on(world, plan)
        if await _hover(world, forced, plan, options, into) and "hover" not in cut:
            into.tried.append("hover")
        if await _focus(world, forced, plan, into) and "focus" not in cut:
            into.tried.append("focus")
    finally:
        await release(world)


async def answers_dark(world: World) -> bool:
    """Whether the page has colours of its own for a dark screen. When it has, it is left in the dark.

    A headline that types itself and a title that goes through the colours are other ones a moment later whatever the screen
    is. So the colours have to come with the dark, go with it, and come again. Most pages have none and are asked once.
    """
    await world.call("asLight")
    for scheme in ("dark", "light", "dark"):
        await world.page.emulate_media(color_scheme=scheme)
        if not await world.call("answersDark"):
            return False
    return True


async def release(world: World) -> None:
    """The page as it stands: no element is drawn in a state any more."""
    await asyncio.gather(world.send("CSS.disable"), world.send("DOM.disable"), world.call("calm", False))


class _Forced:
    """The elements of a plan, as the browser counts them."""

    def __init__(self, world: World, nodes: Sequence[int]) -> None:
        self._world, self._nodes = world, nodes

    @classmethod
    async def on(cls, world: World, plan: dict[str, Any]) -> _Forced:
        document = (await asyncio.gather(world.send("DOM.enable"), world.send("CSS.enable"), world.send("DOM.getDocument", depth=0)))[2]
        if plan["selector"]:
            nodes = (await world.send("DOM.querySelectorAll", nodeId=document["root"]["nodeId"], selector=plan["selector"]))["nodeIds"]
        else:  # some are in a shadow root, which no selector of the page leads into: a call for each
            held = await world.send("Runtime.getProperties", objectId=await world.node("contexer.kept.nodes"), ownProperties=True)
            ids = [one["value"]["objectId"] for one in held["result"] if one["name"].isdigit()]
            nodes = [one["nodeId"] for one in await asyncio.gather(*(world.send("DOM.requestNode", objectId=one) for one in ids))]
        if len(nodes) != plan["nodes"]:
            raise RuntimeError("the page is another one now")
        return cls(world, nodes)

    async def set(self, some: Iterable[int], *states: str) -> None:
        """Draw these, and no others, as if they were in ``states``."""
        # Turning the styles off forgets every state at once: two calls, where one for each element would be many.
        calls = [self._world.send("CSS.disable"), self._world.send("CSS.enable")]
        calls += [self._world.send("CSS.forcePseudoState", nodeId=self._nodes[n], forcedPseudoClasses=list(states)) for n in dict.fromkeys(some)]
        await asyncio.gather(*calls)


async def _hover(world: World, forced: _Forced, plan: dict[str, Any], options: dict[str, Any], into: States) -> bool:
    """Whether all that ``plan`` names for the pointer was looked at to the end."""
    hover, cards = plan["hover"], plan["cards"]
    if not hover and not cards:
        return True

    async def read(some: Sequence[int], moving: Sequence[int]) -> dict[str, Any]:
        await forced.set([n for one in (*(hover[i] for i in some), *(cards[i] for i in moving)) for n in one["nodes"]], "hover")
        return await world.call("facts", {**options, "pointed": {"hover": list(some), "cards": list(moving)}})

    everything = await read(range(len(hover)), range(len(cards)))
    for one in everything["lifted"]:
        card = cards[one["i"]]
        into.decor += [{"kind": "hover-move", **alike, "size": one["size"], "group": card["group"]} for alike in card["alike"]]
    for one in everything["low"][:_MOST_PALE]:
        # The pointer is on one control at a time: what is beside it may have made it pale (`.star:hover ~ .star`).
        for alone in (await read([one["i"]], []))["low"]:
            measured = {key: alone[key] for key in ("found", "needed", "colours")}
            into.problems.append({"rule": "low-contrast", "element": hover[one["i"]]["element"], **measured, "when": "hover"})
    return len(everything["low"]) <= _MOST_PALE


async def _focus(world: World, forced: _Forced, plan: dict[str, Any], into: States) -> bool:
    """Whether all that ``plan`` names for the keyboard was looked at to the end."""
    focus = plan["focus"]
    if not focus:
        return True
    await forced.set([])
    await world.call("beforeFocus")
    await forced.set([one["node"] for one in focus], "focus", "focus-visible")
    suspects = await world.call("lookTheSame")
    if not suspects:
        return True
    ways = await world.call("waysTo", suspects)
    asked = {"expression": f"{_HEARD_JS}({_as_js(ways)}, {len(suspects)})", "includeCommandLineAPI": True, "returnByValue": True}
    heard = (await world.send("Runtime.evaluate", **asked))["result"].get("value")
    if not isinstance(heard, str) or len(heard) != len(suspects) or set(heard) - {"0", "1"}:
        return False  # the page's own world said something else: nobody can tell
    left = [i for i, by_a_script in zip(suspects, heard) if by_a_script == "0"]
    unseen = 0
    for _ in range(_MOST_SCREENS):
        if not left:
            break
        await forced.set([])
        parts = await world.call("onScreen", left)
        before = await _picture(world)
        await forced.set([focus[part["i"]]["node"] for part in parts], "focus", "focus-visible")
        for i in await world.call("samePixels", {"before": before, "after": await _picture(world), "parts": parts}):
            into.problems.append({"rule": "hidden-focus", "element": focus[i]["element"], "found": "", "needed": "", "when": "focus"})
        unseen += not parts
        seen = {part["i"] for part in parts} or {left[0]}  # one that cannot be brought onto the screen is left out
        left = [i for i in left if i not in seen]
    return not left and not unseen


async def _picture(world: World) -> str:
    return (await world.send("Page.captureScreenshot", format="png", optimizeForSpeed=True))["data"]


def _as_js(ways: Any) -> str:
    """Steps from element to element, numbers only: nothing of the page gets into a script that runs in the page."""
    return "[" + ",".join("[" + ",".join(str(int(step)) for step in way or []) + "]" for way in ways) + "]"
