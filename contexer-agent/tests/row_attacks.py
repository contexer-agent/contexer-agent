"""Pages that once made the rule in `verification/rows.js` say something false (test_rows.py).

The rule was attacked with saved pages of real sites, with the common component libraries after real clicks, and by
hand. Each fault is here with the least HTML that shows it, so there is no library and no network. The answer that was
false is in the comment over each group. As in `row_pages.py`, `data-t` marks what truly belongs to a row, "?" is what
a person could not say either, and the rule reads neither.
"""

from __future__ import annotations

import re

from tests.row_pages import Shape

E = "<button>Edit</button>"
CAR = f'<div class=row data-t="Car loan"><p>Car loan</p><p>$8,000</p>{E}</div>'
STU = f'<div class=row data-t="Student loan"><p>Student loan</p><p>$20,000</p>{E}</div>'
LIST = f"<h2>Saved loans</h2><div class=list>{CAR}{STU}</div>"
LI = f'<ul><li data-t="Car loan"><span>Car loan</span><span>$8,000</span>{E}</li><li data-t="Student loan"><span>Student loan</span><span>$20,000</span>{E}</li></ul>'
TWO = (("Car loan", 8), ("Boat loan", 9))
FIRST = "document.querySelector('.row')"
TURNED = FIRST + f".outerHTML=`{STU.replace('Student', 'Home')}`"  # the row went to the next page, and another came
FORM = "<label>Balance <input value=20000></label><button>Save</button>"


def each(line: str) -> str:
    """The line for each of two loans, with its name for the word N and its amount for $B."""
    return "".join(re.sub(r"\bN\b", name, line).replace("$B", f"${amount}") for name, amount in TWO)


TABLE = "<h2>Saved loans</h2><table>" + each("<tr class=row data-t='N'><td>N</td><td>$B</td><td><button>Edit</button></td></tr>") + "</table>"

# Something else on the page was told to be the row's.
TAKEN: list[Shape] = [
    Shape("a calendar: a <tr> is a week, an event is in a cell",
          "<h2>March</h2><table><tr><th>Mon</th><th>Tue</th></tr><tr><td><i>3</i><div class=ev data-t=Dentist><span>Dentist</span><button>Cancel</button></div></td><td><i>4</i><div class=ev data-t=Lunch><span>Lunch</span><button>Move</button></div></td></tr></table>", "March", ["Dentist"]),
    Shape("a calendar with one event in its week (Ant Design)",
          "<h2>March</h2><table><tr>" + "".join(f"<td><div class=in><div class=day>0{d}</div><div class=c>{e}</div></div></td>" for d, e in ((6, ""), (7, "<div data-t=Dentist><span>Dentist</span> <button>Cancel</button></div>"), (8, ""))) + "</tr></table>", "March", ["Dentist"]),
    Shape("a calendar by roles: role=row is a week",
          "<h2>March</h2><div role=grid><div role=row><div role=gridcell><i>3</i><a href=# data-t=Dentist>Dentist</a></div><div role=gridcell><i>4</i><a href=# data-t=Lunch>Lunch</a></div></div></div>", "March", ["Dentist"]),
    Shape("a calendar without a heading", "<table><tr><td>3 <p data-t=Dentist>Dentist <button>Cancel</button></p></td><td>4 <p>Lunch <button>Move</button></p></td></tr></table>", "", ["Dentist"]),
    Shape("a table that compares: the thing is a column (Bootstrap)",
          "<h2>Plans</h2><table><tr><th></th><th data-t=Free>Free</th><th data-t=Pro>Pro</th></tr><tr><td>Price</td><td data-t=Free>$0</td><td data-t=Pro>$20</td></tr><tr><td></td><td data-t=Free><button>Choose Free</button></td><td data-t=Pro><button>Choose Pro</button></td></tr></table>", "Plans", ["Free", "Pro"]),
    Shape("a table that compares, its head by <thead>", "<h2>Plans</h2><table><thead><tr><th></th><th data-t=Free>Free</th><th data-t=Pro>Pro</th></tr></thead><tbody><tr><th scope=row>Private</th><td data-t=Free>yes</td><td data-t=Pro>yes</td></tr></tbody></table>", "Plans", ["Free", "Pro"]),
    Shape("options that are a <label> with a box, in cards with a Save (Bootstrap, Tabler)",
          "<h2>Notifications</h2><div class=card><div class=head><b>Email</b><p>What we send you by mail.</p></div><div class=body><label data-t=News><input type=checkbox> News</label><label data-t=Offers><input type=checkbox> Offers</label></div><button>Save</button></div><div class=card><div class=head><b>Phone</b><p>What we send to your phone.</p></div><div class=body><label><input type=checkbox> Alerts</label><label><input type=checkbox> Codes</label></div><button>Save</button></div>", "Notifications", ["News"]),
    Shape("the same with no titles", "<h2>N</h2>" + "".join(f"<div><div><label data-t={a}><input type=checkbox> {a}</label><label data-t={b}><input type=checkbox> {b}</label></div><button>Save</button></div>" for a, b in (("News", "Offers"), ("Alerts", "Codes"))), "N", ["News"]),
    Shape("the same with <label for> beside the box", "<h2>N</h2>" + "".join(f"<div class=card><div class=body><div class=s data-t={a}><label for={a}>{a}</label><input id={a} type=checkbox></div><div class=s data-t={b}><label for={b}>{b}</label><input id={b} type=checkbox></div></div><button>Save</button></div>" for a, b in (("News", "Offers"), ("Alerts", "Codes"))), "N", ["News"]),
    Shape("a list of labels, each with a second line (Bootstrap)", "<div class=g>" + "".join(f"<label class=i data-t='{n} box'><input type=checkbox><span>{n} box <small>{t}</small></span></label>" for n, t in (("First", "With more detail"), ("Second", "Some other text"), ("Third", "And one more"))) + "</div>", "", ["Second box"]),
    Shape("two cards with one row each, their titles no headings (shadcn)",
          "<h1>Bank</h1><div class=card><div><div>Saved loans</div><div>What you owe</div></div><div><div class=r data-t='Car loan'><p>Car loan</p><p>$8,000</p><button>Edit</button></div></div><p>Total $7,000</p></div><div class=card><div><div>Bills</div><div>Each month</div></div><div><div class=r><p>Phone</p><p>$30</p><button>Edit</button></div></div><p>Total $30</p></div>", "Bank", ["Car loan"]),
    Shape("the same with headings, asked with none", "<div><h3>Loans</h3><div><p data-t='Car loan'>Car loan</p></div><p>Total $7</p></div><div><h3>Bills</h3><div><p>Phone</p></div><p>Total $3</p></div>", "", ["Car loan"]),
    Shape("a column of a board is an <li>, with one card in it",
          "<h1>Board</h1><ul><li class=col><div class=head><b>To do</b><i>1</i></div><div class=cards><div class=card data-t=Docs><p>Docs</p><button>Move</button></div></div><button>Add card</button></li><li class=col><div class=head><b>Done</b><i>2</i></div><div class=cards><div class=card data-t=Logo><p>Logo</p><button>Move</button></div><div class=card data-t=Name><p>Name</p><button>Move</button></div></div><button>Add card</button></li></ul>", "", ["Docs"]),
    Shape("one such column alone", "<ul><li><i>To do</i><i>1</i><div><p data-t=Docs>Docs</p></div><button>Add card</button></li></ul>", "", ["Docs"]),
    Shape("such columns without titles", "<h2>B</h2><div>" + "".join(f"<div class=col><div class=cards>{''.join(f'<div class=card data-t={n}><p>{n}</p></div>' for n in ns)}</div><button>Add card</button></div>" for ns in (("Docs",), ("Logo", "Name"))) + "</div>", "B", ["Docs", "Logo"]),
    Shape("an <article> around a list of one row (Pico CSS)", "<h2>Loans</h2><article><div class=row data-t='Car loan'><span>Car loan</span><button>Edit</button></div><button>Add loan</button></article>", "Loans", ["Car loan"]),
    Shape("the same with the heading in it, asked with none", "<article><h2>Loans</h2><div class=list><div class=row data-t='Car loan'><span>Car loan</span><button>Edit</button></div></div><button>Add loan</button></article>", "", ["Car loan"]),
    Shape("two items in one block, nothing around each", "<h2>Medicines</h2><div><b data-t=Aspirin>Aspirin</b> <button data-t=Aspirin>Stop</button><hr><b data-t='Iron 5 mg'>Iron 5 mg</b> <button data-t='Iron 5 mg'>Resume</button></div>", "Medicines", ["Aspirin"]),
    Shape("two columns, the neighbour in another state with a short name",
          "<h2>Shares</h2><div class=cols><div class=col><div class=c data-t=Apple><p>Apple</p><button>Sell</button></div><div class=c data-t=HP><p>HP</p><a href=#>Buy</a></div></div><div class=col><div class=c data-t=Intel><p>Intel</p><button>Sell</button></div><div class=c data-t=3M><p>3M</p><a href=#>Buy</a></div></div></div>", "Shares", ["Apple"]),
    Shape("two columns, the neighbour is a form",
          "<h2>Shares</h2><div class=cols><div class=col><div class=c data-t=Apple><p>Apple</p><button>Sell</button></div><div class=c data-t=Tesla><label>Count <input value=3></label><button>Save</button></div></div><div class=col><div class=c data-t=Intel><p>Intel</p><button>Sell</button></div><div class=c data-t=Nokia><p>Nokia</p><button>Sell</button></div></div></div>", "Shares", ["Apple"]),
    Shape("a comment with a reply in divs", "<h2>Comments</h2><ul><li><div data-t=Ann><b>Ann</b><p>Hello</p></div><div class=replies><div class=reply data-t=Bo><b>Bo</b><p>Again</p><button>Delete</button></div></div></li><li><div data-t=Cy><b>Cy</b><p>Bye</p></div></li></ul>", "Comments", ["Ann"]),
    Shape("one comment with a reply", "<ul><li><p data-t=Ann>Ann</p><div data-t=Bo><p>Bo</p><button>Delete</button></div></li></ul>", "", ["Ann"]),
    Shape("a day with no title, its shifts of one class and in two states", "<h2>Rota</h2><ul><li><div class='slot taken' data-t=Ann><span>Ann</span><button>Swap</button></div><div class='slot free'><a href=#>Take this shift</a></div></li><li><div class='slot taken' data-t=Bob><span>Bob</span><button>Swap</button></div></li></ul>", "Rota", ["Ann"]),
    Shape("a second list titled by a sentence", "<h2>Open loans</h2><ul><li>Boat loan <button>Pay</button></li></ul><p>These you have paid back already.</p><ul><li>Car loan <button>Pay</button></li></ul>", "Open loans", doubted=["Car loan"]),
    Shape("the same, of <div> rows", f"<div><h2>Open loans</h2><div class=list>{STU}</div><p>These you have paid back already.</p><div class=list>{CAR}</div></div>", "Open loans", ["Student loan"], doubted=["Car loan"]),
    Shape("an <li> between the rows titles the ones below it", "<h2>Open loans</h2><ul><li>Boat loan <button>Pay</button></li><li>Paid back <button>Show all</button></li><li>Car loan <button>Pay</button></li></ul>", "Open loans", doubted=["Car loan"]),
    Shape("a <div> between the rows titles the ones below it", f"<h2>Open loans</h2><div class=list>{STU}<div class=t><span>Paid back</span><span>1</span></div>{CAR}</div>", "Open loans", ["Student loan"], doubted=["Car loan"]),
    Shape("a day with a shift that is taken and one that is free",
          "<h2>Rota</h2><ul><li><b>Monday</b><div class=slot data-t=Ann><span>Ann</span><button>Swap</button></div><div class=slot><a href=#>Take this shift</a></div></li><li><b>Tuesday</b><div class=slot data-t=Bob><span>Bob</span><button>Swap</button></div></li></ul>", "Rota", ["Ann"]),
]

