"""Self-contained HTML evidence report and machine-readable result for a run.

The report is what a reviewer opens instead of re-testing by hand, so it puts
the verdict and the failures first, shows expected vs. actual for every
refuted check, and inlines the screenshot each check was judged on. It needs
no network access: styles are inline and images are data URIs.
"""

from __future__ import annotations

import base64
import html
import json
from pathlib import Path

from contexer.contract.reading import first_line, first_of
from contexer.evidence.rundir import PROMPT_FILE, RunDir, write_whole
from contexer.evidence.screenshots import image_in_run
from contexer.gate.models import (
    AS_FOUND,
    WHOSE_DATA,
    AgentRunSummary,
    CommandRow,
    ContractOutcome,
    LookRow,
    LookSummary,
    RunResult,
    records_read_line,
)
from contexer.verification.checks import PAUSE_ADVICE
from contexer.verification.left_data import at_the_end
from contexer.verification.models import CriterionResult

_METHOD_LABELS = {"assertion": "proven", "judgment": "LLM-judged", "heuristic": "heuristic"}
# The tag of a check replayed by code that did not pass, by its verdict.
_NOT_PROVEN_TAGS = {"refuted": "seen to fail", "unverified": "not decided"}
_VERDICT_ICONS = {"verified": "✓", "refuted": "✗", "unverified": "?"}
_OUTCOME_LABELS = {"pass": "Pass", "fail": "Fail", "needs_action": "Needs action", "error": "Error"}
_LOG_TAIL_LINES = 80


def write_evidence(result: RunResult, run: RunDir) -> tuple[Path, Path]:
    """Write ``result.json`` and ``report.html`` into the run directory."""
    write_whole(run.result_json, result_json(result))
    run.report_html.write_text(render_report(result), encoding="utf-8")
    return run.result_json, run.report_html


def result_json(result: RunResult) -> str:
    """JSON without the bulky page capture (full HTML and inline screenshot)."""
    data = result.model_dump(
        mode="json",
        exclude={"load": {"html", "screenshot_base64", "visible_text"}},
    )
    for outcome in data.get("contracts", []):
        for c in outcome.get("contract", {}).get("criteria", []):
            if c.get("check") is None:
                c.pop("check", None)
    return json.dumps(data, indent=2, ensure_ascii=False)


def render_report(result: RunResult) -> str:
    decision = result.decision
    project = Path(result.project_dir).name or result.project_dir
    outcome = decision.outcome
    sections = [
        _header(result, project),
        _reasons(result),
        _caveats(result),
        _data_section(result),
        _earlier_section(result),
        _agent_run_section(result),
        _restyle_section(result),
        _look_section(result),
        *(_contract_section(o, result.run_dir, set(decision.stale), set(decision.not_judged)) for o in _ordered(result.contracts)),
        _load_section(result),
        _log_section(result),
        _footer(result),
    ]
    body = "\n".join(s for s in sections if s)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Contexer · {_e(project)} · {_e(_OUTCOME_LABELS[outcome])}</title>
<style>{_CSS}</style>
</head>
<body class="outcome-{outcome}">
<main>
{body}
</main>
</body>
</html>
"""


# -- sections ----------------------------------------------------------------


def _header(result: RunResult, project: str) -> str:
    d = result.decision
    stats = [
        ("Verified", d.verified, "ok"),
        ("Refuted", d.refuted, "bad"),
        ("Unverified", d.unverified, "warn"),
        ("Advisory", d.advisory, "muted"),
    ]
    if d.stale:  # a pass beside these is not a clean pass, so the header says it too
        stats.append(("Already failing before", len(d.stale), "warn"))
    if d.not_judged:  # nor is a pass beside a check nothing could judge
        stats.append(("Not judged", len(d.not_judged), "warn"))
    if d.flaky:  # counted among the verified ones, and failed once on this code
        stats.append(("Flaky", len(d.flaky), "warn"))
    if d.stubbed:  # counted among the verified ones, and answered from a fixture, not by the live service
        stats.append(("Stubbed", len(d.stubbed), "warn"))
    stat_html = "".join(
        f'<div class="stat stat-{cls}"><span class="num">{n}</span><span class="lbl">{label}</span></div>'
        for label, n, cls in stats
    )
    mode = "gate" if result.require_approval else "ad-hoc goal"
    meta = [
        ("App", f'<a href="{_e(result.app_url)}">{_e(result.app_url)}</a>' if result.app_url else "—"),
        ("Started", _e(result.started_at)),
        ("Duration", f"{result.duration_seconds:.1f}s"),
        ("Mode", mode),
        ("Run", f"<code>{_e(result.run_id)}</code>"),
    ]
    meta_html = "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in meta)
    return f"""<header class="hero">
  <div class="hero-top">
    <div>
      <p class="eyebrow">Contexer acceptance report</p>
      <h1>{_e(project)}</h1>
    </div>
    <span class="badge badge-{d.outcome}">{_e(_OUTCOME_LABELS[d.outcome])}</span>
  </div>
  <div class="stats">{stat_html}</div>
  <dl class="meta">{meta_html}</dl>
