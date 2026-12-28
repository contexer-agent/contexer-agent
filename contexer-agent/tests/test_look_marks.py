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
const first = [
  { id: 1, text: "Drip runs out", urgent: true },
  { id: 2, text: "One list, sorted by what is urgent." , urgent: false },
];
const say = [
  { text: "One list for the ward, sorted by what is urgent" },
];

const read = () => load(KEY);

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


def one(was: str, now: str, ext: str = "tsx") -> list[str]:
    return [mark.says for mark in marks_gone(change({f"src/a.{ext}": was}, {f"src/a.{ext}": now}))]


@pytest.mark.parametrize(
    ("was", "says"),
    [
        ('<li className={msg.from === user.id ? "bg-indigo-600 text-white" : "bg-gray-100"}>{msg.text}{msg.from}{user.id}</li>', "msg.from"),
        ('<li className={cn("tab", { active: tab.id === at })}>{tab.name}{at}</li>', "tab.id"),
        ('<li class:active={tab.id === at}>{tab.name}{at}</li>', "tab.id"),
        ('<a className={item.current ? "bg-gray-900 text-white" : "text-gray-300"}>{item.name}</a>', "item.current"),
        ('<Badge variant={job.failed ? "destructive" : "secondary"}>{job.name}</Badge>', "job.failed"),
        ('li.classList.toggle("late", task.late);', "task.late"),
        ('if (task.late) {\n  li.classList.add("late");\n}', "task.late"),
        ('<li class="{% if not mail.read %}font-bold{% endif %}">{{ mail.subject }}</li>', "mail.read"),
        ("<li class=\"{{ 'late' if note.urgent else 'row' }}\">{{ note.text }}</li>", "note.urgent"),
        ('<li class="<% if (task.done) { %>done<% } %>"><%= task.text %></li>', "task.done"),
    ],
)
def test_more_ways_to_write_it(was: str, says: str) -> None:
    assert one(was, "<li>{user.id}{at}</li>") == [says]


# -- it is still told ----------------------------------------------------------------------------------------------


# What only changes a class beside it, or the class it chooses. Each was a false alarm of the first version.
@pytest.mark.parametrize(
    "was",
    [
        '<b onClick={go} className={t.late ? "bg-a" : ""}>x</b>',
        '<b onClick={() => go(t.id)} className={t.id === on ? "bg-a" : ""}>x</b>',
        '<b @click="go(t)" :class="{ late: t.late }" class="bg-a">x</b>',
        '<input onChange={() => turn(t)} checked={t.done} className={t.done ? "bg-a" : ""} />',
        '<li class="bg-a" :class="{ urgent: note.urgent }">x</li>',
        '<li className={cn("bg-a", { late: t.late })}>x</li>',
        '<li className={row({ urgent: note.urgent, className: "bg-a" })}>x</li>',
        '<li className={s.id <= at ? "bg-a" : ""}>x</li>',
        '<li className={item.stock < min ? "bg-a" : ""}>x</li>',
        '<li className={s.id <= 3 ? "bg-a" : ""}>x</li>',
        '<a className={here.startsWith(link.href) && link.on ? "bg-a" : ""}>x</a>',
        '<li className={m.from === user.id ? "bg-a" : ""}>x</li>',
        'li.classList.toggle("bg-a", task.late);',
    ],
)
def test_another_class_is_no_loss(was: str) -> None:
    assert one(was, was.replace("bg-a", "bg-b")) == []


HOT = '{ps.map((p) => <li className={p.hot ? "bg-a" : ""}>{p.name}</li>)}'
OPEN = 'const [at, setAt] = useState("a");\n{tabs.map((tab) => <button onClick={() => setAt(tab.id)} className={tab.id === at ? "bg-a" : ""}>{tab.name}</button>)}'


