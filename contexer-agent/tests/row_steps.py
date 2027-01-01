"""What a step of a check does to a list whose rows were asked before it, for the rule in `verification/rows.js`.

A check asks for its row, acts, and asks again with what it was told the first time (`RowName.after`). The marks are
those of `row_pages.py`: `data-t` is the truth, "?" what a person could not say, and the rule reads neither.
"""

from __future__ import annotations

from typing import Any

from tests.row_attacks import CAR, FIRST, LIST, STU, TABLE, each
from tests.row_pages import FORM, Shape

ADD = "<button>Add loan</button>"
BARE = "<label>Balance <input value=8000></label><button>Save</button>"  # the car loan's, and it says no name
BOAT = STU.replace("Student", "Boat").replace("20,000", "3,000")
ONE = f"<h2>Saved loans</h2><div class=list>{CAR}</div>"
TWO = f"<h2>Saved loans</h2><div class=list>{CAR}{STU}</div>{ADD}"
THREE = TWO.replace(STU, STU + BOAT)
SHIFTED = "const [a,b,c]=document.querySelectorAll('.row'); for (const [x,y] of [[a,b],[b,c]]) { x.dataset.t=y.dataset.t; x.innerHTML=y.innerHTML; } c.remove()"


def lines(*names: str) -> str:
    return "".join(f"<tr class=row data-t='{n}'><td>{n}</td><td>$5</td><td><button>Edit</button></td></tr>" for n in names)


def turn(*names: str) -> str:
    return f"document.querySelector('tbody').innerHTML = `{lines(*names)}`"


PAGED = f"<h2>Saved loans</h2><table>{lines('Car loan', 'Student loan', 'Boat loan')}</table><button>Previous</button><button>Next</button>"

# A name in pieces, drawn alike or not, or right in the row. All of these names begin with the same piece.
HALF = "<p>Report <b>{0}</b></p>"
PIECES = ("<p><b>Report</b> <b>{0}</b></p>", "<p><b>Report</b> <i>{0}</i></p>", "<b>Report</b> <b>{0}</b>", HALF)
SECOND = "document.querySelectorAll('.row')[1]"
MEMBERS = "<h2>Members</h2><div class=list>" + "".join(f"<div class=row data-t={n}><span>{n}</span><i>{r}</i><button>Remove</button></div>" for n, r in (("Grace", "Admin"), ("Hugo", "Member"))) + "</div>"
CART = "<h2>Cart</h2><div class=list>" + "".join(f"<div class=row data-t={n}><span>{n}</span><i>{q}</i><button>Remove</button></div>" for n, q in (("Pen", 2), ("Ink", 1))) + "</div>"


def reports(name: str, *numbers: int) -> str:
    return "".join(f"<div class=row data-t='Report {n}'>{name.format(n)}<i>$5</i><button>Edit</button></div>" for n in numbers)


def pieces(what: str, act: str, **marks: Any) -> list[Shape]:
    """One step on a list of three such reports, for each way to draw their names; it always asks for "Report 2"."""
    page = "<h2>Loans</h2><div class=list>{}</div><button>Next</button>"
    return [Shape(f"{what}, a name in pieces: {n}", page.format(reports(n, 1, 2, 3)), "Loans", act=act.replace("OTHERS", reports(n, 4, 5)), **marks) for n in PIECES]


