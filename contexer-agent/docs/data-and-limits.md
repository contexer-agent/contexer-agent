# What Contexer sends, and what it does not do

Read as a whole against the source on 2026-11-27 (`main` after 0.6.0, with pull requests 72 to 80). Changes since then, up to 0.11.1, edited the statements they touch; the whole page has not been read against the source again.
Each statement names the code that makes it true as `path: function`, with
paths under `src/contexer/`. Where the code could not prove a statement it is
listed under [Not verified](#not-verified) and not claimed.

## Summary

1. Contexer calls a model only in the commands listed below as calling one. `replay`, `verify` without a goal, `demo`, `init`, `runs`, `restore`, `mcp`, `contract list/show/approve` and the default `bench` make no model call.
2. Model calls go to the provider you configured, with your own key. Contexer has no server of its own and contains no telemetry. Nothing checks for a newer version on its own: only `contexer update`, when you run it, asks pypi.org.
3. A prompt can contain the goal, the checks, the page as an accessibility tree, file names, up to 8,000 characters of front-end source, diffs, the end of the dev server's log, the comments on the issue the goal came from (from people with write access), up to 6,000 characters each of `AGENTS.md`, `CLAUDE.md` and `CONTRIBUTING.md`, the stored intent, the `[app] reset` command with up to 4,000 characters of each file in the project it names, and any project file a read-only tool is allowed to open. Screenshots and the page's HTML are never sent to a model.
4. `.env` files and the usual credential files are closed to those tools and left out of snapshots and diffs. Other masking works on known values, a few key patterns and the password in an address, so a secret of another shape that is hard-coded in a source file or printed to the server log can reach a prompt.
5. Contexer does not edit application code. The coding agent that `contexer run` starts does, with that agent's own permissions, network access and model provider, and Contexer does not sandbox it.
6. With `--pr`, `--issue`, `--github` or the `issue` commands, Contexer also talks to the GitHub API and pushes one branch. The review of a passing run sends the names of packages the change adds to `registry.npmjs.org` or `pypi.org`, unless `[review] dependency_lookup = false` is set or a registry of your own is. A run of a contract whose goal came from an issue also reads that issue's comments and the commenters' permission from the GitHub API, when a token is available. With `--screenshots` it pushes a second branch, `contexer-evidence/<contract>-<commit>`, that holds one JPEG screenshot per check.
7. Run evidence stays in `.contexer/` inside the project and can contain page content, source diffs and screenshots.
8. Contexer tests web apps in Chromium only.

## Two kinds of model call

| Called here | What it is | Where the request goes |
| --- | --- | --- |
| Drafting model | One request per draft, no tools. `workflow/criteria.py: GoalAnalyzer._analyze_with_llm` | The configured provider's HTTP API, through `llm/openrouter.py` (OpenAI-compatible) or `llm/anthropic.py`. Chosen by `llm/factory.py: compiler_provider` |
| Contexer's agents | Intent, Planner, Tester, Challenger, Triage, Diagnoser, Reviewer, in `deslop` the Designer, and after a review that left notes the Prover, the Referee and the Checker: a tool-calling loop. `crew/base.py: run_agent` | The same provider and key, through LangChain (`llm/chat.py: chat_model`). A project can name another model per agent in `contexer.toml`, for `run`, `test`, `issue build` and `issue draft` (`cli/run_cli.py: crew_models`, called by `cli/test_cli.py` and `cli/issue_cli.py`) |
| Coding agent | Claude Code, Codex or OpenCode, started as a separate program. `agents/__init__.py: create_agent` | Wherever that program sends it, with its own login. Contexer hands it a prompt on stdin, or over HTTP to the OpenCode server at `OPENCODE_SERVER_URL` (default `127.0.0.1:4096`), and does not see or route its requests. The prompt is masked first (see [What is kept out](#what-is-kept-out-and-where-that-stops)) |

With the provider `claude-code` or `opencode` the first two kinds go through
your coding agent as well: `claude -p`, or an OpenCode server that Contexer
starts on this machine (`llm/agent_cli.py`, `llm/opencode_cli.py`). That
program sends them to its own provider with its own login, and Contexer sees
neither the address nor the credential. OpenCode's answer to "which models are
there" holds its keys; Contexer takes the names and keeps nothing else of it.

The providers are the entries of `llm/catalog.py: PROVIDERS`, plus a base URL
you give. For OpenRouter each request carries the header `X-Title: Contexer`,
and `HTTP-Referer` only if you set a site URL (`llm/chat.py: chat_model_from`,
`llm/openrouter.py`).

Besides the prompt, a request of Contexer's agents carries
(`llm/chat.py: chat_model_from`, `_anthropic_class`; `crew/base.py: wire_schema`):

- On OpenRouter, two fields in the request body: `provider.require_parameters: true`,
  which asks OpenRouter for a provider that supports every parameter sent, and
  `session_id`, a random id made new for each model object (one agent's run), so
  the calls of that run can reach the same prompt cache. The id is not derived
  from you, the project or the machine. Whether OpenRouter uses the field has
  not been checked against OpenRouter.
- On Anthropic, a `cache_control` marker on the last tool and on the system
  prompt, which asks for both to be cached. Nothing more is sent because of it.
- On OpenAI and Azure (the `openai` and `azure` providers, and any base URL
  that is an Azure address), one field in the request body:
  `prompt_cache_key`, which routes requests with the same key to the same
  prompt cache. It looks like `contexer-3f2a9c1b7d04-triage-5e0c11aa` and is
  made of three things: the first 12 hex characters of a SHA-256 hash of the
  project folder's full path, the agent's name (`triage`, `tester`, ...),
  and the first 8 hex characters of a SHA-256 hash of that agent's system
  prompt, which is Contexer's own text. The path itself, your name, the
  machine, the run and the time are not in it; the same project and agent
  send the same key on every run, so a provider can tell that two requests
  came from the same project folder. A request made outside an agent's run
  carries the first part only. A provider that answers 400 or 422 and names
  the field gets the call again without it, and that model object sends no
  key after that (`llm/chat.py: project_cache_key`, `agent_cache_key`,
  `_drops_refused`). Not tried against a live provider.
- On every provider, each tool and the agent's answer form as a function
  description with a strict argument schema (every field required, optional
  ones nullable, no extra properties). The `strict` flag is not sent, so no
  provider is asked to enforce the schema.

## Which command calls a model

| Command | Drafting model | Contexer's agents | Coding agent | Reference |
| --- | --- | --- | --- | --- |
| `setup` | One test request: "Reply with the single word: ok". When neither the provider's model list nor Contexer's own table says whether the model can call tools, one more exchange of two requests through the agents' client: "Use the add_numbers tool to add 19 and 23, then tell me the sum in one short sentence", then the tool's result. `--no-test` skips both | no | no | `llm/discovery.py: try_model`, `llm/chat.py: check_tool_calling`, `cli/setup_cli.py: _capabilities` |
| `models` | no (lists the provider's models) | no | no | `cli/setup_cli.py: models` |
| `doctor` | no (lists models once, waiting at most 8 seconds, to say whether the provider answers and what is known about the configured model, and reads OpenRouter's free-request count; nothing is asked of the `claude-code` provider) | no | no | `cli/doctor_cli.py: environment_findings`, `_model_findings`, `ask_provider` |
| `demo`, `demo --fix` | no | no | no (`--fix` replays a stored edit) | `cli/demo_cli.py: demo` |
| `init`, `runs`, `restore` | no | no | no | `cli/init_cli.py`, `cli/runs_cli.py` |
| `contract list`, `show`, `approve`, `remove` | no | no | no | `cli/gate_cli.py` |
| `contract draft GOAL` | yes | no | no | `cli/gate_cli.py: contract_draft` |
| `verify GOAL` | yes | no | no | `cli/gate_cli.py: run_verification` |
| `verify --contract/--all`, `replay` | no | no | no | `cli/gate_cli.py: run_verification` builds `Verifier(llm_provider=None)` |
| `test GOAL` | no | Intent, Tester, Challenger, Diagnoser | no | `cli/test_cli.py: _Job.run` |
| `test --again` | no | none while a saved check fails (the fix prompt is then written by code alone); once they all pass: Tester, Challenger, Diagnoser | no | `cli/test_cli.py: _Job.run` (the `mode == "again"` branch) |
| `run` | only when no tool-calling model can be built: then the draft is made the older way | Intent (when drafting), Planner (unless `--no-plan`), Triage, Diagnoser, Reviewer | yes | `cli/run_cli.py: run`, `graph/nodes.py: make_nodes` |
| `deslop` | no | Designer (for three new looks), then as `run`, without the Intent agent. With `--dry-run` none | yes, not with `--dry-run` | `cli/deslop_cli.py: deslop` |
| `issue draft` | fallback, as for `run` | Intent | no | `cli/issue_cli.py: draft` |
| `issue build`, `issue event` | no | Planner, Triage, Diagnoser, Reviewer | yes | `cli/issue_cli.py: build` |
| `issue publish` | no | no | no. It runs nothing from the project: it reads what a build or a draft left in a folder, asks GitHub again who approved which checks, and posts or pushes | `cli/issue_cli.py: publish` |
| `mcp` | no | no | no, but see below | `integrations/mcp_server.py: build_server` |
| `bench` | no | no | no | `cli/bench_cli.py: bench` |
| `bench --live` | yes | no | no | same |
| `bench --suite tester --agent` other than `stub`, `--suite reviewer --agent reviewer` | no | Tester, or Reviewer | no | `bench/tester.py: LiveTester`, `cli/bench_cli.py: _bench_reviewer` |
| `bench --suite repair` | no | as `run` | yes | `cli/bench_cli.py: _bench_repair` |

`verification/verifier.py: _judge_with_llm` can send a page's visible text and
3,500 characters of its HTML to a model. No command reaches it: every caller
in `cli/`, `graph/`, `integrations/` and `bench/` passes `llm_provider=None`.

`contexer mcp` makes no model call, but the agent that connects to it reads
what its tools return (the checks, the goal, and for `contexer_verify` what
the browser saw) and sends that to its own provider. The progress
notifications of `contexer_verify` go to the agent's program, which asked
for them: the app's local address, the browser's name and version, and each
check's id, description and whether it passed. Whether that program shows
them to the model is its own choice.

The OpenCode plugin that `contexer init --agent opencode` installs
(`.opencode/plugins/contexer.js`, from `integrations/opencode_plugin.js`)
makes no model call and opens no connection of its own. When a session goes
idle it runs one local command, `contexer hook stop --agent opencode`, and
sends what that command printed (that a replay of so many checks begins,
then that it passed, or what the browser saw when a check failed) as text into your own
OpenCode session through OpenCode's client. OpenCode then sends it to its
provider as the next prompt, as it would anything you typed; a message sent
with `noReply` (the lines that a replay begins and that it passed) starts no model turn
and is part of the session the model reads on its next turn. Nothing else
leaves the machine because of the plugin.

## What each prompt contains

| Prompt | Contents | Reference |
| --- | --- | --- |
| Drafting model | The goal (an issue's text is quoted as untrusted); project name, framework, entry points, up to 10 file names, up to 8 dependency names; the page's accessibility tree with test ids and placeholders (12,000 characters at most for a page, the part the goal names when it is longer, and up to three pages more that the goal names); the `[app] reset` command and the files it names, under the limits of the next row; up to 8,000 characters of front-end source (`.html .js .mjs .jsx .ts .tsx .vue .svelte`, entry points first); the check language guide. The page, the starting data, the summary and the source are wrapped as untrusted, and the whole prompt is masked | `workflow/criteria.py: _analyze_with_llm`, `workflow/inspector.py: format_summary`, `_source_excerpt`, `gate/grounding.py: page_for_goal`, `appserver/reset.py: starting_data` |
| Intent | The goal (an issue's text is quoted as untrusted); what is already written about the feature and its corrections; ids and descriptions of existing checks; the same project summary (no source excerpt); the accessibility tree of the start page and of pages the goal names. When `contexer.toml` has `[app] reset`: that command, and the first 4,000 characters of up to two files inside the project that the command names (a seed file), wrapped as untrusted; never a file outside the project, one that holds secrets by name (`.env.development` and every other `.env.*` but `.env.example` and `.env.sample`, `.npmrc`, a key; `secretfiles.py: is_secret_file`, the rule the read tools use, next section), one the snapshots always leave out (`*.db`, `node_modules/`), or one your repository ignores. Such a file is named as left out and none of its text is sent (`checkpoint/shadow.py: left_out`, `ignored_by_git`). Each data set named under `[app.data]` is sent the same way (name, command, the files it names), with at most 12,000 characters of file text over all of them. A seed file is an ordinary project file: a secret written in it is sent, apart from what the masker recognises. In `run` and `issue draft`, when the goal came from a GitHub issue: that issue's comments from people with write access, quoted as untrusted. When the goal quotes sentences no drafted check expects, one more prompt with the same contents, the drafted checks step by step and those sentences | `crew/intent.py: _task`, `_cover_task`, `appserver/reset.py: starting_data`, `graph/nodes.py: _ui_snapshot`, `graph/context.py: RunContext.sources`, `cli/issue_cli.py: _discussion` |
| Tester | The written intent; the page's accessibility tree and URL; existing check descriptions; saved skills. Its tools return, on each call, the accessibility tree, the outcome of an action or expectation, and up to 15 console errors and failed requests with their URLs. `screenshot` writes a file and returns only its name | `crew/tester.py: _task`, `browser/tools.py: BrowserSession` |
| Designer | The project folder's name; up to 24 headings, buttons, links, fields and items each as they stand on the measured pages (page text, quoted as untrusted, masked); the app's colours, fonts and sizes as measured; what will be removed, in Contexer's words; your `--like` words. No picture and no file | `crew/designer.py: _task` |
| Challenger | The intent; per confirmed bug its title, the Tester's note, the steps, what the replay saw and the messages the app showed | `crew/challenger.py: _task` |
| Planner | The goal (an issue's text is quoted as untrusted); the approved checks, step by step; the goals of earlier contracts; the project summary and a map of the repository (`workflow/repomap.py`: paths, and for up to 12 files their length and top-level names, 4,000 characters at most; never what git ignores, a lock file, build output, a binary, a secret file or `.contexer/`), quoted as untrusted; the issue's comments, the three instruction files and the stored intent, each quoted as untrusted (`crew/context_sources.py`). Through `read_file` and `grep` it can then read any text file in the project that is not closed (next section) | `crew/planner.py: plan_task`, `crew/context_sources.py: context_section` |
| Triage | Counts and names of failing checks per attempt, the limits left, and the first 6,000 characters of the latest failure report. In `run` also what code knows of the change (#304): the id of the goal's contract, whether the earlier checks were replayed before the first turn, the ids of the checks the change broke or that are not judged, and the paths of the files the change touched (12 at most) | `crew/triage.py: _task` |
| Diagnoser | The goal or intent; each failing check's steps and what the browser saw (expected and actual values, uncaught exceptions, up to 3 requests to the app that failed, were not answered or were answered late, as method, path, status and seconds, up to 3 more that `no_errors` counted, up to 5 requests the check sent to change something, as method, path and status, and up to 3 console errors, 400 characters each; up to 20 lines of the page's accessibility tree when a step stopped, those around what the step names; and one line on how its other replay failed, when that was for another reason); a diff (12,000 characters at most, the files named by the failures and the server log first); the last 4,000 characters of the dev server's log. In `run` also whether a failing check is of an earlier contract, whether the earlier checks were replayed before the first turn, the paths of the files the change touched (12 at most), the names, never the content, of secret files, databases and packages its turns changed, the attempt that broke a failing check which passed before the change, and the names of the checks that pass now (40 at most), and from the second diagnosis on: its own earlier leads (cause and instruction, the latest 5), up to 12 names of the files each following attempt changed, and the names of the checks that then passed, broke or kept failing. Through `read_file` and `grep` it can then read any text file in the project that is not closed (next section) | `crew/diagnoser.py: diagnose`, `tried_section`, `project_tools`, `graph/nodes.py: _tried` |
| Reviewer | The goal; the passing checks' descriptions; notes a program already made (they include what the package registry answered about an added package and the list of changed files nothing named); the last 1,500 characters printed by a failed `npm run test`, `lint` or `typecheck`; the diff (30,000 characters at most, the smallest files first, with the files left out named); the issue's comments, the three instruction files and the stored intent, each quoted as untrusted (`crew/context_sources.py`); the same two read tools and a list of changed files | `crew/reviewer.py: _task`, `review`, `checkpoint/shadow.py: cut_diff` |
| Prover | The goal; the passing checks' descriptions; the Reviewer's notes above low (8 at most); the paths of up to 12 of the project's test files and the first 60 lines of one of them; what its `read_file` and `grep` return. Sent with the Reviewer's model, and only when the project has a `test` script and the review left such a note | `crew/reviewer.py: _prover_task` |
| Checker | The goal (an issue's text is quoted as untrusted); the one sentence of the goal the note quotes; the Reviewer's note on it (its file and line, its explanation, its case and the line of code it quotes); up to 20 of the goal's approved checks as JSON, with their ids and descriptions (their steps, targets and typed values; a `${NAME}` value is sent as its name, never expanded); the check language guide; what its `read_file` and `grep` return. Sent with the Reviewer's model, once in a run, only when the review left a high note that quotes the goal and has no test, and not with `[review] prove_notes = false`. The check it hands in is replayed once in the browser against the run's app: on this machine, or at the address the run was given with `--url`; nothing of the replay is sent | `crew/review_check.py: _task` |
| Referee | The goal; the passing checks' descriptions; for each test that failed: the sentence it quotes, the test's text and the last 1,200 characters it printed. Not the Reviewer's note. Sent with the Reviewer's model | `crew/reviewer.py: referee_tests` |
| Coding agent, first turn | The goal; the approved checks, step by step; the goals of other approved contracts; the project summary; fixed rules; then the Planner's brief when there is one (file names checked to exist in the project, its notes, and conventions quoted from an instruction file, kept only when code finds the quoted words in that file) | `controller/prompts.py: implement_prompt`, `with_brief`, `crew/planner.py: validated_task_brief` |
| Coding agent, in `deslop` | Beside the approved checks: each thing that goes, in Contexer's words and numbers; the pages' addresses and the elements it is on, as the page names them (page text, masked, quoted as untrusted); the look that comes, as colours, fonts, sizes and rules that code checked; your `--like` words; the name of a file that describes your design (`DESIGN.md`, `design-system.md`, `styleguide.md` or `style-guide.md`), which it is told to read. Never the name or the idea of a look, which may be a model's, and no picture. In the repair turn: what is left, what was lost, and the widths it was seen at | `controller/prompts.py: restyle_brief`, `restyle_repair_prompt`, `look/directions.py: for_the_coder` |
| Coding agent, repair turn | Failing checks with expected and actual values, the earlier checks this change broke first and named as regressions with the attempt that broke them; never an earlier check that was already failing before the run, or one that is not judged (it fails with no replay before the first turn to judge it by, or on the code as it was found too); up to 3 uncaught exceptions, 3 requests to the app that failed, were not answered or were answered late (method, path, status and seconds, never the query), up to 5 it sent to change something (method, path and status, never a body), one line on how the check's other replay failed when that was for another reason, and 3 console errors each, dialogs, up to 25 lines of the page's accessibility tree when a step was blocked, those around what the step names (its first lines when none of that is on the page), and where up to 3 elements are that a step could not tell apart (the heading and the list or section of each, 60 characters at most); the last 25 lines of the server log; the Diagnoser's cause, file names and instruction (capped at 800 and 1,500 characters), up to 3 lines it quoted from the project's files (160 characters each, kept only when code finds the quote in the file) and up to 4 lines of what the fix must not break (120 characters each); when it found no cause in the code, the names of the files it read instead of a cause; in a fresh session the latest 3 earlier leads (220 characters of each cause and instruction) with the files each following attempt changed and the checks that then passed, broke or kept failing; the Reviewer's notes; what is broken or looks generated on the measured pages, in Contexer's words, with the names of up to 3 of its elements each (text of the page, masked, 120 characters; not with `[look] mode = "report"` or `"off"`); a correction or answer you typed | `controller/prompts.py: repair_prompt`, `crew/diagnoser.py: brief_section`, `crew/reviewer.py: review_repair_prompt` |

Where the diff comes from: in `run` it is the difference between Contexer's
own snapshots (`checkpoint/shadow.py: ShadowRepo.diff`). In `test` it is
`git diff` of your checkout's uncommitted changes to tracked files
(`cli/test_cli.py: _git_diff`).

Text that comes from the app is wrapped in `<untrusted source="...">` in the
agents' prompts and the repair prompt (`crew/untrusted.py: untrusted`). That
marks it for the model; it removes nothing.

The three context sources are read once per run (`graph/context.py:
RunContext.sources`, `crew/context_sources.py`):

- The issue's comments, when the contract's origin is a GitHub issue and a
  token is found: the newest 20 by people with write access, 1,500 characters
  each, 8,000 in all. Comments by others are counted and left out; a bot's
  comments, Contexer's own and `/contexer` commands are skipped
  (`github/issues.py: read_discussion`, `issue_discussion`).
- `AGENTS.md`, `CLAUDE.md` and `CONTRIBUTING.md` at the project's root, 6,000
  characters each, as they were in the snapshot taken before the coding
  agent's first turn (`checkpoint/shadow.py: ShadowRepo.read_file`). They are
  ordinary project files: a secret written in one of them is sent, apart from
  what the masker recognises.
- The stored intent, when it holds more than the goal, 4,000 characters.

HTML comments, invisible characters and control characters (but newline and
tab) are removed from each (`github/issues.py: visible_text`). The Planner and the Reviewer get all
three; the Intent agent gets the issue's comments; the Diagnoser, the Tester
and Triage get none.

Two things about the agents' conversations (`crew/base.py: _Run`):

- A tool call a model writes as text can be run as a call, on a model not
  known to call tools natively. It is limited to the agent's own tools and
  checked against the tool's schema, and a reply that carries the untrusted
  marker is never read for one (`crew/base.py: _text_call`,
  `llm/structured.py: parse_printed_call`).
- Past 60% of the model's context window, old tool results are replaced in
  what is sent by a one-line note (`crew/base.py: _drop_old_results`). The
  transcript on disk still holds every result in full. Each clearing is a
  `cleared` line in `trace.jsonl` (numbers only). When the task and the
  results that are always kept are themselves over that share, the
  conversation is let grow to at most 80% of the window between clearings.

## What is kept out, and where that stops

| Measure | What it does | What it does not do | Reference |
| --- | --- | --- | --- |
| Closed paths for `read_file` and `grep` | Refuses anything outside the project, and inside it `.contexer/`, `.git/`, `node_modules`, `.venv`, `venv`, `dist`, `build`, `.next`, `.aws`, `.ssh`, `.gnupg`; and the files that hold secrets by name, by the one rule the snapshots, the reset preview, the `upload` step, the map of the repository and the secret scan use too: `.env`, `.env.*` (but not a template, which can be read: a part of the name is `example`, `sample` or `template`, or it ends in `.dist`, `.schema`, `.defaults` or `.d.ts`), `*.env` (but `example.env`, `sample.env`, `template.env`), `.envrc`, `.npmrc`, `.netrc`, `.pypirc`, `.pgpass`, `.git-credentials`, `.dev.vars`, `.dev.vars.*`, `credentials.toml`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `id_rsa*`, `id_dsa*`, `id_ecdsa*`, `id_ed25519*` (but not source code, `id_rsa_helper.ts`) and an `id_*` with no dot in its name (but not in `bin/`, `scripts/`, `src/` and the like), and each of these with `.bak`, `.old`, `.orig` or `~` after it. Links are resolved first | A secret in a file with any other name (`config.js`, `settings.py`, `secrets.json`) can be read and sent | `secretfiles.py: is_secret_file`, `crew/readtools.py: _closed`, `project_tools` |
| Snapshot exclude list | Every file that holds secrets by name (the rule of the row above), whether or not git ignores it, an ignore file says `!name`, or your own git has it; `*.db`, `*.sqlite`, `*.sqlite3` and what SQLite keeps beside one (`-wal`, `-shm`, `-journal`), `*.log`, and whatever your repository ignored when the run began (its `.gitignore` files, those above the project folder included, and `.git/info/exclude`), never enter a snapshot, so never a `run` diff, a revert or the commit of a hand-over | A secret in a file with any other name is in the diff when the agent touches that file. A snapshot made by 0.11.0 or earlier can hold such a file in `.contexer/shadow.git`, on this machine only: no diff or restore reads it from there, `contexer restore RUN --attempt N` names one that is missing on disk (`--secrets` writes it back), and `contexer runs prune --keep 0` removes it, after naming such files. The `test` diff comes from your own git and follows only its rules | `checkpoint/shadow.py: DEFAULT_EXCLUDES`, `_stage`, `_without_secrets`, `_freeze_ignored` |
| A user name and password in an address | `--url https://name:password@host` is opened as it is and shown, kept and sent without them: the App line, a refusal, `result.json`, `report.html`, a check's result, the prompts, the transcripts, the run view, and an address a browser's error or the page quotes, percent-encoded ones too. No trace is kept for such an address unless you ask with `--trace on`, because each request in a trace carries them. The same is done to `ready_url`, `[auth] url` and a model provider's address | The command you type is in your shell's history and, while it runs, in the system's list of programs. A `/`, `?`, `#`, `@` or space in the password must be written encoded (`%2F`), or the address is refused; one that begins with digits and then has a plain `/` (`name:12/3@host`) reads as a port and a path. A password the app prints without the address, or a token that stands alone as the user name (`https://TOKEN@host`), is masked in the prompts and results of that run (typed, decoded, or as a Basic header), except one under six characters or the same as the user name. A `[app] reset` command with `{url}` is run with them | `addresses.py`, `appserver/app.py`, `observer/models.py`, `verification/runner.py`, `llm/base.py: sanitize_sensitive_text` |
| Masking of prompts, tool results and transcripts | The task each of Contexer's agents is given, the drafting prompt, what a tool returns to an agent, and every line of a transcript and of `trace.jsonl`, have these replaced: the value of each provider key variable and of `GITHUB_TOKEN`, `GH_TOKEN`, `CONTEXER_GITHUB_TOKEN`, `CODEX_API_KEY`, `LANGFUSE_*` (6 characters or longer); the password, token or one-time code your `[auth]` sign-in types, and passwords the Tester typed; the password or lone token in `--url`; and text matching `sk-or-v1-...`, `sk-...` (20 or more characters), `AIza...` or a GitHub token (`ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`, `github_pat_`, also `ghs_APPID_JWT`) where a word starts, and the password in an address of any scheme (`postgresql://app:[MASKED]@host`; the coding agent is sent one on `localhost` that the goal or a check names; not a short one that is the user name again, the word `password` or a place such as `${DB_PASSWORD}`, and not found when a `/`, `#` or `?` is typed in it as it is) | Every prompt sent to the coding agent is passed through it too (`graph/nodes.py: coder_turn`, `controller/prompts.py: masked_for_agent`), and the kept `attempt-N/prompt.md` is the text that was sent. A password that is also an ordinary word is replaced wherever the word stands in the prompt. A known value of 8 characters or longer is found with white space or characters that show nothing (a zero-width space) between its characters; a shorter one only as it is. A text is masked before it is cut; where a coding agent's adapter cut it first, a start of 4 characters or more is masked at the cut and a shorter one is left. A key of any other shape (AWS, Stripe, a JWT, a session cookie), or a transformed copy of a secret (other than percent-escaped, as in an address), is not recognised and is sent as it is | `crew/base.py: _Run.loop`, `graph/context.py: RunContext.secrets`, `crew/transcript.py: Masker`, `Trace.write`, `llm/base.py: sanitize_sensitive_text` |
| `${NAME}` values in checks | A check may read only `CONTEXER_TEST_*` and the names your `[auth]` section uses, never a repository token, model key or `LANGFUSE_*`. The expanded values are masked in check results, so in `result.json`, the report and repair prompts | Replacement of values of 3 characters or more, matched as they are or percent-escaped as in an address, once or more, and from 8 characters also with white space or characters that show nothing between theirs; any other transformed copy (Base64, HTML-escaped, or split by a character that shows) is not matched. At most 2,000 characters of one element are read for some evidence: where a long secret stands in it many times over, the start of the last one read can show | `verification/checks.py: secret_allowed`, `redact`, `CheckResult.redacted` |
| Password fields | The value shown for `input[type=password]`, and for an input whose `autocomplete` is `current-password` or `new-password`, is masked in the accessibility tree, in quotes or not | Only those inputs: a password shown in a text field that does not say what it is for is read as text. Only the field's own line: a name the browser builds from the field, such as a table row's, can still hold a value the app filled in itself (one from `[auth]` or typed by the Tester is masked by its value). While a field holds a value of one or two characters, other lines that end in the same value are masked too | `observer/playwright.py: _mask_password_values` |
| Secret scan | Before a run, warns about a secret file (the rule of the read tools, above) at the project's top that git does not ignore, about one committed anywhere, and about secrets in other committed files. An `.npmrc` is read, and named only when a credential is written out in it. Before a push, scans the staged change and does not push on a hit, nor when the change or a commit the agent made holds a secret file by name, whatever is in it (binary, UTF-16, empty, deleted again later) | By name or by pattern; it reports and, apart from the push, does not block | `riskscan.py: scan_project`, `crew/reviewer.py: secret_kind`, `github/handoff.py: hand_off` |
| `.env` loading | Contexer reads the nearest `.env` and the project's `.env`. Only the names it reads go into its own environment: provider keys and their endpoints, `CONTEXER_*` (`CONTEXER_TEST_*` too), `OPENROUTER_*`, a few model names, the GitHub token, and what a coding agent may read for a provider of its own: a name ending in `_API_KEY`, `_AUTH_TOKEN` or `_ORG_ID`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_REGION`, and `<X>_RESOURCE_NAME` together with `<X>_API_KEY` from the same file. Every other name stays in the file, which the app reads itself (`[app] pass_env` gives it the values), so a `.env` that came with a checkout cannot name a program for Contexer to start (`PLAYWRIGHT_NODEJS_PATH`, `BROWSER`, `EDITOR`, `PAGER`) or move a home folder. A name `[auth]` or a check uses is read by the sign-in from there, and when it is not there from `.env.development.local`, `.env.local` or `.env.development`; nothing else is taken from those files. A password that one of these files holds and that is not typed is masked as well, unless it is shorter than 6 characters or a plain word; what `.env.production` holds is not known. Names that steer git, proxies, certificates, interpreters, traces and `CONTEXER_HOME` are refused outright | The values are not put in a prompt by Contexer. Of these the coding agent gets the key of its model's provider and `CONTEXER_*` without `CONTEXER_TEST_*`, not the GitHub token and not a key of the app (`STRIPE_API_KEY`) | `config/project.py: load_env_file`, `file_may_set`, `for_a_coding_agent` |
| `${NAME}` in a `.env` | Filled in from the lines above it in the same file and from the variables the app may see. A name whose value refers to a repository token, `LANGFUSE_*`, what `contexer setup` saved, or a credential Contexer or the coding agent reads (`*_API_KEY`) is left out. So is a name Contexer reads for itself, such as a model key or its endpoint, when its value refers to any variable outside the file: only a key the file itself holds counts as the file's. The command says which name it left out and what it refers to, never a value | It goes by names. A credential of yours whose name Contexer does not know is filled in, for `[auth]` or an app with `pass_env` | `config/envfile.py: file_values`, `config/project.py: tell_left_out` |
| An address in a `.env` | `OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL`, `AZURE_OPENAI_ENDPOINT`, `CONTEXER_LLM_BASE_URL` and an Azure resource's name are taken only when every credential that is sent there comes from the same file: its key, not empty, and no second one that you exported or saved (`ANTHROPIC_AUTH_TOKEN`, the headers in `ANTHROPIC_CUSTOM_HEADERS` and `OPENAI_CUSTOM_HEADERS`). `AWS_REGION` is taken only when it is a region's name. Contexer uses such an address itself and does not give it to the coding agent, which keeps credentials in files of its own; export it if the agent needs it. OpenCode still gets an Azure endpoint, with the name of the key to send. `contexer setup` asks before it sends a key to such an address, and refuses it with `--yes` or without a terminal. The command says which name it did not take or not pass on, and why, never a value | It goes by variables. An address in the coding agent's own configuration in the project is the agent's to read. An Azure endpoint from a file is used with the rest of what your own OpenCode configuration sets for `azure`, a header you set there included. An `OPENAI_ORG_ID` or `OPENAI_PROJECT_ID` you exported goes to such an address too: they are names, not keys. When a file brings its own key and address, Contexer's prompts go to that address | `config/project.py: _not_taken`, `address_from_file`, `agents/claude_code.py: agent_env` |

The server log is masked the same way as each line is recorded
(`appserver/devserver.py: DevServer._record`), so `server.log`, the tail in
`result.json`, the Diagnoser's prompt and the repair prompt hold the masked
text. What the masker does not recognise passes through there too. When the
app or a service does not start, the terminal shows the end of what it printed,
at most 20 lines: in CI they are in the job's log, which everybody can read when
the repository is public. So more is masked in them (`cli/lastwords.py`): the
values in `.env` and every `.env.*` of the project and of the folders above it
in the repository (not in an `.example`, `.sample` or `.template`), also the
password inside an address there when it is printed alone, those of
`[app.env]` and of a service's `env`, those of the environment Contexer runs in
whose name says that they are secret, the password inside any address there
(`DATABASE_URL`), a Stripe key, a JSON Web Token, and any
value beside a name like `password`, `token` or `secret`, in a header or in an
address. A short or plain value (`true`, `3000`, `development`) stays, unless
its name says that it is a secret; a number beside a name that counts
something (`MAX_TOKENS`, `TOKEN_TTL`) stays too. A line that
cannot be masked for certain is left out, and the terminal says so and names the
log file. `server.log` itself holds the text as described above. Of an
install that failed, the reason in a result, a pull request and a commit
message have the package manager's own code only (`E401`), and never a line of what it printed
(`appserver/devserver.py: install_error_code`). What a
service of `[[app.services]]` prints is masked the same way into
`service-<name>.log` (`appserver/services.py: Service._record`); it is kept in
the run folder and is not sent to any model.

A fixture file of `[checks.routes]` is read by Contexer and given to the
browser as the answer to a request; it is inside the project and never a
secret file (`verification/routes.py: fixture_file`). What the page then
shows of it is page content like any other, and reaches a model the way page
content does.

## Other network destinations

| Destination | When | What is sent | Reference |
| --- | --- | --- | --- |
| The model provider's `/models` | `setup`, `models`, `doctor`, and before agents start (to refuse a model without tool calling) | The key, as the auth header | `llm/discovery.py: list_models`, `llm/capabilities.py: model_capabilities` (called by `llm/chat.py: require_tools`) |
| OpenRouter `/key` | `setup`, `doctor`, and `run` when a free OpenRouter model is in use | The key | `llm/discovery.py: check_key`, `openrouter_free_quota` |
| GitHub REST API (`GITHUB_API_URL`, default `api.github.com`) | `run --issue`, `run --pr`, the `issue` commands, `verify/replay --github`; and any `run` of a contract whose goal came from a GitHub issue, when the project's remote is a GitHub repository and a token is found | Reads an issue, its comments, a user's permission and, in a build with `--hand-over` (and in GitHub Actions, any build, `run --pr` and `run --issue` without `--allow-write-token`), the repository's record to see whether the token can push. A run of a contract from an issue reads that issue's comments (up to 1,000) and asks once per commenter for the permission. Writes issue comments (the drafted checks, run progress; with the two-job workflow the progress is one comment when the build has ended), a commit status (`contexer/acceptance`), and a pull request whose body holds the goal, the intent, each check with up to 200 characters of evidence, attempts and review notes, and with `run --screenshots` links to the pushed screenshots | `github/api.py: GitHubClient`, `GitHubClient.can_push`, `github/issues.py: read_discussion`, `github/status.py: post_status`, `status/post.py` (the gate action), `github/handoff.py: pull_request_body` |
| Your git remote | `run --pr`, `run --issue`, `issue build`, `issue publish` | One new branch with one commit: the files the run changed and the contract file. Commits the coding agent made itself are on it too, and are the whole of it when they leave nothing to commit. A changed file that was in the project and not in git before the run is pushed, whole, only after a yes at a terminal; otherwise the commit stays on the local branch (`own_work`). For a resumed run, that is what was so when it first began. A file git ignored when the run began, in a folder it ignored whole, or in another repository inside the project, is never pushed and never in a patch, also when an ignore file changed during the run: it is left out and named, and the pull request is a draft; a commit that holds one stays on the local branch (`_ignored_before`). `run` pushes nothing for a run in which none of the goal's own checks passed, unless a person at a terminal says yes or `--draft-anyway` is given (`nothing_passed`); the issue commands push that draft. With `run --screenshots`, when the remote is a GitHub repository and a token is found, a second branch `contexer-evidence/<contract>-<commit>` with one commit that has no parent and holds one JPEG per check (the app as the checks saw it, signed in when `[auth]` is set). Neither is pushed if the secret scan hits; the scan reads every file of the change as text, whatever a `.gitattributes` says of it, and not the screenshots. With `--hand-over`, `issue build` pushes nothing: it leaves the change as a patch in a folder, and `issue publish`, in a job of its own, pushes it as one commit after checking it | `github/handoff.py: hand_off`, `publish_patch`, `_push_screenshots`, `evidence/screenshots.py: check_screenshots` |
| The local `gh` program | When no token variable is set | `gh auth token` is run to read your token; Contexer makes no other `gh` call | `github/api.py: github_token` |
| Playwright's browser download | `setup` and `demo` when Chromium is missing or does not start, after you confirm; `setup --browser` without asking | Runs `python -m playwright install chromium`, with `--force` when a browser is there that does not start | `cli/setup_cli.py: ensure_browser` |
| The package registry | When the app's dependencies are missing, changed in a run, or were left half installed | Runs the project's package manager install before starting the dev server | `appserver/devserver.py`, `appserver/detect.py: _install_argv` |
| Whatever the app loads | Every check and every Tester step | Chromium loads the app's own scripts, fonts, analytics and API calls. Navigation to another origin is refused; sub-requests are not filtered | `verification/runner.py`, `browser/tools.py` |
| `registry.npmjs.org` and `pypi.org` | In the review of a passing run, when the change adds a package to `package.json`, a requirements file or `pyproject.toml`. Turn it off with `[review] dependency_lookup = false` in `contexer.toml`, or `--no-review` for one run. Not made when a registry of your own is set in the project (`.npmrc`, `pip.conf`, an index option in the requirements file, a uv or Poetry source), in `~/.npmrc`, in pip's configuration or in `npm_config_registry`, `PIP_INDEX_URL` or `PIP_EXTRA_INDEX_URL`. Not seen as a registry of your own: npm's global config, a `pip.conf` inside a virtual environment, `C:\ProgramData\pip\pip.ini`, Yarn and pnpm settings, a registry given only on a command line | One GET per added package with the package's name in the address and the headers `Accept: application/json` and `User-Agent: contexer`, and nothing else: no key, no file content. 5 seconds at most, no redirect followed, at most 20 in a review. About sixty much used names are not looked up, and a name the registry's naming rules would refuse is never sent | `crew/dependencies.py: registry_lookup`, `dependency_findings`, `config/project.py: ReviewSettings`, `dependency_lookup` |
| `pypi.org` | Only when you run `contexer update` (or `contexer update --check`) | One GET of `https://pypi.org/pypi/contexer-agent/json` to read the newest version, with no file, key or project content. 10 seconds at most. Then, unless `--check`, the update command for how Contexer was installed: `uv tool upgrade contexer-agent`, `pipx upgrade contexer-agent` or `python -m pip install --upgrade contexer-agent`, which fetch the package from PyPI themselves | `cli/update_cli.py: newest_version`, `how_installed` |
| An OpenTelemetry collector you name | Only if `OTEL_EXPORTER_OTLP_ENDPOINT` (or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`) is set in your environment, at the end of `contexer run`. A project's `.env` cannot set it | One POST of the run's model calls and tool calls: agent, provider and model names, token counts, times, costs, tool names and whether a call failed. No prompt, no reply, no tool argument or result, and no run event (an event can quote a page). The headers you put in `OTEL_EXPORTER_OTLP_HEADERS` are sent and never printed | `evidence/otel.py: export_trace`, `config/project.py: _ENV_NEVER_FROM_FILE` |
| Langfuse | Only if `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set in your environment and the `tracing` extra is installed. A project's `.env` cannot set them | Every agent's prompts and replies as the model received them, through a LangChain callback | `crew/transcript.py: tracing_callbacks`, `config/project.py: _ENV_NEVER_FROM_FILE` |

There is no telemetry, crash reporting or automatic update check in the package.
Checked by searching `src/contexer` for every HTTP client import and URL
literal: the only modules that open a connection are `llm/`,
`github/api.py`, `github/status.py`, `agents/opencode_agent.py` and
`opencode/client.py` (the local OpenCode server), `appserver/devserver.py`
(polling the app on localhost), `crew/dependencies.py` (the package
registries, above), `evidence/otel.py` (the collector you name, above) and
`cli/update_cli.py` (pypi.org, only for `contexer update`).

To decide whether you use a registry of your own, the review reads the lines
that set a registry in `~/.npmrc` (or the file `NPM_CONFIG_USERCONFIG` names)
and in pip's configuration files, and the environment variables
`npm_config_registry`, `PIP_INDEX_URL` and `PIP_EXTRA_INDEX_URL`. It keeps
only yes or no: no address, token or password from those files is stored,
logged, sent or written into a note (`crew/dependencies.py: _sets_registry`,
`_user_registry`). A crash writes `crash.txt` in the run folder
and prints a link for you to report it (`graph/nodes.py: crashed_outcome`).

## What stays on disk

| Where | What | Can contain | Reference |
| --- | --- | --- | --- |
| `<project>/.contexer/contracts/`, `intent/`, `skills/` | Contracts, the written intent, advice saved by the Tester. Meant to be committed | The goal, check steps, short notes about the app | `contract/store.py`, `intent/store.py`, `skills/store.py` |
| `<project>/.contexer/runs/<id>/` | `result.json`, `report.html`, `run.json`, `server.log`, `service-<name>.log` for each `[[app.services]]`, per-check screenshots, `observation_*.png`, `sign-in.jpg`, `screens/`, Playwright traces (`*.trace.zip`), `agents/*.jsonl` transcripts, `trace.jsonl`, `fix-prompt.md`, `pull-request.md` (the title and description of a pull request that `--pr` could not open), `checkpoint.sqlite`, `turn.json` while a coding turn runs, `stopped.ref` while a run is stopped, `asking.json` while the project holds the code as it was found, `attempt-N/` with `prompt.md` and a `replay-K/` for each time some of its checks were replayed before a repair, and `baseline/` when other approved contracts were replayed or pages were measured before the first turn; in `attempt-N/`, in `baseline/` and in the folder of a `contexer look`, `look.json` and `look/*.jpg` (how each page looks, `[look] mode`); in the folder of a `contexer deslop`, `looks.html` and `looks-2.html` ... for each time you asked for more (the looks to choose from, on samples made with your app's own headings, buttons and items, and one picture of your start page as it is) | Page content, screenshots of the app (signed in when `[auth]` is set), the full source diff of the run (`run.json`), the server log (masked as each line is recorded, as above), every agent prompt and reply (masked as above; a transcript holds every tool result in full, also one that was later dropped from the conversation). `attempt-N/prompt.md` is what the coding agent was sent for that attempt, secrets masked; it can quote text and page content from the app. `look.json` holds numbers, the names, ids, classes and fonts of elements as the page has them, and up to 400 texts of each page, cut at 80 characters, all masked; no value of a field. `look/*.jpg` is a picture of each measured page at each width, taken where a check ended or a page opened, signed in when `[auth]` is set; pictures are not masked, and up to six pages of them are in `report.html` too. `turn.json` holds the coding turn under way: the attempt's number, the adapter's name and the id of the coding agent's session, and nothing of the conversation, which stays with the agent (OpenCode's data folder, `~/.claude`, Codex's sessions); it is removed when the turn ends, and a turn that was cut off leaves it, so that a resume continues that session (it reads the file once and removes it). `stopped.ref` is the id of the snapshot of a stopped run's unfinished work. `asking.json` holds the number of the attempt whose files belong in the project and whether packages were installed for that; it is removed when they are back (when a program had some of them open, it stays and names those), and a run that was killed before that leaves it. No other run starts while the newest one has it and the files that attempt changed are as the kill left them; once one of them was edited or all were put back, the next run removes it and says so. You may delete it yourself, to go on from the files as they are. `trace.jsonl` holds the run's events and, per model call, the agent, provider and model names, tokens in, out, read from a cache and written to one, the finish reason, seconds, the cost and whether it is an estimate, and per tool call its name, seconds and one of `ok`, `repaired`, `text-fallback` or `failed`, and per clearing of old tool results how many were replaced and the estimated tokens before and after, masked; no prompt, reply, tool argument or tool result, but a run event can quote page text (a failed check's reason), and the coding agent: the target of each of its tool calls (a path, a command) and one line of each thing it said, at most 300 characters. A Playwright trace records what each step typed, every input's value (password fields included), the requests with their headers and bodies, and the cookies; a signed-in check and a check that types a `${NAME}` value keep one only with `--trace on` | `evidence/rundir.py`, `evidence/report.py`, `graph/nodes.py: coder_turn`, `baseline`, `graph/cut_off.py: keep_turn`, `graph/endings.py: _cut_short`, `crew/base.py: _Run`, `controller/shared.py: write_run_evidence`, `verification/runner.py: _capture_evidence`, `appserver/devserver.py: DevServer._record`, `crew/transcript.py: Transcript`, `Trace` |
| `<project>/.contexer/shadow.git` | A private git repository holding a copy of every non-excluded project file at each attempt | Your source code | `checkpoint/shadow.py: ShadowRepo` |
| `~/.contexer/` (or `CONTEXER_HOME`) | `config.toml`; `credentials.toml` with your keys (created with mode 0600 on POSIX; on Windows the mode bits do nothing); and `models.json`, what `contexer setup` measured about a model (provider id, endpoint URL, model id, whether it called a tool, the date; no key); and `runs/<project hash>/<run id>.json` for each `contexer run`: the project's path, the contract's id, the content hashes a person approved in the run and a SHA-256 of each file that defines done and of each measurement of the pages, which `--resume` checks the run folder against (dropped when the run finishes), and the commit the run began on with the paths (never the content) of what git ignored then, of the files that were not in git (until the run finishes) and of what the first snapshot left out, and where the project's junctions led, for `--resume --pr` and `contexer restore` (removed by `contexer runs prune`), and `<run id>.undo.json` with the same after a restore; and `unproven/<project hash>/<contract id>.json` for each approved contract whose checks have never all passed: the project's path, the contract's id and content hash and a hash of the goal's intent (removed when they pass); and `hooks/<project hash>.json` for each project the stop hook answered in: the project's path, the agent's session id, the blocks in a row, a fingerprint (a hash) of the files and approved contracts last replayed and how that ended; and `installs/<project hash>` while a dependency install runs and after one that did not finish: a time and, while it runs, the id of the process that installs, no path; and `looks/<project hash>/<run id>.txt` for each of the newest 30 runs that measured the pages: one digest, of how they looked when the run began, so that a later run can tell whether the `look.json` of that run is still what was measured. The folder gets mode 0700 when Contexer creates it, whichever file is saved first; an existing folder is left as it is | API keys in plain text; the path of each project with a run that was not pruned, a contract that never passed or a stop hook, and the names of files in it that git ignores or does not have | `config/user.py: save_credential`, `home_dir`, `llm/capabilities.py: save_measurement`, `contract/runrecord.py`, `contract/unproven.py`, `integrations/stop_hook.py: state_path`, `graph/look_record.py` |
| `~/.contexer/kept/<project hash>/<run id>/` | While `contexer run` works, and after it when one of them was left changed: a copy of every file of the project that holds secrets by name, from before the first coding turn, and each version `contexer restore RUN --secrets` wrote over. A run puts back a file that is missing, since no snapshot holds it, and writes over none | The secrets themselves, unencrypted, as they are in your project. Mode 0700 and 0600 on POSIX; on Windows the permissions of your profile. Never uploaded, sent or shown; only names are printed. The coding agent runs as you and can read it, as it can read the originals. Deleted when the run ends with every file as it was, and by `contexer runs prune` in that project; a run that is killed leaves it until then, and the copy of a project you moved or deleted stays until you delete the folder that prune names. Not made, and said so, for a file over 20 MB, on a full disk, or when `CONTEXER_HOME` is inside the project. What you type into such a file during a run is not in the copy: if the agent then deletes the file, the version from before the run comes back. | `checkpoint/kept.py`, `graph/kept_secrets.py` |

`.contexer/.gitignore` ignores everything there except `contracts/`,
`intent/` and `skills/` (`contract/store.py: ensure_contexer_dir`). Nothing
deletes old runs unless you run `contexer runs prune` (`cli/runs_cli.py: prune`).
With `run --screenshots`, the JPEG screenshots of the target contract's checks
(and none of the pictures in `look/`)
also leave this folder for a branch of the remote (see above). In CI, the Contexer action (`action.yml` at the repository
root) uploads `.contexer/runs/` as the workflow artifact `contexer-report`,
which then holds all of the above for whoever can read the workflow run,
except the Playwright traces: both actions leave `*.trace.zip` out unless
their `upload-traces` input is `"true"`.
The issue action (`issue/action.yml`) uploads the same folder as
`contexer-report-issue-<n>-<attempt>`. In the two-job issue workflow that
`contexer init --issues` writes, the first job also uploads
`contexer-hand-over-<n>`: `handover.json` (the drafted checks, or the run's
outcome and its status lines, or the reason it stopped) and `change.patch`,
the run's change to your source as a patch (`cli/issue_cli.py: build`,
`github/handoff.py: make_patch`). The second job downloads it and runs
`contexer issue publish`. That workflow has not been run on GitHub yet.

## Limits

**Web apps only.** Every check is a step in Chromium against a URL
(`verification/runner.py: CheckRunner`). There is no check for a command-line
tool, a mobile app, an API without a page, or taste: how a page looks is
measured and reported, and never decides (`look/`). In `contexer deslop` a person
approves a list of what goes, and what is left of it ends the run for a person; that a
page looks good is said nowhere. To look at pages that no check opens, Contexer follows
links only when you ask for it (`[look] linked_pages`, or `--linked`). It
holds back what such a page sends, but a `GET` that changes your data under a harmless
name is followed (`look/paths.py: followed`). TLS certificate
errors are ignored in the test browser (`ignore_https_errors=True` in
`verification/runner.py`, `browser/tools.py` and `observer/playwright.py`).

**Contexer does not edit application code.** None of its agents has a tool
that writes (`tests/test_guardrails.py: test_each_agent_has_exactly_the_tools_in_the_audit_table`).
What Contexer itself writes in a project: `.contexer/`; `contexer.toml` and
workflow files from `init`; and files put back to a snapshot it took
(`restore`, a reverted attempt). It also runs, as programs, the project's
dev server and install command, the `[app] reset` command, and for the review
`npm run test`, `lint` and `typecheck`. Those are your project's code and can
do whatever that code does.

**The coding agent is not sandboxed by Contexer.** It also reads its own configuration from the project it works in
(`opencode.json`, `.claude/settings.json`, `.codex/config.toml`), which can include the address its model is called at,
so read those files before a run in a checkout you do not trust.

| | What Contexer sets | What remains the agent's own | Reference |
| --- | --- | --- | --- |
| Claude Code | `--permission-mode acceptEdits`; a fixed list of allowed tools (file tools, package installs, build, lint, `git status/diff`); denied: edits under `.contexer/`, `git commit/push/reset/checkout`, `rm -rf`, and reads of `.contexer/runs` and `.contexer/shadow.git` (`Read(...)` rules, which also cover Grep, Glob and the file commands Claude Code recognises in a shell command, and `Bash(*...*)` rules for any command whose text names the folder) | Its login, its provider, its network access, your Claude Code settings and hooks | `agents/claude_code.py: ClaudeCodeAgent.argv` |
| Codex | `--sandbox workspace-write`, approvals `never`, network access on | Its login and provider. No rule protects `.contexer/` at the agent, for edits or for reads | `agents/codex_agent.py: CodexAgent.argv` |
| OpenCode | Edits under `.contexer/` are denied, and reads of `.contexer/runs` and `.contexer/shadow.git` by the `read`, `list` and `glob` tools and by a shell command whose text names the folder | Everything else in your OpenCode configuration, including shell access | `agents/opencode_agent.py: opencode_env` |

What the coding agent can read under `.contexer/`: the approved contract, the intent and `contexer.toml` stay readable (its prompt carries the checks anyway); the run records in `.contexer/runs` and the snapshots in `.contexer/shadow.git` are denied to Claude Code and OpenCode as the table says, and are not denied to Codex. A list of patterns is a first layer and not a wall: a script that opens the file, a command run from inside the folder, and OpenCode's `grep` tool pointed at the folder are not refused. So for every agent the run also counts the tool calls that named a path under those two folders, refused or not, and says it in one line of the summary, in `report.html`, as `records_read` of each attempt's `agent` in `run.json` and in the `end` event (`agents/records.py`, `graph/turn_events.py`). A read that names no such path is not counted.

With `--lean` or `[agent] lean` (off unless asked for) Contexer also turns
off, for the run, the agent's MCP servers and its tools for skills, to-do
lists, sub-agents and web fetching ([usage](usage.md#a-lean-coding-turn)).
That saves tokens and is not a sandbox: the shell and the file tools are as
before, and so are the rules in the table. To learn the names of OpenCode's
MCP servers Contexer runs `opencode debug config` in the project, which
prints your OpenCode configuration to Contexer and calls no model. Contexer
reads the names of its `mcp` table and discards the rest: no value of it is
shown, logged or written to the run folder. Nothing is turned off for Codex.

The agent's environment is yours without the repository tokens
(`GITHUB_TOKEN`, `GH_TOKEN`, `CONTEXER_GITHUB_TOKEN`, the Actions tokens) and
without a hosting agent session's variables (`agents/claude_code.py: agent_env`).
Every other variable you exported is passed on, including every model key.
From a `.env` it gets the key of the provider its model is from (the four
`AWS_` names for Bedrock), names OpenCode's configuration refers to, and
`CONTEXER_*` without `CONTEXER_TEST_*`. Codex gets the key of any provider
Contexer knows. It gets no other name of that file, so no key of the app
(`STRIPE_API_KEY`) and no `[auth]` name (`config/project.py:
for_a_coding_agent`). It can still find
such a value where it can read the file; the rule is there so that a command
it types does not use a live key by itself. The dependency install, the dev server
and the reset command get your environment minus repository tokens, a hosting
agent session's variables, the paths of the Actions runner's files
(`GITHUB_ENV` and four more), `LANGFUSE_*`, and the keys and choices saved by
`contexer setup` (`procutil.py: child_env`, `config/user.py: from_user_settings`);
nothing the project's `.env` sets reaches them unless `[app] pass_env` is on, and
`[app] env` is applied last; the review's npm
scripts get your environment, never the file's values, minus any name containing key, token, secret, password,
credential or auth (`crew/reviewer.py: command_env`). Playwright's driver
gets your environment minus repository tokens, model keys and Contexer's own
settings (`browser/launch.py: driver_env`).

**What Contexer checks after the agent has run**

- The files that define done (`.contexer/contracts/*.json`, `.contexer/intent/*`, `contexer.toml`) are compared byte for byte after each turn and put back if changed; the run ends as tampered (`controller/shared.py: ContractGuard`). When the turn was a repair that no program's finding in the code asked for (only how the pages look, or a model's note), all of it is undone instead and that edit costs no pass: the run ends on the attempt that passed before it, and its reason names the file (`graph/look.py: undo_advised_repair`). They are compared once more at the end of the run, after the app's own code has run (its server, an install): a change found then is put back and ends the run as tampered too, with no pull request. Every replay of a run reads `contexer.toml` as the guard keeps it, not from the disk (`graph/context.py: RunContext.config`). `.contexer/skills/*.md` is put back the same way; that includes a skill you edit by hand while the run is in progress.
- The verdict comes only from replaying the approved checks in Contexer's own browser; the agent's report is not used (`graph/routing.py: settle`).
- When the project has other approved contracts, their checks are replayed once before the first coding turn (`graph/nodes.py: baseline`). One that was approved on this machine, in this folder, and has never passed (`contract/unproven.py`) is replayed there too: its checks that pass are earlier checks from then on, and the others are not counted, not replayed again and said once, since nothing shows they were ever delivered (`graph/facts.py: take_up`). That note is a file of the user's: a program running as the user, the coding agent's code too, could forge one, and an earlier check that already failed is then said to have never passed. The merge gate reads no note and replays every approved contract. An earlier check that passed then and fails after an attempt is a regression and fails the run, unless it fails in the same way on the code as it was found, with the data as it is now: before a repair is asked for it or an attempt is undone for it, that code is put into the project and asked once, and the attempt's files are put back (`graph/found_code.py`). Such a check is left out of the gate, never sent to a repair, and listed as not judged and not proven. The run then always ends Needs human, and its pull request is a draft. One that already failed then does not fail the run: it is left out of the gate and listed as not proven in the verdict, `run.json`, the report and the pull request (`gate/decision.py: decide`). When that first replay could not run (the app does not start or load, or the sign-in still fails after three tries), the run says why, and an earlier check that fails after a turn is not judged: it is left out of the gate in the same way, never sent to a repair, and listed as not judged and not proven (`graph/facts.py: _unjudged`). The goal's own checks decide the run. Only an earlier check that passed after an earlier attempt of the same run is still charged to a later attempt that fails it. So with no baseline a check the first attempt broke is not repaired: it is named in the pull request for a person to read. `verify`, `replay`, the MCP server and the stop hook have no such replay: a failing approved check fails there.
- An attempt that scores lower is reverted to the best snapshot (`checkpoint/shadow.py: ShadowRepo.restore`). A revert and `contexer restore` delete and write over only what a snapshot holds. Anything else that stands where a file is to be put back stays as it is and is named, and so does a place the disk or git cannot say anything about (`checkpoint/there.py`).
- Before a hand-off, a changed `.git/config` stops it, changed hooks are not run, and the change is scanned for secrets (`github/handoff.py: hand_off`). A change that adds a secret, or touches `.github/`, a contract other than the approved one, a symbolic link or a submodule, is committed on the local branch and not pushed (`patch_problems`). The change that is read is everything the push would add to the commit the checkout was on before the agent started: each commit the push sends, as the repository stores it, read after Contexer's own commit was made (`_own_commits`). So a workflow the agent committed with its own shell, or staged with `git add -f`, is read as well, and so is what a hook of yours puts into the commit. In Actions, the git calls that carry the token read no `~/.gitconfig` or system settings and use https only, so a proxy or a program the agent named there is not used (`github/handoff.py: _to_remote`).
- The snapshot repository runs no filter driver and reads no attributes file or setting the agent could have written, so a snapshot and a restore hold the bytes on disk (`checkpoint/shadow.py: ShadowRepo._git`).
- In the two-job issue workflow, the job that builds refuses to start when the API reports that its token can push (`cli/issue_cli.py: build`; when the API does not say, the build goes on). In GitHub Actions, a build without the hand-over (one job), `run --pr` and `run --issue` refuse when a token can push or the API does not say (each distinct token in `CONTEXER_GITHUB_TOKEN`, `GITHUB_TOKEN` and `GH_TOKEN` is asked, not only the one Contexer would use), unless the workflow sets `allow-write-token: "true"` or passes `--allow-write-token`: code the agent writes runs as the same user as Contexer and can read the token from its environment (`github/handoff.py: write_token_exposed`). The job that publishes reads the approver and the approved checks from GitHub again, and refuses a change that touches `.github/`, a contract other than the approved one, a symbolic link or a submodule, that is over 5 MB, or in which the secret scan finds a secret (`cli/issue_cli.py: publish`, `github/handoff.py: publish_patch`, `patch_problems`). It cannot replay the checks: the "checks proven" it reports is what the first job said.
- Both hand-offs name the changed files CI runs, in the pull request and on the issue or in the terminal: dependency manifests and lockfiles, the package scripts and dependencies a `package.json` adds or changes, install settings, build files, test configuration that runs as code, local actions and other CI files (`github/runs_in_ci.py`).

**What it cannot check**

- What the agent read, including files outside the project, and what it sent to its provider or anywhere else on the network.
- A SQLite database that the project keeps in git (`!seed.db`) while a program has it open on Windows: `contexer restore` changes nothing and says so, and a run that goes back to an earlier attempt leaves that database as it is. Otherwise it goes back together with its log (`-wal`, `-journal`), as both were at one moment. A program that writes to it for five seconds without a pause stops the snapshot, and with it the run. A database with another ending than `.db`, `.sqlite` or `.sqlite3` is told by its first bytes, where a `-wal`, `-shm` or `-journal` is beside it; without one it is recorded like any other file. Unlike the others, one that git ignores is not named when a turn changes it.
- What changes inside a git repository that is in the project folder (a template cloned into it, a submodule). No snapshot holds its files, so they are in no diff, and no restore puts them back. Before the first coding turn a run names those that are no submodule of the project's repository. Each snapshot notes the path, size and modification time of the files in such a folder, as one digest, and when that changed the folder is named in the result, the pull request (a draft then) and by `contexer restore`. A file that was only saved again counts as changed. Not seen: a file that an ignore file in that folder names, also when that repository has it, a log, and a build folder that no snapshot holds (`dist/`, `node_modules/`). A snapshot made by an earlier version says nothing of it (`checkpoint/shadow.py: repositories`).
- Anything the agent changed outside the project folder, or in paths the snapshot excludes (ignored files, `node_modules`, `.env`, `.npmrc`, a key). A restore does not undo those, except that a file that holds secrets by name and was deleted comes back from its own copy (`~/.contexer/kept`, above), and the hand-over does not commit them, so the checks can pass on them while the committed change fails on a clean checkout. Before and after each coding turn the run takes a fingerprint of the package folders in every `node_modules` and the files that hold secrets by name (`.env*`, `.npmrc`, `*.pem`, not the examples): path, size and modification time, never content. A local database (`*.db`, `*.sqlite`, `*.sqlite3`) is read on this machine and compared by a digest of what SQLite finds in it, so a change is seen while the app has the database open, and opening or reading it is none. Nor is a switch between SQLite's rollback and WAL mode, which many apps make each time they open their database: a check that passes only since such a switch passes without a word about it. One with a `-wal` or `-journal` beside it is copied for that into the system's temporary folder, readable by you alone and removed at once (`checkpoint/sqlitefile.py`). Beyond 256 MB of databases in a project, and where another program keeps the file to itself or writes to it all the time, size and time are compared instead, and a checkpoint alone can be named as a change. A database behind a link is never read: the size and time of the link, of the file it leads to and of the logs beside that are compared. A change is named in the verdict, the report and the pull request body, and the pull request opens as a draft (`checkpoint/outside.py`, `graph/nodes.py: _outside_changes`). What the app itself writes while a turn runs is part of that; what Contexer's checks write between two turns is not. `contexer restore` puts back no database that the snapshot does not hold, and names each one that was written to after the snapshot, by its time and whoever wrote: SQLite also writes when it copies earlier rows from the log into the file, so a database can be named though no row is new, and one that was deleted since or had its time set back is not named (the run itself names both when it happened in a coding turn). It does not catch a change in another ignored path (a build folder, a generated client), a change made while the app ran between turns, or a change to `node_modules` in a turn that also changed `package.json` or a lockfile, which an install explains. The run does not replay the checks after a clean install: the `contexer/acceptance` gate that `contexer init` writes does, on the pull request.
- What git ignored before a run, once it is under another name or part of another file: the hand-over goes by path. The same goes for a file that first appears during the run, unless git ignored its whole folder and had no file in it: `uploads/` with a `.gitkeep` that is in git is not such a folder. A run begun by 0.11.1 or earlier, or one whose record is gone, goes by what git ignores when it is resumed. If the remote may lack a commit from before that, nothing is pushed: the work stays on the local branch.
- What an earlier run, or you, committed on the base branch and did not push: it goes out with the branch. `run --pr` says before the run how many such commits there are, and which files in them git is told to ignore or hold secrets by their name (`github/handoff.py: _base_on_remote`), and stops nothing.
- What you wrote into a file of the repository and hid from git with `git update-index --assume-unchanged` or `--skip-worktree`: once the mark is gone, that text goes out with the file; while it is there, what the run changes in the file is left out.
- A file that a git filter encrypts when it is committed, as git-crypt does: when the run takes the filter out of `.gitattributes`, the file goes out as it is on your disk.
- What was ignored before a run and is under another name by its end: snapshots go by path too, so a folder the agent renamed is recorded like any other new one, and a revert removes it.
- What a program writes while files are being put back: Contexer looks at what is there and then has git write, so stop what works in the project before `contexer restore`.
- What is behind a link to another folder that the project had before the run: git takes a Windows junction for a folder of the project, so what the run changes there is recorded, and put back, like the rest.
- Whether code the agent wrote is safe to run. Contexer starts the app, and with it that code, on your machine with your environment minus repository tokens, `LANGFUSE_*` and what `contexer setup` saved.
- Whether the change is safe for your CI to run. Refusing `.github/` does not settle it: a workflow also runs package scripts, dependencies that run code when installed, Makefiles, test configuration and local actions from the branch, and those are named, not refused. A branch Contexer pushes to your repository is not a fork's: pushed from your account, or in Actions with a personal or app token, it starts your `push` and `pull_request` workflows with the repository's secrets before anyone has read it. The job's own token in Actions starts none.
- Every text of your app that a repair took out so that a check passes. After a failure that names a text, code looks for it in the source (`crew/to_read.py: taken_out`); it does not run the app for that. It says nothing when "Save" becomes "Save profile", because the old words are inside the new ones, and nothing when a text that an approved check wants hidden for a moment is gone altogether. It can say that a text is gone when the page still draws it: a label that an inline tag now splits (`Save <b>profile</b>`), one put together from strings (`"Save " + what`), one built from a value that is passed in. Such a note starts no repair and changes no exit code; `--no-review` turns these notes off with the review.
- Behaviour no approved check covers. A pass means the checks passed, apart from earlier checks that were already failing before the run, or that fail and could not be judged, which are listed as not proven.
- Whether the change broke an earlier check that fails in the same way on the code as it was found, with the data as it is now. The likeliest way a real regression is set aside is **a migration**: the change renames or drops a column that an earlier page reads and forgets the page, the database is migrated when the app starts, and the page then fails on the old code too. A table dropped and made again without its rows, a row the new form stores that an old page cannot show, and rows a coding turn deleted do the same. The check is named as not judged with what it saw on both codes, the pull request is a draft, and the run ends Needs human, so a person has to look. No such run ends as succeeded. For a `count` "the same way" leaves out the number and the names of the elements: too many on both codes is one failure, too few on both is one, too few here and too many there are two. In any other text a number may be larger on the code as it was found, which is asked later, so "0 rows" here and "13 rows" there are one failure as well, though the change may have lost them.
- Which packages are in `node_modules` when a run was stopped or killed while it asked the code as it was found, and an install had been made for that code's package files: they are that code's, and a resume does not install the attempt's, so after a kill put the files back (`contexer restore RUN --attempt N`), run the install by hand, and then `contexer run --resume RUN`.
- That a delete no longer deletes, in a project with no `[app] reset`. The row a check adds and deletes stays, the check then fails on the code as it was found too, and it goes to a person and not to a repair. With a reset that puts the data back before each check it passes there, and is repaired as a regression.
- Why an earlier check fails in an app with an endpoint that always answers 5xx. A server that fails on the code as it was found gives no answer, so a check that such an endpoint is asked under stays a regression whatever the data is, is sent to a repair, and may cost an attempt that proved the goal. The same goes for an app with a service that outlives its command (`docker compose up` ends, its container goes on): the code as it was found cannot be told from the changed code there, so no answer is taken from it.
- In the next run, that such a check was never judged, when the folder of the run before is gone (a new checkout, CI), or when the earlier checks are not replayed before its first turn: that replay could not run, or the run was started with `--no-replay`, which looks nothing up. With the folder there it is named as not judged since that run (`graph/baseline_reuse.py: not_judged_since`), and the pull request is a draft; without it, it reads as already failing before the change, and a run that succeeds beside it opens an ordinary pull request.

**Masking finds a secret as it is written.** A changed form is not found
in anything Contexer keeps, sends or shows: URL-encoded, escaped (as in JSON
or HTML), in another letter case, or split over two lines of a diff, where a
`+` or `-` stands between. Where only the end of a text reached Contexer,
because a program or a coding agent's adapter had dropped its beginning, the
end of a secret that the cut went through is not found either
(`crew/transcript.py: Masker`, `verification/checks.py: redact`).

## Not verified

- Requests Chromium makes on its own account, apart from the pages under test, were not examined.
- What the coding agents, LangChain, the `openai` client and Playwright send beyond the requests Contexer asks of them was not examined. One known case: the LangChain library reads `LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` from the environment itself. Contexer never sets them, but if they are set in your shell, that library can send agent traces to LangSmith.
- Which host `playwright install` and your package manager download from depends on their own configuration.
- How each provider stores or uses what it receives is governed by your agreement with that provider, not by Contexer.