@pytest.mark.parametrize(
    ("was", "now"),
    [
        # taken apart where the item comes from
        (HOT, '{ps.map(({ name, hot }, i) => <li key={i}>{hot && "New"} {name}</li>)}'),
        (HOT, 'const Row = ({ name, hot }: Plan) => <li>{hot && "New"} {name}</li>;'),
        (HOT, 'const Row = ({ name, hot = false }: { name: string; hot?: boolean }) => <li>{hot && "New"} {name}</li>;'),
        (HOT, 'function Row({ plan: { name, hot } }: Props) {\n  return <li>{hot && "New"} {name}</li>;\n}'),
        (HOT, 'for (const { name, hot } of ps) out += `<li>${hot ? "New" : ""} ${name}</li>`;'),
        (HOT, "{#each ps as { name, hot }}<li>{hot ? 'New' : ''} {name}</li>{/each}"),
        (HOT, '<li v-for="{ name, hot } in ps">{{ hot ? "New" : "" }} {{ name }}</li>'),
        (HOT, '{ps.map((p) => { const hot = p.hot; return <li>{hot && "New"} {p.name}</li>; })}'),
        # a list of their own
        (HOT, "<h2>New</h2>{ps.filter((p) => p.hot).map(row)}<h2>All</h2>{ps.filter((p) => !p.hot).map(row)}"),
        (HOT, "const byKind = ps.reduce((all, p) => ({ ...all, [p.hot]: [...(all[p.hot] ?? []), p] }), {});"),
        ('<li className={t.status === "done" ? "bg-a" : ""}>x</li>', "{ts.filter((t) => t.status === column.id).map(row)}"),
        # the item is given to what may say it
        (HOT, "{ps.map((p) => { const tone = toneOf(p); return <li className={tone}>{p.name}</li>; })}"),
        (HOT, "li.className = rowClass(p);"),
        (HOT, "li.dataset.hot = p.hot;"),
        (HOT, "li.append(rows[i].hot, row(id).hot);"),
        (HOT, "{ps.map((p) => <li>{p['hot'] ? 'New' : ''} {p.name}</li>)}"),
        (HOT, "const [draft, setDraft] = useState({ hot: false });\n{ps.map((p) => <li>{p.hot && 'New'} {p.name}</li>)}"),
        (HOT, '<Row v-for="p in ps" :plan="p" />'),
        (HOT, "{#each ps as p}<Row {p} />{/each}"),
        (HOT, "ps.map((p) => row(p))"),
        # which one is open, asked in another way
        (OPEN, 'const [at, setAt] = useState("a");\nconst isOn = (id) => id === at;\n<button className={isOn(tab.id) ? "u" : ""}>x</button>'),
        (OPEN, 'const [at, setAt] = useState("a");\n<Tabs value={at} onChange={setAt} tabs={tabs} />'),
        (OPEN, 'const [open, setOpen] = useState("a");\n<button className={tab.id === open ? "u" : ""}>x</button>'),
        (OPEN, "{tabs.map((tab) => <details key={tab.id}><summary>{tab.name}</summary></details>)}"),
        (OPEN, 'const [at, setAt] = useState("a");\n<button aria-pressed={at === "a"}>A</button>'),
        # the word is there
        ('<b className={o.status === Status.Paid ? "bg-a" : "bg-c"}>{o.status}</b>', "<b>{o.status}</b>"),
        ("const Li = styled.li`color: ${(p) => (p.$late ? \"#f00\" : \"#000\")};`;", "const Li = styled.li`&[data-late] { color: red; }`;\n<Li data-late={t.late} />"),
    ],
)
def test_other_ways_to_tell_it(was: str, now: str) -> None:
    assert one(was, now) == []


def test_who_wrote_it_is_missed_also_when_the_reader_is_not_asked_for_any_more() -> None:
    """And which tab is open is not: the page may be built in a way that shows it by itself."""
    assert one('<li className={msg.from === me.id ? "bg-indigo-600" : "bg-gray-100"}>{msg.text}</li>', "<li>{msg.text}</li>") == ["msg.from"]
    assert one('<li className={msg.from === me ? "bg-indigo-600" : "bg-gray-100"}>{msg.text}</li>', "<li>{msg.text}</li>") == ["msg.from"]
    assert one(OPEN, "{tabs.map((tab) => <li key={tab.id}>{tab.name}</li>)}") == []


@pytest.mark.parametrize(
    "now",
    [
        "{ps.filter((p) => p.hot).length} new{ps.map((p) => <li>{p.name}</li>)}",  # how many there are, and not which
        "const shown = onlyHot ? ps.filter((p) => p.hot) : ps;\n{shown.map((p) => <li>{p.name}</li>)}",  # a switch of the page
        'if (kind === "hot") return ps.filter((p) => p.hot);\n{ps.map((p) => <li>{p.name}</li>)}',
        "{ps.map((p) => <li onClick={() => open(p)}>{p.name}</li>)}",
        "{ps.map((p) => <li onClick={() => post({ hot: !p.hot })} key={p.hot}>{p.name}</li>)}",
        "const add = () => setPs([...ps, { name, hot }]);\n{ps.map((p) => <li>{p.name}</li>)}",  # a form has a field of that name
        # a form of the page has a field of that name, or its address has
        "const [draft, setDraft] = useState({ hot: false });\n<input type='checkbox' checked={draft.hot} />\n{ps.map((p) => <li>{p.name}</li>)}",
        "const draft = reactive({ hot: false });\n<input v-model='draft.hot' /><li v-for='p in ps'>{{ p.name }}</li>",
        "<input name='hot' {% if request.args.hot %}checked{% endif %}><li>{{ p.name }}</li>",
        "{ps.map((p) => <li><a href={`/new?hot=${p.hot}`}>{p.name}</a></li>)}",
        "<li>{{ p.name }}</li>\n<style>\n.hot { color: red; }\nli.hot { color: red; }\n</style>",
        "const wanted = (p) => !onlyHot || p.hot;\n{ps.filter(wanted).map((p) => <li>{p.name}</li>)}",
        "{ps.reduce((n, p) => n + (p.hot ? 1 : 0), 0)} new{ps.map((p) => <li>{p.name}</li>)}",
        "li.onclick = () => pick(p.hot);\nli.textContent = p.name;",
        "const drop = (p) => setPs(ps.filter((one) => one !== p));\nconst turn = (p) => save(p);\n{ps.map((p) => <li>{p.name}</li>)}",
    ],
)
def test_what_nobody_sees_does_not_tell_it(now: str) -> None:
    assert one(HOT, now) == ["p.hot"]


