# contract/

The acceptance contract: a goal, its criteria and their checks, approved at a content hash. Group: Records
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `models.py` | `Contract`, `Approval`, `Unchecked`, `Unobservable`: the hash, the approved or modified state, `slugify` |
| `store.py` | `ContractStore` under `.contexer/contracts`: `save`, `load`, `approve`, `remove`; `ensure_contexer_dir` |
| `history.py` | `contracts_at`, `file_at`: what a git commit holds, for the gate's base and the stop hook's last commit; `remote_branch` fetches a base the checkout lacks |
| `keys.py` | `unknown_keys`: the keys a contract file may hold, so a misspelt key is an error |
| `coverage.py` | `unchecked_sentences`, `hollow_checks`, `repeated_smoke_checks`: code tests whether checks expect what the goal quotes |
| `lint.py` | `check_flags`, `contract_flags`, `flagged_lines`: checks and single expectations that pass whatever the code does (a read-back, a verdict attribute, a text another name holds), or cannot pass or run; a name that is whole words of another. Shown, never a refusal |
| `gaps.py` | `coverage_gaps`: what the checks together leave out: undo then reload, a toggle off again, two items, the empty state |
| `sendback.py` | `notes`, `settle`: what goes back to the drafter once; what code keeps of the answer |
| `runrecord.py` | A run's record outside the project (`~/.contexer/runs/`): the hashes a person approved and the guard's digest, which a resume checks |

## Inputs

- `verification/checks.py` and `verification/models.py` (the check language and criteria), shared data types.
- The project folder; the person's name for an approval comes from `current_user`.
- `config/user.py` for the per-user folder (`CONTEXER_HOME`) that holds the run records.

## Outputs

- `gate/`, `graph/`, `controller/`, `cli/`, `crew/`, `github/` and `integrations/` load, approve and read contracts.
- `intent/` and `skills/` use `ensure_contexer_dir`, which also writes the `.gitignore` for the rest of `.contexer/`.
- Contracts are meant to be committed; runs, snapshots and the run database stay local.

## Rules

- Approval is recorded at the content hash. Any later edit makes the contract modified, and a modified contract
  is never treated as approved (`docs/decisions/0003-what-defines-done-is-out-of-the-agents-reach.md`).
- No tool a coding agent can call approves, edits or skips a check. Do not add one here or in a caller.
- A file a person wrote is compared with the models before it is read: an unknown key is refused, not ignored.
  Of a draft, only a target's keys are.
- A second draft of one goal gets a numbered id; it is never written over the first. An id is a name, never a path.
- Coverage is decided by code, not a model, and is strict: a sentence is expected only when a check cannot
  pass unless the page shows it.
- What is in the project can be rewritten by the agent's code. A resume trusts a run's approval only as far as
  the record outside the project agrees; a test points `CONTEXER_HOME` at its `tmp_path`.

## Tests

`tests/test_contract_store.py`, `tests/test_contract_files.py`, `tests/test_resume_record.py`, `tests/test_hollow_checks.py`,
`tests/test_hollow_false_positives.py`, `tests/test_intent_goal_coverage.py`, `tests/test_check_lint.py`,
`tests/test_coverage_gaps.py`.
Reference: `docs/architecture.md` (Contract), `docs/decisions/0003-what-defines-done-is-out-of-the-agents-reach.md`.
