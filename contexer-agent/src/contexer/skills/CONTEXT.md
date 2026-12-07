# skills/

What Contexer learned about testing one project, kept as Markdown in `.contexer/skills/`. Group: Records
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `store.py` | `SkillStore`, `Skill`, `skills_text`: save, list and match skills to an intent |

## Inputs

- `contract/store.py` for `ensure_contexer_dir`; `verification/checks.py` for `redact`; `llm/base.py` for
  `sanitize_sensitive_text`.
- A proposed skill from the Tester, and the intent it is matched against.

## Outputs

- `crew/` adds matching skills to the Tester's task; `cli/` and `controller/` list and guard them.

## Rules

- A skill is advice. It is never evidence and never changes a verdict: what the Tester reports is still
  replayed by code.
- No secret is written into a skill. A proposal with a configured secret value or an API-key shape is rejected;
  the name `${APP_PASSWORD}` is fine.
- A person can edit or delete any skill. With the folder gone, a run is a first run.
- The tamper guard covers the folder while a coding agent works
  (`docs/decisions/0003-what-defines-done-is-out-of-the-agents-reach.md`). The number of skills a run adds and
  is given is capped.

## Tests

`tests/test_skills.py`, `tests/test_guardrails.py`, `tests/test_small_hardening.py`.
Reference: `docs/architecture.md` (the Tester and `contexer test`).
