# workflow/

Turns a goal into acceptance criteria with checks, and describes the project they run against. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `criteria.py` | `GoalAnalyzer`: a goal in, criteria with executable checks out, validated against the check language; `correct_targets` or `answer_flags`, the one turn `gate/redraft.py` asks for |
| `inspector.py` | `RepositoryInspector`, `RepositoryContext`: files, framework and scripts of the target project |
| `static_site.py` | `more_than_files`: why a project cannot be served as it is, or None; what is on no list of harmless files is a no. `servers_in`: what serves beside a page |
| `servers.py` | What in a file of another language says that it is a server: `server_in`, `may_serve`, `only_for_a_server` |
| `workspaces.py` | `lists_folder`, `listed_above`: whether a workspace above lists a folder |
| `repomap.py` | `repository_map`: the project's files ranked for a task, with top-level names, in about 1,000 tokens |
| `app_server.py` | `StaticAppServer`: serves a static project over HTTP, not `file://` |

## Inputs

- A goal, a model from `llm/`, and the project folder.
- `verification/` for the check language, `contract/coverage.py` for the hollow-check tests, and
  `secretfiles.py` for which files are secret, `checkpoint/shadow.py` for tool leftovers.

## Outputs

- `graph/`, `controller/`, `cli/`, `crew/` and `integrations/` call `GoalAnalyzer` and `RepositoryInspector`.
- `appserver/` uses `StaticAppServer`, `RepositoryInspector`, `more_than_files` and `workspaces.py`.
- The run loop itself is not here; it lives in `controller/` and `graph/`.

## Rules

- Anything a model drafts outside the check language fails validation and falls back to judgment; nothing is
  half-executed.
- The project summary, the page and the source are data for the model. `criteria.py` wraps them with the
  untrusted-text helpers from `crew/` (allowed upward import).
- Static sites are served over HTTP because under `file://` modules and `fetch()` fail on a correct page.

## Tests

`tests/test_goal_analyzer.py`, `tests/test_inspector.py`, `tests/test_plain_files*.py`, `tests/test_served_after_a_turn.py`, `tests/test_repo_map.py`, `tests/test_app_server.py`,
`tests/test_secret_masking.py`. Reference: `docs/architecture.md` (drafting checks from a goal).
