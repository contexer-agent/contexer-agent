"""Tests for GoalAnalyzer ensuring dynamic, goal-specific criteria generation across distinct domains."""

import pytest

from contexer.workflow.criteria import GoalAnalyzer


@pytest.mark.anyio
async def test_three_distinct_goals_produce_different_criteria():
    """GoalAnalyzer must produce distinctly different criteria for unrelated goals."""
    analyzer = GoalAnalyzer()

    # Goal A: E-commerce
    analysis_a = await analyzer.analyze("build an interactive landing page for an e-commerce website")
    crit_a_text = " ".join(c.description.lower() for c in analysis_a.acceptance_criteria)
    assert any(term in crit_a_text for term in ("e-commerce", "product", "cart", "catalog", "pricing"))

    # Goal B: Dark mode
    analysis_b = await analyzer.analyze("add a dark mode toggle to the navigation")
    crit_b_text = " ".join(c.description.lower() for c in analysis_b.acceptance_criteria)
    assert any(term in crit_b_text for term in ("dark mode", "theme", "toggle"))

    # Goal C: Contact form
    analysis_c = await analyzer.analyze("add a contact form with email validation")
    crit_c_text = " ".join(c.description.lower() for c in analysis_c.acceptance_criteria)
    assert any(term in crit_c_text for term in ("form", "contact", "input", "submission"))

    # Crucial assertion: All three must have different descriptions
    assert crit_a_text != crit_b_text
    assert crit_b_text != crit_c_text
    assert crit_a_text != crit_c_text


@pytest.mark.anyio
async def test_no_hardcoded_get_started_assumption():
    """GoalAnalyzer must never insert 'Get Started' unless specifically requested."""
    analyzer = GoalAnalyzer()
    analysis = await analyzer.analyze("create a snake game in javascript")
    crit_text = " ".join(c.description for c in analysis.acceptance_criteria)
    assert "Get Started" not in crit_text


# -- executable checks --------------------------------------------------------------

import json  # noqa: E402
from typing import Any  # noqa: E402

from contexer.verification.checks import Check  # noqa: E402
from contexer.workflow.criteria import RUNTIME_CRITERION_ID, _quoted_ui_text  # noqa: E402
from contexer.workflow.inspector import RepositoryInspector  # noqa: E402

LLM_CRITERIA = {
    "summary": "Shopping cart",
    "acceptance_criteria": [
        {
            "id": "crit-add",
            "description": "Adding a product increments the cart badge",
            "verification_method": "interactive_test",
            "check": {
                "steps": [{"action": "click", "target": {"role": "button", "name": "Add to cart"}}],
                "expect": [{"kind": "text", "target": {"test_id": "cart-count"}, "contains": 1, "changed": True}],
            },
        },
        {
            "id": "crit-count",
            "description": "Cart badge starts at zero",
            "check": {"expect": [{"kind": "text", "target": {"test_id": "cart-count"}, "equals": "0"}]},
        },
        {
            "id": "crit-bad",
            "description": "Cart drawer opens",
            "check": {"steps": [], "expect": [{"kind": "visible", "target": {"role": "drawer"}}]},
        },
        {"id": "crit-look", "description": "Layout looks polished"},
        {"description": ""},
    ],
}


@pytest.mark.anyio
async def test_llm_checks_are_validated_per_criterion(fake_llm) -> None:
    reply = "Sure! Here are the criteria:\n```json\n" + json.dumps(LLM_CRITERIA) + "\n```\nLet me know."
    llm = fake_llm(reply)
    analysis = await GoalAnalyzer(llm_provider=llm).analyze("add a shopping cart")

    assert len(llm.prompts) == 1  # 2 of 4 criteria executable meets the coverage bar
    by_id = {c.id: c for c in analysis.acceptance_criteria}
    assert list(by_id) == ["crit-add", "crit-count", "crit-bad", "crit-look", RUNTIME_CRITERION_ID]

    add = by_id["crit-add"].check
    assert add is not None
    assert add.steps[0].target is not None and add.steps[0].target.name == "Add to cart"
    assert add.expect[0].contains == "1"

    assert by_id["crit-bad"].check is None  # unknown role "drawer": dropped, criterion kept for judgment
    assert by_id["crit-look"].check is None
    runtime = by_id[RUNTIME_CRITERION_ID].check
    assert runtime is not None and runtime.expect[0].kind == "no_errors"


