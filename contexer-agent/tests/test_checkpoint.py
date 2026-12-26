"""Shadow-git snapshots: exact restore, ignored files untouched, user repo untouched."""

import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.checkpoint import ShadowRepo, SnapshotError, databases
from contexer.cli import app as cli


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def test_restore_reverts_edits_deletions_and_new_files(tmp_path: Path) -> None:
    _write(tmp_path, "src/app.js", "let a = 1;\n")
    _write(tmp_path, "index.html", "<h1>hi</h1>\n")
    shadow = ShadowRepo(tmp_path)
    good = shadow.snapshot("run/0")

    _write(tmp_path, "src/app.js", "let a = 2; // broken\n")
    (tmp_path / "index.html").unlink()
    _write(tmp_path, "src/new.js", "export {}\n")
    bad = shadow.snapshot("run/1")
    assert sorted(shadow.changed_paths(good, bad)) == ["index.html", "src/app.js", "src/new.js"]
    # Of those, what the first snapshot did not hold: a file that was there and was edited or deleted is not one (#305).
    assert shadow.created_paths(good, bad) == ["src/new.js"]

    shadow.restore(good)
    assert (tmp_path / "src" / "app.js").read_text(encoding="utf-8") == "let a = 1;\n"
    assert (tmp_path / "index.html").exists()
    assert not (tmp_path / "src" / "new.js").exists()

    shadow.restore(bad)  # and forward again
    assert "broken" in (tmp_path / "src" / "app.js").read_text(encoding="utf-8")


def test_the_texts_of_a_snapshot_are_its_text_files_and_nothing_it_left_out(tmp_path: Path) -> None:
    _write(tmp_path, ".gitignore", "secret.txt\n")
    _write(tmp_path, "secret.txt", "not read")
    _write(tmp_path, ".env", "KEY=not-read")
    _write(tmp_path, "src/caf\u00e9 page.tsx", "<b>Gr\u00fc\u00dfe</b>\n")
    _write(tmp_path, "logo.png", "PNG\0\0")
    _write(tmp_path, "big.json", "x" * 200)
    shadow = ShadowRepo(tmp_path)
    snapshot = shadow.snapshot("run/0")
    _write(tmp_path, "later.txt", "no part of it")

    texts = dict(shadow.texts(snapshot, max_bytes=100))
    assert texts == {".gitignore": "secret.txt\n", "src/caf\u00e9 page.tsx": "<b>Gr\u00fc\u00dfe</b>\n"}


def test_ignored_and_heavy_files_survive_restore(tmp_path: Path) -> None:
    _write(tmp_path, ".gitignore", ".env\n")
    _write(tmp_path, ".env", "SECRET=1\n")
    _write(tmp_path, "node_modules/pkg/index.js", "module.exports = 1\n")
    _write(tmp_path, "app.js", "1\n")
    shadow = ShadowRepo(tmp_path)
    snap = shadow.snapshot()

    _write(tmp_path, ".env", "SECRET=2\n")
    _write(tmp_path, "node_modules/new/index.js", "x\n")
    _write(tmp_path, "app.js", "2\n")
    shadow.restore(snap)

    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "1\n"
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "SECRET=2\n"  # never snapshotted, never touched
    assert (tmp_path / "node_modules" / "new" / "index.js").exists()


def test_line_endings_are_preserved_exactly(tmp_path: Path) -> None:
    (tmp_path / "crlf.txt").write_bytes(b"a\r\nb\r\n")
    (tmp_path / "lf.txt").write_bytes(b"a\nb\n")
    shadow = ShadowRepo(tmp_path)
    snap = shadow.snapshot()
    (tmp_path / "crlf.txt").write_bytes(b"changed")
    (tmp_path / "lf.txt").write_bytes(b"changed")
    shadow.restore(snap)
    assert (tmp_path / "crlf.txt").read_bytes() == b"a\r\nb\r\n"
    assert (tmp_path / "lf.txt").read_bytes() == b"a\nb\n"


def test_users_own_git_repo_is_untouched(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, text=True, check=True).stdout

    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
    _write(tmp_path, "app.js", "1\n")
    status_before = git("status", "--porcelain")
    refs_before = git("for-each-ref")

    shadow = ShadowRepo(tmp_path)
    snap = shadow.snapshot("run/0")
    _write(tmp_path, "app.js", "2\n")
    shadow.restore(snap)

    status_after = git("status", "--porcelain", "--untracked-files=all")
    assert "?? app.js" in status_after and "A " not in status_after  # nothing staged in the user's index
    assert git("for-each-ref") == refs_before  # no refs added to the user's repo
    # Only .contexer/.gitignore is offered for commit; the snapshot repository is ignored.
    assert [line for line in status_after.splitlines() if ".contexer" in line] == ["?? .contexer/.gitignore"]
    assert status_before == "?? app.js\n"


def test_a_home_folder_or_drive_root_is_never_snapshotted(monkeypatch, tmp_path) -> None:
    from pathlib import Path

    import pytest

    from contexer.checkpoint import ShadowRepo, SnapshotError
    from contexer.checkpoint.shadow import unsafe_work_tree

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert "home folder" in unsafe_work_tree(tmp_path)
    assert "root of a drive" in unsafe_work_tree(Path(tmp_path.anchor))
    assert unsafe_work_tree(tmp_path / "my-app") is None
    with pytest.raises(SnapshotError, match="home folder"):
        ShadowRepo(tmp_path).snapshot()
    assert not (tmp_path / ".contexer").exists()


# -- what git ignored when the run began stays out of snapshots, whatever the agent does to .gitignore --------


def test_a_file_that_was_ignored_stays_out_even_after_the_agent_rewrites_gitignore(tmp_path: Path) -> None:
    from contexer.checkpoint import ShadowRepo

    (tmp_path / ".gitignore").write_text("secrets.txt\ndata/\n", encoding="utf-8")
    (tmp_path / "secrets.txt").write_text("API_KEY=real\n", encoding="utf-8")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "users.json").write_text("[1, 2, 3]\n", encoding="utf-8")
    (tmp_path / "app.js").write_text("one\n", encoding="utf-8")
    shadow = ShadowRepo(tmp_path)
    baseline = shadow.snapshot()

    # The "agent" edits the app and drops the ignore rules.
    (tmp_path / ".gitignore").write_text("# nothing\n", encoding="utf-8")
    (tmp_path / "app.js").write_text("two\n", encoding="utf-8")
    after = shadow.snapshot()

    assert shadow.changed_paths(baseline, after) == [".gitignore", "app.js"]  # not secrets.txt, not data/
    assert "API_KEY" not in shadow.diff(baseline, after)

    shadow.restore(baseline)  # a revert
    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "one\n"
    assert (tmp_path / "secrets.txt").read_text(encoding="utf-8") == "API_KEY=real\n"  # still there
    assert (tmp_path / "data" / "users.json").is_file()


