# Changelog

## Unreleased

### Added

- **An owl shows what a run is doing (#625, #626).** In a terminal of at least 84 columns and 24 rows the block that is
  redrawn is mostly a picture now: the steps of the run, a wire with a mark for each check, and an owl that flies to the
  check the browser replays. While the coding agent works it reads, searches, writes or runs a command as the agent
  does, and it falls asleep when the model is silent. One line says what happens now and one who does it; what failed
  stands beside the owl with what the browser saw. A smaller terminal, or one with fewer colours, keeps the block it
  had. Logs, pipes, `--plain` and `--json` do not change. `CONTEXER_NO_MOTION=1` holds the owl still.
  `contexer demo --fix` shows its repair loop the same way, with no key and no model.
- **The checks can be read one by one where they are approved (#627).** In such a terminal the arrow keys go through the
  checks under the question, each with its steps and what it expects. Only a typed `y` or `yes` and then Enter approves:
  not an arrow key, an empty Enter, a paste, or a key pressed before the question was there. The owl carries a letter
  while the pull request is opened, and the terminal's tab says how far the run is and when it waits for you. A script
  that types at the question should use `--yes`: a `y` and Enter sent at once count as a paste.
- **A fault that only the review saw gets a repair (#262).** When every check passed, the review's medium and high notes
  are now put to the coding agent once, also where no program could confirm them. In live runs such notes named a payment
  taken twice after a lost connection and one of two payments lost, and nothing was done about them. The coding agent is
  told that the note may be wrong. The turn is undone when a check fails, when one of the project's own commands no longer
  passes, or when it touched a test, a dependency, the configuration, a database table or more than two source files outside
  the change. With a program's finding in the same turn, a broken command or a fault seen in the browser does not undo it, and an
  edit of a protected file ends the run as tampered. The end of a run, the report and the pull request say what was changed after which note, name
  the files the work had not touched, and say that no program confirmed the fault. The note alone never changes the exit
  code; a fault that a browser then sees ends the run for a person (exit 2), unless the same check passes on the code from before
  the turn: then the turn is undone. A high note
  whose code was changed keeps the pull request a draft. Off with `[review] repair_notes = false`.
- **A double click on a save button that sends the form twice is found (#630).** In a live run all ten checks were proven,
  and a double click on "Save payment" with 10 took 20 off the balance. Once every check has passed, one check that saves a
  form is replayed with a double click on its button. When the page sends the same form twice and the server answers both with
  success, the check is replayed again with one click. Where the page then shows something else, and a second
  replay with one click shows that it does not do so by itself, the coding agent is asked once to ignore the second press. Where it shows the same, as for a form that only sets a value, or the two cannot be compared, it is a
  note to read. So is one still there after the repair. It never changes the exit code. Only with an `[app] reset`, which puts the data back. Off with
  `[review] double_click = false`.
- **A check can say that one item stands before another (#579):** `{"kind": "order", "target": A, "before": B}`. Until now
  it could only say that a list is sorted, so for "pinned entries are listed before the others" the drafted checks went
  by the alphabet, and in 8 of 8 tries they failed an app that was right. The drafting model is now told to add three
  items, pin only the one added second and expect it before each of the other two, which no list does by
  itself. What counts is what a person sees first on the screen, also when css moves an item. A list dealt out to columns
  side by side is read by rows, and where those do not tell which is first the check is left to you. A message such as
  "Pinned q7 two" is not taken for the item. A check that proves less, with two items
  or with the first or last one acted on, is still flagged at approval, and the flag says how to settle it. So is one that
  expects an order of two items after "Unpin" or a second press of "Pin" (#601), or of two that nothing was done to: where the app puts new items decides
  that, and the goal does not say it. Contracts you approved keep their approval.
- **A check can name an item of a list whatever its role (#437):** `"within": {"role": "item", "name": "Car loan", "under":
  "Saved loans"}`. On a page whose rows are plain blocks, all 11 checks of a live draft looked inside a list item that was not
  there, and none could run on a right app. Now the same check finds a list item, a table row, an article or a plain block, and a
  draft that names a list item which your page shows as plain blocks is written this way. Where the page does not tell which
  row it is, or whether something belongs to it, the check is left to you: a list that is still loading never passes "the button
  is gone", nor does one behind an open dialog that hides the page from screen readers. Contracts you approved keep their approval.
- **"Record payment Car loan" is gone only when that button is gone (#437).** A step that presses it uses the "Record payment" in
  the row "Car loan" when nothing is called the whole name (#435). A check that then expected it to be gone passed while the button
  was still there, as nothing was ever called that. It now looks in the same row, and is left to you where the page does not
  tell, as when the row went to another list and may have taken the button along, or another page is open. The row is found again
  when its heading counts the rows ("Saved loans (3)"), and "Buy" that became "Buy again" is gone. A check
  that expects it to be still there looks in that row too, and passes where it could not before. A check you approved can fail or be left to you for this where it passed before.
- **`contexer deslop [PAGES]` replaces what looks generated.** It measures the pages, lists by number what looks
  generated, what strays from the app's own style and what is broken, and lets you take things off that list. Then you
  choose what comes instead: the app's own style, or one of three new looks drawn on a page of samples with your app's
  own words (`--like "a printed timetable"` says in words what you want, and comes before Contexer's own taste, #527;
  so does "the third one, but with a green button"). After your approval the coding agent does the work. Checks made
  from the untouched pages prove that headings and controls are still there, and the pages are
  measured again, also at four widths from 320 to 2560 px that are drawn by chance once the work is done. A run ends
  Needs human when something on the approved list is left, a page could not be measured again, or the look you chose is
  on no page. What is there at one of the four widths is compared with your app as it was found, which is started once
  more for that. Texts that are new on a page are named, for you to say whether they are true. `--dry-run` only lists.
  What a run may not say, and why a list you approved can hold it: decision 0008.
  With the app's own style, the corners of its boxes are compared as its fonts, the size of its headings and its colours
  are: cards of 18 px that have 10 px now are named, and the coding agent is asked to put them back (#518).
  A mark that told the items of a list apart, such as a coloured edge on the urgent ones, may not go with the old look:
  where the code chose a class by a value of an item and nothing shows that value any more, the coding agent is asked to
  bring it back, also on a page nobody opened (#554). The end of a run names the linked pages that were not opened (#555).
- **Pages no check opens can be measured too, through the links of those that are.** Off unless you ask for it, because
  to open a page can change something in an app: `[look] linked_pages = 4` in `contexer.toml` for the runs of a project,
  `--linked` for one `contexer look`. A link is followed only when it is a plain one to an address of one to three plain
  words: with no number, id or query in it, no word that does something ("empty", "place order", "abmelden"), nothing
  under an API or a sign-in, no script or form behind it, and in Latin letters. What such a page sends is held back, and
  one that wanted to send something is not measured. When a link may have ended the session, its look is thrown away, no
  more links are followed, and the checks sign in again. None is followed on another machine, or where the app limits
  requests. The report and `contexer look` name every page that was opened because of a link.
- **`contexer look --plain`** prints without colour and with its marks as words, for a CI log, a pipe or a screen reader,
  as `contexer run --plain` does (#514).
- **A text that is too pale is named with its two colours (#479):** `link "Book now" (#2c4a4f on #0f6f74)`, in
  `contexer look`, the report, `--json` and the note to the coding agent, which had to guess them until now. They are the
  colours on the screen, also under the pointer. Of several pale texts, one of each pair of colours is named first.
- **A text is also too pale on what only lies behind it (#490).** Dark words on a dark band that is drawn beside them in
  the document, or by the `::before` of a card, were counted as "not judged", because the styles do not say what is on
  top. The colour is now read from the screen, so such a text is named with both colours like any other, also one that
  has the very colour of what it stands on. Some pages change their background with the part that is in the middle of the
  screen, so where that shows through a pale text is looked at there too, and has to be as pale. Over a photo or a strong
  gradient, or where something covers it, a text is not judged, as before; nor is one of these with a shadow or an outline
  around its letters, with a photo that loads only when the page is scrolled to it, with words that change or fade while the
  page is looked at, or read after the page, once it was scrolled, asked your server for data, which gets no answer while it
  is measured. Each text that is not judged is kept by its name, so none is called new that may have been as pale before, and
  none gone that may still be so. The screen is read when all else is measured. That usually takes less than a second for
  each width that has such texts, and as long again for the page in the dark. The page is scrolled for it, so it may ask for
  pictures that it would otherwise load later. It goes on for up to three seconds at one width. What was not read by then is
  not judged, and that is said.
- **The UI checks see more.** Hover, the ring of the keyboard, the page's own dark mode, the app's own frames, and
  sections that show only when they are scrolled to. Once every check passed, a run also opens the pages again that it
  opened before the change and no check ended on, such as your start page: a change to a shared style breaks them too.
  Where the checks changed the app's data and no `[app] reset` puts it back, less is put down to the change.
- **A menu that stops showing which page is open is named (#563).** `aria-current` says it to a screen reader and to nobody who
  looks at the page. So the open link or tab is compared with the others on the page itself: colour, weight, line, fill, border and
  what is drawn in it or beside it. When it stood out before
  the change because it was open, and does not now, it goes back to the coding agent. A button that is always filled, or a dot for
  new mail, is no such mark.
- **A button right against the text beside it is named (#564).** A filled or edged button with less than 3 px between it and the
  letters of a text in the same line. What is joined on purpose is left alone: a chip with its button, a field with its button, a
  unit in a box of its own, a button in a sentence.
- **A run that leaves a page broken says so in its first line (#602).** When a page is still broken at the end, after the one
  repair turn or without one, the run no longer begins with "Succeeded" but with `Checks passed · read 1 thing before merging: a
  page is broken: ...`, on the last screen, in the report, the pull request, `contexer runs` and the MCP status. It still
  succeeded: the exit code is 0 and the pull request is no draft for it. A page that only looks generated does not stand there.
- **A run says how the change made the pages look.** `contexer run` measures the pages its checks end on at 375, 768 and
  1280 px, before the coding agent starts and after each attempt, and reports what is new to your app: what is broken,
  looks that generated pages are known for where the app had none, and new colours, fonts, sizes, corners and shadows.
  The coding agent is told your app's own look first. Nothing of this changes a verdict, an exit code or a pull
  request's draft state. An app that is started only for this is stopped again and what its start wrote is taken back;
  no dependency is installed for it, and no page is opened after a `429`. What is broken or looks generated,
  and is new for certain, starts the one repair turn a review may start, which is undone when a check breaks:
  that is one more coding turn when something is found. `[look] mode = "report"` only tells you, and `"off"`
  measures nothing. No model is called or shown a picture; the pictures are in the run folder.
- **Contexer can run on the model your OpenCode already uses, with no second key (#139).** `contexer setup --provider
  opencode` offers the models OpenCode is signed in to and tests one with a real answer and a real tool call. Contexer
  then drafts the checks and runs its own agents on it, and OpenCode codes with the same model unless you name
  another. Every call goes to an OpenCode server that Contexer starts for itself: every tool refused, in an empty
  folder, without your MCP servers, behind a password, and with no conversation kept. Contexer keeps no credential of
  OpenCode's. A provider that refuses, or a model that keeps calling tools it does not have, ends the call with the reason.
  Tried live with OpenCode 1.4.3 and DeepSeek V4.1 on Azure. A login for Codex is not built yet.
- **`contexer look`: how the pages look, measured.** It opens your app's pages at 375, 768 and 1280 px and reports what
  is broken there (a page that scrolls sideways, a control cut off or covered, text that is clipped or too pale, click
  targets under 24 px, images that did not load) and looks that generated pages are known for (purple gradients, glows,
  gradient text, side stripes, glass, emoji as icons, icon tiles, cards in cards). `--save` and `--against` compare two
  looks and also name new colours, fonts, sizes, corners and shadows. It is never a gate and calls no model
  ([decision 0006](docs/decisions/0006-how-a-page-looks-is-measured-and-never-a-verdict.md)).
- **What sticks out of its card is found (#511).** On a phone a row of buttons is often wider than the card it stands in.
  The last button then runs over the card's border, and nothing said so: the page does not scroll sideways, and nothing is
  cut off. A control or a text that runs over an edge of its card is now named, with how many px, at each width. So are a
  long address that does not break, and the last lines of a text under a card with a fixed height. A card is a box with a
  border or a shadow, or a rounded one with another colour than the page, and it may be a link as a whole. Of each card it
  is one finding for each side, for what is out furthest. When that is put right, the next one at that side is not called
  new: it was out before. What is put there on purpose is left alone: a badge or a close button on the corner, a button
  pulled over the edge, a round button that rises out of a low bar, an open menu, a strip that scrolls. A pull explains as
  many px as it pulls and no more, so a row with `margin: 0 -8px` does not hide a button that is 30 px out.
  `allow = ["sticks-out"]` turns it off.
- **A sign-in finds a test account in `.env.local` (#449).** Many Next.js and Vite projects keep everything there, and
  the sign-in said that the name was not set. A name that is neither exported nor in `.env` is now looked up in
  `.env.development.local`, `.env.local` and `.env.development`. Only the names that `[auth]` and checks use are taken
  from there. When the files hold different values, a failed sign-in and `contexer doctor` say which files disagree, and
  the passwords that are not typed are masked too.
- **You are told before your app uses its live server (#406).** Many front ends fall back to the hosted server when a
  variable is not set (`process.env.API_URL || "https://..."`), and a run then changed data there without a word.
  `init` and `doctor` name the variable, the host and the file. `run`, `verify`, `replay`, `test` and `contract draft`
  ask before they start the app. With `--yes`, `--json` or no terminal it is a warning and stands in the report; a draft
  for an issue says it on the issue. `[app] allow_hosts` names a host that is meant. An address in `.env.local` counts
  too, when your code uses its variable, a database always, and so does a Supabase project written into the code.
- **A field of the page's form that no check changes is named (#409).** Seen live: a goal asked to edit a loan, the form for
  a loan has five fields, the checks used four, and nobody was told that the date cannot be edited. In another run they
  used one, and the form that was built had the amount and nothing else. The drafting model is
  now told of such fields once. What no check changes then is said beside the checks at the approval, in the result, the
  report and the pull request. It is a note and changes no result. The contract keeps it as `unused_fields`; a version
  before this one refuses a contract that has the key.
- **A run says which fields it did not see in the form that was built (#509).** Seen live: "Edit" was to open the values of a loan in a
  form, the form that was built had two of the five, every check passed, and the run said "Succeeded". The coding agent is
  now told of the fields no check fills before it starts. After a pass Contexer opens the form and compares it with the page's
  own, and the last screen, the report, `--json`, the pull request and the comment on an issue say `A program opened "Edit
  Car loan" and saw no field for "Loan name", "Monthly payment" and a date.` in place of the old line, and that you should
  look there yourself, as a field can also come late or after a click. The Reviewer is asked to look in the code and whether
  the goal means them, and you decide: it changes no result and starts no repair. The old line stays when the form may
  have more behind a choice, a tab or a button Contexer does not know. A field nobody can type into, such as a total the page
  works out, is not listed any more. The pull request now also names the fields a program tried without a check.
- **A run says when a number that is cleared is saved as 0 (#510).** Seen live: a person clears an interest rate of 6% and
  presses "Save", and the app stores 0% and says "Loan updated". After a pass, when the fields no check changes were tried and
  kept, Contexer clears one number field, saves, opens the page again and reads it. A number nobody typed is a note to read
  before merging, with what was there and what came back. It starts no repair. Nothing is said when the app refuses the empty
  field, keeps the number, leaves the field empty, says in a hint that it may be empty or has that number there, or says anything after this save that it does not
  say after the same save with a number. It is done only when `[app] reset` is set, which puts the data back, and takes one
  more replay.

- **A run finds a field that loses what is typed into it, when no check changes that field (#446).** Seen live: a form to edit
  a loan had five fields, the server dropped two of them without a word, all ten checks passed, and the run said "Succeeded".
  When every check has passed, Contexer now changes the other fields of the form itself, saves, opens the page again and reads
  them. A lost field is sent for one repair with what was typed and what came back, and the run does not end as succeeded
  while it is still lost. The result also names the fields that were tried and kept their value, and those that could not be
  tried. It uses no model and adds no check.
- **A run names a message that answers a press where nobody sees it (#508).** Seen live: "Save" with an amount of zero showed
  "Enter an amount greater than 0." at the top of the page, 1,388 px above the window. All the checks passed, and to the
  person the button did nothing. When a check ends with a click or Enter and the text it expects was not there before, the
  same replay now measures where that text stands, without scrolling to it, and gives the page a second to scroll there or
  set the focus on it. A text that stays outside the window is a note for a person with the button, the text and the
  distance: in the result, the report and the pull request. Nothing is said when the person sees the same words, or another
  text that came with the press, in the window, nor of a row of a list, a link or a button. It fails no check, takes no
  "Succeeded" away and costs no turn of the coding agent, which is told where such a message belongs before it starts. The
  size is the 1280 x 800 the checks run at; a phone's is not measured.
- **A draft says when no check looks for a saved change after a reload, and which refused values no check tries (#443, #444).**
  Seen live with DeepSeek V4.1: "the new values are still there after reloading" was in no check that had typed a new value,
  and of "empty, zero or negative" only zero was tried. An app that never stores the change, or that saves -500, passed. The
  drafting model is asked once for each missing check, and what is still missing is said beside the checks. A check that
  presses "Save" with nothing typed and expects what was there before is flagged.

### Fixed

- **A check that could not be tried is not drawn as a failure while the browser is at work (#625).** When a button a
  check clicks is not on the page, the run view marked it `✗` and counted it in red until the verdict came and called it
  "could not be checked". It is marked `?` from the start now.
- **Checks that were never shown cannot be approved (#627).** `contexer run --resume ID --correct "..." --json` at a
  terminal asked for an approval without printing the checks, and a `y` approved them. Nothing is asked there now: the
  run ends not approved and says to run without `--json`, or to add `--yes`. And a `y` that was typed or pasted before
  the second question, for checks drafted without seeing the app, is no answer to it any more.
- **A rate limit no longer hides a crash in a run (#573).** A page crashed while nothing was stored, your app answered the
  check with 429 all through the next attempt, and in the one after it the check passed on what other checks had saved: the
  run could end as succeeded. Now the last attempt in which the check really ran is what counts, unless a turn since
  changed a file. If you corrected the check, what the old one expected is forgotten and a crash of the page is not. And the line of a check whose pass was not counted says what settles it:
  `[app] reset`.
- **A repair that could not be checked is not said to have broken a check (#473).** When your app's rate limit, or the end of
  its session, stopped the checks of a repair the review had asked for, or Contexer could not sign in, the run said that
  the repair broke a check. It is still undone, and the run now says that it could not be checked, and why, and when the
  sign-in had worked on the attempt before, that the repair may be the reason.
- **A name added to `.env` by an attempt that was undone can be what fixed the app.** Only its files are put back, and a
  check that passed after it stayed failed on a right app.
- **A server error is repaired when the other replay of the check is in doubt (#392).** One replay failed on a 500, and the
  other got further and failed on something only a person can judge. The run ended with a question about the check, and
  the 500 stood only beside it. Now the coding agent is sent the 500, and is still not told what is in doubt. That
  holds for any server error that is not a stall, so a run can spend a repair turn, or end as failed, where it asked you.
- **A slow computer is no longer reported as an endless loop in the app's sign-in (#629).** With almost no memory free, a right
  sign-in page gave no sign of life and the run ended there, telling the person to fix `[auth]`. Such a page is now opened a second
  time when nothing had been typed or pressed on it. Silent again, the message names both causes, and on Windows and Linux how much
  memory is free when that is little. It no longer points to the steps or the test account. A page that goes silent after
  that is not opened again.
- **A goal that says data is kept on the server no longer ends as wholly checked when no check looked there (#318).** For "Tasks
  are kept on the server" the drafted check opens the page again in the same browser, so an app that keeps the tasks only in that
  browser passed and the run said nothing. Such a part of the goal is now listed as checked by nothing, at approval and at the
  end of the run. So is one about a database, another device or what other people see. The checks and their verdicts are as
  before, and the line says how to see for yourself. A check of your own that saves a text and finds it with a `request` step
  takes the line away; for what other people see, a second user has to sign in before the request.
- **A check clears only the "private" sentence it is about (#379).** For "I can keep a private note on each deal. My uploaded
  documents are private to me." one check of the note, made as a second user, took both sentences off the list of what is not
  checked. Now the documents stay on it until a check saves a document. Where code cannot tell what a sentence is about, it
  stays. "The API key must stay private" is no longer listed: that is a secret of the app, and no second user would show it.
- **`contexer doctor` no longer ticks what it only assumes (#272).** "Vision no (assumed)" or a price that is not known has the
  mark of a remark and not the green check of something that was looked up or measured.
- **Committed files that are named like a saved session are warned about (#272).** `contexer doctor`, and `contexer run` before it
  starts, name files that git tracks and that are called `auth.json`, `cookies.txt`, `credentials.json`, `storageState.json` and the
  like: the first three, and how many more. Nothing of what is in them is shown. Files of translations (`locales/en/auth.json`) are left out.
- **The header of a run says what bounds its spending, and when nothing does (#263).** With no budget, which is the default, it said
  nothing of money. Now it says "no spending limit (set one with --max-usd)", with OpenCode and Codex that they do not report what
  they cost, and with `--budget` whether Contexer's own agents have a limit too.
- **"Users can register" is drafted on an app that opens with its sign-in (#380).** An app that sends `/` to `/login` was taken
  for one that needs `[auth]` first, and nothing was drafted. Now some wordings of a goal about registering or a forgotten password are
  drafted from that page, with a warning that says so. "Users can register a new loan" still stops, because it is about a page
  behind it. For any other wording, `--signed-out` or `/login` in the goal does it.
- **A sign-in that ends on an unfinished step is said (#380).** When the steps of `[auth]` end on `/onboarding` and the goal is
  about another page, the checks were made from the onboarding form without a word. Now `contexer run --yes` and
  `contexer verify "GOAL"` end with exit code 2, as they do when the app redirects there.
- **A redirect in an app under a base path is warned about, and `/orders/items/[id]` in a goal is no longer read as `/orders` (#380).**
- **A run that was killed is in `contexer runs` (#269).** It was missing, and only who knew its id could go on with it. Now it is
  listed as `stopped`, with the step a resume goes on with and the command, and a run that is working as `running`. The next run
  says that the one before it was ended before it finished, gives the `--resume` command, names the files that are not as
  that run found them, your own changes since among them, and says how to put them back and how to undo that.
- **An agent that asks through MCP or the stop hook is no longer told to fix a check only a person can judge (#398).** When the
  page does not tell which item a check means, or what still holds a name that should be gone was there before, `contexer_verify`
  and the stop hook now give the check's name and the reason, and say that a person has to decide. With only such checks the agent
  is asked for no change and may stop. The checks still count as not passed, and the work as not proven. A button that does
  nothing, a page that throws and a server that fails are still the agent's to fix.
- **The two-job issue workflow opens a draft for a change that deletes a secret file (#393).** `contexer issue publish` opened a
  ready pull request where `run --pr` and `issue build` open a draft. Both now ask one function, and the text of the pull
  request names the file.
- **A service that cannot be stopped is no longer counted as restarted (#391).** Before each attempt on changed files a run
  stops your `[[app.services]]` and starts them again. One whose process did not end was passed over without a word, so a check
  could be judged on the code from before the change. Now it is used as it is only if it still answers, a status line says so,
  and the result names it, as it does for a container that goes on. The next restart tries to stop it again.
- **An install in a workspace leaves the lockfile at its top as it was (#336).** The lockfile there is above the project folder,
  where no snapshot of a run reaches. Yarn and bun are now asked to keep it first, as pnpm was. When they refuse, because a turn
  gave `package.json` a new package, the packages are installed all the same, and then the lockfile at the top is put back byte
  for byte, also after an install that fails or is stopped. What it held is kept in `~/.contexer/installs`, the last five of a
  workspace that differ, and a status line names the copy. A `package.json` or `pnpm-workspace.yaml` at the top that changed meanwhile is
  named and not touched, since a person may have saved it. Two runs in two apps of one workspace install one after the other. An npm workspace with its only lockfile at the top gets the same. A project with a lockfile of its own installs as before.
  Packages that are all at the top are found there, and so is a Yarn project without `node_modules`: these were installed again
  at every start. They are installed once more when the lockfile or the app's `package.json` is newer. Tried with bun 1.3.1,
  and with stand-ins for yarn and npm.
- **Claude Code may run `yarn install`, `bun add` and `bun install` in a run**, as it may `npm install` and `pnpm add`.
- **After a restart the checks wait for the app's second server too (#382).** Where one command starts a front end and an API on
  a port of its own, the checks began as soon as the page answered. The API was still starting, so a right app failed a check,
  which then counted as flaky. Now a restart also waits for the ports the command had open before. When one stays closed, that
  takes 30 s, or as long as the first start took if that was longer, at each restart on changed files, and a status line says
  so; after one on the same files it is not waited for again. An app with one server waits for nothing. On macOS Contexer
  cannot see which ports are the app's, and a restart is as before. So is a port from the range the system hands out.
- **A check that expects a change where nothing is done is sent back (#607).** "The address is in bold letters" was drafted as
  "open the page, its font weight changes". Nothing changes on a page that is only opened, so a right app failed three of four
  checks and the run used up its attempts. The drafting model is now asked once for the value itself, and only a value that says
  something is taken: not a pattern that common values meet, nor a text the page shows already. When it keeps a check of a style, `--yes`
  stops before the coding agent starts. A text or a value may come from a server after the page was opened, so there `--yes` goes
  on with the flag. Where the goal names a button or an action the model is not asked, and nothing is said where it speaks of a
  clock, an animation or the like.
- **A field that has only a placeholder is found (#254).** The outline a draft is made from calls such a field by its placeholder,
  and the drafted check looked for a label of that name, which is not there. So it failed at its first step whatever the app
  did. Code now writes `textbox "What needs doing?"` for it, which finds the field by either. A field with a label keeps it,
  and so does one that the check is about: only a field that is used on the way to another result is looked for anew. Nothing is
  changed either where the work is about labels or a list to choose from, or where two fields have that name.
- **A draft says when the item it names is in two lists (#577, #400).** With "Atorvastatin 20 mg" under "Today's medicines" and
  under "Current medicines", a check that pressed a button in that item could act in the wrong one. The flag names both
  headings, also where one item reads "08:00 Atorvastatin 20 mg", and the drafting model is asked once which list it means. Code
  does not choose, and `--yes` goes on with the flag.
- **A row of boxes is found under its heading when another list says the name too (#400).** Seen live: a row was a grid of
  "08:00", a name and two buttons, with no space between them in the page's code, as React writes it. Another list had the name
  in words of its own, so a right app failed with "1 elsewhere on the page". When no item under the heading has the name as it
  is written, a row there with an element that says exactly the name, apart from what stands beside it on the screen, is taken
  now. "Room 1" and "2" with no gap between them are still "Room 12", "Room 1 B" is still another name, and two such rows are
  still refused. An item named without a heading is looked for as before.
- **A check that changes one item and expects that in every item is flagged (#343).** "Set the tablets left of one card to 12" was
  followed by "12 left in each card", which a right app fails as soon as it has two cards. The flag is for the person: the
  drafting model is not asked and `--yes` goes on, because the goal may want it in all of them, and a check that reads the one
  card would pass an app that shows it nowhere else.
- **A change that is not pushed is told its own reason (#467).** A moved submodule was refused with a sentence about workflows and
  contracts. Now a workflow, a contract, a symbolic link and a submodule each have their own, and a submodule is named with the
  commits it went between.
- **A database kept in git is no longer said to be in no snapshot (#399).** With `!seed.db` in the `.gitignore`, a turn that changed
  that file made the run say that no commit holds it, and the pull request became a draft. The snapshot after the turn is asked now.
  An ignored database is named as before.
- **A SQLite database with any name goes back with its log (#390).** One named `store.db3` or `data/store` was an ordinary file to
  a snapshot. Where an ignore file named its log, a restore put the older database beside the newer log, and SQLite could not read
  it any more. Now a file that begins as a SQLite database and has such a log beside it is recorded and put back with it. A file that
  is only called like a log stays a file like any other. A new or changed log is named, and the pull request is a draft: no commit
  holds the rows in it. Rows that only reached such a log are no sign that a failing check was repaired.
- **`contexer restore` went round a folder link that leads back to its own folder without end.** With two such Windows junctions in
  a folder, looking for local databases never came to an end, before and after a coding turn too. Each folder is looked into once now.
- **A git repository inside the project stops no run, and a change in it is named (#466).** With one that had no commit yet, the
  run ended at once in git's own words. With one that had a commit, what the coding agent changed in that folder was in no
  snapshot, and nothing said so. Now the run starts, says before the coding turn which folders hold a repository of their own,
  and names one whose files changed: in the result, the report and the pull request, which is a draft then, and in what
  `contexer restore` says. Contexer changes no file that is there. A submodule is named only when its files changed. Where git cannot
  read such a folder, the run and the restore go on and say so. A restore also names a `.git` that stays in a folder it put back.
- **A check for a text box finds the number field that was built (#619).** A draft says `textbox "Payment amount"` before the
  field exists, and a browser calls a number field a spinbutton. A right app failed 8 of its 10 checks for that word, and the
  repair changed its field. Now `textbox` with a name finds number and search fields too, and sees that one is still there.
- **A form that is saved with nothing typed counts as the empty value.** The draft was told that no check tries it.
- **A check of an amount types numbers, and cents where they matter (#616, #617).** For "Cancel" the drafting model was asked
  for a check that types a text. In a field for numbers no browser does that, so a run had a right app changed until the
  check passed. Now a number is asked for, and the balance it would change has to read as before. Letters in a field that
  another check uses for an amount are flagged. And where a check takes money off a balance and the goal says what is shown when
  it is 0, two amounts with cents are asked for that come to all of it: an app that does not round was proven so far. A draft
  that reads the balance with `contains` is read as well: a live one did, and got neither (#648).
- **A goal that says what clearing a field does is checked (#655).** "Clearing the instructions removes them from the list" was
  in no check of a live draft, and nobody was told. A form that leaves an empty field out of what it sends keeps the old text
  and passed. Now a check is asked for that saves a text, empties the field, saves again and expects
  what the goal wants to happen then.
- **A count of a text says that it is there (#654).** A check that cancels an edit and expects "at least 1" of the old text was
  said to be missing.
- **The end of a run shows the example of a review note (#649).** The note was cut after 160 characters, before it said what goes
  wrong, and "Save payment of $500, response lost; ... balance drops $1,000" was in the report and the pull request only. It stands under each high
  and medium note now.
- **The review says when two requests get a stored number wrong (#620).** A live run added payments on a loan, and every check
  passed. The change read the balance, subtracted in code and wrote it back, so one of two payments at once is lost; and it sent
  the payment with a helper that sends again after a lost connection, so it can be taken twice. No check sees either. The
  Reviewer named the first in 1 of 8 readings of that change and the second in none; now in 8 and 7 of 8.
- **A check finds an item under its heading when a count or a filter stands between the heading and the list (#612).** On a page with
  "History", "37 symptoms logged in the last 7 days.", a box "Show only open" and then the list, no check could find `listitem "..."
  under "History"`, whatever was built, and all nine checks of a live draft named their item so. Any other text there may be the
  title of another list, or say that there is nothing, and still keeps the item from being found.
- **A drafted check that contradicts itself, or expects "at least 0" of something, is flagged (#609, #610).** One check wanted the button
  "Reopen" to be there and not there. Another said that an entry is hidden by expecting at least 0 of it, which any number meets, so a
  filter that does nothing passed. The model is asked once to put the second right; of two lines against each other you choose.
- **No repair is paid for an earlier check that the app sends away from the sign-in page (#613).** A check of the sign-in page that starts signed in
  is sent on to the app, now before its first step and now after it. Its two failures read differently, so the change was said to have
  broken it, and the coding agent began to rewrite a sign-in page nobody had asked about. Such a check is not judged now, and the
  run says to give it `"login": false`.
- **An entry the page has several times is flagged also when the check names its heading (#611).**
- **A run says when the coding agent changed the data the checks start from (#354).** A file such as `tests/seed.sql` that `[app] reset`
  loads was rewritten in a repair so that it held the rows the checks look for, and no line named it. The file stays as the agent
  left it, and the result tells you to read that part of the change.
- **A drafted check that acts in an entry the page has several times is flagged, and no repair is paid for it (#604).** A list that
  kept the entries of earlier runs had one of them nine times, and all eleven drafted checks pressed a button in such an entry. None
  could run, whatever was built. The approval says so now, with the number, and the model is asked once to let the check add an entry
  of its own. In a run such a check is left to a person when the page had these entries before the change.
- **A check that a word is gone no longer fails on the button that has the word in its name (#603).** "Reopen" takes "Resolved" off
  an entry and brings "Mark as resolved" back. A draft expects both, and "Resolved" was found in the button, so a right app was
  repaired and failed. The name of a control that the same check expects to see in the same place is not read as that word now. A
  mark that stays beside the button still fails the check.
- **A check that passed is no longer sent for a repair because the app's server was slow in a second look (#423).** When one
  failing check passes alone, every check is replayed to confirm it. A check that had passed and met a server that stalled in
  that replay counted as failed, and a coding turn rewrote what was right. It is replayed once more alone now, and judged on
  that. One that passes then is named flaky, with the request that was late. An error of the server stays a failure, and so
  does this one where another check changed the data and no `[app] reset` puts it back.
- **An answer with one slip in its JSON no longer costs your correction (#600).** A model that answers through OpenCode or Claude
  Code and wrote `"no_errors": null` in the wrong place was told that its answer had none of the expected fields. It had, so it
  sent the same slip again until the agent gave up, and a correction typed at the approval changed nothing. It is now told where the
  JSON breaks, with the text around the place, and so is a model that is reached with a key. With DeepSeek the answer that failed
  came right in 8 of 9 tries, and in 1 of 9 before. Nothing is mended for the model: an answer is taken only when it is valid.
- **In an app that keeps its data, a check no longer meets the items its own last run added (#585).** Without an
  `[app] reset` a check that adds an item and presses the button in its row passed once and failed from the second run on,
  since two items had that name. The other way round, "the added item is in the list" passed on the item left before when an
  attempt had broken adding. New drafts give such items a tag ("q7k3v alpha"), and each replay types another one in its
  place, with a reset too, since one may not cover what a check adds (#614). The contract is not changed and results have its names. A contract you have already approved is played as before.
- **A file you save while a run looks at the code as it was found is no longer lost (#418).** To learn whether the change broke
  an earlier check, a run puts the files from before it back into the project for some seconds to minutes, and then the
  attempt's again. A file you made in that time was gone afterwards and an edit was written over, without a word. A new file
  now stays, also when the attempt is undone later, and is in no diff and no pull request of the run. One you edited or deleted
  is as in the attempt again, and the run names it: the new `contexer restore RUN --during-asked 1` brings back those files and
  touches no other. What you save the next time the run does this has the number 2, so both can be had. After Ctrl+C or a kill in that
  time `contexer restore` and `--resume` do the same; until now they removed what you had made since. What git ignores is
  never touched and not named. The app may write files of its own that git does not ignore, and those are named too.
- **A right app no longer fails because a check types faster than the app answers (#584).** Many pages empty a field once the
  item is saved, or fill a form once its values are there. Contexer typed the next value before that, the page took it away,
  and an empty item was saved: with a button that is off while the app saves, every check that adds two items failed, at any
  usual speed of the server, and the coding agent was asked to repair a right app. Before a step that types, chooses or ticks
  something, the check now waits until the page has its answers, at most 10 s for what the check saved and 3 s for the rest,
  and for a short timer with which an app without a server plays that it saves. Two presses in a row are played as fast as
  before, and so is a field that is typed into twice in a row.
- **A slow page that arrives at the last moment is judged by what it shows (#544).** The browser answers nothing while the next
  page is on its way. When it arrived in the middle of the last look, a check could fail with "present but not visible" on a
  page that was right and showed the text. The page is now looked at once more.
- **A right app no longer fails because its page is slow to answer (#549).** Each look at a text, a value, a style or a box had
  half a second. A page that is busy for longer at a time, as one that draws a chart on a slow computer, was never read, and
  the check failed with "Timeout 500ms exceeded". A look that got no answer is now followed by one that waits longer.
  And a dropdown that the page draws while its text is read no longer lets a check pass on an option that is only offered.
- **A text that is in the page and never shown no longer passes a check (#565).** When nothing that fits the target of a
  `text` expectation was in sight, the first one in the page was read, and the browser gives all the words of an element
  that is not drawn. An app that always has "Saved" in its page and never shows it passed. Such a text now counts as not there,
  and the reason says what hides it. A check that a text changes also no longer fails a right app whose message was in the
  page before, hidden. A check you approved can fail now where it passed: then the app does not show that text.
- **A step on a page that is slow to answer does what it does on a quick one (#556).** What a row says, whether a box is ticked
  and whether a button can be used were each asked with half a second for the answer, and no answer was taken for one. A click
  on "Edit" in the row "Car loan" then failed a right app with "the action did not complete", and a row that says more
  after an edit was not found again. A question without an answer is now asked again with more time, up to 4 s. What came
  of a click on a box is also read when the step's time is over by then. A button that does nothing still fails.
- **On a slow page Contexer no longer says "under no heading" of an element that is under one (#570).** Where each of several
  elements of one name stands, and what an item is called, had 0.3 and 0.5 s to be read. They have 2 s now, and of a place
  that could not be read nothing is said.
- **A button shows the word your goal has, not the long name a check finds it by (#512).** Seen live: the goal asked for an
  "Edit" button on each loan, the checks press "Edit Car loan" to tell the rows apart, and the coding agent wrote all of that
  on the button. The coding task now says which word to show and which name goes in `aria-label`.
- **A refused sign-in no longer counts as signed in because its `expect` already held (#359).** Where the form sends the
  password with `fetch`, a text that every page has was there before the answer, and the checks then ran signed out. When
  something in `expect` holds before the click that sends the password, the app's answer to the request that carries it is
  waited for now, 20 s at most, also when a challenge or a token is asked for first and the page then needs a moment, to hash
  the password for example (#590). Without that answer the sign-in failed. An
  app that polls or a tracker that hangs fails nothing. When all of `expect` held before, the result and the
  end of a run say that it cannot tell a refusal from a sign-in and what to expect instead. An `expect` that names something
  only a signed-in page has is as fast as before.
- **`--yes` no longer pays for a coding turn on two checks that no correct app can pass both (#317).** Contexer said "[a]
  and [b] cannot both pass" and approved them all the same. When such a pair is left after the model's one correction,
  `contexer run --yes` now ends before the coding agent starts, with exit code 2 instead of going on: it names the checks
  and the reason, keeps them as a draft and gives the commands to edit and approve them. So it does with `--contract` when
  only an earlier `--yes` had approved them; without `--yes` that run goes on and says it before the agent starts. The new
  `--approve-anyway` approves them as they are. Only a pair about what its own steps made, an element with the name they typed,
  stops `--yes`: one about a "Stop" button, "Copied" or a message that goes away by itself, and every flag about one check, do
  not. At the prompt these checks have a line of
  their own, also when nothing else is flagged, and so does the comment on an issue. A run that does not succeed names the
  flagged checks it was approved with and did not prove, in the summary and the report, and the last `--json` event has
  every flag. Some flags that said "cannot pass" now say on what that depends, because an app that is right can pass.
- **An app whose port was taken just before its start gets another one (#504).** Contexer picks a free port, then installs
  and starts the services, and only then the app. When another program took the port in those minutes, `run`, `verify`, the
  merge gate and `doctor` ended with an error, in CI with a red gate, about a port nobody but Contexer had chosen. The first
  start is now made once more on another port, and a line names both. A port your project sets is never changed, and an app
  that ends for a reason of its own is not started again.
- **The terminal says why your app did not start (#536).** `contexer verify` said "`flask run` exited with code 1 before it
  was ready", and what the app had said ("'flask' is not recognized") was only in `server.log`. The end of what the app or
  the service printed now stands under the reason, at most 20 lines, in `verify`, `replay`, `test`, `run`, `contract draft`
  and `doctor --start`, without the frames of a stack and what npm, pnpm, yarn or bun add; an error that is further up is put
  first. The lines are in the log of a CI job too, so more is masked in them than in `server.log`: the values of your
  environment files (every `.env.*` but an example) and of `[app.env]`, a password inside an address there or in the
  environment of the job (`DATABASE_URL`), Stripe keys and JSON Web Tokens, and what is written beside a name like `password` or `token`. A line that cannot be masked for certain is
  left out, and the log file is named. Control characters are shown and not obeyed. `--json` is what
  it was.
- **The first steps Contexer prints can be followed as they stand (#541).**
  - The help names `contexer demo` first, which needs no key, and then `contexer setup`. `run`, `verify` and `test` have
    examples in their help, and `--allow-write-token` is no longer cut in a terminal of 80 columns.
  - The demo ends with its folder first, then `contexer setup` when no model is configured, `contexer test`, and only then
    `contexer demo --fix`, which removes the bug that `test` is to find.
  - `contexer init` names a coding agent or a model that is missing on this computer before it names `contexer run`.
  - A failed check says "seen to fail" in the terminal, as in the report, and one that could not be decided says "not
    decided". Both said "proven".
  - `look` and `deslop` name `contexer doctor --start`: `contexer doctor` alone starts nothing.
  - An `index.html` beside a `package.json` that only names tools such as Prettier, ESLint or a test runner is served as it
    is, when every other file is one a page can use, what the page loads is there, and no page or script asks for something
    that is no file there, such as `/api/tasks`. With anything else Contexer asks for the start command as before, now with
    an example.
- **A page beside a Go, PHP, Python or Node server is no longer served without it when there is no `package.json`
  (#559).** The checks judged a page whose server never ran, so a right app failed and the coding agent was sent to
  repair it. Now the file is named (`main.go has ListenAndServe, which is for a server`) with an example of the start
  line. So are a chat on `ws`, a server for Deno or Bun, Python's own sockets, a function in `api/`, and a server of files that
  shows `index.html` for every address. A page with only styles, scripts, pictures, texts and tools beside it starts without a question as before.
- **`contexer run` starts the app that the coding agent made of a page.** How the app is started was decided once, before
  the first turn. An agent that gave a page a server and a `dev` script was judged on the old page, and correct work ended in
  "Failed checks", while `contexer verify` passed afterwards. It is decided again whenever files changed, in both directions,
  with an install when one is due. A page that was served as it is goes on being served when a turn adds tests, tools, a
  build or a package Contexer does not know, and the run says what it saw. Only a server ends the attempt, with the reason: a
  package or a script of one, a file that serves, or a page that asks for something that is no file.
- **`python -m http.server 8123` is found.** A Python server that listens on a port of its own ended in "did not answer":
  its address (`http://[::]:8123/`) stayed in Python's buffer, and was not read as one of this computer.
- **Ctrl+C ends a command without a traceback (#539).** During `contexer verify` it ended in `ValueError: I/O operation on
  closed pipe`, and while the app started the press was not heard. `verify`, `replay`, `test`, `look`, `demo`, `contract
  draft`, `doctor --start` and, while it opens the app, `deslop` now close the app and the browser, say "Stopped" with what
  is left on disk, and exit 130. An error that is not from the press is shown as before.
- **The docs show a check written by hand (#542).** Without a model you can still write the checks yourself, and no page
  showed how. [Write the checks yourself](docs/usage.md#write-the-checks-yourself) has a contract for the demo's app that
  runs as it stands, with the commands to approve and verify it. `contexer doctor` and `contexer run` name that page when no
  model is configured, and both READMEs link the [guide for someone new](docs/guide.md).
- **Without a model, the steps Contexer prints no longer end in a PASS for nothing (#538).** `contract draft` wrote a draft
  whose one check was that the page loads, named `contract approve` as the next step, and `verify` then said "PASS: 1
  verified" for a feature the app did not have. It now stops before the app starts, saves nothing, and names `contexer setup`
  and the page about writing checks yourself. A contract of fixed rules that only loads the page is approved by nobody any
  more: not by `contract approve`, not by a yes or `--yes` in `run`, and not by `/contexer approve` on an issue. Nor is one
  where a weak model wrote no check that can run for a part of the goal, so that the page load Contexer adds was all that
  ran; with `[gate] judged = "block"` it is, because a judge decides that part. One that was approved earlier starts no run.
  `verify` and `replay` still pass it, so that no gate turns red with an update, and say that the pass says nothing about
  the goal. Where a page load can be the whole goal, a line beside the checks says that this is all they show. And a check
  you wrote that is too weak for what it says is no longer called a goal "a browser check cannot observe".
- **What `contexer doctor` tells you to write into `contexer.toml` works as it stands (#540).** After `contexer init` it
  said "Add [app] start = ...", and done to the letter that gave a second `[app]` table, or a command without quotes. It
  now says where the line goes in the file you have, with a command that fits your project where its files show one
  (`start = "python server.py {port}"`, uvicorn, Flask, Django, Node), or an example in its language (Go, PHP, Ruby).
  A `port` that `[app]` has already is not said again. `init`, `verify` and `run` say the same. `--json` keeps the reason
  in one line, and an `app` event of `run --json` has the advice beside it, as `advice`. A table that is there twice, and a
  text without quotes, are named in words with their lines: it was "Cannot declare ('app',) twice" and "Invalid value". The
  text itself is not repeated, as it can be a password.
- **A right app that saves data on a server no longer fails without a word on what may be why (#537).** Checks share the
  app's data. With no `[app] reset`, "After one note the count says 1 notes" failed with "3 notes" on a correct notes server,
  because the checks before it had added two. Such a failure now says so in the terminal, `report.html` and `--json`: "2 checks
  that ran earlier may have saved something that is still in the app's data." The end of a `verify`, `replay` or `run` says once
  how many checks may have saved something, and to set `[app] reset` if a check fails because of that; in CI, where the data
  goes with the job, only beside such a failure. It is a hint: no verdict and no exit code changes, and it is in no prompt and
  no answer to your coding agent. It is left out where the page did not open or the server answered 5xx, and where nothing had
  run before a check and it failed the same way again after it had saved something itself. `contexer init` writes a `reset`
  line to uncomment into the `contexer.toml` it makes, or names the setting among the next steps, and the usage guide says near
  the start when you need one.
- **A check that fails and then passes on another check's data is not called passed any more (#366).** In a project with no
  `[app] reset`, a list page that crashes while nothing is stored was replayed after a later check had added a row, passed on
  it, and counted as passed, "flaky". Now it is replayed before another check can save something, and a pass after another
  check saved something does not count: the check stays failed, says so, and the result names `[app] reset`. The same holds in
  `contexer run` for a check that passes after a turn that changed no file, also when the crash showed as a button that was
  not there, or a 429 came in between; when nothing else still fails, the run ends there and names the check and
  `[app] reset`. A second coding model you set has its turn first. A run that succeeds after a repair says
  when its checks began with what earlier attempts had saved. A GraphQL query does not count as something saved.
- **What this changes for a right page that is slow once, in a project with no `[app] reset` (#366).** An answer your server
  still owes the page is waited for before the second replay, at most 20 s in one check and 60 s in a run. A check that misses
  its target again is replayed a last time after all the others when none of them saved anything since, and is flaky when it
  passes, as before. When another check did save something it stays failed: with a page whose answer comes in pieces, that
  polls, or whose data is on another host, that is new. Set `[app] reset` to avoid it. A button that is really missing costs
  one more replay. Static sites and projects with a reset are judged as before.
- **An earlier check that stalled once is no failure of the attempt when nothing was saved since (#366).** With no `[app] reset`,
  one that failed once and passed alone always counted as broken, "on the data the other checks left", and cost a repair or an
  undone attempt. It counts as flaky now, unless another check saved something in between.
- **An order check that passes when nothing is sorted is flagged, also in a list that shows the newest item first (#367).**
  Seen live: for "pinned entries are listed before the others" a check added two entries and pinned the second. The guestbook
  lists the newest first, so the order was there before the pin, and an app with no sorting was proven 6 of 6. The flag knew
  only lists that add at the end, and only an order over a role, not over a test id. It says what settles it: a second check
  that adds the entries the other way round, when each of the two orders only the entries it added. An app that does not sort
  fails one of them and a right app passes both, also one that keeps its rows. Such a pair gets no flag, and an order limited
  to a check's own tag (`listitem "q7"`) is no longer said to pass in no correct app.
- **A sign-in that failed is said at once, also when your app's server hangs (#575).** After the step had failed, the page was
  asked for what it says ("Invalid email or password"), without a limit, and a page that is being left answers only once the
  next one comes. With a server that never answered the run stood still, with the reason already known.
- **A sign-in no longer loses its click, and one that worked no longer fails (#543, #580).** On a server that has just started, a
  cover that came over the button with the pointer took the click, nobody noticed, and the sign-in failed later for a reason
  that was not the right one. The click is made again now, or the step says what covered the button. And when the page was too
  busy to answer the click or the key within the step's 3 s, the sign-in failed although the app had signed you in. What was
  sent counts as made now, in a sign-in only, and the `expect` of `[auth]` decides.
- **Two warnings about a drafted check no longer say that no app can pass one that a right app passes (#551).** "A filter that
  works hides it" was said of "Active", which shows the tasks that are *not* completed, and of an entry that got its note as
  it was added. "The goal puts what is acted on first" was said of "open tasks are shown first, then the completed ones", of
  "new tasks are shown first" beside a "Complete task" button, and of a "Pin" that is pressed twice. Such a warning also goes
  to the model for the one correction a draft gets, so a good check could become a worse one. Both are now said only when the
  goal says in plain words what the filter keeps, or that all marked items come first. A goal in other words gets no such
  warning, nor does one that reports a fault ("when I complete a task, it goes to the top").
- **`--yes` no longer stops at a check that presses "Undo" in the row it just deleted (#568).** Beside a check that expects the
  row to be gone, Contexer said that no app can pass both. One that shows "Undo" there for a moment passes both. A "Cancel order" there still stops it. You are still
  told of the two.
- **Without a model, a word that a goal has in quotes is no silent pass any more (#571).** For `The "Bill" page also shows
  the tip alone` fixed rules check that "Bill" is on the page, which it is before anything is built. `contexer contract
  approve`, a run, an issue and the gate now say what such a check is worth. `contexer run --contract` says "No model is
  configured" where that is the reason, and the refusal of a contract that an earlier version approved says what its approval means.
- **On Windows a stopped command is gone with everything it started (#583).** Contexer went on when the first process had
  ended. The others ran on for a moment, up to 0.2 s where it was measured: a server still had its port, and a command could
  still write into your project after its files had been put back. Contexer waits until none of them runs now, 5 s at most.
- **Two runs that start in the same second never share a folder (#524).** Once in 65,536 times they drew the same name, and
  the second one ended with `FileExistsError` before it did anything. It now draws another name.
- **A word the check language does not have is not dropped from a draft any more (#498).** Seen live: a model wrote
  `"negate": true` beside an error that must not be shown yet. The word was ignored, and you were asked to approve that the
  error is shown. Such a check now goes back to the model with the word to use, in `contexer contract draft` too. What you
  approved before runs as it did.
- **A correction reaches the checks it is about (#375).** The model that redrafts your checks was shown their names and
  descriptions, not the steps and expectations you had read and corrected, so it wrote new checks and left the wrong ones.
  It sees them now. A line then says which checks your correction changed, added and took out, and which stayed.
- **A correction can take out the assumptions it made wrong (#598).** Seen live: two corrections made 12 lines of 5 under
  "Assumed without asking", with the same assumption three times in other words and one that the correction had just called
  wrong. All of them went to the coding agent. The new draft can now take out those your correction made wrong or that it
  words anew, and a line above the checks names each one it took out. What it does not name stays. A choice between two
  readings of your goal, an answer you gave and an address that was guessed are never taken out this way.
- **Two checks with the same steps that expect the opposite are flagged at the approval (#499).** Both pass only on something
  that is shown for a moment, and it was noticed only after the coding agent had worked for them. You decide which one is wrong.
- **A check that looks inside a list item your page does not have is flagged (#501).** On a page whose rows are plain blocks,
  drafted checks typed into `"Loan amount" in listitem "Car loan"` and no app could pass them. The model that drafts is told
  what the page has and may correct such a check once, and only to that. What it leaves as it was is flagged at the approval,
  and what you corrected yourself is not touched. A `click` can say `"exactly": true` now: "Save" is not taken for the
  "Save loan" of another form then.
- **A step that presses "Pin q3 alpha" in the item "q3 alpha" finds the "Pin" there (#589).** One of six drafts named
  every button this way, and all of its checks failed an app that is right, with a "Pin" in each item. The evidence says
  what was pressed. With two such buttons in the item, none, or another name, the step fails as before. So it does where the
  name may be the kind of the item: "Milk" beside a link "Oat drink".
- **A step that presses "Edit Car loan" finds the "Edit" in the row "Car loan" (#435).** Seen live: a goal said that each loan
  has an "Edit" button, the draft named it like the "Delete Car loan" beside it, and none of the 15 checks could be
  performed on an app that had what was asked for. When nothing has the whole name for as long as the step waits, not even
  hidden, the one row of that name is looked for, and its own button or link is pressed. The result says so, and so does
  the answer to an agent that presses it. Two such rows, two such buttons, a longer name, or a button that may belong to
  something in the row (a payment of the loan): the step cannot be performed, as before. An expectation still goes by the
  whole name. A step that runs out of time now names the same time in each replay.
- **A row that says more after a step is still found under its heading (#489).** Seen live: a medicine is in today's doses
  and in the current medicines. After "Save" its row in the second list said "Atorvastatin 20 mg 20 left" and the first
  still just "Atorvastatin 20 mg", and five right checks of five failed on a right app. The row a check found under a
  heading is known again now when no other item there had the name in it and it still says all it said before. A longer
  name in a list where the item was never seen is still another item.
- **A check that only says what is gone is flagged (#381).** "Delete the task, and its row is hidden" passes on an empty page
  as well as on one where the task was deleted, with or without `no_errors`, and nothing said so. The flag names what is
  missing: something that must still be there, such as another row or the heading of the list. The drafting model is asked
  once to add it, and is told the rule before it writes. Its answer is taken only when the check still says all that it said,
  and code can tell that a right app still shows what it adds: an element that the page has by that role and that whole name,
  or whose name the goal quotes where the page is not known, and no list or region, which is not visible once it is empty.
  Otherwise the flag stays. Contexer adds no expectation itself, and
  refuses no approval for it. The name of a row, or of another item typed into the same field, is no longer flagged as held
  before in a check that expects something else to be gone.
- **A check that expects an empty list to be visible is flagged (#476).** A check that adds a task, removes it and expects
  `list "Tasks" is visible` fails on an app that does just that, because an empty list takes no space on the page, and the
  repairs would go into an app that is right. It is flagged when the page as read shows the list empty and the steps leave
  nothing in it, and the drafting model is asked once for the heading of the list in its place.
- **Two things that a draft does check are no longer said to be missing (#477).** The "Cancel" of a question such as "Delete
  this note?" was asked for a check that types a text and cancels it, where nothing can be typed, and the drafting model then
  wrote a check that holds on every app. And a check that saves two notes one after the other was not seen as "save" done to
  two items.
- **The warning about a name that is part of a longer one is said once (#478).** It stood under every check that pressed
  "Delete", once for each longer name: twelve times under seven checks in a live draft. It now stands under the first such
  check only. It is not said at all where the shorter name is looked for in an item and no check looks for the longer one in
  an item, as with "Delete" in the card of a note and "Delete note" in the dialog.
- **A check that "Cancel" keeps an item is no longer flagged as saying nothing (#481).** After "Delete Buy milk" and "Cancel",
  that `text "Buy milk" is visible` was said to hold before the steps ran. That it still does is what such a check asks.
- **A text that is cut off is found also in a card with a round light in its corner (#494).** Any gradient over a box
  counted as a preview that fades out on purpose. So the text said nothing, and a change that took only the light away
  was told that the cut-off text came with it. A fade is now what hides the text at the edge where it is cut: a bar of
  colour, a sheen or stripes are none.
- **A folded text whose fade lies over it from beside its box is no longer reported as cut off (#506).** Nor is one with
  the fade in a wrapper inside the box.
- **A row is no longer what its closed dropdown offers (#413, #455).** When each row of a list had a dropdown with "Rent" in it,
  the check "a list item Rent is visible" passed on the row "Lunch", so an app that did not add the row passed. The text of a
  row held every option too: "change the category to Rent" passed when nothing changed. A row now says what a person
  sees of it: the chosen option, and no part that is not drawn. When only such a part has the name, the evidence says so.
  **What changes for you:** a check that found a row only by such a part fails now.
- **A group with a heading or words of its own is not counted as one of its items (#414).** In a list "Dairy" with one "Milk"
  in it, `listitem "Milk"` was two, so a check that adds a second one passed on an app that dropped it, and a click in the
  row "Milk" was refused. A group counts when its own words, a label or a field of its own say the name. One with no
  words but those of its buttons is counted as before, because it may be a card whose fields are list items.
- **A row whose words run together is found inside a `within` too (#415).** React writes "RentDelete" for a name and a
  button. On the whole page that row was found, and in `region "Expenses"` it was not, so an app that was right failed.
  A click on such a list item, table row or tree item finds it now too. A button or a link is still pressed only by a name
  it has as it is, so "Save" does not press "Save", "3" or "Saved".
- **An app with its own global `class Node` is read as any other (#462).** On such a page, common for lists, trees and
  graphs, a row whose words sit in neighbouring elements was not found, so a check that expects it to be gone passed, and
  a click within a row failed. The same for `Document`. When a page cannot be read at all, as with a `class Element` and
  the newest Playwright, no check passes any more because something was not found on it.
- **A check on a name with a slash works (#475).** A row "Dentist 12/25/2026" or a button "Export CSV/PDF now" ended the
  expression that the browser is asked with, and the check failed whatever the app did. So since 0.11.0.
- **A run whose agent used `git mv`, `git rm` or `git commit` itself is handed over (#357).** The checks passed, and the pull
  request ended in git's own error: "pathspec did not match any files" for a file the agent had moved or removed with
  git, and "nothing to commit" when it had committed all of its work. Its commits are now the change; what is read
  before a push reads them as before.
- **A model call that is cancelled at once is stopped (#461).** With OpenCode or Claude Code as Contexer's model, a call that
  was cancelled in its first moments (Ctrl+C, an agent's time limit) still started the program and sent the prompt, for
  an answer nobody waited for.
- **Your app, its reset and your tests no longer work on the server that `.env` names when they would not without
  Contexer (#442).** Contexer gave every process it started the values of `.env` as variables, and those win over a file.
  So an app with a hosted server in `.env` and a local one in `.env.local` ran on the hosted one, a reset written for
  `.env.test` emptied the database of `.env`, and so did a test suite that reads no file and falls back to a local
  database. This is so in 0.6.0 to 0.11.1. If you have used one of them on a project whose `.env` names a live server or
  database, look at what is stored there.
  **What changes for you:** nothing of `.env` is given to the app, its services, the install, the reset, your test
  commands or a git hook that runs when a change is handed over. They read their files themselves. If your app reads none,
  write `pass_env = true` under `[app]` in `contexer.toml`. When the app or the reset fails, or a check fails, and what was
  printed names a variable of `.env`, the message names it and the setting, and a run stops before a coding turn is paid
  for. Do not use the setting beside a `.env.local`: the value of `.env` would win, and the start says for which names. A value that changes in `.env` during a
  run now reaches the app at its next restart (#361).
- **The coding agent gets no key from `.env` but that of its own model (#448).** It got every name that ends in `_API_KEY`, `_AUTH_TOKEN`
  or `_ORG_ID` and four `AWS_` names, `STRIPE_API_KEY` among them. A variable wins over a file, so `npm test` typed by the
  agent used the live key of `.env` although `.env.local` holds a test key. It now gets the key of the provider its model
  is from (the `AWS_` names for Bedrock), and names that OpenCode's configuration refers to as `{env:NAME}`. If the agent
  needs another one, for example for an MCP server, export it. When a turn fails and names such a variable, or its model is
  not found, the message says what was not given. An app that uses the same provider as your agent still gets that key in
  what the agent types.
- **A text on `visible` or `count` is not dropped without a word any more (#427).** `{"kind": "visible", "target": ...,
  "contains": "Bread"}` passed on a page without "Bread": only `text` and a few others compare. Such a field is now
  refused when a check is drafted, edited or approved, with the kind to use. If you have approved one before, it runs
  as it did, and its line says `not checked: contains "Bread"`: write it with `text`, then approve again.
- **The lower bounds of Contexer's dependencies are versions it was tested with (#408).** They were so wide that pip once
  worked for 15 minutes on an install and then gave up. A weekly job now runs the whole suite on exactly the lowest
  versions. The README names `uv tool install contexer-agent` first, as the guide does. If you install Contexer with
  `pip` into an environment that pins an older `pydantic`, `httpx` or `playwright`, use `uv tool` or `pipx`: both give it
  an environment of its own.
- **An app in an endless loop no longer holds a run up for ever (#471).** A page whose script never gives the browser back
  answers nothing, and the check on it never ended: the run stood still, and in CI the job ran into its own limit with no
  report. After 15 seconds without a sign of life the page is now closed, the check fails with "the page stopped answering"
  and names the step before it, and the other checks run. The sign-in and the first look at your app end the same way.
- **A draft for a page behind a sign-in stops in seconds when there is no `[auth]` (#407).** Without a sign-in set up, the
  checks were drafted from the sign-in page. That took minutes, and none of them could work. `contract draft`,
  `verify "GOAL"` and `run "GOAL"` now stop before a model is called and print the `[auth]` section to add, with the
  address and the fields of the app's own sign-in page. `--signed-out` drafts all the same. A page that is still loading
  on a dev server is waited for up to 60 seconds before it is read, as its first answer is.
- **A draft says what it is doing while it does it (#270).** With its output in a file, a pipe or an editor, `contract draft`
  printed nothing for minutes and then everything at once. It now prints a line when each step begins: starting the app,
  signing in, reading the pages, asking the model, trying the checks, and asking and trying once more. On a terminal the
  live line says the same. `contexer run` does it too when it drafts without its own agents.
- **A check that loads the page again before it reads a value is not flagged any more (#344).** "Fill, save, open the page
  again, the field has the value" was said to pass whatever the app does. It is the check "still there after reloading" needs.
- **"No flag is left" is said only when none is shown (#497).** After its one redraft a draft could say so right under a check
  with a flag: only what goes back to the model was counted.
- **A check waits until the app has saved before it opens the page again (#460).** Found through a test that failed once:
  between a click on "Save" and opening the page again there was no pause. With a server that needs 0.1 s to store, a wrong
  app that says "must be more than 0" and stores the 0 all the same passed the check that is there for it, and a right app
  failed its first replay. A check now waits for the answer to what its steps made the page send, at most 10 seconds, and
  does the same before it asks the server itself. A page that polls costs only a short pause. A request that never got its
  answer is named in the evidence. Approved checks profit without a change.
- **A page that still loads is no proof that something is gone (#325).** "Is hidden", "at most 2", "is not ticked" and "is
  empty" are true for a page that has not drawn its data yet, so a check on a slow app passed before the wrong item came
  up, and was reported as proven. They are now judged when the page waits for no answer and nothing on it changes, after
  what must be there, and once more at the end. A page that is not done after 10 seconds is judged all the same, and the
  evidence says why. **What changes for you:** a check that passed only because it looked too early can fail now.
- **A click on a link no longer fails because the next page is slow (#482).** A click had 3 seconds, and the page it opens
  had to come within them. So a check on a right app failed when the server needed 4 seconds for the next page, as a dev
  server that compiles it does, and the repair was sent to look for a link that was there. The page now has the 15 seconds
  a `goto` has. When it does not come, the check says which page the step asked for.
- **A box that is ticked when the server has answered no longer fails a check (#387).** Many apps keep a checkbox as it was until
  their server confirms the change. A step on it failed right after the click, and when the page drew the box anew meanwhile it
  was clicked several times. Every box gets one click now and is read until the step's time is over, in a row and elsewhere.
- **A checkbox that the app hides behind its own label can be ticked (#517).** Tailwind's toggle is the usual one, and coding
  agents write it often: an input of one pixel, and the switch that everybody sees drawn beside it in the label. The step aimed
  at the input, so a right app failed. It clicks the label now, where a person would, and never on a link in it. The switch
  that W3Schools teaches, whose input has no size at all, counts as in sight by its label, for a step and for an expectation
  about its tick: beside a visible "Paid in cash", a check on "Paid" used to tick and read that one.
- **A step on a box says "clicked it" only when it was clicked (#386).** A disabled box, one that another element covers and a
  radio button give their own reason, so a repair does not look for a click handler that works. A covered button says so too.
- **A check types into the form it has just opened (#445).** Seen live: a page has a form to add a loan and "Edit" opens
  another with the same field names. The check pressed "Edit" and typed into the first form, so a right app failed, and the
  coding agent renamed a field to satisfy it. Of several elements with one name, the one that came with the opened form is
  now used, and the evidence says so. When a check fails after using one of several, the coding agent is told that the app may
  be right. A page or a computer that is busy at that moment is waited for (#469).
- **A draft is made from the part of the page the goal is about, and from the app's own data (#351).** Seen live: a page
  was cut after its first 4,000 characters, and the two loans the goal was about came after that. A draft now gets up to
  12,000 characters of a page. Of a longer one it gets what is nearest to the headings and names the goal uses, and a
  line says how much is left out. And the rows that `[app] reset` puts in are given to the drafter of
  `contexer contract draft`, `contexer verify "GOAL"` and of `contexer run` without a crew model too: only the Intent
  agent had them, and the others invented names. Both are masked and marked as data.
- **A draft no longer expects what an earlier run left in the app (#351).** Seen live: a check of a run had saved 8,111 as a
  loan's amount, and the next `contexer contract draft` expected "Balance $8,111" in five checks, though `[app] reset`
  puts 8,000 back before every one. The reset now runs before the page is read for a draft. When it fails, that is said
  beside the draft. For a goal from an issue it is not run on an app at `--url`.
- **A wrong value for something nobody changes does not cost a repair (#404).** Seen live: a check edited one loan and
  expected "Rate 0%" of the other, which has always said 6%. A program now reads the rows of the page's lists and gives
  them to the draft. A value that differs from the page, in a row no step touches, is flagged. When the check says that the
  other rows stay as they are ("changes only that loan") it is sent back once, and only the page's own text is taken for it.
  In a run, such a check is compared with the page as it was before the change. When that said the same, no coding turn is
  spent on the check, and a person is told both texts. A row that the change broke is repaired as before, also when an
  earlier run had broken it in the same way: the data is put back first.
- **A command that hangs no longer uses up a repair round (#434).** Seen live: two of the coding agent's searches never
  ended, each cost one of three attempts before a file was changed, and nothing was left to repair the one mistake in the
  work. The agent still goes on in the same session, now without using a round, at most three times in a run. The summary
  and the pull request say how many turns were stopped so.
- **"Not saved" is checked in a way every layout can pass (#405).** Checks expected the old row beside its own open form,
  and an app that shows the form in place of the row was repaired for it. Code now moves those texts to checks of their
  own: one after the form's "Cancel", and one after the page is opened again, where a refused value that was saved is seen
  all the same. What the list shows while the form is open is not looked at any more, and the check says so.
- **The values of an open form are read from its fields (#404, #405).** Seen live: a check pressed "Edit" and expected the text
  "8000", which a field holds and the page writes "$8,000". No right app could pass, and the coding agent added a line to the
  app to satisfy it. Such a check goes back to the drafting model once, and its answer is taken only when it reads each
  value from a field of its own that did not hold it before the form was open. What is left is flagged.
- **Two good answers of the drafting model are no longer refused.** A check that types 9102 and expects "$9,102" counts as one
  that sees what it typed, and a new check may say that a row is still there. That closes no gap by itself.
- **A cancelled number is looked for as the page writes it.** On a page that writes "$8,000", a check that typed 9999, pressed
  "Cancel" and expected the text "9999" to be gone counted as proof, and passed on an app that had saved it as "$9,999".
- **A `goto` to the address a check is on loads the page also when the address has a "#".** A browser does nothing for
  such an address, so a check that opened `/#/loans` again to see what was saved read the page it already had. An approved
  check of that kind can fail now where it passed: on an app that keeps in memory only what the check says is saved. Where
  the app itself writes another address after the "#", a check has to open the page without it first.
- **A redraft can no longer drop that another row is still there.** "Car loan" was flagged when a button "Edit Car loan"
  holds it too, and an answer about something else could then leave it out. It is all that catches an app that deletes both.
- **A draft is not made from a loading screen (#419).** Seen live on a busy computer: a page ran its own script for some
  seconds before it asked for its data, and the checks were drafted from "Analyzing your financial data...". A page is now
  looked at again once the browser is idle, and one that shows only that it loads is waited for, as long as a page that asks
  for things was before (15 seconds, 30 for a dev server Contexer starts) and at least 10 after it was opened. When it still loads then, the model is told and "Drafted from" says so. A page that may be loading (a
  turning wheel, nothing shown at all) is waited for up to 10 seconds.
- **A draft says when a check expects a control to be gone that is always there (#346).** Seen live: two checks expected
  "Save" to be gone after a form closed, and the page has always had "Save profile and spending", which holds that name. No
  app could pass them, and the last repair was spent on it. The person who approves the check is now told, with what can be
  expected instead. The expectation itself stays: elsewhere it can be all that catches a wrong app. An approved check of this
  kind is now in doubt too when it opens the same page again: it was not, and got repair turns.
- **A check can say that it means the control called exactly that (#346).** With `"exactly": true` on a `hidden` expectation,
  "Save" is gone when its form is, also beside a "Save profile and spending" that was there all the time. Every other failure
  stays one. The drafting model is asked once whether it means that, and only where no wrong app can pass for it. When the
  check opens the page again after "Cancel", where every form is closed, one that looks right after the press is added.
- **"Edit Car loan" is no wrong name when the goal asks for an "Edit" button (#404).** It was sent back as a step the page
  does not have, and that used up the one redraft of a draft.
- **A coding turn whose answer was cut off at the model's output limit no longer counts as a finished turn (#425).**
  OpenCode reports no error then, and what the model had not finished writing is not saved. The same session is now
  asked to go on in smaller pieces, up to three times in a turn while it gets something done in between. The same when
  the model is cut in call after call, which OpenCode would go on with until the turn's time limit. When that does not
  help the turn ends and says why. Files it did change are checked as they are; in a turn that a review asked for, the
  run goes back to the attempt that had passed, as it does for any such turn that did not end by itself.
- **A DeepSeek deployment on Azure is called through the chat API (#425).** Through the Responses API it stopped at
  4,096 output tokens whatever limit was asked for. For another deployment with the same trouble, `docs/usage.md`
  ("When an answer is cut off") has a provider entry to copy.
- **An earlier check that also fails on the code as it was found no longer costs the attempt that proved the goal
  (#370).** Seen live: attempt 3 proved the whole goal and was put back to attempt 2, because two checks of another
  page failed on rows that Contexer's own checks had stored and `[app] reset` does not clear. To make them pass, the
  coding agent had deleted every row of two tables. An earlier check that passed before the first turn and fails now
  is replayed once on the code as it was found, with the data as it is now:
  - When it fails there in the same way it is **not judged**: not counted, not sent to a repair, never called proven,
    and named with what it saw on both codes. The attempt is kept. That it fails on both codes does not say why, so
    the run **always ends Needs human**, with a draft pull request and the check at the top. Nothing excuses such a
    check, a count that grows on both codes neither: a form that now stores two rows for one submit does that too.
  - **The run of #370 itself would end Needs human, not succeeded.** What the change gives that run is the attempt that
    proved the whole goal, kept, in a draft pull request, and no turn spent on the two checks.
  - To avoid the question, set `[app] reset` to a command that puts the data back before each check: rows of an earlier
    check are then never why one fails.
  - When it passes there it is a regression as before, for the rest of the run, and the repair prompt says that the
    data is not why. When it fails there for another reason, when the app's server fails there (a 5xx is no answer),
    or when it could not be asked, it stays a regression too. For a `count` the same way means too many on both, or too
    few on both, whatever the number is and whatever the elements are called. In any other text a number may be larger
    there, where the check is asked later, and not smaller.
  - It is asked once for a check in a run, and a later attempt is compared with what was seen then: one that repaired
    what the attempt before it broke is not charged for the rows that are left. It costs one start of the app and one
    replay of those checks. An app at `--url` cannot be asked, nor can a run whose coding turn changed an `.env` or a
    package. Nor is an answer taken from an app that may not be that code: its install failed, a service outlived its
    command (a container goes on without its client), or a program kept a database open that git tracks.
  - The app and its services are stopped before the files are changed and before they are put back, on Ctrl+C too. A
    run that is killed in between leaves `asking.json` in its folder. `contexer runs show` then says that the project
    holds the code as it was found and names the `contexer restore` command, and `--resume` puts the files back. While
    the files are as that kill left them, a new `contexer run` or the `--resume` of an older run does not start: it would
    take that code for the project's own. That is said before a draft is paid for, with the ways on; one keeps the files
    as they are now (delete that `asking.json`). Once one of the files that attempt changed was edited, or all were put
    back by hand, the next run says so in one line and starts.
  - With an app that does not end when it is stopped the code as it was found could not be asked: the attempt's files
    stay, and the run goes on.
  - A failure that a rule doubts (the page may be right) and one that nothing excuses are never the same failure. A
    check that stays a regression is repaired, doubted or not: a page did pass it. The one exception is below.
  - A repair that a review asked for is undone when an earlier check then fails on both codes. The run ends on the
    attempt that passed before it, as it does when such a repair breaks a check.
  - The next run names such a check as not judged since the run that could not judge it, and not only as already
    failing before the change. It can succeed beside it, and **its pull request is a draft too**, with the run that left
    the check to a person, until a later run sees the check pass before its first turn, or the check is removed. Running
    again is no way around the person. That goes for a check of a contract that never passed whole as well.
  - A run that is left to a person for such a check also says what a run that succeeds says beside its result: a coding
    turn that was cut off, a flaky check, a check that passed with stubbed responses.
  - **How a real regression is set aside by this, the likeliest way first:** a migration in the change that renames or
    drops what an earlier page reads. The page then fails on the old code too, as the database is already migrated. A
    table made again without its rows, a row the new form stores that an old page cannot show, a delete that no longer
    deletes, and rows a coding turn deleted do the same. Read the checks under "Not judged" before you merge.
  - A check that was set aside and passes in a later attempt is named in the result of a run that succeeds, because
    that pass may rest on data that has changed since.
  - A run that ends on an attempt which proved less of the goal than another says so, with what was held against the
    other one and the `contexer restore` command that brings it back.
  - New fields: `fails_as_found` (what each check saw on both codes), `fails_as_found_why` and `stale_since` in
    `decision` of `result.json`, and `not_judged_since` in `run.json`.
- **A repair is shown the part of the page its check is about, not the menu (#376).** Seen in two live runs: the
  coding agent, Triage and the Diagnoser got the first lines of the page, and in one Triage said that there was no
  Edit button on a page that had two. The page is now cut around what the step names: that element, its heading,
  its row and what is next to it, within the same limit. It says how many lines are left out and where, and when a
  name is not in this outline of the page. The page's start is shown only when nothing the step names is there. Its
  test ids are looked through too, up to 100,000 characters of them and not only the first 60. `report.html` shows up
  to 4,000 characters around it. Of an item named `under` a heading, that one is shown and not its namesakes. When
  the page does not tell which item a check means, or what is left was there before (#346, #350), an agent that asks
  through the MCP server or is stopped by the hook is not shown the page.
- **"matched 2 elements" says where they are (#376)**: `the first under "Today's medicines", the second under
  "Current medicines"`, at most three of them. Told only the number, a coding agent took the list role away from a
  correct list until one element was left. It is also told that each of them may be right, and not to remove, rename
  or hide one to leave one; so is an agent that asks through the MCP server or is stopped by the hook. This text is
  masked like the rest of a result, and then shortened.
- **The result says for which reading of the goal the checks passed (#371).** A goal such as "the borrower can
  correct the values of a saved loan" can mean all values or only the amount. The draft assumed the smaller
  reading, said so among other lines before the approval, and the run ended "Succeeded" with a half-built form.
  The model that drafts the checks now marks a choice that asks for less than the goal's words can mean. At a
  terminal `contexer run` asks about it before it shows the checks: `2` or your own words change the draft, `1` or
  Enter takes the smaller reading as your choice. Wherever checks are approved (a run, `contexer contract approve`,
  an issue) the reading stands beside them, "covers: ..." and "does not cover: ...", and a person who approves them
  settles it: the result then has one calm row, `Covers`. A later draft that does not mention a reading keeps it, and
  one that puts it in other words has both shown. One that says your correction settled it is a model's word, shown
  beside the checks and open until you approve, also when you had chosen the reading before.
  With `--yes` or without a terminal nobody is asked. The first line of a run whose checks passed is then "Checks
  passed for a model's reading of the goal: ..." instead of "Succeeded", with the other reading under it, and its
  pull request is a draft that says why, until a person approves the contract. A run that is left to a person says
  the reading in its pull request too. The report, the pull request, the
  issue comment, the MCP status and the last `--json` event (`narrowed`, `approved_readings`, `assumed`) say the same,
  and so do `contexer runs` (`first_line` in its `--json`) and `contexer runs show`. Each begins as the last screen
  does, with what the review disputes (#314) when there is that. `contexer verify`,
  `contexer_verify` and the stop hook add one line to a pass. A choice between two readings that the
  model did not mark is written out in the `Assumed` row. The Reviewer is given what was assumed and says which part
  of the goal the change does not do. Exit codes are unchanged, and a run in which nothing was assumed ends as before.

  **A yes at `contexer run --resume RUN --pr` is your approval (#371)** when only `--yes` had approved the checks: it is
  written into the contract, where the resume used to go on as if nobody had read them. That question now takes
  only `y` or `n`: the run was built against these checks, and `--correct` changes what done means.

  **If a merge gate is pinned to an older version** (`uses: contexer-agent/contexer-agent@v0.11.1`, or an older
  `contexer-agent` in the job): it refuses a contract that holds the new key `narrowed`, as it does any key it does
  not know. Move the pin to this version before you commit such a contract. The key is written only when there is a
  reading to say; every other contract stays readable for older versions.
- **The first line of a run says what a person has to read before merging (#355).** To pass a check, a repair turn
  renamed a button the goal never mentioned; the run said "Succeeded" and only the diff showed it. After a repair
  turn code now looks for a text of the app that the failure named, that is gone from the whole source and that
  neither the goal names nor a check you approved wants gone, and notes it; where it cannot be sure, it says nothing
  (`docs/data-and-limits.md` has what it misses). A high note of the review counts too,
  and a part of the goal that a model quotes as not done. A run with any of them begins "Checks passed · read 2
  things before merging: ...", names at most two, and has the notes right under it; the pull request, the report,
  the issue comment, the MCP status and the last `--json` event (`read_first`) say the same. A medium opinion stays
  in the `Review` row, one line marked "a model's reading", and the first line stays "Succeeded". Such a note starts
  no repair, and exit codes are unchanged. A run with nothing to read ends as before.
- **No control or direction character reaches a pull request, an issue comment or the MCP answer (#371).** What an
  app, a model or a file wrote could hold ESC sequences and characters that show the rest of a line backwards. They
  are taken out where such text is made harmless for GitHub and for MCP, but for a pair of isolates around a word,
  which changes nothing outside it; the terminal shows a direction character as its code, as it does for control
  characters. A long text is cut between two drawn characters, and at a word when that keeps most of it.
- **A step finds its row again when the page draws the row anew while the step waits (#372).** A step with a target
  `within` an element looked that element up once. After a save the page replaced the row, and the step waited in
  the old one until its time was over: the check said that a button was not there which a person saw. Every step
  that takes a target (`click`, `fill`, `press`, `select`, `check`, `uncheck`, `hover`, `upload`) now looks the
  element up again for as long as it waits, in the time it had before. No action is made twice: a `check` in a row
  that its own click draws anew was clicked again before, and is now clicked once, and read for as long as the
  step waits. When a row called just the name goes away, one with a longer name that stood beside it is not taken for
  it ("Milk shake" for a "Milk" the app dropped again). When the name fits several rows of one list and one is left,
  that one is refused too, and the reason says to write the whole name. An element that is there twice is refused
  with the same words, after a third of the step's time instead of at once (1 s, 2.5 s on a dev server), because a
  dialog or a message that names the row may stand beside it for a moment.
- **"The text changes" no longer passes on an app that did nothing (#420).** `changed` compares with the text from before
  the steps, and that was read once, as soon as the first page had loaded. A list that the app still had to fetch was
  not there yet, and a check that begins with a `goto` was not on its page yet. Any later text then counted as a change,
  so a button that does nothing passed; "stays the same" failed on a right app for the same reason. The text is now read
  right before the first step that acts, on that step's page, once the page has fetched its data. An element that is not
  there gets the time an expectation has, and one that the steps bring up still counts as a change.
  - **A check that passed before can fail now**, and is left to a person: no coding turn is spent on it. That is so when
    a later `goto` opens another page where the text differs, and when an earlier step brought the text up and the last
    ones changed nothing in it. Let such a check say what the page has to show (`equals`, `contains`), without `changed`.
  - A check with `changed` takes about half a second longer. When the element is not there before the steps, or the page
    never stops asking for something, that is about 2 s (5 s on a dev server), once, however many steps the check has. An
    element that is gone after the steps takes as long again. No other check takes longer.
- **An app that is slow to answer after a restart is not taken for stopped (#432).** An app or a service can outlive its
  start command, as a container does, and Contexer looks for it on its port. A connection that took more than half a
  second counted as a free port. The app was then started again beside the old one, and the checks judged the code from
  before the change: a right change failed, and further turns were paid for. The system is now asked who listens there,
  and on macOS, which cannot say, the port gets longer to answer. There, a port is not taken only because `::1` is
  silent, as behind a firewall that drops IPv6 (#430).
- **The coding agent is told the project's own name (#377).** The first instruction named the project after the
  last file Contexer saw in it ("Project: route.ts"). It is the folder's name again, and so is what the Intent
  agent and `contexer test` are told.
- **A change to a local SQLite database is named while the app has it open (#373).** In WAL mode a commit goes to
  the `-wal` beside the database and the database itself stays as it was, so a migration the coding agent ran under
  a running dev server was named nowhere. A run now compares what SQLite finds in the database. One that was only
  opened and read is not named any more either, when that made SQLite copy the `-wal` into it.
  **A run that said nothing before can now name a database, and its pull request then opens as a draft.**
- **`contexer restore` says which local databases it did not put back (#373)**: those that the snapshot does not hold
  and that were written to after it was taken, by the coding agent, the app or a check.
- **What git ignored when a run began is not in its pull request**, whatever the ignore files say by the end. Such a file is
  left out of the commit and of the issue workflow's patch, the note names it, and the pull request is a draft.
  - When a commit of the coding agent's own holds one, nothing is pushed. The note says which commit and which file, and
    the work stays on the local branch.
  - The files of another repository inside the project, a submodule or one of its own, are held back in the same way.
  - A file that is in git goes as before. So does one the run makes, unless git ignored its whole folder and had no file there.
  - **If a goal asks for something git ignored to be committed, such as a build folder, commit it yourself** or change the
    ignore rule before the run.
  - What is read before the push is the commits that are pushed, after your hooks ran. **A pre-commit hook that stages more
    than the change, such as `git add -A`, can now stop the push** when that takes in a file that was yours and not in git,
    a file git ignored, a workflow or a secret. The note names it.
  - `--resume RUN --pr` goes by what was ignored, or not in git, when the run first began, and reads the commits made since then too, but
    not those the remote's base branch has: what you pulled in while the run was stopped is not this run's. A run that
    0.11.1 or earlier began goes by what is so when it is resumed, and the note says so. While such a run has commits that
    the remote does not have, its work stays on the local branch, because one of them can be the agent's and nobody read it.
- **A note that says "Not pushed" names every reason at once** and the commands that push the branch without what it
  names. They make one commit of all since the run began, because a commit that takes a file out again still sends it.
- **The warning before a run about commits that the remote does not have** names the files in them that git is told to
  ignore, or that hold secrets by their name, and with `--resume` those that git did not have when the run began. They
  go out with the pull request. Nothing is stopped: they can be yours.
- **The secret scan before a push reads every file of the change as text**, also one that a `.gitattributes` says not to show
  in a diff, one with a NUL in it and one in UTF-16, and it reads each to its end. A real binary file is read too, which
  can take 2 s per MB on a busy computer.
- **A key written into the `[app] reset` command is masked in the reason a reset failed**, as what the command prints
  already was. That reason is in the result, the report and the pull request.
- **A change to a submodule stops the push** as before, now also when `.gitmodules` says to ignore changes in it.
- **Going back deletes and writes over only what a snapshot holds.** That goes for a run that goes back to an earlier
  attempt and for `contexer restore`. Something else that stands where a file is to be put back stays as it is, is named,
  and the rest is put back. Move it away and restore again to have that file too.
  - What git ignored when the run began is in no snapshot of the run and in no diff, whatever the ignore files say later.
    It stays when a run goes back, and the run and `contexer restore` name it when it is no longer ignored.
  - A link to another folder (a Windows junction) that was not there when the run began is left out and named, and the
    pull request is a draft. Its files are not in the commit.
  - When a folder of the project cannot be looked at, nothing is put back there, and that is said.
  - When a program keeps a file open, `contexer restore` says that it restored the rest and how to go on, and no longer that
    nothing was restored. A file the run made that could not be deleted is named. An undo that was stopped can be run again.
  - A file the run made in a folder that only holds ignored files, and is not ignored itself, is recorded now.
  - For a run that 0.11.1 or earlier began, `contexer restore` goes by what is ignored now. It too deletes and writes over
    only what a snapshot holds.
  - The names of what was ignored stay in `~/.contexer/runs/` after the run has finished, until `contexer runs prune`.
- **A right change is no longer undone for an earlier check whose item the page does not tell any more (#421).** An approved
  check of "Groceries" `under` "Categories" passed, and a change put a line of explanation between that heading and its
  list. The check is then refused, because the line may be the title of another list. The coding agent was told to repair
  that regression first, before the new work. No coding turn is spent on it now, as for a check of the goal itself. It is
  still reported as a regression, and the run ends Needs human, with what to correct in the check. Any other check that
  passed before the change and fails after it is repaired as before.
- **A snapshot no longer fails on Windows when SQLite deletes its journal at that moment (#431).** Windows still lists a
  file that is being deleted and answers "Permission denied" to who opens it. SQLite deletes `app.db-journal` after
  every write, so a run could end with "app.db could not be recorded" though nothing was wrong. The database and its
  logs are now read again, for up to 5 seconds, as when the app wrote to them meanwhile, and at least once more when a
  stalled machine took longer than that for the first reading. A file that stays closed gives the error it gave before,
  with its name, and no snapshot is made without it.
- **A browser that does not start costs no coding turn and is not called an app that cannot be reached (#429).** When
  Chromium did not start, on a machine short of memory for example, the attempt said "Application unreachable" and the
  coding agent was asked to repair an app that had nothing wrong with it.
  - A start that fails is made once more, in every command that opens a browser for checks. It has up to 90 seconds
    each time.
  - When that fails too, the run ends **Needs human** with the browser named as the reason. No repair turn is sent and
    the attempt's files stay, also those of a repair. When it happens before the first turn, nothing is spent on the
    coding agent.
  - The same holds when the browser does not start for the sign-in or for the checks themselves. A sign-in is then not
    said to have failed.
  - `contexer verify` and the MCP replay name the browser too, and end as an error (exit code 3). A browser that started
    for the page and not for the checks was "needs action" (exit code 2) before.
  - An app that does not answer is handled as before.
- **The end of a run that needs you is a few lines, not a page of running text (#492).** Seen live: a run ended with 45
  lines in one paragraph. The same doubt was written out for each check it was true of, and the one thing to do stood in it
  twice. When a run did not succeed and its reason is longer than 500 characters, the terminal now shows the outcome in a
  sentence, each cause once with its checks by their titles, the earlier checks as a count, and what to do. That run ends in
  14 lines. The whole reason is in the report, which is named there, and in `run.json`, `--json`, the commit message and
  the pull request, as before. A short reason, every success, a run that was stopped and one that replayed no check are
  printed as they were.
- **A text on a background that stays on the screen is no longer called unreadable further down the page (#530).** Many
  pages lay one dark or drawn layer behind everything (`position: fixed; inset: 0`). `contexer look` took it to lie behind the
  first screen only, and called white words below that white on white. It lies behind the whole page now. Such a layer
  often takes the colour of the part that is on the screen, so a pale text on it is looked at in the very middle of the
  screen too, and has to stay pale there. A header, a cookie bar or a button at an edge is still no background of the
  texts that pass under it.
- **White words are no longer called unreadable on a page that changes its own background with each part (#547).** Such a
  page is light at its top and dark once a dark part is in the middle of the screen. `contexer look` judged the words of
  that part on the background of the top, 1.04:1. A text that is pale on the page itself is now brought to the middle of
  the screen, and when it stands on another background there, one it could be read on, its contrast is "not judged". Nobody
  says that it can be read either. What is on the first screen is judged as before. All of it takes 3 seconds at most for a
  page.

## 0.11.1 — 2026-12-25

**If you use the merge gate, replace its workflow file:** move `.github/workflows/contexer.yml` away and run
`contexer init --ci` again. The old file keeps working and is only partly protected: a pull request's code runs in
the job that can post the gate's result. The new one posts it from a second job.

Upgrade, and read the Security entries. If you ran an earlier version in a project you did not trust, change the
model keys you had set. If a report, a pull request or an issue comment of an earlier version may show the start of
a password or a token, change that one.

What behaves differently:

- An address or a `${NAME}` in a project's `.env` counts in fewer cases, and the coding agent is no longer given an
  address from there. The command says which name it did not take, and why.
- Checks nobody has approved are not run on a live site without `--allow-remote` (exit code 2).
- An `order` check reads more of each item and can get another answer.
- A run starts the app again before it judges a change, so what a service kept in memory is gone between attempts.
  A run whose app or service finds its port taken ends and asks a person, instead of paying for repair turns.

Not solved yet: on a page with many similar rows most drafted checks named the wrong place. A check can now say
which of two lists it means (#350), but no live run has measured how much that helps, so read the checks before
you approve (#351, #371). That is the work for the next version.

### Security

- **A secret is masked before a text is cut, so no part of it is left at the cut (GHSA-7p8c-hjv4-r83g).** Up to
  0.11.0 many texts were cut to a length first and masked afterwards. A password or a token that began before
  the cut was no longer whole, matched nothing, and its first characters stayed: in the evidence of a failed
  check (an element's or item's text, an attribute, a near match, a dialog, an error, a request answered 429,
  the sign-in page's message), in the page and the diff `contexer test` shows its agents, in the page a draft is
  made from, in why a model or a sign-in failed, in what git or a commit hook printed when a hand-off failed
  (which the issue workflow posts as a comment), in the comments of an issue as an agent is given them, in what
  an agent's tools and prompts quote of a file, a diff or a command's output, and in a command the coding agent
  ran (`trace.jsonl`, the live view). Two texts were kept without being masked at all: a coding turn's last
  message, its error and why it stopped (`run.json`, `result.json`, the report), and what a project command that
  failed in the review had printed (`run.json`). All of these are now masked first, and a value of 8 characters
  or longer is also found where the page breaks it over two blocks or puts a zero-width space in it. Code that
  cuts a text where nobody named the secrets still masks the keys and tokens in the environment. The secrets
  concerned are the `[auth]` passwords and codes, the `${CONTEXER_TEST_*}` values a check types, and the
  provider and GitHub tokens in the environment.
  **An `order` check can get another answer:** it now reads 2,000 characters of each item, where it read 400, and
  makes every run of white space one space first. An approved check whose items differ only after the 400th
  character can go from pass to fail (or back): read its order again if it does.
  **What to do:** upgrade. A run folder, a CI artifact, a pull request or an issue comment made by an earlier
  version keeps what it held: where one may show a secret or the start of one, change that secret, and delete the
  old folders in `.contexer/runs/` and the artifacts CI kept.
- **A user name and password in an address are no longer shown or kept.** With `--url https://name:password@host`
  they were printed by `contexer test`'s refusal and by the App line, quoted by "Application unreachable" and by
  the refusal of an address, sent in prompts, and written to `result.json` and `report.html`, which the Actions
  upload. Every such place now shows the address without them (`addresses.py`), also where a browser's error or a
  page quotes it. The browser still opens the address with them, and a check's `goto` or `request` to a path of the app
  now keeps them (it was refused). The password, or a token that stands alone (`https://TOKEN@host`), is masked
  where the app prints it without the address, too. No trace is kept for such an address unless `--trace on` asks
  for one. An address whose password has a `/`, `?`, `#` or a space typed as it is is refused with the way to write
  it. If a report of an earlier version was uploaded or shared, change that password.
- **A file that holds secrets by its name is in no snapshot, diff or hand-over, ignored by git or not.** The
  snapshots of `contexer run` left out `.env`, `.env.local`, `.env.*.local` and `.dev.vars`, and otherwise what
  git ignored. A file such as `.env.production`, `.npmrc`, `*.pem` or `id_rsa` that git did not ignore was
  copied into `.contexer/shadow.git`, and when the coding agent created, changed or deleted it, its lines were in
  the run's diff: sent to the Reviewer's and the Diagnoser's model, written to `result.json`, `run.json` and
  `report.html` (which the Actions upload), and committed by `--pr`. The scan before the push stopped
  `.env.*` and known key shapes, not an `.npmrc` password or a certificate file. The snapshots now
  ask the rule every other place asks (`secretfiles.py`), and so do the scan and the hand-over. An ignore file that
  says `!.env` no longer brings the file in. A snapshot made by an earlier version is read without such files;
  `contexer restore` names one that is missing on disk, and `contexer runs prune --keep 0` removes what
  `.contexer/shadow.git` still holds of them.
- **A secret file the coding agent committed itself is not pushed, whatever is in it.** The scan before a push read
  lines, so a `.pfx`, a UTF-16 `.env.production` or an empty `id_rsa` passed it, also one deleted in a later
  commit. Both hand-overs now decide by the file's path.
- **The project's secret files are copied before a run, and a deleted one is put back.** No snapshot can restore them,
  and a `.env` that git ignores never could be: an agent that deleted it had deleted the only copy. The copy is in
  `~/.contexer/kept`, for its owner only. A run puts back a file that is missing, before the checks run, starts
  the app again with it, names it and makes the pull request a draft. It writes over none: a changed one may hold what you typed since, so it is named with `contexer restore RUN --secrets`,
  which keeps what is there first and prints the command that goes back. A file that could not be copied is named at
  the start and at the end. The copy is deleted when nothing changed, and by `runs prune`, which names what only it
  still has and never deletes the copy of another project. `contexer restore` is refused while a run or
  `runs prune` works in the project. See `docs/data-and-limits.md`.
- **What the pull request leaves out.** When a turn changes a secret file, the verdict, the report and the pull request
  name it and the pull request is a draft, as for `.env` before. To commit a change to such a file (a tracked
  `.npmrc`, a test certificate), commit it yourself. The rule now knows `*.jks`, `.pgpass` and backups
  (`.npmrc.bak`), and no longer takes `id_rsa_helper.ts`, `bin/id_gen`, `example.env`, `.env.dist`, `.env.schema`,
  `.env.defaults`, `.env.d.ts` or `.env.example.local` for one. A repair made in such a file is not called flaky.
  The note says of a secret file that it was left out, that a commit holds it or that the branch deletes it, never two.
- **The merge gate no longer holds its token where the pull request's app runs.** The replay step had
  `GITHUB_TOKEN` in the environment of the process that starts the app. The app's own environment did not have it,
  but on Linux a process can read the environment of another one of the same user, so a pull request's code could
  take the token and post a passing `contexer/acceptance`. `contexer init --ci` now writes two jobs: the one that
  runs the app can only read, and a second one, which runs nothing of the project, posts the status with the new
  `status` action. **A workflow you already have keeps working and is only partly protected**: its replay step
  holds no token and a later step posts, but a process the app leaves running, or a file it changed, can still
  reach a token of that job.
  Run `contexer init --ci` again (move the old file away first) or copy the two jobs from `docs/usage.md`. In both
  forms the verdict is made on the machine the app ran on, so code written to deceive the gate can still falsify
  its own result. Two jobs need runners that are not kept between jobs. `contexer replay --github` and `verify
  --github` in a workflow of your own still put the token beside the app: post with the `status` action instead.
- **A gate that crashed or was cancelled is posted as an error.** Before, nothing was posted, and an older passing
  status on the same commit stayed. With two jobs this also holds for a gate that never started; with one job, not
  when a step before the action failed. The gate action has a new output, `description`, and its `outcome` is
  `error`, never `pass` or empty, when the replay step did not succeed without saying why.
- **The gate's Chromium is cached before the app runs**, not at the end of the job, when the app could have changed
  it. The cache has a new key, so the first run downloads the browser again.
- **The app is not given the paths of the Actions runner's files** (`GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`,
  `GITHUB_STATE`, `GITHUB_STEP_SUMMARY`), which set the environment and the outputs of later steps.
- **A `.env` that came with a project can no longer send your own key to an address it names, or read a credential the
  app is not given (GHSA-7mh5-2hfg-6qmm).** With `${NAME}` it could take a key you had exported or saved with
  `contexer setup`, and use it as the file's own beside the file's address; a value filled in the same way went to the
  app. The next three entries are the change. If you ran Contexer 0.11.0 or earlier in a project you did not trust,
  change the keys you had set.
- **What a `${NAME}` in a `.env` is filled in from.** It was filled in from everything in Contexer's environment. It
  is now filled in from the same file and from the variables the app may see. A name is left out when its value
  refers to a variable the app is not given (a repository token, `LANGFUSE_*`, what `contexer setup` saved) or to a
  model key or another credential the coding agent reads (`OPENAI_API_KEY`, any `*_API_KEY`). The names Contexer reads
  for itself (a model key, its endpoint, a model's name) take nothing from it by reference, so a key counts as the
  file's own only when the file holds it. The command says once which name was left out and what it refers to, never
  a value. `URL=http://${HOST}:${PORT}`, `${PORT:-3000}` and a reference to an ordinary exported variable work as
  before. **What can change for you:** with `OPENAI_API_KEY=${WORK_KEY}` in `.env`, export `OPENAI_API_KEY` itself or
  write the key in the file. An app that reads `.env` itself still finds the name there, as it does without Contexer.
  `contexer doctor` now looks for the sign-in's variables as a run does.
- **When an address in a `.env` counts.** `OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL`, `CONTEXER_LLM_BASE_URL` and the like
  were taken when their key was in the same file. They are now taken when every credential that is sent there is: the
  key, with a value, and no second one that is exported or saved (`ANTHROPIC_AUTH_TOKEN`,
  `ANTHROPIC_CUSTOM_HEADERS`, `OPENAI_CUSTOM_HEADERS`, `AZURE_API_KEY` for an Azure resource). The key that goes with
  `CONTEXER_LLM_BASE_URL` is that of the provider in effect: the exported one, then the file's, then the saved one.
  `AWS_REGION` is taken only when it is a region's name; the app gets any value. The command says once which name it did
  not take and why. **What can change for you:** a gateway in `.env` beside an exported `ANTHROPIC_AUTH_TOKEN` is not
  used: write the token in the file too, or export the address. A local server in `.env` needs a value for its key
  (`OLLAMA_API_KEY=local`).
- **Who uses an address in a `.env`.** Contexer uses it for its own calls. It is no longer given to the coding agent,
  which keeps credentials of its own; the command says so once. An Azure endpoint in `.env` still works with OpenCode:
  Contexer describes it there with the name of its key. `contexer setup` shows an endpoint that comes from a project's
  `.env`, with the file, and asks before it sends a key there and saves it; with `--yes` or without a terminal it stops
  and names `--base-url`. The `.env` nearest the working folder is read once per process, as a project's is.
  **What can change for you:** with a gateway for the coding agent in `.env` (`ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`,
  `AZURE_RESOURCE_NAME`), export its address. In a script, `contexer setup --provider azure` with the endpoint in `.env`
  needs `--base-url`.

- **The value of a password field is masked in quotes too.** A value that YAML would read as a
  number or a pair (`48151623`, `a: b`) stands in quotes there, and was left as it is in reports, prompts and
  `result.json`; so was one in a web component, and one whose field shows it. A password from `[auth]` or typed by the
  Tester was masked by its value before too. A name the browser builds from the field, such as that of the table row it
  stands in, can still hold a value the app filled in itself.

### Added

- **A check can say which of two lists an item is in (#350).** `"within": {"role": "listitem", "name":
  "Atorvastatin 20 mg", "under": "Current medicines"}` is the item under that heading, on a page that has one of
  that name in two lists. Until now such a check could not run. It never takes the first of several: with no such
  heading, two of them, or not exactly one item in sight under it, a step does nothing and every expectation
  fails, `hidden` and a maximum of 0 too. When the page has the heading and does not tell the item, the check is
  doubted and a person decides: the coding agent is not asked to rearrange a page that may be right. When the item
  is nowhere on the page, or plainly under another heading, the app did not move it, and that is repaired.
  Contracts written before this load and hash as they did.
- **A control in a row that is a plain `<div>` is drafted with the row's name in its own.** The drafting models are
  told to name a control the goal adds to such rows "Edit Car loan", and the coding agent to leave the shorter text
  a person sees as it is.
- **`contexer bench --suite draft` measures whether drafted checks can be used as they are (#352).**
  Checks are drafted on an app before a feature exists and replayed, unedited, on the correct app that has
  it. The suite rates the drafts that are usable and catch every seeded bug, and counts the checks that pass
  there, that could pass on an app built to their names, and that were already true before. It says for each
  failing check what the browser saw, lists what the model wrote that became no check, and scores nothing it
  could not measure. `--live` asks your model, through the code of `contexer contract draft` or, with
  `--drafter run`, of `contexer run`. Without it recorded drafts are replayed: that tests the scoring, in CI,
  and measures no drafter.
  No live result has been measured yet.
- **A control the goal names in quotes that a person sees under other words is reported.** A goal that asks
  for an 'Unpin' button and a page with `<button aria-label="Unpin">Release</button>`: the checks pass on the
  label, and a caveat now says what the page shows. In a run's summary and pull request, and in
  `contexer verify`; `result.json` has it per check (`two_names`). An icon button is not such a case. No verdict
  or exit code changes (#323).
- **`[agent] call_timeout`** (600 s, 0 turns it off): how long one shell command of the coding agent may run when
  it named no timeout. Acted on by OpenCode, which ends such a command itself at 120 s: this is for when that did
  not work (#324).

### Changed

- **Checks nobody has approved are not run on a live site without `--allow-remote` (#330).** `verify "GOAL"`,
  `contract draft` and, with no crew model, `run "GOAL"` tried a drafted check's steps on any `--url`. They now
  stop with **exit code 2** before a model is called or a page is opened when the address is not on this machine
  or a private network, as `contexer test` does. So do `run --yes`, which approves checks nobody read, and
  `verify` and `replay` when a selected contract is a draft or changed since its approval: it is named, the
  outcome is `needs_action`, and `replay` takes the flag too. Approved contracts, and a run whose checks a person
  approves, go on and say once that the checks act on that host for real.
- **More addresses count as local, and one with a backslash is refused (#330).** `localhost.`, `127.1`, `*.lan`,
  `100.64.0.0/10` and a name of one word (`http://web:3000`) need no `--allow-remote`. A browser reads
  `http://a.example\@localhost/` as `a.example`, so such an address is refused with or without the flag.
- **A folder of a workspace uses the package manager of that workspace (#329).** When `workspaces` in a
  `package.json` above the app, or `packages` in a `pnpm-workspace.yaml`, lists its folder, the lockfile or
  `packageManager` there names the package manager, and the app is no longer installed and started with npm. A
  lockfile above a folder that no workspace lists changes nothing. `init` says that a workspace's install can change
  files above the project folder. A CI job you wrote by hand for such an app now needs pnpm or yarn on the runner:
  add `corepack enable` after `actions/setup-node`, or run `contexer init --ci` again.
- **A failed `count` names what it counted (#321).** `item 1 of 1 has 2: strong "pin-state Alice", span "Pinned"
  (...)`, and `2 matching: ...` without a `within`: up to ten elements, then how many more. Before it gave a number.
  Text of a script or a style is not shown, and a tag's name is masked, then cut to 30 characters.

### Fixed

- **OpenCode 2 is named before anything is spent (#385).** OpenCode 2 has the command of version 1 and another server
  API, which Contexer does not speak yet. A run found out at its first coding turn, after its checks were drafted and
  approved: "opencode serve did not become healthy", a minute later. `run`, `issue build`, `setup` and `doctor` now say
  the version and what to install, and the install command they give, and the issue workflow, stay on version 1.
- **A repair is asked for what is wrong now, not for a server that stalled (#353).** Seen live: a check failed an
  expectation on its first replay; on its second the dev server stalled for 20.9 s, answered 503, and a click timed
  out. Only the second was kept. The coding agent was sent the timeout and the 503, added a retry of every request to
  a file the goal has nothing to do with, and learned the real reason one attempt and 13 minutes later. Now:
  - When both replays of a check fail for different reasons, the result is the one that got further, and the other is
    said beside it: in the terminal, `report.html`, `--json`, the pull request and the repair prompt. When that other
    one is a failure in doubt (#346), only that is said: a coding agent told of it would change a right page.
  - A check of the goal that failed while the app's server answered 5xx or stalled is replayed once on a restarted app
    before a repair, whatever a model says of it, together with the earlier checks that failed. An app that really
    answers 500 costs one restart and one replay of that check for the same failure, not one in every attempt.
  - **A check that passes on such a replay counts only when its data was put back first**, by `[app] reset` or by the
    check's own `data`; a static site needs neither. Before, a page that crashed while nothing was stored could pass on
    a row another check had left, and the run succeeded. Without a reset the check stays failed, says "passed when
    replayed on the data the other checks left", and goes to a repair. This holds for the earlier checks too: a project
    with a dev server and no `[app] reset` now gets a repair for one that failed and then passes alone.
  - A check in doubt (#346), which no coding turn is spent on, does not keep one that passes after the restart
    from being proven: the run ends for a person, and not with a repair of the server.
  - A check that failed on both of its replays and passed after the restart says "failed twice, then passed after a
    restart of the app", and no longer "failed once".
  - What a check shows after such a replay replaces what it showed before: in the attempt's result, its score, what
    Triage and the Diagnoser read, and the prompt. Before, the prompt held the old evidence and said the check "still
    fails". The `reason`, `failures` and `passed` that `result.json` holds for a contract follow the verdicts too.
  - A failure that is replaced is still quoted, with its request and its log, unless it was only a stall. A page that
    crashes while nothing is stored can fail in another way once a row is there, and the crash is still in the code.
    A 502, 503 or 504 is a stall only when it came late: at once it is what a `catch` or a proxy answers.
  - A run that succeeds names a check whose failure went away on data that nobody put back, whether it passed there or
    failed for another reason: its pass may rest on that data. A check a person corrected or removed is not named.
  - When the Diagnoser finds no cause in the code, the app is restarted for its replay only if it is older than the
    attempt. When a check then fails for another reason, Triage and the Diagnoser read that one.
  - After a restart that failed, nothing is replayed on the app that did not come back.
  - A check result has three new fields. `server_trouble` lists requests to the app that failed, were never answered or
    were answered too late for a click, with the seconds; `writes` lists what the check sent and the status; and
    `other_replay` says how the other replay ended. They fail nothing by themselves and hold no query and no body. A
    request that hangs while the server answers others is not a server that stalled: it is told apart, in
    `unanswered`, as normal for a long poll.
- **A name that is split before a comma is found (#349).** A row that a page writes as "Atorvastatin",
  "20 mg", "08:00", ", every day" was not found by the name "Atorvastatin 20 mg 08:00, every day": the pieces
  were read a space apart. Where one element ends inside a line of text, the name may now have a space or not when
  the character on either side is no letter, digit or dash. Two table cells or blocks are never read together: a
  row "Balance", "-", "5" is not "Balance -5". A name found in pieces also has to be the whole number the page
  shows: "Total $1" is no longer found in "Total" and "$1,200", nor "Total $5" in "$5" and "0" in one line. Text that
  a page writes in several pieces inside one element ("08:00", "–", "20:00") is read as the one text it is. With
  "Item 10" beside "Item 1" in a list, a step inside "Item 1" was refused, because its name fitted both items;
  it now runs.
- **A control that a longer, older name stands for is no longer repaired (#346).** A check that opened a form with
  a "Save" button, pressed Cancel and expected `button "Save" is hidden` failed beside "Save profile and
  spending", and the coding agent renamed that button. The check still fails: code cannot tell this from a delete
  that did nothing, where "Delete" is gone with its dialog and "Delete Milk" stays. But when something called
  exactly that was seen and is gone, and what holds the name was there before the steps and no step acted on it,
  the check is doubted (not a maximum of 0 after a step on the one called exactly that: rows a "Clear list" left): no coding turn is spent on it, the run ends for a person, and the evidence names the
  element and says that it was there before the check's steps.
- **A restore no longer takes rows out of a local SQLite database.** Snapshots left out `*.db`, `*.sqlite` and
  `*.sqlite3`, but not the `-wal` file SQLite keeps beside one, which holds the newest rows. In a project whose
  `.gitignore` does not name it, `contexer restore` and the revert at the end of a run put the older file back: the
  rows written since were gone (350 became 50 in a test) and the restore said that it had worked. On Windows, with
  the app running, the restore failed. The `-wal`, `-shm` and `-journal` files are left out now, and one that a
  snapshot of an earlier version holds without its database is not put back.
- **A restore no longer damages a SQLite database that the project keeps in git (#388).** With `!seed.db` in a
  `.gitignore`, a snapshot holds `seed.db`. When the `.gitignore` named the `-wal` file too (`*.db*`), the older
  database was put back beside a newer log, and SQLite read "database disk image is malformed". A snapshot now
  records such a database with its log, both as they are at one moment, also while the app writes to it, and a
  restore replaces or removes both. One that is as it was is not touched, because an app may be using it. On
  Windows nobody can replace a database that a program has open: `contexer restore` then changes nothing and says
  so (it ended in an error before, half way), and a run that goes back to an earlier attempt leaves that database
  and puts back the rest. When an app writes for five seconds without a pause, the snapshot is refused and says why.
- **A changed file whose name has letters beyond ASCII is named as it is called.** git gave `größe.txt` as
  `"gr\303\266\303\237e.txt"`, and the hand-over then failed because no file has that name.
- The merge gate and the issue workflow keep the browser they cache apart by processor, so a runner is not handed
  one saved on a machine with another processor (ARM or x64), with which no check can run.
- **The contract of a run that was stopped is no longer an earlier promise (#319).** `contexer run --yes` approves
  the checks before the coding agent starts, so a stopped run leaves an approved contract for something nobody
  built. The next run replayed it, reported it as "already failing before this change" and told the coding agent it
  "must keep working". The first approval of a contract, in a run or, for one Contexer drafted, with
  `contexer contract approve`, now leaves a note in `~/.contexer/unproven/`, and the note goes when every check of
  the contract passes, in a run, `contexer verify` or `contexer replay`. Until then other runs replay the contract
  before their first turn. The checks that pass there are guarded like any earlier check, since the app may have the
  behaviour already. The others are not counted, not repaired and said once, with the reason and how to build the
  contract or drop it. When that first replay cannot run, the run names the contract, and a check of it that fails is
  listed as not judged. A run of the same goal uses it with `--yes`; at a terminal it
  shows the checks and asks, and a yes to checks that only `--yes` had approved approves them in your name. When the
  goal's intent changed since, the checks are drafted again, and approving them removes the old contract and says so.
  A contract the last commit holds approved is never removed: it is named, with the command that drops it.
  `contexer contract approve` removes nothing and names it too. Notes are of one machine and one project folder. A run that does not succeed says that
  its approved contract is still in the project (`contract_left` in the last `--json` event). An intent file that
  cannot be read (it is not UTF-8, say) does not stop an approval, and a run, `contexer test` or an issue's draft that
  needs it stops before a model is called and names the file. The merge gate still
  replays every approved contract, and one with no note (written by hand, or from an earlier version) counts as an
  earlier one, as before.
- **Two goals that begin with the same words no longer share one intent (#328).** The id of an intent is the first
  six words of its goal, and that id alone decided whose it was: a second goal with the same start was drafted from
  the first goal's text, behaviours and checks, and its files replaced the first one's. The goal decides now. When
  the id is another goal's, the next free one is used (`<id>-2`), as contracts do. An intent file says which goal it
  was made for, so one whose goal you edited is still found by the goal you run. A file written by an
  earlier version is found by its goal, or by its title when you edited the goal and no run has saved the file since.
  When an earlier version did save it after the edit, nothing in it says which goal it was made for: the goal gets a
  new intent, and the run names the old file so that you can copy your corrections over.
- **Drafted checks are asked to cover editing, two items' own values, and a filter with no match (#326).** On
  a goal with "Edit note" and a note on each item, five seeded bugs passed all eight checks. Now a goal or a
  check that names an edit is asked for a check that replaces the saved value, one that reads the saved value
  in the opened field, and, where there is a Cancel, one that cancels an edit and expects the old value. A
  goal that says "each" or "every", where a check types into an item, is asked for two items that keep their
  own values. A filter is asked for the empty case also when no pair of opposite buttons makes its state. Each
  goes back to the drafting model once with the others and is a `flag:` line when it stays. A goal that takes
  editing away ("remove the ability to edit tasks", "make tasks read-only") is not asked for any of them. A field read after
  its text was saved and its edit opened is no longer flagged as reading back what the check typed. A check
  that closes a gap is kept also when a control it names reveals another, in a run and in `contract draft`,
  and an answer adds no more checks than there were gaps to close.
- **A goal that says "private" no longer ends as if it were all checked (#327).** A part of the goal that says
  who may see something (private, only me, my own orders, per user) needs a second user, and every check runs
  as one. That part is now listed under "Stated in the goal, checked by nothing" at approval, in `contexer
  contract approve`, the issue comment and the pull request, and is named in the last line of a run that
  succeeded and in `run.json` (`unchecked`). `contract approve` now also lists the quoted sentences no check
  expects. The verdict, the exit code and existing approvals are unchanged. The Reviewer is given every part of
  the goal no check covers and told to read the code for each; its benchmark has a planted and a clean case for it. A note
  may quote the goal without its Markdown emphasis.
- **`contexer init --ci` writes a gate that fits the project (#329).** It added `npm ci` for every app that was
  not a static site, so the job of a pnpm, Python or lockfile-less project stopped before the gate ran. Node is
  now set up only with a `package.json`, with pnpm, yarn or bun made available, and Contexer does the install;
  with `[app] install = false` the job runs the install the lockfile names. Each `${NAME}` that `[auth]` types is
  passed from `secrets.NAME` and named in the output, never its value. The file goes to the top of the git
  repository, not to the folder `init` ran in (`--repo-root` still wins). `init` reads `contexer.toml`: it shows
  the `[app] start` command, and a file that cannot be read stops it with exit code 3. A `Pipfile` or `setup.py`
  counts as Python, and a repository in a folder such as `José` is found on Windows. The issue workflow is not
  given the sign-in names, because the coding agent runs in that job, and `init` says so. Thanks to
  [@jay23606](https://github.com/jay23606), who wrote the first part of this fix (#333).
- **The README, the guides and the help text say what 0.11.0 does (#331).** The stop hook lets a stop through
  after three failed tries in a row; the budget in dollars works with Claude Code only; checks drafted from an
  issue are not run before approval; Codex has not been run against a real account. The benchmark numbers are
  those of 0.11.0 (46 of 46, 0 of 326), each with its date and version, and the macOS runs are recorded.
  `--help` no longer drops names in square brackets such as `[hook]` and `[agent]`.
- **`contexer doctor` and `run` no longer tell people to remove an `.npmrc` that holds no credential (#332).**
  The file is read: `legacy-peer-deps=true` or `_authToken=${NPM_TOKEN}` is no warning, and a credential written
  out in it is named by its line and, when npm knows it, its setting; no other text of the file is repeated. One
  in a comment, in an address (as its user or password) or in `_auth[]` is found too. The file is still kept from models, uploads
  and diffs by its name.
- **A sign-in that fails before a draft is said, and nothing is drafted from the signed-out site (#337).**
  `contract draft` and `verify "GOAL"` drafted from whatever the signed-out app showed and did not mention it.
  Both now stop before a model is called, with the reason, the path of the screenshot and **exit code 3**. So
  does `contexer issue draft`, which says it on the issue, and `run "GOAL"` with no crew model, which paid for
  the draft first (exit code 2, as every run that cannot sign in). For a goal that builds the sign-in itself,
  the message says to take `[auth]` out of `contexer.toml` until it works.
- **The first sign-in on a dev server waits for the page to be compiled (#337).** A cold Vite app shows a blank
  page or a splash after it has loaded, and the first step gave up after 3 s; a Next.js app compiles its sign-in
  route and the page after it only when the form is sent. The steps of the first try now have up to 60 s between
  them, and an `expect` of `[auth]` is retried past its 20 s, within those 60 s, while an answer is on its way.
  The page a step opens is waited for before anything is judged on it. A page without the field is
  still reported within seconds and a refused password after about 20 s, and the password is typed once.
- **No credential in the address of a sign-in error (#337).** A sign-in form sent as GET puts what was typed in
  the address, escaped (`p%40ss+w0rd%21`), and the error named that address. Its query is left out, and masking
  finds a value written that way, also when it was escaped more than once.
- **The issue workflow says why it cannot sign in (#337).** It is not given the values `[auth]` types, on purpose;
  the comment on the issue now says so and names the variables, when checks are drafted and when they are built.
- **A draft whose checks were not tried says so, and why (#337).** The section "Tried on the app as it is now"
  was left out without a word when the trial ended in an error.
- **`contexer verify ID` and `contexer run ID` no longer draft a new contract (#339).** What stands there is a
  goal, so the id of a saved contract was sent to a model, which drafted checks about something else, saved
  them as `ID-2` and tested those. Text that is exactly the id of a contract of the project (spaces around it
  and case aside) now stops with **exit code 2** before anything starts, and names the command that was meant:
  `contexer verify --contract ID`, with `--dir` when it was given. A goal that only contains an id is still a goal.
- **An attempt is proven on an app started on its files, not on one from before the change (#341).** Seen live: a
  run ended "3 of 14 checks proven, 5 failed" after three attempts and 43 minutes, and `contexer verify` on the same
  files, on a dev server it had just started, proved 6 of 6. An old server can also hide what a change broke: on
  a server that reads its files when it starts, a turn that broke a passing check ended "Succeeded". `contexer run`
  now restarts what it started, the dev server and its `[[app.services]]`, once before an attempt's replay when files
  changed since it started: by the coding turn, by a repair a review asked for, by going back to an earlier attempt,
  in what no snapshot holds (`.env`, `node_modules`, a local database), and while the run waited for your answer to
  a question. A restart that fails at once (a process that ended, a port still held) is tried once more; then it is
  the attempt's result, as for an app that does not start. It costs one start of the app for each attempt that
  changed files. Data a service holds only in memory is gone after it: seed it in `[app] reset` or when the service
  starts. A service can outlive its command: ending `docker compose up db` leaves the container on its port. When a
  service that was ready earlier in the run is found there at a restart, the run goes on with it, says so once, and
  the result says that it may run code from before the change; the end of the run names what still runs and its port.
  Contexer ends no program by its port, and at the first start a port that is taken is refused as before.
  An app at `--url` and a static site are left alone. Every other restart in a run covers the services too;
  before, a worker kept running old code. The first sign-in of a replay on a dev server has the same longer waits as
  its checks. When `package.json` or a lockfile changed, the app is stopped and the install runs beside the
  services, since a `postinstall` may need one (a migration of the database); then the services and the app start
  again. An install that fails at once is made once more with the services stopped too: on Windows a program that
  runs holds its files. One that failed is made again by the next attempt that changed a file.
  An app that was ready earlier in the run and answers only server errors for 15 seconds after a restart counts as
  running, so the checks say what is wrong with a change that broke its first page. 502, 503 and 504 say that it is
  still starting (Nuxt answers 503 while it builds): it is waited for up to `[app] ready_timeout`, as a first start
  is. An app that does not listen on the port it was given is looked for where the first start found it, so only
  that first start tries the given port alone for 30 seconds.
  **One limit:** the app gets the values Contexer read from `.env` when it started. A name added to `.env` during
  a run reaches the app; a changed value of a name that was there already does not, in an app where a set variable
  wins over the file (dotenv, Vite, Next.js). Start the run again after such a change.
- **`contexer setup --browser` repairs a browser that is there and does not start (#365).** Playwright's install
  sees the browser's folder and downloads nothing, so the command changed nothing and then gave itself as the
  advice. It now downloads Chromium again in that case, once. If the browser still does not start, it names the
  folder and what the browser answered. Missing system libraries on Linux, and a start that ran out of time, lead
  to no new download. `contexer doctor` tells the cases apart too.
- **A fresh clone starts at the first try when its services need its packages (#360).** The `[[app.services]]`
  were started before the app's `node_modules` was installed, so a worker run from there ended the command. When a
  service does not start and an install is due, the packages are now installed beside the services that did start,
  in whatever order they are written, and then that service and the app start. The services still come first: an
  install script may need one, such as a `postinstall` that migrates the database. An install that ends with an
  error while a service was missing is made once more when all of them run.
- **An install that fails no longer ends the command when the app runs without it.** The status line says why it
  failed, and the app is started. Before, the first start failed and the second one worked, because `node_modules`
  was there by then. When the app or a service does not start either, the error is the install's, with its log.
  It names the package manager's code (`E401`) and never a line of the output, which can hold a secret.
  Whoever reads only the result is told too: a caveat of the decision (terminal, `result.json`, `report.html`, job
  summary; the commit status names it too) and of a run's reason, a sentence in what `contexer_verify` and the stop
  hook say, also on a pass, a warning of `contexer doctor --start`, and a line above a draft that is to be approved.
  `contexer bench` still stops there.
- **An install that did not finish is made again at the next start (#360).** That is one ended by Ctrl+C, its time
  limit, a kill or a power cut, and one that failed half way, also over packages that were there. Before, the
  half-filled `node_modules` was taken for a complete one. It is made again until one works, or until you install by
  hand (with Bun, once more after that). An empty `node_modules` counts as missing. A second Contexer in the same
  project waits for an install that runs, and not for one that ended badly while its own Contexer lives on
  (`contexer mcp`, a long run). Ctrl+C ends a running install. One that hangs is ended after 15 minutes, at each
  start that makes it.
- **Nothing is installed through a `node_modules` that is a link to another folder.** `npm ci` would empty that folder,
  which may be another checkout's. Contexer says so instead, at a first start and after a change of the dependencies.
- **An app that first starts after a coding turn has the packages of that turn installed,** and a resumed run makes
  an install that was still due. A project whose install makes no `node_modules` has it once in a run, not at each
  start.
- **No attempt is judged on an app that a failed restart left without an answer.** When a restart before a replay
  timed out, its server was still running, so the next attempt took it for the app if its turn changed no file, and
  every check failed on it. The app is now started again first.
- **A fault in Contexer while the app starts again ends the run as one.** It was taken for an app that did not
  start, and the coding agent was asked to repair it.
- **A port that is taken ends the run instead of buying repair turns.** When the port the app or a service needs is
  taken, the error asks you to stop what is running on it. The coding agent was sent the same words, once for each
  turn left, and then the change was put back. No change of the code frees a port, so the run now ends as "needs
  human" with that reason: before the first turn when it is known by then, else after the attempt that met it, whose
  files stay in place. `contexer verify --contract ID` checks them once the port is free. That includes an app whose
  own command leaves it running, such as `docker compose up web`: checks on it would prove the old code.
- **A fix made only in `.env` or `node_modules` is not called flaky.** The check failed, the next turn changed no
  file a snapshot holds, and the check passed: that was reported as "flaky, not fixed", and failed the run under
  `flaky = "fail"`. Each attempt in `run.json` now lists such changes in `outside_changes`. A local database that
  changed is not taken for a fix, since the running app writes it by itself: the check is named flaky as before, and
  the reason now names the database, so that you can tell a migration from chance.
- **Ctrl+C while a run waits for the app or a service to start ends that wait.** Before, the run stopped only when
  the wait was over, which can take all of `ready_timeout`. An install that is running is ended too. A
  further press says that the run is still stopping, and no longer that it is putting the project back already.
- **A draft names the page the browser ended on (#342).** Checks for `/dashboard/profile` were made from the
  `/onboarding` form the app sent the test account to, under "Drafted from: /dashboard/profile". Both pages are now
  named, and a warning says when a page the goal names was not seen. Checks made from a step somebody has to finish
  first (a sign-in, onboarding, terms, a payment) that the goal does not ask for are not used unread: `run` asks a
  second time, `run --yes` leaves them a draft and `verify "GOAL"` is needs action (both **exit code 2**).
  `issue draft` posts them with the warning. A draft waits for a page the app is still answering for: up to 30 s
  while it shows nothing, about 16 s once it shows something.
- **`verify "GOAL"` reads the pages the goal names (#342)**, as `run` does. For every goal, a path that signs out or
  deletes is not opened, to keep the session, and neither is what is no page (`/api/...`, a source file, `</form>`).
- **A drafted check that counts its own test data is flagged (#321).** The drafting guide asked for the criterion id in
  the names a check types, and an id is made of the goal's words: "exactly 1 × text Pinned" inside
  "pin-entry-shows-pinned-state Alice" counted the badge and the name, and no correct app passed. The guide now
  asks for a short neutral tag ("q7 alpha"). A `count`, `visible` or `hidden` whose text or role name is held by
  the name of the item it reads is flagged when the draft is shown and when it is approved, with what to change: the
  start of what the check types. Contexer does not change the name itself, because an app may read it.
  When a replay shows that the whole name the check typed is the only reason it fails, no coding turn is spent on
  it and the run ends needs human, as for the other checks no correct page can pass. The draft-time comparison of
  two checks also knows a data tag that is not the check's id.
- **An order that puts what the goal lists first after the rest is flagged (#322).** For "pinned entries are listed
  before the others", a drafted check pinned Beta and Gamma, left Alpha alone and expected ascending order. It
  is now flagged and goes back once, and the guide says how to prove "X comes first": act on the item that sorts
  first and leave the other alone. An answer is kept only with the same order expectation, the same control pressed
  and another item added and left alone. An order the items already have as they are added is flagged too.
- **A command of OpenCode that runs past its own timeout ends the turn.** A minute after the timeout the command
  asked for, or at `[agent] call_timeout`, the turn ends, names the command and ends its processes with
  Contexer's OpenCode server; the files the turn changed are checked. When it had changed none, a repair round is
  used to go on in the same session. Every later prompt says not to run that command again in the same way.
  Seen live: a `find /` given 60 s ran for 700. The coding agent is now told not to search the disk outside the
  project (#324).
- **The review looks for a secret in the whole change, whatever its size.** Its scan read the first 200,000
  characters of the diff, so a secret after those got no note and no repair turn; the push was still refused. What a
  model reads of the diff is masked and cut as before. A very long line (a bundle) no longer holds the scan up for minutes.
- **Text shaped like a GitHub token is masked**, as text shaped like a model provider's key was: one in a file or
  on a page is not the one Contexer runs with, and was shown. Both forms of an installation token are known, also as
  GitHub makes a workflow's `GITHUB_TOKEN` since 2026 (`ghs_`, an app's id and a JWT, some 520 characters), and a
  token or a provider's key right after a terminal's colour code. The review's note and the refusal to push a change
  that adds a secret read the same shapes; they missed the new form, and `ghr_`.
- **Every repair is told to keep what the goal asks for**, not only one with a check in doubt: also the repair a
  review asks for and a job restated after a correction. The Diagnoser may not suggest otherwise (#323).
- **The key of a one-time link in the path of a request is hidden where it can be told.** A request that failed, was
  limited or changed something is named in the report, `result.json`, a prompt and the pull request. Its query was
  never shown; its path was. All that follows a word such as `reset`, `invite`, `verify` or `otp`, a long id and a
  signed token now read "…" (`POST /reset/… 500`), as in a page's address. A short key after another word still shows.
- **The password in the address of a database is masked where it can be told.** `postgresql://app:password@host`, and
  the like of any other scheme, reads `postgresql://app:[MASKED]@host` in logs, results and prompts, the coding
  agent's too; only web addresses were covered. So keep such an address in `.env` and name the variable in a goal. The
  coding agent is still sent the address of a database on `localhost` that your goal or a check names. Left as they are:
  a place (`${DB_PASSWORD}`), the word `password`, and a short password that is the user name. Not found: a password
  with a `/`, `#` or `?` typed as it is, and one after `?password=`.
- When the app does not start after a coding turn, the reason is one line. It had the end of the app's log too, and the
  first 200 characters of both went into the comment on an issue. The log is in `result.json` and the repair prompt.
- `contexer bench --suite tester` closes every browser it opens. It started two for each variant and closed one, so
  a run of 50 variants could use up the memory of the machine. `contexer test` was not affected.

## 0.11.0 — 2026-12-22

Read the Security entries first. One closes an advisory (GHSA-cvq9-cfw4-2637): checks drafted from an issue's
text were tried in the browser before anyone approved them when no crew model was set. A resume of a run
started by an earlier version, or of a finished run, is now refused, and `--resume --pr` asks for the checks to
be approved again.

Three things behave differently. `run --pr` pushes nothing when none of the goal's own checks passed
(`--draft-anyway` opens the draft). A run whose checks passed while its review disputes a goal sentence says so
first, and one whose review check the browser refutes ends needs human (exit 2). Workflows that name the
action at `@v0.10.0` keep working; change the line to `@v0.11.0` to move with releases.

### Security

- **Checks drafted from an issue with no crew model are no longer run before anyone approves them
  (GHSA-cvq9-cfw4-2637).** `contexer issue draft` with no model for the Intent agent, and
  `contexer run --issue N` with no crew model, tried the draft on the app once before approval: the
  contract did not yet say it came from an issue, so the guard that keeps such a draft unrun did not see
  it. Steps a model wrote from text anyone can put in an issue were carried out in the browser, signed in
  with the `[auth]` test account when one is set. The draft is now marked with its origin where it is
  made, and trying a draft refuses on the origin it is given too. With a crew model the draft was never
  tried. Such a draft now shows no "Tried on the app as it is now" block, as on the Intent path.
- **The merge gate no longer passes a pull request that weakens its own checks.** In a pull request's CI job
  (`GITHUB_BASE_REF` set), `contexer verify` and `contexer replay` compare the contracts and `contexer.toml`
  with the base branch, fetching it when the checkout has none. A contract the base approved that the pull
  request changed, deleted, made unreadable or left unapproved, and a changed key of `[checks]`, `[gate]`,
  `[auth]` or `[app]`, is named and the result is **needs action (exit 2)** even when every check passes.
  Before, this was a warning that a default one-commit checkout never produced. A base that cannot be read is
  needs action too. `[gate] definition_changes = "warn"` relaxes it, and is read from the base branch only. A
  new contract, and a base with no approved contract, are not held. **This changes an outcome and an exit code
  in CI.**
- **The stop hook keeps its state outside the project**, in `~/.contexer/hooks/<project hash>.json`. A
  coding agent could write a passing `.contexer/hook-state.json` and stop with no replay; that file is now
  ignored and said once.
- **Route fixtures cannot leave the project or be a secret file, and a coding agent cannot change them
  (#265).** A run reads routes from the `contexer.toml` its tamper guard keeps, and the guard keeps the fixture
  files they name: adding a route or rewriting a fixture ends the run `tampered`. A route that cannot be used
  stops the replay instead of letting the request reach the live service. The guard no longer writes a kept
  file through a link that points out of the project.
- **What a check saw is masked where the check result is made (#223).** Its value, the page's errors and
  outline, and the page as first loaded are masked for the `[auth]` values, the known keys and tokens, and
  key-shaped text. Before, they were masked only in the coding agent's prompt in `contexer run`. Every reader
  now gets masked text: `contexer_verify` and the stop hook, the pull request body, the commit message, the issue
  comment, the Actions job summary, `result.json` and `report.html`, the checkpoint, and the `contexer test`
  fix prompt. The caveats in an issue's status comment are shown inert, as in the pull request body.
- **A run reads `contexer.toml` once, from the bytes its tamper guard keeps (#224).** The app's own code (a dev
  server start, an install) can no longer change what a replay uses between two checks. A change `finalize`
  finds now ends the run `tampered`, with no hand-over; before, it was put back and the run went on.
- **`contexer run --resume` no longer trusts the approval and guard values in the run folder (#225).** Each run
  keeps the content hashes a person approved and a digest of the files that define done in
  `~/.contexer/runs/<project hash>/<run id>.json` (under `CONTEXER_HOME` when set). A resume whose contract,
  approval or checkpoint disagrees with that record is refused, naming the contract. A run started by an
  earlier version has no record and is not resumed: start it again. `--resume RUN --pr` shows the checks and
  asks for them to be approved again, and `--json` with it needs `--yes`. A finished run is no longer resumed,
  so its `run.json` is never handed off as written; `contexer runs show RUN` says how it ended. `contexer runs
  prune` removes a removed run's record.
- **The stop hook never stands aside without a word (#226).** When it replays nothing it says why: no
  `.contexer/contracts` folder, no approved contract, a draft ("not checked, so not proven"), a run's lock and
  the process it names, or that nothing changed since the checks passed. An approved contract that was edited,
  or that the last commit had approved and is now gone or a draft, keeps the agent working under the same cap
  as a failing check, as the gate holds it. `contexer init --agent` writes a deny rule for `.contexer/` into
  Claude Code's `permissions.deny` (`Edit(/.contexer/**)`) and OpenCode's `permission.edit`, keeping the
  settings already there and adding the rule once. Codex has no such rule, and a shell command can still reach
  the folder, so the CI gate stays the backstop.
- **One rule for which files hold secrets (#228).** `secretfiles.py` is used by the reset preview, the `upload`
  step, the read tools of Contexer's own agents, the repository map and the secret scan. A reset command naming
  `.env.development` (any `.env.*` but `.env.example` and `.env.sample`), `.npmrc`, a key or a file git ignores
  no longer sends its text to the Intent agent; the preview names it as left out. A check can no longer upload
  `.npmrc`, a key, anything under `.git/` or a file git ignores. The secret scan warns about a secret file
  committed in a subfolder. Contexer's own agents may now read `.env.example` and `.env.sample`.
- **A run names what changed in files the pull request leaves out (#227).** It records the path, size and time
  of installed packages, `.env*` files and local databases before and after each coding turn, never their
  content. A change there, which no snapshot, diff or commit holds, is named in the verdict, the report and the
  pull request, and the pull request opens as a draft. `node_modules` changes in a turn that also changed
  `package.json` or a lockfile are not counted: the install explains them.
- **The gate names an approved contract a pull request deletes (#229):** "[id] was deleted in this pull
  request: its N check(s) are no longer verified", in the terminal and the job summary, beside the change
  warning. A contract new in the pull request gives no warning.

### Added

- **A review note that disputes the goal is put to the browser.** One check is drafted from the note, validated
  against the approved checks and replayed once on the delivered code. Refuted, it starts the review repair or
  ends the run needs human (exit 2) and shows the check; passing, the note is shown as answered. Kept in
  `review-check.json`, never in the contract; off with `[review] prove_notes = false` (#314, #262).
- **A check no correct page can pass gets no coding turn.** When a failing step acts inside an item an "… only"
  filter just hid, or a sibling check expects hidden, the failure is kept out of the repair prompt, the
  Diagnoser's lead for it is dropped, and the run ends needs human naming the fact (#250, #312).
- **The coding agent's doubt about a check is shown beside the result**, on a success too; it never changes the
  verdict. The Diagnoser is shown the sibling checks and those facts (#250).
- **`run.json` records `approved_flags`**: what was still flagged when the checks were approved (#312).
- **The hand-over names the files the checks need that are not in git.** `[checks.routes]` fixtures and
  `[auth]` upload files that `contexer.toml` points at are named in the note and the pull request (#310).
- **The Diagnoser can say a check may be wrong.** It is shown to the person and to the coding agent, and the
  run stops after one more identical failure. It never passes a run or drops a check (#250).
- **What the drafted checks leave out together is flagged.** Undo then reload, a toggle turned off again, an
  action on two items, and the empty state; and a bare `visible` text of the goal that another name on the
  page holds, with the `count … within` form that scopes it to one item (#299).

- **A check's name is flagged when it cannot tell two controls apart, or cannot fail.** A `flag:` for a role's
  name that is whole words of another name the contract uses (#298), and for a `visible` text that is in the
  name of what the same check presses or also expects, so it held before the steps ran (#299).
- **The coding agent is kept out of Contexer's records.** OpenCode and Claude Code are started with reads of
  `.contexer/runs` and `.contexer/shadow.git` denied; for every agent a run counts the tool calls that named
  them and says so in its summary, report and `end` event (`records_read`). Codex is counted only (#301).
- **A run says what it waited for the app's rate limit.** The `Time` line, `runs show` and the report say how
  much of the baseline and replays was waiting for the app's rate limit, with a hint to set `[checks] pause`;
  `run.json` has `limit_waits`. A pause learned from a 429 is in the code and off: on a real app it made the
  replays slower and a 429 still came in each (#302).

### Changed

- **A run whose checks passed while its review disputes a goal sentence says so first.** "Checks passed; the
  review disputes: ..." in the summary, the report, `run.json`, `result.json`, the `--json` end event and the
  first line of the pull request. The exit code is unchanged: only a check that ran is proof (#314).
- **`run --pr` pushes nothing when none of the goal's own checks passed.** With `--yes`, `--json` or no
  terminal the commit stays on the local branch and the note gives the push command; at a terminal it asks.
  `--draft-anyway` opens the draft regardless. The issue workflow is unchanged (#310).
- **A draft for a run that did not succeed says so in its title.** `[2 of 3 checks failing] …`, then one
  sentence; the failure text is folded (#310).
- **An expectation that cannot fail, and each gap, go back to the drafting model once.** Code decides what of
  its answer is kept; flags still never refuse an approval (#299).
- **Triage and the Diagnoser are told what code knows of the change**: whether a baseline ran, whose check
  fails and which files the change touched. The run view says "broke" only of a regression (#304).

- **The drafting prompts ask for more than the happy path**: the way back, an untouched neighbour, persistence
  after each kind of change, a filter under changing and empty state, and a check or question for every
  assumption (#299).
- **The coding agent's prompt says how its work is checked**: how a check is replayed, how long an `expect:` is
  retried and how the app is started (#301).

- **`contexer verify` and `contexer replay`: a check that failed while the app's own server answered 429, and
  was limited again when replayed alone, is unverified (needs action, exit 2).** It was a fail (exit 1) when
  an expectation had failed. **This changes an outcome in CI** (#283).
- **Every run with the review on runs the project's own commands (`test`, `lint`, `typecheck`) once before
  the first turn**, so a slow test suite runs twice in a run. `--no-review` runs none (#281).
- **In CI (`GITHUB_ACTIONS=true` or `CI` set), `contexer verify` and `contexer replay` fail on a flaky check
  unless the project sets `[gate] flaky = "pass"`.** Outside CI and in `contexer run` a flaky check passes as
  before unless `flaky = "fail"`. Flaky checks are named in every summary. **This changes an outcome in CI.**
- Checks that all fail at the same missing target are replayed once each, not twice (#261).
- A second run on an unchanged commit (clean working tree, same contracts and `contexer.toml`) does not replay
  the earlier checks that passed there, and says so. `CONTEXER_NO_BASELINE_CACHE=1` turns this off (#261).
- Contexer's own agents are told more of what code does with their answers (#247). A step the caller would
  discard (a move Triage may not take now) is sent back with the reason while a step is left, instead of
  reading "Accepted." An agent with tools and 8 steps or more is told when three steps are left, without
  changing a message already sent, so the cache still holds. Each cap on an answer is said in the description
  of the field it cuts. A transcript's end line says what the cache gave and whether the hand-in was forced.
- `read_file` and `grep` on a path that is not there say so and list up to 10 names of the nearest folder
  that exists, never a name they would refuse to open; `grep` used to answer "No match", which reads as "the
  file is there and does not say this". A literal search with no match whose pattern looks like a regular
  expression says that `regex` true asks for one (#247).
- The Diagnoser writes its evidence first: file, line and a quote, and code keeps a quote only when it finds
  it in that file. It then says whether the cause is in the code (`code`, `not_in_code` or `unknown`); a
  brief that found no cause hands on no cause and no change to make. It now sees each failure's failed
  requests and console errors, which check the change broke and which checks pass now (#250).
- When the Diagnoser finds no cause in the code, the run restarts the app (when Contexer started it) and
  replays the failing checks once, alone and then with every check, before paying for a coding turn. When
  they pass both times and the gate, deciding again, says pass, the verdicts are kept as flaky and no turn is
  spent; the run says so (#250).
- A repair prompt prints what the fix must not break, and a fresh coding session is told the latest three
  earlier leads and what came of each; a continued session is not (#250).
- A Reviewer note quotes the line it is about, and code looks for it in the file within 5 lines or among the
  lines the change removed. A note above low whose line is not there is kept as low. A high note about
  behaviour neither the goal nor a check states is kept as medium, unless it is about security or a weakened
  test. What was lowered, and why, is said beside the note (#248).
- A model's high note whose own test passed, or that the Referee set aside, no longer keeps the pull request a
  draft. It is still listed with what its test showed, and the run's review line counts it (#248).
- A Reviewer note's explanation (500 characters) and case (300) state their limit, and a longer one is sent
  back to be shortened instead of being cut mid-sentence. The pull request's Review table and the report show
  the line a note quotes and the case it names (#248).

- Contexer's own readers use less context on a real repository (#241). The Planner's first message holds a
  map of the repository, ranked by code for the goal and the checks, in about 1,000 tokens. `read_file`
  returns a window of 100 lines by default (was 200) and says how to ask for the next; `grep` returns 20
  matches by default (was up to 60), each cut to 160 characters, takes `limit`, and says how many more there
  are. The Diagnoser, the Planner, the Reviewer and the Prover share these tools. The Planner hands in once
  its calls have carried 50,000 tokens and the Reviewer at 60,000. The saving is not measured live yet.
- `tokens` in `run.json` and in the events means what it did, every token of the turn; what was paid for is
  in `usage` beside it, which is null in a `run.json` written before this release. The run view's count line
  no longer has `· N tokens` when the agent reports the parts; they are on the line below.
- A repair prompt is shorter (#241). A fresh session gets the goal, the rules and only the checks that do not
  pass in full (every check when none could run). The dev server's log is in it when a line says something
  went wrong, or when no check could run. An error or a page that several checks saw alike is shown under the
  first and pointed at by the others. One value from the page is cut at 400 characters. On the fixture cases a
  prompt is 21% to 38% shorter (`docs/production/cost.md`). Not yet tried with a live agent.
- OpenCode's `agent-usage` events come once per model call instead of once per look at the session, so a
  script that counts those events sees more of them; the totals are the same.

- `contexer hook stop --agent opencode` prints one line `{"note": ...}` before its answer when it replays. The
  answer is still the last line; a script that read the whole output as one object must read the last line.
- When the app did not start, the stop hook says "Contexer could not replay the approved checks" instead of
  saying they were replayed in a real browser.
- What a resume reads from the run folder is held to a shape before it is used: a session id that could read
  as an option of the agent's command line is not a session id, and a stop marker must name the run's own
  `stopped` snapshot (#238).
- A lane or a header line that has no room for all it would say drops a whole part instead of cutting a word,
  and the turn's counts are on a line of their own, so a terminal of 80 columns shows them whole.
- The output of `--plain` changed where it names the agent: a tool call line is `opencode > Edit app.js`, and
  what the agent said is `opencode: "..."`. A script that matched the bare line needs the prefix.

### Fixed

- **Two drafted checks that cannot both pass, and a step inside an item a filter hides, are flagged before
  approval** and sent back to the drafting model once. In a live run such a check made the repairs remove a
  correct filter, and the run reported success (#312).
- **A filter no check reads while it is on, and a Cancel no check presses after typing, are flagged as gaps.**
  "Mark applied" / "Undo applied" is recognised as an undo pair from the contract's own names (#312, #299).
- **A review note that quotes a behaviour drafted from the goal is no longer lowered to medium** (#314).
- **A failure that repeats is counted for each check on its own**, and a run ending at its attempt limit names
  a check that failed identically twice (#250).
- **A target may say what it is inside.** `"within"` in a step's or an expectation's target names one
  element, and the target is found in it; the approved line says `click button "Mark applied" in article
  "Card 2"`. A scope that is missing, or matches several elements, fails saying so (#308).
- **A scope named by its text is found when its words sit in neighbouring elements.** A list item that
  reads "A First message" from `<strong>A</strong><span>First message</span>` was "not on the page", and half
  the checks of two live runs could not be checked (#313).
- **A key of a target the check language does not have is refused by name, in a draft as in a file.** It was
  dropped silently, so an approved check could press another element than the one drafted (#308).
- **A run keeps the attempt that met more of what the checks expect, and quotes that attempt's failures.** On
  a tie of checks and score: more expectations met, then the later attempt, unless a pass would be lost or the
  failure is identical. The reason, the commit message and the pull request say "attempt 2 of 3 kept" (#309).
- **The same failure three times in a row ends the repairs.** Needs human, with the expectation named;
  unchanged at the default of 3 attempts (#309, #250).
- **A count of a text no longer counts a control whose label only contains it.** `at most 0 × text "Applied"`
  could not pass beside a "Mark applied" button, and a live run spent three coding turns on checks no page
  could satisfy. A control called exactly that, and text outside a control, count as before (#307).

- **A baseline that cannot run no longer makes old failing checks the coding agent's job (#304).** The replay
  of earlier contracts before the first turn signs in up to 3 times, with the dev-server time limits, and says
  why when it still cannot run. Then an earlier check that fails is "not judged": not counted against the
  change, never sent to a repair, never called proven, and named in the summary, report and pull request.
  **This changes how such a run ends:** it can succeed on the goal's checks where it failed before.
- **`run --pr` no longer pushes a file that was in the project and not in git before the run** when the coding
  agent changed it: it asks once at a terminal, and with `--yes`, `--json` or no terminal keeps the commit on
  the local branch and names the file. The issue workflow's patch refuses such a file. The hand-over note and
  the pull request name untracked files the commit sits beside or refers to, and say the checks ran in the
  working folder, not on a checkout of the commit (#305).

- **A check for `button "Save X"` no longer passes on, or clicks, a button named "Unsave X".** A role's name is
  matched as whole words, an element called exactly that is used first by expectations too, and the evidence
  names a longer-named element that stood for it (#298).
- **`run --pr` on a repository that was renamed on GitHub** opens the pull request on the new name and prints
  the `git remote set-url` command; the issue commands work there too. Redirects are followed on the API's
  host only (#300).
- **A pull request that cannot be opened keeps its text** in `.contexer/runs/<run>/pull-request.md`, and the
  note no longer says "Opened as a draft". A description rebuilt from `run.json` reads `result.json` and no
  longer says "Not done yet" for a run that succeeded (#300).

- **A failure stays a failure when the app limits its second replay (#295).** Seen live, in the trial replay
  of a draft: two checks failed, the second replay every failed check gets (to tell flaky from failed) was
  answered 429, and both were shown as "could not be checked ... this replay had no wait left", with no wait
  made. In a run such a check got no repair turn and the run ended needs human. That second replay now gets
  what a stopped first replay gets, once: the wait the app asked for when it fits `[checks] rate_limit_wait`,
  or a new sign-in when the session had ended, and a third and last replay. A pass there is flaky and a
  failure is failed. Stopped again, the check is **failed** with the first replay's evidence and a line that
  says the replay that tells flaky from failed could not be made, and why. One check is replayed at most
  three times. A limited check is no longer said to have "no wait left" unless the replay's total was spent.
  **This changes an outcome:** such a check was "could not be checked" (needs action, exit 2) and is now
  what its first replay made it: a failure (exit 1), or "could not run" when a step found no target. In
  `contexer run` it gets a repair turn.
- **A repair is kept when its only unproven check could not be checked (#292).** Seen live: attempt 1 had
  one real failure; the repair fixed it and another check was rate limited; both scored 19 of 20, the tie
  went to the earlier attempt, and the run restored the code with the known failure. An attempt is now
  compared first on what is held against it: every check that did not pass, except one the app stopped (a
  429, signed out); a check of another contract counts double, as a regression does. Then on score; on a
  full tie the earlier attempt stays. Before a run ends needs human on such checks alone it replays them
  once more on that attempt's files, after the wait the app asked for when `rate_limit_wait` allows it. A
  pass there is proven and the run can succeed (exit 0) where it ended needs human; the reason also says
  when the check had passed on an earlier attempt, which proves nothing about this one.
- **A rate-limited check waits what the app asked for, or not at all (#293).** Seen live: the app asked for
  44 s, the check was replayed after 30 s and was limited again. The wait is now the whole `Retry-After`
  when it fits `[checks] rate_limit_wait` (new; 0 to 300 s, default 60) and what is left of the replay's
  total (twice that); when it does not fit there is no wait and no second replay, and the reason names the
  app's figure and the setting to raise. After a check that stays limited, the next check is held for that
  wait, once, from the same total. One check can now wait 60 s where it waited 30; the default total stays
  120 s per replay.
- **A check that ends on the app's sign-in page in the middle of a replay was signed out, and is not said to
  name things wrongly (#290).** Seen live, in the trial replay of a draft on an app with a request limit: a
  check could not find the search field other checks had just filled, was offered "closest: a textbox with
  placeholder Email address", and was listed under "could not run · the element is not there yet, or the
  check names it differently". The browser was on the sign-in page: the app had ended the session. Now a
  check that ran signed in, failed with no 429 and ended at the `[auth]` `url` says "the replay was signed
  out: the browser was on /login" and offers nothing from that page. Contexer signs in again and replays it
  once, alone; a pass is a pass (not flaky) and says its first replay was signed out. Signed out again, it
  "could not be checked", exactly as a rate-limited check is (#283): needs action in `verify` and `replay`,
  and in a run no regression, no redraft of its steps and no repair turn. A new sign-in is made once for a
  check, at most twice in a replay and never after one that failed, and nothing it types is shown. Limits:
  the sign-in page is known by its address only, so an app that shows sign-in at the guarded page's own
  address or under a fragment is not seen; a check with a `goto` to the sign-in page, a `url` expectation
  naming it or `"login": false` is left alone; `contexer test` does not have the rule. **This changes an
  outcome:** a change that breaks how a session is kept, while the sign-in itself still works, used to fail
  such a check and now ends "could not be checked" (needs action, exit 2; a run ends needs human).
- **Contexer's own sign-in failing after a coding turn is not handed to the coding agent (#286).** Seen
  live: the `[auth]` sign-in timed out twice on a dev server that had just restarted, two repair turns were
  spent, and the coding agent rewrote the app's sign-in button so the click would land. In `contexer run`,
  when the baseline signed in with the same steps, a sign-in that fails after a turn is tried up to 3 times,
  the later tries after the page goes quiet and with longer limits. If it still fails and no changed file
  names the sign-in (its path, the `[auth]` route, or a name the `[auth]` steps find an element by), the
  attempt "could not be checked: Contexer could not sign in" and the run ends needs human with no repair
  turn; when a changed file does, it is a failure the coding agent is shown, as before. The line that read
  `0 of 0 checks proven` now says why no check ran. A file changed in a repair turn that followed a sign-in
  failure is a medium note for the person. The rule is on names, so a change that breaks sign-in from a file
  none of this names ends needs human where a repair could have fixed it.
- **A draft whose steps name what the page does not have is drafted once more (#287).** Seen live: the same
  goal drafted twice gave one draft that filled a placeholder the page never had, and it was saved with 4 of
  5 checks unable to run. `contexer contract draft`, and `contexer run` with no crew model, now give the
  drafting model one more turn with the steps that found nothing and their near matches, replay the
  redraft, and keep it only if fewer steps are missed; a "Redrafted once: ..." line says which was kept.
  The redraft may only rename targets: steps, values and expectations stay. Before any model, a step on a
  placeholder, label or test id that no page read has gets a `flag:`. Near matches for a missing
  placeholder or label name the page's fields first. A run with the Intent agent gets the flag, not the
  redraft.
- **An `order` over one item is flagged (#288).** `text "Zeta Labs" in descending order` matches one element
  and an order of fewer than two fails by rule, so it could never pass; it now gets a `flag:` that says so
  and what to target instead.
- **A check the app's own rate limit stopped is no longer blamed on the change (#283).** Seen live: 25
  signed-in checks made the app answer `429`, it sent the browser to its sign-in page, and two repair turns
  were spent on a login flow nobody touched. The 429 is recorded with its path and `Retry-After`, and the
  check is replayed once more, alone, after that wait (2 s when none was given; at most 30 s per check and
  120 s per replay). If it is limited again it "could not be checked: the app limited the replay's requests":
  never a regression, no repair turn. A change that breaks sign-in with no 429 fails as before.
- **A check that expects an option of a select to be visible is explained, flagged, and costs no third turn
  (#284).** An option of a closed select is never visible, so such a check could not pass whatever the code
  did. A `visible` expectation that finds its element and cannot see it now says why (an option of a select,
  a closed `<details>`, `hidden`, `display: none`, no size). To say a select offers an option, count it:
  `{"kind": "count", "target": {"role": "option", "name": "Company Z-A"}, "min": 1}`. The draft is told so,
  a `flag:` line says so before approval, and a run whose only failures are "present but not visible", the
  same twice though the code changed, ends and says the check may be what is wrong.
- **A project command that was already failing before the change no longer costs a repair turn (#281).** Seen
  live: every check passed on the first attempt, then a second turn spent 16 minutes on a lint that had never
  worked. A command that failed before and fails in the review is a low note; one that passed before and
  fails after still asks for the repair. `run.json` keeps `commands_before`.
- **A repair turn the review asked for that fails or times out is undone (#281)**: the project goes back to
  the attempt that passed, and the run ends on it.
- The review's "files nobody named" note names a rewritten lock file beside its manifest (#281).
- **A failed text expectation shows the part of the text it compared (#280).** It was cut at 120 characters;
  it is now shown up to 320, cut at a word, with the whole length.
- **Checks are no longer drafted from an app's loading screen.** A page was read half a second after it began
  to load; an app that shows a splash until it has fetched the session was read as the splash, so the draft
  saw no menu, followed no link and guessed every name. A page is now read once it has made no request for
  half a second, or after 6 seconds if it never goes quiet.
- **A draft on Azure or OpenAI no longer warns that the model "was unavailable" (#268).** Those providers
  answer with the dated snapshot of the model asked for; that is now read as the same model.
- **`contexer mcp` and `contexer hook stop` start faster (#236).** Each loaded every other command, and with
  them LangChain and LangGraph, before it could answer. Started by a coding agent, each now registers only
  itself, and the modules behind them import no model package. Measured on a laptop with 8 GB: `hook stop` in
  an empty folder 2.8 s to 1.5 s, the MCP `initialize` 4.5 s to 2.8 s.
- The block that is redrawn during a run is always at least one row shorter than the terminal. In a terminal
  of about 14 rows or fewer it could be as tall as the screen, and a stop or a question in the middle of a turn
  then left its top rows above the lines that stay. Where there is no room the checks go first, then the older
  lines under the lane that works, then the mascot; the three lanes go last (refs #239).
- The last event of a run takes the block away for good; it was started once more and stood until the command
  stopped it again (refs #239).
- The run view takes events from more than one thread one at a time. Two threads that both found no live block
  each started one, which Rich refuses ("Only one live display may be active at once"), and a block could be
  left redrawing after the run (refs #239).
- A regular-expression search in Contexer's read tools gets its whole 2-second limit for the search itself.
  Starting its process counted against it, and on a loaded machine a plain `tot.l` ran into the limit.

## 0.10.0 — 2026-12-08

This release fixes five security problems found by an audit of 0.9.2. If you run the issue workflow, read the
first entry: a workflow with one job may stop until you change it. Workflows written by an earlier
`contexer init` name the actions at `@main`; change that line to `@v0.10.0` to move with releases.

### Security

- **In GitHub Actions, a build no longer runs the coding agent beside a token that can push
  (GHSA-xxrm-f8cp-6hrj).** Code the agent writes runs as the same user as Contexer and can read the job's token
  from Contexer's environment. `contexer issue build` without `--hand-over`, and `contexer run --pr` /
  `--issue`, now stop before anything is approved or spent when any token of the job can push, or when GitHub
  does not say. The terminal, the job summary and the issue say how to go on: run `contexer init --issues`
  again for the two-job workflow, or set `hand-over: "true"` and add a job with the `issue/publish` action. To
  keep one job on purpose, set `allow-write-token: "true"` (`--allow-write-token`). Drafting is not affected,
  and the workflow `contexer init --issues` has written since 0.7.0 already has two jobs.
- **The snapshot git runs no filter driver and gets no repository token.** The agent can write to
  `.contexer/shadow.git`, so its config is written again before each call and no attributes file is read: a
  snapshot and a restore hold the bytes on disk whatever `.gitattributes` says.
- **The push reads no git settings but the repository's own.** In Actions the calls that carry the token ignore
  `~/.gitconfig` and the system file, use a fresh `HOME`, https only, no credential helper and no proxy a
  setting names, and the token is sent only to a remote on `GITHUB_SERVER_URL`. No git call has a token in its
  environment there.
- **The issue jobs keep their own Chromium cache.** It is saved right after the install, under its own key and
  under `$RUNNER_TEMP`, so a browser replaced during a build is not the one a gate run restores.
- **A Playwright trace no longer keeps a password a check typed, and the Actions no longer upload traces
  (GHSA-v826-2gcr-24cm).** A trace keeps what each step typed, every input's value and the requests with their
  bodies and cookies. A check that signs in by its own steps, or a `"login": false` check of the sign-in form,
  was traced when it failed, and both Actions uploaded the trace for anyone who can read the workflow run.
  Such a check is now traced only with `--trace on`, and `action.yml` and `issue/action.yml` leave
  `*.trace.zip` out of the evidence unless `upload-traces: "true"`.
- **A change Contexer pushes no longer carries a workflow, and the files CI runs are named before anyone merges
  (GHSA-vc64-v24f-q88x).** `contexer run --pr` and the one-job issue mode pushed whatever the agent changed.
  They now refuse what the issue workflow's publish job refuses: a change under `.github/`, another contract, a
  link or a submodule is committed locally and not pushed, and the note says why. The rules and the secret scan
  read everything that would be pushed, commits the agent made itself and files it staged included. Both
  hand-offs name the changed files CI runs (package scripts, dependencies, lockfiles, build files, test
  configuration, local actions) at the top of the pull request and on the issue.
- **The issue workflow no longer recommends a personal token.** With one on the publish job, the push and the
  pull request start the repository's own workflows, which run the agent's unreviewed change with its secrets.
  Keep the job's own token; to run CI on such a pull request, read the change, then close and reopen it, and
  keep the secrets that matter behind an environment with required reviewers.
- **A project's `.env` sets only the names Contexer reads (GHSA-q948-j2rr-fgr5).** A `.env` in a checkout could
  set `PLAYWRIGHT_NODEJS_PATH`, `BROWSER`, `EDITOR` or `HOME` and so start a program in commands that run no
  project code, such as `contexer doctor`. Contexer's own environment now takes from the file only provider
  keys and their endpoints (names ending in `_API_KEY`, `_AUTH_TOKEN`, `_ORG_ID`, the four AWS credential
  names, the catalogue's endpoints), `CONTEXER_*` and `OPENROUTER_*`. Every other value still reaches your app,
  and no longer reaches Contexer, the coding agent's shell or Playwright's driver.
- **Control characters in text from outside are shown, never sent to the terminal (GHSA-6qmp-qj4f-95j2).** An
  issue, a page, the coding agent or a log could carry `ESC` sequences that redrew the screen the checks are
  approved from. Issue text now loses its control characters except newline and tab, and whatever a command
  prints shows them as stand-ins (`␛`, `\x9b`). `contexer runs show --diff` does the same in a terminal; into a
  pipe or a file the diff is unchanged.

### Changed

- **`contexer init` writes the workflows with the actions at the release tag, not `@main`.** A workflow at
  `@main` ran every merge to Contexer's main branch in your CI on its next run. New workflows name the tag of
  the Contexer that wrote them (`@v0.10.0`); move to a later release by changing that line.
- **A browser driver that cannot start says what Playwright said**, not `KeyError: 'playwright'`.

### Added

- **`contexer update` updates Contexer to the newest release.** It asks pypi.org for the newest
  `contexer-agent` (only when it is run), works out whether this copy came from `uv tool`, `pipx` or `pip`, and
  runs `uv tool upgrade`, `pipx upgrade` or `python -m pip install --upgrade` with the Python Contexer runs on,
  never a `pip.exe` launcher. `--check` only says whether a newer release is out. A copy from a checkout, a git
  URL or a file is left alone with how to update it. On Windows the running `contexer.exe` cannot be replaced, so
  the update finishes in the same window once the command has ended; run in place, uv failed to copy the new
  launcher and pip left the old copy unable to start (#218).

### Fixed

- **A misspelt section or key in `contexer.toml` is an error that names the nearest one.** `[apps]`, `rest =`
  for `reset`, `[login]` for `[auth]` and `[agent] budget` were passed over: `doctor` said Ready, the reset never
  ran and every check ran signed out. `doctor`, `run`, `test`, `replay` and `verify` now stop before the app
  starts and say, for example, "[app] rest is not a setting; did you mean reset?". What a model drafts for a
  check is read as before (`DX-14`).
- **A `contexer.toml` saved by Windows tools is read, or refused with a sentence.** A byte-order mark is read
  past; UTF-16 (Windows PowerShell 5.1's `>`) says to save the file as UTF-8 instead of ending in a traceback
  (`DX-15`).
- **A Claude Code turn costs what it added, not the session's running total.** `claude -p --resume` reports
  the session's total, and each turn was charged it again: three turns of $1.06, $1.21 and $1.32 showed
  $3.59 for a run that cost $1.32, and `--budget` stopped early. Each turn is now the difference; Codex's
  token counts are read the same way. The spend of `claude-code` is said to be a list price, and Contexer's
  own agents on a Claude Code login are no longer told to set per-token rates (`COST-9`).
- **A coding turn ends when the agent's CLI ends.** A process the CLI started could hold its output open and
  turn a finished turn into a 900 s timeout; and a CLI that never read its prompt blocked with no limit. The
  turn now ends at the CLI's exit or its result, and the prompt is written where the limit and Ctrl+C reach
  it (`REL-24`).
- **A reset that cannot work stops the run before a coding turn is paid for.** `[app] reset` is run once on
  the app as it is, as the sign-in already was: a failure ends the run with "nothing was built and nothing was
  spent". A replay runs a failing reset once and says why once, with the first and last lines of its output. A `start`
  command with no `{port}` and no `[app] port` is a `doctor` warning and a hint when the app does not answer
  (`REL-26`).
- **`contexer demo --fix` works right after `contexer demo`.** The demo's own next step stopped with "contexer-demo
  is not empty". A folder that holds only the demo is reused: its `app.js` goes back to the seeded bug and earlier
  runs are kept. Any other folder that is not empty is still refused (`DX-18`).
- **A coding agent that is not installed is said before anything is drafted or spent.** `--agent codex` on a
  machine without `codex` asked for the drafting model, drafted and approved the checks, and failed at the first
  turn. `run` and `issue build` now stop at once with the install command and the agents that are installed;
  `doctor` says it, and `setup --agent` warns (`DX-19`).
- **The run's terminal says what is happening, and marks only what needs a person.** Every context read,
  triage move, revert and review count was printed as a warning (`warning: Context read: ...` with
  `--plain`); they now get the information mark, and a `strategy` line that says something did not finish
  stays a warning. A review stood on "Reading the change" for 7 min with no line for the project's own
  `npm run test`, lint and type check; each now has a line with its name, how it ended and its seconds, and
  the block names the one running. Each replay records the seconds spent on `[app] reset` and sign-in, in
  its result and in the verdict line of `trace.jsonl` (`DX-11`).
- **After "Succeeded" the run says what to do next, and every record gives the same count.** A run without
  `--pr` ended with an uncommitted change and no next step; it now ends on a `Next` line: the change is in the
  working folder and not committed, `git status` and `git diff` show it, the files under `.contexer/` to
  commit with it, or `--pr`. One run read "1 of 1 checks proven" in the terminal, "6 of 8" in the report and
  "6 of 6" in `runs show`; all three, `runs` and `--json` now count proven of every check replayed. The
  report's start is the run's, a check that was failing before is no longer tagged "proven", and each check
  that is not proven has its reason. `runs` never cuts the run id and shows the report from the project;
  `runs --stats` says "part of the cost of 1 run is not known" instead of "1 run with a cost that is not
  known" (`DX-12`).
- **Setup asks again on a typo, and its messages fit what happened.** `opnai` or `99` at the provider question
  and an unknown name at the agent question are asked again instead of ending setup; `claude` is taken for
  `claude-code`, and `--agent` is checked before a key or a model is tried. The proved provider and model are
  saved before the agent question. `contexer models` says "no key" when none is set instead of "rejected the
  key", and takes `--base-url`. An Ollama that is not running gets "Start Ollama (`ollama serve`)". `setup
  --show` names a variable in the environment only when it differs from the saved value (`DX-21`).
- **A project command that fails once is run again before it costs a repair round.** After every check passed,
  `npm run test` failed once under load; Contexer spent a coding turn that changed no file, replayed every check
  on the same files and ran every command again (412 s of a 25 min run), and the second review replaced the
  first in the report. A command that fails is now run once more: one that passes then is said as unstable, in
  the review and the last line, and asks for nothing; one that fails twice asks for the repair as before. A
  repair turn the review asked for that changes no file leaves the proven attempt and its review as they were,
  with no replay and no command run again. `run.json` and the report keep both runs, and the review's line on
  the screen names what it asks to fix (`REL-19`).
- **An earlier check that fails on its own is replayed alone before a repair.** A check of an earlier contract
  failed on a 500 from the dev server and went through Triage, the Diagnoser, a coding turn that changed
  nothing and a full replay, where it passed on the same files (208 s); the summary read "Attempts 3, attempt
  3 kept". The earlier checks that fail are now replayed once more, alone, after a restart of the dev server
  when its log shows a server error since the checks began. A pass alone proves nothing by itself, so every
  check is then replayed once more in order: one that passes there too is flaky, starts no repair and is named
  in the run's caveats; one that fails alone, or again with the others, goes to Triage as before. A check that passes after a turn that changed no file is marked
  flaky too, and the summary names the attempts that changed no file and whose change is kept (`REL-20`).
- **Checks that were already failing before the change are not replayed in every attempt.** Two checks of an
  earlier contract that failed at the baseline, for a reason the change could not touch, were replayed twice
  each in every attempt: 178 of 290 s of check time and 16 of 41 data resets, and they could not change the
  verdict. Such a check is now replayed at the baseline and once more, with no second try, on the attempt that
  is kept, so the hand-over still says whether the change happened to fix it; in between, its baseline verdict
  stands in for it and is said as not replayed. The verdict and the "already failing" line are unchanged
  (`COST-10`).
- **A scripted agent's turns file with a value that is not text is refused with a sentence.** `{"app.js":
  {"x": 1}}` passed the check and the run ended in "Internal error (TypeError: data must be str, not dict)".
  The run now stops before it starts and names the file, the key and the turn (`#206`).
- **`issue build` refuses a coding agent that is not installed with exit code 2, as `run` does.** It exited 3
  while its other refusals, escalation and budget, exit 2. The sentence posted on the issue
  is unchanged (`#207`).
- **`contexer bench --suite repair` checks that the coding agent is installed before the first case.** A missing
  command failed every case at its first coding turn. It now stops at once with the install command and the
  agents that are installed, as `run` and `issue build` do (`#208`).
- **A run resumed in a new process charges its first Claude Code turn what it added.** Each session's last
  total was kept only in the process, so after `contexer run --resume` the first turn was charged the session's
  whole `total_cost_usd` again: $1.06 and a stopped turn, then $0.11 more, read $2.38 for $1.32, and `--budget`
  could stop early. The totals are now kept in the run's checkpoint and carried into the new adapter; Codex's
  token counts the same way (`#209`).
- **The estimate before a run leaves out the Prover and the Referee when `[review] prove_notes = false`.**
  Their 10 calls per review were counted whatever the setting, so a project that turned proving off was shown
  20 more model calls than a run with two repair rounds can make. The run's settings now carry the setting,
  and `run` and `issue build` read it from `contexer.toml`. A project whose `test` script cannot prove a note
  (none at all, or one not known to run only the file it is given) is not shown them either (`#149`).
- **The Prover hands in before it reads its way through 65,000 tokens.** On a real app it was asked about
  notes on a page and a database query, read files until its 8 steps ran out and handed in no test. A note on
  a file the path alone says no unit test reaches (a page, a route, a migration, SQL, a stylesheet, a template)
  is no longer offered; the prompt makes an empty list the first and cheapest answer; and once its calls have
  carried 24,000 tokens the next call is its last, with only `submit` offered. A Prover that reads on in the
  tests now stops after 4 calls and 36,400 tokens instead of 8 and 72,800. The run says what it spent, and
  that no test was handed in so no note is proven; a test handed in at the mark is run and read again like
  any other. Its tokens count against the run's budget as before (`#154`).
- **Another test's failure no longer backs a review note.** A note's test was run with `npm run test -- <file>`,
  and a `test` script that ignores the file ran the whole suite: an assertion failing in any other test marked
  the note as backed and could ask for a repair. Notes are now proved only when the test script is vitest,
  jest, mocha or `node --test` (react-scripts' jest too, started through npx, pnpm, yarn or node too; after
  `&&` the last command is read), and the run says why no note was offered a test otherwise. A failure counts
  only when the output puts it in the file that was written (a FAIL line or a stack frame naming it, by its
  path in the project: `src/tests/x.test.ts` failing is not `tests/x.test.ts`); one that may be another test's
  proves nothing, before the repair and after it, where the note stays open and says that it is not known
  whether its test passes now (`#151`).
- **A review note no longer says "the test was dropped" while the coding agent's own file is at that path.**
  The repair prompt lets the coding agent create the note's test file to run it; when the repair did not make
  the test pass, the project went back to the passing attempt with the agent's file in it (an empty test, say)
  next to a note saying the test was dropped, and a reader could take that file for the proof. The file stays,
  as part of the attempt the checks proved, and the note now says it is the coding agent's and not the test
  that was run, or that the agent wrote the same test there and it stays in the change (`#146`).
- **A test kept after a review repair is linted and type-checked before it is handed over.** A model's test
  that failed before the repair and passed after it was added to the attempt after the project's `lint` and
  `typecheck` had run, so a kept test that broke the lint rules or did not type-check went into the pull
  request and could fail the project's CI. The commands that passed in the review are now run once more with
  the kept test in place: when one fails the test is not kept, and its note names the command and shows what it
  printed; one that failed without the test too, was not run or did not finish is named in the note as not
  run on the test, and one that passed is said too. When the file the project is put back with at that path
  is the coding agent's, the note says so (`#147`).
- **Ending Contexer on macOS and Linux ends what it started.** Each dev server, coding agent and `opencode serve`
  runs in a session of its own there, and only Ctrl+C was handled: `kill`, CI cancelling a job, a hook host at its
  time limit or a closed terminal ended Contexer alone, and a quiet dev server kept its port for the next run.
  SIGTERM and SIGHUP now stop every command as Ctrl+C does, and `contexer run` in order, with the project put
  back (a SIGHUP that `nohup` ignores stays ignored; after one, what goes to a file is still written there).
  For a kill that cannot be caught, SIGKILL included, a
  small watcher holds a pipe from Contexer and, once it closes, sends what is still running SIGTERM and then
  SIGKILL after 5 s (`REL-25`).
- **`no_errors` no longer fails on a 401 the page handles or on another site's failed request, and names a 5xx
  of the app's own API.** Chromium logs every 4xx and 5xx answer, from any origin, as a console error, and each
  one failed the check: a `/api/me` that answers 401 for a visitor, a blocked analytics script, a third-party
  call that failed. A 500 the page swallowed was caught only through the same line. Requests are now judged
  from the network: by default `no_errors` fails on a 5xx answer, or a request that failed outright, from the
  app's own server (its host, on any port: an API on 8000 behind a front end on 5173 is the app's), and says it as `GET /api/boom 500`, and on the app's own script or stylesheet missing (a
  4xx: no page can handle that); other hosts, other 4xx answers and requests the browser cancelled do not
  count. `[checks] network_errors = "own-4xx-5xx"` in `contexer.toml` counts every 4xx of the app too, and
  `"off"` no request. A check that failed only on such a line now passes, and an error the page's own script
  logs still fails it (`#211`).
- **`contexer verify` and `replay` name a flaky check, and so does the gate.** A check that failed and then
  passed when it was replayed was shown as a plain pass in the terminal and in `report.html`, and the decision
  gave no reason, so the job summary and the PR status were green with no word of it; only `result.json` marked
  it, on the check. Its row now has a mark of its own and a line with its first failure; the decision stays a
  pass with exit code 0, lists it under `flaky` in `--json`, and gives a reason naming it, which the job summary
  and the commit status carry. A run with no flaky check prints what it printed before (`#216`).
- **The README says how checks get their data and what happens to a flaky check.** Both were built and hard to
  find: asked how seeded database state is handled, the answer given was that it did not exist. The repository's
  README has a section with `[app] reset` and `[app.data]` and the replay of a failed check; `docs/usage.md` says
  when a check is run again, where a flaky one is marked (`result.json`, the last line and `--json` of `contexer
  run`, its pull request, the MCP server, and the terminal, `report.html` row and decision of `verify` and
  `replay`), and that it passes the gate; `docs/try-it.md` points to both from the step for your own app. The
  test that loads every documented `contexer.toml` example now reads the repository's README too (`#213`).

## 0.9.2 — 2026-12-06

From two audits of 2026-12-04: a newcomer's first hour, and mistakes in a project's own files.

### Added

- **`contexer contract remove ID` deletes a contract, and the gate says a draft can be removed.** Every goal
  tried once left a draft, and each draft kept `replay` and `verify --all` at "needs action" with no command
  to remove it. A draft is removed at once; a contract that was approved, or one that cannot be read, is
  asked about first, and `--yes` does not ask (`DX-20`).

### Fixed

- **`contexer verify "<goal>"` no longer says PASS when no model drafted the checks.** With no model, or one
  that did not answer, the goal fell back to checks from fixed rules, where the only one that gates is "the
  page loads without errors": a shopping cart on a page that says "Hello" read "PASS: 1 verified", exit 0. It
  now ends as needs action (exit 2), in the text and in `--json`, with why and the next command. The same
  holds when a model drafted and nothing is left that tests the goal, and that draft is not saved.
  `verify --contract` and `replay` are unchanged (`REL-29`).
- **Approving a contract never writes to another contract's file, and a copy that kept its original's id is
  refused.** A contract made by copying `todo-basics.json` to `heading.json` kept `"id": "todo-basics"`.
  `contexer contract approve heading` then said "Approved todo-basics" and replaced `todo-basics.json`: its
  seven approved checks were gone and the copy was still a draft. A contract in `.contexer/contracts` whose
  id is not its file name is now an error that names the file, the id and what to write, and `approve` writes
  the file it read (`REL-27`).
- **A misspelt key in a hand-written contract is an error, an empty contract is not approved, and
  `judged = "block"` now blocks.** `"criterias"` gave a contract with no checks that `contract approve`
  approved; `"chek"` turned a criterion into advice, so a replay said PASS; `"maxx"` turned "exactly 1" into
  "at least 1". A contract read from a file is now compared with what Contexer reads, and a key nothing reads
  is refused by name with the key it was probably meant to be. What a model drafts is read as before. A key that
  begins with `_`, `$` or `//` is a note and is read past, and a file from a newer Contexer is said to be that. Under
  `[gate] judged = "block"` (or `--judged block`) a criterion with no check ends the gate "needs action";
  before, the setting changed nothing. `verify` and `replay` now read the setting from `contexer.toml`
  (`REL-28`).
- **A contract file that cannot be read is one sentence in every command, with exit code 3.** A contract cut
  off in the middle, or with `"action": "tap"`, ended `contexer contract list` and `contexer run` in a
  traceback, gave `replay` and `verify` a usage box and exit 2, and put a validation library's text in
  `doctor`. Now each command says which file, where in it (`criterion 1 (add-shows-task), step 2, action`),
  what is there and what can be, then what to do next. For `replay` and `verify` that is a change of exit
  code, from 2 to 3. `contract list` still lists the contracts it can
  read, and `contexer test` reads them before a model is built (`DX-16`).
- **A contract saved by a Windows tool is read, or refused with a sentence.** Windows PowerShell 5.1's `>`
  writes a byte-order mark, or UTF-16. With the mark a contract was "Unexpected UTF-8 BOM"; in UTF-16,
  `doctor`, `replay` and `contract list` ended in a traceback. The mark is now read past, and any other
  encoding is one sentence that names the file and says to save it as UTF-8. The same for `contexer.toml` is
  not built yet (`DX-15`).
- **A model that cannot be reached is reported as that.** With a saved model that did not answer, a run ended
  "write the goal more concretely", `contexer test` ended "Could not test: Connection error." and
  `contexer doctor` showed a tick. The run and the test now name the model, its provider and its address and
  give the next commands, and doctor asks the provider once, waits at most 8 seconds, and warns when it
  cannot be reached or refuses the key (`DX-17`).
- **`contexer run "<goal>"` before setup says to run `contexer setup`.** Such a run used to start the app, save checks from fixed rules and ask for them to be approved; it
  now stops first with what `contexer test` says. A second draft of one goal is still numbered (`-2`), never
  written over the first, because nothing in a file says whether a person has edited it; remove one you do
  not want with `contexer contract remove` (`DX-20`).
- **An address in the dev server's log is no longer taken for the app.** Contexer read every localhost
  address the dev server printed as a place the app might be, so a line such as
  `[proxy] /api -> http://localhost:8000`, or an API or database tool started beside the app, answered
  first and every check ran against that program. The port the dev server was given is now tried alone for
  30 seconds; after that an address from the log is used only when the app is not building on the given
  port, its line does not give it to something else, and (on Windows and Linux) a process the dev server
  started is the one listening there. A start command whose API takes the given port and answers "not
  found" there is found at the address its front end prints; a server that ignores its port and calls
  itself an API or a backend is still found, as the last resort; and the run says which address it uses.
  On Linux and macOS a time limit also ends a process that handles SIGTERM after its shell has exited
  (`REL-22`, `REL-23`).


## 0.9.1 — 2026-12-05

Found by a first real run on someone's own project on 2026-12-05, and by a reliability audit the day before.
Two reviewers read all of it before the release; what they found is fixed and said in the entries below.

### Added

- **While the coding agent works, the run shows what it is doing, not only a timer.** "Agent working" and
  the seconds read the same for a turn that goes well and for a model that never answers. The block now
  shows the agent's last tool calls with the one it is inside marked (`› Run npm test`), the last thing it
  said as one quoted line, and its counts so far: tool calls, files changed, and tokens when the agent
  reports them (a count it does not report is left out, never shown as 0). Once nothing has arrived for
  30 s it says `no answer from <model> for 2m 10s`, as a warning after 3 minutes. The line that stays has
  the calls and tokens: `1 file changed, 4 tool calls, 93.1k tokens, 41s`. `--plain` prints the calls, what
  was said and the silence as lines, and `--json` and `trace.jsonl` have them as events. Claude Code, Codex
  and OpenCode each send what their stream has; none reports cost before a turn ends. A command line or a
  notice is masked like what the agent says, so a key in a command it ran is not printed. A turn that did
  not complete says why under its closing line. Tried live with OpenCode on an Azure `gpt-5.4` deployment;
  not yet with Claude Code or Codex (`#182`).

### Changed

- **Contexer is described as an autonomous agent harness for coding agents that owns "done"**, in the
  README, on PyPI and in `contexer --help`, not as an engineer.
- **Contexer is licensed under the Apache License 2.0, not MIT.** Apache 2.0 adds an express patent grant
  from every contributor and says how contributions are licensed. Releases up to 0.9.0 stay available under
  MIT. A `NOTICE` file is added at the root and in the package, and the wheel carries it with `LICENSE`.
- **The repository holds the tool and its docs only.** The landing page (`website/`), the launch kit and
  video (`marketing/`), the vendored agent skills used to build the page (`.agents/`, `skills-lock.json`),
  the October 2026 market research and launch brief (`docs/product/`, `docs/agentic/launch.md`) are
  removed. They remain in the git history. The README cites its sources directly.

### Fixed

- **With OpenCode and no coding model saved, a run builds on the model you chose for Contexer, and says so
  before you approve anything.** A settings file from 0.8.0 with Azure as the provider and OpenCode as the
  coding agent held no model for OpenCode, and so did `--agent opencode` on the command line. Contexer then
  filled in one of OpenCode's own free models, which answer nothing when a program calls them: the first
  turn waited 15 minutes and the run said only that it had timed out. That fallback is gone. With no coding
  model named, OpenCode is sent Contexer's own provider and model when OpenCode knows the provider
  (`azure/<deployment>`, `openrouter/...` and the rest of the catalogue), by the same rule `contexer setup`
  saves by. Otherwise the run is refused before anything is drafted or spent, with what to set. A model you
  name is used as given. The run's header shows the model and where it came from, and `contexer doctor` has
  an "OpenCode model" line. A chosen provider now comes before an OpenRouter key that is merely set, and
  `OPENCODE_MODEL_PROVIDER` alone no longer names a model (`#181`).
- **A check that observes nothing of what it describes is not offered as a check, and a goal no check tests
  starts no run.** A goal about the repository (remove committed secrets from git history, rotate them, add
  secret scanning) came back from the Intent agent as three checks that each opened `/` and expected no
  console errors, under three different descriptions. They were shown, approved, and a coding turn was paid
  for; on a running app, a turn that changed nothing would have ended "3 of 3 checks proven". Code now
  decides which checks are hollow: one that expects only `no_errors` under a description that names no error
  and no page load, a second smoke check of the same page load under other words, or every check being the
  same page load under different descriptions. A hollow draft goes back to the Intent agent once; what is
  still hollow is listed before approval under "Not checked: nothing in the app shows this", kept in the
  contract, and named in the run's last line, `run.json`, the pull request and the issue comments. When no
  check is left that tests the goal, `contexer run` ends before approval and before any coding turn,
  `contexer test` does not start the Tester and `contexer contract draft` saves nothing. With no app that
  starts, the reason also says how to tell Contexer to start one. Only a bare page load can be hollow: a
  check whose steps act on the page (a crash found by `contexer test`, a fix for an error on a form) is a
  real check whatever it expects, and a second smoke check of the same load is dropped, not listed as
  unchecked (`#183`).
- **Nothing OpenCode asks a person can hold a run until its time limit.** A model searched from the root of
  the drive, OpenCode asked whether it may leave the project, nobody was there to answer, and the turn sat
  until Contexer's limit and said only "timed out": three times out of three on an Azure `gpt-5.4`
  deployment. Contexer now starts OpenCode with what it would ask about refused: a path outside the project,
  the same call three times, reading an env file, and the tool that asks the person a question. An `ask` in
  your own OpenCode configuration is a `deny` for the run; what you allow stays allowed. A request that is
  pending all the same is refused while the turn runs, with a reason the model is given so it carries on,
  and the run says so. A turn that still ends at a limit with a request pending names it. With this, a
  whole run on that deployment succeeded in 1m 04s, 7 of 7 checks proven (`#184`).
- **A turn in which OpenCode's model sends nothing ends after four minutes and says why.** A run on a model
  that never answered waited the whole 15-minute turn and ended "Execution timed out after 900.0 seconds".
  A turn is now stopped once the session has gained nothing at all for `[agent] silence_timeout` seconds
  (240; 0 turns it off), and the reason names the model and the time and says what to try. When OpenCode's
  server said what was wrong (a rate limit it is retrying, a refused key), that is in the reason. An agent
  inside a long command, and a model that has begun to answer, are not silent. Claude Code and Codex are
  not ended early: their streams cannot tell a model that is writing a long file from one that is gone.
  A pass on files such a turn had already changed says the work may be unfinished, as a time limit does.
  A provider called at an address of its own (a local server, a gateway) is not passed to OpenCode as the
  stock provider: that run is refused too. Tried live on OpenCode's free model with a 60 s limit: the turn
  ended after 66 s with "OpenCode reported: Free usage exceeded" (`#181`).
- A file changed by a patch (`apply_patch`, how the gpt-5 family edits in OpenCode) is named in the run's
  activity and counted, instead of a bare "Edit".
- **Ctrl+C in the terminal no longer cuts short the git that puts your files back.** A terminal sends Ctrl+C
  to every process it started, so the snapshot store's git died with the press even though Contexer's own
  handler took it: in a restore of 3,000 files, 729 were put back and 2,271 were left as the attempt wrote
  them. That git, and the hand-off's git in your checkout, are now started outside the terminal's Ctrl+C,
  and a press that stops the program is acted on once the running git command has ended. A push stays on
  the terminal, where ssh can still ask for a passphrase (`REL-21`).
- **In a project that is a folder of a larger repository, what that repository ignores is no longer
  snapshotted, sent to a model or committed.** The snapshot store read only the ignore files inside the
  project folder, so a `.gitignore` at the top of the repository and its `.git/info/exclude` were never
  seen: a build folder and a local secrets file were in the run's diff, went to the Reviewer and the
  Diagnoser with it, and `--pr` then failed at `git add`, leaving the checkout on `contexer/<id>` with half
  of the change staged. Each snapshot now asks your repository what it ignores; the hand-over leaves such
  files out and names them, and goes back to the base branch when it fails before the commit (`SEC-12`).
- **The time limits on `[app] reset` and on the dependency install are real limits.** Both ran through a
  shell or npm's launcher, and the limit ended only that first process: on Windows the real command kept
  the output open and Contexer then waited for it with no limit (a 3 s limit answered after 20 s), and on
  Linux and macOS the command went on behind the run and changed the app's data under the next checks. The
  limit now ends everything the command started, and a run stopped during a reset ends the reset too
  (`REL-23`).
- **Three small files that broke quietly are now read, or refused with a sentence.** A `credentials.toml`
  saved by Windows PowerShell with a byte-order mark read as no keys, and the next `contexer setup` wrote
  it again with only the new key; it is read now, and a file Contexer cannot read is never written over:
  setup names the file and the problem and stops. A `run.lock` left by a killed run refused every run once
  its process id belonged to another program; the lock now records when its process started. A
  `turns.json` for `--agent scripted` written by PowerShell (a byte-order mark, or UTF-16) failed with a
  codec error; it is read now, and its errors name the file (`DX-13`).

## 0.9.0 — 2026-12-04

Milestone I, spending less on models: [the plan](docs/production/cost.md). The field test of
2026-12-02 on a real app, and a first setup from nothing on Azure on 2026-12-03.

### Added

- **A review note that a test proves can start a repair.** A model's note was advice and nothing was
  done with it, even when it was right. Now, after the Reviewer, a second call (the Prover) is asked
  for a unit test for each note above low, with the sentence of the goal the test is about. Code finds
  that sentence in the goal or in an approved check, writes the test to a new file, runs it with the
  project's own `test` script and takes it out again. A test that fails on an assertion is read once
  more by a third call (the Referee), which sees the goal and the test and not the note, and can only
  set the test aside. A note whose test failed and was not set aside asks for the one repair a review
  may ask for. After the repair the same text is run again: a test that passes now is kept in the
  project and named in the pull request as a model's; one that still fails is dropped and its note
  stays open. A repair that breaks a check is undone as before. `[review] prove_notes = false` turns
  it off. Tried on a real app with OpenCode and DeepSeek V4.1 Flash, and corrected twice by what that
  showed: asked in its own prompt, the Reviewer wrote no test in two runs, so the test is asked for
  in a call of its own; and the first test that started a repair was wrong (it took a rule the goal
  states for two lab tests and applied it to a third), so the Referee was added, and set that test
  aside 3 times of 3. Not yet seen on a real app: a right test going through a repair and being kept
  (`AGT-7`, [field test](docs/production/field-test-2026-12-02.md)).
- **Contexer's own model can be your Claude Code login, with no API key.** `contexer setup --provider
  claude-code` asks for no key: every call Contexer makes (drafting the checks, each step of its
  agents) is one `claude -p` with its tools off, in an empty folder, on the login `claude` already
  has. An agent's tools are described in the message and the calls it names come back as ordinary tool
  calls, so the Tester, the Reviewer and the others run as on any model. Setup suggests Claude Code as
  the coding agent on the same model: one model for checking and for coding. Tried live with no key
  set: setup proved an answer and a tool call, `contexer contract draft` drafted five checks, and an
  agent ran a tool and handed in its answer. A call takes a few seconds longer than over an API, and a
  dollar limit needs prices in `[agents]` (`MOD-9`).
- **One Azure key for checking and for coding.** With OpenCode as the coding agent and an Azure
  deployment as its model (`azure/<deployment>`), Contexer describes the deployment to the OpenCode
  server it starts: no OpenCode config file to write. `contexer setup --provider azure` now offers
  OpenCode on the deployment it just proved. The key is passed by name, not copied. Tried live on
  OpenCode 1.4.3 with a DeepSeek deployment (`DX-9`).
- **OpenCode is held to the approved checks, from inside OpenCode.** `contexer init --agent opencode`
  registers the MCP server in `opencode.json` and installs a small plugin
  (`.opencode/plugins/contexer.js`). When a session goes idle the plugin replays the approved checks; if
  one fails, it sends what the browser saw into that same session as the next prompt, so the agent
  repairs in the chat you are in. After three tries it says the work is not proven. A config file with
  comments is never rewritten: the block to add is printed. Tried live on OpenCode 1.4.3 with a DeepSeek
  model, once with the MCP server and once with the plugin alone (`INT-3`).
- **`contexer bench --suite repair --arm alone|rules|agents|ladder`** measures a coding model alone and
  with each part of Contexer's loop, all scored by the same replayed contract. `--compare` given twice
  compares two reports without running anything, naming each report's arm and models. No comparison of
  arms has been published yet: the one cheap model tried fixes every seeded bug in one turn (`EVAL-2`).
- **`contexer bench --suite repair --stack N`** puts up to N of an app's seeded bugs in the app at once,
  so a case is several fixes and counts only when the whole contract passes. Bugs that change the same
  lines go to different cases, and no bug is left out. A stacked report is compared only with one of
  the same stacks (`EVAL-5`).
- **`--arm goal`**: one coding turn told only the goal in a sentence and never shown a check. This is
  the coding model with no Contexer at all; `alone` already carries the approved checks. First
  comparison, OpenCode on Azure DeepSeek V4.1 Flash with `--stack 6` and three repeats: 42 of 48 cases
  fixed told only the goal, 48 of 48 with the checks and repair rounds
  ([results](bench/repair-results/opencode-azure-deepseek-v4.1-flash-stacked.md)).
- **A stronger coding model only for what the first could not fix.** `[agent] escalate_model` names a
  second model for the coding agent, and `escalate_after` says how many repair rounds in a row may fail
  to raise the best score before the run switches to it. Unset, it is 2, or one less than the repair
  rounds when that is smaller, so with the default 2 rounds the second model gets the last one. Code
  decides the switch: no model judges an answer. It happens once, in a new session with the first
  instruction and what the browser saw, and adds no round. `run.json` records the model of each attempt
  and `escalated_at`. A setting that could never take effect is refused before anything is spent. Not
  yet tried with a live agent (`MOD-7`).
- **`[agents.<name>] effort` sets how hard an agent's reasoning model thinks.** `"low"`, `"medium"` or
  `"high"`; `[agents] effort` is the default for all of them. It is sent to OpenAI and Azure reasoning
  models, Claude Opus 4.5 and later, Sonnet 4.6 and later, Fable and Mythos, and the models OpenRouter
  lists as taking it; otherwise it is left out and `contexer doctor` says so. If a provider refuses it,
  that call is repeated without it. A wrong value is refused when `contexer.toml` is read. Tried on
  Azure `gpt-5.4` with tools; the other providers are a rule on the model's name (`MOD-6`).
- **A cache key on OpenAI and Azure.** Contexer's agents send a `prompt_cache_key`, so one agent's
  requests in one project reach the same prompt cache. The key is a short hash and holds nothing of your
  project. `[agents] cached_input_usd_per_mtok` prices cached input when you set prices by hand, and
  input written to Anthropic's cache is billed at 1.25 times the input price. Azure `gpt-5.4` accepts
  the key; what it saves is not measured yet (`COST-6`, `COST-7`).
- **`run.json` says what was read from a provider's cache, and which model.** Per agent, `tokens_cached`
  and `model`, in `run.json` and in `contexer test`'s `result.json`; the coding agent's model as
  `agent_model`. `contexer runs --stats` shows the agents' tokens with the cached share, per model with
  `--by model`, and in `--json`. Older files still load (`COST-5`).
- **`contexer bench --sample N`.** The same N cases of the tester, reviewer or repair suite every time,
  spread over the apps, so a benchmark can be run before and after a change. Reports carry input, cached
  input and output tokens and cost per run, and `--compare` shows them for both reports. A sample is
  compared only with the same sample (`EVAL-4`).
- **Checks of one contract can start from different data.** `[app.data]` in `contexer.toml` names more
  reset commands (`no-reports = "..."`), and a check that says `"data": "no-reports"` starts from that
  command instead of `[app] reset`. The checklist shows it as `data:   no-reports`, the agent that
  drafts checks is shown the names and what each loads, and a name the file does not define stops the
  replay with the names it does define. Tried on a real app: a page with reports and the same page
  with none, both proven in one contract (`DX-7`).
- **A check can upload a file**: `{"action": "upload", "target": {"label": "Choose a file"}, "value":
  "tests/fixtures/report.pdf"}`. The file must already be in the project; a path that leaves it, names
  a secret or local data, or is over 20 MB is refused and nothing is sent. Hidden inputs, labels and
  buttons that open the file chooser work. The evidence names the file and its size, never its
  content. Tried on a real app: a report uploaded through its page and found in the list (`DX-6`).
- **What the goal states in quotes is checked, or said to be unchecked.** Code reads the sentences a
  goal gives in double quotes and compares them with what the drafted checks expect. The ones no check
  expects go back to the Intent agent once, by name. What is still expected by nothing is listed before
  approval under "Stated in the goal, checked by nothing:", kept in the contract, and counted in the
  run's last line, `run.json`, the pull request and the issue comments. When `[app] reset` names a file
  in the project, the Intent agent is shown it as the data every check starts from; `.env`, `*.db` and
  files outside the project are never read (`AGT-5`).

### Security

Found in a field test on a real app with an open model:
[what happened](docs/production/field-test-2026-12-02.md).

- **What a coding agent's tools leave in a project is never committed.** A browser tool from the
  person's own OpenCode configuration left `.playwright-mcp/page-*.yml` (signed-in pages as text) in the
  project, and the hand-over pushed three of them to a public repository. `.playwright-mcp/`,
  `playwright-report/` and `test-results/` are now in no snapshot, diff, revert or hand-over, and the
  hand-over's note names such a folder when it holds files. **A change the agent makes to a tracked file
  in one of these folders is no longer handed over** (`SEC-11`).
- **The coding agent is not pointed at the project's secrets.** The first instruction listed `.env` under
  "Files:"; it no longer names `.env`, `.env.local`, `.env.*.local` or `.dev.vars`, and it says not to
  read or print such files and that the test account is not needed. The OpenCode that Contexer starts
  refuses them to its read tool and as an argument of a shell command: tried live on OpenCode 1.4.3,
  where `cat .env` and reading `.dev.vars` were refused and both had been answered before. The shell
  rule matches command text, so a script that opens the file is not stopped (`SEC-11`).

### Fixed

- **`contexer setup` on Azure offers your deployments.** It listed every model Azure sells and
  suggested the first, an image model, which no resource can chat with. It now lists the resource's
  deployments with the model each serves (also in `contexer models --provider azure`, which reads
  `AZURE_OPENAI_ENDPOINT`), and asks for "Your Azure endpoint" in place of a gateway URL.
- **A model that does not answer in `contexer setup` is asked for again.** Setup ended there, so the
  provider and the key had to be entered again to try another model. With `--model` or `--yes` it
  still exits with code 1. A key the provider accepted is saved at once, so it is not typed again;
  a model is still saved only after it answered.
- The model question in `contexer setup` says what the model is for: Contexer's own work (drafting the
  checks, the tester and the reviewer). The coding agent is the question after it.
- **`contexer setup` asks again when the provider cannot be reached.** One dropped connection at the
  key step ended setup, and the provider, the address and the key had to be typed again. Setup now
  tries once more by itself, and then asks "Try again?". With `--yes` it still exits with code 1. A
  key the provider refuses is refused at once, as before. On Azure a dropped connection is no longer
  reported as a resource with no deployments (`DX-10`).
- **A step acts on the element with exactly the name the check gives.** A click on the button named
  "Upload" pressed "Cancel upload", which came first on the page, because a name is matched as a part
  of a name. An element whose name or text is exactly what the check says is now taken before one that
  only contains it. When several are still left, the first is used as before, and a failed check says
  how many the step matched (`REL-16`).
- **Sign-in waits for a slow first page.** The `[auth]` flow's expectations now get at least 20 s. On a
  dev server that had not compiled yet, a sign-in that worked was judged failed after 2 s. A sign-in
  that really fails is reported up to 20 s later than before (`REL-17`).
- **A stopped run no longer waits forever on its browser.** When a run ended while a check was still in
  its browser, the process never exited: Playwright answers a cancelled call by waiting for its driver
  again, and at that moment nothing is left to answer. Starting the browser now has a limit of 90 s
  (a check then fails with "the browser did not start within 90 s"), closing it has a limit of 5 s,
  the waiting calls are woken when everything is cancelled at once, and the browser's processes are
  ended when a limit passes. This covers the checks, the sign-in, the access probe, `contexer doctor`
  and the tester's browser (`REL-18`).
- **A run no longer ends on a bare "Succeeded" when something did not finish.** A project command the
  review stopped at its time limit is now a high note, kept in `run.json` with its seconds and limit, and
  holds a pull request as a draft; it starts no repair turn. A coding turn stopped at its time limit is
  said too. The state stays `succeeded`; the last line carries the warning mark and says the project's
  tests are not known to pass, or that the agent's work may be unfinished. Seen live: a run said
  "Succeeded" while one of the project's 250 unit tests failed (`REL-15`).
- **Project commands get 600 s each, and `[review] command_timeout` changes it.** It was 180 s, and a
  250-test suite that takes 157 s idle was stopped inside a run (`REL-15`).
- **The hand-over no longer says "all" when it was not all.** A run with 6 checks proven and 3 earlier
  checks already failing before the change wrote "Contexer proved all 6 checks in Chromium" in its
  commit. The commit, the issue comment, the commit status and the report now say "all N checks" only
  when every check was proven, and otherwise the count out of the total and what stands beside it. A
  check that a model judged is counted the same way, in the pull request too (`REL-14`).
- **`--pr` and `--issue` look for the base branch on the remote before anything is spent.** A base that
  only your machine has is refused at the start with the command that pushes it
  (`git push -u <remote> <base>`); before, the run worked, pushed, and GitHub refused the pull request.
  A remote that does not answer stops nothing and is said. Commits on the base that the remote does
  not have are said too, because the pull request will show them (`REL-14`).
- **The warning about earlier checks that were already failing says why.** Each reason is given once,
  so three checks that failed for one reason are one sentence (`REL-14`).
- **An agent's last step is its answer.** An agent that kept reading until its step limit handed in
  nothing: on a cheap model the Planner made 24 reads in 12 steps and the instruction went out without a
  brief. Before its last step an agent is now told to hand in what it has, and that step offers only
  `submit`. The agent's transcript has a `last_step` line when this happened (`AGT-6`).
- **A CI run that failed only because GitHub had no runner is run again by itself**, up to attempt 3. A
  run in which a job really failed is left alone (`REL-13`).
- **Two runs with OpenCode at the same time no longer break each other.** Each run starts its own
  OpenCode server on a free port. Before, both used port 4096: the second run borrowed the first run's
  server and failed with "OpenCode server is not reachable" when the first run ended.
  `OPENCODE_SERVER_URL` still names a server to use instead, and that one is never stopped (`REL-12`).

### Changed

- **A long agent run keeps the provider's prompt cache.** Once a large task or its newest results filled
  most of the context window, an old tool result was replaced at every step, and each replacement made
  the provider read the whole conversation again at full price. Old results are now cleared in batches:
  in a scripted 40-step run, 3 clearings and not 36. Each one is a `cleared` line in `trace.jsonl`. A
  run that never fills the window is unchanged (`CTX-6`).

## 0.8.0 — 2026-11-29

The entries marked *field test* come from running Contexer on a real app with a sign-in
(HealthCare.Ai) the way a new user would.

### Added

- **`[app] host` names the address the app is opened at** (*field test*). An app that only lets
  people sign in from `http://localhost:5173` could not be signed in to: Contexer opened it at
  `127.0.0.1`. `host = "localhost"` with `port` gives it the address it expects. A sign-in that fails
  now says where the app was opened.
- **A failed check says when the app sent the browser somewhere else** (*field test*). A clone with
  no `[auth]` ended every signed-in check on the sign-in page, and a check of the sign-in form started
  signed in and was sent to the app. The result records the move ("from /app to /login", paths only)
  and says which of the two it is.
- **A run's trace can go to an OpenTelemetry collector.** With `OTEL_EXPORTER_OTLP_ENDPOINT` set in your
  environment, `contexer run` sends one trace at its end: a span per model call and tool call with the
  names, token counts, times and costs `trace.jsonl` holds. No prompt, reply or page text is sent, a
  project's `.env` cannot switch it on, and a collector that fails does not fail the run. OTLP over
  HTTP as JSON; nothing new to install. Not yet tried against a real collector (`OBS-4`).
- **`contexer_probe`, a fifth MCP tool.** An agent working in the project can ask for the signed-out
  probe and is given its findings as advice, with the instruction to tell you and not to change a check
  because of them.
- **`contexer verify --probe` asks the app's API as a signed-out visitor.** A browser check on one
  signed-in account cannot see an API that answers anyone. The probe records what the signed-in pages
  read from the app's own API (`GET`, JSON), leaves out what a visitor's page reads anyway, and asks for
  the rest with no session. A read that gives a visitor the signed-in account's data is listed with the
  request that proves it, and written to `access.json`. No model; advice only, the verdict does not
  change. It cannot see one account reading another's data: that needs a second account (second part of
  `AGT-4`).
- **[docs/guide.md](docs/guide.md)**: Contexer in one read for someone new to it. Use, internals, system
  design, what was measured and the known gaps.
- **A check can ask the app over HTTP.** A `request` step (`"GET /api/notes"`) is sent with the session
  the check has, and two new expectations read the answer: `status` and `body`. A browser check on one
  account cannot see that an API answers someone it should refuse; this can. The step takes a method
  and a path of the app and nothing else, so it cannot be sent to another site, and a redirect is
  reported, not followed. For checks written by hand for now: Contexer's agents are not told about it
  yet (first part of `AGT-4`).

### Changed

- **Checks are drafted from the page sign-in lands on** (*field test*). On an app whose `/` is a public
  landing page even for a signed-in person, checks were drafted from that page: the model never saw the
  app's own menu and wrote a check that clicked "Create a free account". With `[auth]`, the page shown
  to the drafting model is now where the sign-in ended, with its address. With this and the entry below,
  the same goal that failed three live runs was built by OpenCode in one attempt and proven.
- **A drafted check that opens an address nobody gave is sent back** (*field test*). The goal said "the
  Readings page", the app's page linked to `/app/vitals`, and the check opened `/readings`. Such a check
  goes back to the model once with the addresses the app did show. If it comes back the same (a page
  that does not exist yet has no link to click) it is kept, and the guess is listed under what was
  assumed, where you see it before you approve.
- **`contexer test` exits 2 when the tester checked nothing** (*field test*). The tester opened an
  address that was a guess, saw "Page not found" and submitted a question; the run said "No
  confirmed bugs" and exited 0 with not one behaviour checked. That is now "Could not test". A script
  that read exit 0 from such a run as a pass will see 2. The tester is told to reach a screen
  through the app's own navigation, and the intent agent not to assume an address.
- The front page of the repository is shorter and leads with the two ways to use Contexer: inside the
  coding agent you already work in, or driving one. The how-to sections moved to
  [docs/usage.md](docs/usage.md) and the status with its live runs to [docs/status.md](docs/status.md),
  text for text.
- No behaviour change: `graph/nodes.py` and `cli/run_cli.py`, the two largest and most changed
  files, each lost a part to a module of its own (`graph/facts.py`, `graph/endings.py`,
  `cli/run_resources.py`). [docs/decisions](docs/decisions/README.md) records where code lives and
  four other decisions that would be expensive to reverse.

### Fixed

- **The app's address no longer depends on which name answers first** (*field test*). When the first
  request timed out while the app compiled, `localhost` answered next and that run used `localhost`
  where the run before used `127.0.0.1`: the same project signed in on one run and not on the next.
- **OpenCode is started without its language servers** (*field test*). After its first edit OpenCode
  waited 45 seconds for a TypeScript server, then began downloading and building an ESLint server and
  never came back: a one-line change used the whole 15-minute turn, twice. If you set `lsp` in your
  OpenCode config, or `OPENCODE_DISABLE_LSP_DOWNLOAD`, your value is kept.
- **A wrong value in `contexer.toml` is said in the file's own words**: `[app] host: input should be
  '127.0.0.1' or 'localhost' (it is 'example.com')`, where it was the validation library's text with a link
  to its documentation. That text also quoted the value, so a wrong value under `[auth]` could put a
  password on the screen and in a CI log. Nothing under `[auth]` is quoted now.
- `--url` that is not an `http://` or `https://` address is refused before a browser starts; an app nobody
  answers at is reported without the browser's call log.
- `contexer run "   "` is refused like an empty goal; it used to draft a contract with no goal.
- `contexer mcp --dir` on a folder that does not exist says so and exits 2; it used to serve nothing.
- **What the agent is handed says when the app sent the browser elsewhere.** The repair prompt, the MCP
  answer and the stop hook read a failed check's report; only its one-line summary said the app had moved
  the browser before the check did anything.
- **The tester sees the browser's own "Please fill out this field"** (*field test*). That bubble is not part
  of the page, so a form the browser refused was reported as "accepted with no message". A failed
  `expect` now says the browser did not submit the form, and which field said what.
- **The challenger is told when the steps started signed in** (*field test*). It set aside a reproduced
  finding because "the steps never signed in"; with `[auth]` they do not need to.
- **The hand-off says when `contexer.toml` is not in git** (*field test*). A pull request carried the
  contract and not the sign-in its checks need, so the next clone replayed them signed out.
- `contexer test --help` names the `contexer.toml` sections it points at. They were read as markup
  and dropped: "(default:  tokens, else 1,500,000)".
- `contexer issue build` refusing a dollar limit it cannot keep no longer tells you to use
  `--max-usd`, an option that command does not have. It names `max_usd` under `[agents]` in
  `contexer.toml`.

## 0.7.0 — 2026-11-28

### Added

- **`contexer run ... --pr --screenshots`** pushes one screenshot per check to a branch
  `contexer-evidence/<contract>-<commit>` and shows them in the pull request: checks that did not
  pass first, passed ones folded. Off by default, because the screenshots show your app's data to
  everyone who can read the repository. Only JPEG files inside the run's folder are pushed, never a
  trace, and nothing is pushed when the secret scan stops the hand-off. Deleting the branch removes
  the images from the pull request. Not checked: no real pull request was opened, so whether the
  images render on GitHub is unverified (`DX-2`).
- **Every run folder has a `trace.jsonl`:** each run event as `--json` prints it, and one line per
  model call and per tool call of Contexer's agents, named after OpenTelemetry's generative-AI
  conventions. It holds no prompt, reply, tool argument or tool result, and every line is masked.
  (`OBS-1`)
- Repaired tool calls are counted: per agent in its transcript (`repaired` on a tool line,
  `repaired_calls` on the end line) and in the `agents` rows of `run.json`. (`MOD-2`)
- `contexer doctor` shows what is known about the configured model (tool calling, parallel calls,
  strict schemas, vision, context window, prices) and where each fact comes from: the provider's
  catalogue, a measurement, or an assumption. (`MOD-1`)
- `contexer setup` makes one real tool call when nothing says whether the chosen model can call
  tools, saves the answer in `~/.contexer/models.json`, and prints the record. `--no-test` skips it.
  (`MOD-1`)
- `contexer bench`: every suite prints its rates with a 95% Wilson interval, and
  `--compare REPORT.json` says whether each rate is higher or lower than in an earlier report or
  cannot be told apart from it. The intervals treat every run as an independent trial of one rate,
  and `--compare` changes no exit code. (`EVAL-3`)
- **`contexer run` replays the other approved contracts once before the first coding turn.** An
  earlier check that passed then and fails after an attempt is reported as a regression, with the
  attempt that broke it: first in the repair prompt, and in the run view, the report, `run.json`
  and the pull request. (`AGT-1`)
- A run now reads more than the goal: the comments on the issue it started from (from people with
  write access only), the project's `AGENTS.md`, `CLAUDE.md` and `CONTRIBUTING.md` as they were
  before the coding agent started, and the stored intent. The Planner and the Reviewer are given
  them as quoted data, and the run prints which were read (`Context read: ...`). (`CTX-5`)
- The Planner's brief can list conventions the project states, and the Reviewer can note a change
  that breaks one. Both quote the line and name the file, and code drops any that the file does not
  state. A convention note is advice: it never starts a repair and never holds a pull request.
  (`CTX-5`)
- `contexer issue draft` gives the Intent agent the issue's comments by people with write access,
  quoted as data, as a run does.
- `contexer run` keeps what the coding agent was asked: `attempt-<n>/prompt.md` in the run folder,
  with secrets masked, and `report.html` shows it for each attempt. It can quote text from the
  app's pages and stays on the machine; a hand-off never commits it. (`OBS-2`)
- `contexer runs --stats --by model`: a row per model Contexer's own agents called (runs proven,
  attempts, calls, tokens, cost, cost per proven run, tool error and repair rates), counted from
  each run's `trace.jsonl`. (`OBS-3`)
- `contexer runs --json` and `contexer runs --stats --json` print JSON and nothing else. (`OBS-3`)
- `contexer run` shows the checks to approve as a numbered list with the keys under it: `y`
  approves, `n` does not, `e` opens the contract in your editor (`$VISUAL` or `$EDITOR`), and a
  sentence says what to change. (`DX-4`)
- `contexer run --plain`: the run without colour, redrawing or symbols, one line per event, nothing
  wrapped, for a CI log, a pipe or a screen reader. (`DX-4`)
- The review looks up every package a change adds to `package.json`, a requirements file or
  `pyproject.toml` on npm or PyPI. A name the registry does not have is a high note: it gets the
  review's one repair turn and keeps the pull request a draft. A package first published in the
  last 30 days is a medium note, or a high one when its name is one edit from a much used package.
  Only the package's name is sent. Where a registry of your own is set (in the project, in
  `~/.npmrc`, in pip's configuration or in the environment) nothing is looked up, and a lookup that
  fails is a low note that says nothing was checked. `[review] dependency_lookup = false` in
  `contexer.toml` turns the lookup off. (`AGT-2`)
- The review notes a validation the change removed (a `required`, a length limit, a call to a
  validator), and its notes about removed assertions and a removed confirmation now give the count
  and the removed lines. When the Planner's brief names files, one low note lists the files the
  change edited that nothing named. (`AGT-3`)
- Reviewer suite: 12 planted and 12 clean cases (two of each added). (`AGT-3`)
- `contexer runs show RUN` lists a run's attempts; `--diff` prints what the run changed and
  `--diff --attempt N` what one attempt changed, coloured and paged in a terminal. (`DX-4`)
- A tool call that a local server returns as text (Qwen, Gemma and gpt-oss formats through Ollama,
  llama.cpp or vLLM) is now run as a call when the model is not known to call tools natively. It is
  limited to the agent's own tools, checked against the tool's schema, and counted
  (`text_fallback_calls` in the transcript, `text-fallback` in the trace). The final answer is
  never taken this way. The formats were written from documentation, not recorded from a live
  server. (`MOD-3`)
- Cached input: Claude models are asked to cache the tools and the system prompt, OpenRouter calls
  carry a session id, and cached input tokens are recorded (`tokens_cached` in an agent's
  transcript) and priced at the cached price where the model lists one. Not measured live, and the
  OpenRouter field was not checked against OpenRouter. (`COST-2`)

### Changed

- `contexer bench --repeats N` now works on the repair and reviewer suites, and on the tester suite
  it repeats the seeded bugs as well as correct and benign code. On the gate suite it is unchanged.
  No suite has been re-run with repeats, so every published number is still one run. (`EVAL-3`)
- Releases: a version tag publishes only if the gate benchmark catches every seeded bug with no
  false failure on the tagged commit and CI passed on it. The GitHub release carries the benchmark
  report. **The release workflow has not been run yet.** The repair, reviewer and tester gates need
  a model key and stay a person's step before tagging. (`REL-11`)
- `[agents.<name>]` in `contexer.toml` now applies to `contexer test`: Intent, the Tester, the
  Challenger and the Diagnoser each run on the model and step cap named for them. `--model` is for
  every agent of that run; `--steps` wins for the Tester. (`MOD-5`)
- A model under `[agents.<name>]` that cannot be built stops `contexer run` and `contexer test` at
  the start. It used to print a warning and use the default model. `provider` with no `model`, and
  an unknown provider, are errors in `contexer.toml`. (`MOD-5`)
- `contexer run` says why Contexer's agents are off when the configured model cannot call tools. It
  used to go on under fixed rules without saying so. (`MOD-1`)
- A tool call from one of Contexer's agents is checked against the tool's schema before the tool
  runs. A call that does not fit gets the problem and the tool's required fields back, and an error
  from inside a tool is no longer reported as bad arguments. (`MOD-2`)
- The Diagnoser is shown the leads it already gave in the run, with the files the next attempt
  changed and which checks then passed, broke or kept failing, and is told to say when its new lead
  repeats one. No code compares leads: whether a repeat is named depends on the model. (`CTX-1`)
- CI runs the test suite on one worker process per core (`pytest -n auto`, pytest-xdist, now in the
  `dev` extra). The Ubuntu `Tests` job takes 11 to 12 minutes where it took 33 to 36, and its limit
  is 30 minutes. The same tests run and the same tests are skipped on each system.
- **A piped `y` no longer approves: a run with no terminal (a pipe, CI) approves nothing.**
  `echo y | contexer run "goal"` used to approve; use `--yes`, which is recorded as not reviewed by
  a person, or `contexer contract approve ID` after reading. At a terminal, one word that is not a
  key is asked about again and is no longer treated as a correction. (`DX-4`)
- **The review of a passing run sends the names of the packages a change adds to
  `registry.npmjs.org` or `pypi.org`**, one request per package, the name and nothing else of
  yours. Turn it off with `[review] dependency_lookup = false` in `contexer.toml`, or with
  `--no-review` for one run. Nothing is sent when a registry of your own is set in the project, in
  `~/.npmrc`, in pip's configuration or in `npm_config_registry`, `PIP_INDEX_URL` or
  `PIP_EXTRA_INDEX_URL`. Not seen as a registry of your own: npm's global config, a `pip.conf`
  inside a virtual environment, `C:\ProgramData\pip\pip.ini`, Yarn and pnpm settings, and a
  registry given only on a command line. (`AGT-2`)
- **`contexer run` refuses `--max-usd` (or `[agents] max_usd`, `[limits] cost_usd`) at the start
  when it could not enforce it:** the coding agent reports no cost (Codex, OpenCode), or a model
  Contexer's agents will call has no known price and the project sets no rates. The message says
  what to set. Before, the unknown part counted as $0 and the budget was never reached. (`COST-1`)
- **A token or cost limit that is reached now ends the run** (`budget_exhausted`) before the next
  coding turn. Before, Contexer's agents went quiet and the coding agent kept working. (`COST-1`)
- **An earlier check that was already failing before the run no longer fails the run** and is not
  sent to the coding agent to repair. It is listed as not proven on every verdict, in `run.json`,
  in the report and in the pull request, and the last line of the run says how many there are.
  `contexer verify`, `contexer replay`, the MCP server and the stop hook are unchanged: a failing
  approved check fails there. When the app does not start before the first turn there is nothing
  to compare with, and every earlier failure counts against the change as before. (`AGT-1`)
- **A run of a contract whose goal came from a GitHub issue reads that issue's comments from the
  GitHub API** when a token is available, also without `--issue` or `--pr`. (`CTX-5`)
- **`contexer issue build` and `contexer issue draft` use the models `[agents.<name>]` in
  `contexer.toml` names**, as `contexer run` does. A model named there that cannot be built stops
  the command. (`MOD-5`)
- **`contexer init --issues` writes a workflow with two jobs** (see Security). With it Contexer
  comments on the issue once the build has ended, not while it runs. A workflow written earlier
  keeps working as it did; write the new one with `contexer init --issues` after deleting the old
  file. The two-job workflow has not been run on GitHub yet (`REL-8`). (`SEC-10`)
- A run's summary says "cost unknown" where a cost is not known, instead of leaving it out or
  counting it as $0.00; `--json` prints `"cost_usd": null` for it. (`COST-1`)
- `contexer runs` and `runs --stats` no longer count a cost that is not known as $0: the sum is
  labelled "known", the runs are counted, and no cost per proven run is given. (`OBS-3`)
- Without rates in `contexer.toml`, each model call is priced from its own model's listed price,
  so a run with two models bills each at its own. `[agents] input_usd_per_mtok` and
  `output_usd_per_mtok` still override this for every model. (`COST-3`)
- `contexer test` reads `[agents] max_usd` and the rates, and refuses a dollar limit it could not
  enforce. (`COST-4`)
- `contexer issue build` refuses, before anything is approved or spent, a dollar limit it cannot
  keep, and says why on the issue. It now reads `[agents] max_usd` and the `[agents]` rates, as
  `contexer run` does; before, they were ignored there.
- A run now says when the Diagnoser did not finish and the repair prompt went out without a likely
  cause.
- The errors of `contexer run` have one form: what happened and why, the next step, the exit code.
  The refusals that were a boxed usage error are in it too; exit codes are unchanged. With `--json`
  an error is printed on stderr instead of not at all. (`DX-4`)
- `run.json` has `baseline`, `stale` and `regressions`; `result.json` has `decision.stale` and
  `decision.regressions`; the `verdict` event of `--json` has `stale` and `regressions`, and its
  `others_failing` no longer counts stale checks. A run with other approved contracts costs one
  more replay of their checks. (`AGT-1`)
- A diff too long for the Diagnoser or the Reviewer is cut by file, not at a character count:
  files named by the failed steps, the page's errors or the server log first, then the smallest,
  and the last line names the files left out. (`CTX-2`)
- A long agent conversation no longer grows without limit: past 60% of the model's context window,
  old tool results are replaced by a one-line note. The last three, the newest result of each
  tool, corrections and errors are kept. A model with no stated window is taken to have 128,000
  tokens. (`CTX-3`)
- Tools are sent to the model with strict argument schemas (every field required, optional ones
  nullable, no extra properties). A null for an optional argument means its default. No provider
  has seen these schemas yet. (`MOD-4`)
- OpenRouter requests ask for a provider that supports every parameter sent, so a provider without
  tool calling is not chosen. (`MOD-4`)
- The live block of `contexer run` shows the plan of the run with the current step marked, the
  most attempts the run may make, and the coding agent's budget next to its spend. It is drawn
  while checks are drafted too. The spinner moves. (`DX-4`)
- `openai`, `pydantic`, `python-dotenv`, `httpx` and `playwright` now have an upper bound at their
  next major version. (`SEC-9`)

### Fixed

- **A `no_errors` check no longer passes on an app that throws just after it loads.** Errors were
  counted after a fixed 250 ms; a slow machine could outlast that, and the macOS benchmark run of
  2026-11-26 missed `shop/load-crash` this way. The check now waits until the page's own short
  timers (2 seconds or less) have finished, for at most 3 seconds. Still outside the wait: an error
  from a longer timer, from `setInterval`, or from a network response that arrives after the timers
  are done. Not run on macOS yet.
- In Actions, the pull request said the evidence is in the `contexer-report` artifact; the issue
  workflow uploads it as `contexer-report-issue-<n>-<attempt>`. It now says the artifact's name
  starts with `contexer-report`.
- The tamper guard no longer fails when the whole `.contexer/contracts` folder was deleted; it puts
  the folder back.
- `contexer test --again` and `--correct` could pick the wrong feature when two were saved within
  the same instant.
- `[agents.intent] max_steps` and `[agents.triage] max_steps` now apply inside `contexer run`.
  (`MOD-5`)
- A second Ctrl+C during `contexer run` no longer interrupts putting the project back. It used to
  be able to leave the agent's half-done change in the project with no record of the run. Ctrl+C
  at a question now leaves the question at once. Not tried with a real key press at a real
  console. (`DX-4`)

### Security

- **The `grep` tool of Contexer's agents (Diagnoser, Planner, Reviewer) can no longer hang a run.**
  A pattern such as `(a|a)*$` used to hold the process on one 60-character line with no timeout
  able to fire. The tool now searches for the literal text; a regular expression runs only when the
  model asks for one, in a separate process that is stopped at the limit. Any search, literal or
  not, stops after two seconds and says so. (`SEC-5`)
- **Pull request text is inert everywhere.** The title and the commit message used the goal as
  written, so a goal ending "closes #12" closed issue 12 when the pull request was merged. Titles,
  commit messages, the pull request description, and the notes and errors Contexer posts on an
  issue now go through one escape: no mention notifies anyone, no `#12` or `GH-12` links or closes
  an issue, and bare URLs, reference links, HTML, character references and code fences are shown as
  text. The only issue a pull request closes is the one given with `--issue`. Not checked against
  GitHub's own renderer. (`SEC-8`)
- **The HTML report inlines only images from its own run folder.** A result that named another file
  as a screenshot had that file embedded in `report.html`, which is uploaded as an artifact in
  Actions. Since 2026-11-27 the `contexer test` report makes the same check: it no longer inlines
  a screenshot from outside its run folder. (`OBS-2`)
- Issue text: characters that do not render on GitHub (Unicode tag characters, bidi isolates, the
  soft hyphen, private-use and unassigned characters, variation selectors) are removed before an
  issue becomes a goal. Emoji and other scripts are kept. (`SEC-6`)
- `/contexer draft` and `/contexer answer` in a comment need write access; someone without it gets
  a sentence on the issue and nothing is drafted. Labelling an issue works as before. (`SEC-6`)
- The drafting prompt used when no tool-calling model is configured quotes a goal from an issue as
  data. (`SEC-6`)
- The app's own processes (dependency install, dev server, `[app] reset`) no longer see the keys
  and choices saved by `contexer setup`, or `LANGFUSE_*`. A variable you export, or set in the
  project's `.env` or `[app] env`, still reaches them. **This can break an app under test** that
  needs a key only `contexer setup` saved: export it, or put it in the project's `.env` or
  `[app] env`. (`SEC-7`)
- `~/.contexer/credentials.toml` is created with mode 600 (POSIX); the file is never readable by
  others while it is written. Its folder is created with mode 700 when saving the key or the
  settings creates it; a folder that already exists is left as it is. (`SEC-9`)
- Skills are bounded on load (30 files, 8,000 bytes each) and a skill file that is not UTF-8 no
  longer stops `contexer test`. (`SEC-9`)
- During `contexer run`, a skill file the coding agent changed, added or deleted is put back and
  the run ends as tampered. (`SEC-9`)
- A comment counts as Contexer's draft only when it begins with the draft marker. (`SEC-9`)
- **The issue workflow that `contexer init --issues` writes has two jobs.** The job in which the
  app and the coding agent run has a token that can only read: it cannot push, comment or open a
  pull request. It leaves the change as a patch. A second job with the write token, and no model
  key, runs nothing from the repository: it reads who approved which checks from the issue again,
  refuses a change that touches `.github/`, a contract other than the approved one, a symbolic
  link or a submodule, or that adds a secret, then pushes the branch and opens the pull request.
  New: `contexer issue event --hand-over DIR`, `contexer issue publish DIR`, the `issue/publish`
  action, and the `hand-over` input of the issue action. Not yet run on GitHub (`REL-8`).
  (`SEC-10`)
- Every third-party action in `action.yml`, `issue/action.yml`, the dogfood gate and the workflows
  `contexer init` writes is named by commit. Action inputs reach the scripts as environment
  variables. `ci.yml` and `release.yml` are not pinned by commit yet. (`SEC-9`)
- The status comment on an issue shows its headline and progress lines as plain text: a failure
  reason or a progress line can no longer close the code fence, mention someone or reference an
  issue.
- **The prompt Contexer sends to the coding agent is now masked like the copy it keeps.** A repair
  prompt quotes the page, so before this an `[auth]` password or a key the app displayed could
  reach the coding agent. The masker knows the `[auth]` passwords and codes, the key and token
  variables Contexer knows by name, and OpenAI, OpenRouter and Google key shapes; other secrets a
  page prints are not recognised. A password that is also an ordinary word is replaced wherever
  that word stands in the prompt.
- `~/.contexer/` is created owner-only (mode 0700 on POSIX) whichever file `contexer setup` saves
  first. Before, saving a model measurement first created it with the default mode. An existing
  folder is left as it is; on Windows the mode does nothing.

## 0.6.0 — 2026-11-26

The first release on PyPI: `uv tool install contexer-agent`.

An audit of the whole system on 2026-11-24: [what was found](docs/production/audit.md),
[the research behind the plan](docs/production/research.md), [the roadmap](docs/production/roadmap.md)
and [the tickets](docs/production/tickets.md).

### Added

- **A brief before the first coding turn.** With a model configured, a Planner reads the project
  (read-only, the Diagnoser's `read_file` and `grep`) and its `TaskBrief` is added after the first
  instruction: files to change, files to read first, what to reuse, the order of work, the edge cases
  the checks imply, what must not change. The goal, the checks and the rules are still written by
  code and are the same bytes with or without it. File names in the brief must exist inside the
  project; `.env`, `.contexer/`, absolute and `../` paths are dropped. With no model, a spent budget,
  a Planner that fails, or `contexer run --no-plan`, the instruction is sent as before. The Planner's
  calls count against the run's budget and are in the estimate; `[agents.planner]` sets its model
  and `max_steps` (default 12). Not measured yet: whether the brief lowers the number of repair
  rounds (`BRIEF-2`).
- **`contexer mcp`: Contexer inside the coding agent you already use.** A Model Context Protocol
  server on stdio with four tools: `contexer_checks` (the approved contract), `contexer_verify`
  (replay it in a browser and say what was seen), `contexer_brief` (the instruction for it) and
  `contexer_status` (the last run). No tool approves a contract, edits one or changes a setting, and
  a contract is named by its id, never by a path. Adds the dependency `mcp>=2.3,<3.0`.
- **CI on Ubuntu, Windows and macOS.** Ubuntu runs everything, as before. Windows and macOS run
  lint, the type check and every test that starts no browser on each push. All three install the
  package cleanly with pipx and follow steps 1 and 2 of `docs/try-it.md` (`contexer --version`,
  `contexer setup --browser`, `contexer demo` ending in `6 verified, 1 refuted`). The seeded-bug
  benchmark runs on all three once a week and when started by hand. pip downloads and the
  Playwright browsers are cached. Known: on macOS the benchmark missed one seeded bug
  (`shop/load-crash`) in its first run; it caught all 46 on Ubuntu and Windows.
- `pytest --no-browser` skips a test at the moment it starts a browser and runs every other test
  whole, for a machine with no Chromium.
- **A stop hook: the agent cannot say "done" while an approved check fails.**
  `contexer init --agent claude-code` (or `codex`) adds a Stop hook to the agent's project settings,
  keeping what is there. The hook runs `contexer hook stop`, which replays the approved contracts
  and refuses the stop with what the browser saw. After three refusals in a row it lets the stop
  through and says the work is not proven. Nothing is replayed when no file and no contract changed
  since the last pass. OpenCode has no hook that can refuse a stop, and `init` says so.
- **`contexer init --agent NAME` sets a coding agent up in one command.** Beside the stop hook it
  registers the MCP server (`.mcp.json` for Claude Code, `.codex/config.toml` for Codex) and writes
  the agent's instructions (a skill for Claude Code, a marked section of `AGENTS.md` for Codex and
  OpenCode): read the checks first, verify before saying done, never edit `.contexer/`. Existing
  files are kept. It warns when `contexer` is not on the PATH.
- A `contexer_verify` that passes every approved contract is remembered, so the stop hook does not
  replay the same files again when the agent stops.
- **[What Contexer sends, and what it does not do](docs/data-and-limits.md).** One page for a
  security review: which command calls which model, what each prompt contains, what is kept out
  and where that stops, every other network destination, what stays on disk, and what Contexer
  does not control about the coding agent it starts. Each row names the code behind it. No code
  changed.
- **`contexer runs prune --keep N`: remove old runs.** Run folders and snapshots were never removed.
  Prune keeps the newest N runs (20 by default), lists the rest with their sizes, asks, then removes
  those folders and their snapshots and collects the snapshot repository, reporting the space freed.
  `--dry-run` only lists; `--yes` does not ask; with no terminal and no `--yes` nothing is removed.
  It removes nothing while a run holds the project's lock (exit 2). A stopped run that can still be
  resumed is kept unless `--include-unfinished` is given. It deletes only run folders directly inside
  `.contexer/runs` and never follows a symlink or a junction. `contexer runs` itself is unchanged.

### Fixed

- **What the app prints is masked before it is kept.** A dev server that printed a key or the test
  account's password at start-up had it written to `server.log` and `result.json`, shown in the
  report, and sent to the model provider in the Diagnoser's task and to the coding agent in the
  repair prompt. Each line is now masked as it is recorded, so every reader of the log gets the
  masked text.
- **The task an agent is given is masked, not only what its tools return.** The diff, the failure
  report and the log tail in the first message of an agent's prompt went to the provider as built.
  A task with no secret in it is sent unchanged, byte for byte. For that to hold, the `sk-...` key
  shape now has to start a word: a test id or a class name such as `task-remaining-count-label-wide`
  was masked from `sk-` on, in tool results and transcripts too.
- **Check drafting without tools marks and masks what the app says.** The page, the project summary
  and the front-end source excerpt went to the drafting model with no `<untrusted>` marker and no
  masking (`contexer verify` with a goal, `contexer contract draft`, and `contexer issue draft` and
  `contexer run` when no crew model is configured). They are now wrapped and masked like in every
  agent's task, and the injection tests cover this channel.
- **In `contexer run`, the agents know the `[auth]` password.** The Intent agent, Triage, the
  Diagnoser and the Reviewer were given no list of secrets, so a page, a diff or a failure that
  showed the test account's password sent it to the provider. They get the same list `contexer test`
  gives its Tester. The Intent agent and the Challenger of `contexer test`, and the Intent agent of
  `contexer issue draft`, get it too.
- **`contexer run --issue N` reads the issue as GitHub shows it.** It built the goal from the raw
  title and body, so an HTML comment or invisible characters in an issue reached the agents unseen
  by the person who ran it. It now uses the same reading as the Actions path.
- The masker knows the `[auth]` password, the exact values of the key variables Contexer knows by
  name, and three key shapes; `SECURITY.md` and `docs/architecture.md` now say that, and what passes
  unmasked.
- **A run could end as succeeded on checks that had since been corrected.** Attempt 1 passed, the
  review asked for one repair, the checks were corrected, and a later attempt that failed the new
  checks was undone back to attempt 1 and reported as proven. Approving changed checks now drops
  that earlier pass.
- A run stopped while its checks were replaying, then resumed, recorded "App did not start: None"
  and paid for a repair of nothing. The app is started again.
- The project's file list shown to the Intent agent and the coding agent listed `.contexer/runs`
  first and walked `node_modules`.
- The warning about OpenRouter's free daily requests now covers Contexer's own agents and compares
  what is left with the most model calls the run can make.

- **A tool call a model wrote out as text is no longer taken for its answer.** The Reviewer given
  `{"name": "read_file", "arguments": {}}` as text ended as "no notes" and the Diagnoser with no
  lead, both marked `ok`. Text is an answer only when it has a field of the answer; a printed tool
  call, or JSON with none of the fields, is sent back with the reason.
- A tool call whose arguments are not valid JSON gets an error result under its own id. Before, the
  next request carried a call with no result, which OpenAI-style providers refuse.
- A reply cut off at the output limit is told so, with the limit, and the transcript records why
  each reply ended.
- Corrections are counted in a row, not over an agent's whole run: two are allowed, and a reply
  without a mistake starts the count again. Three narrated steps in a long Tester run no longer end it.
- **A run that hits a fault in Contexer still ends as a run.** It ended in a traceback with no
  `run.json` and the files left mid-attempt. Now the files go back to the best attempt or to how
  they were, the unfinished work is kept as a snapshot, `run.json` and the report are written with
  the new end state `internal_error` (exit code 3), the traceback is kept in the run folder as
  `crash.txt` with keys masked, and nothing is committed or pushed.
- **A check that fails is replayed once more, after the reset.** One that passes the second time is
  marked flaky: it counts as passed, no repair turn is spent on it, and the report, the terminal and
  the pull request name it. A pull request with a flaky check is opened as a draft, because a slow
  page and an intermittent bug look the same. **A check that really fails now takes two replays**,
  so a failing run is slower. `CheckRunner(replay_failed=False)` turns it off.
- `run.json`, each attempt's result and the marker of a stopped run are written to a temporary name
  and renamed, so a kill in the middle of a write leaves the old file whole. A run file that cannot
  be read is a plain "cannot be continued" on resume.
- The run lock is created with an exclusive open: of two runs started at the same moment exactly one
  goes on. `contexer test` takes the same lock.
- A sign-in that breaks outside its own steps (the browser closing, say) is reported as "could not
  sign in" instead of ending the command.

### Security

- A check's `goto` refuses an address a browser reads differently from Python (`http://other\@app/`),
  one with a user name in it, and one with `${NAME}` in it. **This can break a hand-written
  contract** whose `goto` contains `${NAME}`.
- A check stops at the first step after the page has left the app, so nothing is typed on another
  site. The sign-in from `contexer.toml` may still pass through one.
- `[auth]` cannot name a repository token, a model key or a tracing key.
- The model's search tool no longer follows a link or a junction out of the project or into a
  closed folder, and credential files (`.npmrc`, `.netrc`, `*.pem`, `id_rsa`, `.aws/`, any `*.env`)
  are closed to it.
- A hook or a setting planted in `.contexer/shadow.git` is not run by a snapshot, a diff or a
  restore.

- **The hand-off no longer runs what an agent left for git.** The repository's settings and hooks are
  noted before any agent runs. A changed `.git/config` stops the hand-off; a changed or new hook is
  not run, and the pull request says so. A hook that was there before still runs on your machine,
  without the repository token in its environment. In GitHub Actions no hook runs at all.
- **Every `.env` goes through one filter.** The file nearest the working folder was loaded as it was
  when any command started. Names that steer git, the GitHub client, proxies and certificates are
  never taken from a file, and an endpoint (`OPENAI_BASE_URL`, `CONTEXER_LLM_BASE_URL`,
  `AZURE_OPENAI_ENDPOINT`) is taken only when its key comes from the same file. **This can break a
  setup** that exports a key and keeps only the endpoint in `.env`: export both, or put both in the file.
- **The secret scan before a push reads everything that is staged.** It read the first 200,000
  characters of the run's diff, which a lockfile change alone can fill.
- **The contract that is committed is the one that was approved.** Files that define done are checked
  again when the run ends and put back if the app's own code changed them, and a contract file that
  differs from what the run approved is not committed.

Still open: [docs/production/audit.md](docs/production/audit.md) section 5.2.

## 0.5.0 — 2026-11-21

The [agentic harness](docs/agentic/architecture.md). Contexer now has its
own agents: one works out what you meant, one uses the app like a person,
one looks for the cause of a failure in the code, one decides what to try
next, one reads the diff. None of them decides whether the work is done:
that is still a check replayed by code. `contexer test` is new, and
`contexer run` has one loop that can wait for you, stop and resume.

### Live runs (2026-11-19, Claude Code, Contexer's agents on Azure `gpt-5.4`)

On [HealthCare.Ai](https://github.com/murtuza777/HealthCare.Ai), a React 19
and Vite app with a Cloudflare Worker, a local database and email sign-in.
Contexer had never been run on it and nothing was tuned for it.

| Run | Outcome | Attempts | Cost | Time |
| --- | --- | --- | --- | --- |
| `contexer test` on the public pages | No confirmed bugs; 5 working behaviours confirmed by replay; 1 question for the person | 20 Tester steps | not recorded | not recorded |
| `contexer run --pr`: a message for an empty or malformed email at sign-in | Passed: 3 of 3 checks, no review notes, [pull request #4](https://github.com/murtuza777/HealthCare.Ai/pull/4) | 1 | $0.85 for Claude Code, about 9,000 tokens for Contexer's agents | 4 min 5 s |
| `contexer run --pr` behind sign-in, frontend and Worker: first try | **Failed**, nothing proven. The test account stopped at a consent screen, so no check could run, and Contexer paid for three coding turns before ending | 3 | $6.26 | not recorded |
| The same change, second try | Passed: 4 of 4 checks, [pull request #6](https://github.com/murtuza777/HealthCare.Ai/pull/6). The review found that the change had removed a delete confirmation to make a check pass | 2 | $3.35 for Claude Code, about 50,000 tokens for Contexer's agents | 6 min 45 s |

The failed run is why a sign-in is now tried before anything is spent, and
the review note is why any high-severity note makes the pull request a
draft. The checks of these runs were approved with `--yes`, not read by a
person first. Details: [docs/agentic/phase-5.md](docs/agentic/phase-5.md).

Not run for this release: macOS, Codex live, and the issue flow against a
real GitHub issue.

### Security

Found by an independent review of the code before release; details and what
is still open are in [docs/agentic/readiness.md](docs/agentic/readiness.md).

- A check step reads only `CONTEXER_TEST_*` and the variables `[auth]` names
  from the environment, and a replayed `goto` cannot leave the app. **This
  can break a hand-written contract** that types another `${NAME}`.
- The dev server, the dependency install and `[app] reset` get no repository
  token. The project `.env` is read once and cannot set the names that steer
  git or the GitHub client.
- What git ignored stays out of snapshots whatever happens to `.gitignore`;
  a revert no longer deletes an ignored file.
- A change that adds a secret is committed locally and never pushed.
- Checks approved with `--yes` are recorded as not reviewed by a person, and
  the pull request is a draft that says so.

### Added (terminal)

- **A new run view.** One line per attempt, one for what the agent did, one
  for the verdict, with the checks that failed and what the browser saw
  under it. In a terminal, a block redrawn in place shows every check with
  its state, what is happening now, and the time and money so far. Tool
  calls stay out of the log unless `--verbose`.
- **`contexer run --json`**: the run as one JSON event per line, for CI and
  other tools. The last event has the exit code, the report and the pull
  request.

### Added (reliability)

- The issue flow: an approval given before the draft last changed is
  refused; the draft is found with a personal token too; hidden text in an
  issue does not reach the agents; pull request text from the app or a
  model is inert.
- The gate names a contract that the pull request itself changed.
- `--resume` lists the files it put back, and `contexer restore RUN
  --before-resume` returns them. The budget carries over a resume.
- `accept_dialog` and `dismiss_dialog` steps: a check can answer a browser
  confirmation, and one nobody answered is named in the failure.
- One run at a time per project; a plain message for a failed snapshot, a
  missing git or a port already in use.
- `contexer runs --stats`: how runs ended and what a proven run cost.
- **A first run without a browser.** A new install has no Chromium, and
  the fix Contexer printed (`python -m playwright install chromium`) fails
  after `uv tool install` or `pipx`, where `python` is another Python.
  `contexer setup --browser` installs it with the right one and needs no
  key; every hint and `contexer doctor` name that command; `contexer demo`
  offers the download to a person and then goes on. Found by following
  `docs/try-it.md` from a wheel in a clean environment.

### Changed

- **One run loop.** `contexer run`, `contexer issue` and `contexer demo
  --fix` run the graph. The loop of 0.4 is removed (see Removed).
- `docs/try-it.md` is rewritten around `contexer test` and the new
  `contexer run`. The earlier multi-agent plans moved to
  `docs/archive/multi-agent/`.
- A pull request is opened as a draft when the review holds a
  high-severity note of any kind, not only a security one.

### Added

- **Cost controls** (Phase 5). `[agents]` in `contexer.toml`: `max_usd`,
  one budget for the coding agent and Contexer's agents together
  (`--max-usd` on the command line); prices for a provider that reports
  none; a model and a step cap per agent. A run prints what it can use at
  most before it starts and what each agent used when it ends, and ends
  `budget_exhausted` on its best attempt when the budget runs out.
- **A sign-in check before anything is spent.** With `[auth]` configured,
  a sign-in that does not work ends the run before the first coding turn.
- **Checks are drafted from the signed-in app** and from the pages the
  goal names, not from the landing page.
- **A run behind a sign-in on a real project.**
  [HealthCare.Ai pull request #6](https://github.com/murtuza777/HealthCare.Ai/pull/6):
  a change across the frontend and the Worker, 2 attempts, 4 of 4 checks
  proven, $3.35. The Reviewer found that the change had removed a delete
  confirmation to make a check pass.
- **Security pass, first part** (Phase 5).
  - An injection suite: twelve hostile strings through every channel to
    every agent. It found that the repair prompt for the coding agent
    carried what the app printed unquoted; that is fixed.
  - OpenCode is denied edits under `.contexer/`, as Claude Code is.
  - `contexer run` and `contexer doctor` warn about an environment file
    git does not ignore and about a secret in a committed file.
- **First runs on a real project.** `contexer test` and `contexer run --pr`
  on [HealthCare.Ai](https://github.com/murtuza777/HealthCare.Ai), an app
  Contexer had not seen. The run opened
  [pull request #4](https://github.com/murtuza777/HealthCare.Ai/pull/4)
  there: one attempt, 3 of 3 checks proven, $0.85 of Claude Code.
- **The Reviewer: a passing run is read before it is handed over** (Phase 4
  of the agentic harness, graph engine).
  - A scan of the diff by code finds secrets, focused or skipped tests,
    deleted tests, removed assertions and leftover debug code. The
    project's own `test`, `lint` and `typecheck` scripts are run with a
    time limit and without credentials in their environment. With a model,
    the Reviewer agent reads the diff with read-only tools.
  - What code saw can get one more repair turn. If that turn breaks a
    check it is undone and the pass stands. What the model wrote is advice
    and never starts a repair. No note changes a verdict.
  - `contexer run --no-review` turns it off. The notes are in the report
    and in `run.json`.
  - `contexer bench --suite reviewer --agent scan|reviewer`: ten planted
    issues and ten clean diffs. The scan alone flags 4 of 10 with no false
    high-severity note; with the Reviewer on Azure gpt-5.4, 10 of 10 and
    one false high ([results](bench/reviewer-results/reviewer.md)).
- **Pull requests and issues on the graph engine.**
  - The pull request description adds what was understood, each attempt
    with what was decided after it, and the review's notes. A
    high-severity security note keeps a proven run a draft.
  - `contexer issue build --engine graph` (or `CONTEXER_ENGINE`).
  - With the graph engine and a model, `contexer issue draft` uses the
    Intent agent: the comment shows what it understood and its questions.
    `/contexer answer <text>` from someone with write access drafts the
    checks again with the answer applied.
  - An issue's text is quoted as data, under a fixed preamble, in every
    prompt it reaches. A contract drafted from an issue records where its
    goal came from (`origin`).
- **`contexer bench --suite repair`: the two engines, measured.** Each seeded
  bug goes to a coding agent once per engine; fixed means the gate passed.
  `--repair-only` makes every fix a repair, `--model` picks the coding
  model, `--engine`, `--bug`, `--limit` and `--rounds` narrow the run. With
  OpenCode on Azure gpt-5.4 both engines fixed 46 of 46 bugs with one repair
  each; the graph took 17% longer. The bugs were too easy for that model to
  tell the engines apart
  ([results](bench/repair-results/opencode-azure-gpt-5.4.md)).
- **`contexer run --engine graph`: the closed loop as a graph** (Phase 3 of
  the agentic harness, opt-in; `classic` is still the default). Also
  `CONTEXER_ENGINE=graph`.
  - **Stop and continue.** `contexer run --resume RUN` continues a run that
    was stopped with Ctrl+C or whose process died, from a checkpoint in the
    run folder. The files are reset to the last snapshot first. It refuses
    when a contract, the intent or `contexer.toml` changed while the run was
    stopped.
  - **Approval inside the run.** With a model configured, the Intent agent
    drafts the checks and the run waits: `y`, `n`, or type what to change.
    A typed correction redrafts the checks and asks again;
    `--resume RUN --correct "..."` does the same for a stopped run. Changed
    checks are never built against until they are approved.
  - **Triage.** After an attempt that does not pass, a model chooses the
    next move (repair in the same session, a fresh approach, roll back to
    the best attempt, ask you, stop) among the moves code lists as legal.
    An answer outside that list falls back to the 0.4 rules. No move can end
    a run as succeeded: only the gate's pass does, and it is checked again
    when the run ends.
  - **The Diagnoser in the loop.** The repair prompt still carries what the
    browser saw; the Diagnoser's likely cause is added as a marked lead.
  - The report and `run.json` list each Triage decision and who made it, the
    intent, and what each of Contexer's agents used.
  - With no model configured for Contexer's own agents the graph applies
    the 0.4 rules; every controller test runs on both engines.
- New dependencies: `langgraph` and `langgraph-checkpoint-sqlite`.
- **Guardrails**, built on one rule: assume the model is compromised. A
  page, a file or a saved skill can carry text written to steer it, so each
  guardrail is a property of the code, tested with a scripted model that
  does what an attacker wants (`tests/test_guardrails.py`,
  `docs/agentic/hardening.md`).
  - **A budget per run**, shared by every agent: `[limits] tokens` and
    `cost_usd` in `contexer.toml`, `contexer test --max-tokens N`, default
    1,500,000 tokens. A run that reaches it stops calling the model; what
    was found is still replayed and the fix prompt is written from the
    facts. `result.json` lists what each agent used.
  - At most 25 tool calls are run from one reply, and the same call four
    times in a row is refused.
  - **The browser stays on the app.** `goto` to another origin is refused;
    an action that leaves the app's origin is undone and not recorded;
    pop-ups are closed.
  - `contexer test --url` to a host that is not this machine or a private
    network needs `--allow-remote`: the Tester clicks and submits for real.
  - The Diagnoser's brief is validated before it reaches the fix prompt
    (files must exist inside the project; cause and instruction are
    capped), and the prompt tells the coding agent what a model-written
    section may not ask for.
  - Skills are capped in size and number, `--no-skills` ignores them, and
    whatever a run adds to the intent is printed.
  - Text from the app is marked as untrusted in every prompt.
  - The tamper guard covers `contexer.toml` as well: it names the command
    Contexer runs to start and reset the app.
- A tool audit in `docs/architecture.md`, enforced by a test: which agent
  has which tool, and that none of them can write to the project.
- A held-out benchmark app, `bookings`, that no prompt was tuned on. **It
  showed that the Tester's zero false alarms did not generalise: 3 of 6
  bugs found, and a bug reported on correct code in 2 of 4 runs.** Two
  guards were added because of it and it was measured again: 0 false
  alarms in 4 runs, still 3 of 6 found. `bench/RESULTS.md` has all three
  measurements and why the last two are not held-out evidence.
  - **The Challenger**: after replay, one model call reviews each
    confirmed bug and can set it aside as the tester's doing, with a
    reason that is shown. It can only remove.
  - **When the app said why**: a failed check records the messages the
    app is showing. A bug whose check failed while the app displayed a
    message is listed for you with that message and not reported as a
    bug. Decided by code, with no model.
- `ruff` and `pyright` run in CI before the tests. The package is type-clean on Windows, Linux and
  macOS, and modules no longer call each other's private functions.
- **The loop without a coding agent in the middle.** `contexer test` now
  understands the goal, tests against it, and writes the fix prompt; you
  paste the prompt into any coding tool and run `contexer test --again`.
  - **Intent** (`.contexer/intent/<feature>.md`): the goal, the behaviours
    derived from it, your corrections and the assumptions taken, as
    Markdown you can edit and commit. The Intent agent asks at most 3
    questions, each only where two readings of the goal would be tested
    differently; `--yes` takes the likeliest reading and records it.
    `--correct "deleting should ask first"` records a correction, updates
    only the checks it affects, and tests again. The tamper guard covers
    the intent like a contract.
  - **Fix prompt** (`fix-prompt.md`, printed, `--copy` for the clipboard):
    the Diagnoser reads the project (read-only) for the likely cause. The
    facts in the prompt (steps, expected, actual, exceptions) are inserted
    by code from the replay, word for word; the cause is labelled a
    hypothesis. With no cause found the prompt is still complete.
  - **`--again`**: replays the checks the last run confirmed, with no model.
    If any still fails it says which and stops; if all pass it explores.
  - **Project skills** (`.contexer/skills/<name>.md`): up to 3 things per
    run the Tester learned about operating the app, given to later runs as
    advice. A skill containing a secret is refused.
  Live on the demo app with Azure `gpt-5.4`: 3 bugs confirmed, a fix prompt
  naming the `refesh()` typo, a one-line fix by a coding agent from the
  pasted prompt, and `--again` green on all 6 saved checks. Skills are
  built and safe, and **no saving from them has been shown**: over twelve
  runs on the sign-in fixture the Tester took a median of 17 steps without
  skills and 18.5 with three saved ones, with identical runs differing by
  ten steps or more. See `docs/agentic/phase-2.md`.
- **`contexer test "what the app should do"`**: the Tester agent uses your
  running app in a real browser against the intent you state, then every
  finding is replayed by code in a fresh browser. Only findings that
  reproduce are shown: confirmed bugs, confirmed working behaviours, and a
  count of the ones that did not reproduce. No coding agent is involved and
  nothing in the project is changed. Options: `--url`, `--steps`, `--model`,
  `--provider`, `--save` (keep the confirmed checks as a draft contract),
  `--json`, `--open`. Exit codes: 0 no confirmed bugs, 1 confirmed bugs,
  2 could not test, 3 error, 130 stopped with Ctrl+C.
- **Azure AI Foundry** as a provider (`azure`): set `AZURE_OPENAI_API_KEY`,
  `AZURE_OPENAI_ENDPOINT` and use your deployment name as the model. The
  endpoint is accepted however the portal showed it. Azure and OpenAI are
  sent `max_completion_tokens`; Azure's current models refuse `max_tokens`.
- The Tester reports behaviour the intent does not mention (does data
  survive a reload?) as **questions**, shown apart from the bugs. A live run
  had reported one as a bug; only a broken stated behaviour or an outright
  failure is a bug.
- `reset` returns the fresh page, so the Tester does not spend a step asking
  for it, and the Tester tests a behaviour that acts on one item of a list
  with at least two items. With one task in the list, a delete that removes
  the wrong task looked correct.
- **Browser tools** (`browser/tools.py`, `browser/recorder.py`): `snapshot`,
  `click`, `fill`, `press`, `select`, `check`, `uncheck`, `hover`, `goto`,
  `read_errors`, `screenshot`, `expect` and `reset`, on one page that reuses
  the project's sign-in. They are the verbs of the check language and act
  through the code that replays checks, so every action is recorded as a
  `Step` and every `expect` as a replayable observation. A target that
  matches nothing comes back as an error with the page's snapshot; typed
  passwords are masked in what the model reads and in the transcript.
- **The Tester** (`crew/tester.py`, `crew/prompts/tester.md`): tests each
  stated behaviour and then the edge cases (empty input, twice, undo, reload,
  signed out). A finding points at one `expect` result; code copies the steps
  and the expectation from the recording and refuses a finding the
  observation does not support. Findings recorded before a step or time
  limit are kept.
- **Freeze and replay** (`browser/freeze.py`): a finding becomes a `Check`
  and is replayed twice with `CheckRunner`. A bug is confirmed when its check
  is refuted both times, a working behaviour when it passes both times;
  anything else goes to `unconfirmed.json` with the reason. Confirmed checks
  form a draft contract.
- `contexer bench --suite tester --agent tester` measures the Tester on the
  seeded bugs. **First numbers, Azure AI Foundry `gpt-5.4`, 2026-11-17: 25
  of 40 seeded bugs found, 0 false alarms in 22 runs on correct code**, 11
  findings rejected because the correct app fails their check too, 14.0M
  input tokens. One run per variant. Detail and the reasons for each miss
  are in `bench/RESULTS.md`.
- The tester benchmark counts a finding on a seeded bug that the correct app
  also fails as **rejected**, apart from a **false alarm** (a finding on
  correct code).
- **Chat models that can call tools** (`llm/chat.py`). `chat_model(provider,
  model)` builds a LangChain chat model for every provider in the catalog,
  with the same keys and precedence rules as the drafting model: one class
  for all OpenAI-compatible providers, Anthropic's own for Anthropic. New
  dependencies: `langchain-core`, `langchain-openai`, `langchain-anthropic`
  (and through them `anthropic` and `tiktoken`); `openai` is now 2.45 or
  newer. LangChain is imported only when an agent runs.
- **`run_agent`** (`crew/base.py`): the one loop every Contexer agent runs
  in. Model call, tool calls, results, repeat, until the model hands in an
  answer that fits the agent's schema or a limit set in code is reached
  (steps, time, output tokens, two corrections of an invalid answer). A tool
  that raises is an error result for the model, not the end of the run.
  `tests/fakes.py` has the scripted chat model the agent tests use.
- **Agent transcripts** (`crew/transcript.py`): `agents/<name>.jsonl` in the
  run folder, one line per model call and tool call with timing and token
  counts. Secrets are masked with the checks' redaction, in the transcript
  and in tool results before the model reads them.
- Optional Langfuse tracing: `pip install "contexer-agent[tracing]"` and set
  `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`. Without them the package
  is never imported and nothing leaves the machine.
- **The tester benchmark**: `contexer bench --suite tester --agent stub`. An
  agent gets each fixture app's goal (not its contract) and the running app;
  its findings are replayed by code. A bug counts as found only when the
  finding fails on the buggy app and passes on the correct one; a finding
  that fails on correct code is a false alarm; one that does not reproduce
  is dropped and counted. The stub agent reports nothing, so the suite runs
  with no model: 0 of 40 found, 0 false alarms. Results are written to
  `bench/tester-results/`. `contexer bench` without `--suite` is unchanged.
- `contexer doctor` says whether the model in use can call tools, from the
  provider's own model list. A model that cannot gets an error that names it.
- A link checker for the Markdown in this repository
  (`pytest tests/test_docs_links.py`): relative links and heading anchors,
  no network.

### Removed

- **The classic engine**, the run loop of 0.4. It stayed as `--engine
  classic` until the graph had fixed the same seeded bugs (46 of 46 on
  each). `--engine graph` and `CONTEXER_ENGINE=graph` are still accepted;
  any other name is refused before anything runs, with a message that
  says so. **This can break a script or a workflow** that sets
  `CONTEXER_ENGINE=classic`: remove the variable. `contexer bench --suite
  repair` has no `--engine` any more and reports one row.
- **The interactive shell.** `contexer` with no command now prints the help.
  The shell was an earlier, separate chat agent
  that no command used; Contexer drives Claude Code, Codex and OpenCode
  instead. Removed with it: `runtime/`, `tools/`, `safety/`, `state/`,
  `context/`, `mcp/`, `project/`, the shell's settings
  (`CONTEXER_APPROVAL_POLICY`, `CONTEXER_REDACT_TOOL_OUTPUT`,
  `CONTEXER_PROTECT_TOOL_OBSERVATIONS`, `CONTEXER_MAX_TOOL_OUTPUT_CHARS`,
  `GITHUB_PERSONAL_ACCESS_TOKEN`, `GITHUB_TOOLSETS`, `GITHUB_READ_ONLY`,
  `LOG_LEVEL`, `VERBOSE`, `OPENCODE_TIMEOUT`), and the streaming and
  tool-calling code in the model providers, which only the shell used.

### Fixed

- **Security: Next.js 16.4.6** in the website and in the `guestbook-next` benchmark fixture. The website
  was on 16.3.5, inside the range of a critical advisory and several others; its production
  dependencies now audit clean. The fixture was on 16.4.2 (GHSA-mfr8-8qww-v76h, GHSA-vc7v-qv4w-wrv8).
  Dependabot now watches npm in the website and both JavaScript fixtures; before, nothing did.
- The Tester sees the email or user name of the test account again. Every
  value the sign-in typed was masked, which turned "Welcome,
  demo@example.com" into dots and hid a page that greets the member by email
  instead of by name. Only passwords, tokens and one-time codes are masked.
- A bug must say which words of the intent it breaks (`violates`), and code
  checks that the quote is in the intent; the one exception is a failed
  `no_errors`. This closes the gap that let "I would have built it
  differently" through as a bug.
- `expect` accepts `count` with `equals`, which is how models write it.
- A console line about a request the server refused (HTTP 400 on empty
  input) is no longer a crash. On the guestbook fixture it was reported as a
  bug on the correct app; only an uncaught exception counts.
- The tester benchmark survives an agent that fails on one variant; that run
  is reported and not scored.
- An app started by Contexer no longer inherits the markers of an agent
  session (`AI_AGENT`, `CLAUDECODE`, `CLAUDE_CODE_*`). Started from a coding
  agent's terminal, Next.js stopped `next dev` to show an upgrade notice and
  the app "did not start".

### Changed

- Docs: product research is in `docs/product/`, and the LangGraph study sits
  with the multi-agent plans as `docs/multi-agent/langgraph-port.md`. The raw
  research notes are gone; the market research report keeps their findings.
- Docs: `docs/roadmap.md` and the product plan no longer describe the removed
  interactive shell or `workflow/loop.py` as existing.

## 0.4.0 — 2026-10-28

From a goal or a GitHub issue to a pull request that carries its proof, a
terminal and a website that show only what is real, and the problems the
first live runs exposed, fixed.

### Packaging

- **Packaged for PyPI as `contexer-agent`** (`uv tool install contexer-agent`,
  `pipx install contexer-agent` or `pip install contexer-agent`); the command
  is still `contexer`. `contexer` on PyPI is a different project. The package
  is published when the `v0.4.0` tag is pushed; until then, install from
  GitHub.
- An MIT `LICENSE`, shipped in the wheel with the third-party notices, and a
  PyPI page (`PYPI.md`).
- `release.yml` builds and checks the package on every push and publishes it
  on a version tag through PyPI trusted publishing.
- `docs/architecture.md`: every module, data format, algorithm, constant and
  security measure in one technical reference.
- The guide covers Windows install failures: a `pip` launcher left by an
  uninstalled Python, and `contexer` "not recognized".

### Live run (OpenCode + `nvidia/nemotron-3-ultra-550b-a55b:free`, 2026-10-27)

- **The todo app's counting bug, with `--pr`:** the agent read four files and
  fixed the count in `app.js` in 81 s; Contexer proved 7/7 checks, committed
  only `app.js` to `contexer/todo-basics` and pushed it, in 91 s. The remote
  was local, so no pull request was opened on GitHub yet.

### Added

- **`contexer run --pr`** ends in a pull request: a branch
  `contexer/<contract>`, one commit with only the files the run changed and
  the approved contract, and a description that lists every check with its
  verdict, the regression replay, the attempts and the cost. Proven runs are
  ready for review; unfinished ones open as drafts that say what still
  fails. The checkout is checked before anything is spent.
- **`contexer run --issue N`** takes the goal from a GitHub issue; the pull
  request closes it.
- **Issues to pull requests on GitHub.** `contexer init --issues` adds a
  workflow: label an issue `contexer` and the checks are posted on it; a reply
  of `/contexer approve` from someone with write access builds, proves and
  opens the pull request, while one comment follows the run live. Also
  `contexer issue draft|build|event`, and the `contexer-agent/contexer-agent/issue`
  action.
- **`contexer restore RUN --attempt N | --stopped | --undo`** brings back any
  snapshot a run took.
- `--agent scripted --model turns.json` replays file edits, to try a setup
  end to end without a model.
- `contexer setup` checks that Chromium starts and offers to install it, so
  a first run does not fail at its first check.
- **Docs:** `docs/try-it.md` walks a user through install, setup, the demo and
  a first run on their own app, saying what each step should show, and a
  developer through the tests, the benchmark and the scripted agent.
- **Website:** `website/`, rewritten to show real output only (the old page
  promised installers that do not exist and called working agents
  "upcoming").

### Changed

- **One terminal design for every command.** No boxes, so output reads the
  same in a terminal, a CI log and an issue. Colour only means something:
  green proven, red refuted, yellow needs a person. Summaries are aligned
  key–value blocks with short paths. While the agent works, or the checks
  run, a live line shows the elapsed time and the tool calls so far.
  `contexer --help` groups commands by task and starts new users at
  `contexer setup`.

### Fixed

- **Ctrl+C** stops the coding agent at once. Before, Claude Code and Codex kept
  editing files after Contexer exited on Linux and macOS, and an OpenCode
  server kept working on the session. A stopped run puts back the best attempt
  or the project as it was, keeps the unfinished work, and exits 130.
- **OpenRouter's free limit.** `contexer run` reads how many free requests are
  left before it starts, stops when none are, and asks when fewer than 25
  are. When a limit stops a run anyway, the result says so and names the
  command that continues.
- `contexer run` in a home folder or a drive root is refused instead of
  snapshotting everything in it.
- A folder without an `index.html` (a bare `main.py`, say) is no longer taken
  for a static site; `contexer init` asks for its start command instead.
- `contexer init` printed "set .start there", dropping `[app]`.
- Long goals no longer cut a commit subject mid-word.
- With `--dir` pointing at another project, keys saved by `contexer setup`
  beat that project's `.env`; the project's `.env` now wins, and an exported
  variable still wins over both.
- The website's `src/lib/site.ts` was hidden by the root `.gitignore`, so a
  fresh clone of the website did not build.

### Security

- Coding agents get no GitHub token in their environment, and the issue
  workflow checks out without stored credentials: issue text reaches the
  agent's prompt, and only Contexer pushes.
- Only the workflow's own comment counts as the drafted checklist; a comment
  that imitates it is ignored.

## 0.3.0 — 2026-10-26

Bring your own key, any of 14 providers, and the first live end-to-end runs:
a free model built features through OpenCode, and Contexer proved them,
including one that needed a repair round.

### Live runs (OpenCode + `nvidia/nemotron-3-ultra-550b-a55b:free`)

- **Signed-in members app, "delete a project":** built in 101 s, then 5/5 new
  checks and 6/6 existing ones passed with no repair.
- **React + Vite, "edit an expense":** the agent hung on its own
  `npm run dev &` until the 15-minute turn limit. Contexer proved its change
  anyway: 9/9, including the 6 existing checks.
- **Clean `pip install` from GitHub, then `contexer setup`, then `contexer run`:**
  2 of 8 checks failed on the first attempt. Contexer sent the evidence back,
  the agent repaired it, and the result was 8/8 in 111 s.

### Added

- **Bring your own key.** `contexer setup` picks a provider, takes your key
  without echoing it, lets you choose a drafting model from the provider's
  own list, and tests that model with one real request before saving
  anything. Supported: OpenRouter (free models included), Anthropic, OpenAI,
  Google Gemini, Groq, DeepSeek, Mistral, Together AI, xAI, Fireworks,
  Cerebras, NVIDIA, a local Ollama, and any OpenAI-compatible endpoint.
  Settings and keys live in `~/.contexer/`, never in a project, and the coding
  agent inherits the key: Claude Code for Anthropic, Codex for OpenAI,
  OpenCode for the rest. `contexer setup --show` prints them with keys masked.
- **`contexer models`** lists a provider's models with context size, free
  models and tool support, plus `--free` and `--search` filters.
  `--providers` lists every provider and the keys you already have.
- Every draft names the model that wrote it, and warns when a router or
  fallback answered instead of the model that was asked for.

- **Codex.** `contexer run --agent codex` (or `[agent] name = "codex"`) drives
  `codex exec --json` in the `workspace-write` sandbox, resumes the same
  thread for repair turns, and reports progress and edited files. Codex
  reports no cost, so `--budget` does not apply to it.
- **`[app] reset`**, a command run before every check that puts server-side
  data back, because checks share the app's database. A failing reset blocks
  its check instead of refuting it. The drafting guide also asks for unique
  names for created items.
- **Benchmark:** `guestbook-next`, a Next.js 16 app whose entries live on the
  server, started through `npm ci` and `next dev`.
- **Free end-to-end runs.** With only `OPENROUTER_API_KEY`,
  `contexer run "GOAL" --agent opencode` uses
  `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`. The first live run
  (2026-10-26) built a feature in a signed-in app that passed all 5 new
  checks and the 6 existing ones. Tested with OpenCode 1.4.3 and 1.19.4.
- **OpenCode progress.** Each tool call (`read app.js`, `edit app.js`,
  `bash npm test`) is shown while the turn runs, instead of only "working".

### Changed

- **Drafting default.** With an OpenRouter key, drafts now come from
  `nvidia/nemotron-3-ultra-550b-a55b:free` instead of `openrouter/free`. That
  model caught 33/40 seeded bugs with 0/164 false failures across 7 apps,
  where the router varied between 25% and 83% per run. It falls back to the
  router when unavailable. `OPENROUTER_MODEL` still overrides it.
- For apps started with their dev server, the first load waits up to 60 s and
  checks wait 2.5× longer, because pages and API routes compile on first use.
- The coding agent is told not to install browsers or run its own end-to-end
  tests; Contexer runs the checks.

### Fixed

- On Windows, a configured command with a quoted path (for example
  `"C:\Program Files\nodejs\node.exe" app.js`) failed with "is not
  recognized", because `cmd.exe` cannot read `\"`-escaped quotes.
- `--agent opencode` without `--model` used OpenCode's own free model,
  which refuses headless use.
- The project's `.env` is loaded before drafting and before the coding agent
  starts, so a model key kept there reaches both, also with `--dir`.
- On Windows, a launcher that starts its program at once (npm's
  `opencode.cmd`) escaped the kill-on-close job, so `opencode serve` kept
  running after Contexer stopped. Processes now start suspended until they
  are inside the job.
- A timed-out OpenCode turn is aborted, so the agent cannot keep editing
  files while Contexer checks them.
- A repair turn no longer re-lists the previous turn's OpenCode tool calls.

### Performance

- The GitHub Action caches Chromium and skips `apt` when the browser already
  starts (it does on GitHub's Ubuntu images). The gate went from about 10
  minutes to 37 s on this repository.

## 0.2.0 — 2026-10-25

Real projects: apps behind a login, React and Vite through their own dev
server, a choice of drafting model, and a setup check.

### Added

- **Apps behind a login.** `[auth]` in `contexer.toml` describes the sign-in
  flow in the check DSL. Contexer signs in once per run and starts every check
  signed in; `"login": false` runs a check as a signed-out visitor. `${NAME}`
  values come from the environment or the project's `.env`.
- **Draft preview.** `contract draft` and `run "GOAL"` try the drafted checks
  on the app as it is and show, before approval, which already pass, which
  fail (expected vs actual) and which cannot run yet.
- **Drafting model choice.** Anthropic, OpenAI or OpenRouter, chosen by
  `[compiler]` in `contexer.toml`, `CONTEXER_LLM_PROVIDER`, or the first key
  set.
- **`contexer doctor`.** Checks Python, Chromium, git, Node, the drafting
  model, coding agents, the project's start command, its contracts and its
  sign-in secrets, and prints the fix for each problem.
- **Benchmark:** a signed-in `members` app and a React 19 + Vite 8
  `budget-react` app started through `npm ci` and its dev server. 35/35
  seeded bugs caught across six apps, 0/248 false-failing checks.

### Changed

- Dependencies install from the lockfile exactly (`npm ci`,
  `pnpm install --frozen-lockfile`), so a gate run never rewrites it, and are
  reinstalled when an agent changes `package.json` or a lockfile.
- A missing Chromium is reported as the install command instead of "app
  unreachable".
- The benchmark starts every fixture the way `contexer verify` starts a
  project. A clean run whose app does not start now counts as a false
  failure, and a bug that stops the app counts as flagged, not missed.

### Security

- Password fields and typed `${NAME}` values are masked in `result.json`,
  `report.html` and the repair prompts sent to the coding agent's model.
  Playwright's ARIA snapshot used to include them.
- Signed-in checks keep no Playwright trace unless `--trace on` is passed,
  because a trace records the session cookie and CI uploads traces.

### Fixed

- When an agent's change broke the app without stopping it (for example the
  sign-in flow), the repair prompt said nothing about why no check ran.
- A failed dev-server restart after a revert aborted the whole run.

## 0.1.0 — 2026-10-16

The acceptance gate: contracts compiled from a goal and approved by a person
(sha256), proven in Chromium, a bounded repair loop over Claude Code or
OpenCode with snapshots, keep-best and a tamper guard, regression replay, a
`contexer/acceptance` commit status and a reusable GitHub Action, the
self-contained HTML report, and the seeded-bug benchmark.
