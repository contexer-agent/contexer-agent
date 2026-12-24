"""Base abstractions and error hierarchy for Contexer LLM providers."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from contexer.addresses import without_credentials_in


def _mask_api_key_match(match: re.Match[str]) -> str:
    val = match.group(0)
    if val.startswith("sk-or-v1-"):
        return "sk-or-v1-...[MASKED]"
    if val.startswith("AIza"):
        return "AIza...[MASKED]"
    if val.startswith("sk-"):
        return "sk-...[MASKED]"
    if val.startswith("github_pat_"):
        return "github_pat_...[MASKED]"
    if val.startswith("gh"):  # which kind it is (`ghp_`, `ghs_`), and nothing of the token
        return f"{val[:4]}...[MASKED]"
    return "...[MASKED]"


# Patterns to mask OpenRouter, OpenAI and Google API keys, and GitHub tokens. A key starts a word: "sk-" in the middle of
# one ("task-remaining-count-label", a test id or a class name) is not a key, and masking it would change
# the names in a diff or a page snapshot that an agent is asked to work with. In JSON text a key on a
# new line follows the two characters "\n", so a letter that is the end of such an escape does not count. Nor does
# the letter that ends a terminal's colour code ("[31m"), whether the escape before it is a character or written out.
_AFTER_AN_ESCAPE = r"(?<=\\[nrt])|(?<=\[m)|" + "|".join(rf"(?<=\[[0-9;]{{{n}}}[A-Za-z])" for n in range(1, 17))
_KEY_START = rf"(?:(?<![0-9A-Za-z])|{_AFTER_AN_ESCAPE})"
# GitHub's tokens, for the masking here and for the review and the push guards (``crew/reviewer.py``). `ghs_` with
# 36 letters and digits, or, since 2026, `ghs_APPID_JWT` (some 520 characters): the JWT begins with "eyJ", and a
# start of one that was cut counts. A name with words after `ghs_` is neither.
GITHUB_TOKEN = re.compile(
    rf"(?=g)(?:(?<![0-9A-Za-z_])|{_AFTER_AN_ESCAPE})"
    r"(?:gh[pousr]_(?:(?:[0-9A-Za-z.]{1,40}_)?eyJ[0-9A-Za-z_-]{10,}(?:\.[0-9A-Za-z_-]+){0,2}|[0-9A-Za-z]{30,})|github_pat_[0-9A-Za-z_]{30,})"
)
_API_KEY_PATTERNS = [
    re.compile(r"(?=sk-)" + _KEY_START + r"sk-or-v1-[0-9a-zA-Z\-_]{20,}"),
    re.compile(r"(?=sk-)" + _KEY_START + r"sk-[0-9a-zA-Z\-_]{20,}"),
    re.compile(r"(?=AIza)" + _KEY_START + r"AIza[0-9A-Za-z\-_]{35}"),
    GITHUB_TOKEN,
]


def sanitize_sensitive_text(text: str, sensitive_values: list[str] | None = None) -> str:
    """Mask known API key patterns and explicit secret values from text, and drop the user and password of a web address."""
    if not text:
        return text

    sanitized = without_credentials_in(text)
    for pattern in _API_KEY_PATTERNS:
        sanitized = pattern.sub(_mask_api_key_match, sanitized)

    if sensitive_values:
        for secret in sensitive_values:
            if secret and len(secret) >= 4:
                if secret.startswith("sk-or-v1-"):
                    mask = "sk-or-v1-...[MASKED]"
                elif secret.startswith("AIza"):
                    mask = "AIza...[MASKED]"
                elif secret.startswith("sk-"):
                    mask = "sk-...[MASKED]"
                else:
                    mask = f"{secret[:3]}...[MASKED]"
                sanitized = sanitized.replace(secret, mask)

    return sanitized


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class LLMError(Exception):
    """Base exception for all LLM provider errors."""

    def __init__(self, message: str, original_error: Exception | None = None) -> None:
        clean_msg = sanitize_sensitive_text(message)
        super().__init__(clean_msg)
        self.original_error = original_error


class LLMAuthenticationError(LLMError):
    """Raised when the API key is missing or invalid."""


class LLMRateLimitError(LLMError):
    """Raised when rate limits or quotas are exceeded."""


class LLMNetworkError(LLMError):
    """Raised when connection or network timeouts occur."""


class LLMModelUnavailableError(LLMError):
    """Raised when the requested model is unknown, deprecated, or unavailable."""


# A provider's dated snapshot of a model: "-2026-03-05" or "-20260305" at the end of its name.
_SNAPSHOT_DATE = re.compile(r"-(?:19|20)\d{2}-?(?:0[1-9]|1[0-2])-?(?:0[1-9]|[12]\d|3[01])$")


def same_model(asked: str, served: str) -> bool:
    """Whether the model that answered is the one that was asked for.

    Azure and OpenAI answer with the dated snapshot of the name asked (``gpt-5.4`` as ``gpt-5.4-2026-03-05``).
    That is the same model. Two different snapshots are not, and neither is ``gpt-5.4-mini``.
    """
    a, s = asked.strip().lower(), served.strip().lower()
    return a == s or _SNAPSHOT_DATE.sub("", s) == a or _SNAPSHOT_DATE.sub("", a) == s


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------


@dataclass
class LLMResponse:
    """Complete response returned from an LLM call."""

    text: str = ""
    model: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Abstract Provider Interface
# ---------------------------------------------------------------------------


class LLMProvider(ABC):
    """Abstract provider interface for language model backends.

    Any provider (OpenRouter, OpenAI, Anthropic, local models) must implement
    this interface, ensuring the Contexer agent remains decoupled from
    specific LLM vendors.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Name of the provider (e.g., 'openrouter', 'anthropic')."""

    @property
    @abstractmethod
    def model(self) -> str:
        """Active model identifier."""

    @abstractmethod
    async def generate(
        self,
        prompt: str | list[Any],
        system_instruction: str | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        """Generate a complete response for a prompt."""

    @abstractmethod
    def validate_configuration(self) -> tuple[bool, str | None]:
        """Validate if required credentials and options are present.

        Returns:
            A tuple of (is_valid, error_message). Does not make network requests.
        """