# The other rows are all there and nothing else is: that is what tells that a row is gone.
DELETED: list[Shape] = [
    Shape("a delete, and a button to add behind the list", TWO, "Saved loans", gone=["Car loan"], gives="open", act=FIRST + ".remove()"),
    Shape("a delete in a table with pages", PAGED, "Saved loans", ["Student loan", "Boat loan"], "open", gone=["Car loan"], act=FIRST + ".remove()"),
    Shape("a delete, and the list is drawn anew", THREE, "Saved loans", ["Student loan", "Boat loan"], "open", gone=["Car loan"], act=FIRST + ".remove(); const l=document.querySelector('.list'); l.innerHTML=l.innerHTML"),
    Shape("a delete, keys by position", THREE, "Saved loans", ["Student loan", "Boat loan"], "open", gone=["Car loan"], act=SHIFTED),
    Shape("a delete, and the list has a line to add one", "<h2>Tasks</h2><ul><li>Buy milk <button>Delete</button></li><li>Walk the dog <button>Delete</button></li><li><input placeholder=New><button>Add</button></li></ul>", "Tasks", gone=["Buy milk"], gives="open", act="document.querySelector('li').remove()"),
    Shape("a delete of a row with a field in each", "<h2>Limits</h2>" + "".join(f"<div class=row data-t={n}><p>{n}</p><input value={v}><button>Save</button></div>" for n, v in (("Food", 3), ("Rent", 9), ("Fun", 1))), "Limits", ["Food", "Rent"], "open", gone=["Fun"], act="document.querySelectorAll('.row')[2].remove()"),
    Shape("a delete from the open form", THREE, "Saved loans", ["Student loan", "Boat loan"], "open", gone=["Car loan"], act=[FIRST + f".innerHTML='{BARE}'", FIRST + ".remove()"]),
    *pieces("a delete", f"{SECOND}.remove()", gone=["Report 2"], gives="right"),
]

