"""``pytest --no-browser``: what CI runs on macOS and Windows, where no Chromium is installed."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

A_BROWSER_FOR_THE_FILE = '''
import pytest
from playwright.sync_api import sync_playwright

@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as started:
        browser = started.chromium.launch()
        yield browser
        browser.close()

def test_one(browser):
    assert browser.new_page()

def test_two(browser):
    assert browser.new_page()

def test_of_no_browser():
    pass
'''


def test_a_browser_that_is_started_once_for_a_file_skips_its_tests(tmp_path: Path) -> None:
    """The fixtures of a file are set up before those of a test, and found the launch that nothing had replaced yet."""
    (tmp_path / "test_shared.py").write_text(A_BROWSER_FOR_THE_FILE, encoding="utf-8")
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join((str(HERE), str(HERE.parent / "src"))),
        "PLAYWRIGHT_BROWSERS_PATH": str(tmp_path / "none"),  # as on a machine that has none
    }
    ran = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider", "--no-browser", "--rootdir", str(tmp_path), "-rs", "test_shared.py"],
        cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )  # fmt: skip
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert re.search(r"1 passed, 2 skipped", ran.stdout), ran.stdout
