"""Unit tests for the record plugin's transport wrapper (design D1, PR-2).

Covers the PR-2 mandated cases: a transport round-trip through a live
``RecordSession`` (entry-point wrap + transport hook + attribution), a
stream-backed response captured by the TEE without disturbing the consumer's
chunk boundaries (design D1.1), and the D1.4 virtual sleep advancing the
frozen monotonic clock.
"""

from __future__ import annotations

import sys
import unittest.mock as umock
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, SecretStr

from conformance.record.capture import EntryCallCapture, RecordedRequest
from conformance.record.clock import RecordClock
from conformance.record.plugin import RecordOptions, RecordSession
from mixpanel_headless._internal.auth.account import ServiceAccount
from mixpanel_headless._internal.auth.session import Project, Session
from mixpanel_headless.types import Metric


def _make_session() -> Session:
    """Build a small service-account session for wrapper tests.

    Returns:
        A ``Session`` bound to a fake service account on project 12345.
    """
    return Session(
        account=ServiceAccount(
            name="test_account",
            region="us",
            username="test_user",
            secret=SecretStr("test_secret"),
        ),
        project=Project(id="12345"),
    )


@pytest.fixture
def record_session(tmp_path: Path) -> Iterator[RecordSession]:
    """Provide an ACTIVATED record session, deactivated on teardown.

    Args:
        tmp_path: pytest-provided output directory for the session.

    Yields:
        The active :class:`RecordSession` (clock frozen, registry wrapped,
        transport hooked).
    """
    session = RecordSession(
        RecordOptions(
            out_dir=tmp_path / "vectors",
            extraction_date="2026-08-14",
            source_commit="0" * 40,
        )
    )
    session.activate()
    try:
        yield session
    finally:
        session.deactivate()


class _ChunkedStream(httpx.SyncByteStream):
    """Handler-side one-shot byte stream with explicit chunk boundaries."""

    def __init__(self, chunks: list[bytes]) -> None:
        """Store the chunk list to yield.

        Args:
            chunks: Body chunks in yield order.
        """
        self._chunks = chunks

    def __iter__(self) -> Iterator[bytes]:
        """Yield each configured chunk exactly once.

        Returns:
            Iterator over the configured chunks.
        """
        return iter(self._chunks)


def test_transport_round_trip_records_request_and_response(
    record_session: RecordSession,
) -> None:
    """A wrapped entry-point call records interaction + result (design D1.1/2).

    Drives ``api_client.list_annotations`` through a MockTransport and
    asserts the capture holds the attributed interaction (method, path,
    auth header, JSON body) and the encoded entry-call result.

    Raises:
        AssertionError: If any capture field is missing or wrong.
    """
    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve a fixed annotation list.

        Args:
            request: The incoming request.

        Returns:
            A 200 JSON response with one annotation.
        """
        del request
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "results": [
                    {
                        "id": 1,
                        "project_id": 12345,
                        "date": "2026-03-31",
                        "description": "hi",
                        "tags": [],
                    }
                ],
            },
        )

    record_session.begin_test("tests/unit/test_fake.py::test_round_trip", None)
    client = MixpanelAPIClient(
        session=_make_session(), _transport=httpx.MockTransport(handler)
    )
    result = client.list_annotations()
    record_session.finish_test("tests/unit/test_fake.py::test_round_trip")

    assert len(result) == 1
    capture = record_session.captures[-1]
    assert capture.nodeid == "tests/unit/test_fake.py::test_round_trip"
    calls = [
        c for c in capture.entry_calls if c.entry.api == "api_client.list_annotations"
    ]
    assert len(calls) == 1
    assert calls[0].returned
    assert len(capture.interactions) == 1
    interaction = capture.interactions[0]
    assert interaction.span_index == calls[0].index
    assert interaction.request.method == "GET"
    assert interaction.request.path.endswith("/annotations/")
    assert interaction.request.headers["authorization"].startswith("Basic ")
    assert interaction.response.status == 200
    assert interaction.response.body_bytes is not None
    assert b'"status"' in interaction.response.body_bytes


def test_stream_backed_response_teed_without_consuming(
    record_session: RecordSession,
) -> None:
    """The stream TEE records chunks as the consumer reads them (design D1.1).

    A raw ``httpx.Client`` streams a two-chunk body through MockTransport;
    the recorder must capture both chunk boundaries verbatim WITHOUT
    pre-reading (which would raise ``httpx.StreamConsumed`` for the test).

    Raises:
        AssertionError: If chunks are missing, merged, or reordered.
    """
    chunks = [b'{"a": 1}\n', b'{"b": 2}\n']

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve the chunked stream body.

        Args:
            request: The incoming request.

        Returns:
            A 200 response backed by :class:`_ChunkedStream`.
        """
        del request
        return httpx.Response(200, stream=_ChunkedStream(list(chunks)))

    record_session.begin_test("tests/unit/test_fake.py::test_stream", None)
    consumed: list[bytes] = []
    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        client.stream("GET", "https://example.test/export") as response,
    ):
        for chunk in response.iter_raw():
            consumed.append(chunk)
    record_session.finish_test("tests/unit/test_fake.py::test_stream")

    assert consumed == chunks  # consumer saw the exact boundaries
    capture = record_session.captures[-1]
    assert len(capture.interactions) == 1
    recorded = capture.interactions[0].response
    assert recorded.stream_chunks == chunks
    assert recorded.body_bytes is None
    # Raw-httpx traffic has no entry point on-stack (P7 pattern, D1.3).
    assert capture.interactions[0].span_index is None


def test_virtual_sleep_advances_frozen_monotonic_clock() -> None:
    """``time.sleep`` under the record clock advances ``time.monotonic``.

    Design D1.4: a plain no-op sleep under a frozen monotonic clock would
    loop forever in wall-clock-deadline polls; the virtual sleep must tick
    the frozen clock by exactly the requested duration.

    Raises:
        AssertionError: If the monotonic clock does not advance by the
            slept amount.
    """
    import time

    clock = RecordClock()
    clock.start()
    try:
        before = time.monotonic()
        time.sleep(1.5)
        after = time.monotonic()
    finally:
        clock.stop()
    assert after - before == pytest.approx(1.5)


def test_virtual_sleep_rejects_negative_durations() -> None:
    """Negative sleep durations raise ``ValueError`` like real ``time.sleep``.

    Raises:
        AssertionError: If no ``ValueError`` is raised.
    """
    import time

    clock = RecordClock()
    clock.start()
    try:
        with pytest.raises(ValueError, match="non-negative"):
            time.sleep(-1)
    finally:
        clock.stop()


def test_deterministic_uuid_stream_resets_per_test() -> None:
    """``uuid.uuid4`` yields the counter stream, reset by ``reset_test_state``.

    Raises:
        AssertionError: If the stream deviates from the D1.4 template or
            fails to reset.
    """
    import uuid

    clock = RecordClock()
    clock.start()
    try:
        first = str(uuid.uuid4())
        second = str(uuid.uuid4())
        clock.reset_test_state()
        third = str(uuid.uuid4())
    finally:
        clock.stop()
    assert first == "00000000-0000-4000-8000-000000000000"
    assert second == "00000000-0000-4000-8000-000000000001"
    assert third == first


# ---------------------------------------------------------------------------
# Session extraction Mock-safety + D5.2 acceptance paths (PR-5 fixes)
# ---------------------------------------------------------------------------


