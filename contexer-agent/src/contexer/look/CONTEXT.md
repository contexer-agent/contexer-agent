# look/

How the pages look, measured in the browser: what is broken, what looks generated, and what is new to the app since
before a change. Group: Proof (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `models.py` | The data: `Look`, `PageFacts`, `Problem`, `Used`, `Decor`, `Finding`, and the names of the rules |
| `facts.js` | Runs in the page and returns numbers: no opinion, no threshold of taste |
| `measure.py` | `LookMeter`, `measure_pages`: three widths, a settled page, an isolated world, pictures |
| `colour.py`, `values.py` | sRGB to OKLCH and Lab, how far two colours are apart; colours, fonts, sizes and shadows as read |
| `rules.py` | Which decorations are worth a word: gradients, glows, stripes, glass, emoji as icons, tiles, cards in cards |
| `compare.py` | `findings(before, after)`: what the change made, what the app had, what nobody can tell |
| `change.py`, `classes.py` | `Change(diff).names(element)`: whether the diff adds an element's id, words or own class; class names without build hashes |
| `goal.py` | `asks_for`: what the goal's own words ask for, and refuse |
| `words.py` | The sentences, and the look of the app as the coding agent is told it |

## Inputs

- A Playwright page in the state a passed check left it in, or a path of the running app.
- The look before the change, the change's diff and the goal's words (`graph/look.py` gives them).

## Outputs

- `verification/runner.py` calls `LookMeter.judged` through `on_judged`; `graph/look.py` and `cli/look_cli.py` do
  the rest. `look.json` and `look/*.jpg` in a run folder.

## Rules

- Nothing here is a verdict. A finding never passes or fails a check, a run or a gate (decision 0006).
- New to this app is what counts. What the app had before is not reported, whatever it is. There is no score.
- When nothing says whether a change made it, the origin is `unclear`: counted, never held against the change.
- A page can lie: the script runs in an isolated world through CDP, not in the page's own.
- In `facts.js` an element that may be a form goes through `plain`: `form.id` is its field of that name.
- Text of the page (a name, an id, a class, a path, a font) is data: masked, then cut, kept in the finding's
  `path` and `elements`, never in `said` or `explain`.
- A measure never costs a check or a run: it has a time limit, its errors end in `problem`, and the check's
  verdict, screenshot and trace are made before it.
- A new rule needs a page that has it, pages that look like it and must stay silent, and the good and benign
  variants of `bench/fixtures/` silent.
- All but `measure.py` and `facts.js` is pure: no browser, no file, no clock.

## Tests

`tests/test_look_measure.py`, `tests/test_look_hook.py`, `tests/test_look_rules.py`, `tests/test_look_compare.py`,
`tests/test_look_change.py`, `tests/test_look_words.py`, `tests/test_look_seeded.py`, `tests/test_graph_look.py`, `tests/test_look_report.py`, `tests/test_look_cli.py`.
Reference: `docs/decisions/0006-how-a-page-looks-is-measured-and-never-a-verdict.md`, `docs/usage.md`.
