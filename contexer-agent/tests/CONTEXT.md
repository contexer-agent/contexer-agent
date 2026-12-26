# tests/

The suite drives real Chromium, real Node process trees and real git. It needs no network and no model key.
One file per behaviour, named after what it proves (`test_flaky_in_gate.py`), not after a module.

## Files

| File | What it holds |
| --- | --- |
| `conftest.py` | Fixtures for every test: user settings in a temporary folder, coding agents seen as installed, not in GitHub Actions, `--no-browser`, `--part 1/2` |
| `fakes.py` | `ScriptedChatModel` and `AgentScript`: a chat model that replays a script. `calls()`, `submit()`, `says()` build its replies |
| `loop_helpers.py` | A copy of the demo todo app, a fast check runner, a contract, a `RecordingAgent`, and `wait_in_run()` to stop a run at a known point: it ends when the run does, and says what the run did. `Replays` answers the checks of a run with no browser |
| `loan_page.py` | A long settings page with two loans in plain blocks and a form, as on the app of #351, #404, #405, #409 |
| `row_pages.py` | Pages whose rows are known, by hand and from a seed, for `verification/rows.js` |
| `row_attacks.py` | Pages that once made that rule say something false, and `KNOWN`, those that still do |
| `row_steps.py` | What a step does to a list that was asked before: a delete, a form, another page of it |
| `js/` | Node tests for the OpenCode plugin |
| `snapshots/` | Expected terminal output of the live run view at 80 and 120 columns |

## Inputs

- The package under `src/contexer` (`pythonpath = ["src"]` in `pyproject.toml`).
- The demo app in `src/contexer/demo/` and the benchmark apps in `bench/`.

## Outputs

Nothing outside a test's `tmp_path`. A test that writes to the repository or the user's home is a bug.

## Rules

- Written first, and seen failing for the right reason, before the fix.
- No network and no model: a scripted model in place of an agent, recorded replies in place of a provider.
  A live test skips itself when its key is missing.
- A guardrail gets a test in which the scripted model does what an attacker wants (`CONTRIBUTING.md`, rule 7).
- A fake that replaces an `os` function hands every other call to the real one: pytest calls it too.
- Run the files you touched and the files that import the modules you changed, one at a time on a small
  machine. The whole suite takes about 11 minutes with `-n auto` (pytest-xdist); CI runs it on Linux,
  Windows and macOS.

## Tests

```bash
python -m pytest -q -p no:cacheprovider tests/test_gate_decision.py
python -m pytest -q -p no:cacheprovider -n auto --deselect tests/test_opencode_integration.py::test_live_opencode_e2e
```

`tests/test_agent_context.py` keeps the `CONTEXT.md` files of the package present, small and true.
