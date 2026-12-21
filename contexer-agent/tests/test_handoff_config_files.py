"""The files ``contexer.toml`` names for the checks, and the hand-over (#310).

Seen on a live run: the committed contract needed ``tests/fixtures/opportunities-search.json``, which
``[checks.routes]`` names and git did not have, so nobody else could replay it. The note only said that
``contexer.toml`` itself was not in git.

Real git and a bare remote, the fake GitHub; the results are written by hand, so no browser runs here.
"""

from __future__ import annotations

from pathlib import Path

from contexer.config.project import parse_project_config
from contexer.github.handoff import hand_off, plan_handoff
from contexer.github.left_behind import config_files
from tests.test_handoff import FakeGitHub, git, repo  # noqa: F401  (repo is a fixture)
from tests.test_handoff_unproven import _change, _outcome, _three

CONFIG = """\
[checks.routes]
"/api/search*" = "tests/fixtures/opportunities-search.json"
"api.example.com" = "tests/fixtures/tracked.json"

[auth]
url = "/login"
steps = [
  { action = "upload", target = { label = "Avatar" }, value = "tests/fixtures/avatar.png" },
  { action = "click", target = { role = "button", name = "Sign in" } },
]
expect = [{ kind = "url", contains = "/" }]
"""


def test_the_config_names_its_fixtures_and_the_files_its_sign_in_uploads() -> None:
    config = parse_project_config(CONFIG.encode("utf-8"), Path("contexer.toml"))
    assert config_files(config) == [
        "tests/fixtures/avatar.png",
        "tests/fixtures/opportunities-search.json",
        "tests/fixtures/tracked.json",
    ]
    assert config_files(parse_project_config(None, Path("contexer.toml"))) == []


def _with_fixtures(root: Path) -> None:
    """``contexer.toml`` and one fixture committed; the other fixture and the uploaded file only in the working folder."""
    fixtures = root / "tests" / "fixtures"
    fixtures.mkdir(parents=True)
    (root / "contexer.toml").write_text(CONFIG, encoding="utf-8")
    (fixtures / "tracked.json").write_text("{}\n", encoding="utf-8")
    git(root, "add", "contexer.toml", "tests/fixtures/tracked.json")
    git(root, "commit", "--quiet", "-m", "how the checks run")
    git(root, "push", "--quiet", "origin", "main")
    (fixtures / "opportunities-search.json").write_text('{"items": []}\n', encoding="utf-8")
    (fixtures / "avatar.png").write_bytes(b"\x89PNG\r\n")


def test_a_fixture_the_checks_need_that_is_not_in_git_is_named(repo: Path) -> None:  # noqa: F811
    _with_fixtures(repo)
    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)
    github = FakeGitHub()  # noqa: F811

    handoff = hand_off(plan, _outcome(contract, ["passed"] * 3), contract, client_factory=github.factory)

    assert handoff is not None and handoff.is_pull_request
    said = "The checks need tests/fixtures/avatar.png, tests/fixtures/opportunities-search.json, which are not in git"
    assert said in handoff.note and "tracked.json" not in handoff.note
    body = github.pulls[0]["body"]
    assert "**The checks need `tests/fixtures/avatar.png`, `tests/fixtures/opportunities-search.json`, which are not in git.**" in body
    assert "tracked.json" not in body and body.index("The checks need") < body.index("### Goal")
    # Named, not published: nobody chose to push them.
    assert "opportunities-search.json" not in git(repo, "show", "--name-only", "--format=", "HEAD")


def test_a_fixture_that_git_ignores_or_holds_is_not_named(repo: Path) -> None:  # noqa: F811
    _with_fixtures(repo)
    (repo / ".git" / "info" / "exclude").write_text("tests/fixtures/avatar.png\n", encoding="utf-8")
    git(repo, "add", "tests/fixtures/opportunities-search.json")
    git(repo, "commit", "--quiet", "-m", "the fixture")
    git(repo, "push", "--quiet", "origin", "main")
    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)
    github = FakeGitHub()  # noqa: F811

    handoff = hand_off(plan, _outcome(contract, ["passed"] * 3), contract, client_factory=github.factory)

    assert handoff is not None and "The checks need" not in handoff.note and "The checks need" not in github.pulls[0]["body"]


def test_an_untracked_config_is_still_said_and_its_fixture_too(repo: Path) -> None:  # noqa: F811
    fixtures = repo / "tests" / "fixtures"
    fixtures.mkdir(parents=True)
    (repo / "contexer.toml").write_text('[checks.routes]\n"/api/search*" = "tests/fixtures/search.json"\n', encoding="utf-8")
    (fixtures / "search.json").write_text("{}\n", encoding="utf-8")
    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)

    handoff = hand_off(plan, _outcome(contract, ["passed"] * 3), contract, client_factory=FakeGitHub().factory)

    assert handoff is not None
    assert "contexer.toml is not in git" in handoff.note
    assert "The checks need tests/fixtures/search.json, which is not in git" in handoff.note


def test_a_config_that_cannot_be_read_stops_no_hand_over(repo: Path) -> None:  # noqa: F811
    (repo / "contexer.toml").write_text("[checks\n", encoding="utf-8")
    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)

    handoff = hand_off(plan, _outcome(contract, ["passed"] * 3), contract, client_factory=FakeGitHub().factory)

    assert handoff is not None and handoff.is_pull_request and "The checks need" not in handoff.note
