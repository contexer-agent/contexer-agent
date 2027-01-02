"""An app in an endless loop fails its check, and the run goes on (#471).

A page whose script does not give the browser back answers nothing, and Playwright waits for such an answer without a
limit: a check on it never ended. Even a screenshot with a limit of its own did not come back. The pages and the browser
here are real; only the time a page may stay silent is shorter.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypeVar

import pytest

from contexer.browser import stuck
from contexer.evidence.rundir import RunDir
from contexer.gate.session import VerificationSession
from contexer.observer.playwright import PlaywrightObserver
from contexer.verification.checks import Check, CheckResult
from contexer.verification.runner import CheckRunner, SignInError
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio
T = TypeVar("T")

PAGE = """<!doctype html><title>Loans</title><h1>Loans</h1><button onclick="edit()">Edit</button><label>Amount <input></label>
<button onclick="save()">Save</button><p role="status" id="said"></p><script>
const say = (text) => { said.textContent = text }, loop = () => { while (true); };
const busy = (ms) => { const until = performance.now() + ms; while (performance.now() < until); };
let edit = () => say('Editing'), save = () => say('Saved');
SCRIPT
</script>"""
PAGES = {
    "right": "",
    "after-a-click": "edit = () => { say('Editing'); setTimeout(loop, 200) };",
    "while-it-loads": "loop();",
    "busy": "edit = () => { say('Editing'); setTimeout(() => busy(3000), 100) };",
}
EDIT, SAVE = ({"action": "click", "target": {"role": "button", "name": name}} for name in ("Edit", "Save"))
A_MOMENT = {"action": "wait", "value": "600"}  # the loop has begun
FILL = {"action": "fill", "target": {"label": "Amount"}, "value": "5"}
SAVED = {"kind": "visible", "target": {"text": "Saved"}}


@pytest.fixture(scope="module")
def app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site: Path = tmp_path_factory.mktemp("site")
    for name, script in PAGES.items():
        (site / f"{name}.html").write_text(PAGE.replace("SCRIPT", script), encoding="utf-8")
    with StaticAppServer(site) as server:
        yield server.url


@pytest.fixture
def slow() -> Iterator[Callable[..., str]]:
    """A server whose first page leads to "/next", which it answers after the seconds given, with "Saved"."""
    over, servers = threading.Event(), list[ThreadingHTTPServer]()

    def serve(seconds: float, edit: str = "setTimeout(() => { location.href = '/next' }, 1000)") -> str:
        class App(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def do_GET(self) -> None:
                if self.path == "/next":
                    over.wait(seconds)
                script = "say('Saved')" if self.path == "/next" else f"edit = () => {{ {edit} }}"
                body = PAGE.replace("SCRIPT", script).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass  # the browser is gone

        servers.append(ThreadingHTTPServer(("127.0.0.1", 0), App))
        threading.Thread(target=servers[-1].serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{servers[-1].server_port}"

    yield serve
    over.set()
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def soon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stuck, "ASKED_AFTER", 1.0)
    monkeypatch.setattr(stuck, "SILENT_FOR", 4.0)


def _check(page: str, *steps: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": [{"action": "goto", "value": f"/{page}.html"}, *steps], "expect": [SAVED]})


def _open_and(*steps: dict[str, Any]) -> Check:
    return Check.model_validate({"steps": [{"action": "goto", "value": "/"}, *steps], "expect": [SAVED]})


async def _ends(work: Awaitable[T], within: float = 90.0) -> T:
    """``work``, which must end: a wait that only cancelled it would wait for the page once more."""
    task = asyncio.ensure_future(work)
    done, _ = await asyncio.wait({task}, timeout=within)
    assert done, "it never ended"
    return task.result()


async def _run(app: str, *checks: Check, artifacts: Path | None = None) -> list[CheckResult]:
    runner = CheckRunner(replay_failed=False, navigation_timeout=3.0)
    return await _ends(runner.run(app, [(f"c{n}", check) for n, check in enumerate(checks)], artifacts))


async def test_a_loop_after_a_click_fails_the_check_and_the_next_one_runs(app: str, soon: None, tmp_path: Path) -> None:
    looped, right = await _run(app, _check("after-a-click", EDIT, A_MOMENT, FILL, SAVE), _check("right", EDIT, FILL, SAVE), artifacts=tmp_path)
    assert not looped.passed and not looped.blocked and not looped.outcomes
    # What waited, and the step that started the loop: a repair begins with the second.
    assert looped.summary().startswith("Could not perform step 4 'fill ") and "in an endless loop; before that came step 2 'click button \"Edit\"'" in looped.summary()
    assert not looped.in_doubt() and not looped.limited and not looped.missing_target and not looped.near
    assert right.passed and right.screenshot, right.summary()


async def test_a_loop_while_the_page_loads(app: str, soon: None) -> None:
    [looped] = await _run(app, _check("while-it-loads", EDIT))
    assert looped.summary().startswith("Could not perform step 1 ") and "the page stopped answering" in looped.summary(), looped.summary()


async def test_a_loop_that_starts_when_all_was_seen_is_no_pass(app: str, soon: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ "Saved" was there, and nobody can use the page any more. It shows when its picture is taken."""
    capture, seen = CheckRunner._capture_evidence, list[bool]()

    async def loops_first(self: CheckRunner, context: Any, page: Any, result: CheckResult, *rest: Any) -> None:
        seen.append(result.passed)
        await page.evaluate("setTimeout(loop, 0)")
        await capture(self, context, page, result, *rest)

    monkeypatch.setattr(CheckRunner, "_capture_evidence", loops_first)
    [looped] = await _run(app, _check("right", SAVE), artifacts=tmp_path)
    assert seen == [True] and not looped.passed and not looped.outcomes and not looped.screenshot
    assert looped.summary().startswith("Could not perform what the page should show after the steps (the page stopped answering"), looped.summary()


