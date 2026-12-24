"""A secret is masked before evidence is cut, so no part of one is left at the cut (GHSA-7p8c-hjv4-r83g).

A result was masked when it was finished, after its strings had been cut to 60, 80, 120 or 200 characters. A
secret that began before the cut no longer matched itself, and its first characters were shown.
"""

from __future__ import annotations

import http.server
import threading
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import pytest

from contexer.verification.checks import MASK, Check, CheckResult, masking, order_problem, redact, show_item
from contexer.verification.runner import CheckRunner, SignInError, short_error

TOKEN = "correct-horse-battery-staple-0123456789"
PARTS = [TOKEN[:n] for n in range(6, len(TOKEN) + 1)]
# The field's text is repeated after `at` characters, in the element under test.
PAGE = """<!doctype html><meta charset="utf-8"><link rel="icon" href="data:,"><title>t</title>
<input aria-label="K"><div id="at">%s</div>
<script>
  const body = document.getElementById("at").innerHTML;
  document.querySelector("input").addEventListener("input", (e) => {
    document.getElementById("at").innerHTML = body.split("TOKEN").join(e.target.value);
    if (body.includes("ASK")) confirm("%s" + e.target.value);
  });
</script>"""


@pytest.fixture(scope="module")
def url() -> Iterator[str]:
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            asked = parse_qs(urlsplit(self.path).query)
            body = (PAGE % (asked.get("body", [""])[0], "x" * 180)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


async def _run(url: str, body: str, *expect: dict[str, Any], steps: tuple[dict[str, Any], ...] = ()) -> CheckResult:
    fill = {"action": "fill", "target": {"label": "K"}, "value": "${CONTEXER_TEST_TOKEN}"}
    check = Check.model_validate({"steps": [fill, *steps], "expect": list(expect)})
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False)
    [result] = await runner.run(f"{url}/?body={quote(body)}", [("c", check)])
    return result


def _said(at: int) -> str:
    """A text whose secret begins ten characters before the ``at``-th."""
    return "Saved " + "x" * (at - 17) + " TOKEN"


COUNTED = {"kind": "count", "target": {"text": "Saved"}, "max": 0}
CASES: list[tuple[str, dict[str, Any], tuple[dict[str, Any], ...]]] = [
    (f"<p>{_said(60)}</p>", COUNTED, ()),
    (f"<p aria-label='{_said(60)}' role=note>n</p>", {"kind": "count", "target": {"role": "note"}, "max": 0}, ()),
    (f"<ul><li>{_said(80)}</li></ul>", {"kind": "count", "target": {"text": "Saved"}, "within": {"role": "listitem"}, "max": 0}, ()),
    (f"<ul><li>z {_said(78)}</li><li>a</li></ul>", {"kind": "order", "target": {"role": "listitem"}}, ()),
    (f"<p data-x='{_said(117)}'>n</p>", {"kind": "attribute", "target": {"text": "n"}, "attribute": "data-x", "equals": "no"}, ()),
    (f"<p id=p>{_said(320).replace(' ', '')}</p>", {"kind": "text", "target": {"css": "#p"}, "equals": "no"}, ()),
    (f"<button aria-label='{_said(60)}'>n</button>", {"kind": "visible", "target": {"role": "button", "name": "ave"}}, ()),
    (f"<button>{_said(60)}</button>", {"kind": "visible", "target": {"role": "button", "name": "Saved it"}}, ()),
    (f"<button>{_said(60)}</button>", {"kind": "no_errors"}, ({"action": "click", "target": {"role": "button", "name": "Saved it"}},)),
    ("<i>ASK</i>", {"kind": "title", "equals": "no"}, ()),
]


@pytest.mark.anyio
@pytest.mark.parametrize("case", range(len(CASES)))
async def test_no_part_of_a_secret_is_left_where_evidence_is_cut(url: str, monkeypatch: pytest.MonkeyPatch, case: int) -> None:
    monkeypatch.setenv("CONTEXER_TEST_TOKEN", TOKEN)
    body, expect, steps = CASES[case]
    result = await _run(url, body, expect, steps=steps)
    assert not result.passed
    said = result.model_dump_json()
    assert "x" * 30 in said, said  # the text around the secret is there: this is what was cut
    assert [part for part in PARTS if part in said] == []