# It is not in sight, and that it is gone would be a guess.
NOT_SURE: list[Shape] = [
    Shape("the only row is deleted", ONE, "Saved loans", doubted=["Car loan"], act="document.querySelector('.list').innerHTML='<p>No loans yet</p>'"),
    Shape("the only row, and an error", ONE, "Saved loans", doubted=["Car loan"], act="document.querySelector('.list').innerHTML='<p>Could not load</p>'"),
    Shape("the next page of the table", PAGED, "Saved loans", ["Home loan"], doubted=["Car loan"], act=turn("Home loan", "Bike loan")),
    Shape("a sort sends the row to the next page", PAGED, "Saved loans", ["Student loan"], doubted=["Car loan"], act=turn("Home loan", "Student loan", "Boat loan")),
    Shape("the last row goes to the next page, and another comes in its place", PAGED, "Saved loans", ["Car loan"], doubted=["Boat loan"], act=turn("Car loan", "Student loan", "Home loan")),
    Shape("a list that loads more at its end shows others", LIST, "Saved loans", doubted=["Car loan"], act="document.querySelector('.list').innerHTML=`" + CAR.replace("Car", "Home") + CAR.replace("Car", "Bike") + "`"),
    Shape("a wrong app: two rows are gone", THREE, "Saved loans", ["Boat loan"], doubted=["Car loan"], act="document.querySelectorAll('.row')[1].remove(); " + FIRST + ".remove()"),
    # The other rows are all there, and a control beside the list is not as it was: the row is not drawn now.
    Shape("'Show less' was pressed", f"{LIST}<button id=m>Show less</button>", "Saved loans", ["Car loan"], doubted=["Student loan"], act=f"{SECOND}.remove(); document.querySelector('#m').textContent='Show 1 more'"),
    Shape("two rows on a page and not three", f"{THREE}<label>Rows on a page <select><option>2</option><option selected>3</option></select></label>", "Saved loans", ["Car loan"], doubted=["Boat loan"], act="document.querySelectorAll('.row')[2].remove(); document.querySelector('select').selectedIndex=0"),
    Shape("the same, and only 'Next' can be pressed now", f"{THREE}<button id=n disabled>Next</button>", "Saved loans", ["Car loan"], doubted=["Boat loan"], act="document.querySelectorAll('.row')[2].remove(); document.querySelector('#n').disabled=false"),
    Shape("bare names, and 'Next' in the same box can be pressed now", "<h2>Loans</h2><div><p data-t='Car loan'>Car loan</p><p data-t='Boat loan'>Boat loan</p><p>Home loan</p><button disabled>Next</button></div>", "Loans", ["Car loan"], doubted=["Boat loan"], act="document.querySelectorAll('p')[1].remove(); document.querySelector('button').disabled=false"),
    Shape("a word is typed in the filter over the list", THREE.replace("<div class=list>", "<input placeholder=Filter><div class=list>"), "Saved loans", ["Student loan"], doubted=["Car loan"], act=FIRST + ".remove(); document.querySelector('input').value='o'"),
    Shape("another filter is set, and only its look says so (TodoMVC)", f"<section>{LIST}<footer><a href=# class=on>All</a><a href=#>Open</a></footer></section>", "Saved loans", ["Student loan"], doubted=["Car loan"], act=FIRST + ".remove(); const [a,b]=document.querySelectorAll('a'); a.className=''; b.className='on'"),
    Shape("the row is given a new name", LIST, "Saved loans", ["Auto loan"], doubted=["Car loan"], act=FIRST + ".dataset.t='Auto loan'; " + FIRST + ".firstElementChild.textContent='Auto loan'"),
    Shape("an error in place of the row, drawn like a row", "<h2>Loans</h2>" + each("<div class=row><p>N</p><button>Edit</button></div>"), "Loans", doubted=["Car loan"], act=FIRST + ".innerHTML = '<p>Could not load</p><button>Edit</button>'"),
    Shape("Undo in place of the row", LIST, "Saved loans", doubted=["Car loan"], act=FIRST + ".innerHTML='<p>Deleted.</p><button>Undo</button>'"),
    Shape("a question in place of the row", TWO, "Saved loans", doubted=["Car loan"], act=FIRST + ".innerHTML='<p>Are you sure?</p><button>Yes</button><button>No</button>'"),
    Shape("a wheel in place of the row", THREE, "Saved loans", ["Student loan"], doubted=["Car loan"], act=FIRST + ".outerHTML='<span class=wheel><svg></svg></span>'"),
    Shape("a row with nothing in it in place of the row", THREE, "Saved loans", ["Student loan"], doubted=["Car loan"], act=FIRST + ".innerHTML='<div class=sk></div>'"),
    Shape("a line that says what was deleted", THREE, "Saved loans", ["Student loan"], doubted=["Car loan"], act=FIRST + ".outerHTML='<p>Car loan was deleted. <button>Undo</button></p>'"),
    Shape("the row goes into a closed part of the page", "<h2>Tasks</h2><ul><li>Buy milk <button>Done</button></li><li>Walk the dog <button>Done</button></li></ul><details><summary>Done</summary><ul id=d></ul></details>", "Tasks", doubted=["Buy milk"], act="document.querySelector('#d').append(document.querySelector('li'))"),
    *pieces("the next page", "document.querySelector('.list').innerHTML=`OTHERS`", doubted=["Report 2"]),
    Shape("the next page, the other names in pieces", f"<h2>Loans</h2><div class=list><div class=row data-t=Rent><p>Rent</p><i>$5</i><button>Edit</button></div>{reports(HALF, 1, 2)}</div><button>Next</button>", "Loans", doubted=["Rent"], act=f"document.querySelector('.list').innerHTML=`{reports(HALF, 4, 5)}`"),
    Shape("the row goes, and a form that was always there shows what it said", "<h2>Tasks</h2><ul><li class=row>Buy milk <button>Edit</button></li><li>Walk the dog <button>Edit</button></li><li>Task <input> <button>Save</button></li></ul>", "Tasks", doubted=["Buy milk"], act="document.querySelector('input').value='Buy milk'; " + FIRST + ".remove()"),
    # It goes behind a card with a short title, which is no title of another list (random page 340224).
    Shape("the row goes to the end, behind a short card", "<h4>Team</h4><div class=list><div class=row data-t='Car loan'><button>Open</button><h4><i>Car</i> <i>loan</i></h4></div><div class=row data-t='Ann Lee'><button>Delete</button><h4><i>Ann</i> <i>Lee</i></h4><button aria-label='Delete Ann Lee'>x</button></div><div class=row data-t='Bo Chan'><h4><i>Bo</i> <i>Chan</i></h4><p>since 1 May</p></div></div>", "Team", ["Car loan"], act="document.querySelector('.list').append(document.querySelector('.row'))"),
]

