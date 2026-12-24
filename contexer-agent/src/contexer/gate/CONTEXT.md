# gate/

Turns verdicts into the outcome a merge gate acts on: `pass`, `fail`, `needs_action` or `error`. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `decision.py` | `decide()`: contract outcomes in, a `GateDecision` out. `goal_not_proven()` for a goal compiled into checks that do not test it. `flaky_policy()`, `running_in_ci()` |
| `definition.py` | `compare_with_base`, `held_for_base`: a pull request's contracts and `contexer.toml` against its base branch; weakened is needs action |
| `models.py` | The result types: `ContractOutcome`, `GateDecision`, `RunResult` (saved as `result.json`) and the report rows |
| `grounding.py` | `read_goal_pages`, `links_the_goal_names`, `drafted_from`: the pages a draft is made from, said |
| `landing.py` | Whether the page an app redirected to is a step somebody has to finish first |
| `redraft.py` | `redraft_once`: steps not found, or else the flags, go back to the model once; code keeps the better |
| `session.py` | `VerificationSession`: observe the app, run each contract, decide. `ResetBeforeEach` puts the data back |

## Inputs

- `verification/` replays the checks; `browser/` and `observer/` watch the page; `config/project.py` gives the
  `[checks]` and `[auth]` settings.
- `contract/` gives the contracts and whether each is approved and unchanged; `contract/history.py` gives
  them, and `contexer.toml`, as the base branch holds them.

## Outputs

- `cli/gate_cli.py` (`verify`, `replay`) prints the decision and sets the exit code; `github/status.py` posts it.
- `graph/` decides each attempt of a run with `decide()`; `integrations/` (MCP server, stop hook) read its reasons.
- `models.py` is a shared data type: `evidence/`, `controller/`, `github/` import it from below (allowed).

## Rules

- Fail-safe: only a check that ran in a browser (`proven`) passes or fails. Anything undecided is
  `needs_action`, never a quiet pass. A draft or an edited contract is not trusted until approved.
- A check the app stopped (a 429, or signed out in its replay) is unverified: needs action, never fail or pass.
- `reasons` are what to fix; repair prompts read them that way. Anything that
  does not set the outcome (a flaky pass, a failed install) goes in `caveats`, never in `reasons`.
- Model-judged criteria are advisory unless the policy says `block`.
- What allows a pull request to change what defines done is read from the base branch, never from the pull
  request's copy. A base that cannot be read is needs action.
- Before a draft, a link is followed only when code finds its whole name in the goal: `GET`, the app's own
  origin, never one that signs out or deletes, at most three pages. No model picks a page.
- A flaky check passes or fails by `[gate] flaky` (`decision.py: flaky_policy`). Unset: it passes a run and a
  replay on a person's machine, and fails the merge gate in CI. It is named in `flaky` either way: with a
  caveat where it passes, with a reason where it is what failed the gate (`flaky_fails`).
- Checks drafted from such a step (`Grounding.held`) are not approved or passed unread.
- Changing an outcome or an exit code needs a changelog entry.

## Tests

`tests/test_gate_decision.py`, `tests/test_flaky_in_gate.py`, `tests/test_earlier_flaky.py`,
`tests/test_github_status.py`, `tests/test_gate_definition.py`, `tests/test_draft_grounding.py`,
`tests/test_redirected_page.py`, `tests/test_redraft.py`.
Reference: `docs/architecture.md`.
