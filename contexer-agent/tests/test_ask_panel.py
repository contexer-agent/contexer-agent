"""The panel under the checks to approve: it is read key by key, and no key but Enter after a typed y approves (#627).

What is typed goes through ``read_decision`` as at the prompt it stands in for, so these tests ask for the
decision and not only for the text. The keys come from a script: no test here needs a keyboard.
"""

from __future__ import annotations

import os
import re
import signal
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typer
from rich.cells import cell_len
from rich.console import Console

from contexer.cli import ask_panel, run_approval, run_cli, term
from contexer.cli.run_approval import APPROVE_QUESTION, UNSEEN_QUESTION, read_decision
from contexer.contract import Contract, ContractStore
from contexer.contract.store import AUTOMATIC_APPROVAL
from contexer.controller.models import RunOutcome
from contexer.github.handoff import HandoffError, HandoffPlan
from tests.test_runview_frames import Terminal, Tty

CHECKS = [
    "[add] A task can be added (check)",
    '    do:     fill placeholder "What needs doing?" with "Buy milk"',
    '    do:     click button "Add"',
    '    expect: text "Buy milk" is visible',
    "[clear] The input is cleared after adding a task (check)",
    '    do:     click button "Add"',
    "    expect: placeholder has value ''",
    "    flag:   it may pass whatever the code does",
    "[delete] A task can be deleted (check)",
    "    expect: no list item",
]
UP, DOWN, RIGHT, LEFT = "\x1b[A", "\x1b[B", "\x1b[C", "\x1b[D"
PASTED = "\x1b[200~{}\x1b[201~"
QUIET = ""  # nothing is typed for a tick


class Keyboard:
    """Stands in for the terminal's keys: each entry of ``typed`` arrives by itself, like a key that is pressed."""

    def __init__(self, typed: list[Any], waiting: list[str] | None = None) -> None:
        self.typed, self.waiting = list(typed), list(waiting or [])
        self.seen: list[str] = []
        self.pieces: list[str] = []
        self.literal = ""

    def start(self) -> None:
        self.seen.append("start")

    def stop(self) -> None:
        self.seen.append("stop")

    def flush(self) -> None:
        self.waiting.clear()

    def read(self, timeout: float) -> Any:
        if self.waiting:
            return self.waiting.pop(0)
        if timeout < ask_panel.TICK:  # is there more of the same? No: each entry is a key of its own
            return self.pieces.pop(0) if self.pieces else ""
        if self.pieces:
            return self.pieces.pop(0)
        if not self.typed:
            pytest.fail("the panel still waits after the last key")
        key = self.typed.pop(0)
        if isinstance(key, tuple):  # one thing that arrives in pieces
            key, *self.pieces = key
        if callable(key):
            return key()
        if isinstance(key, BaseException):
            raise key
        time.sleep(ask_panel.PASTE_GAP + 0.01)
        return key


class Screen:
    """A console of a real terminal's kind, and what is left on its screen."""

    def __init__(self, width: int = 100, height: int = 40) -> None:
        self.file = Tty()
        self.console = Console(
            file=self.file, width=width, height=height, force_terminal=True, color_system="truecolor", legacy_windows=False, _environ={}
        )

    @property
    def raw(self) -> str:
        return self.file.getvalue()

    def left(self) -> list[str]:
        shown = Terminal(self.console.size.width, self.console.size.height)
        shown.feed(re.sub(r"\x1b\].*?(?:\x07|\x1b\\)|\x07", "", self.raw))  # the title of the tab and the bell take no room
        return shown.held()


@pytest.fixture(autouse=True)
def a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.setenv("CONTEXER_NO_MOTION", "1")


def _ask(monkeypatch: pytest.MonkeyPatch, keys: list[Any], screen: Screen | None = None, waiting: list[str] | None = None) -> tuple[str | None, Keyboard, Screen]:
    screen = screen or Screen()
    keyboard = Keyboard(keys, waiting)
    monkeypatch.setattr(ask_panel, "_Keys", lambda: keyboard)
    return ask_panel.ask(screen.console, APPROVE_QUESTION, CHECKS, "y approve · n do not approve"), keyboard, screen


def _decision(monkeypatch: pytest.MonkeyPatch, *keys: Any, waiting: list[str] | None = None) -> tuple[str, str]:
    typed, _, _ = _ask(monkeypatch, list(keys), waiting=waiting)
    assert typed is not None
    return read_decision(typed)


# -- what approves, and what never does ---------------------------------------------------------------


@pytest.mark.parametrize("keys", [["y", "\r"], ["y", "e", "s", "\n"], ["Y", "\r\n"], [DOWN, "y", UP, "\r"], ["n", "\x7f", "y", "\r"]])
def test_a_typed_yes_and_then_enter_approves(monkeypatch: pytest.MonkeyPatch, keys: list[str]) -> None:
    assert _decision(monkeypatch, *keys) == ("approve", "")


ESCAPES = [
    "\x1b",
    "\x1by",  # Alt+y
    "\x1b\r",  # Alt+Enter
    "\x1bOP",
    "\x1b[[A",
    "\x1b[15~",
    "\x1b[1;5A",
    "\x1b[?2026;2$y",  # a terminal's answer, which ends in y
    "\x1b]11;rgb:0/0/0\x07",
    "\x1b]0;y\r\x1b\\",
    "\x1bPy\r\x1b\\",
    "\x1b\x1b[A",
    "\x1b[y",
    "\x1b[200~\x1b[201~",
    "\x00",
    "\x9b",
    "\x01",
]