# Fields stand where the row stood, between the same rows, and one shows what the row said.
EDITED: list[Shape] = [
    Shape("a form in the row, the name in a field", TWO, "Saved loans", ["Car loan", "Student loan"], "open", act=FIRST + f".innerHTML=`{FORM.format('Car loan')}`"),
    Shape("a form in the row, the name nowhere", TWO, "Saved loans", ["Car loan", "Student loan"], "open", act=FIRST + f".innerHTML='{BARE}'"),
    Shape("a form in the row, another name typed", TWO, "Saved loans", ["Car loan", "Student loan"], "open", act=FIRST + f".innerHTML=`{FORM.format('Car loan B')}`"),
    Shape("a form in the row, other values typed", TWO, "Saved loans", ["Car loan", "Student loan"], "open", act=[FIRST + f".innerHTML='{BARE}'", "document.querySelector('.row input').value='700'"]),
    Shape("a <form> in place of the row", THREE, "Saved loans", ["Car loan"], "open", act=FIRST + f".outerHTML=`<form data-t='Car loan'>{FORM.format('Car loan')}</form>`"),
    Shape("all of the list is drawn anew, one row as a form", THREE, "Saved loans", ["Car loan"], "open", act=f"document.querySelector('.list').innerHTML=`<form data-t='Car loan'>{BARE}</form>{STU}{BOAT}`"),
    Shape("a <tr> with fields", TABLE.replace("$8", "$8,000"), "Saved loans", ["Car loan", "Boat loan"], "open", act=FIRST + ".innerHTML = '<td><input value=Auto></td><td><input value=8000></td><td><button>Save</button></td>'"),
    Shape("a form, saved, and the row is back", TWO, "Saved loans", ["Car loan", "Student loan"], "open", act=[FIRST + f".innerHTML='{BARE}'", FIRST + f".outerHTML=`{CAR}`"]),
]

