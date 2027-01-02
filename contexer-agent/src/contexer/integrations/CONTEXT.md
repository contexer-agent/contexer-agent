# integrations/

What a coding agent that a person already works in calls: Contexer as an MCP server and as a stop hook. Group:
Commands (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `mcp_server.py` | The MCP server over stdio: `contexer_checks`, `contexer_probe`, `contexer_verify`, `contexer_brief`, `contexer_status` |
| `stop_hook.py` | `answer_stop()`: replay the approved checks when the agent says it is done, let it stop or keep it working. Capped, skips an unchanged tree, holds an edited or deleted approved contract. Its state is outside the project (`state_path`) |
| `replay.py` | Replays approved contracts for an agent and says what the browser saw; `on_note` hears it as it runs. Shared by both |
| `agent_setup.py` | `set_up()` for `contexer init --agent`: writes the agent's MCP entry, stop hook, deny rule for `.contexer/` and instructions |
| `opencode_plugin.js` | The OpenCode plugin `init` writes: on idle it runs the hook, shows that a replay begins and passed, and sends a failure back as the next prompt |

## Inputs

- `contract/` (approved contracts), `verification/` and `gate/` (replay and outcome), `evidence/` (the last run),
  `config/`.
- Each agent's own project files (settings, instructions), read and merged by `agent_setup.py`.

## Outputs

- `cli/mcp_cli.py` serves `mcp_server.py`; `cli/hook_cli.py` runs `stop_hook.py`; `cli/init_cli.py` calls
  `agent_setup.py`.
- The server answers over the protocol; the hook answers in the JSON its agent expects. In the project both
  write only under `.contexer/`; the hook's state is in `~/.contexer/hooks/`.

## Rules

- Nothing here prints. The server and the hook own stdout; text is returned.
- The agent asks and does not decide: a check counts only when code replayed it. No tool approves, edits or
  skips a check or changes a setting. A contract is named by its id, never by a path.
- A failure in doubt about which item is meant is a person's (`_a_persons`): the agent gets its name and why, not
  what it expected or saw. With only such the stop goes through, as not proven.
- A failure of Contexer itself lets the stop through and says so. After the cap of blocks in a row
  (`--max-blocks`, else `[hook] max_blocks`) the stop goes through and the work is reported as not proven.
- What a replay says while it runs (MCP progress, the plugin's note) decides nothing: a listener that fails is ignored. Claude Code and Codex parse the hook's stdout whole, so only its decision is printed.
  Who was told that a replay began is told that it passed; others hear of a pass only if the install failed. A stop
  that replays nothing says why (#226).
- The hook reads files the agent can write. It is a check in the session, not the guard: the deny rules
  `init` writes and the CI gate are. What it trusts from an earlier stop is never read from the project: a
  `hook-state.json` under `.contexer/` there is ignored and said once. A test points `CONTEXER_HOME` at its `tmp_path`.
- `agent_setup.py` keeps what a person already has in a file, adds each thing once and leaves an unreadable
  file alone. `opencode_plugin.js` only carries Python's decision and is not overwritten if Contexer did not
  write it.

## Tests

`tests/test_mcp_server.py`, `tests/test_stop_hook.py`, `tests/test_stop_hook_never_silent.py`, `tests/test_agent_setup.py`, `tests/test_opencode_plugin.py`,
`tests/test_doubted_check_for_an_agent.py`. Reference: `docs/architecture.md`.
