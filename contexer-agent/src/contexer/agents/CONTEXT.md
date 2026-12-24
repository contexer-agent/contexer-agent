# agents/

Adapters that start a coding agent with a prompt and a working directory, and report what it says it did.
Group: Agents (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `base.py` | `CodingAgentAdapter`, `AgentTurn`, `Progress`, `TurnWatcher`, `SessionTotals`, `TokenCounts`, `CallWatch`: the interface |
| `claude_code.py` | `ClaudeCodeAgent`: `claude -p` with stream-json; `agent_env` |
| `codex_agent.py` | `CodexAgent`: `codex exec --json`, resumed by thread id for a repair turn |
| `opencode_agent.py` | `OpenCodeAgent`: OpenCode over its HTTP server, started and stopped by the adapter if none answers |
| `lean.py` | `Lean`: what a lean run turned off in its agent, as names; decided once by `go_lean`, kept for the run |
| `opencode_lean.py` | OpenCode's part of it: the tools, the MCP servers' names from `opencode debug config`, the config |
| `opencode_model.py` | `choose_opencode_model`: which `provider/model` OpenCode builds with; `NoCodingModel` if none |
| `records.py` | `names_records`: whether a tool call names `.contexer/runs` or `shadow.git`; the paths the adapters deny |
| `installed.py` | `installed_agents`, `missing_command`: is the agent's command on this machine, asked before spending |
| `scripted.py` | `ScriptedAgent`: queued file writes, for tests and demos without a model |

## Inputs

- `opencode/` (the HTTP client behind `opencode_agent.py`), `procutil.py` for process trees,
  `checkpoint/shadow.py` for secret file names, `config/` and `llm/catalog.py` for the model choice.

## Outputs

- `graph/` and `controller/` drive a turn and read an `AgentTurn`; `cli/` builds the adapter by name and asks
  `installed.py` first.

## Rules

- Contexer rents the coding agent: its report is recorded and never trusted as a pass. The verdict comes from
  Contexer's checks and the diff from Contexer's snapshots.
- Only these adapters let a model edit the user's project; Contexer's own agents (`crew/`) never do.
- An address a project's `.env` gave goes to no agent (`agent_env`); OpenCode is told of Azure, with its key's name.
- A new adapter implements `CodingAgentAdapter`; the same interface serves all of them.
- An adapter says the session a turn runs in as soon as its agent has one (`Progress("session")`), not only in
  the `AgentTurn`: a turn that is cut off returns nothing, and a resumed run continues the session it was told of.
- A lean set never changes inside a run, and never touches the permission rules. Only names of tools and MCP
  servers leave an agent's configuration; a value can be a key.
- OpenCode has no default model behind a person's choice: with none set, the adapter is not built and the
  command says what to set.
- An adapter says a turn's tokens by what they are paid as (`TokenCounts`: fresh input, cache read, cache
  write, output, model calls), with no part inside another whatever the agent's own count does, and only
  what the turn added to a resumed session. `tokens` is their sum.

## Tests

`tests/test_agent_progress.py`, `tests/test_agent_installed.py`, `tests/test_agent_last_step.py`,
`tests/test_agent_leftovers.py`, `tests/test_agent_setup.py`, `tests/test_claude_code_agent.py`,
`tests/test_codex_agent.py`, `tests/test_opencode_agent_progress.py`, `tests/test_opencode_silence.py`, `tests/test_lean_turn.py`. Reference: `docs/architecture.md`
(coding agent adapters).
