"""Data models for browser observations."""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, model_validator

from contexer.addresses import without_credentials
from contexer.observer.network import without_tokens
from contexer.pagefacts import PageFields, PageRow


class BrowserObservation(BaseModel):
    """Structured capture of a webpage's runtime state via Playwright."""

    url: str  # the address that was asked for
    # The address that was opened, with the user name and password it was given with: what a check is run on and
    # another page is opened from. Never written to a file or shown; ``url`` is the one without them.
    address: str = Field(default="", exclude=True, repr=False)
    # Where the browser was when the page was read, as `page_address` gives it: an app may send it on (#342).
    landed_url: str = ""
    # Checks are drafted from it, and all it showed when the time was up is that it loads (#419).
    loading: bool = Field(default=False, exclude=True)
    page_title: str = ""
    visible_text: str = ""
    html: str = ""
    console_errors: list[str] = Field(default_factory=list)
    console_warnings: list[str] = Field(default_factory=list)
    page_errors: list[str] = Field(default_factory=list)
    # Requests to the app that count as errors under `[checks] network_errors`: "GET /api/boom 500".
    network_errors: list[str] = Field(default_factory=list)
    interactive_elements: list[str] = Field(default_factory=list)
    headings: list[str] = Field(default_factory=list)
    # ARIA tree + data-testids + placeholders; grounds locators in checks.
    ui_snapshot: str = ""
    # All of it, for a draft: what the goal is about may stand after the part above (gate/grounding.py: page_for_goal, #351).
    # Only when the page was read to draft checks from, and never written to a run's folder.
    outline: str = Field(default="", exclude=True, repr=False)
    # What code read of its lists and forms (verification/readfacts.py), for a draft too.
    rows: list[PageRow] = Field(default_factory=list, exclude=True, repr=False)
    fields: list[PageFields] = Field(default_factory=list, exclude=True, repr=False)
    status_code: int | None = None
    screenshot_path: str | None = None
    screenshot_base64: str | None = None
    success: bool = True
    error: str | None = None
    # No browser could be started, and `error` says why: nothing is known of the app (#429).
    no_browser: bool = False

    @model_validator(mode="after")
    def _shown_without_credentials(self) -> BrowserObservation:
        self.address = self.address or self.url
        self.url = without_credentials(self.url)
        return self

    def masked(self, mask: Callable[[str], str]) -> BrowserObservation:
        """A copy with ``mask`` applied to every text the page could have put something in (not the screenshot)."""
        texts = ("url", "page_title", "visible_text", "html", "ui_snapshot", "outline")
        lists = ("console_errors", "console_warnings", "page_errors", "network_errors", "interactive_elements", "headings")
        update: dict[str, object] = {name: mask(getattr(self, name)) for name in texts}
        landed = urlsplit(mask(self.landed_url))
        update["landed_url"] = landed._replace(path=without_tokens(landed.path)).geturl()
        update.update({name: [mask(item) for item in getattr(self, name)] for name in lists})
        update["rows"] = [
            PageRow(heading=mask(r.heading), name=mask(r.name), texts=[mask(t) for t in r.texts], controls=[mask(c) for c in r.controls])
            for r in self.rows
        ]
        update["fields"] = [
            PageFields(heading=mask(f.heading), names=[mask(n) for n in f.names], also={mask(n): [mask(one) for one in also] for n, also in f.also.items()})
            for f in self.fields
        ]
        update["error"] = mask(self.error) if self.error else self.error
        return self.model_copy(update=update)

    @property
    def has_errors(self) -> bool:
        """True if there are console errors, uncaught exceptions, failed requests to the app, or network failure."""
        return not self.success or bool(self.console_errors) or bool(self.page_errors) or bool(self.network_errors)