# Fields are there, and they are another row's or nobody can say whose.
NOT_ITS_FORM: list[Shape] = [
    Shape("a wrong app: the form opens in the other row", TWO, "Saved loans", ["Car loan", "Student loan"], act=f"document.querySelectorAll('.row')[1].innerHTML='{BARE.replace('8000', '20000')}'"),
    Shape("a wrong app: the form names the other row", TWO, "Saved loans", ["Student loan"], doubted=["Car loan"], act=FIRST + f".innerHTML=`{FORM.format('Student loan')}`"),
    Shape("a wrong app: the form shows the values of the other row", TWO, "Saved loans", ["Student loan"], doubted=["Car loan"], act=FIRST + f".innerHTML='{BARE.replace('8000', '20000')}'"),
    Shape("keys by position: a delete, then the next is edited, asked between", THREE, "Saved loans", ["Student loan", "Boat loan"], doubted=["Car loan"], act=[SHIFTED, FIRST + f".innerHTML='{BARE.replace('8000', '20000')}'"]),
    Shape("the same in one step", THREE, "Saved loans", ["Student loan", "Boat loan"], doubted=["Car loan"], act=SHIFTED + "; a.innerHTML='" + BARE.replace("8000", "20000") + "'"),
    Shape("of two rows one is deleted, and a form is in its element", TWO, "Saved loans", doubted=["Car loan", "Student loan"], act=f"const [a,b]=document.querySelectorAll('.row'); b.remove(); a.dataset.t='?'; a.innerHTML='{BARE}'"),
    Shape("a form comes below the row, and then the row goes", THREE, "Saved loans", ["Student loan"], doubted=["Car loan"], act=[FIRST + f".insertAdjacentHTML('afterend', '<form data-t=\"?\">{BARE}</form>')", FIRST + ".remove()"]),
    Shape("a delete, and a form to add one says its name", THREE, "Saved loans", ["Student loan", "Boat loan"], doubted=["Car loan"], act=FIRST + ".remove(); document.querySelector('.list').insertAdjacentHTML('beforeend', `<form>" + FORM.format("Car loan") + "</form>`)"),
    Shape("a delete, and a form to add one comes where the row was", THREE, "Saved loans", ["Student loan", "Boat loan"], doubted=["Car loan"], act=FIRST + ".remove(); document.querySelector('.list').insertAdjacentHTML('afterbegin', `<form><label>Name <input></label><button>Add</button></form>`)"),
    # A form to add a row, with what it begins with: the row that was deleted had said the same word or digit.
    Shape("a line to invite someone comes where the row was", MEMBERS, "Members", ["Grace"], doubted=["Hugo"], act=SECOND + ".outerHTML='<div class=row><input aria-label=Email><select aria-label=Role><option>Admin</option><option selected>Member</option></select><button>Invite</button></div>'"),
    Shape("the same, and it asks only for the role", MEMBERS, "Members", ["Grace"], doubted=["Hugo"], act=SECOND + ".outerHTML='<div class=row><select aria-label=Role><option>Admin</option><option selected>Member</option></select><button>Invite</button></div>'"),
    Shape("a line to add one piece comes where the row was", CART, "Cart", ["Pen"], doubted=["Ink"], act=SECOND + ".outerHTML='<div class=row><input placeholder=Item><input type=number value=1><button>Add</button></div>'"),
    Shape("the same, and it asks only for how many", CART, "Cart", ["Pen"], doubted=["Ink"], act=SECOND + ".outerHTML='<div class=row><input type=number value=1><button>Add</button></div>'"),
    Shape("ten pieces, and the item is not filled in", CART.replace("<i>1</i>", "<i>10</i>"), "Cart", ["Pen"], doubted=["Ink"], act=SECOND + ".outerHTML='<div class=row><input placeholder=Item><input type=number value=10><button>Add</button></div>'"),
    Shape("a delete from the open form, and a line to add one comes", TWO, "Saved loans", ["Car loan"], doubted=["Student loan"], act=[SECOND + f".innerHTML='{BARE.replace('8000', '20000')}'", SECOND + ".innerHTML='<label>Name <input></label><button>Add</button>'"]),
    Shape("a <tr> with fields that show a lone digit", TABLE, "Saved loans", ["Car loan"], act=FIRST + ".innerHTML = '<td><input value=Auto></td><td><input value=8></td><td><button>Save</button></td>'"),
    *pieces("the form names another row", SECOND + ".innerHTML=`<label>Name <input value='Report 3'></label><label>Amount <input value=5></label><button>Save</button>`", doubted=["Report 2"]),
]


# A step turns one row into another state: it has a text more and a button less than the rows beside it. Seen live (#437):
# the button of the other loan was not told to be the other loan's any more.
def payable(name: str, balance: str, third: str, paid: bool = False) -> str:
    """A loan as an app draws it that lets a person pay it off. Every text is a paragraph, and the name has a look of its own."""
    return (
        f"<div class=row data-t='{name}'><div><div><p class=name>{name}</p><p>Balance ${balance} | Rate 4.5%</p><p>{third}</p>{'<p>Paid off</p>' if paid else ''}</div>"
        f"<button aria-label='Delete {name}'>x</button></div>{'' if paid else '<button>Record payment</button>'}</div>"
    )


