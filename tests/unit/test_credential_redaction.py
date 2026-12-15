"""Credentials never reach error messages, ``details``, or tracebacks.

``h11`` rejects a header value with trailing whitespace or a control character
and raises ``LocalProtocolError("Illegal header value b'Bearer <token>\\n'")``,
which echoes the credential. These tests cover the three defenses:

- credentials and custom header values are stripped and validated where they
  enter the library, and again before each request builds its headers;
- every ``httpx`` error wrapper replaces a locally raised protocol error with a
  fixed message, and masks the values of the request headers in other errors;
- the lookup-table calls wrap transport errors like every other call.
"""

from __future__ import annotations

import base64
import json
import runpy
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import h11
import httpx
import pytest
import typer
from pydantic import ConfigDict, SecretStr, TypeAdapter, ValidationError
from typer.testing import CliRunner

from mixpanel_headless import accounts as accounts_ns
from mixpanel_headless._internal import api_client as api_client_mod
from mixpanel_headless._internal.api_client import MixpanelAPIClient
from mixpanel_headless._internal.auth import region_probe as rp_mod
from mixpanel_headless._internal.auth.account import (
    Account,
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
from mixpanel_headless._internal.client_metadata import get_user_agent
from mixpanel_headless._internal.config import ConfigManager
from mixpanel_headless._internal.pagination import paginate_all
from mixpanel_headless._internal.redaction import (
    LOCAL_PROTOCOL_ERROR_MESSAGE,
    REDACTED,
    safe_transport_error,
)
from mixpanel_headless._literal_types import ALIAS_DOCS
from mixpanel_headless.cli.main import app
from mixpanel_headless.cli.utils import ExitCode, handle_errors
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
AUTH_MANAGER_SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "mixpanel-plugin"
    / "skills"
    / "auth"
    / "scripts"
    / "auth_manager.py"
)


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


class _FixedTokenResolver:
    """Token resolver that returns one fixed bearer for every account."""

    def __init__(self, token: str) -> None:
        """Store the bearer.

        Args:
            token: The bearer to return.
        """
        self._token = token

    def get_browser_token(self, name: str, region: Region) -> str:
        """Return the fixed bearer.

        Args:
            name: Account name (unused).
            region: Region (unused).

        Returns:
            The bearer given at construction.
        """
        return self._token

    def get_static_token(self, account: OAuthTokenAccount) -> str:
        """Return the fixed bearer.

        Args:
            account: The account (unused).

        Returns:
            The bearer given at construction.
        """
        return self._token


class _UncheckedBearerClient(MixpanelAPIClient):
    """Client that sends the padded bearer without the check on the token.

    The library strips and checks a token before it builds the header, so a
    padded value cannot reach the wire through a supported path. This class
    stands for a code path that misses the check. The error wrappers must
    hide the credential there too.
    """

    def _get_auth_header(self) -> str:
        """Return the padded ``Bearer`` value as it is.

        Returns:
            ``Bearer``, the secret, and a newline.
        """
        return f"Bearer {PADDED_BEARER}"


def _padded_bearer_client(
    transport: httpx.BaseTransport | None = None,
) -> MixpanelAPIClient:
    """Build a client whose Authorization header holds ``SECRET`` plus a newline.

    Args:
        transport: Transport to use; defaults to the ``h11`` header check.

    Returns:
        A client with retries disabled that skips the check on the token.
    """
    session = Session(
        account=OAuthBrowserAccount(name="padded", region="us"),
        project=Project(id="12345"),
    )
    return _UncheckedBearerClient(
        session=session,
        max_retries=0,
        token_resolver=_FixedTokenResolver(PADDED_BEARER),
        _transport=transport or _H11HeaderTransport(),
    )


def _h11_client_factory(region: Region) -> httpx.Client:
    """Build a probe client over the ``h11`` header check.

    Args:
        region: The probed region (unused).

    Returns:
        A client bound to a placeholder host.
    """
    return httpx.Client(
        base_url="https://test.invalid", transport=_H11HeaderTransport()
    )


