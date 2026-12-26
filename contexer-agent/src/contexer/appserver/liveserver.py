"""Which server outside this computer the app would use, before a check works on it (#406).

A front end often reads the address of its server from a variable, and its code falls back to the hosted, public one
when that is not set (``process.env.API_URL || "https://..."``). The app's own server makes the calls, so nothing in the
browser shows it, and a run adds, changes and deletes data there with every replay. Two places say it, and both can be
read before the app is started: such a fallback in the project's own code, for a variable the app would not get
(``fallbacks.py``), and an address outside this computer in an environment file the app loads.

It decides nothing: a command says the lines and asks. Never a value, only the variable, the host and the file. Limits: a
variable that reaches its fallback through another file or an ``if`` is not seen, nor one that a Cloudflare Worker reads
from its bindings; a service named by an id and not by an address (Firebase) is not either; an address with no variable
only where ``fallbacks.py`` knows it for a server; and an address under a name that says it is no server (``DOCS_URL``),
or the app's own (``APP_URL``), is passed over.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from contexer.addresses import remote_host
from contexer.appserver.detect import SCRIPTS_THAT_START
from contexer.appserver.fallbacks import in_the_code, named_in, of_a_test, text_of
from contexer.config.envfile import before_env, env_files, file_values
from contexer.config.project import CONFIG_FILE, AppSettings, values_from_files
from contexer.llm.catalog import PROVIDERS
from contexer.procutil import child_env
from contexer.workflow.repomap import own_files

# A word of a variable's name that says the address is a page, a picture or a counter, and no server the app works on ...
_NO_SERVER = frozenset(
    "DOC DOCS DOCUMENTATION FONT FONTS CDN ASSET ASSETS IMAGE IMAGES IMG LOGO ICON AVATAR SITE WEBSITE HOMEPAGE LINK REPO REPOSITORY "
    "SOCIAL TWITTER DISCORD LINKEDIN SUPPORT TERMS PRIVACY LICENSE LEGAL STATUS BLOG CANONICAL OG REGISTRY SCHEMA SENTRY ANALYTICS "
    "POSTHOG TELEMETRY".split()
)
# ... unless another word says that it is one.
_A_SERVER = frozenset("API SERVER BACKEND UPLOAD GRAPHQL".split())
# The app's own address, for links in mails, the sitemap and CORS.
_OWN_ADDRESS = re.compile(
    r"^(?:(?:NEXT_PUBLIC|VITE|PUBLIC|REACT_APP|NUXT_PUBLIC)_)?(?:APP|FRONTEND|CLIENT|WEB)_UR[LI]$|^(?:NEXTAUTH|BETTER_AUTH)_URL$"
    r"|^NEXT_PUBLIC_(?:BASE_)?URL$|(?:^|_)(?:ORIGINS?|REDIRECT_UR[LI])$"
)
# The way out of a company's network, which every program there uses.
_WAY_OUT = re.compile(r"^(?:HTTPS?|FTP|ALL|NO)_PROXY$", re.IGNORECASE)
# Services with one address for everybody. What a call does there is decided by a key, which is not looked at.
_FOR_EVERYBODY = (
    "openai.com", "anthropic.com", "googleapis.com", "google.com", "github.com", "githubusercontent.com", "stripe.com", "resend.com",
    "sendgrid.com", "twilio.com", "sentry.io", "cloudflare.com", "jsdelivr.net", "unpkg.com", "w3.org", "schema.org", "slack.com",
    "huggingface.co", "openstreetmap.org", "mapbox.com", "openai.azure.com", "cognitiveservices.azure.com", "services.ai.azure.com",
    *(host for spec in PROVIDERS if spec.base_url and (host := remote_host(spec.base_url))),
)  # fmt: skip

# Read by a library when the code gives it nothing: `Redis.fromEnv()`, `import { kv } from "@vercel/kv"`.
_READ_BY_A_LIBRARY = frozenset(("UPSTASH_REDIS_REST_URL", "UPSTASH_VECTOR_REST_URL", "KV_REST_API_URL", "TURSO_DATABASE_URL"))
# A database that is given as a host and not as an address: DB_HOST of Laravel, PGHOST.
_HOST_OF_A_STORE = re.compile(r"(?:^|_)(?:DB|DATABASE|PG|POSTGRES(?:QL)?|MYSQL|MARIADB|MONGO(?:DB)?|REDIS)_?HOST(?:NAME)?$")

# The app is built and served as in production, so Next.js and Vite read `.env.production` and not `.env.development`.
_AS_IN_PRODUCTION = re.compile(r"(?:^|\s)(?:build|preview)(?![:\w-])|\bnext start\b|\bNODE_ENV=production\b")  # not `build:css`, `--build`
_SET_IN_A_COMMAND = re.compile(r"""(?:^|[\s"'&;])([A-Za-z_]\w*)=["']?(?!\$)([^\s"'&;]+)""")
_RUNS_SCRIPTS = re.compile(r"\b(?:npm|pnpm|yarn|bun)\b")
# Folders of a monorepo whose code runs in the apps beside it.
_SHARED = ("packages/", "libs/", "shared/")

ON_A_LIVE_SERVER = "The checks run on an app that uses a server outside this computer"

Value = tuple[str, str]  # what stands under a name, and where


@dataclass(frozen=True)
class LiveServer:
    """A server outside this computer that the app would use: which variable decides it (none: the code alone), the host,
    and where that stands."""

    names: tuple[str, ...]
    host: str
    where: str
    is_set: bool
    besides: str = ""  # what else is to be known of it

    def line(self, *, host: bool = True) -> str:
        if not self.names:
            return f"The app uses the server at {self.host}, which stands in its code ({self.where})"
        if self.is_set:
            return f"{self.names[0]} is set to a server {f'at {self.host} in' if host else 'elsewhere in'} {self.where}{self.besides}"
        verb = "is" if len(self.names) == 1 else "are"
        return f"{' and '.join(self.names)} {verb} not set, so the app uses the server at {self.host} ({self.where})"


def live_servers(project_dir: str | Path, settings: AppSettings) -> list[LiveServer]:
    """The servers outside this computer that the app would use as it is now, without those ``[app] allow_hosts`` names."""
    project = Path(project_dir).resolve()
    in_code = list(in_the_code(project))
    in_files = _in_files(project, settings)
    chosen = _chosen(project, settings, {name for found in in_code for name in found.names}.union(*in_files.values()))
    found: dict[tuple[str, ...], LiveServer] = {}

    def add(names: tuple[str, ...], address: str, where: str, is_set: bool, besides: str = "") -> None:
        host = remote_host(address)
        no_server = bool(names) and _of_the_web(address) and all(map(_says_no_server, names))
        if host is not None and not no_server and not _is_one_of(host, _FOR_EVERYBODY) and not _is_meant(host, settings.allow_hosts):
            found.setdefault((*names, host), LiveServer(names, host, where, is_set, besides))

    # A web address that a file sets and nothing of the project names is left over from before; a store is named all the
    # same, for a library may read its variable by itself. What contexer.toml sets is meant.
    outside = [
        (name, address, where)
        for values in (chosen, *in_files.values())
        for name, (value, where) in values.items()
        if (values is chosen or name not in chosen) and where != CONFIG_FILE and remote_host(address := _address(name, value))
    ]
    stores = {name for name, address, _ in outside if not _of_the_web(address) or name in _READ_BY_A_LIBRARY}
    used = stores | named_in(project, {name for name, _, _ in outside} - stores)
    for name, address, where in outside:
        if name in used:
            add((name,), address, where, True)
    if settings.reset or settings.data:  # Prisma's command line and `dotenv/config` read `.env` alone
        for name, value in _values(project / ".env").items():
            if name not in chosen and not _of_the_web(address := _address(name, value)):
                add((name,), address, ".env", True, ", which the reset may read")
    apps = _apps(project, settings.start or "")
    of_services = {name: (value, CONFIG_FILE) for service in settings.services for name, value in service.env.items()}
    for names, address, where in in_code:
        wanted = {name.upper() for name in names}

        def is_set(values: Mapping[str, Value], wanted: set[str] = wanted) -> bool:
            return any(value.strip() for name, (value, _) in values.items() if name.upper() in wanted)

        # What the file's own folder and the ones above it hold: the app next door in a monorepo has files of its own.
        above = [str(parent) for parent in PurePosixPath(where).parents]
        if any(map(is_set, (chosen, of_services, *(in_files.get(folder, {}) for folder in above)))):
            continue
        # Shared code runs in each app, so each has to set it.
        users = (apps or in_files.keys()) if where.startswith(_SHARED) and not apps & set(above) - {"."} else ()
        if not users or not all(is_set(in_files.get(folder, {})) for folder in users):
            add(names, address, where, False)
    return list(found.values())


def _of_the_web(address: str) -> bool:
    return address.lower().startswith(("http:", "https:", "ws:", "wss:"))


def _apps(project: Path, start: str) -> set[str]:
    """The folders of a monorepo that hold an app, with a script that starts one: those ``start`` names, or else all."""
    found = [PurePosixPath(path) for path in own_files(project) if path.endswith("/package.json") and not of_a_test(path)]
    apps = {str(path.parent) for path in found[:100] if _scripts(project / path).keys() & set(SCRIPTS_THAT_START)}
    said = set(re.findall(r"[\w.-]+", start))
    return {app for app in apps if PurePosixPath(app).name in said} or apps


def _says_no_server(name: str) -> bool:
    words = {word.upper() for word in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)}
    if _WAY_OUT.search(name):
        return True
    return not words & _A_SERVER and (_OWN_ADDRESS.search(name) is not None or bool(words & _NO_SERVER))


def _is_one_of(host: str, known: Sequence[str]) -> bool:
    return any(host == one or host.endswith(f".{one}") for one in known)


def _is_meant(host: str, allowed: Sequence[str]) -> bool:
    """``*.preview.acme.dev`` stands for every host below it, and any other entry for itself."""
    meant = [one.lower().rstrip(".") for one in allowed]
    return any(host.endswith(one[1:]) if one.startswith("*.") else host == one for one in meant)


def _address(name: str, value: str) -> str:
    """``value`` as an address: a store's host alone is one too."""
    return f"store://{value}" if "://" not in value and _HOST_OF_A_STORE.search(name) else value


