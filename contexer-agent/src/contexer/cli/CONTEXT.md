# cli/

The `contexer` command: parses, calls the packages below, prints, exits. Group: Commands
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `gate_cli.py` | `register()` wires every command; `verify`, `replay` and the contract commands. Exit 0 pass, 1 fail, 2 needs action, 3 error |
| `run_cli.py`, `run_approval.py`, `run_resources.py` | `contexer run`; the approval prompt (only `y` or `yes` approves); its agent, models and budget |
| `ctrl_c.py` | Ctrl+C in `verify`, `test` and others; not `run` |
| `lastwords.py` | What an app that did not start said last: the cause, no secret |
| `leftover.py` | A stopped run's approved contract, for the same goal |
| `test_cli.py` | `contexer test`: test the app, write the fix prompt. No coding agent |
| `issue_cli.py` | `contexer issue`: an issue to a pull request |
| `look_cli.py` | `contexer look`: how pages look. Never a gate |
| `deslop_cli.py`, `restyle_view.py` | `contexer deslop`: replace what looks generated; its list |
| `runview.py`, `ending.py`, `term.py` | A run's live view, its end; terminal style |
| `runblock.py`, `mascot.py`, `usage.py` | The redrawn block, its small face, tokens in words |
| `owl.py`, `gestures.py` | The large mascot: a drawing for each gesture, and which one a run's events ask for |
| `runs_cli.py`, `measure_cli.py` | `runs`, `show`, `prune`, `restore`, `row`, `compare` |
| `live_site.py`, `live_server.py` | `--allow-remote` for a public `--url`; the question about an app's live server |
| `init_cli.py`, `setup_cli.py`, `doctor_cli.py` | `init`; `setup`, `models`; `doctor` |
| `update_cli.py` | `update` |
| `mcp_cli.py`, `hook_cli.py` | `mcp`, `hook stop`: entries to `integrations/` |
| `bench_cli.py`, `demo_cli.py` | `bench` over `bench/`; `demo` over `demo/` |

## Inputs

- `graph/`, `controller/`, `crew/`, `agents/`, `opencode/`, `gate/`, `look/`, `verification/`, `contract/`, `evidence/`,
  `checkpoint/`, `github/`, `integrations/`, `bench/`, `demo/`, `llm/` and `config/`.
- The environment, the nearest `.env` and what `contexer setup` saved, loaded in `cli/__init__.py`.

## Outputs

- `__main__.py` and the console script call the Typer app in `cli/__init__.py`.
- Text on stdout, JSON where offered, and the exit code CI reads.

## Rules

- A command holds no rule. What `run`, `test` and the issue flow must agree on lives below them in one place
  (`run_resources.py` holds what a run works with).
- Only a command prints. The MCP server and the stop hook own stdout, so `integrations/` returns text.
- Text from outside (an issue, a page, an agent, a log) is shown, never obeyed. It goes into markup through
  `term.escape`, never `rich.markup.escape` alone, and into a `Text` through `term.inert`: both show control
  characters as stand-ins (`␛`). The run view makes every event inert before it draws it.
- A changed exit code is a changelog entry.
- The view says who acts: a tool call is drawn under the coding agent's name.
- `mcp` and `hook` load no other command (`tests/test_import_weight.py`).
- Only a person approves checks: at the `run` prompt (`run_approval.py`), with `contexer contract approve`, or
  with `/contexer approve` from someone with write access in the issue flow.
- Tests replace names such as `run_cli.crew_model`: a function moves only with every caller that must see it.

## Tests

`tests/test_*_cli.py`, `tests/test_cli.py`, `tests/test_run_approval.py`, `tests/test_issue_flow.py`,
`tests/test_write_token.py`, `tests/test_runview.py`, `tests/test_doctor.py`, `tests/test_live_site.py`.
Reference: `docs/usage.md`.
