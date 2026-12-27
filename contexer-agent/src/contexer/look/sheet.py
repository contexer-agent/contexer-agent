"""The looks a person chooses from, drawn side by side with the app's own words: one HTML page that needs nothing else.

A name and a sentence do not say how a page will look, so each look is drawn on the same small piece of an app: its name, a
heading, a list with figures, a field, two buttons, a message. Wide by day, and narrow as a phone has it, by night where
the look has a dark mode. The numbers are those the terminal asks for.

The page is opened from a file and holds text a page or a model wrote. So nothing in it runs, it asks the network for
nothing, all text is escaped, and its policy allows one style sheet: the one written here, by its hash. Pure: text in, text
out.
"""

from __future__ import annotations

import base64
import hashlib
import html
import re
from collections.abc import Sequence
from pathlib import PurePosixPath

from contexer.contract.restyle import Direction, Palette
from contexer.look.directions import (
    DEVICES,
    FONTS,
    LINE_HEIGHT,
    SPACE,
    AppWords,
    colours,
    font_stack,
    shadow_css,
    steps,
)
from contexer.look.values import font_name
from contexer.oneline import one_line

# Characters of one text of the app that are shown: a heading, a button.
_TEXT = 60
_IDEA = 240
_COUNTED = {1: "One look", 2: "Two looks", 3: "Three looks"}
_PICTURE = re.compile(r"[\w.-]+(?:/[\w.-]+)*\.(?:jpe?g|png|gif|webp)", re.ASCII | re.IGNORECASE)
_EMBEDDED = re.compile(r"data:image/(?:jpeg|png|gif|webp);base64,[A-Za-z0-9+/=]+")


def sheet(directions: Sequence[Direction], *, app_name: str, words: AppWords, now: str = "") -> str:
    """The page. ``now`` is a picture of the app as it is: a path beside the page, or a ``data:`` address of an image."""
    name = one_line(app_name, _TEXT) or "your app"
    style = _style(directions)
    policy = f"default-src 'none'; style-src 'sha256-{base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()}'; img-src 'self' file: data:"
    title = f"{_COUNTED.get(len(directions), f'{len(directions)} looks')} for {name}"
    looks = "\n".join(_look(number, direction, name, words) for number, direction in enumerate(directions, 1))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_text(title)}</title>
<style>{style}</style>
</head>
<body>
<header class="top">
<h1>{_text(title)}</h1>
<p>The same piece of the app each time, wide and as a phone has it. Answer in the terminal with the number. The dates, notes and figures are
made up; the pages keep every word they have.</p>
</header>
{_now(now)}{looks}
</body>
</html>
"""


def _now(now: str) -> str:
    """The app as it is, first: what a look is an answer to."""
    inside = not PurePosixPath(now).is_absolute() and ".." not in PurePosixPath(now).parts
    if not ((_PICTURE.fullmatch(now) and inside) or _EMBEDDED.fullmatch(now)):
        return ""
    return f"""<section class="look">
<div class="about"><h2>As it is now</h2></div>
<div class="boards"><img src="{html.escape(now)}" alt="The app before any change"></div>
</section>
"""


def _look(number: int, direction: Direction, name: str, words: AppWords) -> str:
    fonts = list(dict.fromkeys((direction.heading_font, direction.body_font)))
    letters = " and ".join(font if font in FONTS else font_name(font) for font in fonts)
    corners = f"{direction.radius}px" if direction.radius else "square"
    known_by = f" Known by: {direction.device}." if direction.device in DEVICES else ""
    night = "By night, on a phone" if direction.dark else "On a phone"
    return f"""<section class="look" id="look-{number}">