def _capturing_transport(seen: list[httpx.Headers]) -> httpx.MockTransport:
    """Build a transport that records the headers of each request.

    Args:
        seen: List that receives the headers of every request.

    Returns:
        A mock transport that answers ``200`` with an empty result.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        """Record the headers and answer.

        Args:
            request: The outgoing request.

        Returns:
            An empty ``200`` response.
        """
        seen.append(request.headers)
        return httpx.Response(200, json={"results": []})

    return httpx.MockTransport(handler)


def _quoting_transport() -> httpx.MockTransport:
    """Build a transport whose error text quotes the secret.

    Returns:
        A mock transport that raises ``ConnectError`` for every request.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail with text that quotes the secret.

        Args:
            request: The outgoing request (unused).

        Raises:
            httpx.ConnectError: Always.
        """
        raise httpx.ConnectError(f"proxy rejected {SECRET}")

    return httpx.MockTransport(handler)


def _printed(text: str) -> str:
    """Remove all whitespace, so that a line wrap cannot hide the secret.

    Args:
        text: Captured console output.

    Returns:
        ``text`` without whitespace.
    """
    return "".join(text.split())


def _assert_no_secret(error: BaseException) -> None:
    """Assert that the secret is in no rendering of ``error``.

    Args:
        error: The exception to render (message, repr, details, the
            ``to_dict()`` payload of a library exception, traceback).
    """
    details = getattr(error, "details", {})
    rendered = [
        str(error),
        repr(error),
        json.dumps(details, default=str),
        "".join(traceback.format_exception(error)),
    ]
    if isinstance(error, MixpanelHeadlessError):
        rendered.append(json.dumps(error.to_dict(), default=str))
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

    def test_library_header_values_are_not_masked(self) -> None:
        """The values that the library itself sets are not credentials."""
        user_agent = get_user_agent()
        headers = {"User-Agent": user_agent, "Accept-Encoding": "gzip"}
        error = httpx.DecodingError(f"cannot decode the gzip body for {user_agent}")
        safe = safe_transport_error(error, headers)
        assert safe.text == str(error)
        assert safe.cause is error

    @pytest.mark.parametrize(
        "name",
        ["User-Agent", "user-agent", "Accept", "Accept-Encoding", "Content-Type"],
    )
    def test_custom_value_under_a_library_header_name_is_masked(
        self, name: str
    ) -> None:
        """A credential in a header such as ``User-Agent`` is masked like any other."""
        error = httpx.ConnectError(f"proxy rejected {SECRET}")
        safe = safe_transport_error(error, {name: SECRET})
        assert safe.text == f"proxy rejected {REDACTED}"
        assert safe.cause is None

    @pytest.mark.parametrize(
        "headers",
        [{"Authorization": "Bearer abc123"}, {CUSTOM_HEADER_NAME: "abc123"}],
        ids=["authorization", "custom-header"],
    )
    def test_short_header_value_is_masked_where_it_stands_alone(
        self, headers: dict[str, str]
    ) -> None:
        """A value shorter than eight characters is masked as a whole word."""
        error = httpx.ConnectError("proxy rejected abc123")
        safe = safe_transport_error(error, headers)
        assert safe.text == f"proxy rejected {REDACTED}"
        assert safe.cause is None

    def test_short_header_value_inside_a_longer_word_is_not_masked(self) -> None:
        """A short value does not rewrite the longer words that contain it."""
        error = httpx.ConnectError("[Errno 61] Connection refused")
        safe = safe_transport_error(error, {"X-Flag": "1", "X-Mode": "fused"})
        assert safe.text == "[Errno 61] Connection refused"
        assert safe.cause is error

    @pytest.mark.parametrize(
        "value",
        [r"key\secret-value", 'it\'s-"quoted"-value', "k\\9"],
        ids=["backslash", "both-quotes", "short-backslash"],
    )
    @pytest.mark.parametrize("as_bytes", [False, True], ids=["str-repr", "bytes-repr"])
    def test_escaped_header_value_is_masked(self, value: str, as_bytes: bool) -> None:
        """The form that ``repr`` gives a value is masked like the value itself."""
        shown = repr(value.encode()) if as_bytes else repr(value)
        escaped = shown[2:-1] if as_bytes else shown[1:-1]
        error = httpx.ConnectError(f"proxy rejected {shown}")
        safe = safe_transport_error(error, {CUSTOM_HEADER_NAME: value})
        assert REDACTED in safe.text
        assert escaped not in safe.text
        assert safe.cause is None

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

    @pytest.mark.parametrize("link", ["cause", "context"])
    def test_nested_local_protocol_error_drops_the_cause(self, link: str) -> None:
        """An error chained from a header error is not chained in its turn."""
        inner = httpx.LocalProtocolError(f"Illegal header value b'Bearer {SECRET}\\n'")
        outer = httpx.ConnectError("connection failed")
        if link == "cause":
            outer.__cause__ = inner
        else:
            outer.__context__ = inner
        safe = safe_transport_error(outer, {"Authorization": f"Bearer {SECRET}"})
        assert safe.text == "connection failed"
        assert safe.cause is None

    def test_nested_h11_error_drops_the_cause_without_headers(self) -> None:
        """A header error of ``h11`` deeper in the chain is found by its class."""
        deepest = h11.LocalProtocolError(f"Illegal header value b'{SECRET}'")
        middle = OSError("write failed")
        middle.__cause__ = deepest
        outer = httpx.WriteError("connection failed")
        outer.__cause__ = middle
        safe = safe_transport_error(outer)
        assert safe.text == "connection failed"
        assert safe.cause is None

    def test_nested_error_that_quotes_a_header_value_drops_the_cause(self) -> None:
        """Any chained exception whose text holds a header value is unsafe."""
        outer = httpx.ConnectError("connection failed")
        outer.__context__ = RuntimeError(f"proxy said: bad key {SECRET}")
        safe = safe_transport_error(outer, {CUSTOM_HEADER_NAME: SECRET})
        assert safe.text == "connection failed"
        assert safe.cause is None

    def test_nested_plain_errors_keep_the_cause(self) -> None:
        """A chain without credential material stays chained."""
        outer = httpx.ConnectError("connection failed")
        outer.__cause__ = OSError("[Errno 61] Connection refused")
        safe = safe_transport_error(outer, {"Authorization": f"Bearer {SECRET}"})
        assert safe.cause is outer

    def test_cyclic_chain_ends(self) -> None:
        """A chain that loops back on itself is walked once."""
        outer = httpx.ConnectError("connection failed")
        inner = OSError("write failed")
        outer.__cause__ = inner
        inner.__context__ = outer
        safe = safe_transport_error(outer, {"Authorization": f"Bearer {SECRET}"})
        assert safe.cause is outer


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

    def test_illegal_custom_header_name_gets_the_fixed_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A header name that ``h11`` refuses gives the fixed message."""
        monkeypatch.setenv("MP_CUSTOM_HEADER_NAME", "X Bad Name")
        monkeypatch.setenv("MP_CUSTOM_HEADER_VALUE", SECRET)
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

    @pytest.mark.parametrize(
        "account",
        [
            {
                "type": "oauth_token",
                "name": "ci",
                "region": "us",
                "token": f"{SECRET} tail",
            },
            {
                "type": "service_account",
                "name": "sa",
                "region": "us",
                "username": "u",
                "secret": f"{SECRET}\nrest",
            },
        ],
        ids=["oauth-token", "service-account"],
    )
    def test_session_validation_error_hides_the_credential(
        self, account: dict[str, str]
    ) -> None:
        """A raw account dict inside ``Session`` fails without the secret."""
        with pytest.raises(ValidationError) as exc_info:
            Session.model_validate({"account": account, "project": {"id": "12345"}})

        assert SECRET not in str(exc_info.value)
        assert SECRET not in repr(exc_info.value)

    def test_documented_adapter_recipe_hides_the_credential(self) -> None:
        """The recipe in the ``Account`` help text gives errors without the secret."""
        assert "hide_input_in_errors=True" in ALIAS_DOCS["Account"]
        adapter: TypeAdapter[Account] = TypeAdapter(
            Account, config=ConfigDict(hide_input_in_errors=True)
        )
        with pytest.raises(ValidationError) as exc_info:
            adapter.validate_python(
                {
                    "type": "oauth_token",
                    "name": "ci",
                    "region": "us",
                    "token": f"{SECRET} tail",
                }
            )

        assert SECRET not in str(exc_info.value)
        assert SECRET not in repr(exc_info.value)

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


