"""Result types for mixpanel_headless operations.

All result types are immutable frozen dataclasses with:
- Lazy DataFrame conversion via the `df` property (computed once, then cached)
- JSON serialization via the `to_dict()` method (all values JSON-serializable)
- Full type hints for IDE/mypy support

Immutability: These dataclasses are frozen, meaning their attributes cannot be
modified after construction. This ensures data integrity and thread-safety.
If you need to modify a result, create a new instance with the desired values.

DataFrame caching: The `.df` property computes the DataFrame on first access
and caches it internally. Subsequent accesses return the cached DataFrame
without recomputation.
"""

from __future__ import annotations

import copy
import json
import math
import re
import time
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import KW_ONLY, MISSING, dataclass, field, fields
from datetime import date as dt_date
from datetime import datetime
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Final,
    Generic,
    Literal,
    TypeAlias,
    TypedDict,
    TypeVar,
    cast,
    get_args,
)

from mixpanel_headless._literal_types import (
    CohortAggregationType as CohortAggregationType,
)
from mixpanel_headless._literal_types import (
    ConversionWindowUnit as ConversionWindowUnit,
)
from mixpanel_headless._literal_types import CustomPropertyType as CustomPropertyType
from mixpanel_headless._literal_types import FilterDateUnit as FilterDateUnit
from mixpanel_headless._literal_types import FilterOperator as FilterOperator
from mixpanel_headless._literal_types import (
    FilterOperatorInput,
    FlowAnchorType,
    FlowNodeType,
    FlowSessionEvent,
    FunnelReentryMode,
    RetentionUnboundedMode,
    TimeUnit,
)
from mixpanel_headless._literal_types import FilterPropertyType as FilterPropertyType
from mixpanel_headless._literal_types import FiltersCombinator as FiltersCombinator
from mixpanel_headless._literal_types import FlowChartType as FlowChartType
from mixpanel_headless._literal_types import (
    FlowConversionWindowUnit as FlowConversionWindowUnit,
)
from mixpanel_headless._literal_types import (
    FrequencyFilterOperator as FrequencyFilterOperator,
)
from mixpanel_headless._literal_types import FunnelMathType as FunnelMathType
from mixpanel_headless._literal_types import FunnelMode as FunnelMode
from mixpanel_headless._literal_types import FunnelOrder as FunnelOrder
from mixpanel_headless._literal_types import InsightsMode as InsightsMode
from mixpanel_headless._literal_types import MathType as MathType
from mixpanel_headless._literal_types import PerUserAggregation as PerUserAggregation
from mixpanel_headless._literal_types import RetentionAlignment as RetentionAlignment
from mixpanel_headless._literal_types import RetentionMathType as RetentionMathType
from mixpanel_headless._literal_types import RetentionMode as RetentionMode
from mixpanel_headless._literal_types import SegmentMethod as SegmentMethod
from mixpanel_headless._literal_types import TimeComparisonType as TimeComparisonType
from mixpanel_headless._literal_types import TimeComparisonUnit as TimeComparisonUnit
from mixpanel_headless._literal_types import (
    WarehouseAggregation as WarehouseAggregation,
)
from mixpanel_headless._literal_types import (
    WarehouseSyncInterval as WarehouseSyncInterval,
)
from mixpanel_headless.auth_types import (
    AccountName,
    AccountType,
    ProjectId,
    Region,
    TargetName,
    WorkspaceId,
)
from mixpanel_headless.exceptions import ParamTypeError, ParamValidationError

if TYPE_CHECKING:
    import networkx as nx
import pandas as pd
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic import ValidationError as _PydanticValidationError
from pydantic.alias_generators import to_camel

T = TypeVar("T")

# =============================================================================
# Query API Type Aliases and Constants (Phase 029)
# =============================================================================

# MathType, PerUserAggregation, FilterPropertyType, FilterDateUnit are
# re-exported from _literal_types (imported above) for backward compatibility.

# =============================================================================
# Base Class for Result Types with DataFrame Conversion
# =============================================================================


@dataclass(frozen=True)
class ResultWithDataFrame:
    """Base class for result types with lazy DataFrame conversion and table output.

    This base class provides common functionality for result types that:
    1. Store data in nested dict/list structures
    2. Support conversion to normalized DataFrames via a `df` property
    3. Need readable table output for CLI `--format table` option

    Attributes:
        _df_cache: Internal cache for lazy DataFrame conversion. Not part of
            the public API. Subclasses should not access this directly.
            This field is keyword-only to allow subclasses to define required
            fields without defaults.

    Methods:
        df: Property that must be implemented by subclasses to return a
            normalized DataFrame.
        to_table_dict: Converts the DataFrame to a list of dicts suitable
            for table formatting.

    Usage:
        Subclasses must implement the `df` property to normalize their data
        into a flat DataFrame structure. The base class handles caching and
        table serialization automatically.

    Example:
        ```python
        @dataclass(frozen=True)
        class MyResult(ResultWithDataFrame):
            data: dict[str, dict[str, int]]

            @property
            def df(self) -> pd.DataFrame:
                if self._df_cache is not None:
                    return self._df_cache

                rows = [{"key": k, "date": d, "count": c}
                        for k, dates in self.data.items()
                        for d, c in dates.items()]
                result_df = pd.DataFrame(rows)
                object.__setattr__(self, "_df_cache", result_df)
                return result_df

        result = MyResult(data={"A": {"2024-01-01": 10}})
        result.to_table_dict()
        # [{"key": "A", "date": "2024-01-01", "count": 10}]
        ```
    """

    _df_cache: pd.DataFrame | None = field(default=None, repr=False, kw_only=True)

    @property
    def df(self) -> pd.DataFrame:
        """Convert result data to normalized DataFrame.

        This property must be implemented by subclasses to convert their
        specific data structure into a flat, normalized DataFrame suitable
        for analysis and table display.

        The implementation should:
        1. Check if _df_cache is not None and return it (for performance)
        2. Build rows as list[dict[str, Any]] from the result's data
        3. Create a DataFrame from the rows (or empty DataFrame with columns)
        4. Cache the result using object.__setattr__(self, "_df_cache", result_df)
        5. Return the DataFrame

        Returns:
            Normalized DataFrame with flat columns suitable for analysis.
            Column names should be lowercase, descriptive, and consistent
            across result types where possible (e.g., "date", "count", "event").

        Raises:
            NotImplementedError: If subclass doesn't implement this property.

        Example:
            ```python
            df = result.df
            df.columns
            # Index(['date', 'segment', 'count'], dtype='object')
            ```
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} must implement df property"
        )

    def to_table_dict(self) -> list[dict[str, Any]]:
        """Convert DataFrame rows to list of dicts for table formatting.

        This method uses the `df` property which normalizes nested data
        structures into flat tabular form, then converts to a list of
        records (one dict per row). This provides readable output for
        CLI `--format table` option.

        The normalized table format is much more readable than displaying
        nested dict/list structures as JSON blobs in table cells.

        Returns:
            List of dictionaries with normalized row data, one dict per row.
            Each dict has keys matching the DataFrame column names.
            Returns empty list if DataFrame is empty.

        Example:
            Without to_table_dict (unreadable table):
                ┃ SERIES                                              ┃
                ┃ {"US": {"2024-01-01": 100, "2024-01-02": 150}, ...} ┃

            With to_table_dict (readable table):
                ┃ DATE       ┃ SEGMENT ┃ COUNT ┃
                ┃ 2024-01-01 ┃ US      ┃ 100   ┃
                ┃ 2024-01-02 ┃ US      ┃ 150   ┃

        Note:
            This method is used automatically by CLI commands when
            `--format table` is specified. For other formats (json, jsonl, csv),
            use the `to_dict()` method which preserves the original structure.
        """
        from typing import cast

        df = self.df
        if df.empty:
            return []

        # Cast required because pandas to_dict("records") returns
        # list[dict[Hashable, Any]] but we know our columns are strings
        return cast(list[dict[str, Any]], df.to_dict("records"))


# =============================================================================
# Bookmark Type Aliases (Phase 015)
# =============================================================================

BookmarkType = Literal["insights", "funnels", "retention", "flows", "launch-analysis"]
"""Bookmark type values from the Mixpanel Bookmarks API.

Valid values:
    - insights: Standard metrics/events reports
    - funnels: Funnel conversion reports
    - retention: Cohort retention reports
    - flows: User path/navigation reports
    - launch-analysis: Impact/experiment reports
"""

SavedReportType = Literal["insights", "retention", "funnel", "flows"]
"""Report type detected from saved report query results.

Derived from headers array in the API response:
    - retention: Headers contain "$retention"
    - funnel: Headers contain "$funnel"
    - flows: Headers contain "$flows"
    - insights: Default when no special headers present
"""


@dataclass(frozen=True)
class SegmentationResult(ResultWithDataFrame):
    """Result of a segmentation query.

    Contains time-series data for an event, optionally segmented by a property.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    event: str
    """Queried event name."""

    from_date: str
    """Query start date (YYYY-MM-DD)."""

    to_date: str
    """Query end date (YYYY-MM-DD)."""

    unit: Literal["day", "week", "month"]
    """Time unit for aggregation."""

    segment_property: str | None
    """Property used for segmentation (None if total only)."""

    total: int
    """Total count across all segments and time periods."""

    series: dict[str, dict[str, int]] = field(default_factory=dict)
    """Time series data by segment.

    Structure: {segment_name: {date_string: count}}
    Example: {"US": {"2024-01-01": 150, "2024-01-02": 200}, "EU": {...}}
    For unsegmented queries, segment_name is "total".
    """

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: date, segment, count.

        For unsegmented queries, segment column is 'total'.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []

        for segment_name, date_counts in self.series.items():
            for date_str, count in date_counts.items():
                rows.append(
                    {
                        "date": date_str,
                        "segment": segment_name,
                        "count": count,
                    }
                )

        result_df = (
            pd.DataFrame(rows)
            if rows
            else pd.DataFrame(columns=["date", "segment", "count"])
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "event": self.event,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "unit": self.unit,
            "segment_property": self.segment_property,
            "total": self.total,
            "series": self.series,
        }


@dataclass(frozen=True)
class FunnelResultStep:
    """Single step result in a legacy funnel query response."""

    event: str
    """Event name for this step."""

    count: int
    """Number of users at this step."""

    conversion_rate: float
    """Conversion rate from previous step (0.0 to 1.0)."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "event": self.event,
            "count": self.count,
            "conversion_rate": self.conversion_rate,
        }


@dataclass(frozen=True)
class FunnelResult(ResultWithDataFrame):
    """Result of a funnel query.

    Contains step-by-step conversion data for a funnel.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    funnel_id: int
    """Funnel identifier."""

    funnel_name: str
    """Funnel display name."""

    from_date: str
    """Query start date."""

    to_date: str
    """Query end date."""

    conversion_rate: float
    """Overall conversion rate (0.0 to 1.0)."""

    steps: list[FunnelResultStep] = field(default_factory=list)
    """Step-by-step breakdown."""

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: step, event, count, conversion_rate."""
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []

        for i, step in enumerate(self.steps, start=1):
            rows.append(
                {
                    "step": i,
                    "event": step.event,
                    "count": step.count,
                    "conversion_rate": step.conversion_rate,
                }
            )

        result_df = (
            pd.DataFrame(rows)
            if rows
            else pd.DataFrame(columns=["step", "event", "count", "conversion_rate"])
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "funnel_id": self.funnel_id,
            "funnel_name": self.funnel_name,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "conversion_rate": self.conversion_rate,
            "steps": [step.to_dict() for step in self.steps],
        }


@dataclass(frozen=True)
class CohortInfo:
    """Retention data for a single cohort."""

    date: str
    """Cohort date (when users were 'born')."""

    size: int
    """Number of users in cohort."""

    retention: list[float] = field(default_factory=list)
    """Retention percentages by period (0.0 to 1.0)."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "date": self.date,
            "size": self.size,
            "retention": self.retention,
        }


@dataclass(frozen=True)
class RetentionResult(ResultWithDataFrame):
    """Result of a retention query.

    Contains cohort-based retention data.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    born_event: str
    """Event that defines cohort membership."""

    return_event: str
    """Event that defines return."""

    from_date: str
    """Query start date."""

    to_date: str
    """Query end date."""

    unit: Literal["day", "week", "month"]
    """Time unit for retention periods."""

    cohorts: list[CohortInfo] = field(default_factory=list)
    """Cohort retention data."""

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: cohort_date, cohort_size, period_N."""
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []

        for cohort in self.cohorts:
            row: dict[str, Any] = {
                "cohort_date": cohort.date,
                "cohort_size": cohort.size,
            }
            for i, retention_value in enumerate(cohort.retention):
                row[f"period_{i}"] = retention_value
            rows.append(row)

        result_df = (
            pd.DataFrame(rows)
            if rows
            else pd.DataFrame(columns=["cohort_date", "cohort_size"])
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "born_event": self.born_event,
            "return_event": self.return_event,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "unit": self.unit,
            "cohorts": [cohort.to_dict() for cohort in self.cohorts],
        }


# Discovery Types


@dataclass(frozen=True)
class FunnelInfo:
    """A saved funnel definition.

    Represents a funnel saved in Mixpanel that can be queried
    using the funnel() method.
    """

    funnel_id: int
    """Unique identifier for funnel queries."""

    name: str
    """Human-readable funnel name."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "funnel_id": self.funnel_id,
            "name": self.name,
        }


@dataclass(frozen=True)
class SavedCohort:
    """A saved cohort definition.

    Represents a user cohort saved in Mixpanel for profile filtering.
    """

    id: int
    """Unique identifier for profile filtering."""

    name: str
    """Human-readable cohort name."""

    count: int
    """Current number of users in cohort."""

    description: str
    """Optional description (may be empty string)."""

    created: str
    """Creation timestamp (YYYY-MM-DD HH:mm:ss)."""

    is_visible: bool
    """Whether cohort is visible in Mixpanel UI."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "id": self.id,
            "name": self.name,
            "count": self.count,
            "description": self.description,
            "created": self.created,
            "is_visible": self.is_visible,
        }


@dataclass(frozen=True)
class BookmarkInfo:
    """Metadata for a saved report (bookmark) from the Mixpanel Bookmarks API.

    Represents a saved Insights, Funnel, Retention, or Flows report
    that can be queried using query_saved_report() or query_saved_flows().

    Attributes:
        id: Unique bookmark identifier.
        name: User-defined report name.
        type: Report type (insights, funnels, retention, flows, launch-analysis).
        project_id: Parent Mixpanel project ID.
        created: Creation timestamp (ISO format).
        modified: Last modification timestamp (ISO format).
        workspace_id: Optional workspace ID if scoped to a workspace.
        dashboard_id: Optional parent dashboard ID if linked to a dashboard.
        description: Optional user-provided description.
        creator_id: Optional creator's user ID.
        creator_name: Optional creator's display name.
    """

    id: int
    """Unique bookmark identifier."""

    name: str
    """User-defined report name."""

    type: BookmarkType
    """Report type."""

    project_id: int
    """Parent Mixpanel project ID."""

    created: str
    """Creation timestamp (ISO format)."""

    modified: str
    """Last modification timestamp (ISO format)."""

    workspace_id: int | None = None
    """Workspace ID if scoped to a workspace."""

    dashboard_id: int | None = None
    """Parent dashboard ID if linked to a dashboard."""

    description: str | None = None
    """User-provided description."""

    creator_id: int | None = None
    """Creator's user ID."""

    creator_name: str | None = None
    """Creator's display name."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with all bookmark metadata fields.
        """
        result: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "project_id": self.project_id,
            "created": self.created,
            "modified": self.modified,
        }
        if self.workspace_id is not None:
            result["workspace_id"] = self.workspace_id
        if self.dashboard_id is not None:
            result["dashboard_id"] = self.dashboard_id
        if self.description is not None:
            result["description"] = self.description
        if self.creator_id is not None:
            result["creator_id"] = self.creator_id
        if self.creator_name is not None:
            result["creator_name"] = self.creator_name
        return result


@dataclass(frozen=True)
class SubPropertyInfo:
    """Discovered subproperty of a list-of-object event property.

    Returned by :meth:`Workspace.subproperties` to describe the inner
    structure of properties whose values are lists of objects (e.g.
    ``cart`` is a list of ``{"Brand": str, "Category": str, "Price":
    int}`` items). Use the ``name`` and ``type`` to construct
    :meth:`GroupBy.list_item` and :meth:`Filter.list_contains` calls.

    Attributes:
        name: Subproperty name as it appears inside each object.
        type: Inferred data type. Mixed sub-value types collapse to
            ``"string"`` (a ``UserWarning`` is emitted at discovery
            time).
        sample_values: Up to 5 distinct sample values observed across
            the sampled rows.

    Example:
        ```python
        for sp in ws.subproperties("cart", event="Cart Viewed"):
            print(sp.name, sp.type, sp.sample_values)
        # Brand string ('nike', 'puma', 'h&m')
        # Category string ('hats', 'jeans', 'shoes')
        # Item ID number (35317, 35318)
        # Price number (51, 87, 102)
        ```
    """

    name: str
    """Subproperty name as it appears inside each object."""

    type: CustomPropertyType
    """Inferred data type, suitable for ``GroupBy.list_item(sub_type=...)``."""

    sample_values: tuple[str | int | float | bool, ...]
    """Up to 5 distinct sample values observed across the sampled rows."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize the subproperty info as a plain dict for JSON output.

        Returns:
            Dict with ``name`` (str), ``type`` (str), and
            ``sample_values`` (list of scalars) keys, suitable for
            JSON serialization.
        """
        return {
            "name": self.name,
            "type": self.type,
            "sample_values": list(self.sample_values),
        }


@dataclass(frozen=True)
class TopEvent:
    """Today's event activity data.

    Represents an event's current activity including count and trend.

    Attributes:
        event: Event name.
        count: Today's event count.
        percent_change: Change vs yesterday (-1.0 to +infinity).

    Example:
        ```python
        top = ws.top_events(limit=10)
        for t in top:
            print(f"{t.event}: {t.count:,} ({t.percent_change:+.1%})")
        ```
    """

    event: str
    """Event name."""

    count: int
    """Today's event count."""

    percent_change: float
    """Change vs yesterday (-1.0 to +infinity)."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "event": self.event,
            "count": self.count,
            "percent_change": self.percent_change,
        }


@dataclass(frozen=True)
class EventCountsResult(ResultWithDataFrame):
    """Time-series event count data.

    Contains aggregate counts for multiple events over time with
    lazy DataFrame conversion support.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    events: list[str]
    """Queried event names."""

    from_date: str
    """Query start date (YYYY-MM-DD)."""

    to_date: str
    """Query end date (YYYY-MM-DD)."""

    unit: Literal["day", "week", "month"]
    """Time unit for aggregation."""

    type: Literal["general", "unique", "average"]
    """Counting method used."""

    series: dict[str, dict[str, int]]
    """Time series data: {event_name: {date: count}}."""

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: date, event, count.

        Conversion is lazy - computed on first access and cached.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []
        for event_name, date_counts in self.series.items():
            for date_str, count in date_counts.items():
                rows.append(
                    {
                        "date": date_str,
                        "event": event_name,
                        "count": count,
                    }
                )

        result_df = (
            pd.DataFrame(rows)
            if rows
            else pd.DataFrame(columns=["date", "event", "count"])
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "events": self.events,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "unit": self.unit,
            "type": self.type,
            "series": self.series,
        }


@dataclass(frozen=True)
class PropertyCountsResult(ResultWithDataFrame):
    """Time-series property value distribution data.

    Contains aggregate counts by property values over time with
    lazy DataFrame conversion support.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    event: str
    """Queried event name."""

    property_name: str
    """Property used for segmentation."""

    from_date: str
    """Query start date (YYYY-MM-DD)."""

    to_date: str
    """Query end date (YYYY-MM-DD)."""

    unit: Literal["day", "week", "month"]
    """Time unit for aggregation."""

    type: Literal["general", "unique", "average"]
    """Counting method used."""

    series: dict[str, dict[str, int]]
    """Time series data by property value.

    Structure: {property_value: {date: count}}
    Example: {"US": {"2024-01-01": 150, "2024-01-02": 200}, "EU": {...}}
    """

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: date, value, count.

        Conversion is lazy - computed on first access and cached.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []
        for value, date_counts in self.series.items():
            for date_str, count in date_counts.items():
                rows.append(
                    {
                        "date": date_str,
                        "value": value,
                        "count": count,
                    }
                )

        result_df = (
            pd.DataFrame(rows)
            if rows
            else pd.DataFrame(columns=["date", "value", "count"])
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "event": self.event,
            "property_name": self.property_name,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "unit": self.unit,
            "type": self.type,
            "series": self.series,
        }


# Phase 008: Query Service Enhancement Types


@dataclass(frozen=True)
class UserEvent:
    """Single event in a user's activity feed.

    Represents one event from a user's event history with timestamp
    and all associated properties.
    """

    event: str
    """Event name."""

    time: datetime
    """Event timestamp (UTC)."""

    properties: dict[str, Any] = field(default_factory=dict)
    """All event properties including system properties."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "event": self.event,
            "time": self.time.isoformat(),
            "properties": self.properties,
        }


@dataclass(frozen=True)
class ActivityFeedResult(ResultWithDataFrame):
    """Collection of user events from activity feed query.

    Contains chronological event history for one or more users
    with lazy DataFrame conversion support.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    distinct_ids: list[str]
    """Queried user identifiers."""

    from_date: str | None
    """Start date filter (YYYY-MM-DD), None if not specified."""

    to_date: str | None
    """End date filter (YYYY-MM-DD), None if not specified."""

    events: list[UserEvent] = field(default_factory=list)
    """Event history (chronological order)."""

    sentinel_event: dict[str, Any] | None = None
    """Opaque pagination cursor from ``results.sentinel_event``.

    Returned verbatim by the stream/bookmark endpoint; ``None`` when there are no
    further pages. Pass it back unchanged as ``activity_feed(..., sentinel_event=)``
    to fetch the next page. Kept as a raw dict (server-defined token) because it
    carries the exact ``time``/``$insert_id`` the server needs, which a converted
    :class:`UserEvent` would lose.
    """

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: event, time, distinct_id, + properties.

        Flattens event properties into individual columns.
        Conversion is lazy - computed on first access and cached.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []
        for user_event in self.events:
            row: dict[str, Any] = {
                "event": user_event.event,
                "time": user_event.time,
                "distinct_id": user_event.properties.get("$distinct_id", ""),
            }
            # Flatten properties (excluding $distinct_id to avoid duplication)
            for key, value in user_event.properties.items():
                if key != "$distinct_id":
                    row[key] = value
            rows.append(row)

        result_df = (
            pd.DataFrame(rows)
            if rows
            else pd.DataFrame(columns=["event", "time", "distinct_id"])
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "distinct_ids": self.distinct_ids,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "event_count": len(self.events),
            "events": [e.to_dict() for e in self.events],
            "sentinel_event": self.sentinel_event,
        }


@dataclass(frozen=True)
class SavedReportResult:
    """Data from a saved report (Insights, Retention, or Funnel).

    Contains data from a pre-configured saved report with automatic
    report type detection and lazy DataFrame conversion support.

    The report_type property automatically detects the report type based on
    headers: "$retention" indicates retention, "$funnel" indicates funnel,
    otherwise it's an insights report.

    Attributes:
        bookmark_id: Saved report identifier.
        computed_at: When report was computed (ISO format).
        from_date: Report start date.
        to_date: Report end date.
        headers: Report column headers (used for type detection).
        series: Report data (structure varies by report type).
    """

    bookmark_id: int
    """Saved report identifier."""

    computed_at: str
    """When report was computed (ISO format)."""

    from_date: str
    """Report start date."""

    to_date: str
    """Report end date."""

    headers: list[str] = field(default_factory=list)
    """Report column headers (used for type detection)."""

    series: dict[str, Any] = field(default_factory=dict)
    """Report data (structure varies by report type).

    For Insights reports: {event_name: {date: count}}
    For Retention reports: {series_name: {date: {segment: {first, counts, rates}}}}
    For Funnel reports: {count: {...}, overall_conv_ratio: {...}, ...}
    """

    _df_cache: pd.DataFrame | None = field(default=None, repr=False)

    @property
    def report_type(self) -> SavedReportType:
        """Detect the report type from headers.

        Returns:
            'retention' if headers contain '$retention',
            'funnel' if headers contain '$funnel',
            'flows' if headers contain '$flows',
            'insights' otherwise.
        """
        for header in self.headers:
            if "$retention" in header.lower():
                return "retention"
            if "$funnel" in header.lower():
                return "funnel"
            if "$flows" in header.lower():
                return "flows"
        return "insights"

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame.

        For Insights reports: columns are date, event, count.
        For Retention/Funnel reports: flattens the nested structure.

        Conversion is lazy - computed on first access and cached.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []
        report_type = self.report_type

        if report_type == "insights":
            # Insights: {event_name: {date: count}}
            for event_name, date_counts in self.series.items():
                if isinstance(date_counts, dict):
                    for date_str, count in date_counts.items():
                        rows.append(
                            {
                                "date": date_str,
                                "event": event_name,
                                "count": count,
                            }
                        )
            result_df = (
                pd.DataFrame(rows)
                if rows
                else pd.DataFrame(columns=["date", "event", "count"])
            )
        else:
            # Retention and funnel reports have complex nested structures that vary
            # by report configuration. We preserve the full structure for direct
            # access via .series property. Users can navigate the nested dict as
            # needed for their specific report type.
            result_df = pd.DataFrame([{"series": self.series}])

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with all report fields including detected report_type.
        """
        return {
            "bookmark_id": self.bookmark_id,
            "computed_at": self.computed_at,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "headers": self.headers,
            "series": self.series,
            "report_type": self.report_type,
        }


@dataclass(frozen=True)
class FlowsResult(ResultWithDataFrame):
    """Data from a saved Flows report.

    Contains user path/navigation data from a pre-configured Flows report
    with lazy DataFrame conversion support.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method

    Attributes:
        bookmark_id: Saved report identifier.
        computed_at: When report was computed (ISO format).
        steps: Flow step data with event sequences and counts.
        breakdowns: Path breakdown data showing user flow distribution.
        overall_conversion_rate: End-to-end conversion rate (0.0 to 1.0).
        metadata: Additional API metadata from the response.
    """

    bookmark_id: int
    """Saved report identifier."""

    computed_at: str
    """When report was computed (ISO format)."""

    steps: list[dict[str, Any]] = field(default_factory=list)
    """Flow step data with event sequences and counts."""

    breakdowns: list[dict[str, Any]] = field(default_factory=list)
    """Path breakdown data showing user flow distribution."""

    overall_conversion_rate: float = 0.0
    """End-to-end conversion rate (0.0 to 1.0)."""

    metadata: dict[str, Any] = field(default_factory=dict)
    """Additional API metadata from the response."""

    @property
    def df(self) -> pd.DataFrame:
        """Convert steps to DataFrame.

        Returns DataFrame with columns derived from step data structure.
        Conversion is lazy - computed on first access and cached.
        """
        if self._df_cache is not None:
            return self._df_cache

        result_df = pd.DataFrame(self.steps) if self.steps else pd.DataFrame()

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with all flows report fields.
        """
        return {
            "bookmark_id": self.bookmark_id,
            "computed_at": self.computed_at,
            "steps": self.steps,
            "breakdowns": self.breakdowns,
            "overall_conversion_rate": self.overall_conversion_rate,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class FrequencyResult(ResultWithDataFrame):
    """Event frequency distribution (addiction analysis).

    Contains frequency arrays showing how many users performed events
    in N time periods, with lazy DataFrame conversion support.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    event: str | None
    """Filtered event name (None = all events)."""

    from_date: str
    """Query start date (YYYY-MM-DD)."""

    to_date: str
    """Query end date (YYYY-MM-DD)."""

    unit: Literal["day", "week", "month"]
    """Overall time period."""

    addiction_unit: Literal["hour", "day"]
    """Measurement granularity."""

    data: dict[str, list[int]] = field(default_factory=dict)
    """Frequency arrays by date.

    Structure: {date: [count_1, count_2, ...]}
    Example: {"2024-01-01": [100, 50, 25, 10]}

    Each array shows user counts by frequency:
    - Index 0: users active exactly 1 time
    - Index 1: users active exactly 2 times
    - Index N: users active exactly N+1 times
    """

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: date, period_1, period_2, ...

        Each period_N column shows users active in at least N time periods.
        Conversion is lazy - computed on first access and cached.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []
        for date_str, counts in self.data.items():
            row: dict[str, Any] = {"date": date_str}
            for i, count in enumerate(counts, start=1):
                row[f"period_{i}"] = count
            rows.append(row)

        result_df = pd.DataFrame(rows) if rows else pd.DataFrame(columns=["date"])

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "event": self.event,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "unit": self.unit,
            "addiction_unit": self.addiction_unit,
            "data": self.data,
        }


@dataclass(frozen=True)
class NumericBucketResult(ResultWithDataFrame):
    """Events segmented into numeric property ranges.

    Contains time-series data bucketed by automatically determined
    numeric ranges, with lazy DataFrame conversion support.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    event: str
    """Queried event name."""

    from_date: str
    """Query start date (YYYY-MM-DD)."""

    to_date: str
    """Query end date (YYYY-MM-DD)."""

    property_expr: str
    """The 'on' expression used for bucketing."""

    unit: Literal["hour", "day"]
    """Time aggregation unit."""

    series: dict[str, dict[str, int]] = field(default_factory=dict)
    """Bucket data: {range_string: {date: count}}."""

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: date, bucket, count.

        Conversion is lazy - computed on first access and cached.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []
        for bucket, date_counts in self.series.items():
            for date_str, count in date_counts.items():
                rows.append(
                    {
                        "date": date_str,
                        "bucket": bucket,
                        "count": count,
                    }
                )

        result_df = (
            pd.DataFrame(rows)
            if rows
            else pd.DataFrame(columns=["date", "bucket", "count"])
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "event": self.event,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "property_expr": self.property_expr,
            "unit": self.unit,
            "series": self.series,
        }


@dataclass(frozen=True)
class NumericSumResult(ResultWithDataFrame):
    """Sum of numeric property values per time unit.

    Contains daily or hourly sum totals for a numeric property
    with lazy DataFrame conversion support.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    event: str
    """Queried event name."""

    from_date: str
    """Query start date (YYYY-MM-DD)."""

    to_date: str
    """Query end date (YYYY-MM-DD)."""

    property_expr: str
    """The 'on' expression summed."""

    unit: Literal["hour", "day"]
    """Time aggregation unit."""

    results: dict[str, float] = field(default_factory=dict)
    """Sum values: {date: sum}."""

    computed_at: str | None = None
    """Computation timestamp (if provided by API)."""

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: date, sum.

        Conversion is lazy - computed on first access and cached.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = [
            {"date": date_str, "sum": value} for date_str, value in self.results.items()
        ]

        result_df = (
            pd.DataFrame(rows) if rows else pd.DataFrame(columns=["date", "sum"])
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        result: dict[str, Any] = {
            "event": self.event,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "property_expr": self.property_expr,
            "unit": self.unit,
            "results": self.results,
        }
        if self.computed_at is not None:
            result["computed_at"] = self.computed_at
        return result


@dataclass(frozen=True)
class NumericAverageResult(ResultWithDataFrame):
    """Average of numeric property values per time unit.

    Contains daily or hourly average values for a numeric property
    with lazy DataFrame conversion support.

    Inherits from ResultWithDataFrame to provide:
    - Lazy DataFrame caching via _df_cache field
    - Normalized table output via to_table_dict() method
    """

    event: str
    """Queried event name."""

    from_date: str
    """Query start date (YYYY-MM-DD)."""

    to_date: str
    """Query end date (YYYY-MM-DD)."""

    property_expr: str
    """The 'on' expression averaged."""

    unit: Literal["hour", "day"]
    """Time aggregation unit."""

    results: dict[str, float] = field(default_factory=dict)
    """Average values: {date: average}."""

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with columns: date, average.

        Conversion is lazy - computed on first access and cached.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = [
            {"date": date_str, "average": value}
            for date_str, value in self.results.items()
        ]

        result_df = (
            pd.DataFrame(rows) if rows else pd.DataFrame(columns=["date", "average"])
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output."""
        return {
            "event": self.event,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "property_expr": self.property_expr,
            "unit": self.unit,
            "results": self.results,
        }


# Lexicon Schemas Types

EntityType = Literal["event", "profile"]
"""Type alias for Lexicon entity types accepted as input parameters.

Valid input types:
    - event: Standard tracked events
    - profile: User profile properties

Note: The Mixpanel API may return additional entity types in responses
(custom_event, group, lookup, collect_everything_event) which are accepted
but not supported as input filters.
"""


@dataclass(frozen=True)
class LexiconMetadata:
    """Mixpanel-specific metadata for Lexicon schemas and properties.

    Contains platform-specific information about how schemas and properties
    are displayed and organized in the Mixpanel UI.
    """

    source: str | None
    """Origin of the schema definition (e.g., 'api', 'csv', 'ui')."""

    display_name: str | None
    """Human-readable display name in Mixpanel UI."""

    tags: list[str]
    """Categorization tags for organization."""

    hidden: bool
    """Whether hidden from Mixpanel UI."""

    dropped: bool
    """Whether data is dropped/ignored."""

    contacts: list[str]
    """Owner email addresses."""

    team_contacts: list[str]
    """Team ownership labels."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with all metadata fields.
        """
        return {
            "source": self.source,
            "display_name": self.display_name,
            "tags": self.tags,
            "hidden": self.hidden,
            "dropped": self.dropped,
            "contacts": self.contacts,
            "team_contacts": self.team_contacts,
        }


@dataclass(frozen=True)
class LexiconProperty:
    """Schema definition for a single property in a Lexicon schema.

    Describes the type and metadata for an event or profile property.
    """

    type: str
    """JSON Schema type (string, number, boolean, array, object, integer, null)."""

    description: str | None
    """Human-readable description of the property."""

    metadata: LexiconMetadata | None
    """Optional Mixpanel-specific metadata."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with type, and optionally description and metadata.
        """
        result: dict[str, Any] = {"type": self.type}
        if self.description is not None:
            result["description"] = self.description
        if self.metadata is not None:
            result["metadata"] = self.metadata.to_dict()
        return result


@dataclass(frozen=True)
class LexiconDefinition:
    """Full schema definition for an event or profile property in Lexicon.

    Contains the structural definition including description, properties,
    and platform-specific metadata.
    """

    description: str | None
    """Human-readable description of the entity."""

    properties: dict[str, LexiconProperty]
    """Property definitions keyed by property name."""

    metadata: LexiconMetadata | None
    """Optional Mixpanel-specific metadata for the entity."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with properties, and optionally description and metadata.
        """
        result: dict[str, Any] = {
            "properties": {k: v.to_dict() for k, v in self.properties.items()},
        }
        if self.description is not None:
            result["description"] = self.description
        if self.metadata is not None:
            result["metadata"] = self.metadata.to_dict()
        return result


@dataclass(frozen=True)
class LexiconSchema:
    """Complete schema definition from Mixpanel Lexicon.

    Represents a documented event or profile property definition
    from the Mixpanel data dictionary.
    """

    entity_type: str
    """Type of entity (e.g., 'event', 'profile', 'custom_event', 'group', etc.)."""

    name: str
    """Name of the event or profile property."""

    schema_json: LexiconDefinition
    """Full schema definition."""

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with entity_type, name, and schema_json.
        """
        return {
            "entity_type": self.entity_type,
            "name": self.name,
            "schema_json": self.schema_json.to_dict(),
        }


# =============================================================================
# App API Types (OAuth & Workspace Scoping)
# =============================================================================


class PublicWorkspace(BaseModel):
    """A workspace within a Mixpanel project.

    Represents a workspace as returned by the Mixpanel App API
    ``GET /api/app/projects/{pid}/workspaces/public`` endpoint.
    Extra fields from the API response are preserved via ``extra="allow"``.

    Attributes:
        id: Workspace identifier.
        name: Human-readable workspace name.
        project_id: Parent project identifier.
        is_default: Whether this is the default workspace.
        description: Workspace description, if set.
        is_global: Whether workspace is global.
        is_restricted: Whether workspace has restrictions.
        is_visible: Whether workspace is visible.
        created_iso: ISO 8601 creation timestamp.
        creator_name: Name of workspace creator.

    Example:
        ```python
        ws = PublicWorkspace(
            id=1, name="Main", project_id=12345, is_default=True
        )
        assert ws.is_default is True
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Workspace identifier."""

    name: str
    """Human-readable workspace name."""

    project_id: int
    """Parent project identifier."""

    is_default: bool
    """Whether this is the default workspace."""

    description: str | None = None
    """Workspace description, if set."""

    is_global: bool | None = None
    """Whether workspace is global."""

    is_restricted: bool | None = None
    """Whether workspace has restrictions."""

    is_visible: bool | None = None
    """Whether workspace is visible."""

    created_iso: str | None = None
    """ISO 8601 creation timestamp."""

    creator_name: str | None = None
    """Name of workspace creator."""


class CursorPagination(BaseModel):
    """Cursor-based pagination metadata from App API responses.

    Attributes:
        page_size: Number of items per page.
        next_cursor: Cursor for next page, or None if last page.
        previous_cursor: Cursor for previous page.

    Example:
        ```python
        pagination = CursorPagination(page_size=100, next_cursor="abc123")
        assert pagination.next_cursor == "abc123"
        ```
    """

    model_config = ConfigDict(frozen=True)

    page_size: int
    """Number of items per page."""

    next_cursor: str | None = None
    """Cursor for next page (None = last page)."""

    previous_cursor: str | None = None
    """Cursor for previous page."""


class PaginatedResponse(BaseModel, Generic[T]):
    """Paginated App API response wrapper.

    Generic wrapper for paginated responses from the Mixpanel App API.
    Contains the results list, status, and optional pagination metadata.

    Attributes:
        status: Response status (typically "ok").
        results: Page of results.
        pagination: Pagination metadata, or None for single-page responses.

    Example:
        ```python
        response = PaginatedResponse[dict](
            status="ok",
            results=[{"id": 1}],
            pagination=CursorPagination(page_size=100),
        )
        assert len(response.results) == 1
        ```
    """

    model_config = ConfigDict(frozen=True)

    status: str
    """Response status (typically "ok")."""

    results: list[T]
    """Page of results."""

    pagination: CursorPagination | None = None
    """Pagination metadata, or None for single-page responses."""


# =============================================================================
# Dashboard Types (Phase 024)
# =============================================================================


class Dashboard(BaseModel):
    """A Mixpanel dashboard as returned by the App API.

    Represents the full dashboard entity including metadata, permissions,
    and optional layout/content fields. Extra fields from API evolution
    are preserved via ``extra="allow"``.

    Attributes:
        id: Unique dashboard identifier.
        title: Dashboard title.
        description: Dashboard description.
        is_private: Whether the dashboard is private.
        is_restricted: Whether the dashboard has restricted access.
        creator_id: ID of the dashboard creator.
        creator_name: Name of the dashboard creator.
        creator_email: Email of the dashboard creator.
        created: Creation timestamp (lenient parsing).
        modified: Last modification timestamp.
        is_favorited: Whether the current user has favorited this dashboard.
        pinned_date: Date the dashboard was pinned, if any.
        layout_version: Layout version metadata.
        unique_view_count: Number of unique viewers.
        total_view_count: Total view count.
        last_modified_by_id: ID of the last modifier.
        last_modified_by_name: Name of the last modifier.
        last_modified_by_email: Email of the last modifier.
        filters: Dashboard-level filters.
        breakdowns: Dashboard-level breakdowns.
        time_filter: Dashboard-level time filter.
        generation_type: How the dashboard was generated.
        parent_dashboard_id: Parent dashboard ID for nested dashboards.
        child_dashboards: Child dashboard references.
        can_update_basic: Permission flag.
        can_share: Permission flag.
        can_view: Permission flag.
        can_update_restricted: Permission flag.
        can_update_visibility: Permission flag.
        is_superadmin: Whether current user is superadmin.
        allow_staff_override: Whether staff override is allowed.
        can_pin: Whether current user can pin.
        is_shared_with_project: Whether shared with the project.
        creator: Creator identifier string.
        ancestors: Ancestor dashboard references.
        layout: Dashboard layout data.
        contents: Dashboard contents data.
        num_active_public_links: Number of active public links.
        new_content: New content data.
        template_type: Template type if created from a template.

    Example:
        ```python
        dashboard = Dashboard(
            id=1, title="Q1 Metrics", is_private=False,
            is_restricted=False, is_favorited=False,
            can_update_basic=True, can_share=True, can_view=True,
            can_update_restricted=False, can_update_visibility=False,
            is_superadmin=False, allow_staff_override=False,
            can_pin=True, is_shared_with_project=True, ancestors=[],
        )
        assert dashboard.title == "Q1 Metrics"
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Unique dashboard identifier."""

    title: str
    """Dashboard title."""

    description: str | None = None
    """Dashboard description."""

    is_private: bool = False
    """Whether the dashboard is private."""

    is_restricted: bool = False
    """Whether the dashboard has restricted access."""

    creator_id: int | None = None
    """ID of the dashboard creator."""

    creator_name: str | None = None
    """Name of the dashboard creator."""

    creator_email: str | None = None
    """Email of the dashboard creator."""

    created: datetime | None = None
    """Creation timestamp."""

    modified: datetime | None = None
    """Last modification timestamp."""

    is_favorited: bool = False
    """Whether the current user has favorited this dashboard."""

    pinned_date: str | None = None
    """Date the dashboard was pinned, if any."""

    layout_version: Any | None = None
    """Layout version metadata."""

    unique_view_count: int | None = None
    """Number of unique viewers."""

    total_view_count: int | None = None
    """Total view count."""

    last_modified_by_id: int | None = None
    """ID of the last modifier."""

    last_modified_by_name: str | None = None
    """Name of the last modifier."""

    last_modified_by_email: str | None = None
    """Email of the last modifier."""

    filters: list[Any] | None = None
    """Dashboard-level filters."""

    breakdowns: list[Any] | None = None
    """Dashboard-level breakdowns."""

    time_filter: Any | None = None
    """Dashboard-level time filter."""

    generation_type: str | None = None
    """How the dashboard was generated."""

    parent_dashboard_id: int | None = None
    """Parent dashboard ID for nested dashboards."""

    child_dashboards: list[Any] | None = None
    """Child dashboard references."""

    can_update_basic: bool = False
    """Permission: can update basic fields."""

    can_share: bool = False
    """Permission: can share."""

    can_view: bool = False
    """Permission: can view."""

    can_update_restricted: bool = False
    """Permission: can update restricted fields."""

    can_update_visibility: bool = False
    """Permission: can update visibility."""

    is_superadmin: bool = False
    """Whether current user is superadmin."""

    allow_staff_override: bool = False
    """Whether staff override is allowed."""

    can_pin: bool = False
    """Whether current user can pin."""

    is_shared_with_project: bool = False
    """Whether shared with the project."""

    creator: str | None = None
    """Creator identifier string."""

    ancestors: list[Any] = Field(default_factory=list)
    """Ancestor dashboard references."""

    layout: Any | None = None
    """Dashboard layout data."""

    contents: Any | None = None
    """Dashboard contents data."""

    num_active_public_links: int | None = None
    """Number of active public links."""

    new_content: Any | None = None
    """New content data."""

    template_type: str | None = None
    """Template type if created from a template."""


class DashboardRowContent(BaseModel):
    """A single content item within a dashboard row.

    Attributes:
        content_type: Type of content — ``"text"`` or ``"report"``.
        content_params: Parameters for the content. Shape depends on
            ``content_type``:

            - **text**: ``{"markdown": "<h2>Title</h2><p>Description</p>"}``
            - **report**: ``{"bookmark": {"name": "...", "type": "insights",
              "params": json.dumps(result.params)}}``

    Example:
        ```python
        # Text card
        DashboardRowContent(
            content_type="text",
            content_params={"markdown": "<h2>Overview</h2>"},
        )

        # Report (inline bookmark)
        DashboardRowContent(
            content_type="report",
            content_params={
                "bookmark": {
                    "name": "DAU (90d)",
                    "type": "insights",
                    "params": json.dumps(result.params),
                }
            },
        )
        ```
    """

    content_type: Literal["text", "report"]
    """Type of content: ``"text"`` for text cards, ``"report"`` for reports."""

    content_params: dict[str, Any]
    """Content parameters. Shape depends on ``content_type``."""


class DashboardRow(BaseModel):
    """A row of content items for a dashboard.

    Each row can contain 1-4 content items. Items in the same row share the
    row and have their widths auto-distributed (12-column grid).

    Attributes:
        contents: List of content items in this row (max 4).

    Example:
        ```python
        # Row with 3 KPI cards (auto-distributed to width 4 each)
        DashboardRow(contents=[
            DashboardRowContent(content_type="report", content_params={
                "bookmark": {"name": "DAU", "type": "insights",
                             "params": json.dumps(dau.params)}}),
            DashboardRowContent(content_type="report", content_params={
                "bookmark": {"name": "Signups", "type": "insights",
                             "params": json.dumps(signups.params)}}),
            DashboardRowContent(content_type="report", content_params={
                "bookmark": {"name": "Purchases", "type": "insights",
                             "params": json.dumps(purchases.params)}}),
        ])
        ```
    """

    contents: list[DashboardRowContent]
    """Content items in this row (max 4)."""


class CreateDashboardParams(BaseModel):
    """Parameters for creating a new dashboard.

    Attributes:
        title: Dashboard title (required).
        description: Dashboard description.
        is_private: Whether the dashboard should be private.
        is_restricted: Whether the dashboard should have restricted access.
        filters: Dashboard-level filters.
        breakdowns: Dashboard-level breakdowns.
        time_filter: Dashboard-level time filter.
        duplicate: ID of dashboard to duplicate.
        rows: Initial dashboard content with layout. Each row contains 1-4
            content items (text cards or reports). Items in the same row are
            placed side-by-side with auto-distributed widths. This is the
            recommended way to create dashboards with proper layout — adding
            content after creation via ``update_dashboard()`` places each item
            in its own full-width row, and layout restructuring (merging items
            into shared rows) is not supported via PATCH.

    Example:
        ```python
        import json

        params = CreateDashboardParams(
            title="Product Health",
            rows=[
                DashboardRow(contents=[
                    DashboardRowContent(
                        content_type="text",
                        content_params={"markdown": "<h2>Overview</h2>"},
                    ),
                ]),
                DashboardRow(contents=[
                    DashboardRowContent(
                        content_type="report",
                        content_params={"bookmark": {
                            "name": "DAU", "type": "insights",
                            "params": json.dumps(dau_result.params),
                        }},
                    ),
                    DashboardRowContent(
                        content_type="report",
                        content_params={"bookmark": {
                            "name": "Signups", "type": "insights",
                            "params": json.dumps(signup_result.params),
                        }},
                    ),
                ]),
            ],
        )
        ```
    """

    title: str
    """Dashboard title (required)."""

    description: str | None = None
    """Dashboard description."""

    is_private: bool | None = None
    """Whether the dashboard should be private."""

    is_restricted: bool | None = None
    """Whether the dashboard should have restricted access."""

    filters: list[Any] | None = None
    """Dashboard-level filters."""

    breakdowns: list[Any] | None = None
    """Dashboard-level breakdowns."""

    time_filter: Any | None = None
    """Dashboard-level time filter."""

    duplicate: int | None = None
    """ID of dashboard to duplicate."""

    rows: list[DashboardRow] | None = None
    """Initial content rows with layout. Each row has 1-4 content items."""


class UpdateDashboardParams(BaseModel):
    """Parameters for updating an existing dashboard.

    All fields are optional — only provided fields are sent to the API.

    Attributes:
        title: New dashboard title.
        description: New dashboard description.
        is_private: New privacy setting.
        is_restricted: New restriction setting.
        filters: New dashboard-level filters.
        breakdowns: New dashboard-level breakdowns.
        time_filter: New dashboard-level time filter.
        layout: New dashboard layout data.
        content: New dashboard content data.

    Example:
        ```python
        params = UpdateDashboardParams(title="Q1 Metrics v2")
        data = params.model_dump(exclude_none=True)
        # {"title": "Q1 Metrics v2"}
        ```
    """

    title: str | None = None
    """New dashboard title."""

    description: str | None = None
    """New dashboard description."""

    is_private: bool | None = None
    """New privacy setting."""

    is_restricted: bool | None = None
    """New restriction setting."""

    filters: list[Any] | None = None
    """New dashboard-level filters."""

    breakdowns: list[Any] | None = None
    """New dashboard-level breakdowns."""

    time_filter: Any | None = None
    """New dashboard-level time filter."""

    layout: Any | None = None
    """New dashboard layout data."""

    content: Any | None = None
    """New dashboard content data."""


# =============================================================================
# Blueprint Types (Phase 024)
# =============================================================================


class BlueprintTemplate(BaseModel):
    """A dashboard blueprint template.

    Attributes:
        title_key: Template title key.
        description_key: Template description key.
        alternative_description_key: Alternative description key.
        number_of_reports: Number of reports in the template.

    Example:
        ```python
        template = BlueprintTemplate(
            title_key="onboarding", description_key="Get started"
        )
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    title_key: str
    """Template title key."""

    description_key: str
    """Template description key."""

    alternative_description_key: str | None = None
    """Alternative description key."""

    number_of_reports: int | None = None
    """Number of reports in the template."""


class BlueprintConfig(BaseModel):
    """Configuration for a dashboard blueprint.

    Attributes:
        variables: Template variable mappings.

    Example:
        ```python
        config = BlueprintConfig(variables={"event": "Signup"})
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    variables: dict[str, str]
    """Template variable mappings."""


class BlueprintCard(BaseModel):
    """A card in a blueprint dashboard.

    Attributes:
        card_type: Card type (serialized as ``"type"``).
        text_card_id: Text card ID, if applicable.
        bookmark_id: Bookmark ID, if applicable.
        markdown: Markdown content for text cards.
        name: Card name.
        params: Card parameters.

    Example:
        ```python
        card = BlueprintCard(card_type="report", bookmark_id=123)
        data = card.model_dump(by_alias=True, exclude_none=True)
        # {"type": "report", "bookmark_id": 123}
        ```
    """

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    card_type: str = Field(alias="type")
    """Card type (serialized as ``"type"``)."""

    text_card_id: int | None = None
    """Text card ID, if applicable."""

    bookmark_id: int | None = None
    """Bookmark ID, if applicable."""

    markdown: str | None = None
    """Markdown content for text cards."""

    name: str | None = None
    """Card name."""

    params: dict[str, Any] | None = None
    """Card parameters."""


class BlueprintFinishParams(BaseModel):
    """Parameters for finalizing a blueprint dashboard.

    Attributes:
        dashboard_id: ID of the blueprint dashboard to finalize.
        cards: List of cards to include.

    Example:
        ```python
        params = BlueprintFinishParams(
            dashboard_id=1,
            cards=[BlueprintCard(card_type="report", bookmark_id=123)],
        )
        ```
    """

    dashboard_id: int
    """ID of the blueprint dashboard to finalize."""

    cards: list[BlueprintCard]
    """List of cards to include."""


class RcaSourceData(BaseModel):
    """Source data for RCA dashboard creation.

    Attributes:
        source_type: Source type (serialized as ``"type"``).
        date: Date string.
        metric_source: Whether this is a metric source.

    Example:
        ```python
        data = RcaSourceData(source_type="anomaly", date="2025-01-01")
        dumped = data.model_dump(by_alias=True, exclude_none=True)
        # {"type": "anomaly", "date": "2025-01-01"}
        ```
    """

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    source_type: str = Field(alias="type")
    """Source type (serialized as ``"type"``)."""

    date: str | None = None
    """Date string."""

    metric_source: bool | None = None
    """Whether this is a metric source."""


class CreateRcaDashboardParams(BaseModel):
    """Parameters for creating an RCA dashboard.

    Attributes:
        rca_source_id: Source ID for RCA analysis.
        rca_source_data: Source data configuration.

    Example:
        ```python
        params = CreateRcaDashboardParams(
            rca_source_id=42,
            rca_source_data=RcaSourceData(source_type="anomaly"),
        )
        ```
    """

    rca_source_id: int
    """Source ID for RCA analysis."""

    rca_source_data: RcaSourceData
    """Source data configuration."""


class UpdateReportLinkParams(BaseModel):
    """Parameters for updating a report link on a dashboard.

    Attributes:
        link_type: Link type (serialized as ``"type"``).

    Example:
        ```python
        params = UpdateReportLinkParams(link_type="embedded")
        data = params.model_dump(by_alias=True, exclude_none=True)
        # {"type": "embedded"}
        ```
    """

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    link_type: str = Field(alias="type")
    """Link type (serialized as ``"type"``)."""


class UpdateTextCardParams(BaseModel):
    """Parameters for updating a text card on a dashboard.

    Attributes:
        markdown: Markdown content for the text card.

    Example:
        ```python
        params = UpdateTextCardParams(markdown="# Hello")
        ```
    """

    model_config = ConfigDict(extra="allow")

    markdown: str | None = None
    """Markdown content for the text card."""


# =============================================================================
# Bookmark/Report Types (Phase 024)
# =============================================================================


# Mirrors `get_root_model_for_bookmark_type` dispatch in
# `mixpanel_headless._internal.bookmark_schema`. Pydantic rejects construction
# with any other value, catching typos like "insightz" at the API surface.
BookmarkTypeLiteral = Literal["insights", "funnels", "retention", "flows", "user"]
"""Valid bookmark/report types accepted by the Mixpanel v2 API."""


class BookmarkMetadata(BaseModel):
    """Metadata associated with a bookmark/report.

    Contains optional display and calculation settings that vary by
    bookmark type (insights, funnels, retention, etc.).

    Attributes:
        table_display_mode: Table display mode setting.
        compare_enabled: Whether comparison is enabled.
        compare_filters: Comparison filter settings.
        retention_calculation_type: Retention calculation method.
        event_name: Associated event name.
        funnel_conversion_window: Funnel conversion window in days.
        funnel_breakdown_limit: Maximum funnel breakdown count.

    Example:
        ```python
        meta = BookmarkMetadata(
            table_display_mode="linear",
            compare_enabled=True,
        )
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    table_display_mode: str | None = None
    """Table display mode setting."""

    compare_enabled: bool | None = None
    """Whether comparison is enabled."""

    compare_filters: list[Any] | None = None
    """Comparison filter settings."""

    retention_calculation_type: str | None = None
    """Retention calculation method."""

    event_name: str | None = None
    """Associated event name."""

    funnel_conversion_window: int | None = None
    """Funnel conversion window in days."""

    funnel_breakdown_limit: int | None = None
    """Maximum funnel breakdown count."""


class Bookmark(BaseModel):
    """A Mixpanel bookmark (saved report) as returned by the App API.

    Represents the full bookmark entity including query parameters,
    metadata, and permissions. The ``bookmark_type`` field is aliased
    from ``"type"`` in the API response.

    Attributes:
        id: Unique bookmark identifier.
        project_id: Parent project identifier.
        name: Bookmark name.
        bookmark_type: Report type (aliased from ``"type"``).
        description: Bookmark description.
        icon: Bookmark icon.
        params: Query parameters (JSON value defining the report).
        dashboard_id: Associated dashboard ID.
        include_in_dashboard: Whether included in dashboard.
        is_default: Whether this is a default bookmark.
        creator_id: ID of the creator.
        creator_name: Name of the creator.
        creator_email: Email of the creator.
        created: Creation timestamp.
        modified: Last modification timestamp.
        last_modified_by_id: ID of the last modifier.
        last_modified_by_name: Name of the last modifier.
        last_modified_by_email: Email of the last modifier.
        metadata: Report-specific metadata.
        is_visibility_restricted: Visibility restriction flag.
        is_modification_restricted: Modification restriction flag.
        can_update_basic: Permission flag.
        can_view: Permission flag.
        can_share: Permission flag.
        generation_type: How the bookmark was generated.
        original_type: Original report type before conversion.
        unique_view_count: Number of unique viewers.
        total_view_count: Total view count.

    Example:
        ```python
        bookmark = Bookmark(
            id=1, name="Signup Funnel", bookmark_type="funnels",
            params={"events": [{"event": "Signup"}]},
        )
        assert bookmark.bookmark_type == "funnels"
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow", populate_by_name=True)

    id: int
    """Unique bookmark identifier."""

    project_id: int | None = None
    """Parent project identifier."""

    name: str
    """Bookmark name."""

    bookmark_type: str = Field(alias="type")
    """Report type (aliased from ``"type"``)."""

    description: str | None = None
    """Bookmark description."""

    icon: str | None = None
    """Bookmark icon."""

    params: dict[str, Any] | None = None
    """Query parameters (JSON value defining the report)."""

    dashboard_id: int | None = None
    """Associated dashboard ID."""

    include_in_dashboard: bool | None = None
    """Whether included in dashboard."""

    is_default: bool | None = None
    """Whether this is a default bookmark."""

    creator_id: int | None = None
    """ID of the creator."""

    creator_name: str | None = None
    """Name of the creator."""

    creator_email: str | None = None
    """Email of the creator."""

    created: datetime | None = None
    """Creation timestamp."""

    modified: datetime | None = None
    """Last modification timestamp."""

    last_modified_by_id: int | None = None
    """ID of the last modifier."""

    last_modified_by_name: str | None = None
    """Name of the last modifier."""

    last_modified_by_email: str | None = None
    """Email of the last modifier."""

    metadata: BookmarkMetadata | None = None
    """Report-specific metadata."""

    is_visibility_restricted: bool | None = None
    """Visibility restriction flag."""

    is_modification_restricted: bool | None = None
    """Modification restriction flag."""

    can_update_basic: bool | None = None
    """Permission: can update basic fields."""

    can_view: bool | None = None
    """Permission: can view."""

    can_share: bool | None = None
    """Permission: can share."""

    generation_type: str | None = None
    """How the bookmark was generated."""

    original_type: str | None = None
    """Original report type before conversion."""

    unique_view_count: int | None = None
    """Number of unique viewers."""

    total_view_count: int | None = None
    """Total view count."""


class CreateBookmarkParams(BaseModel):
    """Parameters for creating a new bookmark/report.

    Attributes:
        name: Bookmark name (required).
        bookmark_type: Report type (required, serialized as ``"type"``).
        params: Query parameters (required).
        description: Bookmark description.
        icon: Bookmark icon.
        dashboard_id: Dashboard to associate with.  Required by
            ``Workspace.create_bookmark()`` — the Mixpanel v2 API
            requires every bookmark to belong to a dashboard.
        is_visibility_restricted: Visibility restriction flag.
        is_modification_restricted: Modification restriction flag.

    Example:
        ```python
        params = CreateBookmarkParams(
            name="Signup Funnel",
            bookmark_type="funnels",
            params={"events": [{"event": "Signup"}]},
            dashboard_id=12345,
        )
        data = params.model_dump(by_alias=True, exclude_none=True)
        ```
    """

    model_config = ConfigDict(populate_by_name=True)

    name: str
    """Bookmark name (required)."""

    bookmark_type: BookmarkTypeLiteral = Field(alias="type")
    """Report type (required, serialized as ``"type"``).

    Pydantic-validated against the canonical set on construction —
    typos like ``"insightz"`` are rejected before any API call.
    """

    params: dict[str, Any]
    """Query parameters (required)."""

    description: str | None = None
    """Bookmark description."""

    icon: str | None = None
    """Bookmark icon."""

    dashboard_id: int | None = None
    """Dashboard to associate with."""

    is_visibility_restricted: bool | None = None
    """Visibility restriction flag."""

    is_modification_restricted: bool | None = None
    """Modification restriction flag."""


class UpdateBookmarkParams(BaseModel):
    """Parameters for updating an existing bookmark/report.

    All fields are optional — only provided fields are sent to the API.

    Attributes:
        name: New bookmark name.
        params: New query parameters.
        description: New bookmark description.
        icon: New bookmark icon.
        dashboard_id: New associated dashboard ID.
        is_visibility_restricted: New visibility restriction.
        is_modification_restricted: New modification restriction.
        deleted: Soft-delete flag.

    Example:
        ```python
        params = UpdateBookmarkParams(name="Updated Funnel")
        data = params.model_dump(exclude_none=True)
        # {"name": "Updated Funnel"}
        ```
    """

    name: str | None = None
    """New bookmark name."""

    params: dict[str, Any] | None = None
    """New query parameters."""

    description: str | None = None
    """New bookmark description."""

    icon: str | None = None
    """New bookmark icon."""

    dashboard_id: int | None = None
    """New associated dashboard ID."""

    is_visibility_restricted: bool | None = None
    """New visibility restriction."""

    is_modification_restricted: bool | None = None
    """New modification restriction."""

    deleted: bool | None = None
    """Soft-delete flag."""


class BulkUpdateBookmarkEntry(BaseModel):
    """Entry for bulk-updating bookmarks.

    Attributes:
        id: Bookmark ID to update (required).
        name: New bookmark name.
        params: New query parameters.
        description: New bookmark description.
        icon: New bookmark icon.
        is_visibility_restricted: New visibility restriction.
        is_modification_restricted: New modification restriction.

    Example:
        ```python
        entry = BulkUpdateBookmarkEntry(id=123, name="Renamed")
        ```
    """

    id: int
    """Bookmark ID to update (required)."""

    name: str | None = None
    """New bookmark name."""

    params: dict[str, Any] | None = None
    """New query parameters."""

    description: str | None = None
    """New bookmark description."""

    icon: str | None = None
    """New bookmark icon."""

    is_visibility_restricted: bool | None = None
    """New visibility restriction."""

    is_modification_restricted: bool | None = None
    """New modification restriction."""


class BookmarkHistoryPagination(BaseModel):
    """Pagination metadata for bookmark history responses.

    Attributes:
        next_cursor: Cursor for next page.
        previous_cursor: Cursor for previous page.
        page_size: Number of items per page.

    Example:
        ```python
        pagination = BookmarkHistoryPagination(page_size=20)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    next_cursor: str | None = None
    """Cursor for next page."""

    previous_cursor: str | None = None
    """Cursor for previous page."""

    page_size: int = 0
    """Number of items per page."""


class BookmarkHistoryResponse(BaseModel):
    """Response from the bookmark history endpoint.

    Attributes:
        results: List of history entries.
        pagination: Pagination metadata.

    Example:
        ```python
        response = BookmarkHistoryResponse(results=[{"action": "created"}])
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    results: list[Any] = Field(default_factory=list)
    """List of history entries."""

    pagination: BookmarkHistoryPagination | None = None
    """Pagination metadata."""


# =============================================================================
# Cohort Types (Phase 024)
# =============================================================================


class CohortCreator(BaseModel):
    """Creator information for a cohort.

    The App API uses the same ``{id, name, email}`` user shape on saved
    metrics and saved behaviors, so :class:`SavedMetric` and
    :class:`SavedBehavior` reuse this model for ``created_by``,
    ``owned_by``, and ``last_verified_by``.

    Attributes:
        id: Creator user ID.
        name: Creator name.
        email: Creator email.

    Example:
        ```python
        creator = CohortCreator(id=1, name="Alice", email="alice@example.com")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int | None = None
    """Creator user ID."""

    name: str | None = None
    """Creator name."""

    email: str | None = None
    """Creator email."""


class Cohort(BaseModel):
    """A Mixpanel cohort as returned by the App API.

    Represents the full cohort entity with definition, metadata, and
    cross-references. Extra fields from API evolution are preserved
    via ``extra="allow"``.

    Attributes:
        id: Unique cohort identifier.
        name: Cohort name.
        description: Cohort description.
        count: Number of users in the cohort.
        is_visible: Whether the cohort is visible.
        is_locked: Whether the cohort is locked.
        data_group_id: Data group identifier.
        last_edited: Last edited timestamp string.
        created_by: Creator information.
        referenced_by: IDs of entities referencing this cohort.
        verified: Whether the cohort is verified.
        last_queried: Last queried timestamp string.
        referenced_directly_by: IDs of entities directly referencing this cohort.
        active_integrations: Active integration IDs.

    Example:
        ```python
        cohort = Cohort(id=1, name="Power Users")
        assert cohort.name == "Power Users"
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Unique cohort identifier."""

    name: str
    """Cohort name."""

    description: str | None = None
    """Cohort description."""

    count: int | None = None
    """Number of users in the cohort."""

    is_visible: bool | None = None
    """Whether the cohort is visible."""

    is_locked: bool | None = None
    """Whether the cohort is locked."""

    data_group_id: str | None = None
    """Data group identifier."""

    last_edited: str | None = None
    """Last edited timestamp string."""

    created_by: CohortCreator | None = None
    """Creator information."""

    referenced_by: list[int] | None = None
    """IDs of entities referencing this cohort."""

    verified: bool = False
    """Whether the cohort is verified."""

    last_queried: str | None = None
    """Last queried timestamp string."""

    referenced_directly_by: list[int] = Field(default_factory=list)
    """IDs of entities directly referencing this cohort."""

    active_integrations: list[int] = Field(default_factory=list)
    """Active integration IDs."""


class _DefinitionFlatteningModel(BaseModel):
    """Base model that flattens a ``definition`` dict into the top-level payload.

    Subclasses must declare a ``definition: dict[str, Any] | None`` field.
    During serialization, the definition's keys are merged into the
    top-level dict and the ``definition`` key is removed.
    """

    definition: dict[str, Any] | None = None
    """Definition dict (flattened into payload during serialization)."""

    def model_dump(self, **kwargs: Any) -> dict[str, Any]:
        """Serialize with ``definition`` flattened into the top level.

        Args:
            **kwargs: Keyword arguments passed to ``BaseModel.model_dump()``.

        Returns:
            Dict with ``definition`` fields merged into the top level.
        """
        data = super().model_dump(**kwargs)
        definition = data.pop("definition", None)
        if definition:
            data.update(definition)
        return data


class CreateCohortParams(_DefinitionFlatteningModel):
    """Parameters for creating a new cohort.

    The ``definition`` dict is flattened into the top-level JSON payload
    at serialization time — its keys become top-level fields in the request body.

    Attributes:
        name: Cohort name (required).
        description: Cohort description.
        data_group_id: Data group identifier.
        is_locked: Whether the cohort should be locked.
        is_visible: Whether the cohort should be visible.
        deleted: Soft-delete flag.

    Example:
        ```python
        params = CreateCohortParams(name="Power Users")
        data = params.model_dump(exclude_none=True)
        # {"name": "Power Users"}
        ```
    """

    name: str
    """Cohort name (required)."""

    description: str | None = None
    """Cohort description."""

    data_group_id: str | None = None
    """Data group identifier."""

    is_locked: bool | None = None
    """Whether the cohort should be locked."""

    is_visible: bool | None = None
    """Whether the cohort should be visible."""

    deleted: bool | None = None
    """Soft-delete flag."""


class UpdateCohortParams(_DefinitionFlatteningModel):
    """Parameters for updating an existing cohort.

    All fields are optional — only provided fields are sent to the API.
    The ``definition`` dict is flattened into the payload.

    Attributes:
        name: New cohort name.
        description: New cohort description.
        data_group_id: New data group identifier.
        is_locked: New lock setting.
        is_visible: New visibility setting.
        deleted: Soft-delete flag.

    Example:
        ```python
        params = UpdateCohortParams(name="Updated Cohort")
        data = params.model_dump(exclude_none=True)
        # {"name": "Updated Cohort"}
        ```
    """

    name: str | None = None
    """New cohort name."""

    description: str | None = None
    """New cohort description."""

    data_group_id: str | None = None
    """New data group identifier."""

    is_locked: bool | None = None
    """New lock setting."""

    is_visible: bool | None = None
    """New visibility setting."""

    deleted: bool | None = None
    """Soft-delete flag."""


class BulkUpdateCohortEntry(_DefinitionFlatteningModel):
    """Entry for bulk-updating cohorts.

    Attributes:
        id: Cohort ID to update (required).
        name: New cohort name.
        description: New cohort description.

    Example:
        ```python
        entry = BulkUpdateCohortEntry(id=1, name="Renamed")
        ```
    """

    id: int
    """Cohort ID to update (required)."""

    name: str | None = None
    """New cohort name."""

    description: str | None = None
    """New cohort description."""


# =============================================================================
# Feature Flag & Experiment Types (Phase 025)
# =============================================================================


class FeatureFlagStatus(str, Enum):
    """Lifecycle state of a feature flag.

    Attributes:
        ENABLED: Flag is active and serving variants.
        DISABLED: Flag is inactive (default state).
        ARCHIVED: Flag is soft-deleted, excluded from default listings.

    Example:
        ```python
        status = FeatureFlagStatus.ENABLED
        assert status.value == "enabled"
        ```
    """

    ENABLED = "enabled"
    DISABLED = "disabled"
    ARCHIVED = "archived"


class ServingMethod(str, Enum):
    """Controls how flag values are delivered to clients.

    Attributes:
        CLIENT: Client-side evaluation (default).
        SERVER: Server-side evaluation only.
        REMOTE_OR_LOCAL: Remote preferred, local fallback.
        REMOTE_ONLY: Remote evaluation only.

    Example:
        ```python
        method = ServingMethod.CLIENT
        assert method.value == "client"
        ```
    """

    CLIENT = "client"
    SERVER = "server"
    REMOTE_OR_LOCAL = "remote_or_local"
    REMOTE_ONLY = "remote_only"


class FlagContractStatus(str, Enum):
    """Account-level flag contract status.

    Attributes:
        ACTIVE: Active contract.
        GRACE_PERIOD: Contract in grace period.
        EXPIRED: Contract expired.

    Example:
        ```python
        status = FlagContractStatus.ACTIVE
        assert status.value == "active"
        ```
    """

    ACTIVE = "active"
    GRACE_PERIOD = "grace_period"
    EXPIRED = "expired"


class ExperimentStatus(str, Enum):
    """Lifecycle state of an experiment.

    State transitions: ``draft`` → ``active`` (launch) → ``concluded``
    (conclude) → ``success`` | ``fail`` (decide).

    Attributes:
        DRAFT: Experiment created but not started.
        ACTIVE: Experiment running, collecting data.
        CONCLUDED: Experiment stopped, awaiting decision.
        SUCCESS: Experiment decided as successful.
        FAIL: Experiment decided as failed.

    Example:
        ```python
        status = ExperimentStatus.DRAFT
        assert status.value == "draft"
        ```
    """

    DRAFT = "draft"
    ACTIVE = "active"
    CONCLUDED = "concluded"
    SUCCESS = "success"
    FAIL = "fail"


class ExperimentCreator(BaseModel):
    """Creator metadata for an experiment.

    Attributes:
        id: Creator's user ID.
        first_name: Creator's first name.
        last_name: Creator's last name.

    Example:
        ```python
        creator = ExperimentCreator(id=1, first_name="Alice", last_name="Smith")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int | None = None
    """Creator's user ID."""

    first_name: str | None = None
    """Creator's first name."""

    last_name: str | None = None
    """Creator's last name."""


class FeatureFlag(BaseModel):
    """A Mixpanel feature flag as returned by the App API.

    Represents the full feature flag entity including configuration,
    metadata, and permissions. Extra fields from API evolution are
    preserved via ``extra="allow"``.

    Attributes:
        id: Unique identifier (UUID).
        project_id: Project this flag belongs to.
        name: Human-readable name.
        key: Machine-readable key (unique per project).
        description: Optional description.
        status: Current lifecycle status.
        tags: Tags for organization.
        experiment_id: Linked experiment ID if flag backs an experiment.
        context: Flag context identifier.
        data_group_id: Data group identifier.
        serving_method: How flag values are delivered.
        ruleset: Variants, rollout rules, and test overrides.
        hash_salt: Salt for deterministic variant assignment.
        workspace_id: Workspace this flag belongs to.
        content_type: Content type identifier.
        created: ISO 8601 creation timestamp.
        modified: ISO 8601 last-modified timestamp.
        enabled_at: Timestamp when flag was last enabled.
        deleted: Timestamp when flag was deleted.
        creator_id: Creator's user ID.
        creator_name: Creator's display name.
        creator_email: Creator's email.
        last_modified_by_id: Last modifier's user ID.
        last_modified_by_name: Last modifier's display name.
        last_modified_by_email: Last modifier's email.
        is_favorited: Whether current user has favorited.
        pinned_date: Date flag was pinned.
        can_edit: Permission: can current user edit.

    Example:
        ```python
        flag = FeatureFlag(
            id="abc-123",
            project_id=12345,
            name="Dark Mode",
            key="dark_mode",
            status=FeatureFlagStatus.DISABLED,
            context="default",
            serving_method=ServingMethod.CLIENT,
            ruleset={"variants": []},
            created="2026-01-01T00:00:00Z",
            modified="2026-01-01T00:00:00Z",
        )
        assert flag.key == "dark_mode"
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow", populate_by_name=True)

    id: str
    """Unique identifier (UUID)."""

    project_id: int
    """Project this flag belongs to."""

    name: str
    """Human-readable name."""

    key: str
    """Machine-readable key (unique per project)."""

    description: str | None = None
    """Optional description."""

    status: FeatureFlagStatus = FeatureFlagStatus.DISABLED
    """Current lifecycle status."""

    tags: list[str] = Field(default_factory=list)
    """Tags for organization."""

    experiment_id: str | None = None
    """Linked experiment ID if flag backs an experiment."""

    context: str = ""
    """Flag context identifier."""

    data_group_id: str | None = None
    """Data group identifier."""

    serving_method: ServingMethod = ServingMethod.CLIENT
    """How flag values are delivered."""

    ruleset: dict[str, Any] = Field(default_factory=dict)
    """Variants, rollout rules, and test overrides."""

    hash_salt: str | None = None
    """Salt for deterministic variant assignment."""

    workspace_id: int | None = None
    """Workspace this flag belongs to."""

    content_type: str | None = None
    """Content type identifier."""

    created: str = ""
    """ISO 8601 creation timestamp."""

    modified: str = ""
    """ISO 8601 last-modified timestamp."""

    enabled_at: str | None = None
    """Timestamp when flag was last enabled."""

    deleted: str | None = None
    """Timestamp when flag was deleted."""

    creator_id: int | None = None
    """Creator's user ID."""

    creator_name: str | None = None
    """Creator's display name."""

    creator_email: str | None = None
    """Creator's email."""

    last_modified_by_id: int | None = None
    """Last modifier's user ID."""

    last_modified_by_name: str | None = None
    """Last modifier's display name."""

    last_modified_by_email: str | None = None
    """Last modifier's email."""

    is_favorited: bool | None = None
    """Whether current user has favorited."""

    pinned_date: str | None = None
    """Date flag was pinned."""

    can_edit: bool = False
    """Permission: can current user edit."""


class CreateFeatureFlagParams(BaseModel):
    """Parameters for creating a new feature flag.

    The Mixpanel API requires ``name``, ``key``, ``context``,
    ``serving_method``, ``tags``, and ``ruleset`` (with ``variants``
    and ``rollout`` sub-fields). Sensible defaults are provided for
    the non-obvious required fields so that minimal usage works::

        CreateFeatureFlagParams(name="Dark Mode", key="dark_mode")

    Attributes:
        name: Flag name (required).
        key: Unique machine-readable key (required).
        description: Optional description.
        status: Initial status (defaults to disabled).
        tags: Tags for organization (required by API, defaults to empty list).
        context: Flag context identifier (required by API, defaults
            to ``"distinct_id"``).
        serving_method: How flag values are delivered (required by API,
            defaults to ``ServingMethod.CLIENT``).
        ruleset: Ruleset with ``variants`` and ``rollout`` keys
            (required by API, defaults to a simple On/Off toggle).

    Example:
        ```python
        params = CreateFeatureFlagParams(name="Dark Mode", key="dark_mode")
        data = params.model_dump(exclude_none=True)
        ```
    """

    name: str
    """Flag name (required)."""

    key: str
    """Unique machine-readable key (required)."""

    description: str | None = None
    """Optional description."""

    status: FeatureFlagStatus | None = None
    """Initial status (defaults to disabled)."""

    tags: list[str] = Field(default_factory=list)
    """Tags for organization (required by API, defaults to empty list)."""

    context: str = "distinct_id"
    """Flag context identifier (required by API)."""

    serving_method: ServingMethod = ServingMethod.CLIENT
    """How flag values are delivered (required by API)."""

    ruleset: dict[str, Any] = Field(
        default_factory=lambda: {
            "variants": [
                {
                    "key": "On",
                    "value": True,
                    "is_control": False,
                    "split": 1.0,
                    "is_sticky": False,
                },
                {
                    "key": "Off",
                    "value": False,
                    "is_control": True,
                    "split": 0.0,
                    "is_sticky": False,
                },
            ],
            "rollout": [],
        }
    )
    """Ruleset with variants and rollout (required by API)."""


class UpdateFeatureFlagParams(BaseModel):
    """Parameters for updating an existing feature flag (PUT semantics).

    All required fields must always be provided since this performs a
    full replacement, not a partial update. The API requires ``tags``,
    ``context``, and ``serving_method`` in addition to ``name``, ``key``,
    ``status``, and ``ruleset``.

    Attributes:
        name: Flag name (required).
        key: Unique key (required).
        status: Target status (required).
        ruleset: Complete ruleset — replaces existing (required).
        description: Optional description.
        tags: Tags for organization (required by API, defaults to empty list).
        context: Flag context identifier (required by API, defaults
            to ``"distinct_id"``).
        serving_method: How flag values are delivered (required by API,
            defaults to ``ServingMethod.CLIENT``).

    Example:
        ```python
        params = UpdateFeatureFlagParams(
            name="Dark Mode",
            key="dark_mode",
            status=FeatureFlagStatus.ENABLED,
            ruleset={"variants": [], "rollout": []},
        )
        ```
    """

    name: str
    """Flag name (required)."""

    key: str
    """Unique key (required)."""

    status: FeatureFlagStatus
    """Target status (required)."""

    ruleset: dict[str, Any]
    """Complete ruleset — replaces existing (required)."""

    description: str | None = None
    """Optional description."""

    tags: list[str] = Field(default_factory=list)
    """Tags for organization (required by API, defaults to empty list)."""

    context: str = "distinct_id"
    """Flag context identifier (required by API)."""

    serving_method: ServingMethod = ServingMethod.CLIENT
    """How flag values are delivered (required by API)."""


class SetTestUsersParams(BaseModel):
    """Parameters for setting test user variant overrides on a flag.

    Attributes:
        users: Mapping of variant keys to user distinct IDs.

    Example:
        ```python
        params = SetTestUsersParams(users={"on": "user-1", "off": "user-2"})
        ```
    """

    users: dict[str, str]
    """Mapping of variant keys to user distinct IDs."""


class FlagHistoryParams(BaseModel):
    """Parameters for querying feature flag change history.

    Attributes:
        page: Pagination cursor.
        page_size: Results per page.

    Example:
        ```python
        params = FlagHistoryParams(page_size=50)
        ```
    """

    page: str | None = None
    """Pagination cursor."""

    page_size: int | None = None
    """Results per page."""


class FlagHistoryResponse(BaseModel):
    """Paginated change history for a feature flag.

    Attributes:
        events: Array of event arrays.
        count: Total number of events.

    Example:
        ```python
        response = FlagHistoryResponse(events=[[1, "change"]], count=1)
        assert response.count == 1
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    events: list[list[Any]]
    """Array of event arrays."""

    count: int
    """Total number of events."""


class FlagLimitsResponse(BaseModel):
    """Account-level feature flag usage and limits.

    Attributes:
        limit: Maximum allowed flags.
        is_trial: Whether account is on trial.
        current_usage: Current number of flags.
        contract_status: Contract status.

    Example:
        ```python
        limits = FlagLimitsResponse(
            limit=100, is_trial=False, current_usage=42,
            contract_status=FlagContractStatus.ACTIVE,
        )
        assert limits.current_usage == 42
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    limit: int
    """Maximum allowed flags."""

    is_trial: bool
    """Whether account is on trial."""

    current_usage: int
    """Current number of flags."""

    contract_status: FlagContractStatus
    """Contract status."""


class Experiment(BaseModel):
    """A Mixpanel A/B experiment as returned by the App API.

    Represents the full experiment entity including lifecycle state,
    variants, metrics, and metadata. Extra fields from API evolution
    are preserved via ``extra="allow"``.

    Attributes:
        id: Unique identifier (UUID).
        name: Human-readable name.
        description: Optional description.
        hypothesis: Experiment hypothesis.
        status: Current lifecycle status.
        variants: Variant configuration.
        metrics: Success metrics.
        settings: Experiment settings.
        exposures_cache: Cached exposure data.
        results_cache: Cached result data.
        start_date: ISO 8601 start date.
        end_date: ISO 8601 end date.
        created: ISO 8601 creation timestamp.
        updated: ISO 8601 last-updated timestamp.
        creator: Creator metadata.
        feature_flag: Linked feature flag data.
        is_favorited: Whether current user has favorited.
        pinned_date: Date experiment was pinned.
        tags: Tags for organization.
        can_edit: Permission: can current user edit.
        last_modified_by_id: Last modifier's user ID.
        last_modified_by_name: Last modifier's display name.
        last_modified_by_email: Last modifier's email.

    Example:
        ```python
        exp = Experiment(id="xyz-456", name="Checkout Flow Test")
        assert exp.name == "Checkout Flow Test"
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow", populate_by_name=True)

    id: str
    """Unique identifier (UUID)."""

    name: str
    """Human-readable name."""

    description: str | None = None
    """Optional description."""

    hypothesis: str | None = None
    """Experiment hypothesis."""

    status: ExperimentStatus | None = None
    """Current lifecycle status."""

    variants: list[Any] | dict[str, Any] | None = None
    """Variant configuration (list from API, may also be dict)."""

    metrics: list[Any] | dict[str, Any] | None = None
    """Success metrics (list from API, may also be dict)."""

    settings: dict[str, Any] | None = None
    """Experiment settings."""

    exposures_cache: dict[str, Any] | None = None
    """Cached exposure data."""

    results_cache: dict[str, Any] | None = None
    """Cached result data."""

    start_date: str | None = None
    """ISO 8601 start date."""

    end_date: str | None = None
    """ISO 8601 end date."""

    created: str | None = None
    """ISO 8601 creation timestamp."""

    updated: str | None = None
    """ISO 8601 last-updated timestamp."""

    creator: ExperimentCreator | None = None
    """Creator metadata."""

    feature_flag: dict[str, Any] | None = None
    """Linked feature flag data."""

    is_favorited: bool | None = None
    """Whether current user has favorited."""

    pinned_date: str | None = None
    """Date experiment was pinned."""

    tags: list[str] | None = None
    """Tags for organization."""

    can_edit: bool | None = None
    """Permission: can current user edit."""

    last_modified_by_id: int | None = None
    """Last modifier's user ID."""

    last_modified_by_name: str | None = None
    """Last modifier's display name."""

    last_modified_by_email: str | None = None
    """Last modifier's email."""


class CreateExperimentParams(BaseModel):
    """Parameters for creating a new experiment.

    Attributes:
        name: Experiment name (required).
        description: Optional description.
        hypothesis: Experiment hypothesis.
        settings: Experiment settings.
        access_type: Access control type.
        can_edit: Edit permission.

    Example:
        ```python
        params = CreateExperimentParams(name="Checkout Flow Test")
        data = params.model_dump(exclude_none=True)
        # {"name": "Checkout Flow Test"}
        ```
    """

    name: str
    """Experiment name (required)."""

    description: str | None = None
    """Optional description."""

    hypothesis: str | None = None
    """Experiment hypothesis."""

    settings: dict[str, Any] | None = None
    """Experiment settings."""

    access_type: str | None = None
    """Access control type."""

    can_edit: bool | None = None
    """Edit permission."""


class UpdateExperimentParams(BaseModel):
    """Parameters for updating an existing experiment (PATCH semantics).

    All fields optional — only provided fields are updated.

    Attributes:
        name: Updated name.
        description: Updated description.
        hypothesis: Updated hypothesis.
        variants: Updated variant config.
        metrics: Updated metrics.
        settings: Updated settings.
        start_date: Updated start date.
        end_date: Updated end date.
        tags: Updated tags.
        exposures_cache: Updated exposures cache.
        results_cache: Updated results cache.
        status: Updated status.
        global_access_type: Updated access type.

    Example:
        ```python
        params = UpdateExperimentParams(description="Updated")
        data = params.model_dump(exclude_none=True)
        # {"description": "Updated"}
        ```
    """

    name: str | None = None
    """Updated name."""

    description: str | None = None
    """Updated description."""

    hypothesis: str | None = None
    """Updated hypothesis."""

    variants: list[Any] | dict[str, Any] | None = None
    """Updated variant config (list or dict)."""

    metrics: list[Any] | dict[str, Any] | None = None
    """Updated metrics (list or dict)."""

    settings: dict[str, Any] | None = None
    """Updated settings."""

    start_date: str | None = None
    """Updated start date."""

    end_date: str | None = None
    """Updated end date."""

    tags: list[str] | None = None
    """Updated tags."""

    exposures_cache: dict[str, Any] | None = None
    """Updated exposures cache."""

    results_cache: dict[str, Any] | None = None
    """Updated results cache."""

    status: ExperimentStatus | None = None
    """Updated status."""

    global_access_type: str | None = None
    """Updated access type."""


class ExperimentConcludeParams(BaseModel):
    """Parameters for concluding an experiment.

    Attributes:
        end_date: Override end date (ISO 8601).

    Example:
        ```python
        params = ExperimentConcludeParams(end_date="2026-04-01")
        ```
    """

    end_date: str | None = None
    """Override end date (ISO 8601)."""


class ExperimentDecideParams(BaseModel):
    """Parameters for recording an experiment decision.

    Attributes:
        success: Whether the experiment succeeded (required).
        variant: Winning variant key.
        message: Decision summary message.

    Example:
        ```python
        params = ExperimentDecideParams(success=True, variant="simplified")
        ```
    """

    success: bool
    """Whether the experiment succeeded (required)."""

    variant: str | None = None
    """Winning variant key."""

    message: str | None = None
    """Decision summary message."""


class DuplicateExperimentParams(BaseModel):
    """Parameters for duplicating an experiment.

    Attributes:
        name: Name for the duplicated experiment (required).

    Example:
        ```python
        params = DuplicateExperimentParams(name="Checkout Flow Test v2")
        ```
    """

    name: str
    """Name for the duplicated experiment (required)."""


# =============================================================================
# Operational Tooling — Annotations (Phase 026)
# =============================================================================


class AnnotationUser(BaseModel):
    """Nested user info for annotation creator.

    Attributes:
        id: User ID.
        first_name: First name.
        last_name: Last name.

    Example:
        ```python
        user = AnnotationUser(id=1, first_name="Alice", last_name="Smith")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """User ID."""

    first_name: str
    """First name."""

    last_name: str
    """Last name."""


class AnnotationTag(BaseModel):
    """Annotation tag for categorization.

    Attributes:
        id: Tag ID.
        name: Tag name.
        project_id: Project ID.
        has_annotations: Whether tag has annotations.

    Example:
        ```python
        tag = AnnotationTag(id=1, name="releases")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Tag ID."""

    name: str
    """Tag name."""

    project_id: int | None = None
    """Project ID."""

    has_annotations: bool | None = None
    """Whether tag has annotations."""


class Annotation(BaseModel):
    """Response model for a timeline annotation.

    Attributes:
        id: Annotation ID.
        project_id: Project ID.
        date: Annotation date (ISO format).
        description: Annotation text.
        user: Creator user info.
        tags: Associated tags.

    Example:
        ```python
        annotation = Annotation.model_validate(api_response)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Annotation ID."""

    project_id: int
    """Project ID."""

    date: str
    """Annotation date (``%Y-%m-%d %H:%M:%S`` format)."""

    description: str
    """Annotation text."""

    user: AnnotationUser | None = None
    """Creator user info."""

    tags: list[AnnotationTag] = Field(default_factory=list)
    """Associated tags."""


_ANNOTATION_DATE_RE = re.compile(
    r"(?P<day>\d{4}-\d{2}-\d{2})(?:[T ](?P<hm>\d{2}:\d{2})(?::(?P<s>\d{2}))?)?"
)
"""``YYYY-MM-DD``, optionally followed by ``HH:MM`` or ``HH:MM:SS`` after a space or ``T``."""

_ANNOTATION_DATE_HELP = (
    "use YYYY-MM-DD, YYYY-MM-DD HH:MM:SS, or YYYY-MM-DDTHH:MM:SS "
    "(seconds optional), in the project's timezone, without a UTC offset"
)
"""The accepted annotation date forms, quoted in the validation error."""


def _normalize_annotation_date(value: str) -> str:
    """Convert an accepted annotation date to the API's ``%Y-%m-%d %H:%M:%S``.

    The annotations API accepts only ``%Y-%m-%d %H:%M:%S``; it rejects a bare
    date and the ISO ``T`` separator. A missing time is midnight, and missing
    seconds are ``:00``. The time is wall-clock time in the project's
    timezone, so a UTC offset is rejected rather than dropped.

    Args:
        value: The date as given, with surrounding whitespace allowed.

    Returns:
        The same moment as ``%Y-%m-%d %H:%M:%S``.

    Raises:
        ValueError: The value is not an accepted form or not a real date and time.
    """
    text = value.strip()
    match = _ANNOTATION_DATE_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"unsupported date {value!r}: {_ANNOTATION_DATE_HELP}")
    # The regex already fixes every field's width, so the stamp is the API
    # string as soon as it names a real moment. strptime only validates it:
    # formatting with strftime would not zero-pad a year below 1000 on Linux.
    stamp = f"{match['day']} {match['hm'] or '00:00'}:{match['s'] or '00'}"
    try:
        datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise ValueError(f"invalid date {value!r}: {_ANNOTATION_DATE_HELP}") from None
    return stamp


class CreateAnnotationParams(BaseModel):
    """Parameters for creating a new annotation.

    Attributes:
        date: Date, or date and time, in the project's timezone (required).
            Accepts ``YYYY-MM-DD``, ``YYYY-MM-DD HH:MM:SS``, and the ISO
            ``YYYY-MM-DDTHH:MM:SS``, with seconds optional. It is stored as
            ``%Y-%m-%d %H:%M:%S``, the only form the API accepts.
        description: Annotation text (max 512 characters, required).
        tags: Tag IDs to associate.
        user_id: Creator user ID.

    Example:
        ```python
        params = CreateAnnotationParams(date="2026-03-31", description="v2.5 release")
        params.date
        # "2026-03-31 00:00:00"
        ```
    """

    date: str
    """Date as ``%Y-%m-%d %H:%M:%S`` (normalized from the accepted forms)."""

    @field_validator("date")
    @classmethod
    def _normalize_date(cls, value: str) -> str:
        """Normalize ``date`` to the API's ``%Y-%m-%d %H:%M:%S``.

        Args:
            value: The date as given.

        Returns:
            The date as ``%Y-%m-%d %H:%M:%S``.

        Raises:
            ValueError: The date is not an accepted form.
        """
        return _normalize_annotation_date(value)

    description: str = Field(max_length=512)
    """Annotation text (max 512 characters)."""

    tags: list[int] | None = None
    """Tag IDs to associate."""

    user_id: int | None = None
    """Creator user ID."""


class UpdateAnnotationParams(BaseModel):
    """Parameters for updating an annotation (PATCH semantics).

    Only ``description`` and ``tags`` can be changed after creation;
    the annotation date is immutable.

    Attributes:
        description: New description (max 512 characters).
        tags: New tag IDs.

    Example:
        ```python
        params = UpdateAnnotationParams(description="Updated text")
        ```
    """

    description: str | None = Field(default=None, max_length=512)
    """New description (max 512 characters)."""

    tags: list[int] | None = None
    """New tag IDs."""


class CreateAnnotationTagParams(BaseModel):
    """Parameters for creating an annotation tag.

    Attributes:
        name: Tag name (required).

    Example:
        ```python
        params = CreateAnnotationTagParams(name="releases")
        ```
    """

    name: str
    """Tag name."""


# =============================================================================
# Operational Tooling — Webhooks (Phase 026)
# =============================================================================


class WebhookAuthType(str, Enum):
    """Authentication type for webhooks.

    Values:
        BASIC: HTTP Basic authentication.
    """

    BASIC = "basic"


class ProjectWebhook(BaseModel):
    """Response model for a project webhook.

    Attributes:
        id: Webhook ID (UUID string).
        name: Webhook name.
        url: Webhook URL.
        is_enabled: Whether enabled.
        auth_type: Authentication type.
        created: Creation timestamp.
        modified: Last modified timestamp.
        creator_id: Creator user ID.
        creator_name: Creator name.

    Example:
        ```python
        webhook = ProjectWebhook.model_validate(api_response)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: str
    """Webhook ID (UUID string)."""

    name: str
    """Webhook name."""

    url: str
    """Webhook URL."""

    is_enabled: bool
    """Whether enabled."""

    auth_type: WebhookAuthType | None = None
    """Authentication type."""

    created: str | None = None
    """Creation timestamp."""

    modified: str | None = None
    """Last modified timestamp."""

    creator_id: int | None = None
    """Creator user ID."""

    creator_name: str | None = None
    """Creator name."""


class CreateWebhookParams(BaseModel):
    """Parameters for creating a webhook.

    Attributes:
        name: Webhook name (required).
        url: Webhook URL (required).
        auth_type: Auth type ("basic" or None).
        username: Basic auth username.
        password: Basic auth password.

    Example:
        ```python
        params = CreateWebhookParams(
            name="Pipeline webhook",
            url="https://example.com/webhook",
        )
        ```
    """

    name: str
    """Webhook name."""

    url: str
    """Webhook URL."""

    auth_type: WebhookAuthType | None = None
    """Auth type (e.g. WebhookAuthType.BASIC)."""

    username: str | None = None
    """Basic auth username."""

    password: str | None = None
    """Basic auth password."""


class UpdateWebhookParams(BaseModel):
    """Parameters for updating a webhook (PATCH semantics).

    Attributes:
        name: New name.
        url: New URL.
        auth_type: New auth type.
        username: New username.
        password: New password.
        is_enabled: New enabled state.

    Example:
        ```python
        params = UpdateWebhookParams(name="Updated name")
        ```
    """

    name: str | None = None
    """New name."""

    url: str | None = None
    """New URL."""

    auth_type: WebhookAuthType | None = None
    """New auth type."""

    username: str | None = None
    """New username."""

    password: str | None = None
    """New password."""

    is_enabled: bool | None = None
    """New enabled state."""


class WebhookTestParams(BaseModel):
    """Parameters for testing webhook connectivity.

    Attributes:
        url: URL to test (required).
        name: Webhook name.
        auth_type: Auth type.
        username: Username for auth.
        password: Password for auth.

    Example:
        ```python
        params = WebhookTestParams(url="https://example.com/webhook")
        ```
    """

    url: str
    """URL to test."""

    name: str | None = None
    """Webhook name."""

    auth_type: WebhookAuthType | None = None
    """Auth type."""

    username: str | None = None
    """Username for auth."""

    password: str | None = None
    """Password for auth."""


class WebhookTestResult(BaseModel):
    """Response model for webhook connectivity test.

    Attributes:
        success: Whether test succeeded.
        status_code: HTTP status code.
        message: Descriptive message.

    Example:
        ```python
        result = WebhookTestResult.model_validate(api_response)
        if result.success:
            print("Webhook is reachable")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    success: bool
    """Whether test succeeded."""

    status_code: int
    """HTTP status code."""

    message: str
    """Descriptive message."""


class WebhookMutationResult(BaseModel):
    """Response model for webhook create/update (returns id + name only).

    Attributes:
        id: Webhook ID.
        name: Webhook name.

    Example:
        ```python
        result = WebhookMutationResult.model_validate(api_response)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: str
    """Webhook ID."""

    name: str
    """Webhook name."""


# =============================================================================
# Operational Tooling — Alerts (Phase 026)
# =============================================================================


class AlertFrequencyPreset(int, Enum):
    """Preset frequency values for alert check intervals.

    Values:
        HOURLY: Check every hour (3600 seconds).
        DAILY: Check every day (86400 seconds).
        WEEKLY: Check every week (604800 seconds).
    """

    HOURLY = 3600
    DAILY = 86400
    WEEKLY = 604800


class AlertBookmark(BaseModel):
    """Nested bookmark info for an alert.

    Attributes:
        id: Bookmark ID.
        name: Bookmark name.
        type: Bookmark type.

    Example:
        ```python
        bookmark = AlertBookmark(id=1, name="Daily Signups")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Bookmark ID."""

    name: str | None = None
    """Bookmark name."""

    type: str | None = None
    """Bookmark type."""


class AlertCreator(BaseModel):
    """Nested creator info for an alert.

    Attributes:
        id: User ID.
        first_name: First name.
        last_name: Last name.
        email: Email.

    Example:
        ```python
        creator = AlertCreator(id=1, email="alice@example.com")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """User ID."""

    first_name: str | None = None
    """First name."""

    last_name: str | None = None
    """Last name."""

    email: str | None = None
    """Email."""


class AlertWorkspace(BaseModel):
    """Nested workspace info for an alert.

    Attributes:
        id: Workspace ID.
        name: Workspace name.

    Example:
        ```python
        ws = AlertWorkspace(id=100, name="Production")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Workspace ID."""

    name: str | None = None
    """Workspace name."""


class AlertProject(BaseModel):
    """Nested project info for an alert.

    Attributes:
        id: Project ID.
        name: Project name.

    Example:
        ```python
        proj = AlertProject(id=12345, name="My App")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Project ID."""

    name: str | None = None
    """Project name."""


class CustomAlert(BaseModel):
    """Response model for a custom alert.

    Attributes:
        id: Alert ID.
        name: Alert name.
        bookmark: Linked saved report.
        condition: Trigger condition (opaque JSON).
        frequency: Check frequency in seconds.
        paused: Whether alert is paused.
        subscriptions: Notification targets.
        notification_windows: Notification window config.
        creator: Creator user info.
        workspace: Workspace metadata.
        project: Project metadata.
        created: Creation timestamp.
        modified: Last modified timestamp.
        last_checked: Last check timestamp.
        last_fired: Last trigger timestamp.
        valid: Whether alert is valid.
        results: Latest evaluation results.

    Example:
        ```python
        alert = CustomAlert.model_validate(api_response)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Alert ID."""

    name: str
    """Alert name."""

    bookmark: AlertBookmark | None = None
    """Linked saved report."""

    condition: dict[str, Any] = Field(default_factory=dict)
    """Trigger condition (opaque JSON)."""

    frequency: int = 0
    """Check frequency in seconds."""

    paused: bool = False
    """Whether alert is paused."""

    subscriptions: list[dict[str, Any]] = Field(default_factory=list)
    """Notification targets."""

    notification_windows: dict[str, Any] | None = None
    """Notification window config."""

    creator: AlertCreator | None = None
    """Creator user info."""

    workspace: AlertWorkspace | None = None
    """Workspace metadata."""

    project: AlertProject | None = None
    """Project metadata."""

    created: str = ""
    """Creation timestamp."""

    modified: str = ""
    """Last modified timestamp."""

    last_checked: str | None = None
    """Last check timestamp."""

    last_fired: str | None = None
    """Last trigger timestamp."""

    valid: bool = True
    """Whether alert is valid."""

    results: dict[str, Any] | None = None
    """Latest evaluation results."""


class CreateAlertParams(BaseModel):
    """Parameters for creating a new alert.

    Attributes:
        bookmark_id: ID of linked bookmark (required).
        name: Alert name (required).
        condition: Trigger condition JSON (required).
        frequency: Check frequency in seconds (required).
        paused: Start paused or active (required).
        subscriptions: Notification targets (required).
        notification_windows: Notification window config.

    Example:
        ```python
        params = CreateAlertParams(
            bookmark_id=12345,
            name="Daily signups drop",
            condition={
                "keys": [{"header": "Signup", "value": "Signup"}],
                "type": "absolute",
                "op": "<",
                "value": 100,
            },
            frequency=AlertFrequencyPreset.DAILY,
            paused=False,
            subscriptions=[{"type": "email", "value": "team@example.com"}],
        )
        ```
    """

    bookmark_id: int
    """ID of linked bookmark."""

    name: str = Field(max_length=50)
    """Alert name (max 50 characters)."""

    condition: dict[str, Any]
    """Trigger condition JSON."""

    frequency: int
    """Check frequency in seconds. See ``AlertFrequencyPreset`` for common values."""

    paused: bool
    """Start paused or active."""

    subscriptions: list[dict[str, Any]]
    """Notification targets."""

    notification_windows: dict[str, Any] | None = None
    """Notification window config."""


class UpdateAlertParams(BaseModel):
    """Parameters for updating an alert (PATCH semantics).

    Attributes:
        name: New name.
        bookmark_id: New bookmark ID.
        condition: New condition.
        frequency: New frequency.
        paused: New pause state.
        subscriptions: New subscriptions.
        notification_windows: New notification windows.

    Example:
        ```python
        params = UpdateAlertParams(name="Updated alert", paused=True)
        ```
    """

    name: str | None = None
    """New name."""

    bookmark_id: int | None = None
    """New bookmark ID."""

    condition: dict[str, Any] | None = None
    """New condition."""

    frequency: int | None = None
    """New frequency."""

    paused: bool | None = None
    """New pause state."""

    subscriptions: list[dict[str, Any]] | None = None
    """New subscriptions."""

    notification_windows: dict[str, Any] | None = None
    """New notification windows."""


class AlertCount(BaseModel):
    """Response model for alert count and limits.

    Attributes:
        anomaly_alerts_count: Current alert count.
        alert_limit: Account limit.
        is_below_limit: Whether below limit.

    Example:
        ```python
        count = AlertCount.model_validate(api_response)
        if count.is_below_limit:
            print(f"{count.anomaly_alerts_count}/{count.alert_limit}")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    anomaly_alerts_count: int
    """Current alert count."""

    alert_limit: int
    """Account limit."""

    is_below_limit: bool
    """Whether below limit."""


class AlertHistoryPagination(BaseModel):
    """Pagination metadata for alert history.

    Attributes:
        next_cursor: Next page cursor.
        previous_cursor: Previous page cursor.
        page_size: Page size.

    Example:
        ```python
        pagination = AlertHistoryPagination(page_size=20)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    next_cursor: str | None = None
    """Next page cursor."""

    previous_cursor: str | None = None
    """Previous page cursor."""

    page_size: int = 20
    """Page size."""


class AlertHistoryResponse(BaseModel):
    """Response model for alert history (paginated).

    Attributes:
        results: History entries.
        pagination: Pagination metadata.

    Example:
        ```python
        history = AlertHistoryResponse.model_validate(api_response)
        for entry in history.results:
            print(entry)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    results: list[dict[str, Any]] = Field(default_factory=list)
    """History entries."""

    pagination: AlertHistoryPagination | None = None
    """Pagination metadata."""


class AlertScreenshotResponse(BaseModel):
    """Response model for alert screenshot URL.

    Attributes:
        signed_url: Signed GCS URL for screenshot.

    Example:
        ```python
        resp = AlertScreenshotResponse.model_validate(api_response)
        print(resp.signed_url)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    signed_url: str
    """Signed GCS URL for screenshot."""


class AlertValidation(BaseModel):
    """Per-alert validation result.

    Attributes:
        alert_id: Alert ID.
        alert_name: Alert name.
        valid: Whether valid.
        reason: Reason if invalid.

    Example:
        ```python
        v = AlertValidation(alert_id=1, alert_name="Test", valid=True)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    alert_id: int
    """Alert ID."""

    alert_name: str
    """Alert name."""

    valid: bool
    """Whether valid."""

    reason: str | None = None
    """Reason if invalid."""


class ValidateAlertsForBookmarkParams(BaseModel):
    """Parameters for validating alerts against a bookmark.

    Attributes:
        alert_ids: Alert IDs to validate (required).
        bookmark_type: Bookmark type to validate against (required).
        bookmark_params: Bookmark params JSON (required).

    Example:
        ```python
        params = ValidateAlertsForBookmarkParams(
            alert_ids=[1, 2],
            bookmark_type="insights",
            bookmark_params={"event": "Signup"},
        )
        ```
    """

    alert_ids: list[int] = Field(min_length=1)
    """Alert IDs to validate (must not be empty)."""

    bookmark_type: Literal["insights", "funnels"]
    """Bookmark type to validate against."""

    bookmark_params: dict[str, Any]
    """Bookmark params JSON."""


class ValidateAlertsForBookmarkResponse(BaseModel):
    """Response model for alert-bookmark validation.

    Attributes:
        alert_validations: Per-alert validation results.
        invalid_count: Count of invalid alerts.

    Example:
        ```python
        resp = ValidateAlertsForBookmarkResponse.model_validate(api_response)
        if resp.invalid_count > 0:
            for v in resp.alert_validations:
                if not v.valid:
                    print(f"{v.alert_name}: {v.reason}")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    alert_validations: list[AlertValidation] = Field(default_factory=list)
    """Per-alert validation results."""

    invalid_count: int = 0
    """Count of invalid alerts."""


# =============================================================================
# Data Governance — Data Definitions / Lexicon (Phase 027)
# =============================================================================


class PropertyResourceType(str, Enum):
    """Resource type for property definitions.

    Values:
        EVENT: Event property.
        USER: User profile property.
        GROUPPROFILE: Group profile property (wire format: ``groupprofile``).
    """

    EVENT = "event"
    USER = "user"
    GROUPPROFILE = "groupprofile"


class EventDefinition(BaseModel):
    """A Mixpanel event definition from the Lexicon.

    Attributes:
        id: Server-assigned event ID.
        name: Event name (unique identifier).
        display_name: Human-readable name.
        description: Event description.
        hidden: Whether hidden from UI.
        dropped: Whether data is dropped at ingestion.
        merged: Whether merged into another event.
        verified: Whether verified by governance team.
        tags: Assigned tag names.
        custom_event_id: Links to custom event.
        last_modified: ISO 8601 timestamp.
        status: Event status.
        platforms: Tracking platforms.
        created_utc: ISO 8601 creation timestamp.
        modified_utc: ISO 8601 modification timestamp.

    Example:
        ```python
        ev = EventDefinition(id=1, name="Purchase")
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    id: int
    """Server-assigned event ID."""

    name: str
    """Event name (unique identifier)."""

    display_name: str | None = None
    """Human-readable name."""

    description: str | None = None
    """Event description."""

    hidden: bool | None = None
    """Whether hidden from UI."""

    dropped: bool | None = None
    """Whether data is dropped at ingestion."""

    merged: bool | None = None
    """Whether merged into another event."""

    verified: bool | None = None
    """Whether verified by governance team."""

    tags: list[str] | None = None
    """Assigned tag names."""

    custom_event_id: int | None = None
    """Links to custom event."""

    last_modified: str | None = None
    """ISO 8601 timestamp."""

    status: str | None = None
    """Event status."""

    platforms: list[str] | None = None
    """Tracking platforms."""

    created_utc: str | None = None
    """ISO 8601 creation timestamp."""

    modified_utc: str | None = None
    """ISO 8601 modification timestamp."""


class PropertyDefinition(BaseModel):
    """A Mixpanel property definition from the Lexicon.

    Attributes:
        id: Server-assigned property ID.
        name: Property name.
        resource_type: Property resource type as the API returns it, e.g.
            ``Event`` / ``User`` (capitalized, matching the write contract on
            :class:`UpdatePropertyDefinitionParams`).
        display_name: Human-readable name.
        description: Property description.
        example_value: Example value shown in the Lexicon.
        hidden: Whether hidden from UI.
        dropped: Whether data is dropped.
        merged: Whether merged into another property.
        sensitive: PII flag.
        data_group_id: Data group identifier.

    Example:
        ```python
        prop = PropertyDefinition(id=1, name="$browser")
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    id: int | None = None
    """Server-assigned property ID (may be absent for custom properties)."""

    name: str
    """Property name."""

    resource_type: str | None = None
    """Property resource type as the API returns it, e.g. ``Event`` / ``User``
    (capitalized, matching the write contract)."""

    display_name: str | None = None
    """Human-readable name (Lexicon ``displayName``)."""

    description: str | None = None
    """Property description."""

    example_value: str | None = None
    """Example value shown in the Lexicon (``exampleValue``)."""

    hidden: bool | None = None
    """Whether hidden from UI."""

    dropped: bool | None = None
    """Whether data is dropped."""

    merged: bool | None = None
    """Whether merged into another property."""

    sensitive: bool | None = None
    """PII flag."""

    data_group_id: str | None = None
    """Data group identifier."""


# Lexicon write-param alias convention:
#   ``UpdateEventDefinitionParams``, ``UpdatePropertyDefinitionParams`` and
#   ``BulkPropertyUpdate`` camelCase their wire keys via a model-wide
#   ``alias_generator=to_camel``. ``BulkEventUpdate`` deliberately does NOT —
#   it uses a per-field alias on ``display_name`` because a model-wide generator
#   would re-case its ``team_contacts`` field to ``teamContacts`` and break that
#   established snake_case wire shape. When adding a two-word field, follow the
#   strategy already on the model you are editing.
class UpdateEventDefinitionParams(BaseModel):
    """Parameters for updating an event definition (PATCH semantics).

    All fields are optional; only set fields are sent.

    Attributes:
        hidden: Whether hidden from UI.
        dropped: Whether data is dropped.
        merged: Whether merged.
        verified: Whether verified.
        tags: Tag names to assign.
        display_name: Human-readable name (sent as ``displayName``).
        description: Event description.

    Example:
        ```python
        params = UpdateEventDefinitionParams(
            display_name="Purchase",
            description="User completed a purchase",
            verified=True,
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    hidden: bool | None = None
    """Whether hidden from UI."""

    dropped: bool | None = None
    """Whether data is dropped."""

    merged: bool | None = None
    """Whether merged."""

    verified: bool | None = None
    """Whether verified."""

    tags: list[str] | None = None
    """Tag names to assign."""

    display_name: str | None = None
    """Human-readable name (sent as ``displayName``)."""

    description: str | None = None
    """Event description."""


class CustomEventAlternative(BaseModel):
    """An underlying event aliased by a custom event.

    A Mixpanel custom event groups one or more underlying events under a single
    name. Each ``CustomEventAlternative`` names one such underlying event.

    Attributes:
        event: Name of the underlying event being aliased.

    Example:
        ```python
        CustomEventAlternative(event="Home Page Viewed")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    event: str = Field(min_length=1)
    """Name of the underlying event being aliased (must be non-empty)."""


class CustomEvent(BaseModel):
    """A Mixpanel custom event composed of one or more underlying events.

    Returned by the ``/custom_events/`` endpoint family (e.g. by
    :meth:`Workspace.create_custom_event`). Distinct from
    :class:`EventDefinition`, which represents the lexicon (governance) view
    of an event.

    Attributes:
        id: Server-assigned custom event ID.
        name: Display name shown in the Mixpanel UI and queries.
        alternatives: Underlying events aliased by this custom event.

    Example:
        ```python
        ce = CustomEvent(
            id=42,
            name="Page View",
            alternatives=[CustomEventAlternative(event="Home Viewed")],
        )
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Server-assigned custom event ID."""

    name: str
    """Display name shown in the Mixpanel UI and queries."""

    alternatives: list[CustomEventAlternative] = Field(default_factory=list)
    """Underlying events aliased by this custom event."""


class CreateCustomEventParams(BaseModel):
    """Parameters for creating a custom event.

    The ``alternatives`` field accepts a list of bare event names for
    ergonomics; :meth:`to_form_body` serializes them to the
    ``[{"event": <name>}, ...]`` shape the Mixpanel API expects.

    Attributes:
        name: Display name for the custom event (must be non-empty).
        alternatives: Underlying event names to alias. Must be non-empty,
            contain no empty/whitespace-only entries, and contain no
            duplicates.

    Example:
        ```python
        params = CreateCustomEventParams(
            name="Metric Tree Opened",
            alternatives=["Enter room"],
        )
        ws.create_custom_event(params)
        ```
    """

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    """Display name for the custom event (must be non-empty)."""

    alternatives: list[str] = Field(min_length=1)
    """Underlying event names to alias (must be non-empty)."""

    @field_validator("alternatives")
    @classmethod
    def _validate_alternatives(cls, v: list[str]) -> list[str]:
        """Reject empty/whitespace-only entries and duplicates.

        Args:
            v: List of alternative event names supplied by the caller.

        Returns:
            The validated list, unchanged.

        Raises:
            ValueError: An entry is empty, whitespace-only, or duplicated.
        """
        if any(not s or not s.strip() for s in v):
            raise ValueError(
                "alternatives must not contain empty or whitespace-only strings"
            )
        if len(set(v)) != len(v):
            raise ValueError("alternatives must be unique")
        return v

    def to_form_body(self) -> dict[str, str]:
        """Serialize to the form-encoded body the Mixpanel API expects.

        Returns:
            A dict with two string fields:

            - ``name``: the custom event display name.
            - ``alternatives``: a JSON-encoded list of ``{"event": <name>}``
              dicts, one per underlying event.
        """
        return {
            "name": self.name,
            "alternatives": json.dumps([{"event": e} for e in self.alternatives]),
        }


class UpdatePropertyDefinitionParams(BaseModel):
    """Parameters for updating a property definition (PATCH semantics).

    All fields are optional; only set fields are sent.

    Attributes:
        hidden: Whether hidden from UI.
        dropped: Whether data is dropped.
        merged: Whether merged.
        sensitive: PII flag.
        display_name: Human-readable name (sent as ``displayName``).
        description: Property description.
        example_value: Example value (sent as ``exampleValue``).
        resource_type: Resource type (``Event`` / ``User``); sent verbatim as
            ``resourceType`` to disambiguate a user property from an event
            property of the same name. The value mirrors what the API returns
            on reads, so use the capitalized form.

    Example:
        ```python
        params = UpdatePropertyDefinitionParams(
            display_name="Plan Type",
            example_value="free, pro, enterprise",
            resource_type="User",
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    hidden: bool | None = None
    """Whether hidden from UI."""

    dropped: bool | None = None
    """Whether data is dropped."""

    merged: bool | None = None
    """Whether merged."""

    sensitive: bool | None = None
    """PII flag."""

    display_name: str | None = None
    """Human-readable name (sent as ``displayName``)."""

    description: str | None = None
    """Property description."""

    example_value: str | None = None
    """Example value (sent as ``exampleValue``)."""

    resource_type: Literal["Event", "User"] | None = None
    """Resource type, constrained to the capitalized forms the data-definitions
    API accepts. Sent verbatim as ``resourceType`` to disambiguate a user
    property from an event property of the same name."""


class BulkEventUpdate(BaseModel):
    """A single event update entry for bulk operations.

    Attributes:
        name: Event name (identifier).
        id: Alternative identifier.
        hidden: Whether hidden from UI.
        dropped: Whether data is dropped.
        merged: Whether merged.
        verified: Whether verified.
        tags: Tag names.
        display_name: Human-readable name (sent as ``displayName``).
        contacts: Contact emails.
        team_contacts: Team contact emails.

    Example:
        ```python
        entry = BulkEventUpdate(name="OldEvent", display_name="Old Event")
        ```
    """

    name: str | None = None
    """Event name (identifier)."""

    id: int | None = None
    """Alternative identifier."""

    hidden: bool | None = None
    """Whether hidden from UI."""

    dropped: bool | None = None
    """Whether data is dropped."""

    merged: bool | None = None
    """Whether merged."""

    verified: bool | None = None
    """Whether verified."""

    tags: list[str] | None = None
    """Tag names."""

    display_name: str | None = Field(
        default=None,
        serialization_alias="displayName",
        validation_alias=AliasChoices("display_name", "displayName"),
    )
    """Human-readable name. Always emitted as ``displayName`` via an explicit
    serialization alias (rather than a model-wide ``alias_generator``) so the
    established ``team_contacts`` wire shape stays snake_case. Accepts either
    ``display_name`` or ``displayName`` on input, so a camelCase payload echoed
    by ``lexicon events get`` round-trips instead of silently dropping the
    field. (``contacts`` / ``team_contacts`` remain snake_case on input and the
    wire by design.)"""

    contacts: list[str] | None = None
    """Contact emails."""

    team_contacts: list[str] | None = None
    """Team contact emails."""


class BulkUpdateEventsParams(BaseModel):
    """Parameters for bulk-updating event definitions.

    Attributes:
        events: List of event update entries (required).

    Example:
        ```python
        params = BulkUpdateEventsParams(
            events=[BulkEventUpdate(name="E1", hidden=True)]
        )
        ```
    """

    events: list[BulkEventUpdate]
    """List of event update entries."""


class BulkPropertyUpdate(BaseModel):
    """A single property update entry for bulk operations.

    Uses camelCase serialization to match the Django API contract.

    Attributes:
        name: Property name (required).
        resource_type: Resource type (required).
        id: Property ID.
        hidden: Whether hidden from UI.
        dropped: Whether data is dropped.
        sensitive: PII flag.
        display_name: Human-readable name (sent as ``displayName``).
        example_value: Example value (sent as ``exampleValue``).
        data_group_id: Data group identifier.

    Example:
        ```python
        entry = BulkPropertyUpdate(
            name="$browser", resource_type="Event", display_name="Browser"
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    name: str
    """Property name."""

    resource_type: Literal["Event", "User"]
    """Resource type (``Event`` / ``User``); sent verbatim as ``resourceType``
    to disambiguate a user property from an event property of the same name.
    Constrained to the capitalized forms the data-definitions API accepts."""

    id: int | None = None
    """Property ID."""

    hidden: bool | None = None
    """Whether hidden from UI."""

    dropped: bool | None = None
    """Whether data is dropped."""

    sensitive: bool | None = None
    """PII flag."""

    display_name: str | None = None
    """Human-readable name (sent as ``displayName``)."""

    example_value: str | None = None
    """Example value (sent as ``exampleValue``)."""

    data_group_id: str | None = None
    """Data group identifier."""


class BulkUpdatePropertiesParams(BaseModel):
    """Parameters for bulk-updating property definitions.

    Attributes:
        properties: List of property update entries (required).

    Example:
        ```python
        params = BulkUpdatePropertiesParams(
            properties=[BulkPropertyUpdate(name="$browser", resource_type="Event")]
        )
        ```
    """

    properties: list[BulkPropertyUpdate]
    """List of property update entries."""


class LexiconTag(BaseModel):
    """A Lexicon tag for categorizing event/property definitions.

    Attributes:
        id: Server-assigned tag ID.
        name: Tag name.

    Example:
        ```python
        tag = LexiconTag(id=1, name="core-metrics")
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    id: int
    """Server-assigned tag ID."""

    name: str
    """Tag name."""


class CreateTagParams(BaseModel):
    """Parameters for creating a Lexicon tag.

    Attributes:
        name: Tag name (required, non-empty).

    Example:
        ```python
        params = CreateTagParams(name="core-metrics")
        ```
    """

    name: str
    """Tag name."""


class UpdateTagParams(BaseModel):
    """Parameters for updating a Lexicon tag.

    Attributes:
        name: New tag name.

    Example:
        ```python
        params = UpdateTagParams(name="key-metrics")
        ```
    """

    name: str | None = None
    """New tag name."""


# =============================================================================
# Data Governance — Drop Filters (Phase 027)
# =============================================================================


class DropFilter(BaseModel):
    """A drop filter for discarding events at ingestion.

    Attributes:
        id: Server-assigned filter ID.
        event_name: Event name to filter.
        filters: Filter condition JSON.
        active: Whether the filter is active.
        display_name: Human-readable name.
        created: ISO 8601 creation timestamp.

    Example:
        ```python
        df = DropFilter(id=1, event_name="debug_log")
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    id: int
    """Server-assigned filter ID."""

    event_name: str
    """Event name to filter."""

    filters: list[Any] | None = None
    """Filter condition JSON."""

    active: bool | None = None
    """Whether the filter is active."""

    display_name: str | None = None
    """Human-readable name."""

    created: str | None = None
    """ISO 8601 creation timestamp."""


class CreateDropFilterParams(BaseModel):
    """Parameters for creating a drop filter.

    Attributes:
        event_name: Event name to filter (required).
        filters: Filter condition JSON (required).

    Example:
        ```python
        params = CreateDropFilterParams(
            event_name="debug_log",
            filters={"property": "env", "operator": "equals", "value": "test"},
        )
        ```
    """

    event_name: str
    """Event name to filter."""

    filters: Any  # Any justified: API accepts polymorphic filter JSON
    """Filter condition JSON."""


class UpdateDropFilterParams(BaseModel):
    """Parameters for updating a drop filter.

    Attributes:
        id: Drop filter ID (required).
        event_name: New event name.
        filters: New filter condition JSON.
        active: Whether the filter is active.

    Example:
        ```python
        params = UpdateDropFilterParams(id=123, active=False)
        ```
    """

    id: int
    """Drop filter ID."""

    event_name: str | None = None
    """New event name."""

    filters: Any | None = None  # Any justified: API accepts polymorphic filter JSON
    """New filter condition JSON."""

    active: bool | None = None
    """Whether the filter is active."""


class DropFilterLimitsResponse(BaseModel):
    """Response model for drop filter limits.

    Attributes:
        filter_limit: Maximum allowed filters.

    Example:
        ```python
        limits = DropFilterLimitsResponse(filter_limit=10)
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    filter_limit: int
    """Maximum allowed filters."""


# =============================================================================
# Data Governance — Custom Properties (Phase 027)
# =============================================================================


class CustomPropertyResourceType(str, Enum):
    """Resource type for custom properties.

    Values:
        EVENTS: Event-level custom property.
        PEOPLE: User profile custom property.
        GROUP_PROFILES: Group profile custom property.
    """

    EVENTS = "events"
    PEOPLE = "people"
    GROUP_PROFILES = "group_profiles"


class ComposedPropertyValue(BaseModel):
    """A composed property reference within a custom property formula.

    Attributes:
        type: Property type.
        type_cast: Type cast instruction.
        resource_type: Resource type (required).
        behavior: Behavior specification.
        join_property_type: Join property type.

    Example:
        ```python
        cpv = ComposedPropertyValue(resource_type="event")
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    type: str | None = None
    """Property type."""

    type_cast: str | None = None
    """Type cast instruction."""

    resource_type: str
    """Resource type. Uses singular form (event, user, groupprofile) from the
    Mixpanel API composed property schema — distinct from
    ``CustomPropertyResourceType`` which uses plural form."""

    value: str | None = None
    """Property name in the project (e.g. ``"deal_name"``)."""

    label: str | None = None
    """Human-readable label for the property (e.g. ``"Deal Name"``)."""

    property_default_type: CustomPropertyType | None = None
    """Default property type hint (e.g. ``"string"``, ``"number"``)."""

    behavior: Any | None = (
        None  # Any justified: API behavior spec varies by resource type
    )
    """Behavior specification."""

    join_property_type: str | None = None
    """Join property type."""


class CustomProperty(BaseModel):
    """A Mixpanel custom property (computed/formula property).

    Attributes:
        custom_property_id: Server-assigned property ID.
        name: Property name.
        description: Property description.
        resource_type: Resource type (events, people, group_profiles).
        property_type: Property type.
        display_formula: Formula expression.
        composed_properties: Referenced properties in formula.
        is_locked: Whether the property is locked.
        is_visible: Whether the property is visible.
        data_group_id: Data group identifier.
        created: ISO 8601 creation timestamp.
        modified: ISO 8601 modification timestamp.
        example_value: Example value.

    Example:
        ```python
        cp = CustomProperty(
            custom_property_id=1, name="Revenue", resource_type="events"
        )
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    custom_property_id: int
    """Server-assigned property ID."""

    name: str
    """Property name."""

    description: str | None = None
    """Property description."""

    resource_type: CustomPropertyResourceType
    """Resource type (events, people, group_profiles)."""

    property_type: str | None = None
    """Property type."""

    display_formula: str | None = None
    """Formula expression."""

    composed_properties: dict[str, ComposedPropertyValue] | None = None
    """Referenced properties in formula."""

    is_locked: bool | None = None
    """Whether the property is locked."""

    is_visible: bool | None = None
    """Whether the property is visible."""

    data_group_id: str | None = None
    """Data group identifier."""

    created: str | None = None
    """ISO 8601 creation timestamp."""

    modified: str | None = None
    """ISO 8601 modification timestamp."""

    example_value: str | None = None
    """Example value."""


class CreateCustomPropertyParams(BaseModel):
    """Parameters for creating a custom property.

    Validation rules:
    - ``display_formula`` and ``behavior`` are mutually exclusive.
    - ``behavior`` and ``composed_properties`` are mutually exclusive.
    - ``display_formula`` requires ``composed_properties``.
    - One of ``display_formula`` or ``behavior`` must be set.

    Attributes:
        name: Property name (required).
        resource_type: Resource type (required).
        description: Property description.
        display_formula: Formula expression (mutually exclusive with behavior).
        composed_properties: Referenced properties (required if display_formula set).
        is_locked: Whether the property is locked.
        is_visible: Whether the property is visible.
        data_group_id: Data group identifier.
        behavior: Behavior specification (mutually exclusive with display_formula).

    Example:
        ```python
        params = CreateCustomPropertyParams(
            name="Revenue Per User",
            resource_type="events",
            display_formula='number(properties["amount"])',
            composed_properties={"amount": ComposedPropertyValue(resource_type="event")},
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    name: str
    """Property name."""

    resource_type: CustomPropertyResourceType
    """Resource type (events, people, group_profiles)."""

    description: str | None = None
    """Property description."""

    display_formula: str | None = None
    """Formula expression (mutually exclusive with behavior)."""

    composed_properties: dict[str, ComposedPropertyValue] | None = None
    """Referenced properties (required if display_formula set)."""

    is_locked: bool | None = None
    """Whether the property is locked."""

    is_visible: bool | None = None
    """Whether the property is visible."""

    property_type: CustomPropertyType | None = None
    """Output type of the custom property (string, number, boolean, datetime).
    Auto-inferred by the API from the formula if not set."""

    example_value: str | None = None
    """Example output value for documentation purposes."""

    data_group_id: str | None = None
    """Data group identifier."""

    behavior: Any | None = (
        None  # Any justified: API behavior spec varies by resource type
    )
    """Behavior specification (mutually exclusive with display_formula)."""

    @model_validator(mode="after")
    def _validate_formula_behavior(self) -> CreateCustomPropertyParams:
        """Validate mutual exclusion of display_formula and behavior.

        Returns:
            The validated instance.

        Raises:
            ValueError: If validation rules are violated.
        """
        if self.display_formula is not None and self.behavior is not None:
            msg = "display_formula and behavior are mutually exclusive"
            raise ValueError(msg)

        if self.behavior is not None and self.composed_properties is not None:
            msg = "behavior and composed_properties are mutually exclusive"
            raise ValueError(msg)

        if self.display_formula is not None and self.composed_properties is None:
            msg = "display_formula requires composed_properties"
            raise ValueError(msg)

        if self.display_formula is None and self.behavior is None:
            msg = "one of display_formula or behavior must be set"
            raise ValueError(msg)

        return self


class UpdateCustomPropertyParams(BaseModel):
    """Parameters for updating a custom property (PUT — full replacement).

    Note: ``resource_type`` and ``data_group_id`` are immutable.

    Attributes:
        name: Property name.
        description: Property description.
        display_formula: Formula expression.
        composed_properties: Referenced properties.
        is_locked: Whether the property is locked.
        is_visible: Whether the property is visible.

    Example:
        ```python
        params = UpdateCustomPropertyParams(name="Updated Name")
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    name: str | None = None
    """Property name."""

    description: str | None = None
    """Property description."""

    display_formula: str | None = None
    """Formula expression."""

    composed_properties: dict[str, ComposedPropertyValue] | None = None
    """Referenced properties."""

    is_locked: bool | None = None
    """Whether the property is locked."""

    is_visible: bool | None = None
    """Whether the property is visible."""


# =============================================================================
# Data Governance — Lookup Tables (Phase 027)
# =============================================================================


class LookupTable(BaseModel):
    """A Mixpanel lookup table.

    Attributes:
        id: Server-assigned table ID.
        name: Table name.
        token: Table token.
        created_at: ISO 8601 creation timestamp.
        last_modified_at: ISO 8601 modification timestamp.
        has_mapped_properties: Whether the table has mapped properties.

    Example:
        ```python
        lt = LookupTable(id=1, name="Product Catalog")
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    id: int
    """Server-assigned table ID."""

    name: str
    """Table name."""

    token: str | None = None
    """Table token."""

    created_at: str | None = None
    """ISO 8601 creation timestamp."""

    last_modified_at: str | None = None
    """ISO 8601 modification timestamp."""

    has_mapped_properties: bool | None = None
    """Whether the table has mapped properties."""


class UploadLookupTableParams(BaseModel):
    """Parameters for uploading a lookup table CSV.

    The upload is a 3-step process handled by the workspace method:
    1. Get a signed upload URL
    2. Upload CSV to signed URL
    3. Register the table

    Attributes:
        name: Table name (1-255 characters, required).
        file_path: Path to local CSV file (required).
        data_group_id: For replacing an existing table.

    Example:
        ```python
        params = UploadLookupTableParams(
            name="Product Catalog", file_path="/path/to/products.csv"
        )
        ```
    """

    name: str = Field(min_length=1, max_length=255)
    """Table name (1-255 characters)."""

    file_path: str
    """Path to local CSV file."""

    data_group_id: int | None = None
    """For replacing an existing table."""


class MarkLookupTableReadyParams(BaseModel):
    """Parameters for marking a lookup table as ready.

    Attributes:
        name: Table name (required).
        key: Primary key column name (required).
        data_group_id: For replacing an existing table.

    Example:
        ```python
        params = MarkLookupTableReadyParams(name="Products", key="product_id")
        ```
    """

    name: str
    """Table name."""

    key: str
    """Primary key column name."""

    data_group_id: int | None = None
    """For replacing an existing table."""


class LookupTableUploadUrl(BaseModel):
    """Response model for lookup table upload URL request.

    Attributes:
        url: Signed GCS upload URL.
        path: GCS path for registration.
        key: Primary key column name.

    Example:
        ```python
        upload = LookupTableUploadUrl(
            url="https://storage.googleapis.com/...",
            path="gs://bucket/path",
            key="id",
        )
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    url: str
    """Signed GCS upload URL."""

    path: str
    """GCS path for registration."""

    key: str
    """Primary key column name."""


class UpdateLookupTableParams(BaseModel):
    """Parameters for updating a lookup table.

    Attributes:
        name: New table name.

    Example:
        ```python
        params = UpdateLookupTableParams(name="Updated Catalog")
        ```
    """

    name: str | None = None
    """New table name."""


# =============================================================================
# Saved Metrics & Saved Behaviors
# =============================================================================
# Result models for the project-scoped /metrics and /behaviors App API
# collections. Reads are open: any ``type``, any ``math``, and unknown keys
# parse, because stored rows include shapes that no strict model accepts
# (legacy kinds, deprecated display and goal keys, maths outside the
# documented enum). The typed accessors read the ``definition`` by kind and
# return None or an empty list for a shape they do not know.


def _str_at(data: object, *keys: str) -> str | None:
    """Return the string at a nested key path, or None.

    Args:
        data: The root value, usually a definition dict.
        *keys: Mapping keys to follow in order.

    Returns:
        The value at the path when every step is a mapping and the value is
        a string; otherwise None.
    """
    for key in keys:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data if isinstance(data, str) else None


def _has_percentile(*measurements: object) -> bool:
    """Return whether any measurement holds a percentile value.

    Args:
        *measurements: Measurement mappings (raw overrides or a stored
            definition), or anything else, which counts as no value.

    Returns:
        ``True`` when one of them has a number (not a ``bool``) at
        ``"percentile"``.
    """
    for measurement in measurements:
        if not isinstance(measurement, Mapping):
            continue
        value = measurement.get("percentile")
        if isinstance(value, int | float) and not isinstance(value, bool):
            return True
    return False


class MetricDisplay(BaseModel):
    """Presentation settings stored with a saved metric.

    Mirrors the ``display`` object of a saved metric definition: number
    format, the good direction of a change, the chart axis, and the
    experiment sizing inputs. The wire keys are camelCase
    (``hideTrendline``, ``minimumDetectableEffect``, ``oneSided``); the
    fields are snake_case, and both names work at construction. The model is
    open: it keeps keys that it does not name, such as the ``chartType`` key
    that some stored rows carry.

    Attributes:
        prefix: Text before the value (for example ``"$"``).
        suffix: Text after the value (for example ``"%"``).
        precision: Number of decimal places (the server allows 0 to 8).
        abbrev: Whether large numbers are abbreviated (``1.2K``).
        direction: The good direction of a change (``"up"`` or ``"down"``).
        axis: Chart axis (``"primary"`` or ``"secondary"``).
        trendline: Whether the chart shows a trend line.
        hide_trendline: Whether the chart hides the trend line.
        minimum_detectable_effect: Experiment sizing input for this metric.
        one_sided: Whether an experiment tests this metric one-sided.
        power: Experiment statistical power for this metric.

    Example:
        ```python
        metric = ws.get_metric(104700)
        if metric.display is not None:
            print(metric.display.prefix, metric.display.precision)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow", populate_by_name=True)

    prefix: str | None = None
    """Text before the value."""

    suffix: str | None = None
    """Text after the value."""

    precision: int | None = None
    """Number of decimal places (0 to 8 on the server)."""

    abbrev: bool | None = None
    """Whether large numbers are abbreviated."""

    direction: str | None = None
    """The good direction of a change (``"up"`` or ``"down"``)."""

    axis: str | None = None
    """Chart axis (``"primary"`` or ``"secondary"``)."""

    trendline: bool | None = None
    """Whether the chart shows a trend line."""

    hide_trendline: bool | None = Field(default=None, alias="hideTrendline")
    """Whether the chart hides the trend line (wire key ``hideTrendline``)."""

    minimum_detectable_effect: float | None = Field(
        default=None, alias="minimumDetectableEffect"
    )
    """Experiment sizing input (wire key ``minimumDetectableEffect``)."""

    one_sided: bool | None = Field(default=None, alias="oneSided")
    """Whether an experiment tests this metric one-sided (wire key ``oneSided``)."""

    power: float | None = None
    """Experiment statistical power for this metric."""


class MetricGoal(BaseModel):
    """A goal of a saved metric: a label and dated target values.

    Read from ``SavedMetric.goals`` and written through ``CreateMetricParams``
    and ``UpdateMetricParams``. The deprecated goal keys ``unit`` and
    ``direction`` still appear in stored rows. The model keeps them as
    unknown keys (``model_extra``); the server no longer reads them, and the
    library never writes them.

    On a write, a goal without an ``id`` gets a new UUID, and a ``date`` or
    ``datetime`` checkpoint is written as a naive ISO timestamp
    (``"2026-12-31T00:00:00"``), the form the web app stores.

    Attributes:
        id: Goal identifier (a UUID string). ``None`` on a new goal.
        label: Goal label shown in the web app.
        checkpoints: ``(timestamp, value)`` pairs; the value is absolute.
        target_type: ``"absolute"`` or ``"relative"``.
        target_input: The value the user typed for the target, if any.

    Example:
        ```python
        metric = ws.get_metric(104700)
        for goal in metric.goals:
            print(goal.label, goal.checkpoints[-1])

        goal = MetricGoal(label="Q4", checkpoints=[(date(2026, 12, 31), 5000)])
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: str | None = None
    """Goal identifier (a UUID string). ``None`` on a new goal."""

    label: str
    """Goal label shown in the web app."""

    checkpoints: list[tuple[str | datetime | dt_date, float]] = Field(
        default_factory=list
    )
    """``(timestamp, value)`` pairs; the value is absolute.

    Stored goals read back with ISO timestamp strings.
    """

    target_type: str = "absolute"
    """``"absolute"`` or ``"relative"``."""

    target_input: float | None = None
    """The value the user typed for the target, if any."""


class SavedBehavior(BaseModel):
    """A saved behavior: a reusable "what users did", stored per project.

    Returned by :meth:`Workspace.list_behaviors` and
    :meth:`Workspace.get_behavior`. The wire ``type`` is ``simple``,
    ``funnel``, or ``retention``; the model accepts any string. The
    ``definition`` holds one key, ``behavior``, in the show-clause shape of
    the web app. Unknown keys (for example ``can_update_restricted``, which
    projects without sharing add) are kept via ``extra="allow"``.

    Attributes:
        id: Behavior identifier. Treat it as opaque.
        name: Behavior name (unique among active behaviors in the project).
        type: Behavior type (``simple``, ``funnel``, or ``retention``).
        description: Behavior description; the server can send ``None``.
        definition: The stored definition, ``{"behavior": {...}}``.
        created: Creation time (naive UTC).
        modified: Last modification time (naive UTC).
        created_by: The user who created the behavior.
        verified: Whether a user marked the behavior as verified.
        last_verified: When the behavior was last verified (naive UTC).
        last_verified_by: The user who last verified the behavior.
        is_visible: Whether the behavior is visible to the caller.
        is_locked: Whether the behavior is locked against edits.
        can_view: Whether the caller can view the behavior.
        can_update_basic: Whether the caller can edit the name and definition.
        can_share: Whether the caller can share the behavior.

    Example:
        ```python
        for behavior in ws.list_behaviors(behavior_type="funnel"):
            print(behavior.id, behavior.name, behavior.behavior_type)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Behavior identifier. Treat it as opaque."""

    name: str
    """Behavior name."""

    type: str
    """Behavior type (``simple``, ``funnel``, or ``retention``)."""

    description: str | None = None
    """Behavior description; the server can send ``None``."""

    definition: dict[str, Any]
    """The stored definition, ``{"behavior": {...}}``."""

    created: datetime | None = None
    """Creation time (naive UTC)."""

    modified: datetime | None = None
    """Last modification time (naive UTC)."""

    created_by: CohortCreator | None = None
    """The user who created the behavior (``{id, email, name}``)."""

    verified: bool = False
    """Whether a user marked the behavior as verified."""

    last_verified: datetime | None = None
    """When the behavior was last verified (naive UTC)."""

    last_verified_by: CohortCreator | None = None
    """The user who last verified the behavior (``{id, email, name}``)."""

    is_visible: bool | None = None
    """Whether the behavior is visible to the caller."""

    is_locked: bool | None = None
    """Whether the behavior is locked against edits."""

    can_view: bool | None = None
    """Whether the caller can view the behavior."""

    can_update_basic: bool | None = None
    """Whether the caller can edit the name and definition."""

    can_share: bool | None = None
    """Whether the caller can share the behavior."""

    @property
    def behavior_type(self) -> str | None:
        """The ``type`` inside the stored behavior definition.

        Returns:
            ``definition["behavior"]["type"]`` when it is a string (for
            example ``"funnel"``); otherwise None.
        """
        return _str_at(self.definition, "behavior", "type")

    def to_ref(self) -> BehaviorRef:
        """Return a reference to this saved behavior, for use in a query.

        Returns:
            A :class:`BehaviorRef` with ``id`` and ``type`` from this
            behavior. Pass it to ``query_funnel`` (type ``funnel``) or
            ``query_retention`` (type ``retention``).

        Raises:
            ParamValidationError: ``BR2_INVALID_TYPE`` when the stored type
                is not ``simple``, ``funnel``, or ``retention``.

        Example:
            ```python
            checkout = ws.get_behavior(3120)
            result = ws.query_funnel(checkout.to_ref(), last=90)
            ```
        """
        return BehaviorRef(
            self.id, cast(Literal["simple", "funnel", "retention"], self.type)
        )


class SavedMetric(BaseModel):
    """A saved metric: a behavior metric, a saved formula, or a warehouse metric.

    Returned by :meth:`Workspace.list_metrics` and
    :meth:`Workspace.get_metric`. One model covers all three kinds, because
    the server keeps them in one collection. The wire ``type`` is
    ``metric`` (a behavior metric), ``formula``, or ``warehouse``; old rows
    can have ``behavior``, and the model accepts any string. Unknown keys
    (for example ``allow_staff_override``) are kept via ``extra="allow"``.

    The definition shape depends on the kind:

    - ``metric``: ``{behavior, measurement, display?, goals?}``
    - ``formula``: ``{formula: {definition, referencedMetrics}, measurement?,
      display?, goals?}``
    - ``warehouse``: ``{query, metricType, aggregation?, syncInterval?, ...}``

    The typed accessors (:attr:`behavior_type`, :attr:`math`,
    :attr:`formula_expression`, :attr:`referenced_metric_ids`,
    :attr:`display`, :attr:`goals`) read the definition. Each one returns
    None or an empty list for a shape it does not know; none of them raises.

    The list endpoint also returns metrics that the caller cannot view, with
    full definitions; for those rows ``can_view`` is False.

    Attributes:
        id: Metric identifier. Treat it as opaque.
        name: Metric name (unique among active metrics in the project).
        type: Metric kind (``metric``, ``formula``, ``warehouse``, or
            legacy ``behavior``).
        description: Metric description (the server sends ``""`` when empty).
        definition: The stored definition; its shape depends on ``type``.
        created: Creation time (naive UTC).
        modified: Last modification time (naive UTC).
        created_by: The user who created the metric.
        owned_by: The owner, when one is set.
        contacts: The owner email in a one-item list, or an empty list.
        verified: Whether a user marked the metric as verified.
        last_verified: When the metric was last verified (naive UTC).
        last_verified_by: The user who last verified the metric.
        warehouse_source_id: The warehouse source, for warehouse metrics only.
        is_visible: Whether the metric is visible to the caller.
        is_locked: Whether the metric is locked against edits.
        can_view: Whether the caller can view the metric.
        can_update_basic: Whether the caller can edit the name and definition.
        can_share: Whether the caller can share the metric.

    Example:
        ```python
        for metric in ws.list_metrics(verified=True):
            print(metric.id, metric.type, metric.name, metric.math)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    id: int
    """Metric identifier. Treat it as opaque."""

    name: str
    """Metric name."""

    type: str
    """Metric kind (``metric``, ``formula``, ``warehouse``, or legacy ``behavior``)."""

    description: str = ""
    """Metric description (the server sends ``""`` when empty)."""

    definition: dict[str, Any]
    """The stored definition; its shape depends on ``type``."""

    created: datetime | None = None
    """Creation time (naive UTC)."""

    modified: datetime | None = None
    """Last modification time (naive UTC)."""

    created_by: CohortCreator | None = None
    """The user who created the metric (``{id, email, name}``)."""

    owned_by: CohortCreator | None = None
    """The owner (``{id, email, name}``), when one is set."""

    contacts: list[str] = Field(default_factory=list)
    """The owner email in a one-item list, or an empty list."""

    verified: bool = False
    """Whether a user marked the metric as verified."""

    last_verified: datetime | None = None
    """When the metric was last verified (naive UTC)."""

    last_verified_by: CohortCreator | None = None
    """The user who last verified the metric (``{id, email, name}``)."""

    warehouse_source_id: int | None = None
    """The warehouse source, for warehouse metrics only."""

    is_visible: bool | None = None
    """Whether the metric is visible to the caller."""

    is_locked: bool | None = None
    """Whether the metric is locked against edits."""

    can_view: bool | None = None
    """Whether the caller can view the metric."""

    can_update_basic: bool | None = None
    """Whether the caller can edit the name and definition."""

    can_share: bool | None = None
    """Whether the caller can share the metric."""

    @property
    def behavior_type(self) -> str | None:
        """The behavior type of a behavior metric.

        Returns:
            ``definition["behavior"]["type"]`` when it is a string (for
            example ``"event"``, ``"simple"``, ``"funnel"``, ``"retention"``,
            ``"cohort"``, or ``"people"``); otherwise None, as for formulas
            and warehouse metrics.
        """
        return _str_at(self.definition, "behavior", "type")

    @property
    def math(self) -> str | None:
        """The aggregation of the metric.

        Returns:
            ``definition["measurement"]["math"]`` when it is a string (any
            value, known to the library or not); otherwise None.
        """
        return _str_at(self.definition, "measurement", "math")

    @property
    def formula_expression(self) -> str | None:
        """The expression of a saved formula.

        Returns:
            ``definition["formula"]["definition"]`` when it is a string (for
            example ``"A / B * 100"``); otherwise None.
        """
        return _str_at(self.definition, "formula", "definition")

    @property
    def referenced_metric_ids(self) -> list[int]:
        """The ids of the saved metrics that a saved formula uses as operands.

        An operand refers to a saved metric through its integer ``id``, or
        through the string ``metric_id`` that the server adds in responses.
        Inline operands have no id and are not listed, and neither are
        operands whose ``metric_id`` does not convert to an integer.

        Returns:
            Each id once, in first-use order. An empty list for a metric that
            is not a formula or for a shape the accessor does not know.
        """
        formula = self.definition.get("formula")
        operands = (
            formula.get("referencedMetrics") if isinstance(formula, dict) else None
        )
        if not isinstance(operands, list):
            return []
        ids: list[int] = []
        for operand in operands:
            if not isinstance(operand, dict):
                continue
            raw_id = operand.get("id")
            metric_id: int | None = None
            if isinstance(raw_id, int) and not isinstance(raw_id, bool):
                metric_id = raw_id
            else:
                raw_str = operand.get("metric_id")
                if isinstance(raw_str, str) and raw_str.isdigit():
                    # isdigit() accepts superscripts, and int() refuses
                    # strings past Python's digit limit.
                    try:
                        metric_id = int(raw_str)
                    except ValueError:
                        continue
            if metric_id is not None and metric_id not in ids:
                ids.append(metric_id)
        return ids

    @property
    def display(self) -> MetricDisplay | None:
        """The presentation settings of the metric.

        Returns:
            ``definition["display"]`` parsed as :class:`MetricDisplay`, or
            None when it is absent or has a shape the model cannot read.
        """
        raw = self.definition.get("display")
        if not isinstance(raw, dict):
            return None
        try:
            return MetricDisplay.model_validate(raw)
        except _PydanticValidationError:
            return None

    @property
    def goals(self) -> list[MetricGoal]:
        """The goals of the metric.

        Returns:
            Each entry of ``definition["goals"]`` that parses as
            :class:`MetricGoal`, in stored order. Entries that do not parse
            are left out; ``definition["goals"]`` still holds every entry. An
            empty list when the metric has no goals.
        """
        raw = self.definition.get("goals")
        if not isinstance(raw, list):
            return []
        goals: list[MetricGoal] = []
        for entry in raw:
            try:
                goals.append(MetricGoal.model_validate(entry))
            except _PydanticValidationError:
                continue
        return goals

    def to_ref(
        self,
        *,
        label: str | None = None,
        math: MathType | FunnelMathType | RetentionMathType | None = None,
        property: str | CustomPropertyRef | InlineCustomProperty | None = None,
        per_user: PerUserAggregation | None = None,
        percentile_value: int | float | None = None,
        segment_method: SegmentMethod | None = None,
        funnel_order: FunnelOrder | None = None,
        step_index: int | None = None,
        bucket_index: int | None = None,
        hidden: bool | None = None,
        overrides: Mapping[str, Any] | None = None,
    ) -> MetricRef:
        """Return a reference to this saved metric, for use in a query.

        The reference takes the id and the kind of the saved metric. The
        keyword arguments are the typed overrides of :class:`MetricRef` and
        change the saved definition for one query only.

        Args:
            label: Series name for this query.
            math: Aggregation override.
            property: Property override for property math.
            per_user: Per-user pre-aggregation override.
            percentile_value: Percentile override.
            segment_method: Counting override: ``"all"`` or ``"first"``.
            funnel_order: Step order override for a saved funnel metric.
            step_index: Funnel step override for a saved funnel metric.
            bucket_index: Bucket override for a saved retention metric.
            hidden: Whether the chart hides this series.
            overrides: Raw overrides, deep-merged after the typed fields.

        Returns:
            A :class:`MetricRef` with ``id`` and ``type`` from this metric.

        Raises:
            ParamValidationError: ``MR5_INVALID_TYPE`` for a legacy kind
                (such as ``behavior``) that the server does not run by
                reference, any :class:`MetricRef` guard on the arguments
                (these run first, so an ``overrides`` that is not a mapping
                gets ``MR7_INVALID_OVERRIDE``), or
                ``V26_PERCENTILE_REQUIRES_VALUE`` when ``math="percentile"``
                has no percentile value in the arguments, the raw overrides,
                or the stored measurement (a saved metric holds its
                definition, so this check is exact; a bare
                :class:`MetricRef` cannot make it).

        Example:
            ```python
            signup_rate = ws.get_metric(88999)
            result = ws.query(signup_rate.to_ref(segment_method="first"))
            ```
        """
        if self.type not in _METRIC_REF_KINDS:
            raise ParamValidationError(
                f"Saved metric {self.id} has kind {self.type!r}, which the "
                f"server does not run by reference. Only kinds "
                f"{sorted(_METRIC_REF_KINDS)} can be queried by id; send its "
                f"definition inline instead.",
                code="MR5_INVALID_TYPE",
            )
        # Build the reference first: its guards report a malformed argument
        # (MR7 for an overrides that is not a mapping), and after them
        # ref.overrides is a mapping or None. A math on a formula or
        # warehouse kind is refused there too (MR6).
        ref = MetricRef(
            self.id,
            type=cast(Literal["metric", "formula", "warehouse"], self.type),
            label=label,
            math=math,
            property=property,
            per_user=per_user,
            percentile_value=percentile_value,
            segment_method=segment_method,
            funnel_order=funnel_order,
            step_index=step_index,
            bucket_index=bucket_index,
            hidden=hidden,
            overrides=overrides,
        )
        if (
            math == "percentile"
            and percentile_value is None
            and not _has_percentile(
                ref.overrides.get("measurement") if ref.overrides else None,
                self.definition.get("measurement"),
            )
        ):
            raise ParamValidationError(
                f"Saved metric {self.id} stores no percentile value, so "
                "math='percentile' needs one: pass percentile_value, for "
                "example to_ref(math='percentile', percentile_value=95)",
                code="V26_PERCENTILE_REQUIRES_VALUE",
            )
        return ref

    def to_raw_definition(self) -> RawMetricDefinition:
        """Return the stored definition as a write value, for a copy.

        The value holds a copy of the definition, the kind, and (for a
        warehouse metric) the warehouse source, which the server keeps
        outside the definition. A legacy ``behavior`` kind becomes
        ``metric``, as in the kind check of ``update_metric``.

        Returns:
            A :class:`RawMetricDefinition` for
            :class:`CreateMetricParams` or :class:`UpdateMetricParams`.

        Raises:
            ParamValidationError: The stored kind is not one that a create
                accepts (``SM4_SCHEMA``).

        Example:
            ```python
            source = ws.get_metric(118228)
            ws.create_metric(mp.CreateMetricParams(
                name=f"{source.name} (copy)",
                definition=source.to_raw_definition(),
            ))
            ```
        """
        kind = "metric" if self.type == "behavior" else self.type
        if kind not in _SAVED_METRIC_KINDS:
            raise ParamValidationError(
                f"Saved metric {self.id} has kind {self.type!r}, which no "
                f"create accepts. The kinds are {list(_SAVED_METRIC_KINDS)} "
                f"(a legacy 'behavior' kind counts as 'metric').",
                code="SM4_SCHEMA",
                details={"path": "type", "id": self.id, "type": self.type},
            )
        return RawMetricDefinition(
            cast(Literal["metric", "formula", "warehouse"], kind),
            copy.deepcopy(self.definition),
            warehouse_source_id=(
                self.warehouse_source_id if kind == "warehouse" else None
            ),
        )


# =============================================================================
# Schema Registry Types (Phase 028)
# =============================================================================


class SchemaEntry(BaseModel):
    """A schema registry entry for an event, custom event, or profile.

    Represents a JSON Schema Draft 7 definition registered in the
    Mixpanel schema registry. Used for both API responses and as entries
    in bulk create/update operations.

    Attributes:
        entity_type: Entity type ("event", "custom_event", "profile").
        name: Entity name (event name or "$user" for profile).
        version: Schema version in YYYY-MM-DD format.
        schema_definition: JSON Schema Draft 7 definition (API field: schemaJson).

    Example:
        ```python
        entry = SchemaEntry(
            entity_type="event",
            name="Purchase",
            schema_definition={"properties": {"amount": {"type": "number"}}},
        )
        # Or using the API alias:
        entry = SchemaEntry(
            entityType="event", name="Purchase",
            schemaJson={"properties": {"amount": {"type": "number"}}},
        )
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    entity_type: str
    """Entity type: "event", "custom_event", or "profile"."""

    name: str
    """Entity name (event name or "$user" for profile)."""

    version: str | None = None
    """Schema version in YYYY-MM-DD format."""

    schema_definition: dict[str, Any] = Field(alias="schemaJson")
    """JSON Schema Draft 7 definition (API field: schemaJson)."""


class BulkCreateSchemasParams(BaseModel):
    """Parameters for bulk-creating schemas in the registry.

    Attributes:
        entries: Schema entries to create.
        truncate: If true, delete all existing schemas of entity_type
            before inserting.
        entity_type: Entity type for all entries (only "event" supported
            for batch operations).

    Example:
        ```python
        params = BulkCreateSchemasParams(
            entries=[
                SchemaEntry(name="Login", entity_type="event", schema_definition={...}),
            ],
            truncate=True,
            entity_type="event",
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    entries: list[SchemaEntry]
    """Schema entries to create."""

    truncate: bool | None = None
    """If true, delete all existing schemas of entity_type before inserting."""

    entity_type: str | None = None
    """Entity type for all entries (only "event" supported for batch)."""


class BulkCreateSchemasResponse(BaseModel):
    """Response from a bulk schema creation operation.

    Attributes:
        added: Number of schemas added.
        deleted: Number of schemas deleted (from truncate).

    Example:
        ```python
        resp = BulkCreateSchemasResponse(added=5, deleted=3)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    added: int
    """Number of schemas added."""

    deleted: int
    """Number of schemas deleted (from truncate)."""


class BulkPatchResult(BaseModel):
    """Per-entry result from a bulk schema update operation.

    Attributes:
        entity_type: Entity type processed.
        name: Entity name processed.
        status: Result status ("ok" or "error").
        error: Error message if status is "error".

    Example:
        ```python
        result = BulkPatchResult(
            entity_type="event", name="Login", status="ok"
        )
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    entity_type: str
    """Entity type processed."""

    name: str
    """Entity name processed."""

    status: str
    """Result status ("ok" or "error")."""

    error: str | None = None
    """Error message if status is "error"."""


class DeleteSchemasResponse(BaseModel):
    """Response from a schema deletion operation.

    Attributes:
        delete_count: Number of schemas deleted.

    Example:
        ```python
        resp = DeleteSchemasResponse(delete_count=3)
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    delete_count: int
    """Number of schemas deleted."""


# =============================================================================
# Schema Enforcement Types (Phase 028)
# =============================================================================


class SchemaEnforcementConfig(BaseModel):
    """Schema enforcement configuration for a project.

    Controls how Mixpanel handles events that don't match defined schemas.

    Attributes:
        id: Config ID.
        last_modified: Last modification timestamp.
        last_modified_by: User who last modified.
        rule_event: Enforcement action ("Warn and Accept", "Warn and Hide",
            "Warn and Drop").
        notification_emails: Notification recipients.
        events: Event enforcement rules.
        common_properties: Common property rules.
        user_properties: User property rules.
        initialized_by: User who initialized.
        initialized_from: Initialization start date.
        initialized_to: Initialization end date.
        state: Enforcement state ("planned" or "ingested").

    Example:
        ```python
        config = SchemaEnforcementConfig(
            id=1, rule_event="Warn and Accept", state="ingested"
        )
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    id: int | None = None
    """Config ID."""

    last_modified: str | None = None
    """Last modification timestamp."""

    last_modified_by: dict[str, Any] | None = None
    """User who last modified."""

    rule_event: str | None = None
    """Enforcement action: "Warn and Accept", "Warn and Hide", "Warn and Drop"."""

    notification_emails: list[str] | None = None
    """Notification recipients."""

    events: list[dict[str, Any]] | None = None
    """Event enforcement rules."""

    common_properties: list[dict[str, Any]] | None = None
    """Common property rules."""

    user_properties: list[dict[str, Any]] | None = None
    """User property rules."""

    initialized_by: dict[str, Any] | None = None
    """User who initialized."""

    initialized_from: str | None = None
    """Initialization start date."""

    initialized_to: str | None = None
    """Initialization end date."""

    state: str | None = None
    """Enforcement state ("planned" or "ingested")."""


class InitSchemaEnforcementParams(BaseModel):
    """Parameters for initializing schema enforcement.

    Attributes:
        rule_event: Enforcement action ("Warn and Accept", "Warn and Hide",
            "Warn and Drop").

    Example:
        ```python
        params = InitSchemaEnforcementParams(rule_event="Warn and Accept")
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    rule_event: str
    """Enforcement action."""


class UpdateSchemaEnforcementParams(BaseModel):
    """Parameters for partially updating schema enforcement.

    Attributes:
        notification_emails: Updated notification recipients.
        rule_event: Updated enforcement action.
        events: Updated event list.
        properties: Updated property map.

    Example:
        ```python
        params = UpdateSchemaEnforcementParams(
            rule_event="Warn and Drop",
            notification_emails=["data-team@example.com"],
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    notification_emails: list[str] | None = None
    """Updated notification recipients."""

    rule_event: str | None = None
    """Updated enforcement action."""

    events: list[str] | None = None
    """Updated event list."""

    properties: dict[str, list[str]] | None = None
    """Updated property map."""


class ReplaceSchemaEnforcementParams(BaseModel):
    """Parameters for fully replacing schema enforcement configuration.

    All fields are required since this is a full replacement.

    Attributes:
        common_properties: Full common property rules.
        user_properties: Full user property rules.
        events: Full event rules.
        rule_event: Enforcement action.
        notification_emails: Notification recipients.
        schema_id: Schema definition ID.

    Example:
        ```python
        params = ReplaceSchemaEnforcementParams(
            events=[...],
            common_properties=[...],
            user_properties=[...],
            rule_event="Warn and Hide",
            notification_emails=["admin@example.com"],
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    common_properties: list[dict[str, Any]]
    """Full common property rules."""

    user_properties: list[dict[str, Any]]
    """Full user property rules."""

    events: list[dict[str, Any]]
    """Full event rules."""

    rule_event: str
    """Enforcement action."""

    notification_emails: list[str]
    """Notification recipients."""

    schema_id: int | None = None
    """Schema definition ID."""


# =============================================================================
# Data Audit Types (Phase 028)
# =============================================================================


class AuditViolation(BaseModel):
    """A single violation found during a data audit.

    Attributes:
        violation: Violation type (e.g., "Unexpected Event",
            "Missing Property", "Unexpected Type for Property").
        name: Property or event name.
        platform: Platform ("iOS", "Android", "Web").
        version: Version string.
        count: Number of occurrences.
        event: Event name (for property violations).
        sensitive: Whether property is marked sensitive.
        property_type_error: Type mismatch description.

    Example:
        ```python
        v = AuditViolation(
            violation="Unexpected Event", name="DebugLog", count=42
        )
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    violation: str
    """Violation type."""

    name: str
    """Property or event name."""

    platform: str | None = None
    """Platform: "iOS", "Android", "Web"."""

    version: str | None = None
    """Version string."""

    count: int
    """Number of occurrences."""

    event: str | None = None
    """Event name (for property violations)."""

    sensitive: bool | None = None
    """Whether property is marked sensitive."""

    property_type_error: str | None = None
    """Type mismatch description."""


class AuditResponse(BaseModel):
    """Response from a data audit operation.

    Contains a list of schema violations and the timestamp when
    the audit was computed.

    Attributes:
        violations: List of audit violations.
        computed_at: Timestamp of audit computation.

    Example:
        ```python
        resp = AuditResponse(
            violations=[
                AuditViolation(violation="Unexpected Event", name="Debug", count=1)
            ],
            computed_at="2026-04-01T12:00:00Z",
        )
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    violations: list[AuditViolation]
    """List of audit violations."""

    computed_at: str
    """Timestamp of audit computation."""


# =============================================================================
# Data Volume Anomaly Types (Phase 028)
# =============================================================================


class DataVolumeAnomaly(BaseModel):
    """A detected data volume anomaly.

    Attributes:
        id: Anomaly ID.
        timestamp: Detection timestamp.
        actual_count: Actual observed count.
        predicted_upper: Upper bound of prediction.
        predicted_lower: Lower bound of prediction.
        percent_variance: Variance percentage.
        status: Anomaly status ("open" or "dismissed").
        project: Project ID.
        event: Event ID.
        event_name: Event name.
        property: Property ID.
        property_name: Property name.
        metric: Metric ID.
        metric_name: Metric name.
        metric_type: Metric type.
        primary_type: Primary anomaly type.
        drift_types: Drift type details.
        anomaly_class: Anomaly class ("Event", "Property",
            "PropertyTypeDrift", "Metric").

    Example:
        ```python
        anomaly = DataVolumeAnomaly(
            id=1, actual_count=1000, predicted_upper=500,
            predicted_lower=100, percent_variance="100%",
            status="open", project=12345, anomaly_class="Event",
        )
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    id: int
    """Anomaly ID."""

    timestamp: str | None = None
    """Detection timestamp."""

    actual_count: int
    """Actual observed count."""

    predicted_upper: int
    """Upper bound of prediction."""

    predicted_lower: int
    """Lower bound of prediction."""

    percent_variance: str
    """Variance percentage."""

    status: str
    """Anomaly status ("open" or "dismissed")."""

    project: int
    """Project ID."""

    event: int | None = None
    """Event ID."""

    event_name: str | None = None
    """Event name."""

    property: int | None = None
    """Property ID."""

    property_name: str | None = None
    """Property name."""

    metric: int | None = None
    """Metric ID."""

    metric_name: str | None = None
    """Metric name."""

    metric_type: str | None = None
    """Metric type."""

    primary_type: str | None = None
    """Primary anomaly type."""

    drift_types: dict[str, Any] | None = None
    """Drift type details."""

    anomaly_class: str
    """Anomaly class: "Event", "Property", "PropertyTypeDrift", "Metric"."""


class UpdateAnomalyParams(BaseModel):
    """Parameters for updating a single anomaly status.

    Attributes:
        id: Anomaly ID.
        status: New status ("open" or "dismissed").
        anomaly_class: Anomaly class.

    Example:
        ```python
        params = UpdateAnomalyParams(
            id=123, status="dismissed", anomaly_class="Event"
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: int
    """Anomaly ID."""

    status: str
    """New status: "open" or "dismissed"."""

    anomaly_class: str
    """Anomaly class."""


class BulkAnomalyEntry(BaseModel):
    """A single entry in a bulk anomaly update.

    Attributes:
        id: Anomaly ID.
        anomaly_class: Anomaly class.

    Example:
        ```python
        entry = BulkAnomalyEntry(id=123, anomaly_class="Event")
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: int
    """Anomaly ID."""

    anomaly_class: str
    """Anomaly class."""


class BulkUpdateAnomalyParams(BaseModel):
    """Parameters for bulk-updating anomaly statuses.

    Attributes:
        anomalies: Anomalies to update.
        status: New status for all ("open" or "dismissed").

    Example:
        ```python
        params = BulkUpdateAnomalyParams(
            anomalies=[BulkAnomalyEntry(id=1, anomaly_class="Event")],
            status="dismissed",
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    anomalies: list[BulkAnomalyEntry]
    """Anomalies to update."""

    status: str
    """New status for all."""


# =============================================================================
# Event Deletion Request Types (Phase 028)
# =============================================================================


class EventDeletionRequest(BaseModel):
    """An event deletion request with lifecycle status.

    Attributes:
        id: Request ID.
        display_name: Display name.
        event_name: Event to delete.
        from_date: Start date.
        to_date: End date.
        filters: Deletion filters.
        status: Request status ("Submitted", "Processing", "Completed", "Failed").
        deleted_events_count: Count of deleted events.
        created: Creation timestamp.
        requesting_user: User who requested.

    Example:
        ```python
        req = EventDeletionRequest(
            id=1, event_name="Test", from_date="2026-01-01",
            to_date="2026-01-31", status="Submitted",
            deleted_events_count=0, created="2026-04-01",
            requesting_user={"id": 1},
        )
        ```
    """

    model_config = ConfigDict(
        frozen=True, extra="allow", alias_generator=to_camel, populate_by_name=True
    )

    id: int
    """Request ID."""

    display_name: str | None = None
    """Display name."""

    event_name: str
    """Event to delete."""

    from_date: str
    """Start date."""

    to_date: str
    """End date."""

    filters: dict[str, Any] | None = None
    """Deletion filters (dict when populated, None when absent)."""

    @field_validator("filters", mode="before")
    @classmethod
    def _normalize_filters(
        cls,
        v: dict[str, Any] | list[Any] | None,
    ) -> dict[str, Any] | None:
        """Coerce empty list from API to None."""
        if not isinstance(v, list):
            return v
        if len(v) == 0:
            return None
        # Non-empty list is unexpected; wrap in dict for forward compatibility.
        return {"items": v}

    status: str
    """Request status: "Submitted", "Processing", "Completed", "Failed"."""

    deleted_events_count: int
    """Count of deleted events."""

    created: str
    """Creation timestamp."""

    requesting_user: dict[str, Any]
    """User who requested."""


class CreateDeletionRequestParams(BaseModel):
    """Parameters for creating an event deletion request.

    Attributes:
        from_date: Start date (YYYY-MM-DD or datetime).
        to_date: End date.
        event_name: Event name to delete.
        filters: Optional deletion filters.

    Example:
        ```python
        params = CreateDeletionRequestParams(
            event_name="Test Event",
            from_date="2026-01-01",
            to_date="2026-01-31",
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    from_date: str
    """Start date (YYYY-MM-DD or datetime)."""

    to_date: str
    """End date."""

    event_name: str
    """Event name to delete."""

    filters: dict[str, Any] | None = None
    """Optional deletion filters."""


class PreviewDeletionFiltersParams(BaseModel):
    """Parameters for previewing event deletion filters.

    This is a read-only operation that shows what events would match.

    Attributes:
        event_name: Event name.
        from_date: Start date.
        to_date: End date.
        filters: Optional filters.

    Example:
        ```python
        params = PreviewDeletionFiltersParams(
            event_name="Test Event",
            from_date="2026-01-01",
            to_date="2026-01-31",
        )
        ```
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    event_name: str
    """Event name."""

    from_date: str
    """Start date."""

    to_date: str
    """End date."""

    filters: dict[str, Any] | None = None
    """Optional filters."""


# =============================================================================
# Profile Page Result (API pagination)
# =============================================================================


@dataclass(frozen=True)
class ProfilePageResult:
    """Result from fetching a single page of profiles.

    Contains the profiles from one page of the Engage API along with
    pagination metadata for fetching subsequent pages.

    Attributes:
        profiles: List of profile dictionaries from this page.
        session_id: Session ID for fetching next page, None if no more pages.
        page: Zero-based page index that was fetched.
        has_more: True if there are more pages to fetch.
        total: Total number of profiles matching the query across all pages.
        page_size: Number of profiles per page (typically 1000).

    Example:
        ```python
        # Fetch first page to get pagination metadata
        result = api_client.export_profiles_page(page=0)
        all_profiles = list(result.profiles)

        # Pre-compute total pages for parallel fetching
        total_pages = result.num_pages
        print(f"Fetching {total_pages} pages ({result.total} profiles)")

        # Continue fetching if more pages
        while result.has_more:
            result = api_client.export_profiles_page(
                page=result.page + 1,
                session_id=result.session_id,
            )
            all_profiles.extend(result.profiles)
        ```
    """

    profiles: list[dict[str, Any]]
    """List of profile dictionaries from this page."""

    session_id: str | None
    """Session ID for fetching next page, None if no more pages."""

    page: int
    """Zero-based page index that was fetched."""

    has_more: bool
    """True if there are more pages to fetch."""

    total: int
    """Total number of profiles matching the query across all pages."""

    page_size: int
    """Number of profiles per page (typically 1000)."""

    @property
    def num_pages(self) -> int:
        """Calculate total number of pages needed.

        Uses ceiling division to ensure partial pages are counted.

        Returns:
            Total pages needed to fetch all profiles.
            Returns 0 if total is 0 (empty result set).

        Example:
            ```python
            result = api_client.export_profiles_page(page=0)
            # If total=5432 and page_size=1000, num_pages=6
            for page_idx in range(1, result.num_pages):
                # Fetch remaining pages...
            ```
        """
        if self.total == 0:
            return 0
        return math.ceil(self.total / self.page_size)

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with all page result fields including pagination metadata.
        """
        return {
            "profiles": self.profiles,
            "session_id": self.session_id,
            "page": self.page,
            "has_more": self.has_more,
            "profile_count": len(self.profiles),
            "total": self.total,
            "page_size": self.page_size,
            "num_pages": self.num_pages,
        }


# =============================================================================
# Custom Property Query Types (Phase 037)
# =============================================================================


@dataclass(frozen=True)
class PropertyInput:
    """A raw property reference mapping a formula variable to a named property.

    Used as an entry in :attr:`InlineCustomProperty.inputs` to bind a
    formula variable (A-Z) to a concrete Mixpanel event or user property.

    Attributes:
        name: The raw property name (e.g., ``"price"``, ``"$browser"``).
        type: Property data type. Default: ``"string"``.
        resource_type: Property domain — ``"event"`` or ``"user"``.
            Uses singular form to match Mixpanel's ``composedProperties``
            schema. Default: ``"event"``.

    Example:
        ```python
        from mixpanel_headless import PropertyInput

        pi = PropertyInput("price", type="number")
        pi_user = PropertyInput("email", resource_type="user")
        ```
    """

    name: str
    """The raw property name."""

    type: Literal["string", "number", "boolean", "datetime", "list"] = "string"
    """Property data type."""

    resource_type: Literal["event", "user"] = "event"
    """Property domain (singular form for composedProperties schema)."""


@dataclass(frozen=True)
class InlineCustomProperty:
    """An ephemeral computed property defined by a formula and input references.

    Defines a custom property inline at query time without persisting it
    to Mixpanel. The formula uses variables (A-Z) that map to concrete
    properties via the ``inputs`` dict.

    Can be used in ``GroupBy.property``, ``Filter`` class methods, and
    ``Metric.property`` to compute derived values on the fly.

    Attributes:
        formula: Expression in Mixpanel's formula language (max 20,000 chars).
        inputs: Mapping from single uppercase letters (A-Z) to property
            references.
        property_type: Result type of the formula. ``None`` defers to
            the containing type (e.g., ``GroupBy.property_type``).
            Default: ``None``.
        resource_type: Data domain — ``"events"`` or ``"people"``.
            Uses plural form to match Mixpanel's top-level
            ``customProperty`` schema. Default: ``"events"``.

    Example:
        ```python
        from mixpanel_headless import InlineCustomProperty, PropertyInput

        # Explicit construction
        icp = InlineCustomProperty(
            formula="A * B",
            inputs={
                "A": PropertyInput("price", type="number"),
                "B": PropertyInput("quantity", type="number"),
            },
            property_type="number",
        )

        # Convenience constructor for all-numeric inputs
        icp = InlineCustomProperty.numeric("A * B", A="price", B="quantity")
        ```
    """

    formula: str
    """Expression in Mixpanel's formula language."""

    inputs: dict[str, PropertyInput]
    """Mapping from single uppercase letters (A-Z) to property references."""

    property_type: Literal["string", "number", "boolean", "datetime"] | None = None
    """Result type of the formula; None defers to containing type."""

    resource_type: Literal["events", "people"] = "events"
    """Data domain (plural form for top-level customProperty schema)."""

    @classmethod
    def numeric(
        cls,
        formula: str,
        /,
        **properties: str,
    ) -> InlineCustomProperty:
        """Create an all-numeric-input inline custom property.

        Convenience constructor that creates ``PropertyInput`` entries
        with ``type="number"`` and ``resource_type="event"`` for each
        keyword argument, and sets ``property_type="number"``.

        Args:
            formula: Expression in Mixpanel's formula language.
            **properties: Mapping of variable letters to property names.
                Each key becomes an input key, each value becomes the
                property name.

        Returns:
            InlineCustomProperty with all-numeric inputs and
            ``property_type="number"``.

        Example:
            ```python
            # Revenue = price * quantity
            icp = InlineCustomProperty.numeric("A * B", A="price", B="quantity")
            assert icp.inputs["A"].type == "number"
            assert icp.property_type == "number"
            ```
        """
        inputs = {
            key: PropertyInput(name=value, type="number")
            for key, value in properties.items()
        }
        return cls(
            formula=formula,
            inputs=inputs,
            property_type="number",
        )


@dataclass(frozen=True)
class CustomPropertyRef:
    """A reference to a persisted custom property by its integer ID.

    Used in ``GroupBy.property``, ``Filter`` class methods, and
    ``Metric.property`` to reference a custom property that was
    previously created and saved in Mixpanel.

    Attributes:
        id: The custom property's server-assigned ID (must be positive).

    Example:
        ```python
        from mixpanel_headless import CustomPropertyRef, GroupBy

        ref = CustomPropertyRef(42)
        g = GroupBy(property=ref, property_type="number")
        ```
    """

    id: int
    """The custom property's server-assigned ID."""


PropertySpec = str | CustomPropertyRef | InlineCustomProperty
"""Union type for property specifications in query parameters.

Accepted wherever a property can be specified: ``Metric.property``,
``GroupBy.property``, and ``Filter`` class method ``property`` parameters.
"""


# =============================================================================
# Query API Types (Phase 029)
# =============================================================================

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
"""Regex for YYYY-MM-DD date format validation."""


@dataclass(frozen=True)
class TimeComparison:
    """Overlay a comparison time period on insights, funnel, or retention queries.

    Enables period-over-period analysis by specifying how the comparison
    window is determined. Three modes are supported:

    - **relative**: Compare against a prior period offset by ``unit``
      (e.g. previous month, previous week).
    - **absolute-start**: Compare against a window starting on a fixed
      date (``date``), running the same duration as the primary range.
    - **absolute-end**: Compare against a window ending on a fixed date.

    Use the factory class methods rather than constructing directly:

    - ``TimeComparison.relative(unit)``
    - ``TimeComparison.absolute_start(date)``
    - ``TimeComparison.absolute_end(date)``

    Attributes:
        type: Discriminant — ``"relative"``, ``"absolute-start"``, or
            ``"absolute-end"``.
        unit: Time unit for relative comparison. Required when
            ``type="relative"``, must be ``None`` otherwise.
        date: ISO date (YYYY-MM-DD) for absolute comparison. Required
            when ``type`` is ``"absolute-start"`` or ``"absolute-end"``,
            must be ``None`` otherwise.

    Raises:
        ParamValidationError: If validation rules TC0-TC3b are violated
            during construction (codes ``TC0_INVALID_TYPE``,
            ``TC1_REQUIRES_UNIT``, ``TC1B_INVALID_UNIT``,
            ``TC1_REJECTS_DATE``, ``TC2_REQUIRES_DATE``,
            ``TC2_REJECTS_UNIT``, ``TC3_DATE_FORMAT``,
            ``TC3B_DATE_INVALID``).

    Example:
        ```python
        from mixpanel_headless.types import TimeComparison

        # Compare against previous month
        tc = TimeComparison.relative("month")

        # Compare against window starting on a fixed date
        tc = TimeComparison.absolute_start("2026-01-01")

        # Compare against window ending on a fixed date
        tc = TimeComparison.absolute_end("2026-12-31")
        ```
    """

    type: TimeComparisonType
    """Discriminant — ``"relative"``, ``"absolute-start"``, or ``"absolute-end"``."""

    unit: TimeComparisonUnit | None = None
    """Time unit for relative comparison (day, week, month, quarter, year)."""

    date: str | None = None
    """ISO date (YYYY-MM-DD) for absolute comparison."""

    def __post_init__(self) -> None:
        """Validate construction arguments (rules TC1-TC3).

        Raises:
            ParamValidationError: If type is invalid
                (``TC0_INVALID_TYPE``),
                type="relative" and unit is None (``TC1_REQUIRES_UNIT``),
                unit is invalid (``TC1B_INVALID_UNIT``),
                type="relative" and date is set (``TC1_REJECTS_DATE``),
                type is absolute and date is None (``TC2_REQUIRES_DATE``),
                type is absolute and unit is set (``TC2_REJECTS_UNIT``),
                date is not YYYY-MM-DD (``TC3_DATE_FORMAT``),
                or date is not a valid calendar date
                (``TC3B_DATE_INVALID``).
        """
        # TC0: type must be a valid TimeComparisonType
        valid_types = {"relative", "absolute-start", "absolute-end"}
        if self.type not in valid_types:
            raise ParamValidationError(
                f"TimeComparison type must be one of {sorted(valid_types)}, "
                f"got {self.type!r}",
                code="TC0_INVALID_TYPE",
            )
        if self.type == "relative":
            # TC1: relative requires unit, rejects date
            if self.unit is None:
                raise ParamValidationError(
                    "TimeComparison type='relative' requires unit to be set "
                    "(e.g., TimeComparison.relative('month'))",
                    code="TC1_REQUIRES_UNIT",
                )
            # TC1b: unit must be a valid TimeComparisonUnit
            valid_units = {"day", "week", "month", "quarter", "year"}
            if self.unit not in valid_units:
                raise ParamValidationError(
                    f"TimeComparison unit must be one of {sorted(valid_units)}, "
                    f"got {self.unit!r}",
                    code="TC1B_INVALID_UNIT",
                )
            if self.date is not None:
                raise ParamValidationError(
                    "TimeComparison type='relative' does not accept date; "
                    "use absolute-start or absolute-end for date-based comparison",
                    code="TC1_REJECTS_DATE",
                )
        else:
            # TC2: absolute-start / absolute-end requires date, rejects unit
            if self.date is None:
                raise ParamValidationError(
                    f"TimeComparison type={self.type!r} requires date to be set "
                    f"(e.g., TimeComparison.absolute_start('2026-01-01'))",
                    code="TC2_REQUIRES_DATE",
                )
            if self.unit is not None:
                raise ParamValidationError(
                    f"TimeComparison type={self.type!r} does not accept unit; "
                    f"unit is only valid for type='relative'",
                    code="TC2_REJECTS_UNIT",
                )
            # TC3: date must be a valid YYYY-MM-DD calendar date
            if not _DATE_RE.match(self.date):
                raise ParamValidationError(
                    f"TimeComparison date must be in YYYY-MM-DD format, "
                    f"got {self.date!r}",
                    code="TC3_DATE_FORMAT",
                )
            # TC3b: verify it's a real calendar date (e.g. reject 2026-02-30)
            try:
                import datetime

                datetime.date.fromisoformat(self.date)
            except ValueError:
                raise ParamValidationError(
                    f"TimeComparison date is not a valid calendar date: {self.date!r}",
                    code="TC3B_DATE_INVALID",
                ) from None

    @classmethod
    def relative(cls, unit: TimeComparisonUnit) -> TimeComparison:
        """Create a relative time comparison.

        Compares against a prior period offset by the given unit
        (e.g. previous month, previous week).

        Args:
            unit: Time unit for the comparison offset. One of
                ``"day"``, ``"week"``, ``"month"``, ``"quarter"``,
                ``"year"``.

        Returns:
            A ``TimeComparison`` with ``type="relative"`` and the
            specified ``unit``.

        Example:
            ```python
            tc = TimeComparison.relative("month")
            # type="relative", unit="month", date=None
            ```
        """
        return cls(type="relative", unit=unit)

    @classmethod
    def absolute_start(cls, date: str) -> TimeComparison:
        """Create an absolute-start time comparison.

        Compares against a window that starts on the given date,
        running the same duration as the primary query range.

        Args:
            date: Start date in YYYY-MM-DD format.

        Returns:
            A ``TimeComparison`` with ``type="absolute-start"`` and
            the specified ``date``.

        Raises:
            ValueError: If date is not in YYYY-MM-DD format (TC3).

        Example:
            ```python
            tc = TimeComparison.absolute_start("2026-01-01")
            # type="absolute-start", unit=None, date="2026-01-01"
            ```
        """
        return cls(type="absolute-start", date=date)

    @classmethod
    def absolute_end(cls, date: str) -> TimeComparison:
        """Create an absolute-end time comparison.

        Compares against a window that ends on the given date,
        running the same duration as the primary query range.

        Args:
            date: End date in YYYY-MM-DD format.

        Returns:
            A ``TimeComparison`` with ``type="absolute-end"`` and
            the specified ``date``.

        Raises:
            ValueError: If date is not in YYYY-MM-DD format (TC3).

        Example:
            ```python
            tc = TimeComparison.absolute_end("2026-12-31")
            # type="absolute-end", unit=None, date="2026-12-31"
            ```
        """
        return cls(type="absolute-end", date=date)


_PER_EVENT_FILTERS_HINT: Final[str] = (
    "Metric filters apply to every event of a list. For per-event filters, "
    "put FunnelStep items in a SimpleBehavior: "
    'Metric(SimpleBehavior([FunnelStep("A", filters=[...]), FunnelStep("B")]))'
)
"""The fix that an ``MT5_INVALID_EVENT_TYPE`` message names."""


@dataclass(frozen=True)
class Metric:
    """Encapsulates the event(s) to query with their aggregation settings.

    Used with ``Workspace.query()`` to specify per-event math, property,
    per-user aggregation, and filters. Plain event name strings inherit
    top-level query defaults; Metric objects override them.

    The event is one event name, a saved custom event
    (:class:`CustomEventRef`), a list of names and custom events, a
    :class:`SimpleBehavior`, or a saved simple behavior
    (:class:`BehaviorRef` of type ``"simple"``). A metric over more than
    one event counts the events as one series: unique users are counted
    once across all the events, and totals add up. ``query_funnel`` and
    ``query_retention`` do not take more than one event per step; use a
    custom event there.

    Attributes:
        event: Mixpanel event name, a custom event reference, a list of
            them, a simple behavior, or a saved simple behavior reference.
            A list takes event names and ``CustomEventRef`` items only; a
            ``FunnelStep`` goes in a ``SimpleBehavior``.
        math: Aggregation function. Default: ``"total"``.
        property: Property for property-based math types (name, ref, or inline).
        per_user: Per-user pre-aggregation (average, total, min, max).
        filters: Per-metric filters (applied in addition to global ``where``).
            On a list of events they apply to every event. They cannot be
            combined with a ``SimpleBehavior`` or a ``BehaviorRef``. For
            per-event filters, put ``FunnelStep`` items with their own
            filters in a ``SimpleBehavior``:
            ``Metric(SimpleBehavior([FunnelStep("A", filters=[...]), "B"]))``.
        filters_combinator: How per-metric filters combine.
            ``"all"`` = AND (default), ``"any"`` = OR.

    Example:
        ```python
        from mixpanel_headless import (
            CustomEventRef,
            Filter,
            FunnelStep,
            Metric,
            SimpleBehavior,
        )

        # Simple event with defaults
        m1 = Metric("Login")

        # With aggregation
        m2 = Metric("Purchase", math="average", property="amount")

        # With per-user aggregation
        m3 = Metric("Purchase", math="total", per_user="average")

        # Users who did any of two events, counted once
        m4 = Metric(["Login", "SSO Login"], math="unique")

        # A saved custom event by id
        m5 = Metric(CustomEventRef(42), math="unique")

        # Per-event filters: FunnelStep items in a SimpleBehavior
        ios_login = FunnelStep("Login", filters=[Filter.equals("platform", "iOS")])
        m6 = Metric(SimpleBehavior([ios_login, "SSO Login"]), math="unique")
        ```
    """

    event: (
        str | CustomEventRef | list[str | CustomEventRef] | SimpleBehavior | BehaviorRef
    )
    """Event name, custom event, list of them, simple behavior, or saved behavior."""

    math: MathType = "total"
    """Aggregation function."""

    property: str | CustomPropertyRef | InlineCustomProperty | None = None
    """Property for property-based math types (name, ref, or inline)."""

    per_user: PerUserAggregation | None = None
    """Per-user pre-aggregation type."""

    percentile_value: int | float | None = None
    """Custom percentile value (e.g. 95 for p95).

    Required when ``math="percentile"``. Ignored for other math types.
    Maps to ``percentile`` in bookmark JSON.
    """

    filters: list[Filter] | None = None
    """Per-metric filters (list of Filter objects)."""

    filters_combinator: FiltersCombinator = "all"
    """How per-metric filters combine (``"all"`` = AND, ``"any"`` = OR)."""

    segment_method: SegmentMethod | None = None
    """Segment method for counting qualifying events.

    Controls how events are counted per user: ``"all"`` counts every
    qualifying event (default server behavior), ``"first"`` counts
    only the first qualifying event per user.

    Maps to ``segmentMethod`` in the bookmark measurement block.
    """

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If event is empty or contains control
                characters (``EV1_EMPTY_EVENT`` / ``EV2_CONTROL_CHAR_EVENT``),
                event is not a name, a ``CustomEventRef``, a list, a
                ``SimpleBehavior``, or a ``BehaviorRef``, or an item of a
                list is not a name or a ``CustomEventRef``, for example a
                ``FunnelStep`` (``MT5_INVALID_EVENT_TYPE``), a list of
                events is empty (``BH1_STEP_COUNT``), a name in
                the list is blank (``BH2_EMPTY_EVENT``) or contains control
                characters (``EV2_CONTROL_CHAR_EVENT``), filters are set on
                a simple behavior or a behavior reference
                (``MT3_FILTERS_WITH_BEHAVIOR``), a behavior reference is not
                of type ``"simple"`` (``BH5_BEHAVIOR_REF_TYPE``),
                math requires a property but none is set
                (``V13_METRIC_MATH_PROPERTY``), math="percentile" but
                percentile_value is missing
                (``V26_PERCENTILE_REQUIRES_VALUE``), or segment_method is
                invalid (``MT2_INVALID_SEGMENT_METHOD``).
        """
        event = self.event
        if isinstance(event, str):
            _validate_event_name(event, "Metric")
        elif isinstance(event, SimpleBehavior | BehaviorRef):
            if isinstance(event, BehaviorRef):
                _check_behavior_ref_type(event, "simple", "Metric.event")
            if self.filters:
                raise ParamValidationError(
                    "Metric filters cannot be combined with a SimpleBehavior "
                    "or BehaviorRef event; put per-event filters on "
                    "FunnelStep entries of the behavior instead",
                    code="MT3_FILTERS_WITH_BEHAVIOR",
                )
        elif not isinstance(event, CustomEventRef):
            if not isinstance(event, list | tuple):
                raise ParamValidationError(
                    "Metric.event must be an event name (str), a CustomEventRef, "
                    "a list of them, a SimpleBehavior, or a BehaviorRef, got "
                    f"{type(event).__name__}. {_PER_EVENT_FILTERS_HINT}",
                    code="MT5_INVALID_EVENT_TYPE",
                )
            if len(event) < 1:
                raise ParamValidationError(
                    "Metric needs at least 1 event (got 0)",
                    code="BH1_STEP_COUNT",
                )
            for i, item in enumerate(event):
                if isinstance(item, str):
                    _validate_behavior_event(item, f"Metric.event[{i}]")
                elif not isinstance(item, CustomEventRef):
                    # A FunnelStep here would lose the Metric filters, and
                    # any other value would be written as the event name.
                    raise ParamValidationError(
                        f"Metric.event[{i}] must be an event name (str) or a "
                        f"CustomEventRef, got {type(item).__name__}. "
                        f"{_PER_EVENT_FILTERS_HINT}",
                        code="MT5_INVALID_EVENT_TYPE",
                    )
        if self.math in _MATH_REQUIRING_PROPERTY and self.property is None:
            raise ParamValidationError(
                f"Metric math={self.math!r} requires a property "
                f"to be set (e.g., Metric({self.event!r}, math={self.math!r}, "
                f'property="your_property"))',
                code="V13_METRIC_MATH_PROPERTY",
            )
        if self.math == "percentile" and self.percentile_value is None:
            raise ParamValidationError(
                'Metric math="percentile" requires percentile_value '
                "(e.g., Metric(event, math='percentile', percentile_value=95))",
                code="V26_PERCENTILE_REQUIRES_VALUE",
            )
        # M4: segment_method must be valid if set
        if self.segment_method is not None:
            valid_segments = {"all", "first"}
            if self.segment_method not in valid_segments:
                raise ParamValidationError(
                    f"Metric segment_method must be one of {sorted(valid_segments)}, "
                    f"got {self.segment_method!r}",
                    code="MT2_INVALID_SEGMENT_METHOD",
                )


@dataclass(frozen=True)
class Formula:
    """A formula expression over metrics named by position letter (A, B, C...).

    Without ``metrics``, the letters name the other metrics of the query:
    A is the first item in the list passed to ``Workspace.query()``, B the
    second, and so on. With ``metrics``, the letters name the formula's own
    operands instead, and the formula needs no other metric in the query.
    This is also the form of a saved formula.

    Letters run A to Z, then BA, BB, and so on (27 operands end at BA).
    The expression uses ``+ - * / ^``, parentheses, and numbers.

    Can be passed as an element of the events list alongside strings
    and ``Metric`` objects, or use the top-level ``formula`` parameter
    for single-formula convenience (without operands).

    Attributes:
        expression: Formula expression, e.g. ``"(B / A) * 100"``.
        label: Optional display label for the formula result.
        metrics: The formula's own operands, or ``None`` to name the other
            metrics of the query. An operand is an inline metric or a
            ``MetricRef`` to a saved behavior metric (with no overrides,
            because the server ignores overrides on an operand). The server
            refuses a warehouse metric as an operand; a ``MetricRef`` with
            ``type="warehouse"`` (as ``SavedMetric.to_ref()`` makes for a
            warehouse metric) is refused, but a bare ``MetricRef(id)``
            keeps the default kind, so the client cannot detect a warehouse
            metric behind it. Pass a list or another sequence; the formula
            keeps a tuple copy, so a later change to the caller's list does
            not change the operands that the guards checked.

    Example:
        ```python
        from mixpanel_headless import Formula, FunnelBehavior, FunnelMetric, Metric

        # Formula in the events list
        result = ws.query(
            [Metric("Signup", math="unique"),
             Metric("Purchase", math="unique"),
             Formula("(B / A) * 100", label="Conversion %")],
        )

        # Equivalent using top-level parameter
        result = ws.query(
            [Metric("Signup", math="unique"),
             Metric("Purchase", math="unique")],
            formula="(B / A) * 100",
            formula_label="Conversion %",
        )

        # A formula with its own operands
        result = ws.query(
            Formula(
                "A / B",
                label="Purchases per checkout conversion",
                metrics=[
                    Metric("Purchase", math="total"),
                    FunnelMetric(FunnelBehavior(["Checkout", "Purchase"])),
                ],
            )
        )
        ```
    """

    expression: str
    """Formula expression referencing metrics by letter."""

    label: str | None = None
    """Optional display label for the formula result."""

    metrics: Sequence[FormulaOperand] | None = None
    """The formula's own operands (a tuple), or ``None`` for the query's metrics."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If expression is empty
                (``FM1_EMPTY_EXPRESSION``). With ``metrics``: if an operand
                is a formula or a reference to a saved formula
                (``FM3_NESTED_FORMULA``), an operand is a warehouse metric
                (``FM7_WAREHOUSE_OPERAND``), a ``MetricRef`` operand sets an
                override (``MR2_OPERAND_OVERRIDE``), the expression is not
                in the server grammar (``FM4_SYNTAX``), a literal has an
                uppercase E (``FM5_UPPER_E``), a letter names no operand
                (``FM2_UNKNOWN_LETTER``), or the expression uses no letter
                (``V16_FORMULA_SYNTAX``).
        """
        if not self.expression or not self.expression.strip():
            raise ParamValidationError(
                "Formula.expression must be a non-empty string",
                code="FM1_EMPTY_EXPRESSION",
            )
        if self.metrics is None:
            return
        from mixpanel_headless._internal.query.formula import validate_operand_formula
        from mixpanel_headless._internal.query.metric_builders import (
            build_operand_ref_clause,
        )

        # Keep a tuple copy, so the guards below check exactly the operands
        # that the builders later write.
        operands = tuple(self.metrics)
        object.__setattr__(self, "metrics", operands)
        for i, operand in enumerate(operands):
            if isinstance(operand, Formula) or (
                isinstance(operand, MetricRef) and operand.type == "formula"
            ):
                raise ParamValidationError(
                    f"Formula.metrics[{i}] is a formula; an operand of a "
                    "formula cannot be another formula",
                    code="FM3_NESTED_FORMULA",
                )
            if isinstance(operand, MetricRef) and operand.type == "warehouse":
                raise ParamValidationError(
                    f"Formula.metrics[{i}] is a warehouse metric; the server "
                    "accepts only behavior metrics as formula operands. Query "
                    "a warehouse metric alone by reference, for example "
                    "ws.query(MetricRef(id, type='warehouse'))",
                    code="FM7_WAREHOUSE_OPERAND",
                )
            if isinstance(operand, MetricRef):
                # Raises MR2_OPERAND_OVERRIDE for a reference with overrides.
                build_operand_ref_clause(operand)
        validate_operand_formula(self.expression, len(operands))


_METRIC_REF_KINDS: Final[frozenset[str]] = frozenset({"metric", "formula", "warehouse"})
"""Saved metric kinds that a ``MetricRef`` can name."""

_METRIC_REF_MATHS: Final[frozenset[str]] = (
    frozenset(get_args(MathType))
    | frozenset(get_args(FunnelMathType))
    | frozenset(get_args(RetentionMathType))
)
"""Maths a ``MetricRef`` can override: every insights, funnel, and retention math."""

_PER_USER_AGGREGATIONS: Final[frozenset[str]] = frozenset(get_args(PerUserAggregation))
"""Runtime view of :data:`PerUserAggregation`."""

_FUNNEL_ORDERS: Final[frozenset[str]] = frozenset(get_args(FunnelOrder))
"""Runtime view of :data:`FunnelOrder`."""

_PROPERTY_SPEC_TYPES: Final[tuple[type, ...]] = get_args(PropertySpec)
"""Runtime view of :data:`PropertySpec`: the classes a property can be."""

_BEHAVIOR_REF_KINDS: Final[frozenset[str]] = frozenset(
    {"simple", "funnel", "retention"}
)
"""Saved behavior types that a ``BehaviorRef`` can name."""


def _is_positive_int(value: object) -> bool:
    """Return whether a value is a positive ``int`` (``bool`` excluded).

    Args:
        value: The value to check.

    Returns:
        ``True`` for an ``int`` greater than zero that is not a ``bool``.
    """
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_index(value: object) -> bool:
    """Return whether a value is a zero-based index (``bool`` excluded).

    Args:
        value: The value to check.

    Returns:
        ``True`` for an ``int`` of zero or more that is not a ``bool``.
    """
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _find_filters_path(value: object, path: str = "overrides") -> str | None:
    """Find the first ``filters`` or ``filter`` key in a nested override value.

    Args:
        value: A mapping, a list, or a scalar from a raw overrides tree.
        path: The dotted path of ``value``, for the error message.

    Returns:
        The dotted path of the first filter key, or ``None`` when the tree
        has none.
    """
    if isinstance(value, Mapping):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if key in ("filters", "filter"):
                return child_path
            found = _find_filters_path(child, child_path)
            if found is not None:
                return found
    elif isinstance(value, list | tuple):
        for index, child in enumerate(value):
            found = _find_filters_path(child, f"{path}[{index}]")
            if found is not None:
                return found
    return None


def _freeze_override_value(value: object) -> object:
    """Copy one raw override value into a read-only form.

    A mapping becomes a read-only ``MappingProxyType`` over a new dict, and
    a list or tuple becomes a tuple, recursively. Any other value is
    deep-copied. So a later change to the caller's objects cannot reach a
    ``MetricRef`` after its guards ran.

    Args:
        value: A value from a raw overrides tree.

    Returns:
        The read-only copy.
    """
    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: _freeze_override_value(child) for key, child in value.items()}
        )
    if isinstance(value, list | tuple):
        return tuple(_freeze_override_value(child) for child in value)
    return copy.deepcopy(value)


@dataclass(frozen=True)
class MetricRef:
    """A saved metric, used by id in a query.

    Pass it to ``Workspace.query()`` or ``build_params()`` anywhere a
    ``Metric`` is accepted. The params keep the reference
    (``{"type", "id", "overrides"}``), so the server expands the saved
    definition at query time, and a report or report link built from the
    params follows later edits to the saved metric.

    The typed fields change the saved definition for this query only. The
    library writes each one into ``overrides`` at its wire path, and the
    server deep-merges ``overrides`` into the expanded clause. ``overrides``
    is an escape hatch for other paths and merges after the typed fields.

    Filters are not an override. The server merges lists item by item, so
    a filter list in ``overrides`` would change the saved filters by
    position instead of adding to them. Use report-level ``where=`` to
    filter every metric, or send the metric inline with its own filters.

    Attributes:
        id: Saved metric id.
        type: Saved metric kind: ``"metric"`` (a behavior metric),
            ``"formula"``, or ``"warehouse"``. The server corrects the kind
            of a top-level reference, so the default works for any kind
            when no typed override is set. The client cannot know the saved
            kind without a read, so set ``type="warehouse"`` (or use
            ``SavedMetric.to_ref()``) to get the warning for a warehouse
            metric with ``group_by`` or ``where``.
        label: Series name for this query. Replaces the saved name.
        math: Aggregation override (an insights, funnel, or retention math).
        property: Property override for property math. The server merges
            it into the saved property dict, so the keys of a saved custom
            property stay; to replace a saved custom property with a plain
            property, send the metric inline.
        per_user: Per-user pre-aggregation override.
        percentile_value: Percentile override (for example 95).
        segment_method: Counting override: ``"all"`` or ``"first"``.
        funnel_order: Step order override for a saved funnel metric.
        step_index: Funnel step override for a saved funnel metric.
        bucket_index: Bucket override for a saved retention metric.
        hidden: Whether the chart hides this series. ``None`` keeps the
            query default.
        overrides: Raw overrides, deep-merged after the typed fields. Stored
            as a read-only copy (``MappingProxyType`` and tuples).

    Example:
        ```python
        import mixpanel_headless as mp

        ws = mp.Workspace()

        # A saved metric as it is saved
        result = ws.query(mp.MetricRef(88999), last=30)

        # The same metric with a report-level change
        result = ws.query(
            mp.MetricRef(88999, segment_method="first", label="First purchase"),
            group_by="$os",
        )
        ```
    """

    id: int
    """Saved metric id."""

    _: KW_ONLY

    type: Literal["metric", "formula", "warehouse"] = "metric"
    """Saved metric kind."""

    label: str | None = None
    """Series name for this query."""

    math: MathType | FunnelMathType | RetentionMathType | None = None
    """Aggregation override."""

    property: str | CustomPropertyRef | InlineCustomProperty | None = None
    """Property override for property math."""

    per_user: PerUserAggregation | None = None
    """Per-user pre-aggregation override."""

    percentile_value: int | float | None = None
    """Percentile override."""

    segment_method: SegmentMethod | None = None
    """Counting override."""

    funnel_order: FunnelOrder | None = None
    """Step order override for a saved funnel metric."""

    step_index: int | None = None
    """Funnel step override for a saved funnel metric."""

    bucket_index: int | None = None
    """Bucket override for a saved retention metric."""

    hidden: bool | None = None
    """Whether the chart hides this series."""

    overrides: Mapping[str, Any] | None = None
    """Raw overrides, deep-merged after the typed fields (a read-only copy)."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If the id is not a positive integer
                (``MR4_INVALID_ID``), the type is not a saved metric kind
                (``MR5_INVALID_TYPE``), a typed override has a bad value or
                ``overrides`` is not a string-keyed mapping
                (``MR7_INVALID_OVERRIDE``), ``segment_method`` is invalid
                (``MT2_INVALID_SEGMENT_METHOD``), a formula or warehouse
                reference sets a behavior-metric override
                (``MR6_OVERRIDE_NOT_APPLICABLE``), the typed measurement
                fields contradict each other (``V3_PER_USER_INCOMPATIBLE``,
                ``V14_METRIC_REJECTS_PROPERTY``, the codes of the inline
                ``Metric`` rules), or ``overrides`` holds a filter list
                (``MR1_FILTER_OVERRIDE``). ``overrides`` is stored as a
                read-only copy, so a later change to the caller's mapping
                does not reach the reference.
        """
        if not _is_positive_int(self.id):
            raise ParamValidationError(
                f"MetricRef id must be a positive integer, got {self.id!r}",
                code="MR4_INVALID_ID",
            )
        if self.type not in _METRIC_REF_KINDS:
            raise ParamValidationError(
                f"MetricRef type must be one of {sorted(_METRIC_REF_KINDS)}, "
                f"got {self.type!r}",
                code="MR5_INVALID_TYPE",
            )
        self._check_override_values()
        if self.segment_method is not None and self.segment_method not in (
            "all",
            "first",
        ):
            raise ParamValidationError(
                "MetricRef segment_method must be one of ['all', 'first'], "
                f"got {self.segment_method!r}",
                code="MT2_INVALID_SEGMENT_METHOD",
            )
        if self.type != "metric":
            behavior_fields = [
                name
                for name in (
                    "math",
                    "property",
                    "per_user",
                    "percentile_value",
                    "segment_method",
                    "funnel_order",
                    "step_index",
                    "bucket_index",
                )
                if getattr(self, name) is not None
            ]
            if behavior_fields:
                raise ParamValidationError(
                    f"MetricRef type={self.type!r} does not take "
                    f"{', '.join(behavior_fields)}: those fields change a "
                    "behavior metric's measurement or behavior. Use label, "
                    "hidden, or overrides for a formula or warehouse metric.",
                    code="MR6_OVERRIDE_NOT_APPLICABLE",
                )
        self._check_measurement_rules()
        if self.overrides is not None:
            # Keep a read-only copy, so the guard below checks exactly what
            # the builder later writes.
            frozen = cast(Mapping[str, Any], _freeze_override_value(self.overrides))
            object.__setattr__(self, "overrides", frozen)
            filters_path = _find_filters_path(frozen)
            if filters_path is not None:
                raise ParamValidationError(
                    f"MetricRef overrides cannot hold filters ({filters_path}). "
                    "The server merges override lists item by item, so a "
                    "filter list changes the saved filters by index instead "
                    "of adding to them. To filter the metric, use "
                    "report-level where= (it applies to every metric in the "
                    "query), or send the metric inline as a Metric with its "
                    "own filters.",
                    code="MR1_FILTER_OVERRIDE",
                )

    def _check_measurement_rules(self) -> None:
        """Run the inline ``Metric`` combination rules on the typed fields.

        Only contradictions among the fields that are set are refused. A
        field that the saved definition or the raw ``overrides`` can supply
        (a property, a per-user aggregation, a percentile value) is not
        required, because the server deep-merges the overrides into the
        saved measurement: ``MetricRef(id, math="median")`` keeps the saved
        property, and ``MetricRef(id, math="percentile",
        overrides={"measurement": {"percentile": 95}})`` sets the value.

        Raises:
            ParamValidationError: ``V3_PER_USER_INCOMPATIBLE`` when
                ``per_user`` is set with a user-count math (``unique``,
                ``dau``, ``wau``, ``mau``), and
                ``V14_METRIC_REJECTS_PROPERTY`` when ``property`` is set with
                a math that takes no property.
        """
        from mixpanel_headless._internal.bookmark_enums import (
            MATH_NO_PER_USER,
            MATH_PROPERTY_OPTIONAL,
            MATH_REQUIRING_PROPERTY,
        )

        math_type = self.math
        if math_type is None:
            return
        if self.per_user is not None and math_type in MATH_NO_PER_USER:
            raise ParamValidationError(
                f"MetricRef per_user={self.per_user!r} is incompatible with "
                f"math={math_type!r}",
                code="V3_PER_USER_INCOMPATIBLE",
            )
        takes_property = MATH_REQUIRING_PROPERTY | MATH_PROPERTY_OPTIONAL
        if self.property is not None and math_type not in takes_property:
            raise ParamValidationError(
                f"MetricRef property is only valid with property-based math "
                f"types ({', '.join(sorted(takes_property))}), not {math_type!r}",
                code="V14_METRIC_REJECTS_PROPERTY",
            )

    def _check_override_values(self) -> None:
        """Check the value of each typed override and of the raw mapping.

        Raises:
            ParamValidationError: ``MR7_INVALID_OVERRIDE`` for the first bad
                value.
        """
        problem: str | None = None
        if self.label is not None and (
            not isinstance(self.label, str) or not self.label.strip()
        ):
            problem = "label must be a non-empty string"
        elif self.math is not None and self.math not in _METRIC_REF_MATHS:
            problem = (
                f"math {self.math!r} is not an insights, funnel, or retention math"
            )
        elif self.property is not None and not isinstance(
            self.property, _PROPERTY_SPEC_TYPES
        ):
            problem = (
                "property must be a property name (str), a CustomPropertyRef, "
                f"or an InlineCustomProperty, got {self.property!r}"
            )
        elif self.per_user is not None and self.per_user not in _PER_USER_AGGREGATIONS:
            problem = (
                f"per_user must be one of {sorted(_PER_USER_AGGREGATIONS)}, "
                f"got {self.per_user!r}"
            )
        elif self.percentile_value is not None and (
            isinstance(self.percentile_value, bool)
            or not isinstance(self.percentile_value, (int, float))
            or not math.isfinite(self.percentile_value)
        ):
            problem = (
                f"percentile_value must be a finite number, "
                f"got {self.percentile_value!r}"
            )
        elif self.funnel_order is not None and self.funnel_order not in _FUNNEL_ORDERS:
            problem = (
                f"funnel_order must be one of {sorted(_FUNNEL_ORDERS)}, "
                f"got {self.funnel_order!r}"
            )
        elif self.step_index is not None and not _is_index(self.step_index):
            problem = f"step_index must be an integer >= 0, got {self.step_index!r}"
        elif self.bucket_index is not None and not _is_index(self.bucket_index):
            problem = f"bucket_index must be an integer >= 0, got {self.bucket_index!r}"
        elif self.hidden is not None and not isinstance(self.hidden, bool):
            problem = f"hidden must be a bool, got {self.hidden!r}"
        elif self.overrides is not None and (
            not isinstance(self.overrides, Mapping)
            or not all(isinstance(key, str) for key in self.overrides)
        ):
            problem = "overrides must be a mapping with string keys"
        if problem is not None:
            raise ParamValidationError(
                f"MetricRef {problem}",
                code="MR7_INVALID_OVERRIDE",
            )


@dataclass(frozen=True)
class BehaviorRef:
    """A saved behavior, used by id in a funnel or retention query.

    Pass it to ``Workspace.query_funnel()`` in place of the step list, or to
    ``Workspace.query_retention()`` in place of the born and return events.
    The params keep the reference (``{"type", "id"}``), and the server
    expands the saved behavior at query time. The saved behavior sets the
    steps, the conversion window, the order, the exclusions, and the other
    behavior settings.

    Attributes:
        id: Saved behavior id.
        type: Saved behavior type: ``"simple"``, ``"funnel"``, or
            ``"retention"``. The engines check it, because the server
            expands the id without checking the type.

    Example:
        ```python
        import mixpanel_headless as mp

        ws = mp.Workspace()
        result = ws.query_funnel(mp.BehaviorRef(3120, "funnel"), last=90)
        ```
    """

    id: int
    """Saved behavior id."""

    type: Literal["simple", "funnel", "retention"]
    """Saved behavior type."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If the id is not a positive integer
                (``BR1_INVALID_ID``) or the type is not a saved behavior
                type (``BR2_INVALID_TYPE``).
        """
        if not _is_positive_int(self.id):
            raise ParamValidationError(
                f"BehaviorRef id must be a positive integer, got {self.id!r}",
                code="BR1_INVALID_ID",
            )
        if self.type not in _BEHAVIOR_REF_KINDS:
            raise ParamValidationError(
                f"BehaviorRef type must be one of {sorted(_BEHAVIOR_REF_KINDS)}, "
                f"got {self.type!r}",
                code="BR2_INVALID_TYPE",
            )


FilterValue: TypeAlias = (
    str | int | float | list[str] | list[int | float] | list[dict[str, Any]] | None
)
"""Every shape ``Filter._value`` may hold.

Lists of dicts carry cohort selectors (``Filter.in_cohort``), which is the
one place a loosely-typed payload is unavoidable; everything else is a
scalar, a list of scalars, or ``None`` for value-less operators.
"""

_FILTER_WIRE_OPERATORS: Final[frozenset[str]] = frozenset(get_args(FilterOperator))
"""Runtime view of :data:`FilterOperator` for construction-time validation."""

_FILTER_OPERATOR_ALIASES: Final[dict[str, FilterOperator]] = {
    "not_equals": "does not equal",
    "not_contains": "does not contain",
    "greater_than": "is greater than",
    "less_than": "is less than",
    "between": "is between",
    "not_between": "not between",
    "at_least": "is at least",
    "at_most": "is at most",
    "is_set": "is set",
    "is_not_set": "is not set",
    "starts_with": "starts with",
    "ends_with": "ends with",
    "is_true": "true",
    "is_false": "false",
    "in_cohort": "contains",
    "not_in_cohort": "does not contain",
    "on": "was on",
    "not_on": "was not on",
    "before": "was before",
    "since": "was since",
    "in_the_last": "was in the",
    "not_in_the_last": "was not in the",
    "date_between": "was between",
    "date_not_between": "was not between",
    "in_the_next": "was in the next",
    # Segfilter-compat spelling: a ``NUMBER_OPERATOR_MAP`` row in
    # ``_internal/segfilter.py`` that pre-dates the FilterOperator literal.
    # ``equals`` maps to the same ``==`` there, so output is unchanged.
    "is equal to": "equals",
}
"""Spellings accepted as ``_operator`` on direct construction and normalized.

Each key is the name of a public ``Filter`` classmethod whose spelling differs
from the wire operator it emits; the value is that wire operator. ``equals``,
``contains`` and ``list_contains`` are absent because their names already
*are* the wire spelling. ``Filter.__post_init__`` rewrites an alias to its
wire operator so ``Filter("gold", "greater_than", 10, "number")`` serializes
exactly like ``Filter.greater_than("gold", 10)``.

Two entries also keep the segmentation ``where`` builder's wider operator
map constructible: ``"between"`` (a factory name) and ``"is equal to"`` (not
a factory name) are ``NUMBER_OPERATOR_MAP`` rows outside the literal; their
targets map to the same segfilter operators (``><`` and ``==``), so
normalizing them changes nothing on the wire.
"""

_BOOLEAN_FILTER_OPERATORS: Final[frozenset[str]] = frozenset({"true", "false"})
"""The only operators the platform accepts for ``filterType == "boolean"``."""


def _unknown_filter_operator_message(operator: object) -> str:
    """Build the ``ValueError`` text for an operator ``Filter`` cannot accept.

    Shared by the non-string guard and the literal-membership guard so both
    failure modes read identically.

    Args:
        operator: The rejected ``_operator`` value (any type).

    Returns:
        A message naming the operator, listing the valid wire operators, and
        pointing at the factory methods and the accepted alias spellings.

    Example:
        ```python
        _unknown_filter_operator_message("bigger_than")
        # "Unknown Filter operator 'bigger_than'. Valid operators: [...]. Prefer ..."
        ```
    """
    return (
        f"Unknown Filter operator {operator!r}. Valid operators: "
        f"{sorted(_FILTER_WIRE_OPERATORS)}. Prefer the factory methods "
        "(Filter.equals(), Filter.greater_than(), Filter.is_set(), "
        "Filter.is_true(), ...); their names are also accepted as "
        f"operator aliases: {sorted(_FILTER_OPERATOR_ALIASES)}."
    )


def _boolean_filter_value(value: object) -> bool | None:
    """Extract the bool a directly-constructed boolean-equality Filter carries.

    Args:
        value: Raw ``_value`` payload — ``True`` / ``False`` or a one-element
            list wrapping one (the ``Filter.equals`` list convention).

    Returns:
        The bool, or ``None`` when ``value`` is not a bare or singly-wrapped
        bool (``1`` / ``0`` and strings deliberately do not qualify).

    Example:
        ```python
        _boolean_filter_value(True)      # True
        _boolean_filter_value([False])   # False
        _boolean_filter_value(1)         # None
        ```
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], bool):
        return value[0]
    return None


@dataclass(frozen=True)
class Filter:
    """Represents a typed filter condition on a property.

    The factory classmethods (``Filter.equals``, ``Filter.greater_than``,
    ``Filter.is_set``, ...) are the recommended way to build a Filter: each
    one maps to a specific filterType, filterOperator, and filterValue format
    in the bookmark JSON. Direct construction is supported and validated:
    ``_operator`` must be a :data:`FilterOperator` member or a factory-method
    name (``"greater_than"``, ``"is_set"``, ...), which ``__post_init__``
    normalizes to the wire spelling so both paths serialize identically.
    Anything else raises ``ValueError`` at construction instead of surfacing
    as an HTTP 400 from the query API.

    Example:
        ```python
        from mixpanel_headless import Filter

        f1 = Filter.equals("country", "US")
        f2 = Filter.greater_than("age", 18)
        f3 = Filter.between("amount", 10, 100)
        f4 = Filter.is_set("email")

        # Direct construction accepts the factory-method spelling as an alias
        Filter("age", "greater_than", 18, "number") == f2   # True
        Filter("won", "equals", True, "boolean") == Filter.is_true("won")  # True
        ```
    """

    _property: str | CustomPropertyRef | InlineCustomProperty
    """Property to filter on (name, ref, or inline)."""

    _operator: FilterOperatorInput
    """Operator string. After construction, always a :data:`FilterOperator` member.

    The declared type is the wider :data:`FilterOperatorInput` so direct
    construction may pass a factory-method name (``"greater_than"``,
    ``"is_set"``, ...); ``__post_init__`` rewrites any such alias to the wire
    spelling before anything reads this field, so readers may treat the
    stored value as :data:`FilterOperator`.
    """

    _value: FilterValue
    """Value(s) to compare against.

    Shape varies by operator: list for equals/not_equals, str for
    contains/not_contains, numeric for greater_than/less_than,
    two-element list for between, None for is_set/is_not_set/is_true/is_false,
    list of dicts for cohort filters (in_cohort/not_in_cohort).
    """

    _property_type: FilterPropertyType = "string"
    """Data type of the property."""

    _resource_type: Literal["events", "people"] = "events"
    """Resource type to filter."""

    _date_unit: FilterDateUnit | None = None
    """Time unit for relative date filters (hour, day, week, month).

    Set by ``in_the_last()``, ``not_in_the_last()``, and ``in_the_next()`` factory methods.
    Maps to ``filterDateUnit`` in bookmark JSON. ``None`` for non-date
    and absolute date filters.
    """

    _list_item_filters: tuple[Filter, ...] | None = None
    """Sub-filters for ``list_contains``, evaluated per-item against a list-of-objects property."""

    _list_item_quantifier: Literal["any", "all"] | None = None
    """Quantifier for ``list_contains``: ``"any"`` (≥1 item matches) or ``"all"`` (every item matches)."""

    def __post_init__(self) -> None:
        """Normalize operator aliases and validate Filter invariants.

        Runs on every construction, including the factory classmethods
        (whose output is already canonical and passes through untouched):

        1. ``_operator`` must be a string; a factory-method spelling in
           :data:`_FILTER_OPERATOR_ALIASES` (``"greater_than"``, ``"is_set"``,
           ...) is rewritten to the wire operator that factory emits, and the
           result must be a :data:`FilterOperator` member.
        2. The effective property type is derived the same way
           ``build_filter_entry`` derives ``filterType``: an
           ``InlineCustomProperty`` with a declared ``property_type`` wins
           over ``_property_type``.
        3. On a ``boolean`` property, ``equals`` / ``does not equal`` with a
           bool value collapse to ``true`` / ``false`` with ``_value=None``,
           matching ``Filter.is_true()`` / ``Filter.is_false()``; any other
           operator on a boolean property is rejected.
        4. ``true`` / ``false`` (however spelled) take no value: a non-``None``
           ``_value`` is rejected on every property type, because the
           platform serializes boolean filters with ``filterValue: null``.
        5. The pre-existing ``list_contains`` shape guards run last.

        Already-valid input is never rewritten: a wire operator and its value
        serialize exactly as given.

        Raises:
            ValueError: If ``_operator`` is not a string, is neither a
                :data:`FilterOperator` member nor a known alias, is an
                operator other than ``true`` / ``false`` on a boolean
                property, or is ``true`` / ``false`` with a non-``None``
                value. The message names the offending operator, lists the
                valid operators where relevant, and points at the factory
                methods.
            ParamValidationError: If ``_operator == "list_contains"`` but
                ``_list_item_filters`` (``LC1_MISSING_ITEM_FILTERS``) or
                ``_list_item_quantifier`` (``LC2_MISSING_QUANTIFIER``) is
                ``None``. List-contains filters must be constructed
                via ``Filter.list_contains(...)``.

        Example:
            ```python
            Filter("gold", "greater_than", 10, "number") == Filter.greater_than("gold", 10)
            # True
            Filter("won", "equals", True, "boolean") == Filter.is_true("won")
            # True
            Filter("gold", "bigger_than", 10, "number")
            # ValueError: Unknown Filter operator 'bigger_than'. Valid operators: [...]
            ```
        """
        raw: object = self._operator
        # isinstance first: a list/dict/None operator must not reach a set
        # lookup (TypeError: unhashable) — it gets the same ValueError.
        if not isinstance(raw, str):
            raise ValueError(_unknown_filter_operator_message(raw))
        operator: str = _FILTER_OPERATOR_ALIASES.get(raw, raw)
        if operator not in _FILTER_WIRE_OPERATORS:
            raise ValueError(_unknown_filter_operator_message(operator))
        # Mirror build_filter_entry: an inline custom property's declared
        # type overrides _property_type for filterType / defaultType.
        prop = self._property
        effective_type: str = self._property_type
        if isinstance(prop, InlineCustomProperty) and prop.property_type is not None:
            effective_type = prop.property_type
        if effective_type == "boolean" and operator in ("equals", "does not equal"):
            truth = _boolean_filter_value(self._value)
            if truth is not None:
                operator = "true" if truth == (operator == "equals") else "false"
                object.__setattr__(self, "_value", None)
        if effective_type == "boolean" and operator not in _BOOLEAN_FILTER_OPERATORS:
            raise ValueError(
                f"Filter operator {operator!r} is not valid for a boolean property "
                f"({prop!r}); boolean filters only support 'true' and 'false' "
                "with no value. Use Filter.is_true() / Filter.is_false(), or pass "
                "value True / False with operator 'equals'."
            )
        if operator in _BOOLEAN_FILTER_OPERATORS and self._value is not None:
            raise ValueError(
                f"Filter operator {operator!r} takes no value (got "
                f"{self._value!r}); the platform serializes boolean filters with "
                "filterValue null. Use Filter.is_true() / Filter.is_false(), or "
                "pass value True / False with operator 'equals' on a boolean "
                "property."
            )
        if operator != self._operator:
            object.__setattr__(self, "_operator", cast(FilterOperator, operator))
        if operator == "list_contains":
            if self._list_item_filters is None:
                raise ParamValidationError(
                    "list_contains Filter requires _list_item_filters; "
                    "construct via Filter.list_contains(...)",
                    code="LC1_MISSING_ITEM_FILTERS",
                )
            if self._list_item_quantifier is None:
                raise ParamValidationError(
                    "list_contains Filter requires _list_item_quantifier; "
                    "construct via Filter.list_contains(...)",
                    code="LC2_MISSING_QUANTIFIER",
                )

    @classmethod
    def equals(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        value: str | list[str],
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create an equality filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            value: Value or list of values.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for string equality.
        """
        val = [value] if isinstance(value, str) else value
        return cls(
            _property=property,
            _operator="equals",
            _value=val,
            _property_type="string",
            _resource_type=resource_type,
        )

    @classmethod
    def not_equals(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        value: str | list[str],
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a not-equals filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            value: Value or list of values.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for string inequality.
        """
        val = [value] if isinstance(value, str) else value
        return cls(
            _property=property,
            _operator="does not equal",
            _value=val,
            _property_type="string",
            _resource_type=resource_type,
        )

    @classmethod
    def contains(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        value: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a contains (substring) filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            value: Substring to match.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for substring containment.
        """
        return cls(
            _property=property,
            _operator="contains",
            _value=value,
            _property_type="string",
            _resource_type=resource_type,
        )

    @classmethod
    def not_contains(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        value: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a not-contains filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            value: Substring that must not match.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for substring non-containment.
        """
        return cls(
            _property=property,
            _operator="does not contain",
            _value=value,
            _property_type="string",
            _resource_type=resource_type,
        )

    @classmethod
    def greater_than(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        value: int | float,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a greater-than filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            value: Numeric threshold.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for numeric greater-than.
        """
        return cls(
            _property=property,
            _operator="is greater than",
            _value=value,
            _property_type="number",
            _resource_type=resource_type,
        )

    @classmethod
    def less_than(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        value: int | float,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a less-than filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            value: Numeric threshold.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for numeric less-than.
        """
        return cls(
            _property=property,
            _operator="is less than",
            _value=value,
            _property_type="number",
            _resource_type=resource_type,
        )

    @classmethod
    def between(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        min_val: int | float,
        max_val: int | float,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a between (inclusive range) filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            min_val: Minimum value (inclusive).
            max_val: Maximum value (inclusive).
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for numeric range.
        """
        return cls(
            _property=property,
            _operator="is between",
            _value=[min_val, max_val],
            _property_type="number",
            _resource_type=resource_type,
        )

    @classmethod
    def not_between(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        min_val: int | float,
        max_val: int | float,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a not-between (exclusive range) filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            min_val: Minimum value (exclusive).
            max_val: Maximum value (exclusive).
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for numeric values outside the range.

        Example:
            ```python
            f = Filter.not_between("age", 18, 65)
            ```
        """
        return cls(
            _property=property,
            _operator="not between",
            _value=[min_val, max_val],
            _property_type="number",
            _resource_type=resource_type,
        )

    @classmethod
    def at_least(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        value: int | float,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a greater-than-or-equal filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            value: Numeric threshold (inclusive).
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for numeric greater-than-or-equal.

        Example:
            ```python
            f = Filter.at_least("score", 80)
            ```
        """
        return cls(
            _property=property,
            _operator="is at least",
            _value=value,
            _property_type="number",
            _resource_type=resource_type,
        )

    @classmethod
    def at_most(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        value: int | float,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a less-than-or-equal filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            value: Numeric threshold (inclusive).
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for numeric less-than-or-equal.

        Example:
            ```python
            f = Filter.at_most("errors", 5)
            ```
        """
        return cls(
            _property=property,
            _operator="is at most",
            _value=value,
            _property_type="number",
            _resource_type=resource_type,
        )

    @classmethod
    def is_set(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a property-existence filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for property existence.
        """
        return cls(
            _property=property,
            _operator="is set",
            _value=None,
            _property_type="string",
            _resource_type=resource_type,
        )

    @classmethod
    def is_not_set(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a property-nonexistence filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for property non-existence.
        """
        return cls(
            _property=property,
            _operator="is not set",
            _value=None,
            _property_type="string",
            _resource_type=resource_type,
        )

    @classmethod
    def starts_with(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        prefix: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a starts-with (prefix match) filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            prefix: String prefix to match.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for string prefix matching.

        Example:
            ```python
            f = Filter.starts_with("url", "https://")
            ```
        """
        return cls(
            _property=property,
            _operator="starts with",
            _value=prefix,
            _property_type="string",
            _resource_type=resource_type,
        )

    @classmethod
    def ends_with(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        suffix: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create an ends-with (suffix match) filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            suffix: String suffix to match.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for string suffix matching.

        Example:
            ```python
            f = Filter.ends_with("email", "@example.com")
            ```
        """
        return cls(
            _property=property,
            _operator="ends with",
            _value=suffix,
            _property_type="string",
            _resource_type=resource_type,
        )

    @classmethod
    def is_true(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a boolean true filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for boolean true.
        """
        return cls(
            _property=property,
            _operator="true",
            _value=None,
            _property_type="boolean",
            _resource_type=resource_type,
        )

    @classmethod
    def is_false(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a boolean false filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for boolean false.
        """
        return cls(
            _property=property,
            _operator="false",
            _value=None,
            _property_type="boolean",
            _resource_type=resource_type,
        )

    # --- Cohort filters ---

    @classmethod
    def in_cohort(
        cls,
        cohort: int | CohortDefinition,
        name: str | None = None,
    ) -> Filter:
        """Create a filter restricting to users in a cohort.

        Accepts either a saved cohort ID (``int``) or an inline
        ``CohortDefinition``. The filter can be passed to ``where=``
        on any query method (``query``, ``query_funnel``,
        ``query_retention``, ``query_flow``).

        Args:
            cohort: Saved cohort ID (positive integer) or inline
                ``CohortDefinition``.
            name: Display name for the cohort. Optional for saved
                cohorts; recommended for inline definitions.

        Returns:
            Filter for cohort membership (contains).

        Raises:
            ParamValidationError: If cohort ID is not positive
                (``CF1_COHORT_ID_NOT_POSITIVE``) or name is empty when
                provided (``CF2_COHORT_NAME_EMPTY``).

        Example:
            ```python
            from mixpanel_headless import Filter

            # Saved cohort
            f = Filter.in_cohort(123, "Power Users")

            # Inline cohort
            f = Filter.in_cohort(cohort_def, name="Frequent Buyers")
            ```
        """
        return cls._build_cohort_filter(cohort, name, negated=False)

    @classmethod
    def not_in_cohort(
        cls,
        cohort: int | CohortDefinition,
        name: str | None = None,
    ) -> Filter:
        """Create a filter excluding users in a cohort.

        Accepts either a saved cohort ID (``int``) or an inline
        ``CohortDefinition``. The filter can be passed to ``where=``
        on any query method.

        Args:
            cohort: Saved cohort ID (positive integer) or inline
                ``CohortDefinition``.
            name: Display name for the cohort. Optional for saved
                cohorts; recommended for inline definitions.

        Returns:
            Filter for cohort exclusion (does not contain).

        Raises:
            ParamValidationError: If cohort ID is not positive
                (``CF1_COHORT_ID_NOT_POSITIVE``) or name is empty when
                provided (``CF2_COHORT_NAME_EMPTY``).

        Example:
            ```python
            from mixpanel_headless import Filter

            f = Filter.not_in_cohort(789, "Bots")
            ```
        """
        return cls._build_cohort_filter(cohort, name, negated=True)

    @classmethod
    def _build_cohort_filter(
        cls,
        cohort: int | CohortDefinition,
        name: str | None,
        *,
        negated: bool,
    ) -> Filter:
        """Build a cohort filter (shared by in_cohort/not_in_cohort).

        Args:
            cohort: Saved cohort ID or inline definition.
            name: Display name.
            negated: Whether this is a "does not contain" filter.

        Returns:
            Constructed Filter with cohort-specific internal fields.

        Raises:
            ParamValidationError: On CF1 or CF2 violations
                (``CF1_COHORT_ID_NOT_POSITIVE`` / ``CF2_COHORT_NAME_EMPTY``).
        """
        _validate_cohort_args(cohort, name, family="CF")

        operator: FilterOperator = "does not contain" if negated else "contains"

        # Build the cohort value structure
        cohort_entry: dict[str, Any] = {"negated": negated, "name": name or ""}
        if isinstance(cohort, int):
            cohort_entry["id"] = cohort
        else:
            cohort_entry["raw_cohort"] = _sanitize_raw_cohort(cohort.to_dict())

        value: list[dict[str, Any]] = [{"cohort": cohort_entry}]

        return cls(
            _property="$cohorts",
            _operator=operator,
            _value=value,
            _property_type="list",
            _resource_type="events",
        )

    # --- Date/datetime filters ---

    @staticmethod
    def _validate_date(date_str: str) -> dt_date:
        """Validate a date string is YYYY-MM-DD and return parsed date.

        Args:
            date_str: Date string to validate.

        Returns:
            Parsed ``datetime.date`` object.

        Raises:
            ParamValidationError: If format is wrong
                (``V8_DATE_FORMAT``) or date is invalid
                (``V8_DATE_INVALID``).
        """
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
            raise ParamValidationError(
                f"Date must be YYYY-MM-DD format (got '{date_str}')",
                code="V8_DATE_FORMAT",
            )
        try:
            return dt_date.fromisoformat(date_str)
        except ValueError:
            raise ParamValidationError(
                f"'{date_str}' is not a valid calendar date",
                code="V8_DATE_INVALID",
            ) from None

    @classmethod
    def on(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        date: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a date equality filter (exact date match).

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty (e.g. ``"$time"``, ``"created"``).
            date: Date in YYYY-MM-DD format.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for exact date match.

        Raises:
            ValueError: If date is not valid YYYY-MM-DD.
        """
        cls._validate_date(date)
        return cls(
            _property=property,
            _operator="was on",
            _value=date,
            _property_type="datetime",
            _resource_type=resource_type,
        )

    @classmethod
    def not_on(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        date: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a date inequality filter (not on date).

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            date: Date in YYYY-MM-DD format.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for date inequality.

        Raises:
            ValueError: If date is not valid YYYY-MM-DD.
        """
        cls._validate_date(date)
        return cls(
            _property=property,
            _operator="was not on",
            _value=date,
            _property_type="datetime",
            _resource_type=resource_type,
        )

    @classmethod
    def before(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        date: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a date before filter.

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            date: Date in YYYY-MM-DD format.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for dates before the specified date.

        Raises:
            ValueError: If date is not valid YYYY-MM-DD.
        """
        cls._validate_date(date)
        return cls(
            _property=property,
            _operator="was before",
            _value=date,
            _property_type="datetime",
            _resource_type=resource_type,
        )

    @classmethod
    def since(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        date: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a date since filter (from date onward).

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            date: Date in YYYY-MM-DD format.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for dates on or after the specified date.

        Raises:
            ValueError: If date is not valid YYYY-MM-DD.
        """
        cls._validate_date(date)
        return cls(
            _property=property,
            _operator="was since",
            _value=date,
            _property_type="datetime",
            _resource_type=resource_type,
        )

    @classmethod
    def in_the_last(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        quantity: int,
        date_unit: FilterDateUnit,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a relative date filter (in the last N units).

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            quantity: Number of time units (must be positive).
            date_unit: Time unit (``"hour"``, ``"day"``, ``"week"``,
                ``"month"``).
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for events within the last N units.

        Raises:
            ParamValidationError: If quantity is not positive
                (``FD1_QUANTITY_NOT_POSITIVE``).
        """
        if quantity <= 0:
            raise ParamValidationError(
                f"quantity must be a positive integer (got {quantity})",
                code="FD1_QUANTITY_NOT_POSITIVE",
            )
        return cls(
            _property=property,
            _operator="was in the",
            _value=quantity,
            _property_type="datetime",
            _resource_type=resource_type,
            _date_unit=date_unit,
        )

    @classmethod
    def not_in_the_last(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        quantity: int,
        date_unit: FilterDateUnit,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a relative date exclusion filter (not in the last N units).

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            quantity: Number of time units (must be positive).
            date_unit: Time unit (``"hour"``, ``"day"``, ``"week"``,
                ``"month"``).
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for events NOT within the last N units.

        Raises:
            ParamValidationError: If quantity is not positive
                (``FD1_QUANTITY_NOT_POSITIVE``).
        """
        if quantity <= 0:
            raise ParamValidationError(
                f"quantity must be a positive integer (got {quantity})",
                code="FD1_QUANTITY_NOT_POSITIVE",
            )
        return cls(
            _property=property,
            _operator="was not in the",
            _value=quantity,
            _property_type="datetime",
            _resource_type=resource_type,
            _date_unit=date_unit,
        )

    @classmethod
    def date_between(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        from_date: str,
        to_date: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a date range filter (between two dates, inclusive).

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            from_date: Start date in YYYY-MM-DD format.
            to_date: End date in YYYY-MM-DD format.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for dates within the range.

        Raises:
            ParamValidationError: If dates are not valid YYYY-MM-DD
                (``V8_DATE_FORMAT`` / ``V8_DATE_INVALID``) or from_date is
                after to_date (``FD2_DATE_ORDER``).
        """
        from_parsed = cls._validate_date(from_date)
        to_parsed = cls._validate_date(to_date)
        if from_parsed > to_parsed:
            raise ParamValidationError(
                f"from_date must be before to_date (got '{from_date}' > '{to_date}')",
                code="FD2_DATE_ORDER",
            )
        return cls(
            _property=property,
            _operator="was between",
            _value=[from_date, to_date],
            _property_type="datetime",
            _resource_type=resource_type,
        )

    @classmethod
    def date_not_between(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        from_date: str,
        to_date: str,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a date exclusion range filter (not between two dates).

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            from_date: Start date in YYYY-MM-DD format.
            to_date: End date in YYYY-MM-DD format.
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for dates outside the range.

        Raises:
            ParamValidationError: If dates are not valid YYYY-MM-DD
                (``V8_DATE_FORMAT`` / ``V8_DATE_INVALID``) or from_date is
                after to_date (``FD2_DATE_ORDER``).

        Example:
            ```python
            f = Filter.date_not_between("created", "2024-01-01", "2024-06-30")
            ```
        """
        from_parsed = cls._validate_date(from_date)
        to_parsed = cls._validate_date(to_date)
        if from_parsed > to_parsed:
            raise ParamValidationError(
                f"from_date must be before to_date (got '{from_date}' > '{to_date}')",
                code="FD2_DATE_ORDER",
            )
        return cls(
            _property=property,
            _operator="was not between",
            _value=[from_date, to_date],
            _property_type="datetime",
            _resource_type=resource_type,
        )

    @classmethod
    def in_the_next(
        cls,
        property: str | CustomPropertyRef | InlineCustomProperty,
        quantity: int,
        date_unit: FilterDateUnit,
        *,
        resource_type: Literal["events", "people"] = "events",
    ) -> Filter:
        """Create a relative date filter (in the next N units).

        Args:
            property: Property name, CustomPropertyRef, or InlineCustomProperty.
            quantity: Number of time units (must be positive).
            date_unit: Time unit (``"hour"``, ``"day"``, ``"week"``,
                ``"month"``).
            resource_type: Resource type. Default: ``"events"``.

        Returns:
            Filter for events within the next N units.

        Raises:
            ParamValidationError: If quantity is not positive
                (``FD1_QUANTITY_NOT_POSITIVE``).

        Example:
            ```python
            f = Filter.in_the_next("expires", 7, "day")
            ```
        """
        if quantity <= 0:
            raise ParamValidationError(
                f"quantity must be a positive integer (got {quantity})",
                code="FD1_QUANTITY_NOT_POSITIVE",
            )
        return cls(
            _property=property,
            _operator="was in the next",
            _value=quantity,
            _property_type="datetime",
            _resource_type=resource_type,
            _date_unit=date_unit,
        )

    # --- List-of-object subproperty filters ---

    @classmethod
    def list_contains(
        cls,
        property: str,
        *item_filters: Filter,
        quantifier: Literal["any", "all"] = "any",
        resource_type: Literal["events", "people"] = "events",
        **equals: str | list[str],
    ) -> Filter:
        """Match events whose list-of-object property contains items satisfying inner conditions.

        Used to filter on subproperties of objects nested inside a list
        property (e.g. ``cart`` is a list of ``{"Brand": str, "Category":
        str, "Price": int}``). Each inner condition is evaluated
        per-item; the ``quantifier`` controls whether at least one item
        (``"any"``, the default) or every item (``"all"``) must satisfy
        all inner conditions.

        Two ways to specify inner conditions:

        - **Keyword shorthand** for the common equality case:
          ``Filter.list_contains("cart", Brand="nike", Category="hats")``.
          Inner equality filters inherit the outer ``resource_type``.
        - **Explicit Filter instances** for any wire-format operator:
          ``Filter.list_contains("cart", Filter.equals("Brand", "nike"),
          Filter.greater_than("Price", 50))``. Each inner Filter carries
          its own ``resource_type`` from its own factory call — pass
          ``resource_type=`` explicitly on each inner factory if you
          want them to match the outer.

        Mixing the two shapes in one call raises ``ValueError``.

        Args:
            property: Name of the list-of-object property to filter on.
            *item_filters: Inner ``Filter`` instances applied per list
                item. Mutually exclusive with ``**equals``.
            quantifier: ``"any"`` (≥1 item must match all inner
                conditions) or ``"all"`` (every item must). Default:
                ``"any"``.
            resource_type: Resource type. Default: ``"events"``.
            **equals: Keyword shorthand — each ``key=value`` becomes
                ``Filter.equals(key, value, resource_type=resource_type)``.
                Mutually exclusive with ``*item_filters``. Values must
                be ``str`` or ``list[str]``; keys must be non-empty.

        Returns:
            Filter that emits the ``listItemFilters`` bookmark structure
            on serialization.

        Raises:
            ParamValidationError: If both ``*item_filters`` and
                ``**equals`` are provided (``LC3_MIXED_ARGS``), if
                ``quantifier`` is not ``"any"`` or ``"all"``
                (``LC4_INVALID_QUANTIFIER``), if a kwarg key is empty
                (``LC5_EMPTY_KWARG_KEY``), if no inner conditions are
                given (``LC7_NO_CONDITIONS``), or if any inner filter is
                itself a ``list_contains`` (``LC8_NESTED_LIST_CONTAINS``;
                nesting is not supported).
            ParamTypeError: If a ``**equals`` value is not ``str`` or
                ``list[str]`` (``LC6_KWARG_VALUE_TYPE``; the wire format
                only supports string equality; numeric/boolean comparisons
                require explicit ``Filter.equals(...)`` /
                ``Filter.greater_than(...)`` positional inner filters).

        Example:
            ```python
            from mixpanel_headless import Filter

            # Cart contains a nike-branded hat
            f1 = Filter.list_contains("cart", Brand="nike", Category="hats")

            # Every cart item costs more than $50
            f2 = Filter.list_contains(
                "cart",
                Filter.greater_than("Price", 50),
                quantifier="all",
            )
            ```
        """
        if item_filters and equals:
            raise ParamValidationError(
                "Filter.list_contains: pass either positional Filter instances "
                "OR keyword equals shorthand, not both",
                code="LC3_MIXED_ARGS",
            )
        if quantifier not in ("any", "all"):
            raise ParamValidationError(
                f"Filter.list_contains quantifier must be 'any' or 'all', "
                f"got {quantifier!r}",
                code="LC4_INVALID_QUANTIFIER",
            )
        for k, v in equals.items():
            if not k.strip():
                raise ParamValidationError(
                    "Filter.list_contains: kwarg keys must be non-empty strings",
                    code="LC5_EMPTY_KWARG_KEY",
                )
            if not isinstance(v, (str, list)):
                raise ParamTypeError(
                    f"Filter.list_contains kwarg {k!r}: value must be str or "
                    f"list[str], got {type(v).__name__}",
                    code="LC6_KWARG_VALUE_TYPE",
                )
        sub_filters: tuple[Filter, ...] = (
            tuple(item_filters)
            if item_filters
            else tuple(
                cls.equals(k, v, resource_type=resource_type) for k, v in equals.items()
            )
        )
        if not sub_filters:
            raise ParamValidationError(
                "Filter.list_contains requires at least one inner condition",
                code="LC7_NO_CONDITIONS",
            )
        for sub in sub_filters:
            if sub._operator == "list_contains":
                raise ParamValidationError(
                    "Filter.list_contains does not support nested list_contains filters",
                    code="LC8_NESTED_LIST_CONTAINS",
                )
        return cls(
            _property=property,
            _operator="list_contains",
            _value=None,
            _property_type="object",
            _resource_type=resource_type,
            _list_item_filters=sub_filters,
            _list_item_quantifier=quantifier,
        )


def _filter_unchecked(**values: object) -> Filter:
    """Rebuild a ``Filter`` field-for-field without running ``__post_init__``.

    ``Filter(...)`` validates ``_operator`` against :data:`FilterOperator`
    and normalizes alias spellings. Two callers legitimately need the
    pre-validation object instead:

    - the conformance codec (``conformance/record/codecs.py``), which must
      rehydrate a *recorded* Filter faithfully — pinned vectors capture the
      downstream builders' own guard behaviour (engage ``ES13``, segfilter
      ``SG1`` / ``SG2`` / ``SG3``) on an already-constructed Filter, so
      re-validating or rewriting the fields on the way in would change what
      the builder under test sees;
    - tests and the differential harness that drive those same builder
      guards with operators the constructor now rejects.

    It is private; library code never calls it. Fields are looked up on the
    dataclass, so adding a field to ``Filter`` needs no change here.

    Args:
        **values: Dataclass field values keyed by field name (``_property``,
            ``_operator``, ``_value``, ``_property_type``, ``_resource_type``,
            ``_date_unit``, ``_list_item_filters``,
            ``_list_item_quantifier``). Fields with a dataclass default may
            be omitted; those without one are required.

    Returns:
        A frozen ``Filter`` whose fields hold exactly the given values, with
        no alias normalization, operator validation, or ``list_contains``
        shape check applied.

    Raises:
        TypeError: If a required field is missing or an unknown field name
            is supplied.

    Example:
        ```python
        f = _filter_unchecked(_property="p", _operator="was frobnicated", _value=None)
        f._operator            # "was frobnicated"  (Filter(...) would raise ValueError)
        f._property_type       # "string"           (dataclass default applied)
        ```
    """
    remaining = dict(values)
    instance = object.__new__(Filter)
    for spec in fields(Filter):
        if spec.name in remaining:
            value = remaining.pop(spec.name)
        elif spec.default is not MISSING:
            value = spec.default
        else:
            raise TypeError(f"_filter_unchecked() missing required field {spec.name!r}")
        object.__setattr__(instance, spec.name, value)
    if remaining:
        raise TypeError(
            f"_filter_unchecked() got unknown Filter field(s): {sorted(remaining)}"
        )
    return instance


@dataclass(frozen=True)
class ListItemGroupMode:
    """Discriminator for ``GroupBy.list_item`` — sub-property name + scalar type.

    Pairs the subproperty name with its inferred scalar type so they
    cannot be set independently. Used as the optional ``_list_item_mode``
    field on ``GroupBy``; presence of this field marks a GroupBy as a
    list-item breakdown.

    Attributes:
        sub: Subproperty name (must be non-empty after stripping).
        sub_type: Subproperty data type. One of the four
            ``CustomPropertyType`` values.

    Example:
        ```python
        from mixpanel_headless import GroupBy, ListItemGroupMode

        # Constructed indirectly via the classmethod (preferred)
        g = GroupBy.list_item("cart", "Brand")
        assert g._list_item_mode == ListItemGroupMode(sub="Brand", sub_type="string")
        ```
    """

    sub: str
    """Subproperty name as it appears inside each object."""

    sub_type: CustomPropertyType
    """Subproperty data type, matching :data:`CustomPropertyType`."""

    def __post_init__(self) -> None:
        """Validate sub is non-empty and sub_type is a known scalar type.

        Raises:
            ParamValidationError: If ``sub`` is empty after stripping
                (``LG1_EMPTY_SUB``) or ``sub_type`` is not one of the four
                ``CustomPropertyType`` values (``LG2_INVALID_SUB_TYPE``).
        """
        if not self.sub.strip():
            raise ParamValidationError(
                "ListItemGroupMode.sub must be a non-empty string",
                code="LG1_EMPTY_SUB",
            )
        if self.sub_type not in ("string", "number", "boolean", "datetime"):
            raise ParamValidationError(
                "ListItemGroupMode.sub_type must be one of "
                "'string'/'number'/'boolean'/'datetime', "
                f"got {self.sub_type!r}",
                code="LG2_INVALID_SUB_TYPE",
            )


@dataclass(frozen=True)
class GroupBy:
    """Specifies a property breakdown with optional numeric bucketing.

    Used with ``Workspace.query()`` to break down results by property values.
    String properties are broken down by distinct values; numeric properties
    can be bucketed into ranges.

    Attributes:
        property: Property to break down by (name, ref, or inline).
        property_type: Data type of the property. Default: ``"string"``.
        bucket_size: Bucket width for numeric properties.
        bucket_min: Minimum value for numeric buckets.
        bucket_max: Maximum value for numeric buckets.

    Example:
        ```python
        from mixpanel_headless import GroupBy

        # String breakdown
        g1 = GroupBy("country")

        # Numeric bucketed breakdown
        g2 = GroupBy(
            "revenue",
            property_type="number",
            bucket_size=50,
            bucket_min=0,
            bucket_max=500,
        )
        ```
    """

    property: str | CustomPropertyRef | InlineCustomProperty
    """Property to break down by (name, ref, or inline)."""

    property_type: CustomPropertyType = "string"
    """Data type of the property. One of the four scalar types.

    Note: list-item breakdowns set ``_list_item_mode`` instead — the
    wire builder hardcodes ``propertyType: "object"`` for that branch
    independently of this field.
    """

    bucket_size: int | float | None = None
    """Bucket width for numeric properties."""

    bucket_min: int | float | None = None
    """Minimum value for numeric buckets."""

    bucket_max: int | float | None = None
    """Maximum value for numeric buckets."""

    _list_item_mode: ListItemGroupMode | None = None
    """List-item breakdown discriminator. Set by :meth:`list_item`."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If property is an empty string
                (``GB1_EMPTY_PROPERTY``),
                bucket_size is not positive (``V12_BUCKET_SIZE_POSITIVE``),
                bucket_min >= bucket_max (``V18_BUCKET_ORDER``),
                ``_list_item_mode`` is combined with bucketing
                (``GB4_LIST_ITEM_BUCKETING``),
                or ``_list_item_mode`` is set but ``property`` is not a
                plain ``str`` (``GB5_LIST_ITEM_PROPERTY_TYPE``).
        """
        if isinstance(self.property, str) and not self.property.strip():
            raise ParamValidationError(
                "GroupBy.property must be a non-empty string",
                code="GB1_EMPTY_PROPERTY",
            )
        if self.bucket_size is not None and self.bucket_size <= 0:
            raise ParamValidationError(
                f"GroupBy.bucket_size must be positive, got {self.bucket_size}",
                code="V12_BUCKET_SIZE_POSITIVE",
            )
        if (
            self.bucket_min is not None
            and self.bucket_max is not None
            and self.bucket_min >= self.bucket_max
        ):
            raise ParamValidationError(
                f"GroupBy.bucket_min ({self.bucket_min}) must be less than "
                f"bucket_max ({self.bucket_max})",
                code="V18_BUCKET_ORDER",
            )
        if self._list_item_mode is not None:
            if any(
                b is not None
                for b in (self.bucket_size, self.bucket_min, self.bucket_max)
            ):
                raise ParamValidationError(
                    "GroupBy.list_item is incompatible with bucketing",
                    code="GB4_LIST_ITEM_BUCKETING",
                )
            if not isinstance(self.property, str):
                raise ParamValidationError(
                    "GroupBy.list_item requires property to be a plain str, "
                    f"got {type(self.property).__name__}",
                    code="GB5_LIST_ITEM_PROPERTY_TYPE",
                )

    @classmethod
    def list_item(
        cls,
        property: str,
        sub: str,
        *,
        sub_type: CustomPropertyType = "string",
    ) -> GroupBy:
        """Break down by a subproperty of objects inside a list property.

        Mirrors the Mixpanel UI's ``cart.Brand`` / ``cart.Category``
        breakdown for list-of-object properties (e.g. ``cart`` is a
        list of ``{"Brand": str, "Category": str, "Price": int}``
        items). Each list item contributes one count per distinct
        subproperty value it carries.

        Args:
            property: Name of the list-of-object property.
            sub: Subproperty name to break down by.
            sub_type: Data type of the subproperty. Default:
                ``"string"``.

        Returns:
            ``GroupBy`` whose serialization emits a ``listItemGroup``
            structure in the bookmark JSON.

        Raises:
            ValueError: If ``sub`` is empty after stripping (via
                ``ListItemGroupMode.__post_init__``), if ``sub_type``
                is not one of the four ``CustomPropertyType`` values,
                or if any ``GroupBy.__post_init__`` invariant fails
                (see :meth:`__post_init__` Raises section).

        Example:
            ```python
            from mixpanel_headless import GroupBy

            # Break down Cart Viewed events by cart.Brand
            g1 = GroupBy.list_item("cart", "Brand")

            # Break down by a numeric subproperty
            g2 = GroupBy.list_item("cart", "Price", sub_type="number")
            ```
        """
        return cls(
            property=property,
            _list_item_mode=ListItemGroupMode(sub=sub, sub_type=sub_type),
        )


# =============================================================================
# Cohort Definition Builder Types
# =============================================================================

_PROPERTY_OPERATOR_MAP: dict[str, str] = {
    "equals": "==",
    "not_equals": "!=",
    "contains": "in",
    "not_contains": "not in",
    "greater_than": ">",
    "less_than": "<",
    "is_set": "defined",
    "is_not_set": "not defined",
}
"""Maps ``CohortCriteria.has_property()`` operator names to selector tree operators."""

_FILTER_TO_SELECTOR_SUPPORTED: frozenset[str] = frozenset(
    {
        "equals",
        "does not equal",
        "contains",
        "does not contain",
        "is greater than",
        "is less than",
        "is set",
        "is not set",
        "is between",
    }
)
"""Set of ``Filter._operator`` values accepted by ``_build_event_selector``.

These operators are emitted verbatim in the Insights bookmark filter
format (``filterOperator`` key) — no mapping is needed because the
server's ``output_leaf_node`` routes ``filterOperator`` nodes through
``filter_to_arb_selector_string``, which understands these names
natively.
"""


def _validate_cohort_date(date_str: str) -> None:
    """Validate that a date string is in YYYY-MM-DD format.

    Args:
        date_str: Date string to validate.

    Raises:
        ParamValidationError: If format is not YYYY-MM-DD
            (``CD6_DATE_FORMAT``) or date is invalid (``CD6_DATE_INVALID``).
    """
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
        raise ParamValidationError(
            "dates must be YYYY-MM-DD format",
            code="CD6_DATE_FORMAT",
        )
    try:
        dt_date.fromisoformat(date_str)
    except ValueError:
        raise ParamValidationError(
            f"date '{date_str}' has correct format but is not a valid calendar date",
            code="CD6_DATE_INVALID",
        ) from None


def _build_event_selector(
    filters: Filter | list[Filter],
) -> dict[str, Any]:
    """Convert Filter objects to an event selector expression tree.

    Each ``Filter`` is emitted as an **Insights bookmark filter** node
    (``filterOperator`` / ``filterValue`` / ``filterType`` keys) rather
    than the legacy selector-tree format (``operator`` / ``operand``).
    The server's ``output_leaf_node`` routes ``filterOperator`` nodes
    through ``filter_to_arb_selector_string``, which handles all
    operators correctly.

    Args:
        filters: Single Filter or list of Filters to convert.

    Returns:
        Expression tree dict with ``operator`` and ``children`` keys.
        Each child is an Insights bookmark filter node.

    Raises:
        ParamValidationError: If a filter uses an unsupported operator
            (``CD10_UNSUPPORTED_FILTER_OPERATOR``).
    """
    filter_list = [filters] if isinstance(filters, Filter) else filters
    children: list[dict[str, Any]] = []
    for f in filter_list:
        if f._operator not in _FILTER_TO_SELECTOR_SUPPORTED:
            supported = ", ".join(sorted(_FILTER_TO_SELECTOR_SUPPORTED))
            msg = (
                f"unsupported filter operator for cohort selector: {f._operator!r}. "
                f"Supported operators: {supported}"
            )
            raise ParamValidationError(
                msg,
                code="CD10_UNSUPPORTED_FILTER_OPERATOR",
            )
        prop = f._property
        node: dict[str, Any] = {
            "resourceType": f._resource_type,
            "filterType": f._property_type,
            "defaultType": f._property_type,
            "filterOperator": f._operator,
        }
        if isinstance(prop, CustomPropertyRef):
            node["customPropertyId"] = prop.id
            node["dataset"] = "$mixpanel"
        elif isinstance(prop, InlineCustomProperty):
            effective_type = (
                prop.property_type
                if prop.property_type is not None
                else f._property_type
            )
            node["customProperty"] = {
                "displayFormula": prop.formula,
                "composedProperties": {
                    letter: {
                        "value": pi.name,
                        "type": pi.type,
                        "resourceType": pi.resource_type,
                    }
                    for letter, pi in prop.inputs.items()
                },
                "name": "",
                "description": "",
                "propertyType": effective_type,
                "resourceType": prop.resource_type,
            }
            node["filterType"] = effective_type
            node["defaultType"] = effective_type
            node["dataset"] = "$mixpanel"
            node["resourceType"] = prop.resource_type
        else:
            node["value"] = prop
        if f._value is not None:
            node["filterValue"] = f._value
        children.append(node)
    return {"operator": "and", "children": children}


@dataclass(frozen=True)
class CohortCriteria:
    """A single atomic condition for cohort membership.

    Constructed exclusively via class methods — never instantiate directly.
    Produces selector nodes and behavior entries for the Mixpanel cohort
    definition format (legacy ``selector`` + ``behaviors`` JSON).

    Example:
        ```python
        from mixpanel_headless import CohortCriteria

        # Behavioral criterion
        c = CohortCriteria.did_event("Purchase", at_least=3, within_days=30)

        # Property criterion
        c = CohortCriteria.has_property("plan", "premium")

        # Cohort reference
        c = CohortCriteria.in_cohort(456)
        ```
    """

    _selector_node: dict[str, Any]
    """Expression tree leaf node (behavioral, property, or cohort reference)."""

    _behavior_key: str | None
    """Placeholder behavior key (e.g., ``"bhvr_0"``). ``None`` for non-behavioral."""

    _behavior: dict[str, Any] | None
    """Behavior dict entry (event selector + window/dates). ``None`` for non-behavioral."""

    @classmethod
    def did_event(
        cls,
        event: str,
        *,
        at_least: int | None = None,
        at_most: int | None = None,
        exactly: int | None = None,
        within_days: int | None = None,
        within_weeks: int | None = None,
        within_months: int | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        where: Filter | list[Filter] | None = None,
        aggregation: CohortAggregationType | None = None,
        aggregation_property: str | None = None,
    ) -> CohortCriteria:
        """Create a behavioral criterion based on event frequency.

        Args:
            event: Event name (must be non-empty).
            at_least: Minimum event count (``>=``).
            at_most: Maximum event count (``<=``).
            exactly: Exact event count (``==``).
            within_days: Rolling window in days.
            within_weeks: Rolling window in weeks.
            within_months: Rolling window in months.
            from_date: Absolute start date (YYYY-MM-DD).
            to_date: Absolute end date (YYYY-MM-DD).
            where: Event property filter(s).
            aggregation: Aggregation operator for property-based thresholds
                (total, unique, average, min, max, median). Must be paired
                with ``aggregation_property``.
            aggregation_property: Event property to aggregate (e.g.,
                ``"amount"``). Must be paired with ``aggregation``.

        Returns:
            CohortCriteria with behavioral selector node and behavior entry.

        Raises:
            ParamValidationError: If no frequency param or multiple are
                set (``CD1_FREQUENCY_PARAM_REQUIRED``), frequency is negative
                (``CD2_FREQUENCY_NEGATIVE``), event name is empty/whitespace
                (``CD4_EMPTY_EVENT``), time constraints are missing or
                conflicting (``CD3_TIME_CONSTRAINT_REQUIRED`` /
                ``CD3_WINDOW_NOT_POSITIVE``), dates are malformed/misordered
                (``CD5_FROM_REQUIRES_TO`` / ``CD5_TO_REQUIRES_FROM`` /
                ``CD6_DATE_FORMAT`` / ``CD6_DATE_INVALID`` /
                ``CD6_DATE_ORDER``), aggregation and aggregation_property are
                not both set or both None (``CA1_AGGREGATION_PAIR`` /
                ``CA2_EMPTY_AGGREGATION_PROPERTY``), or a ``where`` filter
                uses an unsupported operator
                (``CD10_UNSUPPORTED_FILTER_OPERATOR``).
        """
        # CD4: Event name must be non-empty
        if not event or not event.strip():
            raise ParamValidationError(
                "event name must be non-empty",
                code="CD4_EMPTY_EVENT",
            )

        # CA1/CA2: aggregation and aggregation_property must both be set or both None
        if (aggregation is None) != (aggregation_property is None):
            raise ParamValidationError(
                "aggregation and aggregation_property must both be set or both be None",
                code="CA1_AGGREGATION_PAIR",
            )

        if aggregation_property is not None and not aggregation_property.strip():
            raise ParamValidationError(
                "aggregation_property must be a non-empty string",
                code="CA2_EMPTY_AGGREGATION_PROPERTY",
            )

        # CD1: Exactly one frequency param required
        freq_params = {
            "at_least": at_least,
            "at_most": at_most,
            "exactly": exactly,
        }
        set_freqs = {k: v for k, v in freq_params.items() if v is not None}
        if len(set_freqs) != 1:
            raise ParamValidationError(
                "exactly one of at_least, at_most, exactly must be set",
                code="CD1_FREQUENCY_PARAM_REQUIRED",
            )

        freq_name, freq_value = next(iter(set_freqs.items()))

        # CD2: Frequency param must be non-negative
        if freq_value < 0:
            raise ParamValidationError(
                "frequency value must be >= 0",
                code="CD2_FREQUENCY_NEGATIVE",
            )

        # Map frequency param to selector operator
        freq_operator_map = {
            "at_least": ">=",
            "at_most": "<=",
            "exactly": "==",
        }
        selector_operator = freq_operator_map[freq_name]

        # CD3: Exactly one time constraint required
        rolling_params = {
            "within_days": within_days,
            "within_weeks": within_weeks,
            "within_months": within_months,
        }
        set_rolling = {k: v for k, v in rolling_params.items() if v is not None}
        has_date_range = from_date is not None or to_date is not None

        if not set_rolling and not has_date_range:
            raise ParamValidationError(
                "exactly one time constraint required "
                "(within_days/weeks/months or from_date+to_date)",
                code="CD3_TIME_CONSTRAINT_REQUIRED",
            )
        if set_rolling and has_date_range:
            raise ParamValidationError(
                "exactly one time constraint required "
                "(within_days/weeks/months or from_date+to_date)",
                code="CD3_TIME_CONSTRAINT_REQUIRED",
            )
        if len(set_rolling) > 1:
            raise ParamValidationError(
                "exactly one time constraint required "
                "(within_days/weeks/months or from_date+to_date)",
                code="CD3_TIME_CONSTRAINT_REQUIRED",
            )

        # Build behavior entry
        behavior_key = "bhvr_0"  # placeholder, re-indexed by to_dict()

        event_selector: dict[str, Any] = {
            "event": event,
            "selector": None,
        }
        if where is not None:
            where_list = [where] if isinstance(where, Filter) else where
            if where_list:
                event_selector["selector"] = _build_event_selector(where_list)

        count_dict: dict[str, Any] = {
            "event_selector": event_selector,
            "type": "absolute",
        }

        # Add aggregation fields when set
        if aggregation is not None and aggregation_property is not None:
            count_dict["aggregationOperator"] = aggregation
            count_dict["property"] = aggregation_property

        behavior: dict[str, Any] = {
            "count": count_dict,
        }

        if set_rolling:
            rolling_name, rolling_value = next(iter(set_rolling.items()))
            if rolling_value <= 0:
                raise ParamValidationError(
                    "time window value must be positive",
                    code="CD3_WINDOW_NOT_POSITIVE",
                )
            unit_map = {
                "within_days": "day",
                "within_weeks": "week",
                "within_months": "month",
            }
            behavior["window"] = {
                "unit": unit_map[rolling_name],
                "value": rolling_value,
            }
        else:
            # Absolute date range
            # CD5: from_date requires to_date (and vice versa)
            if from_date is not None and to_date is None:
                raise ParamValidationError(
                    "from_date requires to_date",
                    code="CD5_FROM_REQUIRES_TO",
                )
            if to_date is not None and from_date is None:
                raise ParamValidationError(
                    "to_date requires from_date",
                    code="CD5_TO_REQUIRES_FROM",
                )

            # CD6: Dates must be YYYY-MM-DD
            # from_date and to_date are guaranteed non-None here:
            # has_date_range is True and CD5 guards above reject mismatched pairs.
            if from_date is None or to_date is None:  # pragma: no cover
                raise ParamValidationError(
                    "exactly one time constraint required "
                    "(within_days/weeks/months or from_date+to_date)",
                    code="CD3_TIME_CONSTRAINT_REQUIRED",
                )
            _validate_cohort_date(from_date)
            _validate_cohort_date(to_date)
            if dt_date.fromisoformat(from_date) > dt_date.fromisoformat(to_date):
                raise ParamValidationError(
                    "from_date must be before or equal to to_date",
                    code="CD6_DATE_ORDER",
                )

            behavior["from_date"] = from_date
            behavior["to_date"] = to_date

        selector_node: dict[str, Any] = {
            "property": "behaviors",
            "value": behavior_key,
            "operator": selector_operator,
            "operand": freq_value,
        }

        return cls(
            _selector_node=selector_node,
            _behavior_key=behavior_key,
            _behavior=behavior,
        )

    @classmethod
    def did_not_do_event(
        cls,
        event: str,
        *,
        within_days: int | None = None,
        within_weeks: int | None = None,
        within_months: int | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> CohortCriteria:
        """Create a criterion for users who did NOT perform an event.

        Shorthand for ``did_event(event, exactly=0, ...)``.

        Args:
            event: Event name.
            within_days: Rolling window in days.
            within_weeks: Rolling window in weeks.
            within_months: Rolling window in months.
            from_date: Absolute start date (YYYY-MM-DD).
            to_date: Absolute end date (YYYY-MM-DD).

        Returns:
            CohortCriteria equivalent to ``did_event(event, exactly=0, ...)``.

        Raises:
            ParamValidationError: On constraint violations (same codes
                as ``did_event``).
        """
        return cls.did_event(
            event,
            exactly=0,
            within_days=within_days,
            within_weeks=within_weeks,
            within_months=within_months,
            from_date=from_date,
            to_date=to_date,
        )

    @classmethod
    def has_property(
        cls,
        property: str,
        value: str | int | float | bool | list[str],
        *,
        operator: Literal[
            "equals",
            "not_equals",
            "contains",
            "not_contains",
            "greater_than",
            "less_than",
            "is_set",
            "is_not_set",
        ] = "equals",
        property_type: Literal[
            "string",
            "number",
            "boolean",
            "datetime",
            "list",
        ] = "string",
    ) -> CohortCriteria:
        """Create a property-based criterion.

        Args:
            property: Property name (must be non-empty).
            value: Value to compare against.
            operator: Comparison operator. Default: ``"equals"``.
            property_type: Data type of the property. Default: ``"string"``.

        Returns:
            CohortCriteria with property selector node.

        Raises:
            ParamValidationError: If property name is empty
                (``CD7_EMPTY_PROPERTY``).
        """
        # CD7: Property name must be non-empty
        if not property or not property.strip():
            raise ParamValidationError(
                "property name must be non-empty",
                code="CD7_EMPTY_PROPERTY",
            )

        selector_operator = _PROPERTY_OPERATOR_MAP[operator]

        selector_node: dict[str, Any] = {
            "property": "user",
            "value": property,
            "operator": selector_operator,
            "operand": value,
            "type": property_type,
        }

        return cls(
            _selector_node=selector_node,
            _behavior_key=None,
            _behavior=None,
        )

    @classmethod
    def property_is_set(cls, property: str) -> CohortCriteria:
        """Check if a user property exists.

        Shorthand for ``has_property(property, "", operator="is_set")``.

        Args:
            property: Property name.

        Returns:
            CohortCriteria checking property existence.

        Raises:
            ParamValidationError: If property name is empty
                (``CD7_EMPTY_PROPERTY``).
        """
        return cls.has_property(property, "", operator="is_set")

    @classmethod
    def property_is_not_set(cls, property: str) -> CohortCriteria:
        """Check if a user property does not exist.

        Shorthand for ``has_property(property, "", operator="is_not_set")``.

        Args:
            property: Property name.

        Returns:
            CohortCriteria checking property non-existence.

        Raises:
            ParamValidationError: If property name is empty
                (``CD7_EMPTY_PROPERTY``).
        """
        return cls.has_property(property, "", operator="is_not_set")

    @classmethod
    def in_cohort(cls, cohort_id: int) -> CohortCriteria:
        """Create a criterion for membership in a saved cohort.

        Args:
            cohort_id: Cohort ID (must be positive integer).

        Returns:
            CohortCriteria with cohort reference selector node.

        Raises:
            ParamValidationError: If cohort_id is not a positive integer
                (``CD8_COHORT_ID_NOT_POSITIVE``).
        """
        if cohort_id <= 0:
            raise ParamValidationError(
                "cohort_id must be a positive integer",
                code="CD8_COHORT_ID_NOT_POSITIVE",
            )

        selector_node: dict[str, Any] = {
            "property": "cohort",
            "value": cohort_id,
            "operator": "in",
        }

        return cls(
            _selector_node=selector_node,
            _behavior_key=None,
            _behavior=None,
        )

    @classmethod
    def not_in_cohort(cls, cohort_id: int) -> CohortCriteria:
        """Create a criterion for non-membership in a saved cohort.

        Args:
            cohort_id: Cohort ID (must be positive integer).

        Returns:
            CohortCriteria with cohort exclusion selector node.

        Raises:
            ParamValidationError: If cohort_id is not a positive integer
                (``CD8_COHORT_ID_NOT_POSITIVE``).
        """
        if cohort_id <= 0:
            raise ParamValidationError(
                "cohort_id must be a positive integer",
                code="CD8_COHORT_ID_NOT_POSITIVE",
            )

        selector_node: dict[str, Any] = {
            "property": "cohort",
            "value": cohort_id,
            "operator": "not in",
        }

        return cls(
            _selector_node=selector_node,
            _behavior_key=None,
            _behavior=None,
        )


_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
"""Control character regex for __post_init__ validation.

Duplicated from validation.py to avoid circular imports.
"""

_MATH_REQUIRING_PROPERTY: frozenset[str] = frozenset(
    {
        "average",
        "median",
        "min",
        "max",
        "p25",
        "p75",
        "p90",
        "p99",
        "percentile",
        "histogram",
        # Advanced property-requiring types
        "unique_values",
        "most_frequent",
        "first_value",
        "multi_attribution",
        "numeric_summary",
    }
)
"""Math types that require a measurement property (for Metric.__post_init__)."""


def _validate_event_name(event: str, class_name: str) -> None:
    """Validate that an event name is non-empty and has no control chars.

    Args:
        event: The event name to validate.
        class_name: Name of the containing class (for error messages).

    Raises:
        ParamValidationError: If event is empty (``EV1_EMPTY_EVENT``)
            or contains control characters (``EV2_CONTROL_CHAR_EVENT``).
    """
    if not event or not event.strip():
        raise ParamValidationError(
            f"{class_name}.event must be a non-empty string",
            code="EV1_EMPTY_EVENT",
        )
    if _CONTROL_CHAR_RE.search(event):
        raise ParamValidationError(
            f"{class_name}.event contains control characters: {event!r}",
            code="EV2_CONTROL_CHAR_EVENT",
        )


def _validate_cohort_args(
    cohort: int | CohortDefinition,
    name: str | None,
    family: Literal["CF", "CB", "CM"],
) -> None:
    """Validate cohort ID and name shared by CohortBreakdown, CohortMetric, and Filter.

    Args:
        cohort: Saved cohort ID or inline definition.
        name: Display name for the cohort.
        family: Error-code family of the caller — ``"CF"`` for
            ``Filter.in_cohort``/``not_in_cohort``, ``"CB"`` for
            ``CohortBreakdown``, ``"CM"`` for ``CohortMetric``. The two
            guards format their registry codes from this prefix.

    Raises:
        ParamValidationError: If cohort ID is not positive
            (``{family}1_COHORT_ID_NOT_POSITIVE``) or name is empty
            when provided (``{family}2_COHORT_NAME_EMPTY``).
    """
    if isinstance(cohort, int) and cohort <= 0:
        raise ParamValidationError(
            "cohort must be a positive integer",
            code=f"{family}1_COHORT_ID_NOT_POSITIVE",
        )
    if name is not None and not name.strip():
        raise ParamValidationError(
            "cohort name must be non-empty when provided",
            code=f"{family}2_COHORT_NAME_EMPTY",
        )


def _sanitize_raw_cohort(raw: dict[str, Any]) -> dict[str, Any]:
    """Remove null ``selector`` keys from behavioral event_selector entries.

    The Mixpanel API calls ``postorder_traverse`` on nested ``selector``
    fields within ``event_selector`` blocks. A ``None`` root causes a
    crash. This function deep-copies the raw cohort dict and removes
    any ``selector: None`` entries from behavioral event_selectors.

    Args:
        raw: Output of ``CohortDefinition.to_dict()``.

    Returns:
        Sanitized deep copy safe for API submission.
    """
    result = copy.deepcopy(raw)
    for _bkey, bval in result.get("behaviors", {}).items():
        count = bval.get("count")
        if isinstance(count, dict):
            es = count.get("event_selector")
            if isinstance(es, dict) and es.get("selector") is None:
                del es["selector"]
    return result


@dataclass(frozen=True, init=False)
class CohortDefinition:
    """A composed set of criteria combined with AND/OR logic.

    Produces valid Mixpanel cohort definition JSON (legacy ``selector`` +
    ``behaviors`` format) via ``to_dict()``. Behavior keys are globally
    re-indexed to ensure uniqueness across arbitrary nesting.

    Example:
        ```python
        from mixpanel_headless import CohortCriteria, CohortDefinition

        cohort = CohortDefinition.all_of(
            CohortCriteria.has_property("plan", "premium"),
            CohortCriteria.did_event("Purchase", at_least=3, within_days=30),
        )
        result = cohort.to_dict()
        # {"selector": {...}, "behaviors": {"bhvr_0": {...}}}
        ```
    """

    _criteria: tuple[CohortCriteria | CohortDefinition, ...]
    """One or more criteria or nested definitions."""

    _operator: Literal["and", "or"]
    """Boolean combinator."""

    def __init__(
        self,
        *criteria: CohortCriteria | CohortDefinition,
    ) -> None:
        """Create a definition combining criteria with AND logic.

        Equivalent to ``CohortDefinition.all_of(*criteria)``.

        Args:
            *criteria: One or more criteria or nested definitions.

        Raises:
            ParamValidationError: If no criteria are provided
                (``CD9_EMPTY_CRITERIA``).
        """
        if not criteria:
            raise ParamValidationError(
                "CohortDefinition requires at least one criterion",
                code="CD9_EMPTY_CRITERIA",
            )
        object.__setattr__(self, "_criteria", criteria)
        object.__setattr__(self, "_operator", "and")

    @classmethod
    def all_of(
        cls,
        *criteria: CohortCriteria | CohortDefinition,
    ) -> CohortDefinition:
        """Combine criteria and/or definitions with AND logic.

        Args:
            *criteria: One or more criteria or nested definitions.

        Returns:
            CohortDefinition with AND combinator.

        Raises:
            ParamValidationError: If no criteria are provided
                (``CD9_EMPTY_CRITERIA``).
        """
        if not criteria:
            raise ParamValidationError(
                "CohortDefinition requires at least one criterion",
                code="CD9_EMPTY_CRITERIA",
            )
        instance = cls.__new__(cls)
        object.__setattr__(instance, "_criteria", criteria)
        object.__setattr__(instance, "_operator", "and")
        return instance

    @classmethod
    def any_of(
        cls,
        *criteria: CohortCriteria | CohortDefinition,
    ) -> CohortDefinition:
        """Combine criteria and/or definitions with OR logic.

        Args:
            *criteria: One or more criteria or nested definitions.

        Returns:
            CohortDefinition with OR combinator.

        Raises:
            ParamValidationError: If no criteria are provided
                (``CD9_EMPTY_CRITERIA``).
        """
        if not criteria:
            raise ParamValidationError(
                "CohortDefinition requires at least one criterion",
                code="CD9_EMPTY_CRITERIA",
            )
        instance = cls.__new__(cls)
        object.__setattr__(instance, "_criteria", criteria)
        object.__setattr__(instance, "_operator", "or")
        return instance

    def to_dict(self) -> dict[str, Any]:
        """Serialize to Mixpanel cohort definition format.

        Produces ``{"selector": {...}, "behaviors": {...}}`` with globally
        re-indexed behavior keys (``bhvr_0``, ``bhvr_1``, ...) ensuring
        uniqueness across arbitrary nesting depth.

        Returns:
            Dict with ``selector`` expression tree and ``behaviors`` map.

        Example:
            ```python
            cohort = CohortDefinition.all_of(
                CohortCriteria.has_property("plan", "premium"),
                CohortCriteria.did_event("Purchase", at_least=3, within_days=30),
            )
            data = cohort.to_dict()
            # {"selector": {"operator": "and", "children": [...]},
            #  "behaviors": {"bhvr_0": {...}}}

            # Pass directly to cohort CRUD:
            ws.create_cohort(CreateCohortParams(
                name="Premium Purchasers",
                definition=data,
            ))
            ```
        """
        # CD10: Behavior key uniqueness is enforced by sequential re-indexing
        # (bhvr_0, bhvr_1, ...) during tree traversal below.
        behaviors: dict[str, Any] = {}
        counter = [0]  # mutable container for closure

        def _collect_and_build(
            item: CohortCriteria | CohortDefinition,
        ) -> dict[str, Any]:
            """Recursively build selector tree and collect behaviors.

            Args:
                item: Criterion or nested definition to process.

            Returns:
                Selector node dict (leaf or combinator).
            """
            if isinstance(item, CohortCriteria):
                # Deep copy: operand may be a mutable list (e.g. has_property
                # with list value), so shallow dict() is not sufficient.
                node = copy.deepcopy(item._selector_node)
                if item._behavior_key is not None and item._behavior is not None:
                    new_key = f"bhvr_{counter[0]}"
                    counter[0] += 1
                    behaviors[new_key] = copy.deepcopy(item._behavior)
                    node["value"] = new_key
                return node
            # CohortDefinition: recurse into children
            children = [_collect_and_build(c) for c in item._criteria]
            return {
                "operator": item._operator,
                "children": children,
            }

        selector = _collect_and_build(self)
        return {"selector": selector, "behaviors": behaviors}


@dataclass(frozen=True)
class CohortBreakdown:
    """Break down query results by cohort membership.

    Represents a cohort-based breakdown dimension for use in the
    ``group_by=`` parameter of ``query()``, ``query_funnel()``,
    and ``query_retention()``.

    Accepts either a saved cohort ID (``int``) or an inline
    ``CohortDefinition``. When ``include_negated=True`` (default),
    both "In Cohort" and "Not In Cohort" segments are shown.

    Attributes:
        cohort: Saved cohort ID (positive integer) or inline
            ``CohortDefinition``.
        name: Display name. Optional for saved cohorts; recommended
            for inline definitions.
        include_negated: Whether to include a "Not In" segment.
            Default: ``True``.

    Example:
        ```python
        from mixpanel_headless import CohortBreakdown

        # Segment by saved cohort
        result = ws.query("Purchase", group_by=CohortBreakdown(123, "Power Users"))

        # Without "Not In" segment
        result = ws.query(
            "Purchase",
            group_by=CohortBreakdown(123, "Power Users", include_negated=False),
        )
        ```
    """

    cohort: int | CohortDefinition
    """Saved cohort ID or inline definition."""

    name: str | None = None
    """Display name for the cohort."""

    include_negated: bool = True
    """Whether to include a 'Not In' segment."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If cohort ID is not positive
                (``CB1_COHORT_ID_NOT_POSITIVE``) or name is empty when
                provided (``CB2_COHORT_NAME_EMPTY``).
        """
        _validate_cohort_args(self.cohort, self.name, family="CB")


@dataclass(frozen=True)
class CohortMetric:
    """Track cohort size over time as an event metric.

    Represents a cohort size metric for use in the ``events=``
    parameter of ``query()`` (insights only). Produces a show clause
    with ``behavior.type: "cohort"`` in the bookmark JSON.

    Cannot be used with ``query_funnel()``, ``query_retention()``,
    or ``query_flow()`` (CM4 — insights only).

    Inline ``CohortDefinition`` is not supported (CM5 — server returns
    500). Use a saved cohort ID instead. This is enforced at construction.

    Attributes:
        cohort: Saved cohort ID (positive integer) or inline
            ``CohortDefinition``.
        name: Display name / series label. Optional for saved
            cohorts; recommended for inline definitions.

    Example:
        ```python
        from mixpanel_headless import CohortMetric, Metric, Formula

        # Track cohort growth
        result = ws.query(CohortMetric(123, "Power Users"), last=90, unit="week")

        # Mix with event metrics and formulas
        result = ws.query(
            [Metric("Login", math="unique"), CohortMetric(123, "Power Users")],
            formula="(B / A) * 100",
            formula_label="Power User %",
        )
        ```
    """

    cohort: int | CohortDefinition
    """Saved cohort ID or inline definition."""

    name: str | None = None
    """Display name / series label."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If cohort ID is not positive
                (``CM1_COHORT_ID_NOT_POSITIVE``), name is empty when provided
                (``CM2_COHORT_NAME_EMPTY``), or cohort is an inline
                ``CohortDefinition`` (``CM5_INLINE_COHORT_METRIC`` — server
                returns 500).
        """
        _validate_cohort_args(self.cohort, self.name, family="CM")
        # CM5: Inline CohortDefinition causes server-side 500.
        if isinstance(self.cohort, CohortDefinition):
            raise ParamValidationError(
                "CohortMetric does not support inline CohortDefinition "
                "(server returns 500). Use a saved cohort ID instead.",
                code="CM5_INLINE_COHORT_METRIC",
            )


@dataclass(frozen=True)
class FrequencyBreakdown:
    """Break down query results by how often users performed an event.

    Used with ``Workspace.query()`` / ``build_params()`` in the
    ``group_by=`` parameter to segment users by event frequency.

    Attributes:
        event: Event name to count frequency for.
        bucket_size: Width of each frequency bucket. Default: ``1``.
        bucket_min: Minimum frequency value. Default: ``0``.
        bucket_max: Maximum frequency value. Default: ``10``.
        label: Display label for the breakdown. ``None`` generates
            ``"<event> Frequency"`` (e.g., ``"Purchase Frequency"``).

    Raises:
        ParamValidationError: If validation rules FB1-FB4 are violated
            (codes ``FB1_EMPTY_EVENT``, ``FB2_BUCKET_SIZE_NOT_POSITIVE``,
            ``FB3_BUCKET_ORDER``, ``FB4_BUCKET_MIN_NEGATIVE``).

    Example:
        ```python
        from mixpanel_headless import FrequencyBreakdown

        # How often users purchased (0-10 in increments of 1)
        result = ws.query("Login", group_by=FrequencyBreakdown("Purchase"))

        # Custom buckets: 0-50 in increments of 5
        result = ws.query(
            "Login",
            group_by=FrequencyBreakdown(
                "Purchase", bucket_size=5, bucket_min=0, bucket_max=50
            ),
        )
        ```
    """

    event: str
    """Event name to count frequency for."""

    bucket_size: int = 1
    """Width of each frequency bucket."""

    bucket_min: int = 0
    """Minimum frequency value."""

    bucket_max: int = 10
    """Maximum frequency value."""

    label: str | None = None
    """Display label for the breakdown."""

    def __post_init__(self) -> None:
        """Validate construction arguments (rules FB1-FB4).

        Raises:
            ParamValidationError: If event is empty
                (``FB1_EMPTY_EVENT``), bucket_size is not positive
                (``FB2_BUCKET_SIZE_NOT_POSITIVE``), bucket_min >= bucket_max
                (``FB3_BUCKET_ORDER``), or bucket_min is negative
                (``FB4_BUCKET_MIN_NEGATIVE``).
        """
        # FB1: event must be non-empty
        if not self.event.strip():
            raise ParamValidationError(
                "FrequencyBreakdown.event must be a non-empty string",
                code="FB1_EMPTY_EVENT",
            )
        # FB2: bucket_size must be positive
        if self.bucket_size <= 0:
            raise ParamValidationError(
                f"FrequencyBreakdown.bucket_size must be positive, "
                f"got {self.bucket_size}",
                code="FB2_BUCKET_SIZE_NOT_POSITIVE",
            )
        # FB4: bucket_min must be non-negative (check before FB3 for clarity)
        if self.bucket_min < 0:
            raise ParamValidationError(
                f"FrequencyBreakdown.bucket_min must be non-negative, "
                f"got {self.bucket_min}",
                code="FB4_BUCKET_MIN_NEGATIVE",
            )
        # FB3: bucket_min must be < bucket_max
        if self.bucket_min >= self.bucket_max:
            raise ParamValidationError(
                f"FrequencyBreakdown.bucket_min ({self.bucket_min}) must be "
                f"less than bucket_max ({self.bucket_max})",
                code="FB3_BUCKET_ORDER",
            )


@dataclass(frozen=True)
class FrequencyFilter:
    """Filter query results by how often users performed an event.

    Used with ``Workspace.query()`` / ``build_params()`` in the
    ``where=`` parameter to restrict results to users meeting a
    frequency threshold.

    The threshold is evaluated **per query time bucket** (the query's
    ``unit``), not over the whole report date range. With the default
    ``unit="day"``, ``FrequencyFilter("Login", value=5)`` keeps only
    users who logged in five or more times within a single day; a user
    who logged in 30 times in a month but never five times on one day
    is excluded from every daily bucket. An empty series (zero-row
    DataFrame) is therefore the expected result when no user reaches
    the threshold inside one bucket, not a sign that the filter failed.
    Choose the ``unit`` that matches the period you mean: ``"day"`` for
    "N times in a day", ``"month"`` for "N times in a month".
    ``unit="month"`` over a multi-month range still yields one threshold
    per month; "N times over the whole period" needs a date range that
    fits inside a single bucket. ``last=`` is always a number of days
    regardless of ``unit``, so pin a month with ``from_date`` /
    ``to_date``.

    ``date_range_value`` / ``date_range_unit`` render as a
    ``behavior.dateRange`` lookback on the wire. In a 2026-09-11 probe
    against the analytics query API they had no observable effect on
    inline insights filters: results were identical with and without a
    31-day lookback. Their behavior for inline filters has not been
    verified against Mixpanel's internal fixtures. Do not rely on them
    to widen the counting window; use ``unit`` instead.

    Attributes:
        event: Event name to count frequency for.
        operator: Comparison operator. Default: ``"is at least"``.
        value: Threshold value for the comparison, counted per query
            time bucket (see above).
        date_range_value: Lookback window size. Must be paired with
            ``date_range_unit``. Emitted as ``behavior.dateRange``; no
            observable effect on inline insights filters (unverified,
            see above).
        date_range_unit: Lookback window unit (``"day"``, ``"week"``,
            ``"month"``). Must be paired with ``date_range_value``.
        event_filters: Property filters applied to the frequency event
            before counting.
        label: Display label for the filter.

    Raises:
        ParamValidationError: If validation rules FF1-FF5 are violated
            (codes ``FF1_EMPTY_EVENT``, ``FF2_INVALID_OPERATOR``,
            ``FF3_VALUE_NEGATIVE``, ``FF4_DATE_RANGE_PAIR``,
            ``FF5_DATE_RANGE_VALUE_NOT_POSITIVE``).

    Example:
        ```python
        from mixpanel_headless import Filter, FrequencyFilter

        # "Users who logged in at least 5 times": the count is taken per
        # bucket, so the query's unit decides what "5 times" means.

        # Per DAY (default unit): purchases by users with 5+ logins on
        # the same day. Often an empty series even when thousands of
        # users logged in 5+ times across the month.
        daily = ws.query(
            "Purchase",
            where=FrequencyFilter("Login", value=5),
            from_date="2026-03-01",
            to_date="2026-03-31",
        )

        # Per MONTH: purchases by users with 5+ logins anywhere in March.
        monthly = ws.query(
            "Purchase",
            where=FrequencyFilter("Login", value=5),
            from_date="2026-03-01",
            to_date="2026-03-31",
            unit="month",
        )

        # Logins by users with 3+ purchases over 50 in the month
        result = ws.query(
            "Login",
            where=FrequencyFilter(
                "Purchase",
                value=3,
                event_filters=[Filter.greater_than("amount", 50)],
            ),
            from_date="2026-03-01",
            to_date="2026-03-31",
            unit="month",
        )
        ```
    """

    event: str
    """Event name to count frequency for."""

    value: int | float
    """Threshold value for the comparison, counted per query time bucket."""

    operator: FrequencyFilterOperator = "is at least"
    """Comparison operator."""

    date_range_value: int | None = None
    """Lookback window size. No observable effect on inline insights filters in
    a 2026-09-11 probe; unverified against platform fixtures."""

    date_range_unit: Literal["day", "week", "month"] | None = None
    """Lookback window unit. No observable effect on inline insights filters in
    a 2026-09-11 probe; unverified against platform fixtures."""

    event_filters: list[Filter] | None = None
    """Property filters applied to the frequency event."""

    label: str | None = None
    """Display label for the filter."""

    def __post_init__(self) -> None:
        """Validate construction arguments (rules FF1-FF5).

        Raises:
            ParamValidationError: If event is empty
                (``FF1_EMPTY_EVENT``), operator is invalid
                (``FF2_INVALID_OPERATOR``), value is negative
                (``FF3_VALUE_NEGATIVE``), date_range_value and
                date_range_unit are not both set or both None
                (``FF4_DATE_RANGE_PAIR``), or date_range_value is not
                positive when set (``FF5_DATE_RANGE_VALUE_NOT_POSITIVE``).
        """
        from mixpanel_headless._internal.bookmark_enums import (
            VALID_FREQUENCY_FILTER_OPERATORS,
        )

        # FF1: event must be non-empty
        if not self.event.strip():
            raise ParamValidationError(
                "FrequencyFilter.event must be a non-empty string",
                code="FF1_EMPTY_EVENT",
            )
        # FF2: operator must be valid
        if self.operator not in VALID_FREQUENCY_FILTER_OPERATORS:
            valid = ", ".join(sorted(VALID_FREQUENCY_FILTER_OPERATORS))
            raise ParamValidationError(
                f"FrequencyFilter.operator must be one of: {valid}; "
                f"got {self.operator!r}",
                code="FF2_INVALID_OPERATOR",
            )
        # FF3: value must be non-negative
        if self.value < 0:
            raise ParamValidationError(
                f"FrequencyFilter.value must be non-negative, got {self.value}",
                code="FF3_VALUE_NEGATIVE",
            )
        # FF4: date_range_value and date_range_unit must both be set or both None
        has_value = self.date_range_value is not None
        has_unit = self.date_range_unit is not None
        if has_value != has_unit:
            raise ParamValidationError(
                "FrequencyFilter.date_range_value and date_range_unit must "
                "both be set or both be None; got date_range_value="
                f"{self.date_range_value!r}, date_range_unit="
                f"{self.date_range_unit!r}",
                code="FF4_DATE_RANGE_PAIR",
            )
        # FF5: date_range_value must be positive if set
        if self.date_range_value is not None and self.date_range_value <= 0:
            raise ParamValidationError(
                f"FrequencyFilter.date_range_value must be positive when set, "
                f"got {self.date_range_value}",
                code="FF5_DATE_RANGE_VALUE_NOT_POSITIVE",
            )


def _normalize_date_key(date_key: str) -> str:
    """Strip timezone offset from ISO timestamps.

    Args:
        date_key: Date string from API response.

    Returns:
        Date string with timezone offset removed if present.
        ``"2024-01-01T00:00:00-07:00"`` → ``"2024-01-01T00:00:00"``,
        ``"2024-01-01T00:00:00"`` → unchanged (hourly),
        ``"2024-01-01"`` → unchanged (daily).
    """
    if len(date_key) > 19 and "T" in date_key:
        return date_key[:19]
    return date_key


def _is_segment_leaf(node: dict[str, Any]) -> bool:
    """Report whether an Insights series node is a leaf.

    A leaf maps date keys (or ``"all"``) to scalars. Any other node maps
    segment values to deeper nodes.

    Args:
        node: One node of an Insights ``series`` tree.

    Returns:
        True when no value of ``node`` is a dict.
    """
    return not any(isinstance(value, dict) for value in node.values())


def _segment_depth(node: dict[str, Any]) -> int:
    """Count the group-by levels above the leaves of an Insights series node.

    Args:
        node: The subtree under one metric name.

    Returns:
        0 for a flat ``{date_or_"all": scalar}`` node, otherwise one more
        than the deepest child. Non-dict children are ignored.
    """
    if _is_segment_leaf(node):
        return 0
    return 1 + max(
        _segment_depth(child) for child in node.values() if isinstance(child, dict)
    )


def _iter_segment_leaves(
    node: dict[str, Any], path: list[str] | None = None
) -> Iterator[tuple[list[str], dict[str, Any]]]:
    """Walk an Insights series node and yield each leaf with its segment path.

    Args:
        node: The subtree under one metric name.
        path: Segment values above ``node``. Callers leave this unset.

    Yields:
        ``(path, leaf)`` pairs. ``path`` is shorter than the tree depth
        for a rollup that stops early, such as the top-level ``$overall``.
    """
    path = path or []
    if _is_segment_leaf(node):
        yield path, node
        return
    for key, child in node.items():
        if isinstance(child, dict):
            yield from _iter_segment_leaves(child, [*path, str(key)])


_QUERY_DF_FIXED_COLUMNS = frozenset({"date", "event", "count"})


def _segment_columns(headers: list[str], depth: int) -> list[str]:
    """Name the segment columns of a ``QueryResult`` DataFrame.

    Args:
        headers: Insights response headers, ``["$metric", prop_1, ...]``.
        depth: Number of group-by levels in the series.

    Returns:
        ``[]`` for no group-by, ``["segment"]`` for one level, and the
        property names from ``headers[1:]`` for two or more levels. When
        those names do not fit (wrong count, empty, duplicated, or equal
        to ``date`` / ``event`` / ``count``), every level falls back to
        ``segment_1`` .. ``segment_N``.
    """
    if depth == 0:
        return []
    if depth == 1:
        return ["segment"]
    names = headers[1:]
    usable = (
        len(headers) == depth + 1
        and all(isinstance(name, str) and name for name in names)
        and len(set(names)) == depth
        and not _QUERY_DF_FIXED_COLUMNS.intersection(names)
    )
    if usable:
        return list(names)
    return [f"segment_{i}" for i in range(1, depth + 1)]


_INSIGHTS_DATED_CHART_TYPES = frozenset(
    {"line", "column", "stacked-line", "stacked-column"}
)
"""Insights chart types whose series leaves are keyed by date, not ``"all"``."""


def _insights_chart_has_dates(params: dict[str, Any]) -> bool:
    """Report whether Insights bookmark params ask for per-date results.

    Used to pick the columns of an empty ``QueryResult.df``, where the
    series has no keys to read the shape from.

    Args:
        params: Bookmark params sent with the query.

    Returns:
        True for a line, column, stacked-line, or stacked-column chart, and
        when ``displayOptions.chartType`` is missing (mode unknown, so the ``date`` column stays). False for
        every other chart type, such as ``bar``, ``pie``, or ``table``.
    """
    display = params.get("displayOptions")
    chart_type = display.get("chartType") if isinstance(display, dict) else None
    if not isinstance(chart_type, str):
        return True
    return chart_type in _INSIGHTS_DATED_CHART_TYPES


@dataclass(frozen=True)
class QueryResult(ResultWithDataFrame):
    """Structured output from a Workspace.query() execution.

    Contains the query response data with lazy DataFrame conversion.
    The series structure varies by query mode:

    - Timeseries: ``{metric_name: {date_string: value}}``
    - Total: ``{metric_name: {"all": value}}``

    Attributes:
        computed_at: When the query was computed (ISO format).
        from_date: Effective start date from response.
        to_date: Effective end date from response.
        headers: Column headers from the insights response.
        series: Query result data (structure varies by mode).
        params: Generated bookmark params sent to API (for debugging/persistence).
        meta: Response metadata (sampling factor, limits hit).

    Example:
        ```python
        result = ws.query("Login", math="unique", last=7)

        # DataFrame access
        print(result.df.head())

        # Inspect generated params
        print(result.params)

        # Save as a report
        ws.create_bookmark(CreateBookmarkParams(
            name="Login Uniques (7d)",
            bookmark_type="insights",
            params=result.params,
        ))
        ```
    """

    computed_at: str
    """When the query was computed (ISO format)."""

    from_date: str
    """Effective start date from response."""

    to_date: str
    """Effective end date from response."""

    headers: list[str] = field(default_factory=list)
    """Column headers from the insights response."""

    series: dict[str, Any] = field(default_factory=dict)
    """Query result data.

    For timeseries: ``{metric_name: {date_string: value}}``
    For total: ``{metric_name: {"all": value}}``
    With ``group_by``, each property adds one level of segment keys
    between the metric name and the leaf, with an ``$overall`` rollup
    key at every level.
    """

    params: dict[str, Any] = field(default_factory=dict)
    """Generated bookmark params sent to API (for debugging/persistence)."""

    meta: dict[str, Any] = field(default_factory=dict)
    """Response metadata. Conforms to :class:`QueryMeta`
    (sampling_factor, is_cached, computation_time, query_id)."""

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame.

        For timeseries mode: columns are ``date``, ``event``, ``count``.
        For total mode: columns are ``event``, ``count``.
        For segmented timeseries (with ``group_by``): columns are
        ``date``, ``event``, ``segment``, ``count``.
        For segmented total (with ``group_by``): columns are
        ``event``, ``segment``, ``count``.

        With two or more ``group_by`` properties, the single ``segment``
        column becomes one column per property, named from
        ``headers[1:]`` (for example ``event``, ``auth``, ``status_code``,
        ``count``). If those names are missing, do not match the number
        of levels, are empty or duplicated, or equal ``date``, ``event``,
        or ``count``, the columns are ``segment_1`` .. ``segment_N``.

        Rollup rows are kept: a row that summarizes a level has
        ``$overall`` in that column and in every column below it. For
        unique counts, averages, and percentiles a rollup is not the sum
        of its children, so it cannot be rebuilt from the leaf rows.
        To keep leaf rows only:

        ```python
        df = result.df
        leaves = df[(df[["auth", "status_code"]] != "$overall").all(axis=1)]
        ```

        An empty result (no matching data) has the same columns as a
        non-empty one. The segment columns come from ``headers``, and
        ``date`` is present for a line, column, stacked-line, or
        stacked-column chart. It is also present when ``params`` has no ``displayOptions.chartType``.

        Returns:
            Normalized DataFrame with one row per (date, metric, segment
            path) combination. Segment depth is detected from the nesting
            of ``series``.
        """
        if self._df_cache is not None:
            return self._df_cache

        metrics = {
            name: node for name, node in self.series.items() if isinstance(node, dict)
        }
        depth = max((_segment_depth(node) for node in metrics.values()), default=0)
        seg_cols = _segment_columns(self.headers, depth)

        rows: list[dict[str, Any]] = []
        has_dates = False

        for metric_name, node in metrics.items():
            for path, leaf in _iter_segment_leaves(node):
                # A branch that stops early is a rollup: pad with $overall.
                padded = path + ["$overall"] * (depth - len(path))
                segments = dict(zip(seg_cols, padded, strict=True))
                for date_key, value in leaf.items():
                    row: dict[str, Any] = {"event": metric_name, **segments}
                    if date_key != "all":
                        has_dates = True
                        row["date"] = _normalize_date_key(date_key)
                    row["count"] = value
                    rows.append(row)

        if not rows:
            # No data to read the shape from: take it from the request.
            has_dates = _insights_chart_has_dates(self.params)
            # headers[0] labels the metric: "$metric" for an inline metric,
            # "$event" for a saved metric reference. The rest are group-bys.
            has_metric_header = bool(self.headers) and self.headers[0] in (
                "$metric",
                "$event",
            )
            empty_depth = len(self.headers) - 1 if has_metric_header else 0
            seg_cols = _segment_columns(self.headers, empty_depth)

        cols = (["date"] if has_dates else []) + ["event", *seg_cols, "count"]
        result_df = pd.DataFrame(rows, columns=cols)

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with all QueryResult fields.
        """
        return {
            "computed_at": self.computed_at,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "headers": self.headers,
            "series": self.series,
            "params": self.params,
            "meta": self.meta,
        }


# =============================================================================
# Typed Result Structures (TypedDicts for agent-friendly result access)
# =============================================================================


class QueryMeta(TypedDict, total=False):
    """Response metadata shared across all query result types.

    All fields are optional since the API may omit them depending on
    the query type and server-side configuration.

    Attributes:
        sampling_factor: Fraction of data sampled (1.0 = no sampling).
        is_cached: Whether the result was served from cache.
        computation_time: Server-side computation time in milliseconds.
        query_id: Unique identifier for this query execution.
    """

    sampling_factor: float
    is_cached: bool
    computation_time: float
    query_id: str


class FunnelStepData(TypedDict):
    """Step-level data in a funnel query result.

    Each element in ``FunnelQueryResult.steps_data`` conforms to this
    structure. Provides per-step conversion metrics and timing data.

    Attributes:
        event: Event name for this funnel step.
        count: Number of users/events that reached this step.
        step_conv_ratio: Conversion rate from the previous step (0.0-1.0).
        overall_conv_ratio: Conversion rate from the first step (0.0-1.0).
        avg_time: Average time from the previous step (seconds).
        avg_time_from_start: Average time from the first step (seconds).
    """

    event: str
    count: int
    step_conv_ratio: float
    overall_conv_ratio: float
    avg_time: float
    avg_time_from_start: float


class RetentionCohortData(TypedDict):
    """Cohort-level data in a retention query result.

    Each value in ``RetentionQueryResult.cohorts`` and related segment
    dicts conforms to this structure. Contains the cohort size and
    per-bucket retention counts and rates.

    Attributes:
        first: Size of the cohort (number of users who performed the
            born event in this period).
        counts: List of retained user counts per retention bucket.
            Index 0 is the born bucket (always equals ``first``).
        rates: List of retention rates per bucket (0.0-1.0).
            Index 0 is always 1.0 (100% retention at birth).
    """

    first: int
    counts: list[int]
    rates: list[float]


class FlowStepNode(TypedDict, total=False):
    """Node data in a flow query result.

    Each element in ``FlowQueryResult.steps`` conforms to this
    structure. Represents a single node in the flow graph.

    Attributes:
        event: Event name for this flow node.
        totalCount: Total count as a string (API returns string,
            parsed to int by ``nodes_df``).
        type: Node type (ANCHOR, NORMAL, DROPOFF, PRUNED, etc.).
        anchorType: Anchor classification (NORMAL, RELATIVE_REVERSE,
            RELATIVE_FORWARD).
        isCustomEvent: Whether this is a custom event.
        conversionRateChange: Change in conversion rate at this node.
    """

    event: str
    totalCount: str
    type: FlowNodeType
    anchorType: FlowAnchorType
    isCustomEvent: bool
    conversionRateChange: float | None


class FlowEdge(TypedDict, total=False):
    """Edge data in a flow query result.

    Each element in ``FlowQueryResult.flows`` conforms to this
    structure. Represents a transition between nodes in the flow.

    Attributes:
        source: Source event name.
        target: Target event name.
        count: Number of users/events traversing this edge.
        step: Step index in the flow.
    """

    source: str
    target: str
    count: int
    step: int


# =============================================================================
# Funnel Query Types (Phase 032)
# =============================================================================

# FunnelMathType is re-exported from _literal_types (imported above)
# for backward compatibility.


@dataclass(frozen=True)
class FunnelStep:
    """A single step in a funnel query.

    Use plain event-name strings for simple funnels. Use ``FunnelStep``
    objects when you need per-step filters, labels, or ordering overrides.

    Attributes:
        event: Mixpanel event name for this funnel step.
        label: Display label for this step. Defaults to the event name
            when ``None``.
        filters: Per-step filter conditions. Each ``Filter`` restricts
            which events count for this step. ``None`` means no filters.
        filters_combinator: How per-step filters combine.
            ``"all"`` requires all filters to match (AND logic).
            ``"any"`` requires any filter to match (OR logic).
        order: Per-step ordering override. Only meaningful when the
            top-level funnel ``order`` is ``"any"``. ``None`` inherits
            the top-level order.

    Example:
        ```python
        from mixpanel_headless import FunnelStep, Filter

        # Simple step (equivalent to just using "Signup" string)
        step1 = FunnelStep("Signup")

        # Step with per-step filter and label
        step2 = FunnelStep(
            "Purchase",
            label="High-Value Purchase",
            filters=[Filter.greater_than("amount", 50)],
        )

        ws.query_funnel([step1, step2])
        ```
    """

    event: str
    """Mixpanel event name for this funnel step."""

    label: str | None = None
    """Display label for this step (defaults to event name)."""

    filters: list[Filter] | None = None
    """Per-step filter conditions."""

    filters_combinator: FiltersCombinator = "all"
    """How per-step filters combine (AND/OR)."""

    order: FunnelOrder | None = None
    """Per-step ordering override (only meaningful with top-level order='any')."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ValueError: If event is empty or contains control characters (FS1).
        """
        _validate_event_name(self.event, "FunnelStep")


@dataclass(frozen=True)
class Exclusion:
    """An event to exclude between funnel steps.

    Users who perform the excluded event within the specified step range
    are removed from the funnel. Use plain strings for full-range
    exclusions; use ``Exclusion`` objects when you need to target
    specific step ranges.

    Attributes:
        event: Event name to exclude between steps.
        from_step: Start of exclusion range (0-indexed, inclusive).
            Defaults to 0 (first step).
        to_step: End of exclusion range (0-indexed, inclusive).
            ``None`` means up to the last step in the funnel.

    Example:
        ```python
        from mixpanel_headless import Exclusion

        # Exclude between all steps (same as using string "Logout")
        ex1 = Exclusion("Logout")

        # Exclude only between steps 1 and 2
        ex2 = Exclusion("Refund", from_step=1, to_step=2)

        ws.query_funnel(
            ["Signup", "Add to Cart", "Purchase"],
            exclusions=[ex1, ex2],
        )
        ```
    """

    event: str
    """Event name to exclude between steps."""

    from_step: int = 0
    """Start of exclusion range (0-indexed, inclusive)."""

    to_step: int | None = None
    """End of exclusion range (0-indexed, inclusive). None = last step."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If event is empty (``EV1_EMPTY_EVENT``
                / ``EV2_CONTROL_CHAR_EVENT``), from_step is negative
                (``EX1_FROM_STEP_NEGATIVE``), or to_step < from_step
                (``EX2_STEP_ORDER``).
        """
        _validate_event_name(self.event, "Exclusion")
        if self.from_step < 0:
            raise ParamValidationError(
                f"Exclusion.from_step must be >= 0, got {self.from_step}",
                code="EX1_FROM_STEP_NEGATIVE",
            )
        if self.to_step is not None and self.to_step < self.from_step:
            raise ParamValidationError(
                f"Exclusion.to_step ({self.to_step}) must be >= "
                f"from_step ({self.from_step})",
                code="EX2_STEP_ORDER",
            )


@dataclass(frozen=True)
class HoldingConstant:
    """A property to hold constant across all funnel steps.

    When a property is held constant, only users whose property value
    is the same at every funnel step are counted as converting. For
    example, holding ``"platform"`` constant means a user who signed up
    on iOS but purchased on web is not counted as converting.

    Attributes:
        property: Property name to hold constant across steps.
        resource_type: Whether this is an event property or a
            user-profile property. Defaults to ``"events"``.

    Example:
        ```python
        from mixpanel_headless import HoldingConstant

        # Hold an event property constant (default)
        hc1 = HoldingConstant("platform")

        # Hold a user-profile property constant
        hc2 = HoldingConstant("plan_tier", resource_type="people")

        ws.query_funnel(
            ["Signup", "Purchase"],
            holding_constant=[hc1, hc2],
        )
        ```
    """

    property: str
    """Property name to hold constant across steps."""

    resource_type: Literal["events", "people"] = "events"
    """Whether this is an event property or user-profile property."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If property is empty
                (``HC1_EMPTY_PROPERTY``).
        """
        if not self.property or not self.property.strip():
            raise ParamValidationError(
                "HoldingConstant.property must be a non-empty string",
                code="HC1_EMPTY_PROPERTY",
            )


@dataclass(frozen=True)
class FunnelQueryResult(ResultWithDataFrame):
    """Result of a funnel query via the insights API.

    Contains step-level conversion data, timing information, the
    generated bookmark params (for debugging or persisting as a saved
    report), and a lazy DataFrame conversion.

    Unlike ``FunnelResult`` (which wraps the legacy funnel API), this
    type wraps the richer bookmark-based insights API response and
    provides additional fields like ``avg_time``, ``avg_time_from_start``,
    and the ``params`` dict.

    Attributes:
        computed_at: When the query was computed (ISO format).
        from_date: Effective start date from the response.
        to_date: Effective end date from the response.
        steps_data: Step-level results. Each dict contains keys:
            ``event``, ``count``, ``step_conv_ratio``,
            ``overall_conv_ratio``, ``avg_time``,
            ``avg_time_from_start``.
        series: Raw series data from the API (for advanced use).
        params: Generated bookmark params sent to the API
            (for debugging or persistence via ``create_bookmark``).
        meta: Response metadata (e.g. ``sampling_factor``,
            ``is_cached``).

    Example:
        ```python
        result = ws.query_funnel(["Signup", "Purchase"])

        # Overall conversion
        print(result.overall_conversion_rate)  # e.g. 0.12

        # DataFrame view
        print(result.df)
        #   step  event   count  step_conv_ratio  overall_conv_ratio  ...

        # Save as a report
        ws.create_bookmark(CreateBookmarkParams(
            name="Signup → Purchase Funnel",
            bookmark_type="funnels",
            params=result.params,
        ))
        ```
    """

    computed_at: str
    """When the query was computed (ISO format)."""

    from_date: str
    """Effective start date from the response."""

    to_date: str
    """Effective end date from the response."""

    steps_data: list[dict[str, Any]] = field(default_factory=list)
    """Step-level results. Each dict conforms to :class:`FunnelStepData`
    (event, count, step_conv_ratio, overall_conv_ratio, avg_time,
    avg_time_from_start)."""

    series: dict[str, Any] = field(default_factory=dict)
    """Raw series data from the API."""

    params: dict[str, Any] = field(default_factory=dict)
    """Generated bookmark params sent to API."""

    meta: dict[str, Any] = field(default_factory=dict)
    """Response metadata. Conforms to :class:`QueryMeta`
    (sampling_factor, is_cached, computation_time, query_id)."""

    @property
    def overall_conversion_rate(self) -> float:
        """End-to-end conversion rate from first to last step.

        Returns:
            Float between 0.0 and 1.0 representing the fraction of
            users who completed all funnel steps. Returns 0.0 if
            ``steps_data`` is empty.
        """
        if not self.steps_data:
            return 0.0
        last = self.steps_data[-1]
        return float(last.get("overall_conv_ratio", 0.0))

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with one row per funnel step.

        Columns: ``step``, ``event``, ``count``, ``step_conv_ratio``,
        ``overall_conv_ratio``, ``avg_time``, ``avg_time_from_start``.

        Returns:
            Normalized DataFrame with one row per step.
        """
        if self._df_cache is not None:
            return self._df_cache

        cols = [
            "step",
            "event",
            "count",
            "step_conv_ratio",
            "overall_conv_ratio",
            "avg_time",
            "avg_time_from_start",
        ]

        rows: list[dict[str, Any]] = []
        for i, step in enumerate(self.steps_data, start=1):
            rows.append(
                {
                    "step": i,
                    "event": step.get("event", f"Step {i}"),
                    "count": step.get("count", 0),
                    "step_conv_ratio": step.get("step_conv_ratio", 0.0),
                    "overall_conv_ratio": step.get("overall_conv_ratio", 0.0),
                    "avg_time": step.get("avg_time", 0.0),
                    "avg_time_from_start": step.get("avg_time_from_start", 0.0),
                }
            )

        result_df = (
            pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with all FunnelQueryResult fields.
        """
        return {
            "computed_at": self.computed_at,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "steps_data": self.steps_data,
            "series": self.series,
            "params": self.params,
            "meta": self.meta,
        }


# =============================================================================
# Retention Query Types (Phase 033)
# =============================================================================

# RetentionAlignment, RetentionMode, RetentionMathType are re-exported
# from _literal_types (imported above) for backward compatibility.


@dataclass(frozen=True)
class RetentionEvent:
    """An event specification for retention queries.

    Wraps an event name with optional per-event filters. Use plain
    event-name strings for simple retention queries. Use ``RetentionEvent``
    objects when you need per-event filter conditions.

    Attributes:
        event: Mixpanel event name.
        filters: Per-event filter conditions. Each ``Filter`` restricts
            which events count. ``None`` means no filters.
        filters_combinator: How per-event filters combine.
            ``"all"`` requires all filters to match (AND logic).
            ``"any"`` requires any filter to match (OR logic).

    Example:
        ```python
        from mixpanel_headless import RetentionEvent, Filter

        # Simple event (equivalent to just using "Signup" string)
        born = RetentionEvent("Signup")

        # Event with per-event filter
        born = RetentionEvent(
            "Signup",
            filters=[Filter.equals("source", "organic")],
        )

        ws.query_retention(born, "Login")
        ```
    """

    event: str
    """Mixpanel event name."""

    filters: list[Filter] | None = None
    """Per-event filter conditions."""

    filters_combinator: FiltersCombinator = "all"
    """How per-event filters combine (AND/OR)."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ValueError: If event is empty or contains control characters (RE1).
        """
        _validate_event_name(self.event, "RetentionEvent")


@dataclass(frozen=True)
class RetentionQueryResult(ResultWithDataFrame):
    """Result of a retention query via the insights API.

    Contains cohort-level retention data, the generated bookmark params
    (for debugging or persisting as a saved report), and a lazy
    DataFrame conversion. Supports both unsegmented and segmented
    (``group_by``) queries.

    Attributes:
        computed_at: When the query was computed (ISO format).
        from_date: Effective start date from the response.
        to_date: Effective end date from the response.
        cohorts: Aggregate cohort-level retention data. Keys are cohort
            date strings (``YYYY-MM-DD``), values are dicts with
            ``first`` (cohort size), ``counts`` (list of retained user
            counts per bucket), and ``rates`` (list of retention rates
            per bucket). For segmented queries, this contains the
            ``$overall`` aggregate.
        average: Synthetic ``$average`` cohort data. Same structure
            as individual cohort entries.
        params: Generated bookmark params sent to the API
            (for debugging or persistence via ``create_bookmark``).
        meta: Response metadata (e.g. ``sampling_factor``,
            ``is_cached``).
        segments: Per-segment cohort data. Maps segment name to a dict
            of cohort_date → {first, counts, rates}. Empty for
            unsegmented queries.
        segment_averages: Per-segment ``$average`` cohort data. Maps
            segment name to {first, counts, rates}. Empty for
            unsegmented queries.

    Example:
        ```python
        # Unsegmented retention
        result = ws.query_retention("Signup", "Login")
        print(result.df)
        #   cohort_date  bucket  count  rate

        # Segmented retention
        result = ws.query_retention(
            "Signup", "Login", group_by="platform"
        )
        print(result.df)
        #   segment  cohort_date  bucket  count  rate
        for name, cohorts in result.segments.items():
            print(f"{name}: {len(cohorts)} cohorts")
        ```
    """

    computed_at: str
    """When the query was computed (ISO format)."""

    from_date: str
    """Effective start date from the response."""

    to_date: str
    """Effective end date from the response."""

    cohorts: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Cohort-level retention data. Each value conforms to
    :class:`RetentionCohortData` (first, counts, rates).

    For segmented queries, this contains the ``$overall`` aggregate.
    """

    average: dict[str, Any] = field(default_factory=dict)
    """Synthetic $average cohort data. Conforms to :class:`RetentionCohortData`."""

    params: dict[str, Any] = field(default_factory=dict)
    """Generated bookmark params sent to API."""

    meta: dict[str, Any] = field(default_factory=dict)
    """Response metadata. Conforms to :class:`QueryMeta`."""

    segments: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    """Per-segment cohort data. Each inner value conforms to
    :class:`RetentionCohortData` (first, counts, rates).

    Empty for unsegmented queries. Populated when ``group_by`` is used
    and the API returns breakdown segments alongside ``$overall``.
    """

    segment_averages: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Per-segment $average cohort data. Each value conforms to
    :class:`RetentionCohortData`.

    Empty for unsegmented queries.
    """

    @property
    def df(self) -> pd.DataFrame:
        """Convert to DataFrame with one row per (cohort_date, bucket) pair.

        For unsegmented queries, columns are:
        ``cohort_date``, ``bucket``, ``count``, ``rate``.

        For segmented queries (when ``segments`` is non-empty), columns are:
        ``segment``, ``cohort_date``, ``bucket``, ``count``, ``rate``.

        Returns:
            Normalized DataFrame. Empty DataFrame with correct columns
            if data is empty.
        """
        if self._df_cache is not None:
            return self._df_cache

        rows: list[dict[str, Any]] = []

        if self.segments:
            cols = ["segment", "cohort_date", "bucket", "count", "rate"]
            for segment_name in sorted(self.segments.keys()):
                segment_cohorts = self.segments[segment_name]
                for cohort_date in sorted(segment_cohorts.keys()):
                    cohort = segment_cohorts[cohort_date]
                    counts = cohort.get("counts", [])
                    rates = cohort.get("rates", [])
                    for i, count in enumerate(counts):
                        rows.append(
                            {
                                "segment": segment_name,
                                "cohort_date": cohort_date,
                                "bucket": i,
                                "count": count,
                                "rate": rates[i] if i < len(rates) else 0.0,
                            }
                        )
        else:
            cols = ["cohort_date", "bucket", "count", "rate"]
            for cohort_date in sorted(self.cohorts.keys()):
                cohort = self.cohorts[cohort_date]
                counts = cohort.get("counts", [])
                rates = cohort.get("rates", [])
                for i, count in enumerate(counts):
                    rows.append(
                        {
                            "cohort_date": cohort_date,
                            "bucket": i,
                            "count": count,
                            "rate": rates[i] if i < len(rates) else 0.0,
                        }
                    )

        result_df = (
            pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)
        )

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns:
            Dictionary with all RetentionQueryResult fields.
            Includes ``segments`` and ``segment_averages`` only
            when non-empty.
        """
        d: dict[str, Any] = {
            "computed_at": self.computed_at,
            "from_date": self.from_date,
            "to_date": self.to_date,
            "cohorts": self.cohorts,
            "average": self.average,
            "params": self.params,
            "meta": self.meta,
        }
        if self.segments:
            d["segments"] = self.segments
        if self.segment_averages:
            d["segment_averages"] = self.segment_averages
        return d


def _safe_int(value: Any, default: int = 0) -> int:
    """Parse a value to int, returning *default* on failure.

    The Mixpanel flows API returns ``totalCount`` as a string.
    Some edge cases (empty string, ``None``, non-numeric) would
    crash a bare ``int()`` call.  Emits a warning when unexpected
    types or non-numeric strings are encountered so that silent
    data corruption is detectable.

    Args:
        value: Value to parse (typically a string like ``"100"``).
        default: Fallback when parsing fails. Default: ``0``.

    Returns:
        Parsed integer, or *default* if parsing fails.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            warnings.warn(
                f"Non-numeric string for count field: {value!r}; "
                f"using default {default}",
                stacklevel=2,
            )
            return default
    if value is None:
        return default
    warnings.warn(
        f"Unexpected type for count field: "
        f"{type(value).__name__} ({value!r}); using default {default}",
        stacklevel=2,
    )
    return default


# =============================================================================
# Inline Behaviors and Behavior Metrics
# =============================================================================


def _validate_behavior_event(event: str, where: str) -> None:
    """Validate one event name that a behavior holds as a plain string.

    Args:
        event: The event name.
        where: The field path for messages, for example
            ``"FunnelBehavior.steps[1]"``.

    Raises:
        ParamValidationError: If the name is empty or blank
            (``BH2_EMPTY_EVENT``) or contains control characters
            (``EV2_CONTROL_CHAR_EVENT``).
    """
    if not event.strip():
        raise ParamValidationError(
            f"{where} must be a non-empty event name",
            code="BH2_EMPTY_EVENT",
        )
    if _CONTROL_CHAR_RE.search(event):
        raise ParamValidationError(
            f"{where} contains control characters: {event!r}",
            code="EV2_CONTROL_CHAR_EVENT",
        )


def _check_behavior_ref_type(
    ref: BehaviorRef, needed: Literal["simple", "funnel", "retention"], where: str
) -> None:
    """Check that a saved-behavior reference has the type a metric needs.

    The server expands a behavior id without checking its type, so a
    reference of another type would run the wrong behavior.

    Args:
        ref: The saved-behavior reference.
        needed: The behavior type the metric needs.
        where: The field path for messages, for example
            ``"FunnelMetric.behavior"``.

    Raises:
        ParamValidationError: If the types differ
            (``BH5_BEHAVIOR_REF_TYPE``).
    """
    if ref.type != needed:
        raise ParamValidationError(
            f"{where} is BehaviorRef({ref.id}, {ref.type!r}); it needs a "
            f"{needed} behavior",
            code="BH5_BEHAVIOR_REF_TYPE",
        )


def _check_index(value: int | None, where: str) -> None:
    """Check an optional zero-based index of a funnel or retention metric.

    Args:
        value: The index, or ``None``.
        where: The field path for messages, for example
            ``"FunnelMetric.step_index"``.

    Raises:
        ParamValidationError: If the value is set and is not an ``int`` of
            zero or more (``MT4_INVALID_INDEX``); a ``bool`` is not an index.
    """
    if value is not None and not _is_index(value):
        raise ParamValidationError(
            f"{where} must be an integer >= 0, got {value!r}",
            code="MT4_INVALID_INDEX",
        )


def _property_math_problem(
    math: str, prop: PropertySpec | None
) -> Literal["missing", "rejected"] | None:
    """Compare a math type with the presence of a measurement property.

    Uses the same property-math sets as the query validators: a math in
    the property-requiring set needs a property, ``total`` takes one
    optionally, and every other math takes none. For a math that needs a
    property, an empty or whitespace-only name counts as no property: it
    names nothing to aggregate, and the funnel builder writes an empty
    name as a null property.

    Args:
        math: The math type.
        prop: The measurement property, or ``None``.

    Returns:
        ``"missing"`` when the math needs a property and none is set or
        the name is blank, ``"rejected"`` when a property is set on a math
        that takes none, or ``None`` when the two agree.
    """
    from mixpanel_headless._internal.bookmark_enums import MATH_PROPERTY_OPTIONAL

    if math in _MATH_REQUIRING_PROPERTY:
        blank = prop is None or (isinstance(prop, str) and not prop.strip())
        return "missing" if blank else None
    if prop is not None and math not in MATH_PROPERTY_OPTIONAL:
        return "rejected"
    return None


def _property_maths(maths: tuple[str, ...]) -> list[str]:
    """List the math types in ``maths`` that accept a measurement property.

    Args:
        maths: The members of a math ``Literal`` alias.

    Returns:
        The sorted members that need or accept a property.
    """
    from mixpanel_headless._internal.bookmark_enums import MATH_PROPERTY_OPTIONAL

    return sorted(
        m for m in maths if m in _MATH_REQUIRING_PROPERTY or m in MATH_PROPERTY_OPTIONAL
    )


@dataclass(frozen=True)
class CustomEventRef:
    """A reference to a saved custom event by its integer ID.

    A custom event is a saved union of events, with optional filters, under
    one name. Use this reference as the event of a :class:`Metric` or as
    an event of a :class:`SimpleBehavior`, to count the custom event
    instead of one raw event. The query counts each user once across the
    events of the union.

    The ID is ``CustomEvent.id`` from :meth:`Workspace.create_custom_event`,
    or ``custom_event_id`` of an entry of :meth:`Workspace.list_custom_events`.
    Where a query takes an event name only (a ``query_funnel`` step, a
    ``query_retention`` event), pass the name ``"$custom_event:<id>"``
    instead. The display name of a custom event is not an event name: it
    matches no events and returns zero rows, with no error.

    Attributes:
        id: The custom event's server-assigned ID.

    Example:
        ```python
        from mixpanel_headless import CustomEventRef, Metric

        # Unique users of the custom event 42
        result = ws.query(Metric(CustomEventRef(42), math="unique"))

        # The same custom event as a funnel step, by name
        result = ws.query_funnel(["$custom_event:42", "Purchase"])
        ```
    """

    id: int
    """The custom event's server-assigned ID."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If the id is not a positive integer
                (``CE1_INVALID_ID``); a ``bool`` is not an id.
        """
        if not _is_positive_int(self.id):
            raise ParamValidationError(
                f"CustomEventRef id must be a positive integer, got {self.id!r}",
                code="CE1_INVALID_ID",
            )


@dataclass(frozen=True)
class SimpleBehavior:
    """One or more events that count as one behavior.

    A user performs the behavior when the user does any of the events. The
    query counts the events as one series: unique users are counted once
    across all the events, and totals add up. Each event is an event name,
    a :class:`CustomEventRef`, or a :class:`FunnelStep` (for per-event
    filters; the step ``order`` has no effect here).

    Filters go on each event (a ``FunnelStep`` with ``filters``). The
    query server ignores filters on the behavior as a whole, so this type
    has none.

    Attributes:
        events: The events, at least one.
        name: The series label. The query server counts the events as one
            series only under a non-empty name, so ``None`` (or a blank
            name) makes the library join the event names with ``" or "``.

    Example:
        ```python
        from mixpanel_headless import (
            CustomEventRef,
            Filter,
            FunnelStep,
            Metric,
            SimpleBehavior,
        )

        # Any of three sign-in events, as one series named "Signed in"
        signed_in = SimpleBehavior(
            ["Login", "SSO Login", CustomEventRef(42)], name="Signed in"
        )
        result = ws.query(Metric(signed_in, math="unique"))

        # Per-event filters through FunnelStep
        big_purchase = SimpleBehavior(
            [FunnelStep("Purchase", filters=[Filter.greater_than("amount", 100)])]
        )
        ```
    """

    events: list[str | CustomEventRef | FunnelStep]
    """The events, at least one."""

    name: str | None = None
    """The series label; ``None`` joins the event names with ``" or "``."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If there are no events
                (``BH1_STEP_COUNT``), an event name is blank
                (``BH2_EMPTY_EVENT``), or an event name contains control
                characters (``EV2_CONTROL_CHAR_EVENT``).
        """
        if len(self.events) < 1:
            raise ParamValidationError(
                "SimpleBehavior needs at least 1 event (got 0)",
                code="BH1_STEP_COUNT",
            )
        for i, event in enumerate(self.events):
            if isinstance(event, str):
                _validate_behavior_event(event, f"SimpleBehavior.events[{i}]")


@dataclass(frozen=True)
class FunnelBehavior:
    """An ordered sequence of two or more steps that users convert through.

    The fields use the parameter names and the defaults of
    :meth:`Workspace.query_funnel`, so a funnel behavior and a
    ``query_funnel`` call over the same steps count the same way. The web
    app starts a new funnel behavior with a 7-day window; pass
    ``conversion_window=7`` to match it.

    Attributes:
        steps: The funnel steps, at least two. Each is an event name or a
            :class:`FunnelStep`.
        conversion_window: How long users have to complete the funnel.
            Default: ``14``.
        conversion_window_unit: The unit of ``conversion_window``.
            Default: ``"day"``.
        order: ``"loose"`` requires the steps in order, with other events
            between them allowed. ``"any"`` accepts the steps in any order.
            Default: ``"loose"``.
        exclusions: Events that remove a user from the funnel between
            steps. Each is an event name or an :class:`Exclusion`.
        holding_constant: Properties that must keep the same value at every
            step. One name, one :class:`HoldingConstant`, or a list of them.
        reentry_mode: How users re-enter the funnel after they convert.
            ``None`` uses the server default.

    Example:
        ```python
        from mixpanel_headless import Exclusion, FunnelBehavior

        checkout = FunnelBehavior(
            ["View Cart", "Checkout", "Purchase"],
            conversion_window=1,
            conversion_window_unit="hour",
            exclusions=[Exclusion("Remove From Cart", from_step=0, to_step=1)],
            holding_constant="platform",
        )
        ```
    """

    steps: list[str | FunnelStep]
    """The funnel steps, at least two."""

    conversion_window: int = 14
    """How long users have to complete the funnel."""

    conversion_window_unit: ConversionWindowUnit = "day"
    """The unit of ``conversion_window``."""

    order: FunnelOrder = "loose"
    """Step ordering mode (``"loose"`` or ``"any"``)."""

    exclusions: list[str | Exclusion] | None = None
    """Events that remove a user from the funnel between steps."""

    holding_constant: str | HoldingConstant | list[str | HoldingConstant] | None = None
    """Properties that must keep the same value at every step."""

    reentry_mode: FunnelReentryMode | None = None
    """How users re-enter the funnel after they convert (server default)."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If there are fewer than two steps
                (``BH1_STEP_COUNT``), a step name is blank
                (``BH2_EMPTY_EVENT``), a step name contains control
                characters (``EV2_CONTROL_CHAR_EVENT``), an exclusion name
                is blank or contains control characters
                (``EV1_EMPTY_EVENT`` / ``EV2_CONTROL_CHAR_EVENT``, as for
                :class:`Exclusion`), or a property to hold constant is
                blank (``HC1_EMPTY_PROPERTY``, as for
                :class:`HoldingConstant`).
        """
        if len(self.steps) < 2:
            raise ParamValidationError(
                f"FunnelBehavior needs at least 2 steps (got {len(self.steps)})",
                code="BH1_STEP_COUNT",
            )
        for i, step in enumerate(self.steps):
            if isinstance(step, str):
                _validate_behavior_event(step, f"FunnelBehavior.steps[{i}]")
        for exclusion in self.exclusions or []:
            if isinstance(exclusion, str):
                Exclusion(exclusion)
        held = self.holding_constant
        held_values = [held] if isinstance(held, str | HoldingConstant) else held
        for value in held_values or []:
            if isinstance(value, str):
                HoldingConstant(value)


@dataclass(frozen=True)
class RetentionBehavior:
    """A born event and a return event: users who come back after they start.

    The fields use the parameter names and the defaults of
    :meth:`Workspace.query_retention`, so a retention behavior and a
    ``query_retention`` call over the same events count the same way. The
    web app starts a new retention behavior with daily buckets; pass
    ``retention_unit="day"`` to match it. A retention behavior always holds
    exactly two events.

    Attributes:
        born_event: The event that puts a user in a cohort. An event name
            or a :class:`RetentionEvent`.
        return_event: The event that counts as a return. An event name or a
            :class:`RetentionEvent`.
        retention_unit: The bucket unit. Default: ``"week"``.
        alignment: ``"birth"`` aligns each cohort to its born date;
            ``"interval_start"`` aligns all cohorts to the same start.
            Default: ``"birth"``.
        bucket_sizes: Custom bucket sizes (positive integers in ascending
            order). ``None`` means uniform buckets.
        unbounded_mode: How a return counts in later or earlier buckets.
            ``None`` uses the server default.

    Example:
        ```python
        from mixpanel_headless import RetentionBehavior

        weekly = RetentionBehavior("Signup", "Login", retention_unit="week")
        ```
    """

    born_event: str | RetentionEvent
    """The event that puts a user in a cohort."""

    return_event: str | RetentionEvent
    """The event that counts as a return."""

    retention_unit: TimeUnit = "week"
    """The bucket unit."""

    alignment: RetentionAlignment = "birth"
    """Cohort alignment mode."""

    bucket_sizes: list[int] | None = None
    """Custom bucket sizes, or ``None`` for uniform buckets."""

    unbounded_mode: RetentionUnboundedMode | None = None
    """How a return counts in other buckets (server default)."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If an event name is blank
                (``BH2_EMPTY_EVENT``) or contains control characters
                (``EV2_CONTROL_CHAR_EVENT``).
        """
        if isinstance(self.born_event, str):
            _validate_behavior_event(self.born_event, "RetentionBehavior.born_event")
        if isinstance(self.return_event, str):
            _validate_behavior_event(
                self.return_event, "RetentionBehavior.return_event"
            )


@dataclass(frozen=True)
class FunnelMetric:
    """A funnel behavior measured as one metric, such as its conversion rate.

    Use it in :meth:`Workspace.query` next to other metrics, or as an
    operand of a :class:`Formula`. The math and property rules are those of
    :meth:`Workspace.query_funnel` and ``math_property``: a funnel metric
    and a ``query_funnel`` call over the same funnel give the same number.
    A property math with no property is refused, because the query server
    refuses it too. For a property math, an empty or whitespace-only
    property name counts as no property.

    Attributes:
        behavior: The funnel to measure: a ``FunnelBehavior``, or a
            ``BehaviorRef`` of type ``"funnel"`` for a saved funnel.
        math: The funnel aggregation. Default:
            ``"conversion_rate_unique"``.
        property: The property to aggregate. Required for a property math
            (``average``, ``median``, ``min``, ``max``, the percentiles, and
            ``histogram``), and a blank name does not count; optional for
            ``total``; refused for the others.
        step_index: The zero-based step to measure. ``None`` measures the
            whole funnel.
        label: The series label. ``None`` lets the server name the series
            after the first and last steps.

    Example:
        ```python
        from mixpanel_headless import FunnelBehavior, FunnelMetric, Metric

        checkout = FunnelBehavior(["Checkout", "Purchase"])
        rate = FunnelMetric(checkout, label="Checkout conversion")
        spend = FunnelMetric(checkout, math="average", property="amount")

        # Conversion rate next to the number of users who checked out
        result = ws.query([Metric("Checkout", math="unique"), rate])
        ```
    """

    behavior: FunnelBehavior | BehaviorRef
    """The funnel to measure, inline or saved."""

    math: FunnelMathType = "conversion_rate_unique"
    """The funnel aggregation."""

    property: PropertySpec | None = None
    """The property to aggregate (name, ref, or inline)."""

    step_index: int | None = None
    """The zero-based step to measure, or ``None`` for the whole funnel."""

    label: str | None = None
    """The display name of the metric."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        The property rules are the rules of :meth:`Workspace.query_funnel`
        for ``math_property``, with the same codes. One rule is stricter:
        a blank property name on a property math counts as no property.

        Raises:
            ParamValidationError: If a saved behavior is not a funnel
                (``BH5_BEHAVIOR_REF_TYPE``), ``step_index`` is not an
                integer >= 0 (``MT4_INVALID_INDEX``), a property math has no
                property or a blank property name
                (``F10_MATH_MISSING_PROPERTY``), or a math that takes no
                property has one (``F11_MATH_REJECTS_PROPERTY``).
        """
        if isinstance(self.behavior, BehaviorRef):
            _check_behavior_ref_type(self.behavior, "funnel", "FunnelMetric.behavior")
        _check_index(self.step_index, "FunnelMetric.step_index")
        problem = _property_math_problem(self.math, self.property)
        if problem == "missing":
            raise ParamValidationError(
                f"FunnelMetric math={self.math!r} requires a property "
                f"(e.g., FunnelMetric(behavior, math={self.math!r}, "
                'property="amount"))',
                code="F10_MATH_MISSING_PROPERTY",
            )
        if problem == "rejected":
            raise ParamValidationError(
                f"FunnelMetric math={self.math!r} does not take a property; "
                "math types that take a property: "
                f"{_property_maths(get_args(FunnelMathType))}",
                code="F11_MATH_REJECTS_PROPERTY",
            )


@dataclass(frozen=True)
class RetentionMetric:
    """A retention behavior measured as one metric, such as its retention rate.

    Use it in :meth:`Workspace.query` next to other metrics, or as an
    operand of a :class:`Formula`.

    Attributes:
        behavior: The retention behavior to measure: a
            ``RetentionBehavior``, or a ``BehaviorRef`` of type
            ``"retention"`` for a saved retention behavior.
        math: The retention aggregation. Default: ``"retention_rate"``.
        bucket_index: The zero-based bucket that a line or bar chart
            trends: ``0`` is the first bucket (before one unit ends),
            ``N`` is unit ``N``. ``None`` uses the report default.
        retention_cumulative: Whether to count retention cumulatively.
            Default: ``False``.
        property: The property to aggregate. Required for ``average``, and
            a blank name does not count; optional for ``total``; refused
            for ``retention_rate`` and ``unique``.
        label: The series label. ``None`` lets the server name the series
            after the two events.

    Example:
        ```python
        from mixpanel_headless import RetentionBehavior, RetentionMetric

        returning = RetentionBehavior("Signup", "Login", retention_unit="day")
        day_7 = RetentionMetric(returning, bucket_index=7, label="Day 7 retention")
        result = ws.query(day_7, last=60)
        ```
    """

    behavior: RetentionBehavior | BehaviorRef
    """The retention behavior to measure, inline or saved."""

    math: RetentionMathType = "retention_rate"
    """The retention aggregation."""

    bucket_index: int | None = None
    """The zero-based bucket to trend, or ``None`` for the report default."""

    retention_cumulative: bool = False
    """Whether to count retention cumulatively."""

    property: PropertySpec | None = None
    """The property to aggregate (name, ref, or inline)."""

    label: str | None = None
    """The display name of the metric."""

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If a saved behavior is not a retention
                behavior (``BH5_BEHAVIOR_REF_TYPE``), ``bucket_index`` is not
                an integer >= 0 (``MT4_INVALID_INDEX``), or ``average`` has no
                property or a blank property name, or ``retention_rate`` or
                ``unique`` has one (``BH3_PROPERTY_MATH``).
        """
        if isinstance(self.behavior, BehaviorRef):
            _check_behavior_ref_type(
                self.behavior, "retention", "RetentionMetric.behavior"
            )
        _check_index(self.bucket_index, "RetentionMetric.bucket_index")
        problem = _property_math_problem(self.math, self.property)
        if problem == "missing":
            raise ParamValidationError(
                f"RetentionMetric math={self.math!r} requires a property "
                f"(e.g., RetentionMetric(behavior, math={self.math!r}, "
                'property="amount"))',
                code="BH3_PROPERTY_MATH",
            )
        if problem == "rejected":
            raise ParamValidationError(
                f"RetentionMetric math={self.math!r} does not take a property; "
                "math types that take a property: "
                f"{_property_maths(get_args(RetentionMathType))}",
                code="BH3_PROPERTY_MATH",
            )


FormulaOperand: TypeAlias = (
    Metric | CohortMetric | FunnelMetric | RetentionMetric | MetricRef
)
"""One operand of a :class:`Formula` that holds its own operands.

An inline metric of any kind except a formula, or a saved behavior metric
by reference (:class:`MetricRef` with no overrides): a formula or a
warehouse metric cannot be an operand of a formula.
"""


# =============================================================================
# Flow Query Types (Phase 034)
# =============================================================================


@dataclass(frozen=True)
class FlowStep:
    """An anchor event in a flow query with per-step configuration.

    Each flow step identifies a specific event and optional constraints
    (forward/reverse step counts, filters) that define a node in the
    flow analysis.

    Attributes:
        event: The event name to anchor this step on.
        forward: Maximum number of forward steps to trace from this event.
            ``None`` means use the query-level default.
        reverse: Maximum number of reverse steps to trace from this event.
            ``None`` means use the query-level default.
        label: Optional display label for this step. If ``None``, the event
            name is used as the label.
        filters: Optional list of ``Filter`` conditions to narrow the events
            matching this step. ``None`` means no per-step filtering.
        filters_combinator: How to combine multiple filters — ``"all"``
            requires every filter to match (AND), ``"any"`` requires at
            least one (OR). Defaults to ``"all"``.
        session_event: Optional session anchor type — ``"start"`` or
            ``"end"``. When set, the ``event`` field must match the
            corresponding session event name (``"$session_start"`` or
            ``"$session_end"``). ``None`` means this is a regular event
            step. Default: ``None``.

    Example:
        ```python
        step = FlowStep(
            "Purchase",
            forward=5,
            reverse=3,
            label="Buy",
            filters=[Filter.equals("country", "US")],
            filters_combinator="all",
        )

        # Session anchor step
        session_step = FlowStep(
            "$session_start",
            session_event="start",
        )
        ```
    """

    event: str
    forward: int | None = None
    reverse: int | None = None
    label: str | None = None
    filters: list[Filter] | None = None
    filters_combinator: FiltersCombinator = "all"
    session_event: FlowSessionEvent | None = None

    def __post_init__(self) -> None:
        """Validate construction arguments.

        Raises:
            ParamValidationError: If event is empty or contains control
                characters (``EV1_EMPTY_EVENT`` / ``EV2_CONTROL_CHAR_EVENT``),
                forward/reverse is outside 0-5 range (``FL3_FORWARD_RANGE`` /
                ``FL4_REVERSE_RANGE``), or session_event conflicts with event
                name (``FS1_SESSION_EVENT_MISMATCH``).
        """
        _validate_event_name(self.event, "FlowStep")
        if self.forward is not None and not 0 <= self.forward <= 5:
            raise ParamValidationError(
                f"FlowStep.forward must be in range 0-5, got {self.forward}",
                code="FL3_FORWARD_RANGE",
            )
        if self.reverse is not None and not 0 <= self.reverse <= 5:
            raise ParamValidationError(
                f"FlowStep.reverse must be in range 0-5, got {self.reverse}",
                code="FL4_REVERSE_RANGE",
            )
        # FS1: Validate session_event / event consistency
        if self.session_event is not None:
            expected_event = (
                "$session_start" if self.session_event == "start" else "$session_end"
            )
            if self.event != expected_event:
                raise ParamValidationError(
                    f"FlowStep.session_event={self.session_event!r} requires "
                    f"event={expected_event!r}, got {self.event!r}",
                    code="FS1_SESSION_EVENT_MISMATCH",
                )


@dataclass(frozen=True)
class FlowTreeNode:
    """A node in a recursive flow prefix tree.

    Represents a single event in a flow path tree returned by the Mixpanel
    Flows API when using ``mode="tree"``. Each node tracks aggregate counts
    (total, drop-off, converted) and optionally timing percentiles. Children
    represent subsequent events in the flow.

    The tree preserves full path context — unlike the sankey graph which
    merges nodes at the same step position, each tree node is unique to
    its specific path from root.

    Attributes:
        event: The event name at this position in the flow.
        type: Node type — ``"ANCHOR"``, ``"NORMAL"``, ``"DROPOFF"``,
            ``"PRUNED"``, ``"FORWARD"``, or ``"REVERSE"``.
        step_number: Zero-based step index in the flow.
        total_count: Total number of users reaching this node.
        drop_off_count: Number of users who dropped off at this node.
        converted_count: Number of users who continued past this node.
        anchor_type: Anchor classification — ``"NORMAL"``,
            ``"RELATIVE_REVERSE"``, or ``"RELATIVE_FORWARD"``.
        is_computed: Whether this is a computed/custom event.
        children: Child nodes representing subsequent events. Defaults
            to an empty tuple.
        time_percentiles_from_start: Timing percentile data from flow
            start to this node. Empty dict if timing data is not enabled.
        time_percentiles_from_prev: Timing percentile data from the
            previous node to this node. Empty dict if timing data is
            not enabled.

    Example:
        ```python
        root = FlowTreeNode(
            event="Login", type="ANCHOR", step_number=0,
            total_count=1000, drop_off_count=50, converted_count=950,
            children=(
                FlowTreeNode(
                    event="Search", type="NORMAL", step_number=1,
                    total_count=600,
                ),
            ),
        )
        root.depth          # 1
        root.conversion_rate  # 0.95
        root.all_paths()    # [[root, search_node]]
        ```
    """

    event: str
    type: FlowNodeType
    step_number: int
    total_count: int
    drop_off_count: int = 0
    converted_count: int = 0
    anchor_type: FlowAnchorType = "NORMAL"
    is_computed: bool = False
    children: tuple[FlowTreeNode, ...] = ()
    time_percentiles_from_start: dict[str, Any] = field(default_factory=dict)
    time_percentiles_from_prev: dict[str, Any] = field(default_factory=dict)

    @property
    def depth(self) -> int:
        """Maximum depth of the subtree rooted at this node.

        A leaf node has depth 0. A node with one level of children
        has depth 1, and so on.

        Returns:
            Non-negative integer representing the longest path from
            this node to any leaf descendant.

        Example:
            ```python
            leaf = FlowTreeNode(
                event="Purchase", type="ANCHOR",
                step_number=0, total_count=100,
            )
            leaf.depth  # 0
            ```
        """
        if not self.children:
            return 0
        return 1 + max(c.depth for c in self.children)

    @property
    def node_count(self) -> int:
        """Total number of nodes in the subtree including this node.

        Returns:
            Positive integer (always >= 1).

        Example:
            ```python
            node.node_count  # 7
            ```
        """
        return 1 + sum(c.node_count for c in self.children)

    @property
    def leaf_count(self) -> int:
        """Number of leaf nodes (nodes with no children) in the subtree.

        Returns:
            Positive integer (always >= 1).

        Example:
            ```python
            node.leaf_count  # 4
            ```
        """
        if not self.children:
            return 1
        return sum(c.leaf_count for c in self.children)

    @property
    def conversion_rate(self) -> float:
        """Fraction of users who converted at this node.

        Computed as ``converted_count / total_count``. Returns ``0.0``
        when ``total_count`` is zero to avoid division errors.

        Returns:
            Float in ``[0.0, 1.0]``.

        Example:
            ```python
            node.conversion_rate  # 0.95
            ```
        """
        if self.total_count == 0:
            return 0.0
        return self.converted_count / self.total_count

    @property
    def drop_off_rate(self) -> float:
        """Fraction of users who dropped off at this node.

        Computed as ``drop_off_count / total_count``. Returns ``0.0``
        when ``total_count`` is zero to avoid division errors.

        Returns:
            Float in ``[0.0, 1.0]``.

        Example:
            ```python
            node.drop_off_rate  # 0.05
            ```
        """
        if self.total_count == 0:
            return 0.0
        return self.drop_off_count / self.total_count

    def all_paths(self) -> list[list[FlowTreeNode]]:
        """Return all root-to-leaf paths through this subtree.

        Each path is a list of ``FlowTreeNode`` objects from this node
        down to a leaf, preserving the full node chain so callers can
        inspect counts, rates, and timing along each path.

        Returns:
            List of paths, where each path is a list of nodes. The
            number of paths equals ``leaf_count``.

        Example:
            ```python
            for path in root.all_paths():
                events = [n.event for n in path]
                print(" -> ".join(events))
            # Login -> Search -> Purchase
            # Login -> Search -> DROPOFF
            # Login -> Browse -> Purchase
            # Login -> DROPOFF
            ```
        """
        if not self.children:
            return [[self]]
        paths: list[list[FlowTreeNode]] = []
        for child in self.children:
            for child_path in child.all_paths():
                paths.append([self, *child_path])
        return paths

    def find(self, event: str) -> list[FlowTreeNode]:
        """Find all nodes matching an event name via depth-first search.

        Args:
            event: The event name to search for.

        Returns:
            List of matching ``FlowTreeNode`` objects. Empty list if
            no nodes match.

        Example:
            ```python
            purchases = root.find("Purchase")
            # [FlowTreeNode(event="Purchase", ...), ...]
            ```
        """
        results: list[FlowTreeNode] = []
        if self.event == event:
            results.append(self)
        for child in self.children:
            results.extend(child.find(event))
        return results

    def flatten(self) -> list[FlowTreeNode]:
        """Return all nodes in pre-order (depth-first) traversal.

        The root node appears first, followed by its children's subtrees
        in order.

        Returns:
            List of all nodes in the subtree. Length equals
            ``node_count``.

        Example:
            ```python
            for node in root.flatten():
                print(f"{node.event}: {node.total_count}")
            ```
        """
        result: list[FlowTreeNode] = [self]
        for child in self.children:
            result.extend(child.flatten())
        return result

    def to_dict(self) -> dict[str, Any]:
        """Serialize the tree node recursively to a dictionary.

        Returns:
            Dictionary with all node attributes and recursively
            serialized children. Suitable for JSON serialization.

        Example:
            ```python
            d = node.to_dict()
            d["event"]     # "Login"
            d["children"]  # [{"event": "Search", ...}, ...]
            ```
        """
        return {
            "event": self.event,
            "type": self.type,
            "step_number": self.step_number,
            "total_count": self.total_count,
            "drop_off_count": self.drop_off_count,
            "converted_count": self.converted_count,
            "anchor_type": self.anchor_type,
            "is_computed": self.is_computed,
            "children": [c.to_dict() for c in self.children],
            "time_percentiles_from_start": self.time_percentiles_from_start,
            "time_percentiles_from_prev": self.time_percentiles_from_prev,
        }

    def render(
        self,
        _prefix: str = "",
        _is_last: bool = True,
        _is_root: bool = True,
    ) -> str:
        """Render the tree as an ASCII string for debugging.

        Uses box-drawing characters (``\u251c\u2500\u2500``, ``\u2514\u2500\u2500``, ``\u2502``) to display
        the tree hierarchy with event names and counts.

        Args:
            _prefix: Internal prefix for recursive indentation.
                Do not pass this argument directly.
            _is_last: Internal flag for connector selection.
                Do not pass this argument directly.
            _is_root: Internal flag distinguishing the root call
                from recursive children. Do not pass directly.

        Returns:
            Multi-line string representation of the tree.

        Example:
            ```python
            print(root.render())
            # Login (1000)
            # \u251c\u2500\u2500 Search (600)
            # \u2502   \u251c\u2500\u2500 Purchase (400)
            # \u2502   \u2514\u2500\u2500 DROPOFF (100)
            # \u251c\u2500\u2500 Browse (300)
            # \u2502   \u2514\u2500\u2500 Purchase (200)
            # \u2514\u2500\u2500 DROPOFF (50)
            ```
        """
        if _is_root:
            line = f"{self.event} ({self.total_count})\n"
            child_prefix = ""
        else:
            connector = "\u2514\u2500\u2500 " if _is_last else "\u251c\u2500\u2500 "
            line = f"{_prefix}{connector}{self.event} ({self.total_count})\n"
            child_prefix = _prefix + ("    " if _is_last else "\u2502   ")

        for i, child in enumerate(self.children):
            is_last_child = i == len(self.children) - 1
            line += child.render(
                _prefix=child_prefix, _is_last=is_last_child, _is_root=False
            )

        return line

    def to_anytree(self) -> Any:
        """Convert to an ``anytree.AnyNode`` tree with parent references.

        Creates a parallel anytree representation of this subtree. Each
        anytree node carries the same attributes (event, type, counts,
        etc.) and gains parent references, path resolution, and rendering
        capabilities from the anytree library.

        Returns:
            An ``anytree.AnyNode`` root with the full subtree attached.
            Use ``node.parent``, ``node.path``, ``node.children``,
            and ``anytree.RenderTree`` for navigation and display.

        Example:
            ```python
            from anytree import RenderTree, findall

            at = root.to_anytree()
            print(RenderTree(at))

            # Parent references
            purchase = findall(at, filter_=lambda n: n.event == "Purchase")[0]
            purchase.parent.event  # "Search"
            [n.event for n in purchase.path]  # ["Login", "Search", "Purchase"]
            ```
        """
        return self._build_anytree_node(parent=None)

    def _build_anytree_node(self, parent: Any) -> Any:
        """Recursively build an anytree node tree.

        Args:
            parent: The parent ``AnyNode``, or ``None`` for the root.

        Returns:
            An ``anytree.AnyNode`` with children attached.
        """
        from anytree import AnyNode

        node = AnyNode(
            parent=parent,
            event=self.event,
            type=self.type,
            step_number=self.step_number,
            total_count=self.total_count,
            drop_off_count=self.drop_off_count,
            converted_count=self.converted_count,
            anchor_type=self.anchor_type,
            is_computed=self.is_computed,
        )
        for child in self.children:
            child._build_anytree_node(parent=node)
        return node


@dataclass(frozen=True)
class FlowQueryResult(ResultWithDataFrame):
    """Result of an ad-hoc flow query.

    Holds the raw flow analysis data returned by the Mixpanel API,
    including step nodes, flow edges, breakdowns, and overall conversion.

    Attributes:
        computed_at: ISO-8601 timestamp when the query was computed.
        steps: List of step-node dicts from the API response.
        flows: List of flow-edge dicts describing transitions between steps.
        breakdowns: List of breakdown dicts when a breakdown property is used.
        overall_conversion_rate: Overall conversion rate across the flow
            (0.0 to 1.0).
        params: The query parameters that produced this result.
        meta: API metadata (sampling factor, request timing, etc.).
        mode: The flow visualization mode — ``"sankey"`` for Sankey diagrams,
            ``"paths"`` for top-paths analysis, or ``"tree"`` for prefix
            tree analysis.

    Example:
        ```python
        result = FlowQueryResult(
            computed_at="2025-01-15T10:00:00",
            steps=[{"event": "Login", "count": 100}],
            flows=[{"path": ["Login", "Purchase"], "count": 30}],
            overall_conversion_rate=0.3,
        )
        result.to_dict()
        # {"computed_at": "2025-01-15T10:00:00", ...}
        ```
    """

    computed_at: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    """Step-node dicts. Each conforms to :class:`FlowStepNode`."""
    flows: list[dict[str, Any]] = field(default_factory=list)
    """Flow-edge dicts. Each conforms to :class:`FlowEdge`."""
    breakdowns: list[dict[str, Any]] = field(default_factory=list)
    overall_conversion_rate: float = 0.0
    params: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    """Response metadata. Conforms to :class:`QueryMeta`."""
    mode: Literal["sankey", "paths", "tree"] = "sankey"
    trees: list[FlowTreeNode] = field(default_factory=list)
    _nodes_df_cache: pd.DataFrame | None = field(default=None, repr=False, kw_only=True)
    _edges_df_cache: pd.DataFrame | None = field(default=None, repr=False, kw_only=True)
    _graph_cache: nx.DiGraph[str] | None = field(default=None, repr=False, kw_only=True)
    """Internal cache for networkx graph (optional dependency)."""
    _trees_df_cache: pd.DataFrame | None = field(default=None, repr=False, kw_only=True)
    _anytree_cache: list[object] | None = field(default=None, repr=False, kw_only=True)
    """Internal cache for anytree nodes (optional dependency)."""

    @property
    def nodes_df(self) -> pd.DataFrame:
        """Extract a flat DataFrame of nodes from sankey step data.

        Each row represents a single node in the flow graph, with columns
        for step index, event name, node type, count, anchor type,
        custom event flag, and conversion rate change.

        The ``totalCount`` field in the API response is a string and is
        parsed to ``int`` here.

        Returns:
            DataFrame with columns: ``step``, ``event``, ``type``,
            ``count``, ``anchor_type``, ``is_custom_event``,
            ``conversion_rate_change``. Returns an empty DataFrame with
            the correct columns when ``steps`` is empty.

        Example:
            ```python
            result = workspace.query_flow(steps=[FlowStep("Login")])
            result.nodes_df
            #    step   event   type  count anchor_type  ...
            # 0     0   Login  ANCHOR   100      NORMAL  ...
            ```
        """
        if self._nodes_df_cache is not None:
            return self._nodes_df_cache
        rows: list[dict[str, Any]] = []
        for step_idx, step in enumerate(self.steps):
            for node in step.get("nodes", []):
                rows.append(
                    {
                        "step": step_idx,
                        "event": node.get("event", ""),
                        "type": node.get("type", ""),
                        "count": _safe_int(node.get("totalCount", "0")),
                        "anchor_type": node.get("anchorType", ""),
                        "is_custom_event": node.get("isCustomEvent", False),
                        "conversion_rate_change": node.get("conversionRateChange", 0.0),
                    }
                )
        cols = [
            "step",
            "event",
            "type",
            "count",
            "anchor_type",
            "is_custom_event",
            "conversion_rate_change",
        ]
        result_df = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_nodes_df_cache", result_df)
        return result_df

    @property
    def edges_df(self) -> pd.DataFrame:
        """Extract a flat DataFrame of edges from sankey step data.

        Each row represents a directed edge between two nodes in the flow
        graph, with columns for source step/event, target step/event,
        edge count, and target node type.

        The ``totalCount`` field in the API response is a string and is
        parsed to ``int`` here.

        Returns:
            DataFrame with columns: ``source_step``, ``source_event``,
            ``target_step``, ``target_event``, ``count``, ``target_type``.
            Returns an empty DataFrame with the correct columns when
            ``steps`` is empty.

        Example:
            ```python
            result = workspace.query_flow(steps=[FlowStep("Login")])
            result.edges_df
            #    source_step source_event  target_step target_event  count target_type
            # 0            0        Login            1       Search     80      NORMAL
            ```
        """
        if self._edges_df_cache is not None:
            return self._edges_df_cache
        rows: list[dict[str, Any]] = []
        for step_idx, step in enumerate(self.steps):
            for node in step.get("nodes", []):
                for edge in node.get("edges", []):
                    rows.append(
                        {
                            "source_step": step_idx,
                            "source_event": node.get("event", ""),
                            "target_step": _safe_int(
                                edge.get("step", step_idx + 1), default=step_idx + 1
                            ),
                            "target_event": edge.get("event", ""),
                            "count": _safe_int(edge.get("totalCount", "0")),
                            "target_type": edge.get("type", ""),
                        }
                    )
        cols = [
            "source_step",
            "source_event",
            "target_step",
            "target_event",
            "count",
            "target_type",
        ]
        result_df = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_edges_df_cache", result_df)
        return result_df

    @property
    def graph(self) -> nx.DiGraph:
        """Build a networkx directed graph from sankey step data.

        Nodes are keyed as ``"{event}@{step}"`` to distinguish the same
        event appearing at different steps (e.g. ``"Login@0"`` vs
        ``"Login@2"``). Each node carries ``step``, ``event``, ``type``,
        ``count``, and ``anchor_type`` attributes. Each edge carries
        ``count`` and ``type`` attributes.

        The graph is lazily constructed on first access and cached for
        subsequent calls.

        Returns:
            A ``networkx.DiGraph`` representing the flow. Returns an
            empty graph when ``steps`` is empty.

        Example:
            ```python
            result = workspace.query_flow(steps=[FlowStep("Login")])
            G = result.graph
            G.nodes["Login@0"]["count"]
            # 100
            ```
        """
        import networkx as nx  # lazy — only paid when graph is accessed

        if self._graph_cache is not None:
            return self._graph_cache
        graph: nx.DiGraph = nx.DiGraph()
        for step_idx, step in enumerate(self.steps):
            for node in step.get("nodes", []):
                node_id = f"{node.get('event', '')}@{step_idx}"
                graph.add_node(
                    node_id,
                    step=step_idx,
                    event=node.get("event", ""),
                    type=node.get("type", ""),
                    count=_safe_int(node.get("totalCount", "0")),
                    anchor_type=node.get("anchorType", ""),
                )
                for edge in node.get("edges", []):
                    target_step = _safe_int(
                        edge.get("step", step_idx + 1), default=step_idx + 1
                    )
                    target_id = f"{edge.get('event', '')}@{target_step}"
                    graph.add_edge(
                        node_id,
                        target_id,
                        count=_safe_int(edge.get("totalCount", "0")),
                        type=edge.get("type", ""),
                    )
        object.__setattr__(self, "_graph_cache", graph)
        return graph

    @property
    def df(self) -> pd.DataFrame:
        """Mode-aware DataFrame from flow data.

        For ``sankey`` mode, returns the same DataFrame as ``nodes_df``
        (one row per node with step, event, type, count, etc.).

        For ``paths`` mode, returns a tabular DataFrame with one row per
        step in each flow path, including ``path_index``, ``step``,
        ``event``, ``type``, and ``count`` columns.

        Returns:
            DataFrame built from nodes (sankey) or flow paths (paths).
            Returns an empty DataFrame if no data is available.

        Example:
            ```python
            result = workspace.query_flow(
                steps=[FlowStep("Login")], mode="sankey"
            )
            result.df.columns
            # Index(['step', 'event', 'type', 'count', ...])
            ```
        """
        if self.mode == "sankey":
            return self.nodes_df
        if self.mode == "tree":
            return self._build_tree_df()
        # paths mode
        if self._df_cache is not None:
            return self._df_cache
        rows: list[dict[str, Any]] = []
        for path_idx, flow in enumerate(self.flows):
            for step_idx, fs in enumerate(flow.get("flowSteps", [])):
                rows.append(
                    {
                        "path_index": path_idx,
                        "step": step_idx,
                        "event": fs.get("event", ""),
                        "type": fs.get("type", ""),
                        "count": _safe_int(fs.get("totalCount", "0")),
                    }
                )
        cols = ["path_index", "step", "event", "type", "count"]
        result_df = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def _build_tree_df(self) -> pd.DataFrame:
        """Flatten tree data into a DataFrame for tree mode.

        Each row represents a single node in the tree, with a ``path``
        column showing the full event chain from root to that node
        (e.g., ``"Login > Search > Purchase"``).

        Returns:
            DataFrame with columns: ``tree_index``, ``depth``, ``path``,
            ``event``, ``type``, ``step_number``, ``total_count``,
            ``drop_off_count``, ``converted_count``. Returns an empty
            DataFrame with correct columns when ``trees`` is empty.
        """
        if self._trees_df_cache is not None:
            return self._trees_df_cache
        cols = [
            "tree_index",
            "depth",
            "path",
            "event",
            "type",
            "step_number",
            "total_count",
            "drop_off_count",
            "converted_count",
        ]
        rows: list[dict[str, Any]] = []
        for tree_idx, tree in enumerate(self.trees):
            self._flatten_tree_node(tree, tree_idx, [], rows)
        result_df = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_trees_df_cache", result_df)
        return result_df

    @staticmethod
    def _flatten_tree_node(
        node: FlowTreeNode,
        tree_index: int,
        ancestors: list[str],
        rows: list[dict[str, Any]],
    ) -> None:
        """Recursively flatten a FlowTreeNode into DataFrame rows.

        Args:
            node: The current tree node to flatten.
            tree_index: Index of the tree this node belongs to.
            ancestors: List of ancestor event names for path building.
            rows: Accumulator list for row dicts (mutated in place).
        """
        path_parts = [*ancestors, node.event]
        rows.append(
            {
                "tree_index": tree_index,
                "depth": len(ancestors),
                "path": " > ".join(path_parts),
                "event": node.event,
                "type": node.type,
                "step_number": node.step_number,
                "total_count": node.total_count,
                "drop_off_count": node.drop_off_count,
                "converted_count": node.converted_count,
            }
        )
        for child in node.children:
            FlowQueryResult._flatten_tree_node(child, tree_index, path_parts, rows)

    def top_transitions(self, n: int = 10) -> list[tuple[str, str, int]]:
        """Return the N highest-traffic transitions between events.

        Uses the edges DataFrame to find the most common transitions,
        sorted by count descending.

        Args:
            n: Maximum number of transitions to return. Default: 10.

        Returns:
            List of (source_node, target_node, count) tuples sorted
            by count descending, where each node is formatted as
            ``"{event}@{step}"`` (e.g. ``"Login@0"``). Returns empty
            list if no edges exist.

        Example:
            ```python
            result = ws.query_flow("Login", forward=3)
            for src, tgt, count in result.top_transitions(n=5):
                print(f"{src} -> {tgt}: {count}")
            # Login@0 -> Search@1: 150
            ```
        """
        edf = self.edges_df
        if edf.empty:
            return []
        sorted_df = edf.sort_values("count", ascending=False).head(n)
        return [
            (f"{se}@{ss}", f"{te}@{ts}", int(c))
            for se, ss, te, ts, c in zip(
                sorted_df["source_event"],
                sorted_df["source_step"],
                sorted_df["target_event"],
                sorted_df["target_step"],
                sorted_df["count"],
                strict=True,
            )
        ]

    def drop_off_summary(self) -> dict[str, Any]:
        """Per-step drop-off counts and rates.

        Analyzes each step to identify drop-off nodes (type == "DROPOFF")
        and calculates the drop-off rate relative to total traffic at
        that step.

        Returns:
            Dict mapping step keys (e.g., "step_0") to dicts with:
            - total: Total count at that step
            - dropoff: Count of users who dropped off
            - rate: Drop-off rate (0.0 to 1.0)
            Returns empty dict if no steps exist.

        Example:
            ```python
            result = ws.query_flow("Login", forward=3)
            for step, info in result.drop_off_summary().items():
                print(f"{step}: {info['rate']:.0%} drop-off")
            ```
        """
        if not self.steps:
            return {}
        summary: dict[str, Any] = {}
        for step_idx, step in enumerate(self.steps):
            total = 0
            dropoff = 0
            for node in step.get("nodes", []):
                count = _safe_int(node.get("totalCount", "0"))
                node_type = node.get("type", "")
                total += count
                # Count dropoff edges only from non-DROPOFF nodes.
                # DROPOFF nodes represent prior-step dropoffs carried
                # forward; their self-edges would double-count.
                if node_type != "DROPOFF":
                    for edge in node.get("edges", []):
                        if edge.get("type") == "DROPOFF":
                            dropoff += _safe_int(edge.get("totalCount", "0"))
            rate = dropoff / total if total > 0 else 0.0
            summary[f"step_{step_idx}"] = {
                "total": total,
                "dropoff": dropoff,
                "rate": rate,
            }
        return summary

    def to_dict(self) -> dict[str, Any]:
        """Serialize the flow query result for JSON output.

        Returns:
            Dictionary with all FlowQueryResult fields suitable for
            JSON serialization.
        """
        return {
            "computed_at": self.computed_at,
            "steps": self.steps,
            "flows": self.flows,
            "breakdowns": self.breakdowns,
            "overall_conversion_rate": self.overall_conversion_rate,
            "params": self.params,
            "meta": self.meta,
            "mode": self.mode,
            "trees": [t.to_dict() for t in self.trees],
        }

    @property
    def anytree(self) -> list[Any]:
        """Lazily-cached list of ``anytree.AnyNode`` roots from tree data.

        Each ``FlowTreeNode`` in ``trees`` is converted to an anytree
        node tree via ``to_anytree()``, enabling parent references,
        path resolution, and ``RenderTree`` display.

        Returns:
            List of ``anytree.AnyNode`` root nodes. Empty list when
            ``trees`` is empty.

        Example:
            ```python
            result = ws.query_flow("Login", mode="tree")
            for root in result.anytree:
                from anytree import RenderTree
                print(RenderTree(root))
            ```
        """
        if self._anytree_cache is not None:
            return self._anytree_cache
        roots = [t.to_anytree() for t in self.trees]
        object.__setattr__(self, "_anytree_cache", roots)
        return roots


# =============================================================================
# Schema Graph (full lexicon + event<->property relationships)
# =============================================================================


@dataclass(frozen=True)
class SchemaGraphResult(ResultWithDataFrame):
    """Full Lexicon schema plus the event<->property relationship graph.

    Adapts the power-tools ``getSchema`` view to headless: it gathers event
    definitions, event properties, and user properties from the Lexicon, and
    records which properties appear on which events (and the inverse) from the
    query API's per-event properties gather
    (``data_definitions/events?fetch_per_event_properties=true``, inverted
    client-side onto each property), so for any event you can list the
    properties that travel with it.

    Group properties are out of scope for now (headless has no data-groups
    listing to enumerate them); only event and user properties are gathered.

    Attributes:
        computed_at: ISO-8601 timestamp when the schema was gathered.
        events: Event definition dicts (Lexicon shape, camelCase keys).
        properties: Event property dicts; each carries an ``events`` list of
            ``{"name": ...}`` entries describing the events it appears on, and a
            top-level ``densityLocal`` when ``include_density`` was requested.
        user_properties: User property dicts.
        event_to_properties: Map of event name to the property names on it
            (derived from ``properties`` in __post_init__).
        property_to_events: Map of property name to the events it appears on
            (derived from ``properties`` in __post_init__).
        include_density: Whether per-property density was requested.
        meta: Derived gather metadata — entity counts plus per-row drop counts
            (``events_without_name``, ``properties_without_name``,
            ``property_event_entries_dropped``, ``relationship_edges``).
        params: The parameters that produced this result.

    Example:
        ```python
        schema = ws.schema_graph()
        schema.properties_for_event("Purchase")
        # ["amount", "currency", "item_id", ...]
        schema.relationships_df.head()
        g = schema.to_graph()  # networkx.DiGraph, events -> properties
        ```
    """

    computed_at: str
    events: list[dict[str, Any]] = field(default_factory=list)
    properties: list[dict[str, Any]] = field(default_factory=list)
    user_properties: list[dict[str, Any]] = field(default_factory=list)
    # event_to_properties / property_to_events / meta are DERIVED from ``properties``
    # (+ ``events``) in __post_init__, so they are init=False and cannot be passed in —
    # ``properties`` is the single source of truth. ``params`` stays an init field
    # because it records the fetch flags (e.g. include_user_properties), which are not
    # reconstructible from the result.
    event_to_properties: dict[str, list[str]] = field(init=False, default_factory=dict)
    property_to_events: dict[str, list[str]] = field(init=False, default_factory=dict)
    include_density: bool = False
    meta: dict[str, Any] = field(init=False, default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    _events_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _properties_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _relationships_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _graph_cache: nx.DiGraph[str] | None = field(default=None, repr=False, kw_only=True)
    """Internal cache for the networkx graph (optional dependency)."""

    def __post_init__(self) -> None:
        """Derive the adjacency maps and ``meta`` from ``properties``.

        ``properties`` (each entry carrying an inner ``events`` list) is the single
        source of truth: ``event_to_properties`` / ``property_to_events`` are built
        here — events seeded from ``events`` so an event with no properties still
        appears — rather than being passed in, so the maps can never disagree with
        ``properties``. The same pass records ``meta`` counts, including the rows
        dropped for a missing/empty ``name`` or a malformed ``events`` entry; a
        nonzero drop count signals the Lexicon response shape may have changed.
        """
        event_to_properties: dict[str, list[str]] = {
            str(e["name"]): [] for e in self.events if e.get("name")
        }
        events_without_name = sum(1 for e in self.events if not e.get("name"))
        property_to_events: dict[str, list[str]] = {}
        properties_without_name = 0
        property_event_entries_dropped = 0
        relationship_edges = 0
        for prop in self.properties:
            prop_name = prop.get("name")
            if not prop_name:
                properties_without_name += 1
                continue
            raw_entries = prop.get("events") or []
            attached = [
                str(entry["name"])
                for entry in raw_entries
                if isinstance(entry, dict) and entry.get("name")
            ]
            property_event_entries_dropped += len(raw_entries) - len(attached)
            property_to_events[str(prop_name)] = attached
            relationship_edges += len(attached)
            for event_name in attached:
                event_to_properties.setdefault(event_name, []).append(str(prop_name))

        object.__setattr__(self, "event_to_properties", event_to_properties)
        object.__setattr__(self, "property_to_events", property_to_events)
        object.__setattr__(
            self,
            "meta",
            {
                "event_count": len(self.events),
                "event_property_count": len(self.properties),
                "user_property_count": len(self.user_properties),
                "events_without_name": events_without_name,
                "properties_without_name": properties_without_name,
                "property_event_entries_dropped": property_event_entries_dropped,
                "relationship_edges": relationship_edges,
            },
        )

    @property
    def events_df(self) -> pd.DataFrame:
        """Flat DataFrame of event definitions.

        Returns:
            DataFrame with columns ``name``, ``display_name``, ``description``,
            ``hidden``, ``dropped``, ``verified``, ``count``. Empty (with those
            columns) when there are no events.
        """
        cols = [
            "name",
            "display_name",
            "description",
            "hidden",
            "dropped",
            "verified",
            "count",
        ]
        if self._events_df_cache is not None:
            return self._events_df_cache
        rows = [
            {
                "name": e.get("name"),
                "display_name": e.get("displayName"),
                "description": e.get("description"),
                "hidden": e.get("hidden"),
                "dropped": e.get("dropped"),
                "verified": e.get("verified"),
                "count": e.get("count"),
            }
            for e in self.events
        ]
        result_df = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_events_df_cache", result_df)
        return result_df

    @property
    def properties_df(self) -> pd.DataFrame:
        """Flat DataFrame of event and user properties.

        Each row carries a ``resource_type`` discriminator (``event`` or
        ``user``).

        Returns:
            DataFrame with columns ``name``, ``resource_type``,
            ``display_name``, ``description``, ``example_value``, ``type``,
            ``hidden``, ``count``. Empty (with those columns) when there are
            no properties.
        """
        cols = [
            "name",
            "resource_type",
            "display_name",
            "description",
            "example_value",
            "type",
            "hidden",
            "count",
        ]
        if self._properties_df_cache is not None:
            return self._properties_df_cache
        rows: list[dict[str, Any]] = []
        for prop in self.properties:
            rows.append(self._property_row(prop, "event"))
        for prop in self.user_properties:
            rows.append(self._property_row(prop, "user"))
        result_df = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_properties_df_cache", result_df)
        return result_df

    @staticmethod
    def _property_row(prop: dict[str, Any], default_resource: str) -> dict[str, Any]:
        """Project a raw property dict into a flat row.

        Args:
            prop: Raw property definition dict (camelCase keys).
            default_resource: Resource type to use when the row omits one.

        Returns:
            A flat dict keyed by the ``properties_df`` columns.
        """
        resource = prop.get("resourceType")
        resource_type = str(resource).lower() if resource else default_resource
        return {
            "name": prop.get("name"),
            "resource_type": resource_type,
            "display_name": prop.get("displayName"),
            "description": prop.get("description"),
            "example_value": prop.get("exampleValue"),
            "type": prop.get("type"),
            "hidden": prop.get("hidden"),
            "count": prop.get("count"),
        }

    @property
    def relationships_df(self) -> pd.DataFrame:
        """Edge-list DataFrame of event<->property relationships.

        One row per (event, property) pair. ``density_local`` is the property's
        top-level ``densityLocal`` (returned at the property level by the bulk
        call) repeated on each of its edges; it is ``None`` unless
        ``include_density`` was requested.

        Returns:
            DataFrame with columns ``event``, ``property``, ``density_local``.
            Empty (with those columns) when no relationships exist.
        """
        cols = ["event", "property", "density_local"]
        if self._relationships_df_cache is not None:
            return self._relationships_df_cache
        rows: list[dict[str, Any]] = []
        for prop in self.properties:
            name = prop.get("name")
            if not name:
                continue
            density = prop.get("densityLocal")
            for entry in prop.get("events") or []:
                event_name = entry.get("name") if isinstance(entry, dict) else None
                if not event_name:
                    continue
                # str()-cast names so the edge list, the adjacency maps, and the
                # graph all key relationships the same way.
                rows.append(
                    {
                        "event": str(event_name),
                        "property": str(name),
                        "density_local": density,
                    }
                )
        result_df = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_relationships_df_cache", result_df)
        return result_df

    @property
    def df(self) -> pd.DataFrame:
        """Headline DataFrame — the event<->property relationship edge list.

        Returns:
            The :attr:`relationships_df` edge list.
        """
        return self.relationships_df

    def properties_for_event(self, event: str) -> list[str]:
        """Return the property names that appear on an event.

        Args:
            event: Event name.

        Returns:
            Property names on the event (empty when unknown or none).
        """
        return list(self.event_to_properties.get(event, []))

    def events_for_property(self, prop: str) -> list[str]:
        """Return the events a property appears on.

        Args:
            prop: Property name.

        Returns:
            Event names carrying the property (empty when unknown or none).
        """
        return list(self.property_to_events.get(prop, []))

    def orphan_properties(self) -> list[str]:
        """Return event properties that appear on no events.

        Returns:
            Property names with no event relationships. Properties without a
            name are skipped (matching ``relationships_df`` / ``to_graph``).
        """
        return [
            str(name)
            for p in self.properties
            if (name := p.get("name")) and not self.property_to_events.get(str(name))
        ]

    def to_graph(self) -> nx.DiGraph:
        """Build a directed event->property relationship graph.

        Event names become nodes with ``kind="event"`` and property names nodes
        with ``kind="property"``; a directed edge runs from each event to every
        property that appears on it, carrying the property's ``density_local``
        (``None`` unless ``include_density`` was requested).
        The graph is bipartite (no event->event or property->property edges)
        provided event and property names are disjoint; nodes are keyed by bare
        name, so an event and a property that share a name collapse to one node.
        Built lazily and cached.

        Returns:
            A ``networkx.DiGraph``. Empty when there are no events or
            properties.

        Example:
            ```python
            g = ws.schema_graph().to_graph()
            g.nodes["Purchase"]["kind"]  # "event"
            list(g.successors("Purchase"))  # properties on Purchase
            ```
        """
        import networkx as nx  # lazy — only paid when the graph is accessed

        if self._graph_cache is not None:
            return self._graph_cache
        graph: nx.DiGraph = nx.DiGraph()
        # str()-cast every node name so the graph keys nodes the same way the
        # adjacency maps and the edge-list DataFrame do (one node per name).
        for event_name in self.event_to_properties:
            graph.add_node(str(event_name), kind="event")
        for event in self.events:
            name = event.get("name")
            if name:
                graph.add_node(str(name), kind="event")
        for prop in self.properties:
            prop_name = prop.get("name")
            if not prop_name:
                continue
            graph.add_node(str(prop_name), kind="property")
            density = prop.get("densityLocal")
            for entry in prop.get("events") or []:
                if not isinstance(entry, dict) or not entry.get("name"):
                    continue
                graph.add_node(str(entry["name"]), kind="event")
                graph.add_edge(
                    str(entry["name"]),
                    str(prop_name),
                    density_local=density,
                )
        object.__setattr__(self, "_graph_cache", graph)
        return graph

    def to_dict(self) -> dict[str, Any]:
        """Serialize the schema graph for JSON output.

        Returns:
            Dictionary with all fields suitable for JSON serialization.
        """
        return {
            "computed_at": self.computed_at,
            "events": self.events,
            "properties": self.properties,
            "user_properties": self.user_properties,
            "event_to_properties": self.event_to_properties,
            "property_to_events": self.property_to_events,
            "include_density": self.include_density,
            "meta": self.meta,
            "params": self.params,
        }


# =============================================================================
# User / Engage Query Result (Phase 039)
# =============================================================================


@dataclass(frozen=True)
class UserQueryResult(ResultWithDataFrame):
    """Structured output from a Workspace.query_user() execution.

    Contains profile query results with lazy DataFrame conversion.
    Supports two output modes:

    - **profiles**: Returns individual user profiles with their properties.
    - **aggregate**: Returns aggregate statistics (counts, sums, etc.)
      optionally segmented by cohort.

    Attributes:
        computed_at: When the query was computed (ISO format).
        total: Number of profiles in this result (equals ``len(profiles)``).
        profiles: Normalized profile dicts; empty list for aggregate mode.
        params: Engage API params used for the query (for debugging).
        meta: Execution metadata (timing, sampling, etc.).
        mode: Output mode — ``"profiles"`` or ``"aggregate"``.
        aggregate_data: Raw aggregate result; ``None`` for profiles mode.
            For unsegmented aggregates this is an ``int`` or ``float``.
            For segmented aggregates this is a ``dict[str, Any]``.

    Example:
        ```python
        # Profiles mode
        result = ws.query_user(
            where='properties["plan"] == "premium"',
            properties=["$email", "$last_seen"],
        )
        print(result.total)          # 1532
        print(result.df.head())      # DataFrame with distinct_id, last_seen, email
        print(result.distinct_ids)   # ["abc123", "def456", ...]

        # Aggregate mode
        result = ws.query_user(
            where='properties["plan"] == "premium"',
            mode="aggregate",
        )
        print(result.value)          # 1532
        ```
    """

    computed_at: str
    """When the query was computed (ISO format)."""

    total: int
    """Number of profiles returned in this response.

    Equals ``len(self.profiles)`` in profile mode. For non-count
    aggregates (extremes, percentile, numeric_summary), total is 0
    because the API returns the aggregate value, not a profile count.
    Use ``mode='aggregate', aggregate='count'`` for the full population
    count.
    """

    profiles: list[dict[str, Any]] = field(default_factory=list)
    """Normalized profile dicts; empty list for aggregate mode."""

    params: dict[str, Any] = field(default_factory=dict)
    """Engage API params used for the query (for debugging)."""

    meta: dict[str, Any] = field(default_factory=dict)
    """Execution metadata (pagination, parallelism, or aggregation details)."""

    mode: Literal["profiles", "aggregate"] = "aggregate"
    """Output mode — ``"profiles"`` or ``"aggregate"``."""

    aggregate_data: dict[str, Any] | int | float | None = None
    """Raw aggregate result; ``None`` for profiles mode.

    For unsegmented aggregates this is an ``int`` or ``float``.
    For segmented aggregates this is a ``dict[str, Any]``.
    """

    @property
    def df(self) -> pd.DataFrame:
        """Convert result to a normalized DataFrame.

        The DataFrame structure depends on the query mode:

        - **profiles mode**: One row per profile. Columns are ``distinct_id``
          (first), ``last_seen`` (second), then remaining property columns in
          alphabetical order. Built-in Mixpanel properties have their ``$``
          prefix stripped (e.g., ``$email`` becomes ``email``). Missing
          properties across profiles become ``NaN``.
        - **aggregate unsegmented scalar** (``count()``): Single row with
          columns ``metric`` and ``value``.
        - **aggregate unsegmented structured** (``extremes``,
          ``percentile``, ``numeric_summary``): Single row with ``metric``
          column plus one column per result key (e.g., ``max``, ``min``).
        - **aggregate segmented scalar**: Rows with ``segment`` and
          ``value`` columns.
        - **aggregate segmented structured**: Rows with ``segment``
          column plus one column per result key.

        Returns:
            Normalized DataFrame. For empty profiles, returns an empty
            DataFrame with columns ``["distinct_id", "last_seen"]``.

        Example:
            ```python
            result = ws.query_user(
                where='properties["plan"] == "premium"',
                properties=["$email", "$city"],
            )
            df = result.df
            # columns: distinct_id, last_seen, city, email
            ```
        """
        if self._df_cache is not None:
            return self._df_cache

        if self.mode == "profiles":
            result_df = self._build_profiles_df()
        elif isinstance(self.aggregate_data, dict):
            if self.meta.get("segmented"):
                # Segmented aggregate — one row per cohort
                rows: list[dict[str, Any]] = []
                for seg, val in self.aggregate_data.items():
                    if isinstance(val, dict):
                        rows.append({"segment": seg, **val})
                    else:
                        rows.append({"segment": seg, "value": val})
                if rows:
                    result_df = pd.DataFrame(rows)
                else:
                    result_df = pd.DataFrame(columns=["segment", "value"])
            else:
                # Unsegmented structured result (extremes, percentile,
                # numeric_summary) — single row with metric + dict keys
                action = self.params.get("action", "aggregate")
                result_df = pd.DataFrame(
                    [{"metric": action, **self.aggregate_data}],
                )
        elif self.aggregate_data is not None:
            result_df = pd.DataFrame(
                [
                    {
                        "metric": self.params.get("action", "aggregate"),
                        "value": self.aggregate_data,
                    }
                ],
                columns=["metric", "value"],
            )
        else:
            result_df = pd.DataFrame(columns=["metric", "value"])

        object.__setattr__(self, "_df_cache", result_df)
        return result_df

    def _build_profiles_df(self) -> pd.DataFrame:
        """Build a DataFrame from profile dicts with normalized columns.

        Strips the ``$`` prefix from built-in Mixpanel property names,
        places ``distinct_id`` first and ``last_seen`` second, then
        sorts remaining columns alphabetically.

        Returns:
            DataFrame with one row per profile. Empty DataFrame with
            columns ``["distinct_id", "last_seen"]`` when no profiles.
        """
        if not self.profiles:
            return pd.DataFrame(columns=["distinct_id", "last_seen"])

        normalized: list[dict[str, Any]] = []
        for profile in self.profiles:
            row: dict[str, Any] = {
                "distinct_id": profile.get("distinct_id", ""),
                "last_seen": profile.get("last_seen"),
            }
            # Flatten properties dict, stripping $ prefix from keys
            props = profile.get("properties", {})
            if isinstance(props, dict):
                for key, val in props.items():
                    clean_key = key[1:] if key.startswith("$") else key
                    row[clean_key] = val
            normalized.append(row)

        result_df = pd.DataFrame(normalized)

        # Reorder: distinct_id first, last_seen second, rest alphabetical
        cols = list(result_df.columns)
        priority = ["distinct_id", "last_seen"]
        ordered: list[str] = [c for c in priority if c in cols]
        remaining = sorted(c for c in cols if c not in priority)
        ordered.extend(remaining)
        return pd.DataFrame(result_df[ordered])

    @property
    def distinct_ids(self) -> list[str]:
        """Return distinct IDs from profile results.

        Returns:
            List of ``distinct_id`` strings from each profile dict for
            profiles mode. Empty list for aggregate mode.

        Example:
            ```python
            result = ws.query_user(
                where='properties["plan"] == "premium"',
            )
            ids = result.distinct_ids
            # ["user_abc123", "user_def456", ...]
            ```
        """
        if self.mode != "profiles":
            return []
        return [p.get("distinct_id", "") for p in self.profiles]

    @property
    def value(self) -> int | float | None:
        """Return the scalar aggregate value for unsegmented aggregates.

        Returns:
            The aggregate scalar (``int`` or ``float``) when mode is
            ``"aggregate"`` and ``aggregate_data`` is not a dict.
            Returns ``None`` for profiles mode or segmented aggregates
            (where ``aggregate_data`` is a dict).

        Example:
            ```python
            result = ws.query_user(
                where='properties["plan"] == "premium"',
                mode="aggregate",
            )
            print(result.value)  # 1532
            ```
        """
        if self.mode != "aggregate":
            return None
        if isinstance(self.aggregate_data, dict):
            return None
        if isinstance(self.aggregate_data, (int, float)):
            return self.aggregate_data
        return None

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON output.

        Returns all fields except the internal ``_df_cache``.

        Returns:
            Dictionary with keys: ``computed_at``, ``total``,
            ``profiles``, ``params``, ``meta``, ``mode``,
            ``aggregate_data``.

        Example:
            ```python
            result = ws.query_user(
                where='properties["plan"] == "premium"',
            )
            import json
            print(json.dumps(result.to_dict(), indent=2))
            ```
        """
        return {
            "computed_at": self.computed_at,
            "total": self.total,
            "profiles": self.profiles,
            "params": self.params,
            "meta": self.meta,
            "mode": self.mode,
            "aggregate_data": self.aggregate_data,
        }


# =============================================================================
# Business Context
# =============================================================================
# Markdown documentation that grounds AI assistants in an organization's
# structure and goals. Two scopes — "organization" (shared across all projects)
# and "project" (per-project). Stored as plain markdown text (no images,
# structured data, or links). The 50,000-character cap is enforced both
# server-side and client-side.


BUSINESS_CONTEXT_MAX_CHARS: int = 50_000
"""Maximum allowed content length for business context, in characters.

Mirrors the server's limit — the v1 Platform API rejects longer content
with HTTP 422."""


class BusinessContext(BaseModel):
    """Business context content at a single scope.

    Returned by ``Workspace.get_business_context()`` and
    ``Workspace.set_business_context()``. The ``organization_id`` field
    is populated for ``level="organization"`` and ``project_id`` for
    ``level="project"`` so callers can identify which scope a value
    came from when handling both in the same code path.

    Attributes:
        level: ``"organization"`` (org-wide) or ``"project"``
            (project-specific).
        content: The markdown content. Empty string when no context is
            set at this scope.
        organization_id: Owning organization ID — populated when
            ``level="organization"``, ``None`` otherwise.
        project_id: Owning project ID — populated when ``level="project"``,
            ``None`` otherwise.
        updated_at: When the content was last saved, or ``None`` when no
            context is set (or after a clear).
        is_empty: Computed — ``True`` when ``content == ""``. Visible
            in ``model_dump()`` output so JSON consumers can use it
            directly (no need to recompute).
        character_count: Computed — ``len(content)``. Visible in
            ``model_dump()`` output. Compare against
            ``BUSINESS_CONTEXT_MAX_CHARS`` (50,000) to check headroom.

    Example:
        ```python
        ws = Workspace()
        ctx = ws.get_business_context(level="project")
        if not ctx.is_empty:
            print(ctx.content[:200], "...")
            print(f"({ctx.character_count} characters)")
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow")

    level: Literal["organization", "project"]
    """Which scope this context belongs to."""

    content: str
    """Markdown content. Empty string when no context is set."""

    organization_id: int | None = None
    """Owning organization ID (set when ``level="organization"``)."""

    project_id: str | None = None
    """Owning project ID (set when ``level="project"``)."""

    updated_at: datetime | None = None
    """Last-saved timestamp; ``None`` when unset."""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_empty(self) -> bool:
        """``True`` when no content has been set at this scope.

        Computed field — appears in ``model_dump()`` so JSON / CLI
        consumers can ``--jq '.is_empty'`` directly.

        Returns:
            ``True`` if ``content`` is the empty string, ``False`` otherwise.
        """
        return not self.content

    @computed_field  # type: ignore[prop-decorator]
    @property
    def character_count(self) -> int:
        """Length of ``content`` in characters.

        Computed field — appears in ``model_dump()`` so JSON / CLI
        consumers can ``--jq '.character_count'`` directly.

        Returns:
            Number of Unicode characters in ``content``. Compare against
            ``BUSINESS_CONTEXT_MAX_CHARS`` (50,000) to check headroom.
        """
        return len(self.content)


class BusinessContextChain(BaseModel):
    """Both organization and project business context returned together.

    Returned by ``Workspace.get_business_context_chain()``, which reads the
    project's business context and its nested organization context in a
    single round-trip.

    Attributes:
        organization: Organization-level context (shared across projects).
        project: Project-level context (specific to the active project).

    Example:
        ```python
        ws = Workspace()
        chain = ws.get_business_context_chain()
        print("ORG:", chain.organization.content)
        print("PROJECT:", chain.project.content)
        ```
    """

    model_config = ConfigDict(frozen=True)

    organization: BusinessContext
    """Organization-level context (``level="organization"``)."""

    project: BusinessContext
    """Project-level context (``level="project"``)."""


# =============================================================================
# Auth Architecture Redesign Types (Phase 042)
# =============================================================================
# Read-only summary types for the redesigned auth subsystem. These are the
# user-facing shapes returned by `mp.accounts.list()`, `mp.targets.list()`,
# `mp.accounts.test()`, and `mp.accounts.login()`. The underlying frozen
# Account / Project / WorkspaceRef / Session models live in
# src/mixpanel_headless/_internal/auth/.


# ``AccountType`` and ``Region`` are imported above from ``auth_types`` —
# the canonical source of truth. The legacy ``_AccountTypeLiteral`` /
# ``_RegionLiteral`` mirrors that lived here are gone (B3 / Fix 27).


class AccountSummary(BaseModel):
    """Read-only summary of a configured account for ``mp account list``.

    Fields are derived from the persisted ``[accounts.NAME]`` block plus
    runtime context (``is_active``, ``referenced_by_targets``). Status
    reflects the most recent ``mp account test`` outcome — ``"untested"``
    is the default for accounts that have never been tested in this session.

    Example:
        ```python
        summary = AccountSummary(
            name="team", type="service_account", region="us",
            status="ok", is_active=True,
        )
        ```
    """

    model_config = ConfigDict(frozen=True)

    name: str
    """Local config name (matches the TOML block key)."""

    type: AccountType
    """Discriminator value of the underlying ``Account`` variant."""

    region: Region
    """Mixpanel region — ``us``, ``eu``, or ``in``."""

    status: Literal["ok", "needs_login", "needs_token", "untested"] = "untested"
    """Result of the most recent ``mp account test`` (or ``"untested"``)."""

    is_active: bool = False
    """``True`` if ``[active].account == name``."""

    referenced_by_targets: list[str] = Field(default_factory=list)
    """Names of targets that reference this account."""

    user_email: str | None = None
    """Authenticated user email, populated by ``login_unified()`` from ``/me``.

    Persisted in the per-account ``MeCache`` (not in ``config.toml``), so
    it survives across processes once login has run. ``None`` when the
    account was added via ``mp account add`` (no ``/me`` round-trip) or
    when ``/me`` did not return a ``user_email``.
    """

    project_id: str | None = None
    """Project ID resolved at login time.

    Mirror of the persisted ``default_project`` for convenience — exposed
    on ``AccountSummary`` so the ``mp login`` success line can render
    ``Logged in as ... → ... · {project_name}`` without a second
    ``ConfigManager`` round-trip. ``None`` when no default project is set.
    """

    project_name: str | None = None
    """Human-readable project name from ``/me`` for the resolved project.

    Populated alongside ``project_id`` by ``login_unified()``. ``None``
    when no project is configured or the project is not in ``/me``.
    """


class MeUserInfo(BaseModel):
    """Subset of the ``/api/app/me`` response identifying the principal.

    The full ``/me`` payload is much larger; this trimmed shape captures
    just the fields callers consistently need to confirm "logged in as
    X" or "user Y has access".
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    id: int
    """Numeric user ID assigned by Mixpanel."""

    email: str
    """Email address of the authenticated user."""


class AccountTestResult(BaseModel):
    """Outcome of ``mp account test NAME`` — captures the ``/me`` probe.

    Never raises — error context is captured in ``error`` so the CLI can
    print structured failure messages and ``mp account list`` can color
    accounts as ``needs_login`` / ``needs_token`` based on the error code.

    The ``ok``/``error`` fields are paired by an invariant: ``ok=True``
    iff ``error is None``. Constructing the model with both ``ok=True``
    and a non-empty ``error`` (or ``ok=False`` and ``error=None``) raises
    :class:`pydantic.ValidationError` to prevent ambiguous result states
    that would force callers to guess the right field to read.

    When the underlying failure is a :class:`MixpanelHeadlessError`,
    ``error_code`` and ``error_details`` carry the structured fields
    so downstream callers (the plugin's ``auth_manager.py``, JSON
    consumers) can dispatch on the code instead of parsing the
    ``error`` message string. Both default to ``None`` for the
    success path and for failures captured from a non-library
    exception (network OSError, programming bug, etc.).
    """

    model_config = ConfigDict(frozen=True)

    account_name: str
    """Account that was tested."""

    ok: bool
    """``True`` if the ``/me`` request succeeded with valid credentials."""

    user: MeUserInfo | None = None
    """Authenticated principal identity, when ``ok`` is ``True``."""

    accessible_project_count: int | None = None
    """Number of projects the account can read from ``/me``."""

    error: str | None = None
    """Human-readable failure reason when ``ok`` is ``False``."""

    error_code: str | None = None
    """Machine-readable error code (only set when the cause was a ``MixpanelHeadlessError``)."""

    error_details: dict[str, Any] | None = None
    """Structured ``details`` payload from the underlying ``MixpanelHeadlessError``, if any."""

    @model_validator(mode="after")
    def _ok_iff_no_error(self) -> AccountTestResult:
        """Enforce ``ok=True`` ⟺ ``error is None``.

        Returns:
            ``self`` (no mutation).

        Raises:
            ValueError: When ``ok``/``error`` disagree, or when
                ``ok=True`` is paired with a non-None error_code /
                error_details (those fields belong to the failure
                arm only).
        """
        if self.ok and self.error is not None:
            raise ValueError("AccountTestResult: ok=True implies error is None.")
        if not self.ok and self.error is None:
            raise ValueError("AccountTestResult: ok=False requires a non-empty error.")
        if self.ok and (self.error_code is not None or self.error_details is not None):
            raise ValueError(
                "AccountTestResult: error_code/error_details only meaningful "
                "when ok=False."
            )
        return self


class Target(BaseModel):
    """A saved (account, project, workspace?) triple persisted in ``[targets.NAME]``.

    Targets are named cursor positions: ``mp target use prod`` writes all
    three axes to ``[active]`` in a single config save. Workspace is
    optional — when omitted, the target resolves to the project's default
    workspace at use time (per FR-025 lazy resolution).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: TargetName
    """Local target name (matches the TOML block key)."""

    account: AccountName
    """Local config name of the referenced account (must exist)."""

    project: Annotated[ProjectId, Field(min_length=1, pattern=r"^\d+$")]
    """Numeric project ID (Mixpanel's wire format)."""

    workspace: Annotated[WorkspaceId, Field(gt=0)] | None = None
    """Optional workspace ID (must be a positive integer when set);
    ``None`` defers to lazy resolution. Mirrors ``WorkspaceRef.id``'s
    ``PositiveInt`` constraint so bad values fail at construction rather
    than corrupting downstream config."""


class OAuthLoginResult(BaseModel):
    """Outcome of ``mp.accounts.login(name)`` — captures the PKCE flow result.

    Returned after a successful OAuth browser flow. ``user`` is populated
    from the immediate ``/me`` probe issued after the token exchange so
    callers can confirm "you are now logged in as ``alice@example.com``"
    without needing a follow-up call.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    account_name: str
    """Account that was authenticated."""

    user: MeUserInfo | None = None
    """Authenticated principal identity from the post-login ``/me`` probe."""

    expires_at: datetime | None = None
    """Access-token expiry (UTC) from the token endpoint response."""

    tokens_path: Path
    """Where the tokens were persisted (``~/.mp/accounts/{name}/tokens.json``)."""

    client_path: Path
    """Where the DCR client info was persisted (``~/.mp/accounts/{name}/client.json``)."""


# =============================================================================
# Session Replay Types (044-session-replay)
# =============================================================================
#
# Six in-memory dataclasses backing the session-replay surface:
# ``ReplaySummary``, ``SignedReplay``, ``ReplayEvent``, ``UserAction``,
# ``Replay``, and ``ReplayBundle``. The rrweb analyzer populates
# ``Replay.actions`` (and the ``UserAction`` records) on fetch.


_REPLAY_ACTION_LITERAL = Literal[
    "click",
    "input",
    "scroll",
    "navigate",
    "select",
    "console_error",
    "viewport_resize",
    "touch_start",
    "media_interaction",
    "screen",
]
"""Closed set of normalized action labels emitted by the rrweb analyzer.

``"screen"`` is a wireframe screen snapshot from a mobile or other
screenshot-based recording.

Locked here so callers can write exhaustive ``match`` statements and so
mypy --strict catches typos in label-fn implementations. New action types
require a minor version bump and a CHANGELOG entry.
"""


_ALLOWED_RETENTION_DAYS = frozenset({1, 7, 30, 90})
"""Allowed Mixpanel session-replay retention windows.

Mixpanel only stores recordings at one of these four retention windows;
``ReplaySummary`` and ``Replay`` reject any other value at construction.
"""


@dataclass(frozen=True)
class ReplaySummary(ResultWithDataFrame):
    """Discovery handle for a single replay (data-model §2.1).

    Returned by :meth:`Workspace.list_replays`. Holds the minimum info
    needed to decide whether to materialize the full recording: replay
    ID, distinct ID, project, start time, retention window. Use
    :meth:`Workspace.fetch_replay` to upgrade a summary into a full
    :class:`Replay` with the rrweb bytes pulled and parsed.

    Attributes:
        replay_id: Mixpanel replay identifier; non-empty.
        distinct_id: Mixpanel user identifier; ``None`` for anonymous sessions.
        project_id: Owning project; positive int.
        start_time: Unix ms timestamp from the ``$mp_session_record`` event.
        retention_days: Days of CDN retention; one of ``{1, 7, 30, 90}``.

    Example:
        ```python
        for s in ws.list_replays(distinct_id="u-42", from_date="2026-05-20",
                                 to_date="2026-05-27"):
            replay = ws.fetch_replay(s.replay_id, retention_days=s.retention_days)
            print(replay.duration_seconds)
        ```
    """

    replay_id: str
    distinct_id: str | None
    project_id: int
    start_time: int
    retention_days: int

    def __post_init__(self) -> None:
        """Validate per data-model §2.1.

        Raises:
            ParamValidationError: ``replay_id`` is empty
                (``RS1_EMPTY_REPLAY_ID``), ``project_id`` is non-positive
                (``RS2_PROJECT_ID_NOT_POSITIVE``), ``start_time`` is
                non-positive (``RS3_START_TIME_NOT_POSITIVE``), or
                ``retention_days`` is outside ``{1, 7, 30, 90}``
                (``RS4_INVALID_RETENTION_DAYS``).
        """
        if not self.replay_id:
            raise ParamValidationError(
                "replay_id must be non-empty",
                code="RS1_EMPTY_REPLAY_ID",
            )
        if self.project_id <= 0:
            raise ParamValidationError(
                f"project_id must be positive; got {self.project_id}",
                code="RS2_PROJECT_ID_NOT_POSITIVE",
            )
        if self.start_time <= 0:
            raise ParamValidationError(
                f"start_time must be a positive unix ms timestamp; got "
                f"{self.start_time}",
                code="RS3_START_TIME_NOT_POSITIVE",
            )
        if self.retention_days not in _ALLOWED_RETENTION_DAYS:
            raise ParamValidationError(
                f"retention_days must be in {{1, 7, 30, 90}}; got {self.retention_days}",
                code="RS4_INVALID_RETENTION_DAYS",
            )

    @property
    def df(self) -> pd.DataFrame:
        """Single-row DataFrame projection of this summary.

        Returns:
            DataFrame with columns ``replay_id``, ``distinct_id``,
            ``project_id``, ``start_time``, ``retention_days`` — one row.
            Cached on first access.
        """
        if self._df_cache is not None:
            return self._df_cache
        result = pd.DataFrame(
            [
                {
                    "replay_id": self.replay_id,
                    "distinct_id": self.distinct_id,
                    "project_id": self.project_id,
                    "start_time": self.start_time,
                    "retention_days": self.retention_days,
                }
            ]
        )
        object.__setattr__(self, "_df_cache", result)
        return result

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable representation.

        Returns:
            Dict with the five summary fields.
        """
        return {
            "replay_id": self.replay_id,
            "distinct_id": self.distinct_id,
            "project_id": self.project_id,
            "start_time": self.start_time,
            "retention_days": self.retention_days,
        }


@dataclass(frozen=True)
class SignedReplay:
    """Signed CDN access handle (data-model §2.2).

    SECURITY: ``query_string`` is a bearer credential valid for ~5 minutes.
    :meth:`__repr__` and :meth:`__str__` mask it so default Python logging
    cannot leak the signature. :meth:`to_dict` IS the documented escape
    hatch — callers that need the raw credential opt in explicitly and
    receive an extra ``_warning`` key as a reminder.

    Attributes:
        replay_id: Mixpanel replay identifier.
        url: CDN URL prefix with trailing slash; CDN files live at
            ``f"{url}{N:04d}-{retention_days}.json?{query_string}"``.
        query_string: The signed bearer credential (NOT logged by default).
        env: Replay environment, ``"prod"`` or ``"dev"``.
        signed_at: Unix seconds when the URL was signed; ``expires_at``
            arithmetic uses ``signed_at + 300``.

    Example:
        ```python
        signed = ws.sign_replay("r-19221")
        if not signed.is_expired:
            url = f"{signed.url}0000-30.json?{signed.query_string}"
        ```
    """

    replay_id: str
    url: str
    query_string: str
    env: Literal["prod", "dev"]
    signed_at: float

    def __post_init__(self) -> None:
        """Validate per data-model §2.2.

        Raises:
            ParamValidationError: ``url`` lacks a trailing slash
                (``SR1_URL_NO_TRAILING_SLASH``), ``query_string`` is empty
                (``SR2_EMPTY_QUERY_STRING``), ``env`` is not ``"prod"`` or
                ``"dev"`` (``SR3_INVALID_ENV``), or ``signed_at`` is negative
                (``SR4_SIGNED_AT_NEGATIVE``).
        """
        if not self.url.endswith("/"):
            raise ParamValidationError(
                f"url must end with '/' for CDN-path concatenation; got {self.url!r}",
                code="SR1_URL_NO_TRAILING_SLASH",
            )
        if not self.query_string:
            raise ParamValidationError(
                "query_string must be non-empty",
                code="SR2_EMPTY_QUERY_STRING",
            )
        if self.env not in ("prod", "dev"):
            raise ParamValidationError(
                f"env must be 'prod' or 'dev'; got {self.env!r}",
                code="SR3_INVALID_ENV",
            )
        if self.signed_at < 0:
            raise ParamValidationError(
                f"signed_at must be non-negative; got {self.signed_at}",
                code="SR4_SIGNED_AT_NEGATIVE",
            )

    @property
    def expires_at(self) -> float:
        """Approximate expiration timestamp (``signed_at + 300`` seconds).

        Returns:
            Unix seconds at which the signed URL is considered expired.
        """
        return self.signed_at + 300

    @property
    def is_expired(self) -> bool:
        """Whether the URL has crossed the 5-minute TTL boundary.

        Returns:
            True when ``time.time() >= expires_at``.
        """
        return time.time() >= self.expires_at

    def to_dict(self) -> dict[str, Any]:
        """Full serialization including the bearer credential.

        WARNING: includes the full ``query_string``. The returned dict
        carries a top-level ``_warning`` key noting the bearer nature so
        downstream serializers can surface the risk.

        Returns:
            Dict with ``_warning`` plus the five visible fields.
        """
        return {
            "_warning": ("query_string is a bearer credential valid for ~5 minutes"),
            "replay_id": self.replay_id,
            "url": self.url,
            "query_string": self.query_string,
            "env": self.env,
            "signed_at": self.signed_at,
        }

    def __repr__(self) -> str:
        """Masked representation — never leaks ``query_string``.

        Returns:
            String of the form
            ``SignedReplay(replay_id='r-19221', url='...', query_string='<redacted N chars>', env='prod', signed_at=...)``.
        """
        masked = f"<redacted {len(self.query_string)} chars>"
        return (
            f"SignedReplay(replay_id={self.replay_id!r}, url={self.url!r}, "
            f"query_string={masked!r}, env={self.env!r}, "
            f"signed_at={self.signed_at!r})"
        )

    def __str__(self) -> str:
        """Delegate to :meth:`__repr__` so f-strings and ``print()`` stay safe."""
        return self.__repr__()


@dataclass(frozen=True)
class UserAction:
    """Normalized user action extracted from rrweb events (data-model §2.3).

    Produced by the rrweb analyzer and exposed via :attr:`Replay.actions` —
    the atomic unit the :class:`ReplayBundle` aggregations operate over.

    Attributes:
        timestamp: Unix ms timestamp of the action.
        action: One of the closed-set action labels (``click``, ``input``,
            ``scroll``, ``navigate``, ``select``, ``console_error``,
            ``viewport_resize``, ``touch_start``, ``media_interaction``,
            ``screen``). ``screen`` is a wireframe screen snapshot from a
            mobile or other screenshot-based recording.
        target_node_id: rrweb DOM node ID of the action target, if any.
        target_desc: Human-readable target description (e.g.
            ``'button "Sign in"'``); non-empty.
        url: Active page URL when the action happened, if known.
        metadata: Action-specific extras (text_length, is_checked, …).
        description: Full human-readable phrase for the markdown timeline
            (e.g. ``'Clicked button "Sign in"'``, ``'Scrolled'``,
            ``'Console error: …'``). The analyzer populates it; renderers
            fall back to ``target_desc`` when it is empty.
    """

    timestamp: int
    action: _REPLAY_ACTION_LITERAL
    target_node_id: int | None
    target_desc: str
    url: str | None
    metadata: dict[str, Any] = field(default_factory=dict)
    description: str = ""

    def __post_init__(self) -> None:
        """Validate per data-model §2.3.

        Raises:
            ParamValidationError: ``timestamp`` is non-positive
                (``UA1_TIMESTAMP_NOT_POSITIVE``) or ``target_desc`` is empty
                (``UA2_EMPTY_TARGET_DESC``).
        """
        if self.timestamp <= 0:
            raise ParamValidationError(
                f"timestamp must be a positive unix ms timestamp; got {self.timestamp}",
                code="UA1_TIMESTAMP_NOT_POSITIVE",
            )
        if not self.target_desc:
            raise ParamValidationError(
                "target_desc must be non-empty",
                code="UA2_EMPTY_TARGET_DESC",
            )

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable representation.

        Returns:
            Dict with the seven visible fields.
        """
        return {
            "timestamp": self.timestamp,
            "action": self.action,
            "target_node_id": self.target_node_id,
            "target_desc": self.target_desc,
            "url": self.url,
            "metadata": dict(self.metadata),
            "description": self.description,
        }


@dataclass(frozen=True)
class ReplayEvent(ResultWithDataFrame):
    """Mixpanel event that occurred during a replay's time window
    (data-model §2.4).

    Optional enrichment on :class:`Replay` (via
    ``fetch_replay(include_mixpanel_events=True)``) and the primary return
    type of :meth:`Workspace.events_for_replay`.

    Attributes:
        replay_id: Owning replay ID; non-empty.
        event_name: Mixpanel event name; non-empty.
        event_time: Unix SECONDS timestamp (Mixpanel native), not ms.
        properties: Selected event properties; ``None`` when the caller
            skipped enrichment via ``event_properties=None``.
    """

    replay_id: str
    event_name: str
    event_time: int
    properties: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        """Validate per data-model §2.4.

        Raises:
            ParamValidationError: ``replay_id`` is empty
                (``RE1_EMPTY_REPLAY_ID``), ``event_name`` is empty
                (``RE2_EMPTY_EVENT_NAME``), or ``event_time`` is non-positive
                (``RE3_EVENT_TIME_NOT_POSITIVE``).
        """
        if not self.replay_id:
            raise ParamValidationError(
                "replay_id must be non-empty",
                code="RE1_EMPTY_REPLAY_ID",
            )
        if not self.event_name:
            raise ParamValidationError(
                "event_name must be non-empty",
                code="RE2_EMPTY_EVENT_NAME",
            )
        if self.event_time <= 0:
            raise ParamValidationError(
                f"event_time must be a positive unix seconds timestamp; got "
                f"{self.event_time}",
                code="RE3_EVENT_TIME_NOT_POSITIVE",
            )

    @property
    def df(self) -> pd.DataFrame:
        """Single-row DataFrame projection of this event.

        Returns:
            DataFrame with columns ``replay_id``, ``event_name``,
            ``event_time``, ``properties`` — one row. Cached on first access.
        """
        if self._df_cache is not None:
            return self._df_cache
        result = pd.DataFrame(
            [
                {
                    "replay_id": self.replay_id,
                    "event_name": self.event_name,
                    "event_time": self.event_time,
                    "properties": self.properties,
                }
            ]
        )
        object.__setattr__(self, "_df_cache", result)
        return result

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable representation.

        Returns:
            Dict with the four visible fields.
        """
        return {
            "replay_id": self.replay_id,
            "event_name": self.event_name,
            "event_time": self.event_time,
            "properties": (
                copy.deepcopy(self.properties) if self.properties is not None else None
            ),
        }


# rrweb event-type discriminators — exposed as named constants so the
# Replay projection code stays self-documenting. The rrweb analyzer carries
# the full set; the projection layer only needs the four below.
_RRWEB_TYPE_FULL_SNAPSHOT = 2
_RRWEB_TYPE_INCREMENTAL_SNAPSHOT = 3
_RRWEB_TYPE_META = 4

# IncrementalSnapshot.data.source discriminators relevant to the projection
# layer. The rrweb analyzer handles the rest.
_RRWEB_SOURCE_MOUSE_INTERACTION = 2


def _rrweb_event_row(event: dict[str, Any]) -> dict[str, Any]:
    """Project one rrweb event into the ``events_df`` row shape.

    Pulls the discriminators the analyzer would care about — ``source``
    for IncrementalSnapshot events, ``type`` of MouseInteraction events
    (mapped to a friendly string under ``mouse_type``), DOM node ID under
    ``target_node_id``, and the page ``url`` for Meta events.

    Args:
        event: Raw rrweb event dict (``type``, ``data``, ``timestamp``).

    Returns:
        Dict with the seven ``events_df`` columns populated; missing
        attributes are ``None``, and an unusable timestamp gives ``t = 0``.
        ``raw`` always points at the original
        event so callers can fall back to it for any analyzer-specific
        introspection.

    Raises:
        AttributeError: ``event`` is not a dict.
    """
    from mixpanel_headless._internal.replays.rrweb_analyzer import (
        _event_timestamp,
    )

    type_ = event.get("type")
    raw_data = event.get("data")
    data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
    source = data.get("source") if type_ == _RRWEB_TYPE_INCREMENTAL_SNAPSHOT else None
    mouse_type: int | None = None
    if source == _RRWEB_SOURCE_MOUSE_INTERACTION:
        raw_mouse_type = data.get("type")
        if isinstance(raw_mouse_type, int):
            mouse_type = raw_mouse_type
    target_node_id = data.get("id") if isinstance(data.get("id"), int) else None
    url = data.get("href") if type_ == _RRWEB_TYPE_META else None
    return {
        "t": _event_timestamp(event),
        "type": type_,
        "source": source,
        "mouse_type": mouse_type,
        "target_node_id": target_node_id,
        "url": url,
        "raw": event,
    }


@dataclass(frozen=True)
class Replay(ResultWithDataFrame):
    """Single fully-materialized session replay (data-model §2.5).

    Returned by :meth:`Workspace.fetch_replay`. Conceptually a
    :class:`ReplayBundle` of size 1; the same DataFrame projections are
    available on both. ``fetch_replay`` runs the rrweb analyzer, so
    ``actions`` is populated (empty only when the stream yields none).

    Attributes:
        replay_id: Mixpanel replay identifier.
        distinct_id: Mixpanel user identifier; may be ``None`` for
            anonymous sessions.
        project_id: Owning project.
        start_time: Unix ms timestamp of the first event.
        end_time: Unix ms timestamp of the last event.
        retention_days: One of ``{1, 7, 30, 90}``.
        rrweb_events: Raw rrweb event dicts, timestamp-sorted.
        actions: Normalized :class:`UserAction` records produced by the
            rrweb analyzer; empty only when extraction yields no actions.
        mixpanel_events: Mixpanel events that occurred in the replay
            window. Populated only when the caller passed
            ``include_mixpanel_events=True`` to ``fetch_replay``.
    """

    replay_id: str
    distinct_id: str | None
    project_id: int
    start_time: int
    end_time: int
    retention_days: int
    rrweb_events: list[dict[str, Any]] = field(default_factory=list)
    actions: list[UserAction] = field(default_factory=list)
    mixpanel_events: list[ReplayEvent] = field(default_factory=list)
    _events_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _actions_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _mixpanel_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )

    def __post_init__(self) -> None:
        """Validate per data-model §2.5.

        Raises:
            ParamValidationError: ``replay_id`` is empty
                (``RP1_EMPTY_REPLAY_ID``), ``project_id`` is non-positive
                (``RP2_PROJECT_ID_NOT_POSITIVE``), ``start_time`` is
                non-positive (``RP3_START_TIME_NOT_POSITIVE``),
                ``end_time < start_time`` (``RP4_TIME_ORDER``), or
                ``retention_days`` is outside ``{1, 7, 30, 90}``
                (``RP5_INVALID_RETENTION_DAYS``).
        """
        if not self.replay_id:
            raise ParamValidationError(
                "replay_id must be non-empty",
                code="RP1_EMPTY_REPLAY_ID",
            )
        if self.project_id <= 0:
            raise ParamValidationError(
                f"project_id must be positive; got {self.project_id}",
                code="RP2_PROJECT_ID_NOT_POSITIVE",
            )
        if self.start_time <= 0:
            raise ParamValidationError(
                f"start_time must be a positive unix ms timestamp; got "
                f"{self.start_time}",
                code="RP3_START_TIME_NOT_POSITIVE",
            )
        if self.end_time < self.start_time:
            raise ParamValidationError(
                f"end_time must be >= start_time; got start={self.start_time}, "
                f"end={self.end_time}",
                code="RP4_TIME_ORDER",
            )
        if self.retention_days not in _ALLOWED_RETENTION_DAYS:
            raise ParamValidationError(
                f"retention_days must be in {{1, 7, 30, 90}}; got {self.retention_days}",
                code="RP5_INVALID_RETENTION_DAYS",
            )

    def __repr__(self) -> str:
        """Concise repr that never serializes the rrweb event payload.

        The default dataclass repr would dump every dict in
        ``rrweb_events`` (tens of MB for a real recording, e.g. full DOM
        snapshots). This emits counts only so logging, REPL echo, and
        tracebacks stay bounded.

        Returns:
            A one-line summary: id, user, stream sizes, and duration.
        """
        return (
            f"Replay(replay_id={self.replay_id!r}, "
            f"distinct_id={self.distinct_id!r}, project_id={self.project_id}, "
            f"events={len(self.rrweb_events)}, actions={len(self.actions)}, "
            f"mixpanel_events={len(self.mixpanel_events)}, "
            f"duration_s={self.duration_seconds:.1f})"
        )

    def __str__(self) -> str:
        """Delegate to :meth:`__repr__` so ``print()`` stays bounded."""
        return self.__repr__()

    @property
    def duration_seconds(self) -> float:
        """Replay duration in seconds.

        Returns:
            ``(end_time - start_time) / 1000`` — converts ms to seconds.
        """
        return (self.end_time - self.start_time) / 1000

    @property
    def events_df(self) -> pd.DataFrame:
        """Long-format projection of raw rrweb events (data-model §2.5).

        Returns:
            DataFrame with columns ``t``, ``type``, ``source``,
            ``mouse_type``, ``target_node_id``, ``url``, ``raw`` — one
            row per rrweb event in input order. Cached after first access.
        """
        if self._events_df_cache is not None:
            return self._events_df_cache
        cols = ["t", "type", "source", "mouse_type", "target_node_id", "url", "raw"]
        rows = [_rrweb_event_row(e) for e in self.rrweb_events]
        result = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_events_df_cache", result)
        return result

    @property
    def actions_df(self) -> pd.DataFrame:
        """Long-format projection of normalized actions (data-model §2.5).

        Returns:
            DataFrame with columns ``t``, ``action``, ``target_node_id``,
            ``target_desc``, ``description``, ``url``, ``metadata`` — one row
            per action. ``description`` is the analyzer's full phrase (e.g.
            ``'Clicked button "Sign in"'``). Cached after first access.
        """
        if self._actions_df_cache is not None:
            return self._actions_df_cache
        cols = [
            "t",
            "action",
            "target_node_id",
            "target_desc",
            "description",
            "url",
            "metadata",
        ]
        rows = [
            {
                "t": a.timestamp,
                "action": a.action,
                "target_node_id": a.target_node_id,
                "target_desc": a.target_desc,
                "description": a.description,
                "url": a.url,
                "metadata": dict(a.metadata),
            }
            for a in self.actions
        ]
        result = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_actions_df_cache", result)
        return result

    @property
    def mixpanel_df(self) -> pd.DataFrame:
        """Long-format projection of associated Mixpanel events
        (data-model §2.5).

        Returns:
            DataFrame with columns ``t``, ``event_name``, ``properties``
            — empty when the caller did not pass
            ``include_mixpanel_events=True`` to ``fetch_replay``.
            Cached after first access.
        """
        if self._mixpanel_df_cache is not None:
            return self._mixpanel_df_cache
        cols = ["t", "event_name", "properties"]
        rows = [
            {
                "t": e.event_time,
                "event_name": e.event_name,
                "properties": e.properties,
            }
            for e in self.mixpanel_events
        ]
        result = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_mixpanel_df_cache", result)
        return result

    @property
    def df(self) -> pd.DataFrame:
        """Default projection per FR-018: returns ``actions_df``.

        Returns:
            The same DataFrame as ``actions_df``.
        """
        return self.actions_df

    def page_path(self) -> list[str]:
        """URL sequence visited during the replay.

        Returns:
            URLs from the replay's ``navigate`` actions, in timestamp order.
        """
        return [
            str(a.url)
            for a in self.actions
            if a.action == "navigate" and a.url is not None
        ]

    @property
    def capture(self) -> Literal["dom", "screenshot"]:
        """The recording type, read from the raw rrweb events.

        ``"dom"`` is a recording of a real page DOM (the Mixpanel JavaScript
        SDK). ``"screenshot"`` is a recording whose DOM is one screenshot
        image per screen: the iOS, Android, React Native, and Flutter SDKs,
        including Flutter web and desktop. A stream is a screenshot
        recording when it has any ``mp_wireframe`` event, or when it has
        Meta events and none of them carries a page URL (``href``). A
        replay with no events, or with neither a Meta event nor an
        ``mp_wireframe`` event, is ``"dom"``.

        Returns:
            ``"dom"`` or ``"screenshot"``.

        Example:
            ```python
            replay = ws.fetch_replay("0a1b2c…")
            if replay.capture == "screenshot":
                print(replay.screen_path())
            ```
        """
        from mixpanel_headless._internal.replays.rrweb_analyzer import (
            detect_capture,
        )

        return detect_capture(self.rrweb_events)

    @property
    def has_wireframes(self) -> bool:
        """Whether the replay holds wireframe screens (``"screen"`` actions).

        Screenshot recordings carry wireframes only when the SDK has them
        turned on, so a screenshot recording can have none.

        Returns:
            True when at least one action is a ``"screen"`` action.

        Example:
            ```python
            replay.has_wireframes  # True for a replay with "screen" actions
            ```
        """
        from mixpanel_headless._internal.replays.rrweb_analyzer import (
            actions_contain_wireframes,
        )

        return actions_contain_wireframes(self.actions)

    def screen_path(self) -> list[str]:
        """Screen sequence of the replay: the mobile form of :meth:`page_path`.

        Each entry is the ``target_desc`` of a ``"screen"`` action: an
        approximate heading (the top-most labeled text element), or
        ``"(screen)"`` when the screen has no labeled text. The SDKs send
        no screen name, so the heading is a heuristic. Screens are sampled
        around gestures, and consecutive identical screens appear once.

        Returns:
            Screen headings in timestamp order; empty for a replay without
            wireframes.

        Example:
            ```python
            replay.screen_path()
            # ["Home", "Settings"]
            ```
        """
        return [a.target_desc for a in self.actions if a.action == "screen"]

    def to_rrweb_player_json(self) -> list[dict[str, Any]]:
        """Timestamp-sorted rrweb events ready for the rrweb JS player.

        Returns:
            A new list of the raw rrweb dicts sorted ascending by
            ``timestamp``. An unusable timestamp sorts as 0. The originals
            are not mutated.
        """
        from mixpanel_headless._internal.replays.rrweb_analyzer import (
            _event_timestamp,
        )

        return sorted(self.rrweb_events, key=_event_timestamp)

    @property
    def summary_markdown(self) -> str:
        """Analyzer-produced markdown timeline rendered from ``actions``.

        :meth:`Workspace.fetch_replay` runs the rrweb analyzer; when
        ``actions`` is non-empty this returns the markdown timeline. When
        ``actions`` is empty (test fixture, no-events fetch) it returns a
        one-line placeholder.

        Returns:
            Multi-line markdown string suitable for stdout / LLM consumption.
        """
        from mixpanel_headless._internal.replays.rrweb_analyzer import (
            _render_markdown,
        )

        if not self.actions:
            return f"# Replay {self.replay_id} — no actions extracted\n"
        return _render_markdown(self.actions)

    @property
    def errors(self) -> pd.DataFrame:
        """Console errors captured during the replay.

        Filters the action stream for ``action == "console_error"`` and
        projects the ``actions_df`` columns so callers can slice it like
        any other action subset.

        Returns:
            DataFrame with the ``actions_df`` columns; empty when the
            replay had no console errors.
        """
        df = self.actions_df
        if df.empty:
            return df
        filtered: pd.DataFrame = df[df["action"] == "console_error"].reset_index(
            drop=True
        )
        return filtered

    def clicks_on(self, predicate: Callable[[UserAction], bool]) -> pd.DataFrame:
        """Filter click actions by an arbitrary predicate.

        Args:
            predicate: Callable taking a :class:`UserAction` and returning
                ``True`` to include the action.

        Returns:
            DataFrame projection (``actions_df``-shaped) of the click
            actions for which ``predicate`` returned True.
        """
        cols = ["t", "action", "target_node_id", "target_desc", "url", "metadata"]
        if not self.actions:
            return pd.DataFrame(columns=cols)
        keep = [a for a in self.actions if a.action == "click" and predicate(a)]
        rows = [
            {
                "t": a.timestamp,
                "action": a.action,
                "target_node_id": a.target_node_id,
                "target_desc": a.target_desc,
                "url": a.url,
                "metadata": dict(a.metadata),
            }
            for a in keep
        ]
        return pd.DataFrame(rows, columns=cols)

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable representation.

        Returns:
            Dict with the eight visible fields. ``rrweb_events`` is
            included so the dict can re-hydrate a full :class:`Replay`
            via :meth:`Workspace.fetch_replay` follow-ups.
        """
        return {
            "replay_id": self.replay_id,
            "distinct_id": self.distinct_id,
            "project_id": self.project_id,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "retention_days": self.retention_days,
            "rrweb_events": list(self.rrweb_events),
            "actions": [a.to_dict() for a in self.actions],
            "mixpanel_events": [e.to_dict() for e in self.mixpanel_events],
        }


@dataclass(frozen=True)
class ReplayBundle(ResultWithDataFrame):
    """Collection of replays with cross-session projections (data-model §2.6).

    Materialized by
    :meth:`Workspace.fetch_replays` and :meth:`Workspace.replays_for_user`.
    Inherits :class:`ResultWithDataFrame`; ``df`` returns ``sessions_df``
    (the most useful default — one row per replay with derived counts).

    All DataFrame projections are lazy: computed on first access, cached via
    ``object.__setattr__`` since the dataclass is frozen.

    Filters (``filter``, ``where``, ``find_pattern``, ``error_sessions``,
    ``head``, ``sample``) return a NEW bundle that is a proper subset of
    the original; caches do NOT propagate, so the new bundle re-computes
    its projections from its filtered ``replays`` slice. This keeps
    chained filters memory-efficient at the cost of one re-compute per
    chained step.

    Attributes:
        replays: The replays contained in this bundle.
        computed_at: ISO-8601 UTC timestamp when this bundle was built.
        project_id: Owning Mixpanel project (constant across replays).
    """

    replays: list[Replay] = field(default_factory=list)
    computed_at: str = ""
    project_id: int = 0
    _sessions_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _actions_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _events_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _mixpanel_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _elements_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )
    _screens_df_cache: pd.DataFrame | None = field(
        default=None, repr=False, kw_only=True
    )

    def __post_init__(self) -> None:
        """Validate that every replay in the bundle shares ``project_id``.

        Raises:
            ParamValidationError: A replay's ``project_id`` differs from
                the bundle's ``project_id`` (``RB1_PROJECT_ID_MISMATCH``).
        """
        if self.project_id and any(
            r.project_id != self.project_id for r in self.replays
        ):
            mismatches = [
                r.replay_id for r in self.replays if r.project_id != self.project_id
            ]
            raise ParamValidationError(
                f"ReplayBundle.project_id={self.project_id} but the following "
                f"replays carry a different project_id: {mismatches}",
                code="RB1_PROJECT_ID_MISMATCH",
            )

    def __repr__(self) -> str:
        """Concise repr that never serializes the contained replays.

        Each :class:`Replay` carries its full rrweb event stream, so the
        default dataclass repr would dump tens of MB per replay. This emits
        the replay count only, keeping logging and tracebacks bounded.

        Returns:
            A one-line summary: replay count, project, and computed_at.
        """
        return (
            f"ReplayBundle(replays={len(self.replays)}, "
            f"project_id={self.project_id}, computed_at={self.computed_at!r})"
        )

    def __str__(self) -> str:
        """Delegate to :meth:`__repr__` so ``print()`` stays bounded."""
        return self.__repr__()

    # =========================================================================
    # DataFrame projections
    # =========================================================================

    @property
    def sessions_df(self) -> pd.DataFrame:
        """One row per replay with derived per-session counts.

        Columns: ``replay_id``, ``distinct_id``, ``start_time``,
        ``end_time``, ``duration_s``, ``retention_days``, ``n_events``,
        ``n_actions``, ``n_clicks``, ``n_inputs``, ``n_pages``,
        ``n_errors``, ``n_mp_events``, ``entry_url``, ``exit_url``.
        """
        if self._sessions_df_cache is not None:
            return self._sessions_df_cache
        cols = [
            "replay_id",
            "distinct_id",
            "start_time",
            "end_time",
            "duration_s",
            "retention_days",
            "n_events",
            "n_actions",
            "n_clicks",
            "n_inputs",
            "n_pages",
            "n_errors",
            "n_mp_events",
            "entry_url",
            "exit_url",
        ]
        rows: list[dict[str, Any]] = []
        for r in self.replays:
            n_clicks = sum(1 for a in r.actions if a.action == "click")
            n_inputs = sum(1 for a in r.actions if a.action == "input")
            n_errors = sum(1 for a in r.actions if a.action == "console_error")
            navigations = [a for a in r.actions if a.action == "navigate"]
            entry_url = navigations[0].url if navigations else None
            exit_url = navigations[-1].url if navigations else None
            rows.append(
                {
                    "replay_id": r.replay_id,
                    "distinct_id": r.distinct_id,
                    "start_time": r.start_time,
                    "end_time": r.end_time,
                    "duration_s": r.duration_seconds,
                    "retention_days": r.retention_days,
                    "n_events": len(r.rrweb_events),
                    "n_actions": len(r.actions),
                    "n_clicks": n_clicks,
                    "n_inputs": n_inputs,
                    "n_pages": len(navigations),
                    "n_errors": n_errors,
                    "n_mp_events": len(r.mixpanel_events),
                    "entry_url": entry_url,
                    "exit_url": exit_url,
                }
            )
        result = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_sessions_df_cache", result)
        return result

    @property
    def actions_df(self) -> pd.DataFrame:
        """Long-format actions across all replays.

        Columns: ``replay_id``, ``t``, ``action``, ``target_node_id``,
        ``target_desc``, ``description``, ``url``, ``metadata``.
        """
        if self._actions_df_cache is not None:
            return self._actions_df_cache
        cols = [
            "replay_id",
            "t",
            "action",
            "target_node_id",
            "target_desc",
            "description",
            "url",
            "metadata",
        ]
        rows = [
            {
                "replay_id": r.replay_id,
                "t": a.timestamp,
                "action": a.action,
                "target_node_id": a.target_node_id,
                "target_desc": a.target_desc,
                "description": a.description,
                "url": a.url,
                "metadata": dict(a.metadata),
            }
            for r in self.replays
            for a in r.actions
        ]
        result = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_actions_df_cache", result)
        return result

    @property
    def events_df(self) -> pd.DataFrame:
        """Long-format raw rrweb events across all replays.

        Columns: ``replay_id``, ``t``, ``type``, ``source``, ``mouse_type``,
        ``target_node_id``, ``url``, ``raw``.
        """
        if self._events_df_cache is not None:
            return self._events_df_cache
        cols = [
            "replay_id",
            "t",
            "type",
            "source",
            "mouse_type",
            "target_node_id",
            "url",
            "raw",
        ]
        rows: list[dict[str, Any]] = []
        for r in self.replays:
            for event in r.rrweb_events:
                row = _rrweb_event_row(event)
                row["replay_id"] = r.replay_id
                rows.append(row)
        result = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_events_df_cache", result)
        return result

    @property
    def mixpanel_df(self) -> pd.DataFrame:
        """Long-format Mixpanel events across all replays.

        Columns: ``replay_id``, ``t``, ``event_name``, ``properties``.
        Empty when no replay was fetched with ``include_mixpanel_events=True``
        and :meth:`join_mixpanel_events` was not called.
        """
        if self._mixpanel_df_cache is not None:
            return self._mixpanel_df_cache
        cols = ["replay_id", "t", "event_name", "properties"]
        rows = [
            {
                "replay_id": r.replay_id,
                "t": e.event_time,
                "event_name": e.event_name,
                "properties": e.properties,
            }
            for r in self.replays
            for e in r.mixpanel_events
        ]
        result = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_mixpanel_df_cache", result)
        return result

    @property
    def elements_df(self) -> pd.DataFrame:
        """One row per ``(target_desc, normalized_url)`` with click counts.

        Counts exclude focus-only interactions (a real click fires both a
        ``focused`` and a ``clicked`` action; counting both double-counts every
        click). URLs are normalized via :func:`url_normalizer` so the same
        element on parameterized pages (``/boards#id=1`` vs ``#id=2``)
        aggregates into one row instead of fragmenting per URL variant.

        Columns: ``target_desc``, ``url`` (normalized), ``n_clicks``,
        ``n_unique_replays``.
        """
        if self._elements_df_cache is not None:
            return self._elements_df_cache
        from mixpanel_headless._internal.replays.aggregators import real_clicks
        from mixpanel_headless.replay_labels import url_normalizer

        cols = ["target_desc", "url", "n_clicks", "n_unique_replays"]
        clicks = real_clicks(self.actions_df)
        if clicks.empty:
            result = pd.DataFrame(columns=cols)
        else:
            normalized = clicks.assign(
                url=clicks["url"].map(lambda u: url_normalizer(u) if u else u)
            )
            result = (
                normalized.groupby(["target_desc", "url"], dropna=False)
                .agg(
                    n_clicks=("replay_id", "size"),
                    n_unique_replays=("replay_id", "nunique"),
                )
                .reset_index()
            )
        object.__setattr__(self, "_elements_df_cache", result)
        return result

    @property
    def screens_df(self) -> pd.DataFrame:
        """One row per wireframe screen action across the bundle.

        Screens exist only in screenshot recordings with wireframes turned
        on (see :attr:`Replay.capture` and :attr:`Replay.has_wireframes`).
        ``heading`` is the action's ``target_desc``: an approximate heading,
        not a screen name. Identical screens share a ``fingerprint``, so
        grouping by it counts screen visits across sessions.

        Columns: ``replay_id``, ``t``, ``heading``, ``fingerprint``,
        ``element_count``, ``description``.

        Example:
            ```python
            bundle.screens_df[["replay_id", "t", "heading", "element_count"]]
            #   replay_id     t  heading  element_count
            # 0       r-1  1000     Home              2
            # 1       r-1  2700  Receipt              1

            # Most-visited screens: count by fingerprint, label by heading.
            bundle.screens_df.groupby("fingerprint").agg(
                heading=("heading", "first"), visits=("replay_id", "size")
            )
            ```
        """
        if self._screens_df_cache is not None:
            return self._screens_df_cache
        cols = [
            "replay_id",
            "t",
            "heading",
            "fingerprint",
            "element_count",
            "description",
        ]
        rows = [
            {
                "replay_id": r.replay_id,
                "t": a.timestamp,
                "heading": a.target_desc,
                "fingerprint": a.metadata.get("fingerprint"),
                "element_count": a.metadata.get("element_count"),
                "description": a.description,
            }
            for r in self.replays
            for a in r.actions
            if a.action == "screen"
        ]
        result = pd.DataFrame(rows, columns=cols)
        object.__setattr__(self, "_screens_df_cache", result)
        return result

    @property
    def df(self) -> pd.DataFrame:
        """Default DataFrame projection for the bundle (data-model §2.6).

        Returns:
            The :attr:`sessions_df` projection — one row per replay with
            derived per-session counts. Lazily computed and cached.
        """
        return self.sessions_df

    # =========================================================================
    # Aggregations
    # =========================================================================

    def top_clicks(self, n: int = 10) -> pd.DataFrame:
        """Rank the most-clicked targets across every replay in the bundle.

        Thin wrapper over the bundle-level ``top_clicks`` aggregator, which
        counts genuine clicks only — focus-only interactions are excluded so
        each user click is counted once.

        Args:
            n: Maximum number of click targets to return. Default 10.

        Returns:
            A DataFrame with columns ``target_desc`` and ``count``, sorted
            descending by ``count``. Empty (with those columns) when the
            bundle has no clicks.

        Example:
            ```python
            bundle.top_clicks(5)
            #          target_desc  count
            # 0   button "Sign in"     42
            # 1     link "Pricing"     18
            ```
        """
        from mixpanel_headless._internal.replays.aggregators import top_clicks

        return top_clicks(self, n)

    def rage_clicks(self, threshold: int = 3, window_ms: int = 1000) -> pd.DataFrame:
        """Find rage-click bursts: repeated clicks on one target in a tight window.

        Thin wrapper over the bundle-level ``rage_clicks`` aggregator. A burst
        is ``threshold`` or more clicks on the same ``target_desc`` whose
        timestamps span no more than ``window_ms``. Focus-only interactions
        are excluded so burst sizes reflect real clicks.

        Args:
            threshold: Minimum clicks for a burst to count. Default 3.
            window_ms: Maximum span of the burst, in milliseconds. Default 1000.

        Returns:
            A DataFrame with columns ``replay_id``, ``t_start``,
            ``target_desc``, and ``count`` — one row per detected burst.
            Empty (with those columns) when no burst meets the threshold.

        Example:
            ```python
            bundle.rage_clicks(threshold=4, window_ms=750)
            ```
        """
        from mixpanel_headless._internal.replays.aggregators import rage_clicks

        return rage_clicks(self, threshold=threshold, window_ms=window_ms)

    def rage_taps(
        self,
        threshold: int = 3,
        window_ms: int = 2000,
        radius_px: float = 24,
        grace_ms: int = 1000,
    ) -> pd.DataFrame:
        """Find rage and dead taps in screenshot recordings.

        Thin wrapper over the bundle-level ``rage_taps`` aggregator. A burst
        is ``threshold`` or more finger-downs within ``window_ms`` of the
        first one and within ``radius_px`` of its point. Finger-downs
        (touch starts, plus mouse clicks in Flutter web and desktop) are
        counted from ``rrweb_events``, not from the emitted tap actions,
        because a fast burst with overlapping fingers produces far fewer
        classified taps. Only screenshot recordings count; web replays use
        :meth:`rage_clicks`.

        Each burst is classified per interval: the gaps between
        consecutive finger-downs, plus the ``grace_ms`` window after the last
        one. An interval has a change when a ``"screen"`` action in it
        differs from the screen shown when the interval began.

        - no interval has a change: ``kind="dead"``, the control did nothing;
        - every gap between finger-downs has a change: intentional (a
          quantity stepper or a carousel), so the burst is not reported;
        - otherwise: ``kind="rage"``, some taps changed nothing, for example
          a navigation that arrives only after the burst.

        A screen that changes on its own (a live clock, a timer) counts as a
        change, so a dead control on such a screen can read as ``"rage"`` or
        be skipped.

        Args:
            threshold: Minimum finger-downs for a burst. Default 3.
            window_ms: Maximum time from the first to the last finger-down
                of a burst, in milliseconds. Default 2000.
            radius_px: Maximum distance of a finger-down from the burst's
                first point, in touch-space pixels. Default 24.
            grace_ms: Time after the last finger-down in which a screen
                change still counts as the burst's result, in
                milliseconds. Default 1000.

        Returns:
            A DataFrame with columns ``replay_id``, ``t_start``, ``t_end``,
            ``target_desc`` (the hit-test target at the first finger-down),
            ``x`` and ``y`` (the first finger-down point), ``count``, and
            ``kind`` (``"rage"`` or ``"dead"``). Empty (with those columns)
            when no burst qualifies.

        Example:
            ```python
            bundle.rage_taps()
            #   replay_id        t_start  ...  count  kind
            # 0     81cf…  1789663316578  ...     20  rage
            ```
        """
        from mixpanel_headless._internal.replays.aggregators import rage_taps

        return rage_taps(
            self,
            threshold=threshold,
            window_ms=window_ms,
            radius_px=radius_px,
            grace_ms=grace_ms,
        )

    def long_pauses(self, threshold_s: float = 10) -> pd.DataFrame:
        """Find idle stretches between consecutive actions longer than a threshold.

        Thin wrapper over the bundle-level ``long_pauses`` aggregator. Each
        gap between two consecutive actions in a replay that is at least
        ``threshold_s`` seconds becomes one row.

        Args:
            threshold_s: Minimum pause length, in seconds. Default 10.

        Returns:
            A DataFrame with columns ``replay_id``, ``t_start`` (the timestamp
            of the action preceding the pause), and ``duration_s``. Empty
            (with those columns) when no pause meets the threshold.

        Example:
            ```python
            bundle.long_pauses(threshold_s=30)
            ```
        """
        from mixpanel_headless._internal.replays.aggregators import long_pauses

        return long_pauses(self, threshold_s=threshold_s)

    # =========================================================================
    # Filters (return new bundles — immutable semantics)
    # =========================================================================

    def filter(self, predicate: Callable[[Replay], bool]) -> ReplayBundle:
        """Return a new bundle containing only the replays matching ``predicate``.

        The base filter primitive behind :meth:`where`, :meth:`find_pattern`,
        and :meth:`error_sessions`. The result is a proper subset; DataFrame
        caches are NOT propagated, so the new bundle recomputes its
        projections from the filtered slice (immutable semantics — ``self``
        is left unchanged).

        Args:
            predicate: A callable invoked once per replay; replays for which
                it returns ``True`` are kept.

        Returns:
            A new :class:`ReplayBundle` carrying the kept replays and the same
            ``computed_at`` / ``project_id``.

        Example:
            ```python
            long_ones = bundle.filter(lambda r: r.duration_seconds > 60)
            ```
        """
        return ReplayBundle(
            replays=[r for r in self.replays if predicate(r)],
            computed_at=self.computed_at,
            project_id=self.project_id,
        )

    def where(
        self,
        *,
        distinct_id: str | None = None,
        contains_url: str | None = None,
        has_event: str | None = None,
        min_duration_s: float | None = None,
        max_duration_s: float | None = None,
    ) -> ReplayBundle:
        """Convenience predicate filter; equivalent to a chained ``filter`` call.

        Args:
            distinct_id: Keep replays whose ``distinct_id`` matches.
            contains_url: Keep replays where any navigation URL includes the
                substring.
            has_event: Keep replays whose ``mixpanel_events`` include
                an event named exactly.
            min_duration_s: Keep replays with ``duration_seconds >= min``.
            max_duration_s: Keep replays with ``duration_seconds <= max``.

        Returns:
            A new :class:`ReplayBundle` (proper subset).
        """

        def _ok(r: Replay) -> bool:
            """Apply every supplied predicate; AND-combine the results."""
            if distinct_id is not None and r.distinct_id != distinct_id:
                return False
            if contains_url is not None and not any(
                contains_url in (a.url or "")
                for a in r.actions
                if a.action == "navigate"
            ):
                return False
            if has_event is not None and not any(
                e.event_name == has_event for e in r.mixpanel_events
            ):
                return False
            if min_duration_s is not None and r.duration_seconds < min_duration_s:
                return False
            return not (
                max_duration_s is not None and r.duration_seconds > max_duration_s
            )

        return self.filter(_ok)

    def find_pattern(
        self,
        action_sequence: list[str],
        *,
        label_fn: Callable[[UserAction], str] | None = None,
    ) -> ReplayBundle:
        """Return a new bundle containing replays whose action labels
        include ``action_sequence`` as a contiguous subsequence.

        Args:
            action_sequence: Labels to look for, in order. An empty list
                matches every replay (returns a full clone of the bundle).
            label_fn: Optional label-fn override (defaults to
                :func:`default_label_fn`). To group by a stable element
                selector, pass :func:`mixpanel_headless.selector_label_fn`.

        Returns:
            A new :class:`ReplayBundle`.
        """
        from mixpanel_headless.replay_labels import default_label_fn

        fn = label_fn or default_label_fn
        target = tuple(action_sequence)
        if not target:
            return ReplayBundle(
                replays=list(self.replays),
                computed_at=self.computed_at,
                project_id=self.project_id,
            )

        def _matches(r: Replay) -> bool:
            """True when r's label sequence contains target as a contiguous run."""
            labels = [fn(a) for a in r.actions]
            for i in range(len(labels) - len(target) + 1):
                if tuple(labels[i : i + len(target)]) == target:
                    return True
            return False

        return self.filter(_matches)

    def error_sessions(self) -> ReplayBundle:
        """Return a new bundle of only the replays that emitted a console error.

        Delegates to the ``error_sessions`` aggregator to collect the IDs of
        replays with at least one ``console_error`` action, then filters down
        to them. The result is a proper subset (immutable semantics — ``self``
        is left unchanged).

        Returns:
            A new :class:`ReplayBundle` containing only error-bearing replays;
            empty when the bundle has no console errors.

        Example:
            ```python
            for replay in bundle.error_sessions().replays:
                print(replay.replay_id)
            ```
        """
        from mixpanel_headless._internal.replays.aggregators import (
            error_sessions as _ids,
        )

        ids = set(_ids(self))
        return self.filter(lambda r: r.replay_id in ids)

    def head(self, n: int = 5) -> ReplayBundle:
        """Return a new bundle containing the first ``n`` replays, in order.

        Order-preserving counterpart to :meth:`sample`. The result is a proper
        subset (immutable semantics — ``self`` is left unchanged).

        Args:
            n: How many leading replays to keep. Values larger than the bundle
                size keep every replay. Default 5.

        Returns:
            A new :class:`ReplayBundle` with at most ``n`` replays and the same
            ``computed_at`` / ``project_id``.

        Example:
            ```python
            preview = bundle.head(3)
            ```
        """
        return ReplayBundle(
            replays=list(self.replays[:n]),
            computed_at=self.computed_at,
            project_id=self.project_id,
        )

    def sample(self, n: int = 5, seed: int | None = None) -> ReplayBundle:
        """Return a new bundle with up to ``n`` replays, deterministic per ``seed``.

        Args:
            n: How many replays to sample.
            seed: Optional seed for reproducible sampling.

        Returns:
            A new :class:`ReplayBundle` whose ``replays`` list has length
            ``min(n, len(self.replays))``.
        """
        import random

        rng = random.Random(seed)
        # rng.sample raises when k > population; clamp first.
        k = min(n, len(self.replays))
        chosen = rng.sample(list(self.replays), k=k)
        return ReplayBundle(
            replays=chosen,
            computed_at=self.computed_at,
            project_id=self.project_id,
        )

    # =========================================================================
    # Enrichment / summary / comparison
    # =========================================================================

    def join_mixpanel_events(self, properties: list[str] | None = None) -> ReplayBundle:
        """Return a new bundle whose ``mixpanel_df`` is populated.

        In this implementation the join requires callers to have fetched
        replays with ``include_mixpanel_events=True``; the bundle simply
        re-exposes the already-attached events.

        Args:
            properties: Reserved for the future on-demand-join variant.

        Returns:
            A new :class:`ReplayBundle` with the same replays — kept as a
            distinct object so callers can rely on the immutable-semantics
            contract.
        """
        _ = properties
        return ReplayBundle(
            replays=list(self.replays),
            computed_at=self.computed_at,
            project_id=self.project_id,
        )

    @property
    def summary_markdown(self) -> str:
        """Markdown rollup of the bundle: header totals plus per-session timelines.

        Builds a ``# Bundle summary`` header with replay / event / action /
        error totals, then appends each replay's own
        :attr:`Replay.summary_markdown` separated by horizontal rules. A
        replay whose per-replay summary is unavailable degrades to a bare
        ``## Replay <id>`` heading rather than failing the whole rollup.

        Returns:
            A markdown string. When the bundle is empty, returns
            ``"# No replays in bundle\\n"``.
        """
        if not self.replays:
            return "# No replays in bundle\n"
        sections = ["# Bundle summary", "", f"- replays: {len(self.replays)}"]
        df = self.sessions_df
        if not df.empty:
            sections.append(f"- total events: {int(df['n_events'].sum())}")
            sections.append(f"- total actions: {int(df['n_actions'].sum())}")
            sections.append(f"- total errors: {int(df['n_errors'].sum())}")
        sections.append("")
        for r in self.replays:
            try:
                sections.append(r.summary_markdown)
            except NotImplementedError:
                sections.append(f"## Replay {r.replay_id}")
            sections.append("\n---\n")
        return "\n".join(sections)

    def compare(self, other: ReplayBundle) -> pd.DataFrame:
        """Compare action frequencies between this bundle and ``other``.

        Args:
            other: The bundle to diff against.

        Returns:
            DataFrame with columns ``action``, ``self_count``,
            ``other_count``, ``delta`` (self - other).
        """
        a = (
            self.actions_df["action"].value_counts()
            if not self.actions_df.empty
            else pd.Series(dtype=int)
        )
        b = (
            other.actions_df["action"].value_counts()
            if not other.actions_df.empty
            else pd.Series(dtype=int)
        )
        keys = sorted(set(a.index) | set(b.index))
        rows = [
            {
                "action": k,
                "self_count": int(a.get(k, 0)),
                "other_count": int(b.get(k, 0)),
                "delta": int(a.get(k, 0)) - int(b.get(k, 0)),
            }
            for k in keys
        ]
        return pd.DataFrame(
            rows, columns=["action", "self_count", "other_count", "delta"]
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the bundle to a JSON-friendly dict (lossy on DataFrames).

        The DataFrame projections (``sessions_df``, ``actions_df``, …) are
        derived views and are NOT included; only the source replays plus
        bundle metadata are serialized. Consumers rebuild the projections on
        demand rather than persisting them.

        Returns:
            A dict with keys ``computed_at``, ``project_id``, and ``replays``
            (each replay serialized via :meth:`Replay.to_dict`).
        """
        return {
            "computed_at": self.computed_at,
            "project_id": self.project_id,
            "replays": [r.to_dict() for r in self.replays],
        }


# =============================================================================
# Report links (045-report-links)
# =============================================================================

ReportLinkType = Literal["insights", "funnels", "retention", "flows"]
"""The four report types the ``bookmark-urls`` (unsaved report) endpoint accepts.

``launch-analysis`` is a valid :data:`BookmarkType` for saved-report URLs but
cannot be stored as an unsaved-report slug record.
"""


class BookmarkUrl(BaseModel):
    """The server record for an unsaved report, keyed by a 12-character slug.

    Returned by ``GET /api/app/projects/{pid}/bookmark-urls/{slug}/``. The
    ``bookmark_type`` field is aliased from ``"type"`` in the API response,
    the same as :class:`Bookmark`. When the record references a saved
    report, the server replaces ``bookmark_id`` with the full ``bookmark``.

    Attributes:
        slug: The 12-character slug.
        bookmark_type: ``insights``, ``funnels``, ``retention``, or ``flows``
            (aliased from ``"type"``).
        params: The raw query parameters stored under the slug.
        name: Optional report name.
        description: Optional report description.
        overrides: Stored overrides such as ``originDashboard``. Surfaced,
            never merged into ``params``.
        project_id: Project the record belongs to.
        user_id: Creator id.
        created_at: ISO timestamp from the server.
        bookmark_id: Saved-report reference when the server did not expand it.
        bookmark: The embedded saved report when one exists.

    Example:
        ```python
        record = BookmarkUrl.model_validate(
            {"slug": "EBrV5bW2u9Mw", "type": "insights", "params": {...}}
        )
        record.bookmark_type  # "insights"
        ```
    """

    model_config = ConfigDict(frozen=True, extra="allow", populate_by_name=True)

    slug: str
    """The 12-character slug."""

    bookmark_type: str = Field(alias="type")
    """Report type (aliased from ``"type"``)."""

    params: dict[str, Any] = Field(default_factory=dict)
    """The raw query parameters stored under the slug."""

    name: str | None = None
    """Optional report name."""

    description: str | None = None
    """Optional report description."""

    overrides: dict[str, Any] | None = None
    """Stored overrides (for example ``originDashboard``). Never merged."""

    project_id: int | None = None
    """Project the record belongs to."""

    user_id: int | None = None
    """Creator id."""

    created_at: str | None = None
    """ISO timestamp from the server."""

    bookmark_id: int | None = None
    """Saved-report reference, present only when the server did not expand it."""

    bookmark: Bookmark | None = None
    """The embedded saved report when one exists."""


@dataclass(frozen=True)
class ReportLink:
    """The result of :meth:`Workspace.create_report_link`.

    Attributes:
        url: The shareable web URL (``str(link)`` returns this).
        slug: The 12-character slug headless minted and stored.
        report_type: One of :data:`ReportLinkType`.
        project_id: Project the slug record lives in.
        workspace_id: Workspace in the URL, or ``None`` for a project-only URL.
        name: Optional name stored with the record.
        description: Optional description stored with the record.
        bookmark_id: Optional saved-report reference stored with the record.
        created_at: Server creation timestamp, when the response carried one.

    Example:
        ```python
        link = ws.create_report_link(ws.build_params("Login", last=7))
        print(link)      # the URL
        link.to_dict()   # every field, JSON-serializable
        ```
    """

    url: str
    slug: str
    report_type: ReportLinkType
    project_id: int
    workspace_id: int | None
    name: str = ""
    description: str = ""
    bookmark_id: int | None = None
    created_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize every field to a JSON-friendly dict.

        Returns:
            Dict with keys ``url``, ``slug``, ``report_type``, ``project_id``,
            ``workspace_id``, ``name``, ``description``, ``bookmark_id``,
            ``created_at``.
        """
        return {
            "url": self.url,
            "slug": self.slug,
            "report_type": self.report_type,
            "project_id": self.project_id,
            "workspace_id": self.workspace_id,
            "name": self.name,
            "description": self.description,
            "bookmark_id": self.bookmark_id,
            "created_at": self.created_at,
        }

    def __str__(self) -> str:
        """Return the URL so ``print(link)`` and ``f"{link}"`` are shell-friendly.

        Returns:
            The ``url`` field.
        """
        return self.url


@dataclass(frozen=True)
class ResolvedReport:
    """The result of :meth:`Workspace.resolve_report_link`.

    This is the input to :meth:`Workspace.query_report_link`. It holds the raw
    query parameters; a typed decompile into ``Metric`` / ``Filter`` objects
    is out of scope for 045.

    Attributes:
        source: Which record type was fetched: ``slug`` or ``bookmark``.
        report_type: Server ``type`` for a slug, ``Bookmark.bookmark_type``
            for a bookmark. May be ``launch-analysis``, which cannot be run.
        params: The raw parameters. Never merged with ``overrides``.
        project_id: Project the record lives in.
        workspace_id: URL ``wid``, else the session pin at resolve time,
            else ``None``. :meth:`Workspace.query_report_link` runs under
            exactly this scope; ``None`` means project-wide.
        region: Session region (``us``, ``eu``, or ``in``).
        url: Canonical rebuilt URL.
        input: What the caller passed.
        expanded_url: The shortlink target when the input was a shortlink.
        slug: Set for a slug record.
        bookmark_id: Set for a bookmark link.
        bookmark: Set for a bookmark link, or for a slug record with an
            embedded bookmark.
        name: Record name when present.
        description: Record description when present.
        overrides: Slug-record overrides when present.

    Example:
        ```python
        resolved = ws.resolve_report_link("EBrV5bW2u9Mw")
        resolved.report_type  # "insights"
        df = ws.query_report_link(resolved).df
        ```
    """

    source: Literal["slug", "bookmark"]
    report_type: str
    params: dict[str, Any]
    project_id: int
    workspace_id: int | None
    region: Region
    url: str
    input: str
    expanded_url: str | None = None
    slug: str | None = None
    bookmark_id: int | None = None
    bookmark: Bookmark | None = None
    name: str | None = None
    description: str | None = None
    overrides: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        """Tie ``source`` to the id field that must accompany it.

        Raises:
            ParamValidationError: ``RL5_RESOLVED_REPORT_INCONSISTENT`` when
                ``source="slug"`` has no ``slug`` or ``source="bookmark"`` has
                no ``bookmark_id``.
        """
        missing = None
        if self.source == "slug" and self.slug is None:
            missing = "slug"
        elif self.source == "bookmark" and self.bookmark_id is None:
            missing = "bookmark_id"
        if missing is not None:
            raise ParamValidationError(
                f"ResolvedReport with source={self.source!r} requires {missing}.",
                code="RL5_RESOLVED_REPORT_INCONSISTENT",
                details={"source": self.source, "missing": missing},
            )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dict.

        The ``bookmark`` field is dumped with
        ``model_dump(mode="json", by_alias=True)`` so it round-trips through
        the JSON formatter with the ``type`` key the API uses.

        Returns:
            Dict with one key per field.
        """
        return {
            "source": self.source,
            "report_type": self.report_type,
            "params": self.params,
            "project_id": self.project_id,
            "workspace_id": self.workspace_id,
            "region": self.region,
            "url": self.url,
            "input": self.input,
            "expanded_url": self.expanded_url,
            "slug": self.slug,
            "bookmark_id": self.bookmark_id,
            "bookmark": (
                self.bookmark.model_dump(mode="json", by_alias=True)
                if self.bookmark is not None
                else None
            ),
            "name": self.name,
            "description": self.description,
            "overrides": self.overrides,
        }


ReportLinkQueryResult = (
    QueryResult | FunnelQueryResult | RetentionQueryResult | FlowQueryResult
)
"""Return type of :meth:`Workspace.query_report_link`.

Narrow with ``isinstance`` or by :attr:`ResolvedReport.report_type`.
"""


# =============================================================================
# Saved Metrics & Saved Behaviors — write types
# =============================================================================
# The read models (SavedMetric, SavedBehavior, MetricDisplay, MetricGoal) sit
# in the "Saved Metrics & Saved Behaviors" section above. The write types
# live here, after Metric and CohortMetric, because the params models name
# them as definition values. The rules that carry registry codes (SM1 to
# SM4, FM6) run in the Workspace write methods before any request, because a
# coded error raised inside a pydantic validator loses its code.

_SAVED_METRIC_KINDS: Final[tuple[str, ...]] = ("metric", "formula", "warehouse")
"""Wire kinds of a saved metric that the POST schema accepts."""


def _strip_name(value: object) -> object:
    """Strip surrounding whitespace from a name before validation.

    Args:
        value: The raw ``name`` input.

    Returns:
        The stripped string, or the input unchanged when it is not a string.
    """
    return value.strip() if isinstance(value, str) else value


@dataclass(frozen=True)
class WarehouseMetric:
    """The definition of a saved warehouse metric: a SQL query on a warehouse source.

    Valid only as the definition of :class:`CreateMetricParams` or
    :class:`UpdateMetricParams`. The server runs the SQL of the saved metric
    at query time, so a warehouse metric is queried by reference, never
    inline.

    The server stores the request as sent and does not fill in defaults for
    ``aggregation`` and ``syncInterval``. So when ``aggregation`` or
    ``sync_interval`` is ``None``, ``create_metric`` writes the server
    defaults (``"none"`` and ``"hourly"``), and ``update_metric`` (or
    ``bulk_update_metrics``) keeps the stored value. An update that changes
    only the SQL keeps a stored ``"sum"`` and ``"daily"``. A set value is
    always written.

    Attributes:
        source_id: The warehouse source to run the query on (see the
            project's warehouse sources in the web app).
        sql: The SQL query.
        metric_type: ``"numeric"`` (one value) or ``"timeseries"`` (a value
            per time bucket).
        value_column: The result column that holds the value.
        time_column: The result column that holds the time, for a timeseries.
        aggregation: How the metric aggregates the query rows; ``None``
            writes ``"none"`` on a create and keeps the stored value on an
            update.
        sync_interval: How long a query result stays cached; ``None``
            writes ``"hourly"`` on a create and keeps the stored value on an
            update.

    Example:
        ```python
        definition = WarehouseMetric(
            55,
            "SELECT day, revenue FROM finance.daily_revenue",
            "timeseries",
            value_column="revenue",
            time_column="day",
            aggregation="last_value",
            sync_interval="daily",
        )
        ws.create_metric(CreateMetricParams(name="Daily revenue", definition=definition))
        ```
    """

    source_id: int
    """The warehouse source to run the query on."""

    sql: str
    """The SQL query (wire key ``query``)."""

    metric_type: Literal["numeric", "timeseries"]
    """``"numeric"`` or ``"timeseries"`` (wire key ``metricType``)."""

    value_column: str | None = None
    """The result column that holds the value (wire key ``valueColumn``)."""

    time_column: str | None = None
    """The result column that holds the time (wire key ``timeColumn``)."""

    aggregation: WarehouseAggregation | None = None
    """How the metric aggregates the query rows; ``None`` writes ``"none"`` on
    a create and keeps the stored value on an update."""

    sync_interval: WarehouseSyncInterval | None = None
    """How long a query result stays cached (wire key ``syncInterval``);
    ``None`` writes ``"hourly"`` on a create and keeps the stored value on an
    update."""


@dataclass(frozen=True)
class RawMetricDefinition:
    """A saved metric definition as a wire dict, with its kind.

    Use it for a definition that no typed value covers (for example a
    profile metric), or to send back a definition as ``get_metric``
    returned it: :meth:`SavedMetric.to_raw_definition` builds one with the
    kind and, for a warehouse metric, the source that the server keeps
    outside the definition. The write methods check the dict with the
    mirror of the server's POST schema before they send it.

    Stored definitions can carry legacy keys (for example a behavior
    ``filter``, or the ``id`` and ``type`` of a measurement) that the
    server reads past at query time but refuses on a create.
    ``create_metric`` removes them from the copy that it sends, so a copy
    of a stored metric works. An update sends the dict as given, because
    the server stores an update as sent.

    Attributes:
        type: The metric kind: ``"metric"`` (a behavior metric),
            ``"formula"``, or ``"warehouse"``.
        definition: The wire definition dict.
        warehouse_source_id: The warehouse source of a warehouse metric.
            Required by ``create_metric``; ``update_metric`` keeps the
            stored source when it is ``None``.

    Raises:
        ParamValidationError: ``type`` is not one of the three kinds,
            ``definition`` is not a mapping, or a metric or formula kind has
            a ``warehouse_source_id`` (``SM4_SCHEMA``).

    Example:
        ```python
        stored = ws.get_metric(104700)
        definition = stored.to_raw_definition()
        ```
    """

    type: Literal["metric", "formula", "warehouse"]
    """The metric kind."""

    definition: Mapping[str, Any]
    """The wire definition dict."""

    warehouse_source_id: int | None = None
    """The warehouse source of a warehouse metric."""

    def __post_init__(self) -> None:
        """Check the kind, the definition container, and the source id.

        Raises:
            ParamValidationError: A rule of the server POST schema fails
                (``SM4_SCHEMA``).
        """
        if self.type not in _SAVED_METRIC_KINDS:
            raise ParamValidationError(
                f"RawMetricDefinition type must be one of "
                f"{list(_SAVED_METRIC_KINDS)}, got {self.type!r}.",
                code="SM4_SCHEMA",
                details={"path": "type"},
            )
        if not isinstance(self.definition, Mapping):
            raise ParamValidationError(
                "RawMetricDefinition definition must be a mapping (the "
                f"`definition` dict of a saved metric), got "
                f"{type(self.definition).__name__}.",
                code="SM4_SCHEMA",
                details={"path": "definition"},
            )
        if self.warehouse_source_id is not None and self.type != "warehouse":
            raise ParamValidationError(
                f"warehouse_source_id applies to warehouse metrics only, not to "
                f"type {self.type!r}.",
                code="SM4_SCHEMA",
                details={"path": "warehouse_source_id"},
            )


@dataclass(frozen=True)
class RawBehaviorDefinition:
    """A saved behavior definition as a wire dict: ``{"behavior": {...}}``.

    Send back a definition as ``get_behavior`` returned it:
    ``RawBehaviorDefinition(behavior.definition)``. The wire ``type`` of the
    saved behavior comes from ``definition["behavior"]["type"]``. The write
    methods check the dict with the mirror of the server's POST schema
    before they send it.

    Stored definitions can carry legacy keys (for example a behavior
    ``filter``, or a legacy funnel step key of an exclusion) that the
    server reads past at query time but refuses on a create.
    ``create_behavior`` removes them from the copy that it sends, so a copy
    of a stored behavior works. An update sends the dict as given, because
    the server stores an update as sent.

    Attributes:
        definition: The wire definition dict.

    Raises:
        ParamValidationError: ``definition`` is not a mapping
            (``SM4_SCHEMA``).

    Example:
        ```python
        checkout = RawBehaviorDefinition({
            "behavior": {
                "type": "funnel",
                "behaviors": [
                    {"type": "event", "name": "View Cart"},
                    {"type": "event", "name": "Purchase"},
                ],
                "conversionWindowDuration": 7,
                "conversionWindowUnit": "day",
            }
        })
        ```
    """

    definition: Mapping[str, Any]
    """The wire definition dict."""

    def __post_init__(self) -> None:
        """Check the definition container.

        Raises:
            ParamValidationError: ``definition`` is not a mapping
                (``SM4_SCHEMA``).
        """
        if not isinstance(self.definition, Mapping):
            raise ParamValidationError(
                "RawBehaviorDefinition definition must be a mapping "
                '({"behavior": {...}}), got '
                f"{type(self.definition).__name__}.",
                code="SM4_SCHEMA",
                details={"path": "definition"},
            )

    @property
    def behavior_type(self) -> str | None:
        """The wire type of the behavior.

        Returns:
            ``definition["behavior"]["type"]`` when it is a string;
            otherwise None.
        """
        return _str_at(self.definition, "behavior", "type")


MetricDefinition: TypeAlias = (
    Metric
    | CohortMetric
    | FunnelMetric
    | RetentionMetric
    | Formula
    | WarehouseMetric
    | RawMetricDefinition
)
"""A value that defines a saved metric.

``Metric``, ``CohortMetric``, ``FunnelMetric``, and ``RetentionMetric`` give
a behavior metric (kind ``metric``); a ``Formula`` with its own operands
gives a saved formula; ``WarehouseMetric`` gives a warehouse metric; and
``RawMetricDefinition`` gives the kind it names.
"""

BehaviorDefinition: TypeAlias = (
    SimpleBehavior | FunnelBehavior | RetentionBehavior | RawBehaviorDefinition
)
"""A value that defines a saved behavior.

The typed behavior values give the wire type of their kind (``simple``,
``funnel``, ``retention``); ``RawBehaviorDefinition`` takes it from
``definition["behavior"]["type"]``.
"""


def _definition_instance(
    value: object,
    allowed: tuple[type[Any], ...],
    *,
    field_name: str,
    wrapper: str,
    allow_none: bool,
) -> object:
    """Accept a definition value only as an instance of an allowed type.

    Used as a pydantic ``plain`` validator, so a plain dict is never
    coerced into a dataclass by field names; the caller wraps a wire dict
    in the raw definition type on purpose.

    Args:
        value: The field input.
        allowed: The accepted definition types.
        field_name: The field name, for the message.
        wrapper: The raw definition type to suggest for a dict.
        allow_none: Whether ``None`` is valid (an optional field).

    Returns:
        ``value`` unchanged.

    Raises:
        ValueError: ``value`` is not an instance of an allowed type (pydantic
            reports it as a validation error).
    """
    if value is None and allow_none:
        return value
    if isinstance(value, allowed):
        return value
    names = ", ".join(t.__name__ for t in allowed)
    raise ValueError(
        f"{field_name} must be one of: {names}; got {type(value).__name__}. "
        f"Wrap a wire definition dict in {wrapper}."
    )


_METRIC_DEFINITION_TYPES: Final[tuple[type[Any], ...]] = get_args(MetricDefinition)
"""The types of ``MetricDefinition``, for instance checks."""

_BEHAVIOR_DEFINITION_TYPES: Final[tuple[type[Any], ...]] = get_args(BehaviorDefinition)
"""The types of ``BehaviorDefinition``, for instance checks."""


class CreateMetricParams(BaseModel):
    """Parameters for :meth:`Workspace.create_metric`.

    The kind of the saved metric comes from the definition; the caller never
    writes a wire ``type``. ``create_metric`` checks the params before any
    request: the name is not empty (``SM1_EMPTY_NAME``), the name and
    description are at most 255 characters (``SM2_NAME_TOO_LONG``), a
    ``Formula`` holds its own operands (``SM7_FORMULA_WITHOUT_OPERANDS``),
    and the definition passes the mirror of the server POST schema
    (``SM4_SCHEMA``).

    ``owned_by`` and ``verified`` go in a second request, because the server
    drops them from a create.

    Attributes:
        name: Metric name, unique among the active metrics of the project.
            Surrounding whitespace is stripped.
        definition: What the metric counts.
        description: Metric description.
        display: Presentation settings. Replaces a ``display`` key of the
            definition.
        goals: Goals. Replace a ``goals`` key of the definition.
        owned_by: User id of the owner.
        verified: ``True`` marks the metric as verified.

    Example:
        ```python
        params = CreateMetricParams(
            name="Weekly buyers",
            definition=Metric("Purchase", math="unique"),
            description="Unique users who bought.",
            display=MetricDisplay(suffix=" users"),
            verified=True,
        )
        ```
    """

    model_config = ConfigDict(frozen=True)

    name: str
    """Metric name (stripped)."""

    definition: MetricDefinition
    """What the metric counts."""

    description: str | None = None
    """Metric description."""

    display: MetricDisplay | None = None
    """Presentation settings."""

    goals: list[MetricGoal] | None = None
    """Goals."""

    owned_by: int | None = None
    """User id of the owner (sent in a follow-up request)."""

    verified: bool | None = None
    """``True`` marks the metric as verified (sent in a follow-up request)."""

    _strip = field_validator("name", mode="before")(_strip_name)

    @field_validator("definition", mode="plain")
    @classmethod
    def _check_definition(cls, value: object) -> object:
        """Accept only a definition instance, never a coerced dict.

        Args:
            value: The ``definition`` input.

        Returns:
            The input unchanged.
        """
        return _definition_instance(
            value,
            _METRIC_DEFINITION_TYPES,
            field_name="definition",
            wrapper="RawMetricDefinition",
            allow_none=False,
        )


class UpdateMetricParams(BaseModel):
    """Parameters for :meth:`Workspace.update_metric`.

    Every field is optional; ``None`` leaves the stored value as it is.
    ``update_metric`` runs the same checks as ``create_metric``, because the
    server stores an update as sent, without its own schema check.

    A new definition replaces the stored one in full, but keeps the stored
    ``display`` and ``goals`` unless the params or the new definition set
    them.

    ``display`` merges into the stored display (or into the display of the
    new definition, when it has one): the keys that you set replace the
    stored ones, a key that you set to ``None`` is removed, and the other
    keys keep their stored values. So ``MetricDisplay(precision=2)`` keeps
    a stored prefix and suffix. ``goals`` is a list and replaces the stored
    goals in full; pass ``goals=[]`` to remove them.

    Attributes:
        name: New name (stripped).
        description: New description; ``""`` clears it.
        definition: New definition, of the same kind as the stored metric.
        display: Presentation settings to merge into the stored display;
            a key set to ``None`` is removed.
        goals: New goals, which replace the stored goals in full; ``[]``
            removes them.
        owned_by: User id of the new owner. An owner cannot be removed.
        verified: ``True`` marks the metric as verified again (and stamps
            the verification time again); ``False`` clears the flag.

    Example:
        ```python
        params = UpdateMetricParams(
            description="Unique buyers per week.",
            display=MetricDisplay(precision=0),
        )
        ```
    """

    model_config = ConfigDict(frozen=True)

    name: str | None = None
    """New name (stripped)."""

    description: str | None = None
    """New description."""

    definition: MetricDefinition | None = None
    """New definition, of the same kind as the stored metric."""

    display: MetricDisplay | None = None
    """Presentation settings to merge into the stored display."""

    goals: list[MetricGoal] | None = None
    """New goals, which replace the stored goals in full; ``[]`` removes them."""

    owned_by: int | None = None
    """User id of the new owner."""

    verified: bool | None = None
    """New verified state."""

    _strip = field_validator("name", mode="before")(_strip_name)

    @field_validator("definition", mode="plain")
    @classmethod
    def _check_definition(cls, value: object) -> object:
        """Accept only a definition instance or None, never a coerced dict.

        Args:
            value: The ``definition`` input.

        Returns:
            The input unchanged.
        """
        return _definition_instance(
            value,
            _METRIC_DEFINITION_TYPES,
            field_name="definition",
            wrapper="RawMetricDefinition",
            allow_none=True,
        )


class BulkUpdateMetricEntry(BaseModel):
    """One entry of :meth:`Workspace.bulk_update_metrics`.

    Holds the id plus the five fields that the server reads on a bulk
    update. Its main use is to verify or reassign many metrics in one
    request.

    Attributes:
        id: The saved metric id.
        name: New name (stripped).
        description: New description.
        definition: New definition, of the same kind as the stored metric.
        owned_by: User id of the new owner.
        verified: New verified state.

    Example:
        ```python
        entries = [BulkUpdateMetricEntry(id=m.id, verified=True) for m in metrics]
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: int = Field(gt=0)
    """The saved metric id."""

    name: str | None = None
    """New name (stripped)."""

    description: str | None = None
    """New description."""

    definition: MetricDefinition | None = None
    """New definition, of the same kind as the stored metric."""

    owned_by: int | None = None
    """User id of the new owner."""

    verified: bool | None = None
    """New verified state."""

    _strip = field_validator("name", mode="before")(_strip_name)

    @field_validator("definition", mode="plain")
    @classmethod
    def _check_definition(cls, value: object) -> object:
        """Accept only a definition instance or None, never a coerced dict.

        Args:
            value: The ``definition`` input.

        Returns:
            The input unchanged.
        """
        return _definition_instance(
            value,
            _METRIC_DEFINITION_TYPES,
            field_name="definition",
            wrapper="RawMetricDefinition",
            allow_none=True,
        )


class CreateBehaviorParams(BaseModel):
    """Parameters for :meth:`Workspace.create_behavior`.

    The wire ``type`` of the saved behavior comes from the behavior value.
    ``create_behavior`` checks the name (``SM1_EMPTY_NAME``,
    ``SM2_NAME_TOO_LONG``) and the definition (``SM4_SCHEMA``) before the
    request.

    Attributes:
        name: Behavior name, unique among the active behaviors of the
            project. Surrounding whitespace is stripped.
        behavior: What users did: a ``SimpleBehavior``,
            ``FunnelBehavior``, or ``RetentionBehavior`` built in code, or
            a ``RawBehaviorDefinition`` that wraps a wire definition dict
            (for example the definition of a stored behavior).
        description: Behavior description.

    Example:
        ```python
        params = CreateBehaviorParams(
            name="Checkout",
            behavior=FunnelBehavior(["View Cart", "Checkout", "Purchase"]),
        )
        ```
    """

    model_config = ConfigDict(frozen=True)

    name: str
    """Behavior name (stripped)."""

    behavior: BehaviorDefinition
    """What users did."""

    description: str | None = None
    """Behavior description."""

    _strip = field_validator("name", mode="before")(_strip_name)

    @field_validator("behavior", mode="plain")
    @classmethod
    def _check_behavior(cls, value: object) -> object:
        """Accept only a behavior definition instance, never a coerced dict.

        Args:
            value: The ``behavior`` input.

        Returns:
            The input unchanged.
        """
        return _definition_instance(
            value,
            _BEHAVIOR_DEFINITION_TYPES,
            field_name="behavior",
            wrapper="RawBehaviorDefinition",
            allow_none=False,
        )


class UpdateBehaviorParams(BaseModel):
    """Parameters for :meth:`Workspace.update_behavior`.

    Every field is optional; ``None`` leaves the stored value as it is. A
    new behavior replaces the stored definition in full and must have the
    same type as the stored behavior.

    Attributes:
        name: New name (stripped).
        description: New description; ``""`` clears it.
        behavior: New definition, of the same type as the stored behavior:
            a ``SimpleBehavior``, ``FunnelBehavior``, or
            ``RetentionBehavior``, or a ``RawBehaviorDefinition``.
        verified: ``True`` marks the behavior as verified again; ``False``
            clears the flag.

    Example:
        ```python
        params = UpdateBehaviorParams(description="Cart to purchase.", verified=True)
        ```
    """

    model_config = ConfigDict(frozen=True)

    name: str | None = None
    """New name (stripped)."""

    description: str | None = None
    """New description."""

    behavior: BehaviorDefinition | None = None
    """New definition, of the same type as the stored behavior."""

    verified: bool | None = None
    """New verified state."""

    _strip = field_validator("name", mode="before")(_strip_name)

    @field_validator("behavior", mode="plain")
    @classmethod
    def _check_behavior(cls, value: object) -> object:
        """Accept only a behavior definition instance or None.

        Args:
            value: The ``behavior`` input.

        Returns:
            The input unchanged.
        """
        return _definition_instance(
            value,
            _BEHAVIOR_DEFINITION_TYPES,
            field_name="behavior",
            wrapper="RawBehaviorDefinition",
            allow_none=True,
        )
