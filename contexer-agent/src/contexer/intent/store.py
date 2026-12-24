"""The intent store: what the app should do, written down once and kept.

Each feature has a Markdown file in ``<project>/.contexer/intent/``. It holds
the goal as the person stated it, the behaviours Contexer derived from it,
every correction the person gave ("no, deleting should ask first") and the
assumptions taken without asking. A person can read it, edit it and commit
it; whatever is in the file is what the next run tests against.

Next to it, ``<feature>.checks.json`` holds the feature's checks: drafts from
the Intent agent, and the ones a ``contexer test`` run confirmed by replay.

A feature's id is made from the first words of its goal, so two goals can want the same one: the second is
numbered, as a contract's is. Whose file it is, the goal says (``IntentStore.find``), never the id.

An ``index.md`` lists the features. Like contracts, intent files say what
"done" means, so the tamper guard covers them while a coding agent works.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from contexer.contract.models import slugify
from contexer.contract.store import ensure_contexer_dir
from contexer.verification.checks import Check

INTENT_DIR = "intent"
INDEX_FILE = "index.md"
_CHECKS_SUFFIX = ".checks.json"

_SECTION = re.compile(r"^##\s+(.+?)\s*$")
_BULLET = re.compile(r"^\s*[-*]\s+(.*)$")
_DATED = re.compile(r"^(\d{4}-\d{2}-\d{2}):\s*(.*)$")
_MARKER = re.compile(r"<!--\s*contexer:intent\b.*?-->", re.DOTALL)
# The marker line of a file and the goal it was made for. Files of 0.11 and earlier have no `for=`.
_MADE_FOR = re.compile(r"^<!-- contexer:intent [^\n]*\bfor=((?:held-|title-)?[0-9a-f]{16}) -->", re.MULTILINE)
# What a file with no `for=` still says of its first goal, kept when it is saved (`_first_identity`): the goal as
# the file holds it, or, when a person edited that, the title above it.
_HELD, _TITLED = "held-", "title-"


class IntentError(Exception):
    """An intent could not be found, read or written. Its text names the file and what is wrong with it."""

    next_step = "correct the file (Markdown, saved as UTF-8) or move it out of .contexer/intent, then run the command again."


class Correction(BaseModel):
    """Something the person said after seeing the app: the intent as they meant it."""

    on: str = ""
    text: str


class IntentSpec(BaseModel):
    """What one feature should do."""

    id: str
    goal: str
    behaviours: list[str] = Field(default_factory=list)
    corrections: list[Correction] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    # The goal this was made for, kept when a person edits the goal in the file: its `goal_key`, or what a file of
    # 0.11 or earlier still says of it. '' until it is saved.
    made_for: str = ""

    def with_correction(self, text: str, on: str | None = None) -> IntentSpec:
        """A copy with one more correction, dated today unless ``on`` says otherwise."""
        correction = Correction(on=date.today().isoformat() if on is None else on, text=" ".join(text.split()))
        return self.model_copy(update={"corrections": [*self.corrections, correction]})

    def as_text(self) -> str:
        """The intent as the agents read it: the goal, then what refines it. Corrections win over the rest."""
        parts = [self.goal.strip()]
        if self.behaviours:
            parts += ["", "Behaviours:", *[f"- {line}" for line in self.behaviours]]
        if self.corrections:
            parts += ["", "Corrections from the person (these override anything above):"]
            parts += [f"- {c.text}" for c in self.corrections]
        if self.assumptions:
            parts += ["", "Assumptions taken without asking:", *[f"- {line}" for line in self.assumptions]]
        return "\n".join(parts)

    def to_markdown(self) -> str:
        title = _title(self.goal) or self.id
        lines = [
            f"# {title}",
            "",
            f"<!-- contexer:intent id={self.id} for={self.made_for or goal_key(self.goal)} -->",
            "",
            "What this feature should do. Edit it freely: Contexer tests against what is written here.",
            "",
            "## Goal",
            "",
            self.goal.strip(),
            "",
            "## Behaviours",
            "",
            *[f"- {line}" for line in self.behaviours],
            "",
            "## Corrections",
            "",
            *[f"- {c.on}: {c.text}" if c.on else f"- {c.text}" for c in self.corrections],
            "",
            "## Assumptions",
            "",
            *[f"- {line}" for line in self.assumptions],
        ]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).rstrip("\n") + "\n"

    @classmethod
    def from_markdown(cls, intent_id: str, text: str) -> IntentSpec:
        """Read a file a person may have edited: sections by heading, one item per bullet."""
        title, sections = _parts(text)
        made_for = _MADE_FOR.search(text)
        goal = " ".join(" ".join(sections.get("goal", [])).split()) or title
        corrections = []
        for item in _bullets(sections.get("corrections", [])):
            dated = _DATED.match(item)
            corrections.append(Correction(on=dated.group(1), text=dated.group(2)) if dated else Correction(text=item))
        return cls(
            id=intent_id,
            goal=goal,
            behaviours=_bullets(sections.get("behaviours", [])),
            corrections=corrections,
            assumptions=_bullets(sections.get("assumptions", [])),
            made_for=made_for.group(1) if made_for else _first_identity(title, sections, goal),
        )


class SavedCheck(BaseModel):
    """One check of a feature: a draft from the Intent agent, or one a replay confirmed."""

    id: str
    description: str
    check: Check
    source: Literal["draft", "confirmed"] = "draft"
    # For a confirmed check: whether it failed (a bug to fix) or passed (behaviour to keep) when last replayed.
    kind: Literal["bug", "works"] | None = None


class IntentStore:
    """Loads and saves the intent of one project."""

    def __init__(self, project_dir: str | Path) -> None:
        self.project_dir = Path(project_dir).resolve()
        self.root = self.project_dir / ".contexer" / INTENT_DIR

    def id_for(self, goal: str) -> str:
        """The id of this goal's intent: the one it has, else the next that no other goal's files use (#328).

        Checks whose intent file is gone keep their id taken too: nothing says which goal they were written for.
        """
        found = self.find(goal)
        if found is not None:
            return found.id
        base = slugify(goal)
        candidate, n = base, 2
        while self.exists(candidate) or self.checks_path(candidate).is_file():
            candidate, n = f"{base}-{n}", n + 1
        return candidate

    def path_for(self, intent_id: str) -> Path:
        return self.root / f"{intent_id}.md"

    def checks_path(self, intent_id: str) -> Path:
        return self.root / f"{intent_id}{_CHECKS_SUFFIX}"

    def exists(self, intent_id: str) -> bool:
        return self.path_for(intent_id).is_file()

    def _files(self) -> list[Path]:
        if not self.root.is_dir():
            return []
        return sorted(p for p in self.root.glob("*.md") if p.name != INDEX_FILE)

    def list(self) -> list[IntentSpec]:
        return [self._read(path) for path in self._files()]

    def load(self, intent_id: str) -> IntentSpec:
        path = self.path_for(intent_id)
        if not path.is_file():
            known = ", ".join(p.stem for p in self._files()) or "none"
            raise IntentError(f"No intent '{intent_id}' in {self.root} (known: {known})")
        return self._read(path)

    def find(self, goal: str) -> IntentSpec | None:
        """The stored intent for this goal, if a run already wrote one. Another goal's is never returned (#328).

        Only the files whose id this goal could have are read: the words of the goal, numbered or not.
        """
        numbered = re.compile(rf"{re.escape(slugify(goal))}(?:-(\d+))?")
        named = [(int(match.group(1) or 1), path) for path in self._files() if (match := numbered.fullmatch(path.stem))]
        for _, path in sorted(named):
            spec = self._read(path)
            if _made_for(spec, goal):
                return spec.model_copy(update={"made_for": goal_key(goal)})
            if spec.goal == " ".join(goal.split()):  # a person wrote this goal into the file: it keeps its first one too
                return spec
        return None

    def old_file_line(self, goal: str) -> str:
        """What to tell a person whose ``goal`` gets a new intent beside a file of 0.11 or earlier; '' when nothing.

        Such a file whose goal was edited, and that 0.11 then saved, looks like another goal's. Only a person can
        tell, and what they had corrected there would be left behind without a word.
        """
        path = self.path_for(slugify(goal))
        if not path.is_file() or self.find(goal) is not None or not self._read(path).made_for.startswith(_HELD):
            return ""
        return (
            f"This goal gets an intent of its own, {self.id_for(goal)}: {path} was written by an earlier version for a "
            "goal that begins with the same words. If it is this goal's, copy its corrections into the new file."
        )

    def digest(self, goal: str) -> str:
        """A hash of what is written about ``goal`` now, to see later whether that changed. '' when nothing can be read."""
        try:
            spec = self.find(goal)
        except IntentError:
            return ""
        return hashlib.sha256(spec.as_text().encode("utf-8")).hexdigest() if spec is not None else ""

    def latest(self) -> IntentSpec | None:
        """The intent that was saved last: what ``--again`` and ``--correct`` refer to."""
        files = self._files()
        return self._read(max(files, key=lambda p: p.stat().st_mtime_ns)) if files else None

    def save(self, spec: IntentSpec) -> Path:
        ensure_contexer_dir(self.project_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.path_for(spec.id)
        path.write_text(spec.to_markdown(), encoding="utf-8", newline="\n")
        self._mark_latest(path)
        self._write_index()
        return path

    def _mark_latest(self, path: Path) -> None:
        """Give ``path`` a file time later than every other intent's, so ``latest`` is the one saved last.

        Two saves can land in one tick of the file system's clock (seen on a Windows runner), and a
        clock can step back; either way the time alone would name the wrong feature.
        """
        others = [p.stat().st_mtime_ns for p in self._files() if p != path]
        newest = max(others, default=0)
        if path.stat().st_mtime_ns <= newest:
            os.utime(path, ns=(newest + 1_000_000, newest + 1_000_000))

    def append_correction(self, intent_id: str, text: str, on: str | None = None) -> IntentSpec:
        spec = self.load(intent_id).with_correction(text, on)
        self.save(spec)
        return spec

    def load_checks(self, intent_id: str) -> list[SavedCheck]:
        path = self.checks_path(intent_id)
        if not path.is_file():
            return []
        try:
            return [SavedCheck.model_validate(item) for item in json.loads(path.read_text(encoding="utf-8"))]
        except ValueError as exc:
            raise IntentError(f"{path} is not a list of checks: {exc}") from exc

    def save_checks(self, intent_id: str, checks: list[SavedCheck]) -> Path:
        ensure_contexer_dir(self.project_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.checks_path(intent_id)
        data = [c.model_dump(mode="json", by_alias=True, exclude_none=True) for c in checks]
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        return path

    def _read(self, path: Path) -> IntentSpec:
        try:
            return IntentSpec.from_markdown(path.stem, path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:  # not UTF-8 is a ValueError, and so is pydantic's
            raise IntentError(f"{path} could not be read as an intent: {exc}") from exc

    def _write_index(self) -> None:
        lines = ["# Intent", "", "What each feature of this project should do. Written by Contexer, edited by you.", ""]
        for path in self._files():
            try:
                said = " ".join(self._read(path).goal.split())
            except IntentError:  # another feature's file: saving this one does not depend on it
                said = "could not be read"
            lines.append(f"- [{path.stem}]({path.name}): {said}")
        (self.root / INDEX_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def goal_key(goal: str) -> str:
    """What says that two goals are one: a hash of the words as they were given, however they are spaced."""
    return hashlib.sha256(" ".join(goal.split()).encode("utf-8")).hexdigest()[:16]


def _made_for(spec: IntentSpec, goal: str) -> bool:
    """Whether ``spec`` was made for ``goal``, by what its file kept of its first goal."""
    if spec.made_for.startswith(_TITLED):
        return spec.made_for == _TITLED + goal_key(_title(goal))
    if spec.made_for.startswith(_HELD):  # such a file holds a goal up to its first heading
        held = IntentSpec.from_markdown(spec.id, IntentSpec(id=spec.id, goal=goal).to_markdown()).goal
        return spec.made_for == _HELD + goal_key(held)
    return spec.made_for == goal_key(goal)


def _first_identity(title: str, sections: dict[str, list[str]], goal: str) -> str:
    """What a file with no ``for=`` says of the goal it was made for: its title when the goal under it was edited."""
    edited = bool(title) and title != _title("\n".join(sections.get("goal", [])))
    return _TITLED + goal_key(title) if edited else _HELD + goal_key(goal)


def _title(goal: str) -> str:
    """The title of a goal's file: its first line, cut."""
    lines = goal.strip().splitlines()
    return lines[0][:80].strip() if lines else ""


def _parts(text: str) -> tuple[str, dict[str, list[str]]]:
    """An intent file's title, and the lines under each of its headings."""
    sections: dict[str, list[str]] = {}
    title, current = "", None
    for raw in _MARKER.sub("", text).splitlines():
        heading = _SECTION.match(raw)
        if heading:
            current = heading.group(1).strip().lower()
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(raw)
        elif raw.startswith("# ") and not title:
            title = raw[2:].strip()
    return title, sections


def _bullets(lines: list[str]) -> list[str]:
    """Bullet items, each with its wrapped continuation lines joined."""
    items: list[str] = []
    for raw in lines:
        bullet = _BULLET.match(raw)
        if bullet:
            items.append(bullet.group(1).strip())
        elif raw.strip() and items and raw.startswith((" ", "\t")):
            items[-1] = f"{items[-1]} {raw.strip()}"
    return [item for item in items if item]
