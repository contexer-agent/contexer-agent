"""What told one item of a list from another in the code, and does not any more (``look/marks.py``).

Seen live: a list of notes had a coloured edge on the urgent ones. The new look took the edge, and with it the only thing that
said which notes are urgent. The texts were all there, the checks passed, and the run said "Succeeded".
"""

from __future__ import annotations

import difflib
import time

import pytest

from contexer.look.marks import Mark, marks_gone

LIST = """\
const KEY = "notes";
const first = [{ id: 1, text: "Drip runs out", urgent: true }];

export default function Notes({ here }) {
  const [notes, setNotes] = useState(first);
  const [onlyUrgent, setOnlyUrgent] = useState(false);
  const shown = notes
    .filter((note) =>
      !onlyUrgent || note.urgent
    )
    .sort((a, b) => b.urgent - a.urgent);
  const turn = (note) => setNotes(notes.map((one) => (one === note ? { ...note, urgent: !note.urgent } : one)));
  const send = (note) => post({ text: note.text, urgent: note.urgent });
  return (
    <ul>
      {shown.map((note) => (
ROW
      ))}
    </ul>
  );
}
"""
PLAIN = '        <li key={note.id} className="row"><a href={note.href}>{note.text}</a></li>'
EDGE = '        <li key={note.id} className={`row ${note.urgent ? "border-purple-500" : "border-slate-200"}`}>{note.text}</li>'


def change(before: dict[str, str], after: dict[str, str]) -> str:
    """The change as git gives it, each file with all of its lines."""
    said: list[str] = []
    for path in sorted({*before, *after}):
        was, now = before.get(path, "").splitlines(), after.get(path, "").splitlines()
        if was != now:
            said += [f"diff --git a/{path} b/{path}", *(["deleted file mode 100644"] if path not in after else [])]
            said += difflib.unified_diff(was, now, f"a/{path}", f"b/{path}" if path in after else "/dev/null", n=100_000, lineterm="")
    return "\n".join(said) + "\n"


def rows(was: str, now: str, path: str = "src/Notes.jsx", **more: str) -> list[Mark]:
    others = {f"src/{name}.jsx": text for name, text in more.items()}
    return marks_gone(change({path: LIST.replace("ROW", was)}, {path: LIST.replace("ROW", now), **others}))


# -- it is gone ----------------------------------------------------------------------------------------------------


def test_the_edge_that_said_which_notes_are_urgent_is_gone() -> None:
    [mark] = rows(EDGE, PLAIN)
    assert (mark.file, mark.says) == ("src/Notes.jsx", "note.urgent")
    assert mark.chose == ("border-purple-500", "border-slate-200")


@pytest.mark.parametrize(
    ("was", "says"),
    [
        ('<li\n className={\n  note.urgent\n   ? "border-purple-500"\n   : "border-slate-200"\n }\n>{note.text}</li>', "note.urgent"),  # as Prettier writes it
        ('<li className={cn("row", note.urgent && "border-l-4")}>{note.text}</li>', "note.urgent"),
        ('<li className={clsx("row", { "border-l-4": note.urgent, wide: true })}>{note.text}</li>', "note.urgent"),
        ('<li style={{ borderColor: note.urgent ? "#a855f7" : "#e2e8f0" }}>{note.text}</li>', "note.urgent"),
        ('<li className={note?.urgent ? "late" : ""}>{note.text}</li>', "note.urgent"),
        ('<li className={note.status === "late" ? "text-red-600" : ""}>{note.text}</li>', "note.status"),
        ('<li className={here === note.href ? "text-indigo-600" : "text-slate-500"}>{note.text}</li>', "note.href"),  # which one is open
        ('<li className={note.href === here ? "text-indigo-600" : "text-slate-500"}>{note.text}</li>', "note.href"),
        ('<li :class="{ urgent: note.urgent }">{{ note.text }}</li>', "note.urgent"),
        ("<li :class=\"note.urgent ? 'late' : ''\">{{ note.text }}</li>", "note.urgent"),
        ("<li class:late={note.urgent}>{note.text}</li>", "note.urgent"),
        ('<li class="row {% if note.urgent %}late{% endif %}">{{ note.text }}</li>', "note.urgent"),
        ('`<li class="row ${note.urgent ? "urgent" : ""}">${note.text}</li>`', "note.urgent"),
    ],
)
def test_every_way_to_write_it_is_read(was: str, says: str) -> None:
    assert [mark.says for mark in rows(was, PLAIN)] == [says]


def test_two_marks_of_a_row_are_two_and_the_same_one_twice_is_one() -> None:
    both = EDGE + '\n<b className={note.urgent ? "text-red-600" : ""}>!</b><i className={note.done ? "line-through" : ""}>x</i>'
    assert [mark.says for mark in rows(both, PLAIN)] == ["note.urgent", "note.done"]


def test_a_row_whose_file_was_deleted_lost_it_too() -> None:
    row = 'export const Row = ({ note }) => <li className={note.urgent ? "border-purple-500" : ""}>{note.text}</li>;\n'
    plain = 'export const Line = ({ note }) => <li className="line">{note.text}</li>;\n'
    [mark] = marks_gone(change({"src/Row.jsx": row}, {"src/Line.jsx": plain}))
    assert (mark.file, mark.says) == ("src/Row.jsx", "note.urgent")


