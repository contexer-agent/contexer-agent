# verification/

Replays checks in a real browser and holds the check language. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `checks.py` | The closed check language: `Locator`, `Step`, `Expectation`, `Check`, `CheckResult`, `${NAME}` |
| `models.py` | `AcceptanceCriterion`, `GoalAnalysis`, `CriterionResult`, `VerificationResult`, `format_contract` |
| `runner.py` | `CheckRunner`: runs a check in a fresh Chromium context on the live app |
| `verifier.py` | `Verifier`: runs the criteria of one goal and judges the ones no check covers |
| `rows.js`, `rows.py` | "The row named X under the heading Y": the rule, a selector engine, and how Python asks it. No caller yet |
| `near.py` | `describe_missing`: the closest elements to a target not found; `why_not_visible` |
| `access.py` | The signed-out access probe: signed-in `GET` reads asked again signed out |
| `routes.py` | `[checks.routes]`: `load_routes`, `install_routes` answer browser requests from fixture files |
| `uploads.py` | The file an `upload` step may set: small, in the project, read once |

## Inputs

- A `Check` or a contract, the app's address, and the `[auth]` and `[checks]` settings from `config/project.py`.
- `browser/launch.py` starts Chromium and registers `rows.js`; `observer/` records errors and failed requests.

## Outputs

- `gate/`, `browser/`, `graph/`, `crew/` and `cli/` call `CheckRunner`. `contract/`, `intent/`, `skills/`,
  `evidence/` and `config/project.py` import `checks.py` and `models.py` as shared data types (allowed upward).
- A run gives `CheckResult` rows: what each expectation saw, a screenshot, the page text.

## Rules

- The vocabulary is small and closed. A step or expectation outside it fails validation; it is never half-run.
- A verdict comes from the running app. A step that could not run says "not found", never "broken".
- A replay the app's 429s or a lost session stopped is made once more (a wait, a new sign-in). Stopped again:
  unverified, or failed when the check had failed before that (#295).
- `rows.js` says yes, no or "not told", which is never a pass (decision 0006).
- Secrets are `${NAME}` values, expanded only when a step runs, redacted from every result, and allowed by name
  first (`allow_secret_names`).
- A result is masked where it is made (`CheckRunner.masker`). What `near.py` reads from a page is data: short
  lines, no field's value, masked.
- A trace keeps typed values, cookies and request bodies: a signed-in check, or one that types a `${NAME}`, is
  traced only with `--trace on`.
- An `upload` value is a path inside the project, whoever wrote the check: never a secret file
  (`secretfiles.py`), local data or a file git ignores (`checkpoint/shadow.py: left_out`).
- A route's fixture is in the project and never a secret file; an unusable one refuses the replay; a check a
  route answered says so (`stubbed`).
- The access probe sends `GET` only, to the app's own address only, keeps no body and changes no verdict.

## Tests

`tests/test_checks.py`, `tests/test_check_runner.py`, `tests/test_verifier.py`, `tests/test_access_probe.py`,
`tests/test_auth.py`, `tests/test_dialogs.py`, `tests/test_upload_step.py`, `tests/test_runner_evidence.py`,
`tests/test_check_evidence_masked.py`, `tests/test_check_routes.py`, `tests/test_near_target.py`,
`tests/test_same_missing_target.py`, `tests/test_not_visible_reason.py`, `tests/test_rows.py`.
Reference: `docs/architecture.md`.
