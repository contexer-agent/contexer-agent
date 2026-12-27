"""What a diff names: the words, the ids and the classes of its own that a change adds.

An element that is named is held against the change, so a name every page has must name nothing.
"""

from __future__ import annotations

import time

import pytest

from contexer.look.change import Change
from contexer.look.models import Element

SECONDS = 10.0  # generous: these take two seconds at most here, and took minutes when they were quadratic


def _el(name: str = "", tag: str = "button", role: str = "", id: str = "", classes: str = "") -> Element:
    return Element(tag=tag, role=role or (tag if tag == "button" else ""), name=name, id=id, classes=classes.split())


def _added(*lines: str, path: str = "src/App.jsx", removed: tuple[str, ...] = (), context: tuple[str, ...] = ()) -> str:
    old, new = len(removed) + len(context), len(lines) + len(context)
    body = [*(f" {c}" for c in context), *(f"-{r}" for r in removed), *(f"+{a}" for a in lines)]
    return "\n".join([f"diff --git a/{path} b/{path}", f"--- a/{path}", f"+++ b/{path}", f"@@ -1,{old} +1,{new} @@", *body]) + "\n"


@pytest.mark.parametrize(
    ("element", "lines"),
    [
        (_el("Export notes"), ["<button>Export notes</button>"]),
        (_el("Export notes"), ["<button>", "  Export notes", "</button>"]),
        (_el("Export"), ["<button>Export</button>"]),
        (_el("3 notes left"), ["<span>{count} notes left</span>"]),
        (_el("Delete the note Milk"), ["<button>Delete the note ${title}</button>"]),
        (_el("Search notes"), ['<input placeholder="Search notes" />']),
        (_el("x", id="export-panel"), ['<div id="export-panel">']),
        (_el("x", id="export-panel"), ['<div data-testid="export-panel">']),
        (_el("", tag="div", classes="card export-box"), ['<div className="card export-box">']),
        (_el("", tag="div", classes="export-box"), [".export-box { color: #bbb }"]),
        # None of them says which element it is, with a variant in front or without, and all of them together do.
        (_el("", tag="div", classes="flex gap-4 p-4 mt-2"), ['<div className="flex gap-4 p-4 mt-2">']),
        (_el("", tag="div", classes="flex gap-4 p-4 md:flex-row"), ['<div className="flex gap-4 p-4 md:flex-row">']),
        (_el("", tag="div", classes="form-hint"), [".form-hint { color: #bbb }"]),  # defined here, so no framework's
        (_el("x", id="export"), [".wide, #export { color: #bbb }"]),
        (_el("x", id="export"), ["<div id=export>"]),
        (_el("x", id="exportPanel"), ["panel('exportPanel')"]),
        (_el("Save & close"), ["<b>Save &amp; close</b>"]),
        (_el("Don't save"), ["<button>Don&apos;t save</button>"]),
        (_el("Don't save"), ["<button>", "  Don&#39;t save", "</button>"]),
    ],
)
def test_the_change_names_an_element(element: Element, lines: list[str]) -> None:
    path = "src/app.css" if lines[0].startswith(".") else "src/App.jsx"
    assert Change(_added(*lines, path=path)).names(element)


@pytest.mark.parametrize(
    ("element", "diff"),
    [
        (_el("Export"), ""),
        (_el("Export"), _added("export const add = () => 1")),
        (_el("Export"), _added("<button>Export all of it</button>")),  # another button
        (_el("OK"), _added("<button>OK</button>")),  # under three characters
        (_el("Submit"), _added('<input type="Submit" value="Send">')),
        (_el("Export notes"), _added("<b>Import</b>", removed=("<button>Export notes</button>",))),
        (_el("Export notes"), _added("<b>Import</b>", context=("<button>Export notes</button>",))),
        (_el("Export notes"), _added("  <button>Export notes</button>", removed=("<button>Export notes</button>",))),  # only moved
        (_el("Export notes"), _added('"Export notes": 1', path="package-lock.json")),
        (_el("Export notes"), _added('t("Export notes")', path="dist/app.min.js")),
        (_el("Export notes"), _added("Export notes", path=".contexer/contracts/export.md")),
        (_el("Export notes"), _added("getByRole('button', {name: 'Export notes'})", path="tests/export.spec.ts")),
        (_el("", tag="div", classes="flex mt-4 text-sm"), _added('<div className="flex mt-4 text-sm">')),  # what every page is made of
        (_el("", tag="div", classes="note-row"), _added('<div className="note-row new">', context=('<div className="note-row">',))),
        (_el("", tag="div", classes="note"), _added("const note = notes[0]")),
        (_el("", tag="div"), _added("<div>")),
        (_el("Notes list", tag="h2"), _added("// Show the notes list here")),
        (_el("Notes list", tag="h2"), _added("/*", " * Show the notes list here", " */")),
        (_el("", tag="input", id="email"), _added('<input type="email" className="w-full" />')),
        (_el("", tag="input", id="email"), _added('<label htmlFor="email">')),
        (_el("", tag="input", id="email"), _added('<div id="email">', context=('<input id="email" />',))),  # it was there
        (_el("", tag="input", id="title"), _added("note['title']")),
        (_el("", tag="section", id="tasks"), _added('<a href="#tasks">Skip to the tasks</a>')),
        (_el("", tag="section", id="fade"), _added(".x { color: #fade; }", path="src/app.css")),
    ],
)
def test_the_change_does_not_name_an_element(element: Element, diff: str) -> None:
    assert not Change(diff).names(element)


