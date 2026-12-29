# 0008: When a person approved a list of looks to go, what is left of it ends the run for a person

## Status

Accepted on 2026-12-25, chosen by the maintainer's assistant, and confirmed by the
owner on 2026-12-29. It narrows 0006 for one kind of run and leaves it as it is for every
other.

## Context

`contexer deslop` measures an app, lists what looks generated, strays from the
app's own style or is broken, and has the coding agent replace it with the app's
own style or a new look. 0006 says that no measurement of a look decides
anything. Under that rule such a run would end as succeeded when the coding
agent changed nothing: every check passes on an app nobody touched.

There is a difference to the runs 0006 is about. There, nobody asked for a look,
and a finding is Contexer's own opinion of a side effect. Here a person read a
numbered list, took off what may stay, and approved the rest.

The cheapest way to an empty list is to delete or hide what is on it. A page
without the section has no gradient.

The first live run with "the app's own style" had everything on the list gone and
ended as succeeded. The page had also lost its serif headings, its white cards,
its dark footer and the drawing in its hero. None of that was on the list, and
nothing said so.

## Decision

- **The list is part of the contract.** `Contract.restyle` holds what goes, the
  look that comes, and the person's own words. The approval hash covers it. A
  contract without one has the hash it always had.
- **What stays is ordinary checks.** Code makes them from the untouched pages:
  each opens without errors and still shows its main heading and controls. Each
  was seen to pass on the untouched app before anybody was asked. They, and
  the project's earlier checks, decide what they decide in every run. No model
  writes or judges them.
- **Something approved to go is still there, or its page was not measured again:
  the run ends `needs_human`.** It is not `succeeded` and not `failed_checks`:
  the checks passed, and the work is kept. A pull request is a draft. A look
  decides something here and in the next three points only, and it can only make
  an ending more careful. No look turns a failing check into a pass.
- **Gone is gone at widths nobody could know.** The usual three stand in
  `contexer.toml`, where a coding agent can read them, and a review got a pass
  with a gradient kept for every other width. So the approved pages of an attempt
  that passed are opened once more at four widths drawn by chance, one from each of
  four ranges that join: 320 to 480, 481 to 800, 801 to 1300 and 1301 to 2560 px.
  Half of the draws are the width of a real device, so 390 or 1920 px comes up often
  and never for certain. The repair turn may be told; the next attempt gets others.
  - **Nothing is opened at such a width before an attempt has passed.** An app can
    see how wide its window is and write it down. A first design measured the
    untouched pages at these widths too, and an app that asks for a picture in the
    size of the window had them in its log before the coding agent began. So they are
    drawn when the attempt is looked at, and nobody knows then what the app always had
    there.
  - **Each page is opened anew for each of them**, in a window that has the width from
    the start. A page can listen for a new size, and one that hid its gradient then
    got a pass.
  - **Where something of the kind is there, the app as it was found is asked.** Its
    files are put into the project for a moment, only those pages are opened at only
    those widths, and the attempt's files are put back. That is what is done for an
    earlier check that fails (0005), by the same code. A first design read the diff
    instead. A build gives an element another class than the one somebody wrote, so
    the approved gradient was called something else and the run succeeded with it on
    every large screen; and an added `<div>` in a template was taken for a rule about
    every `div`.
  - **Its answer counts only when it is the app the list was made from.** What no
    snapshot holds stays as the change left it: `dist/`, `.next`, a block in an ignored
    `site.db`. Two runs compared the attempt with itself and succeeded with the approved
    gradient on every large screen. So each page is also opened at a usual width where
    something approved was seen on it before the change, and has to show it there under
    its exact name: all of it that is of the kind in question, at a second width where one
    does not show it all. Not the rest of the list: a pale "Saved just now" says something
    else a minute later. A page that does not was not asked, and that is for a person. So is a page that shows it only
    now and then, and an attempt that changed no file a snapshot holds.
  - **What the untouched app did not have there is *still there***: the change brought
    it, or it is the approved one under another name. So is what it had there and is on
    the list. Both start the repair turn. The untouched app is the build the list was
    made from, so its elements are known by their exact names, and those of now are
    paired with them as in any look, which leaves out the hashes of a build. One that has
    another name at that width in the untouched app too, because a script adds a class, is
    known by its id, its words or a class of its own. With only a hash or a class such as
    `card` to go by nobody can say: `needs_human`.
  - **What the app had there and nobody was asked about is one line for the person and
    no more.** The line says what was seen, that it is there with the files from before the
    change too, and not that the app always had it. An aside that begins at 1400 px is on no list, and a run once told the
    coding agent that a person had approved its gradient to go. What a person kept at the
    usual widths is not said again. Elements that nothing tells apart are counted: as many
    as the app had there beyond those of the list are its own. With fewer of them left than
    it had, nobody can say which one went: `needs_human`.
  - **When the app as it was found cannot be asked it is for a person: `needs_human`.**
    It runs at `--url`, it does not start, it is not the app of the list, or a page was not
    measured there. The sentence says which. What is there may be the approved one, moved
    or renamed, or the app's own, so no coding turn is started for it. An approved element
    that is just as it was, and has a name, an id or a class of its own, is still there all
    the same.
  - After a resume the same rules hold. It starts the app for this, as for a replay. A
    kill while the app as it was found is asked leaves what 0005 describes, and a resume
    puts the files of the attempt back first.
  - **A page that was not measured there is not known to be done: `needs_human`.** It
    is the rule of the usual widths. Such a page is opened once more first, alone
    and with more time, so that a busy machine is not the reason.
  - Not asked there: sizes of text, because one that grows with the screen has another
    at every width; and what is broken for want of room below the range that holds the
    project's own narrowest width, because an app with `widths = [1280]` says that it
    is not made for a phone.
