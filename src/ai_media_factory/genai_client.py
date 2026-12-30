import re
import time
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

DEFAULT_API_VERSION = "v1beta"
DEFAULT_TIMEOUT_MS = 300_000
IMAGE_TIMEOUT_MS = 180_000

T = TypeVar("T")

_SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"([?&](?:key|api_key|token)=)[^&\s\"']+", re.IGNORECASE),
    re.compile(r"((?:api[_-]?key|x-goog-api-key)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]+", re.IGNORECASE),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
)

_TRANSIENT_STATUS_CODES = {408, 429, 500, 502, 503, 504}
_TRANSIENT_SUBSTRINGS = (
    "429",
    "500",
    "502",
    "503",
    "504",
    "rate limit",
    "resource exhausted",
    "temporarily unavailable",
    "service unavailable",
    "deadline exceeded",
    "timed out",
    "timeout",
    "overloaded",
    "connection reset",
)


def create_genai_client(
    api_key: str,
    *,
    api_version: str = DEFAULT_API_VERSION,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> Any:
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError(
            "google-genai is required for AI generation providers. "
            "Install it with `pip install -e '.[ai]'` or `pip install -e '.[dev]'`."
        ) from exc
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(api_version=api_version, timeout=timeout_ms),
    )


def redact_secrets(text: str, extra_secrets: Sequence[str] = ()) -> str:
    redacted = text
    for secret in extra_secrets:
        value = secret.strip()
        if value:
            redacted = redacted.replace(value, "[REDACTED]")
    redacted = _SECRET_PATTERNS[0].sub("[REDACTED]", redacted)
    for pattern in _SECRET_PATTERNS[1:]:
        redacted = pattern.sub(r"\1[REDACTED]", redacted)
    return redacted


def is_transient_error(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    for attr in ("status_code", "code"):
        value = getattr(exc, attr, None)
        if isinstance(value, int) and value in _TRANSIENT_STATUS_CODES:
            return True
    message = str(exc).lower()
    return any(token in message for token in _TRANSIENT_SUBSTRINGS)


def call_with_retry(
    operation: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[T, int]:
    """Run an operation with bounded exponential backoff on transient failures.

    Returns ``(result, retry_count)``.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1.")
    retries = 0
    for attempt in range(1, max_attempts + 1):
        try:
            return operation(), retries
        except Exception as exc:
            if attempt >= max_attempts or not is_transient_error(exc):
                raise
            retries += 1
            sleep(base_delay * (2 ** (attempt - 1)))
    raise AssertionError("Unreachable retry loop exit.")
