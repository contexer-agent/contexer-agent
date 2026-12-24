# appserver/

Gets the target app running for a verification, and puts its data back. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `app.py` | `open_app`, `RunningApp`: an explicit URL, a static site, or a dev server Contexer starts |
| `detect.py` | `plan_start`, `StartPlan`: how to start the project (`[app].start`, then `package.json`), `node_install`, `free_port` |
| `workspaces.py` | `lists_folder`: whether a pnpm, npm, yarn or bun workspace above a folder lists it |
| `devserver.py` | `DevServer`: starts it, waits until ready, masks its log, stops its tree |
| `listener.py` | `listener_in_tree`: whether a process the dev server started owns a port |
| `services.py` | `[[app.services]]`: `running_services` starts the other processes an app needs before it, waits, masks their logs, stops them |
| `reset.py` | `[app] reset` and `[app.data]`: `run_reset`, `starting_data` put server data back before a check |
| `winjob.py` | `KillOnCloseJob`: a Windows job object that ends the whole dev server tree |

## Inputs

- `config/project.py` for `[app]` and `[auth]`; `workflow/` serves a static site and inspects the project.
- `procutil.py` for process trees. `reset.py` imports `left_out` and `ignored_by_git` from `checkpoint/shadow.py`:
  a file the reset command names that holds secrets or that git ignores is named as left out, never shown.

## Outputs

- `gate/session.py`, `graph/`, `cli/` and `integrations/` call `open_app` and `run_reset`.
- `RunningApp` gives the base URL and the last log lines when a check fails.

## Rules

- Ports are pinned and Vite gets `--strictPort`: a server that moves to another port makes every check fail
  for the wrong reason.
- Ready means a 2xx, 3xx or 400-403 answer on `127.0.0.1` or `localhost`. An address named in the log stands in
  for the port only if it can be the app's, and the operating system says who listens there.
- What the app prints is masked line by line as it is recorded (`devserver.py`, with the masker from `crew/`).
- The whole tree is stopped, not the first process.
- A service is started before the app and stopped after it on every way out. One that is not ready is an error
  that names it (`ServiceStartError`), never an app started without it. Its folder is inside the project.
- A restart in a run is `RunningApp.restart`: stop the app, install when due beside the services (its scripts may need
  one), then services and app again: they all ran old code (#341). A failed install is tried again with all stopped.
- A service that outlives its command (a container) is kept at a restart and said to be; the app is not. Nothing is
  ended by its port, and a port held at the first start is refused.
- An error that is `quick` (a process ended, a port was held) may be tried again; a wait that ran out is not.
- A wait calls `procutil.leave_if_stopping`: Ctrl+C reaches a run only through it while the wait holds the loop.
- A reset must leave the `[auth]` account in place.

## Tests

`tests/test_devserver.py`, `tests/test_devserver_address.py`, `tests/test_reset.py`, `tests/test_named_data.py`,
`tests/test_posix_orphans.py`, `tests/test_app_services.py`, `tests/test_stale_server.py`,
`tests/test_outlived_service.py`. Reference: `docs/architecture.md`.
