"""Runner evidence (screenshots, traces) and how failed steps are classified."""

import re
from pathlib import Path

import pytest

from contexer.controller.prompts import _cut
from contexer.verification.checks import Check, Step
from contexer.verification.models import CriterionResult
from contexer.verification.runner import CheckRunner, describe_failed_action
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

APP = """<!doctype html>
<html><head><meta charset="utf-8"><title>Steps</title><link rel="icon" href="data:,"></head>
<body>
  <label><input type="checkbox" id="stuck" aria-label="Stuck box"> Stuck</label>
  <label><input type="checkbox" id="ok" aria-label="Working box"> Working</label>
  <button disabled>Disabled action</button>
  <input type="checkbox" disabled aria-label="Locked box">
  <input type="radio" checked aria-label="Monthly">
  <div style="position: relative; width: 300px; height: 60px">
    <input type="checkbox" aria-label="Covered box"> <button>Covered button</button>
    <div style="position: absolute; inset: 0; background: #eee"></div>
  </div>
  <script>
    // A checkbox whose handler immediately undoes the click: the bug class
    // where the UI ignores the user.
    document.getElementById("stuck").addEventListener("click", (e) => { e.preventDefault(); });
  </script>
</body></html>
"""


def check(raw: dict) -> Check:
    return Check.model_validate(raw)


@pytest.fixture
def app_url(tmp_path: Path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(APP, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=0.5)


async def test_checkbox_that_ignores_the_click_is_refuted_not_blocked(runner: CheckRunner, app_url: str) -> None:
    [result] = await runner.run(
        app_url,
        [("stuck", check({"steps": [{"action": "check", "target": {"role": "checkbox", "name": "Stuck box"}}],
                          "expect": [{"kind": "no_errors"}]}))],
    )
    assert not result.passed
    assert not result.blocked
    assert result.failed_step is None
    assert "stayed unchecked" in result.outcomes[0].actual
    verdict = CriterionResult(criterion_id="stuck", description="", passed=False, method="assertion", check_result=result)
    assert verdict.verdict == "refuted"


@pytest.mark.parametrize(("action", "name", "why"), [
    ("check", "Locked box", "the element is disabled"),
    ("check", "Covered box", "another element of the page covered it"),
    ("uncheck", "Monthly", "Cannot uncheck radio button"),
])
async def test_a_box_that_nothing_clicked_says_why_and_not_that_it_was_clicked(runner: CheckRunner, app_url: str, action: str, name: str, why: str) -> None:
    """The coding agent reads this. Told that a click did nothing, it looks for a handler that works (#386)."""
    role = "radio" if name == "Monthly" else "checkbox"
    raw = {"steps": [{"action": action, "target": {"role": role, "name": name}}], "expect": [{"kind": "no_errors"}]}
    [result] = await runner.run(app_url, [("box", check(raw))])
    assert not result.passed and not result.blocked
    assert why in result.outcomes[0].actual and "clicked it" not in result.outcomes[0].actual


async def test_a_covered_button_says_so_too(runner: CheckRunner, app_url: str) -> None:
    raw = {"steps": [{"action": "click", "target": {"role": "button", "name": "Covered button"}}], "expect": [{"kind": "no_errors"}]}
    [result] = await runner.run(app_url, [("covered", check(raw))])
    assert result.outcomes[0].actual == "another element of the page covered it"


INTERCEPTS = "Locator.click: Timeout 1500ms exceeded.\nCall log:\n  - attempting click action\n    - <div></div> intercepts pointer events\n  - retrying click action\n"


@pytest.mark.parametrize(("log", "covered"), [
    (INTERCEPTS + "    - waiting for element to be visible, enabled and stable\n", True),
    (INTERCEPTS + "    - element is not visible\n  - retrying click action\n", False),
    (INTERCEPTS + "    - element is outside of the viewport\n  - retrying click action\n", False),
    ('Locator.click: Timeout 1500ms exceeded.\nCall log:\n  - locator resolved to <p title="a div intercepts pointer events">…</p>\n', False),
    (INTERCEPTS.replace("<div></div>", "2 × <b>…</b> from <div>…</div> subtree"), True),
], ids=["to the end", "hidden after that", "out of sight after that", "a text of the page", "a part of what covers it, twice"])
async def test_what_covered_it_is_said_only_when_that_was_the_last_reason(log: str, covered: bool) -> None:
    class Gone:
        async def count(self) -> int:
            return 0

        @property
        def first(self) -> "Gone":
            return self

        async def is_enabled(self, **_k: object) -> bool:
            return True

    said = await describe_failed_action(Gone(), Step.model_validate({"action": "click", "target": {"role": "button", "name": "Add"}}), Exception(log))  # type: ignore[arg-type]
    assert (said == "another element of the page covered it") is covered and (covered or said.startswith("the action did not complete: "))


async def test_disabled_target_is_refuted_with_reason(runner: CheckRunner, app_url: str) -> None:
    [result] = await runner.run(
        app_url,
        [("disabled", check({"steps": [{"action": "click", "target": {"role": "button", "name": "Disabled action"}}],
                             "expect": [{"kind": "no_errors"}]}))],
    )
    assert not result.blocked
    assert result.outcomes[0].actual == "the element is disabled"


async def test_missing_target_stays_unverified(runner: CheckRunner, app_url: str) -> None:
    [result] = await runner.run(
        app_url,
        [("missing", check({"steps": [{"action": "click", "target": {"role": "button", "name": "Nope"}}],
                            "expect": [{"kind": "no_errors"}]}))],
    )
    assert result.blocked
    verdict = CriterionResult(criterion_id="missing", description="", passed=False, method="assertion", check_result=result)
    assert verdict.verdict == "unverified"


async def test_artifacts_dir_gets_a_screenshot_per_check_and_traces_on_failure(app_url: str, tmp_path: Path) -> None:
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.5, trace="on-failure")
    artifacts = tmp_path / "evidence"
    ok, bad = await runner.run(
        app_url,
        [
            ("works", check({"steps": [{"action": "check", "target": {"role": "checkbox", "name": "Working box"}}],
                             "expect": [{"kind": "no_errors"}]})),
            ("stuck", check({"steps": [{"action": "check", "target": {"role": "checkbox", "name": "Stuck box"}}],
                             "expect": [{"kind": "no_errors"}]})),
        ],
        artifacts_dir=artifacts,
    )
    assert ok.passed and ok.screenshot and Path(ok.screenshot).is_file()
    assert ok.trace is None  # passing checks keep no trace in on-failure mode
    assert bad.screenshot and Path(bad.screenshot).is_file()
    assert bad.trace and Path(bad.trace).is_file()


