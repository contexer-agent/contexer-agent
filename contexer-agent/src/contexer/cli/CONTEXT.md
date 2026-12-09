# cli/

The `contexer` command: parses arguments, calls the packages below, prints, sets the exit code. Group: Commands
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `gate_cli.py` | `register()` wires every command; `verify`, `replay` and the contract commands. Exit 0 pass, 1 fail, 2 needs action, 3 error |
| `run_cli.py`, `run_approval.py`, `run_resources.py` | `contexer run`; the approval prompt (only `y` or `yes` approves); the agent, models and budget a run uses |
| `test_cli.py` | `contexer test`: understand the goal, test the app, write the fix prompt. No coding agent, no app code changed |
| `issue_cli.py` | `contexer issue`: `draft`, `build`, `event`, from a GitHub issue to a pull request |
| `runview.py`, `term.py` | The live view of a run; the one terminal style (no boxes, colour means something) |
| `runblock.py`, `mascot.py`, `usage.py` | The redrawn block: a lane per actor; the mascot; tokens in words |
| `runs_cli.py` | `contexer runs`, `show`, `prune`, `restore` |
| `init_cli.py`, `setup_cli.py`, `doctor_cli.py` | `init`; `setup` and `models` (keys, models); `doctor` (what is missing, the fix) |
| `update_cli.py` | `contexer update`: this copy to the newest release on PyPI, the way it was installed |
| `mcp_cli.py`, `hook_cli.py` | `contexer mcp` and `contexer hook stop`, thin entries to `integrations/` |
| `bench_cli.py`, `demo_cli.py` | `contexer bench` over `bench/`; `contexer demo` over `demo/` |

## Inputs

- `graph/`, `controller/`, `crew/`, `agents/`, `opencode/`, `gate/`, `verification/`, `contract/`, `evidence/`,
  `checkpoint/`, `github/`, `integrations/`, `bench/`, `demo/`, `llm/` and `config/`.
- The environment, the nearest `.env` and what `contexer setup` saved, loaded in `cli/__init__.py`.

## Outputs

- `__main__.py` and the console script call the Typer app in `cli/__init__.py`.
- Text for people on stdout, JSON where a command offers it, and the exit code that CI reads.

## Rules

- A command holds no rule. What `run`, `test` and the issue flow must agree on lives below them in one place
  (`run_resources.py` holds what a run works with).
- Nothing but a command prints. The MCP server and the stop hook own stdout, so `integrations/` returns text.
- Text from outside (an issue, a page, an agent, a log) is shown, never obeyed. It goes into markup through
  `term.escape`, never `rich.markup.escape` alone, and into a `Text` through `term.inert`: both show control
  characters as stand-ins (`␛`). The run view makes every event inert before it draws it.
- Exit codes are part of the interface: changing one is a changelog entry.
- The view says who acts: a tool call is drawn under the coding agent's name.
- `mcp` and `hook` load no other command (`tests/test_import_weight.py`).
- Only a person approves checks: at the `run` prompt (`run_approval.py`), with `contexer contract approve`, or
  with `/contexer approve` from someone with write access in the issue flow.
- Tests replace names such as `run_cli.crew_model` and `test_cli.build_model`: a function moves only with
  every caller that must see the replacement.

## Tests

`tests/test_cli.py`, `tests/test_run_cli.py`, `tests/test_run_approval.py`, `tests/test_run_cost_cli.py`,
`tests/test_test_cli.py`, `tests/test_issue_flow.py`, `tests/test_write_token.py`, `tests/test_runview.py`,
`tests/test_runs_cli.py`, `tests/test_init_cli.py`, `tests/test_doctor.py`, `tests/test_verify_cli.py`.
Reference: `docs/usage.md`.
