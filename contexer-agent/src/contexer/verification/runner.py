"""Executes acceptance checks against a live application in a real browser."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
import math
import os
import re
import time
import weakref
from collections import Counter, deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from functools import partial, reduce
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast
from urllib.parse import unquote, urljoin, urlsplit

from contexer.addresses import credential_values, has_credentials, without_credentials
from contexer.browser.launch import BrowserStartError, chromium, close_browser
from contexer.browser.stuck import PageStuck, answering
from contexer.observer.browser import did_not_start
from contexer.observer.network import (
    DEFAULT_NETWORK_ERRORS,
    AnswerTo,
    NetworkErrors,
    RateLimits,
    RequestLog,
    Unanswered,
    may_store,
    watch_answers,
    watch_rate_limits,
    watch_requests,
)
from contexer.observer.playwright import UI_SNAPSHOT_MAX_CHARS, capture_ui_snapshot, record_console_error
from contexer.verification import anyitem, rows, says, sight
from contexer.verification.before import MESSAGE, stands_before
from contexer.verification.checks import (
    DIALOG_ACTIONS,
    EXPECT_TIMEOUT,
    NOTHING_BEFORE,
    RATE_LIMIT_WAIT,
    RATE_LIMIT_WAIT_LIMIT,
    RESPONSE_KINDS,
    SAME_AT_FIRST,
    SAME_SINCE,
    TEST_SECRET_PREFIX,
    UNANSWERED_DIALOG,
    UNTOLD,
    Check,
    CheckResult,
    Expectation,
    ExpectationOutcome,
    Locator,
    MissingSecretError,
    Step,
    TwoNames,
    allow_secret_names,
    bounded_wait,
    expand_secrets,
    for_the_browser,
    holds,
    mask_here,
    masked_first,
    masking,
    only_by_name,
    order_problem,
    rate_limit_total,
    redact,
    request_parts,
    secret_allowed,
    show_item,
    whole_words,
    word_edges,
)
from contexer.verification.drawn import (
    LONGEST_READ_MS,
    READ_MS,
    OutOfTime,
    Patience,
    answered,
    by_their_labels,
    label_to_click,
    wait_until_drawn,
)
from contexer.verification.grown import is_known, know
from contexer.verification.instead import InItsRow, Pressed, control_in_its_row, may_be_in_a_row
from contexer.verification.left_data import Saves, can_be_why
from contexer.verification.models import Verdict, verdict_of
from contexer.verification.near import (
    FOR_A_SENTENCE_MS,
    NOT_VISIBLE,
    describe_missing,
    places,
    why_not_visible,
    with_places_cut,
)
from contexer.verification.opened import NOTES_WHAT_COMES, came_last
from contexer.verification.ownnames import own_names, put_back
from contexer.verification.pagecut import names_in, with_page_cut
from contexer.verification.readfacts import page_says
from contexer.verification.shown_name import MAX_CONTROLS, cut_names, names_of_all, names_of_one
from contexer.verification.twice import TwoPresses
from contexer.verification.under import (
    INNER_ITEMS,
    ITEM,
    ITEM_ROLES,
    LAST_HEADING,
    OTHER_ABOVE,
    heading_xpath,
    item_xpath,
    said_under,
)
from contexer.verification.uploads import Upload, UploadRefused, read_upload, upload_file

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext, ElementHandle, Page, Request
    from playwright.async_api import Locator as PWLocator

    from contexer.verification.routes import Route

logger = logging.getLogger(__name__)

_MISSING = "<no matching element>"
_BUSY_LOOK_SECONDS = 0.5  # for a text on a page that was waited for in vain to go quiet: it may be drawn again all the time
_ITEM_ROLES = ("listitem", "article", "row", "treeitem", "cell", "gridcell")  # what a step may read in pieces (`_as_a_step_reads`)
_GONE_LOOKS = 6  # in a row, before what `changed` is about counts as gone: a list may be fetched again all the time
# After it, when an element of the role holds the name only inside a word of its own name (#298).
_ONLY_INSIDE = ": only "
# How much of a name from the page is shown in the evidence.
_NAME_CHARS = 60
_COMPARATOR_KINDS = {"text", "value", "attribute", "css", "url", "title"}
# How much of a response's body a `body` expectation is compared with.
MAX_RESPONSE_CHARS = 100_000
_NO_REQUEST = "<no request was made>"
# A selector that matches nothing: what a target is looked for in when the element it is `within` is not one element.
_NOWHERE = "contexer-no-such-element"
_VISIBILITY_SCAN_LIMIT = 20
# What a step is `within` may be there twice for a moment, as under a dialog or beside a message that names it (#372).
# The step is refused when it has been several for this part of the step's time, and one that is alone again
# is acted in after it has been alone for this many seconds.
_SEVERAL_PART = 1 / 3
_ALONE_SECONDS = 0.3
# A `count` with `within` asks the browser once for each element `within` matches. More than this many are
# not counted in, and the expectation fails saying so: it never passes on the part it looked at.
MAX_WITHIN = 200
# How many items a failed `count` with `within` names.
_WITHIN_SHOWN = 3
# How many of the elements it counted a failed `count` names; the rest are counted.
_COUNTED_SHOWN = 10
# How much of such an element's tag is shown: a custom element's can be a sentence.
_TAG_CHARS = 30
# How much of one element's text an `order`, and evidence, reads from the page. Far more than is shown, so that a long token is
# read whole and masked before the text is cut. White space is one space first, or a run of it would use the limit up.
_READ_CHARS = 2000
# What an `order` compares: the text, or one attribute, of each element a person can see, in page order.
_ORDER_SCRIPT = """
(els, [attribute, limit]) => els
  .filter((el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden")
  .map((el) => {
    const value = attribute ? el.getAttribute(attribute) : (el.innerText ?? el.textContent ?? "");
    return value === null ? null : String(value).replace(/\\s+/g, " ").trim().slice(0, limit);
  })
"""
# How long the sign-in's expectations may take to hold, at least. An ordinary expectation waits 2 s; the
# first sign-in on a dev server waits for the server to compile the page it lands on. Seen on a real
# project: the sign-in was judged failed on /login, and the screenshot saved a moment later showed the app.
SIGN_IN_EXPECT_SECONDS = 20.0
# How long the page is asked for its alerts once a sign-in has failed.
ALERT_SECONDS = 2.0
# A sign-in that is tried again (gate/session.py: SIGN_IN_TRIES) first waits this long, at most, for the page
# to go quiet: no request under way, as after a dev server has compiled the page it just restarted for (#286).
SIGN_IN_QUIET_SECONDS = 10.0
# What a sign-in is told whose every expectation held before the step that sends it (#359). Never a failure: it may have worked.
CANNOT_TELL = (
    "every `expect` of [auth] already held before the sign-in was sent, so it cannot tell a refusal from a sign-in: "
    "expect something only a signed-in page shows, such as its \"Sign out\" button or its address"
)
# Seconds between two looks at a sign-in page a dev server is still compiling (`_first_page`).
_FIRST_PAGE_POLL = 0.2
# A page is quiet when no request was under way for this long, as Playwright's "networkidle" counts it.
_SILENT = 0.5
# An answer that takes longer than this is one a dev server is compiling, not one of a page that polls.
_SLOW_ANSWER = 2.0
# Code or a slow answer that came this lately may still lead to the page the sign-in ends on.
_STEADY = 5.0
# Whether a page shows anything yet: a text, or something a person could see or use.
_SHOWS_SCRIPT = """
() => {
  const body = document.body;
  if (!body) return false;
  if ((body.innerText || "").trim()) return true;
  return [...body.querySelectorAll("input,button,select,textarea,img,svg,canvas")].some((el) => el.getClientRects().length > 0);
}
"""
# A check that failed while the app answered 429 is replayed once more, alone, after the Retry-After the app
# gave (#283). With no Retry-After it waits this default, in seconds. The wait is what the app asked for or
# none at all (#293): `limit_wait`, and verification/checks.py for what one check and one replay wait at most.
RATE_LIMIT_WAIT_DEFAULT = 2.0


def limit_wait(asked: float, limit: float, left: float) -> float | None:
    """The seconds to wait on a 429 that asked for ``asked``, or None when that does not fit and no wait is given.

    ``asked`` is the app's ``Retry-After`` (0, or anything that is no wait, for none: the default is due then).
    ``limit`` is what one check waits (``[checks] rate_limit_wait``) and ``left`` what the replay may still
    wait. A wait that does not fit is not cut short: the replay after a shorter one would be limited again.
    Whatever is passed, the answer is never more than ``RATE_LIMIT_WAIT_LIMIT``: the app's header is data,
    and no value of it makes a replay hang.
    """
    need = asked if asked > 0 else RATE_LIMIT_WAIT_DEFAULT  # NaN is not above 0
    return need if need <= bounded_wait(limit) and need <= left else None


def learned_pace(asked: float, before: int) -> float:
    """The seconds to add between checks after a 429 that asked for ``asked``, met after ``before`` checks ran (#302).

    The app answered ``before`` checks and then asked for a wait: that wait, spread over those checks, is what
    each of them was early by. Whole seconds, rounded up. ``asked`` is read as ``limit_wait`` reads it: the
    default for none, and never more than ``RATE_LIMIT_WAIT_LIMIT``.
    """
    need = min(asked, RATE_LIMIT_WAIT_LIMIT) if asked > 0 else RATE_LIMIT_WAIT_DEFAULT  # NaN is not above 0
    return float(math.ceil(need / max(before, 1)))


@dataclass
class LimitMemory:
    """What a runner keeps of the app's rate limit from one replay to the next (#302).

    Seen on a real project: the fifth check of each of a run's three replays met the same limit, and the run
    waited 46 s, 48 s and 44 s. ``waited`` adds up every second a replay waited on the limit (a wait before a
    check is replayed, a check that was held, a pause that was learned), for whoever says where a run's time
    went. ``pace`` is the pause between checks learned from the 429s so far, and ``why`` the last of them in
    words. ``[checks] pause`` is the person's own pause: with one set nothing is learned, and it is not counted.
    A runner that never met a 429 has a ``pace`` of 0 and waits nothing.
    """

    waited: float = 0.0
    pace: float = 0.0
    why: str = ""


# How long a replay that follows at once waits for what the app's own server still owes the page: in one check, and in all the
# replays of a run together (#366). A route that a dev server compiles took 7 to 18 s when it was tried.
ANSWER_WAIT = 20.0
ANSWER_WAITS = 60.0


@dataclass
class _AnswerWaits:
    """What a runner may still wait for late answers. A copy of the runner takes its waits from the same one."""

    left: float


@dataclass
class _LimitWaits:
    """What one replay (one call of ``CheckRunner.run``) waits on the app's rate limit: every wait is taken from ``left``."""

    limit: float  # what one check waits at most
    left: float  # what the replay may still wait altogether
    # The wait the next check is held for: the app limited the last one, which has no replay left (#293).
    hold: float = 0.0
    # What the runner keeps from replay to replay, how many checks this replay has started, and whether a pause
    # is learned at all (not beside `[checks] pause`).
    memory: LimitMemory = field(default_factory=LimitMemory)
    ran: int = 0
    learns: bool = True

    def met(self, asked: float) -> None:
        """A check of this replay was answered 429 and asked for ``asked``: the pause between checks grows.

        It adds to a pause that did not keep the replay under the limit, and one pause is never longer than
        one check waits (``limit``).
        """
        if not self.learns:
            return
        pace = min(self.memory.pace + learned_pace(asked, self.ran - 1), self.limit)
        if pace > self.memory.pace:
            need = asked if asked > 0 else RATE_LIMIT_WAIT_DEFAULT
            self.memory.pace = pace
            self.memory.why = f"the app asked for a wait of {min(need, RATE_LIMIT_WAIT_LIMIT):g} s at check {self.ran} of a replay"

    def gap(self, total: int) -> float:
        """The learned pause before a check of a replay of ``total`` checks, taken from what is left; 0 for none.

        The pauses of one replay are at most ``limit`` together, and they come out of what the replay may
        wait altogether, as its waits do: no replay waits longer on the app's limit than it did before (#293).
        """
        if not self.learns or total < 2 or self.memory.pace <= 0:
            return 0.0
        pause = math.floor(max(min(self.memory.pace, self.limit / (total - 1), self.left), 0.0) * 10) / 10  # tenths, as it is said
        self.left -= pause
        return pause

    def take(self, asked: float) -> float | None:
        """The wait for a 429 that asked for ``asked``, taken from what is left; None when it does not fit."""
        wait = limit_wait(asked, self.limit, self.left)
        if wait is not None:
            self.left -= wait
        return wait


TraceMode = Literal["off", "on", "on-failure"]
# What signs a replay in again (#290): given the signed-in state a check just ran with, it answers the state to
# replay that check with, or None when no new sign-in is made. Whoever signed the replay in sets it
# (gate/session.py: VerificationSession.sign_in_again) and keeps count; the runner asks once for a check.
SignInAgain = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]
# What looks at the page of a check that passed, while it is still open: the criterion's id, the check, the page and
# the folder of its evidence. The verdict is made by then and nothing this does can change it (look/measure.py).
Judged = Callable[[str, Check, "Page", "Path | None"], Awaitable[None]]
# Called before each step with its number, from 1, and the page as the steps before it left it.
BeforeStep = Callable[[int, "Page"], Awaitable[None]]
_BEFORE_STEP_SECONDS = 5.0
# Seconds it may take. It keeps a shorter limit of its own; this one is for a page that stops answering.
JUDGED_SECONDS = 30.0


@dataclass(frozen=True)
class ReplayProgress:
    """One thing a replay reports while it runs, for whoever watches it (issue 234).

    ``browser``: the browser was launched; ``browser`` and ``version`` are what it says about itself, and
    ``total`` is how many checks it is about to replay at ``url``. ``check-start`` and ``check-done``: one
    check, the ``index``-th of ``total``; a finished one says whether it ``passed``, its ``verdict`` (a check that
    could not be tried did not pass and refutes nothing), how long it took and whether it only passed on its
    second replay (``flaky``).

    It reports and decides nothing: the verdict is the list ``CheckRunner.run`` returns.
    """

    kind: Literal["browser", "check-start", "check-done"]
    criterion_id: str = ""
    index: int = 0
    total: int = 0
    passed: bool | None = None
    verdict: Verdict | None = None
    seconds: float = 0.0
    flaky: bool = False
    browser: str = ""
    version: str = ""
    headless: bool = True
    url: str = ""


ReplayWatcher = Callable[[ReplayProgress], None]


def _ended(cid: str, index: int, total: int, result: CheckResult, took: float) -> ReplayProgress:
    """The check ``cid`` is over, with ``result``."""
    verdict = verdict_of(result.passed, result)
    return ReplayProgress("check-done", cid, index, total, passed=result.passed, verdict=verdict, seconds=took, flaky=result.flaky)


def _tell(watcher: ReplayWatcher | None, progress: ReplayProgress) -> None:
    """Pass ``progress`` on. A watcher that fails is a view that broke: the replay goes on without it."""
    if watcher is None:
        return
    try:
        watcher(progress)
    except Exception as exc:  # noqa: BLE001 - what watches a replay must never change its result
        logger.debug("A replay watcher failed: %s", exc)


def same_missing_target(checks: list[tuple[str, Check]], results: list[CheckResult]) -> str:
    """The one target every failed check of a replay missed first, or '' when their second replay is still owed.

    ``results`` are the checks' results so far, in the order of ``checks``. It is '' unless two or more failed,
    every failure is a target the page did not have, and it is the same target. It is '' too when a check
    that passed uses that target: then the page has it some of the time, which is what a second replay is for.
    """
    failed = [result for result in results if not result.passed and not result.limited]  # a rate limit hid the page
    missed = {result.missing_target or result.refused_item for result in failed}
    if len(failed) < 2 or len(missed) != 1 or "" in missed:
        return ""
    [target] = missed
    for (_, check), result in zip(checks, results, strict=False):
        targets = [part.target for part in (*check.steps, *check.expect) if part.target is not None]
        targets += [exp.before for exp in check.expect if exp.before is not None]
        looked_for = [t.describe() for t in targets] + [t.within.describe() for t in targets if t.within is not None]
        if result.passed and target in looked_for:
            return ""
    return target


def _missed_too(result: CheckResult, others: list[CheckResult]) -> bool:
    """Whether another check failed on the same missing target: then it is probably not there (``same_missing_target``)."""
    missed = result.missing_target or result.refused_item
    return any(not other.passed and missed == (other.missing_target or other.refused_item) for other in others if other is not result)


class SignInError(Exception):
    """The configured login flow did not reach a signed-in state.

    ``page_silent``: its page gave no sign of life before any step was done, so no step and no account is why (#629), and what
    can be why instead."""

    def __init__(self, why: str, page_silent: str = "") -> None:
        super().__init__(why)
        self.page_silent = page_silent


# What puts the app's data back before a check. Called with nothing for the default (``[app] reset``) and
# with the name for a check that says ``"data": "<name>"``; it answers why it failed, or ``None``.
BeforeEach = Callable[..., Awaitable[str | None]]


# What a result says of the page as it was when the replay ended.
_OF_THE_PAGE_AT_THE_END = {
    "outcomes", "blocked", "ui_at_failure", "looked_for", "several", "redirect", "redirect_advice", "missing_target", "near",
    "not_told", "refused_item", "signed_out", "page_says", "screenshot",
}  # fmt: skip


def _stopped_answering(result: CheckResult, check: Check, how: str) -> CheckResult:
    """The failure of a replay whose page stopped answering during it.

    What the replay itself said is left out: its calls ended because the page was closed. The step that started the loop
    is mostly the last one that did something before the step that waited, so both are named.
    """
    at, steps = result.got_to, check.steps
    if 1 <= at <= len(steps):
        doing = f"step {at} '{steps[at - 1].describe()}'"
    else:
        doing = "the opening of the page" if at < 1 else "what the page should show after the steps"
    did = [f"step {n} '{step.describe()}'" for n, step in enumerate(steps[: max(0, at - 1)], 1) if step.action != "wait"]
    before = f"; before that came {did[-1]}" if did else ""
    nothing = CheckResult(criterion_id=result.criterion_id, passed=False).model_dump(include=_OF_THE_PAGE_AT_THE_END)
    return result.model_copy(update={**nothing, "passed": False, "failed_step": f"{doing} ({how}{before})"})


async def _put_data_back(before_each: BeforeEach | None, check: Check) -> str | None:
    """Give ``check`` the data it starts from. ``None`` when that is done, else the step that failed.

    Every replay passes here, the first and the one after a failure, so a check that names its data never
    runs from the default data and a flaky one is replayed from the data it named.
    """
    if check.data is None:
        problem = await before_each() if before_each is not None else None
        return f"the [app] reset ({problem})" if problem else None
    if before_each is None:
        return f'the starting data "{check.data}" (this replay was given no [app.data] commands to run)'
    problem = await before_each(check.data)
    return f'the [app.data] command for "{check.data}" ({problem})' if problem else None


# How long a ``no_errors`` check waits for the page's own short timers to finish before it counts errors.
QUIET_TIMEOUT_MS = 3000

# How long a check waits for the answer to what its steps made the page send, before it opens a page again or asks the
# server itself (#460). Longer than a step: an app that is still saving is not done, however slow its server.
SAVE_TIMEOUT = 10.0
# How long a step that sets a field waits for what is no save of the check (#584). Shorter: a poll can stay open for minutes.
READ_BEFORE_TYPING = 3.0
# And for an address that gave no answer in its time before, when a page was opened: it can be the one of all its values.
_ONCE_MORE = 1.0
# A page empties its field in a moment, or only plays that it saves: of its own timers those that end within this are waited for.
_TYPED_AFTER_MS = 600
_SETS_A_FIELD = ("fill", "select", "check", "uncheck")
# What the page's own script goes on with after an answer is done first. Then: the timers made until now, and how many of those are left.
_SHORT_TIMERS_JS = """([made, within]) => new Promise((done) => setTimeout(() => {
  const timers = window.__contexerPendingTimers;
  if (!timers) return done([0, 0]);
  const upTo = made ?? timers.made();
  done([upTo, timers(upTo, within)]);
}, 0))"""
# A save is often sent a moment after the click or the typing. A longer timer is a message that goes away by itself.
_SENT_WITHIN_MS = 1000

# How long a check waits for a page to be done before it judges that something is not on it (#325), and how long nothing
# may happen for that. One that only goes on changing, as a clock with hundredths does, gets QUIET_TIMEOUT_MS.
DRAWN_TIMEOUT = 10.0
_STILL_SECONDS = 0.3
# What of a page may still change: its short timers made before the first look, its changes since then, and whether it
# is read to its end. The title is no change, and neither is a style: an animation sets it for as long as it runs.
_DRAWING_SCRIPT = """
() => {
  const timers = window.__contexerPendingTimers;
  if (!window.__contexerDrawing) {
    const seen = { changes: 0, made: timers ? timers.made() : 0 };
    new MutationObserver((all) => {
      seen.changes += all.filter((one) => !document.head || !document.head.contains(one.target)).length;
    }).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["class", "hidden", "open"] });
    Object.defineProperty(window, "__contexerDrawing", { value: seen });
  }
  const seen = window.__contexerDrawing;
  return [timers ? timers(seen.made) : 0, seen.changes, document.readyState !== "loading"];
}
"""

# Counts the page's pending short timers, so "no errors" is asked once the app has finished starting and
# not after a fixed wait a slow machine can outlast. With ``upTo`` and ``within`` only the timers made until then
# (``made``) and at most that long: a clock makes a new one each time and would never be done. The app's timers run
# exactly as before: the same callback, delay, arguments and id. A timer longer than LIMIT, and one given as a string,
# is not counted.
_PENDING_TIMERS_SCRIPT = """
(() => {
  if (window.__contexerPendingTimers) return;
  const LIMIT = 2000;
  const pending = new Map();
  let made = 0;
  const set = window.setTimeout, clear = window.clearTimeout;
  window.setTimeout = function (fn, delay, ...args) {
    if (typeof fn !== "function" || (Number(delay) || 0) > LIMIT) return set.call(this, fn, delay, ...args);
    const id = set.call(this, function () {
      pending.delete(id);
      return fn.apply(this, arguments);
    }, delay, ...args);
    pending.set(id, { nr: ++made, delay: Number(delay) || 0 });
    return id;
  };
  window.clearTimeout = function (id) {
    pending.delete(id);
    return clear.call(this, id);
  };
  const count = (upTo = Infinity, within = Infinity) => [...pending.values()].filter((t) => t.nr <= upTo && t.delay <= within).length;
  count.made = () => made;
  Object.defineProperty(window, "__contexerPendingTimers", { value: count });
})();
"""


class CheckRunner:
    """Runs each check in a fresh browser context.

    Isolation matters: a check that mutates state (cart, theme, auth) must not
    leak into the next one. Expectations auto-retry until ``expect_timeout`` so
    asynchronous UI updates are not reported as failures.

    With an ``artifacts_dir``, each check leaves a screenshot of the page as it
    was judged, and (per ``trace``) a Playwright trace for the trace viewer.

    A check that fails is replayed once more, after the reset. One that then
    passes is marked ``flaky``: it counts as passed, and is named as flaky
    with its first failure in its row of the terminal and of report.html and
    in the gate's decision (``CheckResult.flaky`` says where else).
    ``replay_failed=False`` turns that off. A check whose target the page did not
    have gets that second replay after every check has run once, and not at all
    when every failure of the replay missed the same target (``_settle_held``).
    When the app stops that second replay (a 429, or signed out), it gets the wait
    or the new sign-in a stopped first replay gets and the check is replayed once
    more. Stopped again, the first replay's failure stands and says it was seen
    once (``_replay``, #295).

    Where nothing puts the data back (``data_stays``), a pass on the second replay does not count when another check sent
    something in between that can have changed what is stored: the check stays failed and says so (#366). So a check that missed
    its target is replayed at once there, and a third time after the others when none of them stored anything (``_settle_held``).

    ``network_errors`` says which requests to the app ``no_errors`` counts
    (``[checks] network_errors``, ``observer/network.py``).

    What a check saw is masked here, where its result is made, so every reader of it gets masked text: the
    values in ``secrets`` (the passwords and codes ``[auth]`` types, which ``gate/session.py`` sets), the
    provider keys and tokens in the environment, and text shaped like a key (``crew/transcript.py: Masker``).
    """

    def __init__(
        self,
        headless: bool = True,
        navigation_timeout: float = 15.0,
        action_timeout: float = 3.0,
        expect_timeout: float = EXPECT_TIMEOUT,
        settle_ms: int = 250,
        trace: TraceMode = "off",
        replay_failed: bool = True,
        project_root: Path | None = None,
        network_errors: NetworkErrors = DEFAULT_NETWORK_ERRORS,
        secrets: list[str] | None = None,
        routes: list[Route] | None = None,
        pause: float = 0.0,
        rate_limit_wait: float = RATE_LIMIT_WAIT,
    ) -> None:
        self.replay_failed = replay_failed
        # `[checks] pause`: seconds to wait before each check after the first, for an app that limits requests.
        self.pause = pause
        # `[checks] rate_limit_wait`: what one check waits, at most, on the app's rate limit. All the checks of
        # one replay wait twice that together (verification/checks.py: rate_limit_total). `sleep` is how the
        # runner waits on a rate limit: a test passes one that takes no time.
        self.rate_limit_wait = rate_limit_wait
        self.sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
        # What this runner waited on the app's rate limit, in every replay it made, and the pause between
        # checks it learned from a 429 (#302). A run keeps one runner, so its later replays are paced.
        self.limits = LimitMemory()
        # Off: on a real app with a fixed window the learned pause made a run's replays slower and a 429 still
        # came in every one (#302). What a replay waited is still added up and said.
        self.learn_pace = False
        # `[checks.routes]`: the requests answered from a fixture file, in every context a check or the sign-in
        # runs in (verification/routes.py). A replay of a project's contracts sets it (gate/session.py).
        self.routes: list[Route] = list(routes or [])
        # Values no result may show besides a check's own ${NAME} values: the [auth] passwords and codes.
        self.secrets: list[str] = list(secrets or [])
        self.network_errors: NetworkErrors = network_errors
        # The project the checks belong to: the only place an `upload` step may take a file from. A replay
        # of a project's contracts sets it (gate/session.py); without it an upload step is refused.
        self.project_root = project_root
        # The files the `upload` steps of the check on each page set, as the evidence names them.
        self._uploads: weakref.WeakKeyDictionary[Any, list[str]] = weakref.WeakKeyDictionary()
        # The steps of the check on each page whose target matched several elements, as the evidence says it.
        self._ambiguous: weakref.WeakKeyDictionary[Any, list[str]] = weakref.WeakKeyDictionary()
        # What they pressed for something that nothing on the page is called (instead.py).
        self._instead: weakref.WeakKeyDictionary[Any, list[str]] = weakref.WeakKeyDictionary()
        # And what that is in its row, by the role and the name of the step: an expectation of that name means it too (#437).
        self._pressed: weakref.WeakKeyDictionary[Any, dict[tuple[str, str], Pressed]] = weakref.WeakKeyDictionary()
        # The controls the check on each page used that a person reads under other words (shown_name.py, #323),
        # and the reads under way: the loop keeps no strong reference to a task.
        self._two_names: weakref.WeakKeyDictionary[Any, list[TwoNames]] = weakref.WeakKeyDictionary()
        self._reading: set[asyncio.Task[None]] = set()
        # What the check on each page saw of the names it expects to be gone, while its steps ran (#346).
        self._names: weakref.WeakKeyDictionary[Any, list[_Named]] = weakref.WeakKeyDictionary()
        # The items a check looks inside whatever their role (#437): asked before each step, for what it does to them.
        self._items: weakref.WeakKeyDictionary[Any, list[Locator]] = weakref.WeakKeyDictionary()
        # What the check on each page expects to come with its last press, from that step on (sight.py, #508).
        self._awaited: weakref.WeakKeyDictionary[Any, sight.Awaited] = weakref.WeakKeyDictionary()
        self.signed_in_url = ""
        # ``CANNOT_TELL`` when that is so of the last sign-in, else "".
        self.sign_in_doubt = ""
        # The `[auth]` address, and what signs the replay in again: set by the session that signed in. With no
        # address no check is ever "signed out"; with no `sign_in_again` one that is gets no second replay (#290).
        self.sign_in_page = ""
        self.sign_in_again: SignInAgain | None = None
        self.on_judged: Judged | None = None
        self.before_step: BeforeStep | None = None
        # Makes one step of the check a double click and reads what that sent (twice.py, #630); and whether the step under way is it.
        self.twice: TwoPresses | None = None
        self._double: weakref.WeakKeyDictionary[Any, bool] = weakref.WeakKeyDictionary()
        self.headless = headless
        self.navigation_timeout = navigation_timeout
        self.action_timeout = action_timeout
        self.expect_timeout = expect_timeout
        # How long a page may take to say what a `changed` compares with (#420). Not longer in a sign-in, which has
        # more patience for what its steps lead to.
        self.first_text_timeout = expect_timeout
        self.settle_ms = settle_ms
        self.save_timeout = SAVE_TIMEOUT
        self.field_timeout = READ_BEFORE_TYPING
        self._silent: Counter[tuple[str, str, bool]] = Counter()  # how often an address gave no answer in the time a field waits for it
        self._long_polls: Counter[tuple[str, str, int]] = Counter()  # how often one was sent again as soon as it had news (``Unanswered.news``)
        self.drawn_timeout = DRAWN_TIMEOUT
        # Set for the first sign-in on a dev server. A click otherwise waits, within its own time, for a page it leads
        # to, which such a server may still have to compile; that page is waited for after the step (`_opened`).
        self.cold = False
        # Set for every sign-in: a click or key that was sent is made, and what the page shows then decides (`_was_sent`, #580).
        self.signs_in = False
        # Whether the replay under way did anything on its page, and why that may have been silent before it did (#629).
        self._did_something = False
        self._silent_at_first = ""
        self.trace = trace
        # Whether what one check stores is there for the next one (gate/session.py: data_stays, which sets it), and how
        # many replays and data commands may have changed it so far (#366).
        self.data_stays = False
        # Whether each replay names what it adds anew (ownnames.py, #585): where the app may store it, whatever a reset puts back
        # (#614), and not where a page is read for the approved names while a check is played. The checks of this run, and the
        # tags its replays gave.
        self.app_stores = False
        self.seeded_tags: set[str] = set()  # those that files of the project have: names of rows that are there from the start
        self.names_anew = True
        self._beside: list[Check] = []
        self._tags: set[str] = set()
        self._stored = 0
        self.contract_id = ""  # whose checks are replayed (gate/session.py): two contracts can have a check of one name
        self.left_in_app = Saves()  # which checks did, to say it beside a failure: of every replay of a run (#537)
        # What the page of each check waits for, and how long all of them may still be waited for.
        self._unanswered: weakref.WeakKeyDictionary[Any, Unanswered] = weakref.WeakKeyDictionary()
        self.answers = _AnswerWaits(ANSWER_WAITS)
        # What the last `request` step of the check on each page was answered with: status and body.
        self._responses: weakref.WeakKeyDictionary[Any, tuple[int, str]] = weakref.WeakKeyDictionary()
        # What the app's own server was asked by the check on each page, and how it answered (#353).
        self._asked: weakref.WeakKeyDictionary[Any, RequestLog] = weakref.WeakKeyDictionary()
        self._begun: weakref.WeakKeyDictionary[Any, bool] = weakref.WeakKeyDictionary()  # whether the driver was told to act for the step under way
        self._clicked: weakref.WeakKeyDictionary[Any, bool] = weakref.WeakKeyDictionary()  # whether the box of that step had its click, on the page before

    async def run(
        self,
        url: str,
        checks: list[tuple[str, Check]],
        artifacts_dir: Path | None = None,
        storage_state: dict[str, Any] | None = None,
        before_each: BeforeEach | None = None,
        timeout_scale: float = 1.0,
        on_progress: ReplayWatcher | None = None,
    ) -> list[CheckResult]:
        """Execute ``(criterion_id, check)`` pairs in order and return one result each.

        ``storage_state`` is a signed-in session (from :meth:`sign_in`); checks
        run with it unless they say ``"login": false``. ``before_each`` runs
        before every check (the ``[app] reset`` command, or the ``[app.data]``
        command of a check that names its data, which it is then called with)
        and returns why it failed, or ``None``; a check whose reset failed cannot run.
        ``timeout_scale`` stretches every wait for this run (a dev server
        compiles each page and API route the first time it is hit).
        ``on_progress`` is told the browser that was launched and each check as it
        starts and ends (:class:`ReplayProgress`); it watches, and changes nothing.
        """
        if not checks:
            return []
        if timeout_scale != 1.0:
            scaled = copy.copy(self)
            scaled.navigation_timeout *= timeout_scale
            scaled.action_timeout *= timeout_scale
            scaled.expect_timeout *= timeout_scale
            scaled.field_timeout *= timeout_scale
            scaled.first_text_timeout *= timeout_scale
            return await scaled.run(url, checks, artifacts_dir, storage_state, before_each, on_progress=on_progress)

        if artifacts_dir is not None:
            artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._beside = [check for _cid, check in checks]
        total = len(checks)
        self._silent, self._long_polls = Counter(), Counter()  # the app can be another one than in the last run: repaired
        try:
            async with chromium(self.headless) as browser:
                name, version = _identity(browser)
                _tell(on_progress, ReplayProgress("browser", total=total, url=without_credentials(url), headless=self.headless, browser=name, version=version))
                results: list[CheckResult] = []
                # Checks whose first replay did not find its target: position -> the seconds spent so far, and what
                # had been stored by then. Their second replay waits until every check has run once
                # (`_settle_held`, #261). So does one more replay of a check that was replayed at once and missed again (#366).
                held: dict[int, tuple[float, int]] = {}
                waits = _LimitWaits(
                    bounded_wait(self.rate_limit_wait), rate_limit_total(self.rate_limit_wait), memory=self.limits, learns=self.learn_pace and self.pause <= 0
                )
                for index, (cid, check) in enumerate(checks, start=1):
                    held_for, waits.hold = waits.hold, 0.0
                    waits.ran = index
                    latest: CheckResult | None = None  # the last replay that was made, which the result may not be
                    if held_for > 0:
                        # The app limited the check before this one: this one would meet the same limit.
                        await self._wait_on_limit(max(held_for, self.pause))
                    elif index > 1 and self.pause > 0:
                        await asyncio.sleep(self.pause)  # `[checks] pause`
                    elif index > 1 and (paced := waits.gap(total)) > 0:
                        # A check of this run met the app's rate limit: the checks are spaced to stay under it (#302).
                        await self._wait_on_limit(paced)
                    _tell(on_progress, ReplayProgress("check-start", cid, index, total))
                    began = time.monotonic()
                    problem = await self._put_data_back(before_each, check)
                    if problem:
                        result = CheckResult(criterion_id=cid, passed=False, failed_step=problem)
                    else:
                        at_once = partial(self._seen_again_at_once, check, results)
                        first = result = await self._run_one(browser, url, cid, check, artifacts_dir, storage_state, at_once)
                        first.held = held_for
                        if result.limited and not result.signed_out:
                            # The app's rate limit, not the check: it is replayed after a wait, and never held.
                            result = await self._replay_limited(browser, url, cid, check, artifacts_dir, storage_state, before_each, result, waits)
                        if result.signed_out:
                            # The app ended the session: the check is replayed after a new sign-in, and the checks
                            # after it start from that sign-in (#290).
                            result, storage_state = await self._replay_signed_out(
                                browser, url, cid, check, artifacts_dir, storage_state, before_each, result
                            )
                        # A check that could not start for want of a sign-in fails the same way every time.
                        elif (
                            result is first
                            and not result.limited
                            and not result.passed
                            and self.replay_failed
                            and not (check.login is True and storage_state is None)
                        ):
                            if (result.missing_target or result.refused_item) and not at_once(result):
                                held[len(results)] = time.monotonic() - began, self._stored
                                results.append(result)
                                continue  # it is said to be done once it is known whether it is replayed again
                            result, storage_state, latest = await self._replay(
                                browser, url, cid, check, artifacts_dir, storage_state, before_each, result, waits
                            )
                            missed = at_once(first) and bool(result.missing_target or result.refused_item)
                            # One the app stopped, or that was made again after it had (`first_failure`), is not followed by another.
                            if missed and latest is not None and not latest.limited and not latest.first_failure:
                                held[len(results)] = time.monotonic() - began, self._stored
                                results.append(result)
                                continue
                    ended = latest or result
                    if ended.limited and ended.rate_limited and index < total:
                        # Still limited, with no replay left: the checks after it are not sent into the limit one
                        # by one. The next is held for the wait the app stated, once, if the replay has it left.
                        waits.hold = waits.take(ended.retry_after) or 0.0
                    results.append(result)
                    took = time.monotonic() - began  # the reset and a second replay included: what a person waited
                    _tell(on_progress, _ended(cid, index, total, result, took))
                if held:
                    await self._settle_held(browser, url, checks, results, held, artifacts_dir, storage_state, before_each, on_progress, waits)
                return results
        except Exception as exc:
            logger.warning("Browser unavailable for check execution: %s", exc)
            none = did_not_start(exc) if isinstance(exc, BrowserStartError) else ""
            return [
                CheckResult(criterion_id=cid, passed=False, failed_step=f"browser launch ({_short(exc)})", no_browser=none)
                for cid, _ in checks
            ]

    def _seen_again_at_once(self, check: Check, before: list[CheckResult], result: CheckResult) -> bool:
        """Whether a check that missed its target is replayed before the next one runs, and not once all of them have (#261).

        Where nothing puts the data back, the others would change what it failed on (#366). Unless one of those ``before`` it
        missed the same target, which is what waiting is for.
        """
        missed = bool(result.missing_target or result.refused_item) and not result.limited and self.replay_failed
        return missed and self.data_stays and check.data is None and not _missed_too(result, before)

    async def _put_data_back(self, before_each: BeforeEach | None, check: Check) -> str | None:
        """``_put_data_back``, counted: the data of an ``[app.data]`` command is there for the check that runs next (#366)."""
        self._stored += check.data is not None
        problem = await _put_data_back(before_each, check)
        if check.data is not None and not problem:
            self.left_in_app.checks.clear()  # such a command also removes what other checks stored
        return problem

    async def _until_answered(self, page: Page, url: str) -> None:
        """Wait while the app's own server owes ``page`` an answer: the replay that follows would meet the same wait (#366).

        Tried on a right app whose data route was compiled for 7 s at its first request: replayed at once, a check missed the
        same button twice and failed, where a replay after all the others had found it. What never comes costs ``ANSWER_WAIT``
        once for each check, and no more than ``ANSWER_WAITS`` in a run.
        """
        asked, began = self._unanswered.get(page), time.monotonic()
        ends = began + min(ANSWER_WAIT, self.answers.left)
        while asked is not None and asked.owed(url) and time.monotonic() < ends:
            await asyncio.sleep(0.1)
        self.answers.left -= time.monotonic() - began

    async def _wait_on_limit(self, seconds: float) -> None:
        """Wait ``seconds`` for the app's rate limit, and count them (``LimitMemory.waited``)."""
        await self.sleep(seconds)
        self.limits.waited += seconds

    async def _settle_held(
        self,
        browser: Browser,
        url: str,
        checks: list[tuple[str, Check]],
        results: list[CheckResult],
        held: dict[int, tuple[float, int]],
        artifacts_dir: Path | None,
        storage_state: dict[str, Any] | None,
        before_each: BeforeEach | None,
        on_progress: ReplayWatcher | None,
        waits: _LimitWaits,
    ) -> None:
        """Give the checks in ``held`` their second replay, unless every failure of this replay missed one same target.

        Seen on a real project: 13 checks, each new one failing at the same element the app did not have yet,
        and each replayed once more to rule out flakiness, for 9 and 10 minutes. A target that two or more
        checks did not find, each in its own browser context, is not there: replaying them again proves nothing
        new. A failure stays a failure either way; only a second replay can turn one into a flaky pass.

        One that was replayed at once and missed twice gets one more, last of all (#366). A right page can be late with no
        request open that could be waited for (``_until_answered``): its body comes after the headers, it polls, its data is on
        another host. Such a pass is worth what it was when every check waited for the others, and only while none of them
        stored anything since: then it proves nothing, and no replay is made. Nor is one for a target another check misses still.
        """
        absent = same_missing_target(checks, results)
        if absent:
            logger.debug("%d checks did not find %s: none is replayed a second time", len(held), absent)
        for position in sorted(held, key=lambda at: results[at].failed_twice):
            (spent, stored), (cid, check) = held[position], checks[position]
            began = time.monotonic()
            idle = results[position].failed_twice and (self._stored > stored or _missed_too(results[position], results))
            if not absent and not idle:
                results[position], storage_state, _latest = await self._replay(
                    browser, url, cid, check, artifacts_dir, storage_state, before_each, results[position], waits, stored
                )
            result = results[position]
            took = spent + time.monotonic() - began
            _tell(on_progress, _ended(cid, position + 1, len(checks), result, took))

    async def _replay(
        self,
        browser: Browser,
        url: str,
        criterion_id: str,
        check: Check,
        artifacts_dir: Path | None,
        storage_state: dict[str, Any] | None,
        before_each: BeforeEach | None,
        first: CheckResult,
        waits: _LimitWaits,
        stored: int | None = None,
    ) -> tuple[CheckResult, dict[str, Any] | None, CheckResult | None]:
        """Run a failed check once more, from a reset app. Passing now makes it flaky, not failed. ``first`` may have failed
        twice already (``_settle_held``).

        Answers the result, the signed-in state the checks after this one start from, and the last replay it made: the
        result may be ``first``, also when the app stopped that one.

        The app can stop this second replay: a 429, or the session ended (#295). Seen on a real app: two checks
        failed, their second replay was answered 429, that result replaced the failure, and both were shown as
        "could not be checked". The second replay then gets what a stopped first replay gets, once: the wait the
        app asked for when it fits (``_replay_limited``), or a new sign-in (``_replay_signed_out``), and a third
        replay. That is the most: first, second, third. The third decides as a second does: passed is flaky,
        failed is failed. When the app stops that one too, or the wait does not fit, or no sign-in is made,
        ``first`` is the result: the check ran and failed once, so it is failed, and ``second_replay_stopped``
        says the replay that tells flaky from failed could not be made, and why. Its screenshot and trace are
        the first replay's: a later replay writes the same files, so they are set aside and put back.

        Two replays can fail for different reasons (#353). Seen on a real app: the first failed an expectation
        with every request answered; in the second the dev server stalled and a click timed out, and that
        replaced the first, so the coding agent was sent the stall and repaired something else. The result is
        the replay that got further (``CheckResult.stands_over``), whichever came first, and the later one when they
        got as far. The other is quoted beside it (``CheckResult.beside``). Both failed, so the check failed.

        A pass proves nothing when other checks changed the data ``first`` failed on (#366): a list page crashed while
        nothing was stored, a later check added a row, and the page passed on that row. ``stored`` is what ``_stored`` was
        after ``first``, for one that waited for the others. Where nothing put the data back and they stored something,
        ``first`` is the result. What ``first`` itself stored does not count: a right app that was slow once would fail.
        """
        if self.pause > 0:
            await asyncio.sleep(self.pause)
        if await self._put_data_back(before_each, check):
            return first, storage_state, None  # the app could not be reset, so a second replay would prove nothing
        rests_on_others = self.data_stays and check.data is None and stored is not None and self._stored > stored
        aside = _set_aside(first)
        mine: set[str] = set()  # the evidence files the result owns; the first replay's are put back for the others
        try:
            last = await self._run_one(browser, url, criterion_id, check, artifacts_dir, storage_state)
            last.duration_seconds += first.duration_seconds
            last.held = first.held
            if last.signed_out:
                last, storage_state = await self._replay_signed_out(
                    browser, url, criterion_id, check, artifacts_dir, storage_state, before_each, last
                )
            elif last.limited:
                last = await self._replay_limited(browser, url, criterion_id, check, artifacts_dir, storage_state, before_each, last, waits)
            if last.limited:
                first.second_replay_stopped = "" if first.failed_twice else last.stopped_how()
                first.duration_seconds = last.duration_seconds
                return first, storage_state, last
            first.wrote = last.wrote = first.wrote or last.wrote  # whichever of the two is the result
            if last.passed and rests_on_others:
                first.duration_seconds = last.duration_seconds
                first.not_counted()
                return first, storage_state, last
            mine = {name for name in (last.screenshot, last.trace) if name}
            if last.passed:
                last.flaky, last.flaky_how = True, "failed twice and then passed" if first.failed_twice else ""
                last.first_failure = first.summary()
                last.trace = last.trace or first.trace  # the trace of the replay that failed
            elif first.stands_over(last):
                mine = set()
                first.duration_seconds = last.duration_seconds
                first.beside(last)
                return first, storage_state, last
            else:
                if not first.left_data and first.failed_on() == last.failed_on():
                    last.left_data = ""  # it failed so before it had added anything itself: that is not why (#537)
                last.beside(first)
                if first.other_replay and not first.other_stalled:
                    last.quote(first.other_replay)  # what the replay before that one had said
            return last, storage_state, last
        finally:
            _put_back(aside, mine)

    async def _replay_limited(
        self,
        browser: Browser,
        url: str,
        criterion_id: str,
        check: Check,
        artifacts_dir: Path | None,
        storage_state: dict[str, Any] | None,
        before_each: BeforeEach | None,
        first: CheckResult,
        waits: _LimitWaits,
    ) -> CheckResult:
        """Replay a check the app's rate limit stopped once more, alone, after the wait the app asked for (#283).

        Seen on a real app: 25 signed-in checks made its API answer ``GET /auth/me`` with 429, the front end
        took that for signed out, and every check after that ended on the sign-in page and was blamed on the
        change. The wait is the app's ``Retry-After`` (``RATE_LIMIT_WAIT_DEFAULT`` when it gave none), whole or
        not at all (#293): when it is longer than one check waits (``[checks] rate_limit_wait``) or than the
        replay has left (``waits``), ``first`` stands and says so, with no wait and no second replay. Seen on
        the same app: it asked for 44 s, the wait was cut at 30 s, and the second replay was limited too.

        The second replay is the result. Passed: the check is proven, and not flaky (what stopped its first
        replay was the app's rate limit, not the behaviour it checks). Limited again: it could not be checked.
        Failed with no 429: an ordinary failure, which has had its second replay.

        ``_replay`` calls it too, for the second replay of a check that failed (#295): ``first`` is then that
        second replay, and the caller decides what a result that is still limited means.
        """
        left = waits.left
        waits.met(first.retry_after)  # the checks after this one, and the run's later replays, are paced (#302)
        wait = waits.take(first.retry_after)
        if wait is None:
            first.wait_refused = first.retry_after if first.retry_after > 0 else RATE_LIMIT_WAIT_DEFAULT
            first.wait_limit, first.wait_left = waits.limit, left
            return first
        await self._wait_on_limit(max(wait, self.pause))
        if await self._put_data_back(before_each, check):
            return first
        second = await self._run_one(browser, url, criterion_id, check, artifacts_dir, storage_state)
        second.duration_seconds += first.duration_seconds + wait
        second.waited = wait
        second.held = first.held
        second.first_failure = first.limit_reason()
        second.retry_after = max(second.retry_after, first.retry_after) if second.limited else second.retry_after
        second.trace = second.trace or first.trace
        return second

    async def _replay_signed_out(
        self,
        browser: Browser,
        url: str,
        criterion_id: str,
        check: Check,
        artifacts_dir: Path | None,
        storage_state: dict[str, Any] | None,
        before_each: BeforeEach | None,
        first: CheckResult,
    ) -> tuple[CheckResult, dict[str, Any] | None]:
        """Replay a check that ended on the sign-in page once more, alone, after a new sign-in (#290).

        Seen on a real app: it ended the session in the middle of a replay, the next check ended on the sign-in
        page, and its author was told the search field it names is not there. Answers the result and the
        signed-in state the checks after this one start from.

        ``sign_in_again`` decides whether a new sign-in is made (it keeps count, and stops after one that
        failed). With none, ``first`` stands: signed out, and so "could not be checked". Otherwise the second
        replay is the result. Passed: the check is proven, and not flaky. Signed out again, or stopped by the
        app's rate limit: it could not be checked. Failed another way: an ordinary failure, which has had its
        second replay. The check is not replayed again after that, whatever it ends on.

        ``_replay`` calls it too, for the second replay of a check that failed (#295): ``first`` is then that
        second replay, and the caller decides what a result that is still signed out means.
        """
        if self.sign_in_again is None or storage_state is None:
            return first, storage_state
        try:
            fresh = await self.sign_in_again(storage_state)
        except Exception as exc:  # noqa: BLE001 - only its kind is kept: a sign-in's own words can hold what it typed
            logger.debug("Signing in again failed: %s", type(exc).__name__)
            fresh = None
        if fresh is None:
            return first, storage_state
        if self.pause > 0:
            await asyncio.sleep(self.pause)
        if await self._put_data_back(before_each, check):
            return first, fresh
        second = await self._run_one(browser, url, criterion_id, check, artifacts_dir, fresh)
        second.duration_seconds += first.duration_seconds
        second.waited = first.waited
        second.held = first.held
        second.signed_in_again = True
        second.first_failure = first.limit_reason()
        second.trace = second.trace or first.trace
        return second, fresh

    async def sign_in(
        self,
        base_url: str,
        path: str,
        flow: Check,
        screenshot: Path | None = None,
        timeout_scale: float = 1.0,
        quiet_first: bool = False,
        first_load: float = 0.0,
    ) -> dict[str, Any]:
        """Run the login flow once and return the signed-in browser state.

        The state (cookies, local storage) is kept in memory and handed to each
        check's fresh context; it is never written to disk. Raises
        :class:`SignInError` with the failure report when the flow's
        expectations do not hold.

        ``timeout_scale`` stretches every wait, and ``quiet_first`` waits for the page to go quiet before the
        first step (at most ``SIGN_IN_QUIET_SECONDS``): for a sign-in that is tried again (#286).
        ``first_load`` is how long, in seconds, the pages of the sign-in may take together to load and show
        what a step is about, on a dev server that has not compiled them yet (`_first_page`, #337).

        A page that gives no sign of life before a step did anything on it is opened once more: nothing was typed or sent, and a
        computer short of memory does that to a right page (#629).
        """
        how = (base_url, path, flow, screenshot, timeout_scale, quiet_first, first_load)
        try:
            return await self._sign_in_once(*how)
        except SignInError as exc:
            if not exc.page_silent:
                raise
        try:
            return await self._sign_in_once(*how)
        except SignInError as exc:
            if not exc.page_silent:
                raise
            raise SignInError(f"the sign-in page was opened twice and did not answer: {exc.page_silent}", exc.page_silent) from None

    async def _sign_in_once(
        self, base_url: str, path: str, flow: Check, screenshot: Path | None, timeout_scale: float, quiet_first: bool, first_load: float
    ) -> dict[str, Any]:
        """One try of :meth:`sign_in`, in a browser of its own."""
        allow_secret_names(flow.secrets())  # the sign-in steps come from contexer.toml, which the person wrote

        async with chromium(self.headless) as browser:
            context = await browser.new_context(viewport={"width": 1280, "height": 800}, ignore_https_errors=True)
            try:
                # A copy with more patience: the checks that follow wait as they always did.
                patient = copy.copy(self)
                patient.expect_timeout = max(self.expect_timeout, SIGN_IN_EXPECT_SECONDS)
                patient.navigation_timeout = max(patient.navigation_timeout * timeout_scale, first_load)
                patient.action_timeout *= timeout_scale
                patient.expect_timeout *= timeout_scale
                patient.first_text_timeout *= timeout_scale
                patient.cold, patient.signs_in = first_load > 0, True
                patient.sign_in_doubt = self.sign_in_doubt = ""
                result, page = await patient._exercise_until_stuck(
                    context, urljoin(base_url, path), "sign-in", flow, stay_on_app=False, quiet_first=quiet_first, first_load=first_load
                )
                if not result.passed:
                    problem = [result.summary()]
                    if page is not None:
                        problem.append(f"the browser ended on {without_credentials(page.url)}")
                        with masking(self.secrets), masking(credential_values(base_url)), masking(_typed_values(flow)):
                            alerts = masked_first(await _alert_text(page))[:200]
                        if alerts:
                            problem.append(f'the page says "{alerts}"')
                        if screenshot is not None:
                            try:
                                screenshot.parent.mkdir(parents=True, exist_ok=True)
                                await page.screenshot(path=str(screenshot), type="jpeg", quality=70, timeout=5000)
                            except Exception as exc:
                                logger.debug("Sign-in screenshot skipped: %s", exc)
                    with masking(self.secrets), masking(credential_values(base_url)), masking(_typed_values(flow)):
                        raise SignInError(_without_queries(masked_first("; ".join(problem))), patient._silent_at_first)
                self.sign_in_doubt = patient.sign_in_doubt
                # Where the app put the person it just signed in: the page checks are drafted from.
                self.signed_in_url = page.url if page is not None else ""
                return cast(dict[str, Any], await context.storage_state())
            finally:
                await close_browser(context)  # bounded: a cancelled check must not wait on its page forever

    async def _run_one(
        self,
        browser: Browser,
        url: str,
        criterion_id: str,
        check: Check,
        artifacts_dir: Path | None,
        storage_state: dict[str, Any] | None = None,
        at_once: Callable[[CheckResult], bool] | None = None,
    ) -> CheckResult:
        """One replay of ``check`` in a browser context of its own. ``at_once``: whether the check is replayed again right after a result.

        Where the app may keep what the check adds, that has names of its own in each replay (``ownnames.py``, #585)."""
        names: dict[str, str] = {}
        if (self.app_stores or self.data_stays) and self.names_anew:
            stubs = " ".join([*(route.fixture.body.decode("utf-8", "replace") for route in self.routes), *self.seeded_tags])
            check, names = own_names(check, self._beside, stubs=stubs, taken=self._tags)
            self._tags.update(names.values())
        again = (lambda result: at_once(put_back(result, names))) if at_once is not None else None
        return put_back(await self._run_as_named(browser, url, criterion_id, check, artifacts_dir, storage_state, again), names)

    async def _run_as_named(
        self,
        browser: Browser,
        url: str,
        criterion_id: str,
        check: Check,
        artifacts_dir: Path | None,
        storage_state: dict[str, Any] | None,
        at_once: Callable[[CheckResult], bool] | None,
    ) -> CheckResult:
        if check.login is True and storage_state is None:
            return CheckResult(
                criterion_id=criterion_id,
                passed=False,
                failed_step="sign-in (this check needs a signed-in user, but contexer.toml has no [auth] section)",
            )
        signed_in = storage_state is not None and check.login is not False
        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            ignore_https_errors=True,
            storage_state=cast(Any, storage_state) if signed_in else None,
        )
        sent: list[bool] = []  # of every page the check opens, also of one that stops answering; a stub stores nothing
        pages: list[Page] = []
        looked_at = False

        def note(request: Request) -> None:
            stubbed = any(route.matches(request.url, url) for route in self.routes)
            sent.append(may_store(request.method, request.url, request.resource_type, request.post_data_buffer) and not stubbed)

        context.on("page", lambda page: pages.append(page))
        context.on("request", lambda request: None if looked_at else note(request))
        # `on_judged` holds back what the page would store while it is looked at (look/measure.py), and that never ends.
        context.on("requestfinished", lambda request: note(request) if looked_at else None)
        await context.add_init_script(_PENDING_TIMERS_SCRIPT)
        await context.add_init_script(NOTES_WHAT_COMES)
        # A trace keeps what each step typed, every input's value in its snapshots, and the requests with their
        # headers and bodies: a signed-in check's session cookie, and a ${NAME} value a check types to sign in
        # by its own steps. CI uploads the run folder. Only an explicit --trace on records those checks. The same
        # for an address with a password in it: each request carries it.
        nothing_secret = not signed_in and not check.secrets() and not has_credentials(url)
        tracing = self.trace != "off" and artifacts_dir is not None and (nothing_secret or self.trace == "on")
        try:
            if tracing:
                await context.tracing.start(screenshots=True, snapshots=True)
            result, page = await self._exercise_until_stuck(
                context, url, criterion_id, check, signed_in=signed_in, artifacts_dir=artifacts_dir, tracing=tracing
            )
            if result.passed and page is not None and (awaited := self._awaited.get(page)) is not None:
                # Beside the finished result: a page that stops answering now is no failure of the check.
                with masking(self.secrets), masking(credential_values(url)), masking(_filled_in(check)):
                    out_of_sight = await sight.measured(page, awaited, partial(_seen_as, page))
                result = result.model_copy(update={"out_of_sight": out_of_sight})
            if page is not None and at_once is not None and at_once(result):
                await self._until_answered(page, url)
            unknown = self.data_stays and bool(pages) and not any(sent) and not await self._all_told(context)
            if self.on_judged is not None and result.passed and page is not None and not _left_app(page.url, url):
                looked_at = True
                await self._show_judged(self.on_judged, url, criterion_id, check, page, artifacts_dir)
        finally:
            await close_browser(context)  # bounded: a cancelled check must not wait on its page forever
        # Read once the context is closed: until then a page can send something.
        own = [may_store(request_parts(step.value or "")[0]) for step in check.steps[: result.got_to] if step.action == "request"]
        result.wrote = unknown or any(sent) or any(own)
        self._stored += result.wrote
        self._say_what_was_left(criterion_id, check, result)
        return result

    def _say_what_was_left(self, criterion_id: str, check: Check, result: CheckResult) -> None:
        """Say beside a failure that data can explain what the replays before it may have left, and keep what this one may have (#537)."""
        if not self.data_stays:
            return
        named = f"{self.contract_id}/{criterion_id}"
        if check.data is None and can_be_why(result):
            result.left_data = self.left_in_app.before(named)
        if result.wrote:
            self.left_in_app.checks.add(named)

    async def _all_told(self, context: BrowserContext) -> bool:
        """Whether every request the pages of ``context`` sent so far has been told of; False when one gives no answer in time.

        The browser tells of a request from the page's own thread, so a page that sent a save and is busy since has stored a
        row nobody was told of. What was sent before is told before the answer to a question. No page is left when it was
        closed for giving no answer; a check that opened none is not asked about. An error is an answer: the page was just left.
        """
        # Beside the wait for them: a call of Playwright that is cancelled waits for the page once more.
        asked = [asyncio.ensure_future(page.evaluate("1")) for page in context.pages]
        for one in asked:
            one.add_done_callback(lambda task: task.cancelled() or task.exception())
        return bool(asked) and not (await asyncio.wait(asked, timeout=self.action_timeout))[1]

    async def _show_judged(self, on_judged: Judged, url: str, criterion_id: str, check: Check, page: Page, artifacts_dir: Path | None) -> None:
        """Give ``on_judged`` the page, for :data:`JUDGED_SECONDS` at most. What goes wrong in it is logged and dropped.

        It runs beside the wait for it: a Playwright call that is cancelled waits for the driver once more.
        """

        async def look() -> None:
            with masking(self.secrets), masking(credential_values(url)), masking(_filled_in(check)):
                await on_judged(criterion_id, check, page, artifacts_dir)

        looking = asyncio.ensure_future(look())
        looking.add_done_callback(lambda task: task.cancelled() or task.exception())
        try:
            done, _ = await asyncio.wait({looking}, timeout=JUDGED_SECONDS)
        finally:
            looking.cancel()  # nothing to a task that ended
        failed = looking.exception() if done and not looking.cancelled() else None
        if failed is not None or not done:
            logger.debug("The page of %s was not looked at: %s", criterion_id, type(failed).__name__ if failed else "it took too long")

    def masker(self, url: str = "") -> Callable[[str], str]:
        """What masks a result: ``secrets``, the password in the app's address ``url``, the keys and tokens in the environment, and key-shaped text."""
        from contexer.crew.transcript import Masker  # the masker is a helper used from below (decision 0004)

        return Masker([*self.secrets, *credential_values(url)]).text

    async def _capture_evidence(
        self,
        context: BrowserContext,
        page: Page | None,
        result: CheckResult,
        artifacts_dir: Path,
        tracing: bool,
    ) -> None:
        stem = _file_stem(result.criterion_id)
        if page is not None:
            shot = artifacts_dir / f"{stem}.jpg"
            try:
                await page.screenshot(path=str(shot), type="jpeg", quality=70, timeout=5000)
                result.screenshot = str(shot)
            except Exception as exc:
                logger.debug("Screenshot for %s skipped: %s", result.criterion_id, exc)
        if tracing:
            keep = self.trace == "on" or not result.passed
            trace_path = artifacts_dir / f"{stem}.trace.zip"
            try:
                await context.tracing.stop(path=str(trace_path) if keep else None)
                if keep:
                    result.trace = str(trace_path)
            except Exception as exc:
                logger.debug("Trace for %s skipped: %s", result.criterion_id, exc)

    async def _exercise_until_stuck(
        self,
        context: BrowserContext,
        url: str,
        criterion_id: str,
        check: Check,
        artifacts_dir: Path | None = None,
        tracing: bool = False,
        **how: Any,
    ) -> tuple[CheckResult, Page | None]:
        """One replay and its evidence; a page that stops answering in it fails the check and is closed (#471).

        The evidence too: a page can start its loop when everything was seen, and nobody can use it then.
        """
        result, page = CheckResult(criterion_id=criterion_id, passed=False), None
        self._did_something, self._silent_at_first = False, ""
        try:
            async with answering(context):
                result, page = await self._exercise(context, url, criterion_id, check, **how)
                if artifacts_dir is not None:
                    await self._capture_evidence(context, page, result, artifacts_dir, tracing)
            return result, page
        except PageStuck as stuck:
            self._silent_at_first = "" if self._did_something else stuck.silent
            with masking(self.secrets), masking(credential_values(url)):
                return _stopped_answering(result, check, str(stuck)).masked(mask_here()), None

    async def _exercise(
        self,
        context: BrowserContext,
        url: str,
        criterion_id: str,
        check: Check,
        stay_on_app: bool = True,
        signed_in: bool | None = None,
        quiet_first: bool = False,
        first_load: float = 0.0,
    ) -> tuple[CheckResult, Page | None]:
        """One replay. What cuts a text of the page inside it masks it first, and nothing of that outlives it."""
        typed: list[str] = []  # expanded ${NAME} values, each from when it is typed
        with masking(self.secrets), masking(credential_values(url)), masking(typed):
            result, page = await self._steps_and_expectations(context, url, criterion_id, check, stay_on_app, signed_in, quiet_first, first_load, typed)
            if not result.passed and page is not None and (says := await page_says(page, check)):
                outcomes = [o.model_copy(update={"actual": o.actual + says[o.description].line()}) if not o.passed and o.description in says else o for o in result.outcomes]
                result = result.model_copy(update={"page_says": {at: other.shown for at, other in says.items()}, "outcomes": outcomes}).masked(mask_here())
            return result, page

    async def _steps_and_expectations(
        self,
        context: BrowserContext,
        url: str,
        criterion_id: str,
        check: Check,
        stay_on_app: bool,
        signed_in: bool | None,
        quiet_first: bool,
        first_load: float,
        secret_values: list[str],
    ) -> tuple[CheckResult, Page | None]:
        started = time.monotonic()
        page: Page | None = None
        opened = ""  # the page the check last opened itself
        acted = False  # whether a step has done something on that page since
        page_errors: list[str] = []
        console_errors: list[str] = []
        network_errors: list[str] = []  # requests to the app that count, as "GET /api/boom 500"
        dialogs: list[str] = []
        armed: list[str] = []  # how to answer the next dialogs, in order
        stubbed: list[str] = []  # the routes that answered a request of this check from a fixture
        left_unanswered: list[str] = []  # what the steps made the page send, with no answer when the check went on
        not_done = ""  # why the page was not done when the check judged that something is not on it
        acted_at: list[float] = []  # when the steps acted on the page as it is open now
        hidden = mask_here()  # for the page's events (a request, a dialog), which run outside this context
        limits = RateLimits(mask=hidden)  # the requests the app's own server answered 429
        # What the app's server did not answer in time, and what the check sent it (#353): evidence, never a failure.
        asked = RequestLog(url, self.network_errors, slow_after=self.action_timeout, unanswered_after=self.expect_timeout, mask=hidden)
        got_to = 0  # how far the check got (CheckResult.got_to)
        last_press = max((n for n, step in enumerate(check.steps, 1) if step.action in ("click", "press")), default=0)
        pressed_at: float | None = None  # when that was made, and when the step after it began
        went_on_at = math.inf
        looked_for: dict[str, str] = {}  # what the step that failed names: the page is cut around it (#376)

        def finish(
            passed: bool,
            outcomes: list[ExpectationOutcome] | None = None,
            failed_step: str | None = None,
            ui_at_failure: str | None = None,
            blocked: bool | None = None,
            missing: tuple[str, str] = ("", ""),
            several: str = "",
            not_told: bool = False,
            refused_item: str = "",
        ) -> CheckResult:
            moved = ("", "") if passed or page is None or acted else _redirect(opened, page.url, url, check, signed_in)
            if limits.requests:
                moved = (moved[0], "")  # the app's rate limit moved it: nothing here says how the check signs in
            # A signed-in check that failed on the sign-in page, with no 429 to explain it: the app ended the
            # session. What the page has is the sign-in form, so nothing of it is offered as a near match (#290).
            out = ""
            if not passed and page is not None and signed_in and not limits.requests:
                out = on_sign_in_page(page.url, url, self.sign_in_page, check, signed_in_url=self.signed_in_url)
            stuck = ui_at_failure is not None if blocked is None else blocked
            if out:
                moved, missing, ui_at_failure, several = ("", ""), ("", ""), None, ""  # each would describe the sign-in page
            result = CheckResult(
                criterion_id=criterion_id,
                passed=passed,
                outcomes=outcomes or [],
                failed_step=failed_step,
                blocked=stuck,
                ui_at_failure=ui_at_failure or "",
                looked_for=looked_for if ui_at_failure else {},
                several=several,
                redirect=moved[0],
                redirect_advice=moved[1],
                missing_target=missing[0],
                near=missing[1],
                not_told=not_told and not out,
                refused_item="" if out else refused_item,
                page_errors=list(page_errors),
                console_errors=list(console_errors),
                network_errors=list(network_errors),
                dialogs=list(dialogs),
                uploads=list(self._uploads.get(page, [])) if page is not None else [],
                ambiguous=list(self._ambiguous.get(page, [])) if page is not None else [],
                used_instead=list(self._instead.get(page, [])) if page is not None else [],
                two_names=list(self._two_names.get(page, [])) if page is not None else [],
                stubbed=list(stubbed),
                left_unanswered=list(left_unanswered),
                not_done=not_done,
                rate_limited=list(limits.requests),
                retry_after=limits.retry_after,
                signed_out=out,
                got_to=got_to,
                server_trouble=asked.trouble(),
                writes=asked.writes(),
                press_sent=asked.writes(pressed_at, went_on_at) if pressed_at is not None else [],
                unanswered=asked.unanswered(),
                duration_seconds=time.monotonic() - started,
            ).masked(hidden)
            result = with_places_cut(result)  # this and what follows is cut once a secret in it is masked
            result = result.model_copy(update={"two_names": cut_names(result.two_names)})
            return with_page_cut(result, UI_SNAPSHOT_MAX_CHARS) if result.ui_at_failure else result

        for n, step in enumerate(check.steps, 1):
            if step.action == "upload":
                # Asked before a variable is read or the page is opened: a check that names a file it may not
                # send does nothing at all.
                try:
                    upload_file(self.project_root, step.value or "")
                except UploadRefused as exc:
                    return finish(False, failed_step=f"step {n} '{step.describe()}' ({exc})", blocked=True), None
        refused = [name for name in check.secrets() if not secret_allowed(name)]
        if refused:
            return finish(
                False,
                failed_step=f"${{{refused[0]}}} may not be used in a check: only {TEST_SECRET_PREFIX}* and the names in "
                "[auth] of contexer.toml are read from the environment",
            ), None
        from contexer.config.project import for_a_sign_in  # a name [auth] uses may be set only in the project's .env

        known = for_a_sign_in()
        missing = [name for name in check.secrets() if name not in known]
        if missing:
            return finish(False, failed_step=f"secret(s) not set: {', '.join(missing)} (set them in the environment or .env)"), None
        secret_values.extend(known[name] for name in check.secrets())

        try:
            if self.routes:
                # Before the first page: no request of this context goes out that a route names.
                from contexer.verification.routes import install_routes  # it reads config/, which reads checks.py

                await install_routes(context, self.routes, url, stubbed)
            page = await context.new_page()
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("console", lambda msg: record_console_error(msg, console_errors))
            # The app's own origin is where the check starts: the address the app is served at for this run.
            watch_requests(page, url, self.network_errors, network_errors)
            watch_rate_limits(page, url, limits)
            under_way = _UnderWay(page) if first_load else None
            watch_answers(page, asked)
            open_requests = Unanswered(page, clock=lambda: time.monotonic())
            self._asked[page], self._unanswered[page] = asked, open_requests
            told = None if stay_on_app else AnswerTo(page)  # a sign-in: whether the step that sends it has its answer (#359)
            sends = 0 if stay_on_app else _sends(check, self.secrets)
            held: list[bool] = []  # which expectations held before that step
            there = True  # whether what the later steps act on was there before it: then they say nothing of the answer either

            async def answer(dialog: Any) -> None:
                # A confirm, alert or prompt. A step of the check may have said how to answer the next one;
                # otherwise it is dismissed, which is what a browser left alone does, and the result says so.
                # "Leave this page?" is the browser's own question about a `goto` the check asked for: it leaves.
                how = armed.pop(0) if armed else "accept" if dialog.type == "beforeunload" else None
                shown = f'{dialog.type} "{hidden(dialog.message)[:200]}"'
                try:
                    if how == "accept":
                        await dialog.accept()
                    else:
                        await dialog.dismiss()
                except Exception:  # the page closed it first
                    pass
                dialogs.append(f"{shown} ({'accepted' if how == 'accept' else 'dismissed' if how else UNANSWERED_DIALOG})")

            page.on("dialog", answer)

            try:
                await page.goto(url, wait_until="load", timeout=self.navigation_timeout * 1000)
            except Exception as exc:
                return finish(False, failed_step=f"navigation to {without_credentials(url)} ({_short(exc)})"), page
            if quiet_first:
                await _quiet(page, SIGN_IN_QUIET_SECONDS)

            # What a `changed` compares with is read right before the first step that does something. When none does, what
            # changes does so by itself, and it is read once the last `goto` has opened its page.
            firsts: dict[int, _First] = {}
            acting = [n for n, step in enumerate(check.steps, 1) if step.action not in ("goto", "wait", *DIALOG_ACTIONS)]
            first_at = acting[0] if acting else 1 + max((n for n, step in enumerate(check.steps, 1) if step.action == "goto"), default=0)
            compared = {i: exp for i, exp in enumerate(check.expect) if exp.changed is not None and exp.kind in _COMPARATOR_KINDS}

            def asked_for() -> str:
                return urljoin(url, opened)

            # A `goto` leaves the first page, and the app may go back there: read once, without waiting.
            home, at_home = page.url, dict[int, str | None]()
            if any(step.action == "goto" for step in check.steps[: first_at - 1]):
                for i, exp in compared.items():
                    with contextlib.suppress(Exception):  # that the address or the title is another one now is certain
                        at_home[i] = await self._read_or_none(page, exp, 0.0) if exp.target is not None else None

            self._items[page] = _items_of(check)
            self._names[page] = [_Named(exp.target) for exp in check.expect if exp.target is not None and _expects_gone(exp)]
            answers = sight.last_press(check) if stay_on_app else 0  # a sign-in ends on another page
            given_up: set[Any] = set()  # the requests no field waits for any more, and their addresses
            did, again = "the opening of the page", 0  # what may have opened a page, and the step that is tried once more
            todo = deque(enumerate(check.steps, 1))
            while todo:
                n, step = todo.popleft()
                got_to = n
                if step.action in DIALOG_ACTIONS:
                    armed.append(DIALOG_ACTIONS[step.action])
                    continue
                if step.action in _SETS_A_FIELD and not _sets_it_again(check, n):
                    pressed = n == 1 or check.steps[n - 2].action not in _SETS_A_FIELD
                    late = await self._let_it_set_fields(page, open_requests, acted_at, given_up, pressed)
                else:
                    late = await self._page_is_here(page, open_requests)
                began = time.monotonic()
                if late and step.action != "goto":
                    return finish(False, failed_step=f"{did} ({late})"), page
                elsewhere = _left_app(page.url, url) if stay_on_app else ""
                if elsewhere:
                    # An earlier step (a link, a redirect) took the page to another site. Nothing is typed or
                    # clicked there: a check proves the app it was started on. The sign-in from contexer.toml
                    # is the person's own and may pass through a login page elsewhere.
                    return finish(False, failed_step=f"step {n} '{step.describe()}' (the page left the app for {elsewhere}; a check stays on the app under test)"), page
                left = first_load - (time.monotonic() - started)  # one deadline for every step: each can open a new route
                if under_way is not None and left <= 0:
                    self.cold = False  # nothing waits for a page after the step any more, so the step does
                elif under_way is not None and step.target is not None:
                    await _first_page(page, step.target, left, under_way)
                if step.action in ("goto", "request") and acted_at:
                    left_unanswered += await self._let_it_save(page, open_requests, acted_at)
                    acted_at = []
                if last_press < n and step.action != "wait" and pressed_at is not None and math.isinf(went_on_at):
                    went_on_at = time.monotonic()
                known = dict(firsts)
                came = (n not in acting and n != first_at) or await self._first_texts(page, compared, step.target, asked_for, firsts)
                if step.action not in ("goto", "request", "wait"):
                    acted_at.append(time.monotonic())
                if n == answers and (awaited := sight.awaited(check, n, open_requests)) is not None and await sight.may_look(page):
                    self._awaited[page] = awaited

                def leaves(began: float = began) -> bool:  # another page is on its way, or came while the step looked
                    return open_requests.coming() is not None or open_requests.came_at >= began

                async def read_again(known: dict[int, _First] = known) -> None:  # the page went on while the step waited
                    firsts.clear()
                    firsts.update(known)
                    await self._first_texts(page, compared, None, asked_for, firsts, at_once=True)

                if self.before_step is not None:
                    with contextlib.suppress(Exception):  # a look, which is no part of the check
                        await asyncio.wait_for(self.before_step(n, page), _BEFORE_STEP_SECONDS)
                if told is not None and n == sends:
                    before = [replace(firsts.get(i, _First()), at_home=(at_home.get(i), home)) for i in range(len(check.expect))]
                    held = [(await self._probe(page, exp, was))[0] for exp, was in zip(check.expect, before, strict=True) if exp.kind != "no_errors"]
                    later = [Expectation(kind="visible", target=s.target) for s in check.steps[n:] if s.target is not None]
                    there = all([(await self._probe(page, exp, _First()))[0] for exp in later])
                    from contexer.browser.tools import credential_secrets  # it imports this module

                    told.begin(_has_one_of(credential_secrets(check)))
                self._begun[page] = False
                self._did_something |= step.target is None and step.action != "wait"  # the others: `_acts`
                twice = self.twice if self.twice is not None and self.twice.at == n else None
                if twice is not None:
                    await twice.begin(page, url)
                self._double[page] = twice is not None and not twice.once
                if n == last_press:
                    pressed_at = time.monotonic()
                try:
                    try:
                        await self.perform(page, step, url, came=came, leaves=leaves, before_instead=read_again)
                    finally:
                        if twice is not None:
                            twice.release()
                    if twice is not None:
                        await self._let_it_save(page, open_requests, acted_at[-1:])
                        await twice.read()
                    opened, acted = (step.value or "", False) if step.action == "goto" else (opened, True)
                    did = did if step.action in ("wait", "request") else f"step {n} '{step.describe()}'"
                except Exception as exc:
                    made = _was_made(step.action, exc, self._begun[page]) if leaves() and again != n and step.target is not None else None
                    if made is not None:
                        # A page that is on its way, or just came, used up the step's time (#482). What was made is done.
                        # What was not is tried on that page, from the top: it may be one of another site. A box that was
                        # clicked is read there too, and gets no second click.
                        if made:
                            acted, did = True, f"step {n} '{step.describe()}'"
                        if not made or step.action in ("check", "uncheck"):
                            self._clicked[page] = made
                            again = n
                            todo.appendleft((n, step))
                        continue
                    failed = f"step {n} '{step.describe()}' ({_short(exc)})"
                    if step.target is None:
                        return finish(False, failed_step=failed), page
                    looked_for = names_in(step.target)
                    if isinstance(exc, UploadRefused):  # the file changed since the check started; nothing was sent
                        return finish(False, failed_step=failed, blocked=True), page
                    ui = await capture_ui_snapshot(page, None)
                    if isinstance(exc, NoFileInput):
                        return finish(False, failed_step=failed, ui_at_failure=ui), page
                    if isinstance(exc, ScopeNotOne):
                        # The element the target is `within` is missing, or is several: the step did nothing.
                        # A missing one is compared with what the page has; of several, the check says which.
                        within = step.target.within
                        if within is not None and within.under:  # the reason is said, and the step is not drafted again
                            # Several fitted the check: what a second look finds there now does not say which was meant.
                            doubt = not exc.missing or await _not_told(page, step.target)
                            return finish(False, failed_step=failed, ui_at_failure=ui, missing=("", str(exc)), not_told=doubt, refused_item=within.describe()), page
                        absent = (within.describe(), await describe_missing(page, within)) if exc.missing and within else ("", "")
                        several = "" if exc.missing else await _several(page, step.target)
                        return finish(False, failed_step=failed, ui_at_failure=ui, missing=absent, several=several), page
                    target = exc.control if isinstance(exc, InsteadNotDone) else await _found(page, step.target)
                    if not await _any_visible(target, await target.count()):
                        # The target is not on the page: either the feature is
                        # missing or the check named it differently. Inconclusive.
                        # What it has instead, found in code: the closest elements by role and by name (#257).
                        doubt = step.target.within is not None and step.target.within.role == ITEM and await _not_told(page, step.target)
                        return finish(False, failed_step=failed, ui_at_failure=ui, missing=await _missing(page, step.target), not_told=doubt), page
                    # The target was there and the action did not take effect
                    # (state did not change, element disabled or covered): that
                    # is observed behaviour, not a lookup problem.
                    actual = await _describe_failed_action(target, step, exc)
                    outcome = ExpectationOutcome(
                        description=f"step {n} '{step.describe()}' takes effect", passed=False, actual=actual
                    )
                    return finish(False, [outcome], ui_at_failure=ui, blocked=False), page
                if under_way is not None and self.cold and step.action in ("click", "press"):
                    # The page that was left says nothing about the answer, and a step taken on it can cancel it.
                    if not await _opened(page, first_load - (time.monotonic() - started), under_way):
                        late = f"step {n} '{step.describe()}' (the page it opens did not come within the {first_load:g} s a first sign-in has)"
                        return finish(False, failed_step=late), page

            got_to = len(check.steps) + 1
            if not firsts:
                await self._first_texts(page, compared, None, asked_for, firsts)
            await page.wait_for_timeout(self.settle_ms)
            if late := await self._page_is_here(page, open_requests):
                return finish(False, failed_step=f"{did} ({late})"), page
            # What held before that step says nothing of the answer. A later step that acted on what was not there says that it came.
            if told is not None and sends and there and (any(held) or not held):
                told.sent()
                silent = await self._let_it_answer(page, told, open_requests, max(time.monotonic() + self.expect_timeout, started + first_load))
                self.sign_in_doubt = CANNOT_TELL if all(held) else ""
                if silent and all(held):
                    return finish(False, failed_step=f"{did} ({silent}; {CANNOT_TELL})"), page
                if late := await self._page_is_here(page, open_requests):
                    return finish(False, failed_step=f"{did} ({late})"), page
            if armed:
                # The check said a dialog would open and none did: the app never asked.
                never = ExpectationOutcome(
                    description=f"a dialog opens for the check to {armed[0]}", passed=False, actual="no dialog opened"
                )
                return finish(False, [never]), page

            # Behavioural expectations first (they poll); error accounting last
            # so exceptions thrown asynchronously by the interaction are counted.
            outcomes: dict[int, ExpectationOutcome] = {}
            typed = [step.value for step in check.steps if step.action == "fill" and step.value]  # as written: ${NAME} stays a name

            ends = time.monotonic() + self.navigation_timeout

            def coming(looked_at: float) -> bool:
                # A page that a step opens a moment later: what is expected has its time once that page is here (#482). A look
                # that began before it was here says nothing of it, and on a busy computer one look can take all of that time.
                now = time.monotonic()
                if now < ends and open_requests.came_since(min(looked_at, now - self.expect_timeout)):
                    return True
                # Seen on a Next.js app: its sign-in route and the page after it are compiled once the form is sent.
                return under_way is not None and time.monotonic() - started < first_load and under_way.compiling(_STEADY)

            if firsts:
                await _quiet(page, self.first_text_timeout)  # a page the steps opened has its data to fetch too

            async def judge(i: int, exp: Expectation) -> None:
                before = replace(firsts.get(i, _First()), at_home=(at_home.get(i), home))
                outcomes[i] = await self._evaluate(page, exp, before, typed, coming, _controls_with_the_word(exp, check.expect))
                for target in (exp.target, exp.before):
                    if outcomes[i].passed and target is not None and exp.kind != "hidden":
                        await self._note_names(page, names_of_all(_found(page, target)))

            # What must be there first: a message may go away. What a blank page satisfies only when the page is done.
            blank = {i: exp for i, exp in enumerate(check.expect) if exp.holds_on_a_blank_page()}
            for i, exp in enumerate(check.expect):
                if exp.kind != "no_errors" and i not in blank:
                    await judge(i, exp)
            if blank:
                not_done = await self._until_drawn(page, open_requests)
                for i, exp in blank.items():
                    await judge(i, exp)
            if any(exp.kind == "no_errors" for exp in check.expect):
                await self._wait_for_quiet(page)
            for i, exp in blank.items():
                if outcomes[i].passed:
                    await judge(i, exp)  # once more, now that all the others were judged
            for i, exp in enumerate(check.expect):
                if exp.kind == "no_errors":
                    errors = page_errors + network_errors + console_errors
                    outcomes[i] = ExpectationOutcome(
                        description=exp.describe(),
                        passed=not errors,
                        actual="; ".join(errors[:3]) if errors else "no errors",
                    )

            got_to = len(check.steps) + 2
            ordered = [outcomes[i] for i in range(len(check.expect))]
            missing, several = await _first_missing(page, check, ordered), await _first_several(page, check, ordered)
            return finish(all(o.passed for o in ordered), ordered, missing=missing, several=several), page
        except Exception as exc:
            logger.debug("Check %s aborted: %s", criterion_id, _short(exc))
            return finish(False, failed_step=f"check execution ({_short(exc)})"), page

    async def _page_is_here(self, page: Page, sent: Unanswered) -> str:
        """Wait for the page that is on its way in place of this one: it has the time of a ``goto`` (#482). Why it is not here.

        One that opens another as soon as it is here is not followed for longer than that either. One that comes in parts
        is here when all of it is, as for a ``goto``, and one that never comes to its end is used as it is when the time is up.
        """
        ends = time.monotonic() + self.navigation_timeout
        while (coming := sent.coming(mask_here())) is not None and time.monotonic() < ends and not page.is_closed():
            asked, at = coming
            if time.monotonic() - at >= self.navigation_timeout:
                return f"the page it opens did not come within {self.navigation_timeout:g} s: {asked} had no answer"
            await asyncio.sleep(0.05)
        while sent.in_parts and time.monotonic() < min(ends, sent.came_at + self.navigation_timeout) and not page.is_closed():
            await asyncio.sleep(0.05)
        return ""

    async def _let_it_set_fields(self, page: Page, sent: Unanswered, acted_at: Sequence[float], given_up: set[Any], pressed: bool) -> str:
        """Wait until the page has the answers it asked for and has dealt with them, before a step sets a field (#584).

        A page empties its field once an item is saved, and fills a form once its values are there: what a step set before
        that is gone, and a right app failed every check that adds two items. A person is never that fast. A press is not held
        back: two in a row are a check of an app that is busy. Said, as by ``_page_is_here``: why the page that comes is not here.
        """
        ends = time.monotonic() + self.navigation_timeout  # a page that opens itself again and again is not followed for longer
        while not (late := await self._page_is_here(page, sent)) and time.monotonic() < ends and not page.is_closed():
            here = sent.came_at
            await self._until_answered_and_done(page, sent, acted_at, given_up, pressed)
            if sent.coming() is None and sent.came_at == here:
                break
        return late

    async def _until_answered_and_done(
        self, page: Page, sent: Unanswered, acted_at: Sequence[float], given_up: set[Any], pressed: bool
    ) -> None:
        """:meth:`_let_it_set_fields` for the page that is open: over when another one is on its way.

        A request with no answer costs its time once. After that in the check, and in the whole run after two checks (once it may
        only have been compiled), its address is one that is polled. A list can be read by the request that polls it, so of those
        only what was sent after the press is waited for, until the page had dealt with the last answer of the others. After a
        press the page's short timers are waited for too, those that it has by then: one that polls makes the next as one ends.
        A long poll brings news and is sent again at once, so the next one is hardly waited for: longer when that was seen only once.
        """
        began, settled = time.monotonic(), 0.0  # when the page had dealt with the answers of all that is not polled
        pressed_at, once_more = (acted_at[-1], self.field_timeout) if acted_at else (0.0, _ONCE_MORE)
        done, made, timed = 0, None, 0.0
        while done < 2 and not page.is_closed() and sent.coming() is None:
            now, waits, polled = time.monotonic(), False, list[tuple[Any, float]]()
            while sent.news:
                self._long_polls[sent.news.pop()] += 1
            for request, asked in sent.asked(acted_at[0] if acted_at else math.inf).items():
                if request in given_up:
                    continue
                long_poll = self._long_polls[sent.like(request)]
                if asked in given_up or self._silent[asked] > 1 or (asked[-1] and long_poll):  # sent after a press, and no save
                    polled.append((request, {0: once_more, 1: 2 * _ONCE_MORE}.get(long_poll, _ONCE_MORE)))
                elif now - began < (self.save_timeout if asked[-1] else self.field_timeout):
                    waits, settled = True, 0.0
                else:
                    self._silent[asked] += 1
                    given_up.update((request, asked))
            if pressed and settled:
                waits = waits or any(now - settled < limit and sent.sent_between(request, pressed_at, settled) for request, limit in polled)
            if not waits:
                try:
                    made, left = await asyncio.wait_for(page.evaluate(_SHORT_TIMERS_JS, [made, _TYPED_AFTER_MS if pressed else -1]), 1.0)
                except Exception:  # noqa: BLE001 - it is busy, or another page takes its place: the step says so in its own time
                    return
                settled, timed = settled or time.monotonic(), timed or time.monotonic()
                waits = left > 0 and time.monotonic() - timed < 2 * _TYPED_AFTER_MS / 1000
            done = 0 if waits else done + 1
            if waits:
                await asyncio.sleep(0.02)

    async def _let_it_save(self, page: Page, sent: Unanswered, acted_at: Sequence[float]) -> list[str]:
        """Wait until what the steps at ``acted_at`` made the page save has its answer; what has none in ``save_timeout``.

        Opening the page again ends what is on its way, or shows what the server has before it stored the rest: a wrong
        app that stores what it refuses passed the check that is there for it, and a right one failed (#460). A save can
        be sent a moment later, or after the answer to another request, so the page has to be done twice in a row. Of
        what only reads, the requests right after the last step are waited for: a page that polls sends them all the time.
        """
        deadline = time.monotonic() + self.save_timeout
        await asyncio.sleep(self.settle_ms / 1000)  # what is stored in the browser itself needs a moment too

        async def ask(script: str, *given: Any) -> int | None:
            try:
                left = max(0.1, deadline - time.monotonic())
                return await asyncio.wait_for(page.evaluate(f"(given) => window.__contexerPendingTimers ? {script} : 0", list(given)), left)
            except Exception:  # noqa: BLE001 - another page is being opened by what was sent, or this one is busy: not done
                return None

        settled = time.monotonic()
        made, done = await ask("window.__contexerPendingTimers.made()"), 0
        while done < 2 and time.monotonic() < deadline and not page.is_closed():
            timers = await ask("window.__contexerPendingTimers(...given)", made or 0, _SENT_WITHIN_MS)
            waits = sent.writes(acted_at[0]) or sent.reads(acted_at[-1], settled)
            done = done + 1 if timers == 0 and not waits else 0
            await asyncio.sleep(0.1)
        return sent.writes(acted_at[0], mask_here())

    async def _let_it_answer(self, page: Page, told: AnswerTo, sent: Unanswered, ends: float) -> str:
        """Wait until the app has answered the step that sends a sign-in (#359); '' then, else what had no answer at ``ends``.

        The request with the password in it is waited for, and until one that writes has its answer what else the step sent, which can
        be a moment after it. What follows gets ``QUIET_TIMEOUT_MS`` from there: it can be who is signed in, or of a poll or a tracker.
        Until the password was sent, an answer can be a token's, and the page may need a moment before it sends the password (#590).
        Over when another page is on its way or there. Only a request with the password in it fails a sign-in: another may be a tracker's.
        """
        began = last = since = time.monotonic()  # when it was last waited for, and when anything was last open
        while not (told.left or sent.coming() or page.is_closed()):
            drawn, looked = False, time.monotonic()
            with contextlib.suppress(Exception):  # another page is being opened, or this one is busy with the answer
                drawn = await asyncio.wait_for(page.evaluate("true"), 2.0)
            now, waits = time.monotonic(), told.waits()
            if waits:
                last = now
            if waits or not drawn or now - looked >= _STILL_SECONDS or (told.answered and told.then()):
                since = now  # a page that answered this late could send nothing before it did
            if now - since >= (_STILL_SECONDS if told.proven else _SENT_WITHIN_MS / 1000):
                break
            if waits and now >= ends:
                silent = told.silent(mask_here())
                return f"{', '.join(silent[:3])} had no answer after {now - began:.0f} s" if silent else ""
            if not waits and now >= (last + QUIET_TIMEOUT_MS / 1000 if told.answered else ends):
                break
            await asyncio.sleep(0.05)
        return ""

    async def _until_drawn(self, page: Page, sent: Unanswered) -> str:
        """Wait until the page is done, so that what is not on it is not only missing yet; why it was not in ``drawn_timeout``.

        Done is: no request is open, none of its short timers is, and for a moment nothing on it changed (#325).
        """
        began = moved = asked = time.monotonic()
        seen: int | None = None
        while not page.is_closed():
            try:
                left = max(0.1, began + self.drawn_timeout - time.monotonic())
                timers, changes, read = await asyncio.wait_for(page.evaluate(_DRAWING_SCRIPT), left)
            except Exception:  # noqa: BLE001 - another page is being opened, or this one is busy: not done
                timers, changes, read = 0, None, False
            now, waits = time.monotonic(), sent.all(mask_here())
            if waits or not read:
                asked = now
            if waits or not read or timers or changes != seen:
                moved = now
            seen = changes
            if now - moved >= _STILL_SECONDS:
                break
            if now - began >= self.drawn_timeout or now - asked > QUIET_TIMEOUT_MS / 1000:
                return ", ".join(waits) or f"it {'had not stopped changing' if read else 'was still loading'} after {now - began:.1f} s"
            await asyncio.sleep(0.05)
        return ""

    async def _wait_for_quiet(self, page: Page) -> None:
        """Wait until the page has no short timer pending, at most ``QUIET_TIMEOUT_MS``.

        An app that throws 150 ms after it loads threw after the fixed settle time on a slow machine, and
        the check passed. A page that never goes quiet (a clock, a poller) is not an error: the wait ends.
        """
        try:
            await page.wait_for_function(
                "() => !window.__contexerPendingTimers || window.__contexerPendingTimers() === 0",
                timeout=QUIET_TIMEOUT_MS,
            )
        except Exception:  # noqa: BLE001 - still busy, or the page navigated away: count what there is
            return
        await page.wait_for_timeout(50)  # the error of the last callback reaches us after its timer is gone

    # -- steps ----------------------------------------------------------------

    async def perform(
        self, page: Page, step: Step, base_url: str, *, came: bool = True, leaves: Callable[[], bool] = lambda: False,
        before_instead: Callable[[], Awaitable[None]] | None = None,
    ) -> str:  # fmt: skip
        """Perform one step on ``page``. The browser tools act through this, so exploring and replaying agree.

        The answer says what was pressed when nothing on the page is called what the step says (``instead.py``), else ''. It
        is looked for when the step's own time is over: a name that comes late is the one meant. ``came`` is False when the
        target was waited for that long already, and ``before_instead`` is called right before such a press. There is none
        when the page ``leaves``: the one that comes may have what is called that.
        """
        try:
            if came or step.target is None:
                await self._perform(page, step, base_url)
                return ""
            scope, problem, missing = await _within(page, step.target)
            if scope is None:
                raise ScopeNotOne(problem, missing=missing)
            raise _NeverCame(f"Locator.{step.action}: Timeout {self.action_timeout * 1000:.0f}ms exceeded.")
        except _NeverCame:
            found = await _in_its_row(page, step)
            if found is None or leaves():
                raise
        control, how = found.control, found.how
        if how not in (kept := self._instead.setdefault(page, [])):
            kept.append(how)  # before the press: of one that fails, too, it is said what was used
        if before_instead is not None:
            await before_instead()
        await self._keep_pressed(page, step.target, found)
        self._read_names(page, control, self.action_timeout * 1000)
        await self._before_acting(page, control)
        self._acts(page)
        try:
            await _act(control, step.action, "", self.action_timeout * 1000, signs_in=self.signs_in, twice=self._double.get(page, False))
        except Exception as exc:
            raise InsteadNotDone(exc, control) from _Log(str(exc))
        return how

    def _acts(self, page: Page) -> None:
        """The driver is told to act now: what comes after may be done, also when the page never says so."""
        self._begun[page] = self._did_something = True

    async def _keep_pressed(self, page: Page, target: Locator | None, found: InItsRow) -> None:
        """Before the press of ``found`` for ``target``: where an expectation of the same name finds that control again."""
        assert target is not None and target.role and target.name
        within = target.within
        with contextlib.suppress(Exception):  # the page does not answer, or its heading is no text that a check can say
            if heading := await rows.heading_of(page, found.row):
                within = Locator(role=ITEM, name=found.row.name, under=heading)
                kept = self._items.setdefault(page, [])  # asked before each step, this one too: what the press does is told by that
                if within not in kept:
                    kept.append(within)
        self._pressed.setdefault(page, {})[target.role, _folded(target.name)] = Pressed(found.name, found.row.name, within)

    async def evaluate(self, page: Page, exp: Expectation, before: str | None = None) -> ExpectationOutcome:
        """Evaluate one expectation on ``page``, retrying until it holds or the expectation timeout passes."""
        with masking(self.secrets):
            return await self._evaluate(page, exp, _First(before))

    async def _perform(self, page: Page, step: Step, base_url: str) -> None:
        timeout = self.action_timeout * 1000
        value = expand_secrets(step.value or "")
        if step.action in DIALOG_ACTIONS:
            return  # answered where the check's steps are run; there is nothing to do on the page
        if step.action == "wait":
            await page.wait_for_timeout(int(value))
            return
        if step.action == "goto":
            address = app_address(base_url, step.value or "")
            same, open_already = page.url.split("#")[0] == address.split("#")[0], _same_address(page.url, address)
            if same:
                await self._note_still_there(page)
            await page.goto(address, wait_until="load", timeout=self.navigation_timeout * 1000)
            if open_already and "#" in address:  # a browser loads nothing for the address it is on when that has a fragment
                await page.reload(wait_until="load", timeout=self.navigation_timeout * 1000)
            for named in self._names.get(page, []) if not same else ():
                named.before, named.seen = None, False  # another page: what an earlier one had says nothing of it
            return
        if step.action == "request":
            method, path = request_parts(step.value or "")
            address = _plain_address(base_url, path)
            if _site(address) != _site(base_url):
                raise ValueError(f"request would go to another site ({_site(address)}); a check stays on the app under test")
            # The context's own client: it sends the cookies the check's session has, and stores what it is sent.
            # A redirect is reported, not followed: the check is about what this address answers.
            asked = self._asked.get(page)
            try:
                response = await page.context.request.fetch(
                    address, method=method, timeout=self.navigation_timeout * 1000, max_redirects=0, fail_on_status_code=False
                )
            except Exception:
                if asked is not None:
                    asked.asked(method, address, None)
                raise
            if asked is not None:
                asked.asked(method, address, response.status)
            try:
                body = (await response.text())[:MAX_RESPONSE_CHARS]
            except Exception:  # not text
                body = ""
            self._responses[page] = (response.status, body)
            return
        if step.target is None:  # validation guarantees this is a target-less "press"
            await self._before_acting(page, None)
            await page.keyboard.press(value)
            return
        found = read_upload(self.project_root, step.value or "") if step.action == "upload" else None  # the rules again, then one read
        if step.target.within is not None:
            await self._perform_within(page, step, value, found, timeout)
            return
        if found is not None:
            file_input = _locate(page, step.target)
            await self._before_acting(page, file_input)
            await file_input.first.wait_for(state="attached", timeout=timeout)
            named = [file_input.nth(i) for i in range(min(await file_input.count(), _VISIBILITY_SCAN_LIMIT))]
            self._acts(page)
            await self._upload(page, named, found, timeout)
            return

        box = _may_be_a_box(step)
        target, matched, _called_so = await _step_target(page, step.target, exactly=bool(step.exactly), box=box)
        opened = await came_last(page, matched)
        target = opened or target
        self._note_several(page, step.target, len(matched), await _where(step.target, matched), last=opened is not None)
        self._read_names(page, target, timeout)
        left, may_be = timeout, not matched and may_be_in_a_row(step)
        try:
            if self._names.get(page) or page in self._awaited or may_be:
                # The action would wait for this too. What is noted has to come from a page that has drawn the target.
                began = time.monotonic()
                if box:
                    await wait_until_drawn(target, timeout)
                else:
                    await target.wait_for(state="attached" if step.action == "press" else "visible", timeout=timeout)
                may_be = False
                began += await self._before_acting(page, target)
                left = max(1.0, timeout - (time.monotonic() - began) * 1000)
            self._acts(page)
            if step.action in ("check", "uncheck"):
                return await _tick(target, step.action, left, of=timeout, clicked=self._clicked.pop(page, False))
            await _act(target, step.action, value, left, signs_in=self.signs_in, box=box, twice=self._double.get(page, False))
        except _NotDone:
            raise  # a box: said with all of the step's time already, and whether it was clicked
        except Exception as exc:
            if said := _ran_out(exc, step.action, timeout):
                raise (_NeverCame if may_be else _OutOfTime)(said) from _Log(str(exc))
            raise

    async def _perform_within(self, page: Page, step: Step, value: str, found: Upload | None, timeout: float) -> None:
        """One step on a target inside an element, which the page may draw anew while the step waits (#372).

        Each look names that element afresh (``_Looks``), so the step never waits in one that is gone. It acts on one
        very element, once. It looks again only when the driver says that this element had left the page before
        anything was done to it. A time that ran out is never a reason to: it may have run out after the click, in
        the wait for the page the click opened, and the click would be made twice.
        """
        looks, clicked = _Looks(step, timeout), self._clicked.pop(page, False)
        while True:
            try:
                target, matched = await looks.wait(page)
            except _NotDone as exc:
                if looks.came and may_be_in_a_row(step):
                    raise _NeverCame(str(exc)) from exc
                raise
            at = await _where(looks.target, matched)  # read now: after the action the page may be another one
            if found is None:
                self._read_names(page, target, looks.left())
            looks.ends += await self._before_acting(page, target)
            try:
                # Taken last: a list that keeps its elements by position may have given one to another item meanwhile.
                elements = (await target.element_handles())[:_VISIBILITY_SCAN_LIMIT]
                if not elements:
                    raise _Left
                self._acts(page)
                if found is not None:
                    await self._upload(page, elements, found, looks.left())
                elif step.action in ("check", "uncheck"):
                    await looks.tick(page, elements[0], clicked=clicked)
                else:
                    await _act(elements[0], step.action, value, looks.left(), signs_in=self.signs_in, box=looks.box, twice=self._double.get(page, False))
            except Exception as exc:
                if _had_left(exc) and not looks.over():
                    continue
                self._note_several(page, looks.target, len(matched), at)
                raise looks.told(exc) from _Log(str(exc))
            self._note_several(page, looks.target, len(matched), at)
            return

    def _note_several(self, page: Page, target: Locator, matched: int, at: str, *, last: bool = False) -> None:
        """For the evidence: a step's target was ``matched`` elements, ``at`` these places, and the first was used, or the one that came ``last``."""
        where = f"in {target.within.alone().removeprefix('any ')}" if target.within is not None else "on the page"
        if matched > 1:
            said = f"the step on {target.describe()} matched {matched} elements {where}{f' ({at})' if at else ''}; the {'one that came last' if last else 'first'} was used"
            self._ambiguous.setdefault(page, []).append(said)

    async def _upload(self, page: Page, named: Sequence[PWLocator | ElementHandle], found: Upload, timeout: float) -> None:
        await _set_files(page, named, found, timeout)
        self._uploads.setdefault(page, []).append(found.describe())

    def _read_names(self, page: Page, target: PWLocator, timeout: float) -> None:
        """Read what a step's target is called, for the result (shown_name.py).

        Beside the action and not before it: a control that comes late is read when it comes, and before the action can
        change it, and a step whose target never comes takes no longer than it did.
        """
        reading = asyncio.create_task(self._note_names(page, names_of_one(target, timeout)))
        self._reading.add(reading)
        reading.add_done_callback(self._reading.discard)

    async def _note_names(self, page: Page, read: Awaitable[list[TwoNames]]) -> None:
        """Keep what ``read`` found of a control the check on ``page`` used, for its result (shown_name.py)."""
        for two in await read:
            kept = self._two_names.setdefault(page, [])
            if two not in kept and len(kept) < MAX_CONTROLS:
                kept.append(two)

    async def _before_acting(self, page: Page, target: PWLocator | None) -> float:
        """Just before a step acts on ``target``, or sends a key to what has the focus: note what the page says now.

        The seconds that took which are not the step's: for the texts the last press brings up, which decide nothing.
        """
        await self._note_holders(page, target)
        awaited, began = self._awaited.get(page), time.monotonic()
        for item in self._items.get(page, []):  # what stands beside an item now tells more of it after the step (#437)
            with contextlib.suppress(Exception):  # a page that is being replaced says nothing
                await anyitem.told(page, item)
        if awaited is not None:
            await sight.look(page, awaited, partial(_seen_as, page))
        return time.monotonic() - began

    async def _note_holders(self, page: Page, target: PWLocator | None) -> None:
        """Just before a step acts on ``target``, or sends a key to what has the focus: what holds each name the check expects to be gone."""
        for named in self._names.get(page, []):
            try:
                acted_on = (await target.element_handles())[:1] if target is not None else []
                on = acted_on[0] if acted_on else None
                held = await _locate(page, named.target).evaluate_all(_HOLDERS_JS, on)
                exact = _locate_exact(page, named.target)
                called = await exact.evaluate_all(_HOLDERS_JS, on) if exact is not None else []
            except Exception as exc:  # noqa: BLE001 - the page is being replaced: nothing was seen on it
                logger.debug("Names before a step not noted: %s", exc)
                continue
            if named.before is None:
                named.before = [name for name, shown, _acted in held if shown]
            named.seen = named.seen or any(shown for _name, shown, _acted in called)
            named.used = named.used or any(acted for _name, _shown, acted in called)
            named.acted |= {name for name, _shown, acted in held if acted}

    async def _note_still_there(self, page: Page) -> None:
        """Just before the same page is opened again: what is gone now and there afterwards is no older element, it came back."""
        for named in self._names.get(page, []):
            if named.before is None:
                continue  # no step was taken yet
            try:
                now = [name for name, shown, _acted in await _locate(page, named.target).evaluate_all(_HOLDERS_JS, None) if shown]
            except Exception as exc:  # noqa: BLE001 - the page is being replaced: nothing was seen on it
                logger.debug("Names before the page is opened again not noted: %s", exc)
                continue
            named.before = list((Counter(named.before) & Counter(now)).elements())

    async def _held_before(self, page: Page, exp: Expectation) -> str:
        """What alone keeps ``exp`` from holding when the check may be about another element, which is gone (#346); '' otherwise.

        Code saw all of this: something called exactly that was in sight before a step and is not there now, so the
        check may be about that one. What holds the name now, in a longer one, was in sight before the first step,
        called the same; the page may have drawn it anew. And no step acted on any of it: after a click on "Delete
        Milk", a "Delete Milk" that is still there is what the check is about. Nor, for a count of none, on the one
        called exactly that: after "Clear list" and "Delete", a "Delete Milk" is a row that was not deleted. By itself
        this passes nothing. It does for a check that says it means the one called exactly that (``Expectation.exactly``).
        """
        named = next((n for n in self._names.get(page, []) if n.target is exp.target), None)
        if named is None or not named.before or not named.seen:
            return ""
        every = exp.kind == "count"  # `hidden` asks for what a person sees, a count for what is there
        if every and named.used:
            return ""
        found, exact = _locate(page, named.target), _locate_exact(page, named.target)
        try:
            if exact is not None and (await exact.count() if every else await _first_seen(exact) is not None):
                return ""
            held = [(i, name) for i, (name, shown, _acted) in enumerate(await found.evaluate_all(_HOLDERS_JS, None)) if shown or every]
            names = [name for _i, name in held]
            if not names or Counter(names) - Counter(named.before) or named.acted & set(names):
                return ""
            said = ", ".join([await _called(found.nth(i), named.target) for i, _name in held[:_WITHIN_SHOWN]])
        except Exception as exc:  # noqa: BLE001 - the page is being replaced: nothing is known
            logger.debug("What holds %s not read: %s", named.target.describe(), exc)
            return ""
        more = f" and {len(names) - _WITHIN_SHOWN} more" if len(names) > _WITHIN_SHOWN else ""
        return f"{said}{more} {'holds' if len(names) == 1 else 'hold'} that name, and {'it was' if len(names) == 1 else 'they were'} there before the check's steps"

    # -- expectations ---------------------------------------------------------

    async def _evaluate(
        self,
        page: Page,
        exp: Expectation,
        before: _First,
        typed: Sequence[str] = (),
        coming: Callable[[float], bool] = lambda _looked_at: False,
        controls: Sequence[Locator] = (),
    ) -> ExpectationOutcome:
        """``coming``, given when the last look began, says whether what the expectation is about is still on its way when
        its own time is over (#337). ``controls``: no sign of the word that has to be gone (``_controls_with_the_word``)."""
        deadline = time.monotonic() + self.expect_timeout
        gone_at = min(deadline, time.monotonic() + self.first_text_timeout)
        gone, patience = 0, Patience()
        pressed, untold = self._pressed_for(page, exp), False
        while True:
            looked_at = time.monotonic()
            if pressed is not None:
                passed, actual, untold = await self._in_the_pressed_row(page, exp, before, patience, pressed)
            else:
                passed, actual = await self._probe(page, exp, before, patience)
            unanswered = actual.startswith("error:") and patience.grows_after(actual)
            if exp.exactly and not passed and (held := await self._held_before(page, exp)):
                passed, actual = True, f"hidden: nothing is called exactly that any more; {held}"
            if controls and not passed and await _only_in_controls(page, exp, controls):
                passed, actual = True, f'hidden: only "{controls[0].name}" has that word, and the check expects to see it'
            gone = gone + 1 if passed and actual.startswith((_MISSING, NOT_VISIBLE)) else 0
            if gone and (gone < _GONE_LOOKS or time.monotonic() < gone_at):
                await asyncio.sleep(0.1)  # `changed`, because it is gone: it may only not be drawn again yet (#420)
                continue
            # By a look that began when the time was over: the next page can come in the middle of one, which then has the
            # answers of two pages (#544).
            if passed or (looked_at >= deadline and not unanswered and not coming(looked_at)):
                if not passed and actual == NOT_VISIBLE and exp.target is not None:  # what the element is says why (#284)
                    why = await why_not_visible(await _found(page, exp.target), exp.target)
                    actual = f"{actual}: {why}" if why else actual
                by_name = not passed and await _by_own_name(page, exp, typed)
                held = await self._held_before(page, exp) if not passed and not actual.startswith("error:") else ""
                if held:
                    actual = f"{actual.partition(':')[0]}: {held}"
                scoped = exp.target.model_copy(update={"within": exp.within}) if exp.target is not None and exp.within is not None else exp.target
                not_told = not passed and (untold or actual.endswith(UNTOLD) or any([await _not_told(page, t, exp) for t in (scoped, exp.before) if t is not None]))
                return ExpectationOutcome(
                    description=exp.describe(), passed=passed, actual=actual, by_own_name=by_name, held_before=bool(held), not_told=not_told
                )
            await asyncio.sleep(0.1)

    def _pressed_for(self, page: Page, exp: Expectation) -> Pressed | None:
        """What a step of the check pressed for the name that ``exp`` expects to be gone, or to be seen; None when that was no other control."""
        target = exp.target
        is_asked = exp.kind in ("hidden", "visible") or (exp.kind == "count" and exp.max == 0)
        if not is_asked or target is None or not (target.role and target.name):
            return None
        pressed = self._pressed.get(page, {}).get((target.role, _folded(target.name)))
        within = target.within or exp.within
        if pressed is None or (within is not None and _folded(within.name or within.text or "") != _folded(pressed.row)):
            return None
        return replace(pressed, within=within) if within is not None and within.under else pressed  # under another heading it is another row

    async def _in_the_pressed_row(self, page: Page, exp: Expectation, before: _First, patience: Patience, pressed: Pressed) -> tuple[bool, str, bool]:
        """``_probe`` of ``exp`` as the step of that name was read: the control in its row (#437). And whether the page does not tell.

        Gone is what the row surely has no more, a row that was told and is gone, or a control that the page has nowhere. That nothing
        is called the whole name proves nothing: nothing was. Once something is, that is meant. Seen is only what surely is in the row.
        """
        assert exp.target is not None
        try:
            if await _is_called_so(page, exp.target, seen=exp.kind == "hidden"):
                return *await self._probe(page, exp, before, patience), False
            inside = pressed.within if exp.kind != "count" else None
            control = exp.target.model_copy(update={"name": pressed.name, "within": inside})
            control._whole = True  # noqa: SLF001 - as it was pressed: "Buy again" is not "Buy", nor is the "Pay later" beside "Pay"
            there = exp.model_copy(update={
                "target": control, "within": pressed.within if exp.kind == "count" else None,
            })  # fmt: skip
            holds_so, said = await self._probe(page, there, before, patience) if pressed.within is not None else (False, "")
            if exp.kind == "visible":
                return (True, said, False) if holds_so else (*await self._probe(page, exp, before, patience), False)
            if holds_so and not await _is_without_its_item(page, pressed):  # inside nothing nothing is, as in a list that is loading
                return True, said, False
            gone, may_be_elsewhere = await _gone_with_its_row(page, there, pressed)
            if gone:
                return True, gone, False
            what = f'the {exp.target.role} "{pressed.name}" in the row "{pressed.row}", which a step pressed'
            if pressed.within is None:
                return False, f"the page does not tell whether {what} is gone", True
            scoped = there.target if there.within is None or there.target is None else there.target.model_copy(update={"within": there.within})
            # Without the heading it is another page, or the list has another title. The check did not name that heading, so it is not the app's fault.
            named = exp.target.within or exp.within
            is_elsewhere = pressed.within.role == ITEM and not (named is not None and named.under) and not await _has_heading(page, pressed.within)
            untold = pressed.within.role != ITEM or is_elsewhere or may_be_elsewhere or (scoped is not None and await _not_told(page, scoped, there))
            return False, f"{said} ({what})", untold
        except Exception as exc:  # the page changed under the look
            return False, f"error: {_short(exc)}", False

    async def _probe(self, page: Page, exp: Expectation, before: _First, patience: Patience | None = None) -> tuple[bool, str]:
        """Whether ``exp`` holds now, and what was seen. In an ``item``, not by what may be there and was not told (#437)."""
        passed, actual = await self._looked(page, exp, before, patience)
        target = _in_an_item(exp)
        if not passed or target is None or not _needs_all_of_it(exp, actual):
            return passed, actual
        try:
            why = await _may_hold_more(page, target, unseen=exp.kind == "count")
        except Exception as exc:  # the page changed under the look
            return False, f"error: {_short(exc)}"
        return not why, f"{actual}, and that is not sure: {why}" if why else actual

    async def _looked(self, page: Page, exp: Expectation, before: _First, patience: Patience | None = None) -> tuple[bool, str]:
        patience = patience or Patience()
        try:
            if exp.kind == "count" and exp.within is not None:
                return await _count_within(page, exp, patience)
            if exp.target is not None and exp.before is not None:
                return await _one_before_another(page, exp.target, exp.before, patience)
            if exp.target is not None and exp.target.within is None:
                exp = exp.model_copy(update={"target": await _as_read(page, exp.target)})  # as the page spells it (#313)
            # Where the target is looked for: the page, or the one element it is `within` (#308).
            scope: Page | PWLocator = page
            if exp.target is not None and exp.target.within is not None:
                inside, problem, missing = await _within(page, exp.target, patience)
                if exp.target.within.under and (inside is None or (exp.changed is not None and before.text is None)):
                    # An item that is not there proves nothing, not even that a text is gone from it (#350).
                    return False, f"{_MISSING}: {problem or NOTHING_BEFORE}"
                if inside is None and missing and exp.kind == "hidden":
                    return True, f"hidden: {problem}"  # what is inside nothing is absent
                if inside is None and missing:
                    holds_so, untold = _compare(exp, None, before)
                    return exp.kind not in ("visible", "checked", "unchecked", "order") and holds_so, f"{_MISSING}: {problem}{untold}"
                if inside is None:
                    return False, problem  # several: nothing says which of them the expectation is about
                scope = inside
                exp = exp.model_copy(update={"target": await _as_read(scope, exp.target)})  # as it is spelled in there (#415)
            if exp.kind in ("checked", "unchecked"):
                assert exp.target is not None
                if await _locate(scope, exp.target).count() == 0:
                    return False, _MISSING
                checked = await (await _expected(scope, exp.target, box=True)).is_checked(timeout=patience.ms)
                return checked == (exp.kind == "checked"), "checked" if checked else "not checked"

            if exp.kind == "order":
                return await _order(scope, exp)
            if exp.kind == "count":
                assert exp.target is not None
                count = await _counted(page, exp.target)
                ok = (exp.min is None or count >= exp.min) and (exp.max is None or count <= exp.max)
                return ok, f"{count} matching" + ("" if ok else await _named_elements(page, exp.target, count))
            if exp.kind in ("visible", "hidden"):
                assert exp.target is not None
                shown, said = await _shown(scope, exp.target)
                return shown == (exp.kind == "visible"), said if shown or exp.kind == "visible" else "hidden"

            if exp.kind in RESPONSE_KINDS:
                answered = self._responses.get(page)
                if answered is None:
                    return False, _NO_REQUEST
                value = str(answered[0]) if exp.kind == "status" else answered[1]
                return exp.compare(value), _show(value, None, exp)
            if exp.target is not None and await _locate(scope, exp.target).count() == 0:
                passed, untold = _compare(exp, None, before)
                return passed, _MISSING + untold
            value = await self._read(page, exp, scope, patience.ms)
            if value is None and exp.kind == "text":  # nobody sees it, so it is as good as not there (#565)
                passed, untold = _compare(exp, None, before)
                return passed, NOT_VISIBLE + untold
            said, home = before.at_home
            if value is not None and value == said and re.split("[?#]", page.url)[0] == re.split("[?#]", home)[0]:
                # A Save that stores nothing leads back to the list too. With another query it may be a search's answer.
                back = page.url == home and (before.text is None or before.late)
                before = _First(value) if back else replace(before, untold=lambda: SAME_AT_FIRST)
            passed, untold = _compare(exp, value, before)
            return passed, _show(value, before.text, exp, whole=exp.kind == "text" and not passed) + untold
        except Exception as exc:
            return False, f"error: {_short(exc)}"

    async def _read(self, page: Page, exp: Expectation, scope: Page | PWLocator | None = None, timeout: float = READ_MS) -> str | None:
        if exp.kind == "url":
            return without_credentials(page.url)
        if exp.kind == "title":
            return await page.title()
        assert exp.target is not None
        el = await _expected(scope if scope is not None else page, exp.target)
        if exp.kind == "value" and (scope is None or scope is page):
            el = await came_last(page, (await _step_target(page, exp.target))[1]) or el  # of the form that is open (#445)
        if exp.kind == "text":
            return await el.evaluate(says.SEEN_TEXT_JS, timeout=timeout)  # None: it says something, and is not drawn
        if exp.kind == "value":
            return await el.input_value(timeout=timeout)
        if exp.kind == "attribute":
            assert exp.attribute is not None
            return await el.get_attribute(exp.attribute, timeout=timeout)
        if exp.kind == "css":
            return await el.evaluate(
                "(el, prop) => getComputedStyle(el).getPropertyValue(prop)", exp.css_property, timeout=timeout
            )
        raise ValueError(f"'{exp.kind}' has no readable value")

    async def _first_texts(
        self, page: Page, compared: dict[int, Expectation], target: Locator | None, asked_for: Callable[[], str], firsts: dict[int, _First],
        *, at_once: bool = False,
    ) -> bool:  # fmt: skip
        """Add to ``firsts`` what each expectation with ``changed`` says before a step that acts on ``target`` (#420).

        Read as soon as the first page had loaded it was nothing, or the "0" of an app that still fetched its data, and
        every text differs from that: `changed` held for a button that did nothing. What is not there before the first
        such step gets one look before each later one, for an earlier step may bring it up and the last do nothing to it.
        ``asked_for`` is the address of the page the check opened last. False: ``target`` did not come in the step's time.
        ``at_once``: one look, for a step that has waited already.
        """
        if not (wanted := [(i, exp) for i, exp in compared.items() if firsts.get(i, _First()).text is None]):
            return True
        late, began = bool(firsts), time.monotonic()
        await _quiet(page, self.first_text_timeout)
        ends = 0.0 if late or at_once else max(began + self.first_text_timeout, time.monotonic() + _BUSY_LOOK_SECONDS)
        here = asked_for().rstrip("/")

        def opened_another() -> str:  # by a `goto`, which is the check's doing: a page the app goes to is its answer
            return NOTHING_BEFORE if asked_for().rstrip("/") != here else ""

        for i, exp in wanted:
            untold = opened_another
            try:
                text = await self._read_or_none(page, exp, ends)
                if text is None and target is not None:
                    # A page without what the step acts on is not drawn yet: that this is not there either says
                    # nothing. What is drawn together with that is there at a second look.
                    while not await (await _found(page, target)).count():
                        if time.monotonic() >= began + self.action_timeout:
                            return False
                        await asyncio.sleep(0.05)
                    text = await self._read_or_none(page, exp, ends)
            except Exception as exc:  # noqa: BLE001 - it was there and could not be read: that is not "it was not there"
                logger.debug("Nothing read before the steps for %s: %s", exp.describe(), _short(exc))
                text, untold = None, lambda: NOTHING_BEFORE
            firsts[i] = _First(text, untold, late)
        return True

    async def _read_or_none(self, page: Page, exp: Expectation, ends: float | None = None) -> str | None:
        """What ``exp`` reads now, looked up as ``_probe`` does; None when it is not there until ``ends``. Raises why it cannot be told."""
        ends = time.monotonic() + self.first_text_timeout if ends is None else ends
        patience = Patience()
        while True:
            try:
                if exp.target is None:
                    return await self._read(page, exp)
                scope, problem, missing = await _within(page, exp.target, patience)
                if scope is None and not missing:
                    raise ScopeNotOne(problem, missing=False)
                target = await _as_read(scope, exp.target) if scope is not None else exp.target
                if scope is not None and await _locate(scope, target).count():
                    value = await self._read(page, exp.model_copy(update={"target": target}), scope, patience.ms)
                    if value is not None or exp.kind != "text":
                        return value
            except Exception as exc:
                if patience.grows_after(_short(exc)):
                    continue
                if time.monotonic() >= ends:
                    raise
            if time.monotonic() >= ends:
                return None
            await asyncio.sleep(0.05)


async def _order(page: Page | PWLocator, exp: Expectation) -> tuple[bool, str]:
    """Whether the elements the target matches are in order, and what was seen.

    Only what a person can see is compared: a list often keeps a hidden copy for another screen width.
    Fewer than two items fail, because an order of one item holds for any app.
    """
    assert exp.target is not None and exp.by is not None and exp.direction is not None
    loc = _locate(page, exp.target)
    if await loc.count() == 0:
        return False, _MISSING
    values: list[str | None] = await loc.evaluate_all(_ORDER_SCRIPT, [exp.attribute, _READ_CHARS])
    if len(values) < 2:
        return False, f"only {len(values)} matching: an order needs at least 2"
    for position, value in enumerate(values, 1):
        if value is None:
            return False, f'item {position} of {len(values)} has no attribute "{exp.attribute}"'
    problem = order_problem([v for v in values if v is not None], exp.by, exp.direction)
    return not problem, problem or f"{len(values)} in order"


async def _one_before_another(page: Page, first: Locator, second: Locator, patience: Patience) -> tuple[bool, str]:
    """An ``order`` with ``before`` (#579): each of the two is ONE element in sight, looked up as the element of a ``within`` is.

    What the app says about an item ("Pinned q7 two") is not the item, also where it is drawn as one of a list: it is left
    out, and not taken when only the other item is on the page itself. When neither is, the list is read out as it changes.
    """
    found: list[PWLocator] = []
    said: list[Locator] = []
    itself = page.locator(f":not(:is({MESSAGE}), :is({MESSAGE}) *)")
    for loc in (first, second):
        scope, problem, missing = await _within(page, loc, patience)
        if scope is None:
            return False, f"{_MISSING}: {problem}" if missing else problem
        read = await _as_read(scope, loc, among=itself)
        matched: list[PWLocator] = []
        for named in (_locate_exact(scope, read), _locate(scope, read)):
            if named is not None and not matched:
                matched = await _visible(named.and_(itself))
        if not matched and (matched := await _scopes(scope, loc)):
            said.append(loc)
        if not matched:
            return False, f"{_MISSING}: no {loc.describe()} on the page"
        if not await matched[0].is_visible():
            why = await why_not_visible(matched[0], loc)
            return False, f"{NOT_VISIBLE}: {loc.describe()}{f' ({why})' if why else ''}"
        if len(matched) > 1:
            return False, f'{loc.describe()} matched {len(matched)} elements on the page; each side of "before" has to name one'
        found.append(matched[0])
    if len(said) == 1:
        return False, f"{said[0].describe()} is only in a message on the page (a live region), which is not the item itself"
    return await stands_before(first, found[0], second, found[1], patience.ms)


# The controls whose label is their name: a text that is only part of one is that control's label, not a text
# of its own. Seen on a live run: "at most 0 x text Applied" could not pass beside a "Mark applied" button.
_LABELLED = "button, a, summary, label, [role=button], [role=link], [role=switch], [role=tab], [role=menuitem], [role=checkbox]"
# `text` empty: every element found is counted. With `limit`, what each of them is called comes back in place of
# their number: its tag, its label and its text. What a person typed into a field is never read: only a button's value
# is its text.
_OWN_TEXT_JS = """(found, [text, labelled, limit, most]) => {
  const same = (s) => (s || "").replace(/\\s+/g, " ").trim().toLowerCase();
  const counted = !text ? found : found.filter((el) => {
    const control = el.closest(labelled);
    return !control || same(control.innerText) === same(text);
  });
  if (!limit) return counted.length;
  const short = (s) => String(s || "").replace(/\\s+/g, " ").trim().slice(0, limit);
  // Code is not text: innerText leaves it out of what is rendered, and gives all of it for what is not.
  const code = "script, style, noscript, template";
  const words = (el) => {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const pieces = [];
    while (walker.nextNode()) if (!walker.currentNode.parentElement?.closest(code)) pieces.push(walker.currentNode.nodeValue);
    return pieces.join("");
  };
  const shows = (el) => {
    if (el.closest(code)) return "";
    if (el.matches("input[type=button], input[type=submit], input[type=reset]")) return el.value;
    return el.matches("input, textarea, select") || el.isContentEditable ? "" : (el.getClientRects().length && el.innerText) || words(el);
  };
  // As much of the tag as of a text: a page can put a secret in the name of an element.
  return [counted.length, counted.slice(0, most).map((el) => [short(el.localName), short(el.getAttribute("aria-label")), short(shows(el))])];
}"""


async def _counted(scope: Page | PWLocator, target: Locator) -> int:
    """How many elements ``target`` names in ``scope``, for a ``count``.

    A ``text`` target does not count a control whose label only contains it ("Applied" in "Mark applied"):
    that control is named by its whole label, as a role's name is matched (#298). A control called exactly
    that, and text outside a control, count as before.
    """
    found = _locate(scope, target)
    if not target.text:
        return await found.count()
    return int(await found.evaluate_all(_OWN_TEXT_JS, [target.text, _LABELLED, 0]))


async def _elements(scope: Page | PWLocator, target: Locator) -> tuple[int, list[list[str]]]:
    """How many ``_counted`` counted, and the tag, the label and the text of the first of them (``_COUNTED_SHOWN``): text from the page.

    Of thousands the rest are not read: the text of 6,000 paragraphs took nine seconds.
    """
    return await _said(_locate(scope, target), target.text or "")


async def _said(found: PWLocator, text: str = "") -> tuple[int, list[list[str]]]:
    total, said = await found.evaluate_all(_OWN_TEXT_JS, [text, _LABELLED, _READ_CHARS, _COUNTED_SHOWN])
    return int(total), cast("list[list[str]]", said)


async def _named_elements(scope: Page | PWLocator, target: Locator, count: int) -> str:
    """The elements a failed count counted, as evidence: ``: strong "pin-state Al", em "Pinned"``; '' when there is none to name.

    A number alone does not say what was counted (#321): seen live, one of two was the item's own name, and
    the repair was told to look for a badge shown twice.
    """
    try:
        total, found = await _elements(scope, target) if count else (0, [])
    except Exception:  # noqa: BLE001 - the page changed: the number was read before, and says what it says
        return ""
    if not found or total != count:
        return ""
    said: list[str] = []
    for tag, label, text in found:
        name = " ".join(masked_first(label if target.role and label else text or label).split())
        name = name if len(name) <= _NAME_CHARS else name[:_NAME_CHARS].rstrip() + "…"
        kind = target.role or masked_first(tag)[:_TAG_CHARS]
        said.append(f'{kind} "{name}"' if name else kind)
    more = f", and {count - len(said)} more" if count > len(said) else ""
    return f": {', '.join(said)}{more}"


def _flat(text: str) -> str:
    return " ".join(text.split()).casefold()


async def _by_own_name(page: Page, exp: Expectation, typed: Sequence[str]) -> bool:
    """Whether ``exp`` failed only because the item it reads inside is called what it looks for (``ExpectationOutcome.by_own_name``).

    Said when, without the elements that hold the target only in the name the check ``typed`` for the item, the
    expectation holds in every item it failed in. One mark too many beside the name is the code's, and so is a mark
    that is missing. So is all of it where a link or a button is labelled with the name: a text there is not
    counted, so a page that shows the name once passes, and what was counted is something else.
    """
    target = exp.target
    scope = exp.within or (target.within if target is not None else None)
    item = (scope.name or scope.text or "") if scope is not None else ""
    if target is None or scope is None or not item or not holds(target, item):
        return False

    def own(element: list[str]) -> bool:
        says = [said for said in element[1:] if holds(target, said)]
        return bool(says) and all(only_by_name(target, said, item, typed) for said in says)

    async def in_a_label(inside: Page | PWLocator) -> bool:
        # A label may say more than the name ("Open Pinned Al"): the page does not show the name as a text there either.
        labels = [_flat(label) for label in await inside.locator(_LABELLED).all_inner_texts()] if target.text else []
        names = [_flat(value) for value in typed if holds(target, value) and _flat(value) in _flat(item)]
        return any(name in label for label in labels for name in names)

    try:
        if exp.kind == "hidden":
            inside, _problem, _gone = await _within(page, target)
            if inside is not None and await in_a_label(inside):
                return False
            shown = await _visible(_locate(inside, target)) if inside is not None else []
            if len(shown) > _COUNTED_SHOWN:
                return False
            read = [(await _said(el))[1][0] for el in shown]
            return bool(read) and all(own(element) for element in read)
        if exp.kind != "count" or exp.max is None:
            return False
        items = _locate(page, await _as_read(page, scope))
        if scope.role == ITEM or scope.under:
            one = (await _within(page, target.model_copy(update={"within": scope})))[0]
            items = cast("PWLocator", one) if one is not None else page.locator(_NOWHERE)
        total = await items.count()
        only_names = False
        for i in range(total if total <= MAX_WITHIN else 0):
            count, found = await _elements(items.nth(i), target)
            if (exp.min or 0) <= count <= exp.max:
                continue
            if count > len(found):
                return False  # more than were read: too many to be one name
            left = sum(1 for element in found if not own(element))
            if left == len(found) or not (exp.min or 0) <= left <= exp.max:
                return False
            if await in_a_label(items.nth(i)):
                return False
            only_names = True
        return only_names
    except Exception:  # noqa: BLE001 - the page changed under the read: nothing is known, and the failure is the code's as before
        return False


def _controls_with_the_word(exp: Expectation, expect: Sequence[Expectation]) -> list[Locator]:
    """The controls that ``expect`` wants to see where ``exp`` wants a word gone, and that have the word in their name (#603).

    "Resolved" is gone from an entry that offers "Mark as resolved" again. A text is found as a part of any text, so no app
    could pass both. A count of a text takes only what says exactly that (``_counted``), and needs none of this.
    """
    word = " ".join(((exp.target.text if exp.target is not None else "") or "").split()).casefold()
    if exp.kind != "hidden" or exp.target is None or not word:
        return []
    found: list[Locator] = []
    for other in expect:
        target = other.target
        seen = other.kind == "visible" or (other.kind == "count" and bool(other.min))
        if not seen or target is None or target.role not in _PRESSED or not target.name:
            continue
        name = " ".join(target.name.split()).casefold()
        if (other.within or target.within) == exp.target.within and word in name != word:
            found.append(target.model_copy(update={"within": None}))
    return found


async def _only_in_controls(page: Page, exp: Expectation, controls: Sequence[Locator]) -> bool:
    """Whether nothing in its place but the ``controls`` says the word of ``exp``. Only those elements are left out: the same words
    in a sentence, on another button or in a shadow root are read, so a mark that stayed is found."""
    assert exp.target is not None
    try:
        scope, _why, _missing = await _within(page, exp.target)
        if scope is None:
            return False
        place = page.locator("body") if scope is page else cast("PWLocator", scope)
        shown = [one for control in controls for one in await _scopes(place, control) if await one.is_visible()]
        if not shown:
            return False
        without = [await one.element_handle(timeout=FOR_A_SENTENCE_MS) for one in shown]
        pieces = await place.evaluate(says.LEFT_JS, without, timeout=FOR_A_SENTENCE_MS)
    except Exception as exc:  # noqa: BLE001 - the page is being replaced: nothing is known
        logger.debug("Text around %s not read: %s", exp.describe(), _short(exc))
        return False
    word = " ".join((exp.target.text or "").split()).casefold()
    # Read as one run and with a space between the pieces: letters and words can each be an element of their own.
    return not any(word in " ".join(between.join(pieces).split()).casefold() for between in ("", " "))


async def _count_within(page: Page, exp: Expectation, patience: Patience | None = None) -> tuple[bool, str]:
    """Whether the count of the target holds inside every element ``within`` matches, and which items it fails in."""
    assert exp.target is not None and exp.within is not None
    if exp.within.under:  # one item, and nothing is counted when it is not there (#350)
        one, problem, _gone = await _within(page, exp.target.model_copy(update={"within": exp.within}), patience)
        if one is None:
            return False, f"{_MISSING}: {problem}"
        items = cast("PWLocator", one)
    else:
        items = _locate(page, await _as_read(page, exp.within))
    total = await items.count()
    if total == 0:
        return False, f"{_MISSING} to count in"  # nothing to look in proves nothing
    if total > MAX_WITHIN:
        return False, f"{total} items to count in, and at most {MAX_WITHIN} are looked at: name fewer with `within`"
    counts = [await _counted(items.nth(i), exp.target) for i in range(total)]
    if 0 in counts and await _says_in_pieces(page, exp.target):  # asked once of the page, not of each item
        counts = [n or await _counted(items.nth(i), await _as_read(items.nth(i), exp.target)) for i, n in enumerate(counts)]
    wrong = [i for i, n in enumerate(counts) if (exp.min is not None and n < exp.min) or (exp.max is not None and n > exp.max)]
    if not wrong:
        low, high = min(counts), max(counts)
        return True, f"{low if low == high else f'{low} to {high}'} in each of {total}"
    said: list[str] = []
    for i in wrong[:_WITHIN_SHOWN]:
        try:
            _one, [[_tag, _label, whole]] = await _said(items.nth(i))
            text = show_item(whole)
        except Exception:  # noqa: BLE001 - the item went away: its position still says which it was
            text = '""'
        said.append(f"item {i + 1} of {total} has {counts[i]}{await _named_elements(items.nth(i), exp.target, counts[i])} ({text})")
    more = len(wrong) - len(said)
    return False, "; ".join(said) + (f"; and {more} more" if more else "")


# What a person presses, by its role: its name says what it does, and nothing of how things are.
_PRESSED = ("button", "link", "menuitem", "tab")


@dataclass(frozen=True)
class _First:
    """What a ``changed`` compares with (#420): the text from before the steps, or None for an element that was not there."""

    text: str | None = None
    # Why that says nothing of the page that is open now, or "".
    untold: Callable[[], str] = lambda: ""
    # It was not there before the first step, and this is what it said, or that it was still not there, before a later one.
    late: bool = False
    # What the first page said that a `goto` left, and its address.
    at_home: tuple[str | None, str] = (None, "")


def _compare(exp: Expectation, value: str | None, before: _First) -> tuple[bool, str]:
    """Whether ``exp`` holds for ``value``, and why nobody can tell when only the first text is missing for that: the check is in doubt then.

    The same text on two pages is as good as on one, but not when it came up between the steps: "Add, then close" is
    right, "open the tab, then a dead button" is not, and they look the same. When the rest of the expectation does not
    hold, the app is wrong whatever it said before.
    """
    if exp.changed is None or (value is None and before.late):
        return exp.compare(value), ""  # gone again is as before the steps
    same = value == before.text
    why = before.untold() if not same else SAME_SINCE if before.late else ""
    if not why:
        return exp.compare(value, before.text), ""
    rest = exp.compare(None, before.text) if value is None else exp.model_copy(update={"changed": None}).compare(value)
    return False, f": {why}" if rest else ""


_NEVER_QUIET: weakref.WeakSet[Any] = weakref.WeakSet()


async def _quiet(page: Page, seconds: float) -> None:
    """Wait until a page that was just opened has asked for its data and shown it: no request for half a second.

    Once per page. One that is never quiet takes all of ``seconds`` and is not asked again: a "Copied!" is gone by then.
    """
    if page in _NEVER_QUIET:
        return
    try:
        await page.wait_for_load_state("networkidle", timeout=max(1.0, seconds * 1000))
    except Exception:  # noqa: BLE001 - a page that never goes quiet (a poller) is not an error: the wait ends
        _NEVER_QUIET.add(page)


class ScopeNotOne(Exception):
    """The element a step's target is ``within`` is not on the page (``missing``), or is several elements."""

    def __init__(self, problem: str, *, missing: bool) -> None:
        super().__init__(problem)
        self.missing = missing


async def _within(page: Page, loc: Locator, patience: Patience | None = None) -> tuple[Page | PWLocator | None, str, bool]:
    """Where ``loc`` is looked for: the page, or the ONE element its ``within`` names (#308).

    ``(None, why, missing)`` when that is not one element. As for a step's own target (#298), an element
    called exactly what the check says is taken before one that only holds the name, and what a person can
    see before what is in the page unseen. Several are never chosen among: a scope is there to say which
    element is meant, so "the first" of them would be the guess it was written to avoid. With ``patience`` it raises
    when the page did not answer in time and may after a longer wait: the caller asks again.
    """
    if loc.within is None:
        return page, "", False
    if loc.within.role == ITEM:
        scope, _listed, problem, missing = await _item(page, loc, patience)
        return scope, problem, missing
    if loc.within.under:
        return await _under(page, loc, patience)
    said, matched = loc.within.alone(), await _scopes(page, loc.within)
    if len(matched) == 1:
        return matched[0], "", False
    if matched:
        return None, f'{said} matched {len(matched)} elements on the page; "within" has to name one', False
    return None, f"no {said} on the page to look in", True


async def _scopes(page: Page | PWLocator, within: Locator) -> list[PWLocator]:
    """The elements ``within`` could mean: those :func:`_within` takes first, when there are any."""
    scope = await _as_read(page, within)
    found, exact = _locate(page, scope), _locate_exact(page, scope)
    for candidates in (exact, found):
        if candidates is not None and (seen := await _visible(candidates)):
            return seen
    return [found.nth(i) for i in range(await found.count())]  # not seen: what is inside one is hidden, and can be said to be


async def _several(page: Page, target: Locator | None) -> str:
    """Where the elements are that ``target``'s ``within`` matches, when it matches several (#376); else ''.

    Not of an item named ``under`` a heading: why that is not one item is said (:func:`_under`), and the others of its
    name are not what the check means.
    """
    within = target.within if target is not None else None
    if within is None or within.under:
        return ""
    found = await _scopes(page, within)
    return await places(found) or "nothing on the page says where" if len(found) > 1 else ""


async def _told_under(items: PWLocator, heading: str) -> tuple[list[PWLocator], list[PWLocator]]:
    """Those of ``items`` in sight that the page has under ``heading``, and of them those it stands above on the screen too."""
    told = await _visible(items.locator(f"xpath={item_xpath(heading)}"))
    return told, [one for one in told if not await one.evaluate_all(OTHER_ABOVE, heading_xpath(heading))]


async def _as_written(page: Page, item: Locator) -> tuple[PWLocator, PWLocator, bool]:
    """What may be ``item``, and all that holds its name: only what is called just that, or has an element that is, when a person sees one.
    And whether nothing on the page has the name as it is, and it was read in pieces (``_as_read``)."""
    scope = await _as_read(page, item)
    exact, holds, in_pieces = _locate_exact(page, scope), _locate(page, scope), scope._spelled is not None  # noqa: SLF001
    for called in (exact, holds.filter(has=page.get_by_text(item.name or "", exact=True))):
        if called is not None and await _visible(called):
            return called, holds, in_pieces
    return holds, holds, in_pieces


# How each item that a check names under a heading was first found on a page: as its name is written, or in boxes. It is looked for
# that way from then on. Else an app that drops the one row would have the check go on in the other.
_FOUND_AS: weakref.WeakKeyDictionary[Any, dict[str, Literal["written", "boxes"]]] = weakref.WeakKeyDictionary()


def _in_boxes(page: Page, item: Locator, holds: PWLocator) -> PWLocator:
    """The items with an element that says just the name of ``item``, apart on the screen and with no space in the page's code (#400).

    "08:00" and "Milk" in two cells of a row are "08:00Milk", and the other list says "Milk" as it is, so nothing is read piece by piece
    (``_as_read``). Asked only of the list under a heading, and only when no item there is found as it is written: the heading says which
    list is meant. In a plain ``within`` such an item would be a second one, or the wrong one. Nothing for an ``item``, which the rows tell.
    """
    if item.role == ITEM:
        return page.locator(_NOWHERE)
    boxes = page.get_by_role(cast(Any, item.role)).locator(says.apart(item.role or "", item.name or ""))
    return boxes.filter(has_not=holds.or_(boxes))


async def _under(page: Page, loc: Locator, patience: Patience | None = None) -> tuple[PWLocator | None, str, bool]:
    """``_within`` for an item named with the heading it is ``under`` (#350): that one item, seen, or why there is none.

    When something on the page is called exactly what the check says, or has an element that says exactly that, only
    such items are looked at: of an item that moved to another list, one here with a longer name is not taken for it. The
    row this check found here before is, when it says more by now (``grown.py``, #489), and so is one that shows just the name in a box
    of its own (``_in_boxes``).
    An item that holds another item of the name is not the one named either. What the target finds in an item inside
    the item is not the item's own, and is refused.
    """
    assert loc.within is not None and loc.within.under is not None
    said, heading = loc.within.bare().alone(), loc.within.under
    headings = page.locator(f"xpath={heading_xpath(heading)}")
    total = await headings.count()
    if total > 1:
        return None, f'{total} headings on the page say "{heading}"; "under" has to name one', False
    if total == 0 or not await headings.first.is_visible():
        return None, f'no heading "{heading}" in sight on the page', True
    found, holds, in_pieces = await _as_written(page, loc.within)
    if loc.within.role == ITEM:
        # Whatever its role, so the name has to be all of it or a text of its own in it: a longer one is another item's as well.
        if found is holds:
            found = page.locator(_NOWHERE)
        around = found.filter(has=found).filter(has_not=headings)
        if await _any_visible(around, await around.count()):
            return None, f"{said} is there as an item in an item", True  # the button may be in the outer one: the rows tell
    items = found.filter(has_not=found)
    found_as, named = _FOUND_AS.setdefault(page, {}), loc.within.describe()
    told, seen = await _told_under(items, heading) if found_as.get(named) != "boxes" else ([], [])
    with_hidden = _locate(page, await _as_read(page, loc.within, hidden=True), hidden=True)
    if len(seen) == 1:
        others = with_hidden.filter(has_not=with_hidden).locator(f"xpath={item_xpath(heading)}")
        await know(page, loc.within, seen[0], alone=await others.count() == 1, patience=patience)
    elif not seen and found is not holds:
        _, longer = await _told_under(holds.filter(has_not=holds), heading)
        if len(longer) == 1 and await is_known(page, loc.within, longer[0], patience):
            seen = longer
    if told or seen:
        # Found in pieces, the same row may be one of boxes as soon as another list has the name too: a press writes it in a history.
        if not in_pieces or len((await _told_under(items.or_(_in_boxes(page, loc.within, holds)), heading))[0]) != 1:
            found_as[named] = "written"
    elif found_as.get(named) != "written":
        told, seen = await _told_under(_in_boxes(page, loc.within, holds), heading)
        if len(seen) == 1:
            found_as[named] = "boxes"
    if len(seen) > 1:
        return None, f'{said} matched {len(seen)} elements under "{heading}"; "within" has to name one', False
    if not seen:
        here = with_hidden.locator(f"xpath={item_xpath(heading)}")
        if told:
            why = "another heading stands above it on the screen"
        elif (total := await here.count()) and not await _any_visible(here, total):
            why = "it is there and not in sight"
        elif found_as.get(named) == "boxes" and await items.locator(f"xpath={item_xpath(heading)}").count():
            why = "one was there that says just that, and the one here now says more"
        elif await items.locator(f"xpath={item_xpath(heading, titled=False)}").count():
            why = "another heading or text stands between them, and may be the title of another list"
        elif found is not holds and await holds.locator(f"xpath={item_xpath(heading)}").count():
            why = "another item on the page says exactly that, and the one here more: name it by more of what it says"
        else:
            why = f"{await found.count()} elsewhere on the page"
        return None, f'no {said} under the heading "{heading}" ({why})', True
    if await _locate(seen[0].locator(f"xpath={INNER_ITEMS}"), loc).count():
        return None, f"{loc.alone()} is in an item inside {said}, and not that item's own", False
    return seen[0], "", False


async def _item(page: Page, loc: Locator, patience: Patience | None = None) -> tuple[PWLocator | None, bool, str, bool]:
    """``_within`` for an ``item``, whatever its role (#437): its element, whether that was found by its role, and why there is none.

    One list item, table row or article that is called so under that heading, or the block that surely is the row's
    (``rows.js``, decision 0007). Where both are found they have to be one: the name may be a line of a list in the row. All else
    is no answer. That there is no list item yet says nothing: the list may not have loaded.
    """
    item = loc.within
    assert item is not None
    listed, problem, missing = await _under(page, loc, patience)
    if listed is None and not missing:
        return None, False, problem, False
    row = await anyitem.told(page, item)
    if row.state == "several":
        return None, False, f"{row.why}; \"within\" has to name one", False
    if listed is not None:
        where = await anyitem.around(page, item, listed) if row.state == "one" else await _said_beside(page, item, listed)
        if where == "listed":
            return listed, True, "", False
        if where == "apart":
            return None, False, f'{item.bare().alone()} is twice under "{item.under}", once as a list item; "within" has to name one', False
    if row.state != "one":
        return None, False, f'no {item.bare().alone()} is told under the heading "{item.under}" ({row.why})', True
    block = anyitem.block(page, item)
    if not await anyitem.all_its_own(page, item, _locate(block, await _as_read(block, loc))):
        return None, False, f"{loc.alone()} is in an item inside {item.bare().alone()}, and not surely that item's own", False
    return block, False, "", False


async def _said_beside(page: Page, item: Locator, listed: PWLocator) -> Literal["listed", "apart"]:
    """"apart" when a text in sight under the heading says the name of ``item`` outside of ``listed``: a row of plain blocks may be there."""
    its_name = page.get_by_text(item.name or "", exact=True).locator(f"xpath={said_under(item.under or '')}")
    inside = listed.get_by_text(item.name or "", exact=True)
    return "apart" if len(await _visible(its_name)) > len(await _visible(inside)) else "listed"


# What assistive technology is not told of. A library hides the page so while its dialog is open, and a person sees it behind that.
_NOT_FOR_ROLES = ":is([aria-hidden=true], [inert]), :is([aria-hidden=true], [inert]) *"


async def _seen_without_a_role(page: Page, scope: Page | PWLocator, loc: Locator) -> PWLocator:
    """What ``loc`` names in ``scope`` that a person sees and a lookup by role leaves out (#437)."""
    if not loc.role:
        return page.locator(_NOWHERE)
    left_out = page.locator(_NOT_FOR_ROLES)
    roles = [loc.role, *(_INSTEAD_OF_A_TEXT_BOX if loc.role == "textbox" else ())]
    if not await reduce(lambda found, other: found.or_(other), [scope.get_by_role(cast(Any, role), include_hidden=True) for role in roles]).and_(left_out).count():
        return page.locator(_NOWHERE)
    return _locate(scope, await _as_read(scope, loc, hidden=True), hidden=True).and_(left_out).filter(visible=True)


async def _may_hold_more(page: Page, loc: Locator, *, unseen: bool) -> str:
    """Why the page does not tell that what was found of ``loc`` in its ``item`` is all there is in it; '' when it does (#437).

    ``unseen``: what is there and not in sight counts too, as it does for a ``count``. Asked after the item was read, and the item is
    looked for once more at the end: one that left the page meanwhile had nothing in it.
    """
    assert loc.within is not None
    found = _locate(page, await _as_read(page, loc))
    everywhere = (found if unseen else found.filter(visible=True)).or_(await _seen_without_a_role(page, page, loc))
    beyond = await anyitem.beyond(page, loc.within, everywhere)
    scope, listed, problem, _missing_scope = await _item(page, loc)
    if scope is None:
        return problem
    if await (await _seen_without_a_role(page, scope, loc)).count():
        return "one is in sight there, in a part of the page that is hidden from assistive technology"
    if listed:  # all of it is known then, and only what the rows put beside it in one row, or in a slot of the list, is asked about
        return "one stands beside that item, in what may be a part of it" if beyond.beside else ""
    return "one is on the page, and the page does not tell whether it is in that item" if beyond.untold else ""


def _in_an_item(exp: Expectation) -> Locator | None:
    """The target of ``exp`` as it is looked for inside an ``item``; None when it is not."""
    target = exp.target.model_copy(update={"within": exp.within}) if exp.target is not None and exp.within is not None else exp.target
    return target if target is not None and target.within is not None and target.within.role == ITEM else None


def _needs_all_of_it(exp: Expectation, actual: str) -> bool:
    """Whether ``exp``, which holds by ``actual``, holds because of what is not in the item."""
    is_list = exp.kind == "order" and exp.before is None
    return exp.kind == "hidden" or is_list or exp.max is not None or exp.changed is not None or actual.startswith((_MISSING, NOT_VISIBLE))


# A count that a heading ends with: "Saved loans (3)".
_ITS_COUNT = re.compile(r"\s*[(\[]\s?\d{1,3}(?:,\d{3})*\s?[)\]]$")


async def _has_heading(page: Page, item: Locator) -> bool:
    """Whether a heading in sight says what ``item`` is under. Also one behind an open dialog, where no role is found."""
    under = item.under or ""
    bare = _ITS_COUNT.sub("", under) or under  # the page may count otherwise now (rows.js: headingSaying)
    return bool(await page.get_by_role("heading", name=whole_words(bare), include_hidden=True).filter(visible=True).count())


async def _item_not_told(page: Page, loc: Locator, exp: Expectation | None) -> bool:
    """``_not_told`` for an ``item``. Not told is also whether it has what ``exp`` or a step looks for in it, when something like
    that is on the page and may be in the item. What surely is in it and should not be is the app's fault."""
    assert loc.within is not None and loc.within.under
    refused = False
    try:
        if not await _has_heading(page, loc.within):
            return False
        scope = (await _item(page, loc))[0]
        refused = scope is None
        if scope is None:
            return (await anyitem.told(page, loc.within)).state != "missing" and not await _told_elsewhere(page, loc.within)
        inside = _locate(scope, await _as_read(scope, loc))
        if exp is not None and exp.kind == "count":
            is_plain = exp.max is not None and await _counted(scope, loc) > exp.max
        else:
            is_plain = bool(await _visible(inside))
        return not is_plain and bool(await _may_hold_more(page, loc, unseen=exp is not None and exp.kind == "count"))
    except Exception as exc:  # noqa: BLE001 - the page is being replaced
        logger.debug("An item not read: %s", exc)
        return refused


async def _not_told(page: Page, loc: Locator, exp: Expectation | None = None) -> bool:
    """Whether the page has the heading ``loc``'s item is ``under`` and still does not tell which item that is (#350).

    The app may be right and laid out in another way, so the check is doubted and no repair is asked for
    (``crew/checkfacts.py``). A page without the heading is not that: the check names what the app has to show. Nor is
    one that tells the item to be elsewhere (``_told_elsewhere``): "Stop" was pressed, and the medicine did not move.
    """
    if loc.within is None or not loc.within.under:
        return False
    if loc.within.role == ITEM:
        return await _item_not_told(page, loc, exp)
    refused = False
    try:
        if not await page.locator(f"xpath={heading_xpath(loc.within.under)}").count():
            return False
        refused = (await _under(page, loc))[0] is None
        return refused and not await _told_elsewhere(page, loc.within)
    except Exception as exc:  # noqa: BLE001 - the page is being replaced: a refused item is not told to be elsewhere
        logger.debug("What is under a heading not read: %s", exc)
        return refused


# What a heading says, and its level (0: not known).
_HEADING_JS = """(el) => [
  el.textContent, Number(el.getAttribute("role") === "heading" ? el.getAttribute("aria-level") : el.nodeName.slice(1)) || 0
]"""


async def _told_elsewhere(page: Page, item: Locator) -> bool:
    """Whether the page tells that ``item`` is not under its heading: it is nowhere, or each one is under another (#350).

    Every item that holds the name is asked, a hidden one and one called more too. Each has to be in sight, with a last
    heading before it that is in sight, is not a part of ours (a lower one may be), that ``item_xpath`` gives it to, and
    that no other heading stands in for on the screen (``OTHER_ABOVE``).
    An item our heading is the last one before is not told elsewhere, whatever keeps it from being told to be ours.
    """
    assert item.name and item.under
    ours = page.locator(f"xpath={heading_xpath(item.under)}")
    if await ours.count() != 1 or not await ours.is_visible():
        return False
    scope = await _as_read(page, item, hidden=True)
    named = _locate(page, scope, hidden=True)
    spelled = scope._spelled or whole_words(item.name)  # noqa: SLF001 - an item whose name is split another way is not in `named`
    for role in ITEM_ROLES if item.role == ITEM else (item.role or "",):
        for pieces in await says.pieces(page.get_by_role(cast(Any, role), include_hidden=True), role, reads="all"):
            if _spelling(item.name, pieces) is not None and not spelled.search("".join(pieces)):
                return False
    items = named.filter(has_not=named)
    total = await items.count()
    if item.role == ITEM:  # said outside of every list item it may be a row of plain blocks, which nobody told
        said_so = page.get_by_text(item.name, exact=True)
        if not total or await said_so.count() != await named.get_by_text(item.name, exact=True).count():
            return False
    if not total:
        return True
    _said, our_level = await ours.evaluate(_HEADING_JS, timeout=500)
    for one in [items.nth(i) for i in range(min(total, _VISIBILITY_SCAN_LIMIT))]:
        title = one.locator(f"xpath={LAST_HEADING}")
        if await title.count() != 1 or not await title.is_visible() or not await one.is_visible():
            return False
        said, level = await title.evaluate(_HEADING_JS, timeout=500)
        if not said.strip() or not 0 < level <= our_level or not await one.locator(f"xpath={item_xpath(said)}").count():
            return False
        if " ".join(said.split()) == item.under:  # drawn since it was refused
            return False
        if await one.evaluate_all(OTHER_ABOVE, heading_xpath(said)):
            return False
    return total <= _VISIBILITY_SCAN_LIMIT


# Where one piece ends and the next begins: in one run of text, or apart. Taken out of the page's own text, so only code puts them there.
_RUN, _APART = "\x00", "\x01"
_JOINS = _RUN + _APART
# A soft hyphen and a zero-width space: in a page's text, and seen by nobody.
_UNSEEN = "\u00ad\u200b"
_DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
_ENDS_IN_A_PRICE = re.compile(r"[$€£¥₹₩₽]\s*[0-9][0-9.,]*$")


def _run_together(word: str) -> str:
    """The pattern of one word of a name that may run over a join, but never between two letters or digits (#349).

    "08:00," is "08:00" and "," on the page. "10" is not "1" beside "0", nor "AFirst" "A" beside "First". A dash
    is not joined to what is beside it: alone it is how a page says that a value is empty.
    """
    out = ""
    for before, char in zip(" " + word, word, strict=False):
        apart = (before.isalnum() and char.isalnum()) or before in _DASHES or char in _DASHES
        out += (f"{_RUN}?" if out and not apart else "") + re.escape(char)
    return out


def _spelling(name: str, pieces: list[str]) -> re.Pattern[str] | None:
    """``name`` as a page whose text comes in ``pieces`` (``says.py``) spells it, or None when the pieces do not say it.

    They are read twice. First a word apart (#313): a space of the name is a space of the page or a join, where the
    page's text may have none ("A", "First message"). Then, for a name that says none where a run of text has a
    join, run together ("08:00", ", every day"; ``_run_together``). The name has to be whole words of that, and a
    number in it the whole number the page shows: "Item 1" is not in "Item", "10", nor "$1" in "$1", ",200". A price
    goes on in a next piece of digits only: "$5" is not in "$5", "0", and is in "$5", "2 left".

    The answer is looked for in the text of every element of the role, "AFirst messagePin", which does not say where
    a word ends. So its edges are the strictest this element fits: `hidden` passes on what is not found.
    """
    read = ""
    for piece in pieces:
        text = re.sub(r"\s+", " ", re.sub(f"[{_JOINS}{_UNSEEN}]", "", piece))
        if text:
            read += (_RUN if read else "") + text
        elif not piece:
            read += _APART
    read = re.sub(
        f"[ {_JOINS}]*[{_JOINS}][ {_JOINS}]*",
        lambda join: (" " if " " in join.group() else "") + (_APART if _APART in join.group() else _RUN),
        read,
    )
    words = re.sub(f"[{_UNSEEN}]", "", name).split()
    if not words:
        return None
    first, last = word_edges(" ".join(words))
    begins, ends = words[0][0] in "0123456789", words[-1][-1] in "0123456789"
    whole = last + (f"(?!{_RUN}?[.,]{_RUN}?[0-9])" if ends else "")
    if _ENDS_IN_A_PRICE.search(" ".join(words)):
        whole += f"(?!{_RUN}[0-9][0-9.,]*(?:[{_JOINS}]|$))"
    between = f"[\\s{_JOINS}]+"
    found = re.search(first + between.join(re.escape(word) for word in words) + whole, read, re.IGNORECASE)
    if found is None:
        first_whole = first + (f"(?<![0-9]{_RUN})" if begins else "")
        whole += f"(?!{_RUN}[0-9])" if ends else ""
        found = re.search(first_whole + between.join(_run_together(word) for word in words) + whole, read, re.IGNORECASE)
    if found is None:
        return None
    raw = "".join(pieces)
    unseen, space, body = "", r"\s", ""
    if re.search(f"[{_UNSEEN}]", raw):
        unseen, space = f"[{_UNSEEN}]*", f"[\\s{_UNSEEN}]"
    for i, part in enumerate(re.split(f"([\\s{_JOINS}]+)", found.group())):
        if i % 2:
            body += space + ("*" if re.search(f"[{_JOINS}]", part) else "+")
        else:
            body += unseen.join(for_the_browser(char) for char in part)
    if found.end() == len(read) or read[found.end()] in _JOINS:
        last = ""  # a button or a badge may be put after it, or change
    for before in (first, "(?<![0-9])" if begins else "", ""):
        for after in ("(?![.,]?[0-9])", "(?![0-9])", "") if ends else ("",):
            spelled = re.compile(before + body + last + after, re.IGNORECASE)
            if spelled.search(raw):
                return spelled
    return None


async def _says_in_pieces(page: Page, loc: Locator) -> bool:
    """Whether an element on the page says ``loc``'s name when it is read piece by piece (``_as_read``)."""
    if not (loc.role and loc.name) or loc._spelled is not None:  # noqa: SLF001
        return False
    read = await says.pieces(page.get_by_role(cast(Any, loc.role)), loc.role)
    return any(_spelling(loc.name, pieces) is not None for pieces in read)


async def _as_read(page: Page | PWLocator, loc: Locator, *, hidden: bool = False, among: PWLocator | None = None) -> Locator:
    """``loc``, with how the page spells its name when the words sit in neighbouring elements (#313).

    ``<li><strong>A</strong><span>First message</span><button>Pin</button></li>`` is "A First message" to a
    person and to the model that drafted the check, and "AFirst messagePin" as the page's own text. Only when
    the name finds nothing as it is: the elements of the role are read piece by piece, and the first that
    says the name gives the spelling ``_locate`` then looks for. The spelling is of the name alone, so the
    item is still the one found after its button or its badge changes. Elements spelled the same stay several.
    ``page`` may be the element ``loc`` is looked for in (#415). With ``among``, only what is one of those is read.
    Raises when the page cannot be read: it changed under the read, and the caller's wait tries again, or it
    never can be (#462). That the name is not there would be a proof for `hidden`.
    """
    if not (loc.role and loc.name) or loc._spelled is not None or loc._whole:  # noqa: SLF001 - the model's own notes to the replay
        return loc
    if loc.role == ITEM:
        if await _locate(page, loc, hidden=hidden).count() > 0:
            return loc
        for one in _by_their_roles(loc):
            read = await _as_read(page, one, hidden=hidden, among=among)
            if read._spelled is not None:  # noqa: SLF001
                return read.model_copy(update={"role": ITEM})
        return loc
    named, of_role = _locate(page, loc, hidden=hidden), page.get_by_role(cast(Any, loc.role), include_hidden=hidden or None)
    if among is not None:
        named, of_role = named.and_(among), of_role.and_(among)
    if await named.count() > 0:
        return loc
    read = await says.pieces(of_role, loc.role, reads="all" if hidden else "seen")
    for pieces in read:
        spelled = _spelling(loc.name, pieces)
        if spelled is not None:
            found = loc.model_copy()
            found._spelled = spelled  # noqa: SLF001
            return found
    return loc


async def _as_a_step_reads(page: Page | PWLocator, loc: Locator) -> Locator:
    """``_as_read`` for a step, which may read only an item that way.

    A step acts on what it finds at once, and what a control is called in pieces is often another control: "Save" is in "Save",
    "3", and "Delete" in "Delete", "all". So a control has to have the name as it is, and is waited for until it does.
    """
    return await _as_read(page, loc) if loc.role in _ITEM_ROLES else loc


# What an element says, on one line: how a row that is drawn anew is told from one that stood beside it.
_SAYS = """const one = (text) => (text || "").replace(/\\s+/g, " ").trim();
  const says = (el) => one(["aria-label", "aria-labelledby", "title"].map((key) => el.getAttribute(key)).join(" ") + " " + el.textContent);"""
_SAYS_JS = f"(el) => {{ {_SAYS} return says(el); }}"
# What each element says that must not be taken when it is the one left, with a number: 0 for one that only holds the name
# while one in sight is called just that, else how many rows of its list the name fitted. Called just that is one of
# ``called``, or one that has the name as a text of its own beside a button or a price, in one piece or in several (#313).
# Rows of one list have the same parent, or are in list items or table rows that have. A dialog or a message is no row.
_OTHERS_JS = f"""(found, [called, name]) => {{
  {_SAYS}
  const bare = (text) => text.replace(/\\s+/g, "").toLowerCase();
  const just = (el) => {{
    if (!name) return false;
    const texts = [], walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) texts.push(bare(walk.currentNode.data));
    return texts.some((_, i) => {{
      let run = "";
      while (i < texts.length && run.length < bare(name).length) run += texts[i++];
      return run === bare(name);
    }});
  }};
  const inSight = (el) => {{  // as the driver has it for `_within`: with a box that has a size, or none of its own
    const box = el.getBoundingClientRect();
    return el.checkVisibility({{ visibilityProperty: true }}) && box.width * box.height > 0 || getComputedStyle(el).display === "contents";
  }};
  if (!called.every((el) => el.isConnected)) return [];
  const named = found.filter((el) => called.includes(el) || just(el)), own = named.map(says);
  const seen = (called.some(inSight) ? called : found).filter(inSight);
  const so = seen.filter((el) => named.includes(el));
  const longer = so.length ? found.filter((el) => !named.includes(el)).map(says).filter((said) => !own.includes(said)) : [];
  const rows = (so.length ? so : seen).filter((el) => !el.matches("dialog, [role=dialog], [role=alertdialog], [role=alert], [role=status]"));
  const lists = new Map(), put = (row) => lists.set(row.parentNode, (lists.get(row.parentNode) ?? new Set()).add(row));
  const item = (el) => el.closest("li, tr, [role=listitem], [role=row]") ?? el;
  for (const el of rows) {{ put(el); put(item(el)); }}
  const beside = (el) => Math.max(lists.get(el.parentNode).size, lists.get(item(el).parentNode).size);
  return [...longer.map((said) => [said, 0]), ...rows.filter((el) => beside(el) > 1).map((el) => [says(el), beside(el)])];
}}"""


class _Looks:
    """The looks of one step for its target inside what it is ``within``, until it can act or its time is over (#372).

    A look is what a step that began now would do, with what the earlier ones saw held against it, because the page
    may be between two states: it does not take the one of several that is drawn first, nor another element for one
    that went away. Where the target is looked for is ``_within_again``'s to say: here, not there, or several.

    The step has the time it had: ``timeout`` ms for the element to come, and from then on ``timeout`` ms for all the
    rest, however often the element is drawn anew. A cold server is slow at both, the row and the page its link opens.
    """

    def __init__(self, step: Step, timeout: float) -> None:
        assert step.target is not None and step.target.within is not None
        self.action, self.target, self.timeout, self.box = step.action, step.target, timeout, _may_be_a_box(step)
        self.ends = time.monotonic() + timeout / 1000
        self.came = False  # what the target is `within` was there
        self.exactly = False  # the target was in sight, called exactly what the check says
        self.others: dict[str, int] = {}  # kept for `_within_again`
        self.patience = Patience()
        self.several: ScopeNotOne | None = None
        self.several_from: float | None = None
        self.several_at = 0.0

    def over(self) -> bool:
        return time.monotonic() >= self.ends

    def left(self) -> float:
        """The rest of the step's time in ms; never 0, which the driver takes for no limit."""
        return max(1.0, (self.ends - time.monotonic()) * 1000)

    async def wait(self, page: Page) -> tuple[PWLocator, list[PWLocator]]:
        """The first ``look`` that finds something to act on; when the time is over, the reason of the last one."""
        while True:
            try:
                return await self.look(page)
            except Exception as exc:  # not there yet, or the page was replaced under the look
                if isinstance(exc, OutOfTime):  # of a question; that the step's own time is over is another one
                    self.patience.grows_after(_short(exc))
                now = time.monotonic()
                lasting = self.several_from is not None and now - self.several_from >= self.timeout / 1000 * _SEVERAL_PART
                if lasting or now >= self.ends or page.is_closed():
                    raise self.told(exc) from None
            await asyncio.sleep(0.1)

    async def look(self, page: Page, *, to_act: bool = True) -> tuple[PWLocator, list[PWLocator]]:
        """The target and the elements of that name a person sees; raises why there is nothing to act on."""
        matched: list[PWLocator] = []
        scope, problem, missing = await _within_again(page, self.target, self.others, self.patience)
        now = time.monotonic()
        if scope is None and not missing:
            self.several, self.several_at = ScopeNotOne(problem, missing=False), now
            self.several_from = self.several_from if self.several_from is not None else now
            raise self.several
        self.several_from = None
        if scope is None:
            raise ScopeNotOne(problem, missing=True)
        if self.several is not None and now - self.several_at < _ALONE_SECONDS:
            raise self.several
        if not self.came:
            self.came, self.ends = True, now + self.timeout / 1000
        if self.action == "upload":  # a file input is very often not visible
            target = _locate(scope, self.target)
        else:
            target, matched, exact = await _step_target(scope, self.target, exactly=self.exactly, box=self.box)
            self.exactly = self.exactly or exact
        if not await target.count() or (to_act and not await self._usable(target, matched)):
            raise self._timed_out()
        return target, matched

    async def _usable(self, target: PWLocator, matched: Sequence[PWLocator]) -> bool:
        """Whether the driver would act on ``target`` now, as far as a look can tell. What covers it, it finds out itself."""
        if self.action in ("press", "upload"):
            return True
        if self.action in ("check", "uncheck") and await _ticked(target, self.patience) == (self.action == "check"):
            return True  # nothing to click, so it may be locked, or drawn by its label
        # Asked of the locator: the driver asks an element that a new page took away without a time limit.
        return bool(matched) and (self.action == "hover" or await target.is_enabled(timeout=min(self.patience.ms, self.left())))

    async def tick(self, page: Page, el: ElementHandle, *, clicked: bool) -> None:
        """Tick or untick a box with one click at most (``_click_box``); one drawn anew is read in the row as it is now."""

        async def drawn_now() -> bool | None:
            try:
                return await _ticked((await self.look(page, to_act=False))[0], self.patience)
            except Exception:  # not there, or replaced under the look
                return None

        await _click_box(el, self.action, self.ends, str(self._timed_out()), drawn_now, self.patience, clicked=clicked)

    def told(self, exc: Exception) -> Exception:
        """``exc``; for a time that ran out with the whole of it, not with what the last look had left."""
        if isinstance(exc, _Unticked):
            return exc
        return self._timed_out() if _had_left(exc) or _short(exc).endswith("ms exceeded.") else exc

    def _timed_out(self) -> Exception:
        return _NotDone(f"Locator.{self.action}: Timeout {self.timeout:.0f}ms exceeded.")


async def _tick(box: PWLocator, action: str, timeout: float, *, of: float, clicked: bool) -> None:
    """Tick or untick a box that is in no row the check names; what fails is said as the driver's own ``check`` says it.

    ``timeout`` is what is left ``of`` the time of the step, in ms. A time that ran out is said with all of it.
    """
    ends, ran_out, patience = time.monotonic() + timeout / 1000, f"Locator.{action}: Timeout {of:.0f}ms exceeded.", Patience()
    while True:
        try:
            el = await box.element_handle(timeout=max(1.0, (ends - time.monotonic()) * 1000))
            return await _click_box(el, action, ends, ran_out, lambda: _ticked(box, patience), patience, clicked=clicked)
        except _NotDone:
            raise
        except Exception as exc:
            if _had_left(exc) and time.monotonic() < ends:
                continue  # drawn anew before its click
            said = _short(exc)
            raise _NotDone(ran_out if said.endswith("ms exceeded.") else re.sub(r"^\w+\.\w+: ", f"Locator.{action}: ", said)) from _Log(str(exc))


async def _click_box(
    box: ElementHandle, action: str, ends: float, ran_out: str, drawn_anew: Callable[[], Awaitable[bool | None]], patience: Patience, *, clicked: bool
) -> None:
    """Click a box that is not as ``action`` wants it, once, and read it until it is or the step's time is over (#372, #387).

    The driver's ``check`` of a name looks once, right after the click: an app that ticks the box when its server has
    answered failed. And it clicks again when the page drew the box anew meanwhile, so that app was asked several times.
    Its ``check`` of one element clicks once, and its log says whether the page got that click: what lay over the box for
    a moment may have taken it.

    That element is read as long as it is on the page: its name may say what the next click does ("Unselect row"), and
    another box may have the old name now. ``drawn_anew`` reads the one that came in its place. ``clicked``: the box had
    its click already, on the page that this one came in place of. A page that gives no answer in time is asked again, and
    waited for longer, also when the time is over by then: the click was made, and only what came of it is not read yet.
    """
    if not clicked:
        try:
            drawn = await label_to_click(box, action, ends)
            left = max(1.0, (ends - time.monotonic()) * 1000)
            if drawn is None:
                return await (box.check if action == "check" else box.uncheck)(timeout=left)
            label, at = drawn
            await label.click(position=at, timeout=left)
        except Exception as exc:
            if _CLICKED not in _log_lines(exc):
                raise
    on: bool | None = None
    while True:
        waited = patience.ms
        on = await _ticked(box, patience, on)
        if on is None:
            on = await drawn_anew()
        if on == (action == "check"):
            return
        if time.monotonic() >= ends and patience.ms == waited:
            raise _Unticked(ran_out if on is None else f"Locator.{action}: Clicking the checkbox did not change its state", read=on is not None)
        await asyncio.sleep(0.1)


async def _ticked(box: PWLocator | ElementHandle, patience: Patience, said: bool | None = None) -> bool | None:
    """Whether the box is ticked now; None when there is none to read. What it ``said`` last stands when no answer comes in time."""

    async def read() -> bool | None:  # the driver waits for a name that is not on the page: that is no slow answer
        return None if hasattr(box, "count") and not await cast("PWLocator", box).count() else await box.is_checked()

    asking = await answered(read(), patience.ms / 1000)
    if not asking.done():
        patience.grow()
        return said
    return asking.result() if not asking.exception() else None


def _may_be_a_box(step: Step) -> bool:
    """Whether a step presses what can be a checkbox or a radio button, as far as the check says: the app may hide it (``drawn.py``)."""
    if step.target is None or step.action not in ("check", "uncheck", "click"):
        return False
    return step.action != "click" or step.target.role in ("checkbox", "radio", "switch") or bool(step.target.label or step.target.test_id)


async def _click(on: PWLocator | ElementHandle, timeout: float, *, box: bool) -> None:
    """One click. ``box``: it may be a checkbox that the app hides and draws with its label, which is clicked then (#517)."""
    if not box:
        return await on.click(timeout=timeout)
    ends = time.monotonic() + timeout / 1000

    def left() -> float:
        return max(1.0, (ends - time.monotonic()) * 1000)

    while True:
        el = await cast("PWLocator", on).element_handle(timeout=left()) if hasattr(on, "element_handle") else cast("ElementHandle", on)
        drawn = await label_to_click(el, "click", ends)
        if drawn is None:
            return await on.click(timeout=left())
        label, at = drawn
        try:
            return await label.click(position=at, timeout=left())
        except Exception as exc:
            if el is on or not _had_left(exc) or time.monotonic() >= ends:
                raise


_SEVERAL_ROWS = "\x00several rows"  # in the memory of `_within_again`: no element says that


async def _within_again(page: Page, loc: Locator, others: dict[str, int], patience: Patience) -> tuple[Page | PWLocator | None, str, bool]:
    """``_within`` for a step that looks more than once, with ``others`` for its memory, empty at the first look (#372).

    What is alone now need not be what is meant. An element that is called just what the check says may go away while
    the step waits, and one with a longer name that stood beside it ("Car loan (closed)" for "Car loan") is another
    item. Of several rows of one list that the check fits, one that is left is not told from one that went: a wrong
    app that drops "Milk (1)" beside "Milk shake (3)" would have the step go on in the wrong one.
    """
    if loc.within is not None:
        others |= await _others(page, loc.within)
    scope, problem, missing = await _within(page, loc, patience)
    if loc.within is not None and loc.within.role == ITEM:
        if scope is None and not missing and anyitem.was_several(page, loc.within):
            others |= {_SEVERAL_ROWS: 2}
        elif scope is not None and _SEVERAL_ROWS in others:
            return None, f"several rows were called {loc.within.name}, and one is left: nothing tells which one is meant", False
    if loc.within is None or scope is None or not others:
        return scope, problem, missing
    rows = others.get(await cast("PWLocator", scope).evaluate(_SAYS_JS, timeout=patience.ms))
    said = loc.within.alone()
    if rows is None:
        return scope, problem, missing
    if rows:
        return None, f"{said} matched {rows} rows of one list, and one is left; write the whole name of the one that is meant", False
    return None, f"no {said} on the page to look in", True


async def _others(page: Page, loc: Locator) -> dict[str, int]:
    """What the elements say that ``loc`` finds and does not mean, as far as this look can tell (``_OTHERS_JS``).

    "Milk" with a button beside it is called just that, though nothing on the page is exactly "Milk". Of two such
    elements in different places neither is another one: under a dialog called "Car loan" the page keeps the row "Car
    loan" with its button, and that row is the one meant once the dialog has closed.
    """
    scope = await _as_read(page, loc)
    held, exact = _locate(page, scope), _locate_exact(page, scope)
    if loc.under:  # one that is not under that heading is not taken for it, and says nothing of those that are (#350)
        there = f"xpath={item_xpath(loc.under)}"
        found_as = _FOUND_AS.get(page, {}).get(loc.describe())
        if found_as == "boxes" or (found_as is None and not (await _told_under((await _as_written(page, loc))[0], loc.under))[0]):  # as `_under`
            held = held.or_(_in_boxes(page, loc, held))
        held, exact = held.locator(there), exact.locator(there) if exact is not None else None
    called = await exact.element_handles() if exact is not None else []
    name = loc.name or loc.text or loc.label or loc.placeholder
    return dict(await held.evaluate_all(_OTHERS_JS, [called, name]))


class _Log(Exception):
    """The driver's own words, behind an error that says it in ours."""


def _was_made(action: str, exc: Exception, begun: bool) -> bool | None:
    """Whether a step that failed while another page was on its way was made, and only that page was waited for.

    None when it cannot be told: the step has failed then, for made twice it could do its work twice, and taken for made
    it could pass a check whose step never was. ``begun`` is whether the driver was told to act. The log of a time that ran
    out says the rest, by whole lines: the element as the page has it is in it too, on a line of its own.
    """
    if not begun:
        return False
    if isinstance(exc, _Unticked):
        return True
    log = _log_lines(exc)
    if action == "upload" or not _short(exc).endswith("ms exceeded."):
        return None
    if action == "press":
        return _was_sent(action, exc)
    if _CLICKED in log:
        return True
    return None if _SENT in log else False


def _was_sent(action: str, exc: Exception) -> bool:
    """Whether the driver sent the click or the key before the step failed, and does not say that something else took it.

    Enough for a sign-in, which is tried once and judged by what the page shows then: the page was too busy to answer (#580), or the
    one that comes next takes longer than a step has (#337). Not for a check, which it could pass though its step never was. The
    driver is never told not to wait (``no_wait_after``): it does not say then that a cover took the click, and makes none again (#543).
    """
    log = [line for line in _log_lines(exc) if line]
    if action == "press":
        return any(line.startswith("elementHandle.press(") for line in log)
    return _CLICKED in log or log[-1] == _SENT


_SENT = "performing click action"  # the driver sends the pointer, the press and the release at once
_CLICKED = "click action done"  # as the driver's log says it, on a line of its own, once the page has the click


def _log_lines(exc: BaseException) -> list[str]:
    """What the driver says of a step, line by line: its error and its log, where a line that repeats begins with "2 × "."""
    return [re.sub(r"^\d+ × ", "", line.strip(" -")) for line in f"{exc}\n{exc.__cause__ or ''}".splitlines()]


class _NotDone(Exception):
    """A step that did not take effect, in the words the driver has for it."""


class _Unticked(_NotDone):
    """A box had its click, one, and does not say what the step asks for. ``read``: it says the other; else none could be read."""

    def __init__(self, said: str, *, read: bool) -> None:
        super().__init__(said)
        self.read = read


class _OutOfTime(Exception):
    """The time of a step ran out, said with all it had. The driver's own words, which say how far it got, are the cause."""


class _NeverCame(_OutOfTime):
    """The time of a step ran out, and nothing its target names had come."""


class InsteadNotDone(Exception):
    """The press of ``control``, for something nothing on the page is called (``instead.py``), did not take effect."""

    def __init__(self, exc: Exception, control: PWLocator) -> None:
        super().__init__(_short(exc))
        self.control = control


def _ran_out(exc: Exception, action: str, timeout: float) -> str:
    """What a time that ran out is said with: all the step had, not what was left of it, so two equal failures read equal; else ''."""
    return f"Locator.{action}: Timeout {timeout:.0f}ms exceeded." if _short(exc).endswith("ms exceeded.") else ""


class _Left(Exception):
    """The element a look gave had left the page before the step did anything to it."""


def _had_left(exc: BaseException) -> bool:
    """Whether the driver says that the element it was given had left the page, so that nothing was done to it.

    For a click, a hover, a key, a text and an option it finds that out before it acts, and not after. The first line
    only: what follows is its log, with text of the page.
    """
    return isinstance(exc, _Left) or _short(exc).endswith(": Element is not attached to the DOM")


async def _act(on: PWLocator | ElementHandle, action: str, value: str, timeout: float, *, signs_in: bool = False, box: bool = False, twice: bool = False) -> None:
    """One action of a step. ``signs_in``: what was sent is made (``_was_sent``). A box: ``_click_box``, ``_click``. ``twice``: a double click."""
    if action == "click" and twice:
        await on.dblclick(timeout=timeout)
    elif action in ("click", "press"):
        try:
            await (_click(on, timeout, box=box) if action == "click" else on.press(value, timeout=timeout))
        except Exception as exc:
            if not signs_in or not _was_sent(action, exc):
                raise
    elif action == "fill":
        await on.fill(value, timeout=timeout)
    elif action == "select":
        await on.select_option(value, timeout=timeout)
    elif action == "hover":
        await on.hover(timeout=timeout)


async def _found(page: Page, loc: Locator) -> PWLocator:
    """Every element ``loc`` names, inside what it is ``within``; none when that is not one element."""
    scope, _problem, _missing_scope = await _within(page, loc)
    return _locate(scope, await _as_a_step_reads(scope, loc)) if scope is not None else page.locator(_NOWHERE)


async def _target_shows(page: Page, loc: Locator) -> bool:
    """Whether a person could see an element ``loc`` names on the page now."""
    found = await _found(page, loc)
    return await _any_visible(found, await found.count())


class _UnderWay:
    """The requests of a page that are under way, to tell a page that is still being compiled from one that is there."""

    _CODE = ("document", "script", "stylesheet")

    def __init__(self, page: Page) -> None:
        self._page = page
        self._began: dict[Any, float] = {}
        self._last = self._last_code = self._document_at = float("-inf")
        self._document: Any = None  # the page being opened in place of this one
        page.on("request", self._begins)
        page.on("requestfinished", self._ends)
        page.on("requestfailed", self._ends)

    def _begins(self, request: Any) -> None:
        if request.resource_type == "eventsource":
            return  # stays open for as long as the page does
        if request.resource_type == "document" and request.frame == self._page.main_frame:
            self._began.clear()  # another page: the browser does not always say that what the last one asked ended
            self._document, self._document_at = request, time.monotonic()
        self._began[request] = time.monotonic()
        self._note(request, 0.0)

    def _ends(self, request: Any) -> None:
        if request is self._document:
            self._document, self._document_at = None, time.monotonic()
        began = self._began.pop(request, None)
        if began is not None:
            self._note(request, time.monotonic() - began)

    def _note(self, request: Any, took: float) -> None:
        self._last = time.monotonic()
        if request.resource_type in self._CODE or took >= _SLOW_ANSWER:
            self._last_code = self._last

    def opening(self, since: float | None = None) -> bool:
        """Another page is on its way; with ``since``, also for a moment after it and the last one, as one may follow."""
        moment = since is not None and time.monotonic() - max(since, self._document_at) < _SILENT
        return self._document is not None or moment

    def silent(self, since: float) -> bool:
        """Nothing under way, and nothing for a moment after ``since`` and the last request."""
        return not self._began and time.monotonic() - max(since, self._last) >= _SILENT

    def compiling(self, seconds: float | None = None) -> bool:
        """Code or a slow answer is on its way, or came within ``seconds`` (``_SILENT``). A page that polls has neither."""
        now = time.monotonic()
        return now - self._last_code < (_SILENT if seconds is None else seconds) or any(
            request.resource_type in self._CODE or now - began >= _SLOW_ANSWER for request, began in self._began.items()
        )


async def _opened(page: Page, seconds: float, under_way: _UnderWay) -> bool:
    """Wait for the page a click or key press opens, at most ``seconds``; False when it is still on its way then."""
    started = time.monotonic()
    while time.monotonic() - started < seconds and under_way.opening(started) and not page.is_closed():
        await asyncio.sleep(0.1)
    return not under_way.opening()


def _sets_it_again(check: Check, n: int) -> bool:
    """Whether step ``n`` sets the field that the step before it set: as fast as two presses, since a late answer is what it may be about."""
    before, step = check.steps[n - 2] if n > 1 else None, check.steps[n - 1]
    if before is None or before.action not in _SETS_A_FIELD or before.target is None or step.target is None:
        return False
    return before.target.describe() == step.target.describe()


async def _first_page(page: Page, target: Locator, seconds: float, under_way: _UnderWay) -> None:
    """Wait until a page that a dev server is still compiling shows ``target``, at most ``seconds`` (#337).

    Seen on a real app: ``load`` had fired, the page was blank until its modules were compiled, and the
    sign-in gave up on its first field after a step's 3 s. Only a page that is still coming is waited for, so
    that broken steps are said soon: one that shows something and is quiet is there, and after
    ``SIGN_IN_QUIET_SECONDS`` only one whose code or answers are still on their way is waited for, whatever it
    shows meanwhile (a splash). Not told from that: a page that holds one request open for good.
    Nothing is decided here: the step that follows finds its element or fails as it would have.
    """
    started = time.monotonic()
    while (waited := time.monotonic() - started) < seconds and not page.is_closed():
        try:
            if await _target_shows(page, target):
                return
            shows = bool(await page.evaluate(_SHOWS_SCRIPT))
        except Exception:  # noqa: BLE001 - the page is being loaded again, as Vite does after it compiled
            shows = False
        if (shows and under_way.silent(started)) or (waited >= SIGN_IN_QUIET_SECONDS and not under_way.compiling()):
            return
        await asyncio.sleep(_FIRST_PAGE_POLL)


async def _missing(page: Page, loc: Locator) -> tuple[str, str]:
    """A target that was not found, in the check's words, and the closest things there: in its scope, or the scope itself."""
    scope, problem, _missing_scope = await _within(page, loc)
    if scope is None and loc.within is not None and loc.within.under:
        return loc.within.describe(), problem  # the item may well be on the page, and not under that heading
    if scope is None and loc.within is not None:
        return loc.within.describe(), await describe_missing(page, loc.within)
    return loc.describe(), await describe_missing(page, loc, None if scope is page else cast("PWLocator", scope))


def _by_their_roles(item: Locator) -> list[Locator]:
    """An ``item`` as each of the roles that the items of a list have."""
    return [item.model_copy(update={"role": role}) for role in ITEM_ROLES]


# What may follow a name without making it another one: "Payment amount (USD)", "Payment amount *".
_A_UNIT = r"\s*(?:\([^()]{1,20}\))?[\s:*]*"
_INSTEAD_OF_A_TEXT_BOX = ("spinbutton", "searchbox")


def _typed_into(page: Page | PWLocator, loc: Locator, of_its_role: PWLocator, *, hidden: bool = False) -> PWLocator:
    """``of_its_role``, what ``loc`` names, and for a text box that is not there the number or search field that is called so (#619).

    A browser calls ``<input type=number>`` a spinbutton, and whoever wrote the check before the field was built could not
    know. Only where no text box has the name, and only under that very name: "Search by title" is no "Title". So a check that
    finds its text box means the same field as ever.
    """
    if loc.role != "textbox" or not loc.name or loc._spelled is not None:  # noqa: SLF001
        return of_its_role
    called = re.compile(rf"^\s*{for_the_browser(loc.name)}{_A_UNIT}$", re.IGNORECASE)
    holds = getattr(page, "page", None)  # the page of an element
    whole, inside = cast("Page", holds or page), cast("PWLocator", page) if holds else page.locator("html")
    unseen = hidden or None
    without = inside.filter(has_not=whole.get_by_role("textbox", name=whole_words(loc.name), include_hidden=unseen))
    return reduce(lambda found, role: found.or_(without.get_by_role(cast(Any, role), name=called, include_hidden=unseen)), _INSTEAD_OF_A_TEXT_BOX, of_its_role)


def _locate(page: Page | PWLocator, loc: Locator, *, hidden: bool = False, reads: says.Reads = "seen") -> PWLocator:
    """The elements ``loc`` names on ``page``, or inside an element when ``page`` is one. ``loc.within`` is not read here.

    An element looked for by its role is one a person can get at: the driver leaves out what is hidden, and what it says is
    what a person sees of it (``says.py``). ``hidden`` takes that in too, and ``reads`` says how much of an element's text
    counts, to say why nothing was found; nothing is acted on or read that way.
    """
    if loc.role == ITEM:
        first, *more = [_locate(page, one, hidden=hidden, reads=reads) for one in _by_their_roles(loc)]
        return reduce(lambda found, other: found.or_(other), more, first)
    if loc._whole and (called := _locate_exact(page, loc, hidden=hidden)) is not None:  # noqa: SLF001
        return called
    if loc.role:
        role = cast(Any, loc.role)
        of_role = page.get_by_role(role, include_hidden=hidden or None)
        if not loc.name:
            return of_role
        # The accessible name wins over visible text (aria-label="Delete Buy milk"
        # on a button showing "×"). A check naming what the user *sees* should
        # still find it, so a role element whose visible text matches counts too.
        # The name is matched as whole words (#298): "Save A" is not in "Unsave A", nor "Save" in "Saved".
        words, reads = whole_words(loc.name), "all" if hidden else reads
        if loc._spelled is not None:  # noqa: SLF001 - its words sit in neighbouring elements (#313)
            return of_role.locator(says.selector(loc.role, loc.name, loc._spelled, reads=reads))  # noqa: SLF001
        by_name = page.get_by_role(role, name=words, include_hidden=hidden or None).locator(says.selector(loc.role, loc.name, words, reads=reads, named=True))
        return _typed_into(page, loc, by_name.or_(of_role.locator(says.selector(loc.role, loc.name, words, reads=reads))), hidden=hidden)
    if loc.text:
        return page.get_by_text(loc.text)
    if loc.label:
        return page.get_by_label(loc.label)
    if loc.placeholder:
        return page.get_by_placeholder(loc.placeholder)
    if loc.test_id:
        return page.get_by_test_id(loc.test_id)
    assert loc.css is not None
    return page.locator(loc.css)


def _locate_exact(page: Page | PWLocator, loc: Locator, *, hidden: bool = False) -> PWLocator | None:
    """The elements whose name or text is exactly what ``loc`` says, or None when ``loc`` names no text."""
    if loc.role == ITEM:
        each = [found for one in _by_their_roles(loc) if (found := _locate_exact(page, one)) is not None]
        return reduce(lambda found, other: found.or_(other), each[1:], each[0]) if each else None
    if loc.role and loc.name and loc._spelled is not None:  # noqa: SLF001 - nothing is called exactly that
        return None
    if loc.role and loc.name:
        role = cast(Any, loc.role)
        whole = re.compile(rf"^\s*{for_the_browser(loc.name)}\s*$")
        reads: says.Reads = "all" if hidden else "seen"
        by_name = page.get_by_role(role, name=loc.name, exact=True, include_hidden=hidden or None)
        by_name = by_name.locator(says.selector(loc.role, loc.name, whole, reads=reads, named=True))
        of_its_role = by_name.or_(page.get_by_role(role, include_hidden=hidden or None).locator(says.selector(loc.role, loc.name, whole, reads=reads)))
        return _typed_into(page, loc, of_its_role, hidden=hidden)
    if loc.text:
        return page.get_by_text(loc.text, exact=True)
    if loc.label:
        return page.get_by_label(loc.label, exact=True)
    if loc.placeholder:
        return page.get_by_placeholder(loc.placeholder, exact=True)
    return None


def _holds_letters(page: Page | PWLocator, loc: Locator) -> PWLocator | None:
    """The elements of the role whose name or text has ``loc``'s name anywhere in it, also inside a word; None for a target with no role and name."""
    if not (loc.role and loc.name):
        return None
    role = cast(Any, loc.role)
    return page.get_by_role(role, name=loc.name).or_(page.get_by_role(role).locator(says.selector(loc.role, loc.name)))


# What an element is called: as near to its accessible name as its own attributes say it, and never what is typed in a field.
_NAME_SCRIPT = f"""(el) => {{
  const chosen = {says.TEXT_JS};
  const text = (node) => (node ? chosen(node) || node.innerText || node.textContent || "" : "").replace(/\\s+/g, " ").trim();
  const ids = (el.getAttribute("aria-labelledby") || "").split(/\\s+/).filter(Boolean);
  const labels = ids.map((id) => text(document.getElementById(id))).join(" ").trim();
  let own = text(el);
  if (el.nodeName === "INPUT" && ["submit", "button", "reset"].includes(el.type)) own = el.value;
  else if (["INPUT", "SELECT", "TEXTAREA"].includes(el.nodeName)) own = Array.from(el.labels || [], text).join(" ") || el.placeholder || "";
  return labels || el.getAttribute("aria-label") || own || el.getAttribute("alt") || el.getAttribute("title") || "";
}}"""
# Of each element: what it is called, whether a person sees it, and whether a step acts on it, in it or around it.
_HOLDERS_JS = f"""(found, target) => found.map((el) => {{
  const called = {_NAME_SCRIPT};
  const box = el.getBoundingClientRect();
  const shown = box.width > 0 && box.height > 0 && el.checkVisibility({{ visibilityProperty: true }});
  const acted = el.contains(target || document.activeElement) || (!!target && (target.contains(el) || target.control === el));
  return [called(el), shown, acted];
}})"""


@dataclass
class _Named:
    """What a check saw of a name it expects to be gone, while its steps ran (#346)."""

    target: Locator
    # What held the name in sight before the first step on this page, each as it is called.
    before: list[str] | None = None
    # Something called exactly that was in sight before a step.
    seen: bool = False
    # A step acted on one called exactly that.
    used: bool = False
    # Called so when a step acted on it, in it or around it.
    acted: set[str] = field(default_factory=set)


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()


def _items_of(check: Check) -> list[Locator]:
    """Each ``item`` that ``check`` looks inside, whatever its role."""
    targets = [step.target for step in check.steps] + [t for e in check.expect for t in (e.target, e.before)]
    inside = [t.within for t in targets if t is not None] + [e.within for e in check.expect]
    return list({one.describe(): one for one in inside if one is not None and one.role == ITEM}.values())


def _expects_gone(exp: Expectation) -> bool:
    """Whether ``exp`` says that no element of a role has a name: ``hidden``, or a count of at most none, on the whole page."""
    target = exp.target
    if target is None or not (target.role and target.name) or target.within is not None or exp.within is not None:
        return False
    return exp.kind == "hidden" or (exp.kind == "count" and exp.max == 0)


async def _called(el: PWLocator, loc: Locator) -> str:
    """What an element is called, as a check would name it: ``button "Unsave A"``. Text from the page: one short line."""
    try:
        said = str(await el.evaluate(_NAME_SCRIPT, timeout=FOR_A_SENTENCE_MS)) if await el.count() else ""
        name = " ".join(masked_first(said).split())
    except Exception:  # noqa: BLE001 - the element went away: its role still says what it was
        name = ""
    return f'{loc.role} "{name[:_NAME_CHARS]}"' if name else f"{loc.role} with another name"


async def _first_seen(loc: PWLocator | None) -> PWLocator | None:
    if loc is None:
        return None
    for i in range(min(await loc.count(), _VISIBILITY_SCAN_LIMIT)):
        if await loc.nth(i).is_visible():
            return loc.nth(i)
    return None


async def _said_unseen(page: Page | PWLocator, loc: Locator) -> str:
    """What of an element says a name that nothing in sight says, for whoever wonders why it was not found (#413); else ''."""
    if not (loc.role and loc.name):
        return ""
    loc = await _as_read(page, loc, hidden=True)
    everywhere = _locate(page, loc, reads="all")
    if not await everywhere.count():
        return ""
    offered = _locate(page, loc, reads="offered")
    if await offered.count():
        return f"an option of a closed dropdown in {await _called(offered.first, loc)} says that"
    return f"a part of {await _called(everywhere.first, loc)} that is not in sight says that"


async def _shown(page: Page | PWLocator, loc: Locator) -> tuple[bool, str]:
    """Whether a person can see what ``loc`` names, and what is said of it.

    As for a step: an element called exactly that is looked at first, and one that only holds the name counts
    when no such element can be seen. For a role and a name the evidence then names the element that stood for
    it, so a pass on a longer name is never silent (#298). An element that holds the name only inside a word
    ("Unsave A" for "Save A") is not that element: it is named beside "no matching element".
    """
    if await _first_seen(_locate_exact(page, loc)) is not None:
        return True, "visible"
    found = _locate(page, loc)
    longer = await _first_seen(found)
    if longer is not None:
        if not (loc.role and loc.name):
            return True, "visible"
        called = await _called(longer, loc)
        same = called.casefold() == f'{loc.role} "{" ".join(loc.name.split())}"'.casefold()
        return True, "visible" if same else f"visible: {called} holds that name"
    if await found.count():
        return False, NOT_VISIBLE
    if unseen := await _said_unseen(page, loc):
        return False, f"{_MISSING}{_ONLY_INSIDE}{unseen}"
    inside = _holds_letters(page, loc)
    if inside is not None and loc.role and await inside.count():
        article = "an" if loc.role[:1] in "aeiou" else "a"
        return False, f"{_MISSING}{_ONLY_INSIDE}{article} {await _called(inside.first, loc)} contains that name"
    return False, _MISSING


async def _expected(page: Page | PWLocator, loc: Locator, *, box: bool = False) -> PWLocator:
    """The element an expectation reads: the first visible one called exactly what ``loc`` says, then the first
    visible one that holds the name, then the first match, so Playwright's own wait applies to one not rendered yet.
    ``box``: a checkbox that a person sees only by its label is a visible one too."""
    exact, held = _locate_exact(page, loc), _locate(page, loc)
    if box:
        return next(iter((await _in_sight(exact, box=True) if exact is not None else []) or await _in_sight(held, box=True)), held.first)
    seen = await _first_seen(exact)
    return seen if seen is not None else await _first_visible(held)


async def control_of(page: Page, step: Step) -> PWLocator | None:
    """The element ``step`` would act on now, for what reads the page beside a check; None when it is not there."""
    if step.target is None:
        return None
    scope, _why, _missing = await _within(page, step.target)
    if scope is None:
        return None
    _first, matched, _called_so = await _step_target(scope, step.target, box=_may_be_a_box(step))
    return (await came_last(page, matched) if scope is page else None) or next(iter(matched), None)


async def _in_sight(found: PWLocator, *, box: bool) -> list[PWLocator]:
    """What a person sees of ``found``. ``box``: when that is nothing, the checkboxes and radio buttons whose label they see (``drawn.py``)."""
    return await _visible(found) or ([found.nth(i) for i in (await by_their_labels(found))[:_VISIBILITY_SCAN_LIMIT]] if box else [])


async def _visible(loc: PWLocator) -> list[PWLocator]:
    count = await loc.count()
    return [loc.nth(i) for i in range(min(count, _VISIBILITY_SCAN_LIMIT)) if await loc.nth(i).is_visible()]


def _filled_in(check: Check) -> list[str]:
    """The values of the ``${NAME}`` that ``check`` types: what its page says back is masked by them."""
    from contexer.config.project import for_a_sign_in  # it imports checks.py

    known = for_a_sign_in()
    return [known[name] for name in check.secrets() if name in known]


async def _seen_as(page: Page, exp: Expectation) -> list[PWLocator]:
    """Every element a person can see that the target of ``exp`` names, also those that only hold the name."""
    if exp.target is None:
        return []
    scope, _why, _missing = await _within(page, exp.target)
    return await _visible(_locate(scope, await _as_read(scope, exp.target))) if scope is not None else []


async def _is_called_so(page: Page, target: Locator, *, seen: bool = False) -> bool:
    """Whether something on the page, in sight or not, is called what ``target`` says. ``seen``: only what is in sight counts, as it does for
    ``hidden``. A closed dialog with a button of that name says nothing of the one that was pressed."""
    if seen:
        return await _target_shows(page, target) or bool(await (await _seen_without_a_role(page, page, target)).count())
    return bool(await (await _found(page, target)).count() or await _locate(page, target, hidden=True).count())


async def _is_without_its_item(page: Page, pressed: Pressed) -> bool:
    """Whether the element that the step named with a role of its own, and not as an ``item``, is not on the page."""
    within = pressed.within
    return within is not None and within.role != ITEM and not await _locate(page, await _as_read(page, within)).count()


# Whether one of the controls `found` may be of a row that is called as one of `said`, texts in sight, says: what is around the control, up
# to the first block that has such a text too, holds no other item. `names` are those of the other rows, `items` the selector of an item.
# A text that says the name of another row, "Car loan 2" for "Car loan", is that row's.
_MAY_BE_ITS_OWN_JS = """(found, { said, row, names, items }) => {
  const bare = (el) => {  // what stands in two elements is two words
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), parts = [];
    while (walk.nextNode()) parts.push(walk.currentNode.data);
    return parts.join(" ").replace(/\\s+/g, " ").trim().toLowerCase();
  };
  const isLetter = (c) => !!c && /[\\p{L}\\p{N}]/u.test(c);
  const says = (words, name) => {
    for (let at = words.indexOf(name); at >= 0; at = words.indexOf(name, at + 1))
      if (!(isLetter(name[0]) && isLetter(words[at - 1])) && !(isLetter(name[name.length - 1]) && isLetter(words[at + name.length]))) return true;
    return false;
  };
  const own = said.filter((text) => !names.some((name) => name.includes(row) && says(bare(text), name)));
  return found.some((control) => own.some((text) => {
    let inner = control;
    while (inner.parentElement && !inner.parentElement.contains(text)) inner = inner.parentElement;
    const isOfAnother = names.some((name) => says(bare(inner), name)) || (!!items && (inner.matches(items) || !!inner.querySelector(items)));
    return !!inner.parentElement && !isOfAnother;
  }));
}"""


async def _went_with_it(page: Page, control: Locator, pressed: Pressed) -> bool:
    """Whether a ``control`` in sight may stand beside the name of the row that is no more where it was (#437)."""
    within = pressed.within
    assert within is not None
    is_item = within.role == ITEM
    # There it may say more: "Car loan (paid)", "✓ Car loan". Only the rows of an `item` are known by name, so elsewhere no other word may stand with it.
    more = whole_words(pressed.row) if is_item else re.compile(rf"^[^\w(]*{for_the_browser(pressed.row)}\s*(?:\([^()]{{1,20}}\))?[^\w(]*$", re.IGNORECASE)
    said = page.get_by_text(more).filter(visible=True)
    asked = {
        "said": await said.element_handles(),
        "row": " ".join(pressed.row.split()).lower(),
        "names": anyitem.beside(page, within) if is_item else [],
        "items": "" if is_item else {"listitem": "li, [role=listitem]", "row": "tr, [role=row]", "article": "article, [role=article]"}.get(within.role or "", ""),
    }
    return bool(await _locate(page, control).filter(visible=True).evaluate_all(_MAY_BE_ITS_OWN_JS, asked))


async def _gone_with_its_row(page: Page, there: Expectation, pressed: Pressed) -> tuple[str, bool]:
    """What was seen when the control of ``there``, which a step pressed, is gone although its row has no answer; '' when that is not told.
    And whether the row is gone and may stand in another list, with the control.

    The row was deleted, and the page tells that by the rows beside it. Or the page has no such control at all, as when it was the only row.
    """
    assert there.target is not None
    within = pressed.within
    anywhere = there.target.model_copy(update={"within": None})
    if within is not None and within.role == ITEM:
        is_gone = (await anyitem.told(page, within)).state == "missing"
    else:  # no rule of the rows tells of it: other items of the list are drawn
        is_gone = within is not None and await _is_without_its_item(page, pressed) and await _first_seen(_locate(page, Locator(role=within.role))) is not None
    if is_gone:
        if await _went_with_it(page, anywhere, pressed):
            return "", True
        return f'hidden: the row "{pressed.row}" is gone', False
    found = _locate(page, anywhere)
    left = found if there.kind == "count" else found.filter(visible=True)
    if await left.count() or await (await _seen_without_a_role(page, page, anywhere)).count():
        return "", False
    return f"{_MISSING}: nothing on the page is called {anywhere.describe()}", False


async def _in_its_row(page: Page, step: Step) -> InItsRow | None:
    """What ``step`` means when nothing on the page, in sight or not, is called what it says (``instead.py``)."""
    if step.target is None or not may_be_in_a_row(step):
        return None
    try:
        if await _is_called_so(page, step.target):
            return None
        scope, _why, _missing = await _within(page, step.target)
        return await control_in_its_row(page, step.target, cast("PWLocator", scope) if step.target.within is not None else None) if scope is not None else None
    except Exception as exc:  # noqa: BLE001 - the page hangs or is being replaced: it told nothing, and the step fails as it did
        logger.debug("No row looked for %s: %s", step.describe(), _short(exc))
        return None


async def _step_target(page: Page | PWLocator, loc: Locator, *, exactly: bool = False, box: bool = False) -> tuple[PWLocator, list[PWLocator], bool]:
    """The element a step acts on, the visible elements it could have been, and whether they are called exactly that.

    A name in a check is matched as whole words of a name (``checks.py: whole_words``), so a check written from what a
    person sees still finds its button. Seen on a real project: a click on the button named "Upload" pressed "Cancel
    upload", which came first on the page. So an element whose name is exactly what the check says is
    taken before one that only contains it. When several are left, the first is used, as before, and
    all are returned so the result can say so, and where they are (#376). ``exactly``: an earlier look of the step saw
    one called exactly that, so one that only contains the name is another element. ``box``: it may be a checkbox that a
    person sees only by its label.
    """
    exact = _locate_exact(page, loc)
    candidates = await _in_sight(exact, box=box) if exact is not None else []
    if candidates:
        return candidates[0], candidates, True
    found = exact if exactly and exact is not None else _locate(page, loc)
    candidates = await _in_sight(found, box=box)
    if not candidates and not exactly and (spelled := await _as_a_step_reads(page, loc)) is not loc:
        found = _locate(page, spelled)
        # Each by its own words: "Milk", "5" gives the spelling, and "Milky way" has those letters too.
        candidates = [one for one in await _in_sight(found, box=box) if any(_spelling(loc.name or "", read) for read in await says.pieces(one, loc.role or ""))]
    if not candidates:
        return found.first, [], False  # nothing to see yet: Playwright's own wait applies
    return candidates[0], candidates, False


async def _where(target: Locator, matched: Sequence[PWLocator]) -> str:
    """Where the elements are that a step on ``target`` could have meant, when they are several (#376); else ''."""
    within = (target.within.name or "") if target.within is not None else ""
    return await places(matched, within) if len(matched) > 1 else ""


async def _first_visible(loc: PWLocator) -> PWLocator:
    """Prefer the first visible match (responsive layouts often render duplicates).

    Falls back to the first match so Playwright's own auto-wait still applies
    to elements that have not rendered yet.
    """
    count = await loc.count()
    for i in range(min(count, _VISIBILITY_SCAN_LIMIT)):
        candidate = loc.nth(i)
        if await candidate.is_visible():
            return candidate
    return loc.first


class NoFileInput(Exception):
    """The target of an ``upload`` step is not a file input and leads to none."""


# The file input an element stands for: itself, the one its label is for or wraps, or the one inside it.
_FILE_INPUT_SCRIPT = """
(el) => {
  if (!el.isConnected) return null;
  const isFile = (node) => node instanceof HTMLInputElement && node.type === "file";
  if (isFile(el)) return el;
  const label = el.closest("label");
  if (label && isFile(label.control)) return label.control;
  return el.querySelector('input[type="file"]');
}
"""


async def _set_files(page: Page, named: Sequence[PWLocator | ElementHandle], found: Upload, timeout: float) -> None:
    """Give ``found`` to the file input among the elements ``named``.

    A file input is very often not visible: the page shows a label or a button, and the input is
    ``sr-only`` or ``display: none``. So nothing here waits for the target to be visible, only to be in
    the page. A target that is the label (``{"label": ...}`` finds the input itself, ``{"text": ...}`` the
    label's words) is followed to its input. Anything else is clicked, as a person would, and the file is
    given to the file chooser the click opens; when none opens, the target is no way to upload.
    """
    payload: Any = {"name": found.name, "mimeType": found.mime_type, "buffer": found.content}
    for el in named:
        file_input = (await el.evaluate_handle(_FILE_INPUT_SCRIPT)).as_element()
        if file_input is not None:
            await file_input.set_input_files(payload, timeout=timeout)
            return
    shown = [el for el in named if await el.is_visible()] or named
    try:
        async with page.expect_file_chooser(timeout=timeout) as opened:
            await shown[0].click(timeout=timeout)
        chooser = await opened.value
    except Exception as exc:
        if _had_left(exc):
            raise
        raise NoFileInput("the target is not a file input, and clicking it opened no file chooser") from exc
    try:
        await chooser.set_files(payload, timeout=timeout)
    except Exception as exc:  # after the click, so it is not said in words that have a step look again
        raise NoFileInput(f"the file chooser did not take the file ({_short(exc)})") from exc


async def _first_missing(page: Page, check: Check, outcomes: list[ExpectationOutcome]) -> tuple[str, str]:
    """The first expectation that failed because its target is not on the page: the target, and what the page has instead."""
    for exp, outcome in zip(check.expect, outcomes, strict=True):
        absent = outcome.actual == _MISSING or outcome.actual.startswith((_MISSING + _ONLY_INSIDE, _MISSING + ": no "))
        if not outcome.passed and absent and exp.target is not None:
            second = exp.before is not None and await (await _found(page, exp.target)).count() > 0
            return await _missing(page, exp.before if second and exp.before is not None else exp.target)
    return "", ""


async def _first_several(page: Page, check: Check, outcomes: list[ExpectationOutcome]) -> str:
    """:func:`_several` of the first expectation that failed because its ``within`` is several elements."""
    for exp, outcome in zip(check.expect, outcomes, strict=True):
        if not outcome.passed and (where := await _several(page, exp.target) or await _several(page, exp.before)):
            return where
    return ""


async def _any_visible(loc: PWLocator, count: int) -> bool:
    for i in range(min(count, _VISIBILITY_SCAN_LIMIT)):
        if await loc.nth(i).is_visible():
            return True
    return False


_COVERED = re.compile("^<.* intercepts pointer events$")  # the driver's line, with the element as the page has it


async def _describe_failed_action(target: PWLocator, step: Step, exc: BaseException) -> str:
    """What the page did instead of honouring a step whose target was present."""
    if isinstance(exc, _Unticked):  # only then was it clicked (#386)
        stayed = "but it stayed " + ("unchecked" if step.action == "check" else "checked")
        return f"clicked it, {stayed if exc.read else 'and after that it could not be read'}"
    element = await _first_visible(target)
    try:
        if await element.count() and not await element.is_enabled(timeout=LONGEST_READ_MS):
            return "the element is disabled"
    except Exception:
        pass
    why = [line for line in _log_lines(exc) if _COVERED.search(line) or line.startswith(("element is not ", "element is outside "))]
    if why and _COVERED.search(why[-1]):
        return "another element of the page covered it"  # which one is the page's own text, and stays in the driver's log
    return f"the action did not complete: {_short(exc)}"


# Public names for what the browser tools share with this module.
locate = _locate
locate_in_scope = _found
any_visible = _any_visible
describe_failed_action = _describe_failed_action


def _set_aside(first: CheckResult) -> list[tuple[Path, Path]]:
    """Move the evidence files of ``first`` out of the way of the replay after it, which writes the same names."""
    kept: list[tuple[Path, Path]] = []
    for name in (first.screenshot, first.trace):
        if not name:
            continue
        path = Path(name)
        aside = path.with_name(f"{path.name}.first")
        try:
            os.replace(path, aside)
        except OSError as exc:
            logger.debug("Evidence of the first replay not set aside: %s", type(exc).__name__)
            continue
        kept.append((path, aside))
    return kept


def _put_back(kept: list[tuple[Path, Path]], owned: set[str]) -> None:
    """Undo ``_set_aside``: a file the result owns (``owned``) stays; any other is the first replay's again."""
    for path, aside in kept:
        try:
            if str(path) in owned:
                aside.unlink()
            else:
                os.replace(aside, path)
        except OSError as exc:
            logger.debug("Evidence of the first replay not put back: %s", type(exc).__name__)


def _without_queries(text: str) -> str:
    """``text`` with the query and the fragment taken off each address: a form sent as GET puts what was typed there."""
    return re.sub(r"(https?://[^\s?#\"'<>]+)[?#][^\s\"'<>]*", r"\1", text)


def _has_one_of(typed: Sequence[str]) -> Callable[[str], bool]:
    """What tells whether a request's body has one of ``typed`` in it: as it is, as an address writes it, or as JSON does."""
    forms = [form for value in typed for form in (value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1])]
    return lambda body: redact(body, forms) != body


