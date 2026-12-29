"""An order check passes when nothing is sorted, in a list where the items were in that order already (issue 367).

Seen live: for "pinned entries are listed before the others" the drafted check added two entries, pinned the second and
expected ascending order. The guestbook lists the newest entry first, so the order was there before the pin, and the same
app with no sorting at all was verified 6 of 6. The flag of #322 knew only a list that puts new items last.

With two items the order is always there in one of the two kinds of list, so one such check alone is flagged. Two checks that
add them in opposite ways prove it for both, when each orders only the items it added: over every item of an app that keeps its
rows, each reads the other's as well and a right app fails. Code changes no check.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import run_cli
from contexer.contract import Contract, ContractStore
from contexer.contract.lint import check_flags, contract_flags
from contexer.contract.owndata import ORDER_ALREADY, order_flags
from contexer.contract.sendback import notes, settle
from contexer.contract.store import AUTOMATIC_APPROVAL
from contexer.crew.intent import run_intent
from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer
from contexer.workflow.criteria import CHECK_DSL_GUIDE
from tests.fakes import AgentScript, ScriptedChatModel, submit

GOAL = "Let me pin an entry with a 'Pin' button. Pinned entries are listed before the others."

PAGE = """<!doctype html><html><head><title>Guestbook</title><link rel="icon" href="data:,"></head><body>
<h1>Guestbook</h1><label>Name <input id="name"></label><button id="sign">Sign</button><ul id="list"></ul>
<script>
const entries = [];
const show = () => {
  const shown = NEWEST_FIRST ? [...entries].reverse() : [...entries];
  if (SORTS) shown.sort((a, b) => b.pinned - a.pinned);
  document.querySelector("#list").replaceChildren(...shown.map((entry) => {
    const item = document.createElement("li"), pin = document.createElement("button");
    item.setAttribute("aria-label", entry.name);
    pin.textContent = entry.pinned ? "Unpin" : "Pin";
    pin.onclick = () => { entry.pinned = !entry.pinned; show(); };
    item.append(entry.name + " ", pin);
    return item;
  }));
};
document.querySelector("#sign").onclick = () => {
  entries.push({ name: document.querySelector("#name").value, pinned: false });
  show();
};
</script></body></html>
"""


def _page(*, newest_first: bool, sorts: bool) -> str:
    return PAGE.replace("NEWEST_FIRST", str(newest_first).lower()).replace("SORTS", str(sorts).lower())


Steps = list[dict[str, Any]]
SIGN = {"action": "click", "target": {"role": "button", "name": "Sign"}}


def _pins_alpha(
    *added: str,
    pinned: str = "q7 alpha",
    control: str = "Pin",
    direction: str = "ascending",
    over: dict[str, Any] | None = None,
    before: Steps | None = None,
    after: Steps | None = None,
    **more: Any,
) -> Check:
    steps: Steps = list(before or [])
    for name in added:
        steps += [{"action": "fill", "target": {"label": "Name"}, "value": name}, SIGN]
    steps.append(_press(control, pinned))
    order = {"kind": "order", "target": over or {"role": "listitem"}, "direction": direction}
    return Check.model_validate({"steps": [*steps, *(after or [])], "expect": [order, {"kind": "no_errors"}], **more})


def _press(control: str, item: str) -> dict[str, Any]:
    return {"action": "click", "target": {"role": "button", "name": control, "within": {"role": "listitem", "name": item}}}


def _own(tag: str) -> dict[str, Any]:
    """The items of the check with that tag, and no other: what each of two such checks orders."""
    return {"role": "listitem", "name": tag}


FIRST, LAST = _pins_alpha("q7 alpha", "q7 beta"), _pins_alpha("q7 beta", "q7 alpha")
# The two that prove it for both kinds of list.
OWN_FIRST = _pins_alpha("q7 alpha", "q7 beta", over=_own("q7"))
OWN_LAST = _pins_alpha("q8 beta", "q8 alpha", pinned="q8 alpha", over=_own("q8"))


def _draft(name: str, check: Check) -> dict[str, Any]:
    return {"id": name, "description": "Pinned entries are listed before the others", "check": check.model_dump(mode="json", exclude_none=True)}


def _contract(goal: str = GOAL, **checks: Check) -> Contract:
    criteria = [{**_draft(name, check), "verification_method": "interactive_test"} for name, check in checks.items()]
    return Contract.model_validate({"id": "guestbook", "goal": goal, "criteria": criteria})


def _flags(goal: str = GOAL, **checks: Check) -> dict[str, list[str]]:
    found = {name: [flag for flag in flags if ORDER_ALREADY in flag] for name, flags in contract_flags(_contract(goal, **checks)).items()}
    return {name: flags for name, flags in found.items() if flags}


@pytest.mark.anyio
@pytest.mark.parametrize("sorts", [True, False], ids=["pinned first", "not sorted"])
@pytest.mark.parametrize("newest_first", [True, False], ids=["the newest first", "the newest last"])
async def test_the_two_checks_tell_a_right_app_from_one_that_does_not_sort(tmp_path: Path, newest_first: bool, sorts: bool) -> None:
    (tmp_path / "index.html").write_text(_page(newest_first=newest_first, sorts=sorts), encoding="utf-8")
    with StaticAppServer(tmp_path) as server:
        results = await CheckRunner(action_timeout=1.5, expect_timeout=0.6).run(server.url, [("first", FIRST), ("last", LAST)])

    if sorts:
        assert [r.passed for r in results] == [True, True], [r.summary() for r in results]
    else:  # one of them passes with nothing sorted: which one is the flag's point
        assert [r.passed for r in results] == ([False, True] if newest_first else [True, False])


# The same guestbook with its rows on the server, as an app with a database has them.
KEEPS = (
    PAGE.replace("const entries = [];", "let entries = [];")
    .replace("entry.pinned = !entry.pinned; show();", 'send("/pin/" + entry.id);')
    .replace('entries.push({ name: document.querySelector("#name").value, pinned: false });\n  show();', 'send("/rows", document.querySelector("#name").value);')
    .replace(
        "</script>",
        """const send = async (path, body) => { await fetch(path, { method: "POST", body }); await load(); };
