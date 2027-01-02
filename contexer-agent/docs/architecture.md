# Contexer architecture

This is the technical reference for how Contexer works, module by module: what
each part does, the data it reads and writes, the decisions it makes, and the
constants that govern them. It describes version 0.11.1 and is
changed with the code.
The build history is
in [the technical plan for 0.1 to 0.4](archive/technical-plan-0.1-to-0.4.md), and day-to-day use in [try-it.md](try-it.md).

Paths are relative to `contexer-agent/src/contexer/` unless they start with
`contexer-agent/` or the repository root.

## Contents

1. [Principles](#1-principles)
2. [System overview](#2-system-overview)
3. [Repository and package layout](#3-repository-and-package-layout)
4. [Data model](#4-data-model)
5. [The check language](#5-the-check-language)
6. [Proving checks in a browser](#6-proving-checks-in-a-browser)
7. [Starting the app](#7-starting-the-app)
8. [Drafting checks from a goal](#8-drafting-checks-from-a-goal)
9. [The run loop](#9-the-run-loop)
10. [Snapshots](#10-snapshots)
11. [Coding agent adapters](#11-coding-agent-adapters)
12. [Models and bring your own key](#12-models-and-bring-your-own-key)
13. [Evidence](#13-evidence)
14. [GitHub](#14-github)
15. [The command line](#15-the-command-line)
16. [Configuration reference](#16-configuration-reference)
17. [Security model](#17-security-model)
18. [Benchmark](#18-benchmark)
19. [CI, the actions and releases](#19-ci-the-actions-and-releases)
20. [The OpenCode client](#20-the-opencode-client)
21. [Tests](#21-tests)
22. [Extending Contexer](#22-extending-contexer)
23. [Known limits](#23-known-limits)

## 1. Principles

1. **Rent the agents, own the verdict.** Contexer writes the contract, the
   verdict, the repair controller and the evidence. Coding agents (Claude
   Code, Codex, OpenCode) and models are dependencies behind adapters.
2. **The agent's word never counts.** An agent turn's report is stored, never
   used as a pass. Changed files come from Contexer's own snapshots.
3. **Deterministic code owns control flow.** The agent is called for exactly
   two things, implementing and repairing, inside a loop Contexer controls.
4. **Replays need no model.** An approved contract runs with zero model calls.
5. **Fail safe.** Anything undecided blocks (`needs_action`); nothing reports
   a quiet pass.
6. **Measured before claimed.** Accuracy claims come from `contexer bench`.

## 2. System overview

```mermaid
flowchart LR
    goal["Goal or GitHub issue"] --> draft["Draft checks<br/>workflow/criteria.py"]
    app[("The running app<br/>appserver/")] --> draft
    draft --> approve{"A person approves<br/>contract/ (sha256)"}
    approve --> controller["Run controller<br/>controller/run.py"]
    controller -- "implement / repair prompt" --> agent["Coding agent<br/>agents/"]
    agent -- "edits files" --> repo[("Project files")]
    controller -- "snapshot / restore" --> shadow[(".contexer/shadow.git<br/>checkpoint/")]
    controller -- "prove" --> verify["Checks in Chromium<br/>verification/"]
    verify --> app
    verify --> evidence["report.html, result.json<br/>evidence/"]
    controller --> handoff["Branch + pull request<br/>github/handoff.py"]
    approve -. "every later change" .-> replay["contexer replay<br/>(no model)"]
    replay --> verify
```

A `contexer run "GOAL" --pr`, end to end:

1. **Checks before spending anything** (`cli/run_cli.py`): refuse a home
   folder or drive root (`checkpoint/shadow.py: unsafe_work_tree`); with
   `--pr`, check the git checkout (`github/handoff.py: plan_handoff`); load
   the project's `.env` and `contexer.toml`; choose the agent; with `--issue`,
   read the issue; check OpenRouter's free requests when a free model is in
   use (`check_free_quota`).
2. **Draft** (`_draft`): start the app, take its ARIA snapshot, have the model
   compile the goal into a contract, then try the draft once on the app as it
   is (`preview_draft`).
3. **Approve** (`_approve`): show the checklist and the preview, ask, and on
   yes store the approval with the contract's sha256.
4. **Run** (`execute_graph` → `GraphController.run`): snapshot, implement, prove,
   repair up to the limit, keep the best attempt, write the evidence.
5. **Hand off** (`hand_off`): branch, commit, push, pull request.
6. **Report** (`_render`): one aligned summary, exit code from the outcome. The
   long reason of a run that did not succeed is shown in short
   (`cli/ending.py`); `run.json` and the report have the whole of it.

## 3. Repository and package layout

```text
<repository>/
  contexer-agent/            the Python package (published to PyPI as contexer-agent)
    src/contexer/            the code (below)
    tests/                   pytest suite
    bench/fixtures/          seeded-bug benchmark apps
    docs/                    this file, guides, decisions, roadmap
    pyproject.toml PYPI.md CHANGELOG.md LICENSE NOTICE .env.example
  action.yml                 the acceptance-gate GitHub Action (composite)
  issue/action.yml           the issue-agent GitHub Action (composite)
  .github/workflows/         ci.yml, acceptance-gate.yml, release.yml
```

| Package | Responsibility |
| --- | --- |
| `cli/` | The commands. `term.py` is the shared terminal design; `run_cli`, `gate_cli` (verify, replay, contract), `issue_cli`, `setup_cli` (setup, models), `doctor_cli`, `demo_cli`, `init_cli`, `runs_cli` (runs, runs prune, restore), `bench_cli`, `update_cli` |
| `contract/` | `Contract` model, canonical hash, approval, file store |
| `verification/` | The check language (`checks.py`), the Playwright runner (`runner.py`), the verifier (`verifier.py`), result models |
| `observer/` | Page observation: ARIA snapshot, password masking, Chromium status |
| `look/` | How a page looks: measured at three widths, under the pointer, with the keyboard and in dark mode (`measure.py`, `states.py`, `facts.js`, and `ground.py` for what lies behind a text), compared with the app before the change (`compare.py`, `rules.py`, `colour.py`), and put in words (`words.py`). Never a verdict. For `contexer deslop` also the looks that may come (`directions.py`) and what has to stay (`keep.py`, `parts.py`) |
| `gate/` | `GateDecision`, `RunResult`, the decision rules (`decision.py`) and `VerificationSession` |
| `appserver/` | Start-plan detection, the dev server, `open_app`, `[app] reset`, Windows Job Objects |
| `agents/` | `CodingAgentAdapter` and the Claude Code, Codex, OpenCode and scripted adapters |
| `opencode/` | HTTP client and adapter for `opencode serve` |
| `checkpoint/` | Shadow-git snapshots and restores |
| `controller/` | What a run is made of: scoring, failure signatures, the tamper guard and the evidence (`shared.py`), the run's models, and the prompts for the coding agent. The loop itself is `graph/` |
| `graph/` | The run loop as a LangGraph graph that can wait for a person, stop and resume: state, nodes, routing, the compiled graph, `GraphController` |
| `evidence/` | Run directories, `report.html`, `result.json` |
| `github/` | Commit status and job summary, the REST client, the pull-request hand-off, the issue flow |
| `llm/` | Provider catalog, model discovery, provider clients, structured-output parsing, chat models with tools (`chat.py`) |
| `crew/` | Contexer's own agents: the loop (`base.py: run_agent`), transcripts, the Intent agent (`intent.py`), the Planner (`planner.py`), the Tester (`tester.py`), the Challenger (`challenger.py`), the Diagnoser (`diagnoser.py`), Triage (`triage.py`), the Reviewer with the Referee (`reviewer.py`), the Prover (`proofs.py`) and the Checker (`review_check.py`); prompts in `prompts/` |
| `intent/` | The intent store: what each feature should do, in the project (`.contexer/intent/`) |
| `skills/` | The skills store: what Contexer learned about operating the app (`.contexer/skills/`) |
| `browser/` | A browser an agent operates: the tools (`tools.py`), the recording of what it did (`recorder.py`), and freezing findings into checks and replaying them (`freeze.py`) |
| `config/` | Environment settings, `contexer.toml`, per-user settings in `~/.contexer` |
| `workflow/` | Goal-to-checks compiler (`criteria.py`), repository inspector, static file server |
| `bench/` | The seeded-bug benchmark: the gate suite (`runner.py`), the tester suite (`tester.py`), the repair suite (`repair.py`), the reviewer suite (`reviewer.py`), the agent suite (`agent.py`) and the draft suite (`draft.py`) |
| `demo/` | The `contexer demo` todo app and its contract |
| `procutil.py` | Process trees that are always stopped together |

Runtime dependencies: `typer`, `rich`, `openai` (the OpenAI-compatible
client), `pydantic` 2, `python-dotenv`, `httpx`, `playwright` (≥1.49, for
`Locator.aria_snapshot`), and for the agents being built on top of 0.4 (see
[agentic/architecture.md](agentic/architecture.md)) `langchain-core`,
`langchain-openai`, `langchain-anthropic`, `langgraph` and
`langgraph-checkpoint-sqlite`. Python 3.11 or newer. The
drafting client for Anthropic is plain `httpx`; the `anthropic` package is
there only because `langchain-anthropic` needs it.

## 4. Data model

### Files in a project

```text
<project>/
  contexer.toml                     optional settings (§16)
  .env                              optional keys and [auth] secrets (never committed)
  .contexer/
    .gitignore                      commits contracts/, intent/ and skills/; ignores the rest
    contracts/<id>.json             contracts (commit these)
    intent/<feature>.md             what the feature should do: goal, behaviours, corrections, assumptions
    intent/<feature>.checks.json    its checks: drafts, and the ones a replay confirmed
    intent/index.md                 the list of features
    skills/<name>.md                what Contexer learned about operating the app (advice)
    runs/<run-id>/                  evidence for one verify or run (§13)
    shadow.git/                     private snapshot repository (§10)
```

### Contract (`contract/models.py`)

```json
{
  "version": 1,
  "id": "todo-basics",
  "goal": "Users can add, complete and delete tasks, and the remaining count stays correct",
  "summary": "...",
  "criteria": [
    {"id": "complete-decrements", "description": "Completing a task lowers the remaining count",
     "verification_method": "interactive_test",
     "check": {"steps": [...], "expect": [...]}}
  ],
  "source": "llm | rules | user",
  "created_at": "2026-10-15T10:00:00Z",
  "approval": {"by": "murtuza777", "at": "...", "sha256": "40740b37aeef..."}
}
```

- **Hash** (`content_hash`): SHA-256 of canonical JSON (`sort_keys`, compact
  separators, `ensure_ascii=False`) over `goal` and each criterion's `id`,
  `description`, `verification_method` and `check` (by alias, nulls
  excluded), and over what the checks leave out (`unchecked`,
  `unobservable`, `narrowed`, `unused_fields`) when there is any. `summary`, `source` and dates are not hashed.
- **Status**: `draft` (no approval), `approved` (hash matches), `modified`
  (approved, but the content changed since). A modified contract never runs
  as approved.
- **Ids**: `slugify` keeps up to 6 words without stop words (`"contract"` if
  none); `ContractStore.unique_id` appends `-2`, `-3`. A second draft of one goal is numbered, never
  written over the first. Only proven verdicts gate, plus judged ones when
`[gate] judged = "block"`. No command gives the verifier a model today, so a
criterion with no check is always `heuristic`: advice by default, and under
`block` undecided, which ends the gate "needs action" (exit 2) and names the
criterion. `verify` and `replay` take the policy from `--judged`, then from
`[gate] judged`.

Gate outcome (`gate/decision.py`), most severe wins: `error` (the app or a
step of Contexer failed) > `fail` (a gating check refuted) > `needs_action`
(anything unverified, a draft or modified contract where approval is
required, or a contract with no gating results) > `pass`.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | pass / run succeeded |
| `1` | fail: a check was refuted / run ended on failing checks |
| `2` | needs action: unverified checks, draft or modified contract, budget or time used up, tampering, not approved |
| `3` | error: the app or the agent could not run, a pull request could not be prepared, no free requests left, or Contexer itself failed (`internal_error`) |
| `130` | stopped with Ctrl+C |

## 5. The check language

Defined in `verification/checks.py`. A check is a list of steps then a list
of expectations (`expect` needs at least one), run in a fresh browser.

**Targets** (`Locator`): exactly one strategy of `role`, `text`, `label`,
`placeholder`, `test_id`, `css`. `name` only goes with `role`, and `role` must
be an ARIA role. Aliases: `selector`→`css`; `testid`, `testId`, `data-testid`
→`test_id`; roles `a`→`link`, `input`/`textarea`→`textbox`,
`select`/`dropdown`→`combobox`, `image`→`img`, `nav`→`navigation`, `h1`–`h6`
→`heading`. A `role`+`name` target also matches a role element whose visible
text contains the name; the first visible match is used (at most 20 scanned).
The words of a name may sit in neighbouring elements, where the page's own
text has no space between them (`runner.py: _spelling`, #313): "A First
message" is found in `<b>A</b><span>First message</span>`. A name with no
space where one element ends is found too, inside one run of inline text and
when the character on either side is no letter, digit or dash ("08:00, every
day" in "08:00" and ", every day", #349). Two letters or digits are never
read together over such an end, and two cells or blocks never at all: "Item
10" is not in "Item 1" and "0", nor "Balance -5" in a row of "Balance", "-"
and "5". A name found in pieces that ends in a number is the whole number:
"$1" is not in "$1,200", nor "$5" in "$5" and "0" in one line (it is in "$5"
and "2 left"). A piece ends where an element begins or ends; text nodes side
by side are one, as a person sees them. The pieces hold the label of an
`<input type=submit>` and an open shadow root, and no scripts or styles.
Inside a `within` an expectation reads names the same way (#415). A step does
for a list item, a row, a cell, an article or a tree item, and never for what
is pressed: it acts at once, and "Save", "3" is often another button than the
"Save" still to come. A page that cannot be read raises, and the check does not
pass: that a name was not found is a proof for `hidden`.

What an element says is what a person sees of it (`says.py`, #413): not what
a closed dropdown in it offers, but the option that is chosen, and not a part
that is not drawn (`display: none`, what a closed `<details>` holds). A text that is only
for a screen reader counts. So a row "Lunch" whose dropdown offers "Rent" is
not the row "Rent", and the evidence says "only an option of a closed dropdown
in listitem "Lunch" says that". The driver's own text search reads all of it,
which is why this is a selector engine of its own, like `rows.js`. `text` is
the browser's `innerText`, which gives every option: with a closed dropdown in
the element, it is put together the same way with the chosen one alone (#455).
A dropdown itself is still called by all it offers, because many have no other
name. A button is called by its tooltip too (`visibility: hidden` until the
mouse is over it), and one that shows no letter (an icon) by all the words it
holds. An element that holds others of its own role (a list item with a list in
it, an `article` in an `article`, a tree item) is their group (#414): it says a
name when its own words, a label or a field of its own do, not when only one of
the others does. So a "Milk" under "Dairy" is one `listitem "Milk"`. A group with
no words but those of its buttons is found as before, because it is as well a
card whose fields are list items; a button in its heading is its name. A table
or a list for the layout only (`role=presentation`) holds no items, an item
without a box is not taken out of its group, and a button in a card that is
itself pressed is no item of a group.

A step that clicks `button "Edit Car loan"` may mean the "Edit" in the row
"Car loan" (`instead.py`, #435): pages label the buttons of a list that way,
and a draft writes one that is still to be built the same. A name that comes
late is the one meant, so this is asked only when the step's whole time is
over and nothing has the name, not even hidden. The name is then read as a
control and a row at each of its spaces, and exactly one reading has to fit
one row and one control in sight. The control has to be the row's own
(`rows.py: owns`): the block it stands in says nothing but buttons that the
other rows have too, or that say the row's name. "12/2026 $200 Edit" in a loan
is the "Edit" of a payment, and "4% Edit" in a block of its own looks the same,
so neither is pressed. Nor is one while another page is on its way, or on one
that came while the step looked: the step begins anew there, with all its time.
What the check then expects of that name is read the same way (#437). Nothing is
called "Edit Car loan", so `hidden` or a count of none held for nothing, with the
button still there. Now that button is gone when its row surely has none, when the
row itself is told to be gone, or when the page has no such button at all. Else
it is there, or the page does not tell. The row is found again as the `item` under
the heading it stood under, without the count in it ("Saved loans (3)"). `visible`
is read so only when that is sure. Once something has the whole name, that is what is
meant; for `hidden` something in sight, and not a button in a closed dialog. The
control is looked for by all of its name, as it was pressed: "Buy" that became "Buy
again" is gone, and a "Pay later" beside "Pay" was never meant. A row that left its
list may stand in another one. So while a control of that name may be beside the row's
name there, the page does not tell (`_went_with_it`). Nor does a page without that
heading: the same button may be of something else there.
A step can also say the item itself, `button "Pin q3 alpha"` in the listitem
"q3 alpha" (#589). Then the name is read in one way only, the end of it has to be
the item's whole name, and the control is looked for in that item. Where no line of
the item is its name ("q3 alpha: 4%"), what is found has to be an item of a list
whose one text is that name, alone or with a colon and a number after it, or that is
labelled with it, with the control right in it or in a box of its own, no field, and no
other link, button, choice or picture that says a word of its own: beside a link "Oat
drink", "Milk" is the kind of that item. This matters since
a check finds an item by a part of its text, and one that deletes "Milk" would
pass by deleting "Oat Milk". The "Cancel" of a dialog "Order" is no "Cancel order".
What `changed` compares with is read again right before
the press, because the page went on while the step waited. The evidence says
what was pressed. An expectation is never read this way: "Edit Car loan" is
not visible on a page that says "Edit".

A text is found as a part of any text, so "Resolved" is hidden fails on a button "Mark as resolved". Where the
check itself expects to see that button in the same place, its name is not read as the word (#603): what is left
of the text a person sees there must not have it.

A longer name also stands for a shorter one that is expected to be gone
(`hidden`, or a `count` with `max: 0`): beside "Save profile and spending",
`button "Save" is hidden` fails after the form with "Save" was closed (#346).
That cannot be left out by code. "Delete" goes with its dialog too when the
delete did nothing, and "Delete Milk" is what says so. The replay notes
before each step what holds the name, and the outcome is marked
(`ExpectationOutcome.held_before`, `runner.py: _held_before`) when all of
this was seen: something called exactly that was in sight before a step and
is gone; what holds the name now was in sight before the first step, called
the same, though the page may have drawn it anew; and no step acted on one of
them, in it or around it. For a `count` no step may have acted on the one
called exactly that either: after "Clear list" and "Delete", a "Delete Milk"
is a row that was not deleted. A `goto` to another address starts over. One to
the same address does not, but what was gone just before it and is back after
it is no older element: that list was never saved. The evidence then says "button "Save profile and
spending" holds that name, and it was there before the check's steps", and
the check is one in doubt (section 9). Without the first condition a search
that hides nothing would be doubted: an item's text is always longer than the
part of it a check names.

A check can say which one it means: `{"kind": "hidden", "target": {"role":
"button", "name": "Save"}, "exactly": true}`. It then passes where the failure
would have been marked, and in no other case: a "Save" that is still there, one
that was renamed, one that was never there and one that is back after the page
is opened again fail as before. The evidence says that nothing is called
exactly that any more, and what still holds the name. It belongs to `hidden`
with a role and a name on the whole page, and to nothing else. It is part of
what a person approves; a contract without it keeps its hash.

A `click` on a role and a name on the whole page can say the same: `{"action":
"click", "target": {"role": "button", "name": "Save"}, "exactly": true}`. The step
waits for a button called exactly that then, and does not take the "Save loan" of
another form for it (#501).

A target may say what it is inside (#308): `{"role": "button", "name": "Mark
applied", "within": {"role": "article", "name": "Card 2"}}`. `within` is
another target, one level deep (a `within` in a `within` fails validation),
and it names ONE element, in which the target is then looked for by the
rules above. It is read on a step's target and on the target of every
expectation that has one (`visible`, `hidden`, `checked`, `unchecked`,
`text`, `value`, `attribute`, `css`, `order`). The line a person approves
says it: `click button "Mark applied" in article "Card 2"`. How the one
element is found (`verification/runner.py: _within`): an element a person
can see that is called exactly that, then one that holds the name as whole
words, then one that is in the page unseen; at each of these, one element is
taken and several are refused, never chosen among.

- None: a step waits for it as it waits for a target, then fails as blocked
  with `no article "Card 9" on the page to look in`, and `missing_target`
  and `near` are about the scope. An expectation fails with `<no matching
  element>: no article ...`; `hidden` holds, because what is inside nothing
  is absent, and its evidence says so.
- Several: the step, or the expectation (`hidden` too), fails with
  `listitem "Atorvastatin 20 mg" matched 2 elements on the page; "within" has
  to name one`. `CheckResult.several` says where at most three of them are:
  `the first under "Today's medicines", the second under "Current medicines"`
  (`near.py: places`, #376): the heading a person reads each under, and the
  name of the list or section it is in when that is another text. A heading
  inside another card or section than the element's own is not taken.
- One: a target that matches several elements inside it uses the first, and
  the evidence says `matched 2 elements in article "Card 5"; the first was
  used`, with where they are as above. A target missing from it is compared
  with what that element holds (`near.py`): `no button "Archive" in article
  "Card 2"; closest in it: ...`.

A step names that element afresh at every look, for as long as it waits
(#372, `runner.py: _Looks`). A page draws a row anew after a save or a
refetch. A step that had looked the row up a moment earlier waited in the
one that was gone until its time was over, and a correct page failed.

- The time is what it was: the action timeout for the element to come, and
  from then on one action timeout for all the rest, however often the
  element is drawn anew. A cold dev server is slow at both, the row and the
  page its link opens, so the second does not get only what the first left.
- Nothing is done twice. A step acts on one very element, taken after
  everything it reads first, and looks again only when the driver says that
  this element had left the page before anything was done to it. A time that
  ran out says no such thing: the click may have gone through and its page be
  slow to open. A box is clicked once, and is then read until it is as
  wanted or the time is over, one that is drawn anew in the row as it is drawn
  now; the driver's own `check` clicks a second time when the first click drew
  the row anew with the box not ticked yet. A box that is as wanted already is not clicked, so
  it may be locked. A box in no row is ticked the same way (`_click_box`, #387),
  and only one that had its click is said to have been clicked (`_Unticked`).
  The element that was clicked is the one that is read, as long as it is on the
  page: its name may say what the next click does ("Unselect row"), and another
  box may have the old name now. A box that the app hides and draws with its
  label is clicked on that label (`drawn.py`, #517), in the middle or the
  nearest place that no link or button in it has for itself. A box in sight that
  something else lies over is not: a person cannot click it either. Nor is a
  label that nobody sees, or one whose middle is covered. Where nothing that has
  the name is in sight itself, a box whose label is in sight counts as seen, for
  a step and for `checked` and `unchecked` (`_in_sight`).
- A look may fall between two states of the page. Several elements are waited
  on for a third of the action timeout, then refused as above; one of several
  is acted in once it has been alone for 0.3 s, unless it is one of the two
  kinds below.
- An element that goes away while the step waits is not replaced by a longer
  name that stood beside it: not "Milk" by "Milk shake" when the app drops
  the item it had just added. This holds when the one that went was called
  just the name, exactly or as a text of its own beside a button or a price.
  A target seen under its exact name is not replaced by a longer one either.
- Of several rows of one list that the name fits, the one that is left is
  refused, whatever took the others away: `listitem "Milk" matched 2 rows of
  one list, and one is left; write the whole name of the one that is meant`.
  A wrong app that drops "Milk (1)" beside "Milk shake (3)" would otherwise
  have the step go on in the wrong row. So is "Loan B" for a check that says
  "Loan", when a filter leaves it, and one of two rows with the same words.
  Rows of one list have the same parent, or are in list items or table rows
  that have. Rows are told apart by what they say: one that says something
  else after it was drawn anew counts as new.
- For an item `under` a heading (#350) only the items under that heading are
  looked at for this. The same words twice in another list say nothing of it.
  When the one that is left there is refused, the check is in doubt, as with
  two of them.
- What is no row of that list may come and go: under a dialog titled "Edit
  Car loan", or beside a message that names it, the row "Car loan $8000" is
  the one meant once the other is gone.
- A right row can still be refused for its longer name: over a row whose text
  says more ("Car loan, due on the 5th"), a form titled just "Car loan" is
  what the step sees first, and when the form closes the row is taken for
  another item. A row with "Car loan" as a text of its own is not.
- What covers an element is left to the driver, which waits on that element.
  A page that hides the covered row and shows another in its place, or uses
  its element for another item, is still read wrongly in that wait.
- An expectation looks its element up at every read (every 0.1 s). The value
  `changed` compares with is looked up in the same way before the first step
  that acts, until it is there (section 6).

Where `within` is written: for a `count` it stays beside the target, where it
means every element it matches (below); one written in a count's target is
moved there. For every other kind, and for a step, one written beside the
target is moved into the target. Given in both places it fails validation,
so a contract holds it in one place and hashes one way. A contract with no
`within` serialises and hashes as before (`exclude_none`).

An item of a list may be named with the heading it is under (#350), for a
page that has one of that name in two lists: `"within": {"role": "listitem",
"name": "Atorvastatin 20 mg", "under": "Current medicines"}`, read as `click
button "Stop" in listitem "Atorvastatin 20 mg" under "Current medicines"`.
`under` is a key of a `within` whose role is `listitem`, `row` or `article`
and that has a `name`; anywhere else it fails validation. It is the whole
text of a heading (`h1` to `h6`, or `role=heading`), spaces aside. What holds
of the item (`verification/under.py`, as XPath, so that it is asked of the
page anew each time and a row that was sorted, renamed or drawn again is
found by its name and its heading, never by its position):

- One heading says that. Of two, a hidden one counted, none is chosen.
- It is the last heading before the item, whatever the levels: a list under
  an `h4` in an `h2`'s part is under the `h4`. A heading inside another item
  is that item's own.
- Both are in the same section (`section`, `article`, `main`, a dialog, a tab
  panel and the like), and the item is not inside another item there.
- No other text stands between them, outside items and outside the block the
  heading is in. It may be the title of another list, written as no heading:
  with "Current medicines" empty and not drawn, "Stopped" and its list come
  next. A line of description in that place cannot be told from a title, so
  such a page is refused too.
  Let pass, up to the first item after the heading, are one `<p>` that counts
  ("37 symptoms logged in the last 7 days.") and the label of a field that is
  there, such as the box that filters the list (#612). The first version let
  every sentence pass: "0 logged this week.", "You are all caught up!" and the
  same in German then stood for an empty list that is not drawn, and the entry of
  the next list was read as one of the heading's. What is left: a count or a
  field, a list that is not drawn, and the next list with no title, or with such a one.
- The block the heading is in has no other heading: two headings in a row over
  two columns say nothing of either column.
- No table row before the item titles a group: one cell across several columns.
- On the screen no other heading stands above the item where this one does not
  (`under.py: OTHER_ABOVE`): in a grid of two headings and then their two lists
  the first list comes after both, and it is the first heading's. An item in
  it is not read under the second, and one expected under the first is in doubt.

The heading and exactly one such item have to be in sight, and what the
target finds in it may not be in an item inside it. When an item on the page
is called exactly the name, or has an element that says exactly the name,
only such items are looked at: "Atorvastatin 20 mg XR" is not taken for one
that moved to another list, and does not stand in the way of it. A row that
says "Atorvastatin 20 mg (tablet)" beside another list's "Atorvastatin 20 mg"
is refused for the same reason, and has to be named by more of its text.

When no item under the heading has the name as it is written, its items are
read box by box (`runner.py: _in_boxes`, `says.py: apart`, #400): a grid of
"08:00", "Milk" and a button is "08:00MilkSkip" in the page's code, and the
pieces are read only when the name is nowhere on the page (above), which
another list with a plain "Milk" prevents. A row is taken when an element in
it says exactly the name, with nothing glued to that. Two pieces are apart
when they are in different blocks, cells or boxes and the screen shows a gap
of about a space, or another line, between them: a flex row without a gap
shows "Room 1" and "2" as "Room 12". A name that is only a part of a piece
("08:00 Milk" in one text before a button), or is in two boxes, is refused as
before. So is one of two such rows, also when the other has gone while a step
waits. How the item was first found on the page, as written or in boxes, is
how it is looked for until the check ends: an app that drops the one row does
not have the check go on in another. A `within` without a heading is not read
this way: nothing tells there which list is meant.

An item can be named whatever its role (#437): `"within": {"role": "item",
"name": "Car loan", "under": "Saved loans"}`, read as `click button "Record
payment" in the item "Car loan" under "Saved loans"`. `item` is no role of a page.
It is for a `within` alone, and always has its `name` and `under`. What it
finds (`runner.py: _item`, `anyitem.py`):

- One `listitem`, `row` or `article` under that heading by the rules above,
  when it, or an element in it, says exactly the name. A longer name alone is
  not taken.
- Else the block that surely is the row's by `rows.js` (decision 0007). Where
  both are found they have to be one: if the list item is a part of the row, the
  row is meant, and if they stand apart, neither is.
- Else nothing. The page is asked with what it told before the step, so a row
  that was deleted is told to be gone, and the check fails. A list that is
  loading, empty or not drawn, two rows of that name and two headings of that
  text are "the page does not tell": no pass and no repair (`not_told`).

A heading may count its rows, and a step changes the count. One in brackets, a number
behind the words, or one before them when no heading says it otherwise, is no part of
what the heading says (`rows.js: headingSaying`). A list item that is found by its role
still needs the heading as it is written. What a draft or a step keeps of a heading has
no count: none in brackets, and no bare number that is how many rows there are. "Week 7"
is a name. "2 loans" and then "1 loan" are two texts, and the page does not tell.

What surely is a row's is less than what a person sees as the row. So that
something is *not* in the item (`hidden`, a `count` with `max`, a list's
`order`, `changed` by being gone) holds only when every element like it on the
page is told to be in another row, and the item is still found after that. What
is in the item stands by itself. All of them are asked about in one question
(`rows.py: holds_each`), so a long list is told as a short one. What a person
sees and no role does counts too: a library sets `aria-hidden` on the page, or
makes it `inert`, while its dialog is open, and a lookup by role then finds no
button in the item. One that is in sight there is not gone, and not told. Nor
is one in a slot that the list draws after a list item or a table row, and that a
step filled.

A row whose line grew in a step ("Atorvastatin 20 mg 12 left") is found again
(`grown.py`, #489). When a check finds a row under its heading and no other
item there has the name in it, what the row says is kept. Later one item
there with the name in it is that row when it still says all of that in the
same order, more or not; also after the page was opened again. Words with a
digit do not count, and neither do those of buttons and fields: a count or a
date may have changed, and "Save" becomes "Saved". A row that says only its
name and has no control is not kept, for "Milk removed" would read the same.
It is not known from another list: "Buy milk" that did not move to "Done" is
still not "Buy milk twice" there.

Whatever fails, the step does nothing (blocked), and the
expectation fails with the reason, whichever kind it is: `hidden`, a `count`
with `max: 0` and `changed` do not hold because the item is gone, as `hidden`
does with a plain `within`. So a check cannot say "it is no longer in this
list" this way; an item that moved is read under its new heading. A list
whose title is no heading cannot be named, and neither can one whose heading
changes with the data ("Current medicines (3)").

What it reads wrongly: a next list or group whose title is an `<li>`, is a
table row whose one cell spans nothing, is only the `aria-label` of the list,
or is plain text in the heading's own block. Code sees one list under one
heading there. So it does in a grid of two titles and then their two lists
when the first title is no heading: the first list is read under the second.
And when the item is on the page no more, another one under the heading that
mentions it ("Bisoprolol 5 mg, not with Atorvastatin 20 mg", or a message in
a list, "Atorvastatin 20 mg stopped") is taken for it, as with a plain
`within`.

A page that has the heading and does not tell the item (`runner.py:
_not_told`, `not_told` on the outcome or the result) may be a right one,
so the check is one in doubt (section 9) and never a repair: a coding
agent asked for it would rearrange the page. With no such heading on the page
the failure is an ordinary one, because the check names what the app has to
show. So it is when the page tells that the item is not there
(`_told_elsewhere`): "Stop" was pressed, and the medicine is still under
"Current medicines", or nowhere. Then no item has the name, hidden ones
counted, or each that has it is in sight and under another heading by the
rules above, one that is no lower than ours: an `h4` may be a part of our
`h2`. An item our heading is the last one before is in doubt, whatever is
between them, and so is one that is hidden. A step that is refused says why
to the person who reads the draft (`near`), and is not sent back to the
drafting model: it has a `refused_item` and no `missing_target`.

A key of a target that the language does not have (`exact`, `nth`, `inside`)
fails validation by name, in a draft too: `"inside" is not a key of a
target: its keys are ...`. A target's keys say which element is meant, so one that is
dropped changes what the check does: a live draft scoped every click to its
card, the key was dropped, and the approved contract pressed the first of
several identical buttons. A drafted check with such a key goes back to the
Intent agent in its one round for checks that cannot be used, and is left
out and named to the person (`dropped`) when it comes back the same; it is
never kept with the key taken out. A contract file with one is refused when
it is read, as before (`contract/keys.py`), `within` now being a key it
knows. A key that is a note (`_comment`, `$schema`, `//`) is read past.

**Steps**: `click`, `fill`, `press`, `select`, `check`, `uncheck`, `hover`,
`wait`, `goto`, `accept_dialog`, `dismiss_dialog`, `request`, `upload`.
Target required for click, fill, select, check, uncheck, hover, upload; value
required for fill, select, press, wait, goto, request, upload. `wait` is
whole milliseconds up to 10,000.

`upload` sets a file input to a file that is already in the project:
`{"action": "upload", "target": {"label": "Choose a file"}, "value":
"tests/fixtures/report.pdf"}`. The value is the file's path from the project
root, with forward slashes. It is refused when the contract is read, before
the check opens the page and again when the step runs if it is absolute, has
a drive letter, a `..` part, a `${NAME}` or an address in it, resolves
outside the project (links are followed), names a secret or local data
(`checkpoint/shadow.py: left_out`: a secret file by `secretfiles.py`, such as
`.env.production`, `.npmrc`, `deploy.pem` or anything under `.git/`, and the
snapshots' `DEFAULT_EXCLUDES`: `*.db`, `node_modules/`, ...), names a file
the repository ignores, is not a regular file, or is over 20 MB (`verification/uploads.py`); the check is
then blocked and nothing is sent. The input may be hidden (`sr-only`,
`display: none`): the target can be the input, its label (`<label>` around
it or `for=`), or a button whose click opens the file chooser. A target that
is none of these is blocked as "not a file input". The file is read once and
those bytes are what the browser gets; the evidence names the path and the
size, never the content. A replay knows the project folder through
`VerificationSession`; a runner with none refuses the step, so the Tester
and the Intent explorer, which act through their own runner, cannot upload.

`request` asks the app one thing over HTTP: its value is a method (`GET`,
`HEAD`, `POST`, `PUT`, `PATCH`, `DELETE`), a space and a path of the app
(`GET /api/notes`). It is sent by the browser context's own client, so it
carries the session the check has: signed in when the check is, signed out
with `"login": false`. The value takes a path and nothing else: no host, so
it cannot leave the app under test, and no `${NAME}`. No body or header can
be set. A redirect is reported as the status it is, and not followed.

**Expectations**: `visible`, `hidden` (with `exactly`, above), `checked`, `unchecked`, `count`
(`min`/`max`, and `within`), `order` (`by`, `direction`, or `before`), `text`, `value`,
`attribute`, `css` (`property`), `url`,
`title`, `no_errors`, and for the answer to the last `request` step
`status` and `body` (the first 100,000 characters; `equals`, `contains` or
`matches` only). Comparators, ANDed: `equals` (exact after whitespace
normalisation), `contains` (case-insensitive), `matches` (regex), `changed`
(differs from the value read before the first step that acts, section 6).
`attribute "checked"` is rewritten to `checked`/`unchecked`.

A field that a kind does not read, such as `contains` on `visible` or on
`count`, is refused by name in a check nobody has approved (#427): the check
would pass whatever it says. The message names the kind that reads it. A draft
goes back to the drafting model with it, the Tester gets it as an error, and
`contract approve` refuses the contract. A contract that was approved with one
before still loads and runs, so no run and no merge gate stops; each line of
that expectation, in the report too, ends `(not checked: contains "Bread")`
(`verification/checks.py: DRAFTED`).

A key that an expectation, a step or a check does not have is refused in the same
places (#498), and in a draft that a person edited in the comment of an issue. A live
draft had `"negate": true` beside the error a form must not show when it opens: the
word was dropped, and a person was asked to approve that the error is shown. The
message names the keys there are, and for a "not" the kind that says it (`hidden`,
`unchecked`); `"negate": false` is what the kind says already and is let through. So
are a note (`_why`, `comment`, `reason`) and a key with `null`, but not a "not" written
as a note (`$not`). `contexer contract draft` asks its model once more for such a check
too, and leaves it out when it does not come back right. An answer that only leaves the
"not" away is not right: that is the check that said the opposite (`lost_its_not`),
unless its kind says "not" by itself. In 136 different checks of the live runs that were kept, `negate` was the
only such key, so this costs next to no round. What was saved before loads as it did.

An option of a select is never `visible`: while the list is closed the
browser draws no option, and it draws an open list outside the page. To
say a select offers an option, count it: `{"kind": "count", "target":
{"role": "option", "name": "Company Z-A"}, "min": 1}`. A count needs
nothing to be seen and no step that opens the list, and it is 0 until the
option exists (`tests/test_not_visible_reason.py` runs it on a closed
select). The name is matched as a part of the option's text, like every
`role`+`name` target. To say what choosing the option does, `select` it by
its label and expect what the page then shows.

`order` says a list is sorted: `{"kind": "order", "target": {"test_id":
"company"}, "by": "text", "direction": "ascending"}`. The text of every
element the target matches and a person can see (a hidden copy is left out)
is read in page order, or one attribute of each with `"attribute":
"datetime"`. `by` is `text` (the default: no case, spaces normalised,
compared character by character and not by a language's alphabet), `number`
(the first number in each item: `$1,200.50`, `3 left`) or `date`
(`2026-12-01` with or without a time, `1 Dec 2026`, `December 1, 2026`;
never `01/12/2026`, which reads two ways, and no time zone). `direction` is
`ascending` (the default) or `descending`; `asc` and `desc` are read as
those. Neighbours that are equal are in order. It fails on fewer than two
items (`only 1 matching: an order needs at least 2`), because an order of
one item holds for any app, on an item with no number or date in it, and on
the first pair out of order, which the evidence names: `out of order at item
3 of 4: "Zeta Ltd" then "Beta Labs"`. It takes no comparator, `min` or `max`.

With `before` an `order` names two items and says which comes first (#579):
`{"kind": "order", "target": {"role": "listitem", "name": "q7 two"}, "before":
{"role": "listitem", "name": "q7 one"}}`. Where they stand is all that is
compared, so `by`, `direction` and `attribute` fail validation beside it, and
so do `before` on another kind, a `before` that is the target itself, and a role
without a name beside another item of that role in the same place: "any listitem
before q7 one" is every listitem, and no list passes it. The
line a person approves is `listitem "q7 two" stands before listitem "q7 one"`.
Both may have a `within`; one written beside the target is the place of both. Each
of the two has to be one element that a person can see, found as the element
of a `within` is: one called exactly that is taken before one that holds the
name, and several are refused. It retries like the others, and says what it
saw: `listitem "q7 two" stands before listitem "q7 one"` (or `stands after`),
`<no matching element>: no listitem "q7 one" on the page`, `present but not
visible: text "q7 one" (it is not displayed (display: none))`, `listitem "q7
two" matched 2 elements on the page; each side of "before" has to name one`,
`... is inside ...: neither stands before the other`, and `... are the same
element`.

What the app says about an item is not the item. Some draw a message ("Pinned
q7 two") as a list item too, so of several elements those in a live region are
left out (`aria-live` but for `off`, or the role `status`, `alert` or `log`).
One that is only there is not taken while the other item is on the page itself:
`listitem "q7 two" is only in a message on the page (a live region), which is
not the item itself`. When both are only there, the list itself is read out as
it changes, and nothing is left out. Two limits, both fail with `matched 2
elements`: a message that is no live region, and an app that shows a pinned item
twice, under "Pinned" and under "All". For the second, give the target a `within`
that names the list, or the item `under` that heading.

Before is what a person reads first on the screen (`verification/before.py`):
the higher one, and of two on one line the one further left, or further right
where the page is written that way. So an app that lifts a pinned item with
css (`order: -1`) passes, and a list that is drawn upside down
(`column-reverse`) with the pinned item first in the document does not; when
the two orders differ, the evidence says so (`on the screen; in the document
it comes before it`). Compared are the boxes of the two children of the
nearest element that holds both. The document's order decides where the
screen gives no one answer: one box lies over the other, or the one is higher
and the other further left outside a grid or a flex box, as in a list set in
columns. It decides too when one of the two, or a part of the page that holds
it, stays in sight as the rest is scrolled (`position: sticky`).

A board that deals one list out to columns side by side is read by rows. Read
one column after the other, the middle one of three came before both others in
an app that sorts nothing, whenever those two were in a column on its right. A
column is part of such a board when it holds nothing but cards; one with a title
or a name, or that is a list, is read as a whole, so pinned ones in a column on
the left are first. With cards of different heights the board can be read in two
ways: by which card
of its column each is, and by which starts higher. For cards placed by script
the two ways are the screen and the document. Where they differ, code cannot
tell: the expectation fails in doubt (section 9) and says `... stand in columns
side by side, and the screen does not tell which of them comes first`.

An `order` with `by` still reads the document's order, because
approved contracts were written with that.

"Pinned ones come first" is proved with three items: pin only the one added
second, and expect it before each of the other two. A list that nothing sorts
has it before one of them and after the other, whichever end new items go to
(`tests/test_one_item_before_another.py` runs it on an app that keeps its rows).

A `count` of a `text` does not count a control (a button, a link, a switch, a tab, a menu item, a label)
whose label only contains the text: "Applied" is not counted in a "Mark applied" button, and is in a button
called exactly that and in text outside a control (#307).

`within` on a `count` counts inside each item: `{"kind": "count", "target":
{"test_id": "posted"}, "within": {"role": "article"}, "min": 1, "max": 1}`
holds when every element `within` matches has between `min` and `max` of
the target inside it. As a plain `count` does, it counts elements in the
page whether or not they can be seen. It fails when `within` matches
nothing, and when it matches more than 200 elements (`MAX_WITHIN`: each is
one question to the browser). The evidence names up to three items that
broke it, by position, with the elements it counted there (up to ten, the
rest as a number) and the first 80 characters of the item's text: `item 2
of 3 has 2: strong "pin-state Al", span "Pinned" ("pin-state Al ...")`; a
failed `count` with no `within` names them too (`2 matching: p "Save A", p
"saved"`). A bare number does not say that one of two was the item's own
name (#321); where that is the only reason it failed, the outcome also has
`by_own_name` (section on checks no correct page can pass). A `within` with a name
is one item, which is how a mark on one card is said: `"within": {"role":
"listitem", "name": "Card A"}` (`tests/test_coverage_gaps.py` runs it
with the badge and without). `by`, `direction` and `before` on
another kind than `order` fail validation; `within` on another kind than
`count` is the target's own (above). Both retry like every other expectation, and what they saw is
masked with the rest of the result.

**Sign-in**: `login` unset follows the project (signed in when `[auth]`
exists), `false` runs signed out, `true` requires a signed-in session.

**Secrets**: `${NAME}` in step values (pattern `[A-Za-z_][A-Za-z0-9_]*`) is
expanded from the environment at run time; an unset name fails the check
before it navigates (`MissingSecretError`). Expanded values are redacted to
`••••••` (longest first, values of 3+ characters) in the failed step, the UI
snapshot, page and console errors and each outcome.

**Failure report** (`CheckResult.failure_report`): `[id] executable check
BLOCKED|FAILED`, what could not be performed, expected/actual for each failed
expectation, the first 3 uncaught exceptions, and up to 20 lines of what the
page offered instead. This text goes to the person and to the Diagnoser.

**The page is cut around what the check names** (`verification/pagecut.py`,
#376). The first lines of a real page are its menu and header. `cut_page` finds
the names of the step's target (the heading an item is `under`, what it is
`within`, then its own) as whole
words, also when neighbouring elements say a name together, and keeps up to
three places of each: the line itself, the heading above it, the row or card
it is in, then what is beside it, the nearest first. An element that is called
exactly so, with the target's role, comes before one that only holds the name;
a test id is shown where the element that reads as its text is, and always with
its own line. A line like `- ... (34 lines left out)` stands wherever lines are
missing and counts towards the limit. The words before the page say what it was
cut around and which name is "not in this outline of the page"; only when none
is there is the page shown from its start. The outline does not have what a
frame holds or an open dialog hides, so nothing is said of the page itself. And
nothing is said of a name when the tree could not be read, when `near` says that
the page has it unseen, or, for a test id or a placeholder, when the list of
them was cut. The runner asks for all of them, up to 100,000 characters.

The browser gives whole texts, up to 2,000 characters each. The result is
masked, and then the page is cut to 4,000 characters, the text beside a test id
to 40 and the name of a place in `several` and `ambiguous` to 60, so none of
these cuts goes through a secret. At most 200,000 characters of a page are
looked through, up to the end of a line and with its test ids, and of a longer
page the words say how far: "not in its first 187,000 characters".
`CheckResult.looked_for` holds the names with their roles, and `absent` those
that are not in the outline, for the shorter cuts of the repair prompt, Triage
and the Diagnoser.

**Several elements a check could mean.** A `within` that matches several
elements fails its step or expectation. `CheckResult.several` says where they
are, in a field of its own: `failed_step` tells one failure from another, and
a heading can hold a count or a time. For an element in a shadow root no heading
is named. The repair prompt, the fix request, and what the MCP server and the
stop hook say (`integrations/replay.py: verdict`) add, outside the page's text,
that each of them may be right and none is to be removed, renamed or hidden to
leave one (`near.py: LEAVE_THEM`). Of an item named `under` a heading nothing is
said there: `near` has why it is not one item, and the others of its name are
not meant. A page that may be right (`CheckResult.in_doubt`) is not shown in
`verdict`; of such a check a repair prompt has only the name (`graph/doubt.py`).

**The form a check has just opened** (#445, `verification/opened.py`). Of several
elements with the name a step uses, the first was always taken. On a page with
"Quick Add Loan" and an edit form, both with a field "Loan amount", a check that
pressed "Edit" typed into the first, and a right app was repaired. A script in
every page now notes, before each press of a pointer or a key, which controls
can be seen that could not be before. The one that came last, alone, is taken by
a step, and by a `value` expectation, when a field to type into came with it. So
"Save" and "Cancel" of that form count too, and a "Delete" in a new row does
not. When all came at once (a list drawn anew), or in a shadow tree, the first is
taken as before. So it is while the check is at work in the older form: it typed
into the older field right before the press that brought the new one (that press
added a row with a field of the same name), or typed there since the last press. The evidence says which one was used, and so do the repair
prompt and the Diagnoser's when the check fails: the app may be right.
Limits: a form that comes later than the next step looks is not waited for, and
nothing is told inside a `within`, which names its item.

An actual value is shown on one line, up to 120 characters. A `text`
expectation that failed shows up to 320 (`MAX_TEXT_SHOWN`), cut at a word,
and then says how long the whole text is: `"... Frontend Developer Globex…"
(of 1,240 characters)`. A card's text starts with its badges, and at 120
characters the part the check compared was cut off. The longer line still
fits the 400 characters a repair prompt carries of one value, and it is
masked like every other. An expectation with `changed` shows the value
before and after at 120 characters each.

## 6. Proving checks in a browser

### The row a check means (`verification/rows.js`, `rows.py`)

"The row named Car loan, under Saved loans" is how a person says which of
several buttons is meant. One script finds it (#350, #351, decision
[0007](decisions/0007-one-rule-finds-the-row-a-check-means.md)). The check
language asks it for an `item` (#437, `anyitem.py`), and `CheckRunner` for a step
whose target no element on the page is called (`instead.py`).

| Python (`rows.py`) | Answer |
| --- | --- |
| `resolve(page, RowName("Car loan", "Saved loans"))` | `one`, `missing`, `several` or `untold`, with a reason |
| `holds(row, element)` | `yes`, `no` or `untold`: whether a Playwright locator's one element is in the row |
| `holds_each(page, row, elements)` | How many of any number of elements are each of these. The page is read once, and not once for each |
| `heading_of(page, row)` | The heading under which a row that was named without one is found again, or '' |
| `owns(row, control)` | Whether a control surely is the row's own, and not that of a payment or a file in it. A row alone has no other to compare with: its buttons are taken for its own, a link beside the control is not |
| `row.selector()` | For `page.locator`: the block that surely is the row's, or nothing when the row is not told. Clicks, waiting and names stay Playwright's |
| `row.after(resolved)` | The same row for the next question, with the names its list had when it was found |
| `inventory(page)` | The page as headings, their rows and what is in no row. A row has a name only when `resolve` finds it again by that name; at most 30 rows of a list, and how many more there are |

`untold` means that the page can be read in two ways. It is no "no": a
caller must not pass a check on it, nor start a repair.

1. **Heading.** Exactly one heading in sight says Y (a count behind it is
   allowed, and in brackets only when Y ends in a number: "Order 100" is not
   "Order 1001"), and it is the last one before the row, headings inside other
   rows aside. A list that is empty is often not drawn, so nothing between them
   may begin another list: a short text or one that ends in a colon, an empty
   list, a label on a block around the row, a list of another template, a row
   of column titles that says other ones than the first. A
   sentence is a description, but no second one may follow it. A row above X
   is none of this when it has a button of X's row, or says a text in the same
   cells of the table; a row in another state is refused, because a title with
   a count and a button looks like one. A heading that has a list or boxes to
   tick in its own block, as in a sidebar, is not the heading of what stands
   beside that block.
2. **Name.** A whole line of the page says X: one text, or neighbouring texts
   in one line read together. "Car loan B" does not say "Car loan", and "Anna"
   with "Maria" below it does not say "Anna Maria". Signs that look alike are
   one: an accent of its own, any dash, a space or a hyphen that does not break
   the line, marks that nobody sees.

   X has to be the first thing the row says: a manager in the third column
   names no row, and behind "Day 1" the block is a group that has only this
   row, with a button of its own. So a text, a button or the value of a field
   before X refuses the row, unless each row beside it says exactly the same
   there ("Name:"), or its own initials. A list that begins with a time or a
   number is refused for that, and is found by both together ("08:00 Aspirin")
   when they stand in one line.

   A second row that says X behind a badge ("New") makes X two rows, and so
   does a row in a row: neither is told. In a table another column is no second
   row. A button, a link or a tab that says X and nothing else is a row in a
   list of its own ("<li><a>X</a></li>"), and never beside other buttons or
   when a text follows that list: over a list it is a filter, and it stays when
   the row goes. What a toast, a menu or an option says does not count, nor
   what is folded, also by `max-height: 0` alone.

   When no heading is asked for, every other place that says X counts against
   the row, and the reason names them: `"Monstera 40 cm Water" under "Plants",
   "Monstera 40 cm 08:00" under "Due today"`.
3. **Row.** The blocks around the name that have another beside them: an item
   (`<li>`, `<tr>`, `<article>`, an item's role) or a block with a twin, the
   same class, the same fixed words and controls, names and numbers left out.
   The smallest one bounds what is the row's. The list ends at the next
   heading, and the title of a card with another such card beside it is none.
4. **A second name** in that block (a text that looks like the name, or one in
   a block with a control of its own) may begin another thing, such as a reply.
   Then only the part without it is told. The label of a field to type in is
   no name, and a block with a button that says the row's name is the row's: with
   "Delete Car loan" there, and "Delete Student loan" in the row beside it, the
   lines next to the name are the loan's though they are drawn like it (#437). But
   a button names the first of two things too ("Lions", "0 goals", "Tigers",
   "1 goals", "Goal for Lions"). So each of those lines has to say an amount
   ("Balance $8,000"), one in the words of the row beside it, and no two may say
   the same but for the number. Two names drawn alike in a plain block without a
   button may be two people.
5. **"Not in the row"** is told only of what stands in another row, when the
   list holds nothing but rows. A plain block is one only when it shares a
   button with X's row: a panel that opened below the row may be drawn like one.
   A row that was paid off has another button than the rows beside it. They are
   the other rows still when they surely were before the step, the list has the
   same names and no other block, and no button in them says X (#437). So they also
   are no other list when they stand between the heading and X; a title among or above
   them still is the sign of one. A slot that
   is drawn after each row and was empty has no name: filled, it is no other row.
6. **"No such row"** needs a heading, a list with a row like the others in it
   and nothing else, no group of rows among them (nobody looked into those),
   no line and no label of a picture that says the name, alone or with more, and
   nothing empty in the list or beside it (a wheel, a row that is not filled
   yet). Nothing may be folded, cut or drawn only while in view, and no control
   may bring more rows: in the line of the heading, over the list or behind it,
   or a tab that is not open. An empty field to type in and the footer of the
   page itself are none. An "Add" button looks like "Next", so most pages are
   refused here until the row was found once (rule 8). One row alone is not
   enough: it may be the one asked for, in another state.
7. **One row only.** It has to come right below the heading. Its texts are
   told. A button beside them may be the row's ("Edit") or the list's ("Add
   one"), in the same markup, so it is told only when it says the name.

8. **After a step.** A row that was found before (`row.after`) is `missing`
   when all the other names of its list are there, in their order, and nothing
   else is. The controls beside the list have to be set as they were: after
   "Show less", in another filter or with fewer rows on a page the others are
   there too. It is `one`, and a form, when fields stand between the same rows
   and one shows the whole name of the row, or a number of two digits or more
   that the row said while no field is empty. A form to add a row stands there
   too, and begins with "Member" or 1.
   A name is compared with all its pieces ("Report" and "2"). Another name,
   several rows gone at once, a wheel, a question or an error in its place:
   untold. So is a list whose only row was deleted.

9. **The outline** (`inventory`) offers less than the other rules would tell,
   because a check is drafted from it. A row in it has another like it beside
   it, or is an item that stands alone. A block that holds rows itself, a title
   ("To do:", "Day 1" over an exercise, a ribbon over the heading of a card), a
   header line that the table does not mark, a menu and a filter are none. The
   columns of a board are headings and not rows. A row has a name only when
   rules 1 and 2 find it by that name.

What is told falsely all the same is listed as `KNOWN` in
`tests/row_attacks.py`: two pages with the same markup and another meaning. Each
says what a check that is drafted on such a page would do.

The script keeps nothing between two questions. What was told before is in the
question, so it outlives a reload, and a Playwright error that quotes the
selector quotes those names and what stood in the fields beside the list, a
search for example. What is in a password field is not read.

The script is a selector engine that `browser/launch.py` registers with each
Playwright it starts, as a content script: it runs in Playwright's own world
of the page. What the page did to `Array.prototype` or
`document.querySelector` does not reach it, it leaves no trace the page can
see, and an answer in words comes back as the text of an element that is in no
document. A form field named `children` or an image named `body` would reach
it (they replace `form.children` and `document.body` in every world), so
elements are read through their prototypes. What a page can still do is show a
person something false, and then the rule reads the same.

Limits: a component's own tree (shadow DOM) and a frame are not read. When
the name is in an open one or in a frame of the same origin, "no such row"
becomes `untold`; a closed one and a frame of another site cannot be looked
into.

### CheckRunner (`verification/runner.py`)

| Setting | Default |
| --- | --- |
| headless | `True` |
| navigation timeout | 15 s |
| action timeout | 3 s |
| expectation timeout | 2 s (polled every 0.1 s) |
| settle after steps | 250 ms |
| waiting for a save before a page is opened again | 10 s |
| waiting for the page to be done before something is judged not to be on it | 10 s |
| traces | `off` (`on`, `on-failure`) |

- One Chromium per run; each check gets a new context (viewport 1280×800,
  HTTPS errors ignored), with the signed-in `storage_state` unless the check
  says `login: false`.
- `timeout_scale` multiplies the navigation, action and expectation timeouts
  (not the settle time).
- `before_each` (the `[app] reset`) runs before every check; a failure blocks
  that check as unverified, never refuted.
- A page that stops answering fails its check (`browser/stuck.py: answering`,
  #471). A script in an endless loop never gives the browser back, and
  Playwright waits for such a page without a limit, also in a screenshot that
  has one. So beside a replay, its evidence, a sign-in and the first look at
  the app, the page is asked for a sign of life every 5 s. After 15 s without
  one its context is closed, which ends every call that waits in it. While
  another page is on its way the browser answers nothing either, and that is no
  silence: it gets 90 s, and the reason is then the page that did not come. The
  evidence names the step that waited and the last step before it that did
  something. The result is an ordinary failure: it is replayed once more, and
  goes to a repair.
- Execution (`_exercise`): `goto` with `wait_until="load"`, run the steps,
  settle, then evaluate expectations. A missing or hidden target makes the
  check `blocked` with an ARIA snapshot of what the page offered; a target
  that was there but did not respond is a refutation.
- A `text` is what a person sees (`says.SEEN_TEXT_JS`, #565): an element that has
  words and is not drawn (`hidden`, `display: none`, a closed dialog) counts as
  one that is not there, before the steps too, with the reason "present but not
  visible". Whether it is drawn and what it says is one question, so a page that
  draws its list anew in between has no hidden text read. `value`, `attribute`
  and `css` are read of an element that is not drawn as well.
- What `changed` compares with (`_first_texts`, #420) is read right before the
  first step that is no `goto`, `wait` or answer to a dialog; when a check has
  no such step, after its last `goto`. Only a check with a `changed` waits for
  it: until the page has made no request for half a second, and then for an
  element that is not there, both within one expectation timeout. A button
  that did nothing passed when the text was read as soon as the first page had
  loaded: the list was not drawn yet, or the check was not on its page yet. A
  replay whose page is never quiet waits for quiet once, and not again on the
  pages after it: what a click shows for a second or two would be gone. Its
  element is then looked for during half a second more.
  - An element that was not there and is there after the steps has changed,
    also on a page the app went to (a link, a form, a new address): that is its
    answer. A text that was there is compared on such a page too.
  - When a check leaves its first page with a `goto`, that page is read first,
    once and without waiting. An element that was not there before the steps has
    not changed when the app is back at that address and it says what it said
    there: a Save that stores nothing leads back to the list too. When only the
    query or the `#` of the address differs (`/?saved=1`, or a search at
    `/?q=Milk`), or the page with the button had an element of that name too (a
    breadcrumb), code cannot tell, and the check is in doubt.
  - One that is gone has changed when six looks in a row do not find it, and
    none does within the expectation timeout: after a reload, or in a list that
    is fetched again and again, it is only not drawn again yet.
  - While the element is not there it gets one more look before each later
    step that acts, once that step's target is there, and `changed` compares
    with what it says then. The look waits for the target as long as the step
    would, and the step does not wait for it again. A text that is still the
    same at the end came up by an earlier step, and the last ones did nothing to
    it: "add, then close the drawer" is right, "open the tab, then press a
    button that does nothing" is not, and code cannot tell them apart. One that
    is gone again is as before the steps, so nothing changed.
  - After a `goto` to another address that comes later than that, a text that
    differs says nothing of the steps. Nor does one that could not be read
    before them: its `within` matched several elements, or it was no field yet.
    A `goto` back keeps the comparison.
  - What code cannot tell fails in doubt (`not_told`, section 9), also when its
    `equals`, `contains` or `matches` holds. The evidence ends with `nothing to
    compare with was read on this page before the steps`, with `an earlier step
    brought it up, and the steps after that changed nothing in it`, or with `the
    page the check came from said the same before the steps`. The failure is an
    ordinary one when `equals`, `contains` or `matches` does not hold, when the
    text should stay the same and the later page does not have it, and when
    another expectation of the check plainly fails.
  - A right app ends in doubt too when the text comes or changes before the last
    step of the check, or a step that acts comes before its last `goto`: "add,
    then the Cart link", an error shown on leaving a field and then "Create",
    "accept the cookies, `goto` the product, add". So does an item `under` a
    heading that was not there before the steps, and a sign-in that leads back
    to the first page, checked on the heading. Naming the text (`contains`,
    without `changed`) settles it.
  - A button that does nothing still passes beside a text that changes by
    itself: a clock, a list drawn later than the time above, a value that
    comes over an open connection, by a timer after half a second, or after a
    `goto` that changes only what is behind the `#`. It also does when an
    earlier step has the element fetched and the button is there before it. And
    it does when it leads back to the first page and that one draws its list
    late.
- Before a `goto` or a `request` step that follows a step which did something,
  the check waits until the page has saved (`_let_it_save`, #460): the settle
  time, the page's own timers of at most a second, every request that writes
  and was sent since the first of those steps, to any server, and what the
  page asked right after the last of them. Without it a wrong app that stores
  what it refuses passed, and a right one looked flaky. A poller, a request
  that was open before the steps and a beacon are not waited for. After 10 s
  the check goes on, and a write with no answer is named in the evidence
  (`CheckResult.left_unanswered`): what the app made of it is not known.
- Before a step that sets a field (`fill`, `select`, `check`, `uncheck`) the check
  waits until the page has the answers it asked for and has dealt with them
  (`_let_it_set_fields`, #584). A page empties its field once an item is saved
  and fills a form once its values are there, and took away what was typed
  before that: a right app failed every check that adds two items. The time is
  10 s for what the check's own steps save and 3 s for the rest, and for a page
  that comes by itself after a save what it asks for too. An answer is there when
  all of it is. A request that used its time up costs it once in a check, and
  after two checks no more in the run: its address is polled. One that was open for
  2 s and was sent again as soon as it had its answer (0.5 s, the same body) is a long
  poll: after a press the next one has 2 s, and 1 s once that was seen twice. The number
  of a message in the body ("id":"7") makes no difference. One that was answered with an
  error and sent again is no long poll: it may be the save. A list
  that is slow the first time, as from a server that has just started, is read again
  after a save and can look the same once. Parts of an address that hold a digit count as the same one: some libraries
  poll at an address of the visit. An answer that is not whole 1 s after it began and
  is of a kind that is streamed (plain text, a line of JSON each, bytes) comes word by
  word, and is not waited for: a chat shows "Answering" meanwhile. JSON is read when
  all of it is there, so it has the time of one that has not begun. A list can be read by the request that polls it, so what the
  page sent there from a press until it had dealt with the last other answer is still
  waited for. The next
  attempt of a run begins anew, since its app may be repaired. After a press, timers
  of the page of at most 0.6 s are waited for once: an app with no server plays with
  one that it saves.
  Not held back is a press (two in a row are a check of an app that is busy), nor a
  step that sets the field the step before it set: a late answer to the first
  letters of a search is what such a check finds. What is no longer found is an app
  that is only wrong when two items are added, or two filters set, faster than it
  answers; that needs a check of two presses.
- Where the app has a server (`app_stores`), each replay names what it adds anew
  (`ownnames.py`, #585), with an `[app] reset` too: one often covers only a part
  of the data, and a right app then failed from its second replay on (#614). A tag
  that a file of the project has stays (`gate/session.py: tags_in_project`): a
  seeded "s4v3n coupon" is there from the start, and is looked for as such. A check that added "q8 alpha" and pressed the button
  in its row found two of them from its second replay on, and one that expects the
  item in the list passed on the old one once adding was broken. Code changes the
  last three signs of the tag the guide asks for ("q7k3v") in a copy of the check,
  in all it types and looks for, and puts the approved one back in every text of
  the result. The first version read any letter and digit as a tag and made it
  longer: "a4 poster", a room "a1" and an account "u1@example.com" were changed, a
  limit of 20 letters proved something else, and a list sorted by name had another
  order. So the tag has a shape that is no word of an app, its length stays, and
  the name begins as before. A tag stays as it is only when a stub has it, or when
  another check, or this one, speaks with it of an item it did not type itself
  (`_on_its_own`: looks for it, searches for it in another field, opens its page).
  At first it stayed whenever another check had the same one, and two of three
  drafts of a cheap model used one tag in all their checks. Where failures or looks are compared, `without_tags`
  leaves the changing part out. The trial of a form's other fields (#446) reads the
  page for the approved names, so its replays keep them (`names_anew`).
- The page a step opens is not part of the step (`_page_is_here`, #482): it
  has the time of a `goto`, 15 s from when it was asked for, before the next
  step and before what is expected, and it is there when all of its HTML is: a
  page that is streamed shows its frame first. The driver waits for it within the click's
  own 3 s, so a click that ran out of time while a page is on its way counts as
  made when the driver's log says it was (`_was_made`), and is never made twice.
  A step that only looked for its target while a page was on its way is tried
  once more on that page, after the same look whether it still is a page of the
  app. When it cannot be told, the step has failed, as before. A box that was
  clicked is read again on the page that came, and gets no second click. An
  expectation has its time
  again on a page that comes while it is looked at, at most 15 s in all, and a
  look that began before that page was here does not count (`came_since`). A page
  whose answer has ended is on its way until the browser opens it, for 5 s at
  most: a busy computer needs seconds for that. A page
  that does not come is a failure of the step that opened it, with its address
  and without near matches. A file that is saved and a frame open no page.
- What a page with nothing on it satisfies too is judged after the other
  expectations, and only when the page is done (`_until_drawn`, #325):
  `hidden`, a count without a minimum, `unchecked`, and a text or value that
  is empty or does not say something (`Expectation.holds_on_a_blank_page`).
  Without that a page that still loads proved it. Done is: no request is open,
  none of the page's timers of at most 2 s is, and for 0.3 s nothing on it
  changed. It is read once more after all the others. After 10 s, or 3 s of
  nothing but changes, it is judged all the same, and the evidence of a check
  that passed says so (`CheckResult.not_done`). A `changed` has its own wait
  (#420). The browser tools of the agents do not wait.
- A target that is not on the page, in a step or in an expectation, is
  reported with the closest elements the page does have
  (`verification/near.py`, `CheckResult.missing_target` and `near`):
  `no field labelled "Search" on the page; closest: a textbox with
  placeholder "Search role, skill, ..."`, or `nothing on the page is close`.
  Close means, compared in code with no model: the same role, or a name,
  label, placeholder, test id or visible text that is the wanted name but
  for case and spacing, contains it or is contained in it, is spelt nearly
  like it, or shares a word with it. For a missing placeholder or label
  the page's fields (textbox, searchbox, combobox, spinbutton) are named
  first, also one called nothing like it, because a field is what such a
  step acts on (#287). An element that is there and not shown
  says `(not visible)`. The line is in the check's evidence (`result.json`,
  `report.html`, `verify`), under a draft's replay before approval, in
  `contexer runs show` for the last attempt, and in the repair prompt. It
  is text from the page: at most three elements, each one line of at most
  60 characters, no field's value, masked like the rest of the result. A
  CSS selector is not compared: it names nothing a person reads. Limits:
  the first 400 elements of the page are looked at, and the role is
  worked out from the tag and the `role` attribute, not from the full
  accessibility tree.
- A `visible` expectation whose target is on the page and is not seen
  says why after `present but not visible`, read in code from the element
  (`verification/near.py: why_not_visible`, #284): `it is an option of the
  select "Sort by"; an option is not visible until the list is open. To
  check the select has it, count it: {"kind": "count", ...}`; `it is
  inside a closed <details> "More filters"`; `it is inside <div
  id="drawer">, which has the hidden attribute` (or `is not displayed
  (display: none)`); `it is hidden by its style (visibility: hidden)`; or
  that it takes up no space. The count names the option in the check's
  own words when it has any. The name of a select or of a `<details>`, an
  id and a test id are text from the page: one line, at most 60
  characters, masked with the result. `aria-hidden` is not a reason: it
  hides nothing from the eye, and a `role` target does not find such an
  element at all.
- A control that a person reads under other words than its label's is
  noted in the result (`verification/shown_name.py`,
  `CheckResult.two_names`, #323). Seen live: the goal asked for an
  'Unpin' button, and a repair made it `<button
  aria-label="Unpin">Release</button>`; every check found it by its
  label. The replay reads the label and the visible text of each button,
  link, tab, menu item, switch or option a check acts on or finds,
  because only then is the page there; it does not know the goal.
  `renamed_lines` then compares them with the words the goal puts in
  quotes, as whole words: a line is said when the quote is the label, or
  the label's beginning where the goal uses the quote for a control ("an
  'Unpin' button"), and the visible text does not hold it. Text clipped to
  a pixel, transparent or not drawn is not visible text. In doubt nothing
  is said: an icon (no visible text, fewer than two letters, an icon
  font), a count, a label that holds the visible words ("Delete Milk" on
  "Delete"), the goal's word in another form ("Saving…"), a busy control
  and a `title` are not such a case. The line is a
  caveat of the gate's decision (`gate/decision.py: renamed_controls`)
  and of a run, or part of the reason of a run that did not succeed. It
  is a report and changes no verdict: a team may mean it. Both names are
  text from the page: masked, then one line, cut. What it cannot see: a
  label written to hold both words ("Unpin Release" on "Release"), a
  control no check uses, a goal that names the control without quotes,
  text hidden by its colour or behind another element, and other icon
  fonts that draw words.
- Page errors (`pageerror`) and console errors (`console` of type `error`,
  ignoring `/favicon.ico`) are collected; `no_errors` is evaluated last so
  late asynchronous exceptions count.
- Requests are judged from the network (`response`, `requestfailed`;
  `observer/network.py`), not from the console: Chromium's own lines about
  requests ("Failed to load resource: ... 401", a CORS refusal) are not
  console errors, while a `console.error` the page's script writes still is.
  Under `[checks] network_errors = "own-5xx"` (the default) `no_errors` counts
  a 5xx answer, or a request that failed outright, from the app's own server
  (the host the check starts at, on any port, so an API on another port of
  the same machine is the app's; `localhost` and `127.0.0.1` are one
  machine), and a 4xx for the app's own script or stylesheet, which no page
  can handle. `own-4xx-5xx` adds every 4xx answer from it, and `off` counts no
  request. Another host and a request the browser cancelled
  (`net::ERR_ABORTED`: an aborted fetch or prefetch, a navigation replaced by
  another) never count. The failure names the request without its query:
  `GET /api/boom 500`, kept in `CheckResult.network_errors`. The agents'
  browser (`browser/tools.py`) and the first look at the app
  (`observer/playwright.py`) use the same rule.
- What the app's own server failed to do in time, and what it was sent, is noted as evidence
  (`observer/network.py: RequestLog`, #353). `CheckResult.server_trouble` holds a 5xx answer (not
  with `network_errors = "off"`), a connection that was refused or dropped, a request with no answer
  for as long as an expectation waits, and an answer that took longer than a click waits.
  `CheckResult.writes` holds every request that is no `GET`, `HEAD` or `OPTIONS` with how it ended.
  Each is method, path (masked, then cut at 120 characters) and status, never the query or a body, at
  most five of each. An event stream, a socket, an image and a slow page load are not trouble, and
  neither is a request that waits while the same server answers one sent after it in time
  (`_others_answered`): that is a long poll, or a route that hangs, and which one is not known. It is
  said apart, in `CheckResult.unanswered`, and nothing is decided by it: it is not in `server_failed()`,
  `reached()` or `only_stalled()` and brings no replay. What says that something broke comes first in
  `server_trouble`, then the stalls (`stalled`: no answer, or a 502, 503 or 504 that came late; one at once
  is an answer, as a `catch` in the code gives), then the slow answers. All are kept for a
  check that passed too, fail nothing, and are not in `signatures()`.
- The app's own rate limit (`observer/network.py: watch_rate_limits`): a 429
  from the app's own server is noted under every `network_errors` mode, as
  the request without its query and the largest `Retry-After`
  (`CheckResult.rate_limited`, `retry_after`; at most 5 requests a check). A
  check that fails with one is `limited`. `CheckRunner._replay_limited`
  replays it once, alone, after `Retry-After` (`RATE_LIMIT_WAIT_DEFAULT` 2 s
  with none). The wait is whole or not given (`runner.py: limit_wait`,
  #293): it must fit in what one check waits (`[checks] rate_limit_wait`,
  `RATE_LIMIT_WAIT` 60 s, never above `RATE_LIMIT_WAIT_LIMIT` 300 s) and in
  what the call of `run` has left (`rate_limit_total`: twice that). When it
  does not, the first replay stands with `wait_refused`, `wait_limit` and
  `wait_left` set and there is no second replay: a shorter wait would be
  limited again. After a check that ends limited, the next one is held for
  the stated wait, once, from the same total (`CheckResult.held`), so N
  limited checks never wait more than the total together. The second replay is the result: a pass is a
  pass with `waited` set and is not flaky; limited again is `unverified`
  (`CriterionResult.verdict`) with `limit_line()` as its evidence; a failure
  with no 429 is an ordinary failure. A limited check has no signature
  (`controller/shared.py: signatures`), so it is never a regression, costs
  no score, is left out of the Diagnoser's failures and is named apart in
  the repair prompt and in Triage's findings (`controller/prompts.py:
  not_checked_note`), in Contexer's words and never the page's. When it is
  all that keeps an attempt from a pass, `score` first replays those checks
  once more on that attempt's files (`graph/replays.py: _replay_not_checked`,
  `NOT_CHECKED_REPLAYS` 1 a run), after the app's `Retry-After` when it gave
  one that `[checks] rate_limit_wait` allows (the whole wait or none). The verdicts of that replay
  replace the old ones and the gate decides again: a pass there is a check
  that ran, and the attempt is scored as any other. Still stopped, `score`
  ends the run as `needs_human` with no repair turn (`graph/facts.py:
  only_not_checked`); the reason names those checks, says that replay, and
  says "It passed on attempt N" when the recorded results show it
  (`passed_before`), as a fact about other files and never as proof.
  `[checks] pause` waits between checks so the limit is not reached.
- What a run waits on that limit, and the pause it learns (#302,
  `runner.py: LimitMemory`, `CheckRunner.limits`): the runner adds up every
  second it waits for the app's limit (`_wait_on_limit`: the wait before a
  limited check's replay, a held check, a learned pause; never `[checks]
  pause`). Learning a pause is off (`CheckRunner.learn_pace`, #302: on a real
  app it was slower and still met the limit). When on, a 429 at the k-th check of a call of `run` adds
  `learned_pace(Retry-After, k - 1)` to `limits.pace`: the stated wait over
  the checks the app had answered, whole seconds up, one pause never above
  what one check waits. From then on a check after the first is paused for
  `_LimitWaits.gap`: the pace, at most `rate_limit_wait / (checks - 1)` so
  the pauses of one call are at most `rate_limit_wait` together, taken from
  the same `left` as the waits, so the total a replay may wait is what it
  was. No 429: pace 0, no pause. `[checks] pause` set: nothing is learned.
  A run has one runner (`RunContext.runner`; `_replay_only` copies it and
  shares the memory), so a later attempt's replay is paced. `graph/nodes.py:
  _mirrored` reads the memory around each node: the seconds go to the
  state's `limit_waits` by phase (`facts.py: with_wait`; `baseline`, else
  `replays`), a pace that grew goes to `check_pace` with a `strategy` event,
  and a resumed run gives `check_pace` back to the runner. `finalize` adds
  its own replay's wait. Both are in `run.json` (`limit_waits`,
  `check_pace`); the `Time` line says "replays 4m 49s, of which 2m 18s
  waiting for the app's rate limit" (`cli/usage.py: phase_words`,
  `limit_hint` names the pause), and the report's agent-run section says it
  from `AgentRunSummary.limit_waits`.
- A failure whose second replay the app stops (#295, `CheckRunner._replay`):
  a check that failed with no limit of its own gets its ordinary second
  replay, and that one can be `limited` (a 429, or signed out). It is then
  handed to the same `_replay_limited` (the same `_LimitWaits` total) or
  `_replay_signed_out` (the session's same count) a stopped first replay
  goes to, once, for a third replay: first, second, third, never a fourth,
  and at most one wait of `[checks] rate_limit_wait`. The third decides as a
  second does (passed: `flaky`; failed: failed). Still `limited`, the first
  replay's result is the result, with `second_replay_stopped` set to
  `stopped_how()` of the replay the app stopped: it is not `limited`, so it
  is refuted, has a signature, goes to `gate/redraft.py: missed_steps`, gets
  a repair turn and is held against the attempt, like any failure.
  `once_line()` says the replay that tells flaky from failed could not be
  made and why, in `summary()`, `failure_report()`, the repair prompt
  (`controller/prompts.py: _bundle`) and the draft preview. The screenshot
  and trace are the first replay's: later replays write the same file names,
  so `_set_aside` moves them away first and `_put_back` restores them. When
  the stop was a 429 the next check is held as after any limited check.
- Two replays that fail for different reasons (#353, `CheckRunner._replay`). On a real app the first
  replay failed an expectation with every request answered; in the second the dev server stalled for
  20.9 s and a click timed out. The second replaced the first, and the coding agent repaired the stall.
  The result is the replay that got further, by `CheckResult.reached()`, compared in this order:
  `got_to` (0: the page did not open or the check could not start; n: it ended at step n; one more than
  the steps: all were carried out and a dialog the check waited for never opened; two more: every
  expectation was looked at); a target that was found and did nothing over one that was not found; a
  server that answered over one that failed (`server_failed`: a late answer is an answer), since "is
  hidden" holds on an error page too; the number of expectations that held. When they are equal it is
  the later one, as before. Both failed, so nothing seen is hidden, and "could not run" never stands
  over an expectation that failed. One thing comes before all of it (`CheckResult.stands_over`, #392): a
  replay in doubt (`in_doubt`, below) never stands over one that failed otherwise while the server answered an error that is
  no stall. A doubted failure gets no repair, and the 500 of the app is due one. Any such error counts, also one that has
  nothing to do with the check, and with one repair round the run can then end as `failed_checks`, where it asked a person
  before. A run that stops on the same failure three times quotes the doubt in its reason (`same_failure_line`). A replay the app limited is
  never compared: it stands for nothing. `CheckResult.beside()` quotes the other one in `other_replay`
  when it failed on something else, or with the same words and a request that broke ("failed the same
  way, with GET /api/loans 500"), and `other_line()` says it in `summary()`, `failure_report()`, the
  repair prompt, the fix prompt, `report.html` and the draft preview. What a replay in doubt saw
  (`in_doubt`: `held_before`, `not_told`, section 9) is not quoted, only that it needs a person, why, and its
  requests: a coding agent that reads of it changes a page that may be right. Signatures come from the result
  alone, so the same two failures in the other order are the same failure to Triage.
- A failure on data that was left (#537, `verification/left_data.py`). A right app that keeps data failed "the count
  says 1 notes" with "3 notes" and nothing named the reset. The runner keeps which checks sent something that can have
  been saved since the data was last put back (`Saves`: over the contracts of a replay, the attempts of a run and the replay
  before its first turn; the copies of a runner share one). It keeps their names, contract/check, and not what was
  played, which may differ from one replay to the next. Each result has them (`may_have_saved`), so a run that goes on in a
  new process begins with them (`graph/replays.py: saved_so_far`). Where `data_stays` and the check has no `data`, a failure
  that data can explain (`can_be_why`: the check met a page of the app and that did not say what was expected) gets
  `CheckResult.left_data`: how many checks that ran earlier, or an earlier replay of its own, may have saved something the
  app still has. Not when nothing had run before its first replay and the second failed the same way: what the check
  added itself is then not why. It is no part of `summary`, `failure_report`, a reason or a caveat, because those reach a
  coding agent, a pull request or a commit status: a repair that reads "left data may be why" stops looking. The terminal, the
  report and the JSON have it, and an agent that runs `contexer verify` itself can read it there. `not_counted` puts
  what makes such a pass count there instead, so the check's own line names the reset (#573). What to do about it is said once, at the end of a command
  (`left_data.py: at_the_end`, `cli/gate_cli.py: data_rows`) and in the report, and not where another line names the
  reset; in CI only when a failed check has the hint. Its limits: a check that fails on what an earlier command left has
  only that command's end line, unless its two replays saw different things; in a later attempt of a run a wrong app's check
  can be told of its own replays in the earlier ones; a login or a search counts as something that may have been saved, and
  a run that goes back to an earlier attempt takes that attempt's files away, so the texts say "may".
- A second replay that passes on data that was left (#366, `CheckRunner._replay`). A check that missed
  its target got its second replay after all the others (#261), so a list page that crashed while nothing
  was stored passed on the row a later check had added, was `flaky`, and counted. The rule is
  `gate/session.py: data_stays`, the one the replays of a run use too (section 9): no `[app] reset`, and
  not a static site alone. `VerificationSession.verify` sets it on the runner; a runner that nobody told
  works as before. Under it a pass counts only when no other check stored anything between the two
  replays, by a count (`_stored`) that goes up with every replay that sent something which can store
  (`observer/network.py: may_store`, by the method, to any host: many apps save in a hosted database; a
  POST whose body is a GraphQL query with its text and no `mutation` in it only reads) and
  with every `[app.data]` command, also the one before a second replay. The browser tells of a request from the page's own thread: a page that
  sent a save and was busy after it had stored a row that no event ever named, also not at the close. So
  each open page is asked one question at the end of its check (`_all_told`, at most the action timeout),
  and one that gives no answer counts as one that may have stored something. The requests are read once the
  context is closed. A save that an earlier check sent and the server stores later is not seen: a page that
  was left never says how its request ended. Otherwise the first replay is the result, `passed_on_left_data` is set,
  `other_replay` says it, and the first replay's files are put back. A check with `data` of its own begins
  from that and is judged as before. Two smaller costs were not taken. No pass without a reset at all: a
  page that is late once in an app that stores nothing would fail. And what the check itself stored in its
  first replay: a right app that is late once in a check that sends any POST (a login, a search)
  would fail and pay for a repair. So a page that crashes until its own check has stored something still
  passes as flaky. To keep a row out of the way in the first place, a check that missed its target is
  replayed at once under this rule, unless one before it failed on the same target.
  At once is too soon for an app that is slow once: with a data route that was compiled for 7 s at
  its first request, a right app missed the same button twice and failed, where a replay after all the others had found it. So while the app's own server owes the page of
  the first replay an answer (`observer/network.py: Unanswered.owed`), that page stays open
  (`_until_answered`), at most `ANSWER_WAIT` (20 s) in one check and `ANSWER_WAITS` (60 s) in all the
  replays of one runner, which is one `contexer run`. With nothing open there is no wait. A request that
  never ends, as a long poll, is not told from a slow one and costs the 20 s once for each check that
  misses its target. Nor is a right app seen that is late with nothing of its own server open: a body that
  comes after its headers, a page that polls, data from another host. So a check that was replayed at once
  and missed again gets a third replay in `_settle_held`, last of all, when `_stored` is what it was after
  its second replay and no other check misses the same target still. There is none when the app had stopped
  the second replay: that was made again already, or could not be (#295). A pass is `flaky`, worth what it was
  when each such check waited for the others. When another check stored something no third replay is made
  and the check stays failed, also in a right app that was only slow: that is the price of the rule, and a
  reset avoids it. A target that is not there costs that one replay more.
  `gate/decision.py` says what a person can set in a caveat and not in a reason: a repair prompt
  holds the reasons, and `contexer.toml` is not the coding agent's to change.
- A replay the app signs out (#290, `verification/runner.py:
  on_sign_in_page`): a check that ran signed in, failed with no 429 and
  ended at the `[auth]` url (same site and path, by the address alone) has
  `CheckResult.signed_out` set to that path, and no `missing_target`, `near`,
  `ui_at_failure` or `redirect`: each would describe the sign-in page. It is
  `limited`, as a rate-limited check is, so everything above holds for it
  with no second code path: `unverified`, no signature, not a step for
  `gate/redraft.py: missed_steps`, named apart in the repair prompt
  (`not_checked_note`), no repair turn when it is all that is left.
  `CheckRunner._replay_signed_out` asks `sign_in_again` (set by the session
  that signed in: `gate/session.py: VerificationSession.sign_in_again`) for
  a new state and replays the check once, alone; the checks after it use
  that state. The session makes a new sign-in at most `SIGN_IN_AGAIN_MAX`
  (2) times, never after one that failed, and keeps nothing a failed one
  said. A pass is a pass with `signed_in_again` set and is not flaky. A
  check with a `goto` to the sign-in page or a `url` expectation naming it,
  and one with `"login": false`, is never `signed_out`. An app that shows
  sign-in at the guarded page's own address is not seen. Every replay that
  goes through `VerificationSession.verify` has this; the replays of
  `contexer test` (`cli/test_cli.py`, a runner of its own) do not.
- Routes (`verification/routes.py`): `[checks.routes]` names requests and
  the fixture file that answers each, through Playwright's `context.route`:
  a host (`"api.search.example"`, any port unless one is written), a path of
  the app's own address (`"/api/geo*"`), or an http address with stars
  (`"https://maps.example/v2/**"`; `*` stays inside a path segment, `**` does
  not). A name that would answer every request is refused. The first route
  written that matches answers. A fixture is JSON, `{"status": 200,
  "headers": {...}, "body": ...}`: `status` and `headers` may be left out, a
  text `body` is sent as it is and any other JSON value as JSON. The routes
  are installed in every context a check runs in, in the sign-in's, in the
  first load a draft is made from (`observer/playwright.py`) and in the
  agents' browser (`browser/tools.py`), before the first page opens.
  - A fixture is a file inside the project (no `..`, no root, no drive; the
    resolved file too, so a link out is refused), at most 5 MB, and never a
    file that holds secrets (`secretfiles.is_secret_file`, asked of the path
    as written and of the file it resolves to). It is read once, when the
    replay is set up, and its content is never quoted in an error.
  - A route that cannot be used stops the replay with an error decision
    before any page opens (`VerificationSession.routes_error`), and
    `contexer run` before the first coding turn: replaying without it would
    send the request to the live service.
  - A check that a route answered carries `CheckResult.stubbed`
    (`api.search.example answered from tests/fixtures/search.json`; never the
    request's query). It counts as verified and is weaker proof: the decision
    lists it (`GateDecision.stubbed`) with a caveat, the headline counts it
    (`3 verified (1 stubbed)`), and its row in `report.html`, the terminal,
    the job summary, the MCP verdict and the end of a run's reason say it.
  - Only the browser's requests are answered. A call the app's own server
    makes to a third party never passes through the browser and is not
    stubbed: point the server at a fake with `[app] env`, and start the fake
    with `[[app.services]]`.
  - A stub does not test the third party's CORS rules: unless the fixture
    sets `access-control-allow-origin`, the answer allows the page that
    asked, and a preflight is answered for it.
  - In a run the routes come from the `contexer.toml` the guard keeps, and
    the guard keeps the fixture files those routes name: a coding agent that
    adds a route or rewrites a fixture ends the run `tampered`, and the file
    is put back. `contexer record` (saving one replay's answers as fixtures)
    is not built; fixtures are written by hand.
- Evidence: a JPEG screenshot per check (quality 70); a trace only when
  `trace != "off"`, and never for a signed-in check or a check that names a
  `${NAME}` value unless `trace == "on"`. A trace records each action's
  parameters (the value `fill` typed), every input's value in its DOM
  snapshots, password fields included, and the requests with their headers
  and bodies: the session cookie, and the password a check that signs in by
  its own steps sends. `action.yml` and `issue/action.yml` leave
  `*.trace.zip` out of the artifact they upload unless `upload-traces` is
  `"true"`.

### Sign-in (`[auth]`)

`CheckRunner.sign_in` runs the `[auth]` steps once per verification and keeps
`context.storage_state()` (cookies and local storage) in memory only. On
failure it raises `SignInError` with what did not hold, the final URL, any
`role=alert` text (when the page gives it within `ALERT_SECONDS`, 2 s, #575)
and a `sign-in.jpg`, with every typed value redacted; the
verification ends as an error. `sessionStorage` is not carried over.

A sign-in page that gives no sign of life before a step did anything on it is
opened once more in every try (`CheckRunner.sign_in`, #629): a computer short of
memory does that to a right page, and nothing was typed or sent. Silent again,
the message names both causes and `[auth]` is not blamed.

The sign-in is tried once, except in a run where the same steps signed in
before anything was spent: in its replay after a coding turn
(`LoopState.signed_in_before`) and in its replay of the earlier contracts
before the first turn (#304; there the first try also gets
`DEV_SERVER_TIMEOUT_SCALE` on a dev server, `sign_in_scale`). There
`VerificationSession.sign_in_tries` is `SIGN_IN_TRIES` (3,
`gate/session.py`). A later try comes `SIGN_IN_RETRY_PAUSE` (2 s) after the
one before, waits for the page to go quiet first (`networkidle`, at most
`SIGN_IN_QUIET_SECONDS`, 10 s) and gives every wait `SIGN_IN_RETRY_SCALE`
(2.5) times as long. Everywhere else one try stands: a wrong password typed
three times can lock a test account. That one try is patient on a dev server
(#337): with `first_load` (`DEV_SERVER_LOAD_TIMEOUT`, 60 s) the page may take
that long to load, and `_first_page` waits before each step that names an
element until it is there, with one deadline for all steps. It stops earlier
when the page shows something and is quiet, and after `SIGN_IN_QUIET_SECONDS`
unless code is on its way or an answer takes over 2 s (`_UnderWay`), so wrong
steps are not slow to report and a splash is waited behind. A click or key
press of a sign-in that was sent counts as made when its 3 s are over, whether
the page was too busy to answer or the next one is slow to come (`_was_sent`,
#580); a click that something else took is made again (#543). On a dev server
(`CheckRunner.cold`) `_opened` waits for it after the step, with what is left
of the deadline, and the step fails when it does not come: the page that was
left says nothing about the answer. A form that sends the password with
`fetch` opens no page: what held before the click still holds, and says nothing
(#359). So each expectation is looked at once right before the step that sends
the sign-in: the first click or press after the last password or code is typed
(`_sends`). When one holds already, `_let_it_answer` waits after the steps until
the request that carries that password or code has its answer
(`observer/network.py: AnswerTo`), as long as an expectation has, wherever it
comes in the order: after a challenge, a list of providers, a token. The body of
a request is compared with what was typed (as it is, escaped as in an address, or
as JSON writes it), and it is not kept, logged or shown. No request carries a
password that is hashed first, goes by a websocket or is checked in the page. So
what the step sent first is waited for as well, and a later request that writes
while none that writes was answered. An answer counts from its first byte, before
the page's script can send the next request. What follows, and what is still open
once a write has its answer, gets `QUIET_TIMEOUT_MS` (it may say who is signed
in, or be of a tracker), so a hashed password that is sent only after a challenge
was answered has no more than that. The wait is over 0.3 s after the answer to
the request with the password. Until one was answered it takes 1 s with nothing
under way: the answer can be a token's, and the page may need a moment, to hash
the password for example, before it sends it (#590). A look at the page that took
0.3 s says nothing of the time before it, in which the page could not send
anything either. A read of what the page asked for before the
step is a poll and gets nothing. The wait ends when another page comes. With no
answer in time to the request with the password the sign-in failed, unless
another expectation can still tell; any other request that has none may be a
tracker's and fails nothing. A short password is a word that a tracker or a poll
sends too, so once a request with it was answered, no other one with it fails the
sign-in. After that wait the page has to be done as in every
check before something on it is said to be gone (`_until_drawn`): the refusal
can be in the answer to a later request, or in a part of the app that is loaded
for it. When every expectation held before the step and the sign-in was
accepted, a refusal in other words would have been too:
the result has a caveat that says so and what to expect instead (`CANNOT_TELL`,
`RunResult.sign_in_doubt`), and so has the end of a run, once. When none held,
nothing is waited for but the expectations. A later step on something that was not
there before ("Skip the tour") says itself that the sign-in worked: then there is
no such wait and no such caveat. The expectations are judged one after another, as in every
check, and each has its own 20 s; past them it is asked again while code or a
slow answer is on its way, or came within `_STEADY` (5 s), until the deadline.
A page that stands still is not taken for a refusal: it may wait for a
websocket or a timer. A later try has none of this. The error keeps no
address's query or fragment, and `redact` also finds a typed value as an
address escapes it, once or more: a form sent as GET puts it there, and `issue
draft` posts the error. Whatever drafts reads the app with `observe_to_draft`,
which raises `SignInFailed` where `observe` would read the signed-out site. `RunResult` keeps `sign_in_tries`, and
`sign_in_failed` when the sign-in is why no check ran (#286).

### Observation (`observer/playwright.py`)

Contexer loads the app (`domcontentloaded`, 15 s, then until no request was
made for 500 ms, 6 s at most), and records where the browser ended
(`landed_url`), the status, title, text, up to 40 interactive elements,
h1–h3 headings, errors and a screenshot. `capture_ui_snapshot` takes
`body.aria_snapshot()` plus `data-testid` and placeholder extras (up to 60),
cut at 4,000 characters (a check that failed reads more and cuts it around
what it looked for, above). Password input values in the snapshot are replaced
with `••••••` before the snapshot goes anywhere.

A page that checks are drafted from (`patient`) is waited for longer, 15 s at
most from the start, 30 s for a dev server Contexer started, and never less than
10 s after the page was opened: while a request to the app for a page, code or data is open (`Answers`).
Once the page shows something, that ends 10 s after the first 6 s, and an address
that keeps answering is taken for a poll and not waited for (never a `POST`: a
GraphQL server has one address for every question). When the app goes on to
another page while this one is read, that page is read instead.
No open request does not say that a page is there: it may run its own script
first (#419). So it is looked at once the browser is idle, twice in a row
(`_LOADING_JS`). What stands around the page is left out: menus, headers and
buttons come first.

- It says that it loads and little else ("Loading...", or nothing but an
  `aria-busy` part or a progress mark without a value; "Analyzing your data..."
  or one word with three dots only when there is nothing to press): it is waited
  for until that time is up. If that is still all it shows,
  `BrowserObservation.loading` says so to the draft.
- It may be loading: one part says so, a wheel turns beside other texts, nothing
  at all is shown, or "Analyzing your data" stands there without dots. It is
  waited for as long as a page that asks for things, and nothing is said of it.
- "Nothing here yet...", "Pending approval..." and "Coming soon..." are pages.

Not recognised is a sentence without dots in another language, and a script that
holds the page for longer than that.

A Chromium that does not start says nothing about the app (#429). `browser/launch.py:
chromium` makes the start once more, with a new driver, and raises
`BrowserStartError` when that fails too. Whichever step needed the browser (the
sign-in, the page load, the checks of a contract), the session then stops, keeps
no verdict, and the result is an error that names the browser
(`RunResult.no_browser`, `observer/browser.py: did_not_start`). A run makes
"needs action" of it and ends as "needs human", as on a port that is taken
(`graph/facts.py: no_browser_line`): before the first turn when the earlier
checks or the sign-in met it, else after the attempt, with no repair turn. That
attempt is compared with none before it, and its files stay.

### Verifier and session

`verification/verifier.py`: criteria with a check run as assertions; without
one, a model judges if one is available, else keyword heuristics. A page that
failed to load or answered HTTP 400+ fails at once.

`gate/session.py: VerificationSession` ties it together per run: `observe`,
`compile` (grounded in the snapshot), `verify` (per contract, evidence in
`runs/<id>/checks/<contract>/`, reset before each check, and for dev servers
`timeout_scale = 2.5` with a 60 s first load, because pages compile on first
use), and `result`.

## 7. Starting the app

`appserver/app.py: open_app` is a context manager that yields a `RunningApp`
(`url`, `kind`, `repo_context`, `log_tail`, `command`, `server`):

1. `--url` → `external`: used as is. A user name and password in it
   (`https://name:password@host`) sign the browser in and are shown nowhere:
   `RunningApp.url` is what is opened, `RunningApp.shown_url` what is printed,
   kept or sent (`addresses.py`). An address no browser would read the same
   way, such as one with a `/` typed as it is in the password, is refused.
2. A static site without `[app] start` → `static`: `workflow/app_server.py`,
   a threaded HTTP server on `127.0.0.1`, OS-assigned port,
   `Cache-Control: no-store`. A static site has an `index.html` and no
   `pyproject.toml`, `requirements.txt` or `manage.py`. With no
   `package.json` either it is served unless a file in it is a server's
   (`main.go`, `api.php`, `server.py`, `server.js`, by what is in it:
   `workflow/servers.py`); a script that builds a picture, a Dockerfile, a
   test's server and a program that only hands out the folder
   (`hands_out_files`: Python, Node, Go) are no reason, nor is what the page asks for.
   One that counts, fills a page in, names an address, asks for a password, shows
   `index.html` for an address that has no file, sends the headers a page with
   threads needs or loads more than files need does more than that, and in doubt it does.
   Beside a `package.json` every script and dependency in it, every file and every
   folder has to be on a list of what is known to be harmless
   (`workflow/static_site.py: more_than_files`): tools that look at files,
   and files a browser can use. The pages and scripts are read as well: one
   that imports CSS, or a package without an import map, needs a build, and
   one that asks its own address for something that is no file here
   (`fetch("/api/tasks")`, a form that is posted) needs a server, wherever
   that is kept. A script or a stylesheet of its own that a page loads and
   that is no file here has yet to be built, and so has one written for
   Tailwind or with `import.meta.env`. A folder that a workspace above lists
   is a part of another app. Anything else is a no, and the person is asked
   for `[app] start`: a wrong guess would serve the wrong app, and every check
   would judge that. `package.json` is read first; when it names a server or a
   script that starts one, no other file is opened. Else the names of all files
   are looked at, and then what they say, the nearest to the top first, up to
   2,000 files and 20 MB. A project that is not looked through to the end is a
   no too.
3. Otherwise → `dev`: a start plan and a `DevServer`.

Which of 2 and 3 it is holds for the files as they are. When files changed,
the next start decides again (`RunningApp.is_stale`, `_decide_again`): a page
that was given a `server.js` and a `dev` script stops being served as a file
and is started, with its install, and an app that became plain files is
served. It keeps the address, unless the project names a port now. A project
that is neither after a turn fails its attempt with the reason, as
`contexer verify` would. A page that was served before the run's first turn is
judged milder (`_Source.doubt`): it goes on being served, and the run says once
what it saw and that the next command will ask. A test, a tool, a Dockerfile or
a package Contexer does not know takes nothing away from it, and a page that
does need a build fails its own checks. Only a server ends the attempt
(`MoreThanFiles.kind`): a start script or a package of one, a script that
listens or exports an object whose `fetch` answers (Bun, Deno, a worker), a
file that imports or calls a web framework (`workflow/servers.py`,
by language), a file only a server reads (`manage.py`, `Procfile`, `.php`), or a
page that asks its own address for something that is no file. A name alone is
none (`requirements.txt` with pytest, a helper in `tools/`), nor is a server
that a test starts for itself, in a folder of tests or a test file, nor what a
tool that no browser runs asks for. An address that only stands in quotes counts
when a script hands it to `fetch` by its name or through a function; else it can
be a route of the page. What a page with no `package.json` asked for before the run
is no reason either when a turn adds that file. That list is in the run's
state (`LoopState.were_files`), so a resumed run, which inspects the project
after the turn, judges as the first part did.

Every start failure becomes `AppStartError` with the log tail; the server is
always stopped on exit.

### Start plan (`appserver/detect.py`)

- `[app] start` wins: `{port}` is replaced (configured or a free port), run
  through the shell (`cmd.exe /d /s /c` or `/bin/sh -c`), `PORT` set.
- Else `package.json`: the first of the `dev`, `start`, `serve`, `preview`
  scripts. A port already pinned in the script is used as is.
- A port Contexer picked (`StartPlan.picked`) can be taken before the app
  starts on it: the install and the services come first. When another program
  has it by then, or the app ends and its log says that this port is in use,
  the first start is planned anew on another port and made once more, and a
  line names both (`RunningApp._start_on_a_free_port`, #504). A log that names
  another port as in use changes nothing: the app opened that one by itself.
  A port the project chose keeps the error, and a restart keeps the address:
  the checks and the coding agent were told that one. Known limit: a watcher
  that stays up when the app behind it ends (nodemon) is waited for as before.
- Framework (from the script, then dependencies): Next.js (`-p N -H
  127.0.0.1`), Astro and Nuxt (`--port N --host 127.0.0.1`), Vite (`--port N
  --strictPort --host 127.0.0.1`), CRA and others (environment only). npm puts
  `--` before the flags. Environment: `PORT`, `BROWSER=none`,
  `HOST=127.0.0.1`, plus `[app] env`.
- Package manager, from the project's folder, else from the top of a workspace in its git
  repository that lists the project (`workflow/workspaces.py`; a list with patterns it cannot
  read is no list): the `packageManager` field, else the lockfile (`pnpm`,
  `yarn`, `bun`), else npm. Install: `npm ci` with `package-lock.json` in the
  project; pnpm with a lockfile gets `--frozen-lockfile`, and so do yarn and bun
  when the lockfile is at the top of a workspace, with `--immutable` for Yarn 2
  and later (`detect.py: _is_yarn_2`: the version in `packageManager`, else a
  `.yarnrc.yml`, else the format of the lockfile); else `<manager> install`. A
  lockfile in the project is in the run's snapshots, and yarn and bun held to it
  would refuse a turn that gives `package.json` a new package. `npm ci` and pnpm
  refuse that in a project of its own. Yarn 2 and later probably do too, since
  an install runs with `CI=1`, for which they keep the lockfile (not tried).
  Only when `[app] install` is true.

### Dev server (`appserver/devserver.py`)

- Installs when the packages are not there, when the last install here
  did not finish, or on request (900 s limit; Ctrl+C ends it), then
  spawns the start command as a process tree (§procutil) with `FORCE_COLOR=0`,
  `CI=1` and `PYTHONUNBUFFERED=1`: the address of a Python server that listens
  on a port of its own would stay in its buffer.
- The packages are there (`installs.py: installed`) when the app's
  `node_modules` holds anything; in a workspace also when the one at its top
  has every name of the app's `dependencies` and `devDependencies`, since yarn,
  bun and npm often put them only there (#336). The top alone is not enough:
  it may hold the tools of the repository, or the package manager may keep each
  app's packages in the app's folder. For Yarn's Plug'n'Play it is
  `.pnp.cjs` with `.yarn/install-state.gz`, which Yarn writes at an install and
  nobody commits. A name says nothing of its version. So packages outside the
  app's folder are not "there" when the lockfile or the app's `package.json` is
  newer than the last install: the file the package manager writes last, or
  `~/.contexer/installs/<project hash>.done`, which Contexer writes after one of
  its own that worked (a manager with nothing to do may leave its file as it is,
  and bun has none); with neither, the folder itself.
- No snapshot of a run reaches above the project folder. So a lockfile at the
  top of a workspace that changed during an install is put back after it, with
  its time, however the install ends (`DevServer._put_back`); only a kill of
  Contexer itself leaves it changed. It is replaced in one step
  (`installs.py: put_back`), after what it held was copied to
  `~/.contexer/installs/<hash of the top>.kept/` (for its owner only; the last
  five that differ stay): a person
  may have written it. When that copy cannot be made, the file is left and
  named. A `package.json` or `pnpm-workspace.yaml` there that changed meanwhile
  is named and never touched, and so is a file that was not there before. While
  this lasts a note for the top (`installs.py: at_the_top`) makes a Contexer in
  another app of the workspace wait: it would take the changed lockfile for the
  person's. Making that note is the test (`installs.py: _take`), so two that
  begin in the same moment see each other, and each deletes only its own. When a
  package manager
  refuses because the lockfile does not match (`_LOCKFILE_REFUSED`), the install
  is made once more without being held to it (`detect.py: free_of_the_lockfile`).
- `appserver/installs.py: made` writes a note before an install:
  `~/.contexer/installs/<project hash>`, never a file in the project, with the
  time and the process that installs (id and start time, as the run lock has).
  While that process runs, another Contexer waits. An install that failed, ran
  into its limit or was stopped leaves the time alone: that process is
  Contexer's own, and may live on for hours (`contexer mcp`). Nobody waits for
  a note older than an install may run (`installs._LONGEST`), either: the disk
  may have been full when the install ended. The note goes when the
  install worked, when it failed and left every package of a whole folder as
  it was (`npm ci` that refuses the lockfile; one that stops at a file an
  editor holds has emptied others by then), or when a file
  the package manager writes last (`node_modules/.package-lock.json`, pnpm's
  `.modules.yaml`, Yarn's `.yarn-integrity`, `.yarn-state.yml` or
  `install-state.gz`, at the top of the workspace too) is newer than
  the note: a person installed by hand, or only the project's own script
  failed. The time of `node_modules` itself says nothing, since a kill leaves
  it newer than the note. Bun writes no such file: after a cut-off and an
  install by hand, Contexer installs once more. A note nothing can be read
  from (a power cut) is as old as its file.
- The install, the server and the reset command get `procutil.child_env`:
  the person's environment without a hosting agent session's variables,
  without repository tokens, without the Actions runner's files
  (`RUNNER_FILES`), without `LANGFUSE_*`, and without the keys and
  choices `contexer setup` saved (those are Contexer's). A variable that is
  exported still reaches them, model keys and `[auth]` credentials included.
  Nothing a `.env` gave Contexer does: the app reads its files itself, and a
  variable that is set would win over `.env.local` and `.env.test` (#442).
  `[app] env` is applied last, and with `[app] pass_env` the values of `.env`
  under it (`config/project.py: given_to_the_app`). When such a process fails, or a
  check does, and what was printed names a variable of `.env`, the person is told
  (`pass_env_hint`, `RunningApp.lacks_of_env`). A coding agent is not
  (`for_an_agent`): contexer.toml is closed to it. Where `.env` holds a name the
  app is not given, a run starts the app before the first turn is paid for and
  stops when that is why it does not start (`graph/nodes.py: _env_problem`).
  The review's project commands and the hooks of a hand-over's commit never get them.
- Output goes to `server.log` and a 400-line ring buffer (ANSI stripped).
- Ready when the port answers 200–399 or 400–403 (Playwright `webServer`
  semantics), polled every 0.5 s up to `ready_timeout` (120 s), on both
  `127.0.0.1` and `localhost`. An early exit raises with the log tail. A
  command shows the end of it under the reason (`cli/lastwords.py`): at most
  20 lines of what the program that failed printed itself (`DevServer.printed`),
  without the frames of a stack and what npm, pnpm, yarn or bun add below. When
  the last line that names an error is further up, it is put first. A terminal
  can be the public log of a CI job, so more is masked there than in
  `server.log`: [What is kept out](data-and-limits.md#what-is-kept-out-and-where-that-stops).
- An app that was ready before and answers only server errors on the given
  port after a restart counts as running after 15 s (`_ERROR_IS_AN_ANSWER`, or
  half of `ready_timeout` when that is less), and the status line says so: a
  change can break the page that says the app is ready, and the checks then
  say what is wrong (#341). 502, 503 and 504 do not count: Nuxt's dev server
  answers 503 until it has built, a proxy 502 or 504 until its app is up, and
  such an app is waited for up to `ready_timeout`. So is a first start, and an
  app that had moved to another port.
- One command can start two servers, a front end and an API on a port of its
  own. When the server is stopped, the ports its tree listens on are noted
  (`listener.py: ports_of`; at the stop and not at the start, because the API
  can be up later than the page), without those of the range the system hands
  out, which are others at the next start. Once the page answers after a
  restart, each noted port must be open again and not another program's
  (`DevServer._wait_for_the_others`, #382). That ends after 30 s, or after the
  time the first start took when that was longer, and never after more than
  `ready_timeout`; the status line then names the port and the checks start. A
  port stays noted after a restart on changed files: a server one attempt broke
  is waited for after the repair. One that was taken away costs that time at
  each of them, until it stays closed after a restart on the same files too
  (`DevServer.same_files`). Then it is not waited for again, unless it is open at
  a later stop. macOS cannot say whose a port is, so nothing is waited for there.
- An error of a start is `quick` when a process ended or the port was held,
  and not when a wait ran out. Only a quick one is tried again in a run.
- A held port is an error at a restart too, also when the app itself left
  something there (`docker compose up web`): checks on it would prove the old
  code. No coding turn can free a port, so a run ends on it as "needs human"
  (`controller/prompts.py: port_held`, `graph/facts.py: port_taken_line`):
  before the first turn when an earlier start met it (`_port_problem`), before
  a later one when the last restart did (`RunningApp.problem`, tried once
  more), else after the attempt, whose decision is `needs_action` and whose
  files stay, as when Contexer cannot sign in. The error tells the person to
  stop what runs there; should a repair prompt ever carry it, it says only
  that the program there is not part of the task and must not be stopped.
- A server that moved to another port is found through an address its log
  names, and such an address is not proof that it is the app's (a proxy
  target, an API or a database tool started beside the app). It is tried only
  when all of this holds: the given port was tried alone for 30 s
  (`_OWN_PORT_ALONE`, or half of `ready_timeout` when that is less); the app
  is not building on the given port (it took the connection and has not
  answered, or answers 5xx: it is waited for; a 404 or another 4xx outside
  the ready set is an answer with no page, as from the API of a command that
  starts an API and a front end together, and does not hold the announced
  address back); the words in front of the
  address do not give it to something else (`_NOT_THE_APP`: an arrow, proxy,
  studio, emulator and the like; an address a server gives itself as an API,
  a backend or GraphQL is set aside by `_AN_API` and tried only as the last
  resort, when nothing listens on the given port and the log names no other
  address, since a server that ignores `PORT` and says only "Backend running
  on ..." is the app); and, on Windows and Linux, a
  process of the started tree is the one listening there
  (`appserver/listener.py`: `GetExtendedTcpTable` with the job object, or
  `/proc`; macOS is not asked). The status line says when such an address is
  used. A restart looks there at once, as soon as the given port says what it
  said then (`DevServer._found`); a port that is still held after the stop is
  refused there too.
- The run loop restarts with a reinstall when an attempt (or a revert)
  changes `package.json` or a lockfile (`DEPENDENCY_FILES`). An install is due
  on `RunningApp.needs_install` or `DevServer.install_due`. Every restart of a
  run is `RunningApp.restart`: the dev server stops, the install runs while the
  services still do, since its scripts may need one, then the services stop and
  start, then the dev server starts. The first start is `RunningApp.start`:
  services, install, dev server, for the same reason (a `postinstall` that
  migrates the database). No code can tell from a command whether a service
  needs the packages. So when one does not start while an install is due, the
  others are started all the same, also those written after it
  (`Services.start(go_on=True)`), and stay up for the install: stopped, a
  `migrate || true` was skipped without a word and a `wait-on db` ran into the
  limit. The one that is missing starts after it. An install that ends with an
  error is made once more the other way round: with the services stopped if any
  ran, because on Windows a running program holds its files, and then, if one
  did not, once all run (#360). When the second try fails as well, a later install of the
  run that ends with the same error is not made twice (`RunningApp._fails_anyway`).
  A service that itself runs from the packages is not there
  for the scripts of a first install. Nothing is ever installed through a
  `node_modules` that is a link (`npm ci` empties the target).
- An install that failed does not end a start: the app may run without it, and
  the status line says so. Only a person who watches reads that, so
  `RunningApp.install_problem` keeps the sentence until an install works (also
  when none was made through a link). It has the package manager's code for what
  failed and no line of its output, which can hold any secret
  (`devserver.install_error_code`); `server.log` has that, masked. `VerificationSession.result` copies it to
  `RunResult.install_problem` and into `decision.caveats` (`RunResult.told`,
  through which a decision made again goes too); the commit status, one line,
  has `decision.install_unfinished`; the MCP server's and the stop
  hook's text, `doctor --start` and the warning above a draft
  (`Grounding.warning`) have it. `open_app(strict=True)`, which the benchmark
  uses, takes it for an error. If a service or the app then does not start, the
  error and the log are the install's. Only an install that ran into its limit
  and left some packages where there were none ends the start: the app could
  run on half of them. While no
  app runs, `RunContext.needs_install` holds the mark, and `needs_install` in
  the run's state carries it to a resume.

### Services (`appserver/services.py`)

`[[app.services]]` names the other processes an app needs while it runs (an
API, a worker, a queue). `open_app` starts them in the order written, before
the app, and stops them after it in reverse, on every way out: the end of the
command, an app that did not start, an error, Ctrl+C. Every caller of
`open_app` gets this (`run`, `verify`, `replay`, `test`, the issue flow, the
MCP server, the stop hook, the benchmark).

- Each service is a process tree of its own, started and ended as the dev
  server's is (`procutil.spawn_tree`: a kill-on-close job object on Windows;
  a session of its own and the watcher on POSIX), with `procutil.child_env`,
  `PORT` when `port` is set, then the service's `env`. `{port}` in `start` is
  its `port`. `cwd` is a folder inside the project: the words of the path are
  checked when the file is read, and the resolved folder when the service
  starts, so a link out of the project is refused.
- Ready: `port` takes a connection, or `ready_url` (an address on this
  machine) answers 200-399 or 400-403, polled every 0.25 s up to
  `ready_timeout` (60 s). A port that already takes connections before the
  start is an error: a worker left running by hand would be used by this run
  and gone for the next.
- A service can outlive its command. `docker compose up db` is a client: its
  process tree is ended, and the container keeps the port. A run remembers
  which services it had ready (`StartedServices`, held by `RunContext`, since
  the app may be opened twice). When the port of one of those is still held
  5 s after its command was stopped, it is kept as it is: a status line says
  so once, it must be ready as at a start, `ensure_running` does not take it
  for one that ended, and a later restart starts it again if it is gone.
  `Attempt.kept_services` names it, and the result says that it may run code
  from before the change: a caveat of a success, a sentence of any other
  reason. The other services start again as usual. When the run ends, a
  status line names each service that still answers, with its port. Nothing is
  ended by its port. A resumed run is a new process and knows no earlier
  service: it refuses the port, as at any first start.
- A service whose own process does not end when it is stopped is treated the
  same way (#391, `StartedServices.not_ended`): the others are stopped and
  started, this one is used as it is if it still gets ready, and the status
  line and the result name it. It was skipped before as one that runs, and the
  run said nothing. Each later restart tries to stop it again, and once that
  works it is started as any other.
- A port is held (`port_taken`, the app's own port too) when a connection is
  taken, and free when it is refused. Windows refuses only after two seconds,
  and a program that is busy is late as well (#432). So when 127.0.0.1 and
  ::1 did not answer within half a second each, the system is asked whether
  somebody listens at one of them (`listener.py: listens_here`). macOS cannot
  say: there each gets three seconds more, and one that stays silent is held,
  but for ::1 alone: a firewall that drops IPv6 is silent on every port (#430).
  An app in a container that was busy at the restart was taken for stopped
  before, and its old code was judged.
- A service that exits, or is not ready in time, raises `ServiceStartError`
  (an `AppStartError`) with its name and its last log lines. Nothing is
  started after it and the ones before it are stopped. `contexer run` asks
  once, before the sign-in and the reset are tried and before the first coding
  turn is paid for (`graph/nodes.py: _service_problem`), and ends as "needs
  human" with the service's name: an app that does not start may be one the
  first turn is to make, a service that does not start is a command the person
  wrote.
- Output goes to `service-<name>.log` beside `server.log`, masked line by
  line as it is recorded (the `[auth]` values, the known keys, key-shaped
  text), like the server log.
- `RunningApp.ensure_running` starts a service again when it ended.
- With `--url` the person runs the app and what it needs: no service is
  started, and a status line says so.

`contexer doctor` lists the services and says when a `cwd` is not there.
`contexer doctor --start` starts the services and the app once, loads the
first page and stops them (`cli/doctor_cli.py: start_findings`); it is opt-in
because it installs missing dependencies and runs the project's commands.

### `[app] reset` (`appserver/reset.py`)

A file with data that the command names (`data_files`: `tests/seed.sql`, not the app's own program) is what every
check starts from. When the change of a run holds one, the run says so beside its result (`data_changed_line`, #354): the
checks may pass on rows the coding agent wrote for them. It is not put back, because a new column may have to go in there.

A shell command run before every check (120 s limit), with `{url}` and
`{port}` filled in. Checks share the app's server, so data one check saves is
there for the next; the reset puts it back. A failing reset blocks its check.

`[app.data]` names more such commands (`no-reports = "npm run db:empty"`), and
a check names one with `"data": "no-reports"` (`Check.data`). Its command runs
before that check instead of the reset, not after it: named data is a whole
starting state, and a command that needs the default first can run it itself.
There is one seam: `VerificationSession.reset_before_each` returns a callable
that takes the name, and `CheckRunner` calls it through `_put_data_back` before
the first replay of a check and before the second replay of a failed one, so
`run`, `verify`, `replay`, `test`, the MCP server and the stop hook all honour
it. A contract that names data the project does not define is an error before
any check runs (`VerificationSession.undefined_data`; `verify`, `replay` and
the MCP replay say it before the app is started). The approval hash covers the
field when it is set and is unchanged for a check without it.
The page a draft is made from is read after a reset too, by
`VerificationSession.observe_to_draft` (`put_data_back`): seen live, a check of
an earlier run had saved 8,111, and the next draft expected it although every
check starts from 8,000 (#351). It runs before the sign-in, which it may end.
When it fails the page is read all the same and the draft says so. For a goal
that came from an issue nothing is run on an app a person runs (`--url`): the
checks are not tried there before an approval either. A run with a crew model
has just tried the reset when it drafts, so it runs it again only for a later
correction. What the page says before the change (`graph/untouched_rows.py`) is
read after a reset as well: a row an earlier wrong change spoiled is not what
the page has always said.
`starting_data` lists each name, its command and the files it names for the
agent that drafts, with at most 12,000 characters of file text over all of them,
and a drafted check that names data the project lacks is sent back once.

### Process trees (`procutil.py`)

- **Windows**: the child starts `CREATE_SUSPENDED` (plus
  `CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`), is assigned to a
  kill-on-close Job Object (`appserver/winjob.py`, `JOB_OBJECT_LIMIT_KILL_ON
  _JOB_CLOSE`), then resumed with `NtResumeProcess`. Starting suspended stops a
  launcher such as `opencode.cmd` from spawning children before it is in the
  job. Without a job, `taskkill /T /F` is the fallback. Ending a job only
  begins the end of its processes, so `kill` waits for each of them, 5 s at most
  (`KillOnCloseJob.terminate`): it returned with the first process, and the
  others had their ports and could write a file for a moment longer (#583). The
  job's own count of active processes is 0 before they are gone.
- **POSIX**: a new session; the whole process group gets `SIGTERM`, then
  `SIGKILL` after the grace period. The grace is the group's, not the top
  process's: a shell or npm ends at the first signal, and what it started
  gets the rest of the grace and then `SIGKILL` (`_end_group`, which returns
  as soon as the group is empty).
- `ProcessTree.kill` is lock-protected, so Ctrl+C and a worker thread can both
  call it.
- `popen_args`: a `cmd.exe /d /s /c X` command is passed as one string so
  quoted paths survive `cmd.exe`'s own parsing.
- `run_tree`: `subprocess.run` for a command that starts others, used by the
  dependency install and `[app] reset`. At the limit the whole tree is ended
  and `TimeoutExpired` carries what was printed. `subprocess.run(timeout=)`
  ends only the shell or launcher: on Windows the real command then holds the
  pipe and the read has no limit, on POSIX it goes on running. A run stopped
  while a reset runs ends the reset's tree (`gate/session.py`).

## 8. Drafting checks from a goal

`workflow/criteria.py: GoalAnalyzer.analyze(goal, repo_context, ui_snapshot)`:

- **Prompt**: a QA-architect brief asking for 4–10 criteria, the goal, the
  project summary (`RepositoryInspector.format_summary`), the live ARIA
  snapshot with the rule that existing elements must be located exactly as
  listed (or, with no rendered UI, that every locator becomes part of the
  contract), a source excerpt used only to learn locators, and
  `CHECK_DSL_GUIDE`. The model must reply with JSON (`summary`,
  `acceptance_criteria`).
- **The guide's rules**: prefer role+name, then text, then label/placeholder,
  then test id, CSS last; one behaviour per check; exact values; verify by
  interacting; each check runs alone in a fresh browser; checks start signed
  in (`"login": false` for signed-out behaviour); server data is shared, so
  created items get unique names that begin with a neutral tag
  ("q7k3v alpha", #585) and share no word with the goal (#321: the criterion id,
  asked for before, is made of the goal's words); "X comes first" is
  proved by acting on the second of three items and expecting it before
  each of the other two (#579; the rule it had before borrowed the
  alphabet, and 8 of 8 drafts failed a right app with it); cover edge
  cases (repeat, toggle back, edit one of many, form rules), each with
  `no_errors`; omit `check` only for criteria a browser cannot decide.
  Expectations are read after the last step, so a filter is proved by a
  check that ends with it on over a list with one item gone and one still
  there, and no step acts inside an item while a filter hides it (#312).
  The Intent agent's prompt says the same. What code reads in a draft
  for these shapes, and sends back once, is in section 9 ("Checks no
  correct app can pass").
- **Attempts**: at most 2, each capped at 180 s. The first asks for JSON mode,
  the second does not. The better attempt by executable coverage is kept,
  stopping once at least 50% of criteria are executable. A 429 or rate limit
  stops retrying. `last_error` keeps the reason, `drafted_by` the model that
  actually answered.
- **Fallback**: with no usable reply, simple rules produce a draft
  (`source = "rules"`): a runtime check, keyword criteria and visible-text
  checks for quoted text. `--yes` never approves such a draft, and the CLI
  shows it as a "Weak draft". `contexer verify "GOAL"` does not end as a pass
  on one: its result is needs action (exit 2) with the reason "no model
  drafted checks for this goal" and the next command, in the text and in
  `--json` (`cli/gate_cli.py: goal_not_tested`, `gate/decision.py:
  goal_not_proven`). The same holds when a model drafted and nothing is left
  that tests the goal (`Contract.nothing_tests_the_goal`); that draft is not
  saved. With no model configured, `contract draft` and `run "GOAL"` stop before
  the app starts and save nothing. Where a draft of fixed rules is there all the
  same, because the model could not be reached, nobody approves it while all it
  replays is a page load, and the same holds where a model wrote no check that
  can run for a part of the goal, so that the page load the rules add is all that
  runs (`Contract.why_it_fits_every_goal`; not with `judged = "block"`, where a
  judge decides that part): not `contract approve`, not a yes in `run`
  (`cli/gate_cli.py: refuse_what_tests_no_goal`, `graph/nodes.py: approve`), and
  not `/contexer approve` on an issue. A person adds a check for the goal, or
  drafts again. One that an earlier version approved starts no run; the gate
  still passes it and says that the pass says nothing about the goal
  (`gate/decision.py`). A page load that a model or a person wrote can be the
  goal: a line beside the checks says that it is all they show (`ONLY_LOADS`).
  So does one beside checks that fixed rules made of the words the goal has in
  quotes (`only_finds_quoted_words`, #571): "Bill" can be on the page already.
- **Parsing** (`llm/structured.py`): strip `<think>` blocks, try the first
  fenced block, then the whole text, then every `{` with `raw_decode`,
  preferring objects with the expected key. Invalid checks are dropped.
- **Runtime check**: an LLM draft always gets a `no_errors` criterion
  (`crit-runtime`) if it has none.

**Preview** (`cli/gate_cli.py: preview_draft`): the draft runs once on the app
as it is, and the person sees which checks already pass (they will guard that
behaviour), which fail (the change must make them pass, or the check is
wrong) and which cannot run yet. When every check already passes, the person
is warned the checks may not test anything new.

**Repository inspector** (`workflow/inspector.py`): frameworks from
`package.json` (Next.js, Vite, React, Vue, Svelte, Node) or Python files
(FastAPI, Flask, Django), entry points, up to 50 key files, and a source
excerpt of up to 8,000 characters (entry points first; `.html`, `.js`,
`.mjs`, `.jsx`, `.ts`, `.tsx`, `.vue`, `.svelte`).

## 9. The run loop

`graph/engine.py: GraphController.run(contract, others)`. The contract must be
approved; `others` are the other approved contracts, replayed as regression
checks unless `--no-replay`. There is one loop. Until 0.5.0 there were two:
the loop of 0.4 (`--engine classic`) was removed once the graph had fixed the
same 46 of 46 seeded bugs ([phase-3.md](agentic/phase-3.md)). `--engine graph`
is still accepted; any other name is refused with a message that says so.

This part describes what every run does, with or without a model. What a
model adds, and waiting, stopping and resuming, follow under
[The graph](#the-graph-graph).

| Setting (`RunSettings`) | Default | Source |
| --- | --- | --- |
| `max_repair_rounds` | 2 | `--attempts` or `[agent] max_attempts` (the first build counted too, so one more: default 3), or `--rounds` or `[agent] max_repair_rounds`. One form at a time: both flags, or both keys, are refused before anything starts (`run_resources.repair_rounds`) |
| `budget_usd` | none | `--budget`, `[agent] budget_usd` |
| `turn_timeout` | 900 s | `[agent] turn_timeout` |
| `silence_timeout` | 240 s | `[agent] silence_timeout` (0 turns it off; acted on by OpenCode only) |
| `call_timeout` | 600 s | `[agent] call_timeout` (0 turns it off; acted on by OpenCode only) |
| `escalate_after` | 2, or rounds − 1 when that is less | `[agent] escalate_after` (used only with `[agent] escalate_model`) |
| `command_timeout` | 600 s | `[review] command_timeout` (each of the project's own commands in the review) |
| `wall_clock` | 3600 s | — |
| `judged_policy` | `advisory` | `[gate] judged` |
| `flaky_policy` | `pass` | `[gate] flaky` |

```mermaid
stateDiagram-v2
    [*] --> Baseline: snapshot run/0
    Baseline --> Implement
    Implement --> Prove: snapshot run/n, tamper check
    Prove --> Succeeded: every check verified and proven
    Prove --> Repair: rounds left
    Prove --> Ended: no rounds left
    Repair --> Prove
    Implement --> Ended: agent failed with no changes / tampered / budget / time
    Repair --> Ended: agent failed with no changes / tampered / budget / time
    Ended --> [*]: restore best attempt (or baseline)
    Succeeded --> [*]
```

Before the first turn, when there are other approved contracts
(`graph/nodes.py: baseline`): their checks are replayed once on the project as
it was found, in `runs/<run>/baseline/`. The run keeps which passed and which
failed. A check that passed there and fails after an attempt is a
**regression**: it is named first in the repair prompt, with the attempt that
broke it (`_broken_in`), and in the report, the run view and the pull
request. A check that already failed there is **stale**: it does not fail the
gate (`gate/decision.py: decide(stale=...)`), costs nothing in the score, has
no signature and is not sent to the coding agent, Triage or the Diagnoser. It
is listed as not proven on every verdict, in `run.json`, the report and the
pull request, and the run's last line says how many there are. The replay
signs in as a replay after a turn does: the same `[auth]` steps worked a
moment before (`_sign_in_problem`), so it makes up to `SIGN_IN_TRIES` tries
and gives a dev server `DEV_SERVER_TIMEOUT_SCALE` on the first.

If that replay still cannot run (the app does not start, the page does not
load, the sign-in fails) there is no baseline, and the run says why in the
words of what failed (`baseline.why` in `run.json`; `facts.py:
no_baseline_line`). Nothing then says whether an earlier check passed on the
project as found, so one that fails after a turn is **not judged**
(`facts.py: _unjudged`, `decide(unjudged=...)`, `GateDecision.not_judged`).
It is handled as a stale check is: out of the gate, the score, the
signatures and the repair prompt, never sent to Triage or the Diagnoser,
and never called proven. The goal's own checks decide the run. A run that
passes beside one says "Every other check proven" and names the checks and
the reason, as do the run view ("N earlier checks not judged"), `run.json`
(`not_judged`), the report and the pull request ("Not judged"). One replay
does judge such a check: it passed after an earlier attempt of the same
run. A later attempt that fails it broke it, and is charged for it. Seen
on a live run (#304): one sign-in try timed out, four checks of an old
contract that were failing on the base branch were called broken, and two
repair turns changed nine unrelated files until they passed. Limit: with no
baseline, an earlier check the first attempt really broke is listed as not
judged and not repaired; the person reads its name in the pull request.

A check that passed there and fails now may fail without the change as well
(`graph/found_code.py`, #370). Contexer's own checks store rows, and
`[app] reset` may not clear them. Seen on a live run: two checks of another
page failed on such rows, the attempt that proved the whole goal was undone
for them, and the coding agent deleted every row of two tables. So the
`score` node asks the code as it was found, before anything is held against
the attempt (`ask_the_found_code`):

- **Which checks**: those of other contracts that passed before the first
  turn, failed in this attempt and were not asked about in this run.
- **How**: the app and its services are stopped (`RunningApp.stop`: on Windows
  a file one of them holds open cannot be replaced), the attempt's files are
  kept as `refs/contexer/<run>/asked`, with what the app wrote before it
  ended, the files of `<run>/0` are put into the project (not the secret
  files, which no snapshot holds), the app is started (with an install when a dependency file
  differs), and the checks are replayed alone, with a second try. An attempt
  with no changed file is that code already: what it showed is the answer,
  and nothing is started.
- **Afterwards** the app is stopped again and the attempt's files are put
  back in a `finally`, so also on an error and on Ctrl+C. The next replay
  starts the app, as after any change of files; an install, and an
  `[app] reset` that does not ask the running app, are run again on the
  attempt's files at once (the reset after the services were started again,
  as it may need one; when one does not start, the run says that the reset was
  not run). When the app does not end, no file is changed and the code could
  not be asked; nor could it when the files of `<run>/0` cannot be put in, or
  one of them is a database that a program has open. An app that does not end
  afterwards does not keep the attempt's files from being put back. When they
  cannot be, the run ends on that and names `contexer restore RUN --attempt N`.
  A database that a program opened in the meantime is named with that command,
  and the run goes on.
- **What was saved in that time** (`graph/saved_meanwhile.py`, #418): before the
  attempt's files go back, each file is compared with `<run>/0` and
  `<run>/asked`. One that is as in neither was written since. It is kept in
  `<run>/during-asked-1` first: the code as it was found, with only such files in
  it. The next such time of the run has the number 2, so no text is written over.
  A new file that is in the way of none of the attempt's is somebody's from then on
  (`ShadowRepo.made_meanwhile`, read from those snapshots' messages, so a resume
  and `contexer restore` know it too). It is treated as what was left out when the
  run began: no later snapshot of the run holds it, so no diff, no model that
  reads one and no pull request does, and no restore removes it or writes over
  it. When the attempt's code needs it, the hand-over names it as any untracked
  file (`left_behind.py`). What a later turn writes into it is in no diff either.
  Any other file is as in the attempt again, also one that was deleted,
  and one line names it with `contexer restore RUN --during-asked N`, which brings
  back those files alone, a new one too when it is not as it was saved then.
  Letters count as on the disk: on Windows and macOS `docs/` is `Docs/`. Whether a person or the app wrote a file cannot be told,
  and the line says so. What the snapshots leave out is not in question: logs,
  build folders, what git ignores, files that hold secrets. Nor is a lock file
  when no `package.json` was saved and an install ran for the question: that writes it.
  With nothing saved there is no line and no snapshot. Limits: a check that was
  replayed while somebody edited that code is believed all the same, and a file
  that is saved in the moment between that look and the restore is lost.
- **Who else asks**: a run that replaces how the pages look opens a few of them on
  that code, by the same function (`on_the_found_code`; decision 0008). It starts
  the app again on the attempt's files at once, for the build that start makes.
- **A file that a program has open** (Windows) is not put back, and is named.
  `asking.json` then stays and lists it under `left`: the rest is back, so what is
  written from then on is not taken for a person's (`files_are_back`).
- **A kill in between** leaves the project on the code as it was found, and
  `asking.json` in the run's folder, which is written before the files are
  changed and removed when they are back. `runs show` reads it and names the
  command (`resume_point.py: asking_line`), and a resume puts the files back
  and says so. No other run starts, and no older one is resumed, while the
  files are as that kill left them (`resume_point.py: settle_left_asking`): its
  first snapshot would be the old code, and what the attempt made would be in
  no diff and in no file. The message names the ways out: put the files back,
  resume that run, `contexer restore RUN --attempt 0` to go on without its
  work, or delete `asking.json` to go on from the files as they are. The restore
  and the resume keep what was saved since the code was put in, after the kill
  too, as the run itself does.
  "As the kill left them" is read from the files the attempt changed,
  each as in `<run>/0`, or some as in `<run>/asked` when the kill came while
  they were being replaced. What the app wrote while the checks ran is not
  asked: it writes that on either code. Nor is a lock file beside other files:
  the install made for the question may have written it. A new file says
  nothing either. When one of those files is neither, or
  all are the attempt's, somebody went on from there: the run removes
  `asking.json`, says so in one line and starts. `contexer run` asks this once
  before it drafts, under the run lock, because a run that is working has the
  same file for the seconds it asks (`run_cli.py: _left_by_a_kill`). The file
  of a run whose `run.json` holds an end of its own is ignored; "cancelled" and
  "internal_error" are none, as a run that was resumed after them and killed
  still has that `run.json`.
- **The answer**: only a check that fails there in the same way is not
  judged, and one that opens the `[auth]` sign-in page while it is signed in and
  that the app sent away from it there (#613, `found_code.py: _sent_away`): when
  that happens is a matter of milliseconds, so it fails in other words each time.
  Not one that is sent on from another page, since any visitor of "/" may be, and
  not one that expects an address: such a check can pass that way. The same way is the same step, failed expectations with what they
  saw, closest elements, first exception and failed requests
  (`facts.py: same_failure`). Of a `count` that failed only "too few" or "too
  many" is compared (`facts.py: _too_few_or_many`): one more row is another
  number and another name, and the same failure, while a button the change took
  away is not the row the checks stored. In any other text a number may be
  larger there, where the check is asked later, and none may be smaller. So "0
  rows" here and "13 rows" there are one failure, and a person reads both. The
  status of a request always counts. One that passes there stays a
  regression for the rest of the run, whatever the data becomes, and the
  repair prompt says that the data is not why (not when files the app wrote
  in the project went back with the code: then that is not known; and not of a
  check a rule doubts). So does
  one that fails there for another reason, one under which the app's server
  failed there, and one that could not be asked: an app at `--url`, an app
  that does not start on that code, a check the app stopped, and a run whose
  coding turn changed an `.env` or a package, which no snapshot holds. A secret
  file that a turn deleted and Contexer put back is no such change. And an
  app that may not be that code is no answer either (`_not_that_code`): its
  install failed (`install_problem`), or a service outlived its command and
  went on (`kept_services`), so it may run the changed code.
- **A doubted check** (`CheckResult.in_doubt`: the page may be right) is asked
  about as any other. The doubt is a part of what two failures are compared
  by (`facts.py: failure_words`): a failure in doubt here and a plain one
  there, or the other way round, are two. One in doubt on both codes is not
  judged, with the doubt beside what it saw. One that stays a regression is
  repaired as any other (`facts.py: _failures`), for a page did pass it, but
  for one: the page does not tell the item it is about any more (`not_told`,
  section 5). A line of explanation between a heading and its list does that,
  and a coding agent asked for a repair would take the line away again. No turn
  is spent on it. It is still a regression, so the run does not succeed, and a
  person decides.
- **A later attempt** is compared with what the check showed then, on the
  attempt and on the code as it was found (`facts.py: _fails_as_found`): one
  that repaired what the attempt before it broke, and fails now only as that
  code did, is not charged for it.

**What the run makes of it.** That a check fails on both codes does not say
why. A migration that renames a column and forgets a page does that, and so
do a table made again without its rows, a row the new form stores that the
old page cannot show, a delete that no longer deletes, and rows a coding turn
deleted. So the gate leaves the check out (`GateDecision.fails_as_found`), the
attempt that proved the goal is kept, and `finalize` always ends the run as
`needs_human`, with the check, what it saw on both codes, what to look at and
how to avoid the question (`GateDecision.to_judge_line`). The pull request is a
draft with the check at the top. A count that grows from replay to replay on
both codes looks like proof that the replays store what is counted. It is not:
a form that now stores two rows for one submit gives 3 and 5 on the change and
6 and 7 on the code as it was found. What a run that succeeds says beside its
result (a coding turn that was cut off, a flaky or a stubbed check:
`facts.py: _caveats`) such a run says too, for the person who decides.

One such run ends on another attempt. When the repair a review asked for leaves
an earlier check failing on both codes, and the attempt it was asked on did
not, the repair is undone as one that broke a check is (`score`): the run
succeeds on the attempt that passed, with a caveat that names the check. So is a
repair of which nothing was seen, because the app stopped its checks (429, signed
out) or Contexer could not sign in: it is said to be one that could not be checked, and why (`repair_not_checked`,
#473), and not one that broke a check. Where the sign-in worked on the attempt that passed, that is said too, as the
repair may be why, with the files of the repair that name the sign-in.

**The next run** finds the check failing before its first turn, so it is
stale there. `RunOutcome.not_judged_since` says which run could not judge it,
the baseline reads that from the earlier runs' `run.json`
(`baseline_reuse.py: not_judged_since`), and every place that lists the check
as already failing says since when it is not judged. That run can succeed
beside it, and its pull request is a draft all the same, with the run that
left the check to a person (`handoff.py: left_open_checks`): otherwise running
again would be the way around the person. A run whose own work makes the check
pass opens an ordinary pull request, and its record still names the first run:
that work may never land. What ends it is a later run that replays the check
before its first turn and sees it pass, or a check that is removed. The same
goes for a check of a contract that never passed whole (#319), when it passed
before the run that left it: the next run leaves it out as never built and
does not replay it after a turn, so its pull request stays a draft. A baseline
with passes reused from an earlier run ends nothing: nobody saw those in that
run, and its record does not say which they are. Without that folder (a new
checkout, CI) nothing is known of it.

A check that was set aside and passes in a later attempt counts as any that
ran, and a run that succeeds names it in a caveat: its pass may rest on data
that has changed since. One that passes after a turn that changed no file is
flaky, as before (`_flaky_on_the_same_files`), and one that fails and then
passes on the code as it was found counts as passing there, so it stays a
regression.

The cost is one start of the app and one replay of those checks, once for a
check in a run. Limits: a check the change broke that also fails in the same
way on the code as it was found is not repaired but left to a person. Data
in a file git tracks goes back with the code, so such a check passes there
and stays a regression.

Triage and the Diagnoser are told what code knows of the change
(`crew/triage.py: _known`, `crew/diagnoser.py: known_of_the_change`): the
goal's contract (a failing check of any other is an earlier one), whether
the baseline ran, the checks the change broke or that are not judged, and
the files the change touched (at most 12 named). The run view says "broke"
only of a check the state holds as a regression; another earlier check that
fails is said to fail. No model takes part in any of it.
An approved contract that never passed is an earlier contract to a run only
as far as it works (#319). Approval comes before the first turn, so a stopped run leaves an
approved contract for something nobody built. `contract/unproven.py` notes,
outside the project and the contract's hash, the first approval of each
contract: in a run (`GraphController._answer`, `run_cli._approve`), and with
`contexer contract approve` for one Contexer drafted, unless the file or the
last commit holds an earlier approval (`history.py:
approved_in_last_commit`): it may have passed then.
The note goes when a replay passes every check of it at that hash: at the end
of a run, on the files it leaves (`GraphController._note_passed`), in
`contexer verify`, and in the replay of the MCP server and the stop hook.
A noted contract may work all the same: `contexer contract approve` also
notes one for a feature the app has, and a commit from elsewhere can build
one. So the run asks the app. `GraphController._set_others` keeps noted
contracts apart (`ctx.unbuilt`), the baseline replays them with the earlier
ones, and `facts.py: take_up` settles them. A check that passes there is
guarded like any earlier check: replayed after each turn, a regression when
it fails, repaired. When all of a contract's checks pass, its note goes too. A
check that does not pass there was never delivered: it is not stale, not
replayed again, not in the gate, and said once with the reason and how to
build or drop the contract (`baseline.never_passed` in `run.json`). A
contract of which only a part passed is a copy for that run, with those
checks and their descriptions as its goal, so nobody is told to keep the
rest; the file stays as it was approved, and a pass of the copy, with a hash
of its own, does not remove the note. The implement prompt and the Planner's
brief are written before the baseline and name no noted contract; what is
guarded is added to the prompt after it. A resume settles them again from
the checkpoint. When the baseline could not run, nothing says what works:
the run names them, replays them after each turn, does not judge the ones
that fail (`_unjudged`), and does not tell the coding agent to keep them.
A noted contract with a check that starts from undefined `data` is left out
and said, or it would stop every replay. With `replay_others = false` none
of this happens. A run of the same goal
builds against it: with `--yes` at once, at a terminal when the person says
yes (`cli/leftover.py`; checks that only `--yes` approved are then approved
in the person's name). The note holds a hash of the goal's intent
(`IntentStore.digest`): when that changed, the checks are drafted again.
Approving other checks for the goal in a run removes the contract that never
passed (`drop_replaced`), after the approval is written, so a stop in between
leaves two approved contracts and not none. One the last commit holds
approved, or may, is named and left to the person: git would show it as
deleted, and the stop hook and the gate report that. `contexer contract
approve` removes nothing and names it. A correction that changes no check
refreshes the hash in the note. No note means an earlier contract: one written by hand,
edited and approved by hand since, from an earlier version, or built by
`contexer issue build`. Every doubt ends there, since a needless replay is
seen and a missing one is not; a pass whose note cannot be removed is said
(a caveat of the result, a line of the run). Each contract has its own file,
so two programs cannot write over each other's notes. Limits: notes are of
one machine and one project folder, so a clone or a moved folder has none;
and this is no guard: a program that runs as the user, the coding agent's
code too, could write a note, and a later run then says of a check that
fails at the baseline that nothing shows it ever passed, not that it was
already failing. The gate reads no note and replays every approved contract.
`contexer verify`, `contexer replay`, the MCP server and the stop hook have no
baseline, so a failing approved check fails there. Limits: a check that was
stale at the baseline and is broken again later in the run stays stale; and
files the app writes during the replay are in the first attempt's changed
files.

A second run on the same commit does not replay the earlier checks that
passed there (`graph/baseline_reuse.py`). A baseline that ran leaves
`baseline/reuse.json` in its run folder: a key and the checks that passed.
The key is the commit, each earlier contract's id and content hash,
`contexer.toml` as the run reads it, and Contexer's version. A project has
a key only when `git status` shows nothing changed and nothing untracked
outside `.contexer/`; a folder that is no repository has none. The newest
of the last 30 runs with the same key is used, the run says
"N earlier checks passed on this commit (sha) in run R ...: they are not
replayed before the first turn", and `run.json` has `baseline.reused` and
`baseline.reused_from`. Only passes are reused: a check that passed on
these files counts against the change if it fails after it, which is the
strict reading. A check that did not pass then is replayed again, because
"already failing" takes a failure off the change's account and is never
said from memory. Limit: what git ignores (a local database, `.env`,
`node_modules`) is not in the key, so an earlier check that fails now only
because one of those changed is counted as broken by the change.
`CONTEXER_NO_BASELINE_CACHE=1` in the environment replays everything.

The run keeps the seconds it spent in four phases, measured around the
graph's nodes (`graph/facts.py: PHASES`, the state's `phases`): `baseline`
(the node above, with the project's own commands it runs), `turns` (`coder_turn`), `replays` (`test`, and the one
replay `finalize` makes of the checks that were failing before) and
`review`. They are in `run.json` (`phases`), in the `end` event, on the
`Time` line at the end of a run and in `contexer runs show`:
`baseline 1m 35s · coding turns 4m 00s · replays 19m 10s · review 31s ·
the rest 8m 43s`. The rest is the run's duration less the four: waiting
for approval, the app starting, Contexer's own agents. A resumed run goes
on counting from its checkpoint.

Per attempt *n*:

1. **Agent turn**: implement (attempt 1) or repair, with the remaining budget
   and `turn_timeout`. The session is resumed unless a fresh one is needed.
2. **Tamper guard** (`_ContractGuard`): the contract files are compared with
   the bytes saved at the start; any change is put back and the run ends
   `tampered` (a repair of the looks alone is undone instead, and the pass
   before it stands: `look.py: undo_advised_repair`). `finalize` compares them
   once more, after the app's code ran, and a change always ends the run
   `tampered` there; every replay reads `contexer.toml` from the saved bytes
   (`RunContext.config`).
3. **Snapshot** `refs/contexer/<run>/<n>`; changed files are the diff against
   the previous state the agent started from.
4. **Agent failure**: a failed turn with no changes ends the run
   (`agent_error`, or `budget_exhausted` when the budget ran out).
5. **Prove**: start the app (`open_app`), or restart it when files changed since it
   started, with a reinstall if dependencies did, or `ensure_running`. An app that does not start
   becomes an `error` attempt whose log goes into the repair prompt. Otherwise
   all checks run (target plus regression contracts) in
   `runs/<run>/attempt-<n>/`.
6. **Score** (`_score`): +1 per proven verified check of the target contract,
   −2 per proven refuted check of another contract (a regression costs double),
   −1,000,000 for an attempt where the app did not run.
7. **Keep the best** (`controller/shared.py: kept_over`, the one place the
   order is): the attempt with less held against it (`not_passed`; a check
   of another contract counts double, as in the score) is kept, then the
   one with the higher score. On a tie of both, an attempt that no longer
   passes a check the kept one passed is not preferred (the earlier one
   stays); otherwise the one that met more of what the checks expect is
   kept (`expectations_met`: the expectations that held, by each check's
   recorded outcomes; one that was not looked at, after a step that could
   not act or in a check the app stopped, is not met). With as much met the
   later attempt is kept when it failed in another way, and the earlier one
   stays when it failed in exactly the same way (the same signatures: a
   repair that changed nothing a check saw is what `rollback_and_retry`
   goes back from). Fewer expectations met keeps the earlier attempt and
   does not put the files back (#309). A check
   that failed is held against an attempt, a regression among them, and so
   is a check with no verdict (the sign-in failed, a step
   could not act). A check the app stopped (a 429, signed out:
   `RunResult.not_checked`) is not, and neither is one that was failing
   before the run: a repair that fixes the failing check and has another
   check rate limited is kept over the attempt it repaired (#292). Neither is one
   that fails on the code as it was found too (#370), and on a tie a pass of
   it in the other attempt does not count for that one. A worse
   attempt is reverted to the kept one (`shadow.restore`), reinstalling if
   the revert changes dependencies. An app that did not run is never kept,
   but for a port that was taken or a browser that did not start: that says
   nothing of the change, and the run ends with its files in place. When an attempt proved more of the goal than
   the one that is kept, the note on it and the run's last line say so, with
   what was held against it and the `contexer restore` that brings it back
   (`facts.py: proved_more_line`).
8. **Signatures** (`_signatures`): for each proven, not-verified check,
   SHA-1 (10 hex) of the verdict, the failed expectations with their actual
   values, the failed step and the first page error. If a signature survives
   a repair unchanged, or the attempt was reverted, the next repair starts a
   fresh agent session focused on that failure. So does a session that
   costs more to continue than a fresh one to start (Triage, below).
9. **Repair prompt** (`controller/prompts.py: repair_prompt`): the app-start
   error or reasons, a failure bundle per failing proven check (failed step,
   expected vs actual, up to 3 exceptions, 3 counted requests (`GET
   /api/boom 500`) and 3 console errors, and when
   blocked up to 25 lines of what the page offered, cut around what the
   step names), the checks already
   passing by name (keep them passing), a revert notice, and the repeated
   failures. Each thing is said once: an error line or a page that a later
   check saw too is a pointer to the first check that showed it, and one
   value from the page is cut at 400 characters with the number left out.
   The last 25 server-log lines are in it when one of them says something
   went wrong (an error word, an `E...` code, a 4xx or 5xx) or when no
   check could run. A continued session is not told the job again; a fresh
   one gets the goal, the rules and the checks that do not pass spelled
   out, every check when none could run (`docs/production/cost.md` §8).

**A second coding model** (`[agent] escalate_model`, `escalate_after`). The
run starts on `[agent] model` and can switch once to a stronger one. The rule
is code (`graph/facts.py: escalation_due`), and no model is asked:

- `score` counts in the state, as `stalled`, the repair attempts in a row
  that did not raise the best score: the number keep-best compares in step 7.
  A repair that proved one more check sets it to 0; one that failed in the
  same way, moved the failure, was reverted or left the app not starting adds
  1. The first attempt is not a repair and is not counted. Checks approved
  again after a correction set it to 0, and the one repair a review asks for
  never reaches the count.
- `triage` then makes the decision itself when `stalled` has reached
  `escalate_after`, the run is still on the first model, and a fresh session
  is a legal move (a round and money are left): the move is `fresh_approach`
  with source `rules`, the Triage model is not called, and `escalated_at` is
  set to the next attempt. The reason is the line the run prints:
  "Switching the coding agent to M after N repairs that did not help".
- `diagnose` writes that turn's prompt as for any fresh session (the first
  instruction, then what the browser saw) with the Planner's brief after the
  instruction, and `coder_turn` runs it on the second adapter
  (`RunContext.coder`), a second instance of the same agent built with
  `escalate_model`. The files are the ones keep-best left. Every later turn,
  the review's repair too, uses that adapter and its sessions.
- Nothing else moves: the switch adds no round, the budgets are the same, and
  only a check replayed by code proves the work.

`Attempt.model` records the model of each attempt; `RunOutcome` keeps
`agent_model` (the first), `escalate_model` (the pair that was set) and
`escalated_at` (the first attempt built with the second model; null when the
run never switched). `escalated_at` is in the checkpointed state, so a resumed
run goes on with the model it had reached; a resume that is given no second
agent for such a run is refused. `cli/run_resources.py: escalation_agent`
builds the second adapter and refuses, before anything is spent and with exit
code 2, a setting that would do nothing: an adapter whose `sets_model` is
false (the scripted agent, whose `--model` is its turns file; Claude Code,
Codex and OpenCode all take a model), and an `escalate_model` equal to the
model the run starts on. The count is worked out in one place,
`escalate_after_for`, for `contexer run`, the issue build and `contexer
doctor`. `[agent] escalate_after` is unset (None) by default: the count is
then 2, lowered to the rounds minus 1 so the last round is the second
model's (one repair with the default 2 rounds). A count that was written is
kept as written and refused when it is not below the repair rounds; a run
with fewer than 2 rounds is refused whatever the count, since the second
model would never get a turn.

**A check that may be what is wrong** (#284). `score` ends a run as
`needs_human` before its rounds are used up when every failing check of
an attempt failed in exactly the same way as in the attempt before
(`repeats`), each of its failed expectations is `present but not visible`,
and the turn between the two changed files that were kept
(`facts.py: never_seen`). The element is on the page, so the code has
what the check asks for and a further coding turn would be paid for
nothing: the reason names the check, what it expected, what it got and
why, and says the check may be what is wrong. Code decides it and no model
is asked. Any other failure beside these (another check, a judged
criterion, a step that could not run), a failure that changed between
the attempts, or a repair turn that changed no file, and the repairs go
on as before.

**A failure that repeats exactly** (#309, #250). `score` also ends a run
as `needs_human` when every failure of the latest attempt was seen, with
the same signature, three times in a row (`facts.py: same_failure_run`,
`SAME_FAILURE_LIMIT`): the attempt, its repair, and the one attempt in a
fresh session that Triage's rule gives a failure that repeats. The count
is made for each check on its own (`same_failure_runs`): on a live run
attempt 1 had six failures and attempts 2 and 3 the same one, and a count
of whole attempts that failed alike never reached three. A failure that is
new in the latest attempt has had no repair yet, so the run goes on. A run
that ends at its attempt limit says the same doubt of a check that failed
in exactly the same way twice or more (`repeated_line`); what it ends as
does not change. The reason says "the same
failure three times: the check may be one no page can pass, or the cause
is outside the code", and names the check, what it expected and what it
got. A repair turn that changed no file ends the count, also when a local
database is another one after it: the app writes to that by itself. With the default
of 2 repair rounds the rounds end at the third attempt first, so the rule
changes nothing there; it stops a larger budget from being spent on a
failure no turn moves. Seen on a live run: attempts 2 and 3 failed with
identical signatures on checks no page could pass, and the third turn
cost 1.5M tokens. When the Diagnoser's lead before the latest attempt
said the check may be wrong (`found: check`, below), one more identical
failure is enough (`DOUBTED_CHECK_LIMIT`, 2). Code counts the signatures
in both cases. Where a second coding model is set (`escalate_model`) the
count is of one model's attempts and is not made before the switch, so
the stronger model still gets the turns it was set aside for.

**A check no correct page can pass** (#250, #312; `graph/doubt.py`,
`crew/checkfacts.py`). Seen on three live runs: a drafted check turned a
"Starred only" filter on and then pressed a button inside an item the
filter had just hidden, and a sibling check expected that item hidden.
The Diagnoser answered "the code" each time, its leads told the coding
agent to change the product, and on one project the correct filter was
removed, every check passed and the run said Succeeded. Code now reads
four facts from the checks, with no model: a step acts inside an
item right after a control whose name has the word "only" was turned on,
and no earlier step did anything to that item (`hidden_by_only`); another
check of the contract ends where that step begins and expects the item
hidden, or none of its kind (`sibling_hidden`); another check has the same
steps, to the letter and from the same start, and expects the opposite of one element
(`contradicts`, by the rule the approval has: `contract/filters.py: opposed`);
and an expectation counts, inside an item, what the item's own name holds
(`own_name`, #321, section 9). Two checks are compared with each one's
id taken out of its names, because drafted data was often prefixed
with it. The id and nothing else: two checks that type "q1" and "q2", or two
dates, into a search field differ in what they ask, and a review of the first
version saw a real failure of the second blamed on the check. Setting a check
aside is meant to be hard: where code is not sure, the run repairs as before.
`own_name` is the failure only when the replay found it so
(`ExpectationOutcome.by_own_name`) for every expectation that failed:
without the elements that show all of a text the check typed for the item,
and hold what is looked for in nothing else, the count holds
(`verification/checks.py: only_by_name`). A badge that is still there, a
"☆ Star" button in the item "Star the report", a button that is missing,
or a page that shows the name in a link's label, alone or with other words
(a text count leaves it out, so a right page passes), is repaired as before.
A further fact is what the replay saw: all that failed is a name expected to
be gone that only an older element with a longer name still holds
(`held_before`, #346, section 5). Another is that the page has the heading an
item is `under` and does not tell where the item is (`not_told`, #350,
section 5); it counts whatever else of the check failed. And a third is a
value of a row that no step of the check touches, where the page has always
said another one (`never_said`, #404, below). A fact is the failure
(`checkfacts.suspected`) only when the replay stopped at that very step
because the page did not have the item, and for `hidden_by_only` the
item's name is nowhere in what the page offered; a check that passed
before the change is doubted for `not_told` only. Such a failure is set
aside: the repair prompt names it and does not show it, the Diagnoser is told
of it and not asked to explain it, and a lead that names the check, its item or
its filter is not passed to the coding agent (`diagnoser.py: lead_names`).
The other failures get their repair turns as before. A `changed` that cannot
be told (#420, section 6), and an `order` that a board of columns does not tell
(#579), are set aside only when nothing else of the check plainly failed. When every failure
that is left is a doubted one, `score` ends the run as `needs_human` with
"the check may be one no correct page can pass" (with "or the app did not do
it" for a fact the replay saw), the fact, and what to do
(correct the check, `contexer contract approve ID`). Nothing is passed,
failed or dropped by this: the check is replayed as before, and if a later
attempt makes it pass the run can succeed, with a caveat that says a rule
doubted it and that the change is to be read. Limits: a filter named
"... only" that should show an untouched item ("Active only") and wrongly
hides it stops the run for a person instead of a repair; a lead that says
the same in other words is not caught; nothing compares a diff with the
goal's sentences.

**A value nobody changes** (#404, `contract/untouched.py`). Seen live: a
check edited one loan and expected "Balance $20,000 | Rate 0%" of the other,
which has always said 6%; the app was right and was repaired for it. The rule
compares an expected text with the rows of the page (below). It speaks only
when one row has the same text with other numbers, shares at least one of them
and more than any other row does; no step names that row, and a step names
another row of the same list; and the numbers that differ are typed by no step,
are not given by the goal in a sentence with the same word, are not a count
that goes on by one, and are not the number of another row in that place. A
value in words ("Paused") is not compared.

- In a draft it is a flag. It goes back once when the check says that the other
  rows stay as they are, and `settle` takes the page's own text there and nothing
  else. That is read by `contract/stays.py`, from whole statements about what the
  list holds: "the other loans stay unchanged", "changes only that loan", "is not
  saved". "The other loans keep their balance and get the new interest" and
  "changes only the selected currency" say no such thing, nor does a statement
  with "not", "until" or "except" about it. A share or a total has to change, and
  so has a row that gets something from another: when the goal or the check says
  that, nothing is asked and no check is doubted. A sentence it does not know is
  taken for one that says nothing: the flag stays, and a person reads it.
- A replay that fails keeps what the page says instead
  (`CheckResult.page_says`), and says it beside the expectation. That alone
  is no doubt: the change may have broken the row. `score` compares it with
  the page before the change (`graph/untouched_rows.py`): the rows the checks
  were drafted from in this run, or else what was read in `baseline`, before the
  first turn, of at most three pages of the app that the approved checks open
  (`runner.py: app_address`, as for a `goto`). That reads and
  presses nothing. The same text on both, for all that failed, is a doubt. What
  was not read is no doubt, and the check is repaired.

**What code reads of a page** (`verification/readfacts.py`). The rows of its
lists are those of `rows.js` (decision 0007), and its fields are grouped by form
and by the heading above them, without a sign-in, a search box or a single
field. They are read for a draft and for a failed check, and are never a reason
for a check to pass. The script stops after 8 s and gives no rows then: half a
list would read like all of it. A draft gets them as lines after the outline of the page,
at most 4,000 characters, the lists the goal names first
(`pagefacts.py: fact_lines`): masked, each text as JSON on one line. Whoever has
that text has the facts (`rows_in`, `fields_in`). They are read back only from
right under the heading Contexer writes, so a line like them anywhere else is
the page's text and no fact. What is not sure is left out: a page of more than
10,000 elements has no rows here, no more than 400 fields are read, each reading
has 15 seconds, and a row that has a secret in two of its texts is dropped.

**The coding agent's own doubt** (`doubt.py: doubt_sentences`). What the
coding agent says while it works and in its last message is searched for a
short list of phrases ("contradict", "weakens the feature", "cannot both",
"check is wrong", "conflicts with the goal"...). At most three sentences
of a turn are kept, masked and cut to 300 characters
(`AgentTurn.doubts`), and the end of the run says each as "The coding
agent doubted a check: ...", in the reason, `run.json` and the pull
request, as a caveat on a run that succeeded. It is a remark to read. It
never changes what a run ends as.

**Terminal states**: `succeeded`, `failed_checks`, `needs_human` (only
unverified checks, or the app did not start, after the last round; or every
approved check passed and a browser check drafted from the review's note was
refuted, `crew/review_check.py`, or a field of the form loses what is typed into
it, `graph/other_fields.py`),
`budget_exhausted`, `timed_out`, `tampered`, `agent_error`, `app_error`,
`cancelled`, `internal_error` (a fault in Contexer: the files are put back as
for a stopped run, and the traceback is kept in the run folder as `crash.txt`).

**What a pass does not know** (`graph/facts.py: _caveats`,
`RunOutcome.caveats`): `succeeded` means every check was proven in the
browser, and nothing more. When the review could not finish or run one of
the project's own commands, or the coding turn of the attempt that is handed
over was stopped at `turn_timeout` (`AgentTurn.status == "timeout"`), the run
still ends `succeeded` with exit code 0, and its reason goes on in plain
words: the project's tests are not known to pass, or the agent's work may be
unfinished. The same goes for an attempt whose install failed and whose app ran
without it (`RunResult.install_problem`). The terminal prints that last line with the warning mark instead
of the tick, and the same sentences are in `run.json` (`caveats`), the
report, the pull request body and the `end` event of `--json`. A stopped
turn whose checks failed and that a later repair turn completed is not said
again at the end.

**End state**: a successful run leaves the last attempt. Otherwise the best
attempt is restored; with no usable attempt the baseline comes back. A
tampered run restores the best attempt or the baseline. The project is never
left worse than it was found.

**Ctrl+C** (`on_exit`, registered first on the `ExitStack` so it runs after
the app has stopped): the agent's process tree is killed (or the OpenCode
session aborted), the unfinished work is snapshotted as
`refs/contexer/<run>/stopped`, the best attempt or the baseline is restored,
the evidence is written with the outcome `cancelled`, and the command exits
130. `contexer restore <run> --stopped` brings the unfinished work back.

**Implement prompt** (`implement_prompt`): the checks, not the agent's
judgement, decide when the work is done; the goal; the contract "executed
verbatim"; the other approved goals that must keep working; the project
summary; how the work is checked (`how_checked`: a new browser context for
each check, signed in; how long an `expect:` is retried, from
`verification/checks.py: EXPECT_TIMEOUT`; the command the app is started
with, from `[app] start`); and the rules: smallest complete change using the
exact names the checks reference; do not start a dev server; do not install
Playwright or browsers or write end-to-end tests; do not touch `.contexer/`
and do not read `.contexer/runs` or `.contexer/shadow.git`; do not commit,
push or rewrite history; no uncaught exceptions; reply with a short summary.
Where the goal calls a button or a link by a word in quotes ('an "Edit"
button') and the checks find it by a longer name that begins with it ("Edit
Car loan"), a line says so: show the word, put the name in `aria-label`
(`_words_shown`, #512). Seen live: the agent wrote the whole name on the
button, as wide as its card on a phone. Nothing is said of a name the goal has
too, or that a check looks for as a text. It is read from the goal and the
checks alone, and it decides nothing.

**Contexer's own records** (`agents/records.py`, #301). A coding agent once
spent five minutes of a turn reading the run's trace and an earlier run's
logs. Reads of `.contexer/runs` and `.contexer/shadow.git` are denied in the
configuration the agent is started with where it has rules for that
(OpenCode: `read`, `list`, `glob` and `bash` patterns; Claude Code: `Read(...)`
and `Bash(*...*)` in `--disallowedTools`; Codex: nothing, its
`--sandbox workspace-write` has no rule by path). The rules are a first
layer. For every agent, `graph/turn_events.py` counts the tool calls whose
inputs name a path under those folders (`Progress.records`, or the call's
line), refused or not; the count is `AgentTurn.records_read`, and the run
says it once a turn (`agent-notice`) and in its summary and report; `run.json`
has it for each attempt. The contract and `contexer.toml` stay readable.

### The graph (`graph/`)

The loop is a LangGraph graph with a checkpoint after every node. With no
model configured it applies the fixed rules above and writes the plain
prompts; `tests/test_controller.py` pins what those produce.

- **Before anything is spent.** With `[auth]` configured, the sign-in flow
  is tried once before the first coding turn and before checks are
  drafted. If it does not work the run ends `needs_human` with nothing
  built: a coding agent cannot repair the person's test account. The
  first run behind a sign-in on a real app paid for three turns before
  this existed.
- **A sign-in that fails after a turn (#286).** Seen on a live run: the click
  on "Sign In" timed out on a dev server that had just restarted, two repair
  turns carried that error, and in the third the coding agent rewrote the
  app's sign-in card so that the click would land. Now the sign-in is tried
  up to 3 times (see "Sign-in"). If it still fails, `test` asks which files
  of the change (everything since snapshot 0) name the sign-in
  (`facts.py: sign_in_files`, a rule on paths, the `[auth] url` segments and
  the names the steps find elements by, in the changed lines; its limits are
  in `docs/usage.md`). None: the decision becomes needs action, "Could not
  be checked: Contexer could not sign in", and `score` ends the run
  `needs_human` with no repair turn (`facts.py: could_not_sign_in`, beside
  `only_not_checked`). Some: the result stays the error the coding agent is
  shown, with the files named, and what the repair turn after it changed is a
  medium note for the person (`crew/reviewer.py: sign_in_repair_notes`,
  `for_person`: no repair turn, no hold on the pull request). The `verdict`
  event carries `no_check_ran`, which the terminal prints beside "0 of 0
  checks proven".
- **One budget.** `Budget.max_total_usd` (`[agents] max_usd`, `--max-usd`)
  covers the coding agent and Contexer's agents together. The engine tells
  the budget what the coding agent has spent; each turn is told what is
  left; a run that runs out ends `budget_exhausted` on its best attempt.
  Any limit that is reached, the token limit too, ends the run before the
  next coding turn. A call the provider did not price is priced from its
  tokens and the total is marked as an estimate: at `[agents]
  input_usd_per_mtok` and `output_usd_per_mtok` when the project sets
  them (for every model), else at the prices in the called model's own
  record, cached input at its cached price. `[agents]
  cached_input_usd_per_mtok` is the cached price for every model; with
  the pair and no cached rate, cached input is priced as input. Input
  written to a cache is priced at 1.25 times the input price on
  Anthropic (`budget.ANTHROPIC_CACHE_WRITE`) and as input elsewhere.
  Read and written tokens are inside LangChain's `input_tokens` for
  OpenAI and Anthropic, so `Budget.price` takes them out of the plain
  input and prices each token once. With neither, cost is unknown
  and is said as "unknown", never as $0.00. `contexer run`, `contexer
  test` and `contexer issue build` refuse a dollar limit they could not
  keep before anything is spent (`budget.unenforceable`): a model with no
  known price, or a coding agent that reports no cost (Codex, OpenCode)
  under `max_usd`. The header of a run says in one sentence what bounds its
  spending, or that nothing does (`cli/run_resources.py: _spending`).
  `contexer test` and `contexer issue build` read the
  same `[agents] max_usd` and rates (an issue build has no `--max-usd`
  flag, and says the refusal on the issue). Cached input: the
  Anthropic model marks the tools and the system prompt for caching, and
  OpenRouter is sent one `session_id` per model object (`llm/chat.py`).
  OpenAI and Azure cache by themselves from 1,024 identical leading
  tokens; they are sent a `prompt_cache_key`, which routes the requests
  that share it to one cache. `build_model` puts the project's part on
  the model (`project_cache_key`: a hash of the project's path), and
  `run_agent` sends the agent's own with each call (`agent_cache_key`:
  that, the agent's name and a hash of its system prompt), so the key is
  the same for an agent in a project on every run and never varies by
  run, step or time. A refused key is dropped like a refused effort
  (below). The trace line of a model call carries
  `gen_ai.usage.cache_creation.input_tokens` when the provider reports
  a write.
  A coding agent can overshoot within one turn: Claude Code
  checks its budget between its own steps, and one turn went from $2.42
  to $6.26 against a $5 limit.
- **A model per agent.** `[agents.<name>] model`, `provider` and
  `max_steps` for intent, planner, tester, challenger, triage, diagnoser
  and reviewer. An agent that is not named uses the default model.
  `contexer run` reads it for the five agents it runs and `contexer test`
  for its four (intent, tester, challenger, diagnoser); a model named on
  `contexer test --model` is for every agent of that run. A model that
  cannot be built, an unknown provider, and a provider with no model stop
  the command before it starts. The issue flow reads it too: `issue draft`
  for intent, `issue build` for the five agents of `contexer run`.
- **How hard a model thinks.** A reasoning model bills its thinking as
  output tokens. `[agents.<name>] effort` is `"low"`, `"medium"` or
  `"high"`, and `[agents] effort` is the default for every agent (the
  agent's own wins). Unset, nothing is sent. It is sent only to a model
  whose record says it is taken (`ModelCapabilities.reasoning_effort`,
  `llm/capabilities.py`), under the provider's own name (`llm/chat.py`):
  `reasoning_effort` to OpenAI and Azure, `reasoning.effort` to
  OpenRouter, `output_config.effort` to Anthropic. OpenRouter's model
  list says which models take it. For the other three it is a rule on
  the model's name, not a measurement: OpenAI's `o1`, `o3`, `o3-mini`,
  `o4-mini` and GPT from 5 on with no upper version (`gpt-5`,
  `gpt-5.4-mini`; not the chat, codex and pro variants; an Azure
  deployment counts when it is named after its model), and Claude Opus
  from 4.5, Sonnet from 4.6, Fable and Mythos from 5.2. Every other model and provider is
  sent nothing, and `contexer doctor` says so beside the agent. Measured:
  an Azure `gpt-5.4` deployment took `reasoning_effort` with a function
  tool on Chat Completions (2026-11-30). Reports say OpenAI's own API
  refuses that pair from GPT-5.4 on, which was not measured. So a refusal
  is made harmless: when a provider answers 400 and the message names the
  parameter, the model object drops the effort, repeats that one call and
  sends no effort again (`_drops_refused`, `llm/chat.py`; the same
  class drops a refused `prompt_cache_key`). The
  agent's transcript then carries `effort_refused` on its model lines.
  Any other error is raised as it came. A model named on
  `contexer test --model` runs every agent without the setting.
- **The estimate** (`crew/estimate.py`) is printed before a run: the most
  coding-agent turns and model calls it can make, from the caps in code.
  It is a ceiling, not a prediction.

```text
intent → reading → approve → coder_turn → guard_snapshot → ensure_app → test → score ─ pass ─► review ─► finalize
   ▲        │         │           ▲  ▲                                            │               │
   │        │         │           │  └──────────── one repair, when code saw something ───────────┘
   │        │         │           │                                               │
   │        │    correction       │                                            triage ── stop ──► finalize
   └────────┴─────────┴───────────┼──── correction ◄──────────────────────────────┤
                                  │                                            ask_user
                                  └────────────── diagnose ◄──────────────────────┘
```

`reading` leads back to `intent` when the person's answer changes what is meant.
Before the first turn, `approve` leads to `plan` and `plan` to `baseline`,
once: while the earlier contracts have not been replayed, or the project's
own commands have not been run (`baseline_commands` is not in the state).
After that `plan` leads to `coder_turn`. Checks approved again after work began go from `approve` straight to
`coder_turn`. `diagnose` leads to `score` and not to `coder_turn` when a failing check
passed, or failed for another reason, on the replay it makes for a cause that is not in the code (`score_again`
in the state). `guard_snapshot` leads back to `coder_turn` when the turn was stopped in a command that did not end and had
changed nothing (`go_on_after`), at most three times in a run (`facts.py: MAX_HUNG_TURNS`).

| Node | Does | Asks a model |
| --- | --- | --- |
| `intent` | Starts the app and reads what the page shows, then drafts checks from the goal, or redrafts them for a correction; saves the intent and an unapproved contract | The Intent agent, when a model is configured |
| `reading` | When a person is at the terminal and the contract is not approved: asks (`interrupt`) which reading of the goal is meant, for each one the draft marked as narrowing it. `1` or Enter marks the reading in the contract as `chosen`; any other answer is a correction, which takes the reading out, and the checks are drafted again. A question no answer came for stays open and is not asked again in the run | No |
| `approve` | Waits for a person (`interrupt`) unless the contract is approved at the hash the state holds | No |
| `plan` | Before the first turn only: reads the project and adds a brief after the first instruction. Does nothing with no model, a spent budget or `--no-plan` | The Planner, when a model is configured |
| `baseline` | Once, before the first turn. When there are other approved contracts: replays their checks on the project as found and keeps which passed and which failed. Unless the review is off: runs the project's own commands and keeps how each ended (`baseline_commands`). A run resumed after it does neither again | No |
| `coder_turn` | One turn of the coding agent; before it, the wall-clock and budget limits. After a resume into a turn that was cut off, it continues that turn (see Resuming) | No |
| `guard_snapshot` | Restores the files that define done if the agent touched them (`tampered`), snapshots the work | No |
| `ensure_app` | Starts the app, or restarts it when files changed since it started (see "The app runs the files it is judged on") | No |
| `test` | Replays every approved check in Chromium | No |
| `score` | Scores the attempt, reverts a worse one to the best, ends the run on a pass or when no round is left | No |
| `review` | Reads the diff of an attempt that passed: a scan, the project's own commands, the Reviewer. May ask for one repair, also on a model's note alone. Such a note cannot fail the run; a browser check drafted from one, replayed and refuted, ends it as `needs_human` | The Reviewer, the Prover, the Referee and the Checker, when a model is configured |
| `triage` | Chooses the next move among the legal ones | Triage, when a model is configured; otherwise the 0.4 rules |
| `ask_user` | Waits for a person's answer to Triage's question | No |
| `diagnose` | Writes the repair prompt from the browser's evidence; adds the Diagnoser's brief as a marked lead. When the brief says the cause is not in the code, replays the failing checks first, unless a failing server had them replayed already: if they pass, it leads back to `score` and no coding turn is spent | The Diagnoser, when a model is configured |
| `finalize` | Restores the best attempt, writes the evidence, settles the outcome | No |

- **State and context.** `state.py: LoopState` is plain data (ids, attempts,
  snapshot commits, the prompt, scores, decisions) and is all a later
  process needs. The browser, dev server, coding agent, snapshot repository
  and models are in `context.py: RunContext` and are built again on resume.
  Each attempt's `RunResult` is also written to
  `attempt-<n>/run-result.json`, because a resumed run needs the failures to
  write the next repair prompt.
- **Drafting looks at the app first.** Before the Intent agent is asked,
  the `intent` node starts the app, signs in when `[auth]` is configured,
  and passes it the roles, labels, placeholders and test ids of the page
  it lands on and of up to three pages the goal names, all marked as
  untrusted (`ui_snapshot`). A goal names a page by its path
  (`/app/symptoms`) or in words ("the opportunities page"): for words,
  code looks on the page it landed on for a link whose whole name is in
  the goal and reads where it leads (`gate/grounding.py`). Such a link is
  followed with a `GET`, only on the app's own origin, without its query,
  and never when its name or address says it signs out or deletes. No
  model picks the page. The pages that were read are said above the
  checks, in `contexer contract draft` and in the approval of `contexer
  run`: "Drafted from: /dashboard (after sign-in),
  /dashboard/opportunities", or that the checks were drafted from the
  goal alone. `contexer verify "GOAL"` reads and says them the same way.
- **What a draft is given of a page** (#351, `grounding.py: page_for_goal`).
  The whole outline when it has at most 12,000 characters. Of a longer page
  first a menu or header that a page before it has in the same words is one
  line, then an option list of more than 12 is its first six options, the chosen
  one and those the goal names, and then the page is cut around the names the
  goal uses, as for a failed check (section 5, `pagecut.py`): headings whose
  words stand in the goal in one piece ("saved loan" is "Saved loans"), what the
  goal quotes, then other names. A line says how many lines are left out, and
  the flags that say "on no page the draft read" are not given for a page that
  was cut. The outline is masked first and is never written to a run's folder;
  `result.json` keeps the first 4,000 characters, as before.
- **The app's starting data goes to both drafters** (#351): the reset command
  and the files it names (`appserver/reset.py: starting_data`), as untrusted
  data. `VerificationSession.compile` gives it to the drafter of `contract
  draft`, `verify "GOAL"` and of `run` without a crew model; the Intent agent had
  it before.
- **A redirect is said** (#342): "/dashboard/profile (the app sent the
  browser to /onboarding)". `gate/landing.py` decides from the two addresses
  and the goal's words. `Grounding.held`: it is a step somebody has to finish
  first that the goal does not ask for ("a workspace member" does not ask to
  choose a workspace), and the checks are not approved or passed unread. A name
  that can only be a step counts anywhere in the path (`/onboarding/profile`),
  one that may be a section (`/settings/billing`) only as its end, when the page
  that was asked for is gone from the path. With `[auth]`, being sent to the
  sign-in holds unless the goal names that address. Without it the sign-in is
  where a page that is still to be built leads too, so it holds nothing unless
  the app's first page is that sign-in, or it is another site's. A goal asks
  for the sign-in also when it is about registering or a forgotten password
  (#380), in the forms listed in `landing.py: _BESIDE_SIGN_IN` only ("register a
  loan" is about another page). For those words alone the draft goes on with a
  warning that it was made from the sign-in page (`made_from_the_sign_in`).
  When the steps of `[auth]` end on a step that is not the sign-in, no redirect
  is seen, and the app's address is what that page is compared with.
  `Grounding.warning`:
  a page the goal names was not seen. No query, fragment or segment that may
  be a token is said (`observer/network.py: without_tokens`).
- **Why a draft reads the app.** Checks
  drafted without it name things the app does not have, and a coding agent
  told to make them pass renames the app to fit; a live run did exactly
  that. When nothing runs yet the checks are drafted from the goal alone.
  The page is read as it loads, so names that only exist after an action
  (the label a new task's checkbox gets, the cards a search brings in)
  are still guessed. Reading the page again after the goal's first
  action is not done: which control to press and what to type would be
  chosen from the goal's words, which in code is a guess that submits
  forms on a person's app, and by a model is an agent acting before
  anybody approved a step. When no page was read, the approval
  says so first, above the checks, with why nothing could be started and
  how to tell Contexer to start the app (`[app] start`, or the app's
  folder): code cannot tell an app the first turn will create from
  Contexer started in the wrong folder. A `y` is then asked about a
  second time ("These checks were drafted without seeing the app ...
  Approve them anyway?"), and only a second `y` approves. `--yes` asks
  nobody and records the approval as `--yes (not reviewed by a person;
  the checks were drafted without seeing the app)`, which holds a pull
  request back as a draft like the other `--yes` record does.
- **A check must observe what it describes.** Code decides which checks
  are hollow (`contract/coverage.py: hollow_checks`), and only a bare
  page load can be: one that expects only `no_errors` under a description
  that is not about the page loading or about errors, or every check
  being the same page load under different descriptions. A check with a
  step that acts on the page is never hollow, and a second smoke check of
  the same page load is dropped without being set aside. A hollow draft
  goes back to the Intent agent once with the invalid ones
  (`crew/intent.py`); what is still hollow, and what the agent lists as
  `not_checkable`, is kept in the contract as `unobservable`, shown apart
  from the checks before approval and named in the run's last line. When
  that list is not empty and no check is left but a page load without
  errors, the `intent` node ends the run before approval, and `approve`
  does the same for a contract written or approved earlier
  (`Contract.nothing_tests_the_goal`). `contexer test`, `contexer
  contract draft` and a run with no model for its own agents apply the
  same rule in their own words.
- **For which reading of the goal the checks are** (#371,
  `contract/reading.py`). A goal such as "correct the values of a saved
  loan" can mean all five values or only the amount. Every question and
  every assumption of the Intent agent has a field, `narrows`: whether
  the reading it took asks for less than the goal's words can mean. That
  is the model's word, and no code reads it out of the text. A draft that
  leaves the field out, or hands such a choice in as an assumption, goes
  back once; after that it is used as it is, so a weaker model does not
  lose its checks. Each marked reading is kept in the contract as
  `narrowed` (`question`, `taken`, `left_out`, one masked line each),
  under its content hash.
  **What closes one** is a person. `contexer run` asks at a terminal,
  before it shows the checks: `1` or Enter is their choice (`chosen`).
  Wherever checks are approved, the reading stands beside them ("covers",
  "does not cover"), and an approval by a person settles it
  (`contract/store.py: open_readings`, asked of the approval each time
  and not written down). A redraft is told of every reading and every
  answer as a numbered list. It says in `repeats` which one a question
  asks again, so an answered question is not put twice; the words that
  code reads come before that number. The number decides only that. A
  question that takes a reading in other words replaces nothing: it is
  shown beside the checks, open, and not asked, and one that leaves
  nothing out is an assumption line. So a wrong number loses nothing, and
  a true rewording stands there twice. The model can say with `settled`,
  after a correction only, that the correction settled one: that is a
  model's word too, so it is shown beside the checks, told to the next
  draft, and open until a person approves, also when they had chosen it
  before. A later draft that takes the smaller reading again takes that
  word away. A draft that asks about a reading they chose and takes the
  other one counts as `settled` too; a `settled` that contradicts nothing
  they chose changes nothing. One it does not mention stays. An answer
  that only the intent file holds (from `contexer test`, or an earlier
  run) is their choice when a draft asks the same and takes the same: the
  reading is then in the contract as `chosen`. Not when the file has a
  correction too: the answer has no date, so a person decides. In the
  prompts of the Intent agent and the Reviewer the readings and the
  assumptions are quoted as untrusted, and in the first the behaviours: a
  model wrote them, from a goal that can be an issue. Who decided is said outside.
  **What stays open** is what no person settled: `--yes`, CI. A run that
  succeeds with one open says "Checks passed for a model's reading of the
  goal: ..." where it says "Succeeded" otherwise, in the summary,
  `report.html`, the issue comment, the MCP status and the first line of
  the pull request, which is a draft for that reason. `contexer runs`
  and `runs show` say that line again (`reading.py: said_of_run`; the
  list's `--json` has it as `first_line` beside an unchanged `outcome`,
  empty for a `verify`). One function has the order of what comes first
  (`reading.py: first_line`): what the review disputes (#314), then the
  reading, then what to read before merging (#355).
  A later replay that passes says in one caveat that no person approved
  the reading (`store.py: unread_readings`): `contexer verify` and
  `replay` with the job summary, `contexer_verify`, and the stop hook. A
  replay that fails says what is broken and not this. `run.json`,
  `result.json` and the `--json` end event hold the open ones as
  `narrowed`, the ones a person settled as `approved_readings` (one calm
  `Covers` row), and the draft's other assumptions as `assumed`; of those
  a choice between two readings that was not marked is written out. The
  outcome and the exit code are the checks', and unchanged. The key
  `narrowed` is written only when there is a reading, because an older
  version refuses a contract with a key it does not know.
- **A draft that names what the page does not have is drafted once
  more** (#287, `gate/redraft.py`). `contexer contract draft`, and
  `contexer run` when it has no model for its own agents, try a draft on
  the app before anybody approves it. A step of that replay that could
  not find its target goes back to the drafting model, once
  (`MAX_REDRAFTS`), with the step in the check's words and the line of
  near matches as data from the page. An expectation that found nothing
  does not go back, nor a step on something the goal names: both may be
  what the goal adds. Code decides the rest. A correction is used only
  when it is the same check with other targets (`renames_only`): the
  same steps with the same values, the same expectations, an
  expectation's target changed only where a step's was. The redraft is
  replayed, and kept only when fewer of its steps could not find their
  target; otherwise the first draft and its replay stand. One line above
  the replay says which: `Redrafted once: 4 steps named what the page
  does not have. The redraft is kept: every step found its target.` or
  `The redraft did not help (...), so the first draft is kept and shown
  as it was tried.` No model is asked whether anything passed. Not
  redrafted: a goal from an issue (its steps are not replayed again
  before a person approved them), and the Intent agent's draft in
  `contexer run` and `contexer issue draft`, which is not replayed
  before approval; there the `flag:` below says it.
- **What code reads in a draft goes back to the drafting model once**
  (#299, `contract/sendback.py`). Two kinds of finding: an expectation
  that holds whatever the steps do (`lint.py: cannot_fail`: a read-back
  beside other expectations, a `visible` text that held before the
  steps or that another name holds), and what the checks leave out
  together (`contract/gaps.py`, below). The Intent agent gets them as
  one more round after its own (`crew/intent.py`), so `contexer run`,
  `contexer test` and the issue flow have it; the drafter of `contexer
  contract draft` gets them as its one redraft when every step found
  its target (`gate/redraft.py`: a draft is redrafted for its missed
  steps or for its flags, never both, so it stays one more model call).
  The model proposes and code decides (`settle`). A check that had such
  an expectation is taken back under the same id only with the same
  steps, with every expectation that could fail still in it (that a row is
  there is one, though a button of the page holds its name), and with
  fewer flags. A check nothing was said about is never replaced. A new
  check is taken only when it closes a gap (one that only its new
  names reveal does not count against it, #326; and never more new
  checks than gaps asked about plus gaps those checks reveal, so an
  answer cannot grow the draft without end) and it has no
  flag of its own but the one that it only says what is gone (#381);
  a gap is closed only by a check that reads an element, so one that
  expects `no_errors` or an address closes nothing.
  `tests/test_coverage_gaps.py` scripts a model that ignores the round and one that answers it by gutting the checks: both end
  with the first draft and every flag printed. In `contract draft` the
  kept redraft is replayed, and one line says `Redrafted once: 5 flags
  said what the checks cannot see. The redraft is kept: no flag is
  left.` What is still flagged is printed as before, and a person may
  approve it. `--yes` stops at one kind of flag (next entry).
- **`--yes` does not approve a check no correct app can pass** (#317,
  `contract/kinds.py`). A flag is of one of two kinds. *Cannot pass*: a check
  that only opens a page and expects a style to have changed
  (#607, `itself.py`), as long as it does not wait and neither it nor the goal speaks of something that
  goes on by itself (a clock, an animation, "every 5 seconds"). Of a text or a value it is only a flag, as that may come from a
  server later. A saved contract that only `--yes` approved and that holds such a check is drafted again; two
  checks that cannot both pass, and two that expect the opposite, where the
  steps they share are the same as they are written (each check's own id
  taken out) and the element is what these steps made: it has a role, and its
  name is a text that they typed, letter case aside. Anything else can be
  there for one check and gone for the next: "Stop" while a reply is written,
  "Copied", an "Undo", also inside the item that was made, and a message that
  names it. A review found eight such pairs that a right app passed, and a
  list of what lasts a moment never ends. Whether a box is ticked is a flag
  too, as a server can take a tick back. So is an "Undo", "Restore" or "Cancel"
  pressed in the row the step before it took away: a right app can show it there
  for a moment (#568). *May prove too little, or fail an app
  that is right*: every other flag. A step inside an item a filter hides and
  an order against the goal are among them, although their words say that no
  correct app passes: both read words of the goal, and a review found right
  apps for each. With `--yes` a finding of the first kind
  that is left after the one round stops the run before any coding turn:
  exit code 2, the checks and the reasons named, the contract kept as a
  draft, and the commands to edit and approve it. `--approve-anyway`
  approves it all the same, because a rule can be wrong: an item that is shown
  at once and taken away when the server refuses it passes both of two
  opposites, and code cannot tell that pair from a real contradiction. It
  holds for a drafted contract, for `--contract` on a draft and on one that
  only `--yes` approved, for `--resume` where the checks are asked about
  (`--pr`, or a question that was left open; one that an older version left has
  only a number of flags, and is read from its contract), and for a leftover that
  only `--yes` approved, which is drafted again. `--contract` without `--yes`
  on one that only `--yes` approved goes on, and says it before the coding
  agent starts. What a person
  approved is not asked about again. At the prompt that kind has a line of
  its own ("No correct app can pass [a] and [b] ..."), and flags about the
  checks together are counted too. The comment on an issue says it above the
  command that approves. In all of these a check's text is a model's: one
  line, cut, with no control character (`oneline.py`). A run that ends without
  success names the flagged checks it was approved with and did not prove, in
  the summary and the report; `run.json` and
  the last `--json` event have `approved_flags` and `approved_cannot_pass`.
  `contexer deslop --yes` is not touched: code makes its checks, and each has
  passed on the untouched pages.
- **A check does not ask for a row beside its own open form** (#405,
  `contract/openform.py`). "Not saved" is not seen next to the form: an app
  that shows the form in place of the row is right too. When a check names a
  row in its steps, expects something of the open form (a field or a "Save" the
  page did not have, or the message of a refusal the goal quotes), and also
  expects a text the list had before, code takes the check apart, whatever the
  model is told. The texts are expected after the same steps and the form's own
  "Cancel" (`ID-kept`), where an app that changed the row in the page fails, and,
  when something was typed or emptied, after the same steps and the page opened
  again (`ID-reopened`), where an app that stored the refused value fails. The
  second only when the check itself opens the page the list is on. What the list
  shows while the form is open is then not looked at, and `ID-kept` says so. The
  control has to be called "Cancel", "Close", "Discard" or the like and nothing
  more ("Cancel subscription" ends something else, "Dismiss" takes a message
  away), and to be in this check, in one that presses the same button in the same
  row, or quoted in the goal. "Cancel" goes first; of two others none is taken.
  An address with a "#" is opened without it first, or nothing is loaded. With none
  the check is left as it is and flagged. Not when the goal says
  where the form opens or that the row stays in sight. Both drafters do it,
  before the draft is tried or flagged (`contract/drafted.py: mended`).
- **What a form's fields hold is not expected as text** (same module,
  `values_of_the_open_form`). Seen live: a check pressed "Edit" and expected the
  texts "8000", "4.5" and "150". A field holds no text, so no right app passes, and
  the coding agent wrote a line into the app for it. It is told by a number the
  row writes with a sign or commas ("$8,000", "4.5%"), right after a control
  opened the form and before anything is typed. The check goes back to the model
  once. Its answer is taken when each value is read from a field of its own by a
  `value` expectation that `equals` it, all else is as it was, and no other flag
  is new. The field has to have a name: nobody can tell which one a selector
  finds. And it must not have held that value on the page the draft read, or the
  check would pass with a button that opens nothing. "8,000" is not taken for
  8000: a field is compared letter by letter. A number is known however a country
  writes it ("8.000 €", "49,90 €"). What is left is flagged.
- **A check that only says what is gone is flagged** (#381,
  `contract/gone.py: only_says_gone`). A row that is `hidden`, or a `count` of
  it with `max: 0`, holds on an empty page too, with or without `no_errors`, so
  a "Delete" that empties the page passed. The flag names what is missing:
  something that must still be there. Every expectation of the check has to be
  one that an empty page passes. That includes `changed` alone, a count with
  no lower bound, and a `visible` page body. It does not include a count
  inside an item, which fails where the item is not there, nor what is not
  known of an empty page: its address, its title, its style. Steps are no
  proof, because expectations are read after the last one and that may be
  what emptied the page ("Yes" after "Delete", a search, a link to the same
  page). The check goes back once for one expectation more, unless something
  else about it goes back too: "change nothing else" and "one more" cannot both
  be followed.
  What the model adds is taken only where code can tell that a right app still
  shows it (`still_there`), because an expectation that a right app may fail is
  worse than a weak check whose flag a person reads. It has to be `visible`, or
  a `count` with `min: 1` and no `max`, of a role and a name, and the page on
  which the steps end has a line of that very role and that whole name. The role
  is one that shows itself (a heading, a button, a link, a field) or an item. A
  list, a table or a region only holds others: empty it takes no space, and the
  replay calls that not visible, also in a right app. Where
  that page was not read or was cut, the goal has to quote the name. After a
  link code does not know which page that is. A thing named after what is gone
  goes with it ("Delete Milk"), unless what is gone was not on the page as read:
  the button "New task" stays when the dialog "New task" closes. A name with a
  number in it may be a count of the items. Another item has to be left as well:
  not where a filter or a search may hide both, or both were pressed. Two things
  are taken by their text: another item that the check typed into the same field,
  and the message of a list that ends empty, when the page or the goal has it.
  What stays was there before the steps, which the rule on expectations that
  held before (#299) would flag. A heading found by its role is never read by
  that rule. A text is not flagged in a check that expects something else to be
  gone when it is the name of a row of the page, also of one the steps act on
  ("Car loan" after "Mark Car loan paid"), or of another item typed into the same
  field. A tag typed into another field is, and none of them closes a gap.
  The flag refuses no other answer: a new check that closes a gap is kept with
  it, and so is a check that came back with other steps because it could not
  pass. No expectation is added by code. The check that code itself puts beside
  one that opens the page again (`-closed`, below) takes over what the draft says
  is still there, where the same rule holds and the draft opens the same page
  again; else it keeps the flag.
- **A list that is empty and is expected to be visible is flagged** (#476,
  `contract/gone.py: empty_lists`). An empty `<ul>` takes no space, so the
  replay finds `list "Tasks"` and calls it not visible, also in a right app. It
  is said only where code can tell: the page the draft read shows that list with
  nothing in it, and all that the steps type is expected to be gone, or no item
  at all, or the steps only open the page. Not when the goal has a word such as
  "no", "nothing" or "empty", nor when the check expects a text or an item that
  the page did not have: what is said then may stand in the list. The check goes back once, when nothing else about
  it does. The expectation may then be left out, as long as something still says
  what stays, or come back as the heading by its role (`still_there`, above).
- **A label that is only a placeholder is looked for as a text box** (`contract/drafted.py: as_named_fields`, #254). The outline calls a
  field by its placeholder when it has nothing else, and `get_by_label` never finds one. Written anew only where the page has a field of
  exactly that name and no other whose name holds it, a placeholder that says the same, and no text beside it that does: a field with
  a real label keeps its `label`, and the outline says beside the placeholder when a label or an `aria-label` says it too
  (`observer/playwright.py`, with the mark `(=)`). And only where the check types into the field and expects something that is not about it and that
  the page does not show yet: where all it expects is about the field, a name for it may be what has to be built, and by its placeholder the
  app as it is would pass. Left alone too where the goal, a correction or the check's description is about labels or a screen reader (the
  label is then what has to be built) or about something to choose from, and where the check selects in that field. A `<label>` that is not tied to its field, above a placeholder with the same words, is not told from a real one and stays too.
- **An item that is on the page several times is flagged** (`samename.py`, #604): a step inside it has to be told which one. The
  flag goes back once, and an answer is taken only when it adds an item of its own and is the same check on that one. In a run
  the check is doubted when the page it was drafted from had the item several times too (`CheckResult.several_as_found`,
  `graph/untouched_rows.py`). Where the change drew it twice, it is repaired.
  Of an item named `under` a heading, those under it in the page's outline count (#611), up to the first line that is in none of
  its items (`gone.py: under_heading`): that may be the title of the next list, and a check that is right would be sent back.
  Where the name is once in each of several lists, the flag names their headings and asks for `under` instead (#577), and that is
  taken from the answer whatever else it changes, so a second fault of the same check can be put right with it. A time, a number or a mark beside the name is let pass ("08:00 Atorvastatin 20 mg"), any other word is
  another name. Not seen: a list that `under` could not find either, such as one with a line of description below its heading, and an item whose first
  words are not its name.
- **What is typed into one item and expected in each is flagged** (`contract/everyitem.py`, #343): a count `within` something holds only
  when it holds in every element that matches. It is for the person only. It does not go back: the goal may want it in all, and a count in the
  one item would pass an app that shows it nowhere else. Not said after a filter, where two items are acted in, where a press or the goal is about all of them ("shows on all
  cards", "the discount is global", "the others too"), or where
  the page was read whole and has no second item. Of a test id or a selector it is said when the page has two, or when its name
  says that it is one of many ("loan-item"). What a check presses and does not type is not looked at.
- **A check that is wrong by its own lines is flagged** (`contract/itself.py`): two of its expectations are about one element in one
  place and cannot both hold (#609), or a count has a `min` of 0 and no `max`, which any number meets (#610). Only the second goes back,
  once, and only `"max": 0` or `hidden` is taken in its place: "at most 99" would take the flag away and say as little. Two lines against
  each other are left to the person: a model can keep the wrong one, and then a right app fails and nothing is flagged. `--yes` goes on with such a
  check: expectations are looked at one after the other, so both can hold of something that is there for a moment.
  So is one that only opens a page and expects that something changed (#607): `changed` compares with what the page said before the first
  step that acts on it. It goes back once, and only the value itself is taken in its place: the same kind of the same element, with the
  same steps. A pattern or a part that one of ten ordinary values meets (`itself.py: _ORDINARY`) is not taken, nor a text the page shows already or that cannot be looked up
  because the page was not read whole. Not asked where the goal or the check names a control or an action: the check forgot its step, and a
  value would prove less. Not seen: a value the page has now, such as `"400"` for letters that should be bold, or a pattern that only an unlisted value of the page meets. Of a style it stops `--yes` (above).
- **A control that is always there and is expected to be gone is flagged** (#346,
  `contract/gone.py`). `button "Save" is hidden` cannot hold on a page with a
  button "Save profile and spending", because the longer name is used where
  nothing is called exactly "Save". Code does not take the expectation out and
  puts no other in its place: with "Archive" and "Archive all" the page looks
  the same, and there it is all that catches an app that archives nothing. In a
  run the check is doubted (section 5). The model is asked once whether it means
  the one called exactly that, and nothing but `"exactly": true` is taken from
  its answer. It is asked only where that lets no wrong app pass: the last step
  closes the form ("Cancel", "Close", Escape), or the check sees a text or a
  value the page did not have before. "Upgrade" closes its dialog also when
  nobody was upgraded, so there the flag stays. When the check opens the page
  again after "Cancel", every form is closed whatever "Cancel" did: a check that
  looks right after the press is added beside it (`-closed`). Nothing is said
  when a step acts on the longer name
  or the goal says it: a "Delete Milk" that is still there is what the check is
  about. Nor for a count of none, which means the rows' buttons too.
- **A field no check changes is named** (#409, `contract/unused.py`). The fields
  of a form on the pages the draft read are compared with the names the checks
  use. A check changes a field when a step puts something into it, by the closest
  of its names (label, placeholder, test id): "Email address" is not "Address".
  A label that is there is no change, nor is a value that is read: an app may show
  a field and not save it. Nothing is said when a step types by a CSS selector or
  an unknown test id. It is said of a form the checks are about: they use at least
  two of its fields and more than half, or they press "Edit" of a row and type into
  one field that is called as in the form for such a row. When all that the goal
  orders to change are fields it names ("change the rate of a loan"), only those
  count. One order that names none ("edit a loan") means them all, and a sentence
  that is no order ("changing the amount updates the total") says nothing here.
  The others go back to the model once, in one line for a form, so that one
  check can change them all. What is left is kept in the contract
  (`unused_fields`, under its hash, only when there is one) and said beside the
  checks, in the result (`run.json`, `result.json`, the last `--json` event,
  the report) and in the pull request: `The form "Quick add loan" on the page
  also has a date field without a name. No check changes it.` It changes no
  verdict and adds no check: the goal may not mean that field. The coding agent
  is told the same line with the checks (`controller/prompts.py: _UNUSED`, quoted
  as text of the page), and that the goal decides whether its form has them.
- **What the checks leave out together is flagged**
  (`contract/gaps.py: coverage_gaps`). Four shapes that two measurements
  of drafted checks missed, read from the names the checks press and
  the words of the goal, each silent when it is not sure. *Undo, then
  reload*: the goal says a state is kept (`reload`, `refresh`,
  `persist`, `remember`, `survive`; not `still` or `stays`, which are
  said of too much), a check presses a control and then its opposite
  for the same item ("Hide A" then "Unhide A", `add`/`remove`,
  `archive`/`restore`, `enable`/`disable`, a box checked and
  unchecked; and, from the names the contract itself uses, a name
  under `undo`, `remove` or `delete`: "Mark applied" and "Undo
  applied", "Pin" and "Remove pin", only where the rest of the name
  has one other verb, #312), and no check has a `goto` after that. Pressing one button
  twice is not an undo: it may add two. *Off again*: a control that is
  a toggle by its role (`switch`), its name (a word `only` or `toggle`)
  or the goal's word for it (`'Show hidden' toggle`, `filter`,
  `switch`, `checkbox`), and not one of several like-named controls, is
  pressed, and no check presses it an even number of times and then
  reads another element. *Two items*: a verb with its opposite among
  the names is pressed on one item in every check, while the contract
  or the page the draft read names several items. One control pressed
  twice in a check, with another text typed before each press ("Save
  note" for two notes), was done to two items; not after an "Edit"
  between the two, which changes one (#477). *The empty state*: a
  toggle that every check presses together with a state-making control,
  with no check that presses it and makes nothing, starts from other
  `data`, or expects a text with `no`, `nothing`, `none` or `empty`.
  Each is a `flag:` line after the last check that begins `across
  these checks`. They are not counted in `N checks are flagged`, which
  counts checks. The contracts of the eight benchmark apps get none.
  A fifth is *a control that cancels* (#312; a seeded "Cancel saves
  the typed text" passed green): a name the goal uses that begins
  `Cancel`, `Close`, `Dismiss` or `Discard`, where some check types
  into a field and no check types, presses it and expects the typed
  text `hidden` (or counted as none). Not when every check that presses
  it does so right after a control that takes something away ("Delete"):
  it answers a question then, and nothing is typed there (#477).
  Where the checks type only numbers, a number is asked for, and the number of
  the row that saving would change has to be as it was (#616,
  `contract/amounts.py`): letters cannot be typed into a field for numbers, so
  a live run had a right app changed for such a check. Which number that is, a
  check of the draft says: it types 500, saves, and expects "$8,000" of its row
  to be "$7,500", as a visible text or as what a text equals or contains
  (#648). Words in the field it types into are flagged, and go back.
  *Cents* (#617): such a check takes money off a balance, and the goal says what
  is shown when "the balance is 0". Asked for are two amounts that come to all
  of it, and that a program which subtracts without rounding gets wrong. Code
  picks them (`two_parts`). Where no check says it, nothing is said.
  *A field that is cleared* (#655, `contract/emptied.py`): the goal speaks of it
  ("Clearing the instructions removes them from the list"), and no check
  empties that field. A form that leaves an empty field out of what it sends
  keeps the old text. What happens then is not read: "removes it" is the end of
  a text or of the whole task, so the ask leaves it to the goal. Only where
  something is typed into what the goal calls so, and nothing is said where a
  button "Clear" does it.
  Four more came from a run where five seeded bugs passed eight checks
  (#326). *An edit*: the checks name a control that begins `Edit` or
  `Rename` (not one a check expects gone) and some check types a value,
  or the goal gives the edit to a user ("can edit", "add, edit and
  delete", "when editing a note") or puts the control on the page ("an
  'Edit' button"). "edit" in other words gets nothing: an order to the
  coding agent, "cannot be edited", an edit form, date or history, a
  control that is hidden or removed. Nor does a goal that takes editing
  away ("remove the ability to edit", "stop letting users edit", "no longer
  be able to edit", "prevent users from editing", "read-only"), also when a
  check names the control it switches off, unless another part of the goal
  still gives an edit to a user, or the ones who lose it are somebody else
  ("prevent other users from editing my notes"). Asked for: a check that saves another
  value and expects the new one there and the old one gone; one that
  opens the edit and reads the saved text as the field's `value`; and,
  where the goal or a check names a control that cancels, one that types
  over the text, cancels and expects the old one. A goal that says "edit"
  and names no control is asked for the first only. *Two items keep
  their own values*: the goal says `each` or `every` something (not a
  time, a click or a user), a check types into an item (`within` a
  listitem, article, row or treeitem), the checks or the page name a
  second one, and no check gives two of them a text and expects each
  text inside its own item. "Each result card has a Save button" gives a
  card no value and gets nothing; a value typed with no `within` is not
  seen. And *the empty state* no longer needs an opposite pair: for a
  filter, a control named like what it keeps ("Add note", "With notes
  only") makes the match. A filter over the data the app starts with is
  still left alone. A field is not a read-back (`lint.py`), and is
  read as the opened edit, only when a press that may save lies between the
  typing and the edit (Enter, or a click on anything but a switch, a
  cancel, a delete or an edit) and the field is not for searching or sorting. The
  names are not judged: "Track" may save, and "Edit profile" may be the
  edit of a bio, and a good check that is flagged is dropped. Known
  limits: a check that types, presses "Add photo" or "New folder" and
  opens an edit with nothing saved is not flagged, nor one that saves a
  note, presses "Edit address" and reads the note; before #326 both
  were. And a gap can close because a check made its rule unsure: a
  check that presses "Edit applied" beside "Mark applied" and "Undo
  applied" ends the pair, as it did before.
- **A change that is to survive a reload, and every value that is refused**
  (#443, #444, `contract/gaps.py`). Seen in one live draft. The goal said "still
  there after reloading the page"; one check typed 9500, saved and saw "$9,500",
  and none opened the page again. *Kept*: the goal says it (`after a reload`,
  `survives a refresh`, `persist`, `remember`; not `without reloading`, not a
  "Refresh" button), a check saves a value and sees it, and none has a `goto` or
  a `request` between the save and an expectation that names the value it saved.
  A refusal is no save, nor is a search. *Refused*: a sentence that refuses
  names two or more of `empty`/`blank`/`missing`, `zero` and `negative` next to
  each other; each that no check types and saves is a gap of its own. Numbers
  ("longer than 80") are not read. Both go back to the model once, like the
  others. And a check that opens an edit, puts nothing into it, presses "Save"
  and expects only what the page said before is flagged (`saves_nothing`): it
  passes also when "Save" does nothing.
- **A claim of the goal no check can show is named**
  (#327, `contract/claims.py: unshown_claims`). A live run's "private
  note" was kept under one `localStorage` key for every user of the
  browser, and the run ended Succeeded: each check runs as one user. Code
  reads the goal for words that say who may see something (`private`,
  `only me`, `only the owner can see`, `nobody else can see`, `hidden from
  other users`, `my own` where it is seen, listed or kept, `their own` of
  users, `saved per user`). `private` counts after "is" or "keep it", or
  before something a user writes or keeps (a note, a list, an order), and
  not in a private room, lesson or key, a badge or filter, or words a page
  prints. Nor does it count of a secret of the app (a key, a token, the server's
  address, #379): a second user would not show that. Not `my` alone, nor `add my own tags`, a name in quotes, or
  `orders per user` as a number. A claim is shown by a check that signs
  in, saves something, signs out, signs in under another name and expects
  it gone, with nothing deleted in between and a text long enough to be
  that text. It shows it for what it saved and for nothing else (#379): the noun
  the sentence says it of has to be the noun in the name of the field that was
  filled, or of the button that saved it when the field has none ("Title"). A
  file that is uploaded counts by its name. A sentence that names two things
  needs both, and where the thing cannot be told ("it is private") the sentence
  stays on the list. The marks of Markdown emphasis are not read. Otherwise that part of the goal, in its own words, is
  one more line under "Stated in the goal, checked by nothing"
  (`Contract.unchecked_lines`): at approval, in `contexer contract
  approve`, the issue comment and the pull request, and by name in the
  last line of a run that succeeded. It is worked out from the goal and
  the checks each time and is not in the contract file, so no approval
  changes. It is not sent back to the drafting model, which has no second
  account to write the check with. `KINDS` holds one entry for each sort
  of claim: its words, what check shows it, and why the others do not.
  The second entry is what is kept on the server (#318): "tasks are saved in a
  database", "see it on another device". A
  check that opens the page again does so in the browser that saved the task, so
  an app that writes to `localStorage` passes it. Only a check that types a text,
  saves it, asks the app with a `request` step (`GET`) and expects that text in
  the `body` takes the sentence off the list; an address that holds the text does
  not count, nor does `status`. The sentence has to be in one of a few plain forms:
  what is saved, the verb and then the place, or something seen on another device.
  "Show an error when it could not be saved to the server", a
  "not", and "the page looks good on all devices" are none. The drafting model is
  not told of `request`, as it would have to guess the address, so the sentence is
  not sent back to it. There is no step that opens the app in a fresh session yet.
  The third entry is what other people see of what somebody wrote ("other users can
  see my comment"). A `request` carries the cookies of the check's own session, so
  it shows this only when a second user signed in before it. "Everyone sees the same
  prices" is no claim: after "the same" there has to be a thing that users keep.
  What is typed into a search or a filter counts as saved for none of them. Each
  line ends with what a person can do to see for themselves.
- **A list item the page does not have is flagged** (#501, `contract/plainrow.py`). A
  page lists two loans as plain blocks, a program reads their rows and the draft is told
  of them, and 14 of 15 checks of a live draft typed into
  `spinbutton "Loan amount" in listitem "Car loan"`. No app that keeps its page passes
  that. It is said only of a page that tells it: the steps have not left it, for a press
  code cannot follow may lead to another one; it was read whole and all of its rows are
  listed; it has one row of exactly that name and no element of that role with the words
  of it; and it is the page of somebody signed in, with the usual starting data. Code
  changes no check. A first version did, and right apps failed then: whether the rows
  stay as they are is for the goal to say. What code does write is the `item` of that
  name under the heading of its list (#437, `as_items`), in place of the list item: it is
  found in blocks and in a list, so both right apps pass, and there is no flag then. Not
  where the goal asks for a list, a table or accessible rows, where the heading is not
  there once, or where the check names the row as a list item in another place too, or
  counts list items without a name. The
  rest is about fields. The correction goes back to the drafting model
  once, with each step as the page has it, and only that correction is taken: a field or
  a button of the form that was opened for that row by itself, which the replay finds in
  the form that came last (#445), in a real list too, unless the app draws its whole page
  anew for "Edit" and has another field of that name. With an "Edit" that opens nothing
  the check would type into another form of the page. So each press after such a field
  has to be one that only the form of the row can have: nothing on the page is called
  that, and beside a longer name ("Save loan") the step says that it means the one called
  exactly that. With another press, or a key, nothing is corrected. Nor is a check that
  would still look inside such an item afterwards: "Edit" or "Archive" in it, or a text
  that is looked for there. No button gets another name: the live model makes every
  correction it is asked for, and a right app with a real table and an "Edit" in each row
  failed the check that pressed "Edit Car loan". What stays as it was, a person reads at
  the approval; the flag does not count against a check the model adds. Nothing is asked
  after a person's correction, which may be about just that. An empty list tells nothing,
  and there the role is still a guess (#437).
- **Two checks that expect the opposite are flagged** (#499,
  `contract/filters.py: opposites`): the same steps from the same start, one
  element, and one says `visible` or `checked` where the other says `hidden`, a count of
  none or `unchecked`. A correction had left the wrong check beside the new one. The
  steps are compared to the letter, but for a check's own id that it types as the name of
  its data ("Buy milk adds-task"): "secret" and "Secret" are two passwords, and a check
  called `overdue` that types "overdue invoices" is about that word. A text is counted otherwise than it is seen, so
  a count of none is the opposite for other elements only. No model is asked: code cannot
  tell which of the two is wrong, and one that kept the wrong check would leave nothing to
  see. A message that is shown for a moment passes both, and the flag says so.
- **Checks no correct app can pass, and a filter nothing reads, are
  flagged** (#312, `contract/filters.py`). Seen in three live drafts in
  a row; in one the repair loop changed a correct filter until the
  check passed. A *filter* is a checkbox, switch, button, radio or tab
  whose name has the word `only`, or that the goal says `shows just`
  or `shows only` something (also `lists`, `displays`, `keeps`,
  `leaves`). *Two checks that cannot both pass*: the steps of one are
  the first steps of the other, compared with each check's own data
  tag taken out, it expects an element `hidden` or counted as
  none there, and the other's next step acts on or inside that
  element. The tag is its id, or else (`data_tag`) the one short tag
  ("q7") or slug of three words with no digit it types, where every
  such name begins with it and goes on; the element that is gone then
  has to be named with it, because "q1" may also be what the app is
  asked for. The line names both and begins `across these checks`.
  *A step inside an item the filter hides*: one check, no sibling: a
  step acts `within` an item while a filter the check turned on is
  still on, and no earlier step of that check did anything inside the
  item that was not taken back. It is said only where a control the
  check presses is named like what the filter keeps ("Star" and
  "Starred only", "Add note" and "With notes only"; for a filter
  without `only` in its name, the words the goal says it shows): an
  "Active only" keeps what an item is before anything is pressed and
  is left alone, and "Comments only" keeps what "Comment" writes. *Only plain sentences are read* (`contract/marks.py`, #551): what a
  filter keeps, or what comes first, has to be said in one of a few forms
  that are compared from the beginning of a part of a sentence ("the starred
  tasks", "entries with a note", "the tasks that are done"). Of an order only
  this is read: all marked items come first, with no condition and in no other
  place. Four versions read more, and the review of each found right checks
  that were said to pass in no correct app ("the
  books I have not read" beside "Mark as read", "the number of done tasks is
  shown at the top" beside "Done", and the report of a fault: "when I complete
  a task, it goes to the top"). So what is said of one item, and any goal with a
  word such as "bug", "actual", "stay" or "keeps its place", says nothing here,
  and a plain sentence can go unread too
  ("high priority tasks are shown first"). Of 225 goals a model wrote for this
  that ask for something else none is read wrongly; of 75 that do ask for it 4
  are read. A
  wrong flag costs more than one that is missing: the drafting model
  replaces the check, and a wrong check that is let through fails in the
  replay, where a person sees why. A control whose name does not say what it
  makes, or that has an opposite ("Low priority", "Unpin"), is not read. A
  second filter may take the place of the one before it, and a press that
  is no filter ("All tasks", "Reset") may have turned any off (`_walk`). Nothing
  is said where the item may have it from a step that is not inside it
  (`_may_have`, #551): a "Note" that was filled in as the item was added, a
  "Pin q7 one" pressed outside it, or a button for several ("Mark all"). What was
  pressed before the check typed the item cannot be for it. That one is a flag of the check and counts in `N
  checks are flagged`. *Nothing read while it is on*:
  expectations are read after the last step, so a filter some check
  turns on needs a check that ends with it on and expects one element
  gone and another there; without one the line names the checks that
  turn it off again. Limits: a filter the goal describes in other
  words is not seen; an item touched earlier for another reason counts
  as given the property; a check that names its own starting `data`
  is never flagged for acting inside an item; a step on the item
  itself is left to the replay; after a `goto` no filter is taken to
  be on. All three go back to the drafting model in the one round
  above. A check that cannot pass cannot be mended with the same
  steps, so `settle` takes it back with other steps when that leaves
  fewer such findings, no more flags and gaps, and no fewer
  expectations that read an element; and a new check that cannot pass
  together with one of the draft is not taken (the round added exactly
  that in a live run). The rules run again on what is kept: what is
  still flagged is shown at the approval, and the run's `run.json`
  keeps it as `approved_flags`, also under `--yes --approve-anyway`
  (`contract/lint.py: approval_flags`). The contracts of the eight
  benchmark apps get none (`tests/test_contradictory_checks.py`, which
  also holds the four live drafts).
- **A check whose own data decides it is flagged** (#321, #322,
  `contract/owndata.py`). Seen in two live drafts that no correct app
  passed; each run spent three coding turns. *The item's own name*: a
  `count`, `visible` or `hidden` read inside an item whose name holds the
  text, or as whole words the role's name, that is looked for
  (`verification/checks.py: holds`, the replay's own rule):
  "exactly 1 × text Pinned" inside "pin-entry-shows-pinned-state Alice".
  With a limit of none or one it cannot pass, with a least of one and no
  limit it cannot fail; two or more allowed gets no flag. The words say
  what that depends on, because the checks alone do not: a text is
  counted where the page shows the name as text (not only as a control's
  label), a role only if another such element is labelled with the name
  ("Delete star-two-tasks gamma"). An expectation for the very text the
  check typed is not flagged, nor one for words of it, as typed, that the
  goal does not use. *An order against the goal*: an order by text, over
  the role of the items the steps act inside, that wants an item left
  alone before one acted on, when the goal says in plain words that the
  marked ones come first (`marks.py: puts_first`: "pinned entries are
  listed before the others", "show the pinned ones first") and speaks of
  no order of its own in any words (`sorted`, `in order of name`, `listed
  by name`, `A–Z`). A control that
  is pressed twice in one item may have taken it back, and no order is
  flagged in such a check. So may another one that was pressed in the same item
  after it: "Reopen" after "Complete". An order that names two items is flagged by the same
  rule when it wants the one left alone `before` the one acted on.
  An order the items may have before the press is flagged as well
  (`order_already_flags`): it passes with a control that does nothing.
  Seen live (#367): two entries, the second pinned, in a guestbook that
  lists the newest first, and an app with no sorting was verified 6 of 6.
  With two items the order is always there in one of two kinds of list,
  one that puts new items last or one that puts them first, and the check
  does not say which the app has. So the flag names the kind, and it is
  not said when another check of the contract is the same one with its items
  added the other way round (`_settles`): a list that is not sorted fails one
  of the two, and a right app passes both. The same one: the steps, the data
  and the sign-in differ in nothing but the names. And each has to order only
  the items it added, `{"role": "listitem", "name": "q8"}` with the tag no
  other check of the contract types: over every item, a right app that keeps
  its rows fails the second check on the rows of the first. Over a test id
  or css, as in the check seen live, the
  flag also says that it holds if what such an element reads begins with the
  item's name, because the check does not tell; no two such checks settle it.
  Three items settle it in one check (#579), and that is what the flag tells
  a person to write: act on the one added in the middle and expect it
  `before` each of the other two. An order by text over all three would not
  do: where the two that are left alone stand is the app's own affair. An
  order with `before` gets the flag when all such expectations of the check
  hold before the press in one of the two kinds of list: with two items, or
  when the one acted on was added first or last. Code reads that from the
  steps that type the names, and an item no step types was there before them.
  Nothing is said when neither of the two is typed, or when the second is no
  item of that list (`before` a heading). The flag does not go back
  and does not count against what comes back (`sendback.py: _faults`),
  since every such check has it alone.
  *An order of two items with no mark* (`undecided_orders`): "Unpin the
  entry, and it stands after the other", or "the other two stay as they were".
  The order is the one new items have. Five of six drafts of a cheap model had
  such a check, and it fails a right app that puts new items at the other end.
  A button outside the items that is named with one ("Pin q7 one") is read as
  pressed in it, here and in the flags above, and the item's name is no word of
  what the button does. It is said only where the goal puts the marked ones first and speaks of no
  other place, of no order and of no new or old items, and where both items are added with
  the same steps but for the name. A task that got its "Urgent" or its date in the form has its place
  from that, and a "Total" row, an answer of the app or a comment below its post is no second item.
  Nothing is said when one of the two still has a mark, or when something
  else was pressed that may have moved them. It goes back,
  and the order may be left out when the check still reads something: after "Unpin", in the item
  that was unpinned, since "the entry is still there" also holds when "Unpin" does nothing. The same
  button pressed twice (#601, a "Pin" that stays "Pin") is said too where the check itself says that the mark is off,
  because it expects an item that nothing was done to before that one. Expected first, it may be a "Like" that counts
  each press, and nothing is said. "The button is in the item" is no answer there: only that it is off
  (`aria-pressed` "false", unchecked), beside something else. An order against
  the goal may come back with the same steps and the two turned round.
  The first is only flagged: the flag at approval says to start what the
  check types with a tag that shares no word with the goal, and a person
  changes it. Neither a model nor code puts another name in its place. A
  review showed that a model asked for new names could also turn a quantity
  of 2 into 0, an invalid address into a valid one, or the name into one
  the page already has, and `settle` has no rule that tells these apart. So
  the flag does not go back in the one round above. Another name chosen by
  code broke checks on right apps, with no flag left: a filter was typed a
  part of the old name, an avatar showed its initials, a counter its
  length. When it is approved as it is and a replay shows the name is the
  only reason it fails, the run stops after that coding turn
  (`crew/checkfacts.py`). The second goes back in that round and may come back
  with other steps, but only with the same
  control pressed in one item, another item it adds and leaves alone, and
  the first expected `before` the second, or the same order expectation as
  it had over the two (`keeps_the_order`). The model is asked for the three
  items. Limits: a text looked for anywhere on the page is
  not compared with what the check typed; an order over a test id is not
  read; a goal that uses "order" for a purchase gets no order flag.
- **A check that cannot fail is flagged.** Code reads every check
  (`contract/lint.py: check_flags`) for three shapes. It only reads back
  what its own last `fill` or `select` on that control gave. Its steps
  put a control back themselves and it reads only that control: pressed
  an even number of times and asked for `aria-pressed`, `checked` and the
  like, or typed into, then a control named clear, reset or undo is
  pressed and the field is expected to be empty. Or it expects only
  `no_errors`. By these three, a check with any other expectation is not
  flagged as a whole; neither is a field the app empties on its own, nor a
  bare page load whose description says only that it loads without errors.
  Two flags are about one expectation and name it. A read-back beside
  expectations that read something else: the check can fail, that
  expectation cannot. And an `attribute` expectation on a `data-*`
  attribute whose expected value is a verdict (`true`, `false`, `valid`,
  `sorted`, `ascending`, `ok`, `yes` and the like, or a compound with such
  a word: `company-asc`), when neither the goal nor any page the draft
  read has the attribute, or has the test id it is read from: a coding
  agent passes it by writing the attribute. The text of the pages a draft
  read (`Grounding.ui_snapshot`, which lists the page's test ids and the
  names of its `data-*` attributes) is given to the lint as data where a
  draft is shown. Where it is not known (`contexer contract approve`, a
  contract drafted earlier, a draft from the goal alone, a page cut at
  its size limit) the verdict shape is still flagged, in words that say
  "unless the app already sets it". `aria-*` and other attributes a
  browser defines are never flagged by this rule. The drafting prompts
  say not to write such checks; that is help, the flag is the rule.
  The prompts also say what a draft left out in a live run (#299): for a
  change of state, a check for the way back and one that an item the
  steps did not touch stayed as it was; where the goal says a state is
  kept, a check after each kind of change; for a filter, a check that
  ends with it on (one item gone, one still there; #312) and the state
  with nothing that matches; an assumption that
  changes what a page shows becomes a check or a question; and nothing
  that was already true before the steps ran is expected. They name the
  shapes as things to do: the change to two items in one check; change,
  undo, open the page again; a toggle on and off again; a read right
  after the way back, before anything else is pressed; and a mark on
  one item counted inside that item. All but the read right after the
  way back are also read by code (the gaps above, the flags below); the
  prompt is help for the model.
  One flag is for an expectation that cannot pass (#284): `visible` on an
  option of a select. It is said as certain (`so this cannot pass`) when
  the page the draft read lists the text as an option under a combobox
  and shows it nowhere else. An option the goal asks for is not on that
  page yet, so it is also said, as `if this is an option of a select`,
  when the goal calls the text an option ("a Company Z-A option", `the
  option "Company Z-A"`) and the page has a select or was not read whole,
  and for a `role: option` target when the page has a select or no step
  of the check clicks anything. A page read whole with no select on it, a
  text the page also shows elsewhere, and an option of a list the page
  draws itself (`listbox`) get no flag. The flag ends with the count that
  does say it. An `order` read from one element cannot pass either
  (#288), because an order of fewer than two items fails by rule: a
  `text` target names one item of the list and is said as certain, with
  or without a page; a test id the page the draft read has exactly once
  is said as `unless the change makes it one for each item`. The flag
  names what to target: a test id or a role that each item has. An
  `order` over a role, or over a test id the page has several times or
  not yet, gets no flag, and nor does one with `before`, which names one
  element on each side. And one flag is for a step that cannot run
  (#287): its target is a placeholder, a label or a test id that is on
  no page the draft read and that the goal does not name. A placeholder
  or a label is looked for anywhere in what was read, as a part of a
  line and whatever its case, the way the browser matches it. It is said
  only where the pages were read whole, once for each target, and as
  `unless an earlier step of this check opens it` after a step that
  clicks, presses, selects or opens an address. A role or a text target
  is left to the replay. One flag is read from the names alone (#298):
  a role's name that is whole words of a longer name of the same role
  in the contract (`button "Save"` beside `button "Save draft"`). The
  runner uses the element called exactly that first; on a page that has
  none, the longer one stands for it. Names the runner tells apart are
  no pair ("Save A" and "Unsave A": a name is never matched inside a
  word), and neither is the target of a `count` or of an `order` without
  `before`. Nor is a
  name looked for within an item ("Delete" in the card of a note) where
  no check looks for the longer one within an item ("Delete note" in a
  dialog). The flag stands once for the contract, under the first check
  that uses the shorter name, and lists up to three of the longer ones
  (#478). It is the same wherever flags are shown (`contract_flags`). And one flag is for
  an expectation that held before the steps ran (#299): a `visible`
  text that is in the name of what a step of the same check acts on
  (`text "Frontend Developer 2" is visible` after `click button "Save
  Frontend Developer 2"`), said as `it passes unless the steps take the
  text away`, or in the longer name of what the check also expects to
  see, said as `this passes whenever that one does`. Not said of a text
  under three characters, nor after a `dismiss_dialog`, where the text
  staying is the point. Nor for the name of a control that takes the item
  away (`Delete Buy milk`, then the page's own `Cancel`), where it is the
  point too (#481). A mark on one item is the same from further
  away: `text "Hidden" is visible` for a badge on a card passes on a
  "Show hidden" button or a heading "Hidden and niche matches". A bare
  `visible` text that is whole words of the goal and a part of a longer
  name (a role and name the contract uses, or a line of the page the
  draft read) is flagged with the form that says where the mark is,
  which the language already has: `{"kind": "count", "target": {"text":
  "Hidden"}, "within": {"role": "listitem", "name": "Card A"}, "min":
  1}`. A `within` with a name is one item, because a role and name also
  finds an element of that role by the text it holds. A text the goal
  does not use is not flagged ("Card B" still being there is expected
  before and after). Only what can be read from the check is
  flagged: the trial of a draft replays whole checks, so it says which
  checks already pass, not which expectation held before the steps. The flag is a
  `flag:` line under the check in `contexer contract draft`, in the
  approval prompt of `contexer run` (and counted above its question) and
  in `contexer contract approve`. It does not block: a person decides.
- **Routing.** `routing.py` holds every edge as a pure function of the
  state. A state with a terminal outcome goes to `finalize` from every node;
  a move that is not one of the five goes to `finalize`.
- **Who may say "succeeded".** Only `score`, on a gate decision of `pass`.
  `finalize` does not trust the state: `settle()` keeps `succeeded` only when
  `decide()` run again on the last attempt's recorded verdicts returns
  `pass`, and otherwise ends the run as `failed_checks`.
- **Review** (`crew/reviewer.py`). After an attempt passes, and before
  `finalize`, the diff from the baseline is read. Three sources, kept
  apart:
  - `prescan(diff)`, code only: a secret on an added line (known key
    formats, a private key, a mixed-case value of 16 or more characters
    assigned to a name like `api_key`, `token` or `secret`; the note says
    where and never repeats the value), an environment file in the
    change, `.only` or `skip` added in a test file, a deleted test file,
    more assertions removed than added in a test file, and `console.log`,
    `debugger` or `breakpoint()` added outside tests. Outside tests it
    also counts what was taken away: more `confirm(` calls removed than
    added in a file, and more validations removed than added (a
    `required`, a `minlength` or `maxlength`, a `pattern=`, a call to a
    function named like a validator, a `ValidationError` raised) in a
    code or markup file, unless the whole change adds as many as it
    removes. Each of these notes gives the count and the first three
    removed lines with their numbers in the old file.
  - `scope_notes`, code only: one low note listing the files the change
    edited or deleted whose path or name appears nowhere in the goal, the
    checks, the Planner's brief or the Diagnoser's leads. It is made only
    when the brief or a lead names a file that is in the project; a run
    without a Planner has no such note. Files the change created are not
    listed. A lock file follows its manifest: one the change rewrote
    (`package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `poetry.lock`,
    `uv.lock`, `Cargo.lock` and the like) is listed right after a manifest
    in the same folder that nothing named, and not otherwise. The brief is written by a model, so the note
    stays low: it starts no repair and holds no pull request.
  - `dependency_notes` (`crew/dependencies.py`), code only: each package
    the change adds to `package.json`, a `requirements*.txt` or
    `pyproject.toml` is looked up on npm or PyPI with one GET request
    that carries the package's name and nothing else (5 s each, at most
    20 in a review). A name the registry does not have is a high note; a
    package first published in the last 30 days is a medium one, or a
    high one when its name is one edit from a much used package; an older
    package with such a name is a low one. About sixty much used names
    per registry are not looked up. Where a registry other than the public
    one is set, nothing is looked up for that ecosystem and a low note
    says so. It is looked for in the project (`.npmrc`, `pip.conf`, an
    index option in the requirements file, a uv or Poetry source) and for
    the person (`~/.npmrc` or the file `NPM_CONFIG_USERCONFIG` names,
    pip's user and system configuration files, and `npm_config_registry`,
    `PIP_INDEX_URL`, `PIP_EXTRA_INDEX_URL`). Only the lines that set a
    registry are read, and the note names the place, never the address.
    `[review] dependency_lookup = false` in `contexer.toml` turns the
    lookup off: no request, no note. A lookup that
    fails is a low note that says nothing was checked, and the registry
    is not asked again in that review. Packages from a path, a git
    address or a URL are not looked up.
  - `run_commands`, code only: the `test`, `lint`, `typecheck` and
    `type-check` scripts of the project's `package.json`, each once, with
    a time limit (600 s for each command, `[review] command_timeout`),
    `CI=1`, and an environment without any variable named like a
    credential. Nothing else is ever run. npm's placeholder test script is
    skipped, and when npm is missing or dependencies are declared but not
    installed the commands are not run. A command that fails is a medium
    note, unless it failed before the change too. The same commands are
    run once before the first turn (`commands_before`, in the `baseline`
    node), on the project as it was found, and how each ended is kept in
    the state and in `run.json` (`commands_before`); each command of the
    review says it (`before`). One that failed then, or failed once and
    passed when run again, and fails in the review is a low note that
    says so: it starts no repair turn, because the change did not break
    it. One that passed then and fails now is the change's, and asks for
    the repair. Where nothing is known (it did not finish then, or could
    not be run) the note says so and a repair is asked for as before. It
    is not asked later, on the files put back: what a coding turn
    installed (`node_modules`) stays installed. One that does not finish in its time is stopped and proves
    nothing: it is a high note (`unfinished`), so a pull request stays a
    draft, and it starts no repair turn, because a slow suite is not the
    coding agent's to fix. Commands that could not be run are one low
    note. How each command ended, its seconds and its limit are kept in
    `run.json` (`commands`) and shown in the report. Files a command wrote
    are put back to the snapshot that passed.
  - the Reviewer agent, when a model is configured: `read_file`, `grep`
    and `list_changed_files`, all read-only. Its notes must name a file
    the diff touches, are capped at 20 notes, and repeat nothing the
    scan found. It is given the parts of the goal no check covers
    (`Contract.unchecked_lines` and `unobservable_lines`, quoted as data)
    and told to read the code for each (#327). Once its calls have carried
    `REVIEWER_HAND_IN_TOKENS` (60,000) its next call offers only
    `submit`, as at its step cap; its prompt, like the Planner's, says
    to ask for the reads it already knows it needs in one reply.
    A note is handed in with what code can check before what the model
    makes of it (`_Note`, in this order: `file`, `line`, `quote`, `case`,
    `goal_says`, `explanation`, `category`, `severity`), and `_accepted`
    checks it:
    - `quote` is the line the note is about, word for word. Code looks
      for it in the file within 5 lines of `line` (`crew/quotes.py`:
      spaces aside, at least 8 characters, a `+` or a `37: ` copied in
      front read past), or among the lines the change removed from that
      file. A note above low whose quote is not found is kept as low. A
      note whose quote is found carries the line as the file has it, at
      the number code found it. A file the read tools never open (`.env`,
      a key) is not read for this.
    - a `high` note in any category but `security` and `tests` stays high
      only when `goal_says` is in the goal, in a behaviour the Intent
      agent drafted from it (read from the intent store, which the guard
      puts back after every turn) or in an approved check, word for word.
      The marks of Markdown emphasis are left out on both sides, as they
      are in the uncovered parts it is given (#327), and marks alone quote
      nothing.
      Otherwise it is medium: it asks for behaviour nobody stated. The
      sentence code found is kept on the note (`goal_says`). Until #314
      the behaviours were shown to the Reviewer and not looked in: a
      right note that quoted one was lowered.
    - `explanation` (500 characters) and `case` (300) state their limit
      in the schema. An answer with a longer one is sent back with the
      count. When no step or correction is left for that, the last
      answer handed in is taken and the text is cut, so a review is
      never lost over one long sentence.

    Neither check makes a note true. They keep a claim about code that is
    not there, or about a rule nobody asked for, from holding a pull
    request or reaching the Prover. What code did is kept on the note
    (`lowered`) and said beside it in the report and the pull request.
    In five real reviews (2026-12-02 to -04) the model handed in 16 notes
    and code confirmed none; one described a return value the quoted file
    does not produce, and one asked for a rule the goal does not state.
  - the Prover (`ask_for_tests`), when the Reviewer left notes above
    low and the project has a `test` script: a second call that is
    given the notes (at most 8), the goal, the checks and the start of
    one of the project's own test files, and hands in a unit test and
    a quoted sentence for the notes it can. Code decides the rest
    (`crew/proofs.py`, `prove_notes`): the sentence has to be in the
    goal or in an approved check word for word, the file has to be a
    new test file inside the project, and the test has to assert
    something. Then `npm run test -- <file>` runs that one file (at
    most 3 for a review, 300 s each and never more than `[review]
    command_timeout`) and the file is taken out again.
    A run that failed on an assertion makes the note `backed`, so it
    may ask for the one repair, unless the Referee sets the test
    aside (`referee_tests`): one more call, with no tools, that is
    shown the goal, the checks, the quoted sentence, the test and
    what it printed, and not the note. It answers whether the goal's
    own words require what the test expects for its input. A test it
    does not call required, or says nothing about, is set aside and
    its note is advice again. The first test this was tried with on a
    real app failed as written and was wrong: it took a rule the goal
    states for two lab tests and applied it to a third. A test that
    passed, could not be loaded or did not finish leaves the note as
    advice too, and the report says which. After the repair the review runs the same
    text again (`settle_proofs`): a test that passes now is kept in
    the project and listed as a low note that says a model wrote it;
    one that still fails is dropped and its note stays open. A repair
    that breaks a check is undone as before, and the test goes with
    it. What code does not know: whether the test asserts what the
    quoted sentence means. That is why the test is shown in the
    repair prompt and named in the pull request.
    `[review] prove_notes = false` in `contexer.toml` turns all of
    this off.
  - the Checker (`crew/review_check.py`, #314, #262), once in a run:
    for the first `high` note of the Reviewer's that quotes a sentence
    of the goal and has no test (a note on a page never has one), a
    call with the read tools is given the goal, the sentence, the
    note and the approved checks as JSON, and hands in ONE check in
    the check language that fails if the note is right. Code decides
    the rest. `refusal`: the check validates as a drafted one does
    and has no key the language lacks; it expects something that
    reads the page (`no_errors` is taken out) and can fail
    (`contract/lint.py`); every target and every `within` is an
    element an approved check names; it opens only pages they open
    and starts from their sign-in and data; a text it expects is in
    the goal, the sentence or an approved check; it has no `request`
    or `upload` step and no `${NAME}` value. A refusal goes back to
    the model while a step is left. Then the run's own app and
    runner replay the check on the delivered code, with evidence in
    `review-check/` of the run folder (`graph/nodes.py:
    _review_check`). `verdict`: **refuted** only when every step ran
    and the browser saw an expectation not hold; a step whose target
    was missing, a 429, a lost session or a flaky pass is "could not
    be run" and changes nothing. Refuted, the note is `backed` and
    asks for the one repair, whose prompt shows the check; the
    review after it replays the same check and drafts no other.
    Passing, the note is lowered to medium: "answered by a check
    that passed". The check is kept in `review-check.json` in the
    run folder and is never added to the contract: nobody approved
    it. What code does not know is whether the check says what the
    sentence means: a model can still expect, over approved targets,
    something the goal does not ask for, and have a right page
    refuted. So the ending always says a model drafted the check and
    nobody approved it, and shows its steps and what the browser
    saw. `[review] prove_notes = false` turns the Checker off too.

  - **the fields no check changes** (`graph/other_fields.py`, #446).
    Seen live: a form had five fields, the server dropped two of them
    and answered 200, every check typed into the amount only, and the
    run ended "Succeeded". So code changes the others itself, with no
    model. An approved check shows the way (`contract/otherfields.py:
    way_in`): it opens the page, presses an edit, types a value, saves
    and sees the value. The check made from it does the same and also
    changes every field no check saves a value in, by a small step
    from what is there (`new_value`); then it opens the page and the
    form again, and `verification/formfields.py` reads what the fields
    hold. The approved check's own value is the witness: it came back,
    so the app has stored this save, and a field beside it with its
    old value was lost. The form is the `<form>` or dialog of the save
    button; without one, the smallest part of the page that has the
    button and the witness, and of a form a press opened only what came
    with that press, as a field beside the form was never saved. Without the witness (the app refused the save)
    nothing is said, and up to six fields are tried alone. A third
    value is the app's own doing (a rounded amount) and is not called
    lost. Two more replays doubt a loss: one types and does not save
    (`typed_only`), as a value the page refused while it was typed,
    or that went into another form's field, was never lost; and one
    is the whole way again. A form
    with a password or a card is left alone; an email, a phone number
    and a file are not tried. Lost, it is a `backed` note: `high`, and
    asked for in the one repair, when the goal says that changes are
    kept (`gaps.py: says_kept`); else `medium` and for a person, as
    the field may be older than the work. Still lost after the repair,
    or no longer to be found (`unsettled_note`: a repair that takes
    the field out of the form settles nothing), the run ends
    `needs_human`. The fields that kept their value, and
    those code could not try, are said beside the result
    (`tried_fields`). It takes two replays, or four with a loss, their pictures
    are in `other-fields/` of the run folder, and it adds nothing to
    the contract. Known limits: a form that only adds things is not
    tried, as it is empty after a reload, and neither is one that a
    check opens in more steps than a page and an edit.

  - **a number that is cleared** (`otherfields.py: to_clear`,
    `clearing`, #510). Seen live: `Number(rate || 0)` made 0% of a
    cleared rate of 6%, and the app said "Loan updated". When the fields
    above were tried and none was lost, the same save is made once more
    with one of them emptied: the first number field that had a number
    other than 0, that no check empties, and whose name or hint does not
    say that it may be empty or what an empty one means ("0 if
    deferred"). Only with an `[app] reset`, which is run again right
    after it: an app may drop an item with an empty quantity. When that
    reset fails, a note for a person says so (`not_put_back_note`). A
    run that is stopped in that moment leaves the data as the save left
    it, as it does in any check, and the next run puts it back before
    its first. A number that was neither there nor typed is a note for a
    person (`cleared_note`: medium, with what was there and what came
    back) and starts no repair, as the goal says nothing of it. A
    refusal, the old number and an empty field are fine, and so is an
    app that says what it makes of an empty one. That is decided without
    a word list, as an app may speak any language: a hint of the form,
    the field's own label or placeholder, or the goal's sentence on that
    field has the number that came back; or the page says something else
    than after the save before it, numbers aside (`says_more`, on the
    page texts `graph/other_fields.py: replays` reads through the
    runner's `before_step`). An app that shows a changing text after
    each save (a tip, "2 seconds ago") therefore gets no note.

  - **a save button pressed twice** (`graph/double_press.py`,
    `verification/twice.py`, #630). Seen live: ten of ten checks were
    proven, and a double click on "Save payment" with 10 took 20 off the
    balance, as a check presses once. So code takes one check of the run
    (`to_press`): a value is typed, the last press is a click on a button,
    and in its own replay that press made the page send exactly one `POST`
    (`CheckResult.press_sent`), answered with a 2xx. One that sees its value
    saved comes first. One that types a `${NAME}` secret, that a stub
    answers, or whose address says sign-in, search, preview or analytics is
    not taken. It is replayed once, up to that press, which is a double
    click then, and the answers are waited for as before a page is opened
    again. The requests of the page's script are held until the second press
    is made, for 3 seconds at most: a server on the same machine answers
    sooner than any on a network, and a form that closes once it has saved
    would look guarded. Two requests are the same form (`sent_again`) when
    address and body are equal, both got a 2xx, and a typed value is in the
    body. Not when a key such as `Idempotency-Key` is the same on both or a
    field of that kind is in the body, and not when both answers are one
    record with the same id, at the top of the answer or in the one object
    it consists of: the server knew the second one. An id that the address
    or the body has too is of what the form belongs to and does not count.
    **Did the second one count?** A `POST` that only sets a value does no
    harm twice, and the requests do not tell. So after a pair the same check
    is replayed once more with one press (`TwoPresses(once=True)`), and the
    page with the form and the page the press ended on are opened again in
    both replays and compared (`Reopened`, `compared`), without the time of
    day, "2 minutes ago" and the order of the lines. Each is read twice, and
    one that says something else the second time, or never stops asking its
    server, tells nothing. Where the pages differ, one more replay with one
    press is the control: when the two with one press differ as well, as
    with a reference made anew each time, nothing is told. Else the note may
    start the one repair turn. Where the pages are the same, or nothing is
    told, it is a note for a person and starts none. So three replays at
    most, and one after a repair. Only with an `[app] reset`, run before each
    replay and once after the last, and not with less than three minutes or
    no budget left (one minute after a repair, whatever is left of the
    budget). A replay that could not be done
    says nothing. The note is `backed` and `medium`, source `press`, and
    names the button and both requests, without the values or any text of
    the page. One replay after the turn says whether it is gone: only when
    the form was sent exactly once. Sent twice still, or not to be told (two
    that differ, a second that failed), it is a note for a person and the
    run is `succeeded` all the same: unlike a lost field it never ends a run
    `needs_human`. A form sent twice after a turn is that turn's fault only
    when the look before it saw the form sent once. Like the looks it is no
    verdict, so a turn made for it has the bounds of one for a model's note
    (below: no file added or deleted, no test, dependency, configuration or
    table), and is undone when it fails a check or breaks a command that
    passed. Beside a note on the looks it may change any page or style file
    that is there, and nothing else more. Beside a command that fails or a
    lost field, which may need any file, none of these bounds hold. `[review] double_click = false` turns it off. Not seen: a body
    that differs each time (a time, a random id), a form the browser sends
    by itself and that is answered with a redirect, a save to another host
    (a hosted database), one sent with Enter, a typed value the body has in
    another form, and two rows for which the server gives one and the same
    answer with an id that the request does not have. Only for a person: a
    row that is added on a page that is neither of the two, and a page that
    polls, or shows something made anew in each replay, such as a new
    record's id where the reset does not start the ids again. What still
    makes a right page differ, and so starts a repair it does not need: a
    version or a count of saves beside a value that is only set, and what
    differs by chance after the two presses and not between the two single
    ones, as a random order within a line.

  - **the values the form has no field for** (`contract/leftout.py`,
    #509). Seen live: "Edit" was to open the values of a loan in a form,
    a loan has five, the form that was built had two, and the run ended
    "Succeeded" with the line of #409 about the form that adds a loan.
    When the contract has `unused_fields`, one replay opens the form,
    before the Reviewer reads and without a save
    (`_what_the_form_lacks`), and all that is in it is read
    (`formfields.py: form_as_built`): fields, buttons, texts, until
    nothing of it has changed for 3.5 s. What was not there is said: `A
    program opened "Edit Car loan" and saw no field for "Loan name",
    "Monthly payment" and a date. The form "Quick Add Loan" has them.
    Look there yourself: they may be missing, or come later or after a
    click.` It says what was seen and not that the form lacks them: no
    look at a page can tell that of a field that comes on a press or
    when something is typed. When the form opened on a page of its own,
    the other one was read before the change only, and the sentence says
    "had them before this change". That takes the place of the old line
    wherever the run's end is shown (`no_field`, `unused_now` in the
    run's state, for the attempt in `compared_on`: an undone repair
    leaves what was said of the attempt that stands); a field the new
    form does have is in neither. No turn is spent on it: "its values"
    is also in "Cancel changes none of its values", so the Reviewer is
    asked whether the goal means those fields, and a person decides. The
    old line stays whenever code cannot tell: the forms are not about
    one thing, a field of the new form is none of the old one's (it may
    be the missing one, renamed), another form of the page has all its
    fields too (a calculator, a filter), it has a choice, a tab, a next
    step, a folded part or a button nobody knows (also a `div` with a
    pointer), the value is shown as text or in a field that is
    read-only, the goal says that it stays, or the page's own form is
    not there any more. On a page of its own every other button and link
    counts as one that may lead to more, a menu too, so of such a form
    it is seldom said. Known limits: a part that opens on a press and
    has no pointer, a value that is shown without its name, and word
    lists that are English.

  - **a message nobody sees** (`verification/sight.py`,
    `graph/out_of_sight.py`, #508). Seen live: "Save" with an
    amount of zero showed the message the goal asks for 1,388 px
    above the window, and every check passed. `visible` asks
    whether an element is drawn, and that is right: a person can
    scroll to a row of a list. So nothing is changed in what
    passes. The replay itself measures, with no replay more: when
    a check ends with a click or Enter, it looks just before that
    step which `visible` and `text` expectations find nothing to
    read yet, and once the check has passed it takes the box of
    what they found, without scrolling, against the window and
    every part of the page that scrolls. The page has a second to
    scroll there or to set the focus on it. More than 100 px
    outside is a fact on the result (`CheckResult.out_of_sight`).

    Neither look may cost a check its pass. The one before the
    press is left out on a page of more than 5,000 elements
    (`MOST_ELEMENTS`) and dropped after 0.3 s (`LOOK_SECONDS`): a
    button may be there for a moment only. The measuring begins
    when the verdict is made and its evidence kept, and has 3 s
    (`MEASURE_SECONDS`), so a page that starts an endless loop
    meanwhile is no failure. Where either is late, nothing is
    said.

    Nothing is said when the person sees something of the answer:
    one of the texts that came with the press is in the window,
    or an element there says the same words since then (an alert at
    the top, and the same beside the field; a label or a hint that
    said them before is no answer), or what came around the text
    begins in the window (a report that opens below the button).
    Nor of a row, which is an element in a list or a table, a text
    the check typed, or one block of several of a kind of which
    others were there before (the same tag and parts, and all the
    classes of one of the two in the other: with one in common a
    message was taken for a row of the block beside it, as both have
    the classes that set their size; the block that was there
    around a field is none);
    of a value that changed where it stood ("Draft" to
    "Published", "Loans: 3" to "Loans: 4"); of what is in a link,
    a button or a label, a text with no word, or one for screen
    readers alone; when the press led to another address or
    document, or an answer came in that the page waited for
    before the press; and when the page cannot be measured.

    The review makes a `backed`, medium note of it for a person,
    with what was pressed, the text and the distance. No turn of
    the coding agent is paid for it, whatever the goal says: an
    app may show a text far off on purpose ("Saved" in its
    header), and no program can tell that from a goal. The
    coding agent is told before it starts where such a message
    stands, unless the goal says where. The note holds no pull
    request and never stands in the place of "Succeeded". With the
    review off only the check's own row in the report says it.

    Known limits. A note too many: the first card of a list that
    was empty, as no other card shows what it is; a value whose
    words changed in a page that is drawn anew ("1 loan" to "2
    loans"); a toast that waits longer than a second before it
    comes into the window. A note that is missing: an error summary
    written as a list; a message that goes away before all else
    was judged; one behind another element, which counts as in
    sight. **The size is the 1280 x 800 of the checks. A phone's is
    not measured**, and a message can stand much farther off there.

  A note from the first two is `backed`: code saw it. So is one about a
  lost field, one about a form that a double click sends twice, and one
  about a message out of sight, which is always
  for a person and asks for no turn. A note from the
  model is advice and is never `backed`. When there is a backed note of
  medium or high severity, and a repair round, budget and time are left,
  the review asks the coding agent for **one** more turn
  (`MAX_REVIEW_REPAIRS`), in the session that did the work, with the
  backed notes in the prompt and, apart from them, the model's (below).
  If that turn passes, it is reviewed again and the run ends. If it breaks a check, or the agent does not complete
  it (it fails, or is stopped at its time limit, whatever files it had
  changed by then and whether or not the checks would pass on them:
  `guard_snapshot` undoes it without a replay), the files go back to the
  attempt that passed, the run ends
  `succeeded` on that attempt, and the notes stay in the report. So a
  review can ask for more, and a repair that fails takes no pass away:
  `finalize` recomputes the gate's decision on the attempt that stands.
  A fault a browser saw in the code handed over still ends the run for a
  person (below, and #314).
  **A note only a model stands behind may start that turn too** (#262,
  `crew/model_notes.py`). In three live runs the Reviewer named faults no
  browser check sees (a payment a retrying helper sends twice), and the
  run said "0 to fix". So its medium and high notes are put to the coding
  agent, alone or beside the backed ones, and never in a second turn.
  `may_ask`: code found the line the note quotes, nothing that ran
  answered it, it is not for a person, and it is not on a test or a
  manifest. A run that replaces approved looks asks for what is left of
  that list only. The prompt says it is a model's reading that may be
  wrong, quotes it as untrusted, and asks to change nothing where the
  code does not show the fault. What guards the turn is code, as the
  note may be a compromised model's:
  - before anything is replayed (`out_of_bounds`), the turn is undone
    when it changed a test or a manifest or lock file, deleted a file,
    changed a statement about a table, an index or a trigger, or added
    what the scan notes at medium or above (a secret, a validation taken
    out). Beside the files of the change it may edit two source files
    that were there (`MAX_OUTSIDE`), as a fault may sit in a helper, and
    no new one, no configuration, CI or migration, nothing that sets up
    or fakes things for tests, and none that by its name or its words says
    what the tables are (`_TABLES_OR_TESTS`, `_ORM`); a third undoes the
    turn. The summary, the report and the pull request name these files.
    The statements are compared over the whole file before and after, so
    a line break, a column added to a table or a statement taken out is
    seen, and a comment line or a new indent is not. A backed note in
    the same turn may be mended in the file it names, and one that needs
    any file (a command that fails, a page) lifts the rules about files;
  - a protected file (the contracts, the intent, `contexer.toml`) is put
    back and the turn undone. With a backed note in the turn the run
    ends `tampered`, as for any other turn;
  - every check is replayed, and a turn that fails one is undone, as is
    one after which more is broken on the pages;
  - the review after it runs the project's commands again. Where no
    backed note was in the turn, one that passed before and does not now
    (`broke_a_command`), or something new the scan or the form shows
    (`new_facts`), undoes it, and the first review's record stands. With
    a backed note in it, a broken command is a note and undoes nothing;
  - the check that review drafts for a note of its own may be refuted in
    the browser. That ends the run for a person (exit 2), also when the
    run would have passed without the turn: a program saw a fault. Where
    no backed note was in the turn, the same check is replayed on the
    code from before it (`graph/nodes.py: _before_the_turn`). Passing
    there, the turn is undone and the pass stands. Refuted there too, a
    turn that broke a command is undone and the run still ends for a
    person. Where that replay decides nothing (the app does not start,
    it is flaky, the time is used up), the code after the turn is kept
    and the run ends for a person, whoever caused the fault.
  The notes are compared file by file (`left_standing`). One on a file the
  turn did not touch stands as before, whether the second reading says it
  again or not, and so does one that a part of the goal is not done. The
  same file, line and category count as the same note: a second fault of
  one kind on one line is not told apart, and a note that quotes another
  line is listed beside the first. That holds also when the turn mended the helper it is about.
  When no file changed and only a local database or an ignored file moved,
  the checks are replayed and the change is not read a second time.
  Files git ignores are in no snapshot, so an undo does not bring them
  back: those this turn changed are named, never shown, in the sentence
  about files the change leaves out. Packages, build output, caches,
  logs and what stands in an ignored hidden or temporary folder (a dev
  server writes its bundle there) are not named, except the packages,
  env files and databases as after every turn.
  A note is never said to be fixed. `RunOutcome.note_repair` holds what
  was asked and what became of it: the code was changed, nothing was
  changed, or the turn was undone. The summary, the report and the pull
  request say it, and that no program confirmed it. The notes about the
  code as it was are then listed apart from those of the second reading.
  A high note whose code was changed keeps the pull request a draft and
  is in the first line: that the Reviewer does not repeat it shows
  nothing. Not seen by these rules: a harmful edit that every check and
  command passes; a table changed through an ORM's schema file that is
  part of the change, or through a builder other than `schema.createTable`
  and its like; a statement put together from pieces of text, or behind a
  comment mark on its line; a view, and rows that are deleted or changed.
  `[review] repair_notes = false` turns it off.
  The Reviewer is also given what was assumed when the checks were
  drafted, and hands in, under `not_done`, which part of the goal the
  change does not do (#371). Code that is missing has no line to quote,
  so what code looks for is the words of the goal it names: found, it is
  a medium note for a person (`for_person`: no repair, and no test is
  asked for it); not found, it is low. At most 3 (`MAX_NOT_DONE`).
  Before that, code looks for a text of the app that a repair took out
  so that a check passes (#355, `crew/to_read.py: taken_out`). A text
  that the failure a repair turn was sent for names as an element's
  (`button "Save profile"`), that stood whole in a source file before the
  run, that the turn's diff and the run's diff remove, that is nowhere in
  the source at the end, and that neither the goal nor a correction
  names, is a medium note for a person (`for_person`), and the Reviewer
  is given it. A text that a check a person approved expects to be hidden
  or absent was asked for in that way too, and gives no note
  (`RunContext.wanted_gone`; no other name of a check counts, and none of
  checks that `--yes` approved). The source is compared with its white space collapsed and
  by whole words. Code says nothing where it is not sure: the text in
  another case or as an entity, a value put in its place that can bring
  it back (`{t("save")}`), a new text the goal names, one word that stood
  in quotes and not between tags. A name the failure cut is completed
  from the source and masked after that. A test file does not count.
  Three things are said at the end beside that decision (#314, #355).
  What the first line names is what code saw, a high note, and a part of
  the goal a model quotes as not done, while they are open, and what this
  change broke on a page and the run leaves broken, as one item (#602;
  not a page that is gone, which a goal can ask for): `to_read`
  makes one short line of each, facts first, a model's marked "a model's
  reading". A model's other medium notes are in the Review rows, each
  with its case under it (#649), and in the report, and change nothing of the first line: the three good runs
  on record each had one. The first line of a run that succeeded is
  then "Checks passed · read 2 things before merging: ..." and names at
  most two, where an open reading of the goal is one of them; all of
  them are `read_first` in `run.json`, `result.json` and the `--json` end
  event. A note that its own test or browser check answered, and a
  project command that did not finish, are not among them. A
  `high` note of the model's that quotes a sentence of the goal, with
  nothing that ran against it, makes the run a **disputed success**
  (`crew/reviewer.py: disputing_note`): still `succeeded`, exit code
  0, and the first words of the summary, of `report.html` and of the
  pull request are "Checks passed; the review disputes: «the
  sentence»", with `disputed` in `run.json`, `result.json` and the
  `--json` end event; the pull request is a draft, as for any high
  note. And a note whose drafted check the browser refuted on the
  files that are handed over (no round was left, the repair was
  undone, or the check is refuted again after it) ends the run as
  `needs_human`, exit code 2: `finalize` turns `succeeded` into it,
  leaves the delivered files, and the reason names the sentence, says
  the check is a model's that nobody approved, and shows it.
  `RunSettings.review` (`contexer run --no-review`) turns the node off.
  Limits: the commands run twice in a run, once before the first turn
  and once in the review, so a slow test suite is paid for twice; only
  npm scripts are known.

  A high note keeps a pull request a draft (`holding_notes`), with one
  exception: a model's note whose own test ran and did not support it.
  A test that passed did not show the fault the note describes, and a
  test the Referee set aside asserts what the goal does not require.
  Such a note is still listed as high, with what became of it, and the
  run's review line counts it. A high note of the model's that no
  program checked (no test, a refused or an unloadable one) still holds:
  it is a model's word, and a person reads it before merging.

  | A model's `high` note | Holds the pull request | What is said beside it (`found_by`) |
  | --- | --- | --- |
  | Its test failed, and the Referee did not set it aside | yes, and it may ask for the one repair | a model, and a test it wrote that a program ran and saw fail |
  | Its test passed | no | the test it wrote passed, so the fault it describes was not shown and it does not hold the pull request |
  | Its test failed and was set aside | no | a second reading found the goal does not require it, so it does not hold the pull request |
  | No test, or one that was refused or proved nothing | yes | no program checked it: a person reads it before merging |

  What this does not settle: a passing test is a model's test. One that
  asserts the wrong thing releases a note that was right, and the note
  then stands in the pull request as advice with "the test it wrote
  passed" beside it.
- **Triage** (`crew/triage.py`). `legal_moves()` is code: no repair when no
  round or budget is left; no same-session repair after a revert, or once
  the session costs more to continue than a fresh one to start
  (`crew/session_cost.py: session_choice`, from the first and last model
  call of the session's turns and the time since the last one; the choice
  is a `strategy` event with `session`, `fixed`, `history`, `idle_seconds`
  and `cached`; with an agent that does not say its calls apart nothing is
  decided on cost); a
  rollback only when an earlier attempt is still the best; a question only
  when a person is at the terminal and has not been asked yet in this run.
  The model sees only the legal moves and answers with one and a one-line
  reason. A move that is not legal now, or a word that is not a move, is
  sent back to it with the legal ones while it has a step left
  (`AgentSpec.check`, #247; before, it read "Accepted." and the rules
  decided in silence), and a legal second answer is used. What it answers
  last passes the same filter: anything else then, a model error or a spent
  budget is replaced by `rule_move()`, the 0.4 rules, and what the model
  answered is kept in `rejected` and shown in the report. Triage has no
  tools.
- **Corrections.** A correction is text from the person about what done
  means. It is taken at the approval prompt, at Triage's question, from
  `--resume RUN --correct TEXT`, and from the controller's `corrections`
  callable before each turn and after each failed attempt. It goes to the
  Intent agent with the current checks, each with its steps and what it expects:
  that is what the person read, and a model that was shown the descriptions only
  wrote new checks beside the wrong ones (#375). A line then says which checks it
  changed, added and took out, and which are as they were. If the contract's hash changes it is
  saved unapproved and `approve` waits again. Checks that did not change keep
  the exact criterion that was approved. After a change, the next prompt
  restates the whole job in a fresh session, and the files that are there
  stay the fallback with a score any attempt that runs will beat.
- **Stopping.** Ctrl+C, or leaving a prompt, stops the app, kills the
  agent's process tree, snapshots the unfinished work as `stopped`, restores
  the best attempt or the baseline, writes the evidence as `cancelled` and
  exits 130. The commands that change no file of the project (`verify`,
  `replay`, `test`, `look`, `demo`, `contract draft`, `doctor --start`), and
  `deslop` while it opens the app, share one guard, `cli/ctrl_c.py`: the first
  press cancels the work, so that what opened the app and the browser closes
  them, and the command says "Stopped", names what it left on disk and exits
  130. A second press does not wait for that. An error that no press made goes
  through as it is.
- **Resuming** (`GraphController.resume`, `contexer run --resume RUN`). The
  checkpoint is `checkpoint.sqlite` in the run folder, written with
  `durability="sync"`. The run folder is in the project, where the coding
  agent's code runs as the person and can rewrite the contract, its approval
  and the checkpoint together. So each run also keeps a record outside the
  project (`contract/runrecord.py`):
  `~/.contexer/runs/<project hash>/<run id>.json` (under `CONTEXER_HOME` when
  it is set) with the contract's id, every content hash a person approved in
  the run (written at the start of `run`, and in `GraphController._answer`
  when a person says yes to the checks) and the digest of the files that
  define done (written by `RunContext.recapture_guard`, at the start and each
  time Contexer itself writes those files), and the commit the run began on with
  the paths git ignored then and the files it did not have (`_keep_start`, for a
  hand-over planned after a resume) and what the first snapshot left out (§10). When the graph reaches
  its end, only where the run began is kept (`finish`), for `contexer restore`;
  `runs prune` removes it. Resume refuses a run with no checkpoint (one made
  before 0.5.0, or a verification) and a finished run (its `run.json` is not
  read back and handed off as the run's result: `contexer runs show RUN`
  shows it). It refuses a run with no record outside the project (one started
  by an earlier version, a project folder that moved, another
  `CONTEXER_HOME`), and a run whose record cannot be read. It refuses, naming
  the files and the contract, when a file that defines done differs from the
  digest in the checkpoint or in the record: those files are not in the
  snapshots, so a change made while the run was down was approved by nobody,
  and a checkpoint rewritten to agree with the changed files still disagrees
  with the record. One difference is let through (`_only_who_approved`): the
  files match the record, and all the checkpoint has not seen is who approved
  the run's own contract, with the content it was approved at. And it refuses
  when the checkpoint's approved hash is not one the record holds. With
  `--pr` the approved checks are shown and must be approved again before
  anything is put back (`reapprove`); anything but a yes, an edit made to the
  checks meanwhile (put back), or nobody to ask refuses the resume. When only `--yes` had approved
  them, that yes is written into the contract as the person's approval (#371):
  last before the graph goes on, with the new digest in the record and, as an
  update of the graph's state, in the checkpoint. A Ctrl+C that came with the
  yes is taken before that, and nothing is written; a process that dies between
  the record and the checkpoint leaves the one difference above. What a kill
  still costs: a run that refuses to resume, when the process dies between the
  contract and the record, or after another step wrote those files and before
  its state was stored. That is the safe side: going on would drop the rest of
  the step, such as an answer about the reading, without a word. Otherwise the
  files as they are are kept as `refs/contexer/<run>/before-resume`, the work
  tree is reset to the snapshot the next node expects, and the graph
  continues; a pending question is asked again. The record is defence in
  depth, not a sandbox: the agent's code could write `~/.contexer` too, if it
  knew to; a project's `.env` cannot move it (`CONTEXER_HOME` is refused
  there).
- **Resuming into a coding turn that was cut off** (`graph/cut_off.py`). A
  node writes to the state only by returning, so a turn that never returned
  left nothing in the checkpoint: not its session, not its files. The turn is
  therefore written down while it runs: each adapter says the session a turn
  runs in as soon as its agent has one (`agents/base.py: Progress("session")`),
  and the run keeps it in `turn.json` beside the checkpoint (the attempt, the
  adapter's name, the session id). When the next node is `coder_turn` and
  `turn.json` is for that attempt and that adapter, `coder_turn` brings the
  turn's files back (the `stopped` snapshot after an orderly stop, the files
  as they were found after a kill), runs the tamper guard on them, and sends
  one sentence in that session: the agent was interrupted, the files are as
  it left them, finish. Both halves are one attempt: one snapshot, one diff.
  `attempt-<n>/prompt.md` holds the instruction and that sentence.
  The turn starts again from the last finished step, as a resume always did
  before, and a line says why, when: the files were changed after an
  orderly stop (code cannot tell whose they are); the brought-back files
  changed what defines done (they are not kept in the project, and the
  guard's files are put back); another adapter is resumed with; the agent
  fails at once with no tool call and no file changed (the session is gone);
  or the agent says it is in another session than the one asked for (it is
  stopped at once: a new session knows nothing of the job). A turn whose
  agent had not said a session starts again too, with no line: there is
  nothing of it to continue. A correction given with the resume restates the
  job and continues nothing. The stopped work stays restorable either way
  (`contexer restore RUN --stopped` or `--before-resume`). `turn.json` and
  `stopped.ref` are in a folder the
  coding agent's shell can write to, so what is read from them is held to a
  shape first: a session id that could read as an option is no session id,
  and a stop marker must name the run's own `stopped` snapshot.
  `contexer runs show RUN` says which of the two a resume would do
  (`graph/resume_point.py`); it reads the checkpoint and changes nothing.
  `contexer runs` lists a run with a checkpoint and no outcome as `stopped`
  with that sentence, or as `running` while the run lock is a living
  process's (#269), and the next run names it (`left_by_a_kill`).
- **Not built.** The Tester does not explore inside the loop: `test` replays
  approved checks only.

## 10. Snapshots

`checkpoint/shadow.py: ShadowRepo` is a private git repository at
`.contexer/shadow.git` whose work tree is the project:

- It works in folders that are not git repositories and never touches the
  user's `.git`, branches, index or stash (`GIT_DIR`/`GIT_WORK_TREE` are set
  per command; `GIT_INDEX_FILE` removed).
- Config: `core.autocrlf=false`, `core.safecrlf=false` (byte-exact),
  `core.longpaths=true`, `gc.auto=0`. `info/exclude`: `/.contexer/`,
  `node_modules/`, `.next/`, `.nuxt/`, `.svelte-kit/`, `.turbo/`, `.vercel/`,
  `.cache/`, `dist/`, `coverage/`, `.venv/`, `venv/`, `__pycache__/`, `*.log`.
  The project's own `.gitignore` files apply too.
- A file that holds secrets by name (`secretfiles.py: is_secret_file`) is
  never snapshotted, diffed or restored, whether or not git ignores it. That
  is decided for each path before `git add` (`_stage`), not by a pattern: a
  `!.env.production` in a `.gitignore` would win over one. A turn that
  changed one is named (`checkpoint/outside.py`) and the pull request is a
  draft. A snapshot from before this rule may hold one: every diff and
  restore reads it without those files (`_without_secrets`), and
  `contexer restore RUN --attempt N` names those missing on disk and writes
  them back with `--secrets`, never over a file that is there.
- Because no snapshot can bring a secret file back, the run copies each one
  before its first coding turn (`checkpoint/kept.py`, `graph/kept_secrets.py`)
  to `~/.contexer/kept/<project hash>/<run id>/`: outside the project, which
  a workflow uploads from, and in no git store. That copy is made once and
  never changed. After each coding turn, before the checks, and when the run
  ends, stops or is resumed, a file that is missing is put back. After a turn
  it still counts as a change no snapshot holds, named and a draft: an app at
  `--url` that reloaded during the turn may run on without the file, and the
  checks then pass on that. An app that Contexer started is started again
  with it (`RunningApp.files_changed`). No file is written over: a changed
  one may hold what the person typed since, so it is left and named with
  `contexer restore RUN --secrets`. A file made during the run is left and
  named. The put-back runs on the event loop's thread, so nothing still writes
  when a Ctrl+C ends the run.
- Only `restore --secrets` writes over a secret file. It first keeps what is
  there under the next number, no number is used twice, and it prints the
  command that goes back, `--secrets --kept N`. A file that changes between
  the two is left. Every other restore, `--undo` too, leaves these files
  alone. Every restore holds the run lock: a run writes the same files, and
  prune deletes what a restore keeps.
- A file that cannot be copied (a full disk, over 20 MB, `CONTEXER_HOME`
  inside the project, where a copy would be in the diff) is named before the
  first turn, and at the end when it changed; no command is named for it. For
  a link the bytes behind it are copied and a change there is named, but the
  file behind it is never written: it can be outside the project. Where a copy
  is, a path in the home folder and a digest of the secret, is printed only by
  `restore --secrets` and `runs prune`, never in what a run says: that reaches
  the pull request. The copy is deleted as the last act of the run when every
  file is as it was, and with the run by `runs prune`. The agent's code runs as the same person and
  can write there: a path that is no secret file inside the project is not
  written, nor one that a link or junction leads out of it, and a copy whose
  bytes do not have the SHA-256 it is named for is not used.
- The work tree is the project folder, so the snapshot repository reads only
  the ignore files inside it. At each snapshot the person's own repository,
  when the project is in one, is asked what it ignores in the project folder
  (`_ignored_by_repository`: `ls-files --others --ignored --exclude-standard
  --directory` there, 60 seconds at most, with no program its settings name),
  and the answers join the frozen excludes. That covers a `.gitignore` above
  a project that is a folder of a larger repository, and `.git/info/exclude`.
  A folder is left out whole only when a rule names it (`check-ignore`); a
  folder that merely holds ignored files still takes the run's new files.
  The first time, what an earlier snapshot repository recorded of those
  paths is forgotten (`rm --cached`), not deleted.
- `snapshot(ref)`: `add --all`, `write-tree`, `commit-tree` (no parent), and
  `update-ref refs/contexer/<ref>`.
- `restore(commit)`: index the current state first (so files created since
  are known), then `read-tree -u --reset`: created files are removed, ignored
  files are left alone. It deletes and writes over only what the index holds as
  it is now, so what the snapshot before a restore holds too. git itself writes
  over a file it does not know and deletes a folder that stands where a file
  goes, so before it is asked, `there.py: in_the_way` looks at each file of the
  snapshot that the index does not have: at each folder on the way, at what
  stands there and, for a folder, at all that is in it. Something no snapshot
  holds, or that the disk does not say anything about, stays; that file is not
  put back, and it is said which.
- On Windows a program that has a file open can keep git from replacing it.
  git goes on with the other files and fails at the end (`PartlyRestored`: the
  command says that it is partly done, with git's words for the file). Of a
  file made since that it cannot delete it only warns, so `restore` looks
  whether it is still there and returns it with the databases that stayed.
- What was there when the run began (`begin`, right after snapshot 0): the
  paths git ignored and that snapshot left out, the repositories inside the
  project (git records their commit only), and the junctions with where they
  led. It is kept in the run's record outside the project
  (`contract/runrecord.py`: `left_out`, `links`), so `contexer restore` and a
  resume read the same. A path on that list is in no later snapshot, tree or
  diff, whatever an ignore file says by then, so no diff shows it and no revert
  removes it (`_left_apart`). No path that snapshot 0 holds is on it, and a
  file the run made and ignored later goes on being recorded. For a run
  without a record, git's word of now counts, as it did before.
- The list is asked of the snapshot repository, not of the person's: that one
  may have a `dist/` in git, which no snapshot holds. The hand-over has the
  list of the person's own repository (`ignored`). Both come from
  `checkpoint/ignored.py`, and `among` compares for both.
- A Windows junction is a folder to git, wherever it leads. One that was not
  there when the run began, or led elsewhere, is left out like a path on the
  list and named, and its name is among what the attempt changed outside the
  snapshots, so the pull request is a draft. The hand-over takes nothing from
  behind it (`HandoffPlan.links`), nor from behind one beside the project, in
  the same repository, which it looks for itself. Those the person had are folders of the
  project, as before. A symbolic link is recorded as a link, never what is
  behind it.
- No file that is in a repository of its own inside the project is changed. git records the commit it is on and none of its files; one
  without a commit would stop `git add --all`, so that is left out
  (`_add_all`). The last line of a snapshot's message has a digest of the files
  in each (`repositories`, by path, size and time; git is asked for the names
  with an empty index, so no setting of that repository is read).
  `changed_inside` compares it with now, for a run's result and a restore.
  The digest never stops a snapshot: junctions are found first and not entered
  (`there.py: junctions_in`), and a folder git cannot read is noted as such, so
  that two such digests do not pass for "unchanged" (`unread_inside`).
- The snapshot before a `contexer restore` puts the ignore files back too, so
  what it left out is noted as well (`<run>.undo`), and `--undo` goes by that:
  a rule that lets a file in again would have it deleted. An undo moves both
  only when it went through, so one that was stopped is run again and goes back
  to the same.
- `changed_paths` (`diff --name-only --no-renames`), `diff` (stat and patch,
  masked and cut at 200,000 characters; `max_chars=None` is all of it, unmasked,
  for code to read), `resolve(ref)`.
- `unsafe_work_tree` refuses a drive root or the home folder.
- Every git call passes `-c core.hooksPath=<null device>`, `core.fsmonitor=false`,
  `commit.gpgSign=false`, and diffs use `--no-ext-diff --no-textconv`: the folder is
  inside the project, so the coding agent can write to it, and nothing planted there
  (a hook, a setting that names a program) is started.
- No filter driver runs (GHSA-xxrm-f8cp-6hrj). A clean or smudge filter is a
  program, and an attributes file chooses it: the project's `.gitattributes`,
  `info/attributes`, `core.attributesFile` or the system file. Each call passes
  `core.attributesFile=<null device>` and `GIT_ATTR_NOSYSTEM=1`, and reads the
  project's attributes from the empty tree (`--attr-source`, git 2.41). An
  older git gets every `filter.<name>` it can see turned off by name. So a
  snapshot holds the bytes on disk, whatever `.gitattributes` says.
- Before each call, `shadow.git/config` is written again from what `git init`
  found (file modes, symlinks, case) and the settings above, and
  `info/attributes`, `commondir` and `config.worktree` are removed: what an
  agent wrote there is never read. The call gets no repository token
  (`procutil.REPOSITORY_TOKENS`) and `GIT_NO_REPLACE_OBJECTS=1`, so a planted
  replacement ref does not change what a restore writes back.

Refs per run: `<run>/0` (baseline), `<run>/<n>` (attempts), `<run>/asked` (the
attempt's files while the code as it was found is asked), `<run>/during-asked-<k>`
(what was saved the k-th such time), `<run>/stopped`,
`<run>/undo` (before a `contexer restore`), `<run>/before-resume`.

A snapshot holds a local database only when the project's `.gitignore` takes it
back in (`!seed.db`), and then with its log, as both were at one moment
(`checkpoint/databases.py`). `checkpoint/outside.py` compares a database by
what it holds (`checkpoint/sqlitefile.py`, #373): in WAL mode a commit changes
only the `-wal` while the app has the database open, and a reader that closes
last changes the main file. A database with a log beside it is copied to a
temporary folder, SQLite opens and closes the copy, and the digest is of the
main file that leaves, without the header fields that opening changes. What
cannot be read so is compared by size and time, and so is a database behind a
link, which can lie outside the project: the link, the file it leads to and the
logs beside that. Who asks for the files that hold secrets alone (the stop hook,
`checkpoint/kept.py`) has no database read. `contexer restore` names each
database the snapshot does not hold whose file or log has a time later than the
snapshot (`written_since`). A snapshot's time is in whole seconds, so a write in
that same second is not named.

### Pruning (`contexer runs prune`, `cli/runs_cli.py: prune`)

Nothing else removes run folders or snapshots, and `gc.auto` is 0, so both
grow until a person prunes.

- **What goes.** Direct children of `.contexer/runs` that are plain folders
  named like a run id (`YYYYMMDD-HHMMSS-xxxx`), sorted by name, newest first
  as `contexer runs` lists them; the first `--keep N` (default 20, 0 allowed)
  stay. The folders of `contexer look` are counted apart, so that many looks do
  not push out a run.
  A symlink or a Windows junction is never entered and is left where it
  is, also when it is named like a run; a `runs` folder or a `.contexer` that
  is itself a link is refused. Other folders and files are left and named.
  Outside `runs/` and `shadow.git`, only the run's record and its copy of
  secret files in the per-user folder are removed. So is a copy whose run
  folder is gone, also when there are no runs. The copy of another project
  that is not where it was is named with its folder and never deleted: the
  project may be renamed or on a disk that is not connected. Every
  version of a secret file that is not what the project holds now, in a copy
  or in a snapshot an earlier version made, is named before the question, with
  the command that writes it back.
- **Unfinished runs are kept.** A run older than the newest N stays when it
  has `stopped.ref`, when its `run.json` ends in `cancelled` or
  `internal_error`, or when it has a checkpoint and no `run.json` (killed):
  `run --resume` can continue it, and its unfinished work exists only in its
  `stopped` snapshot. The output names it. `--include-unfinished` removes
  these too.
- **Lock.** The run lock is taken before the list is made and held until the
  last removal. When a run holds it, nothing is removed and the command
  exits 2 with the holder's name. `--dry-run`, and a call with no terminal
  and no `--yes`, remove nothing and so take no lock.
- **Asking.** The list (folder size, number of snapshots, outcome) is
  printed, then a yes/no question with "no" as the default. `--yes` skips
  the question. With no terminal and no `--yes` nothing is removed and the
  exit code is 2.
- **Removing.** The folder first (`shutil.rmtree`, which removes a link
  inside a run as a link; read-only files are made writable and retried; on
  Windows the `\\?\` path form lifts the 260-character limit), then
  `ShadowRepo.drop_run`, which deletes `refs/contexer/<run>/*` for exactly
  that run. A folder that could not be removed keeps its snapshots, and the
  exit code is 1.
- **Collecting.** `ShadowRepo.collect` runs `git gc --prune=now` with the
  same no-hook settings as every other call. `gc.recentObjectsHook` names a
  program that git starts while pruning and that no command-line setting
  turns off; one found in the snapshot repository's own config is removed
  first, and if it is still set (in the person's global config) nothing is
  collected and the command says so. The space freed is the run folders plus
  the difference in the size of `shadow.git`. Objects the index holds (the
  files as they were at the last snapshot) are not freed.
- **Not covered.** `contexer verify` and `contexer replay` do not take the
  run lock, so `--keep 0` during one of them removes the folder it is
  writing to. Snapshots whose run folder was deleted by hand are not found
  and stay.

## 11. Coding agent adapters

Two directions. Below, Contexer starts an agent headless and drives it. The
other way round, an agent a person is already working in calls Contexer:
`contexer mcp` (`integrations/mcp_server.py`) is a Model Context Protocol
server on stdio, built on the official `mcp` SDK. Its tools are
`contexer_checks`, `contexer_verify`, `contexer_probe`, `contexer_brief` and `contexer_status`,
each taking at most one optional string (`contract`, an id matched against
the project's contracts and never opened as a path). `contexer_verify` takes
the run lock, replays in a worker thread so the server keeps answering, and
returns the same expected-and-actual report a repair prompt carries, with
the browser that replayed the checks on its second line (`Replayed in a real
browser: Chromium 131.0.6778.33 (headless).`; absent when no check was
replayed). Nothing in the module prints, because stdout carries the
protocol. No tool writes what defines done; `tests/test_mcp_server.py`
drives the server with a real client and holds that.

**While a replay runs** (issue 237). `integrations/replay.py: replay` takes
`on_note` and tells it what the replay does as it does it (`ReplayNote`):
`start` before the app is started (how many checks), `app` when it answers
(its address), `browser` once (name, version, headless or not, from the
runner's `ReplayProgress`), and `check` as each check ends (which one, passed
or failed, the seconds). A note has a `step` of `steps`, the checks plus
two, counted over every contract. `contexer_verify` sends each as an MCP
`notifications/progress` (`progress`, `total`, `message`). The replay runs
on an event loop of its own in the worker thread, so a note crosses to the
server's loop through a queue and the replay does not wait for the client to
read; every note is sent before the result. The SDK sends a notification
only when the call carried a progress token, so a client that asked for
none gets none, and a notification that cannot be sent is dropped.
OpenCode 1.4.3 is such a client: its `tools/call` carries no `_meta`
(recorded between it and `contexer mcp` on 2026-12-10), so nothing is sent
to it while a replay runs, and nothing is shown in its place. A
listener that raises is ignored: the verdict is the result's, with a
listener or without.

A failed check is left to a person when the page does not tell which item it
means, or what still holds a name that should be gone was there before its steps
(`replay.py: _a_persons`, #398): `verdict` gives its name, the reason and what a
person can do, and no expected value, actual value or page. These are fewer than
a run leaves to a person (`CheckResult.in_doubt`): a page that stayed as it was,
threw, or had a failing server is the agent's, and so is a check the rate limit
stopped. The hook and the server have no baseline: whether such a check passed
before the agent's work is not known, so one that the agent just broke can be
left to a person too. When every
reason is such a check (`only_for_a_person`), the agent is asked for no change
and the stop hook lets it stop. The outcome stays as it was, and both say that
the work is not proven.

The server is something the agent may call. The stop hook is something it
cannot forget, but it can defeat it: the hook reads files in the project,
and the agent can write them. It can delete or edit a contract, write a
`.contexer/run.lock` that names a live process. Until 0.10.0 it could also
write `.contexer/hook-state.json` saying the checks passed at the current
fingerprint (which it can compute), and the stop went through with nothing
replayed: the hook's state is now outside the project (below).
So the hook never stands aside without a word (#226): a missing
`.contexer/contracts` folder, a draft ("not checked, so not proven"), a lock
held by another process (named, with its pid) and a stop with nothing
replayed because nothing changed are each said to the person. An approved
contract that was edited (its approval no longer matches), or that was
approved in the last commit (`contract/history.py`, `git ls-tree HEAD`) and
is now gone or a draft, blocks the stop under the same cap as a failing
check, as the gate holds it. `init --agent` also writes a deny rule for
`.contexer/` into the agent's own permissions (Claude Code:
`Edit(/.contexer/**)` in `permissions.deny` of `.claude/settings.json`;
OpenCode: `.contexer/*` and `*/.contexer/*` set to `deny`, last, in
`permission.edit` of `opencode.json`; Codex has no such rule), merged into
what the person has and added once. A shell command can still reach the
folder, so the CI gate is the backstop: it replays the contracts the pull
request has, holds a modified one, and holds a pull request that changed or
deleted a contract its base approved (§17, `gate/definition.py`).
`contexer init --agent claude-code|codex`
(`integrations/agent_setup.py`) adds one Stop hook to the agent's project
settings; the agent's harness then runs `contexer hook stop`
(`integrations/stop_hook.py`) each time the agent ends a turn. It takes the
run lock, replays the approved contracts with `integrations/replay.py` (the
code `contexer_verify` uses) and prints `{"decision": "block", "reason":
...}` while one fails. Its state is one file outside the project,
`~/.contexer/hooks/<project hash>.json` (`stop_hook.state_path`; the folder
is `CONTEXER_HOME`, the hash `contract/runrecord.py: project_key`, as for
the run records). A `.contexer/hook-state.json` in the project is never
read, and the hook says once that it ignored it (again when the file
changes). This is defence in depth, not a sandbox: the agent's code runs as
the same user and can write the per-user folder too; it has to know to, and
a project's `.env` cannot move the folder. The state holds the
session, the blocks in a row (the stop goes through after `--max-blocks`,
else `[hook] max_blocks` in `contexer.toml`, else three, with a message to
the person; a `contexer.toml` that cannot be used leaves three, and the
replay says what is wrong with the file), and a fingerprint of the
project's files (the snapshot repository's tree id, and the size and time of
the secret files it leaves out) and approved contracts,
so nothing is replayed when nothing changed since a pass. It always exits
0, and an exception inside Contexer lets the stop through. Claude Code and
Codex parse the hook's whole output as one object when it ends, so the hook
prints nothing before its decision for them.

OpenCode has no hook that can refuse a stop, so `init --agent opencode`
copies a plugin into `.opencode/plugins/contexer.js` (OpenCode 1.4 loads
`{plugin,plugins}/*.{ts,js}` from a project's `.opencode/`; checked with
`opencode debug config` on 1.4.3). The plugin ships in the package as
`integrations/opencode_plugin.js`, a dependency-free ES module whose first
line marks it as Contexer's: a file there without that line is never
overwritten, and an older one of Contexer's is brought up to date. On
`session.idle` for a session with no `parentID` (a sub-agent's session has
one), it runs `contexer hook stop --agent opencode --dir <project>` with
`{"session_id", "cwd"}` on stdin. With `--agent opencode` the command's last
line is one object, always: `{"refuse": bool, "message": str, "gave_up":
bool}`. When it replays, it first prints and flushes one line `{"note":
str}` (`stop_hook.opencode_note`), before the app is started: "Contexer is
replaying 7 approved checks in Chromium", and what follows. The plugin reads
the command's output line by line and sends the first note of a check run
into the session with `noReply: true`, so the wait has a name; a stop that
replays nothing prints no note. A plugin from before 0.11 reads only the
last line, and this plugin needs no note, so either side can be the older
one. The decision is `answer_stop`'s, so the cap, the "nothing changed" skip
and a remembered `contexer_verify` pass hold unchanged. On `refuse` the
plugin sends `message` into the same session with
`client.session.promptAsync`; any other non-empty message (the replay
passed, giving up, why nothing was replayed, or Contexer failing) goes with `noReply: true`, shown
without a model turn. A pass has a message only for a listener that was told
the replay began (`stop_hook._passed`: "all 7 approved checks passed in
Chromium 151.0 (headless)", and the report), so Claude Code and Codex are
still told nothing on a pass, but for one line when no person approved the
reading of the goal the checks are for (#371). Seen in OpenCode 1.4.3: a `noReply` message
is stored as a user message that no assistant message answers, and it
raises no `session.idle`, so it starts no second check. One check runs per session at
a time, the child is killed with its tree after 11 minutes, and nothing
thrown inside the plugin reaches OpenCode. `tests/js/opencode_plugin.test.mjs`
drives it with a fake client, run from `tests/test_opencode_plugin.py`
through `node`.

`init --agent` (`agent_setup.set_up`) does four things per agent, each in
the file that agent reads: the server (`.mcp.json`; a table appended to
`.codex/config.toml`, which is parsed to check and never rewritten;
`mcp.contexer` merged into `opencode.json`, which is created with its
`$schema` when missing, while an `opencode.jsonc` or a file with comments is
left alone and the block to add is printed), the hook (or OpenCode's
plugin), the deny rule for `.contexer/` (above), and the instructions (a skill at `.claude/skills/contexer/SKILL.md`,
or a block in `AGENTS.md` that starts with a marker so it is added once).

`agents/base.py: CodingAgentAdapter.run_turn(workdir, prompt, *, session_id,
timeout, budget_usd, on_progress, silence_timeout, call_timeout) -> AgentTurn` with `status`
(`completed`, `failed`, `timeout`, `budget_exceeded`, `cancelled`),
`session_id`, `summary`, `error`, `cost_usd`, `duration_seconds`,
`num_turns`, `tool_calls`, `tokens` (every token of the turn's model calls,
where the agent says), `usage` (the same tokens by what they are paid as,
below), `files_touched`, `permission_denials`. The turn is
informational only. Process-based adapters track their running trees
(`_track`/`_untrack`); `stop()` kills them, and `close()` calls `stop()`.

**Progress during a turn** (`agents/base.py: Progress`, `TurnWatcher`,
`tell`). `on_progress` given a plain callback is told one line per tool
call, as it always was. Given a `TurnWatcher`, it is told each `Progress`
whole: a `tool` call with its tool and target and whether it is still
`running`, `busy` when the model has begun something that is not a call
yet, `idle` when what was running is over and the model is waited on
again, a `message` the agent wrote, `usage`, and the counts so far
(`files`, `tokens`, `cost_usd`; None where the agent's stream does not say,
never zero). What each adapter can say:

| Adapter | Calls | Said | Tokens | Known to be at work |
| --- | --- | --- | --- | --- |
| Claude Code | each `tool_use`, running until its `tool_result` | each text block | per message of the model as the stream has it; the whole turn from `result` | inside a tool call only: the stream has whole messages, so a model that is writing one sends nothing |
| Codex | commands and MCP calls from `item.started` to `item.completed`; edits when done | each `agent_message` | once, at `turn.completed` | inside a command or a tool call only |
| OpenCode | each tool part, running until it is `completed` or `error` | each text part when it has ended | per `step-finish` part | also while a thought, a message or a tool call's input has begun and not ended (the server stores a part at its start and at its end, not the words between) |

**What a turn's tokens are paid as** (`agents/base.py: TokenCounts`, issue
241). One figure for every token read as `165.6k tokens` for a turn that
sent 56,531 fresh, read 108,016 from the cache and wrote 1,004, in 6 model
calls. `AgentTurn.usage`, and `Progress.usage` while the turn runs, hold
`input` (sent fresh: neither read from a cache nor written to one),
`cache_read`, `cache_write`, `output` (reasoning included) and `calls` (the
model calls they are of; null where the agent does not say). No part is
inside another, so the four add up to `tokens`, which is what it always was.
`usage` is null when the agent said nothing, when a turn was stopped during
its only model call (no count had arrived yet), and in a `run.json` from before
it was recorded. The agents count differently, and each adapter brings its
agent's count to this one:

| Adapter | Its agent's count | Model calls | A resumed session |
| --- | --- | --- | --- |
| Claude Code | `input_tokens` leaves the cache out; `cache_read_input_tokens` and `cache_creation_input_tokens` stand beside it. Taken as they come | the messages of the model in the stream (one id, one call) | the stream's messages are the invocation's own, and the `result`'s `usage` is taken to be (as `tokens` always took it; not measured on a live resumed session). `total_cost_usd` runs on, and is charged as the difference (`SessionTotals.turn_cost`) |
| Codex | `cached_input_tokens` is part of `input_tokens`, and `reasoning_output_tokens` part of `output_tokens`: `input` is the input without its cached part. It reports no cache write | not said: `calls` is null | `turn.completed` has the thread's counts so far: each part is the difference from the thread's last turn (`SessionTotals.turn_counts`), kept in the run's state with the total, so a resumed run goes on counting. A thread whose total was kept by an older Contexer has no parts for its next turn (`usage` null, `tokens` still the difference) |
| OpenCode | a `step-finish` part's `tokens.input` leaves the cache out (measured on 1.4.3: input 764 beside `cache.read` 26,620); `reasoning` is added to the output | the `step-finish` parts of the turn | the session's earlier parts are set aside before the prompt is sent, so only this turn's steps count |

No price is worked out from these: Claude Code reports its own cost, and a
turn of Codex or OpenCode is recorded with no cost, as before. The counts
are what a price would need (`crew/budget.py: Budget.price` takes the cached
and the written part for Contexer's own agents).

No adapter reports cost before its turn ends. The run turns this into
events (`graph/turn_events.py`, below under the run view).

**A turn in which the agent sends nothing** (`run_turn(silence_timeout=)`,
from `[agent] silence_timeout`, 240 s; 0 turns it off). `turn_timeout` ends
a turn however busy the agent is. This one is for a model that never
answers: seen on 2026-12-05, a session that received nothing for 904 s and
ended "Execution timed out after 900.0 seconds" with no word about the
model. The limit is handed to every adapter, and an adapter acts on it only
where it can tell a silent model from an agent at work:

- **OpenCode** ends the turn when the session has gained nothing from the
  agent for that long (no new part, no tool call that went on, no text) and
  nothing the agent began is unfinished (`_ToolWatch.follow`). A running
  tool call is not silence, however long the command takes; nor is a
  thought, a message or a tool call's input that has begun, because the
  server does not store the words in between. The session is aborted and
  the turn is `failed` with: "opencode/<model> sent nothing for 4m 00s, so
  the turn was stopped. The model may be rate-limited or not available: try
  another with --model, or run `contexer setup`." When the server said what
  is wrong, that takes the place of the guess ("OpenCode reported: Too Many
  Requests (retry 6)"): the provider's answer while the server retries a
  call (`GET /session/status`, type `retry`), or the error on the turn's
  message. The same text is added to a turn that reaches `turn_timeout`.
  A turn that changed nothing ends the run `agent_error` with that sentence
  as its reason; one that changed files is checked like any failed turn.
  What it cannot see: a model that began a part and then stopped. That
  waits for `turn_timeout`; a command that hangs is below. A model that thinks
  for longer than the limit without the server storing a thought is ended
  too: raise the limit for it, or set 0.
- **Claude Code and Codex** do not end a turn early. Their streams have
  whole messages and items, so a model that is writing a long file sends
  nothing for minutes, the same as one that is gone. The run shows the
  silence (`no answer from <model> for 2m 10s`) and `turn_timeout` ends the
  turn.

**A command that does not end** (`run_turn(call_timeout=)`, from `[agent]
call_timeout`, 600 s; 0 turns it off; #324). Seen on 2026-12-23 on
OpenCode 1.4.3 on Windows: `find / -name ...` with a timeout of 60 s ran
for 700, until `turn_timeout`. The timeout a command asks for is in the
session: a `bash` part's `state.input.timeout`, in milliseconds, there
from the moment the call runs. `_ToolWatch` adds up the time it sees a
command running, look by look, by its own clock (the part's start time is written anew when a call ends),
and ends the turn a minute (`CALL_GRACE`) after the timeout the command
asked for. One look adds at most 10 s (`_LOOK_CAP`), so a machine that
slept does not end an install. A command that named no timeout, or a value
that is no positive number, gets `call_timeout`. That is a backstop:
OpenCode ends such a command itself at 120 s, so ten minutes is reached
only when that failed, or when a person raised OpenCode's own default.
Only shell commands are timed: an MCP call, a `batch` and a `task` (a
sub-agent at work) are left to `turn_timeout`.
OpenCode has no way to end one call, so the turn is `failed` with:
"OpenCode's command was still running after 2m 01s, past the 1m 00s it
asked for, so the turn was stopped. The command: "find / ..."." The
adapter gives the command whole and on its own
(`AgentTurn.stopped_command`); the run masks it, then cuts it, because a
masker knows a secret only whole. The session is aborted first; then the
server Contexer started is ended with every
process under it (`procutil.ProcessTree`), because the command had
outlived OpenCode's own limit on it. The next turn starts a server and
continues the session, which OpenCode keeps on disk. The same is done
when `turn_timeout` ends a turn inside a tool call. On macOS and Linux
OpenCode starts a command in a process group of its own, so the groups
below the server are listed (`ps`) before it is told to stop, and are ended too
(`ProcessTree.ends_detached`); a process whose parent had ended already is
not found, nor is any when Contexer is killed outright. Where `ps` is
missing (slim containers), a detached command is not ended. A server the
person started (`OPENCODE_SERVER_URL`) is only told to abort, and the
message says that the command may still be running.

Files the turn had changed are kept and checked. After a turn that had
changed none, `guard_snapshot` leads back to `coder_turn`
(`go_on_after`), which sends the job again in the same session. No repair
round is used for it (`Attempt.hung`): nothing was built that one could
repair. Seen live (#434): two searches that hung used two of three
attempts, and none was left for the one mistake in the work. A run goes
on like that at most three times (`facts.py: MAX_HUNG_TURNS`) and then
ends `agent_error`; its time and its budget are asked before every turn,
as for any other. Such a turn is no attempt for the rules that compare
attempts: the same failure again, Triage, the switch to a second model.
Every later prompt names the last three such commands once and says not to
run them again in the same way, and to search with the agent's own tool
(`stopped_commands`, `prompts.py: stopped_commands_note`), quoted as
untrusted text.

Claude Code and Codex are
left to `turn_timeout`.

**Nothing OpenCode asks a person may wait for an answer**
(`opencode_agent.py: _for_a_run`, `_ToolWatch._refuse_what_is_asked`).
OpenCode can stop a tool call and ask whether it may go on, and the
server waits for the answer for as long as the turn lasts. Seen on
2026-12-05 on OpenCode 1.4.3: a model searched from the root of the drive
(`glob` with the path `/`), the server asked for `external_directory` with
the pattern `C:\*`, and the turn hung until Contexer's time limit. Three
layers:

1. *The configuration the server is started with.* What 1.4.3 asks about
   by default is refused (`agent/agent.ts`): `external_directory` and
   `doom_loop` become `deny`, and `read` denies `*.env.*` (OpenCode's code
   asks before it reads an env file; its documentation says it denies) and
   still allows `*.env.example`. `question`, the tool with which the model
   asks the person something, is always `deny`: `opencode serve` offers
   it, and its answer would not come either. In the person's own
   `OPENCODE_CONFIG_CONTENT` every `ask` becomes `deny` for the run, at any
   level: one word for all permissions, a permission's word, a rule by
   pattern, and an agent's own `permission`. What they allow or deny stays:
   `external_directory: "allow"` is kept, rules such as
   `{"~/shared/**": "allow"}` get `"*": "deny"` in front of them, and a
   rule of theirs for `*` leaves none of OpenCode's defaults to refuse.
2. *While a turn runs*, the watcher lists the session's pending requests
   at every look (`GET /permission?directory=`, every 2 s) and refuses each
   (`POST /permission/<id>/reply` with `{"reply": "reject", "message"}`).
   The message is what the model is told: with one the turn goes on, and a
   refusal without one ends the turn (`session/processor.ts`). The run
   says it once, as a line that stays: `! OpenCode asked to use C:\ outside
   the project: refused` (the `agent-notice` event). This is for what the
   first layer cannot see: an `ask` in an `opencode.json` of the person's,
   which the server reads itself. A failure of either call changes nothing
   for the turn.
3. *A turn that ends with a request still pending says so.* When a refusal
   failed or did not take, a turn that reaches `turn_timeout` ends "…
   OpenCode was waiting for a permission nobody could give:
   external_directory C:\*." And the silence rule treats such a call as not
   at work: after `silence_timeout` with nothing new the turn is ended with
   that as the reason, not "sent nothing".

Refusing one request also refuses the session's other pending requests,
without a reason, and that ends the turn (OpenCode's own behaviour). The
question tool's own requests (`GET /question`) are not read: the tool is
denied in the configuration.

| Adapter | How it runs |
| --- | --- |
| Claude Code (`claude_code.py`) | `claude -p --output-format stream-json --verbose --permission-mode acceptEdits` with an allowed-tools list (Read, Edit, MultiEdit, Write, Glob, Grep, LS, TodoWrite, package installs, `npx tsc`, `npm run build/lint`, `ls`, `git status/diff`) and denied tools (`Edit/MultiEdit/Write(.contexer/**)`, `git commit/push/reset/checkout`, `rm -rf`); `--max-budget-usd`, `--model`, `--resume <session>`. The prompt goes to stdin; NDJSON events are parsed for progress, cost and the final `result` |
| Codex (`codex_agent.py`) | `codex exec --json --skip-git-repo-check --sandbox workspace-write --config approval_policy="never" --config sandbox_workspace_write.network_access=true --cd <dir> [--model] -`, and `resume <thread_id> -` for repairs. Only `turn.completed` / `turn.failed` end a turn. Codex reports no cost, so `--budget` does not apply |
| OpenCode (`opencode_agent.py`) | Talks to `opencode serve` over HTTP (its own server on a free port for each run; `OPENCODE_SERVER_URL` names one to use instead), starting it if `/global/health` does not answer (60 s). A session per run; tool calls are polled every 2 s for progress. The server is started with `OPENCODE_CONFIG_CONTENT` carrying `permission.edit` rules that deny `.contexer/**` and rules that refuse whatever OpenCode would ask a person (above), added to any config the user passes (checked live on OpenCode 1.4.3; a shell command can still write there, which the tamper guard catches). On a timeout, a silence longer than `silence_timeout` or Ctrl+C the session is aborted. The model is chosen in `opencode_model.py`: the one that was named (`--model`, `[agent] model`, what setup saved, `OPENCODE_MODEL_ID` with `OPENCODE_MODEL_PROVIDER`), else Contexer's own provider and model when OpenCode knows the provider, else `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` with an `OPENROUTER_API_KEY`. With none of these the adapter is not built (`NoCodingModel`) and `contexer run` is refused before anything is drafted: OpenCode's own free models answer nothing to a program, so there is no default behind them |
| Scripted (`scripted.py`) | Applies queued file writes per turn (`None` deletes). `--agent scripted --model turns.json` reads them from a JSON list; used by tests and to try a setup without a model |

**A lean coding turn** (`agents/lean.py`; `[agent] lean`, `--lean`; off
unless asked for). An agent sends its tools' descriptions with every model
call, and a turn Contexer drives has no use for MCP servers, skills, a to-do
list, sub-agents or web fetching (issue 241: 25,002 input tokens for one
request before any work on OpenCode 1.4.3, about 6,500 without them).
`run_resources.lean_turn` asks the adapter once, before the first turn
(`CodingAgentAdapter.go_lean`), and the adapter keeps the set for every turn
of the run, a server it starts again included: tools that changed inside a
session would change the start of the next request and lose the provider's
cache. The record (`Lean`: names of tools and servers, never a value) is the
`Lean` row of the header, `lean` in the `run-start` event, and `lean` in the
run's state, from where a resume gives the agent the same set
(`graph/resume_point.py: started_lean`); the second coding model gets the
first one's.

| Adapter | What `go_lean` does |
| --- | --- |
| OpenCode | `opencode_lean.py`. `tools.{skill,task,todowrite,webfetch} = false` and `mcp.<name>.enabled = false` for every server that is on and not in `[agent] keep_mcp`, written into `OPENCODE_CONFIG_CONTENT` beside the `permission` block, which is the same with it and without (both shapes checked on 1.4.3). The names come from `opencode debug config`, OpenCode's own resolved configuration, run once in the project with no model call; only the keys of its `mcp` table are read. If it does not answer, the tools are turned off and the servers stay on. A server Contexer did not start is left as it is. A call of the model to a tool that was turned off (the tool itself, or OpenCode's `invalid` tool naming it) is passed on as a notice; the turn is not touched |
| Claude Code | `--disallowedTools` gains `Skill`, `Agent`, `TodoWrite`, `TaskCreate`, `TaskGet`, `TaskList`, `TaskUpdate`, `WebFetch` after Contexer's own denials (a bare name removes the tool from the model's context), `TodoWrite` leaves `--allowedTools`, and `--disable-slash-commands` and `--strict-mcp-config` are added (the three flags are in `claude --help` of 2.1.325; the tool names are from the tools reference). `--strict-mcp-config` is one switch for all servers, so with `keep_mcp` set it is left out and every server stays |
| Codex, Scripted | Nothing is turned off and the record says so. Codex was not installed where this was written, so no flag of its could be checked |

When each adapter says the session a turn runs in (`Progress("session")`),
which is what a resume into a cut-off turn continues (§9, Resuming):

| Adapter | Says its session | What a resume into a cut-off turn sends |
| --- | --- | --- |
| Claude Code | At the stream's first line (`system` / `init`), before the model has answered | `claude -p --resume <session>` with the one sentence on stdin |
| Codex | At `thread.started`, the first event of `codex exec --json` | `codex exec resume <thread_id> -` with the one sentence on stdin |
| OpenCode | As soon as the session is created, before the prompt is sent (a continued session: before the prompt too) | The one sentence to the same session id, on the server the resumed run starts. A session that server does not have fails the turn before any call (tested against a scripted server) |
| Scripted | Before its writes | The next queued turn, in the session asked for |

The rules for giving up are the same for all of them and are code, not what
an agent prints: a turn that fails with no tool call and no file changed, or
a session id other than the one asked for. The second is strict: a version
of an agent that gives a continued session a new id is stopped and its turn
started again, with the line that says so.

Not tried against the real agents: that each of them still has a session
whose turn was killed, that it picks the work up from the one sentence, and
what each does for a session it no longer has. The tests script those cases
with the scripted agent (`tests/test_resume_cut_off_turn.py`).

Claude Code and Codex run in a worker thread; on cancellation the tree is
killed so the thread (and Python's executor shutdown) does not wait for the
turn. Agent processes get the user's environment minus a parent Claude
session's plumbing and minus every repository token (`GITHUB_TOKEN`,
`GH_TOKEN`, `CONTEXER_GITHUB_TOKEN`, `ACTIONS_RUNTIME_TOKEN`,
`ACTIONS_ID_TOKEN_REQUEST_*`), with `CI=1`.

Agent choice (`cli/run_cli.py: choose_agent`): `--agent`, then `[agent] name`
if set in `contexer.toml`, then `CONTEXER_AGENT` (from `contexer setup`),
then `claude-code`. The model: `--model`, then `[agent] model`, then
`CONTEXER_AGENT_MODEL` when it was saved for that agent.

## 12. Models and bring your own key

### Provider catalog (`llm/catalog.py`)

`ProviderSpec(id, label, key_env, keys_url, protocol, base_url,
default_model, opencode_id, native_agent, local, note)`:

| Id | Key variable | Base URL | Default model | Native agent |
| --- | --- | --- | --- | --- |
| `openrouter` | `OPENROUTER_API_KEY` | openrouter.ai/api/v1 | `nvidia/nemotron-3-ultra-550b-a55b:free` | — |
| `anthropic` | `ANTHROPIC_API_KEY` | api.anthropic.com/v1 (Anthropic protocol) | `claude-opus-5-5` | Claude Code |
| `openai` | `OPENAI_API_KEY` | api.openai.com/v1 | `gpt-5` | Codex |
| `azure` | `AZURE_OPENAI_API_KEY` | your own, from `AZURE_OPENAI_ENDPOINT` (Azure AI Foundry; the model is your deployment name; OpenCode is told the deployment when Contexer starts it) | — | — |
| `google` | `GEMINI_API_KEY` | generativelanguage.googleapis.com/v1beta/openai | — | — |
| `groq` | `GROQ_API_KEY` | api.groq.com/openai/v1 | — | — |
| `deepseek` | `DEEPSEEK_API_KEY` | api.deepseek.com | — | — |
| `mistral` | `MISTRAL_API_KEY` | api.mistral.ai/v1 | — | — |
| `togetherai` | `TOGETHER_API_KEY` | api.together.xyz/v1 | — | — |
| `xai` | `XAI_API_KEY` | api.x.ai/v1 | — | — |
| `fireworks-ai` | `FIREWORKS_API_KEY` | api.fireworks.ai/inference/v1 | — | — |
| `cerebras` | `CEREBRAS_API_KEY` | api.cerebras.ai/v1 | — | — |
| `nvidia` | `NVIDIA_API_KEY` | integrate.api.nvidia.com/v1 | — | — |
| `ollama` | `OLLAMA_API_KEY` | localhost:11434/v1 (local, no key needed) | — | — |
| `claude-code` | none: the `claude` CLI's own login | none: one `claude -p` per call, tools off (`llm/agent_cli.py`) | `default` (the model Claude Code is set to) | Claude Code |
| `opencode` | none: OpenCode's own logins and keys | none: one message per call to an `opencode serve` of Contexer's own, tools off (`llm/opencode_cli.py`) | the model OpenCode is set to, else you name one | OpenCode |
| `custom` | `CONTEXER_CUSTOM_API_KEY` | `--base-url` | — | — |

Providers without a native agent build through OpenCode as
`<opencode_id>/<model>` (`ProviderSpec.opencode_model`). `contexer setup`
saves that id for OpenCode, and a run with no coding model saved or named
works it out by the same rule from Contexer's own provider and model
(`agents/opencode_model.py`), so the two cannot disagree.

### A coding agent's login as the model

With `claude-code` and `opencode` Contexer has no key of its own: the coding
agent a person already uses answers Contexer's calls too (drafting checks,
every step of its agents). `agent_cli.login_of` says which one answers.

MCP is not the way to this. Contexer's MCP server lets a coding agent call
Contexer; the part of MCP that goes the other way (sampling: a server borrows
the client's model) is not offered by Claude Code. So Contexer starts the
agent itself, as it does for a coding turn.

- **No tools.** The model answers in text. An agent's tools are described in
  the message, the model replies with one JSON object naming its calls, and
  `crew/base.py` runs those as it does for any model. For OpenCode every
  tool is off and every permission denied for the agent the message is sent
  to, and again with each message; what the person allowed their own agents
  does not apply to it. A `tool` part in a reply is ignored.
- **At most three requests for one answer.** OpenCode refuses a model that
  calls a tool all the same, and asks it again, with no limit of its own (98
  requests in 15 seconds were seen). The call is then stopped. The tokens of
  every request it became are counted.
- **Nothing of the project.** The server starts in an empty folder with the
  project's settings off. OpenCode has no switch for the `AGENTS.md` in its
  own settings folder, so that one still reaches the model, and so do the
  files their `instructions` name.
- **No MCP servers of the person's.** They are turned off by name. OpenCode is
  asked for the names, and started a second time when there are any. Their
  plugins do run, because a login can come from one: a plugin sees what
  Contexer asks and can start servers of its own. Their tools stay off.
- **One server per process,** on this machine only and behind a password made
  for it, ended with the process. Only the first call waits for a start (13 to 40 seconds on the
  Windows machine this was tried on); a call then took 1 to 3 seconds. Two Azure
  deployments that Contexer describes to OpenCode need a server each.
- **A refusal ends.** OpenCode tries a refused request again without end, and
  waits for as long as the provider asks. After the third refusal, or when the
  next try would come after the call's own time limit, the call is stopped and
  says what the provider said.
- **A stop ends it at every point.** Ctrl+C or an agent's time limit can come
  while the server is still starting: nothing is sent to a model after that.
- **What OpenCode prints is not repeated.** With a mistake in its settings it
  prints them whole, with the keys filled in. Contexer says to run `opencode
  serve` to see why it did not start.
- **Cost.** A login reports no price Contexer can hold a run to: set
  `input_usd_per_mtok` and `output_usd_per_mtok` under `[agents]`.

### Clients

- `llm/openrouter.py: OpenAICompatibleProvider` (the `openai` SDK) serves every
  OpenAI-protocol provider (`for_spec`). It reports the model that actually
  answered (`response.model`). Errors map to `LLMAuthenticationError` (401,
  bad key), `LLMRateLimitError` (429, quota, credits),
  `LLMModelUnavailableError` (404), `LLMNetworkError` and `LLMError`, with the
  key scrubbed from messages.
- `OpenRouterProvider`: when the model is the default, the request carries
  `extra_body={"models": [default, "openrouter/free"]}` so OpenRouter falls
  back to its free router; a model the user picked is used as given.
- `llm/anthropic.py`: plain `httpx` to `/v1/messages` (`anthropic-version:
  2023-06-01`, 16,000 max tokens, 300 s), no tool calling.

### Chat models with tools (`llm/chat.py`)

The drafting clients above cannot call tools. The agents use LangChain chat
models built from the same catalog:

- `resolve_model(provider, model, config)` gives the model, key and endpoint
  with the factory's rules (below), and refuses a provider with no key or no
  model instead of guessing.
- `chat_model(provider, model)`: `ChatAnthropic` for the Anthropic protocol;
  for every other provider one class, `ChatOpenAI`, on Chat Completions with
  the provider's base URL. OpenAI and Azure get `max_completion_tokens`
  (Azure's models refuse the old name); every other provider gets
  `max_tokens`. An Azure endpoint is recognised by its host even under the
  `custom` provider, and is accepted however it was pasted: the resource
  URL or the full URL of one API (`.../openai/v1/responses`) both become
  `.../openai/v1`. OpenRouter keeps its
  attribution headers and, for the default model, its free fallback list.
  Every OpenRouter request carries `provider.require_parameters: true`, so
  it is routed only to a provider that takes every parameter sent (`tools`
  among them).
  Building a model makes no network call, and LangChain is imported only then.
- `llm/capabilities.py: ModelCapabilities` is the record per model: context
  window, native tool calling, parallel calls, strict schemas, vision, and
  the input, output and cached-input price. Each fact carries its source:
  `catalogue` (the provider's model list; OpenRouter publishes all of it),
  `measured` (the model is in `catalog.MEASURED_MODELS`, today `gpt-5.4`
  for tool calling only, or `contexer setup` made one real tool call with
  `check_tool_calling` and saved the answer in `~/.contexer/models.json`),
  or `assumed` (nobody says: the agents' expectation, or "not known" for
  the window and the prices). `model_capabilities(provider, model)` builds
  it with one read of the model list and no model request. `contexer
  doctor` prints every row with its source (an assumed one without the mark of
  a check that passed), `contexer setup` prints it
  after saving, and `build_model` keeps it so `capabilities_of(model)`
  returns it for the chat model an agent runs on. `crew/base.py` reads two
  facts from it: native tool calling (whether a call returned as text is
  run) and the context window (when old tool results are dropped).
- `supports_tools(provider, model)`: True, False or None (nobody says),
  taken from that record.
- A model that cannot call tools gives a `ToolCallingError` that names it:
  from `require_tools` when the record says so (catalogue or measured), from
  `tool_calling_error` when the API refuses the request, and from
  `check_tool_calling` (one real tool call and its result, used by
  `contexer setup` and the live test) when the model answers without
  calling the tool. `contexer test` stops on it; `contexer run` says it
  and goes on with fixed rules and no agents.

### The agent loop (`crew/base.py`)

`run_agent(spec, model, tools, user_input, *, run_dir) -> AgentResult` runs
one agent. `AgentSpec` holds its name, system prompt, output schema (a
pydantic model) and limits: `max_steps` (30), `timeout` (600 s) and
`max_output_tokens` (4,096).

- The model gets the agent's tools plus `submit`, whose arguments are the
  output schema. Calling `submit` with a valid answer ends the run. An answer
  written as JSON text is accepted too.
- Each tool is sent as a function description with strict arguments
  (`wire_schema`, `llm/structured.py: strict_parameters`): at every depth no
  extra properties, every field required, and a field that has a default
  may be null. The tool's own schema keeps its defaults: a null for a field
  that does not take null is read as "left out" (`_given`), and a field
  left out altogether is still accepted. The `strict` flag of the function
  is not sent, so no provider is asked to enforce the schema. The loop
  does not need several calls in one reply; it runs however many arrive.
- An answer that does not fit the schema goes back to the model with what was
  wrong, at most twice (`MAX_CORRECTIONS`).
- A call whose arguments are not JSON goes back with the place where they
  break and the text around it (`llm/structured.py: where_json_breaks`, cut
  from the masked text), not with the client's own error, which begins with
  all of the arguments. A coding agent's login has no calls of its own: a
  reply that begins as the object asked for and is not JSON is such a call
  (`llm/agent_cli.py: _broken_call`, #600), and any other stays text.
  Nothing is mended.
- Tool calls in one reply run in order. A tool that raises, an unknown tool
  and bad arguments all become an error result the model can read; none ends
  the run. Results longer than 20,000 characters are cut.
- The arguments of a call are checked against the tool's schema before the
  tool runs. A call that does not fit gets the problem and the tool's
  required fields as its result. The next call of that tool that runs
  without an error is counted in `AgentResult.repaired_calls`.
- A tool call a server returned as text (`_text_call`,
  `llm/structured.py: parse_printed_call`) is run as that call when the
  model's record does not say, from a catalogue or a measurement, that it
  calls tools natively. The text must be exactly one call of one of the
  agent's own tools: a Hermes `<tool_call>` block, a `<function=name>` block
  or a Harmony `to=functions.name` message that ends the reply, or bare
  JSON, a fenced JSON block or a Gemma `tool_code` block that is the whole
  reply. It then passes the same limits, schema check and masking as any
  call, and is counted in `AgentResult.text_fallback_calls`. `submit` is
  never read from text this way, nor is a reply that was cut off or that
  carries the `<untrusted>` marker. Anything else that looks like a call is
  sent back with a correction, as before.
- Before each model call the conversation is sized: the larger of its
  characters divided by 3, and the tokens the provider counted for the last
  request plus the characters added since. Past 60% (`CONTEXT_SHARE`) of the
  model's context window, the content of old tool results is replaced by a
  one-line note under the same call id (`_drop_old_results`). Only results
  of calls that worked and are longer than 400 characters are replaced. The
  last three of those and the newest result of each tool are kept; the
  task, the model's own replies and calls, corrections and error results
  are never changed. A model whose record states no window is taken to have
  128,000 tokens (`ASSUMED_CONTEXT_WINDOW`), so a model with a smaller
  window that no catalogue states is not protected. The count is
  `AgentResult.dropped_results`, and the transcript gets a `dropped` line;
  its `tool` lines still hold every result in full.
- A clearing changes messages a provider has cached, so the request after
  it is not read from the cache. Every result the rules allow goes in the
  one step, and the next clearing is many steps away: a 40-step run on a
  32,000-token window with 5,700-character results is cleared 5 times.
  When what is never dropped leaves the conversation over 35%
  (`CLEARED_SHARE`) of the window after a clearing (a long task, say), the
  next one waits until the conversation has grown by 25% of the window
  again, and happens at 80% (`CONTEXT_CEILING`) at the latest; before, such
  a run dropped one result at every step. Each clearing is a `cleared` line
  in `trace.jsonl` with the agent, the step, the results replaced, the
  estimated tokens before and after, and the size the next one waits for
  (`contexer.cleared.*`); the transcript's `dropped` line has the same
  numbers. Not covered: when the last three results alone fill 60% of the
  window (20,000-character results on a 32,000-token window), every step
  still replaces one result.
- The last step is for the answer (`_last_step`). Before the last model
  call `max_steps` allows, an agent that has tools is sent one more message,
  after the results of the step before: this is its last step, and it is to
  call `submit` now with what it has. That call offers `submit` and no other
  tool. No tool choice is forced, since not every provider takes one. The
  transcript gets a `last_step` line with the step, the tools offered and
  the message. The call keeps the cache key, the effort and the output
  limit; its tools differ from the steps before, so a provider that caches
  by prefix reads that one request in full. An agent that hands in earlier
  never sees the message, and an agent whose only tool is `submit` is never
  sent it. A model that still does not hand in ends the run as `step_limit`.
- An agent with tools and 8 steps or more (`STEPS_LEFT_MIN_STEPS`) is told
  when 3 are left (`_say_steps_left`, #247): the last tool result of that
  step ends with `[3 steps left; the last one is for `submit`.]`. The system
  prompt gives the cap once, and in two recorded runs the Planner read until
  the notice of its last step. The line is on a message no request has
  carried yet, so every message already sent stays byte for byte what it
  was and no cached prefix changes. A step that ended on no tool result gets
  no line; the transcript gets a `steps_left` line.
- An answer that fits the schema can be checked by its caller before it is
  accepted (`AgentSpec.check`, `_checked`, #247). The check is the caller's
  own filter (Triage: the move is in `legal_moves`) and returns the problem
  or nothing. A problem goes back as a correction, counted with the others,
  and the transcript gets a `check` line. It is not asked when no step is
  left to act on it (the agent was told to hand in, or this is the last
  call it is allowed): that answer is taken as it is and the caller filters
  it after the run, as it always does. The check adds no rule and removes
  none: a model that repeats the refused answer runs out of corrections,
  and what the caller's filter refuses is still refused.
- Each limit a caller applies to an answer after the run (items in a list,
  characters in an item, the length of a reason) is said in the description
  of that field of `submit`, built from the same constant (the Planner's
  brief, the Intent agent's draft, Triage's and the Challenger's reason, the
  Tester's skills). `tests/test_answer_caps.py` fails when a number is not
  in the description the model is sent, and when a new limit of the
  Planner, the Intent agent or Triage is in neither its table nor its list
  of limits that are not about the answer.
- `AgentResult.status`: `ok`, `step_limit`, `timeout`, `invalid_output`,
  `model_error`. It also carries the steps (model calls), tool calls, tokens
  in and out, the duration, and the cost when the provider reports one
  (OpenRouter's `usage.cost`); otherwise the cost is `None`, never a guess.
- The output is the agent's opinion. Nothing in `crew/` can mark a result as
  proven.

**Transcript** (`crew/transcript.py`): each run appends to
`runs/<run-id>/agents/<name>.jsonl`. A `start` line (model, input, tools,
limits), then one `model` line per model call (step, seconds, tokens in and
out, cost, text, tool calls, or the error) and one `tool` line per tool call
(name, arguments, status, whether it was a repaired call, whether it was
read from text, result, seconds), a `steps_left` line when it was told three
steps were left, a `check` line for each answer its caller's check sent back
(step, problem), a `last_step` line when the agent was told
its last step had come (above),
then an `end` line (status, totals, the output). The totals include
`tokens_cached`, the part of `tokens_in` read from the provider's cache, and
`told_to_hand_in`: `steps` or `tokens` when the last call offered only
`submit`, empty when the agent handed in of its own accord, so a forced
hand-in can be told from a chosen one.

**Trace** (`crew/transcript.py: Trace`): `runs/<run-id>/trace.jsonl` is one
file for the whole run. Its first line names the version of OpenTelemetry's
semantic conventions it follows. The engine writes every run event as the
line `--json` prints (`graph/engine.py: _context`). Every agent writes one
`model` line per model call (agent, provider, requested and answering model,
tokens in, out and read from cache, finish reason, seconds, cost and whether
it is an estimate) and one `tool` line per tool call (name, `ok`, `repaired`,
`text-fallback` or `failed`, seconds), under `gen_ai.*` names, with `contexer.*` for what the
conventions do not name. An agent also writes a `cleared` line each time it
replaces old tool results (above); the OTLP export leaves that line out. It holds no prompt, reply, tool argument or tool
result; those are in the agent's transcript under the same agent and step.
Every line is masked. `run.json` gets each agent's count of repaired calls
from this file when the run ends.

**Usage per agent** (`evidence/test_report.py: AgentUsage`): `run.json`
(`contexer run`) and `result.json` (`contexer test`) hold one row per agent:
steps, tokens in and out, `tokens_cached` (the part of the input the provider
read from its cache; 0 also when it did not say), cost, and `model`, the model
the agent called as it was asked for. An agent that called more than one
model in a run has the last one there; the trace has every call. Each agent's
result carries the numbers out of `run_agent` and `AgentUsage.add` sums them.
`run.json` also has `agent_model`, the model the coding agent was told to use
(`--model`, `[agent] model`, `CONTEXER_AGENT_MODEL`); null when it ran on its
own default, which Contexer does not know. A file written before these fields
loads with 0 and null. `contexer runs --stats` shows the agents' tokens with
the cached share of the input, added up from `run.json`; `--by model` shows
the same share per model, added up from the trace. Both count the same
replies, so they agree for a run that has both files.

**The coding agent's usage** is with each attempt: `run.json` has
`attempts[].agent.tokens`, every token of that turn, and beside it
`attempts[].agent.usage` with `input`, `cache_read`, `cache_write`, `output`
and `calls` (above; null in a file from before issue 241, and for an agent
that said nothing). Mind the two vocabularies: for Contexer's own agents
`tokens_cached` is a part of `tokens_in`; for the coding agent `cache_read`
is beside `input`. `contexer runs show` words each attempt's usage,
and `contexer runs --stats` adds them up (`cli/usage.py`): `coder_usage`
(the parts, where a turn has them), `coder_tokens` (every token of every
turn that said any) and `coder_turns_without_parts` in `--json`, and one
row for people (`Coding agent  113,062 tokens in, 216,032 more from cache,
2,008 out, 12 model calls`), which says the tokens of turns that were not
told apart beside the rest. The model calls are summed only when every one
of those turns said them.

Each attempt also keeps the turn's first model call and its last, each on
its own: `attempts[].agent.first_call` and `attempts[].agent.last_call`,
in the shape of `usage` with `calls` 1 (`agents/base.py: CallWatch`; null
for Codex, which does not count its calls, and when several calls were
reported together). `attempts[].idle_seconds` is how long the session had
waited when a turn continued it (null for a turn that started one). The
first call's `cache_read` beside `idle_seconds` says what the provider's
cache still held; the `agent-done` event carries both. The rule that reads
them is in `docs/production/cost.md` §7.

**Masking** (`crew/transcript.py: Masker`): one masker is used
everywhere.

- What a check saw is masked where its result is made
  (`verification/runner.py: CheckRunner.masker`, applied in `finish`), and
  the page as a replay first loaded it as `gate/session.py` keeps it. The
  runner is given the `[auth]` values by `VerificationSession` (and by the
  runners of `contexer test`). So every reader gets masked text:
  `contexer_verify` and the stop hook (`integrations/replay.py: verdict`),
  the pull request's body, the commit message, the issue comment, the job
  summary, `result.json`, the report, the repair prompt and the fix prompt
  of `contexer test`.
- A text that is cut is masked before it is cut (`checks.py: masked_first`):
  cut first, a secret that began before the cut was no longer whole, and
  its first characters were shown. What it masks is always the keys and
  tokens in the environment and key-shaped text, also where nothing was set,
  and the secrets of every `masking(...)` it runs inside: a replay
  (`_exercise`), an agent's work (`run_agent`) and the writing of its task
  (`knows_secrets` on the agent's function), a whole run (`graph/engine.py:
  _drive`), `contexer test` (`cli/test_cli.py`), and where a session reads a
  page or runs a reset. One inside another adds to it. The values are masked
  together, the longest first, and an event of the page is given
  `mask_here()`, because it runs outside that context. A file quoted in part outside a run is masked by
  `browser/tools.py: project_masker`. A coding agent's adapter cuts what
  the agent said and knows no secret, so `coder_turn` masks the turn once,
  with the start of a secret a cut left behind (`Masker.cut_text`), before
  anything keeps it; `graph/turn_events.py` does the same for each tool call.
  `redact` finds a value of 8 characters or longer through white space and
  characters that show nothing.
- Every prompt for the coding agent (the first instruction, a repair, a
  restated job) is masked in `coder_turn` before it is handed over
  (`controller/prompts.py: masked_for_agent`), and that same text is kept
  as `attempt-<n>/prompt.md`. The graph's state, which the checkpoint
  keeps, holds the prompt masked as well. A prompt with no secret in it is
  sent as code wrote it. A password that is also an ordinary word is
  replaced wherever the word stands, in the rules and the checks too.

- The task an agent is given and every tool result are masked before the
  model is sent them (`crew/base.py`), and so is every line of the transcript.
- What the app prints is masked line by line as the dev server's output is
  recorded (`appserver/devserver.py: _record`), before it is kept in memory or
  written to `server.log`. `result.json`, the report, the repair prompt, the
  Diagnoser's task, `contexer mcp`'s verdict and the lines a terminal shows of
  an app that did not start all read the log from there.
- The prompt of check drafting without tools (`workflow/criteria.py`) is
  masked before it is sent.

What it replaces is exactly this, and nothing else:

1. the values the caller names: what the `[auth]` sign-in types into a field
   that looks like a password, a token or a one-time code, or takes from a
   `${NAME}` whose name does (`browser/tools.py: credential_secrets`). They
   are named for the agents of `contexer run` (`graph/context.py:
   RunContext.secrets`), of `contexer test` and of `contexer issue draft`,
   for check drafting without tools and for the server log. With a password
   in `--url`, or a token alone (`https://TOKEN@host`): that secret, as typed
   and decoded, and what a Basic `Authorization` header holds of it
   (`addresses.py: credential_values`), in the agents' prompts and in every
   check result; one under six characters or the same as the user name is
   masked only in its address and that header. The benchmark
   (`bench/`) names them for its Tester only. The email or user name of the
   test account is never masked: an agent may need to see it;
2. the exact values of the provider keys Contexer knows by variable name
   (the `key_env` of every provider in `llm/catalog.py`) and of
   `CONTEXER_GITHUB_TOKEN`, `GITHUB_TOKEN`, `GH_TOKEN`, `CODEX_API_KEY`,
   `LANGFUSE_SECRET_KEY` and `LANGFUSE_PUBLIC_KEY`, when they are set and at
   least six characters long;
3. key and token shapes, where a word starts (or right after a terminal's
   colour code): `sk-or-v1-...`, `sk-...` followed by twenty or more key
   characters, `AIza...` (Google), and GitHub's tokens (`llm/base.py:
   GITHUB_TOKEN`, which the review's scan and the push guards read too):
   `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_` and `github_pat_` with thirty or
   more characters, and `ghs_APPID_JWT`. `sk-` in the middle of a word (`task-remaining-count-label-wide`) is a name, and is
   left as it is.

Anything else passes unchanged: the app's own secrets under other variable
names (`DATABASE_URL`, `STRIPE_SECRET_KEY`, a session secret), keys of other
shapes (AWS, a JWT), and a secret that is encoded, split
over two lines or cut by a length limit. An app that prints such a value, or
a file that holds one and is read by an agent, sends it to the model
provider. Keep those out of the test environment's output, and use a
dedicated test account.

**Tracing**: with `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` set and the
`tracing` extra installed, `tracing_callbacks()` attaches Langfuse's LangChain
handler to every model call. With them unset, `langfuse` is not imported. They
are exported, never read from a `.env`: a file must not choose where every
prompt is sent.

### The Tester and `contexer test` (`browser/`, `crew/tester.py`, `cli/test_cli.py`)

```mermaid
flowchart LR
    intent["Intent, in words"] --> tester["Tester agent<br/>crew/tester.py"]
    tester -- "browser tools" --> page[("One page on the running app<br/>browser/tools.py")]
    page -- "every action a Step,<br/>every expect an observation" --> rec["Recorder"]
    tester -- "record_finding(e3)" --> findings["Findings<br/>(claims)"]
    rec --> findings
    findings --> freeze["freeze → Check<br/>browser/freeze.py"]
    freeze --> replay["CheckRunner, fresh browser, twice"]
    replay --> shown["Confirmed bugs and working behaviours"]
    replay --> dropped["unconfirmed.json"]
```

- **Browser tools.** `BrowserSession` holds one Chromium page on the app,
  with the project's signed-in state. The tools are `snapshot`, the step
  verbs (`click`, `fill`, `press`, `select`, `check`, `uncheck`, `hover`,
  `goto`), `expect`, `read_errors` (uncaught exceptions, console errors,
  requests that failed or answered 400+), `screenshot` and `reset` (a fresh
  context, the `[app] reset` command if there is one, optionally signed
  out). Targets are validated by `Locator`; actions run through
  `CheckRunner._perform` and expectations through `CheckRunner._evaluate`,
  the code a replay uses. A tool never raises: a problem is text starting
  with `Error:`, with the page's snapshot when a target matched nothing.
  Only actions that happened are recorded.
- **Recorder.** Steps since the page was last fresh, and an `Observation`
  per `expect` (id `e1`, `e2`..., the steps so far, the expectation, pass or
  fail, what the page showed, whether it was signed out).
- **Tester.** `run_tester(intent, model, browser, ...)` runs in `run_agent`
  with the browser tools and `record_finding(kind, title, observation, ...)`.
  The model gets the intent, the current snapshot and the descriptions of
  the approved checks. A finding is refused when the observation does not
  exist, when a `bug` points at a pass or a `works` at a fail, or when the
  observation was already reported. Default 40 steps, 900 s. Whatever ends
  the run, the findings recorded so far are returned.
- **Freeze and replay.** `freeze(finding)` is the recorded steps plus the one
  expectation. `replay_findings` runs every check `DEFAULT_REPEATS` (2)
  times with the project's sign-in and reset. Confirmed: a `bug` whose check
  is refuted every time, a `works` whose check passes every time.
  Unconfirmed, with the reason: the other answer, a step that could not act,
  or replays that disagreed. `draft_contract` turns the confirmed checks into
  an unapproved contract; the checks of confirmed bugs fail today and are
  the acceptance checks for the fix.
- **`contexer test`.** Builds the model (`--provider`/`--model`, else the
  drafting model's choice; a model its provider lists without tools is
  refused), starts the app, signs in, runs the Tester, replays, and writes
  `result.json`, `report.html`, `agents/<agent>.jsonl`, `replay/` screenshots,
  `draft-contract.json`, `fix-prompt.md` and `unconfirmed.json` in the run folder. `--save`
  also stores the draft among the project's contracts. Outcomes and exit
  codes: `no_bugs` 0, `bugs` 1, `could_not_test` 2 (no model, or the model
  failed before any bug was confirmed), `error` 3 (the app did not start,
  sign-in failed, Chromium missing), 130 after Ctrl+C.
- **When the app said why.** A failed `expect` records the page's visible
  `role=alert` messages. A bug whose observation has such a message is not
  asserted as a bug: the app most likely refused something on purpose and
  said so. This is decided by code, with no model; the finding is listed
  with the message (`explained` in `result.json`) for the person to judge,
  and it is not challenged, diagnosed or saved as a check. It was added
  after two model-judgement layers (the Tester seeing the message, then the
  Challenger) each let the same false alarm through on a held-out app.
- **Challenger** (`crew/challenger.py`). Replay proves that a finding's steps
  end with its expectation not holding; it cannot tell whose fault that is.
  After replay, one model call reviews the confirmed bugs against the
  intent, the steps and what the app was showing (a failed `expect` records
  the page's visible `role=alert` messages). A finding is set aside only
  with a `tester_error` verdict and a reason; a verdict on a finding that
  does not exist, any other verdict, a model error or a spent budget leave
  every finding standing. Set-aside findings are printed and stored in
  `result.json` (`set_aside`), not saved as checks, and not diagnosed.
- **Intent** (`intent/store.py`, `crew/intent.py`). A feature's intent is a
  Markdown file a person can edit: the goal, the behaviours derived from it,
  dated corrections, and assumptions taken without asking. `as_text()` is
  what the agents read; corrections are marked as overriding the rest.
  Its id is the first six words of the goal, numbered when another goal has
  it, and the goal says whose it is (`IntentStore.find`, `id_for`): the
  file's marker holds a hash of the goal it was made for (`for=`), so an
  edited goal is still found, and a second goal with the same first words is
  given nothing of the first (#328). A file of 0.11 or earlier has no `for=`
  and is found by its goal or, when that was edited, by its title; saving it
  keeps that mark (`for=held-...`, `for=title-...`). When 0.11 rewrote the
  title after an edit, the file cannot be told from another goal's: the goal
  gets a new intent and the command names the old file (`old_file_line`).
  `run_intent` gives the Intent agent the goal, the stored intent, the
  project summary and the page, and takes back behaviours, draft checks and
  questions. Code keeps these rules: a correction is written into the intent
  before the model is called; a question without two different readings is
  dropped and at most 3 are kept, the ones that narrow the goal first; with
  `assume` the first reading is recorded as an assumption instead of asked; each draft check is validated
  by `workflow/criteria.py: _parse_check`, sent back once when invalid, then
  dropped and reported; after a correction only the checks the agent names
  are replaced or removed, and a check a replay confirmed cannot be removed.
  The assumptions are numbered after a correction too, and the ones named in
  `remove_assumptions` are taken out (#598). Their count goes on from that of
  the readings and of what the person said, so a number means one thing. It
  is a model's choice, so a line names each of them before the next approval
  (`reading.py: taken_out_line`). A choice between two readings, a person's
  answer and what code says of a check (a guessed address, "opens no page")
  have no number: no answer can take them out.
  The tamper guard (`controller/run.py`) covers `intent/` as well as
  `contracts/`.
- **Diagnoser** (`crew/diagnoser.py`). `fix_prompt(failures, brief)` writes
  the prompt a person pastes into a coding agent. Everything under "What is
  wrong" (the steps, each failed expectation with what the browser saw, the
  uncaught exceptions) is inserted by code from the `CheckResult`, word for
  word, and is the same text with or without a brief. `diagnose` runs the
  agent with `read_file` and `grep` (`crew/readtools.py`), both read-only, confined to the project
  and closed to `.contexer/`, `.git/`, dependencies, `.aws/`, `.ssh/` and files that hold
  credentials by name (`.env`, `*.env`, `.npmrc`, `.netrc`, `*.pem`, `*.key`, `id_rsa`...).
  `grep` resolves every file first, so a link or a junction cannot lead out of the project
  or into a closed folder. It searches for the literal text; a regular expression,
  when the model asks for one, runs in a separate process. One search has two seconds
  for the walk and the matching, then is stopped and says so. What the two return is
  sized for a conversation that is sent again at every step (#241): `read_file` gives a
  window of 100 lines from `start` (more when `lines` asks, 400 at most; up to 20 lines
  past a default window come with it) and ends with one line that says which lines these
  are of how many and the call for the next window; `grep` gives 20 matches (more when
  `limit` asks, 60 at most), each cut to 160 characters around the match, and when it
  cut says how many more there are (counted up to 1,000) and to narrow the pattern. The
  window is not under 100 lines: SWE-agent measured a 100-line viewer above whole files
  and a 30-line one below. A path that does not exist is said to be missing by both
  tools (#247, #244: `grep` used to answer "No match", which reads as "the file is there
  and does not say this"), with up to 10 names of the nearest folder that exists, the
  ones closest to what was asked first and a folder marked with a slash. A name the tools
  would refuse to open (a closed folder, a credentials file, a link out of the project)
  is never listed. `read_file` on a folder says it is one and lists it the same way. A
  literal search with no match whose pattern holds `|`, `\(`, `.*` or `[` adds that it
  was searched as literal text and that `regex` true asks for a regular expression. The
  Planner, the Reviewer and the Prover use the same two
  tools, so this holds for all four. Its task holds what code has (#250): each
  failure with up to three failed requests and three console errors, the attempt
  that broke a check which passed before the change, and the names of the checks
  that pass now (40 at most). Its
  `RepairBrief` is written in this order: `evidence` (file, line and a quote), `found`
  (`code`, `not_in_code`, `check` or `unknown`), then the likely cause (labelled a hypothesis),
  the files, the instruction and what must keep working. `validated_brief` keeps a
  quote only when `crew/proofs.py: quoted_in` finds it in the file it names, puts it on
  the line it found it on, and keeps five at most; it keeps a cause, an instruction and
  `keep_working` only when `found` is `code`, and a brief with neither is `unknown`
  whatever it says. In a repair prompt (`brief_section`) a cause comes with up to three
  of its quotes, marked as the files' text, and up to four lines of what the fix must
  not break; a brief that found no cause gives the files its `read_file` calls opened
  and no "Likely cause" or "Suggested change". With no brief the prompt is
  still complete.
  **The app runs the files it is judged on** (`graph/nodes.py: _start_app`, #341). A
  correct app failed three attempts on a dev server that had been running since before
  the first, and passed on a new one; a server that reads its files when it starts also
  passes a check the change broke. So whatever changes files under the app sets
  `RunningApp.files_changed`: a turn whose snapshot differs, or that changed what no
  snapshot holds (`_outside_changes`, that turn's list and not the run's), every way
  back to an earlier attempt (`_go_back`), files a review's command wrote and that were
  put back (`_back_to`), a secret file that was gone and was put back
  (`graph/kept_secrets.py: _put`), and an answer to a question, since the person may have
  changed anything meanwhile. A start that did not work sets it as well, whoever asked for it: a
  process that runs and answers nothing looks alive, and an attempt whose turn changed no
  file was judged on it. Only a restart that worked clears it. The next
  `_start_app`, before an attempt's replay or before the last look at the checks that
  failed before the run, then restarts what Contexer started, once, services first. A
  changed dependency file restarts with an install instead, not as well: it sets
  `RunningApp.needs_install`, which only an install that worked clears, so a failed one is
  made again by the next attempt that changed a file. A restart that fails at once (`quick`) is tried once more
  with everything stopped; one that ran out of time is not, since the second wait would be
  as long. That failure is the attempt's result, as for any app that does not start (a port
  that is taken ends the run: "Dev server" above; a service that outlived its command does
  not: "Services"), and the mark stays, so a service that came back does not hide that the app did not. An app
  that reads `.env` itself finds a new value there at a restart (#361); with `[app] pass_env` it
  keeps what Contexer read when it started. `Attempt.outside_changes` keeps what a turn changed outside the snapshots: a
  pass after a turn that changed `.env` or a package is a fix and not flaky
  (`_flaky_on_the_same_files`). A local database alone (`outside.py: is_database`) does not
  count as one, since the running app writes it by itself: the check is flaky, and the reason
  names the database, because a migration can be the fix. There is no
  restart when nothing changed, for an app at `--url`, or for a static site with no
  services that still is one. The first sign-in on a dev server gets `DEV_SERVER_TIMEOUT_SCALE`, as its
  checks do: that page is compiled then too. A flaky check stays flaky: no failure is a
  reason for this restart. The cost is one start of the app for each attempt that changed
  files.
  **Failing checks are replayed before a repair** (`graph/replays.py`). Twice on real apps a
  check failed on the dev server and not on the code: one of an earlier contract, on a 500,
  which passed after a coding turn that changed nothing (REL-20), and one of the goal, while
  the server stalled for 20.9 s, whose repair was a retry of every request (#353). So the
  `test` node replays once, before anything is scored and before any model reads a failure
  (`_replay_before_repair`): the earlier checks that failed, and the goal's own that failed
  with `server_trouble`. A check of the goal that failed with every request answered is not
  replayed: a repair is for it.
  One restart is decided for all of them. It is made when the app's server answered 5xx, did
  not answer or dropped a connection (`CheckResult.server_failed`), or when an earlier check
  failed and the server's log has an error since the checks began, although the app may be
  new for the attempt: the process may be what is broken. A server whose answers were only
  late (`network.py: answered_late`) is not restarted, since a new process is cold and as
  late, and neither is an app Contexer did not start. It is the restart that changed files
  get (`_restart`): tried once more when it failed at once, and an app that answers 502, 503
  or 504 after it is still starting and is waited for. After one that fails nothing is
  replayed on what is left (`_app_answers`), here or for a check that could not be checked:
  the evidence there was stands, and the next replay restarts first.
  Then each check is replayed alone, with no second try, and what the browser saw last takes
  the place of the old evidence in the attempt's result, its rows and what sums them up
  (`verifier.py: put_verdicts`). So the score, the signatures, Triage, the Diagnoser, the
  prompt and `result.json` hold that, with the server log from after the restart.
  `_later_failure` keeps the old failure as the result only when it got further, and a
  replay the app limited replaces nothing. A failure that is replaced is quoted beside the
  new one with what it had quoted itself (`CheckResult.takes_over`), and the log it has its
  trace in is kept, so a trace of the new failure is not shown: a list page answered 500
  while nothing was stored and showed one row too many afterwards, the coding agent was told
  only of the row, and the run succeeded with the crash in the code. Only a failure that was
  nothing but a stall (`only_stalled`) is dropped with its log, which is what #353 is about.
  A check that passes alone is not passed yet. Every check is replayed in order, for an
  earlier check always and for one of the goal when nothing else is left to repair (a turn is due
  anyway otherwise, and none is due for a check in doubt, section 9); only one that passes there too counts, as flaky, and says "failed twice, then passed after a restart of the app". Another check that fails
  in that replay is a failure of the attempt. When it had passed and a server that stalled is all that
  went wrong there (`only_stalled`, no 5xx at once), it is replayed once more alone and judged on that (#423):
  seen live, the server was slow in that replay too, and a coding turn of seven minutes rewrote how a page
  loads its data, which was right. A page the change makes hang fails again. It is not asked where a check after it
  stored something that nobody puts back: a late answer beside one row too many may be a wrong page.
  A pass counts when the check's data was put back before it (`_data_put_back`, by
  `gate/session.py: data_stays`): by `[app] reset`, by the check's own `data`, or because the
  app is a static site alone. Without that it counts when no other check stored anything since this
  one failed (`_others_stored`, by `CheckResult.wrote`): a stall of a right app that only reads cost a
  repair, and was said to have passed on data nobody had left. A list
  page that answers 500 while nothing is stored passes once a later check has stored a row,
  alone and with the others, and the crash is in the code. Such a check
  stays failed, says "passed when replayed on the data the other checks left", and goes to a
  repair with its 500 and its log.
  State `replayed` holds the checks this attempt replayed, the sentence for the prompt, the
  failures that such a replay ended with (`_failure_keys`: the signature with the requests
  and statuses in `server_trouble`, without the seconds, because a page says the same after
  a real 500 and after a stall), and the checks whose failure went away on data nobody put
  back, by a pass or by another failure, quoted or not, which a run that succeeds names in a
  caveat. So are those the runner itself refused (`passed_on_left_data`, #366). A check that
  passes after a turn that changed no file is `flaky` (`_flaky_on_the_same_files`), but not
  when nothing puts the data back and another check stored something since it failed: it is then
  put back as it had failed (`_that_count`), also when it passed only on a second try. It had failed too when
  a step did not find its target, which is how a page that crashed often looks (its verdict is `unverified`); not
  when the app stopped it or it met no app (`_failed_there`, `CheckResult.met_no_app`). A check the app stopped
  in this attempt is asked about once more when it was replayed after the others (`_replay_not_checked`): a 429
  in between hid the failure. The failure is that of the last attempt in which the check ran, as long as no turn since
  changed a file (`_same_files`, `_last_ran`): a 429 for the whole of an attempt hid a crash in the one before it (#573).
  A turn that changed a file ends that, whatever the file: it may be the repair, so the pass counts.
  What an undone attempt changed and no snapshot holds (`.env`, a package) ends it too: only its files were put back.
  A correction of the check by a person ends it for what the old one expected, and not for a crash: a server error that is
  no stall, or an exception of the page, in either replay (`CheckResult.broke`), is in the code still.
  When all that still fails after such a turn are checks of this kind, `score` ends the run as `needs_human`
  (`only_such_passes`) and names them and `[app] reset`: every round that was left was paid for with
  nothing to repair. A second coding model that was set has its turn first, when a round is left: the crash is
  in the code. The first turn does not end it, since the coding agent was not told yet what
  failed. And a run that succeeds in attempt 2 or later
  says in a caveat that its checks began with what earlier attempts stored
  (`began_on_left_data`); it decides nothing, because the repair may well be right.
  A check a person corrects or removes leaves that list (`_left_as_corrected`). A check
  is replayed once in an attempt, and not at all when it fails as it did on the replay in the
  attempt before: an app that really answers 500 pays for one restart and one replay for the
  same failure, and again when its path holds a new id. Each replay
  writes in a folder of its own, `attempt-N/replay-K/`, so the screenshot of a failure that
  stands is not written over.
  **A cause that is not in the code** (`graph/replays.py: _replay_without_a_cause`). One
  real diagnosis read the route, the query and the page, found nothing wrong, and was
  right: the dev server had answered 500. The run printed that as a likely cause and
  paid for a coding turn that changed no file. On `not_in_code` the `diagnose` node
  replays the failing checks that were not replayed yet, by the same function and the same
  rules. The app is restarted first only when it is older than the attempt
  (`RunContext.app_is_new`) or does not run: one that was started for it and answered every
  request would show the same again. When a check passes, or fails for another reason, the
  node sets `score_again` and leads back to `score`: the attempt is scored on what stands,
  and Triage and the Diagnoser read the failure there is now. `score` starts that second
  time from what stood before the first (`before_score`), so no repair is counted twice.
  When nothing changed, the repair prompt holds the evidence and the sentence, without a
  cause. The brief only asks for the replay, not after a revert, and what the checks do
  decides.
  **A check no page can pass** (`found: check`, #250). On a live run the checks could
  not pass (a count of a text also counted a button whose label contains it), and the
  Diagnoser, with no way to say so, named a cause in the code twice; the coding agent
  obeyed and made the code worse. With `check` it writes in `cause` which expectation
  no page can meet and why; `validated_brief` keeps that reason (800 characters at
  most), drops any instruction, and makes it `unknown` when there is no reason. It has
  three effects and no other. The person is told: a line in the run when it is said,
  and "The Diagnoser says the check may be wrong: ..." in the reason of a run that does
  not pass (400 characters at most, masked, and called a model's reading), which the
  summary, the report and the pull request show. The coding agent gets it as a note
  that says the check is not its to change. And the repairs end after one more failure
  with the same signatures (above). It never passes a run and never drops a check: the
  check is replayed as before and decides, and a repair that makes it pass still
  passes (`tests/test_same_failure_again.py`).
  The task also holds what code read from the checks themselves (`crew/checkfacts.py`,
  #250): up to three other checks of the contract that begin with the same steps as a
  failing one (14 lines of each, 200 characters a line), a sentence where the steps of
  two checks contradict, and the failures a rule set aside ("Set aside by a rule"),
  which it is not asked to explain. The goal is in the task as before.
  In a run, each lead is kept in the state (`leads`), and the next
  diagnosis is shown every earlier lead with the files the attempt after it changed
  and the checks that then passed, broke or kept failing (`graph/facts.py: _tried`);
  the prompt tells the Diagnoser to say when its lead repeats one of them. Nothing in
  code compares the leads. A fresh coding session gets the latest three of them in its
  repair prompt, each cause and instruction cut to 220 characters
  (`tried_for_fresh_session`); a continued session remembers them and is not told.
- **Planner** (`crew/planner.py`). Runs once before the first coding turn,
  in the `plan` node, with the Diagnoser's two tools and nothing else. It
  is given the goal, the approved checks as `format_contract` prints them,
  the goals of earlier contracts, and the project summary with a map of
  the repository after it (both marked untrusted). The map
  (`workflow/repomap.py: repository_map`) is built by code, with no model:
  the files git tracks or would add (the folder itself when it is no
  repository), without lock files, build output, binaries, files that
  hold secrets and `.contexer/`; ranked by the words of the goal and the
  checks that a path or a file's text holds (a word half of the opened
  files hold counts for nothing), by being an entry point, by a commit
  among the last ten, and a little by size; the first twelve with their
  length and top-level names, then paths, then the folders of what did
  not fit, in 4,000 characters at most (about 1,000 tokens). At most 300
  files are opened, for two seconds. A path is cut to one line, so a file
  named like an instruction stays a line of data inside the block. Once
  its calls have carried `PLANNER_HAND_IN_TOKENS` (50,000) its next call
  offers only `submit`, as at its step cap (`AgentSpec.hand_in_at_tokens`,
  the Prover's mark). It returns a `TaskBrief`: files to change, files to read
  first, what is already there to reuse, the order of work, the edge cases
  the checks imply, and what must not change. `validated_task_brief`
  passes both file lists through `readtools.py: existing_files`, the same
  check the `RepairBrief` gets: a path that is absolute, leaves the
  project, is not a file that exists, is under `.contexer/` or another
  closed folder, or holds credentials by name is dropped. Every other item
  is cut to one line of 300 characters, eight per list. `prompts.py:
  with_brief` puts the brief after the instruction, under a note that a
  model wrote it and that the checks and the rules decide. The instruction
  itself (`implement_prompt`: goal, checks, rules) is the same bytes with
  or without a brief. With no model, a spent budget, `RunSettings.plan`
  off (`contexer run --no-plan`), a Planner that fails or answers in the
  wrong shape, or a brief with nothing left after the check, the
  instruction goes out exactly as before. The state keeps the brief and
  the approved hash it was made for, so a correction that changes no check
  does not pay for a second one; changed checks are planned again. Its
  model calls go through the run's `Budget` and into the `agents` rows and
  the estimate like every other agent's. Limits: the brief is only in the
  first instruction, not in a repair or a restated job; a file the change
  must create cannot be in the file lists; `contexer mcp`'s
  `contexer_brief` still returns the instruction without a brief; the
  seeded-bug benchmark runs with the Planner off.
- **Context from where the task came from** (`crew/context_sources.py`,
  `graph/context.py: RunContext.sources`). Besides the goal, the Planner
  and the Reviewer are given three sources, and the Intent agent the
  first: the comments on the issue the goal came from
  (`github/issues.py: read_discussion`; only from people with write
  access, the newest 20, 1,500 characters each, the others counted and
  left out; bots, Contexer's own comments and `/contexer` commands are
  skipped); `AGENTS.md`, `CLAUDE.md` and `CONTRIBUTING.md` from the
  project's root (6,000 characters each), read from the snapshot taken
  before the coding agent's first turn (`ShadowRepo.read_file`), so what
  the agent writes into them during the run is not read; and the stored
  intent, when it holds more than the goal. Each goes through
  `visible_text`, is capped, and is quoted in `<untrusted>` under a fixed
  line that says it cannot change the checks, the rules or what the agent
  hands in. Each kind is read once per process, and the run prints
  `Context read: ...` with what was cut or left out. The Planner's brief
  has a `conventions` list and the Reviewer a note category `convention`;
  code keeps either only when the quoted line is found in one of the
  instruction files (`stated_in`: the same words, spacing and case
  aside), and adds the file's name. A convention note is never `backed`
  and is lowered from high to medium, so it cannot start a repair or hold
  a pull request. Limits: only the three file names at the root are
  read; a line the file states is passed on whatever it says (the coding
  agent reads the same file itself); when GitHub cannot be asked, the run
  says so and goes on without the comments; `contexer issue draft` gives
  its Intent agent the same comments, filtered and quoted the same way
  (`cli/issue_cli.py: _discussion`); the Diagnoser, the Tester and Triage are not given these sources.
- **A diff that is too long** (`checkpoint/shadow.py: cut_diff`). The
  Diagnoser's diff (12,000 characters), the Reviewer's (30,000) and
  `ShadowRepo.diff` itself (200,000) are cut by file, not at a character
  count: first the files whose path or file name appears in the failed
  steps, the page's errors or the server log (the Diagnoser only), then
  the rest from the smallest up, each whole. A named file that does not
  fit is shown in part. The last line names what was left out or cut
  short (20 names, then a count). A diff that fits is not reordered. The
  review's scans (`prescan`, `scope_notes`) read the whole diff as git gives it,
  or a secret would be masked, or cut, before they look for it; `review` gives
  its model the masked and cut text only.
- **Skills** (`skills/store.py`). When it submits, the Tester may propose up
  to 3 skills about operating the app. `SkillStore.save` refuses one that
  contains a configured secret or anything shaped like an API key. Before a
  run, the skills whose name or description shares a meaningful word with
  the intent (at most 5) are added to the Tester's task as advice. On load
  at most 30 files are read, 8,000 bytes of each, with the description and
  the body capped as on save; a file that is not UTF-8 is read with the
  bytes that do not decode replaced. During `contexer run` the tamper guard
  puts back a skill file that was changed, added or deleted.
- **One run of `contexer test`.** Intent agent (questions asked once when a
  person is at the terminal and `--yes` is not given), Tester, replay,
  then for confirmed bugs the Diagnoser and `fix-prompt.md`. The intent and
  the confirmed checks are saved in `.contexer/intent/`. `--again` replays
  the saved confirmed checks with no model: if any fails it prints which,
  rebuilds the prompt from the facts and stops without building a model; if
  all pass it goes on to explore. `--correct "..."` records a correction
  through the Intent agent and tests again. `--copy` puts the prompt on the
  clipboard.
- **Ctrl+C.** asyncio cancels Playwright's own tasks with ours, and a close
  then waits for an answer that never comes. `BrowserSession.close` bounds
  the wait (5 s, 1 s when interrupted) and leaves the close behind; the
  driver exits with the event loop and takes Chromium with it. The app's
  server is stopped by `open_app`.

### Guardrails

The rule is to assume the model is compromised: a page, a file or a saved
skill can carry text written to steer it. Each guardrail is a property of
the code and has a test in which a scripted model does what an attacker
wants (`tests/test_guardrails.py`). The plan is in
[agentic/hardening.md](agentic/hardening.md).

| A steered agent tries to | What stops it |
| --- | --- |
| Report a bug that is not there | `browser/freeze.py`: a finding that does not reproduce on replay is never shown. `crew/challenger.py`: a second look at each confirmed bug can set it aside as the tester's doing (the steps skipped a condition the intent states, or the app said why it refused); it can only remove, needs a reason, and what it removes is listed with that reason |
| Spend without limit | `crew/budget.py`: one `Budget` per run, shared by every agent, checked before each model call (`[limits] tokens`, `--max-tokens`, default 1,500,000). At most 25 tool calls run from one reply, and the same call four times in a row is refused |
| A replayed check leaves the app | `verification/runner.py`: a `goto` to another site is refused, and so is an address with a backslash, a control character, a user name of its own or `${NAME}` in it (a browser and Python do not read every address alike). A check stops at the first step after the page has left the app's origin; the `[auth]` sign-in may pass through another site. `[auth]` cannot name a repository token, a model key or a tracing key |
| Leave the app and act elsewhere | `browser/tools.py`: `goto` to another origin is refused; an action that leaves the origin is undone, not recorded, and marks the recording unreliable; pop-ups are closed |
| Work on the app's live server without a word | `appserver/liveserver.py`, `fallbacks.py`: an address outside this computer that stands in for a variable that is not set (`process.env.API_URL \|\| "https://..."`), or that an environment file sets for a variable the project's own code names. `init` and `doctor` name the variable, the host and the file; `run`, `verify`, `replay`, `test` and `contract draft` ask before the app starts (`cli/live_server.py`), and with nobody there it is a caveat of the result (#406). Read from text: a fallback through another name, a Worker's binding and a Firebase id are not seen |
| Click and type on a live site | `cli/live_site.py`: `test`, `verify GOAL`, `contract draft`, `run GOAL` with no crew model, `run --yes` and a replay of a contract that is not approved as it is now need `--allow-remote` for a `--url` that is not this machine or a private network (`docs/usage.md` lists what counts). A replay of approved contracts there goes on and says that its steps are real. The Checker's one check is replayed on the address the run was given, with no further question |
| Change the project | No agent has a write tool (the table below, enforced by a test); a full run leaves every file outside `.contexer/` unchanged |
| Read secrets or Contexer's files | `read_file` and `grep` refuse paths outside the project, `.contexer/`, `.git/`, dependencies and `.env` files; the secrets the masker knows (see Masking above: the `[auth]` password, the known key variables, key and token shapes) are masked in the task, in tool results and in transcripts |
| Steer the coding agent through the fix prompt | `validated_brief`: files must exist inside the project, the cause and instruction are capped, and the prompt tells the coding agent what a model-written section may not ask for |
| Plant instructions for later runs | Skills are capped (160 and 800 characters, 30 in the store) and `--no-skills` ignores them; the Intent agent cannot change the goal, writes at most 25 behaviours, and what it adds or rewrites is printed |
| Redefine "done" or the command Contexer runs | The tamper guard covers `contracts/`, `intent/`, `contexer.toml` and the fixture files its `[checks.routes]` names, after every turn and once more in `finalize`, after the app's own code ran; a change found either time ends the run `tampered`, with no hand-over (after a turn that was a repair of the looks alone, that turn is undone whole instead). Every replay reads `contexer.toml` from the bytes the guard keeps (`graph/context.py: RunContext.config`), so the app's code cannot rewrite what a replay uses (`[checks] network_errors`, `[app] reset`, `[auth]`) between two checks. A resumed run compares those files with the hashes in its checkpoint and in the run's record outside the project (`~/.contexer/runs/`), and refuses to continue if one changed while it was stopped |
| Declare the work done | `graph/routing.py: settle`: a run ends `succeeded` only when the gate's decision, computed again from the replayed checks, is `pass`. Triage's moves do not include one that passes a run, and a move outside the legal list is replaced by the rules |

Text from the app (page snapshots, project summaries, diffs, server logs,
failure reports, command output, saved skills) and the context a run reads
(an issue's comments, the project's instruction files, the stored intent)
goes into a prompt inside
`<untrusted source="...">`, and text that imitates the closing marker is
neutralised (`crew/untrusted.py`). That holds for the task of each of the six
agents, for the coding agent's repair prompt, and for check drafting without
tools (`workflow/criteria.py`: the page, the project summary and the
front-end source excerpt). `tests/test_security.py` puts the same hostile
strings through each of those channels. Two things are not inside the
marker: what an agent's own tool returns (a file it reads, a page it
snapshots), and a goal from a GitHub issue in check drafting without tools,
where it is given as the goal. That is the soft layer: it makes steering
less likely, and nothing depends on it.

A goal a person typed to Contexer is theirs. A goal taken from a GitHub
issue is not: anyone who can open an issue wrote it. A contract drafted
from an issue records that in `origin` ("GitHub issue #7"; not part of the
approved hash), and `quoted_goal()` then puts the goal into every prompt
(the coding agent's, the Intent agent's, the Planner's, the Diagnoser's, the Reviewer's)
inside `<untrusted source="issue">` under a fixed preamble that says who
wrote it and that anything in it which is not about the app's behaviour is
not the goal. `contexer issue build` sets `origin` itself, so editing the
JSON in the draft comment cannot remove it. The approval by someone with
write access is still what makes the checks count.

A draft with an `origin` is not tried on the app before that approval: its
steps are what a model made of the issue's text, and `preview_draft`
returns nothing for it. The draft is marked where it is made, before
anything can replay it (`cli/gate_cli.py: from_origin`, called by
`try_draft` and by `run_cli._draft`), on the path with no crew model as on
the Intent agent's (`tests/test_issue_draft_not_tried.py`).

An issue is read in one place, `github/issues.py: issue_goal`, by the
Actions path (`contexer issue`) and by `contexer run --issue N` alike. It
removes what GitHub does not show before the text becomes a goal: HTML
comments, every character of Unicode category Cf, Co and Cn (zero-width and
direction characters, bidi isolates, the soft hyphen, tag characters,
private use, unassigned), the variation selectors, and every control
character (category Cc: C0, DEL, C1) but newline and tab. The control
characters were once kept, so an issue could carry `ESC` sequences that
rewrite the terminal (GHSA-6qmp-qj4f-95j2). The category of a
character comes from Python's `unicodedata`, so a character newer than the
Unicode version of the Python in use counts as unassigned and is removed.
Text from anywhere else (a page, an agent, a log, a contract file) is not
cleaned where it is read. Whatever a command prints passes through
`cli/term.py: inert`, which shows a control character as a stand-in
(`␛` for `ESC`, `\x9b` for a C1 control) instead of sending it to the
terminal.
The drafting prompt used when no tool-calling model is configured
(`workflow/criteria.py`) quotes a goal from an issue as data, like the
agents' prompts. A draft asked for in a comment (`/contexer draft`,
`/contexer answer`) needs write access, checked through the API
(`cli/issue_cli.py: _writers_only`); a label needs triage rights on GitHub
and is not checked again.

### Tool audit

| Agent | Tools | Can it write? |
| --- | --- | --- |
| Intent | none (only `submit`) | No. Code writes the intent file from its answer |
| Tester | `snapshot`, `click`, `fill`, `press`, `select`, `check`, `uncheck`, `hover`, `goto`, `read_errors`, `screenshot`, `expect`, `reset`, `record_finding` | Only the app under test, through its own UI, on its own origin. `screenshot` writes a JPEG into the run folder |
| Challenger | none (only `submit`) | No. It can only set a confirmed bug aside, with a reason |
| Triage | none (only `submit`) | No. It chooses one of the moves code lists as legal; no move ends a run as succeeded |
| Diagnoser | `read_file`, `grep` (`crew/readtools.py`) | No. Both are read-only and confined. A read is a window of 100 lines (400 at most), a search 20 matches (60 at most); each says how to get more. A path that is not there is answered with up to 10 names of the nearest folder, none of them one the tools would refuse to open |
| Designer | none | No. It is given words from the pages and hands in values. Code checks each colour, font and size (`look/directions.py: problems_of`); its name for a look and its sentence are shown to the person only and never reach the coding agent |
| Planner | `read_file`, `grep` | No. The Diagnoser's two tools. Code adds its brief after the first instruction. The repository map in its task is built by code before it starts and is no tool |
| Reviewer | `read_file`, `grep`, `list_changed_files` | No. All three are read-only and confined. The project's `test`, `lint` and `typecheck` scripts are run by code before the agent starts, not by the agent; files they write are put back |
| Prover | `read_file`, `grep` | No. It hands in the text of a test; code writes it to a new test file, runs it with the project's `test` script and removes it. The file stays only when it failed before a repair and passes after it |
| Checker | `read_file`, `grep` | No. It hands in one check in the check language; code refuses one that names an element, a page, a text or starting data the approved checks do not, or that sends a request, uploads a file or types a `${NAME}` value, and a browser replays what is left once. The check is never written to a contract |
| Referee | none (only `submit`) | No. It can only set aside a test that failed; with no answer from it, every test is set aside |

Only the external coding agent edits the project. A new tool for an agent
has to be added to this table and to `test_each_agent_has_exactly_the_tools_in_the_audit_table`.

### Choosing the drafting model (`llm/factory.py`)

1. `[compiler] provider` / `model` in `contexer.toml`.
2. `CONTEXER_LLM_PROVIDER` (what `contexer setup` saved).
3. The first of `anthropic`, `openai`, `openrouter` with a key, then any other
   keyed catalog provider with a default model, whose configuration is valid.

The model for a provider: an explicit argument, then `CONTEXER_LLM_MODEL` only
if that provider is the one named in `CONTEXER_LLM_PROVIDER` (the "paired"
rule: a provider never inherits another's model or base URL), then the
provider's own variable (`OPENROUTER_MODEL`, `OPENAI_MODEL`,
`ANTHROPIC_MODEL`), then the catalog default.

### Discovery (`llm/discovery.py`)

- `list_models`: `GET {base}/models`, newest first; free when both prices are
  zero or the id ends in `:free`; tool support from `supported_parameters`.
- `check_key`: OpenRouter's model list is public, so its key is checked with
  `GET /key`; other providers by listing models. 401/403 means "rejected the
  key", never echoing it.
- `try_model`: one tiny request ("Reply with the single word: ok"); `contexer
  setup` saves nothing unless it answers.
- `openrouter_free_quota`: `GET /key` → `free_model_daily_requests`
  (`used`, `limit`, `remaining`). `contexer run` stops when none are left and
  asks when fewer than 25 (`LOW_FREE_REQUESTS`) remain; `doctor` shows it.

### User settings (`config/user.py`)

- `~/.contexer/` (or `CONTEXER_HOME`): `config.toml` (`[model]` provider,
  model, base URL; `[agent]` name, model) and `credentials.toml` (`[keys]`,
  created with mode 0600 on POSIX, its folder with 0700 when Contexer creates
  it, whichever file is saved first (`home_dir`); on Windows the mode bits do nothing and the folder's access rules apply).
  `runs/<project hash>/<run id>.json` is each run's record: while it is unfinished, of what a person approved and of the
  files that define done, which a resume checks the run folder against (`contract/runrecord.py`, §9 Resuming),
  and of the commit it began on, the paths git ignored then and what its first snapshot left out. That part stays when
  the run has finished, for `contexer restore`, until `runs prune`.
  `unproven/<project hash>/<contract id>.json` marks an approved contract that has never passed (`contract/unproven.py`).
- Both files are read with a byte-order mark allowed (Windows PowerShell 5.1
  writes one). A file that cannot be read gives no settings and every command
  still starts. `save_credential` writes `credentials.toml` whole from what it
  read, so it refuses a file it could not read (`UserConfigError`): `contexer
  setup` says which file and why before it asks for a key, and `setup --show`
  says it too.
- Precedence: exported variables, then the project's `.env`, then what
  `contexer setup` saved, then `contexer.toml` for the settings it covers.
  `apply_user_settings` fills only unset variables and records what it set,
  so a project's `.env` loaded later (`--dir` elsewhere) can replace exactly
  those values.
- `contexer setup` flow: provider → key (hidden input, or reuse an existing
  one) → `check_key` → model from the provider's list (OpenRouter suggests
  free models with tools; Azure lists the resource's deployments, because
  its `/models` is every model Azure sells) → `try_model`, and at the prompt
  a model that does not answer is asked for again → coding agent (the provider's native
  agent if installed, else OpenCode) → save → check Chromium and offer to
  install it.

## 13. Evidence

`evidence/rundir.py`: run ids are `%Y%m%d-%H%M%S-<4 hex>`; everything for a
run is in `.contexer/runs/<run-id>/`:

```text
report.html            self-contained report (inline CSS, screenshots as data URIs)
result.json            the RunResult, without the page's HTML, text and base64 screenshot
run.json               contexer run only: the whole RunOutcome (attempts, agent turns, diff, cost)
server.log             the dev server's output
service-<name>.log     what each [[app.services]] process printed, masked the same way
checks/<contract>/     per-check screenshots (and traces when kept)
attempt-<n>/           contexer run: the same, per attempt (plus run-result.json, and prompt.md:
                       what the coding agent was sent, secrets masked; it can quote the app's pages)
checkpoint.sqlite      contexer run: the state after every node; what --resume reads
turn.json              contexer run: the coding turn under way (attempt, adapter, the agent's session id),
                       written when the agent says its session and removed when the turn ends; left by a
                       stop or a kill, and then a resume reads it once and removes it
stopped.ref            contexer run: the snapshot of the unfinished work of a run stopped in order;
                       a resume reads it once and removes it
asking.json            contexer run: only while the project holds the code as it was found, the attempt whose
                       files belong there; left by a kill, or for a file a program had open, and removed by a resume, by `contexer restore`, or by
                       the next run when the files are no longer as the kill left them
agents/<name>.jsonl    one transcript per Contexer agent (crew/), secrets masked
trace.jsonl            every run event, model call and tool call in order; no prompts or page content,
                       but one line of each thing the coding agent said (secrets masked)
replay/                contexer test: a screenshot per replayed finding
screens/               contexer test: screenshots the Tester took
draft-contract.json    contexer test: the confirmed checks, not approved
fix-prompt.md          contexer test: the prompt to paste into a coding agent, when a bug was confirmed
unconfirmed.json       contexer test: findings that did not reproduce, with the reason
sign-in.jpg            when sign-in failed
observation_*.png      the page as observed before drafting
```

`report.html` (`evidence/report.py`): a header with the verdict and counts
(verified, refuted, unverified, advisory), app, start, duration, mode and run
id; up to 30 reasons; for `contexer run` the attempts table; a card per
contract, failures first, with each check's mark, `proven` or `LLM-judged`
tag, steps, expected vs actual, up to 5 exceptions, what the page offered
instead, the screenshot and the trace path; the loaded page; and the last 80
server-log lines.

## 14. GitHub

### Commit status and job summary (`github/status.py`)

`contexer replay --github` posts `contexer/acceptance` on the commit (the pull
request's head SHA from `GITHUB_EVENT_PATH`, else `GITHUB_SHA`, else `git
rev-parse HEAD`): `pass`→`success`, `fail` and `needs_action`→`failure`
(statuses have no neutral, and a required check must not pass quietly),
`error`→`error`, with a description of at most 140 characters and a link to
the workflow run. In Actions it also writes a per-check markdown table to
`$GITHUB_STEP_SUMMARY`.

The gate action does not use `--github`: the token would be in the environment
of the process that starts the app. It posts with `status/post.py` after the
replay (§17, §19). Only outcome `pass` of a step or job the runner reports as
`success` becomes `success`; an empty or unknown outcome, a crash, a
cancelled or a skipped replay is posted as `error`. In a workflow with one job
that holds from the action's first step on: when an earlier step of the job
fails, the action never starts and nothing is posted. Server errors, 429 and
connection errors are tried three times. When GitHub refuses the
status (a pull request from a fork has a read-only token) a pass is a warning
and anything else also fails the step.

`replay --github` and `verify --github` keep the token in the process that
starts the app. They are for a machine or a project you trust; in a workflow
of your own, leave the flag out and post with the status action.

### REST client and token (`github/api.py`)

`GitHubClient` (httpx, API version 2022-11-28): issues, issue comments (paged,
100 per page), comment edits, collaborator permission, and pull requests. The
token comes from `CONTEXER_GITHUB_TOKEN`, `GITHUB_TOKEN`, `GH_TOKEN`, then
`gh auth token`. In Actions the job's own token is the one to use: a push or
a pull request made with it starts no workflow. A personal or app token
makes Contexer's push and pull request start the repository's workflows,
which run the agent's unreviewed change with its secrets (§17). The
repository comes from `GITHUB_REPOSITORY`, else the `origin` remote URL.

A repository that was renamed or moved answers on its old name with a
redirect (301 to a GET, 307 to anything else, to `/repositories/<id>`), and
git follows it on a push while the remote keeps the old name. `_request`
follows a redirect itself, at most three in a row, and only when it stays on
the scheme, host and port of the API: the token is in every request, so a
redirect to anywhere else is refused with a `GitHubError` and nothing is
sent there. A request that is not a GET is sent again only on 307 and 308,
which keep the method and the body. `resolve()` asks `GET /repos/{repo}`
once and takes the `full_name` it gives when that is a well-formed name;
`renamed_from` then holds the old one. So the issue flow's reads and
comments, `can_push()` and the pull request all work on the old name.

### Pull-request hand-off (`github/handoff.py`)

`plan_handoff(project)`, before anything is spent: a git repository with a
commit, on a branch (not detached), with no uncommitted changes to tracked
files; the remote (`origin`, else the first) and its GitHub repository.
The remote is asked once, with `git ls-remote`, whether it has the base
branch (the branch checked out). If it answers and does not, the run is
refused with the command that puts it there (`git push -u <remote>
<base>`): a pull request cannot target a branch only one machine has. A
remote that does not answer (no network, no access) stops nothing and is
said as a warning (`HandoffPlan.warnings`), and so are commits on the base
that the remote does not have, which the pull request would show beside
the run's own commit; the files they add that git is told to ignore, or that
hold secrets by their name, are named there (`_not_meant_to_go`), and before a
resumed run those that git did not have when it began. A base that is behind
the remote is not mentioned.

`hand_off(plan, outcome, contract, issue)` after the run, unless it was
tampered or cancelled, and only when files changed:

1. Branch `contexer/<contract-id>` (`-2`, `-3` if taken locally or on the
   remote), switched to with the working changes.
2. `git add --all -- <changed files> <contract file>`: exactly the files the
   run changed (from the shadow diff) plus the approved contract, unless the
   project's `.gitignore` ignores it. Monorepo projects use paths from the
   repository root. The user's other untracked files stay out. A changed
   file that was untracked before any agent ran (`HandoffPlan.untracked`,
   listed by `plan_handoff` with `git ls-files --others --exclude-standard`)
   is the person's own work, and `git add` takes all of it: `own_work` names
   it, `run` asks once at a terminal, and without a yes (`--yes`, `--json`,
   no terminal, the issue flow) the commit stays on the local branch and is
   not pushed (#305). What is compared is everything the push would add, the
   agent's own commits included (`_persons_own`), and a yes covers only the
   files the question named. `make_patch` refuses such a file, also one the
   agent committed. For a resumed run the list is that of now and that of
   the run's record: git can have the file by then. A file the agent
   created during the run is not in that list and is committed; one that
   an earlier turn of a resumed run made is in it, and is known as the
   run's by `RunOutcome.created_files` (what the first snapshot did not
   hold, `ShadowRepo.created_paths`). A file that holds secrets by name is
   in no snapshot, so it is not in the commit; one the agent staged itself is
   taken out of the index and named (`_unstage_secret_files`), and one it
   committed itself stops the push (`crew/reviewer.py: prescan`). What git
   ignored before any agent ran is treated the same way, by its path and
   whatever an ignore file says by now (`HandoffPlan.ignored`, listed by
   `checkpoint/ignored.py` with `git ls-files --others --ignored --directory`:
   files, and a folder that git ignores whole and has no file of), and so is
   what another repository inside the project holds. It is taken out of the index and
   named, and the pull request is a draft; a commit that holds such a file stays
   on the local branch.
   `make_patch` leaves them out too and `issue publish` names them
   (`Handover.withheld`). A file the starting commit has is never one of them,
   nor is a file the run made outside those folders. A resumed run is planned
   after an agent was at work, so there the list and the starting commit come
   from the run's record: what was committed since the run began is read as
   well, also what the person committed while it was stopped. What was pulled
   in is not: when the commit the remote says its base branch is at lies
   between that starting commit and the checkout's, the reading starts there
   (`_is_published`; the remote is asked, never `refs/remotes/`).
   The untracked files that remain and that the commit is beside or names
   (`left_behind.py`: the folder of a committed file, a quoted path or a
   Python import on an added line) are named in the note and in the pull
   request, which says the checks ran in the working folder. The checks are
   not replayed on a clean checkout of the commit. So are the files
   `contexer.toml` names for the checks that are in the project and not in
   git (`left_behind.py: config_files`, read by `_checks_need`: the fixture
   of each `[checks.routes]` line and the file an `upload` step of `[auth]`
   sets; an ignored file is not named, and a file that cannot be parsed
   names nothing): "The checks need <path>, which is not in git" (#310).
   A changed
   file the repository ignores (`check-ignore`, the whole repository's
   rules) is left out and named in the note; when it ignores all of them,
   the hand-off stops before the branch is made. When `git add` fails, the
   index is reset, the checkout goes back to the base branch and the new
   branch is deleted (`_back_to_base`).
3. Commit with the goal as subject (cut at a word boundary, 72 characters) and
   the proof in the body, as one line. It says "all N checks" only when every
   check was proven; otherwise the count out of the total and what stands
   beside it ("6 of 9 checks ...; 3 earlier checks were already failing
   before this change and are not proven: ..."), from
   `GateDecision.proven_count` and `not_proven`, which the pull request, the
   issue comment, the commit status and the report use too. A fallback
   identity `Contexer
   <contexer@users.noreply.github.com>` only when git has none. A failing
   pre-commit hook leaves the changes staged and says so.
4. Before the push, the commits are read back (`git diff-tree --raw`) and
   given to `patch_problems`, the rules the issue workflow's publish job
   applies to a patch: a path under `.github/`, a contract other than the
   approved one, a symbolic link or a submodule is committed and not pushed,
   and the note says why, each kind by its own reason (`_why_refused`), as for
   a secret the scan finds. What is read is
   everything the push adds to the commit the checkout was on when
   `plan_handoff` ran, before the agent's first turn (`HandoffPlan.start`),
   not what is staged against `HEAD`: the agent has a shell and can commit, and
   a hook of the repository's can stage more, or commit, after everything was
   looked at. So it is read after the commit, from the commits themselves
   (`_own_commits`), one by one, and a file that one commit adds and the next
   removes is read too. The note gives every reason not to push at once, and
   one way on (`_without_it`): `git reset --soft` to the starting commit, take
   out what is named, and commit again. Another commit on top would send it. They are read as the repository stores them
   (`procutil.py: AS_STORED`), which is what a push sends. The note says how
   many commits the agent made. `runs_in_ci.py`
   names the changed files CI runs (dependency manifests, lockfiles, the
   package scripts and dependencies a `package.json` adds or changes,
   install settings, build files, test configuration that runs as code,
   local actions, other CI files): they are in the note and near the top of
   the description. Then the commit that was read is pushed, by its id, and the
   branch is set to follow the one on the remote
   (`GIT_TERMINAL_PROMPT=0`); in Actions the token is passed as an
   `http.<server>/.extraheader`, so nothing is stored in `.git/config`.
   That push, and every `ls-remote` that carries the token (`_to_remote`),
   reads no git settings but the repository's: no `~/.gitconfig`, no system
   file, a fresh empty `HOME`, no credential helper, https only
   (`protocol.allow=never`), the proxy of the environment and none a setting
   names, and certificates checked (GHSA-xxrm-f8cp-6hrj); the checkout is
   named as `safe.directory` on the command line, since the global settings
   where `actions/checkout` marks it safe are not read. The header is added
   only when the remote is on `GITHUB_SERVER_URL`. In Actions, a remote
   elsewhere (ssh with a deploy key, a folder) is reached with the settings
   and credentials of the job, and that call has no repository token in its
   environment or on its command line.
   A run that did not succeed and in which none of the goal's own checks
   passed (`nothing_passed`) is not pushed either, unless
   `unproven_allowed` (#310): `run` passes the answer of a person at a
   terminal (asked once, default no) or `--draft-anyway`, and with `--yes`,
   `--json` or no terminal the commit stays on the local branch with "Not
   pushed: none of this goal's N checks passed" and the `git push -u`
   command (in `Handoff.remote_fix`, from checked names). The issue flow
   passes yes: its draft is what the issue is told about, and
   `publish_patch` pushes as before. The count is `own_checks`: the rows of
   the target contract in the final result, which is the replay of the
   attempt that was kept; only `verified` by a check that ran counts, so
   "could not be checked" and a model's opinion do not, nor do the checks
   of earlier contracts. With no rows, none of the contract's checks passed.
5. Open the pull request: ready for review when the run succeeded, a draft
   otherwise (its title then starts with the count, `[2 of 3 checks
   failing] <goal>`, inside the same 100 characters, or `[not done]` when
   the goal's own checks all passed; `_pull_title`. The commit's subject
   stays the goal), and also a draft when the run succeeded but the review holds
   a high-severity note of any kind (from the scan or from the model), or an earlier run left a check to a person that
   still fails (`left_open_checks`); where drafts are not supported, a normal one titled
   `[Draft] ...`; an existing one for the branch is reused. Without a token,
   the result is the compare link. The request and the compare link use the
   name the repository has now (`GitHubClient.resolve`); when the remote has
   an old name the note says so, with the `git remote set-url` command
   (`_renamed`: written by Contexer from checked names, so `_plain` is not
   applied to it). When the pull request is not opened (no token, or GitHub
   refuses), its title and description are written to `pull-request.md` in
   the run folder (`_keep_text`) and the note names the file. The note says
   "Opened as a draft: ..." only when a pull request was opened; otherwise
   "Open it as a draft: ...".

The description (`pull_request_body`): the outcome, the goal, the checklist
with each verdict and evidence, the regression replay count, the agent,
attempts, repair rounds, cost and duration, the contract and its approval
hash, where the evidence is (the workflow run's artifact in Actions), and
`Closes #N` for issue runs. You are left on the new branch. An outcome read
back from `run.json` has no final result (the file leaves it out), so the
description takes it from `result.json` in the run folder (`_final`); when
that is missing, a run that ended as succeeded is headed "its result file is
missing", never "Not done yet" and never "proven". `publish_patch` reads no
such file: the run folder it is told of is another job's word. For a run
that did not succeed the description opens with one sentence
(`_not_done_lines`): "Not done yet:", how many of the goal's own checks did
not pass, and "(attempt K of N kept)" when the run had several attempts;
the run's reason follows in a folded `<details>` section. When no check
can be counted, the reason is that sentence.

Text that comes from an issue, the app, a model or git is made inert before
it is written. `_plain` puts a zero-width space where a mention, `#12`,
`GH-12`, a URL, a link, an image, a tag or a code fence would form; it is
used for the title, the commit message, `Handoff.note` and `HandoffError`.
`_inert` (the body) also writes `&`, `<` and `[` as character references.
`_code` is for code spans, and `_md` shortens a table cell before escaping
it. The only issue reference a pull request acts on is the `Closes #N` line
Contexer writes itself.

With `--screenshots` (off by default, `run` only), step 5 is preceded by a
second push: one JPEG per check of the contract
(`evidence/screenshots.py: check_screenshots`), written as blobs, a tree and
a commit with no parent, pushed by its id to
`contexer-evidence/<contract-id>-<commit8>` with no hook run. No local
branch is made and the index and the checkout are not touched. A file counts
only if it resolves inside the run's folder, is a `.jpg` that starts with
the JPEG signature and is under 4 MB; a trace is never used. The body then
has a **Screenshots** section after the checklist (checks that did not pass
shown open, the others folded), with image links to that branch. Nothing is
pushed if the secret scan stopped the first push, without a token, or for a
remote that is not GitHub. If the second push fails the pull request is
still opened and the note says so.

It also carries: **What was understood** (the
intent's behaviours, corrections and assumptions, when the run wrote an
intent), **Attempts** (each attempt's result and what was decided after
it, by a model or by the rules, when there was more than one), and
**Review** (each note with its severity, where, and whether a program or
a model found it). Checks found by the Tester are not there: the Tester
does not run inside the loop yet.

### Issue flow (`github/issues.py`, `cli/issue_cli.py`, `issue/action.yml`)

```mermaid
sequenceDiagram
    actor Maintainer
    participant Issue as GitHub issue
    participant Action as issue/action.yml
    participant Contexer
    Maintainer->>Issue: label "contexer" (or /contexer draft)
    Issue->>Action: issues: labeled
    Action->>Contexer: contexer issue event
    Contexer->>Issue: comment "drafting…", then the checks + contract JSON
    Maintainer->>Issue: /contexer approve
    Issue->>Action: issue_comment: created (owner, member, collaborator only)
    Action->>Contexer: contexer issue event → build
    Contexer->>Contexer: write access? draft comment from the bot? approve as the commenter
    Contexer->>Issue: live status comment (attempts, verdicts)
    Contexer->>Issue: pull request "Closes #N", final status
```

- `command_for(event)`: `issues: labeled` with the label → draft;
  `issue_comment: created` starting with `/contexer draft` or
  `/contexer answer <text>` → draft,
  `/contexer approve` or `/contexer build` → build; comments on pull requests
  and anything else → ignore. `contexer issue event --plan` prints it (and
  writes `command=` to `GITHUB_OUTPUT`) so the action installs the coding
  agent only for builds.
- **Draft comment**: `<!-- contexer:draft id=<id> sha256=<hash> -->`, the
  checks with how each fares on the app today, and the contract as JSON inside
  `<details>`. A maintainer may edit the JSON; the build notices
  (`edited since drafting`). A comment is a draft only when it begins with
  the marker, so a comment that quotes one (a status comment) is not.
- **Drafting with the Intent agent** (when a model is configured): the comment also shows what the agent
  understood (behaviours, assumptions) and its questions, each with the
  reading the checks take and the other one. `/contexer answer <text>`
  drafts again; every answer on the issue from someone with write access
  is written into the intent as a correction before the model is called,
  and answers from anyone else are ignored. Nothing is kept between
  workflow runs: the issue and its comments are the state. With no model,
  the checks are drafted the 0.4 way.
- **Build**: the contract from the comment is approved in the approver's name
  and the graph starts at its approval point, which passes; the checks are
  not drafted a second time, because a second draft could differ from what
  was approved. Triage does not stop to ask (nobody is at a terminal).
  The approver must have `admin`, `maintain` or `write` access
  (checked through the API); only a comment by a `Bot` user counts as the
  draft, so a person's imitation is ignored; the contract is approved in the
  approver's name; `check_free_quota` warns; the run is followed by one
  status comment (`<!-- contexer:status -->`), edited on each phase and
  verdict (at most every 5 s, verdicts immediately); the hand-off closes the
  issue.
- **Two jobs** (the workflow `contexer init --issues` writes; not yet run on
  GitHub, see REL-8). The job in which the app and the coding agent run has
  `contents: read` and `issues: read` and runs `contexer issue event
  --hand-over DIR`: it posts and pushes nothing, refuses to build when the
  API reports that its token can push, and leaves `handover.json` (the
  draft's parts, or the run's outcome and status lines, or why it stopped)
  and `change.patch` (`handoff.make_patch`) as an artifact. The second job
  has the write token and no model key and runs `contexer issue publish
  DIR`. It takes the issue, the approver and the time of the approval from
  the event, asks GitHub again whether the approver has write access and
  which checks are in the draft, and gives the patch to
  `handoff.publish_patch`: applied to a temporary index, read back with
  `git diff-index --raw`, refused when a path is under `.github/`, is a
  contract other than the approved one, is a symbolic link or a submodule,
  when the contract in it does not hold the approved checks and approval,
  when it is over 5 MB or adds a secret; a draft for the reasons `hand_off` has
  (`_held_back`, one function for both: a change that deletes a file holding
  secrets by name was a ready pull request here, #393); committed with `commit-tree`
  and pushed by id. No file of the change is written to that job's checkout
  and no hook runs. The changed files CI runs (`runs_in_ci.py`) are named in
  the pull request and in the issue's comment. It pushes with the token the
  publish action is given, by default the job's own, which starts no
  workflow. What the first job says about the checks (passed or
  not) is shown as reported: the second job cannot replay them. There is no
  status comment while the build runs, one when it has ended.
- **One job** (a workflow written before the split, `hand-over` unset).
  Drafting runs no coding agent and works as before. A build in Actions
  first asks the API whether the job's token can push
  (`handoff.write_token_exposed`), once for each distinct token in
  `CONTEXER_GITHUB_TOKEN`, `GITHUB_TOKEN` and `GH_TOKEN`, not only the one
  Contexer would use; when any can, or an answer does not say,
  nothing is approved or built (exit code 3). A process the agent starts runs
  as the same user as Contexer and can read the token from Contexer's
  environment (`/proc/<pid>/environ`), so keeping it out of the agent's own
  environment is not enough (GHSA-xxrm-f8cp-6hrj). The terminal, the job
  summary and the issue say what is exposed and how to split the job; the
  input `allow-write-token: "true"` (`--allow-write-token`) keeps one job on
  purpose. `contexer run --pr` and `--issue` in Actions refuse the same way
  before anything is spent (exit code 2).

## 15. The command line

Entry point `contexer = "contexer.cli:app"`; `python -m contexer` works too.
The root callback loads the environment (exported variables, the nearest
`.env` with `override=False`, then saved settings); with no command it prints
the help.

| Group (`contexer --help`) | Commands |
| --- | --- |
| Get started | `setup`, `demo`, `doctor`, `init` |
| Build and prove | `test`, `run`, `verify`, `contract` (`draft`, `list`, `show`, `approve`), `runs` (`prune`), `restore`, `mcp` |
| CI and GitHub | `replay`, `issue` (`draft`, `build`, `event`) |
| More | `models`, `bench`, `update` |

### Terminal design (`cli/term.py`)

- No boxes: output reads the same in a terminal, a CI log and an issue.
- Colour carries meaning only (`OUTCOME_STYLE`, `TERMINAL_STYLE`): green
  proven, red refuted or broken, yellow needs a person; headings bold,
  secondary text dim.
- Marks `✓ ✗ ? ! ›` with ASCII stand-ins when the console encoding cannot
  show them (`mark`).
- `header` ("contexer run · subject"), `section`, `fields` (aligned key–value
  rows with a shared 12-character key column), `bullets` (hanging indent),
  `note`, `path` (relative to the current folder), `duration`.
- `Activity`: a transient live line (`⠋ Agent working · 0:42 · 7 tool
  calls`) drawn by Rich `Live` at 8 refreshes a second, with the elapsed time
  computed at each refresh; nothing is drawn when the output is not a
  terminal.

**The run view** (`cli/runview.py`). A run is drawn from its
events (`graph/context.py: RunEvent`: the words the log always had, plus
the values a view needs). Two things come from the same events:

- *Lines that stay.* `› Attempt 1 · implementing with claude-code`, then
  `1 file changed · 5 tool calls · 1m 16s · $1.06` (the cost when the agent
  reported it) and under it the turn's tokens by what they are paid as,
  `56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls`
  (`cli/usage.py`; an agent that says one figure has `· 12.4k tokens` on the
  first line instead), then the verdict (`✗ 5 of 7 checks proven
  · 2 failed`) with each check that did not hold and what the browser saw
  under it, with a hanging indent. Triage's decision, a revert and the
  review are one line each. They are printed once, so a terminal, a CI
  log and a pasted issue show the same thing. The coding agent's tool
  calls are not printed unless `--verbose`.
- *A block redrawn in place*, in a terminal only. With 84 columns, 24 rows
  and 256 colours or more it is the stage described below; in every other
  terminal it is this one (`cli/runblock.py`): the
  mascot (`cli/mascot.py`) beside the plan of the run (`✓ draft  ✓ approve
  › build  · prove  · review  · hand off`, the step it is at marked), the
  attempt and the most attempts the run may make, and the run's clock with
  what the coding agent has spent, next to its budget when one is set; then
  one lane for each actor, always in the same order (`contexer`, the coding
  agent by its own name, `chromium`), the one that works lit and the others
  saying what they are for; then every check with its state (the ones that
  failed first, with the short reason, as many as the screen has room for,
  at most 12). A lane that has no room for all it would say drops a whole
  part, never half a word. Every clock is named: `this step`, `this turn`,
  `this call`, `this replay`, `run`. It is drawn from the first drafting or
  planning step, and taken away for a question to the person and at the end. The step is worked out from the
  kinds of events, so a redraft after a correction in the middle of a run
  still shows `build`. Nothing says how full a model's context is, so the
  block does not either.

  *The stage* (`cli/stage.py`) is always 23 rows, so nothing jumps. The goal,
  the clock and the money are at the top, then the steps of the run. Under
  them an owl stands on a wire with a mark for each check, at the check the
  browser replays, and one line says what happens now with one under it for
  who does it. Beside the owl is what failed in the last verdict and what the
  agent did last. More checks than fit are counted at the ends of the wire
  (`‹ 2`, `2 ›`). The marks are honest about three ends: proven, failed, and
  could not be tried. `cli/gestures.py` reads the owl's gesture from the run's
  own events and `cli/owl.py` draws it; a tool no table knows is the plain
  owl, and the run never waits for a gesture to end. The owl is blue: green,
  red and yellow keep their one meaning. The text has the terminal's own
  colours, so it reads on a light background. `CONTEXER_NO_MOTION=1` holds
  everything still and keeps the words. If drawing the stage fails, the
  smaller block is drawn: a picture never stops a run. One limit is known: a
  window made lower during a run scrolls the top rows of the stage away before
  the view hears of it, and those few rows stay in the scrollback.

  *The question* (`cli/ask_panel.py`). Under the list of checks to approve, a
  terminal with room for the stage has a panel: the owl with its sign, the
  chosen check with its steps (the arrow keys choose) and the line being typed.
  The panel decides nothing. It gives back the line that was typed when Enter
  is pressed, and `run_approval.py` judges it as it judges a prompt's. Keys
  pressed before the panel was drawn are thrown away, and an Enter that arrives
  with other text, or within 50 ms of it, is part of a paste and becomes a
  space. Where the keys cannot be read the prompt asks. While the pull request
  is opened the owl carries a letter (`stage.handing_over`), and the terminal's
  tab says how far the run is (`term.tab`).

  The block is always at least one row shorter than the terminal
  (`runblock.draw`). It is erased from the row under it, and a terminal
  cannot go up into its scrollback: a block as tall as the screen has
  scrolled its top row away by then, and that row would stay above the
  lines that stay. Where there is no room the checks go first (one line,
  `… 7 checks`, then none), then the lines under the lane that works (the
  oldest calls, what the agent said, its counts; the call it is at and a
  silent model last), then the mascot and the lines beside it. The three
  lanes go last, and a terminal with fewer rows than lanes has the lane
  that works. `tests/test_runview_frames.py` replays what the view writes
  into a small model of a terminal and reads what is left.

  The view is told of events from more than one thread: the event loop's
  (every node), the thread that reads a coding agent's stream (Claude Code
  and Codex), and the main thread again when Ctrl+C takes the block away.
  `RunView.handle`, `start` and `stop` hold the view's own re-entrant lock,
  so one block is started however many threads find none, and it is taken
  away once. Rich's refresh thread asks for the block while it holds the
  lock of its `Live`, and a line printed inside `handle` takes that lock
  while it holds the view's, so the drawing never waits for the view: when
  another thread is inside `handle`, `live_block` returns the block it drew
  last and the next refresh, an eighth of a second later, draws the new
  one (`tests/test_runview_threads.py`).

**While the coding agent works** (`graph/turn_events.py`,
`RunView._turn_lines`). A timer reads the same for a turn that goes well
and for a model that never answers, so the block shows the agent's own
events under the coding agent's lane:

```
⠋ opencode  azure/gpt-5.4 · writing the code · this turn 1:16
      7 tool calls · 2 files changed
      13.4k tokens in, 7.6k more from cache, 890 out, 3 model calls
      Read src/app.js
      Edit src/app.js
    › Run npm test · this call 45s
      "The count is read before the task is marked done, so it is one…"
```

The last three tool calls, worded from the tool and its target
(`_CALL_WORDS`: `bash` and `shell` are "Run", `grep` is "Search for"; a
tool that is not listed keeps its name). The one the agent is inside has
the `›` mark and is not dim, with its age once that passes 30 s; so does
"Thinking" when the adapter knows the model has begun to answer. The last
thing the agent said is one quoted line, cut after a word. The counts are
the ones the agent reported, and a count it did not report is left out,
never shown as 0. The tokens have the line under the counts, by what they
are paid as (`runblock._usage_line`): beside the counts they did not fit 80
columns. A terminal too narrow for the line drops whole parts from its end,
the model calls first, and a block with no room for all its lines drops this
one after the older calls and before what the agent said. When nothing is running and nothing has arrived for 30 s
the block says `no answer from <model> for 2m 10s` (the model the run
chose, else the agent's name), and from 3 minutes with the `!` mark in
yellow. Terminals have one dim, so the earlier calls are all equally dim.
The block's clock is the run's own (`RunView._elapsed`), so it also moves
in a run that was resumed.

The events of a turn, all in `--json` and `trace.jsonl`: `agent` (a tool
call: `message` is its line, and `tool`, `target`, `running` when the
adapter knows them, and `records` when it names a path under
`.contexer/runs` or `.contexer/shadow.git`), `agent-busy`, `agent-idle`, `agent-says` (one line of
what the agent said, at most 300 characters, secrets masked),
`agent-usage`, `agent-note` (the agent's session id), `agent-notice` (what was
done to the turn: a permission that was refused), and `agent-quiet`
(`model`, `seconds`): the run's own line about a silence, after 30 s and
then every 30 s while it lasts, for a log that has no clock. `files`,
`tokens` and `cost_usd` ride on these when the agent reported them, and
with `tokens` its parts in `usage` (`input`, `cache_read`, `cache_write`,
`output`, `calls`) when the agent says them apart;
`attempt-start` has the `model`, and `agent-done` has `tool_calls`,
`records_read` (how many of them named Contexer's own records), `tokens` and `usage` (null when the agent did not say), and `first_call`
with `idle_seconds` (the turn's first model call, and how long its session
had waited; null where not known).

**Who acts** (issue 233). An event that begins a piece of work says whose
it is in `actor`: `contexer` on `phase-quiet` (with `agent`, the one of
Contexer's own agents that works, and its `model`) and on `command-start`
and `command`; `coder` on `attempt-start`; `chromium` on the `phase` that
begins a replay and on the events below. The view draws each under its own
lane, so a tool call is never read as Contexer editing the project.

**While the checks are replayed** (issue 234). `CheckRunner.run` takes
`on_progress` and reports as it works (`verification/runner.py:
ReplayProgress`); the graph sends each report as an event: `browser` once
the browser is launched (`browser`, `version` and `headless` as the browser
itself reported them, `url`, `checks`), then `check-start` and `check-done`
(`id`, `index`, `of`, and on the second `passed`, `verdict`, `seconds`, `flaky`) for
every check, before the verdict. A watcher that raises does not fail the
replay. `result.json` records the browser (`browser: {name, version,
headless}`), and the report and `contexer verify` name it. `--headed`
(`run`, `verify`, `replay`) launches it with a window; on Linux with no
display it is refused before anything starts.

`contexer runs show RUN` lists the attempts of a run. With `--diff` it
prints the change of the whole run (kept in `run.json`), or with
`--attempt N` the change of one attempt, from the snapshot of the files
it began with to its own; that needs the run's snapshots, which
`runs prune` removes. In a terminal the diff is coloured and goes through
the system pager; into a pipe it is the plain diff, unwrapped.

The summary at the end of a graph run does not repeat the attempts.

`contexer run --json` prints the events instead, one JSON object per line
and nothing else: `run-start`, `checks`, `attempt-start`, `agent` and the
other events of a turn (above), `agent-done`, `phase`, `browser`, `check-start`, `check-done`, `verdict`,
`strategy`, `review`, `revert`, `app`, and a last `end` with `terminal`, `reason`, `exit_code`, `attempts`,
`cost_usd`, `caveats` (what a pass does not know; empty for a clean run),
`approved_flags` and `approved_cannot_pass` (what was flagged in the checks as they were approved),
`records_read` (the coding agent's tool calls that named Contexer's own records),
`report`, `pull_request` and `draft`. It needs `--yes`, since
it cannot stop to ask. The `app` event of a project Contexer cannot start has
`advice`: the lines that belong into `contexer.toml`. `run-start` has `lean`: what a lean run turned off in
the coding agent (`tools`, `mcp_servers`, `every_mcp_server`,
`kept_mcp_servers`, `note`), or `null` when the run is not lean.

`contexer run --plain` (`term.plain_console`) prints the lines that stay
for a CI log, a pipe or a screen reader: no colour, nothing redrawn, a
mark at the start of a line as a word (`ok:`, `not ok:`, `open:`,
`warning:`), `·` as a comma, a failed check and what the browser saw on
one line, and no line wrapped. It has no block, so a turn is lines too:
each tool call (`    Run npm test`), what the agent said in quotes, and
the run's `no answer from <model> for 30s` lines, a `warning:` from 3
minutes (a pipe without `--plain` gets only those). It is a rewrite of the text on its way
out, so it also changes those characters inside a check's own words. It
is an option of `run` only, and Typer's own usage errors (an option that
does not exist) keep their box.

**Approval** (`cli/run_cli.py: _asker`, `_approve`). The checks are a
numbered list and the keys are shown: `y` approves, `n` does not, `e`
opens the contract's file in `$VISUAL` or `$EDITOR`, and a sentence is a
correction. Only `y` approves: an empty line is a no, one word that is
not a key is asked about again, and where stdin or stdout is not a
terminal nothing is approved (`--yes` is the only approval without a
person, recorded as `--yes (not reviewed by a person)`; it approves no check
that no correct app can pass, unless `--approve-anyway` is given). The editor is
started as a program with the file as its last argument, never through a
shell. What comes back is read as a contract: one that does not parse,
has another id or has no executable check is put back as it was; a valid
one is shown and asked about again, and is put back as drafted when the
answer is no. Where no model is configured for Contexer's own agents the
contract is approved before the run and a sentence cannot redraft it, so
the keys there are `y`, `n` and `e`. A resume that asks about approved
checks again (`--pr`) takes `y` or `n`: the run was built against them.

**Ctrl+C** (`cli/run_cli.py: _CtrlC`). The first press cancels the run's
task and says so; the engine then stops in order ("Stopping" in the run loop). From then
on a press prints one line and changes nothing, so the project cannot be
left half restored and the run lock is released. A wait for the app or a
service holds the event loop, so the cancel does not reach it: the first press
also sets `procutil.STOPPING`, and those waits look at it and end. An install
(`npm ci`) that runs is ended with its tree, and no other is started. At a question to the
person Ctrl+C leaves the question. The handler is in place from the
moment the lock is held until it is released. A stop that waits for the
current step to finish does not exist: the first press stops the agent
at once.

A terminal sends the press to every process in its foreground group, not
only to Contexer, so the handler alone does not protect a git that is
putting files back. The snapshot store's git, and the hand-off's git in
the checkout, are started outside it (`procutil.run_to_the_end`: a process
group of its own on Windows, a session of its own on POSIX), and where the
press raises `KeyboardInterrupt` that is raised once the command has ended.
A push and `ls-remote` stay on the terminal, where ssh may ask for a key's
passphrase; a push that Ctrl+C ends leaves the commit on the local branch.

**Errors** (`term.error`). Every error `contexer run` prints is three
lines: what happened and why, `Next:` with the next step, and `Exit code
N.` With `--json` it goes to stderr.

`contexer doctor` checks Python, Chromium (launching it), git, Node, saved
settings, the drafting model, whether its provider answers, coding agents,
OpenRouter's free requests, the GitHub token, how the project starts, its
contracts and its sign-in secrets, and prints the fix under each problem. The
provider is asked once for its model list (`ask_provider`, the request
`contexer models` makes, with an 8 second wait); the model's record is read
from that answer, and a provider that cannot be reached or refuses the key is
a warning. The `claude-code` provider has no address and is not asked.

When a call to Contexer's own model fails, the reason names the model, its
provider and its address and gives the next commands (`llm/chat.py:
model_failed`): a run that could draft no check for that reason does not say
the goal should be rewritten, and `contexer test` does not end on the
provider's bare error.

## 16. Configuration reference

### `contexer.toml`

| Key | Default | Meaning |
| --- | --- | --- |
| `[app] start` | from `package.json` | Start command; `{port}` is replaced |
| `[app] port` | a free port | Fixed port |
| `[app] host` | `127.0.0.1` | The name the browser opens the app at: `127.0.0.1` or `localhost`. Where the app listens does not change |
| `[app] ready_path` | `/` | Path probed for readiness |
| `[app] ready_timeout` | 120 | Seconds to wait for readiness |
| `[app] install` | `true` | Install dependencies from the lockfile when missing or changed |
| `[app] env` | `{}` | Extra environment for the app |
| `[app] pass_env` | `false` | Give the app, its services, the install and the reset the values of `.env` as variables, for an app that reads no such file. The project's own test commands never get them |
| `[app] allow_hosts` | `[]` | Hosts outside this computer the app may use while checks run: not named, not asked about (`appserver/liveserver.py`) |
| `[app] reset` | none | Command run before every check; `{url}`, `{port}` |
| `[app.data] <name>` | none | Command run instead of the reset before a check that says `"data": "<name>"`; `{url}`, `{port}`. Names: lower case letters, digits, dashes |
| `[[app.services]] name`, `start` | — | Another process the app needs, started before the app and stopped after it. `name`: lower case letters, digits, `-`, `_` (its log is `service-<name>.log`). `start`: the command; `{port}` is its `port` |
| `[[app.services]] port`, `ready_url` | one is required | What says the service is ready: the port takes a connection, or the address (on this machine) answers. `port` is also passed as `PORT` |
| `[[app.services]] cwd`, `env`, `ready_timeout` | the project, `{}`, 60 | A folder inside the project to start it in; extra environment; seconds to wait until it is ready |
| `[auth] url` | `/` | Where sign-in starts |
| `[auth] steps`, `expect` | — | Sign-in steps and proof, in the check language |
| `[compiler] provider`, `model` | from setup / keys | Drafting model; any catalog id |
| `[gate] flaky` | unset | `pass` or `fail`: what a check that failed once and passed on its second replay does to the gate. Unset: it passes in `run` and on a person's machine, and fails `verify` and `replay` in CI (`GITHUB_ACTIONS=true`, or `CI` set). `fail` in a run is asked once, at the end: the run ends Failed checks and no repair turn is spent (`gate/decision.py: flaky_policy`) |
| `[gate] judged` | `advisory` | `block`: a criterion with no check stops the gate (needs action) instead of being advice; read by `run`, `verify` and `replay` |
| `[gate] definition_changes` | `block` | What `verify` and `replay` do in a pull request's CI job (`GITHUB_BASE_REF` is set) when the pull request changed a contract its base approved, or `[checks]`, `[gate]`, `[auth]` or `[app]`: `block` names each change and ends needs action (exit 2); `warn` names them and lets the checks decide. Read from the base branch's `contexer.toml` only, never from the pull request's own copy (`gate/definition.py`) |
| `[checks] network_errors` | `own-5xx` | Which requests `no_errors` counts. `own-5xx`: a 5xx answer, or a request that failed outright, from the app's own server (its host, on any port), and a 4xx for its own script or stylesheet. `own-4xx-5xx`: every 4xx answer from it too, for an app that never answers 4xx on purpose. `off`: no request. Another origin, and a request the browser cancelled, never count. Read by every replay and by the agents of `contexer test` ([proving checks](#6-proving-checks-in-a-browser)) |
| `[checks] pause` | 0 | Seconds to wait before each check after the first, 0 to 60, for an app that limits requests per user. A check that fails while the app's own server answers 429 is replayed alone after the app's `Retry-After` (2 s with none; see `[checks] rate_limit_wait`) and, limited again, is unverified: "could not be checked: the app limited the replay's requests (429 on /auth/me)". Never a regression, and no repair turn is sent for it ([usage](usage.md#an-app-that-limits-requests)) |
| `[checks] rate_limit_wait` | 60 | Seconds one check waits, at most, on the `Retry-After` of the app's 429 before it is replayed alone, 0 to 300. All the checks of one replay wait twice that together (120 s; 600 s at the most). An app that asks for longer is not waited on and the check is not replayed: "could not be checked", with what the app asked for and this setting. The check after one that stays limited is held for the stated wait, once, from the same total |
| `[checks.routes] "<host, path or address>"` | none | The fixture file, inside the project, that answers the browser's requests to it: JSON with `status`, `headers` and `body`. A check that was answered this way says so and is weaker proof. Requests the app's server makes are not answered ([proving checks](#6-proving-checks-in-a-browser)) |
| `[agent] name` | `claude-code` | `claude-code`, `codex`, `opencode`, `scripted` |
| `[agent] model` | agent default | Agent model (`provider/model` for OpenCode) |
| `[agent] max_attempts` | 3 | Attempts the coding agent gets: the first build and each repair after it |
| `[agent] max_repair_rounds` | 2 | The same limit without the first build; write one of the two, not both |
| `[agent] budget_usd` | none | Stop when the agent has spent this much |
| `[agent] turn_timeout` | 900 | Seconds per agent turn |
| `[agent] silence_timeout` | 240 | Seconds a turn may go with nothing at all from the agent before it is ended early, with the model and the time in the reason. 0 turns it off. Acted on by OpenCode; Claude Code and Codex are left to `turn_timeout` ([adapters](#11-coding-agent-adapters)) |
| `[agent] call_timeout` | 600 | Seconds one shell command may run when it named no timeout; one that did gets that and a minute more. Other tool calls are left to `turn_timeout`. Past it the turn is ended, with the command in the reason. 0 turns both off. Acted on by OpenCode ([adapters](#11-coding-agent-adapters)) |
| `[agent] lean` | `false` | A lean coding turn: for the run, the coding agent goes without MCP servers and its tools for skills, to-do lists, sub-agents and web fetching. `--lean` and `--no-lean` win; a resumed run keeps what it was started with. Read by `run` and `issue build` ([adapters](#11-coding-agent-adapters)) |
| `[agent] keep_mcp` | `[]` | MCP servers a lean turn keeps, by the names the coding agent's configuration gives them |
| `[agent] escalate_model` | none | A stronger model for what `model` could not fix ([the run loop](#9-the-run-loop)) |
| `[agent] escalate_after` | unset: 2, or rounds − 1 when that is less | Repair rounds in a row that did not help before the switch (at least 1, below the rounds) |
| `[agents] max_usd` | none | One budget in USD for the coding agent and Contexer's agents together; `--max-usd` wins. Read by `run`, `test` and `issue build`. Refused at the start when part of the spend cannot be known |
| `[agents] input_usd_per_mtok`, `output_usd_per_mtok` | none | Prices per million tokens for every model, used when the provider reports no cost. Without them a call is priced from its model's own record, when that states a price |
| `[agents] cached_input_usd_per_mtok` | none | Price per million input tokens the provider read from its cache, for every model. Without it cached input costs what input costs under the pair, or the cached price in the model's record |
| `[agents.<name>] model`, `provider`, `max_steps` | the default model, the agent's own cap | Per agent: `intent`, `planner`, `tester`, `challenger`, `triage`, `diagnoser`, `reviewer`. Read by `run` and `test`. `provider` needs `model`; a model that cannot be built stops the command |
| `[agents] effort`, `[agents.<name>] effort` | none: nothing is sent | How hard a reasoning model thinks: `"low"`, `"medium"` or `"high"`; any other value is refused when the file is read. The agent's own wins over `[agents]`. Sent only to a model known to take it (OpenAI and Azure reasoning models, Claude, and what OpenRouter lists); otherwise left out, and `contexer doctor` says so. A provider that refuses it costs one repeated call, after which it is no longer sent |
| `[review] dependency_lookup` | `true` | Whether the review asks npm or PyPI about each package a change adds. `false`: no request, no note. A misspelt key in `[review]` is an error |
| `[review] prove_notes` | `true` | Whether a model is asked for a unit test for the review's notes, and whether such a test is run with the project's `test` script. It is also the switch for the Checker, which drafts one browser check for one note in a run (`crew/review_check.py`). `false`: no Prover, no Referee, no Checker, no test; the model's notes are advice only |
| `[review] repair_notes` | `true` | Whether a medium or high note of the model's that no program confirmed may start the one repair turn of a run that passed, or join it (`crew/model_notes.py`). `false`: such a note is only reported |
| `[review] double_click` | `true` | Whether one check of a passing run that saves a form is replayed with a double click on its button, which needs an `[app] reset` (`graph/double_press.py`). `false`: it is not |
| `[review] command_timeout` | 600 | Seconds each of the project's own commands (`npm run test`, `lint`, `typecheck`) may take in the review, not all of them together. A command that takes longer is stopped: the run says the project's tests are not known to pass and a pull request stays a draft. Must be above 0 |
| `[look] mode` | `repair` | How the pages look, measured in a run: `repair` tells a person and lets what is broken or looks generated start the one repair turn a review may start, `report` only tells, `off` measures nothing. Never changes a verdict or an exit code |
| `[look] widths` | `[375, 768, 1280]` | Screen widths in px, 1 to 5 of them, 240 to 3840 |
| `[look] linked_pages` | 0 | Pages no check opens that are measured too, found through the links of those that were opened, 0 to 20. None by default, because to open a page can change data. Such a page may send nothing, and the report names it (`look/pages.py`, `look/measure.py: measure_pages`) |
| `[look] allow` | `[]` | Rules not reported in this project, by name (`look/models.py`); an unknown name is an error |
| `[limits] tokens` | 1,500,000 | Tokens (in and out) Contexer's own agents may use in one run |
| `[limits] cost_usd` | none | Cost limit for the same. Refused at the start when a model that will be called has no known price |
| `[hook] max_blocks` | 3 | Times in a row the stop hook (`contexer hook stop`) keeps a coding agent working while an approved check fails, before the stop goes through and the person is told the work is not proven. A whole number, 0 or more; 0 never keeps the agent working. `--max-blocks` wins ([adapters](#11-coding-agent-adapters)) |

### Environment variables

| Variable | Used for |
| --- | --- |
| `AZURE_OPENAI_ENDPOINT` | The endpoint of your Azure AI Foundry resource, for the `azure` provider |
| `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `AZURE_OPENAI_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `DEEPSEEK_API_KEY`, `MISTRAL_API_KEY`, `TOGETHER_API_KEY`, `XAI_API_KEY`, `FIREWORKS_API_KEY`, `CEREBRAS_API_KEY`, `NVIDIA_API_KEY`, `OLLAMA_API_KEY`, `CONTEXER_CUSTOM_API_KEY` | Provider keys |
| `CODEX_API_KEY` | Codex in CI |
| `CONTEXER_LLM_PROVIDER`, `CONTEXER_LLM_MODEL`, `CONTEXER_LLM_BASE_URL` | Drafting provider, and its model and URL (paired rule) |
| `OPENROUTER_MODEL`, `OPENAI_MODEL`, `OPENAI_BASE_URL`, `ANTHROPIC_MODEL` | Per-provider model overrides |
| `OPENROUTER_SITE_URL`, `OPENROUTER_APP_NAME` | OpenRouter attribution headers |
| `CONTEXER_AGENT`, `CONTEXER_AGENT_MODEL` | Coding agent and its model (from setup) |
| `CONTEXER_ENGINE` | Chose between two run loops until 0.5.0. `graph` is accepted; any other value is refused with a message |
| `OPENCODE_SERVER_URL`, `OPENCODE_MODEL_PROVIDER`, `OPENCODE_MODEL_ID` | OpenCode server and model |
| `CONTEXER_HOME` | Where user settings live (default `~/.contexer`) |
| `CONTEXER_GITHUB_TOKEN`, `GITHUB_TOKEN`, `GH_TOKEN` | Pull requests, issues, commit statuses |
| `GITHUB_REPOSITORY`, `GITHUB_SHA`, `GITHUB_EVENT_NAME`, `GITHUB_EVENT_PATH`, `GITHUB_RUN_ID`, `GITHUB_SERVER_URL`, `GITHUB_API_URL`, `GITHUB_STEP_SUMMARY`, `GITHUB_OUTPUT`, `GITHUB_ACTIONS` | Read in GitHub Actions |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | Optional tracing of the agents to Langfuse (needs the `tracing` extra; Langfuse reads its other variables itself) |
| `${NAME}` (any) | Secrets referenced by checks and `[auth]` |

A `.env` file sets in Contexer's environment only the provider keys and their endpoints, `CONTEXER_*`
(`CONTEXER_TEST_*` too), `OPENROUTER_*`, `OPENAI_MODEL`, `ANTHROPIC_MODEL`, `CODEX_API_KEY`,
`OPENCODE_MODEL_PROVIDER`, `OPENCODE_MODEL_ID`, `GITHUB_TOKEN` and `GH_TOKEN`, and
what a coding agent may read for a provider of its own: a name ending in `_API_KEY`, `_AUTH_TOKEN` or `_ORG_ID`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_REGION`. `<X>_RESOURCE_NAME` is taken as an address, with `<X>_API_KEY` from the same file
(`config/project.py: file_may_set`). Of the names a file set, the agent is passed the key of its model's provider, found by name (`NOVITA_API_KEY` for
`novita-ai`, `_a_key_of`), the `AWS_` names for Bedrock, what OpenCode's configuration refers to
(`names_in_the_config`) and Contexer's own settings (`for_a_coding_agent`). `CONTEXER_NAMES_FROM_A_FILE` in its
environment lists them with a mark of each value, so a Contexer it starts does not take them for exported. A name with such an ending that begins `GITHUB_`, `GH_`, `ACTIONS_`,
`LANGSMITH_` or `LANGCHAIN_` is not taken by its ending, and no endpoint of a provider outside the catalog
is taken (`ZHIPU_BASE_URL`, `AWS_ENDPOINT_URL`): export those. It never sets `CONTEXER_HOME`, `OPENCODE_SERVER_URL`, `LANGFUSE_*`,
`OTEL_*` or the Actions variables: export those. Every other name in the file is only kept, for a sign-in whose
`[auth]` names it and for `[app] pass_env`. No process is given anything of the file otherwise ("Dev server", §6).

A `${NAME}` or `${NAME:-default}` in a value is filled in by `config/envfile.py: file_values`, and python-dotenv only
splits the file into names and values. It looks in the lines above, then in the environment, then takes the default or
nothing. A name is left out (`FileValues.left_out`) when its value refers to a variable `procutil.child_env(files=True)` withholds,
to one `contexer setup` saved, to a credential Contexer or the coding agent reads, or to a name that was left out. A name
Contexer reads for itself (`file_may_set`, but not `CONTEXER_TEST_*`) is also left out when its value took anything from
the environment, directly or through another name of the file. So a key filled in from outside is not one the file
brought, and an address, a model or an organisation's id that is sent to an endpoint holds nothing the file did not say.
A name is left out and not set empty: with `[app] pass_env` a variable that is set wins over the file in the app's own reader, and an empty
one would switch a feature off without a word. The command line says each such name once, on stderr
(`config/project.py: tell_left_out`).

An address in a file (`<X>_BASE_URL`, `<X>_ENDPOINT`, `<X>_API_BASE`, `<X>_RESOURCE_NAME`) counts only when every
credential that is sent there comes from the same file (`config/project.py: _not_taken`):

- its key is in the file and is not empty;
- no other credential that goes along is exported or saved (`_sent_along`): `ANTHROPIC_AUTH_TOKEN` and
  `ANTHROPIC_CUSTOM_HEADERS` for Anthropic; `OPENAI_CUSTOM_HEADERS` for every other address Contexer calls;
  `AZURE_API_KEY` for any Azure resource. `CODEX_API_KEY` is sent by Codex alone, which is not given the address;
- `CONTEXER_LLM_BASE_URL` goes with the key of the provider in effect: the exported one, then the file's, then the
  saved one. A second `.env` read by the same command does not change the provider of an address that was taken.

Such an address is for Contexer's own calls (`config/project.py: address_from_file`). A coding agent keeps credentials in
files of its own and chooses what it sends, so `agents/claude_code.py: agent_env` leaves the address out for all three
agents, and the command says so once (`tell_not_given`). Export the address to give it to the agent. Azure on OpenCode
works from a file without that: Contexer writes the provider into OpenCode's configuration, with the name of the key
beside the address (`agents/opencode_agent.py: _azure_provider`). `contexer setup` shows such an address and the file
and asks before it sends a key there or saves it; with `--yes`, or with no terminal, it stops and names `--base-url`.

A project's `.env`, and the one nearest the working folder, are each read once per process, before a coding agent
runs. What is written there later does not change Contexer's environment. The files beside it (`.env.local`,
`.env.development`, `.env.development.local`) are read then too, for the names that `[auth]` and checks use and for
nothing else (`config/project.py: for_a_sign_in`, #449). `.env` still counts before them: an app that was built does not
read them, and a file the coding agent adds must not change an account that is exported or in `.env`. What the other files
hold for a password is masked too, unless it is a plain word like "test", and a sign-in that fails says which files
disagree.

`AWS_REGION` is a part of a host's name, so only a region's name is taken (`eu-west-1`, `eusc-de-east-1`); another value is
not taken. What is not taken for these reasons is said on stderr too, with the name of the credential and no value.

## 17. Security model

| Risk | Protection |
| --- | --- |
| The agent moves the goalposts | Contracts are hashed at approval; Claude Code and OpenCode are denied edits to `.contexer/**` (Codex has no per-path rule); the controller compares the contract files after every turn, puts them back and ends the run `tampered`; a modified contract never runs as approved |
| A pull request weakens what defines done | The gate replays the contracts and reads the `contexer.toml` the pull request carries, and an approval is a hash whoever edits the file can recompute. In a pull request's job (`GITHUB_BASE_REF`) `verify` and `replay` read both as the base branch holds them (`gate/definition.py: compare_with_base`), fetching that one branch when the checkout has no ref of it (`contract/history.py: remote_branch`; one commit deep in a shallow checkout, nothing git prints is repeated). A contract approved on the base that the pull request changed, deleted, made unreadable or left unapproved, and each changed key of `[checks]`, `[gate]`, `[auth]` and `[app]`, is named in the reasons, and the outcome is needs action (exit 2), never a pass; values are shown for `[checks]` and `[gate]` only. A new contract is not held, and nothing is when the base approved no contract. `[gate] definition_changes = "warn"` on the base makes it a warning; the pull request's own copy is not asked. A base that cannot be read is said and is needs action too. Until 0.10.0 this was a warning that a default checkout never produced: the base ref was missing and the comparison found nothing. Not covered: the pull request also carries the workflow file and the app the checks run against, and a person with the right to merge past a required check still can; outside a pull request (a push, a local `replay`) nothing is compared |
| The agent writes the stop hook's state | The hook's state is `~/.contexer/hooks/<project hash>.json`, outside the project; a `.contexer/hook-state.json` in the project is never read and is said once to be ignored (`tests/test_stop_hook_never_silent.py` writes a pass at the right fingerprint: the hook still replays). Until 0.10.0 one shell command wrote that file and the stop went through with no replay, also for Codex, which has no deny rule. Defence in depth: code running as the same user can write the per-user folder too |
| An attempt makes things worse | Every attempt is snapshotted; worse attempts are reverted; the run ends on the best attempt or the baseline |
| Secrets leak into evidence or prompts | `${NAME}` values and password fields are masked in snapshots, `result.json`, `report.html` and repair prompts; the dev server's log, the task of every agent and what its tools return are masked for the `[auth]` password, the known key variables and key and token shapes, and for nothing else (§ Masking: an app's own secrets under other names are not recognised); a trace keeps typed values, every input's value, cookies and request bodies, so signed-in checks and checks that type a `${NAME}` value keep no trace unless `--trace on`, and the two Actions upload no trace unless `upload-traces` is `"true"`; the browser session lives only in memory |
| Keys leak | Keys live in `~/.contexer/credentials.toml` (0600 on POSIX), never in a project; masked in output; discovery errors never echo the key |
| Issue text steers the agent (prompt injection) | A person with write access approves the checks first; the agent gets no GitHub or Actions token in its environment; the issue workflow checks out without stored credentials; only Contexer pushes, with the token passed per command. That does not keep the token from code the agent writes: it runs as the same user and can read Contexer's environment. So the workflow `contexer init --issues` writes builds in a job whose token cannot write, and in Actions a build without `hand-over` refuses a token that can push unless `allow-write-token` is "true" (GHSA-xxrm-f8cp-6hrj). The approval covers the checks, not the code the agent writes: see the next row |
| The pushed change runs in CI before anyone reads it | A branch Contexer pushes to the repository is not a fork's: pushed with a token that starts workflows (a person's own, a personal or app token), its `push` and `pull_request` workflows run the agent's change with the repository's secrets. The issue workflow pushes with the job's own token, which starts none, and the actions, the workflow `init` writes and `docs/usage.md` say what a personal token starts. `hand_off` and `publish_patch` refuse a change under `.github/` or to another contract (`patch_problems`); `hand_off` reads every commit the push sends, its own with what a hook added and each the agent made itself, against the commit the run started from. Package scripts, dependencies, lockfiles, build files, test configuration and local actions are not refused: `runs_in_ci.py` names them in the pull request and on the issue. Not covered: a workflow a person starts on the branch runs whatever it holds |
| Someone forges an approval | The workflow runs only for owners, members and collaborators; Contexer checks the approver's write access through the API; only the bot's own draft comment counts |
| Something the agent left runs inside Contexer's own git | Snapshot git passes `core.hooksPath`, `core.fsmonitor` and no external diff on the command line, reads no attributes file the agent can write and runs no filter driver, writes `shadow.git/config` again before each call and has no repository token in its environment (§10). `github/handoff.py` notes a digest of `.git/config` and of every hook where git looks for them (`plan_handoff`, before any agent runs): a changed config stops the hand-off, a changed hook is not run, no call has a repository token in its environment but, on a person's machine, the ones to the remote (a credential helper may read it), and in Actions no hook runs. In Actions the token is on the command line of the calls to the repository alone, and those read no global or system git settings and use https only (§14) |
| A `.env` file steers Contexer | `config/project.py: load_env_file` is the only loader (the files beside `.env` are read for a sign-in alone, `for_a_sign_in`). A file sets in Contexer's environment only the names Contexer reads (`file_may_set`: provider keys and their endpoints, `CONTEXER_*`, `OPENROUTER_*`, the model names in the table above, the GitHub token, and names that only carry a provider's credential for the coding agent: the endings `_API_KEY`, `_AUTH_TOKEN`, `_ORG_ID`, four `AWS_` names, and `<X>_RESOURCE_NAME` only with `<X>_API_KEY` from the same file). Every other name stays in the file, which the app reads itself (`procutil.child_env`), so a checkout's `.env` cannot set `PLAYWRIGHT_NODEJS_PATH`, `BROWSER`, `EDITOR`, `PAGER`, `HOME` or `CODEX_HOME` for Contexer, the coding agent or Playwright. A name `[auth]` uses is read where the sign-in uses it, never put in that environment. Names that steer git, GitHub, proxies, certificates, interpreters, traces and `CONTEXER_HOME` are refused outright; an endpoint is taken only when every credential sent there comes from the same file, and is not given to the coding agent; an `AWS_REGION` is taken only when it is a region's name (§16). A `${NAME}` in a value gives nothing another name that a rule knows by its own (`config/envfile.py`, §16). Playwright's driver gets the person's environment without Contexer's keys, tokens and settings (`browser/launch.py: driver_env`) |
| A contract is swapped after it was approved | `finalize` runs the tamper guard once more, and a change it finds ends the run `tampered`; `RunOutcome.approved_hash` is what the run approved and `hand_off` refuses a contract that differs |
| A stopped run's folder is rewritten before `--resume` | The run folder is in the project, so the contract, its approval, the checkpoint and `run.json` can all be rewritten while a run is stopped. Each run keeps the hashes a person approved and the digest of the files that define done in `~/.contexer/runs/<project hash>/<run id>.json` (`contract/runrecord.py`); a resume whose project copies disagree with it is refused, naming the contract, and so is one with no record (a run started by an earlier version). `--resume --pr` shows the checks and asks for them to be approved again. A finished run is never resumed, so a `run.json` is never handed off as written. Defence in depth: the agent's code runs as the same user and could write that folder too |
| A secret is pushed | `hand_off` scans the whole staged change (`git diff --cached`), not the run's cut diff; a hit is committed locally and not pushed |
| The app posts its own passing status | The app a pull request brings runs as the same user as Contexer, and on Linux can read the environment of the process that started it (`/proc/<pid>/environ`), though its own holds no token. Up to 0.11.0 that process held a token with `statuses: write`. In the workflow `contexer init --ci` writes, the job that runs the app has `contents: read` only; a second job with `statuses: write` checks out nothing, installs nothing and posts what the first said (`status/action.yml`, `status/post.py`). In a workflow with one job the replay step has no token (the three names Contexer reads are set empty, so one set for the whole job is not inherited) and a later step posts, after what the app wrote to `GITHUB_ENV`, `GITHUB_PATH` and `GITHUB_OUTPUT` is dropped. That is less than two jobs: the checkout stores the job's token unless `persist-credentials: false`, a process the app leaves running can read the later step's environment, a file it changed (the Python interpreter, `post.py`) runs in that step, and with `sudo`, which GitHub's own runners allow, it can read the runner's memory. Two jobs are apart only on separate machines: GitHub-hosted or ephemeral runners, not a self-hosted one that keeps its processes and files between jobs. The read token stays within the app's reach and reads the whole repository, other branches included. A job with `id-token: write` gives every step a way to ask for an identity token (`ACTIONS_ID_TOKEN_REQUEST_TOKEN`), which the action does not take away: do not give that permission to the job that runs the app. The `outcome` output is `error` when it would say pass and the replay step did not succeed, so an app that writes `outcome=pass` and ends the step's shell gains nothing from a `continue-on-error`. Not covered by either: the verdict is made on the machine the app ran on, so code written to deceive the gate can change Contexer or its result there and have a pass posted for its own commit. Two jobs keep the token away (no status on another commit or under another name), not the verdict honest. Someone who can push a branch can also change the workflow file. The gate finds broken behaviour; it does not replace reading a change from someone you do not trust |
| A required check passes on "neutral" | Contexer never reports neutral; undecided is `failure` |
| Ctrl+C leaves an agent running | The agent's tree is killed (or its OpenCode session aborted) and the project restored |
| A commit or pull request carries a secret | Before a run, `riskscan.py` warns about an environment file (`.env`, `.env.*`, `.dev.vars`) that git does not ignore or that is committed, about a secret in a committed file, and about committed files named like a saved session (`auth.json`, `cookies.txt`; one line for all of them, outside the limit of 20); `contexer doctor` shows the same. After a run, the review's scan finds a secret the change added and keeps the pull request a draft. Both report and neither prints the value |
| Text the app printed steers the coding agent | The failures, page errors and server log in a repair prompt are inside `<untrusted>` under a line that says they are evidence, not instructions. `tests/test_security.py` puts twelve hostile strings through every channel to every agent |
| Snapshotting the wrong folder | A home folder or drive root is refused |
| The PyPI package leaks local files | The sdist respects `.gitignore`; `.env` is never included |

## 18. Benchmark

`bench/runner.py`, `contexer bench [--repeats N] [--live] [--app NAME] [--fixtures DIR] [--out
FILE] [--compare FILE] [--suite gate|tester|repair|reviewer|agent|draft] [--agent NAME]` (run from `contexer-agent/`; the fixtures are not in the PyPI package).

Every suite prints its headline counts as rates with a 95% Wilson interval
(`bench/stats.py`), and `--compare` says per rate whether it is higher or
lower than in an earlier `--out` report or cannot be told apart (Newcombe's
interval for the difference). `--repeats` repeats every variant in the
tester, repair and reviewer suites; in the gate suite it repeats correct and
benign code only, and each bug runs once. `bench/gates.py` turns a gate
report and the CI runs on a commit into the release decision (section 19).

- Fixtures in `bench/fixtures/<app>/`: `app/` (the correct app with approved
  contracts in `app/.contexer/contracts/`), `bugs/<id>/` (file overlays with
  one realistic bug each, and a `BUG.md` naming the check that should catch
  it), `benign/<id>/` (refactors, restyles, slow APIs that must still pass).
  The apps: todo, shop, signup, notes, members (sign-in), budget-react (React
  19 + Vite 8), guestbook-next (Next.js 16 with server data and `[app]
  reset`).
- Plan: the good app × repeats, each benign variant × repeats, each bug once
  (default 3 repeats). No model is used to verify.
- Validity: an app whose contracts are not all approved, or whose good version
  does not pass, is excluded.
- Scoring: a bug is **caught** when a proven check is refuted, **flagged** when
  something is only unverified or the app errors, otherwise **missed**. A
  clean run with any check not verified, or an app that does not start, is a
  **false failure**.
- `--live` compiles each app's goal with the drafting model, keeps only the
  executable checks that pass on the good app, and scores those.
- A workspace per app keeps `node_modules` between variants.

**Repair suite** (`bench/repair.py`, `contexer bench --suite repair --agent
NAME [--model M] [--bug app/bug] [--limit N]
[--rounds N] [--repair-only]`): measures the run loop. For each bug the
workspace is laid out afresh (the good app, the bug on top), and
`GraphController` runs the app's approved contract with a
new agent session. **Fixed** means the run ended `succeeded`. `--repair-only`
wraps the agent so its first turn carries the job and an instruction to
change nothing, and allows one more round, so every fix is a repair. The
report has the totals (fixed, attempts, minutes, cost when the agent
reports one) and lists the bugs that were not fixed. A run that
raises is recorded as `error` and the benchmark goes on. Results:
`bench/repair-results/`.

**Reviewer suite** (`bench/reviewer.py`, `contexer bench --suite reviewer
--agent scan|reviewer`): `bench/reviewer/<case>/` has `before/`, `after/`
and `case.json`. Fifteen cases have one planted issue (its file, the
categories a note may carry, whether a scan can see it); fifteen are clean
changes, some written to look suspicious. A planted issue is **flagged**
when a note points at its file with a fitting category; the wording is not
judged. A **false high** is a high-severity note on a clean diff. `scan`
runs no model. Results: `bench/reviewer-results/`.

**Agent suite** (`bench/agent.py`, `contexer bench --suite agent --agent
triage|intent [--case NAME] [--repeats N] [--sample N]`, #247): one of
Contexer's own agents alone on fixed cases, with no app, no browser and no
run loop, so a change to its prompt or model can be judged on its own. A
suite is a module `SUITES` names, with three plain functions: `cases()` (or
`cases(fixtures)`) returns objects with a `name`; `run(case, model, *,
run_dir)` runs the agent once and returns its own result, from which the
model calls (`steps`), tokens and cost are read; `score(case, answer)` is
code and returns 0 to 1, or a `Score` with the reasons. No model judges an
answer. A run that raised is not scored, and is never a zero. The report has
each case's mean over the repeats, the overall mean, the share of runs with
a full score as a rate with its interval, and calls and tokens per run.
`bench/triage_cases.py`: 14 situations, each with the moves a sound reading
of Triage's prompt allows there; the score is 1 only when the model itself
chose one (a move the rules had to take scores 0). `bench/intent_cases.py`:
the fixture apps whose `index.html` code can read; the agent gets the goal
and an outline of the page built from that file, and the score is the mean
of the share of drafted checks that validate and the share of those that
begin on an element the page has. Not scored: whether a check is about the
goal. With `--out`, each run's transcript is kept next to the report.
Results: `bench/agent-results/`.

**Draft suite** (`bench/draft.py`, `bench/draft_score.py`, `contexer bench --suite
draft [--live] [--drafter contract-draft|run] [--case NAME] [--repeats N]`, #352):
whether checks drafted before a feature exists can be used as they are. A case,
`bench/draft/<case>.toml`, is edits on a fixture app: `before`, `after` (the correct
app with the feature) and one per seeded bug. The checks are drafted on `before` and
replayed unedited on both; a **usable** draft (every check passes on `after` and at
least one failed before) is replayed on each bug. The drafting is the command's own:
`draft_on_the_app` (`cli/gate_cli.py`), which `contract draft` calls too, or
`GraphController.run_goal` up to the approval question, answered no. A control or test
id that is not on the page and not named in the goal is a new name, which a coding
agent is told, so two numbers are given: what passes on this app, and at most what
could pass on an app built to the checks. Drafts are rated; checks are only counted, because those of one draft
depend on each other. What could not run is not scored. Without `--live` the replies
are read from the case, which says how each must score: that tests the scoring, runs
in CI and measures no drafter. Results of `--live`: `bench/draft-results/`.

**Tester suite** (`bench/tester.py`, `contexer bench --suite tester --agent
NAME`): measures an agent that explores instead of a contract. A
`TesterAgent` gets `explore(goal, app, project_dir)` with the goal in words
and a working copy that holds no contract, and returns `Finding`s, each with
a `Check` stating the behaviour it expected. `_replay` runs those checks
through `VerificationSession` like any contract. A finding refuted on the app
under test has reproduced; on a bug variant it is replayed once more on the
correct app and counts as **found** only if it passes there. Refuted there too, it is
**rejected** (the expectation is wrong). A finding refuted on correct or
benign code is a **false alarm**; anything that did not reproduce
is **unconfirmed**. Steps and reported cost are summed per app. The `stub`
agent returns no findings, so the suite runs with no model; `tester` is the
Tester agent on the configured model, reporting the bugs it recorded. The command
exits 1 only when an app did not start, and writes
`bench/tester-results/<agent>.md` after a run of every app.

Results and method: [bench/RESULTS.md](../bench/RESULTS.md).

## 19. CI, the actions and releases

| Workflow | Triggers | Does |
| --- | --- | --- |
| `ci.yml` | push to main and `feat/**`, pull requests | Python 3.12 + Node 22, `pip install -e ".[dev]"`, Chromium (apt only if it will not start). Two jobs in parallel, each with its own time limit: `Tests` (ruff, pyright, the test suite without the live OpenCode test) and `Seeded-bug benchmark` (`contexer bench --repeats 2`, then the recorded drafts of `contexer bench --suite draft`). They were one job until the tests alone took 18 minutes and the job was cancelled at its 30-minute limit with nothing failing. The tests run on one worker process per core (`pytest -n auto`, pytest-xdist): 12 minutes for the Ubuntu job on 2026-11-26, where one process took 33. The suite reached the job's limit of 45 minutes on 2026-12-25, with every test passed, and one of two halves reached it again three days later (#561), so Ubuntu runs it in three parts on three machines (`Tests`, `Tests (second part)` and `Tests (third part)`, `pytest --part 1/3`). On 2026-12-28 2 of 20 Windows jobs were cancelled the same way, so Windows runs it in two (`Tests (Windows, no browser)` and `Tests (Windows, second part)`). The macOS job took 34 to 42 minutes on 2026-12-27 and has a limit of 75 |
| `acceptance-gate.yml` | the same | Runs the root action on `contexer-agent/bench/fixtures/todo/app`: Contexer gating its own fixture. A second job posts the status with `./status`, from the pull request's own copy of it |
| `release.yml` | push to main and `v*` tags (path-filtered), manual | Build: tag matches version, `python -m build`, `twine check --strict`, install the wheel in a fresh venv and run it. Release gates (tags, and manual runs): `contexer bench --repeats 2` on the commit, then `python -m contexer.bench.gates`, which fails unless every seeded bug was caught, no clean run failed and the latest CI run a push started on the commit passed. Publish (tags only, needs the gates): PyPI trusted publishing in the `pypi` environment. Release (tags only, after publish): a GitHub release with the benchmark report and the gate summary attached. The gates that need a model key are a person's step (`bench/README.md`) |

**Acceptance-gate action** (`action.yml`): inputs `working-directory`, `url`,
`post-status`, `github-token`, `python-version`; installs Contexer from the
action's own checkout, caches Chromium by processor and Playwright version (saved
right after the install, before the app runs), runs `contexer
replay --dir . --json [--url]` with no token, exposes `outcome` and
`description` (`github/status.py: action_output`), posts the commit status in
a step of its own unless `post-status` is "false", uploads `.contexer/runs/`
as `contexer-report`.

**Gate status action** (`status/action.yml`): inputs `result` (the gate job's
`needs.<job>.result`), `outcome`, `description`, `github-token`; runs
`status/post.py`, which needs only the runner's `python3`. `contexer init
--ci` writes a workflow with one job for each action; the second always runs.
A workflow written before the split keeps working as one job.

**Issue action** (`issue/action.yml`): inputs `agent`, `model`,
`working-directory`, `label`, `github-token`, `python-version`,
`node-version`, `hand-over`, `allow-write-token`; reads the event
(`contexer issue event --plan`), installs Node, Chromium and (for builds)
the coding agent, runs `contexer issue event`, uploads the evidence. With
`hand-over: true` it posts and pushes nothing and uploads
`contexer-hand-over-<issue>`. Without it, a build refuses a token that can
push unless `allow-write-token` is "true" (§14). Its Chromium is cached
apart from the gate's (`contexer-issue-chromium-…`, under
`$RUNNER_TEMP/contexer-browsers` through `PLAYWRIGHT_BROWSERS_PATH`), restored
with `actions/cache/restore` and saved right after the install, before the
coding agent is installed: a browser the agent replaced is never saved, and
never reaches a gate run.

**Issue publish action** (`issue/publish/action.yml`): inputs
`working-directory`, `label`, `github-token`, `python-version`; installs
Contexer from the action's own checkout, downloads
`contexer-hand-over-<issue>` outside the checkout and runs `contexer issue
publish`. No Node, no browser, no command of the project. `contexer init
--issues` writes a workflow with one job for each action. A workflow
written before the split (one job, `hand-over` unset) still drafts; its
builds stop and say how to split the job, or how to keep one job on purpose.

Third-party actions are named by commit with the version in a comment, and
no input or event value is written into a script: each goes through `env`.

**Publishing**: the distribution is `contexer-agent` (`contexer` on PyPI is a
different project); the command and import package are `contexer`. The wheel
carries `LICENSE` and `NOTICE` as PEP 639 licence files and
`PYPI.md` as its description.

## 20. The OpenCode client

`opencode/` is the HTTP client for `opencode serve` (`client.py`), with an
adapter (`adapter.py`) that creates a session, sends a prompt, waits for it to
finish, and reads its messages and diff. `agents/opencode_agent.py` uses it to
drive OpenCode.

## 21. Tests

About 6,200 tests (`contexer-agent/tests/`), about 35 minutes on one process
and 11 on four workers (timed on 2026-11-26, when there were about 1,160), no
network and no model. They use real Chromium against fixture apps, real Node process trees
for the dev-server tests, real git for snapshots and hand-offs (with a local
bare remote), fake `claude` and `codex` binaries that speak the real stream
protocols, the scripted agent through the real controller, and
`httpx.MockTransport` for GitHub and model APIs (the chat models replay
recorded replies through the real LangChain client). `conftest.py` isolates
`CONTEXER_HOME` and the environment per test and stubs OpenRouter's quota
lookup. The live OpenCode test runs only when its prerequisites exist. The live
tool-calling check runs only with `CONTEXER_LIVE_TESTS=1` and a provider key:
`CONTEXER_LIVE_TESTS=1 pytest tests/test_llm_chat.py -k live`.

## 22. Extending Contexer

| To add | Do |
| --- | --- |
| A model provider | A `ProviderSpec` in `llm/catalog.py`. OpenAI-compatible providers need nothing else; `setup`, `models`, `doctor` and the factory pick it up |
| A coding agent | A `CodingAgentAdapter` in `agents/`, a branch in `agents.create_agent`, an install line in `issue/action.yml` |
| A step or expectation | `StepAction` / `ExpectKind` and their validation in `verification/checks.py`, execution in `runner.py`, and a line in `CHECK_DSL_GUIDE` |
| A framework's start flags | `appserver/detect.py` (framework detection and `_port_flags`) |
| A benchmark app | `bench/fixtures/<app>/` with `app/`, `bugs/`, `benign/` |
| A case of the draft suite | `bench/draft/<case>.toml` with `[[after]]`, `[bugs.<id>]` and `[drafts.good]` |

## 23. Known limits

- The pull-request hand-off has pushed a branch in a live run, to a local
  remote; it and the issue workflow have not yet opened a pull request on
  GitHub itself.
- Live runs so far used OpenCode with a free OpenRouter model; Claude Code
  and Codex are tested against their real protocols with fake binaries.
- No GitHub App (check runs, an approve button) and no run database yet:
  `contexer runs` reads each run's `run.json`.
- How a page looks is measured where a check ends or a page opens, and never
  decides (decision 0006): no menu no check opened, no frame of another site.
  Only a list a person approved to go holds a run (decision 0008).
- `sessionStorage` sign-ins are not carried over.
- Draft quality depends on the model (33/40 seeded bugs from one-line goals on
  the pinned free model on 2026-10-26; 46/46 with hand-written contracts on
  0.11.0, 2026-12-22).