async def test_a_page_that_is_busy_for_some_seconds_is_judged_as_before(app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stuck, "ASKED_AFTER", 0.1)
    [result] = await _run(app, _check("busy", EDIT, {"action": "wait", "value": "1000"}, FILL, SAVE))
    assert result.passed, result.summary()


async def test_a_page_that_the_server_takes_long_for_is_waited_for(slow: Callable[..., str], soon: None) -> None:
    """The browser answers nothing about the page before while the next one is on its way: that is no loop. Seen on dev
    servers, which compile a page when it is first asked for."""
    [result] = await _run(slow(10.0), _open_and(EDIT))
    assert result.passed, result.summary()


async def test_a_page_that_never_comes_ends_too(slow: Callable[..., str], soon: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stuck, "OPENED_WITHIN", 6.0)
    [result] = await _run(slow(600.0), _open_and(EDIT, A_MOMENT, FILL))
    assert not result.passed and not result.outcomes
    assert "the page that was being opened did not come within 6 s" in result.summary() and "loop" not in result.summary()


@pytest.mark.parametrize(
    "edit",
    [
        "const frame = document.createElement('iframe'); frame.src = '/next'; document.body.append(frame); setTimeout(loop, 500)",
        "location.href = '/next'; setTimeout(() => { window.stop(); setTimeout(loop, 300) }, 300)",
    ],
    ids=["a frame that is loaded", "a page that is not opened after all"],
)
async def test_a_loop_is_seen_beside(slow: Callable[..., str], soon: None, edit: str) -> None:
    [result] = await _run(slow(600.0, edit), _open_and(EDIT, A_MOMENT, FILL))
    assert not result.passed and "endless loop" in result.summary(), result.summary()


async def test_a_step_that_gave_up_on_a_slow_page_keeps_its_own_reason(slow: Callable[..., str], soon: None) -> None:
    began = time.monotonic()
    [result] = await _run(slow(600.0), _open_and({"action": "goto", "value": "/next"}))
    assert "Timeout 3000ms exceeded" in result.summary(), result.summary()
    assert time.monotonic() - began < 30


async def test_what_goes_wrong_beside_it_is_passed_on() -> None:
    with pytest.raises(ValueError, match="its own"):
        async with stuck.answering(SimpleNamespace(pages=[], on=lambda *_: None)):
            raise ValueError("its own")


