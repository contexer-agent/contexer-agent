"""A long settings page whose last part is what the goal is about, as on the app of issues #351, #404, #405 and #409.

Two rows made of plain blocks, no role and no test id; a form without a ``<form>`` whose date field has no name; and
before them so many other fields that the first 4,000 characters of the page's outline end above the rows.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

GOAL = (
    'In "Saved loans", let me correct a loan I saved. Each saved loan has an "Edit" button that opens its values in a form '
    'with "Save" and "Cancel". Save updates that loan only and the new values are still there after reloading the page. '
    "Cancel closes the form and changes nothing. A loan amount that is empty, zero or negative is not saved and shows "
    '"Enter an amount greater than 0.".'
)
CAR = ("Car loan", "Balance $8,000 | Rate 4.5%", "Monthly payment $150 | First payment 2027-01-15")
STUDENT = ("Student loan", "Balance $20,000 | Rate 6%", "Deferred or grace period | First payment 2027-01-15")
SEED = "INSERT INTO loans VALUES ('Car loan', 8000, 4.5), ('Student loan', 20000, 6);\n"

_COUNTRIES = [f"Country number {n}" for n in range(1, 61)]
_FIELDS = ["Full name", "Street", "House number", "Postal code", "Phone number", "Employer", "Job title", "Bank branch"] + [
    f"{part} of the {of}" for of in ("first reference", "second reference", "guarantor", "adviser") for part in ("Name", "Street", "Phone number", "Remarks")
]
STYLE = "<style>.row{display:flex;justify-content:space-between;margin:6px 0} label{display:block} p{margin:0}</style>"


def _field(name: str, n: int) -> str:
    return f'<label for="f{n}">{name}</label><input id="f{n}" placeholder="Your {name.lower()}">'


def row(loan: tuple[str, str, str]) -> str:
    name, *lines = loan
    said = "".join(f"<p>{line}</p>" for line in lines)
    return f'<div class="row"><div><p>{name}</p>{said}</div><button type="button" aria-label="Delete {name}">x</button></div>'


def page(loans: str = row(CAR) + row(STUDENT), script: str = "") -> str:
    """The whole page: ``loans`` is what the list holds, ``script`` what the page runs."""
    options = "".join(f"<option>{name}</option>" for name in _COUNTRIES)
    fields = "".join(_field(name, n) for n, name in enumerate(_FIELDS))
    return (
        f"<!doctype html><html lang='en'><head><title>Profile</title>{STYLE}</head><body>"
        "<header><nav><a href='index.html'>Overview</a> <a href='saved.html'>Saved searches</a></nav></header><main>"
        "<h1>Profile settings</h1><h2>About you</h2>"
        f'<label for="country">Country</label><select id="country">{options}</select>{fields}'
        "<h2>Quick add loan</h2>"
        '<input placeholder="Loan name"><input type="number" placeholder="Loan amount"><input type="number" placeholder="Interest rate (%)">'
        '<input type="number" placeholder="Monthly payment (0 if deferred)"><input type="date"><button type="button">Add loan</button>'
        f'<div><h2>Saved loans</h2><span>2 total</span></div><div id="loans">{loans}</div>'
        f"<button type='button'>Save profile</button></main><script>{script}</script></body></html>"
    )


# An "Edit" button on the first row that opens its form under it and saves what is typed.
_EDIT = (
    "const car=document.querySelector('#loans .row');const b=document.createElement('button');b.textContent='Edit Car loan';car.append(b);"
    "b.onclick=()=>{const f=document.createElement('div');f.innerHTML='<label>Loan name <input id=n></label><label>Loan amount <input id=a></label>"
    "<label>Interest rate <input id=r></label><button id=s>Save</button>';car.after(f);"
    "f.querySelector('#s').onclick=()=>{const p=car.querySelectorAll('p');p[0].textContent=f.querySelector('#n').value;"
    "p[1].textContent='Balance $'+Number(f.querySelector('#a').value).toLocaleString('en-US')+' | Rate '+f.querySelector('#r').value+'%';f.remove()}}"
)


def with_edit(rate: str = "6%", script: str = _EDIT) -> str:
    """The page as the goal wants it, with a student loan that says ``rate``."""
    return page(row(CAR) + row((STUDENT[0], f"Balance $20,000 | Rate {rate}", STUDENT[2])), script)


def project(root: Path, html: str | None = None) -> Path:
    """The page as an app with a reset command that names the file with its rows."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.html").write_text(html or page(), encoding="utf-8")
    (root / "seed.sql").write_text(SEED, encoding="utf-8")
    (root / "reset.py").write_text("print('ok')\n", encoding="utf-8")
    (root / "contexer.toml").write_text(f"[app]\nreset = '\"{sys.executable}\" reset.py seed.sql'\n", encoding="utf-8")
    return root


def check(check_id: str, description: str, steps: list[dict[str, Any]], expect: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": check_id, "description": description, "check": {"steps": steps, "expect": expect}}


def shows(text: str) -> dict[str, Any]:
    return {"kind": "visible", "target": {"text": text}}


OPEN = {"action": "click", "target": {"role": "button", "name": "Edit Car loan"}}
SAVE = {"action": "click", "target": {"role": "button", "name": "Save"}}


def fill(label: str, value: str) -> dict[str, Any]:
    return {"action": "fill", "target": {"label": label}, "value": value}
