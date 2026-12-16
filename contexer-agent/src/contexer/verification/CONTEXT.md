# verification/

Replays checks in a real browser and holds the check language. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `checks.py` | The closed check language: `Locator`, `Step`, `Expectation`, `Check`, `CheckResult`, `${NAME}` |
| `models.py` | `AcceptanceCriterion`, `GoalAnalysis`, `CriterionResult`, `VerificationResult`, `format_contract` |
| `runner.py` | `CheckRunner`: runs a check in a fresh Chromium context against the live app |
| `verifier.py` | `Verifier`: runs the criteria of one goal and judges the ones no check covers |
| `near.py` | `describe_missing`: the closest elements to a target not found; `why_not_visible` |
| `access.py` | The signed-out access probe: signed-in `GET` reads asked again with no session |
| `routes.py` | `[checks.routes]`: `load_routes`, `install_routes` answer browser requests from fixture files |
| `uploads.py` | The file an `upload` step may set: small, in the project, read once |

## Inputs

- A `Check` or a contract, the app's address, and the `[auth]` and `[checks]` settings from `config/project.py`.
- `browser/launch.py` starts Chromium; `observer/` records console errors and failed requests.

## Outputs

- `gate/`, `browser/`, `graph/`, `crew/` and `cli/` call `CheckRunner`. `contract/`, `intent/`, `skills/`,
  `evidence/` and `config/project.py` import `checks.py` and `models.py` as shared data types (allowed upward).
- A run gives `CheckResult` rows: what each expectation saw, a screenshot, the page text.

## Rules

- The vocabulary is small and closed. A step or expectation outside it fails validation; it is never half-run.
- A verdict comes from the running app. A step that could not run says "not found", never "broken".
- A check the app's 429s or a lost session stopped is replayed once (a wait, a new sign-in), then unverified.
- Secrets are `${NAME}` values, expanded only when a step runs and redacted from every result. A name must be
  allowed (`allow_secret_names`) before a check may use it.
- A result is masked where it is made (`CheckRunner.masker`): the `[auth]` values in `secrets`, the known keys,
  key-shaped text. Every reader gets it masked.
- What `near.py` reads from a page is data: short lines, no field's value, masked.
- A trace keeps typed values, cookies and request bodies, so a signed-in check or one that types a `${NAME}`
  value is traced only with `--trace on`.
- An `upload` value is a path inside the project and nothing else, whoever wrote the check: never a secret
  file (`secretfiles.py`), local data or a file git ignores (`checkpoint/shadow.py: left_out`, `ignored_by_git`).
- A route's fixture is in the project and never a secret file; an unusable route refuses the replay; a check
  a route answered says so (`CheckResult.stubbed`).
- The access probe sends `GET` only, only to the app's own address, and keeps no answer body. It is advice and
  never changes a verdict.
- Every browser start and close is time-limited (`browser/launch.py`).

## Tests

`tests/test_checks.py`, `tests/test_check_runner.py`, `tests/test_verifier.py`, `tests/test_access_probe.py`,
`tests/test_auth.py`, `tests/test_dialogs.py`, `tests/test_upload_step.py`, `tests/test_runner_evidence.py`,
`tests/test_check_evidence_masked.py`, `tests/test_check_routes.py`, `tests/test_near_target.py`,
`tests/test_same_missing_target.py`, `tests/test_not_visible_reason.py`.
Reference: `docs/architecture.md` (proving checks in a browser).