# The row's own part was told to be another's.
DENIED: list[Shape] = [
    Shape("cards whose facts are a <ul> (Bootstrap)", "<h2>Loans</h2>" + each(f'<div class=card data-t="N"><ul class=list-group><li>N</li><li>Balance $B</li><li>Rate 4%</li></ul><div class=card-body>{E}</div></div>'), "Loans", ["Car loan"]),
    Shape("cards whose facts have labels", "<h2>Loans</h2>" + each(f'<div class=card data-t="N"><ul><li><strong>Name:</strong> N</li><li><strong>Balance:</strong> $B</li></ul>{E}</div>'), "Loans", ["Car loan"]),
    Shape("one card of facts", f"<div data-t='Car loan'><ul><li>Car loan</li><li>$8</li><li>Rate 4%</li></ul>{E}</div>", "", ["Car loan"]),
    Shape("cards whose facts are a table (Ant Design Descriptions)", "<h3>Loans</h3>" + each(f'<div data-t="N"><table><tr><th><span>Name</span></th><td><span>N</span></td><th><span>Balance</span></th><td><span>$B</span></td></tr></table>{E}</div>'), "Loans", ["Car loan"]),
    Shape("a story in two <tr>, the second with two cells (Hacker News)",
          "<table>" + "".join(f'<tr class=athing data-t="{n}"><td>{i}.</td><td><a href=#>{n}</a></td></tr><tr data-t="{n}"><td></td><td><span>{i}0 points</span> by <a href=#>sam</a> <a href=#>hide</a></td></tr><tr class=spacer></tr>' for i, n in ((1, "Foo is out"), (2, "Rust 2.0"), (3, "Bar is in"))) + "</table>", "", ["Rust 2.0"]),
    Shape("details in the next <tr>, behind an empty cell (TanStack Table)", "<h2>Loans</h2><table>" + each('<tr data-t="N"><td><button>+</button></td><td>N</td><td>$B</td></tr>') + "</table>", "Loans", ["Car loan"],
          act="document.querySelector('tr').insertAdjacentHTML('afterend','<tr data-t=\"Car loan\"><td></td><td colspan=2><p>Next payment 1 May</p><button>Pay now</button></td></tr>')"),
    Shape("a <tbody> for each item, with two <tr>", "<h2>Orders</h2><table>" + "".join(f'<tbody data-t="{n}"><tr><td>{n}</td><td>Paid</td></tr><tr><td>Ship to {c}</td><td><button>Refund</button></td></tr></tbody>' for n, c in (("Ann Lee", "Oslo"), ("Bo Chan", "Rome"))) + "</table>", "Orders", ["Ann Lee"]),
    Shape("a grid with a pinned column: one row is two elements (AG Grid)",
          "<h2>Loans</h2><div role=grid><div class=pinned role=rowgroup>" + each('<div role=row data-t="N"><div role=gridcell>N</div></div>') + "</div><div class=center role=rowgroup>" + each(f'<div role=row data-t="N"><div role=gridcell>$B</div><div role=gridcell>{E}</div></div>') + "</div></div>", "Loans", ["Car loan"]),
    Shape("a panel of plain texts opens under a div row", LIST, "Saved loans", ["Car loan"], act=FIRST + ".insertAdjacentHTML('afterend','<div class=panel data-t=\"Car loan\"><p>Next payment 1 May</p><p>Rate 4%</p></div>')"),
    Shape("the panel takes the element of the next row (keys by position)", LIST, "Saved loans", ["Car loan"],
          act="const r=document.querySelectorAll('.row')[1]; const s=r.cloneNode(true); r.dataset.t='Car loan'; r.innerHTML='<p>Next payment 1 May</p><button>Pay now</button>'; r.after(s)"),
    Shape("one row, its name in a <summary>, a button beside it", "<h2>Loans</h2><div class=list><div class=row data-t='Car loan'><details open><summary>Car loan</summary><p>Rate 4%</p></details><button>Delete</button></div></div>", "Loans", ["Car loan"]),
    Shape("one row, its name in a <section> of it", "<h2>Loans</h2><div class=list><div class=row data-t='Car loan'><section><h3>Car loan</h3><p>Rate 4%</p></section><footer><button>Delete</button></footer></div></div>", "Loans", ["Car loan"]),
    Shape("a button and its panel side by side (Headless UI Disclosure)", "<h2>Loans</h2><button aria-controls=p1 aria-expanded=true data-t='Car loan'>Car loan</button><div id=p1 data-t='Car loan'><p>Balance $8,000</p><button>Edit</button></div><button aria-expanded=false>Boat loan</button>", "Loans", ["Car loan"]),
    Shape("two cards, the parts of one alike", "<h2>Keys</h2>" + "".join(f'<div class=card data-t={n}><div class=f><span>{n}</span><button>Copy</button></div>{k}<button>Revoke</button></div>' for n, k in (("Production", "<div class=f><span>sk_live_abcdef</span><button>Copy</button></div>"), ("Testing", ""))), "Keys", ["Production"]),
    Shape("one card, its parts with a button each", "<h2>Loans</h2><div class=card data-t='Car loan'><div class=f><span>Car loan</span><button>✎</button></div><div class=f><span>8 000 $</span><button>✎</button></div><button>Delete</button></div>", "Loans", ["Car loan"]),
    Shape("the same in letters that are not Latin", "<h2>Кредиты</h2><div class=card data-t='Автокредит'><div class=f><span>Автокредит</span><button>✎</button></div><div class=f><span>8 000 ₽</span><button>✎</button></div><button>Удалить</button></div>", "Кредиты", ["Автокредит"]),
    Shape("one card, each fact with the same button", "<h2>Keys</h2><div class=card data-t=Production><div class=f><span>Production</span><button>Copy</button></div><div class=f><span>sk_live_abcdef</span><button>Copy</button></div><button>Revoke</button></div>", "Keys", ["Production"]),
    Shape("one flight with two stops that look like rows", "<h2>Trips</h2><div class=card data-t=Oslo><div class=leg><b>Oslo</b><span>08:00</span></div><div class=leg><b>Rome</b><span>10:30</span></div><button>Cancel trip</button></div>", "Trips", ["Oslo"]),
    Shape("the row's menu is drawn at the end of the page (Radix, Headless UI)", LIST.replace(E, "<button aria-haspopup=menu>...</button>"), "Saved loans", ["Car loan"],
          act="document.querySelector('button').setAttribute('aria-controls','m'); document.body.insertAdjacentHTML('beforeend','<div role=menu id=m data-t=\"Car loan\"><div role=menuitem>Rename</div><div role=menuitem>Delete</div></div>')"),
]

