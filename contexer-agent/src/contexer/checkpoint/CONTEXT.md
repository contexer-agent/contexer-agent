# checkpoint/

A snapshot before every attempt, so a bad attempt is undone exactly, and a lock so one run owns the folder.
Group: Records (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `shadow.py` | `ShadowRepo`: snapshots in a private git repository at `.contexer/shadow.git`; `left_out`, `ignored_by_git`, `cut_diff` |
| `lock.py` | `run_lock`, `RunLocked`: one run at a time in a project |
| `outside.py` | `fingerprint`, `changed`, `is_database`, `outside_line`: what the app loads that no snapshot holds, around each turn; `written_since`, `named`: databases for a restore |
| `sqlitefile.py` | `look`, `look_behind` (a link), `same`, `written_at`: what a local database holds, as SQLite reads it, for `outside.py` |

## Inputs

- The project folder as the work tree; `procutil.py` for running git; `secretfiles.py` for which files hold
  secrets (`left_out` asks it). `shadow.py` imports `ensure_contexer_dir`
  from `contract/store.py` when it needs the folder.

## Outputs

- `graph/`, `cli/`, `crew/`, `agents/`, `github/` and `integrations/` snapshot, diff and restore through it.
- `appserver/reset.py`, `verification/uploads.py` and `workflow/` import `left_out`, `ignored_by_git` and `TOOL_LEFTOVERS`.
- The cut diff is what the hand-over, the reviewer and the changed-files list read; the agent's own log is not.
- `graph/nodes.py` fingerprints with `outside.py` before and after each coding turn (#227).
- `contexer restore` names the databases written to since a snapshot that does not hold them, by file time (#373).

## Rules

- Never leave a project worse than found: snapshot first, restore exactly. Files created after a snapshot that
  are not ignored are removed on restore; ignored ones (`.env`, `node_modules`) are never deleted.
- Never touch the user's own `.git`, branches, index or stash. Git runs with hooks, fsmonitor and external diff
  switched off, because what an agent left in a repository must not run inside Contexer's git.
- The agent can write to `shadow.git`, so before each call its config is written again and `info/attributes`
  removed. No filter driver runs, whatever an attributes file says, and git gets no repository token.
- Secret files (`.env`, `.env.local`, `.dev.vars`), databases and the agent tools' leftover folders never reach a
  snapshot, a diff, a prompt or a pull request.
- A database is compared by what SQLite finds in a copy of it. Size and time change when it is only read, and need
  not when it is written. Nothing here opens or writes the project's own database (#373), nor reads one behind a
  link, which can lie outside the project: its size and time are compared.
- A home folder or a drive root is refused as a work tree.
- The lock names the holder by process id and start time. A dead holder's lock is taken over; of two runs that
  start together exactly one gets it. Do not weaken it: a second run's revert would wipe the first one's work.

## Tests

`tests/test_checkpoint.py`, `tests/test_ignored_above.py`, `tests/test_diff_order.py`,
`tests/test_agent_leftovers.py`, `tests/test_runs_prune.py`, `tests/test_local_databases.py`. Reference: `docs/architecture.md` (snapshots).