def _sends(flow: Check, secrets: Sequence[str]) -> int:
    """The step of a sign-in that sends it: the first click or press after the last password or code that is typed (``secrets``),
    and after the last text when none is one. The last step that acts when nothing is pressed then; 0 when none does."""
    typed = {n: step.value for n, step in enumerate(flow.steps, 1) if step.action == "fill" and step.value}
    hidden = [n for n, value in typed.items() if expand_secrets(value) in secrets]
    last = max(hidden or typed or [0])
    acting = [n for n, step in enumerate(flow.steps, 1) if step.action not in ("goto", "wait", *DIALOG_ACTIONS)]
    return next((n for n in acting if n > last and flow.steps[n - 1].action in ("click", "press")), max(acting, default=0))


def _typed_values(flow: Check) -> list[str]:
    """Everything a sign-in flow types is a credential, whether literal or ``${NAME}``."""
    values: list[str] = []
    for step in flow.steps:
        if step.action == "fill" and step.value:
            try:
                values.append(expand_secrets(step.value))
            except MissingSecretError:
                continue  # never typed, so it cannot appear anywhere
    return values


async def _alert_text(page: Page) -> str:
    """Visible role="alert" messages, such as "Invalid email or password". '' of a page that is being left: it does not answer (#575)."""
    asking = await answered(page.get_by_role("alert").all_inner_texts(), ALERT_SECONDS)
    if not asking.done() or asking.exception():
        return ""
    return " / ".join(t.strip() for t in asking.result() if t.strip())