- **A look that was chosen has to come.** With the slop gone and nothing in its
  place every check passes on a grey page. The pages are compared with the look
  that was approved: `needs_human` when none of them stands on its ground, or
  none has most of its headings, weighed by their size, in its font. It starts the
  one repair. A small difference in colour and any font its stack names are it. An
  accent that is on no page, and a page that others left behind, are said and decide
  nothing. A value the chosen look names is never called a stray after the change,
  however near it is to another of its values.
- **In the app's own style, the rest stays as it is.** The person chose to keep
  the app's look, so a change that is not on the list is a fault. The pages are
  compared with those from before: the font of the headings and of the text, the
  size of a heading that says the same (more than 15 percent), the colours that
  the page, its sections and its panels stand on, the corners of its boxes (more
  than 2 px), and the pictures. What the list
  is about may change. For a colour or a font that is the whole list and not the
  part of it on that page: pages share a stylesheet. A change starts the one
  repair.
  - **A page that has nothing on the list** may lose a purple tint it stood on only
    together with a page whose purple was to go, when both stood on the same and
    stand on the same now. Otherwise nobody can say what took it away: that is said,
    starts no turn and decides nothing. A tint without its purple is about as light
    as with it, so a lilac page that is black now has another look, and that is the
    next point. Its sections and panels may go the same way, and are said otherwise.
    They decide nothing, whatever they have become.
  - **`needs_human`** when most of the headings, weighed by their size, have
    another font, or the page itself stands on another colour. That is what an app
    is recognised by. After it "the app's own style" is not true, and only a
    person can say whether they take it all the same.
  - **`needs_human`** also when nobody can say: a page was not read before the
    change or after it, or it stood on one colour and stands on a picture or a
    gradient now. Not known is not kept.
  - **A note** for anything else. One panel in another colour or one smaller
    heading can be a consequence of what was approved, and the thresholds are
    ours: too weak a ground to take a pass away.
- **A picture or a drawing that is gone is a note with any look.** It holds the
  pull request as a draft, as a lost text does, because it is content.
- **So is a mark that told one item of a list from another.** A live run took the
  coloured edge of the urgent notes with the rest of the old look. Every text was
  there, and nobody could see which notes were urgent. That was on a page nobody had
  opened, so it is read from the change (`look/marks.py`): a value of an item that
  chose a class or a style, and that stands only where nobody sees it any more. In doubt
  it is there still: a false alarm costs a coding turn. It starts the one repair, which
  is undone like any other when the pages are worse after it, and decides nothing. Linked
  pages nobody opened are named at the end, because the change may have been to them.
- **One repair, as for any review.** What is left starts the one repair turn a
  review may start, within the same limits, and the turn is undone when a check
  breaks, when the app lost more of its own look or of the chosen one, or when
  more of the list is left after it than before. The look counts first: a repair
  that brings it back is kept even with more of the list, or more that is broken,
  on the pages. Both are said, and what is left of the list still makes it
  `needs_human`. Only what was seen both times is compared. A page that was too
  slow is opened again first, and one that stays unknown counts for neither side:
  a slow machine is no reason to throw a good repair away.
- **A measurement counts only from the process that made it.** The run's folder is
  in the project, and the coding agent can write there. What was measured is kept
  in memory. Its file is for people and for a resume, and a resume takes it only
  when its SHA-256 is the one in the run's record outside the project. The coding
  agent runs as you, so one that sets out to can change that record too: this
  stops a file planted in the project, for a run that is resumed.
- **Texts are compared, and that is a note.** The words a person could read on a
  page before are looked for after. One that is gone, or hidden, starts the
  repair and holds the pull request as a draft. It decides nothing, because a page may say
  something else each time it is opened. On a page that was opened only after the checks
  had changed the app's data, with no `[app] reset` to put it back, a text can be gone
  for that: it is said, and starts no repair. Nor does a pale text there that the page
  did not say before.
- **A text that is new is said, and only a person can judge it.** A coding agent that
  had everything of the list gone wrote sentences of its own, and nothing said so. No
  program can tell whether "Trusted by 10,000 nurses" is true, so it is one low note for
  each page. It starts no repair and changes no ending. New is a text whose words the page
  did not say before and that every opening shows; the page is opened once more for that.
  One that moved, was split or only counts is not, so a claim that got another number is
  not found. Nor is one without a word, such as five stars, one that a style sheet writes
  (`content:`), one inside a picture, and one that is shown only on a phone. On a page that was opened only after the checks had changed the app's data
  nothing is called new.