def test_a_line_that_looks_like_a_header_is_read_as_a_line() -> None:
    """In a diff, an added "++ dist/x.md" is "+++ dist/x.md": taken for a header, it would put the rest in another file."""
    diff = _added("++ dist/readme.md", "<b>Export notes</b>", path="src/a.html")
    assert Change(diff).names(_el("Export notes"))
    removed = _added("<b>Export notes</b>", removed=("-- Export notes, and more",), path="src/a.html")
    assert not Change(removed).names(_el("", tag="div", classes="Export")) and Change(removed).names(_el("Export notes"))


@pytest.mark.parametrize("diff", ["not a diff", "@@", "+++ b/x.jsx\n+<b>Export notes</b>", "diff --git a/x b/x\nBinary files differ\n"])
def test_a_diff_that_cannot_be_read_names_nothing_and_raises_nothing(diff: str) -> None:
    assert not Change(diff).names(_el("Export notes"))


FRAMEWORK = (
    # Tailwind
    "inline-flex inline-block shrink-0 grow group peer tabular-nums pointer-events-none resize-none appearance-none accent-blue-600 dark prose "
    "drop-shadow-md basis-full isolate invisible contents caret-black indent-4 columns-2 touch-none scroll-mt-4 snap-x decoration-dotted "
    "underline-offset-4 me-2 "
    # Bootstrap
    "nav-link card-body card-title alert-danger list-group-item dropdown-item input-group modal-body lead close alert spinner-border badge-pill "
    "row hstack vstack page-link navbar-nav visually-hidden btn-primary text-muted "
    # others
    "v-btn el-button ant-btn ant-card-head MuiButton-root MuiCardContent-root chakra-button mantine-Button-root"
).split()


@pytest.mark.parametrize("name", FRAMEWORK)
def test_a_class_of_a_framework_names_nothing(name: str) -> None:
    """Half the pages have one: a new element with it says nothing about an old one."""
    element = _el("", tag="div", classes=name)
    assert not Change(_added(f'<div className="export-box {name}">')).names(element)
    assert not Change(_added(f".{name}:hover {{ color: #bbb }}", path="src/app.css")).names(element)


@pytest.mark.parametrize("name", ["scroll-area", "accent-panel", "group-list", "card-list", "alert-box", "nav-drawer", "start-button", "elbow"])
def test_a_class_that_only_begins_like_one_of_a_framework_is_the_apps_own(name: str) -> None:
    assert Change(_added(f'<div className="{name}">')).names(_el("", tag="div", classes=name))


def test_a_nameless_box_is_known_by_all_of_its_utility_classes_together() -> None:
    """How a Tailwind page writes its hero: no name, no id, no class of its own."""
    hero = "min-h-screen bg-gradient-to-br from-indigo-500 to-purple-600"
    element = _el("", tag="div", classes=hero)
    line = f'<div className="{hero}">'
    assert Change(_added(line)).names(element)
    assert not Change(_added(line, context=(line,))).names(element)  # there is an old one like it
    assert not Change(_added('<div className="min-h-screen bg-white from-indigo-500">')).names(element)
    assert not Change(_added('<div className="flex mt-4 text-sm">')).names(_el("", tag="div", classes="flex mt-4 text-sm"))  # many have these
    assert not Change(_added(line)).names(_el("Welcome", tag="div", classes=hero))  # its words are what it is known by


# a diff is as large as somebody makes it


HOSTILE_LINES = {
    "braces": "{" * 1_980,
    "dollar braces": "${" * 990,
    "a letter and a semicolon": "a" * 1_980 + ";",
    "prose and a semicolon": ("lorem ipsum dolor " * 110)[:1_980] + ";",
    "quotes": "'" * 1_980,
    "quotes of three kinds": "\"'`" * 660,
    "short texts in quotes": "'abc'" * 396,
    "quotes after a data attribute": ("data-" * 15 + "'ab'") * 25,
    "quotes after an event": ("on" + "x" * 70 + "'a'") * 26,
    "angle brackets": ">" * 1_980,
    "a text without an end": ">" + "a" * 1_980,
    "classes and a bracket": " " + ".a" * 980 + "(",
    "hashes": " #a" * 660,
    "entities": "&amp" * 495,
    "spaces": "a" + " " * 1_980 + "'b'",
}


@pytest.mark.parametrize("line", HOSTILE_LINES.values(), ids=HOSTILE_LINES)
@pytest.mark.parametrize("path", ["src/App.jsx", "src/app.css"])
def test_no_line_of_a_diff_costs_more_than_its_length(line: str, path: str) -> None:
    diff = _added(*(f"{line}{n}" for n in range(500)), path=path)  # 1 MB
    begun = time.process_time()
    assert not Change(diff).names(_el("Zebra crossing", id="zebra-panel", classes="zebra-x"))
    assert time.process_time() - begun < SECONDS


@pytest.mark.parametrize(
    "line",
    [
        "  const value{n} = await fetchThing(\"notes{n}\", {{ id: {n}, title: \"Some title {n}\" }}); // keep it {n}",
        "    <p className=\"text-sm text-gray-{n} item-{n}\">Hello there number {n} of the notes</p>",
    ],
)
def test_five_megabytes_of_ordinary_code_are_read_in_seconds(line: str) -> None:
    lines = [line.format(n=n) for n in range(5_000_000 // len(line))]
    names = [_el(f"Hello there number z{chr(97 + n % 26)}{chr(97 + n // 26 % 26)}", classes=f"zebra-{n}") for n in range(3_000)]
    begun = time.process_time()
    change = Change(_added(*lines))
    assert not any(map(change.names, names))
    assert time.process_time() - begun < SECONDS


def test_only_the_first_three_megabytes_of_what_is_added_are_read() -> None:
    line = "const a = 1 // " + "x" * 985
    early, late = _el("Export notes"), _el("Import notes")
    change = Change(_added("<b>Export notes</b>", *[line] * 3_100, "<b>Import notes</b>"))
    assert change.names(early) and not change.names(late)