# ---- checks before the header is built -----------------------------------

_BAD_TOKENS = [
    pytest.param(f"{SECRET}\x00tail", id="nul"),
    pytest.param(f"{SECRET}\ntail", id="newline"),
    pytest.param(f"{SECRET} tail", id="space"),
    pytest.param(f"{SECRET}é", id="non-ascii"),
]

_BAD_HEADER_VALUES = [
    pytest.param(f"{SECRET}\x1btail", id="escape"),
    pytest.param(f"{SECRET}\ntail", id="newline"),
    pytest.param(f"{SECRET}\ttail", id="tab"),
    pytest.param(f"{SECRET}é", id="non-ascii"),
]


def _resolver_client(
    token: str, transport: httpx.BaseTransport, *, static: bool = False
) -> MixpanelAPIClient:
    """Build an OAuth client whose token resolver returns ``token``.

    Args:
        token: The bearer that the resolver returns.
        transport: Transport to use.
        static: ``True`` for a static-token account, ``False`` for a browser
            account.

    Returns:
        A client with retries disabled.
    """
    account: OAuthBrowserAccount | OAuthTokenAccount
    if static:
        account = OAuthTokenAccount(
            name="resolved", region="us", token=SecretStr("placeholder")
        )
    else:
        account = OAuthBrowserAccount(name="resolved", region="us")
    return MixpanelAPIClient(
        session=Session(account=account, project=Project(id="12345")),
        max_retries=0,
        token_resolver=_FixedTokenResolver(token),
        _transport=transport,
    )


