"""Record-mode pytest plugin (design D1) — transport hook + entry-point wrap.

Load with ``-p conformance.record.plugin`` and activate with
``--mp-record-vectors=<dir>`` (or ``CONFORMANCE_RECORD_DIR``); OFF by default
so the normal suite is unaffected (design D1.3). Because the repo installs
only ``src/`` into the venv, record invocations must put the repo root on
``sys.path`` — use ``uv run python -m pytest`` (the ``just
conformance-record`` recipe does).

Responsibilities (design section in parentheses):

- Freeze clock/UUID and install the VIRTUAL sleep for the whole run (D1.4)
  via :class:`conformance.record.clock.RecordClock`.
- Wrap every registry entry point once per session; record
  ``(args, kwargs) -> return | raise`` for the OUTERMOST call only
  (re-entrancy guard, D1.2) and mark the entry/exit span so transport
  interactions attribute to the on-stack wire call (span stack, D1.2).
- Patch ``httpx.MockTransport.handle_request``/``handle_async_request`` at
  the class level to record every interaction; stream bodies are captured
  by a TEE, never a read-ahead (D1.1).
- Verify every observed ``authorization`` header against the bound
  session's credentials — a mismatch is an attribution bug or credential
  leakage and fails the run (D5.2 session-relative abort rule).
- Key captures by pytest nodeid; per-capture classification happens in
  ``conformance/record/emit.py`` at session finish (D1.3/D10).
- Keep the provenance of a library warning. A wrapped seam adds a frame,
  which would shift the frame that ``stacklevel`` blames, so
  :func:`_warn_past_seam_wrappers` replaces ``warnings.warn`` for the
  session and skips those frames. The recorder must not change what the
  library reports.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import functools
import inspect
import os
import sys
import threading
import time
import unittest.mock as umock
import warnings
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import CodeType, FrameType
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import BaseModel

from conformance.record.capture import (
    EntryCallCapture,
    RecordedInteraction,
    RecordedRequest,
    RecordedResponse,
    RecordingAbortError,
    TestCapture,
    snapshot_request,
)
from conformance.record.clock import RecordClock
from conformance.record.codecs import (
    UnencodableValueError,
    UnrebuildableValueError,
    decode_input_kwargs,
    encode_expect_value,
    encode_input_kwargs,
    encode_output,
)
from conformance.record.registry import (
    KIND_BUILDER,
    KIND_VALIDATOR,
    REGISTRY,
    RegistryEntry,
    resolve_owner,
)

if TYPE_CHECKING:
    from mixpanel_headless._internal.auth.session import Session

LAYER3_DEFERRED_NODEIDS: frozenset[str] = frozenset(
    {
        # unittest.mock.patch of the module constant MAX_PAGES — a vector
        # cannot express "patch MAX_PAGES first" (design D2 exclusion 2).
        "tests/unit/test_pagination.py::TestPaginateAllRobustness"
        "::test_infinite_loop_same_cursor",
    }
)
"""Static layer3_deferred nodeids (design D10); PR-5 extends this during the
full-extraction triage (duration-assert families, OAuth interactive login)."""


@dataclass(frozen=True)
class RecordOptions:
    """Record-run configuration resolved from flags/env (design D1.3/D3).

    Attributes:
        out_dir: Vector output directory (``--mp-record-vectors``).
        extraction_date: Externally-injected manifest date stamp
            (``--mp-record-date``; NEVER the wall clock, design D3).
        source_commit: Externally-injected manifest commit stamp
            (``--mp-record-commit``; NEVER ``git rev-parse``, design D3).
    """

    out_dir: Path
    extraction_date: str
    source_commit: str


_SEAM_WRAPPER_CODE: set[CodeType] = set()
"""Code objects of the seam wrappers, for the warning-provenance shim.

