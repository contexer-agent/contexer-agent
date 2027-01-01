"""The question under the checks to approve, as a panel: the chosen check, the keys, and the line being typed (#627).

It decides nothing. It gives back the line that was typed when Enter is pressed, and ``run_approval.py`` judges
that line as it judges the line of a prompt. So a key by itself never approves. An Enter counts only when it
was pressed: one that arrives with other text, or right behind it, is part of a paste and becomes a space.

Where the panel cannot be shown, or anything fails while the keys are read, there is no answer (None), and the
caller asks with its prompt.
"""

from __future__ import annotations

import codecs
import os
import re
import signal
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress

import typer
from rich.cells import cell_len
from rich.console import Console, Group
from rich.live import Live
from rich.text import Text

from contexer import procutil
from contexer.cli import owl, term
from contexer.cli.stage import STILL_AT, is_still
from contexer.contract.filters import ACROSS
from contexer.contract.lint import FLAG_LABEL

WIDTH, HEIGHT = 84, 14  # the least columns, and the rows it takes: the terminal needs one more
_TALL, _TALLEST = 40, 18  # in a terminal of so many rows it may take more, where a check needs them
_AROUND = 5  # of these rows are not beside the owl: the space above and below it, the question, the keys, the line
_MARGIN = 3
_OWL = slice(9, 31)  # the columns of a frame that the owl with its sign is in

TICK = 0.125  # seconds to wait for a key before the owl moves on
_MORE = 0.01  # what comes within this time of each other arrived together
PASTE_GAP = 0.05  # nobody presses Enter this soon after another key

Key = tuple[str, str]  # what it does, and its text

_CONTROLS = {"\x7f": "back", "\x08": "back", "\x15": "clear", "\x17": "word", "\x04": "end", "\x1a": "suspend"}
_ARROWS = {"A": "up", "B": "down", "C": "right", "D": "left"}
_PASTE_BEGINS, _PASTE_ENDS = "\x1b[200~", "\x1b[201~"
# One whole escape sequence: a function key of the Linux console, CSI, SS3, a string up to its end, Alt and a key.
_SEQUENCE = re.compile(
    r"\x1b+(?:\[\[.|\[[0-?]*[ -/]*[@-~]|O[0-9;]*[@-~]|[\]PX^_].*?(?:\x07|\x1b\\)|[^\[\]OPX^_\x1b])", re.DOTALL
)


class Decoder:
    """Turns what a terminal sends into keys. A sequence it does not know is no key, and none of it is typed."""

    def __init__(self) -> None:
        self._rest = ""  # the beginning of a sequence whose end has not come
        self._pasting = False

    def feed(self, text: str, *, alone: bool = True) -> list[Key]:
        """The keys in ``text``, which arrived together; "" when nothing came. ``alone``: nothing came right before it."""
        if not text:
            if not self._pasting:  # the Escape key, or half a sequence: what is typed next is not its end
                self._rest = ""
            return []
        if alone and text in ("\r", "\n", "\r\n") and not self._rest and not self._pasting:
            return [("enter", "")]
        text, self._rest = (self._rest + text).replace("\r\n", "\n"), ""
        keys: list[Key] = []
        at = 0
        while at < len(text):
            if self._pasting:
                at = self._pasted(text, at, keys)
            elif text[at] != "\x1b":
                keys += self._typed(text[at])
                at += 1
            elif found := _SEQUENCE.match(text, at):
                keys += self._sequence(found[0])
                at = found.end()
            else:
                self._rest = text[at:]
                break
        return keys

    def _pasted(self, text: str, at: int, keys: list[Key]) -> int:
        """Take the text of a paste up to its end mark, the one sequence that counts in it; where to go on."""
        end = text.find(_PASTE_ENDS, at)
        ended = end >= 0
        if not ended:  # the end of what came can be the beginning of the mark
            half = next(n for n in range(len(_PASTE_ENDS) - 1, -1, -1) if text.endswith(_PASTE_ENDS[:n]))
            end = max(at, len(text) - half)
            self._rest = text[end:]
        for char in text[at:end]:
            keys += self._typed(char)
        self._pasting = not ended
        return end + len(_PASTE_ENDS) if ended else len(text)

    def _typed(self, char: str) -> list[Key]:
        if char in "\r\n\t":
            return [("text", " ")]
        if char in _CONTROLS and not self._pasting:
            return [(_CONTROLS[char], char)]
        return [] if term._CONTROL.match(char) else [("text", char)]

    def _sequence(self, sequence: str) -> list[Key]:
        self._pasting = sequence == _PASTE_BEGINS
        if re.match(r"\x1b+[\[O][0-9;]*[A-D]$", sequence):
            return [(_ARROWS[sequence[-1]], "")]
        return []