class TestBearerIsCheckedBeforeTheHeaderIsBuilt:
    """A token from the token resolver is stripped and checked for each request."""

    @pytest.mark.parametrize("static", [False, True], ids=["browser", "static"])
    def test_padded_token_is_stripped(self, static: bool) -> None:
        """A token with a trailing newline goes on the wire without it."""
        seen: list[httpx.Headers] = []
        client = _resolver_client(
            PADDED_BEARER, _capturing_transport(seen), static=static
        )
        with client:
            client.app_request("GET", "/projects/12345/dashboards")

        assert [headers["authorization"] for headers in seen] == [f"Bearer {SECRET}"]

    @pytest.mark.parametrize("token", _BAD_TOKENS)
    @pytest.mark.parametrize(
        "call",
        [call for _, call, _ in _WRAPPED_SITES],
        ids=[name for name, _, _ in _WRAPPED_SITES],
    )
    def test_bad_token_raises_oauth_error_without_the_value(
        self, call: Callable[[MixpanelAPIClient], object], token: str
    ) -> None:
        """An unusable token stops the call with an error that names the account."""
        seen: list[httpx.Headers] = []
        with (
            _resolver_client(token, _capturing_transport(seen)) as client,
            pytest.raises(OAuthError) as exc_info,
        ):
            call(client)

        assert exc_info.value.code == "OAUTH_TOKEN_ERROR"
        assert "'resolved'" in exc_info.value.message
        assert "tail" not in exc_info.value.message
        assert seen == []
        _assert_no_secret(exc_info.value)

    @pytest.mark.parametrize("token", ["", " \n"], ids=["empty", "whitespace"])
    def test_blank_token_raises_oauth_error(self, token: str) -> None:
        """A blank token stops the call before an empty ``Bearer`` header goes out."""
        seen: list[httpx.Headers] = []
        with (
            _resolver_client(token, _capturing_transport(seen)) as client,
            pytest.raises(OAuthError) as exc_info,
        ):
            client.get_events()

        assert exc_info.value.code == "OAUTH_TOKEN_ERROR"
        assert "'resolved'" in exc_info.value.message
        assert seen == []

    def test_account_auth_header_strips_the_token(self) -> None:
        """``auth_header`` on the OAuth account models strips the token."""
        resolver = _FixedTokenResolver(PADDED_BEARER)
        browser = OAuthBrowserAccount(name="resolved", region="us")
        static = OAuthTokenAccount(
            name="resolved", region="us", token=SecretStr("placeholder")
        )

        assert browser.auth_header(token_resolver=resolver) == f"Bearer {SECRET}"
        assert static.auth_header(token_resolver=resolver) == f"Bearer {SECRET}"

    @pytest.mark.parametrize("token", _BAD_TOKENS)
    def test_account_auth_header_rejects_a_bad_token(self, token: str) -> None:
        """``auth_header`` on the OAuth account models applies the same check."""
        resolver = _FixedTokenResolver(token)
        accounts: list[OAuthBrowserAccount | OAuthTokenAccount] = [
            OAuthBrowserAccount(name="resolved", region="us"),
            OAuthTokenAccount(
                name="resolved", region="us", token=SecretStr("placeholder")
            ),
        ]
        for account in accounts:
            with pytest.raises(OAuthError) as exc_info:
                account.auth_header(token_resolver=resolver)

            assert "'resolved'" in exc_info.value.message
            _assert_no_secret(exc_info.value)