Every wrapper that :meth:`RecordSession._build_wrapper` returns shares one
code object, so this set holds one entry however many seams are wrapped.
"""

_ORIGINAL_WARN = warnings.warn
"""The unpatched ``warnings.warn``, captured at import time."""


def _register_seam_wrapper(wrapper: Callable[..., Any]) -> None:
    """Record a seam wrapper's code object for the provenance shim.

    ``functools.wraps`` hides ``__code__`` from the static type, so the
    lookup goes through ``getattr`` and the result is checked.

    Args:
        wrapper: The replacement callable installed on a seam.
    """
    code = getattr(wrapper, "__code__", None)
    if isinstance(code, CodeType):
        _SEAM_WRAPPER_CODE.add(code)


def _warn_past_seam_wrappers(
    message: Warning | str,
    category: type[Warning] | None = None,
    stacklevel: int = 1,
    source: Any = None,
    **kwargs: Any,
) -> None:
    """Raise a warning as if no seam wrapper sat in the call chain.

    A library warning picks the frame to blame by counting ``stacklevel``
    frames, and the count assumes the unwrapped call chain. A wrapped seam
    adds one frame per wrapper, so an unadjusted count blames
    ``conformance/record/plugin.py`` and the recorder changes what the
    library reports. This shim counts the wrapper frames inside the span
    that ``stacklevel`` covers and skips past them.

    Installed on ``warnings.warn`` for the life of the record session, so
    the correction applies at warn time. A correction at display time would
    not work: a caller that uses ``warnings.catch_warnings(record=True)``
    replaces the display hook and reads the provenance that warn recorded.

    The shim reads only its arguments and the live stack of its own thread,
    so parallel seam calls do not interfere.

    Known limit: a caller that passes ``skip_file_prefixes`` (Python 3.12
    and later) and whose prefixes match at least one frame gets a warning
    one frame too far up. CPython composes ``stacklevel`` and the prefix
    search in a way that the frame count here cannot mirror. Empty
    prefixes and prefixes that match nothing are correct. No code in this
    repository, and no installed dependency, passes the argument, so the
    record run does not reach this case.

    Args:
        message: The warning message or a warning instance.
        category: The warning class; ``None`` means ``UserWarning``, as in
            ``warnings.warn``. Ignored when ``message`` is an instance.
        stacklevel: Frames to count, as the caller means them without any
            wrapper in the chain. Zero and negative values count as 1,
            which is what ``warnings.warn`` does with them.
        source: The destroyed object, for ``ResourceWarning``.
        **kwargs: Later keyword-only arguments of ``warnings.warn``, such
            as ``skip_file_prefixes`` on Python 3.12 and later.
    """
    # warnings.warn blames the caller of warn for any value below 1, so
    # clamp before the arithmetic. Adding to a raw 0 or -1 would blame the
    # line below instead, even with no wrapper in the chain.
    level = max(stacklevel, 1)
    extra = 0
    frame: FrameType | None = sys._getframe(1)
    steps = level - 1
    while steps > 0 and frame is not None:
        frame = frame.f_back
        while frame is not None and frame.f_code in _SEAM_WRAPPER_CODE:
            extra += 1
            frame = frame.f_back
        steps -= 1
    # +1 for this shim's own frame, which the real warn also counts.
    _ORIGINAL_WARN(
        message,
        category if category is not None else UserWarning,
        level + extra + 1,
        source,
        **kwargs,
    )


class _ThreadState(threading.local):
    """Per-thread span stack + re-entrancy depth (design D1.2).

    Attributes:
        span_stack: Entry calls currently on-stack, innermost last.
        depth: Wrapper nesting depth; capture is suppressed when > 0
            (outermost-wins re-entrancy guard).
    """

    def __init__(self) -> None:
        """Initialize empty per-thread state."""
        self.span_stack: list[EntryCallCapture] = []
        self.depth: int = 0


class _TeeSyncStream(httpx.SyncByteStream):
    """Sync stream TEE: records chunks AS THE CONSUMER YIELDS them (D1.1).

    Reading ahead would raise ``httpx.StreamConsumed`` in the test and
    destroy the chunk boundaries ``body_stream`` exists to preserve.
    """

    def __init__(self, inner: httpx.SyncByteStream, sink: list[bytes]) -> None:
        """Wrap ``inner`` so every yielded chunk is appended to ``sink``.

        Args:
            inner: The handler-provided one-shot byte stream.
            sink: Capture list receiving chunk copies in yield order.
        """
        self._inner = inner
        self._sink = sink

    def __iter__(self) -> Iterator[bytes]:
        """Yield chunks from the inner stream, recording each verbatim.

        Returns:
            Iterator over the inner stream's chunks, unchanged.
        """
        for chunk in self._inner:
            self._sink.append(chunk)
            yield chunk

    def close(self) -> None:
        """Close the inner stream (test behavior unchanged)."""
        self._inner.close()


class _TeeAsyncStream(httpx.AsyncByteStream):
    """Async stream TEE — mirror of :class:`_TeeSyncStream` (design D1.1)."""

    def __init__(self, inner: httpx.AsyncByteStream, sink: list[bytes]) -> None:
        """Wrap ``inner`` so every yielded chunk is appended to ``sink``.

        Args:
            inner: The handler-provided one-shot async byte stream.
            sink: Capture list receiving chunk copies in yield order.
        """
        self._inner = inner
        self._sink = sink

    async def __aiter__(self) -> Any:
        """Yield chunks from the inner stream, recording each verbatim.

        Yields:
            The inner stream's chunks, unchanged.
        """
        async for chunk in self._inner:
            self._sink.append(chunk)
            yield chunk

    async def aclose(self) -> None:
        """Close the inner stream (test behavior unchanged)."""
        await self._inner.aclose()


def _fill_response(
    recorded: RecordedResponse, response: httpx.Response, *, is_async: bool
) -> None:
    """Record a handler response, installing a stream TEE when needed.

    In-memory bodies (``content=``/``json=`` responses expose ``_content``)
    are captured directly — safe per design D1.1. Stream-backed bodies get
    the TEE so chunk boundaries are recorded verbatim as the consumer reads.

    Args:
        recorded: The capture slot to fill.
        response: The handler-returned response.
        is_async: True when serving ``handle_async_request``.
    """
    recorded.status = response.status_code
    headers = {k.lower(): v for k, v in response.headers.items()}
    headers.pop("content-length", None)
    recorded.headers = headers
    content = getattr(response, "_content", None)
    if isinstance(content, bytes):
        recorded.body_bytes = content
        return
    chunks: list[bytes] = []
    recorded.stream_chunks = chunks
    if is_async:
        response.stream = _TeeAsyncStream(
            response.stream,  # type: ignore[arg-type]
            chunks,
        )
    else:
        response.stream = _TeeSyncStream(
            response.stream,  # type: ignore[arg-type]
            chunks,
        )


class _CallbackProxy:
    """Recording pass-through for callback-valued arguments (design D4.4).

    The recorder substitutes one of these for every callback-eligible
    argument before delegating, so the callback's OBSERVED CALLS become
    vector data (``expect.callback_calls``) while the test's own callable
    still runs unchanged — the retry-state-reset contract (batch counts
    restarting across a 429 retry) lives entirely in the call log.

    Example:
        ```python
        log: list[list[Any]] = []
        proxy = _CallbackProxy(call, "on_batch", original, log)
        proxy([{"event": "Login"}])  # delegates AND records
        ```
    """

    def __init__(
        self,
        call: EntryCallCapture,
        name: str,
        inner: Callable[..., Any],
        log: list[list[Any]],
    ) -> None:
        """Bind the proxy to its capture slot and delegate.

        Args:
            call: The owning entry-call capture (for exclusion marking).
            name: The kwarg name this proxy stands in for.
            inner: The test-provided callable to delegate to.
            log: The capture's per-name call log to append into.
        """
        self._call = call
        self._name = name
        self._inner = inner
        self._log = log

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """Record one invocation's positional args, then delegate.

        Keyword-argument invocations are unrepresentable in the schema
        (``callback_calls`` records positional lists only) and mark the
        capture ``unserializable_input`` — delegation still happens so the
        test behaves identically.

        Args:
            *args: Positional arguments the library passed.
            **kwargs: Keyword arguments the library passed (schema gap).

        Returns:
            Whatever the inner callable returns.
        """
        if self._call.excluded_reason is None:
            if kwargs:
                self._call.excluded_reason = "unserializable_input"
            else:
                try:
                    self._log.append([encode_expect_value(arg) for arg in args])
                except UnencodableValueError:
                    self._call.excluded_reason = "unserializable_input"
        return self._inner(*args, **kwargs)


def _rebuilt_alike(rebuilt: object, original: object) -> bool:
    """Return whether a rebuilt argument value matches the recorded value.

    Dataclass and model instances compare field by field
    (:func:`_same_rich_value`). Plain containers compare item by item, so
    a tuple argument that comes back as a list still matches: the vector
    schema has no tuple type, and the library accepts any sequence there.
    Other plain values are JSON, a callback stub, or a tagged scalar that
    round-trips exactly.

    Args:
        rebuilt: The value that decode produced.
        original: The value that the test passed.

    Returns:
        True when the rebuilt value matches the recorded one.
    """
    if _is_rich(original):
        return _same_rich_value(rebuilt, original)
    if isinstance(original, Mapping) and isinstance(rebuilt, Mapping):
        return original.keys() == rebuilt.keys() and all(
            _rebuilt_alike(rebuilt[key], value) for key, value in original.items()
        )
    if isinstance(original, list | tuple) and isinstance(rebuilt, list | tuple):
        return len(original) == len(rebuilt) and all(
            _rebuilt_alike(item, source)
            for item, source in zip(rebuilt, original, strict=True)
        )
    return True


def _is_rich(value: object) -> bool:
    """Return whether a value is a dataclass or model instance.

    Args:
        value: Any value.

    Returns:
        True for a model instance or a dataclass instance (not a class).
    """
    return isinstance(value, BaseModel) or (
        dataclasses.is_dataclass(value) and not isinstance(value, type)
    )


def _same_rich_value(rebuilt: object, original: object) -> bool:
    """Compare two values inside a dataclass or model, field by field.

    This follows the objects' own ``==``. A model's undeclared keys count
    too: the encoder does not write them, and some library code reads them
    (``goal_to_wire`` writes a ``MetricGoal``'s extra keys into the
    request), so a model that holds any never matches its rebuild. Inside
    an object a tuple and a list differ, because a class such as
    ``Filter`` keeps its value as given and the library can treat the two
    differently.

    Args:
        rebuilt: The value that decode produced.
        original: The value that the test passed.

    Returns:
        True when the values match.
    """
    if _is_rich(original):
        if type(rebuilt) is not type(original):
            return False
        if isinstance(original, BaseModel):
            if original.model_extra != getattr(rebuilt, "model_extra", None):
                return False
            names: list[str] = list(type(original).model_fields)
        else:
            names = [f.name for f in dataclasses.fields(original)]  # type: ignore[arg-type]
        return all(
            _same_rich_value(getattr(rebuilt, name), getattr(original, name))
            for name in names
        )
    if isinstance(original, Mapping) and isinstance(rebuilt, Mapping):
        return original.keys() == rebuilt.keys() and all(
            _same_rich_value(rebuilt[key], value) for key, value in original.items()
        )
    if isinstance(original, list | tuple):
        return (
            type(rebuilt) is type(original)
            and len(original) == len(rebuilt)
            and all(
                _same_rich_value(item, source)
                for item, source in zip(rebuilt, original, strict=True)
            )
        )
    return bool(rebuilt == original)


def _callback_eligible(value: Any) -> bool:
    """Return whether an argument value records as a ``$type: callback``.

    Mirrors the tagging rule in
    :func:`conformance.record.codecs.encode_input_kwargs`: callables that
    are not classes. ``unittest.mock`` objects are NOT eligible even when
    callable — a spec'd MagicMock stands in for a VALUE (it passes the
    library's ``isinstance`` checks via ``__class__``), and wrapping it in
    a proxy changes test behavior; the codec table already excludes
    mock-dependent captures as ``unserializable_input``.

    Args:
        value: Candidate argument value.

    Returns:
        True when the value is a non-class, non-mock callable.
    """
    return (
        callable(value)
        and not isinstance(value, type)
        and not isinstance(value, umock.NonCallableMock)
    )


def _substitute_callback_proxies(
    call: EntryCallCapture,
    signature: inspect.Signature,
    bound: inspect.BoundArguments,
    arguments: dict[str, Any],
    is_method: bool,
) -> bool:
    """Swap callback-eligible arguments for recording proxies (design D4.4).

    Mutates ``bound.arguments`` in place so the delegated call receives the
    proxies; ``arguments`` (the encode-side view) keeps the ORIGINAL
    callables — :func:`conformance.record.codecs.encode_input_kwargs` tags
    any callable as ``$type: callback`` either way.

    Args:
        call: The entry-call capture receiving the per-name call logs.
        signature: The wrapped callable's signature.
        bound: The bound arguments about to be delegated.
        arguments: The flattened non-self argument view (VAR_KEYWORD
            members appear under their own names).
        is_method: True when the first parameter is the receiver.

    Returns:
        True when at least one proxy was substituted.
    """
    parameters = list(signature.parameters.values())
    receiver_name = parameters[0].name if (is_method and parameters) else None
    substituted = False
    for name, value in arguments.items():
        if name == "self" or not _callback_eligible(value):
            continue
        log: list[list[Any]] = []
        proxy = _CallbackProxy(call, name, value, log)
        call.callback_calls[name] = log
        if name in bound.arguments and name != receiver_name:
            bound.arguments[name] = proxy
            substituted = True
            continue
        for pname, pvalue in bound.arguments.items():
            param = signature.parameters[pname]
            if (
                param.kind is inspect.Parameter.VAR_KEYWORD
                and isinstance(pvalue, dict)
                and name in pvalue
            ):
                pvalue[name] = proxy
                substituted = True
                break
    return substituted


def _me_service_stubbed(instance: Any) -> bool:
    """Detect a test-injected ``_me_service`` stand-in on a Workspace.

    Args:
        instance: The receiver of the wrapped call (any type).

    Returns:
        True when the instance carries a non-None ``_me_service`` that is
        NOT the library's real ``MeService`` — canned /me state a vector
        cannot rebuild (PR-6 replay finding).
    """
    me_service = getattr(instance, "_me_service", None)
    if me_service is None:
        return False
    from mixpanel_headless._internal.me import MeService

    return not isinstance(me_service, MeService)


_CLIENT_TYPES: list[tuple[type[Any], type[Any]]] = []
"""Cache for :func:`_library_client_types` (empty until the first lookup)."""


def _library_client_types() -> tuple[type[Any], type[Any]]:
    """Return the real ``MixpanelAPIClient`` and ``Workspace`` classes.

    The classes are read once and cached. :meth:`RecordSession.activate`
    reads them before any test runs, so a test that replaces a module
    attribute with a factory (``monkeypatch.setattr(api_client_mod,
    "MixpanelAPIClient", factory)``) cannot change what the client checks
    compare against. A fresh import at each call would return the factory,
    and ``isinstance`` would raise ``TypeError`` inside the wrapped call.

    Returns:
        ``(MixpanelAPIClient, Workspace)``.
    """
    if not _CLIENT_TYPES:
        from mixpanel_headless._internal.api_client import MixpanelAPIClient
        from mixpanel_headless.workspace import Workspace

        _CLIENT_TYPES.append((MixpanelAPIClient, Workspace))
    return _CLIENT_TYPES[0]


def _requesting_client(instance: Any, arguments: dict[str, Any]) -> Any:
    """Find the real ``MixpanelAPIClient`` that a wrapped call uses.

    Looks at the receiver itself, then a ``Workspace`` receiver's
    ``_api_client``, then (for a receiver that is neither) the first client
    passed as an argument (the ``paginate_all(client, ...)`` pattern).

    Args:
        instance: The receiver of the wrapped call (any type).
        arguments: Bound non-self arguments of the call.

    Returns:
        The client, or None when no real client is found. A
        ``MagicMock(spec=MixpanelAPIClient)`` passes ``isinstance`` but does
        not count; the builder tests wrap one in a real ``Workspace``.
    """
    client_type, workspace_type = _library_client_types()

    def _real(candidate: Any) -> Any:
        """Return ``candidate`` only when it is a real client, not a mock.

        Args:
            candidate: A value that passed ``isinstance`` for the client.

        Returns:
            The client, or None for a ``unittest.mock`` stand-in.
        """
        return None if isinstance(candidate, umock.NonCallableMock) else candidate

    if isinstance(instance, client_type):
        return _real(instance)
    if isinstance(instance, workspace_type):
        candidate = getattr(instance, "_api_client", None)
        return _real(candidate) if isinstance(candidate, client_type) else None
    return next(
        (
            value
            for value in arguments.values()
            if isinstance(value, client_type) and _real(value) is not None
        ),
        None,
    )


def _token_resolver_injected(instance: Any, arguments: dict[str, Any]) -> bool:
    """Detect a test-supplied token resolver on the requesting client.

    Args:
        instance: The receiver of the wrapped call (any type).
        arguments: Bound non-self arguments of the call.

    Returns:
        True when the client's ``_token_resolver`` is not exactly the
        library's ``OnDiskTokenResolver`` (a subclass counts as injected).
        False when there is no real client.
    """
    from mixpanel_headless._internal.auth.token_resolver import OnDiskTokenResolver

    client = _requesting_client(instance, arguments)
    if client is None:
        return False
    resolver = getattr(client, "_token_resolver", None)
    # Exact type: a subclass can override how it returns the bearer.
    return type(resolver) is not OnDiskTokenResolver


def _expected_authorization(session: Session) -> str | None:
    """Derive the expected ``authorization`` value from a bound session.

    Design D5.2: the credential expectation is generated FROM THE BOUND
    SESSION, never from a fixed literal table, so fake-but-unusual
    credentials pass by construction.

    Args:
        session: The session bound to the requesting client.

    Returns:
        The exact expected header value, or None when no expectation can
        be derived (``oauth_browser`` resolves via TokenResolver — any
        observed auth header for such a session aborts in PR-2 scope).
    """
    from mixpanel_headless._internal.auth.account import (
        OAuthTokenAccount,
        ServiceAccount,
    )

    account = session.account
    if isinstance(account, ServiceAccount):
        raw = f"{account.username}:{account.secret.get_secret_value()}"
        return "Basic " + base64.b64encode(raw.encode("utf-8")).decode("ascii")
    if isinstance(account, OAuthTokenAccount) and account.token is not None:
        return "Bearer " + account.token.get_secret_value()
    return None


def _input_contains_string(node: Any, needle: str) -> bool:
    """Return whether ``needle`` appears verbatim among encoded input strings.

    Used by the D5.2 fallback for entry points with no derivable session:
    ``probe_region(client_factory, headers)`` carries its credential INSIDE
    ``call.input`` (the ``headers`` dict), so an observed ``authorization``
    value that replays from the vector's own input is legitimate by
    construction.

    Args:
        node: Encoded ``call.input`` JSON node (dict/list/scalar).
        needle: The observed header value to search for.

    Returns:
        True when any nested string equals ``needle`` exactly.
    """
    if isinstance(node, str):
        return node == needle
    if isinstance(node, dict):
        return any(_input_contains_string(value, needle) for value in node.values())
    if isinstance(node, list):
        return any(_input_contains_string(value, needle) for value in node)
    return False


_BASE_URL_OVERRIDE_ENV_VARS = ("MP_API_BASE_URL", "MP_APP_BASE_URL")
"""Environment variables that re-home recorded request URLs (PR #235).

The library reads both per request (``api_client._base_url_override``), so
any capture taken while either is non-empty carries a host the runner
cannot rebuild without that environment. Checked at capture time — never
only at setup — because tests set them with ``monkeypatch.setenv`` inside
the test body."""


def _base_url_override_active() -> bool:
    """Report whether a base-URL override is set in the current environment.

    Applies the library's own rule (``api_client._base_url_override``):
    the value is read with trailing slashes stripped, and an empty result
    means unset. So ``""``, ``"/"`` and ``"///"`` do NOT count as active —
    under those values the library still builds the live regional hosts
    and the capture stays replayable.

    Returns:
        True when ``MP_API_BASE_URL`` or ``MP_APP_BASE_URL`` is present in
        ``os.environ`` with a value that is non-empty after
        ``rstrip("/")``; False otherwise.

    Example:
        ```python
        os.environ["MP_API_BASE_URL"] = "http://127.0.0.1:8080"
        _base_url_override_active()
        # True
        os.environ["MP_API_BASE_URL"] = "///"
        _base_url_override_active()
        # False
        ```
    """
    return any(
        os.environ.get(name, "").rstrip("/") for name in _BASE_URL_OVERRIDE_ENV_VARS
    )


def _custom_header_env_active() -> bool:
    """Report whether the library would add the custom header from the env.

    Applies the library's own rule (``MixpanelAPIClient._request_headers``):
    the header is added only when ``MP_CUSTOM_HEADER_NAME`` and
    ``MP_CUSTOM_HEADER_VALUE`` are both non-empty. Checked at capture time,
    because tests set them with ``monkeypatch.setenv`` inside the test body.

    Returns:
        True when both variables are non-empty; False otherwise.
    """
    return bool(
        os.environ.get("MP_CUSTOM_HEADER_NAME")
        and os.environ.get("MP_CUSTOM_HEADER_VALUE")
    )


def _client_subclassed(instance: Any, arguments: dict[str, Any]) -> bool:
    """Detect a call made through a test subclass of ``MixpanelAPIClient``.

    A test subclass can override any method, for example to send a header
    that the library would never build. The runner rebuilds a plain client
    from ``call.session``, so the recorded traffic cannot replay.

    Args:
        instance: The receiver of the wrapped call (any type).
        arguments: Bound non-self arguments of the call.

    Returns:
        True when the requesting client is an instance of a strict subclass
        of ``MixpanelAPIClient``; False for a plain client or no client.
    """
    client = _requesting_client(instance, arguments)
    if client is None:
        return False
    client_type, _ = _library_client_types()
    client_class = type(client)
    return client_class is not client_type and issubclass(client_class, client_type)


def _module_clock_mocked(func: Callable[..., Any]) -> bool:
    """Detect a test-local clock mock shadowing the D1.4 freeze (design D1.2).

    tests/unit/test_bookmark_builders.py patches the module ``date``
    attribute to a fixed instant; captures taken under such a mock would
    deterministically fail replay under ``RECORD_EPOCH`` and are excluded
    as ``test_local_clock``.

    Args:
        func: The wrapped callable whose defining module is checked.

    Returns:
        True when the module's ``date``/``datetime`` attribute is currently
        a ``unittest.mock`` object.
    """
    module = inspect.getmodule(func)
    if module is None:
        return False
    return any(
        isinstance(getattr(module, attr, None), umock.NonCallableMock)
        for attr in ("date", "datetime")
    )


class RecordSession:
    """Session-scoped recorder state machine (design D1).

    Owns the clock patches, the registry wrappers, the transport hook, and
    the per-test capture list. Instantiated once per record run by
    :func:`pytest_configure`; also constructible directly for unit tests
    (``activate()``/``deactivate()`` are exception-safe pairs).
    """

    def __init__(self, options: RecordOptions) -> None:
        """Initialize an inactive record session.

        Args:
            options: Output directory and manifest stamps.
        """
        self.options = options
        self.clock = RecordClock()
        self.captures: list[TestCapture] = []
        self.collected_nodeids: list[str] = []
        self.fatal_error: str | None = None
        self._current: TestCapture | None = None
        self._thread_state = _ThreadState()
        self._patchers: list[Any] = []
        self._seam_installs: list[tuple[Any, str, Any]] = []
        self._active = False

    # ------------------------------------------------------------------
    # Activation / deactivation
    # ------------------------------------------------------------------

    def activate(self) -> None:
        """Install clock, registry wrappers, transport hook, CLI detector.

        Raises:
            RuntimeError: If already active.
        """
        if self._active:
            raise RuntimeError("RecordSession is already active")
        self.clock.start()
        try:
            # Read the client classes before any test can patch them.
            _library_client_types()
            self._wrap_registry()
            self._patch_transport()
            self._patch_cli_runner()
            self._patch_warnings()
        except Exception:
            self.deactivate()
            raise
        self._active = True

    def deactivate(self) -> None:
        """Undo every patch installed by :meth:`activate` (idempotent)."""
        while self._patchers:
            patcher = self._patchers.pop()
            with contextlib.suppress(Exception):
                patcher.stop()
        if self.clock.active:
            self.clock.stop()
        self._seam_installs.clear()
        self._active = False

    def _monotonic_shadowed(self) -> bool:
        """Report whether a test replaced the frozen ``time.monotonic``.

        The record clock freezes ``time.monotonic`` for the whole run. A
        test that installs its own clock drives library timing that the
        runner cannot reproduce, because the test usually moves that
        clock from inside its own transport handler, and the handler does
        not run at replay. The library then sends a different number of
        requests, and the replay runs past the recorded sequence.

        Returns:
            True when the live ``time.monotonic`` is not the one the
            freeze installed.
        """
        frozen = self.clock.frozen_monotonic
        return frozen is not None and time.monotonic is not frozen

    def _seam_replaced(self) -> bool:
        """Report whether a test replaced a seam the recorder wrapped.

        A mock standing in for a library method suppresses the traffic
        the real method would send, so the recorded interactions are
        short and a replay runs past the end of them. The sweep compares
        every wrapped target against the replacement installed for it.

        One sweep costs about 170 microseconds over the whole registry,
        which is about two seconds across a full record run.

        Returns:
            True when any wrapped target no longer holds the recorder's
            own replacement.
        """
        return any(
            inspect.getattr_static(owner, attr, None) is not replacement
            for owner, attr, replacement in self._seam_installs
        )

    def _patch_warnings(self) -> None:
        """Install the warning-provenance shim for the session.

        A wrapped seam adds a frame, which shifts the frame that a library
        warning blames. :func:`_warn_past_seam_wrappers` skips those
        frames, so a test reads the same provenance under the recorder as
        it does without it. ``deactivate`` restores the original.
        """
        patcher = umock.patch.object(warnings, "warn", _warn_past_seam_wrappers)
        patcher.start()
        self._patchers.append(patcher)

    def _wrap_registry(self) -> None:
        """Wrap every registry entry once per session (design D1.2).

        Raises:
            ImportError: If a registry target module cannot be imported.
            AttributeError: If a registry target attribute is missing.
        """
        for entry in REGISTRY:
            owner, attr = resolve_owner(entry)
            static = inspect.getattr_static(owner, attr)
            replacement: Any
            if isinstance(static, classmethod):
                # RR-7 fix (a): getattr would return the BOUND classmethod
                # (signature without ``cls``), making the wrapper treat the
                # first real argument as the receiver. Wrap ``__func__``
                # (wrapper receives ``cls`` explicitly) and re-install via
                # ``classmethod(wrapper)`` so class-access AND
                # instance-access binding both stay correct.
                func = static.__func__
                wrapper = self._build_wrapper(entry, func, is_classmethod=True)
                replacement = classmethod(wrapper)
            else:
                func = getattr(owner, attr)
                wrapper = self._build_wrapper(entry, func)
                replacement = wrapper
            patcher = umock.patch.object(owner, attr, replacement)
            patcher.start()
            self._patchers.append(patcher)
            # _seam_replaced() compares the live attribute against this.
            self._seam_installs.append((owner, attr, replacement))

    def _patch_transport(self) -> None:
        """Patch ``httpx.MockTransport`` handlers at the class level (D1.1)."""
        original_sync = httpx.MockTransport.handle_request
        original_async = httpx.MockTransport.handle_async_request

        @functools.wraps(original_sync)
        def handle_request(
            transport_self: httpx.MockTransport, request: httpx.Request
        ) -> httpx.Response:
            """Record then delegate one sync transport interaction.

            Args:
                transport_self: The mock transport instance.
                request: The outgoing request.

            Returns:
                The handler's response, with a TEE installed when streamed.
            """
            interaction = self._before_transport(request, is_async=False)
            if interaction is None:
                return original_sync(transport_self, request)
            try:
                response = original_sync(transport_self, request)
            except BaseException as exc:
                interaction.response.transport_error = type(exc).__name__
                interaction.response.transport_error_message = str(exc) or None
                raise
            _fill_response(interaction.response, response, is_async=False)
            return response

        @functools.wraps(original_async)
        async def handle_async_request(
            transport_self: httpx.MockTransport, request: httpx.Request
        ) -> httpx.Response:
            """Record then delegate one async transport interaction.

            Args:
                transport_self: The mock transport instance.
                request: The outgoing request.

            Returns:
                The handler's response, with a TEE installed when streamed.
            """
            interaction = self._before_transport(request, is_async=True)
            if interaction is None:
                return await original_async(transport_self, request)
            try:
                response = await original_async(transport_self, request)
            except BaseException as exc:
                interaction.response.transport_error = type(exc).__name__
                interaction.response.transport_error_message = str(exc) or None
                raise
            _fill_response(interaction.response, response, is_async=True)
            return response

        for attr, replacement in (
            ("handle_request", handle_request),
            ("handle_async_request", handle_async_request),
        ):
            patcher = umock.patch.object(httpx.MockTransport, attr, replacement)
            patcher.start()
            self._patchers.append(patcher)

    def _patch_cli_runner(self) -> None:
        """Install the per-test ``CliRunner.invoke`` detector (design D10)."""
        import typer.testing

        original_invoke = typer.testing.CliRunner.invoke

        @functools.wraps(original_invoke)
        def invoke(runner_self: Any, *args: Any, **kwargs: Any) -> Any:
            """Flag the current test as CLI-driven, then delegate.

            Args:
                runner_self: The CliRunner instance.
                *args: Positional arguments for the original invoke.
                **kwargs: Keyword arguments for the original invoke.

            Returns:
                The original invoke result.
            """
            if self._current is not None:
                self._current.cli_used = True
            return original_invoke(runner_self, *args, **kwargs)

        patcher = umock.patch.object(typer.testing.CliRunner, "invoke", invoke)
        patcher.start()
        self._patchers.append(patcher)

    # ------------------------------------------------------------------
    # Per-test lifecycle
    # ------------------------------------------------------------------

    def begin_test(self, nodeid: str, suppressed_category: str | None) -> None:
        """Open a capture for one test and reset per-test determinism state.

        Args:
            nodeid: The pytest nodeid keying the capture (design D1.3).
            suppressed_category: Exclusion category decided at setup time,
                or None to record normally.
        """
        self.clock.reset_test_state()
        self._current = TestCapture(
            nodeid=nodeid, suppressed_category=suppressed_category
        )

    def note_outcome(self, nodeid: str, outcome: str) -> None:
        """Record a test phase outcome (worst outcome wins).

        Args:
            nodeid: The reporting test's nodeid.
            outcome: ``passed`` / ``failed`` / ``skipped`` for one phase.
        """
        capture = self._current
        if capture is None or capture.nodeid != nodeid:
            return
        if outcome == "failed" or (
            outcome == "skipped" and capture.outcome != "failed"
        ):
            capture.outcome = outcome

    def finish_test(self, nodeid: str) -> None:
        """Close the current capture and append it to the session list.

        Args:
            nodeid: The finishing test's nodeid (must match the open one).
        """
        capture = self._current
        if capture is not None and capture.nodeid == nodeid:
            self.captures.append(capture)
            self._current = None

    # ------------------------------------------------------------------
    # Entry-point wrapping (design D1.2)
    # ------------------------------------------------------------------

    def _build_wrapper(
        self,
        entry: RegistryEntry,
        func: Callable[..., Any],
        *,
        is_classmethod: bool = False,
    ) -> Callable[..., Any]:
        """Build the recording wrapper for one registry entry.

        Args:
            entry: The registry entry being wrapped.
            func: The original callable (plain function off the class or
                module; for classmethod targets, the descriptor's
                ``__func__`` whose signature includes ``cls``).
            is_classmethod: True when the wrapper is re-installed via
                ``classmethod(wrapper)`` and receives ``cls`` as its first
                positional argument (RR-7 fix a).

        Returns:
            A ``functools.wraps``-preserving replacement callable.
        """
        signature = inspect.signature(func)
        is_method = "." in entry.target.partition(":")[2]

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            """Record the outermost invocation, then delegate.

            Args:
                *args: Original positional arguments (self included for
                    methods).
                **kwargs: Original keyword arguments.

            Returns:
                The original callable's return value (iterators wrapped so
                yielded items are recorded as the test consumes them).
            """
            state = self._thread_state
            capture = self._current
            if (
                capture is None
                or capture.suppressed_category is not None
                or state.depth > 0
            ):
                return func(*args, **kwargs)
            call, call_args, call_kwargs = self._open_entry_call(
                entry,
                func,
                signature,
                is_method,
                args,
                kwargs,
                is_classmethod=is_classmethod,
            )
            try:
                with self._span(call):
                    result = func(*call_args, **call_kwargs)
            except BaseException as exc:
                call.error = exc
                self._check_mock_collaborator(call)
                raise
            if isinstance(result, Iterator):
                return self._wrap_iterator(call, result)
            self._record_result(call, result)
            return result

        # The warning-provenance shim skips these frames when it counts.
        _register_seam_wrapper(wrapper)
        return wrapper

    def _open_entry_call(
        self,
        entry: RegistryEntry,
        func: Callable[..., Any],
        signature: inspect.Signature,
        is_method: bool,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        *,
        is_classmethod: bool = False,
    ) -> tuple[EntryCallCapture, tuple[Any, ...], dict[str, Any]]:
        """Create and append the entry-call capture for one invocation.

        Encodes ``call.input`` AT CALL TIME (before mutation is possible),
        binds only explicitly-passed arguments (defaults stay defaults —
        design D1.2), extracts bound sessions, applies the test-local
        clock-mock check for module-level builder entries, substitutes a
        :class:`_CallbackProxy` for every callback-eligible argument
        (design D4.4 ``expect.callback_calls``), and snapshots mock
        collaborators for the post-call replayability check.

        Args:
            entry: The registry entry invoked.
            func: The original callable (for clock-mock module lookup).
            signature: The callable's signature (bound without defaults).
            is_method: True when the first positional argument is ``self``
                (or ``cls`` for classmethod targets).
            args: Original positional arguments.
            kwargs: Original keyword arguments.
            is_classmethod: True when the first positional argument is the
                owning class — the receiver-encoding branch never runs for
                classmethod targets (RR-7 fix a).

        Returns:
            ``(call, call_args, call_kwargs)`` — the appended capture plus
            the (possibly proxy-substituted) arguments to delegate with.
        """
        capture = self._current
        assert capture is not None  # guarded by the wrapper
        if _base_url_override_active():
            capture.env_base_url_override = True
        if _custom_header_env_active():
            capture.env_custom_header = True
        instance: Any = args[0] if (is_method and args) else None
        excluded: str | None = None
        arguments: dict[str, Any] = {}
        bound: inspect.BoundArguments | None = None
        try:
            bound = signature.bind(*args, **kwargs)
        except TypeError:
            # The call itself will raise identically; record the shell so
            # ordering stays intact and let the library error propagate.
            excluded = "unserializable_input"
        else:
            parameters = list(signature.parameters.values())
            for name, value in bound.arguments.items():
                param = signature.parameters[name]
                if is_method and parameters and name == parameters[0].name:
                    continue
                if param.kind is inspect.Parameter.VAR_KEYWORD:
                    arguments.update(dict(value))
                else:
                    arguments[name] = value
        session, workspace_session = self._sessions_for(instance, arguments)
        # The client checks below need a client passed as an argument, which
        # the next statement drops from ``arguments``.
        client_arguments = arguments
        arguments = {
            name: value
            for name, value in arguments.items()
            if not self._is_client_like(value)
        }
        if (
            is_method
            and instance is not None
            and not is_classmethod
            and not entry.error_only
            and entry.kind in (KIND_BUILDER, KIND_VALIDATOR)
            and not self._is_client_like(instance)
        ):
            # Method-on-value entries (types.CohortDefinition.to_dict): the
            # receiver IS the input — encoded under its parameter name so
            # the runner can decode it via the $type table and re-invoke
            # (design D4.2 item 8). Client/facade receivers are rebuilt
            # from call.session instead (design D7). Never runs for
            # classmethod targets (the receiver is the class) or
            # ``error_only`` guard entries — an ``__init__`` receiver is a
            # not-yet-initialized instance whose attribute access raises
            # AttributeError (RR-7 fixes a/b).
            arguments = {"self": instance, **arguments}
        if (
            excluded is None
            and not is_method
            and entry.kind in (KIND_BUILDER, KIND_VALIDATOR)
            and _module_clock_mocked(func)
        ):
            excluded = "test_local_clock"
        if excluded is None and self._monotonic_shadowed():
            excluded = "test_local_clock"
        if excluded is None and self._seam_replaced():
            excluded = "patched_library_seam"
        call = EntryCallCapture(
            index=len(capture.entry_calls),
            entry=entry,
            input_encoded=None,
            session=session,
            workspace_session=workspace_session,
            excluded_reason=excluded,
            client_options=self._client_options_for(instance, arguments),
            token_resolver_injected=_token_resolver_injected(
                instance, client_arguments
            ),
        )
        if (
            instance is not None
            and not self._is_client_like(instance)
            and entry.kind not in (KIND_BUILDER, KIND_VALIDATOR)
        ):
            # ReplaysService-style receivers hold their MixpanelAPIClient
            # as ``_api``; when the test wired a mock there and the call
            # actually INVOKES it, the mock's configured behavior is part
            # of the contract and the capture is unreplayable (PR-6).
            collaborator = getattr(instance, "_api", None)
            if isinstance(collaborator, umock.NonCallableMock):
                call.mock_collaborator = collaborator
                call.mock_collaborator_calls_before = len(collaborator.mock_calls)
        if call.excluded_reason is None and _me_service_stubbed(instance):
            # A test-injected ``_me_service`` stand-in (the business-context
            # ``_StubMeSvc`` pattern) feeds org/project resolution from
            # state no vector can rebuild — replay would fetch /me over
            # the wire instead and diverge (PR-6 replay finding).
            call.excluded_reason = "unserializable_input"
        if call.excluded_reason is None and _client_subclassed(
            instance, client_arguments
        ):
            # A test subclass of the client can override how a request is
            # built (``_UncheckedBearerClient`` sends a header the library
            # never builds); the runner rebuilds a plain client.
            call.excluded_reason = "unserializable_input"
        call_args, call_kwargs = args, dict(kwargs)
        if call.excluded_reason is None and bound is not None:
            substituted = _substitute_callback_proxies(
                call, signature, bound, arguments, is_method
            )
            if substituted:
                call_args, call_kwargs = bound.args, dict(bound.kwargs)
        if call.excluded_reason is None:
            try:
                call.input_encoded = encode_input_kwargs(arguments)
            except UnencodableValueError:
                call.excluded_reason = "unserializable_input"
        if call.input_encoded is not None and not self._input_rebuilds(
            call.input_encoded, arguments
        ):
            call.excluded_reason = "unserializable_input"
        capture.entry_calls.append(call)
        return call, call_args, call_kwargs

    def _input_rebuilds(
        self, encoded: dict[str, Any], arguments: dict[str, Any]
    ) -> bool:
        """Return whether the replay rebuilds a call input as recorded.

        Replay rebuilds each rich input from its vector fields. Two cases
        give a different input, and such a capture is excluded:

        - A test changed an object after construction (for example, put a
          ``FunnelStep`` into the event list that a ``Metric`` holds), so
          the constructor refuses the recorded fields.
        - A field held a value that JSON cannot carry, such as a tuple in
          a ``Filter``, which keeps its value as given. The rebuilt object
          then differs, and the library can treat it differently.

        Any other decode failure is a codec bug, so this check keeps the
        vector for the runner to fail loudly. The decode calls
        constructors that this session wraps, so it runs one level deeper:
        the re-entrancy guard then records none of them.

        Args:
            encoded: The encoded ``call.input`` mapping.
            arguments: The recorded argument values, by parameter name.

        Returns:
            False when a constructor refuses the decoded fields or a
            rebuilt value differs from the recorded one.
        """
        state = self._thread_state
        state.depth += 1
        try:
            decoded = decode_input_kwargs(encoded)
            return all(
                _rebuilt_alike(decoded[name], arguments[name])
                for name in encoded
                if name in arguments
            )
        except UnrebuildableValueError:
            return False
        except Exception:  # A codec bug: the runner reports the vector loudly.
            return True
        finally:
            state.depth -= 1

    @staticmethod
    def _client_options_for(
        instance: Any, arguments: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Capture non-default client constructor options (finding F4).

        ``max_retries`` changes the WIRE SEQUENCE a 429 family produces
        (``max_retries=1`` tests record 2 attempts; a default replay
        client would issue 4), so it must travel in the vector. Default
        values are omitted so ordinary vectors stay unchanged.

        Args:
            instance: The receiver for method calls (None for module
                functions).
            arguments: Bound non-self arguments (scanned for a client
                when the receiver itself is not one — the
                ``paginate_all(client, ...)`` pattern).

        Returns:
            ``{"max_retries": N}`` when non-default, else None.
        """
        client = _requesting_client(instance, arguments)
        if client is None:
            return None
        max_retries = getattr(client, "_max_retries", None)
        if isinstance(max_retries, int) and max_retries != 3:
            return {"max_retries": max_retries}
        return None

    @staticmethod
    def _is_client_like(value: Any) -> bool:
        """Return whether a value is a client/facade instance (design D7).

        Such arguments are dropped from ``call.input``: the runner rebuilds
        the client from ``call.session`` and passes it itself (the
        ``paginate_all(client, ...)`` module-function pattern).

        Args:
            value: Candidate argument value.

        Returns:
            True for ``MixpanelAPIClient`` / ``Workspace`` instances.
        """
        return isinstance(value, _library_client_types())

    @staticmethod
    def _sessions_for(
        instance: Any, arguments: dict[str, Any]
    ) -> tuple[Session | None, Session | None]:
        """Extract the bound client session (+ facade session) for a call.

        Design D5.1: ``call.session`` is the session ACTUALLY bound to the
        client that makes the requests; ``workspace_session`` carries the
        facade session only when the two differ (two-session pattern).

        Every attribute is type-gated: builder-only tests construct real
        ``Workspace`` objects around ``unittest.mock`` clients (no
        ``_session`` attribute), so a naive attribute walk raises inside
        the wrapped call and fails the test under record mode.

        Args:
            instance: The receiver for method calls (None for module
                functions).
            arguments: Bound non-self arguments (scanned for a client when
                the receiver itself is not one).

        Returns:
            ``(client_session, workspace_session_or_None)`` — either side
            is None when no REAL ``Session`` object is derivable.
        """
        from mixpanel_headless._internal.auth.session import (
            Session as _RealSession,
        )

        client_type, workspace_type = _library_client_types()

        def _real(candidate: Any) -> Session | None:
            """Return ``candidate`` only when it is a real ``Session``.

            Args:
                candidate: Attribute value that should be a session.

            Returns:
                The session, or None for mocks/None/other stand-ins.
            """
            return candidate if isinstance(candidate, _RealSession) else None

        if isinstance(instance, client_type):
            return _real(getattr(instance, "_session", None)), None
        if isinstance(instance, workspace_type):
            client = getattr(instance, "_api_client", None)
            client_session = (
                _real(getattr(client, "_session", None))
                if isinstance(client, client_type)
                else None
            )
            facade_session = _real(getattr(instance, "_session", None))
            if client_session is not None and facade_session == client_session:
                return client_session, None
            return client_session, facade_session
        for value in arguments.values():
            if isinstance(value, client_type):
                return _real(getattr(value, "_session", None)), None
        return None, None

    @contextlib.contextmanager
    def _span(self, call: EntryCallCapture) -> Iterator[None]:
        """Mark ``call`` as on-stack for attribution + re-entrancy guarding.

        Args:
            call: The entry call now executing.

        Yields:
            None while the span is active.
        """
        state = self._thread_state
        state.depth += 1
        state.span_stack.append(call)
        try:
            yield
        finally:
            state.span_stack.pop()
            state.depth -= 1

    def _wrap_iterator(
        self, call: EntryCallCapture, inner: Iterator[Any]
    ) -> Iterator[Any]:
        """Wrap an iterator result so consumption stays attributed (D1.2/D2).

        Each ``next()`` re-enters the span (nested transport traffic during
        lazy pagination/streaming attributes to this call); yielded items
        are encoded into ``iterator_items`` (``expect.result`` = the array
        of yielded items, design D2).

        Args:
            call: The entry call that returned the iterator.
            inner: The library-returned iterator.

        Returns:
            A generator yielding the inner items unchanged.
        """

        def _generator() -> Iterator[Any]:
            """Yield inner items, recording each; mark exhaustion.

            Yields:
                The inner iterator's items, unchanged.

            Raises:
                BaseException: Whatever the inner iterator raises (recorded
                    on the entry call first).
            """
            items: list[Any] = []
            call.iterator_items = items
            while True:
                try:
                    with self._span(call):
                        item = next(inner)
                except StopIteration:
                    break
                except BaseException as exc:
                    call.error = exc
                    self._check_mock_collaborator(call)
                    raise
                if call.excluded_reason is None:
                    try:
                        items.append(encode_expect_value(item))
                    except UnencodableValueError:
                        call.excluded_reason = "unserializable_input"
                yield item
            call.iterator_finished = True
            call.returned = True
            self._check_mock_collaborator(call)

        return _generator()

    def _record_result(self, call: EntryCallCapture, result: Any) -> None:
        """Encode a completed call's return value (design D1.2).

        Dispatches through the entry's ``output_codec`` (design D4.4) so
        validator returns serialize structurally per design D4.3 and
        model-class returns become name strings (D4.2 item 7).

        Args:
            call: The entry call that returned.
            result: The raw return value.
        """
        call.returned = True
        self._check_mock_collaborator(call)
        if call.excluded_reason is not None:
            return
        try:
            call.result_encoded = encode_output(call.entry.output_codec, result)
        except UnencodableValueError:
            call.excluded_reason = "unserializable_input"

    @staticmethod
    def _check_mock_collaborator(call: EntryCallCapture) -> None:
        """Exclude the capture when its mock collaborator was invoked (PR-6).

        A ``ReplaysService`` whose ``_api`` is a ``unittest.mock`` object
        emits perfectly replayable vectors as long as the mock is never
        touched (pure CDN walks); once the call INVOKES the mock (the
        403 re-sign path calls ``_api.sign_replays``), the mock's
        configured return value is contract the vector cannot carry — a
        real client at replay would fire unrecorded transport traffic.

        Args:
            call: The completed entry call to check.
        """
        mock = call.mock_collaborator
        if mock is None or call.excluded_reason is not None:
            return
        if len(mock.mock_calls) > call.mock_collaborator_calls_before:
            call.excluded_reason = "unserializable_input"

    # ------------------------------------------------------------------
    # Transport capture (design D1.1)
    # ------------------------------------------------------------------

    def _before_transport(
        self, request: httpx.Request, *, is_async: bool
    ) -> RecordedInteraction | None:
        """Record the request side of a transport interaction.

        Args:
            request: The outgoing request.
            is_async: True under ``handle_async_request``.

        Returns:
            The appended interaction, or None when recording is inactive
            for the current test (suppressed category or no open capture).

        Raises:
            RecordingAbortError: On the D5.2 session-relative auth mismatch.
        """
        capture = self._current
        if capture is None or capture.suppressed_category is not None:
            return None
        if _base_url_override_active():
            capture.env_base_url_override = True
        if _custom_header_env_active():
            capture.env_custom_header = True
        span = (
            self._thread_state.span_stack[-1] if self._thread_state.span_stack else None
        )
        snapshot = snapshot_request(request)
        if span is not None:
            self._verify_authorization(capture.nodeid, span, snapshot)
        interaction = RecordedInteraction(
            seq=len(capture.interactions),
            request=snapshot,
            response=RecordedResponse(),
            span_index=span.index if span is not None else None,
            is_async=is_async,
        )
        capture.interactions.append(interaction)
        return interaction

    def _verify_authorization(
        self, nodeid: str, span: EntryCallCapture, snapshot: RecordedRequest
    ) -> None:
        """Enforce the D5.2 abort rule on an observed authorization header.

        Three acceptance paths (design D5.2, PR-5 refinement):

        1. Session with a derivable expectation (service_account /
           token-carrying oauth_token): observed must equal it exactly.
        2. Session WITHOUT a derivable expectation (``oauth_browser`` or
           env/resolver-backed ``oauth_token`` — the bearer comes from a
           ``TokenResolver`` at request time): accepted here; emit adopts
           the observed bearer as the session token when it is unique
           across the vector, else excludes as ``unserializable_input``.
        3. No session at all (``probe_region``-style entry points): the
           observed value must appear verbatim inside ``call.input`` —
           the credential replays from the vector itself.

        Path 1 has one exception. When the requesting client has a
        test-supplied token resolver, that resolver, not the session,
        decides the bearer. A mismatch then excludes the capture as
        ``unserializable_input``, because the runner replays with the
        default resolver and cannot rebuild the stand-in. The exception
        covers a bearer that differs from the session's bearer only: Basic
        authentication never asks the resolver, so any other mismatch still
        aborts.

        Args:
            nodeid: The current test's nodeid (for the error message).
            span: The attributed entry call carrying the bound session.
            snapshot: The recorded request.

        Raises:
            RecordingAbortError: When the observed value matches none of
                the three acceptance paths (attribution bug or credential
                leakage).
        """
        observed = snapshot.headers.get("authorization")
        if observed is None:
            return
        session = span.session
        if session is not None:
            expected = _expected_authorization(session)
            if expected is None or observed == expected:
                return
            if (
                span.token_resolver_injected
                and expected.startswith("Bearer ")
                and observed.startswith("Bearer ")
            ):
                if span.excluded_reason is None:
                    span.excluded_reason = "unserializable_input"
                return
        elif _input_contains_string(span.input_encoded, observed):
            return
        message = (
            f"authorization header on {snapshot.method} {snapshot.path} in "
            f"{nodeid} does not match the session bound to the requesting "
            f"client (api={span.entry.api}) — recorder attribution bug or "
            "credential leakage (design D5.2); record run aborted"
        )
        self.fatal_error = message
        raise RecordingAbortError(message)

    # ------------------------------------------------------------------
    # Finalization
    # ------------------------------------------------------------------

    def finalize(self) -> None:
        """Run the emit pipeline over all captures (design D3/D5/D10).

        Raises:
            RecordingAbortError: If a fatal capture-time error occurred, or
                emit-time validation (schema/redaction/id collision) fails.
        """
        if self.fatal_error is not None:
            raise RecordingAbortError(self.fatal_error)
        from conformance.record import emit

        summary = emit.emit_corpus(
            captures=self.captures,
            collected_nodeids=self.collected_nodeids,
            options=emit.EmitOptions(
                out_dir=self.options.out_dir,
                extraction_date=self.options.extraction_date,
                source_commit=self.options.source_commit,
            ),
        )
        print(
            f"\n[mp-record] wrote {summary.total_vectors} vectors in "
            f"{len(summary.bundle_paths)} bundles to {self.options.out_dir}"
        )