</header>"""


def _reasons(result: RunResult) -> str:
    reasons = result.decision.reasons
    if result.error:
        reasons = [result.error, *reasons]
    if not reasons:
        return ""
    items = "".join(f"<li>{_e(r)}</li>" for r in reasons[:30])
    more = f"<li class='muted'>… and {len(reasons) - 30} more</li>" if len(reasons) > 30 else ""
    return f'<section class="card reasons"><h2>Why</h2><ul>{items}{more}</ul></section>'


def _caveats(result: RunResult) -> str:
    """What is true of the decision without having decided it: the checks that passed only on a second replay."""
    caveats = result.decision.caveats
    if not caveats:
        return ""
    items = "".join(f"<li>{_e(c)}</li>" for c in caveats[:30])
    return f'<section class="card reasons"><h2>Caveats</h2><ul>{items}</ul></section>'


def _data_section(result: RunResult) -> str:
    """Once, what to do about data that earlier checks may have left, when a failed check says that they may have (#537)."""
    named = any("[app] reset" in said for said in [*result.decision.reasons, *result.decision.caveats])
    if named or not result.may_have_saved or not result.says_what_was_left():
        return ""
    return f'<section class="card reasons"><h2>Data</h2><ul><li>{_e(at_the_end(len(result.may_have_saved)))}</li></ul></section>'


def _earlier_section(result: RunResult) -> str:
    """Earlier approved checks that fail in this state: the ones the run broke, and the ones that failed before it."""
    d = result.decision
    described = {f"{o.contract.id}/{c.id}": c.description for o in result.contracts for c in o.contract.criteria}
    replayed = {
        f"{o.contract.id}/{r.criterion_id}": r for o in result.contracts for r in (o.verification.criteria_results if o.verification else [])
    }

    def item(label: str, tail: str = "") -> str:
        why = _why_not_proven(replayed[label]) if label in replayed else ""
        reason = f"<div class='muted'>{_e(why)}</div>" if why else ""
        return f"<li>{_e(described.get(label, label))} <code>{_e(label)}</code>{_e(tail)}{reason}</li>"

    parts: list[str] = []
    if d.regressions:
        items = "".join(item(label, f", broken in attempt {n}") for label, n in d.regressions.items())
        parts.append(f"<p><strong>Regressions.</strong> These passed before this change and fail now:</p><ul>{items}</ul>")
    if d.stale:
        items = "".join(item(label, f": {since}" if (since := d.since(label)) else "") for label in d.stale)
        parts.append(
            "<p><strong>Not proven.</strong> These were already failing before this change. They did not count "
            f"toward the verdict, and nobody was asked to repair them:</p><ul>{items}</ul>"
        )
    if d.no_baseline:
        items = "".join(item(label) for label in d.no_baseline)
        parts.append(
            "<p><strong>Not judged.</strong> These fail, and the earlier checks were not replayed before the first turn, "
            "so nothing says whether they passed before this change. They did not count toward the verdict, nobody "
            f"was asked to repair them, and they are not proven:</p><ul>{items}</ul>"
        )
    if d.fails_as_found:
        items = "".join(item(label, f": on the code as it was found, {seen.there}") for label, seen in d.fails_as_found.items())
        why = f" ({_e(d.fails_as_found_why)})" if d.fails_as_found_why else ""
        parts.append(
            f"<p><strong>Not judged.</strong> These passed before this change, and {AS_FOUND.format(verb='fail')}{why}. {_e(WHOSE_DATA)} "
            f"They did not count toward the verdict, nobody was asked to repair them, and they are not proven:</p><ul>{items}</ul>"
            f"<p>{_e(d.to_judge_line())}</p>"
        )
    if result.agent_run is not None and result.agent_run.baseline_ran is False:
        why = result.agent_run.baseline_why.rstrip(".")
        parts.append(
            f"<p class='muted'>The earlier checks could not be replayed before the first turn{': ' + _e(why) if why else ''}. "
            "Nothing says which of them were already failing, so an earlier check that fails is not judged: it is not "
            "counted against this change, and it is not proven.</p>"
        )
    if not parts:
        return ""
    return f'<section class="card reasons"><h2>Earlier behaviours</h2>{"".join(parts)}</section>'


def _why_not_proven(result: CriterionResult) -> str:
    """Why a check did not pass, as its replay recorded it, with the advice the terminal gave (graph/facts.py)."""
    held = result.check_result
    if held is not None and held.limited:
        return held.limit_line()  # the app's rate limit moved the browser: that is the reason, not the sign-in
    if held is not None and held.redirect:
        moved = f"The app sent the browser {held.redirect} before the check did anything there"
        return moved + (f"; {held.redirect_advice}" if held.redirect_advice else "") + "."
    return " ".join((result.evidence or (held.summary() if held is not None else "")).split())


def _contract_section(
    outcome: ContractOutcome, run_dir: str = "", stale: set[str] | None = None, not_judged: set[str] | None = None
) -> str:
    contract = outcome.contract
    status = outcome.status
    if status == "approved" and contract.approval:
        approval = contract.approval
        status_html = (
            f'<span class="pill pill-ok">approved</span> by {_e(approval.by)} · {_e(approval.at[:10])} · '
            f"<code>{_e(approval.sha256[:12])}</code>"
        )
    elif status == "modified":
        status_html = '<span class="pill pill-warn">modified after approval</span>'
    else:
        status_html = '<span class="pill pill-warn">draft — not approved</span>'

    rows: list[str] = []
    if outcome.error:
        rows.append(f'<p class="bad">{_e(outcome.error)}</p>')
    verification = outcome.verification
    results = {r.criterion_id: r for r in verification.criteria_results} if verification else {}
    for criterion in contract.criteria:
        result = results.get(criterion.id)
        steps = criterion.check.describe_lines() if criterion.check else []
        before = f"{contract.id}/{criterion.id}" in (stale or set())
        unjudged = f"{contract.id}/{criterion.id}" in (not_judged or set())
        rows.append(_criterion_row(criterion.id, criterion.description, steps, result, run_dir, failing_before=before, not_judged=unjudged))
    if verification and not verification.criteria_results and verification.reason:
        rows.append(f'<p class="bad">{_e(verification.reason)}</p>')

    return f"""<section class="card contract">
  <div class="contract-head">
    <h2>{_e(contract.goal)}</h2>
    <p class="muted"><code>{_e(contract.id)}</code> · {status_html}</p>
  </div>
  <ol class="criteria">{''.join(rows)}</ol>
</section>"""


def _criterion_row(
    cid: str,
    description: str,
    steps: list[str],
    result: CriterionResult | None,
    run_dir: str = "",
    *,
    failing_before: bool = False,
    not_judged: bool = False,
) -> str:
    if result is None:
        return (
            f'<li class="crit crit-unverified"><div class="crit-line"><span class="icon">?</span>'
            f'<span class="desc">{_e(description)}</span><span class="tag">not run</span></div></li>'
        )
    verdict = result.verdict
    method = _METHOD_LABELS.get(result.method, result.method)
    method_cls = "proven" if result.proven else "judged"
    if result.proven and verdict != "verified":
        # A check replayed by code that did not pass is not "proven": the tag says what happened to it.
        method = "failing before this change" if failing_before else "not judged" if not_judged else _NOT_PROVEN_TAGS.get(verdict, "not proven")
        method_cls = "judged"
    check = result.check_result
    duration = f"{check.duration_seconds:.1f}s" if check else ""
    # Counted as passed, but it failed once on this code: its own icon and tag, and what it saw then.
    flaky = verdict == "verified" and check is not None and check.flaky
    icon, row_cls = (_VERDICT_ICONS[verdict], f"crit-{verdict}")
    if flaky:
        icon, row_cls, method, method_cls = "!", f"crit-{verdict} crit-flaky", "flaky", "flaky"

    details: list[str] = []
    if steps:
        details.append("<pre class='steps'>" + _e("\n".join(steps)) + "</pre>")
    if check is not None:
        if flaky:
            details.append(f"<p class='warn'>{_e(check.flaky_line())}</p>")
        if check.stubbed:
            details.append(f"<p class='warn'>{_e(check.stubbed_line())}</p>")
        details += [f"<p class='warn'>{_e(fact.line())}</p>" for fact in check.out_of_sight]
        if check.failed_step:
            details.append(f"<p class='warn'>Could not perform {_e(check.failed_step)}</p>")
        if check.near:  # the target was not on the page: the closest things it has (#257)
            details.append(f"<p class='warn'>{_e(check.near)}</p>")
        failed = [o for o in check.outcomes if not o.passed]
        if failed:
            table = "".join(
                f"<tr><td>{_e(o.description)}</td><td class='bad'>{_e(o.actual)}</td></tr>" for o in failed
            )
            details.append(f"<table class='diff'><tr><th>Expected</th><th>Actual</th></tr>{table}</table>")
        if check.several:  # its `within` matched several elements (#376)
            details.append(f"<p class='warn'>Where they are: {_e(check.several)}</p>")
        if check.other_line():  # its two replays failed for different reasons (#353)
            details.append(f"<p class='warn'>{_e(check.other_line())}</p>")
        if check.left_data:  # what may be in the app's data (#537, `_data_section`)
            details.append(f"<p class='warn'>{_e(check.left_data)}</p>")
        if verdict != "verified" and check.request_lines():
            asked = "".join(f"<li>{_e(r)}</li>" for r in check.request_lines()[:5])
            details.append(f"<p>Requests that failed or were slow:</p><ul class='errors'>{asked}</ul>")
        if verdict != "verified" and check.writes:
            details.append(f"<p class='muted'>Sent to the app: {_e(', '.join(check.writes))}</p>")
        if check.page_errors:
            errs = "".join(f"<li>{_e(e)}</li>" for e in check.page_errors[:5])
            details.append(f"<p class='bad'>Uncaught exceptions:</p><ul class='errors'>{errs}</ul>")
        if check.ui_at_failure:
            details.append(
                "<details><summary>What the page offered instead</summary>"
                f"<pre>{_e(check.ui_at_failure)}</pre></details>"
            )
        image = _data_uri(check.screenshot, run_dir)
        if image:
            details.append(f'<figure><img src="{image}" alt="Page when {_e(cid)} was judged" loading="lazy"></figure>')
        if check.trace:
            details.append(
                f"<p class='muted'>Trace: <code>{_e(check.trace)}</code> — open with "
                f"<code>npx playwright show-trace</code></p>"
            )
    elif result.evidence:
        details.append(f"<p class='muted'>{_e(result.evidence)}</p>")

    open_attr = " open" if verdict != "verified" or flaky else ""
    return f"""<li class="crit {row_cls}">
  <details{open_attr}>
    <summary class="crit-line">
      <span class="icon">{icon}</span>
      <span class="desc"><code>{_e(cid)}</code> {_e(description)}</span>
      <span class="tag tag-{method_cls}">{_e(method)}</span>
      <span class="dur">{duration}</span>
    </summary>
    <div class="crit-body">{''.join(details)}</div>
  </details>
</li>"""


_TERMINAL_LABELS = {
    "succeeded": ("Every check proven", "ok"),
    "failed_checks": ("Checks still failing", "bad"),
    "needs_human": ("Needs a human decision", "warn"),
    "budget_exhausted": ("Budget used up", "warn"),
    "timed_out": ("Out of time", "warn"),
    "tampered": ("Agent edited the contract", "bad"),
    "agent_error": ("Coding agent failed", "bad"),
    "app_error": ("App did not start", "bad"),
    "cancelled": ("Stopped", "warn"),
    "internal_error": ("Contexer failed", "bad"),
}


def _agent_run_section(result: RunResult) -> str:
    run = result.agent_run
    if run is None:
        return ""
    label, cls = _TERMINAL_LABELS.get(run.terminal, (run.terminal, "muted"))
    d = result.decision
    if run.terminal == "succeeded" and d.verified != d.total:
        # "Every" only when every check was proven: one that was failing before the run, or was judged, is not.
        label = f"{d.proven_count()} proven"
    if run.terminal == "succeeded" and run.caveats:
        cls = "warn"  # proven, and the reason under it says what was not finished: not the colour of "all is well"
    first = first_line(run.narrowed, run.read_first, run.disputed) if run.terminal == "succeeded" else ""
    if first:  # what the review disputes, for which reading of the goal, what to read: before the count (#314, #371, #355)
        label, cls = first, "warn"
    rows: list[str] = []
    for a in run.attempts:
        best = " <span class='pill pill-ok'>kept</span>" if a.n == run.best_attempt else ""
        counts = f"{a.verified} ✓ · {a.refuted} ✗ · {a.unverified} ?" if a.outcome != "error" else "—"
        status = a.agent_status if a.agent_status == "completed" else f"{a.agent_status}: {a.agent_error or ''}"
        session = " (fresh session)" if a.fresh_session and a.n > 1 else ""
        files = ", ".join(a.changed_files[:6]) + (f" +{len(a.changed_files) - 6}" if len(a.changed_files) > 6 else "")
        cost = f" · ${a.cost_usd:.2f}" if a.cost_usd else ""
        note = f"<div class='muted'>{_e(a.note)}</div>" if a.note else ""
        model = f"<div class='muted'>{_e(a.model)}</div>" if a.model else ""  # a run that switched coding models
        summary = (
            f"<details><summary class='muted'>Agent's own summary (not evidence)</summary>"
            f"<pre>{_e(a.agent_summary)}</pre></details>"
            if a.agent_summary
            else ""
        )
        rows.append(
            f"<tr><td>{a.n}{best}</td><td>{_e(a.kind)}{_e(session)}{model}{_prompt(result.run_dir, a.n)}</td>"
            f"<td>{_e(status)}<div class='muted'>{a.duration_seconds:.0f}s{_e(cost)}</div></td>"
            f"<td>{_e(files) or '<span class=muted>none</span>'}</td>"
            f"<td><span class='{_OUTCOME_CLASS.get(a.outcome, 'muted')}'>{_e(_OUTCOME_LABELS.get(a.outcome, a.outcome))}</span>"
            f"<div class='muted'>{counts}</div>{note}{summary}</td></tr>"
        )
    table = (
        "<table class='diff attempts'><tr><th>#</th><th>Turn</th><th>Agent</th><th>Files changed</th>"
        f"<th>Contexer's verdict</th></tr>{''.join(rows)}</table>"
    )
    cost = f" · total ${run.cost_usd:.2f}" if run.cost_usd else ""
    # Said when the coding agent's calls named Contexer's own records: it changes no verdict (#301).
    read = records_read_line(run.records_read)
    records = f"<p class='warn'>{_e(read)}</p>" if read else ""
    readings = "".join(f"<p class='warn'>{_e(reading.line())} {reading.nobody()}</p>" for reading in run.narrowed)
    readings += "".join(f"<p class='muted'>Covers: {_e(reading.without())}</p>" for reading in run.approved_readings)
    readings += "".join(f"<p class='muted'>{_e(line)}</p>" for line in run.unused_fields)
    if run.flagged:  # what the checks were approved with, where the run did not succeed (#317)
        listed = "".join(f"<li>{_e(flag)}</li>" for flag in run.approved_flags)
        readings += f"<details><summary class='warn'>Approved with flags: {_e(run.flagged)}</summary><ul>{listed}</ul></details>"
    if run.disputed and run.read_first:  # the first line is the dispute's
        readings += f"<p class='warn'>Read before merging: {_e(first_of(run.read_first))}</p>"
    diff = (
        f"<details><summary>Final diff</summary><pre class='log'>{_e(run.diff)}</pre></details>"
        if run.diff.strip()
        else ""
    )
    return f"""<section class="card">
  <h2>Agent run</h2>
  <p><span class="{cls}"><strong>{_e(label)}</strong></span> · {_e(run.agent)}{_e(cost)}</p>
  <p class="muted">{_e(run.reason)}</p>
  {readings}
  {records}
  {_limit_waits(run)}
  {table}
  {_loop_details(run, result.run_dir)}
  {diff}
</section>"""


def _limit_waits(run: AgentRunSummary) -> str:
    """What the run's checks waited for the app's rate limit, and the setting that spaces them (#302); '' for none."""
    names = (("baseline", "the baseline"), ("replays", "the replays"))
    waited = [f"{run.limit_waits[name]:.1f}s of {words}" for name, words in names if run.limit_waits.get(name, 0.0) >= 1.0]
    if not waited:
        return ""
    return f"<p class='muted'>{_e(' and '.join(waited))} went to waiting for the app's rate limit (429). {_e(PAUSE_ADVICE)}</p>"


# A prompt longer than this is cut in the report; the file in the attempt's folder is whole.
_PROMPT_CHARS = 60_000


def _transcript(run_dir: str, agent: str) -> str:
    """The file with what an agent did. The designer of ``contexer deslop`` worked before the run, in the folder of the list."""
    before = agent == "designer" and not (Path(run_dir or ".") / "agents" / "designer.jsonl").is_file()
    return "<span class='muted'>before the run, for its look</span>" if before else f"<code>agents/{_e(agent)}.jsonl</code>"


def _prompt(run_dir: str, n: int) -> str:
    """What the coding agent was sent for attempt ``n``, from the file the run kept. Empty when there is none.

    The file was masked when it was written. It is read only as a plain file inside the run's folder:
    in Actions the report is uploaded, so a link out of the folder is not followed.
    """
    if not run_dir:
        return ""
    name = f"attempt-{n}/{PROMPT_FILE}"
    try:
        folder = Path(run_dir).resolve()
        file = (folder / name).resolve()
        if not file.is_relative_to(folder) or not file.is_file():
            return ""
        with file.open(encoding="utf-8", errors="replace") as handle:
            text = handle.read(_PROMPT_CHARS + 1)
    except OSError:
        return ""
    cut = ""
    if len(text) > _PROMPT_CHARS:
        text = text[:_PROMPT_CHARS]
        cut = f"<p class='muted'>Cut here; the whole text is in <code>{_e(name)}</code>.</p>"
    return (
        "<details><summary class='muted'>What the coding agent was asked</summary>"
        f"<p class='muted'><code>{_e(name)}</code> in the run folder, with secrets masked. It can quote text from the app.</p>"
        f"<pre>{_e(text)}</pre>{cut}</details>"
    )


_MOVE_LABELS = {
    "repair_same_session": "Repair in the same session",
    "fresh_approach": "Fresh approach",
    "rollback_and_retry": "Roll back to the best attempt and retry",
    "ask_user": "Ask the user",
    "stop": "Stop",
}


def _command_ending(command: CommandRow) -> str:
    """``passed in 12 s``, ``failed (exit 1) in 40 s``, ``timed out after 600 s``, ``not run: npm is not installed``.

    A command that failed and was run once more shows both runs: ``failed (exit 1) in 41 s, then passed in 38 s
    with no change: unstable``.
    """
    if command.retried:
        first = f"<span class='bad'>failed</span> (exit {_e(str(command.first_exit_code))}) in {command.first_seconds:.0f} s"
        then = _command_ending(command.model_copy(update={"retried": False}))
        return f"{first}, then {then} with no change: unstable" if command.status == "passed" else f"{first}, then {then}"
    if command.status == "timed_out":
        limit = f"{command.limit:g} s" if command.limit is not None else f"{command.seconds:.0f} s"
        return f"<span class='warn'>timed out after {_e(limit)}</span>: not known to pass"
    if command.status == "not_run":
        why = f": {_e(command.output_tail)}" if command.output_tail.strip() else ""
        return f"<span class='warn'>not run</span>{why}"
    if command.status == "failed":
        before = {"failed": "; it was failing before this change too", "unstable": "; it failed once before this change too", "passed": "; it passed before this change"}
        return f"<span class='bad'>failed</span> (exit {_e(str(command.exit_code))}) in {command.seconds:.0f} s{before.get(command.before, '')}"
    return f"{_e(command.status)} in {command.seconds:.0f} s"


def _loop_details(run: AgentRunSummary, run_dir: str) -> str:
    """What only the graph engine records: the intent, each triage decision, and Contexer's own agents."""
    parts: list[str] = []
    if run.intent_id or run.corrections:
        intent = f"Intent: <code>.contexer/intent/{_e(run.intent_id)}.md</code>" if run.intent_id else ""
        corrections = "".join(f"<li>{_e(text)}</li>" for text in run.corrections)
        parts.append(
            f"<h3>Intent</h3><p class='muted'>{intent}</p>"
            + (f"<p>Corrections given during the run:</p><ul>{corrections}</ul>" if corrections else "")
        )
    if run.assumed:
        parts.append(
            "<h3>Assumed without asking</h3><p class='muted'>Choices the goal does not settle, taken when the checks were drafted, in a model's words.</p>"
            f"<ul>{''.join(f'<li>{_e(line)}</li>' for line in run.assumed)}</ul>"
        )
    if run.triage:
        rows = "".join(
            f"<tr><td>{d.attempt}</td><td>{_e(_MOVE_LABELS.get(d.move, d.move))}</td>"
            f"<td>{'a model' if d.source == 'model' else 'the rules'}</td><td>{_e(d.reason)}"
            + (f"<div class='muted'>{_e(d.rejected)}</div>" if d.rejected else "")
            + "</td></tr>"
            for d in run.triage
        )
        parts.append(
            "<h3>Triage</h3><p class='muted'>What was decided after each attempt that did not pass. A decision can "
            "choose how to repair; it cannot make a run pass.</p>"
            f"<table class='diff attempts'><tr><th>After attempt</th><th>Decision</th><th>Decided by</th><th>Reason</th></tr>{rows}</table>"
        )
    # What was measured on the pages has a section of its own, with the pictures (`_look_section`).
    read = [n for n in run.review if run.look is None or n.source != "browser"]
    if read:
        rows = "".join(
            f"<tr><td>{_e(n.severity)}</td><td>{_e(n.category)}</td>"
            f"<td><code>{_e(n.file)}{f':{n.line}' if n.line else ''}</code></td>"
            f"<td>{_e(n.found_by or ('a program' if n.backed else 'a model (advice)'))}</td><td>{_e(n.explanation)}"
            + (f"<div class='muted'><code>{_e(n.seen)}</code></div>" if n.source == "scan" and n.seen else "")
            # What a model's note shows for its claim: the input it names, and the line code found where it points.
            + (f"<div class='muted'>Case: {_e(n.case)}</div>" if n.case else "")
            + (f"<div class='muted'>{'Line the change removed' if n.quote_removed else 'Line'}: <code>{_e(n.quote)}</code></div>" if n.quote else "")
            + "</td></tr>"
            for n in read
        )
        parts.append(
            "<h3>Review</h3><p class='muted'>What reading the diff found after every check passed. A note does not "
            "change the verdict: the checks decide that.</p>"
            f"<table class='diff attempts'><tr><th>Severity</th><th>About</th><th>Where</th><th>Found by</th><th>Note</th></tr>{rows}</table>"
        )
    if run.note_repair is not None:
        done = run.note_repair
        notes = "".join(f"<li>{_e(note.severity)}, <code>{_e(note.where)}</code>: {_e(note.explanation)}</li>" for note in done.notes)
        said = f"<p class='muted'>The coding agent's own words, which nobody checked: {_e(done.agent_says)}</p>" if done.agent_says else ""
        parts.append(f"<h3>Repair after a model's note</h3><p>{_e(done.line)}</p><p class='muted'>What it was asked about, as the code was before that turn:</p><ul>{notes}</ul>{said}")
    if run.commands:
        rows = "".join(f"<tr><td><code>{_e(c.command)}</code></td><td>{_command_ending(c)}</td></tr>" for c in run.commands)
        parts.append(
            "<h3>The project's own commands</h3><p class='muted'>Run after every check passed, each with a time "
            "limit; one that failed was run once more before a repair was asked for. They were run before the first "
            "turn too: one that was failing then is not this change's to fix, and no repair was asked for it. A command "
            "that did not finish, or was not run, says nothing about the change.</p>"
            f"<table class='diff attempts'><tr><th>Command</th><th>How it ended</th></tr>{rows}</table>"
        )
    if run.agents:
        rows = "".join(
            f"<tr><td>{_e(a.agent)}</td><td>{a.steps}</td><td>{a.tokens_in:,} in · {a.tokens_out:,} out</td>"
            f"<td>{f'${a.cost_usd:.4f}' if a.cost_usd is not None else '—'}</td>"
            f"<td>{_transcript(run_dir, a.agent)}</td></tr>"
            for a in run.agents
        )
        parts.append(
            "<h3>Contexer's agents</h3>"
            f"<table class='diff attempts'><tr><th>Agent</th><th>Steps</th><th>Tokens</th><th>Cost</th><th>Transcript</th></tr>{rows}</table>"
        )
    return "\n".join(parts)


_LOOK_KINDS = {"broken": "Broken", "slop": "Looks generated", "drift": "New to this app"}
# A report is one file that is mailed and uploaded: pictures of this many pages, at the narrowest and the widest width.
_LOOK_PAGES = 6
_REST_PAGES = 3  # and of this many that no check ends on


_RESTYLED = {"gone": "ok", "still there": "bad", "not measured": "warn", "unclear": "warn"}


def _restyle_section(result: RunResult) -> str:
    """The list a person approved to go, and what became of each thing on it. '' for a run that had no such list."""
    look = result.agent_run.look if result.agent_run is not None else None
    if look is None or look.restyle is None:
        return ""
    restyle = look.restyle
    gone = sum(item.state == "gone" for item in restyle.items)
    comes = f"A new look comes instead: {_e(restyle.look)}." if restyle.style == "fresh" else "What is not on the list was to stay: the app&#x27;s own style."
    rows = "".join(
        f"<tr><td>{_e(item.said)}<div class='muted'>{_e(item.seen)}</div></td><td><code>{_e(item.path)}</code></td>"
        f"<td class='{_RESTYLED[item.state]}'>{_e(item.state)}{f' at {_e(_widths(item.widths))}' if item.widths else ''}</td></tr>"
        for item in restyle.items
    )
    measured = (
        "The run ended before the pages were measured to the end: a thing nobody can tell of is not measured."
        if restyle.cut_short
        else "Measured in the browser after the change."
    )
    approved = "A person approved this list with the checks." if restyle.by_person else "It was approved with --yes: nobody reviewed this list."
    return (
        f"<section class='card'><h2>What was approved to go</h2><p>{gone} of {len(restyle.items)} gone. {comes}</p>"
        f"<p class='muted'>{measured} {approved}</p>"
        f"<table class='diff attempts'><tr><th>What</th><th>Page</th><th>Now</th></tr>{rows}</table></section>"
    )


def _look_section(result: RunResult) -> str:
    """How the pages look after the run's change, beside how they looked before it. Measured, and never a verdict."""
    look = result.agent_run.look if result.agent_run is not None else None
    if look is None:
        return ""
    if look.why:
        return f"<section class='card'><h2>How it looks</h2><p class='muted'>Not measured: {_e(look.why.rstrip('.'))}. This changes no verdict.</p></section>"
    parts = [
        f"<p class='muted'>{_look_pages(look)} It never changes the verdict: only an approved check does. What the app had before the "
        "change is not listed.</p>"
    ]
    if look.found:
        rows = "".join(
            f"<tr><td>{_e(_LOOK_KINDS.get(f.family, f.family))}"
            + ("<div class='muted'>the goal asks for it</div>" if f.asked_for else "")
            + f"</td><td>{_e(f.said)}</td><td>{_e(f.seen)}</td></tr>"
            for f in look.found
        )
        parts.append(f"<table class='diff attempts'><tr><th>Kind</th><th>Measured</th><th>Where</th></tr>{rows}</table>")
        if look.more:
            parts.append(f"<p class='muted'>and {look.more} more</p>")
    elif look.unclear or look.allowed or look.partly or look.why_before:  # the notes below say what is open
        parts.append("<p>Nothing that is known to come from this change.</p>")
    elif look.new_app:
        parts.append("<p>Nothing broken and nothing that looks generated.</p>")
    else:
        parts.append(
            "<p>This change brought nothing broken, nothing that looks generated, and no colour, font, text size, corner or shadow "
            "the app did not have.</p>"
        )
    notes = _look_notes(look)
    if notes:
        parts.append("<ul class='muted'>" + "".join(f"<li>{_e(note)}</li>" for note in notes) + "</ul>")
    rows_shown = [*[row for row in look.rows if not row.rest][:_LOOK_PAGES], *[row for row in look.rows if row.rest][:_REST_PAGES]]
    pictures = "".join(_look_pictures(row, result.run_dir) for row in rows_shown)
    if pictures:
        parts.append(f"<details><summary>Before and after</summary>{pictures}</details>")
    return f"<section class='card'><h2>How it looks</h2>{''.join(parts)}</section>"


def _look_pages(look: LookSummary) -> str:
    """Which pages were measured, how they were found, and in what: Contexer's own words and numbers."""
    pages, ended_on = f"{look.pages} page{'' if look.pages == 1 else 's'}", look.pages - look.rest
    left = f"as the passed checks left {'it' if ended_on == 1 else 'them'}"
    if look.rest:
        said = f"{pages} at {_e(_widths(look.widths))}: {ended_on} {left}, and {look.rest} that no check ends on, as {'it opens' if look.rest == 1 else 'they open'}"
    else:
        said = f"{pages}, {left}, at {_e(_widths(look.widths))}"
    dark = " A page that has a dark mode was measured in it too." if look.dark else ""
    return f"Measured in the browser on {said}.{dark}"


def _look_notes(look: LookSummary) -> list[str]:
    """What the measurement does not know, or was told to leave out: said, so that an empty table is not read as "all is well"."""
    notes: list[str] = []
    if look.new_app:
        notes.append("The project held no page before the run, so everything on these pages came with the change.")
    elif look.why_before:
        notes.append(f"How it looked before the change was not measured, or not all of it: {look.why_before.rstrip('.')}.")
    if look.partly:
        notes.append(f"Not all of it was measured after the change: {look.partly.rstrip('.')}.")
    if look.unclear:
        one = look.unclear == 1
        notes.append(
            f"{look.unclear} more {'thing was' if one else 'things were'} seen in a state nobody measured before the change, or on a text nobody could "
            f"judge then: nothing says whether the change made {'it' if one else 'them'}, so {'it is' if one else 'they are'} counted and not listed."
        )
    if look.allowed:
        notes.append(f"{look.allowed} left out: [look] allow in contexer.toml names {'its rule' if look.allowed == 1 else 'their rules'}.")
    if look.unknown_contrast:
        one = look.unknown_contrast == 1
        notes.append(f"{look.unknown_contrast} text{' lies' if one else 's lie'} over an image, a gradient, another layer or a background that changes: contrast not judged.")
    if look.frames_left_out:
        one = look.frames_left_out == 1
        notes.append(f"{look.frames_left_out} frame{' shows' if one else 's show'} a page of another site, and {'was' if one else 'were'} not looked at.")
    if look.linked:  # to open a page can change something: whoever wonders what did can see which pages Contexer went to
        notes.append(f"Opened only because a page links to {'it' if len(look.linked) == 1 else 'them'}: {', '.join(look.linked)}.")
    why = look.why_not_opened.rstrip(".")
    if look.not_opened:
        one = look.not_opened == 1
        more = f"{look.not_opened} more page{' is' if one else 's are'} linked to and {'was' if one else 'were'} not opened"
        notes.append(f"{more}: {why}." if why else f"{more}; [look] linked_pages in contexer.toml says how many are.")
    elif why:
        notes.append(f"Not every page that no check ends on was opened: {why}.")
    return notes


def _widths(widths: list[int]) -> str:
    """``375, 768 and 1280 px``."""
    names = [str(width) for width in widths]
    return (" and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names)) + " px"


def _look_pictures(row: LookRow, run_dir: str) -> str:
    """One page before and after, side by side, at the narrowest and the widest width there is a picture of. '' without one."""
    if not run_dir or not row.after:
        return ""
    pairs = [_look_pair(f"at {width} px", row.before.get(width, ""), row.after[width], row.no_before, run_dir) for width in sorted({min(row.after), max(row.after)})]
    if row.dark_after:
        # Without one from before, all that is known is that the page showed no dark mode, or that nobody looked for one.
        pairs.append(_look_pair("in dark mode", row.dark_before, row.dark_after, row.no_before, run_dir))
    if not any(pairs):
        return ""
    how = f"after, as the check {_e(row.check)} left it" if row.check else "no check ends on this page" if row.rest else ""
    how = f" <span class='muted'>{how}</span>" if how else ""
    return f"<h3><code>{_e(row.path)}</code>{how}</h3>{''.join(pairs)}"


def _look_pair(what: str, before: str, after: str, no_before: str, run_dir: str) -> str:
    """The two pictures of one page side by side, ``what`` over them. '' when there is none from after the change."""
    cells: list[str] = []
    for when, shot in (("Before", before), ("After", after)):
        uri = _data_uri(str(Path(run_dir) / shot), run_dir) if shot else ""
        if uri:
            cells.append(f"<figure><figcaption class='muted'>{when}</figcaption><img src=\"{uri}\" alt=\"{when} the change, {what}\"></figure>")
        elif when == "Before":
            cells.append(f"<figure><figcaption class='muted'>{when}</figcaption><p class='muted'>{_e(no_before or 'no picture')}</p></figure>")
    return f"<p class='muted'>{what}</p><div class='pair'>{''.join(cells)}</div>" if len(cells) == 2 else ""


_OUTCOME_CLASS = {"pass": "ok", "fail": "bad", "needs_action": "warn", "error": "bad"}


def _load_section(result: RunResult) -> str:
    load = result.load
    if load is None or load.no_browser:  # no page was opened: the verdict says why
        return ""
    parts: list[str] = []
    title = f"“{_e(load.page_title)}”" if load.page_title else "untitled page"
    status = f"HTTP {load.status_code}" if load.status_code else ("unreachable" if not load.success else "")
    parts.append(f"<p class='muted'>{title} · {_e(status)}</p>")
    if load.page_errors:
        errs = "".join(f"<li>{_e(e)}</li>" for e in load.page_errors[:5])
        parts.append(f"<p class='bad'>Uncaught exceptions on load:</p><ul class='errors'>{errs}</ul>")
    image = _data_uri(load.screenshot_path, result.run_dir)
    if image:
        parts.append(f'<figure><img src="{image}" alt="Page on load" loading="lazy"></figure>')
    return (
        "<section class='card'><details><summary><h2 class='inline'>Page on load</h2></summary>"
        f"{''.join(parts)}</details></section>"
    )


def _log_section(result: RunResult) -> str:
    tail = result.server_log_tail.strip()
    if not tail:
        return ""
    lines = tail.splitlines()[-_LOG_TAIL_LINES:]
    return (
        "<section class='card'><details><summary><h2 class='inline'>Server log (last lines)</h2></summary>"
        f"<pre class='log'>{_e(chr(10).join(lines))}</pre></details></section>"
    )


def _footer(result: RunResult) -> str:
    # The browser as it said of itself when it was launched; a result written before that was recorded has none.
    browser = result.browser.describe() if result.browser is not None else "Chromium"
    return (
        f"<footer><p><strong>proven</strong> verdicts come from executing the check in {_e(browser)}. "
        "<strong>LLM-judged</strong> and <strong>heuristic</strong> verdicts are advisory and never pass the gate "
        f"on their own.</p><p class='muted'>Contexer {_e(result.contexer_version)} · "
        f"<code>{_e(result.run_dir)}</code></p></footer>"
    )


# -- helpers -----------------------------------------------------------------


def _ordered(outcomes: list[ContractOutcome]) -> list[ContractOutcome]:
    """Contracts with failures first, so the reader starts where the problem is."""

    def rank(o: ContractOutcome) -> int:
        if o.error:
            return 0
        v = o.verification
        if v is None:
            return 0
        verdicts = {r.verdict for r in v.criteria_results}
        if "refuted" in verdicts:
            return 1
        if "unverified" in verdicts or o.status != "approved":
            return 2
        return 3

    return sorted(outcomes, key=rank)


def _data_uri(path: str | None, run_dir: str = "") -> str:
    """An image of the run, inlined. Only an image, and with ``run_dir`` only one from that folder.

    A result can name any path as a screenshot, and in Actions the report is uploaded as an artifact:
    a file that is not an image, or that lies outside the run's folder, is left out.
    """
    if not path:
        return ""
    file = Path(path)
    data = image_in_run(file, run_dir or file.parent, (".png", ".jpg", ".jpeg"), limit=None)
    if data is None:
        return ""
    mime = "image/png" if file.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


_CSS = """
:root {
  --bg: #f6f7f9; --card: #ffffff; --text: #16181d; --muted: #5f6672; --border: #e3e6eb;
  --ok: #157f3b; --ok-bg: #e5f5ea; --bad: #b42318; --bad-bg: #fdecea; --warn: #9a5b00; --warn-bg: #fdf3e1;
  --code-bg: #f0f2f5; --accent: #2f5bd3;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f1115; --card: #171a21; --text: #e7e9ee; --muted: #9aa3b2; --border: #272c36;
    --ok: #4cc27a; --ok-bg: #12301f; --bad: #ff6b5e; --bad-bg: #3a1714; --warn: #f0b04a; --warn-bg: #3a2a10;
    --code-bg: #1f232c; --accent: #7c9cff;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }
main { max-width: 980px; margin: 0 auto; padding: 24px 16px 48px; }
a { color: var(--accent); }
code, pre { font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; font-size: 13px; }
code { background: var(--code-bg); padding: 1px 5px; border-radius: 4px; }
pre { background: var(--code-bg); padding: 10px 12px; border-radius: 8px; overflow-x: auto; white-space: pre-wrap; }
h1 { font-size: 26px; margin: 2px 0 0; }
h2 { font-size: 17px; margin: 0; }
h2.inline { display: inline; }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin-top: 16px; }
.hero { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px 18px; }
.hero-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.eyebrow { margin: 0; color: var(--muted); font-size: 13px; text-transform: uppercase; letter-spacing: .06em; }
.badge { font-weight: 700; padding: 6px 14px; border-radius: 999px; font-size: 15px; white-space: nowrap; }
.badge-pass { background: var(--ok-bg); color: var(--ok); }
.badge-fail { background: var(--bad-bg); color: var(--bad); }
.badge-needs_action { background: var(--warn-bg); color: var(--warn); }
.badge-error { background: var(--bad-bg); color: var(--bad); }
.stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-top: 16px; }
.stat { border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; }
.stat .num { font-size: 22px; font-weight: 700; }
.stat .lbl { color: var(--muted); font-size: 13px; }
.stat-ok .num { color: var(--ok); } .stat-bad .num { color: var(--bad); } .stat-warn .num { color: var(--warn); }
.stat-muted .num { color: var(--muted); }
.meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 8px 16px; margin: 16px 0 0; }
.meta dt { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .05em; }
.meta dd { margin: 0; overflow-wrap: anywhere; }
.reasons ul { margin: 8px 0 0; padding-left: 20px; }
.reasons li { margin: 4px 0; overflow-wrap: anywhere; }
.contract-head p { margin: 4px 0 0; }
.pill { padding: 1px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }
.pill-ok { background: var(--ok-bg); color: var(--ok); } .pill-warn { background: var(--warn-bg); color: var(--warn); }
.criteria { list-style: none; padding: 0; margin: 12px 0 0; }
.crit { border-top: 1px solid var(--border); }
.crit > details > summary { list-style: none; cursor: pointer; }
.crit > details > summary::-webkit-details-marker { display: none; }
.crit-line { display: flex; align-items: baseline; gap: 10px; padding: 10px 2px; }
.crit-line .icon { width: 20px; flex: none; font-weight: 700; text-align: center; }
.crit-line .desc { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.crit-verified .icon { color: var(--ok); } .crit-refuted .icon { color: var(--bad); } .crit-unverified .icon { color: var(--warn); }
.crit-verified.crit-flaky .icon { color: var(--warn); }
.tag { font-size: 12px; padding: 1px 8px; border-radius: 999px; border: 1px solid var(--border); white-space: nowrap; }
.tag-proven { color: var(--ok); border-color: var(--ok); }
.tag-judged, .tag-flaky { color: var(--warn); border-color: var(--warn); }
.dur { color: var(--muted); font-size: 12px; width: 44px; text-align: right; flex: none; }
.crit-body { padding: 0 2px 12px 30px; }
.diff { border-collapse: collapse; width: 100%; margin: 8px 0; font-size: 14px; }
.diff th, .diff td { text-align: left; border: 1px solid var(--border); padding: 6px 8px; vertical-align: top; overflow-wrap: anywhere; }
.diff th { color: var(--muted); font-weight: 600; font-size: 12px; text-transform: uppercase; }
figure { margin: 10px 0 0; }
figure img { max-width: 100%; border: 1px solid var(--border); border-radius: 8px; display: block; }
.pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: start; }
.errors { margin: 4px 0; padding-left: 20px; }
.ok { color: var(--ok); } .bad { color: var(--bad); } .warn { color: var(--warn); } .muted { color: var(--muted); }
.log { max-height: 360px; overflow-y: auto; }
footer { margin-top: 24px; color: var(--muted); font-size: 13px; }
@media (max-width: 560px) {
  .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .crit-body { padding-left: 4px; }
  .dur { display: none; }
}
"""
