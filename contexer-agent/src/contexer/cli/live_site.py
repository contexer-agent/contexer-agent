"""One rule for ``--url``: steps nobody has approved are not run on a live site unless a person says so (#330).

``test``, ``verify GOAL``, ``contract draft`` and ``run GOAL`` with no crew model click and submit what a model
wrote, before anyone has read it; ``run --yes`` approves checks nobody read; ``verify`` and ``replay`` can be given a
contract that is a draft or was changed after its approval. On an address that is not this machine or a private
network they stop, unless ``--allow-remote`` is given. Replaying approved checks on such an address is a normal use:
it is said, not refused.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Sequence
from urllib.parse import SplitResult, urlsplit

import typer
from rich.console import Console

from contexer.addresses import without_credentials
from contexer.cli import term
from contexer.cli.term import escape
from contexer.contract import Contract

_LOCAL_SUFFIXES = (".localhost", ".test", ".local", ".internal", ".lan")
_CARRIER_NETWORK = ipaddress.ip_network("100.64.0.0/10")  # shared address space (RFC 6598): Tailscale and the like
_NUMBER = re.compile(r"\d+|0x[0-9a-f]*", re.ASCII)
_ONE_NAME = re.compile(r"[a-z0-9_-]+", re.ASCII)  # nothing a browser would read as a dot: `%2e`, an ideographic full stop

AllowRemoteOption = typer.Option(
    False,
    "--allow-remote",
    help="Run checks nobody has approved as they are now on a --url that is not on this machine or a private network.",
)


def _parts(url: str) -> SplitResult | None:
    """The address as it is opened: spaces around it are dropped first. None when it is no web address with a host.

    Without its user name and password: a ``/`` typed as it is in one would make the user name the host here.
    """
    try:
        parts = urlsplit(without_credentials(url.strip()))
        return parts if parts.scheme in ("http", "https") and parts.hostname else None
    except ValueError:  # `http://[bad`
        return None


def is_local_target(url: str) -> bool:
    """Whether ``url`` is on this machine or a private network: somewhere a Tester may click freely.

    By name or number alone, nothing is looked up. A name of one word is local (a Compose service, a machine on the
    network). What a browser reads as another host than Python does is never local.
    """
    parts = _parts(url)
    if parts is None or "\\" in url:
        return False
    written = (parts.hostname or "").lower()
    host = written.removesuffix(".")
    if host == "localhost" or host.endswith(_LOCAL_SUFFIXES):
        return True
    address = _address(host)
    if address is not None:
        return address.is_loopback or address.is_private or address.is_link_local or address in _CARRIER_NETWORK
    return _ONE_NAME.fullmatch(written) is not None and not _NUMBER.fullmatch(written)


def _address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The IP address ``host`` is to a browser, which reads ``127.1``, ``0x7f.1`` and ``2130706433`` as one too."""
    try:
        if ":" in host:
            six = ipaddress.IPv6Address(host)
            return six.ipv4_mapped or six
        parts = host.split(".")
        if len(parts) <= 4 and all(_NUMBER.fullmatch(part) for part in parts):
            return ipaddress.IPv4Address(socket.inet_aton(host))
    except (ValueError, OSError):
        pass
    return None


def _live_host(url: str | None) -> str | None:
    """The host of ``url`` when it is a live site; None for a local one and for what is no address (said where it is opened)."""
    if not url or is_local_target(url):
        return None
    parts = _parts(url)
    return parts.hostname if parts is not None else None


def _two_hosts(url: str | None) -> tuple[str, str] | None:
    """The refusal of an address with a backslash, whatever was allowed: which site it opens cannot be said."""
    if not url or "\\" not in url:
        return None
    return (
        "the address of --url has a backslash in it. A browser reads that as a slash, so it can open another site than the one "
        "the address seems to name",
        "write the address without the backslash, such as http://localhost:3000.",
    )


def refusal(url: str | None, allow_remote: bool) -> tuple[str, str] | None:
    """Why unapproved steps are not run on ``url`` and what to do, or None when they may be.

    The host is named, never the whole address: it can hold a password.
    """
    host = None if allow_remote else _live_host(url)
    if host is None or _two_hosts(url):
        return _two_hosts(url)
    return (
        f"{host} is not on this machine or a private network, and checks nobody has approved yet would click, type and "
        "submit there for real",
        "point --url at a local or staging copy on a private address, or add --allow-remote if this is a site you may test freely.",
    )


def unread_refusal(url: str | None, allow_remote: bool) -> tuple[str, str] | None:
    """As ``refusal``, for a run that ``--yes`` lets approve its checks: nobody reads them before they act on ``url``."""
    refused = refusal(url, allow_remote)
    if refused is None or _two_hosts(url):
        return refused
    return (
        f"--yes approves checks nobody has read, and {_live_host(url)} is not on this machine or a private network: they would "
        "click, type and submit there for real",
        "run without --yes to read and approve them yourself, point --url at a local or staging copy on a private address, or "
        "add --allow-remote if this is a site you may test freely.",
    )


def unapproved_refusal(url: str | None, allow_remote: bool, contracts: Sequence[Contract]) -> str | None:
    """Why ``contracts`` are not replayed on ``url``: one of them is not approved as it is now. None when they may be."""
    if two := _two_hosts(url):
        return f"Not started: {two[0]}. Next: {two[1]}"
    host = None if allow_remote else _live_host(url)
    waiting = [c for c in contracts if c.status != "approved"]
    if host is None or not waiting:
        return None
    named = ", ".join(f"{c.id} ({c.status})" for c in waiting)
    return (
        f"Not started: {host} is not on this machine or a private network, and not every contract is approved as it is now: "
        f"{named}. Its steps would click, type and submit there for real. Next: read it, "
        f"approve it with `contexer contract approve {waiting[0].id}` and commit the file. Or, at a terminal and on a site you "
        "may test freely, add --allow-remote."
    )


def refuse_unapproved_steps(console: Console, url: str | None, allow_remote: bool) -> None:
    """End the command with exit code 2 when ``refusal`` has a reason. Called before a model or a page is."""
    refused = refusal(url, allow_remote)
    if refused:
        term.error(console, "Not started", *refused, 2)
        raise typer.Exit(code=2)


def refuse_two_hosts(console: Console, url: str | None) -> None:
    """End the command with exit code 2 for an address with a backslash, for the command that words its own refusal."""
    if refused := _two_hosts(url):
        term.error(console, "Not started", *refused, 2)
        raise typer.Exit(code=2)


def say_real(console: Console, url: str | None) -> None:
    """Once, before a replay on a live site: the checks act on it."""
    host = _live_host(url)
    if host is not None:
        term.note(console, "warn", f"The checks click, type and submit on {escape(host)} for real.")
