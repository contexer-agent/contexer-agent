# bench/

The benchmarks behind `contexer bench`: how often the gate catches seeded bugs and how often it fails good code,
plus the model-driven suites and the release gates. Group: Commands
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `runner.py` | The gate suite: fixture apps, variants (good, bug, benign), scoring as caught, flagged or missed, invalid apps |
| `tester.py` | The tester suite: an agent explores each app with no contract and its findings are replayed |
| `repair.py` | The repair suite: a coding agent driven by Contexer fixes each seeded bug |
| `reviewer.py` | The reviewer suite: planted issues in diffs and clean diffs |
| `agent.py` | The agent suite: one of Contexer's agents alone on fixed cases. A suite is `cases()`, `run()` and `score()` of a module in `SUITES` |
| `triage_cases.py`, `intent_cases.py` | Its cases: situations with the moves that are right there; fixture goals with a page read from `index.html` |
| `draft.py`, `draft_score.py` | The draft suite: checks drafted before a feature, replayed on the app with it |
| `stack.py` | `--stack N`: several seeded bugs laid on the good app at once |
| `sample.py` | `--sample N`: a fixed part of a suite, the same every time |
| `stats.py` | `Rate` with intervals, `compare`, `Spend`: so a result says how sure it is |
| `measure.py` | `--rows`: one `Row` per run from its run folder (calls, tokens, checks proven); `compare` of two files of rows |
| `gates.py` | The release gates code can check: the gate benchmark and CI. Run as `python -m contexer.bench.gates` |
| `diagnoser_cases.py` | The Diagnoser alone: a case per seeded bug and per app with its server stopped |

## Inputs

- `bench/fixtures/`, `bench/reviewer/` and `bench/draft/` at the project root.
- `verification/`, `gate/`, `appserver/` and `contract/` to start and replay each variant; `crew/`, `agents/`
  and `graph/` for the model-driven suites.

## Outputs

- `cli/bench_cli.py` runs the suites and renders them; results are kept under `bench/` (`bench/RESULTS.md`).
- `cli/measure_cli.py` (`contexer runs row`, `runs compare`) reads and compares the rows of `measure.py`.
- The release workflow runs `gates.py` on the tagged commit and publishes only if it exits 0.

## Rules

- Measure before claiming: a number comes from a run, with its counts and interval.
- A contract that fails on the good app is broken: the app is reported as invalid, not scored.
- A false failure is any outcome but a pass on good or benign code. Only a refuted proven check is caught.
- `gates.py` does not stand in for the model suites; it lists them so absence is not read as a pass.
- A cell nobody recorded is empty, never zero, and fewer checks proven is never called a saving (`measure.py`).
- Tests need no network and no model: use the stub tester and the scripted agent.
- Agent and draft suites: code scores, never a model, and a run that raised is not scored (never 0).
- The draft suite drafts by the commands' own code; recorded drafts only test the scoring.

## Tests

`tests/test_bench.py`, `tests/test_bench_arms.py`, `tests/test_bench_tester.py`, `tests/test_bench_repair.py`,
`tests/test_bench_reviewer.py`, `tests/test_bench_stack.py`, `tests/test_bench_sample.py`,
`tests/test_bench_stats.py`, `tests/test_bench_measure.py`, `tests/test_bench_agent.py`, `tests/test_release_gates.py`,
`tests/test_bench_diagnoser.py`, `tests/test_bench_draft.py`. Reference: `bench/README.md`.
