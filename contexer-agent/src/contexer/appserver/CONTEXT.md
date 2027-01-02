# appserver/

Gets the target app running for a verification, and puts its data back. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `app.py` | `open_app`, `RunningApp`: a URL, a static site, or a dev server Contexer starts |
| `detect.py` | `plan_start`, `StartPlan`: how to start it (`[app].start`, then `package.json`), `node_install`, `free_port` |
| `startline.py` | `example_start`: the `start` line to show without a plan |
| `devserver.py` | `DevServer`: starts it, waits until ready, masks its log, stops its tree |
| `listener.py` | `listener_in_tree`, `listens_here`, `ports_of`: who has which port |
| `installs.py` | `installed`, `made`, `unfinished`: is an install due, also in a workspace |
| `services.py` | `[[app.services]]`: `services_of`, `Services`: other processes an app needs |
| `reset.py` | `[app] reset` and `[app.data]`: `run_reset`, `starting_data` put data back before a check |
| `liveserver.py` | `live_servers`: the servers elsewhere the app would use |
| `fallbacks.py` | `in_the_code`: such addresses in its code |
| `winjob.py` | `KillOnCloseJob`: ends the tree on Windows |

## Inputs

- `config/project.py` for `[app]` and `[auth]`; `workflow/` serves a static site and inspects the project.
- `procutil.py` for process trees. `reset.py` uses `left_out` and `ignored_by_git` of `checkpoint/shadow.py`:
  a file the reset command names that holds secrets or that git ignores is named, never shown.

## Outputs

- `gate/session.py`, `graph/`, `cli/` and `integrations/` call `open_app` and `run_reset`.
- `RunningApp`: the base URL and last log lines.

## Rules

- Ports are pinned (Vite: `--strictPort`): a server that moves fails every check for the wrong reason.
- Ready means a 2xx, 3xx or 400-403 answer on `127.0.0.1` or `localhost`. An address in the log stands in for the port
  only if it can be the app's, and the system says who listens.
- A restart waits for the command's other ports. What the app prints is masked; its tree is stopped.
- A service starts before the app and stops after it on every way out. One that is not ready is an error that
  names it (`ServiceStartError`). Its folder is inside the project.
- `RunningApp.start`, the first: services, install when due (its script may need one), app. A service that fails while an
  install is due is started again after it; the others stay up (#360).
- `RunningApp.restart`: stop the app, decide anew what starts it (files or a server), install
  when due beside the services, services and app again: all ran old code (#341). A failed install is made once more the other way round, then the app is started without it.
- A service that outlives a stop (a container, or a process that does not end) is kept, and that is said. Nothing is ended by its
  port, and a port held at the first start is refused. One that Contexer picked is picked once more (#504).
- An error that is `quick` (a process ended) may be tried again; a wait that ran out is not.
- A wait calls `procutil.leave_if_stopping`: Ctrl+C reaches a run only through it.
- A reset must leave the `[auth]` account in place.

## Tests

`tests/test_devserver*.py`, `tests/test_started_otherwise.py`, `tests/test_reset.py`, `tests/test_named_data.py`,
`tests/test_posix_orphans.py`, `tests/test_app_services.py`, `tests/test_stale_server.py`,
`tests/test_outlived_service.py`, `tests/test_first_install.py`, `tests/test_live_server*.py`. Reference: `docs/architecture.md`.
