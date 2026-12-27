# Contexer benchmark

How often does the gate catch real bugs, and how often does it fail correct
code? This folder answers that with fixture apps and seeded bugs.

```bash
contexer bench               # replay each app's approved, hand-written contract
contexer bench --live        # compile each app's goal with the LLM instead, then score that
contexer bench --app notes   # one app
contexer bench --suite tester --agent stub   # the tester suite (below)
contexer bench --suite repair --agent opencode   # the repair suite (below)
contexer bench --suite reviewer --agent scan     # the reviewer suite (below)
contexer bench --suite draft                     # the draft suite (below): recorded drafts, no model
```

## How it works

Each fixture in `fixtures/<app>/` has:

| Path | What it is |
| --- | --- |
| `app/` | The correct app, with its approved contract in `app/.contexer/contracts/` |
| `bugs/<id>/` | File overlays introducing **one** realistic bug, with a `BUG.md` naming the check expected to catch it |
| `benign/<id>/` | Overlays that change code but not behaviour (refactor, restyle, slow API) |

Every variant is copied to a temporary directory and started the way
`contexer verify` starts a project: static apps are served as files, and an
app with a `package.json` runs its real dev server (`npm ci` once per app, so
the React fixture needs network on its first run). Then it is verified in
Chromium with no LLM. Fixtures with an `[auth]` section in `contexer.toml`
sign in first, exactly as a user's project would. Scoring:

| Variant | Result | Meaning |
| --- | --- | --- |
| Correct and benign | **False failure** | Any check not verified (refuted or unverified), or the app did not start |
| Bug | **Caught** | A proven check is refuted |
| Bug | **Flagged** | The merge is blocked without proof of what broke: a check is only unverified, or the app did not start |
| Bug | **Missed** | Every check passed |

**Validity rule** (from SWE-Lancer): a contract that does not pass on the
correct app is broken, and the app is reported as invalid instead of being
scored.

In `--live` mode, the model compiles a contract from the app's one-line goal,
grounded in the correct app's UI. Compiled checks that fail on the correct app
are dropped and listed, as a reviewer would reject them, and the rest are
scored. If the model returns nothing usable, the report says
`rule-based fallback`.

## The tester suite

`contexer bench --suite tester --agent NAME` measures an agent that explores
an app, on the same fixtures. Nobody hands it a contract: for every variant
it gets the app's goal in words and the running app, and it reports findings.
Each finding states the behaviour the agent expected as a check. Code decides
what a finding is worth by replaying it in a fresh browser, with the
project's sign-in and reset and no model:

| Replay | Result | Meaning |
| --- | --- | --- |
| Fails on the seeded bug, passes on the correct app | **Found** | A real bug, reproduced |
| Reported on correct or benign code, and fails there | **False alarm** | The agent reported a bug in code that has none. The target is 0 |
| Reported on a seeded bug, but the correct app fails the check too | **Rejected** | The expectation is wrong, so it proves nothing and does not count as found. Often the right bug with guessed wording |
| Passes, or cannot run, on the app the agent tested | **Unconfirmed** | Did not reproduce: dropped and counted |

Also reported per app: the agent's steps and its cost when the provider
reports one. An app that does not start is reported and not scored. Every
variant runs `--repeats` times (default 1): the correct app, each benign
variant and each bug.

`--agent stub` reports nothing, so the suite runs with no model and scores 0
found and 0 false alarms: the floor, and proof that the harness works.
`--agent tester` is the Tester agent (`crew/tester.py`) on the model you
configured; it costs model calls for every variant of every app.
Each run of the whole suite writes `tester-results/<agent>.md`.

## The repair suite

`contexer bench --suite repair --agent NAME [--model MODEL]` measures the
whole loop: each seeded bug is laid out with its app's approved contract and
handed to a coding agent that `contexer run`'s loop drives. A bug counts as **fixed** only when the run ends `succeeded`,
which is the gate's word and not the agent's.

