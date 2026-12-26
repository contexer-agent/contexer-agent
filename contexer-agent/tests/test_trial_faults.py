"""Two faults seen on a real app on 2026-12-03 (REL-16, REL-17).

REL-16: a click on the button named "Upload" pressed "Cancel upload". A name is matched as a part of the
accessible name and the first match was taken, with nothing said.

REL-17: on a dev server that had not compiled its pages yet, the sign-in was judged failed while the
browser was still on its way to the app; the screenshot saved a moment later showed the signed-in app.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner, SignInError
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

# The cancel button comes first in the page, as it did in the app.
FORM = """<!doctype html><html><head><meta charset="utf-8"><title>Reports</title></head><body>
<button id="cancel" aria-label="Cancel upload">Cancel</button>
<button id="send">Upload</button>
%s
<p id="said"></p>
<script>
  for (const b of document.querySelectorAll("button")) b.addEventListener("click", () => {
    document.getElementById("said").textContent = "pressed " + b.id;
  });
</script></body></html>
"""


def _app(tmp_path: Path, extra: str = "") -> Path:
    (tmp_path / "index.html").write_text(FORM % extra, encoding="utf-8")
    return tmp_path


def _click(name: str, expect: str) -> Check:
    return Check.model_validate(
        {
            "steps": [{"action": "click", "target": {"role": "button", "name": name}}],
            "expect": [{"kind": "visible", "target": {"text": expect}}],
        }
    )


async def test_a_step_presses_the_button_with_exactly_that_name_not_one_that_contains_it(tmp_path: Path) -> None:
    with StaticAppServer(_app(tmp_path)) as server:
        [result] = await CheckRunner(action_timeout=2.0).run(server.url, [("upload", _click("Upload", "pressed send"))])

    assert result.passed, result.summary()
    assert result.ambiguous == []  # one button has exactly that name: nothing to say


async def test_a_name_that_is_only_part_of_one_button_still_finds_it(tmp_path: Path) -> None:
    with StaticAppServer(_app(tmp_path)) as server:
        [result] = await CheckRunner(action_timeout=2.0).run(server.url, [("cancel", _click("cancel", "pressed cancel"))])

    assert result.passed, result.summary()
    assert result.ambiguous == []


# -- a name is matched as whole words (#298) -------------------------------------------------------------
# Seen in a live run: `expect button "Save Frontend Developer 2" is visible` passed on a button named
# "Unsave Frontend Developer 2", with Unsave doing nothing, and a click on "Save ..." pressed "Unsave ...".

CARDS = """
<ul>
  <li>A <button id="unsave-a" aria-pressed="true">Unsave A</button></li>
  <li>B <button id="save-b" aria-pressed="false">Save B</button> <button id="saved">Saved</button></li>
  <li>Buy milk <button id="delete" aria-label="Delete Buy milk">×</button></li>
  <li>Item 10 <button id="open-10">Open item 10</button> <button id="odd">Read/write "now" (1+1)?</button></li>
