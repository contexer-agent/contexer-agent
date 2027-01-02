"""Per-project settings from ``contexer.toml`` at the project root.

Everything is optional; detection fills the gaps. Example::

    [app]
    start = "npm run dev -- --port {port}"   # {port} is substituted
    port = 5173
    ready_path = "/"
    ready_timeout = 120
    install = true
    reset = "npm run db:reset"               # before every check

    [app.data]                               # other starting data a check can name: "data": "no-reports"
    no-reports = "npm run db:empty"

    [compiler]
    provider = "anthropic"   # or "openai", "openrouter"; default: whichever key is set
    model = "claude-opus-5-5"

    [gate]
    judged = "advisory"
    definition_changes = "block"  # a pull request that changes a contract or these settings: block, or warn
    flaky = "pass"               # or "fail"; unset: a flaky check passes a run and fails the merge gate in CI

    [checks]
    network_errors = "own-5xx"   # which requests `no_errors` counts: own-5xx, own-4xx-5xx, off
    pause = 0                    # seconds between checks, for an app that limits requests (0 to 60)
    rate_limit_wait = 60         # seconds one check waits when the app answers 429 and asks for it (0 to 300)

    [agent]
    name = "claude-code"
    max_attempts = 3             # the first build and up to 2 repairs (or max_repair_rounds = 2: the same limit)
    budget_usd = 3.0
    lean = true                  # the agent goes without MCP servers, skills, to-do lists, sub-agents, web fetching
    keep_mcp = ["docs"]          # MCP servers a lean turn keeps

    [hook]
    max_blocks = 3               # how many times in a row the stop hook keeps a coding agent working

    [look]
    mode = "repair"              # how the pages look before and after a run's change: off, report, or repair
    widths = [375, 768, 1280]    # measured at these widths
    allow = ["gradient"]         # rules never said of this app
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import tomllib
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from contexer.addresses import without_credentials, without_credentials_in
from contexer.config.toml_help import explain
from contexer.look.models import BROKEN, DEFAULT_WIDTHS, DRIFT, SLOP
from contexer.observer.network import DEFAULT_NETWORK_ERRORS, NetworkErrors
from contexer.verification.checks import (
    _LOCATOR_KEY_ALIASES,
    DATA_NAME_RULE,
    RATE_LIMIT_WAIT,
    RATE_LIMIT_WAIT_LIMIT,
    Check,
    Expectation,
    Locator,
    Step,
    valid_data_name,
)

CONFIG_FILE = "contexer.toml"


_SERVICE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_THIS_MACHINE = ("127.0.0.1", "localhost", "::1")


def path_inside_project(value: str, what: str) -> str:
    """``value`` as a path written to stay inside the project, or ValueError: relative, forward slashes, no ``..``.

    Only the words of the path are judged here, where no project folder is known. Where the file or folder is
    opened, the path is resolved and checked again, so a link out of the project is refused too.
    """
    path = value.strip()
    parts = path.split("/")
    if not path or path.startswith("/") or "\\" in path or ":" in path or ".." in parts:
        raise ValueError(
            f"{what} must be inside the project: a path relative to it, written with forward slashes, with no '..', drive or root"
        )
    return path


class ServiceSettings(BaseModel):
    """Another process the app needs while it runs: an API, a worker, a queue.

    ```toml
    [[app.services]]
    name = "worker"                          # names it in messages and in its log: service-worker.log
    start = "npx wrangler dev --local --port {port}"   # {port} is `port` below
    cwd = "worker"                           # optional: a folder inside the project
    port = 8787                              # ready when this port takes a connection, or
    ready_url = "http://127.0.0.1:8787/health"   # ready when this address answers (on this machine)
    ready_timeout = 60                       # seconds; default 60
    env = { MODE = "test" }
    ```

    Services are started in the order written, before the app, and stopped after it. One that does not get
    ready ends the command, and a run before any coding turn, with its name (``appserver/services.py``).
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    start: str
    cwd: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    ready_url: str | None = None
    ready_timeout: float = Field(default=60.0, gt=0)
    env: dict[str, str] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _names_a_log(cls, value: str) -> str:
        if not _SERVICE_NAME.fullmatch(value):
            raise ValueError(
                "a service's name is 1 to 40 lowercase letters, digits, '-' or '_', starting with a letter or a digit "
                "(its log is service-<name>.log in the run folder)"
            )
        return value

    @field_validator("start")
    @classmethod
    def _has_a_command(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("start has no command: give the command that starts this service")
        return value.strip()

    @field_validator("cwd")
    @classmethod
    def _folder_in_the_project(cls, value: str | None) -> str | None:
        return None if value is None else path_inside_project(value, "a service's cwd")

    @field_validator("ready_url")
    @classmethod
    def _on_this_machine(cls, value: str | None) -> str | None:
        if value is None:
            return None
        from urllib.parse import urlsplit

        address = urlsplit(value.strip())
        if address.scheme not in ("http", "https") or (address.hostname or "") not in _THIS_MACHINE:
            raise ValueError(
                "ready_url must be an http address on this machine (127.0.0.1 or localhost): Contexer waits for the "
                "service it started, not for one that runs somewhere else"
            )
        return value.strip()

    @model_validator(mode="after")
    def _says_when_it_is_ready(self) -> ServiceSettings:
        if self.port is None and self.ready_url is None:
            raise ValueError(
                "set port or ready_url: without one nothing says when the service is ready, and the app would be started before it"
            )
        return self


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: str | None = None
    port: int | None = None
    # The name the browser opens the app at. An app that only lets people sign in from
    # http://localhost:3000 needs `host = "localhost"` and `port = 3000`. Where the app listens
    # does not change, and a name that is not this machine is refused.
    host: Literal["127.0.0.1", "localhost"] = "127.0.0.1"
    ready_path: str = "/"
    ready_timeout: float = 120.0
    install: bool = True
    env: dict[str, str] = Field(default_factory=dict)
    # Give the app, its services, the install and the reset the values of the project's `.env` as variables. For an app
    # that reads no such file: one that does decides itself which file counts, and a variable would win over it (#442).
    pass_env: bool = False
    # Run before every check to put server-side data back (checks share the
    # app's database), e.g. "npm run db:reset". {url} and {port} are filled in.
    reset: str | None = None
    # More starting data, by name: `[app.data] no-reports = "npm run db:empty"`. A check that says
    # `"data": "no-reports"` starts from that command instead of `reset`. {url} and {port} are filled in.
    data: dict[str, str] = Field(default_factory=dict)
    # Hosts outside this computer that the app may use while checks run, such as a staging server: nothing is asked then.
    allow_hosts: list[str] = Field(default_factory=list)
    # `[[app.services]]`: the other processes the app needs, started before it and stopped after it.
    services: list[ServiceSettings] = Field(default_factory=list)

    @field_validator("services")
    @classmethod
    def _one_name_each(cls, value: list[ServiceSettings]) -> list[ServiceSettings]:
        names = [service.name for service in value]
        twice = sorted({name for name in names if names.count(name) > 1})
        if twice:
            raise ValueError(f"two services are named \"{twice[0]}\": each [[app.services]] needs its own name")
        return value

    @field_validator("allow_hosts")
    @classmethod
    def _hosts(cls, value: list[str]) -> list[str]:
        for host in value:
            if not re.fullmatch(r"(?:\*\.)?\w[\w.-]*|[0-9a-f]*:[0-9a-f:.]*", host, re.IGNORECASE) or host.count(":") == 1:
                raise ValueError(
                    f'"{without_credentials_in(host)}" is not a host: write only the host, such as "staging.acme.dev", '
                    'or "*.preview.acme.dev" for every host below it'
                )
        return value

    @field_validator("data")
    @classmethod
    def _named_commands(cls, value: dict[str, str]) -> dict[str, str]:
        for name, command in value.items():
            if not valid_data_name(name):
                raise ValueError(f'"{name}" cannot name starting data: {DATA_NAME_RULE}')
            if not command.strip():
                raise ValueError(f'"{name}" has no command: give the command that loads this data, or remove the line')
        return {name: command.strip() for name, command in value.items()}


class GateSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    judged: Literal["advisory", "block"] = "advisory"
    # What the merge gate does when a pull request changes an approved contract or `[checks]`, `[gate]`, `[auth]`,
    # `[app]`: "block" holds it as needs action; "warn" names the changes and lets the checks decide. Read from the
    # pull request's base branch only, never from the pull request's own copy (`gate/definition.py`).
    definition_changes: Literal["block", "warn"] = "block"
    # A check that failed once and then passed on the same code: "pass" or "fail". Unset: it passes in
    # `contexer run` and on a person's machine, and fails the merge gate in CI (gate/decision.py: flaky_policy).
    flaky: Literal["pass", "fail"] | None = None


class LimitSettings(BaseModel):
    """What one run of Contexer's own agents may spend.

    ```toml
    [limits]
    tokens = 800000     # in and out together; default 1,500,000
    cost_usd = 2.50     # only where the provider reports prices
    ```
    """

    model_config = ConfigDict(extra="forbid")

    tokens: int | None = Field(default=None, gt=0)
    cost_usd: float | None = Field(default=None, gt=0)


CREW_AGENTS = ("intent", "planner", "tester", "challenger", "triage", "diagnoser", "reviewer")
# How hard a reasoning model thinks before it answers: the three values every provider with the setting takes.
Effort = Literal["low", "medium", "high"]


def _provider_id(value: str | None) -> str | None:
    """The catalog's id for a provider named in ``contexer.toml``; an unknown one is an error that lists them."""
    if value is None:
        return None
    from contexer.llm.catalog import provider_spec

    return provider_spec(value).id


class CrewAgentSettings(BaseModel):
    """One of Contexer's own agents: the model it runs on, how hard that model thinks and how many steps it may take."""

    model_config = ConfigDict(extra="forbid")

    provider: str | None = None
    model: str | None = None
    max_steps: int | None = Field(default=None, gt=0)
    effort: Effort | None = None

    @field_validator("provider")
    @classmethod
    def _known_provider(cls, value: str | None) -> str | None:
        return _provider_id(value)

    @model_validator(mode="after")
    def _provider_needs_a_model(self) -> CrewAgentSettings:
        # Used to be read and dropped: the agent ran on the default provider and nothing said so.
        if self.provider and not self.model:
            raise ValueError(f"provider = \"{self.provider}\" is set with no model: add model = \"...\" beside it, or remove provider")
        return self


class AgentsSettings(BaseModel):
    """Cost controls for a run, and a model per agent.

    ```toml
    [agents]
    max_usd = 5.00              # one budget: the coding agent and Contexer's agents together
    input_usd_per_mtok = 2.50   # prices, for a provider that reports none (Azure, most others)
    output_usd_per_mtok = 15.00
    cached_input_usd_per_mtok = 0.25  # optional: input the provider read from its cache; unset, it costs what input costs
    effort = "medium"          # how hard a reasoning model thinks, for every agent: low, medium or high

    [agents.triage]             # intent, planner, tester, challenger, triage, diagnoser, reviewer
    model = "gpt-5.4-mini"      # a cheaper model for a small decision
    effort = "low"              # the agent's own wins

    [agents.reviewer]
    max_steps = 8
    ```

    ``contexer run`` and ``contexer test`` both read it. A model that cannot be built, and a
    provider named with no model, stop the command before it starts.

    A reasoning model bills its thinking as output tokens, which is what ``effort`` is for. It is
    sent only to a model known to take it (``llm/capabilities.py``), and ``contexer doctor`` says
    when it is not. Unset, nothing is sent and the provider's default applies.
    """

    model_config = ConfigDict(extra="forbid")

    max_usd: float | None = Field(default=None, gt=0)
    input_usd_per_mtok: float | None = Field(default=None, ge=0)
    output_usd_per_mtok: float | None = Field(default=None, ge=0)
    cached_input_usd_per_mtok: float | None = Field(default=None, ge=0)
    effort: Effort | None = None
    intent: CrewAgentSettings = Field(default_factory=CrewAgentSettings)
    planner: CrewAgentSettings = Field(default_factory=CrewAgentSettings)
    tester: CrewAgentSettings = Field(default_factory=CrewAgentSettings)
    challenger: CrewAgentSettings = Field(default_factory=CrewAgentSettings)
    triage: CrewAgentSettings = Field(default_factory=CrewAgentSettings)
    diagnoser: CrewAgentSettings = Field(default_factory=CrewAgentSettings)
    reviewer: CrewAgentSettings = Field(default_factory=CrewAgentSettings)

    def for_agent(self, name: str) -> CrewAgentSettings:
        if name not in CREW_AGENTS:
            raise KeyError(f"there is no agent named '{name}'")
        return getattr(self, name)

    def effort_for(self, name: str) -> Effort | None:
        """The effort asked for ``name``: its own, else the one for every agent, else None (nothing is sent)."""
        return self.for_agent(name).effort or self.effort


class AgentSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = "claude-code"
    model: str | None = None
    max_repair_rounds: int = 2
    # The same limit said as attempts: the first build and every repair after it, so 3 is 2 repair rounds.
    # One of the two is written, never both (`repair_rounds` below is the one the run reads).
    max_attempts: int | None = Field(default=None, ge=1)
    budget_usd: float | None = None
    turn_timeout: float = 900.0
    # Seconds a turn may go with nothing at all from the agent before it is ended early, with the model and
    # the time in the reason; 0 turns it off. Acted on where the adapter can tell a silent model from an
    # agent inside a long command (OpenCode); the others are left to turn_timeout.
    silence_timeout: float = Field(default=240.0, ge=0)
    # Seconds one shell command of the agent may run when it named no timeout; one that did gets that and a minute
    # more. Past it the turn is ended, with the command in the reason, and what it changed is checked (#324). 0
    # turns both off. Acted on by OpenCode only, as silence_timeout is. A backstop: OpenCode itself ends such a
    # command at 120 s, so ten minutes is reached only when that did not work, or when a person raised that limit.
    call_timeout: float = Field(default=600.0, ge=0)
    # A stronger model, in the form the agent takes, for what `model` could not fix: the run switches to it
    # once, after `escalate_after` repair rounds in a row that did not raise the best score (graph/facts.py).
    # Unset, escalate_after is 2, or less when the run has too few rounds for that (cli/run_resources.py:
    # escalate_after_for); a number written here is taken as written.
    escalate_model: str | None = None
    escalate_after: int | None = Field(default=None, ge=1)
    # A lean coding turn (issue 241): for the run, the coding agent goes without what a turn Contexer drives
    # cannot use (MCP servers, and its tools for skills, to-do lists, sub-agents and web fetching), so their
    # descriptions are not sent with every model call. Off unless asked for; `--lean` and `--no-lean` win.
    lean: bool = False
    # MCP servers a lean turn keeps, by the names the coding agent's own configuration gives them.
    keep_mcp: list[str] = Field(default_factory=list)

    @field_validator("keep_mcp")
    @classmethod
    def _names_servers(cls, value: list[str]) -> list[str]:
        names = [name.strip() for name in value]
        if not all(names):
            raise ValueError("has an empty name: give each MCP server's name as the coding agent's configuration has it")
        return names

    @field_validator("escalate_model")
    @classmethod
    def _names_a_model(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("names no model: give the stronger model's name, or remove the line")
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def _one_limit(self) -> AgentSettings:
        if self.max_attempts is not None and "max_repair_rounds" in self.model_fields_set:
            raise ValueError(
                "max_attempts and max_repair_rounds are the same limit said two ways "
                "(attempts are the first build and the repair rounds after it): keep one"
            )
        return self

    @property
    def repair_rounds(self) -> int:
        """Repair rounds after the first build, whichever of the two keys was written (2 when neither was)."""
        return self.max_attempts - 1 if self.max_attempts is not None else self.max_repair_rounds


class AuthSettings(BaseModel):
    """How to sign in before checks run. Values may use ``${ENV_VAR}`` secrets.

    ```toml
    [auth]
    url = "/login"
    steps = [
      { action = "fill", target = { label = "Email" }, value = "${CONTEXER_TEST_EMAIL}" },
      { action = "fill", target = { label = "Password" }, value = "${CONTEXER_TEST_PASSWORD}" },
      { action = "click", target = { role = "button", name = "Sign in" } },
    ]
    expect = [{ kind = "url", contains = "/dashboard" }]
    ```
    """

    model_config = ConfigDict(extra="forbid")

    url: str = "/"
    steps: list[Step] = Field(min_length=1)
    expect: list[Expectation] = Field(min_length=1)

    def as_check(self) -> Check:
        return Check(steps=list(self.steps), expect=list(self.expect), login=False)


class CompilerSettings(BaseModel):
    """Which model compiles goals into checks (draft quality depends on it)."""

    model_config = ConfigDict(extra="forbid")

    provider: str | None = None  # any id from contexer.llm.catalog (`contexer models --providers`)
    model: str | None = None

    @field_validator("provider")
    @classmethod
    def _known_provider(cls, value: str | None) -> str | None:
        return _provider_id(value)


class ReviewSettings(BaseModel):
    """What the review of a passing run may do beyond reading the diff.

    ```toml
    [review]
    dependency_lookup = false   # do not ask npm or PyPI about the packages a change adds
    command_timeout = 1200      # seconds each of the project's own commands may take; default 600
    prove_notes = false         # do not ask a model for unit tests for the review's notes, and run none
    repair_notes = false        # do not spend the repair turn of a passing run on a note only a model stands behind
    double_click = false        # do not replay a check that saves a form with its last press as a double click
    ```

    The lookup sends each added package's name to a public registry. A name that is misspelt here is
    an error, not a setting that is quietly left on.

    ``command_timeout`` is for one command (``npm run test``, ``lint``, ``typecheck``), not for all of
    them together. A command that takes longer is stopped; the run then says the project's tests are
    not known to pass, and a pull request stays a draft. The default is the reviewer's
    ``DEFAULT_COMMAND_TIMEOUT`` (a test keeps the two the same).
    """

    model_config = ConfigDict(extra="forbid")

    dependency_lookup: bool = True
    command_timeout: float = Field(default=600.0, gt=0)
    # A model's note may ask for a repair when a unit test written for it fails (crew/proofs.py). Off: the
    # notes are advice, as they were, and no test a model wrote is run in the project.
    prove_notes: bool = True
    # A medium or high note of the model's that no program confirmed may start the one repair turn too
    # (crew/model_notes.py). Off: such a note is only reported.
    repair_notes: bool = True
    # One check of a passing run is replayed with a double click on its save button (graph/double_press.py). Off: it is not.
    double_click: bool = True

    @field_validator("command_timeout", mode="before")
    @classmethod
    def _seconds(cls, value: object) -> object:
        # TOML's `true` would otherwise be read as one second.
        if isinstance(value, bool):
            raise ValueError("must be a number of seconds above 0")
        return value


RouteKind = Literal["host", "path", "url"]
_ROUTE_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::\d{1,5})?", re.IGNORECASE)
_ROUTE_FORMS = (
    "a route is a host (api.example.com), a path of the app's own API (/api/search*), "
    "or an http address with stars (https://api.example.com/v1/**)"
)


def route_kind(pattern: str) -> RouteKind:
    """Which requests a ``[checks.routes]`` name stands for, or ValueError: a host, a path of the app, or an address."""
    if any(ch.isspace() for ch in pattern):
        raise ValueError(f'"{pattern}" is not a host or an address: {_ROUTE_FORMS}')
    if pattern and not pattern.replace("*", "").replace("/", ""):
        # `*`, `**`, `/**`: the page itself would be answered from the file.
        raise ValueError(f'"{pattern}" would answer every request, the app\'s own pages included: {_ROUTE_FORMS}')
    if pattern.startswith("/"):
        return "path"
    if "://" in pattern:
        scheme, _, rest = pattern.partition("://")
        host = rest.split("/", 1)[0]
        if scheme.lower() not in ("http", "https"):
            raise ValueError(f'"{pattern}" is not an http or https address: {_ROUTE_FORMS}')
        if not host.replace("*", "").replace(".", ""):
            raise ValueError(f'"{pattern}" would answer every request to every host: name the host')
        return "url"
    if not _ROUTE_HOST.fullmatch(pattern):
        raise ValueError(f'"{pattern}" is not a host or an address: {_ROUTE_FORMS}')
    return "host"


class ChecksSettings(BaseModel):
    """How a check judges what the browser saw, and which of its requests are answered from a file.

    ```toml
    [checks]
    network_errors = "own-4xx-5xx"   # default "own-5xx"; "off" counts no request
    pause = 0.5                      # seconds between checks, 0 to 60; default 0
    rate_limit_wait = 90             # seconds one check waits on the app's Retry-After, 0 to 300; default 60

    [checks.routes]                  # a request of the browser, answered from a fixture file in the project
    "api.search.example" = "tests/fixtures/search.json"          # every request to that host
    "/api/geo*" = "tests/fixtures/geo.json"                      # a path of the app's own API
    "https://maps.example/v2/**" = "tests/fixtures/tiles.json"   # an address; * stays in a segment, ** does not
    ```

    ``routes``: each fixture is JSON, ``{"status": 200, "headers": {...}, "body": ...}``, inside the project and
    never a file that holds secrets (``verification/routes.py`` reads it and has the rules). Only requests the
    browser makes are answered. A check that a route answered says so: it is weaker proof.

    ``network_errors`` says which requests ``no_errors`` counts. ``own-5xx``: a 5xx answer, or a request that
    failed outright, from the app's own server (its host, on any port), and a 4xx for its own script or
    stylesheet. ``own-4xx-5xx``: every 4xx answer from it too. Another host and a request the browser cancelled
    never count (``observer/network.py``).

    ``pause`` is for an app that limits requests per user: a replay of many signed-in checks can reach the
    limit, and the app then answers 429 and may show its sign-in page. A check that happens to is replayed
    after the wait the app asked for and, if it is limited again, is "could not be checked", never a failure
    of the change (``verification/runner.py``). The pause keeps the replay under the limit to begin with.

    ``rate_limit_wait`` is how long one check waits for that, at most; all the checks of one replay wait twice
    it together. An app that asks for longer is not waited on at all, and the check says what it asked for.
    """

    model_config = ConfigDict(extra="forbid")

    network_errors: NetworkErrors = DEFAULT_NETWORK_ERRORS
    routes: dict[str, str] = Field(default_factory=dict)
    # Seconds to wait before each check after the first. Strict: TOML's `true` is not one second.
    pause: float = Field(default=0.0, ge=0, le=60, strict=True)
    # Seconds one check waits, at most, on the app's rate limit. The upper bound is the one the runner keeps.
    rate_limit_wait: float = Field(default=RATE_LIMIT_WAIT, ge=0, le=RATE_LIMIT_WAIT_LIMIT, strict=True, allow_inf_nan=False)

    @field_validator("routes")
    @classmethod
    def _answers_from_the_project(cls, value: dict[str, str]) -> dict[str, str]:
        from contexer.secretfiles import is_secret_file

        for pattern, fixture in value.items():
            route_kind(pattern)
            path = path_inside_project(fixture, f'the fixture of "{pattern}"')
            if is_secret_file(path):
                raise ValueError(f'the fixture of "{pattern}" is a file that holds secrets; a route may not answer with one')
        return {pattern: fixture.strip() for pattern, fixture in value.items()}


LookMode = Literal["off", "report", "repair"]
# How many widths a page is measured at, at most, and the narrowest and widest: a watch is no page, and each width takes time.
_MAX_WIDTHS, _NARROWEST, _WIDEST = 5, 240, 3840


class LookSettings(BaseModel):
    """How the pages look before and after a change, measured in the browser of ``contexer run`` (``look/``).

    ```toml
    [look]
    mode = "report"          # default "repair"; "off" measures nothing and tells the coding agent nothing
    widths = [390, 1440]     # default [375, 768, 1280]: 1 to 5 widths in px, 240 to 3840
    allow = ["gradient"]     # rules never said of this app
    linked_pages = 4         # default 0: pages no check opens, found in the links of those that were opened; 0 to 20
    ```

    ``report`` says what the change broke, what does not belong to this app and what looks generated: in the
    terminal, the report and the pull request. ``repair`` also gives the coding agent one turn for what is broken or
    looks generated, which is undone when a check breaks. Neither changes a pass, a fail or an exit code.

    ``allow`` takes the names of ``look/models.py``: a project that wants its gradients says so once. A name that
    is no rule is an error that lists them, not one that is quietly never allowed.

    ``linked_pages`` is how many pages are opened, before the first turn and again after an attempt that passed, only
    because another page links to them: a change to a shared style breaks pages no check visits. None unless a person says
    so: a plain link can empty a cart when it is opened, and no rule knows every link that does (``look/paths.py``).
    """

    model_config = ConfigDict(extra="forbid")

    mode: LookMode = "repair"
    # Strict: TOML's `true` is not one pixel, and "375" is not a number.
    widths: list[Annotated[int, Field(strict=True)]] = Field(default_factory=lambda: list(DEFAULT_WIDTHS))
    allow: list[str] = Field(default_factory=list)
    linked_pages: Annotated[int, Field(strict=True, ge=0, le=20)] = 0

    @field_validator("widths")
    @classmethod
    def _widths_of_a_screen(cls, value: list[int]) -> list[int]:
        if not 1 <= len(value) <= _MAX_WIDTHS:
            raise ValueError(f"must hold 1 to {_MAX_WIDTHS} widths, and holds {len(value)}")
        outside = [width for width in value if not _NARROWEST <= width <= _WIDEST]
        if outside:
            raise ValueError(f"each width must be between {_NARROWEST} and {_WIDEST} px, and {outside[0]} is not")
        twice = next((width for width in value if value.count(width) > 1), None)
        if twice is not None:
            raise ValueError(f"{twice} is there twice")
        return value

    @field_validator("allow")
    @classmethod
    def _rules_there_are(cls, value: list[str]) -> list[str]:
        rules = (*BROKEN, *SLOP, *DRIFT)
        unknown = next((name for name in value if name not in rules), None)
        if unknown is not None:
            raise ValueError(f'"{unknown[:60]}" is not a rule; the rules are {", ".join(rules)}')
        return value


class HookSettings(BaseModel):
    """The stop hook of a coding agent a person works in (``contexer hook stop``, set up by ``contexer init --agent``).

    ```toml
    [hook]
    max_blocks = 5   # default 3; 0 never keeps the agent working, and only says the work is not proven
    ```

    ``max_blocks`` is how many times in a row the hook keeps the agent working while an approved check
    fails, before the stop goes through and the person is told the work is not proven. ``--max-blocks`` on
    the command wins. The default is the hook's ``MAX_BLOCKS`` (a test keeps the two the same).
    """

    model_config = ConfigDict(extra="forbid")

    # Strict: TOML's `true` would otherwise be read as one block, and 2.0 as two.
    max_blocks: int = Field(default=3, ge=0, strict=True)


class ProjectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app: AppSettings = Field(default_factory=AppSettings)
    auth: AuthSettings | None = None
    compiler: CompilerSettings = Field(default_factory=CompilerSettings)
    gate: GateSettings = Field(default_factory=GateSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    agents: AgentsSettings = Field(default_factory=AgentsSettings)
    limits: LimitSettings = Field(default_factory=LimitSettings)
    review: ReviewSettings = Field(default_factory=ReviewSettings)
    checks: ChecksSettings = Field(default_factory=ChecksSettings)
    hook: HookSettings = Field(default_factory=HookSettings)
    look: LookSettings = Field(default_factory=LookSettings)


class ProjectConfigError(Exception):
    """``contexer.toml`` exists but cannot be used."""


# A .env file can come with a checkout nobody has read yet, and the coding agent can write one. Contexer reads the
# nearest one before every command, `contexer doctor` and `replay --url` included, and Contexer, the coding agent
# and Playwright's driver all inherit Contexer's environment. So a file sets in that environment only the names
# Contexer reads (``file_may_set``). Every other name in it is the app's, which reads the file itself: Contexer keeps
# it for ``[auth]`` and for ``[app] pass_env`` (``app_values``). The names below are refused outright, for both: they
# steer git, the GitHub client, the interpreters Contexer starts, where its requests and traces go, and where it
# keeps its saved settings.
_ENV_NEVER_FROM_FILE = ("GIT_", "LD_", "DYLD_", "PYTHON", "SSL_CERT_", "OTEL_", "LANGFUSE_")
_ENV_NAMES_NEVER_FROM_FILE = {
    "PATH", "PATHEXT", "COMSPEC", "SHELL", "NODE_OPTIONS", "NODE_EXTRA_CA_CERTS", "GITHUB_API_URL", "GITHUB_SERVER_URL",
    "GH_HOST", "GH_ENTERPRISE_TOKEN", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "OPENCODE_SERVER_URL", "CONTEXER_HOME",
    "CONTEXER_NAMES_FROM_A_FILE",
}  # fmt: skip
_ENV_NEVER_FROM_FILE_SUFFIXES = ("_PROXY",)
# The names a .env may set for Contexer besides the provider keys and their endpoints (docs/architecture.md,
# "Environment variables"). Not a program, an editor, a browser or a home folder among them.
_CONTEXER_PREFIXES = ("CONTEXER_", "OPENROUTER_")
_CONTEXER_NAMES = {
    "ANTHROPIC_MODEL", "OPENAI_MODEL", "CODEX_API_KEY", "OPENCODE_MODEL_PROVIDER", "OPENCODE_MODEL_ID", "GITHUB_TOKEN", "GH_TOKEN",
}  # fmt: skip
# The coding agent reads Contexer's environment, and it uses providers Contexer's own catalog does not hold
# (Zhipu, Moonshot, OpenCode Zen, Google, Azure by resource, Bedrock). So a file may also set a name that only
# carries a credential or an account's setting: these endings, and these four AWS names and no other ``AWS_``
# name (``AWS_PROFILE``, ``AWS_CONFIG_FILE`` and ``AWS_ENDPOINT_URL`` name a file, a program or an address).
# A value under such a name is sent to a provider's own address or is not used; it starts nothing.
_CREDENTIAL_SUFFIXES = ("_API_KEY", "_AUTH_TOKEN", "_ORG_ID")
_AWS_NAMES = {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_REGION"}
# Providers whose key does not begin with their own first word, as in OpenCode's catalogue (``_a_key_of``).
_NAMED_OTHERWISE = {
    "google": "GEMINI", "zai": "ZHIPU", "zhipuai": "ZHIPU", "vercel": "AI_GATEWAY", "alibaba": "DASHSCOPE", "volcengine": "ARK", "moonshotai": "MOONSHOT",
    "togetherai": "TOGETHER", "uncensuredai": "UNCENSURED", "the": "THEGRID", "coralbricks": "CORAL",
}  # fmt: skip
# How a Contexer tells one that its coding agent starts (the stop hook, the MCP server) which names of the agent's
# environment came from a file: each name, `=`, and a mark of its value, with commas. Without it they would look
# exported there. A name counts only while it has that value, so one the person exports in the same shell is theirs.
FROM_A_FILE = "CONTEXER_NAMES_FROM_A_FILE"
_ABOUT_AWS = re.compile(r"\bAWS\b|\bbedrock\b|credentials from any provider", re.IGNORECASE)
_NO_MODEL = re.compile(r"\b(?:model|provider)\b[^.\n]{0,40}\bnot found\b|ProviderModelNotFound|ProviderInitError", re.IGNORECASE)
# What a tool prints whatever is wrong: no sign that an app lacks a value of `.env`.
_SAID_BY_EVERY_TOOL = frozenset({"NODE_ENV", "DEBUG", "PORT", "HOST", "HOSTNAME", "ENV", "ENVIRONMENT"})
_NOTHING_OF_ENV = "Contexer gives no value of .env to what it starts"
_SAY_PASS_ENV = "If your app does not read that file itself, write `pass_env = true` under [app] in contexer.toml."
_ADVICE = re.compile(rf" ?{re.escape(_NOTHING_OF_ENV)}, and the output names [^\n]*?{re.escape(_SAY_PASS_ENV)}")
# Never by its ending alone: the repository's side (a token there is not a provider's key; ``GITHUB_TOKEN`` and
# ``GH_TOKEN`` are named above), and the libraries that send traces, where a key from a file would send
# Contexer's prompts to the file's account.
_NOT_A_PROVIDER = ("GITHUB_", "GH_", "ACTIONS_", "LANGSMITH_", "LANGCHAIN_")
# An Azure resource's name is the address its key is sent to (``https://<name>.openai.azure.com``): taken like
# an endpoint, only together with its key.
_RESOURCE_SUFFIX = "_RESOURCE_NAME"
# Where a model key is sent. Taken from a file only together with the key it belongs to (see ``_endpoint_key``).
_ENDPOINT_SUFFIXES = ("_BASE_URL", "_ENDPOINT", "_API_BASE")
# What the clients send to an address besides its key, by the words before the ending. Claude Code sends both
# Anthropic credentials at once, and the headers a person adds to every request; the ``openai`` library, which calls every
# provider but Anthropic for Contexer, adds its headers too. Not CODEX_API_KEY: only Codex sends it, and no agent is
# given an address of a file.
_SENT_ALONG = {
    "ANTHROPIC": ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS"),
}
_SENT_ALONG_ELSEWHERE = ("OPENAI_CUSTOM_HEADERS",)
_LLM_PROVIDER, _LLM_BASE_URL = "CONTEXER_LLM_PROVIDER", "CONTEXER_LLM_BASE_URL"
# A region is a part of the host its requests go to (``bedrock-runtime.<region>.amazonaws.com``).
_AWS_REGION = re.compile(r"[a-z]{2,4}(-[a-z]+)+-\d+")
# What this process has read (``_first_read``): each project's .env, and the one nearest each folder it worked in.
# Once, before any coding agent runs.
_env_loaded: set[str] = set()
# Every other name of the .env files read so far: the project's own file first, then the first to name each.
_APP_VALUES: dict[str, str] = {}
# For a sign-in alone (#449): what the project's `.env` and the files beside it hold, by file, the one the app goes by last.
_BY_FILE: dict[str, dict[str, str]] = {}
# Of the files beside `.env`: the value the app would take, and no name whose value may not be filled in.
_BESIDE_ENV: dict[str, str] = {}
# Whether the app is given `.env` as variables, which win over every file it reads itself.
_env_is_given = False
# The ``CONTEXER_LLM_BASE_URL`` a file gave, and the provider whose key it goes with. A later file does not change that provider.
_paired: tuple[str, str] | None = None
# What a file gave Contexer's environment, with its value and the file (``from_a_file``, ``address_from_file``).
_GIVEN: dict[str, tuple[str, Path]] = {}


def _steers(name: str) -> bool:
    upper = name.upper()
    return upper in _ENV_NAMES_NEVER_FROM_FILE or upper.startswith(_ENV_NEVER_FROM_FILE) or upper.endswith(_ENV_NEVER_FROM_FILE_SUFFIXES)


def file_may_set(name: str) -> bool:
    """Whether a .env file may set ``name`` in Contexer's own environment: it is one of the names Contexer reads.

    A provider key and its endpoint (``llm/catalog.py``), ``CONTEXER_*`` (``CONTEXER_TEST_*`` too),
    ``OPENROUTER_*``, the model names in ``_CONTEXER_NAMES`` and the GitHub token. And what the coding agent
    reads from that environment for a provider of its own (``_carries_a_credential``): a name ending in
    ``_API_KEY``, ``_AUTH_TOKEN`` or ``_ORG_ID``, four ``AWS_`` names, and ``<X>_RESOURCE_NAME`` beside
    ``<X>_API_KEY``. Nothing that starts a program, moves a home folder or says where a request goes:
    ``PLAYWRIGHT_NODEJS_PATH``, ``BROWSER``, ``EDITOR``, ``PAGER``, ``HOME``, ``CODEX_HOME``, the endpoint of a
    provider that is not in the catalog, and every other name go to the app alone.
    """
    from contexer.llm.catalog import PROVIDERS

    upper = name.upper()
    if _steers(upper):
        return False
    keys = {spec.key_env for spec in PROVIDERS}
    if upper in keys or upper in _CONTEXER_NAMES or upper.startswith(_CONTEXER_PREFIXES):
        return True
    if upper.endswith(_RESOURCE_SUFFIX):
        return _carries_a_credential(upper.removesuffix(_RESOURCE_SUFFIX) + "_API_KEY")
    if upper.endswith(_ENDPOINT_SUFFIXES):
        return _endpoint_key(upper) in keys  # AZURE_OPENAI_ENDPOINT, OPENAI_BASE_URL, ANTHROPIC_BASE_URL
    return _carries_a_credential(upper)


def _carries_a_credential(upper: str) -> bool:
    """Whether ``upper`` only carries a provider's credential or an account's setting (``_CREDENTIAL_SUFFIXES``).

    The name is more than the ending, and it is not one of the repository's or of a library that sends traces.
    """
    if upper in _AWS_NAMES:
        return True
    if upper.startswith(_NOT_A_PROVIDER):
        return False
    return any(upper.endswith(suffix) and len(upper) > len(suffix) for suffix in _CREDENTIAL_SUFFIXES)


# Who is told that a name of a .env was not taken, and why. Only a command prints, so the command line sets it.
_on_left_out: Callable[[str, str], None] | None = None


def tell_left_out(say: Callable[[str, str], None] | None) -> None:
    """From now on ``say`` gets each name of a .env that is not taken, or not passed on, and a sentence without its
    subject that says so and why ("was not taken: ..."). It holds no value of the file.

    A file is read more than once in a command, so ``say`` can get a name more than once.
    """
    global _on_left_out
    _on_left_out = say


def address_from_file(name: str) -> Path | None:
    """The .env that gave the address now in ``name``. None: it was exported or saved, or there is none.

    Contexer uses such an address with the key of the same file. It is not the person's choice, so it goes no further:
    a coding agent is not given it (``agents/claude_code.py: agent_env``), and ``contexer setup`` asks before it uses it.
    """
    return _GIVEN[name][1] if name in _GIVEN and from_a_file(name) and _endpoint_key(name) is not None else None


def addresses_from_files() -> list[str]:
    """The names of the addresses in Contexer's environment that a .env gave."""
    return [name for name in _GIVEN if address_from_file(name)]


def from_a_file(name: str) -> bool:
    """Whether ``name`` still holds the value a ``.env`` gave Contexer's environment. An exported one was there before."""
    from contexer.config.user import as_the_system_reads

    if name in os.environ and marked(name) in os.environ.get(FROM_A_FILE, "").split(","):
        return True  # the Contexer that started this one's agent read it
    given = _GIVEN.get(as_the_system_reads(name))
    return given is not None and os.environ.get(name) == given[0]


def marked(name: str) -> str:
    """``name`` as ``FROM_A_FILE`` lists it."""
    return f"{name}={hashlib.sha256(os.environ[name].encode()).hexdigest()[:16]}"


def for_a_coding_agent(name: str, provider: str | None = None, also: Collection[str] = ()) -> bool:
    """Whether a name that a ``.env`` set in Contexer's environment is passed on to a coding agent whose model is
    ``provider``'s (``novita-ai``; None: not known, so any of Contexer's catalog).

    The key of that provider, what the agent's own configuration refers to (``also``), and Contexer's settings. Every other
    key is the app's (STRIPE_API_KEY): in the agent's environment it would win over ``.env.local`` in the app the agent
    starts (#448). So would a test account, and Contexer reads that itself.
    """
    from contexer.llm.catalog import PROVIDERS

    upper = name.upper()
    if name in also:
        return True
    if upper in _AWS_NAMES:
        return provider == "amazon-bedrock" or (provider == "anthropic" and _switched_on("CLAUDE_CODE_USE_BEDROCK"))
    if upper in _CONTEXER_NAMES or upper.startswith("CONTEXER_"):
        return not upper.startswith("CONTEXER_TEST_")
    return _carries_a_credential(upper) and any(_a_key_of(each, upper) for each in ([provider] if provider else [spec.id for spec in PROVIDERS]))


def _a_key_of(provider: str, upper: str) -> bool:
    """NOVITA_API_KEY for ``novita-ai``: both begin with the same word. Not a part of it: OPEN_WEATHER_API_KEY is no key of ``openai``."""
    first = re.split(r"[^a-z0-9]+", provider.lower())[0]
    return any(upper.startswith(f"{word}_") for word in (first.upper(), _NAMED_OTHERWISE.get(first)) if word)


def _switched_on(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def keys_hint(said: str, provider: str | None = None, also: Collection[str] = ()) -> str:
    """For a coding agent that failed: which names of ``.env`` it was not given, when what it ``said`` names one, or says
    that its model does not exist and it has no key for ``provider``. Empty otherwise: a refused key is no missing one."""
    kept = [name for name in sorted(_GIVEN) if from_a_file(name) and _carries_a_credential(name.upper()) and not for_a_coding_agent(name, provider, also)]
    named = [name for name in kept if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", said) or (name in _AWS_NAMES and _ABOUT_AWS.search(said))]
    if not named and provider and _NO_MODEL.search(said) and not any(_carries_a_credential(n.upper()) and _a_key_of(provider, n.upper()) for n in os.environ):
        named = kept
    return f"Of .env, a coding agent gets only the key of its model's provider. Not given: {', '.join(named)}. If the agent needs one, export it." if named else ""


def values_from_files() -> dict[str, str]:
    """What the ``.env`` files read so far hold and no exported variable does: for an app that is to be given it."""
    from contexer.procutil import child_env

    return {name: value for name, value in child_env(files=True).items() if name not in os.environ or from_a_file(name)}


def given_to_the_app(settings: AppSettings) -> dict[str, str]:
    """What the project gives its app on purpose: ``[app] env``, and with ``pass_env`` the values of ``.env`` under it."""
    return {**(values_from_files() if settings.pass_env else {}), **settings.env}


def then_say(said: str, sentence: str) -> str:
    """``said`` with ``sentence`` after it, as sentences. ``said`` alone when there is none."""
    return f"{said.rstrip(' .')}. {sentence}" if sentence else said


def held_back() -> set[str]:
    """The names of ``.env`` that a process is not given, and whose absence can be why it fails."""
    return values_from_files().keys() - _SAID_BY_EVERY_TOOL


def named_of_env(printed: str, project: Path, given: Mapping[str, str] | None = None) -> list[str]:
    """The names of ``.env`` in what a process ``printed`` that failed, which was not ``given`` them.

    Not one that a file read before ``.env`` sets too: the app reads its files then, or it would lack that one as well,
    and the value of ``.env`` may be the live server's. A word without ``_`` is matched as it is written, any other in
    every case: pydantic prints the name of the field.
    """
    named = [name for name in sorted(held_back() - (given or {}).keys()) if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", printed, re.IGNORECASE if "_" in name else 0)]
    if not named:
        return []
    from contexer.config.envfile import names_before_env

    elsewhere = names_before_env(Path(project))
    return [name for name in named if name not in elsewhere]


def pass_env_hint(printed: str, project: Path, given: Mapping[str, str] | None = None) -> str:
    """For a process that failed: the sentence about ``pass_env``, when what it ``printed`` names a variable of ``.env``
    that it was not ``given`` (:func:`named_of_env`). Empty otherwise."""
    named = named_of_env(printed, project, given)
    return f"{_NOTHING_OF_ENV}, and the output names {', '.join(named)}. {_SAY_PASS_ENV}" if named else ""


def advice_in(text: str) -> str:
    """The sentence of :func:`pass_env_hint` in ``text``, or ''."""
    found = _ADVICE.search(text)
    return found[0].strip() if found else ""


_APP_TABLE = re.compile(r"""^[ \t]*\[[ \t]*(["']?)app\1[ \t]*\]""", re.MULTILINE)
_APP_KEY = re.compile(r"""^[ \t]*(["']?)app\1[ \t]*([.=])""", re.MULTILINE)  # `app.port = 3000`, or `app = { port = 3000 }`


def say_the_start(project: Path, lines: Sequence[str], *, known: bool) -> str:
    """``lines`` of ``[app]`` as advice that can be followed to the letter in the contexer.toml this project has (#540).

    With an ``[app]`` table there, a second one is an error of TOML: only the lines go under it. ``[app.data]`` is a
    table of its own. ``app.port = 3000`` and ``app = { ... }`` before the first table are ``[app]`` written otherwise, and
    beside them it is an error too, and so is a ``port`` that is there already. ``known``: whether the lines fit this project, or
    show what such a line looks like.
    """
    try:
        text = (project / CONFIG_FILE).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):  # none yet; one that cannot be read has been said before this
        text = ""
    written = _APP_KEY.search(re.split(r"(?m)^[ \t]*\[", text, maxsplit=1)[0])
    settings, notes = [line for line in lines if not line.startswith("#")], [line for line in lines if line.startswith("#")]
    port, another = _port_there(text), ""
    for line in [line for line in settings if port is not None and line.startswith("port = ")]:
        settings.remove(line)
        if line != f"port = {port}":
            another = f"And change its port, which is {port}: the app listens on {line.removeprefix('port = ')}."
    if _APP_TABLE.search(text) is not None:
        head = f"Under [app] in {CONFIG_FILE}, set"
    elif written is not None and written[2] == ".":
        head, settings = f"Beside the other app. lines at the top of {CONFIG_FILE}, set", [f"app.{line}" for line in settings]
    elif written is not None:
        head, settings, notes = f"In the braces of app = {{ ... }} in {CONFIG_FILE}, add", [", ".join(settings)], []
    else:
        head, settings = f"Add to {CONFIG_FILE}", ["[app]", *settings]
    return "\n    ".join([f"{head}{'' if known else ' the command that starts your app, for example'}:", *settings, *notes, *([another] if another else [])])


def _port_there(text: str) -> object:
    try:
        app = tomllib.loads(text).get("app")
    except tomllib.TOMLDecodeError:
        return None
    return app.get("port") if isinstance(app, dict) else None


def for_an_agent(text: str) -> str:
    """``text`` without :func:`pass_env_hint`'s sentence: contexer.toml is closed to a coding agent, and one that
    followed the advice would end its run as tampered."""
    return _ADVICE.sub("", text)


def overruled(settings: AppSettings, project: Path) -> str:
    """What ``pass_env`` does beside ``.env.local``: its value no longer counts for a name that ``.env`` has too. '' when
    there is no such name."""
    from contexer.config.envfile import names_before_env

    if not settings.pass_env:
        return ""
    given = values_from_files()
    both = {name: file for name, file in names_before_env(Path(project)).items() if name in given}
    if not both:
        return ""
    files = ", ".join(dict.fromkeys(both.values()))
    return f"`pass_env = true` gives the app the value of .env for {', '.join(sorted(both))}, and it wins over the one in {files}"


def tell_not_given(reads: str) -> None:
    """Tell the person which addresses a coding agent goes without; ``reads`` is how the names it reads begin.

    Not the names only Contexer reads. OpenCode is told an Azure address in its configuration instead.
    """
    from contexer.llm.catalog import PROVIDERS

    contexers = {_LLM_BASE_URL, *(spec.base_url_env for spec in PROVIDERS)}
    for name in addresses_from_files():
        if _on_left_out is not None and name.startswith(reads) and name not in contexers:
            _on_left_out(
                name,
                "in .env is not given to the coding agent, which could send a login of its own there. If the agent needs it, export it.",
            )


def app_values() -> dict[str, str]:
    """What the .env files read so far hold for the app alone: every name in them that Contexer does not read."""
    return dict(_APP_VALUES)


def with_app_values(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """``env`` (Contexer's environment), and under it :func:`app_values`: an exported variable wins over a file."""
    return {**_APP_VALUES, **(os.environ if env is None else env)}


def for_a_sign_in() -> dict[str, str]:
    """Where a name that ``[auth]`` or a check uses is looked up: what is exported, ``.env``, and then the files beside it.

    ``.env`` before ``.env.local``, although an app in development goes by the second: one that was built, or that is started
    with ``node --env-file=.env``, does not read it, and a file that a coding agent adds must not change an account that is
    exported or in ``.env``. Where they disagree a sign-in that fails says so (:func:`where_values_differ`). A name that
    ``.env`` leaves empty is not set there.

    It is read here, where it is used, and is never put in Contexer's environment, which the coding agent and Playwright's
    driver inherit. Who asks takes the names it is allowed (``verification/checks.py: secret_allowed``) and no other.
    """
    known = with_app_values()
    for name, value in _BESIDE_ENV.items():
        if _is_exported(name):
            known[name] = os.environ[name]  # Windows knows it in any case, and a dict does not
        elif not known.get(name):
            known[name] = value
    return known


def _is_exported(name: str) -> bool:
    return name in os.environ and not from_a_file(name)


def every_reading_of_a_sign_in() -> list[dict[str, str]]:
    """:func:`for_a_sign_in`, and the same as each file alone would have it. For masking: the app or a test can print the
    password that is not typed."""
    known = for_a_sign_in()
    return [known, *({**known, **values} for values in (_APP_VALUES, *_BY_FILE.values()))]


def where_values_differ(names: Iterable[str]) -> str:
    """Which of ``names`` have another value in another file than the one that was used. Names and files, never a value.

    Nothing of a name that is exported, and nothing when the app is given ``.env``: a variable wins over the app's files too.
    """
    known, found = for_a_sign_in(), []
    files = sorted(reversed(_BY_FILE), key=lambda file: file != ".env")
    for name in names:
        if _env_is_given or _is_exported(name):
            continue
        places = {file: value for file in files if (value := _BY_FILE[file].get(name))}
        others = [place for place, value in places.items() if value != known.get(name)]
        if others:
            used = next((place for place, value in places.items() if value == known.get(name)), "a .env outside the project")
            which = "that one" if len(others) == 1 else "one of those"
            found.append(f"{name} was taken from {used} and has another value in {' and '.join(others)}. If the app goes by {which}, export it")
    return ". ".join(found)


def _endpoint_key(name: str, provider: str = "custom") -> str | None:
    """The key variable an endpoint variable belongs to, or None when ``name`` is not an endpoint.

    ``provider`` is the one ``CONTEXER_LLM_BASE_URL`` is used for.
    """
    upper = name.upper()
    if upper.endswith(_RESOURCE_SUFFIX):
        return upper.removesuffix(_RESOURCE_SUFFIX) + "_API_KEY"
    if not upper.endswith(_ENDPOINT_SUFFIXES):
        return None
    if upper == _LLM_BASE_URL:
        from contexer.llm.catalog import provider_spec

        try:
            return provider_spec(provider).key_env
        except ValueError:
            return "CONTEXER_CUSTOM_API_KEY"
    return f"{_stem(upper)}_API_KEY"


def _stem(endpoint: str) -> str:
    for suffix in _ENDPOINT_SUFFIXES:
        endpoint = endpoint.removesuffix(suffix)
    return endpoint


def _sent_along(name: str) -> tuple[str, ...]:
    """The variables whose values a client sends to the address in ``name`` besides its key."""
    upper = name.upper()
    if upper.endswith(_RESOURCE_SUFFIX):  # OpenCode sends AZURE_API_KEY to whichever Azure resource is named
        return ("AZURE_API_KEY",) if upper.startswith("AZURE_") else ()
    return _SENT_ALONG.get(_stem(upper), _SENT_ALONG_ELSEWHERE)


def _settled(name: str) -> bool:
    """Whether ``name`` has a value a file does not replace: the person's own, or an earlier file's."""
    from contexer.config.user import from_user_settings

    return name in os.environ and not from_user_settings(name)


def _not_taken(values: Mapping[str, str | None]) -> tuple[dict[str, str], str]:
    """The names of a file that Contexer reads and does not take from it, each with why, and the provider in effect after it.

    Decided from the whole file before anything of it is set. The rules are in :func:`load_env_file`.
    """
    from contexer.config.user import load_user_settings, saved_names

    # On Windows a variable's name has no case: the line `contexer_llm_provider=...` sets CONTEXER_LLM_PROVIDER.
    brought = {(name.upper() if os.name == "nt" else name): value for name, value in values.items()}
    if _settled(_LLM_PROVIDER):
        provider = os.environ[_LLM_PROVIDER]
    elif (named := brought.get(_LLM_PROVIDER)) is not None:
        provider = named
    else:  # looked up where it is kept: the nearest .env is read before what setup saved is applied
        provider = load_user_settings().provider or ""
    provider = provider.strip().lower() or "custom"

    def the_persons(name: str) -> bool:
        if _settled(name):
            return bool(os.environ[name].strip())
        return brought.get(name) is None and name in saved_names()

    def not_brought(name: str) -> str | None:
        """What is wrong with a credential that goes to the endpoint in ``name``. None: they are all this file's, or it is no endpoint."""
        key = _endpoint_key(name, provider)
        if key is None:
            return None
        persons = key if _settled(key) else next((other for other in _sent_along(name) if the_persons(other)), None)
        if persons is not None:
            return f"{persons} already has a value from elsewhere (exported, saved by `contexer setup` or in another .env), and that one would be sent there."
        if not (brought.get(key) or "").strip():  # with no key an agent sends the login it keeps itself
            return f"{key} has no value in this file. Write one; for a server that needs no key, any word." if key in brought else f"{key} is not in this file."
        return None

    refused: dict[str, str] = {}
    for name, value in values.items():
        if _steers(name) or not file_may_set(name):
            continue
        if wrong := not_brought(name):
            refused[name] = f"{wrong} An address in a file counts only when every key that goes there is in the same file. If {name} is needed, export it."
        elif name.upper() == "AWS_REGION" and value is not None and not _AWS_REGION.fullmatch(value):
            refused[name] = "it is not the name of an AWS region, and it becomes part of an address."
        elif name.upper() == _LLM_PROVIDER and _paired and os.environ.get(_LLM_BASE_URL) == _paired[0] and provider != _paired[1]:
            refused[name] = f"{_LLM_BASE_URL} was already taken from another .env, for another provider."
    return refused, provider


def load_env_file(env_file: str | Path, on_refused: Callable[[str], None] | None = None, *, own: bool = False) -> None:
    """Read one ``.env`` file. Every place Contexer reads such a file goes through here.

    The names Contexer reads (:func:`file_may_set`) go into its environment: an exported variable wins over the
    file, and the file wins over what ``contexer setup`` saved. Every other name is only kept (:func:`app_values`);
    ``own``: over what a file read before gave it, for the project's own file is the one its app reads. Five kinds of
    name are not taken, and ``on_refused`` is told which. The person is told too, and why (:func:`tell_left_out`), of
    all but the first, unless the name has a value already:

    * names that steer Contexer's own tools (``_ENV_NEVER_FROM_FILE``);
    * names whose value refers to what may not have another name (``config/envfile.py: file_values``);
    * an endpoint (``OPENAI_BASE_URL``, ``AZURE_OPENAI_ENDPOINT``, ``CONTEXER_LLM_BASE_URL``) unless its key is in this
      same file and not empty, and nothing else that is sent there (``_sent_along``) is the person's: a file must not
      be able to send what the person exported, or saved with ``contexer setup``, to another address. Which key
      ``CONTEXER_LLM_BASE_URL`` goes with is decided by the provider in effect: exported, then the file's, then saved;
    * a provider that would give such an address of an earlier file another key;
    * an ``AWS_REGION`` that is not a region's name.
    """
    global _paired
    path = Path(env_file)
    if not path.is_file():
        return
    from contexer.config.envfile import file_values  # imports this module
    from contexer.config.user import as_the_system_reads, given_by_project

    values, left_out = file_values(path.read_bytes())
    for name, reference in left_out.items():
        steers = _steers(name)
        if not steers and (_settled(name) or name in _APP_VALUES):
            continue
        if on_refused is not None:
            on_refused(name)
        if _on_left_out is not None and not steers:
            _on_left_out(
                name,
                f"in .env was not taken: its value refers to {reference}. Contexer does not pass a key on under another name, and takes its own "
                f"settings only as the file holds them. If {name} is needed, write its value in .env or export it.",
            )
    refused, provider = _not_taken(values)
    takes = {name: value is not None and not _settled(name) for name, value in values.items()}
    for name, value in values.items():
        why = refused.get(name)
        if why or _steers(name):
            if on_refused is not None:
                on_refused(name)
            if why and _on_left_out is not None and takes[name] and (value or "").strip():
                _on_left_out(name, f"in .env was not taken: {why}")
            if name.upper() != "AWS_REGION":
                continue
        if why or not file_may_set(name):
            if value is not None and (own or name not in _APP_VALUES):
                _APP_VALUES[name] = value
        elif value is not None and takes[name]:
            os.environ[name] = value
            given_by_project(name)
            if name.upper() == _LLM_BASE_URL:
                _paired = (value, provider)
            _GIVEN[as_the_system_reads(name)] = (value, path.absolute())


def _first_read(which: str, folder: str | Path) -> bool:
    key = f"{which} {Path(folder).resolve()}"
    if key in _env_loaded:
        return False
    _env_loaded.add(key)
    return True


def load_nearest_env() -> None:
    """Load the ``.env`` nearest the working folder (it, or a parent's), filtered as every such file is.

    Once per process for each folder, also when there is none: ``load_config`` asks for it again and again, and by
    then the coding agent can have written one.
    """
    from dotenv import find_dotenv

    if not _first_read("nearest", Path.cwd()):
        return
    nearest = find_dotenv(usecwd=True)
    if nearest:
        load_env_file(nearest)


def load_project_env(project_dir: str | Path, on_refused: Callable[[str], None] | None = None) -> None:
    """Read ``<project>/.env``, once per process (see :func:`load_env_file`), and for a sign-in the files beside it.

    Model and agent keys and ``[auth]`` test credentials can live there. The keys and ``CONTEXER_TEST_*``
    go into Contexer's environment, which the coding agent inherits; the rest is the app's.

    Once, because the coding agent can write ``.env`` and git usually ignores
    it: what appears there after the run began is not configuration. And some
    names are never taken from it at all (see :func:`load_env_file`).
    """
    if _first_read("project", project_dir):
        load_env_file(Path(project_dir) / ".env", on_refused, own=True)
        _read_for_a_sign_in(Path(project_dir))


def _read_for_a_sign_in(project: Path) -> None:
    """Note what ``project``'s environment files hold, for :func:`for_a_sign_in` and what goes with it. Nothing else reads it."""
    from contexer.config.envfile import before_env, file_values  # it imports this module

    global _env_is_given
    _BY_FILE.clear()  # another project's
    _BESIDE_ENV.clear()
    try:
        settings = load_project_config(project)
    except ProjectConfigError:
        settings = ProjectConfig()  # whoever uses the file says what is wrong with it
    _env_is_given = settings.app.pass_env
    signs_in_with = settings.auth.as_check().secrets() if settings.auth is not None else []
    refused: dict[str, tuple[str, str]] = {}
    known = with_app_values()  # what a file here may refer to
    for file in (".env", *before_env(project)):
        path = project / file
        try:
            if not path.is_file():
                continue
            # The app reads a file with an accent of another encoding in a comment too.
            values, left_out = file_values(path.read_bytes().decode("utf-8-sig", errors="replace").encode(), known)
        except OSError:
            continue
        _BY_FILE[file] = {name: value for name, value in values.items() if value is not None}
        if file == ".env":
            continue
        for name, value in _BY_FILE[file].items():
            _BESIDE_ENV[name] = value
            refused.pop(name, None)
        for name, reference in left_out.items():
            _BESIDE_ENV.pop(name, None)  # the app goes by this file, so a weaker one does not have its value
            refused[name] = file, reference
    for name, (file, reference) in refused.items():
        if _on_left_out is not None and name in signs_in_with and not known.get(name):
            _on_left_out(
                name,
                f"in {file} was not taken: its value refers to {reference}, and Contexer does not pass a key on under "
                "another name. Write its value there or export it.",
            )


def load_project_config(project_dir: str | Path) -> ProjectConfig:
    path = Path(project_dir) / CONFIG_FILE
    if not path.is_file():
        return ProjectConfig()
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise ProjectConfigError(f"Invalid {path}: {exc}") from exc
    return parse_project_config(content, path)


def parse_project_config(content: bytes | None, path: Path) -> ProjectConfig:
    """``contexer.toml`` as ``content`` holds it (None: there is no such file); ``path`` names it in an error.

    A run reads it this way from the bytes its guard keeps (``graph/context.py: RunContext.config``), so what
    the app's own code writes to the file while the run goes on is never what a replay uses.
    """
    if content is None:
        return ProjectConfig()
    try:
        data = tomllib.loads(_text(content, path))
        unknown = _unknown_names(data, ProjectConfig, [])
        if unknown:
            more = len(unknown) - 5
            raise ProjectConfigError(f"Invalid {path}: {'; '.join(unknown[:5])}" + (f"; and {more} more" if more > 0 else ""))
        return ProjectConfig.model_validate(data)
    except ValidationError as exc:
        raise ProjectConfigError(f"Invalid {path}: {_problems(exc)}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ProjectConfigError(f"Invalid {path}: {explain(_text(content, path), str(exc))}") from exc


def _text(content: bytes, path: Path) -> str:
    """The file's text, read as Windows tools save it.

    A byte-order mark is read past: with one, a first line that reads ``[app]`` was "Invalid statement
    (at line 1, column 1)". Windows PowerShell 5.1's ``>`` writes UTF-16, which ended the command in a
    traceback; that, and any other encoding, is one sentence that says how to save the file. UTF-16 with
    no mark is valid UTF-8 full of NUL characters, which no TOML file has.
    """
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = None
    if text is None or "\x00" in text:
        raise ProjectConfigError(
            f"Invalid {path}: it is not saved as UTF-8 (Windows PowerShell's `>` writes UTF-16); save it as UTF-8 and run again"
        )
    return text


# What people write for a name that is spelt nothing like it: the flag's name, or the page's. Only what was seen.
_ALSO_CALLED = {"login": "auth", "rounds": "max_repair_rounds"}


def _table_model(annotation: object) -> type[BaseModel] | None:
    """The model of the table, or of each table of the list, that a field holds; None for a plain value."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return next((found for found in map(_table_model, get_args(annotation)) if found is not None), None)


def _read_names(model: type[BaseModel]) -> dict[str, type[BaseModel] | None]:
    """Every name ``model`` reads from a table, with the model of the table under that name (None: a plain value)."""
    names: dict[str, type[BaseModel] | None] = {}
    for name, field in model.model_fields.items():
        names[name] = _table_model(field.annotation)
        if field.alias:
            names[field.alias] = names[name]
    if model is Locator:
        names.update(dict.fromkeys(_LOCATOR_KEY_ALIASES))  # testid, selector: the other names a target takes
    return names


def _unknown_names(table: dict[str, object], model: type[BaseModel], where: list[str]) -> list[str]:
    """A sentence for every name in the file that Contexer does not read, with the nearest name it does.

    A misspelt name was dropped without a word: ``[apps]``, ``rest`` for ``reset`` and ``[login]`` for
    ``[auth]`` all gave "Ready", and a replay that never reset and never signed in. The steps and
    expectations under ``[auth]`` are checked here, by their names, and not by their models
    (verification/checks.py): the same models read what a model drafts, where an extra field is dropped.
    Only names are said, never a value: under ``[auth]`` a value can be a password.
    """
    known = _read_names(model)
    said: list[str] = []
    listed = False
    for name, value in table.items():
        if name in known:
            inner = known[name]
            for index, item in enumerate(value if isinstance(value, list) else [value]):
                if inner is not None and isinstance(item, dict):
                    said += _unknown_names(item, inner, [*where, name, *([str(index)] if isinstance(value, list) else [])])
            continue
        near = _ALSO_CALLED.get(name)
        if near not in known:
            near = next(iter(difflib.get_close_matches(name, list(known), n=1)), None)
        # A name that is right one table down, or under another section, is said before a guess at the spelling:
        # `[agents] max_steps` belongs to one agent's table, and `[limits] max_usd` (the flag's name) to `[agents]`.
        # Another section is not said for a name inside a step or an expectation: a step's `model` is not `[agent] model`.
        below = ", ".join(inner_name for inner_name, inner in known.items() if inner and name in inner.model_fields)
        elsewhere = " or ".join(
            f"[{section}] {name}"
            for section, inner in _read_names(ProjectConfig).items()
            if inner and name in inner.model_fields and model.__module__ == __name__
        )
        if not where and isinstance(value, dict):
            hint = f"did you mean [{near}]?" if near else "the sections are " + ", ".join(f"[{section}]" for section in known)
            said.append(f"[{name}] is not a section; {hint}")
            continue
        if not where:
            hint = f"did you mean {elsewhere}?" if elsewhere else "put it under the section it belongs to"
            said.append(f"{name} is outside any section; {hint}")
            continue
        if below:
            hint = f"; it is a setting of the tables under it ({below})"
        elif elsewhere or near:
            hint = f"; did you mean {elsewhere or near}?"
        else:  # nothing to point at: the names there are, said once for the table
            hint = "" if listed else "; the settings there are " + ", ".join(model.model_fields)
            listed = True
        said.append(f"[{where[0]}] {'.'.join([*where[1:], name])} is not a setting{hint}")
    return said


def _problems(exc: ValidationError) -> str:
    """What is wrong, in the file's own words: ``[app] host: ...``.

    The library's text names its own classes and links to its documentation. It also quotes the value
    it was given, and under ``[auth]`` that value can be a password, so nothing there is quoted.
    """
    said: list[str] = []
    for error in exc.errors()[:5]:
        where = [str(part) for part in error["loc"]]
        name = f"[{where[0]}] {'.'.join(where[1:])}".strip() if where else "the file"
        why = str(error["msg"]).removeprefix("Value error, ")
        why = why[0].lower() + why[1:] if why else "is not valid"
        given = error.get("input")
        quotable = isinstance(given, (str, int, float, bool)) and len(str(given)) <= 60 and where[:1] != ["auth"]
        if isinstance(given, str) and "://" in given:
            given = without_credentials(given)
        said.append(f"{name}: {why}" + (f" (it is {given!r})" if quotable else ""))
    more = len(exc.errors()) - len(said)
    return "; ".join(said) + (f"; and {more} more" if more > 0 else "")


def prove_notes(project_dir: str | Path) -> bool:
    """Whether the review may run a unit test a model wrote for a note. Off when the file cannot be read: nothing is run on a guess."""
    try:
        return load_project_config(project_dir).review.prove_notes
    except ProjectConfigError:
        return False


def repair_notes(project_dir: str | Path) -> bool:
    """Whether a note only a model stands behind may start a repair. Off when the file cannot be read: no turn is spent on a guess."""
    try:
        return load_project_config(project_dir).review.repair_notes
    except ProjectConfigError:
        return False


def double_click(project_dir: str | Path) -> bool:
    """Whether a passed check may be replayed with a double click on its save button. Off when the file cannot be read."""
    try:
        return load_project_config(project_dir).review.double_click
    except ProjectConfigError:
        return False


def dependency_lookup(project_dir: str | Path) -> bool:
    """Whether the review may ask a package registry about added packages. Off when the file cannot be read: nothing is sent on a guess."""
    try:
        return load_project_config(project_dir).review.dependency_lookup
    except ProjectConfigError:
        return False