def _in_files(project: Path, settings: AppSettings) -> dict[str, dict[str, Value]]:
    """By folder, what an app that reads the environment files there finds under each name, and in which of them."""
    in_production = _AS_IN_PRODUCTION.search("\n".join([settings.start or "", *_scripts_used(project, settings.start)])) is not None
    mode = "production" if in_production else "development"
    files = list(env_files(project, before_env(project, mode)))
    order = {folder: (".env", *before_env(folder, mode)) for folder in {path.parent for path in files}}
    found: dict[str, dict[str, Value]] = {}
    for path in sorted(files, key=lambda path: order[path.parent].index(path.name)):
        shown = path.relative_to(project)
        found.setdefault(shown.parent.as_posix(), {}).update({name: (value, shown.as_posix()) for name, value in _values(path).items()})
    return found


def _values(file: Path) -> dict[str, str]:
    """What ``file`` sets. The parser takes any text before a ``=`` for a name, and a name is shown: only a real one counts."""
    try:
        values = file_values(file.read_bytes()).values
    except (OSError, UnicodeDecodeError):
        return {}
    return {name: value for name, value in values.items() if value is not None and re.fullmatch(r"[\w.-]+", name)}


def _chosen(project: Path, settings: AppSettings, known: set[str]) -> dict[str, Value]:
    """What the app gets as a variable, which wins over its files. By rising weight: what is exported (a name of ``known``,
    or an address outside under one that the project's files name: any other is not the app's), the values of ``.env`` with
    ``[app] pass_env``, what contexer.toml sets, and what the command that starts the app does."""
    exported = {name: value for name, value in child_env().items() if re.fullmatch(r"\w+", name)}
    known = known | named_in(project, {name for name, value in exported.items() if name not in known and remote_host(_address(name, value))})
    chosen = {name: (value, "the environment") for name, value in exported.items() if name in known}
    if settings.pass_env:
        chosen |= {name: (value, ".env") for name, value in values_from_files().items()}
    chosen |= {name: (value, CONFIG_FILE) for name, value in settings.env.items()}
    for script in _scripts_used(project, settings.start):
        chosen |= {name: (value, "package.json") for name, value in _SET_IN_A_COMMAND.findall(script)}
    return chosen | {name: (value, CONFIG_FILE) for name, value in _SET_IN_A_COMMAND.findall(settings.start or "")}


