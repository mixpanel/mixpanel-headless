"""Workspace facade for Mixpanel data operations.

The Workspace class is the unified entry point for all Mixpanel data operations,
orchestrating DiscoveryService, LiveQueryService, and the App API client.

Example:
    Basic usage with credentials from config:

    ```python
    ws = Workspace()
    events = ws.events()  # discover schema
    result = ws.segmentation(event="login", from_date="2024-01-01", to_date="2024-01-31")
    ws.close()
    ```

    Stream events for external processing:

    ```python
    ws = Workspace()
    for event in ws.stream_events(from_date="2024-01-01", to_date="2024-01-31"):
        process(event)
    ws.close()
    ```
"""

from __future__ import annotations

import asyncio
import calendar
import contextlib
import json
import logging
import math
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import date as _date
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, NoReturn

if TYPE_CHECKING:
    from mixpanel_headless._internal.me import MeService

from mixpanel_headless._internal.api_client import MixpanelAPIClient
from mixpanel_headless._internal.auth.account import Account as _AccountUnion
from mixpanel_headless._internal.auth.resolver import (
    env_workspace_id as _env_workspace_id,
)
from mixpanel_headless._internal.auth.resolver import (
    format_no_project_error as _format_no_project_error,
)
from mixpanel_headless._internal.auth.resolver import (
    resolve_project_axis as _resolve_project_axis,
)
from mixpanel_headless._internal.auth.resolver import (
    resolve_session as _resolve_session,
)
from mixpanel_headless._internal.auth.session import (
    Project as _Project,
)
from mixpanel_headless._internal.auth.session import (
    Session as _Session,
)
from mixpanel_headless._internal.auth.session import (
    WorkspaceRef as _WorkspaceRef,
)
from mixpanel_headless._internal.bookmark_builders import (
    build_date_range,
    build_filter_section,
    build_flow_cohort_filter,
    build_flow_property_filter,
    build_group_section,
    build_time_comparison,
    build_time_section,
    patch_custom_property_filters_for_transform,
)
from mixpanel_headless._internal.bookmark_schema import (
    PARTIAL_UPDATE_SUB_MODELS,
    get_root_model_for_bookmark_type,
    validate_with_pydantic,
)
from mixpanel_headless._internal.config import ConfigManager
from mixpanel_headless._internal.query.metric_builders import (
    assemble_metric_clause,
    build_behavior_ref,
    build_funnel_behavior,
    build_funnel_measurement,
    build_retention_behavior,
    build_retention_measurement,
    build_show_section,
)
from mixpanel_headless._internal.query.user_builders import (
    extract_cohort_filter,
    filters_to_selector,
)
from mixpanel_headless._internal.query.user_validators import (
    validate_user_args,
    validate_user_params,
)
from mixpanel_headless._internal.report_links import (
    BOOKMARK_HASH_FOR_TYPE,
    SLUG_APP_FOR_TYPE,
    ParsedReportLink,
    build_bookmark_url,
    build_slug_url,
    generate_slug,
    parse_report_link,
)
from mixpanel_headless._internal.response_validation import (
    validate_response_model,
    validate_response_models,
)
from mixpanel_headless._internal.saved_definitions import (
    behavior_wire_definition,
    check_behavior_definition,
    check_description,
    check_name,
    check_same_kind,
    finish_metric_change,
    prepare_metric_change,
    prepare_new_metric,
)
from mixpanel_headless._internal.segfilter import build_segfilter_entry
from mixpanel_headless._internal.services.discovery import DiscoveryService
from mixpanel_headless._internal.services.live_query import LiveQueryService
from mixpanel_headless._internal.services.replays import (
    ReplaysService,
    replay_not_found_error,
)
from mixpanel_headless._internal.transforms import transform_event, transform_profile
from mixpanel_headless._internal.validation import (
    _scan_custom_properties,
    check_retention_event_kinds,
    contains_control_chars,
    validate_bookmark,
    validate_flow_args,
    validate_flow_bookmark,
    validate_funnel_args,
    validate_funnel_ref_args,
    validate_query_args,
    validate_retention_args,
    validate_retention_ref_args,
    validate_sorting_block,
)
from mixpanel_headless._literal_types import (
    ConversionWindowUnit,
    FlowChartType,
    FlowConversionWindowUnit,
    FlowCountType,
    FunnelMode,
    FunnelOrder,
    FunnelReentryMode,
    InsightsMode,
    QueryTimeUnit,
    RetentionUnboundedMode,
    TimeUnit,
)
from mixpanel_headless.exceptions import (
    AuthenticationError,
    BookmarkValidationError,
    BusinessContextValidationError,
    ConfigError,
    MixpanelHeadlessError,
    ParamValidationError,
    QueryError,
    RateLimitError,
    ReportLinkNotFoundError,
    ReportLinkScopeMismatchError,
    ServerError,
    ShortLinkResolutionError,
    UnsupportedReportLinkError,
    ValidationError,
    WorkspaceScopeError,
)
from mixpanel_headless.types import (
    BUSINESS_CONTEXT_MAX_CHARS,
    ActivityFeedResult,
    AlertCount,
    AlertHistoryResponse,
    AlertScreenshotResponse,
    Annotation,
    AnnotationTag,
    AuditResponse,
    AuditViolation,
    BehaviorRef,
    BlueprintConfig,
    BlueprintFinishParams,
    BlueprintTemplate,
    Bookmark,
    BookmarkHistoryResponse,
    BookmarkInfo,
    BookmarkType,
    BookmarkUrl,
    BulkCreateSchemasParams,
    BulkCreateSchemasResponse,
    BulkPatchResult,
    BulkUpdateAnomalyParams,
    BulkUpdateBookmarkEntry,
    BulkUpdateCohortEntry,
    BulkUpdateEventsParams,
    BulkUpdateMetricEntry,
    BulkUpdatePropertiesParams,
    BusinessContext,
    BusinessContextChain,
    Cohort,
    CohortBreakdown,
    CohortDefinition,
    CohortMetric,
    CreateAlertParams,
    CreateAnnotationParams,
    CreateAnnotationTagParams,
    CreateBehaviorParams,
    CreateBookmarkParams,
    CreateCohortParams,
    CreateCustomEventParams,
    CreateCustomPropertyParams,
    CreateDashboardParams,
    CreateDeletionRequestParams,
    CreateDropFilterParams,
    CreateExperimentParams,
    CreateFeatureFlagParams,
    CreateMetricParams,
    CreateRcaDashboardParams,
    CreateTagParams,
    CreateWebhookParams,
    CustomAlert,
    CustomEvent,
    CustomProperty,
    Dashboard,
    DataVolumeAnomaly,
    DeleteSchemasResponse,
    DropFilter,
    DropFilterLimitsResponse,
    DuplicateExperimentParams,
    EntityType,
    EventCountsResult,
    EventDefinition,
    EventDeletionRequest,
    Exclusion,
    Experiment,
    ExperimentConcludeParams,
    ExperimentDecideParams,
    FeatureFlag,
    Filter,
    FlagHistoryResponse,
    FlagLimitsResponse,
    FlowQueryResult,
    FlowsResult,
    FlowStep,
    Formula,
    FrequencyBreakdown,
    FrequencyFilter,
    FrequencyResult,
    FunnelInfo,
    FunnelMathType,
    FunnelMetric,
    FunnelQueryResult,
    FunnelResult,
    FunnelStep,
    GroupBy,
    HoldingConstant,
    InitSchemaEnforcementParams,
    LexiconSchema,
    LexiconTag,
    LookupTable,
    LookupTableUploadUrl,
    MarkLookupTableReadyParams,
    MathType,
    Metric,
    MetricRef,
    NumericAverageResult,
    NumericBucketResult,
    NumericSumResult,
    PerUserAggregation,
    PreviewDeletionFiltersParams,
    ProjectWebhook,
    PropertyCountsResult,
    PropertyDefinition,
    PublicWorkspace,
    QueryResult,
    ReplaceSchemaEnforcementParams,
    Replay,
    ReplayBundle,
    ReplayEvent,
    ReplaySummary,
    ReportLink,
    ReportLinkQueryResult,
    ReportLinkType,
    ResolvedReport,
    RetentionAlignment,
    RetentionEvent,
    RetentionMathType,
    RetentionMetric,
    RetentionMode,
    RetentionQueryResult,
    RetentionResult,
    SavedBehavior,
    SavedCohort,
    SavedMetric,
    SavedReportResult,
    SchemaEnforcementConfig,
    SchemaEntry,
    SchemaGraphResult,
    SegmentationResult,
    SetTestUsersParams,
    SignedReplay,
    SubPropertyInfo,
    TimeComparison,
    TopEvent,
    UpdateAlertParams,
    UpdateAnnotationParams,
    UpdateAnomalyParams,
    UpdateBehaviorParams,
    UpdateBookmarkParams,
    UpdateCohortParams,
    UpdateCustomPropertyParams,
    UpdateDashboardParams,
    UpdateDropFilterParams,
    UpdateEventDefinitionParams,
    UpdateExperimentParams,
    UpdateFeatureFlagParams,
    UpdateLookupTableParams,
    UpdateMetricParams,
    UpdatePropertyDefinitionParams,
    UpdateReportLinkParams,
    UpdateSchemaEnforcementParams,
    UpdateTagParams,
    UpdateTextCardParams,
    UpdateWebhookParams,
    UploadLookupTableParams,
    UserQueryResult,
    ValidateAlertsForBookmarkParams,
    ValidateAlertsForBookmarkResponse,
    WarehouseMetric,
    WebhookMutationResult,
    WebhookTestParams,
    WebhookTestResult,
    _sanitize_raw_cohort,
)

logger = logging.getLogger(__name__)

# Limit validation bounds (Mixpanel API restriction)
_MIN_LIMIT = 1
_MAX_LIMIT = 100_000

_FUNNEL_BEHAVIOR_DEFAULTS: Final[dict[str, object]] = {
    "conversion_window": 14,
    "conversion_window_unit": "day",
    "order": "loose",
}
"""Signature defaults of the funnel behavior settings.

With a ``BehaviorRef`` the saved behavior owns these settings, so a value
other than the default is refused. Keep in step with the ``query_funnel``
and ``build_funnel_params`` signatures.
"""

_RETENTION_BEHAVIOR_DEFAULTS: Final[dict[str, object]] = {
    "retention_unit": "week",
    "alignment": "birth",
}
"""Signature defaults of the retention behavior settings.

With a ``BehaviorRef`` the saved behavior owns these settings, so a value
other than the default is refused. Keep in step with the
``query_retention`` and ``build_retention_params`` signatures.
"""


def _check_event_properties_count(event_properties: list[str] | None) -> None:
    """Raise a coded error when ``event_properties`` exceeds the Insights cap.

    Mixpanel's Insights API caps group-by at 5 properties; the
    session-replay ``events_for_replay(s)`` and ``fetch_replay(include=)``
    surfaces all pass through to that endpoint, so the cap applies uniformly.

    Args:
        event_properties: Caller-supplied list (or None).

    Raises:
        ParamValidationError: Per error-messages.md §4 wording
            (``WR1_TOO_MANY_EVENT_PROPERTIES``).
    """
    if event_properties is not None and len(event_properties) > 5:
        raise ParamValidationError(
            f"events_for_replay accepts at most 5 event_properties "
            f"(Insights group-by limit). Got {len(event_properties)}: "
            f"{event_properties}",
            code="WR1_TOO_MANY_EVENT_PROPERTIES",
        )


def _validate_limit(limit: int | None) -> None:
    """Validate limit is within the allowed range.

    Mixpanel API restricts the limit parameter to a maximum of 100000 events.
    This validation catches invalid values early to avoid wasting an API call.

    Args:
        limit: Maximum number of events to return, or None for no limit.

    Raises:
        ParamValidationError: If limit is outside the valid range
            (1 to 100000): ``WR2_LIMIT_TOO_SMALL`` / ``WR3_LIMIT_TOO_LARGE``.
    """
    if limit is None:
        return
    if limit < _MIN_LIMIT:
        raise ParamValidationError(
            f"limit must be at least {_MIN_LIMIT}, got {limit}",
            code="WR2_LIMIT_TOO_SMALL",
        )
    if limit > _MAX_LIMIT:
        raise ParamValidationError(
            f"limit must be at most {_MAX_LIMIT}, got {limit}",
            code="WR3_LIMIT_TOO_LARGE",
        )


def _check_step_direction(
    value: int | None,
    name: str,
    step_path: str,
) -> list[ValidationError]:
    """Validate a per-step forward/reverse value for type and range.

    Args:
        value: The forward or reverse value (None means inherit default).
        name: Field name (``"forward"`` or ``"reverse"``).
        step_path: Parent path for error reporting (e.g. ``"steps[0]"``).

    Returns:
        List of validation errors (empty if valid).
    """
    if value is None:
        return []
    if isinstance(value, bool) or not isinstance(value, int):
        return [
            ValidationError(
                path=f"{step_path}.{name}",
                message=(
                    f"Per-step {name} must be an integer (got {type(value).__name__})"
                ),
                code=f"FL_TYPE_{name.upper()}",
            )
        ]
    if value < 0 or value > 5:
        code = "FL3_FORWARD_RANGE" if name == "forward" else "FL4_REVERSE_RANGE"
        return [
            ValidationError(
                path=f"{step_path}.{name}",
                message=f"Per-step {name} must be between 0 and 5 (got {value})",
                code=code,
            )
        ]
    return []


_FLOW_MERGE_TYPE_TO_MODE: dict[str, str] = {
    "tree": "tree",
    "list": "paths",
    "graph": "sankey",
}
"""Maps a flow ``flows_merge_type`` value to the ``query_flow`` mode that runs it.

``build_flow_params`` writes this key for every mode, so it is the
authoritative source when present.
"""

_FLOW_CHART_TYPE_TO_MODE: dict[str, str] = {
    "sankey": "sankey",
    "top-paths": "paths",
    "paths": "paths",
    "tree": "tree",
}
"""Maps a flow ``chartType`` value to the ``query_flow`` mode that runs it.

Fallback for params without ``flows_merge_type``. ``build_flow_params``
writes ``"top-paths"`` for paths mode and ``"sankey"`` for both sankey and
tree mode, so ``chartType`` alone cannot tell tree from sankey. ``"paths"``
and ``"tree"`` are accepted for hand-written params.
"""


def _flow_mode_from_params(params: dict[str, Any]) -> str:
    """Derive the flow chart mode from pre-built flow params.

    ``flows_merge_type`` wins when present and recognised. ``chartType`` is
    the fallback. Anything else runs as sankey.

    Args:
        params: Flow bookmark params, normally from ``build_flow_params``.

    Returns:
        ``"sankey"``, ``"paths"``, or ``"tree"``.

    Example:
        ```python
        _flow_mode_from_params({"chartType": "sankey", "flows_merge_type": "tree"})
        # "tree"
        _flow_mode_from_params({"chartType": "top-paths"})
        # "paths"
        _flow_mode_from_params({})
        # "sankey"
        ```
    """
    merge_type = params.get("flows_merge_type")
    if isinstance(merge_type, str) and merge_type in _FLOW_MERGE_TYPE_TO_MODE:
        return _FLOW_MERGE_TYPE_TO_MODE[merge_type]
    chart_type = params.get("chartType")
    if isinstance(chart_type, str):
        return _FLOW_CHART_TYPE_TO_MODE.get(chart_type, "sankey")
    return "sankey"


# Most targets that an explained edit refusal reads one by one to name the
# refused entities and their creators. A larger batch gets the explanation
# without names, so the error never waits for many reads.
_EDIT_REFUSAL_READ_LIMIT = 10

# Time budget, in seconds, for all of those reads together. The reads only
# add names to an error that the server already gave. So each read gets one
# attempt (no retry after a 429), and no read starts after the budget is used
# up. httpx applies a timeout to each phase of a request (the connection,
# then the wait for the answer), not to the request as a whole. So each phase
# gets half of the time that is left, which keeps a normal read inside the
# budget. The budget is a target, not a hard stop: a read in progress is not
# cut off, and an answer that arrives in many slow parts can take longer.
_EDIT_REFUSAL_READ_BUDGET_S = 10.0


def _is_blank_refusal(exc: QueryError) -> bool:
    """Return whether an error is the server's blank 403.

    The server answers a refused edit of a saved metric or behavior with a
    403 whose JSON body is ``{"error": "", "status": "error"}``. Only that
    shape counts: ``error`` holds a blank string, ``status`` is ``"error"``
    or absent, and no other key holds a value. A 403 of another shape, for
    example ``{}`` or the body of a gateway, has a cause that the client
    does not know.

    Args:
        exc: The error that an update raised.

    Returns:
        ``True`` for a 403 of the recorded shape.

    Example:
        ```python
        blank = QueryError("Permission denied", status_code=403,
                           response_body={"error": "", "status": "error"})
        _is_blank_refusal(blank)
        # True
        plan = QueryError("Cannot save metric with your current plan",
                          status_code=403,
                          response_body={"error": "Cannot save metric ..."})
        _is_blank_refusal(plan)
        # False
        ```
    """
    body = exc.response_body
    if exc.status_code != 403 or not isinstance(body, dict):
        return False
    error = body.get("error")
    if not isinstance(error, str) or error.strip():
        return False
    if body.get("status", "error") != "error":
        return False
    return not any(
        value for key, value in body.items() if key not in ("error", "status")
    )


def _unreadable_status(exc: MixpanelHeadlessError) -> int | None:
    """Return the status of a failed read that concerns only its one target.

    After a refused edit, the client reads each target to name it. A 403 on
    such a read means that this account cannot read that target, and a 404
    means that the target does not exist or is deleted. The next target can
    still be readable. Each other error (a rate limit, a server error, a
    timeout) would probably repeat on the next read.

    Args:
        exc: The error that the read of one target raised.

    Returns:
        ``403`` or ``404`` for a ``QueryError`` with that status, and
        ``None`` for each other error.
    """
    if isinstance(exc, QueryError) and exc.status_code in (403, 404):
        return exc.status_code
    return None


def _name_targets(noun: str, ids: Sequence[object]) -> str:
    """Name one or several entities by id, with the noun in the right number.

    Args:
        noun: The entity noun in the singular, for example ``"saved metric"``.
        ids: The ids to name; at least one.

    Returns:
        The noun and the ids, for example ``"saved metric 2"`` or
        ``"saved metrics 2, 3"``.
    """
    joined = ", ".join(str(i) for i in ids)
    return f"{noun} {joined}" if len(ids) == 1 else f"{noun}s {joined}"


def _describe_saved_entity(row: dict[str, Any]) -> str:
    """Name a saved metric or behavior row for an error message.

    Args:
        row: The entity row as the App API returns it.

    Returns:
        The id, the quoted name, and the creator's email when the row has it.

    Example:
        ```python
        _describe_saved_entity(
            {"id": 7, "name": "Signups", "created_by": {"email": "a@b.co"}}
        )
        # "7 ('Signups', created by a@b.co)"
        ```
    """
    creator = row.get("created_by")
    email = creator.get("email") if isinstance(creator, dict) else None
    by = f", created by {email}" if email else ""
    return f"{row.get('id')} ({row.get('name')!r}{by})"


_CUSTOM_PROPERTY_PUT_FIELDS: tuple[str, ...] = (
    "name",
    "description",
    "resourceType",
    "displayFormula",
    "composedProperties",
    "behavior",
    "isLocked",
    "propertyType",
    "exampleValue",
    "dataGroupId",
    "mappedDataGroupId",
    "displayOptions",
    "isSessionScoped",
)
"""Custom property fields ``update_custom_property`` sends back on ``PUT``.

Named as ``GET custom_properties/{id}/`` names them. The endpoint's PUT
resets any optional field the body leaves out, so every stored field is
sent back. Read-only metadata (``customPropertyId``, ``created``,
``referencedBy``, ...) is not. ``isVisible`` is not either: GET reports it
from sharing rather than the stored value, so echoing it back could change
the stored value. It is sent only when the caller sets it.
"""

_CUSTOM_PROPERTY_NON_NULL_FIELDS: frozenset[str] = frozenset(
    {"displayFormula", "composedProperties", "behavior", "isLocked", "isSessionScoped"}
)
"""Fields left out of the PUT body when GET returns them as null.

``isLocked`` and ``isSessionScoped`` are non-null columns, and a null
``displayFormula`` / ``composedProperties`` next to ``behavior`` (or the
reverse) is rejected as mutually exclusive.
"""


class Workspace:
    """Unified entry point for Mixpanel data operations.

    The Workspace class is a facade that orchestrates:
    - DiscoveryService for schema exploration
    - LiveQueryService for real-time analytics
    - App API client for CRUD and data governance operations

    Examples:
        Basic usage with credentials from config:

        ```python
        ws = Workspace()
        events = ws.events()  # discover schema
        result = ws.segmentation(event="login", from_date="2024-01-01", to_date="2024-01-31")
        ws.close()
        ```

        Stream events for external processing:

        ```python
        ws = Workspace()
        for event in ws.stream_events(from_date="2024-01-01", to_date="2024-01-31"):
            process(event)
        ws.close()
        ```
    """

    # =========================================================================
    # LIFECYCLE & CONSTRUCTION
    # =========================================================================

    def __init__(
        self,
        *,
        account: str | None = None,
        project: str | None = None,
        workspace: int | None = None,
        target: str | None = None,
        session: _Session | None = None,
        _api_client: MixpanelAPIClient | None = None,
    ) -> None:
        """Create a new Workspace bound to a resolved :class:`Session`.

        Resolution priority follows FR-017: env vars > kwargs > target >
        ``[active]`` > ``Account.default_project``. Pass ``session=`` to
        bypass the resolver and use a pre-built :class:`Session` directly.

        Args:
            account: Named account from ``~/.mp/config.toml``.
            project: Project ID override (digit string).
            workspace: Workspace ID override (positive int).
            target: Apply all three axes from ``[targets.NAME]``. Mutually
                exclusive with ``account``/``project``/``workspace``.
            session: Pre-built :class:`Session` (full resolver bypass).
            _api_client: Injected :class:`MixpanelAPIClient` for testing.

        Raises:
            ParamValidationError: ``target=`` combined with any axis kwarg
                (``WS1_TARGET_MUTUALLY_EXCLUSIVE``).
            ConfigError: Account or project axis cannot be resolved.
            OAuthError: Auth header construction fails.
        """
        if target is not None and (
            account is not None or project is not None or workspace is not None
        ):
            raise ParamValidationError(
                "`target=` is mutually exclusive with "
                "`account=`/`project=`/`workspace=`.",
                code="WS1_TARGET_MUTUALLY_EXCLUSIVE",
            )

        self._discovery: DiscoveryService | None = None
        self._live_query: LiveQueryService | None = None
        self._me_service: MeService | None = None
        # 044-session-replay: lazy ReplaysService, created on first replay-method
        # access so non-replay sessions never pay for the import or async client.
        self._replays_svc: ReplaysService | None = None

        if session is not None:
            sess = session
        else:
            sess = _resolve_session(
                account=account,
                project=project,
                workspace=workspace,
                target=target,
                config=ConfigManager(),
            )
        self._session = sess
        self._account_name: str = sess.account.name
        self._initial_workspace_id = sess.workspace.id if sess.workspace else None
        if _api_client is not None:
            self._api_client: MixpanelAPIClient | None = _api_client
        else:
            self._api_client = MixpanelAPIClient(session=sess)
        self._install_workspace_resolver()

    # ---- v3 read-only properties --------------------------------------

    @property
    def account(self) -> _AccountUnion:
        """Return the resolved :class:`Account` for the current session."""
        return self._session.account

    @property
    def project(self) -> _Project:
        """Return the resolved :class:`Project` for the current session."""
        return self._session.project

    @property
    def workspace(self) -> _WorkspaceRef | None:
        """Return the resolved :class:`WorkspaceRef` (or ``None`` for lazy)."""
        return self._session.workspace

    @property
    def session(self) -> _Session:
        """Return the bound :class:`Session`."""
        return self._session

    # ---- v3 in-session switching --------------------------------------

    def use(
        self,
        *,
        account: str | None = None,
        project: str | None = None,
        workspace: int | None = None,
        target: str | None = None,
        persist: bool = False,
    ) -> Workspace:
        """Swap one or more session axes in place; return ``self`` for chaining.

        ``target=`` is mutually exclusive with ``account=``/``project=``/
        ``workspace=``. The HTTP transport is preserved across all switches
        (per Research R5).

        ``use(workspace=<workspace_id>)`` explicitly pins the workspace:
        subsequent Query API and discovery calls carry that workspace ID as
        the ``workspace_id`` parameter so Mixpanel data view filters apply,
        and App API calls scope via ``/workspaces/{workspace_id}/...``
        paths. Raw export streaming
        (``stream_events()`` / ``stream_profiles()``) remains project-scoped
        by design. Swapping the account or project axis clears the pin
        (unless a new workspace is supplied), and the lazy discovery service
        — including its result cache — is rebuilt on every switch.

        When ``account=`` is supplied, the project axis re-resolves through
        the FR-017 chain ending at the new account's ``default_project``
        (env ``MP_PROJECT_ID`` > explicit ``project=`` > new account's
        ``default_project``). If no source provides a project, the call
        raises :class:`ConfigError` per FR-033 — the prior session's
        project is NEVER carried forward across an account swap because
        cross-account project access is not guaranteed. The workspace
        axis is cleared on account swap (workspaces are project-scoped;
        the prior workspace doesn't apply to the new project) — explicit
        ``workspace=`` or ``MP_WORKSPACE_ID`` env override is honored.

        Args:
            account: Replacement account name.
            project: Replacement project ID.
            workspace: Replacement workspace ID.
            target: Apply this target's three axes atomically.
            persist: When ``True``, also write the new state to ``[active]``.

        Returns:
            ``self`` for fluent chaining.

        Raises:
            ParamValidationError: Mutually exclusive args
                (``WS1_TARGET_MUTUALLY_EXCLUSIVE``).
            ValueError: Referenced name missing.
            OAuthError: New auth header construction fails (atomic on success).
            ConfigError: ``account=`` swap cannot resolve a project axis.
        """
        if target is not None and (
            account is not None or project is not None or workspace is not None
        ):
            raise ParamValidationError(
                "`target=` is mutually exclusive with `account=`/`project=`/`workspace=`.",
                code="WS1_TARGET_MUTUALLY_EXCLUSIVE",
            )

        cm = ConfigManager()
        client = self._require_api_client()
        new_account_obj: _AccountUnion | None = None
        new_project_obj: _Project | None = None
        new_workspace_obj: _WorkspaceRef | None = None
        if target is not None:
            # Route through the same resolver as Workspace() construction so
            # env > param > target > config ordering applies.
            # Without this, mid-process env-var overrides would be honored at
            # construction but silently ignored on `ws.use(target=...)`.
            sess = _resolve_session(
                target=target,
                config=cm,
            )
            new_account_obj = sess.account
            new_project_obj = sess.project
            new_workspace_obj = sess.workspace
        elif account is not None:
            # Explicit account swap: the user told us which account to use,
            # so the env-vars-override-param rule (FR-017) on the account
            # axis doesn't apply here — load the requested account directly.
            # Project re-resolves through the FR-017 chain ending at the
            # NEW account's default_project (env > explicit > new account's
            # default); raises ConfigError if nothing resolves (per FR-033,
            # cross-account project access is not guaranteed).
            # Workspace is cleared (workspaces are project-scoped; the
            # prior workspace is meaningless under the new account/project)
            # — explicit `workspace=` overrides the clear, and env override
            # via MP_WORKSPACE_ID still applies for parity with FR-017.
            new_account_obj = cm.get_account(account)
            project_id = _resolve_project_axis(
                explicit=project,
                target_project=None,
                account=new_account_obj,
            )
            if project_id is None:
                raise ConfigError(_format_no_project_error(new_account_obj))
            new_project_obj = _Project(id=project_id)
            # Account-swap intentionally clears workspace per FR-033 (workspaces
            # are project-scoped; the prior workspace doesn't apply to the new
            # project). Only an explicit ``workspace=`` kwarg or a validated
            # ``MP_WORKSPACE_ID`` env var can populate it. We bypass
            # ``resolve_workspace_axis`` because that consults ``[active].workspace``
            # — which is exactly the fallback we need to skip here.
            if workspace is not None:
                new_workspace_obj = _WorkspaceRef(id=workspace)
            else:
                env_ws = _env_workspace_id()
                new_workspace_obj = (
                    _WorkspaceRef(id=env_ws) if env_ws is not None else None
                )
        else:
            new_project_obj = _Project(id=project) if project is not None else None
            new_workspace_obj = (
                _WorkspaceRef(id=workspace) if workspace is not None else None
            )
        client.use(
            account=new_account_obj,
            project=new_project_obj,
            workspace=new_workspace_obj,
        )
        self._session = client.session

        # Clear lazy services so subsequent reads of `project` / `account` /
        # `workspaces()` / `_me_svc` observe the new session rather than the
        # prior one.
        self._account_name = self._session.account.name
        self._initial_workspace_id = (
            self._session.workspace.id if self._session.workspace else None
        )
        self._discovery = None
        self._live_query = None
        self._me_service = None
        self._replays_svc = None

        if persist:
            self._persist_active()
        return self

    def _persist_active(self) -> None:
        """Persist the current session's axes to disk in one transaction.

        ``[active].account`` and ``[active].workspace`` are written to the
        ``[active]`` block. The session's project is written to the
        account's ``default_project`` (project lives on the account in v3,
        not in ``[active]``). This keeps ``ws.use(..., persist=True)``
        consistent with construction-time resolution: a fresh
        ``Workspace()`` will reproduce the same session.

        All three writes happen inside one :meth:`ConfigManager.apply_session`
        call so an interrupted process never leaves the on-disk state
        reflecting a partial swap (e.g., new account but stale project).
        When the in-session workspace was cleared, ``clear_workspace=True``
        explicitly drops ``[active].workspace`` rather than leaving the
        prior pin behind.
        """
        ConfigManager().apply_session(
            account=self._session.account.name,
            project=self._session.project.id,
            workspace=(
                self._session.workspace.id
                if self._session.workspace is not None
                else None
            ),
            clear_workspace=self._session.workspace is None,
        )

    def __enter__(self) -> Workspace:
        """Enter context manager.

        Returns:
            Self for use in 'with' statement.
        """
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        """Exit context manager, closing all resources.

        Closes the HTTP client. Exceptions are NOT suppressed - they
        propagate normally after cleanup.
        """
        self.close()

    def close(self) -> None:
        """Close all resources (HTTP client).

        This method is idempotent and safe to call multiple times.
        """
        # Close API client if we created one
        if self._api_client is not None:
            self._api_client.close()
            self._api_client = None

    # =========================================================================
    # PRIVATE HELPERS
    # =========================================================================

    def _get_api_client(self) -> MixpanelAPIClient:
        """Get or create the API client (lazy initialization).

        Returns:
            MixpanelAPIClient instance.
        """
        if self._api_client is None:
            self._api_client = MixpanelAPIClient(session=self._session)
            if self._initial_workspace_id is not None:
                self._api_client.set_workspace_id(self._initial_workspace_id)
            self._install_workspace_resolver()
        return self._api_client

    def _install_workspace_resolver(self) -> None:
        """Wire the facade's /me cache into the client's workspace auto-resolver.

        The API client owns no ``/me`` cache — that lives on the Workspace, per
        account. This hands it a small callable so
        :meth:`MixpanelAPIClient.resolve_workspace_id` can prefer the cached
        ``/me`` view (and the global "All Project Data" data view) before the
        uncached ``/workspaces/public`` endpoint.

        A resolver already installed on an injected client is left in place, so
        a caller who wired their own ``set_workspace_resolver`` on a client and
        passed it via ``_api_client`` is not silently overridden.
        """
        client = self._api_client
        if client is None or client.has_workspace_resolver:
            return
        client.set_workspace_resolver(lambda pid: self._me_svc.resolve_workspace(pid))

    def _require_api_client(self) -> MixpanelAPIClient:
        """Get API client (always available — created in ``__init__``).

        Returns:
            MixpanelAPIClient instance.
        """
        return self._get_api_client()

    # =========================================================================
    # WORKSPACE MANAGEMENT
    # =========================================================================

    def list_workspaces(self) -> list[PublicWorkspace]:
        """List all public workspaces for the current project.

        Delegates to the API client's ``list_workspaces()`` method, which
        calls ``GET /api/app/projects/{pid}/workspaces/public``.

        Returns:
            List of ``PublicWorkspace`` models for the project.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            workspaces = ws.list_workspaces()
            for w in workspaces:
                print(f"{w.name} (id={w.id}, default={w.is_default})")
            ```
        """
        client = self._require_api_client()
        return client.list_workspaces()

    def resolve_workspace_id(self) -> int:
        """Resolve the workspace ID for scoped requests.

        Resolution order:
        1. Workspace ID already pinned on the resolved session (for example
           via ``Workspace(workspace=N)``, ``Workspace.use(workspace=N)``,
           ``MP_WORKSPACE_ID``, saved targets, or persisted
           ``[active].workspace`` state)
        2. Cached auto-discovered workspace ID
        3. Auto-discover across the cached ``/me`` view, then
           ``GET /projects/{pid}/workspaces/public``, then the projects metadata
           index — each applying the shared preference of
           :func:`~mixpanel_headless._internal.me.select_workspace_id` (global
           view, then "All Project Data", then default, then first visible, then
           first). See :meth:`MixpanelAPIClient.resolve_workspace_id` for the
           full source-by-source rules and error behavior.

        Returns:
            The resolved workspace ID.

        Raises:
            ConfigError: If credentials are not available.
            WorkspaceScopeError: If no workspace could be resolved for the
                project from any source.

        Example:
            ```python
            ws = Workspace()
            ws_id = ws.resolve_workspace_id()
            print(f"Using workspace {ws_id}")
            ```
        """
        client = self._require_api_client()
        return client.resolve_workspace_id()

    # =========================================================================
    # /ME & PROJECT DISCOVERY
    # =========================================================================

    @property
    def _me_svc(self) -> MeService:
        """Get or create MeService (lazy initialization).

        Returns:
            MeService instance for /me API operations.
        """
        if self._me_service is None:
            from mixpanel_headless._internal.me import MeCache
            from mixpanel_headless._internal.me import MeService as _MeService

            cache = MeCache(account_name=self._account_name)
            self._me_service = _MeService(
                self._require_api_client(),
                cache,
                self._session.account.region,
                account_type=self._session.account.type,
            )
        return self._me_service

    def me(self, *, force_refresh: bool = False) -> Any:
        """Get /me response for current credentials (cached 24h).

        Returns the authenticated user's profile including all accessible
        organizations, projects, and workspaces.

        Args:
            force_refresh: If True, bypass cache and call the API.

        Returns:
            MeResponse with user profile, projects, and workspaces.

        Raises:
            ConfigError: If credentials lack /me access (401 or 403).
            QueryError: If the API returns a non-403 error.

        Example:
            ```python
            ws = Workspace()
            me = ws.me()
            print(me.user_email)
            for pid, proj in me.projects.items():
                print(f"  {pid}: {proj.name}")
            ```
        """
        return self._me_svc.fetch(force_refresh=force_refresh)

    def projects(self, *, refresh: bool = False) -> list[_Project]:
        """List all accessible projects via the /me API (FR-035).

        Returns projects from the cached /me response, sorted by name. Each
        entry is a v3 :class:`Project` (id + name + organization_id +
        timezone), built from the underlying ``MeProjectInfo`` payload —
        callers iterate ``for project in ws.projects(): ws.use(project=project.id)``
        per the documented cross-project iteration pattern.

        Replaces the deprecated ``discover_projects()`` (which returned
        ``list[tuple[str, MeProjectInfo]]``) — for the raw ``/me`` shape
        with extra fields (``has_workspaces``, ``domain``, ``type``, ...),
        call ``self._me_svc.list_projects()`` directly from internal code.

        Args:
            refresh: When True, bypass the on-disk and in-memory ``/me``
                caches and refetch from the API. Default False uses the
                24h cache.

        Returns:
            List of :class:`Project` records sorted by name.

        Raises:
            ConfigError: If credentials lack /me access.

        Example:
            ```python
            ws = Workspace()
            for project in ws.projects():
                ws.use(project=project.id)
                print(project.id, project.name, len(ws.events()))
            ```
        """
        if refresh:
            self._me_svc.fetch(force_refresh=True)
        return [
            _Project(
                id=pid,
                name=info.name,
                organization_id=info.organization_id,
                timezone=info.timezone,
            )
            for pid, info in self._me_svc.list_projects()
        ]

    def workspaces(
        self,
        *,
        project_id: str | None = None,
        refresh: bool = False,
    ) -> list[_WorkspaceRef]:
        """List workspaces for a project via the /me API (FR-036).

        Returns workspaces from the cached /me response, sorted by name.
        Defaults to the current project if ``project_id`` is not provided.

        Replaces the deprecated ``discover_workspaces()`` (which returned
        ``list[MeWorkspaceInfo]``) — for the raw ``/me`` shape with extra
        fields (``is_global``, ``is_restricted``, ``description``, ...),
        call ``self._me_svc.list_workspaces(project_id=)`` directly from
        internal code.

        Args:
            project_id: Project ID to list workspaces for. Defaults to
                the current project.
            refresh: When True, bypass the on-disk and in-memory ``/me``
                caches and refetch from the API. Default False uses the
                24h cache. Mirrors :meth:`projects(refresh=)` (FR-047).

        Returns:
            List of :class:`WorkspaceRef` records sorted by name.

        Raises:
            ConfigError: If credentials lack /me access.

        Example:
            ```python
            ws = Workspace()
            for workspace in ws.workspaces():
                print(workspace.id, workspace.name, workspace.is_default)
            ```
        """
        if refresh:
            self._me_svc.fetch(force_refresh=True)
        pid = project_id
        if pid is None:
            pid = self._session.project.id
        return [
            _WorkspaceRef(id=info.id, name=info.name, is_default=info.is_default)
            for info in self._me_svc.list_workspaces(project_id=pid)
        ]

    @property
    def _discovery_service(self) -> DiscoveryService:
        """Get or create discovery service (lazy initialization)."""
        if self._discovery is None:
            self._discovery = DiscoveryService(self._require_api_client())
        return self._discovery

    @property
    def _live_query_service(self) -> LiveQueryService:
        """Get or create live query service (lazy initialization)."""
        if self._live_query is None:
            self._live_query = LiveQueryService(self._require_api_client())
        return self._live_query

    @property
    def _replays_service(self) -> ReplaysService:
        """Get or create the session-replay service (044, lazy initialization).

        Constructed on first access with the bound :meth:`query` so
        :meth:`ReplaysService.discover` and :meth:`ReplaysService.events_for`
        can issue Insights queries without taking a hard dependency on
        :class:`Workspace`.
        """
        if self._replays_svc is None:
            self._replays_svc = ReplaysService(
                self._require_api_client(),
                query_fn=self.query,
            )
        return self._replays_svc

    # =========================================================================
    # DISCOVERY METHODS
    # =========================================================================

    def events(
        self,
        *,
        limit: int | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[str]:
        """List event names in the Mixpanel project.

        Defaults to the widest window the underlying
        ``/events/names`` endpoint will accept: ``limit=5000`` (the
        server-side ceiling), ``from_date=2000-01-01`` (the API's
        earliest accepted year — pre-2000 values come back as
        ``"invalid date, bad year"``), and ``to_date`` set to today.
        The endpoint is gated by the per-project
        ``max_data_history_days`` feature; if the wide ``from_date``
        is rejected (HTTP 403, "Date range exceeds N days into the
        past"), the call automatically retries with ``today - N days``.

        Note that this method reflects events seen during the queried
        window — it is not the schema registry. Events that were
        registered in Lexicon but never fired in the window are
        absent. For the full registered schema, use the Lexicon
        endpoints (e.g. :meth:`get_event_definitions`).

        Results are cached per ``(limit, from_date, to_date)`` triple
        for the lifetime of the Workspace.

        Args:
            limit: Maximum events to return. Defaults to the
                server-side ceiling (5000).
            from_date: ``YYYY-MM-DD`` lower bound. Defaults to
                ``2000-01-01`` and falls back to the project's
                ``max_data_history_days`` ceiling on rejection.
            to_date: ``YYYY-MM-DD`` upper bound. Defaults to today.

        Returns:
            Alphabetically sorted list of event names.

        Raises:
            ConfigError: If API credentials not available.
            AuthenticationError: If credentials are invalid.
            QueryError: 403 errors unrelated to date-range gating, or
                any other 4xx the ``/events/names`` endpoint emits.
        """
        return self._discovery_service.list_events(
            limit=limit,
            from_date=from_date,
            to_date=to_date,
        )

    def properties(self, event: str) -> list[str]:
        """List the property names of an event that this account can query.

        Results are cached per event for the lifetime of the Workspace.

        When the account cannot read classified data, the classified
        properties are left out, because a query on one of them fails. A
        ``UserWarning`` then names the left-out properties (also on a cached
        call). An account with access to classified data gets every property.

        Args:
            event: Event name to get properties for.

        Returns:
            Alphabetically sorted list of property names.

        Raises:
            ConfigError: If API credentials not available.
            EventNotFoundError: The server rejected the event name (400).
                The error lists similar names. An event that the project
                does not track is not rejected. The call returns an empty
                list for it.

        Example:
            ```python
            ws = Workspace()
            names = ws.properties("Purchase")
            # ["amount", "plan"]; a UserWarning names any classified ones
            ```
        """
        return self._discovery_service.list_properties(event)

    def property_values(
        self,
        property_name: str,
        *,
        event: str | None = None,
        limit: int = 100,
    ) -> list[str]:
        """Get sample values for a property.

        Results are cached per (property, event, limit) for the lifetime of the Workspace.

        Args:
            property_name: Property to get values for.
            event: Optional event to filter by.
            limit: Maximum number of values to return.

        Returns:
            List of sample property values as strings.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._discovery_service.list_property_values(
            property_name, event=event, limit=limit
        )

    def subproperties(
        self,
        property_name: str,
        *,
        event: str | None = None,
        sample_size: int = 50,
    ) -> list[SubPropertyInfo]:
        """List inferred subproperties of a list-of-object event property.

        Samples values via :meth:`property_values`, parses each as JSON,
        and returns one :class:`SubPropertyInfo` per discovered scalar
        subproperty. Designed for properties like ``cart`` whose values
        are objects with subkeys (``Brand``, ``Category``, ``Price``,
        ``Item ID``). The returned ``name`` and ``type`` plug directly
        into :meth:`GroupBy.list_item` and :meth:`Filter.list_contains`.

        Scope: only **scalar** subproperty values (string / number /
        boolean / ISO datetime string) are reported. Subproperties whose
        values are themselves dicts or lists are silently skipped — they
        cannot be used by ``GroupBy.list_item`` or
        ``Filter.list_contains`` anyway.

        Args:
            property_name: Top-level list-of-object property name (e.g.
                ``"cart"``).
            event: Optional event name to scope the sample. Strongly
                recommended; without it the API may return values from
                across all events.
            sample_size: Number of raw values to sample. Default: 50.

        Returns:
            Alphabetically sorted list of :class:`SubPropertyInfo`.
            Empty list if no parseable dict values were found.

        Raises:
            ConfigError: If API credentials cannot be resolved.
            AuthenticationError: If credentials are configured but
                rejected by Mixpanel.

        Warns:
            UserWarning: When a subproperty has values of mixed scalar
                types across rows (collapses to ``"string"``); when a
                sub-key is observed with both scalar and nested-object
                shapes (reports the scalar form); or when a sub-key
                is observed but all sampled values were ``null``
                (excluded from output).

        Example:
            ```python
            for sp in ws.subproperties("cart", event="Cart Viewed"):
                print(sp.name, sp.type, sp.sample_values)
            # Brand string ('nike', 'puma', 'h&m')
            # Category string ('hats', 'jeans')
            # Item ID number (35317, 35318)
            # Price number (51, 87, 102)
            ```
        """
        return self._discovery_service.list_subproperties(
            property_name, event=event, sample_size=sample_size
        )

    def funnels(self) -> list[FunnelInfo]:
        """List saved funnels in the Mixpanel project.

        Results are cached for the lifetime of the Workspace.

        Returns:
            List of FunnelInfo objects (funnel_id, name).

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._discovery_service.list_funnels()

    def cohorts(self) -> list[SavedCohort]:
        """List saved cohorts in the Mixpanel project.

        Results are cached for the lifetime of the Workspace.

        Returns:
            List of SavedCohort objects.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._discovery_service.list_cohorts()

    def list_bookmarks(
        self,
        bookmark_type: BookmarkType | None = None,
    ) -> list[BookmarkInfo]:
        """List all saved reports (bookmarks) in the project.

        Retrieves metadata for all saved Insights, Funnel, Retention, and
        Flows reports in the project.

        Args:
            bookmark_type: Optional filter by report type. Valid values are
                'insights', 'funnels', 'retention', 'flows', 'launch-analysis'.
                If None, returns all bookmark types.

        Returns:
            List of BookmarkInfo objects with report metadata.
            Empty list if no bookmarks exist.

        Raises:
            ConfigError: If API credentials not available.
            QueryError: Permission denied or invalid type parameter.
        """
        return self._discovery_service.list_bookmarks(bookmark_type=bookmark_type)

    def top_events(
        self,
        *,
        type: Literal["general", "average", "unique"] = "general",
        limit: int | None = None,
    ) -> list[TopEvent]:
        """Get today's most active events.

        This method is NOT cached (returns real-time data).

        Args:
            type: Counting method (general, average, unique).
            limit: Maximum number of events to return.

        Returns:
            List of TopEvent objects with ``event``, ``count``, and
            ``percent_change`` fields.

        Raises:
            ConfigError: If API credentials not available.

        Example:
            ```python
            top = ws.top_events(limit=10)
            for t in top:
                print(f"{t.event}: {t.count:,} ({t.percent_change:+.1%})")
            ```
        """
        return self._discovery_service.list_top_events(type=type, limit=limit)

    def clear_discovery_cache(self) -> None:
        """Clear cached discovery results.

        Subsequent discovery calls will fetch fresh data from the API.
        """
        if self._discovery is not None:
            self._discovery.clear_cache()

    # =========================================================================
    # LEXICON SCHEMA METHODS
    # =========================================================================

    def lexicon_schemas(
        self,
        *,
        entity_type: EntityType | None = None,
    ) -> list[LexiconSchema]:
        """List Lexicon schemas in the project.

        Retrieves documented event and profile property schemas from the
        Mixpanel Lexicon (data dictionary).

        Results are cached for the lifetime of the Workspace.

        Args:
            entity_type: Optional filter by type ("event" or "profile").
                If None, returns all schemas.

        Returns:
            Alphabetically sorted list of LexiconSchema objects.

        Raises:
            ConfigError: If API credentials not available.
            AuthenticationError: If credentials are invalid.

        Note:
            The Lexicon API has a strict 5 requests/minute rate limit.
            Caching helps avoid hitting this limit; call clear_discovery_cache()
            only when fresh data is needed.
        """
        return self._discovery_service.list_schemas(entity_type=entity_type)

    def lexicon_schema(
        self,
        entity_type: EntityType,
        name: str,
    ) -> LexiconSchema:
        """Get a single Lexicon schema by entity type and name.

        Retrieves a documented schema for a specific event or profile property
        from the Mixpanel Lexicon (data dictionary).

        Results are cached for the lifetime of the Workspace.

        Args:
            entity_type: Entity type ("event" or "profile").
            name: Entity name.

        Returns:
            LexiconSchema for the specified entity.

        Raises:
            ConfigError: If API credentials not available.
            AuthenticationError: If credentials are invalid.
            QueryError: If schema not found.

        Note:
            The Lexicon API has a strict 5 requests/minute rate limit.
            Caching helps avoid hitting this limit; call clear_discovery_cache()
            only when fresh data is needed.
        """
        return self._discovery_service.get_schema(entity_type, name)

    def schema_graph(
        self,
        *,
        include_density: bool = False,
        include_user_properties: bool = True,
        force_refresh: bool = False,
    ) -> SchemaGraphResult:
        """Gather the full Lexicon schema and event<->property relationships.

        Adapts the power-tools ``getSchema`` view: one call returns the project's
        event definitions, event properties, and user properties, plus the
        adjacency between events and the properties that appear on them. The
        adjacency comes from the query API's per-event properties gather, which
        tolerates large projects (the App API join it replaces timed out at the
        ~120s gateway deadline); on very large projects the gather can still
        take minutes. The result is a typed :class:`SchemaGraphResult` with
        DataFrame views (``events_df``, ``properties_df``,
        ``relationships_df``) and a ``to_graph()`` networkx export.

        Group properties are not gathered yet (headless has no data-groups
        listing to enumerate them).

        Results are cached for the lifetime of the Workspace.

        Args:
            include_density: Request the property-level density (``densityLocal``)
                the bulk call returns; it repeats onto each of a property's
                relationship edges and is ``None`` otherwise.
            include_user_properties: Also gather user properties.
            force_refresh: Bypass the cache and re-fetch.

        Returns:
            A :class:`SchemaGraphResult`.

        Raises:
            ConfigError: If API credentials are not available.
            AuthenticationError: If credentials are invalid.

        Example:
            ```python
            ws = Workspace()
            schema = ws.schema_graph()
            schema.properties_for_event("Purchase")
            schema.relationships_df.head()
            graph = schema.to_graph()
            ```
        """
        return self._discovery_service.get_schema_graph(
            include_density=include_density,
            include_user_properties=include_user_properties,
            force_refresh=force_refresh,
        )

    # =========================================================================
    # STREAMING METHODS
    # =========================================================================

    def stream_events(
        self,
        *,
        from_date: str,
        to_date: str,
        events: list[str] | None = None,
        where: str | None = None,
        limit: int | None = None,
        raw: bool = False,
    ) -> Iterator[dict[str, Any]]:
        """Stream events directly from Mixpanel API without storing.

        Yields events one at a time as they are received from the API.
        No database files or tables are created.

        Args:
            from_date: Start date inclusive (YYYY-MM-DD format).
            to_date: End date inclusive (YYYY-MM-DD format).
            events: Optional list of event names to filter. If None, all events returned.
            where: Optional Mixpanel filter expression (e.g., 'properties["country"]=="US"').
            limit: Optional maximum number of events to return (max 100000).
            raw: If True, return events in raw Mixpanel API format.
                 If False (default), return normalized format with datetime objects.

        Yields:
            dict[str, Any]: Event dictionaries in normalized or raw format.

        Raises:
            ConfigError: If API credentials are not available.
            AuthenticationError: If credentials are invalid.
            RateLimitError: Rate limit exceeded (429), when the retries run out
                or at once when ``Retry-After`` is longer than 60 seconds.
            QueryError: If filter expression is invalid.
            ValueError: If limit is outside valid range (1-100000).

        Example:
            ```python
            ws = Workspace()
            for event in ws.stream_events(from_date="2024-01-01", to_date="2024-01-31"):
                process(event)
            ws.close()
            ```

            With raw format:

            ```python
            for event in ws.stream_events(
                from_date="2024-01-01", to_date="2024-01-31", raw=True
            ):
                legacy_system.ingest(event)
            ```
        """
        # Validate limit early to avoid wasted API calls
        _validate_limit(limit)

        api_client = self._require_api_client()
        event_iterator = api_client.export_events(
            from_date=from_date,
            to_date=to_date,
            events=events,
            where=where,
            limit=limit,
        )

        if raw:
            yield from event_iterator
        else:
            for event in event_iterator:
                yield transform_event(event)

    def stream_profiles(
        self,
        *,
        where: str | None = None,
        cohort_id: str | None = None,
        output_properties: list[str] | None = None,
        raw: bool = False,
        distinct_id: str | None = None,
        distinct_ids: list[str] | None = None,
        group_id: str | None = None,
        behaviors: list[dict[str, Any]] | None = None,
        as_of_timestamp: int | None = None,
        include_all_users: bool = False,
    ) -> Iterator[dict[str, Any]]:
        """Stream user profiles directly from Mixpanel API without storing.

        Yields profiles one at a time as they are received from the API.
        No database files or tables are created.

        Args:
            where: Optional Mixpanel filter expression for profile properties.
            cohort_id: Optional cohort ID to filter by. Only profiles that are
                members of this cohort will be returned.
            output_properties: Optional list of property names to include in
                the response. If None, all properties are returned.
            raw: If True, return profiles in raw Mixpanel API format.
                 If False (default), return normalized format.
            distinct_id: Optional single user ID to fetch. Mutually exclusive
                with distinct_ids.
            distinct_ids: Optional list of user IDs to fetch. Mutually exclusive
                with distinct_id. Duplicates are automatically removed.
            group_id: Optional group type identifier (e.g., "companies") to fetch
                group profiles instead of user profiles.
            behaviors: Optional list of behavioral filters. Each dict should have
                'window' (e.g., "30d"), 'name' (identifier), and 'event_selectors'
                (list of {"event": "Name"}). Use with `where` parameter to filter,
                e.g., where='(behaviors["name"] > 0)'. Mutually exclusive with
                cohort_id.
            as_of_timestamp: Optional Unix timestamp to query profile state at
                a specific point in time. Must be in the past.
            include_all_users: If True, include all users and mark cohort membership.
                Only valid when cohort_id is provided.

        Yields:
            dict[str, Any]: Profile dictionaries in normalized or raw format.

        Raises:
            ConfigError: If API credentials are not available.
            AuthenticationError: If credentials are invalid.
            RateLimitError: Rate limit exceeded (429), when the retries run out
                or at once when ``Retry-After`` is longer than 60 seconds.
            ValueError: If mutually exclusive parameters are provided.

        Example:
            ```python
            ws = Workspace()
            for profile in ws.stream_profiles():
                sync_to_crm(profile)
            ws.close()
            ```

            Filter to premium users:

            ```python
            for profile in ws.stream_profiles(where='properties["plan"]=="premium"'):
                send_survey(profile)
            ```

            Filter by cohort and select specific properties:

            ```python
            for profile in ws.stream_profiles(
                cohort_id="12345",
                output_properties=["$email", "$name"]
            ):
                send_email(profile)
            ```

            Fetch specific users by ID:

            ```python
            for profile in ws.stream_profiles(distinct_ids=["user_1", "user_2"]):
                print(profile)
            ```

            Fetch group profiles:

            ```python
            for company in ws.stream_profiles(group_id="companies"):
                print(company)
            ```
        """
        api_client = self._require_api_client()
        profile_iterator = api_client.export_profiles(
            where=where,
            cohort_id=cohort_id,
            output_properties=output_properties,
            distinct_id=distinct_id,
            distinct_ids=distinct_ids,
            group_id=group_id,
            behaviors=behaviors,
            as_of_timestamp=as_of_timestamp,
            include_all_users=include_all_users,
        )

        if raw:
            yield from profile_iterator
        else:
            for profile in profile_iterator:
                yield transform_profile(profile)

    # =========================================================================
    # LIVE QUERY METHODS
    # =========================================================================

    def segmentation(
        self,
        event: str,
        *,
        from_date: str,
        to_date: str,
        on: str | None = None,
        unit: Literal["day", "week", "month"] = "day",
        where: str | None = None,
    ) -> SegmentationResult:
        """Run a segmentation query against Mixpanel API.

        Args:
            event: Event name to query.
            from_date: Start date (YYYY-MM-DD).
            to_date: End date (YYYY-MM-DD).
            on: Optional property to segment by.
            unit: Time unit for aggregation.
            where: Optional WHERE clause.

        Returns:
            SegmentationResult with time-series data.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._live_query_service.segmentation(
            event=event,
            from_date=from_date,
            to_date=to_date,
            on=on,
            unit=unit,
            where=where,
        )

    def funnel(
        self,
        funnel_id: int,
        *,
        from_date: str,
        to_date: str,
        unit: str | None = None,
        on: str | None = None,
    ) -> FunnelResult:
        """Run a funnel analysis query.

        Args:
            funnel_id: ID of saved funnel.
            from_date: Start date (YYYY-MM-DD).
            to_date: End date (YYYY-MM-DD).
            unit: Optional time unit.
            on: Optional property to segment by.

        Returns:
            FunnelResult with step conversion rates.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._live_query_service.funnel(
            funnel_id=funnel_id,
            from_date=from_date,
            to_date=to_date,
            unit=unit,
            on=on,
        )

    def retention(
        self,
        *,
        born_event: str,
        return_event: str,
        from_date: str,
        to_date: str,
        born_where: str | None = None,
        return_where: str | None = None,
        interval: int = 1,
        interval_count: int = 10,
        unit: Literal["day", "week", "month"] = "day",
    ) -> RetentionResult:
        """Run a retention analysis query.

        Args:
            born_event: Event that defines cohort entry.
            return_event: Event that defines return.
            from_date: Start date (YYYY-MM-DD).
            to_date: End date (YYYY-MM-DD).
            born_where: Optional filter for born event.
            return_where: Optional filter for return event.
            interval: Retention interval.
            interval_count: Number of intervals.
            unit: Time unit.

        Returns:
            RetentionResult with cohort retention data.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._live_query_service.retention(
            born_event=born_event,
            return_event=return_event,
            from_date=from_date,
            to_date=to_date,
            born_where=born_where,
            return_where=return_where,
            interval=interval,
            interval_count=interval_count,
            unit=unit,
        )

    def event_counts(
        self,
        events: list[str],
        *,
        from_date: str,
        to_date: str,
        type: Literal["general", "unique", "average"] = "general",
        unit: Literal["day", "week", "month"] = "day",
    ) -> EventCountsResult:
        """Get event counts for multiple events.

        Args:
            events: List of event names.
            from_date: Start date (YYYY-MM-DD).
            to_date: End date (YYYY-MM-DD).
            type: Counting method.
            unit: Time unit.

        Returns:
            EventCountsResult with time-series per event.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._live_query_service.event_counts(
            events=events,
            from_date=from_date,
            to_date=to_date,
            type=type,
            unit=unit,
        )

    def property_counts(
        self,
        event: str,
        property_name: str,
        *,
        from_date: str,
        to_date: str,
        type: Literal["general", "unique", "average"] = "general",
        unit: Literal["day", "week", "month"] = "day",
        values: list[str] | None = None,
        limit: int | None = None,
    ) -> PropertyCountsResult:
        """Get event counts broken down by property values.

        Args:
            event: Event name.
            property_name: Property to break down by.
            from_date: Start date (YYYY-MM-DD).
            to_date: End date (YYYY-MM-DD).
            type: Counting method.
            unit: Time unit.
            values: Optional list of property values to include.
            limit: Maximum number of property values.

        Returns:
            PropertyCountsResult with time-series per property value.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._live_query_service.property_counts(
            event=event,
            property_name=property_name,
            from_date=from_date,
            to_date=to_date,
            type=type,
            unit=unit,
            values=values,
            limit=limit,
        )

    def activity_feed(
        self,
        distinct_ids: list[str],
        *,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int | None = None,
        include_events: list[str] | None = None,
        exclude_events: list[str] | None = None,
        sentinel_event: dict[str, Any] | None = None,
        paging_window: int | None = None,
        search: str | None = None,
        search_properties: list[dict[str, Any]] | None = None,
        use_custom_events: bool = False,
    ) -> ActivityFeedResult:
        """Get activity feed for specific users.

        Returns a user's events sorted chronologically (oldest-first within a
        page). When ``limit`` is set, the most recent events come first; use the
        ``sentinel_event`` cursor (carried on the result) to page backward to
        older events. Backed by the stream/bookmark endpoint; also filterable by
        event name or full-text search.

        Args:
            distinct_ids: List of user identifiers.
            from_date: Optional start date filter (``YYYY-MM-DD``). When both
                dates are omitted, defaults to the last 30 days.
            to_date: Optional end date filter (``YYYY-MM-DD``).
            limit: Optional max events to return (server ceiling 15000).
            include_events: Optional event names to include; mutually exclusive
                with ``exclude_events``.
            exclude_events: Optional event names to exclude; mutually exclusive
                with ``include_events``.
            sentinel_event: Optional pagination cursor from a prior result's
                ``sentinel_event``; pass it back to fetch the next page.
            paging_window: Optional days (<= 30) bounding each page's scan window.
            search: Optional full-text search string applied to events.
            search_properties: Optional property descriptors to restrict the
                ``search`` to (each a ``{"value", "resourceType"}`` dict).
            use_custom_events: When ``True``, label matching custom events in
                raw results.

        Returns:
            ActivityFeedResult with user events plus a ``sentinel_event`` cursor
            (``None`` when there are no further pages).

        Raises:
            ConfigError: If API credentials not available.
            QueryError: If both ``include_events`` and ``exclude_events`` are
                given.

        Example:
            ```python
            page = ws.activity_feed(
                ["u1"], from_date="2026-05-01", to_date="2026-06-01"
            )
            while page.sentinel_event:
                page = ws.activity_feed(
                    ["u1"],
                    from_date="2026-05-01",
                    to_date="2026-06-01",
                    sentinel_event=page.sentinel_event,
                )
            ```
        """
        return self._live_query_service.activity_feed(
            distinct_ids=distinct_ids,
            from_date=from_date,
            to_date=to_date,
            limit=limit,
            include_events=include_events,
            exclude_events=exclude_events,
            sentinel_event=sentinel_event,
            paging_window=paging_window,
            search=search,
            search_properties=search_properties,
            use_custom_events=use_custom_events,
        )

    def query_saved_report(
        self,
        bookmark_id: int,
        *,
        bookmark_type: Literal[
            "insights", "funnels", "retention", "flows"
        ] = "insights",
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> SavedReportResult:
        """Query a saved report by bookmark type.

        Routes to the appropriate Mixpanel API endpoint based on bookmark_type
        and returns the normalized result.

        Args:
            bookmark_id: ID of saved report (from list_bookmarks or Mixpanel URL).
            bookmark_type: Type of bookmark to query. Determines which API endpoint
                is called. Defaults to 'insights'.
            from_date: Start date (YYYY-MM-DD). Required for funnels, optional otherwise.
            to_date: End date (YYYY-MM-DD). Required for funnels, optional otherwise.

        Returns:
            SavedReportResult with report data and report_type property.

        Raises:
            ConfigError: If API credentials not available.
            QueryError: If bookmark_id is invalid or report not found.
        """
        return self._live_query_service.query_saved_report(
            bookmark_id=bookmark_id,
            bookmark_type=bookmark_type,
            from_date=from_date,
            to_date=to_date,
        )

    def query_saved_flows(self, bookmark_id: int) -> FlowsResult:
        """Query a saved Flows report.

        Executes a saved Flows report by its bookmark ID, returning
        step data, breakdowns, and conversion rates.

        Args:
            bookmark_id: ID of saved flows report (from list_bookmarks or Mixpanel URL).

        Returns:
            FlowsResult with steps, breakdowns, and conversion rate.

        Raises:
            ConfigError: If API credentials not available.
            QueryError: If bookmark_id is invalid or report not found.
        """
        return self._live_query_service.query_saved_flows(bookmark_id=bookmark_id)

    def frequency(
        self,
        *,
        from_date: str,
        to_date: str,
        unit: Literal["day", "week", "month"] = "day",
        addiction_unit: Literal["hour", "day"] = "hour",
        event: str | None = None,
        where: str | None = None,
    ) -> FrequencyResult:
        """Analyze event frequency distribution.

        Args:
            from_date: Start date (YYYY-MM-DD).
            to_date: End date (YYYY-MM-DD).
            unit: Overall time unit.
            addiction_unit: Measurement granularity.
            event: Optional event filter.
            where: Optional WHERE clause.

        Returns:
            FrequencyResult with frequency distribution.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._live_query_service.frequency(
            from_date=from_date,
            to_date=to_date,
            unit=unit,
            addiction_unit=addiction_unit,
            event=event,
            where=where,
        )

    def segmentation_numeric(
        self,
        event: str,
        *,
        from_date: str,
        to_date: str,
        on: str,
        unit: Literal["hour", "day"] = "day",
        where: str | None = None,
        type: Literal["general", "unique", "average"] = "general",
    ) -> NumericBucketResult:
        """Bucket events by numeric property ranges.

        Args:
            event: Event name.
            from_date: Start date.
            to_date: End date.
            on: Numeric property expression.
            unit: Time unit.
            where: Optional filter.
            type: Counting method.

        Returns:
            NumericBucketResult with bucketed data.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._live_query_service.segmentation_numeric(
            event=event,
            from_date=from_date,
            to_date=to_date,
            on=on,
            unit=unit,
            where=where,
            type=type,
        )

    def segmentation_sum(
        self,
        event: str,
        *,
        from_date: str,
        to_date: str,
        on: str,
        unit: Literal["hour", "day"] = "day",
        where: str | None = None,
    ) -> NumericSumResult:
        """Calculate sum of numeric property over time.

        Args:
            event: Event name.
            from_date: Start date.
            to_date: End date.
            on: Numeric property expression.
            unit: Time unit.
            where: Optional filter.

        Returns:
            NumericSumResult with sum values per period.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._live_query_service.segmentation_sum(
            event=event,
            from_date=from_date,
            to_date=to_date,
            on=on,
            unit=unit,
            where=where,
        )

    def segmentation_average(
        self,
        event: str,
        *,
        from_date: str,
        to_date: str,
        on: str,
        unit: Literal["hour", "day"] = "day",
        where: str | None = None,
    ) -> NumericAverageResult:
        """Calculate average of numeric property over time.

        Args:
            event: Event name.
            from_date: Start date.
            to_date: End date.
            on: Numeric property expression.
            unit: Time unit.
            where: Optional filter.

        Returns:
            NumericAverageResult with average values per period.

        Raises:
            ConfigError: If API credentials not available.
        """
        return self._live_query_service.segmentation_average(
            event=event,
            from_date=from_date,
            to_date=to_date,
            on=on,
            unit=unit,
            where=where,
        )

    # =========================================================================
    # INSIGHTS QUERY API (Phase 029)
    # =========================================================================

    def _build_query_params(
        self,
        *,
        events: Sequence[
            str | Metric | CohortMetric | FunnelMetric | RetentionMetric | MetricRef
        ],
        math: MathType,
        math_property: str | None,
        per_user: PerUserAggregation | None,
        percentile_value: int | float | None = None,
        from_date: str | None,
        to_date: str | None,
        last: int,
        unit: QueryTimeUnit,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | FrequencyBreakdown
        | list[str | GroupBy | CohortBreakdown | FrequencyBreakdown]
        | None,
        where: Filter | FrequencyFilter | list[Filter | FrequencyFilter] | None,
        formulas: Sequence[Formula],
        rolling: int | None,
        cumulative: bool,
        mode: str,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Build bookmark params dict from typed arguments.

        Generates the complete bookmark JSON structure expected by
        the Mixpanel insights query API.

        Args:
            events: Event names, Metric, CohortMetric, and MetricRef objects.
            math: Top-level aggregation function.
            math_property: Property for property-based math.
            per_user: Per-user pre-aggregation.
            from_date: Start date (YYYY-MM-DD).
            to_date: End date (YYYY-MM-DD).
            last: Relative date range in days.
            unit: Time unit (hour, day, week, month, quarter).
            group_by: Breakdown specification.
            where: Filter conditions.
            formulas: Formula objects to append.
            rolling: Rolling window size.
            cumulative: Cumulative analysis mode.
            mode: Result mode (timeseries, total, table).
            time_comparison: Optional period-over-period comparison.
                Adds ``timeComparison`` to ``displayOptions``.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.

        Returns:
            Bookmark params dict ready for insights query API.
        """
        # --- Build sections.show[] ---
        show = build_show_section(
            events,
            math=math,
            math_property=math_property,
            per_user=per_user,
            percentile_value=percentile_value,
            formulas=formulas,
        )

        # --- Build sections.time (array) ---
        time_section = build_time_section(
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
        )

        # --- Build sections.filter[] ---
        filter_section = build_filter_section(where)

        # --- Build sections.group[] ---
        group_section = build_group_section(group_by, data_group_id=data_group_id)

        # --- Build displayOptions ---
        chart_type_map = {
            "timeseries": "line",
            "total": "bar",
            "table": "table",
        }
        analysis = "linear"
        display_options: dict[str, Any] = {
            "chartType": chart_type_map.get(mode, "line"),
            "analysis": analysis,
        }
        if rolling is not None:
            display_options["analysis"] = "rolling"
            display_options["rollingWindowSize"] = rolling
        elif cumulative:
            display_options["analysis"] = "cumulative"

        if time_comparison is not None:
            display_options["timeComparison"] = build_time_comparison(time_comparison)

        # --- Assemble bookmark params ---
        sections: dict[str, Any] = {
            "show": show,
            "time": time_section,
            "filter": filter_section,
            "group": group_section,
        }
        if data_group_id is not None:
            # Contract: the Sections model has no `dataGroupId` key — the
            # sections-level spelling is `globalDataGroupId: string | null`.
            sections["globalDataGroupId"] = str(data_group_id)

        return {
            "sections": sections,
            "displayOptions": display_options,
        }

    def query(
        self,
        events: str
        | Metric
        | CohortMetric
        | FunnelMetric
        | RetentionMetric
        | MetricRef
        | SavedMetric
        | Formula
        | Sequence[
            str
            | Metric
            | CohortMetric
            | FunnelMetric
            | RetentionMetric
            | MetricRef
            | SavedMetric
            | Formula
        ],
        *,
        from_date: str | None = None,
        to_date: str | None = None,
        last: int = 30,
        unit: QueryTimeUnit = "day",
        math: MathType = "total",
        math_property: str | None = None,
        per_user: PerUserAggregation | None = None,
        percentile_value: int | float | None = None,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | FrequencyBreakdown
        | list[str | GroupBy | CohortBreakdown | FrequencyBreakdown]
        | None = None,
        where: Filter | FrequencyFilter | list[Filter | FrequencyFilter] | None = None,
        formula: str | None = None,
        formula_label: str | None = None,
        rolling: int | None = None,
        cumulative: bool = False,
        mode: Literal["timeseries", "total", "table"] = "timeseries",
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
        limit: int | None = None,
    ) -> QueryResult:
        """Run a typed insights query against the Mixpanel API.

        Generates bookmark params from keyword arguments, POSTs them inline
        to ``/api/query/insights``, and returns a structured QueryResult
        with lazy DataFrame conversion.

        Args:
            events: Event name(s) to query. Accepts a single string,
                a Metric object, a CohortMetric object, a FunnelMetric,
                a RetentionMetric, a MetricRef or a SavedMetric (from
                ``list_metrics`` or ``get_metric``), a Formula object, or
                a sequence mixing them. Formula objects in the list are
                extracted and appended as formula show clauses. A Formula
                with its own operands (``metrics=``) can be the only
                item. A Metric can count a custom event or more than one
                event as one series. ``math``, ``math_property``, and
                ``per_user`` apply to plain strings only: a CohortMetric
                always counts unique users (CM3), and a saved metric keeps
                its saved definition except for its own overrides. The
                params keep each saved metric as a reference, so the
                server expands the saved definition at query time.
            from_date: Start date (YYYY-MM-DD). If set, overrides ``last``.
            to_date: End date (YYYY-MM-DD). Requires ``from_date``.
            last: Relative time range in days. Default: 30.
                Ignored if ``from_date`` is set.
            unit: Time aggregation unit. Default: ``"day"``.
            math: Aggregation function for plain-string events.
                Default: ``"total"``.
            math_property: Property name for property-based math
                (average, sum, percentiles).
            per_user: Per-user pre-aggregation (average, total, min, max).
            percentile_value: Custom percentile value (e.g. 95 for p95).
                Required when ``math="percentile"``. Maps to ``percentile``
                in bookmark measurement. Ignored for other math types.
            group_by: Break down results by property or cohort membership.
                Accepts a string, ``GroupBy``, ``CohortBreakdown``, or
                list of any mix.
            where: Filter results by conditions. Accepts a Filter, a
                FrequencyFilter, or a list mixing both. A
                ``FrequencyFilter`` threshold is evaluated per time
                bucket (``unit``), not over the whole date range: with
                the default ``unit="day"`` it keeps only users who reach
                the count within a single day, and an empty series is the
                expected result when nobody does. Choose the ``unit`` that
                matches the period you mean (``"day"`` for "N times in a
                day", ``"month"`` for "N times in a month");
                ``unit="month"`` over a multi-month range still yields one
                threshold per month, and "over the whole period" needs a
                date range that fits inside one bucket. See
                ``FrequencyFilter``.
            formula: Formula expression referencing events by position
                (A, B, C...). Requires 2+ events. Cannot be combined
                with Formula objects in ``events``.
            formula_label: Display label for formula result.
            rolling: Rolling window size in periods.
                Mutually exclusive with ``cumulative``.
            cumulative: Enable cumulative analysis mode.
                Mutually exclusive with ``rolling``.
            mode: Result shape. ``"timeseries"`` returns per-period data,
                ``"total"`` returns a single aggregate, ``"table"`` returns
                tabular data. Default: ``"timeseries"``.
            time_comparison: Optional period-over-period comparison.
                Use ``TimeComparison.relative("month")`` for previous
                month, ``TimeComparison.absolute_start("2026-01-01")``
                for a fixed start date, etc. Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Scopes the query to a specific data group.
                Default: ``None``.
            limit: Segments to return, 1 to 50000. Default ``None`` keeps
                the 3000 the Mixpanel UI uses. Raise it for a
                high-cardinality breakdown, and check
                ``result.meta["is_segmentation_limit_hit"]`` to see whether
                the answer was still truncated.

        Returns:
            QueryResult with series data, DataFrame, and metadata.

        Raises:
            ValueError: If arguments violate validation rules.
            ParamValidationError: ``events`` holds a ``WarehouseMetric``,
                which defines a saved warehouse metric and is not a query
                value (``MR3_WAREHOUSE_INLINE``); query it by reference.
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials.
            QueryError: Invalid query parameters.
            RateLimitError: Rate limit exceeded.

        Example:
            ```python
            ws = Workspace()

            # Simple event query
            result = ws.query("Login")
            print(result.df.head())

            # With aggregation and time range
            result = ws.query("Login", math="unique", last=7, unit="day")

            # Multi-event with formula (top-level parameter)
            result = ws.query(
                [Metric("Signup", math="unique"), Metric("Purchase", math="unique")],
                formula="(B / A) * 100",
                formula_label="Conversion Rate",
            )

            # Multi-event with formula (Formula in list)
            result = ws.query(
                [Metric("Signup", math="unique"),
                 Metric("Purchase", math="unique"),
                 Formula("(B / A) * 100", label="Conversion Rate")],
            )

            # A saved metric by id, with a report-level override
            result = ws.query(MetricRef(88999, segment_method="first"))
            ```
        """
        params = self._resolve_and_build_params(
            events=events,
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            math=math,
            math_property=math_property,
            per_user=per_user,
            percentile_value=percentile_value,
            group_by=group_by,
            where=where,
            formula=formula,
            formula_label=formula_label,
            rolling=rolling,
            cumulative=cumulative,
            mode=mode,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

        return self._live_query_service.query(
            bookmark_params=params,
            project_id=int(self._session.project.id),
            limit=limit,
        )

    def run_params(
        self,
        params: dict[str, Any],
        *,
        limit: int | None = None,
        workspace_id: int | None = None,
    ) -> QueryResult:
        """Run pre-built insights bookmark params against the Mixpanel API.

        The execution half of :meth:`build_params`. Use it when the params
        need editing before they run, or when they express something the
        typed builders do not cover, such as a lookup-table join breakdown.

        Args:
            params: Bookmark params dict, normally from
                :meth:`build_params`. Sent as the request ``bookmark``.
            limit: Segments to return, 1 to 50000. Default ``None`` keeps
                the 3000 the Mixpanel UI uses.
            workspace_id: Optional data view to run under. Wins over the
                pinned session workspace.

        Returns:
            QueryResult with series data, DataFrame, and metadata.

        Raises:
            ValueError: ``limit`` is not an integer from 1 to 50000.
            AuthenticationError: Invalid credentials.
            QueryError: Invalid bookmark params.
            RateLimitError: Rate limit exceeded.

        Example:
            ```python
            params = ws.build_params("Login", group_by="$city", last=7)
            params["sections"]["filter"] = my_custom_filter
            result = ws.run_params(params, limit=50_000)
            ```
        """
        return self._live_query_service.query(
            bookmark_params=params,
            project_id=int(self._session.project.id),
            limit=limit,
            workspace_id=workspace_id,
        )

    def build_params(
        self,
        events: str
        | Metric
        | CohortMetric
        | FunnelMetric
        | RetentionMetric
        | MetricRef
        | SavedMetric
        | Formula
        | Sequence[
            str
            | Metric
            | CohortMetric
            | FunnelMetric
            | RetentionMetric
            | MetricRef
            | SavedMetric
            | Formula
        ],
        *,
        from_date: str | None = None,
        to_date: str | None = None,
        last: int = 30,
        unit: QueryTimeUnit = "day",
        math: MathType = "total",
        math_property: str | None = None,
        per_user: PerUserAggregation | None = None,
        percentile_value: int | float | None = None,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | FrequencyBreakdown
        | list[str | GroupBy | CohortBreakdown | FrequencyBreakdown]
        | None = None,
        where: Filter | FrequencyFilter | list[Filter | FrequencyFilter] | None = None,
        formula: str | None = None,
        formula_label: str | None = None,
        rolling: int | None = None,
        cumulative: bool = False,
        mode: Literal["timeseries", "total", "table"] = "timeseries",
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Build validated bookmark params without executing the API call.

        Has the same signature as :meth:`query` but returns the generated
        bookmark params dict instead of querying the Mixpanel API. Useful
        for debugging, inspecting generated JSON, persisting via
        :meth:`create_bookmark`, or testing.

        Args:
            events: Event name(s) to query. Accepts a single string,
                a ``Metric``, ``CohortMetric``, ``FunnelMetric``,
                ``RetentionMetric``, ``MetricRef``, ``SavedMetric``,
                ``Formula``, or a sequence mixing them. A ``Formula`` with
                its own operands can be the only item. A ``MetricRef`` or
                ``SavedMetric`` stays a reference in the params
                (``{"type", "id", "overrides"}``), so a report built from
                them follows the saved metric.
            from_date: Start date (YYYY-MM-DD). If set, overrides ``last``.
            to_date: End date (YYYY-MM-DD). Requires ``from_date``.
            last: Relative time range in days. Default: 30.
            unit: Time aggregation unit. Default: ``"day"``.
            math: Aggregation function for plain-string events.
                Default: ``"total"``.
            math_property: Property name for property-based math.
            per_user: Per-user pre-aggregation.
            percentile_value: Custom percentile value (e.g. 95).
                Required when ``math="percentile"``.
            group_by: Break down results by property or cohort membership.
                Accepts a string, ``GroupBy``, ``CohortBreakdown``, or
                list of any mix.
            where: Filter results by conditions. A ``FrequencyFilter``
                threshold is evaluated per ``unit`` bucket, not over the
                whole date range; see ``FrequencyFilter`` and ``query``.
            formula: Formula expression referencing events by position.
            formula_label: Display label for formula result.
            rolling: Rolling window size in periods.
            cumulative: Enable cumulative analysis mode.
            mode: Result shape. Default: ``"timeseries"``.
            time_comparison: Optional period-over-period comparison.
                Use ``TimeComparison.relative("month")`` for previous
                month, etc. Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Scopes the query to a specific data group.
                Default: ``None``.

        Returns:
            Bookmark params dict with ``sections`` and ``displayOptions``
            keys, ready for use with the insights API or
            :meth:`create_bookmark`.

        Raises:
            BookmarkValidationError: If arguments violate validation rules.
            ParamValidationError: ``events`` holds a ``WarehouseMetric``
                (``MR3_WAREHOUSE_INLINE``); query it by reference.

        Example:
            ```python
            ws = Workspace()

            # Inspect generated bookmark JSON
            params = ws.build_params("Login", math="unique", last=7)
            print(json.dumps(params, indent=2))

            # Save as a bookmark (dashboard_id required)
            ws.create_bookmark(CreateBookmarkParams(
                name="Daily Unique Logins",
                bookmark_type="insights",
                params=params,
                dashboard_id=12345,
            ))
            ```
        """
        return self._resolve_and_build_params(
            events=events,
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            math=math,
            math_property=math_property,
            per_user=per_user,
            percentile_value=percentile_value,
            group_by=group_by,
            where=where,
            formula=formula,
            formula_label=formula_label,
            rolling=rolling,
            cumulative=cumulative,
            mode=mode,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

    def _resolve_and_build_params(
        self,
        *,
        events: str
        | Metric
        | CohortMetric
        | FunnelMetric
        | RetentionMetric
        | MetricRef
        | SavedMetric
        | Formula
        | Sequence[
            str
            | Metric
            | CohortMetric
            | FunnelMetric
            | RetentionMetric
            | MetricRef
            | SavedMetric
            | Formula
        ],
        from_date: str | None,
        to_date: str | None,
        last: int,
        unit: QueryTimeUnit,
        math: MathType,
        math_property: str | None,
        per_user: PerUserAggregation | None,
        percentile_value: int | float | None = None,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | FrequencyBreakdown
        | list[str | GroupBy | CohortBreakdown | FrequencyBreakdown]
        | None = None,
        where: Filter | FrequencyFilter | list[Filter | FrequencyFilter] | None = None,
        formula: str | None = None,
        formula_label: str | None = None,
        rolling: int | None = None,
        cumulative: bool = False,
        mode: InsightsMode = "timeseries",
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Normalize, validate, and build bookmark params.

        Shared implementation for :meth:`query` and :meth:`build_params`.
        Handles type guards, event/formula normalization, argument
        validation (Layer 1), bookmark construction, and bookmark
        structure validation (Layer 2).

        Args:
            events: Raw events input (str, Metric, CohortMetric,
                MetricRef, SavedMetric, Formula, or sequence).
            from_date: Start date (YYYY-MM-DD) or None.
            to_date: End date (YYYY-MM-DD) or None.
            last: Relative time range in days.
            unit: Time aggregation unit.
            math: Aggregation function.
            math_property: Property for property-based math.
            per_user: Per-user pre-aggregation.
            percentile_value: Custom percentile value. Required when
                ``math="percentile"``. Maps to ``percentile`` in
                bookmark measurement JSON.
            group_by: Breakdown specification.
            where: Filter conditions.
            formula: Top-level formula expression.
            formula_label: Display label for formula.
            rolling: Rolling window size.
            cumulative: Cumulative analysis mode.
            mode: Result shape.
            time_comparison: Optional period-over-period comparison.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.

        Returns:
            Validated bookmark params dict.

        Raises:
            BookmarkValidationError: If validation fails at any layer.
            ParamValidationError: ``events`` holds a ``WarehouseMetric``
                (``MR3_WAREHOUSE_INLINE``).
        """
        # A WarehouseMetric defines a saved warehouse metric. The server runs
        # warehouse SQL only by saved id and ignores an inline query, so the
        # value is refused here with a pointer to the reference form.
        items = events if isinstance(events, (list, tuple)) else [events]
        if any(isinstance(item, WarehouseMetric) for item in items):
            raise ParamValidationError(
                "A WarehouseMetric defines a saved warehouse metric; it is not a "
                "query value, because the server runs warehouse SQL only by saved "
                "id. Save it with create_metric, then query "
                'MetricRef(id, type="warehouse") or the SavedMetric that '
                "create_metric returns.",
                code="MR3_WAREHOUSE_INLINE",
            )

        # Type guard: events must be an inline metric, a saved-metric
        # reference, a Formula, or a sequence thereof
        if not isinstance(
            events,
            (
                str,
                Metric,
                CohortMetric,
                FunnelMetric,
                RetentionMetric,
                MetricRef,
                SavedMetric,
                Formula,
                list,
                tuple,
            ),
        ):
            raise BookmarkValidationError(
                [
                    ValidationError(
                        path="events",
                        message=(
                            f"events must be a string, Metric, CohortMetric, "
                            f"FunnelMetric, RetentionMetric, MetricRef, "
                            f"SavedMetric, Formula, or sequence, got "
                            f"{type(events).__name__}"
                        ),
                        code="V21_INVALID_EVENT_TYPE",
                    )
                ]
            )

        # Type guard: where must be Filter, FrequencyFilter, or list
        if where is not None and not isinstance(where, (Filter, FrequencyFilter, list)):
            raise BookmarkValidationError(
                [
                    ValidationError(
                        path="where",
                        message=(
                            f"where must be a Filter, FrequencyFilter, or list, "
                            f"got {type(where).__name__}"
                        ),
                        code="V25_INVALID_FILTER_TYPE",
                    )
                ]
            )

        # Normalize events to sequence, separating Formula objects. A
        # SavedMetric becomes a MetricRef, so it stays a reference.
        events_list: list[
            str | Metric | CohortMetric | FunnelMetric | RetentionMetric | MetricRef
        ]
        formulas_from_list: list[Formula] = []
        if isinstance(events, SavedMetric):
            events_list = [events.to_ref()]
        elif isinstance(
            events,
            (str, Metric, CohortMetric, FunnelMetric, RetentionMetric, MetricRef),
        ):
            events_list = [events]
        elif isinstance(events, Formula):
            # A formula with its own operands needs no other metric.
            if events.metrics is None:
                raise BookmarkValidationError(
                    [
                        ValidationError(
                            path="events",
                            message="Formula cannot be the only item; provide event(s) too",
                            code="V0_NO_EVENTS",
                        )
                    ]
                )
            events_list = []
            formulas_from_list = [events]
        else:
            events_list = []
            for item in events:
                if isinstance(item, Formula):
                    formulas_from_list.append(item)
                elif isinstance(item, SavedMetric):
                    events_list.append(item.to_ref())
                else:
                    events_list.append(item)

        # Resolve formulas: can't use both approaches
        if formula is not None and formulas_from_list:
            raise BookmarkValidationError(
                [
                    ValidationError(
                        path="formula",
                        message=(
                            "Cannot combine top-level 'formula' parameter with "
                            "Formula objects in the events list; use one approach"
                        ),
                        code="V4_FORMULA_CONFLICT",
                    )
                ]
            )

        if formula is not None:
            resolved_formulas: Sequence[Formula] = [
                Formula(expression=formula, label=formula_label)
            ]
        else:
            resolved_formulas = formulas_from_list

        # Layer 1: Argument validation
        arg_errors = validate_query_args(
            events=events_list,
            math=math,
            math_property=math_property,
            per_user=per_user,
            percentile_value=percentile_value,
            from_date=from_date,
            to_date=to_date,
            last=last,
            has_formula=any(f.metrics is None for f in resolved_formulas),
            rolling=rolling,
            cumulative=cumulative,
            group_by=group_by,
            formulas=resolved_formulas,
            data_group_id=data_group_id,
            where=where,
        )
        # CP1-CP6: Custom property validation for where filters
        arg_errors.extend(_scan_custom_properties(where=where))
        if any(e.severity == "error" for e in arg_errors):
            raise BookmarkValidationError(arg_errors)
        for w in (e for e in arg_errors if e.severity == "warning"):
            logger.warning(
                "insights query validation warning: %s [%s]", w.message, w.code
            )

        # Build bookmark params
        params = self._build_query_params(
            events=events_list,
            math=math,
            math_property=math_property,
            per_user=per_user,
            percentile_value=percentile_value,
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            group_by=group_by,
            where=where,
            formulas=resolved_formulas,
            rolling=rolling,
            cumulative=cumulative,
            mode=mode,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

        # Layer 2: Bookmark structure validation
        bookmark_errors = validate_bookmark(params)
        if any(e.severity == "error" for e in bookmark_errors):
            raise BookmarkValidationError(bookmark_errors)

        return params

    # =========================================================================
    # Funnel Query (Phase 032)
    # =========================================================================

    def _build_funnel_params(
        self,
        *,
        steps: list[FunnelStep],
        conversion_window: int,
        conversion_window_unit: ConversionWindowUnit,
        order: FunnelOrder,
        math: FunnelMathType,
        math_property: str | None,
        from_date: str | None,
        to_date: str | None,
        last: int,
        unit: QueryTimeUnit,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None,
        where: Filter | list[Filter] | None,
        exclusions: list[Exclusion],
        holding_constant: list[HoldingConstant],
        mode: str,
        reentry_mode: FunnelReentryMode | None = None,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Build funnel bookmark params dict from typed arguments.

        Generates the complete bookmark JSON structure expected by
        the Mixpanel insights query API for funnel-type bookmarks.

        Args:
            steps: Normalized FunnelStep objects.
            conversion_window: Conversion window size.
            conversion_window_unit: Conversion window time unit.
            order: Funnel step ordering mode.
            math: Aggregation function.
            math_property: Numeric property name for property-aggregation
                math types (average, median, etc.), or None.
            from_date: Start date (YYYY-MM-DD) or None.
            to_date: End date (YYYY-MM-DD) or None.
            last: Relative date range in days.
            unit: Time granularity.
            group_by: Breakdown specification.
            where: Filter conditions.
            exclusions: Normalized Exclusion objects.
            holding_constant: Normalized HoldingConstant objects.
            mode: Display mode (steps, trends, table).
            reentry_mode: Funnel reentry mode controlling how users
                re-enter the funnel after conversion. Maps to
                ``funnelReentryMode`` in the behavior block.
                Default: ``None`` (omitted from bookmark).
            time_comparison: Optional period-over-period comparison.
                Adds ``timeComparison`` to ``displayOptions``.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.

        Returns:
            Bookmark params dict ready for insights query API.
        """
        # Build show clause
        behavior = build_funnel_behavior(
            steps=steps,
            conversion_window=conversion_window,
            conversion_window_unit=conversion_window_unit,
            order=order,
            exclusions=exclusions,
            holding_constant=holding_constant,
            reentry_mode=reentry_mode,
        )
        measurement = build_funnel_measurement(math=math, math_property=math_property)
        return self._assemble_funnel_params(
            assemble_metric_clause(behavior, measurement),
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            group_by=group_by,
            where=where,
            mode=mode,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

    def _assemble_funnel_params(
        self,
        show_clause: dict[str, Any],
        *,
        from_date: str | None,
        to_date: str | None,
        last: int,
        unit: QueryTimeUnit,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None,
        where: Filter | list[Filter] | None,
        mode: str,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Wrap a funnel metric clause in the full funnel bookmark params.

        Shared by the inline-steps path and the saved-behavior path, so both
        get the same sections and display options.

        Args:
            show_clause: The funnel metric show clause.
            from_date: Start date (YYYY-MM-DD) or None.
            to_date: End date (YYYY-MM-DD) or None.
            last: Relative date range in days.
            unit: Time granularity.
            group_by: Breakdown specification.
            where: Filter conditions.
            mode: Display mode (steps, trends, table).
            time_comparison: Optional period-over-period comparison.
                Adds ``timeComparison`` to ``displayOptions``.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.

        Returns:
            Bookmark params dict ready for insights query API.
        """
        show: list[dict[str, Any]] = [show_clause]

        # Build sections using shared builders
        time_section = build_time_section(
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
        )
        filter_section = patch_custom_property_filters_for_transform(
            build_filter_section(where)
        )
        group_section = build_group_section(group_by, data_group_id=data_group_id)

        # Chart type mapping
        chart_type_map = {
            "steps": "funnel-steps",
            "trends": "line",
            "table": "table",
        }

        display_options: dict[str, Any] = {
            "chartType": chart_type_map.get(mode, "funnel-steps"),
        }
        if time_comparison is not None:
            display_options["timeComparison"] = build_time_comparison(time_comparison)

        sections: dict[str, Any] = {
            "show": show,
            "time": time_section,
            "filter": filter_section,
            "group": group_section,
            "formula": [],
        }
        if data_group_id is not None:
            # Contract: the Sections model has no `dataGroupId` key — the
            # sections-level spelling is `globalDataGroupId: string | null`.
            sections["globalDataGroupId"] = str(data_group_id)

        return {
            "sections": sections,
            "displayOptions": display_options,
        }

    def _resolve_and_build_funnel_params(
        self,
        *,
        steps: list[str | FunnelStep] | BehaviorRef | SavedBehavior,
        conversion_window: int,
        conversion_window_unit: ConversionWindowUnit,
        order: FunnelOrder,
        math: FunnelMathType,
        math_property: str | None,
        from_date: str | None,
        to_date: str | None,
        last: int,
        unit: QueryTimeUnit,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None,
        where: Filter | list[Filter] | None,
        exclusions: list[str | Exclusion] | None,
        holding_constant: str | HoldingConstant | list[str | HoldingConstant] | None,
        mode: FunnelMode,
        reentry_mode: FunnelReentryMode | None = None,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Normalize, validate, and build funnel bookmark params.

        Shared implementation for :meth:`query_funnel` and
        :meth:`build_funnel_params`. Handles normalization of
        string shorthand to typed objects, argument validation
        (Layer 1), bookmark construction, and structure validation
        (Layer 2).

        Args:
            steps: Funnel step specs (strings or FunnelStep objects), or a
                BehaviorRef or SavedBehavior for a saved funnel behavior.
            conversion_window: Conversion window size.
            conversion_window_unit: Conversion window time unit.
            order: Funnel step ordering mode.
            math: Aggregation function.
            math_property: Numeric property name for property-aggregation
                math types, or None.
            from_date: Start date (YYYY-MM-DD) or None.
            to_date: End date (YYYY-MM-DD) or None.
            last: Relative date range in days.
            unit: Time granularity.
            group_by: Breakdown specification.
            where: Filter conditions.
            exclusions: Events to exclude, or None.
            holding_constant: Properties to hold constant, or None.
            mode: Display mode.
            reentry_mode: Funnel reentry mode controlling how users
                re-enter the funnel. Default: ``None`` (omitted).
            time_comparison: Optional period-over-period comparison.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.

        Returns:
            Validated bookmark params dict.

        Raises:
            BookmarkValidationError: If validation fails at any layer.
        """
        if isinstance(steps, SavedBehavior):
            steps = steps.to_ref()
        if isinstance(steps, BehaviorRef):
            changed_settings = [
                name
                for name, changed in (
                    (
                        "conversion_window",
                        conversion_window
                        != _FUNNEL_BEHAVIOR_DEFAULTS["conversion_window"],
                    ),
                    (
                        "conversion_window_unit",
                        conversion_window_unit
                        != _FUNNEL_BEHAVIOR_DEFAULTS["conversion_window_unit"],
                    ),
                    ("order", order != _FUNNEL_BEHAVIOR_DEFAULTS["order"]),
                    ("exclusions", bool(exclusions)),
                    ("holding_constant", bool(holding_constant)),
                    ("reentry_mode", reentry_mode is not None),
                )
                if changed
            ]
            arg_errors = validate_funnel_ref_args(
                behavior=steps,
                changed_settings=changed_settings,
                math=math,
                math_property=math_property,
                from_date=from_date,
                to_date=to_date,
                last=last,
                group_by=group_by,
                data_group_id=data_group_id,
            )
            arg_errors.extend(_scan_custom_properties(where=where))
            if any(e.severity == "error" for e in arg_errors):
                raise BookmarkValidationError(arg_errors)
            params = self._assemble_funnel_params(
                assemble_metric_clause(
                    build_behavior_ref(steps),
                    build_funnel_measurement(math=math, math_property=math_property),
                ),
                from_date=from_date,
                to_date=to_date,
                last=last,
                unit=unit,
                group_by=group_by,
                where=where,
                mode=mode,
                time_comparison=time_comparison,
                data_group_id=data_group_id,
            )
            bookmark_errors = validate_bookmark(params, bookmark_type="funnels")
            if any(e.severity == "error" for e in bookmark_errors):
                raise BookmarkValidationError(bookmark_errors)
            return params

        # Normalize steps: str → FunnelStep
        normalized_steps = [FunnelStep(s) if isinstance(s, str) else s for s in steps]

        # Normalize exclusions: str → Exclusion
        normalized_exclusions: list[Exclusion] = []
        if exclusions is not None:
            normalized_exclusions = [
                Exclusion(e) if isinstance(e, str) else e for e in exclusions
            ]

        # Normalize holding_constant: str → HoldingConstant
        normalized_hc: list[HoldingConstant] = []
        if holding_constant is not None:
            if isinstance(holding_constant, (str, HoldingConstant)):
                hc_list: list[str | HoldingConstant] = [holding_constant]
            else:
                hc_list = list(holding_constant)
            normalized_hc = [
                HoldingConstant(h) if isinstance(h, str) else h for h in hc_list
            ]

        # Layer 1: Argument validation
        arg_errors = validate_funnel_args(
            steps=normalized_steps,
            conversion_window=conversion_window,
            conversion_window_unit=conversion_window_unit,
            math=math,
            math_property=math_property,
            exclusions=normalized_exclusions if normalized_exclusions else None,
            holding_constant=normalized_hc if normalized_hc else None,
            from_date=from_date,
            to_date=to_date,
            last=last,
            group_by=group_by,
            reentry_mode=reentry_mode,
            data_group_id=data_group_id,
        )
        # CP1-CP6: Custom property validation for where filters
        arg_errors.extend(_scan_custom_properties(where=where))
        if any(e.severity == "error" for e in arg_errors):
            raise BookmarkValidationError(arg_errors)

        # Build bookmark params
        params = self._build_funnel_params(
            steps=normalized_steps,
            conversion_window=conversion_window,
            conversion_window_unit=conversion_window_unit,
            order=order,
            math=math,
            math_property=math_property,
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            group_by=group_by,
            where=where,
            exclusions=normalized_exclusions,
            holding_constant=normalized_hc,
            mode=mode,
            reentry_mode=reentry_mode,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

        # Layer 2: Bookmark structure validation
        bookmark_errors = validate_bookmark(params, bookmark_type="funnels")
        if any(e.severity == "error" for e in bookmark_errors):
            raise BookmarkValidationError(bookmark_errors)

        return params

    def query_funnel(
        self,
        steps: list[str | FunnelStep] | BehaviorRef | SavedBehavior,
        *,
        conversion_window: int = 14,
        conversion_window_unit: Literal[
            "second", "minute", "hour", "day", "week", "month", "session"
        ] = "day",
        order: Literal["loose", "any"] = "loose",
        from_date: str | None = None,
        to_date: str | None = None,
        last: int = 30,
        unit: QueryTimeUnit = "day",
        math: FunnelMathType = "conversion_rate_unique",
        math_property: str | None = None,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None = None,
        where: Filter | list[Filter] | None = None,
        exclusions: list[str | Exclusion] | None = None,
        holding_constant: (
            str | HoldingConstant | list[str | HoldingConstant] | None
        ) = None,
        mode: Literal["steps", "trends", "table"] = "steps",
        reentry_mode: FunnelReentryMode | None = None,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
        limit: int | None = None,
    ) -> FunnelQueryResult:
        """Run a typed funnel query against the Mixpanel API.

        Generates funnel bookmark params from keyword arguments, POSTs
        them inline to ``/api/query/insights``, and returns a structured
        FunnelQueryResult with lazy DataFrame conversion.

        Args:
            steps: Funnel step specifications. At least 2 required.
                Accepts event name strings or ``FunnelStep`` objects
                for per-step filters, labels, and ordering. A
                ``BehaviorRef`` or ``SavedBehavior`` for a saved funnel
                behavior replaces the list: the saved behavior sets the
                steps, the conversion window, the order, the exclusions,
                the held properties, and the reentry mode, so those
                arguments must keep their defaults
                (``F14_BEHAVIOR_REF_SETTINGS``).
            conversion_window: How long users have to complete the
                funnel. Default: 14.
            conversion_window_unit: Time unit for conversion window.
                Default: ``"day"``.
            order: Step ordering mode. ``"loose"`` requires steps in
                order but allows other events between. ``"any"`` allows
                steps in any order. Default: ``"loose"``.
            from_date: Start date (YYYY-MM-DD). If set, overrides
                ``last``.
            to_date: End date (YYYY-MM-DD). Requires ``from_date``.
            last: Relative time range in days. Default: 30.
            unit: Time aggregation unit. Default: ``"day"``.
            math: Funnel aggregation function. Default:
                ``"conversion_rate_unique"``.
            math_property: Numeric property name for property-aggregation
                math types (``"average"``, ``"median"``, ``"min"``,
                ``"max"``, ``"p25"``, ``"p75"``, ``"p90"``, ``"p99"``).
                Required when using those math types; must be ``None``
                for count/rate math types. Default: ``None``.
            group_by: Break down results by property or cohort
                membership. Accepts a string, ``GroupBy``,
                ``CohortBreakdown``, or list of any mix.
            where: Filter results by conditions.
            exclusions: Events to exclude between steps. Accepts
                event name strings or ``Exclusion`` objects.
            holding_constant: Properties to hold constant across
                steps. Accepts strings, ``HoldingConstant`` objects,
                or a list mixing both.
            mode: Result display mode. ``"steps"`` shows step-level
                data, ``"trends"`` shows conversion over time,
                ``"table"`` shows tabular breakdown. Default:
                ``"steps"``.
            reentry_mode: Funnel reentry mode controlling how users
                re-enter the funnel after conversion. One of
                ``"default"``, ``"basic"``, ``"aggressive"``, or
                ``"optimized"``. Default: ``None`` (server default).
            time_comparison: Optional period-over-period comparison.
                Use ``TimeComparison.relative("month")`` for previous
                month, etc. Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Scopes the query to a specific data group.
                Default: ``None``.
            limit: Segments to return, 1 to 50000. Default ``None`` keeps
                the 3000 the Mixpanel UI uses.

        Returns:
            FunnelQueryResult with step data, DataFrame, and metadata.

        Raises:
            ValueError: ``limit`` is not an integer from 1 to 50000.
            BookmarkValidationError: If arguments violate validation
                rules (before API call).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials.
            QueryError: Invalid query parameters.
            RateLimitError: Rate limit exceeded.

        Example:
            ```python
            ws = Workspace()

            # Simple two-step funnel
            result = ws.query_funnel(["Signup", "Purchase"])
            print(result.overall_conversion_rate)

            # Configured funnel
            result = ws.query_funnel(
                ["Signup", "Add to Cart", "Checkout", "Purchase"],
                conversion_window=7,
                order="loose",
                last=90,
            )
            print(result.df)

            # A saved funnel behavior by id
            result = ws.query_funnel(BehaviorRef(3120, "funnel"), last=90)
            ```
        """
        params = self._resolve_and_build_funnel_params(
            steps=steps,
            conversion_window=conversion_window,
            conversion_window_unit=conversion_window_unit,
            order=order,
            math=math,
            math_property=math_property,
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            group_by=group_by,
            where=where,
            exclusions=exclusions,
            holding_constant=holding_constant,
            mode=mode,
            reentry_mode=reentry_mode,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

        return self._live_query_service.query_funnel(
            bookmark_params=params,
            project_id=int(self._session.project.id),
            limit=limit,
        )

    def run_funnel_params(
        self,
        params: dict[str, Any],
        *,
        limit: int | None = None,
        workspace_id: int | None = None,
    ) -> FunnelQueryResult:
        """Run pre-built funnel bookmark params against the Mixpanel API.

        The execution half of :meth:`build_funnel_params`.

        Args:
            params: Funnel bookmark params dict, normally from
                :meth:`build_funnel_params`. Sent as the request
                ``bookmark``.
            limit: Segments to return, 1 to 50000. Default ``None`` keeps
                the 3000 the Mixpanel UI uses.
            workspace_id: Optional data view to run under. Wins over the
                pinned session workspace.

        Returns:
            FunnelQueryResult with step data, DataFrame, and metadata.

        Raises:
            ValueError: ``limit`` is not an integer from 1 to 50000.
            AuthenticationError: Invalid credentials.
            QueryError: Invalid bookmark params.
            RateLimitError: Rate limit exceeded.

        Example:
            ```python
            params = ws.build_funnel_params(["Signup", "Purchase"])
            result = ws.run_funnel_params(params, limit=50_000)
            ```
        """
        return self._live_query_service.query_funnel(
            bookmark_params=params,
            project_id=int(self._session.project.id),
            limit=limit,
            workspace_id=workspace_id,
        )

    def build_funnel_params(
        self,
        steps: list[str | FunnelStep] | BehaviorRef | SavedBehavior,
        *,
        conversion_window: int = 14,
        conversion_window_unit: Literal[
            "second", "minute", "hour", "day", "week", "month", "session"
        ] = "day",
        order: Literal["loose", "any"] = "loose",
        from_date: str | None = None,
        to_date: str | None = None,
        last: int = 30,
        unit: QueryTimeUnit = "day",
        math: FunnelMathType = "conversion_rate_unique",
        math_property: str | None = None,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None = None,
        where: Filter | list[Filter] | None = None,
        exclusions: list[str | Exclusion] | None = None,
        holding_constant: (
            str | HoldingConstant | list[str | HoldingConstant] | None
        ) = None,
        mode: Literal["steps", "trends", "table"] = "steps",
        reentry_mode: FunnelReentryMode | None = None,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Build validated funnel bookmark params without executing.

        Has the same signature as :meth:`query_funnel` but returns the
        generated bookmark params dict instead of querying the API.
        Useful for debugging, inspecting generated JSON, persisting
        via :meth:`create_bookmark`, or testing.

        Args:
            steps: Funnel step specifications. At least 2 required.
                A ``BehaviorRef`` or ``SavedBehavior`` for a saved funnel
                behavior replaces the list; see :meth:`query_funnel`.
            conversion_window: Conversion window size. Default: 14.
            conversion_window_unit: Time unit. Default: ``"day"``.
            order: Step ordering mode. Default: ``"loose"``.
            from_date: Start date (YYYY-MM-DD) or None.
            to_date: End date (YYYY-MM-DD) or None.
            last: Relative time range in days. Default: 30.
            unit: Time aggregation unit. Default: ``"day"``.
            math: Aggregation function. Default:
                ``"conversion_rate_unique"``.
            math_property: Numeric property name for property-aggregation
                math types. Required for ``"average"``, ``"median"``,
                etc. Default: ``None``.
            group_by: Break down results by property or cohort
                membership. Accepts a string, ``GroupBy``,
                ``CohortBreakdown``, or list of any mix.
            where: Filter results by conditions.
            exclusions: Events to exclude between steps.
            holding_constant: Properties to hold constant.
            mode: Display mode. Default: ``"steps"``.
            reentry_mode: Funnel reentry mode controlling how users
                re-enter the funnel after conversion. One of
                ``"default"``, ``"basic"``, ``"aggressive"``, or
                ``"optimized"``. Default: ``None`` (server default).
            time_comparison: Optional period-over-period comparison.
                Use ``TimeComparison.relative("month")`` for previous
                month, etc. Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Scopes the query to a specific data group.
                Default: ``None``.

        Returns:
            Bookmark params dict with ``sections`` and
            ``displayOptions`` keys.

        Raises:
            BookmarkValidationError: If arguments violate validation
                rules.

        Example:
            ```python
            ws = Workspace()

            # Inspect generated JSON
            params = ws.build_funnel_params(["Signup", "Purchase"])
            print(json.dumps(params, indent=2))

            # Save as a report (dashboard_id required)
            ws.create_bookmark(CreateBookmarkParams(
                name="Signup → Purchase Funnel",
                bookmark_type="funnels",
                params=params,
                dashboard_id=12345,
            ))
            ```
        """
        return self._resolve_and_build_funnel_params(
            steps=steps,
            conversion_window=conversion_window,
            conversion_window_unit=conversion_window_unit,
            order=order,
            math=math,
            math_property=math_property,
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            group_by=group_by,
            where=where,
            exclusions=exclusions,
            holding_constant=holding_constant,
            mode=mode,
            reentry_mode=reentry_mode,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

    # =========================================================================
    # Retention Query (Phase 033)
    # =========================================================================

    def _build_retention_params(
        self,
        *,
        born_event: RetentionEvent,
        return_event: RetentionEvent,
        retention_unit: TimeUnit,
        alignment: RetentionAlignment,
        bucket_sizes: list[int] | None,
        math: RetentionMathType,
        from_date: str | None,
        to_date: str | None,
        last: int,
        unit: QueryTimeUnit,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None,
        where: Filter | list[Filter] | None,
        mode: RetentionMode,
        unbounded_mode: RetentionUnboundedMode | None = None,
        retention_cumulative: bool = False,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Build retention bookmark params dict from typed arguments.

        Generates the complete bookmark JSON structure expected by
        the Mixpanel insights query API for retention-type bookmarks.

        Args:
            born_event: Normalized RetentionEvent for born event.
            return_event: Normalized RetentionEvent for return event.
            retention_unit: Retention period unit.
            alignment: Retention alignment mode.
            bucket_sizes: Custom bucket sizes or None.
            math: Aggregation function.
            from_date: Start date (YYYY-MM-DD) or None.
            to_date: End date (YYYY-MM-DD) or None.
            last: Relative date range in days.
            unit: Time granularity.
            group_by: Breakdown specification.
            where: Filter conditions.
            mode: Display mode (curve, trends, table).
            unbounded_mode: Retention unbounded mode controlling how
                retention is counted in unbounded periods. Maps to
                ``retentionUnboundedMode`` in the behavior block.
                Default: ``None`` (omitted from bookmark).
            retention_cumulative: Whether to use cumulative retention
                counting. Maps to ``retentionCumulative`` in the
                measurement block. Default: ``False``.
            time_comparison: Optional period-over-period comparison.
                Adds ``timeComparison`` to ``displayOptions``.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.

        Returns:
            Bookmark params dict ready for insights query API.
        """
        # Build show clause
        behavior = build_retention_behavior(
            born_event=born_event,
            return_event=return_event,
            retention_unit=retention_unit,
            alignment=alignment,
            bucket_sizes=bucket_sizes,
            unbounded_mode=unbounded_mode,
        )
        measurement = build_retention_measurement(
            math=math, cumulative=retention_cumulative
        )
        return self._assemble_retention_params(
            assemble_metric_clause(behavior, measurement),
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            group_by=group_by,
            where=where,
            mode=mode,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

    def _assemble_retention_params(
        self,
        show_clause: dict[str, Any],
        *,
        from_date: str | None,
        to_date: str | None,
        last: int,
        unit: QueryTimeUnit,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None,
        where: Filter | list[Filter] | None,
        mode: RetentionMode,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Wrap a retention metric clause in the full retention bookmark params.

        Shared by the inline-events path and the saved-behavior path, so both
        get the same sections, display options, and sorting.

        Args:
            show_clause: The retention metric show clause.
            from_date: Start date (YYYY-MM-DD) or None.
            to_date: End date (YYYY-MM-DD) or None.
            last: Relative date range in days.
            unit: Time granularity.
            group_by: Breakdown specification.
            where: Filter conditions.
            mode: Display mode (curve, trends, table).
            time_comparison: Optional period-over-period comparison.
                Adds ``timeComparison`` to ``displayOptions``.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.

        Returns:
            Bookmark params dict ready for insights query API.
        """
        show: list[dict[str, Any]] = [show_clause]

        # Build sections using shared builders
        time_section = build_time_section(
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
        )
        filter_section = patch_custom_property_filters_for_transform(
            build_filter_section(where)
        )
        group_section = build_group_section(group_by, data_group_id=data_group_id)

        # Chart type mapping
        chart_type_map = {
            "curve": "retention-curve",
            "trends": "line",
            "table": "table",
        }

        display_options: dict[str, Any] = {
            "chartType": chart_type_map.get(mode, "retention-curve"),
        }
        if time_comparison is not None:
            display_options["timeComparison"] = build_time_comparison(time_comparison)

        sections: dict[str, Any] = {
            "show": show,
            "time": time_section,
            "filter": filter_section,
            "group": group_section,
            "formula": [],
        }
        if data_group_id is not None:
            # Contract: the Sections model has no `dataGroupId` key — the
            # sections-level spelling is `globalDataGroupId: string | null`.
            sections["globalDataGroupId"] = str(data_group_id)

        return {
            "sections": sections,
            "displayOptions": display_options,
            "sorting": {
                "bar": {"colSortAttrs": [], "sortBy": "column"},
                "line": {
                    "sortBy": "column",
                    "colSortAttrs": [
                        {
                            "sortBy": "value",
                            "sortOrder": "desc",
                            "valueField": "averageValue",
                        }
                    ],
                },
                "table": {
                    "sortBy": "column",
                    "colSortAttrs": [
                        {
                            "sortBy": "value",
                            "sortOrder": "desc",
                            "valueField": "size",
                            "viewNLimit": 12,
                        }
                    ],
                },
            },
            "columnWidths": {"bar": {}},
        }

    # =========================================================================
    # FLOW QUERY (inline ad-hoc)
    # =========================================================================

    def _build_flow_params(
        self,
        *,
        steps: list[FlowStep],
        from_date: str | None,
        to_date: str | None,
        last: int,
        conversion_window: int,
        conversion_window_unit: str,
        count_type: str,
        cardinality: int,
        collapse_repeated: bool,
        hidden_events: list[str] | None,
        mode: str,
        where: Filter | list[Filter] | None = None,
        data_group_id: int | None = None,
        segments: str
        | GroupBy
        | CohortBreakdown
        | FrequencyBreakdown
        | list[str | GroupBy | CohortBreakdown | FrequencyBreakdown]
        | None = None,
        exclusions: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build a flat flow bookmark params dict from typed arguments.

        Constructs the Mixpanel bookmark JSON structure for flow queries.
        Flows use a flat dict format (no ``sections``/``displayOptions``
        wrapper) with ``steps``, ``date_range``, and display options at
        the top level.

        Args:
            steps: List of FlowStep objects defining anchor events.
            from_date: Start date (YYYY-MM-DD) or ``None``.
            to_date: End date (YYYY-MM-DD) or ``None``.
            last: Relative time range in days.
            conversion_window: Conversion window size.
            conversion_window_unit: Conversion window unit
                (``"day"``, ``"week"``, ``"month"``, ``"session"``).
            count_type: Counting method (``"unique"``, ``"total"``,
                ``"session"``).
            cardinality: Number of top paths to display.
            collapse_repeated: Whether to merge consecutive repeated
                events.
            hidden_events: Events to hide from the flow visualization.
            mode: Display mode (``"sankey"``, ``"paths"``, or ``"tree"``).
            where: Filter results by cohort membership or property
                conditions. Cohort filters (``Filter.in_cohort`` /
                ``Filter.not_in_cohort``) produce ``filter_by_cohort``.
                Property filters produce ``filter_by_event``.
                Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.
            segments: Segment (breakdown) specification for flow
                results. Accepts a string, ``GroupBy``, or list of
                strings/``GroupBy`` objects. Default: ``None``.
            exclusions: List of event names to exclude from flow
                paths. Default: ``None``.

        Returns:
            Flat bookmark params dict ready for API submission.

        Example:
            ```python
            params = ws._build_flow_params(
                steps=[FlowStep("Login")],
                from_date=None,
                to_date=None,
                last=30,
                conversion_window=7,
                conversion_window_unit="day",
                count_type="unique",
                cardinality=3,
                collapse_repeated=False,
                hidden_events=None,
                mode="sankey",
            )
            ```
        """
        # Build step dicts, including session_event when present
        step_dicts: list[dict[str, Any]] = []
        for step in steps:
            step_dict: dict[str, Any] = {
                "event": step.event,
                "step_label": step.label or step.event,
                "forward": step.forward if step.forward is not None else 0,
                "reverse": step.reverse if step.reverse is not None else 0,
                "bool_op": ("or" if step.filters_combinator == "any" else "and"),
                "property_filter_params_list": [
                    build_segfilter_entry(f) for f in (step.filters or [])
                ],
            }
            if step.session_event is not None:
                step_dict["session_event"] = step.session_event
            step_dicts.append(step_dict)

        params: dict[str, Any] = {
            "steps": step_dicts,
            "date_range": build_date_range(
                from_date=from_date, to_date=to_date, last=last
            ),
            "chartType": "top-paths" if mode == "paths" else "sankey",
            "flows_merge_type": (
                "tree" if mode == "tree" else "list" if mode == "paths" else "graph"
            ),
            "count_type": count_type,
            "cardinality_threshold": cardinality,
            "version": 2,
            "conversion_window": {
                "unit": conversion_window_unit,
                "value": conversion_window,
            },
            "anchor_position": 1,
            "collapse_repeated": collapse_repeated,
            "show_custom_events": True,
            "hidden_events": hidden_events or [],
            "exclusions": exclusions if exclusions is not None else [],
        }

        if data_group_id is not None:
            params["data_group_id"] = data_group_id

        # Add filters if present — route cohort vs property filters
        if where is not None:
            filter_list = where if isinstance(where, list) else [where]
            cohort_filters = [f for f in filter_list if f._property == "$cohorts"]
            property_filters = [f for f in filter_list if f._property != "$cohorts"]

            if cohort_filters:
                cohort_filter = build_flow_cohort_filter(cohort_filters)
                if cohort_filter is not None:
                    params["filter_by_cohort"] = cohort_filter

            if property_filters:
                params["filter_by_event"] = build_flow_property_filter(property_filters)

        # Add segments if present
        if segments is not None:
            params["segments"] = build_group_section(segments)

        return params

    def _resolve_and_build_flow_params(
        self,
        *,
        event: str | FlowStep | Sequence[str | FlowStep],
        forward: int,
        reverse: int,
        from_date: str | None,
        to_date: str | None,
        last: int,
        conversion_window: int,
        conversion_window_unit: FlowConversionWindowUnit,
        count_type: FlowCountType,
        cardinality: int,
        collapse_repeated: bool,
        hidden_events: list[str] | None,
        mode: FlowChartType,
        where: Filter | list[Filter] | None = None,
        data_group_id: int | None = None,
        segments: str
        | GroupBy
        | CohortBreakdown
        | FrequencyBreakdown
        | list[str | GroupBy | CohortBreakdown | FrequencyBreakdown]
        | None = None,
        exclusions: list[str] | None = None,
    ) -> dict[str, Any]:
        """Normalize, validate, and build flow bookmark params.

        Shared implementation for :meth:`query_flow` and
        :meth:`build_flow_params`. Handles normalization of string
        shorthand to ``FlowStep`` objects, argument validation (Layer 1),
        bookmark construction, and structure validation (Layer 2).

        Args:
            event: Event specification — a string, ``FlowStep``, or a
                list of strings/``FlowStep`` objects.
            forward: Default forward step count for steps without one.
            reverse: Default reverse step count for steps without one.
            from_date: Start date (YYYY-MM-DD) or ``None``.
            to_date: End date (YYYY-MM-DD) or ``None``.
            last: Relative time range in days.
            conversion_window: Conversion window size.
            conversion_window_unit: Conversion window unit.
            count_type: Counting method.
            cardinality: Number of top paths to display.
            collapse_repeated: Whether to merge consecutive repeated
                events.
            hidden_events: Events to hide from visualization.
            mode: Display mode.
            where: Filter results by cohort membership or property
                conditions. Cohort filters produce ``filter_by_cohort``,
                property filters produce ``filter_by_event``.
                Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.
            segments: Segment (breakdown) specification for flow
                results. Default: ``None``.
            exclusions: List of event names to exclude from flow
                paths. Default: ``None``.

        Returns:
            Validated flow bookmark params dict.

        Raises:
            BookmarkValidationError: If validation fails at any layer.
        """
        # Normalize input: str → FlowStep, single → list
        if isinstance(event, str):
            raw_steps: list[str | FlowStep] = [FlowStep(event)]
        elif isinstance(event, FlowStep):
            raw_steps = [event]
        else:
            raw_steps = list(event)

        steps: list[FlowStep] = [
            FlowStep(s) if isinstance(s, str) else s for s in raw_steps
        ]

        # Apply top-level forward/reverse defaults to steps where None
        steps = [
            FlowStep(
                event=s.event,
                forward=s.forward if s.forward is not None else forward,
                reverse=s.reverse if s.reverse is not None else reverse,
                label=s.label,
                filters=s.filters,
                filters_combinator=s.filters_combinator,
                session_event=s.session_event,
            )
            for s in steps
        ]

        # Layer 0.5: Per-step validation (FlowStep-level fields that
        # validate_flow_args cannot see — it only receives event names)
        step_errors: list[ValidationError] = []

        # Top-level forward/reverse type checks (must be int, not bool/float)
        for fname, fval in [("forward", forward), ("reverse", reverse)]:
            if isinstance(fval, bool) or not isinstance(fval, int):
                step_errors.append(
                    ValidationError(
                        path=fname,
                        message=(
                            f"{fname} must be an integer (got {type(fval).__name__})"
                        ),
                        code=f"FL_TYPE_{fname.upper()}",
                    )
                )

        for i, s in enumerate(steps):
            spath = f"steps[{i}]"
            # Per-step forward/reverse type + range checks
            step_errors.extend(_check_step_direction(s.forward, "forward", spath))
            step_errors.extend(_check_step_direction(s.reverse, "reverse", spath))
            # Per-step filters_combinator must be "all" or "any"
            if s.filters_combinator not in ("all", "any"):
                step_errors.append(
                    ValidationError(
                        path=f"{spath}.filters_combinator",
                        message=(
                            f"filters_combinator must be 'all' or 'any' "
                            f"(got {s.filters_combinator!r})"
                        ),
                        code="FL_INVALID_FILTERS_COMBINATOR",
                    )
                )
        # Per-step filter property validation
        for i, s in enumerate(steps):
            if s.filters:
                for fi, f in enumerate(s.filters):
                    if isinstance(f._property, str) and contains_control_chars(
                        f._property
                    ):
                        step_errors.append(
                            ValidationError(
                                path=f"steps[{i}].filters[{fi}]",
                                message=(
                                    f"Filter property name contains "
                                    f"control characters: {f._property!r}"
                                ),
                                code="FL_FILTER_CONTROL_CHAR",
                            )
                        )

        # hidden_events type validation
        if hidden_events is not None:
            for i, he in enumerate(hidden_events):
                if not isinstance(he, str):
                    step_errors.append(
                        ValidationError(
                            path=f"hidden_events[{i}]",
                            message=(
                                f"hidden_events values must be strings "
                                f"(got {type(he).__name__})"
                            ),
                            code="FL_INVALID_HIDDEN_EVENT_TYPE",
                        )
                    )

        if any(e.severity == "error" for e in step_errors):
            raise BookmarkValidationError(step_errors)

        # Default to_date to today when from_date is set alone, so the
        # absolute date isn't silently ignored by build_date_range().
        if from_date is not None and to_date is None:
            to_date = _date.today().isoformat()

        # Layer 1: Argument validation — use effective direction values
        # from normalized steps so per-step overrides aren't rejected by FL5.
        effective_forward = max(s.forward or 0 for s in steps)
        effective_reverse = max(s.reverse or 0 for s in steps)
        event_names = [s.event for s in steps]
        arg_errors = validate_flow_args(
            steps=event_names,
            forward=effective_forward,
            reverse=effective_reverse,
            count_type=count_type,
            mode=mode,
            cardinality=cardinality,
            conversion_window=conversion_window,
            conversion_window_unit=conversion_window_unit,
            from_date=from_date,
            to_date=to_date,
            last=last,
            data_group_id=data_group_id,
        )
        # CP1-CP6: Custom property validation for flow step filters
        arg_errors.extend(_scan_custom_properties(flow_steps=steps, where=where))
        if any(e.severity == "error" for e in arg_errors):
            raise BookmarkValidationError(arg_errors)

        # Build bookmark params
        params = self._build_flow_params(
            steps=steps,
            from_date=from_date,
            to_date=to_date,
            last=last,
            conversion_window=conversion_window,
            conversion_window_unit=conversion_window_unit,
            count_type=count_type,
            cardinality=cardinality,
            collapse_repeated=collapse_repeated,
            hidden_events=hidden_events,
            mode=mode,
            where=where,
            data_group_id=data_group_id,
            segments=segments,
            exclusions=exclusions,
        )

        # Layer 2: Bookmark structure validation
        bookmark_errors = validate_flow_bookmark(params)
        if any(e.severity == "error" for e in bookmark_errors):
            raise BookmarkValidationError(bookmark_errors)

        return params

    def query_flow(
        self,
        event: str | FlowStep | Sequence[str | FlowStep],
        *,
        forward: int = 3,
        reverse: int = 0,
        from_date: str | None = None,
        to_date: str | None = None,
        last: int = 30,
        conversion_window: int = 7,
        conversion_window_unit: Literal["day", "week", "month", "session"] = "day",
        count_type: Literal["unique", "total", "session"] = "unique",
        cardinality: int = 3,
        collapse_repeated: bool = False,
        hidden_events: list[str] | None = None,
        mode: Literal["sankey", "paths", "tree"] = "sankey",
        where: Filter | list[Filter] | None = None,
        data_group_id: int | None = None,
        segments: str
        | GroupBy
        | CohortBreakdown
        | FrequencyBreakdown
        | list[str | GroupBy | CohortBreakdown | FrequencyBreakdown]
        | None = None,
        exclusions: list[str] | None = None,
    ) -> FlowQueryResult:
        """Run a typed flow query against the Mixpanel API.

        Generates flow bookmark params from keyword arguments, POSTs
        them inline to ``/arb_funnels``, and returns a structured
        ``FlowQueryResult`` with lazy DataFrame conversion.

        Args:
            event: Event specification. Accepts an event name string,
                a ``FlowStep`` object for per-step configuration, or
                a list of strings/``FlowStep`` objects for multi-step
                flows.
            forward: Default number of forward steps to trace from
                each anchor event. Overridden by per-step values.
                Default: ``3``.
            reverse: Default number of reverse steps to trace from
                each anchor event. Overridden by per-step values.
                Default: ``0``.
            from_date: Start date (YYYY-MM-DD). If set, overrides
                ``last``.
            to_date: End date (YYYY-MM-DD). Requires ``from_date``.
            last: Relative time range in days. Default: 30.
            conversion_window: Conversion window size. Default: 7.
            conversion_window_unit: Conversion window unit.
                Default: ``"day"``.
            count_type: Counting method for flow analysis.
                Default: ``"unique"``.
            cardinality: Number of top paths to display.
                Default: ``3``.
            collapse_repeated: Whether to merge consecutive repeated
                events. Default: ``False``.
            hidden_events: Events to hide from the flow visualization.
                Default: ``None``.
            mode: Flow visualization mode. Default: ``"sankey"``.
            where: Filter results by cohort membership or property
                conditions. Cohort filters (``Filter.in_cohort`` /
                ``Filter.not_in_cohort``) produce ``filter_by_cohort``.
                Property filters (``Filter.equals``, etc.) produce
                ``filter_by_event``. Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Scopes the query to a specific data group.
                Default: ``None``.
            segments: Segment (breakdown) specification for flow
                results. Accepts a string, ``GroupBy``, or list of
                strings/``GroupBy`` objects. Default: ``None``.
            exclusions: List of event names to exclude from flow
                paths. Default: ``None``.

        Returns:
            FlowQueryResult with steps, flows, breakdowns, and
            metadata.

        Raises:
            BookmarkValidationError: If arguments violate validation
                rules (before API call).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials.
            QueryError: Invalid query parameters.
            RateLimitError: Rate limit exceeded.

        Example:
            ```python
            ws = Workspace()

            # Simple flow query
            result = ws.query_flow("Login")
            print(result.overall_conversion_rate)

            # With configuration
            result = ws.query_flow(
                FlowStep("Login", forward=5, reverse=2),
                mode="paths",
                last=90,
            )
            print(result.df)

            # With property filter and segments
            result = ws.query_flow(
                "Login",
                where=Filter.equals("country", "US"),
                segments=GroupBy("platform"),
                exclusions=["Error Event"],
            )
            ```
        """
        params = self._resolve_and_build_flow_params(
            event=event,
            forward=forward,
            reverse=reverse,
            from_date=from_date,
            to_date=to_date,
            last=last,
            conversion_window=conversion_window,
            conversion_window_unit=conversion_window_unit,
            count_type=count_type,
            cardinality=cardinality,
            collapse_repeated=collapse_repeated,
            hidden_events=hidden_events,
            mode=mode,
            where=where,
            data_group_id=data_group_id,
            segments=segments,
            exclusions=exclusions,
        )

        return self._live_query_service.query_flow(
            bookmark_params=params,
            project_id=int(self._session.project.id),
            mode=mode,
        )

    def run_flow_params(
        self,
        params: dict[str, Any],
        *,
        mode: Literal["sankey", "paths", "tree"] | None = None,
        workspace_id: int | None = None,
    ) -> FlowQueryResult:
        """Run pre-built flow bookmark params against the Mixpanel API.

        The execution half of :meth:`build_flow_params`.

        Args:
            params: Flow bookmark params dict, normally from
                :meth:`build_flow_params`. Sent as the request ``bookmark``.
            mode: Flow chart mode. ``None`` (default) derives it from the
                params: ``flows_merge_type`` (``"tree"``, ``"list"`` for
                paths, ``"graph"`` for sankey) when present, else
                ``chartType`` (``"top-paths"`` or ``"paths"`` for paths,
                ``"tree"``, anything else sankey). Params from
                :meth:`build_flow_params` always resolve to the mode they
                were built with. Pass a value to override.
            workspace_id: Optional data view to run under. Wins over the
                pinned session workspace.

        Returns:
            FlowQueryResult with steps, paths, or trees, DataFrame, and
            metadata.

        Raises:
            AuthenticationError: Invalid credentials.
            QueryError: Invalid bookmark params.
            RateLimitError: Rate limit exceeded.

        Example:
            ```python
            params = ws.build_flow_params("Login", mode="tree", last=7)
            result = ws.run_flow_params(params)   # runs as tree
            print(result.df.head())
            ```
        """
        resolved_mode = mode if mode is not None else _flow_mode_from_params(params)
        return self._live_query_service.query_flow(
            bookmark_params=params,
            project_id=int(self._session.project.id),
            mode=resolved_mode,
            workspace_id=workspace_id,
        )

    def build_flow_params(
        self,
        event: str | FlowStep | Sequence[str | FlowStep],
        *,
        forward: int = 3,
        reverse: int = 0,
        from_date: str | None = None,
        to_date: str | None = None,
        last: int = 30,
        conversion_window: int = 7,
        conversion_window_unit: Literal["day", "week", "month", "session"] = "day",
        count_type: Literal["unique", "total", "session"] = "unique",
        cardinality: int = 3,
        collapse_repeated: bool = False,
        hidden_events: list[str] | None = None,
        mode: Literal["sankey", "paths", "tree"] = "sankey",
        where: Filter | list[Filter] | None = None,
        data_group_id: int | None = None,
        segments: str
        | GroupBy
        | CohortBreakdown
        | FrequencyBreakdown
        | list[str | GroupBy | CohortBreakdown | FrequencyBreakdown]
        | None = None,
        exclusions: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build validated flow bookmark params without executing.

        Accepts the same arguments as :meth:`query_flow` but returns
        the generated bookmark params ``dict`` instead of querying
        the API. Useful for debugging, inspecting generated JSON,
        persisting via :meth:`create_bookmark`, or testing.

        Args:
            event: Event specification. Accepts an event name string,
                a ``FlowStep`` object, or a list of strings/``FlowStep``
                objects.
            forward: Default forward step count. Default: ``3``.
            reverse: Default reverse step count. Default: ``0``.
            from_date: Start date (YYYY-MM-DD) or ``None``.
            to_date: End date (YYYY-MM-DD) or ``None``.
            last: Relative time range in days. Default: 30.
            conversion_window: Conversion window size. Default: 7.
            conversion_window_unit: Conversion window unit.
                Default: ``"day"``.
            count_type: Counting method. Default: ``"unique"``.
            cardinality: Number of top paths. Default: ``3``.
            collapse_repeated: Merge repeated events. Default: ``False``.
            hidden_events: Events to hide. Default: ``None``.
            mode: Display mode. Default: ``"sankey"``.
            where: Filter results by cohort membership or property
                conditions. Cohort filters produce ``filter_by_cohort``,
                property filters produce ``filter_by_event``.
                Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Scopes the query to a specific data group.
                Default: ``None``.
            segments: Segment (breakdown) specification for flow
                results. Accepts a string, ``GroupBy``, or list of
                strings/``GroupBy`` objects. Default: ``None``.
            exclusions: List of event names to exclude from flow
                paths. Default: ``None``.

        Returns:
            Flat bookmark params dict with ``steps``, ``date_range``,
            ``chartType``, ``count_type``, and ``version`` keys.

        Raises:
            BookmarkValidationError: If arguments violate validation
                rules.

        Example:
            ```python
            ws = Workspace()

            # Inspect generated JSON
            params = ws.build_flow_params("Login")
            print(json.dumps(params, indent=2))

            # With segments and exclusions
            params = ws.build_flow_params(
                "Login",
                segments=GroupBy("country"),
                exclusions=["Error Event"],
                where=Filter.equals("platform", "iOS"),
            )
            ```
        """
        return self._resolve_and_build_flow_params(
            event=event,
            forward=forward,
            reverse=reverse,
            from_date=from_date,
            to_date=to_date,
            last=last,
            conversion_window=conversion_window,
            conversion_window_unit=conversion_window_unit,
            count_type=count_type,
            cardinality=cardinality,
            collapse_repeated=collapse_repeated,
            hidden_events=hidden_events,
            mode=mode,
            where=where,
            data_group_id=data_group_id,
            segments=segments,
            exclusions=exclusions,
        )

    # =========================================================================
    # RETENTION QUERY (inline ad-hoc)
    # =========================================================================

    def _resolve_and_build_retention_params(
        self,
        *,
        born_event: str | RetentionEvent | BehaviorRef | SavedBehavior,
        return_event: str | RetentionEvent | None,
        retention_unit: TimeUnit,
        alignment: RetentionAlignment,
        bucket_sizes: list[int] | None,
        math: RetentionMathType,
        from_date: str | None,
        to_date: str | None,
        last: int,
        unit: QueryTimeUnit,
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None,
        where: Filter | list[Filter] | None,
        mode: RetentionMode,
        unbounded_mode: RetentionUnboundedMode | None = None,
        retention_cumulative: bool = False,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Normalize, validate, and build retention bookmark params.

        Shared implementation for :meth:`query_retention` and
        :meth:`build_retention_params`. Handles normalization of
        string shorthand to RetentionEvent objects, argument validation
        (Layer 1), bookmark construction, and structure validation
        (Layer 2).

        Args:
            born_event: Born event spec (string or RetentionEvent), or a
                BehaviorRef or SavedBehavior for a saved retention behavior.
            return_event: Return event spec (string or RetentionEvent);
                None with a BehaviorRef.
            retention_unit: Retention period unit.
            alignment: Retention alignment mode.
            bucket_sizes: Custom bucket sizes or None.
            math: Aggregation function.
            from_date: Start date (YYYY-MM-DD) or None.
            to_date: End date (YYYY-MM-DD) or None.
            last: Relative date range in days.
            unit: Time granularity.
            group_by: Breakdown specification.
            where: Filter conditions.
            mode: Display mode.
            unbounded_mode: Retention unbounded mode. Default: ``None``.
            retention_cumulative: Cumulative retention counting.
                Default: ``False``.
            time_comparison: Optional period-over-period comparison.
            data_group_id: Optional data group ID for group-level
                analytics. Default: ``None``.

        Returns:
            Validated bookmark params dict.

        Raises:
            BookmarkValidationError: If validation fails at any layer.
        """
        if isinstance(born_event, SavedBehavior):
            born_event = born_event.to_ref()
        if isinstance(born_event, BehaviorRef):
            changed_settings = [
                name
                for name, changed in (
                    ("return_event", return_event is not None),
                    (
                        "retention_unit",
                        retention_unit
                        != _RETENTION_BEHAVIOR_DEFAULTS["retention_unit"],
                    ),
                    (
                        "alignment",
                        alignment != _RETENTION_BEHAVIOR_DEFAULTS["alignment"],
                    ),
                    ("bucket_sizes", bucket_sizes is not None),
                    ("unbounded_mode", unbounded_mode is not None),
                )
                if changed
            ]
            ref_errors = validate_retention_ref_args(
                behavior=born_event,
                changed_settings=changed_settings,
                math=math,
                mode=mode,
                unit=unit,
                from_date=from_date,
                to_date=to_date,
                last=last,
                group_by=group_by,
                data_group_id=data_group_id,
            )
            ref_errors.extend(_scan_custom_properties(where=where))
            if any(e.severity == "error" for e in ref_errors):
                raise BookmarkValidationError(ref_errors)
            ref_params = self._assemble_retention_params(
                assemble_metric_clause(
                    build_behavior_ref(born_event),
                    build_retention_measurement(
                        math=math, cumulative=retention_cumulative
                    ),
                ),
                from_date=from_date,
                to_date=to_date,
                last=last,
                unit=unit,
                group_by=group_by,
                where=where,
                mode=mode,
                time_comparison=time_comparison,
                data_group_id=data_group_id,
            )
            ref_bookmark_errors = validate_bookmark(
                ref_params, bookmark_type="retention"
            )
            if any(e.severity == "error" for e in ref_bookmark_errors):
                raise BookmarkValidationError(ref_bookmark_errors)
            return ref_params

        # More than one event per retention event: point to custom events
        kind_errors = check_retention_event_kinds(born_event, return_event)
        if kind_errors:
            raise BookmarkValidationError(kind_errors)

        # Normalize events: str → RetentionEvent
        norm_born = (
            RetentionEvent(born_event) if isinstance(born_event, str) else born_event
        )
        norm_return = (
            RetentionEvent(return_event)
            if isinstance(return_event, str)
            else return_event
        )

        # Layer 1: Argument validation. A missing return event is reported
        # by R2 the same way as an empty one.
        arg_errors = validate_retention_args(
            born_event=norm_born.event,
            return_event=norm_return.event if norm_return is not None else "",
            retention_unit=retention_unit,
            alignment=alignment,
            bucket_sizes=bucket_sizes,
            math=math,
            mode=mode,
            unit=unit,
            from_date=from_date,
            to_date=to_date,
            last=last,
            group_by=group_by,
            unbounded_mode=unbounded_mode,
            data_group_id=data_group_id,
        )
        # CP1-CP6: Custom property validation for where and event filters
        arg_errors.extend(
            _scan_custom_properties(
                where=where,
                retention_events=[e for e in (norm_born, norm_return) if e is not None],
            )
        )
        if norm_return is None or any(e.severity == "error" for e in arg_errors):
            raise BookmarkValidationError(arg_errors)

        # Build bookmark params
        params = self._build_retention_params(
            born_event=norm_born,
            return_event=norm_return,
            retention_unit=retention_unit,
            alignment=alignment,
            bucket_sizes=bucket_sizes,
            math=math,
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            group_by=group_by,
            where=where,
            mode=mode,
            unbounded_mode=unbounded_mode,
            retention_cumulative=retention_cumulative,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

        # Layer 2: Bookmark structure validation
        bookmark_errors = validate_bookmark(params, bookmark_type="retention")
        if any(e.severity == "error" for e in bookmark_errors):
            raise BookmarkValidationError(bookmark_errors)

        return params

    def query_retention(
        self,
        born_event: str | RetentionEvent | BehaviorRef | SavedBehavior,
        return_event: str | RetentionEvent | None = None,
        *,
        retention_unit: TimeUnit = "week",
        alignment: RetentionAlignment = "birth",
        bucket_sizes: list[int] | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        last: int = 30,
        unit: QueryTimeUnit = "day",
        math: RetentionMathType = "retention_rate",
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None = None,
        where: Filter | list[Filter] | None = None,
        mode: RetentionMode = "curve",
        unbounded_mode: RetentionUnboundedMode | None = None,
        retention_cumulative: bool = False,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
        limit: int | None = None,
    ) -> RetentionQueryResult:
        """Run a typed retention query against the Mixpanel API.

        Generates retention bookmark params from keyword arguments, POSTs
        them inline to ``/api/query/insights``, and returns a structured
        RetentionQueryResult with lazy DataFrame conversion.

        Args:
            born_event: Event that defines cohort membership. Accepts
                an event name string or a ``RetentionEvent`` object
                for per-event filters. A ``BehaviorRef`` or
                ``SavedBehavior`` for a saved retention behavior replaces
                both events: the saved behavior sets the events, the
                retention unit, the alignment, the buckets, and the
                unbounded mode, so ``return_event`` stays ``None`` and
                those arguments keep their defaults
                (``R15_BEHAVIOR_REF_SETTINGS``).
            return_event: Event that defines return. Accepts an event
                name string or a ``RetentionEvent`` object. Required
                unless ``born_event`` is a ``BehaviorRef``.
            retention_unit: Retention period unit. Default: ``"week"``.
            alignment: Retention alignment mode. Default: ``"birth"``.
            bucket_sizes: Custom bucket sizes (positive ints in
                ascending order). Default: ``None`` (uniform buckets).
            from_date: Start date (YYYY-MM-DD). If set, overrides
                ``last``.
            to_date: End date (YYYY-MM-DD). Requires ``from_date``.
            last: Relative time range in days. Default: 30.
            unit: Time aggregation unit (``day``, ``week``, or
                ``month`` — ``hour`` is not supported for retention).
                Default: ``"day"``.
            math: Retention aggregation function. Default:
                ``"retention_rate"``.
            group_by: Break down results by property or cohort
                membership. Accepts a string, ``GroupBy``,
                ``CohortBreakdown``, or list of any mix.
            where: Filter results by conditions.
            mode: Result display mode. Default: ``"curve"``.
            unbounded_mode: Retention unbounded mode controlling how
                retention is counted in unbounded periods. One of
                ``"none"``, ``"carry_back"``, ``"carry_forward"``, or
                ``"consecutive_forward"``. Default: ``None``
                (server default).
            retention_cumulative: Whether to use cumulative retention
                counting. Default: ``False``.
            time_comparison: Optional period-over-period comparison.
                Use ``TimeComparison.relative("month")`` for previous
                month, etc. Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Scopes the query to a specific data group.
                Default: ``None``.
            limit: Segments to return, 1 to 50000. Default ``None`` keeps
                the 3000 the Mixpanel UI uses.

        Returns:
            RetentionQueryResult with cohort data, DataFrame, and
            metadata.

        Raises:
            ValueError: ``limit`` is not an integer from 1 to 50000.
            BookmarkValidationError: If arguments violate validation
                rules (before API call).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials.
            QueryError: Invalid query parameters.
            RateLimitError: Rate limit exceeded.

        Example:
            ```python
            ws = Workspace()

            # Simple retention query
            result = ws.query_retention("Signup", "Login")
            print(result.average)

            # With configuration
            result = ws.query_retention(
                "Signup", "Login",
                retention_unit="day",
                bucket_sizes=[1, 3, 7, 14, 30],
                last=90,
            )
            print(result.df)

            # A saved retention behavior by id
            result = ws.query_retention(BehaviorRef(4410, "retention"))
            ```
        """
        params = self._resolve_and_build_retention_params(
            born_event=born_event,
            return_event=return_event,
            retention_unit=retention_unit,
            alignment=alignment,
            bucket_sizes=bucket_sizes,
            math=math,
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            group_by=group_by,
            where=where,
            mode=mode,
            unbounded_mode=unbounded_mode,
            retention_cumulative=retention_cumulative,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

        return self._live_query_service.query_retention(
            bookmark_params=params,
            project_id=int(self._session.project.id),
            limit=limit,
        )

    def run_retention_params(
        self,
        params: dict[str, Any],
        *,
        limit: int | None = None,
        workspace_id: int | None = None,
    ) -> RetentionQueryResult:
        """Run pre-built retention bookmark params against the Mixpanel API.

        The execution half of :meth:`build_retention_params`.

        Args:
            params: Retention bookmark params dict, normally from
                :meth:`build_retention_params`. Sent as the request
                ``bookmark``.
            limit: Segments to return, 1 to 50000. Default ``None`` keeps
                the 3000 the Mixpanel UI uses.
            workspace_id: Optional data view to run under. Wins over the
                pinned session workspace.

        Returns:
            RetentionQueryResult with cohort data, DataFrame, and
            metadata.

        Raises:
            ValueError: ``limit`` is not an integer from 1 to 50000.
            AuthenticationError: Invalid credentials.
            QueryError: Invalid bookmark params.
            RateLimitError: Rate limit exceeded.

        Example:
            ```python
            params = ws.build_retention_params("Signup", "Login")
            result = ws.run_retention_params(params, limit=50_000)
            ```
        """
        return self._live_query_service.query_retention(
            bookmark_params=params,
            project_id=int(self._session.project.id),
            limit=limit,
            workspace_id=workspace_id,
        )

    def build_retention_params(
        self,
        born_event: str | RetentionEvent | BehaviorRef | SavedBehavior,
        return_event: str | RetentionEvent | None = None,
        *,
        retention_unit: TimeUnit = "week",
        alignment: RetentionAlignment = "birth",
        bucket_sizes: list[int] | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        last: int = 30,
        unit: QueryTimeUnit = "day",
        math: RetentionMathType = "retention_rate",
        group_by: str
        | GroupBy
        | CohortBreakdown
        | list[str | GroupBy | CohortBreakdown]
        | None = None,
        where: Filter | list[Filter] | None = None,
        mode: RetentionMode = "curve",
        unbounded_mode: RetentionUnboundedMode | None = None,
        retention_cumulative: bool = False,
        time_comparison: TimeComparison | None = None,
        data_group_id: int | None = None,
    ) -> dict[str, Any]:
        """Build validated retention bookmark params without executing.

        Accepts the same arguments as :meth:`query_retention` but returns
        the generated bookmark params ``dict`` (not a
        ``RetentionQueryResult``) instead of querying the API. Useful for
        debugging, inspecting generated JSON, persisting via
        :meth:`create_bookmark`, or testing.

        Args:
            born_event: Event that defines cohort membership, or a
                ``BehaviorRef`` or ``SavedBehavior`` for a saved retention
                behavior; see :meth:`query_retention`.
            return_event: Event that defines return. Required unless
                ``born_event`` is a ``BehaviorRef``.
            retention_unit: Retention period unit. Default: ``"week"``.
            alignment: Retention alignment mode. Default: ``"birth"``.
            bucket_sizes: Custom bucket sizes. Default: ``None``.
            from_date: Start date (YYYY-MM-DD) or None.
            to_date: End date (YYYY-MM-DD) or None.
            last: Relative time range in days. Default: 30.
            unit: Time aggregation unit (``day``, ``week``, or
                ``month`` — ``hour`` is not supported for retention).
                Default: ``"day"``.
            math: Aggregation function. Default:
                ``"retention_rate"``.
            group_by: Break down results by property or cohort
                membership. Accepts a string, ``GroupBy``,
                ``CohortBreakdown``, or list of any mix.
            where: Filter results by conditions.
            mode: Display mode. Default: ``"curve"``.
            unbounded_mode: Retention unbounded mode controlling how
                retention is counted in unbounded periods. One of
                ``"none"``, ``"carry_back"``, ``"carry_forward"``, or
                ``"consecutive_forward"``. Default: ``None``
                (server default).
            retention_cumulative: Whether to use cumulative retention
                counting. Default: ``False``.
            time_comparison: Optional period-over-period comparison.
                Use ``TimeComparison.relative("month")`` for previous
                month, etc. Default: ``None``.
            data_group_id: Optional data group ID for group-level
                analytics. Scopes the query to a specific data group.
                Default: ``None``.

        Returns:
            Bookmark params dict with ``sections`` and
            ``displayOptions`` keys.

        Raises:
            BookmarkValidationError: If arguments violate validation
                rules.

        Example:
            ```python
            ws = Workspace()

            # Inspect generated JSON
            params = ws.build_retention_params("Signup", "Login")
            print(json.dumps(params, indent=2))

            # Save as a report (dashboard_id required)
            ws.create_bookmark(CreateBookmarkParams(
                name="Signup → Login Retention",
                bookmark_type="retention",
                params=params,
                dashboard_id=12345,
            ))
            ```
        """
        return self._resolve_and_build_retention_params(
            born_event=born_event,
            return_event=return_event,
            retention_unit=retention_unit,
            alignment=alignment,
            bucket_sizes=bucket_sizes,
            math=math,
            from_date=from_date,
            to_date=to_date,
            last=last,
            unit=unit,
            group_by=group_by,
            where=where,
            mode=mode,
            unbounded_mode=unbounded_mode,
            retention_cumulative=retention_cumulative,
            time_comparison=time_comparison,
            data_group_id=data_group_id,
        )

    # =========================================================================
    # ESCAPE HATCHES
    # =========================================================================

    @property
    def api(self) -> MixpanelAPIClient:
        """Direct access to the Mixpanel API client.

        Use this escape hatch for Mixpanel API operations not covered by the
        Workspace class. The client handles authentication automatically.

        The client provides:
            - ``request(method, url, **kwargs)``: Make authenticated requests
              to any Mixpanel API endpoint.
            - ``project_id``: The configured project ID for constructing URLs.
            - ``region``: The configured region ('us', 'eu', or 'in').

        Returns:
            The underlying MixpanelAPIClient.

        Raises:
            ConfigError: If API credentials not available.

        Example:
            Fetch event schema from the Lexicon Schemas API::

                import mixpanel_headless as mp
                from urllib.parse import quote

                ws = mp.Workspace()
                client = ws.api

                # Build the URL with proper encoding
                event_name = quote("Added To Cart", safe="")
                url = f"https://mixpanel.com/api/app/projects/{client.project_id}/schemas/event/{event_name}"

                # Make the authenticated request
                schema = client.request("GET", url)
                print(schema)
        """
        return self._require_api_client()

    # =========================================================================
    # DASHBOARD CRUD (Phase 024)
    # =========================================================================

    def list_dashboards(self, *, ids: list[int] | None = None) -> list[Dashboard]:
        """List dashboards for the current project/workspace.

        Retrieves all dashboards visible to the authenticated user,
        optionally filtered by specific IDs.

        Args:
            ids: Optional list of dashboard IDs to filter by.

        Returns:
            List of ``Dashboard`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dashboards = ws.list_dashboards()
            for d in dashboards:
                print(f"{d.title} (id={d.id})")
            ```
        """
        client = self._require_api_client()
        raw = client.list_dashboards(ids=ids)
        return validate_response_models(Dashboard, raw, endpoint="list_dashboards")

    def create_dashboard(self, params: CreateDashboardParams) -> Dashboard:
        """Create a new dashboard.

        Args:
            params: Dashboard creation parameters.

        Returns:
            The newly created ``Dashboard``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid parameters (400, 422).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dashboard = ws.create_dashboard(
                CreateDashboardParams(title="Q1 Metrics")
            )
            ```
        """
        client = self._require_api_client()
        raw = client.create_dashboard(params.model_dump(exclude_none=True))
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for create_dashboard",
            )
        return validate_response_model(Dashboard, raw, endpoint="create_dashboard")

    def get_dashboard(self, dashboard_id: int) -> Dashboard:
        """Get a single dashboard by ID.

        Args:
            dashboard_id: Dashboard identifier.

        Returns:
            The ``Dashboard`` object.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dashboard = ws.get_dashboard(12345)
            ```
        """
        client = self._require_api_client()
        raw = client.get_dashboard(dashboard_id)
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for get_dashboard",
            )
        return validate_response_model(Dashboard, raw, endpoint="get_dashboard")

    def update_dashboard(
        self, dashboard_id: int, params: UpdateDashboardParams
    ) -> Dashboard:
        """Update an existing dashboard.

        Args:
            dashboard_id: Dashboard identifier.
            params: Fields to update.

        Returns:
            The updated ``Dashboard``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard not found or invalid params (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            updated = ws.update_dashboard(
                12345, UpdateDashboardParams(title="New Title")
            )
            ```
        """
        client = self._require_api_client()
        raw = client.update_dashboard(
            dashboard_id, params.model_dump(exclude_none=True)
        )
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for update_dashboard",
            )
        return validate_response_model(Dashboard, raw, endpoint="update_dashboard")

    def delete_dashboard(self, dashboard_id: int) -> None:
        """Delete a dashboard.

        Args:
            dashboard_id: Dashboard identifier.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_dashboard(12345)
            ```
        """
        client = self._require_api_client()
        client.delete_dashboard(dashboard_id)

    def bulk_delete_dashboards(self, ids: list[int]) -> None:
        """Delete multiple dashboards.

        Args:
            ids: List of dashboard IDs to delete.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: One or more IDs not found (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.bulk_delete_dashboards([1, 2, 3])
            ```
        """
        client = self._require_api_client()
        client.bulk_delete_dashboards(ids)

    # =========================================================================
    # DASHBOARD ADVANCED OPERATIONS (Phase 024)
    # =========================================================================

    def favorite_dashboard(self, dashboard_id: int) -> None:
        """Favorite a dashboard.

        Args:
            dashboard_id: Dashboard identifier.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.favorite_dashboard(12345)
            ```
        """
        client = self._require_api_client()
        client.favorite_dashboard(dashboard_id)

    def unfavorite_dashboard(self, dashboard_id: int) -> None:
        """Unfavorite a dashboard.

        Args:
            dashboard_id: Dashboard identifier.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.unfavorite_dashboard(12345)
            ```
        """
        client = self._require_api_client()
        client.unfavorite_dashboard(dashboard_id)

    def pin_dashboard(self, dashboard_id: int) -> None:
        """Pin a dashboard.

        Args:
            dashboard_id: Dashboard identifier.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.pin_dashboard(12345)
            ```
        """
        client = self._require_api_client()
        client.pin_dashboard(dashboard_id)

    def unpin_dashboard(self, dashboard_id: int) -> None:
        """Unpin a dashboard.

        Args:
            dashboard_id: Dashboard identifier.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.unpin_dashboard(12345)
            ```
        """
        client = self._require_api_client()
        client.unpin_dashboard(dashboard_id)

    def remove_report_from_dashboard(
        self, dashboard_id: int, bookmark_id: int
    ) -> Dashboard:
        """Remove a report from a dashboard.

        Args:
            dashboard_id: Dashboard identifier.
            bookmark_id: Bookmark/report identifier to remove.

        Returns:
            The updated ``Dashboard``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard or bookmark not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            updated = ws.remove_report_from_dashboard(12345, 42)
            ```
        """
        client = self._require_api_client()
        raw = client.remove_report_from_dashboard(dashboard_id, bookmark_id)
        return validate_response_model(
            Dashboard, raw, endpoint="remove_report_from_dashboard"
        )

    def add_report_to_dashboard(self, dashboard_id: int, bookmark_id: int) -> Dashboard:
        """Add a report to a dashboard.

        Clones the specified bookmark onto the dashboard. The cloned report
        appears as a new card in the dashboard layout.

        Args:
            dashboard_id: Dashboard identifier.
            bookmark_id: Bookmark/report identifier to add.

        Returns:
            The updated ``Dashboard``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard or bookmark not found (404).
            ServerError: Server-side errors (5xx).
            MixpanelHeadlessError: If the API response is not a valid dashboard dict.

        Example:
            ```python
            ws = Workspace()
            updated = ws.add_report_to_dashboard(12345, 42)
            ```
        """
        client = self._require_api_client()
        raw = client.add_report_to_dashboard(dashboard_id, bookmark_id)
        if not isinstance(raw, dict) or "id" not in raw:
            raise MixpanelHeadlessError(
                "Unexpected response from add_report_to_dashboard: "
                f"expected dashboard dict with 'id', got {raw!r}",
            )
        return validate_response_model(
            Dashboard, raw, endpoint="add_report_to_dashboard"
        )

    def list_blueprint_templates(
        self, *, include_reports: bool = False
    ) -> list[BlueprintTemplate]:
        """List available dashboard blueprint templates.

        Args:
            include_reports: Whether to include report details.

        Returns:
            List of ``BlueprintTemplate`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            templates = ws.list_blueprint_templates()
            ```
        """
        client = self._require_api_client()
        raw = client.list_blueprint_templates(include_reports=include_reports)
        return validate_response_models(
            BlueprintTemplate, raw, endpoint="list_blueprint_templates"
        )

    def create_blueprint(self, template_type: str) -> Dashboard:
        """Create a dashboard from a blueprint template.

        Args:
            template_type: Blueprint template type identifier.

        Returns:
            The newly created ``Dashboard``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid template type (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dashboard = ws.create_blueprint("onboarding")
            ```
        """
        client = self._require_api_client()
        raw = client.create_blueprint(template_type)
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for create_blueprint",
            )
        return validate_response_model(Dashboard, raw, endpoint="create_blueprint")

    def get_blueprint_config(self, dashboard_id: int) -> BlueprintConfig:
        """Get the blueprint configuration for a dashboard.

        Args:
            dashboard_id: Dashboard identifier.

        Returns:
            ``BlueprintConfig`` with template variables.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            config = ws.get_blueprint_config(12345)
            ```
        """
        client = self._require_api_client()
        raw = client.get_blueprint_config(dashboard_id)
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for get_blueprint_config",
            )
        return validate_response_model(
            BlueprintConfig, raw, endpoint="get_blueprint_config"
        )

    def update_blueprint_cohorts(self, cohorts: list[dict[str, Any]]) -> None:
        """Update cohorts for blueprint configuration.

        Args:
            cohorts: List of cohort configuration dicts.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid cohort configuration (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.update_blueprint_cohorts([{"id": 1, "name": "Test"}])
            ```
        """
        client = self._require_api_client()
        client.update_blueprint_cohorts(cohorts)

    def finalize_blueprint(self, params: BlueprintFinishParams) -> Dashboard:
        """Finalize a blueprint dashboard with cards.

        Args:
            params: Blueprint finalization parameters.

        Returns:
            The finalized ``Dashboard``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid parameters (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dashboard = ws.finalize_blueprint(
                BlueprintFinishParams(
                    dashboard_id=1,
                    cards=[BlueprintCard(card_type="report", bookmark_id=42)],
                )
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True, by_alias=True)
        raw = client.finalize_blueprint(body)
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for finalize_blueprint",
            )
        return validate_response_model(Dashboard, raw, endpoint="finalize_blueprint")

    def create_rca_dashboard(self, params: CreateRcaDashboardParams) -> Dashboard:
        """Create an RCA (Root Cause Analysis) dashboard.

        Args:
            params: RCA dashboard parameters.

        Returns:
            The newly created ``Dashboard``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid parameters (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dashboard = ws.create_rca_dashboard(
                CreateRcaDashboardParams(
                    rca_source_id=42,
                    rca_source_data=RcaSourceData(source_type="anomaly"),
                )
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True, by_alias=True)
        raw = client.create_rca_dashboard(body)
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for create_rca_dashboard",
            )
        return validate_response_model(Dashboard, raw, endpoint="create_rca_dashboard")

    def get_bookmark_dashboard_ids(self, bookmark_id: int) -> list[int]:
        """Get dashboard IDs containing a bookmark/report.

        Args:
            bookmark_id: Bookmark identifier.

        Returns:
            List of dashboard IDs.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Bookmark not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dash_ids = ws.get_bookmark_dashboard_ids(42)
            ```
        """
        client = self._require_api_client()
        return client.get_bookmark_dashboard_ids(bookmark_id)

    def get_dashboard_erf(self, dashboard_id: int) -> dict[str, Any]:
        """Get ERF data for a dashboard.

        Args:
            dashboard_id: Dashboard identifier.

        Returns:
            Dict with ERF metrics data.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            erf = ws.get_dashboard_erf(12345)
            ```
        """
        client = self._require_api_client()
        return client.get_dashboard_erf(dashboard_id)

    def update_report_link(
        self,
        dashboard_id: int,
        report_link_id: int,
        params: UpdateReportLinkParams,
    ) -> None:
        """Update a report link on a dashboard.

        Args:
            dashboard_id: Dashboard identifier.
            report_link_id: Report link identifier.
            params: Update parameters.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard or link not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.update_report_link(
                12345, 42, UpdateReportLinkParams(link_type="embedded")
            )
            ```
        """
        client = self._require_api_client()
        client.update_report_link(
            dashboard_id,
            report_link_id,
            params.model_dump(by_alias=True, exclude_none=True),
        )

    def update_text_card(
        self,
        dashboard_id: int,
        text_card_id: int,
        params: UpdateTextCardParams,
    ) -> None:
        """Update a text card on a dashboard.

        Args:
            dashboard_id: Dashboard identifier.
            text_card_id: Text card identifier.
            params: Update parameters.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Dashboard or text card not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.update_text_card(
                12345, 99, UpdateTextCardParams(markdown="# Hello")
            )
            ```
        """
        client = self._require_api_client()
        client.update_text_card(
            dashboard_id,
            text_card_id,
            params.model_dump(exclude_none=True),
        )

    # =========================================================================
    # BOOKMARK/REPORT CRUD (Phase 024)
    # =========================================================================

    def list_bookmarks_v2(
        self,
        *,
        bookmark_type: BookmarkType | None = None,
        ids: list[int] | None = None,
    ) -> list[Bookmark]:
        """List bookmarks/reports via the App API v2 endpoint.

        Args:
            bookmark_type: Optional report type filter (e.g., ``"funnels"``).
            ids: Optional list of bookmark IDs to filter by.

        Returns:
            List of ``Bookmark`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            reports = ws.list_bookmarks_v2(bookmark_type="funnels")
            for r in reports:
                print(f"{r.name} ({r.bookmark_type})")
            ```
        """
        client = self._require_api_client()
        raw = client.list_bookmarks_v2(bookmark_type=bookmark_type, ids=ids)
        return validate_response_models(Bookmark, raw, endpoint="list_bookmarks_v2")

    @staticmethod
    def _validate_bookmark_params_schema(
        raw: dict[str, Any],
        bookmark_type: str | None,
        *,
        partial: bool = False,
    ) -> list[ValidationError]:
        """Validate a bookmark ``params`` dict against the canonical schema.

        Helper shared by ``create_bookmark`` and ``update_bookmark``.
        Two modes:

        - ``partial=False`` (create-path): when ``bookmark_type`` resolves
          to a canonical root model (insights/funnels/retention/flows),
          validates the entire ``raw`` (minus ``sorting``) against that
          model. Required-field rules apply.
        - ``partial=True`` (update-path): validates each present top-level
          key in ``raw`` against its canonical sub-model. Missing keys
          are intentional and not flagged — partial updates legitimately
          omit fields.

        ``sorting`` is always routed through ``validate_sorting_block``
        (regardless of mode) so the ``S4_UNKNOWN_CHART_TYPE`` warning
        surfaces consistently. Pydantic alone would emit a hard
        ``S3_UNKNOWN_FIELD`` error for unknown chart-type keys.

        Args:
            raw: The bookmark ``params`` dict to validate.
            bookmark_type: The bookmark type (one of ``"insights"``,
                ``"funnels"``, ``"retention"``, ``"flows"``, ``"user"``)
                or ``None`` when unknown (e.g. on update calls).
            partial: When True, run per-key sub-model validation; when
                False (default), run full root-model validation.

        Returns:
            List of ``ValidationError`` instances (errors and warnings).
            Empty if the payload validates cleanly.
        """
        errors: list[ValidationError] = []

        # Sorting is always validated via the wrapper so unknown chart
        # types surface as S4 warnings, not S3 errors. Strip from raw
        # so root/sub-model validation doesn't double-validate it.
        sorting = raw.get("sorting")
        if sorting is not None:
            errors.extend(validate_sorting_block(sorting))
        raw_no_sorting = {k: v for k, v in raw.items() if k != "sorting"}

        if not partial and bookmark_type is not None:
            root = get_root_model_for_bookmark_type(bookmark_type)
            if root is not None:
                errors.extend(validate_with_pydantic(root, raw_no_sorting))
                return errors

        # Partial mode (or unknown root): per-key sub-model validation.
        for key, model in PARTIAL_UPDATE_SUB_MODELS.items():
            if key in raw_no_sorting:
                errors.extend(
                    validate_with_pydantic(model, raw_no_sorting[key], path_prefix=key)
                )
        return errors

    def create_bookmark(self, params: CreateBookmarkParams) -> Bookmark:
        """Create a new bookmark (saved report).

        Args:
            params: Bookmark creation parameters.  ``dashboard_id``
                is required by the Mixpanel v2 API.

        Returns:
            The newly created ``Bookmark``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            MixpanelHeadlessError: If ``params.dashboard_id`` is ``None``
                (required by the Mixpanel v2 API).
            BookmarkValidationError: If ``params.params`` fails
                client-side schema validation (mirrors Mixpanel's
                canonical Pydantic schema; raised before the API call).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid parameters (400, 422).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dashboard = ws.create_dashboard(
                CreateDashboardParams(title="My Dashboard")
            )
            report = ws.create_bookmark(CreateBookmarkParams(
                name="Signup Funnel",
                bookmark_type="funnels",
                params={"events": [{"event": "Signup"}]},
                dashboard_id=dashboard.id,
            ))
            ```
        """
        if params.dashboard_id is None:
            raise MixpanelHeadlessError(
                "dashboard_id is required when creating a bookmark. "
                "The Mixpanel v2 API requires every bookmark to be "
                "associated with a dashboard. Create a dashboard first "
                "with create_dashboard(), then pass its ID here.",
            )

        # Full Pydantic-schema validation against the canonical mirror
        # of Mixpanel's bookmark schema — catches malformed shapes
        # client-side before they're persisted with garbage that only
        # surfaces later at chart-render time.
        schema_errors = self._validate_bookmark_params_schema(
            params.params, params.bookmark_type
        )
        if any(e.severity == "error" for e in schema_errors):
            raise BookmarkValidationError(schema_errors)
        for w in (e for e in schema_errors if e.severity == "warning"):
            logger.warning(
                "create_bookmark validation warning: %s [%s]",
                w.message,
                w.code,
            )

        client = self._require_api_client()
        raw = client.create_bookmark(
            params.model_dump(by_alias=True, exclude_none=True)
        )
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for create_bookmark",
            )
        bookmark = validate_response_model(Bookmark, raw, endpoint="create_bookmark")

        # The v2 create endpoint associates the bookmark with the
        # dashboard in the database, but does NOT add it to the
        # dashboard's visual layout — that requires a separate
        # PATCH call.
        self.add_report_to_dashboard(params.dashboard_id, bookmark.id)

        return bookmark

    def get_bookmark(self, bookmark_id: int) -> Bookmark:
        """Get a single bookmark by ID.

        Args:
            bookmark_id: Bookmark identifier.

        Returns:
            The ``Bookmark`` object.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Bookmark not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            report = ws.get_bookmark(12345)
            ```
        """
        client = self._require_api_client()
        raw = client.get_bookmark(bookmark_id)
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for get_bookmark",
            )
        return validate_response_model(Bookmark, raw, endpoint="get_bookmark")

    def update_bookmark(
        self, bookmark_id: int, params: UpdateBookmarkParams
    ) -> Bookmark:
        """Update an existing bookmark.

        Args:
            bookmark_id: Bookmark identifier.
            params: Fields to update.

        Returns:
            The updated ``Bookmark``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            BookmarkValidationError: If ``params.params`` (when supplied)
                fails partial-mode client-side schema validation
                (mirrors Mixpanel's canonical schema for the keys that
                ARE present; raised before the API call).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Bookmark not found or invalid params (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            updated = ws.update_bookmark(
                12345, UpdateBookmarkParams(name="Renamed")
            )
            ```
        """
        # Partial-aware Pydantic validation: each present top-level key
        # in ``params.params`` is checked against its canonical sub-model.
        # Missing top-level keys are intentional (partial updates) and
        # not flagged. Catches the same malformations the create-path
        # catches on the keys that ARE present (chartType typos,
        # missing colSortAttrs, extra segmentation field, etc.).
        if params.params is not None:
            schema_errors = self._validate_bookmark_params_schema(
                params.params, bookmark_type=None, partial=True
            )
            if any(e.severity == "error" for e in schema_errors):
                raise BookmarkValidationError(schema_errors)
            for w in (e for e in schema_errors if e.severity == "warning"):
                logger.warning(
                    "update_bookmark validation warning: %s [%s]",
                    w.message,
                    w.code,
                )

        client = self._require_api_client()
        raw = client.update_bookmark(bookmark_id, params.model_dump(exclude_none=True))
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for update_bookmark",
            )
        return validate_response_model(Bookmark, raw, endpoint="update_bookmark")

    def delete_bookmark(self, bookmark_id: int) -> None:
        """Delete a bookmark.

        Args:
            bookmark_id: Bookmark identifier.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Bookmark not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_bookmark(12345)
            ```
        """
        client = self._require_api_client()
        client.delete_bookmark(bookmark_id)

    def bulk_delete_bookmarks(self, ids: list[int]) -> None:
        """Delete multiple bookmarks.

        Args:
            ids: List of bookmark IDs to delete.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: One or more IDs not found (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.bulk_delete_bookmarks([1, 2, 3])
            ```
        """
        client = self._require_api_client()
        client.bulk_delete_bookmarks(ids)

    def bulk_update_bookmarks(self, entries: list[BulkUpdateBookmarkEntry]) -> None:
        """Update multiple bookmarks.

        Args:
            entries: List of bookmark update entries.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid entries or IDs not found (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.bulk_update_bookmarks([
                BulkUpdateBookmarkEntry(id=1, name="Renamed"),
            ])
            ```
        """
        client = self._require_api_client()
        client.bulk_update_bookmarks([e.model_dump(exclude_none=True) for e in entries])

    def bookmark_linked_dashboard_ids(self, bookmark_id: int) -> list[int]:
        """Get dashboard IDs linked to a bookmark.

        Args:
            bookmark_id: Bookmark identifier.

        Returns:
            List of dashboard IDs.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Bookmark not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dash_ids = ws.bookmark_linked_dashboard_ids(42)
            ```
        """
        client = self._require_api_client()
        return client.bookmark_linked_dashboard_ids(bookmark_id)

    def get_bookmark_history(
        self,
        bookmark_id: int,
        *,
        cursor: str | None = None,
        page_size: int | None = None,
    ) -> BookmarkHistoryResponse:
        """Get the change history for a bookmark.

        Args:
            bookmark_id: Bookmark identifier.
            cursor: Opaque pagination cursor.
            page_size: Maximum entries per page.

        Returns:
            ``BookmarkHistoryResponse`` with results and pagination.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Bookmark not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            history = ws.get_bookmark_history(12345, page_size=10)
            ```
        """
        client = self._require_api_client()
        raw = client.get_bookmark_history(
            bookmark_id, cursor=cursor, page_size=page_size
        )
        return validate_response_model(
            BookmarkHistoryResponse, raw, endpoint="get_bookmark_history"
        )

    # =========================================================================
    # COHORT CRUD (Phase 024)
    # =========================================================================

    def list_cohorts_full(
        self,
        *,
        data_group_id: str | None = None,
        ids: list[int] | None = None,
    ) -> list[Cohort]:
        """List cohorts via the App API (full detail).

        Unlike ``cohorts()`` which uses the discovery endpoint, this method
        uses the App API and returns full ``Cohort`` objects with all metadata.

        Args:
            data_group_id: Optional data group filter.
            ids: Optional list of cohort IDs to filter by.

        Returns:
            List of ``Cohort`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            cohorts = ws.list_cohorts_full()
            for c in cohorts:
                print(f"{c.name} ({c.count} users)")
            ```
        """
        client = self._require_api_client()
        raw = client.list_cohorts_app(data_group_id=data_group_id, ids=ids)
        return validate_response_models(Cohort, raw, endpoint="list_cohorts_full")

    def get_cohort(self, cohort_id: int) -> Cohort:
        """Get a single cohort by ID via the App API.

        Args:
            cohort_id: Cohort identifier.

        Returns:
            The ``Cohort`` object.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Cohort not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            cohort = ws.get_cohort(12345)
            ```
        """
        client = self._require_api_client()
        raw = client.get_cohort(cohort_id)
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for get_cohort",
            )
        return validate_response_model(Cohort, raw, endpoint="get_cohort")

    def create_cohort(self, params: CreateCohortParams) -> Cohort:
        """Create a new cohort.

        Args:
            params: Cohort creation parameters.

        Returns:
            The newly created ``Cohort``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid parameters (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            cohort = ws.create_cohort(
                CreateCohortParams(name="Power Users")
            )
            ```
        """
        client = self._require_api_client()
        raw = client.create_cohort(params.model_dump(exclude_none=True))
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for create_cohort",
            )
        return validate_response_model(Cohort, raw, endpoint="create_cohort")

    def update_cohort(self, cohort_id: int, params: UpdateCohortParams) -> Cohort:
        """Update an existing cohort.

        Args:
            cohort_id: Cohort identifier.
            params: Fields to update.

        Returns:
            The updated ``Cohort``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Cohort not found or invalid params (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            updated = ws.update_cohort(
                12345, UpdateCohortParams(name="Renamed")
            )
            ```
        """
        client = self._require_api_client()
        raw = client.update_cohort(cohort_id, params.model_dump(exclude_none=True))
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for update_cohort",
            )
        return validate_response_model(Cohort, raw, endpoint="update_cohort")

    def delete_cohort(self, cohort_id: int) -> None:
        """Delete a cohort.

        Args:
            cohort_id: Cohort identifier.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Cohort not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_cohort(12345)
            ```
        """
        client = self._require_api_client()
        client.delete_cohort(cohort_id)

    def bulk_delete_cohorts(self, ids: list[int]) -> None:
        """Delete multiple cohorts.

        Args:
            ids: List of cohort IDs to delete.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: One or more IDs not found (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.bulk_delete_cohorts([1, 2, 3])
            ```
        """
        client = self._require_api_client()
        client.bulk_delete_cohorts(ids)

    def bulk_update_cohorts(self, entries: list[BulkUpdateCohortEntry]) -> None:
        """Update multiple cohorts.

        Args:
            entries: List of cohort update entries.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid entries or IDs not found (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.bulk_update_cohorts([
                BulkUpdateCohortEntry(id=1, name="Renamed"),
            ])
            ```
        """
        client = self._require_api_client()
        client.bulk_update_cohorts([e.model_dump(exclude_none=True) for e in entries])

    # =========================================================================
    # FEATURE FLAG CRUD (Phase 025)
    # =========================================================================

    def list_feature_flags(
        self, *, include_archived: bool = False
    ) -> list[FeatureFlag]:
        """List feature flags for the current project/workspace.

        Args:
            include_archived: When True, include archived flags.

        Returns:
            List of ``FeatureFlag`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            flags = ws.list_feature_flags()
            for f in flags:
                print(f"{f.name} ({f.key})")
            ```
        """
        client = self._require_api_client()
        raw = client.list_feature_flags(include_archived=include_archived)
        return validate_response_models(FeatureFlag, raw, endpoint="list_feature_flags")

    def create_feature_flag(self, params: CreateFeatureFlagParams) -> FeatureFlag:
        """Create a new feature flag.

        Args:
            params: Flag creation parameters.

        Returns:
            The newly created ``FeatureFlag``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Duplicate key or invalid parameters (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            flag = ws.create_feature_flag(
                CreateFeatureFlagParams(name="Dark Mode", key="dark_mode")
            )
            ```
        """
        client = self._require_api_client()
        raw = client.create_feature_flag(params.model_dump(exclude_none=True))
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for create_feature_flag",
            )
        return validate_response_model(FeatureFlag, raw, endpoint="create_feature_flag")

    def get_feature_flag(self, flag_id: str) -> FeatureFlag:
        """Get a single feature flag by ID.

        Args:
            flag_id: Feature flag UUID.

        Returns:
            The ``FeatureFlag`` object.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Flag not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            flag = ws.get_feature_flag("abc-123-uuid")
            ```
        """
        client = self._require_api_client()
        raw = client.get_feature_flag(flag_id)
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for get_feature_flag",
            )
        return validate_response_model(FeatureFlag, raw, endpoint="get_feature_flag")

    def update_feature_flag(
        self, flag_id: str, params: UpdateFeatureFlagParams
    ) -> FeatureFlag:
        """Update a feature flag (full replacement, PUT semantics).

        Args:
            flag_id: Feature flag UUID.
            params: Complete flag configuration.

        Returns:
            The updated ``FeatureFlag``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Flag not found or invalid params (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            updated = ws.update_feature_flag(
                "abc-123", UpdateFeatureFlagParams(
                    name="X", key="x",
                    status=FeatureFlagStatus.ENABLED,
                    ruleset={"variants": []},
                )
            )
            ```
        """
        client = self._require_api_client()
        raw = client.update_feature_flag(flag_id, params.model_dump(exclude_none=True))
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for update_feature_flag",
            )
        return validate_response_model(FeatureFlag, raw, endpoint="update_feature_flag")

    def delete_feature_flag(self, flag_id: str) -> None:
        """Delete a feature flag.

        Args:
            flag_id: Feature flag UUID.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Flag not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_feature_flag("abc-123-uuid")
            ```
        """
        client = self._require_api_client()
        client.delete_feature_flag(flag_id)

    # =========================================================================
    # FEATURE FLAG LIFECYCLE (Phase 025)
    # =========================================================================

    def archive_feature_flag(self, flag_id: str) -> None:
        """Archive a feature flag (soft-delete).

        Args:
            flag_id: Feature flag UUID.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Flag not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.archive_feature_flag("abc-123-uuid")
            ```
        """
        client = self._require_api_client()
        client.archive_feature_flag(flag_id)

    def restore_feature_flag(self, flag_id: str) -> FeatureFlag:
        """Restore an archived feature flag.

        Args:
            flag_id: Feature flag UUID.

        Returns:
            The restored ``FeatureFlag``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Flag not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            restored = ws.restore_feature_flag("abc-123-uuid")
            ```
        """
        client = self._require_api_client()
        raw = client.restore_feature_flag(flag_id)
        return validate_response_model(
            FeatureFlag, raw, endpoint="restore_feature_flag"
        )

    def duplicate_feature_flag(self, flag_id: str) -> FeatureFlag:
        """Duplicate a feature flag.

        Args:
            flag_id: Feature flag UUID.

        Returns:
            The newly created duplicate ``FeatureFlag``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Flag not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dup = ws.duplicate_feature_flag("abc-123-uuid")
            ```
        """
        client = self._require_api_client()
        raw = client.duplicate_feature_flag(flag_id)
        return validate_response_model(
            FeatureFlag, raw, endpoint="duplicate_feature_flag"
        )

    # =========================================================================
    # FEATURE FLAG OPERATIONS (Phase 025)
    # =========================================================================

    def set_flag_test_users(self, flag_id: str, params: SetTestUsersParams) -> None:
        """Set test user variant overrides for a feature flag.

        Args:
            flag_id: Feature flag UUID.
            params: Test user mapping.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Flag not found (404) or invalid payload (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.set_flag_test_users(
                "abc-123",
                SetTestUsersParams(users={"on": "user-1"}),
            )
            ```
        """
        client = self._require_api_client()
        client.set_flag_test_users(flag_id, params.model_dump())

    def get_flag_history(
        self,
        flag_id: str,
        *,
        page: str | None = None,
        page_size: int | None = None,
    ) -> FlagHistoryResponse:
        """Get paginated change history for a feature flag.

        Args:
            flag_id: Feature flag UUID.
            page: Pagination cursor.
            page_size: Results per page.

        Returns:
            ``FlagHistoryResponse`` with events and count.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Flag not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            history = ws.get_flag_history("abc-123", page_size=50)
            ```
        """
        client = self._require_api_client()
        query_params: dict[str, str] = {}
        if page is not None:
            query_params["page"] = page
        if page_size is not None:
            query_params["page_size"] = str(page_size)
        raw = client.get_flag_history(
            flag_id, params=query_params if query_params else None
        )
        return validate_response_model(
            FlagHistoryResponse, raw, endpoint="get_flag_history"
        )

    def get_flag_limits(self) -> FlagLimitsResponse:
        """Get account-level feature flag limits and usage.

        Returns:
            ``FlagLimitsResponse`` with limit, usage, trial, and contract status.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            limits = ws.get_flag_limits()
            print(f"{limits.current_usage}/{limits.limit}")
            ```
        """
        client = self._require_api_client()
        raw = client.get_flag_limits()
        return validate_response_model(
            FlagLimitsResponse, raw, endpoint="get_flag_limits"
        )

    # =========================================================================
    # EXPERIMENT CRUD (Phase 025)
    # =========================================================================

    def list_experiments(self, *, include_archived: bool = False) -> list[Experiment]:
        """List experiments for the current project.

        Args:
            include_archived: When True, include archived experiments.

        Returns:
            List of ``Experiment`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            experiments = ws.list_experiments()
            for e in experiments:
                print(f"{e.name} (status={e.status})")
            ```
        """
        client = self._require_api_client()
        raw = client.list_experiments(include_archived=include_archived)
        return validate_response_models(Experiment, raw, endpoint="list_experiments")

    def create_experiment(self, params: CreateExperimentParams) -> Experiment:
        """Create a new experiment in Draft status.

        Args:
            params: Experiment creation parameters.

        Returns:
            The newly created ``Experiment``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid parameters (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            exp = ws.create_experiment(
                CreateExperimentParams(name="Checkout Flow Test")
            )
            ```
        """
        client = self._require_api_client()
        raw = client.create_experiment(params.model_dump(exclude_none=True))
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for create_experiment",
            )
        return validate_response_model(Experiment, raw, endpoint="create_experiment")

    def get_experiment(self, experiment_id: str) -> Experiment:
        """Get a single experiment by ID.

        Args:
            experiment_id: Experiment UUID.

        Returns:
            The ``Experiment`` object.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Experiment not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            exp = ws.get_experiment("xyz-456-uuid")
            ```
        """
        client = self._require_api_client()
        raw = client.get_experiment(experiment_id)
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for get_experiment",
            )
        return validate_response_model(Experiment, raw, endpoint="get_experiment")

    def update_experiment(
        self, experiment_id: str, params: UpdateExperimentParams
    ) -> Experiment:
        """Update an experiment (PATCH semantics).

        Args:
            experiment_id: Experiment UUID.
            params: Fields to update.

        Returns:
            The updated ``Experiment``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Experiment not found or invalid params (400, 404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            updated = ws.update_experiment(
                "xyz-456", UpdateExperimentParams(description="Updated")
            )
            ```
        """
        client = self._require_api_client()
        raw = client.update_experiment(
            experiment_id, params.model_dump(exclude_none=True)
        )
        if raw is None:
            raise MixpanelHeadlessError(
                "API returned empty response for update_experiment",
            )
        return validate_response_model(Experiment, raw, endpoint="update_experiment")

    def delete_experiment(self, experiment_id: str) -> None:
        """Delete an experiment.

        Args:
            experiment_id: Experiment UUID.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Experiment not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_experiment("xyz-456-uuid")
            ```
        """
        client = self._require_api_client()
        client.delete_experiment(experiment_id)

    # =========================================================================
    # EXPERIMENT LIFECYCLE (Phase 025)
    # =========================================================================

    def launch_experiment(self, experiment_id: str) -> Experiment:
        """Launch an experiment (Draft → Active).

        Args:
            experiment_id: Experiment UUID.

        Returns:
            The launched ``Experiment`` with updated status.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid state transition (400) or not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            launched = ws.launch_experiment("xyz-456-uuid")
            ```
        """
        client = self._require_api_client()
        raw = client.launch_experiment(experiment_id)
        return validate_response_model(Experiment, raw, endpoint="launch_experiment")

    def conclude_experiment(
        self,
        experiment_id: str,
        *,
        params: ExperimentConcludeParams | None = None,
    ) -> Experiment:
        """Conclude an experiment (Active → Concluded).

        Always sends a JSON body (empty ``{}`` if no params).

        Args:
            experiment_id: Experiment UUID.
            params: Optional conclude parameters (e.g. end date override).

        Returns:
            The concluded ``Experiment``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid state transition (400) or not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            concluded = ws.conclude_experiment("xyz-456-uuid")
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True) if params else {}
        raw = client.conclude_experiment(experiment_id, body)
        return validate_response_model(Experiment, raw, endpoint="conclude_experiment")

    def decide_experiment(
        self, experiment_id: str, params: ExperimentDecideParams
    ) -> Experiment:
        """Record the experiment decision (Concluded → Success/Fail).

        Args:
            experiment_id: Experiment UUID.
            params: Decision parameters (success, variant, message).

        Returns:
            The decided ``Experiment`` with terminal status.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid state transition (400) or not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            decided = ws.decide_experiment(
                "xyz-456",
                ExperimentDecideParams(success=True, variant="simplified"),
            )
            ```
        """
        client = self._require_api_client()
        raw = client.decide_experiment(
            experiment_id, params.model_dump(exclude_none=True)
        )
        return validate_response_model(Experiment, raw, endpoint="decide_experiment")

    # =========================================================================
    # EXPERIMENT MANAGEMENT (Phase 025)
    # =========================================================================

    def archive_experiment(self, experiment_id: str) -> None:
        """Archive an experiment.

        Args:
            experiment_id: Experiment UUID.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Experiment not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.archive_experiment("xyz-456-uuid")
            ```
        """
        client = self._require_api_client()
        client.archive_experiment(experiment_id)

    def restore_experiment(self, experiment_id: str) -> Experiment:
        """Restore an archived experiment.

        Args:
            experiment_id: Experiment UUID.

        Returns:
            The restored ``Experiment``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Experiment not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            restored = ws.restore_experiment("xyz-456-uuid")
            ```
        """
        client = self._require_api_client()
        raw = client.restore_experiment(experiment_id)
        return validate_response_model(Experiment, raw, endpoint="restore_experiment")

    def duplicate_experiment(
        self,
        experiment_id: str,
        params: DuplicateExperimentParams,
    ) -> Experiment:
        """Duplicate an experiment.

        A name is required because the Mixpanel API returns an empty
        response body when duplicating without one.

        Args:
            experiment_id: Experiment UUID.
            params: Duplication parameters (``name`` is required).

        Returns:
            The newly created duplicate ``Experiment``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Experiment not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            dup = ws.duplicate_experiment(
                "xyz-456-uuid",
                DuplicateExperimentParams(name="Copy"),
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.duplicate_experiment(experiment_id, body)
        return validate_response_model(Experiment, raw, endpoint="duplicate_experiment")

    def list_erf_experiments(self) -> list[dict[str, Any]]:
        """List experiments in ERF (Experiment Results Framework) format.

        Returns:
            List of experiment dicts in ERF format.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            erf = ws.list_erf_experiments()
            ```
        """
        client = self._require_api_client()
        return client.list_erf_experiments()

    # =========================================================================
    # Annotations (Phase 026)
    # =========================================================================

    def list_annotations(
        self,
        *,
        from_date: str | None = None,
        to_date: str | None = None,
        tags: list[int] | None = None,
    ) -> list[Annotation]:
        """List timeline annotations for the project.

        Args:
            from_date: Start date filter (ISO format, e.g. ``"2026-01-01"``).
            to_date: End date filter (ISO format, e.g. ``"2026-03-31"``).
            tags: Tag IDs to filter by.

        Returns:
            List of ``Annotation`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            annotations = ws.list_annotations(from_date="2026-01-01")
            for ann in annotations:
                print(f"{ann.date}: {ann.description}")
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_annotations(
            from_date=from_date, to_date=to_date, tags=tags
        )
        return validate_response_models(
            Annotation, raw_list, endpoint="list_annotations"
        )

    def create_annotation(self, params: CreateAnnotationParams) -> Annotation:
        """Create a new timeline annotation.

        Args:
            params: Annotation creation parameters (date, description required).

        Returns:
            The created ``Annotation``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ann = ws.create_annotation(
                CreateAnnotationParams(
                    date="2026-03-31", description="v2.5 release"
                )
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.create_annotation(body)
        return validate_response_model(Annotation, raw, endpoint="create_annotation")

    def get_annotation(self, annotation_id: int) -> Annotation:
        """Get a single annotation by ID.

        Args:
            annotation_id: Annotation ID.

        Returns:
            The ``Annotation`` object.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Annotation not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ann = ws.get_annotation(42)
            print(ann.description)
            ```
        """
        client = self._require_api_client()
        raw = client.get_annotation(annotation_id)
        return validate_response_model(Annotation, raw, endpoint="get_annotation")

    def update_annotation(
        self, annotation_id: int, params: UpdateAnnotationParams
    ) -> Annotation:
        """Update an annotation (PATCH semantics).

        Args:
            annotation_id: Annotation ID.
            params: Fields to update (description, tags).

        Returns:
            The updated ``Annotation``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Annotation not found (404) or validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ann = ws.update_annotation(
                42, UpdateAnnotationParams(description="Updated text")
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.update_annotation(annotation_id, body)
        return validate_response_model(Annotation, raw, endpoint="update_annotation")

    def delete_annotation(self, annotation_id: int) -> None:
        """Delete an annotation.

        Args:
            annotation_id: Annotation ID.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Annotation not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_annotation(42)
            ```
        """
        client = self._require_api_client()
        client.delete_annotation(annotation_id)

    def list_annotation_tags(self) -> list[AnnotationTag]:
        """List annotation tags for the project.

        Returns:
            List of ``AnnotationTag`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            tags = ws.list_annotation_tags()
            for tag in tags:
                print(tag.name)
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_annotation_tags()
        return validate_response_models(
            AnnotationTag, raw_list, endpoint="list_annotation_tags"
        )

    def create_annotation_tag(self, params: CreateAnnotationTagParams) -> AnnotationTag:
        """Create a new annotation tag.

        Args:
            params: Tag creation parameters (name required).

        Returns:
            The created ``AnnotationTag``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            tag = ws.create_annotation_tag(
                CreateAnnotationTagParams(name="releases")
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.create_annotation_tag(body)
        return validate_response_model(
            AnnotationTag, raw, endpoint="create_annotation_tag"
        )

    # =========================================================================
    # Webhook CRUD (Phase 026)
    # =========================================================================

    def list_webhooks(self) -> list[ProjectWebhook]:
        """List all webhooks for the current project.

        Returns:
            List of ``ProjectWebhook`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            webhooks = ws.list_webhooks()
            for wh in webhooks:
                print(f"{wh.name} -> {wh.url}")
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_webhooks()
        return validate_response_models(
            ProjectWebhook, raw_list, endpoint="list_webhooks"
        )

    def create_webhook(self, params: CreateWebhookParams) -> WebhookMutationResult:
        """Create a new webhook.

        Args:
            params: Webhook creation parameters.

        Returns:
            ``WebhookMutationResult`` with the new webhook's id and name.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            result = ws.create_webhook(
                CreateWebhookParams(name="Pipeline", url="https://example.com/hook")
            )
            print(result.id)
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.create_webhook(body)
        return validate_response_model(
            WebhookMutationResult, raw, endpoint="create_webhook"
        )

    def update_webhook(
        self, webhook_id: str, params: UpdateWebhookParams
    ) -> WebhookMutationResult:
        """Update an existing webhook.

        Args:
            webhook_id: Webhook UUID string.
            params: Fields to update (PATCH semantics).

        Returns:
            ``WebhookMutationResult`` with the updated webhook's id and name.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Webhook not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            result = ws.update_webhook(
                "wh-uuid-123",
                UpdateWebhookParams(name="Renamed Hook"),
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.update_webhook(webhook_id, body)
        return validate_response_model(
            WebhookMutationResult, raw, endpoint="update_webhook"
        )

    def delete_webhook(self, webhook_id: str) -> None:
        """Delete a webhook.

        Args:
            webhook_id: Webhook UUID string.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Webhook not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_webhook("wh-uuid-123")
            ```
        """
        client = self._require_api_client()
        client.delete_webhook(webhook_id)

    def test_webhook(self, params: WebhookTestParams) -> WebhookTestResult:
        """Test webhook connectivity.

        Args:
            params: Webhook test parameters (url is required).

        Returns:
            ``WebhookTestResult`` with success, status_code, and message.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            result = ws.test_webhook(
                WebhookTestParams(url="https://example.com/hook")
            )
            if result.success:
                print("Webhook is reachable")
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.test_webhook(body)
        return validate_response_model(WebhookTestResult, raw, endpoint="test_webhook")

    # =========================================================================
    # Alert CRUD (Phase 026)
    # =========================================================================

    def list_alerts(
        self,
        *,
        bookmark_id: int | None = None,
        skip_user_filter: bool | None = None,
    ) -> list[CustomAlert]:
        """List custom alerts for the current project.

        Args:
            bookmark_id: Filter alerts by linked bookmark ID.
            skip_user_filter: If True, list alerts for all users.

        Returns:
            List of ``CustomAlert`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            alerts = ws.list_alerts()
            for alert in alerts:
                print(f"{alert.name} (paused={alert.paused})")
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_alerts(
            bookmark_id=bookmark_id, skip_user_filter=skip_user_filter
        )
        return validate_response_models(CustomAlert, raw_list, endpoint="list_alerts")

    def create_alert(self, params: CreateAlertParams) -> CustomAlert:
        """Create a new custom alert.

        Args:
            params: Alert creation parameters (bookmark_id, name, condition,
                frequency, paused, and subscriptions are required).

        Returns:
            The created ``CustomAlert``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            alert = ws.create_alert(
                CreateAlertParams(
                    bookmark_id=123,
                    name="Daily signups drop",
                    condition={"operator": "less_than", "value": 100},
                    frequency=86400,
                    paused=False,
                    subscriptions=[{"type": "email", "value": "team@co.com"}],
                )
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.create_alert(body)
        return validate_response_model(CustomAlert, raw, endpoint="create_alert")

    def get_alert(self, alert_id: int) -> CustomAlert:
        """Get a single custom alert by ID.

        Args:
            alert_id: Alert ID (integer).

        Returns:
            The ``CustomAlert`` object.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Alert not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            alert = ws.get_alert(42)
            print(alert.name)
            ```
        """
        client = self._require_api_client()
        raw = client.get_alert(alert_id)
        return validate_response_model(CustomAlert, raw, endpoint="get_alert")

    def update_alert(self, alert_id: int, params: UpdateAlertParams) -> CustomAlert:
        """Update a custom alert (PATCH semantics).

        Args:
            alert_id: Alert ID (integer).
            params: Fields to update.

        Returns:
            The updated ``CustomAlert``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Alert not found (404) or validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            alert = ws.update_alert(
                42, UpdateAlertParams(name="Renamed alert")
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.update_alert(alert_id, body)
        return validate_response_model(CustomAlert, raw, endpoint="update_alert")

    def delete_alert(self, alert_id: int) -> None:
        """Delete a custom alert.

        Args:
            alert_id: Alert ID (integer).

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Alert not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_alert(42)
            ```
        """
        client = self._require_api_client()
        client.delete_alert(alert_id)

    def bulk_delete_alerts(self, ids: list[int]) -> None:
        """Bulk-delete custom alerts.

        Args:
            ids: List of alert IDs to delete.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.bulk_delete_alerts([1, 2, 3])
            ```
        """
        client = self._require_api_client()
        client.bulk_delete_alerts(ids)

    def get_alert_count(self, *, alert_type: str | None = None) -> AlertCount:
        """Get alert count and limits.

        Args:
            alert_type: Optional filter by alert type.

        Returns:
            ``AlertCount`` with count, limit, and is_below_limit.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            count = ws.get_alert_count()
            if count.is_below_limit:
                print(f"{count.anomaly_alerts_count}/{count.alert_limit}")
            ```
        """
        client = self._require_api_client()
        raw = client.get_alert_count(alert_type=alert_type)
        return validate_response_model(AlertCount, raw, endpoint="get_alert_count")

    def get_alert_history(
        self,
        alert_id: int,
        *,
        page_size: int | None = None,
        next_cursor: str | None = None,
        previous_cursor: str | None = None,
    ) -> AlertHistoryResponse:
        """Get alert trigger history (paginated).

        Args:
            alert_id: Alert ID (integer).
            page_size: Number of results per page.
            next_cursor: Cursor for the next page.
            previous_cursor: Cursor for the previous page.

        Returns:
            ``AlertHistoryResponse`` with results and pagination metadata.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Alert not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            history = ws.get_alert_history(42, page_size=10)
            for entry in history.results:
                print(entry)
            ```
        """
        client = self._require_api_client()
        raw = client.get_alert_history(
            alert_id,
            page_size=page_size,
            next_cursor=next_cursor,
            previous_cursor=previous_cursor,
        )
        return validate_response_model(
            AlertHistoryResponse, raw, endpoint="get_alert_history"
        )

    def test_alert(self, params: CreateAlertParams) -> dict[str, Any]:
        """Send a test alert notification.

        Args:
            params: Alert parameters for the test (same shape as create).

        Returns:
            Dictionary with test result status (opaque response).

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            result = ws.test_alert(
                CreateAlertParams(
                    bookmark_id=123, name="Test",
                    condition={}, frequency=86400,
                    paused=False, subscriptions=[],
                )
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        return client.test_alert(body)

    def get_alert_screenshot_url(self, gcs_key: str) -> AlertScreenshotResponse:
        """Get a signed URL for an alert screenshot.

        Args:
            gcs_key: GCS object key for the screenshot.

        Returns:
            ``AlertScreenshotResponse`` with the signed URL.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Screenshot not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            resp = ws.get_alert_screenshot_url("screenshots/abc.png")
            print(resp.signed_url)
            ```
        """
        client = self._require_api_client()
        raw = client.get_alert_screenshot_url(gcs_key)
        return validate_response_model(
            AlertScreenshotResponse, raw, endpoint="get_alert_screenshot_url"
        )

    def validate_alerts_for_bookmark(
        self, params: ValidateAlertsForBookmarkParams
    ) -> ValidateAlertsForBookmarkResponse:
        """Validate alerts against a bookmark configuration.

        Args:
            params: Validation parameters (alert_ids, bookmark_type,
                bookmark_params are required).

        Returns:
            ``ValidateAlertsForBookmarkResponse`` with per-alert validations
            and invalid count.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            resp = ws.validate_alerts_for_bookmark(
                ValidateAlertsForBookmarkParams(
                    alert_ids=[1, 2],
                    bookmark_type="insights",
                    bookmark_params={"event": "Signup"},
                )
            )
            if resp.invalid_count > 0:
                for v in resp.alert_validations:
                    if not v.valid:
                        print(f"{v.alert_name}: {v.reason}")
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.validate_alerts_for_bookmark(body)
        return validate_response_model(
            ValidateAlertsForBookmarkResponse,
            raw,
            endpoint="validate_alerts_for_bookmark",
        )

    # =============================================================================
    # Data Governance — Data Definitions / Lexicon (Phase 027)
    # =============================================================================

    def get_event_definitions(self, *, names: list[str]) -> list[EventDefinition]:
        """Get event definitions from Lexicon by name.

        Retrieves metadata (description, tags, visibility, etc.) for the
        specified events from the Mixpanel Lexicon.

        Args:
            names: List of event names to look up.

        Returns:
            List of ``EventDefinition`` objects for the requested events.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            defs = ws.get_event_definitions(names=["Signup", "Login"])
            for d in defs:
                print(f"{d.name}: {d.description}")
            ```
        """
        client = self._require_api_client()
        raw_list = client.get_event_definitions(names)
        return validate_response_models(
            EventDefinition, raw_list, endpoint="get_event_definitions"
        )

    def update_event_definition(
        self, event_name: str, params: UpdateEventDefinitionParams
    ) -> EventDefinition:
        """Update an event definition in Lexicon.

        Args:
            event_name: Name of the event to update.
            params: Fields to update (hidden, dropped, merged,
                verified, tags, display_name, description).

        Returns:
            The updated ``EventDefinition``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Event not found (404) or validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            definition = ws.update_event_definition(
                "Signup",
                UpdateEventDefinitionParams(description="User signed up"),
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True, by_alias=True)
        raw = client.update_event_definition(event_name, body)
        return validate_response_model(
            EventDefinition, raw, endpoint="update_event_definition"
        )

    def delete_event_definition(self, event_name: str) -> None:
        """Delete an event definition from Lexicon.

        Args:
            event_name: Name of the event to delete.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Event not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_event_definition("OldEvent")
            ```
        """
        client = self._require_api_client()
        client.delete_event_definition(event_name)

    def bulk_update_event_definitions(
        self, params: BulkUpdateEventsParams
    ) -> list[EventDefinition]:
        """Bulk-update event definitions in Lexicon.

        Args:
            params: Bulk update parameters containing a list of event
                updates (name + fields to change).

        Returns:
            List of updated ``EventDefinition`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            defs = ws.bulk_update_event_definitions(
                BulkUpdateEventsParams(events=[
                    {"name": "Signup", "description": "User signed up"},
                    {"name": "Login", "hidden": True},
                ])
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True, by_alias=True)
        raw_list = client.bulk_update_event_definitions(body)
        return validate_response_models(
            EventDefinition, raw_list, endpoint="bulk_update_event_definitions"
        )

    def get_property_definitions(
        self,
        *,
        names: list[str],
        resource_type: str | None = None,
    ) -> list[PropertyDefinition]:
        """Get property definitions from Lexicon by name.

        Retrieves metadata (description, tags, visibility, etc.) for the
        specified properties from the Mixpanel Lexicon. The Lexicon API
        looks up one name per request, so this method sends one request per
        distinct name. The match is exact. A name that the project neither
        tracks nor defines in Lexicon is left out of the result.

        Args:
            names: List of property names to look up.
            resource_type: Optional resource type filter (e.g. ``"event"``,
                ``"user"``, ``"groupprofile"``). Without it, the event
                property of each name is looked up.

        Returns:
            List of ``PropertyDefinition`` objects for the requested properties
            that exist, in the order of ``names``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            defs = ws.get_property_definitions(
                names=["plan_type", "country"],
                resource_type="event",
            )
            for d in defs:
                print(f"{d.name}: {d.description}")
            ```
        """
        client = self._require_api_client()
        raw_list = client.get_property_definitions(names, resource_type=resource_type)
        return validate_response_models(
            PropertyDefinition, raw_list, endpoint="get_property_definitions"
        )

    def update_property_definition(
        self, property_name: str, params: UpdatePropertyDefinitionParams
    ) -> PropertyDefinition:
        """Update a property definition in Lexicon.

        Args:
            property_name: Name of the property to update.
            params: Fields to update (hidden, dropped, merged, sensitive,
                display_name, description, example_value, resource_type).

        Returns:
            The updated ``PropertyDefinition``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Property not found (404) or validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            definition = ws.update_property_definition(
                "plan_type",
                UpdatePropertyDefinitionParams(description="User plan tier"),
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True, by_alias=True)
        raw = client.update_property_definition(property_name, body)
        return validate_response_model(
            PropertyDefinition, raw, endpoint="update_property_definition"
        )

    def bulk_update_property_definitions(
        self, params: BulkUpdatePropertiesParams
    ) -> list[PropertyDefinition]:
        """Bulk-update property definitions in Lexicon.

        Args:
            params: Bulk update parameters containing a list of property
                updates (name + fields to change).

        Returns:
            List of updated ``PropertyDefinition`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            defs = ws.bulk_update_property_definitions(
                BulkUpdatePropertiesParams(properties=[
                    BulkPropertyUpdate(
                        name="plan_type",
                        resource_type="User",
                        display_name="Plan Type",
                    ),
                    BulkPropertyUpdate(
                        name="$city",
                        resource_type="Event",
                        example_value="San Francisco",
                    ),
                ])
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True, by_alias=True)
        raw_list = client.bulk_update_property_definitions(body)
        return validate_response_models(
            PropertyDefinition, raw_list, endpoint="bulk_update_property_definitions"
        )

    # ---- Tags ----

    def list_lexicon_tags(self) -> list[LexiconTag]:
        """List all Lexicon tags.

        Returns:
            List of ``LexiconTag`` objects with ``id`` and ``name`` fields.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            tags = ws.list_lexicon_tags()
            for tag in tags:
                print(tag.name)
            ```

        Note:
            The list endpoint may return plain tag name strings without IDs.
            In that case, ``id`` is set to ``0`` as a sentinel value. Do not
            pass this sentinel to ``update_lexicon_tag()`` — use name-based
            operations (e.g. ``delete_lexicon_tag(tag.name)``) for tags
            obtained from this method.
        """
        client = self._require_api_client()
        raw_list = client.list_lexicon_tags()
        result: list[LexiconTag] = []
        for x in raw_list:
            if isinstance(x, str):
                # List endpoint returns plain tag name strings (no id);
                # id=0 is a sentinel — see docstring Note.
                result.append(LexiconTag(id=0, name=x))
            else:
                result.append(
                    validate_response_model(LexiconTag, x, endpoint="list_lexicon_tags")
                )
        return result

    def create_lexicon_tag(self, params: CreateTagParams) -> LexiconTag:
        """Create a new Lexicon tag.

        Args:
            params: Tag creation parameters (name is required).

        Returns:
            The created ``LexiconTag``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400) or tag already exists.
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            tag = ws.create_lexicon_tag(CreateTagParams(name="core-events"))
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.create_lexicon_tag(body)
        return validate_response_model(LexiconTag, raw, endpoint="create_lexicon_tag")

    def update_lexicon_tag(self, tag_id: int, params: UpdateTagParams) -> LexiconTag:
        """Update a Lexicon tag.

        Args:
            tag_id: Tag ID (integer).
            params: Fields to update (e.g. name).

        Returns:
            The updated ``LexiconTag``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Tag not found (404) or validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            tag = ws.update_lexicon_tag(
                5, UpdateTagParams(name="renamed-tag")
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.update_lexicon_tag(tag_id, body)
        return validate_response_model(LexiconTag, raw, endpoint="update_lexicon_tag")

    def delete_lexicon_tag(self, tag_name: str) -> None:
        """Delete a Lexicon tag by name.

        Args:
            tag_name: Name of the tag to delete.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Tag not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_lexicon_tag("deprecated-tag")
            ```
        """
        client = self._require_api_client()
        client.delete_lexicon_tag(tag_name)

    # =============================================================================
    # Data Governance — Drop Filters (Phase 027)
    # =============================================================================

    def list_drop_filters(self) -> list[DropFilter]:
        """List all drop filters.

        Returns:
            List of ``DropFilter`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            filters = ws.list_drop_filters()
            for f in filters:
                print(f"{f.event_name}: active={f.active}")
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_drop_filters()
        return validate_response_models(
            DropFilter, raw_list, endpoint="list_drop_filters"
        )

    def create_drop_filter(self, params: CreateDropFilterParams) -> list[DropFilter]:
        """Create a new drop filter.

        Args:
            params: Drop filter creation parameters.

        Returns:
            Full list of ``DropFilter`` objects after creation.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            filters = ws.create_drop_filter(
                CreateDropFilterParams(
                    event_name="Debug Event",
                    filters={"property": "env", "value": "test"},
                )
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw_list = client.create_drop_filter(body)
        return validate_response_models(
            DropFilter, raw_list, endpoint="create_drop_filter"
        )

    def update_drop_filter(self, params: UpdateDropFilterParams) -> list[DropFilter]:
        """Update a drop filter.

        Args:
            params: Drop filter update parameters (must include the filter ID).

        Returns:
            Full list of ``DropFilter`` objects after update.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Filter not found (404) or validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            filters = ws.update_drop_filter(
                UpdateDropFilterParams(
                    id=42, event_name="Debug Event v2"
                )
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw_list = client.update_drop_filter(body)
        return validate_response_models(
            DropFilter, raw_list, endpoint="update_drop_filter"
        )

    def delete_drop_filter(self, drop_filter_id: int) -> list[DropFilter]:
        """Delete a drop filter.

        Args:
            drop_filter_id: Drop filter ID (integer).

        Returns:
            Full list of remaining ``DropFilter`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Filter not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            remaining = ws.delete_drop_filter(42)
            ```
        """
        client = self._require_api_client()
        raw_list = client.delete_drop_filter(drop_filter_id)
        return validate_response_models(
            DropFilter, raw_list, endpoint="delete_drop_filter"
        )

    def get_drop_filter_limits(self) -> DropFilterLimitsResponse:
        """Get drop filter usage limits.

        Returns:
            ``DropFilterLimitsResponse`` with the maximum allowed
            drop filters for the project.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            limits = ws.get_drop_filter_limits()
            print(f"Drop filter limit: {limits.filter_limit}")
            ```
        """
        client = self._require_api_client()
        raw = client.get_drop_filter_limits()
        return validate_response_model(
            DropFilterLimitsResponse, raw, endpoint="get_drop_filter_limits"
        )

    # =============================================================================
    # Data Governance — Custom Properties (Phase 027)
    # =============================================================================

    def list_custom_properties(self) -> list[CustomProperty]:
        """List all custom properties.

        Returns:
            List of ``CustomProperty`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Server-side data corruption (e.g. invalid
                ``displayFormula`` on a custom property).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            props = ws.list_custom_properties()
            for p in props:
                print(f"{p.name}: {p.display_formula}")
            ```
        """
        client = self._require_api_client()
        try:
            raw_list = client.list_custom_properties()
        except QueryError as exc:
            # Detect server-side data corruption: the API fails to serialize
            # when a custom property has an invalid displayFormula.
            details = exc.details if isinstance(exc.details, dict) else {}
            body = details.get("response_body", {}) if isinstance(details, dict) else {}
            if isinstance(body, dict) and body.get("field") == "displayFormula":
                raise QueryError(
                    "list_custom_properties() failed: the project contains a "
                    "custom property with an invalid displayFormula "
                    "(server-side data corruption). Use "
                    "get_custom_property(id) to retrieve individual "
                    "properties, or contact Mixpanel support.",
                    status_code=exc.status_code,
                    response_body=exc.response_body,
                    request_method=exc.request_method,
                    request_url=exc.request_url,
                    request_params=exc.request_params,
                ) from exc
            raise
        return validate_response_models(
            CustomProperty, raw_list, endpoint="list_custom_properties"
        )

    def create_custom_property(
        self, params: CreateCustomPropertyParams
    ) -> CustomProperty:
        """Create a new custom property.

        Args:
            params: Custom property creation parameters (name,
                display_formula or behavior, resource_type are required).

        Returns:
            The created ``CustomProperty``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            prop = ws.create_custom_property(
                CreateCustomPropertyParams(
                    name="Full Name",
                    display_formula='_A + " " + _B',
                    composed_properties={
                        "_A": ComposedPropertyValue(resource_type="event", value="first"),
                        "_B": ComposedPropertyValue(resource_type="event", value="last"),
                    },
                    resource_type="events",
                )
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True, by_alias=True, mode="json")
        raw = client.create_custom_property(body)
        return validate_response_model(
            CustomProperty, raw, endpoint="create_custom_property"
        )

    def get_custom_property(self, property_id: str) -> CustomProperty:
        """Get a custom property by ID.

        Args:
            property_id: Custom property ID (string).

        Returns:
            The ``CustomProperty`` object.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Property not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            prop = ws.get_custom_property("abc123")
            print(prop.name)
            ```
        """
        client = self._require_api_client()
        raw = client.get_custom_property(property_id)
        return validate_response_model(
            CustomProperty, raw, endpoint="get_custom_property"
        )

    def update_custom_property(
        self, property_id: str, params: UpdateCustomPropertyParams
    ) -> CustomProperty:
        """Update a custom property, changing only the fields set in ``params``.

        The endpoint has no partial update: its ``PUT`` requires the name,
        ``resourceType`` and the formula (or behavior), and resets every
        optional field the body leaves out. So this reads the property first,
        applies the fields set on ``params``, and sends every stored field
        back. Read-only metadata (ids, timestamps, references) is not sent,
        and neither is ``isVisible`` unless you set it, because GET reports it
        from sharing rather than the stored value. A change made by someone
        else between the read and the write is overwritten.

        Args:
            property_id: Custom property ID (string).
            params: The fields to change. ``description=None`` clears the
                description (sent as ``""``); fields left out keep their
                current values.

        Returns:
            The updated ``CustomProperty``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Property not found (404) or validation error (400).
                Raised by the read before anything is written.
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            # Renames the property; its formula, description and
            # visibility stay as they are.
            prop = ws.update_custom_property(
                "abc123",
                UpdateCustomPropertyParams(name="Renamed Property"),
            )
            ```
        """
        client = self._require_api_client()
        current = client.get_custom_property(property_id)
        body: dict[str, Any] = {
            key: current[key]
            for key in _CUSTOM_PROPERTY_PUT_FIELDS
            if key in current
            and not (key in _CUSTOM_PROPERTY_NON_NULL_FIELDS and current[key] is None)
        }
        changes = params.model_dump(mode="json", by_alias=True, exclude_unset=True)
        if "description" in changes and changes["description"] is None:
            # An empty string clears the description (checked live).
            changes["description"] = ""
        if "displayFormula" in changes:
            # A formula and a behavior are mutually exclusive.
            body.pop("behavior", None)
        body.update(changes)
        raw = client.update_custom_property(property_id, body)
        return validate_response_model(
            CustomProperty, raw, endpoint="update_custom_property"
        )

    def delete_custom_property(self, property_id: str) -> None:
        """Delete a custom property.

        Args:
            property_id: Custom property ID (string).

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Property not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_custom_property("abc123")
            ```
        """
        client = self._require_api_client()
        client.delete_custom_property(property_id)

    def validate_custom_property(
        self, params: CreateCustomPropertyParams
    ) -> dict[str, Any]:
        """Validate a custom property definition without creating it.

        Args:
            params: Custom property parameters to validate.

        Returns:
            Validation result as a raw dictionary.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            result = ws.validate_custom_property(
                CreateCustomPropertyParams(
                    name="Full Name",
                    display_formula='_A + " " + _B',
                    composed_properties={
                        "_A": ComposedPropertyValue(resource_type="event", value="first"),
                        "_B": ComposedPropertyValue(resource_type="event", value="last"),
                    },
                    resource_type="events",
                )
            )
            print(result)
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True, by_alias=True)
        return client.validate_custom_property(body)

    # =============================================================================
    # Data Governance — Lookup Tables (Phase 027)
    # =============================================================================

    def list_lookup_tables(
        self, *, data_group_id: int | None = None
    ) -> list[LookupTable]:
        """List lookup tables.

        Args:
            data_group_id: Optional filter by data group ID.

        Returns:
            List of ``LookupTable`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            tables = ws.list_lookup_tables()
            for t in tables:
                print(f"{t.name} (mapped={t.has_mapped_properties})")
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_lookup_tables(data_group_id=data_group_id)
        return validate_response_models(
            LookupTable, raw_list, endpoint="list_lookup_tables"
        )

    def upload_lookup_table(
        self,
        params: UploadLookupTableParams,
        *,
        poll_interval: float = 2.0,
        max_poll_seconds: float = 300.0,
    ) -> LookupTable:
        """Upload a CSV file as a new lookup table.

        Performs a 3-step upload process:
        1. Obtains a signed upload URL from the API.
        2. Uploads the CSV file to the signed URL.
        3. Registers the lookup table with the uploaded data.

        For files >= 5 MB, the API processes the upload asynchronously.
        This method automatically polls until processing completes.

        Args:
            params: Upload parameters including ``name``, ``file_path``
                (path to the CSV file), and optional ``data_group_id``.
            poll_interval: Seconds between status polls for async uploads.
            max_poll_seconds: Maximum seconds to wait for async processing.

        Returns:
            The created ``LookupTable`` object.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400) or file not found.
            ServerError: Server-side errors (5xx).
            FileNotFoundError: If the CSV file does not exist.
            MixpanelHeadlessError: Async processing timed out or failed.

        Example:
            ```python
            ws = Workspace()
            table = ws.upload_lookup_table(
                UploadLookupTableParams(
                    name="Country Codes",
                    file_path="/path/to/countries.csv",
                )
            )
            print(f"Created: {table.name}")
            ```
        """
        client = self._require_api_client()
        logger = logging.getLogger(__name__)

        # Step 1: Get signed upload URL
        url_info = client.get_lookup_upload_url()

        # Step 2: Read and upload the CSV file
        csv_bytes = Path(params.file_path).read_bytes()
        client.upload_to_signed_url(url_info["url"], csv_bytes)

        # Step 3: Register the lookup table
        form_data: dict[str, str] = {
            "name": params.name,
            "path": url_info["path"],
            "key": url_info["key"],
        }
        if params.data_group_id is not None:
            form_data["data-group-id"] = str(params.data_group_id)

        raw = client.register_lookup_table(form_data)

        # The API returns {"uploadId": "..."} for files >= 5 MB,
        # indicating async processing via Celery.
        upload_id = raw.get("uploadId") if isinstance(raw, dict) else None
        if upload_id is not None:
            logger.info(
                "Lookup table upload is processing asynchronously "
                "(uploadId=%s), polling for completion...",
                upload_id,
            )
            raw = self._poll_lookup_upload(
                client, upload_id, poll_interval, max_poll_seconds
            )

        # Upload response may only contain {'id': '...'} without 'name';
        # inject the name from params so LookupTable validation succeeds.
        if isinstance(raw, dict) and "name" not in raw:
            raw = {**raw, "name": params.name}
        return validate_response_model(LookupTable, raw, endpoint="upload_lookup_table")

    def _poll_lookup_upload(
        self,
        client: MixpanelAPIClient,
        upload_id: str,
        poll_interval: float,
        max_poll_seconds: float,
    ) -> dict[str, Any]:
        """Poll for async lookup table upload completion.

        Args:
            client: API client instance.
            upload_id: Async upload task ID.
            poll_interval: Seconds between polls.
            max_poll_seconds: Maximum total wait time.

        Returns:
            The result dictionary from the completed upload.

        Raises:
            MixpanelHeadlessError: If polling times out or the task fails.
        """
        logger = logging.getLogger(__name__)
        deadline = time.monotonic() + max_poll_seconds

        while time.monotonic() < deadline:
            time.sleep(poll_interval)
            status = client.get_lookup_upload_status(upload_id)
            upload_status = status.get("uploadStatus", "UNKNOWN")

            if upload_status == "SUCCESS":
                result = status.get("result")
                if isinstance(result, dict):
                    return result
                raise MixpanelHeadlessError(
                    f"Lookup table upload succeeded but returned "
                    f"unexpected result: {status}",
                    code="INVALID_RESPONSE",
                )

            if upload_status in ("FAILURE", "REVOKED"):
                raise MixpanelHeadlessError(
                    f"Lookup table upload failed with status "
                    f"'{upload_status}': {status}",
                    code="UPLOAD_FAILED",
                    details={"upload_id": upload_id, "status": status},
                )

            if upload_status == "NOTFOUND":
                raise MixpanelHeadlessError(
                    f"Lookup table upload not found (uploadId={upload_id}). "
                    f"The upload may have expired.",
                    code="UPLOAD_NOT_FOUND",
                    details={"upload_id": upload_id},
                )

            logger.debug(
                "Lookup table upload status: %s (uploadId=%s)",
                upload_status,
                upload_id,
            )

        raise MixpanelHeadlessError(
            f"Lookup table upload timed out after {max_poll_seconds}s "
            f"(uploadId={upload_id}). Use get_lookup_upload_status() "
            f"to check progress manually.",
            code="UPLOAD_TIMEOUT",
            details={"upload_id": upload_id},
        )

    def mark_lookup_table_ready(
        self, params: MarkLookupTableReadyParams
    ) -> LookupTable:
        """Mark a lookup table as ready after upload.

        Args:
            params: Parameters including ``name``, ``key``, and optional
                ``data_group_id``.

        Returns:
            The updated ``LookupTable``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            table = ws.mark_lookup_table_ready(
                MarkLookupTableReadyParams(
                    name="Country Codes",
                    key="uploads/abc123.csv",
                )
            )
            ```
        """
        client = self._require_api_client()
        form_data: dict[str, str] = {
            "name": params.name,
            "key": params.key,
        }
        if params.data_group_id is not None:
            form_data["data-group-id"] = str(params.data_group_id)

        raw = client.mark_lookup_table_ready(form_data)
        return validate_response_model(
            LookupTable, raw, endpoint="mark_lookup_table_ready"
        )

    def get_lookup_upload_url(
        self, content_type: str = "text/csv"
    ) -> LookupTableUploadUrl:
        """Get a signed URL for uploading lookup table data.

        Args:
            content_type: MIME type of the file to upload
                (default: ``"text/csv"``).

        Returns:
            ``LookupTableUploadUrl`` with the signed URL, path, and key.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            url_info = ws.get_lookup_upload_url()
            print(url_info.url)
            ```
        """
        client = self._require_api_client()
        raw = client.get_lookup_upload_url(content_type)
        return validate_response_model(
            LookupTableUploadUrl, raw, endpoint="get_lookup_upload_url"
        )

    def get_lookup_upload_status(self, upload_id: str) -> dict[str, Any]:
        """Get the processing status of a lookup table upload.

        Args:
            upload_id: Upload ID returned from the upload process.

        Returns:
            Raw status dictionary with processing details.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Upload not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            status = ws.get_lookup_upload_status("upload-abc123")
            print(status["state"])
            ```
        """
        client = self._require_api_client()
        return client.get_lookup_upload_status(upload_id)

    def update_lookup_table(
        self, data_group_id: int, params: UpdateLookupTableParams
    ) -> LookupTable:
        """Update a lookup table.

        Args:
            data_group_id: Data group ID of the lookup table.
            params: Fields to update.

        Returns:
            The updated ``LookupTable``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Table not found (404) or validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            table = ws.update_lookup_table(
                123,
                UpdateLookupTableParams(name="Renamed Table"),
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True)
        raw = client.update_lookup_table(data_group_id, body)
        return validate_response_model(LookupTable, raw, endpoint="update_lookup_table")

    def delete_lookup_tables(self, data_group_ids: list[int]) -> None:
        """Delete one or more lookup tables.

        Args:
            data_group_ids: List of data group IDs to delete.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_lookup_tables([123, 456])
            ```
        """
        client = self._require_api_client()
        client.delete_lookup_tables(data_group_ids)

    def download_lookup_table(
        self,
        data_group_id: int,
        *,
        file_name: str | None = None,
        limit: int | None = None,
    ) -> bytes:
        """Download lookup table data as raw bytes (CSV).

        Args:
            data_group_id: Data group ID of the lookup table.
            file_name: Optional file name filter.
            limit: Optional row limit.

        Returns:
            Raw CSV bytes of the lookup table data.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Table not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            csv_data = ws.download_lookup_table(123)
            Path("output.csv").write_bytes(csv_data)
            ```
        """
        client = self._require_api_client()
        return client.download_lookup_table(
            data_group_id, file_name=file_name, limit=limit
        )

    def get_lookup_download_url(self, data_group_id: int) -> str:
        """Get a signed download URL for a lookup table.

        Args:
            data_group_id: Data group ID of the lookup table.

        Returns:
            Signed URL string for downloading the lookup table data.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Table not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            url = ws.get_lookup_download_url(123)
            print(url)
            ```
        """
        client = self._require_api_client()
        return client.get_lookup_download_url(data_group_id)

    # =============================================================================
    # Data Governance — Custom Events (Phase 027)
    # =============================================================================

    def create_custom_event(self, params: CreateCustomEventParams) -> CustomEvent:
        """Create a new custom event.

        A custom event is a composite alias that groups one or more underlying
        events under a single name (e.g. a "Page View" custom event aliasing
        "Home Viewed", "Product Viewed", "Checkout Viewed"). Custom events
        appear alongside regular events in queries and dashboards but resolve
        to the union of their underlying events at query time.

        Args:
            params: Custom event creation parameters. Must include a non-empty
                ``name`` and a non-empty list of underlying event names in
                ``alternatives``.

        Returns:
            The created :class:`CustomEvent`, including its server-assigned
            ``id``, ``name``, and ``alternatives``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400) — for example, duplicate
                custom event name or unknown underlying event.
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ce = ws.create_custom_event(
                CreateCustomEventParams(
                    name="Metric Tree Opened",
                    alternatives=["Enter room"],
                )
            )
            print(ce.id, ce.name)
            ```
        """
        client = self._require_api_client()
        raw = client.create_custom_event(params.to_form_body())
        return validate_response_model(CustomEvent, raw, endpoint="create_custom_event")

    def list_custom_events(self) -> list[EventDefinition]:
        """List all custom events.

        Returns:
            List of ``EventDefinition`` objects for custom events.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            events = ws.list_custom_events()
            for e in events:
                print(e.name)
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_custom_events()
        return validate_response_models(
            EventDefinition, raw_list, endpoint="list_custom_events"
        )

    def update_custom_event(
        self, custom_event_id: int, params: UpdateEventDefinitionParams
    ) -> EventDefinition:
        """Update a custom event's lexicon entry (description, tags, etc.).

        The Mixpanel ``data-definitions/events/`` endpoint matches updates by
        the most specific identifier; for custom events that's the
        ``customEventId``. This SDK method requires the id (rather than the
        display name) to avoid creating orphan lexicon entries — passing a
        name alone causes the server to fabricate a new, unlinked entry.

        Get the id from :meth:`create_custom_event`'s return value
        (``CustomEvent.id``) or from the ``custom_event_id`` field on entries
        returned by :meth:`list_custom_events`.

        Args:
            custom_event_id: Server-assigned custom event ID.
            params: Fields to update. See
                :class:`UpdateEventDefinitionParams` for the full list of
                supported fields.

        Returns:
            The updated ``EventDefinition`` (lexicon view of the custom
            event, with ``custom_event_id`` populated).

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Event not found (404) or validation error (400).
            ServerError: Server-side errors (5xx).
            MixpanelHeadlessError: Server returned an entry with a different
                ``customEventId`` than requested
                (``code="UPDATE_TARGET_MISMATCH"``).

        Example:
            ```python
            ws = Workspace()
            ce = ws.create_custom_event(CreateCustomEventParams(
                name="Metric Tree Opened", alternatives=["Enter room"],
            ))
            event = ws.update_custom_event(
                ce.id,
                UpdateEventDefinitionParams(
                    description="Fires when a user opens a metric tree canvas.",
                    verified=True,
                ),
            )
            ```
        """
        client = self._require_api_client()
        body = params.model_dump(exclude_none=True, by_alias=True)
        raw = client.update_custom_event(custom_event_id, body)
        return validate_response_model(
            EventDefinition, raw, endpoint="update_custom_event"
        )

    def delete_custom_event(self, custom_event_id: int) -> None:
        """Delete a custom event.

        Identifies the entry by ``custom_event_id`` (not name) for the
        same reason :meth:`update_custom_event` does: a name-only DELETE
        against the data-definitions endpoint is ambiguous when multiple
        entries share a display name and may silently delete the wrong row,
        an auto-derived orphan lexicon entry, or no-op while still
        reporting success.

        Get the id from :meth:`create_custom_event`'s return value
        (``CustomEvent.id``) or from the ``custom_event_id`` field on
        entries returned by :meth:`list_custom_events`.

        Args:
            custom_event_id: Server-assigned custom event ID.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Event not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_custom_event(42)
            ```
        """
        client = self._require_api_client()
        client.delete_custom_event(custom_event_id)

    # =============================================================================
    # Saved Metrics & Saved Behaviors
    # =============================================================================
    # Project entities at /projects/{pid}/metrics and /projects/{pid}/behaviors.
    # One collection holds all three metric kinds (behavior metric, formula,
    # warehouse), so one method family serves them. The lists have no server
    # filters, so the filter arguments apply locally to the one response.
    # Deletes use the bulk routes only: the single-metric DELETE answers 501,
    # and the single-behavior DELETE skips the permission check.

    def list_metrics(
        self,
        *,
        metric_type: str | None = None,
        verified: bool | None = None,
        name_contains: str | None = None,
        viewable_only: bool = False,
    ) -> list[SavedMetric]:
        """List saved metrics: behavior metrics, formulas, and warehouse metrics.

        Returns what the server returns, which includes metrics that the
        caller cannot view (``can_view`` is False, but the definition is
        complete). The server has no pagination, filters, or search, so one
        request fetches every active metric, and the filters below apply
        locally to that response. On a large project the request can take
        more than 30 seconds; the read timeout is at least 135 seconds.

        Args:
            metric_type: Keep only metrics of this kind: ``"metric"`` (a
                behavior metric), ``"formula"``, ``"warehouse"``, or the
                legacy ``"behavior"``. Exact match.
            verified: ``True`` keeps verified metrics; ``False`` keeps
                unverified metrics. ``None`` (default) keeps both.
            name_contains: Keep only metrics whose name contains this text,
                ignoring case.
            viewable_only: Drop the metrics that the server marks
                ``can_view: false`` for the caller, as the web app does.
                Rows without a ``can_view`` flag are kept. Default False.

        Returns:
            ``SavedMetric`` objects in server order.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The caller lacks the metrics permission or scope (403).
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            for metric in ws.list_metrics(verified=True, viewable_only=True):
                print(metric.id, metric.type, metric.name)

            formulas = ws.list_metrics(metric_type="formula", name_contains="rate")
            ```
        """
        client = self._require_api_client()
        metrics = validate_response_models(
            SavedMetric, client.list_metrics(), endpoint="list_metrics"
        )
        if metric_type is not None:
            metrics = [m for m in metrics if m.type == metric_type]
        if verified is not None:
            metrics = [m for m in metrics if m.verified is verified]
        if name_contains is not None:
            needle = name_contains.casefold()
            metrics = [m for m in metrics if needle in m.name.casefold()]
        if viewable_only:
            metrics = [m for m in metrics if m.can_view is not False]
        return metrics

    def get_metric(self, metric_id: int) -> SavedMetric:
        """Get one saved metric by id, with its full definition.

        Args:
            metric_id: The saved metric id.

        Returns:
            The ``SavedMetric``. Its typed accessors (``math``,
            ``formula_expression``, ``referenced_metric_ids``, ``display``,
            ``goals``) read the definition.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The metric does not exist or is deleted (404), or the
                caller lacks permission (403).
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            metric = ws.get_metric(104700)
            print(metric.type, metric.math, metric.definition)
            ```
        """
        client = self._require_api_client()
        return validate_response_model(
            SavedMetric, client.get_metric(metric_id), endpoint="get_metric"
        )

    def create_metric(
        self, params: CreateMetricParams, *, validate: bool = True
    ) -> SavedMetric:
        """Create a saved metric from a typed or raw definition.

        The kind comes from the definition: a ``Metric``, ``CohortMetric``,
        ``FunnelMetric``, or ``RetentionMetric`` gives a behavior metric, a
        ``Formula`` with its own operands gives a saved formula, a
        ``WarehouseMetric`` gives a warehouse metric, and a
        ``RawMetricDefinition`` gives the kind it names. A behavior metric
        saves the ``behavior`` and ``measurement`` that :meth:`query` writes
        for the same value, and a saved formula holds the operands that a
        query formula holds, so the saved metric queries the same way as its
        inline twin.

        Stored definitions can carry legacy keys (for example a behavior
        ``filter``, or the ``id`` and ``type`` of a measurement) that the
        server reads past at query time but refuses on a create. So the
        method removes them from a ``RawMetricDefinition``, with or without
        ``validate``, and a copy of a stored metric works. A definition
        compiled from a typed value never has one; if it does, the method
        refuses it (``SM4_SCHEMA``).

        Before any request, the method checks the name and description and
        the definition (see Raises). Then it sends the create. The server
        drops ``owned_by`` and ``verified`` from a create, so when the params
        set an owner or ``verified=True``, a second request (an update)
        sets them. The two requests are not atomic: if the second one fails,
        the metric exists without the owner or the verified flag, and the
        method raises an error that names the id of the created metric
        (see Raises).

        In a project with sharing on, a new metric is private to its
        creator; this API cannot share it.

        Args:
            params: Name, definition, and optional description, display,
                goals, owner, and verified flag.
            validate: Check the definition with the mirror of the server
                schema before the request (default), including the refusal
                of legacy keys in a compiled definition. ``False`` sends it
                without the check (a raw definition still loses its legacy
                keys); the server still checks a create and answers a
                failing definition with a 400 (``QueryError``).

        Returns:
            The created ``SavedMetric`` (after the second request, when one
            was needed).

        Raises:
            ParamValidationError: Before any request: an empty name
                (``SM1_EMPTY_NAME``); a name or description longer than 255
                characters, which the server fails with a 500
                (``SM2_NAME_TOO_LONG``); a definition that fails the schema
                mirror, or a warehouse definition without a source
                (``SM4_SCHEMA``); a saved formula whose operands use segment
                method or attribution (``FM6_OPERAND_ATTRIBUTION``); a
                ``Formula`` without operands (``SM7_FORMULA_WITHOUT_OPERANDS``).
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The server refused the body (400; the message names
                the failure and its schema location, and ``response_body``
                holds the full server body); the pricing-plan gate
                ("Cannot save metric with your current plan"), a missing
                permission, or an unknown warehouse source (403; the body can
                have an empty error); an active metric has the same name
                (409).
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).
            MixpanelHeadlessError: The create succeeded, but the second
                request (owner or verified flag) failed
                (``code="CREATE_FOLLOW_UP_FAILED"``). ``details`` holds
                ``metric_id`` (the created metric) and ``fields`` (the
                values that were not set); the error of the second request
                is chained as ``__cause__``. The errors above come from the
                create itself, so nothing was created.

        Example:
            ```python
            ws = Workspace()
            saved = ws.create_metric(CreateMetricParams(
                name="Weekly buyers",
                definition=Metric("Purchase", math="unique"),
                description="Unique users who bought.",
                verified=True,
            ))
            print(saved.id, saved.verified)
            ```
        """
        check_name(params.name, entity="saved metric")
        check_description(params.description, entity="saved metric")
        parts = prepare_new_metric(
            params.definition,
            params.display,
            params.goals,
            validate=validate,
            for_create=True,
        )
        if parts.kind == "warehouse" and parts.warehouse_source_id is None:
            raise ParamValidationError(
                "A new warehouse metric needs a warehouse source: set "
                "WarehouseMetric.source_id or RawMetricDefinition."
                "warehouse_source_id.",
                code="SM4_SCHEMA",
                details={"path": "warehouse_source_id"},
            )
        body: dict[str, Any] = {"type": parts.kind, "name": params.name}
        if params.description is not None:
            body["description"] = params.description
        body["definition"] = parts.definition
        if parts.kind == "warehouse":
            body["warehouse_source_id"] = parts.warehouse_source_id

        client = self._require_api_client()
        created = validate_response_model(
            SavedMetric, client.create_metric(body), endpoint="create_metric"
        )
        follow_up: dict[str, Any] = {}
        if params.owned_by is not None:
            follow_up["owned_by"] = {"id": params.owned_by}
        if params.verified:
            follow_up["verified"] = True
        if not follow_up:
            return created
        try:
            row = client.update_metric(created.id, follow_up)
        except MixpanelHeadlessError as exc:
            fields = sorted(follow_up)
            logger.warning(
                "create_metric: created saved metric %s, but the follow-up "
                "update of %s failed",
                created.id,
                fields,
            )
            raise MixpanelHeadlessError(
                f"create_metric: created saved metric {created.id}, but the "
                f"follow-up update of {', '.join(fields)} failed: {exc.message}. "
                f"The metric exists without these values; set them with "
                f"update_metric or remove the metric with delete_metric.",
                code="CREATE_FOLLOW_UP_FAILED",
                details={"metric_id": created.id, "fields": fields},
            ) from exc
        return validate_response_model(SavedMetric, row, endpoint="create_metric")

    def update_metric(
        self,
        metric_id: int,
        params: UpdateMetricParams,
        *,
        validate: bool = True,
    ) -> SavedMetric:
        """Update a saved metric: metadata, definition, presentation, owner, or verified.

        The server runs no schema check on an update and stores a new
        definition as sent, so this method runs the same checks as
        :meth:`create_metric` before any request. It sends one update.

        When the params change the definition, the display, or the goals,
        the method reads the metric first, because the server replaces the
        definition in full:

        - A new definition must have the stored kind and, for a warehouse
          metric, the stored source. It keeps the stored display and goals
          unless the params or the new definition set them.
        - Display or goals without a definition send the stored definition
          back with the new values, as the web app does.
        - The params display merges into the stored display (or into the
          display of the new definition, when it has one): the keys that
          you set replace the stored ones, a key set to ``None`` is
          removed, and the other keys stay. The params goals replace the
          stored goals in full.
        - A ``WarehouseMetric`` whose ``aggregation`` or ``sync_interval``
          is ``None`` keeps the stored value, so an update of the SQL alone
          keeps a stored ``"sum"`` and ``"daily"``. A
          ``RawMetricDefinition`` is sent as given.

        The read and the update are not atomic; an edit in the web app
        between them is overwritten. A failed read raises; the method never
        guesses the stored definition.

        Args:
            metric_id: The saved metric id.
            params: The fields to change; ``None`` leaves a field as it is.
                ``verified=True`` stamps the verification time again.
                ``owned_by`` sets an owner; an owner cannot be removed.
            validate: Check new definition, display, and goal values with the
                mirror of the server schema (default). ``False`` sends them
                as given, and the server stores them unchecked.

        Returns:
            The updated ``SavedMetric``.

        Raises:
            ParamValidationError: Before any request: an empty name
                (``SM1_EMPTY_NAME``), a name or description longer than 255
                characters (``SM2_NAME_TOO_LONG``), a value that fails the
                schema mirror (``SM4_SCHEMA``), or a saved formula operand
                with segment method or attribution
                (``FM6_OPERAND_ATTRIBUTION``). After the read: a new
                definition of another kind or warehouse source
                (``SM3_KIND_CHANGE``).
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The metric does not exist or is deleted (404), the
                caller cannot edit it or the pricing-plan gate blocks the write
                (403), or the new name is taken (409). When the caller cannot
                edit it, the method reads the metric once after the 403. The
                message names the metric and, when that read succeeds, its
                creator, and it says who can edit the metric.
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.update_metric(104700, UpdateMetricParams(
                display=MetricDisplay(suffix=" users", precision=0),
                verified=True,
            ))
            ws.update_metric(104700, UpdateMetricParams(
                definition=Metric("Purchase", math="unique", segment_method="first"),
            ))
            ```
        """
        check_name(params.name, entity="saved metric")
        check_description(params.description, entity="saved metric")
        change = prepare_metric_change(
            params.definition, params.display, params.goals, validate=validate
        )
        client = self._require_api_client()
        body: dict[str, Any] = {}
        if params.name is not None:
            body["name"] = params.name
        if params.description is not None:
            body["description"] = params.description
        if change is not None:
            stored = validate_response_model(
                SavedMetric, client.get_metric(metric_id), endpoint="update_metric"
            )
            body["definition"] = finish_metric_change(change, stored)
        if params.owned_by is not None:
            body["owned_by"] = {"id": params.owned_by}
        if params.verified is not None:
            body["verified"] = params.verified
        try:
            row = client.update_metric(metric_id, body)
        except QueryError as exc:
            refusal = self._explain_edit_refusal("metric", [metric_id], exc)
            if refusal is None:
                raise
            raise refusal from exc
        return validate_response_model(SavedMetric, row, endpoint="update_metric")

    def bulk_update_metrics(
        self,
        entries: Sequence[BulkUpdateMetricEntry],
        *,
        validate: bool = True,
    ) -> list[SavedMetric]:
        """Update several saved metrics with one request, for example to verify them.

        Each entry holds a metric id plus the fields to change. The method
        runs the checks of :meth:`update_metric` on every entry before it
        sends anything. An entry with a new definition reads its metric
        first (one read per such entry) to check the kind and to keep the
        stored display and goals. One bad entry stops the whole batch.

        The server skips ids that do not name a metric of the project, with
        no error; compare the ids of the result with the ids you sent.

        Args:
            entries: One entry per metric.
            validate: Check new definitions with the mirror of the server
                schema (default).

        Returns:
            The updated ``SavedMetric`` objects, in server order. An empty
            ``entries`` sends no request and returns ``[]``.

        Raises:
            ParamValidationError: An entry breaks a rule of
                :meth:`update_metric` (``SM1_EMPTY_NAME``,
                ``SM2_NAME_TOO_LONG``, ``SM4_SCHEMA``,
                ``FM6_OPERAND_ATTRIBUTION``, ``SM3_KIND_CHANGE``); nothing
                was sent.
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The read of an entry's metric failed (404), the
                caller cannot edit one of the metrics (403), or a new name
                is taken (409). That 403 means that nothing was changed.
                The method then reads the metrics one by one, to name each
                refused metric and its creator. It reads them only for a
                batch of 10 metrics or fewer, with one attempt per read and
                a time budget of about 10 seconds for all the reads. The
                message also names each metric that was not found or that
                the method could not read. A larger batch gets a message
                that lists the ids only.
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            candidates = ws.list_metrics(name_contains="[core]", verified=False)
            ws.bulk_update_metrics(
                [BulkUpdateMetricEntry(id=m.id, verified=True) for m in candidates]
            )
            ```
        """
        prepared = []
        for entry in entries:
            check_name(entry.name, entity="saved metric")
            check_description(entry.description, entity="saved metric")
            change = prepare_metric_change(
                entry.definition, None, None, validate=validate
            )
            prepared.append((entry, change))
        if not prepared:
            return []
        client = self._require_api_client()
        wire_entries: list[dict[str, Any]] = []
        for entry, change in prepared:
            item: dict[str, Any] = {"id": entry.id}
            if entry.name is not None:
                item["name"] = entry.name
            if entry.description is not None:
                item["description"] = entry.description
            if change is not None:
                stored = validate_response_model(
                    SavedMetric,
                    client.get_metric(entry.id),
                    endpoint="bulk_update_metrics",
                )
                item["definition"] = finish_metric_change(change, stored)
            if entry.owned_by is not None:
                item["owned_by"] = {"id": entry.owned_by}
            if entry.verified is not None:
                item["verified"] = entry.verified
            wire_entries.append(item)
        try:
            rows = client.bulk_update_metrics(wire_entries)
        except QueryError as exc:
            target_ids = [entry.id for entry, _ in prepared]
            refusal = self._explain_edit_refusal("metric", target_ids, exc)
            if refusal is None:
                raise
            raise refusal from exc
        return validate_response_models(
            SavedMetric, rows, endpoint="bulk_update_metrics"
        )

    def delete_metric(self, metric_id: int, *, force: bool = False) -> None:
        """Delete one saved metric, after a read that confirms it exists and is yours to edit.

        The server has no working single-metric delete, and its bulk delete
        skips unknown ids with no error. So this method reads the metric
        first, then sends the bulk delete with the one id. An unknown id
        raises instead of passing silently. The delete is a soft delete on
        the server; reports that refer to the metric keep a copy of its
        definition but lose the link.

        The server's bulk delete lets a project superadmin delete metrics
        that other users own, even when the metric's ``can_update_basic``
        flag is false for that account. So this method refuses a metric
        whose ``can_update_basic`` is false, unless ``force`` is true. A
        read without the flag does not refuse; the server stays the
        authority.

        Args:
            metric_id: The saved metric id.
            force: Delete even when the read says that the caller cannot
                edit the metric (a superadmin account can delete metrics
                that other users own). The existence read still runs.

        Raises:
            ParamValidationError: The read found no active metric with this
                id (404); nothing was deleted (``SM5_NOT_FOUND_FOR_DELETE``).
                The read shows ``can_update_basic`` false and ``force`` is
                false; nothing was deleted (``SM6_DELETE_NOT_PERMITTED``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The caller cannot read or edit the metric, or lacks
                the warehouse permission for a warehouse metric (403).
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            ws.delete_metric(104700)
            ws.delete_metric(118228, force=True)  # a metric another user owns
            ```
        """
        client = self._require_api_client()
        try:
            row = client.get_metric(metric_id)
        except QueryError as exc:
            if exc.status_code != 404:
                raise
            raise ParamValidationError(
                f"Saved metric {metric_id} was not found in project "
                f"{client.project_id}; nothing was deleted.",
                code="SM5_NOT_FOUND_FOR_DELETE",
                details={
                    "metric_id": metric_id,
                    "project_id": client.project_id,
                    "status_code": 404,
                },
            ) from exc
        if not force and row.get("can_update_basic") is False:
            self._refuse_delete("metric", [row])
        client.delete_metrics([metric_id])

    def delete_metrics(self, metric_ids: Sequence[int], *, force: bool = False) -> None:
        """Delete several saved metrics with one bulk request.

        The server skips ids that do not name an active metric of the
        project, with no error, so a typo in an id passes silently. Use
        :meth:`delete_metric` to delete one metric with an existence check.
        An empty sequence sends no request.

        The server's bulk delete lets a project superadmin delete metrics
        that other users own. So, unless ``force`` is true, this method
        reads the metric list once and refuses the whole request, before
        the delete, when any target has ``can_update_basic`` false. Ids that
        the list does not hold are not refused; the server skips them.

        Args:
            metric_ids: The saved metric ids to delete.
            force: Skip the list read and the permission guard, and send the
                delete as given.

        Raises:
            ParamValidationError: A target has ``can_update_basic`` false and
                ``force`` is false; nothing was deleted. The error lists every
                refused id (``SM6_DELETE_NOT_PERMITTED``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The caller cannot edit one of the metrics, or lacks
                the warehouse permission for a warehouse metric (403);
                nothing was deleted.
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            stale = ws.list_metrics(name_contains="[old]")
            ws.delete_metrics([m.id for m in stale])
            ```
        """
        if not metric_ids:
            return
        client = self._require_api_client()
        if not force:
            self._check_bulk_delete("metric", metric_ids, client.list_metrics())
        client.delete_metrics(list(metric_ids))

    @staticmethod
    def _check_bulk_delete(
        entity: Literal["metric", "behavior"],
        target_ids: Sequence[int],
        rows: list[dict[str, Any]],
    ) -> None:
        """Refuse a bulk delete when a target row says the caller cannot edit it.

        Args:
            entity: ``"metric"`` or ``"behavior"``.
            target_ids: The ids to delete.
            rows: The listed rows of the project.

        Raises:
            ParamValidationError: A listed target has ``can_update_basic``
                false (``SM6_DELETE_NOT_PERMITTED`` or
                ``BH4_DELETE_NOT_PERMITTED``).
        """
        by_id = {row.get("id"): row for row in rows}
        wanted = list(dict.fromkeys(target_ids))
        refused = [
            by_id[target]
            for target in wanted
            if target in by_id and by_id[target].get("can_update_basic") is False
        ]
        if refused:
            Workspace._refuse_delete(entity, refused)

    @staticmethod
    def _refuse_delete(
        entity: Literal["metric", "behavior"], rows: list[dict[str, Any]]
    ) -> NoReturn:
        """Raise the delete guard refusal for rows the caller cannot edit.

        Args:
            entity: ``"metric"`` or ``"behavior"``.
            rows: The refused rows (one for a single delete).

        Raises:
            ParamValidationError: Always (``SM6_DELETE_NOT_PERMITTED`` for
                metrics, ``BH4_DELETE_NOT_PERMITTED`` for behaviors).
        """
        code = (
            "SM6_DELETE_NOT_PERMITTED"
            if entity == "metric"
            else "BH4_DELETE_NOT_PERMITTED"
        )
        ids = [row.get("id") for row in rows]
        noun = f"saved {entity}"
        advice = (
            "The server would still delete it for a project superadmin account. "
            "Pass force=True (CLI: --force) to delete it anyway."
        )
        if len(rows) == 1:
            row = rows[0]
            creator = row.get("created_by")
            email = creator.get("email") if isinstance(creator, dict) else None
            by = f", created by {email}" if email else ""
            raise ParamValidationError(
                f"This account cannot edit {noun} {row.get('id')} "
                f"({row.get('name')!r}{by}): its can_update_basic flag is false. "
                f"{advice}",
                code=code,
                details={
                    f"{entity}_ids": ids,
                    "name": row.get("name"),
                    "created_by": email,
                },
            )
        joined = ", ".join(str(i) for i in ids)
        raise ParamValidationError(
            f"This account cannot edit {noun}s {joined}: their can_update_basic "
            f"flag is false. Nothing was deleted. The server would still delete "
            f"them for a project superadmin account. Pass force=True (CLI: "
            f"--force) to delete them anyway.",
            code=code,
            details={f"{entity}_ids": ids},
        )

    def _explain_edit_refusal(
        self,
        entity: Literal["metric", "behavior"],
        target_ids: Sequence[int],
        exc: QueryError,
    ) -> QueryError | None:
        """Explain the server's blank 403 on a saved metric or behavior update.

        The server refuses an edit of a saved metric or behavior with a 403
        whose JSON ``error`` is a blank string (see :func:`_is_blank_refusal`).
        The routes check every target before they write, so nothing was
        changed. A 403 with its own text (for example the pricing-plan gate),
        a 403 of another shape, and every other error stay as they are.

        For a metric, the blank 403 has one cause: the account did not create
        the metric, the metric is not shared with the account for editing,
        and the account is not a project owner (and has no custom role with
        the same right). For a behavior it has a second cause: the account
        lacks the ``write_behaviors`` permission. The server sets
        ``can_update_basic`` to false for both causes, so no read can
        separate them, and the message names both.

        To name each refused entity and its creator, the method reads the
        targets one by one (see :meth:`_read_edit_targets`). The message of
        a bulk update names the refused metrics that the reads found. It
        also names each target that was not found (the bulk route refuses a
        deleted metric too) and each target that the client could not read,
        so that it never reads as the full list of the refused metrics when
        it is not.

        Args:
            entity: ``"metric"`` or ``"behavior"``.
            target_ids: The ids that the update sent.
            exc: The error that the update raised.

        Returns:
            A ``QueryError`` (403) with the explanation and the response and
            request context of ``exc``. ``None`` when ``exc`` is not the
            blank 403; the caller then raises ``exc`` as it is.

        Raises:
            QueryError: ``exc`` itself, chained from the read error, when the
                reads raise an error that :meth:`_read_edit_targets` does not
                handle. The explanation is then left out, and the server's
                403 is not replaced.
        """
        if not _is_blank_refusal(exc):
            return None
        noun = f"saved {entity}"
        ids = list(dict.fromkeys(target_ids))
        try:
            rows, not_found = self._read_edit_targets(entity, ids)
        except Exception as read_error:  # noqa: BLE001 — a failed read must not replace the 403
            logger.exception(
                "Could not read %s to explain the refused edit",
                _name_targets(noun, ids),
            )
            # The 403 goes out as it is, with the read error chained to it,
            # so the caller loses neither of the two.
            raise exc from read_error
        refused = [row for row in rows.values() if row.get("can_update_basic") is False]
        unread = [i for i in ids if i not in rows and i not in not_found]
        several = len(ids) > 1
        parts: list[str] = []
        if not several:
            row = rows.get(ids[0])
            target = _describe_saved_entity(row) if row is not None else str(ids[0])
            parts.append(f"This account cannot edit {noun} {target}.")
        elif len(refused) == 1:
            target = _describe_saved_entity(refused[0])
            parts.append(f"This account cannot edit {noun} {target}.")
        elif refused:
            listed = ", ".join(_describe_saved_entity(row) for row in refused)
            parts.append(f"This account cannot edit {noun}s {listed}.")
        else:
            listed = ", ".join(str(i) for i in ids)
            parts.append(
                f"This account cannot edit one or more of these {noun}s: {listed}."
            )
        if several and not_found:
            was, it = ("was", "it") if len(not_found) == 1 else ("were", "they")
            gone = _name_targets(noun, not_found).capitalize()
            parts.append(f"{gone} {was} not found; {it} may be deleted.")
        if several and unread and len(unread) < len(ids):
            it = "it" if len(unread) == 1 else "them"
            parts.append(
                f"The client could not read {_name_targets(noun, unread)} to "
                f"check {it}."
            )
        rule = (
            f"Only the creator of a {noun}, the users and teams that it is "
            f"shared with for editing, and project owners can edit it."
        )
        if not several or len(refused) == 1:
            ask = "Ask the creator to share it with edit access."
        else:
            ask = f"Ask the creator of each {noun} to share it with edit access."
        if entity == "behavior":
            parts.append(
                "The server gives one answer for two causes. First cause: the "
                "account lacks the write_behaviors permission in this project. "
                f"A project admin can grant it. Second cause: the {noun} is "
                f"not shared with the account for editing. {rule} {ask}"
            )
        else:
            parts.append(f"{rule} {ask}")
            if several and (unread or not (refused or not_found)):
                parts.append(
                    "The can_update_basic flag in list_metrics() (CLI: mp "
                    f"metrics list) shows which {noun}s this account can edit."
                )
        parts.append("Nothing was changed.")
        return QueryError(
            " ".join(parts),
            status_code=exc.status_code,
            response_body=exc.response_body,
            request_method=exc.request_method,
            request_url=exc.request_url,
            request_params=exc.request_params,
            request_body=exc.request_body,
        )

    def _read_edit_targets(
        self, entity: Literal["metric", "behavior"], ids: list[int]
    ) -> tuple[dict[int, dict[str, Any]], list[int]]:
        """Read the rows of an update's targets one by one, to explain a refusal.

        The reads are best effort: they only add names to an error that the
        server already gave. So each read gets one attempt (no retry after a
        429), the reads share a time budget of
        ``_EDIT_REFUSAL_READ_BUDGET_S`` seconds, and more than
        ``_EDIT_REFUSAL_READ_LIMIT`` targets are not read at all. The budget
        is a target: no read starts after it is used up, and each phase of a
        read (the connection, then the wait for the answer) gets half of the
        time that is left as its timeout. A read in progress is not cut off.
        The method reads the targets one by one and not from the full list,
        because that list can take more than 30 seconds on a large project.

        A read that the server refuses (403), or that finds nothing (404),
        concerns that target only, and the reads continue. Each other
        library error (for example a rate limit, a server error, or a
        timeout) stops the reads, because the next read would probably fail
        in the same way. The method logs that error.

        Args:
            entity: ``"metric"`` or ``"behavior"``.
            ids: The distinct target ids.

        Returns:
            ``(rows, not_found)``. ``rows`` holds the row of each target
            that a read found, keyed by the target id, in the order of
            ``ids``. ``not_found`` holds the ids that a read answered with a
            404. A target in neither was not read.

        Raises:
            Exception: Any error of a read that is not a
                ``MixpanelHeadlessError``. The method does not handle it;
                :meth:`_explain_edit_refusal` does.
        """
        rows: dict[int, dict[str, Any]] = {}
        not_found: list[int] = []
        if len(ids) > _EDIT_REFUSAL_READ_LIMIT:
            return rows, not_found
        client = self._require_api_client()
        read = client.get_metric if entity == "metric" else client.get_behavior
        deadline = time.monotonic() + _EDIT_REFUSAL_READ_BUDGET_S
        for entity_id in ids:
            time_left = deadline - time.monotonic()
            if time_left <= 0:
                logger.warning(
                    "Stopped the reads that explain the refused edit: the "
                    "time budget of %.0f s is used up",
                    _EDIT_REFUSAL_READ_BUDGET_S,
                )
                break
            try:
                # Half of the time that is left for each phase of the request:
                # see _EDIT_REFUSAL_READ_BUDGET_S.
                rows[entity_id] = read(entity_id, timeout=time_left / 2, max_retries=0)
            except MixpanelHeadlessError as read_exc:
                status = _unreadable_status(read_exc)
                if status is None:
                    logger.warning(
                        "Could not read saved %s %s to explain the refused edit: %s",
                        entity,
                        entity_id,
                        read_exc,
                    )
                    break
                logger.debug(
                    "The read of saved %s %s answered %s", entity, entity_id, status
                )
                if status == 404:
                    not_found.append(entity_id)
        return rows, not_found

    def list_behaviors(
        self,
        *,
        behavior_type: str | None = None,
        name_contains: str | None = None,
    ) -> list[SavedBehavior]:
        """List saved behaviors: simple, funnel, and retention behaviors.

        The server has no pagination, filters, or search, so one request
        fetches every active behavior, and the filters below apply locally
        to that response. The read timeout is at least 135 seconds.

        Args:
            behavior_type: Keep only behaviors of this type: ``"simple"``,
                ``"funnel"``, or ``"retention"``. Exact match.
            name_contains: Keep only behaviors whose name contains this
                text, ignoring case.

        Returns:
            ``SavedBehavior`` objects in server order.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The caller lacks the behaviors permission or scope (403).
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            for behavior in ws.list_behaviors(behavior_type="funnel"):
                print(behavior.id, behavior.name)
            ```
        """
        client = self._require_api_client()
        behaviors = validate_response_models(
            SavedBehavior, client.list_behaviors(), endpoint="list_behaviors"
        )
        if behavior_type is not None:
            behaviors = [b for b in behaviors if b.type == behavior_type]
        if name_contains is not None:
            needle = name_contains.casefold()
            behaviors = [b for b in behaviors if needle in b.name.casefold()]
        return behaviors

    def get_behavior(self, behavior_id: int) -> SavedBehavior:
        """Get one saved behavior by id, with its full definition.

        The server does not answer an unknown or deleted id with 404; it
        answers with a 500, which raises ``ServerError``.

        Args:
            behavior_id: The saved behavior id.

        Returns:
            The ``SavedBehavior``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The caller lacks permission (403).
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx), including an unknown or
                deleted behavior id.

        Example:
            ```python
            ws = Workspace()
            behavior = ws.get_behavior(3001)
            print(behavior.type, behavior.definition["behavior"])
            ```
        """
        client = self._require_api_client()
        return validate_response_model(
            SavedBehavior, client.get_behavior(behavior_id), endpoint="get_behavior"
        )

    def create_behavior(
        self, params: CreateBehaviorParams, *, validate: bool = True
    ) -> SavedBehavior:
        """Create a saved behavior: a reusable simple, funnel, or retention behavior.

        The wire type of the behavior comes from its definition. Before the
        request, the method checks the name and description and the
        definition (see Raises). In a project with sharing on, a new
        behavior is private to its creator; this API cannot share it.

        Stored definitions can carry legacy keys (for example a behavior
        ``filter``, or a legacy funnel step key of an exclusion) that the
        server reads past at query time but refuses on a create. So the
        method removes them from a ``RawBehaviorDefinition``, with or
        without ``validate``, and a copy of a stored behavior works. A
        definition compiled from a typed value never has one; if it does,
        the method refuses it (``SM4_SCHEMA``).

        Args:
            params: Name, behavior definition, and optional description.
            validate: Check the definition with the mirror of the server
                schema before the request (default), including the refusal
                of legacy keys in a compiled definition. ``False`` sends it
                without the check (a raw definition still loses its legacy
                keys); the server still checks a create and answers a
                failing definition with a 400 (``QueryError``).

        Returns:
            The created ``SavedBehavior``.

        Raises:
            ParamValidationError: Before any request: an empty name
                (``SM1_EMPTY_NAME``); a name or description longer than 255
                characters (``SM2_NAME_TOO_LONG``); a definition with no
                ``behavior.type`` string, or one that fails the schema mirror
                (``SM4_SCHEMA``).
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The server refused the body (400); the pricing-plan gate
                ("Cannot save behavior with your current plan") or a missing
                permission (403); an active behavior has the same name (409).
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            source = ws.get_behavior(3001)
            copy = ws.create_behavior(CreateBehaviorParams(
                name="Checkout (copy)",
                behavior=RawBehaviorDefinition(source.definition),
            ))
            ```
        """
        check_name(params.name, entity="saved behavior")
        check_description(params.description, entity="saved behavior")
        definition = behavior_wire_definition(params.behavior, for_create=True)
        behavior_type = self._saved_behavior_type(definition)
        if validate:
            check_behavior_definition(definition, for_create=True)
        body: dict[str, Any] = {"type": behavior_type, "name": params.name}
        if params.description is not None:
            body["description"] = params.description
        body["definition"] = definition
        client = self._require_api_client()
        row = client.create_behavior(body)
        return validate_response_model(SavedBehavior, row, endpoint="create_behavior")

    def update_behavior(
        self,
        behavior_id: int,
        params: UpdateBehaviorParams,
        *,
        validate: bool = True,
    ) -> SavedBehavior:
        """Update a saved behavior: name, description, definition, or verified flag.

        The server runs no schema check on an update and ignores the
        behavior type, so a new definition goes through the checks of
        :meth:`create_behavior` first. A new definition also makes the method
        read the behavior, to refuse a change of type. The server answers
        the read of an unknown or deleted id with a 500.

        Args:
            behavior_id: The saved behavior id.
            params: The fields to change; ``None`` leaves a field as it is.
                ``verified=True`` stamps the verification time again.
            validate: Check a new definition with the mirror of the server
                schema (default). ``False`` sends it as given, and the server
                stores it unchecked.

        Returns:
            The updated ``SavedBehavior``.

        Raises:
            ParamValidationError: Before any request: an empty name
                (``SM1_EMPTY_NAME``), a name or description longer than 255
                characters (``SM2_NAME_TOO_LONG``), or a definition with no
                type or one that fails the schema mirror (``SM4_SCHEMA``).
                After the read: a definition of another type
                (``SM3_KIND_CHANGE``).
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The caller cannot edit the behavior or lacks the
                ``write_behaviors`` permission (403), or the new name is taken
                (409). The server gives the same blank 403 for both causes
                of the refusal, and no read can separate them. After that
                403 the method reads the behavior once, to name it and its
                creator, and the message names both causes.
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx), including the read of an
                unknown behavior id.

        Example:
            ```python
            ws = Workspace()
            ws.update_behavior(3001, UpdateBehaviorParams(verified=True))
            ```
        """
        check_name(params.name, entity="saved behavior")
        check_description(params.description, entity="saved behavior")
        definition: dict[str, Any] | None = None
        behavior_type: str | None = None
        if params.behavior is not None:
            definition = behavior_wire_definition(params.behavior)
            behavior_type = self._saved_behavior_type(definition)
            if validate:
                check_behavior_definition(definition)
        client = self._require_api_client()
        body: dict[str, Any] = {}
        if params.name is not None:
            body["name"] = params.name
        if params.description is not None:
            body["description"] = params.description
        if definition is not None and behavior_type is not None:
            stored = validate_response_model(
                SavedBehavior,
                client.get_behavior(behavior_id),
                endpoint="update_behavior",
            )
            check_same_kind(
                entity="saved behavior",
                entity_id=behavior_id,
                stored_kind=stored.type,
                new_kind=behavior_type,
            )
            body["definition"] = definition
        if params.verified is not None:
            body["verified"] = params.verified
        try:
            row = client.update_behavior(behavior_id, body)
        except QueryError as exc:
            refusal = self._explain_edit_refusal("behavior", [behavior_id], exc)
            if refusal is None:
                raise
            raise refusal from exc
        return validate_response_model(SavedBehavior, row, endpoint="update_behavior")

    @staticmethod
    def _saved_behavior_type(definition: dict[str, Any]) -> str:
        """Read the wire type of a saved behavior from its definition.

        Args:
            definition: The wire definition, ``{"behavior": {...}}``.

        Returns:
            ``definition["behavior"]["type"]``.

        Raises:
            ParamValidationError: The definition has no type string; the POST
                needs it as the behavior's wire type (``SM4_SCHEMA``).
        """
        behavior = definition.get("behavior")
        behavior_type = behavior.get("type") if isinstance(behavior, dict) else None
        if not isinstance(behavior_type, str) or not behavior_type:
            raise ParamValidationError(
                "A saved behavior definition needs a behavior type string at "
                "definition.behavior.type (for example 'funnel').",
                code="SM4_SCHEMA",
                details={"path": "definition.behavior.type"},
            )
        return behavior_type

    def delete_behavior(self, behavior_id: int, *, force: bool = False) -> None:
        """Delete one saved behavior, after a read that confirms it exists and is yours to edit.

        Sends the bulk delete with the one id, because the bulk route is the
        one that checks the caller's permission; the single-behavior route
        does not. The bulk route skips unknown ids with no error, so this
        method reads the behavior first. For an unknown or deleted id that
        read fails with a server 500 (``ServerError``), and nothing is
        deleted.

        The server's bulk delete lets a project superadmin delete behaviors
        that other users created, even when the behavior's
        ``can_update_basic`` flag is false for that account. So this method
        refuses a behavior whose ``can_update_basic`` is false, unless
        ``force`` is true. A read without the flag does not refuse.

        Args:
            behavior_id: The saved behavior id.
            force: Delete even when the read says that the caller cannot
                edit the behavior. The existence read still runs.

        Raises:
            ParamValidationError: The read shows ``can_update_basic`` false
                and ``force`` is false; nothing was deleted
                (``BH4_DELETE_NOT_PERMITTED``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The caller cannot read or edit the behavior (403).
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx), including the read of an
                unknown or deleted behavior id.

        Example:
            ```python
            ws = Workspace()
            ws.delete_behavior(3001)
            ```
        """
        client = self._require_api_client()
        row = client.get_behavior(behavior_id)
        if not force and row.get("can_update_basic") is False:
            self._refuse_delete("behavior", [row])
        client.delete_behaviors([behavior_id])

    def delete_behaviors(
        self, behavior_ids: Sequence[int], *, force: bool = False
    ) -> None:
        """Delete several saved behaviors with one bulk request.

        The server skips ids that do not name a behavior of the project,
        with no error, so a typo in an id passes silently. Use
        :meth:`delete_behavior` to delete one behavior with an existence
        check. An empty sequence sends no request.

        The server's bulk delete lets a project superadmin delete behaviors
        that other users created. So, unless ``force`` is true, this method
        reads the behavior list once and refuses the whole request, before
        the delete, when any target has ``can_update_basic`` false. Ids that
        the list does not hold are not refused; the server skips them.

        Args:
            behavior_ids: The saved behavior ids to delete.
            force: Skip the list read and the permission guard, and send the
                delete as given.

        Raises:
            ParamValidationError: A target has ``can_update_basic`` false and
                ``force`` is false; nothing was deleted. The error lists every
                refused id (``BH4_DELETE_NOT_PERMITTED``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: The caller cannot edit one of the behaviors (403).
            RateLimitError: Rate limit exceeded after retries (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            drafts = ws.list_behaviors(name_contains="draft")
            ws.delete_behaviors([b.id for b in drafts])
            ```
        """
        if not behavior_ids:
            return
        client = self._require_api_client()
        if not force:
            self._check_bulk_delete("behavior", behavior_ids, client.list_behaviors())
        client.delete_behaviors(list(behavior_ids))

    # =============================================================================
    # Data Governance — Tracking & History (Phase 027)
    # =============================================================================

    def get_tracking_metadata(self, event_name: str) -> dict[str, Any]:
        """Get tracking metadata for an event.

        Retrieves information about how an event is being tracked
        (sources, SDKs, volume, etc.).

        Args:
            event_name: Name of the event.

        Returns:
            Raw tracking metadata dictionary.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Event not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            metadata = ws.get_tracking_metadata("Signup")
            print(metadata)
            ```
        """
        client = self._require_api_client()
        return client.get_tracking_metadata(event_name)

    def get_event_history(self, event_name: str) -> list[dict[str, Any]]:
        """Get change history for an event definition.

        Args:
            event_name: Name of the event.

        Returns:
            List of history entries (raw dictionaries) showing changes
            to the event definition over time.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Event not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            history = ws.get_event_history("Signup")
            for entry in history:
                print(f"{entry['timestamp']}: {entry['action']}")
            ```
        """
        client = self._require_api_client()
        return client.get_event_history(event_name)

    def get_property_history(
        self, property_name: str, entity_type: str
    ) -> list[dict[str, Any]]:
        """Get change history for a property definition.

        Args:
            property_name: Name of the property.
            entity_type: Entity type (e.g. ``"event"``, ``"user"``,
                ``"group"``).

        Returns:
            List of history entries (raw dictionaries) showing changes
            to the property definition over time.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Property not found (404).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            history = ws.get_property_history("plan_type", "event")
            for entry in history:
                print(f"{entry['timestamp']}: {entry['action']}")
            ```
        """
        client = self._require_api_client()
        return client.get_property_history(property_name, entity_type)

    # ---- Export ----

    def export_lexicon(
        self, *, export_types: list[str] | None = None
    ) -> dict[str, Any]:
        """Export Lexicon data definitions.

        Exports event and property definitions from Lexicon, optionally
        filtered by type.

        Args:
            export_types: Optional list of types to export (e.g.
                ``["All Events and Properties", "All User Profile Properties"]``).

        Returns:
            Raw export dictionary containing the exported definitions.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            export = ws.export_lexicon(
                export_types=["All Events and Properties"]
            )
            print(len(export.get("events", [])))
            ```
        """
        client = self._require_api_client()
        return client.export_lexicon(export_types=export_types)

    # =========================================================================
    # Schema Registry CRUD (Phase 028)
    # =========================================================================

    def list_schema_registry(
        self,
        *,
        entity_type: str | None = None,
    ) -> list[SchemaEntry]:
        """List schema registry entries.

        Args:
            entity_type: Filter by entity type ("event", "custom_event",
                "profile"). If None, returns all schemas.

        Returns:
            List of ``SchemaEntry`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            RateLimitError: Rate limit exceeded (429).

        Example:
            ```python
            ws = Workspace()
            schemas = ws.list_schema_registry(entity_type="event")
            for s in schemas:
                print(f"{s.name}: {s.entity_type}")
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_schema_registry(entity_type=entity_type)
        return validate_response_models(
            SchemaEntry, raw_list, endpoint="list_schema_registry"
        )

    def create_schema(
        self,
        entity_type: str,
        entity_name: str,
        schema_json: dict[str, Any],
    ) -> dict[str, Any]:
        """Create a single schema definition.

        Args:
            entity_type: Entity type ("event", "custom_event", "profile").
            entity_name: Entity name (event name or "$user" for profile).
            schema_json: JSON Schema Draft 7 definition.

        Returns:
            Created schema as dict.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            RateLimitError: Rate limit exceeded (429).

        Example:
            ```python
            ws = Workspace()
            ws.create_schema("event", "Purchase", {
                "properties": {"amount": {"type": "number"}}
            })
            ```
        """
        client = self._require_api_client()
        return client.create_schema(entity_type, entity_name, schema_json)

    def create_schemas_bulk(
        self,
        params: BulkCreateSchemasParams,
    ) -> BulkCreateSchemasResponse:
        """Bulk create schemas.

        Args:
            params: Bulk creation parameters with entries list and
                optional truncate flag.

        Returns:
            Response with ``added`` and ``deleted`` counts.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).
            RateLimitError: Rate limit exceeded (429).

        Example:
            ```python
            ws = Workspace()
            result = ws.create_schemas_bulk(BulkCreateSchemasParams(
                entries=[SchemaEntry(...)], truncate=True
            ))
            print(f"Added: {result.added}")
            ```
        """
        client = self._require_api_client()
        raw = client.create_schemas_bulk(
            params.model_dump(exclude_none=True, by_alias=True)
        )
        return validate_response_model(
            BulkCreateSchemasResponse, raw, endpoint="create_schemas_bulk"
        )

    def update_schema(
        self,
        entity_type: str,
        entity_name: str,
        schema_json: dict[str, Any],
    ) -> dict[str, Any]:
        """Update a single schema definition (merge semantics).

        Args:
            entity_type: Entity type.
            entity_name: Entity name.
            schema_json: Partial JSON Schema to merge with existing.

        Returns:
            Updated schema as dict.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Entity not found or validation error (400, 404).
            RateLimitError: Rate limit exceeded (429).

        Example:
            ```python
            ws = Workspace()
            ws.update_schema("event", "Purchase", {
                "properties": {"tax": {"type": "number"}}
            })
            ```
        """
        client = self._require_api_client()
        return client.update_schema(entity_type, entity_name, schema_json)

    def update_schemas_bulk(
        self,
        params: BulkCreateSchemasParams,
    ) -> list[BulkPatchResult]:
        """Bulk update schemas (merge semantics per entry).

        Args:
            params: Bulk update parameters with entries list.

        Returns:
            List of per-entry results with status ("ok" or "error").

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            RateLimitError: Rate limit exceeded (429).

        Example:
            ```python
            ws = Workspace()
            results = ws.update_schemas_bulk(BulkCreateSchemasParams(
                entries=[SchemaEntry(...)]
            ))
            for r in results:
                print(f"{r.name}: {r.status}")
            ```
        """
        client = self._require_api_client()
        raw_list = client.update_schemas_bulk(
            params.model_dump(exclude_none=True, by_alias=True)
        )
        return validate_response_models(
            BulkPatchResult, raw_list, endpoint="update_schemas_bulk"
        )

    def delete_schemas(
        self,
        *,
        entity_type: str | None = None,
        entity_name: str | None = None,
    ) -> DeleteSchemasResponse:
        """Delete schemas by entity type and/or name.

        If both provided, deletes a single schema. If only entity_type,
        deletes all schemas of that type. If neither, deletes all schemas.

        Args:
            entity_type: Filter by entity type.
            entity_name: Filter by entity name (requires entity_type).

        Returns:
            Response with ``delete_count``.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid parameters (400).
            RateLimitError: Rate limit exceeded (429).
            MixpanelHeadlessError: If entity_name is provided without entity_type.

        Example:
            ```python
            ws = Workspace()
            resp = ws.delete_schemas(entity_type="event", entity_name="Purchase")
            print(f"Deleted: {resp.delete_count}")
            ```
        """
        if entity_name is not None and entity_type is None:
            raise MixpanelHeadlessError(
                "entity_name requires entity_type: providing entity_name "
                "without entity_type would delete all schemas",
            )
        client = self._require_api_client()
        raw = client.delete_schemas(entity_type=entity_type, entity_name=entity_name)
        return validate_response_model(
            DeleteSchemasResponse, raw, endpoint="delete_schemas"
        )

    # =========================================================================
    # Schema Enforcement (Phase 028)
    # =========================================================================

    def get_schema_enforcement(
        self,
        *,
        fields: str | None = None,
    ) -> SchemaEnforcementConfig:
        """Get current schema enforcement configuration.

        Args:
            fields: Comma-separated field names to return (e.g.,
                "ruleEvent,state"). If None, returns all fields.

        Returns:
            Schema enforcement configuration.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: No enforcement configured (404).

        Example:
            ```python
            ws = Workspace()
            config = ws.get_schema_enforcement()
            print(f"Rule: {config.rule_event}")
            ```
        """
        client = self._require_api_client()
        raw = client.get_schema_enforcement(fields=fields)
        return validate_response_model(
            SchemaEnforcementConfig, raw, endpoint="get_schema_enforcement"
        )

    def init_schema_enforcement(
        self,
        params: InitSchemaEnforcementParams,
    ) -> dict[str, Any]:
        """Initialize schema enforcement.

        Args:
            params: Init parameters with rule_event.

        Returns:
            Raw API response as dict.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Already initialized or invalid rule_event (400).

        Example:
            ```python
            ws = Workspace()
            ws.init_schema_enforcement(
                InitSchemaEnforcementParams(rule_event="Warn and Accept")
            )
            ```
        """
        client = self._require_api_client()
        return client.init_schema_enforcement(
            params.model_dump(exclude_none=True, by_alias=True)
        )

    def update_schema_enforcement(
        self,
        params: UpdateSchemaEnforcementParams,
    ) -> dict[str, Any]:
        """Partially update enforcement configuration.

        Args:
            params: Partial update parameters.

        Returns:
            Raw API response as dict.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: No enforcement configured or validation error (400).

        Example:
            ```python
            ws = Workspace()
            ws.update_schema_enforcement(
                UpdateSchemaEnforcementParams(rule_event="Warn and Drop")
            )
            ```
        """
        client = self._require_api_client()
        return client.update_schema_enforcement(
            params.model_dump(exclude_none=True, by_alias=True)
        )

    def replace_schema_enforcement(
        self,
        params: ReplaceSchemaEnforcementParams,
    ) -> dict[str, Any]:
        """Fully replace enforcement configuration.

        Args:
            params: Complete replacement parameters.

        Returns:
            Raw API response as dict.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).

        Example:
            ```python
            ws = Workspace()
            ws.replace_schema_enforcement(ReplaceSchemaEnforcementParams(
                events=[...], common_properties=[...],
                user_properties=[...], rule_event="Warn and Hide",
                notification_emails=["admin@example.com"],
            ))
            ```
        """
        client = self._require_api_client()
        return client.replace_schema_enforcement(
            params.model_dump(exclude_none=True, by_alias=True)
        )

    def delete_schema_enforcement(self) -> dict[str, Any]:
        """Delete enforcement configuration.

        Returns:
            Raw API response as dict.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: No enforcement configured (404).

        Example:
            ```python
            ws = Workspace()
            ws.delete_schema_enforcement()
            ```
        """
        client = self._require_api_client()
        return client.delete_schema_enforcement()

    # =========================================================================
    # Data Auditing (Phase 028)
    # =========================================================================

    def run_audit(self) -> AuditResponse:
        """Run a full data audit (events + properties).

        Returns:
            Audit response with violations and ``computed_at`` timestamp.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: No schemas defined (400).

        Example:
            ```python
            ws = Workspace()
            audit = ws.run_audit()
            for v in audit.violations:
                print(f"{v.violation}: {v.name} ({v.count})")
            ```
        """
        client = self._require_api_client()
        raw = client.run_audit()
        # raw is [violations_list, {"computed_at": ...}]
        if not raw:
            return AuditResponse(violations=[], computed_at="")
        if not isinstance(raw[0], list):
            raise MixpanelHeadlessError(
                f"Unexpected audit response: expected list of violations, "
                f"got {type(raw[0]).__name__}",
            )
        violations = validate_response_models(
            AuditViolation, raw[0], endpoint="run_audit"
        )
        metadata = raw[1] if len(raw) > 1 and isinstance(raw[1], dict) else {}
        return AuditResponse(
            violations=violations,
            computed_at=metadata.get("computed_at", ""),
        )

    def run_audit_events_only(self) -> AuditResponse:
        """Run an events-only data audit (faster).

        Returns:
            Audit response with event violations only.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: No schemas defined (400).

        Example:
            ```python
            ws = Workspace()
            audit = ws.run_audit_events_only()
            ```
        """
        client = self._require_api_client()
        raw = client.run_audit_events_only()
        if not raw:
            return AuditResponse(violations=[], computed_at="")
        if not isinstance(raw[0], list):
            raise MixpanelHeadlessError(
                f"Unexpected audit response: expected list of violations, "
                f"got {type(raw[0]).__name__}",
            )
        violations = validate_response_models(
            AuditViolation, raw[0], endpoint="run_audit_events_only"
        )
        metadata = raw[1] if len(raw) > 1 and isinstance(raw[1], dict) else {}
        return AuditResponse(
            violations=violations,
            computed_at=metadata.get("computed_at", ""),
        )

    # =========================================================================
    # Data Volume Anomalies (Phase 028)
    # =========================================================================

    def list_data_volume_anomalies(
        self,
        *,
        query_params: dict[str, str] | None = None,
    ) -> list[DataVolumeAnomaly]:
        """List detected data volume anomalies.

        Args:
            query_params: Optional filters (status, limit, event_id, etc.).

        Returns:
            List of ``DataVolumeAnomaly`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).

        Example:
            ```python
            ws = Workspace()
            anomalies = ws.list_data_volume_anomalies(
                query_params={"status": "open"}
            )
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_data_volume_anomalies(query_params=query_params)
        return validate_response_models(
            DataVolumeAnomaly, raw_list, endpoint="list_data_volume_anomalies"
        )

    def update_anomaly(
        self,
        params: UpdateAnomalyParams,
    ) -> dict[str, Any]:
        """Update the status of a single anomaly.

        Args:
            params: Update parameters with id, status, and anomaly_class.

        Returns:
            Raw API response as dict.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Anomaly not found or invalid parameters (400).

        Example:
            ```python
            ws = Workspace()
            ws.update_anomaly(UpdateAnomalyParams(
                id=123, status="dismissed", anomaly_class="Event"
            ))
            ```
        """
        client = self._require_api_client()
        return client.update_anomaly(params.model_dump(by_alias=True))

    def bulk_update_anomalies(
        self,
        params: BulkUpdateAnomalyParams,
    ) -> dict[str, Any]:
        """Bulk update anomaly statuses.

        Args:
            params: Bulk update with anomalies list and target status.

        Returns:
            Raw API response as dict.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid parameters (400).

        Example:
            ```python
            ws = Workspace()
            ws.bulk_update_anomalies(BulkUpdateAnomalyParams(
                anomalies=[BulkAnomalyEntry(id=1, anomaly_class="Event")],
                status="dismissed",
            ))
            ```
        """
        client = self._require_api_client()
        return client.bulk_update_anomalies(params.model_dump(by_alias=True))

    # =========================================================================
    # Event Deletion Requests (Phase 028)
    # =========================================================================

    def list_deletion_requests(self) -> list[EventDeletionRequest]:
        """List all event deletion requests.

        Returns:
            List of ``EventDeletionRequest`` objects.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).

        Example:
            ```python
            ws = Workspace()
            for r in ws.list_deletion_requests():
                print(f"{r.event_name}: {r.status}")
            ```
        """
        client = self._require_api_client()
        raw_list = client.list_deletion_requests()
        return validate_response_models(
            EventDeletionRequest, raw_list, endpoint="list_deletion_requests"
        )

    def create_deletion_request(
        self,
        params: CreateDeletionRequestParams,
    ) -> list[EventDeletionRequest]:
        """Create a new event deletion request.

        Args:
            params: Deletion parameters with event_name, from_date,
                to_date, and optional filters.

        Returns:
            Updated full list of deletion requests.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Validation error (400).

        Example:
            ```python
            ws = Workspace()
            requests = ws.create_deletion_request(
                CreateDeletionRequestParams(
                    event_name="Test", from_date="2026-01-01",
                    to_date="2026-01-31",
                )
            )
            ```
        """
        client = self._require_api_client()
        raw_list = client.create_deletion_request(
            params.model_dump(exclude_none=True, by_alias=True)
        )
        return validate_response_models(
            EventDeletionRequest, raw_list, endpoint="create_deletion_request"
        )

    def cancel_deletion_request(self, request_id: int) -> list[EventDeletionRequest]:
        """Cancel a pending deletion request.

        Args:
            request_id: Deletion request ID to cancel.

        Returns:
            Updated full list of deletion requests.

        Raises:
            ResponseValidationError: Malformed API response payload
                (``RESPONSE_VALIDATION_ERROR``).
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Request not found or not cancellable (400).

        Example:
            ```python
            ws = Workspace()
            requests = ws.cancel_deletion_request(42)
            ```
        """
        client = self._require_api_client()
        raw_list = client.cancel_deletion_request(request_id)
        return validate_response_models(
            EventDeletionRequest, raw_list, endpoint="cancel_deletion_request"
        )

    def preview_deletion_filters(
        self,
        params: PreviewDeletionFiltersParams,
    ) -> list[dict[str, Any]]:
        """Preview what events a deletion filter would match.

        This is a read-only operation that does not modify any data.

        Args:
            params: Preview parameters with event_name, date range,
                and optional filters.

        Returns:
            List of expanded/normalized filters.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Invalid filter parameters (400).

        Example:
            ```python
            ws = Workspace()
            preview = ws.preview_deletion_filters(
                PreviewDeletionFiltersParams(
                    event_name="Test", from_date="2026-01-01",
                    to_date="2026-01-31",
                )
            )
            ```
        """
        client = self._require_api_client()
        return client.preview_deletion_filters(
            params.model_dump(exclude_none=True, by_alias=True)
        )

    # =========================================================================
    # QUERY USER ENGINE
    # =========================================================================

    def _resolve_and_build_user_params(
        self,
        *,
        where: Filter | list[Filter] | str | None = None,
        cohort: int | CohortDefinition | None = None,
        properties: list[str] | None = None,
        sort_by: str | None = None,
        sort_order: Literal["ascending", "descending"] = "descending",
        search: str | None = None,
        distinct_id: str | None = None,
        distinct_ids: list[str] | None = None,
        group_id: str | None = None,
        as_of: str | int | None = None,
        mode: Literal["profiles", "aggregate"] = "aggregate",
        aggregate: Literal[
            "count", "extremes", "percentile", "numeric_summary"
        ] = "count",
        aggregate_property: str | None = None,
        percentile: float | None = None,
        segment_by: list[int] | None = None,
        parallel: bool = False,
        workers: int = 5,
        limit: int | None = 1,
        include_all_users: bool = False,
    ) -> dict[str, Any]:
        """Validate arguments and build engage API params dict.

        Performs two-layer validation (argument-level then param-level)
        and translates high-level Python arguments into the flat dict
        expected by ``export_profiles_page()``.

        Args:
            where: Filter profiles by property values. Accepts a single
                ``Filter``, a list of ``Filter`` objects (AND-combined),
                a raw selector string, or ``None``. See :meth:`query_user`
                for the supported ``Filter`` constructors.
            cohort: Filter by cohort membership. An ``int`` for a saved
                cohort ID, or a ``CohortDefinition`` for an inline
                cohort definition.
            properties: Output properties to include in results.
            sort_by: Property name to sort results by.
            sort_order: Sort direction (``"ascending"`` or ``"descending"``).
            search: Full-text search term applied to profile properties.
            distinct_id: Look up a single user by distinct ID.
            distinct_ids: Batch look up multiple users by distinct IDs.
            group_id: Query group profiles instead of user profiles.
            as_of: Point-in-time query. An ISO date string (``YYYY-MM-DD``)
                is converted to a Unix timestamp; an ``int`` is passed
                through directly.
            mode: Output mode (``"profiles"`` or ``"aggregate"``).
            aggregate: Aggregation function for aggregate mode. One of
                ``"count"`` (profile count), ``"extremes"`` (min/max),
                ``"percentile"`` (Nth percentile), or
                ``"numeric_summary"`` (count/mean/var/sum_of_squares).
            aggregate_property: Property to aggregate on (required for
                non-count aggregations).
            percentile: Percentile value (0-100 exclusive). Required
                when ``aggregate="percentile"``.
            segment_by: Cohort IDs for segmented aggregation.
            parallel: Whether to enable concurrent page fetching.
            workers: Maximum concurrent workers for parallel fetching.
            limit: Maximum profiles to return. Defaults to ``1``. Used
                for argument-level validation (U3); not included in the
                returned params dict.
            include_all_users: Include non-members in cohort query results.

        Returns:
            Engage API params dict ready for ``export_profiles_page()``.

        Raises:
            BookmarkValidationError: If any validation rule fails at
                either the argument level (U1-U28) or the param level
                (UP1-UP4).

        Example:
            ```python
            ws = Workspace()
            params = ws._resolve_and_build_user_params(
                where=Filter.equals("plan", "premium"),
                sort_by="ltv",
            )
            # {"where": 'properties["plan"] == "premium"',
            #  "sort_key": 'properties["ltv"]',
            #  "sort_order": "descending"}
            ```
        """
        # Type guard for where
        if where is not None and not isinstance(where, (Filter, list, str)):
            raise BookmarkValidationError(
                errors=[
                    ValidationError(
                        path="where",
                        message=(
                            f"where must be a Filter, list[Filter], str, or None "
                            f"(got {type(where).__name__})"
                        ),
                        code="U9",
                    )
                ],
            )

        # Layer 1: argument-level validation
        arg_errors = validate_user_args(
            where=where,
            cohort=cohort,
            properties=properties,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            search=search,
            distinct_id=distinct_id,
            distinct_ids=distinct_ids,
            group_id=group_id,
            as_of=as_of,
            mode=mode,
            aggregate=aggregate,
            aggregate_property=aggregate_property,
            percentile=percentile,
            segment_by=segment_by,
            parallel=parallel,
            workers=workers,
            include_all_users=include_all_users,
        )
        error_severity = [e for e in arg_errors if e.severity == "error"]
        if error_severity:
            raise BookmarkValidationError(errors=error_severity)

        # Build params dict
        params: dict[str, Any] = {}

        # --- where handling ---
        cohort_from_filter: Filter | None = None
        if isinstance(where, str):
            params["where"] = where
        elif isinstance(where, (Filter, list)):
            filters_list = [where] if isinstance(where, Filter) else where
            remaining, cohort_from_filter = extract_cohort_filter(filters_list)
            if remaining:
                try:
                    selector = filters_to_selector(remaining)
                except ValueError as exc:
                    raise BookmarkValidationError(
                        errors=[
                            ValidationError(
                                path="where",
                                message=str(exc),
                                code="U_FILTER",
                            )
                        ]
                    ) from exc
                if selector:
                    params["where"] = selector

        # --- cohort handling ---
        if cohort is not None:
            if isinstance(cohort, int):
                params["filter_by_cohort"] = json.dumps({"id": cohort})
            elif isinstance(cohort, CohortDefinition):
                params["filter_by_cohort"] = json.dumps(
                    {"raw_cohort": _sanitize_raw_cohort(cohort.to_dict())}
                )
        elif cohort_from_filter is not None:
            # Extract cohort ID from the Filter.in_cohort() value
            # Structure: [{"cohort": {"id": N, "negated": bool, "name": str}}]
            raw_value = cohort_from_filter._value
            if not isinstance(raw_value, list) or len(raw_value) == 0:
                raise BookmarkValidationError(
                    errors=[
                        ValidationError(
                            path="where",
                            message=(
                                "Expected non-empty list from Filter.in_cohort() "
                                f"value, got {type(raw_value).__name__}"
                            ),
                            code="U_COHORT",
                        )
                    ]
                )
            first_item = raw_value[0]
            if not isinstance(first_item, dict):
                raise BookmarkValidationError(
                    errors=[
                        ValidationError(
                            path="where",
                            message=(
                                "Expected dict in Filter.in_cohort() value, "
                                f"got {type(first_item).__name__}"
                            ),
                            code="U_COHORT",
                        )
                    ]
                )
            if "cohort" not in first_item:
                raise BookmarkValidationError(
                    errors=[
                        ValidationError(
                            path="where",
                            message=(
                                "Filter.in_cohort() value missing 'cohort' "
                                f"key: {first_item!r}"
                            ),
                            code="U_COHORT",
                        )
                    ]
                )
            cohort_wrapper: dict[str, Any] = first_item["cohort"]
            if "id" in cohort_wrapper:
                params["filter_by_cohort"] = json.dumps({"id": cohort_wrapper["id"]})
            elif "raw_cohort" in cohort_wrapper:
                params["filter_by_cohort"] = json.dumps(
                    {"raw_cohort": cohort_wrapper["raw_cohort"]}
                )
            else:
                raise BookmarkValidationError(
                    errors=[
                        ValidationError(
                            path="where",
                            message=(
                                "Filter.in_cohort() value has no 'id' or "
                                f"'raw_cohort' key: {cohort_wrapper!r}"
                            ),
                            code="U_COHORT",
                        )
                    ]
                )

        # --- properties → output_properties ---
        if properties is not None:
            params["output_properties"] = json.dumps(properties)

        # --- sort_by → sort_key ---
        if sort_by is not None:
            escaped_sort = sort_by.replace("\\", "\\\\").replace('"', '\\"')
            params["sort_key"] = f'properties["{escaped_sort}"]'
            params["sort_order"] = sort_order

        # --- as_of → as_of_timestamp ---
        if as_of is not None:
            if isinstance(as_of, str):
                params["as_of_timestamp"] = calendar.timegm(
                    _date.fromisoformat(as_of).timetuple()
                )
            elif isinstance(as_of, int):
                params["as_of_timestamp"] = as_of

        # --- distinct_id ---
        if distinct_id is not None:
            params["distinct_id"] = distinct_id

        # --- distinct_ids ---
        if distinct_ids is not None:
            params["distinct_ids"] = json.dumps(distinct_ids)

        # --- group_id → data_group_id ---
        if group_id is not None:
            params["data_group_id"] = group_id

        # --- search ---
        if search is not None:
            params["search"] = search

        # --- include_all_users (only when cohort is set) ---
        if "filter_by_cohort" in params:
            params["include_all_users"] = include_all_users

        # --- aggregate mode ---
        if mode == "aggregate":
            if aggregate == "count":
                action = "count()"
            else:
                escaped_agg_prop = (
                    aggregate_property.replace("\\", "\\\\").replace('"', '\\"')
                    if aggregate_property is not None
                    else ""
                )
                if aggregate == "percentile":
                    action = (
                        f'percentile(properties["{escaped_agg_prop}"], {percentile})'
                    )
                else:
                    action = f'{aggregate}(properties["{escaped_agg_prop}"])'
            params["action"] = action
            if segment_by is not None:
                params["segment_by_cohorts"] = json.dumps(
                    {str(sid): True for sid in segment_by}
                )

        # Layer 2: param-level validation
        param_errors = validate_user_params(params)
        if param_errors:
            raise BookmarkValidationError(errors=param_errors)

        return params

    def _execute_user_query_sequential(
        self,
        params: dict[str, Any],
        limit: int | None,
    ) -> tuple[list[dict[str, Any]], int, str, dict[str, Any]]:
        """Execute a user profile query with sequential page fetching.

        Fetches profiles from the Engage API one page at a time,
        collecting results until the requested limit is reached or
        all pages are exhausted.

        Args:
            params: Engage API params dict from
                ``_resolve_and_build_user_params()``.
            limit: Maximum number of profiles to collect. ``None`` means
                fetch all matching profiles.

        Returns:
            Tuple of ``(profiles, total, computed_at, meta)`` where:

            - **profiles**: List of normalized profile dicts (truncated
              to *limit*).
            - **total**: Number of profiles returned (equals
              ``len(profiles)``).
            - **computed_at**: ISO timestamp of when the query was
              executed.
            - **meta**: Execution metadata dict with ``session_id``,
              ``pages_fetched``, and ``parallel`` keys.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            RateLimitError: API rate limit exceeded (429).
            APIError: Other API communication errors.

        Example:
            ```python
            params = ws._resolve_and_build_user_params(
                where=Filter.equals("plan", "premium"),
            )
            profiles, total, computed_at, meta = (
                ws._execute_user_query_sequential(params, limit=10)
            )
            ```
        """
        api_client = self._require_api_client()

        # Reuse _build_page_kwargs for params→kwargs translation.
        # Pass limit server-side for efficient fetching.
        # We return len(profiles) as total — the count of profiles in
        # this response, not the API's total field (which reflects
        # the full matching population). Use mode="aggregate",
        # aggregate="count" for the full count.
        api_kwargs = self._build_page_kwargs(params)
        api_kwargs["limit"] = limit

        result = api_client.export_profiles_page(page=0, **api_kwargs)
        profiles: list[dict[str, Any]] = [transform_profile(p) for p in result.profiles]
        session_id = result.session_id
        pages_fetched = 1

        # Check if we already have enough
        if limit is not None and len(profiles) >= limit:
            profiles = profiles[:limit]
        elif result.has_more and result.profiles:
            # Paginate for more (guard: stop if page returns no profiles)
            current_page = 0
            while result.has_more:
                if limit is not None and len(profiles) >= limit:
                    break
                current_page += 1
                result = api_client.export_profiles_page(
                    page=current_page,
                    session_id=session_id,
                    **api_kwargs,
                )
                if not result.profiles:
                    break
                profiles.extend(transform_profile(p) for p in result.profiles)
                pages_fetched += 1

            # Slice with None returns all profiles (intentional for limit=None)
            profiles = profiles[:limit]

        computed_at = datetime.now(timezone.utc).isoformat()
        meta: dict[str, Any] = {
            "session_id": session_id,
            "pages_fetched": pages_fetched,
            "parallel": False,
        }

        return profiles, len(profiles), computed_at, meta

    def query_user(
        self,
        *,
        where: Filter | list[Filter] | str | None = None,
        cohort: int | CohortDefinition | None = None,
        properties: list[str] | None = None,
        sort_by: str | None = None,
        sort_order: Literal["ascending", "descending"] = "descending",
        limit: int | None = 1,
        search: str | None = None,
        distinct_id: str | None = None,
        distinct_ids: list[str] | None = None,
        group_id: str | None = None,
        as_of: str | int | None = None,
        mode: Literal["profiles", "aggregate"] = "aggregate",
        aggregate: Literal[
            "count", "extremes", "percentile", "numeric_summary"
        ] = "count",
        aggregate_property: str | None = None,
        percentile: float | None = None,
        segment_by: list[int] | None = None,
        parallel: bool = False,
        workers: int = 5,
        include_all_users: bool = False,
    ) -> UserQueryResult:
        """Query user profiles from Mixpanel's Engage API.

        Provides a high-level interface to Mixpanel's Engage API for
        querying user profiles with typed filters, cohort membership,
        sorting, and pagination. Results are returned as a structured
        ``UserQueryResult`` with lazy DataFrame conversion.

        Args:
            where: Filter profiles by property values. Accepts a single
                ``Filter``, a list of ``Filter`` objects (AND-combined),
                a raw Engage selector string, or ``None``. These
                ``Filter`` constructors are supported: ``equals``,
                ``not_equals``, ``contains``, ``not_contains``,
                ``greater_than``, ``less_than``, ``at_least``,
                ``at_most``, ``between``, ``not_between``, ``is_set``,
                ``is_not_set``, ``is_true``, ``is_false``, ``on``,
                ``not_on``, ``before``, ``since``, ``date_between``,
                ``date_not_between``, ``in_the_last``,
                ``not_in_the_last``, ``in_the_next``, and one
                ``in_cohort``. Absolute dates are whole days in the
                project timezone. ``in_the_last``, ``not_in_the_last``,
                and ``in_the_next`` are rolling windows measured from
                the server's clock when the query runs, not calendar
                days. A week is 7 days, a month is 30 days, and a
                window can span at most 50 years. ``starts_with``,
                ``ends_with``, and ``list_contains`` have no Engage
                selector form: they raise ``BookmarkValidationError``
                with a workaround in the message. ``not_in_cohort`` is
                also rejected.
            cohort: Filter by cohort membership. An ``int`` for a saved
                cohort ID, or a ``CohortDefinition`` for an inline
                cohort definition.
            properties: Output properties to include in results.
            sort_by: Property name to sort results by.
            sort_order: Sort direction (``"ascending"`` or ``"descending"``).
            limit: Maximum profiles to return. Defaults to ``1`` for
                quick exploration. Use ``None`` to fetch all matching
                profiles.
            search: Full-text search term applied to profile properties.
            distinct_id: Look up a single user by distinct ID.
            distinct_ids: Batch look up multiple users by distinct IDs.
            group_id: Query group profiles instead of user profiles.
            as_of: Point-in-time query. An ISO date string (``YYYY-MM-DD``)
                is converted to a Unix timestamp; an ``int`` is passed
                through directly.
            mode: Output mode (``"profiles"`` or ``"aggregate"``).
            aggregate: Aggregation function for aggregate mode. One of
                ``"count"`` (profile count), ``"extremes"`` (min/max),
                ``"percentile"`` (Nth percentile), or
                ``"numeric_summary"`` (count/mean/var/sum_of_squares).
            aggregate_property: Property to aggregate on (required for
                non-count aggregations).
            percentile: Percentile value (0-100 exclusive). Required
                when ``aggregate="percentile"``.
            segment_by: Cohort IDs for segmented aggregation.
            parallel: Whether to enable concurrent page fetching.
            workers: Maximum concurrent workers for parallel fetching.
            include_all_users: Include non-members in cohort query results.

        Returns:
            ``UserQueryResult`` with profiles, total count, DataFrame,
            and execution metadata.

        Raises:
            BookmarkValidationError: If any validation rule fails.
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            RateLimitError: API rate limit exceeded (429).
            APIError: Other API communication errors.

        Example:
            ```python
            ws = Workspace()

            # Quick peek at one profile
            result = ws.query_user()
            print(result.df)

            # Filter premium users, sorted by LTV
            result = ws.query_user(
                where=Filter.equals("plan", "premium"),
                sort_by="ltv",
                sort_order="descending",
                limit=100,
            )
            print(f"Total premium users: {result.total}")
            print(result.df.head())

            # Batch lookup specific users
            result = ws.query_user(
                distinct_ids=["user_001", "user_002"],
                limit=None,
            )
            ```
        """
        params = self._resolve_and_build_user_params(
            where=where,
            cohort=cohort,
            properties=properties,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            search=search,
            distinct_id=distinct_id,
            distinct_ids=distinct_ids,
            group_id=group_id,
            as_of=as_of,
            mode=mode,
            aggregate=aggregate,
            aggregate_property=aggregate_property,
            percentile=percentile,
            segment_by=segment_by,
            parallel=parallel,
            workers=workers,
            include_all_users=include_all_users,
        )

        return self.run_user_params(
            params, limit=limit, parallel=parallel, workers=workers
        )

    def run_user_params(
        self,
        params: dict[str, Any],
        *,
        limit: int | None = 1,
        parallel: bool = False,
        workers: int = 5,
    ) -> UserQueryResult:
        """Run pre-built Engage API params against the Mixpanel API.

        The execution half of :meth:`build_user_params`. The mode is read
        from the params: a dict that carries an aggregate ``action`` key
        runs as an aggregate query, any other dict runs as a profiles
        query. ``limit``, ``parallel`` and ``workers`` are execution
        settings that :meth:`build_user_params` does not store, so they
        are passed here with the same defaults as :meth:`query_user`.

        Args:
            params: Engage API params dict, normally from
                :meth:`build_user_params`.
            limit: Maximum profiles to return in profiles mode. ``None``
                fetches all matching profiles. Ignored in aggregate mode.
                Default: ``1``.
            parallel: Fetch profile pages concurrently. Ignored when
                ``limit`` is ``1`` or in aggregate mode. Default: ``False``.
            workers: Maximum concurrent workers for parallel fetching.
                Default: ``5``.

        Returns:
            ``UserQueryResult`` with profiles or aggregate data, total
            count, DataFrame, and execution metadata.

        Raises:
            AuthenticationError: Invalid credentials (401).
            RateLimitError: API rate limit exceeded (429).
            APIError: Other API communication errors.

        Example:
            ```python
            params = ws.build_user_params(
                mode="profiles", where=Filter.equals("plan", "premium")
            )
            params["output_properties"] = json.dumps(["$email", "ltv"])
            result = ws.run_user_params(params, limit=500, parallel=True)
            print(result.df.head())
            ```
        """
        if "action" in params:
            aggregate_data, total, computed_at, meta = self._execute_user_aggregate(
                params
            )
            return UserQueryResult(
                computed_at=computed_at,
                total=total,
                profiles=[],
                params=params,
                meta=meta,
                mode="aggregate",
                aggregate_data=aggregate_data,
            )

        # Profiles mode — choose sequential or parallel
        if parallel and limit != 1:
            profiles, total, computed_at, meta = self._execute_user_query_parallel(
                params, limit, workers
            )
        else:
            if parallel and limit == 1:
                logger.debug("parallel=True ignored: limit=1 uses sequential path")
            profiles, total, computed_at, meta = self._execute_user_query_sequential(
                params, limit
            )

        return UserQueryResult(
            computed_at=computed_at,
            total=total,
            profiles=profiles,
            params=params,
            meta=meta,
            mode="profiles",
            aggregate_data=None,
        )

    def build_user_params(
        self,
        *,
        where: Filter | list[Filter] | str | None = None,
        cohort: int | CohortDefinition | None = None,
        properties: list[str] | None = None,
        sort_by: str | None = None,
        sort_order: Literal["ascending", "descending"] = "descending",
        search: str | None = None,
        distinct_id: str | None = None,
        distinct_ids: list[str] | None = None,
        group_id: str | None = None,
        as_of: str | int | None = None,
        mode: Literal["profiles", "aggregate"] = "aggregate",
        aggregate: Literal[
            "count", "extremes", "percentile", "numeric_summary"
        ] = "count",
        aggregate_property: str | None = None,
        percentile: float | None = None,
        segment_by: list[int] | None = None,
        limit: int | None = 1,
        parallel: bool = False,
        workers: int = 5,
        include_all_users: bool = False,
    ) -> dict[str, Any]:
        """Build engage API params without executing a query.

        Validates arguments and constructs the params dict that would be
        sent to the Engage API, without actually making an API call.
        Useful for debugging, testing, and inspecting the generated
        params before execution.

        Args:
            where: Filter profiles by property values. Accepts a single
                ``Filter``, a list of ``Filter`` objects (AND-combined),
                a raw selector string, or ``None``. The supported
                ``Filter`` constructors and the date rules are the same
                as for :meth:`query_user`.
            cohort: Filter by cohort membership. An ``int`` for a saved
                cohort ID, or a ``CohortDefinition`` for an inline
                cohort definition.
            properties: Output properties to include in results.
            sort_by: Property name to sort results by.
            sort_order: Sort direction (``"ascending"`` or ``"descending"``).
            search: Full-text search term applied to profile properties.
            distinct_id: Look up a single user by distinct ID.
            distinct_ids: Batch look up multiple users by distinct IDs.
            group_id: Query group profiles instead of user profiles.
            as_of: Point-in-time query. An ISO date string (``YYYY-MM-DD``)
                is converted to a Unix timestamp; an ``int`` is passed
                through directly.
            mode: Output mode (``"profiles"`` or ``"aggregate"``).
            aggregate: Aggregation function for aggregate mode. One of
                ``"count"`` (profile count), ``"extremes"`` (min/max),
                ``"percentile"`` (Nth percentile), or
                ``"numeric_summary"`` (count/mean/var/sum_of_squares).
            aggregate_property: Property to aggregate on (required for
                non-count aggregations).
            percentile: Percentile value (0-100 exclusive). Required
                when ``aggregate="percentile"``.
            segment_by: Cohort IDs for segmented aggregation.
            limit: Maximum profiles to return. Defaults to ``1``. Used
                for argument-level validation (U3); not included in the
                returned params dict.
            parallel: Whether to enable concurrent page fetching.
                Accepted for signature compatibility with ``query_user()``
                but has no effect on the returned params dict.
            workers: Maximum concurrent workers for parallel fetching.
                Accepted for signature compatibility with ``query_user()``
                but has no effect on the returned params dict.
            include_all_users: Include non-members in cohort query results.

        Returns:
            Engage API params dict. Does not include pagination params
            (``page``, ``session_id``) or ``limit``, which are added at
            execution time by ``query_user()``.

        Raises:
            BookmarkValidationError: If any validation rule fails at
                either the argument level (U1-U28) or the param level
                (UP1-UP4).

        Example:
            ```python
            ws = Workspace()
            params = ws.build_user_params(
                where=Filter.equals("plan", "premium"),
                sort_by="ltv",
            )
            print(params)
            # {"where": 'properties["plan"] == "premium"',
            #  "sort_key": 'properties["ltv"]',
            #  "sort_order": "descending"}
            ```
        """
        return self._resolve_and_build_user_params(
            where=where,
            cohort=cohort,
            properties=properties,
            sort_by=sort_by,
            sort_order=sort_order,
            search=search,
            distinct_id=distinct_id,
            distinct_ids=distinct_ids,
            group_id=group_id,
            as_of=as_of,
            mode=mode,
            aggregate=aggregate,
            aggregate_property=aggregate_property,
            percentile=percentile,
            segment_by=segment_by,
            limit=limit,
            parallel=parallel,
            workers=workers,
            include_all_users=include_all_users,
        )

    # =========================================================================
    # User Query — Aggregate Execution (T018)
    # =========================================================================

    def _execute_user_aggregate(
        self,
        params: dict[str, Any],
    ) -> tuple[dict[str, Any] | int | float | None, int, str, dict[str, Any]]:
        """Execute an aggregate query via the Engage stats endpoint.

        Calls ``api_client.engage_stats()`` with the appropriate parameters
        and parses the response into a structured tuple.

        Args:
            params: Engage API params dict from
                ``_resolve_and_build_user_params()``.

        Returns:
            Tuple of (aggregate_data, total, computed_at, meta) where
            aggregate_data is the raw result (scalar or dict), total is
            the count, computed_at is the ISO timestamp, and meta has
            execution metadata.

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            RateLimitError: API rate limit exceeded (429).
            APIError: Other API communication errors.
        """
        api_client = self._require_api_client()

        stats_kwargs: dict[str, Any] = {}
        if "where" in params:
            stats_kwargs["where"] = params["where"]
        if "action" in params:
            stats_kwargs["action"] = params["action"]
        if "filter_by_cohort" in params:
            stats_kwargs["filter_by_cohort"] = params["filter_by_cohort"]
        if "segment_by_cohorts" in params:
            raw = params["segment_by_cohorts"]
            stats_kwargs["segment_by_cohorts"] = (
                json.loads(raw) if isinstance(raw, str) else raw
            )
        if "data_group_id" in params:
            stats_kwargs["group_id"] = params["data_group_id"]
        if "as_of_timestamp" in params:
            stats_kwargs["as_of_timestamp"] = params["as_of_timestamp"]
        if "include_all_users" in params:
            stats_kwargs["include_all_users"] = params["include_all_users"]

        response = api_client.engage_stats(**stats_kwargs)

        aggregate_data = response.get("results")
        computed_at = response.get(
            "computed_at", datetime.now(timezone.utc).isoformat()
        )
        if isinstance(aggregate_data, (int, float)):
            total = int(aggregate_data) if params.get("action") == "count()" else 0
        else:
            total = 0

        action = params.get("action", "count()")
        segmented = "segment_by_cohorts" in params
        meta: dict[str, Any] = {"action": action, "segmented": segmented}

        return aggregate_data, total, computed_at, meta

    # =========================================================================
    # User Query — Parallel Execution (T022)
    # =========================================================================

    def _execute_user_query_parallel(
        self,
        params: dict[str, Any],
        limit: int | None,
        workers: int,
    ) -> tuple[list[dict[str, Any]], int, str, dict[str, Any]]:
        """Fetch profiles with concurrent page retrieval.

        Fetches page 0 sequentially for metadata, then dispatches
        remaining pages via ``ThreadPoolExecutor``. Failed pages are
        recorded in metadata rather than aborting the query.

        Args:
            params: Engage API params dict.
            limit: Maximum profiles to return, or ``None`` for all.
            workers: Maximum concurrent workers (capped at 5).

        Returns:
            Tuple of (profiles, total, computed_at, meta).

        Raises:
            ConfigError: If credentials are not available.
            AuthenticationError: Invalid credentials (401).
            RateLimitError: API rate limit exceeded (429).
            ServerError: Mixpanel server error (5xx).
            QueryError: Query execution failed (400).

        Example:
            ```python
            profiles, total, ts, meta = ws._execute_user_query_parallel(
                params={"where": 'properties["plan"] == "premium"'},
                limit=5000,
                workers=3,
            )
            ```
        """
        api_client = self._require_api_client()
        capped_workers = min(workers, 5)
        page_kwargs = self._build_page_kwargs(params)

        # Page 0: get metadata
        page0 = api_client.export_profiles_page(page=0, **page_kwargs)
        total = page0.total
        page_size = page0.page_size or 1000
        session_id = page0.session_id
        computed_at = datetime.now(timezone.utc).isoformat()

        all_profiles = [transform_profile(p) for p in page0.profiles]

        if limit is None:
            pages_needed = math.ceil(total / page_size)
        else:
            # Cap by total to avoid fetching empty pages when limit > total
            effective = min(limit, total) if total > 0 else limit
            pages_needed = math.ceil(effective / page_size)

        # Single page — skip parallel overhead
        if pages_needed <= 1 or not page0.has_more:
            all_profiles = all_profiles[:limit]
            return (
                all_profiles,
                len(all_profiles),
                computed_at,
                {
                    "session_id": session_id,
                    "pages_fetched": 1,
                    "failed_pages": [],
                    "parallel": True,
                    "workers": capped_workers,
                },
            )

        if pages_needed > 48:
            logger.warning(
                "Fetching %d pages may trigger rate limiting "
                "(engage API allows ~60 queries/hour).",
                pages_needed,
            )

        failed_pages: list[int] = []
        page_results: dict[int, list[dict[str, Any]]] = {}

        def _fetch_page(
            page_num: int,
        ) -> tuple[int, list[dict[str, Any]]]:
            """Fetch and normalize a single page."""
            result = api_client.export_profiles_page(
                page=page_num,
                session_id=session_id,
                **page_kwargs,
            )
            return page_num, [transform_profile(p) for p in result.profiles]

        with ThreadPoolExecutor(max_workers=capped_workers) as executor:
            futures = {
                executor.submit(_fetch_page, p): p for p in range(1, pages_needed)
            }
            for future in as_completed(futures):
                page_num = futures[future]
                try:
                    pnum, profiles = future.result()
                    page_results[pnum] = profiles
                except (
                    AuthenticationError,
                    RateLimitError,
                    ServerError,
                    QueryError,
                ):
                    for f in futures:
                        f.cancel()
                    raise
                except Exception as exc:
                    logger.warning(
                        "Failed to fetch page %d (%s: %s), "
                        "continuing with partial results",
                        page_num,
                        type(exc).__name__,
                        exc,
                        exc_info=True,
                    )
                    failed_pages.append(page_num)

        for p in sorted(page_results.keys()):
            all_profiles.extend(page_results[p])

        all_profiles = all_profiles[:limit]

        return (
            all_profiles,
            len(all_profiles),
            computed_at,
            {
                "session_id": session_id,
                "pages_fetched": pages_needed - len(failed_pages),
                "failed_pages": sorted(failed_pages),
                "parallel": True,
                "workers": capped_workers,
            },
        )

    def _build_page_kwargs(self, params: dict[str, Any]) -> dict[str, Any]:
        """Extract export_profiles_page kwargs from engage params dict.

        Args:
            params: Engage API params dict.

        Returns:
            Keyword arguments for ``export_profiles_page()``.

        Example:
            ```python
            kwargs = ws._build_page_kwargs({"where": 'properties["x"] == 1'})
            # {"where": 'properties["x"] == 1'}
            ```
        """
        kwargs: dict[str, Any] = {}
        if "where" in params:
            kwargs["where"] = params["where"]
        if "output_properties" in params:
            val = params["output_properties"]
            kwargs["output_properties"] = (
                json.loads(val) if isinstance(val, str) else val
            )
        if "sort_key" in params:
            kwargs["sort_key"] = params["sort_key"]
        if "sort_order" in params:
            kwargs["sort_order"] = params["sort_order"]
        if "search" in params:
            kwargs["search"] = params["search"]
        if "filter_by_cohort" in params:
            kwargs["filter_by_cohort"] = params["filter_by_cohort"]
        if "data_group_id" in params:
            kwargs["group_id"] = params["data_group_id"]
        if "as_of_timestamp" in params:
            kwargs["as_of_timestamp"] = params["as_of_timestamp"]
        if "include_all_users" in params:
            kwargs["include_all_users"] = params["include_all_users"]
        if "distinct_id" in params:
            kwargs["distinct_id"] = params["distinct_id"]
        if "distinct_ids" in params:
            val = params["distinct_ids"]
            kwargs["distinct_ids"] = json.loads(val) if isinstance(val, str) else val
        return kwargs

    # =========================================================================
    # BUSINESS CONTEXT
    # =========================================================================
    # Markdown documentation that grounds AI assistants in the
    # organization's structure and goals. Two scopes:
    #   - "organization": shared across all projects
    #   - "project":      specific to the active project
    # Backed by the v1 Platform API: /v1/projects/{pid}/business-context
    # (whose response nests the owning organization's context) and
    # /v1/organizations/{org_id}/business-context. Server enforces a
    # 50,000-char limit (mirrored client-side as BUSINESS_CONTEXT_MAX_CHARS).

    @staticmethod
    def _validate_level(level: str) -> None:
        """Reject any ``level`` value other than the two documented literals.

        Python's ``Literal[...]`` type annotations are erased at runtime,
        so without this check a caller passing ``level="org"`` would
        silently take the project-scope branch. We validate explicitly
        so the error surfaces at the call site.

        Args:
            level: The ``level`` argument from a public business-context
                method.

        Raises:
            ParamValidationError: ``level`` is not ``"organization"`` or
                ``"project"`` (``WS2_INVALID_LEVEL``).
        """
        if level not in ("organization", "project"):
            raise ParamValidationError(
                f"level must be 'organization' or 'project', got {level!r}",
                code="WS2_INVALID_LEVEL",
            )

    def _resolve_organization_id(self, explicit: int | None = None) -> int:
        """Resolve the organization ID for org-scoped business context calls.

        Resolution order:

        1. ``explicit`` argument when not ``None`` (no I/O).
        2. ``MeResponse.projects[<active project id>].organization_id``
           via the cached ``/me`` response (24h ``MeCache``). This step
           may trigger a ``/me`` API call when both in-memory and disk
           caches miss.
        3. The single org in ``MeResponse.organizations`` when exactly
           one is accessible.
        4. Raise ``WorkspaceScopeError`` (``code="ORGANIZATION_AMBIGUOUS"``)
           listing the available org IDs.

        Args:
            explicit: Optional explicit organization ID. When provided,
                no /me lookup is performed and this value is returned
                as-is.

        Returns:
            Numeric organization ID for use in
            ``/organizations/{org_id}/business-context`` paths.

        Raises:
            ConfigError: ``/me`` cannot be fetched (e.g. credentials
                lack /me permission).
            WorkspaceScopeError: ``explicit`` was not provided AND the
                current project is not present in ``/me`` AND there is
                not exactly one accessible organization to fall back to.
        """
        if explicit is not None:
            return explicit
        me = self._me_svc.fetch()
        project_info = me.projects.get(self._session.project.id)
        if project_info is not None:
            return project_info.organization_id
        if len(me.organizations) == 1:
            sole = next(iter(me.organizations.values()))
            return sole.id
        raise WorkspaceScopeError(
            f"Cannot auto-resolve organization for project "
            f"{self._session.project.id!r}. Pass organization_id explicitly. "
            f"Available organizations: {sorted(me.organizations.keys())}",
            code="ORGANIZATION_AMBIGUOUS",
            details={
                "project_id": self._session.project.id,
                "available_organizations": sorted(me.organizations.keys()),
            },
        )

    def _cached_organization_id(self) -> int | None:
        """Return ``organization_id`` from cached ``/me``, never fetching.

        Used by ``get_business_context_chain()`` to enrich the response
        with ``organization_id`` *only when free* — preserving its
        single-network-round-trip guarantee. If the
        cache is cold (neither in-memory nor on-disk), returns ``None``
        rather than triggering a ``/me`` API call. Callers that need a
        guaranteed org ID should use ``get_business_context(level=
        "organization")`` instead.

        Returns:
            Cached organization ID for the active project, the sole
            accessible org if exactly one exists, or ``None`` when the
            cache is cold or the project is not in the cached ``/me``
            and there are multiple orgs.
        """
        if self._me_service is None:
            return None
        me = self._me_service.peek()
        if me is None:
            return None
        project_info = me.projects.get(self._session.project.id)
        if project_info is not None:
            return int(project_info.organization_id)
        if len(me.organizations) == 1:
            sole = next(iter(me.organizations.values()))
            return int(sole.id)
        return None

    @staticmethod
    def _require_str_field(raw: dict[str, Any], key: str, *, method: str) -> str:
        """Read a required string field from an App API response.

        Treats a missing key as a server-contract violation (raises
        ``MixpanelHeadlessError``) rather than silently substituting the
        empty string, which would mask renames or schema drift on the
        server side.

        Args:
            raw: The unwrapped ``results`` dict returned by ``app_request``.
            key: Field name expected in ``raw``.
            method: Caller method name, embedded in the error message.

        Returns:
            The string value at ``raw[key]``. Empty strings are valid
            (unset business context returns ``""``).

        Raises:
            MixpanelHeadlessError: ``key`` is absent from ``raw`` or its
                value is not a string.
        """
        if key not in raw:
            raise MixpanelHeadlessError(
                f"Unexpected response from {method}: missing required field {key!r}",
                details={"missing_field": key, "response": raw},
            )
        value = raw[key]
        if not isinstance(value, str):
            raise MixpanelHeadlessError(
                f"Unexpected response from {method}: field {key!r} "
                f"is {type(value).__name__}, expected str",
                details={"field": key, "response": raw},
            )
        return value

    @staticmethod
    def _require_dict_field(
        raw: dict[str, Any], key: str, *, method: str
    ) -> dict[str, Any]:
        """Read a required nested object from a Platform API response.

        Args:
            raw: The JSON object returned by the Platform API.
            key: Field name expected in ``raw``.
            method: Caller method name, embedded in the error message.

        Returns:
            The nested dict at ``raw[key]``.

        Raises:
            MixpanelHeadlessError: ``key`` is absent from ``raw`` or its
                value is not an object.
        """
        value = raw.get(key)
        if not isinstance(value, dict):
            raise MixpanelHeadlessError(
                f"Unexpected response from {method}: missing required "
                f"object field {key!r}",
                details={"field": key, "response": raw},
            )
        return value

    @staticmethod
    def _parse_updated_at(raw: dict[str, Any], *, method: str) -> datetime | None:
        """Read the optional ``updated_at`` timestamp from a response object.

        Args:
            raw: A Platform API business-context object.
            method: Caller method name, embedded in the error message.

        Returns:
            The parsed timestamp, or ``None`` when absent or null.

        Raises:
            MixpanelHeadlessError: The value is not an ISO-8601 string.
        """
        value = raw.get("updated_at")
        if value is None:
            return None
        message = (
            f"Unexpected response from {method}: field 'updated_at' "
            f"is not an ISO-8601 timestamp: {value!r}"
        )
        details = {"field": "updated_at", "response": raw}
        if not isinstance(value, str):
            raise MixpanelHeadlessError(message, details=details)
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise MixpanelHeadlessError(message, details=details) from exc

    def get_business_context(
        self,
        *,
        level: Literal["organization", "project"] = "project",
        organization_id: int | None = None,
    ) -> BusinessContext:
        """Read business context content at the given scope.

        Calls ``GET /v1/projects/{pid}/business-context`` (when
        ``level="project"``) or
        ``GET /v1/organizations/{org_id}/business-context``
        (when ``level="organization"``) on the Platform API. Returns a
        populated ``BusinessContext`` with ``content=""`` when no context
        is set.

        Args:
            level: ``"project"`` (default) reads the project-level
                context for the active session's project.
                ``"organization"`` reads the org-level context shared
                across all projects in the organization.
            organization_id: Optional explicit org ID, only honored
                when ``level="organization"``. When omitted, the org ID
                is auto-resolved from the cached ``/me`` response
                (which may trigger a ``/me`` API call when the cache
                is cold).

        Returns:
            ``BusinessContext`` whose ``content`` reflects the server's
            current state and ``updated_at`` its last-saved time.
            ``organization_id`` is populated for org-level returns;
            ``project_id`` for project-level.

        Raises:
            ValueError: ``level`` is not ``"organization"`` or ``"project"``.
            ConfigError: Credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: API error (400, 403, 404).
            ServerError: Server-side errors (5xx).
            WorkspaceScopeError: ``level="organization"`` and the org
                ID could not be auto-resolved.
            MixpanelHeadlessError: API response is missing the ``content``
                field or carries a malformed ``updated_at``.

        Example:
            ```python
            ws = Workspace()
            project_ctx = ws.get_business_context(level="project")
            org_ctx = ws.get_business_context(
                level="organization", organization_id=100,
            )
            print(project_ctx.content)
            ```
        """
        self._validate_level(level)
        client = self._require_api_client()
        if level == "organization":
            org_id = self._resolve_organization_id(organization_id)
            raw = client.get_business_context(organization_id=org_id)
            return BusinessContext(
                level="organization",
                content=self._require_str_field(
                    raw,
                    "content",
                    method="get_business_context",
                ),
                updated_at=self._parse_updated_at(raw, method="get_business_context"),
                organization_id=org_id,
            )
        raw = client.get_business_context()
        return BusinessContext(
            level="project",
            content=self._require_str_field(
                raw,
                "content",
                method="get_business_context",
            ),
            updated_at=self._parse_updated_at(raw, method="get_business_context"),
            project_id=self._session.project.id,
        )

    def set_business_context(
        self,
        content: str,
        *,
        level: Literal["organization", "project"] = "project",
        organization_id: int | None = None,
    ) -> BusinessContext:
        """Replace business context content at the given scope.

        Validates ``len(content) <= BUSINESS_CONTEXT_MAX_CHARS`` (50,000)
        client-side BEFORE the HTTP call so callers fail fast and avoid
        a wasted round-trip to the server (which enforces the same limit
        and returns 422 above it). Then calls
        ``PUT /v1/projects/{pid}/business-context`` (project) or
        ``PUT /v1/organizations/{org_id}/business-context`` (org).

        The PUT is full-replace. Use ``clear_business_context`` to remove
        the context entirely.

        Args:
            content: New markdown content.
            level: ``"project"`` (default) or ``"organization"``.
            organization_id: Optional explicit org ID, only honored
                when ``level="organization"``. Auto-resolved from
                ``/me`` when omitted.

        Returns:
            ``BusinessContext`` echoing the server's saved content.

        Raises:
            ValueError: ``level`` is not ``"organization"`` or ``"project"``.
            BusinessContextValidationError: ``len(content) > 50_000``
                (client-side check, no HTTP call made).
            ConfigError: Credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Caller lacks permission (403) or other API error
                (400, 422).
            ServerError: Server-side errors (5xx).
            WorkspaceScopeError: ``level="organization"`` and the org
                ID could not be auto-resolved.
            MixpanelHeadlessError: API response is missing the ``content``
                field or carries a malformed ``updated_at``.

        Example:
            ```python
            ws = Workspace()
            ws.set_business_context("# Acme Corp\\n...", level="project")
            ws.set_business_context(
                "# Org-wide context", level="organization",
            )
            ```
        """
        self._validate_level(level)
        if len(content) > BUSINESS_CONTEXT_MAX_CHARS:
            raise BusinessContextValidationError(
                f"content exceeds maximum length of "
                f"{BUSINESS_CONTEXT_MAX_CHARS} characters (got {len(content)})",
                details={
                    "length": len(content),
                    "max": BUSINESS_CONTEXT_MAX_CHARS,
                },
            )
        client = self._require_api_client()
        if level == "organization":
            org_id = self._resolve_organization_id(organization_id)
            raw = client.set_business_context(content, organization_id=org_id)
            return BusinessContext(
                level="organization",
                content=self._require_str_field(
                    raw,
                    "content",
                    method="set_business_context",
                ),
                updated_at=self._parse_updated_at(raw, method="set_business_context"),
                organization_id=org_id,
            )
        raw = client.set_business_context(content)
        return BusinessContext(
            level="project",
            content=self._require_str_field(
                raw,
                "content",
                method="set_business_context",
            ),
            updated_at=self._parse_updated_at(raw, method="set_business_context"),
            project_id=self._session.project.id,
        )

    def clear_business_context(
        self,
        *,
        level: Literal["organization", "project"] = "project",
        organization_id: int | None = None,
    ) -> BusinessContext:
        """Clear business context at the given scope.

        Calls ``DELETE /v1/projects/{pid}/business-context`` (project) or
        ``DELETE /v1/organizations/{org_id}/business-context`` (org). The
        server succeeds whether or not a context was set.

        Args:
            level: ``"project"`` (default) or ``"organization"``.
            organization_id: Optional explicit org ID for
                ``level="organization"``.

        Returns:
            An empty ``BusinessContext`` for the scope (``content=""``,
            ``updated_at=None``).

        Raises:
            ValueError: ``level`` is not ``"organization"`` or ``"project"``.
            ConfigError: Credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Caller lacks permission (403) or other API error
                (400, 404).
            ServerError: Server-side errors (5xx).
            WorkspaceScopeError: ``level="organization"`` and the org
                ID could not be auto-resolved.

        Example:
            ```python
            ws = Workspace()
            ws.clear_business_context(level="project")
            ```
        """
        self._validate_level(level)
        client = self._require_api_client()
        if level == "organization":
            org_id = self._resolve_organization_id(organization_id)
            client.delete_business_context(organization_id=org_id)
            return BusinessContext(
                level="organization", content="", organization_id=org_id
            )
        client.delete_business_context()
        return BusinessContext(
            level="project", content="", project_id=self._session.project.id
        )

    def get_business_context_chain(self) -> BusinessContextChain:
        """Read both organization and project business context together.

        Issues exactly one Platform API request,
        ``GET /v1/projects/{pid}/business-context``, whose response nests
        the owning organization's context. ``organization.organization_id``
        is populated on a best-effort basis from the cached ``/me`` response
        (in-memory or disk); when the cache is cold it is left as ``None``
        rather than triggering an extra ``/me`` round-trip. Callers that
        need a guaranteed org ID should use ``get_business_context(level=
        "organization")``, which performs full resolution.

        Returns:
            ``BusinessContextChain`` with populated ``organization`` and
            ``project`` fields. Either ``content`` may be empty when no
            context is set at that scope.
            ``organization.organization_id`` may be ``None`` when the
            ``/me`` cache is cold (see method description).

        Raises:
            ConfigError: Credentials are not available.
            AuthenticationError: Invalid credentials (401).
            QueryError: Caller lacks project access (403, 404) or
                other API error (400).
            ServerError: Server-side errors (5xx).
            MixpanelHeadlessError: API response is missing ``content``,
                ``organization_business_context``, or the nested
                ``content``, or carries a malformed ``updated_at``.

        Example:
            ```python
            ws = Workspace()
            chain = ws.get_business_context_chain()
            print("ORG:", chain.organization.content)
            print("PROJECT:", chain.project.content)
            ```
        """
        client = self._require_api_client()
        method = "get_business_context_chain"
        raw = client.get_business_context()
        project_content = self._require_str_field(raw, "content", method=method)
        org_raw = self._require_dict_field(
            raw, "organization_business_context", method=method
        )
        org_content = self._require_str_field(org_raw, "content", method=method)
        org_id = self._cached_organization_id()
        return BusinessContextChain(
            organization=BusinessContext(
                level="organization",
                content=org_content,
                updated_at=self._parse_updated_at(org_raw, method=method),
                organization_id=org_id,
            ),
            project=BusinessContext(
                level="project",
                content=project_content,
                updated_at=self._parse_updated_at(raw, method=method),
                project_id=self._session.project.id,
            ),
        )

    # =========================================================================
    # Session Replay (044-session-replay)
    # =========================================================================

    def list_replays(
        self,
        *,
        distinct_id: str | None = None,
        replay_ids: list[str] | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int = 100,
    ) -> list[ReplaySummary]:
        """List replays for a user, or hydrate summaries for explicit IDs.

        Issues one Insights query against ``$mp_session_record`` grouped on
        ``$mp_replay_id`` and ``$mp_replay_retention_period`` (and ``$time``
        for the start-time column), then collapses the result rows into
        :class:`ReplaySummary` objects.

        Exactly one of ``distinct_id`` or ``replay_ids`` MUST be provided.
        When ``distinct_id`` is set, ``from_date`` and ``to_date`` are
        required. When ``replay_ids`` is given, the date window is
        inferred from the events themselves and the kwargs are optional.

        Args:
            distinct_id: Mixpanel user identifier. Mutually exclusive with
                ``replay_ids``.
            replay_ids: Explicit list of replay IDs to hydrate. Mutually
                exclusive with ``distinct_id``.
            from_date: ISO date string (YYYY-MM-DD). Required with
                ``distinct_id``.
            to_date: ISO date string (YYYY-MM-DD). Required with
                ``distinct_id``.
            limit: Maximum summaries to return. Default 100.

        Returns:
            List of :class:`ReplaySummary`, possibly empty.

        Raises:
            ParamValidationError: Neither or both of ``distinct_id`` and
                ``replay_ids`` were provided
                (``WR4_REPLAY_SELECTOR_REQUIRED``); or ``distinct_id`` was
                set without a date window (``WR5_DATE_RANGE_REQUIRED``).
            QueryError: Underlying Insights API failure.

        Example:
            ```python
            ws = mp.Workspace()
            for s in ws.list_replays(
                distinct_id="u-42",
                from_date="2026-05-20",
                to_date="2026-05-27",
            ):
                print(s.replay_id, s.retention_days)
            ```
        """
        if distinct_id is None and not replay_ids:
            raise ParamValidationError(
                "list_replays requires exactly one of distinct_id or replay_ids.",
                code="WR4_REPLAY_SELECTOR_REQUIRED",
            )
        if distinct_id is not None and replay_ids:
            raise ParamValidationError(
                "list_replays requires exactly one of distinct_id or "
                "replay_ids; both were given.",
                code="WR4_REPLAY_SELECTOR_REQUIRED",
            )
        if distinct_id is not None and (from_date is None or to_date is None):
            raise ParamValidationError(
                "list_replays(distinct_id=...) requires from_date and to_date.",
                code="WR5_DATE_RANGE_REQUIRED",
            )

        return self._replays_service.discover(
            distinct_id=distinct_id,
            replay_ids=replay_ids,
            from_date=from_date,
            to_date=to_date,
            limit=limit,
        )

    def events_for_replay(
        self,
        replay_id: str,
        *,
        event_properties: list[str] | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[ReplayEvent]:
        """Mixpanel events that occurred during a single replay's time window.

        Args:
            replay_id: The replay to fetch events for.
            event_properties: Up to 5 additional event properties to include
                as group keys.
            from_date: ISO date (YYYY-MM-DD) lower bound for the events scan.
                When omitted, a 90-day lookback is used (covers the maximum
                retention window). Pass an explicit window — e.g. the replay's
                own day — to scope the scan tightly.
            to_date: ISO date (YYYY-MM-DD) upper bound; paired with
                ``from_date``.

        Returns:
            Ordered list of :class:`ReplayEvent`. Empty when the replay
            window contains no Mixpanel events.

        Raises:
            ValueError: ``len(event_properties) > 5`` (Insights group-by cap).
            QueryError: Underlying Insights API failure.
        """
        _check_event_properties_count(event_properties)
        bundle = self._replays_service.events_for(
            [replay_id],
            event_properties=event_properties,
            from_date=from_date,
            to_date=to_date,
        )
        return bundle.get(replay_id, [])

    def events_for_replays(
        self,
        replay_ids: list[str],
        *,
        event_properties: list[str] | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict[str, list[ReplayEvent]]:
        """Batched version of :meth:`events_for_replay`. Single round-trip.

        Args:
            replay_ids: Replays to fetch events for.
            event_properties: Up to 5 additional event properties to include
                as group keys.
            from_date: ISO date (YYYY-MM-DD) lower bound for the events scan.
                When omitted, a 90-day lookback is used (covers the maximum
                retention window) so events for older-but-retained replays are
                not silently missed.
            to_date: ISO date (YYYY-MM-DD) upper bound; paired with
                ``from_date``.

        Returns:
            Dict mapping ``replay_id`` → ordered :class:`ReplayEvent` list.
            Replays with no events are omitted from the dict.

        Raises:
            ValueError: ``len(event_properties) > 5``.
            QueryError: Underlying Insights API failure.
        """
        _check_event_properties_count(event_properties)
        return self._replays_service.events_for(
            replay_ids,
            event_properties=event_properties,
            from_date=from_date,
            to_date=to_date,
        )

    def sign_replay(
        self,
        replay_id: str,
        *,
        env: Literal["prod", "dev"] = "prod",
    ) -> SignedReplay:
        """Sign a single replay ID; sugar over :meth:`sign_replays`.

        Args:
            replay_id: Replay to sign.
            env: ``"prod"`` (default) or ``"dev"``.

        Returns:
            One :class:`SignedReplay`. ``query_string`` is a 5-minute bearer
            credential — treat it like a session token.

        Raises:
            SessionReplayAccessError: Project has sensitive-data flag set.
            APIError: Other 4xx / 5xx on the sign endpoint.
        """
        return self._replays_service.sign([replay_id], env=env)[0]

    def sign_replays(
        self,
        replay_ids: list[str],
        *,
        env: Literal["prod", "dev"] = "prod",
    ) -> list[SignedReplay]:
        """Sign multiple replays via the bulk endpoint.

        Args:
            replay_ids: Replays to sign.
            env: ``"prod"`` (default) or ``"dev"``.

        Returns:
            List of :class:`SignedReplay` in input order.

        Raises:
            SessionReplayAccessError: Project has sensitive-data flag set.
            APIError: Other 4xx / 5xx.
        """
        return self._replays_service.sign(replay_ids, env=env)

    def fetch_replay(
        self,
        replay_id: str,
        *,
        distinct_id: str | None = None,
        env: Literal["prod", "dev"] = "prod",
        retention_days: int | None = None,
        max_files: int = 500,
        include_mixpanel_events: bool = False,
        event_properties: list[str] | None = None,
        cdn_concurrency: int = 50,
    ) -> Replay:
        """Sign, fetch, and assemble a single :class:`Replay`.

        Runs the vendored rrweb analyzer to populate ``Replay.actions``.
        The raw ``rrweb_events`` list is also populated and exposed for
        downstream tools (e.g. the rrweb JS player).

        This is a synchronous method that drives the async CDN walk via
        ``asyncio.run``. It therefore cannot be called from inside a running
        event loop (Jupyter, a FastAPI handler, etc.) — that raises
        ``RuntimeError: asyncio.run() cannot be called from a running event
        loop``. From async code, drive
        :meth:`ReplaysService.walk_cdn_async` directly instead.

        Args:
            replay_id: The replay to fetch.
            distinct_id: Optional user id to stamp on the returned
                :class:`Replay`. Threaded through by callers that know it
                (e.g. :meth:`replays_for_user`); ``None`` leaves it unset.
            env: ``"prod"`` (default) or ``"dev"``.
            retention_days: 1, 7, 30, or 90. Auto-discovered when ``None``
                via a single ``list_replays`` round-trip.
            max_files: Hard upper bound on CDN file walk (default 500).
            include_mixpanel_events: When True, follow with a
                :meth:`events_for_replay` call and populate
                :attr:`Replay.mixpanel_events`.
            event_properties: Up to 5 extra properties for the Mixpanel
                join query (only used when ``include_mixpanel_events`` is
                True).
            cdn_concurrency: Parallel batch size for CDN fetches.

        Returns:
            A :class:`Replay` with ``rrweb_events`` populated.

        Raises:
            ReplayNotFoundError: First CDN file returned 404, or no event
                carries a usable timestamp.
            SessionReplayAccessError: Sensitive-data flag set.
            SignedURLExpiredError: Signed URL expired during fetch (rare;
                fetch signs and fetches immediately).
            ValueError: ``len(event_properties) > 5``.
        """
        _check_event_properties_count(event_properties)
        resolved_retention = self._resolve_retention(replay_id, retention_days)
        signed = self._replays_service.sign([replay_id], env=env)[0]
        rrweb_events = self._replays_service.fetch_files(
            signed,
            retention_days=resolved_retention,
            max_files=max_files,
            concurrency=cdn_concurrency,
        )
        if not rrweb_events:
            raise replay_not_found_error(
                replay_id,
                retention_days=resolved_retention,
                cdn_url_prefix=signed.url,
            )

        # Derive the window from min/max rather than first/last: walk_cdn_async
        # yields in (file-number, in-file timestamp) order with no global merge,
        # so indexing [0]/[-1] would drift if CDN files ever overlap in time.
        # Unusable timestamps (a string, None, NaN, ...) read as 0 and are
        # left out, so a damaged event cannot raise here.
        from mixpanel_headless._internal.replays.rrweb_analyzer import (
            _event_timestamp,
        )

        event_timestamps = [
            t for t in (_event_timestamp(ev) for ev in rrweb_events) if t > 0
        ]
        if not event_timestamps:
            raise replay_not_found_error(
                replay_id,
                retention_days=resolved_retention,
                cdn_url_prefix=signed.url,
            )
        start_time = min(event_timestamps)
        end_time = max(event_timestamps)

        mixpanel_events: list[ReplayEvent] = []
        if include_mixpanel_events:
            # Scope the events scan to the replay's own day(s): tight, and
            # correct even for replays older than the default 90-day lookback.
            win_from = datetime.fromtimestamp(start_time / 1000, timezone.utc).strftime(
                "%Y-%m-%d"
            )
            win_to = datetime.fromtimestamp(end_time / 1000, timezone.utc).strftime(
                "%Y-%m-%d"
            )
            mixpanel_events = self.events_for_replay(
                replay_id,
                event_properties=event_properties,
                from_date=win_from,
                to_date=win_to,
            )

        # Run the rrweb analyzer to populate actions.
        from mixpanel_headless._internal.replays.rrweb_analyzer import RrwebAnalyzer

        analyzer_result = RrwebAnalyzer().analyze(rrweb_events)
        return Replay(
            replay_id=replay_id,
            distinct_id=distinct_id,
            project_id=int(self._session.project.id),
            start_time=start_time,
            end_time=end_time,
            retention_days=resolved_retention,
            rrweb_events=rrweb_events,
            actions=list(analyzer_result.actions),
            mixpanel_events=mixpanel_events,
        )

    def stream_replay(
        self,
        replay_id: str,
        *,
        env: Literal["prod", "dev"] = "prod",
        retention_days: int | None = None,
        max_files: int = 500,
        re_sign_on_expiry: bool = True,
        cdn_concurrency: int = 50,
    ) -> Iterator[dict[str, Any]]:
        """Yield raw rrweb events one at a time, batched-parallel under the hood.

        Drives :meth:`ReplaysService.walk_cdn_async` via a private event
        loop so callers consume from a normal sync iterator. The underlying
        AsyncClient closes when the generator is exhausted or closed.

        Like :meth:`fetch_replay`, this manages its own event loop and so
        cannot be called from inside a running one (Jupyter, async handlers);
        consume :meth:`ReplaysService.walk_cdn_async` directly in that case.

        Args:
            replay_id: The replay to stream.
            env: ``"prod"`` (default) or ``"dev"``.
            retention_days: 1, 7, 30, or 90. Auto-discovered when ``None``.
            max_files: Hard upper bound on CDN file walk.
            re_sign_on_expiry: When True (default), catches mid-walk 403s
                indicating signature expiration and re-signs once
                transparently. When False, propagates
                :class:`SignedURLExpiredError`.
            cdn_concurrency: Parallel batch size.

        Yields:
            Raw rrweb event dicts in timestamp order.

        Raises:
            ReplayNotFoundError: First CDN file returned 404.
            SignedURLExpiredError: Re-sign retry exhausted or disabled.
            SessionReplayAccessError: Sensitive-data flag set.
        """
        resolved_retention = self._resolve_retention(replay_id, retention_days)
        signed = self._replays_service.sign([replay_id], env=env)[0]

        loop = asyncio.new_event_loop()
        gen = self._replays_service.walk_cdn_async(
            signed,
            retention_days=resolved_retention,
            max_files=max_files,
            concurrency=cdn_concurrency,
            re_sign_on_expiry=re_sign_on_expiry,
        )
        try:
            while True:
                try:
                    event = loop.run_until_complete(gen.__anext__())
                except StopAsyncIteration:
                    return
                yield event
        finally:
            with contextlib.suppress(RuntimeError, StopAsyncIteration):
                loop.run_until_complete(gen.aclose())
            loop.close()

    def fetch_replays(
        self,
        replay_ids: list[str],
        *,
        env: Literal["prod", "dev"] = "prod",
        max_files: int = 500,
        include_mixpanel_events: bool = False,
        event_properties: list[str] | None = None,
        concurrency: int = 4,
        cdn_concurrency: int = 50,
        retention_by_id: dict[str, int] | None = None,
        distinct_id_by_id: dict[str, str] | None = None,
    ) -> ReplayBundle:
        """Fetch N replays in parallel; return a :class:`ReplayBundle`.

        Materializes each replay via :meth:`fetch_replay` (signed CDN walk
        + analyzer) and bundles them. Outer ``concurrency`` parallelizes
        across replays; inner ``cdn_concurrency`` parallelizes the
        per-replay CDN file walk. Threads are used at the outer level so
        each replay's async event loop runs in isolation.

        To keep Insights round-trips bounded (matching the reference MCP
        server, which batches), this method:

        - passes a caller-supplied ``retention_by_id`` to each
          :meth:`fetch_replay` so it skips the per-replay retention-discovery
          query when the caller already knows the value (e.g.
          :meth:`replays_for_user`, which gets it from ``list_replays``); and
        - when ``include_mixpanel_events`` is set, joins Mixpanel events in a
          single :meth:`events_for_replays` call across every fetched replay
          rather than one query per replay.

        Per-replay failures are isolated: a replay that 404s, stalls, or fails
        to parse is logged and skipped; only an all-fail batch raises (the
        first underlying error, preserving its type).

        Like :meth:`fetch_replay`, each worker drives ``asyncio.run`` in its
        own thread, so this is not safe to call from inside a running event
        loop.

        Args:
            replay_ids: Replays to fetch.
            env: ``"prod"`` (default) or ``"dev"``.
            max_files: Per-replay CDN bound.
            include_mixpanel_events: Join Mixpanel events (one batched query
                across all replays).
            event_properties: Up to 5 properties for the join.
            concurrency: Replay-level parallelism (thread count). Note the
                connection floor multiplies: up to ``concurrency``
                ✕ ``cdn_concurrency`` open CDN connections (default 4 ✕ 50 =
                200) plus one event loop per worker thread. Raise both knobs
                with that product in mind.
            cdn_concurrency: Per-replay CDN parallelism.
            retention_by_id: Optional ``{replay_id: retention_days}`` map that
                lets each fetch skip its retention-discovery round-trip.
            distinct_id_by_id: Optional ``{replay_id: distinct_id}`` map so each
                fetched :class:`Replay` is stamped with its user (e.g.
                :meth:`replays_for_user` passes this from ``list_replays``).

        Returns:
            A :class:`ReplayBundle` with ``replays`` populated in input order
            (failed replays omitted).

        Raises:
            MixpanelHeadlessError: Only when every requested replay failed;
                the first underlying error propagates with its type.
        """
        _check_event_properties_count(event_properties)
        retention_map = retention_by_id or {}
        distinct_map = distinct_id_by_id or {}
        # Use a thread pool so each fetch_replay invocation owns its own async
        # event loop without clashing. Events are joined once after assembly
        # (below), not per replay — so each fetch runs with
        # include_mixpanel_events=False here regardless of the caller's flag.
        results: dict[int, Replay] = {}
        failures: list[tuple[str, Exception]] = []
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            futures = {
                pool.submit(
                    self.fetch_replay,
                    rid,
                    distinct_id=distinct_map.get(rid),
                    env=env,
                    retention_days=retention_map.get(rid),
                    max_files=max_files,
                    include_mixpanel_events=False,
                    cdn_concurrency=cdn_concurrency,
                ): (i, rid)
                for i, rid in enumerate(replay_ids)
            }
            for future in as_completed(futures):
                idx, rid = futures[future]
                try:
                    results[idx] = future.result()
                except Exception as exc:  # noqa: BLE001 — per-replay isolation
                    # One replay's CDN stall, 404, or parse error must not sink
                    # the whole bundle (mirrors the MCP server's
                    # asyncio.gather(return_exceptions=True) + skip). Log it and
                    # keep the successful replays; only an all-fail batch raises.
                    logger.warning(
                        "fetch_replays: skipping replay %s — %s: %s",
                        rid,
                        type(exc).__name__,
                        exc,
                    )
                    failures.append((rid, exc))
        if not results and failures:
            # Every replay failed — surface the first underlying error rather
            # than a generic wrapper, preserving its type (ReplayNotFoundError,
            # SignedURLExpiredError, ...) for callers that branch on it.
            raise failures[0][1]
        ordered = [results[i] for i in sorted(results)]

        # Join Mixpanel events in ONE query across all replays (the per-replay
        # alternative fans out N queries and exhausts the Insights rate limit).
        # The combined window spans the earliest start to the latest end.
        if include_mixpanel_events and ordered:
            win_from = datetime.fromtimestamp(
                min(r.start_time for r in ordered) / 1000, timezone.utc
            ).strftime("%Y-%m-%d")
            win_to = datetime.fromtimestamp(
                max(r.end_time for r in ordered) / 1000, timezone.utc
            ).strftime("%Y-%m-%d")
            events_by_replay = self.events_for_replays(
                [r.replay_id for r in ordered],
                event_properties=event_properties,
                from_date=win_from,
                to_date=win_to,
            )
            ordered = [
                replace(r, mixpanel_events=events_by_replay[r.replay_id])
                if r.replay_id in events_by_replay
                else r
                for r in ordered
            ]
        return ReplayBundle(
            replays=ordered,
            computed_at=datetime.now(timezone.utc).isoformat(),
            project_id=int(self._session.project.id),
        )

    def replays_for_user(
        self,
        distinct_id: str,
        *,
        from_date: str,
        to_date: str,
        limit: int = 20,
        include_mixpanel_events: bool = True,
        event_properties: list[str] | None = None,
    ) -> ReplayBundle:
        """Discovery + fetch in one call.

        Composes :meth:`list_replays` and :meth:`fetch_replays`. Defaults
        ``include_mixpanel_events`` to True since this is the "show me
        what this user did" convenience method — having the Mixpanel
        event stream alongside the actions is usually what callers want.

        Each replay materializes its full byte stream, so the default
        ``limit`` is a conservative 20 (matching the reference MCP server's
        ``MCP_MAX_REPLAYS_TO_PROCESS``). An active user can have hundreds of
        replays in a week; fetching them all is byte-heavy and slow. Raise
        ``limit`` deliberately when you need more, or use
        :meth:`list_replays` + :meth:`stream_replay` for large sweeps.

        Args:
            distinct_id: Mixpanel user identifier.
            from_date: ISO date (YYYY-MM-DD).
            to_date: ISO date (YYYY-MM-DD).
            limit: Maximum replays to fetch. Default 20 (byte-heavy per replay).
            include_mixpanel_events: Default True for this convenience method.
            event_properties: Up to 5 properties for Mixpanel join.

        Returns:
            A :class:`ReplayBundle`; empty when no replays exist in the
            window.

        Raises:
            ValueError: ``len(event_properties) > 5`` or invalid dates.
        """
        _check_event_properties_count(event_properties)
        summaries = self.list_replays(
            distinct_id=distinct_id,
            from_date=from_date,
            to_date=to_date,
            limit=limit,
        )
        if not summaries:
            return ReplayBundle(
                replays=[],
                computed_at=datetime.now(timezone.utc).isoformat(),
                project_id=int(self._session.project.id),
            )
        return self.fetch_replays(
            [s.replay_id for s in summaries],
            include_mixpanel_events=include_mixpanel_events,
            event_properties=event_properties,
            # We already discovered each replay's retention in the list_replays
            # call above — pass it through so fetch_replay skips re-discovering
            # it per replay (one fewer Insights query each).
            retention_by_id={s.replay_id: s.retention_days for s in summaries},
            # Every replay was discovered for this user — stamp it so
            # sessions_df / Replay.distinct_id identify who the session belongs to.
            distinct_id_by_id={s.replay_id: distinct_id for s in summaries},
        )

    def analyze_replay(self, replay_id: str) -> str:
        """Sign + fetch + analyze a replay, returning only the markdown timeline.

        Sugar for ``self.fetch_replay(replay_id).summary_markdown`` for callers
        (and the ``mp replays analyze`` CLI) that want the rendered timeline and
        not the full :class:`Replay`. The analyzer always runs as part of
        :meth:`fetch_replay`; this just discards everything but the markdown.

        Inherits :meth:`fetch_replay`'s event-loop constraint — not callable
        from inside a running event loop.

        Args:
            replay_id: The replay to analyze.

        Returns:
            The markdown timeline string (the replay's
            :attr:`Replay.summary_markdown`).

        Raises:
            ReplayNotFoundError: First CDN file returned 404.
            SessionReplayAccessError: Sensitive-data flag set.
        """
        return self.fetch_replay(replay_id).summary_markdown

    def _resolve_retention(self, replay_id: str, retention_days: int | None) -> int:
        """Resolve a replay's retention window, discovering it when None.

        Args:
            replay_id: The replay to look up.
            retention_days: Caller-provided value; pass-through when set.

        Returns:
            One of 1, 7, 30, or 90. Defaults to 30 when discovery returns
            no summary (with the warning already emitted by
            :meth:`ReplaysService.discover`).
        """
        if retention_days is not None:
            return retention_days
        summaries = self.list_replays(replay_ids=[replay_id])
        if summaries:
            return summaries[0].retention_days
        return 30

    # =========================================================================
    # REPORT LINKS (045-report-links, AIE-561/562)
    # =========================================================================

    def _report_link_workspace_id(self, explicit: int | None) -> int | None:
        """Pick the workspace id for a created report-link URL.

        Precedence is the explicit argument, then the pinned session workspace,
        then :meth:`resolve_workspace_id`. A :class:`WorkspaceScopeError` from
        resolution is not an error here: the ``/view/{wid}`` segment is
        frontend routing only, so the URL falls back to project-only.

        Args:
            explicit: Caller-supplied workspace id, or ``None``.

        Returns:
            The workspace id to embed, or ``None`` for a project-only URL.
        """
        if explicit is not None:
            return explicit
        pinned = self._session.workspace
        if pinned is not None:
            return int(pinned.id)
        try:
            return self.resolve_workspace_id()
        except WorkspaceScopeError:
            logger.debug(
                "report link: no workspace resolved for project %s; "
                "emitting project-only URL",
                self._session.project.id,
            )
            return None

    @staticmethod
    def _report_link_inputs(
        params: dict[str, Any]
        | QueryResult
        | FunnelQueryResult
        | RetentionQueryResult
        | FlowQueryResult,
        report_type: ReportLinkType | None,
    ) -> tuple[dict[str, Any], ReportLinkType]:
        """Split a ``create_report_link`` input into raw params and a type.

        Args:
            params: A raw params dict or a typed query result.
            report_type: Caller-supplied type, or ``None`` to infer.

        Returns:
            ``(raw_params, report_type)``. A dict with no type is ``insights``.

        Raises:
            ParamValidationError: ``RL4_REPORT_TYPE_CONFLICT`` when an explicit
                type contradicts the type inferred from a typed result.
        """
        if isinstance(params, dict):
            return params, report_type if report_type is not None else "insights"

        inferred: ReportLinkType
        if isinstance(params, QueryResult):
            inferred = "insights"
        elif isinstance(params, FunnelQueryResult):
            inferred = "funnels"
        elif isinstance(params, RetentionQueryResult):
            inferred = "retention"
        else:
            inferred = "flows"

        if report_type is not None and report_type != inferred:
            raise ParamValidationError(
                f"report_type={report_type!r} contradicts the "
                f"{type(params).__name__} result, which is {inferred!r}. "
                f"Omit report_type or pass a plain params dict.",
                code="RL4_REPORT_TYPE_CONFLICT",
                details={
                    "given": report_type,
                    "inferred": inferred,
                    "result_class": type(params).__name__,
                },
            )
        return dict(params.params), inferred

    def create_report_link(
        self,
        params: dict[str, Any]
        | QueryResult
        | FunnelQueryResult
        | RetentionQueryResult
        | FlowQueryResult,
        *,
        report_type: ReportLinkType | None = None,
        name: str = "",
        description: str = "",
        workspace_id: int | None = None,
        bookmark_id: int | None = None,
        validate: bool = True,
    ) -> ReportLink:
        """Turn query params (or a typed result) into a shareable report link.

        Stores an **unsaved report** on the Mixpanel server under a
        client-minted 12-character slug and returns the web URL that opens it
        in the report editor. One App API POST, plus workspace auto-resolution
        (which can call the App API) when no workspace is pinned or passed.
        The record is created, never overwritten.

        Args:
            params: Raw bookmark params, or a typed result from :meth:`query`,
                :meth:`query_funnel`, :meth:`query_retention`, or
                :meth:`query_flow`. A typed result supplies both the params
                and the report type.
            report_type: ``insights``, ``funnels``, ``retention``, or
                ``flows``. Defaults to ``insights`` for a dict; inferred from
                a typed result. An explicit value that contradicts the
                inferred one is rejected.
            name: Optional name stored with the record.
            description: Optional description stored with the record.
            workspace_id: Workspace for the ``/view/{wid}`` URL segment.
                Defaults to the pinned session workspace, then
                :meth:`resolve_workspace_id`; if nothing resolves the URL is
                project-only.
            bookmark_id: Optional saved-report reference to store.
            validate: Run the client-side bookmark schema check before the
                POST (default). ``False`` sends the params as given.

        Returns:
            A :class:`ReportLink` whose ``url`` opens the query in the browser.

        Raises:
            ParamValidationError: ``RL4_REPORT_TYPE_CONFLICT`` on a
                contradicting ``report_type``; ``RL1``/``RL3`` from the URL
                builder; ``RL6_INVALID_ID`` for a zero or negative
                ``workspace_id``. All of these fire before the POST, so no
                record is created for bad input.
            BookmarkValidationError: Params failed schema validation
                (raised before any network call).
            AuthenticationError: Invalid credentials (401).
            QueryError: The server rejected the record (400/422).
            RateLimitError: Rate limit exceeded (429).
            ServerError: Server-side errors (5xx).

        Example:
            ```python
            ws = Workspace()
            result = ws.query(mp.Metric("Login", math="total"), last=7)
            link = ws.create_report_link(result, name="Logins, last 7 days")
            print(link.url)
            # https://mixpanel.com/project/3/view/75/app/insights#EBrV5bW2u9Mw

            # From raw params, without running the query first
            link = ws.create_report_link(ws.build_params("Login", last=7))
            ```
        """
        raw_params, resolved_type = self._report_link_inputs(params, report_type)

        if validate:
            schema_errors = self._validate_bookmark_params_schema(
                raw_params, resolved_type
            )
            if any(e.severity == "error" for e in schema_errors):
                raise BookmarkValidationError(schema_errors)
            for w in (e for e in schema_errors if e.severity == "warning"):
                logger.warning(
                    "create_report_link validation warning: %s [%s]",
                    w.message,
                    w.code,
                )

        slug = generate_slug()
        wid = self._report_link_workspace_id(workspace_id)
        project_id = int(self._session.project.id)
        # Build the URL before the POST so every local input guard (RL1, RL3,
        # RL6) fires before a record exists on the server.
        url = build_slug_url(
            region=self._session.region,
            project_id=project_id,
            slug=slug,
            report_type=resolved_type,
            workspace_id=wid,
        )

        body: dict[str, Any] = {
            "slug": slug,
            "type": resolved_type,
            "params": raw_params,
        }
        if name:
            body["name"] = name
        if description:
            body["description"] = description
        if bookmark_id is not None:
            body["bookmark_id"] = bookmark_id

        client = self._require_api_client()
        response = client.create_bookmark_url(body)
        created = response.get("created_at")

        return ReportLink(
            url=url,
            slug=slug,
            report_type=resolved_type,
            project_id=project_id,
            workspace_id=wid,
            name=name,
            description=description,
            bookmark_id=bookmark_id,
            created_at=str(created) if created is not None else None,
        )

    @staticmethod
    def _report_link_details(parsed: ParsedReportLink) -> dict[str, Any]:
        """Collect the parsed link fields that are set, for error ``details``.

        Args:
            parsed: The parsed link.

        Returns:
            Dict with ``kind`` plus every non-``None`` id field.
        """
        details: dict[str, Any] = {"kind": parsed.kind}
        for name in (
            "region",
            "project_id",
            "workspace_id",
            "slug",
            "bookmark_id",
            "dashboard_id",
            "short_code",
        ):
            value = getattr(parsed, name)
            if value is not None:
                details[name] = value
        return details

    def _check_report_link_scope(self, parsed: ParsedReportLink) -> None:
        """Reject a link whose region, project, or workspace differs from the session.

        Runs before the record fetch. For a shortlink the region check runs
        before the redirect GET and the project and workspace checks run on
        the expanded target, after it. A bare slug carries none of the three
        values and so skips every check. The workspace check applies only
        when the session has a pinned workspace **and** the link names one:
        Query-host requests carry the pinned ``workspace_id``, so running a
        report under a different data view would silently change its results.
        When the session is unpinned there is nothing to contradict, and
        :meth:`query_report_link` runs the report under the workspace it
        records. The message states the mismatch; ``details["hint"]`` states
        the switch that fixes it.

        Args:
            parsed: The parsed link (or a :class:`ResolvedReport` projected
                onto one by :meth:`query_report_link`).

        Raises:
            ReportLinkScopeMismatchError: ``REPORT_LINK_REGION_MISMATCH``,
                ``REPORT_LINK_PROJECT_MISMATCH``, or
                ``REPORT_LINK_WORKSPACE_MISMATCH``.
        """
        session_region = self._session.region
        if parsed.region is not None and parsed.region != session_region:
            raise ReportLinkScopeMismatchError(
                f"Report link is on the {parsed.region} region but the active "
                f"account is on {session_region}.",
                code="REPORT_LINK_REGION_MISMATCH",
                details={
                    **self._report_link_details(parsed),
                    "link_region": parsed.region,
                    "session_region": session_region,
                    "hint": (
                        f"Switch to an account on the {parsed.region} region with "
                        f'ws.use(account="<name>") (CLI: mp --account <name> ...) '
                        f"and retry."
                    ),
                },
            )
        session_project = int(self._session.project.id)
        if parsed.project_id is not None and parsed.project_id != session_project:
            raise ReportLinkScopeMismatchError(
                f"Report link belongs to project {parsed.project_id} but the "
                f"active session is project {session_project}.",
                code="REPORT_LINK_PROJECT_MISMATCH",
                details={
                    **self._report_link_details(parsed),
                    "link_project_id": parsed.project_id,
                    "session_project_id": session_project,
                    "hint": (
                        f'Switch with ws.use(project="{parsed.project_id}") '
                        f"(CLI: mp --project {parsed.project_id} ...) and retry."
                    ),
                },
            )
        pinned = self._session.workspace
        if (
            pinned is not None
            and parsed.workspace_id is not None
            and parsed.workspace_id != int(pinned.id)
        ):
            raise ReportLinkScopeMismatchError(
                f"Report link belongs to workspace {parsed.workspace_id} but the "
                f"active session is pinned to workspace {int(pinned.id)}.",
                code="REPORT_LINK_WORKSPACE_MISMATCH",
                details={
                    **self._report_link_details(parsed),
                    "link_workspace_id": parsed.workspace_id,
                    "session_workspace_id": int(pinned.id),
                    "hint": (
                        f"Switch with ws.use(workspace={parsed.workspace_id}) "
                        f"(CLI: mp --workspace {parsed.workspace_id} ...) and retry."
                    ),
                },
            )

    def _reject_unsupported_report_link(self, parsed: ParsedReportLink) -> None:
        """Raise for link kinds that headless recognizes but cannot resolve.

        Args:
            parsed: The parsed link.

        Raises:
            UnsupportedReportLinkError: ``UNSUPPORTED_DASHBOARD_LINK`` or
                ``UNSUPPORTED_LEGACY_HASH``.
        """
        if parsed.kind == "dashboard":
            did = parsed.dashboard_id
            raise UnsupportedReportLinkError(
                f"This link points at dashboard {did}, not at a single report.",
                code="UNSUPPORTED_DASHBOARD_LINK",
                details={
                    **self._report_link_details(parsed),
                    "hint": (
                        f"Use ws.get_dashboard({did}) (CLI: mp dashboards get {did}) "
                        f"to list its reports, then resolve one report link."
                    ),
                },
            )
        if parsed.kind == "legacy_jsurl":
            raise UnsupportedReportLinkError(
                "This link uses the legacy JSURL hash format, which "
                "mixpanel-headless cannot decode.",
                code="UNSUPPORTED_LEGACY_HASH",
                details={
                    **self._report_link_details(parsed),
                    "hint": (
                        "Open it in a browser (the app re-mints a shareable link "
                        "on load) and copy the new URL."
                    ),
                },
            )

    def _expand_short_link(
        self, parsed: ParsedReportLink
    ) -> tuple[ParsedReportLink, str]:
        """Follow a shortlink once and parse its target.

        Args:
            parsed: A parsed link with ``kind == "short_link"``.

        Returns:
            ``(parsed_target, expanded_url)``.

        Raises:
            ReportLinkScopeMismatchError: ``REPORT_LINK_REGION_MISMATCH`` when
                the shortlink host is on another region (before the GET).
            ShortLinkResolutionError: ``SHORT_LINK_CHAIN`` when the target is
                another shortlink, plus the transport codes from
                :meth:`MixpanelAPIClient.resolve_short_link`.
            ReportLinkParseError: The expanded target is not a recognizable
                Mixpanel report link.
            AuthenticationError: The server redirected to the login page.
        """
        assert parsed.short_code is not None
        # The shortlink host names a region; a mismatch is knowable before the
        # redirect GET, so check it first (FR-020: no HTTP call on mismatch).
        self._check_report_link_scope(parsed)
        client = self._require_api_client()
        target = client.resolve_short_link(parsed.short_code)
        parsed_target = parse_report_link(target)
        if parsed_target.kind == "short_link":
            raise ShortLinkResolutionError(
                f"Shortlink /s/{parsed.short_code} redirects to another shortlink "
                f"({target}). mixpanel-headless follows one redirect only.",
                code="SHORT_LINK_CHAIN",
                details={
                    **self._report_link_details(parsed),
                    "target": target,
                    "hint": "Resolve the target shortlink directly.",
                },
            )
        return parsed_target, target

    def resolve_report_link(self, link: str) -> ResolvedReport:
        """Turn a report link, a bare slug, or a shortlink into its query params.

        Accepts a full Mixpanel URL to an unsaved report (slug) or a saved
        report (bookmark), a bare 12-character slug, or a
        ``https://mixpanel.com/s/{code}`` shortlink. Region, project, and
        pinned workspace are checked against the active session **before the
        record fetch**. For a full URL or a bare slug that is before any HTTP
        call. For a shortlink the region check runs before the redirect GET
        and the project and workspace checks run on the expanded target. At
        most two HTTP calls are made: one optional shortlink expansion and one
        record fetch. Rate-limit retries are not counted.

        The result holds the raw params. Run them with
        :meth:`query_report_link`.

        Args:
            link: The link string. Surrounding whitespace, a trailing slash, a
                query string, a missing scheme, an upper-case host, and a
                percent-encoded ``#`` are all tolerated.

        Returns:
            A :class:`ResolvedReport` with ``report_type``, ``params``, the
            canonical ``url``, and the saved ``bookmark`` when one exists.

        Raises:
            ReportLinkParseError: The string is not a recognizable link.
            UnsupportedReportLinkError: A dashboard link or a legacy
                ``~(...)`` hash.
            ReportLinkScopeMismatchError: The link's region or project
                differs from the session, or its workspace differs from the
                pinned session workspace. The record was not fetched.
            ReportLinkNotFoundError: The slug, saved report, or shortlink
                does not exist in scope.
            ShortLinkResolutionError: The shortlink target could not be
                extracted, or it is another shortlink.
            AuthenticationError: Invalid credentials, or the shortlink
                redirected to the login page.
            RateLimitError: Rate limit exceeded (429).
            ServerError: Server-side errors (5xx).
            QueryError: Other App API rejections (400/403/422).
            ResponseValidationError: The slug or bookmark record the server
                returned does not match the expected shape.
            MixpanelHeadlessError: A transport failure (``HTTP_ERROR``) or a
                response that is not a JSON object.

        Example:
            ```python
            ws = Workspace()
            r = ws.resolve_report_link(
                "https://mixpanel.com/project/3/view/75/app/insights#EBrV5bW2u9Mw"
            )
            r.report_type   # "insights"
            r.params        # the raw params dict
            ws.query_report_link(r).df
            ```
        """
        parsed = parse_report_link(link)
        expanded_url: str | None = None
        if parsed.kind == "short_link":
            parsed, expanded_url = self._expand_short_link(parsed)

        self._reject_unsupported_report_link(parsed)
        self._check_report_link_scope(parsed)

        region = self._session.region
        project_id = int(self._session.project.id)
        pinned = self._session.workspace
        workspace_id = (
            parsed.workspace_id
            if parsed.workspace_id is not None
            else (int(pinned.id) if pinned is not None else None)
        )

        if parsed.kind == "slug":
            assert parsed.slug is not None
            client = self._require_api_client()
            raw = client.get_bookmark_url(parsed.slug)
            record = validate_response_model(
                BookmarkUrl, raw, endpoint="get_bookmark_url"
            )
            embedded = record.bookmark
            # The server accepts four slug types today. If it ever returns
            # another, keep the record resolvable and fall back to the app
            # the URL was opened under (or insights for a bare slug) rather
            # than raising RL1 from the builder.
            slug_url_type = record.bookmark_type
            if slug_url_type not in SLUG_APP_FOR_TYPE:
                hint_type = parsed.report_type_hint
                slug_url_type = (
                    hint_type
                    if hint_type is not None and hint_type in SLUG_APP_FOR_TYPE
                    else "insights"
                )
                logger.warning(
                    "slug %s has unknown report type %r; the canonical URL uses "
                    "the %s app and may not open it correctly",
                    record.slug,
                    record.bookmark_type,
                    SLUG_APP_FOR_TYPE[slug_url_type],
                )
            return ResolvedReport(
                source="slug",
                report_type=record.bookmark_type,
                params=dict(record.params),
                project_id=project_id,
                workspace_id=workspace_id,
                region=region,
                url=build_slug_url(
                    region=region,
                    project_id=project_id,
                    slug=record.slug,
                    report_type=slug_url_type,
                    workspace_id=workspace_id,
                ),
                input=link,
                expanded_url=expanded_url,
                slug=record.slug,
                bookmark_id=(
                    embedded.id if embedded is not None else record.bookmark_id
                ),
                bookmark=embedded,
                name=record.name,
                description=record.description,
                overrides=record.overrides,
            )

        assert parsed.kind == "bookmark"
        assert parsed.bookmark_id is not None
        try:
            bookmark = self.get_bookmark(parsed.bookmark_id)
        except QueryError as exc:
            if exc.status_code == 404:
                # get_bookmark is workspace-scoped when a workspace is pinned,
                # so a report in a sibling workspace of the same project also
                # 404s. Say so, instead of "not in this project".
                if pinned is not None:
                    raise ReportLinkNotFoundError(
                        f"No saved report found with id {parsed.bookmark_id} in "
                        f"project {project_id} ({region}) under the pinned "
                        f"workspace {int(pinned.id)}.",
                        code="REPORT_LINK_BOOKMARK_NOT_FOUND",
                        details={
                            **self._report_link_details(parsed),
                            "session_workspace_id": int(pinned.id),
                            "hint": (
                                "The saved report may live in another workspace "
                                "of this project. Switch with "
                                "ws.use(workspace=<id>) (CLI: mp --workspace "
                                "<id> ...) or unpin the workspace and retry."
                            ),
                        },
                    ) from exc
                raise ReportLinkNotFoundError(
                    f"No saved report found with id {parsed.bookmark_id} in "
                    f"project {project_id} ({region}).",
                    code="REPORT_LINK_BOOKMARK_NOT_FOUND",
                    details={
                        **self._report_link_details(parsed),
                        "hint": (
                            "Check the saved report id, or switch to the project "
                            "and region that own it (ws.use(project=...); CLI: "
                            "mp --project ...) and retry."
                        ),
                    },
                ) from exc
            raise
        if parsed.overrides_jsurl is not None:
            logger.warning(
                "ignoring URL overrides %r; running the saved report's base params",
                parsed.overrides_jsurl,
            )
        report_type = bookmark.bookmark_type
        url_type = report_type
        if url_type not in BOOKMARK_HASH_FOR_TYPE:
            url_type = parsed.report_type_hint or "insights"
            logger.warning(
                "saved report %s has unknown report type %r; the canonical URL "
                "uses the %s app and may not open it correctly",
                bookmark.id,
                report_type,
                parsed.app,
            )
        return ResolvedReport(
            source="bookmark",
            report_type=report_type,
            params=dict(bookmark.params or {}),
            project_id=project_id,
            workspace_id=workspace_id,
            region=region,
            url=build_bookmark_url(
                region=region,
                project_id=project_id,
                bookmark_id=bookmark.id,
                report_type=url_type,
                workspace_id=workspace_id,
            ),
            input=link,
            expanded_url=expanded_url,
            slug=None,
            bookmark_id=bookmark.id,
            bookmark=bookmark,
            name=bookmark.name,
            description=bookmark.description,
            overrides=None,
        )

    def query_report_link(
        self,
        link: str | ResolvedReport,
        *,
        mode: Literal["sankey", "paths", "tree"] | None = None,
    ) -> ReportLinkQueryResult:
        """Run the query behind a report link through the matching engine.

        The query runs under the scope the report records
        (:attr:`ResolvedReport.workspace_id`: the URL ``wid``, else the pin
        at resolve time, else ``None`` for project-wide). That scope is sent
        explicitly and the session pin is never injected, so a pin cleared
        or set after resolve time cannot change the data view: a report
        resolved under workspace 75 runs under 75, and a report resolved
        project-wide runs project-wide. A pinned session that contradicts a
        recorded workspace is rejected first.

        Args:
            link: A link string (resolved first with
                :meth:`resolve_report_link`) or an already resolved
                :class:`ResolvedReport` (no second fetch).
            mode: Flows chart mode. When ``None`` it is derived from
                ``params["chartType"]`` if that is ``sankey``, ``paths``, or
                ``tree``, else ``sankey``. Ignored for other report types.

        Returns:
            :class:`QueryResult` for insights, :class:`FunnelQueryResult` for
            funnels, :class:`RetentionQueryResult` for retention, or
            :class:`FlowQueryResult` for flows.

        Raises:
            UnsupportedReportLinkError: ``UNSUPPORTED_REPORT_TYPE`` for a type
                that cannot be run (for example ``launch-analysis``).
            ReportLinkScopeMismatchError: A :class:`ResolvedReport` whose
                recorded ``region`` or ``project_id`` differs from the active
                session, or whose recorded ``workspace_id`` differs from the
                pinned session workspace (for example after
                ``use(project=...)`` or ``use(workspace=...)``). Raised
                before any query.
            ReportLinkError: Any resolution failure when ``link`` is a string
                (see :meth:`resolve_report_link`).
            QueryError: The query engine rejected the params.
            AuthenticationError: Invalid credentials.
            RateLimitError: Rate limit exceeded.
            ServerError: Server-side errors.

        Example:
            ```python
            ws = Workspace()
            df = ws.query_report_link("EBrV5bW2u9Mw").df

            resolved = ws.resolve_report_link(url)
            if resolved.report_type == "flows":
                result = ws.query_report_link(resolved, mode="paths")
            ```
        """
        if isinstance(link, str):
            resolved = self.resolve_report_link(link)
        else:
            resolved = link
            # A ResolvedReport records the scope it was resolved in. If the
            # caller kept it across ``use(project=...)`` or handed it to
            # another Workspace, refuse rather than run its params against
            # an unrelated project (same rule as resolve_report_link).
            self._check_report_link_scope(
                ParsedReportLink(
                    kind=resolved.source,
                    raw=resolved.input,
                    region=resolved.region,
                    project_id=resolved.project_id,
                    workspace_id=resolved.workspace_id,
                    slug=resolved.slug,
                    bookmark_id=resolved.bookmark_id,
                )
            )
        project_id = int(self._session.project.id)
        service = self._live_query_service
        report_type = resolved.report_type
        # The report records the scope it was resolved in: the URL wid, else
        # the pin at resolve time, else None for project-wide. Run under
        # exactly that scope. The pin is never injected here, so a pin that
        # was cleared or set since resolve time cannot change the data view;
        # the scope check above already rejected a pin that contradicts a
        # recorded workspace.
        scope: dict[str, Any] = {
            "workspace_id": resolved.workspace_id,
            "inject_workspace_id": False,
        }
        if report_type == "insights":
            return service.query(resolved.params, project_id, **scope)
        if report_type == "funnels":
            return service.query_funnel(resolved.params, project_id, **scope)
        if report_type == "retention":
            return service.query_retention(resolved.params, project_id, **scope)
        if report_type == "flows":
            derived: str = mode if mode is not None else "sankey"
            if mode is None:
                chart_type = resolved.params.get("chartType")
                if chart_type in ("sankey", "paths", "tree"):
                    derived = str(chart_type)
            return service.query_flow(
                resolved.params, project_id, mode=derived, **scope
            )
        raise UnsupportedReportLinkError(
            f"Report type {report_type!r} cannot be run through mixpanel-headless.",
            code="UNSUPPORTED_REPORT_TYPE",
            details={
                "report_type": report_type,
                "hint": "Supported types are insights, funnels, retention, and flows.",
            },
        )

    def saved_report_link(
        self,
        bookmark_id: int,
        *,
        report_type: BookmarkType | Literal["funnel"] = "insights",
        workspace_id: int | None = None,
    ) -> str:
        """Build the web URL for a saved report (bookmark). Pure; no network.

        Args:
            bookmark_id: Numeric saved-report id.
            report_type: ``insights`` (default), ``funnels``, ``retention``,
                ``flows``, or ``launch-analysis``. The singular ``funnel`` that
                :attr:`SavedReportResult.report_type` reports is accepted and
                normalized to ``funnels``.
            workspace_id: Workspace for the ``/view/{wid}`` segment. Defaults
                to the pinned session workspace; when none is pinned the
                segment is omitted. :meth:`resolve_workspace_id` is never
                called here.

        Returns:
            ``https://{host}/project/{pid}[/view/{wid}]/app/{app}#{hash}`` for
            the session region.

        Raises:
            ParamValidationError: ``RL1_UNKNOWN_REPORT_TYPE``,
                ``RL3_UNKNOWN_REGION``, or ``RL6_INVALID_ID`` (a zero or
                negative ``bookmark_id`` or ``workspace_id``).

        Example:
            ```python
            ws.saved_report_link(123, report_type="funnels")
            # "https://mixpanel.com/project/3/app/funnels#view/123"
            ```
        """
        normalized = "funnels" if report_type == "funnel" else report_type
        pinned = self._session.workspace
        wid = (
            workspace_id
            if workspace_id is not None
            else (int(pinned.id) if pinned is not None else None)
        )
        return build_bookmark_url(
            region=self._session.region,
            project_id=int(self._session.project.id),
            bookmark_id=bookmark_id,
            report_type=normalized,
            workspace_id=wid,
        )