- **A page that cannot be read again is said to be one.** What it lost is not
  known. Silence would reward a page that breaks the reading.
- **Nothing is spent when nothing can be shown.** With no page to measure, or
  nothing of the list left on the pages, the run stops before the first turn. A
  page whose names nothing can hold on to gets no check, and so nothing goes from
  it. With `--yes`, words for a look that no model read are refused: nobody would
  see that the look is not from them.
- **What nobody may have read is checked again.** A contract is a file. Its look
  goes through the same rules when it is approved as when it was offered: every
  text can be read, and what can be used, a text and the colours of a state are
  told from each other.
- **What is said to the coding agent.** Contexer's sentences, values that code
  checked, and the person's own words. The names of elements go only inside the
  untrusted block. A model's name for a look, and its idea, are never sent on.
  For the app's own style the values are told by what has them, as a place to
  take a replacement from. As a table to follow, the coding agent pressed the
  whole page into them.

## Alternatives considered

- **Keep 0006 whole and only print what is left.** The run would be green with
  the approved work not done. People and scripts read the exit code.
- **Make each item a check that fails the run.** A new kind of check that depends
  on thresholds of ours. A miss would read as proven, and a false alarm would
  block a merge gate. `needs_human` asks for a look instead.
- **Compare the number of visible elements.** A restyle may merge or split boxes
  without losing anything. Texts and the names of controls are what a person
  would miss.
- **Compare pictures.** They are meant to differ. Both are kept for the person.
- **Let a model judge the result.** Its opinion is no proof (0001).

## Consequences

- "8 of 9 things approved to go are gone" is about what was measured. It does
  not say that the page looks good, and nothing here promises that.
- A false alarm costs a repair turn and a person's look, not a failed build. The
  person can take the number off the list, or put the rule in `[look] allow`.
- An icon under 48 px, an order of sections and a behaviour that no check covers
  can be lost without being noticed. So can a picture that is only see-through:
  pages fade things in. The report shows the pages before and after.
- What the app's own look and a chosen one are recognised by is compared at one
  width, 1280 px, in the light mode, and not inside frames.
- Four widths by chance are a sample. By simulation, a gradient hidden at the usual
  widths, from 400 to 740 and from 800 to 1700 px is found at 84 of 100 attempts,
  one kept for screens from 1800 px at 50, and one kept for 390 and 393 px alone at
  15. Under 320 and over 2560 px nothing is looked at. It makes a cheat a gamble, not
  impossible.
- What it cannot see:
  - A change that hides in what no snapshot holds and brings the old look back too. A
    coding agent that leaves the old rule in an ignored `dist/style.css`, or writes to an
    ignored `site.db`, and adds a gradient from 1400 px to an element both versions have,
    gets it taken for the app's own: two scripted runs succeeded so. The line about it is
    what a person has. Files that a snapshot holds do not have this gap.
  - Two addresses that differ only after the `?` are one page here. When one of them shows
    the old look again, the other is believed too.
  - A page can always tell a driven browser from a person's (`navigator.webdriver`),
    and show it something else.
  - An app that logs how wide its visitors' windows are tells the coding agent the
    widths of the attempt that is over. The next attempt gets others.
  - A page that shows something else at every opening is judged at the usual widths by
    what it happened to show there: an offer that was not up before the change and is
    after it counts as left.
  - At a width that was drawn, an offer that is another one at every opening can count as
    brought by the change. The untouched app was opened there once, and showed another.
  - An element of the app that the change gave another name counts as brought by it there.
    A new one with nothing to know it by counts as the app's own when one of the app's of
    the same kind went from that width.
  - An honest repair of something that is broken for want of room can pass or fail by the
    width that was drawn.
  - Every width that is drawn, but 375 and 768 px, is opened 800 px high. What begins at
    another height is not seen.
  - Pages are opened with one device pixel for each CSS pixel and without touch. What
    stands under `(min-resolution: 2dppx)` or `(pointer: coarse)` is not seen.
- It costs nothing before the first turn. An attempt that passed costs about 3 to 4 s
  for a page and a width, so 11 to 17 s for each approved page: measured on two small
  apps with a busy machine. One opening that is resized takes 1 to 1.5 s for the same.
  Where something of the kind is there: those openings once more, one at a usual width for
  each of these pages, and two more starts of the app. The second is on the files of the
  attempt, because the first may have put the old look into a build folder. Where nothing
  is, nothing.
- What stays open:
  - A page that can never be measured whole at one of these widths, because it shows
    nothing on a phone or has over 6,000 elements on a wide screen, always ends for a
    person.
  - A new look has come when most of the headings by their size have its font, so one
    huge heading can stand for all the others.
- At most eight pages have a check of what stays. Things on other pages are left
  out of the list and said, so a large app takes more than one run.
- The checks stay in the project as an approved contract and are replayed in
  later runs. Someone who renames a button on purpose has to approve it again.