# A row was told that is not there.
INVENTED: list[Shape] = [
    Shape("the manager in another person's row", "<h2>People</h2><table><tr><th>Name</th><th>Manager</th></tr><tr data-t='Ann Lee'><td>Ann Lee</td><td>Bo Chan</td></tr><tr data-t='Cy Diaz'><td>Cy Diaz</td><td>Dee Roy</td></tr></table>", "People", ["Ann Lee"], doubted=["Bo Chan"]),
    Shape("the same, one row and no heading", "<table><tr data-t='Ann Lee'><td>Ann Lee</td><td>Bo Chan</td></tr></table>", "", ["Ann Lee"], doubted=["Bo Chan"]),
    Shape("the manager of two cards", "<h2>People</h2>" + "".join(f"<div class=card data-t='{n}'><b>{n}</b><p>{m}</p></div>" for n, m in (("Ann Lee", "Bo Chan"), ("Cy Diaz", "Dee Roy"))), "People", ["Ann Lee"], doubted=["Bo Chan"]),
    Shape("two people who manage each other", "<h2>People</h2><table>" + "".join(f"<tr data-t='{n}'><td>{n}</td><td>{m}</td></tr>" for n, m in (("Ann Lee", "Bo Chan"), ("Cy Diaz", "Ann Lee"))) + "</table>", "People", ["Cy Diaz"], doubted=["Bo Chan"]),
    Shape("a short name, and its manager", "<h2>People</h2><table>" + "".join(f"<tr data-t='{n}'><td>{n}</td><td>{m}</td></tr>" for n, m in (("Bo", "Ann Lee"), ("Cy", "Dee Roy"))) + "</table>", "People", ["Bo"], doubted=["Ann Lee"]),
    Shape("a task that is gone is named in the next one's link", "<h2>Tasks</h2><ul><li data-t=Design><span>Design</span><button>Delete</button></li><li data-t=Build><span>Build</span> <small>blocked by <a href=#>Design</a></small><button>Delete</button></li></ul>", "Tasks", gone=["Design"], act="document.querySelector('li').remove()"),
    Shape("a name in a sentence of a row", "<ul><li data-t=Build>Build <a>Design</a></li></ul>", "", doubted=["Design"]),
    Shape("the label of an avatar in another's row", "<h2>Tasks</h2><ul><li data-t='Fix login'><span>Fix login</span><div class=avatar aria-label='Bo Chan'></div><button>Close</button></li><li data-t='Add search'><span>Add search</span><div class=avatar aria-label='Ann Lee'></div><button>Close</button></li></ul>", "Tasks", ["Fix login"], gone=["Bo Chan"]),
    Shape("rows whose labels say another name than their text", "<h2>Loans</h2><ul><li aria-label='Boat loan' data-t='Car loan'><span>Car loan</span><button>Edit</button></li><li aria-label='Mortgage' data-t='Student loan'><span>Student loan</span><button>Edit</button></li></ul>", "Loans", ["Car loan"], gone=["Boat loan"]),
    Shape("a toast that is an <li> (sonner)", LIST + "<section aria-label=Notifications aria-live=polite></section>", "Saved loans", ["Car loan"], gone=["Boat loan"],
          act="document.querySelector('section').innerHTML='<ol><li><div><div>Boat loan</div><div>was added</div></div></li></ol>'"),
    Shape("a toast that is an <li>, asked with no heading (Radix)", LIST + "<div role=region aria-label=Notifications><ol style='position:fixed;bottom:0;right:0'></ol></div>", "", ["Car loan"], gone=["Boat loan"],
          act="document.querySelector('ol').innerHTML='<li role=status aria-live=off><div><b>Boat loan</b> was added</div><button>Close</button></li>'"),
    Shape("a toast that only its place over the page gives away", LIST, "Saved loans", ["Car loan"], gone=["Boat loan"], act="document.body.insertAdjacentHTML('beforeend','<div style=\"position:fixed;top:0\"><div><b>Boat loan</b><button>x</button></div></div>')"),
    Shape("an alert with a button to close it (Bootstrap, MUI)", LIST + "<div id=a></div>", "Saved loans", ["Car loan"], gone=["Boat loan"],
          act="document.querySelector('#a').innerHTML='<div class=alert role=alert><strong>Boat loan</strong> was added to your loans. <button aria-label=Close>x</button></div>'"),
    Shape("a heading that says more than it is asked", "<h2>Loans (closed)</h2><ul><li>Car loan</li><li>Boat loan</li></ul>", "Loans", doubted=["Car loan"]),
    Shape("a heading with a year", "<h2>Loans 2025</h2><ul><li><span>Car loan</span><button>Open</button></li><li><span>Boat loan</span><button>Open</button></li></ul>", "Loans", doubted=["Car loan"]),
    Shape("the last open loan was closed, and only that list is drawn now", "<div id=a><h2>Loans</h2><ul><li data-t='Car loan'><span>Car loan</span><button>Close</button></li></ul></div><div id=b></div>", "Loans", gone=["Car loan"],
          act="document.querySelector('#a').innerHTML=''; document.querySelector('#b').innerHTML='<h2>Loans (closed)</h2><ul><li><span>Car loan</span><button>Open again</button></li></ul>'"),
]

# "There is no such row" was told, and it is there or nobody can say.
NOT_GONE: list[Shape] = [
    Shape("a delete that failed, its error a heading over the list", f"<h3>Saved loans</h3><div id=a></div>{LI}", "Saved loans", ["Car loan"], act="document.querySelector('#a').innerHTML='<div class=alert><h3>Could not delete</h3><p>Try again later.</p></div>'"),
    Shape("the same, marked as an alert", f"<h3>Saved loans</h3><div id=a></div>{LI}", "Saved loans", ["Car loan"], act="document.querySelector('#a').innerHTML='<div role=alert><h3>Could not delete</h3><p>Try again later.</p></div>'"),
    Shape("the same with a larger heading (Bootstrap)", f"<div class=card><h5>Saved loans</h5><div id=a></div><div class=list>{CAR}{STU}</div></div>", "Saved loans", ["Car loan"], act="document.querySelector('#a').innerHTML='<div class=\"alert alert-danger\"><h4>Error</h4><p>Not deleted.</p></div>'"),
    Shape("the same inside the list's box", f"<h3>Saved loans</h3><div class=box>{LI}</div>", "Saved loans", ["Car loan"], act="document.querySelector('.box').insertAdjacentHTML('afterbegin','<h3 class=err>Could not delete</h3>')"),
    Shape("a name that ends in a digit, and the next cell begins with one", "<h2>Invoices</h2><table>" + "".join(f"<tr data-t='{n}'><td>{n}</td><td>{a}.00</td><td><button>Pay</button></td></tr>" for n, a in (("INV-001", 300), ("INV-002", 450))) + "</table>", "Invoices", ["INV-001"], "right"),
    Shape("the state beside such a name turns into a date", "<h2>Orders</h2><table><tr data-t='Order 7'><td>Order 7</td><td id=s>Pending</td><td><button>Ship</button></td></tr><tr data-t='Order 8'><td>Order 8</td><td>Pending</td><td><button>Ship</button></td></tr></table>", "Orders", ["Order 7"], act="document.querySelector('#s').textContent='24 Dec 2026'"),
    Shape("one plain row, its amount in the same line", "<h2>Loans</h2><div class=list><div class=row data-t='Car loan'><b>Car loan</b> $8,000</div></div>", "Loans", ["Car loan"]),
    Shape("a search marks the letters that were typed", LIST, "Saved loans", ["Car loan"], "open", act="document.querySelector('.row p').innerHTML='<mark>Ca</mark>r loan'"),
    Shape("the name is cut after it was shown whole", LIST, "Saved loans", ["Car loan"], act="document.querySelector('.row p').textContent='Car lo…'"),
    Shape("'deleted' is only written behind the name", LIST, "Saved loans", doubted=["Car loan"], act="document.querySelector('.row p').textContent='Car loan (deleted)'"),
    Shape("the page is blank after the step (a React crash)", f"<div id=root>{LIST}</div>", "Saved loans", doubted=["Car loan"], act="document.querySelector('#root').innerHTML=''"),
    Shape("an error page after the step", f"<div id=root>{LIST}</div>", "Saved loans", doubted=["Car loan"], act="document.querySelector('#root').innerHTML='<h2>Something went wrong</h2><button>Reload</button>'"),
    Shape("the list is loaded again: empty boxes", LIST, "Saved loans", doubted=["Car loan"], act="document.querySelector('.list').innerHTML='<div class=\"row animate-pulse\"></div><div class=\"row animate-pulse\"></div>'"),
    Shape("one row is drawn and the next is still loading", LIST, "Saved loans", doubted=["Car loan"], act="document.querySelector('.list').innerHTML=`" + STU + "<div class=row></div>`"),
    Shape("the list is busy", LIST, "Saved loans", doubted=["Car loan"], act="const l=document.querySelector('.list'); l.setAttribute('aria-busy','true'); " + FIRST + ".remove()"),
    Shape("a wheel turns over the list", LIST, "Saved loans", doubted=["Car loan"], act=FIRST + ".remove(); document.querySelector('.list').insertAdjacentHTML('beforeend','<div role=progressbar aria-label=Loading></div>')"),
    Shape("a list that says how many rows it has (AG Grid, ARIA)", "<h2>Loans</h2><div role=list>" + "".join(f'<div role=listitem aria-setsize=100 aria-posinset={i} data-t="Loan {c}"><span>Loan {c}</span><button>Delete</button></div>' for i, c in enumerate("ABC", 1)) + "</div>", "Loans", ["Loan B"], doubted=["Loan A"], act="document.querySelector('[role=listitem]').remove()"),
    Shape("a list that draws what is in view (react-window)", "<h2>Loans</h2><div style='height:90px;overflow:auto'><div style='height:3000px;position:relative'>" + "".join(f'<div data-t="Loan {c}" style="position:absolute;top:{i * 30}px"><span>Loan {c}</span><button>Delete</button></div>' for i, c in enumerate("ABC")) + "</div></div>", "Loans", ["Loan B"], doubted=["Loan A", "Loan Z"], act="document.querySelector('[data-t]').remove()"),
    Shape("a list with numbered pages", f"{LIST}<nav aria-label=pagination><button>1</button><button>2</button></nav>", "Saved loans", ["Student loan"], doubted=["Car loan"], act=TURNED),
    Shape("a list that says which page it shows", f"{LIST}<div><span>Page 1 of 2</span><button>Next</button></div>", "Saved loans", ["Student loan"], doubted=["Car loan"], act=TURNED),
    Shape("a list with a button for the next and one for the last page (TanStack Table)", f"{LIST}<button>Next</button><button>Previous</button>", "Saved loans", ["Student loan"], doubted=["Car loan"], act=TURNED),
    Shape("the words of the name in another order", "<h2>People</h2><table>" + "".join(f"<tr data-t='{n}'><td>{n}</td><td><button>Edit</button></td></tr>" for n in ("Lee, Ann", "Chan, Bo")) + "</table>", "People", doubted=["Ann Lee"]),
    Shape("the name with something in between", "<h2>Doses</h2><ul>" + "".join(f"<li><b>{n}</b><i>tablet</i><b>{d} mg</b><button>Taken</button></li>" for n, d in (("Aspirin", 20), ("Ibuprofen", 5))) + "</ul>", "Doses", doubted=["Aspirin 20 mg"]),
    Shape("the name written without its space", "<h2>Doses</h2><ul>" + "".join(f"<li><b>{n}</b><button>Taken</button></li>" for n in ("Aspirin 20mg", "Ibuprofen 5mg")) + "</ul>", "Doses", doubted=["Aspirin 20 mg"]),
    Shape("a closed part over the list holds more of its rows", f"<h2>Saved loans</h2><details><summary>Paid (1)</summary>{CAR}</details><div class=list>{STU}</div>", "Saved loans", ["Student loan"], doubted=["Car loan"]),
    Shape("the list is loaded again, and the old rows stay with a text", f"<h2>Saved loans</h2><div id=s></div><div class=list>{CAR}{STU}</div>", "Saved loans", doubted=["Car loan"], act=FIRST + ".remove(); document.querySelector('#s').innerHTML='<p>Loading…</p>'"),
    Shape("only the tabs of the list are there", "<h2>Saved loans</h2><ul class=tabs><li><a href=#>All</a></li><li><a href=#>Paid</a></li></ul><p>Could not load your loans</p>", "Saved loans", doubted=["Car loan"]),
    Shape("a list in a live region (Ant Design List)", "<h2>News</h2><div aria-live=polite><div class=l><div class=i data-t=Alpha><div>Alpha</div><div>Card content</div></div><div class=i data-t=Beta><div>Beta</div><div>Card content</div></div></div></div>", "News", ["Beta"]),
    Shape("a link with a longer label than its text (WordPress, GitHub)", "<h2>Files</h2><table>" + "".join(f"<tr data-t={n}><td><a href=# aria-label='{n}, (Directory)'>{n}</a></td><td>{t}</td></tr>" for n, t in (("lib", "docs"), ("test", "more"))) + "</table>", "Files", ["lib"], "open"),
    Shape("a link whose label says the name in a sentence", "<ul><li><a href=# aria-label='Open lib' data-t=lib>lib</a></li></ul>", "", ["lib"], "right"),
    Shape("a row that is there twice while it moves", LIST, "Saved loans", doubted=["Car loan"], act="const r=" + FIRST + "; const c=r.cloneNode(true); c.style.opacity=0; r.parentElement.append(c)"),
    Shape("a list titled by a text that is no heading (shadcn, MUI, Vuetify)", f"<div><div>Saved loans</div><div class=list>{CAR}{STU}</div></div>", "Saved loans", ["Car loan"]),
    Shape("no heading was asked, and the page is blank", "<p>Hello</p>", "", doubted=["Car loan"]),
]

