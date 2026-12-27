"""The pages a run opens again after its pass, in an app whose data the checks have changed by then (graph/look.py).

A check that empties a cart leaves an empty cart behind, and one that deletes a post leaves an address with nothing at it. The
app had both before the change. So what the pages show then is the change's only where the change itself says so, unless
``[app] reset`` put the data back, the checks only opened pages, or the page says what it said before.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from contexer.agents import ScriptedAgent
from tests.test_graph_look import _graph, _made, _members, _shows, _start

pytestmark = pytest.mark.anyio

SHOP = '''
import http.server, json, pathlib, sys
HERE = pathlib.Path(__file__).parent
DATA = HERE / "data.json"
HEAD = """<!doctype html><html lang=en><head><meta charset=utf-8><title>Shop</title><link rel=icon href=data:,><link rel=stylesheet href=/shop.css>
</head><body><main>"""

class App(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, status, body, kind="text/html; charset=utf-8", **more):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body.encode())))
        for name, value in more.items(): self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body.encode())
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        data = json.loads(DATA.read_text())
        if self.path == "/clear": data["cart"] = []
        if self.path == "/posts/hello": data["posts"].remove("hello")
        DATA.write_text(json.dumps(data))
        self.send(303, "", Location="/done")
    def do_GET(self):
        part, data = (HERE / "part.html").read_text(), json.loads(DATA.read_text())
        if self.path == "/shop.css": return self.send(200, (HERE / "shop.css").read_text(), "text/css")
        if self.path == "/":
            rows = "".join("<p class=row>" + one + "</p>" for one in data["cart"]) or "<p class=empty>Your cart is empty</p>"
            return self.send(200, HEAD + "<h1>Your cart</h1><p class=note>Delivered by Friday</p>" + rows)
        if self.path == "/checkout":
            return self.send(200, HEAD + "<h1>Checkout</h1>" + part + "<form method=post action=/clear><button>Clear the cart</button></form>")
        if self.path == "/posts/hello" and "hello" in data["posts"]:
            return self.send(200, HEAD + "<h1>Hello</h1>" + part + "<form method=post action=/posts/hello><button>Delete</button></form>")
        if self.path == "/done": return self.send(200, HEAD + "<h1>Done</h1>" + part)
        self.send(404, HEAD + "<h1>Not found</h1>")

http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), App).serve_forever()
'''
CSS = "body { background: #fff; color: #111; } .empty { color: #ccc; } .note { color: #333; } button { padding: 16px; }\n"
DATA = json.dumps({"cart": ["Milk"], "posts": ["hello"]})
NEW = {"part.html": "<p>All new</p>"}


def _presses(path: str, button: str) -> dict[str, Any]:
    return {
        "steps": [{"action": "goto", "value": path}, {"action": "click", "target": {"role": "button", "name": button}}],
        "expect": [{"kind": "visible", "target": {"text": "All new"}}, {"kind": "url", "contains": "/done"}],
    }


CLEAR, DELETE = _presses("/checkout", "Clear the cart"), _presses("/posts/hello", "Delete")


async def _run(root: Path, check: dict[str, Any], turns: list[Any], *, reset: bool = False, named: bool = False, **settings: Any) -> Any:
    project = root / "shop"
    project.mkdir()
    puts_it_back = f"'\"{Path(sys.executable).as_posix()}\" reset.py'\n"
    more = (f"reset = {puts_it_back}" if reset else "") + (f"\n[app.data]\nfull = {puts_it_back}" if named else "")
    for name, text in {
        "app.py": SHOP, "shop.css": CSS, "part.html": "<p>old</p>", "data.json": DATA, ".gitignore": "data.json\n",
        "reset.py": f"import pathlib\npathlib.Path('data.json').write_text({DATA!r})\n", "contexer.toml": f"[app]\n{_start('app.py')}{more}",
    }.items():  # fmt: skip
        (project / name).write_text(text, encoding="utf-8")
    outcome = await _graph(project, ScriptedAgent(turns), **settings).run(_made(project, {"new": check}))
    assert outcome.terminal == "succeeded" and outcome.look is not None, outcome.reason
    return outcome


def _said(outcome: Any) -> list[tuple[str, str]]:
    return [(found.rule or found.said, found.seen) for found in outcome.look.found]


@pytest.mark.parametrize("named", [False, True], ids=["no command", "[app.data] only, which puts nothing back by itself"])
async def test_an_item_that_a_check_deleted_is_not_a_page_the_change_took_away(named: bool, tmp_path: Path) -> None:
    outcome = await _run(tmp_path, DELETE, [NEW], named=named)
    assert _said(outcome) == [] and outcome.look.rest >= 1  # and the start page was opened again


async def test_what_the_app_shows_after_a_check_is_as_old_as_the_app(tmp_path: Path) -> None:
    """The cart is empty since the check, and the pale line that says so was there before the change. No turn is spent on it."""
    outcome = await _run(tmp_path, CLEAR, [NEW, NEW, NEW], look="repair")
    assert _said(outcome) == [] and len(outcome.attempts) == 1
    assert outcome.look.unclear >= 1  # it is counted among what cannot be told


@pytest.mark.parametrize(
    ("check", "reset"), [(DELETE, False), (CLEAR, True)], ids=["what the check changed is not on the page", "the data is put back"]
)
async def test_a_text_that_the_change_made_pale_is_said_where_the_page_says_what_it_said(check: dict[str, Any], reset: bool, tmp_path: Path) -> None:
    turn = {**NEW, "shop.css": CSS.replace("#333", "#ddd")}
    [(rule, seen)] = _said(await _run(tmp_path, check, [turn], reset=reset))
    assert rule == "low-contrast" and "Delivered by Friday" in seen


OUT = {"steps": [{"action": "goto", "value": "/logout"}, {"action": "goto", "value": "/public"}], "expect": [{"kind": "visible", "target": {"text": "For everyone"}}]}


async def test_a_page_that_signs_out_costs_no_sign_in_that_the_repair_needs(tmp_path: Path) -> None:
    """The app lets three through: the run's first one, and one for each of two replays."""
    project = _members(tmp_path, 3)
    app = (project / "app.py").read_text(encoding="utf-8")
    known = '        if self.path == "/public":'
    out = '        if self.path == "/logout":\n            return self.send(302, "", Set_Cookie="s=; Path=/; Max-Age=0", Location="/login")\n'
    assert app.count(known) == 1
    (project / "app.py").write_text(app.replace(known, out + known), encoding="utf-8")
    slop = "<p>All new</p><a href=/ style='display:inline-block;padding:16px 32px;color:#fff;background:linear-gradient(90deg,#7c3aed,#db2777)'>Get started</a>"
    agent = ScriptedAgent([{"part.html": slop}, {"part.html": "<p>All new</p>"}])
    outcome = await _graph(project, agent, look="repair").run(_made(project, {"new": _shows("/start", "All new"), "out": OUT}))
    assert outcome.terminal == "succeeded" and outcome.best_attempt == 2, outcome.reason
    assert (tmp_path / "sign-ins.txt").read_text(encoding="utf-8") == "xxx"
