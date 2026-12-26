"""An address without the user name and password in it (``https://name:password@host``).

A site behind HTTP Basic sign-in is given to Contexer that way (``--url``), and only what opens a page or
sends a request needs the address as it is. Whatever is printed, kept in a run folder, put in a prompt or
sent takes it from here: :func:`without_credentials` for one address, :func:`without_credentials_in` for a text
that may quote some, such as a browser's error or a page. ``llm/base.py: sanitize_sensitive_text`` calls the
second, so every text the ``Masker`` and ``clean_error`` pass is covered.

It lives here, at the bottom of the package, because every group shows addresses. It imports nothing of it.
"""

from __future__ import annotations

import base64
import ipaddress
import re
import socket
from typing import Annotated
from urllib.parse import unquote, urlsplit

from pydantic import AfterValidator

# What stands before the user name: a scheme and two slashes (a browser takes a backslash for one), or a web scheme
# with fewer, which a browser opens all the same.
_HEAD = re.compile(r"\s*(?:(?:[a-z][a-z0-9+.-]*:)?[/\\]{2,}|(?:https?|wss?|ftps?):[/\\]?)", re.IGNORECASE)
# A host, and a port when there is one. Anything else in its place is the start of a user name and password.
_HOST = re.compile(r"(?:\[[0-9a-f:.]+(?:%[\w.~%-]+)?\]|[^\s:@\[\]\\]+)(?::\d*)?", re.IGNORECASE)
# In a text: up to the last `@` before the host ends. Only web addresses: the user of `ssh://git@host` is no secret.
_IN_TEXT = re.compile(r"""((?:https?|wss?):(?:\\?/){2})[^\s/?#"<>`]*@""", re.IGNORECASE)
# A database's or a queue's (`postgresql://app:password@host`): only the password is a secret, and it is replaced and not
# dropped, so that whoever reads a change still sees that there is one in it. A place for one (`${DB_PASSWORD}`) is none.
_PASSWORD_IN_TEXT = re.compile(
    r"""(:(?:\\?/){2})([^\s/?#"<>`:]*):(?!\$?\{[\w.()]*\}@|\$[A-Z_][A-Z0-9_]*@|%s@|%\(\w+\)s@)([^\s/?#"<>`]+)@"""
)
_DATABASE = re.compile(r"""(?<![a-z0-9+.-])(?!https?:|wss?:)[a-z][a-z0-9+.-]*://[^\s"'<>`]+""", re.IGNORECASE)
_ON_THIS_MACHINE = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?", re.IGNORECASE)
_LONGEST_USER_AS_PASSWORD = 16
# The same inside another address (`/login?next=https%3A%2F%2Fname%3Apassword%40host`), encoded once or more often.
_ENCODED_IN_TEXT = re.compile(
    r"""((?:https?|wss?)(?::|%(?:25)*3a)%(?P<deep>(?:25)*)2f%(?P=deep)2f)"""
    r"""(?:(?!%(?P=deep)(?:2f|3f|23|26))[^\s/?#&"<>`])*(?:@|%(?P=deep)40)""",
    re.IGNORECASE,
)

_SHORTEST_SECRET = 6

_LOCAL_SUFFIXES = (".localhost", ".test", ".local", ".internal", ".lan")
_CARRIER_NETWORK = ipaddress.ip_network("100.64.0.0/10")  # shared address space (RFC 6598): Tailscale and the like
_NUMBER = re.compile(r"\d+|0x[0-9a-f]*", re.ASCII)
_ONE_NAME = re.compile(r"[a-z0-9_-]+", re.ASCII)  # nothing a browser would read as a dot: `%2e`, an ideographic full stop
# A host that is written to be replaced, or that no address leads to (RFC 2606): `your-project.supabase.co`, `api.example.com`.
_STANDS_FOR_ONE = re.compile(r"(?:^|\.)example\.(?:com|net|org)$|\.(?:example|invalid)$|(?:^|[.-])your(?:[.-]|[a-z]*(?:domain|project|app|api|server))|^(?:placeholder|dummy|change-?me|x{3,})\.")


def without_credentials(address: str) -> str:
    """``address`` without its user name and password; the same text when it has none.

    It never raises, because what is refused as no address is shown too. A ``/``, ``?`` or ``#`` typed as it is in a
    password ends the host for every parser: what is left before it is then no host and port, and all up to the
    last ``@`` goes. The limit: a password that begins with digits and then has one (``name:12/3@host``) reads as
    a port and a path, to this code and to a browser.
    """
    found = _HEAD.match(address)
    head = found.group() if found else ""
    rest = address[len(head) :]
    if not head and rest[:1] in ("/", "?", "#", "."):  # a path of the app
        return address
    while "@" in rest:
        authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
        if "@" in authority:
            rest = rest[authority.rindex("@") + 1 :]
        elif _HOST.fullmatch(authority):
            break
        else:
            rest = rest[rest.rindex("@") + 1 :]
    return head + rest


