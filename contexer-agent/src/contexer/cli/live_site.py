"""One rule for ``--url``: steps nobody has approved are not run on a live site unless a person says so (#330).

``test``, ``verify GOAL``, ``contract draft`` and ``run GOAL`` with no crew model click and submit what a model
wrote, before anyone has read it. On an address that is not this machine or a private network they stop,
unless ``--allow-remote`` is given. Replaying checks on such an address is a normal use: it is said, not refused.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

import typer
from rich.console import Console

from contexer.cli import term
from contexer.cli.term import escape

_LOCAL_SUFFIXES = (".localhost", ".test", ".local", ".internal")

AllowRemoteOption = typer.Option(
    False,
    "--allow-remote",
    help="Try checks nobody has approved yet on a --url that is not on this machine or a private network.",
)


def is_local_target(url: str) -> bool:
    """Whether ``url`` is on this machine or a private network: somewhere a Tester may click freely."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        return False
    if host == "localhost" or host.endswith(_LOCAL_SUFFIXES):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local


def _live_host(url: str | None) -> str | None:
    """The host of ``url`` when it is a live site; None for a local one and for what is no address (said where it is opened)."""
    if not url or is_local_target(url):
        return None
    parsed = urlparse(url)
    return parsed.hostname if parsed.scheme in ("http", "https") else None


def refusal(url: str | None, allow_remote: bool) -> tuple[str, str] | None:
    """Why unapproved steps are not run on ``url`` and what to do, or None when they may be.

    The host is named, never the whole address: it can hold a password.
    """
    host = None if allow_remote else _live_host(url)
    if host is None:
        return None
    return (
        f"{host} is not on this machine or a private network, and checks nobody has approved yet would click, type and "
        "submit there for real",
        "point --url at a local or staging copy on a private address, or add --allow-remote if this is a site you may test freely.",
    )


def refuse_unapproved_steps(console: Console, url: str | None, allow_remote: bool) -> None:
    """End the command with exit code 2 when ``refusal`` has a reason. Called before a model or a page is."""
    refused = refusal(url, allow_remote)
    if refused:
        term.error(console, "Not started", *refused, 2)
        raise typer.Exit(code=2)


def say_real(console: Console, url: str | None) -> None:
    """Once, before a replay on a live site: the checks act on it."""
    host = _live_host(url)
    if host is not None:
        term.note(console, "warn", f"The checks click, type and submit on {escape(host)} for real.")
