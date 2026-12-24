# intent/

What each feature of a project should do, kept as Markdown in `.contexer/intent/`. Group: Records
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `store.py` | `IntentStore`, `IntentSpec`, `Correction`, `SavedCheck`: the feature files, their `.checks.json` and the `index.md` |

## Inputs

- `contract/` for `slugify` and `ensure_contexer_dir`; `verification/checks.py` for `Check`.
- The goal, corrections and assumptions a person gave, and checks drafted or confirmed by a `contexer test` run.

## Outputs

- `cli/`, `controller/`, `crew/` (the Intent agent), `graph/` and `github/` read and write it.
- A feature file a person can read, edit and commit; what is in it is what the next run tests against.

## Rules

- Intent says what done means, so the tamper guard covers it while a coding agent works
  (`docs/decisions/0003-what-defines-done-is-out-of-the-agents-reach.md`). Nothing here may be written by a tool
  the coding agent can call.
- The goal says whose an intent is, never the id: `find` compares goals, and `id_for` numbers a second goal whose id
  is taken (#328). A file's marker keeps the goal it was made for, so an edited goal is still found.
- Checks saved next to a feature are drafts, or confirmed by replay. They are not approved contracts.

## Tests

`tests/test_intent.py`, `tests/test_intent_identity.py`, `tests/test_intent_goal_coverage.py`, `tests/test_handoff_inert.py`.
Reference: `docs/architecture.md` (the Tester and `contexer test`).