# What the list above has around a check's name: its id, and that a browser runs it.
_LIST_MARKS = re.compile(r"^\[[^\]]*\] | \(check\)$")


def _said(text: str) -> str:
    """Text from outside as one line that a terminal does not obey. Its spaces stay, they can be what a check expects;
    U+FE0F goes, as in ``stage.py``: a terminal does not count it as Rich does."""
    return " ".join(term.inert(text).replace("\ufe0f", "").splitlines()).replace("\t", " ")


def _kind(line: str) -> str:
    """What a line under a check is: a step, an expectation or a flag."""
    return {"expect": "expectation", "flag": "flag"}.get(line.partition(":")[0], "step")


class Panel:
    """Which check is shown, and the line that is typed."""

    def __init__(self, lines: Sequence[str]) -> None:
        """``lines``: as ``contract/lint.py:flagged_lines`` gives them, a check's name and its steps indented under it."""
        self.checks: list[tuple[str, list[str]]] = []
        self.rows: dict[int, int] = {}  # of the check that needs the most, for a width
        for line in lines:
            said = _said(line.strip())
            if line.startswith(" ") and self.checks:
                self.checks[-1][1].append(said)
            else:
                self.checks.append((_LIST_MARKS.sub("", said) or said, []))
        flags = [(n, line) for n, (_, under) in enumerate(self.checks, 1) for line in under if _kind(line) == "flag"]
        self.flagged = sorted({n for n, line in flags if ACROSS.strip() not in line})
        self.flagged_together = any(ACROSS.strip() in line for _, line in flags)
        self.at = 0
        self.line = ""
        self.cursor = 0

    def press(self, key: str, text: str = "") -> None:
        before, after = self.line[: self.cursor], self.line[self.cursor :]
        match key:
            case "up" | "down":
                self.at = min(max(0, self.at + (1 if key == "down" else -1)), len(self.checks) - 1)
            case "left" | "right":
                self.cursor = min(max(0, self.cursor + (1 if key == "right" else -1)), len(self.line))
                return
            case "text":
                before += text
            case "back":
                before = before[:-1]
            case "clear":
                before = ""
            case "word":
                before = before[: before.rstrip().rfind(" ") + 1]
        self.line, self.cursor = before + after, len(before)


# -- what is drawn --------------------------------------------------------------------------------------------


def draw(panel: Panel, console: Console, question: str, keys: str, now: float) -> list[Text]:
    """The panel in ``HEIGHT`` to ``_TALLEST`` rows, none wider than the terminal; ``now`` is the owl's clock.

    It is as high for each check as for the one that needs the most, so it does not jump.
    """
    width = console.size.width
    room = width - _MARGIN - (_OWL.stop - _OWL.start) - _MARGIN - 1
    beside = HEIGHT - _AROUND
    if console.size.height >= _TALL:
        if room not in panel.rows:
            panel.rows[room] = max(len(_check(panel, n, console, room)) for n in range(len(panel.checks)))
        beside = min(max(beside, panel.rows[room]), _TALLEST - _AROUND)
    words = _check(panel, panel.at, console, room, beside)
    picture = [[None] * owl.COLUMNS] * (beside - owl.ROWS) + owl.frame("ask", now)
    rows = [Text()]
    for n, cells in enumerate(picture):
        row = Text(" " * _MARGIN)
        for cell in cells[_OWL]:
            row.append(*(cell or (" ", None)))
        rows.append(row.append(" " * _MARGIN).append_text(words[n] if n < len(words) else Text()))
    if len(panel.checks) > 1:
        keys = f"{'↑↓' if term._encodable('↑') else 'up/down'} read a check · {keys}"
    for text, style in (("", ""), (question, "bold"), (keys, "dim")):
        rows.append(Text(" " * _MARGIN).append(text, style))
    rows.append(_line(panel, width))
    for row in rows:
        row.no_wrap = True
        row.truncate(width, overflow="ellipsis")
    return rows


# How a check is made to fit, in this order: its lines of a kind are cut to one row (None), or left out down to so many.
_SHORTER: tuple[tuple[str, int | None], ...] = (
    ("step", None), ("step", 1), ("expectation", None), ("expectation", 1), ("flag", None),
    ("step", 0), ("expectation", 0), ("flag", 0),
)  # fmt: skip


