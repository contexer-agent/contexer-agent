# contract/

The acceptance contract: a goal, its criteria and their checks, approved at a content hash. Group: Records
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `models.py` | `Contract`, `Approval`: the hash, the approved or modified state, `slugify` |
| `store.py` | `ContractStore` under `.contexer/contracts`; `ensure_contexer_dir` |
| `reading.py` | `Narrowed`: the smaller reading of a goal |
| `history.py` | What a commit holds |
| `keys.py` | The keys a contract file may hold |
| `coverage.py` | `unchecked_sentences`, `hollow_checks`: do checks expect what the goal quotes |
| `claims.py` | A part of the goal no check shows |
| `lint.py` | `check_flags`, `contract_flags`: what always passes, or cannot pass. Never a refusal |
| `gaps.py` | `coverage_gaps`: what the checks leave out, such as undo or Cancel |
| `filters.py` | Checks no correct app passes |
| `owndata.py` | A check that finds its own test data, or an order against the goal |
| `untouched.py` | A value of an untouched row the page does not say |
| `stays.py` | Whether a check says so: other rows stay |
| `openform.py` | An open form: its row, its values |
| `gone.py` | A control expected gone that stays |
| `unused.py` | A form field no check changes: a note |
| `otherfields.py` | The check code makes to change those fields |
| `drafted.py` | `mended`: what code does to a draft |
| `sendback.py` | `notes`, `settle`: what goes back once, what is kept |
| `runrecord.py` | A run's record in `~/.contexer/runs/`, for a resume; where it began |
| `unproven.py` | Approved contracts that never passed: a later run keeps only what works |

## Inputs

- `verification/checks.py` and `verification/models.py` (the check language and criteria).
- The project folder; who approves.
- `config/user.py`: the per-user folder (`CONTEXER_HOME`).

## Outputs

- `gate/`, `graph/`, `controller/`, `cli/`, `crew/`, `github/` and `integrations/` load, approve and read contracts.
- `intent/` and `skills/` use `ensure_contexer_dir`, which also writes its `.gitignore`.
- Contracts are committed; runs stay local.

## Rules

- Approval is at the content hash. An edited contract is modified, never approved
  (`docs/decisions/0003-what-defines-done-is-out-of-the-agents-reach.md`).
- No tool a coding agent can call approves, edits or skips a check. Add none here or in a caller.
- A file a person wrote is compared with the models before it is read: an unknown key is refused, not ignored.
  Of a draft, only a target's keys are.
- A second draft of a goal gets a numbered id. An id is never a path.
- Code decides coverage, strictly: a sentence is expected only when a check cannot pass without it.
- The agent's code can rewrite what is in the project. A resume trusts a run's approval only as far as
  the record outside it agrees; tests point `CONTEXER_HOME` at `tmp_path`.

## Tests

`tests/test_contract_store.py`, `tests/test_contract_files.py`, `tests/test_never_passed.py`, `tests/test_hollow_checks.py`,
`tests/test_intent_goal_coverage.py`, `tests/test_check_lint.py`, `tests/test_coverage_gaps.py`,
`tests/test_contradictory_checks.py`, `tests/test_own_data_in_checks.py`, `tests/test_goal_reading.py`,
`tests/test_untouched_row.py`, `tests/test_checks_beside_a_form.py`, `tests/test_unused_form_field.py`, `tests/test_values_of_an_open_form.py`,
`tests/test_gone_from_a_draft.py`, `tests/test_other_fields_of_the_form.py`.
Reference: `docs/architecture.md` (Contract).
