"""When a start has to install: the packages in `node_modules` are not those the package files ask for (#370).

What a start makes of it: tests/test_devserver.py. No browser, no npm, no network.
"""

import json
import os
from pathlib import Path

import pytest

from contexer.appserver.installed import NOTE, install_due, note_install


def _package(project: Path, *names: str, **more: object) -> None:
    held = {"name": "app", "dependencies": dict.fromkeys(names, "1.0.0"), **more}
    (project / "package.json").write_text(json.dumps(held), encoding="utf-8")


def _record(project: Path, at: int, name: str = ".package-lock.json") -> None:
    """What a package manager writes into `node_modules` when it is done, at the second ``at``."""
    (project / "node_modules" / name).write_text("{}", encoding="utf-8")
    os.utime(project / "node_modules" / name, (at, at))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project whose packages Contexer installed."""
    (tmp_path / "node_modules").mkdir()
    _package(tmp_path, "a")
    (tmp_path / "package-lock.json").write_text("{}", encoding="utf-8")
    _record(tmp_path, 1_000)
    note_install(tmp_path, done=True)
    return tmp_path


def test_nothing_is_due_after_an_install(project: Path) -> None:
    assert not install_due(project)


def test_an_install_is_due_when_there_are_no_packages(project: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    (project / "node_modules" / ".package-lock.json").unlink()
    (project / "node_modules").rmdir()
    assert install_due(project)
    assert install_due(tmp_path_factory.mktemp("never"))


def test_packages_nobody_noted_are_taken_as_they_are(tmp_path: Path) -> None:
    """A person's own install, before the first run here: a start did not install then, and does not now."""
    (tmp_path / "node_modules").mkdir()
    _package(tmp_path, "a")
    assert not install_due(tmp_path)


@pytest.mark.parametrize(
    ("changed", "due"),
    [
        ({"names": ["a", "b"]}, True),
        ({"names": []}, True),
        ({"names": ["a"], "devDependencies": {"vitest": "2.0.0"}}, True),
        ({"names": ["a"], "overrides": {"c": "3.0.0"}}, True),
        # What an install does not read asks for none.
        ({"names": ["a"], "scripts": {"dev": "vite --host"}, "version": "2.0.0"}, False),
        ({"names": ["a"], "devDependencies": {}}, False),
    ],
)
def test_other_packages_in_package_json_are_due(project: Path, changed: dict[str, object], due: bool) -> None:
    names = changed.pop("names")
    assert isinstance(names, list)
    _package(project, *names, **changed)
    assert install_due(project) is due


def test_another_lock_file_is_due_and_one_that_only_one_side_has_is_not(project: Path) -> None:
    """An install may write the lock file, and a snapshot of before it has none."""
    (project / "package-lock.json").unlink()
    assert not install_due(project)
    (project / "yarn.lock").write_text("# yarn", encoding="utf-8")
    assert not install_due(project)
    (project / "package-lock.json").write_text('{"packages": {}}', encoding="utf-8")
    assert install_due(project)


def test_an_install_that_was_cut_off_is_due_again(project: Path) -> None:
    note_install(project, done=False)
    assert install_due(project)
    note_install(project, done=True)
    assert not install_due(project)


@pytest.mark.parametrize("name", [".package-lock.json", ".modules.yaml", ".yarn-integrity", ".yarn-state.yml"])
def test_a_person_who_installed_since_is_not_installed_over(project: Path, name: str) -> None:
    """`git pull && npm install`: the package files changed, and so did what npm left. The note is older than both."""
    _package(project, "a", "b")
    assert install_due(project)
    _record(project, 2_000, name)
    assert not install_due(project)


@pytest.mark.parametrize("held", ["", "[]", "null", '{"done": true}', '{"done": true, "files": [], "records": {}}'])
def test_a_note_that_cannot_be_read_says_nothing(project: Path, held: str) -> None:
    (project / NOTE).write_text(held, encoding="utf-8")
    _package(project, "a", "b")
    assert not install_due(project)


def test_the_note_holds_no_name_of_a_package_and_git_ignores_it(project: Path) -> None:
    _package(project, "a-private-package")
    note_install(project, done=True)
    assert "a-private-package" not in (project / NOTE).read_text(encoding="utf-8")
    kept = [line for line in (project / ".contexer" / ".gitignore").read_text(encoding="utf-8").splitlines() if line.startswith("!")]
    assert kept and not any("installed" in line for line in kept)


def test_a_note_that_cannot_be_written_fails_nothing(tmp_path: Path) -> None:
    (tmp_path / ".contexer").write_text("a file, not a folder", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    note_install(tmp_path, done=True)
    assert not install_due(tmp_path)
