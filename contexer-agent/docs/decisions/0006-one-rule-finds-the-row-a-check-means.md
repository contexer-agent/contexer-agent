# 0006: One rule finds the row a check means, and "the page does not tell" is an answer

## Status

Accepted on 2026-12-24. The rule is built; the check language does not use it
yet (#350, #351).

## Context

Two live drafts failed on correct apps because their checks pointed at the
wrong place or at none. In one the loans were plain `<div>` rows: the name in
one box, its "Edit" button in another, no role around both. In the other each
medicine stood in two lists. A person has one way to say what is meant on both
pages: "the row named Car loan, under Saved loans". The code had several, and
each page defeated a different one.

A place that is found wrongly is worse than one that is not found. A check
that reads the neighbour's value passes on an app that changed the wrong item.
The first form of the rule was attacked with saved pages of real sites and with
component libraries after real clicks: 7 of 155 answers it told were false, and
17 of 52 after a click. Most of them said that a row was gone while its list
was loading, on another page or not in sight.

## Decision

`verification/rows.js` holds one rule for "the row named X under the heading
Y". The draft, the look at a draft before approval and every replay are to ask
that one script, so they cannot disagree.

A list is one block drawn again and again, so a row is known by the blocks like
it beside it. The rule has three answers: yes, no, and *the page does not
tell*. Each of the first two needs evidence of its own:

| Told | Only when |
| --- | --- |
| This is the row | One heading in sight says Y and is the last before it, nothing between them may begin another list, and X is the first name the row says |
| This is in the row | It is in the smallest block around X that has another beside it which *may* be a row, and no second name is in that block |
| This is not in the row | It is in a block that *surely* is another row, in a list that holds nothing but rows |
| There is no such row | The list is there, all of it, holds nothing but rows, none of them a group of rows, and no line of it says X |

Everything else is not told. That never passes a check and never starts a
repair: a person decides.

The script is a Playwright selector engine and runs in Playwright's own world
of the page. It writes nothing to the page and the page cannot reach it.

## Alternatives considered

- **The item's role, with the heading above it** (the first answer to #350).
  Rejected: plain rows have no role, and two rules for one question drift
  apart.
- **A bound outside which nothing belongs to the row.** The first form told
  one, and "not in the row" from it. A menu drawn at the end of the page, a
  second line of a table row and a pinned column all are the row's and outside.
- **A markup signature or the neighbour's name in the contract.** Both break
  when an item is deleted or the page is restyled, and a person cannot check
  them.
- **Where things are on the screen.** It would settle some untold cases, and
  changes with the size of the window and the fonts. Of the style only what
  takes a block out of the page's flow is read: `display`, `position` and
  whether a box scrolls.
- **Word lists ("Add", "Next", "Loading") to tell the list's buttons from the
  row's.** They work in one language and fail without a sign in the others.
- **A model that says which block is the row.** Its answer would become proof,
  against [0001](0001-only-a-replayed-check-is-proof.md).
- **Marking the rows with attributes.** It changes the app that is tested.

## Consequences

- Many rows a person sees at once are not told: under a title that is no
  heading, in a grid with nothing around a row, behind a label that only some
  rows have. A check on one needs an app that says more, or a person's eye.
- "There is no such row" is told rarely. It is never enough for a check alone.
- The rule can still be wrong where two different pages have the same markup.
  Those are listed by name as `KNOWN` in `tests/row_attacks.py`, each with its
  HTML, and any other false answer fails the suite. What is refused is counted
  and never asserted, so that nobody turns a refusal into a guess.
- A change to the rule can change what an approved check means. The pages in
  `tests/row_pages.py` and `tests/row_attacks.py` are there to show it.
