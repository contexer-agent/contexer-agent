"""Which package manager an app in a workspace folder uses, and what the install then runs (#329)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from contexer.appserver.detect import free_of_the_lockfile, node_install, package_manager, plan_start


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


def _workspace(root: Path, lockfile: str, packages: object = ("apps/*",), **extra: str) -> None:
    """The top of a workspace, with its list where the manager of ``lockfile`` reads it."""
    _write(root, lockfile)
    listed = list(packages) if isinstance(packages, tuple) else packages
    if lockfile == "pnpm-lock.yaml":
        lines = [f"  - {json.dumps(item)}" for item in listed] if isinstance(listed, list) else []
        text = "\n".join(["packages:", *lines]) if isinstance(listed, list) else "" if listed is None else f"packages: {listed}"
        (root / "pnpm-workspace.yaml").write_text(text + "\n", encoding="utf-8")
        listed = None
    (root / "package.json").write_text(json.dumps({**({"workspaces": listed} if listed else {}), **extra}), encoding="utf-8")


def _install(project: Path) -> list[str]:
    plan = plan_start(project)
    assert plan.install_argv is not None and plan.cwd == project
    return plan.install_argv[1:]


MANAGERS = [("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"), ("bun.lockb", "bun")]


@pytest.mark.parametrize("lockfile, manager", MANAGERS)
def test_a_folder_the_workspace_lists_uses_its_package_manager(web: Path, lockfile: str, manager: str) -> None:
    _workspace(web.parents[1], lockfile)
    assert package_manager(web, None) == manager
    assert plan_start(web).display.startswith(f"{manager} run dev")
    assert (node_install(web) or ("", "", None))[2] == web.parents[1]


@pytest.mark.parametrize("lockfile", [name for name, _ in MANAGERS])
@pytest.mark.parametrize("packages", [("packages/*",), None, 3], ids=["other folders", "no list", "not a list"])
def test_a_folder_the_workspace_does_not_list_is_a_project_of_its_own(web: Path, lockfile: str, packages: object) -> None:
    """A lockfile for the repository's tooling says nothing of an app beside it."""
    root = web.parents[1]
    _workspace(root, lockfile, packages)
    assert package_manager(web, None) == "npm" and _install(web) == ["install"]
    assert node_install(web) == ("npm", "npm install", web)


def test_a_lockfile_with_nothing_beside_it_is_no_workspace(web: Path) -> None:
    _write(web.parents[1], "yarn.lock")
    assert package_manager(web, None) == "npm"


def test_the_package_manager_field_at_the_top_names_it(web: Path) -> None:
    (web.parents[1] / "package.json").write_text(json.dumps({"packageManager": "yarn@4.5.0", "workspaces": {"packages": ["apps/*"]}}), encoding="utf-8")
    assert package_manager(web, None) == "yarn"
    (web.parents[1] / "package.json").write_text(json.dumps({"packageManager": "yarn@4.5.0"}), encoding="utf-8")
    assert package_manager(web, None) == "npm"


def test_pnpm_does_not_read_the_list_in_package_json(web: Path) -> None:
    (web.parents[1] / "package.json").write_text(json.dumps({"packageManager": "pnpm@10.0.0", "workspaces": ["apps/*"]}), encoding="utf-8")
    assert package_manager(web, None) == "npm"


def test_the_nearest_folder_wins(web: Path) -> None:
    _workspace(web.parents[1], "pnpm-lock.yaml")
    _write(web, "package-lock.json")
    assert package_manager(web, None) == "npm" and _install(web) == ["ci"]


def test_nothing_above_the_repository_is_read(web: Path) -> None:
    _workspace(web.parents[2], "yarn.lock", ("**",))
    assert package_manager(web, None) == "npm"


def test_with_no_repository_only_the_project_is_read(tmp_path: Path) -> None:
    folder = tmp_path / "loose"
    folder.mkdir()
    _workspace(tmp_path, "yarn.lock", ("*",))
    assert package_manager(folder, None) == "npm"


def test_a_package_json_above_that_cannot_be_read_is_passed_over(web: Path) -> None:
    _write(web.parents[1], "yarn.lock")
    (web.parents[1] / "package.json").write_bytes(b"\xff\xfe{")
    assert package_manager(web, None) == "npm"


def test_a_pnpm_workspace_installs_what_the_lockfile_at_its_top_pins(web: Path) -> None:
    _workspace(web.parents[1], "pnpm-lock.yaml")
    assert _install(web) == ["install", "--frozen-lockfile"]
    assert node_install(web) == ("pnpm", "pnpm install --frozen-lockfile", web.parents[1])