# How much of an element's text a failed `text` expectation shows. A card's text starts with its badges, and at
# 120 characters the part the check compared (the company's name) was cut off (#280). With the quotes and
# "(of 1,240 characters)" the line stays under the 400 characters a repair prompt carries of one value.
MAX_TEXT_SHOWN = 320


def _show(value: str | None, before: str | None, exp: Expectation, *, whole: bool = False) -> str:
    """What an expectation saw. ``whole``: a failed ``text``, shown up to ``MAX_TEXT_SHOWN`` characters."""
    if exp.changed is not None:
        return f"{_quote(before)} → {_quote(value)}"
    return _quote_text(value) if whole else _quote(value)


def _quote_text(value: str | None) -> str:
    """``value`` on one line, cut at a word when it is long, saying then how long all of it is."""
    if value is None:
        return "<absent>"
    flat = " ".join(masked_first(value).split())
    if len(flat) <= MAX_TEXT_SHOWN:
        return f'"{flat}"'
    shown = flat[: MAX_TEXT_SHOWN + 1]  # one more, so a word that ends at the limit is kept
    shown = shown[: shown.rfind(" ")] if " " in shown[MAX_TEXT_SHOWN // 2 :] else shown[:MAX_TEXT_SHOWN]
    return f'"{shown}…" (of {len(" ".join(value.split())):,} characters)'  # as long as it is on the page, not as masked


def _quote(value: str | None) -> str:
    if value is None:
        return "<absent>"
    flat = " ".join(masked_first(value).split())
    return f'"{flat[:117]}..."' if len(flat) > 120 else f'"{flat}"'


def _identity(browser: Any) -> tuple[str, str]:
    """What a launched browser says it is: its engine's name and its version, "" where it cannot be asked."""
    try:
        return str(browser.browser_type.name), str(browser.version)
    except Exception as exc:  # noqa: BLE001 - a browser that will not say its version still replays the checks
        logger.debug("The browser did not say what it is: %s", exc)
        return "chromium", ""


def _file_stem(criterion_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", criterion_id).strip("._") or "check"


def _short(exc: BaseException) -> str:
    """First line of an exception message; Playwright errors carry long call logs."""
    text = masked_first(str(exc)).strip().splitlines()
    return text[0][:200] if text else type(exc).__name__


short_error = _short


def _plain_address(base_url: str, value: str) -> str:
    """The address a ``goto`` opens, or ValueError when a browser could read it differently from this code.

    Python and a browser do not parse every address alike: a browser treats ``\\`` as ``/`` and drops tabs and
    newlines, so ``http://other\\@app/`` is ``app`` here and ``other`` there. Such an address is refused, as
    is one with a user name of its own in it (the app's address may have one, and a path of the app keeps
    it), and one with ``${NAME}`` in it: a secret is typed into a field, never
    put where it would be sent.
    """
    if "${" in value:
        raise ValueError("a goto address may not contain ${...}; a secret is typed with fill, never put in an address")
    if "\\" in value or any(ord(ch) < 0x20 or ch == "\x7f" for ch in value):
        raise ValueError("a goto address may not contain a backslash or a control character")
    address = urljoin(base_url, value)
    if "@" in (site := urlsplit(address).netloc) and (site != urlsplit(base_url).netloc or "@" in urlsplit(value).netloc):
        raise ValueError("a goto address may not contain a user name")
    return address


def _same_address(one: str, other: str) -> bool:
    """Whether two addresses are one: a browser writes a space as "%20" and adds the "/" after the host."""
    first, second = (urlsplit(address) for address in (one, other))
    parts = [(at.scheme, at.netloc, unquote(at.path) or "/", unquote(at.query), unquote(at.fragment)) for at in (first, second)]
    return parts[0] == parts[1]


def app_address(base_url: str, value: str) -> str:
    """The address of the app that ``value`` of a ``goto`` opens; ValueError for one elsewhere.

    A check proves the app it was started on. An address elsewhere proves nothing about it, and is how a check written by
    a steered model would send something out.
    """
    address = _plain_address(base_url, value)
    if _site(address) != _site(base_url):
        raise ValueError(f"goto would open another site ({_site(address)}); a check stays on the app under test")
    return address


def _redirect(opened: str, now: str, base_url: str, check: Check, signed_in: bool | None) -> tuple[str, str]:
    """What to record when a failed check is no longer on the page it opened and no step moved it.

    Seen on a real project in both directions: a clone with no ``[auth]`` whose signed-in checks all
    ended on the sign-in page, and a contract about the sign-in form, written before the project had
    ``[auth]``, whose checks then started signed in and were sent to the app. Only paths are kept:
    a query can carry a token.
    """
    if not opened:
        return "", ""
    asked, landed = urlsplit(urljoin(base_url, opened)), urlsplit(now)
    if asked.netloc.rpartition("@")[2] != landed.netloc.rpartition("@")[2] or (asked.path.rstrip("/") or "/") == (landed.path.rstrip("/") or "/"):
        return "", ""
    advice = ""
    if check.login is None and signed_in is False:
        advice = (
            "it ran signed out because contexer.toml has no [auth] section: if the page needs a signed-in "
            "user, add [auth] with a test account"
        )
    elif check.login is None and signed_in:
        advice = (
            "it started signed in with the [auth] account: if the check is about a signed-out visitor, "
            'give it "login": false and approve it again'
        )
    return f"from {asked.path or '/'} to {landed.path or '/'}", advice


def _path(address: str) -> str:
    return urlsplit(address).path.rstrip("/") or "/"


def on_sign_in_page(now: str, base_url: str, sign_in: str, check: Check, *, signed_in_url: str = "") -> str:
    """The path of the ``[auth]`` sign-in page when a check's browser is on it at ``now``, else '' (#290).

    The rule is the address and nothing the page says: ``now`` is on the same site as ``sign_in`` (the
    ``[auth]`` url, read against the app's ``base_url``) and has the same path; a query and a fragment are
    not compared. It is '' for a check that is itself about sign-in: one with a ``goto`` to that path, or a
    ``url`` expectation that names it.

    Its limits. An app that shows its sign-in form at the address of the page it guards (no redirect), or
    under a fragment (``/#/login``), is not seen: such a check fails as it did before. Where the sign-in
    itself ended on the sign-in page's path (``signed_in_url``), the address cannot tell the two apart and
    the answer is ''. A check that leaves by clicking "Sign out" and then fails on the sign-in page is taken
    for signed out, unless it has a ``url`` expectation that names the page.
    """
    if not sign_in or not now.startswith(("http://", "https://")):
        return ""
    there = urljoin(base_url, sign_in)
    if _site(now) != _site(there) or _path(now) != _path(there):
        return ""
    if signed_in_url and _site(signed_in_url) == _site(there) and _path(signed_in_url) == _path(there):
        return ""
    for step in check.steps:
        if step.action == "goto" and step.value and _path(urljoin(base_url, step.value)) == _path(there):
            return ""
    path = urlsplit(there).path or "/"
    for exp in check.expect:
        if exp.kind == "url" and any(path.strip("/") and path.strip("/") in (said or "") for said in (exp.equals, exp.contains, exp.matches)):
            return ""
    return path


def _left_app(page_url: str, base_url: str) -> str:
    """The site the page is on when that is not the app's, else ''. A blank page has left nothing."""
    if not page_url.startswith(("http://", "https://")):
        return ""
    return "" if _site(page_url) == _site(base_url) else _site(page_url)


def _site(address: str) -> str:
    """Scheme, host and port of an address; ``localhost`` and ``127.0.0.1`` are the same machine."""
    parts = urlsplit(address)
    host = (parts.hostname or "").lower()
    host = "localhost" if host in ("127.0.0.1", "::1") else host
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return f"{parts.scheme}://{host}:{port}"