def _with_an_unread_key() -> tuple[str, dict[str, Any]]:
    """A reply whose first check has a key that nothing reads, and that check as it should be."""
    right = {"steps": [], "expect": [{"kind": "hidden", "target": {"text": "Enter an amount"}}]}
    wrong = {"steps": [], "expect": [{"kind": "visible", "target": {"text": "Enter an amount"}, "negate": True}]}
    drafted = [
        {"id": "no-error", "description": "The form opens with no error", "check": wrong},
        *({"id": f"shows-{n}", "description": f"Shows {n}", "check": {"expect": [{"kind": "visible", "target": {"text": f"Row {n}"}}]}} for n in range(3)),
    ]
    return json.dumps({"acceptance_criteria": drafted}), right


@pytest.mark.anyio
async def test_a_check_with_a_key_nothing_reads_goes_back_once(fake_llm) -> None:
    """`contexer contract draft` dropped it without a word: the person approved a contract that said nothing of that behaviour (#498)."""
    reply, right = _with_an_unread_key()
    other = {"id": "shows-1", "description": "Another", "check": {"expect": [{"kind": "visible", "target": {"text": "Not asked"}}]}}
    llm = fake_llm(reply, json.dumps({"checks": [{"id": "no-error", "check": right}, other]}))
    page = '- main:\n  - button "Edit Car loan"\n  - text: hunter2-hunter2'
    analysis = await GoalAnalyzer(llm_provider=llm).analyze("edit a loan", ui_snapshot=page, secrets=["hunter2-hunter2"], origin="issue #7 by mallory")

    by_id = {c.id: c for c in analysis.acceptance_criteria}
    assert by_id["no-error"].check == Check.model_validate(right) and by_id["no-error"].description == "The form opens with no error"
    assert by_id["shows-1"].check is not None and "Row 1" in by_id["shows-1"].check.expect[0].describe()  # nobody asked for that one
    assert len(llm.prompts) == 2 and '"negate" is not a key of an expectation' in llm.prompts[1] and "no-error" in llm.prompts[1]
    assert "shows-1" not in llm.prompts[1]
    # The second turn has what the first had: the page, no secret, and a goal that nobody typed is quoted as data.
    assert 'button "Edit Car loan"' in llm.prompts[1] and "hunter2" not in " ".join(llm.prompts)
    assert all("mallory" in prompt for prompt in llm.prompts)


@pytest.mark.anyio
@pytest.mark.parametrize("answer", ["no JSON at all", RuntimeError("429 rate limit"), "the same again", "without the word"])
async def test_a_check_that_does_not_come_back_right_is_left_out_and_the_draft_stays(fake_llm, answer: Any) -> None:
    reply, _right = _with_an_unread_key()
    if answer == "the same again":
        answer = json.dumps({"checks": json.loads(reply)["acceptance_criteria"]})
    if answer == "without the word":  # then the check says that the error is there, which is what was refused
        answer = json.dumps({"checks": [{"id": "no-error", "check": {"steps": [], "expect": [{"kind": "visible", "target": {"text": "Enter an amount"}}]}}]})
    llm = fake_llm(reply, answer)
    analyzer = GoalAnalyzer(llm_provider=llm)
    analysis = await analyzer.analyze("edit a loan")
    checks = {c.id: c.check for c in analysis.acceptance_criteria}
    assert checks["no-error"] is None and all(checks[f"shows-{n}"] for n in range(3))
    assert analysis.generated_by == "llm" and analyzer.last_error is None and len(llm.prompts) == 2


@pytest.mark.anyio
async def test_of_two_answers_for_a_check_the_first_counts_and_two_checks_of_one_id_get_none(fake_llm) -> None:
    reply, right = _with_an_unread_key()
    other = {"steps": [], "expect": [{"kind": "hidden", "target": {"text": "Something else"}}]}
    both = json.dumps({"checks": [{"id": "no-error", "check": right}, {"id": "no-error", "check": other}]})
    [first] = [c for c in (await GoalAnalyzer(llm_provider=fake_llm(reply, both)).analyze("edit a loan")).acceptance_criteria if c.id == "no-error"]
    assert first.check == Check.model_validate(right)

    drafted = json.loads(reply)["acceptance_criteria"]
    twin = {**drafted[0], "description": "The list has no error"}
    twins = json.dumps({"acceptance_criteria": [drafted[0], twin, *drafted[1:]]})
    analysis = await GoalAnalyzer(llm_provider=fake_llm(twins, both, twins, both)).analyze("edit a loan")
    assert [c.check for c in analysis.acceptance_criteria if c.id == "no-error"] == [None, None]  # nobody can say whose answer it is


