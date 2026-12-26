# Milestone I: spending less on models, 2026-11-30

The plan for making a run cost less without making it worse, for Contexer's
own agents and for the coding agent it drives. Tickets are in
[tickets.md](tickets.md) under "Milestone I". This page says what was read,
what the code already does, what is missing, and in what order it is built.

The goal behind it is in [roadmap.md](roadmap.md) §1: a person with a small
or open model should get work that otherwise needs a large one. That is
only true if the harness itself is cheap to run.

## 1. What was read

| Source | What it shows |
| --- | --- |
| [Don't Break the Cache](https://arxiv.org/abs/2601.06007) (Lumer et al., 2026) | Over 500 agent sessions on three providers, prompt caching cut cost by 41 to 80% and time to first token by 13 to 31%. Keeping what changes out of the cached part did better than caching everything. |
| [Context Engineering for AI Agents](https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus) (Manus, 2025) | An agent reads about 100 tokens for each one it writes, so the input price decides the bill. Keep the start of the prompt identical, only append to the conversation, never add or remove tools in the middle of a task, keep failed actions in view. |
| [Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) (Anthropic, 2025) | Clear old tool results, keep notes outside the conversation, load data when it is needed, keep tools few and their results small. |
| [Prompt caching with Azure OpenAI](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/prompt-caching) (Microsoft, 2026) | Caching is automatic from 1,024 identical leading tokens, covers messages and tool definitions, and is reported as `cached_tokens`. Before GPT-5.6 a `prompt_cache_key` routes related requests to the same cache; above about 15 requests a minute on one key some miss. |
| [Separating code reasoning and editing](https://aider.chat/2024/09/26/architect.html) (Aider, 2024) | A strong model that plans with a cheap model that edits scored 85%, the same as two costly models. |
| [FrugalGPT](https://arxiv.org/abs/2305.05176), [RouteLLM](https://www.lmsys.org/blog/2024-07-01-routellm/) | Asking a cheap model first and a strong one only when the cheap answer is not good enough keeps most of the quality for a fraction of the cost. Both need a way to judge the cheap answer. |
| Measurements of Playwright MCP ([one](https://scrolltest.medium.com/playwright-mcp-burns-114k-tokens-per-test-the-new-cli-uses-27k-heres-when-to-use-each-65dabeaac7a0), [two](https://itnext.io/why-does-playwright-mcp-use-so-many-tokens-da56b6dbd2db)) | A browser agent's cost is mostly old page snapshots that stay in the conversation: 114,000 tokens for one sign-in test. |

Two of these pull against each other. Clearing old results makes the prompt
smaller, and it also changes an earlier message, which voids the provider's
cache from that message on. A model with caching is cheapest when the
conversation is left alone; a model without it is cheapest when the
conversation is short. `CTX-6` is about that.

## 2. What Contexer already does

Read from the code on 2026-11-30 (`src/contexer/`).

| Practice | State |
| --- | --- |
| A stable start of the prompt | Done. No prompt holds a time, a run id or per-step state; what changes per run is in the first user message; tools are bound once in a fixed order (`crew/base.py`, `browser/tools.py`). |
| Small tool results | Done. A page snapshot is at most 4,000 characters, any tool result at most 20,000, a screenshot is saved and never sent (`observer/playwright.py`, `crew/base.py`). |
| Old results cleared | Done at 60% of the model's window (`crew/base.py: _drop_old_results`, `CTX-3`). How often it then rewrites the conversation is not known (`CTX-6`). |
| Cache markers | Anthropic only (`llm/chat.py`). OpenAI and Azure got no `prompt_cache_key` and nothing was measured live (`COST-2`); both since done (`COST-6`, `COST-7`). |
| Cached tokens counted | In the transcript and the trace, and priced when the model's record has a cached price. Not in `run.json`; the project's rate pair has no cached rate; a cache write is priced as input. |
| A model per agent | Done (`[agents.<name>]`, `MOD-5`). No setting for how hard a model thinks. |
| A stronger model only when needed | Not built. The coding agent has one model for the whole run. |
| A planner apart from the coder | Done (`BRIEF-1`). Not measured with a cheap coder (`BRIEF-2`, `EVAL-2`). |
| The coding agent keeps its session | Done: a repair resumes the session unless it repeated itself or was undone (`graph/nodes.py`). Since 2026-12-10 also unless the session costs more to continue than a fresh one to start (section 7). |
| Work skipped when nothing changed | `contexer test --again` replays with no model. `contexer test` always runs the Intent agent. |

## 3. What is built, in order

| Order | Ticket | What changes | Why this place |
| --- | --- | --- | --- |
| 1 | `COST-5` | Cached tokens and the model's name in `run.json`; the cached share in `runs --stats` | Nothing else can be judged without it |
| 2 | `COST-6` | A cache key on OpenAI and Azure; a cached rate beside the rate pair; cache writes priced | The largest saving the sources measured, and a small change |
| 3 | `CTX-6` | Old results are cleared in one step, down to a lower mark, and each clearing is recorded | Keeps `COST-6` from being undone at every step |
| 4 | `MOD-6` | `effort` per agent | The cheapest lever after caching: the same model and cache, fewer tokens |
| 5 | `COST-7` | One live measurement on Azure: cached share and tokens per agent | Closes the open line of `COST-2` and decides `COST-8` |
| 6 | `MOD-7` | A second, stronger coding model for the checks the first could not pass | The lever the goal depends on; the proof rule already says when the cheap model failed |
| 7 | `EVAL-4` | A fixed benchmark sample; cost and tokens in every comparison | Makes `EVAL-1` and `EVAL-2` affordable to repeat |
| 8 | `COST-8` | The Intent result reused when nothing changed | Built only if `COST-7` shows the Intent agent takes a tenth of a run or more |
| later | `MOD-8` | A recommended model for each agent | Needs `EVAL-1`, which needs the owner's deployments |

Each ticket: tests first and seen failing, then the change, lint, type
checks and the full suite in CI, then one pull request.

### State, 2026-11-30

| Ticket | State |
| --- | --- |
| `COST-5`, `COST-6`, `CTX-6`, `MOD-6`, `MOD-7`, `EVAL-4` | Built, each with what is still open in [tickets.md](tickets.md) |
| `COST-7` | Done: 92% and 93% of a run's input read from the cache on Azure `gpt-5.4` ([results](../../bench/RESULTS.md)) |
| `COST-8` | Closed without building: the Intent agent is 2% of a run |
| `MOD-8` | Waits for `EVAL-1`, which waits for the small and open models to be deployed |

What the measurement changed in the plan: the saving from the cache is
already there for a model that has one, so the next gain is not in
Contexer's own agents on such a model. It is in the coding agent's model
(`MOD-7`, to be measured by `EVAL-2`) and in models with no cache, where
nothing here has been measured yet.

## 4. What this does not do

- **No model answers are cached by meaning.** A stored answer returned for a
  similar question is wrong too often for a tool whose claim is proof.
- **No batch interface.** Half price for a day's wait suits offline jobs; an
  agent's next step needs the last one's answer.
- **No router that guesses difficulty.** `MOD-7` escalates on a failed check,
  which code observes. Nothing predicts.
- **No claim of a saving before `COST-7` and `EVAL-2` have measured one.**

## 5. Limits on spending while building this

- Live runs use the owner's Azure deployment only, and each live step states
  its cost before it runs.
- `COST-7` is one Tester run and one repeat of it: under $2.
- A benchmark is run on a sample first (`EVAL-4`), never the full suite
  without saying what it will cost.

## 6. Readers that converge, 2026-12-09

Issue #241, step 4. Nothing in sections 2 and 3 is changed by it: the
start of each prompt, the cache key and the clearing of old results
(`_drop_old_results`) are as they were.

**What was measured before** (four recorded runs on a real repository,
2026-12-02 and -03): the Planner used all 12 of its steps in three of
four runs, 140k to 214k input tokens a run, the largest call 29k; the
Reviewer made 6 to 12 calls and used 88k to 196k. Output was 1k to 3k. On
a small app the Planner needs 3 calls and 8k. The cached share on Azure
`gpt-5.4` made this cheap there (section 3); on a model or a route with
no cache all of it is paid in full.

| Change | Before | Now |
| --- | --- | --- |
| The Planner's first message | The framework and ten file names in the order of the alphabet | The same, and a map of the repository ranked for the goal and the checks: paths, the length and top-level names of the first twelve files, the folders of the rest; 4,000 characters at most (`workflow/repomap.py`) |
| `read_file` with no `lines` | 200 lines, then `... N more line(s)` | 100 lines (never less; up to 20 more when that ends the file), then one line with the range, the total and the call for the next window. The cap is 400 as before |
| `grep` | Up to 60 matches of 300 characters | 20 matches of 160 characters around the match; `limit` asks for up to 60; a cut search says how many more there are and to narrow the pattern |
| When the Planner stops reading | Its step cap (12) | The cap, or 50,000 tokens carried by its calls (`PLANNER_HAND_IN_TOKENS`) |
| When the Reviewer stops reading | Its step cap (12) | The cap, or 60,000 tokens (`REVIEWER_HAND_IN_TOKENS`) |
| The two prompts | Nothing on how to read | Ask for the reads already known to be needed in one reply; the new text is after the first paragraphs and the tool list |

The read tools are shared (`crew/readtools.py`), so the Diagnoser and the
Prover get the same windows and matches. They got no new mark: the Prover
has its own (24,000), the Diagnoser has only its step cap.

**Why these marks.** A run past its mark makes one more call. With calls
that grow to the 29k measured, the Planner passes 50,000 after six to
eight calls and ends at 70k to 85k, against 140k to 214k. The Reviewer's
first message holds the diff (30,000 characters at most), so its calls
start larger: at 60,000 a run of 12 calls ends near 85k against 196k, and
the run of 6 calls (88k) loses one call at most. The small run is a
sixth of the lower mark. These are sums over the figures above, not a
replay of the recorded runs.

**Not measured live.** No model was called for this change. What the
numbers above do not say: how many steps a model saves with the map in
front of it, whether it asks for several reads in one reply when told
to, whether a 100-line window makes it ask twice where it asked once,
and whether a Planner or a Reviewer that hands in at its mark writes a
worse brief or misses a note. The saving is claimed when the fixed
sample of #241 (step 2) has run before and after: model calls, fresh and
cached input, the largest call, and the same checks proven.

## 7. A repair where it is cheapest, 2026-12-10

Issue #241, step 5. Until now a repair continued the coding agent's
session unless the same failure came back or the attempt was undone. A
session that is continued remembers what it read and tried, and every
model call of the repair carries that history again: cheap while the
provider reads it from its cache, paid in full once the cache has gone
cold.

**What is recorded.** For every coding turn, in `run.json`, in the
`agent-done` event and so in `trace.jsonl`:

| Field | What it is |
| --- | --- |
| `attempts[].agent.first_call` | The turn's first model call on its own: `input` (sent fresh), `cache_read`, `cache_write`, `output` |
| `attempts[].agent.last_call` | Its last model call, the same way: what the session holds when the turn ends |
| `attempts[].idle_seconds` | Seconds between the end of the session's turn before and the start of this one; null for a turn that started a session |

OpenCode and Claude Code report their counts call by call, so the run
keeps the first and the last (`agents/base.py: CallWatch`). Codex reports
one count for a turn: both are null, and the rule below is not applied.

**The rule** (`crew/session_cost.py: session_choice`), from four numbers:
`fixed`, the tokens of the first model call of the session (the agent's
own prompt, its tools and the job: what a fresh session pays again);
`history`, what the session's last call carried and wrote beyond that;
the seconds since its last turn ended; and whether that turn read
anything from a cache.

| The session is | When | Constant |
| --- | --- | --- |
| Dropped for a fresh one | `history` is more than 3 times `fixed`, warm cache or not | `HISTORY_OUTGROWN = 3.0` |
| Dropped for a fresh one | the cache is cold and `history` is more than `fixed` | `HISTORY_LARGE = 1.0` |
| Continued | otherwise | |

The cache is taken to be cold after 300 seconds without a call
(`CACHE_LIFETIME_SECONDS`), or at once when the last turn made two or
more calls and read nothing from a cache (a route with none). A history
under 20,000 tokens is never dropped (`HISTORY_WORTH_DROPPING`): a fresh
session reads the files again, and with a lean agent (`fixed` about 6.5k)
three times the fixed cost is less than that. The two earlier reasons
stand as they were, and so does everything else about the move.

The rule can only take the same session away. `legal_moves` leaves
`repair_same_session` out when the rule says fresh, so a Triage model
that asks for it is answered as for any move that is not allowed; where
the rule would continue, Triage may still start fresh. The choice is a
`strategy` line with its numbers, for a continued session too:
`Continuing the session: its history (1.3k tokens) is small next to a
request's own 26.0k, and the provider's cache is likely warm (41s since
its last model call).`

**Where the numbers come from.** One measurement (2026-12-09, OpenCode
1.4.3 on `azure/DeepSeek-V4.1-Flash-1017`, the table in #241):
a first request of about 26k tokens, and 26k read from the cache from
the third call of the turn on. The lifetime is what the providers' pages
say (five minutes at Anthropic, five to ten of inactivity at Azure
OpenAI), not something measured here. The factors 3 and 1 and the 20,000
are first guesses: no run has compared a continued repair with a fresh
one on the same failure. The time is taken when Triage decides; the
Diagnoser runs after that, so the repair's first call comes later than
the figure the rule saw.

**How to measure it.** No model was called for this change.

1. The lifetime: for the repair turns of the fixed sample (#241, step 2),
   read `idle_seconds` beside the cached share of the first call,
   `cache_read / (input + cache_read + cache_write)`:

   ```bash
   jq '.attempts[] | select(.kind == "repair" and .fresh_session == false)
       | {n, idle_seconds, first: .agent.first_call}' .contexer/runs/<run>/run.json
   ```

   The lifetime is the wait past which that share falls to nothing. A
   share near zero at a short wait means the route has no cache.
2. The factors: run the sample's failing cases twice, once with the
   session always continued (`HISTORY_OUTGROWN` and `HISTORY_LARGE` set
   very high) and once always fresh (both and `HISTORY_WORTH_DROPPING`
   set to 0), and compare for the repair turns the fresh input, the cache
   reads, the model calls and the checks proven, by `history / fixed` of
   the session when the repair began. The factor is where the fresh
   session starts to cost less with the same checks proven.

## 8. Shorter repair prompts, 2026-12-10

Issue #241, step 6. A repair prompt is small next to what the coding
agent sends by itself at every call (section 7: 26k), so this is not
where a run's tokens go. It is what the model reads to decide what to
change, and a short one that says each thing once is easier to act on.

**What it held before** (read from `controller/prompts.py`): a continued
session already got no second copy of the job, and the passing checks
were already names. What was more than a repair needs:

| What | Before | Now |
| --- | --- | --- |
| A fresh session's copy of the job | The whole contract, every step of the checks that pass too | The goal, the rules and the checks that do not pass in full; the ones that pass stay the list of names. Every check when none could run |
| The dev server's log | Its last 25 lines in every repair | Those lines when one says something went wrong (an error word, an `E...` code, a 4xx or 5xx), or when no check could run |
| What several checks saw alike | The same exception, console line and page under each check | Under the first; the others say `the same 2 error line(s) as [contract/check]` |
| One value from the page | As long as the page made it | 400 characters, then how many more there were |

Kept as they were: the line that says quoted text is evidence, the
`<untrusted>` blocks, the masking of the whole prompt, the rules and the
note about `.contexer/` in a fresh session, regressions first, the
revert and same-failure notices, and the Diagnoser's lead with the note
that a model wrote it (cause up to 800 characters, instruction up to
1,500: `crew/diagnoser.py`).

**Sizes**, in characters, on the cases in `tests/test_repair_prompt.py`
(the todo fixture's contract of seven checks, a quiet log of 16 lines, a
Diagnoser's lead of 250 characters). Divide by four for a rough count of
tokens; no tokenizer was run.

| Case | Before | Now | |
| --- | --- | --- | --- |
| One check refuted, session continued | 1,966 | 1,549 | -21% |
| One check refuted, fresh session | 5,584 | 3,463 | -38% |
| Three checks blocked on one page with one exception, continued | 4,035 | 2,674 | -34% |
| The same, fresh session | 7,653 | 4,943 | -35% |
| One check refuted and a server error in the log, continued | 2,083 | 2,083 | 0% |

The test holds each case to a size, so a prompt that grows again fails
it. The saving in a fresh session grows with the number of checks that
pass; the saving from repeats, with the number of checks that fail the
same way.

**Not measured.** Whether a model repairs as well from the shorter
prompt: no model was called. The two things that could cost a repair are
a log line that mattered and matched none of the words (the prompt then
has what the browser saw and no log), and a fresh session that would
have used the steps of a passing check to find its way. Both show on the
fixed sample of #241 (step 2) as a repair that needs one more attempt
than before, with the same checks proven in the end or not.