# A page that drew its rows anew, or drew others into the same elements.
REDRAWN: list[Shape] = [
    Shape("a deleted row's element becomes the line to add one (Turbo, htmx)", f"<h2>Loans</h2><div class=list>{CAR}{STU}<div class=row><p>New</p><input placeholder=Name><button>Add</button></div></div>", "Loans", ["Car loan"], gone=["Student loan"],
          act="const [a,b,c]=document.querySelectorAll('.row'); b.removeAttribute('data-t'); b.innerHTML=c.innerHTML; c.remove()"),
    Shape("keys by position: one is deleted, then the next is edited in its element", LIST, "Saved loans", gone=["Car loan"],
          act=["const [a,b]=document.querySelectorAll('.row'); a.dataset.t='Student loan'; a.innerHTML=b.innerHTML; b.remove()", FIRST + f".innerHTML='{FORM}'"]),
    Shape("page 2 is drawn into the same rows, one with a field", "<h2>Loans</h2><table><tbody>" + each(f'<tr data-t="N"><td>N</td><td>$B</td><td>{E}</td></tr>') + "</tbody></table>", "Loans", gone=["Car loan"],
          act="const r=document.querySelector('tr'); r.dataset.t='Zeta loan'; r.innerHTML='<td>Zeta loan</td><td><input value=5></td><td><button>Save</button></td>'"),
    Shape("a new row comes back with another key", LIST, "Saved loans", ["Boat loan", "Car loan"], "right",
          act=["document.querySelector('.list').insertAdjacentHTML('beforeend', `" + CAR.replace("Car loan", "Boat loan") + "`)", "const r=document.querySelector('.list').lastElementChild; r.replaceWith(r.cloneNode(true))"]),
    Shape("a hidden list for phones before the table", "<h2>Loans</h2><div hidden><ul><li>Car loan <b>$9,000</b></li><li>Boat loan <b>$2</b></li></ul></div><table>" + each(f'<tr data-t="N"><td>N</td><td>$B</td><td>{E}</td></tr>') + "</table>", "Loans", ["Car loan", "Boat loan"], "right"),
    Shape("the list for phones is only out of sight", "<h2>Loans</h2><div style='position:absolute;width:1px;height:1px;overflow:hidden'><ul><li>Car loan <b>$9,000</b></li></ul></div><table>" + each(f'<tr data-t="N"><td>N</td><td>$B</td><td>{E}</td></tr>') + "</table>", "Loans", ["Car loan"]),
]

# What clicks did in the libraries: a table with details, sorting, pages and a filter; a drawn part of a list; an app.
GRID = "<h2>Saved loans</h2><input placeholder=Filter><table><thead><tr><th></th><th>Name</th><th><button>Balance</button></th><th></th></tr></thead><tbody>{}</tbody></table><button>Next</button><button>Previous</button>"
OPENED = '<tr data-t="{0}"><td></td><td colspan=3><p>Next payment 1 May</p><button>Pay now</button></td></tr>'


def grid(*names: str, opened: str = "") -> str:
    """The rows of the table for these loans, one of them with its details open."""
    line = '<tr data-t="{0}"><td><button>Details</button></td><td>{0}</td><td>${1},000</td><td><button>Delete</button></td></tr>'
    return "".join(line.format(n, len(n)) + (OPENED.format(n) if n == opened else "") for n in names)


def redraw(*names: str, opened: str = "") -> str:
    return "document.querySelector('tbody').innerHTML=`" + grid(*names, opened=opened) + "`"


def seen(*names: str) -> str:
    """The part of a long list that is drawn, as react-window and TanStack Virtual do it."""
    return "".join(f'<div data-t="{n}" style="position:absolute;top:{i * 40}px"><span>{n}</span><span>${i}</span><button>Open</button><button>Delete</button></div>' for i, n in enumerate(names))


CAR_STU_BOAT = grid("Car loan", "Student loan", "Boat loan")
VIEW = "<h2>Saved loans</h2><div id=s style='height:200px;overflow:auto'><div style='height:2400px;position:relative'>{}</div></div>"
APP = "<div class=card><h3>Saved loans</h3><div class=list>{}</div></div>"
ROW3 = "".join(f'<div class=row data-t="{n}"><p>{n}</p><p>${a},000</p><button>Edit</button><button>Delete</button></div>' for n, a in (("Car loan", 8), ("Student loan", 20), ("Boat loan", 3)))

CLICKED: list[Shape] = [
    Shape("a table: details are open, then it is sorted", GRID.format(CAR_STU_BOAT), "Saved loans", ["Car loan", "Student loan"], act=[redraw("Car loan", "Student loan", "Boat loan", opened="Car loan"), redraw("Home loan", "Student loan", "Car loan", opened="Car loan")]),
    Shape("a table: a sorted row went to page 2", GRID.format(CAR_STU_BOAT), "Saved loans", ["Car loan", "Student loan", "Home loan"], doubted=["Boat loan"], act=redraw("Home loan", "Student loan", "Car loan")),
    Shape("a table: page 2 is shown", GRID.format(CAR_STU_BOAT), "Saved loans", ["Home loan"], doubted=["Car loan"], act=redraw("Home loan")),
    Shape("a table: filtered", GRID.format(CAR_STU_BOAT), "Saved loans", ["Boat loan"], gone=["Car loan"], act=redraw("Boat loan")),
    Shape("a table: a delete, and the page is filled up", GRID.format(CAR_STU_BOAT), "Saved loans", ["Student loan", "Home loan"], gone=["Car loan"], act=redraw("Student loan", "Boat loan", "Home loan")),
    Shape("a drawn part, keys by position: a panel opens", VIEW.format(seen("Loan Aa", "Loan Ba", "Loan Ca")), "Saved loans", ["Loan Aa", "Loan Ba"],
          act="const [a,b,c]=document.querySelectorAll('[data-t]'); c.dataset.t='Loan Ba'; c.innerHTML=b.innerHTML; b.dataset.t='Loan Aa'; b.innerHTML='<p>Next payment 1 May</p><button>Pay now</button>'"),
    Shape("a drawn part, keys by position: a delete", VIEW.format(seen("Loan Aa", "Loan Ba", "Loan Ca")), "Saved loans", ["Loan Ba"], gone=["Loan Aa"],
          act="const [a,b,c]=document.querySelectorAll('[data-t]'); a.dataset.t='Loan Ba'; a.innerHTML=b.innerHTML; b.dataset.t='Loan Ca'; b.innerHTML=c.innerHTML; c.dataset.t='Loan Da'; c.innerHTML=c.innerHTML.replaceAll('Loan Ca','Loan Da')"),
    Shape("a drawn part: scrolled", VIEW.format(seen("Loan Aa", "Loan Ba", "Loan Ca")), "Saved loans", ["Loan Sa"], doubted=["Loan Aa", "Loan Ca"], act="document.querySelector('#s > div').innerHTML=`" + seen("Loan Ra", "Loan Sa", "Loan Ta") + "`"),
    Shape("an app: edit opens a form without the name", APP.format(ROW3), "Saved loans", ["Car loan", "Student loan"], act=FIRST + f".innerHTML='<form>{FORM}</form>'"),
    Shape("an app: delete", APP.format(ROW3), "Saved loans", ["Student loan"], "right", gone=["Car loan"], act=FIRST + ".remove()"),
    Shape("an app, keys by position: a delete, then the next is edited", APP.format(ROW3), "Saved loans", ["Boat loan"], gone=["Car loan"],
          act=["const [a,b,c]=document.querySelectorAll('.row'); for (const [x,y] of [[a,b],[b,c]]) { x.dataset.t=y.dataset.t; x.innerHTML=y.innerHTML; } c.remove()", FIRST + f".innerHTML='<form>{FORM}</form>'"]),
    Shape("a wrong app: the neighbour is deleted", APP.format(ROW3), "Saved loans", ["Car loan"], "right", gone=["Student loan"], act="document.querySelectorAll('.row')[1].remove()"),
    Shape("a wrong app: a delete loads the list again", APP.format(ROW3), "Saved loans", doubted=["Car loan"], act="document.querySelector('.list').outerHTML='<div><div class=\"animate-pulse h-4\"></div><div class=\"animate-pulse h-4\"></div></div>'"),
    Shape("a wrong app: a delete shows only an error", APP.format(ROW3), "Saved loans", doubted=["Car loan"], act="document.querySelector('.list').outerHTML='<p>Could not load your loans</p><button>Try again</button>'"),
]

# Pages written when the rule had passed all the others; it had told something false on each of them.
WHEEL = "<span class=wheel><svg></svg></span>"
BOAT, BIKE = (f"<div class=r><p>{n}</p><p>$5</p><button>Edit</button></div>" for n in ("Boat loan", "Bike loan"))
GROUPS = "<h2>Loans</h2><div>" + "".join(f"<div class=group><b>{t}</b><div class=r><p>{n}</p><p>$5</p><button>Edit</button></div>{more}</div>" for t, n, more in (("Open", "Boat loan", ""), ("Paid", "Bike loan", "%s"))) + "</div>"