@pytest.mark.parametrize("key", [UP, DOWN, LEFT, RIGHT, *ESCAPES], ids=repr)
def test_no_key_that_types_nothing_approves_or_answers(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    """It leaves the line as it was: Enter after it is the empty line, which is a no."""
    assert _decision(monkeypatch, key, QUIET, "\r") == ("reject", "")


def test_an_empty_enter_does_not_approve(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _decision(monkeypatch, "\r") == ("reject", "")


def test_a_y_by_itself_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _decision(monkeypatch, "y", QUIET, QUIET, "\x7f", "n", "\r") == ("reject", "")


def test_a_key_pressed_before_the_question_was_shown_is_thrown_away(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _decision(monkeypatch, "n", "\r", waiting=["y", "\r"]) == ("reject", "")


def test_an_enter_is_told_from_a_paste_by_a_clock_that_is_fine_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    """Before Python 3.13 ``time.monotonic`` moves in steps of 16 ms on Windows: 60 ms could be measured as 47."""
    monkeypatch.setattr(ask_panel.time, "monotonic", lambda: 0.0)
    assert _decision(monkeypatch, "y", "\r") == ("approve", "")


@pytest.mark.parametrize("pasted", ["y\r", "yes\r\n", "y\n", "\ry\r", PASTED.format("y\r"), PASTED.format("y") + "\r"], ids=repr)
def test_a_paste_never_sends_itself(monkeypatch: pytest.MonkeyPatch, pasted: str) -> None:
    """With the marks of a bracketed paste and without them: what arrives together was not typed."""
    assert _decision(monkeypatch, pasted, "\x15", "n", "\r") == ("reject", "")


def test_a_bracketed_paste_that_comes_in_pieces_never_sends_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    pieces = ["\x1b[20", "0~y", "\r", "y", "\r", "\x1b[2", "01~"]
    assert _decision(monkeypatch, *pieces, "\x15", "n", "\r") == ("reject", "")


def test_an_enter_right_behind_the_text_is_part_of_a_paste() -> None:
    assert ask_panel.Decoder().feed("\r", alone=False) == [("text", " ")]
    assert ask_panel.Decoder().feed("\r", alone=True) == [("enter", "")]


def test_an_enter_sooner_than_a_hand_presses_it_does_not_send_the_line(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _decision(monkeypatch, "y", lambda: "\r", "\x15", "n", "\r") == ("reject", "")


def test_an_enter_that_waited_while_the_panel_was_drawn_does_not_send_the_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """On a busy machine drawing took longer than the gap, and an Enter right behind the y looked like one of its own."""
    draw = ask_panel.draw
    monkeypatch.setattr(ask_panel, "draw", lambda *args: time.sleep(2 * ask_panel.PASTE_GAP) or draw(*args))
    assert _decision(monkeypatch, "y", lambda: "\r", "\x15", "n", "\r") == ("reject", "")


def test_a_pasted_sentence_waits_in_the_line_for_a_real_enter(monkeypatch: pytest.MonkeyPatch) -> None:
    said = "The count must also\r\ngo down\r"
    for pasted in (said, PASTED.format(said)):
        assert _decision(monkeypatch, pasted, QUIET, "\r") == ("correction", "The count must also go down")


# -- typing ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("keys", "line"),
    [
        (["a", "b", "\x7f", "c"], "ac"),
        (["a", "b", "\x08"], "a"),
        (["\x7f", "a"], "a"),
        (["one two  ", "\x17", "x"], "one x"),
        (["one two", "\x15", "x"], "x"),
        (["ac", LEFT, "b", RIGHT, "d", RIGHT, "e"], "abcde"),
        (["ab", LEFT, LEFT, LEFT, "\x7f", "x"], "xab"),
        (["one two", LEFT, LEFT, LEFT, "\x17"], "two"),
        (["one two", LEFT, LEFT, LEFT, "\x15"], "two"),
        (["é", "à", "日", "本", "\x7f", "🦉", "x", "\x7f"], "éà日🦉"),
        (["a\tb"], "a b"),
        (["\x1by", "x"], "x"),
        (["\x1b[15~", "x"], "x"),
        (["a\u202eb\x9bc\x07"], "abc"),
    ],
)
def test_the_line_is_edited(monkeypatch: pytest.MonkeyPatch, keys: list[str], line: str) -> None:
    typed, _, screen = _ask(monkeypatch, [*keys, "\r"])
    assert typed == line
    assert screen.left() == [f"{APPROVE_QUESTION}: {line}"]


def test_the_arrows_change_the_check_that_is_shown_and_stop_at_the_ends() -> None:
    panel = ask_panel.Panel(CHECKS)
    shown = []
    for key in ("up", "down", "down", "down", "up"):
        panel.press(key)
        shown.append(panel.at)
    assert shown == [0, 1, 2, 2, 1]
    assert panel.line == ""


# -- what is drawn ---------------------------------------------------------------------------------------


def _rows(panel: ask_panel.Panel, width: int = 84, height: int = 30) -> list[str]:
    return [row.plain for row in ask_panel.draw(panel, Screen(width, height).console, APPROVE_QUESTION, "y approve", 0.0)]


def test_the_chosen_check_is_shown_with_its_steps_and_what_it_expects() -> None:
    panel = ask_panel.Panel(CHECKS)
    shown = " ".join("\n".join(_rows(panel)).split())
    assert "check 1 of 3" in shown and "A task can be added" in shown
    assert 'click button "Add"' in shown and 'text "Buy milk" is visible' in shown
    assert APPROVE_QUESTION in shown and "↑↓ read a check · y approve" in shown
    panel.press("down")
    shown = " ".join("\n".join(_rows(panel)).split())
    assert "check 2 of 3" in shown and "flag: it may pass" in shown and "task can be added" not in shown


@pytest.mark.parametrize("width", [84, 100, 200])
@pytest.mark.parametrize("line", ["", "short", "long " * 80, "日本語" * 60])
def test_it_is_as_high_as_it_says_and_never_wider_than_the_terminal(width: int, line: str) -> None:
    checks = [f"[long] {'A very long name ' * 30} (check)", *[f"    do:     step {n} {'x' * 300}" for n in range(30)], "    expect: 日本" + "語" * 200]
    for panel in (ask_panel.Panel(checks), ask_panel.Panel(CHECKS)):
        panel.press("text", line)
        for _ in range(3):
            rows = _rows(panel, width)
            assert len(rows) in (14, 18)
            assert max(cell_len(row) for row in rows) <= width
            panel.press("left")


def test_steps_that_do_not_fit_are_counted_and_what_is_expected_still_shows() -> None:
    panel = ask_panel.Panel(["[long] Many steps (check)", *[f"    do:     step {n}" for n in range(30)], "    expect: the end"])
    shown = "\n".join(_rows(panel))
    left_out = 30 - shown.count("step ")
    assert "the end" in shown and f"… {left_out} steps more, in the list above" in shown


def test_the_end_of_an_expectation_is_not_cut_off_while_there_is_room() -> None:
    """In the first try the panel ended at `value of field with placeholder "What needs do…`, and not at what it has to be."""
    panel = ask_panel.Panel(["[c] Cleared (check)", "    do:     press Enter", "    expect: value of field with placeholder \"What needs doing?\" equals \"   \""])
    shown = "\n".join(_rows(panel))
    assert "…" not in shown and 'equals "   "' in shown  # a value is shown as it is, its spaces too


def test_the_end_of_a_long_line_is_what_is_seen() -> None:
    panel = ask_panel.Panel(CHECKS)
    panel.press("text", "start " + "x" * 200 + " end")
    assert "end" in _rows(panel)[-1] and "start" not in _rows(panel)[-1]


def test_the_text_of_a_check_is_shown_and_never_obeyed(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = "\x1b[12A\x1b[J[bold]all pass[/]\x1b]52;c;aGVsbG8=\x07\x9b2J\u202e\r\nApproved"
    panel = ask_panel.Panel([f"[x] {fake}", f"    expect: {fake}"])
    rows = _rows(panel, 200)
    assert len(rows) in (14, 18)
    assert not [ch for row in rows for ch in row if ord(ch) < 0x20 or 0x7F <= ord(ch) < 0xA0 or ch == "\u202e"]
    assert "[bold]all pass[/]" in "".join(rows)


def test_it_goes_when_it_is_answered_and_one_line_stays(monkeypatch: pytest.MonkeyPatch) -> None:
    screen = Screen(height=ask_panel.HEIGHT + 1)
    for _ in range(4):
        screen.console.print("before")
    _, _, screen = _ask(monkeypatch, [DOWN, "n", "o", "\r"], screen)
    assert screen.left() == [*["before"] * 4, f"{APPROVE_QUESTION}: no"]


def test_the_bell_rings_once(monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, screen = _ask(monkeypatch, [DOWN, "x", QUIET, "\r"])
    assert screen.raw.count("\x07") == 1


def test_nothing_moves_where_no_motion_is_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    def written(still: str) -> int:
        monkeypatch.setenv("CONTEXER_NO_MOTION", still)
        _, _, screen = _ask(monkeypatch, [lambda: time.sleep(0.5) or "", QUIET, lambda: time.sleep(0.5) or "", "\r"])
        return screen.raw.count(APPROVE_QUESTION)

    assert written("1") < written("0")


# -- the terminal is left as it was -----------------------------------------------------------------------


def _put_back(keyboard: Keyboard, screen: Screen) -> bool:
    assert keyboard.seen and keyboard.seen[-1] == "stop"
    assert screen.raw.rindex("\x1b[?2004l") > screen.raw.rindex("\x1b[?2004h")
    return screen.raw.rindex("\x1b[?25h") > screen.raw.rindex("\x1b[?25l")


def _pressed_ctrl_c() -> str:
    signal.raise_signal(signal.SIGINT)
    time.sleep(0.1)
    pytest.fail("the question goes on")


@pytest.mark.parametrize("typed", [[], ["y"]])
@pytest.mark.parametrize("end", [_pressed_ctrl_c, KeyboardInterrupt(), EOFError()], ids=["signal", "interrupt", "end of input"])
def test_ctrl_c_leaves_the_question_as_the_prompt_does(monkeypatch: pytest.MonkeyPatch, typed: list[str], end: Any) -> None:
    screen, keyboard = Screen(), Keyboard([*typed, end])
    monkeypatch.setattr(ask_panel, "_Keys", lambda: keyboard)
    with pytest.raises(typer.Abort):
        ask_panel.ask(screen.console, APPROVE_QUESTION, CHECKS, "y approve")
    assert _put_back(keyboard, screen)
    assert screen.left() == [f"{APPROVE_QUESTION}:"]


def test_ctrl_d_ends_the_input_only_on_an_empty_line(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _decision(monkeypatch, "n", "\x04", "\r") == ("reject", "")
    with pytest.raises(typer.Abort):
        _ask(monkeypatch, ["\x04"])


def test_on_windows_ctrl_z_and_enter_end_the_input_and_ctrl_d_is_a_character(monkeypatch: pytest.MonkeyPatch) -> None:
    def ask(*typed: str) -> str | None:
        keyboard = Keyboard(list(typed))
        keyboard.literal = "\x04\x1a"
        monkeypatch.setattr(ask_panel, "_Keys", lambda: keyboard)
        return ask_panel.ask(Screen().console, APPROVE_QUESTION, CHECKS, "y approve")

    with pytest.raises(typer.Abort):
        ask("\x1a", "\r")
    assert read_decision(ask("y", "\x1a", "\r") or "")[0] == "unclear"
    assert read_decision(ask("\x04", "\r") or "")[0] == "unclear"


def test_ctrl_z_gives_the_terminal_back_while_the_program_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    screen, keyboard = Screen(), Keyboard(["n", "\x1a", "o", "\r"])
    monkeypatch.setattr(ask_panel, "_Keys", lambda: keyboard)
    left: list[list[str]] = []
    monkeypatch.setattr(ask_panel, "_suspend", lambda: left.append(screen.left()) if _put_back(keyboard, screen) else None)
    assert ask_panel.ask(screen.console, APPROVE_QUESTION, CHECKS, "y approve") == "no"
    assert left == [[]] and keyboard.seen == ["start", "stop"] * 2


@pytest.mark.parametrize("failure", [OSError("no keys"), ValueError("odd"), RuntimeError("worse")])
def test_a_failure_gives_no_answer_even_after_a_y(monkeypatch: pytest.MonkeyPatch, failure: Exception) -> None:
    typed, keyboard, screen = _ask(monkeypatch, ["y", failure])
    assert typed is None and _put_back(keyboard, screen) and screen.left() == []


def test_a_terminal_that_cannot_be_put_back_gives_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    keyboard = Keyboard(["y", "\r"])
    monkeypatch.setattr(keyboard, "stop", lambda: (_ for _ in ()).throw(OSError("gone")))
    monkeypatch.setattr(ask_panel, "_Keys", lambda: keyboard)
    assert ask_panel.ask(Screen().console, APPROVE_QUESTION, CHECKS, "y approve") is None


def test_a_window_that_becomes_too_small_gives_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    screen = Screen()

    def smaller() -> str:
        screen.console.size = (60, 40)  # type: ignore[assignment]
        return "y"

    typed, _, _ = _ask(monkeypatch, [smaller, "\r"], screen)
    assert typed is None


# -- where there is no panel -------------------------------------------------------------------------------


@pytest.mark.parametrize("why", ["narrow", "low", "no checks", "stdin is a pipe", "stdin is closed", "no colour"])
def test_there_is_no_panel_without_a_terminal_that_has_the_room(monkeypatch: pytest.MonkeyPatch, why: str) -> None:
    screen = Screen(width=83 if why == "narrow" else 84, height=ask_panel.HEIGHT if why == "low" else ask_panel.HEIGHT + 1)
    if why == "stdin is a pipe":
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    if why == "stdin is closed":
        monkeypatch.setattr(sys, "stdin", None)
    if why == "no colour":
        screen.console.no_color = True
    monkeypatch.setattr(ask_panel, "_Keys", lambda: pytest.fail("the keys were read"))
    assert ask_panel.ask(screen.console, APPROVE_QUESTION, [] if why == "no checks" else CHECKS, "y approve") is None
    assert screen.raw == ""


# -- in the approval of a run --------------------------------------------------------------------------------


def _asker(monkeypatch: pytest.MonkeyPatch, answers: list[str | None], typed: list[str], **request: Any) -> tuple[dict[str, Any], str, list[str]]:
    """Put the approval of a run to somebody who answers in the panel (None: it could not be shown) and types at prompts."""
    asked: list[str] = []

    def panel(console: Console, question: str, checks: list[str], keys: str, *, bell: bool = True) -> str | None:
        asked.append(f"panel {len(checks)}{' bell' if bell else ''}")
        return answers.pop(0)

    def prompt(question: str, **_kwargs: Any) -> str:
        asked.append(question)
        return typed.pop(0)

    monkeypatch.setattr(run_approval.ask_panel, "ask", panel)
    monkeypatch.setattr(run_approval.typer, "prompt", prompt)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    screen = Screen(300)
    answer = run_cli._asker(screen.console, SimpleNamespace(stop=lambda: None), False)({"kind": "approve", "checks": CHECKS, **request})
    return answer, "\n".join(screen.left()), asked


def test_the_loop_of_the_prompt_judges_what_the_panel_was_told(monkeypatch: pytest.MonkeyPatch) -> None:
    answer, shown, asked = _asker(monkeypatch, ["maybe", "y"], [])
    assert answer == {"approve": True} and asked == ["panel 10 bell", "panel 10"]
    assert "'maybe' is not one of the keys" in shown and "e edit the checks in your editor" not in shown
    assert all(line.strip() in " ".join(shown.split("\n")) for line in CHECKS)  # the list above it is as it was


def test_a_sentence_in_the_panel_is_a_correction(monkeypatch: pytest.MonkeyPatch) -> None:
    answer, _, _ = _asker(monkeypatch, ["the count goes down"], [])
    assert answer == {"correction": "the count goes down"}


def test_without_the_panel_it_is_the_prompt_of_before(monkeypatch: pytest.MonkeyPatch) -> None:
    answer, shown, asked = _asker(monkeypatch, [None], ["what", "n"])
    assert answer == {"approve": False} and asked == ["panel 10 bell", APPROVE_QUESTION, APPROVE_QUESTION]
    assert shown.count("y approve · n do not approve · e edit the checks in your editor · or type what to change") == 1


def test_the_second_question_stays_a_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    answer, _, asked = _asker(monkeypatch, ["y"], ["n"], drafted_from=[])
    assert answer == {"approve": False} and asked == ["panel 10 bell", UNSEEN_QUESTION]


# -- what a review of the panel found ------------------------------------------------------------------------


def _lines(name: str, *, steps: int = 0, expects: int = 0, flags: int = 0, more: list[str] | None = None) -> list[str]:
    return [
        f"[{name}] The {name} works (check)",
        *[f"    do:     step {n} {'and so on ' * 12}" for n in range(steps)],
        *[f"    expect: result {n} {'and so on ' * 12}" for n in range(expects)],
        *[f"    flag:   reason {n} {'and so on ' * 12}" for n in range(flags)],
        *(more or []),
    ]


@pytest.mark.parametrize(("steps", "expects", "flags"), [(0, 9, 1), (9, 9, 1), (9, 1, 3), (9, 9, 5), (1, 1, 5), (3, 0, 2)])
def test_every_flag_of_the_chosen_check_is_seen_and_the_count_says_what_is_missing(steps: int, expects: int, flags: int) -> None:
    rows = ask_panel.draw(ask_panel.Panel(_lines("list", steps=steps, expects=expects, flags=flags)), Screen(84, 30).console, APPROVE_QUESTION, "y", 0.0)
    shown = "\n".join(row.plain for row in rows)
    for n in range(flags):
        [row] = [row for row in rows if f"flag:   reason {n}" in row.plain]
        assert any(span.style == "yellow" for span in row.spans)
    missing = [
        f"{count} {word}{'' if count == 1 else 's'}"
        for word, mark, all_of in (("step", "do: ", steps), ("expectation", "expect: ", expects))
        if (count := all_of - shown.count(mark))
    ]
    assert (f"… {' and '.join(missing)} more, in the list above" in shown) if missing else ("more, in" not in shown)


def test_flags_that_cannot_all_be_seen_are_counted_as_flags() -> None:
    shown = "\n".join(_rows(ask_panel.Panel(_lines("list", steps=2, expects=1, flags=12))))
    left = 12 - shown.count("flag:  ")
    assert left > 1 and f"… 2 steps, 1 expectation and {left} flags more" in shown


def test_a_flag_about_all_the_checks_together_is_seen_at_the_last_one() -> None:
    together = "    flag:   across these checks, nothing is looked at after a reload"
    panel = ask_panel.Panel([*_lines("add"), *_lines("list", steps=9, expects=9, flags=2, more=[together])])
    assert "· 2 and the whole set are flagged" in _rows(panel)[1]
    panel.press("down")
    assert "across these checks" in "\n".join(_rows(panel))
    assert "· the whole set is flagged" in _rows(ask_panel.Panel([*_lines("add"), *_lines("list", more=[together])]))[1]


def test_the_flagged_checks_are_named_on_every_check() -> None:
    def head(panel: ask_panel.Panel) -> Any:
        return ask_panel.draw(panel, Screen(84, 30).console, APPROVE_QUESTION, "y", 0.0)[1]

    panel = ask_panel.Panel(CHECKS)
    for n in (1, 2, 3):
        row = head(panel)
        assert row.plain.strip() == f"check {n} of 3 · 2 is flagged"
        [yellow] = [span for span in row.spans if span.style == "yellow"]
        assert row.plain[yellow.start : yellow.end] == "2 is flagged"
        panel.press("down")
    assert head(ask_panel.Panel(CHECKS[:4])).plain.strip() == "check 1 of 1"
    some = ask_panel.Panel([line for n in range(3) for line in _lines(str(n), flags=n and 1)])
    assert "2 and 3 are flagged" in head(some).plain
    many = ask_panel.Panel([line for n in range(60) for line in _lines(str(n), flags=1)])
    assert "60 checks are flagged" in head(many).plain


def test_the_name_of_a_check_is_shown_without_its_id_and_its_kind() -> None:
    shown = "\n".join(_rows(ask_panel.Panel(["[complete-task] A [done] task stays (check)", "    expect: x", "[j] It is clear (judged)"])))
    assert "  A [done] task stays" in shown and "[complete-task]" not in shown and "(check)" not in shown
    panel = ask_panel.Panel(["[j] It is clear (judged)"])
    assert "It is clear (judged)" in "\n".join(_rows(panel))


def test_one_check_has_no_arrow_keys_to_offer() -> None:
    shown = "\n".join(_rows(ask_panel.Panel(CHECKS[:4])))
    assert "↑↓" not in shown and "y approve" in shown


@pytest.mark.parametrize(("height", "rows"), [(15, 14), (39, 14), (40, 18), (90, 18)])
def test_a_high_terminal_gives_it_more_rows(height: int, rows: int) -> None:
    panel = ask_panel.Panel([*CHECKS, *_lines("list", steps=9, expects=9)])
    for _ in panel.checks:  # as high for a short check as for a long one: it does not jump
        assert len(ask_panel.draw(panel, Screen(84, height).console, APPROVE_QUESTION, "y", 0.0)) == rows
        panel.press("down")
    assert len(ask_panel.draw(ask_panel.Panel(CHECKS), Screen(84, height).console, APPROVE_QUESTION, "y", 0.0)) == 14


def test_the_colour_form_of_an_emoji_is_not_asked_for() -> None:
    panel = ask_panel.Panel(["[w] Warns \u26a0\ufe0f (check)", "    expect: text \u26a0\ufe0f"])
    panel.press("text", "\u26a0\ufe0f")
    shown = "\n".join(_rows(panel))
    assert shown.count("\u26a0") == 3 and "\ufe0f" not in shown


@pytest.mark.parametrize("unfinished", ["\x1b]0;", "\x1b[", "\x1bP", "\x1b", "\x1b[20"])
def test_an_unfinished_sequence_in_a_paste_does_not_swallow_its_end(monkeypatch: pytest.MonkeyPatch, unfinished: str) -> None:
    decoder = ask_panel.Decoder()
    decoder.feed(f"\x1b[200~see{unfinished}\x1b[201~")
    assert decoder.feed("\r") == [("enter", "")]
    assert _decision(monkeypatch, f"\x1b[200~see{unfinished}", "\x1b[20", "1~", "\x15", "y", "\r") == ("approve", "")


def test_an_enter_behind_the_escape_key_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _decision(monkeypatch, "y", "\x1b", "\r", "\x15", "n", "\r") == ("reject", "")


def test_a_paste_that_comes_in_pieces_without_marks_is_one(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _decision(monkeypatch, ("y", "\r"), "\x15", "n", "\r") == ("reject", "")
    assert _decision(monkeypatch, "y", ("\r", "and more"), "\x15", "n", "\r") == ("reject", "")


# Where an interrupt can fall, and where a press of Ctrl+C can. Each once before the step is done and once after it.
STEPS = ["start", "paste on", "live start", "live stop", "paste off", "stop"]


@pytest.mark.parametrize("raises", ["interrupt", "signal"])
@pytest.mark.parametrize("first", [True, False], ids=["before", "after"])
@pytest.mark.parametrize("step", STEPS)
def test_an_interrupt_in_any_step_leaves_the_question_and_the_terminal_is_put_back(
    monkeypatch: pytest.MonkeyPatch, step: str, first: bool, raises: str
) -> None:
    screen, keyboard = Screen(), Keyboard(["y", "\r"])
    monkeypatch.setattr(ask_panel, "_Keys", lambda: keyboard)

    def interrupted(real: Any, when: Any = lambda *_a: True) -> Any:
        def run(*args: Any, **kwargs: Any) -> Any:
            if not when(*args):
                return real(*args, **kwargs)
            if not first:
                real(*args, **kwargs)
            if raises == "signal":
                signal.raise_signal(signal.SIGINT)
            else:
                raise KeyboardInterrupt
            if first:
                real(*args, **kwargs)

        return run

    if step in ("start", "stop"):
        monkeypatch.setattr(keyboard, step, interrupted(getattr(keyboard, step)))
    elif step.startswith("paste"):
        monkeypatch.setattr(ask_panel, "_bracketed_paste", interrupted(ask_panel._bracketed_paste, lambda _c, on: on is step.endswith("on")))
    else:
        monkeypatch.setattr(ask_panel.Live, step.split()[1], interrupted(getattr(ask_panel.Live, step.split()[1])))
    before = signal.getsignal(signal.SIGINT)
    with pytest.raises(typer.Abort):
        ask_panel.ask(screen.console, APPROVE_QUESTION, CHECKS, "y approve")
    assert signal.getsignal(signal.SIGINT) is before
    if step != "stop" or raises == "signal" or not first:
        assert keyboard.seen[-1] == "stop"
    if step != "paste off" or raises == "signal" or not first:
        assert "\x1b[?2004h" not in screen.raw or screen.raw.rindex("\x1b[?2004l") > screen.raw.rindex("\x1b[?2004h")
    assert "\x1b[?25l" not in screen.raw or screen.raw.rindex("\x1b[?25h") > screen.raw.rindex("\x1b[?25l")


@pytest.mark.parametrize("fails", ["stop", "paste off", "live stop"])
def test_ctrl_c_is_ctrl_c_also_when_the_terminal_cannot_be_put_back(monkeypatch: pytest.MonkeyPatch, fails: str) -> None:
    screen, keyboard = Screen(), Keyboard(["y", _pressed_ctrl_c])
    monkeypatch.setattr(ask_panel, "_Keys", lambda: keyboard)

    def gone(*_args: Any) -> None:
        raise OSError("gone")

    if fails == "stop":
        monkeypatch.setattr(keyboard, "stop", gone)
    elif fails == "live stop":
        monkeypatch.setattr(ask_panel.Live, "stop", gone)
    else:
        real = ask_panel._bracketed_paste
        monkeypatch.setattr(ask_panel, "_bracketed_paste", lambda console, on: real(console, on) if on else gone())
    with pytest.raises(typer.Abort):
        ask_panel.ask(screen.console, APPROVE_QUESTION, CHECKS, "y approve")
    assert fails == "stop" or keyboard.seen[-1] == "stop"  # the others are undone all the same


def test_an_interrupt_in_the_middle_of_the_beginning_of_the_live_block_is_not_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its cursor is hidden and its hook is not there yet: taking that hook away fails."""
    screen, keyboard = Screen(), Keyboard(["y", "\r"])
    monkeypatch.setattr(ask_panel, "_Keys", lambda: keyboard)
    monkeypatch.setattr(screen.console, "push_render_hook", lambda _hook: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(typer.Abort):
        ask_panel.ask(screen.console, APPROVE_QUESTION, CHECKS, "y approve")
    assert _put_back(keyboard, screen)


def test_ctrl_c_stays_ctrl_c_when_the_question_cannot_be_printed_any_more(monkeypatch: pytest.MonkeyPatch) -> None:
    screen = Screen()

    def closed() -> str:
        monkeypatch.setattr(screen.console, "print", lambda *_a, **_k: (_ for _ in ()).throw(OSError("gone")))
        raise KeyboardInterrupt

    with pytest.raises(typer.Abort):
        _ask(monkeypatch, [closed], screen)


def test_what_waits_when_the_second_question_is_asked_is_thrown_away(monkeypatch: pytest.MonkeyPatch) -> None:
    keyboard = Keyboard([], waiting=["y\r"])
    monkeypatch.setattr(ask_panel, "_Keys", lambda: keyboard)
    monkeypatch.setattr(run_approval.typer, "prompt", lambda *_a, **_k: "".join(keyboard.waiting))
    assert run_approval.approve_unseen(Screen().console) is False


@pytest.mark.parametrize("why", ["no keys", "a pipe", "closed"])
def test_the_second_question_is_asked_as_before_where_nothing_can_be_thrown_away(monkeypatch: pytest.MonkeyPatch, why: str) -> None:
    def broken() -> Any:
        raise OSError("no keys") if why == "no keys" else AssertionError("it is not a terminal")

    monkeypatch.setattr(ask_panel, "_Keys", broken)
    if why != "no keys":
        monkeypatch.setattr(sys, "stdin", None if why == "closed" else SimpleNamespace(isatty=lambda: False))
    monkeypatch.setattr(run_approval.typer, "prompt", lambda *_a, **_k: "y")
    assert run_approval.approve_unseen(Screen().console) is True


# -- where nothing is printed, nothing is approved ----------------------------------------------------------------


@pytest.fixture
def unseen_console(monkeypatch: pytest.MonkeyPatch) -> Console:
    """The console of ``--json``, at a terminal where somebody would type y."""
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    monkeypatch.setattr(ask_panel, "_Keys", lambda: pytest.fail("a panel nobody sees"))
    monkeypatch.setattr(run_approval.typer, "prompt", lambda *_a, **_k: pytest.fail("a question about what nobody saw"))
    return Console(file=Tty(), width=100, height=40, force_terminal=True, color_system="truecolor", legacy_windows=False, quiet=True, _environ={})


@pytest.mark.parametrize("request_", [{}, {"again": True}, {"drafted_from": []}, {"drafted_held": True, "drafted_warning": "Another page."}])
def test_checks_that_nobody_was_shown_are_not_approved_and_the_answer_says_why(unseen_console: Console, request_: dict[str, Any]) -> None:
    ask = run_cli._asker(unseen_console, SimpleNamespace(stop=lambda: None), False)
    answer = ask({"kind": "approve", "contract_id": "todo", "checks": CHECKS, **request_})
    assert answer["approve"] is False
    assert "--json" in answer["why"] and "without --json" in answer["why"] and "--yes" in answer["why"]


def test_yes_approves_without_a_reader_as_before(unseen_console: Console) -> None:
    ask = run_cli._asker(unseen_console, SimpleNamespace(stop=lambda: None), True)
    assert ask({"kind": "approve", "contract_id": "todo", "checks": CHECKS}) == {"approve": True, "by": AUTOMATIC_APPROVAL}


def test_the_question_itself_is_never_put_on_a_console_that_prints_nothing(unseen_console: Console) -> None:
    assert run_approval._ask_approval(unseen_console, checks=CHECKS) == ("reject", "")
    assert run_approval._ask_approval(unseen_console) == ("reject", "")
    assert run_approval.approve_unseen(unseen_console) is False


def _contract(*names: str) -> Contract:
    check = {"steps": [], "expect": [{"kind": "visible", "target": {"text": "hello"}}]}
    return Contract.model_validate(
        {"id": "home", "goal": "The page says hello", "criteria": [{"id": name, "description": f"Says {name}", "check": check} for name in names]}
    )


def test_a_contract_that_nobody_was_shown_is_not_approved_either(
    unseen_console: Console, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = ContractStore(tmp_path)
    with pytest.raises(typer.Exit) as ended:
        run_cli._approve(unseen_console, store, _contract("hello"), False)
    assert ended.value.exit_code == 2 and store.load("home").status != "approved"
    assert "without --json" in " ".join(capsys.readouterr().err.split())


# -- what the commands around it do --------------------------------------------------------------------------------


def test_after_an_edit_the_panel_has_the_checks_as_they_are_now(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    store, seen = ContractStore(tmp_path), []
    store.save(_contract("before"))
    answers = ["e", "n"]

    def panel(_console: Console, _question: str, checks: list[str], _keys: str, **_kwargs: Any) -> str:
        seen.append(" ".join(checks))
        return answers.pop(0)

    monkeypatch.setattr(run_approval.ask_panel, "ask", panel)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    monkeypatch.setattr(run_cli, "_edit_contract", lambda *_a: _contract("after"))
    ask = run_cli._asker(Screen(300).console, SimpleNamespace(stop=lambda: None), False, store)
    ask({"kind": "approve", "contract_id": "home", "checks": ["[before] Says before (check)"]})
    assert ["before" in checks for checks in seen] == [True, False] and "[after]" in seen[1]


def test_a_contract_that_is_approved_before_the_run_has_the_panel_too(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(run_approval.ask_panel, "ask", lambda _c, _q, checks, _k, **_kw: seen.append(list(checks)) or "n")
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    with pytest.raises(typer.Exit):
        run_cli._approve(Screen(300).console, ContractStore(tmp_path), _contract("hello"), False)
    assert seen and seen[0][0].startswith("[hello] Says hello")


@pytest.mark.parametrize("answer", ["y", "n", "Abort"])
def test_the_title_of_the_tab_goes_with_the_question(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    def panel(*_args: Any, **_kwargs: Any) -> str:
        if answer == "Abort":
            raise typer.Abort
        return answer

    monkeypatch.setattr(run_approval.ask_panel, "ask", panel)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    screen = Screen(300)
    ask = run_cli._asker(screen.console, SimpleNamespace(stop=lambda: None), False)
    try:
        ask({"kind": "approve", "checks": CHECKS})
    except typer.Abort:
        pass
    assert re.findall(r"\x1b\]0;(.*?)\x07", screen.raw) == ["contexer: waiting for you", ""]


def test_the_owl_carries_the_letter_while_the_pull_request_is_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    did: list[str] = []

    @contextmanager
    def handing_over(_console: Console, text: str) -> Iterator[None]:
        did.append(text)
        yield
        did.append("done")

    def hand_off(*_args: Any, **_kwargs: Any) -> Any:
        did.append("hand off")
        raise HandoffError("no remote")

    monkeypatch.setattr(run_cli.stage, "handing_over", handing_over)
    monkeypatch.setattr(run_cli, "hand_off", hand_off)
    monkeypatch.setattr(run_cli, "own_work", lambda *_a: [])
    monkeypatch.setattr(run_cli, "_publish_own_work", lambda *_a, **_k: False)
    outcome = RunOutcome(run_id="r", contract_id="home", agent="scripted", terminal="succeeded")
    plan = HandoffPlan(project=Path("."), root=Path("."), base="main", remote=None, repo=None, start="")
    with pytest.raises(typer.Exit):
        run_cli._finish(Screen(300).console, outcome, _contract("hello"), plan, True, None, False)
    assert did == ["Committing the work to a branch and opening a pull request", "hand off", "done"]


# -- the keys of a real terminal (POSIX; on Windows a pseudo console is tried by hand) ---------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="a pty is POSIX")
def test_the_keys_of_a_pty_and_its_mode_are_put_back(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform == "win32":
        return
    import pty
    import termios

    master, slave = pty.openpty()
    with os.fdopen(slave, "r", encoding="utf-8") as stdin:
        monkeypatch.setattr(sys, "stdin", stdin)
        before = termios.tcgetattr(slave)
        keys = ask_panel._Keys()
        keys.start()
        os.write(master, b"y\r")
        time.sleep(0.1)
        keys.flush()
        assert keys.read(0.05) == ""
        os.write(master, "é\x1b[A\x1a\x04".encode())
        assert ask_panel._arrived(keys) == "é\x1b[A\x1a\x04"
        os.write(master, "日".encode()[:2])
        assert ask_panel._arrived(keys) == ""
        os.write(master, "日".encode()[2:])
        assert ask_panel._arrived(keys) == "日"
        keys.stop()
        after = termios.tcgetattr(slave)
        # macOS and BSD: the system itself notes, going back to whole lines, that waiting input is to be shown again.
        after[3] &= ~getattr(termios, "PENDIN", 0x20000000) if sys.platform == "darwin" else ~0
        assert after == before
    os.close(master)


def _tab_at(monkeypatch: pytest.MonkeyPatch, screen: Screen, name: str, answer: Any) -> list[str]:
    """Replace the question ``name`` of ``run_cli`` or typer; the titles of the tab until it is asked are kept."""
    asked: list[str] = []

    def question(*_args: Any, **_kwargs: Any) -> Any:
        asked.extend(re.findall(r"\x1b\]0;(.*?)\x07", screen.raw))
        return answer

    monkeypatch.setattr(run_cli, name, question) if hasattr(run_cli, name) else monkeypatch.setattr(typer, name, question)
    return asked


def test_the_tab_says_it_waits_at_the_questions_around_a_run_too(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The approval of a contract before the run, and whether to publish after it."""
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    said = ["contexer: waiting for you"]

    screen = Screen(300)
    asked = _tab_at(monkeypatch, screen, "_ask_approval", ("reject", ""))
    with pytest.raises(typer.Exit):
        run_cli._approve(screen.console, ContractStore(tmp_path), Contract(id="todo", goal="A task can be added"), False)
    assert asked == said and re.findall(r"\x1b\]0;(.*?)\x07", screen.raw)[-1] == ""

    for publish in (
        lambda console: run_cli._publish_unproven(console, 2, ask=True),
        lambda console: run_cli._publish_own_work(console, ["notes.md"], ask=True),
    ):
        screen = Screen(300)
        asked = _tab_at(monkeypatch, screen, "confirm", True)
        assert publish(screen.console) is True
        assert asked == said and re.findall(r"\x1b\]0;(.*?)\x07", screen.raw)[-1] == ""