<div class="about">
<b class="number">{number}</b>
<h2>{_text(one_line(direction.name, _TEXT))}</h2>
<p>{_text(one_line(direction.idea, _IDEA))}</p>
<ul class="chips">{"<li></li>" * 7}</ul>
<p class="facts">Letters: {_text(letters)}. Corners: {corners}.{_text(known_by)}</p>
</div>
<div class="boards">
<figure>{_ui(direction, name, words, f"wide-{number}", "wide")}<figcaption>By day</figcaption></figure>
<figure>{_ui(direction, name, words, f"narrow-{number}", "narrow")}<figcaption>{night}</figcaption></figure>
</div>
</section>"""


# -- the piece of an app -----------------------------------------------------------------------------------------------

_ROWS = (("Mon", "First thing", "Added by hand", "12.50", "Done"), ("Wed", "Second thing", "Waiting for an answer", "8.00", "Open"), ("Fri", "Third thing", "Moved from last week", "140.25", "Late"))


def _ui(direction: Direction, name: str, words: AppWords, key: str, board: str) -> str:
    """The same elements and the same words for every look: only the style sheet tells them apart."""
    heading, listed, asked = _some(words.headings, ("What is going on", "This week", "Add another"))
    items = _some(words.items, tuple(row[1] for row in _ROWS))
    main, second = _some(words.buttons, ("Save", "Cancel"))
    [field] = _some(words.fields, ("Name",))
    here, *others = _some(words.links, ("Overview", "Archive"))
    rows = "".join(
        f'<li class="{"past" if state == "Done" else "to-come"}"><span class="when">{when}</span> <span class="what">{_text(item)}</span> '
        f'<span class="note">{note}</span> <span class="much">{much}</span> <span class="state">{state}</span></li>'
        for item, (when, _, note, much, state) in list(zip(items, _ROWS))[: 3 if board == "wide" else 2]
    )
    links = "".join(f'<a href="#top">{_text(link)}</a> ' for link in others)
    device = direction.device.replace(" ", "-") if direction.device in DEVICES else "plain"
    # On the phone less of it: enough to see how the look folds, and no longer than the wide one beside it.
    lead = '<p class="lead">A line of plain text, long enough to show how it reads, with <a href="#top">a link</a> in it.</p>\n' if board == "wide" else ""
    total = '\n<p class="sum"><span>Together</span> <span class="much">160.75</span></p>' if board == "wide" else ""
    return f"""<div class="ui {board} d-{device}">
<div class="bar"><b class="brand">{_text(name)}</b> <span class="links"><a class="here" href="#top">{_text(here)}</a> {links}</span></div>
<h3 class="title">{_text(heading)}</h3>
{lead}<div class="parts">
<div class="part list"><h4>{_text(listed)}</h4><div class="body"><ul class="rows">{rows}</ul>{total}</div></div>
<div class="part act"><h4>{_text(asked)}</h4><div class="body">
<p class="field"><label for="{key}">{_text(field)}</label> <input id="{key}" value="Something typed" autocomplete="off"></p>
<p class="does"><button type="button" class="first">{_text(main)}</button> <button type="button" class="second">{_text(second)}</button></p>
<p class="told">Saved. The list is up to date.</p></div></div>
</div>
</div>"""


def _some(given: Sequence[str], stand_in: Sequence[str]) -> list[str]:
    """As many texts as ``stand_in`` has: the app's own as far as they go, each once."""
    own = [said for one in dict.fromkeys(given) if (said := one_line(one, _TEXT))]
    return [*own, *stand_in[len(own) :]][: len(stand_in)]


def _text(text: str) -> str:
    return html.escape(text, quote=True)


# -- the style sheet ---------------------------------------------------------------------------------------------------


def _style(directions: Sequence[Direction]) -> str:
    """The frame, the piece of an app, what each device does with it, and the values of each look. Nothing here is a text of anybody else."""
    looks = "".join(_values(number, direction) for number, direction in enumerate(directions, 1))
    return f"{_FRAME}{_UI}{_DEVICES}{looks}"