def _check(panel: Panel, at: int, console: Console, room: int, most: int | None = None) -> list[Text]:
    """A check, in ``most`` rows at most. A flag is the last to go; what is left out is counted, and in the list above."""
    name, lines = panel.checks[at]
    head = [_head(panel, at, room), *_wrapped(Text(name, "bold"), console, room, 2)]
    shown: dict[str, list[list[Text]]] = {"step": [], "expectation": [], "flag": []}
    for line in lines:
        shown[_kind(line)].append(_step(line, console, room))
    total = {kind: len(parts) for kind, parts in shown.items()}

    def drawn() -> list[Text]:
        missing = {kind: total[kind] - len(parts) for kind, parts in shown.items() if total[kind] > len(parts)}
        said = _listed([f"{n} {kind}{'' if n == 1 else 's'}" for kind, n in missing.items()])
        count = f"… {said} more, in the list above"
        count = count if cell_len(count) <= room else f"… {said} more"
        more = [Text(count, "yellow" if "flag" in missing else "dim")] if missing else []
        steps, rest = shown["step"], shown["expectation"] + shown["flag"]
        return [*head, *sum(steps, []), *more, *sum(rest, [])]

    for kind, keep in _SHORTER:
        parts = shown[kind]
        for n in reversed(range(keep or 0, len(parts))):
            if most is None or len(drawn()) <= most:
                return drawn()
            if keep is None:
                parts[n] = _cut(parts[n], room)
            else:
                parts.pop()
    return drawn()


def _head(panel: Panel, at: int, room: int) -> Text:
    """Which check this is, and which are flagged: a flag further on is seen without going there."""
    row = Text(f"check {at + 1} of {len(panel.checks)}", "cyan")
    if len(panel.checks) == 1 or not (panel.flagged or panel.flagged_together):
        return row
    count, together = len(panel.flagged), ["the whole set"] * panel.flagged_together
    verb = "is" if count + panel.flagged_together == 1 else "are"
    flagged = f"{_listed([*map(str, panel.flagged), *together])} {verb} flagged"
    if cell_len(flagged) > room - row.cell_len - 3:
        flagged = f"{_listed([f'{count} checks', *together])} are flagged"
    row.append(" · ", "dim").append(flagged, "yellow")
    row.truncate(room, overflow="ellipsis")
    return row


def _listed(words: list[str]) -> str:
    return " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)


def _step(line: str, console: Console, room: int) -> list[Text]:
    """A step, an expectation or a flag: its label, and its words in a column of up to three rows beside it."""
    label, _, said = line.partition(":")
    flag = _kind(line) == "flag"
    words = _wrapped(Text(said.strip(), "yellow" if flag else ""), console, room - len(FLAG_LABEL), 3)
    labels = [f"{label}:", *[""] * len(words)]
    return [Text(first.ljust(len(FLAG_LABEL)), "yellow" if flag else "dim").append_text(row) for first, row in zip(labels, words)]


def _cut(rows: list[Text], room: int) -> list[Text]:
    """The first of ``rows``, which says that there was more."""
    if len(rows) > 1:
        rows[0].append("…")
        rows[0].truncate(room, overflow="ellipsis")
    return rows[:1]


def _wrapped(text: Text, console: Console, room: int, most: int) -> list[Text]:
    """``text`` in rows of ``room`` columns. Words that need more than ``most`` rows end in "…"."""
    rows = list(text.wrap(console, room))
    if len(rows) > most:
        return [*rows[: most - 1], *_cut(rows[most - 1 :], room)]
    return rows


