"""Credentials never reach error messages, ``details``, or tracebacks.

``h11`` rejects a header value with trailing whitespace or a control character
and raises ``LocalProtocolError("Illegal header value b'Bearer <token>\\n'")``,
which echoes the credential. These tests cover the three defenses:

- credentials are stripped and validated where they enter the library;
- every ``httpx`` error wrapper replaces a locally raised protocol error with a
  fixed message, and masks the values of the request headers in other errors;
- the lookup-table calls wrap transport errors like every other call.
"""

from __future__ import annotations

import base64
import json
import traceback
from collections.abc import Callable
from pathlib import Path

import h11
import httpx
import pytest
from pydantic import SecretStr, ValidationError

from mixpanel_headless._internal.api_client import MixpanelAPIClient
from mixpanel_headless._internal.auth.account import (
    OAuthBrowserAccount,
    OAuthTokenAccount,
    Region,
    ServiceAccount,
)
from mixpanel_headless._internal.auth.region_probe import (
    probe_region,
    probe_region_for_credential,
)
from mixpanel_headless._internal.auth.resolver import resolve_session
from mixpanel_headless._internal.auth.session import Project, Session
from mixpanel_headless._internal.auth.token import OAuthTokens
from mixpanel_headless._internal.auth.token_resolver import OnDiskTokenResolver
from mixpanel_headless._internal.config import ConfigManager
from mixpanel_headless._internal.pagination import paginate_all
from mixpanel_headless._internal.redaction import (
    LOCAL_PROTOCOL_ERROR_MESSAGE,
    REDACTED,
    safe_transport_error,
)
from mixpanel_headless.exceptions import (
    ConfigError,
    MixpanelHeadlessError,
    OAuthError,
    RegionProbeNetworkError,
)
from tests.conftest import make_session

SECRET = "s3cr3t-token-value"
PADDED_BEARER = f"{SECRET}\n"
CUSTOM_HEADER_NAME = "X-Internal-Key"


# ---- helpers ---------------------------------------------------------


