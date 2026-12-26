# 0005: An earlier check that was already failing warns and does not fail a run

## Status

Accepted on 2026-11-27. Chosen by the maintainer's assistant as the option
that is easy to reverse; the owner has not confirmed it.

## Context

A run replays every approved contract, not only the one being built. Before
2026-11-27 a failing check of an earlier contract failed the run whoever
broke it. The coding agent was then sent to repair something its change had
not touched, and a project with one old broken check could not finish any
run.

## Decision

A run replays the other approved contracts once before the coding agent's
first turn (`graph/nodes.py: baseline`).

- A check that passed then and fails after an attempt is a **regression**.
  It fails the run, goes first in the repair prompt, and is reported with
  the attempt that broke it.
- A check that already failed then is **stale**. It does not fail the run
  and is not sent to the coding agent. It is listed as not proven on every
  verdict, in `run.json`, in the report and in the pull request, and the
  last line of the run counts them (`gate/decision.py: decide`).
- A check that failed then, of a contract known to have never passed, is
  neither: it was never delivered (#319, added 2026-12-24). It is said once
  and left out. The checks of such a contract that passed then are earlier
  checks like any other (`graph/facts.py: take_up`).
- `contexer verify`, `contexer replay`, the MCP server and the stop hook
  have no baseline. There a failing approved check fails, as before.

Changed on 2026-12-24 (#370): a check that passed then and fails now is a
regression only when the code as it was found does not fail it in the same
way with the data as it is now. The run asks that once for a check, before
it asks for a repair or undoes an attempt because of it
(`graph/found_code.py`). A check that fails there too is **not judged**: out
of the verdict as a stale one is, named, and not proven. One that could not
be asked stays a regression.

That it fails on both codes does not say why: a migration in the change that
forgets a page does that, and so do rows the checks stored. Code cannot tell
them apart, so a person decides, always. The attempt that proved the goal is
kept, the run ends Needs human, and the pull request is a draft with the check
at the top.

The next run finds that check failing before its first turn, so it is stale
there and the run can succeed beside it. Its pull request is a draft all the
same, and says which run left the check to a person and that nobody has
settled it. Otherwise running again would be the way around the rule. It is
settled when a later run sees the check pass before its first turn, or when
somebody removes it. A pass in a run's own work does not settle it for the runs
after it, as that work may never be merged; that run's own pull request is an
ordinary one.

## Alternatives considered

- **Keep failing the run.** Honest and simple. Rejected for a run: it makes
  the agent responsible for a state it did not create.
- **Open the pull request as a draft when a check is stale.** Not chosen,
  and cheap to add: the body already has its own heading for them. Chosen on
  2026-12-25 for one kind: a check an earlier run left to a person (above).
- **Let the run succeed when a count is seen to grow on both codes** (#370),
  since the replays then store what is counted. Built three times, each time
  narrower, and rejected: a form that now stores two rows for one submit gives
  3 and 5 on the change and 6 and 7 on the code as it was found. "Succeeded"
  on a wrong app is worse than one more question, and the run of #370 never
  needed it.

## Consequences

- A run with other approved contracts costs one more replay of their
  checks.
- A run can end as succeeded beside an approved check that does not hold.
  Every place that shows a result has to say so, and a new place that shows
  results has to as well.
- A check the change broke that fails in the same way on the code as it was
  found is named as not judged and not repaired. A migration is the likeliest
  way. The run ends Needs human beside it.
- Rows that Contexer's own checks left end a run Needs human too, though
  nothing is wrong with the app. A project avoids that with `[app] reset`.
- The next run finds such a check failing before its first turn. It is stale
  there, and named as not judged since the run that could not judge it, for
  as long as that run's folder is there. In a new checkout or in CI nothing is
  known of it, and the pull request of a run there is an ordinary one.
- A check that fails at the baseline only because it is flaky stays stale
  for the whole run.