def _values(number: int, direction: Direction) -> str:
    of, (row, gap, inside, between) = steps(direction), SPACE[direction.density]
    shape = {
        "small": f"{of['small']}px",
        "text": f"{of['text']}px",
        "section": f"{of['section']}px",
        "title": f"{of['title']}px",
        "light": str(min(direction.weights, default=400)),
        "heavy": str(max(direction.weights, default=700)),
        "leading": f"{LINE_HEIGHT[direction.density]:g}",
        "radius": f"{direction.radius}px",
        "border": f"{direction.border}px",
        "edge": f"{max(direction.border, 1)}px",
        "shadow": shadow_css(direction),
        "row": f"{row}px",
        "gap": f"{gap}px",
        "in": f"{inside}px",
        "between": f"{between}px",
        "heading-font": font_stack(direction.heading_font) or "sans-serif",
        "body-font": font_stack(direction.body_font) or "sans-serif",
        "stretch": "condensed" if direction.heading_font == "condensed" else "normal",
    }
    chips = "".join(f"#look-{number} .chips li:nth-child({n}){{background:{colour}}}" for n, colour in enumerate(direction.light.model_dump().values(), 1))
    return (
        f"#look-{number} .ui{{{_properties(shape)}}}"
        f"#look-{number} .wide{{{_properties(colours(direction.light))}}}"
        f"#look-{number} .narrow{{{_properties(_narrow(direction))}}}{chips}\n"
    )


def _narrow(direction: Direction) -> dict[str, str]:
    palette: Palette = direction.dark or direction.light
    return colours(palette)


def _properties(values: dict[str, str]) -> str:
    return "".join(f"--{name}:{value};" for name, value in values.items())


# The frame is grey and plain on purpose: it stands beside every look and is none of them.
_FRAME = """
*{box-sizing:border-box}
body{margin:0;background:#e3e4e4;color:#1b1d1d;font:15px/1.5 system-ui,'Segoe UI',Roboto,sans-serif}
h1,h2,h3,h4,p,ul,figure{margin:0;padding:0}
ul{list-style:none}
.top,.look{max-width:1240px;margin:0 auto;padding:0 24px}
.top{padding-top:36px;padding-bottom:28px}
.top h1{font-size:28px;line-height:1.2;margin-bottom:8px}
.top p{max-width:68ch}
.look{padding-top:20px;padding-bottom:56px}
.look::before{content:"";display:block;border-top:1px solid #1b1d1d;margin-bottom:20px}
.look h2{font-size:20px;line-height:1.25;margin-bottom:6px}
.number{display:block;font-size:84px;line-height:.85;letter-spacing:-.04em;margin:0 0 18px -4px}
.about p{max-width:44ch}
.about .facts{font-size:13px;margin-top:12px}
.chips{display:flex;margin-top:14px;max-width:210px;border:1px solid #1b1d1d}
.chips li{flex:1;height:22px}
.boards{display:grid;gap:20px;align-items:start;margin-top:20px}
.boards img{display:block;width:100%;height:auto}
figcaption{font-size:13px;margin-top:6px}
@media (min-width:1000px){
.look{display:grid;grid-template-columns:184px minmax(0,1fr);column-gap:24px}
.look::before{grid-column:1/-1}
.boards{margin-top:0;grid-template-columns:minmax(0,1fr) 304px}
.boards img{grid-column:1/-1}
}
"""

