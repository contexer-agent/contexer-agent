"""Which package manager an app in a workspace folder uses, and what the install then runs (#329)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from contexer.appserver.detect import node_install, package_manager, plan_start


@pytest.fixture
def web(tmp_path: Path) -> Path:
    """`apps/web` in a repository; `.git` is what says where the repository ends."""
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    folder = root / "apps" / "web"
    folder.mkdir(parents=True)
    (folder / "package.json").write_text(json.dumps({"scripts": {"dev": "vite"}}), encoding="utf-8")
    return folder


def _write(folder: Path, *names: str) -> None:
    for name in names:
        (folder / name).write_text("", encoding="utf-8")


def _install(project: Path) -> list[str]:
    plan = plan_start(project)
    assert plan.install_argv is not None and plan.cwd == project
    return plan.install_argv[1:]


@pytest.mark.parametrize("lockfile, manager", [("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"), ("bun.lockb", "bun")])
def test_the_lockfile_at_the_top_of_the_repository_names_it(web: Path, lockfile: str, manager: str) -> None:
    _write(web.parents[1], lockfile)
    assert package_manager(web, None) == manager
    assert plan_start(web).display.startswith(f"{manager} run dev")


def test_the_package_manager_field_at_the_top_names_it(web: Path) -> None:
    (web.parents[1] / "package.json").write_text(json.dumps({"packageManager": "yarn@4.5.0"}), encoding="utf-8")
    assert package_manager(web, None) == "yarn"


def test_the_nearest_folder_wins(web: Path) -> None:
    _write(web.parents[1], "pnpm-lock.yaml")
    _write(web, "package-lock.json")
    assert package_manager(web, None) == "npm" and _install(web) == ["ci"]


def test_nothing_above_the_repository_is_read(web: Path) -> None:
    _write(web.parents[2], "pnpm-lock.yaml")
    assert package_manager(web, None) == "npm"


def test_with_no_repository_only_the_project_is_read(tmp_path: Path) -> None:
    folder = tmp_path / "loose"
    folder.mkdir()
    _write(tmp_path, "yarn.lock")
    assert package_manager(folder, None) == "npm"


def test_a_package_json_above_that_cannot_be_read_is_passed_over(web: Path) -> None:
    (web.parents[1] / "package.json").write_bytes(b"\xff\xfe{")
    assert package_manager(web, None) == "npm"


def test_a_pnpm_workspace_installs_what_the_lockfile_at_its_top_pins(web: Path) -> None:
    _write(web.parents[1], "pnpm-lock.yaml", "pnpm-workspace.yaml")
    assert _install(web) == ["install", "--frozen-lockfile"]
    assert node_install(web) == ("pnpm", "pnpm install --frozen-lockfile", web.parents[1])


def test_a_pnpm_lockfile_that_is_not_a_workspaces_does_not_freeze_the_folder_below(web: Path) -> None:
    """pnpm then looks for a lockfile beside the folder's own package.json, and --frozen-lockfile fails without one."""
    _write(web.parents[1], "pnpm-lock.yaml")
    assert _install(web) == ["install"]
