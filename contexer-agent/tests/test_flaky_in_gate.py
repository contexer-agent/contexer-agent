"""`contexer verify` and `replay` name a flaky check, and the gate's decision says it (#216).

A check that fails and then passes when it is replayed counts as passed, and is flaky. `contexer run` said
so; the commands the CI gate runs did not: the terminal showed a plain pass, the check's row in
`report.html` showed no evidence, and the decision gave no reason, so the job summary and the PR status
said nothing. Only `result.json` marked it, on the check.

The decision stays a pass with exit 0. The terminal and the report row give the check a mark of its own and
a line with its first failure; the decision's reasons name it, and `--json` lists it on the decision.

The flaky app here is real: its status page says "Loading" the first time it is asked for, and "Ready" from
then on. The browser and the checks are real too.
"""

from __future__ import annotations

import io
import json
import re
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app, term
from contexer.cli.gate_cli import render_result
from contexer.config.project import ProjectConfigError, parse_project_config
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.evidence.report import render_report
from contexer.gate import ContractOutcome, RunResult, decide
from contexer.gate.decision import flaky_policy, running_in_ci
from contexer.github.status import status_description, step_summary
from contexer.graph import GraphController
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import AcceptanceCriterion, CriterionResult, VerificationResult
from contexer.verification.runner import CheckRunner
from tests.loop_helpers import CONTRACT_ID, GOOD_JS, RecordingAgent, copy_todo
from tests.loop_helpers import contract as todo_contract

READY = Check.model_validate(
    {
        "steps": [{"action": "goto", "value": "/status"}],
        "expect": [{"kind": "text", "target": {"role": "heading"}, "equals": "Ready"}],
    }
)


