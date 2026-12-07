# opencode/

A typed, asynchronous client for the OpenCode server and a thin adapter over it. Group: Agents
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `client.py` | `OpenCodeClient`: the low-level HTTP calls to the server |
| `adapter.py` | `OpenCodeAdapter` and `CodingAgent`: sessions and prompts on top of the client |
| `models.py` | `ExecutionStatus`, `OpenCodeSession`, `OpenCodeMessage`, `OpenCodePermission`, `OpenCodeExecutionResult` and the other API shapes |
| `exceptions.py` | `OpenCodeError` and its connection, timeout, API, execution and abort subclasses |

## Inputs

- Only the OpenCode server's HTTP API. This package imports nothing else from Contexer.

## Outputs

- `agents/opencode_agent.py` is the one importer. It wraps `OpenCodeAdapter` as a coding-agent adapter,
  starts the server when none answers and turns results into an `AgentTurn`.

## Rules

- This is the protocol only. What Contexer does with a result (progress lines, status, the model choice, the
  environment) lives in `agents/`.
- Failures are raised as the `exceptions.py` types, not as bare strings.
- The models follow the verified API schemas of the server: change them when the server's schema changes.
- What the server returns is the agent's own account. It is data and never a verdict.

## Tests

`tests/test_opencode_client.py`, `tests/test_opencode_adapter.py`, `tests/test_opencode_permissions.py`,
`tests/test_opencode_silence.py`, `tests/test_opencode_own_server.py`, `tests/test_opencode_plugin.py`,
`tests/test_opencode_integration.py`. Reference: `docs/architecture.md` (coding agent adapters).
