"""Keep credential material out of text copied from transport errors.

``h11``, the HTTP/1.1 library under ``httpx``, refuses a header value that
has whitespace at its edges or a control character in it. Its error text is
``Illegal header value b'Bearer <token>\\n'``, which holds the whole header
value, and ``httpx`` raises that text as ``LocalProtocolError``. Every site
that copies the text of an ``httpx`` error into a
:class:`~mixpanel_headless.exceptions.MixpanelHeadlessError` message or
``details`` calls :func:`safe_transport_error` first, and chains only the
cause that it returns.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import NamedTuple

import httpx

LOCAL_PROTOCOL_ERROR_MESSAGE = (
    "request rejected before it was sent (check credentials and custom "
    "header values for whitespace or control characters)"
)
"""Fixed text used in place of the text of an ``httpx.LocalProtocolError``."""

REDACTED = "[REDACTED]"
"""Text that replaces a masked value."""

_MIN_SECRET_LENGTH = 8
"""Shortest header value that is masked.

A mask for a shorter value (a flag such as ``1`` or ``true``) would rewrite
unrelated parts of the error text, and a credential is longer than this.
"""

_CONTENT_NEGOTIATION_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "accept-language",
        "content-encoding",
        "content-length",
        "content-type",
        "user-agent",
    }
)
"""Lowercase names of request headers whose values are never credentials."""

_AUTH_SCHEME_VALUE = re.compile(r"\b(Bearer|Basic)\s+[^\s'\"]+", re.IGNORECASE)


class SafeTransportError(NamedTuple):
    """What a library exception may carry from a transport error."""

    text: str
    """The error text, with credential material removed."""

    cause: BaseException | None
    """The exception to chain with ``raise ... from``, or ``None``."""


def _header_secrets(headers: Mapping[str, str]) -> list[str]:
    """Return the header values to mask in error text, longest first.

    Each value gives two candidates: the whole value, and the part after
    the first space (the credential of ``<scheme> <credential>``). Both
    have their surrounding whitespace removed, because an error can quote
    the value without it.

    Args:
        headers: The headers of the failed request.

    Returns:
        The candidates of at least ``_MIN_SECRET_LENGTH`` characters, from
        every header that is not a content-negotiation header.
    """
    secrets: set[str] = set()
    for name, value in headers.items():
        if name.lower() in _CONTENT_NEGOTIATION_HEADERS:
            continue
        whole = value.strip()
        credential = whole.partition(" ")[2].strip()
        secrets.update(
            candidate
            for candidate in (whole, credential)
            if len(candidate) >= _MIN_SECRET_LENGTH
        )
    return sorted(secrets, key=len, reverse=True)


def safe_transport_error(
    error: BaseException, headers: Mapping[str, str] | None = None
) -> SafeTransportError:
    """Return the text and cause of a transport error without credentials.

    An ``httpx.LocalProtocolError`` is raised before the request leaves the
    process, and its text is built from the request, so the whole text is
    replaced by :data:`LOCAL_PROTOCOL_ERROR_MESSAGE`. In any other error
    text, the values of ``headers`` and every ``Bearer ...`` or ``Basic ...``
    value are masked.

    The original exception is returned as the cause only when its text
    needed no change. A chained exception prints its own text in a
    traceback, so an exception whose text held a credential is not chained.

    Args:
        error: The exception raised by ``httpx``.
        headers: The headers of the failed request. Values shorter than
            eight characters, and the values of content-negotiation headers
            such as ``User-Agent``, are not masked.

    Returns:
        The safe text, and the exception to chain or ``None``.

    Example:
        ```python
        try:
            response = client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            safe = safe_transport_error(exc, headers)
            raise MixpanelHeadlessError(
                f"HTTP error: {safe.text}", code="HTTP_ERROR"
            ) from safe.cause
        ```
    """
    if isinstance(error, httpx.LocalProtocolError):
        return SafeTransportError(LOCAL_PROTOCOL_ERROR_MESSAGE, None)
    original = str(error)
    text = original
    for secret in _header_secrets(headers or {}):
        text = text.replace(secret, REDACTED)
    text = _AUTH_SCHEME_VALUE.sub(rf"\1 {REDACTED}", text)
    return SafeTransportError(text, error if text == original else None)