def test_sessions_for_tolerates_mock_client() -> None:
    """A Workspace wrapping a Mock client yields no session, no raise.

    Builder-only tests construct real ``Workspace`` objects around
    ``unittest.mock`` clients; the extractor must degrade to
    ``(None, ...)`` instead of raising inside the wrapped call (PR-5
    regression: 632 facade-builder tests failed under record mode).

    Raises:
        AssertionError: If a mock leaks through as a session.
    """
    from unittest.mock import Mock

    from mixpanel_headless.workspace import Workspace

    workspace = object.__new__(Workspace)
    workspace._api_client = Mock()
    workspace._session = Mock()
    client_session, facade_session = RecordSession._sessions_for(workspace, {})
    assert client_session is None
    assert facade_session is None


def test_sessions_for_returns_real_facade_session() -> None:
    """A real facade session survives the type gate.

    Raises:
        AssertionError: If the real ``Session`` is dropped.
    """
    from unittest.mock import Mock

    from mixpanel_headless.workspace import Workspace

    session = _make_session()
    workspace = object.__new__(Workspace)
    workspace._api_client = Mock()
    workspace._session = session
    client_session, facade_session = RecordSession._sessions_for(workspace, {})
    assert client_session is None
    assert facade_session is session


def _probe_style_span(input_encoded: dict[str, object]) -> object:
    """Build a session-less entry-call capture (``probe_region`` shape).

    Args:
        input_encoded: The encoded ``call.input`` carrying the credential.

    Returns:
        An :class:`EntryCallCapture` with no bound session.
    """
    from conformance.record.capture import EntryCallCapture
    from conformance.record.registry import REGISTRY_BY_API

    return EntryCallCapture(
        index=0,
        entry=REGISTRY_BY_API["region_probe.probe_region"],
        input_encoded=input_encoded,
        session=None,
        workspace_session=None,
    )


def test_verify_authorization_accepts_input_carried_credential(
    tmp_path: Path,
) -> None:
    """D5.2 path 3: an auth value present in ``call.input`` is accepted.

    Args:
        tmp_path: Session output directory (unused beyond construction).

    Raises:
        AssertionError: If the input-carried credential aborts recording.
    """
    from conformance.record.capture import RecordedRequest

    record = RecordSession(
        RecordOptions(
            out_dir=tmp_path, extraction_date="2026-08-14", source_commit="0" * 40
        )
    )
    span = _probe_style_span({"headers": {"Authorization": "Basic dTpz"}})
    snapshot = RecordedRequest(
        method="GET",
        scheme_host="https://mixpanel.com",
        path="/api/app/me",
        params={},
        headers={"authorization": "Basic dTpz"},
        content=b"",
    )
    record._verify_authorization("tests/x.py::t", span, snapshot)  # type: ignore[arg-type]
    assert record.fatal_error is None


def test_verify_authorization_rejects_foreign_credential(tmp_path: Path) -> None:
    """D5.2: an auth value from NOWHERE (no session, not in input) aborts.

    Args:
        tmp_path: Session output directory (unused beyond construction).

    Raises:
        AssertionError: If the foreign credential is accepted.
    """
    import pytest as _pytest

    from conformance.record.capture import RecordedRequest, RecordingAbortError

    record = RecordSession(
        RecordOptions(
            out_dir=tmp_path, extraction_date="2026-08-14", source_commit="0" * 40
        )
    )
    span = _probe_style_span({"headers": {"Authorization": "Basic dTpz"}})
    snapshot = RecordedRequest(
        method="GET",
        scheme_host="https://mixpanel.com",
        path="/api/app/me",
        params={},
        headers={"authorization": "Basic c29tZW9uZTplbHNl"},
        content=b"",
    )
    with _pytest.raises(RecordingAbortError):
        record._verify_authorization("tests/x.py::t", span, snapshot)  # type: ignore[arg-type]
    assert record.fatal_error is not None


def test_verify_authorization_defers_resolver_backed_session(
    tmp_path: Path,
) -> None:
    """D5.2 path 2: resolver-backed sessions defer verification to emit.

    Args:
        tmp_path: Session output directory (unused beyond construction).

    Raises:
        AssertionError: If a resolver-backed bearer aborts recording.
    """
    from conformance.record.capture import EntryCallCapture, RecordedRequest
    from conformance.record.registry import REGISTRY_BY_API
    from mixpanel_headless._internal.auth.account import OAuthTokenAccount

    record = RecordSession(
        RecordOptions(
            out_dir=tmp_path, extraction_date="2026-08-14", source_commit="0" * 40
        )
    )
    session = Session(
        account=OAuthTokenAccount(name="ci", region="us", token_env="MP_OAUTH_TOKEN"),
        project=Project(id="12345"),
    )
    span = EntryCallCapture(
        index=0,
        entry=REGISTRY_BY_API["api_client.list_annotations"],
        input_encoded={},
        session=session,
        workspace_session=None,
    )
    snapshot = RecordedRequest(
        method="GET",
        scheme_host="https://mixpanel.com",
        path="/api/app/projects/12345/annotations/",
        params={},
        headers={"authorization": "Bearer resolved-tok"},
        content=b"",
    )
    record._verify_authorization("tests/x.py::t", span, snapshot)
    assert record.fatal_error is None


class _FixedResolver:
    """Token resolver stand-in that returns one bearer for every account."""

    def __init__(self, token: str) -> None:
        """Store the bearer.

        Args:
            token: The bearer to return.
        """
        self._token = token

    def get_browser_token(self, name: str, region: str) -> str:  # noqa: ARG002 — protocol signature
        """Return the stored bearer for a browser account.

        Args:
            name: Account name (unused).
            region: Account region (unused).

        Returns:
            The stored bearer.
        """
        return self._token

    def get_static_token(self, account: object) -> str:  # noqa: ARG002 — protocol signature
        """Return the stored bearer for a static-token account.

        Args:
            account: The account (unused).

        Returns:
            The stored bearer.
        """
        return self._token


def _inline_token_span(*, token_resolver_injected: bool) -> EntryCallCapture:
    """Build an entry-call capture bound to an inline ``oauth_token`` session.

    Args:
        token_resolver_injected: Whether the requesting client had a
            test-injected token resolver.

    Returns:
        An :class:`EntryCallCapture` whose session expects
        ``Bearer placeholder``.
    """
    from conformance.record.registry import REGISTRY_BY_API
    from mixpanel_headless._internal.auth.account import OAuthTokenAccount

    session = Session(
        account=OAuthTokenAccount(
            name="resolved", region="us", token=SecretStr("placeholder")
        ),
        project=Project(id="12345"),
    )
    return EntryCallCapture(
        index=0,
        entry=REGISTRY_BY_API["api_client.app_request"],
        input_encoded={},
        session=session,
        workspace_session=None,
        token_resolver_injected=token_resolver_injected,
    )


def _bearer_snapshot(value: str) -> RecordedRequest:
    """Build a recorded App API request that carries ``value`` as its auth.

    Args:
        value: The observed ``authorization`` header value.

    Returns:
        A :class:`RecordedRequest`.
    """
    return RecordedRequest(
        method="GET",
        scheme_host="https://mixpanel.com",
        path="/api/app/projects/12345/dashboards",
        params={},
        headers={"authorization": value},
        content=b"",
    )