# -- it is still told ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "now",
    [
        '<li className={note.urgent ? "font-bold" : "font-normal"}>{note.text}</li>',
        "<li>{note.urgent && <strong>Urgent</strong>} {note.text}</li>",
        '<li className="row" data-urgent={note.urgent}>{note.text}</li>',
        '<li className={edgeOf(note)}>{note.text}</li>',  # a function may read it
        '<li className="row"><Mark note={note} />{note.text}</li>',  # and so may another component
        '<li className="row"><Mark {...note} /></li>',
        '<li className="row">{badge(note.urgent)}{note.text}</li>',
    ],
)
def test_a_row_that_tells_it_in_another_way_has_lost_nothing(now: str) -> None:
    assert rows(EDGE, now) == []


def test_a_loop_that_calls_its_item_something_else_or_takes_it_apart_tells_it_too() -> None:
    renamed = LIST.replace("shown.map((note)", "shown.map((n)").replace("ROW", '<li className={n.urgent ? "due" : ""}>{n.text}</li>')
    apart = LIST.replace("shown.map((note)", "shown.map(({ text, urgent })").replace("ROW", '<li className={urgent ? "due" : ""}>{text}</li>')
    for now in (renamed, apart):
        assert marks_gone(change({"src/Notes.jsx": LIST.replace("ROW", EDGE)}, {"src/Notes.jsx": now})) == []


def test_a_row_that_moved_to_a_file_of_its_own_took_it_along() -> None:
    row = 'export const Row = ({ note }) => <li className={note.urgent ? "due" : ""}>{note.text}</li>;\n'
    assert rows(EDGE, "        <Row key={note.id} note={note} />", Row=row) == []


def test_what_is_told_on_one_line_after_a_filter_is_told() -> None:
    assert rows(EDGE, '{notes.filter((n) => n.urgent).map((n) => <li className={n.urgent ? "due" : ""}>{n.text}</li>)}') == []


def test_a_line_that_only_moved_is_no_change() -> None:
    assert rows(EDGE, f"<div>\n  {EDGE}\n</div>") == []


# -- it was none ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "was",
    [
        '<li className={i % 2 ? "bg-indigo-50" : "bg-white"}>{note.text}</li>',  # stripes are decoration
        '<li className={note.id % 2 ? "bg-indigo-50" : "bg-white"}>{note.text}</li>',
        '<li className={open ? "shadow-lg" : ""}>{note.text}</li>',  # of the page, and not of an item
        '<nav className={state.scrolled ? "bg-white/80 backdrop-blur" : ""}>{note.text}</nav>',
        '<nav className={menu.open ? "bg-white/80 backdrop-blur" : ""}>{note.text}</nav>',
        '<ul className={notes.length ? "grid" : "hidden"}>{note.text}</ul>',
        '<li className={styles.row}>{note.text}</li>',
        '<li>{note.text} {note.urgent ? "Now" : "Later"}</li>',  # a text, and those are compared on the page
        '<li onClick={() => note.urgent && turn(note)}>{note.text}</li>',
        '<li className={note.wide ? "md:col-span-2" : "w-full"}>{note.text}</li>',  # where it stands, and not what it is
        '<li className={cn("row", note.odd && "translate-y-4 rotate-1")}>{note.text}</li>',
        '<li className="row">{note.tag === "x" && render()}{note.text}</li>',
    ],
)
def test_what_told_no_item_from_another_is_not_missed(was: str) -> None:
    assert rows(was, PLAIN) == []


@pytest.mark.parametrize("path", ["tests/Notes.test.jsx", "dist/app.js", "docs/notes.md", "package-lock.json", "api/notes.py", "main.go"])
def test_only_the_app_s_own_source_is_read(path: str) -> None:
    assert rows(EDGE, PLAIN, path) == []


def test_a_class_of_python_and_its_type_hints_are_no_marks() -> None:
    was = 'class Notes:\n    def at(self, here: pytest.MonkeyPatch, there: str) -> None: ...\n    work: self.work = None\n'
    assert marks_gone(change({"api/notes.py": was}, {})) == marks_gone(change({"api/notes.py": was}, {"api/notes.py": "x = 1\n"})) == []


def test_a_deleted_test_is_not_the_app_s_own_source_either() -> None:
    assert marks_gone(change({"tests/Notes.test.jsx": EDGE}, {})) == []


def test_nothing_changed_nothing_gone() -> None:
    assert marks_gone("") == []


# -- somebody else wrote it ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "a.b" + " " * 1_900,
        "a.b." * 450,
        "className={" * 180,
        "a.b === c " * 180,
        "{% if a.b " * 180,
        'x: a.b, "y": a.b, ' * 100,
        '`${a.b ? "' * 180,
        "{ urgent, " * 170,
        "urgent " * 270,
        "note.urgent && f(note), " * 80,
        "notes.filter((" * 130,
    ],
    ids=range(11),
)
def test_a_change_that_wants_to_take_long_does_not(line: str) -> None:
    many = "\n".join([line] * 800)
    diff = change({"src/a.jsx": f"{EDGE}\n{many}"}, {"src/a.jsx": "\n".join([line[1:]] * 800)})
    began = time.process_time()  # of this process alone: the machine may be busy with others
    marks_gone(diff)
    assert time.process_time() - began < 6  # half a second, and 8 before there was a limit to what is read


def test_what_is_kept_of_the_code_has_an_end() -> None:
    long = "n" * 300
    [mark] = rows(f'<li className={{{long}.urgent ? "{"x-" * 200}" : ""}}>{{note.text}}</li>', PLAIN)
    assert len(mark.says) <= 80 and all(len(one) <= 80 for one in mark.chose)