# The piece of an app. Each look sets the custom properties; the rules for a device come after these and change them.
_UI = """
.ui{container-type:inline-size;background:var(--paper);color:var(--ink);padding:22px 20px 26px;font:var(--light) var(--text)/var(--leading) var(--body-font);font-variant-numeric:lining-nums tabular-nums;overflow-wrap:break-word}
.wide{padding:26px 28px 32px}
.ui a{color:var(--accent);text-underline-offset:.2em}
.ui a:hover{text-decoration-thickness:2px}
.ui :focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.bar{display:flex;flex-wrap:wrap;gap:0 var(--gap);justify-content:space-between;align-items:baseline;margin-bottom:var(--in)}
.brand{font:var(--heavy) var(--text)/1.6 var(--heading-font);font-stretch:var(--stretch)}
.links{display:flex;flex-wrap:wrap;gap:0 14px;font-size:var(--small)}
.links a{display:inline-block;min-height:26px;line-height:26px;color:var(--ink);text-decoration:none}
.links a:hover{text-decoration:underline}
.links .here{color:var(--accent);font-weight:var(--heavy)}
.title{font:var(--heavy) min(var(--title),13cqi)/1.12 var(--heading-font);font-stretch:var(--stretch);margin-bottom:.35em;text-wrap:balance}
.narrow .title{margin-bottom:var(--in)}
.lead{max-width:56ch;margin-bottom:var(--in)}
.parts{display:grid;gap:var(--between) calc(var(--in) + 8px)}
.part h4{font:var(--heavy) var(--section)/1.2 var(--heading-font);font-stretch:var(--stretch);margin-bottom:var(--gap)}
.rows li{display:grid;grid-template-columns:auto minmax(0,1fr) auto;grid-template-areas:"when what much" "when note state";column-gap:var(--gap);padding:var(--row) 0;align-items:baseline}
.rows li:first-child{padding-top:0}
.when{grid-area:when;min-width:2.4em}
.what{grid-area:what}
.note{grid-area:note}
.much{grid-area:much;text-align:right}
.state{grid-area:state;text-align:right}
.when,.note,.state{font-size:var(--small);color:var(--muted)}
.sum{display:flex;justify-content:space-between;gap:var(--gap);padding-top:var(--row);font-weight:var(--heavy)}
.act .body{background:var(--surface);border:var(--border) solid var(--line);border-radius:var(--radius);padding:var(--in)}
.field label{display:block;font-size:var(--small);color:var(--muted);margin-bottom:4px}
.field input{display:block;width:100%;min-height:42px;padding:6px 10px;font:inherit;color:var(--ink);background:var(--paper);border:var(--edge) solid var(--field-line);border-radius:min(var(--radius),12px)}
.does{display:flex;flex-wrap:wrap;gap:var(--gap);margin-top:var(--gap)}
.does button{min-height:42px;padding:6px 15px;font:inherit;border-radius:min(var(--radius),12px);cursor:pointer}
.first{background:var(--accent);color:var(--on-accent);border:var(--edge) solid var(--accent);font-weight:var(--heavy)!important}
.second{background:transparent;color:var(--ink);border:var(--edge) solid var(--field-line)}
.does button:hover{text-decoration:underline;text-underline-offset:.2em}
.told{margin-top:var(--gap);font-size:var(--small)}
@container (min-width:520px){.parts{grid-template-columns:minmax(0,13fr) minmax(0,10fr);align-items:start}}
"""

