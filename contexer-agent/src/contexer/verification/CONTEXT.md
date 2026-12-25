# verification/

Replays checks in a real browser and holds the check language. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `checks.py` | The closed check language: `Locator`, `Step`, `Expectation`, `Check`, `CheckResult`, `${NAME}` |
| `models.py` | `AcceptanceCriterion`, `CriterionResult`, `VerificationResult`, `format_contract` |
| `runner.py` | `CheckRunner`: runs a check in a fresh Chromium context |
| `under.py` | The item under a heading |
| `rows.js`, `rows.py` | One rule for the rows of a page: yes, no or "not told" (decision 0006) |
| `verifier.py` | `Verifier`: runs one goal's criteria, judges those with no check |
| `near.py` | The closest elements to a target not found; `why_not_visible` |
| `pagecut.py` | The masked page around what a failed step names |
| `shown_name.py` | A control the goal quotes, under other words |
| `access.py` | The access probe: signed-in `GET`s asked again with no session |
| `routes.py` | `[checks.routes]`: requests answered from files |
| `uploads.py` | The file an `upload` step may set |

## Inputs

- A `Check` or a contract, the app's address, `[auth]` and `[checks]` from `config/project.py`.
- `browser/launch.py` starts Chromium; `observer/` records errors and failed requests.

## Outputs

- `gate/`, `browser/`, `graph/`, `crew/` and `cli/` call `CheckRunner`. Lower packages import `checks.py` and
  `models.py` (allowed upward).
- A run gives `CheckResult` rows: what each expectation saw, a screenshot.

## Rules

- The vocabulary is closed: a step or expectation outside it is refused.
- A verdict comes from the running app. A step that could not run is "not found", never "broken".
- A step looks its `within` up again while it waits, and acts once (#372).
- A replay the app's 429s or a lost session stopped is made once more (a wait or sign-in). Stopped again:
  unverified, or failed when it had failed before (#295).
- Of two replays that fail differently, the further one counts (`CheckResult.reached`).
- Secrets are `${NAME}` values, expanded when a step runs, redacted from every result. A name must be
  allowed first (`allow_secret_names`).
- A result is masked where it is made (`CheckRunner.masker`): `[auth]` values, known keys, key-shaped text.
- What `near.py` and `shown_name.py` read from a page is data: short, no field's value, masked, then cut.
- A trace keeps typed values, cookies and request bodies: with a sign-in or a `${NAME}`, only on `--trace on`.
- An `upload` value is a path inside the project: never a secret file (`secretfiles.py`),
  local data or a file git ignores (`checkpoint/shadow.py: left_out`, `ignored_by_git`).
- A route's fixture is in the project and never a secret file; an unusable route refuses the replay; a check
  a route answered says so (`CheckResult.stubbed`).
- The access probe sends `GET` only, to the app, keeps no answer body, changes no verdict.
- Every browser start and close is timed.

## Tests

`tests/test_checks.py`, `tests/test_check_runner.py`, `tests/test_verifier.py`, `tests/test_access_probe.py`,
`tests/test_auth.py`, `tests/test_dialogs.py`, `tests/test_upload_step.py`, `tests/test_runner_evidence.py`,
`tests/test_check_evidence_masked.py`, `tests/test_check_routes.py`, `tests/test_near_target.py`,
`tests/test_same_missing_target.py`, `tests/test_not_visible_reason.py`, `tests/test_shown_name.py`,
`tests/test_two_failures.py`, `tests/test_item_under_a_heading.py`, `tests/test_scope_drawn_anew.py`,
`tests/test_page_around_the_check.py`, `tests/test_rows.py`.
Reference: `docs/architecture.md`.