def _suppression_category(item: pytest.Item) -> str | None:
    """Decide the setup-time exclusion category for a test (design D10).

    Args:
        item: The collected pytest item.

    Returns:
        ``live`` / ``destructive`` (marker), ``layer3_deferred`` (static
        nodeid list), ``hypothesis`` (runtime ``@given`` detection — NOT
        filename-only, design D10), or None to record normally.
    """
    if item.get_closest_marker("live") is not None:
        return "live"
    if item.get_closest_marker("destructive") is not None:
        return "destructive"
    if item.nodeid in LAYER3_DEFERRED_NODEIDS:
        return "layer3_deferred"
    test_obj = getattr(item, "obj", None)
    if test_obj is not None and hasattr(test_obj, "hypothesis"):
        return "hypothesis"
    return None


class RecordPlugin:
    """Pytest hook layer delegating to a :class:`RecordSession`."""

    def __init__(self, record_session: RecordSession) -> None:
        """Bind the hook layer to an activated record session.

        Args:
            record_session: The session receiving lifecycle events.
        """
        self._record = record_session

    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        """Snapshot collected nodeids for the emit-time id-collision pass.

        Also force-loads the Hypothesis ``ci`` profile defensively
        (derandomize — design D1.5); PBT tests are excluded anyway.

        Args:
            items: All collected test items.
        """
        self._record.collected_nodeids = [item.nodeid for item in items]
        try:
            from hypothesis import settings

            settings.load_profile("ci")
        except Exception:  # profile only exists once tests/conftest ran
            pass

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item: pytest.Item) -> None:
        """Open the capture for ``item`` before fixtures run.

        Args:
            item: The test about to run.
        """
        self._record.begin_test(item.nodeid, _suppression_category(item))

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(
        self, item: pytest.Item, call: pytest.CallInfo[None]
    ) -> Any:
        """Track per-phase outcomes (failed tests become freeze_incompatible).

        Args:
            item: The reporting test item.
            call: The phase call info.

        Returns:
            The report produced by the inner hook implementations.
        """
        del call
        report = yield
        if isinstance(report, pytest.TestReport):
            if report.failed:
                self._record.note_outcome(item.nodeid, "failed")
            elif report.skipped:
                self._record.note_outcome(item.nodeid, "skipped")
        return report

    def pytest_runtest_logfinish(
        self, nodeid: str, location: tuple[str, int | None, str]
    ) -> None:
        """Close the capture once every phase of a test has finished.

        Args:
            nodeid: The finished test's nodeid.
            location: Unused pytest hook argument.
        """
        del location
        self._record.finish_test(nodeid)

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        """Emit the corpus at session end (design D1.3).

        Args:
            session: Unused pytest hook argument.
            exitstatus: Unused pytest hook argument.

        Raises:
            RecordingAbortError: Propagated from the emit pipeline.
        """
        del session, exitstatus
        self._record.finalize()


