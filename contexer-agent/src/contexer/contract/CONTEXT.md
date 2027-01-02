# contract/

The acceptance contract: a goal, its criteria and their checks, approved at a content hash. Group: Records
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `models.py` | `Contract`, `Approval`: the hash, the state, `slugify` |
| `restyle.py` | What goes from the pages, what comes |
| `store.py` | `ContractStore`: `.contexer/contracts`; `ensure_contexer_dir` |
| `reading.py` | `Narrowed`: the smaller reading of a goal |
| `history.py` | What a commit holds |
| `keys.py` | The keys a contract file may hold |
| `coverage.py` | Do checks expect what the goal says |
| `claims.py` | A part of the goal no check shows |
| `lint.py` | What always passes, or cannot pass |
| `kinds.py` | The flags `--yes` stops at |
| `gaps.py`, `amounts.py`, `emptied.py` | What the checks leave out |
| `marks.py` | A goal's words of a mark |
| `filters.py`, `itself.py`, `everyitem.py` | Checks no correct app passes |
| `owndata.py` | A check that finds its own data |
| `untouched.py` | A value a row lacks |
| `stays.py` | Whether a check says so: other rows stay |
| `openform.py` | An open form's row, values |
| `leftout.py` | Values the new form lacks |
| `plainrow.py`, `samename.py` | An item it lacks, or has twice |
| `gone.py` | Checks on what is gone |
| `unused.py` | A form field no check changes |
| `otherfields.py` | The check code makes for them |
| `drafted.py` | `mended`: code's part |
| `sendback.py` | `notes`, `settle`: what goes back once, what is kept |
| `runrecord.py` | A run's record; where it began |
| `unproven.py` | Approved contracts that never passed |

## Inputs

- `verification/checks.py` and `verification/models.py` (the check language and criteria).
- `config/user.py`: `CONTEXER_HOME`.

## Outputs

- `gate/`, `graph/`, `controller/`, `cli/`, `crew/`, `github/` and `integrations/` load, approve and read contracts.
- `intent/` and `skills/` use `ensure_contexer_dir`, which writes its `.gitignore`.

## Rules

- Approval is at the content hash. An edited contract is modified, never approved
  (`docs/decisions/0003-what-defines-done-is-out-of-the-agents-reach.md`).
- No tool a coding agent can call approves, edits or skips a check. Add none here or in a caller.
- A file a person wrote is compared with the models before it is read: an unknown key is refused, not ignored.
  So is one in a draft, but for a note.
- A second draft of a goal gets a numbered id. An id is never a path.
- Code decides coverage, strictly: a sentence is expected only when a check cannot pass without it.
- The agent's code can rewrite what is in the project. A resume trusts a run's approval only as far as
  the record outside it agrees; tests point `CONTEXER_HOME` at `tmp_path`.

## Tests

`tests/test_contract_*.py`, `tests/test_checks_no_app_can_pass.py`, `tests/test_never_passed.py`, `tests/test_hollow_checks.py`,
`tests/test_intent_goal_coverage.py`, `tests/test_check_lint.py`, `tests/test_coverage_gaps.py`,
`tests/test_contradictory_checks.py`, `tests/test_own_data_in_checks.py`, `tests/test_goal_reading.py`,
`tests/test_untouched_row.py`, `tests/test_checks_beside_a_form.py`, `tests/test_unused_form_field.py`, `tests/test_values_of_an_open_form.py`,
`tests/test_gone_from_a_draft.py`, `tests/test_only_gone.py`, `tests/test_other_fields_of_the_form.py`, `tests/test_fields_of_a_plain_row.py`,
`tests/test_values_left_out.py`, `tests/test_marks_in_plain_words.py`.
Reference: `docs/architecture.md` (Contract).