@pytest.fixture
def opened() -> Iterator[Callable[..., tuple[str, list[str]]]]:
    """A server and the paths it was asked for. The page runs each of ``scripts`` in turn, and then the last one again."""
    servers = list[ThreadingHTTPServer]()

    def serve(*scripts: str) -> tuple[str, list[str]]:
        asked = list[str]()

        class App(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def do_GET(self) -> None:
                page = self.path == "/login"
                body = PAGE.replace("SCRIPT", scripts[min(len(asked), len(scripts) - 1)]).encode() if page else b""
                if page:
                    asked.append(self.path)
                self.send_response(200 if page else 404)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        servers.append(ThreadingHTTPServer(("127.0.0.1", 0), App))
        threading.Thread(target=servers[-1].serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{servers[-1].server_port}", asked

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()


SIGNS_IN = Check.model_validate({"steps": [EDIT, A_MOMENT, FILL, SAVE], "expect": [SAVED]})


async def test_a_sign_in_page_that_was_silent_once_is_opened_again(opened: Callable[..., tuple[str, list[str]]], soon: None) -> None:
    """A computer with no memory left did this to a page that was right, and the run ended there (#629)."""
    url, asked = opened("loop();", "")
    await _ends(CheckRunner().sign_in(url, "/login", SIGNS_IN))
    assert asked == ["/login"] * 2


@pytest.mark.parametrize(("free", "said"), [(180, "180 MB of memory free"), (6000, ""), (None, "")])
async def test_a_sign_in_page_that_stays_silent_names_both_causes(
    opened: Callable[..., tuple[str, list[str]]], soon: None, monkeypatch: pytest.MonkeyPatch, free: int | None, said: str
) -> None:
    monkeypatch.setattr(stuck, "free_memory", lambda: free)
    url, asked = opened("loop();")
    with pytest.raises(SignInError) as refused:
        await _ends(CheckRunner().sign_in(url, "/login", SIGNS_IN))
    told = str(refused.value)
    assert refused.value.page_silent and asked == ["/login"] * 2
    assert "endless loop" in told and "too busy" in told and "opened twice" in told
    assert len(f"Contexer could not sign in (3 tries): {told}") <= 200  # what the last line of a run keeps of it
    assert said in told and ("MB" in told) == bool(said)


async def test_a_page_that_goes_silent_when_it_is_loaded_and_before_anything_is_typed_is_opened_again(
    opened: Callable[..., tuple[str, list[str]]], soon: None
) -> None:
    """A page that takes over in the browser after it was loaded: the first step is still looking for its field."""
    url, asked = opened("document.querySelector('input').disabled = true; addEventListener('load', () => setTimeout(loop, 300))", "")
    await _ends(CheckRunner().sign_in(url, "/login", Check.model_validate({"steps": [A_MOMENT, FILL, SAVE], "expect": [SAVED]})))
    assert asked == ["/login"] * 2


async def test_a_sign_in_page_that_goes_silent_after_a_step_is_not_opened_again(opened: Callable[..., tuple[str, list[str]]], soon: None) -> None:
    """What the steps sent may have arrived: a wrong password typed again and again can lock the account."""
    url, asked = opened(PAGES["after-a-click"])
    with pytest.raises(SignInError) as refused:
        await _ends(CheckRunner().sign_in(url, "/login", SIGNS_IN))
    assert asked == ["/login"] and not refused.value.page_silent


async def test_a_silent_sign_in_page_sends_nobody_to_the_account(opened: Callable[..., tuple[str, list[str]]], soon: None, tmp_path: Path) -> None:
    (tmp_path / "contexer.toml").write_text(
        """[auth]
url = "/login"
steps = [{ action = "click", target = { role = "button", name = "Edit" } }]
expect = [{ kind = "visible", target = { text = "Editing" } }]
""",
        encoding="utf-8",
    )
    session = VerificationSession(tmp_path, RunDir.create(tmp_path))
    url, _ = opened("loop();")
    app: Any = SimpleNamespace(url=url, shown_url=url, kind="dev")
    assert await _ends(session.signed_in_state(app)) is None
    for told in (session.sign_in_advice, session.sign_in_failure(app)):
        assert "[auth] steps" not in told and "account" not in told and "credentials" not in told and "`host`" not in told
    assert "Close other programs" in session.sign_in_advice
    assert "take [auth] out of contexer.toml" in session.sign_in_advice  # the page with the loop may be what the goal repairs


def test_the_free_memory_is_a_number_or_not_known() -> None:
    free = stuck.free_memory()
    assert free is None or free > 0


async def test_the_sign_in_and_the_first_look_end_too(app: str, soon: None) -> None:
    async def sign_in() -> str:
        with pytest.raises(SignInError) as refused:
            await CheckRunner().sign_in(app, "/after-a-click.html", _check("after-a-click", EDIT, A_MOMENT, FILL, SAVE))
        return str(refused.value)

    began = time.monotonic()  # with time for the page to come at all: on a busy computer 3 s were not enough beside the other browser
    said, seen = await _ends(asyncio.gather(sign_in(), PlaywrightObserver().observe(f"{app}while-it-loads.html", timeout=20.0)))
    assert "the page stopped answering" in said
    assert not seen.success and (seen.error or "").startswith("the page stopped answering")
    assert time.monotonic() - began < 80