_SESSION_KEY: pytest.StashKey[RecordSession] = pytest.StashKey()
"""Config stash slot holding the active record session for unconfigure."""


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register the record-mode command-line flags (design D1.3/D3).

    Args:
        parser: The pytest option parser.
    """
    group = parser.getgroup("mp-record", "conformance vector recording")
    group.addoption(
        "--mp-record-vectors",
        action="store",
        default=None,
        metavar="DIR",
        help="Enable record mode and write conformance vectors to DIR "
        "(fallback env var: CONFORMANCE_RECORD_DIR).",
    )
    group.addoption(
        "--mp-record-date",
        action="store",
        default=None,
        metavar="DATE",
        help="Manifest extraction_date stamp — injected externally, never "
        "the wall clock (fallback: CONFORMANCE_RECORD_DATE).",
    )
    group.addoption(
        "--mp-record-commit",
        action="store",
        default=None,
        metavar="SHA",
        help="Manifest source_commit stamp — injected externally, never "
        "git rev-parse (fallback: CONFORMANCE_RECORD_COMMIT).",
    )


def pytest_configure(config: pytest.Config) -> None:
    """Activate record mode when the flag or env fallback is present.

    Also sets a defensive ``faulthandler_timeout`` so any residual hang
    under the frozen clock produces a traceback, not a stalled extraction
    (design risk register #2).

    Args:
        config: The pytest configuration.
    """
    out_dir = config.getoption("--mp-record-vectors") or os.environ.get(
        "CONFORMANCE_RECORD_DIR"
    )
    if not out_dir:
        return
    extraction_date = (
        config.getoption("--mp-record-date")
        or os.environ.get("CONFORMANCE_RECORD_DATE")
        or "UNSPECIFIED"
    )
    source_commit = (
        config.getoption("--mp-record-commit")
        or os.environ.get("CONFORMANCE_RECORD_COMMIT")
        or "UNSPECIFIED"
    )
    if "faulthandler_timeout" not in config.inicfg:
        config.inicfg["faulthandler_timeout"] = "300"
    options = RecordOptions(
        out_dir=Path(out_dir),
        extraction_date=str(extraction_date),
        source_commit=str(source_commit),
    )
    record_session = RecordSession(options)
    record_session.activate()
    config.stash[_SESSION_KEY] = record_session
    config.pluginmanager.register(RecordPlugin(record_session), "mp-record-hooks")


def pytest_unconfigure(config: pytest.Config) -> None:
    """Restore all patches when the pytest session tears down.

    Args:
        config: The pytest configuration.
    """
    record_session = config.stash.get(_SESSION_KEY, None)
    if record_session is not None:
        record_session.deactivate()