const load = async () => { entries = await (await fetch("/rows")).json(); show(); };
load();
</script>""",
    )
)


@contextmanager
def _keeps_its_rows(*, newest_first: bool, sorts: bool) -> Iterator[str]:
    rows: list[dict[str, Any]] = []
    page = KEEPS.replace("NEWEST_FIRST", str(newest_first).lower()).replace("SORTS", str(sorts).lower())

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, body: str) -> None:
            raw = body.encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            self._answer(json.dumps(rows) if self.path == "/rows" else page)

        def do_POST(self) -> None:
            said = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            if self.path == "/rows":
                rows.append({"id": len(rows), "name": said, "pinned": False})
            else:
                row = rows[int(self.path.rsplit("/", 1)[1])]
                row["pinned"] = not row["pinned"]
            self._answer("")

        def log_message(self, *_args: Any) -> None: ...

    class Quick(ThreadingHTTPServer):  # the library's own bind looks the computer's name up, which can take half a minute
        def server_bind(self) -> None:
            TCPServer.server_bind(self)
            self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

    server = Quick(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


async def _verdicts(url: str, **checks: Check) -> dict[str, bool]:
    results = await CheckRunner(action_timeout=3, expect_timeout=1.5).run(url, list(checks.items()))
    return {r.criterion_id: r.passed for r in results}


@pytest.mark.anyio
@pytest.mark.parametrize("newest_first", [True, False], ids=["the newest first", "the newest last"])
async def test_a_right_app_that_keeps_its_rows_passes_the_two_that_each_order_their_own_items(newest_first: bool) -> None:
    """Over every item a right app fails: what the first check left is in the list the second one reads."""
    over_all = _pins_alpha("q8 beta", "q8 alpha", pinned="q8 alpha")
    with _keeps_its_rows(newest_first=newest_first, sorts=True) as url:
        assert (await _verdicts(url, first=FIRST, last=over_all)) == {"first": True, "last": False}
    assert _flags(first=FIRST, last=over_all).keys() == {"first", "last"}

    with _keeps_its_rows(newest_first=newest_first, sorts=True) as url:
        assert (await _verdicts(url, first=OWN_FIRST, last=OWN_LAST)) == {"first": True, "last": True}
    assert contract_flags(_contract(first=OWN_FIRST, last=OWN_LAST)) == {}

    with _keeps_its_rows(newest_first=newest_first, sorts=False) as url:
        assert sorted((await _verdicts(url, first=OWN_FIRST, last=OWN_LAST)).values()) == [False, True]


def test_one_check_alone_is_flagged_for_the_kind_of_list_it_passes_in() -> None:
    """The live one is the second: `gamma` and then `delta`, which is pinned."""
    [[last]] = _flags(only=FIRST).values()
    assert "where new items go last" in last and '"q7 alpha" is added first' in last and 'even if "pin" moves nothing' in last
    [[first]] = _flags(only=_pins_alpha("q2 gamma", "q2 delta", pinned="q2 delta")).values()
    assert "where new items go first" in first and '"q2 gamma" is added first' in first
    # Two checks that add them in opposite ways still settle it. Three items in one check are simpler to write (#579).
    assert "add a third item, act on the one added in the middle, and expect it before each of the other two" in first


@pytest.mark.parametrize("over", [{"test_id": "entry"}, {"css": "#list li"}], ids=["a test id", "css"])
def test_an_order_over_a_test_id_is_flagged_too_and_says_what_it_takes_for_granted(over: dict[str, Any]) -> None:
    """The live one read `test_id: entry`. The check does not say what such an element reads, so the flag does."""
    [[flag]] = _flags(only=_pins_alpha("q2 gamma", "q2 delta", pinned="q2 delta", over=over)).values()
    assert "where new items go first" in flag and "if what it reads begins with that name" in flag
    [[of_items]] = _flags(only=LAST).values()
    assert "if what it reads" not in of_items
    assert _flags(only=_pins_alpha("q2 delta", "q2 gamma", pinned="q2 gamma", over=over)) == {}  # it wants the one left alone first
    # Nothing says whose items it reads, so a second one beside it settles nothing.
    both = {"one": _pins_alpha("q7 alpha", "q7 beta", over=over), "other": _pins_alpha("q8 beta", "q8 alpha", pinned="q8 alpha", over=over)}
    assert _flags(**both).keys() == {"one", "other"}


def test_two_checks_that_add_in_opposite_ways_are_not_flagged() -> None:
    assert _flags(one=OWN_FIRST, other=OWN_LAST) == {}
    down = _pins_alpha("q8 delta", "q8 gamma", pinned="q8 gamma", direction="descending", over=_own("q8"))
    assert _flags(one=OWN_FIRST, other=down) == {}
    against = _pins_alpha("q8 gamma", "q8 delta", pinned="q8 delta", direction="descending", over=_own("q8"))  # no app passes it: another flag says so
    assert _flags(one=OWN_FIRST, other=against).keys() == {"one"}


def test_the_tag_an_order_is_limited_to_is_not_read_as_an_item_left_alone() -> None:
    """It was: "q7" sorts before "q7 alpha", so the one order that is right was said to pass in no correct app, and went back."""
    assert order_flags(OWN_FIRST, GOAL) == []
    assert order_flags(_pins_alpha("q7 alpha", "q7 beta", pinned="q7 beta", over=_own("q7")), GOAL)  # the item left alone sorts first


def _q8(*added: str, **more: Any) -> Check:
    return _pins_alpha(*(added or ("q8 beta", "q8 alpha")), **{"pinned": "q8 alpha", "over": _own("q8"), **more})


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(_q8("q8 alpha", "q8 beta"), id="adds them in the same way"),
        pytest.param(_q8(over={"role": "listitem"}), id="orders every item"),
        pytest.param(_q8(over=_own("alpha")), id="orders one of its two"),
        pytest.param(_pins_alpha("q7 delta", "q7 gamma", pinned="q7 gamma", over=_own("q7")), id="has the same tag"),
        pytest.param(_q8(after=[_press("Unpin", "q8 alpha"), _press("Pin", "q8 alpha")]), id="presses more"),
        pytest.param(_q8(after=[_press("Pin", "q8 alpha")]), id="presses it twice"),
        pytest.param(_q8(before=[{"action": "goto", "value": "/archive"}]), id="begins on another page"),
        pytest.param(_q8(after=[{"action": "goto", "value": "/archive"}]), id="reads another page"),
        pytest.param(_q8(data="full"), id="begins with other data"),
        pytest.param(_q8(login=False), id="is signed out"),
    ],
)
def test_a_second_check_that_is_not_the_same_the_other_way_round_settles_nothing(other: Check) -> None:
    assert "one" in _flags(one=OWN_FIRST, other=other)


def test_a_third_check_that_adds_such_an_item_makes_the_order_no_longer_its_own() -> None:
    adds = Check.model_validate(
        {"steps": [{"action": "fill", "target": {"label": "Name"}, "value": "q8 omega"}, SIGN], "expect": [{"kind": "visible", "target": _own("q8 omega")}]}
    )
    assert _flags(one=OWN_FIRST, other=OWN_LAST, third=adds).keys() == {"one", "other"}


def test_a_check_of_another_control_does_not_settle_it() -> None:
    goal = "Let me pin or star an entry. Pinned entries are listed first. Starred entries are listed first."
    assert _flags(goal, one=OWN_FIRST, other=_q8(control="Star")).keys() == {"one", "other"}


def test_nothing_is_said_where_no_list_has_the_order_already_or_the_goal_names_another() -> None:
    assert _flags(only=_pins_alpha("q7 beta", "q7 alpha", "q7 beta")) == {}
    assert _flags(goal="Let me pin an entry.", only=LAST) == {}
    assert _flags(goal="Let me pin an entry. Entries are sorted by name. Pinned ones come first.", only=LAST) == {}


def test_it_does_not_go_back_and_the_model_is_not_told_to_write_two() -> None:
    """Two that each order every item fail a right app that keeps its rows. One check with three items needs no second one (#579)."""
    assert not [note for note in notes(GOAL, [("only", "Pinned entries come first", LAST)]) if ORDER_ALREADY in note.flag]
    told = " ".join(CHECK_DSL_GUIDE.split())
    assert "two checks" not in told and "add three items, make only the one added second X" in told


def _shows(control: str, item: str, *steps: dict[str, Any]) -> Check:
    signed = {"action": "fill", "target": {"label": "Name"}, "value": item}
    return Check.model_validate({"steps": [signed, SIGN, *steps], "expect": [{"kind": "visible", "target": _press(control, item)["target"]}]})


def test_a_new_check_that_closes_a_gap_is_not_thrown_away_for_it() -> None:
    """No check pins two items, and the one that comes back does. It has this flag, as every such check has that is alone."""
    pinned = _shows("Unpin", "q7 alpha", _press("Pin", "q7 alpha"))
    unpinned = _shows("Pin", "q6 beta", _press("Pin", "q6 beta"), _press("Unpin", "q6 beta"))
    drafts = [("pinned", "Pinning shows it", pinned), ("unpinned", "Unpinning shows it", unpinned)]
    two = ("two", "Two pinned entries come first", _q8("q8 gamma", "q8 beta", "q8 alpha", pinned="q8 beta", after=[_press("Pin", "q8 alpha")]))

    assert [flag for flag in check_flags(two[2], goal=GOAL) if ORDER_ALREADY in flag]
    assert settle(GOAL, drafts, [two]) == [*drafts, two]


# -- it is shown, and it holds nothing up --------------------------------------------------------------------------------


def _guestbook(root: Path, *, sorts: bool) -> Path:
    project = root / "guestbook"
    project.mkdir()
    (project / "index.html").write_text(_page(newest_first=False, sorts=sorts), encoding="utf-8")
    return project


def test_a_flagged_contract_is_approved_and_proven_like_any_other(tmp_path: Path) -> None:
    project = _guestbook(tmp_path, sorts=True)
    ContractStore(project).save(_contract(only=LAST))

    approved = CliRunner().invoke(cli, ["contract", "approve", "guestbook", "--dir", str(project), "--by", "tester"])
    assert approved.exit_code == 0 and ORDER_ALREADY in " ".join(approved.output.split()), approved.output  # said before the approval
    replayed = CliRunner().invoke(cli, ["replay", "--dir", str(project), "--json"])
    assert replayed.exit_code == 0 and ORDER_ALREADY not in replayed.output, replayed.output
    [run] = (project / ".contexer" / "runs").iterdir()
    decision = json.loads((run / "result.json").read_text(encoding="utf-8"))["decision"]
    assert decision["outcome"] == "pass" and decision["reasons"] == [] and decision["caveats"] == []


def test_yes_is_not_stopped_by_it_and_the_run_keeps_the_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _guestbook(tmp_path, sorts=False)
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"index.html": _page(newest_first=False, sorts=True)}]), encoding="utf-8")
    drafted = submit(behaviours=["Pinned entries are listed before the others"], checks=[_draft("pinned-first", LAST)])
    model = AgentScript(intent=[drafted] * 3)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    ran = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "scripted", GOAL, "--model", str(turns), "--yes"])

    assert ran.exit_code == 0, ran.output
    assert ORDER_ALREADY in " ".join(ran.output.split())
    [stored] = ContractStore(project).list()
    assert stored.approval is not None and stored.approval.by == AUTOMATIC_APPROVAL
    [run] = [path for path in (project / ".contexer" / "runs").iterdir() if (path / "run.json").is_file()]
    kept = json.loads((run / "run.json").read_text(encoding="utf-8"))
    assert [flag for flag in kept["approved_flags"] if ORDER_ALREADY in flag]


@pytest.mark.anyio
async def test_a_draft_with_one_such_check_costs_no_round_for_it(tmp_path: Path) -> None:
    """At most the one round there is for what else code finds in the draft, and this flag is not in it."""
    drafted = submit(behaviours=["Pinned entries are listed before the others"], checks=[_draft("pinned-first", LAST)])
    model = ScriptedChatModel(drafted, submit(checks=[]), submit(checks=[]))
    result = await run_intent(GOAL, model, run_dir=tmp_path)

    assert result.status == "ok" and [(c.id, c.check) for c in result.checks] == [("pinned-first", LAST)]
    assert len(model.seen) <= 2
    assert not [message for asked in model.seen for message in asked if ORDER_ALREADY in str(message.content)]
