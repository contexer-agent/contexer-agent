# github/

Turns a finished run into what GitHub shows: a commit status, a pull request, the issue flow's comments.
Group: Reporting (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `api.py` | `GitHubClient`: REST for issues, pull requests and comments. `github_token()` finds the token |
| `status.py` | `post_status()` and the Actions job summary for a gate decision. "Needs action" is reported as `failure` |
| `handoff.py` | `plan_handoff()` and `hand_off()`: a branch, one commit and a pull request that carries the evidence |
| `runs_in_ci.py` | `runs_in_ci()`: the changed files CI runs (manifests, lockfiles, package scripts, build files, local actions) |
| `left_behind.py` | `left_behind()`: untracked files the commit is beside or names |
| `issues.py` | The issue flow's text: commands (`/contexer draft`, `approve`, `answer`), the discussion, an issue's goal |

## Inputs

- `gate/models.py` (decision and result types), `evidence/` (the run folder), `contract/`.
- `git` for the hand-over, and a token from `CONTEXER_GITHUB_TOKEN`, `GITHUB_TOKEN`, `GH_TOKEN` or `gh auth token`.

## Outputs

- `cli/gate_cli.py` and `cli/issue_cli.py` call these; `cli/run_cli.py` calls `handoff.py`.
- `crew/context_sources.py` and `graph/context.py` import the issue reader from `issues.py`: an upward
  import ADR 0004 lists.
- Statuses, comments, branches and pull requests on the user's repository.

## Rules

- Text from an issue, the app, a model or git is shown and never acted on: it goes through `_plain`, `_inert`
  or `_code` in `handoff.py`, and an issue's text is quoted when it reaches a prompt.
- Only `/contexer approve` from a person with write access, checked through the API, approves a contract.
- A run whose checks all passed opens a ready pull request; any other with changes opens a draft. A passing run
  with a high-severity security note, or with `outside_changes` (files no commit holds), is a draft too.
- The commit stages only the files the run changed and the approved contract. Screenshots are pushed only when asked.
- `own_work` (changed, untracked before the run) is pushed only when a person at a terminal says so.
- A pushed branch can start the repository's CI with its secrets, unread. Both hand-offs refuse what `patch_problems`
  refuses (`.github/`, another contract) and name the files CI runs. `hand_off` reads all the push adds to
  `HandoffPlan.start` (the commit before any agent ran): the whole index and each commit the agent made itself.
- `plan_handoff()` checks what it can before the agent starts, so no budget is spent first.
- No secret in a log, a comment or a commit.
- In Actions no coding agent runs beside a token that can push (`write_token_exposed` asks every token in the
  environment), unless the workflow asks: code it writes could read the token. A git call that carries the token goes through
  `_to_remote`: no global or system settings, https only. In Actions no git call has a token in its environment.

## Tests

`tests/test_github_status.py`, `tests/test_handoff.py`, `tests/test_handoff_ci.py`, `tests/test_handoff_evidence.py`,
`tests/test_handoff_inert.py`, `tests/test_handoff_patch.py`, `tests/test_handoff_renamed.py`, `tests/test_handoff_untracked.py`,
`tests/test_phase4_handoff.py`,
`tests/test_issue_flow.py`, `tests/test_issue_handover.py`, `tests/test_issue_hardening.py`,
`tests/test_issue_text.py`, `tests/test_write_token.py`. Reference: `docs/architecture.md`.
