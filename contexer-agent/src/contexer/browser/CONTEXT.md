# browser/

A browser an agent can operate, a recording of what it did, and findings frozen into checks. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `tools.py` | `BrowserSession` and the tools: the verbs of the check language, acting through `CheckRunner` |
| `recorder.py` | `Recorder`, `Observation`: every action becomes a `Step`, every expectation a replayable check |
| `freeze.py` | `freeze`, `replay_findings`, `draft_contract`: a finding is shown only if code reproduced it |
| `stuck.py` | `answering`: closes a page that stopped answering, as one in an endless loop (`PageStuck`, #471); `free_memory` and `why_silent`, for a page silent from the start (#629) |
| `launch.py` | `chromium`, `close_browser`: Chromium started and closed with a time limit (`BrowserStartError`); `driver_env`, the driver's environment without Contexer's keys and tokens. Registers `verification/rows.js` |

## Inputs

- `verification/runner.py` and `verification/checks.py`: the tools act through the same code that replays checks.
- `config/project.py` for the `[auth]` account; `appserver/` for the running app.

## Outputs

- `crew/` agents (the Tester) call the tools; `cli/test_cli.py` calls `freeze.py`.
- `verification/runner.py`, `verification/access.py` and `observer/` call `launch.py`, the runner and `observer/` `stuck.py`.
- `freeze.py` returns confirmed and unconfirmed findings; unconfirmed ones are written out with the reason.

## Rules

- A tool never raises. A target that matches nothing, a bad argument or a closed browser comes back as text.
- A target is a `Locator`: the model cannot invent a selector form the runner does not support.
- No finding stands on the agent's word. A `bug` is confirmed only when its replayed check is refuted, a `works`
  finding only when it passes; the rest is unconfirmed.
- The page's text is data. `freeze.py` uses the masker and the untrusted-text wrapper from `crew/` (allowed
  upward import, see the decision).
- No Playwright call waits without a limit: starting, closing and a cancelled call each have one (`Guard`).
- `chromium` makes a start that failed once more. `BrowserStartError` after that is never about the app.

## Tests

`tests/test_browser_tools.py`, `tests/test_browser_stop.py`, `tests/test_page_in_an_endless_loop.py`, `tests/test_freeze.py`, `tests/test_tool_schemas.py`,
`tests/test_tester.py`. Reference: `docs/architecture.md` (the Tester and `contexer test`).
