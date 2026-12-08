"""Normalization and validation of credential strings where they enter.

Credentials arrive from environment variables, stdin, ``config.toml``, and
token files, often with a trailing newline or a stray space. A bearer token
that still has whitespace or a control character makes the HTTP stack refuse
the request with an error that quotes the whole header value, which would
put the token in error text and logs. This module strips the edges and
rejects what remains, with a message that never contains the value.
"""

from __future__ import annotations

from mixpanel_headless.exceptions import ConfigError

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