@pytest.mark.anyio
async def test_a_long_token_is_masked_though_the_page_is_read_only_so_far(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    long = "correct-horse-" * 60  # longer than what was read of one element before
    monkeypatch.setenv("CONTEXER_TEST_TOKEN", long)
    for body, expect in (
        ("<p>Saved TOKEN</p>", COUNTED),
        ("<button>Saved TOKEN</button>", {"kind": "visible", "target": {"role": "button", "name": "Saved it"}}),
        ("<ul><li>z TOKEN</li><li>a</li></ul>", {"kind": "order", "target": {"role": "listitem"}}),
    ):
        result = await _run(url, body, expect)
        assert not result.passed and "correct-horse" not in result.model_dump_json(), body


@pytest.mark.anyio
async def test_no_part_of_a_password_is_left_in_why_a_sign_in_failed(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTEXER_TEST_TOKEN", TOKEN)
    flow = Check.model_validate(
        {
            "steps": [{"action": "fill", "target": {"label": "K"}, "value": "${CONTEXER_TEST_TOKEN}"}],
            "expect": [{"kind": "title", "equals": "no"}],
        }
    )
    with pytest.raises(SignInError) as failed:
        await CheckRunner(expect_timeout=0.3).sign_in(url, "/?" + urlencode({"body": f"<p role=alert>{_said(200)}</p>"}), flow)
    said = str(failed.value)
    assert "x" * 30 in said and [part for part in PARTS if part in said] == []


# The page puts its own text back when a field changes, so this runs after it.
HALVES = """<p id=o>x</p><script>document.querySelector('input').addEventListener('input', (e) => setTimeout(() => {
  const v = e.target.value, h = v.slice(0, 14), t = v.slice(14);
  %s;
}));</script>"""


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fill", "expect"),
    [
        (
            "o.outerHTML = `<ul><li data-x=\"z${' '.repeat(1970)}${v}\">n</li><li data-x=a>n</li></ul>`",
            {"kind": "order", "target": {"role": "listitem"}, "attribute": "data-x"},
        ),
        ("o.outerHTML = `<button aria-label=\"Saved${' '.repeat(1970)}${v}\">n</button>`", {"kind": "visible", "target": {"role": "button", "name": "Saved it"}}),
        ("o.innerHTML = `<div>${h}</div><div>${t}</div>`", {"kind": "text", "target": {"css": "#o"}, "equals": "no"}),
        ("o.textContent = h + '\\u200b' + t", {"kind": "text", "target": {"css": "#o"}, "equals": "no"}),
        ("o.outerHTML = `<button>Saved ${h}\\u200b${t}</button>`", {"kind": "visible", "target": {"role": "button", "name": "Saved it"}}),
    ],
)
async def test_a_secret_after_many_spaces_or_in_two_pieces_is_masked(
    url: str, monkeypatch: pytest.MonkeyPatch, fill: str, expect: dict[str, Any]
) -> None:
    monkeypatch.setenv("CONTEXER_TEST_TOKEN", TOKEN)
    result = await _run(url, HALVES % fill, expect)
    said = result.model_dump_json()
    assert not result.passed and MASK in str(result), said
    pieces = [TOKEN[n : n + 8] for n in range(len(TOKEN) - 7)]
    assert [piece for piece in pieces if piece in said] == [], said


def test_a_value_is_found_through_white_space_and_characters_that_show_nothing_only_when_it_is_long() -> None:
    assert redact("a correct-\n  horse\u200b-battery b", ["correct-horse-battery"]) == f"a {MASK} b"
    assert redact("correct horse", ["correct-horse"]) == "correct horse"  # another text
    assert redact("a b c is no abc", ["abc"]) == f"a b c is no {MASK}"  # a short value is matched as it is
    assert redact("correct horse", ["correct horse "]) == f"{MASK}"


def test_an_error_is_masked_before_its_first_line_is_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    with masking([TOKEN]):
        said = short_error(RuntimeError("x" * 190 + TOKEN + "\nmore"))
    assert said.startswith("x" * 190) and [part for part in PARTS if part in said] == []


@pytest.mark.anyio
async def test_a_tag_is_short_and_a_script_or_a_style_is_not_text(url: str) -> None:
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False)
    tag = "x-" + "ignore-previous-instructions-" * 20
    body = (
        f"<{tag} class=k>one</{tag}>"
        '<div class=k hidden>two<script type="application/json">{"apiKey":"abc123"}</script><style>.z{color:red}</style></div>'
        '<script class=k type="application/json">{"other":"def456"}</script>'
    )
    check = Check.model_validate({"steps": [], "expect": [{"kind": "count", "target": {"css": ".k"}, "max": 0}]})
    [result] = await runner.run(f"{url}/?body={quote(body)}", [("c", check)])
    assert result.outcomes[0].actual == f'3 matching: {tag[:30]} "one", div "two", script'


@pytest.mark.anyio
@pytest.mark.parametrize("tag", ["x-", "x-lorem-ipsum-dolor-"])
async def test_no_part_of_a_secret_is_left_where_a_counted_elements_tag_is_cut(url: str, monkeypatch: pytest.MonkeyPatch, tag: str) -> None:
    """A page can make an element of any name: thirty characters of it were kept in the page, before anything was masked."""
    monkeypatch.setenv("CONTEXER_TEST_TOKEN", TOKEN)
    for expect in ({"kind": "count", "target": {"css": ".k"}, "max": 0}, {"kind": "count", "target": {"css": ".k"}, "within": {"role": "listitem"}, "max": 0}):
        result = await _run(url, f"<ul><li><{tag}{TOKEN} class=k>one</{tag}{TOKEN}></li></ul>", expect)
        said = result.model_dump_json()
        assert not result.passed and f"{tag}••" in said, said
        assert [part for part in PARTS if part in said] == []


def test_without_a_replay_nothing_is_masked_and_a_long_text_is_cut_as_before() -> None:
    assert show_item("a" * 100) == f'"{"a" * 80}…"'
    assert "out of order at item 2 of 2" in order_problem(["b", "a"], "text", "ascending")
