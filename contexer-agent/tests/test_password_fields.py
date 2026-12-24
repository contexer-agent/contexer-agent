"""What a password field holds is not in the text a page is read as, however the browser prints it.

The tree of a page goes into prompts, reports and `result.json`. Playwright prints a value as YAML: one that YAML
would read as a number, a word like `true` or a pair (`a: b`) stands in quotes, and white space is made one space.
"""

from __future__ import annotations

import html

import pytest
from playwright.async_api import async_playwright

from contexer.observer.playwright import capture_ui_snapshot

pytestmark = pytest.mark.anyio

VALUES = ["hunter2word", "48151623", "a: b#1", "true", "-leading", "it's", " spaced ", "two  spaces", "[x]", 'q"uo\\te: 1', "tail:", "12:30"]


async def _read(body: str, script: str = "() => {}") -> str:
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            page = await browser.new_page()
            await page.set_content(body)
            await page.evaluate(script)
            return await capture_ui_snapshot(page)
        finally:
            await browser.close()


async def test_no_value_of_a_password_field_is_read() -> None:
    fields = "".join(f'<label>Password {n} <input type="password" value="{html.escape(value)}"></label>' for n, value in enumerate(VALUES))
    seen = await _read(f"<main>{fields}<label>Seats <input value='48'></label></main>")
    lines = [line for line in seen.splitlines() if "textbox" in line]
    assert [line.split('": ', 1)[1] for line in lines] == ["••••••"] * len(VALUES) + ['"48"']


async def test_a_field_whose_password_is_shown_and_one_in_a_shadow_root_are_read_without_it() -> None:
    seen = await _read(
        '<main><label>PIN <input type="text" autocomplete="current-password" value="48151623"></label><div id="host"></div></main>',
        "() => { document.getElementById('host').attachShadow({mode: 'open'}).innerHTML = "
        "'<label>Secret <input type=\"password\" value=\"made-up-word\"></label>' }",
    )
    assert 'textbox "PIN": ••••••' in seen and 'textbox "Secret": ••••••' in seen
