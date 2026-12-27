# controller/

What a run is configured with and reports, what the coding agent is told, and how every attempt is scored.
Group: Runs (`docs/decisions/0004-where-code-lives.md`). The loop itself is in `graph/`.

## Files

| File | What it holds |
| --- | --- |
| `models.py` | `RunSettings`, `Attempt`, `RunOutcome` (and `Engine`): the run's inputs and its report |
| `prompts.py` | `implement_prompt`, `repair_prompt`, `restated_prompt`, `failure_report`, `with_brief`, `how_checked`, `masked_for_agent` |
| `shared.py` | `score`, `kept_over` (which attempt a run keeps), failure `signatures`, `ContractGuard` (the tamper guard: contracts, intent, `contexer.toml`, route fixtures), `write_run_evidence` |

## Inputs

- `crew/` for the review and triage types, the masker (`crew/transcript.py`) and the untrusted-text wrapper.
- `gate/` and `verification/` results that `score` reads; `contract/` for what the guard watches.

## Outputs

- `graph/` builds every attempt, prompt and outcome from here. `cli/`, `bench/`, `github/`, `integrations/` and
  `workflow/` import the types.

## Rules

- The prompt keeps a stable prefix (rules, contract) and puts the evidence of an attempt at the end, so a
  resumed session stays cache-friendly and the agent always sees the same definition of done.
- A repair prompt says each thing once: failing checks with expected against seen, passing ones by name. A
  continued session is not told the job again; a fresh one gets it (`tests/test_repair_prompt.py` holds the sizes).
- What goes into a prompt is masked (`masked_for_agent`); text from the app or an issue is wrapped as untrusted.
- After every coding turn `ContractGuard` compares the contracts, the intent, the skills and `contexer.toml`
  byte for byte and puts them back if they differ (`docs/decisions/0003-what-defines-done-is-out-of-the-agents-reach.md`).
- A score is what checks that ran in a browser showed. A model's opinion does not enter it.
- `kept_over` is the one order of attempts: a failed check counts worse than one the app stopped (429, signed out);
  a tie on the checks goes to more expectations met, then to the later attempt unless a pass would be lost.
- Whatever the prompts say, nothing depends on the agent obeying them: the verdict is the gate's.
- `__init__.py` loads its names when first asked for: `models.py` brings LangChain, and `prompts.py`, which the
  MCP server imports, must not (`tests/test_import_weight.py`).

## Tests

`tests/test_controller.py`, `tests/test_run_prompts.py`, `tests/test_repair_prompt.py`, `tests/test_coder_prompt_masked.py`,
`tests/test_word_on_the_button.py`,
`tests/test_guardrails.py`, `tests/test_scope_guard.py`. Reference: `docs/architecture.md` (the run loop).
