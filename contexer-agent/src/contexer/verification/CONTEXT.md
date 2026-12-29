# verification/

Replays checks in a browser and holds the check language. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `checks.py` | The closed check language: `Locator`, `Step`, `Expectation`, `Check`, `CheckResult` |
| `models.py` | `AcceptanceCriterion`, `CriterionResult`, `VerificationResult`, `format_contract` |
| `runner.py` | `CheckRunner`: runs a check in a fresh Chromium context |
| `before.py` | Which of two comes first |
| `under.py` | The item under a heading |
| `grown.py` | That item when it says more after a step |
| `ownnames.py` | New names for what a check adds |
| `drawn.py` | Clicks on hidden boxes; waits |
| `opened.py` | Of several, the last to come |
| `formfields.py` | The open form's fields |
| `rows.js`, `rows.py` | The rows of a page: yes, no or "not told" (decision 0007) |
| `instead.py` | "Edit Car loan" as the "Edit" in that row |
| `says.py` | What an element says to a person |
| `readfacts.py` | Reads the rows and form fields of a page |
| `verifier.py` | Runs one goal's criteria, judges those with no check |
| `sight.py` | How far off the last press's answer is |
| `near.py` | The closest elements to a target not found |
| `left_data.py` | What earlier checks may have saved |
| `pagecut.py` | The masked page around what a failed step names |
| `shown_name.py` | A control the goal quotes, in other words |
| `access.py` | Signed-in `GET`s asked with no session |
| `routes.py` | `[checks.routes]`: requests answered from files |
| `uploads.py` | The file an `upload` step may set |

## Inputs

- A `Check` or a contract, the app's address, `[auth]` and `[checks]` from `config/project.py`.
- `browser/launch.py` starts Chromium; `observer/` records errors.

## Outputs

- `gate/`, `browser/`, `graph/`, `crew/` and `cli/` call `CheckRunner`. Lower packages may import `checks.py`
  and `models.py`.
- `CheckResult`s and screenshots.

## Rules

- The vocabulary is closed: anything else is refused.
- A step that could not run is "not found", never "broken".
- A step looks its `within` up again while it waits, and acts once.
- Scripts in the page's own world use no `Node`: it may be the app's (#462).
- `changed` compares with before the first acting step; if absent, each later one.
- A replay the app's 429s or a lost session stopped is made once more. Stopped again:
  unverified, or failed if it had failed.
- Of two replays that fail differently, the further one counts. A pass counts only on the same data.
- Secrets are `${NAME}` values, expanded when a step runs, redacted from every result. A name must be
  allowed first.
- A result is masked where it is made (`masker`): `[auth]` values, known keys, key-shaped text.
- What `near.py` and `shown_name.py` read from a page is data: short, no field's value, masked, then cut.
- A trace keeps typed values, cookies and request bodies: with a sign-in or a `${NAME}`, only on `--trace on`.
- An `upload` value is a path inside the project: never a secret file,
  local data or a file git ignores.
- A route's fixture is in the project and never a secret file; an unusable route refuses the replay; a check
  a route answered says so (`stubbed`).
- The access probe sends `GET` only, to the app, keeps no answer body, changes no verdict.

## Tests

`tests/test_checks.py` and `tests/test_check_runner.py` for the whole. Each part has its own;
`grep -l CheckRunner tests/*.py` lists them.
Reference: `docs/architecture.md`.
