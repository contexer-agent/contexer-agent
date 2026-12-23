"""A committed `.npmrc` is a risk when it holds a written-out credential, not for its name (#332).

The value of a credential must reach neither the output nor a failure of these tests: each test asks whether
the text holds it before the assertion, and a parameter has `<credential>` in its place, so pytest has only a
True or a False to print.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexer.cli import app
from contexer.riskscan import scan_project

VALUE = "made-up-" + "Zq7Rk2ZpX9"  # in two halves so no scanner takes this file for a leak
HOST = "//npm.example.com/:"
IN_ITS_PLACE = "<credential>"  # what a test writes; `_messages` puts the value there


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    (root / "index.html").write_text("<h1>hi</h1>\n", encoding="utf-8")
    _git(root, "init", "--quiet", "-b", "main")
    return root


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _messages(repo: Path, content: str, name: str = ".npmrc", tracked: bool = True, encoding: str = "utf-8") -> list[str]:
    file = repo / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content.replace(IN_ITS_PLACE, VALUE).encode(encoding))
    if tracked:
        _git(repo, "add", "-A")  # in the index is what `git ls-files` calls tracked
    found = [risk.message for risk in scan_project(repo)]
    leaked = VALUE in " ".join(found)
    assert not leaked, "a message holds the value of the credential"
    return found


@pytest.mark.parametrize(
    "content",
    [
        "# npm 7 changed how peers are resolved\n; and this stays\nlegacy-peer-deps=true\n",
        HOST + "_authToken=${NPM_TOKEN}\n",
        HOST + "_authToken = \"${NPM_TOKEN}\"  # set in CI\n",
        "_authToken=${NPM_TOKEN?}\n_auth=${NPM_AUTH-}\n",
        HOST + "username=ci\n" + HOST + "email=ci@example.com\n" + HOST + "always-auth=true\n" + HOST + "certfile=certs/ci.pem\n",
        "@acme:registry=https://npm.example.com/\nregistry=https://${USER}:${PASS}@npm.example.com/\n",
        HOST + "_authToken=\n",
        "",
    ],
    ids=["setting", "reference", "quoted", "optional", "harmless", "registry", "empty value", "empty file"],
)
@pytest.mark.parametrize("tracked", [True, False], ids=["committed", "not committed"])
def test_an_npmrc_with_no_credential_is_no_risk(repo: Path, content: str, tracked: bool) -> None:
    assert _messages(repo, content, tracked=tracked) == []


@pytest.mark.parametrize(
    "line, setting",
    [
        (HOST + "_authToken=" + IN_ITS_PLACE, "_authToken"),
        ("_auth = " + IN_ITS_PLACE, "_auth"),
        (HOST + '_password="' + IN_ITS_PLACE + '"', "_password"),
        (HOST + "_authToken=${NPM_TOKEN}" + IN_ITS_PLACE, "_authToken"),
        (HOST + "_authToken=${NPM_TOKEN:-" + IN_ITS_PLACE + "}", "_authToken"),
        (HOST + "something-new=" + IN_ITS_PLACE, "something-new"),
        ("registry=https://ci:" + IN_ITS_PLACE + "@npm.example.com/", "registry"),
        ("//ci:" + IN_ITS_PLACE + "@npm.example.com/:_authToken=" + IN_ITS_PLACE, "_authToken"),
    ],
    ids=["token", "auth", "password", "mixed", "fallback", "unknown", "address", "in the name"],
)
def test_a_written_out_credential_is_named_by_its_setting(repo: Path, line: str, setting: str) -> None:
    [message] = _messages(repo, "legacy-peer-deps=true\n" + line + "\n")
    named = f"`{setting}`" in message and ".npmrc:2" in message and "history" in message
    assert named


def test_an_npmrc_in_a_folder_is_read_the_same_way(repo: Path) -> None:
    assert _messages(repo, "save-exact=true\n", name="web/.npmrc") == []
    [message] = _messages(repo, HOST + "_authToken=" + IN_ITS_PLACE + "\n", name="web/.npmrc")
    assert "web/.npmrc:1" in message


def test_one_with_a_credential_that_is_not_ignored_is_still_named(repo: Path) -> None:
    [message] = _messages(repo, "_auth=" + IN_ITS_PLACE + "\n", tracked=False)
    assert "not ignored by git" in message


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le"])
def test_one_that_cannot_be_read_is_judged_by_its_name(repo: Path, encoding: str) -> None:
    [message] = _messages(repo, "_auth=" + IN_ITS_PLACE + "\n", encoding=encoding)
    assert "holds secrets" in message


def test_doctor_names_the_setting_and_never_the_value(repo: Path) -> None:
    (repo / ".npmrc").write_text(HOST + "_authToken=" + VALUE + "\n", encoding="utf-8")
    _git(repo, "add", "-A")
    out = "".join(CliRunner().invoke(app, ["doctor", "--dir", str(repo)]).output.split())  # the table folds long lines
    leaked, named = VALUE in out, "_authToken" in out
    assert named and not leaked
