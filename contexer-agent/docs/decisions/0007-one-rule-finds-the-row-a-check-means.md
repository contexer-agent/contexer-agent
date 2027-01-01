# 0007: One rule finds the row a check means, and "the page does not tell" is an answer

## Status

Accepted on 2026-12-24 (#350, #351). Since 2027-01-01 the check language asks
it, as the `item` of a `within` (#437). A list item, table row or article that is
named by its role is still found by its role and heading.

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
was loading, on another page or not in sight. A second attack, on the rule as it
was then, found it false on 1 of 72 pages written without looking at the rule,
and on 45 of 61 written against it, all in ordinary markup. Each kind it found has
its pages in `tests/row_attacks.py` and `tests/row_steps.py`.

## Decision

`verification/rows.js` holds one rule for "the row named X under the heading
Y". The draft, the look at a draft before approval and every replay are to ask
that one script, so they cannot disagree.

A list is one block drawn again and again, so a row is known by the blocks like
it beside it. The rule has three answers: yes, no, and *the page does not
tell*. Each of the first two needs evidence of its own:

| Told | Only when |
| --- | --- |
| This is the row | One heading in sight says Y and is the last before it, nothing between them may begin another list, X is the first thing the row says, and no second row may say X |
| This is in the row | It is in the smallest block around X that has another beside it which *may* be a row, and no second name is in that block |
| This is not in the row | It is in a block that *surely* is another row of the same template, in a list that holds nothing but rows |
| There is no such row | The list is there, all of it, holds nothing but rows, none of them a group of rows, no line or picture of it says X, and no control beside it may bring more rows |

Everything else is not told. That never passes a check and never starts a
repair: a person decides.

A step changes the page, and then the rows beside this one are the evidence. So
an answer that finds a row comes with the names of its list, and the caller
gives them back with the next question (`RowName.after`):

| Told after a step | Only when |
| --- | --- |
| The row is gone | All the other rows are there, in their order, nothing else came, and the controls beside the list are set as they were |
| This is another row, though in another state, and no other list between the heading and this row | This row was found with only sure rows beside it, and the same names are there, in any order, with nothing else. No block there has a control that says this row's name |
| This form is the row | It stands between the same rows as the row did, and a field shows the row's whole name, or a number of two digits or more that it said while no field is empty |

A name that was not there before may have pushed the row to the next page of
the list, so then neither is told.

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
- **Remembering the row's element in the page** (the first form of the memory).
  Apps draw the next row into the element of the one that was deleted, and a
  reload loses it. The names of the list are words that the caller keeps.
- **Word lists ("Add", "Next", "Loading") to tell the list's buttons from the
  row's.** They work in one language and fail without a sign in the others.
- **A model that says which block is the row.** Its answer would become proof,
  against [0001](0001-only-a-replayed-check-is-proof.md).
- **Marking the rows with attributes.** It changes the app that is tested.

## Consequences

- Many rows a person sees at once are not told: under a title that is no
  heading, in a grid with nothing around a row, behind a badge, a time or a
  label that only some rows have. A check on one needs an app that says more, or
  a person's eye.
- "There is no such row" is hardly ever told of a page on its own, because an
  "Add" button and one that brings more rows look the same. It is told after the
  row was found once.
- That the only row of a list was deleted is not told: a text for an empty list
  and one for an error look the same. A check on a delete needs a second row.
- "There is no such row" is never enough for a check alone, and is asked again
  after a reload.
- A count in a heading is no part of its name: "Saved loans (3)" is "Saved loans". A
  bare number is left out only when it is how many rows there are, for "Week 7" is a
  name. A heading that goes from "2 loans" to "1 loan" is not found again.
- A button that names its row does not make every line beside the name the
  row's: "Goal for Lions" stands in a block with the Tigers too. Only lines with
  an amount are taken for it, so a row whose texts all look alike and one of which
  has no amount is told in part (#437). One class on the name settles it.
- The rule can still be wrong where two different pages have the same markup.
  Those are listed by name as `KNOWN` in `tests/row_attacks.py`, each with its
  HTML and with what a check on such a page would do, and any other false answer
  fails the suite. What is refused is counted and never asserted, so that nobody
  turns a refusal into a guess.
- A change to the rule can change what an approved check means. The pages in
  `tests/row_pages.py`, `tests/row_attacks.py` and `tests/row_steps.py` are
  there to show it.