def _scripts(package_json: Path) -> dict[str, str]:
    try:
        written: Any = json.loads(text_of(package_json) or "{}")
    except (ValueError, RecursionError):
        return {}
    scripts = written.get("scripts") if isinstance(written, dict) else None
    return {name: command for name, command in scripts.items() if isinstance(command, str)} if isinstance(scripts, dict) else {}


def _scripts_used(project: Path, start: str | None) -> list[str]:
    """The scripts of ``package.json`` that start the app: those contexer.toml's ``start`` names, or else the one ``detect.py``
    takes, each after the ones it starts itself: what it sets reaches them, and what they set wins."""
    commands = _scripts(project / "package.json")
    used: dict[str, str] = {}
    waiting = _named(start, commands) if start else [name for name in SCRIPTS_THAT_START if name in commands][:1]
    while waiting:
        name = waiting.pop(0)
        if name not in used:
            used[name] = commands[name]
            waiting += _named(commands[name], commands)
    return list(used.values())


def _named(command: str, scripts: Mapping[str, str]) -> list[str]:
    """Those of ``scripts`` that ``command`` runs: a word of it, when it runs scripts at all (``pnpm --filter web dev``)."""
    return [word for word in re.findall(r"[\w:.-]+", command) if word in scripts] if _RUNS_SCRIPTS.search(command) else []


def said_in_a_report(servers: Sequence[LiveServer]) -> list[str]:
    """For a report's caveats: true of the result, without deciding it.

    They go into a pull request too, so a host that stands in an environment file and not in the code is left out.
    """
    return [f"{ON_A_LIVE_SERVER}: {server.line(host=not server.is_set)}." for server in servers]