@pytest.fixture
def flaky_app() -> Iterator[tuple[str, dict[str, int]]]:
    """An app whose /status says "Loading" the first time it is loaded and "Ready" every time after."""
    loads = {"status": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/":
                word = "Home"
            elif self.path == "/status":
                loads["status"] += 1
                word = "Loading" if loads["status"] == 1 else "Ready"
            else:
                self.send_error(404)
                return
            body = f"<!doctype html><title>t</title><h1>{word}</h1>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/", loads
    finally:
        server.shutdown()
        server.server_close()


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_verify_names_a_flaky_check_everywhere_and_still_passes(tmp_path: Path, flaky_app: tuple[str, dict[str, int]]) -> None:
    url, loads = flaky_app
    project = tmp_path / "status-app"
    project.mkdir()
    contract = Contract(
        id="status",
        goal="The status page says the app is ready",
        criteria=[AcceptanceCriterion(id="ready", description="The status page says Ready", check=READY)],
    )
    ContractStore(project).save(contract.approved_by("tester"))

    result = CliRunner().invoke(
        app,
        ["verify", "--contract", "status", "--dir", str(project), "--url", url, "--json"],
        env={"COLUMNS": "200"},
    )

    assert result.exit_code == 0, result.output  # still a pass: it passed when it was replayed
    assert loads["status"] == 2  # it failed once and passed on the second replay: flaky

    # The terminal: a mark of its own and a line with its first failure, and the decision's reason.
    terminal = _flat(result.stderr)
    assert "The status page says Ready · ready · flaky" in terminal, result.stderr
    assert "It failed once and then passed on the same code. First failure:" in terminal
    assert '"Loading"' in terminal
    assert "PASS: 1 verified (1 flaky), 0 refuted, 0 unverified" in terminal
    assert "[status/ready] The status page says Ready: counts as passed, but it is flaky." in terminal

    # --json: the decision lists it, and its caveats name it (its reasons are what decided the outcome).
    decision = json.loads(result.stdout)["decision"]
    assert decision["outcome"] == "pass"
    assert decision["flaky"] == ["status/ready"] and decision["reasons"] == []
    assert any("[status/ready]" in said and "flaky" in said and '"Loading"' in said for said in decision["caveats"])

    # report.html: the row is marked flaky and says what the first replay saw.
    run = sorted((project / ".contexer" / "runs").iterdir())[-1]
    report = (run / "report.html").read_text(encoding="utf-8")
    row = re.search(r'<li class="crit crit-verified crit-flaky">.*?</li>', report, re.DOTALL)
    assert row is not None, report
    assert '<span class="tag tag-flaky">flaky</span>' in row[0]
    assert "It failed once and then passed on the same code. First failure:" in row[0]
    assert "&quot;Loading&quot;" in row[0]


# -- the same, on results built by hand: terminal, report, decision ------------------------------------


def _greets(*, flaky: bool) -> CriterionResult:
    check = CheckResult(
        criterion_id="greets",
        passed=True,
        outcomes=[ExpectationOutcome(description='heading "Hello" is visible', passed=True, actual="visible")],
        duration_seconds=1.2,
    )
    if flaky:
        check.flaky = True
        check.first_failure = 'expected heading "Hello" is visible, got not found'
    return CriterionResult(
        criterion_id="greets", description="Shows a greeting", passed=True, method="assertion",
        evidence=check.summary(), check_result=check,
    )  # fmt: skip


def _counts() -> CriterionResult:
    check = CheckResult(
        criterion_id="counts",
        passed=False,
        outcomes=[ExpectationOutcome(description='text of [data-testid="count"] equals "2 left"', passed=False, actual='"1 left"')],
        duration_seconds=2.4,
    )
    return CriterionResult(
        criterion_id="counts", description="Counts what is left", passed=False, method="assertion",
        evidence=check.summary(), check_result=check,
    )  # fmt: skip


def _tidy() -> CriterionResult:
    return CriterionResult(criterion_id="tidy", description="Looks tidy", passed=True, method="judgment", evidence="It looks tidy.")


def _run(results: list[CriterionResult]) -> RunResult:
    contract = Contract(
        id="home",
        goal="The home page greets and counts",
        criteria=[AcceptanceCriterion(id=r.criterion_id, description=r.description) for r in results],
    ).approved_by("tester")
    outcome = ContractOutcome(
        contract=contract, verification=VerificationResult(passed=all(r.passed for r in results), criteria_results=results)
    )
    return RunResult(
        run_id="r",
        project_dir="home",
        started_at="2026-12-07T00:00:00Z",
        duration_seconds=3.0,
        contracts=[outcome],
        decision=decide([outcome]),
    )


def _rendered(result: RunResult, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    out = io.StringIO()
    render_result(Console(file=out, width=200), result)
    return out.getvalue()


def test_a_flaky_check_gets_a_mark_of_its_own_and_its_first_failure_in_the_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    printed = _rendered(_run([_greets(flaky=True), _tidy()]), monkeypatch).splitlines()

    row = next(i for i, line in enumerate(printed) if "Shows a greeting" in line)
    assert printed[row].strip() == "! Shows a greeting · greets · flaky"
    assert printed[row + 1].strip() == (
        'It failed once and then passed on the same code. First failure: expected heading "Hello" is visible, got not found'
    )
    assert "PASS: 1 verified (1 flaky), 0 refuted, 0 unverified, 1 advisory" in printed
    assert any("[home/greets] Shows a greeting: counts as passed, but it is flaky." in line for line in printed)


def test_a_run_with_no_flaky_check_prints_what_it_printed_before(monkeypatch: pytest.MonkeyPatch) -> None:
    printed = _rendered(_run([_greets(flaky=False), _counts(), _tidy()]), monkeypatch)
    assert [line.rstrip() for line in printed.splitlines()] == [
        "",
        "The home page greets and counts",
        "home · approved",
        "  ✓ Shows a greeting · greets · proven",
        "  ✗ Counts what is left · counts · seen to fail",
        '      expected: text of [data-testid="count"] equals "2 left"',
        '      actual:   "1 left"',
        "  ✓ Looks tidy · tidy · LLM-judged",
        "",
        "FAIL: 1 verified, 1 refuted, 0 unverified, 1 advisory",
        '  • [home/counts] Counts what is left: expected text of [data-testid="count"] equals "2 left", got "1 left"',
        "",
        "Took        3.0s",
    ]


def test_the_report_row_of_a_flaky_check_names_it_with_its_first_failure() -> None:
    report = render_report(_run([_greets(flaky=True), _tidy()]))
    row = re.search(r'<li class="crit crit-verified crit-flaky">.*?</li>', report, re.DOTALL)
    assert row is not None, report
    assert '<span class="icon">!</span>' in row[0]
    assert '<span class="tag tag-flaky">flaky</span>' in row[0]
    assert "<details open>" in row[0]  # open, so the line is seen without a click
    assert (
        "It failed once and then passed on the same code. First failure: expected heading &quot;Hello&quot; is "
        "visible, got not found"
    ) in row[0]
    assert '<span class="lbl">Flaky</span>' in report  # the header counts it
    caveats = re.search(r"<h2>Caveats</h2>.*?</section>", report, re.DOTALL)
    assert caveats is not None and "[home/greets] Shows a greeting: counts as passed, but it is flaky." in caveats[0]
    assert "<h2>Why</h2>" not in report  # a pass has nothing that decided it against the change


def test_the_report_of_a_run_with_no_flaky_check_says_nothing_of_it() -> None:
    report = render_report(_run([_greets(flaky=False), _counts(), _tidy()]))
    assert "crit-flaky\"" not in report and "tag-flaky\"" not in report
    assert "It failed once" not in report and '<span class="lbl">Flaky</span>' not in report
    assert '<li class="crit crit-verified">' in report and '<span class="tag tag-proven">proven</span>' in report


# -- [gate] flaky: whether a flaky check passes the gate ------------------------------------------------
#
# In `contexer run` a flaky check counts as passed unless the project says otherwise. In the merge gate in CI
# it does not, unless the project says `[gate] flaky = "pass"`: a merge is where "it passed the second time"
# is paid for by everyone after. Either way the check is named.


def _status_project(tmp_path: Path, toml: str = "") -> Path:
    project = tmp_path / "status-app"
    project.mkdir()
    contract = Contract(
        id="status",
        goal="The status page says the app is ready",
        criteria=[AcceptanceCriterion(id="ready", description="The status page says Ready", check=READY)],
    )
    ContractStore(project).save(contract.approved_by("tester"))
    if toml:
        (project / "contexer.toml").write_text(toml, encoding="utf-8")
    return project


def _verify(project: Path, url: str, *, in_ci: bool, command: str = "verify") -> tuple[int, str, dict]:
    args = [command, "--dir", str(project), "--url", url, "--json"]
    if command == "verify":
        args[1:1] = ["--contract", "status"]
    env = {"COLUMNS": "200", **({"GITHUB_ACTIONS": "true", "CI": "true"} if in_ci else {})}
    result = CliRunner().invoke(app, args, env=env)
    return result.exit_code, _flat(result.stderr), json.loads(result.stdout)["decision"]


def test_decide_counts_a_flaky_check_as_failed_when_told_to() -> None:
    outcome = _run([_greets(flaky=True), _tidy()]).contracts[0]
    strict = decide([outcome], flaky="fail")
    assert strict.outcome == "fail" and strict.exit_code == 1
    assert strict.flaky == ["home/greets"] and strict.flaky_fails  # still named, and said to be what failed it
    assert (strict.verified, strict.refuted, strict.unverified) == (0, 1, 0)
    assert strict.headline() == "FAIL: 0 verified, 1 refuted (1 flaky), 0 unverified, 1 advisory"
    [reason] = strict.reasons
    assert reason.startswith("[home/greets] Shows a greeting: flaky, which does not pass here")
    assert "First failure:" in reason and '[gate] flaky = "pass"' in reason
    assert strict.caveats == []  # it is why, so it is a reason and not a caveat beside one
    lenient = decide([outcome], flaky="pass")
    assert lenient == decide([outcome]) and lenient.outcome == "pass" and lenient.flaky == ["home/greets"] and not lenient.flaky_fails


def test_a_check_that_is_not_flaky_is_decided_the_same_under_both_settings() -> None:
    outcome = _run([_greets(flaky=False), _counts(), _tidy()]).contracts[0]
    assert decide([outcome], flaky="fail") == decide([outcome], flaky="pass")


def test_the_setting_is_pass_or_fail_and_unset_until_the_project_says() -> None:
    assert parse_project_config(b"", Path("contexer.toml")).gate.flaky is None
    assert parse_project_config(b'[gate]\nflaky = "fail"\n', Path("contexer.toml")).gate.flaky == "fail"
    assert parse_project_config(b'[gate]\nflaky = "pass"\n', Path("contexer.toml")).gate.flaky == "pass"
    with pytest.raises(ProjectConfigError):
        parse_project_config(b'[gate]\nflaky = "warn"\n', Path("contexer.toml"))


def test_what_unset_means_depends_on_where_the_gate_runs() -> None:
    assert flaky_policy(None, in_ci=False) == "pass"
    assert flaky_policy(None, in_ci=True) == "fail"
    assert flaky_policy("pass", in_ci=True) == "pass"  # the project said so in so many words
    assert flaky_policy("fail", in_ci=False) == "fail"
    assert running_in_ci({"GITHUB_ACTIONS": "true"}) and running_in_ci({"CI": "1"})
    assert not running_in_ci({}) and not running_in_ci({"CI": "false"}) and not running_in_ci({"CI": ""})


def test_in_ci_the_gate_fails_on_a_flaky_check_and_names_it(tmp_path: Path, flaky_app: tuple[str, dict[str, int]]) -> None:
    url, loads = flaky_app
    code, terminal, decision = _verify(_status_project(tmp_path), url, in_ci=True)
    assert loads["status"] == 2  # it did pass on its second replay
    assert code == 1 and decision["outcome"] == "fail"
    assert decision["flaky"] == ["status/ready"] and decision["flaky_fails"] is True
    assert "The status page says Ready · ready · flaky" in terminal  # the row still says what it is
    assert "FAIL: 0 verified, 1 refuted (1 flaky), 0 unverified" in terminal
    assert "[status/ready] The status page says Ready: flaky, which does not pass here" in terminal


def test_replay_in_ci_fails_on_a_flaky_check_too(tmp_path: Path, flaky_app: tuple[str, dict[str, int]]) -> None:
    url, _loads = flaky_app
    code, _terminal, decision = _verify(_status_project(tmp_path), url, in_ci=True, command="replay")
    assert code == 1 and decision["flaky"] == ["status/ready"]


def test_in_ci_a_project_that_says_pass_keeps_the_pass_and_the_name(tmp_path: Path, flaky_app: tuple[str, dict[str, int]]) -> None:
    url, _loads = flaky_app
    code, terminal, decision = _verify(_status_project(tmp_path, '[gate]\nflaky = "pass"\n'), url, in_ci=True)
    assert code == 0 and decision["outcome"] == "pass" and decision["flaky"] == ["status/ready"]
    assert "PASS: 1 verified (1 flaky), 0 refuted, 0 unverified" in terminal
    assert "[status/ready] The status page says Ready: counts as passed, but it is flaky." in terminal


def test_on_a_persons_machine_fail_is_followed_when_the_project_says_it(tmp_path: Path, flaky_app: tuple[str, dict[str, int]]) -> None:
    url, _loads = flaky_app
    code, _terminal, decision = _verify(_status_project(tmp_path, '[gate]\nflaky = "fail"\n'), url, in_ci=False)
    assert code == 1 and decision["flaky"] == ["status/ready"]


def test_a_run_passes_a_flaky_check_unless_the_project_says_fail() -> None:
    assert RunSettings().flaky_policy == "pass"
    assert flaky_policy(None, in_ci=True, run=True) == "pass"  # `contexer run` in CI (the issue workflow) is a run
    assert flaky_policy("fail", in_ci=False, run=True) == "fail"


def test_the_status_and_the_summary_name_a_flaky_check_that_failed_the_gate() -> None:
    result = _run([_greets(flaky=True), _tidy()])
    result.decision = decide(result.contracts, flaky="fail")
    assert status_description(result.decision) == "Behaviour refuted in a browser: 0 verified, 1 refuted, 0 unverified, 1 flaky (home/greets)"
    summary = step_summary(result)
    assert "FAIL: 0 verified, 1 refuted (1 flaky)" in summary and "[home/greets] Shows a greeting: flaky, which does not pass here" in summary
    assert "| ⚠️ | `greets` Shows a greeting | proven, flaky |" in summary
    report = render_report(result)
    assert '<li class="crit crit-verified crit-flaky">' in report and "flaky, which does not pass here" in report


class _FlakyOnce(CheckRunner):
    """A runner that reports the page-load check, when it passes, as one that failed on its first replay."""

    async def run(self, *args: Any, **kwargs: Any) -> list[CheckResult]:
        results = await super().run(*args, **kwargs)
        for result in results:
            if result.passed and result.criterion_id == "loads-clean":
                result.flaky, result.first_failure = True, "expected no uncaught exceptions, got one"
        return results


@pytest.mark.anyio
@pytest.mark.parametrize(("policy", "terminal"), [("pass", "succeeded"), ("fail", "failed_checks")])
async def test_a_run_with_a_flaky_check_ends_as_the_setting_says(tmp_path: Path, policy: str, terminal: str) -> None:
    project = copy_todo(tmp_path)
    controller = GraphController(
        project,
        RecordingAgent([{"app.js": GOOD_JS + "\n// built\n"}]),
        RunSettings(max_repair_rounds=1, flaky_policy=policy),  # type: ignore[arg-type]
        runner=_FlakyOnce(action_timeout=1.5, expect_timeout=1.0),
    )
    outcome = await controller.run(todo_contract(project), [])
    assert outcome.terminal == terminal, outcome.reason
    assert "loads-clean" in outcome.reason and "flaky" in outcome.reason  # named in the run's last line either way
    assert len(outcome.attempts) == 1  # a pass on a second replay is nothing a coding turn can repair
    assert outcome.final is not None and outcome.final.decision.flaky == [f"{CONTRACT_ID}/loads-clean"]
    if policy == "fail":
        assert outcome.exit_code == 1 and '[gate] flaky = "fail"' in outcome.reason
        assert outcome.final.decision.outcome == "fail" and outcome.final.decision.flaky_fails