@pytest.mark.parametrize(
    "lockfile, holds, top, more, command",
    [
        ("yarn.lock", "# yarn lockfile v1\n", {}, (), "yarn install --frozen-lockfile"),
        ("yarn.lock", "# by yarn\n\n__metadata:\n  version: 8\n", {}, (), "yarn install --immutable"),
        ("yarn.lock", "", {"packageManager": "yarn@1.22.22"}, (), "yarn install --frozen-lockfile"),
        ("yarn.lock", "", {"packageManager": "yarn@4.5.0+sha512.ab"}, (), "yarn install --immutable"),
        ("yarn.lock", "", {"packageManager": "yarn@1.22.22"}, (".yarnrc.yml",), "yarn install --frozen-lockfile"),
        ("yarn.lock", "", {}, (".yarnrc.yml",), "yarn install --immutable"),
        ("bun.lock", "", {}, (), "bun install --frozen-lockfile"),
        ("bun.lockb", "", {}, (), "bun install --frozen-lockfile"),
    ],
)
def test_yarn_and_bun_hold_to_the_lockfile_of_a_workspace_and_not_to_a_project_s_own(
    web: Path, lockfile: str, holds: str, top: dict[str, str], more: tuple[str, ...], command: str
) -> None:
    """`--immutable` is an option of Yarn 2 and later; Yarn 1 passes over one it does not know (#336).

    A project's own lockfile is in the snapshots of a run: a turn that changes `package.json` alone gets its packages.
    """
    root = web.parents[1]
    _workspace(root, lockfile, **top)
    (root / lockfile).write_text(holds, encoding="utf-8")
    _write(root, *more)
    assert (node_install(web) or ("", "", None))[1] == command
    assert (node_install(root) or ("", "", None))[1] == f"{lockfile[:3].replace('yar', 'yarn')} install"


@pytest.mark.parametrize(
    "held, free",
    [
        (["C:/x/yarn.cmd", "install", "--immutable"], ["C:/x/yarn.cmd", "install", "--no-immutable"]),
        (["/x/yarn", "install", "--frozen-lockfile"], ["/x/yarn", "install"]),
        (["/x/bun", "install", "--frozen-lockfile"], ["/x/bun", "install"]),
        (["/x/pnpm", "install", "--frozen-lockfile"], ["/x/pnpm", "install", "--no-frozen-lockfile"]),
        (["/x/npm", "install"], None),
        (["/x/npm", "ci"], None),
    ],
)
def test_an_install_that_may_write_the_lockfile_says_so_where_ci_means_it_may_not(held: list[str], free: list[str] | None) -> None:
    """An install runs with `CI=1`, for which pnpm and Yarn 2 and later keep the lockfile unless they are told otherwise."""
    assert free_of_the_lockfile(held) == free


@pytest.mark.parametrize("manager", ["yarn@4.5.0", "yarn@1.22.22", "bun@1.3.0"])
def test_with_no_lockfile_there_is_none_to_leave_as_it_is(web: Path, manager: str) -> None:
    (web.parents[1] / "package.json").write_text(json.dumps({"packageManager": manager, "workspaces": ["apps/*"]}), encoding="utf-8")
    assert _install(web) == ["install"]


@pytest.mark.parametrize(
    "packages, member",
    [
        (["apps/web"], True), (["./apps/web/"], True), (["apps/*"], True), (["apps/**"], True), (["**"], True), (["*/w*"], True),
        (["**/web"], True), (["apps/web/**"], True), (["packages/*", "apps/*"], True),
        (["*"], False), (["apps"], False), (["apps/*/*"], False), (["web"], False), ([], False), (["../apps/*"], False),
        (["apps/*", "!apps/web"], False), (["**", "!**/web"], False), (["!apps/admin", "apps/*"], True), (["!apps/*"], False),
        (["{apps,packages}/*"], False), (["apps/*", "!{apps,packages}/web"], False), (["apps/*", 3], False),
    ],
)  # fmt: skip
@pytest.mark.parametrize("lockfile", ["yarn.lock", "pnpm-lock.yaml"])
def test_which_folders_a_list_includes(web: Path, lockfile: str, packages: list[object], member: bool) -> None:
    """A pattern Contexer cannot read (braces) never makes a folder a member, and may be the one that leaves it out."""
    _workspace(web.parents[1], lockfile, packages)
    assert (package_manager(web, None) != "npm") is member


@pytest.mark.parametrize(
    "text, member",
    [
        ("packages:\n  - 'apps/*'\n  - \"packages/*\"\n", True),
        ("# the apps\ncatalog:\n  react: ^19\n\npackages: # all\n- apps/*  # these\n\nonlyBuiltDependencies:\n  - esbuild\n", True),
        ("packages: ['packages/*', apps/*]\n", True),
        ("packages:\r\n  - apps/*\r\n", True),
        ("packages:\n  - packages/*\nother:\n  - apps/*\n", False),
        ("catalog:\n  packages:\n    - apps/*\n", False),
        ("packages: &all\n  - apps/*\n", False),
        ("packages:\n  - apps/*\n  - {a: b}\n", False),
        ("packages:\n  - apps/*\n  - '!apps/web'\n", False),
        ("packages:\n  - apps/*\npackages:\n  - other/*\n", False),
        ("packages: |\n  - apps/*\n", False),
        ("", False),
    ],
)
def test_the_list_of_a_pnpm_workspace_as_it_is_written(web: Path, text: str, member: bool) -> None:
    """Read by hand, as Contexer needs no YAML library: what it cannot read is no list, and the project stays its own."""
    _write(web.parents[1], "pnpm-lock.yaml")
    (web.parents[1] / "pnpm-workspace.yaml").write_bytes(text.encode("utf-8"))
    assert (package_manager(web, None) == "pnpm") is member


def test_a_pnpm_workspace_below_another_is_the_one_pnpm_uses(web: Path) -> None:
    _workspace(web.parents[1], "pnpm-lock.yaml", ("**",))
    _workspace(web.parent, "pnpm-lock.yaml", ("admin",))
    assert package_manager(web, None) == "npm"