class TestCustomHeaderValueIsChecked:
    """A custom header value is stripped and checked on entry and per request."""

    def test_padded_env_value_is_stripped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``MP_CUSTOM_HEADER_VALUE`` with a trailing newline is sent without it."""
        monkeypatch.setenv("MP_CUSTOM_HEADER_NAME", CUSTOM_HEADER_NAME)
        monkeypatch.setenv("MP_CUSTOM_HEADER_VALUE", PADDED_BEARER)
        seen: list[httpx.Headers] = []
        client = MixpanelAPIClient(
            session=make_session(),
            max_retries=0,
            _transport=_capturing_transport(seen),
        )
        with client:
            client.app_request("GET", "/projects/12345/dashboards")

        assert [headers[CUSTOM_HEADER_NAME] for headers in seen] == [SECRET]

    def test_env_value_with_a_space_between_words_is_kept(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A space between words is legal in a header value and stays."""
        monkeypatch.setenv("MP_CUSTOM_HEADER_NAME", CUSTOM_HEADER_NAME)
        monkeypatch.setenv("MP_CUSTOM_HEADER_VALUE", "tool/1.0 (internal build)")
        seen: list[httpx.Headers] = []
        client = MixpanelAPIClient(
            session=make_session(),
            max_retries=0,
            _transport=_capturing_transport(seen),
        )
        with client:
            client.app_request("GET", "/projects/12345/dashboards")

        assert seen[0][CUSTOM_HEADER_NAME] == "tool/1.0 (internal build)"

    @pytest.mark.parametrize("value", _BAD_HEADER_VALUES)
    def test_bad_env_value_raises_config_error_without_the_value(
        self, monkeypatch: pytest.MonkeyPatch, value: str
    ) -> None:
        """A bad ``MP_CUSTOM_HEADER_VALUE`` stops the call and names the variable."""
        monkeypatch.setenv("MP_CUSTOM_HEADER_NAME", CUSTOM_HEADER_NAME)
        monkeypatch.setenv("MP_CUSTOM_HEADER_VALUE", value)
        seen: list[httpx.Headers] = []
        client = MixpanelAPIClient(
            session=make_session(),
            max_retries=0,
            _transport=_capturing_transport(seen),
        )
        with client, pytest.raises(ConfigError) as exc_info:
            client.get_events()

        assert "MP_CUSTOM_HEADER_VALUE" in exc_info.value.message
        assert "tail" not in exc_info.value.message
        assert seen == []
        _assert_no_secret(exc_info.value)

    def test_padded_session_header_is_stripped(self) -> None:
        """A padded value in ``Session.headers`` is sent without the padding."""
        session = make_session().replace(headers={CUSTOM_HEADER_NAME: PADDED_BEARER})
        seen: list[httpx.Headers] = []
        client = MixpanelAPIClient(
            session=session, max_retries=0, _transport=_capturing_transport(seen)
        )
        with client:
            client.app_request("GET", "/projects/12345/dashboards")

        assert [headers[CUSTOM_HEADER_NAME] for headers in seen] == [SECRET]

    @pytest.mark.parametrize(
        "value", [*_BAD_HEADER_VALUES, pytest.param(f"{SECRET}\x00tail", id="nul")]
    )
    def test_bad_session_header_raises_config_error_without_the_value(
        self, value: str
    ) -> None:
        """A bad value in ``Session.headers`` stops the call and names the header."""
        session = make_session().replace(headers={CUSTOM_HEADER_NAME: value})
        seen: list[httpx.Headers] = []
        client = MixpanelAPIClient(
            session=session, max_retries=0, _transport=_capturing_transport(seen)
        )
        with client, pytest.raises(ConfigError) as exc_info:
            client.get_events()

        assert CUSTOM_HEADER_NAME in exc_info.value.message
        assert "tail" not in exc_info.value.message
        assert seen == []
        _assert_no_secret(exc_info.value)

    def test_config_value_is_stripped(self, tmp_path: Path) -> None:
        """A padded ``[settings].custom_header`` value loads without the padding."""
        config_path = tmp_path / "config.toml"
        config_path.write_text(
            "[settings]\n"
            f'custom_header = {{ name = "{CUSTOM_HEADER_NAME}", '
            f'value = "{SECRET}\\n" }}\n',
            encoding="utf-8",
        )
        config_path.chmod(0o600)
        header = ConfigManager(config_path=config_path).get_custom_header()

        assert header == (CUSTOM_HEADER_NAME, SECRET)

    def test_bad_config_value_raises_config_error_without_the_value(
        self, tmp_path: Path
    ) -> None:
        """A bad ``[settings].custom_header`` value raises and names the setting."""
        config_path = tmp_path / "config.toml"
        config_path.write_text(
            "[settings]\n"
            f'custom_header = {{ name = "{CUSTOM_HEADER_NAME}", '
            f'value = "{SECRET}\\u0000tail" }}\n',
            encoding="utf-8",
        )
        config_path.chmod(0o600)
        with pytest.raises(ConfigError) as exc_info:
            ConfigManager(config_path=config_path).get_custom_header()

        assert "custom_header" in exc_info.value.message
        assert "tail" not in exc_info.value.message
        _assert_no_secret(exc_info.value)

    def test_set_custom_header_writes_the_stripped_value(self, tmp_path: Path) -> None:
        """``set_custom_header`` strips the value before it writes the file."""
        config_path = tmp_path / "config.toml"
        ConfigManager(config_path=config_path).set_custom_header(
            name=CUSTOM_HEADER_NAME, value=PADDED_BEARER
        )

        assert f'value = "{SECRET}"' in config_path.read_text(encoding="utf-8")

    def test_set_custom_header_rejects_a_bad_value_without_the_value(
        self, tmp_path: Path
    ) -> None:
        """``set_custom_header`` refuses a bad value and writes nothing."""
        config_path = tmp_path / "config.toml"
        with pytest.raises(ConfigError) as exc_info:
            ConfigManager(config_path=config_path).set_custom_header(
                name=CUSTOM_HEADER_NAME, value=f"{SECRET}\x00tail"
            )

        assert CUSTOM_HEADER_NAME in exc_info.value.message
        _assert_no_secret(exc_info.value)
        assert not config_path.exists()


