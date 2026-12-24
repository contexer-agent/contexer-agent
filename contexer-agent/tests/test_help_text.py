"""Every command's `--help` shows the names in square brackets its text has (#331).

Help is Rich markup, in which `[hook]` is a style: without a backslash it is dropped and the sentence reads
"Default:  max_blocks".
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from contexer.cli import app

# `[app]`, `[[app.services]]`, `[agents.<name>]`, once the backslashes that keep them are taken out.
_NAME = re.compile(r"\[\[?[a-z][\w.<>-]*\]\]?")


def _commands(command: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Any]]:
    yield path, command
    for name, sub in getattr(command, "commands", {}).items():
        yield from _commands(sub, (*path, name))


COMMANDS = dict(_commands(typer.main.get_command(app)))


def _written(command: Any) -> set[str]:
    texts = [command.help or "", *(getattr(param, "help", None) or "" for param in command.params)]
    return {name for text in texts for name in _NAME.findall(text.replace("\\[", "["))}


def _shown(path: tuple[str, ...]) -> str:
    result = CliRunner().invoke(app, [*path, "--help"], env={"COLUMNS": "200", "TERM": "dumb"})
    assert result.exit_code == 0, result.output
    return re.sub(r"\x1b\[[0-9;]*m|[\s│|]", "", result.output)  # a line may break anywhere, inside a table's frame


@pytest.mark.parametrize("path", COMMANDS, ids=lambda path: " ".join(path) or "contexer")
def test_help_shows_every_name_in_brackets(path: tuple[str, ...]) -> None:
    shown = _shown(path)
    assert {name for name in _written(COMMANDS[path]) if name not in shown} == set()


def test_the_test_sees_names_to_look_for() -> None:
    found = set().union(*(_written(command) for command in COMMANDS.values()))
    assert {"[hook]", "[agent]", "[[app.services]]", "[agents.<name>]"} <= found
