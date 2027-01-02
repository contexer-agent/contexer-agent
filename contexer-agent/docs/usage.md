# Using Contexer

The longer how-to sections, moved here from the front page on 2026-11-28. For a first run, start with
[Try it yourself](try-it.md); for every command and setting, see the [developer guide](../README.md).

## Install

Python 3.11 or newer. The package is `contexer-agent` (`contexer` on PyPI is a
different project); the command it installs is `contexer`.

```bash
uv tool install contexer-agent   # or: pipx install contexer-agent, or: pip install contexer-agent
contexer demo          # no key needed: a todo app with a bug, caught in about ten seconds
contexer setup         # bring your own key, pick models (tested live)

cd contexer-demo
contexer doctor        # checks Chromium, git, Node, model keys, agents and this app, with the fix for each
contexer test "Users can add tasks and complete them, and the remaining count stays correct"
```

The last command is your first result: the bugs a replay confirmed, and a
fix prompt. A new install has no browser yet; the demo offers to download
Chromium, and `contexer setup --browser` does it on its own. The same command
downloads Chromium again when it is there and does not start.

**An app that saves data on a server needs a reset.** All checks talk to one
running app, so a note that one check adds is still there for the next. A correct
app then fails "After one note the count says 1 notes" with "3 notes". Name a
command in `contexer.toml` that puts the data back; it runs before each check:

```toml
[app]
reset = "npm run db:reset"   # your own command: it empties the database, or fills it with test data
```