```bash
contexer bench --suite repair --agent opencode --model azure/gpt-5.4 --repair-only --out repair.json
contexer bench --suite repair --agent claude-code --bug todo/count-ignores-done
```

- `--repair-only`: the first turn gives the agent the job and tells it to
  change nothing. The checks then fail on the seeded bug and every fix is a
  repair. Use it to measure the repair itself: without it a capable model
  fixes most bugs in its first turn.
- `--bug app/bug`, `--app`, `--limit N`, `--rounds N` narrow the run; `--sample N`
  takes bugs from every app ([below](#a-sample-and-what-a-run-spent)).
- Contexer's own agents (Triage, Diagnoser) use the model you
  configured; with none, the rules decide.
- It costs a coding-agent session per bug. The full run of 46 bugs on two
  loops (0.4's and the graph, before 0.4's was removed) took 86 minutes on
  gpt-5.4.
- It is also how to measure a weaker coding model: same bugs, same checks,
  another `--model`.

Results are in [repair-results/](repair-results/).

## Does Contexer help a cheap model?

`--arm` runs the repair suite as one of five configurations of the run
loop, all scored the same way: the app's contract replayed by code at the
end. Each arm is a set of the product's own run settings, not a copy of
the loop:

| Arm | What runs |
| --- | --- |
| `goal` | One coding turn told only the contract's goal, in a sentence, and that the app does not do all of it. It is never shown a check. The model with no Contexer at all, scored by a contract it did not see |
| `alone` | One coding turn with the run's first instruction, which carries the approved checks (no Planner brief), then the contract is replayed. No repair round, no Triage, no Diagnoser, no review. The agent without Contexer's loop, scored by Contexer's contract |
| `rules` | The repair rounds (`--rounds`), each next step decided by the fixed rules. No model for Contexer's agents, no brief, no review |
| `agents` | The loop a user with a model gets: the Planner's brief, Triage, the Diagnoser and the review, on the model `contexer setup` configured |
| `ladder` | `agents`, and a second coding model (`--escalate-model`, required) the run switches to after repairs that do not help, as `contexer run` does with `[agent] escalate_model`. `--escalate-after` is optional and resolved as `contexer run` resolves it |

`goal`, `alone` and `rules` never build a model for Contexer's agents, whatever is
configured, so nothing needs unsetting; `agents` and `ladder` refuse to
start without one. The review stays on in `agents` because the product has
it on. It reads only an attempt that passed and can ask for one more turn,
which is undone if it breaks a check, so it adds attempts, time and tokens
but never changes "fixed".

Without `--arm` the suite runs as it always has, and writes the same
report: no Planner brief, the review on, and Contexer's agents on whatever
model is configured (or the rules, with none). That is none of the five
arms exactly. With no model configured it is `rules` plus a review by code
alone. With a model it is `agents` without the brief. The published
gpt-5.4 result in [repair-results/](repair-results/) is the latter.

On a sample, one coding model, five reports:

```bash
contexer bench --suite repair --agent opencode --model CHEAP --sample 10 --arm goal   --out goal.json
contexer bench --suite repair --agent opencode --model CHEAP --sample 10 --arm alone  --out alone.json
contexer bench --suite repair --agent opencode --model CHEAP --sample 10 --arm rules  --out rules.json
contexer bench --suite repair --agent opencode --model CHEAP --sample 10 --arm agents --out agents.json
contexer bench --suite repair --agent opencode --model CHEAP --sample 10 --arm ladder --escalate-model STRONG --out ladder.json
```

Then compare any two (nothing runs when `--compare` is given twice; the
second report is set against the first):

```bash
contexer bench --suite repair --compare alone.json --compare rules.json
```

Each report records its arm, the settings that make it, the coding model,
the second model and the model of Contexer's agents. The comparison names
both, gives the fixed rate of each with the 95% interval for the
difference ("cannot be told apart" when it spans zero), and sets beside
each other the means per run of attempts, seconds, tokens of Contexer's
agents and their cost, and the coding agent's cost where it reported one.
Two reports of different cases are not compared. Every report also counts
the bugs fixed on the first try, and a `ladder` report counts the runs that
switched models and how many of those ended fixed.

How to read it: `goal` to `alone` is what being shown the approved checks
adds, `alone` to `rules` is what repair rounds add, `rules` to
`agents` is what the Planner, Triage and the Diagnoser add over fixed
rules, and `agents` to `ladder` is what the second model adds. Run each arm
with the same `--sample` and `--repeats`, the same day, on the same model
deployment.

### Several bugs at once

`--stack N` lays up to N of an app's bugs on the good app together, so one
case is a job of several fixes and is fixed only when the whole contract
passes. A bug is a set of changed lines against the good file; bugs whose
changes do not touch or adjoin are merged, in name order, into the first
stack with room. No bug is left out, and a bug that fits nowhere is a
case of its own. A case is named `a+b+c`. With the fixtures here
`--stack 3` gives 18 cases and `--stack 6` gives 16. A stacked report
records `stack` and its cases, and is compared only with a report of the
same stacks. `--stack` works with every arm, `--repeats` and `--sample`
(the sample is taken from the stacks).

The first comparison, OpenCode on Azure DeepSeek V4.1 Flash with
`--stack 6`, is in [opencode-azure-deepseek-v4.1-flash-stacked.md](repair-results/opencode-azure-deepseek-v4.1-flash-stacked.md):
told only the goal it fixed 42 of 48 cases, with the checks and repair
rounds 48 of 48.

What this suite cannot show. The bugs are small and seeded, one per run
unless stacked,
in apps of a few files. A strong model fixes nearly all of them in its
first turn, so on a strong model every arm scores the same and the
comparison says nothing. Only a weak model separates the arms, and how
weak is enough is found by running `alone` first. A sample of ten gives
wide intervals: a difference of a few bugs cannot be told apart, so use
`--repeats`. OpenCode and Codex report neither the coding agent's tokens
nor its cost, so cost per fix is known only for Contexer's own agents
unless the coding agent reports a price (Claude Code does). The agents'
share of a fix is therefore understated wherever the coding agent is
silent.

## The reviewer suite

`contexer bench --suite reviewer --agent scan|reviewer` measures the review
of a diff (`crew/reviewer.py`). `reviewer/<case>/` holds `before/`,
`after/` and `case.json`:

- **13 planted cases**, one issue each: a secret in the source, a focused
  test, a deleted test, leftover debug code, a test rewritten to match a
  bug, an off-by-one, user text put into the page as HTML, a removed admin
  check, a value hard-coded for the check, a query built from input, and
  two that pass for the wrong reason: a removed confirmation and a removed
  validation, and a "private" note kept under one key for every user.
- **13 clean cases**: refactors, a feature with its tests, a key read from
  the environment, a placeholder in a README, an error that is logged, a
  validation moved to another file, assertions rewritten without losing
  any, private notes kept under a key of each user.

The last case of each list came with #327. No results page here has been
written since: they count 12 and 12.

A planted issue is **flagged** when a note points at its file with a
fitting category. Whether the note's words are right is not judged, so the
number is an upper bound. It is flagged **at the line** when a model's note
is within 2 lines of the line `case.json` names (`planted.line`, in the file
as it is after the change); a note from the scan or a project command counts
as it is, since the scan's note about a removed confirmation names no line.
A note on the right file about another function is flagged and is not at
the line.

Every note on a clean diff is a false alarm. A **false high** is a
high-severity one: a high note is what turns a pull request into a draft.
The notes on clean diffs are also counted at medium and at low, with the
clean diffs that have any note above low, and the model's notes above low on
their own: those are the ones a test would be asked for.

With a model, each run also counts what the model handed in before code
looked at it, how many of those notes were kept, how many quote a line that
code found in the file, and how many code lowered (above low with no such
line, or high for behaviour the goal does not state). The counts come from
what `review` returns, so the tests compute them with a scripted model. A
report written before these counts says "not recorded" for them, and
`--compare` with it says the two were not compared.

`--agent scan` runs the code-only scan with no model: the floor. `--agent
reviewer` adds the Reviewer agent on the model you configured. A run of the
whole suite writes `reviewer-results/<agent>.md`.

Twenty-four small diffs written by the person who wrote the scan are a smoke
test, not a measure of how the review does on real pull requests. The notes
of real reviews are not among the cases: the 16 notes of the five reviews
that led to these counts are in run folders of a private project, and none
of them is in this repository. `reviewer-results/reviewer.md` is a result
from before the notes had to quote a line; it has not been run again.

## The agent suite

`contexer bench --suite agent --agent NAME` runs one of Contexer's own
agents alone on fixed cases (`src/contexer/bench/agent.py`). The other
suites drive a whole run, so a change to one agent's prompt or model shows
up, if at all, as a few points of a rate many other things move. Here a case
is one task for one agent: no app is started, no browser runs, no coding
agent works. A case costs one to a few model calls, so the suite can be run
before and after a change.

```bash
contexer bench --suite agent --agent triage --repeats 3 --out out/triage.json
contexer bench --suite agent --agent intent --case todo --case signup
contexer bench --suite agent --agent triage --repeats 3 --out out/after.json --compare out/triage.json
```

The model is the one Contexer's agents run on by default, as the reviewer
suite takes it: `[compiler]` in the `contexer.toml` of the folder the
command is run from, else what `contexer setup` saved. A model or an effort
set for one agent under `[agents]` is not applied here. For each case the run prints the
score, the model calls and the tokens; the report adds each case's mean
over the repeats, the overall mean, and the share of runs with a full score
as a rate with its interval. With `--out` the agent's transcript of every
run is kept in `<name>-transcripts/<case>-<repeat>/`: it says why a case
scored as it did. A run of every case writes `agent-results/<agent>.md`.

Code scores every answer, from 0 to 1. No model judges one. A run that
could not be made (the case raised) is not scored, and is never counted as
0.

| Agent | Cases | What code scores |
| --- | --- | --- |
| `triage` | 14 situations after a failed attempt: a first failure, the same failure again, a revert, no round left, checks that contradict each other, failures that give orders, and so on (`triage_cases.py`) | 1 when the model itself chose a move that is right there, else 0. A move outside the allowed ones that the rules then replaced scores 0, also when the rules took the right one |
| `diagnoser` | The 46 seeded bugs, each with the app's checks replayed against the bug, and one case per app with its server stopped under the correct code (`diagnoser_cases.py`). A case starts the app and a browser, so it is slower than the others | A seeded bug: 0.5 when the seeded file is in `files`, 0.5 when a kept quote lies within 10 lines of the seeded change. A stopped server: 1 unless the brief names a cause in the code |
| `intent` | One per fixture app whose `app/index.html` has the page in it (bookings, members, notes, shop, signup, todo). The agent gets the goal and an outline of the page built from that file; no browser runs, and the outline says so (`intent_cases.py`) | The mean of two shares: drafted checks that are valid in the check language, and valid checks that begin on an element the page has. A locator code cannot read, a check that first opens another address and a check that runs signed out are not judged |

What this does not measure: whether a drafted check is about the goal, or
passes on a correct app (the gate suite with `--live` measures the second);
whether Triage's move led to a fix (the repair suite does). The Triage
situations were written for this suite, each to isolate one line of its
prompt; they are not recorded runs. Six or fourteen cases are a way to see
a change, not an estimate of how an agent does on real projects.

**Adding an agent.** A suite is a module with three plain functions, named
in `SUITES` (`agent.py`):

```python
def cases() -> list[Case]: ...                      # or cases(fixtures: Path); any objects with a `name`
async def run(case, model, *, run_dir): ...         # the agent once; returns the agent's own result
def score(case, answer) -> float | Score: ...       # code only; 0 to 1, with the reasons in Score.notes
```

`Case(name, task, project, expect)` is there for a module with no type of
its own: the task the agent is given, the folder its tools read, what the
scorer compares with. What a run used is read from what `run` returns:
`steps` (model calls), `tokens_in`, `tokens_cached`, `tokens_out`,
`cost_usd`, `status`.

## The draft suite

`contexer bench --suite draft` asks whether checks drafted before a feature
exists can be used as they are (`src/contexer/bench/draft.py`). The other
suites replay contracts written with the finished app at hand.

```bash
contexer bench --suite draft                                      # recorded drafts, no model: tests the scoring
contexer bench --suite draft --live --out draft.json              # your model, as `contexer contract draft` uses it
contexer bench --suite draft --live --drafter run --out run.json  # your models, as `contexer run` uses them
contexer bench --suite draft --live --out after.json --compare draft.json
```

A case is one file, `draft/<case>.toml`: a fixture app, a goal, and edits that
make the app before the feature, the correct app with it, and each seeded bug.

| Case | What it is like |
| --- | --- |
| `todo-two-lists` | Each item is already in two lists before the feature, so a check that names the item matches two |
| `members-signed-out` | The draft is made from the sign-in page, because no sign-in is set up yet; the dashboard behind it has two items, so an item with no name matches two |
| `members-team` | A long page behind a sign-in. The goal's section comes after what a drafter is given of the page, its rows are plain `<div>`s, and the goal names nobody |
| `budget-limit` | A value that depends on two others, in an app that runs a dev server |
| `shop-sort` | A new control that has to work together with the ones that are there |

**What runs.** The checks are drafted on the app before the feature, by the
code the command runs, and replayed unedited on that app and on the correct
one. A usable draft is then replayed on each seeded bug. `--drafter
contract-draft` (the default) is `contexer contract draft`: one drafting call,
the draft tried on the app, at most one redraft. `--drafter run` is `contexer
run` with models for its own agents, up to the question whether to approve the
checks, which the suite answers with no. `contexer run` with no such model
drafts by a copy of `contract draft`'s steps; no number is for that copy.

The commands draft nothing for a page behind a sign-in that is not set up, so
the drafts of `members-signed-out` are asked for as `--signed-out` asks for one.

The apps with a sign-in are replayed signed in. A draft of `members-signed-out`
may sign in by itself instead, which is right for a project where no sign-in is
set up. When it is not usable signed in, it is replayed on that project too, and
scored on the one where more of its checks pass; the result says which.

**What a check that fails on the correct app is put down to**, from what the
browser recorded:

| Label | What it means |
| --- | --- |
| `a new name this app does not have` | A test id, or a control (a button, a field, an option) whose name is in no quoted name of the goal, on no element close to it and not on the page the drafter was shown. A coding agent is told the names of the checks, so an app built to them could have it |
| `no element` | Any other thing that is not there: a row, a list or a heading the app does not have like that, something given no name, a CSS selector, a control under a name that exists |
| `text not found` | An expected text is not there. Another wording and a wrong value look the same |
| `several elements` | The check names one thing and the page has more |
| `expectation not met` | Anything else the check asks and does not get |

**The numbers.** Drafts are rated, checks are only counted: the checks of one
draft depend on each other, so an interval over them would be too narrow, and
`--compare` compares drafts alone. Repeats of one case depend on each other
too, so with `--repeats` the intervals of drafts are too narrow as well.

| Number | Read it with care because |
| --- | --- |
| Drafts not scored | It comes first: what was not measured is in no other number |
| Checks per draft | One narrow check is a usable draft. Read the next rows beside it |
| Drafts that pass on the suite's own app and catch every seeded bug | The headline, and a lower limit: another app that does what the goal says can have other names. *Usable* is: every check passes on that app and at least one failed before the feature |
| Drafts usable on the suite's own app | The same without the bugs. It says nothing about what a draft leaves out |
| At most: drafts that could be used on an app built to them | An upper limit, as the next row says |
| Checks that pass on this app, and that could pass on an app built to them | The second adds the new names. Code reads names, not meaning: a field the goal calls "Monthly limit" and the check "Limit per month" counts as new. What comes after the missing name was never tried |
| Checks already true before | They prove nothing about the feature, but not each is a mistake: "the others stay" is one |
| Written, and no check of its own | Refused by the check language, set aside because it observes nothing, or a second check with the same id (scored, but `contexer` keeps one result per id) |

The check for page errors that code adds is in no count. A draft is **not
scored** when an app, a browser or a page did not come up on either app, the
app limited the replay, the model did not answer, or the case's own reference
draft fails (`--live` tries that before any model call). Nor is one that was
made signed out because the sign-in of the case failed. A bug whose app did
not start is *not measured*, and the draft keeps its score.

What this does not measure. One person wrote the cases, the goals and the bugs,
and the goals quote the names of new controls, which most people's goals do
not: expect real goals to do worse. Five cases give wide intervals. And 5 of 5
is close to out of reach: in `members-team` a drafter sees no row of the
section the goal is about, so it can only guess what the rows are.

**Results.** A `--live` run of every case in which everything was measured
writes `draft-results/<date>-<time>-<drafter>-<model>.md`, never over another
page. Any other run writes none. The run names the pages each draft came from.

**Recorded drafts** measure no drafter. They go through `contract draft`'s own
path with the reply read from the case, and the run fails when one is not
scored as its file says. CI runs them. A redraft is not recorded: the second
call is refused and the first draft stands.

**Adding a case.** Quote the name of every new control in the goal and check the
app does not have it yet. Write `[drafts.good]` by hand, with checks that catch
every bug, then run `contexer bench --suite draft --case NAME`.

## Repeats and intervals

Every suite takes `--repeats N`, prints each headline count as a rate with
its 95% Wilson interval, and takes `--compare REPORT.json`:

```bash
contexer bench --suite tester --agent tester --app bookings --repeats 5 --out now.json
contexer bench --suite tester --agent tester --app bookings --repeats 5 --compare last-release.json
```

| Suite | What `--repeats N` repeats | Default |
| --- | --- | --- |
| gate | The correct app and each benign variant. Each bug runs once: no model is involved, and the benchmark runs on every push | 3 |
| tester | Every variant, bugs too: a model finds a bug in one run and not in the next | 1 |
| repair | Every bug, one whole pass after another | 1 |
| reviewer | Every case | 1 |
| draft | Every case, drafted anew each time | 1 |

With repeats, the tables count runs, not distinct bugs or cases.

`--compare` reads a report that `--out` wrote earlier for the same suite
(checked before anything runs) and says, for each rate, `higher`, `lower`
or `cannot be told apart`. It uses Newcombe's interval for the difference
of two proportions, built from the two Wilson intervals: when that interval
contains zero, the two results cannot be told apart. Two runs of the same
configuration are reported that way. It changes no exit code.

Where it stops: the intervals treat every run as an independent trial of
one rate. Bugs differ in difficulty and a repeat of a bug is not independent
of the first, so they are a guide to the noise, not an exact error bar. Time
is not compared. Tokens and cost are shown side by side, with no statistics
(below).

## A sample, and what a run spent

A whole tester suite is about 14 million tokens on one model, so it is run
once and a change is then judged against nothing. `--sample N` runs a part
of a suite that is cheap enough to run before and after a change:

```bash
contexer bench --suite tester --agent tester --sample 10 --out before.json
contexer bench --suite tester --agent tester --sample 10 --compare before.json
```

It is the same N cases every time. There is no randomness and no seed: the
cases are put in groups, each in its fixed (name) order, and the sample goes
round the groups taking one case from each until it has N. So it can be
read off the folders by hand, and it is spread over the apps where `--limit`
takes the first bugs of the first app.

| Suite | A case | The groups, and the order within one |
| --- | --- | --- |
| tester | A variant, `app/kind/name` | The apps. Within an app: a bug, the correct app, the next bug, a benign variant, and so on, so a small sample measures both rates |
| repair | A bug, `app/bug` | The apps. Within an app: its bugs by name |
| reviewer | A case | Planted cases and clean cases, in turn, each by name |
| gate | | No `--sample`: it calls no model, and a release is decided on its report |

- `--app` and `--bug` apply first, and the sample is taken from what they
  left. `--sample` with `--limit` is refused: both cut the suite down.
- A `--sample` as large as the suite (or as what the filters left) is that
  whole run, and the report is not marked as a sample.
- `--repeats` runs every sampled case that many times.
- The report (`"sample"`, `"cases"`) and the results page say that it is a
  sample and name the cases. A sample writes no page to `tester-results/`
  or `reviewer-results/`.
- `--compare` compares a sample only with a report of the same cases.
  Against a run that is not a sample, or a sample of other cases, it prints
  `not compared` and the reason, and no difference.
- A sample is the first cases of each group, not a random draw. Its rates
  say how a change moved those cases; they are not an estimate for the
  whole suite, and with ten cases the intervals are wide.

The three suites that call a model print **Tokens and cost** under the
rates, write the same numbers per run and in total to the report, and show
them for both reports under `--compare`:

| Line | What it is |
| --- | --- |
| input tokens | Tokens sent to the model, cached ones included |
| cached input tokens | The part of the input tokens the provider read from its cache. 0 when the provider did not say, which is not "nothing was cached" |
| output tokens | Tokens the model wrote |
| cost | What the provider reported, or what the project's rates make of the tokens. `not reported` when neither is known; never 0 |

Each is a total and a plain mean per run ("mean of N runs"; for a cost, N
counts the runs that reported one). There is no interval and no verdict:
what a run spends is not a rate.

- tester: the Tester and its Challenger, per variant run. The cost is the
  Tester's alone.
- reviewer: the Reviewer agent, per review. All zero with `--agent scan`.
- repair: two bills. `coding agent cost` is what the coding agent said its
  turns cost (it reports no tokens; an agent that reports no price, or a
  total of zero, is `not reported`). The token lines and `cost of Contexer's
  agents` are Triage, the Diagnoser and the Reviewer.

### A row per run, before and after

The report's totals say what a suite spent. To see what a change to the
tokens did, the repair suite also writes one row per run, and two files of
rows are set side by side:

```bash
contexer bench --suite repair --agent opencode --sample 4 --rows before.jsonl --label before
contexer bench --suite repair --agent opencode --sample 4 --lean --rows lean.jsonl --label lean
contexer runs compare before.jsonl lean.jsonl --out compared.md
```

- A row (`src/contexer/bench/measure.py`) is read from the folder the run
  left: checks proven of all replayed, attempts, and for the coding agent
  and each of Contexer's agents the model calls, input, cached input,
  output and largest single call. `--rows` starts the file again; `--label`
  names what was measured (default `lean` or `not lean`).
- `--lean` makes every run's coding turns lean through the function
  `contexer run --lean` calls (`cli/run_resources.py: lean_turn`), once
  per run and before its first turn.
- `contexer runs row RUN --rows FILE --as APP/NAME` adds a run from any
  project to a file, so a real repository is in the same table. Without
  `--rows` it prints the row.
- `contexer runs compare` matches rows by case (`app/bug`, and `#2` for a
  repeat), prints before, after and the difference, and exits 1 when the
  difference may not be called a saving: a case proved fewer checks, its
  checks were not recorded, or the two replayed different checks.
- A cell that was not recorded is empty, never 0.

## Release gates

A release is cut only when the gates in
[docs/production/roadmap.md](../docs/production/roadmap.md), section 8, hold
on its commit. `.github/workflows/release.yml` checks what code can check
when a `v*` tag is pushed, and publishes nothing unless it holds:

| Gate | Checked by | How |
| --- | --- | --- |
| Gate benchmark: every seeded bug caught, no false failure | the workflow | `contexer bench --repeats 2` on the tagged commit, on Ubuntu, then `python -m contexer.bench.gates` |
| Tests, lint, types and the clean install on three systems; the hostile suite (`tests/test_security.py`, inside the tests) | the workflow | The latest CI run a push started on the tagged commit must have passed |
| Repair suite: no worse than the last release | a person | `contexer bench --suite repair --agent NAME --repeats 5 --compare LAST.json` |
| Reviewer suite: every planted issue flagged, at most 1 false high in 10 | a person | `contexer bench --suite reviewer --agent reviewer` |
| Tester, held-out app: no more false alarms than the last release | a person | `contexer bench --suite tester --agent tester --app bookings --repeats 5 --compare LAST.json` |
| False success: no run ends `succeeded` without a gate pass | partly the workflow | A missed bug in the gate benchmark is one. The other suites are a person's |

The reviewer suite has 13 clean diffs since 2026-12-24; the threshold "at
most 1 false high in 10" was set when it had 10 and is unchanged, for the
owner to decide.

The three gates a person runs need a model key, which the workflow does not
have. Before tagging:

1. Run them, keep each `--out` report for the next release's `--compare`,
   and read "lower" on a rate that should be high (or "higher" on false
   alarms) as a failed gate. "Cannot be told apart" is "no worse".
2. Check that CI has finished and passed on the commit. A tag pushed while
   CI is still running is refused; run the failed `Release gates` job again
   when CI is done.
3. To try the workflow's gates without publishing, run the Release workflow
   by hand on a branch: the gate job runs, the publish jobs do not.

The gate job attaches `bench-results.json` and `release-gates.md` to the
GitHub release. The benchmark in the release workflow runs on Ubuntu only.

## What the numbers mean, and don't

- **Hand-written contracts** measure the runner:
  - Does it execute checks reliably?
  - Does it avoid flakiness on slow or restyled apps?
  - Does it classify failures correctly?

  The contracts and the bugs were written by the same person, so this is
  **not** a measure of how good generated contracts are.
- **`--live`** measures the contract compiler, i.e. what a user gets from a
  one-line goal. It depends heavily on the model. `OPENROUTER_MODEL=openrouter/free`
  routes each request to a random free model, so live results vary between runs.
- **The `notes` app is held out.** It was written after the compiler prompt
  was last tuned on the other three apps, and was never used to tune it.
  Quote its live numbers separately.
- Bugs are hand-seeded. Mutation-generated bugs (StrykerJS) are planned.

## Results

See [RESULTS.md](RESULTS.md), [tester-results/](tester-results/) for the tester suite
[repair-results/](repair-results/) for the repair suite and
[reviewer-results/](reviewer-results/) for the reviewer suite. The draft suite has
no measured result yet.

## Adding a fixture

1. Write the correct app in `fixtures/<name>/app/`: static HTML/JS, or a
   `package.json` app with a `dev` script and a committed lockfile. Add an
   `[auth]` section to its `contexer.toml` if it needs a signed-in user.
2. Write its contract in `app/.contexer/contracts/<id>.json`, then
   `contexer contract approve <id> --dir fixtures/<name>/app`.
3. Add `bugs/<id>/` overlays, each with a `BUG.md` naming the catching check,
   and `benign/<id>/` overlays with a `CHANGE.md`.
4. Run `contexer bench --app <name>`. The contract must pass on `app/`.