PAY_CAR, PAY_STU = payable("Car loan", "8,000", "Monthly payment $150"), payable("Student loan", "20,000", "Deferred or grace period")
PAYABLE = f"<h5>Saved loans</h5><div class=list>{PAY_CAR}{PAY_STU}</div><button>Save profile</button>"
ALIKE = PAYABLE.replace(" class=name", "")
PAID = payable("Car loan", "0", "Monthly payment $150", paid=True)


def plain(name: str, balance: str, paid: bool = False) -> str:
    """The same loan with no button that a paid one has too."""
    return payable(name, balance, "Later", paid).replace(f"<button aria-label='Delete {name}'>x</button>", "")


PAID_STU = plain("Student loan", "0", paid=True)
UNLIKE = f"<h5>Saved loans</h5><div class=list>{plain('Car loan', '8,000')}{plain('Student loan', '20,000')}{plain('Boat loan', '90')}</div>"
OTHER_STATE: list[Shape] = [
    Shape("one row is paid off", PAYABLE, "Saved loans", ["Car loan", "Student loan"], "right", act=f"{FIRST}.outerHTML=`{PAID}`"),
    Shape("one row is paid off, and the rows change places", PAYABLE, "Saved loans", ["Car loan", "Student loan"], "right", act=f"document.querySelector('.list').innerHTML=`{PAY_STU}{PAID}`"),
    Shape("one row is paid off, and one more loan comes", PAYABLE, "Saved loans", ["Car loan", "Student loan"], "open", act=f"document.querySelector('.list').innerHTML=`{PAID}{PAY_STU}{payable('Boat loan', '90', 'Later')}`"),
    # Seen in a review: a row above this one was known as one of the list only while the two were alike, so only a first row was told.
    Shape("the second row is paid off, and no other button is like it", UNLIKE, "Saved loans", ["Car loan", "Student loan", "Boat loan"], "right", act=f"{SECOND}.outerHTML=`{PAID_STU}`"),
    Shape("the last row is", UNLIKE, "Saved loans", ["Car loan", "Student loan", "Boat loan"], "right", act=f"document.querySelector('.list').lastElementChild.outerHTML=`{plain('Boat loan', '0', paid=True)}`"),
    Shape("the second is, and a title comes before the rows", UNLIKE, "Saved loans", doubted=["Car loan", "Student loan", "Boat loan"], act=f"{SECOND}.outerHTML=`{PAID_STU}`; document.querySelector('.list').insertAdjacentHTML('beforebegin', '<p>None yet</p><div><b>Paid loans</b></div>')"),
    Shape("the second is, and a title comes among the rows", UNLIKE, "Saved loans", doubted=["Student loan", "Boat loan"], act=f"{SECOND}.outerHTML=`{PAID_STU}`; {FIRST}.insertAdjacentHTML('afterend', '<b>Paid loans</b>')"),
    # What opens below a row may be drawn like a row, and nobody can say whose it is.
    Shape("a panel of the row opens below it", PAYABLE, "Saved loans", ["Car loan", "Student loan"], "open", act=f"{FIRST}.insertAdjacentHTML('afterend', `<div class=row data-t='?'><div><div><p>Payments</p><p>None yet</p></div><button>Close</button></div><button>Record payment</button></div>`)"),
    Shape("the other row turns into a panel of this one", PAYABLE, "Saved loans", ["Car loan"], act=f"{SECOND}.dataset.t='Car loan'; {SECOND}.innerHTML='<div><div><p>Payments</p></div><button>Close Car loan</button></div><button>Record payment</button>'"),
    Shape("a wrong app: the other row is paid off", PAYABLE, "Saved loans", ["Car loan", "Student loan"], "right", act=f"{SECOND}.outerHTML=`{payable('Student loan', '0', 'Later', paid=True)}`"),
]