async def test_checked_expectation_reads_the_live_state(runner: CheckRunner, app_url: str) -> None:
    [ok, bad] = await runner.run(
        app_url,
        [
            ("ticks", check({"steps": [{"action": "check", "target": {"role": "checkbox", "name": "Working box"}}],
                             "expect": [{"kind": "checked", "target": {"role": "checkbox", "name": "Working box"}}]})),
            ("stays", check({"expect": [{"kind": "checked", "target": {"role": "checkbox", "name": "Working box"}}]})),
        ],
    )
    assert ok.passed
    assert not bad.passed and bad.outcomes[0].actual == "not checked"


async def test_role_name_also_matches_what_the_user_sees(tmp_path: Path) -> None:
    site = tmp_path / "labels"
    site.mkdir()
    (site / "index.html").write_text(
        '<!doctype html><html><head><meta charset="utf-8"><link rel="icon" href="data:,"></head><body>'
        '<ul><li>Milk <button aria-label="Delete Milk" onclick="this.parentElement.remove()">×</button></li></ul>'
        "</body></html>",
        encoding="utf-8",
    )
    with StaticAppServer(site) as server:
        runner = CheckRunner(action_timeout=1.0, expect_timeout=0.5)
        by_text, by_name, missing = await runner.run(
            server.url,
            [
                ("text", check({"steps": [{"action": "click", "target": {"role": "button", "name": "×"}}],
                                "expect": [{"kind": "hidden", "target": {"text": "Milk"}}]})),
                ("name", check({"expect": [{"kind": "visible", "target": {"role": "button", "name": "Delete Milk"}}]})),
                ("none", check({"expect": [{"kind": "visible", "target": {"role": "button", "name": "Archive"}}]})),
            ],
        )
    assert by_text.passed, by_text.failure_report()
    assert by_name.passed
    assert not missing.passed  # matching what users see must not make absent elements appear


