# contract/

The acceptance contract: a goal, its criteria and their checks, approved at a content hash. Group: Records
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `models.py` | `Contract`, `Approval`, `Unchecked`, `Unobservable`: the hash, the approved or modified state, `slugify` |
| `store.py` | `ContractStore` under `.contexer/contracts`: `save`, `load`, `approve`, `remove`; `ensure_contexer_dir` |
| `reading.py` | `Narrowed`: the smaller reading of a goal the checks are for; `first_line` |
| `history.py` | `contracts_at`, `file_at`: what a commit holds; `remote_branch` fetches a base |
| `keys.py` | `unknown_keys`: the keys a contract file may hold |
| `coverage.py` | `unchecked_sentences`, `hollow_checks`, `repeated_smoke_checks`: whether checks expect what the goal quotes |
| `claims.py` | `unshown_claims`: a part of the goal no check shows ("private"); worked out, never stored |
| `lint.py` | `check_flags`, `contract_flags`, `flagged_lines`: what passes whatever the code does, or cannot pass or run. Never a refusal |
| `gaps.py` | `coverage_gaps`: what the checks leave out: undo, toggle off, two items, empty state, Cancel, edit |
| `filters.py` | Checks no correct app passes; a filter never read while on |
| `owndata.py` | A check that finds its own test data, or an order against the goal: flagged, never changed |
| `sendback.py` | `notes`, `settle`: what goes back to the drafter once; what code keeps of it |
| `runrecord.py` | A run's record in `~/.contexer/runs/`: the approved hashes and the guard's digest, for a resume |
| `unproven.py` | Approved contracts that never passed: a later run keeps only what works |

## Inputs

- `verification/checks.py` and `verification/models.py` (the check language and criteria).
- The project folder; `current_user` names who approves.
- `config/user.py` for the per-user folder (`CONTEXER_HOME`).

## Outputs

- `gate/`, `graph/`, `controller/`, `cli/`, `crew/`, `github/` and `integrations/` load, approve and read contracts.
- `intent/` and `skills/` use `ensure_contexer_dir`, which also writes its `.gitignore`.
- Contracts are committed; runs and snapshots stay local.

## Rules

- Approval is at the content hash. An edited contract is modified, never approved
  (`docs/decisions/0003-what-defines-done-is-out-of-the-agents-reach.md`).
- No tool a coding agent can call approves, edits or skips a check. Add none here or in a caller.
- A file a person wrote is compared with the models before it is read: an unknown key is refused, not ignored.
  Of a draft, only a target's keys are.
- A second draft of one goal gets a numbered id. An id is a name, never a path.
- Code decides coverage, strictly: a sentence is expected only when a check cannot pass without it.
- The agent's code can rewrite what is in the project. A resume trusts a run's approval only as far as
  the record outside it agrees; tests point `CONTEXER_HOME` at `tmp_path`.

## Tests

`tests/test_contract_store.py`, `tests/test_contract_files.py`, `tests/test_resume_record.py`, `tests/test_never_passed.py`, `tests/test_hollow_checks.py`,
`tests/test_hollow_false_positives.py`, `tests/test_intent_goal_coverage.py`, `tests/test_check_lint.py`,
`tests/test_coverage_gaps.py`, `tests/test_edit_and_item_gaps.py`, `tests/test_unshown_claims.py`, `tests/test_contradictory_checks.py`,
`tests/test_own_data_in_checks.py`, `tests/test_goal_reading.py`.
Reference: `docs/architecture.md` (Contract).