def is_local_host(written: str) -> bool:
    """Whether a host is on this machine or a private network, by its name or number alone: nothing is looked up.

    A name of one word is local (a Compose service, a machine on the network).
    """
    written = written.lower()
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


def remote_host(address: str) -> str | None:
    """The host of ``address`` when it is a server outside this computer and its network, whatever the scheme.

    None for a local one, for a text that is no address, and for a host that only stands for one (``api.example.com``,
    ``https://${HOST}``). A database's address can name several: the first that is outside.
    """
    _, slashes, rest = without_credentials(address.strip()).partition("://")
    if not slashes:
        return None
    for host in re.split(r"[/?#]", rest, maxsplit=1)[0].split(","):
        host = (host[1:].partition("]")[0] if host.startswith("[") else host.partition(":")[0]).lower()
        # Not the `...` of a comment, nor `${HOST}`, nor any other text in brackets.
        is_one = re.fullmatch(r"(?:[\w-]+\.)+[\w-]+\.?", host) or (":" in host and _address(host) is not None)
        if is_one and not is_local_host(host) and not _STANDS_FOR_ONE.search(host):
            return host.removesuffix(".")
    return None


def has_credentials(address: str) -> bool:
    """Whether ``address`` has a user name or a password in it."""
    return without_credentials(address) != address


def with_credentials_of(address: str, given: str) -> str:
    """``address`` with the user name and password of ``given``, to open another page of the same site.

    A browser says where it is without them, and a page asked for so is refused. The caller has seen that both
    addresses are one site: they are sent to no other.
    """
    user, at, _ = urlsplit(given).netloc.rpartition("@")
    parts = urlsplit(address)
    return parts._replace(netloc=user + at + parts.netloc.rpartition("@")[2]).geturl()


def credential_values(address: str) -> list[str]:
    """What a mask has to know of ``address``: its secret as typed and decoded, and what an ``Authorization`` header holds.

    A page or a server's log can show either without the address around it. The secret is the password, or the
    user name when there is none (``https://TOKEN@host``). One that is the user name of its password or has under
    six characters is left out: masked, ``admin`` would be gone from every sentence about an admin page.
    """
    if not has_credentials(address):
        return []
    head = _HEAD.match(address)
    rest = address[head.end() if head else 0 :]
    typed = rest[: len(rest) - len(without_credentials(rest))].removesuffix("@")
    user, _, password = typed.partition(":")
    secret, known = (password, (user, unquote(user))) if password else (user, ())
    if not secret:
        return []
    pair = base64.b64encode(f"{unquote(user)}:{unquote(password)}".encode()).decode()
    return [*(s for s in dict.fromkeys((secret, unquote(secret))) if len(s) >= _SHORTEST_SECRET and s not in known), pair]


def _with_password_masked(found: re.Match[str]) -> str:
    head, user, password = found.groups()
    if password == "password" or (password == user and len(user) <= _LONGEST_USER_AS_PASSWORD):  # as every example has it
        return found.group()
    return f"{head}{user}:[MASKED]@"


def without_credentials_in(text: str) -> str:
    """``text`` with every web address in it as :func:`without_credentials` gives it, encoded ones too.

    An address of another kind keeps its user name, and has "[MASKED]" for its password.
    """
    if "@" not in text and "40" not in text:
        return text
    return _PASSWORD_IN_TEXT.sub(_with_password_masked, _ENCODED_IN_TEXT.sub(r"\1", _IN_TEXT.sub(r"\1", text)))


def local_databases_in(text: str) -> list[str]:
    """The addresses in ``text``, with a password in them, of a database on this machine.

    For the goal a person typed: the coding agent has to be sent the address as it is, or the mask could be written
    into the app's configuration. Not one that names another host as well (`localhost,db.example`, `?host=db.example`).
    """
    found: list[str] = []
    for address in _DATABASE.findall(text):
        address = address.rstrip(".,;:!)")  # what ends the sentence around it
        where = re.split(r"[/?#]", address.partition("://")[2], maxsplit=1)[0]
        _, at, host = where.rpartition("@")
        if at and _ON_THIS_MACHINE.fullmatch(host) and "," not in address and "host" not in address.partition(where)[2].lower():
            found.append(address)
    return found


# A field of a result that is written to a file: an address, kept without its user name and password.
ShownAddress = Annotated[str, AfterValidator(without_credentials)]
