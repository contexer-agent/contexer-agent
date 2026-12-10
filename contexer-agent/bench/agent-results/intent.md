# Agent benchmark: `intent`

`contexer bench --suite agent --agent intent --repeats 2` on model 'gpt-5.4'. 107 s. Written by the command; do not edit.

One agent, one task a case: no app, no browser, no run loop. Code scores each answer from 0 to 1; no model judges one. Method: [README.md](../README.md#the-agent-suite).

| Case | Score | Runs | Model calls | Tokens in / out | Cost |
| --- | --- | --- | --- | --- | --- |
| bookings | 0.88 | 2 | 2 | 6,292 / 1,620 | not reported |
| members | 0.75 | 2 | 2 | 6,318 / 1,384 | not reported |
| notes | 0.50 | 2 | 2 | 6,312 / 3,264 | not reported |
| shop | 1.00 | 2 | 2 | 6,318 / 2,030 | not reported |
| signup | 1.00 | 2 | 2 | 6,256 / 1,469 | not reported |
| todo | 0.50 | 2 | 2 | 6,264 / 1,356 | not reported |

Overall score: 0.77, the mean of 12 scored run(s).

Rates: runs with a full score 4/12, 33% (95% interval 14% to 61%).

Calls, tokens and cost (totals and plain means per run, no interval): model calls 12 in total, 1 per run (mean of 12 runs); input tokens 37,760 in total, 3,147 per run (mean of 12 runs); cached input tokens 29,952 in total, 2,496 per run (mean of 12 runs); output tokens 11,123 in total, 927 per run (mean of 12 runs); cost not reported.

What code found wrong:
- `bookings`: name-required-book begins on button "Book", which the page does not have; name-required-book begins on text "9:00 AM", which the page does not have
- `members`: create-project-lists-counts begins on field labelled "Project name", which the page does not have; create-project-lists begins on field labelled "Project name", which the page does not have; project-count-updates begins on field labelled "Project name", which the page does not have; blank-project-name-ignored begins on field labelled "Project name", which the page does not have
- `notes`: save-note-title-body begins on field labelled "Note title", which the page does not have; title-required begins on field labelled "Write something…", which the page does not have; pin-note-top begins on field labelled "Note title", which the page does not have; search-by-title begins on field labelled "Note title", which the page does not have
- `todo`: add-task-increases-remaining-count begins on field labelled "What needs doing?", which the page does not have; complete-task-decreases-remaining-count begins on field labelled "What needs doing?", which the page does not have; delete-active-task-decreases-remaining-count begins on field labelled "What needs doing?", which the page does not have; delete-incomplete-task-decreases-remaining-count begins on field labelled "What needs doing?", which the page does not have
