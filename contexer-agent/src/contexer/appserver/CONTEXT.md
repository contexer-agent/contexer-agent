# appserver/

Gets the target app running for a verification, and puts its data back. Group: Proof
(`docs/decisions/0004-where-code-lives.md`).

## Files

| File | What it holds |
| --- | --- |
| `app.py` | `open_app`, `RunningApp`: an explicit URL, a static site, or a dev server Contexer starts |
| `detect.py` | `plan_start`, `StartPlan`: how to start the project (`[app].start`, then `package.json`), `node_install`, `free_port` |
| `workspaces.py` | `lists_folder`: whether a workspace above a folder lists it |
| `devserver.py` | `DevServer`: starts it, waits until ready, masks its log, stops its tree |
| `listener.py` | `listener_in_tree`, `listens_here`: whose a port is, and if it is taken |
| `installs.py` | `made`, `unfinished`: an install that did not finish is made again |
| `services.py` | `[[app.services]]`: `services_of`, `Services`: the other processes an app needs |
| `reset.py` | `[app] reset` and `[app.data]`: `run_reset`, `starting_data` put data back before a check |
| `liveserver.py` | `live_servers`: the servers elsewhere the app would use |
| `fallbacks.py` | `in_the_code`: such addresses in its code |
| `winjob.py` | `KillOnCloseJob`: ends the whole tree on Windows |

## Inputs

- `config/project.py` for `[app]` and `[auth]`; `workflow/` serves a static site and inspects the project.
- `procutil.py` for process trees. `reset.py` imports `left_out` and `ignored_by_git` from `checkpoint/shadow.py`:
  a file the reset command names that holds secrets or that git ignores is named, never shown.

## Outputs

- `gate/session.py`, `graph/`, `cli/` and `integrations/` call `open_app` and `run_reset`.
- `RunningApp` gives the base URL and the last log lines.

## Rules

- Ports are pinned and Vite gets `--strictPort`: a server that moves makes every check fail for the wrong reason.
- Ready means a 2xx, 3xx or 400-403 answer on `127.0.0.1` or `localhost`. An address in the log stands in for the port
  only if it can be the app's, and the system says who listens there.
- What the app prints is masked as it is recorded (`devserver.py`). The whole tree is stopped, not the first process.
- A service is started before the app and stopped after it on every way out. One that is not ready is an error that
  names it (`ServiceStartError`), never an app without it. Its folder is inside the project.
- `RunningApp.start`, the first: services, install when due (its script may need one), app. A service that fails while an
  install is due is started again after it; the others stay up (#360).
- `RunningApp.restart`: stop the app, install when due beside the services, services and app again: all ran old code
  (#341). A failed install is made once more the other way round, then the app is started without it.
- A service that outlives its command (a container) is kept at a restart, and that is said. Nothing is ended by its
  port, and a port held at the first start is refused. An app whose port Contexer picked then starts on another (#504).
- An error that is `quick` (a process ended) may be tried again; a wait that ran out is not.
- A wait calls `procutil.leave_if_stopping`: Ctrl+C reaches a run only through it.
- A reset must leave the `[auth]` account in place.

## Tests

`tests/test_devserver.py`, `tests/test_devserver_address.py`, `tests/test_reset.py`, `tests/test_named_data.py`,
`tests/test_posix_orphans.py`, `tests/test_app_services.py`, `tests/test_stale_server.py`,
`tests/test_outlived_service.py`, `tests/test_first_install.py`, `tests/test_live_server*.py`. Reference: `docs/architecture.md`.