class TestPerCallHeaderValueIsChecked:
    """A header value passed to ``request()`` is stripped and checked."""

    def test_padded_value_is_stripped(self) -> None:
        """A per-call value with a trailing newline is sent without it."""
        seen: list[httpx.Headers] = []
        client = MixpanelAPIClient(
            session=make_session(),
            max_retries=0,
            _transport=_capturing_transport(seen),
        )
        with client:
            client.request(
                "GET",
                "https://mixpanel.com/api/app/me",
                headers={CUSTOM_HEADER_NAME: PADDED_BEARER},
            )

        assert [headers[CUSTOM_HEADER_NAME] for headers in seen] == [SECRET]

    @pytest.mark.parametrize("value", _BAD_HEADER_VALUES)
    def test_bad_value_raises_config_error_without_the_value(self, value: str) -> None:
        """A bad per-call value stops the call and names the header."""
        seen: list[httpx.Headers] = []
        client = MixpanelAPIClient(
            session=make_session(),
            max_retries=0,
            _transport=_capturing_transport(seen),
        )
        with client, pytest.raises(ConfigError) as exc_info:
            client.request(
                "GET",
                "https://mixpanel.com/api/app/me",
                headers={CUSTOM_HEADER_NAME: value},
            )

        assert CUSTOM_HEADER_NAME in exc_info.value.message
        assert "tail" not in exc_info.value.message
        assert seen == []
        _assert_no_secret(exc_info.value)