@pytest.mark.parametrize(
    "now",
    [
        "{tabs.map((tab) => <button onClick={() => setAt(tab.id)}>{tab.name}</button>)}{panels[at]}",
        '{tabs.map((tab) => <button onClick={() => setAt(tab.id)}>{tab.name}</button>)}{at === "a" && <A />}',
        "{tabs.map((tab) => <button onClick={() => setAt(tab.id)}>{tab.name}</button>)}{rows.filter((row) => row.kind === at).map(line)}",
        "{tabs.map((tab) => <button key={tab.id} onClick={() => setAt(tab.id)}>{tab.name}</button>)}{tabs.find((tab) => tab.id === at).text}",
    ],
)
def test_which_tab_is_open_is_not_told_by_what_is_under_it(now: str) -> None:
    assert one(OPEN, f'const [at, setAt] = useState("a");\n{now}') == ["tab.id"]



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
        '<li className="row" title={note.urgent ? "Now" : "Later"}>{note.text}</li>',  # not the class, which ended before it
        '<li className={snapshot.isDragging ? "shadow-2xl" : "shadow"}>{note.text}</li>',  # what a hand is doing
        '<li style={{ background: theme.palette.mode === "dark" ? "#111827" : "#ffffff" }}>{note.text}</li>',
        '<li style={{ background: color.page, color: color.text }}>{note.text}</li>',  # a colour by its name, and no condition
        '<li :style="{ width: note.share, color: tones.muted }">{note.text}</li>',
        '<li sx={{ color: palette.muted }}>{note.text}</li>',
        '<th className={column.numeric ? "text-right" : "text-left"}>{note.text}</th>',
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


@pytest.mark.parametrize("hook", ["const look = useInView();", "const { look } = useLook(note);", "const look = reactive({ seen: false });"])
def test_what_a_hook_of_the_page_says_is_of_no_item(hook: str) -> None:
    row = '<section className={look.seen ? "opacity-100" : "opacity-0"}>x</section>'
    assert one(f"{hook}\n{row}", f"{hook}\n<section>x</section>") == []
    assert one(f"const look = looks[i];\n{row}", "<section>x</section>") == ["look.seen"]


def test_nothing_changed_nothing_gone() -> None:
    assert marks_gone("") == []


# -- somebody else wrote it ----------------------------------------------------------------------------------------


def seconds(diff: str, enough: float) -> float:
    """What it takes to read the change. A busy machine makes it look like more now and then: the best of three, when it has to be."""
    best = float("inf")
    for _ in range(3):
        began = time.process_time()
        marks_gone(diff)
        best = min(best, time.process_time() - began)
        if best < enough:
            break
    return best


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
        "-a" * 990,
        "a.b?.c.d" * 240,
        "{ " * 990,
        "onClick={" * 220,
    ],
    ids=range(15),
)
def test_a_change_that_wants_to_take_long_does_not(line: str) -> None:
    many = "\n".join([line] * 800)
    diff = change({"src/a.jsx": f"{EDGE}\n{many}"}, {"src/a.jsx": "\n".join([line[1:]] * 800)})
    assert seconds(diff, 5) < 5  # one, and 8 before there was a limit to what is read


@pytest.mark.parametrize("size", [300_000, 1_500_000, 6_000_000])
def test_many_marks_beside_much_code_are_read_in_a_moment(size: int) -> None:
    """Every one of them was looked for in all of the code, one after the other: over a minute."""
    marks = "\n".join(f'<li className={{note.is{n} ? "bg-a" : ""}}>x</li>' for n in range(500))
    code = "\n".join(f"const more{n} = note.text + is{n % 500} + (note, 1);" for n in range(size // 45))
    diff = change({"src/a.jsx": marks, **{f"src/{n}.jsx": f"a\n{marks}" for n in range(6)}}, {"src/a.jsx": "x", "src/b.jsx": code})
    assert seconds(diff, 8) < 8  # two
    assert len(marks_gone(diff)) in (0, 5)


def test_many_files_with_a_few_marks_each_are_read_in_a_moment_too() -> None:
    """The conditions were counted for each file, and every one of them was looked for in all files."""
    marks = "\n".join(f'<li className={{note.is{n} ? "bg-a" : ""}}>{{note.is{n}}}</li>' for n in range(25))
    plain = "\n".join(f"<li>{{note.is{n}}}</li>" for n in range(25))
    diff = change({f"src/{n}.jsx": marks for n in range(900)}, {f"src/{n}.jsx": plain for n in range(900)})
    assert marks_gone(diff) == []
    assert seconds(diff, 8) < 8  # one, and a minute


def test_what_is_kept_of_the_code_has_an_end() -> None:
    long = "n" * 300
    [mark] = rows(f'<li className={{{long}.urgent ? "{"x-" * 200}" : ""}}>{{note.text}}</li>', PLAIN)
    assert len(mark.says) <= 80 and all(len(one) <= 80 for one in mark.chose)