</ul>
"""
BOTH = '<button id="unsave-c">Unsave C</button> <button id="save-c">Save C</button>'


def _button(name: str) -> dict[str, str]:
    return {"role": "button", "name": name}


async def _expect(tmp_path: Path, expectation: dict[str, object], extra: str = CARDS):
    check = Check.model_validate({"steps": [], "expect": [expectation]})
    with StaticAppServer(_app(tmp_path, extra)) as server:
        [result] = await CheckRunner(action_timeout=1.0, expect_timeout=0.5).run(server.url, [("named", check)])
    return result


async def test_a_button_whose_name_only_holds_the_name_inside_a_word_does_not_show_it(tmp_path: Path) -> None:
    result = await _expect(tmp_path, {"kind": "visible", "target": _button("Save A")})

    assert not result.passed
    actual = result.outcomes[0].actual
    assert actual.startswith("<no matching element>") and 'only a button "Unsave A" contains that name' in actual
    assert result.missing_target == 'button "Save A"'  # still a target the page does not have, with what is close


@pytest.mark.parametrize("name", ["Save", "Open item 1"])
async def test_a_name_that_ends_inside_a_word_of_the_button_is_not_that_button(tmp_path: Path, name: str) -> None:
    # "Saved" is not "Save", and "Open item 10" is not "Open item 1". ("Save B" does hold the word "Save".)
    extra = CARDS.replace('<button id="save-b" aria-pressed="false">Save B</button>', "")
    result = await _expect(tmp_path, {"kind": "visible", "target": _button(name)}, extra)

    assert not result.passed
    assert "contains that name" in result.outcomes[0].actual


async def test_a_button_that_is_gone_is_hidden_whatever_longer_name_holds_its_letters(tmp_path: Path) -> None:
    result = await _expect(tmp_path, {"kind": "hidden", "target": _button("Save A")})

    assert result.passed, result.summary()


async def test_a_step_does_not_press_a_button_that_holds_the_name_inside_a_word(tmp_path: Path) -> None:
    with StaticAppServer(_app(tmp_path, CARDS)) as server:
        [result] = await CheckRunner(action_timeout=1.0, expect_timeout=0.5).run(server.url, [("save", _click("Save A", "pressed unsave-a"))])

    assert not result.passed
    assert result.blocked and result.missing_target == 'button "Save A"'  # the step could not run: nothing was pressed
    assert "Unsave A" in result.near


async def test_a_step_presses_save_where_unsave_comes_first(tmp_path: Path) -> None:
    with StaticAppServer(_app(tmp_path, BOTH)) as server:
        [result] = await CheckRunner(action_timeout=1.0).run(server.url, [("save", _click("Save C", "pressed save-c"))])

    assert result.passed, result.summary()
    assert result.ambiguous == []


async def test_a_name_that_is_whole_words_of_a_longer_name_passes_and_the_evidence_names_the_button(tmp_path: Path) -> None:
    result = await _expect(tmp_path, {"kind": "visible", "target": _button("Delete")})

    assert result.passed, result.summary()
    assert result.outcomes[0].actual == 'visible: button "Delete Buy milk" holds that name'


@pytest.mark.parametrize("name", ["×", "Delete Buy milk", "delete buy milk", "Save B", 'Read/write "now" (1+1)?'])
async def test_a_button_found_by_its_own_name_or_by_the_text_it_shows_is_just_visible(tmp_path: Path, name: str) -> None:
    result = await _expect(tmp_path, {"kind": "visible", "target": _button(name)})

    assert result.passed, result.summary()
    assert result.outcomes[0].actual == "visible"


async def test_a_step_finds_a_button_by_the_text_it_shows_under_its_aria_label(tmp_path: Path) -> None:
    with StaticAppServer(_app(tmp_path, CARDS)) as server:
        [result] = await CheckRunner(action_timeout=1.0).run(server.url, [("delete", _click("×", "pressed delete"))])

    assert result.passed, result.summary()


async def test_an_expectation_reads_the_button_with_exactly_that_name_not_one_that_holds_it(tmp_path: Path) -> None:
    # "Do not save C" comes first and holds the words "Save C"; the state asked for is the one of "Save C".
    extra = '<button aria-pressed="false">Do not save C</button> <button aria-pressed="true">Save C</button>'
    result = await _expect(tmp_path, {"kind": "attribute", "target": _button("Save C"), "attribute": "aria-pressed", "equals": "true"}, extra)

    assert result.passed, result.summary()


async def test_a_hidden_button_of_exactly_that_name_is_not_shown_by_a_longer_one(tmp_path: Path) -> None:
    # As for a step (REL-16): where no button of exactly that name can be seen, one that holds it is used, and said.
    extra = '<button>Quick save C</button> <button hidden>Save C</button>'
    result = await _expect(tmp_path, {"kind": "visible", "target": _button("Save C")}, extra)

    assert result.passed, result.summary()
    assert result.outcomes[0].actual == 'visible: button "Quick save C" holds that name'


async def test_two_buttons_of_the_same_name_are_said_and_the_first_is_used(tmp_path: Path) -> None:
    with StaticAppServer(_app(tmp_path, '<button id="again">Upload</button>')) as server:
        [result] = await CheckRunner(action_timeout=2.0).run(server.url, [("upload", _click("Upload", "pressed again"))])

    assert not result.passed
    [said] = result.ambiguous
    assert 'button "Upload"' in said and "2" in said and "first" in said
    assert said in result.failure_report()


async def test_an_exact_text_wins_over_a_longer_text_that_holds_it(tmp_path: Path) -> None:
    page = '<a href="#" onclick="document.getElementById(\'said\').textContent=\'opened all\'">Reports and letters</a>'
    page += ' <a href="#" onclick="document.getElementById(\'said\').textContent=\'opened reports\'">Reports</a>'
    check = Check.model_validate(
        {"steps": [{"action": "click", "target": {"text": "Reports"}}], "expect": [{"kind": "visible", "target": {"text": "opened reports"}}]}
    )
    with StaticAppServer(_app(tmp_path, page)) as server:
        [result] = await CheckRunner(action_timeout=2.0).run(server.url, [("reports", check)])

    assert result.passed, result.summary()


# -- sign-in -------------------------------------------------------------------------------------------

SLOW_LOGIN = """<!doctype html><html><head><meta charset="utf-8"><title>Sign in</title></head><body>
<button id="go">Sign in</button>
<script>
  document.getElementById("go").addEventListener("click", () => {
    setTimeout(() => { location.href = "/app.html"; }, %d);
  });
