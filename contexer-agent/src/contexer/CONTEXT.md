# src/contexer: where a change goes

Find the package below, then read its `CONTEXT.md` and nothing else until it points you further. Code depends
downward through this table (`docs/decisions/0004-where-code-lives.md` has the reasons and the few allowed
exceptions). Do not add an import that goes up it: move what is needed down instead.

| Group | Packages | What it is |
| --- | --- | --- |
| Commands | `cli/`, `integrations/`, `bench/`, `demo/` | What a person or a coding agent calls. Parses, prints, exits. No rules of its own |
| Reporting | `github/` | A finished run as a commit status, a comment or a pull request |
| Runs | `graph/`, `controller/` | The loop of one run: its nodes, its state, how it ends |
| Agents | `crew/`, `agents/`, `opencode/` | Contexer's own read-only agents, and the adapters that start a coding agent |
| Proof | `verification/`, `gate/`, `look/`, `browser/`, `observer/`, `appserver/`, `workflow/` | Start the app, replay checks in a browser, turn verdicts into a decision |
| Records | `contract/`, `intent/`, `skills/`, `evidence/`, `checkpoint/` | What is kept in a project: contracts, intent, run folders, snapshots |
| Base | `llm/`, `config/`, `addresses.py`, `oneline.py`, `pagefacts.py`, `procutil.py`, `procwatch.py`, `riskscan.py`, `secretfiles.py` | Model providers, settings and helpers |

## Where a task usually starts

| If the task is about | Start in |
| --- | --- |
| A command's flags, output or exit code | `cli/` (the command), then the package it calls |
| What a check can do, or how it is replayed | `verification/` (the check language is `verification/checks.py`) |
| Pass, fail, needs action, and why | `gate/` |
| How a page looks: broken at a width, generated-looking, new to the app | `look/` |
| A run's steps, repairs and how it ends | `graph/` |
| A prompt or a tool of Contexer's own agents | `crew/` (prompts in `crew/prompts/`) |
| Starting or talking to Claude Code, Codex or OpenCode | `agents/`, `opencode/` |
| A model provider, key or model name | `llm/`, `config/` |
| Starting the app, its port, reset or seeded data | `appserver/`, `config/project.py` |
| `contexer.toml` and user settings | `config/` |
| Pull requests, issues, commit statuses | `github/` |
| `report.html`, `result.json`, run folders | `evidence/` |
| The MCP server, the stop hook, agent setup | `integrations/` |
| Processes left behind, Ctrl+C, SIGTERM | `procutil.py`, `procwatch.py` |

## Files at this level

| File | What it holds |
| --- | --- |
| `__main__.py` | `python -m contexer` |
| `addresses.py` | An address without its user name and password, for every place that shows, keeps or sends one |
| `oneline.py` | Text a model or a page wrote, as one short line without control characters or stray direction marks |
| `pagefacts.py` | The rows and form fields of a page as lines of a draft's text, and read back from it |
| `procutil.py` | Starting and ending process trees, Ctrl+C and signal handling, leaving the terminal |
| `procwatch.py` | The watcher that ends Contexer's process trees once Contexer is gone, SIGKILL included |
| `riskscan.py` | A look at the project before a coding agent works in it: what could leak into a commit |
| `secretfiles.py` | `is_secret_file`: the one rule for which files hold secrets, asked by every place that keeps one out. `named_like_a_session`: only for a warning |
