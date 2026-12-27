# config/

Settings: the project's `contexer.toml`, the person's saved choices and the environment. Group: Base
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `project.py` | `ProjectConfig` and its sections (`[app]`, `[[app.services]]`, `[auth]`, `[checks]`, `[checks.routes]`, `[agent]`...), `load_project_config`, `parse_project_config`, `load_env_file` |
| `toml_help.py` | `explain`: two usual mistakes in TOML, in words |
| `ci_secrets.py` | `ci_secret_names`: which `${NAME}` names of `[auth]` a CI job may get from repository secrets. Names only |
| `settings.py` | `ContexerConfig`, `load_config`: model provider settings from the environment and `.env` |
| `user.py` | Per-user settings and keys in `~/.contexer/`: `load_user_settings`, `save_credential`, `apply_user_settings` |
| `envfile.py` | `file_values`: the names and values of a `.env`, each `${NAME}` filled in or its name left out |

## Inputs

- `contexer.toml` at the project root, a `.env` file, the environment, and `~/.contexer/config.toml` and
  `credentials.toml` (`CONTEXER_HOME` moves the folder).
- `project.py` imports the check language (`verification/checks.py`) and `NetworkErrors` (`observer/network.py`)
  for its sections (allowed upward, see the decision).

## Outputs

- Nearly every group reads it: `cli/`, `graph/`, `controller/`, `gate/`, `appserver/`, `browser/`, `agents/`,
  `llm/`, `integrations/` and `procutil.py`.
- Unknown keys in `contexer.toml` are errors with a suggestion.

## Rules

- All of `contexer.toml` is optional; detection fills the gaps.
- Keys live in `~/.contexer/credentials.toml`, never in a project. The file is created owner-only on POSIX.
  A key is masked in output and never echoed.
- A `${NAME}` in a `.env` is filled in from the same file and from `child_env(files=True)` (`file_values`). A name that
  refers to anything else is left out, not empty, and the command says which (`tell_left_out`). Contexer's own settings
  take nothing from the environment that way. Never read such a file with `dotenv_values` alone.
- `load_env_file` is the only `.env` loader; `for_a_sign_in` also knows the files beside it, for `[auth]` alone. A file sets in Contexer's environment only the names Contexer
  reads (`file_may_set`), and names that only carry a credential (`_API_KEY`, `_AUTH_TOKEN`, `_ORG_ID`, four `AWS_`
  names). The app gets none (`[app] pass_env`), the agent its own provider's (`for_a_coding_agent`). Names that steer
  git, proxies, certificates, interpreters, `OTEL_`, `LANGFUSE_` and `CONTEXER_HOME` are refused outright. An
  endpoint is taken from a file only when every credential sent there is in that file (`_not_taken`): add a second
  credential a client sends along to `_SENT_ALONG`. So a file cannot send a key of the person to another address.
- An address a file gave is Contexer's alone (`address_from_file`): no agent gets it, and `contexer setup` asks first.
- A `.env` is read once per process, before any coding agent runs (`_first_read`).
- No secret in a prompt, log, transcript or commit (`CONTRIBUTING.md`, "Rules for the code").

## Tests

`tests/test_config.py`, `tests/test_project_config.py`, `tests/test_env_hygiene.py`, `tests/test_env_references.py`,
`tests/test_env_endpoints.py`, `tests/test_env_address_use.py`, `tests/test_byok.py`,
`tests/test_capabilities.py`, `tests/test_sign_in_from_env_local.py`. Reference: `docs/architecture.md` (configuration reference, user settings).