</script></body></html>
"""
SIGN_IN = {"steps": [{"action": "click", "target": {"role": "button", "name": "Sign in"}}], "expect": [{"kind": "url", "contains": "/app"}]}


def _slow(tmp_path: Path, delay_ms: int) -> Path:
    (tmp_path / "login.html").write_text(SLOW_LOGIN % delay_ms, encoding="utf-8")
    (tmp_path / "app.html").write_text("<!doctype html><title>App</title><h1>Dashboard</h1>", encoding="utf-8")
    return tmp_path


async def test_sign_in_waits_for_an_app_that_takes_five_seconds_to_let_the_person_in(tmp_path: Path) -> None:
    runner = CheckRunner(action_timeout=2.0)  # an ordinary expectation waits 2 s
    with StaticAppServer(_slow(tmp_path, 5000)) as server:
        await runner.sign_in(server.url, "/login.html", Check.model_validate(SIGN_IN))

    assert runner.signed_in_url.endswith("/app.html")
    assert runner.expect_timeout == 2.0  # the checks after it wait as before


async def test_a_sign_in_that_never_arrives_still_fails_with_where_the_browser_was(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.verification.runner.SIGN_IN_EXPECT_SECONDS", 3.0)
    with StaticAppServer(_slow(tmp_path, 600_000)) as server:
        with pytest.raises(SignInError) as failed:
            await CheckRunner(action_timeout=2.0).sign_in(server.url, "/login.html", Check.model_validate(SIGN_IN))

    assert "/login.html" in str(failed.value)


# -- a name with a slash (#475) --------------------------------------------------------------------------
# Playwright writes an expression into a selector between two slashes and escapes none inside it.

DATES = """
<ul>
  <li>Dentist 12/25/2026 <button onclick="this.closest('li').remove(); document.getElementById('done').textContent = 'removed'">Delete</button></li>
  <li><b>Rent</b><i>01/05/2027</i> <button onclick="document.getElementById('done').textContent = 'the wrong row'">Delete</button></li>
</ul>
<button>Export CSV/PDF now</button> <button aria-label="Close">A/B</button> <p id="done"></p>
"""
DENTIST = {"role": "listitem", "name": "Dentist 12/25/2026"}


@pytest.mark.parametrize(
    ("expectation", "holds"),
    [
        ({"kind": "visible", "target": DENTIST}, True),
        ({"kind": "count", "target": DENTIST, "min": 1, "max": 1}, True),
        ({"kind": "visible", "target": {"role": "listitem", "name": "Rent 01/05/2027"}}, True),
        ({"kind": "visible", "target": _button("Export CSV/PDF")}, True),
        ({"kind": "visible", "target": _button("A/B")}, True),
        ({"kind": "hidden", "target": {"role": "listitem", "name": "Dentist 03/03/2027"}}, True),
        ({"kind": "hidden", "target": {"role": "listitem", "name": "Dentist 12/25/202"}}, True),
        ({"kind": "hidden", "target": DENTIST}, False),
        ({"kind": "count", "target": {"role": "listitem", "name": "Rent 01/05/2027"}, "min": 0, "max": 0}, False),
    ],
    ids=["a row", "one row", "in neighbouring elements", "a part of a button's name", "what a button shows", "another date", "a part of the date", "still there", "still there, in neighbours"],
)
async def test_a_name_with_a_slash_is_looked_for_as_any_other(tmp_path: Path, expectation: dict[str, object], holds: bool) -> None:
    result = await _expect(tmp_path, expectation, DATES)

    assert result.passed is holds and "error" not in result.summary(), result.summary()


async def test_a_step_works_in_the_row_whose_name_has_a_slash(tmp_path: Path) -> None:
    check = Check.model_validate({
        "steps": [{"action": "click", "target": {"role": "button", "name": "Delete", "within": DENTIST}}],
        "expect": [{"kind": "hidden", "target": DENTIST}, {"kind": "text", "target": {"css": "#done"}, "equals": "removed"}],
    })  # fmt: skip
    with StaticAppServer(_app(tmp_path, DATES)) as server:
        [result] = await CheckRunner(action_timeout=2.0, expect_timeout=1.0).run(server.url, [("dentist", check)])

    assert result.passed, result.summary()