class _H11HeaderTransport(httpx.BaseTransport):
    """Transport that serializes the request head with ``h11`` like httpcore.

    A header value with trailing whitespace makes ``h11`` raise
    ``LocalProtocolError``, which httpx re-raises as
    ``httpx.LocalProtocolError`` with the same text.
    """

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Serialize the request head, raising what httpx raises on a bad header.

        Args:
            request: The outgoing request.

        Returns:
            An empty ``200`` response when the headers are valid.

        Raises:
            httpx.LocalProtocolError: A header value is rejected by ``h11``.
        """
        connection = h11.Connection(h11.CLIENT)
        try:
            connection.send(
                h11.Request(
                    method=request.method,
                    target=request.url.raw_path,
                    headers=request.headers.raw,
                )
            )
        except h11.LocalProtocolError as exc:
            raise httpx.LocalProtocolError(str(exc)) from exc
        return httpx.Response(200, json={"results": []})


class _PaddedTokenResolver:
    """Token resolver that returns a bearer with a trailing newline."""

    def get_browser_token(self, name: str, region: Region) -> str:
        """Return the padded bearer.

        Args:
            name: Account name (unused).
            region: Region (unused).

        Returns:
            The secret followed by a newline.
        """
        return PADDED_BEARER

    def get_static_token(self, account: OAuthTokenAccount) -> str:
        """Return the padded bearer.

        Args:
            account: The account (unused).

        Returns:
            The secret followed by a newline.
        """
        return PADDED_BEARER


def _padded_bearer_client(
    transport: httpx.BaseTransport | None = None,
) -> MixpanelAPIClient:
    """Build a client whose Authorization header holds ``SECRET`` plus a newline.

    The credential models strip tokens, so the padded value comes from an
    injected token resolver, the one way it can still reach the wire.

    Args:
        transport: Transport to use; defaults to the ``h11`` header check.

    Returns:
        A client with retries disabled.
    """
    session = Session(
        account=OAuthBrowserAccount(name="padded", region="us"),
        project=Project(id="12345"),
    )
    return MixpanelAPIClient(
        session=session,
        max_retries=0,
        token_resolver=_PaddedTokenResolver(),
        _transport=transport or _H11HeaderTransport(),
    )


def _assert_no_secret(error: BaseException) -> None:
    """Assert that the secret is in no rendering of ``error``.

    Args:
        error: The exception to render (message, repr, details, traceback).
    """
    details = getattr(error, "details", {})
    rendered = [
        str(error),
        repr(error),
        json.dumps(details, default=str),
        "".join(traceback.format_exception(error)),
    ]
    for text in rendered:
        assert SECRET not in text


# ---- redaction helper --------------------------------------------------


class TestSafeTransportError:
    """``safe_transport_error`` returns text and a cause without credentials."""

    def test_local_protocol_error_gets_fixed_text_and_no_cause(self) -> None:
        """A ``LocalProtocolError`` is replaced, whatever its text, and not chained."""
        error = httpx.LocalProtocolError(f"Illegal header value b'Bearer {SECRET}\\n'")
        safe = safe_transport_error(error)
        assert safe.text == LOCAL_PROTOCOL_ERROR_MESSAGE
        assert safe.cause is None

    @pytest.mark.parametrize(
        "quoted",
        [f"Bearer {SECRET}", SECRET],
        ids=["with-scheme", "without-scheme"],
    )
    def test_authorization_value_is_masked(self, quoted: str) -> None:
        """The credential of the request is masked and the cause is dropped."""
        error = httpx.ConnectError(f"proxy rejected {quoted}")
        safe = safe_transport_error(error, {"Authorization": f"Bearer {SECRET}"})
        assert safe.text == f"proxy rejected {REDACTED}"
        assert safe.cause is None

    def test_padded_header_value_is_masked_in_its_stripped_form(self) -> None:
        """Whitespace around a header value does not stop the mask."""
        error = httpx.ConnectError(f"proxy rejected {SECRET}")
        safe = safe_transport_error(error, {"Authorization": f"Bearer {SECRET}\n"})
        assert safe.text == f"proxy rejected {REDACTED}"

    def test_custom_header_value_is_masked(self) -> None:
        """A header that the library does not set itself is masked too."""
        error = httpx.ConnectError(f"proxy rejected {SECRET}")
        safe = safe_transport_error(error, {CUSTOM_HEADER_NAME: SECRET})
        assert safe.text == f"proxy rejected {REDACTED}"
        assert safe.cause is None

    def test_content_negotiation_header_values_are_not_masked(self) -> None:
        """Values such as the user agent and content type are not credentials."""
        headers = {
            "User-Agent": "mixpanel_headless/1.0",
            "Accept-Encoding": "gzip, deflate",
            "Content-Type": "application/json",
        }
        error = httpx.DecodingError(
            "cannot decode application/json from mixpanel_headless/1.0 as gzip, deflate"
        )
        safe = safe_transport_error(error, headers)
        assert safe.text == str(error)
        assert safe.cause is error

    def test_short_header_value_is_not_masked(self) -> None:
        """A short value stays: a mask for it would rewrite unrelated text."""
        error = httpx.ConnectError("[Errno 61] Connection refused")
        safe = safe_transport_error(error, {"X-Flag": "1", "X-Mode": "refused"})
        assert safe.text == "[Errno 61] Connection refused"
        assert safe.cause is error

    def test_auth_scheme_values_are_masked_without_headers(self) -> None:
        """``Bearer`` and ``Basic`` values are masked when no headers are given."""
        error = httpx.ConnectError("sent Bearer abc123 and basic dXNlcjpwdw==")
        safe = safe_transport_error(error)
        assert "abc123" not in safe.text
        assert "dXNlcjpwdw==" not in safe.text
        assert safe.cause is None

    def test_plain_error_keeps_its_text_and_cause(self) -> None:
        """An error without credential material is returned as it is."""
        error = httpx.ConnectError("connection refused")
        safe = safe_transport_error(error, {"Authorization": f"Bearer {SECRET}"})
        assert safe.text == "connection refused"
        assert safe.cause is error

    def test_remote_error_about_a_header_keeps_its_text(self) -> None:
        """Only a locally raised protocol error gets the fixed text."""
        error = httpx.RemoteProtocolError("illegal header line: b'X-Broken'")
        safe = safe_transport_error(error, {"Authorization": f"Bearer {SECRET}"})
        assert safe.text == "illegal header line: b'X-Broken'"
        assert safe.cause is error


# ---- wrapped sites -------------------------------------------------------


def _request_site(client: MixpanelAPIClient) -> object:
    """Call a Query API method that goes through ``_execute_with_retry``.

    Args:
        client: The client under test.

    Returns:
        The call result.
    """
    return client.get_events()


def _app_request_site(client: MixpanelAPIClient) -> object:
    """Call ``app_request``.

    Args:
        client: The client under test.

    Returns:
        The call result.
    """
    return client.app_request("GET", "/projects/12345/dashboards")


def _platform_request_site(client: MixpanelAPIClient) -> object:
    """Call ``platform_request``.

    Args:
        client: The client under test.

    Returns:
        The call result.
    """
    return client.platform_request("GET", "/projects/12345/business-context")


def _export_site(client: MixpanelAPIClient) -> object:
    """Drain ``export_events``.

    Args:
        client: The client under test.

    Returns:
        The streamed events.
    """
    return list(client.export_events("2025-01-01", "2025-01-02"))


def _short_link_site(client: MixpanelAPIClient) -> object:
    """Call ``resolve_short_link``.

    Args:
        client: The client under test.

    Returns:
        The call result.
    """
    return client.resolve_short_link("AbC123")


def _register_lookup_site(client: MixpanelAPIClient) -> object:
    """Call ``register_lookup_table``.

    Args:
        client: The client under test.

    Returns:
        The call result.
    """
    return client.register_lookup_table({"name": "Plans", "key": "id"})


def _download_lookup_site(client: MixpanelAPIClient) -> object:
    """Call ``download_lookup_table``.

    Args:
        client: The client under test.

    Returns:
        The call result.
    """
    return client.download_lookup_table(42)


def _pagination_site(client: MixpanelAPIClient) -> object:
    """Drain ``paginate_all``.

    Args:
        client: The client under test.

    Returns:
        The paged results.
    """
    return list(paginate_all(client, "/projects/12345/dashboards"))


_WRAPPED_SITES: list[tuple[str, Callable[[MixpanelAPIClient], object], str]] = [
    ("request", _request_site, "HTTP_ERROR"),
    ("app_request", _app_request_site, "HTTP_ERROR"),
    ("platform_request", _platform_request_site, "HTTP_ERROR"),
    ("export_events", _export_site, "HTTP_ERROR"),
    ("resolve_short_link", _short_link_site, "HTTP_ERROR"),
    ("register_lookup_table", _register_lookup_site, "HTTP_ERROR"),
    ("download_lookup_table", _download_lookup_site, "HTTP_ERROR"),
    ("paginate_all", _pagination_site, "NETWORK_ERROR"),
]


def _connect_error_quoting(text: str) -> httpx.MockTransport:
    """Build a transport that fails with an error that quotes ``text``.

    Args:
        text: Text to put in the error message.

    Returns:
        A mock transport whose every request raises ``httpx.ConnectError``.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail at the transport layer.

        Args:
            request: The outgoing request (unused).

        Raises:
            httpx.ConnectError: Always.
        """
        raise httpx.ConnectError(f"proxy rejected {text}")

    return httpx.MockTransport(handler)


class TestHeaderErrorsAtEverySite:
    """An ``h11`` header error at any wrapped site leaks no secret."""

    @pytest.mark.parametrize(
        ("call", "code"),
        [(call, code) for _, call, code in _WRAPPED_SITES],
        ids=[name for name, _, _ in _WRAPPED_SITES],
    )
    def test_padded_bearer_is_not_in_the_error(
        self, call: Callable[[MixpanelAPIClient], object], code: str
    ) -> None:
        """The raised error uses the fixed message and carries no secret."""
        with (
            _padded_bearer_client() as client,
            pytest.raises(MixpanelHeadlessError) as exc_info,
        ):
            call(client)

        error = exc_info.value
        assert error.code == code
        assert LOCAL_PROTOCOL_ERROR_MESSAGE in error.message
        assert error.__cause__ is None
        _assert_no_secret(error)

    def test_h11_really_echoes_the_secret(self) -> None:
        """The transport stand-in reproduces the leak that the sites must hide."""
        client = _padded_bearer_client()
        with client, pytest.raises(httpx.LocalProtocolError) as exc_info:
            client._ensure_client().get(
                "https://mixpanel.com/x",
                headers={"Authorization": f"Bearer {PADDED_BEARER}"},
            )
        assert SECRET in str(exc_info.value)

    def test_other_transport_errors_keep_their_text(self) -> None:
        """A non-header error keeps its text and its chained cause."""

        def handler(request: httpx.Request) -> httpx.Response:
            """Fail at the transport layer.

            Args:
                request: The outgoing request (unused).

            Raises:
                httpx.ConnectError: Always.
            """
            raise httpx.ConnectError("connection refused")

        with (
            _padded_bearer_client(httpx.MockTransport(handler)) as client,
            pytest.raises(MixpanelHeadlessError) as exc_info,
        ):
            client.get_events()

        assert "connection refused" in exc_info.value.message
        assert isinstance(exc_info.value.__cause__, httpx.ConnectError)

    def test_resolved_bearer_quoted_by_a_transport_error_is_masked(self) -> None:
        """A token from the token resolver is masked, also with no scheme before it."""
        with (
            _padded_bearer_client(_connect_error_quoting(SECRET)) as client,
            pytest.raises(MixpanelHeadlessError) as exc_info,
        ):
            client.get_events()

        assert exc_info.value.message == f"HTTP error: proxy rejected {REDACTED}"
        assert exc_info.value.__cause__ is None
        _assert_no_secret(exc_info.value)

    def test_basic_header_quoted_by_a_transport_error_is_masked(self) -> None:
        """The Basic value of a service account is masked."""
        session = make_session(username="sa.user", secret=SECRET)
        basic = base64.b64encode(f"sa.user:{SECRET}".encode()).decode("ascii")
        client = MixpanelAPIClient(
            session=session, max_retries=0, _transport=_connect_error_quoting(basic)
        )
        with client, pytest.raises(MixpanelHeadlessError) as exc_info:
            client.get_events()

        assert basic not in exc_info.value.message
        assert basic not in json.dumps(exc_info.value.details, default=str)
        assert exc_info.value.__cause__ is None

    def test_padded_custom_header_gets_the_fixed_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A custom header value with a trailing newline is not echoed."""
        monkeypatch.setenv("MP_CUSTOM_HEADER_NAME", CUSTOM_HEADER_NAME)
        monkeypatch.setenv("MP_CUSTOM_HEADER_VALUE", PADDED_BEARER)
        client = MixpanelAPIClient(
            session=make_session(), max_retries=0, _transport=_H11HeaderTransport()
        )
        with client, pytest.raises(MixpanelHeadlessError) as exc_info:
            client.get_events()

        assert LOCAL_PROTOCOL_ERROR_MESSAGE in exc_info.value.message
        _assert_no_secret(exc_info.value)

    def test_custom_header_quoted_by_a_transport_error_is_masked(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A custom header value is masked in the text of another error."""
        monkeypatch.setenv("MP_CUSTOM_HEADER_NAME", CUSTOM_HEADER_NAME)
        monkeypatch.setenv("MP_CUSTOM_HEADER_VALUE", SECRET)
        client = MixpanelAPIClient(
            session=make_session(),
            max_retries=0,
            _transport=_connect_error_quoting(SECRET),
        )
        with client, pytest.raises(MixpanelHeadlessError) as exc_info:
            client.get_events()

        assert exc_info.value.message == f"HTTP error: proxy rejected {REDACTED}"
        _assert_no_secret(exc_info.value)


class TestLookupTableTransportErrors:
    """The lookup-table calls wrap ``httpx`` errors like the other calls."""

    @pytest.mark.parametrize(
        ("call", "method"),
        [(_register_lookup_site, "POST"), (_download_lookup_site, "GET")],
        ids=["register_lookup_table", "download_lookup_table"],
    )
    def test_connect_error_is_wrapped(
        self, call: Callable[[MixpanelAPIClient], object], method: str
    ) -> None:
        """A transport failure becomes ``MixpanelHeadlessError(HTTP_ERROR)``."""

        def handler(request: httpx.Request) -> httpx.Response:
            """Fail at the transport layer.

            Args:
                request: The outgoing request (unused).

            Raises:
                httpx.ConnectError: Always.
            """
            raise httpx.ConnectError("connection refused")

        client = MixpanelAPIClient(
            session=make_session(oauth_token="tok"),
            max_retries=0,
            _transport=httpx.MockTransport(handler),
        )
        with client, pytest.raises(MixpanelHeadlessError) as exc_info:
            call(client)

        assert exc_info.value.code == "HTTP_ERROR"
        assert exc_info.value.details["request_method"] == method
        assert "connection refused" in exc_info.value.details["error"]


class TestRegionProbeRedaction:
    """The region probe records no credential in its attempt text."""

    def test_header_error_attempt_has_fixed_text(self) -> None:
        """A header error is recorded without the credential."""
        headers = {"Authorization": f"Bearer {PADDED_BEARER}"}

        def factory(region: Region) -> httpx.Client:
            """Build a client over the ``h11`` header check.

            Args:
                region: The probed region (unused).

            Returns:
                A client bound to a placeholder host.
            """
            return httpx.Client(
                base_url="https://test.invalid", transport=_H11HeaderTransport()
            )

        with pytest.raises(RegionProbeNetworkError) as exc_info:
            probe_region(factory, headers, order=("us",))

        attempts = exc_info.value.attempts
        assert [status for _, status, _ in attempts] == [0]
        assert LOCAL_PROTOCOL_ERROR_MESSAGE in attempts[0][2]
        _assert_no_secret(exc_info.value)
        assert SECRET not in repr(attempts)

    def test_credential_probe_rejects_control_character_without_value(self) -> None:
        """A bad token passed to the probe raises ``ConfigError`` without it."""
        with pytest.raises(ConfigError) as exc_info:
            probe_region_for_credential(
                account_type="oauth_token",
                username=None,
                secret=None,
                token=SecretStr(f"{SECRET}\x00tail"),
                token_env=None,
            )
        _assert_no_secret(exc_info.value)


# ---- ingestion -------------------------------------------------------------


class TestCredentialIngestion:
    """Credentials are stripped on entry and rejected when still unusable."""

    def test_padded_token_is_stripped(self) -> None:
        """A token with a trailing newline works and sends a clean header."""
        account = OAuthTokenAccount(
            name="ci", region="us", token=SecretStr(f"  {SECRET}\n")
        )
        assert account.token is not None
        assert account.token.get_secret_value() == SECRET
        resolver = OnDiskTokenResolver()
        assert account.auth_header(token_resolver=resolver) == f"Bearer {SECRET}"

    def test_padded_token_request_reaches_the_wire(self) -> None:
        """A client built from a padded token passes the ``h11`` header check."""
        session = make_session(oauth_token=PADDED_BEARER)
        client = MixpanelAPIClient(
            session=session, max_retries=0, _transport=_H11HeaderTransport()
        )
        with client:
            assert client.app_request("GET", "/projects/12345/dashboards") == []

    def test_padded_service_account_secret_is_stripped(self) -> None:
        """A service-account secret loses surrounding whitespace."""
        account = ServiceAccount(
            name="sa", region="us", username="u", secret=SecretStr(f"\t{SECRET} \n")
        )
        assert account.secret.get_secret_value() == SECRET

    @pytest.mark.parametrize(
        "bad_token",
        [
            f"{SECRET}\x00tail",
            f"{SECRET}\x1btail",
            f"{SECRET} tail",
            f"{SECRET}\ttail",
            f"{SECRET}\u00e9tail",
            f"{SECRET}\u200btail",
        ],
        ids=["nul", "escape", "space", "tab", "non-ascii", "zero-width"],
    )
    def test_token_with_embedded_bad_character_is_rejected(
        self, bad_token: str
    ) -> None:
        """An unusable token raises a validation error that omits the token.

        The raw string is passed as a plain ``str`` (not ``SecretStr``), the
        form that a caller or a config value presents.
        """
        with pytest.raises(ValidationError) as exc_info:
            OAuthTokenAccount(name="ci", region="us", **{"token": bad_token})

        assert SECRET not in str(exc_info.value)
        assert SECRET not in repr(exc_info.value)

    def test_secret_with_control_character_is_rejected(self) -> None:
        """A service-account secret with a control character is rejected."""
        with pytest.raises(ValidationError) as exc_info:
            ServiceAccount(
                name="sa",
                region="us",
                username="u",
                **{"secret": f"{SECRET}\nrest"},
            )

        assert SECRET not in str(exc_info.value)

    def test_whitespace_only_token_is_rejected(self) -> None:
        """A token that is only whitespace is not an empty-looking success."""
        with pytest.raises(ValidationError):
            OAuthTokenAccount(name="ci", region="us", token=SecretStr(" \n"))

    def test_oauth_tokens_file_values_are_stripped(self) -> None:
        """Tokens loaded from disk lose surrounding whitespace."""
        payload = {
            "access_token": f"{SECRET}\n",
            "refresh_token": " refresh-value\n",
            "expires_at": "2099-01-01T00:00:00+00:00",
            "scope": "read",
            "token_type": "Bearer",
        }
        tokens = OAuthTokens.model_validate_json(json.dumps(payload))
        assert tokens.access_token.get_secret_value() == SECRET
        assert tokens.refresh_token is not None
        assert tokens.refresh_token.get_secret_value() == "refresh-value"

    def test_oauth_tokens_with_embedded_control_character_hide_the_value(
        self,
    ) -> None:
        """A malformed on-disk token fails validation without echoing it."""
        payload = {
            "access_token": f"{SECRET}\x00tail",
            "expires_at": "2099-01-01T00:00:00+00:00",
            "scope": "read",
            "token_type": "Bearer",
        }
        with pytest.raises(ValidationError) as exc_info:
            OAuthTokens.model_validate_json(json.dumps(payload))

        assert SECRET not in str(exc_info.value)

    def test_static_token_env_value_is_stripped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A ``token_env`` value with a trailing newline resolves clean."""
        monkeypatch.setenv("MY_TOK", f"{SECRET}\n")
        account = OAuthTokenAccount(name="ci", region="us", token_env="MY_TOK")
        assert OnDiskTokenResolver().get_static_token(account) == SECRET

    def test_static_token_env_with_control_character_raises_without_value(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A ``token_env`` value with an embedded control character is rejected."""
        monkeypatch.setenv("MY_TOK", f"{SECRET}\x1btail")
        account = OAuthTokenAccount(name="ci", region="us", token_env="MY_TOK")
        with pytest.raises(OAuthError) as exc_info:
            OnDiskTokenResolver().get_static_token(account)

        assert "MY_TOK" in exc_info.value.message
        _assert_no_secret(exc_info.value)

    def test_whitespace_only_static_token_env_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A ``token_env`` value of only whitespace is rejected."""
        monkeypatch.setenv("MY_TOK", " \n")
        account = OAuthTokenAccount(name="ci", region="us", token_env="MY_TOK")
        with pytest.raises(OAuthError):
            OnDiskTokenResolver().get_static_token(account)

    def test_env_oauth_token_is_stripped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``MP_OAUTH_TOKEN`` with a trailing newline resolves to a clean token."""
        monkeypatch.setenv("MP_OAUTH_TOKEN", f"{SECRET}\n")
        monkeypatch.setenv("MP_PROJECT_ID", "999")
        monkeypatch.setenv("MP_REGION", "us")
        session = resolve_session(config=ConfigManager(config_path=tmp_path / "c.toml"))

        assert isinstance(session.account, OAuthTokenAccount)
        assert session.account.token is not None
        assert session.account.token.get_secret_value() == SECRET

    def test_env_oauth_token_with_control_character_raises_without_value(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A bad ``MP_OAUTH_TOKEN`` is a ``ConfigError``, not a silent fallback."""
        monkeypatch.setenv("MP_OAUTH_TOKEN", f"{SECRET}\x1btail")
        monkeypatch.setenv("MP_PROJECT_ID", "999")
        monkeypatch.setenv("MP_REGION", "us")
        with pytest.raises(ConfigError) as exc_info:
            resolve_session(config=ConfigManager(config_path=tmp_path / "c.toml"))

        assert "MP_OAUTH_TOKEN" in exc_info.value.message
        _assert_no_secret(exc_info.value)

    def test_env_secret_is_stripped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``MP_SECRET`` with a trailing newline resolves to a clean secret."""
        monkeypatch.setenv("MP_USERNAME", "env.user")
        monkeypatch.setenv("MP_SECRET", f"{SECRET}\n")
        monkeypatch.setenv("MP_PROJECT_ID", "999")
        monkeypatch.setenv("MP_REGION", "us")
        session = resolve_session(config=ConfigManager(config_path=tmp_path / "c.toml"))

        assert isinstance(session.account, ServiceAccount)
        assert session.account.secret.get_secret_value() == SECRET

    def test_env_secret_with_control_character_raises_without_value(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A bad ``MP_SECRET`` is a ``ConfigError`` without the secret."""
        monkeypatch.setenv("MP_USERNAME", "env.user")
        monkeypatch.setenv("MP_SECRET", f"{SECRET}\x1btail")
        monkeypatch.setenv("MP_PROJECT_ID", "999")
        monkeypatch.setenv("MP_REGION", "us")
        with pytest.raises(ConfigError) as exc_info:
            resolve_session(config=ConfigManager(config_path=tmp_path / "c.toml"))

        assert "MP_SECRET" in exc_info.value.message
        _assert_no_secret(exc_info.value)

    def test_config_toml_values_are_stripped(self, tmp_path: Path) -> None:
        """A config block holding a padded token loads a clean token."""
        config_path = tmp_path / "config.toml"
        config_path.write_text(
            '[accounts.ci]\ntype = "oauth_token"\nregion = "us"\n'
            f'default_project = "123"\ntoken = "{SECRET}\\n"\n',
            encoding="utf-8",
        )
        config_path.chmod(0o600)
        account = ConfigManager(config_path=config_path).get_account("ci")

        assert isinstance(account, OAuthTokenAccount)
        assert account.token is not None
        assert account.token.get_secret_value() == SECRET

    def test_config_toml_bad_value_raises_without_value(self, tmp_path: Path) -> None:
        """A config block with an unusable token raises ``ConfigError`` without it."""
        config_path = tmp_path / "config.toml"
        config_path.write_text(
            '[accounts.ci]\ntype = "oauth_token"\nregion = "us"\n'
            f'default_project = "123"\ntoken = "{SECRET}\\u0000tail"\n',
            encoding="utf-8",
        )
        config_path.chmod(0o600)
        with pytest.raises(ConfigError) as exc_info:
            ConfigManager(config_path=config_path).get_account("ci")

        _assert_no_secret(exc_info.value)
