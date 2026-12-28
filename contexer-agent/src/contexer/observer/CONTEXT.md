# observer/

Watches a page in headless Chromium and reports what it showed. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `playwright.py` | `PlaywrightObserver`, `record_console_error`, and the page snapshot used as evidence (it lists test ids and `data-*` attribute names) |
| `network.py` | Which requests count against `no_errors`: the app's own server failing (`watch_requests`). The app's own 429s, noted apart (`watch_rate_limits`). What it did not answer in time and what it was sent (`RequestLog`). What a page sent and has no answer to yet (`Unanswered`), and whether the step that sends a sign-in has its answer (`AnswerTo`). `page_address`, `without_tokens`: an address without what it can carry |
| `models.py` | `BrowserObservation`: what one visit saw, and where the browser ended (`landed_url`) |
| `browser.py` | `browser_problem`, `did_not_start`, `chromium_status`: tells a missing Chromium, one that does not start and missing libraries apart, so the fix is shown |

## Inputs

- A running app's address and a Playwright browser.
- `network.py` defines `NetworkErrors`; `config/project.py` imports it for the `[checks]` settings (allowed upward).

## Outputs

- `verification/runner.py` and `verification/verifier.py` use the observer and `watch_requests`.
- `gate/session.py` and `cli/` read `BrowserObservation` and call `browser_problem`.

## Rules

- A 4xx or 5xx response that Chromium logs is not a console error. The app's own server failing counts
  against `no_errors`; a third-party failure or a 401 the page handles does not.
- A 429 from the app's own server is the app limiting the replay: noted under every mode, path only, at most 5.
- What `RequestLog` notes is evidence and fails no check: no query, no body, at most 5 of each kind. A request
  that hangs while others are answered is said apart (`unanswered`): it may be a long poll.
- A Chromium that is missing or does not start is reported as that (`no_browser`), never as "application unreachable".
- The page snapshot has password field values masked before it is kept.
- The observer reads the page and changes nothing in it.

## Tests

`tests/test_playwright_observer.py`, `tests/test_observe_after_loading.py`, `tests/test_network_errors.py`, `tests/test_rate_limited_checks.py`, `tests/test_two_failures.py`,
`tests/test_verifier.py`, `tests/test_sign_in_refused_late.py`,
`tests/test_doctor.py`, `tests/test_first_run.py`. Reference: `docs/architecture.md` (Observation).
