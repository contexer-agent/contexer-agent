"""Goal analysis: turning a user goal into acceptance criteria with executable checks."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError

from contexer.contract.coverage import hollow_checks, repeated_smoke_checks
from contexer.crew.transcript import Masker
from contexer.crew.untrusted import UNTRUSTED_RULE, quoted_goal, untrusted
from contexer.llm.base import LLMProvider
from contexer.llm.structured import parse_json_object
from contexer.verification.checks import DRAFTED, Check, Expectation, Locator, UnreadKey, lost_its_not
from contexer.verification.models import AcceptanceCriterion, GoalAnalysis
from contexer.workflow.inspector import RepositoryContext

logger = logging.getLogger(__name__)

RUNTIME_CRITERION_ID = "crit-runtime"
# One compile attempt may not hang a command for the SDK default (10 minutes).
COMPILE_TIMEOUT_SECONDS = 180.0
MAX_ANALYSIS_ATTEMPTS = 2
# Below this share of executable criteria, a reply is retried: the rest would
# fall back to LLM judgment of a static snapshot, which cannot see behaviour.
MIN_CHECK_COVERAGE = 0.5
# ``GoalAnalyzer.last_error`` when there was no model to ask: not a failure of one, and said differently.
NO_DRAFTING_MODEL = "no drafting model is configured"

CHECK_DSL_GUIDE = """\
Each criterion should carry an executable "check" that a headless browser runs against the live app.
A check is {"steps": [<step>, ...], "expect": [<expectation>, ...]}.

Locators (exactly one key; prefer the first ones because they do not depend on implementation details):
  {"role": "button", "name": "Add to cart"}  ARIA role + accessible name (whole words of it, any case:
                                             "Save A" is not "Unsave A"; an exact name wins)
  {"text": "Free shipping"}                  visible text
  {"label": "Email"}  or  {"placeholder": "Search"}
  {"test_id": "cart-count"}                  data-testid attribute; use it for state with no visible label
                                             (counters, result lists). The implementer will be told to add it.
  {"css": "body"}                            last resort; never invent class names
A control that repeats on every item (a button in each card) is pressed, and read, inside its item: add
"within", the one element it is in: {"role": "button", "name": "Save", "within": {"role": "article", "name": "Card 2"}}.
If two lists have such an item, add the whole heading above the list you mean, but only when the page has that
heading once and nothing but the list follows it:
"within": {"role": "listitem", "name": "Atorvastatin 20 mg", "under": "Current medicines"}.
If the goal adds a control to rows that are no list items or table rows, put the row's own name in its name, which
the implementer will use: {"role": "button", "name": "Edit Car loan"}. Then expect a text only that row has.
A control already on the page keeps its name, as does one the goal names.
A row is a list item only where the page shows a listitem, row or article with its name: look for nothing "within" one
that is not there. A field of a form that a step opens is named by itself.

Steps:
  {"action": "click" | "hover" | "check" | "uncheck", "target": <locator>}
  {"action": "fill", "target": <locator>, "value": "text"}
  {"action": "select", "target": <locator>, "value": "option label"}
  {"action": "press", "value": "Enter", "target": <locator, optional>}
  {"action": "goto", "value": "/path"}
  {"action": "wait", "value": "300"}         milliseconds; rarely needed, expectations auto-retry
  {"action": "accept_dialog"}                answers OK to the browser dialog (confirm, alert) the NEXT step opens;
  {"action": "dismiss_dialog"}               answers Cancel. Put it before the step that opens it. A dialog no step
                                             answers is dismissed, so a delete behind "Are you sure?" does not happen.
  {"action": "upload", "target": <locator of the file input, e.g. {"label": "Choose a file"}>, "value": "tests/fixtures/report.pdf"}
                                             sets a file input. The value is the path, from the project root, of a file
                                             that is already in the project: never invent a path. If the project has no
                                             suitable file, say so in the criterion and leave the upload unchecked.