# -- what a failed text expectation shows of the text it compared (#280) --------------------------------------

# Seen on a live app: the card's company comes after 117 characters of badges, where the text used to be cut.
CARD = (
    "jobs.example AI Match: Good Fit Job Remote 2026-12-01 High 2026-12-01 Nearby match Remote-friendly "
    "Frontend Developer Globex Industries Springfield Full time"
)
KEY = "sk-" + "a1B2" * 8
WORDS = " ".join(f"word{n:04d}" for n in range(200))  # 1,799 characters


@pytest.fixture
def card_url(tmp_path: Path):
    site = tmp_path / "cards"
    site.mkdir()
    (site / "index.html").write_text(
        '<!doctype html><html><head><meta charset="utf-8"><link rel="icon" href="data:,"></head><body>'
        f'<article data-testid="card">{CARD}</article>'
        f'<p data-testid="long">{KEY} {WORDS}</p>'
        f'<input aria-label="Notes" value="{WORDS}">'
        "</body></html>",
        encoding="utf-8",
    )
    with StaticAppServer(site) as server:
        yield server.url


def text_of(test_id: str, **compared: str) -> Check:
    return check({"expect": [{"kind": "text", "target": {"test_id": test_id}, **compared}]})


async def test_a_failed_text_expectation_shows_the_part_that_was_compared(runner: CheckRunner, card_url: str) -> None:
    contains, matches = await runner.run(
        card_url,
        [("contains", text_of("card", contains="Acme Works")), ("matches", text_of("card", matches="Acme (Works|Ltd)"))],
    )
    for result in (contains, matches):
        assert not result.passed
        assert result.outcomes[0].actual == f'"{CARD}"'  # the company the check compared is in what it saw
    assert "Globex Industries" in contains.summary() and "Globex Industries" in contains.failure_report()


async def test_a_very_long_text_is_cut_at_a_word_and_says_of_how_many_characters(runner: CheckRunner, card_url: str) -> None:
    [result] = await runner.run(card_url, [("long", text_of("long", contains="not on the page"))])
    actual = result.outcomes[0].actual
    whole = len(KEY) + 1 + len(WORDS)
    shown = re.fullmatch(r'"(.+)…" \(of ([\d,]+) characters\)', actual)
    assert shown is not None, actual
    assert shown.group(2) == f"{whole:,}" == "1,835"
    assert 250 < len(shown.group(1)) <= 320
    assert re.search(r" word\d{4}$", shown.group(1))  # the last word shown is whole
    assert KEY not in result.model_dump_json()  # still masked
    assert _cut(actual) == actual  # a repair prompt carries the line whole: its own cut does not cut it again


async def test_other_values_and_a_text_that_passed_are_shown_as_short_as_before(runner: CheckRunner, card_url: str) -> None:
    passed, value, changed = await runner.run(
        card_url,
        [
            ("passed", text_of("long", contains="word0199")),
            ("value", check({"expect": [{"kind": "value", "target": {"label": "Notes"}, "equals": "x"}]})),
            ("changed", check({"expect": [{"kind": "text", "target": {"test_id": "long"}, "changed": True}]})),
        ],
    )
    said = passed.outcomes[0].actual  # 117 characters of the masked text: the key is masked before the cut
    assert passed.passed and said.endswith('word0010 wor..."') and len(said) == 117 + len('"..."') and KEY[:8] not in said
    assert not value.passed and value.outcomes[0].actual == f'"{WORDS[:117]}..."'
    assert not changed.passed and len(changed.outcomes[0].actual) < 260