class TestCustomValueUnderALibraryHeaderName:
    """A custom value that replaces a header of the library is still masked."""

    def test_env_value_named_user_agent_is_not_in_the_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``MP_CUSTOM_HEADER_NAME=User-Agent`` does not exempt the value."""
        monkeypatch.setenv("MP_CUSTOM_HEADER_NAME", "User-Agent")
        monkeypatch.setenv("MP_CUSTOM_HEADER_VALUE", SECRET)
        client = MixpanelAPIClient(
            session=make_session(), max_retries=0, _transport=_quoting_transport()
        )
        with client, pytest.raises(MixpanelHeadlessError) as exc_info:
            client.app_request("GET", "/projects/12345/dashboards")

        assert REDACTED in exc_info.value.message
        assert exc_info.value.__cause__ is None
        _assert_no_secret(exc_info.value)

    def test_session_header_named_user_agent_is_not_in_the_error(self) -> None:
        """A ``User-Agent`` entry in ``Session.headers`` is masked too."""
        session = make_session().replace(headers={"User-Agent": SECRET})
        client = MixpanelAPIClient(
            session=session, max_retries=0, _transport=_quoting_transport()
        )
        with client, pytest.raises(MixpanelHeadlessError) as exc_info:
            client.app_request("GET", "/projects/12345/dashboards")

        assert REDACTED in exc_info.value.message
        assert exc_info.value.__cause__ is None
        _assert_no_secret(exc_info.value)


# ---- what a user or a tool reads -------------------------------------------


@pytest.fixture
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point ``HOME`` and ``MP_CONFIG_PATH`` at a temporary directory."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MP_CONFIG_PATH", str(tmp_path / ".mp" / "config.toml"))


def _use_padded_client_for_every_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the library build the padded-bearer client for every session.

    Args:
        monkeypatch: Pytest monkeypatch fixture.
    """

    def factory(session: Session, **kwargs: object) -> MixpanelAPIClient:
        """Build the padded-bearer client in place of the requested client.

        Args:
            session: The requested session (unused).
            **kwargs: The other constructor arguments (unused).

        Returns:
            A client whose Authorization header fails the ``h11`` check.
        """
        return _padded_bearer_client()

    monkeypatch.setattr(api_client_mod, "MixpanelAPIClient", factory)


def _load_auth_manager() -> dict[str, Any]:
    """Run the plugin's ``auth_manager.py`` script and return its globals.

    ``runpy`` compiles the source in memory, so no bytecode file appears in
    the plugin tree, which ships as it is.

    Returns:
        The module globals of the script. Its ``main()`` does not run.
    """
    return runpy.run_path(str(AUTH_MANAGER_SCRIPT), run_name="plugin_auth_manager")