_DEVICES = """
.d-hairlines .rows li{border-top:1px solid var(--line)}
.d-hairlines .rows li:first-child{border-top-color:var(--ink);padding-top:var(--row)}
.d-hairlines .sum{border-top:1px solid var(--line)}
.d-hairlines .act .body{background:none;border:0;border-top:1px solid var(--ink);border-radius:0;padding:var(--row) 0 0}

.d-section-rules .parts{grid-template-columns:minmax(0,1fr)}
.d-section-rules .part{border-top:4px solid var(--ink);padding-top:10px}
.d-section-rules .part h4{font-size:var(--text)}
.d-section-rules .act .body{background:none;border:0;padding:0}
@container (min-width:520px){.d-section-rules .part{display:grid;grid-template-columns:9em minmax(0,1fr);column-gap:var(--in)}}

.d-account-columns .rows li{padding:0;column-gap:0;align-items:stretch;border-bottom:1px solid var(--line)}
.d-account-columns .rows{border-top:1px solid var(--ink)}
.d-account-columns .rows span{padding:var(--row) 0 0}
.d-account-columns .rows .when{padding-right:var(--gap);min-width:3.4em}
.d-account-columns .rows .note,.d-account-columns .rows .state{padding:0 0 var(--row)}
.d-account-columns .rows .much,.d-account-columns .rows .state{border-left:1px solid var(--line);width:6.4rem}
.d-account-columns .sum{align-items:baseline}
.d-account-columns .sum .much{border-top:1px solid var(--ink);border-bottom:3px double var(--ink);width:6.4rem;margin-top:-1px;padding:var(--row) 0}

.d-index-column .parts{grid-template-columns:minmax(0,1fr)}
.d-index-column .rows li{grid-template-columns:4.2rem minmax(0,1fr) auto}
.d-index-column .when{font:var(--heavy) var(--section)/1.2 var(--heading-font);color:var(--ink)}
.d-index-column .rows li{border-top:1px solid var(--line);padding-top:var(--row)}
.d-index-column .title,.d-index-column .lead,.d-index-column .part h4,.d-index-column .sum,.d-index-column .act .body{margin-left:calc(4.2rem + var(--gap))}
.d-index-column .act .body{background:none;border:0;padding:0}
.d-index-column .sum{border-top:1px solid var(--ink)}
@container (max-width:519px){.d-index-column .title,.d-index-column .lead{margin-left:0}.d-index-column .rows li{grid-template-columns:3.4rem minmax(0,1fr) auto}.d-index-column .part h4,.d-index-column .sum,.d-index-column .act .body{margin-left:calc(3.4rem + var(--gap))}}

.d-one-block-of-colour .act{background:var(--accent);color:var(--on-accent);border-radius:var(--radius);padding:var(--in)}
.d-one-block-of-colour .act .body{background:none;border:0;padding:0}
.d-one-block-of-colour .act label{color:var(--on-accent)}
.d-one-block-of-colour .act input{background:var(--on-accent);color:var(--accent);border-color:var(--on-accent)}
.d-one-block-of-colour .first{background:var(--on-accent);color:var(--accent);border-color:var(--on-accent)}
.d-one-block-of-colour .second{color:var(--on-accent);border-color:var(--on-accent)}
.d-one-block-of-colour .act :focus-visible{outline-color:var(--on-accent)}

.d-form-cells .rows{border:1px solid var(--field-line);border-bottom:0}
.d-form-cells .rows li{padding:0;column-gap:0;align-items:stretch;border-bottom:1px solid var(--field-line);grid-template-columns:3.6rem minmax(0,1fr) 5.4rem}
.d-form-cells .rows span{padding:5px 8px 0}
.d-form-cells .rows .note,.d-form-cells .rows .state{padding:0 8px 6px}
.d-form-cells .rows .when{border-right:1px solid var(--field-line)}
.d-form-cells .rows .much,.d-form-cells .rows .state{border-left:1px solid var(--field-line)}
.d-form-cells .sum{border:1px solid var(--field-line);border-top:0;padding:6px 8px;background:var(--surface)}
.d-form-cells .act .body{padding:0;border:1px solid var(--field-line);border-radius:0}
.d-form-cells .field{padding:5px 10px 0}
.d-form-cells .field:focus-within{outline:2px solid var(--accent);outline-offset:-2px}
.d-form-cells .field label{margin:0}
.d-form-cells .field input{border:0;background:none;padding:0;min-height:36px;outline:0}
.d-form-cells .does{margin:0;gap:0;border-top:1px solid var(--field-line);border-bottom:1px solid var(--field-line)}
.d-form-cells .does button{flex:1;border:0;border-radius:0}
.d-form-cells .second{border-left:1px solid var(--field-line)!important}
.d-form-cells .told{margin:0;padding:8px 10px}

.d-folder-tabs .part h4{display:table;position:relative;z-index:1;margin:0 0 -1px;padding:7px 18px 6px;background:var(--surface);border:1px solid var(--line);border-bottom:0;border-radius:var(--radius) var(--radius) 0 0;font-size:var(--text)}
.d-folder-tabs .part .body{background:var(--surface);border:1px solid var(--line);border-radius:0 var(--radius) var(--radius) var(--radius);padding:var(--gap) var(--in) var(--in)}
.d-folder-tabs .field input{background:var(--paper)}
.d-folder-tabs .bar{align-items:end;border-bottom:1px solid var(--line)}
.d-folder-tabs .links{gap:0 4px}
.d-folder-tabs .links a{padding:4px 12px;border:1px solid var(--line);border-bottom:0;border-radius:var(--radius) var(--radius) 0 0}
.d-folder-tabs .links .here{background:var(--surface);margin-bottom:-1px;padding-bottom:5px}

.d-bands .rows li,.d-bands .rows li:first-child{padding:var(--row) 12px}
.d-bands .rows li:nth-child(odd){background:var(--surface)}
.d-bands .sum{padding:var(--row) 12px}
.d-bands .act .body{border:0;border-radius:0;padding:12px}
.d-bands .part h4{padding-left:12px}
.d-bands .rows,.d-bands .sum,.d-bands .part h4,.d-bands .act .body{margin-left:-12px;margin-right:-12px}
@container (min-width:520px){.d-bands .parts{grid-template-columns:minmax(0,1fr)}}

.d-leaders .rows li{grid-template-columns:auto minmax(18px,1fr) auto;grid-template-areas:"what dots much" "about about state";column-gap:8px}
.d-leaders .rows li::before{content:"";grid-area:dots;border-bottom:2px dotted var(--muted)}
.d-leaders .when{grid-area:about;min-width:0}
.d-leaders .note{grid-area:about;margin-left:3em}
.d-leaders .sum{border-top:0}
.d-leaders .act .body{background:none;border:0;padding:0}

.d-a-line-with-stops .rows li,.d-a-line-with-stops .rows li:first-child{position:relative;padding-top:var(--row);column-gap:21px;grid-template-columns:13px minmax(0,1fr) auto;grid-template-areas:"stop what much" "stop note state" "stop when when"}
.d-a-line-with-stops .rows li::before{content:"";position:absolute;left:5px;top:0;bottom:0;width:3px;background:var(--accent)}
.d-a-line-with-stops .rows li:first-child::before{top:calc(var(--row) + .75em)}
.d-a-line-with-stops .rows li:last-child::before{bottom:auto;height:calc(var(--row) + .75em)}
.d-a-line-with-stops .rows li::after{content:"";position:relative;grid-area:stop;margin-top:calc(.75em - 6px);width:13px;height:13px;border:3px solid var(--accent);border-radius:50%;background:var(--paper)}
.d-a-line-with-stops .rows .past::after{background:var(--accent)}
.d-a-line-with-stops .sum{padding-left:34px}

.d-stamps .state{color:var(--ink);font-variant-caps:all-small-caps;font-size:var(--text);line-height:1.1;font-weight:var(--heavy);letter-spacing:.1em;border:2px solid currentColor;padding:0 5px 2px 7px;justify-self:end}
.d-stamps .past .state{color:var(--muted)}
.d-stamps .rows li{border-bottom:1px solid var(--line)}

.d-large-figures .rows{display:grid;gap:var(--in)}
.d-large-figures .rows li{display:grid;grid-template-columns:minmax(0,1fr);grid-template-areas:"much" "what" "note" "when" "state";padding:0;align-content:start}
.d-large-figures .much{font:var(--heavy) var(--title)/1 var(--heading-font);font-stretch:var(--stretch);text-align:left}
.d-large-figures .rows .what{font-size:var(--small);color:var(--muted);margin-top:4px}
.d-large-figures .state{text-align:left}
.d-large-figures .title{font-size:var(--section)}
.d-large-figures .parts{grid-template-columns:minmax(0,1fr)}
.d-large-figures .sum{align-items:baseline;justify-content:flex-start;margin-top:var(--in);border-top:1px solid var(--line);padding-top:var(--gap)}
.d-large-figures .sum .much{font-size:var(--section)}
@container (min-width:520px){.d-large-figures .rows{grid-template-columns:repeat(3,minmax(0,1fr))}}

.d-a-line-inside-the-edge .part .body{background:var(--surface);border:var(--edge) solid var(--accent);border-radius:var(--radius);outline:1px solid var(--line);outline-offset:calc(-5px - var(--edge));padding:calc(var(--in) + 2px)}
.d-a-line-inside-the-edge .first{outline:1px solid var(--on-accent);outline-offset:-6px}
.d-a-line-inside-the-edge .first:focus-visible{outline:2px solid var(--accent);outline-offset:2px}

.d-titles-set-into-the-border .part{position:relative;border:2px solid var(--line);padding:var(--in) var(--in) var(--in)}
.d-titles-set-into-the-border .part h4{position:absolute;top:-.62em;left:10px;margin:0;padding:0 8px;background:var(--paper)}
.d-titles-set-into-the-border .act .body{background:none;border:0;padding:0}
.d-titles-set-into-the-border .parts{padding-top:10px}

.d-one-very-large-title .title{font-size:min(var(--title),17cqi);line-height:.95;letter-spacing:-.03em;margin-bottom:.4em}
.d-one-very-large-title .part h4{font-size:var(--text)}
.d-one-very-large-title .act .body{background:none;border:0;padding:0}

.d-newspaper-columns .bar{border-top:3px solid var(--ink);border-bottom:1px solid var(--ink);padding:6px 0}
.d-newspaper-columns .brand{font-size:var(--section)}
.d-newspaper-columns .parts{grid-template-columns:minmax(0,1fr)}
.d-newspaper-columns .rows li{display:block;border-top:1px solid var(--line)}
.d-newspaper-columns .rows li:first-child{border-top:0}
.d-newspaper-columns .rows span{display:block;text-align:left}
.d-newspaper-columns .what{font-weight:var(--heavy)}
.d-newspaper-columns .sum{border-top:1px solid var(--ink);margin-top:var(--gap)}
.d-newspaper-columns .act .body{background:none;border:0;padding:0}
@container (min-width:520px){.d-newspaper-columns .rows{display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}.d-newspaper-columns .rows li{border-top:0;border-left:1px solid var(--line);padding:0 16px}.d-newspaper-columns .rows li:first-child{border-left:0;padding-left:0}}

.d-tickets .rows{display:grid;gap:var(--gap)}
.d-tickets .rows li{position:relative;padding:0;column-gap:0;align-items:stretch;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);grid-template-columns:minmax(0,1fr) 6.6rem;grid-template-areas:"what much" "note state" "when state"}
.d-tickets .rows span{padding:0 16px}
.d-tickets .rows .what{padding-top:10px}
.d-tickets .rows .when{padding-bottom:10px}
.d-tickets .rows li::after{content:"";position:absolute;top:0;bottom:0;right:6.6rem;border-left:2px dashed var(--line)}
.d-tickets .rows .much{padding-top:10px;font-weight:var(--heavy)}
.d-tickets .act .body{background:none;border:0;padding:0}

.d-lines-to-write-on .field input{border:0;border-bottom:2px solid var(--ink);border-radius:0;background:none;padding:4px 0}
.d-lines-to-write-on .field input:focus{outline:0;border-bottom-color:var(--accent)}
.d-lines-to-write-on .second{border:0;padding:6px 4px;text-decoration:underline;text-underline-offset:.2em}
.d-lines-to-write-on .act .body{background:none;border:0;padding:0}

.d-notes-in-the-margin .parts{grid-template-columns:minmax(0,1fr)}
.d-notes-in-the-margin .rows li{grid-template-columns:8.4rem minmax(0,1fr) auto;grid-template-areas:"note what much" "when what much" "state what much"}
.d-notes-in-the-margin .state{text-align:left}
.d-notes-in-the-margin .what,.d-notes-in-the-margin .rows .much{align-self:start}
.d-notes-in-the-margin .title,.d-notes-in-the-margin .lead,.d-notes-in-the-margin .part h4,.d-notes-in-the-margin .sum{margin-left:calc(8.4rem + var(--gap))}
.d-notes-in-the-margin .act .body{background:none;border:0;padding:0;margin-left:calc(8.4rem + var(--gap))}
@container (min-width:520px){.d-notes-in-the-margin .field label{float:left;width:8.4rem;margin-left:calc(-8.4rem - var(--gap));line-height:42px}}
@container (max-width:519px){.d-notes-in-the-margin .title,.d-notes-in-the-margin .lead{margin-left:0}.d-notes-in-the-margin .rows li{grid-template-columns:5.6rem minmax(0,1fr) auto}.d-notes-in-the-margin .part h4,.d-notes-in-the-margin .sum,.d-notes-in-the-margin .act .body{margin-left:calc(5.6rem + var(--gap))}}
"""
