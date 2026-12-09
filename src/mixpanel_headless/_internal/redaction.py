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
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from mixpanel_headless._internal.client_metadata import get_user_agent

LOCAL_PROTOCOL_ERROR_MESSAGE = (
    "request rejected before it was sent (check credentials and custom "
    "header values for whitespace or control characters)"
)
"""Fixed text used in place of the text of an ``httpx.LocalProtocolError``."""

REDACTED = "[REDACTED]"
"""Text that replaces a masked value."""

_MIN_SECRET_LENGTH = 8
"""Shortest header value that is masked wherever it occurs.

A shorter value (a flag such as ``1`` or ``true``, or a short key) is masked
only where it stands alone. A mask for every occurrence would rewrite the
longer words that contain it.
"""

_LIBRARY_HEADER_VALUES: Mapping[str, str] = {"accept-encoding": "gzip"}
"""Lowercase header names and the fixed public value that the library sends.

The ``User-Agent`` value changes with the version and the entry point, so
:func:`_is_library_value` reads it from :func:`get_user_agent`.
"""

_AUTH_SCHEME_VALUE = re.compile(r"\b(Bearer|Basic)\s+[^\s'\"]+", re.IGNORECASE)
"""A ``Bearer`` or ``Basic`` scheme word and the value after it."""

_WORD_CHARACTERS = "A-Za-z0-9"
"""Characters that make a short value part of a longer word."""


class SafeTransportError(NamedTuple):
    """What a library exception may carry from a transport error."""

    text: str
    """The error text, with credential material removed."""

    cause: BaseException | None
    """The exception to chain with ``raise ... from``, or ``None``."""


def _shown_forms(value: str) -> set[str]:
    """Return the forms in which an error text can show a header value.

    Args:
        value: A header value, or the credential part of one.

    Returns:
        The value itself, and the text that ``repr`` gives it as a string
        and as bytes (without the quotes). The ``repr`` forms differ from the
        value when it holds a backslash, a quote, or a non-ASCII character.
    """
    forms = {value, repr(value)[1:-1]}
    for encoding in ("utf-8", "latin-1"):
        try:
            forms.add(repr(value.encode(encoding))[2:-1])
        except UnicodeEncodeError:
            continue
    return forms


def _is_library_value(name: str, value: str) -> bool:
    """Return whether a header holds the value that the library itself sets.

    Such a value is public, so it is not masked. The header name alone does
    not decide this: a custom header can use any name, ``User-Agent``
    included, and its value can be a credential.

    Args:
        name: The header name.
        value: The header value.

    Returns:
        ``True`` when ``value`` is the library's own value for ``name``.
    """
    lowered = name.lower()
    if lowered == "user-agent":
        return value == get_user_agent()
    return _LIBRARY_HEADER_VALUES.get(lowered) == value


def _header_secrets(headers: Mapping[str, str]) -> list[str]:
    """Return the header values to mask in error text, longest first.

    Each value gives two candidates: the whole value, and the part after
    the first space (the credential of ``<scheme> <credential>``). Both
    have their surrounding whitespace removed, because an error can quote
    the value without it. Each candidate is listed in every form that
    :func:`_shown_forms` returns.

    Args:
        headers: The headers of the failed request.

    Returns:
        The non-empty candidates from every header, except a header that
        holds the value that the library itself sets.
    """
    secrets: set[str] = set()
    for name, value in headers.items():
        if _is_library_value(name, value):
            continue
        whole = value.strip()
        credential = whole.partition(" ")[2].strip()
        for candidate in (whole, credential):
            if candidate:
                secrets.update(_shown_forms(candidate))
    return sorted(secrets, key=len, reverse=True)


def _mask(text: str, secrets: Sequence[str]) -> str:
    """Mask the header values and auth-scheme values in an error text.

    Args:
        text: The text of an exception.
        secrets: The candidates from :func:`_header_secrets`.

    Returns:
        The text with each candidate replaced by :data:`REDACTED`. A
        candidate shorter than ``_MIN_SECRET_LENGTH`` is replaced only where
        no letter or digit is next to it. Every ``Bearer ...`` or
        ``Basic ...`` value is replaced too.
    """
    for secret in secrets:
        if len(secret) >= _MIN_SECRET_LENGTH:
            text = text.replace(secret, REDACTED)
        else:
            alone = (
                rf"(?<![{_WORD_CHARACTERS}]){re.escape(secret)}"
                rf"(?![{_WORD_CHARACTERS}])"
            )
            text = re.sub(alone, lambda _match: REDACTED, text)
    return _AUTH_SCHEME_VALUE.sub(rf"\1 {REDACTED}", text)


def _is_local_protocol_error(error: BaseException) -> bool:
    """Return whether an exception is a locally raised protocol error.

    ``httpx``, ``httpcore``, and ``h11`` each have a class with this name, and
    the text of each can hold a request header value. The check is by class
    name, so it needs no import of the two lower libraries.

    Args:
        error: Any exception.

    Returns:
        ``True`` when the class, or one of its bases, is named
        ``LocalProtocolError``.
    """
    return any(cls.__name__ == "LocalProtocolError" for cls in type(error).__mro__)


def _chain_is_safe(error: BaseException, secrets: Sequence[str]) -> bool:
    """Return whether the exceptions chained below ``error`` hold no credential.

    A traceback prints the text of every exception in the ``__cause__`` and
    ``__context__`` chain, so one unsafe link makes the whole chain unsafe.

    Args:
        error: The exception whose chain is checked. Its own text is not
            checked here.
        secrets: The candidates from :func:`_header_secrets`.

    Returns:
        ``False`` when a chained exception is a local protocol error, or when
        :func:`_mask` changes its text. A chain that loops is walked once.
    """
    seen = {id(error)}
    pending = [error.__cause__, error.__context__]
    while pending:
        link = pending.pop()
        if link is None or id(link) in seen:
            continue
        seen.add(id(link))
        text = str(link)
        if _is_local_protocol_error(link) or _mask(text, secrets) != text:
            return False
        pending.extend((link.__cause__, link.__context__))
    return True


def safe_transport_error(
    error: BaseException, headers: Mapping[str, str] | None = None
) -> SafeTransportError:
    """Return the text and cause of a transport error without credentials.

    A local protocol error (``httpx.LocalProtocolError``) is raised before the
    request leaves the process, and its text is built from the request, so
    the whole text is replaced by :data:`LOCAL_PROTOCOL_ERROR_MESSAGE`. In any
    other error text, the values of ``headers`` and every ``Bearer ...`` or
    ``Basic ...`` value are masked.

    The original exception is returned as the cause only when its text
    needed no change and no exception chained below it holds a credential.
    A chained exception prints its own text in a traceback, so an unsafe
    exception is not chained.

    Args:
        error: The exception raised by ``httpx``.
        headers: The headers of the failed request. Each value is masked in
            its plain form and in its ``repr`` forms. A value shorter than
            eight characters is masked only where it stands alone. A
            header that holds the library's own value, such as the default
            ``User-Agent``, is not masked. A custom value under the same
            name is masked.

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
    if _is_local_protocol_error(error):
        return SafeTransportError(LOCAL_PROTOCOL_ERROR_MESSAGE, None)
    secrets = _header_secrets(headers or {})
    original = str(error)
    text = _mask(original, secrets)
    keep_cause = text == original and _chain_is_safe(error, secrets)
    return SafeTransportError(text, error if keep_cause else None)