class TestSurfacedOutputs:
    """No output that a user or a tool reads holds the bearer of the request."""

    @pytest.mark.parametrize(
        "call",
        [call for _, call, _ in _WRAPPED_SITES],
        ids=[name for name, _, _ in _WRAPPED_SITES],
    )
    def test_cli_error_output_has_no_secret(
        self,
        call: Callable[[MixpanelAPIClient], object],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The CLI error handler prints the error without the bearer and exits."""

        @handle_errors
        def command() -> None:
            """Run the call under the CLI error handler."""
            with _padded_bearer_client() as client:
                call(client)

        with pytest.raises(typer.Exit) as exc_info:
            command()

        captured = capsys.readouterr()
        assert exc_info.value.exit_code == ExitCode.GENERAL_ERROR
        assert "Error:" in captured.err
        assert "Traceback" not in captured.err
        assert SECRET not in _printed(captured.out + captured.err)

    def test_account_test_result_has_no_secret(
        self, isolated_config: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``accounts.test()`` reports a header error without the bearer."""
        accounts_ns.add(
            "team",
            type="service_account",
            region="us",
            default_project="12345",
            username="u",
            secret=SecretStr("s"),
        )
        _use_padded_client_for_every_session(monkeypatch)

        result = accounts_ns.test("team")

        assert result.ok is False
        assert result.error_code == "HTTP_ERROR"
        assert result.error is not None
        assert LOCAL_PROTOCOL_ERROR_MESSAGE in result.error
        assert SECRET not in result.model_dump_json()

    def test_mp_account_test_output_has_no_secret(
        self, isolated_config: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``mp account test`` prints the failed result without the bearer."""
        accounts_ns.add(
            "team",
            type="service_account",
            region="us",
            default_project="12345",
            username="u",
            secret=SecretStr("s"),
        )
        _use_padded_client_for_every_session(monkeypatch)

        result = CliRunner().invoke(app, ["account", "test", "team"])

        assert result.exit_code == 0, result.output
        assert "HTTP_ERROR" in result.output
        assert SECRET not in _printed(result.output)

    def test_mp_login_probe_output_has_no_secret(
        self, isolated_config: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``mp login`` prints the failed probe attempts without the bearer."""
        monkeypatch.setenv("MP_OAUTH_TOKEN", SECRET)
        real_probe = rp_mod.probe_region

        def probe_over_h11(
            client_factory: object, headers: dict[str, str], **kwargs: Any
        ) -> rp_mod.RegionProbeResult:
            """Run the real probe with a padded header over the ``h11`` check.

            Args:
                client_factory: The requested client factory (unused).
                headers: The requested headers (unused).
                **kwargs: The other probe arguments.

            Returns:
                The probe result (the probe raises before it returns).
            """
            padded = {"Authorization": f"Bearer {PADDED_BEARER}"}
            return real_probe(_h11_client_factory, padded, **kwargs)

        monkeypatch.setattr(rp_mod, "probe_region", probe_over_h11)

        result = CliRunner().invoke(app, ["login"])

        assert result.exit_code == ExitCode.AUTH_ERROR, result.output
        assert "Probe results:" in result.output
        assert SECRET not in _printed(result.output)

    @pytest.mark.parametrize("verbose", [False, True], ids=["default", "verbose"])
    def test_plugin_error_envelope_has_no_secret(
        self, verbose: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The plugin's error envelope for a header error holds no bearer."""
        if verbose:
            monkeypatch.setenv("MP_VERBOSE", "1")
        else:
            monkeypatch.delenv("MP_VERBOSE", raising=False)
        auth_manager = _load_auth_manager()
        with (
            _padded_bearer_client() as client,
            pytest.raises(MixpanelHeadlessError) as exc_info,
        ):
            client.me()

        envelope = auth_manager["_err"](exc_info.value)

        assert envelope["error"]["code"] == "HTTP_ERROR"
        assert "cause" not in envelope["error"]
        assert SECRET not in json.dumps(envelope, default=str)

    def test_plugin_error_envelope_for_a_quoting_error_has_no_secret(self) -> None:
        """The envelope has no ``cause`` when the transport error quotes the bearer."""
        auth_manager = _load_auth_manager()
        with (
            _padded_bearer_client(_connect_error_quoting(SECRET)) as client,
            pytest.raises(MixpanelHeadlessError) as exc_info,
        ):
            client.me()

        envelope = auth_manager["_err"](exc_info.value)

        assert "cause" not in envelope["error"]
        assert SECRET not in json.dumps(envelope, default=str)
