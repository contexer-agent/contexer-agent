# crew/

Contexer's own model-driven agents and the code that bounds them. Group: Agents
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `base.py` | `run_agent`, `AgentSpec`: the one loop every agent runs in, with hard limits |
| `budget.py`, `estimate.py` | `Budget` (run-wide spend, asked before each call); `estimate_run` (ceilings before a run) |
| `untrusted.py` | `untrusted`, `quoted_goal`: wrap text from the app as data |
| `transcript.py` | `Masker`, `Transcript`, `Trace`: secret masking and `agents/<name>.jsonl` |
| `intent.py`, `planner.py` | Intent agent (drafts checks and questions); Planner (reads the project, writes a brief) |
| `tester.py`, `challenger.py` | Tester (explores the app, records findings); Challenger (app's fault or the tester's) |
| `reviewer.py`, `proofs.py` | Reviewer (prescan, project scripts, diff agent); proofs (a model's test run by code) |
| `quotes.py` | `found_at`: the line a note quotes, looked for in the file by code |
| `diagnoser.py`, `triage.py` | Diagnoser (fix prompt naming the cause); Triage (next move from `legal_moves`) |
| `session_cost.py` | `session_choice`: continue the coding session or start fresh, by measured cost |
| `readtools.py` | `project_tools`: `read_file` and `grep`, shared by Diagnoser, Planner, Reviewer and Prover |
| `context_sources.py`, `dependencies.py` | Issue, instruction-file and intent context; package-registry lookups |

Prompts are in `prompts/`, one file per agent.

## Inputs

- `llm/chat.py` for tool-calling models; `browser/` for the Tester's tools, `verification/` for replay types; `github/issues.py`
  for issues; `controller/` types for the reviewer's inputs.

## Outputs

- `graph/` nodes call the agents; `cli/` (`contexer test`, issue flow, estimate) and `bench/` call them too.
  `appserver/`, `browser/` and `workflow/` import the masker and `untrusted`.

## Rules

- Crew agents are read-only and code keeps the verdict. No agent writes application code or can make a run
  pass (`docs/decisions/0002-contexer-does-not-write-application-code.md`).
- Assume the model is compromised: limits, confined tools and replay are code. A prompt is not a guardrail.
- A finding counts only when code replays its steps; a model's note is advice unless a test code ran failed.
- Text from the app, an issue or a diff goes into a prompt through `untrusted.py`; secrets through the masker.
- A new tool goes into the tool audit in `docs/architecture.md`.
- A cap on an answer is said in its field's description; a filter the model can act on is `AgentSpec.check` too.
- `__init__.py` loads its names when first asked for: importing `base.py` there makes the MCP server and the
  stop hook load LangChain, which they never use (`tests/test_import_weight.py`).

## Tests

`tests/test_crew_base.py`, `tests/test_agent_check.py`, `tests/test_agent_steps_left.py`, `tests/test_answer_caps.py`,
`tests/test_budget.py`, `tests/test_tester.py`, `tests/test_challenger.py`, `tests/test_reviewer.py`,
`tests/test_review_notes.py`, `tests/test_quotes.py`, `tests/test_review_proofs.py`, `tests/test_diagnoser.py`, `tests/test_planner.py`,
`tests/test_read_tools.py`, `tests/test_reader_marks.py`, `tests/test_reader_prompts.py`,`tests/test_triage.py`, `tests/test_session_cost.py`, `tests/test_intent.py`, `tests/test_context_sources.py`, `tests/test_dependencies.py`,
`tests/test_transcripts.py`, `tests/test_guardrails.py`. Reference: `docs/agentic/architecture.md`.
