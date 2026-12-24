"""Pages whose rows are known, for the rule in `verification/rows.js` (test_rows.py).

`data-t="NAME"` marks what truly belongs to the row NAME, "?" what nobody could say, and `data-l` the heading it is
under. The rule never reads either. `SHAPES` are written by hand, each a way a real page is built; `RandomPage` makes more from a seed.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

# How much of the truth an answer holds, the worst first. "false": something is told that is not true. "refused": the row
# is not told. "partly": some of the row's own is not told. "open": all of it is, and something of another row is not.
GIVES = ("false", "refused", "partly", "open", "right")


@dataclass
class Shape:
    """One page, the heading and the names asked for.

    ``gives`` is the least that has to be given for each name, "open" or "right". A page where less is given says
    nothing about it: that is counted, and nobody should make it more by a guess.
    """

    what: str
    html: str
    under: str = ""
    names: list[str] = field(default_factory=list)
    gives: str = ""
    gone: list[str] = field(default_factory=list)  # no row there, and the page says so
    doubted: list[str] = field(default_factory=list)  # no row may be read, and the page does not say that there is none
    act: str | list[str] = ""  # what the steps of a check do to the page; every name is asked before each and after


def loan(name: str, amount: str, more: str = "", cls: str = "row", buttons: str = "<button>Edit</button>") -> str:
    return (
        f'<div class="{cls}" data-t="{name}"><div><p class="n">{name}</p><p class="m">Balance ${amount} | Rate 4%</p></div>'
        f"<div>{buttons}</div>{more}</div>"
    )


def li(name: str, *rest: str) -> str:
    return f'<li data-t="{name}"><span>{name}</span> {" ".join(rest)}</li>'


STOP = "<button>Stop</button>"
CAR, STU = loan("Car loan", "8,000"), loan("Student loan", "20,000")
SAVED = '<div class=card><div><h5>Saved loans</h5><span>2 total</span></div><div class=list>{}</div></div>'
FORM = '<label>Loan name <input value="{0}"></label><label>Loan amount <input value="8000"></label><button>Save</button><button>Cancel</button>'
A, B = "Atorvastatin 20 mg", "Bisoprolol 5 mg"

SHAPES: list[Shape] = [
    # -- the live faults
    Shape("div rows, the name and the button in different boxes (BurryAI)", SAVED.format(CAR + STU), "Saved loans", ["Car loan", "Student loan"], "right"),
    Shape("one item in two lists, asked under the first heading (HealthCare.Ai)",
          f"<section><h2>Today's medicines</h2><ul>{li(A, STOP)}{li(B, STOP)}</ul></section><section><h2>Current medicines</h2><ul><li><span>{A}</span><button>Delete</button></li><li><span>{B}</span><button>Delete</button></li></ul></section>",
          "Today's medicines", [A, B], "right"),
    Shape("one item in two lists, asked with no heading",
          f"<section><h2>Today's medicines</h2><ul>{li(A, STOP)}</ul></section><section><h2>Current medicines</h2><ul>{li(A, STOP)}</ul></section>", "", [A]),
    # -- rows
    Shape("<li> rows", f"<h2>Tasks</h2><ul>{li('Buy milk', STOP)}{li('Walk the dog', STOP, '<b>Starred</b>')}</ul>", "Tasks", ["Buy milk", "Walk the dog"]),
    Shape("table rows with a header row", '<h2>Members</h2><table><tr><th>Name</th><th>Role</th><th></th></tr>'
          + "".join(f'<tr data-t="{n}"><td>{n}</td><td>{r}</td><td><button>Remove</button></td></tr>' for n, r in (("Ann Lee", "Admin"), ("Bo Chan", "Viewer"))) + "</table>", "Members", ["Ann Lee", "Bo Chan"], "right"),
    Shape("rows by role, no <li>", '<h2>Members</h2><div role=list>' + "".join(f'<div role=listitem data-t="{n}"><i>{n}</i><a href="#">Open</a></div>' for n in ("Ann Lee", "Bo Chan")) + "</div>", "Members", ["Ann Lee", "Bo Chan"], "right"),
    Shape("cards with their own headings", "<h2>Team</h2><div class=grid>" + "".join(f'<div class=card data-t="{n}"><h3>{n}</h3><p>{t}</p><button>Message</button></div>' for n, t in (("Ann Lee", "Design"), ("Bo Chan", "Sales"))) + "</div>", "Team", ["Ann Lee", "Bo Chan"], "right"),
    Shape("cards that are one link each", "<h2>Projects</h2><div>" + "".join(f'<a class=card href="#{n}" data-t="{n}"><h3>{n}</h3><p>{t}</p></a>' for n, t in (("Apollo", "3 open tasks"), ("Gemini", "5 open tasks"))) + "</div>", "Projects", ["Apollo", "Gemini"], "right"),
    Shape("cards that are a <section> each", "<h2>Plans</h2>" + "".join(f'<section class=card data-t="{n}"><h3>{n}</h3><p>${p} a month</p><button>Choose</button></section>' for n, p in (("Free", 0), ("Pro", 20))), "Plans", ["Free", "Pro"], "right"),
    Shape("rows with nothing but a name and a number", "<h2>Scores</h2><div>" + "".join(f'<div class=r data-t="{n}"><span>{n}</span><span>{p}</span></div>' for n, p in (("Ann", 12), ("Bo", 9), ("Cy", 4))) + "</div>", "Scores", ["Ann", "Bo", "Cy"], "open"),
    Shape("a badge that only one row has", SAVED.format(loan("Car loan", "8,000", "<b>Running low</b>") + STU), "Saved loans", ["Car loan", "Student loan"], "right"),
    Shape("div rows in different states: other words, other buttons", "<h2>Doses</h2><div>"
          + '<div class=d data-t="Aspirin"><span>Aspirin</span><span>Taken</span><button>Undo</button></div><div class=d data-t="Ibuprofen"><span>Ibuprofen</span><button>Skip</button><button>Take now</button></div></div>', "Doses", ["Aspirin"], "open"),
    # The second is refused: "Aspirin", "Taken" and "Undo" could be the title of the rows below it.
    Shape("the row below one in another state", "<h2>Doses</h2><div><div class=d data-t='Aspirin'><span>Aspirin</span><span>Taken</span><button>Undo</button></div><div class=d data-t='Ibuprofen'><span>Ibuprofen</span><button>Skip</button><button>Take now</button></div></div>", "Doses", ["Ibuprofen"]),
    Shape("controls named after the row", SAVED.format("".join(loan(n, a, buttons=f"<button aria-label='Delete {n}'>x</button>") for n, a in (("Car loan", "1"), ("Student loan", "2")))), "Saved loans", ["Car loan", "Student loan"], "right"),
    Shape("wrappers with no box (display: contents)", "<h2>Saved</h2><div>" + "".join(f'<div style="display:contents"><div class=r data-t="{n}"><b>{n}</b><button>Edit</button></div></div>' for n in ("Car", "Boat")) + "</div>", "Saved", ["Car", "Boat"], "right"),
    # -- the name
    Shape("a name split over elements, beside a time", "<h2>Doses</h2><ul>" + "".join(f'<li data-t="{n} {d}"><span>08:00</span><span><span>{n}</span> <span>{d}</span></span>{STOP}</li>' for n, d in (("Atorvastatin", "20 mg"), ("Bisoprolol", "5 mg"))) + "</ul>", "Doses", [A, B], "right"),
    Shape("the name inside another row's name", SAVED.format(CAR + loan("Car loan B", "500")), "Saved loans", ["Car loan", "Car loan B"], "right"),
    Shape("only the longer name is left", SAVED.format(loan("Car loan B", "500") + STU), "Saved loans", ["Car loan B"], "right", doubted=["Car loan"]),
    Shape("two rows of one name", SAVED.format(CAR + CAR.replace("8,000", "9") + STU), "Saved loans", ["Car loan"]),
    Shape("another row mentions the name", f"<h2>Now</h2><ul>{li(A, STOP)}{li('Bisoprolol 5 mg, not with ' + A, STOP)}</ul>", "Now", [A], "right"),
    Shape("a list in every row offers the other names", "<h2>Loans</h2><div>" + "".join(f'<div class=r data-t="{n}"><b>{n}</b><select aria-label="Merge with"><option>Car loan</option><option>Student loan</option></select><button>Merge</button></div>' for n in ("Car loan", "Student loan")) + "</div>", "Loans", ["Car loan", "Student loan"], "right"),
    Shape("a toast that says the name in a sentence", SAVED.format(CAR + STU) + "<div class=toast><b>Car loan</b> updated</div>", "Saved loans", ["Car loan", "Student loan"], "right"),
    Shape("a status that says only the name", SAVED.format(CAR + STU) + "<div role=status><p>Car loan</p></div>", "Saved loans", ["Car loan", "Student loan"], "right"),
    Shape("a renamed item", SAVED.format(CAR + STU), "Saved loans", ["Car loan B", "Student loan"], "right", doubted=["Car loan"],
          act="const r=document.querySelector('[data-t=\"Car loan\"]'); r.dataset.t='Car loan B'; r.querySelector('p').textContent='Car loan B'"),
    Shape("no text says the name: an icon with a label", "<h2>Apps</h2><ul><li aria-label=Mail data-t=Mail><i>x</i><button>Open</button></li><li aria-label=Maps data-t=Maps><i>x</i><button>Open</button></li></ul>", "Apps", ["Mail", "Maps"], "right"),
    # the medicine app of #351: the label of a field is no name, and a button that says the name is the row's
    Shape("a field with its label and its own Save", "<h2>Now</h2><ul>" + "".join(f"<li data-t='{n}'><div><p>{n}</p><div><label><span>Tablets left</span><input type=number></label><button>Save</button></div></div><div><button>Mark stopped</button></div></li>" for n in ("Aspirin", "Bisoprolol")) + "</ul>", "Now", ["Aspirin", "Bisoprolol"], "right"),
    Shape("a state beside a button that says the name, in two pieces", "<h2>Today</h2><ul><li data-t='Aspirin 20 mg'><i>08:00</i><p><b>Aspirin</b> <i>20 mg</i></p><span><i>Taken</i><button aria-label='Undo Aspirin at 08:00'>Undo</button></span></li><li data-t='Zocor 5 mg'><i>08:00</i><p><b>Zocor</b> <i>5 mg</i></p><span><button aria-label='Skip Zocor at 08:00'>Skip</button></span></li></ul>", "Today", ["Aspirin 20 mg", "Zocor 5 mg"], "open"),
    # a short card is a row and no title of the next list, however large its heading is
    Shape("cards with a title as large as the heading over them", "<h3>Loans</h3><div>" + "".join(f"<div class=r data-t='{n}'><h3>{n}</h3><button>Edit</button></div>" for n in ("Car loan", "Boat loan", "Home loan", "Bike loan")) + "</div>", "Loans", ["Car loan", "Boat loan", "Home loan", "Bike loan"], "right"),
    # -- one row
    Shape("one <li>", f"<h2>Tasks</h2><ul>{li('Buy milk', STOP)}</ul>", "Tasks", ["Buy milk"], "right"),
    Shape("one div row, alone in its list", SAVED.format(CAR), "Saved loans", ["Car loan"]),
    Shape("one div row with a total and an 'Add' button in the same box", "<div><h2>Loans</h2><div>" + CAR + "<p class=t>Total $8,000</p><button>Add loan</button></div></div>", "Loans", ["Car loan"]),
    Shape("a new row was added", SAVED.format(CAR + STU), "Saved loans", ["Car loan", "Boat loan"], "right", act=f"document.querySelector('.list').insertAdjacentHTML('afterbegin', `{loan('Boat loan', '70')}`)"),
    Shape("the empty state", "<div class=card><h2>Loans</h2><p>No loans added yet. Add one above.</p></div>", "Loans", [], gone=["Car loan"]),
    # -- groups, lists in lists
    Shape("an <li> inside an <li>", '<h2>Shopping</h2><ul><li data-t="Groceries"><b>Groceries</b><ul><li data-t="Milk"><span>Milk</span><button>Got it</button></li><li data-t="Bread"><span>Bread</span><button>Got it</button></li></ul></li></ul>', "Shopping", ["Milk", "Bread"]),
    Shape("div rows in groups titled by plain text", "<h2>Shopping</h2><div>" + "".join(f"<div class=g><p class=gt>{g}</p><div>" + "".join(f'<div class=r data-t="{n}"><span>{n}</span><button>Got it</button></div>' for n in ns) + "</div></div>" for g, ns in (("Groceries", ("Milk", "Bread")), ("Hardware", ("Bolts", "Glue")))) + "</div>", "Shopping", ["Milk", "Bolts"]),
    Shape("columns of cards, each column with a heading", "<h1>Board</h1><div class=b>" + "".join(f"<div class=col><h2>{g}</h2>" + "".join(f'<div class=c data-t="{n}"><p>{n}</p><button>Move</button></div>' for n in ns) + "<button>Add card</button></div>" for g, ns in (("To do", ("Docs", "Tests")), ("Done", ("Logo", "Name")))) + "</div>", "To do", ["Docs", "Tests"], "open"),
    Shape("a column with one card and an 'Add card' button", "<h1>Board</h1><div class=b>" + "".join(f"<div class=col><h2>{g}</h2>" + "".join(f'<div class=c data-t="{n}"><p>{n}</p><button>Move</button></div>' for n in ns) + "<button>Add card</button></div>" for g, ns in (("To do", ("Docs",)), ("Done", ("Logo", "Name")))) + "</div>", "To do", ["Docs"], gone=["Logo"]),
    Shape("a row of labelled parts, all alike", "<h2>Loans</h2><div>" + "".join(f'<div class=r data-t="{n}"><div class=f><i>Name</i><b>{n}</b></div><div class=f><i>Balance</i><b>${a}</b></div><button>Edit</button></div>' for n, a in (("Car loan", 8), ("Boat loan", 9))) + "</div>", "Loans", ["Car loan", "Boat loan"], "right"),
    Shape("a row of parts that each have their own Edit", "<h2>Loans</h2><div>" + "".join(f'<div class=r data-t="{n}"><div class=f><i>Name</i><b>{n}</b><button>Edit</button><button>History</button></div><div class=f><i>Balance</i><b>${a}</b><button>Edit</button><button>History</button></div><button>Delete</button></div>' for n, a in (("Car loan", 8), ("Boat loan", 9))) + "</div>", "Loans", ["Car loan", "Boat loan"]),
    Shape("cells side by side, no element around a row (CSS grid)", "<h2>Loans</h2><div class=grid>" + "".join(f'<div data-t="{n}">{n}</div><div data-t="{n}">${a}</div><button data-t="{n}">Edit</button>' for n, a in (("Car loan", 8), ("Boat loan", 9))) + "</div>", "Loans", ["Car loan", "Boat loan"]),
    Shape("<dt> and <dd>, no element around a pair", '<h2>Loans</h2><dl><dt data-t="Car loan">Car loan</dt><dd data-t="Car loan">$8,000</dd><dt data-t="Boat loan">Boat loan</dt><dd data-t="Boat loan">$9,000</dd></dl>', "Loans", ["Car loan", "Boat loan"]),
    Shape("a table row with its details in the next row", '<h2>Loans</h2><table>' + "".join(f'<tr data-t="{n}"><td>{n}</td><td><button>Open</button></td></tr><tr data-t="{n}"><td colspan=2><button>Save</button></td></tr>' for n in ("Car loan", "Boat loan")) + "</table>", "Loans", ["Car loan"]),
    Shape("an <article> around the whole list", "<h2>Loans</h2><article><div>" + CAR + STU + "</div></article>", "Loans", ["Car loan", "Student loan"], "right"),
    # -- the heading
    Shape("lists and headings side by side", f"<main><h2>Current</h2><ul>{li(A, STOP)}</ul><h2>Stopped</h2><ul>{li(B, STOP)}</ul></main>", "Current", [A], "open"),
    Shape("a heading in a row with a filter, a line of description below", f"<div><div><h2>Current</h2><label><input type=checkbox> Show stopped</label></div><p>What you take now, and how much of it.</p><ul>{li(A, STOP)}{li(B, STOP)}</ul></div>", "Current", [A, B], "right"),
    Shape("the list is empty and not drawn, the next one is titled by plain text", f"<div><h2>Current</h2><div>Stopped</div><ul>{li(A, STOP)}</ul></div>", "Current", [], doubted=[A]),
    Shape("two lists in one card, the second titled by plain text", f"<div><h2>Current</h2><ul>{li(B, STOP)}</ul><div>Stopped</div><ul><li>{A} {STOP}</li></ul></div>", "Current", [B], "right", doubted=[A]),
    Shape("two headings beside each other over two lists", f"<div class=grid><h2>Current</h2><h2>Stopped</h2><ul><li>{A} {STOP}</li></ul><ul>{li(B, STOP)}</ul></div>", "Stopped", [], doubted=[A]),
    Shape("a row that titles a group in a table", f"<h2>Current</h2><table><tr><td colspan=2>Stopped</td></tr><tr><td>{A}</td><td>{STOP}</td></tr></table>", "Current", [], doubted=[A]),
    Shape("an <li> that titles a group", f"<h2>Current</h2><ul>{li(B, STOP)}<li>Stopped</li><li><span>{A}</span> {STOP}</li></ul>", "Current", [B], "right", doubted=[A]),
    Shape("the heading twice", f"<section><h2>Current</h2><ul>{li(A, STOP)}</ul></section><section><h2>Current</h2><ul><li>x</li></ul></section>", "Current", [], doubted=[A]),
    Shape("a number in the heading that changes", f"<h2>Current (2)</h2><ul>{li(A, STOP)}{li(B, STOP)}</ul>", "Current", [A, B], "right"),
    # -- what a step does to the page
    Shape("sorted anew", SAVED.format(CAR + STU), "Saved loans", ["Car loan", "Student loan"], "right", act="const l=document.querySelector('.list'); l.prepend(l.lastElementChild)"),
    Shape("the list is drawn anew", SAVED.format(CAR + STU), "Saved loans", ["Car loan", "Student loan"], "right", act="const l=document.querySelector('.list'); l.innerHTML=l.innerHTML"),
    Shape("a dialog opened over the list, its title is the name", SAVED.format(CAR + STU), "Saved loans", ["Car loan", "Student loan"], "right",
          act="document.body.insertAdjacentHTML('beforeend', '<div role=dialog><h2>Car loan</h2><label>Amount <input></label><button>Save</button></div>')"),
    Shape("the name also stands alone above the list ('Selected')", "<div><h2>Loans</h2><p>Selected: </p><p>Car loan</p><div class=list>" + CAR + STU + "</div></div>", "Loans", ["Car loan"]),
    # -- written to break the rule
    Shape("one item in two lists, flat, a heading over each", f"<main><h2>Current</h2><ul>{li(A, STOP)}{li(B, STOP)}</ul><h2>Stopped</h2><ul><li><span>{A}</span><button>Delete</button></li></ul></main>", "Current", [A, B], "right"),
    Shape("rows under a smaller heading of their own", f"<h2>Loans</h2><h3>Active</h3><ul>{li('Car loan', STOP)}{li('Boat loan', STOP)}</ul>", "Loans", [], doubted=["Car loan"]),
    Shape("rows in different states, in groups that are alike", "<h2>Shopping</h2><div>" + "".join(f'<div class=g><p class=gt>{g}</p><div class="r {n}" data-t="{n}"><span>{n}</span><button>Got it</button></div><div class="r {m}" data-t="{m}"><span>{m}</span><em>done</em><button>Undo</button></div></div>' for g, n, m in (("Groceries", "Milk", "Bread"), ("Hardware", "Bolts", "Glue"))) + "</div>", "Shopping", ["Milk", "Bread"]),
    Shape("the same, each group an <li>", "<h2>Shopping</h2><ul>" + "".join(f'<li><b>{g}</b><div class="r {n}" data-t="{n}"><span>{n}</span><button>Got it</button></div><div class="r {m}" data-t="{m}"><span>{m}</span><em>done</em><button>Undo</button></div></li>' for g, n, m in (("Groceries", "Milk", "Bread"), ("Hardware", "Bolts", "Glue"))) + "</ul>", "Shopping", ["Milk", "Bread"]),
    Shape("parts of a row that are alike, with no label", "<h2>Loans</h2><div>" + "".join(f'<div class=r data-t="{n}"><div class=f><b>{n}</b><button>Edit</button></div><div class=f><b>${a}</b><button>Edit</button></div><button>Delete</button></div>' for n, a in (("Car loan", 8), ("Boat loan", 9))) + "</div>", "Loans", ["Car loan", "Boat loan"]),
    Shape("parts of a row more alike than the rows are", "<h2>Loans</h2><div>" + "".join(f'<div class=r data-t="{n}"><div class=f><b>{n}</b><i>{s}</i><button>Edit</button></div><div class=f><b>${a}</b><i>{s}</i><button>Edit</button></div><button>Delete</button></div>' for n, a, s in (("Car loan", 8, "Late"), ("Boat loan", 9, "Paid"))) + "</div>", "Loans", ["Car loan", "Boat loan"]),
    Shape("cards in rows of two", "<h2>Team</h2>" + "".join("<div class=two>" + "".join(f'<div class=c data-t="{n}"><p>{n}</p><button>Message</button></div>' for n in ns) + "</div>" for ns in (("Ann", "Bo"), ("Cy", "Di"))), "Team", ["Ann", "Di"], "open"),
    Shape("a panel under a row, beside it and not in it", SAVED.format(CAR + STU), "Saved loans", ["Car loan"],
          act="document.querySelector('[data-t=\"Car loan\"]').insertAdjacentHTML('afterend', '<div class=panel data-t=\"Car loan\"><label>Amount <input></label><button>Save</button></div>')"),
    Shape("names in one column, buttons in another", '<h2>Loans</h2><div class=cols><div><p data-t="Car loan">Car loan</p><p data-t="Boat loan">Boat loan</p></div><div><button data-t="Car loan">Edit</button><button data-t="Boat loan">Edit</button></div></div>', "Loans", ["Car loan", "Boat loan"]),
    Shape("a name cell that spans two table rows", '<h2>Rota</h2><table><tr data-t="Ann"><td rowspan=2>Ann</td><td>Monday</td><td><button>Swap</button></td></tr><tr data-t="Ann"><td>Friday</td><td><button>Swap</button></td></tr><tr data-t="Bo"><td>Bo</td><td>Tuesday</td><td><button>Swap</button></td></tr></table>', "Rota", ["Ann"]),
    Shape("div cells of one kind: name, role, city", "<h2>Members</h2><div>" + "".join(f'<div class=r data-t="{n}"><div class=c>{n}</div><div class=c>{r}</div><div class=c>{c}</div><button>Remove</button></div>' for n, r, c in (("Ann Lee", "Admin", "Oslo"), ("Bo Chan", "Viewer", "Rome"))) + "</div>", "Members", ["Ann Lee", "Bo Chan"]),
    Shape("rows that are always fields", "<h2>Loans</h2><div>" + "".join(f'<div class=r data-t="{n}"><input aria-label=Name value="{n}"><input aria-label=Balance value={a}><button>Save</button></div>' for n, a in (("Car loan", 8), ("Boat loan", 9))) + "</div>", "Loans", [], doubted=["Car loan"]),
    Shape("the name twice in one row", "<h2>Loans</h2><ul>" + "".join(f'<li data-t="{n}"><span>{n}</span><button>Edit</button><small><b>{n}</b><i>since May</i></small></li>' for n in ("Car loan", "Boat loan")) + "</ul>", "Loans", ["Car loan"], "right"),
    Shape("a comment with a reply by the same person", '<h2>Comments</h2><ul><li><b>Ann</b><p>Hello</p><button>Like</button><ul><li><b>Ann</b><p>Again</p><button>Like</button></li></ul></li></ul>', "Comments", [], doubted=["Ann"]),
    Shape("an <li> that is a group of rows with no control", '<h2>Shopping</h2><ul><li><b>Groceries</b><div class=r data-t="Milk"><span>Milk</span><i>two litres</i></div><div class=r data-t="Bread"><span>Bread</span><i>sliced</i></div></li></ul>', "Shopping", ["Milk"]),
    Shape("a tooltip and a menu open outside the row", SAVED.format(CAR + STU), "Saved loans", ["Car loan"], "right",
          act="document.body.insertAdjacentHTML('beforeend', '<div role=menu><button>Rename</button></div><div role=tooltip>Car loan</div>')"),
    # -- found while the rule was built
    Shape("a toast in two pieces, not marked as one", "<div><h2>Loans</h2><div>" + CAR + STU + "</div><div class=toast><b>Van loan</b><span>was added</span></div></div>", "Loans", ["Car loan"], "right", doubted=["Van loan"]),
    Shape("the same, under a list that is empty now", "<div><div class=card><h2>Loans</h2><p>No loans yet</p></div><div class=toast><b>Van loan</b><span>was deleted</span></div></div>", "Loans", doubted=["Van loan"]),
    Shape("groups beside each other, right under the heading", "<section><h2>Shopping</h2>" + "".join(f"<div class=g><p>{g}</p><ul>{''.join(li(n, STOP) for n in ns)}</ul></div>" for g, ns in (("Groceries", ("Milk", "Bread")), ("Hardware", ("Bolts", "Glue")))) + "</section>", "Shopping", ["Milk", "Bolts"]),
    Shape("two lists of plain rows, the second titled by a text and a button", "<div><h2>Current</h2><div>" + CAR + STU + "</div><div><span>Stopped</span><button>Show all</button></div><div>" + loan("Van loan", "7") + loan("Sea loan", "9") + "</div></div>", "Current", ["Car loan"], "open", doubted=["Van loan"]),
    Shape("the only row is a name and the button of the list", "<section><h2>Loans</h2><div class=list><p data-t='Car loan'>Car loan</p><button>Add loan</button></div></section>", "Loans", ["Car loan"], "open"),
]


# -- random pages ----------------------------------------------------------------------------------

THINGS = ["Car loan", "Car loan B", "Boat loan", "Student loan", "Ann Lee", "Bo Chan", "Buy milk", "Walk the dog", "Report 1", "Report 10", "Paris trip", "Aspirin 20 mg", "Gym", "Rent"]
STATES = ["Active", "Late", "Paid", "Draft", "Running low", "Done"]
BUTTONS = ["Edit", "Delete", "Open", "Share", "Undo", "Got it", "Save"]
LABELS = ["Balance", "Status", "Owner", "Due", "Name", "City"]
HEADS = ["Current", "Stopped", "Saved loans", "Today", "Team"]
TITLES = ["Groceries", "Hardware", "This week", "Later", "Mine", "Shared"]


class RandomPage:
    """A page of one to three lists: each list by one template, each row in its own state, some in titled groups."""

    def __init__(self, seed: int) -> None:
        self.r = random.Random(seed)
        self.asks: list[tuple[str, str]] = []
        r = self.r
        flat = r.random() < 0.5
        box = r.choice(["section", "div", "div", "article"])
        level = r.choice([2, 2, 3])
        out = []
        for head in r.sample(HEADS, r.randint(1, 3)):
            if r.random() < 0.12:
                level = r.choice([2, 3, 4])
            shown = head + (f" ({r.randint(1, 9)})" if r.random() < 0.15 else "")
            title = f"<h{level}>{shown}</h{level}>"
            style = r.random()
            if style < 0.25:
                title = f"<div class=top>{title}<span>{r.randint(1, 9)} total</span></div>"
            elif style < 0.4:
                title = f"<div class=top>{title}<button>Add</button></div>"
            elif style < 0.5:
                title += "<p>What you have here now, and how much of it.</p>"
            body = title + self.list_(head)
            out.append(body if flat else f"<{box} class=card>{body}</{box}>")
        self.html = f"<main><h1>App</h1>{''.join(out)}</main>"
        if r.random() < 0.2:
            self.html += f"<div class=toast>{r.choice(THINGS)} was saved</div>"

    # one list: rows by one template, each in its own state, with or without groups
    def list_(self, head: str) -> str:
        r = self.r
        names = r.sample(THINGS, r.choice([1, 2, 2, 3, 3, 4, 5]))
        template = self.template()
        self.asks += [(name, head) for name in names]
        tag, wrap = template["tag"], {"li": "ul", "tr": "table"}.get(template["tag"], "div")
        rows = [self.row(template, name, head) for name in names]
        foot = ""
        if r.random() < 0.3 and tag != "tr":
            foot = r.choice(["<p>Total $1,200</p>", "<button>Add one</button>", "<p>Total $90</p><button>Add one</button>"])
            if tag == "li":
                return f"<ul>{''.join(rows)}</ul>{foot}"
        if r.random() < 0.25 and tag != "tr" and len(rows) > 1:
            cut, titles = r.randint(1, len(rows) - 1), r.sample(TITLES, 2)
            t, g = r.choice(["p", "b", "div", "span"]), ("li" if tag == "div" and r.random() < 0.3 else "div")
            groups = "".join(f"<{g} class=group><{t}>{title}</{t}>{('<ul>' + ''.join(part) + '</ul>') if tag == 'li' else ''.join(part)}</{g}>" for title, part in zip(titles, (rows[:cut], rows[cut:])))
            return f"<{'ul' if g == 'li' else 'div'}>{groups}</{'ul' if g == 'li' else 'div'}>"
        return f"<{wrap} class=list>{''.join(rows)}{foot if tag != 'li' else ''}</{wrap}>"

    def template(self) -> dict[str, Any]:
        r = self.r
        tag = r.choices(["div", "li", "tr", "a", "article"], [6, 3, 2, 0.5, 0.5])[0]
        kinds = ["amount", "state", "text", "pair", "button", "button", "button2", "named", "check", "field"]
        if tag == "a":
            kinds = ["amount", "state", "text"]
        parts = ["name", *r.choices(kinds, k=r.randint(1, 4))]
        if r.random() < 0.25:
            r.shuffle(parts)
        return {
            "tag": tag, "parts": parts, "name": r.choice(["p", "b", "span", "div", "h4", "span"]), "deep": r.random() < 0.4, "two": r.random() < 0.3,
            "cell": r.choice(["span", "div", "p"]), "split": r.random() < 0.2, "states": r.random() < 0.5, "buttons": r.sample(BUTTONS, 3), "labels": r.sample(LABELS, 3), "pairs": r.random() < 0.3,
        }

    def row(self, t: dict[str, Any], name: str, head: str) -> str:
        r = self.r
        cells = []
        for i, kind in enumerate(t["parts"]):
            c = t["cell"]
            if t["states"] and kind not in ("name", "amount") and r.random() < 0.3:
                continue  # this row is in another state
            swap = t["states"] and r.random() < 0.3
            if kind == "name":
                said = name
                if t["split"] and " " in name:
                    first, rest = name.split(" ", 1)
                    said = f"<span>{first}</span> <span>{rest}</span>"
                cell = f"<{t['name']} class=n>{said}</{t['name']}>"
                if t["pairs"]:
                    cell = f"<div class=f><i>Name</i>{cell}</div>"
            elif kind == "amount":
                cell = f"<{c} class=m>${r.randint(1, 99)},000</{c}>"
                if t["pairs"]:
                    cell = f"<div class=f><i>Balance</i>{cell}</div>"
            elif kind == "state":
                cell = f"<{c} class=s>{r.choice(STATES)}</{c}>"
                if t["pairs"]:
                    cell = f"<div class=f><i>Status</i>{cell}</div>"
            elif kind == "text":
                cell = f"<{c}>{r.choice(['Oslo', 'Rome', 'every day', 'since 1 May', 'with food'])}</{c}>"
            elif kind == "pair":
                cell = f"<div class=f><i>{t['labels'][i % 3]}</i><b>{r.choice(STATES)}</b></div>"
            elif kind == "button":
                cell = f"<button>{r.choice(BUTTONS) if swap else t['buttons'][0]}</button>"
            elif kind == "button2":
                cell = f"<div class=b><button>{t['buttons'][1]}</button><button>{t['buttons'][2]}</button></div>"
            elif kind == "named":
                cell = f"<button aria-label='Delete {name}'>x</button>"
            elif kind == "check":
                cell = f"<label><input type=checkbox> {r.choice(['Done', 'Seen'])}</label>"
            else:
                cell = f"<label>Left <input type=number value={r.randint(1, 9)}></label><button>Save</button>"
            cells.append(cell)
        mark = f'data-t="{name}" data-l="{head}"'
        if t["tag"] == "tr":
            return f"<tr {mark}>{''.join(f'<td>{c}</td>' for c in cells)}</tr>"
        if t["tag"] == "a":
            return f"<a href='#x' class=r {mark}>{''.join(cells)}</a>"
        if t["two"] and len(cells) > 2:
            cut = r.randint(1, len(cells) - 1) if t["states"] else 2
            cells = [f"<div class=half>{''.join(cells[:cut])}</div>", f"<div class=half>{''.join(cells[cut:])}</div>"]
        inside = "".join(cells)
        return f"<{t['tag']} class='r {r.choice(['', 'dim']) if t['states'] else ''}' {mark}>{f'<div class=in>{inside}</div>' if t['deep'] else inside}</{t['tag']}>"


# Asks the engine, for each name, of EVERY element with a text of its own and every control: is it in that row?
ASK_ALL = """([source, asks]) => {
  const engine = window.__rows || (window.__rows = eval(source));
  const said = (ask, [row, under, seen], root) => JSON.parse(engine.queryAll(root || document, JSON.stringify({ ask, row, under, seen }))[0].textContent);
  const hasText = (el) => Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.nodeValue.trim());
  const read = Array.from(document.body.querySelectorAll("*")).filter((el) => !el.matches("option") && el.checkVisibility() && (hasText(el) || el.matches("button,input,select")));
  return asks.map((ask) => {
    const answer = { ...said("resolve", ask), taken: [], denied: [], own: 0, outside: 0 };
    if (answer.state !== "one") return answer;
    for (const el of read) {
      const mark = el.closest("[data-t]"), { says } = said("holds", ask, el);
      if (mark && mark.dataset.t === "?") continue;
      const isOwn = !!mark && mark.dataset.t === ask[0] && [undefined, ask[1]].includes(mark.dataset.l);
      const isOfList = isOwn || (!!mark && [undefined, ask[1]].includes(mark.dataset.l));
      if (says === "untold" && isOfList) answer[isOwn ? "own" : "outside"]++;
      else if ((says === "yes") !== isOwn) answer[isOwn ? "denied" : "taken"].push(el.outerHTML.slice(0, 60));
    }
    return answer;
  });
}"""


# What an app may show in a row for a while, in place of what the row says. The row is there, and no text says so.
INSTEAD = ("<i class=wheel></i>", "<p>Could not load</p>", "<p>Are you sure?</p><button>Yes</button><button>No</button>")
PUT = """([[name, under], html]) => {
  const row = Array.from(document.querySelectorAll("[data-t]")).find((el) => el.dataset.t === name && el.dataset.l === under);
  row.innerHTML = row.matches("tr") ? `<td>${html}</td>` : html;
}"""


# What a step does to a row of a random page: [[name, heading], what].
CHANGES = ("delete", "last", "form", "bare form", "renamed")
CHANGE = """([[name, under], what]) => {
  const row = Array.from(document.querySelectorAll("[data-t]")).find((el) => el.dataset.t === name && el.dataset.l === under);
  const value = (row.textContent.match(/\\d[\\d,]*/) || ["80"])[0];
  const field = (label, value) => `<label>${label} <input value="${value}"></label>`;
  const form = (title) => `<div class=form>${title ? field("Title", title) : ""}${field("Amount", value)}<button>Save</button><button>Cancel</button></div>`;
  const show = (html) => { row.innerHTML = row.matches("tr") ? `<td>${html}</td>` : html; };
  if (what === "delete" || what === "next page") row.remove();
  if (what === "next page") { // the names beside it are others now, and begin as they did: "Report 1" is "Report 17"
    const lastIn = (el) => (el.lastElementChild ? lastIn(el.lastElementChild) : el);
    for (const n of document.querySelectorAll(`[data-l="${under}"] .n`)) lastIn(n).textContent += "7";
  }
  if (what === "last") row.parentElement.append(row);
  if (what === "form") show(form(name));
  if (what === "bare form") show(form(""));
  if (what === "renamed") show(form(`${name} B2`));
}"""


def gives(answer: dict[str, Any], is_there: bool | None = True) -> str:
    """One answer of `ASK_ALL` as a word of `GIVES`; `is_there` is None when a person could not say it from the page.

    ``taken`` is another's text or control read as the row's, ``denied`` the row's own said to be another's.
    """
    if answer["state"] == "missing":
        return "right" if is_there is False else "false"
    if answer["state"] != "one":
        return "refused"
    if not is_there or answer["taken"] or answer["denied"]:
        return "false"
    return "partly" if answer["own"] else "open" if answer["outside"] else "right"


# What the outline of a page offers as rows, "heading / name": a check is drafted from it. A title, a header line, a filter
# and a group are none, and a row that no name finds again has none.
SALE = "<div class=s><span class=a>{0}</span><div><p>{1}</p><p>{2}@mail.test</p></div><b>${3}</b></div>"
SALES = SALE.format("OM", "Olivia Martin", "olivia", "1,999") + SALE.format("JL", "Jackson Lee", "jackson", "39")
CARD = "<div class=card><b>{0}</b><div><i>Monthly</i><span>${1}</span></div><div><i>In total</i><span>${2}</span></div><button>Edit</button></div>"
MOVE = "<div class=card><p>{0}</p><button>Move</button></div>"
TASK = "<div class=t><i>{0}</i><button>Move</button></div>"
TIER = "<div class='tier {0}'>{1}<h3>{2}</h3><b>${3}</b><a href=#>Choose {2}</a></div>"
PINNED = "<div class=item><b>{0}</b><i>{1}</i><button>Pin</button></div>"
OUTLINES: dict[str, tuple[str, list[str]]] = {
    "a card without a heading, beside another": (f"<div class=card><div class=h><b>Total revenue</b></div><div>$45,231</div></div><div class=card><div class=h><b>Recent sales</b></div><div>{SALES}</div></div>", []),
    "initials before the name": (f"<h2>Sales</h2><div>{SALES}</div>", ["Sales / Olivia Martin", "Sales / Jackson Lee"]),
    "a header line of plain blocks": ("<h2>Invoice</h2><div><div class='row head'><span>Item</span><span>Qty</span><span>Amount</span></div>" + "".join(f"<div class=row><span>{n}</span><span>{q}</span><span>${a}</span></div>" for n, q, a in (("Web design", 1, 2400), ("Hosting", 12, 240))) + "</div>", ["Invoice / Web design", "Invoice / Hosting"]),
    "a header line that the table does not mark": ("<h2>Members</h2><table><tr><td>Name</td><td>Role</td></tr><tr><td>Ann</td><td>Admin</td></tr><tr><td>Bo</td><td>Member</td></tr></table>", []),
    "a header line that the table marks": ("<h2>Members</h2><table><tr><th>Name</th><th>Role</th></tr><tr><td>Ann</td><td>Admin</td></tr><tr><td>Bo</td><td>Member</td></tr></table>", ["Members / Ann", "Members / Bo"]),
    "items that share no word": ("<h2>Members</h2><ul><li><b>Ann</b><i>Admin</i></li><li><b>Bo</b><i>Member</i></li></ul>", ["Members / Ann", "Members / Bo"]),
    "a title in the list": (f"<div class=bar><b>Inbox</b></div><div class=list><div class=sub><b>Today</b></div>{PINNED.format('Brunch', 'Ali')}{PINNED.format('Picnic', 'Eva')}</div>", [" / Brunch", " / Picnic"]),
    "a title that is an item": ("<ul><li class=t>Most played songs</li>" + "".join(f"<li class=r><b>{a}</b><i>{s}</i><button>Play</button></li>" for a, s in (("Dio Lupa", "Remaining"), ("Ellie Beilish", "Fever"))) + "</ul>", [" / Dio Lupa", " / Ellie Beilish"]),
    "the columns of a board": ("<div class=board>" + "".join(f"<div class=col><h2>{c}</h2><div class=cards>{''.join(MOVE.format(n) for n in names)}</div></div>" for c, names in (("To do", ("Write tests", "Fix login")), ("Doing", ("Ship it", "Pay rent")), ("Done", ()))) + "</div>", ["To do / Write tests", "To do / Fix login", "Doing / Ship it", "Doing / Pay rent"]),
    "groups with a title that is no heading": ("<h2>Board</h2>" + "".join(f"<div class=c><b>{c}:</b>{TASK.format(a)}{TASK.format(b)}</div>" for c, a, b in (("To do", "Write tests", "Fix login"), ("Done", "Ship it", "Pay rent"))), []),
    "days with one thing each": ("<h2>Plan</h2>" + "".join(f"<div><p>Day {n}</p><div><b>{what}</b></div><button>Start</button></div>" for n, what in ((1, "Squats"), (2, "Bench"))), []),
    "a ribbon over the name of a card": ("<h2>Pricing</h2><div>" + TIER.format("", "", "Hobby", 0) + TIER.format("best", "<p>Most popular</p>", "Pro", 20) + TIER.format("", "", "Team", 60) + "</div>", ["Pricing / Hobby", "Pricing / ", "Pricing / Team"]),
    "cards with values and their labels": (f"<h2>Loans</h2><div>{CARD.format('Car loan', 200, '8,000')}{CARD.format('Boat loan', 90, '4,000')}</div>", ["Loans / Car loan", "Loans / Boat loan"]),
    # "Food" is not told: the list of links is before the first row, and another list may begin there.
    "links over the list": ("<h2>Money</h2><ul><li><a href=#>Food</a></li><li><a href=#>Rent</a></li></ul><div>" + "".join(f"<div class=row><b>{n}</b><i>${a}</i><button>Delete</button></div>" for n, a in (("Food", 200), ("Rent", 900))) + "</div>", ["Money / Rent"]),
    "a menu": ("<nav><ul><li><a href=#>Home</a></li><li><a href=#>Loans</a></li></ul></nav><h2>Loans</h2><ul>" + "".join(f"<li><b>{n}</b><button>Edit</button></li>" for n in ("Car loan", "Boat loan")) + "</ul>", ["Loans / Car loan", "Loans / Boat loan"]),
}
