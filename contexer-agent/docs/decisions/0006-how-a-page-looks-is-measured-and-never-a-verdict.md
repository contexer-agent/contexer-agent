# 0006: How a page looks is measured, compared with the app before, and never a verdict

## Status

Accepted on 2026-12-25, chosen by the maintainer's assistant. Confirmed by the owner on
2026-12-29, with one change: the default mode is `repair` and no longer `report`.

## Context

A coding agent can pass every approved check and still hand over a page that
scrolls sideways on a phone, hides the Save button, or wears a purple gradient
in an app that has none. People call the last kind "AI slop". The checks say
nothing about it: they run at 1280×800 and look for text and roles.

Three ways of judging it were tried by others and fail here:

- **A fixed list of bad looks** (no purple, no Inter, no rounded cards) is wrong
  in an app whose own style is purple with rounded cards.
- **A model that looks at a screenshot** gives another answer the next time, and
  its opinion is no proof (0001).
- **A comparison with a stored picture** fails on every change that was asked for.

## Decision

Contexer measures the pages in the browser and compares the numbers with the
same app before the change (`look/`).

- **What is measured.** The states the passed checks already end in, and the
  pages they open, at 375, 768 and 1280 px (`[look] widths`): what a person could
  not use (sideways scroll, controls cut off or covered, what sticks out of its
  card, clipped or pale text, targets under 24 px, broken images), which colours,
  fonts, sizes, corners and shadows are used, and raw facts about decoration.
- **What is reported.** Only what is new to this app. A pattern that generated
  pages are known for has a name and a sentence of its own, but only if the app
  had none of it before. There is no score.
- **What nobody can tell is said so.** A state that was never measured before
  the change is held against it only when the diff names the element. Otherwise
  the origin is `unclear`: counted, not held.
- **What lies behind a text may be read from a picture.** Style sheets do not tell what a
  text stands on when that is not around it, such as a band under a hero. The browser
  has painted both, so the colour is read from the screen, by code and on this machine:
  no picture is kept or sent for it. A text counts as pale only when at least half of it
  stands on one colour, most of it is too pale on what it stands on, it is so in the
  middle of the screen, where a person reads it, and it stays so. A layer that stays on
  the screen lies behind the whole page, not behind the first screen alone. Such a layer, or
  the page itself where it shows through, can turn with each part of the page: there a
  second look puts the text in the very middle. Its
  letters have to be in the picture; when they have the very colour of the ground, the
  browser has to say that nothing covers them. Over a photo or a strong gradient nobody
  can tell: counted as not judged, and named, so that a comparison calls such a text
  neither new nor gone. The page is scrolled for this when all else is measured, because
  scrolling loads pictures and sets off scripts, and a change is not to blame for that.
  By then the page can be another one. So a text is not judged either when its words are
  no longer those that were measured, when they are fainter than they were, or when a
  photo is on its way to where they stand. Nor is it while anything is on its way that the
  page asked its server for since it was scrolled: that can be the ground. Data gets no
  answer while a page is measured, so after a request for it no more texts are read.
- **It never decides.** No finding changes a verdict, an exit code, a pull
  request's draft state or the gate. `[look] mode = "repair"`, the default, tells a
  person and lets what is broken or looks generated start the one repair turn a review may start.
  That turn is undone when a check breaks, when it changes a protected file, or, when it was
  for the looks alone, when more is broken after it than before, and the pass before it stands.
  `"report"` only tells, and `"off"` measures nothing.
- **The coding agent is told the look first.** Its instruction names the app's own
  colours, fonts, sizes and corners as measured. Preventing is cheaper than a repair.
- **Measuring asks nothing of the app.** A page that fetches again when it is resized
  would use up the request limit the next check needs, and could change data. While
  a page is measured its own data requests are held and never sent. A page that
  shows something else until such an answer comes is measured in that state, before
  the change and after it alike.
- **Links are followed only when a person asks for it.** To open a page can change
  data. With `[look] linked_pages` or `contexer look --linked`, a few pages that the
  measured ones link to are opened too: plain links to plain words, on this machine. What
  such a page sends is held back, and one that wanted to send something is not measured.
- **What a check left behind is not the change's.** Pages that are opened after the checks
  show their data too. Without an `[app] reset`, on a page that says something else than
  before, only what the change names, or what was there and got worse, is put down to it.
- **Page text stays data.** Sentences for the coding agent hold Contexer's words
  and numbers. A control's name goes only inside the untrusted block.

## Alternatives considered

- **Make a broken page fail the run.** Not now. It would add checks nobody
  approved (0003), and false alarms on real projects are not yet counted.
- **axe-core for contrast, names and focus.** Larger coverage for 654 KB and an
  MPL-2.0 file in the wheel. Not chosen yet; the rules here are few and their
  exceptions are ours to test.
- **Replay every check at every width.** A layout that hides a control on a phone
  would fail a check for a reason nobody approved, and each run would take three
  times as long. Resizing the page that is already open takes under a second.
- **Follow links in every run.** Built, and taken back before a release: a review showed
  a run with default settings that opened a shop's "Empty cart" link and left the cart
  empty. No list of words knows every such link.
- **Take the look from an earlier run on the same files.** Built, and taken back before a
  release. It saves an app start of a few seconds. Two reviews in a row found apps whose
  pages change while their files do not, and a wrong "before" costs a repair turn.
- **Ask a model for taste, as advice.** Possible later, as a note without backing.
  It would be the first time a screenshot is sent to a model by a run.

## Consequences

- A run costs a little more time: each passed check's page is measured before its
  context closes (a minute at most in one replay), and the untouched project is
  started and opened once before the first turn.
- Open menus no check opened, frames of another site, closed shadow roots and what is
  loaded only on scrolling are not looked at. Hover, keyboard focus, dark mode and the
  app's own frames are. Pages no check opens are not, unless links are followed; the
  report names each page that was opened because of one.
- [0008](0008-a-list-a-person-approved-to-go-decides.md) narrows this for one kind of
  run: there a person approved a list of looks to go.
- The page is the coding agent's, and one that wants to look well while it is
  measured can. The measure catches carelessness; it is no guard against a liar.
- `repair` is the default, so a false alarm costs a coding turn. What was counted: 13 public
  sites, measured twice with no change between, gave no finding that was called new. How often a
  true but unwanted finding (a row of cards that fits the goal) starts a turn is not counted;
  `[look] allow` turns a rule off.
- A run has one such turn, for the looks and the review's notes together, and none with
  `--no-review`. A page that is still broken after it is in the first line of the run, among what a person
  has to read before merging, and the run succeeds all the same. That holds for what is broken only, in
  Contexer's words; what looks generated and new values stay in rows of their own.
- A place that shows review notes has to show these as measured in the browser,
  not as an opinion.