Without one, a check that fails says how many checks that ran earlier may have
saved something, and the end of a `verify`, `replay` or `run` says what to do
about it. A static site needs no reset, nor does an app whose checks only read.
More under [Checks that start from different data](#checks-that-start-from-different-data).

The package is [on PyPI](https://pypi.org/project/contexer-agent/). For the newest
code before a release, install from GitHub:
`uv tool install "git+https://github.com/contexer-agent/contexer-agent.git#subdirectory=contexer-agent"`.
`uv tool install` and `pipx` put `contexer` on your PATH in its own
environment; if `contexer` is "not recognized" after a `pip` install, see
[Windows notes](try-it.md#if-the-install-fails-on-windows).

[Try it yourself](try-it.md) walks through every step and
says what each one should show.

## While `contexer run` works

A block is redrawn in place while a run works. It says who is working:
there is one lane for each of the three that take part, always in the same
place. These two frames are from a real run with OpenCode on
`azure/DeepSeek-V4.1-Flash-1017`, drawn at 80 columns from the run's own
events: the first while the coding agent works, the second five seconds into
the replay.

```
 ╭───╮  ✓ draft  ✓ approve  › build  · prove  · review  · hand off
 │o o│  Attempt 1 of at most 3 · implementing
 ╰─┬─╯  run 54s
  contexer  guides and checks, never edits your code · waiting for opencode
⠹ opencode  azure/DeepSeek-V4.1-Flash-1017 · writing the code · this turn 0:41
      4 tool calls · 1 file changed · 108.9k tokens
      Read app.js
      Read index.html
      Edit app.js
  chromium  replays the checks in a real browser · idle
  · Adding a task shows it in the list
  · The input is cleared after adding a task
  · Submitting an empty task adds nothing
  · The remaining count goes up with each task added
  · Completing a task lowers the remaining count and raises no errors
  · Deleting a task removes that task and keeps the others
  · The app loads without uncaught exceptions or console errors
```

```
 ╭───╮  ✓ draft  ✓ approve  ✓ build  › prove  · review  · hand off
 │◉ ◉│  Attempt 1 of at most 3 · proving
 ╰─┬─╯  run 1m 02s
  contexer  guides and checks, never edits your code · waiting for chromium
  opencode  writes the code · idle
⠹ chromium  Chromium 151.0.7922.34 (headless) · replaying check 5 of 7
      ━━━━━━━━━━━─────────  4 of 7 replayed · this replay 0:05
  ✓ Adding a task shows it in the list
  ✓ The input is cleared after adding a task
  ✓ Submitting an empty task adds nothing
  ✓ The remaining count goes up with each task added
  › Completing a task lowers the remaining count and raises no errors
  · Deleting a task removes that task and keeps the others
  · The app loads without uncaught exceptions or console errors
```

- `contexer` is Contexer itself. It drafts the checks, plans, reads a
  failure for its cause and reviews the change. Its own agents only read:
  when one works, the line under the lane names it and its model (`Planner
  (gpt-5.4, reads only)`). It never edits your code.
- The second lane is your coding agent, by its own name (`opencode`,
  `claude-code`, `codex`) and model. Every edit and every command listed
  under it is that agent's work, not Contexer's.
- `chromium` is the browser that replays the checks. While it does, its lane
  names the browser as it reported itself and the check it is at, a bar
  counts the checks replayed, and each check below is marked as it ends,
  before the verdict. A line that stays says which browser replayed how many
  checks at which address (`Chromium 151.0.7922.34 (headless) replays 7
  checks at http://127.0.0.1:65459/`). With `--headed` the browser has a
  window and you can watch it.

Every clock is named for what it counts: `this step`, `this turn`, `this
call`, `this replay`, and `run` for the whole run. The mascot's face follows
the run: it watches while the agent works, its eyes are wide during a replay,
it sleeps when the model has sent nothing for three minutes, and it shows how
the last verdict went. None of it is drawn in a log, a pipe or with `--plain`.

In a terminal of at least 84 columns and 24 rows, with 256 colours or more,
the lanes give way to an owl that acts out the run. It reads, searches, writes
and runs commands as the coding agent does, and flies from check to check while
the browser replays them:

- The wire under it has a mark for each check: `✓` proven, `✗` failed, `?` could
  not be tried, `●` under replay, `○` still to come. Checks that do not fit are
  counted at the ends.
- The bold line says what happens now, the one under it who does it.
- Beside the owl is what failed in the last verdict, with what the browser saw,
  and what the agent did last.
- It nods off after 30 seconds with nothing from the model and sleeps after three
  minutes.

When the checks are ready to approve, the owl holds up a sign and the arrow keys
go through the checks, each with its steps. Type `y` and press Enter to approve,
or `n`, `e` or a sentence, as at the prompt of a smaller terminal. No key
approves by itself, and neither does pasted text: a paste waits in the line until
you press Enter. The terminal's tab says how far the run is and when it waits for
you.

To hold it still, set `CONTEXER_NO_MOTION=1`: the words stay the same.

The pictures below are from real runs with Claude Code and were made before
the lanes and the mascot were added: the block in the first two looks as it
did then, and the lines that stay are unchanged.

<img src="img/run-live.svg" alt="contexer run while the agent works: seven checks waiting, the agent editing app.js, 28 seconds in" width="760">

On a repair, the check that failed is at the top with what the browser saw:

<img src="img/run-live-repair.svg" alt="contexer run repairing: one check failed with got 2 left, six proven" width="760">

What stays in the terminal, in a CI log and in a pasted issue is one line
per attempt, one for what the agent did, and one for the verdict. This is
the whole output of that run with Claude Code (one attempt, 46 seconds,
$0.23), with the note the review left:

<img src="img/run-pass.svg" alt="the whole output of a contexer run that passed at the first attempt" width="760">

When a check fails, it is named under the verdict with what was expected
and what was there, and the next attempt follows. (The bundled todo example;
a scripted agent stands in for the coding agent, which is why its turns
take no time.)

<img src="img/run-repair.svg" alt="a contexer run where one check fails, the agent repairs it, and the second attempt passes" width="760">

While the coding agent works, the lines under its lane show what it is
doing, from the agent's own events: its counts so far (tool calls and files
changed), its tokens when the agent reports them, its last tool calls with
the one it is at marked (`› Run npm test`), and the last thing it said in
quotes. When it has sent nothing for half a minute the block says so
(`no answer from <model> for 2m 10s`), as a warning after three minutes.
When the turn ends two lines stay: `1 file changed · 5 tool calls · 1m 16s ·
$1.06`, and under it the turn's tokens.

The tokens are said by what they are paid as, on a line of their own:

```
      56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls
```

`in` is what was sent to the model fresh and is paid in full. `more from
cache` is input the provider read from its cache: it is beside what went in,
not part of it, and costs a fraction where the provider has a cached rate.
`out` is what the model wrote, its reasoning included. `model calls` is how
many requests the turn made; every one of them sends the agent's whole
context again, which is why a turn of 6 calls reads so much from the cache.
Added up, the turn above is 165.6k tokens, the one figure a run showed
before, for 56.5k sent fresh and 1.0k written. A part the agent does not
report is left out, never shown as 0: Codex does not say its model calls, and
an agent that says one figure is shown as `12.4k tokens` beside the counts,
as before. The summary of a run has the same line for all its coding turns
(`Coding agent`), `contexer runs show <run>` has it for each attempt, and
`contexer runs --stats` adds it up over the project's runs, in whole numbers.

When a run did not succeed and its reason is longer than 500 characters, the
terminal shows it in short: the outcome in a sentence, then a line per thing
to look at. `In doubt` says each cause once, with its checks by their titles
(five at most, the rest are counted), `Earlier` counts the checks of earlier
contracts that fail, `Files` the changed files no commit holds, and `Next` is
what to do. The `Report` line then says that the whole reason is there; it is
in `run.json`, the `--json` end event, the commit message and the pull request
too. A short reason, every success, a run that was stopped and one that
replayed no check are printed as they are.

The summary also says where the time went, on its `Time` line, and
`contexer runs show <run>` says it again: `baseline 1m 35s · coding turns
4m 00s · replays 19m 10s · review 31s · the rest 8m 43s`. The baseline is
the replay of your earlier contracts before the first turn; the rest is
waiting for your approval, the app starting and Contexer's own agents.
When the checks waited for the app's rate limit, the line says how much of
a phase that was (`replays 4m 49s, of which 2m 18s waiting for the app's
rate limit`), the line under it names the `[checks] pause` that would space
the checks from the start, and the report says the same
([An app that limits requests](#an-app-that-limits-requests)). A
second run on a commit whose files have not changed does not replay the
earlier checks that passed there, and says so ("2 earlier checks passed on
this commit ... not replayed before the first turn"); checks that were
failing are replayed every time. Set `CONTEXER_NO_BASELINE_CACHE=1` to
replay them all, for instance after changing a local database that git
ignores.
`contexer runs row <run>` prints one run as a row (checks proven, attempts,
and for the coding agent and each of Contexer's agents the model calls,
input, cached input, output and the largest single call; `run.json` keeps
that call as `attempts[].agent.largest_call`), and `contexer runs compare
before.jsonl after.jsonl` sets two files of such rows side by side. It exits
1 when a case proved fewer checks after than before: fewer tokens for less
proof is not a saving (`bench/README.md`, "A row per run").
(The picture further up was drawn before this: it still has the one figure.)

`--verbose` keeps every tool call of the agent in the output. `--json`
prints the run as one event per line instead, for CI and other tools.
`--plain` prints the lines without colour, redrawing or symbols, for a log or
a screen reader; it has no block, so each tool call, what the agent said and
each `no answer` line is a line of its own. There a tool call carries its
agent's name (`opencode > Edit src/app.js`), and a step of Contexer's own
agents says so (`Contexer's Planner (gpt-5.4, reads only): Reading the
project to plan the work`).

Each run also writes a self-contained `report.html`. It contains:

- the verdict, and the reasons for it, up front;
- expected vs actual for every refuted check;
- the screenshot each check was judged on;
- Playwright traces for failures;
- for `contexer run`, every attempt the agent made and the final diff.

The first line of a run whose checks passed says what to do with it:

| First line | What it means |
| --- | --- |
| `Succeeded · Every check proven in the browser.` | Nothing was found that you have to read first |
| `Checks passed for a model's reading of the goal: ...` | Your goal can also mean more than was built and checked, and nobody was asked; what, is under it. The pull request is a draft |
| `Checks passed · read 2 things before merging: ...` | A high note of the review, a part of your goal that is not done, a text of your app that is gone, or a page the change broke; the first two are named, all are under it |
| `Checks passed; the review disputes: «...»` | A model read the change and says it does not do that sentence of your goal |

In all four the run succeeded, and the exit code is 0. "A model's reading" in
front of a note means that the sentence is a model's; the report says whether a
program ran a test for it. A note without it is what a program saw: a project
command that fails, for example, or a text of your app that a repair turn removed
after a failure that named it, when it is nowhere in the source any more, your
goal does not name it and no check you approved expects it to be gone (a button
renamed so that a check passes). A model's medium note stays in the `Review` row
and does not change the first line. `--no-review` turns the review off, and with it
these notes. "A page is broken" stands there when the change left a page wider than a
phone, a text too pale to read or a control that is covered, for example, and it is still
so at the end of the run; also with `--no-review`. A page that is gone, or that nobody
could measure before the change, is only in the rows under it. `contexer runs` and `contexer runs show <run>` say the same first line.

A `Covers` row says for which reading of your goal the checks are, when you chose
it or approved the checks with it. An `Assumed` row writes out what was taken
without asking when it was a choice between two readings, and counts the rest.

## A lean coding turn

A coding agent sends the descriptions of all its tools with every model
call of a turn. Measured on OpenCode 1.4.3, one request before any work was
25,002 input tokens; about 18,500 of them described a list of installed
skills, a browser MCP server from the person's own configuration, a to-do
list, sub-agents and web fetching. A turn Contexer drives uses none of
these: Contexer writes the prompt, proves the result in its own browser and
decides the repairs. With those off, the same request was about 6,500.

```bash
contexer run "..." --lean        # this run
```

```toml
[agent]
lean = true            # every run of this project; --no-lean turns it off for one
keep_mcp = ["docs"]    # MCP servers a lean turn keeps, by name
```

**It is off unless you ask for it.** It becomes the default only once a
measurement on a fixed sample shows the same checks proven with it.

For the run only, and without changing any file of yours:

| Agent | What a lean run turns off | How |
| --- | --- | --- |
| OpenCode | Every MCP server that is on, except those in `keep_mcp`; the tools `skill`, `task`, `todowrite`, `webfetch` | `mcp.<name>.enabled = false` and `tools.<name> = false` in the configuration Contexer starts its server with. The servers' names are read from `opencode debug config`, which calls no model (a few seconds, once, before the run starts) |
| Claude Code | Every MCP server; skills and slash commands; the tools `Skill`, `Agent`, `TodoWrite`, `TaskCreate`, `TaskGet`, `TaskList`, `TaskUpdate`, `WebFetch` | `--strict-mcp-config`, `--disable-slash-commands`, and the tools added to `--disallowedTools` |
| Codex | Nothing | Not built yet: the run says so, and runs as before |

The header of the run has a `Lean` row with what was turned off, by name
(`off for this run: MCP server playwright · tools skill, task, todowrite,
webfetch`), and the `run-start` event of `--json` carries the same as
`lean` (`null` when the run is not lean). Only names are read and shown:
no value of your configuration is printed, logged or kept.

What to know:

- The set is decided once, before the first turn, and stays the same until
  the run ends. A set that changed inside a session would change the start
  of every later request, and the provider's cache would be lost. A resumed
  run (`--resume`) keeps what it was started with: `--lean` and `--no-lean`
  are not applied to it, and a line says so.
- The rules that protect `.contexer/` and your secret files are the same
  with it and without.
- If the model asks for a tool that was turned off, the agent tells it the
  tool is not there and the turn goes on. With OpenCode the run notes it
  (`OpenCode's model asked for skill, which this lean run turned off`).
- Claude Code turns MCP servers off all at once or not at all. With
  `keep_mcp` set, a lean Claude Code turn keeps every server and the header
  says so.
- An OpenCode server you started yourself (`OPENCODE_SERVER_URL`) read its
  configuration when it started: nothing is turned off there, and the
  header says so. The same when `opencode debug config` does not answer:
  the tools are turned off, the servers stay on.
- A rule of your own in OpenCode's `permission` for one of the four tools
  (or for `*`) can win over `tools.<name> = false`.

## Bring your own key

`contexer setup` asks for a provider, your key and a model, then tests the
model with one real request. A key the provider accepts is saved at once;
the model and the rest are saved only once the model answers. Supported
providers: OpenRouter (including free models), Anthropic, OpenAI, Azure AI
Foundry, Google Gemini, Groq, DeepSeek, Mistral, Together AI, xAI,
Fireworks, Cerebras, NVIDIA, a local Ollama, your OpenCode or Claude Code
login with no second key (`--provider opencode`, `--provider claude-code`),
or any OpenAI-compatible endpoint (`--provider custom --base-url ...`).

With `--provider opencode` Contexer runs on any model your OpenCode is signed
in to, named as OpenCode names it, and OpenCode codes with the same one unless
you give it another with `--agent-model`:

```bash
contexer models --provider opencode       # what it is signed in to
contexer setup --provider opencode --model anthropic/claude-sonnet-5-5
```

The first call of a command waits for OpenCode to start, which can take half a
minute. In GitHub Actions use a provider with a key: the Actions do not sign
OpenCode or Claude Code in for Contexer's own calls.

When you change from `--provider azure` to `--provider opencode`, the address
of your Azure resource stays saved (`azure_endpoint`), so that OpenCode can
still be given a deployment there as `azure/<deployment>`.

```bash
contexer models --providers               # the providers, and which keys you already have
contexer models --provider openrouter --free --search coder
contexer setup --provider groq --model <id> --agent opencode   # or run it with no flags and answer
contexer setup --show                     # what is saved (keys masked)
```

Settings and keys are saved per user in `~/.contexer/`, never in a project.
Exported variables, a `.env` and a project's `contexer.toml` still take
precedence. The coding agent inherits the same key: Claude Code for
Anthropic, Codex for OpenAI, and OpenCode for every other provider.

A value in `.env` may refer to another name: `URL=http://${HOST}:${PORT}`, or
`${PORT:-3000}` with a default. It is filled in from the lines above it, then
from your exported variables. Two kinds of name are left out, and the command
says which:

- One that refers to a key or a token of Contexer's or the coding agent's
  (`GITHUB_TOKEN`, any `*_API_KEY`, what `contexer setup` saved).
- One that Contexer reads for itself, such as `OPENAI_API_KEY` or
  `OPENAI_BASE_URL`, and that refers to a variable outside the file. Write the
  value in `.env`, or export the name itself.

This is about what Contexer takes for itself. An app that reads `.env` finds
every name there, as it does without Contexer.

### Your app reads its environment files itself

Contexer gives your app the variables you exported and what `[app] env` sets,
and nothing of `.env`. The same goes for `[[app.services]]`, the install, the
reset and the `[app.data]` commands. So each of them works on the server and the
database it uses when you start it: Next.js, Vite and dotenv read the files, and
`.env.local` or `.env.test` counts as it does without Contexer.

If your app reads no such file, for example a plain `node server.js` that you
start with `.env` loaded by your editor, write:

```toml
[app]
pass_env = true
```

Then the app, its services, the install and the reset get the values of `.env`
as variables. In nearly every reader a variable wins over a file, so do not use
it beside a `.env.local`; the start says for which names `.env` now wins. When
the app or the reset fails, or a check fails, and what was printed names a
variable of `.env`, the message names it. An app that starts, shows nothing and
prints no name is not noticed: think of this setting then.

The project's own test, lint and type commands never get anything of `.env`,
also with `pass_env`: a test suite that falls back to a local database would
otherwise work on the one named there.

The coding agent gets from `.env` only the key of the provider its model is from
(the `AWS_` names for Bedrock), and what OpenCode's configuration refers to as
`{env:NAME}`. A key of your app, such as `STRIPE_API_KEY`, stays out: `npm test`
typed by the agent would otherwise use it before the one in `.env.local`. If your
agent needs a key it does not get, for an MCP server for example, export it.

`[auth]` finds a name in your exported variables, in `.env` and in the files
beside it (`.env.local` and others); see "Apps behind a login" for which one counts.

Up to 0.11.1 every process Contexer started was given all of `.env`.

An address in `.env` (`OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL`,
`CONTEXER_LLM_BASE_URL`) is taken only together with its key in the same file,
and only when you have exported or saved no other credential that would be
sent there, such as `ANTHROPIC_AUTH_TOKEN`. The command says when it did not
take one. A local server that needs no key still needs a value there
(`OLLAMA_API_KEY=local`), or export the address.

Contexer calls such an address itself and does not give it to the coding
agent. If the agent must use a gateway too, export its address
(`ANTHROPIC_BASE_URL` for Claude Code, `OPENAI_BASE_URL` for Codex). An Azure
endpoint in `.env` still works with OpenCode. `contexer setup` asks before it
uses an endpoint from a project's `.env`; in a script, pass `--base-url`.

See it catch a real bug in about ten seconds, with no API key and no agent:

```bash
contexer demo          # a todo app with a bug an AI left in, proven against its contract
contexer demo --fix    # then the repair loop, driven by a clearly labelled simulated agent; it removes the bug
```

In your app's directory:

```bash
contexer init --ci     # detect how the app starts; add the GitHub merge-gate workflow

# 1. Describe what must be true. Contexer starts your app (static, Vite or Next.js),
#    compiles the goal into checks grounded in the live UI, and tries each check on the
#    app as it is: which already pass, which fail, which can't run yet.
#    Uses the model from `contexer setup` (or any provider key in the environment). With none it
#    stops and saves nothing: write the checks yourself then, as shown below.
#    When a step names something the page does not have (a placeholder that is not there),
#    the model gets one more turn with that line and what the page has instead; the draft
#    with fewer steps that could not run is kept, and one line says so ("Redrafted once: ...").
#    "Drafted from: /, /reports" above the checks names the pages it read: the first page,
#    pages the goal names by path, and pages behind a link whose name is in the goal.
#    "/profile (the app sent the browser to /onboarding)" names both pages of a redirect.
#    When the checks could not be tried, a line says so and why ("The checks were not tried ...").
contexer contract draft "Users can add a task and complete it, and the count updates"

# 2. Read the checklist and lock it in. Commit .contexer/contracts/.
#    A `flag:` line under a check means code found it may pass whatever the app does
#    (it only reads back what it typed, say), or that one expectation does: an attribute
#    no page has yet that just says "true" or "sorted". Or that it cannot pass or run: an
#    order read from one item's text, a step on a placeholder no page the draft read has.
#    Or that an empty page passes it: it says what is gone, and not what must still be there.
#    It is still yours to approve or edit. Not approved is a contract in which no check tests
#    the goal, only that the page loads, when the model could not be reached for example.
contexer contract show <id>
contexer contract approve <id>

# 3. Prove it, with no LLM involved.
contexer verify --contract <id>

# 4. Or let a coding agent build or fix it until every check is proven.
contexer run --contract <id> --agent claude-code
```

`--contract` is needed: what stands alone after `verify` or `run` is a goal.
When it is exactly the id of a contract of the project, both stop with exit
code 2 and print the command with `--contract`; nothing is drafted.

Or do it all in one step:
`contexer run "Users can add a task and complete it, and the count updates"`.
Contexer shows the checklist and asks you to approve it before any code
changes: `y` approves, `n` does not, `e` opens the checks in your editor, and a
sentence says what to change. Without a terminal (a pipe, CI) nothing is
approved; `--yes` approves without a reading and records that.

`--yes` does not approve two checks that no correct app can pass both, for
example two that expect the opposite after the same steps. The run then stops before the
coding agent starts, with exit code 2: it names the checks and says why, and
keeps them as a draft. Edit the file, then `contexer contract approve <id>` and
`contexer run --contract <id>`. Only two checks about something the steps
themselves made stop it, such as the item with the name they typed. A rule can
be wrong all the same, for example about an item that is taken back when the
server refuses it: `--yes --approve-anyway` approves them as they are. Any other
`flag:` line does not stop `--yes`. A `--contract` run without `--yes` goes on
when only an earlier `--yes` had approved such checks, and says so before the
coding agent starts. A run that does not succeed names the flagged checks it was
approved with and did not prove.

When your goal can be read two ways and the checks would cover only the
smaller one, Contexer asks before it shows them: "Which values can be edited:
all five, or only the amount?" Type `1`, `2` or your own words. `1` or Enter takes
the smaller reading as your choice; any other answer has the checks drafted
again. The checks then show it beside them ("covers: ...", "does not cover:
..."), and approving them approves that. So do `contexer contract approve` and
the comment on an issue. When a draft says that your correction settled it, that is
a model's word, and it stands beside the checks in the same way until you approve. A
later draft that puts a reading in other words does not replace it: you then see both.

With `--yes` or without a terminal nobody is asked. When every check passes, the
first line is then "Checks passed for a model's reading of the goal: ..." and not
"Succeeded", with what the goal can also mean under it, and a pull request is
opened as a draft. That holds for every later run of the contract until a person
approves it with `contexer contract approve <id>`, or says yes to the checks at
`contexer run --resume <run> --pr`. Until then `contexer verify`, `contexer_verify`
and the stop hook say it in one line when the checks pass. The report, the pull request
and the last `--json` event (`narrowed`; `approved_readings` once approved) say
the same; the exit code stays 0. A contract with such a reading has the key
`narrowed`: a merge gate pinned to a version before it refuses that contract, so
move the pin first.

Under the checks you may also read "On the page, and in no check", for example
`The form "Quick add loan" on the page also has a date field without a name. No
check uses it.` The checks use most fields of that form and not this one. If the
goal means it, add a check or say so in the goal. If not, approve: it is a note,
it changes no result, and the pull request says it too. The contract then has the
key `unused_fields`, and the line above about a pinned merge gate holds for it.

The coding agent is told the same line. When every check has passed, Contexer opens
the new form and compares it with that one, and the result then says, for example,
`A program opened "Edit Car loan" and saw no field for "Monthly payment". The form
"Quick add loan" has it. Look there yourself: it may be missing, or come later or after
a click.` Whether the goal means it is yours to say: the run still ends
as succeeded, and no coding turn is spent on it. The first line stays when Contexer
cannot tell, for example when the form has a choice, a tab or a button that may show
more fields.

### Write the checks yourself

No model is needed for that: a contract is a JSON file, and approving and
replaying one calls no model. This one is for the app that `contexer demo`
makes. Save it in the `contexer-demo` folder as
`.contexer/contracts/add-a-task.json`:

```json
{
  "id": "add-a-task",
  "goal": "Users can add a task",
  "criteria": [
    {
      "id": "shows-in-list",
      "description": "An added task shows in the list",
      "check": {
        "steps": [
          { "action": "fill", "target": { "placeholder": "What needs doing?" }, "value": "Buy milk" },
          { "action": "click", "target": { "role": "button", "name": "Add" } }
        ],
        "expect": [
          { "kind": "visible", "target": { "role": "listitem", "name": "Buy milk" } }
        ]
      }
    },
    {
      "id": "is-counted",
      "description": "An added task is counted as left to do",
      "check": {
        "steps": [
          { "action": "fill", "target": { "placeholder": "What needs doing?" }, "value": "Buy milk" },
          { "action": "press", "target": { "placeholder": "What needs doing?" }, "value": "Enter" }
        ],
        "expect": [
          { "kind": "text", "target": { "test_id": "remaining-count" }, "equals": "1 left" }
        ]
      }
    }
  ]
}
```

Then, in that folder:

```bash
contexer contract approve add-a-task     # you approve what you wrote; an edit takes the approval back
contexer verify --contract add-a-task
```

It ends with `PASS: 2 verified, 0 refuted, 0 unverified`. Change `1 left` to
`2 left`, approve it again, and the second check fails with what the page
showed. A check that cannot fail proves nothing, so try that with your own.
In your own app's folder, make `.contexer/contracts/` if it is not there yet.

Each check starts on the app's first page in a fresh browser; the step
`{ "action": "goto", "value": "/tasks" }` opens another one. Name what a person
sees: a role with its name, a label, a placeholder or a text, and a `test_id`
where there is none of these.
Every step, expectation and key is listed in
[the check language](architecture.md#5-the-check-language).

Three rules keep a slip of the hand from becoming a check that tests nothing:

- Its `"id"` is its file name. A copy of `todo-basics.json` named
  `heading.json` is refused until it says `"id": "heading"`.
- A key Contexer does not read is an error that names the key and the one
  you probably meant (`"chek"` for `"check"`), not a key that is skipped.
- A contract with no criteria cannot be approved.

A file that cannot be read (cut off, in UTF-16, an unknown `action`) is one
sentence with the place in the file, in every command, and exit code 3.

### When an answer is cut off

A model writes at most so many tokens in one answer, and a deployment can set
that limit lower than the model's own. What the model had not finished
writing when it was cut off is not saved. With OpenCode, Contexer then asks
the same session to go on in smaller pieces, up to three times in a turn, as
long as a file was written or a command was run in between. When that does
not help, the turn ends and says so
(`was cut off at its output limit (4,096 tokens)`).

Choose another model with `--model`, or give this one a higher limit in your
`opencode.json`. OpenCode asks for at most 32,000 tokens an answer unless
told otherwise, and wants both numbers of a model's `limit`.

On Azure, a DeepSeek deployment stopped at 4,096 tokens through the Responses
API, whatever limit was asked for (seen 2026-12-25), and did not through the
chat API. Contexer tells OpenCode to use the chat API for a deployment whose
name begins with `deepseek`. For another deployment with the same trouble,
give it a provider of its own in `opencode.json` and name that:
`--model azurechat/<deployment>`.

```json
{
  "provider": {
    "azurechat": {
      "npm": "@ai-sdk/openai-compatible",
      "options": { "baseURL": "https://<resource>.services.ai.azure.com/openai/v1", "apiKey": "{env:AZURE_OPENAI_API_KEY}" },
      "models": { "<deployment>": { "limit": { "context": 128000, "output": 32000 } } }
    }
  }
}
```

## Hand it over as a pull request

```bash
contexer run "Users can clear completed tasks" --pr   # ends in a pull request with the evidence
contexer run --issue 42                               # the goal comes from issue #42; the PR closes it
```

With `--pr`, a run ends on a new branch `contexer/<contract>` with one commit,
pushed, and a pull request whose description lists every check with its
verdict, the regression replay, the attempts and the agent's cost. When every
check passed the pull request is ready for review; otherwise it is a draft
that says what still fails: its title starts with the count
(`[2 of 3 checks failing] Users can…`), and its description opens with one
sentence (the count, and which attempt was kept when there were several) with
what the run said folded under it. When none of the goal's own checks passed,
nothing is pushed with `--yes`, `--json` or no terminal: the commit stays on
the local branch `contexer/<contract>` and the note gives the `git push`
command. At a terminal Contexer asks once, and Enter means no.
`--draft-anyway` opens that draft without asking. A check that could not be
checked is not a pass, and the checks of earlier contracts do not count here.
The issue workflow opens its draft as before, because the issue is where the
result is reported. A pull request whose checks all passed is also a
draft while the review of the diff has a high-severity note: its Review table
lists each note with who found it. For a note a model wrote, the table shows
the line it quotes as Contexer found it in the file, and says whether a
program checked it. A high note of a model's whose own test ran and passed
is still listed, with "the test it wrote passed", and does not keep the pull
request a draft. When such a high note quotes a sentence of the goal and
nothing that ran answers it, the run is a disputed success: it still ends
with exit code 0, because only a check that ran is proof, but the first
line of the terminal summary and of the pull request is "Checks passed; the
review disputes: «the sentence»", and `run.json`, `result.json` and the
`--json` end event carry the sentence as `disputed`. For one such note in a
run, a model also drafts one browser check from it, built only from
elements the approved checks name, and Contexer replays it once on the
delivered code. If it passes, the note is listed as "answered by a check
that passed". If the browser refutes it, the coding agent gets the one
review repair; when no round is left, or the check is refuted again, the run
ends Needs human with exit code 2 and a draft pull request, and its last line
names the sentence, says that a model drafted the check and nobody approved
it, and shows the check. If it could not be run, nothing changes. The check
is kept in `review-check.json` in the run folder and never added to the
contract. `[review] prove_notes = false` turns the drafted check off.

The review also names faults no browser check sees, such as a payment that is
sent twice after a lost connection. A medium or high note of this kind is put
to the coding agent once, as a model's reading that may be wrong. It may change
the files the change already touched and up to two other source files that were
there, which the end of the run names. It may change no test, dependency or
configuration, no SQL about a table, and no other file that says what the
tables are. A table written in code of an ORM, in a file the change already
touched, is not recognised. Every check is replayed, and the turn is
undone when one fails or when a command of the project that passed before does
not pass after it. When a program's own finding is in the same turn, a broken
command or a fault seen in the browser is reported and undoes nothing, and an
edit of a protected file ends the run as tampered. The end of the run says what was changed after which note,
that the coding agent changed nothing, or that the turn was undone. It never
says "fixed", because no program confirmed the note. The note alone does not
change the exit code. The review after the turn can: if its own check shows in
the browser that something in the goal does not work, the run ends with exit
code 2 for a person to read. Where the same check passes on the code from
before the turn, the turn is undone instead and the pass stands. Where that
replay cannot be done, the run ends with exit code 2. `[review] repair_notes = false` turns it off.

An earlier check that was already failing before
the run does not count: it is listed in the pull request as not proven. So
is one that fails when the earlier checks could not be replayed before the
first turn ("Not judged"): nothing says whether this change broke it. And so
is one that passed before the run and fails now on the code as it was found
too, with the data as it is now. That does not say why. It may be rows the
checks stored that `[app] reset` does not clear. It may as well be this
change: a migration that renames or drops what an earlier page reads fails
that page on the old code too, and it is the likeliest way a real regression
ends up here. So the attempt that proved the goal is kept, and the run always
ends Needs human, with the check, what it saw on both codes and what to look
at, and the pull request is a draft with the check at the top. No number
settles it: a form that now stores two rows for one submit makes a count grow
on both codes as leftover rows do. To avoid the question, set `[app] reset` to
a command that puts the data back before each check.
A run asks once for a check: it stops the app, puts the files as they
were found into the project, starts the app, replays the check, and puts the
attempt's files back. If the run is killed in between, `contexer runs show
RUN` says so and names the `contexer restore` command that puts them back.
While the files are as that kill left them, a new `contexer run`, and
`--resume` of an older run, does not start (exit code 2): it would take the
old code for your project's own. The message names the ways on: put the files
back, resume that run, go on without its work, or delete its `asking.json` to
go on from the files as they are now. Once you have edited one
of the files that attempt changed, or put them back, the next run says so and
starts.
What you save in that time is not lost. A new file stays as you go on writing it,
and is no part of the run's change: it is in no diff and no pull request, so
commit it yourself if the change needs it. One you edited is as in the attempt
again, and the run names it: `contexer restore RUN --during-asked 1` brings back
those files alone, as they were saved then. If the run looks at that code again,
what you save has the number 2. It is the same after a kill, for all you save until
the files are put back.
The next run finds such a check failing before its first turn, and can succeed
beside it. Its pull request is a draft too, with the run that left the check
to a person, until a later run sees the check pass before its first turn, or
the check is removed. A run whose own change makes it pass opens an ordinary
one.
An app at `--url` cannot be asked, nor can one with a service that goes on when
its command has ended, as a container does. There such a check counts as broken
by the change. The
commit holds only the files the run changed
plus the approved contract, never other work in your checkout. A file that was
in the project and not in git before the run is your own work, and `git add`
takes all of it, not the lines the run changed. When the run changed such a
file, Contexer names it and asks once at a terminal whether to push it; with
`--yes`, `--json` or no terminal it does not push: the work is committed on
the local branch, and the note says how to go on (push the branch yourself, or
take the file out with the commands it gives; before the next run, commit the file or add
it to `.gitignore`). A file the coding agent created during the run is
committed as before. The checks are replayed in your working folder, not on a
clean checkout of the commit. When untracked files remain there that the
commit sits beside (in the folder of a committed file or below it, the
project's top folder left out) or names (a quoted path or a Python import on a
line the change adds), the note and the pull request name them, because the
branch may not build or pass without them. They also name a file that
`contexer.toml` points the checks at and that is not in git (a
`[checks.routes]` fixture, a file an `upload` step of `[auth]` sets): "The
checks need tests/fixtures/search.json, which is not in git". Nobody else can
replay the committed contract until it is committed. A file git ignores is
not named. Contexer checks
the checkout before it spends anything: a git repository with a commit, on a
branch, with no uncommitted changes to tracked files, and that branch on the
remote (the pull request targets it; if only your machine has it, the run is
refused with the command to push it). It uses `GITHUB_TOKEN` or
your `gh` login; without either it pushes the branch and prints the link that
opens the pull request. When the pull request cannot be opened (no token, or
GitHub refuses it), its title and description are kept in
`.contexer/runs/<run>/pull-request.md`: the first line is the title, the rest
is the description. If the repository was renamed on GitHub and your remote
still has the old name, the pull request is opened on the new name and
Contexer prints the `git remote set-url` command that updates the remote.

A push from your account starts your workflows on the branch, with the
repository's secrets. So a change under `.github/`, or to a contract other
than the approved one, is committed on the new branch and not pushed: read
it, then push it yourself. That holds for a commit the coding agent made
itself during the run too: Contexer reads everything the branch adds to the
commit you started from, and says when the agent committed. Changed files your CI runs (package scripts,
dependencies, lockfiles, build files, test configuration, local actions) are
named at the top of the pull request and in what Contexer prints.

Stopped a run with Ctrl+C? The agent is stopped at once, the project goes back
to the best attempt (or to how it was), and the unfinished work is kept:
`contexer restore <run> --stopped` brings it back, `--attempt N` any attempt,
and `--undo` reverses a restore. A local database (`*.db`, `*.sqlite`) is not put
back, unless your `.gitignore` takes it back in (`!seed.db`): when one was written
to since then, by a migration for instance, it is named, and undoing that is up to you.
A restore deletes and writes over only what a snapshot holds. When something else stands
where a file goes, a folder git ignores for instance, it stays and is named: move it away
and restore again. When a program has a file open and keeps it from being replaced, the other
files are put back and the command says so: close the program, run it with `--undo`, and
restore again.

Files that hold secrets (`.env`, `.npmrc`, a key) are in no snapshot. A run
copies them outside the project before its first coding turn. One the agent
deleted is put back. One that changed is left as it is, because the change may
be yours, and the run prints `contexer restore <run> --secrets`: it puts back
only those files, keeps what was there and prints the command that goes back.
Every other restore leaves them alone. No restore runs while a run or
`contexer runs prune` works in the project.

`contexer run --resume <run>` continues it. Everything that finished is kept:
the approved checks, every attempt with its snapshot and verdict, what was
spent. A coding turn that was cut off is continued too, not started from
nothing: the files it had written are put back in the project, and the agent
is told in the same session, in one sentence, that it was interrupted and
should finish. That holds for a closed terminal and a killed process as well
(after a kill the turn's files are still in the project, and stay). The run
says which it does:

```text
Continuing attempt 2's turn where it was cut off: in the agent's session ses_4f2a, with the 3 file(s) it had written.
```

The turn starts again from the last finished step instead, and a line says
why, when the agent's session is gone or the agent opens another one; when
you changed files after stopping (code cannot tell your edit from the
agent's, so your files are kept as `--before-resume` and the turn begins
clean); when you resume with another `--agent`; or when the unfinished work
had changed `contexer.toml` or another file that defines done. A turn that
had not got as far as a session has nothing to continue and starts again as
it always did. `--resume <run> --correct "..."` changes what done means, so
it restates the job and continues nothing.

A resume is refused when the checks, their approval or the files that define
done are not what the run left: the run folder is in your project, where the
agent's code can write, so Contexer also notes what you approved in
`~/.contexer/runs/` and compares the two. A run started by a Contexer older
than this check has no such note and is not resumed; start it again.
`--resume <run> --pr` shows the checks and asks you to approve them again
before anything runs; when only `--yes` had approved them, your yes is recorded
as your approval. That question takes only `y` or `n`, because the run was built
against these checks: to change them, use `--correct`. A plain `--resume <run>`
of a run whose checks were approved already does not ask again, also when only
`--yes` had approved them. A run that has finished is
not resumed: there is nothing to continue, and its `run.json` is not handed off
as a pull request.

Starting the goal again instead of resuming it uses the checks that were
approved: with `--yes` at once, at a terminal after showing them and asking
(Enter is a no). If you corrected the goal's intent since, the checks are
drafted again, and the new ones replace the old contract once approved. So they
are with `--yes` when only `--yes` had approved them and no correct app can pass
two of them, unless you add `--approve-anyway`.
A run of another goal leaves that contract out, because its checks have never
passed, and says so. `contexer contract remove ID` drops it. `contexer verify`
replays every approved contract, this one too, so remove or build it before
you commit it.

A run that was ended with its process (a closed terminal, a computer that
went off) wrote no outcome. `contexer runs` lists it as `stopped`, with the
`--resume` command, and one that is working now as `running`. The next
`contexer run` says so too, names the files that are not as the ended run
found them, your own changes since among them, and how to put them back.
That `contexer restore` undoes your changes too; its `--undo` brings them back.

`contexer runs show <run>` says where a stopped run would continue from,
before you resume it:

```text
› `contexer run --resume 20261209-101500-3fbd` continues attempt 2's coding turn where it was cut off: in the
  opencode session ses_4f2a, with the 3 files it had written (`contexer restore 20261209-101500-3fbd --stopped`
  is that work). If that session is gone, the turn starts again instead, and also if files were changed since
  the stop.
```

## Free, with only an OpenRouter key

With `OPENROUTER_API_KEY` in your environment or `.env`, and
[OpenCode](https://opencode.ai) installed, the whole loop runs on free models:

```bash
npm i -g opencode-ai@1
contexer run "Members can delete a project; the project count updates" --agent opencode
```

Contexer drafts the checks with OpenRouter, OpenCode builds the change with
`nvidia/nemotron-3-ultra-550b-a55b:free`, and Contexer proves the result in
Chromium. In the first live run (2026-10-26), on the signed-in members app,
this built "delete a project" in 101 s. The result passed all 5 new checks and
the 6 that already existed, with no repair round.

Free models are rate-limited: 50 requests a day without credits, and each
agent step is one request; a small change took about 15. Before drafting,
`contexer run` reads how many are left today and says so when they are about
to run out, instead of stopping halfway (`contexer doctor` shows the count
too). Expect a few runs a day, and pick another model with
`--model openrouter/<id>` if this one disappears.

## Apps behind a login

Tell Contexer how to sign in, with a test account, in `contexer.toml`:

```toml
[auth]
url = "/login"
steps = [
  { action = "fill", target = { label = "Email" }, value = "${CONTEXER_TEST_EMAIL}" },
  { action = "fill", target = { label = "Password" }, value = "${CONTEXER_TEST_PASSWORD}" },
  { action = "click", target = { role = "button", name = "Sign in" } },
]
expect = [{ kind = "url", contains = "/dashboard" }]
```

It signs in once per run and starts every check signed in; a check marked
`"login": false` runs as a signed-out visitor. `${NAME}` values come from the
environment (CI secrets), then from the project's `.env`, and a name that is in
neither from `.env.development.local`, `.env.local` or `.env.development`, in
this order (with Vite `.env.local` comes last). They are never written to contracts, and typed secrets and password
fields are masked in reports and in what the coding agent sees.

If `.env` and `.env.local` hold different accounts, the one of `.env` is typed.
An app in development goes by `.env.local`, so the sign-in can fail; the message
and `contexer doctor` then name both files. Export the values that the app uses.
Do the same with a password that holds `$`, `#`, a backtick or a backslash:
the app's own reader may understand it in another way.

What real projects ran into:

- **The app only lets people sign in from one address.** Many do: a list of
  trusted origins, an OAuth callback, a cookie set for one host. Contexer
  opens the app at `http://127.0.0.1` on a free port unless you say otherwise.
  Give it the address the app expects:

  ```toml
  [app]
  host = "localhost"   # or "127.0.0.1", the default
  port = 5173
  ```

  A sign-in that fails says where the app was opened and what the page said.
- **`expect` holds on the sign-in page too.** `hidden "Wrong password"`, or a
  heading that every page has, is true before anything was sent. Contexer then
  waits for the app's answer to the sign-in before it looks, 20 s at most. When
  the request that carries the password gets no answer, the sign-in failed. A
  tracker that hangs fails nothing, but when what it sends has the password's
  text in it (`test`) the sign-in can take 20 s longer. A refusal in words `expect` does not know
  still passes, and the checks run signed out. So the result, and the end of a
  run, says "The sign-in may not have worked" when all of `expect` held before
  the click that sends the password. Name something only a signed-in page has:
  its address, or a "Sign out" button. A later step does as well, when it acts on
  something that only the signed-in page has ("Skip the tour").
- **The sign-in fails before checks are drafted.** Checks drafted from the
  signed-out site name what its pages do not have, so nothing is drafted and
  no model is called. `contexer contract draft`, `contexer verify "GOAL"` and
  `contexer issue draft` stop with exit code 3 and `contexer run` with exit
  code 2, with the reason and where `sign-in.jpg` is. A `${NAME}` that is not
  set is named, and nothing is opened.

  When the goal is to build or repair the sign-in itself, its steps cannot
  work yet: take `[auth]` out of `contexer.toml`, draft and build, and put it
  back once the sign-in works. A goal about a sign-in page that works needs
  nothing of this.
- **The app answers a page with another one.** An account that has not finished
  onboarding, accepted the terms or paid is sent to that step from every page,
  and the checks would be about that step. A warning says so, `contexer run` asks
  a second time, and `contexer run --yes` and `contexer verify "GOAL"` end with
  exit code 2. The same goes when the steps of `[auth]` themselves end on such a
  step. Finish the step for the test account, for example in the command
  of `[app] reset`, and draft again; if the other page is the one you mean, name
  it in the goal. Any other redirect is only said, with a warning when a page the
  goal names was not seen, as one that is still to be built. That goes for a step
  with a name Contexer does not know too (`/kyc`, `/activate`), and nothing is
  said of a form shown under the address that was asked for or of a redirect made
  only in the query or the fragment. That a draft was made from such a step is not
  stored with its contract, so `contexer contract approve` does not say it again.
- **The page is behind a sign-in, and there is no `[auth]`.** When the app
  answers the page the goal is about with its sign-in page, `contexer contract
  draft`, `contexer verify "GOAL"` (exit code 3) and `contexer run` (exit code 2)
  stop before a model is called. They print an `[auth]` section for
  `contexer.toml`, made from the names of the fields on that page: add it, put
  the values of a test account in `.env`, and run the command again. An app may
  send every address it does not know to its sign-in, so a goal for a new public
  page can be stopped too: `--signed-out` drafts it for somebody who is not
  signed in. A goal about signing in is not stopped. Nor is one about
  registering or a forgotten password, in some wordings only: "Users can
  register", "Visitors can create an account", "register with an email and a
  password", "Add a forgot password link", "People can reset their password".
  Such words can also be about a record behind the sign-in, so a warning says
  that the checks were made from the sign-in page. For any other wording add
  `--signed-out`, or name the page (`/login`) in the goal. When the app sends the
  browser on only after the page was read, the draft is made, and `contract
  draft` says that every check ended on the sign-in page.
- **The first sign-in on a dev server is slow.** The first visit compiles each
  page and API route. When Contexer started the server, its first try gives
  the steps up to 60 s between them for their pages to load and show what the
  step is about, also behind a splash screen. Each `expect` has 20 s as
  always, and more, until those 60 s are over, while code or a slow answer is
  on its way. A page without the field is reported within seconds. A refused
  password takes about 20 s to report, and a sign-in that never answers, or a
  page that keeps a request open (long polling), can take over a minute.
  A page that never finishes loading (an endless stream) fails the sign-in
  after 60 s on a cold server.
- **When the sign-in fails after a coding turn.** `contexer run` signs in once
  before the first turn; if that fails the run ends there, with nothing built.
  When the same steps fail after a coding turn, the sign-in is tried again
  before anything else: at most 3 tries in all, 2 seconds apart, each later
  try after the page has gone quiet (no request under way, at most 10 s) and
  with 2.5 times as long for every step, because a dev server that just
  restarted is still compiling the page. A line says when a later try worked.
  If all 3 fail, what the change touched decides:
  - It touched no file that names the sign-in: the attempt reads `0 of 0
    checks proven · no check ran: Contexer could not sign in (3 tries): ...`,
    and the run ends needs human with "Could not be checked: Contexer could
    not sign in". No repair turn is sent: the coding agent is not asked to
    make your sign-in page fit Contexer's steps. The work of the attempt is
    kept and nothing in it is proven; look at `sign-in.jpg` in the attempt's
    folder and run again.
  - It touched such a file: a failure the coding agent is shown, with the
    files named. What the repair turn that follows changes, and is still in
    the hand-over, is a medium note in the review for you to read (it starts
    no further turn and holds no pull request).

  "Names the sign-in" is a rule on names, since Contexer has no map from a
  page to the files it loads. A changed file counts when its path, without
  case, hyphens and underscores, contains `signin`, `login`, `logon`, `auth`
  or `session`; when a folder or the file's name is a segment of `[auth] url`
  (`/members/enter`: `members` or `enter`); or when a line the change added
  or removed has a name your `[auth]` steps find an element by (a role name,
  text, label, placeholder or test id of 4 characters or more). The change is
  everything since the project as it was found. Its limits: a change that
  breaks sign-in from a file none of this names (a shared layout, a database
  helper) ends "could not be checked" where a repair could have fixed it; and
  a change that only mentions such a name elsewhere (an "Email" column) is
  shown a sign-in failure that may not be its own. `contexer verify` and
  `contexer replay` sign in once, as before.
- **Commit `contexer.toml`.** The contracts are in git; without the file next
  to them, a teammate or the CI gate replays signed-in checks signed out. The
  test account's email and password stay in `.env` or in CI secrets.
- **A check about the sign-in page itself needs `"login": false`.** With
  `[auth]`, a check starts signed in, and most apps send a signed-in browser
  away from their sign-in page. A failed check says when the app moved the
  browser before the check did anything, and which of the two this is.

## Checks that start from different data

`[app] reset` puts the app's data back before every check, so every check
starts from the same state. Use `[app.data]` when a page has a state the
default data never shows, such as the sentence an account with no records
gets:

```toml
[app]
reset = "npx wrangler d1 execute DB --local --file tests/contexer/seed.sql"   # the default, as before

[app.data]
no-reports = "npx wrangler d1 execute DB --local --file tests/contexer/empty.sql"
```

A check that says `"data": "no-reports"` starts from that command instead of
the reset; the checklist shows it as `data:   no-reports`. The agent that
drafts checks is shown the names and uses them where a behaviour needs another
state. A name the file does not define stops the replay with an error that
lists the names it does define. `{url}` and `{port}` are filled in, as for
`reset`. The command replaces the reset for that check, so it must also remove
what other checks stored.

`contexer contract draft` and `contexer verify "GOAL"` run `[app] reset` once
more before they read the page, so the checks expect the data every check
starts from and not what an earlier run left. When that fails, the draft says
so beside "Drafted from".

If a reset or a data command fails, its check is not run: it is unverified
(exit code 2), never refuted, and the result says why. `contexer run` runs
`[app] reset` once on the app as it is before the coding agent starts, and a
reset that fails ends the run there, with nothing spent on the coding agent.
The [developer guide](../README.md#apps-that-save-data-on-a-server) has more
on writing a reset. Without one, a check that fails and then passes may stay
failed ([Flaky checks](#flaky-checks)).

Without a reset, what a check adds also stays, and the next replay of it would
find its own items of last time. So where nothing puts the data back, each
replay names what it adds anew: drafted checks give such names a tag, as in
"q7k3v alpha", and a replay types and looks for "q7b8d alpha". The contract you
approved stays as it is and results speak of its names. What is in your app's data
has the other ones, as screenshots and traces show; `own_names` in `--json` has
those of the last replay. In a check you write yourself, use a tag of the same
shape: a small letter, a digit, a letter, a digit, a letter. A check is played as
it is written when it has no such tag or `data` of its own, when a stub has the
tag, when one check looks for an item that another one with the same tag typed, and
when a selector of it says a place, such as
`li:first-child`. There a second run can still fail on, or pass on, what the first
one left. The added items are never removed: only a reset does that.

One thing `contexer run` tries only with an `[app] reset`: once every check has
passed, it clears one number in the form your checks save, saves, and reads what
the app made of it. An app that turns an interest rate of 6% into 0% gets a note.
Some apps drop an item with an empty quantity, so without a reset that puts the
data back nothing is cleared, and you are not told how the app takes it. When the
reset fails after that, the result says so: run it by hand.

Another one that needs the reset: one check that types into a form and saves it is
replayed with a double click on its button. When the page sends the same form twice
and your server answers both with success, the check is replayed again with one click,
and what the page shows after each is compared. Where it differs, and a second replay
with one click shows that it does not change by itself, a payment or an order counted
twice: the coding agent is asked once to ignore the second press, and
one more replay says whether that worked. If not, it is a note to read: the run has
passed, with exit code 0. Where the page shows the same, as when a form only sets a
value, or cannot be compared, you get the note and no coding turn is spent. A form that
puts a new time or random number into each request, one that the browser sends by
itself, and one that saves to another host are not recognised.
`[review] double_click = false` turns it off.

## Flaky checks

A check that fails is run once more, in a fresh browser, after `[app] reset`
(or the check's `[app.data]` command) has put the data back. If it passes
the second time it is flaky, and what the first run saw is kept with it.
Whether a flaky check passes is `[gate] flaky` in `contexer.toml`:

```toml
[gate]
flaky = "pass"   # or "fail"
```

With nothing set, a flaky check counts as passed in `contexer run` and when
you run `verify` or `replay` yourself, and it does not pass `verify` or
`replay` in CI (`GITHUB_ACTIONS=true`, or `CI` set to anything but `0` or
`false`): the merge gate then ends FAIL with exit code 1, the check is
counted as refuted (`0 verified, 1 refuted (1 flaky)`), and the reason
names it, gives its first failure and says how to allow it. Before this
setting a flaky check passed the gate in CI too; write `flaky = "pass"` to
keep that. `flaky = "fail"` also holds in `contexer run`: it is asked once,
at the end, so a run whose checks all pass, one of them only on its second
replay, ends Failed checks (exit code 1) with the check named, and no
repair turn is spent on it. The MCP server and the stop hook always count
a flaky check as passed. Either way the check is named. Every replay of approved
checks does this: `verify`, `replay` and the CI gate, each attempt of
`contexer run`, the MCP server and the stop hook. A check is not run again
when its data could not be put back, or when it needs a sign-in and
`contexer.toml` has no `[auth]`.

One more case is not run again: when two or more checks of a contract fail,
every one of them because the page did not have its target, and it is the
same target (`button "Edit"` that the app does not have yet), each is
replayed once. Each ran in its own browser context and none found it, so a
second replay of each would only double the time. A check that fails any
other way, or a passing check that used the same target, puts every failure
back on two replays. A check that did not find its target is run again
after the contract's other checks have run once, not straight away. In an app
that keeps data on a server and has no `[app] reset`, it is run again at once,
before another check can save something, unless an earlier check missed the
same target. When your server still has not answered something the page asked,
that answer is waited for first, for at most 20 s in one check and 60 s in a
run: a route that a dev server compiles at its first request would only be
missed a second time. A check that missed its target both times is run a last
time after all the others, when none of them saved anything since.

So a right page that was slow once is flaky when no other check saved something
after it. When one did, the check stays failed, unless the wait for your server's
answer was enough. That wait does not help a page whose answer comes in pieces,
that asks again until its data is ready, or whose data is on another host. A pass
on what others saved proves nothing, so no last run is made. With `[app] reset`
it does not matter what others saved.

A pass on the second run does not count when other checks changed the data in
between. With no `[app] reset`, what one check saves is there for the next, and a
list page that crashes while nothing is stored passes once a row is there. Such a
check stays failed and says "passed when replayed on the data the other checks
left", and a line under it says to set `[app] reset`. This does not hold for a check of
a static site, of a project with a reset, or with `data` of its own: a pass on the
second run is flaky there. What counts as saving is the request: a POST,
PUT, PATCH or DELETE, to your server or to a hosted database, also one that only
reads, such as a search or a login. A GraphQL query does not count when its text
is in the request and holds no `mutation`; one that names a stored query does. A
page that gives no answer at the end of its check counts as one that saved, since
it may have. What a page sends over a socket or as a beacon
(`navigator.sendBeacon`), a GET that changes data, and a request answered by
`[checks.routes]` do not count: a page that crashes until another check has saved
in one of these ways can still pass as flaky. Two more limits: what the check
saved itself does not count, so a page that crashes until its own check has stored
something still passes as flaky; nor does what an earlier check sent and a slow
server stores only later. A reset shows all three.

Data that was left can also fail a right app, both times. So with no `[app] reset`
a failed check says what ran before it: "2 checks that ran earlier may have saved
something that is still in the app's data". That is what Contexer saw, not why the
check failed, and it changes no verdict. It is in the terminal, in `report.html`
and in the JSON (`left_data`). It is in no prompt and no answer that Contexer gives
your coding agent, which would have an excuse for a real fault; an agent that runs
`contexer verify` itself can read it. It is left out where the app did not open, its
server failed or limited the replay, a secret is not set, or the check has `data` of
its own, and where nothing had run before the check and it failed the same way again
after it had saved something itself. The end of the command says once what to do: set `[app] reset`.
In CI, where the data goes with the job, it does so only when a failed check says
that something may have been left.

A check can fail both times for different reasons: once because the page
shows the wrong thing, once because the app's server stalled and a click
timed out. The result is then the replay that got further, whichever came
first. One that carried out every step and looked at the expectations got
further than one that ended at a step, and step 3 is further than step 2. At
the same step, a control that was found and did nothing counts for more than
one that was not found, and then a replay whose server answered for more
than one whose server failed. The other failure is said beside it: "Its other
replay failed differently: ...", in the terminal, `report.html`, the
evidence in `--json` and the repair prompt. Both failed, so the check failed.
When the other replay failed in a way that may be the check's own fault, the
line says that only a person can judge it, and not what the page showed. Such a
replay is never the result when your app's server answered an error in the other
one: the error is repaired first.

A failed check also says what the app's own server did meanwhile, as method,
path and status, never the query: a 5xx, a request with no answer or one
answered too late for a click (`GET /api/expenses 503 after 20.9 s`), and
what the check sent it (`POST /api/loans 200`). A request that waits while
the same server answers others may be a long poll or a route that hangs. It is
said apart (`GET /api/loans not answered after 14 s, while the server answered
others (normal for a long poll)`) and does not count as the server failing.
`--json` has them for every check, in `server_trouble`, `writes` and
`unanswered`, at most five each. None of them fails a check by itself.

Before a step types, chooses or ticks something, the check waits until the page has
the answers it asked for, as a person would: many pages empty a field once an item is
saved, or fill a form once its values are there. It waits at most 10 seconds
for what the check's own steps save and 3 for anything else. An address that gave no
answer in two checks counts as polled and no longer costs that time. Two presses in a row, and two
steps in a row that set the same field, are not held back.

A check that opens a page again, or asks the server itself, first waits until the
app has the answer to what the steps before it saved, at most 10 seconds. If a
request still has none then, the evidence names it, also for a check that passed
(`left_unanswered` in `--json`): what your app made of it is not known.

That something is not shown is judged when the page is done: it waits for no
answer, and nothing on it changes any more. A page that still loads shows
nothing, which proves nothing. If a page is not done after 10 seconds, the
evidence of a check that passed says why (`not_done` in `--json`).

Where a flaky check is marked:

- **`result.json`, which `verify --json` and `replay --json` print:** the
  check's `check_result` has `"flaky": true` and `first_failure`, and its
  `evidence` ends with
  `(flaky: the first replay failed, the second passed. First: ...)`.
- **`contexer run`:** a run whose checks all pass, one of them flaky, still
  ends Succeeded with exit code 0, but its last line has a warning mark and
  ends with "... failed once and then passed on the same files (flaky), so it
  is proven less firmly than the rest". The same sentence is in `caveats` of
  the `--json` end event and under "Agent run" in `report.html`. A pull
  request from the run (`--pr`, or the issue workflow) is opened as a draft
  that names the check.
- **The MCP server:** `contexer_verify` adds `(flaky: ...)` to the check's
  line, and the progress notification for the check, sent to a client that
  asked for progress, says `passed on its second replay`.
- **`contexer verify` and `contexer replay`** (which the CI gate runs): the
  check's row has a `!` mark, the word `flaky` and its first failure, in the
  terminal and in `report.html`. Where a flaky check passes, the verdict
  stays PASS, with exit code 0, and the decision gives a caveat that names
  the check, so the job summary (under "Caveats") and the commit status say
  it too; `--json` lists the flaky checks in `decision.flaky` and the
  sentences in `decision.caveats`. Where it does not pass (CI with nothing
  set, or `flaky = "fail"`), the verdict is FAIL, `decision.flaky_fails` is
  true, the check is in `decision.flaky` and in `decision.reasons`, the job
  summary has it under "Why", and the commit status ends
  `1 flaky (contract/check)`.

`contexer run` finds two more kinds. Before a repair is asked for it replays
some failing checks once more, by themselves: the checks of earlier contracts
that failed in the attempt (not those that were already failing before the
run), and a check of the goal that failed while the app's server answered 5xx
or stalled. The dev server is restarted first when it answered 5xx or did not
answer, or when its log shows a server error since the checks began. What the
check shows then is its result, and what the coding agent is told first; the
old failure stays the result only if the new replay stopped at an earlier step,
met a failing server or was rate limited. An old failure that was replaced is
quoted beside the new one, because a page that crashes while nothing is stored
can fail in another way once a row is there. The server log is then the one of
the old failure, and not of the new. An old failure is not quoted when all that
went wrong was a stall: no answer, or one that came too late, also a late 502,
503 or 504. One of these at once is an answer the app gave, and is quoted. If a
check passes, every check is replayed once more in order: one that passes there
too is flaky and asks for no repair, and says "failed twice, then passed after a
restart of the app". One that fails by itself, or again with the others, is a
failure as before. And a check that failed in one attempt and passes in the
next, after a coding turn that changed no file, is flaky, not fixed. A turn
that changed `.env` or `node_modules` did change what the app runs, so that is
a fix. A local database is not a sign of one, since the app writes it by
itself: the check is flaky, and the reason names the database, in case the
turn ran a migration.

Such a pass counts only when no other check can have changed the data since the
check failed. Without `[app] reset` the check runs on what the other checks left,
and a page that crashes while nothing is stored would pass. When one of them
saved something, the check stays failed, says "passed when replayed on the data
the other checks left", and goes to a repair. Set `[app] reset` in
`contexer.toml`, or give the check `data`, whose command must also remove what
other checks stored. A static site keeps nothing on a server and needs no reset. When such a check passes in a later
attempt, or one whose failure gave way to another on that data, the row that
hid the failure may still be there, so the run says in its reason that the
pass may rest on it. It says nothing of a check you corrected or removed since.
The same holds for a check that passes after a turn that changed no file: when
other checks have saved something since it failed, it stays failed and is not
called flaky, also when your app answered the check with `429` in the attempts
between. If you corrected the check since, only a crash of the page (a server
error, or an exception in the browser) is still held against it. When nothing else still fails, the run ends there: the coding agent
found nothing to change, and the last line names the check and `[app] reset`. And
a run that succeeds after a repair says so when its checks began with
what the checks of earlier attempts had saved: only a reset can tell then
whether your app works with nothing stored.

An app that really answers 500 costs one restart and one replay of that check
for the same failure: when it fails the same way in the next attempt, on the
same requests, it is not replayed again. A path with a new id in it
(`/api/loans/58` after `/api/loans/57`) is another request, and is.

Each attempt is proven on an app that was started on its files. When files
changed since the app started, `contexer run` says "Restarting the app on
the changed files" and restarts the dev server once before it replays the
checks. That covers a coding turn, a repair the review asked for, going back
to an earlier attempt, a change to `.env`, `node_modules` or a local
database, and the time the run waited for your answer to a question. A
restart that fails at once (the process ended, the port is still held) is
tried once more; if that fails too, or the app does not answer within
`[app] ready_timeout`, the attempt ends as "App did not start". When the
reason is a port that is taken, the run ends there as "needs human" and leaves
the files in place, since no coding turn can free a port. It ends in the same
way when Chromium does not start, after a second try: no coding turn is spent on that. An app that
answered before and gives only server errors for 15 seconds after a restart
counts as running, so that the checks say what is wrong. 502, 503 and 504 mean
that it is still starting, and it is waited for. An app at `--url` is yours to
restart: use a server that reloads, or restart it before `contexer verify`.

An app that reads `.env` itself gets a changed value at the next restart. With
`[app] pass_env` it keeps the values from the start of the run: start the run
again after such a change.

When `package.json` or a lockfile changed, the app is stopped, the
dependencies are installed while the services still run (a `postinstall` may
need the database), and then the services and the app start again. An install
that fails at once is made once more with the services stopped too. If it
fails again, the status line says why and the app is started without it. What
was seen then may rest on packages that are missing or old, so the result
says it as well, on a pass too: a caveat of `contexer verify` and of the run,
a sentence in the answer of `contexer_verify` and of the stop hook, and a
warning of `contexer doctor --start`. The
next attempt that changes a file makes it again, once if it ends with the same
error, and so does a resume.

The first start of a command installs when `node_modules` is missing or
empty. In a workspace it also looks for the app's packages at the top, and installs
when the lockfile there or the app's `package.json` is newer than they are. An
install can write a lockfile inside the project, as bun does when it does not match
`package.json`. `npm ci` and pnpm fail then, and so, probably, do Yarn 2 and
later. A lockfile at the top of a workspace is put back as it was after each install.
A status line says so and names a copy of what it held, in `~/.contexer/installs`
(the last five that differ are kept). When the change adds a package, update that lockfile
yourself before you merge. Another file at the top that changed during the install,
such as `package.json`, is named and left as it is. The services start before that install. When one of them does not
start, because it runs from the packages, the others stay up, the install is
made beside them, and that service is started again; if the install fails, it
is made once more when all of them run. A database that itself runs from
`node_modules` is not there yet for a script of the first install. Ctrl+C
ends an install. One that did not finish is
made again at the next start, until one works or you install by hand;
Contexer notes that in `~/.contexer`, not in your project. When
`node_modules` is a link to another project's folder, a first start installs
nothing through it and says so.

The `[[app.services]]` are restarted with it. Data that a service holds only
in memory is lost each time, so put it back in `[app] reset`, or have the
service load it when it starts.

Some commands leave their service running when they are stopped:
`docker compose up db` ends, and the container keeps the port. The run then
goes on with that container, says so, and the result says that it may run code
from before the change. For a database that is what you want. For a worker
that runs your code it is not: start it with a command that ends what it
started. When the run is over it names what still runs and on which port.
Stop it before the next run (`docker compose stop db`), which is refused a
port that is taken when it starts. A service whose process cannot be ended is
named in the same way.

The review treats the project's own commands the same way: a command such as
`npm run test` that fails once and passes when it is run again is called
unstable, in the review and in the last line, and asks for no repair.

The same commands are run once before the first coding turn, on the project
as it was found. One that was failing then (a lint whose linter is not
installed) is said in the review as "failing before this change too" and
asks for no repair; one that passed then and fails after the change still
does. If the repair the review asks for is stopped at its time limit or
fails, its files are dropped and the attempt that passed is handed over.

## An app that limits requests

An app that limits requests per user can refuse the replay itself: many
signed-in checks in a row reach the limit, the API answers `429`, and a
front end that takes any refusal of its session request for "signed out"
shows the sign-in page. The check then fails on a page it never asked for,
and nothing in the change did that.

Contexer notes every `429` the app's own server (its host, on any port)
answers during a check, with the request's path and the `Retry-After` it
gave. A check that fails with one is not judged on that replay:

- It is replayed once more, alone, after the wait the app asked for: the
  `Retry-After`, or 2 seconds when there was none. The wait is the whole of
  what the app asked for, or none at all: one check waits at most
  `[checks] rate_limit_wait` (60 seconds unless you set it), and all the
  checks of one replay wait at most twice that together (120 seconds).
- If the app asks for longer than that, Contexer does not wait a shorter
  time and try again, because that replay would be limited too. The check
  is not replayed, and the result says so at once: `could not be checked:
  the app limited the replay's requests (429 on /auth/me): the app asked
  for a wait of 90 s, longer than Contexer waits for one check (60 s)`,
  with the setting to raise.
- A limit counts for the account or the address, not for one check. When a
  check is still limited after its replay, the next check is held for the
  wait the app then asked for, once, if the replay has that much left; its
  result says it was held and for how long. The checks after it run as
  usual.
- If it passes then, it passed. It is not called flaky; the result says it
  was replayed after a `429` and how long it waited.
- The checks that follow are not paced. A pause learned from the `429` was
  tried on a real app with a fixed window: the replays got slower and each
  still met a `429`, so the rule is in the code and off (issue 302). Set
  `[checks] pause` yourself to keep a replay under the limit from the start.
- If the app limits it again, the result is `could not be checked: the app
  limited the replay's requests (429 on /auth/me)`. That is unverified:
  `contexer verify` and `contexer replay` end as needs action (exit 2), not
  as a pass, since nothing was proven, and not as a failure of the code. In
  `contexer run` it is never a regression, costs no score, and no repair
  turn is sent for it; the coding agent, Triage and the Diagnoser are told
  the app limited the replay and are not shown the sign-in page it ended
  on. When that is all that is left, the run replays those checks once
  more on the same files, after the wait the app asked for when `rate_limit_wait` allows
  it, and says so. A check that passes in that replay is proven by
  it. One the app stops again leaves the run as needs human: the reason
  names only those checks, and says "It passed on attempt 1" when it did,
  which is a fact about that attempt's files and proves nothing of these.
- A check that could not be checked is not held against an attempt when
  the run chooses which one to keep; a check that failed is. A repair that
  fixes the failing check and has another check rate limited is kept, and
  the attempt with the known failure is not put back. With as many failed
  checks, the attempt with more checks proven is kept. On a tie of both,
  the attempt that met more of what the checks expect is kept, then the
  later one, unless it no longer passes a check the earlier one passed or
  it failed in exactly the same way: then the earlier one stays. A run
  that did not pass says which attempt's files it left ("attempt 2 of 3
  kept"), and the failures it quotes are that attempt's.
- A check that failed with no `429` gets the second replay every failed
  check gets, to tell flaky from failed. When the app answers that replay
  with `429`, or has ended the session by then, the replay is given what a
  stopped first replay is given, once: the wait the app asked for when it
  fits, or a new sign-in, and the check is replayed a third and last time.
  That replay decides as a second one does: a pass is flaky, a failure is
  failed. When the app stops that one too, or asks for a longer wait than
  is given, or no new sign-in is made, the check is what its first replay
  made it: failed (or "could not run", when a step found no target). It
  ran and failed once, so it is not "could not be checked" and not flaky. What it
  shows (the step, the near matches, the screenshot, the trace) is the
  first replay's, and it says: `It failed on its first replay and was seen
  once: the replay that tells flaky from failed could not be made, because
  the app limited the replay's requests (429 on /auth/me), also in the
  replay after a wait of 6 s.` In `contexer run` it is a failure like any
  other: the coding agent is shown it with that line and a repair turn is
  sent. One check is replayed at most three times and waits at most
  `rate_limit_wait` once, besides being held once for the check before it.
- If it fails again and the app did not answer `429`, it is an ordinary
  failure. A change that breaks sign-in (a `401`, a redirect to the sign-in
  page, no `429`) is a failure and a regression, as it always was, with one
  exception: a check of a replay signed in through `[auth]` that ends on the
  `[auth]` sign-in page ([A replay the app signs out](#a-replay-the-app-signs-out)).

To keep a replay under the limit, give it a pause between checks, or raise
the limit for the test account. For an app that asks for a long wait, let a
check wait longer:

```toml
[checks]
pause = 0.5            # seconds before each check after the first; 0 to 60, default 0
rate_limit_wait = 90   # seconds one check waits on the app's Retry-After; 0 to 300, default 60
```

`rate_limit_wait` is the most one check waits; one replay (all the checks
of one contract, replayed in one browser) waits at most twice it, so 120
seconds by default and 600 seconds at the most. `0` means no wait: a
limited check is said to be so at once. Nothing an app sends makes a replay
wait longer than that: a `Retry-After` that is not whole seconds or a date
within a day is read as none, and one above the setting is not waited for.

### A replay the app signs out

An app can also end the replay's session with no `429` in the check that
suffers it: the limit was reached in an earlier check, or the server ends a
session after so many requests. The check then runs on the sign-in page,
and looks as if it named a field that is not there.

Contexer knows the sign-in page by its address. A check that runs signed in
and fails while the browser is on the `[auth]` `url` (same site, same path;
the query is not compared) says `the replay was signed out: the browser was
on /login`. It names no "closest" elements, since those would be the
sign-in form's. Then:

- Contexer signs in again with the `[auth]` steps and replays that check
  once, alone. The checks after it start from the new sign-in.
- If it passes then, it passed, and is not called flaky. The result says
  its first replay was signed out.
- If it ends on the sign-in page again, the result is `could not be
  checked: the replay was signed out: the browser was on /login`. It is
  treated as a rate-limited check is: needs action (exit 2) in `contexer
  verify` and `contexer replay`; in `contexer run` never a regression, no
  repair turn for it, and a run where that is all that is left ends as needs
  human. When a draft is tried on the app, it is listed under "could not be
  checked" and is not sent back to the model to rename its targets.
- A new sign-in is made once for a check and at most twice in one replay,
  and never after one that failed: a sign-in that stopped working is not
  typed again, so a test account is not locked. A check left without one
  is "could not be checked" too. Nothing a sign-in types is shown anywhere.

What this rule does not see, and what it gets wrong:

- An app that shows its sign-in form at the address of the page it guards
  (no redirect), or under a fragment such as `/#/login`, is not recognised.
  Nor is one whose sign-in ends on the sign-in page's own path. Such a check
  fails as before.
- A check that is about sign-in is left alone: one with a `goto` to the
  sign-in page, one with a `url` expectation that names it, and one with
  `"login": false`. A check that clicks "Sign out" and then fails on the
  sign-in page, with no `url` expectation, is taken for signed out.
- A change that breaks how the session is kept, so that every signed-in
  page goes to the sign-in page while the sign-in itself still works, ends
  as "could not be checked" with no repair turn, where it used to be a
  failure and a regression. It is never a pass: the run ends as needs human
  and names the checks. A change that breaks the sign-in itself is reported
  as it was ([Apps behind a login](#apps-behind-a-login)).
- `contexer test` replays what its agents found with a runner of its own
  and does not have this rule yet.

## Check an app that already runs

`--url` points Contexer at an app you run, here or anywhere. The checks click,
type and submit there for real. Checks nobody has approved as they are now need
`--allow-remote`, unless the address is on this machine or a private network.
That is decided by the name or number in the address; nothing is looked up:

| Counts as local | Examples |
| --- | --- |
| This machine | `localhost`, `localhost.`, `*.localhost`, `127.0.0.1`, `127.1`, `[::1]` |
| A private address | `10.0.0.5`, `192.168.1.20`, `169.254.0.0/16`, `100.64.0.0/10` (shared address space, which Tailscale uses) |
| A name for private use | `*.test`, `*.local`, `*.internal`, `*.lan` |
| A name of one word | `http://web:3000`, as Docker Compose names a service |

Any other address counts as live, also when its name leads to a private
address. An address with a backslash is refused with or without the flag: a
browser reads the backslash as a slash, so it can open another site than the
one the address seems to name.

| Command, on a live address | Without `--allow-remote` |
| --- | --- |
| `test`, `verify "GOAL"`, `contract draft`, `run "GOAL"` with no crew model | Refused |
| `run --yes`, unless it runs an approved contract | Refused: nobody read the checks |
| `verify` or `replay` with a contract that is a draft or changed since its approval | Refused, naming the contract; nothing is opened |
| `verify` or `replay` with approved contracts; `run` whose checks you approve when asked | Goes on, and says that the checks act for real |

A contract that an earlier `--yes` approved counts as approved for `verify` and
`replay`, because committed contracts are what gates a preview address.

A run's review may have one check drafted from a note (`[review] prove_notes`)
and replay it once, before anyone has read it. It runs on the address the run
was given, which you allowed by approving that run's checks or with
`--allow-remote`, and it may name only elements, pages, texts and starting data
that the approved checks name. Set `prove_notes = false` to leave it out.

### When your app uses a live server

An app Contexer starts on your computer can still work on a server elsewhere.
Often its code falls back to the hosted one when a variable is not set:

```ts
const API = process.env.API_URL || "https://api.acme.dev"
```

A run would then add, change and delete data there with every replay, and
nothing in the browser shows it. `contexer init` and `contexer doctor` name
such a variable, the host and the file. They also name an address outside your
computer in an environment file the app loads or in an exported variable: a
database always (a host in `DB_HOST` too), a web address when your code names
its variable. When `start`, or the script it runs, builds the app or is
`next start`, the files are those of production (`.env.production`). In a
monorepo each app has to set what the shared code in `packages/` uses, or the
app that `start` names. Two addresses count without a
variable: a Supabase project in the code, and the target of a proxy in
`vite.config`. With an `[app] reset` they name a database of
`.env` also when `.env.local` has another, because some tools read `.env` alone.

`run`, `verify`, `replay`, `test` and `contract draft` say the same before the
app is started, and ask whether to go on. With `--yes`, `--json` or no
terminal it is a warning, and it stands in the report. With `--url` you started
the app, so nothing is asked. A replay that a coding agent asks for (the stop
hook, the MCP server) asks nobody either: its answer and its report say it.
`contexer look` only opens pages, so it says it and does not ask. `contexer issue
draft` says it on the issue.

Three ways to settle it:

- set the variable to a server on your computer, for example in `.env.local`;
- set it in `[app] env`, which counts as meant whatever it names;
- when the host is meant, such as a staging server, name it:

```toml
[app]
allow_hosts = ["staging.acme.dev", "*.preview.acme.dev"]   # the second: every host below it
```

What it does not see: a fallback that is reached through another file or an
`if`, any other address in the code that no variable can change, a binding of a
Cloudflare Worker, a service named by an id and not by an address (a
Firebase project), the files of a mode of your own (`vite --mode staging`), and
an API that your code calls under the name of the app's own address
(`APP_URL`). An address under a name such as `DOCS_URL` or `CDN_URL`, the
app's own (`APP_URL`, `NEXTAUTH_URL`, `CORS_ORIGIN`), and one that everybody
shares (`api.stripe.com`, `api.openai.com`) give no message. No value is shown, only the host. A host
that stands only in an environment file is not in the report, which can go into
a pull request.

## Ask the API as a visitor

```bash
contexer verify --all --probe
```

A check on one signed-in account cannot see an API that answers anyone.
With `--probe`, after the checks, Contexer records what the signed-in pages
read from the app's own API, and asks for each read again with no session.
A read that gives a visitor the signed-in account's data is listed under
**Access**, with the request, and saved as `access.json` in the run folder.

It needs `[auth]`, uses no model, sends only `GET` requests to the app's own
address, and is advice: the verdict and the exit code do not change, because
some data is public on purpose. It does not see one account reading
another account's data.

## How your pages look

An agent can pass every check and still hand over a page that scrolls
sideways on a phone, or a purple gradient in an app that has none. Contexer
measures that in the browser and tells you. It never passes or fails
anything: only an approved check does.

In `contexer run` it is on by default. Before the coding agent starts, your app
is started once and measured at 375, 768 and 1280 px, and the agent is told
the colours, fonts, sizes and corners your app really uses. (An app that is slow
to start delays the first turn by that much.) An app that was started only for
this is stopped again, and what its start wrote is taken back. When its
dependencies are not installed yet, they are not installed for this: the report
then says that the look before the change is not known. After each attempt
the pages the passed checks ended on are measured again. When all checks passed,
so are the others that were opened before the change, such as your start page: a
change to a shared style breaks them too. The report's "How it looks" section,
the terminal and the pull request then name what is new:

| Kind | What is reported |
| --- | --- |
| Broken at a width | The page scrolls sideways; a control is cut off or covered; a control or a text sticks out of its card; a button stands right against the text beside it; text is clipped or too pale (under 4.5:1, or 3:1 when large); a click target is under 24 × 24 px; an image did not load; a text gets too pale under the pointer; a control does not show that the keyboard is on it; a menu or a row of tabs no longer shows which one is open |
| Looks generated | Purple gradients, other gradients, gradient text, glows, coloured side stripes, glass panels, emoji as icons, rows of icon tiles, cards in cards, indigo or violet buttons, rows of feature cards, a pill over the headline, cards that lift under the pointer |
| New to this app | A colour, font, text size, corner or shadow the app did not use before |

What your app had before the change is not reported, whatever it is. Something
your goal asked for ("a gradient header") is not held against the change. When
nothing says whether the change made it, the report counts it and says so. A page
that answered with an error before the change counts as unknown, not as new, and
so does the page of one thing (`/orders/7`) that was not there yet.

What is broken or looks generated, and is new for certain, goes back to the coding agent once: a run
repairs it unless you set `mode = "report"`. That is one more coding turn, with its time and cost, and only
when something was found. New colours, fonts and sizes are only reported, because your goal may need them.
It is the same turn that the review of the diff may ask for: a run has one for both, and none with
`--no-review`. What is still there after it is reported. When a page is still broken, the first line of
the run says so: `Checks passed · read 1 thing before merging: a page is broken: ...`. The run's result and
its exit code stay what the checks say.

"Looks generated" is a habit and not a mistake. A row of equal cards can be the right
choice, for the services of a practice for example: `allow = ["feature-cards"]` turns
that rule off.

```toml
[look]
mode = "repair"            # the default: the coding agent gets one turn to fix what is broken or looks
                           # generated, undone if a check breaks, or, when it was for the looks alone, if more is
                           # broken after it than before.
                           # "report": only tell me; "off": measure nothing
widths = [375, 768, 1280]  # screen widths in px
linked_pages = 4           # also open pages no check opens, found through links. Default 0: none
allow = ["gradient"]       # rules this project does not want to hear about
```

Most pages of an app are opened by no check. With `linked_pages = 4` a run also opens
up to four pages that the measured ones link to, before the first turn and after an
attempt that passed. It is off by default: to open a page can change
something in your app, and no rule knows every link that does. When you turn it on:

- Only a plain link to an address of one to three plain words is followed: `/settings`,
  `/help/contact`. One with a number, an id or a query in it is not, nor one that a
  script or a form handles, or that lies under `/api` or `/auth`. Nor is one whose
  address or name has a word that does something ("empty", "place order", "sign out", in
  some thirty languages), also run together with another (`/clearcart`), or is not in
  Latin letters.
- Such a page sends nothing. Every request but `GET`, `HEAD` and `OPTIONS` is held back, a
  WebSocket is connected to nobody, and service workers, shared workers, WebRTC and
  WebTransport are off. A page that wanted to send something is then not what a visitor
  sees: it is not measured, and counts as not opened.
- When a page may have ended the session, its look is thrown away, no more links are
  followed, and the checks sign in again. For an app with `[auth]` that is any link that ends
  on another page than the one it names. So a harmless `/about` that leads to `/en/about`
  ends the following too.
- No link is followed when the app runs on another machine (`--url`), or when it limits
  requests (`[checks] pause`, or a `429`).

The report names each page that was opened because of a link. What this cannot stop is a
`GET` that changes something under a harmless name, and a WebSocket or a WebTransport that
a worker of the page opens. A page can also have the browser fetch other addresses ahead
(`rel=prefetch`), by `GET` and whatever their names say. A followed link that redirects to
another site does reach that site. When a page ends the session on the server only and shows
nothing of it, the linked pages after it are measured signed out.

Once every check passed, a run opens the pages again that it opened before the change and
no check ended on, such as your start page. With `[app] reset` your data is put back
first. Without one a page can show what the checks left behind, such as an empty cart. Where
it says something else than before, only what the change itself names, or made worse, is put
down to it.

You can also look without a run:

```bash
contexer look                              # / and the pages the approved checks open
contexer look --linked                     # and pages that those link to, up to 12 in all
contexer look settings pricing --width 390
contexer look --save before.json           # before a change
contexer look --against before.json        # after it: what is new, and apart from it what the file cannot tell
contexer look --plain                      # no colour, marks as words: for a CI log, a pipe or a screen reader
```

It opens the pages, signed in when `[auth]` says how, and clicks nothing else.
Without `--linked` it says how many more pages are linked to, and opens them only when
`linked_pages` is set and you named no page. The rules are those of a run: where it follows
no link, it says why.
The pages of a check with `login: false` are left out: name one to measure it.
It runs no `[app] reset`, calls no model and exits 0 whatever it finds, or 3
when nothing could be measured. `--json` prints the findings: `origin` is `new`
or `unclear`, `said` is Contexer's sentence and `seen` is text of the page.

At the widest width it also looks at what the pointer and the keyboard change, at
the page's own dark mode, at the app's own frames, and at parts that show only when
they are scrolled to.

Whether a text is too pale is read from the styles. Where these do not tell what lies
behind it, such as a coloured band under the words of a hero, it is read from the
screen, when most of the text stands on one plain colour or on a faint gradient. The
page is scrolled for that when all else is measured, to the places where such texts
stand, so it may ask for a picture then that it would otherwise load later. It goes on
until every such text was looked at, for up to three seconds at each width, and once more
in the dark; when that was not enough, or no picture of the page could be read, it is
said. A background that stays on the screen while the page is scrolled counts for the whole
page. A pale text on it, or on something the page's own background shows through, is looked
at in the very middle of the screen too, because such a background often changes with the
part of the page that is there. A page may change its own background in that way too: a
text that is pale on it, and is not on the first screen, is not judged when it stands on
another background there that it could be read on. When there is no time to look at each of
them, a text counts as the next ones of its colours do. Under a veil that fills the screen, such as one behind a
question about cookies, nothing is scrolled to: all of it is covered.

What it does not see: menus no check opened, frames of another site, what is loaded
only on scrolling, and whether a text can be read over a photo or a strong gradient or
where something lies over it. Where the styles do not tell what lies behind a text, one
with a shadow or an outline around its letters is left out too, and so is one behind
which a photo is still to come, or whose words changed or faded while the page was looked
at. The data a page asks your server for gets no answer while it is measured. When it asks
for some on being scrolled, nobody can say what the page would show then, and no text is
read from the screen after that, at any width.
All of these are counted as not judged, and that is said: such a text is neither
called new nor gone. It has no opinion on whether a layout is good.
While a page is measured, the data it asks your server for is held back: measuring a
page that a check opened uses up no request limit and changes nothing. The pages
opened before the first turn are requests of their own, at most ten and ten more for
signed-out checks. They are opened `[checks] pause` apart, and none is opened after
your app answered `429`. Measuring takes about a second a check, and stops after a
minute in one replay; the report says when pages were left out. That time counts
towards the hour a run may take, as the replays do.

### Replace what looks generated

`contexer look` only tells. `contexer deslop` has your coding agent take it out:

```bash
contexer deslop --dry-run                  # only the list; nothing is changed
contexer deslop                            # asks what goes and which look comes
contexer deslop settings --style own       # one page, in the app's own style
contexer deslop --linked                   # and pages that those link to, up to 12 in all
contexer deslop --style fresh --pick 2     # the second of three new looks
contexer deslop --like "a printed timetable"
```

1. **The list.** The pages are measured and what stands out is numbered: what looks
   generated, what strays from the app's own style, what is broken. Take things off it
   with `not 3 5`, or have only a few go with `only 1 2`. `none` and `q` end it there.
   Without a page's name these are the start page and those your approved checks open. A
   page that is only linked to is left out, and counted, until you name it or ask for
   `--linked`. The run opens these pages and no others, whatever `linked_pages` says.
2. **The look that comes.** `own` keeps the app's style: only what is on the list
   changes, and where something has to take its place it is a value the app already
   uses. `fresh` offers three new looks, drawn side by side with your app's own words
   in `.contexer/runs/<id>/looks.html`; the command prints the path. One of Contexer's
   agents proposes them from what the app is about; code checks that every text can be
   read and that the fonts need no download. `--like`, or a sentence instead of a number,
   says in your own words what you want. Your words come before Contexer's taste: a cream
   page with a terracotta accent is refused as one of today's defaults, but not when you
   asked for paper labels and brown bags. Text that cannot be read is still refused, and
   so is purple. Inter comes back only when you ask for it and your app loads it. You can
   also name a look that you see: "the third one, but with a green button". After your
   words you may get fewer than three looks, and Enter takes the first that was made from
   them. `--pick 3`
   takes no other look when there is no third: with `--yes` nothing is changed then, and
   at a terminal you are asked. Without a model, or when none of its looks can be used,
   they come from a fixed list of Contexer's own, chosen by the kind of app. Your words did
   not choose them then: that is said, the approval does not show them as yours, and
   `--yes --like` is refused.
3. **Your approval.** Before you approve, you see what goes, what comes and what
   stays. What stays is checks: each page opens without errors and still has its main
   heading and controls. They were replayed on the app as it is; one that did not pass
   there is dropped, and that is said. A page that opens with an error already is named
   with the first of its errors.
4. **The run.** An ordinary run: the coding agent works, the checks are replayed, and
   the pages are measured again whatever `[look] mode` says. When the checks pass, they
   are also opened at four other widths, which are drawn by chance only then: a phone, a
   large phone or small tablet, a laptop, and a screen of up to 2560 px. Each page is
   opened anew for each, which takes about 15 seconds a page. What is left of the list
   gets one repair turn, which is undone if it breaks a check. Where something of the kind
   is there at such a width, your app as it was found is started once more and opened at
   that width: the files of the attempt are taken out for that and put back. What your app
   had there already, like a banner it shows on large screens only, is told to you in one
   line and stays. What it did not have there is left of the list.

It ends as succeeded when the checks pass and everything you approved to go is gone.
It ends **Needs human**, with a draft pull request, when something is left, when a page
could not be measured again (at the usual widths or at the others), when something at one
of the others may be what was to go and your app as it was found could not be asked (it
runs at `--url`, it did not start, or it showed the change still, from a build folder or
a database that git ignores), when `own` was chosen and the app has another heading font
or page colour than before (or nobody could compare them), or when a new look was chosen
and its page colour is on no page or most headings are not in its font. A text or a
picture that is no longer there is named and holds the pull request as a draft. So does a
mark that told the items of a list apart, such as a coloured edge on the urgent ones:
where the code chose a class or a style by a value of an item, and nothing shows that
value any more, the coding agent is asked to bring it back in its repair turn, and what
it did not bring back is named. That is read from the change, so it is found on pages
nobody opened too. Linked pages that nobody opened are named at the end. With
`own`, boxes whose corners are not as they were are named too, for the coding agent to put
back in its repair turn; they hold nothing. A box is known by its text, or else by its
classes: one that has neither any more is not compared. A text
that is new on a page is named too and holds nothing: only you can say whether it is
true. The report and the pull request list what you approved to go, and what became of
each thing. After Ctrl+C the report lists it too, and says what nobody had measured by
then.

`--yes` takes the whole list, and the app's own style when it has one; the approval is
recorded as not reviewed by a person. Without a terminal and without `--yes` it does not
start; `--dry-run` works everywhere. With `--json` the first event (`deslop`) is the list
and the second (`approved`) names the contract, the style and the look that comes.

"Gone" is a measurement. Whether the new page is a good one is for you to see: the report
shows it before and after. Three things a measurement
cannot help: a page that shows something else each time it is opened is judged by what it
showed; a page can tell a driven browser from yours (`navigator.webdriver`); and an app that
logs how wide its visitors' windows are tells the coding agent the widths of the attempt
before, though never those of the next.

## Gate merges in CI

`contexer init --ci` writes this workflow for your project, at the top of the
git repository (`--repo-root PATH` puts it elsewhere), with
`working-directory` set to the project's folder in it:

- With a `package.json` it sets up Node and makes pnpm, yarn or bun available
  when the lockfile or `packageManager` names it. In a folder that a workspace
  above it lists (`workspaces` in `package.json`, `packages` in
  `pnpm-workspace.yaml`), the workspace's own is used. Contexer installs the
  packages itself, unless `[app] install = false`: then the job has a step
  for it.
- For each `${NAME}` that `[auth]` types it writes an `env:` line that reads
  `secrets.NAME`, and prints the names. Add those as repository secrets.
  GitHub gives secrets to no pull request from a fork, so signed-in checks
  cannot pass there. A repository token, a model key or a name such as
  `PATH` is not passed; `init` says so.
- Contexer does not install a Python project's dependencies. The file has a
  commented step for it; fill it in, on the same Python the gate uses (3.12
  unless you set `python-version`).

A workflow that is already there is left as it is.

```yaml
# .github/workflows/acceptance.yml
name: Acceptance gate
on: [pull_request]
permissions:
  contents: read
jobs:
  gate:                                        # runs the app; its token can only read
    runs-on: ubuntu-latest
    outputs:
      outcome: ${{ steps.contexer.outputs.outcome }}
      description: ${{ steps.contexer.outputs.description }}
    env:                                       # only if contexer.toml has [auth]
      CONTEXER_TEST_EMAIL: ${{ secrets.CONTEXER_TEST_EMAIL }}
      CONTEXER_TEST_PASSWORD: ${{ secrets.CONTEXER_TEST_PASSWORD }}
    steps:
      - uses: actions/checkout@v7.0.1
      - uses: actions/setup-node@v7.0.0        # if your app needs Node
        with: { node-version: "22" }
      - uses: contexer-agent/contexer-agent@v0.11.1
        id: contexer
        with:
          working-directory: .
          post-status: "false"
  status:                                      # posts the status; runs nothing of the project
    needs: gate
    if: always()
    runs-on: ubuntu-latest
    permissions:
      statuses: write
    steps:
      - uses: contexer-agent/contexer-agent/status@v0.11.1
        with:
          result: ${{ needs.gate.result }}
          outcome: ${{ needs.gate.outputs.outcome }}
          description: ${{ needs.gate.outputs.description }}
```

The workflow does four things:

1. Replays every approved contract against the PR's code.
2. Posts a `contexer/acceptance` commit status that links to the evidence.
3. Writes a per-check table into the job summary.
4. Uploads `report.html` as the `contexer-report` artifact. Playwright
   traces stay out of it unless you set `upload-traces: "true"`: a trace
   holds what a check typed, the cookies and the request bodies.

Make `contexer/acceptance` a required check and nothing merges until the
behaviour is proven. This repository runs the action on its own todo fixture
([`acceptance-gate.yml`](../../.github/workflows/acceptance-gate.yml)).

In CI a check that fails and then passes on its second replay does not pass
the gate: the job fails and names the check. To let such a check pass, put
`flaky = "pass"` under `[gate]` in `contexer.toml`
([Flaky checks](#flaky-checks)).

### Why two jobs, and what they do not stop

The gate runs the pull request's own code. Code that runs in a job can get at
that job's token, and with `statuses: write` it could post a passing
`contexer/acceptance` itself, on any commit. So the job that runs the app can
only read, and a second job posts the status. If the gate crashes, is
cancelled or never starts, the second job posts an error.

- Use GitHub-hosted runners, or self-hosted ones that are thrown away after
  each job. On a machine that is kept, what the app left there meets the
  second job.
- The first job's token still reads the whole repository, other branches
  included, and the app can reach it. Give that job no more permissions, and
  not `id-token: write`: every step of the job could then ask for an identity
  token.
- Do not put `continue-on-error` on the gate: its job would end green with
  the checks refuted.

A workflow with one job (`statuses: write` on the job, `post-status` left
"true") still works. The replay no longer holds the token there, and a later
step posts the status, but a process the app leaves running, or a file it
changed (the Python interpreter, the script that posts), can still reach a
token of that job. When a step before the action fails, such as an install,
nothing is posted, and an older status on that commit stays. An existing
workflow does not become two jobs by itself: copy the two jobs above, or move
the file away and run `contexer init --ci` again.

`contexer replay --github` or `contexer verify --github` in a workflow of your
own still puts the token beside the app. Leave out `--github` and the token,
and post from a second job with the `status` action: its `outcome` is
`decision.outcome` of the `--json` output, its `result` the first job's
`needs.<job>.result`.

Neither form makes the verdict safe from code written to deceive it: the app
and Contexer run on the same machine, so such code can falsify the result the
second job posts for its own commit. Someone who can push a branch can also
edit the workflow. The gate finds behaviour that broke; it does not replace
reading a change from someone you do not trust.

### A pull request that changes what defines done

The gate replays the contracts the pull request carries, so a pull request
could drop a check, delete a contract or set `[checks] network_errors =
"off"` and still pass. In a pull request's job the gate therefore compares
with the base branch:

- a contract approved on the base that the pull request changed, deleted or
  left unapproved, and
- a changed key of `[checks]`, `[gate]`, `[auth]` or `[app]` in
  `contexer.toml`

are each named, and the result is **needs action** (exit 2, a failing
`contexer/acceptance` status), even when every check passes. A new contract
and a change to the app's code are not held. A person reads the named
changes and decides: someone who may merge past the required check merges
it, or the base branch allows such changes with a warning:

```toml
# contexer.toml on the base branch; the pull request's own copy is not asked
[gate]
definition_changes = "warn"   # default "block"
```

The gate fetches the base branch itself when the checkout does not have it
(the default `actions/checkout` is one commit deep), with the credentials
the checkout left. If you check out with `persist-credentials: false` in a
private repository, fetch the base before the gate (`fetch-depth: 0`, or
`git fetch origin <base>`): a gate that cannot read the base says so and
ends needs action, because it could not compare. The comparison is with the
tip of the base branch, so a branch that is behind a contract change on the
base is held until it is updated. Outside a pull request (a push to `main`,
`contexer replay` on your machine) nothing is compared.

## Hand it issues

`contexer init --issues` adds a workflow that takes GitHub issues to proven
pull requests:

1. **Label an issue `contexer`.** Contexer reads the app as it is, drafts the
   checks from the issue and posts them as a comment. They are not run: anyone
   can write an issue, so no step of such a draft runs before it is approved.
   Someone with write access can edit the checks right in that comment.
2. **Reply `/contexer approve`.** Contexer approves the checks in your name, the
   coding agent builds it, and Contexer proves every check in Chromium,
   repairing if needed. One comment on the issue reports the run when it has
   ended.
3. **Review the pull request.** It closes the issue and carries the evidence.

Only an approval from someone with write access starts a build: the workflow
ignores other commenters, and Contexer checks the approver's access through
the API. A draft comment written by a person, rather than by the workflow, is
never treated as the checklist. The coding agent gets the model key and
nothing else: no GitHub token in its environment or in `.git/config`, since
the issue's text reaches its prompt. The job in which the agent runs has a
token that can only read: code the agent writes could still read a token
from Contexer's own environment. A second job, which holds the write token
and runs nothing from the repository, checks the change, pushes it and opens
the pull request. This two-job workflow has not been run on GitHub yet.

**An app behind a sign-in cannot be built this way yet.** The workflow is not
given the `${NAME}` values that `[auth]` types, on purpose, and `init` says so:
the coding agent and the code it writes run in the same job, steered by an
issue's text, and both could read them. So when `contexer.toml` has an `[auth]`
that types such values, the draft stops and the comment names the variables
that are not set. Use `contexer run --issue N` on your own machine, with the
values in the environment or in `.env`. Only if the account is a test account
with nothing to lose, add its names to the `env:` of the `build` job.


An older workflow with one job still drafts. Its builds stop
and say why: run `contexer init --issues` again for the two-job workflow, or
set `hand-over: "true"` and add a job with the `issue/publish` action. To keep
one job on purpose, set `allow-write-token: "true"`; the agent then runs
beside a token that can push.

**Your CI on that pull request would run code nobody has read.** The checks
are approved, the code is not. The publish job pushes with the job's own
token, which starts no workflow: keep it so. A personal or app token there
makes the push and the pull request start your `push` and `pull_request`
workflows, and unlike a pull request from a fork they get the repository's
secrets. They would run the agent's unreviewed change with them. Contexer
refuses a change to `.github/` or to another contract, but a workflow runs
more than its own file: package scripts, dependencies, lockfiles, Makefiles,
test configuration and local actions. Those are not refused; Contexer names
them in the pull request and on the issue. To run your CI on the pull
request, read the change first, then close and reopen it. Keep the secrets
that matter in an environment with required reviewers, so a job waits for a
person before it gets them.

The workflow file explains its settings: the model key as a repository
secret (`OPENROUTER_API_KEY` works with free models), allowing GitHub Actions
to create pull requests, and the token the publish job pushes with. Locally,
`contexer issue draft 42` and `contexer issue build 42 --by <login>` do the
same steps.