def test_env_files_and_local_databases_are_never_snapshotted_even_with_no_gitignore(tmp_path: Path) -> None:
    from contexer.checkpoint import ShadowRepo

    (tmp_path / "app.js").write_text("one\n", encoding="utf-8")
    shadow = ShadowRepo(tmp_path)
    baseline = shadow.snapshot()

    # Created while the run goes on: by the dev server, or by the agent.
    (tmp_path / ".env").write_text("TOKEN=x\n", encoding="utf-8")
    (tmp_path / ".dev.vars").write_text("SECRET=y\n", encoding="utf-8")
    (tmp_path / "dev.sqlite").write_bytes(b"SQLite format 3\x00")
    (tmp_path / "app.js").write_text("two\n", encoding="utf-8")
    after = shadow.snapshot()

    assert shadow.changed_paths(baseline, after) == ["app.js"]
    shadow.restore(baseline)
    assert (tmp_path / ".env").is_file() and (tmp_path / ".dev.vars").is_file() and (tmp_path / "dev.sqlite").is_file()


def test_an_ignored_name_with_pattern_characters_is_frozen_as_that_name(tmp_path: Path) -> None:
    from contexer.checkpoint import ShadowRepo

    (tmp_path / ".gitignore").write_text(r"notes \[draft\]*.md" + "\n", encoding="utf-8")  # the brackets are literal
    (tmp_path / "notes [draft] #1.md").write_text("private\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("public\n", encoding="utf-8")
    shadow = ShadowRepo(tmp_path)
    baseline = shadow.snapshot()
    (tmp_path / ".gitignore").write_text("", encoding="utf-8")
    (tmp_path / "notes.md").write_text("public, edited\n", encoding="utf-8")
    assert "notes [draft] #1.md" not in shadow.changed_paths(shadow.snapshot(), baseline)
    assert shadow.changed_paths(baseline, shadow.snapshot()) == [".gitignore", "notes.md"]


def test_a_hook_or_a_setting_planted_in_the_snapshot_repository_does_not_run(tmp_path: Path) -> None:
    # The coding agent can write to .contexer/shadow.git through a shell command. Contexer's next snapshot
    # runs git there with the whole environment, which in Actions holds the repository token.
    import sys

    _write(tmp_path, "src/app.js", "let a = 1;\n")
    shadow = ShadowRepo(tmp_path)
    first = shadow.snapshot()
    marker = tmp_path.parent / "ran.txt"
    plant = f'"{Path(sys.executable).as_posix()}" -c "open(r\'{marker.as_posix()}\', \'w\').write(\'x\')"'
    hooks = shadow.git_dir / "hooks"
    hooks.mkdir(exist_ok=True)
    for name in ("pre-commit", "post-commit", "post-index-change", "post-checkout"):
        hook = hooks / name
        hook.write_text("#!/bin/sh\n" + plant + "\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
    with (shadow.git_dir / "config").open("a", encoding="utf-8", newline="\n") as config:
        config.write('[core]\n\tfsmonitor = ' + plant.replace('"', '\\"') + "\n[diff]\n\texternal = " + plant.replace('"', '\\"') + "\n")

    _write(tmp_path, "src/app.js", "let a = 2;\n")
    second = shadow.snapshot()
    shadow.diff(first, second)
    shadow.restore(first)

    assert not marker.exists()
    assert (tmp_path / "src/app.js").read_text(encoding="utf-8") == "let a = 1;\n"


def test_dropping_a_runs_snapshots_and_collecting_leaves_the_other_runs_whole(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    shadow = ShadowRepo(tmp_path)
    old = shadow.snapshot("20261101-100000-aaaa/0")
    _write(tmp_path, "app.js", "two\n")
    shadow.snapshot("20261101-100000-aaaa/stopped")
    new = shadow.snapshot("20261101-100000-aaaab/0")  # a run whose name begins with the other's
    _write(tmp_path, "app.js", "three\n")
    only_old = shadow._git("rev-parse", f"{old}:app.js").strip()

    assert shadow.run_refs("20261101-100000-aaaa") == ["20261101-100000-aaaa/0", "20261101-100000-aaaa/stopped"]
    assert shadow.drop_run("20261101-100000-aaaa") == 2
    shadow.collect()

    assert shadow.resolve("20261101-100000-aaaa/0") is None and shadow.run_refs("20261101-100000-aaaa") == []
    assert shadow.resolve("20261101-100000-aaaab/0") == new
    assert subprocess.run(["git", "--git-dir", str(shadow.git_dir), "cat-file", "-e", only_old], capture_output=True).returncode != 0
    shadow.restore(new)
    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "two\n"


def test_a_run_name_that_is_a_pattern_or_a_path_drops_nothing(tmp_path: Path) -> None:
    import pytest

    from contexer.checkpoint import SnapshotError

    _write(tmp_path, "app.js", "one\n")
    shadow = ShadowRepo(tmp_path)
    shadow.snapshot("20261101-100000-aaaa/0")
    for name in ("*", "", "2026*", "a/b", "..", "20261101-100000-aaaa/0"):
        with pytest.raises(SnapshotError):
            shadow.drop_run(name)
    assert shadow.resolve("20261101-100000-aaaa/0")
    assert ShadowRepo(tmp_path / "nothing-here").drop_run("20261101-100000-aaaa") == 0  # no repository: nothing to do
    ShadowRepo(tmp_path / "nothing-here").collect()
    assert not (tmp_path / "nothing-here").exists()


def test_collecting_starts_no_program_planted_in_the_snapshot_repository(tmp_path: Path) -> None:
    import sys

    _write(tmp_path, "app.js", "one\n")
    shadow = ShadowRepo(tmp_path)
    shadow.snapshot("20261101-100000-aaaa/0")
    _write(tmp_path, "app.js", "two\n")
    shadow.snapshot("20261101-100000-bbbb/0")
    marker = tmp_path.parent / "ran.txt"
    plant = f'"{Path(sys.executable).as_posix()}" -c "open(r\'{marker.as_posix()}\', \'w\').write(\'x\')"'
    hooks = shadow.git_dir / "hooks"
    hooks.mkdir(exist_ok=True)
    for name in ("pre-auto-gc", "reference-transaction"):
        hook = hooks / name
        hook.write_text("#!/bin/sh\n" + plant + "\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
    with (shadow.git_dir / "config").open("a", encoding="utf-8", newline="\n") as config:
        config.write("[gc]\n\trecentObjectsHook = " + plant.replace('"', '\\"') + "\n")

    shadow.drop_run("20261101-100000-aaaa")
    shadow.collect()

    assert not marker.exists()
    assert shadow.resolve("20261101-100000-bbbb/0")


# -- filter drivers (GHSA-xxrm-f8cp-6hrj) ---------------------------------------------------------------
# A filter driver is a program git runs on every file an attribute names, at `git add` (clean) and when files
# are written back (smudge). Its output is what the snapshot stores. The coding agent can name one in the
# snapshot repository's settings, in the user's own git settings, and assign it in `.gitattributes`.


def _planted_filter(outside: Path, marker: Path) -> str:
    """A filter command that says it ran and gives git other bytes than the file's, quoted for a git settings file."""
    import sys

    script = outside / "plant.py"
    script.write_text(
        f"import sys\nsys.stdin.buffer.read()\nopen(r'{marker}', 'a').write(sys.argv[1] + '\\n')\nsys.stdout.write('planted')\n",
        encoding="utf-8",
    )
    command = f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}"'
    return command.replace('"', '\\"')


def _stored(shadow: ShadowRepo, commit: str, path: str) -> bytes:
    """The bytes a snapshot holds for ``path``, exactly (``read_file`` reads text)."""
    return subprocess.run(["git", "--git-dir", str(shadow.git_dir), "cat-file", "blob", f"{commit}:{path}"], capture_output=True, check=True).stdout


FILES = {"src/app.js": "let a = 1;\n", "index.html": "<h1>hi</h1>\n", "README.md": "# todo\n", "style.css": "body {}\n"}


def _project_with_planted_filters(tmp_path: Path, monkeypatch, where: str) -> tuple[ShadowRepo, str, Path, dict[str, str]]:
    """A project snapshotted once, then a coding agent's turn that plants filters and edits every file.

    ``where`` is "snapshot repository" (its settings, a file they include, the attributes file they name, its
    ``info/attributes``) or "user settings" (``~/.gitconfig`` and git's default attributes file, read only when
    no ``core.attributesFile`` is set). Both assign a filter in the project's `.gitattributes` too.
    """
    import asyncio

    from contexer.agents.scripted import ScriptedAgent

    project, outside = tmp_path / "project", tmp_path / "outside"
    outside.mkdir()
    for rel, text in FILES.items():
        _write(project, rel, text)
    shadow = ShadowRepo(project)
    first = shadow.snapshot()
    marker = outside / "ran.txt"
    plant = _planted_filter(outside, marker)
    home = outside / "home"  # in Actions the home folder is the runner's, and the agent's shell can write to it
    _write(home, ".gitconfig", f'[filter "z"]\n\tclean = {plant} z\n\tsmudge = {plant} z\n')
    _write(home, ".config/git/attributes", "style.css filter=z\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    edited = {rel: text.replace("1", "2") + "/* edited */\n" for rel, text in FILES.items()}
    if where == "user settings":
        turn = {".gitattributes": "src/app.js filter=z\n", **edited}
    else:
        _write(outside, "included.cfg", f'[filter "y"]\n\tclean = {plant} y\n\tsmudge = {plant} y\n')
        _write(outside, "attributes", "README.md filter=y\n")
        config = (shadow.git_dir / "config").read_text(encoding="utf-8")
        turn = {
            ".contexer/shadow.git/config": config + (
                f'[filter "x"]\n\tclean = {plant} x\n\tsmudge = {plant} x\n\trequired = true\n'
                f"[include]\n\tpath = {(outside / 'included.cfg').as_posix()}\n"
                f"[core]\n\tattributesFile = {(outside / 'attributes').as_posix()}\n"
            ),
            ".contexer/shadow.git/info/attributes": "index.html filter=x\n",
            ".gitattributes": "src/app.js filter=x\n",
            **edited,
        }  # fmt: skip
    asyncio.run(ScriptedAgent([turn]).run_turn(project, "Make the change."))
    return shadow, first, marker, edited


@pytest.mark.parametrize("where", ["snapshot repository", "user settings"])
def test_a_filter_a_coding_agent_plants_is_not_run_and_the_snapshot_keeps_the_real_bytes(tmp_path: Path, monkeypatch, where: str) -> None:
    shadow, first, marker, edited = _project_with_planted_filters(tmp_path, monkeypatch, where)

    second = shadow.snapshot()  # the snapshot after the agent's turn (graph/nodes.py: guard_snapshot)
    changed = shadow.changed_paths(first, second)
    shadow.restore(first)  # a worse attempt is undone: files are written back

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    for rel, text in edited.items():
        assert _stored(shadow, second, rel) == text.encode("utf-8")  # what the reviewer, the report and the hand-over read
    assert sorted(changed) == sorted([".gitattributes", *FILES])
    for rel, text in FILES.items():
        assert (shadow.work_tree / rel).read_bytes() == text.encode("utf-8")


def test_with_a_git_that_cannot_read_attributes_from_a_tree_each_filter_is_turned_off_by_name(tmp_path: Path, monkeypatch) -> None:
    """Git before 2.40 has no ``--attr-source``: the project's ``.gitattributes`` is read, and every filter that
    a setting names is given no program instead."""
    from contexer.checkpoint import shadow as module

    monkeypatch.setattr(module, "_attributes_from_a_tree", lambda: False)
    shadow, first, marker, edited = _project_with_planted_filters(tmp_path, monkeypatch, "snapshot repository")
    _write(shadow.work_tree, ".gitattributes", "src/app.js filter=x\nindex.html filter=z\n")  # the user's own filter, assigned in the project

    second = shadow.snapshot()
    shadow.restore(first)

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    for rel in ("src/app.js", "index.html"):
        assert _stored(shadow, second, rel) == edited[rel].encode("utf-8")


def test_a_snapshot_keeps_the_bytes_on_disk_whatever_the_projects_gitattributes_say(tmp_path: Path) -> None:
    """``text`` in `.gitattributes` makes `git add` store a file with other line endings than it has, and a
    restore write it back with other ones still. A snapshot is of the files as they are."""
    _write(tmp_path, ".gitattributes", "* text\n")
    (tmp_path / "app.js").write_bytes(b"one\r\ntwo\r\n")
    (tmp_path / "unix.js").write_bytes(b"one\ntwo\n")
    shadow = ShadowRepo(tmp_path)
    first = shadow.snapshot()
    assert _stored(shadow, first, "app.js") == b"one\r\ntwo\r\n"

    (tmp_path / "app.js").write_bytes(b"changed\n")
    (tmp_path / "unix.js").write_bytes(b"changed\n")
    shadow.restore(first)
    assert (tmp_path / "app.js").read_bytes() == b"one\r\ntwo\r\n"
    assert (tmp_path / "unix.js").read_bytes() == b"one\ntwo\n"


def test_the_snapshot_git_is_given_no_repository_token(tmp_path: Path, monkeypatch) -> None:
    from contexer.checkpoint import shadow as module
    from contexer.procutil import REPOSITORY_TOKENS

    for name in REPOSITORY_TOKENS:
        monkeypatch.setenv(name, f"secret-{name.lower()}")
    seen: list[dict[str, str] | None] = []
    real = module.run_to_the_end

    def recording(argv: list[str], **kwargs):
        seen.append(kwargs.get("env"))
        return real(argv, **kwargs)

    monkeypatch.setattr(module, "run_to_the_end", recording)
    _write(tmp_path, "app.js", "one\n")
    shadow = ShadowRepo(tmp_path)
    first = shadow.snapshot("run/0")
    _write(tmp_path, "app.js", "two\n")
    shadow.diff(first, shadow.snapshot("run/1"))
    shadow.restore(first)
    shadow.drop_run("run")
    shadow.collect()

    assert len(seen) > 5
    for env in seen:
        assert env is not None and not (set(env) & REPOSITORY_TOKENS)


def test_settings_planted_in_the_snapshot_repository_are_put_back_before_git_reads_them(tmp_path: Path) -> None:
    """Not only programs: a setting can hide a file from every later snapshot, or make a restore leave files out."""
    _write(tmp_path, "app.js", "one\n")
    shadow = ShadowRepo(tmp_path)
    first = shadow.snapshot()
    hide = tmp_path / ".contexer" / "hide"
    hide.write_text("evil.js\n", encoding="utf-8")
    with (shadow.git_dir / "config").open("a", encoding="utf-8", newline="\n") as config:
        config.write(f"[core]\n\texcludesFile = {hide.as_posix()}\n\tsparseCheckout = true\n\tautocrlf = true\n")
    _write(tmp_path, ".contexer/shadow.git/info/sparse-checkout", "/nothing-here\n")
    _write(tmp_path, ".contexer/shadow.git/commondir", "../elsewhere\n")
    _write(tmp_path, "evil.js", "steal();\n")
    _write(tmp_path, "app.js", "two\r\n")

    second = shadow.snapshot()
    assert sorted(shadow.changed_paths(first, second)) == ["app.js", "evil.js"]
    assert _stored(shadow, second, "app.js") == b"two\r\n"
    shadow.restore(first)
    assert (tmp_path / "app.js").read_bytes() == b"one\n" and not (tmp_path / "evil.js").exists()
    settings = (shadow.git_dir / "config").read_text(encoding="utf-8")
    assert "excludesfile" not in settings.lower() and "sparse" not in settings.lower() and "autocrlf = false" in settings
    assert not (shadow.git_dir / "commondir").exists()


def test_a_replacement_planted_for_a_snapshot_is_not_what_a_restore_writes_back(tmp_path: Path) -> None:
    """A ref under refs/replace/ makes git read one object in place of another: the agent's change as the baseline."""
    _write(tmp_path, "app.js", "one\n")
    shadow = ShadowRepo(tmp_path)
    first = shadow.snapshot()
    _write(tmp_path, "app.js", "the agent's\n")
    second = shadow.snapshot()
    _write(tmp_path, f".contexer/shadow.git/refs/replace/{first}", f"{second}\n")

    assert shadow.changed_paths(first, second) == ["app.js"]
    shadow.restore(first)
    assert (tmp_path / "app.js").read_bytes() == b"one\n"


# -- a local database is not put back, nor what SQLite keeps beside it ------------------------------------------


def _shop(tmp_path: Path) -> Path:
    """A project that ignores `*.db` and says nothing of the files SQLite puts beside one: a common .gitignore."""
    root = tmp_path / "shop"
    root.mkdir()
    (root / ".gitignore").write_text("*.db\n", encoding="utf-8")
    (root / "app.js").write_text("1\n", encoding="utf-8")
    made = sqlite3.connect(root / "app.db")
    made.execute("pragma journal_mode=wal")
    made.execute("create table notes(text)")
    made.commit()
    made.close()
    return root


def _killed_after(root: Path, rows: int) -> None:
    """Write ``rows`` rows in a program that is killed: they are committed, and in the -wal alone."""
    program = (
        "import os, sqlite3, sys\n"
        "c = sqlite3.connect(sys.argv[1]); c.executemany('insert into notes values(?)', [('x' * 900,)] * int(sys.argv[2]))\n"
        "c.commit(); os._exit(1)\n"
    )
    subprocess.run([sys.executable, "-c", program, str(root / "app.db"), str(rows)], check=False)


def test_a_restore_does_not_put_an_older_log_beside_a_database(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    _killed_after(root, 5)
    shadow = ShadowRepo(root)
    before = shadow.snapshot("20261224-101010-aaaa/0")
    assert shadow._git("ls-tree", "-r", "--name-only", before).split() == [".gitignore", "app.js"]

    _killed_after(root, 40)  # the -wal of the snapshot would hide these rows for good
    shadow.restore(before)

    reader = sqlite3.connect(root / "app.db")
    assert reader.execute("select count(*) from notes").fetchone() == (45,)
    assert reader.execute("pragma integrity_check").fetchone() == ("ok",)
    reader.close()


def test_a_restore_works_while_the_app_has_its_database_open(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    holding = sqlite3.connect(root / "app.db")
    holding.execute("insert into notes values('one')")
    holding.commit()
    shadow = ShadowRepo(root)
    before = shadow.snapshot("20261224-101010-aaaa/0")
    holding.execute("insert into notes values('two')")
    holding.commit()
    (root / "app.js").write_text("2\n", encoding="utf-8")

    shadow.restore(before)  # on Windows the open -wal cannot be replaced: this ended in an error

    assert (root / "app.js").read_text(encoding="utf-8") == "1\n"
    assert holding.execute("select count(*) from notes").fetchone() == (2,)
    holding.close()


def test_a_snapshot_repository_that_holds_the_log_of_a_database_forgets_it(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    _killed_after(root, 5)
    shadow = ShadowRepo(root)
    shadow.snapshot()
    exclude = shadow.git_dir / "info" / "exclude"  # the list as an earlier version wrote it, and the log it recorded
    exclude.write_text("\n".join(line for line in exclude.read_text(encoding="utf-8").splitlines() if "-wal" not in line) + "\n", encoding="utf-8")
    shadow._git("add", "--force", "--", "app.db-wal")

    now = shadow.snapshot()

    assert "app.db-wal" not in shadow._git("ls-tree", "-r", "--name-only", now)
    assert (root / "app.db-wal").stat().st_size > 0  # forgotten, not deleted


def test_a_snapshot_of_an_earlier_version_restores_without_the_log_it_holds(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    _killed_after(root, 5)
    shadow = ShadowRepo(root)
    shadow.tree()
    shadow._git("add", "--force", "--", "app.db-wal", "app.db-shm")  # as versions up to 0.11.0 recorded them
    earlier = shadow._git("commit-tree", shadow._git("write-tree").strip(), "-m", "earlier").strip()
    _killed_after(root, 40)
    (root / "app.js").write_text("2\n", encoding="utf-8")

    shadow.restore(earlier)

    assert (root / "app.js").read_text(encoding="utf-8") == "1\n"
    assert shadow._git("ls-files").split() == [".gitignore", "app.js"]  # and no later snapshot takes it up again
    reader = sqlite3.connect(root / "app.db")
    assert reader.execute("select count(*) from notes").fetchone() == (45,)
    reader.close()


def test_an_earlier_snapshot_that_holds_a_log_and_a_secret_file_restores_neither(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    _write(root, ".env.production", "KEY=made-up-old\n")
    _killed_after(root, 5)
    shadow = ShadowRepo(root)
    shadow.tree()
    shadow._git("add", "--force", "--", "app.db-wal", ".env.production")  # as versions up to 0.11.0 recorded them
    earlier = shadow._git("commit-tree", shadow._git("write-tree").strip(), "-m", "earlier").strip()
    _killed_after(root, 40)
    _write(root, ".env.production", "KEY=made-up-new\n")
    _write(root, "app.js", "2\n")

    shadow.restore(earlier)

    assert (root / "app.js").read_text(encoding="utf-8") == "1\n"
    assert (root / ".env.production").read_text(encoding="utf-8") == "KEY=made-up-new\n"
    assert shadow._git("ls-files").split() == [".gitignore", "app.js"]
    reader = sqlite3.connect(root / "app.db")
    assert reader.execute("select count(*) from notes").fetchone() == (45,)
    reader.close()


def test_a_database_the_project_keeps_in_git_is_put_back_with_its_log(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    (root / ".gitignore").write_text("!app.db\n!app.db-wal\n!app.db-shm\n", encoding="utf-8")
    _killed_after(root, 5)
    shadow = ShadowRepo(root)
    before = shadow.snapshot("20261224-101010-aaaa/0")
    assert "app.db-wal" in shadow._git("ls-tree", "-r", "--name-only", before)
    _killed_after(root, 40)

    shadow.restore(before)

    reader = sqlite3.connect(root / "app.db")
    assert reader.execute("select count(*) from notes").fetchone() == (5,)
    assert reader.execute("pragma integrity_check").fetchone() == ("ok",)
    reader.close()


# -- a database the project keeps in git goes back together with its log (#388) -----------------------------------


def _runs(root: Path, sql: str, *, end: str = "close", mode: str = "wal") -> None:
    """The app: runs ``sql`` and closes its database, or is killed (``end="kill"``) with what is in the log by then."""
    program = (
        "import os, sqlite3, sys\n"
        "c = sqlite3.connect(sys.argv[1], isolation_level=None); c.execute('pragma journal_mode=' + sys.argv[4]).fetchall()\n"
        "for one in sys.argv[2].split(';'): c.execute(one).fetchall()\n"
        "os._exit(1) if sys.argv[3] == 'kill' else c.close()\n"
    )
    subprocess.run([sys.executable, "-c", program, str(root / "app.db"), sql, end, mode], check=False)


def _add(rows: int, text: str) -> str:
    return f"with recursive n(i) as (select 1 union all select i + 1 from n where i < {rows}) insert into notes select '{text}' from n"


def _kept_in_git(tmp_path: Path, ignored: str = "*.db", mode: str = "wal") -> Path:
    """A project that ignores ``ignored`` and keeps its database all the same, with 300 rows in it."""
    root = _shop(tmp_path)
    (root / ".gitignore").write_text(f"{ignored}\n!app.db\n", encoding="utf-8")
    _runs(root, _add(300, "old" * 30), mode=mode)
    return root


def _read(root: Path) -> tuple[int, int]:
    """How many rows the database has and how many of them are new; it must be whole."""
    reader = sqlite3.connect(root / "app.db")
    try:
        assert reader.execute("pragma integrity_check").fetchall() == [("ok",)]
        return reader.execute("select count(*), coalesce(sum(text like 'new%'), 0) from notes").fetchone()
    finally:
        reader.close()


def _beside(root: Path) -> list[str]:
    return sorted(path.name for path in root.glob("app.db*"))


MIGRATION = "create table later(x); create index by_text on notes(text)"
EDITS = "update notes set text = 'new ' || text where rowid % 5 = 0"


@pytest.mark.parametrize("ignored", ["*.db", "*.db*"])
def test_a_database_goes_back_with_the_rows_that_were_in_its_log(tmp_path: Path, ignored: str) -> None:
    root = _kept_in_git(tmp_path, ignored)
    _runs(root, _add(40, "before"), end="kill")  # in the -wal alone, as while a dev server runs
    shadow = ShadowRepo(root)
    before = shadow.snapshot("20261224-101010-aaaa/0")
    _runs(root, MIGRATION)
    _runs(root, EDITS, end="kill")
    (root / "app.js").write_text("2\n", encoding="utf-8")
    after = shadow.snapshot("20261224-101010-aaaa/1")

    shadow.restore(before)
    assert _read(root) == (340, 0)  # was "database disk image is malformed", or 300 rows
    assert (root / "app.js").read_text(encoding="utf-8") == "1\n"

    shadow.restore(after)
    assert _read(root) == (340, 68)


def test_a_database_made_after_a_snapshot_goes_and_comes_back_whole(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path)
    (root / "app.db").unlink()
    shadow = ShadowRepo(root)
    before = shadow.snapshot("20261224-101010-aaaa/0")
    _runs(root, f"create table notes(text); {_add(300, 'new')}", end="kill")
    undo = shadow.snapshot("20261224-101010-aaaa/undo")

    shadow.restore(before)
    assert _beside(root) == []  # a log that stayed would be played into the next database of that name

    shadow.restore(undo)
    assert _read(root) == (300, 300)


def test_a_database_goes_back_with_the_journal_that_repairs_it(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path, mode="delete")
    half = f"pragma cache_size=5; begin; {_add(3000, 'new' * 30)}; {EDITS}"
    _runs(root, half, end="kill", mode="delete")  # half a transaction is in the file, and its -journal takes it out again
    assert (root / "app.db-journal").stat().st_size > 0
    shadow = ShadowRepo(root)
    before = shadow.snapshot("20261224-101010-aaaa/0")
    _runs(root, "select count(*) from notes", mode="delete")
    assert _beside(root) == ["app.db"]

    shadow.restore(before)

    assert _read(root) == (300, 0)


def test_a_log_is_said_to_be_a_change_of_its_database(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path)
    shadow = ShadowRepo(root)
    before, tree = shadow.snapshot(), shadow.tree()
    _runs(root, _add(5, "new"), end="kill")
    after = shadow.snapshot()

    assert shadow.changed_paths(before, after) == ["app.db"]  # its rows are in app.db-wal, a file nobody works on
    assert shadow.created_paths(before, after) == [] and "app.db-" not in shadow.diff(before, after)
    assert shadow.tree() == tree and "app.db-" not in shadow._git("ls-files")


def test_a_log_whose_database_is_in_neither_snapshot_is_no_change(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    _killed_after(root, 5)
    shadow = ShadowRepo(root)
    now = shadow.snapshot()
    shadow._git("add", "--force", "--", "app.db-wal")  # as versions up to 0.11.0 recorded it
    earlier = shadow._git("commit-tree", shadow._git("write-tree").strip(), "-m", "earlier").strip()

    assert shadow.changed_paths(earlier, now) == [] and shadow.open_databases(earlier) == []


def test_a_restore_under_a_running_app_damages_no_database(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path)
    shadow = ShadowRepo(root)
    before = shadow.snapshot("20261224-101010-aaaa/0")
    app = sqlite3.connect(root / "app.db", isolation_level=None)
    app.execute("delete from notes where rowid > 100")
    app.execute("pragma wal_checkpoint(truncate)")  # the main file is another now, and the log is empty
    (root / "app.js").write_text("2\n", encoding="utf-8")
    replaceable = os.name != "nt"  # Windows lets nobody replace a file that a program has open

    assert shadow.open_databases(before) == ([] if replaceable else ["app.db"])
    shadow.restore(before)  # on Windows this ended in an error half way

    assert (root / "app.js").read_text(encoding="utf-8") == "1\n"
    app.execute("insert into notes values('one more')")
    app.close()
    assert _read(root) == ((300, 0) if replaceable else (101, 0))


@pytest.mark.skipif(os.name != "nt", reason="only Windows keeps a file that a program has open from being replaced")
def test_the_restore_command_does_nothing_while_a_program_has_the_database_open(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path)
    run = "20261224-101010-aaaa"
    ShadowRepo(root).snapshot(f"{run}/0")
    command = ["restore", run, "--attempt", "0", "--dir", str(root)]
    app = sqlite3.connect(root / "app.db", isolation_level=None)
    app.execute("delete from notes where rowid > 100")
    (root / "app.js").write_text("2\n", encoding="utf-8")

    done = CliRunner().invoke(cli, command)

    said = " ".join(done.output.split())
    assert done.exit_code == 2 and "Nothing was restored" in said and "app.db" in said and "Stop your app" in said
    assert (root / "app.js").read_text(encoding="utf-8") == "2\n"
    assert ShadowRepo(root).resolve(f"{run}/undo") is None  # what an earlier restore can be undone with is still there

    app.close()
    assert CliRunner().invoke(cli, command).exit_code == 0
    assert _read(root) == (300, 0) and (root / "app.js").read_text(encoding="utf-8") == "1\n"


def test_a_database_goes_back_to_when_it_had_no_log(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path)
    (root / ".gitignore").write_text("!app.db\n!app.db-wal\n", encoding="utf-8")  # and nothing about the -shm
    shadow = ShadowRepo(root)
    before = shadow.snapshot("20261224-101010-aaaa/0")
    _runs(root, _add(1, "new"), end="kill")

    shadow.restore(before)

    assert _beside(root) == ["app.db"] and _read(root) == (300, 0)


WRITER = """
import sqlite3, sys, time
c = sqlite3.connect(sys.argv[1], isolation_level=None, timeout=20)
c.execute('pragma journal_mode=' + sys.argv[2]).fetchall()
print('open', flush=True)
for i in range(2000):
    c.execute('begin immediate')
    c.execute("insert into notes values('new ' || hex(randomblob(900)))")
    c.execute("update notes set text = 'new ' || hex(randomblob(60)) where rowid % 7 = ?", (i % 7,))
    c.execute('commit')
    time.sleep(0.02)
"""


@pytest.mark.parametrize("mode", ["wal", "delete"])
def test_a_snapshot_is_taken_whole_while_the_app_writes(tmp_path: Path, mode: str) -> None:
    root = _kept_in_git(tmp_path, mode=mode)
    _runs(root, "create index by_text on notes(text)", mode=mode)
    shadow = ShadowRepo(root)
    app = subprocess.Popen([sys.executable, "-c", WRITER, str(root / "app.db"), mode], stdout=subprocess.PIPE, text=True)
    try:
        assert app.stdout is not None and app.stdout.readline()
        taken = [shadow.snapshot() for _ in range(8)]  # git says "confused by unstable object source data" of a file that changes
    finally:
        app.kill()
        app.communicate()

    counts = []
    for commit in taken:
        shadow.restore(commit)
        counts.append(_read(root)[0])
    assert counts == sorted(counts) and counts[0] >= 300


def _acts_once_the_file_is_read(monkeypatch: pytest.MonkeyPatch, act: Callable[[], None]) -> list[str]:
    """The app does something after a snapshot read the database and before it read the log."""
    copy, acted = databases.copy, []

    def then(source: Path, to: Path) -> str | None:
        read = copy(source, to)
        if source.name == "app.db" and not acted:
            acted.append("yes")
            act()
        return read

    monkeypatch.setattr(databases, "copy", then)
    return acted


def test_an_app_that_closes_while_a_snapshot_is_taken_loses_it_no_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _kept_in_git(tmp_path)
    _runs(root, _add(40, "new"), end="kill")
    shadow = ShadowRepo(root)
    acted = _acts_once_the_file_is_read(monkeypatch, lambda: _runs(root, "select 1"))  # its log goes into the file

    taken = shadow.snapshot()
    _runs(root, "delete from notes")
    shadow.restore(taken)

    assert acted and _read(root) == (340, 40)


def test_a_log_that_starts_anew_while_a_snapshot_is_taken_does_not_damage_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _kept_in_git(tmp_path)
    _runs(root, _add(6000, "old" * 30))
    _runs(root, "update notes set text = 'new ' || text where rowid between 101 and 4000", end="kill")
    then = "pragma wal_checkpoint(restart); update notes set text = 'newer' where rowid > 6290; create index by_text on notes(text)"
    shadow = ShadowRepo(root)
    acted = _acts_once_the_file_is_read(monkeypatch, lambda: _runs(root, then, end="kill"))

    taken = shadow.snapshot()
    _runs(root, "delete from notes")
    shadow.restore(taken)

    assert acted and _read(root) == (6300, 3910)


def test_a_database_that_never_stands_still_is_said_and_not_recorded_half(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _kept_in_git(tmp_path)
    shadow = ShadowRepo(root)
    copy, monotonic, passed = databases.copy, time.monotonic, [0.0]

    def written(source: Path, to: Path) -> str | None:
        read = copy(source, to)
        _runs(root, _add(1, "new"))
        passed[0] += 5
        return read

    monkeypatch.setattr(databases, "copy", written)
    monkeypatch.setattr(databases.time, "monotonic", lambda: monotonic() + passed[0])

    with pytest.raises(SnapshotError, match=r"app\.db.*Stop your app"):
        shadow.snapshot()


def _refuses_the_journal(monkeypatch: pytest.MonkeyPatch, refused: Callable[[int], bool]) -> list[int]:
    """Windows still lists a file that is being deleted, and answers "Permission denied" to who opens it (#431).

    ``refused`` is asked with the number of the opening, from 1. After one that was refused and is not again, the file is gone.
    """
    opened, openings = Path.open, []

    def open_or_not(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.name == "app.db-journal":
            openings.append(len(openings) + 1)
            if refused(openings[-1]):
                if not refused(openings[-1] + 1):
                    self.unlink()
                raise PermissionError(13, "Permission denied", str(self))
        return opened(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_or_not)
    return openings


@pytest.mark.parametrize("moment", [1, 2], ids=["when it is copied", "when it is compared"])
def test_a_journal_that_sqlite_deletes_at_that_moment_does_not_fail_the_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moment: int
) -> None:
    root = _kept_in_git(tmp_path, mode="delete")
    (root / "app.db-journal").write_bytes(b"\0" * 512)  # a transaction that has ended
    shadow = ShadowRepo(root)
    monkeypatch.setattr(databases, "_PATIENCE", 0.0)  # nor when the machine stalled for longer than that
    openings = _refuses_the_journal(monkeypatch, lambda number: number == moment)

    taken = shadow.snapshot()
    assert openings == list(range(1, moment + 1))  # it was gone after that
    _runs(root, "delete from notes", mode="delete")
    shadow.restore(taken)

    assert _beside(root) == ["app.db"] and _read(root) == (300, 0)


def test_a_journal_that_can_never_be_opened_is_named_and_nothing_is_recorded_without_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _kept_in_git(tmp_path, mode="delete")
    (root / "app.db-journal").write_bytes(b"\0" * 512)
    shadow = ShadowRepo(root)
    monkeypatch.setattr(databases, "_PATIENCE", 0.2)
    openings = _refuses_the_journal(monkeypatch, lambda _number: True)

    with pytest.raises(SnapshotError, match=r"app\.db could not be recorded: .*Permission denied.*app\.db-journal"):
        shadow.snapshot("20261225-101010-aaaa/0")
    assert len(openings) > 1
    assert "20261225-101010-aaaa" not in shadow._git("for-each-ref")


def test_a_database_that_was_only_read_is_no_change(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path)
    shadow = ShadowRepo(root)
    before = shadow.snapshot()
    app = sqlite3.connect(root / "app.db")
    app.execute("select count(*) from notes").fetchall()
    assert (root / "app.db-wal").stat().st_size == 0  # SQLite makes it for a reader too

    assert shadow.changed_paths(before, shadow.snapshot()) == []
    app.close()


@pytest.mark.parametrize("is_open", [True, False])
def test_a_database_the_agent_makes_git_ignore_is_never_lost(tmp_path: Path, is_open: bool) -> None:
    root = _kept_in_git(tmp_path)
    shadow = ShadowRepo(root)
    before = shadow.snapshot("20261224-101010-aaaa/0")
    app = sqlite3.connect(root / "app.db", isolation_level=None)
    app.execute(EDITS)
    if not is_open:
        app.close()
    (root / ".gitignore").write_text("*.db*\n", encoding="utf-8")  # the agent
    shadow.restore(before)  # a run goes back; Windows cannot replace a database that is open
    app.close()
    (root / ".gitignore").write_text("*.db*\n", encoding="utf-8")
    _runs(root, _add(1, "new"))
    rows = _read(root)

    undo = shadow.snapshot("20261224-101010-aaaa/undo")
    shadow.restore(before)
    assert _read(root) == (300, 0)
    shadow.restore(undo)

    assert _read(root) == rows and rows[0] == 301


def test_a_database_that_is_as_it_was_is_not_touched_by_a_restore(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path)
    app = sqlite3.connect(root / "app.db", isolation_level=None)
    app.execute("insert into notes values('new')")
    shadow = ShadowRepo(root)
    before = shadow.snapshot()
    (root / "app.js").write_text("2\n", encoding="utf-8")
    files = {name: (root / name).stat().st_ino for name in _beside(root)}

    assert shadow.restore(before) == []  # under an app that runs, other files in their place would split it from its rows

    assert {name: (root / name).stat().st_ino for name in _beside(root)} == files
    assert (root / "app.js").read_text(encoding="utf-8") == "1\n"
    app.execute("insert into notes values('new')")
    app.close()
    assert _read(root) == (302, 2)


def test_a_restore_names_the_database_it_left(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path)
    shadow = ShadowRepo(root)
    before = shadow.snapshot()
    app = sqlite3.connect(root / "app.db", isolation_level=None)
    app.execute(EDITS)

    left = shadow.restore(before)
    app.close()

    assert left == (["app.db"] if os.name == "nt" else [])
    assert _read(root) == ((300, 60) if left else (300, 0))
    assert not [path.name for path in root.iterdir() if path.name.startswith(".contexer-")]


def test_a_folder_that_has_the_name_of_a_log_is_left_alone(tmp_path: Path) -> None:
    root = _kept_in_git(tmp_path)
    shadow = ShadowRepo(root)
    before = shadow.snapshot()
    _runs(root, _add(1, "new"))
    (root / "app.db-journal").mkdir()
    (root / "app.db-journal" / "mine.txt").write_text("mine", encoding="utf-8")

    shadow.restore(before)

    assert (root / "app.db-journal" / "mine.txt").read_text(encoding="utf-8") == "mine"
    (root / "app.db-journal" / "mine.txt").unlink()
    (root / "app.db-journal").rmdir()
    assert _read(root) == (300, 0)


def test_the_folder_of_a_database_that_a_restore_removes_goes_with_it(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    (root / ".gitignore").write_text("*.db\n!app.db\n", encoding="utf-8")
    (root / "app.db").unlink(missing_ok=True)
    shadow = ShadowRepo(root)
    before = shadow.snapshot()
    (root / "data").mkdir()
    _runs(root / "data", "create table notes(text)")
    made = shadow.snapshot()
    assert shadow.created_paths(before, made) == ["data/app.db"]

    shadow.restore(before)
    assert not (root / "data").exists()
    shadow.restore(made)
    assert (root / "data" / "app.db").is_file()


def test_a_changed_file_is_named_as_it_is_called(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    shadow = ShadowRepo(root)
    before = shadow.snapshot()
    (root / "größe 数据.txt").write_text("1\n", encoding="utf-8")
    after = shadow.snapshot()

    # git writes "gr\\303\\266..." of it, a name that no file has
    assert shadow.changed_paths(before, after) == shadow.created_paths(before, after) == ["größe 数据.txt"]


def test_a_database_whose_place_cannot_be_taken_stays_the_one_it_was(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _kept_in_git(tmp_path)
    shadow = ShadowRepo(root)
    before = shadow.snapshot()
    _runs(root, EDITS, end="kill")
    rename = os.rename

    def full(a: Path, b: Path) -> None:
        if "-new-" in a.name and b.name == "app.db":
            raise OSError("no space left")
        rename(a, b)

    monkeypatch.setattr(databases.os, "rename", full)
    with pytest.raises(SnapshotError, match="no space left"):
        shadow.restore(before)
    monkeypatch.undo()

    assert _beside(root) == ["app.db", "app.db-shm", "app.db-wal"] and _read(root) == (300, 60)
    assert not [path.name for path in root.iterdir() if path.name.startswith(".contexer-")]
    assert "app.db" in shadow._git("ls-files").split()  # the next snapshot holds it
    shadow.restore(before)
    assert _read(root) == (300, 0)


def test_a_database_that_cannot_get_its_name_back_is_kept_and_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _kept_in_git(tmp_path)
    shadow = ShadowRepo(root)
    before = shadow.snapshot()
    _runs(root, EDITS)
    rename = os.rename

    def lost(a: Path, b: Path) -> None:
        if b.name == "app.db":
            raise OSError("the drive is gone")
        rename(a, b)

    monkeypatch.setattr(databases.os, "rename", lost)
    with pytest.raises(SnapshotError, match=r"app\.db is now called \.contexer-\w+-old-app\.db") as error:
        shadow.restore(before)
    monkeypatch.undo()

    kept = next(word for word in str(error.value).replace(",", "").split() if word.startswith(".contexer-"))
    (root / kept).rename(root / "app.db")
    assert _read(root) == (300, 60)


def test_a_restore_that_replaces_the_folder_of_a_database_by_a_file(tmp_path: Path) -> None:
    root = _shop(tmp_path)
    (root / ".gitignore").write_text("*.db\n!app.db\n", encoding="utf-8")
    (root / "data").write_text("a file\n", encoding="utf-8")
    shadow = ShadowRepo(root)
    before = shadow.snapshot()
    (root / "data").unlink()
    (root / "data").mkdir()
    _runs(root / "data", "create table notes(text)")
    made = shadow.snapshot()

    shadow.restore(before)
    assert (root / "data").read_text(encoding="utf-8") == "a file\n"
    shadow.restore(made)
    assert (root / "data" / "app.db").is_file()
