# demo/

The project behind `contexer demo`: a todo app with a seeded bug and its approved contract, so the gate can be seen
catching it with no key and no coding agent. Group: Commands (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `todo/index.html`, `todo/style.css` | The demo app's page and styles |
| `todo/app.js` | The app's script, with the bug |
| `todo/app.fixed.js` | The same script with the fix, applied by the simulated agent of `--fix` |
| `todo/contract.json` | The approved contract (`todo-basics`) copied into the demo project |

`__init__.py` holds `create_demo_project()`, `holds_demo()` and `fixed_app_js()`. There is no other `.py` here.

## Inputs

- Only `contract/store.py` for the `.contexer/` folder layout. The files in `todo/` are copied, not edited.

## Outputs

- `cli/demo_cli.py` creates the project, runs the gate on it and prints the result.
- A target folder holding the buggy app and the contract. An empty folder or one that already holds the demo is
  used; any other non-empty folder raises `FileExistsError`.

## Rules

- No key and no coding agent. The repair shown by `--fix` is simulated and labelled as such, so nobody
  mistakes it for a real agent run.
- The contract's approval hash must match its content: change `contract.json` and its approval together, or
  the gate reports an edited contract.
- `todo/app.js` must keep failing the contract and `todo/app.fixed.js` must keep passing it.

## Tests

`tests/test_demo.py`. Reference: `docs/try-it.md`.
