"""Data models for browser observations."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field


class BrowserObservation(BaseModel):
    """Structured capture of a webpage's runtime state via Playwright."""

    url: str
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
    status_code: int | None = None
    screenshot_path: str | None = None
    screenshot_base64: str | None = None
    success: bool = True
    error: str | None = None

    def masked(self, mask: Callable[[str], str]) -> BrowserObservation:
        """A copy with ``mask`` applied to every text the page could have put something in (not the screenshot)."""
        texts = ("url", "page_title", "visible_text", "html", "ui_snapshot")
        lists = ("console_errors", "console_warnings", "page_errors", "network_errors", "interactive_elements", "headings")
        update: dict[str, object] = {name: mask(getattr(self, name)) for name in texts}
        update.update({name: [mask(item) for item in getattr(self, name)] for name in lists})
        update["error"] = mask(self.error) if self.error else self.error
        return self.model_copy(update=update)

    @property
    def has_errors(self) -> bool:
        """True if there are console errors, uncaught exceptions, failed requests to the app, or network failure."""
        return not self.success or bool(self.console_errors) or bool(self.page_errors) or bool(self.network_errors)
