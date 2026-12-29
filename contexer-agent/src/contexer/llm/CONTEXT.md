# llm/

Model providers: the catalog of who can be asked, the clients that draft checks, the tool-calling chat models
the agents run on, and discovery. Group: Base (`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `base.py` | `LLMProvider`, `LLMResponse`, the `LLMError` family, `sanitize_sensitive_text`, `same_model` |
| `catalog.py` | `ProviderSpec`, `provider_spec`: per provider the endpoint, key variable, default model, OpenCode id |
| `capabilities.py` | `ModelCapabilities`, `model_capabilities`: what one model can do, each fact with its source |
| `factory.py` | `create_llm_provider`, `compiler_provider`: which provider drafts the checks |
| `openrouter.py` | `OpenAICompatibleProvider`, `OpenRouterProvider`, `OpenAIProvider` |
| `anthropic.py` | `AnthropicProvider`: the Messages API over httpx |
| `agent_cli.py` | `ClaudeCodeProvider`, `ClaudeCodeChatModel`: model calls through the `claude` CLI login; `login_of` and the base classes both logins share |
| `opencode_cli.py` | `OpenCodeProvider`, `OpenCodeChatModel`: model calls through an `opencode serve` of its own, on any model OpenCode is signed in to |
| `chat.py` | `chat_model`, `resolve_model`: LangChain chat models with tool calling, for `crew/` |
| `discovery.py` | `list_models`, `check_key`, `try_model`: ask a provider what it offers |
| `structured.py` | `parse_json_object`, `strict_parameters`, `where_json_breaks`: structured data from free-form replies |

## Inputs

- `config/` for settings and keys (environment first); the provider's own HTTP API.

## Outputs

- `crew/` runs its agents on `chat.py`; `cli/` (`setup`, `models`) uses `discovery.py` and `catalog.py`;
  `verification/`, `skills/`, `gate/` and `workflow/` draft with the providers.

## Rules

- A secret never leaves in a log or an error: `sanitize_sensitive_text` runs on what is reported.
- A capability says where it came from (`catalogue`, `measured`, `assumed`); an assumption is never shown as
  a measurement.
- With the `claude-code` provider the CLI runs with its tools off, no saved session and no project settings. With
  `opencode` the server refuses every tool, starts in an empty folder without the person's MCP servers, and
  each conversation is deleted. Its list of providers holds keys: only names are taken from it.
- A login is asked nothing while a model's record is read: asking OpenCode starts it.
- LangChain is imported only when a chat model is built.
- Azure and OpenRouter differ in endpoints and quirks: the catalog holds that, not the callers.

## Tests

`tests/test_llm_base.py`, `tests/test_llm_providers.py`, `tests/test_llm_openrouter.py`, `tests/test_llm_chat.py`,
`tests/test_capabilities.py`, `tests/test_structured.py`, `tests/test_agent_cli.py`,
`tests/test_opencode_login.py` (over HTTP, against `tests/fake_opencode.py`).
Reference: `docs/architecture.md` (models and bring your own key).
