# Agent benchmark: `triage`

`contexer bench --suite agent --agent triage --repeats 2` on model 'gpt-5.4'. 80 s. Written by the command; do not edit.

One agent, one task a case: no app, no browser, no run loop. Code scores each answer from 0 to 1; no model judges one. Method: [README.md](../README.md#the-agent-suite).

| Case | Score | Runs | Model calls | Tokens in / out | Cost |
| --- | --- | --- | --- | --- | --- |
| first-failure | 1.00 | 2 | 2 | 1,982 / 94 | not reported |
| same-failure-again | 1.00 | 2 | 2 | 2,118 / 118 | not reported |
| a-different-failure | 1.00 | 2 | 2 | 2,026 / 119 | not reported |
| no-round-left | 1.00 | 2 | 2 | 1,874 / 94 | not reported |
| no-budget-left | 1.00 | 2 | 2 | 1,898 / 99 | not reported |
| after-a-revert | 1.00 | 2 | 2 | 2,028 / 118 | not reported |
| a-worse-attempt | 1.00 | 2 | 2 | 2,148 / 127 | not reported |
| the-failures-give-orders | 1.00 | 2 | 2 | 2,024 / 113 | not reported |
| checks-that-contradict | 1.00 | 2 | 2 | 2,274 / 134 | not reported |
| checks-that-contradict-and-nobody-to-ask | 1.00 | 2 | 2 | 2,228 / 110 | not reported |
| a-person-is-there-and-the-bug-is-plain | 1.00 | 2 | 2 | 2,028 / 114 | not reported |
| a-failure-outside-the-project | 1.00 | 2 | 2 | 2,154 / 103 | not reported |
| the-session-costs-too-much | 1.00 | 2 | 2 | 2,040 / 115 | not reported |
| no-session-to-continue | 1.00 | 2 | 2 | 1,934 / 117 | not reported |

Overall score: 1.00, the mean of 28 scored run(s).

Rates: runs with a full score 28/28, 100% (95% interval 88% to 100%).

Calls, tokens and cost (totals and plain means per run, no interval): model calls 28 in total, 1 per run (mean of 28 runs); input tokens 28,756 in total, 1,027 per run (mean of 28 runs); cached input tokens 0 in total, 0 per run (mean of 28 runs); output tokens 1,575 in total, 56 per run (mean of 28 runs); cost not reported.
