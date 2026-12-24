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
CREDENTIALS = {  # in the shape of a real one
    "plain": VALUE,
    "github": "ghp" + "_" + "Zq7Rk2ZpX9" * 4,
    "npm": "npm" + "_" + "Zq7Rk2ZpX9" * 4,
    "of a kind nobody knows": "Zq7Rk2" * 4,
}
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


def _messages(repo: Path, content: str, name: str = ".npmrc", tracked: bool = True, encoding: str = "utf-8", kind: str = "plain") -> list[str]:
    """What the scan says of ``content``. ``kind`` names the credential: pytest prints a helper's arguments."""
    file = repo / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content.replace(IN_ITS_PLACE, CREDENTIALS[kind]).encode(encoding))
    if tracked:
        _git(repo, "add", "-A")  # in the index is what `git ls-files` calls tracked
    found = [risk.message for risk in scan_project(repo)]
    leaked = CREDENTIALS[kind] in " ".join(found)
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
        "registry=https://ci@npm.example.com:8443/@acme/\n//npm.example.com:4873/@acme/:username=ci@example.com\n",
        "# _authToken=<your token>\n# _authToken=${NPM_TOKEN}\n# _authToken=YOUR_TOKEN\n# key = what opens it\n"
        "# registry=https://user:password@npm.example.com/\n",
        HOST + "_authToken=\n",
        "",
    ],
    ids=["setting", "reference", "quoted", "optional", "harmless", "registry", "port and scope", "comments", "empty value", "empty file"],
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
        (HOST + "_AUTHTOKEN=" + IN_ITS_PLACE, "_authToken"),
        ("_auth[]=" + IN_ITS_PLACE, "_auth"),
        ("; _authToken=" + IN_ITS_PLACE, "_authToken"),
        ("#" + HOST + "_authToken = " + IN_ITS_PLACE, "_authToken"),
        ("registry=https://ci:ab/" + IN_ITS_PLACE + "@npm.example.com/", "registry"),
        ("https-proxy=http://ci:" + IN_ITS_PLACE + "@proxy.example.com:8080/", "https-proxy"),
        ("# registry=https://ci:" + IN_ITS_PLACE + "@npm.example.com/", "registry"),
        ("registry=https://ci:" + IN_ITS_PLACE + "@npm.example.com/", "registry"),
        ("//ci:" + IN_ITS_PLACE + "@npm.example.com/:_authToken=" + IN_ITS_PLACE, "_authToken"),
    ],
    ids=[
        "token", "auth", "password", "mixed", "fallback", "other case", "list", "comment", "comment with a host", "slash in the password",
        "proxy", "address in a comment", "address", "in the name",
    ],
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


@pytest.mark.parametrize("kind", ["github", "npm"])
@pytest.mark.parametrize(
    "line",
    ["<credential>", "<credential>=", HOST + "<credential>=x", "//<credential>=x", "@<credential>:registry=https://a.example.com/",
     "# <credential>", "registry=https://<credential>@npm.example.com/", "registry=https://<credential>:@npm.example.com/"],
    ids=["alone", "as the name", "after the host", "as the host", "as the scope", "comment", "as the user", "as the user, no password"],
)
def test_a_token_in_any_place_is_found_and_never_printed(repo: Path, line: str, kind: str) -> None:
    found = _messages(repo, line + "\n", kind=kind)  # asserts that no message holds it
    assert len(found) == 1 and ".npmrc:1" in found[0]


def test_a_setting_contexer_does_not_know_is_not_named(repo: Path) -> None:
    """Text of the file is never repeated: what stands where a name belongs can be the credential."""
    [message] = _messages(repo, HOST + IN_ITS_PLACE + "=x\n")
    [other] = _messages(repo, HOST + "something-new=" + IN_ITS_PLACE + "\n")
    assert "in a setting" in message and "in a setting" in other and "something-new" not in other


def test_a_token_no_rule_knows_is_flagged_as_the_user_of_an_address(repo: Path) -> None:
    [message] = _messages(repo, "registry=https://" + IN_ITS_PLACE + "@npm.example.com/\n", kind="of a kind nobody knows")
    assert "`registry`" in message