# Two people in each block, and the same with a button that names one of them: what else is there may be the other's.
NAMED: list[Shape] = [
    Shape("every button names its row", PAYABLE, "Saved loans", ["Car loan", "Student loan"], "right"),
    # With one look for all texts, only a line with an amount surely begins nothing: "Deferred or grace period" could be a name.
    Shape("the same, and all texts are drawn alike", ALIKE, "Saved loans", ["Car loan"], "right"),
    Shape("the same, and the other row", ALIKE, "Saved loans", ["Student loan"]),
    Shape("all texts are drawn alike, and one row is paid off", ALIKE, "Saved loans", ["Car loan", "Student loan"], act=f"{FIRST}.outerHTML=`{PAID.replace(' class=name', '')}`"),
    Shape("two people in a block, each with a button that names them", "<h2>Teams</h2>" + "".join(f"<div class=row><p data-t={a}>{a}</p><p data-t={b}>{b}</p><button data-t={a}>Remove {a}</button><button data-t={b}>Remove {b}</button></div>" for a, b in (("Anna", "Bert"), ("Carl", "Dora"))), "Teams", ["Anna", "Carl"]),
    Shape("a thing of its own behind the button that names the row", "<h2>Customers</h2>" + "".join(f"<div class=row data-t='{n}'><p>{n}</p><button>Delete {n}</button><p data-t='?'>{o}</p><button data-t='?'>Cancel</button></div>" for n, o in (("Ann Lee", "Desk lamp"), ("Bo Chan", "Oak chair"))), "Customers", ["Ann Lee", "Bo Chan"]),
]

# A slot after each row that is always drawn and mostly empty. What fills it was told to be another row's, as its name was "" before
# and after: "Mark paid" in it was then not in the row, and a check that it is gone passed (#437).
def slotted(name: str, more: str = "", tag: str = "div") -> str:
    if tag == "tr":
        return f"<tr class=row data-t='{name}'><td>{name}</td><td>$5</td><td><button>Details</button></td></tr><tr class=x data-t='{name}'><td colspan=3>{more}</td></tr>"
    return f"<div class=row data-t='{name}'><div><p class=name>{name}</p><p>Balance $5</p></div><button>Details</button></div><div class=collapse data-t='{name}'>{more}</div>"


MARK = "<p>Rate 4%</p><button>Mark paid</button>"
SLOTTED = f"<h5>Saved loans</h5><div class=list>{slotted('Car loan')}{slotted('Student loan')}</div>"
SLOTS: list[Shape] = [
    Shape("a slot after each row, and one opens", SLOTTED, "Saved loans", ["Car loan", "Student loan"], act=f"document.querySelector('.collapse').innerHTML='{MARK}'"),
    Shape("the same, and nothing has a class", SLOTTED.replace("class=collapse", "").replace("class=row", ""), "Saved loans", ["Car loan", "Student loan"], act=f"document.querySelector('.list').children[1].innerHTML='{MARK}'"),
    Shape("the slot of the other row opens", SLOTTED, "Saved loans", ["Car loan", "Student loan"], act=f"document.querySelectorAll('.collapse')[1].innerHTML='{MARK}'"),
    Shape("a <tr> after each row, and one opens", f"<h5>Saved loans</h5><table>{slotted('Car loan', tag='tr')}{slotted('Student loan', tag='tr')}</table>", "Saved loans", ["Car loan", "Student loan"], act=f"document.querySelector('.x td').innerHTML='{MARK}'"),
    Shape("a slot for an error, and the payment failed", SLOTTED.replace("collapse", "error"), "Saved loans", ["Car loan", "Student loan"], act="document.querySelector('.error').innerHTML='<p>Payment failed</p><button>Try again</button>'"),
    Shape("a slot, and the row turns into a form", SLOTTED, "Saved loans", ["Car loan", "Student loan"], act=f"document.querySelector('.collapse').innerHTML='{MARK}'; document.querySelector('.row').innerHTML='<label>Name <input value=\"Car loan\"></label><button>Save</button>'"),
]

STEPS = DELETED + NOT_SURE + EDITED + NOT_ITS_FORM + OTHER_STATE + NAMED + SLOTS
