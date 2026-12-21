"""A count of a text does not count a control whose label only contains it.

Seen on a live run: the goal asked for an "Applied" badge, a "Mark applied" button and an "Undo applied"
button on each card. The drafted checks said "at most 0 x text Applied" for a card that was not applied and
"exactly 1 x text Applied" for one that was. Neither could pass: the buttons' labels hold the word, so the
first card had 1 and the second 2. Three coding turns were spent on checks no page could satisfy.
"""

from pathlib import Path

import pytest

from contexer.verification.checks import Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Jobs</title><link rel="icon" href="data:,"></head>
<body>
  <button>Applied only</button>
  <article aria-label="Frontend Developer 1"><h3>Frontend Developer 1</h3><button>Mark applied</button></article>
  <article aria-label="Frontend Developer 2"><h3>Frontend Developer 2</h3>
    <span class="badge">Applied</span><button>Undo applied</button></article>
  <article aria-label="Frontend Developer 3"><h3>Frontend Developer 3</h3>
    <span>Applied</span> <span>applied</span><a href="#x">Why applied matters</a></article>
  <article aria-label="Frontend Developer 4"><h3>Frontend Developer 4</h3><button>Applied</button>
    <p>You applied on Monday</p></article>
</body></html>
"""


@pytest.fixture(scope="module")
def app_url(tmp_path_factory: pytest.TempPathFactory):
    site: Path = tmp_path_factory.mktemp("site")
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def runner() -> CheckRunner:
    return CheckRunner(action_timeout=1.0, expect_timeout=1.0, replay_failed=False)


def applied(card: int | None = None, **bounds: int) -> dict:
    within = {"within": {"role": "article", "name": f"Frontend Developer {card}"}} if card else {}
    return {"kind": "count", "target": {"text": "Applied"}, **within, **bounds}


async def seen(runner: CheckRunner, url: str, *expect: dict):
    [result] = await runner.run(url, [("count", Check.model_validate({"expect": list(expect)}))])
    return result


@pytest.mark.anyio
async def test_a_button_that_only_contains_the_text_is_not_counted_in_a_card(runner: CheckRunner, app_url: str) -> None:
    result = await seen(runner, app_url, applied(1, max=0), applied(2, min=1, max=1))
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_text_that_is_not_a_controls_label_is_counted_as_before(runner: CheckRunner, app_url: str) -> None:
    # Card 3: two spans, and a link whose label only contains the word. Card 4: a button called exactly
    # that, and a sentence that contains it (plain text is matched as it always was).
    result = await seen(runner, app_url, applied(3, min=2, max=2), applied(4, min=2, max=2))
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_count_on_the_whole_page_leaves_out_the_longer_labels_too(runner: CheckRunner, app_url: str) -> None:
    # The badge, two spans, the button called exactly that, and the sentence: not "Applied only", "Mark
    # applied", "Undo applied" or the link.
    result = await seen(runner, app_url, applied(min=5, max=5))
    assert result.passed, result.summary()


@pytest.mark.anyio
async def test_a_wrong_count_still_fails_and_says_how_many(runner: CheckRunner, app_url: str) -> None:
    result = await seen(runner, app_url, applied(2, max=0))
    assert not result.passed and "has 1" in result.summary()
