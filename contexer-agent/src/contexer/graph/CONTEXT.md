# graph/

The loop of one run: intent, plan, code, prove, repair, finalize, as a LangGraph graph with a checkpoint after
every node. Group: Runs (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `engine.py` | `GraphController`: `run`, `run_goal` and `resume`; the budget, the transcripts, the stop file |
| `build.py` | `build_graph()`: the nodes, the edges from `routing.py` and the checkpointer; `step_limit` |
| `nodes.py` | `make_nodes()`: the nodes. Each does one thing and returns what it changed |
| `routing.py` | Every edge, as a pure function of the state, and `settle` |
| `facts.py` | Read-only questions about the state and results (`escalation_due`, `baseline_checks`) |
| `endings.py` | How a run ends when it does not reach its own end: `stopped_outcome`, `crashed_outcome` |
| `state.py` | `LoopState`: plain data, written to the checkpoint |
| `context.py` | `RunContext`: the live objects (browser, dev server, agent, models) a checkpoint cannot hold |
| `turn_events.py` | `TurnEvents`: a coding turn as events, and a line when the agent reports nothing |
| `cut_off.py` | A coding turn that was cut off: `turn.json` (its session), and continuing it on a resume |
| `baseline_reuse.py` | An unchanged commit's baseline: only its passes are reused, never a failure |
| `resume_point.py` | `resume_point()`: where a resume would continue a run from, for `contexer runs show` |

## Inputs

- `controller/` for settings, prompts, scoring and the tamper guard; `crew/` for the agents and the budget.
- `agents/` for the coding agent; `gate/`, `verification/` and `contract/` for the proof.

## Outputs

- `cli/` (`run`, the issue flow) and `bench/` start a run through `GraphController`. It returns a
  `RunOutcome` and writes `run.json`, the report and the evidence.

## Rules

- A node says what happens next; a question about the state is a function in `facts.py`.
- Edges are pure: no model, no file, no clock. A terminal outcome goes to `finalize` and nowhere else.
- `finalize` is the only node that ends a run, and it re-checks `succeeded`: that comes from the gate, never
  from a model or the coding agent.
- A node may run again from its start after a resume: it writes to the state only by returning.
- A resume leaves the files where the next node expects them. Only `coder_turn` brings a cut-off turn's files
  back, and the tamper guard looks at them first; any doubt means the turn starts again, and a line says so.
- Every replay reads `contexer.toml` as the guard keeps it (`RunContext.config`), never from the disk; a change
  `finalize` finds ends the run as `tampered`.
- A check the app stopped (429, signed out) is no regression and gets no repair (`facts.py: only_not_checked`).
- State is plain data. A live object goes in `RunContext`, never in the state.
- Past about 600 lines a file is split along the seam its tests use (decision 0004, rule 3).

## Tests

`tests/test_graph.py`, `tests/test_graph_preflight.py`, `tests/test_graph_regressions.py`,
`tests/test_graph_resume.py`, `tests/test_resume_cut_off_turn.py`, `tests/test_resume_record.py`, `tests/test_graph_review.py`,
`tests/test_turn_events.py`, `tests/test_run_stop.py`, `tests/test_repair_session.py`,
`tests/test_diagnose_replay.py`, `tests/test_late_config_change.py`, `tests/test_baseline_reuse.py`,
`tests/test_commands_before.py`, `tests/test_check_never_seen.py`. Reference: `docs/architecture.md` (the graph), `docs/agentic/architecture.md`.