def _bare_record_session(tmp_path: Path) -> RecordSession:
    """Build an inactive record session for direct verification calls.

    Args:
        tmp_path: Session output directory.

    Returns:
        A :class:`RecordSession` that was never activated.
    """
    return RecordSession(
        RecordOptions(
            out_dir=tmp_path, extraction_date="2026-08-14", source_commit="0" * 40
        )
    )


def test_verify_authorization_excludes_injected_resolver_mismatch(
    tmp_path: Path,
) -> None:
    """A bearer from an injected resolver excludes the capture, not the run.

    Args:
        tmp_path: Session output directory (unused beyond construction).
    """
    record = _bare_record_session(tmp_path)
    span = _inline_token_span(token_resolver_injected=True)
    record._verify_authorization(
        "tests/x.py::t", span, _bearer_snapshot("Bearer from-the-resolver")
    )
    assert record.fatal_error is None
    assert span.excluded_reason == "unserializable_input"


def test_verify_authorization_keeps_matching_injected_resolver_capture(
    tmp_path: Path,
) -> None:
    """An injected resolver that returns the session's token keeps the capture.

    Args:
        tmp_path: Session output directory (unused beyond construction).
    """
    record = _bare_record_session(tmp_path)
    span = _inline_token_span(token_resolver_injected=True)
    record._verify_authorization(
        "tests/x.py::t", span, _bearer_snapshot("Bearer placeholder")
    )
    assert record.fatal_error is None
    assert span.excluded_reason is None


def test_verify_authorization_rejects_session_mismatch_without_injected_resolver(
    tmp_path: Path,
) -> None:
    """A bearer that differs from the session under the default resolver aborts.

    Args:
        tmp_path: Session output directory (unused beyond construction).
    """
    from conformance.record.capture import RecordingAbortError

    record = _bare_record_session(tmp_path)
    span = _inline_token_span(token_resolver_injected=False)
    with pytest.raises(RecordingAbortError):
        record._verify_authorization(
            "tests/x.py::t", span, _bearer_snapshot("Bearer from-nowhere")
        )
    assert record.fatal_error is not None
    assert span.excluded_reason is None


def test_verify_authorization_rejects_non_bearer_mismatch_with_injected_resolver(
    tmp_path: Path,
) -> None:
    """An injected resolver cannot explain a Basic header, so the run still aborts.

    Basic authentication never asks the token resolver, so a foreign Basic
    value on a service-account session, or a Basic value where the session
    expects a bearer, keeps the leak check.

    Args:
        tmp_path: Session output directory (unused beyond construction).
    """
    from conformance.record.capture import RecordingAbortError
    from conformance.record.registry import REGISTRY_BY_API

    service_span = EntryCallCapture(
        index=0,
        entry=REGISTRY_BY_API["api_client.app_request"],
        input_encoded={},
        session=_make_session(),
        workspace_session=None,
        token_resolver_injected=True,
    )
    cases = [
        (service_span, "Basic c29tZW9uZTplbHNl"),
        (_inline_token_span(token_resolver_injected=True), "Basic c29tZW9uZTplbHNl"),
    ]
    for span, observed in cases:
        record = _bare_record_session(tmp_path)
        with pytest.raises(RecordingAbortError):
            record._verify_authorization(
                "tests/x.py::t", span, _bearer_snapshot(observed)
            )
        assert span.excluded_reason is None


def _paged_annotation_handler(request: httpx.Request) -> httpx.Response:
    """Serve one page of annotations with no next cursor.

    Args:
        request: The incoming request (ignored).

    Returns:
        A 200 JSON response in the paginated App API shape.
    """
    del request
    return httpx.Response(
        200,
        json={
            "status": "ok",
            "results": [{"id": 1}],
            "pagination": {"page_size": 100, "next_cursor": None},
        },
    )


def test_paginate_all_with_injected_resolver_excludes_instead_of_aborting(
    record_session: RecordSession,
) -> None:
    """``paginate_all(client, ...)`` sees the client that it receives as an argument.

    The receiver is None and the client arrives as an argument, so the
    resolver check must read the arguments before clients are dropped.

    Args:
        record_session: The activated record session.
    """
    from mixpanel_headless._internal import pagination
    from mixpanel_headless._internal.api_client import MixpanelAPIClient
    from mixpanel_headless._internal.auth.account import OAuthTokenAccount

    session = Session(
        account=OAuthTokenAccount(
            name="resolved", region="us", token=SecretStr("placeholder")
        ),
        project=Project(id="12345"),
    )
    nodeid = "tests/unit/test_fake.py::test_paginate_with_resolver"
    record_session.begin_test(nodeid, None)
    with MixpanelAPIClient(
        session=session,
        token_resolver=_FixedResolver("from-the-resolver"),
        _transport=httpx.MockTransport(_paged_annotation_handler),
    ) as client:
        items = list(pagination.paginate_all(client, "/projects/12345/annotations/"))
    record_session.finish_test(nodeid)

    assert items == [{"id": 1}]
    assert record_session.fatal_error is None
    call = record_session.captures[-1].entry_calls[0]
    assert call.entry.api == "pagination.paginate_all"
    assert call.token_resolver_injected is True
    assert call.excluded_reason == "unserializable_input"


def test_token_resolver_injected_counts_a_default_resolver_subclass() -> None:
    """A subclass of ``OnDiskTokenResolver`` can return any bearer, so it counts."""
    from conformance.record.plugin import _token_resolver_injected
    from mixpanel_headless._internal.api_client import MixpanelAPIClient
    from mixpanel_headless._internal.auth.token_resolver import OnDiskTokenResolver

    class _OverridingResolver(OnDiskTokenResolver):
        """Default resolver subclass that a test could override."""

    with MixpanelAPIClient(
        session=_make_session(), token_resolver=_OverridingResolver()
    ) as client:
        assert _token_resolver_injected(client, {}) is True


def test_token_resolver_injected_detects_the_client_resolver() -> None:
    """Only a client built with a custom token resolver counts as injected."""
    from conformance.record.plugin import _token_resolver_injected
    from mixpanel_headless._internal.api_client import MixpanelAPIClient
    from mixpanel_headless.workspace import Workspace

    custom = MixpanelAPIClient(
        session=_make_session(), token_resolver=_FixedResolver("tok")
    )
    default = MixpanelAPIClient(session=_make_session())
    workspace = object.__new__(Workspace)
    workspace._api_client = custom
    try:
        assert _token_resolver_injected(custom, {}) is True
        assert _token_resolver_injected(default, {}) is False
        assert _token_resolver_injected(workspace, {}) is True
        assert _token_resolver_injected(None, {"client": custom}) is True
        assert _token_resolver_injected(None, {"client": default}) is False
        assert _token_resolver_injected(None, {}) is False
        assert _token_resolver_injected(umock.Mock(), {}) is False
    finally:
        custom.close()
        default.close()


