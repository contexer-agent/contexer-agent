"""The context files a coding agent reads when it works on Contexer itself.

Layered after the Interpretable Context Methodology (Van Clief and McDermott, 2026): AGENTS.md at the
root says where the agent is, src/contexer/CONTEXT.md says where to go, and each package's CONTEXT.md
says what that package does, what it reads and gives, and its rules. docs/ holds the reference
material. These tests keep the files present, small, and true to the tree they describe.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]  # contexer-agent/
ROOT = PROJECT.parent  # the repository
PACKAGE = PROJECT / "src" / "contexer"
PACKAGES = sorted(p for p in PACKAGE.iterdir() if p.is_dir() and (p / "__init__.py").is_file())
SECTIONS = ("## Files", "## Inputs", "## Outputs", "## Rules", "## Tests")
# A path in backticks that names a file: `nodes.py`, `graph/nodes.py`, `docs/architecture.md`.
FILE = re.compile(r"`([\w./-]+\.(?:py|md|js|json|toml|yml))`")


def _named_files(text: str) -> list[str]:
    # A bare `result.json` or `contexer.toml` is a file Contexer reads or writes in the user's project, not
    # one of this repository: only source files and paths with a folder are held to existing here.
    names = [m for m in FILE.findall(text) if "*" not in m and "<" not in m]
    return [m for m in names if "/" in m or m.endswith((".py", ".js"))]


def _exists(name: str, folder: Path) -> bool:
    return any((base / name).exists() for base in (folder, PACKAGE, PROJECT, ROOT))


def test_agents_md_is_at_the_root_and_claude_md_reads_it() -> None:
    agents = ROOT / "AGENTS.md"
    claude = ROOT / "CLAUDE.md"

    assert agents.is_file()
    assert claude.is_file()
    assert "@AGENTS.md" in claude.read_text(encoding="utf-8")
    # Layer 0 is read on every turn: keep it near ICM's ~800 tokens.
    assert len(agents.read_text(encoding="utf-8")) <= 7000


def test_the_package_map_routes_to_every_package() -> None:
    routing = PACKAGE / "CONTEXT.md"

    assert routing.is_file()
    text = routing.read_text(encoding="utf-8")
    for package in PACKAGES:
        assert f"`{package.name}/`" in text, f"{package.name}/ is not in src/contexer/CONTEXT.md"


@pytest.mark.parametrize("package", PACKAGES, ids=lambda p: p.name)
def test_every_package_has_a_context_file_with_its_sections(package: Path) -> None:
    context = package / "CONTEXT.md"

    assert context.is_file(), f"{package.name}/ has no CONTEXT.md"
    text = context.read_text(encoding="utf-8")
    assert text.startswith(f"# {package.name}/")
    for section in SECTIONS:
        assert section in text, f"{package.name}/CONTEXT.md has no {section}"
    # Layer 2 is a stage contract, not a manual: a few hundred tokens.
    assert len(text) <= 3500, f"{package.name}/CONTEXT.md is {len(text)} characters"


@pytest.mark.parametrize("package", PACKAGES, ids=lambda p: p.name)
def test_every_source_file_of_a_package_is_named_in_its_context(package: Path) -> None:
    context = package / "CONTEXT.md"
    text = context.read_text(encoding="utf-8") if context.is_file() else ""
    sources = [p.name for p in sorted(package.iterdir()) if p.suffix in {".py", ".js"} and p.name != "__init__.py"]
    missing = [name for name in sources if f"`{name}`" not in text]

    assert not missing, f"{package.name}/CONTEXT.md does not name {missing}"


def _context_files() -> list[Path]:
    return [ROOT / "AGENTS.md", PACKAGE / "CONTEXT.md", PROJECT / "tests" / "CONTEXT.md"] + [
        p / "CONTEXT.md" for p in PACKAGES
    ]


@pytest.mark.parametrize("context", _context_files(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_every_file_a_context_file_names_exists(context: Path) -> None:
    assert context.is_file(), f"{context.relative_to(ROOT)} is missing"
    gone = [name for name in _named_files(context.read_text(encoding="utf-8")) if not _exists(name, context.parent)]

    assert not gone, f"{context.relative_to(ROOT)} names files that do not exist: {gone}"


def test_the_wheel_leaves_the_context_files_out() -> None:
    config = tomllib.loads((PROJECT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel = config["tool"]["hatch"]["build"]["targets"]["wheel"]

    assert "**/CONTEXT.md" in wheel.get("exclude", [])
