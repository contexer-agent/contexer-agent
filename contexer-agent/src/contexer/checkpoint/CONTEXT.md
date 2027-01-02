# checkpoint/

A snapshot before every attempt, to undo a bad one, and a lock: one run owns the folder.
Group: Records (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `shadow.py` | `ShadowRepo`: snapshots in a private git repository at `.contexer/shadow.git`; `left_out`, `ignored_by_git`, `cut_diff` |
| `databases.py` | `read`, `put`, `in_use`: a SQLite database that the project keeps in git, with its log; `is_sqlite` |
| `ignored.py` | `ignored_now`, `among`: what git ignored before any agent ran, for the hand-over and the snapshots |
| `there.py` | `in_the_way`, `junction`: what stands where a restore writes |
| `lock.py` | `run_lock`, `RunLocked`: one run at a time; `this_process`, `still_running`: who holds a file |
| `outside.py` | `fingerprint`, `ignored_files`, `changed`, `is_database`, `outside_line`: what no snapshot holds; `written_since` |
| `sqlitefile.py` | `look`, `same`: does a database hold the same rows |
| `kept.py` | `KeptSecrets`: the secret files' bytes from before a run, in the per-user folder |

## Inputs

- The project folder as the work tree; `procutil.py` for git; `secretfiles.py` for which files hold secrets
  (`shadow.py`, `outside.py`); `contract/store.py: ensure_contexer_dir`.

## Outputs

- `graph/`, `cli/`, `crew/`, `agents/`, `github/` and `integrations/` snapshot, diff and restore through it.
- `appserver/reset.py`, `verification/uploads.py`, `workflow/`: `left_out`, `ignored_by_git`, `TOOL_LEFTOVERS`.
- `graph/nodes.py` fingerprints with `outside.py` around each coding turn (#227); `contexer restore` names the
  databases written to since.

## Rules

- Never leave a project worse than found: snapshot first, restore exactly. A restore deletes and writes over only
  what a snapshot holds; the rest stays, named. What was ignored when the run began is in none (`begin`).
- Never touch the user's own `.git`, branches, index or stash, nor a repository inside the project: no snapshot
  has its files, a change is named (`repositories`). Git runs with hooks, fsmonitor and external diff
  off: what an agent left in a repository must not run.
- The agent can write to `shadow.git`, so before each call its config is written again and `info/attributes`
  removed. No filter driver runs, whatever an attributes file says, and git gets no repository token.
- Secret files (`secretfiles.py`: ignored by git or not), databases and the agent tools' leftover folders never
  reach a snapshot, a diff, a prompt or a pull request. A change to one is named by `outside.py`. A missing one
  comes back from `kept.py`, which writes over none unless a person asks: never from a git store, never kept
  under `.contexer/`. An older snapshot that holds one is read through `_without_secrets`.
- A database with another state of its log is damaged: git never reads or writes either (`databases.py`).
- SQLite opens only copies: opening one changes it. One behind a link is not read (#373).
- The lock names the holder by process id and start time; a dead holder's is taken over.

## Tests

`tests/test_checkpoint.py`, `tests/test_going_back.py`, `tests/test_snapshot_secrets.py`, `tests/test_kept_secrets.py`, `tests/test_ignored_above.py`,
`tests/test_diff_order.py`, `tests/test_local_databases.py`, `tests/test_agent_leftovers.py`, `tests/test_runs_prune.py`,
`tests/test_repository_inside.py`, `tests/test_database_by_its_bytes.py`, `tests/test_folder_links.py`.
Reference: `docs/architecture.md`, §10.
