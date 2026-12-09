"""Normalization and validation of credential strings where they enter.

Credentials arrive from environment variables, stdin, ``config.toml``, and
token files, often with a trailing newline or a stray space. A bearer token
that still has whitespace or a control character makes the HTTP stack refuse
the request with an error that quotes the whole header value, which would
put the token in error text and logs. This module strips the edges and
rejects what remains, with a message that never contains the value.

The same check runs a second time just before a request builds its headers
(:func:`bearer_header_value` for a token, :func:`normalize_header_value` for a
custom header value), so a value that did not pass through an entry point of
the library, such as a token from a custom token resolver, is covered too.
"""

from __future__ import annotations

from mixpanel_headless.exceptions import ConfigError, OAuthError

_SPACE = 0x20
_VISIBLE_ASCII_FIRST = 0x21
_VISIBLE_ASCII_LAST = 0x7E


def normalize_credential(value: str, *, label: str, header_safe: bool) -> str:
    """Strip surrounding whitespace and reject unusable characters.

    Args:
        value: The raw credential text.
        label: What the credential is called in the error message (for
            example ``"Service account secret"`` or ``"MP_OAUTH_TOKEN"``).
        header_safe: ``True`` when the value goes into an HTTP header as it
            is (a bearer token): only visible ASCII is accepted.
            ``False`` when the value is encoded first (a Basic-auth secret,
            or a refresh token in a form body): any printable character is
            accepted.

    Returns:
        The credential with leading and trailing whitespace removed. An
        empty input is returned unchanged.

    Raises:
        ValueError: The value is only whitespace, or it holds a character
            that is not accepted. The message names ``label`` and never
            contains the value.

    Example:
        ```python
        normalize_credential("abc123\n", label="MP_OAUTH_TOKEN", header_safe=True)
        # "abc123"
        ```
    """
    if not value:
        return value
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{label} contains only whitespace")
    if header_safe:
        if not all(
            _VISIBLE_ASCII_FIRST <= ord(character) <= _VISIBLE_ASCII_LAST
            for character in stripped
        ):
            raise ValueError(
                f"{label} contains whitespace, a control character, or a "
                "non-ASCII character (the value is not shown)"
            )
    elif not stripped.isprintable():
        raise ValueError(
            f"{label} contains a control or non-printable character "
            "(the value is not shown)"
        )
    return stripped


def normalize_credential_or_config_error(
    value: str, *, label: str, header_safe: bool
) -> str:
    """Normalize a credential read from the environment or stdin.

    Args:
        value: The raw credential text.
        label: What the credential is called in the error message.
        header_safe: See :func:`normalize_credential`.

    Returns:
        The credential with leading and trailing whitespace removed.

    Raises:
        ConfigError: :func:`normalize_credential` rejected the value. The
            message never contains the value.
    """
    try:
        return normalize_credential(value, label=label, header_safe=header_safe)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None


def normalize_header_value(value: str, *, label: str) -> str:
    """Strip surrounding whitespace from a header value and reject bad characters.

    A header value can hold a space between words, so a space inside the
    value is accepted. Every other character must be visible ASCII. A control
    character makes the HTTP stack refuse the request with an error that
    quotes the value, and a non-ASCII character cannot be encoded.

    Args:
        value: The raw header value.
        label: What the value is called in the error message (for example
            ``"MP_CUSTOM_HEADER_VALUE"``).

    Returns:
        The value with leading and trailing whitespace removed. An empty
        input is returned unchanged.

    Raises:
        ValueError: The value is only whitespace, or it holds a control
            character or a non-ASCII character. The message names ``label``
            and never contains the value.

    Example:
        ```python
        normalize_header_value("internal-1\n", label="MP_CUSTOM_HEADER_VALUE")
        # "internal-1"
        ```
    """
    if not value:
        return value
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{label} contains only whitespace")
    if not all(
        _SPACE <= ord(character) <= _VISIBLE_ASCII_LAST for character in stripped
    ):
        raise ValueError(
            f"{label} contains a control character or a non-ASCII character "
            "(the value is not shown)"
        )
    return stripped


def normalize_header_value_or_config_error(value: str, *, label: str) -> str:
    """Normalize a custom header value from the environment or the config file.

    Args:
        value: The raw header value.
        label: What the value is called in the error message.

    Returns:
        The value with leading and trailing whitespace removed.

    Raises:
        ConfigError: :func:`normalize_header_value` rejected the value. The
            message never contains the value.
    """
    try:
        return normalize_header_value(value, label=label)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None


def bearer_header_value(token: str, *, account_name: str) -> str:
    """Build the ``Bearer`` header value for the token of an account.

    The token is stripped and checked here, just before it goes into the
    header. This is in addition to the check where the token enters the
    library, and it is the only check for a token from a custom token
    resolver.

    Args:
        token: The access token from the token resolver.
        account_name: The account that the token belongs to. The error
            message names it.

    Returns:
        ``Bearer`` followed by the stripped token.

    Raises:
        OAuthError: The token is blank, or it holds whitespace, a control
            character, or a non-ASCII character (``OAUTH_TOKEN_ERROR``). The
            message names the account and never contains the token.

    Example:
        ```python
        bearer_header_value("abc123\n", account_name="ci")
        # "Bearer abc123"
        ```
    """
    label = f"The OAuth token for account {account_name!r}"
    try:
        stripped = normalize_credential(token, label=label, header_safe=True)
    except ValueError as exc:
        raise OAuthError(str(exc), code="OAUTH_TOKEN_ERROR") from None
    if not stripped:
        raise OAuthError(f"{label} is empty", code="OAUTH_TOKEN_ERROR")
    return f"Bearer {stripped}"
