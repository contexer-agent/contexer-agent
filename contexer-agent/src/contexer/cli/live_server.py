"""What a command says and asks when the app it is about to start would use a server outside this computer (#406).

``appserver/liveserver.py`` finds it. The checks add, change and delete data for real, so a person at the terminal says
whether that server is meant; with ``--yes``, ``--json`` or nobody there it is a warning, and it stands in the report.
"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console

from contexer.appserver.liveserver import LiveServer, live_servers, said_in_a_report
from contexer.cli import term
from contexer.cli.term import escape
from contexer.config.project import ProjectConfigError, load_project_config, load_project_env


def remedy(servers: list[LiveServer]) -> str:
    """What to do about ``servers``, in one sentence without its end."""
    names = " and ".join(dict.fromkeys(server.names[0] for server in servers if server.names))
    ways = [f"set {names} to a server on this computer"] if names else []
    if fixed := ", ".join(dict.fromkeys(server.host for server in servers if not server.names)):
        ways.append(f"let the code read {fixed} from a variable")
    hosts = ", ".join(f'"{host}"' for host in dict.fromkeys(server.host for server in servers))
    return f"{' and '.join(ways)}, or write allow_hosts = [{hosts}] under [app] in contexer.toml if it is meant"


def settle_live_servers(console: Console, project: Path, url: str | None, *, ask: bool) -> list[str]:
    """Say which server outside this computer the app would use, and ask when ``ask``. What the report has to say of it.

    Ends the command with exit code 2 when the person does not go on. An app at ``url`` was started by the person: which
    variables it has is not known, so nothing is asked.
    """
    try:
        settings = load_project_config(project).app
    except ProjectConfigError:
        return []  # whoever starts the app says it
    load_project_env(project)
    found = live_servers(project, settings)
    if not found:
        return []
    out = Console(stderr=True) if console.quiet else console  # as an error is said: stdout stays one JSON object per line
    for server in found:
        term.note(out, "warn", escape(server.line()) + ("." if url is None else ", if the app was started like that."))
    if url is not None:
        return [f"{line[:-1]}, if it was started like that." for line in said_in_a_report(found)]
    out.print(f"  The checks add, change and delete data there for real. To avoid it, {escape(remedy(found))}.", highlight=False)
    if ask and not typer.confirm("Go on with that server?", default=False):
        raise typer.Exit(code=2)
    return said_in_a_report(found)
