"""GitHub's tokens by their shape: masked in every text, noted in a change, and not pushed.

An installation token, and so the GITHUB_TOKEN of a workflow, was ``ghs_`` and 36 letters and digits. Since 2026
it can be ``ghs_APPID_JWT``: about 520 characters, with dots, hyphens and underscores. One place says the shapes
(``llm/base.py: GITHUB_TOKEN``), for the masking and for the review and the push guards.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from contexer.crew.reviewer import prescan, secret_kind
from contexer.github.handoff import HandoffError, hand_off, make_patch, plan_handoff, publish_patch
from contexer.llm.base import sanitize_sensitive_text
from tests.test_handoff import FakeGitHub as PullsGitHub
from tests.test_handoff_ci import _nothing_reached_the_remote
from tests.test_handoff_inert import changed, checkout  # noqa: F401
from tests.test_handoff_patch import Repos, _approved, _outcome, repos  # noqa: F401
from tests.test_issue_flow import FakeGitHub, _contract

# Made up: no part of them was a token, and each is written in parts so that no scanner takes this file for a leak.
HEAD = "ey" + "JhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9"
BODY = "ey" + "Jpc3MiOiJtYWRlLXVwIiwibiI6MTIzNDU2fQ"
SIGNED = "MadeUpSignature_abc-DEF0123456789" * 12
JWT = f"{HEAD}.{BODY}.{SIGNED}"
OLD = "a1B2" * 9
TOKENS = {
    "installation": "gh" + f"s_1234567_{JWT}",
    "installation without an id": "gh" + f"s_{JWT}",
    **{f"old gh{kind}": f"gh{kind}_{OLD}" for kind in "pousr"},
    "fine-grained": "github" + f"_pat_{OLD}",
}
AROUND = ["%s", "GITHUB_TOKEN=%s", "token: '%s',", "\x1b[31m%s\x1b[0m", "\x1b[1;38;5;12m%s", "\\u001b[31m%s", "\x1b[m%s", "\\n%s", "https://x-access-token:%s@github.com/a/b", "see %s."]


@pytest.mark.parametrize("around", AROUND)
@pytest.mark.parametrize("token", TOKENS.values(), ids=TOKENS)
def test_every_form_is_masked_and_noted_wherever_it_stands(token: str, around: str) -> None:
    kind = "github_pat_" if token.startswith("github") else token[:4]
    # Of a web address the whole user and password go, not the token alone (addresses.py).
    left = around.replace("x-access-token:%s@", "").replace("%s", f"{kind}...[MASKED]")
    assert sanitize_sensitive_text(around.replace("%s", token)) == left
    assert secret_kind(around.replace("%s", token)) == "a GitHub token"


@pytest.mark.parametrize("at", [60, 120, 200])
def test_what_is_left_of_a_new_token_that_something_else_cut_is_masked(at: int) -> None:
    assert sanitize_sensitive_text(f"remote: {TOKENS['installation'][:at]}") == "remote: ghs_...[MASKED]"


@pytest.mark.parametrize(
    "name",
    [
        "ghs_installation_token_for_the_workflow_job_of_this_app",
        "ghs_123456_installation_token_for_the_workflow_job",
        "ghs_status_of_the_build.in_the_list_view.of_the_page",
        "my_ghs_" + OLD,
        "ghp_short",
        "github_pattern_for_the_names_of_all_our_branches",
        "ghs_eyJ",
    ],
)
def test_a_name_in_ordinary_code_stays(name: str) -> None:
    assert sanitize_sensitive_text(f"const {name} = 1;") == f"const {name} = 1;"
    assert secret_kind(f"const {name} = 1;") == ""


@pytest.mark.parametrize("key", ["sk-" + "proj9aB3cD4eF5gH6iJ7kL8", "AI" + "za" + "a1B2c" * 7])
def test_a_providers_key_after_a_colour_code_is_masked_too(key: str) -> None:
    assert key[4:] not in sanitize_sensitive_text(f"\x1b[31m{key}\x1b[0m")


@pytest.mark.parametrize("unit", ["ghs_", "ghs_1_eyJ", "[31m", "eyJhbGciOiJ.", "ghs_1_eyJhbGciOiJ."])
def test_a_long_text_is_masked_in_little_time(unit: str) -> None:
    began = time.process_time()
    sanitize_sensitive_text(unit * (400_000 // len(unit)))
    assert time.process_time() - began < 5


@pytest.mark.parametrize("name", ["installation", "old ghr"])
def test_a_patch_that_adds_one_is_not_published(repos: Repos, name: str) -> None:  # noqa: F811
    token = TOKENS[name]
    line = f"// GITHUB_TOKEN={token}\n"
    [note] = [n for n in prescan(f"--- a/a.js\n+++ b/a.js\n@@ -0,0 +1 @@\n+{line}") if n.severity == "high"]
    assert token[:12] not in note.explanation

    built = repos.clone("built")
    plan = plan_handoff(built)
    (built / "config.js").write_text(line, encoding="utf-8")
    patch = make_patch(plan, _outcome("config.js"), _approved())
    assert patch
    with pytest.raises(HandoffError, match="looks like a secret") as refused:
        publish_patch(plan_handoff(repos.clone("fresh")), patch, _outcome(), _contract(), approved_by="alice", client_factory=FakeGitHub().client)
    assert token[:12] not in str(refused.value) and repos.heads() == ["main"]


@pytest.mark.parametrize("name", ["installation", "old ghr"])
def test_a_change_that_adds_one_is_not_pushed(checkout: Path, name: str) -> None:  # noqa: F811
    token = TOKENS[name]
    line = f"// GITHUB_TOKEN={token}\n"
    own = plan_handoff(checkout)
    outcome, contract = changed(checkout, {"app.js": line})
    pulls = PullsGitHub()
    handoff = hand_off(own, outcome, contract, client_factory=pulls.factory)
    _nothing_reached_the_remote(checkout, handoff, pulls)
    assert handoff is not None and "looks like a secret" in handoff.note and token[:12] not in handoff.note
