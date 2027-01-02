"""A link to a folder that leads back to where it is does not send a walk through the project round without end.

Windows junctions: Python and git take one for a folder. Two that lead to their own folder are 2^n folders to who follows both.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from contexer.checkpoint.outside import changed, fingerprint, ignored_files, written_since
from tests.test_going_back import Link, _write, link, windows  # noqa: F401  (link is a fixture)

MOST = 300  # folders a walk may open here; each of these projects has fewer than ten


@pytest.fixture
def few_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A walk without end fails at a count, and not when the time is up."""
    opened, scandir = [0], os.scandir

    def counted(path: Any = ".") -> Any:
        if tmp_path.name in str(path):
            opened[0] += 1
            assert opened[0] <= MOST, f"a walk goes round without end: {path}"
        return scandir(path)

    monkeypatch.setattr(os, "scandir", counted)


def _since_ever(root: Path) -> list[str]:
    return written_since(root, 0)


def _fingerprinted(root: Path) -> list[str]:
    return sorted(fingerprint(root))


@windows
@pytest.mark.parametrize("walk", [_since_ever, _fingerprinted])
def test_two_links_to_their_own_folder(tmp_path: Path, link: Link, few_folders: None, walk: Callable[[Path], list[str]]) -> None:  # noqa: F811
    _write(tmp_path, {"data/app.db": "x\n"})
    for name in ("a", "b"):  # before the folder's own files in the alphabet, and it is named by its own path all the same
        link(tmp_path / "data" / name, tmp_path / "data")
    assert walk(tmp_path) == ["data/app.db"]


@windows
@pytest.mark.parametrize("walk", [_since_ever, _fingerprinted])
def test_links_that_lead_to_each_other(tmp_path: Path, link: Link, few_folders: None, walk: Callable[[Path], list[str]]) -> None:  # noqa: F811
    _write(tmp_path, {"one/a.db": "x\n", "two/b.db": "x\n"})
    for name in ("x", "y"):
        link(tmp_path / "one" / name, tmp_path / "two")
        link(tmp_path / "two" / name, tmp_path / "one")
    assert walk(tmp_path) == ["one/a.db", "two/b.db"]


@windows
@pytest.mark.parametrize("walk", [_since_ever, _fingerprinted])
def test_a_database_behind_a_link_out_of_the_project_is_named_as_before(tmp_path: Path, link: Link, few_folders: None, walk: Callable[[Path], list[str]]) -> None:  # noqa: F811
    root = tmp_path / "project"
    _write(tmp_path, {"shared/in/real.db": "x\n", "project/app.js": "1\n"})
    link(root / "data", tmp_path / "shared")
    for name in ("a", "b"):
        link(tmp_path / "shared" / name, tmp_path / "shared")
    assert walk(root) == ["data/in/real.db"]


@windows
def test_a_package_with_links_to_its_own_folder(tmp_path: Path, link: Link, few_folders: None) -> None:  # noqa: F811
    package = tmp_path / "node_modules" / "dep"
    _write(package, {"lib/index.js": "1\n"})
    _write(tmp_path, {"elsewhere/in.js": "1\n"})
    link(package / "lib" / "a", package)
    link(package / "lib" / "b", package)
    link(package / "other", tmp_path / "elsewhere")
    before = fingerprint(tmp_path)
    assert list(before) == ["node_modules/dep"]
    _write(tmp_path, {"elsewhere/in.js": "changed\n"})  # as pnpm keeps what a package needs
    assert changed(before, fingerprint(tmp_path)) == ["node_modules/dep"]


@windows
def test_a_scope_of_packages_that_leads_to_all_of_them(tmp_path: Path, link: Link, few_folders: None) -> None:  # noqa: F811
    _write(tmp_path, {"node_modules/dep/index.js": "1\n"})
    link(tmp_path / "node_modules" / "@a", tmp_path / "node_modules")
    link(tmp_path / "node_modules" / "@b", tmp_path / "node_modules")
    assert sorted(fingerprint(tmp_path)) == ["node_modules/@a/dep", "node_modules/@b/dep", "node_modules/dep"]


@windows
def test_an_ignored_folder_with_links_to_itself(tmp_path: Path, link: Link, few_folders: None) -> None:  # noqa: F811
    _write(tmp_path, {"uploads/a.txt": "x\n", "data.txt": "x\n"})
    link(tmp_path / "uploads" / "a", tmp_path / "uploads")
    link(tmp_path / "uploads" / "b", tmp_path / "uploads")
    assert sorted(ignored_files(tmp_path, ["uploads/", "data.txt"])) == ["data.txt", "uploads/a.txt"]


@windows
@pytest.mark.parametrize("walk", [_since_ever, _fingerprinted])
@pytest.mark.parametrize("other", ["assets", "data"])
def test_two_links_to_one_folder_of_which_one_is_called_build(tmp_path: Path, link: Link, few_folders: None, walk: Callable[[Path], list[str]], other: str) -> None:  # noqa: F811
    """In `build/` only files that hold secrets are looked for, so to have been there is not to have looked at the rest."""
    root = tmp_path / "project"
    _write(tmp_path, {"shared/real.db": "x\n", "project/app.js": "1\n"})
    for name in ("build", other):  # before it in the alphabet, and after it
        link(root / name, tmp_path / "shared")
    assert f"{other}/real.db" in walk(root)


@windows
def test_a_link_to_the_build_folder_of_the_project(tmp_path: Path, link: Link, few_folders: None) -> None:  # noqa: F811
    _write(tmp_path, {"build/real.db": "x\n"})
    link(tmp_path / "data", tmp_path / "build")
    link(tmp_path / "build" / "a", tmp_path / "build")
    link(tmp_path / "build" / "b", tmp_path / "build")
    assert _fingerprinted(tmp_path) == ["data/real.db"]


def test_without_a_link_no_folder_is_asked_where_it_leads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Once for each package was half of the time a fingerprint took."""
    _write(tmp_path, {f"node_modules/dep{number}/lib/index.js": "1\n" for number in range(20)})
    asked, realpath = list[str](), os.path.realpath

    def counted(path: Any, **kwargs: Any) -> Any:
        asked.append(str(path))
        return realpath(path, **kwargs)

    monkeypatch.setattr(os.path, "realpath", counted)
    assert len(fingerprint(tmp_path)) == 20
    assert not [path for path in asked if "node_modules" in path]
