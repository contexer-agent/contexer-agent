# graph/

One run: intent, plan, code, prove, repair, finalize, as a LangGraph graph with a checkpoint after
every node. Group: Runs (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `engine.py` | `GraphController`: `run`, `run_goal` and `resume`; the budget, the transcripts, the stop file |
| `build.py` | `build_graph()`: the nodes, the edges from `routing.py` and the checkpointer; `step_limit` |
| `nodes.py` | `make_nodes()`: the nodes. Each does one thing and returns what it changed |
| `replays.py` | What is replayed after an attempt's own replay, and what that changes |
| `routing.py` | Every edge, as a pure function of the state, and `settle` |
| `facts.py` | Every question about the state and results |
| `endings.py` | A run that does not reach its own end: `stopped_outcome`, `crashed_outcome` |
| `state.py` | `LoopState`: plain data, kept in the checkpoint; no live object |
| `context.py` | `RunContext`: the live objects (dev server, agent, models) a checkpoint cannot hold |
| `turn_events.py` | `TurnEvents`: a coding turn as events; a line when silent |
| `cut_off.py` | A cut-off coding turn: `turn.json`, and continuing it |
| `kept_secrets.py` | When secret files are copied and put back (`checkpoint/kept.py`) |
| `baseline_reuse.py` | An unchanged commit's baseline: only its passes are reused |
| `resume_point.py` | Where a resume continues from |
| `doubt.py` | A check a rule doubts gets no repair; the coding agent's doubt is shown |

## Inputs

- `controller/` for settings, prompts, scoring, the tamper guard; `crew/` for the agents.
- `agents/` for the coding agent; `gate/`, `verification/` and `contract/` for the proof.

## Outputs

- `cli/` and `bench/` start a run through `GraphController`. It returns a `RunOutcome` and writes `run.json`
  and the report.

## Rules

- Edges are pure: no model, no file, no clock. A terminal outcome goes only to `finalize`.
- `finalize` is the only node that ends a run, and it re-checks `succeeded`: that comes from the gate, never
  from a model or the coding agent.
- A node may run again after a resume: it writes to the state only by returning.
- A resume leaves the files where the next node expects them. Only `coder_turn` brings a cut-off turn's files
  back, after the tamper guard; in any doubt the turn starts again.
- Every replay reads `contexer.toml` as the guard keeps it (`RunContext.config`), never from the disk; a change
  `finalize` finds ends the run as `tampered`.
- A check the app stopped (429, signed out) is no regression, gets no repair (`facts.py: only_not_checked`), and
  is replayed once before a run ends on it. A taken port ends a run too.
- Failing checks are replayed once before a repair; a pass there counts only on data that was put back.
- Of a never passed contract, `ctx.others` has what works.

## Tests

`tests/test_graph.py`, `tests/test_graph_preflight.py`, `tests/test_graph_regressions.py`,
`tests/test_graph_resume.py`, `tests/test_resume_cut_off_turn.py`, `tests/test_resume_record.py`, `tests/test_graph_review.py`,
`tests/test_turn_events.py`, `tests/test_run_stop.py`, `tests/test_repair_session.py`,
`tests/test_diagnose_replay.py`, `tests/test_late_config_change.py`, `tests/test_baseline_reuse.py`,
`tests/test_commands_before.py`, `tests/test_check_never_seen.py`, `tests/test_kept_attempt.py`, `tests/test_check_doubted.py`,
`tests/test_stale_server.py`, `tests/test_server_trouble.py`, `tests/test_outlived_service.py`. Reference: `docs/architecture.md`.