PLANT = "Monstera 40 cm"
PLANTS = f"<h2>Plants</h2>%s<h2>Due today</h2><div><div><span>{PLANT}</span><span>08:00</span></div></div>"

UNSEEN: list[Shape] = [
    # a row in another state was told to be gone
    Shape("the row asks a question that does not name it", LIST, "Saved loans", doubted=["Car loan"], act=FIRST + ".innerHTML = '<p>Are you sure?</p><button>Yes</button><button>No</button>'"),
    Shape("the same, with a button of the rows", LIST, "Saved loans", doubted=["Car loan"], act=FIRST + ".innerHTML = '<p>Delete it?</p><button>Yes</button><button>Edit</button>'"),
    Shape("a <tr> gets fields, and the name in one is changed", TABLE, "Saved loans", ["Car loan"], act=FIRST + ".innerHTML = '<td><input value=Auto></td><td><input value=8></td><td><button>Save</button></td>'"),
    Shape("a <tr> says what went wrong", TABLE, "Saved loans", doubted=["Car loan"], act=FIRST + ".innerHTML = '<td colspan=2>Could not save it</td><td><button>Edit</button></td>'"),
    Shape("the row, folded, says only its kind", LIST, "Saved loans", doubted=["Car loan"], act=FIRST + ".innerHTML = '<p>Loan</p><button>Edit</button>'"),
    Shape("a list in a box that scrolls and draws what is in view (Virtuoso)", f"<h2>Saved loans</h2><div style='height:200px;overflow:auto'><div style='padding-bottom:4000px'>{CAR}{STU}</div></div>", "Saved loans", doubted=["Boat loan"]),
    # groups with a title were taken for the rows, and what happens in a group was not seen (random page 500001)
    Shape("a group of rows, one of them a form", GROUPS % "<div class=r><p>Home loan</p><p>$7</p><button>Edit</button></div><div class=r><label>Amount <input value=8></label><button>Save</button></div>", "Loans", doubted=["Car loan"]),
    Shape("a group of rows, one of them an error", GROUPS % "<div class=r><p>Could not load</p></div>", "Loans", doubted=["Car loan"]),
    Shape("a group of rows, one of them loading", GROUPS % "<div class=r><i></i></div>", "Loans", doubted=["Car loan"]),
    Shape("a group of rows with a button for more of them", GROUPS % "<button>Show more</button>", "Loans", doubted=["Car loan"]),
    Shape("groups of rows with no button, one of them loading", GROUPS.replace("<button>Edit</button>", "") % "<div class=r><i></i></div>", "Loans", doubted=["Car loan"]),
    Shape("lists in a list, each in a box that scrolls", "<h2>Loans</h2><div>" + "".join(f"<div><b>{t}</b><ul style='overflow:auto'>" + "".join(f"<li>{n} <i>$5</i></li>" for n in names) + "</ul></div>" for t, names in (("Open", ("Boat loan", "Home loan")), ("Paid", ("Bike loan", "Shop loan")))) + "</div>", "Loans", doubted=["Car loan"]),
    Shape("groups of rows with the name in a part of its own", "<h2>Loans</h2><div>" + "".join(f"<div class=group><b>{t}</b><div class=r><div><i>Name</i><div class=n>{n}</div></div><button>Edit</button></div>{more}</div>" for t, n, more in (("Open", "Boat loan", ""), ("Paid", "Bike loan", "<div class=r><p>Could not load</p></div>"))) + "</div>", "Loans", doubted=["Car loan"]),
    Shape("groups of rows, one of them loading and of another look (random page 920019)", (GROUPS % "<div class=r><i></i></div>").replace("<div class=r><p>", "<div class='r dim'><p>").replace("<button>Edit</button>", ""), "Loans", doubted=["Car loan"]),
    # a wheel is no row, so nobody asked what it stands for
    *(Shape(f"a wheel {where}", f"<h2>Loans</h2><div>{BOAT}{within}{BIKE}</div>{behind}", "Loans", doubted=["Car loan"]) for where, within, behind in (("between the rows", WHEEL, ""), ("behind the list", "", WHEEL))),
    Shape("a wheel in a group of rows with no button", (GROUPS % WHEEL).replace("<button>Edit</button>", ""), "Loans", doubted=["Car loan"]),
    # one row alone may be the row itself, in another state (random page 900022)
    Shape("the only item of a list says what went wrong", "<h2>Loans</h2><ul><li>Could not load <button>Try again</button></li></ul>", "Loans", doubted=["Car loan"]),
    Shape("the only <tr> of a table asks a question", "<h2>Loans</h2><table><tr><td><p>Are you sure?</p><button>Yes</button><button>No</button></td></tr></table>", "Loans", doubted=["Car loan"]),
    Shape("the only item is a form", "<h2>Loans</h2><ul><li><p>Edit loan</p><label>Balance <input value=8000></label><button>Save</button></li></ul>", "Loans", doubted=["Car loan"]),
    # a list that is apart from the heading was told to be under it
    Shape("links behind the list", f"{LIST}<div class=nav><a href=#>Boat loan</a><a href=#>Home loan</a></div>", "Saved loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("the footer's links behind the list", f"{LIST}<footer><a href=#>Boat loan</a><a href=#>Home loan</a></footer>", "Saved loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("a list with a label that nobody sees", f"<h2>Saved loans</h2><div role=group aria-label='Paid back'>{CAR}{STU}</div>", "Saved loans", doubted=["Car loan"]),
    Shape("a title between the rows, with the button of the rows", "<h2>Open loans</h2><table><tr data-t='Boat loan'><td>Boat loan</td><td>$9</td><td><button>Show</button></td></tr><tr><td colspan=2>Paid back</td><td><button>Show</button></td></tr><tr><td>Car loan</td><td>$8</td><td><button>Show</button></td></tr></table>", "Open loans", ["Boat loan"], doubted=["Car loan"]),
    Shape("the only row moves under a <summary>", "<h2>Tasks</h2><ul><li data-t='Buy milk'>Buy milk <button>Delete</button></li></ul><details open><summary>Done</summary><ul id=done></ul></details>", "Tasks", doubted=["Buy milk"], act="document.querySelector('#done').append(document.querySelector('li'))"),
    Shape("the only row moves under a button that opens its part", "<h2>Tasks</h2><div><div class=row data-t='Buy milk'><p>Buy milk</p><button>Delete</button></div></div><div><button aria-expanded=true>Done</button><div id=done></div></div>", "Tasks", doubted=["Buy milk"], act="document.querySelector('#done').append(document.querySelector('.row'))"),
    Shape("the only row moves to the next list, and nothing is between", "<h2>Tasks</h2><ul><li data-t='Buy milk'>Buy milk <button>Delete</button></li></ul><ul id=done></ul>", "Tasks", doubted=["Buy milk"], act="document.querySelector('#done').append(document.querySelector('li'))"),
    # asked with no heading, and the other list has one plain row: the first was taken without a word
    Shape("an item in a list, and again in a plain row under the next heading", PLANTS % f"<ul><li>{PLANT} <button>Water</button></li></ul>", doubted=[PLANT]),
    Shape("a plain row of two, and again one under the next heading", PLANTS % f"<div><div>{PLANT} <button>Water</button></div><div>Ficus 20 cm <button>Water</button></div></div>", doubted=[PLANT]),
    # another row was told to be in the row
    Shape("the total of a list of one row that has a button of its own (random page 90019)", "<h2>Tasks</h2><div class=list><div class=r data-t='Buy milk'><div class=n>Buy milk</div><button aria-label='Delete Buy milk'>x</button></div><p>Total $1,200</p></div>", "Tasks", ["Buy milk"]),
    Shape("a line of names, each a <span> of one class", "<h2>Seats</h2>" + "".join(f"<div class=line><span class=seat data-t='{a}'>{a}</span><span class=seat data-t='{b}'>{b}</span></div>" for a, b in (("Ann Lee", "Bo Chan"), ("Cy Diaz", "Di Evans"))), "Seats", ["Ann Lee", "Bo Chan"]),
    Shape("a list of bare names beside the open one, no classes", "<h2>Loans</h2><div><div><div data-t='Car loan'>Car loan</div><div data-t='Boat loan'>Boat loan</div></div><div data-t='Boat loan'><div>Boat loan</div><button>Delete</button></div></div>", "Loans", ["Car loan"]),
    Shape("a reply that is drawn in another way than the comment", "<h2>Comments</h2><ul><li><b data-t=Ann>Ann</b><p data-t=Ann>Hello</p><div data-t=Bo><i>Bo</i><p>Again</p><button>Delete</button></div></li><li><b>Cy</b><p>Bye</p></li></ul>", "Comments", ["Ann"]),
]

# -- the second attack: other pages, by somebody who had read the rule -----------------------------------------------

GROUP = "<div>{0}<div data-t='{1}'><b>{1}</b></div><button>Start</button></div>"


def one_each(title: str, *groups: tuple[str, str], group: str = GROUP) -> str:
    """Groups with one row each. The title and the button of a group have no mark: they are not the row's."""
    return "<h2>Plan</h2>" + "".join(group.format(title.format(said), name) for said, name in groups)


def people(line: str, *signs: str) -> str:
    """The line for each of two people, with the name for {0} and the sign for {1}."""
    return "<h2>Team</h2>" + "".join(line.format(name, sign) for name, sign in zip(("Ann Lee", "Bo Chan"), signs))


# The title and the button of a group were told to be its only row's.
GROUPED: list[Shape] = [
    Shape("a numbered title over the only row of each group", one_each("<p>{}</p>", ("Day 1", "Squats"), ("Day 2", "Bench")), "Plan", ["Squats", "Bench"]),
    Shape("a title with a colon", one_each("<p>{}</p>", ("To do:", "Docs"), ("Done:", "Logo")), "Plan", ["Docs"]),
    Shape("a title that is a button", one_each("<button>{}</button>", ("Kitchen", "Clean oven"), ("Garden", "Mow lawn")), "Plan", ["Clean oven"]),
    Shape("a title that is a <summary>", one_each("<summary>{}</summary>", ("Kitchen", "Clean oven"), ("Garden", "Mow lawn"), group=f"<details open>{GROUP}</details>".replace("<details open><div>", "<details open>").replace("</div></details>", "</details>")), "Plan", ["Clean oven"]),
    Shape("a title that can be edited", one_each("<input aria-label='Column name' value='{}'>", ("To do", "Docs"), ("Done", "Logo")), "Plan", ["Docs"]),
    Shape("a title that is the label of a box", one_each("<label><input type=checkbox> {}</label>", ("Day 1", "Squats"), ("Day 2", "Bench")), "Plan", ["Squats"]),
    Shape("a title of one letter, which the name begins with", one_each("<i>{}</i>", ("A", "Aaron Hill"), ("B", "Beth Cole")), "Plan", ["Aaron Hill"]),
    Shape("a title that is the initials of one name by chance", one_each("<i>{}</i>", ("HR", "Hanna Roth"), ("IT", "Bo Chan")), "Plan", ["Hanna Roth"]),
    Shape("the day of a calendar", one_each("<i>{}</i>", ("21", "Dentist"), ("23", "Retro")), "Plan", ["Dentist"]),
    Shape("a title that says the name of its row and more", one_each("<p>{}</p>", ("Squats day", "Squats"), ("Bench day", "Bench")), "Plan", ["Squats"]),
    Shape("Monday in two weeks, and Tuesday beside the first", "<h2>Plan</h2>" + "".join("<div>" + "".join(GROUP.format(f"<p>{day}</p>", name) for day, name in week) + "</div>" for week in ((("Mon", "Squats"), ("Tue", "Bench")), (("Mon", "Swim"),))), "Plan", ["Squats", "Swim"]),
    Shape("groups under headings, asked with none", "<h3>Kitchen</h3><div><p data-t='Clean oven'>Clean oven</p><button>Add</button></div><h3>Garden</h3><div><p>Mow lawn</p><button>Add</button></div>", "", ["Clean oven"]),
    Shape("a table of hours: the time is said before the names", "<h2>Week</h2><table><tr><td>9:00</td><td data-t=Maths>Maths</td><td>Art</td></tr><tr><td>10:00</td><td>French</td><td>Sport</td></tr></table>", "Week", ["Maths"]),
    Shape("a time before the name, another in each row", people("<div data-t='{0}'><i>{1}</i><p>{0}</p><button>Edit</button></div>", "08:00", "20:00"), "Team", ["Ann Lee"]),
    # what stands before the name and is no title
    Shape("a label that is the same in every row", "<h2>Loans</h2>" + each(f"<div data-t='N'><i>Name:</i> <b>N</b> <i>Balance:</i> <b>$B</b> {E}</div>"), "Loans", ["Car loan", "Boat loan"], "right"),
    Shape("a box to tick, a picture and the initials", people("<div data-t='{0}'><input type=checkbox aria-label='Select {0}'><img alt='Photo of {0}'><i>{1}</i><p>{0}</p><button>Edit</button></div>", "AL", "BC"), "Team", ["Ann Lee", "Bo Chan"], "right"),
    Shape("a sign that is another in each row", people("<div data-t='{0}'><i>{1}</i><p>{0}</p><button>Edit</button></div>", "✓", "★"), "Team", ["Ann Lee", "Bo Chan"], "right"),
]

# "There is no such row" was told of a list that has more rows than it shows.
ROWS = f"<div class=list>{CAR}{STU}</div>"
PAGER = "<div><span>1–2 of 9</span><button>Newer</button><button>Older</button></div>"
TABS = "<div role=tablist><button role=tab aria-selected=true>Open</button><button role=tab aria-selected=false>Paid</button></div>"

MORE: list[Shape] = [
    Shape("a pager in the line of the heading", f"<div class=top><h2>Saved loans</h2>{PAGER}</div>{ROWS}", "Saved loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("a pager between the heading and the list", f"<h2>Saved loans</h2>{PAGER}{ROWS}", "Saved loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("tabs in the line of the heading, one not open", f"<div class=top><h2>Saved loans</h2>{TABS}</div>{ROWS}", "Saved loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("tabs over the heading, one not open", f"{TABS}<div role=tabpanel>{LIST}</div>", "Saved loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("a button in the footer of the list's card", f"<section>{LIST}<footer><button>Load more</button></footer></section>", "Saved loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("the same, and the card is a <div>", f"<div class=card>{LIST}<footer><a href=#>1</a> <a href=#>2</a></footer></div>", "Saved loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("a group that is folded, and only its look says so", f"<h2>Saved loans</h2><button>Paid (1)</button><button>Open (2)</button>{ROWS}", "Saved loans", doubted=["Boat loan"]),
    # the page's own footer brings no rows
    Shape("the links in the footer of the page", f"{LIST}<footer><a href=#>Help</a><a href=#>Terms</a></footer>", "Saved loans", ["Car loan"], "right", gone=["Boat loan"]),
]


def cards(first: str, name: str, second: str = "<span>Amex Gold</span>") -> str:
    """Two cards that were saved. What the first one shows is written in `first`, and a person calls it `name`."""
    return f"<h2>Cards</h2><ul><li data-t='{name}'>{first}<button>Remove</button></li><li data-t='Amex Gold'>{second}<button>Remove</button></li></ul>"


# "There is no such row" was told of a name that is in sight, in other signs or in a picture.
SIGNS: list[Shape] = [
    *(Shape(f"the name with {what}", cards(f"<span>{said}</span>", name), "Cards", [name, "Amex Gold"], "right") for what, said, name in (
        ("an accent that is a sign of its own", "Cafe\u0301 card", "Caf\u00e9 card"),
        ("a hyphen that does not break the line", "E\u2011ticket", "E-ticket"),
        ("a dash", "Oslo \u2013 Rome", "Oslo - Rome"),
        ("a space that does not break the line", "Visa\u00a0Blue", "Visa Blue"),
        ("marks that nobody sees", "\u200eVisa Blue\u200e", "Visa Blue"),
        ("one sign for two letters", "Of\ufb01ce card", "Office card"),
    )),
    *(Shape(f"rows named by {what}", cards(f"{sign.format('Visa')}<span>ending 42</span>", name, f"{sign.format('Amex')}<span>ending 77</span>"), "Cards", [name]) for name in ("Visa", "Visa ending 42") for what, sign in (
        ("the label of a picture", "<svg role=img aria-label={}></svg>"), ("the title in a picture", "<svg><title>{}</title></svg>"), ("the title of a sign", "<i title={}></i>"))),
]


def things(*names: str) -> str:
    return "<ul>" + "".join(f"<li data-t='{name}'><span>{name}</span><button>Open</button></li>" for name in names) + "</ul>"


PAY = "<td><button>Pay</button></td>"


def titles(*names: str) -> str:
    return "<tr>" + "".join(f"<th>{name}</th>" for name in names) + "</tr>"


def line(name: str, more: str = "") -> str:
    return f"<tr data-t='{name}'><td>{name}</td><td>$8</td>{more}</tr>"


def by_role(table: str) -> str:
    """The same lines, of <div> elements that say what they are."""
    for tag, role in (("tr", "row"), ("th", "columnheader"), ("td", "cell")):
        table = re.sub(rf"<{tag}\b", f"<div role={role}", table).replace(f"</{tag}>", "</div>")
    return table


# A row was told to be under a heading that is another list's.
OTHER_HEADING: list[Shape] = [
    Shape("a heading whose number has one digit more", f"<h2>Order 1001</h2>{things('Lamp', 'Desk')}", "Order 100", doubted=["Lamp"]),
    Shape("the same with a digit in an element of its own", f"<h2>Order 100<b>1</b></h2>{things('Lamp', 'Desk')}", "Order 100", doubted=["Lamp"]),
    Shape("a version that begins like another", f"<h2>Version 2.10</h2>{things('Lamp', 'Desk')}", "Version 2.1", doubted=["Lamp"]),
    Shape("a heading that goes on with a number behind a letter", f"<h2>Vitamin B 12</h2>{things('Liver', 'Eggs')}", "Vitamin B", doubted=["Liver"]),
    # a count behind the heading is the page's
    Shape("a count in brackets behind a number", f"<h2>Order 100 (2)</h2>{things('Lamp', 'Desk')}", "Order 100", ["Lamp", "Desk"], "right"),
    Shape("a count in an element of its own", f"<h2>Lamps<b>2</b></h2>{things('Lamp', 'Desk')}", "Lamps", ["Lamp", "Desk"], "right"),
    # a title between the heading and the list, with something beside it
    Shape("a title and a count over the next list", f"<h2>Active</h2><p>All done, well done!</p><div><span>Completed</span><span>3 items</span></div>{things('Call mum', 'Feed cat')}", "Active", doubted=["Call mum"]),
    Shape("a title and a description over the next list (shadcn)", f"<h2>Open loans</h2><p>You have no open loans.</p><div><div><div>Closed loans</div><div>Loans you have paid back</div></div>{things('Car loan', 'Boat loan')}</div>", "Open loans", doubted=["Car loan"]),
    *(Shape(f"a title drawn like the rows, {what}", "<h2>Open invoices</h2>" + "".join(f"<div class=r data-t='{n}'><span>{n}</span><span>{a}</span>{b}</div>" for n, a, b in (("INV-A", "$10", first), ("Paid invoices", "2 in total", ""), ("INV-C", "$30", then))), "Open invoices", ["INV-A"], doubted=["INV-C"]) for what, first, then in (
        ("and the rows have a button", "<button>Open</button>", "<button>Open</button>"), ("and each part has its own", "<button>Pay</button>", "<button>Refund</button>"), ("and no row has a button", "", ""))),
    Shape("a second row of column titles", "<h2>Open loans</h2><table><tr><th>Open</th><th>Balance</th></tr><tr data-t='Car loan'><td>Car loan</td><td>$8</td></tr><tr><th>Paid back</th><th>Balance</th></tr><tr><td>Boat loan</td><td>$9</td></tr></table>", "Open loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("the same with a button in each row", f"<h2>Open loans</h2><table>{titles('Open', 'Balance', '')}{line('Car loan', PAY)}{titles('Paid back', 'Balance', '')}{line('Boat loan', PAY)}</table>", "Open loans", ["Car loan"], doubted=["Boat loan"]),
    Shape("the same below a <thead>", f"<h2>Open loans</h2><table><thead>{titles('Open', 'Balance')}</thead><tbody>{line('Car loan')}{line('Van loan')}{titles('Paid back', 'Balance')}{line('Boat loan')}</tbody></table>", "Open loans", ["Car loan", "Van loan"], doubted=["Boat loan"]),
    Shape("the same by roles", f"<h2>Open loans</h2><div role=table>{by_role(titles('Open', 'Balance') + line('Car loan') + titles('Paid back', 'Balance') + line('Boat loan'))}</div>", "Open loans", ["Car loan"], doubted=["Boat loan"]),
    # a long table says its titles again, and that begins no other list
    Shape("the same column titles once more", f"<h2>Loans</h2><table>{titles('Loan', 'Balance')}{line('Car loan')}{titles('Loan', 'Balance')}{line('Boat loan')}</table>", "Loans", ["Car loan", "Boat loan"], "right"),
    Shape("the titles of the <thead> once more", f"<h2>Loans</h2><table><thead>{titles('Loan', 'Balance')}</thead><tbody>{line('Car loan')}{titles('Loan', 'Balance')}{line('Boat loan')}</tbody></table>", "Loans", ["Car loan", "Boat loan"], "right"),
    Shape("the titles once more, by roles", f"<h2>Loans</h2><div role=table>{by_role(titles('Loan', 'Balance') + line('Car loan') + titles('Loan', 'Balance') + line('Boat loan'))}</div>", "Loans", ["Car loan", "Boat loan"], "open"),
    Shape("the next list, titled by a sentence that ends in a colon", "<h2>Open loans</h2><p>You have no open loans. These are paid back:</p><ul><li>Car loan <button>Show</button></li></ul>", "Open loans", doubted=["Car loan"]),
    Shape("a sentence for the empty list, and one over the next", "<h2>Open loans</h2><p>You have no open loans.</p><p>These you have paid back already.</p><ul><li>Car loan <button>Show</button></li></ul>", "Open loans", doubted=["Car loan"]),
    Shape("a sentence for the empty list, and a button over the next", "<h2>Open loans</h2><p>You have no open loans.</p><button>Paid loans</button><ul><li>Car loan <button>Show</button></li></ul>", "Open loans", doubted=["Car loan"]),
    # a heading of what stands in one block with it, and the list is beside that block
    Shape("a filter with a heading, beside the list", f"<div><div class=side><h3>Brand</h3><label><input type=checkbox> Acme</label><label><input type=checkbox> Globex</label></div><div>{things('Blue mug', 'Red mug')}</div></div>", "Brand", doubted=["Blue mug"]),
    Shape("a menu with a heading, beside the list", f"<div><div class=side><h3>Topics</h3><ul><li><a href=#>News</a></li><li><a href=#>Sport</a></li></ul></div><div>{things('Blue mug', 'Red mug')}</div></div>", "Topics", doubted=["Blue mug"]),
    # rows between the heading and the row that say other things
    Shape("a line of a table with no button, over one that has it", "<h2>Members</h2><table>" + "".join(f"<tr data-t='{n}'><td>{n}</td><td>{r}</td><td>{b}</td></tr>" for n, r, b in (("Ann Lee", "Owner", ""), ("Bo Chan", "Viewer", "<button>Remove</button>"))) + "</table>", "Members", ["Ann Lee", "Bo Chan"], "open"),
    Shape("rows of a name and a word, and nothing is the same in two", "<h2>Team</h2>" + "".join(f"<div class=c data-t='{n}'><b>{n}</b><i>{t}</i></div>" for n, t in (("Ann Lee", "Design"), ("Bo Chan", "Sales"), ("Cy Diaz", "Support"))), "Team", ["Ann Lee", "Bo Chan", "Cy Diaz"], "open"),
    Shape("the menu in the header of the page, beside its heading", f"<header><h1>Loans</h1><nav><ul><li><a href=#>Home</a></li><li><a href=#>Help</a></li></ul></nav></header>{things('Car loan', 'Boat loan')}", "Loans", ["Car loan", "Boat loan"], "right"),
]

# Of two rows with one name, one was told as the only one: a word stands before the name of the other.
TWINS: list[Shape] = [
    Shape("a badge before the name of the other", "<h2>Money</h2><div><div class=r><i>Pending</i><span>Coffee shop</span><i>$4</i></div><div class=r><span>Coffee shop</span><i>$5</i></div><div class=r data-t=Salary><span>Salary</span><i>$9</i></div></div>", "Money", ["Salary"], doubted=["Coffee shop"]),
    Shape("a draft and its twin", "<h2>Posts</h2><ul><li><a href=#>Hello world</a> <button>Edit</button></li><li><b>Draft</b> <a href=#>Hello world</a> <button>Edit</button></li></ul>", "Posts", doubted=["Hello world"]),
    Shape("the same in one cell of a table", "<h2>Files</h2><table><tr><td><span>report</span></td><td>2 MB</td></tr><tr><td><b>New</b> <span>report</span></td><td>3 MB</td></tr></table>", "Files", doubted=["report"]),
    Shape("a project, and a task in it with its name", "<h2>Projects</h2><ul><li><b>Website</b><ul><li>Website <button>Done</button></li><li>Logo <button>Done</button></li></ul></li><li><b>App</b><ul><li>Icon <button>Done</button></li></ul></li></ul>", "Projects", doubted=["Website"]),
    # in another column it is no row of that name
    Shape("the manager of another person has a row too", "<h2>People</h2><table>" + "".join(f"<tr data-t='{n}'><td>{n}</td><td>{m}</td></tr>" for n, m in (("Ann Lee", "Bo Chan"), ("Cy Diaz", "Ann Lee"))) + "</table>", "People", ["Ann Lee", "Cy Diaz"], "open"),
]

# A button or a link over the list was told to be the row that is not in the list now.
SPENT = "<div class=list>" + "".join(f"<div class=row data-t='{n}'><span>{n}</span><span>${a}</span><button>Delete</button></div>" for n, a in (("Food", 200), ("Rent", 900), ("Travel", 90))) + "</div>"
OVER = {
    "buttons": "<div>" + "".join(f"<button>{n}</button>" for n in ("Food", "Rent", "Travel")) + "</div>",
    "links": "<div>" + "".join(f"<a href=#>{n}</a>" for n in ("Food", "Rent", "Travel")) + "</div>",
    "links in a list": "<ul>" + "".join(f"<li><a href=#>{n}</a></li>" for n in ("Food", "Rent", "Travel")) + "</ul>",
    "links with a count": "<ul>" + "".join(f"<li><a href=#>{n}</a> <i>3</i></li>" for n in ("Food", "Rent", "Travel")) + "</ul>",
    "tabs": "<div role=tablist>" + "".join(f"<button role=tab>{n}</button>" for n in ("Food", "Rent", "Travel")) + "</div>",
}

CHIPS: list[Shape] = [
    *(Shape(f"{what} over the list say its names, and a row is deleted", f"<h2>Money</h2>{over}{SPENT}", "Money", ["Rent"], doubted=["Food"], act=FIRST + ".remove()") for what, over in OVER.items()),
    *(Shape(f"{what} over a list that is empty now", f"<h2>Money</h2>{over}<div class=list><p>There is nothing here yet.</p></div>", "Money", doubted=["Food"]) for what, over in OVER.items()),
    Shape("buttons over the list say its names", f"<h2>Money</h2>{OVER['buttons']}{SPENT}", "Money", ["Food", "Rent"], "open"),
    Shape("rows named by a link, with a button, and a text below the list", "<h2>Loans</h2><ul>" + each(f"<li data-t='N'><a href=#>N</a> {E}</li>") + "</ul><p>Two in total</p>", "Loans", ["Car loan", "Boat loan"], "right"),
    Shape("a list of links with nothing below it", "<h2>Loans</h2><ul>" + each("<li data-t='N'><a href=#>N</a></li>") + "</ul>", "Loans", ["Car loan", "Boat loan"], "open"),
]

# What looks like a name, a row or a list in sight, and is none.
LINES = "<div class=list>{}</div>"
PANEL = "<div class='row p4 open' data-t='Car loan'><span>Next payment</span><span>$200</span><button>Pay now</button></div>"
DETAILS = "<div class='row p4' data-t='{0}'><span>{0}</span><span>${1}</span><button>Details</button></div>"
CHORES = "<h2>Chores</h2><button aria-label=Toggle>x</button><div class=wrap style='overflow:hidden{}'>" + each(f"<div class=row data-t='N'><span>N</span><span>$B</span>{E}</div>") + "</div>"

LOOKALIKES: list[Shape] = [
    Shape("two bare names, one below the other", "<h2>Guests</h2>" + LINES.format("".join(f"<div data-t={n}>{n}</div>" for n in ("Anna", "Maria", "Bo"))), "Guests", ["Anna", "Maria"], gone=["Anna Maria"]),
    Shape("the last word of a row and the first of the next", "<h2>Drinks</h2>" + LINES.format("".join(f"<div class=r data-t={n}><span>{n}</span><span>{k}</span></div>" for n, k in (("Cup", "Red"), ("Wine", "Dry"), ("Beer", "Cold")))), "Drinks", ["Cup", "Wine"], gone=["Red Wine"]),
    Shape("the last word of the header line and a number", "<h2>Bookings</h2>" + LINES.format("<div class=r><span>Guest</span><span>Room</span></div><div class=r><span>12</span><span>Ann Lee</span></div><div class=r><span>14</span><span>Bo Chan</span></div>"), "Bookings", gone=["Room 12"]),
    Shape("a panel below the row, drawn like one", "<h2>Loans</h2>" + LINES.format(DETAILS.format("Car loan", "8,000") + PANEL + DETAILS.format("Boat loan", "3,000")), "Loans", ["Car loan", "Boat loan"]),
    Shape("such a panel opens", "<h2>Loans</h2>" + LINES.format(DETAILS.format("Car loan", "8,000") + DETAILS.format("Boat loan", "3,000")), "Loans", ["Car loan", "Boat loan"], act=f"{FIRST}.insertAdjacentHTML('afterend', `{PANEL}`)"),
    Shape("a list that is folded by its height", CHORES.format(";max-height:0"), "Chores", doubted=["Car loan"]),
    Shape("such a list is folded", CHORES.format(""), "Chores", doubted=["Car loan"], act="document.querySelector('.wrap').style.maxHeight = '0'"),
    Shape("a line of names, and nothing marks them", "<h2>Seats</h2>" + "".join(f"<div><span data-t='{a}'>{a}</span><span data-t='{b}'>{b}</span></div>" for a, b in (("Ann Lee", "Bo Chan"), ("Cy Diaz", "Di Evans"))), "Seats", ["Ann Lee", "Bo Chan"]),
]

# A button names the first of two things in a block, and nothing marks where the second begins (#437). "1 goals" of the Tigers was
# told of the Lions: the button said whose block it is, and the lines beside the name were taken for the row's own.
def two_in_one(title: str, *pairs: tuple[str, ...], button: str = "Remove", tag: str = "p") -> str:
    """Each block: lines of the first thing, "|", lines of the second, and a button that names the first. The first line is the name."""
    out = ""
    for lines in pairs:
        cut = lines.index("|")
        parts = (lines[:cut], lines[cut + 1 :])
        out += "<div class=row>" + "".join(f"<{tag} data-t='{part[0]}'>{line}</{tag}>" for part in parts for line in part)
        out += f"<button data-t='{lines[0]}'>{button} {lines[0]}</button></div>"
    return f"<h2>{title}</h2><div class=list>{out}</div>"


SHARED: list[Shape] = [
    Shape("a match, and a goal for one side", two_in_one("Fixtures", ("Lions", "0 goals", "|", "Tigers", "1 goals"), ("Bears", "2 goals", "|", "Wolves", "3 goals"), button="Goal for"), "Fixtures", ["Lions", "Tigers", "Bears"]),
    Shape("two seats, and one can be freed", two_in_one("Seats", ("Anna", "|", "Bert"), ("Carl", "|", "Dora")), "Seats", ["Anna", "Bert", "Carl"]),
    Shape("two rooms with a number", two_in_one("Rooms", ("Room 12", "2 guests", "|", "Room 14", "1 guest"), ("Room 21", "3 guests", "|", "Room 23", "4 guests")), "Rooms", ["Room 12", "Room 21"]),
    Shape("two rooms, and a name before them", two_in_one("Rooms", ("Attic", "|", "Room 14"), ("Cellar", "|", "Room 23")), "Rooms", ["Attic", "Cellar"]),
    Shape("two medicines with a dose", two_in_one("Medicines", ("Aspirin", "|", "Iron 5 mg"), ("Statin", "|", "Iron 10 mg"), button="Stop"), "Medicines", ["Aspirin", "Statin"]),
    Shape("two medicines with a dose in both names", two_in_one("Medicines", ("Aspirin 100 mg", "|", "Iron 5 mg"), ("Statin 20 mg", "|", "Zinc 10 mg"), button="Stop"), "Medicines", ["Aspirin 100 mg", "Statin 20 mg"]),
    Shape("two vitamins", two_in_one("Supplements", ("Iron", "|", "Vitamin B12"), ("Zinc", "|", "Vitamin B6")), "Supplements", ["Iron", "Zinc"]),
    Shape("a dish and its side, each with a price", two_in_one("Menu", ("Soup", "$4", "|", "Bread", "$2"), ("Salad", "$6", "|", "Toast", "$3"), button="Add"), "Menu", ["Soup", "Bread", "Salad"]),
    Shape("the same, the price in the name", two_in_one("Menu", ("Soup $4", "|", "Bread $2"), ("Salad $6", "|", "Toast $3"), button="Add"), "Menu", ["Soup $4", "Salad $6"]),
    Shape("two accounts with a balance each", two_in_one("Accounts", ("Checking", "Balance $500", "|", "Savings", "Balance $900"), ("Joint", "Balance $20", "|", "Holiday", "Balance $70"), button="Close"), "Accounts", ["Checking", "Savings", "Joint"]),
    Shape("two accounts, and the second has no name", two_in_one("Accounts", ("Checking", "Balance $500", "|", "Balance $900"), ("Joint", "Balance $20", "|", "Balance $70"), button="Close"), "Accounts", ["Checking", "Joint"]),
    Shape("two stocks with a change in percent", two_in_one("Stocks", ("Acme", "+2%", "|", "Globex", "-1%"), ("Initech", "+4%", "|", "Umbrella", "-3%"), button="Sell"), "Stocks", ["Acme", "Initech"]),
    Shape("a flight and the one back", two_in_one("Trips", ("Paris", "Mon 08:00", "|", "Oslo", "Fri 19:30"), ("Rome", "Tue 07:15", "|", "Bern", "Sat 12:00"), button="Cancel"), "Trips", ["Paris", "Oslo", "Rome"]),
    Shape("a project and its tasks", two_in_one("Projects", ("Kitchen", "|", "Paint", "Sink"), ("Garden", "|", "Mow", "Prune"), button="Delete"), "Projects", ["Kitchen", "Paint", "Garden"]),
    Shape("a shift and who works it", two_in_one("Shifts", ("Early", "|", "Ann Lee", "Bo Chan"), ("Late", "|", "Cy Diaz", "Di Evans"), button="Clear"), "Shifts", ["Early", "Ann Lee", "Late"]),
    Shape("a mail and the reply to it", two_in_one("Inbox", ("Lunch on Friday?", "|", "Sure, see you there"), ("Invoice for May", "|", "Paid, thank you"), button="Archive"), "Inbox", ["Lunch on Friday?", "Invoice for May"]),
    Shape("two files with a size", two_in_one("Files", ("Plan", "2 MB", "|", "Budget", "3 MB"), ("Notes", "1 MB", "|", "Photo", "9 MB"), button="Delete"), "Files", ["Plan", "Budget", "Notes"]),
    Shape("two lessons, as <div>", two_in_one("Monday", ("Maths", "Room 4", "|", "Music", "Room 9"), ("Art", "Room 2", "|", "Sport", "Gym"), button="Skip", tag="div"), "Monday", ["Maths", "Music", "Art"]),
    Shape("two songs, as <h3>", two_in_one("Songs", ("Blue", "|", "Green"), ("Red", "|", "Black"), button="Play", tag="h3"), "Songs", ["Blue", "Red"]),
    Shape("two players, and one has no name yet", two_in_one("Games", ("Anna", "|", "Player 2"), ("Carl", "|", "Player 4")), "Games", ["Anna", "Carl"]),
]

ATTACKS = TAKEN + DENIED + INVENTED + NOT_GONE + REDRAWN + CLICKED + UNSEEN + GROUPED + MORE + SIGNS + OTHER_HEADING + TWINS + CHIPS + LOOKALIKES + SHARED

# Something false is told of these, and it is known: nothing in the page tells them from what they are taken for. A page
# goes up into the others when the rule learns to refuse it, and test_rows.py says so when one does. Each says what a check
# that is drafted on such a page would do with it.
KNOWN: list[Shape] = [
    # The name is the first text of a row that can be one, and here the second is. The outline offers the name, and what is
    # told is the one block that says it: nothing of another row.
    Shape("a line over the title says the name of a row that is not there", "<h2>Loans</h2><ul><li><p>Car loan</p><b>Boat loan</b><button>Edit</button></li><li><p>For the house</p><b>Home loan</b><button>Edit</button></li></ul>", "Loans", doubted=["Car loan"]),
    # Parts of one thing are drawn like the rows of a list, and nothing else is in the list. The false answer is "not in the
    # row": a check that wants something in it fails, and none passes.
    Shape("one row in two halves that look like two rows", '<h2>Trips</h2><div class=list><div class=r data-t="Paris trip"><div class=half><b>Paris trip</b><button>Open</button><button>Delete</button></div><div class=half><b>Oslo</b><button>Open</button><button>Delete</button></div></div></div>', "Trips", ["Paris trip"]),
    Shape("two like blocks for each person", "<h2>People</h2><div>" + "".join(f"<div class=l data-t='{n}'><p>{n}</p><a href=#>Call</a></div><div class=l data-t='{n}'><p>{m}</p><a href=#>Call</a></div>" for n, m in (("Ann Lee", "Her mother"), ("Bo Chan", "His father"))) + "</div>", "People", ["Ann Lee", "Bo Chan"]),
    # A list of one row has a button or a total, and no title: it is drawn like a row that has them. A check can reach these.
    # What it then reads or presses is of the list that has only this row, and never another row's.
    Shape("columns with no title and one card in each", "<h2>Board</h2>" + "".join(f"<div class=col><div class=card data-t={n}><p>{n}</p></div><button>Add card</button></div>" for n in ("Docs", "Logo")), "Board", ["Docs"]),
    Shape("panels with one setting and a button in each", "<h2>Access</h2>" + "".join(f"<div class=box><div class=r data-t='{n}'><span>{n}</span><input type=checkbox></div><button>Save</button></div>" for n in ("Read files", "Write files")), "Access", ["Read files"]),
    Shape("one bare name and the total of its list", "<h2>Loans</h2><div><p class=n data-t='Car loan'>Car loan</p><p class=t>Total $8,000</p></div>", "Loans", ["Car loan"]),
    # The list of the heading is not drawn and nothing says that it is empty. What stands over the next one is a sentence,
    # as a description of the list is, and only its meaning tells. A check can reach this one, and it would pass on a row of
    # the wrong list: only the person who approves it reads the sentence.
    Shape("the next list, titled by a sentence", "<h2>Open loans</h2><p>These you have paid back already.</p><ul><li>Car loan <button>Show</button></li></ul>", "Open loans", doubted=["Car loan"]),
    # A second row of column titles, and only bold type says that it is one: so does a mail that nobody has read. A check
    # can reach this one too, and only the person who approves it sees which list the row is in.
    Shape("a second row of column titles that are cells in bold", f"<h2>Open loans</h2><table>{titles('Open', 'Balance')}{line('Car loan')}<tr><td><b>Paid back</b></td><td><b>Balance</b></td></tr>{line('Boat loan')}</table>", "Open loans", doubted=["Boat loan"]),
    # The row is not drawn, and nothing in the page says that rows are missing. A check may say "gone" only of a row it found
    # on this page before, and what was drawn then is drawn again.
    Shape("a list that loads more at its end", f"<h2>Saved loans</h2><div class=list>{CAR}{STU}</div>", "Saved loans", doubted=["Boat loan"]),
    # A row that says it was deleted has the markup of a row in another state. The false answer is "it is there": a check on
    # the delete fails, and passes when it asks again after a reload, where that line is not drawn.
    Shape("a deleted row that can be brought back", "<h2>Playlists</h2><div class=list>" + "".join(f"<div class=row data-t='{n}'><span>{n}</span><span>{k} songs</span><button>Delete</button></div>" for n, k in (("Focus", 18), ("Road trip", 42), ("Sleep", 9))) + "</div>", "Playlists", doubted=["Focus"], act=FIRST + ".innerHTML = '<span>Focus</span><span>deleted</span><button>Undo</button>'"),
]
