# Contexer (Python package)

This is the developer guide. The product overview is in the
[repository README](../README.md); [Try it yourself](docs/try-it.md) is the
step-by-step guide for users, and [The whole thing in one read](docs/guide.md)
is for someone who has never seen Contexer.

## Setup

```bash
cd contexer-agent
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
contexer setup        # a provider, your key and models, tested live; offers to install Chromium
contexer setup --browser   # only Chromium, with no key
```

Then run `contexer doctor`. It checks Python, Chromium, git, Node, the
drafting model, coding agents, OpenRouter's free requests left today and the
project in `--dir`, and prints the fix for anything missing.

**Models:** `contexer setup` saves a provider, key and models for every
project in `~/.contexer/` (any of 17 providers: `contexer models --providers`; with OpenCode or Claude Code signed in, `--provider opencode` or `--provider claude-code` needs no second key).
Exported variables, a project's `.env` and its `contexer.toml` take precedence.
Without setup, set one of `ANTHROPIC_API_KEY`,
`OPENAI_API_KEY` or `OPENROUTER_API_KEY` in the environment or `.env` (see
`.env.example`). With several keys set, the first in that order is used;
`CONTEXER_LLM_PROVIDER` (with `CONTEXER_LLM_MODEL` for its model) or
`[compiler]` in `contexer.toml` picks one explicitly. Draft quality depends on the model, so prefer a strong one (the
Anthropic default is `claude-opus-5-5`). With only an OpenRouter key, drafts
come from the free `nvidia/nemotron-3-ultra-550b-a55b:free` (33/40 seeded bugs
caught in `bench --live`), falling back to `openrouter/free` when it is
unavailable; `OPENROUTER_MODEL` overrides it. Replaying approved contracts
never calls a model.

**Optional, for `contexer run`:** a coding agent on `PATH`:

