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

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app, term
from contexer.cli.gate_cli import render_result
from contexer.contract import Contract, ContractStore
from contexer.evidence.report import render_report
from contexer.gate import ContractOutcome, RunResult, decide
from contexer.verification.checks import Check, CheckResult, ExpectationOutcome
from contexer.verification.models import AcceptanceCriterion, CriterionResult, VerificationResult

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
        "  ✗ Counts what is left · counts · proven",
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
