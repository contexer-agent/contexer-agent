# look/

How the pages look, measured in the browser: what is broken, what looks generated, what is new since before a change.
Group: Proof (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `models.py` | The data: `Look`, `PageFacts`, `Problem`, `Used`, `Decor`, `Finding`, and the names of the rules |
| `facts.js`, `page.js` | Run in the page and return numbers: no opinion. Its looks; whether it stands still |
| `measure.py`, `world.py`, `states.py` | `LookMeter`, `measure_pages`: every width, dark mode; the isolated world, frames too; hover and focus |
| `pages.py`, `paths.py` | Which pages are opened: the known ones, then those they link to; addresses without secrets |
| `colour.py`, `values.py` | sRGB to OKLCH and Lab; colours, fonts, sizes and shadows as read |
| `rules.py`, `strays.py` | Which decorations look generated; values that nearly copy one the app uses |
| `compare.py` | `findings(before, after)`: new, there before, unclear. `absolute`: all of one look |
| `change.py`, `classes.py` | Whether the diff names an element; class names without build hashes |
| `goal.py`, `words.py` | What the goal's words ask for; the sentences, and the app's look as the coding agent is told it |

## Inputs

- A Playwright page in the state a passed check left it in, or a path of the running app.
- The look before the change, the change's diff and the goal's words (`graph/look.py` gives them).

## Outputs

- `verification/runner.py` calls `LookMeter.judged` through `on_judged`; `graph/` and `cli/` do the rest.
  `look.json` and `look/*.jpg` in a run folder.

## Rules

- Nothing here is a verdict: a finding passes or fails no check, run or gate (decision 0006).
- New to this app is what counts; what it had before is not reported. There is no score.
- When nothing says whether a change made it, it is `unclear`: counted, never held against the change.
- A page can lie: the script runs in an isolated world through CDP, not in the page's own.
- An element that may be a form is read through `plain` or `dom`: `form.id` is its field of that name.
- Text of the page (a name, an id, a class, a path, a font) is data: masked, then cut, kept in the finding's
  `path` and `elements`, never in `said` or `explain`.
- A measure costs no check and no run: it has a time limit, its errors end in `problem`, and the check's
  verdict, screenshot and trace are made before it.
- To open a page can change something: links are followed only when a person asks for it, and by one rule
  (`pages.py: may_follow`), to plain words (`paths.py: followed`), and none after a page that may have ended the session.
  Such a page sends nothing, and one that wanted to has no look (`measure.py: _let_only_reading_out`).
- A new rule needs a page that has it, pages that look like it and stay silent, and the good and benign variants of
  `bench/fixtures/` silent.
- Only the scripts, `measure.py`, `world.py`, `states.py` and `pages.py` need a browser. The rest is pure.

## Tests

`tests/test_look_*.py`, one for each file; `tests/test_graph_look.py`.
Reference: `docs/decisions/0006-how-a-page-looks-is-measured-and-never-a-verdict.md`, `docs/usage.md`.
