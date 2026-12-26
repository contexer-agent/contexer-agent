"""A self-contained demo: a todo app with a bug an AI agent left in, and its approved contract.

``contexer demo`` needs no API key and no coding agent. It proves the
contract in Chromium (the bug is caught with evidence), and with ``--fix``
shows the repair loop driven by a *simulated* agent that applies a known
fix — clearly labelled, so nobody mistakes it for a real agent run.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from contexer.contract.store import CONTEXER_DIR, CONTRACTS_DIR, ensure_contexer_dir

DEMO_ROOT = Path(__file__).resolve().parent / "todo"
_APP_FILES = ("index.html", "style.css", "app.js")
_CONTRACT = Path(CONTEXER_DIR, CONTRACTS_DIR, "todo-basics.json")


def create_demo_project(target: Path) -> Path:
    """Copy the buggy demo app and install its approved contract into ``target``.

    A folder that already holds the demo is reused: its app goes back to the
    seeded bug and earlier runs are kept. Any other folder must be empty.
    """
    target = target.resolve()
    if target.exists() and any(target.iterdir()) and not holds_demo(target):
        raise FileExistsError(f"{target} is not empty")
    target.mkdir(parents=True, exist_ok=True)
    for name in _APP_FILES:
        shutil.copyfile(DEMO_ROOT / name, target / name)
    ensure_contexer_dir(target)
    (target / _CONTRACT).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DEMO_ROOT / "contract.json", target / _CONTRACT)
    return target


def holds_demo(target: Path) -> bool:
    """True when ``target`` holds the demo's contract and nothing but what ``contexer demo`` puts there."""
    target = target.resolve()
    if not target.is_dir() or not (target / _CONTRACT).is_file():
        return False
    return {entry.name for entry in target.iterdir()} <= {*_APP_FILES, CONTEXER_DIR}


def fixed_app_js() -> str:
    return (DEMO_ROOT / "app.fixed.js").read_text(encoding="utf-8")