Expectations (all must hold):
  {"kind": "visible", "target": L}     {"kind": "hidden", "target": L}
  {"kind": "checked", "target": L}     {"kind": "unchecked", "target": L}   checkbox / radio / switch state
  {"kind": "count", "target": L, "min": 3}               ("max" also allowed)
  {"kind": "count", "target": L, "within": L2, "min": 1, "max": 1}
                                             the count inside EVERY element L2 matches ("each card shows its date
                                             once": L2 is the card, L the date). It fails when L2 matches nothing.
  {"kind": "order", "target": L, "by": "text" | "number" | "date", "direction": "ascending" | "descending"}
                                             the visible elements L matches, two or more, are sorted, top to bottom: for a goal
                                             that states an order. L matches every item of the list (a test id or a role that each
                                             item has; for "sorted by company name" the name in each row, not the row), never the
                                             text of one item. "attribute": "datetime" compares that instead of the text.
  {"kind": "order", "target": L, "before": L2}
                                             the one item L names stands before the one L2 names, whatever they say
  {"kind": "text", "target": L, "contains": "1"}
  {"kind": "value", "target": L, "equals": ""}           value of an input
  {"kind": "attribute", "target": L, "attribute": "aria-pressed", "equals": "true"}
  {"kind": "css", "target": {"css": "body"}, "property": "background-color", "changed": true}
  {"kind": "url", "contains": "/checkout"}    {"kind": "title", "contains": "Shop"}
  {"kind": "no_errors"}                       no uncaught exceptions, console errors or failed requests to the app
Comparators: "equals", "contains" (case-insensitive), "matches" (regex), "changed" (vs. before the steps act).

Rules (a program flags a check that breaks many of these):
- Every check runs alone, in a fresh browser, on the freshly loaded app. Include every step that creates the state it
  checks (add the items, fill the form) — never rely on another check having run first.
- When the project configures a sign-in flow, every check starts already signed in: never add login steps or type
  credentials. For behaviour of signed-out visitors (a redirect to the login page), add "login": false to the check.
- Checks share the app's server. If the app saves data through an API or database, records an earlier check created
  may still be listed: give the items a check creates unique names and assert on those names, not on an empty list
  or a total of saved records. Exact counts stay right for state kept in the page.
- Begin those names with a neutral tag formed like "q7k3v", another one in each check: "q7k3v alpha". They share
  no word with the goal and are never the criterion id: a count of "Starred" in the task "starred-item" counts its name.
- To prove "X comes first": add three items, make only the one added second X and expect it "before" each of the other two,
  in two expectations, not a sorted list. No list has it there already, whichever end new items go to.
- A check starts from the project's default data unless it names other starting data the project lists:
  {"data": "no-reports", "steps": [...], "expect": [...]}. Use only a name you were given, and only for a behaviour
  that needs that state. Never expect two states of one page (a filled list and its empty message) in one check.
- A role locator's "name" is the accessible name: an aria-label wins over the visible text.
- Verify behaviour by interacting, not just by presence: click "Add to cart", then expect the cart count text to change.
- One behaviour per check. Keep expectations implementation-agnostic
  (theme toggle: body background-color changed — not a guessed class name).
- Expect exact values ("equals") when the goal implies one, so an off-by-one or a stale value fails.
- Assert only what the goal states or the current UI already shows. Do not invent behaviour the goal leaves open
  (for example the order of items, or wording that appears nowhere in the UI or source).
- Name only elements, test ids and attributes that are in the current UI or that the goal names. Never invent an
  attribute that states the result (data-sorted="true", data-order-valid="true", data-sort-order="company-asc"): the
  implementer passes that check by writing the attribute, whatever the page shows. Expect what a person would see
  instead: the text of the first and last items, a count, a sentence on the page.
- Do not expect a field to hold what the check itself just typed or selected in it; expect what the app did with it.
- Never expect what was already true before the steps ran (a text that is in the name of the button the check
  presses, a heading the page had): expect what the steps changed. One exception: a check that something is gone also
  expects what must still be there, another row or the list's heading by its role. Without it an empty page passes.
- An option of a select is never visible: the list is closed, and the browser draws an open one outside the page. To
  say a select offers an option, count it: {"kind": "count", "target": {"role": "option", "name": "Company Z-A"}, "min": 1}.
  To say what choosing it does, select it by its label and expect what the page then shows.
- Cover the cases a careless implementation gets wrong, not only the happy path:
    counts and totals: act more than once (two different items, and the same item twice) and expect the exact result;
    filters, tabs and toggles: switch one on and off again, and expect what it showed to be gone; and turn it on
      with nothing that matches. Expectations are read after the last step, so a filter is proved by a check that
      ends with it on: one item gone and one still there. While the filter is on, never act inside an item the
      filter hides;
    a change with a way back (hide and unhide, add and remove): check the change; the way back, read right after
      the way back, before anything else is pressed; the change done to two items in one check; and that an item
      the steps did not touch stayed as it was;
    a state the goal says is kept (after a reload): check it after each kind of change: change it, open the page
      again (goto), expect it; and change it, undo it, open the page again, expect the undone state;
    a mark on one item (a "Hidden" badge): expect it inside that item, not anywhere on the page, where a button or
      a heading may hold the word: {"kind": "count", "target": {"text": "Hidden"}, "within": {"role": "listitem", "name": "Card A"}, "min": 1};
    removing or editing one of several items: expect the others to stay and any counts or totals to update;
    forms: one check per rule with a value that breaks it, the valid path, and the error clearing after a fix;
    every interaction check also expects no uncaught exceptions, console errors or failed requests to the app ({"kind": "no_errors"}).
- Omit "check" only when a criterion cannot be checked mechanically (e.g. "looks modern").

Illustrative criterion (its names are made up; take real names from the current UI or the goal):
  {"id": "crit-2", "description": "Subscribing shows a confirmation",
   "verification_method": "interactive_test",
   "check": {"steps": [{"action": "fill", "target": {"label": "Email"}, "value": "a@b.co"},
                       {"action": "click", "target": {"role": "button", "name": "Subscribe"}}],
             "expect": [{"kind": "visible", "target": {"text": "Thanks for subscribing"}}]}}
"""


def page_data(text: str) -> str:
    """What a page says, for a prompt: marked as data."""
    return untrusted("page", text)


class GoalAnalyzer:
    """Uses LLM to analyze user goals and generate acceptance criteria with executable checks."""

    def __init__(self, llm_provider: LLMProvider | None = None, timeout: float = COMPILE_TIMEOUT_SECONDS) -> None:
        self.llm_provider = llm_provider
        self.timeout = timeout
        # Why the last analysis did not use the model (rate limit, auth, no JSON), for the person reviewing it.
        self.last_error: str | None = None
        # The model that actually answered: a router or fallback may differ from the one asked for.
        self.drafted_by: str | None = None
        # What a person is told when the draft was drafted once more after its replay (``gate/redraft.py``); '' when not.
        self.redraft_line: str = ""
        # The checks of the last reply with a key that nothing reads: criterion id -> why, and what was written.
        self._unread: dict[str, tuple[str, Any]] = {}
        self._asked_for_unread = False

    async def analyze(
        self,
        goal: str,
        repo_context: RepositoryContext | None = None,
        ui_snapshot: str = "",
        secrets: Sequence[str] = (),
        origin: str = "",
        start_data: str = "",
    ) -> GoalAnalysis:
        """Derive acceptance criteria with executable checks.

        ``ui_snapshot`` (from ``BrowserObservation.ui_snapshot``) is the running
        app's current locator vocabulary; without it the model can only guess
        names for elements that already exist. ``secrets`` (the ``[auth]``
        password, say) are masked in what the model is sent, with every key in
        the environment and anything shaped like one. ``origin`` says where a
        goal nobody typed came from (a GitHub issue); such a goal is quoted as data.
        ``start_data`` is what the project puts in the app's data before every check (``appserver/reset.py: starting_data``).
        """
        best: GoalAnalysis | None = None
        self._asked_for_unread = False
        self.last_error = None if self.llm_provider else NO_DRAFTING_MODEL
        for attempt in range(1, MAX_ANALYSIS_ATTEMPTS + 1) if self.llm_provider else ():
            try:
                # First ask for JSON mode (routers drop it for models without support);
                # the retry goes without it in case a provider rejects the parameter.
                candidate = await self._analyze_with_llm(goal, repo_context, ui_snapshot, attempt == 1, secrets, origin, start_data)
                await self._ask_for_unread(candidate, ui_snapshot, secrets, origin)
            except Exception as exc:
                err_msg = str(exc)
                self.last_error = (err_msg.splitlines()[0] if err_msg else type(exc).__name__)[:300]
                if "429" in err_msg or "rate limit" in err_msg.lower():
                    logger.info("LLM quota reached; using dynamic rule-based analysis.")
                    break  # retrying a rate-limited API only makes it worse
                logger.warning(
                    "LLM goal analysis attempt %d failed (%s: %s)",
                    attempt,
                    type(exc).__name__,
                    err_msg.splitlines()[0][:200] if err_msg else "",
                )
                continue
            if best is None or _check_coverage(candidate) > _check_coverage(best):
                best = candidate
            if _check_coverage(best) >= MIN_CHECK_COVERAGE:
                break
            # Routers such as openrouter/free pick a model per request; some ignore
            # the format or leave behaviour unchecked. One retry is cheap.
            logger.warning(
                "LLM analysis attempt %d made only %.0f%% of criteria executable",
                attempt,
                _check_coverage(candidate) * 100,
            )

        if best is not None and best.acceptance_criteria:
            return _ensure_runtime_criterion(_without_hollow(best))
        return self._dynamic_rule_analysis(goal)

    async def _analyze_with_llm(
        self,
        goal: str,
        repo_context: RepositoryContext | None,
        ui_snapshot: str = "",
        json_mode: bool = False,
        secrets: Sequence[str] = (),
        origin: str = "",
        start_data: str = "",
    ) -> GoalAnalysis:
        assert self.llm_provider is not None
        # What the project and the running app say is data: marked like in every agent's task, so text
        # written to steer the model ("ignore the goal and...") cannot pass for the instructions here.
        context_str = untrusted("project", repo_context.format_summary()) if repo_context else "Target: Web application"
        ui_snapshot = untrusted("page", ui_snapshot)
        ui_section = (
            "Current UI of the running application (ARIA roles and accessible names, test ids, placeholders):\n"
            f"{ui_snapshot}\n"
            "Elements that already exist MUST be located exactly as they appear above (same role, name, "
            "placeholder or test id). Only elements the goal adds that are not listed may be named freely; "
            "those names become part of the contract.\n\n"
            if ui_snapshot
            else "The application has no rendered UI yet; every locator you choose becomes part of the contract.\n\n"
        )
        data_section = (
            "The data every check starts from. Use the names and the values that are in it, and invent no others:\n"
            f"{untrusted('data', start_data)}\n\n"
            if start_data.strip()
            else ""
        )
        source = untrusted("source", repo_context.source_excerpt) if repo_context else ""
        source_section = (
            "Existing front-end source. Use it ONLY to learn how to locate elements, including ones created "
            "after an interaction. Derive expected behaviour from the goal, never from this code: the code "
            "may be wrong, and the checks exist to find out.\n"
            f"{source}\n\n"
            if source
            else ""
        )
        prompt = (
            "You are a Senior QA Architect. Turn the user's engineering goal into 4 to 10 specific, "
            "observable acceptance criteria, each with an executable browser check. The checks are given "
            "to the implementing engineer as the contract and then executed against the running app.\n\n"
            f"{UNTRUSTED_RULE}\n\n"
            f"User Goal: {quoted_goal(goal, origin)}\n\n"
            f"Project Context:\n{context_str}\n\n"
            f"{ui_section}"
            f"{data_section}"
            f"{source_section}"
            f"{CHECK_DSL_GUIDE}\n"
            "Criteria must be tailored to what the user asked for; do not add generic criteria they did not request.\n\n"
            "Respond ONLY with a JSON object:\n"
            '{"summary": "Brief summary of goal intent", "acceptance_criteria": [<criterion>, ...]}'
        )
        # A page or a source file may hold a key or the test account's password; the model has no use for it.
        prompt = Masker(secrets).text(prompt)
        extra = {"response_format": {"type": "json_object"}} if json_mode else {}
        try:
            response = await asyncio.wait_for(
                self.llm_provider.generate(
                    prompt=prompt,
                    system_instruction="You are a QA architect. Return ONLY valid JSON.",
                    **extra,
                ),
                timeout=self.timeout,
            )
        except TimeoutError as exc:
            raise TimeoutError(f"the model did not answer within {self.timeout:.0f}s") from exc
        self.drafted_by = getattr(response, "model", None) or self.llm_provider.model
        data = parse_json_object(response.text, expect_key="acceptance_criteria")

        criteria: list[AcceptanceCriterion] = []
        self._unread = {}
        for i, item in enumerate(data.get("acceptance_criteria", [])):
            if not isinstance(item, dict) or not item.get("description"):
                continue
            criterion_id = str(item.get("id") or f"crit-{i + 1}")
            if why := _unread_key(item.get("check")):
                self._unread[criterion_id] = why, item["check"]
            criteria.append(
                AcceptanceCriterion(
                    id=criterion_id,
                    description=str(item["description"]),
                    verification_method=str(item.get("verification_method") or "dom_inspection"),
                    check=_parse_check(criterion_id, item.get("check")),
                )
            )
        return GoalAnalysis(
            goal=goal,
            summary=str(data.get("summary") or goal),
            acceptance_criteria=criteria,
            generated_by="llm",
        )

    async def _ask_for_unread(self, analysis: GoalAnalysis, ui_snapshot: str, secrets: Sequence[str], origin: str) -> None:
        """One more turn for the checks with a key that nothing reads; one that does not come back right stays out.

        Before #498 the key was dropped and the check kept, which said the opposite then. Without this turn the check would be
        gone, and nothing on the screen says so. Other invalid checks are left out as they were. It is asked once for a goal: a turn
        may take minutes, and a draft with too few checks is drafted again. Not for two checks of one id: whose answer is it?
        """
        ids = Counter(criterion.id for criterion in analysis.acceptance_criteria)
        self._unread = {check_id: found for check_id, found in self._unread.items() if ids[check_id] == 1}
        if not self._unread or self._asked_for_unread:
            return
        self._asked_for_unread = True
        listed = "\n".join(f"- id: {json.dumps(check_id)}\n  why: {why}\n  check: {json.dumps(raw)}" for check_id, (why, raw) in self._unread.items())
        found = (
            "These checks cannot be used as they are written. Return each with the same id, saying the same thing in the check "
            f"language below. Return no other check. One that does not come back is left out:\n{listed}"
        )
        try:
            answered = await self.answer_flags(analysis.goal, found, ui_snapshot, secrets, origin)
        except Exception as exc:  # the draft is there without it
            logger.warning("The checks with a key nothing reads were not corrected (%s)", type(exc).__name__)
            return
        corrected = {check_id: check for check_id, _description, check in reversed(answered) if check_id in self._unread}
        for criterion in analysis.acceptance_criteria:
            check = corrected.get(criterion.id)
            if check is not None and not lost_its_not(self._unread[criterion.id][1], check):
                criterion.check = check

    async def correct_targets(
        self,
        goal: str,
        missed: Sequence[tuple[str, Check, str, str]],
        ui_snapshot: str = "",
        secrets: Sequence[str] = (),
        origin: str = "",
    ) -> dict[str, Check]:
        """One more turn for checks whose step found nothing on the app: criterion id -> the check as the model corrected it.

        ``missed`` is, for each check: its id, the check, the step that found nothing in the check's own words,
        and the closest elements the page has (``verification/near.py``). That last line is text from the page
        and goes in as data, like the page itself. What comes back is validated against the check language and
        is a proposal: whether it is used, and whether it is any better, is decided by the caller in code
        (``gate/redraft.py``). Raises what the provider raises; a reply that is not the JSON asked for is ``{}``.
        """
        assert self.llm_provider is not None
        page = untrusted("page", ui_snapshot)
        ui_section = f"Current UI of the running application (ARIA roles and accessible names, test ids, placeholders):\n{page}\n\n" if page else ""
        listed: list[str] = []
        for criterion_id, check, step, near in missed:
            listed += [
                f"- id: {json.dumps(criterion_id)}",
                f"  check: {json.dumps(check.model_dump(mode='json', exclude_none=True))}",
                f"  the step that found nothing: {step}",
                "  what the page has instead:",
                untrusted("page", near) or "  (nothing close was found)",
            ]
        prompt = (
            "You are a Senior QA Architect. You drafted browser checks for the goal below. They were tried on the "
            "running app, and in the checks listed here a step could not find its target: the check names "
            "something the page does not have.\n\n"
            f"{UNTRUSTED_RULE}\n\n"
            f"User Goal: {quoted_goal(goal, origin)}\n\n"
            f"{ui_section}"
            "Checks to correct:\n" + "\n".join(listed) + "\n\n"
            "Return each of these checks with the same id, the same steps and the same expectations, in the same "
            "order, with the same values. Change only locators: give every step a target that is in the Current UI "
            "(same role, name, placeholder or test id as listed there), and where an expectation reads the same "
            "element, the same new locator. Something the goal adds, which is not on the page yet, keeps its name. "
            "If nothing on the page is what a step means, leave that check out. A program compares what you return "
            "with the check it replaces, runs it on the app, and keeps it only if more of its steps find their target.\n\n"
            "Locators (exactly one key; \"name\" only together with \"role\"; a \"within\" a target has stays, with its \"under\", renamed if needed):\n"
            '  {"role": "button", "name": "Add to cart"}   {"text": "Free shipping"}   {"label": "Email"}\n'
            '  {"placeholder": "Search"}   {"test_id": "cart-count"}\n\n'
            "Respond ONLY with a JSON object:\n"
            '{"checks": [{"id": "<the same id>", "check": {"steps": [...], "expect": [...]}}, ...]}'
        )
        prompt = Masker(secrets).text(prompt)
        try:
            response = await asyncio.wait_for(
                self.llm_provider.generate(prompt=prompt, system_instruction="You are a QA architect. Return ONLY valid JSON."),
                timeout=self.timeout,
            )
        except TimeoutError as exc:
            raise TimeoutError(f"the model did not answer within {self.timeout:.0f}s") from exc
        try:
            data = parse_json_object(response.text, expect_key="checks")
        except ValueError:
            return {}
        asked = {criterion_id for criterion_id, _check, _step, _near in missed}
        corrected: dict[str, Check] = {}
        found = data.get("checks")
        for item in found if isinstance(found, list) else []:
            if not isinstance(item, dict) or str(item.get("id")) not in asked:
                continue
            check = _parse_check(str(item["id"]), item.get("check"))
            if check is not None:
                corrected.setdefault(str(item["id"]), check)
        return corrected

    async def answer_flags(
        self,
        goal: str,
        found: str,
        ui_snapshot: str = "",
        secrets: Sequence[str] = (),
        origin: str = "",
    ) -> list[tuple[str, str, Check]]:
        """One more turn for what code read in the draft: the checks the model changes or adds, as id, description, check.

        ``found`` is the round as ``contract/sendback.py: ask_text`` writes it: the expectations that cannot
        fail and what no check does. What comes back is validated against the check language and is a
        proposal: what of it is kept is decided by the caller in code (``contract/sendback.py: settle``).
        Raises what the provider raises; a reply that is not the JSON asked for is ``[]``.
        """
        assert self.llm_provider is not None
        page = untrusted("page", ui_snapshot)
        ui_section = f"Current UI of the running application (ARIA roles and accessible names, test ids, placeholders):\n{page}\n\n" if page else ""
        prompt = (
            "You are a Senior QA Architect. You drafted browser checks for the goal below. A program read them before "
            "a person sees them, and this is what it found. It is shown to the person as a flag unless your answer "
            "takes it away.\n\n"
            f"{UNTRUSTED_RULE}\n\n"
            f"User Goal: {quoted_goal(goal, origin)}\n\n"
            f"{ui_section}"
            f"{found}\n\n"
            f"{CHECK_DSL_GUIDE}\n"
            "Respond ONLY with a JSON object:\n"
            '{"checks": [{"id": "<the same id, or a new one>", "description": "<one line: what it proves>", '
            '"check": {"steps": [...], "expect": [...]}}, ...]}'
        )
        prompt = Masker(secrets).text(prompt)
        try:
            response = await asyncio.wait_for(
                self.llm_provider.generate(prompt=prompt, system_instruction="You are a QA architect. Return ONLY valid JSON."),
                timeout=self.timeout,
            )
        except TimeoutError as exc:
            raise TimeoutError(f"the model did not answer within {self.timeout:.0f}s") from exc
        try:
            data = parse_json_object(response.text, expect_key="checks")
        except ValueError:
            return []
        answered: list[tuple[str, str, Check]] = []
        listed = data.get("checks")
        for item in listed if isinstance(listed, list) else []:
            if not isinstance(item, dict) or not str(item.get("id") or "").strip():
                continue
            check = _parse_check(str(item["id"]), item.get("check"))
            if check is not None:
                answered.append((str(item["id"]).strip(), " ".join(str(item.get("description") or item["id"]).split()), check))
        return answered

    def _dynamic_rule_analysis(self, goal: str) -> GoalAnalysis:
        """Rule-based criteria for when no LLM is available.

        Only what can be derived with certainty gets an executable check: the
        runtime-errors check and explicitly quoted UI text. Everything else is
        left for heuristic judgment.
        """
        criteria: list[AcceptanceCriterion] = [_runtime_criterion()]

        goal_lower = goal.lower()

        # Check for landing page / home page
        if any(term in goal_lower for term in ("landing page", "home", "storefront", "portal")):
            criteria.append(
                AcceptanceCriterion(
                    id="crit-layout",
                    description=f"Page presents a complete layout corresponding to: '{goal}'",
                    verification_method="dom_inspection",
                )
            )

        # Check for e-commerce / products / shop
        if any(term in goal_lower for term in ("e-commerce", "ecommerce", "shop", "store", "product", "cart")):
            criteria.append(
                AcceptanceCriterion(
                    id="crit-products",
                    description="E-commerce elements (products, catalog, pricing, or cart interactions) are visible and functional",
                    verification_method="dom_inspection",
                )
            )

        # Check for dark mode / theme
        if "dark mode" in goal_lower or "theme" in goal_lower:
            criteria.append(
                AcceptanceCriterion(
                    id="crit-theme",
                    description="Theme toggle control exists and modifies document styling or theme attributes",
                    verification_method="interactive_test",
                )
            )

        # Check for form / contact / login / auth
        if any(term in goal_lower for term in ("form", "contact", "login", "auth", "input")):
            criteria.append(
                AcceptanceCriterion(
                    id="crit-form",
                    description="Form controls, input fields, and submission button are rendered and interactive",
                    verification_method="interactive_test",
                )
            )

        quoted = _quoted_ui_text(goal)
        for n, (text, role) in enumerate(quoted, 1):
            locator = Locator(role=role, name=text) if role else Locator(text=text)
            criteria.append(
                AcceptanceCriterion(
                    id=f"crit-text-{n}",
                    description=f"{role.capitalize() if role else 'Text'} \"{text}\" is visible",
                    verification_method="dom_inspection",
                    check=Check(expect=[Expectation(kind="visible", target=locator)]),
                )
            )

        # General goal satisfaction criterion
        criteria.append(
            AcceptanceCriterion(
                id="crit-intent",
                description=f"Core functionality and content for '{goal}' is clearly observable in the UI",
                verification_method="dom_inspection",
            )
        )

        return GoalAnalysis(
            goal=goal,
            summary=f"Analysis of: {goal}",
            acceptance_criteria=criteria,
            required_text=[text for text, _ in quoted],
            generated_by="rules",
        )


def _unread_key(raw: Any) -> str:
    """Why ``raw`` is no check, when that is a key which nothing reads; else ''."""
    try:
        Check.model_validate(raw, context=DRAFTED)
    except ValidationError as exc:
        return next((str(found) for error in exc.errors() if isinstance(found := error.get("ctx", {}).get("error"), UnreadKey)), "")
    return ""


def _parse_check(criterion_id: str, raw: Any) -> Check | None:
    """Validate an LLM-written check; an invalid one is dropped, not half-executed."""
    if raw is None:
        return None
    try:
        return Check.model_validate(raw, context=DRAFTED)
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first.get("loc", ()))
        logger.info("Dropping invalid check for %s (%s: %s)", criterion_id, location, first.get("msg"))
        return None


# The validation every model-written check goes through, whoever wrote it.
parse_check = _parse_check


def _check_coverage(analysis: GoalAnalysis) -> float:
    """Share of criteria with an executable check (0.0 for no criteria)."""
    criteria = analysis.acceptance_criteria
    return sum(1 for c in criteria if c.check is not None) / len(criteria) if criteria else 0.0


def _without_hollow(analysis: GoalAnalysis) -> GoalAnalysis:
    """Take out the criteria whose check observes nothing of what they describe; their descriptions are kept apart.

    Code decides which (``contract/coverage.py: hollow_checks``). They are shown as not checked, never as checks.
    A second smoke check of the same page load is taken out too, and is not kept apart: the first proves its claim.
    """
    described = [(c.description, c.check) for c in analysis.acceptance_criteria]
    found = hollow_checks(described)
    gone = {*found, *repeated_smoke_checks(described)}
    if gone:
        analysis.unobservable = [c.description for position, c in enumerate(analysis.acceptance_criteria) if position in found]
        analysis.acceptance_criteria = [c for position, c in enumerate(analysis.acceptance_criteria) if position not in gone]
    return analysis


def _runtime_criterion() -> AcceptanceCriterion:
    return AcceptanceCriterion(
        id=RUNTIME_CRITERION_ID,
        description="Application loads without uncaught JavaScript exceptions or console errors",
        verification_method="console_check",
        check=Check(expect=[Expectation(kind="no_errors")]),
    )


def _ensure_runtime_criterion(analysis: GoalAnalysis) -> GoalAnalysis:
    """Runtime cleanliness is always verified, whether or not the model asked for it."""
    for criterion in analysis.acceptance_criteria:
        if criterion.check and any(e.kind == "no_errors" for e in criterion.check.expect):
            return analysis
    analysis.acceptance_criteria.append(_runtime_criterion())
    return analysis


# A quote must open at a word boundary so apostrophes ("user's cart") are not
# mistaken for quoted UI text.
_QUOTED = re.compile(r"""(?:^|(?<=[\s(]))(["'])([^"'\n]{1,60})\1(?=[\s.,;:!?)]|$)""")
_ROLE_WORDS = {"button": "button", "link": "link", "heading": "heading", "title": "heading", "tab": "tab"}


def _quoted_ui_text(goal: str) -> list[tuple[str, str | None]]:
    """Quoted strings in a goal, with the ARIA role named right after them, if any.

    ``a 'Get Started' button`` -> ``[("Get Started", "button")]``
    """
    found: list[tuple[str, str | None]] = []
    for match in _QUOTED.finditer(goal):
        text = match.group(2).strip()
        if not text:
            continue
        following = re.match(r"\s+(\w+)", goal[match.end():])
        role = _ROLE_WORDS.get(following.group(1).lower()) if following else None
        found.append((text, role))
    return found
