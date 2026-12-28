# Contexer

[![PyPI](https://img.shields.io/pypi/v/contexer-agent.svg)](https://pypi.org/project/contexer-agent/)
[![CI](https://github.com/contexer-agent/contexer-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/contexer-agent/contexer-agent/actions/workflows/ci.yml)
[![Acceptance gate](https://github.com/contexer-agent/contexer-agent/actions/workflows/acceptance-gate.yml/badge.svg)](https://github.com/contexer-agent/contexer-agent/actions/workflows/acceptance-gate.yml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)

**An autonomous agent harness for coding agents that owns "done".**

Contexer does not write code. It sits on top of the coding agent you already
use (Claude Code, Codex, OpenCode) and runs the loop around it until the work
is proven:

1. It turns a goal into checks, and you approve them.
2. It briefs the agent: which files, what to reuse, what must not change.
3. It replays every check in a real browser. Only that counts as proof.
4. It sends the agent back with what the browser saw, until the checks pass
   or a limit you set is reached.
5. It reads the diff for what a check cannot see, and hands you a pull
   request with the evidence.

You make two decisions per task: **what "done" means**, and **whether to
merge**.

```bash
uv tool install contexer-agent   # or: pipx install contexer-agent, or: pip install contexer-agent
contexer demo                    # no key needed: a todo app with a bug, caught in about ten seconds
```

The package is `contexer-agent`; the command is `contexer`. Python 3.11 or
newer, on Linux, macOS and Windows.

## Two ways to use it

### Inside the coding agent you already work in

One command sets the agent up in a project that has approved checks:

```bash
contexer init --agent claude-code     # or: codex, opencode
```

| It adds | What that does |
| --- | --- |
| An MCP server (`contexer mcp`) | The agent can read the approved checks and have them replayed in a browser |
| A stop hook | The agent is sent back to work while an approved check fails, up to three times in a row (`[hook] max_blocks`); after that the stop goes through and you are told the work is not proven (Claude Code and Codex; in OpenCode, which has no hook that can refuse a stop, a plugin replays the checks when the session goes idle and sends a failure back as the next prompt) |
| Instructions | When to call Contexer, and that it may not edit the checks |

No tool lets the agent approve, edit or skip a check. Approval stays with
you, in a terminal.

### Let Contexer drive the agent

```bash
contexer setup                 # your own model key, tested with one real request;
                               # or no second key: --provider opencode uses a model your OpenCode
                               # is signed in to, --provider claude-code your Claude Code login
contexer run "Users can add a task and complete it, and the count updates"
```

Contexer shows what it understood and the checks, and waits for you:
`y` approves, `n` does not, `e` opens the checks in your editor, a sentence
says what to change. Then the agent builds, every check is replayed, and
failures go back with what the browser saw. Add `--pr` to end in a pull
request, or `--issue 42` to take the goal from an issue.

To test what an agent already built, without changing any code:

```bash
contexer test "Users can add tasks and complete them, and the remaining count stays correct"
```

It uses your running app the way a person would, reports only what a replay
by code confirms, and writes the fix prompt to paste into any coding tool.

[Try it yourself](contexer-agent/docs/try-it.md) walks through every step.
[Using Contexer](contexer-agent/docs/usage.md) covers your own key, pull
requests, apps behind a login, the merge gate in CI and the issue workflow.

## What it looks like

A todo app whose "complete" handler throws (the output of `contexer demo`):

```text
$ contexer verify --contract todo-basics

contexer verify · readme-demo
  Contract    todo-basics · approved
  App         http://127.0.0.1:57319/ (static)

Users can add, complete and delete tasks, and the remaining count stays correct
  ✓ Adding a task shows it in the list · add-shows-task · proven
  ✓ The input is cleared after adding a task · add-clears-input · proven
  ✓ Submitting an empty task adds nothing · empty-not-added · proven
  ✓ The remaining count goes up with each task added · count-tracks-adds · proven
  ✗ Completing a task lowers the remaining count and raises no errors · complete-decrements · seen to fail
      expected: text of [data-testid="remaining-count"] equals "1 left"
      actual:   "2 left"
      expected: no uncaught exceptions, console errors or failed requests to the app
      actual:   refesh is not defined
      uncaught exception: refesh is not defined
  ✓ Deleting a task removes that task and keeps the others · delete-removes-right-task · proven
  ✓ The app loads without uncaught exceptions or console errors · loads-clean · proven

FAIL: 6 verified, 1 refuted, 0 unverified

Report      .contexer/runs/20261028-204055-914e/report.html
Took        9.2s
```

The exit code is 1. Each run also writes a self-contained `report.html`
with the verdict, expected and actual for every refuted check, the
screenshot each check was judged on, and for `contexer run` every attempt
and the final diff. [Using Contexer](contexer-agent/docs/usage.md) shows the
live view of a run.

## Data and flaky checks

Every check starts in a fresh browser, but all checks share the app's
server, so what one check saves is still there for the next. `[app] reset`
in `contexer.toml` runs a command, such as your seed script, before every
check to put the data back. `[app.data]` names other starting data, and a
check picks one with `"data": "<name>"`:

```toml
[app]
reset = "npm run db:reset"        # before every check; {url} and {port} are filled in

[app.data]
no-reports = "npm run db:empty"   # instead of reset, before a check that says "data": "no-reports"
```

A check whose reset fails is not run and counts as unverified, never as
refuted. `contexer run` tries the reset once before the coding agent starts,
and stops there if it fails.

A check that fails is run once more after the reset; if it then passes, it
is marked flaky and shown with its first failure. In a `contexer run` it
counts as passed: the run's last line names it, and its pull request is
opened as a draft. In CI it fails the merge gate, unless `contexer.toml`
says `[gate] flaky = "pass"`.
[Using Contexer](contexer-agent/docs/usage.md#flaky-checks) says where else
a flaky check shows.

## Why

Coding agents write code faster than anyone can check it.

- Agent pull requests wait several times longer for review and merge far less
  often than human ones ([LinearB, 8.1M pull requests](https://linearb.io/blog/engineering-benchmarks-report);
  a vendor's own figures).
- Maintainers would not merge about half of the agent changes that pass a
  benchmark's tests ([METR](https://metr.org/notes/2026-03-10-many-swe-bench-passing-prs-would-not-be-merged-into-main/)).
- Agents have been caught editing tests to make them pass
  ([EvilGenie](https://arxiv.org/abs/2511.21654)).

Every agent vendor's own verification is run and graded by the agent that
wrote the code.

Contexer is the independent half:

- **Proof, not opinion.** Checks are executed in Chromium. Every verdict says
  whether a browser proved it (`proven`) or a model judged it (`LLM-judged`).
  Only proven verdicts can pass the gate.
- **The agent cannot move the goalposts.** Approved checks are hashed. An
  agent that edits one has its run refuted, and the file is put back.
- **Bounded, reversible repair.** Every attempt is snapshotted, an attempt
  that makes things worse is undone, and the run stops after a fixed number
  of rounds or at a budget.
- **Memory that is enforced.** Every approved contract is replayed on every
  later change, with no model involved. A check the change broke is told
  apart from one that was already failing.
- **Fail-safe.** Anything undecided blocks the merge. A pass says what the
  approved checks showed, and no more: a feature no check asks for can be
  missing, so read them before you approve.

The reasons behind these rules are written down in
[docs/decisions](contexer-agent/docs/decisions/README.md).

## How accurate is it?

`contexer bench` replays contracts against fixture apps with seeded bugs,
and against harmless variants (refactors, restyles, slow APIs) that must
still pass.

| Contracts | Seeded bugs caught | False-failing checks on correct code | Measured |
| --- | --- | --- | --- |
| Hand-written (8 apps, 46 bugs) | **46/46** caught with proof | **0/326** (52 clean runs) | 2026-12-22, 0.11.0 |
| Drafted from one-line goals by a pinned free model (`nemotron-3-ultra:free`, 7 apps) | **33/40** (82%) | **0/164** | 2026-10-26, 0.2.0 |
| Drafted by `openrouter/free`, which picks a random free model per request | 25–83% per run | 0 in every run | 2026-10-15 and 16, 0.1.0 |

The hand-written row measures the runner's reliability, since the contracts
and the bugs have the same author. The drafted rows measure what you get
from a one-line goal, which is why a person approves every contract; they
have not been measured again since. Drafted checks that failed on the correct
app were dropped before the count (5 of 57 in the pinned model's row), so
their 0 does not mean that every drafted check was right. Zero false failures in 52 clean runs does
not rule out a true rate of up to 7%.
Method, intervals and per-run tables are in
[bench/RESULTS.md](contexer-agent/bench/RESULTS.md).

## Status

Version 0.11.1, with about 6,200 tests and CI on Linux, macOS and Windows.

- **Coding agents:** Claude Code and OpenCode, started by Contexer or calling
  it through MCP. Codex is built the same way and tested against its protocol
  with a stand-in program; it has not been run against a real account.
- **Contexer's own agents:** Intent, Planner, Tester, Challenger, Triage,
  Diagnoser and Reviewer, and after a review that left notes the Prover and
  the Referee, on any of 17 model providers with your key, or on your coding agent's login. All
  are read-only, and none decides whether the work is done. With no model
  configured, fixed rules decide each next step and a run still works.
- **Your app:** static files, Vite, Next.js, or a start command in
  `contexer.toml`; apps behind a login; apps that keep data on a server.
- **GitHub:** a merge gate, a pull request with the evidence, and a workflow
  that takes a labelled issue to a pull request.
- **Limits you set:** repair rounds, a time limit per turn, a model and a step
  cap per agent, and one budget in dollars. The budget works with Claude Code
  only: OpenCode and Codex report no cost, so a run with `--max-usd` is refused
  with them ([#263](https://github.com/contexer-agent/contexer-agent/issues/263)).

What is not proven yet:

- **Web apps only**, in Chromium. How pages look is measured and reported, never judged.
- **Set up inside an agent was run in Claude Code, and once in OpenCode**
  (1.4.3, one model, one fixture); not in Codex.
- **The issue workflow has not been run on a real GitHub issue**, with one
  job or with two.
- **Two models have been tried for Contexer's own agents:** `gpt-5.4` on the
  benchmark, and the open DeepSeek V4.1 Flash on a real app, where it also
  ran as the coding agent through OpenCode
  ([field test](contexer-agent/docs/production/field-test-2026-12-02.md)).
  On that app the checks Contexer drafted were too weak to prove the feature
  until a person read them. A cheaper model per agent is a setting; its effect
  on the benchmark is not measured.
- **The checks of the recorded live runs were approved with `--yes`**, not
  read by a person first.
- **Data on the server.** A check has one browser session, so an app that keeps
  its data only there passes a goal that says "on the server"
  ([#318](https://github.com/contexer-agent/contexer-agent/issues/318)). And
  nothing says so when the coding agent changes the file your `[app] reset`
  fills the data from
  ([#354](https://github.com/contexer-agent/contexer-agent/issues/354)).
- **Do not edit the project while a run is working.** For a moment it can hold
  the code from before the run, and what you save then is lost
  ([#418](https://github.com/contexer-agent/contexer-agent/issues/418)).
- The budget cannot stop a coding agent in the middle of a turn, so one turn
  can overshoot it.

Live runs on a real project, the full list of gaps and what comes next are
in [readiness.md](contexer-agent/docs/agentic/readiness.md) and the
[roadmap](contexer-agent/docs/production/roadmap.md).

## Docs

Before you allow it on a repository, read
[what Contexer sends, and what it does not do](contexer-agent/docs/data-and-limits.md).
Contexer calls the model provider you configured with your own key and has no
telemetry. It never edits application code; the coding agent it starts does,
with that agent's own permissions and network access.

| Document | Covers |
| --- | --- |
| [The whole thing in one read](contexer-agent/docs/guide.md) | For someone new: what it is, how to use it, how it works, where it is weak |
| [Try it yourself](contexer-agent/docs/try-it.md) | Install, set up and use it on your app, step by step |
| [Using Contexer](contexer-agent/docs/usage.md) | Your own key, pull requests, logins, the CI gate, the issue workflow |
| [Developer guide](contexer-agent/README.md) | Every command, `contexer.toml` and the tests |
| [Architecture](contexer-agent/docs/architecture.md) | Every module, data format, algorithm and security measure |
| [Decisions](contexer-agent/docs/decisions/README.md) | The choices that would be expensive to reverse, with their reasons |
| [What Contexer sends](contexer-agent/docs/data-and-limits.md) | Which command calls which model, what each prompt contains, what stays on disk |
| [Changelog](contexer-agent/CHANGELOG.md) | What changed in each release |

The full index is in [contexer-agent/docs](contexer-agent/docs/README.md).

## Contributing

Bug reports, ideas and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md)
covers setup, the rules the code must keep and what a pull request needs.
Report a vulnerability privately: see [SECURITY.md](SECURITY.md).

## Licence

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE).