def test_client_checks_survive_a_patched_client_class(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A test that swaps the client class for a factory does not break capture.

    Args:
        monkeypatch: Pytest monkeypatch fixture.
    """
    from conformance.record.plugin import (
        _library_client_types,
        _token_resolver_injected,
    )
    from mixpanel_headless._internal import api_client as api_client_mod
    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    _library_client_types()
    client = MixpanelAPIClient(
        session=_make_session(), token_resolver=_FixedResolver("tok")
    )

    def factory(session: Session, **kwargs: object) -> MixpanelAPIClient:
        """Stand in for the client class, as a test factory does.

        Args:
            session: The requested session (unused).
            **kwargs: The other constructor arguments (unused).

        Returns:
            The prebuilt client.
        """
        del session, kwargs
        return client

    monkeypatch.setattr(api_client_mod, "MixpanelAPIClient", factory)
    try:
        assert RecordSession._is_client_like(client) is True
        assert RecordSession._sessions_for(client, {}) == (client._session, None)
        assert _token_resolver_injected(client, {}) is True
    finally:
        client.close()


def test_reset_test_state_moves_clock_back_to_epoch() -> None:
    """Per-test reset returns the frozen clock to the epoch (design D1.4).

    Virtual-sleep ticks must not accumulate across tests: jittered backoff
    durations would otherwise leak a nondeterministic offset into every
    later ``datetime.now()``-derived payload (PR-5 double-run regression).

    Raises:
        AssertionError: If time survives the reset.
    """
    import datetime as _dt
    import time as _time

    clock = RecordClock()
    clock.start()
    try:
        epoch_now = _dt.datetime.now(_dt.timezone.utc)
        _time.sleep(123.456)
        assert _dt.datetime.now(_dt.timezone.utc) > epoch_now
        clock.reset_test_state()
        assert _dt.datetime.now(_dt.timezone.utc) == epoch_now
    finally:
        clock.stop()


def test_snapshot_request_records_percent_encoded_path() -> None:
    """The transport snapshot keeps the RAW (encoded) request path.

    ``httpx.URL.path`` percent-decodes, which would erase the library's
    URL-encoding contract (PR-5 audit finding F3: a port that fails to
    encode ``"My Event / Test"`` would replay identically).

    Raises:
        AssertionError: If the decoded path leaks into the snapshot.
    """
    from urllib.parse import quote

    from conformance.record.capture import snapshot_request

    encoded = quote("My Event / Test", safe="")
    request = httpx.Request(
        "POST",
        f"https://mixpanel.com/api/app/projects/12345/schemas/event/{encoded}",
        params={"q": "1"},
    )
    snapshot = snapshot_request(request)
    assert snapshot.path == (
        "/api/app/projects/12345/schemas/event/My%20Event%20%2F%20Test"
    )
    assert snapshot.params == {"q": "1"}


def test_client_options_captured_only_when_non_default() -> None:
    """Non-default ``max_retries`` is captured; the default is omitted (F4).

    Raises:
        AssertionError: If defaults leak in or non-defaults are dropped.
    """
    import httpx as _httpx

    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    transport = _httpx.MockTransport(lambda _request: _httpx.Response(200))
    session = _make_session()
    tuned = MixpanelAPIClient(session=session, max_retries=1, _transport=transport)
    default = MixpanelAPIClient(session=session, _transport=transport)
    assert RecordSession._client_options_for(tuned, {}) == {"max_retries": 1}
    assert RecordSession._client_options_for(default, {}) is None
    assert RecordSession._client_options_for(None, {"client": tuned}) == {
        "max_retries": 1
    }


def test_transport_error_message_captured(record_session: RecordSession) -> None:
    """A handler-raised exception records class name AND message (PR-6).

    ``probe_region`` embeds ``f"{type(e).__name__}: {e}"`` in its error
    details, so replay must re-raise with the recorded message to
    reproduce ``details_contain`` byte-for-byte.

    Raises:
        AssertionError: If the class name or message is missing.
    """
    from mixpanel_headless._internal.api_client import MixpanelAPIClient
    from mixpanel_headless.exceptions import MixpanelHeadlessError

    def handler(request: httpx.Request) -> httpx.Response:
        """Raise a transport error for every request.

        Args:
            request: The incoming request.

        Raises:
            httpx.ConnectError: Always, with a fixed message.
        """
        del request
        raise httpx.ConnectError("DNS lookup failed")

    record_session.begin_test("tests/unit/test_fake.py::test_transport_error", None)
    client = MixpanelAPIClient(
        session=_make_session(), _transport=httpx.MockTransport(handler)
    )
    with pytest.raises((httpx.ConnectError, MixpanelHeadlessError)):
        client.list_annotations()
    record_session.finish_test("tests/unit/test_fake.py::test_transport_error")

    capture = record_session.captures[-1]
    assert capture.interactions, "transport interaction was not captured"
    response = capture.interactions[0].response
    assert response.transport_error == "ConnectError"
    assert response.transport_error_message == "DNS lookup failed"


def test_callback_proxy_records_call_log(record_session: RecordSession) -> None:
    """Callback-eligible kwargs are proxied and their calls logged (D4.4).

    Drives ``region_probe.probe_region`` whose ``client_factory`` kwarg is
    callback-tagged; the proxy must record the positional args of every
    invocation while delegating to the test factory unchanged.

    Raises:
        AssertionError: If the call log is missing or wrong.
    """
    from mixpanel_headless._internal.auth.region_probe import probe_region

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve a 200 for the /me probe.

        Args:
            request: The incoming request.

        Returns:
            An empty 200 response.
        """
        del request
        return httpx.Response(200, json={"results": {}})

    def factory(region: str) -> httpx.Client:
        """Build a probe client over the mock transport.

        Args:
            region: Region being probed.

        Returns:
            A client whose traffic hits the mock transport.
        """
        del region
        return httpx.Client(
            transport=httpx.MockTransport(handler),
            base_url="https://mixpanel.com",
        )

    record_session.begin_test("tests/unit/test_fake.py::test_callback_proxy", None)
    result = probe_region(factory, {"Authorization": "Basic xxx"})
    record_session.finish_test("tests/unit/test_fake.py::test_callback_proxy")

    assert result.region == "us"
    calls = [
        c
        for c in record_session.captures[-1].entry_calls
        if c.entry.api == "region_probe.probe_region"
    ]
    assert len(calls) == 1
    assert calls[0].excluded_reason is None
    assert calls[0].callback_calls == {"client_factory": [["us"]]}
    encoded_input = calls[0].input_encoded
    assert encoded_input is not None
    assert encoded_input["client_factory"] == {
        "$type": "callback",
        "name": "client_factory",
    }


def test_mock_collaborator_invocation_excludes_capture(
    record_session: RecordSession,
) -> None:
    """Invoking a mocked ``_api`` collaborator excludes the capture (PR-6).

    ``ReplaysService.sign`` delegates to ``_api.sign_replays``; when the
    test wired a mock client there, the mock's configured return value is
    contract the vector cannot carry, so the capture must be excluded as
    ``unserializable_input``.

    Raises:
        AssertionError: If the capture stays includable.
    """
    import unittest.mock as umock

    from mixpanel_headless._internal.services.replays import ReplaysService

    mock_api = umock.MagicMock()
    mock_api.sign_replays.return_value = []
    service = ReplaysService(mock_api)

    record_session.begin_test("tests/unit/test_fake.py::test_mock_collab", None)
    assert service.sign(["r-1"]) == []
    record_session.finish_test("tests/unit/test_fake.py::test_mock_collab")

    calls = [
        c
        for c in record_session.captures[-1].entry_calls
        if c.entry.api == "replays.sign"
    ]
    assert len(calls) == 1
    assert calls[0].excluded_reason == "unserializable_input"


def _validate_inline_metric(metric: Metric) -> None:
    """Call ``validate_query_args`` with one metric and neutral arguments.

    Args:
        metric: The metric to validate.
    """
    from mixpanel_headless._internal import validation

    validation.validate_query_args(
        events=[metric],
        math="total",
        math_property=None,
        per_user=None,
        from_date=None,
        to_date=None,
        last=30,
        has_formula=False,
        rolling=None,
        cumulative=False,
        group_by=None,
        formulas=[],
    )


def _validator_calls(record_session: RecordSession) -> list[EntryCallCapture]:
    """Return the ``validate_query_args`` calls of the last captured test.

    Args:
        record_session: The active record session.

    Returns:
        The matching entry-call captures.
    """
    return [
        c
        for c in record_session.captures[-1].entry_calls
        if c.entry.api == "validation.validate_query_args"
    ]


def test_input_its_constructor_refuses_is_unserializable(
    record_session: RecordSession,
) -> None:
    """An input that its constructor refuses on decode is excluded.

    The test changes the event list of a ``Metric`` after construction.
    The value encodes, but replay rebuilds it through the constructor,
    which refuses a ``FunnelStep`` there, so no vector can carry it. The
    check decodes through wrapped constructors, and none of those calls
    may join the capture (one would record a guard error that the test
    never caused).

    Raises:
        AssertionError: If the capture stays includable.
    """
    from mixpanel_headless.types import Filter, FunnelStep

    events: list[object] = ["Login", "Signup"]
    metric = Metric(events, filters=[Filter.equals("country", "US")])  # type: ignore[arg-type]
    events[1] = FunnelStep("Signup")

    nodeid = "tests/unit/test_fake.py::test_changed_after_construction"
    record_session.begin_test(nodeid, None)
    _validate_inline_metric(metric)
    record_session.finish_test(nodeid)

    calls = _validator_calls(record_session)
    assert len(calls) == 1
    assert calls[0].excluded_reason == "unserializable_input"
    assert len(record_session.captures[-1].entry_calls) == 1


def test_input_its_constructor_accepts_stays_includable(
    record_session: RecordSession,
) -> None:
    """The same call with an unchanged metric records as usual.

    Raises:
        AssertionError: If the capture is excluded.
    """
    from mixpanel_headless.types import Filter

    metric = Metric(["Login", "Signup"], filters=[Filter.equals("country", "US")])

    nodeid = "tests/unit/test_fake.py::test_unchanged_metric"
    record_session.begin_test(nodeid, None)
    _validate_inline_metric(metric)
    record_session.finish_test(nodeid)

    calls = _validator_calls(record_session)
    assert len(calls) == 1
    assert calls[0].excluded_reason is None
    assert calls[0].input_encoded is not None
    assert len(record_session.captures[-1].entry_calls) == 1


def test_tuple_that_rebuilds_as_a_list_is_unserializable(
    record_session: RecordSession,
) -> None:
    """An input whose tuple field comes back as a list is excluded.

    Vector JSON has no tuple type. ``Filter`` keeps its value as given,
    so the rebuilt filter holds a list, and the library treats the two
    differently: a ``"was between"`` filter refuses a tuple date range
    (``ES16_DATE_RANGE_EXPECTS_PAIR``) and accepts the list.

    Raises:
        AssertionError: If the capture stays includable.
    """
    from mixpanel_headless._internal.query import user_builders
    from mixpanel_headless.exceptions import ParamValidationError
    from mixpanel_headless.types import Filter

    value = Filter("d", "was between", ("2026-09-01", "2026-09-02"))  # type: ignore[arg-type]

    nodeid = "tests/unit/test_fake.py::test_tuple_date_range"
    record_session.begin_test(nodeid, None)
    with pytest.raises(ParamValidationError):
        user_builders.filter_to_selector(value)
    record_session.finish_test(nodeid)

    calls = record_session.captures[-1].entry_calls
    assert [c.entry.api for c in calls] == ["user_builders.filter_to_selector"]
    assert calls[0].excluded_reason == "unserializable_input"


def test_tuple_that_its_constructor_restores_stays_includable(
    record_session: RecordSession,
) -> None:
    """A tuple field that the constructor rebuilds from a list is kept.

    ``Formula`` stores its operands as a tuple although the annotation is
    not a tuple. Its constructor turns the decoded list back into a
    tuple, so the rebuilt formula equals the recorded one.

    Raises:
        AssertionError: If the capture is excluded.
    """
    from mixpanel_headless._internal import validation
    from mixpanel_headless.types import Formula

    formula = Formula("A / B", metrics=[Metric("A"), Metric("B")])
    assert isinstance(formula.metrics, tuple)

    nodeid = "tests/unit/test_fake.py::test_operand_formula"
    record_session.begin_test(nodeid, None)
    validation.validate_query_args(
        events=[],
        math="total",
        math_property=None,
        per_user=None,
        from_date=None,
        to_date=None,
        last=30,
        has_formula=False,
        rolling=None,
        cumulative=False,
        group_by=None,
        formulas=[formula],
    )
    record_session.finish_test(nodeid)

    calls = _validator_calls(record_session)
    assert len(calls) == 1
    assert calls[0].excluded_reason is None


# ---------------------------------------------------------------------------
# Coded-guard error_only entries (coding-pass design §5 item 2, RR-7 fixes)
# ---------------------------------------------------------------------------


def test_classmethod_entry_records_arguments_not_receiver(
    record_session: RecordSession,
) -> None:
    """A wrapped classmethod entry keeps input fidelity (RR-7 fix a).

    The first REAL argument must be encoded under its parameter name —
    never dropped as the receiver or emitted as ``self`` — and both
    class-access and instance-access binding must keep working after the
    ``classmethod(wrapper)`` re-installation.

    Raises:
        AssertionError: If input encoding or binding is wrong.
    """
    from mixpanel_headless.exceptions import ParamValidationError
    from mixpanel_headless.types import Filter

    nodeid = "tests/unit/test_fake.py::test_classmethod_fidelity"
    record_session.begin_test(nodeid, None)
    with pytest.raises(ParamValidationError):
        Filter.in_the_last("created", 0, "day")
    good = Filter.in_the_last("created", 7, "day")
    via_instance = good.in_the_last("ts", 3, "week")
    record_session.finish_test(nodeid)

    assert isinstance(good, Filter)
    assert isinstance(via_instance, Filter)
    capture = record_session.captures[-1]
    calls = [
        c for c in capture.entry_calls if c.entry.api == "types.Filter.in_the_last"
    ]
    assert len(calls) == 3
    failing = calls[0]
    assert isinstance(failing.error, ParamValidationError)
    assert failing.error.code == "FD1_QUANTITY_NOT_POSITIVE"
    assert failing.input_encoded is not None
    assert "self" not in failing.input_encoded
    assert "cls" not in failing.input_encoded
    assert failing.input_encoded["property"] == "created"
    assert failing.input_encoded["quantity"] == 0
    assert failing.input_encoded["date_unit"] == "day"
    # Instance-access binding still passes cls (not the instance) to the
    # classmethod, so the recorded input is the real arguments only.
    bound = calls[2]
    assert bound.input_encoded is not None
    assert bound.input_encoded["property"] == "ts"


def test_error_only_init_success_records_without_receiver(
    record_session: RecordSession,
) -> None:
    """An ``__init__`` guard entry never encodes the receiver (RR-7 fix b).

    Successful constructions must record only the bound non-self
    arguments — encoding the half-initialized frozen dataclass would
    raise ``AttributeError`` and fail the host test.

    Raises:
        AssertionError: If the receiver leaks into the encoded input.
    """
    from mixpanel_headless.types import TimeComparison

    nodeid = "tests/unit/test_fake.py::test_init_no_receiver"
    record_session.begin_test(nodeid, None)
    tc = TimeComparison("relative", unit="month")
    record_session.finish_test(nodeid)

    assert tc.unit == "month"
    capture = record_session.captures[-1]
    calls = [c for c in capture.entry_calls if c.entry.api == "types.TimeComparison"]
    assert len(calls) == 1
    call = calls[0]
    assert call.returned is True
    assert call.error is None
    assert call.input_encoded is not None
    assert "self" not in call.input_encoded
    assert call.input_encoded["type"] == "relative"
    assert call.input_encoded["unit"] == "month"


def test_error_only_init_guard_error_captured(
    record_session: RecordSession,
) -> None:
    """A coded constructor-guard raise is captured with class + code.

    Raises:
        AssertionError: If the captured error is missing or uncoded.
    """
    from mixpanel_headless.exceptions import ParamValidationError
    from mixpanel_headless.types import TimeComparison

    nodeid = "tests/unit/test_fake.py::test_init_guard_error"
    record_session.begin_test(nodeid, None)
    with pytest.raises(ParamValidationError):
        TimeComparison("bogus")  # type: ignore[arg-type]
    record_session.finish_test(nodeid)

    capture = record_session.captures[-1]
    calls = [c for c in capture.entry_calls if c.entry.api == "types.TimeComparison"]
    assert len(calls) == 1
    error = calls[0].error
    assert isinstance(error, ParamValidationError)
    assert error.code == "TC0_INVALID_TYPE"


def _annotation_handler(request: httpx.Request) -> httpx.Response:
    """Serve one fixed annotation regardless of the request host.

    Args:
        request: The incoming request (ignored).

    Returns:
        A 200 JSON response holding one annotation.
    """
    del request
    return httpx.Response(
        200,
        json={
            "status": "ok",
            "results": [
                {
                    "id": 1,
                    "project_id": 12345,
                    "date": "2026-03-31",
                    "description": "hi",
                    "tags": [],
                }
            ],
        },
    )


@pytest.mark.parametrize("env_name", ["MP_API_BASE_URL", "MP_APP_BASE_URL"])
def test_env_base_url_override_marks_entry_call_capture(
    record_session: RecordSession,
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
) -> None:
    """An entry call made under a base-URL override marks the capture.

    Both ``MP_API_BASE_URL`` and ``MP_APP_BASE_URL`` re-home the recorded
    request URL, so a capture taken while either is non-empty must carry
    ``env_base_url_override`` for the emit-side classifier to exclude.

    Args:
        record_session: The activated record session.
        monkeypatch: pytest env patcher.
        env_name: The override variable under test.

    Raises:
        AssertionError: If the capture is not marked.
    """
    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    monkeypatch.delenv("MP_API_BASE_URL", raising=False)
    monkeypatch.delenv("MP_APP_BASE_URL", raising=False)
    nodeid = f"tests/unit/test_fake.py::test_override_{env_name}"
    record_session.begin_test(nodeid, None)
    # Set INSIDE the test body, mirroring ``monkeypatch.setenv`` in the
    # override tests: a setup-time check alone would miss it.
    monkeypatch.setenv(env_name, "http://127.0.0.1:8080")
    client = MixpanelAPIClient(
        session=_make_session(), _transport=httpx.MockTransport(_annotation_handler)
    )
    client.list_annotations()
    record_session.finish_test(nodeid)

    capture = record_session.captures[-1]
    assert capture.nodeid == nodeid
    assert capture.env_base_url_override is True
    assert len(capture.interactions) == 1
    assert capture.interactions[0].request.scheme_host == "http://127.0.0.1:8080"


def test_env_base_url_override_marks_raw_transport_capture(
    record_session: RecordSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A raw transport interaction under the override marks the capture too.

    The mark is taken at transport time as well as at entry-call time, so
    traffic that never crosses a registry seam still classifies as
    ``env_base_url_override`` rather than ``raw_transport_no_entrypoint``.

    Args:
        record_session: The activated record session.
        monkeypatch: pytest env patcher.

    Raises:
        AssertionError: If the capture is not marked.
    """
    monkeypatch.delenv("MP_APP_BASE_URL", raising=False)
    nodeid = "tests/unit/test_fake.py::test_override_raw"
    record_session.begin_test(nodeid, None)
    monkeypatch.setenv("MP_API_BASE_URL", "http://127.0.0.1:8080")
    with httpx.Client(transport=httpx.MockTransport(_annotation_handler)) as raw:
        raw.get("http://127.0.0.1:8080/api/app/projects/12345/annotations/")
    record_session.finish_test(nodeid)

    capture = record_session.captures[-1]
    assert capture.env_base_url_override is True
    assert capture.entry_calls == []
    assert len(capture.interactions) == 1


@pytest.mark.parametrize("env_name", ["MP_API_BASE_URL", "MP_APP_BASE_URL"])
@pytest.mark.parametrize("value", ["", "/", "//", "///"])
def test_env_base_url_override_unset_leaves_capture_unmarked(
    record_session: RecordSession,
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    value: str,
) -> None:
    """A degenerate override value leaves the capture unmarked.

    The library reads each variable with ``rstrip("/")`` and treats the
    empty result as unset, so an empty or slash-only value leaves requests
    on the live regional hosts. The recorder must apply the same rule, or
    it would exclude a replayable capture (PR #237 review).

    Args:
        record_session: The activated record session.
        monkeypatch: pytest env patcher.
        env_name: The override variable under test.
        value: The degenerate value the library treats as unset.

    Raises:
        AssertionError: If the capture is marked.
    """
    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    monkeypatch.delenv("MP_API_BASE_URL", raising=False)
    monkeypatch.delenv("MP_APP_BASE_URL", raising=False)
    monkeypatch.setenv(env_name, value)
    nodeid = "tests/unit/test_fake.py::test_no_override"
    record_session.begin_test(nodeid, None)
    client = MixpanelAPIClient(
        session=_make_session(), _transport=httpx.MockTransport(_annotation_handler)
    )
    client.list_annotations()
    record_session.finish_test(nodeid)

    capture = record_session.captures[-1]
    assert capture.env_base_url_override is False
    assert capture.interactions[0].request.scheme_host == "https://mixpanel.com"


def test_env_custom_header_marks_entry_call_capture(
    record_session: RecordSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry call made under the custom header pair marks the capture.

    Args:
        record_session: The activated record session.
        monkeypatch: pytest env patcher.
    """
    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    monkeypatch.delenv("MP_CUSTOM_HEADER_NAME", raising=False)
    monkeypatch.delenv("MP_CUSTOM_HEADER_VALUE", raising=False)
    nodeid = "tests/unit/test_fake.py::test_custom_header"
    record_session.begin_test(nodeid, None)
    # Set INSIDE the test body, as the custom header tests do.
    monkeypatch.setenv("MP_CUSTOM_HEADER_NAME", "X-Internal-Key")
    monkeypatch.setenv("MP_CUSTOM_HEADER_VALUE", "internal-1")
    client = MixpanelAPIClient(
        session=_make_session(), _transport=httpx.MockTransport(_annotation_handler)
    )
    client.list_annotations()
    record_session.finish_test(nodeid)

    capture = record_session.captures[-1]
    assert capture.env_custom_header is True
    assert capture.env_base_url_override is False


def test_env_custom_header_marks_raw_transport_capture(
    record_session: RecordSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A raw transport interaction under the custom header pair marks it too.

    Args:
        record_session: The activated record session.
        monkeypatch: pytest env patcher.
    """
    nodeid = "tests/unit/test_fake.py::test_custom_header_raw"
    record_session.begin_test(nodeid, None)
    monkeypatch.setenv("MP_CUSTOM_HEADER_NAME", "X-Internal-Key")
    monkeypatch.setenv("MP_CUSTOM_HEADER_VALUE", "internal-1")
    with httpx.Client(transport=httpx.MockTransport(_annotation_handler)) as raw:
        raw.get("https://mixpanel.com/api/app/projects/12345/annotations/")
    record_session.finish_test(nodeid)

    capture = record_session.captures[-1]
    assert capture.env_custom_header is True
    assert capture.entry_calls == []


@pytest.mark.parametrize(
    ("name", "value"),
    [("X-Internal-Key", None), (None, "internal-1"), ("", "internal-1"), ("X", "")],
    ids=["name-only", "value-only", "empty-name", "empty-value"],
)
def test_env_custom_header_incomplete_pair_leaves_capture_unmarked(
    record_session: RecordSession,
    monkeypatch: pytest.MonkeyPatch,
    name: str | None,
    value: str | None,
) -> None:
    """A pair that the library ignores leaves the capture unmarked.

    The library adds the header only when both variables are non-empty, so
    the recorder applies the same rule.

    Args:
        record_session: The activated record session.
        monkeypatch: pytest env patcher.
        name: ``MP_CUSTOM_HEADER_NAME``, or None for unset.
        value: ``MP_CUSTOM_HEADER_VALUE``, or None for unset.
    """
    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    for env_name, env_value in (
        ("MP_CUSTOM_HEADER_NAME", name),
        ("MP_CUSTOM_HEADER_VALUE", value),
    ):
        if env_value is None:
            monkeypatch.delenv(env_name, raising=False)
        else:
            monkeypatch.setenv(env_name, env_value)
    nodeid = "tests/unit/test_fake.py::test_no_custom_header"
    record_session.begin_test(nodeid, None)
    client = MixpanelAPIClient(
        session=_make_session(), _transport=httpx.MockTransport(_annotation_handler)
    )
    client.list_annotations()
    record_session.finish_test(nodeid)

    assert record_session.captures[-1].env_custom_header is False


def test_client_subclass_excludes_the_entry_call(
    record_session: RecordSession,
) -> None:
    """A call on a test subclass of the client is excluded; a plain client is not.

    Args:
        record_session: The activated record session.
    """
    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    class _SubclassedClient(MixpanelAPIClient):
        """Test subclass that the runner cannot rebuild."""

    nodeid = "tests/unit/test_fake.py::test_subclassed_client"
    record_session.begin_test(nodeid, None)
    for client_class in (_SubclassedClient, MixpanelAPIClient):
        client = client_class(
            session=_make_session(),
            _transport=httpx.MockTransport(_annotation_handler),
        )
        client.list_annotations()
    record_session.finish_test(nodeid)

    subclass_call, plain_call = record_session.captures[-1].entry_calls
    assert subclass_call.excluded_reason == "unserializable_input"
    assert plain_call.excluded_reason is None


def test_spec_mock_client_is_not_a_requesting_client() -> None:
    """A ``MagicMock(spec=MixpanelAPIClient)`` passes ``isinstance`` but is no client.

    The builder tests wrap such a mock in a real ``Workspace``. It must not
    count as a client subclass or as a client with an injected resolver.
    """
    from conformance.record.plugin import (
        _client_subclassed,
        _requesting_client,
        _token_resolver_injected,
    )
    from mixpanel_headless._internal.api_client import MixpanelAPIClient
    from mixpanel_headless.workspace import Workspace

    mock_client = umock.MagicMock(spec=MixpanelAPIClient)
    workspace = object.__new__(Workspace)
    workspace._api_client = mock_client

    assert isinstance(mock_client, MixpanelAPIClient)
    for instance, arguments in (
        (mock_client, {}),
        (workspace, {}),
        (None, {"c": mock_client}),
    ):
        assert _requesting_client(instance, arguments) is None
        assert _client_subclassed(instance, arguments) is False
        assert _token_resolver_injected(instance, arguments) is False


class _OpenModel(BaseModel):
    """A model that keeps undeclared keys, like ``SavedMetric``."""

    model_config = ConfigDict(extra="allow")

    name: str


def test_rebuilt_alike_counts_undeclared_model_keys() -> None:
    """A model that holds undeclared keys does not match its rebuild.

    The encoder does not write undeclared keys, and some library code
    reads them (``goal_to_wire`` writes a ``MetricGoal``'s extra keys
    into the request), so such an input cannot replay faithfully.

    Raises:
        AssertionError: If the comparison ignores undeclared keys or a
            declared difference.
    """
    from conformance.record.plugin import _rebuilt_alike

    recorded = _OpenModel.model_validate({"name": "a", "is_superadmin": True})
    assert not _rebuilt_alike([_OpenModel(name="a")], [recorded])
    assert _rebuilt_alike([_OpenModel(name="a")], [_OpenModel(name="a")])
    assert not _rebuilt_alike(_OpenModel(name="b"), _OpenModel(name="a"))


def test_rebuilt_alike_sequences() -> None:
    """A tuple matches a list in an argument but not inside a dataclass.

    Raises:
        AssertionError: If either rule fails.
    """
    from conformance.record.plugin import _rebuilt_alike
    from mixpanel_headless.types import Filter, Formula

    assert _rebuilt_alike(["a", "b"], ("a", "b"))
    as_list = Filter("d", "was between", ["2026-09-01", "2026-09-02"])
    as_tuple = Filter("d", "was between", ("2026-09-01", "2026-09-02"))  # type: ignore[arg-type]
    assert not _rebuilt_alike([as_list], [as_tuple])
    operands = [Metric("A"), Metric("B")]
    assert _rebuilt_alike(
        Formula("A / B", metrics=operands), Formula("A / B", metrics=tuple(operands))
    )


def _classified_property_handler(request: httpx.Request) -> httpx.Response:
    """Serve one classified property so the discovery call warns.

    Args:
        request: The incoming request (ignored).

    Returns:
        A 200 JSON response holding one property marked sensitive.
    """
    del request
    return httpx.Response(
        200,
        json={"email": {"count": 0, "type": "string", "sensitive": True}},
    )


def test_seam_wrapper_keeps_warning_provenance(
    record_session: RecordSession,
) -> None:
    """A warning from a wrapped seam still names the caller, not the plugin.

    ``DiscoveryService.list_properties`` warns with a fixed ``stacklevel``
    counted for the chain ``caller -> Workspace.properties ->
    list_properties``. The record plugin wraps ``Workspace.properties``, so
    an unadjusted wrapper adds a frame and the warning names
    ``conformance/record/plugin.py``. The recorder must not change what the
    library reports.

    Args:
        record_session: The activated record session.

    Raises:
        AssertionError: If the warning does not name this test file.
    """
    import warnings

    from mixpanel_headless._internal.api_client import MixpanelAPIClient
    from mixpanel_headless.workspace import Workspace

    nodeid = "tests/unit/test_fake.py::test_warning_provenance"
    record_session.begin_test(nodeid, None)
    client = MixpanelAPIClient(
        session=_make_session(),
        _transport=httpx.MockTransport(_classified_property_handler),
    )
    workspace = Workspace(session=_make_session(), _api_client=client)
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        workspace.properties("Purchase")  # the caller's line
    record_session.finish_test(nodeid)

    assert [w.filename for w in captured] == [__file__]


def _warn_at_stacklevel(stacklevel: int) -> None:
    """Raise one warning from this helper at the given stacklevel.

    Args:
        stacklevel: Frames to count, as ``warnings.warn`` means them.
    """
    import warnings

    warnings.warn("probe", UserWarning, stacklevel=stacklevel)


@pytest.mark.parametrize("stacklevel", [-1, 0, 1])
def test_warning_shim_blames_the_warn_line_for_a_low_stacklevel(
    record_session: RecordSession, stacklevel: int
) -> None:
    """Every level below 2 blames the line that called ``warnings.warn``.

    This pins the frame arithmetic for the case the shim must not touch:
    the shim adds one frame of its own, so an uncorrected chain has to
    come out exactly as it would without the shim. ``warnings.warn``
    treats 0 and any negative value as 1, so all three blame the helper.

    Args:
        record_session: The activated record session, which installs the
            shim on ``warnings.warn``.
        stacklevel: The level the helper passes.

    Raises:
        AssertionError: If the warning names the wrong file or line.
    """
    import warnings

    del record_session
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        _warn_at_stacklevel(stacklevel)

    assert len(captured) == 1
    assert captured[0].filename == __file__
    assert "warnings.warn(" in _test_source_line(captured[0].lineno)


def test_warning_shim_blames_the_caller_at_stacklevel_two(
    record_session: RecordSession,
) -> None:
    """``stacklevel=2`` still blames this test, not the helper.

    Args:
        record_session: The activated record session, which installs the
            shim on ``warnings.warn``.

    Raises:
        AssertionError: If the warning names the wrong file or line.
    """
    import warnings

    del record_session
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        _warn_at_stacklevel(2)

    assert len(captured) == 1
    assert captured[0].filename == __file__
    assert "_warn_at_stacklevel(2)" in _test_source_line(captured[0].lineno)


def _prefix_provenance(helper_name: str, *, use_shim: bool) -> tuple[str, int]:
    """Capture where one prefix helper's warning points.

    Args:
        helper_name: The helper in ``_warn_helper`` to call.
        use_shim: True to run under the recorder's provenance shim, False
            to run under the unpatched ``warnings.warn``.

    Returns:
        The file and line the warning names.
    """
    import warnings

    from conformance.record.plugin import _ORIGINAL_WARN, _warn_past_seam_wrappers
    from conformance.tests import _warn_helper

    helper = getattr(_warn_helper, helper_name)
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        saved = warnings.warn
        warnings.warn = _warn_past_seam_wrappers if use_shim else _ORIGINAL_WARN
        try:
            helper()
        finally:
            warnings.warn = saved
    assert len(captured) == 1
    return captured[0].filename, captured[0].lineno


@pytest.mark.skipif(
    sys.version_info < (3, 12),
    reason="warnings.warn gained skip_file_prefixes in Python 3.12",
)
@pytest.mark.parametrize(
    "helper_name",
    ["warn_with_empty_prefixes", "warn_with_nonmatching_prefix"],
)
def test_warning_shim_matches_native_when_prefixes_skip_nothing(
    helper_name: str,
) -> None:
    """Prefixes that pass over no frame give the provenance of plain warn.

    When the prefixes match nothing, the frame count alone decides, and
    the shim's correction holds. The comparison is against the unpatched
    ``warnings.warn`` on the same call chain, so it does not depend on
    how the helper nests its frames.

    Args:
        helper_name: The helper to call.

    Raises:
        AssertionError: If the shim moves the provenance.
    """
    assert _prefix_provenance(helper_name, use_shim=True) == _prefix_provenance(
        helper_name, use_shim=False
    )


@pytest.mark.skipif(
    sys.version_info < (3, 12),
    reason="warnings.warn gained skip_file_prefixes in Python 3.12",
)
def test_warning_shim_overshoots_a_prefix_that_skips_a_frame() -> None:
    """A prefix that does pass over a frame lands one frame too far up.

    This records a known limit, not a wanted behavior. CPython composes
    ``stacklevel`` and the prefix search in a way the shim's frame count
    cannot mirror. No code in this repository, and no installed
    dependency, passes ``skip_file_prefixes``, so a record run never
    reaches this case.

    A failure here is good news: it means the composition is understood
    well enough to correct, and the note in
    ``conformance.record.plugin._warn_past_seam_wrappers`` should go.

    Raises:
        AssertionError: If the provenance stops matching the recorded
            limit.
    """
    shim = _prefix_provenance("warn_with_matching_prefix", use_shim=True)
    native = _prefix_provenance("warn_with_matching_prefix", use_shim=False)
    assert shim != native


def _test_source_line(lineno: int) -> str:
    """Read one line of this test file.

    Args:
        lineno: The 1-based line number to read.

    Returns:
        The text of that line.
    """
    return Path(__file__).read_text(encoding="utf-8").splitlines()[lineno - 1]


def test_capture_excluded_when_a_test_shadows_the_monotonic_clock(
    record_session: RecordSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A test-owned ``time.monotonic`` makes the capture unreplayable.

    The record clock freezes ``time.monotonic`` for the whole run. A test
    that replaces it drives library timing the runner cannot reproduce:
    the test moves the clock from inside its own transport handler, which
    never runs at replay, so the library makes a different number of
    requests.

    Args:
        record_session: The activated record session.
        monkeypatch: pytest env patcher, which restores the clock.

    Raises:
        AssertionError: If the capture is not excluded.
    """
    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    nodeid = "tests/unit/test_fake.py::test_shadowed_clock"
    record_session.begin_test(nodeid, None)
    monkeypatch.setattr("time.monotonic", lambda: 1000.0)
    client = MixpanelAPIClient(
        session=_make_session(), _transport=httpx.MockTransport(_annotation_handler)
    )
    client.list_annotations()
    record_session.finish_test(nodeid)

    capture = record_session.captures[-1]
    assert capture.entry_calls
    assert capture.entry_calls[0].excluded_reason == "test_local_clock"


def test_capture_excluded_when_a_test_patches_a_wrapped_seam(
    record_session: RecordSession,
) -> None:
    """A mock standing in for a seam makes the capture unreplayable.

    The replacement suppresses traffic the real method would send, so a
    replay of the recorded interactions runs past the end of the
    sequence.

    Args:
        record_session: The activated record session.

    Raises:
        AssertionError: If the capture is not excluded.
    """
    from mixpanel_headless._internal.api_client import MixpanelAPIClient

    nodeid = "tests/unit/test_fake.py::test_patched_seam"
    record_session.begin_test(nodeid, None)
    client = MixpanelAPIClient(
        session=_make_session(), _transport=httpx.MockTransport(_annotation_handler)
    )
    with umock.patch.object(
        MixpanelAPIClient, "get_metric", side_effect=RuntimeError("boom")
    ):
        client.list_annotations()
    record_session.finish_test(nodeid)

    capture = record_session.captures[-1]
    assert capture.entry_calls
    assert capture.entry_calls[0].excluded_reason == "patched_library_seam"