@pytest.mark.anyio
async def test_such_checks_are_asked_about_once_however_often_the_goal_is_drafted(fake_llm) -> None:
    """Each turn may take three minutes. A draft with too few checks is drafted again, and that one is not asked about too."""
    drafted = json.loads(_with_an_unread_key()[0])["acceptance_criteria"]
    poor = json.dumps({"acceptance_criteria": [drafted[0], {"id": "none", "description": "Says nothing"}, {"id": "none-2", "description": "Nor this"}]})
    llm = fake_llm(poor, "no JSON", poor, "no JSON")
    await GoalAnalyzer(llm_provider=llm).analyze("edit a loan")
    assert len([prompt for prompt in llm.prompts if "is not a key of" in prompt]) == 1 and len(llm.prompts) == 3


@pytest.mark.anyio
async def test_runtime_check_not_duplicated_when_model_provides_one(fake_llm) -> None:
    reply = json.dumps({
        "acceptance_criteria": [
            {"id": "crit-clean", "description": "No errors", "check": {"expect": [{"kind": "no_errors"}]}},
        ]
    })
    analysis = await GoalAnalyzer(llm_provider=fake_llm(reply)).analyze("anything")
    assert [c.id for c in analysis.acceptance_criteria] == ["crit-clean"]


@pytest.mark.anyio
async def test_analysis_prompt_teaches_the_check_dsl(fake_llm) -> None:
    llm = fake_llm(json.dumps(LLM_CRITERIA))
    await GoalAnalyzer(llm_provider=llm).analyze("add a shopping cart")
    assert "add a shopping cart" in llm.prompts[0]
    assert '"kind": "no_errors"' in llm.prompts[0]
    assert "contract" in llm.prompts[0]


@pytest.mark.anyio
async def test_rule_based_analysis_compiles_quoted_ui_text_into_checks() -> None:
    analysis = await GoalAnalyzer().analyze("Create a landing page with a 'Get Started' button and a \"Pricing\" link.")
    by_id = {c.id: c for c in analysis.acceptance_criteria}

    runtime = by_id[RUNTIME_CRITERION_ID].check
    assert runtime is not None and runtime.expect[0].kind == "no_errors"
    button = by_id["crit-text-1"].check
    assert button is not None and button.expect[0].describe() == 'button "Get Started" is visible'
    link = by_id["crit-text-2"].check
    assert link is not None and link.expect[0].describe() == 'link "Pricing" is visible'
    assert analysis.required_text == ["Get Started", "Pricing"]


def test_apostrophes_are_not_quoted_ui_text() -> None:
    assert _quoted_ui_text("Don't break the user's cart") == []
    assert _quoted_ui_text("show 'Sold out' when stock is 0") == [("Sold out", None)]


@pytest.mark.anyio
async def test_existing_ui_grounds_the_prompt(fake_llm) -> None:
    llm = fake_llm(json.dumps(LLM_CRITERIA), json.dumps(LLM_CRITERIA))
    snapshot = '- button "Add task"\n- [data-testid="remaining-count"] text="0"'

    grounded = await GoalAnalyzer(llm_provider=llm).analyze("track remaining tasks", ui_snapshot=snapshot)
    await GoalAnalyzer(llm_provider=llm).analyze("track remaining tasks")

    assert snapshot in llm.prompts[0]
    assert "MUST be located exactly" in llm.prompts[0]
    assert "no rendered UI yet" in llm.prompts[1]
    assert grounded.generated_by == "llm"
    assert (await GoalAnalyzer().analyze("anything")).generated_by == "rules"


@pytest.mark.anyio
async def test_source_excerpt_is_offered_for_locators_only(fake_llm, tmp_path) -> None:
    (tmp_path / "index.html").write_text("<script>btn.setAttribute('aria-label','Complete '+v)</script>")
    llm = fake_llm(json.dumps(LLM_CRITERIA))
    await GoalAnalyzer(llm_provider=llm).analyze("mark tasks complete", RepositoryInspector().inspect(tmp_path))
    assert "aria-label','Complete '+v" in llm.prompts[0]
    assert "never from this code" in llm.prompts[0]


NO_CHECKS = json.dumps({"acceptance_criteria": [{"id": "crit-1", "description": "Tasks can be added"}]})


@pytest.mark.anyio
async def test_retries_once_when_router_picks_a_model_that_ignores_the_format(fake_llm) -> None:
    llm = fake_llm("User Safety: safe", json.dumps(LLM_CRITERIA))  # observed from openrouter/free
    analysis = await GoalAnalyzer(llm_provider=llm).analyze("add a shopping cart")
    assert len(llm.prompts) == 2
    assert analysis.generated_by == "llm"
    assert analysis.acceptance_criteria[0].id == "crit-add"