def _line(panel: Panel, width: int) -> Text:
    """The typed line with its cursor in sight: of a line that is too long, the part around the cursor."""
    before, after = _said(panel.line[: panel.cursor]), _said(panel.line[panel.cursor :])
    row = Text(" " * _MARGIN).append(f"{term.plain_mark('info')[0]} ", "cyan")
    room = width - row.cell_len - 2 - min(20, cell_len(after))
    if cell_len(before) > room:
        while (over := cell_len(before) - room + 1) > 0:
            before = before[(over + 1) // 2 :]  # a character takes two columns at most
        before = f"…{before}"
    return row.append(before).append(after[:1] or " ", "reverse").append(after[1:])


# -- the keys of the terminal: one way for each system -----------------------------------------------------------

if sys.platform == "win32":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _KeyRecord(ctypes.Structure):
        """INPUT_RECORD with a KEY_EVENT_RECORD in it, the one kind that is read here."""

        _fields_ = [
            ("kind", wintypes.WORD),
            ("down", wintypes.BOOL),
            ("repeat", wintypes.WORD),
            ("key", wintypes.WORD),
            ("scan", wintypes.WORD),
            ("char", wintypes.WORD),  # a UTF-16 unit, and not a character: an emoji comes as two
            ("state", wintypes.DWORD),
        ]

    _KEY_EVENT, _ALT = 1, 0x12
    _PROCESSED, _LINE, _ECHO, _SEQUENCES = 0x1, 0x2, 0x4, 0x200  # modes of a console's input

    class _Keys:
        """The console's keys as the sequences a POSIX terminal sends, so that ``Decoder`` reads both.

        ``msvcrt.getwch`` is not used: it gives the same character for an arrow key and for a typed "à".
        """

        # At a prompt these are characters like any other, and a line that begins with Ctrl+Z is the end of the input.
        literal = "\x04\x1a"

        def __init__(self) -> None:
            self._api = ctypes.WinDLL("kernel32", use_last_error=True)
            self._handle = wintypes.HANDLE(msvcrt.get_osfhandle(sys.stdin.fileno()))
            self._decoder = codecs.getincrementaldecoder("utf-16-le")("ignore")
            self._before = wintypes.DWORD()
            self._worked(self._api.GetConsoleMode(self._handle, ctypes.byref(self._before)))

        def _worked(self, result: int) -> None:
            if not result:
                raise ctypes.WinError(ctypes.get_last_error())

        def start(self) -> None:
            mode = self._before.value & ~(_LINE | _ECHO) | _PROCESSED | _SEQUENCES
            self._worked(self._api.SetConsoleMode(self._handle, mode))

        def stop(self) -> None:
            self._worked(self._api.SetConsoleMode(self._handle, self._before.value))

        def flush(self) -> None:
            self._worked(self._api.FlushConsoleInputBuffer(self._handle))

        def read(self, timeout: float) -> str:
            """What was typed, waiting up to ``timeout`` seconds for it; "" for nothing."""
            if self._api.WaitForSingleObject(self._handle, int(timeout * 1000)) != 0:
                return ""
            records, count = (_KeyRecord * 256)(), wintypes.DWORD()
            self._worked(self._api.ReadConsoleInputW(self._handle, records, len(records), ctypes.byref(count)))
            units = b""
            for record in records[: count.value]:
                # Alt with digits types its character when Alt is let go.
                if record.kind == _KEY_EVENT and record.char and (record.down or record.key == _ALT):
                    units += record.char.to_bytes(2, "little") * max(1, record.repeat)
            return self._decoder.decode(units)

else:
    import select
    import termios

    class _Keys:
        """The terminal's keys, unbuffered and not echoed. Ctrl+C stays the signal it is at a prompt."""

        literal = ""

        def __init__(self) -> None:
            self._fd = sys.stdin.fileno()
            self._decoder = codecs.getincrementaldecoder(sys.stdin.encoding or "utf-8")("ignore")
            self._before = termios.tcgetattr(self._fd)

        def start(self) -> None:
            mode = termios.tcgetattr(self._fd)
            mode[3] &= ~(termios.ICANON | termios.ECHO | termios.IEXTEN)
            mode[6][termios.VMIN], mode[6][termios.VTIME] = 1, 0
            # Ctrl+Z comes as a key, so that the panel is taken away before the program is stopped.
            mode[6][termios.VSUSP] = bytes([os.fpathconf(self._fd, "PC_VDISABLE")])
            termios.tcsetattr(self._fd, termios.TCSANOW, mode)

        def stop(self) -> None:
            termios.tcsetattr(self._fd, termios.TCSANOW, self._before)

        def flush(self) -> None:
            termios.tcflush(self._fd, termios.TCIFLUSH)

        def read(self, timeout: float) -> str:
            """What was typed, waiting up to ``timeout`` seconds for it; "" for nothing."""
            if not select.select([self._fd], [], [], timeout)[0]:
                return ""
            sent = os.read(self._fd, 4096)
            if not sent:
                raise EOFError
            return self._decoder.decode(sent)


def _suspend() -> None:
    """What the terminal does at Ctrl+Z; goes on when the program is brought back."""
    if sys.platform != "win32":
        os.kill(0, signal.SIGTSTP)


def _arrived(keys: _Keys) -> str:
    """What is typed within a tick, with all that comes together with it."""
    text = keys.read(TICK)
    while text and (more := keys.read(_MORE)):
        text += more
    return text


# -- the question ----------------------------------------------------------------------------------------------


def forget_typed() -> None:
    """Throw away what was typed before a question: it is no answer to it. Where that cannot be done, nothing happens."""
    with suppress(Exception):
        if sys.stdin.isatty():
            _Keys().flush()


def _fits(console: Console) -> bool:
    return console.size.width >= WIDTH and console.size.height > HEIGHT


def ask(console: Console, question: str, checks: Sequence[str], keys: str, *, bell: bool = True) -> str | None:
    """The line typed in answer to ``question``, or None where it has to be asked with a prompt.

    ``checks`` are the lines the list above shows, ``keys`` the answers there are. Ctrl+C and the end of the
    input leave the question as they leave ``typer.prompt``.
    """
    try:
        if not (checks and sys.stdin.isatty() and owl.can_draw(console) and _fits(console)):
            return None
        panel, terminal = Panel(checks), _Keys()
        if bell:
            console.bell()
        while not _answered(panel, console, question, keys, terminal):
            _suspend()
        console.print(Text(f"{question}: {term.inert(panel.line)}"), soft_wrap=True)
        return panel.line
    except (KeyboardInterrupt, EOFError):
        with suppress(Exception):
            console.print(Text(f"{question}:"))
        raise typer.Abort() from None
    except Exception:  # whatever it was, a prompt asks again, and nothing was approved
        return None


def _answered(panel: Panel, console: Console, question: str, keys: str, terminal: _Keys) -> bool:
    """Show the panel until Enter is pressed (True) or the program is to be suspended; then the terminal is as before.

    Everything is undone whatever failed, and then an interrupt is what is raised: another error would only mean
    that the question is asked with a prompt.
    """
    live = Live(console=console, auto_refresh=False, transient=True)
    ended, errors = "", []
    try:
        with _signals_held():
            terminal.start()
            _bracketed_paste(console, True)
            live.start()
        ended = _pressed(panel, console, question, keys, terminal, live)
    except BaseException as error:
        errors.append(error)
    try:
        with _signals_held():
            # The cursor by itself: a Live that began only in part does not bring it back.
            for undo in (live.stop, console.show_cursor, lambda: _bracketed_paste(console, False), terminal.stop):
                try:
                    undo()
                except BaseException as error:
                    errors.append(error)
    except KeyboardInterrupt as error:
        errors.append(error)
    if errors:
        raise next((error for error in errors if isinstance(error, KeyboardInterrupt)), errors[0])
    return ended == "enter"


@contextmanager
def _signals_held() -> Iterator[None]:
    """Hold Ctrl+C and the signals that end the program until these few lines are done; then the first one is delivered."""
    if threading.current_thread() is not threading.main_thread():  # no signal arrives here
        yield
        return
    came: list[int] = []
    before = {sig: signal.getsignal(sig) for sig in (int(signal.SIGINT), *procutil.termination_signals())}
    for sig in before:
        signal.signal(sig, lambda signum, _frame: came.append(signum))
    try:
        yield
    finally:
        for sig, handler in before.items():
            signal.signal(sig, signal.SIG_DFL if handler is None else handler)
        if came:
            signal.raise_signal(came[0])


def _bracketed_paste(console: Console, on: bool) -> None:
    """Ask the terminal to mark what is pasted. One that does not know this ignores it."""
    console.file.write(f"\x1b[?2004{'h' if on else 'l'}")
    console.file.flush()


def _pressed(panel: Panel, console: Console, question: str, keys: str, terminal: _Keys, live: Live) -> str:
    """Follow the keys until one ends the panel: "enter" or "suspend"."""
    still = is_still()
    decoder, drawn, began = Decoder(), None, time.monotonic()
    text, ready = "", time.perf_counter()  # finer than monotonic, which has steps of 16 ms on Windows before Python 3.13
    while True:
        if not _fits(console):
            raise RuntimeError("the terminal became too small for the panel")
        rows = draw(panel, console, question, keys, STILL_AT if still else time.monotonic() - began)
        if rows != drawn:
            live.update(Group(*rows), refresh=True)
        if drawn is None:
            terminal.flush()  # what was typed before the question could be seen is no answer to it
        if text or drawn is None:  # after drawing: an Enter that came meanwhile is one right behind the text
            ready = time.perf_counter()
        drawn = rows
        text = _arrived(terminal)
        for key, typed in decoder.feed(text, alone=time.perf_counter() - ready > PASTE_GAP):
            if typed and typed in terminal.literal:
                key = "text"
            if key == "end" and not panel.line or key == "enter" and panel.line.startswith("\x1a"):
                raise EOFError
            if key in ("enter", "suspend"):
                return key
            panel.press(key, typed)
