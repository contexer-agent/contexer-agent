# evidence/

What a run leaves behind: the run folder, `result.json`, `report.html` and the screenshots. Group: Records
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `rundir.py` | `RunDir`, `write_whole`: the folder of one run under `.contexer/runs` |
| `report.py` | `write_evidence`, `result_json`, `render_report`: the self-contained report and the machine-readable result |
| `test_report.py` | The same for one `contexer test` run: `write_test_evidence`, `render_test_report` |
| `screenshots.py` | `check_screenshots`, `image_in_run`: the screenshots that may leave the machine |
| `otel.py` | `export_trace`: sends the trace to an OpenTelemetry collector, only when asked |

## Inputs

- `gate/models.py` (`RunResult`, `ContractOutcome`) and `verification/models.py`: shared data types.
- The run's check results and screenshots, and `trace.jsonl` for the export.

## Outputs

- `cli/`, `controller/`, `graph/`, `github/`, `integrations/` and `bench/` write and read it.
- `github/` shows the screenshots in a pull request.

## Rules

- The report needs no network: styles are inline and images are data URIs. The verdict and failures come first,
  with expected against actual.
- `${NAME}` values and password fields are masked in `result.json` and `report.html`
  (`docs/architecture.md` §17).
- A screenshot counts only if it is inside the run's own folder and is an image the browser runner writes. A
  result naming another file must never make Contexer publish that file.
- Nothing is exported unless `OTEL_EXPORTER_OTLP_ENDPOINT` or the traces variant is set in the environment; a
  project `.env` cannot set it. The export holds names, counts, times and costs, never a prompt, a reply or a
  run event.

## Tests

`tests/test_otel_export.py`, `tests/test_runner_evidence.py`, `tests/test_handoff_evidence.py`,
`tests/test_review_note_evidence.py`, `tests/test_trace.py`. Reference: `docs/architecture.md` (Evidence).