@pytest.mark.anyio
async def test_retries_when_reply_has_no_executable_checks_and_keeps_the_better_one(fake_llm) -> None:
    llm = fake_llm(NO_CHECKS, json.dumps(LLM_CRITERIA))
    analysis = await GoalAnalyzer(llm_provider=llm).analyze("add a shopping cart")
    assert len(llm.prompts) == 2
    assert analysis.acceptance_criteria[0].check is not None

    llm = fake_llm(NO_CHECKS, "User Safety: safe")
    analysis = await GoalAnalyzer(llm_provider=llm).analyze("add tasks")
    assert analysis.generated_by == "llm"  # judged criteria beat rule-based guesses
    assert [c.id for c in analysis.acceptance_criteria] == ["crit-1", RUNTIME_CRITERION_ID]


@pytest.mark.anyio
async def test_does_not_retry_a_rate_limited_api(fake_llm) -> None:
    llm = fake_llm(RuntimeError("Error code: 429 - rate limit exceeded"), json.dumps(LLM_CRITERIA))
    analysis = await GoalAnalyzer(llm_provider=llm).analyze("add a shopping cart")
    assert len(llm.prompts) == 1
    assert analysis.generated_by == "rules"


@pytest.mark.anyio
async def test_retries_when_only_trivial_criteria_are_executable(fake_llm) -> None:
    mostly_judged = json.dumps({
        "acceptance_criteria": [
            {"id": "crit-1", "description": "Tasks can be added"},
            {"id": "crit-2", "description": "Tasks can be completed"},
            {"id": "crit-3", "description": "Remaining count updates"},
            {"id": "crit-4", "description": "Starts empty",
             "check": {"expect": [{"kind": "text", "target": {"test_id": "remaining-count"}, "contains": "0"}]}},
        ]
    })
    llm = fake_llm(mostly_judged, json.dumps(LLM_CRITERIA))
    analysis = await GoalAnalyzer(llm_provider=llm).analyze("todo list")
    assert len(llm.prompts) == 2
    assert analysis.acceptance_criteria[0].id == "crit-add"


@pytest.mark.anyio
async def test_first_attempt_asks_for_json_mode_and_the_retry_does_not(fake_llm) -> None:
    llm = fake_llm("I cannot help with that.", '{"summary": "s", "acceptance_criteria": []}')
    await GoalAnalyzer(llm_provider=llm).analyze("Add a button")
    assert llm.kwargs[0] == {"response_format": {"type": "json_object"}}
    assert llm.kwargs[1] == {}


@pytest.mark.anyio
async def test_a_model_that_never_answers_times_out_and_falls_back() -> None:
    import asyncio as _asyncio

    from tests.conftest import FakeLLM

    class Hanging(FakeLLM):
        async def generate(self, prompt, system_instruction=None, tools=None, **kwargs):  # type: ignore[override]
            await _asyncio.sleep(60)
            raise AssertionError("unreachable")

    analysis = await GoalAnalyzer(llm_provider=Hanging(), timeout=0.2).analyze("Add a 'Save' button")
    assert analysis.generated_by == "rules"


@pytest.mark.anyio
async def test_a_key_or_a_sign_in_password_in_the_page_or_the_source_is_masked_before_drafting(fake_llm, monkeypatch) -> None:
    from contexer.verification.checks import MASK
    from contexer.workflow.inspector import RepositoryContext

    key = "sk-or-v1-" + "t3stK3y0" * 5
    exported = "made-up-exported-key-0f3a9c"
    password = "made-up-Passw0rd-417"
    monkeypatch.setenv("OPENROUTER_API_KEY", exported)
    context = RepositoryContext(
        project_name="todo", project_path=".", source_excerpt=f'const KEY = "{key}"; const OTHER = "{exported}";'
    )
    llm = fake_llm(json.dumps(LLM_CRITERIA))
    await GoalAnalyzer(llm_provider=llm).analyze(
        "add a shopping cart", context, f"heading 'Signed in, password {password}'", secrets=[password]
    )
    prompt = llm.prompts[0]
    assert "const KEY" in prompt and "Signed in, password " + MASK in prompt
    assert key not in prompt and exported not in prompt and password not in prompt
    assert "add a shopping cart" in prompt and '"kind": "no_errors"' in prompt  # the goal and the check language are whole