| Agent | Requirement |
| --- | --- |
| [Claude Code](https://code.claude.com) (`claude`) | Logged in, or `ANTHROPIC_API_KEY` set |
| [Codex](https://github.com/openai/codex) (`codex`) | `codex login`, or `CODEX_API_KEY` set. Runs in the `workspace-write` sandbox with network on. Codex reports no cost, so `--budget` doesn't apply and `--max-usd` is refused at the start; rounds and the time limit still do |
| [OpenCode](https://opencode.ai) version 1 (`opencode`, `npm i -g opencode-ai@1`; version 2 is [not supported yet](https://github.com/contexer-agent/contexer-agent/issues/385)) | With no model chosen it builds on Contexer's own provider and model (`azure/<deployment>`, `openrouter/...`), and the run's header says so. Where OpenCode has no such provider, it uses the free `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` with `OPENROUTER_API_KEY` set, and otherwise the run is refused before it starts. `--model provider/model`, `contexer setup --agent-model` or `OPENCODE_MODEL_ID` (with `OPENCODE_MODEL_PROVIDER`) name one. OpenCode's own free models answer nothing headless, so they are used only when you name one. No cost is reported for its turns, so `--max-usd` is refused at the start. Tested with 1.4.3 and 1.19.4 |

## Commands

Every command that works on a project takes `--dir PATH` (default: the
current directory); `setup`, `models` and `bench` do not. The commands that
start the app (`test`, `run`, `verify`, `replay`, `contract draft` and
`issue draft`) also take `--url URL`. Use `--url` when you already run the
app; otherwise Contexer serves static sites itself and starts the project's
dev server. A URL that is not on this machine or a private network needs
`--allow-remote` where checks nobody has approved would run: `test`,
`verify "GOAL"`, `contract draft`, `run "GOAL"` when Contexer's own agents
have no model, `run --yes`, and `verify` or `replay` with a contract that is a
draft or changed since its approval. Replaying an approved contract there
needs no flag; the command says that its steps act for real.
[What counts as this machine or a private network](docs/usage.md#check-an-app-that-already-runs).

The same groups as `contexer --help`:

| Command | What it does |
| --- | --- |
| **Get started** | |
| `contexer setup [--show]` | Bring your own key: a provider, models and a coding agent, tested live and saved for every project |
| `contexer demo [--fix]` | Create a todo app with a seeded bug and prove its contract; no key or agent needed |
| `contexer doctor` | Check everything Contexer needs, with the fix for each problem |
| `contexer init [--ci] [--issues]` | Detect how the app starts and prepare `.contexer/`; `--ci` writes the gate workflow, `--issues` the issue workflow |
| **Build and prove** | |
| `contexer test "INTENT"` | Understands what you meant (asking only when the goal can be read two ways), uses the running app like a user, reports only findings that replay, and writes the fix prompt to paste into your coding agent. No application code is changed |
| `contexer test --again` | Replays the checks the last run saved, with no model; explores further only when they pass |
| `contexer test --correct "..."` | Records what you meant ("deleting should ask first") in the intent and tests again |
| `contexer run "GOAL"` / `--contract ID` | Approve the checklist, drive the coding agent, prove, repair, and keep the best attempt |
| `contexer run --resume RUN` | Continue a run that was stopped; `--correct "..."` changes what done means first, and with `--pr` the checks are shown and approved again. Refused when what done means changed while it was stopped, or when the run has finished. `--max-usd N` is one budget for the whole run, `--no-review` skips the review of the diff, `--no-plan` skips the brief before the first turn, `--json` prints the run as one event per line for CI, `--plain` prints it without colour, redrawing or symbols (for a log or a screen reader), `--verbose` keeps the agent's tool calls in the output |
| `contexer run ... --pr` / `--issue N` | End in a pull request with the evidence; with `--issue` the goal comes from the issue and the PR closes it. A file you had untracked before the run that the run changed is pushed only after a yes at a terminal (with `--yes` the commit stays on a local branch). So is a run in which none of the goal's own checks passed, unless `--draft-anyway`; the draft of a run that did not succeed says so in its title (`[2 of 3 checks failing] ...`). Add `--screenshots` to also push one screenshot per check to a branch `contexer-evidence/...` and show them in the pull request (off by default: they show your app's data to everyone who can read the repository) |
| `contexer verify "GOAL"` | Compile a goal into a draft contract grounded in the running UI, then prove it |
| `contexer verify --contract ID` / `--all` | Prove saved contracts; no LLM calls |
| `contexer look [PAGES]` | Measure how pages look at phone, tablet and desktop width; `--against` a saved look says what is new. Never a gate; no LLM calls |
| `contexer deslop [PAGES]` | List what looks generated, choose what goes and which look comes (the app's own, or a new one), and have the coding agent replace it. Checks keep what the pages do. `--dry-run` only lists ([how](docs/usage.md#replace-what-looks-generated)) |
| `contexer contract draft "GOAL"` / `list` / `show ID` | Create and review contracts |
| `contexer contract approve ID` | Lock a contract at its current content (sha256). Any later edit needs re-approval |
| `contexer contract remove ID` | Delete a contract of the project. A draft is removed at once; one that was approved is asked about first (`--yes` does not ask) |
| `contexer runs` | Recent runs with outcome (`stopped`: it was ended before it finished, with the command that goes on with it), check counts and report paths, and what the last screen of a run said in place of "Succeeded". `--stats` adds up how the agent runs ended and what they cost, the coding agent's tokens by what they are paid as (sent fresh, read from a cache, written, and in how many model calls), and the tokens Contexer's own agents used with the share of the input a provider read from its cache; `--stats --by model` adds a row per model Contexer's own agents called, counted from each run's `trace.jsonl`, with the same share; `--json` prints the list or the numbers as JSON |
| `contexer runs show RUN` | The attempts of one agent run, each with the tokens its coding turn used, and for a stopped run where `--resume` would continue from. `--diff` prints what the run changed, `--diff --attempt N` what one attempt changed; coloured and paged in a terminal, a plain diff into a pipe |
| `contexer runs row RUN` / `runs compare BEFORE AFTER` | One agent run as a row: checks proven, attempts, and the model calls, fresh and cached input, output and largest call of the coding agent and of each of Contexer's agents (`--rows FILE` adds it to a file, as `contexer bench --suite repair --rows` writes its runs). `compare` sets two such files side by side with the difference, and exits 1 when a case proved fewer checks: that is never called a saving |
| `contexer runs prune --keep N` | Remove all but the newest N run folders (20 by default) and their snapshots. Lists them with sizes and asks first; `--dry-run` only lists, `--yes` does not ask. A stopped run that can still be resumed is kept unless `--include-unfinished` is given |
| `contexer restore RUN --attempt N` / `--stopped` / `--undo` / `--secrets` | Put the files back to a snapshot a run took; `--secrets`: only `.env`, `.npmrc` and keys, as before the run (what is there is kept first) |
| `contexer mcp` | Serve the approved checks to the coding agent you already work in, over MCP (see below) |
| `contexer init --agent NAME` | Set up the coding agent you work in: the MCP server, a stop hook, a deny rule for `.contexer/` and its instructions (see below) |
| **CI and GitHub** | |
| `contexer replay [--github]` | `verify --all` for CI. `--github` posts a `contexer/acceptance` commit status, with the token in the process that starts the app: in a workflow use the action, which does not ([why](docs/usage.md#why-two-jobs-and-what-they-do-not-stop)). In a pull request's job it also compares the contracts and `contexer.toml` with the base branch: a change to what defines done is named and needs action (exit 2) |
| `contexer issue draft N` / `build N --by LOGIN` / `event` | Post an issue's checks for approval; build them once approved; in Actions, act on the triggering event |
| `contexer issue event --hand-over DIR` / `issue publish DIR` | The issue workflow in two jobs: the first builds with a token that cannot write and leaves the change as a patch in DIR; the second checks the patch, pushes it and opens the pull request, and runs nothing of the project |
| **More** | |
| `contexer models [--provider P] [--free] [--search S]` | A provider's models; `--providers` lists every provider and the keys you have |
| `contexer bench [--live]` | Seeded-bug benchmark: catch rate and false-failure rate |
| `contexer bench --suite repair\|reviewer\|tester\|agent\|draft` | The other suites: repairs per engine, the review of a diff, the exploring tester, one of Contexer's own agents alone on fixed cases (`--agent triage\|intent`), checks drafted before a feature exists replayed on the app that has it (`--live` asks your model) |

Useful options:

- `--trace on-failure` keeps Playwright traces for failing checks, except
  signed-in checks and checks that type a `${NAME}` value (see "Apps behind a
  login").
- `--json` prints `result.json`.
- `--open` opens the HTML report.
- `--headed` opens the browser's window, to watch the checks being replayed
  (`run`, `verify` and `replay`).
- `run` also takes `--agent`, `--model`, `--attempts`, `--budget` and `--yes`.
  `--attempts 5` is the first build and up to four repairs; the default is 3.
  `--agent scripted --model turns.json` replays file edits from a JSON list,
  to try a setup end to end without a model.
- `run --lean` starts the coding agent, for this run only, without what its
  turn cannot use: MCP servers, and its tools for skills, to-do lists,
  sub-agents and web fetching. Their descriptions are otherwise sent with
  every model call of a turn. It is off unless you ask for it
  (`[agent] lean = true` does the same); the run's header says what was
  turned off. See [usage](docs/usage.md#a-lean-coding-turn).

**Exit codes:** `0` pass · `1` fail (a check was refuted) · `2` needs action
(unverified check, draft or modified contract, budget or time exhausted) ·
`3` error (app or agent could not run, or Contexer itself failed) · `130` stopped with Ctrl+C (the agent
is stopped and the project put back; `contexer restore RUN --stopped` brings
the unfinished work back).

## Inside your coding agent

One command sets up the agent you already work in:

```bash
contexer init --agent claude-code   # or: codex, opencode
```

| | Claude Code | Codex | OpenCode |
| --- | --- | --- | --- |
| MCP server | `.mcp.json` | `.codex/config.toml` | `opencode.json` |
| Stop hook | `.claude/settings.json` | `.codex/hooks.json` | a plugin: `.opencode/plugins/contexer.js` |
| Deny edits to `.contexer/` | `.claude/settings.json` (`permissions.deny`) | no such rule in Codex | `opencode.json` (`permission.edit`) |
| Instructions | `.claude/skills/contexer/SKILL.md` | `AGENTS.md` | `AGENTS.md` |

What you already have in those files is kept, each thing is added once,
and a file Contexer cannot read is left alone. Codex reads a project's
`.codex/` folder only once you trust the project. The agent starts
Contexer by the name `contexer`, so it must be on the PATH the agent sees.

The two sections below say what the server and the hook do.

### The MCP server

`contexer mcp` is a Model Context Protocol server on stdio. An agent you are
already working in starts it and can then ask Contexer five things:

| Tool | What the agent gets |
| --- | --- |
| `contexer_checks` | The approved contract: every check's steps and what it expects |
| `contexer_verify` | The checks replayed in a real browser, named with its version: passed, or what was expected and what the browser saw |
| `contexer_brief` | The instruction a Contexer run would give for the contract |
| `contexer_status` | How the last run in the project ended |
| `contexer_probe` | Advice, not a check: which API reads of the signed-in pages also answer a signed-out visitor |

For Claude Code, from the project folder:

```bash
claude mcp add contexer -- contexer mcp
```

For any other agent, add a stdio server whose command is `contexer` with the
argument `mcp` (and `--dir PATH` when the agent does not start it in the
project folder).

No tool approves a contract, edits one or changes a setting. You approve, in
a terminal, with `contexer contract approve ID`. `contexer_verify` starts the
app, runs your `[app] reset` if you have one, and writes its evidence under
`.contexer/runs`; it changes nothing else.

A replay takes 20 to 60 seconds. While it runs, `contexer_verify` sends MCP
progress notifications to a client that asked for them (one that sent a
progress token with the call): that it begins and how many checks there are,
the app's address once it answers, the browser and its version once it is
launched, then each check as it ends. What your agent shows of them is up to
the agent; OpenCode 1.4.3 asks for none, so there the call is a wait until
the verdict. The verdict it reads names the same browser:
`Replayed in a real browser: Chromium 131.0.6778.33 (headless).`

### The stop hook

An agent that may call a verifier may also not call it. A hook is code, so
it does not depend on the agent remembering:

```bash
contexer init --agent claude-code   # or: codex
```

This adds one Stop hook to the agent's project settings
(`.claude/settings.json`, or `.codex/hooks.json`) and keeps what you already
have there. When the agent says it is done, its own harness runs
`contexer hook stop`, which replays the approved contracts:

- **A check fails:** the stop is refused and the agent is handed what was
  expected and what the browser saw. It keeps working.
- **Still failing after three tries in a row:** the stop goes through and you
  are told, in the agent's own window, that the work is not proven. Another
  number: `[hook] max_blocks` in `contexer.toml` (below), or `--max-blocks N`
  on the command, which wins.
- **Nothing changed since the checks last passed:** nothing is replayed, so a
  turn that only answered a question costs about two seconds.
- **An approved contract was edited, or was approved in the last commit and
  is now gone or a draft:** the stop is refused, under the same cap, and the
  contract is named. Only you approve it again (or restore it).
- **No approved contract, a draft, nothing changed, or a `contexer run` is
  working here:** nothing is replayed, and the hook says why (the draft, the
  run and its process, or that no file changed), so standing aside never
  looks like a pass.

The hook never approves, edits or skips a check. In the project it writes
only a replay's evidence under `.contexer/`; what it remembers between stops
is in `~/.contexer/hooks/`, outside the project, and a
`.contexer/hook-state.json` in the project is ignored (the agent could write
one that says the checks passed). If Contexer itself breaks, the stop goes
through and says why.
`init --agent` also adds a deny rule for `.contexer/` to Claude Code's and
OpenCode's own permissions, so their edit tools refuse to change a contract.
The agent can still reach those files with a shell command, which is why the
CI gate (`contexer init --ci`) replays the contracts the pull request has and
names one it changed or deleted.

| Agent | Can a stop be refused? |
| --- | --- |
| Claude Code | Yes |
| Codex | Yes, once you have trusted the hook (`/hooks` in Codex) |
| OpenCode | Not a stop, but the same effect: Contexer's plugin replays the checks when a session goes idle and sends a failure into that session as its next prompt |

In OpenCode the session looks finished while the checks are replayed, so the
plugin first shows one line in it, without starting the model: `Contexer is
replaying 7 approved checks in Chromium`, and what follows. It is shown once
for each replay, and not at all when nothing is replayed. A replay that
passes ends with one more such line, `Contexer: all 7 approved checks passed
in Chromium 151.0.7922.34 (headless).`, so the wait has an end. Claude Code and
Codex read a hook's output only when the hook ends, so there Contexer can say
nothing until it has the answer.

## Project files

```text
<project>/
  contexer.toml                 optional settings (below)
  .contexer/
    contracts/<id>.json          approved contracts: commit these
    .gitignore                   written by Contexer; keeps everything else local
    runs/<run-id>/               report.html, result.json, run.json, screenshots,
                                 traces, server.log, attempt-N/
    shadow.git/                  private snapshot repository used by `run`
```

```toml
# contexer.toml
[app]
start = "npm run dev -- --port {port}"   # default: package.json dev/start script
port = 5173                              # default: a free port
host = "localhost"                       # the name the browser opens the app at; default 127.0.0.1
ready_path = "/"
ready_timeout = 120
install = true                           # from the lockfile when there is one, when packages are missing,
                                         # and again when an agent changes dependencies
pass_env = false                         # true: give the app the values of .env, for an app that reads no such file
allow_hosts = ["staging.acme.dev"]       # servers elsewhere the app may use while checks run; others are asked about
reset = "npm run db:reset"               # before every check (see below); {url} and {port} are filled in

[app.data]                               # other starting data, by name, for a check that says "data": "no-reports"
no-reports = "npm run db:empty"

[[app.services]]                         # another process the app needs: started before it, stopped after it
name = "worker"
start = "npx wrangler dev --local --port {port}"
cwd = "worker"                           # optional: a folder inside the project
port = 8787                              # ready when the port takes a connection, or: ready_url = "http://127.0.0.1:8787/health"
ready_timeout = 60

[checks]
network_errors = "own-5xx"               # which requests `no_errors` counts: own-5xx, own-4xx-5xx, off
pause = 0                                # seconds between checks (0 to 60), for an app that limits requests per user:
                                         # see "An app that limits requests" in docs/usage.md
rate_limit_wait = 60                     # seconds one check waits when the app answers 429 and asks for it (0 to 300);
                                         # all the checks of one replay wait twice that together

[checks.routes]                          # a request the browser makes, answered from a fixture file in the project
"api.search.example" = "tests/fixtures/search.json"   # a host; or a path of the app ("/api/geo*"), or an address with stars

[auth]                                   # sign in before checks (see below)
url = "/login"
steps = [
  { action = "fill", target = { label = "Email" }, value = "${CONTEXER_TEST_EMAIL}" },
  { action = "fill", target = { label = "Password" }, value = "${CONTEXER_TEST_PASSWORD}" },
  { action = "click", target = { role = "button", name = "Sign in" } },
]
expect = [{ kind = "url", contains = "/dashboard" }]

[compiler]
provider = "anthropic"                   # any id from `contexer models --providers`; default: `contexer setup`, then the first key set
model = "claude-opus-5-5"

[gate]
judged = "advisory"                      # or "block": a criterion with no check then stops the gate instead of being advice
definition_changes = "block"             # in CI, a pull request that changes an approved contract or [checks], [gate], [auth], [app]
                                         # is named and needs action; "warn" only names it. Read from the base branch, not the pull request
flaky = "pass"                           # or "fail": a check that failed once and passed on its second replay. Unset: it passes `run`, and fails `verify` and `replay` in CI

[agent]
name = "claude-code"                     # or "codex", "opencode"
max_attempts = 3                         # the first build and up to 2 repairs (--attempts)
budget_usd = 3.0
lean = false                             # true: for the run, the agent goes without MCP servers and its tools for
                                         # skills, to-do lists, sub-agents and web fetching (--lean, --no-lean)
keep_mcp = []                            # MCP servers a lean turn keeps, by name (OpenCode)

[hook]                                   # the stop hook of an agent you work in (`contexer init --agent`)
max_blocks = 3                           # times in a row it keeps the agent working while a check fails (--max-blocks)

[review]                                 # what the review of a passing run may do; all are on by default
dependency_lookup = true                 # ask npm or PyPI about each package the change adds (only its name is sent)
prove_notes = true                       # a model writes a unit test for a review note, run with the project's
                                         # test script; only a test that fails lets the note ask for a repair.
                                         # Also: one browser check drafted from one note, replayed once
repair_notes = true                      # the coding agent is asked once about a note no program confirmed
double_click = true                      # one check that saves a form is replayed with a double click on its button
                                         # (only with an `[app] reset`); a save that counts twice asks for a repair

[look]                                   # how the pages look: measured in the browser, never a pass or a fail
mode = "repair"                          # one coding turn may fix what is broken or looks generated; "report" only
                                         # tells you, "off" measures nothing
widths = [375, 768, 1280]                # screen widths in px
linked_pages = 4                         # also open pages no check opens, found through links. Default 0: none
allow = []                               # rules this project does not want to hear about, such as "gradient"
```

Set one to `false` to turn it off: with `dependency_lookup = false` no
registry is asked, with `prove_notes = false` the review's notes are
not backed by a test, no test a model wrote is run in the project, and no
browser check is drafted from a note. With `repair_notes = false` a note that
only a model stands behind is reported and no coding turn is spent on it. With
`double_click = false` no save button is pressed twice.

### Apps behind a login

With `[auth]`, Contexer runs the sign-in steps once per verification and starts
every check from that signed-in browser state (cookies and local storage, kept
in memory only). Use a dedicated test account:

- Without `[auth]`, a goal for a page behind the sign-in is not drafted: the
  command stops and prints the section to add, with the address and the fields
  of your sign-in page. `--signed-out` drafts it for a visitor all the same.
- `${NAME}` values are read from the environment (CI secrets) or the project's
  `.env` or `.env.local` at run time. They are never written to contracts. Typed `${NAME}`
  values and password fields are masked in `result.json`, `report.html` and
  repair prompts.
- A Playwright trace keeps what each step typed, every input's value
  (password fields too), the cookies and the request bodies. So a signed-in
  check, and a check that types a `${NAME}` value, keeps no trace unless you
  pass `--trace on`. The `[auth]` sign-in itself is never traced. The GitHub
  Actions leave traces out of the evidence they upload unless you set
  `upload-traces: "true"`.
- A check with `"login": false` runs signed out, for rules like "visitors are
  sent to the sign-in page".
- If sign-in fails, the run is an error (exit 3) that says what did not hold,
  where the browser ended up and what the page said, with a `sign-in.jpg`
  screenshot. `contexer doctor` reports unset secrets before you run.
- In `contexer run`, a sign-in that worked before the first turn and fails
  after a coding turn is tried up to 3 times. If it still fails and the change
  touched no file that names the sign-in, the attempt "could not be checked"
  and the run ends needs human with no repair turn (see
  [docs/usage.md](docs/usage.md), "When the sign-in fails after a coding turn").
- Sessions kept only in `sessionStorage` are not carried over; cookie and
  local-storage sessions are.

### Apps that save data on a server

Every check gets a fresh browser, but all checks talk to the same running app,
so whatever one check saves on the server is still there for the next. Then a
correct app fails "shows 2 entries" because an earlier check added one. The
failure then says how many checks that ran earlier may have saved something.
`[app] reset` runs before each check to put the data back, for example
`npm run db:reset` or `curl -sf -X POST {url}/api/test/reset`:

- It must be fast, because it runs once per check, and it must keep the
  `[auth]` test account.
- If it fails, its check is blocked as unverified, with the command's output.
  It is never counted as refuted.
- A check that fails is run once more after the reset. One that passes then
  is marked flaky: it counts as passed in a run, and fails the merge gate in
  CI unless `[gate] flaky = "pass"`; [Flaky checks](docs/usage.md#flaky-checks)
  says where that shows.
- A check that fails while the app answers 429 to the replay's own requests
  is replayed alone after the `Retry-After` the app gave, and the check
  after one that stays limited is held for it. Still limited, or asked to
  wait longer than `[checks] rate_limit_wait` (60 s), it "could not be
  checked": never a failure of the change, never a pass.
  A run's `Time` line says what it waited for the app's rate limit.
  `[checks] pause` keeps a replay under the limit from the start;
  [An app that limits requests](docs/usage.md#an-app-that-limits-requests).
- A signed-in check that fails on the `[auth]` sign-in page was signed out by
  the app. Contexer signs in again and replays it once, alone. Signed out
  again, it "could not be checked", like a rate-limited check;
  [A replay the app signs out](docs/usage.md#a-replay-the-app-signs-out).
- The drafting model is told to give the items a check creates unique names
  and to assert on those names, so drafted checks tolerate leftover data. A
  reset is still the reliable fix.

One reset gives every check the same data, and some pages have two states: a
list when the test account has records, and a sentence such as "Nothing in
your reports stands out." when it has none. Name the other data under
`[app.data]`, and a check that needs it says so:

```toml
[app]
reset = "npx wrangler d1 execute DB --local --file tests/contexer/seed.sql"   # the default, as before

[app.data]
no-reports = "npx wrangler d1 execute DB --local --file tests/contexer/empty.sql"
```

```json
{ "data": "no-reports", "steps": [{ "action": "goto", "value": "/app/assistant" }],
  "expect": [{ "kind": "visible", "target": { "text": "Nothing in your reports stands out." } }] }
```

- Before that check the `no-reports` command runs instead of `reset`, not
  after it; every other check starts from `reset` as before. A command that
  needs the default data first runs it itself (`npm run db:reset && ...`).
- The checklist you approve shows `data:   no-reports` on the check, and the
  approval covers it. Contracts without `"data"` are unchanged.
- The agent that drafts checks is shown each name, its command and the file
  the command names, and uses a name only from that list. When no listed data
  gives a state the goal describes, it leaves that sentence unchecked and says
  which data would be needed.
- A contract that names data `contexer.toml` does not define stops the replay
  with an error (exit 3) that lists the names it does define, before the app
  is started. Names are lower case letters, digits and dashes.

## Architecture

| Package | Responsibility |
| --- | --- |
| `cli/` | The commands. `term.py` is the terminal design they all share: no boxes, colour only for outcomes, aligned summaries, a live line while work runs |
| `config/` | `contexer.toml`, and the user's settings and keys in `~/.contexer/` |
| `llm/` | The 17-provider catalog, model discovery, key checks and OpenRouter's free-request count, and the drafting model clients |
| `contract/` | Contract model, canonical sha256, approval, file store |
| `verification/` | The closed check DSL, the Playwright runner (screenshots, traces), and the verifier. Verdicts are `verified`, `refuted` or `unverified`, each labelled `proven`, `LLM-judged` or `heuristic` |
| `gate/` | Fail-safe gate decision and the `VerificationSession` |
| `appserver/` | Start-plan detection, the dev-server lifecycle, and Windows Job Objects |
| `agents/` | The `CodingAgentAdapter` interface: Claude Code, Codex, OpenCode and a scripted agent |
| `checkpoint/` | Shadow-git snapshots and exact restores |
| `graph/` | The run loop: implement → prove → repair → review, as a graph that can wait for a person, stop and resume |
| `controller/` | What the loop is made of: scoring and keep-best, repeated-failure detection, the tamper guard, the prompts for the coding agent |
| `crew/` | Contexer's own agents (Intent, Planner, Tester, Challenger, Triage, Diagnoser, Reviewer, Prover, Referee, Checker), their budget, and the marker that quotes untrusted text |
| `browser/` | The browser the Tester uses, and the replay of what it found |
| `intent/`, `skills/` | What was understood about a feature, and advice saved about operating the app: files in `.contexer/` |
| `evidence/` | Run directories and the self-contained HTML report |
| `github/` | Commit status and job summary; the pull-request hand-off; the issue flow (draft comment, approval, live status) |
| `bench/` | Seeded-bug benchmark, including `--live` scoring of LLM-compiled contracts |
| `workflow/` | Goal-to-checks compiler (`criteria.py`) and the repository inspector |
| `observer/` | One page load into a UI snapshot (ARIA tree, test ids) that drafts are grounded in |
| `opencode/` | The OpenCode HTTP client the OpenCode adapter uses |
| `demo/` | The todo app with a seeded bug behind `contexer demo` |

What each command sends to a model, every other network destination and what
stays on disk are in [docs/data-and-limits.md](docs/data-and-limits.md).
The full technical reference is [docs/architecture.md](docs/architecture.md).
The design of the agents, with tickets and results per phase, is in
[docs/agentic/architecture.md](docs/agentic/architecture.md). All documents
are listed in [docs/README.md](docs/README.md).

## Contributing

See [CONTRIBUTING.md](../CONTRIBUTING.md) for the workflow, commit style and
what a pull request needs.

## Tests

```bash
python -m pytest -q -p no:cacheprovider --deselect tests/test_opencode_integration.py::test_live_opencode_e2e
contexer bench --repeats 2
```

The suite (about 6,200 tests, about 40 minutes on four cores) runs real Chromium against fixture apps, real Node process trees
for the dev-server tests, and real git for snapshots. It needs no network and
no model. The benchmark's React + Vite fixture runs `npm ci` once, so the
benchmark needs network the first time. Live-service tests skip themselves when their prerequisites are
missing. CI runs both commands on Linux, the tests with `-n auto` (pytest-xdist, in the `dev` extra:
one worker process per core, about 40 minutes on a 4-core runner). On Windows and macOS it runs the
tests that start no browser (`pytest --no-browser` skips a test at the moment
it starts one), installs the package cleanly and runs `contexer demo`, and
runs the benchmark once a week; see
[`.github/workflows/ci.yml`](../.github/workflows/ci.yml).
