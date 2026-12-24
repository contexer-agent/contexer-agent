# config/

Settings: the project's `contexer.toml`, the person's saved choices and the environment. Group: Base
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `project.py` | `ProjectConfig` and its sections (`[app]`, `[[app.services]]`, `[auth]`, `[checks]`, `[checks.routes]`, `[agent]`...), `load_project_config`, `parse_project_config`, `load_env_file` |
| `ci_secrets.py` | `ci_secret_names`: which `${NAME}` names of `[auth]` a CI job may get from repository secrets. Names only |
| `settings.py` | `ContexerConfig`, `load_config`: model provider settings from the environment and `.env` |
| `user.py` | Per-user settings and keys in `~/.contexer/`: `load_user_settings`, `save_credential`, `apply_user_settings` |

## Inputs

- `contexer.toml` at the project root, a `.env` file, the environment, and `~/.contexer/config.toml` and
  `credentials.toml` (`CONTEXER_HOME` moves the folder).
- `project.py` imports the check language (`verification/checks.py`) and `NetworkErrors` (`observer/network.py`)
  for its sections (allowed upward, see the decision).

## Outputs

- Nearly every group reads it: `cli/`, `graph/`, `controller/`, `gate/`, `appserver/`, `browser/`, `agents/`,
  `llm/`, `integrations/` and `procutil.py`.
- Unknown keys and misspellings in `contexer.toml` are errors with a suggestion, not silently ignored.

## Rules

- Everything in `contexer.toml` is optional; detection fills the gaps.
- Keys live in `~/.contexer/credentials.toml`, never in a project. The file is created owner-only on POSIX.
  A key is masked in output and never echoed.
- `load_env_file` is the only `.env` loader. A file sets in Contexer's environment only the names Contexer
  reads (`file_may_set`), and names that only carry a credential for the coding agent's provider (`_API_KEY`,
  `_AUTH_TOKEN`, `_ORG_ID`, four `AWS_` names); every other name is kept for the app's own processes (`app_values`). Names that steer
  git, proxies, certificates, interpreters, `OTEL_`, `LANGFUSE_` and `CONTEXER_HOME` are refused outright. An
  endpoint is taken only with its key from the same source, so a file cannot send a saved key to another address.
- A `.env` is read once, before any coding agent runs.
- No secret in a prompt, log, transcript or commit (`CONTRIBUTING.md`, "Rules for the code").

## Tests

`tests/test_config.py`, `tests/test_project_config.py`, `tests/test_env_hygiene.py`, `tests/test_byok.py`,
`tests/test_capabilities.py`. Reference: `docs/architecture.md` (configuration reference, user settings).
